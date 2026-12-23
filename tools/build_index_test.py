"""Tests for tools/build_index.py: what the entries of mods/ and links/ become, in which lists, and what is refused.

    python tools/build_index_test.py
"""
import json
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import build_index as b

SHA_A, SHA_B = 'a' * 64, 'b' * 64
TOP = ('name=Example\nversion=1\ndescription=One line.\nauthor=Someone\n'
       'homepage=https://www.nexusmods.com/xenobladechroniclesx/mods/1\n')
PAGE = 'https://www.nexusmods.com/xenobladechroniclesx/mods/1?tab=files&file_id='


def part(pid, sha, extra=''):
    return (f'part.{pid}.name=Part {pid}\npart.{pid}.page={PAGE}1\npart.{pid}.file={pid}.rar\n'
            f'part.{pid}.sha256={sha}\npart.{pid}.size=10\n{extra}')


def jpeg(w=1280, h=720, size=0):
    """The start of a JPEG of that size: all the checks read of one."""
    head = b'\xff\xd8\xff\xc0' + struct.pack('>HBHH', 17, 8, h, w) + b'\x03' + b'\0' * 9
    return head + b'\0' * (size - len(head))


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
        self.assertTrue(b.for_every_manager(e['_old']))

    def test_rar_entry_only_in_index_3(self):
        e = self.link(TOP + f'url=https://gamebanana.com/dl/1\nsha256={SHA_A}\nsize=10\narchive=rar\n')
        self.assertEqual(e['archive'], 'rar')
        self.assertFalse(b.for_every_manager(e))

    def test_manual_entry(self):
        e = self.link(TOP + f'download=manual\npage={PAGE}1\nfile=a.rar\nsha256={SHA_A}\nsize=10\n')
        self.assertEqual((e['download'], e['file']), ('manual', 'a.rar'))
        self.assertNotIn('url', e)
        self.assertFalse(b.for_every_manager(e))

    def test_manual_entry_with_a_catalog_page_keeps_its_download_address(self):
        e = self.link(TOP + f'download=manual\npage={PAGE}1\nfile=a.rar\nsha256={SHA_A}\nsize=10\ncategory=gear\n'
                      'description.de=Eine Zeile.\n')
        self.assertEqual((e['page'], e['_old']['page']), (PAGE + '1', PAGE + '1'))
        self.assertEqual(e['about'], {'card': {'category': ['gear'], 'text': {'de': {'tagline': 'Eine Zeile.'}}}})
        self.assertNotIn('about', e['_old'])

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
            'file name in another order': manual + part('one', SHA_A).replace('file=one', 'file=o\u202ene'),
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

    def pictures(self, **files):
        folder = self.dir / 'example'
        folder.mkdir(exist_ok=True)
        for name, data in files.items():
            (folder / (name.strip('_') + '.jpg')).write_bytes(data)

    def test_pictures_category_and_translations(self):
        self.pictures(cover=jpeg(), _1=jpeg(1920, 1080), _2=jpeg())
        url = f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        more = 'category=gear,visuals\ndescription.ru=\u041e\u0434\u043d\u043e.\n'
        self.refused(TOP + url + more)   # whose pictures?
        e = self.link(TOP + url + more + 'pictures_from=Someone, on the mod\'s page\n')
        self.assertEqual(e['pictures']['path'], 'links/example')
        self.assertEqual([p['name'] for p in e['pictures']['gallery']], ['1.jpg', '2.jpg'])
        self.assertEqual(e['about']['card'], {'category': ['gear', 'visuals'],
                                              'text': {'ru': {'tagline': '\u041e\u0434\u043d\u043e.'}}})
        self.assertEqual(set(e['_old']) & {'about', 'pictures', 'needs', 'install'}, set())
        self.refused(TOP + url + 'category=weapons\n')
        (self.dir / 'example' / '2.jpg').rename(self.dir / 'example' / '3.jpg')
        self.refused(TOP + url + 'pictures_from=Someone\n')   # 1, 3

    def test_no_game_files_or_a_newer_game_is_only_in_index_4(self):
        url = f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        self.assertIsNone(self.link(TOP + url + 'gamefiles=no\n')['_old'])
        e = self.link(TOP + url + 'needs=mod-rules\n')
        self.assertEqual((e['needs'], e['_old']), (['mod-rules'], None))
        self.refused(TOP + url + 'needs=mod-rulez\n')

    def test_ids(self):
        good = TOP + f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        for mid in ('a', 'a.b', 'a-b_c', 'a' * 64):
            self.assertEqual(self.link(good, mid)['id'], mid)
        for mid in ('a.', 'a..', '1a', 'A', 'a' * 65):
            with self.subTest(mid):
                self.refused(good, mid)

    def test_a_link_to_another_file(self):
        with mock.patch.object(Path, 'is_symlink', return_value=True), self.assertRaisesRegex(ValueError, '^is a link'):
            self.link(TOP + f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n')

    def test_part_id_limits(self):
        self.link(TOP + 'download=manual\n' + part('p' * 32, SHA_A), 'e' * 31)      # <id>.<part id>: 64 characters
        self.refused(TOP + 'download=manual\n' + part('p' * 32, SHA_A), 'e' * 32)   # 65
        self.refused(TOP + 'download=manual\n' + part('p' * 33, SHA_A))


INI = 'id=demo\nname=Demo\nversion=1.0.0\napi=%s\nlanguage=lua55-basic-v1\n'
LUA = 'return {init=function() end, shutdown=function() end}\n'
INFO = 'description=One line.\nauthor=Someone\nlicense=MIT\n'
CARD = {'category': 'interface', 'cover': 'pictures/cover.jpg', 'gallery': [{'file': 'pictures/1.jpg', 'caption': 'One'}]}
PICS = {'pictures/cover.jpg': jpeg(), 'pictures/1.jpg': jpeg(1920, 1080)}
RULES = {'id': 'demo', 'name': 'Demo', 'version': '1.0.0', 'logic': {'values': {'n': {}}, 'rules': [{'on': 'save.loaded', 'do': ['set n 1']}]}}


class Packages(unittest.TestCase):
    def package(self, files, mid='demo'):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / mid
            folder.mkdir()
            for name, data in files.items():
                p = folder / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data if isinstance(data, bytes) else
                              (json.dumps(data) if isinstance(data, dict) else data).encode('utf-8'))
            return b.check_package(folder)

    def refused(self, why, files, mid='demo'):
        with self.assertRaisesRegex(ValueError, why):
            self.package(files, mid)

    def lua(self, api='1', **more):
        return {'mod.ini': INI % api, 'main.lua': LUA, 'info.ini': INFO, **more}

    def test_a_page_leaves_an_old_mod_in_the_old_lists(self):
        files = self.lua(**{'mod.json': {'id': 'demo', 'card': CARD}, 'README.md': '![a](pictures/1.jpg)\n',
                            'README.ru.md': 'x', 'CHANGELOG.md': 'y', **PICS})
        e = self.package(files)
        self.assertEqual([f['name'] for f in e['_old']['files']], ['README.md', 'info.ini', 'main.lua', 'mod.ini'])
        self.assertEqual({f['name'] for f in e['files']}, set(files))
        self.assertEqual((e['kind'], e['needs'], e['pictures']['cover']['name']), ('lua', [], 'pictures/cover.jpg'))
        self.assertEqual(e['about']['card']['gallery'], CARD['gallery'])
        self.assertNotIn('cover', e['about']['card'])
        self.assertEqual(set(e['_old']), {'id', 'kind', 'name', 'version', 'requires', 'description', 'author', 'license',
                                          'homepage', 'path', 'files'})

    def test_what_an_old_game_cannot_run_is_only_in_index_4(self):
        page = {'version': 2, 'id': 'options', 'title': 'Demo',
                'fields': [{'id': 'on', 'label': 'On', 'type': 'bool', 'default': True}]}
        self.assertEqual(self.package(self.lua(**{'mod.ini': INI % 1 + 'coop=local\n'}))['about'], {'coop': 'local'})
        self.refused('no init function', self.lua(**{'main.lua': 'return {}'}))
        for files in (self.lua('2'), self.lua(**{'mod.ini': INI % 1 + 'coop=local\n'}),
                      self.lua(**{'mod.json': {'settings': page}})):
            e = self.package(files)
            self.assertIsNone(e['_old'])
            self.assertEqual(e['needs'], [])

    def test_a_mod_json_that_names_the_script(self):
        e = self.package({'mod.json': dict(RULES, script='main.lua'), 'main.lua': LUA, 'info.ini': INFO})
        self.assertEqual((e['kind'], e['needs'], e['_old']), ('lua', ['mod-rules'], None))
        self.refused('names? the|needs "script"', {'mod.json': RULES, 'main.lua': LUA, 'info.ini': INFO})
        self.refused('have no effect', self.lua(**{'mod.json': RULES}))

    def test_a_mod_of_only_a_mod_json(self):
        e = self.package({'mod.json': RULES, 'info.ini': INFO + 'description.de=Eine Zeile.\n'})
        self.assertEqual((e['kind'], e['needs'], e['_old']), ('romfs', ['mod-rules'], None))
        self.assertEqual(e['about']['card']['text'], {'de': {'tagline': 'Eine Zeile.'}})
        self.refused('does nothing', {'mod.json': {'version': '1.0.0', 'card': {}}, 'info.ini': INFO})
        shelf = {'format': 1, 'id': 'shelf', 'name': 'Shelf', 'mods': ['a', {'id': 'b', 'version': '>=1.2, <2'}]}
        self.package({'mod.json': {'version': '1.0.0'}, 'collections/shelf.json': shelf, 'info.ini': INFO})

    def test_rules(self):
        def mod(**logic):
            return {'mod.json': dict(RULES, logic=logic), 'info.ini': INFO}
        rule = {'on': ['save.loaded'], 'if': ['a > 1'], 'else': ['set a 1'] * 8}
        self.package(mod(rules=[rule] * 64))
        self.refused('rules must be a list of at most 64', mod(rules=[rule] * 65))
        self.refused('values must be an object', mod(values=[]))
        for part in ('x-note', 'feats'):   # the game would leave out all rules
            self.refused(f'does not know: {part}', mod(rules=[rule], **{part: {}}))
        self.refused('may have', mod(rules=[dict(rule, **{'x-note': 'a'})]))
        for why, r in {'needs "do" or "else"': {'on': 'save.loaded', 'do': []}, 'needs "on"': {'do': ['a']},
                       '"do" must be': {'on': 'x', 'do': ['a'] * 9}, '"else" must be': {'on': 'x', 'do': ['a'], 'else': 'b'},
                       'may have': {'on': 'x', 'do': ['a'], 'then': ['b']}, r'rules\[0\] may have': 'x'}.items():
            with self.subTest(why):
                self.refused(why, mod(rules=[r]))

    def test_settings(self):
        def mod(field=(), **page):
            f = {'id': 'mode', 'label': 'Mode', 'type': 'enum', 'default': 'a',
                 'options': [{'id': o, 'label': o} for o in 'abc'], **dict(field)}
            return {'mod.json': {'version': '1.0.0', 'settings': {'version': 2, 'id': 'options', 'title': 'Demo',
                                                                  'fields': [f], **page}}, 'info.ini': INFO}
        self.assertEqual(self.package(mod())['needs'], ['settings-pages'])
        on = [{'id': f'f{i}', 'label': 'On', 'type': 'bool', 'default': True} for i in range(9)]
        self.package(mod(fields=on[:8]))
        self.refused('list of 1 to 8', mod(fields=on))
        for why, m in {'settings.id': mod(id=None), 'settings.title': mod(title=''), 'no "." in ids': mod({'id': 'a.b'}),
                       'default must be the id': mod({'default': ['a']}), 'list of 2 to 8': mod({'options': []}),
                       'option a: label': mod({'options': [{'id': 'a'}, {'id': 'b'}]}), 'not both': mod(sections=[])}.items():
            with self.subTest(why):
                self.refused(why, m)
        self.package(mod(id='title'))
        self.package(mod(text={lang: {'title': 'T'} for lang in b.page.LANGS[:8]}))
        for why, m in {'keeps the id title': mod({'id': 'title'}), 'actions': mod(actions=[]), 'needs "version": 2': mod(version=1, text={}),
                       'at most 8 languages': mod(text={lang: {} for lang in b.page.LANGS}),
                       'does not know: aliases': mod({'aliases': ['a']})}.items():
            with self.subTest(why):
                self.refused(why, m)

        def sections(*got):
            m = mod(sections=list(got))
            del m['mod.json']['settings']['fields']
            return m
        three = [{'id': f's{i}', 'title': 'S', 'fields': on[i * 3:i * 3 + 3]} for i in range(3)]
        self.package(sections(*three[:2]))
        self.refused('at most 8 fields', sections(*three))
        self.refused('title', sections({'id': 's', 'fields': on[:1]}))
        self.refused('id of its own', sections(dict(three[0], id='f0')))

    def test_flags(self):
        def flags(v):
            return {'mod.json': {'version': '1.0.0', 'flags': v}, 'info.ini': INFO}
        self.assertEqual(self.package(flags([{'name': 'a'}]))['needs'], [])
        self.assertEqual(self.package(flags([{'answer': 'x'}, {'answer': '@setting:a'}]))['needs'],
                         ['flag-answers', 'setting-flags'])
        for v in (None, 5, True, {}):
            self.refused('must be a list', flags(v))

    def test_names_windows_cannot_have(self):
        for name in ('pictures/aux.png', 'pictures/nul/a.png', 'card/com1.x.jpg', 'pictures/a./b.png', 'collections/con.json'):
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, 'Windows'):   # Windows can't make them, so not in a folder
                    b.page.check_name(name)
        for mid in ('con', 'nul.x'):
            with self.assertRaisesRegex(ValueError, 'Windows'):
                b.check_package(Path(mid))
            with self.assertRaisesRegex(ValueError, 'Windows'):
                b.check_link(Path(f'{mid}.ini'))
        self.refused('Windows', self.lua(**{'pictures/com1.x.jpg': jpeg()}))
        self.package({'mod.json': dict(RULES, id='console'), 'info.ini': INFO}, 'console')

    def test_texts(self):
        self.refused('LF', self.lua(**{'main.lua': LUA.replace('\n', '\r\n')}))
        for why, line in {'https': 'homepage=javascript:alert(1)\n', 'longer than 199': f'homepage=https://e.com/{"a" * 200}\n',
                          'longer than 160': f'description.ru={"\u0414" * 81}\n', 'control': 'description.ru=a\u202eb\n'}.items():
            with self.subTest(why):
                self.refused(why, self.lua(**{'info.ini': INFO + line}))
        self.refused('control', self.lua(**{'info.ini': INFO.replace('One', 'One\u2028')}))
        self.refused('longer than 399', self.lua(**{'info.ini': INFO.replace('One', 'O' * 400)}))
        for c in '\x7f\x9f\u2066\u2069\u202e':
            self.refused('control', self.lua(**{'mod.ini': INI.replace('Demo', 'De' + c) % 1}))
        self.refused('needs author', self.lua(**{'info.ini': INFO.replace('Someone', ' ')}))

    def test_notes_and_numbers(self):
        card = {'x-a': {'b': 1}, 'tagline': 'T', 'links': {'x-b': 1}}
        e = self.package(self.lua(**{'mod.json': {'x-note': 'mine', 'card': card}}))
        self.assertEqual(e['about'], {'card': {'tagline': 'T', 'links': {}}})
        self.assertIsNotNone(e['_old'])
        for v in ('1e999', '-1e999', 'NaN', 'Infinity'):
            with self.subTest(v):
                self.refused('no number', self.lua(**{'mod.json': '{"x-a": %s}' % v}))

    def test_pictures_of_a_text(self):
        shown = '![](card/a.jpg)\n  ![b [c](card/d.png)\r\n![t]( pictures/1.jpg "T")\n'
        hidden = '```\n![](x)\n```\n~~~ a\n![](x)\n~~~\n<!--\n![](x)\n-->\n<!-- a --> ![](x)\n`![](x)`\na ![](x)\n![b](x) c\n![]\n'
        for text in (shown + hidden, hidden + shown, hidden + '<!-- never closed\n' + shown):
            self.assertEqual(b.page.doc_pictures(text.encode(), 'README.md'), ['card/a.jpg', 'card/d.png', 'pictures/1.jpg'])
        self.refused('byte-order mark', self.lua(**{'README.md': '\ufeff# Demo\n'}))
        self.refused('has 9 pictures', self.lua(**{'README.md': '![](card/a.jpg)\n' * 9}))
        start = time.perf_counter()
        for text in ('![](', '![', '![a](' + 'a' * 60000, '![](a.jpg)', '<!--\n', '```\n'):
            text = (text * 65536)[:65536]
            try:
                b.page.doc_pictures(text.encode(), 'README.md')
            except ValueError:
                pass
        self.assertLess(time.perf_counter() - start, 10)   # a pattern that tries every pair takes hours

    def test_links_empty_files_and_long_ids(self):
        with mock.patch.object(Path, 'is_symlink', return_value=True):
            self.refused('folder is a link', self.lua())
        self.refused('is empty', self.lua(**{'README.md': b''}))
        self.refused('names a picture twice', self.lua(**{'mod.json': {'card': {'gallery': ['pictures/1.jpg'] * 2}},
                                                          'pictures/1.jpg': jpeg()}))
        self.refused('all_or_nothing', {'mod.json': dict(RULES, all_or_nothing=1), 'info.ini': INFO})
        for n in (63, 64):
            files = {'mod.json': dict(RULES, id='a' * n), 'info.ini': INFO}
            self.package(files, 'a' * n) if n == 63 else self.refused('at most 63', files, 'a' * n)

    def test_counts(self):
        shelf = {'format': 1, 'id': 'shelf', 'name': 'Shelf', 'mods': ['a']}
        shelves = {f'collections/s{i}.json': shelf for i in range(5)}
        self.refused('at most 4', self.lua(**shelves))
        del shelves['collections/s4.json']
        self.package(self.lua(**shelves))
        docs = {f'{d}{lang}.md': 'x' for d in ('README', 'CHANGELOG') for lang in ['', *('.' + x for x in b.page.LANGS)]}
        pics = {f'pictures/{i}.jpg': jpeg() for i in range(26)}   # with the 3 of lua() and the 20 docs: 49
        self.refused('more than 48 files', self.lua(**docs, **pics))
        self.refused('larger than 65536', self.lua(**{'README.md': 'x' * 65537}))
        self.refused('larger than 65536', self.lua(**{'mod.json': '{"x-a": "' + 'x' * 65536 + '"}'}))

    def test_files_that_are_no_part_of_a_package(self):
        for name in ('romfs/bdat/a.json', 'native/a.dll', 'provider.ini', 'notes.txt', 'README.example.md', 'README.xx.md',
                     'pictures/A.jpg', 'pictures/a.webp', 'sub/main.lua', 'cheats/0123456789abcdef.txt', 'library.ini',
                     'pictures/a.exe', 'pictures/.a.jpg'):
            with self.subTest(name):
                self.refused('unexpected file', self.lua(**{name: b'x'}))

    def test_pictures(self):
        def mod(card=CARD, **pics):
            return self.lua(**{'mod.json': {'card': card}, **PICS, **pics})
        self.package(mod())
        self.refused('nothing shows', mod({}))
        self.refused('missing pictures', self.lua(**{'mod.json': {'card': CARD}}))
        self.refused('300 KB', mod(**{'pictures/cover.jpg': jpeg(size=300 * 1024 + 1)}))
        self.refused('500 KB', mod(**{'pictures/1.jpg': jpeg(size=500 * 1024 + 1)}))
        self.refused('at most 1280', mod(**{'pictures/cover.jpg': jpeg(1920, 1080)}))
        self.refused('16:9', mod(**{'pictures/1.jpg': jpeg(1000, 1000)}))
        self.refused('not a JPEG', mod(**{'pictures/1.jpg': b'GIF89a'}))
        many = {'README.md': ''.join(f'![](pictures/r{i}.jpg)\n' for i in range(8))}
        many.update({f'pictures/r{i}.jpg': jpeg(size=500 * 1024) for i in range(8)})
        self.package(mod(**many))
        many['pictures/1.jpg'] = jpeg(size=200 * 1024)
        self.refused('together', mod(**many))
        self.refused(r'must be a \.png or \.jpg', self.lua(**{'README.md': '![](https://e.com/a.jpg)'}))
        self.refused(r'must be a \.png or \.jpg', self.lua(**{'README.md': '![](pictures/../../a.jpg)'}))

    def test_mod_json_mistakes(self):
        for why, j in {'does not know: tag line': {'card': {'tag line': 'x'}}, 'one of: battle': {'card': {'category': 'x'}},
                       'longer than 160': {'card': {'tagline': 'x' * 161}}, 'https': {'card': {'video': 'http://e.com/a'}},
                       "can't have: tutorial": {'tutorial': {}}, 'differs from the folder': {'id': 'other'},
                       'different version': {'version': '2.0.0'}, 'different coop': {'coop': 'local'},
                       'hue': {'card': {'hue': 360}}, 'list of 0 to 8': {'depends': [{'id': 'a'}] * 9}}.items():
            with self.subTest(why):
                self.refused(why, self.lua(**{'mod.json': j}))
        self.refused('twice', self.lua(**{'mod.json': '{"card": {}, "card": {}}'}))
        self.refused('not JSON', self.lua(**{'mod.json': '{'}))
        for n in (40, 900, 9000):
            self.refused('nested too deep', self.lua(**{'mod.json': '{"x-a":' + '[' * n + ']' * n + '}'}))
        self.refused('byte-order mark', self.lua(**{'mod.json': b'\xef\xbb\xbf{}'}))
        self.refused('the game knows', {'mod.json': dict(RULES, requires=['mod-rulez']), 'info.ini': INFO})


class Lists(unittest.TestCase):
    def build(self, root):
        old = b.MODS, b.LINKS
        b.MODS, b.LINKS = root / 'mods', root / 'links'
        try:
            return b.build()
        finally:
            b.MODS, b.LINKS = old

    def test_a_script_requires_only_scripts_and_mods_holds_only_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for mid, files in (('one', {'mod.ini': (INI % 1).replace('demo', 'one') + 'requires=two\n', 'main.lua': LUA}),
                               ('two', {'mod.json': json.dumps(dict(RULES, id='two'))})):
                (root / 'mods' / mid).mkdir(parents=True)
                for name, data in dict(files, **{'info.ini': INFO}).items():
                    (root / 'mods' / mid / name).write_text(data, newline='\n')
            (root / 'mods' / '.gitattributes').write_text('*.md text eol=crlf\n')
            _, errors = self.build(root)
        self.assertEqual(len(errors), 2, errors)
        self.assertIn('.gitattributes: only folders', errors[0])
        self.assertIn('requires two, which is no Lua mod', errors[1])

    def test_a_mod_is_not_in_an_old_list_without_what_it_requires(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for mid, extra, api in (('one', 'requires=two\n', 1), ('two', '', 2), ('three', '', 1)):
                d = root / 'mods' / mid
                d.mkdir(parents=True)
                for name, data in (('mod.ini', (INI % api).replace('demo', mid) + extra), ('main.lua', LUA), ('info.ini', INFO)):
                    (d / name).write_text(data, newline='\n')
            mods, errors = self.build(root)
            got = {p.name: [m['id'] for m in json.loads(t)['mods']] for p, t in b.lists(mods).items()}
        self.assertEqual(errors, [])
        self.assertEqual(got, {'index.json': ['three'], 'index-3.json': ['three'], 'index-4.json': ['one', 'three', 'two']})

    def test_part_id_clashes_with_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'mods').mkdir()
            (root / 'links').mkdir()
            (root / 'links' / 'foo.ini').write_text(TOP + 'download=manual\n' + part('bar', SHA_A), encoding='utf-8')
            (root / 'links' / 'foo.bar.ini').write_text(
                TOP + f'url=https://e.com/a\nsha256={SHA_B}\nsize=10\n', encoding='utf-8')
            _, errors = self.build(root)
        self.assertTrue(any('foo.bar' in e and 'twice' in e for e in errors), errors)

    def test_repository_lists_are_current(self):
        mods, errors = b.build()
        self.assertEqual(errors, [])
        for path, text in b.lists(mods).items():
            self.assertEqual(path.read_text(encoding='utf-8'), text, f'{path.name}: run python tools/build_index.py')


if __name__ == '__main__':
    unittest.main()
