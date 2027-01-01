"""Tests for tools/build_index.py: what the entries of mods/ and links/ become, in which lists, and what is refused.

    python tools/build_index_test.py
"""
import contextlib
import hashlib
import io
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import zipfile
import zlib
from pathlib import Path
from unittest import mock

import build_index as b
import capabilities as c
import mod_zip as mz

SHA_A, SHA_B = 'a' * 64, 'b' * 64
TOP = ('name=Example\nversion=1\ndescription=One line.\nauthor=Someone\n'
       'homepage=https://www.nexusmods.com/xenobladechroniclesx/mods/1\n')
PAGE = 'https://www.nexusmods.com/xenobladechroniclesx/mods/1?tab=files&file_id='


def known(release='5.0.0', **more):
    """A copy of xcx-recomp's list as the tests want it, whatever the real one says: the names they use, all released, and made-up
    ones. more: entries by name, with _ for -."""
    names = {('capability', n): {'since': '0.1.0'} for n in (
        'answer-chest-bonus ask-chest-bonus chest-events creator-facial-hair creator-hairstyles flag-answers game-events mod-builds mod-rules mod-screens '
        'mod-tutorials patch-names row-keys row-like row-remove setting-flags setting-variants settings-pages wasm-draw wasm-mods').split()}
    names |= {('feature', n): {'since': '0.1.0'} for n in ('creator-facial-hair', 'creator-hairstyles', 'feats', 'positioning')}
    names |= {('build', 'facial-hair'): {'since': '0.1.0'}} | {('install', f'install-{i}'): {'since': '0.1.0'} for i in range(1, 5)}
    for name, e in more.items():
        names[e.get('kind', 'capability'), name.replace('_', '-')] = e
    return c.Known(json.dumps({'format': 1, 'release': release, 'names': [{'name': n, 'kind': k, **e} for (k, n), e in names.items()]}))


def setUpModule():
    b.page.use(known())


def part(pid, sha, extra=''):
    return (f'part.{pid}.name=Part {pid}\npart.{pid}.page={PAGE}1\npart.{pid}.file={pid}.rar\n'
            f'part.{pid}.sha256={sha}\npart.{pid}.size=10\n{extra}')


def jpeg(w=1280, h=720, size=0):
    """The start of a JPEG of that size: all the checks read of one."""
    head = b'\xff\xd8\xff\xc0' + struct.pack('>HBHH', 17, 8, h, w) + b'\x03' + b'\0' * 9
    return head + b'\0' * (size - len(head))


def png(w=64, h=64):
    """The start of a PNG, likewise."""
    return b'\x89PNG\r\n\x1a\n' + struct.pack('>I4sII', 13, b'IHDR', w, h)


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
        # the game installs a download of at most 1 GB; one the player fetches may be larger
        url, manual = (TOP + x + f'sha256={SHA_A}\nsize=' for x in ('url=https://gamebanana.com/dl/1\n', f'download=manual\npage={PAGE}1\nfile=a.rar\n'))
        self.assertEqual(self.link(url + f'{1 << 30}\n')['size'], 1 << 30)
        self.refused(url + f'{(1 << 30) + 1}\n')
        self.assertEqual(self.link(manual + f'{(1 << 30) + 1}\n')['size'], (1 << 30) + 1)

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

    def test_points(self):
        url = f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        two = 'point.2=Second.\npoint.1=First.\n'
        e = self.link(TOP + url + two + 'point.1.de=Eins.\npoint.2.de=Zwei.\ndescription.de=Eine Zeile.\n')
        self.assertEqual(e['about']['card'], {'points': ['First.', 'Second.'],
                                              'text': {'de': {'points': ['Eins.', 'Zwei.'], 'tagline': 'Eine Zeile.'}}})
        self.assertNotIn('about', e['_old'])
        self.link(TOP + url + ''.join(f'point.{i}={"x" * 160}\n' for i in range(1, 7)))
        for bad in ('point.7=x\n', 'point.0=x\n', 'point.2=x\n', 'point.1=' + 'x' * 161 + '\n', 'point.1=\n',
                    'point.1.xx=x\n', two + 'point.1.de=Eins.\n', 'point.1.de=Eins.\n', 'point.1=a\npoint.1=b\n'):
            with self.subTest(bad):
                self.refused(TOP + url + bad)

    def test_pictures_category_and_translations(self):
        self.pictures(cover=jpeg(), _1=jpeg(1920, 1080), _2=jpeg())
        url = f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        more = 'category=gear,visuals\ndescription.nl=E\u00e9n regel.\n'
        self.refused(TOP + url + more)   # whose pictures?
        e = self.link(TOP + url + more + 'pictures_from=Someone, on the mod\'s page\n')
        self.assertEqual(e['pictures']['path'], 'links/example')
        self.assertEqual([p['name'] for p in e['pictures']['gallery']], ['1.jpg', '2.jpg'])
        self.assertEqual(e['about']['card'], {'category': ['gear', 'visuals'],
                                              'text': {'nl': {'tagline': 'E\u00e9n regel.'}}})
        self.assertEqual(set(e['_old']) & {'about', 'pictures', 'needs', 'install'}, set())
        self.refused(TOP + url + 'category=weapons\n')
        (self.dir / 'example' / '2.jpg').rename(self.dir / 'example' / '3.jpg')
        self.refused(TOP + url + 'pictures_from=Someone\n')   # 1, 3

    def test_co_op_and_saves(self):
        url = f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        self.assertNotIn('about', self.link(TOP + url))
        e = self.link(TOP + url + 'coop=never\nsaves_need=none\n')
        self.assertEqual(e['about'], {'coop': 'never', 'saves_need': {'which': 'none'}})
        self.assertNotIn('about', e['_old'])   # the older lists have the mod as before
        for bad in ('coop=local\n', 'coop=\n', 'saves_need=every\n'):
            self.refused(TOP + url + bad)

    def test_no_game_files_or_a_newer_game_is_only_in_index_4(self):
        url = f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n'
        self.assertIsNone(self.link(TOP + url + 'gamefiles=no\n')['_old'])
        e = self.link(TOP + url + 'needs=mod-rules\n')
        self.assertEqual((e['needs'], e['_old']), (['mod-rules'], None))
        self.refused(TOP + url + 'needs=mod-rulez\n')

    def test_a_linked_mod_brings_no_module(self):
        for need in ('wasm-mods', 'wasm-draw', 'mod-screens'):
            self.refused(TOP + f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\ngamefiles=no\nneeds={need}\n')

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


def section(kind, body):
    return bytes([kind, len(body)]) + body


TYPES = b'\4\x60\0\0\x60\1\x7f\1\x7f\x60\2\x7f\x7f\0\x60\1\x7f\0'   # nothing; what draw, screen_input and screen_draw take and give
CODE = section(10, b'\4' + b'\2\0\x0b' * 4)   # a function of each, that does nothing


def module(imports=b'\1\4host\3now\0\0', exports=b'\2\6memory\2\0\4init\0\1', extra=b''):
    """A small module: one call of the game's, a function of each type, its memory and what goes out."""
    return (b'\0asm\1\0\0\0' + section(1, TYPES) + (section(2, imports) if imports else b'') + section(3, b'\4\0\1\2\3') +
            section(5, b'\1\1\1\2') + section(7, exports) + CODE + extra)


def calls(*names, first=1):
    """The export section of a module with its memory and these functions. first: how many calls it asks for."""
    return bytes([1 + len(names)]) + b'\6memory\2\0' + b''.join(bytes([len(n)]) + n.encode() + bytes([0, first + {'draw': 1, 'screen_input': 2, 'screen_draw': 3}.get(n, 0)]) for n in names)


WASM = module()
DRAWS = module(exports=calls('draw'))
PAGES = module(exports=calls('screen_open', 'screen_input', 'screen_draw'))
ALL = module(exports=calls('init', 'draw', 'screen_open', 'screen_input', 'screen_draw'))
TIP = jpeg(704, 400) + b'\xff\xd9'
WASM_JSON = {'id': 'demo', 'version': '1.0.0', 'script': 'main.wasm', 'requires': ['wasm-mods']}
BUILD = 'build=clang 23.1.4: clang --target=wasm32 -O2 src/main.c -o main.wasm box.wasm\n'
WORDS = {'format': 1, 'texts': {'title': 'Demo', 'page.1': 'One line,\nand another.'}}
TUTORIAL = {'tab': 'combat', 'title': 'title', 'pages': [{'picture': 'tutorial/1.jpg', 'text': 'page.1'}], 'opens': 'start'}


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
                            'README.pt.md': 'x', 'CHANGELOG.md': 'y', **PICS})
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
        self.assertEqual(self.package(self.lua(**{'mod.ini': INI % 1 + 'coop=never\n'}))['about'], {'coop': 'never'})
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
        self.refused('does not know: x-note', mod(rules=[rule], **{'x-note': {}}))   # the game would leave out all rules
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
        self.package(mod({'aliases': ['a' * 32] * 8}))
        self.package(mod(text={lang: {'title': 'T'} for lang in b.page.LANGS[:8]}))
        for why, m in {'keeps the id title': mod({'id': 'title'}), 'actions': mod(actions=[]), 'needs "version": 2': mod(version=1, text={}),
                       'at most 8 languages': mod(text={lang: {} for lang in b.page.LANGS}),
                       'does not know: alias$': mod({'alias': ['a']}), 'list of 0 to 8': mod({'aliases': ['a'] * 9}),
                       'aliases is longer than 32': mod({'aliases': ['a' * 33]}), 'aliases must be a text': mod({'aliases': ['']}),
                       'option of that id': mod({'aliases': ['a'], 'options': [{'id': o, 'label': o} for o in ('a', 'aliases')]})}.items():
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
                          'longer than 160': f'description.nl={"\u00e9" * 81}\n', 'control': 'description.nl=a\u202eb\n',
                          'unknown or malformed': 'description.ru=a\n'}.items():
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
        pics = {f'pictures/{i}.jpg': jpeg() for i in range(40)}   # with the 3 of lua() and the 22 docs: 65
        self.refused('more than 64 files', self.lua(**docs, **pics))
        art = {f'art/{i}.png': png() for i in range(62)}   # with the 2 others
        self.package({'mod.json': RULES, 'info.ini': INFO, **art})
        self.refused('more than 64 files', {'mod.json': RULES, 'info.ini': INFO, **art, 'art/a.png': png()})
        self.refused('larger than 65536', self.lua(**{'README.md': 'x' * 65537}))
        self.refused('larger than 65536', self.lua(**{'mod.json': '{"x-a": "' + 'x' * 65536 + '"}'}))

    def test_files_that_are_no_part_of_a_package(self):
        for name in ('native/a.dll', 'provider.ini', 'notes.txt', 'README.example.md', 'README.xx.md',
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
                       "can't have: builds": {'builds': 'facial-hair'}, 'differs from the folder': {'id': 'other'},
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

    def wasm(self, info='', **more):
        """A mod with a module, its source in src/."""
        return {'mod.json': WASM_JSON, 'main.wasm': WASM, 'src/main.c': 'int x;\n', 'info.ini': INFO + BUILD + info, **more}

    def linked(self, link):
        files = self.wasm(f'source={link}\n')
        del files['src/main.c']
        return files

    def test_a_webassembly_script(self):
        e = self.package(self.wasm(**{'src/lib/util.h': '#pragma once\n', 'src/Makefile': 'all:\n'}))
        self.assertEqual((e['kind'], e['install'], e['needs'], e['_old']), ('lua', 2, ['wasm-mods'], None))
        self.assertNotIn('gamefiles', e)
        self.assertEqual([f['name'] for f in e['files']], ['info.ini', 'main.wasm', 'mod.json'])   # players don't download src/
        self.assertEqual(self.package(self.lua())['install'], 1)

    def test_a_module_that_draws(self):
        alone = dict(RULES, draw='box.wasm', requires=['wasm-draw'])
        files = self.wasm(**{'mod.json': alone, 'box.wasm': DRAWS})
        del files['main.wasm']
        e = self.package(files)
        self.assertEqual((e['kind'], e['install'], e['gamefiles'], e['needs']), ('romfs', 2, 'no', ['mod-rules', 'wasm-draw']))
        two = ['wasm-mods', 'wasm-draw']
        both = dict(WASM_JSON, draw='box.wasm', requires=two)
        self.assertEqual(self.package(self.wasm(**{'mod.json': both, 'box.wasm': DRAWS}))['kind'], 'lua')
        self.package(self.wasm(**{'mod.json': dict(WASM_JSON, draw='main.wasm', requires=two), 'main.wasm': ALL}))
        # a Lua script and a module that draws
        self.package(self.wasm(**{'mod.json': dict(WASM_JSON, script='main.lua', draw='main.wasm', requires=two[1:]), 'main.lua': LUA, 'main.wasm': DRAWS}))
        self.refused('"draw" needs "requires"', self.wasm(**{'mod.json': dict(both, requires=['wasm-mods']), 'box.wasm': DRAWS}))
        self.refused('does not export draw', self.wasm(**{'mod.json': both, 'box.wasm': WASM}))
        self.refused('no function of a script', self.wasm(**{'main.wasm': DRAWS}))

    def test_a_page_in_the_menu(self):
        menu = {'list': 'intel', 'label': '{title}', 'screen': 'main.wasm'}
        j = {'id': 'demo', 'version': '1.0.0', 'menu': menu, 'requires': ['mod-screens']}
        files = lambda j, **more: self.wasm(**{'mod.json': j, 'main.wasm': PAGES, 'text/en.json': WORDS, **more})
        e = self.package(files(j))
        self.assertEqual((e['kind'], e['install'], e['needs'], e['gamefiles']), ('romfs', 2, ['mod-screens'], 'no'))
        self.assertIn('text/en.json', [f['name'] for f in e['files']])
        e = self.package(files(dict(j, script='main.wasm', requires=['wasm-mods', 'mod-screens']), **{'main.wasm': ALL}))
        self.assertEqual(e['kind'], 'lua')
        self.refused('"menu" needs "requires"', files(dict(j, requires=['wasm-mods'])))
        self.refused('does not export screen_draw, screen_input, screen_open', files(j, **{'main.wasm': WASM}))
        self.refused('must be a text as it is', files(dict(j, menu=dict(menu, label='{name}'))))
        for bad, why in ((dict(menu, list='story'), 'menu.list'), (dict(menu, label=''), 'menu.label'), (dict(menu, screen='main.lua'), 'must name'),
                         (dict(menu, screen='a.wasm'), 'not in the mod'), ({'list': 'intel', 'label': 'x'}, 'must name'), ('main.wasm', 'an object'),
                         (dict(menu, icon='x'), 'does not know')):
            with self.subTest(bad):
                self.refused(why, files(dict(j, menu=bad)))
        self.refused('without escapes', files(json.dumps(j).replace('"screen"', '"scree\\u006e"')))

    def test_texts_and_a_tutorial(self):
        j = dict(RULES, tutorial=TUTORIAL, requires=['mod-tutorials'])
        files = lambda j=j, **more: {'mod.json': j, 'info.ini': INFO, 'text/en.json': WORDS, 'tutorial/1.jpg': TIP, **more}
        less = lambda name: {k: v for k, v in files().items() if k != name}
        e = self.package(files(**{'text/de.json': {'format': 1, 'texts': {'title': 'Beispiel'}},
                                  'text/words.json': {'format': 1, 'words': {'TRAVEL': {'table': 'A72ADBD0', 'row': 254, 'en': 'Travel'}}}}))
        self.assertEqual((e['kind'], e['install'], e['needs'], e['_old']), ('romfs', 2, ['mod-rules', 'mod-tutorials'], None))
        self.assertEqual(self.package({'main.lua': LUA, 'info.ini': INFO, 'mod.json': dict(j, script='main.lua'), 'text/en.json': WORDS, 'tutorial/1.jpg': TIP}, )['kind'], 'lua')
        self.refused('text/en.json is missing', dict(less('text/en.json'), **{'text/de.json': WORDS}))
        self.refused('must be the name of a text', less('text/en.json'))
        self.refused('must name a file of the mod', less('tutorial/1.jpg'))
        self.refused('on no page', files(**{'tutorial/2.jpg': TIP}))
        for data in (jpeg(1280, 720), jpeg(704, 400).replace(b'\xff\xc0', b'\xff\xc2'), b'\x89PNG\r\n', TIP + bytes(500 * 1024)):
            self.refused('baseline JPEG of 704 x 400', files(**{'tutorial/1.jpg': data}))
        self.refused('a text that text/en.json', files(**{'text/de.json': {'format': 1, 'texts': {'other': 'x'}}}))
        for t, why in (({'format': 2, 'texts': {}}, '"format" must be 1'), ({'format': 1, 'texts': []}, 'must be an object'),
                       ({'format': 1, 'texts': {'A': 'x'}}, 'is no name'), ({'format': 1, 'texts': {'title': 5}}, 'must be a text'),
                       ({'format': 1, 'texts': {'title': 'a\u202eb'}}, 'control character'), ({'format': 1, 'words': {}}, 'does not know')):
            with self.subTest(t):
                self.refused(why, files(**{'text/en.json': t}))
        for w in ({'table': 'x', 'row': 1, 'en': 'a'}, {'table': 'A72ADBD0', 'row': -1, 'en': 'a'}, {'table': 'A72ADBD0', 'row': 1}):
            self.refused('text/words.json', files(**{'text/words.json': {'format': 1, 'words': {'A': w}}}))
        for tip, why in ((dict(TUTORIAL, tab='x'), 'tutorial.tab'), (dict(TUTORIAL, pages=[]), 'tutorial.pages'), (dict(TUTORIAL, opens='now'), 'tutorial.opens'),
                         (dict(TUTORIAL, title='no'), 'tutorial.title'), (dict(TUTORIAL, pages=[{'text': 'page.1', 'picture': 'pictures/1.jpg'}]), 'must name a file')):
            with self.subTest(tip):
                self.refused(why, files(dict(j, tutorial=tip)))
        for name in ('text/ru.json', 'text/nl.json', 'text/pt.json', 'text/DE.json', 'text/a/en.json', 'tutorial/1.png', 'tutorial/A.jpg'):
            self.refused('unexpected file', files(**{name: b'x'}))
        self.refused('no effect beside a mod.ini', self.lua(**{'text/en.json': WORDS}))
        self.refused('no effect beside a mod.ini', self.lua(**{'mod.json': {'tutorial': TUTORIAL}}))

    def test_what_the_game_does_not_run(self):
        for exports in (calls('_start'), calls('init', '__heap_base'), calls('init', 'init')):
            self.refused('which the game does not use', self.wasm(**{'main.wasm': module(exports=exports)}))
        self.package(self.wasm(**{'main.wasm': module(exports=calls('init', 'on_enemy_defeated', 'on_chest_dropped'))}))
        self.refused('asks for host.evil', self.wasm(**{'main.wasm': module(imports=b'\1\4host\4evil\0\0')}))
        memory = section(5, b'\1\1\1\2')
        for body in (b'\1\0\1', b'\1\1\1\x11', b'\1\1\3\2', b'\2\1\1\2\1\1\2', b'\0'):
            self.refused('one memory with a largest size', self.wasm(**{'main.wasm': WASM.replace(memory, section(5, body))}))
        self.package(self.wasm(**{'main.wasm': WASM.replace(memory, section(5, b'\1\1\1\x10'))}))

    def test_modules_the_game_refuses(self):
        self.refused('has part of a page', self.wasm(**{'main.wasm': module(exports=calls('init', 'screen_draw'))}))
        self.refused('host.now twice', self.wasm(**{'main.wasm': module(imports=b'\2\4host\3now\0\0\4host\3now\0\0')}))
        def code(*sizes):
            size = lambda n: bytes([n & 127 | 128, n >> 7 & 127 | 128, n >> 14])
            sizes += (3,) * (4 - len(sizes))
            body = size(len(sizes)) + b''.join(size(n) + bytes(n) for n in sizes)
            return WASM.replace(CODE, b'\x0a' + size(len(body)) + body)
        self.package(self.wasm(**{'main.wasm': code(b.BODY_LIMIT, 5)}))
        self.refused('more than 32 KB', self.wasm(**{'main.wasm': code(b.BODY_LIMIT + 1)}))
        self.refused('more than 256 KB', self.wasm(**{'main.wasm': code(*[b.BODY_LIMIT] * 8)}))
        self.refused('cut off', self.wasm(**{'main.wasm': WASM.replace(CODE, b'\x0a\3\1\5\0')}))

    def test_a_module_of_another_form(self):
        """As runtime/wasm_check.c of the game: what goes out has to be there, and take and give what the game's calls do."""
        wasm = lambda data: self.wasm(**{'main.wasm': data})
        out = lambda tail: module(exports=b'\2\6memory\2\0' + tail)
        for tail in (b'\4init\0\2', b'\x0bscreen_draw\0\2'):
            self.refused('takes or gives other values', wasm(out(tail)))
        for tail in (b'\4init\0\0', b'\4init\0\5', b'\4init\0\x63'):   # the game's own call, and none
            self.refused('cut off or damaged', wasm(out(tail)))
        for tail in (b'\4init\3\1', b'\4init\2\0'):
            self.refused('exports init, which', wasm(out(tail)))
        self.refused('exports memory, which', wasm(WASM.replace(b'\6memory\2\0', b'\6memory\2\5')))
        self.refused(r'exports \?::error::hi, which', wasm(out(b'\x0c\n::error::hi\0\1')))
        self.refused(r'asks for host.\?\[0m, which', wasm(module(imports=b'\1\4host\4\x1b[0m\0\0')))
        self.refused('cut off or damaged', wasm(WASM.replace(CODE, section(10, b'\1\2\0\x0b'))))
        self.refused('cut off or damaged', wasm(WASM.replace(CODE, section(10, CODE[2:] + b'\0'))))
        self.refused('cut off or damaged', wasm(module(imports=b'\1\4host\3now\0\4')))
        self.refused('cut off or damaged', wasm(WASM.replace(section(1, TYPES), b'\1\xff\xff\xff\xff\x7f')))
        self.refused('local variables', wasm(WASM.replace(CODE, section(10, b'\4' + b'\2\0\x0b' * 3 + b'\6\1\xe9\7\x7f\x0b\0'))))
        many = lambda n: bytes([n & 127 | 128, n >> 7])
        for kind, body, what in ((1, many(257), 'function types'), (3, many(1001), 'functions'), (4, b'\1\x70\0' + many(1025), 'table entries'),
                                 (4, b'\2', 'tables'), (6, many(257), 'globals'), (9, many(1001), 'segments')):
            with self.subTest(what):
                self.refused(f'has [0-9]+ {what}, more than', wasm(b'\0asm\1\0\0\0' + section(kind, body)))

    def test_what_the_game_would_show_broken(self):
        j = dict(RULES, tutorial=TUTORIAL, requires=['mod-tutorials'])
        def files(page='x', lang='en', tip=TIP, name='tutorial/1.jpg', words=None):
            texts = {'title': 'Demo', 'page.1': 'x'}
            out = {'mod.json': dict(j, tutorial=dict(TUTORIAL, pages=[{'picture': name, 'text': 'page.1'}])), 'info.ini': INFO, name: tip,
                   'text/en.json': {'format': 1, 'texts': texts}}
            out[f'text/{lang}.json'] = {'format': 1, 'texts': dict(texts, **{'page.1': page})}
            return dict(out, **({'text/words.json': {'format': 1, 'words': {w: {'table': 'A72ADBD0', 'row': 1, 'en': 'a'} for w in words}}} if words else {}))
        for good in (files('x' * 511), files('a\nb\nc'), files('{BTN_A} {TRAVEL}', words=['TRAVEL']), files(name='tutorial/' + 'a' * 66 + '.jpg')):
            self.package(good)
        self.package(files('x' * 494 + '{BTN_A}'))
        self.package(files('x' * 510 + '{TRAVEL}', words=['TRAVEL']))
        for title in ('a\nb', 'x' * 512):
            bad = files()
            bad['text/en.json'] = {'format': 1, 'texts': {'title': title, 'page.1': 'x'}}
            self.refused('is the title of the tutorial, with at most 1 line and', bad)
        for lang in ('en', 'de'):
            for page in ('x' * 512, 'a\nb\nc\nd', 'x' * 495 + '{BTN_A}'):
                self.refused(f'text/{lang}.json: "page.1" is a page of the tutorial', files(page, lang))
            self.refused('has {TRAVEL}', files('{TRAVEL}', lang))
        self.refused('baseline JPEG', files(tip=jpeg(704, 400)))
        self.refused('must name a file', files(name='tutorial/' + 'a' * 67 + '.jpg'))
        self.refused('tutorial', {'mod.json': dict(RULES, tutorial=None), 'info.ini': INFO})

    def test_a_text_too_long_with_its_words(self):
        def files(text):
            return {'mod.json': RULES, 'info.ini': INFO, 'text/en.json': {'format': 1, 'texts': {'a': text}},
                    'text/words.json': {'format': 1, 'words': {'W': {'table': 'A72ADBD0', 'row': 1, 'en': 'w' * 127}}}}
        for good in ('x' * 2046, 'x' * 1919 + '{W}'):
            self.package(files(good))
        for bad in ('x' * 2047, 'x' * 1920 + '{W}'):
            self.refused('2046', files(bad))

    def test_an_escape_the_game_would_not_read(self):
        """The same key elsewhere in the file is no excuse; one in a place the game reads as JSON is fine."""
        whole = json.dumps(WASM_JSON)
        for decoy in ('"card": {"tagline": "a"}, ', '"x-a": {"script": "main.wasm", "requires": ["wasm-mods"]}, '):
            for a, c in (('"script"', '"scrip\\u0074"'), ('main.wasm', 'm\\u0061in.wasm'), ('wasm-mods', 'wasm\\u002dmods')):
                with self.subTest((decoy, c)):
                    self.refused('without escapes', self.wasm(**{'mod.json': '{' + decoy + whole.replace(a, c)[1:]}))
        self.refused('without escapes', self.wasm(**{'mod.json': whole[:-1] + ', "coop": "loc\\u0061l"}'}))
        self.package(self.wasm(**{'mod.json': dict(WASM_JSON, name='A "quoted" name')}))
        self.refused('without escapes', self.wasm(**{'main.wasm': ALL, 'mod.json': dict(
            WASM_JSON, requires=['wasm-mods', 'mod-screens'], menu={'list': 'intel', 'label': 'The "Map"', 'screen': 'main.wasm'})}))

    def test_what_is_wrong_with_a_module(self):
        self.refused('not a WebAssembly module', self.wasm(**{'main.wasm': b'MZ' + bytes(20)}))
        self.refused('larger than 1 MB', self.wasm(**{'main.wasm': WASM + bytes(b.WASM_LIMIT)}))
        for extra in (b'\x0b.debug_line', b'\x10sourceMappingURL'):
            self.refused('has debug information', self.wasm(**{'main.wasm': module(extra=section(0, extra))}))
        self.refused('does not use', self.wasm(**{'main.wasm': module(extra=section(0, b'\4junkMZ'))}))
        self.package(self.wasm(**{'main.wasm': module(extra=section(0, b'\4name') + section(0, b'\x09producers'))}))
        self.package(self.wasm(**{'main.wasm': module(imports=b'', exports=calls('init', first=0))}))
        for data in (WASM[:-1], WASM + b'\1', WASM + b'\1\xff\xff\xff\xff\xff', WASM + b'\0\2\5a', WASM + section(99, b''),
                     WASM + section(10, b'\0'), WASM + section(1, b'\0'), module(imports=b'\2\4host\3now\0\0'),
                     module(exports=b'\3\6memory\2\0\4init\0\1')):
            self.refused('cut off or damaged', self.wasm(**{'main.wasm': data}))
        self.refused('asks for env.now', self.wasm(**{'main.wasm': module(imports=b'\1\3env\3now\0\0')}))
        self.refused('asks for host.mem', self.wasm(**{'main.wasm': module(imports=b'\1\4host\3mem\2\0\1')}))
        for exports in (b'\1\4init\0\1', b'\1\6memory\2\0'):
            self.refused('must export', self.wasm(**{'main.wasm': module(exports=exports)}))
        self.refused('must export', self.wasm(**{'main.wasm': WASM[:8]}))
        self.refused('unexpected file', self.wasm(**{'a' * 59 + '.wasm': WASM}))
        long = 'a' * 58 + '.wasm'
        files = self.wasm(**{'mod.json': dict(WASM_JSON, script=long), long: WASM,
                             'info.ini': INFO + BUILD.replace('main.wasm', long)})
        del files['main.wasm']
        self.package(files)
        whole = json.dumps(WASM_JSON)
        for a, c in (('main.wasm', '\\u006dain.wasm'), ('"script"', '"scrip\\u0074"'), ('wasm-mods', 'wasm\\u002dmods')):
            self.refused('without escapes', self.wasm(**{'mod.json': whole.replace(a, c)}))
        self.refused('neither as "script" nor as "draw" or the "screen"', self.wasm(**{'other.wasm': WASM}))
        self.refused('not in the mod', self.wasm(**{'mod.json': dict(WASM_JSON, script='other.wasm')}))
        self.refused('"draw" must name', self.wasm(**{'mod.json': dict(WASM_JSON, draw='main.lua')}))
        self.refused('"draw" must name', self.wasm(**{'mod.json': dict(WASM_JSON, draw=['main.wasm'])}))
        self.refused('one script', self.wasm(**{'main.lua': LUA}))
        self.refused('"api": 2', self.wasm(**{'mod.json': dict(WASM_JSON, api=1)}))
        self.refused('"requires": ."wasm-mods"', self.wasm(**{'mod.json': dict(WASM_JSON, requires=['game-events'])}))
        self.refused('without a mod.ini', self.lua(**{'main.wasm': WASM}))
        for name in ('Box.wasm', 'lib/main.wasm', 'main.dll', 'main.so', 'mods-built/main.dll'):
            with self.subTest(name):
                self.refused('unexpected file', self.wasm(**{name: WASM}))

    def test_the_source_of_a_module(self):
        sha = 'a1' * 20
        commit = f'https://github.com/someone/mod/tree/{sha}'
        self.assertEqual(self.package(self.linked(commit))['install'], 2)
        for link in (commit + '/../main', commit + '/a/./b', f'https://github.com/a/../tree/{sha}', commit + '/..'):
            self.refused('one commit', self.linked(link))
        for link in (commit + '/wasm', f'https://github.com/a/b/commit/{sha}', f'https://gitlab.com/a/b/c/-/tree/{sha}',
                     f'https://codeberg.org/a/b/src/commit/{sha}/x'):
            self.package(self.linked(link))
        for link in ('https://github.com/a/b/tree/main', f'https://github.com/a/b/tree/main#{sha}', commit[:-1], commit + 'a',
                     f'https://github.com/a/b/tree/main?at={sha}', f'https://github.com/a/b/tree/main/{sha}', commit + '?x=1',
                     f'https://github.com/a/b/blob/main/{sha}/x.c', f'https://example.com/{sha}.zip', commit + '#x',
                     f'https://github.com@example.com/a/b/tree/{sha}', commit.replace('https', 'http')):
            with self.subTest(link):
                self.refused('link to one commit', self.linked(link))
        without = self.wasm()
        del without['src/main.c']
        self.refused('needs its source', without)
        self.refused('not both', self.wasm(f'source={commit}\n'))
        self.refused('build=', self.wasm(**{'info.ini': INFO}))
        self.refused('not a text', self.wasm(**{'src/tool.exe': b'MZ\xff\xfe'}))
        for c in ('\0', '\x1b[2K', '\b', '\u202e', '\u2066'):
            self.refused('control character', self.wasm(**{'src/a.c': f'int a;{c}\n'}))
        self.package(self.wasm(**{'src/a.c': '\tint a;   // \u00fc\n'}))
        for build in ('build=clang\n', 'build=clang: clang src/main.c -o main.wasm\n', 'build=clang 23.1.4\n'):
            self.refused("compiler's version", self.wasm(**{'info.ini': INFO + build}))
        self.refused('link a larger source', self.wasm(**{'src/big.c': 'x' * b.SRC_LIMIT}))
        self.refused('link a larger source', self.wasm(**{f'src/{i}.c': 'x' for i in range(b.SRC_FILES)}))
        self.refused('Windows line endings', self.wasm(**{'src/a.c': 'a\r\n'}))
        self.refused('belong to a mod with a .wasm', self.lua(**{'src/a.c': 'a'}))
        self.refused('belong to a mod with a .wasm', self.lua(**{'info.ini': INFO + BUILD}))

    def test_names_that_differ_only_in_case(self):
        class Entry:   # as a folder of Linux lists them; Windows can't hold both
            def __init__(self, name): self.name = name
            def relative_to(self, _): return Path(self.name)
            def is_symlink(self): return False
            def is_dir(self): return self.name.endswith('b')
            def is_file(self): return not self.is_dir()
            def read_bytes(self): return b'x'
        for names in (('src/main.c', 'src/Main.c'), ('src/lib', 'src/Lib')):
            folder = mock.Mock(is_symlink=lambda: False, rglob=lambda _, n=names: [Entry(x) for x in n])
            with self.assertRaisesRegex(ValueError, 'only in case'):
                b.package_files(folder)


TABLE = {'patch': True, 'rows': [{'$id': 12, 'Price': 500}, {'$name': 'own', '$like': 7, 'Level': 52, 'Text': 'A line of my own.'}]}
GROUPS = {'groups': [{'name': 'pack', 'like': 120, 'enemies': [['@row:own', 100]], 'count': 2, 'points': [{'x': 1, 'y': 2.5, 'z': 3}] * 2}]}


def xpatch(*ops, version=1, size=None, source=100):
    """A file patch of these parts: (offset, length) of the game's copy, bytes of its own, or the name of a number of 4 bytes."""
    out, made = b'', 0
    for op in ops:
        made += op[1] if isinstance(op, tuple) else 4 if isinstance(op, str) else len(op)
        out += (struct.pack('<BII', 1, *op) if isinstance(op, tuple) else struct.pack('<BBBB', 3, 4, 0, len(op)) + op.encode() if isinstance(op, str) else
                struct.pack('<BI', 2, len(op)) + op)
    return b'XPAT' + struct.pack('<IIQIQ', version, source, 0, made if size is None else size, 0) + out


class Patches(unittest.TestCase):
    """Way 4: a mod with patches of the game's files, artwork, or a feature of the game's own code."""
    package, refused, wasm = Packages.package, Packages.refused, Packages.wasm

    def mod(self, files=(), **more):
        return {'mod.json': {'version': '1.0.0', **more}, 'info.ini': INFO, **dict(files)}

    def test_who_gets_it(self):
        table = {'romfs/bdat/common/FLD_GameCondition.json': TABLE}
        way = lambda e: (e['install'], e['kind'], e.get('gamefiles'), e['_old'])
        self.assertEqual(way(self.package(self.mod(table))), (4, 'romfs', None, None))
        self.assertEqual(way(self.package(self.mod({**table, 'main.lua': LUA}, script='main.lua'))), (4, 'lua', None, None))
        self.assertEqual(way(self.package(self.wasm(**table))), (4, 'lua', None, None))
        self.assertEqual(way(self.package(self.mod(features=['feats']))), (4, 'romfs', 'no', None))
        self.assertEqual(way(self.package(self.mod({'art/frame/a.png': png()}, flags=[]))), (4, 'romfs', 'no', None))
        self.assertEqual(way(self.package(self.mod(positions={'back': [6]}))), (1, 'romfs', 'no', None))
        self.assertEqual(way(self.package(self.mod(build='facial-hair', requires=['mod-builds']))), (1, 'romfs', 'no', None))
        self.assertEqual({f['name'] for f in self.package(self.mod(table))['files']}, {'mod.json', 'info.ini', *table})
        ini = {'mod.ini': INI % 1, 'main.lua': LUA, 'info.ini': INFO}
        for more, why in ((table, 'with a mod.ini'), ({'art/a.png': png()}, 'with a mod.ini'), ({'mod.json': {'features': ['feats']}}, 'no effect'),
                          ({'mod.json': {'positions': {'back': [6]}}}, 'no effect'), ({'mod.json': {'build': 'facial-hair', 'requires': ['mod-builds']}}, 'no effect')):
            self.refused(why, {**ini, **more})
        self.refused('does nothing', self.mod({'art/a.png': png()}))

    def test_names(self):
        # the names of xcx-recomp's tests/mods_manager_test.py (test_what_an_entry_of_way_4_may_hold)
        def takes(name):
            try:
                b.page.check_name(name)
            except ValueError:
                return False
            return len(name) <= b.page.PATH_LIMIT and (b.page.is_patch(name) or b.page.is_artwork(name))
        for name in ('romfs/a/b.c/D_-.xpatch', 'romfs/mod.json', 'romfs/model/a.json', 'romfs/a/mod/b.json', 'romfs/console.json', 'romfs/com.json',
                     'romfs/com10.json', 'romfs/_a.json', 'art/romfs.png', 'art/my-romfs/a.png', 'art/a.b/c.png', 'art/a-1.jpg', 'romfs/' + 'a' * 85 + '.json'):
            self.assertTrue(takes(name), name)
        for name in ('romfs/../a.json', 'romfs/./a.json', 'romfs/.a.json', 'romfs/a/.b/c.json', 'romfs/a./b.json', 'romfs//a.json', 'romfs/a.json/', 'romfs/.json',
                     'romfs/a.bdat', 'romfs/a.JSON', 'romfs/a', 'romfs/a.json\n', 'romfs/a b.json', 'romfs/a\\b.json', 'romfs/\u00e9.json', 'romfs/a:b.json',
                     'romfs/con.json', 'romfs/AUX/a.json', 'romfs/a/Nul.x.json', 'romfs/com1.xpatch', 'romfs/LPT9.json', 'romfs/a.alias', 'romfs/mod/a.json',
                     'romfs/MOD/a.json', 'Romfs/a.json', 'a.xpatch', 'romfs/' + 'a' * 86 + '.json', 'art/A.png', 'art/a.json', 'art/../a.png', 'art/.a.png',
                     'art/a.png\n', 'art/con.png', 'art/a./b.png', 'art/b/romfs/a.png', 'art/romfs/a.png', 'art', 'romfs'):
            self.assertFalse(takes(name), name)
        for name in ('romfs/bdat/common/a.bdat', 'romfs/chr/a.wimdo', 'romfs/mod/bdat/common/a.json', 'art/romfs/a.png', 'art/A.png'):
            self.refused('unexpected file', self.mod({name: b'x'}, flags=[]))

    def test_places_in_romfs(self):
        patch = xpatch((0, 9), b'mine')
        for name, data in (('romfs/bdat/us/common_ms/a.json', TABLE), ('romfs/gimmick/1501/arrangement_enemypopdata/a.json', GROUPS), ('romfs/script/us/a.sb.xpatch', patch),
                           ('romfs/a.xpatch', patch)):
            self.package(self.mod({name: data}))
        for name, data in (('romfs/a.json', TABLE), ('romfs/bdat/a.json', TABLE), ('romfs/bdat/xx/common_ms/a.json', TABLE), ('romfs/bdat/us/a/b/c.json', TABLE), ('romfs/Bdat/common/a.json', TABLE), ('romfs/bdat/common/a.xpatch', patch), ('romfs/Bdat/common/a.xpatch', patch),
                           ('romfs/gimmick/1501/arrangement_itempopdata/a.json', GROUPS), ('romfs/gimmick/arrangement_enemypopdata/a.json', GROUPS),
                           ('romfs/zone/a.json', {'runs': []})):
            with self.subTest(name):
                self.refused('romfs/ holds', self.mod({name: data}))

    def test_tables(self):
        table = lambda t: self.mod({'romfs/bdat/common/a.json': t})
        rows = lambda *r: table({'patch': True, 'rows': list(r)})
        self.package(rows({'$id': 1, '$remove': True}, {'$of': 'other/row', 'a': '@row:own'}, {'<554EE944>': 1.5}))
        for t in ({'rows': TABLE['rows']}, dict(TABLE, patch=1), dict(TABLE, patch=False)):
            self.refused('needs "patch": true', table(t))
        self.refused('does not know: schema', table(dict(TABLE, schema=[])))
        self.refused('does not know: table', table(dict(TABLE, table='New')))
        self.refused('list of 1 to', table({'patch': True, 'rows': []}))
        self.refused('row 1 must be an object', rows({'a': 1}, 5))
        self.refused(r'row 0 has \$copy', rows({'$copy': 1}))
        for v in ({'a': 1}, [1], None, True):
            self.refused('no number or text', rows({'a': v}))
        self.package(rows({'$name': 'n' * 95, 'a': 'two\nlines'}, {'$key': 'k', '$like': 0}, {'$remove': True, '<554EE944>': 'KEY'}, {'$remove': True, '$id': 3, 'label': 'a'}, {'$of': 'o' * 64 + '/' + 'n' * 95, 'a': 1}, {'$id': 4, '$remove': False, 'a': 1}))
        for bad, why in (({'$id': 'x'}, 'number of a row'), ({'$id': 1.0}, 'number of a row'), ({'$id': -4}, 'number of a row'), ({'$id': True}, 'no number'), ({'$like': '7'}, 'number of a row'),
                         ({'$name': 5}, 'must be a text'), ({'$key': ''}, 'must be a text'), ({'$name': 'n' * 96}, 'longer than 95'), ({'$of': 'row'}, 'mod id'), ({'$of': '/row'}, 'mod id'), ({'$of': 'other/row', '$name': 'a'}, 'of another mod'),
                         ({'$id': 1, '$name': 'a'}, r'\$name can.t go with \$id'), ({'$id': 1, '$like': 2}, r'\$like can.t go with \$id'), ({'$remove': True, '$key': 'a'}, r'can.t go with \$remove'),
                         ({'$id': 1, '$remove': 'yes'}, 'true or false'), ({'$id': 1, '$remove': {'a': ['b']}}, 'true or false'), ({'$id': 1, '$remove': True, 'a': 1, 'b': 1, 'c': 1}, 'nothing else'), ({'$key': 'k' * 96}, 'longer than 95'), ({'$of': 'other/' + 'n' * 96}, 'mod id'), ({'$of': 'o' * 65 + '/n'}, 'mod id'), ({'$of': 'other/row', '$like': 1, 'a': 1}, 'of another mod'), ({'$of': 'other/row'}, 'of another mod'), ({'$remove': True}, 'nothing else'),
                         ({'a': 'x\0'}, 'can.t read'), ({'a': '\ud800'}, 'can.t read'), ({'a': 10 ** 21}, 'no number the game'), ({'$copy': 1}, r'has \$copy')):
            with self.subTest(bad):
                self.refused(why, rows(bad))

    def test_groups(self):
        group = lambda **more: self.mod({'romfs/gimmick/1501/arrangement_enemypopdata/a.json': {'groups': [{**GROUPS['groups'][0], **more}]}})
        self.package(group(like=0))
        for like in (None, -1, 65536, True, '1', 1.0):
            self.refused('needs "like"', group(like=like))
        self.refused('points', group(points=[]))
        self.refused('must be an object', group(points=[1]))
        p = {'x': 1, 'y': 2, 'z': 3}
        self.package(group(name='n' * 32, enemies=[[2051, 100], ['@row:ice drifter', 50], [1, 0]], count=65535, level=[60, 60], words={'0': 1, '37': 4294967295},
                           points=[dict(p, rx=0, ry=-1.5, rz=2, size=5, kind=1, type=2, like=65535), dict(p, size=[1, 2.5, 3]), p]))
        for more, why in ((dict(name='n' * 33), 'longer than 32'), (dict(name=5), 'must be a text'), (dict(enemies='junk'), 'list of 1 to 3'), (dict(enemies=[]), 'list of 1 to 3'),
                          (dict(enemies=[[1, 1]] * 4), 'list of 1 to 3'), (dict(enemies=[5]), 'pairs'), (dict(enemies=[[1]]), 'pairs'), (dict(enemies=[['a line', 1]]), 'pairs'), (dict(enemies=[[1, -1]]), 'pairs'),
                          (dict(count=0), 'count'), (dict(count=65536), 'count'), (dict(count='2'), 'count'), (dict(level=[5]), 'level'), (dict(level=[5, 4]), 'level'), (dict(level=[0, 65536]), 'level'),
                          (dict(words=['x']), 'must be an object'), (dict(words={'38': 1}), 'does not know: 38'), (dict(words={'1': 'a'}), 'whole numbers')):
            with self.subTest(more):
                self.refused(why, group(**more))
        for bad in ({}, {'x': 1, 'y': 2}, dict(p, x='1'), dict(p, y=True), dict(p, z=1e39), dict(p, ry=None), dict(p, size=[1, 2]), dict(p, size='1'), dict(p, kind=1.5), dict(p, type=-1), dict(p, like=65536), dict(p, dialogue='a')):
            with self.subTest(bad):
                self.refused('point', group(points=[p, bad]))
        self.refused('does not know: extra', group(extra=1))
        self.refused('does not know: records', self.mod({'romfs/gimmick/1501/arrangement_enemypopdata/a.json': dict(GROUPS, records=[])}))

    def test_file_patches(self):
        patch = lambda data: self.mod({'romfs/a.sb.xpatch': data})
        self.package(patch(xpatch((0, 100), b'\r\n', (50, 50))))   # not a text: any bytes
        self.package(patch(xpatch((0, 10), '@flag:own', version=2)))
        named = lambda width, order: xpatch((0, 10), version=2, size=10 + width) + struct.pack('<BBBB', 3, width, order, 9) + b'@flag:own'
        for width, order in ((2, 0), (2, 1), (4, 1)):
            self.package(patch(named(width, order)))
        for width, order in ((1, 0), (3, 0), (8, 0), (4, 2)):
            self.refused('damaged', patch(named(width, order)))
        for whole in (xpatch(b'a' * 60000), xpatch((5, 0), b'a')):
            self.refused('is a whole file', patch(whole))
        huge = lambda size: xpatch((0, size), source=size)
        self.package(patch(huge((1 << 30) - 1)))
        self.refused('damaged', patch(huge(1 << 30)))
        self.refused('not a file patch', patch(b'SBSB' + bytes(60)))
        self.refused('not a file patch', patch(xpatch(b'a', version=3)))
        good = xpatch((0, 10), b'mine')
        for bad in (good[:-1], good + b'\0', xpatch((0, 1), size=2), xpatch((90, 11)), xpatch('@flag:own'), xpatch('@row:own', version=2), xpatch('@flag:a\n', version=2),
                    good + b'\2\xff\xff\xff\xff'):
            self.refused('damaged', patch(bad))

    def test_sizes(self):
        big = lambda n: {'patch': True, 'rows': [{'a': 'x' * n}]}
        size = 64 * 1024 - len(json.dumps(big(0)))
        full = {f'romfs/bdat/common/{i}.json': big(size) for i in range(4)}
        self.package(self.mod(full))
        self.refused('256 KB together', self.mod({**full, 'romfs/a.xpatch': xpatch(b'a')}))
        self.refused('larger than 64 KB', self.mod({'romfs/bdat/common/a.json': big(size + 1)}))
        self.refused('500 KB', self.mod({'art/a.jpg': jpeg(size=500 * 1024 + 1)}, flags=[]))
        self.refused('not a PNG', self.mod({'art/a.png': b'x'}, flags=[]))
        self.refused('together', self.mod({f'art/{i}.jpg': jpeg(size=500 * 1024) for i in range(9)}, flags=[]))   # art/ counts as the pictures do

    def test_what_a_review_is_told(self):
        files = self.mod({'romfs/bdat/common/a.json': dict(TABLE, rows=[{'<554EE944>': 'KEY', 'b': '@ a line', 'c': '@row:own', 'd': '@row: a line'}, *TABLE['rows']]),
                          'romfs/gimmick/1501/arrangement_enemypopdata/a.json': GROUPS, 'romfs/a.xpatch': xpatch((0, 9), b'mine')})
        for row, changed in (({'$id': 1}, 1), ({'a': 'KEY'}, 1), ({'$name': 'a'}, 0), ({'$key': 'a'}, 0), ({'$like': 1}, 0), ({'$of': 'other/row', 'a': 1}, 0)):
            self.assertIn(f' {changed} rows that may', self.package(self.mod({'romfs/bdat/common/a.json': {'patch': True, 'rows': [row]}}))[b.PATCHES])
        said = 'romfs/ has 3 files: 3 rows of tables, at most 4 columns in one, 4 texts, 2 rows that may change one of the game\'s; 1 enemy groups at 2 points; 4 of the 13 bytes that file patches make are the mod\'s own'
        entry = self.package(files)
        self.assertEqual(entry[b.PATCHES], said)
        out = io.StringIO()
        with mock.patch.object(b, 'build', lambda: ([entry], [])), mock.patch.object(sys, 'argv', ['x', '--check']), contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(b.main(), 1)   # the list lacks it
        self.assertIn(f'mods/demo: {said}\n', out.getvalue())
        err = io.StringIO()
        with mock.patch.object(b, 'build', lambda: ([], ['a\n::error::x'])), mock.patch.object(sys, 'argv', ['x', '--check']), contextlib.redirect_stderr(err):
            self.assertEqual(b.main(), 1)
        self.assertEqual(err.getvalue(), 'a?::error::x\n')
        self.assertNotIn(b.PATCHES, b.lists([entry])[b.INDEX4])

    def test_features(self):
        creator = ['creator-facial-hair', 'creator-hairstyles']
        self.package(self.mod(features=list(b.page.FEATURES), requires=creator))
        for f in creator:
            self.package(self.mod(features=[f], requires=[f]))
            self.refused(f'feature {f} needs "requires"', self.mod(features=[f], requires=[c for c in creator if c != f]))
        for bad, why in ((['made-up'], "the game doesn't have it"), ([5], "doesn't have it"), ([], 'list of 1 to 8'), ('feats', 'list of 1 to 8'), (['feats'] * 2, 'names one twice')):
            self.refused(why, self.mod(features=bad))
        for part in ('"features": ["feat\\u0073"]', '"positions": {"b\\u0061ck": [5]}', '"requires": ["mod-builds"], "build": "facial-h\\u0061ir"'):
            self.refused('without escapes', {'mod.json': '{"version": "1.0.0", %s}' % part, 'info.ini': INFO})

    def test_builds_and_positions(self):
        self.refused('needs "requires"', self.mod(build='facial-hair'))
        self.refused('one of: facial-hair', self.mod(build='made-up', requires=['mod-builds']))
        self.package(self.mod(positions={'back': [1, 2047], 'side': [5]}))
        for bad in ({}, {'back': []}, {'back': [0]}, {'back': [2048]}, {'back': [True]}, {'back': [5.0]}, {'back': [5], 'side': [5]}, {'back': 5}, {'front': [5]}, []):
            with self.subTest(bad):
                self.refused('positions', self.mod(positions=bad))
        for name in ('creator-hairstyles', 'creator-facial-hair', 'answer-chest-bonus', 'ask-chest-bonus'):
            self.assertEqual(self.package(self.mod(requires=[name], flags=[]))['needs'], [name])

    def test_categories(self):
        self.package(self.mod(flags=[], card={'category': ['progress', 'content']}))

    def test_answers_and_tables(self):
        logic = lambda **l: self.mod(logic={'values': {'chain': {}}, **l})
        needs = lambda **answer: self.package(logic(tables={'levels': [[0, 0], [5, 10]]}, answers={'chest-bonus': answer}))['needs']
        self.assertEqual(needs(**{'from': 'chain', 'through': 'levels'}), ['answer-chest-bonus', 'mod-rules'])
        self.assertEqual(needs(**{'from': 'min(chain, 30 - ask.bonus)'}), ['answer-chest-bonus', 'ask-chest-bonus', 'mod-rules'])
        self.package(logic(answers={'chest-bonus': {'from': 'a' * 512}}))
        self.refused('longer than 512', logic(answers={'chest-bonus': {'from': 'a' * 513}}))
        self.package(logic(tables={f't{i}': [[k, 4294967295] for k in range(32)] for i in range(8)}))
        for t in ([], [[1, 0]], [[0, 0], [0, 1]], [[0, 0], [5, 1], [4, 2]], [[0]], [[0, -1]], [[0, 1 << 32]], [[0, 1.5]], [[False, 1]], [5], {}, [[k, 0] for k in range(33)]):
            with self.subTest(t):
                self.refused('logic.tables', logic(tables={'t': t}))
        for name in ('A', '', 'event.a', 'a' * 48):
            self.refused('no name for a table', logic(tables={name: [[0, 0]]}))
        self.refused('at most 8', logic(tables={f't{i}': [[0, 0]] for i in range(9)}))
        for a, why in (({'made-up': {'from': 'chain'}}, 'one of: chest-bonus'), ({'chest-bonus': {}}, '"from" must be'), ({'chest-bonus': 5}, 'must be an object'),
                       ({'chest-bonus': {'from': 'chain', 'through': 'no'}}, 'one of logic.tables'), ({'chest-bonus': {'from': 'chain', 'to': 'a'}}, 'does not know')):
            self.refused(why, logic(answers=a))

    def test_feats(self):
        record = {'id': 'kills', 'name': {'en': 'Defeated', 'nl': 'Verslagen'}, 'desc': 'd' * 191, 'goals': [1, 2, 3, 4]}
        feats = lambda **f: self.mod(logic={'feats': {'title': 'T' * 63, 'compact': True, 'records': [record], **f}})
        one = lambda **r: feats(records=[{**record, **r}])
        self.package(feats())
        self.package(feats(records=[dict(record, id=f'r{i}') for i in range(8)]))
        for why, m in {'list of 1 to 8': feats(records=[dict(record, id=f'r{i}') for i in range(9)]), '"title" .en. must be a text': feats(title=''),
                       'title.* longer than 63': feats(title='T' * 64), 'compact': feats(compact=1), 'does not know: icon': feats(icon='a'),
                       'must be in English': one(name={'nl': 'a'}), 'at most 10 languages': one(name={lang: 'a' for lang in ('en', *b.page.LANGS)}),
                       'desc.* longer than 191': one(desc='d' * 192), 'id of its own': feats(records=[record] * 2), 'of at most 24': one(id='a' * 25)}.items():
            with self.subTest(why):
                self.refused(why, m)
        whole = json.dumps({'version': '1.0.0', 'logic': feats(title='a "b" \\u00e9 \u00e9')['mod.json']['logic']}, ensure_ascii=False)
        self.package({'mod.json': whole, 'info.ini': INFO})
        for bad in (whole.replace('\u00e9', '\\u00e9'), whole.replace('Defeated', 'De\\nfeated'), whole.replace('Defeated', 'De\\/feated')):
            self.refused('no escapes but', {'mod.json': bad, 'info.ini': INFO})
        noted = lambda text: {'mod.json': text.replace('{', '{"x-\\u00fc": 1, ', 1), 'info.ini': INFO}
        self.package(noted(whole))
        self.refused('no escapes but', noted(whole.replace('\u00e9', '\\u00e9')))
        self.refused('no escapes but', {'mod.json': whole.replace('"logic"', '"log\\u0069c"'), 'info.ini': INFO})
        for part in ('if', 'do', 'else'):
            self.refused(f'"{part}" can.t have', self.mod(logic={'rules': [{'on': 'save.loaded', 'do': ['toast hi'], part: ['toast "hi"']}]}))
        for goals in ([1, 2, 3], [0, 1, 2, 3], [1, 2, 2, 3], [1, 2, 3, '4'], [1, 2, 3, 1 << 32], None):
            self.refused('goals', one(goals=goals))


PIN = f'homepage=https://example.com/mods/1\nurl=https://example.com/dl/1\nsha256={SHA_A}\nsize=10\n'


class GameFiles(unittest.TestCase):
    """A mod whose program is here and whose game files are in a zip on its author's page."""
    package, refused, wasm = Packages.package, Packages.refused, Packages.wasm

    def lua(self, info=PIN, **more):
        return {'mod.json': {'id': 'demo', 'version': '1.0.0', 'script': 'main.lua'}, 'main.lua': LUA, 'info.ini': INFO + info, **more}

    def test_the_entry(self):
        pin = {'url': 'https://example.com/dl/1', 'sha256': SHA_A, 'size': 10}
        e = self.package(self.lua())
        self.assertEqual((e['kind'], e['install'], e['zip'], e['_old'], e['homepage']), ('lua', 3, pin, None, 'https://example.com/mods/1'))
        self.assertFalse({'url', 'sha256', 'size', 'gamefiles'} & set(e))
        e = self.package(self.wasm(PIN))
        self.assertEqual((e['kind'], e['install'], e['zip']), ('lua', 3, pin))
        e = self.package({'mod.json': {'version': '1.0.0', 'name': 'Demo'}, 'info.ini': INFO + PIN})   # files alone, with a page here
        self.assertEqual((e['kind'], e['install'], e['zip'], 'gamefiles' in e), ('romfs', 3, pin, False))
        self.assertNotIn('zip', self.package(self.lua('')))

    def test_what_is_wrong_with_the_lines(self):
        for line in PIN.splitlines()[1:]:
            self.refused('go together', self.lua(PIN.replace(line + '\n', '')))
        self.refused('needs homepage', self.lua(PIN.partition('\n')[2]))
        for was, now, why in (('https://example.com/dl', 'http://example.com/dl', 'https'), (SHA_A, 'A' * 64, 'sha256'), ('size=10', 'size=0', 'size'),
                              ('size=10', 'size=1e3', 'size'), ('size=10', f'size={(1 << 30) + 1}', 'the zip may have at most 1 GB'), ('/dl/1', '/dl/\x1b[2J', 'https'), ('/dl/1', '/dl/\xe9', 'https')):
            self.refused(why, self.lua(PIN.replace(was, now)))
        self.package(self.lua(PIN.replace('size=10', f'size={1 << 30}')))
        self.refused('mod.ini can', {'mod.ini': INI % 2, 'main.lua': LUA, 'info.ini': INFO + PIN})
        self.refused('unknown or malformed', self.lua(PIN + 'archive=rar\n'))
        for more in ({'romfs/bdat/a/b.json': TABLE}, {'art/a.png': png()}, {'mod.json': {'version': '1.0.0', 'script': 'main.lua', 'features': ['feats']}}):
            self.refused('in a zip can', self.lua(**more))

    def test_variants(self):
        def mod(v, info=PIN):
            fields = [dict(FIELD, id='timer', type='enum', default='ds', options=[{'id': i, 'label': i} for i in ('ds', 'wiiu')]), dict(FIELD, id='scene'), dict(FIELD, id='live', applies='live')]
            return self.lua(info, **{'mod.json': {'version': '1.0.0', 'script': 'main.lua', 'variants': v, 'settings': {'version': 2, 'id': 'options', 'title': 'Demo', 'fields': fields}}})
        FIELD = {'label': 'A', 'type': 'bool', 'default': True, 'applies': 'next-start'}
        good = {'when': 'timer=wiiu', 'romfs': 'variants/timer-wiiu', 'x-note': 1}
        self.assertEqual(self.package(mod([good]))['needs'], ['setting-variants'])
        self.package(mod([dict(good, when='scene=false')]))
        self.refused('can.t have: variants', mod([good], ''))
        for change in ({'when': 'timer'}, {'when': 'A=b'}, {'when': 'timer=1'}, {'when': 'live=true'}, {'when': 5}, {'romfs': 'romfs/a'}, {'romfs': 'variants'}, {'romfs': 'variants/A'}, {'romfs': 'variants/a.'},
                       {'romfs': 'variants/../a'}, {'romfs': 'variants/aux'}, {'romfs': 'variants/a/b/c/d'}, {'more': 1}):
            self.refused('varian|Windows', mod([{**good, **change}]))
        self.refused('0 to 8', mod([good] * 9))

    def test_a_new_zip_needs_a_new_version(self):
        entry = lambda version='1', sha='a', **more: dict({'id': 'm', 'path': 'mods/m', 'version': version, 'zip': {'sha256': sha}}, **more)
        was = json.dumps({'mods': [entry()]})
        self.assertEqual(b.unseen_zips([entry()], was), [])
        self.assertEqual(b.unseen_zips([entry('2', 'b')], was), [])
        self.assertEqual(b.unseen_zips([entry(id='new', sha='b')], was), [])
        self.assertIn('didn\'t', b.unseen_zips([entry(sha='b')], was)[0])
        self.assertEqual(b.unseen_zips([entry(sha='b')], 'no list'), [])
        self.assertEqual(b.unseen_zips([entry(sha='b')], json.dumps({'mods': [], 'waiting': [entry()]})), [])
        with tempfile.TemporaryDirectory() as tmp:   # the check of a pull request, against the list before it
            path = Path(tmp) / 'was.json'
            path.write_text(was, encoding='utf-8')
            for sha, code in (('a', 0), ('b', 1)):
                with mock.patch.object(b, 'build', lambda: ([entry(sha=sha, **{b.OLD: None})], [])), mock.patch.object(b, 'lists', lambda mods: {}), \
                        mock.patch.object(sys, 'argv', ['x', '--check', '--was', str(path)]), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(b.main(), code)


class Zips(unittest.TestCase):
    """tools/mod_zip.py: what an install takes from a zip."""
    def zip(self, *names, **how):
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', how.get('method', zipfile.ZIP_DEFLATED)) as z:
            for n in names:
                z.writestr(n, b'data of a file ' * 9)
        return out.getvalue()

    def read(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'a.zip').write_bytes(data)
            return mz.read(Path(tmp) / 'a.zip')[0]

    def refused(self, why, data):
        with self.assertRaisesRegex(ValueError, why):
            self.read(data)

    def test_what_is_taken(self):
        own = ['M/mod.json', 'M/main.lua', 'M/a.wasm', 'M/cheats/a.txt', 'M/text/en.json', 'M/tutorial/1.jpg', 'M/card/a.png', 'M/x.dll', 'read me.txt', 'minimap/b.json']
        taken, left = self.read(self.zip(*own, 'M/', 'M/RomFS/bdat/a.bdat', 'M/minimap/a.json', 'M/Mapscreen/b.json', 'M/collectopedia/c.png', 'M/variants/v/a.bdat', 'M/art/d.png'))
        self.assertEqual(sorted(taken.values()), ['art/d.png', 'collectopedia/c.png', 'mapscreen/b.json', 'minimap/a.json', 'romfs/bdat/a.bdat', 'variants/v/a.bdat'])
        self.assertEqual(left, own)
        self.assertEqual(self.read(self.zip('romfs/mod/chr/a'))[0], {'romfs/mod/chr/a': 'romfs/chr/a'})
        self.assertEqual(self.read(self.zip('romfs/mod'))[0], {'romfs/mod': 'romfs/mod'})
        self.assertEqual(self.read(self.zip('contents/0100453019AA8000/romfs/a'))[0], {'contents/0100453019AA8000/romfs/a': 'romfs/a'})

    def test_what_is_refused(self):
        for why, names in (('no romfs', ['mod.json', 'chr/a']), ('no romfs', ['romfs/']), ('file named romfs', ['romfs/a', 'b/romfs']), ('several places', ['a/romfs/x', 'b/romfs/x']), ('another game', ['0100000000010000/romfs/a']),
                           ('same file twice', ['romfs/a', 'romfs/A']), ('same file twice', ['romfs/a', 'art/x', 'Art/X']), ('no manager', ['romfs/a', '../b']),
                           ('no manager', ['romfs/a', '/b']), ('no manager', ['romfs/a', 'c:/b']), ('no manager', ['romfs/aux.txt']), ('no manager', ['romfs/a./b']), ('too long', ['romfs/' + 'a' * 1020])):
            with self.subTest(names=[n[:30] for n in names]):
                self.refused(why, self.zip(*names))
        self.refused('compressed', self.zip('romfs/a', method=zipfile.ZIP_LZMA))
        good = self.zip('romfs/a')
        self.refused('not a zip', b'no archive' * 9)
        self.refused('empty', b'')
        self.refused('encrypted', good.replace(b'PK\1\2\x14\x03\x14\0\0\0', b'PK\1\2\x14\x03\x14\0\1\0').replace(b'PK\1\2\x14\0\x14\0\0\0', b'PK\1\2\x14\0\x14\0\1\0'))
        self.refused('Zip64', good[:-22] + b'PK\6\7' + bytes(16) + good[-22:])
        at = good.index(b'romfs/a') + 9
        self.refused('damaged|read', good[:at] + bytes([good[at] ^ 0x55]) + good[at + 1:])
        self.refused('read|not a zip', good[:-30])
        # what the readers of zips see differently
        two = self.zip('romfs/a', 'art/b')
        end = two.rindex(b'PK\5\6')
        first = int.from_bytes(two[end + 16:end + 20], 'little')
        entry = two[first:first + 46 + 7]
        self.refused('damaged', two[:end + 10] + b'\1\0' + two[end + 12:])
        self.refused('no file', two[:end] + entry + two[end:])
        self.refused('no file', b'PK\3\4 and more' + good)
        self.refused('no file', good + b'more')
        self.refused('a file and a folder', self.zip('romfs/x', 'romfs/X/y'))
        self.refused('a file and a folder', self.zip('romfs/x', 'romfs/x/'))
        self.refused('two spellings', self.zip('\xc4/romfs/a', '\xe4/art/b'))
        self.refused('__MACOSX', self.zip('M/romfs/a', '__MACOSX/M/romfs/._a'))
        self.refused('too long', self.zip('romfs/a', 'b/' * 128 + 'c'))
        self.refused('same file twice', good[:0] + self.zip('romfs/a', 'b/', 'c/').replace(b'c/', b'b/'))
        self.refused('too long', self.zip('romfs/a', 'b' * 256))
        self.refused('too long', self.zip('romfs/a', '\xe9' * 128))   # 256 bytes
        at = two.rindex(b'PK\1\2') + 42   # where the second file is
        self.refused('Zip64', two[:at] + b'\xff' * 4 + two[at + 4:])
        self.refused('read|damaged', two[:at] + struct.pack('<I', len(two) - 3) + two[at + 4:])
        empty = bytearray(self.zip('romfs/a', 'docs/'))   # an odd entry that no install takes
        at = empty.rindex(b'PK\1\2')
        struct.pack_into('<H', empty, at + 10, 8)
        struct.pack_into('<IIII', empty, at + 12, 0, 0, 0, 0)
        self.assertEqual(self.read(bytes(empty))[0], {'romfs/a': 'romfs/a'})
        for method, sizes in ((zipfile.ZIP_DEFLATED, (134, 136)), (zipfile.ZIP_STORED, (134, 136))):   # says another size than it has, with the checksum of as much
            for size in sizes:
                lies = bytearray(self.zip('romfs/a', method=method))
                at = lies.index(b'PK\1\2')
                struct.pack_into('<I', lies, at + 16, zlib.crc32((b'data of a file ' * 9)[:size]))
                struct.pack_into('<I', lies, at + 24, size)
                self.refused('size', bytes(lies))
        named = self.zip('romfs/a', 'L\xe9eme.txt')
        self.assertEqual(self.read(named)[1], ['L\xe9eme.txt'])
        at = named.rindex(b'PK\1\2')
        self.refused('marked as UTF-8', named[:at + 9] + b'\0' + named[at + 10:])

    def test_the_command(self):
        data = self.zip('romfs/a', 'variants/v/a', 'main.lua')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'mods' / 'demo'
            folder.mkdir(parents=True)
            info = INFO + PIN.replace(SHA_A, hashlib.sha256(data).hexdigest()).replace('size=10', f'size={len(data)}')
            mod = {'version': '1.0.0', 'script': 'main.lua', 'variants': [{'when': 'on=true', 'romfs': 'variants/v'}], 'settings': {
                'version': 2, 'id': 'options', 'title': 'Demo', 'fields': [{'id': 'on', 'label': 'On', 'type': 'bool', 'default': True, 'applies': 'next-start'}]}}
            for name, text in (('info.ini', info), ('main.lua', LUA), ('mod.json', json.dumps(mod))):
                (folder / name).write_text(text, newline='\n')
            (Path(tmp) / 'a.zip').write_bytes(data)

            def run(arg, sent=data, at='https://example.com/a.zip'):
                reply = io.BytesIO(sent)
                reply.geturl = lambda: at
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(b, 'MODS', folder.parent), mock.patch.object(mz.urllib.request, 'urlopen', lambda *a, **k: reply), \
                        contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    return mz.main([arg]), out.getvalue() + err.getvalue()
            code, said = run('demo')
            self.assertEqual(code, 0, said)
            self.assertIn('Installed from the zip: 2\n  romfs/a\n  variants/v/a\nLeft out: 1\n  main.lua\n', said)
            code, said = run(str(Path(tmp) / 'a.zip'))
            self.assertEqual((code, said.splitlines()[-2:]), (0, info.splitlines()[-2:]), said)
            for sent, at, why in ((data + b'x', 'https://a/', 'larger'), (data[:-1], 'https://a/', 'bytes'), (data[:-1] + b'x', 'https://a/', 'another file'), (data, 'http://a/', 'without https')):
                code, said = run('demo', sent, at)
                self.assertTrue(code == 1 and why in said, said)
            self.assertEqual(run('../demo')[0], 1)
            folder.rename(folder.with_name('demo.zip'))   # an id, not a file
            folder = folder.with_name('demo.zip')
            self.assertIn('Installed from the zip: 2', run('demo.zip')[1])
            (folder / 'mod.json').write_text(json.dumps(mod).replace('variants/v', 'variants/w'))
            self.assertIn('no files for: variants/w', run('demo.zip')[1])


class Withdrawn(unittest.TestCase):
    """withdrawn/: the records of mods taken out of the library."""
    RECORD = 'name=Gone\ndate=2000-02-29\nreason=broken\n'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.patched = mock.patch.multiple(b, MODS=self.root / 'mods', LINKS=self.root / 'links',
                                           WITHDRAWN=self.root / 'withdrawn')
        self.patched.start()
        for folder in ('mods', 'links', 'withdrawn'):
            (self.root / folder).mkdir()
        self.mod('hosted')
        self.put('links/linked.ini', TOP + f'url=https://e.com/a\nsha256={SHA_A}\nsize=10\n')
        self.put('links/parted.ini', TOP + 'download=manual\n' + part('one', SHA_B))

    def tearDown(self):
        self.patched.stop()
        self.tmp.cleanup()

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def mod(self, mid, requires=''):
        for name, text in (('mod.ini', (INI % 1).replace('demo', mid) + requires), ('main.lua', LUA), ('info.ini', INFO)):
            self.put(f'mods/{mid}/{name}', text)

    def records(self, **files):
        """The "withdrawn" of index-4.json and the errors, with these records in withdrawn/."""
        for path in (self.root / 'withdrawn').iterdir():
            path.unlink()
        for name, text in files.items():
            self.put(f'withdrawn/{name.replace("__", ".")}.ini', text)
        mods, errors = b.build()
        return json.loads(b.lists(mods)[b.INDEX4]).get('withdrawn'), errors

    def refused(self, why, text, name='gone'):
        _, errors = self.records(**{name: text})
        self.assertTrue(len(errors) == 1 and why in errors[0], (why, errors))

    def test_no_records_no_key_and_no_folder_needed(self):
        self.assertEqual(self.records(), (None, []))
        (self.root / 'withdrawn').rmdir()
        mods, errors = b.build()
        self.assertEqual((errors, 'withdrawn' in b.lists(mods)[b.INDEX4]), ([], False))

    def test_the_records(self):
        got, errors = self.records(
            gone=self.RECORD + 'note=It freezes.\nnote.de=Es h\u00e4ngt.\n',
            parted__old=self.RECORD + 'part=old\n',
            parted__one=self.RECORD + 'part=one\nversions=0.9,0.8\n',
            hosted=self.RECORD.replace('broken', 'author') + 'versions=0.9.0\n',
            linked=self.RECORD + 'versions=0.9 beta\n',
            left__out__dots=self.RECORD)
        self.assertEqual(errors, [])
        day = {'reason': 'broken', 'date': '2000-02-29'}
        self.assertEqual(got, [
            {'id': 'gone', **day, 'note': {'en': 'It freezes.', 'de': 'Es h\u00e4ngt.'}},
            {'id': 'hosted', 'reason': 'author', 'date': '2000-02-29', 'versions': ['0.9.0']},
            {'id': 'left.out.dots', **day},   # no part=: one mod, dots and all
            {'id': 'linked', **day, 'versions': ['0.9 beta']},
            {'id': 'parted', 'part': 'old', **day},
            {'id': 'parted', 'part': 'one', **day, 'versions': ['0.9', '0.8']}])
        mods, _ = b.build()
        for path, text in b.lists(mods).items():
            self.assertEqual('withdrawn' in json.loads(text), path == b.INDEX4)

    def test_a_withdrawn_mod_is_not_listed(self):
        self.refused('still listed', self.RECORD, 'hosted')
        self.refused('still listed', self.RECORD, 'linked')
        self.refused('still listed', self.RECORD, 'parted')
        self.refused('still listed', self.RECORD + 'part=one\n', 'parted__one')
        self.refused('still listed', self.RECORD, 'parted__one')   # part= forgotten

    def test_versions_belong_to_a_listed_mod(self):
        old = 'versions=0.9.0\n'
        self.refused('is not listed', self.RECORD + old)
        self.refused('is not listed', self.RECORD + old + 'part=two\n', 'parted__two')
        self.refused("a part's record has part=", self.RECORD + old, 'parted__one')
        self.refused('the listed version', self.RECORD + 'versions=0.9.0,1.0.0\n', 'hosted')
        self.refused('the listed version', self.RECORD + 'versions=1\n', 'linked')
        self.assertEqual(self.records(hosted=self.RECORD + 'versions=0.9\n')[1], [])   # from when it was a link
        self.refused('exact versions', self.RECORD + 'versions=0.8, 0.9\n', 'linked')
        self.refused('must be a text', self.RECORD + 'versions=\n', 'linked')
        self.refused('must be a text', self.RECORD + 'versions=0.9,\n', 'linked')
        self.refused('twice', self.RECORD + 'versions=0.9,0.9\n', 'linked')

    def test_what_is_wrong_with_a_record(self):
        for why, text in (('name must be', self.RECORD.replace('name=Gone\n', '')),
                          ('reason must be', self.RECORD.replace('reason=broken\n', '')),
                          ('reason must be', self.RECORD.replace('broken', 'old')),
                          ('date must be', self.RECORD.replace('date=2000-02-29\n', '')),
                          ('date must be', self.RECORD.replace('2000-02-29', '2001-02-29')),
                          ('date must be', self.RECORD.replace('2000-02-29', '20000229')),
                          ('part= is', self.RECORD + 'part=one\n'),
                          ('part= is', self.RECORD + 'part=\n'),
                          ('longer than 160', self.RECORD + 'note=' + 'n' * 161 + '\n'),
                          ('longer than 160', self.RECORD + 'note=a\nnote.ja=' + '\u0414' * 81 + '\n'),
                          ('control', self.RECORD + 'note=a\u202eb\n'),
                          ('needs note=', self.RECORD + 'note.de=Nur so.\n'),
                          ('unknown or malformed', self.RECORD + 'note=a\nnote.xx=b\n'),
                          ('unknown or malformed', self.RECORD + 'instead=hosted\n'),
                          ('twice', self.RECORD + 'reason=saves\n'),
                          ('larger than', self.RECORD + '#' * b.WITHDRAWN_LIMIT)):
            self.refused(why, text)
        self.refused('valid id', self.RECORD, 'Gone')
        with self.assertRaisesRegex(ValueError, 'Windows'):   # Windows can't make it, so not in a folder
            b.check_withdrawal(Path('aux.ini'), {}, set())
        self.records()   # clears the folder
        self.put('withdrawn/readme.txt', 'x')
        self.assertIn('only <id>.ini', b.build()[1][0])

    def test_nothing_listed_needs_or_names_a_withdrawn_mod(self):
        self.mod('needs', 'requires=gone\n')
        _, errors = self.records(gone=self.RECORD)
        self.assertIn('mods/needs: requires gone, which is withdrawn', errors)
        self.mod('needs')
        self.put('mods/needs/collections/set.json', json.dumps({'format': 1, 'id': 'set', 'name': 'Set',
                                                            'mods': ['hosted', {'id': 'gone', 'version': '>=1'}, 'parted.old']}))
        self.put('mods/needs/mod.json', json.dumps({'id': 'needs', 'version': '1.0.0'}))
        _, errors = self.records(gone=self.RECORD, parted__old=self.RECORD + 'part=old\n')
        self.assertEqual(errors, [f'mods/needs: collections/set.json names {x}, which is withdrawn' for x in ('gone', 'parted.old')])
        self.assertEqual(self.records(hosted=self.RECORD + 'versions=0.9.0\n')[1], [])   # a version only: still there to name
        (self.root / 'mods/needs/collections/set.json').unlink()
        self.put('mods/needs/mod.json', json.dumps({'id': 'needs', 'version': '1.0.0', 'depends': [{'id': 'gone'}]}))
        self.assertEqual(self.records(gone=self.RECORD)[1], ['mods/needs: requires gone, which is withdrawn'])

    def test_the_parts_of_a_withdrawn_entry_are_withdrawn_too(self):
        (self.root / 'links/parted.ini').unlink()
        self.mod('needs')
        self.put('mods/needs/collections/set.json', json.dumps({'format': 1, 'id': 'set', 'name': 'Set', 'mods': ['parted.one']}))
        self.assertEqual(self.records(parted=self.RECORD)[1], ['mods/needs: collections/set.json names parted.one, which is withdrawn'])

    def test_without_a_folder_of_mods_or_with_a_file_for_the_records(self):
        for path in sorted((self.root / 'mods').rglob('*'), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        (self.root / 'mods').rmdir()
        got, errors = self.records(hosted=self.RECORD)
        self.assertEqual((errors, [r['id'] for r in got]), ([], ['hosted']))
        (self.root / 'withdrawn/hosted.ini').unlink()
        (self.root / 'withdrawn').rmdir()
        self.put('withdrawn', 'x')
        self.assertEqual(b.build()[1], ['withdrawn: must be a folder'])

    def test_at_most_256_records(self):
        many = {f'gone-{i}': self.RECORD for i in range(b.WITHDRAWN_MOST)}
        self.assertEqual(self.records(**many)[1], [])
        self.assertEqual(self.records(**many, gone=self.RECORD)[1], ['withdrawn/: more than 256 records'])


class Lists(unittest.TestCase):
    def build(self, root):
        with mock.patch.multiple(b, MODS=root / 'mods', LINKS=root / 'links', WITHDRAWN=root / 'withdrawn'):
            return b.build()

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
        self.assertIn('requires two, which is no mod with a script', errors[1])

    def test_two_mods_with_the_same_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for mid in ('one', 'two'):
                (root / 'mods' / mid / 'src').mkdir(parents=True)
                for name, data in {'mod.json': json.dumps(dict(WASM_JSON, id=mid)).encode(), 'main.wasm': WASM,
                                   'src/main.c': b'int x;\n', 'info.ini': (INFO + BUILD).encode()}.items():
                    (root / 'mods' / mid / name).write_bytes(data)
            mods, errors = self.build(root)
            self.assertEqual(errors, ['mods/two: its script is the same file as that of one'])
            self.assertNotIn('_module', b.lists(mods)[b.INDEX4])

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

    def test_the_older_lists_mods_are_listed_whatever_the_release(self):
        """Those of this repository, before and after the first release that reads index-4.json."""
        self.addCleanup(b.page.use, known())
        ids = {m['id'] for m in json.loads(b.INDEX3.read_text(encoding='utf-8'))['mods']}
        self.assertTrue(ids)
        got = []
        for release in ('0.2.1', '0.3.0'):
            b.page.use(c.Known(json.dumps({**json.loads(c.COPY.read_text(encoding='utf-8')), 'release': release})))
            self.assertEqual(b.page.KNOWN.released('install', 'install-1'), release == '0.3.0')
            lists = b.lists(b.build()[0])
            got.append((lists[b.INDEX], lists[b.INDEX3], [m for m in json.loads(lists[b.INDEX4])['mods'] if m['id'] in ids]))
        self.assertEqual(got[0], got[1])
        self.assertEqual({m['id'] for m in got[0][2]}, ids)

    def test_repository_lists_are_current(self):
        b.page.use(c.load())
        self.addCleanup(b.page.use, known())
        mods, errors = b.build()
        self.assertEqual(errors, [])
        for path, text in b.lists(mods).items():
            self.assertEqual(path.read_text(encoding='utf-8'), text, f'{path.name}: run python tools/build_index.py')


class Waiting(unittest.TestCase):
    """Mods that need what no full release has."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(b.page.use, known())
        self.root = Path(tmp.name)
        (self.root / 'mods').mkdir()
        for name, at in (('MODS', 'mods'), ('LINKS', 'links'), ('WITHDRAWN', 'withdrawn'), ('INDEX', 'index.json'), ('INDEX3', 'index-3.json'), ('INDEX4', 'index-4.json')):
            patch = mock.patch.object(b, name, self.root / at)
            patch.start()
            self.addCleanup(patch.stop)

    def know(self, release='5.0.0', **more):
        b.page.use(known(release, **{'new_thing': {'since': None}, **more}))

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def old(self, mid, requires=''):
        for name, text in (('mod.ini', (INI % 1).replace('demo', mid) + requires), ('main.lua', LUA), ('info.ini', INFO)):
            self.put(f'mods/{mid}/{name}', text)

    def mod(self, mid, version='1.0.0', **more):
        self.put(f'mods/{mid}/mod.json', json.dumps({'version': version, 'flags': [], **more}))
        self.put(f'mods/{mid}/info.ini', INFO)

    def link(self, mid, more=''):
        self.put(f'links/{mid}.ini', TOP + f'url=https://e.com/{mid}\nsha256={SHA_A}\nsize=10\n' + more)

    def got(self):
        """{list: ids}, those that wait as "waiting"."""
        mods, errors = b.build()
        self.assertEqual(errors, [])
        out = {p.name: json.loads(t) for p, t in b.lists(mods).items()}
        ids = {name: [m['id'] for m in data['mods']] for name, data in out.items()}
        return {**ids, 'waiting': [m['id'] for m in out['index-4.json'].get('waiting', [])]}

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'argv', ['x', *args]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = b.main()
        return code, out.getvalue(), err.getvalue()

    def test_each_kind_of_need(self):
        self.know(new_feature={'kind': 'feature', 'since': None}, new_build={'kind': 'build', 'since': None}, install_4={'kind': 'install', 'since': None})
        self.mod('plain')
        self.mod('asks', requires=['new-thing', 'mod-rules'])
        self.mod('builds', requires=['mod-builds'], build='new-build')
        self.link('linked', 'needs=new-thing\n')
        self.mod('fourth', features=['feats'])
        self.assertEqual(self.got(), {'index.json': [], 'index-3.json': [], 'index-4.json': ['plain'], 'waiting': ['asks', 'builds', 'fourth', 'linked']})
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        for line in ('mods/asks: not shown to players yet. It waits for a release with the capability new-thing\n', 'release with the build new-build\n',
                     'release with the way to install install-4\n', 'links/linked.ini: not shown'):
            self.assertIn(line, out)
        self.assertEqual(self.run_main('--check')[:2], (0, out.replace('the lists are written', 'the lists are up to date')))
        self.know(new_feature={'kind': 'feature', 'since': None}, new_build={'kind': 'build', 'since': None})
        self.mod('fourth', features=['new-feature'])
        self.assertIn('fourth', self.got()['waiting'])

    def test_it_appears_by_itself_as_the_same_entry(self):
        self.mod('asks', requires=['new-thing'])
        entries = lambda: json.loads(b.lists(b.build()[0])[b.INDEX4])
        self.know()
        waits = entries()
        self.assertEqual(waits['mods'], [])
        self.assertFalse([k for k in waits['waiting'][0] if k.startswith('_')])
        self.know('5.1.0', new_thing={'since': '5.2.0'})   # a release that is being made is none yet
        self.assertEqual(entries(), waits)
        for release in ('5.2.0', '5.10.0'):
            self.know(release, new_thing={'since': '5.2.0'})
            self.assertEqual(entries(), {'format': 4, 'mods': [{**m, 'from': '5.2.0'} for m in waits['waiting']]})

    def test_what_a_full_release_installs_from_an_older_list_does_not_wait(self):
        self.know(install_1={'kind': 'install', 'since': None})   # none reads index-4.json yet
        self.old('script')
        self.link('linked')
        self.mod('fourth-list-only')
        both = ['linked', 'script']
        self.assertEqual(self.got(), {'index.json': both, 'index-3.json': both, 'index-4.json': both, 'waiting': ['fourth-list-only']})

    def test_it_waits_for_anything_but_the_way_to_install(self):
        self.know(new_feature={'kind': 'feature', 'since': None}, new_build={'kind': 'build', 'since': None}, install_1={'kind': 'install', 'since': None})
        for more in ({'needs': ['new-thing']}, {b.USES: [('feature', 'new-feature')]}, {b.USES: [('build', 'new-build')]}, {}):
            with self.subTest(more):
                entry = {'id': 'asks', 'kind': 'lua', 'requires': [], 'install': 1, 'needs': [], **more}
                entry[b.OLD] = {'id': 'asks', 'kind': 'lua'}
                b.hold([entry])
                out = [json.loads(t) for t in b.lists([entry]).values()]
                self.assertEqual(([len(data['mods']) for data in out], 'waiting' in out[2]), (([0] * 3, True) if more else ([1] * 3, False)))

    def test_a_mod_waits_with_the_one_it_needs(self):
        self.know()
        self.mod('first', requires=['new-thing'], script='main.lua')
        self.put('mods/first/main.lua', LUA)
        self.old('second', 'requires=first\n')
        self.mod('third', depends=[{'id': 'second', 'version': '>=1'}])
        self.mod('other', depends=['somewhere-else'])
        self.put('links/parted.ini', TOP + 'download=manual\nneeds=new-thing\n' + part('one', SHA_A))
        self.mod('of-a-part', depends=['parted.one'])
        self.assertEqual(self.got(), {'index.json': [], 'index-3.json': [], 'index-4.json': ['other'], 'waiting': ['first', 'of-a-part', 'parted', 'second', 'third']})
        self.assertIn('mods/third: not shown to players yet. It waits for a release with the mod second, which waits too\n', self.run_main()[1])

    def test_an_update_does_not_take_a_mod_away(self):
        self.know()
        self.mod('asks')
        self.mod('held', requires=['new-thing'])
        self.assertEqual(self.run_main()[0], 0)
        was = self.root / 'was.json'
        was.write_bytes(b.INDEX4.read_bytes())
        self.mod('asks', '1.1.0', requires=['new-thing'])
        self.mod('held', '1.1.0', requires=['new-thing'])   # nobody has that one
        self.mod('fresh', requires=['new-thing'])
        code, _, err = self.run_main('--was', str(was))
        self.assertEqual((code, err.count('\n')), (1, 1))
        self.assertIn('mods/asks: waits for a release with the capability new-thing, and players would lose version 1.0.0', err)
        code, _, err = self.run_main()   # its author, before it is merged
        self.assertEqual(code, 0)
        self.assertIn('warning: mods/asks: waits', err)
        self.mod('asks', '1.1.0', depends=['held'])
        self.assertIn('mods/asks: waits for a release with the mod held', self.run_main('--check', '--was', str(was))[2])

    def test_a_new_mod_that_a_listed_one_needs(self):
        self.know()
        self.mod('asks', depends=['fresh'])   # from elsewhere, so far
        self.assertEqual(self.run_main()[0], 0)
        was = self.root / 'was.json'
        was.write_bytes(b.INDEX4.read_bytes())
        self.mod('fresh', requires=['new-thing'])
        code, _, err = self.run_main('--was', str(was))
        self.assertEqual((code, err.count('\n')), (1, 1))
        self.assertTrue(err.startswith('fresh: waits for a release, and asks, which is listed, needs it'), err)

    def test_a_new_part_or_one_further_on_that_a_listed_mod_needs(self):
        self.know()
        self.mod('asks', depends=['next'])
        self.mod('next', depends=['fresh.one'])
        self.assertEqual(self.run_main()[0], 0)
        was = self.root / 'was.json'
        was.write_bytes(b.INDEX4.read_bytes())
        self.put('links/fresh.ini', TOP + 'download=manual\nneeds=new-thing\n' + part('one', SHA_A))
        code, _, err = self.run_main('--was', str(was))
        self.assertEqual((code, [line.split(', which is listed')[0] for line in err.splitlines()]),
                         (1, [f'fresh: waits for a release, and {mid}' for mid in ('asks', 'next')]))
        self.mod('next', '1.1.0', depends=['fresh.one'])   # its own update: it can be kept back
        self.assertIn('mods/next: waits for a release with the mod fresh.one, which waits too, and players would lose version 1.0.0', self.run_main('--was', str(was))[2])

    def test_a_collection_that_names_one_that_waits(self):
        self.know()
        shelf = lambda *mods: json.dumps({'format': 1, 'id': 'set', 'name': 'Set', 'mods': list(mods)})
        self.mod('held', requires=['new-thing'])
        self.put('links/parted.ini', TOP + 'download=manual\nneeds=new-thing\n' + part('one', SHA_A))
        self.mod('shelf')
        self.put('mods/shelf/collections/set.json', shelf('held', {'id': 'parted.one'}, 'elsewhere', 'shelf'))
        self.mod('later', requires=['new-thing'])   # waits itself: nobody sees its collection
        self.put('mods/later/collections/set.json', shelf('held'))
        code, _, err = self.run_main()
        self.assertEqual((code, [line.split(', which')[0] for line in err.splitlines()]),
                         (0, [f'warning: mods/shelf: collections/set.json names {mid}' for mid in ('held', 'parted.one')]))
        self.assertEqual(self.got()['index-4.json'], ['shelf'])
        self.know(new_thing={'since': '5.0.0'})
        self.assertEqual(self.run_main()[2], '')

    def test_a_chain_in_any_order(self):
        self.know()
        for mid, more in (('a', {'depends': ['b']}), ('b', {'depends': ['c']}), ('c', {'depends': ['a'], 'requires': ['new-thing']}), ('d', {'depends': ['d']})):
            self.mod(mid, **more)
        self.assertEqual((self.got()['index-4.json'], self.got()['waiting']), (['d'], ['a', 'b', 'c']))
        self.assertIn('as they need a game that reads it: d\n', self.run_main()[1])

    def test_a_capability_that_came_after_its_feature(self):
        self.mod('asks', features=['feats'])
        for since in (None, '2.0.0'):
            self.know(feats={'since': since})   # the capability; the feature is there since 1.0.0
            b.page.KNOWN.names['feature', 'feats'] = {'since': '1.0.0'}
            self.assertEqual(self.got()['index-4.json'], ['asks'])
        for both in (None, '1.0.0'):
            b.page.KNOWN.names['feature', 'feats'] = b.page.KNOWN.names['capability', 'feats'] = {'since': both}
            self.assertIn('the feature feats needs "requires"', b.build()[1][0])

    def test_a_build_with_a_capability_of_its_name(self):
        self.know(facial_hair={'since': '2.0.0'})   # came later: nothing to ask for
        self.assertFalse(b.page.KNOWN.comes_with('build', 'facial-hair'))
        for since in (None, '0.1.0'):
            self.know(facial_hair={'since': since})
            b.page.KNOWN.names['build', 'facial-hair'] = {'since': since}
            with self.assertRaisesRegex(ValueError, 'the build facial-hair needs "requires"'):
                b.page.check_named({'build': 'facial-hair'}, ['mod-builds'])
            b.page.check_named({'build': 'facial-hair'}, ['mod-builds', 'facial-hair'])

    def test_the_release_an_entry_needs(self):
        self.know(at_four={'since': '4.0.0'}, at_ten={'since': '4.10.0'}, at_nine={'since': '4.9.0'}, first={'since': '0.3.0'}, feat={'since': '4.11.0', 'kind': 'feature'})
        self.mod('plain')
        self.mod('first', requires=['first'])
        self.mod('four', requires=['first', 'at-four'])
        self.mod('ten', requires=['at-nine', 'at-ten', 'at-four'])
        self.mod('feat', features=['feat'], requires=['at-four'])
        self.mod('far', depends=['next'])
        self.mod('next', depends=['ten', 'parted.one', 'elsewhere'])
        self.mod('circle', depends=['round'])
        self.mod('round', depends=['circle'], requires=['at-four'])
        self.put('links/parted.ini', TOP + 'download=manual\nneeds=at-nine\n' + part('one', SHA_A))
        self.mod('held', requires=['new-thing', 'at-four'])
        self.old('lua')
        def given(name='index-4.json', key='mods'):
            return {m['id']: m['from'] for m in json.loads({p.name: t for p, t in b.lists(b.build()[0]).items()}[name])[key] if 'from' in m}
        self.assertEqual(b.build()[1], [])
        self.assertEqual(given(), {'circle': '4.0.0', 'far': '4.10.0', 'feat': '4.11.0', 'four': '4.0.0', 'next': '4.10.0', 'parted': '4.9.0', 'round': '4.0.0', 'ten': '4.10.0'})
        self.assertEqual((given(key='waiting'), given('index-3.json')), ({}, {}))
        self.know(install_4={'since': '4.0.0', 'kind': 'install'}, install_1={'since': '4.0.0', 'kind': 'install'}, **{n: {'since': '0.3.0'} for n in ('at_four', 'at_ten', 'at_nine', 'first')}, feat={'since': '0.3.0', 'kind': 'feature'})
        self.assertEqual(given()['plain'], '4.0.0')   # the way to install counts
        self.assertNotIn('lua', given())              # but not for one of the older lists

    OLD_THING = {'since': '1.0.0', 'deprecated': {'in': '5.0.0', 'gone': '6.0.0', 'use': ['mod-rules'], 'guide': 'docs/moving.md'}}

    def test_deprecated_names(self):
        self.know('4.0.0', old_thing=self.OLD_THING)
        self.mod('asks', requires=['old-thing'])
        said = ('mods/asks: the capability old-thing is deprecated from XCX Recomp 5.0.0 on and stops working in 6.0.0 at the earliest; '
                'use mod-rules instead (docs/moving.md in xcx-recomp)')
        code, _, err = self.run_main()   # the release with the notice isn't out, so what replaces it may not be either
        self.assertEqual((code, err), (0, f'warning: {said}\n'))
        self.know('5.0.0', old_thing=self.OLD_THING)
        self.assertEqual(self.run_main()[::2], (0, f'warning: {said}\n'))   # listed already
        self.mod('fresh', requires=['old-thing'])
        said = said.replace('asks', 'fresh')
        for _ in range(2):   # it isn't written, so it stays a new one
            code, _, err = self.run_main()
            self.assertEqual((code, err.count('\n')), (1, 2))
            self.assertIn(f"\n{said}. A new mod can't use it\n", '\n' + err)
        was = self.root / 'was.json'   # the check of a pull request: by the list before it, not by its own
        was.write_bytes(b.INDEX4.read_bytes())
        b.INDEX4.write_text(json.dumps({'format': 4, 'mods': [{'id': 'asks'}, {'id': 'fresh'}]}))
        self.assertIn(f"{said}. A new mod can't use it", self.run_main('--was', str(was))[2])
        was.write_text(json.dumps({'format': 4, 'mods': [{'id': 'asks'}], 'waiting': [{'id': 'fresh'}]}))
        self.assertEqual(self.run_main('--was', str(was))[0], 0)   # merged before the notice
        b.INDEX4.write_text('<<<<<<< a conflict')   # no telling which are new
        self.assertEqual(self.run_main()[0], 0)

    def test_removed_names(self):
        self.know('5.0.0', old_thing=self.OLD_THING)
        self.mod('asks', requires=['mod-rules'])
        self.assertEqual(self.run_main()[0], 0)
        self.mod('asks', requires=['old-thing'])
        self.know('6.0.0', old_thing={**self.OLD_THING, 'removed': '6.0.0'})
        code, _, err = self.run_main()
        self.assertEqual((code, self.got()['index-4.json']), (0, ['asks']))   # it works in the releases before
        self.assertIn('warning: mods/asks: the capability old-thing is gone since XCX Recomp 6.0.0; use mod-rules', err)
        self.mod('fresh', requires=['old-thing'])
        self.assertEqual(self.run_main()[0], 1)
        self.know('5.9.0', old_thing={'since': '1.0.0', 'removed': '6.0.0', 'urgent': 'It damages saves.'})
        self.assertIn('warning: mods/fresh: the capability old-thing stops working in 6.0.0 (It damages saves.)\n', self.run_main()[2])
        self.know('6.0.0', old_thing={'since': '1.0.0', 'removed': '6.0.0', 'urgent': 'It damages saves.'})   # without a notice before
        self.mod('late', requires=['old-thing'])
        self.assertIn("is gone since XCX Recomp 6.0.0 (It damages saves.). A new mod can't use it", self.run_main()[2])

    def test_what_is_only_on_master_is_in_no_release(self):
        pending = {**self.OLD_THING, 'deprecated': {**self.OLD_THING['deprecated'], 'in': None}}
        ends = {'without "removed"': ({}, '6.0.0 at the earliest'), 'null': ({'removed': None}, 'a coming release')}
        for name, (more, end) in ends.items():
            with self.subTest(name):
                self.know('9.0.0', old_thing={**pending, **more})
                self.mod('fresh', requires=['old-thing'])   # a new one may still use it
                b.INDEX4.write_text('{"format": 4, "mods": []}')
                code, _, err = self.run_main()
                self.assertEqual((code, self.got()['index-4.json']), (0, ['fresh']))
                self.assertIn(f'old-thing is deprecated from a coming release on and stops working in {end}; use', err)
        b.INDEX4.write_text('{"format": 4, "mods": []}')
        self.know(old_thing={**self.OLD_THING, 'removed': None})   # deprecated in a release, removed in none
        self.assertEqual(self.run_main()[0], 1)
        self.know(old_thing={'since': '1.0.0', 'removed': None, 'urgent': 'It damages saves.'})
        self.assertIn('old-thing stops working in a coming release (It damages saves.)\n', self.run_main()[2])
        self.know(old_thing={'since': '1.0.0'})
        self.assertEqual(self.run_main()[2], '')


class Copy(unittest.TestCase):
    """tools/capabilities.py: the copy of xcx-recomp's list."""
    def list(self, **since):
        return json.dumps({'format': 1, 'names': [{'name': n, 'kind': 'capability', 'what': 'One line.', **(s if isinstance(s, dict) else {'since': s})} for n, s in since.items()]})

    def since(self, *args):
        text, warnings = c.merged(*args)
        return {n: e['since'] for (_, n), e in c.Known(text).names.items()}, warnings

    def test_since_is_what_the_release_says(self):
        master = self.list(a='1.0.0', b='1.1.0', n=None)
        self.assertEqual(self.since(master, '1.0.0', None, None), ({'a': '1.0.0', 'b': '1.1.0', 'n': None}, []))   # a release without a list
        self.assertEqual(self.since(master, '1.0.0', self.list(a='1.0.0'), None), ({'a': '1.0.0', 'b': None, 'n': None}, []))
        got, warnings = self.since(master, '1.1.0', self.list(a='1.0.0', b=None, n='1.2.0'), None)
        self.assertEqual((got, len(warnings)), ({'a': '1.0.0', 'b': None, 'n': '1.2.0'}, 2))

    def test_deprecated_and_removed_are_what_master_says(self):
        gone = {'since': '1.0.0', 'deprecated': {'in': '1.1.0', 'gone': '1.2.0', 'use': ['b']}, 'removed': '1.2.0'}
        text, _ = c.merged(self.list(a=gone), '1.0.0', self.list(a='1.0.0'), None)
        self.assertEqual(json.loads(text)['names'][0], {'name': 'a', 'kind': 'capability', 'what': 'One line.', **gone})
        self.assertEqual(c.merged(self.list(a=gone), '1.0.0', self.list(a='1.0.0'), text)[0], text)

    def test_what_a_release_filled_in_before_master_has_it(self):
        entry = lambda at: {'since': '1.0.0', 'deprecated': {'in': at, 'gone': '1.1.0'}, 'removed': at}
        for master, own, got in ((None, '1.1.0', '1.1.0'), (None, None, None), ('1.1.0', None, '1.1.0')):
            self.assertEqual(json.loads(c.merged(self.list(a=entry(master)), '1.1.0', self.list(a=entry(own)), None)[0])['names'][0],
                             {'name': 'a', 'kind': 'capability', 'what': 'One line.', **entry(got)})
        text = c.merged(self.list(a={'since': '1.0.0', 'removed': None}), '1.1.0', self.list(a='1.0.0'), None)[0]
        self.assertIn('"removed": null', text)

    def test_keys_it_does_not_know(self):
        new = json.loads(self.list(a={'since': '1.0.0', 'more': [1]}))
        text = c.merged(json.dumps({**new, 'about': 'A page.'}), '1.0.0', None, None)[0]
        self.assertEqual(c.Known(text).names['capability', 'a']['more'], [1])

    def test_a_name_stays_for_good(self):
        with self.assertRaisesRegex(ValueError, 'lacks b, which 1.0.0 has'):
            c.merged(self.list(a=None), '1.0.0', self.list(a='1.0.0', b='1.0.0'), None)
        was = c.merged(self.list(a=None, b=None), '1.0.0', None, None)[0]
        with self.assertRaisesRegex(ValueError, 'lacks b, which the copy has'):
            c.merged(self.list(a=None), '1.0.0', None, was)

    def test_what_is_no_list(self):
        for bad in ('no', '[]', '{}', '{"format": 2, "names": []}', self.list(a='1.0'), self.list(a='1.0.0-rc1'), self.list(A=None), self.list(**{'.a': None}), self.list(**{'a b': None}), self.list(a={}), self.list(a={'since': None, 'kind': 'x'}),
                    self.list(a={'since': None, 'removed': 5}), self.list(a={'since': None, 'deprecated': {'gone': '1.0.0'}}), self.list(a={'since': None, 'deprecated': {'in': None, 'gone': None}}), self.list(a={'since': None, 'deprecated': {'in': '1.0.0'}}), self.list(a={'since': None, 'deprecated': {'in': '1.0.0', 'gone': '1.1.0', 'use': 'b'}}),
                    '{"format": 1, "names": [{"name": "a", "kind": [], "since": null}]}', '{"format": 1, "names": [%s]}' % ', '.join(['{"name": "a", "kind": "feature", "since": null}'] * 2)):
            with self.subTest(bad), self.assertRaises(ValueError):
                c.checked(bad, 'x')
        with self.assertRaisesRegex(ValueError, 'newest full release'):
            c.Known(self.list(a=None))

    def test_the_newest_full_release(self):
        r = lambda tag, **more: {'tag_name': tag, 'draft': False, 'prerelease': False, **more}
        self.assertEqual(c.newest([r('v1.9.1'), r('v1.10.0'), r('v2.0.0', prerelease=True), r('v2.0.0', draft=True), r('test-3.0.0-rc1'), r('v3.0.0-rc1')]), '1.10.0')
        with self.assertRaises(ValueError):
            c.newest([r('v2.0.0', prerelease=True)])

    def test_the_download(self):
        master, own = self.list(a='1.0.0'), self.list(a=None)
        def fetch(url, lacks=()):
            if url.startswith('https://api.github.com/'):
                return json.dumps([{'tag_name': 'v1.0.0', 'draft': False, 'prerelease': False}])
            ref = url.split('/xcx-recomp/')[1].split('/')[0]
            if ref in lacks:
                raise urllib.error.HTTPError(url, lacks[ref], 'no', None, None)
            return {'master': master, 'v1.0.0': own}[ref]
        with mock.patch.object(c, 'fetch', fetch):
            self.assertEqual(c.download(), (master, '1.0.0', own))
        with mock.patch.object(c, 'fetch', lambda url: fetch(url, {'v1.0.0': 404})):
            self.assertEqual(c.download(), (master, '1.0.0', None))
        for lacks in ({'v1.0.0': 500}, {'master': 404}):
            with mock.patch.object(c, 'fetch', lambda url: fetch(url, lacks)), self.assertRaises(urllib.error.HTTPError):
                c.download()

    def test_the_command(self):
        """In a copy of this repository: a release comes out and its mod appears; what can't be written changes nothing."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(c.ROOT / 'tools', root / 'tools', ignore=shutil.ignore_patterns('__pycache__'))
            (root / 'mods' / 'asks').mkdir(parents=True)
            (root / 'mods' / 'asks' / 'mod.json').write_text(json.dumps({'version': '1.0.0', 'flags': [], 'requires': ['new-thing']}), newline='\n')
            (root / 'mods' / 'asks' / 'info.ini').write_text(INFO, newline='\n')
            (root / 'index-4.json').write_text('{"format": 4, "mods": []}')
            (root / 'tools' / 'capabilities.json').unlink()
            (root / 'master.json').write_text(json.dumps({'format': 1, 'names': [{'name': 'install-1', 'kind': 'install', 'since': '1.0.0'}, {'name': 'new-thing', 'kind': 'capability', 'since': '1.1.0'}]}))
            def run(release, source='master.json', *more):
                p = subprocess.run([sys.executable, str(root / 'tools' / 'capabilities.py'), '--list', str(root / source), '--release', release, *more], capture_output=True, text=True)
                return p.returncode, p.stdout + p.stderr
            ids = lambda: [[m['id'] for m in json.loads((root / 'index-4.json').read_text(encoding='utf-8')).get(k, [])] for k in ('mods', 'waiting')]
            # the copy is read by both tools as they start: the first one is made by hand
            (root / 'tools' / 'capabilities.json').write_text(c.merged((root / 'master.json').read_text(), '1.0.0', None, None)[0], newline='\n')
            code, out = run('1.0.0')
            self.assertEqual((code, ids()), (0, [[], ['asks']]), out)
            self.assertIn('the copy is as it was', out)
            code, out = run('1.1.0')
            self.assertEqual((code, ids()), (0, [['asks'], []]), out)
            self.assertIn('players see from now on: asks', out)
            before = [(root / n).read_bytes() for n in ('tools/capabilities.json', 'index-4.json', 'index.json')]
            code, out = run('1.0.0')   # the release is taken back: the mod would go
            self.assertEqual(code, 1)
            self.assertIn('players would lose version 1.0.0', out)
            self.assertEqual(run('1.1.0', 'none.json')[0], 1)
            (root / 'own.json').write_text((root / 'master.json').read_text().replace('"1.1.0"', 'null'))
            code, out = run('1.1.0', 'master.json', '--release-list', str(root / 'own.json'))   # the release didn't fill it in
            self.assertEqual((code, 'warning: new-thing is in the list of 1.1.0 without' in out), (1, True), out)
            (root / 'odd.json').write_text('{"format": 1, "names": [{"name": "new-thing", "kind": "capability", "since": null, "what": "\\ud800"}, {"name": "install-1", "kind": "install", "since": null}]}')
            self.assertEqual(run('1.1.0', 'odd.json')[0], 1)   # a text that can't be written
            builder = (root / 'tools' / 'build_index.py').read_bytes()   # one that stops after a list
            (root / 'tools' / 'build_index.py').write_text('open("index.json", "w").close(); raise SystemExit(1)'.replace('"index.json"', repr(str(root / 'index.json'))), encoding='utf-8')
            self.assertEqual(run('1.1.0')[0], 1)
            (root / 'tools' / 'build_index.py').write_bytes(builder)
            self.assertEqual([(root / n).read_bytes() for n in ('tools/capabilities.json', 'index-4.json', 'index.json')], before)
            for name in ('tools/capabilities.json', 'index-4.json'):
                whole = (root / name).read_bytes()
                (root / name).write_text('<<<<<<< a conflict')
                code, out = run('1.1.0')
                self.assertEqual((code, 'Take both from main' in out, 'Traceback' in out), (1, True, False), out)
                (root / name).write_bytes(whole)

    def test_files_that_cannot_be_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / n for n in ('copy.json', 'a.json', 'b.json', 'index-4.json')]
            texts = [c.merged(json.dumps({'format': 1, 'names': []}), '1.0.0', None, None)[0]] + ['{"format": 4, "mods": []}'] * 3
            (Path(tmp) / 'master.json').write_text('{"format": 1, "names": [{"name": "new-thing", "kind": "capability", "since": null}]}')
            write = Path.write_bytes
            def run(stuck, builder):
                for p, text in zip(paths, texts):
                    p.write_text(text, newline='\n')
                def write_bytes(path, data):
                    if path.name in stuck:
                        raise PermissionError(13, 'Permission denied', path.name)
                    return write(path, data)
                out = io.StringIO()
                with mock.patch.multiple(c, COPY=paths[0], INDEX4=paths[3], WRITTEN=paths), mock.patch.object(c.subprocess, 'run', builder), \
                        mock.patch.object(Path, 'write_bytes', write_bytes), contextlib.redirect_stderr(out), \
                        mock.patch.object(sys, 'argv', ['x', '--list', str(Path(tmp) / 'master.json'), '--release', '1.0.0']):
                    code = c.main()
                return code, out.getvalue().splitlines()[-1], [p.read_text() == text for p, text in zip(paths, texts)]
            def half(*_, **__):   # stops after two lists
                for p in paths[1:3]:
                    p.write_text('')
                return mock.Mock(returncode=1)
            nothing = 'the lists could not be written, so nothing was changed'
            self.assertEqual(run(['copy.json'], half), (1, nothing, [True] * 4))
            self.assertEqual(run(['index-4.json'], half), (1, nothing, [True] * 4))   # as it was: not written back
            code, said, same = run(['a.json'], half)
            self.assertEqual((code, same), (1, [True, False, True, True]))
            self.assertIn('a.json could not be put back', said)

    def test_the_repository_s_copy(self):
        """Names the library took before it had a copy: a mod may use them."""
        known = c.load()
        self.assertLessEqual({'answer-chest-bonus', 'ask-chest-bonus', 'chest-events', 'creator-facial-hair', 'creator-hairstyles', 'flag-answers', 'game-events', 'mod-builds', 'mod-rules', 'mod-screens',
                              'mod-tutorials', 'patch-names', 'row-keys', 'row-like', 'row-remove', 'setting-flags', 'setting-variants', 'settings-pages', 'wasm-draw', 'wasm-mods'}, set(known.of('capability')))
        self.assertLessEqual({'battle-spoils', 'creator-facial-hair', 'creator-hairstyles', 'enemy-index-stages', 'feats', 'positioning', 'stack-size', 'target-lines'}, set(known.of('feature')))
        self.assertIn('facial-hair', known.of('build'))
        self.assertLessEqual({f'install-{w}' for w in (b.INSTALL, b.INSTALL_WASM, b.INSTALL_ZIP, b.INSTALL_PATCH)}, set(known.of('install')))


if __name__ == '__main__':
    unittest.main()
