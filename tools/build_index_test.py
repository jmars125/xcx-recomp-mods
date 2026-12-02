"""Tests for tools/build_index.py: what a links/<id>.ini becomes, and the entries it refuses.

    python tools/build_index_test.py
"""
import tempfile
import unittest
from pathlib import Path

import build_index as b

SHA_A, SHA_B = 'a' * 64, 'b' * 64
TOP = ('name=Example\nversion=1\ndescription=One line.\nauthor=Someone\n'
       'homepage=https://www.nexusmods.com/xenobladechroniclesx/mods/1\n')
PAGE = 'https://www.nexusmods.com/xenobladechroniclesx/mods/1?tab=files&file_id='


def part(pid, sha, extra=''):
    return (f'part.{pid}.name=Part {pid}\npart.{pid}.page={PAGE}1\npart.{pid}.file={pid}.rar\n'
            f'part.{pid}.sha256={sha}\npart.{pid}.size=10\n{extra}')


class Links(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def link(self, text, mid='example'):
        path = self.dir / f'{mid}.ini'
        path.write_text(text, encoding='utf-8', newline='\n')
        return b.check_link(path)

    def refused(self, text, mid='example'):
        with self.assertRaises(ValueError):
            self.link(text, mid)

    def test_url_entry(self):
        e = self.link(TOP + f'url=https://gamebanana.com/dl/1\nsha256={SHA_A}\nsize=10\n')
        self.assertEqual((e['url'], e['size']), ('https://gamebanana.com/dl/1', 10))
        self.assertTrue(b.for_every_manager(e))

    def test_rar_entry_only_in_index_3(self):
        e = self.link(TOP + f'url=https://gamebanana.com/dl/1\nsha256={SHA_A}\nsize=10\narchive=rar\n')
        self.assertEqual(e['archive'], 'rar')
        self.assertFalse(b.for_every_manager(e))

    def test_manual_entry(self):
        e = self.link(TOP + f'download=manual\npage={PAGE}1\nfile=a.rar\nsha256={SHA_A}\nsize=10\n')
        self.assertEqual((e['download'], e['file']), ('manual', 'a.rar'))
        self.assertNotIn('url', e)
        self.assertFalse(b.for_every_manager(e))

    def test_parts(self):
        e = self.link(TOP + 'download=manual\n' + part('all', SHA_A, 'part.all.includes=one\n') + part('one', SHA_B))
        self.assertEqual([(p['id'], p['includes']) for p in e['parts']], [('all', ['one']), ('one', [])])
        self.assertFalse(b.for_every_manager(e))

    def test_refused(self):
        manual = TOP + 'download=manual\n'
        cases = {
            'unknown part field': manual + part('one', SHA_A, 'part.one.color=red\n'),
            'part without its sha256': manual + part('one', SHA_A).replace(f'part.one.sha256={SHA_A}\n', ''),
            'url on a manual part': manual + part('one', SHA_A, 'part.one.url=https://example.com/a\n'),
            'page on a url part': TOP + f'part.one.name=One\npart.one.page={PAGE}1\npart.one.url=https://e.com/a\n'
                                         f'part.one.sha256={SHA_A}\npart.one.size=10\n',
            'includes naming no part': manual + part('one', SHA_A, 'part.one.includes=two\n'),
            'includes naming itself': manual + part('one', SHA_A, 'part.one.includes=one\n'),
            'two parts, one sha256': manual + part('one', SHA_A) + part('two', SHA_A),
            'download lines at the top too': manual + part('one', SHA_A) + f'sha256={SHA_B}\n',
            'uppercase sha256': manual + part('one', SHA_A.upper()),
            'size not a number': manual + part('one', SHA_A).replace('size=10', 'size=1e3'),
            'size zero': manual + part('one', SHA_A).replace('size=10', 'size=0'),
            'http page': manual + part('one', SHA_A).replace('https://', 'http://'),
            'file with a folder': manual + part('one', SHA_A).replace('file=one.rar', 'file=a/one.rar'),
            'download other than manual': TOP + 'download=auto\n' + part('one', SHA_A),
            'archive other than zip or rar': TOP + f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\narchive=7z\n',
            'part id with a dot': manual + part('a.b', SHA_A),
            'key twice': manual + part('one', SHA_A) + 'part.one.size=11\n',
            'name of spaces': manual + part('one', SHA_A).replace('name=Part one', 'name=   '),
            'entry name of spaces': TOP.replace('name=Example', 'name=  ') + manual[len(TOP):] + part('one', SHA_A),
            'name over 95 bytes': manual + part('one', SHA_A).replace('name=Part one', 'name=' + 'n' * 96),
            'url over 399 bytes': TOP + f'url=https://e.com/{"u" * 400}\nsha256={SHA_A}\nsize=10\n',
            'size in other digits': manual + part('one', SHA_A).replace('size=10', 'size=\u0661\u0660'),
            'includes twice': manual + part('one', SHA_A, 'part.one.includes=two,two\n') + part('two', SHA_B),
            'includes cycle': manual + part('one', SHA_A, 'part.one.includes=two\n')
                              + part('two', SHA_B, 'part.two.includes=one\n'),
            'rar on a manual entry': manual + 'archive=rar\n' + part('one', SHA_A),
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.refused(text)

    def test_ids(self):
        good = TOP + f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        for mid in ('a', 'a.b', 'a-b_c', 'a' * 64):
            self.assertEqual(self.link(good, mid)['id'], mid)
        for mid in ('a.', 'a..', '1a', 'A', 'a' * 65):
            with self.subTest(mid):
                self.refused(good, mid)

    def test_part_id_limits(self):
        self.link(TOP + 'download=manual\n' + part('p' * 32, SHA_A), 'e' * 31)      # <id>.<part id>: 64 characters
        self.refused(TOP + 'download=manual\n' + part('p' * 32, SHA_A), 'e' * 32)   # 65
        self.refused(TOP + 'download=manual\n' + part('p' * 33, SHA_A))


class Lists(unittest.TestCase):
    def test_part_id_clashes_with_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mods').mkdir()
            (root / 'links').mkdir()
            (root / 'links' / 'foo.ini').write_text(TOP + 'download=manual\n' + part('bar', SHA_A), encoding='utf-8')
            (root / 'links' / 'foo.bar.ini').write_text(
                TOP + f'url=https://e.com/a\nsha256={SHA_B}\nsize=10\n', encoding='utf-8')
            old = b.MODS, b.LINKS
            b.MODS, b.LINKS = root / 'mods', root / 'links'
            try:
                _, errors = b.build()
            finally:
                b.MODS, b.LINKS = old
        self.assertTrue(any('foo.bar' in e and 'twice' in e for e in errors), errors)

    def test_repository_lists_are_current(self):
        mods, errors = b.build()
        self.assertEqual(errors, [])
        for path, text in b.lists(mods).items():
            self.assertEqual(path.read_text(encoding='utf-8'), text, f'{path.name}: run python tools/build_index.py')


if __name__ == '__main__':
    unittest.main()
