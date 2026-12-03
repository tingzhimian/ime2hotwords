import contextlib
import gzip
import io
import os
import stat
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import ime2hotwords as app


class HotwordTests(unittest.TestCase):
    def run_cli(self, *argv):
        with patch('sys.argv', ['ime2hotwords', *map(str, argv)]), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return app.main()

    def test_weighted_merge_and_fit(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'words.txt'
            source.write_text('alpha\nbiglongword\nxy\n', encoding='utf-8')
            extra = root / 'extra.txt'
            extra.write_text('alpha:2\n', encoding='utf-8')
            output = root / 'out.txt'
            self.assertEqual(self.run_cli(source, '--also-weighted', extra, '--fit',
                                          '--max-bytes', 15, '-o', output), 0)
            self.assertEqual(output.read_bytes(), b'alpha:2\nxy:1.5\n')

    def test_rime_gzip_ignores_header_and_preserves_scores(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / 'sample.txt.gz'
            with gzip.open(source, 'wt', encoding='utf-8') as stream:
                stream.write('# Synthetic\n---\nname: synthetic\n...\nalpha\ta\t42\nbeta\n')
            self.assertEqual(app.collect(source, 'auto'), {'alpha': (None, 42), 'beta': (None, None)})

    def test_history_only_requires_explicit_opt_in(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'sample.txt'
            source.write_text('alpha\n', encoding='utf-8')
            history = root / 'sample.history'
            history.touch()
            for index, flags in enumerate(([], ['--include-history-words'])):
                output = root / f'out-{index}.txt'
                with patch.object(app, 'history_words', return_value={'private-token': 9}):
                    self.assertEqual(self.run_cli(source, '--history', history, *flags, '-o', output), 0)
                self.assertEqual('private-token' in output.read_text(encoding='utf-8'), bool(flags))

    def test_history_fields(self):
        self.assertEqual(list(app.history_tokens('alpha\tcode "two words"\t beta\tx')),
                         ['alpha', 'two words', 'beta'])
        self.assertEqual(list(app.history_tokens(r'alpha "two words" "escaped\tword"')),
                         ['alpha', 'two words', 'escaped\tword'])

    def test_weight_thresholds(self):
        self.assertEqual([app.boosted_weight('1.5', count) for count in (0, 1, 2, 4, 8, 16, 100)],
                         ['1.5', '1.5', '1.75', '2', '2.25', '2.5', '2.5'])

    def test_user_export_preserves_overrides_and_excludes_history_only_words(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pinyin = root / 'fcitx5' / 'pinyin'
            pinyin.mkdir(parents=True)
            for name in ('user.dict', 'user.history'):
                (pinyin / name).touch()
            overrides = root / 'overrides.txt'
            overrides.write_text('manual:3\nexcluded:3\n', encoding='utf-8')
            stops = root / 'stops.txt'
            stops.write_text('manual\n', encoding='utf-8')
            excludes = root / 'excludes.txt'
            excludes.write_text('excluded\n', encoding='utf-8')
            output = root / 'hotwords.txt'
            argv = ['ime2hotwords', '--fcitx5-user', '--history-weight', '--order', 'history',
                    '--overrides', str(overrides), '--stopwords', str(stops),
                    '--exclude', str(excludes), '-o', str(output)]
            with patch.dict(os.environ, {'XDG_DATA_HOME': tmp}), patch('sys.argv', argv), \
                    patch.object(app, 'collect', return_value={
                        word: (None, 0) for word in ('manual', 'boosted', 'plain', 'excluded')}) as collect, \
                    patch.object(app, 'history_words', return_value={
                        'boosted': 4, 'manual': 9, 'history-only': 100}) as history, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(app.main(), 0)
                collect.assert_called_once_with(pinyin / 'user.dict', 'libime')
                history.assert_called_once_with(pinyin / 'user.history')
                self.assertEqual(app.main(), 1)
            self.assertEqual(output.read_text(encoding='utf-8'), 'manual:3\nboosted:2\nplain:1.5\n')
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
