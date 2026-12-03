# ime2hotwords

将 Fcitx5 拼音词典或通用词表转换为 Vinput 热词：UTF-8，每行 `词条:权重`。转换完全在本机进行，不联网，也不修改输入法或 Vinput 配置。

## 快速开始

需要 Python 3.9 或更新版本。示例全部是手写的虚构词条，不需要安装输入法即可测试：

```bash
python3 ime2hotwords.py examples/words.txt --overrides examples/weights.txt \
  --exclude examples/exclude.txt -o /tmp/demo-hotwords.txt
```

生成后可先检查内容，再启用：

```bash
vinput hotword set /tmp/demo-hotwords.txt
vinput hotword get
```

`set` 会切换 Vinput 正在使用的文件，不会合并现有文件。建议将正式热词文件放在自己的配置目录，不要长期使用 `/tmp`。

## 导出本机 Fcitx5 拼音词典

二进制 `.dict` 需要 `libime_pinyindict`，启用历史功能还需要 `libime_history`。两者通常由发行版的 libime 软件包提供。

```bash
python3 ime2hotwords.py --fcitx5-user -o "$HOME/fcitx5-user-hotwords.txt"
```

`--fcitx5-user` 查找 `$XDG_DATA_HOME/fcitx5/pinyin/user.dict`，未设置绝对路径时使用 `~/.local/share/fcitx5/pinyin/user.dict`。默认不读历史、不合并系统词库。可加 `--order history --history-weight` 读取同目录的 `user.history`：出现次数达到 2、4、8、16 次时，分别在基础权重上加 `0.25`、`0.50`、`0.75`、`1.00`。也可用 `--history PATH` 指定文件。历史独有词不会进入结果，除非显式添加 `--include-history-words`。`--candidates` 则输出供人工审阅的词频 TSV，仅列出历史和给定词库共有的词。

## 合并与控制大小

- `--also FILE` 合并普通词库；`--also-weighted FILE` 合并已有的 `词条:权重` 文件。两者均可重复。已有显式权重优先于普通词的默认权重；多个来源给出显式权重时取第一个。`--overrides FILE` 可以添加词或替换权重，且将这些词排在最前。
- `--exclude FILE` 排除所有来源中的指定词；`--stopwords FILE` 只过滤非手动词。`--min-length` 默认要求至少两个 Unicode 字母或数字，不限制 `--overrides` 中的词。基础权重默认 `1.5`，可用 `--weight` 调整。输入支持空行及以 `#` 开头的注释。
- 单文件默认最多 1 MiB。`--fit` 在字节预算内按排序选词：手动词必须放得下，普通词放不下则跳过。`--split` 将全部结果写入多个文件；Vinput 一次只选用一个文件。也可以用 `--top` 限制参与导出的词条数，用 `--order lexical|history|source-score` 调整排序。来源无有效分数时，`source-score` 优先短词；候选分数不会直接当作 ASR 权重。
- 支持 `libime`、`libime-text`（词条、拼音、分数）、`table`（编码、词条、可选频率）、`mb`（快捷码、短语）、`words`、`weighted`、`rime-text`（词条、编码、权重）和 `rime-userdb`（编码、词条等）。`auto` 按后缀或文件头识别；有权重的普通 `.txt` 需显式指定 `--format weighted`。支持 gzip 压缩的文本。Rime YAML 头部可跳过，但不会解析其导入声明或部署结构。

输出路径必须不存在。单文件权限为 `0600`，分卷目录为 `0700`。用户词典、历史及导出的词表可能含私人内容，**不要把实际输入或输出加入版本控制**。本仓库仅附虚构示例，不附任何第三方词库。

## 测试

```bash
python3 -m unittest -v
```
