#!/usr/bin/env python3
"""Convert local input-method dictionaries to Vinput hotwords."""

import argparse
import gzip
import math
import os
import re
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory


LIMIT = 1024 * 1024
SCORE = re.compile(r'[0-9]{1,8}(?:\.[0-9]{1,8})?')
HISTORY_VALUE = r'"(?:\\.|[^"\\])*"|[^ \t"]+'
HISTORY_FIELD = re.compile(rf'(?P<word>{HISTORY_VALUE})(?:\t(?:{HISTORY_VALUE})?)?')
HISTORY_ESCAPE = re.compile(r'\\([\\"nfrtv])')
HISTORY_UNESCAPE = dict(zip('\\"nfrtv', '\\"\n\f\r\t\v'))
FORMATS = ('auto', 'libime', 'libime-text', 'table', 'words', 'weighted',
           'rime-text', 'rime-userdb', 'mb')


def score(value):
    if not SCORE.fullmatch(value) or Decimal(value) <= 0:
        raise ValueError(f'无效权重 {value!r}，请输入正十进制数，如 1.5')
    return value


def valid_word(word):
    return (bool(word) and word == word.strip() and not word.startswith('#')
            and ':' not in word and not any(ord(c) < 32 or ord(c) == 127 for c in word))


def entries(path, kind):
    reader = gzip.open if path.suffix.lower() == '.gz' else open
    with reader(path, 'rt', encoding='utf-8-sig') as source:
        for number, line in enumerate(source, 1):
            word = line.strip()
            if not word or word.startswith('#'):
                continue
            try:
                weight = None
                source_score = None
                if kind == 'libime-text':
                    fields = word.rsplit(None, 2)
                    if len(fields) != 3:
                        raise ValueError('libime 行应为“词条 拼音 分数”')
                    word, _, raw_score = fields
                    try:
                        source_score = float(raw_score)
                    except ValueError as error:
                        raise ValueError('无效 libime 分数') from error
                    if not math.isfinite(source_score):
                        raise ValueError('libime 分数必须是有限数')
                elif kind == 'weighted':
                    word, weight = word.rsplit(':', 1)
                    if not SCORE.fullmatch(weight) or Decimal(weight) <= 0:
                        raise ValueError('权重必须是正十进制数')
                if not valid_word(word):
                    if kind == 'libime-text':
                        continue
                    raise ValueError('词条包含不支持的字符或空白')
                yield word, weight, source_score
            except ValueError as error:
                raise ValueError(f'{path}:{number}: {error}') from error


def collect(path, kind):
    compressed = path.suffix.lower() == '.gz'
    if kind == 'auto':
        suffix = (Path(path.stem).suffix if compressed else path.suffix).lower()
        if compressed and suffix in ('.txt', '.tsv'):
            with gzip.open(path, 'rt', encoding='utf-8-sig') as source:
                first = next((line.strip() for line in source
                              if line.strip() and not line.lstrip().startswith('#')), '')
            kind = 'rime-text' if first == '---' else 'words'
        elif suffix == '.dict' and not compressed:
            # Fcitx table dictionaries are UTF-8 text; libime pinyin .dict is
            # binary. The converter accepts the latter, and failure hints below.
            try:
                with path.open(encoding='utf-8-sig') as stream:
                    prefix = stream.read(256)
                if prefix.startswith('#fcitx5-table-dict') or prefix.startswith('#fcitx5'):
                    kind = 'table'
                else:
                    kind = 'libime'
            except UnicodeDecodeError:
                kind = 'libime'
        elif suffix == '.mb':
            kind = 'mb'
        elif suffix in ('.yaml', '.yml'):
            kind = 'rime-text'
        elif suffix in ('.tsv', '.txt'):
            kind = 'words'
        else:
            kind = 'words'
    if kind in ('table', 'mb', 'rime-text', 'rime-userdb'):
        reader = gzip.open if compressed else open
        with reader(path, 'rt', encoding='utf-8-sig') as source:
            return parse_text(source, kind, path)
    if kind != 'libime':
        return {word: (weight, rank) for word, weight, rank in entries(path, kind)}
    converter = shutil.which('libime_pinyindict')
    if not converter:
        raise ValueError('转换 .dict 需要 libime_pinyindict，请先安装 libime')
    with TemporaryDirectory() as tmp:
        decoded = Path(tmp) / 'dictionary.txt'
        try:
            subprocess.run([converter, '-d', str(path.resolve()), str(decoded)], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except subprocess.CalledProcessError as error:
            detail = error.stderr.strip() if error.stderr else str(error)
            raise ValueError(f'无法按 libime 拼音词典解码 {path}：{detail}；若为 Fcitx 表格词典请用 --format table') from error
        return {word: (weight, rank) for word, weight, rank in entries(decoded, 'libime-text')}


def parse_text(source, kind, path):
    result = {}
    rime_header = False
    for number, line in enumerate(source, 1):
        row = line.strip()
        if kind == 'rime-text' and row in ('---', '...'):
            rime_header = row == '---'
            continue
        if rime_header or not row or row.startswith('#'):
            continue
        if kind == 'table' and row in ('[Data]', '[Phrase]'):
            continue
        try:
            fields = row.split('\t')
            rank = None
            if kind == 'mb':
                fields = row.split(maxsplit=1)
                if len(fields) != 2:
                    raise ValueError('缺少短语内容')
                word = fields[1].replace(':', '：')
            elif kind == 'rime-text':
                word = fields[0]
                if len(fields) > 2 and fields[2]:
                    rank = float(fields[2].removesuffix('%'))
            else:
                if kind == 'table' and len(fields) == 1:
                    fields = row.split()
                if len(fields) < 2:
                    raise ValueError('缺少词条列')
                word = fields[1]
                if kind == 'table' and len(fields) > 2 and fields[2]:
                    rank = float(fields[2])
            word = word.strip()
            if rank is not None and not math.isfinite(rank):
                raise ValueError('来源分数必须是有限数')
            if valid_word(word):
                result[word] = (None, rank)
        except ValueError as error:
            raise ValueError(f'{path}:{number}: 格式或来源分数无效') from error
    return result


def history_tokens(line):
    # libime dump uses spaces between tokens and a tab between each word/code pair.
    for field in HISTORY_FIELD.finditer(line):
        raw = field['word']
        if raw.startswith('"'):
            raw = HISTORY_ESCAPE.sub(lambda match: HISTORY_UNESCAPE[match[1]], raw[1:-1])
        yield raw


def history_words(path):
    """Decode libime history and count observed candidate tokens."""
    decoder = shutil.which('libime_history')
    if not decoder:
        raise ValueError('读取 Fcitx5 拼音历史需要 libime_history（通常随 libime 安装）')
    with TemporaryDirectory() as tmp:
        decoded = Path(tmp) / 'history.txt'
        try:
            subprocess.run([decoder, str(path.resolve()), str(decoded)], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except subprocess.CalledProcessError as error:
            detail = error.stderr.strip() if error.stderr else str(error)
            raise ValueError(f'无法解码 Fcitx5 历史 {path}：{detail}') from error
        counts = {}
        with decoded.open(encoding='utf-8-sig', newline='\n') as source:
            for line in source:
                for word in history_tokens(line.rstrip('\n')):
                    if valid_word(word):
                        counts[word] = counts.get(word, 0) + 1
        return counts


def boosted_weight(base, count):
    steps = max(0, min(4, count.bit_length() - 1))
    return format((Decimal(base) + Decimal('0.25') * steps).normalize(), 'f')


def private_file(path, flags):
    return os.open(path, flags, 0o600)


def source_words(args):
    sources = [(args.source, args.format)] + [(path, 'auto') for path in args.also]
    sources += [(path, 'weighted') for path in args.also_weighted]
    words = {}
    for path, kind in sources:
        for word, metadata in collect(path, kind).items():
            if word not in words or (words[word][0] is None and metadata[0] is not None):
                words[word] = metadata
    return words


def convert(args):
    default = score(args.weight)
    words = source_words(args)
    history_counts = history_words(args.history) if args.history else {}
    if args.include_history_words:
        for word in history_counts:
            words.setdefault(word, (None, None))
    priority = {word: weight for word, weight, _ in entries(args.overrides, 'weighted')} if args.overrides else {}
    blocked = {word for word, _, _ in entries(args.exclude, 'words')} if args.exclude else set()
    stopwords = {word for word, _, _ in entries(args.stopwords, 'words')} if args.stopwords else set()
    # Manual overrides are intentional; the length filter only trims bulk sources.
    words = {word: meta for word, meta in words.items()
             if valid_word(word) and word not in stopwords
             and sum(char.isalnum() for char in word) >= args.min_length}
    for word in blocked:
        words.pop(word, None)
        priority.pop(word, None)

    if args.order == 'history' and history_counts:
        ranked = sorted(words, key=lambda word: (-history_counts.get(word, 0), word))
    elif args.order == 'history':
        ranked = sorted(words, key=lambda word: (len(word) + (4 if ' ' in word else 0), word))
    elif args.order == 'source-score' and any(rank is not None and rank != 0 for _, rank in words.values()):
        ranked = sorted(words, key=lambda word: (-(words[word][1] or 0), word))
    elif args.order == 'source-score':
        # Libime scores may all be zero; favor shorter, contiguous words as a
        # transparent heuristic, then use codepoint order for reproducibility.
        ranked = sorted(words, key=lambda word: (len(word) + (4 if ' ' in word else 0), word))
    else:
        ranked = sorted(words)
    ordered = list(priority) + [word for word in ranked if word not in priority]
    if args.top is not None:
        if len(priority) > args.top:
            raise ValueError('--top 小于手动词条数量')
        ordered = ordered[:args.top]
    if not ordered:
        raise ValueError('没有可导出的词条')
    parts = [bytearray()]
    written = 0
    for index, word in enumerate(ordered, 1):
        weight = priority.get(word) or words.get(word, (None, None))[0]
        if weight is None:
            weight = default
            if args.history_weight:
                weight = boosted_weight(weight, history_counts.get(word, 0))
        row = f'{word}:{weight}\n'.encode('utf-8')
        if len(row) > args.max_bytes:
            if args.fit and word not in priority:
                continue
            raise ValueError(f'第 {index} 条热词超过单条字节上限')
        if len(parts[-1]) + len(row) > args.max_bytes:
            if not args.split:
                if args.fit and word not in priority:
                    continue
                raise ValueError('词条超过单文件上限；减少手动词条，或使用 --fit / --split')
            parts.append(bytearray())
        parts[-1].extend(row)
        written += 1
    if not written:
        raise ValueError('字节上限内没有可写入的词条')

    if args.split:
        args.output.mkdir(mode=0o700)
        try:
            for i, part in enumerate(parts, 1):
                path = args.output / f'{args.source.stem}-hotwords-{i:02}.txt'
                with open(path, 'xb', opener=private_file) as stream:
                    stream.write(part)
        except OSError:
            shutil.rmtree(args.output, ignore_errors=True)
            raise
    else:
        with open(args.output, 'xb', opener=private_file) as stream:
            stream.write(parts[0])
    print(f'{written:,} 条热词，{len(parts)} 个文件，'
          f'{sum(map(len, parts)):,} 字节 → {args.output}')
    if written != len(ordered):
        print(f'因字节上限跳过 {len(ordered) - written:,} 条热词。')


def write_candidates(args):
    """Write a review-only TSV; these are suggestions, not Vinput hotwords."""
    counts = history_words(args.history)
    vocabulary = source_words(args)
    blocked = {word for word, _, _ in entries(args.exclude, 'words')} if args.exclude else set()
    if args.stopwords:
        blocked.update(word for word, _, _ in entries(args.stopwords, 'words'))
    # Candidate generation is deliberately conservative: only observed words
    # that exist in the supplied dictionaries, are multi-character, and are
    # not in the explicit common-word suppression list.
    candidates = [word for word, count in counts.items()
                  if count >= args.min_count and word in vocabulary
                  and sum(char.isalnum() for char in word) >= args.min_length
                  and word not in blocked]
    candidates.sort(key=lambda word: (-counts[word], word))
    if args.top is not None:
        candidates = candidates[:args.top]
    if not candidates:
        raise ValueError('没有候选词；检查词库是否包含历史词，或降低 --min-count / --min-length')
    with open(args.output, 'x', encoding='utf-8', newline='', opener=private_file) as output:
        output.write('词条\t历史出现次数\n')
        for word in candidates:
            output.write(f'{word}\t{counts[word]}\n')
    print(f'{len(candidates):,} 个候选（仅供审阅，不是 Vinput 热词文件）→ {args.output}')


def fcitx5_pinyin_dir():
    data_home = Path(os.environ.get('XDG_DATA_HOME', ''))
    if not data_home.is_absolute():
        data_home = Path.home() / '.local' / 'share'
    return data_home / 'fcitx5' / 'pinyin'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', nargs='?', type=Path, help='本地输入法词库')
    parser.add_argument('--fcitx5-user', action='store_true',
                        help='自动查找当前用户的 Fcitx5 拼音 user.dict；历史不补入新词')
    parser.add_argument('--also', action='append', type=Path, default=[],
                        help='额外合并的词库（可重复指定）')
    parser.add_argument('--also-weighted', action='append', type=Path, default=[],
                        help='额外合并已有的 词条:权重 文件（可重复指定）')
    parser.add_argument('--history', type=Path, help='指定 Fcitx5 拼音 user.history；默认仅用于排序或加权')
    parser.add_argument('--include-history-words', action='store_true',
                        help='显式允许导出仅出现在输入历史中的词（可能含隐私）')
    parser.add_argument('--history-weight', action='store_true',
                        help='按历史次数提高基础权重；用户词典模式可自动查找 user.history')
    parser.add_argument('--candidates', action='store_true',
                        help='输出人工审阅用 TSV 候选清单，不生成 Vinput 热词格式')
    parser.add_argument('--min-count', type=int, default=2,
                        help='候选清单的最低历史出现次数（默认 2）')
    parser.add_argument('-o', '--output', required=True, type=Path, help='新文件或分卷目录')
    parser.add_argument('--format', choices=FORMATS, default='auto',
                        help='输入格式；auto 按后缀/文件头判断')
    parser.add_argument('--weight', default='1.5', help='默认权重，默认 1.5')
    parser.add_argument('--overrides', type=Path, help='UTF-8 的 词条:权重，每行一条，可补充新词')
    parser.add_argument('--exclude', type=Path, help='UTF-8 排除表，每行一词，优先于权重表')
    parser.add_argument('--stopwords', type=Path, help='额外过滤词表，每行一词；手动权重表中的显式词条仍保留')
    parser.add_argument('--min-length', type=int, default=2,
                        help='批量来源词条最少字符数（按 Unicode 字母/数字计，默认 2；手动词条不受此限制）')
    parser.add_argument('--split', action='store_true', help='全量分卷，输出路径为新目录')
    parser.add_argument('--fit', action='store_true', help='按排序选词，跳过无法放进单文件的普通词条')
    parser.add_argument('--top', type=int, help='最多导出多少词条，手动词条优先')
    parser.add_argument('--order', choices=('lexical', 'source-score', 'history'), default='lexical',
                        help='排序：history 按本地历史出现次数，source-score 按来源分数或短词启发式')
    parser.add_argument('--max-bytes', type=int, default=LIMIT, help='单个文件的字节上限')
    args = parser.parse_args()
    if (args.source is not None) == args.fcitx5_user:
        parser.error('请指定一个词库路径，或使用 --fcitx5-user（二选一）')
    if args.fcitx5_user:
        pinyin = fcitx5_pinyin_dir()
        args.source = pinyin / 'user.dict'
        args.format = 'libime'
        if args.history is None and (args.history_weight or args.candidates
                                     or args.include_history_words or args.order == 'history'):
            args.history = pinyin / 'user.history'
    if args.fit and (args.split or args.candidates):
        parser.error('--fit 不能与 --split 或 --candidates 同用')
    if args.include_history_words and (not args.history or args.candidates):
        parser.error('--include-history-words 需要 --history 或 --fcitx5-user，且不能与 --candidates 同用')
    if args.history_weight and (not args.history or args.candidates):
        parser.error('--history-weight 需要 --history 或 --fcitx5-user，且不能与 --candidates 同用')
    if not 1 <= args.max_bytes <= LIMIT:
        parser.error(f'--max-bytes 必须在 1 到 {LIMIT} 之间')
    if args.top is not None and args.top < 1:
        parser.error('--top 必须大于 0')
    if args.min_length < 1:
        parser.error('--min-length 必须大于 0')
    try:
        if not args.source.is_file():
            raise ValueError(f'找不到词库文件：{args.source}')
        if args.history and not args.history.is_file():
            raise ValueError(f'找不到历史文件：{args.history}；可去掉历史相关选项，只导出词典')
        if args.candidates:
            if not args.history:
                parser.error('--candidates 必须同时提供 --history')
            write_candidates(args)
        else:
            convert(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'转换失败：{error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
