"""Checks every package under mods/ and links/ and writes index.json, index-3.json and index-4.json, the lists the XCX
Recomp mod managers download.

    python tools/build_index.py           # check, then write the lists
    python tools/build_index.py --check   # check, and fail when a list is not up to date (CI)

Three lists, so no manager is handed an entry it can't install:
  index.json    format 2: the Lua mods and the game-file mods downloaded as one zip. XCX Setup up to 0.1.22 and the
                game's own library list (its F1 Mods tab) read this one.
  index-3.json  format 3: also those downloaded from their own page, in parts or as RAR. XCX Setup after 0.1.22 reads
                this one, until a release reads index-4.json.
  index-4.json  format 4: every entry, with its catalog page ("about"). An entry says what it needs from the game
                ("needs"), and how it installs ("install", a number that goes up when a new way is added), so a manager
                can show a mod it can't install yet and say why.
The first two hold what the versions that read them install and run, and nothing new: a mod whose extra files only
describe it is in them without those files.

Two kinds of entry:
  mods/<id>/     a Lua mod hosted here (kind "lua")
  links/<id>.ini a game-file mod hosted elsewhere, such as GameBanana (kind "romfs"): the manager downloads the zip
                 or RAR from its author's page, checks its SHA-256 and unpacks its game files into mods/<id>/romfs/.
                 Other people's files are never copied into this repository.
                 With download=manual (sites that allow downloads only from their own page, such as Nexus Mods)
                 there is no url: the entry names the page to download from (page=) and the file's name (file=),
                 the player downloads it there and picks it, and the manager checks it against sha256= and size=.
                 Such entries are not in index.json.
                 A mod that comes as several files (a full version and optional pieces, as on Nexus Mods) lists
                 each as a part: part.<part>.name=, .description=, .file=/.page= or .url=, .sha256=, .size= and
                 .includes= (the parts a part already contains). The manager installs each part the player picks
                 as its own mod, <id>.<part>, grouped under the entry. Entries in parts are not in index.json.
                 archive=rar marks a url entry whose download is a RAR (the default is zip); those are not in
                 index.json either, since the game's own list and older managers read zips alone.

A package is mods/<id>/ with info.ini, which only this list reads, and one of:
  mod.ini + main.lua   a Lua mod, maybe with a mod.json for its page and settings
  mod.json + main.lua  a Lua mod whose mod.json names the script; it may also have rules, flags and the like
  mod.json + x.wasm    a mod whose mod.json names a WebAssembly module as its "script", its "draw" or its page ("menu")
  mod.json             a mod of settings, rules, flags, features of the game or collections, without a script (kind "romfs":
                       it is switched in the same list as a game-file mod)
and the files its page uses: README.md, CHANGELOG.md, their translations, pictures/, card/, collections/, and with a mod.json
alone the words and tutorial it shows in the game: text/<language>.json, tutorial/<name>.jpg, its artwork, art/<name>.png, and
its patches of the game's files, romfs/ (page.check_patches). The checks
follow the game's own loader (runtime/mod_package.c in xcx-recomp) and tools/mod_page.py. Native providers (provider.ini,
native/) are not accepted here: they are trusted code and need a review of their own. A .wasm is not, since the game runs
it in a sandbox, but nobody can read one: its source comes with it, in src/ or as a link to one commit (check_source). In romfs/ only patches are: whole files made for
the game stay on their author's page. A mod that has both a program and such files names the zip with them in its info.ini, as url=, sha256= and size=: the
manager takes romfs/ from there and the rest from here (tools/mod_zip.py lists what it takes).

An entry of links/ may have a folder links/<id>/ with cover.jpg (or .png) and 1.jpg to 8.jpg, shown before the mod is
installed.

withdrawn/<id>.ini records a mod taken out of the library, so that those who have it can be told (README.md,
"Withdrawing a mod"). The records are "withdrawn" in index-4.json; the older lists don't have them.

A mod that needs something no full release of the game has is held back: its entry is in "waiting" of index-4.json instead of in
"mods", and in no older list, until tools/capabilities.json says that a release has it (hold, and tools/capabilities.py).
An entry of "mods" that needs something newer than the first release that reads index-4.json has "from", the release that has all it needs.
"""
import argparse
import datetime
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

import capabilities
import mod_page as page

ROOT = Path(__file__).resolve().parent.parent
MODS = ROOT / 'mods'
INDEX = ROOT / 'index.json'
INDEX3 = ROOT / 'index-3.json'
INDEX4 = ROOT / 'index-4.json'
FIRST = '0.3.0'   # the first release that reads index-4.json
INSTALL = 1   # the ways to install an entry of index-4.json; raised when one is added that its readers don't know
INSTALL_ZIP = 3    # a hosted mod with "zip", its game files on the author's page: romfs/ and tools/mod_zip.py's BESIDE of it, nothing else
INSTALL_PATCH = 4  # art/ or romfs/ among the files, or "features" in the mod.json: with neither a zip nor a mod.ini
INSTALL_WASM = 2   # 1 and .wasm, text/ or tutorial/ among the files: a reader of 1 alone refuses those, and says a newer game has the mod
ID, VERSION = page.ID, page.VERSION
MANIFEST_KEYS = {'id', 'api', 'language', 'version', 'name', 'requires', 'coop'}
DESCRIPTIONS = {f'description.{lang}' for lang in page.LANGS}
TEXT_LIMITS = {'author': 63, 'description': 399, 'notes': 599, 'homepage': 199, 'license': 199}   # bytes the game keeps
INFO_KEYS = {'description', 'author', 'license', 'homepage', 'source', 'build', 'url', 'sha256', 'size'} | DESCRIPTIONS
ZIP_LIMIT = 1 << 30   # the most the game downloads for a mod
SOURCE_LIMIT = 65536
MANIFEST_LIMIT = 4096
WASM_LIMIT = 1 << 20        # as the game's (runtime/wasm_check.c)
SRC_LIMIT = 256 * 1024      # all of src/ together; a larger source is linked
SRC_FILES = 32
SRC_PATH = re.compile(r'src/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\Z')
# a page of one commit, which can't change: the digits right after the word, on sites that show nothing else there
COMMIT = re.compile(r'https://(?:github\.com/[\w.-]+/[\w.-]+/(?:tree|blob|commit)|gitlab\.com/[\w.-]+(?:/[\w.-]+)+/-/(?:tree|blob|commit)|'
                    r'codeberg\.org/[\w.-]+/[\w.-]+/src/commit)/[0-9a-f]{40}(?:/[\w./-]*)?\Z', re.ASCII)
SECTIONS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 10, 11)   # of a module, in their order; each at most once
# What the game has for a module, not in tools/capabilities.json: a name is here once xcx-recomp's master has it (runtime/wasm_calls.inc)
CALLS = set('''log has limit event_get flag value setting action_flag action_give action_toast action_tutorial now target box panel quad text bar
               state show store_get store_set share shared rect line circle clip piece text_fit para text_width crumb hint note screen_close'''.split())
PAGE_CALLS = {'screen_open', 'screen_input', 'screen_draw'}
EXPORTS = {'draw': (b'\x7f', b'\x7f'), 'screen_input': (b'\x7f\x7f', b''), 'screen_draw': (b'\x7f', b'')}   # what they take and give; the others nothing
HANDLERS = set('''init on_started on_settings_changed on_enemy_defeated on_save_loaded on_zone_entered on_fast_traveled on_party_wiped
                  on_zone_moved on_city_entered on_chest_dropped'''.split())
CODE_LIMIT, BODY_LIMIT = 256 * 1024, 32 * 1024   # bytes of a module's code, and of one function (wasm_check.c)
WASM_PAGES = 16   # of 64 KB, the most memory of a module
CUSTOM = (b'name', b'producers', b'target_features')   # those with a name that compilers write
LINKS = ROOT / 'links'
WITHDRAWN = ROOT / 'withdrawn'
REASONS = ('broken', 'saves', 'unsafe', 'author', 'rights')
NOTES = {f'note.{lang}' for lang in page.LANGS}
WITHDRAWN_KEYS = {'name', 'date', 'reason', 'versions', 'part', 'note'} | NOTES
WITHDRAWN_LIMIT = 4096   # bytes of a record
WITHDRAWN_MOST = 256     # records
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}\Z')
POINT_KEY = re.compile(r'point\.([1-6])(?:\.([A-Za-z-]+))?\Z')   # the lines of a linked mod's Overview, one language each
LINK_KEYS = {'name', 'version', 'description', 'author', 'license', 'homepage', 'url', 'sha256', 'size', 'notes',
             'download', 'page', 'file', 'archive', 'gamefiles', 'category', 'needs', 'pictures_from', 'coop',
             'saves_need'} | DESCRIPTIONS
PART_FIELDS = {'name', 'description', 'url', 'page', 'file', 'sha256', 'size', 'includes'}
PART_KEY = re.compile(r'part\.([a-z][a-z0-9-]{0,31})\.([a-z0-9]+)\Z')   # the part id as PART_ID
LINK_LIMIT = 16384
INFO_LIMIT = 16384    # room for the translated descriptions
PART_ID = re.compile(r'[a-z][a-z0-9-]{0,31}\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')
SIZE = re.compile(r'[0-9]{1,10}\Z')
NAME_LIMIT = 95    # bytes the game (mod_library.c) and XCX Setup's library.ini keep of a name
DOWNLOAD_LIMIT = 1 << 30   # bytes of a url= download the game installs (mod_library.c, ZIP_MAX)
LINK_URL_LIMIT = 399   # bytes the game keeps of a url (mod_library.c); a longer one would be cut
ZIP_URL_LIMIT = 398    # the same for the zip of a mod in this library
HTTPS = page.HTTPS
OLD_FILES = {'mod.ini', 'main.lua', 'info.ini', 'README.md', 'LICENSE', 'LICENSE.txt'}   # what older managers install
CODE_FILES = OLD_FILES - {'README.md'} | {'mod.json'}
MODULE = '_module'    # a key of an entry while it is built: the SHA-256 of its .wasm files, by what they are for
PATCHES = '_patches'  # a key of an entry while it is built: what a review is told of its romfs/
OLD = '_old'          # a key of an entry while it is built: its form in index.json and index-3.json, None when it has none
USES = '_uses'        # a key of an entry while it is built: (kind, name) of what it needs of the game besides "needs"
DEPENDS = '_depends'  # a key of an entry while it is built: the ids of its mod.json's "depends"
WAITS = '_waits'      # a key of an entry while it is built: what it waits for, in words; none for one that players get


def read_kv(path, keys, limit):
    data = path.read_bytes()
    if len(data) > limit:
        raise ValueError(f'{path.name} is larger than {limit} bytes')
    if b'\0' in data or data.startswith(b'\xef\xbb\xbf'):
        raise ValueError(f'{path.name} has a NUL or a byte-order mark')
    out = {}
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        raise ValueError(f'{path.name} is not UTF-8') from None
    for line in text.split('\n'):
        line = line[:-1] if line.endswith('\r') else line
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        part = PART_KEY.match(key) if keys is LINK_KEYS else None
        point = POINT_KEY.match(key) if keys is LINK_KEYS else None
        known = key in keys or part and part.group(2) in PART_FIELDS or point and point.group(2) in (None, *page.LANGS)
        if not sep or not known:
            raise ValueError(f'{path.name}: unknown or malformed line {line!r}')
        if key in out:
            raise ValueError(f'{path.name}: {key} appears twice')
        out[key] = value
    return out


def package_files(folder):
    """{path below the folder: bytes} of a package; names that are no part of one are refused."""
    out, spelled = {}, {}
    if folder.is_symlink():
        raise ValueError('the folder is a link')
    for p in sorted(folder.rglob('*'), key=lambda p: p.relative_to(folder).as_posix()):   # one order on every system
        name = p.relative_to(folder).as_posix()
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError(f'{name} is not a plain file')
        if spelled.setdefault(name.lower(), name) != name:
            raise ValueError(f'{name} and {spelled[name.lower()]} differ only in case: Windows keeps one of them')
        if p.is_dir():
            continue
        known = (name in CODE_FILES or page.doc_lang(name) or page.PICTURE_PATH.match(name) or
                 page.COLLECTION_PATH.match(name) or page.WASM_NAME.match(name) or SRC_PATH.match(name) or
                 page.TEXTS_PATH.match(name) or page.TIP_PATH.match(name) or page.is_artwork(name) or page.is_patch(name))
        if not known or len(name) > page.PATH_LIMIT:
            raise ValueError(f'unexpected file: {name}')
        page.check_name(name)
        out[name] = p.read_bytes()
        if not out[name]:
            raise ValueError(f'{name} is empty')
        if not name.endswith(('.png', '.jpg', '.wasm', '.xpatch')) and b'\r' in out[name]:   # git stores LF, and the hash is of what git stores
            raise ValueError(f'{name} has Windows line endings: save it with LF')
        if sum(not n.startswith('src/') for n in out) > page.FILES_LIMIT:   # what players download
            raise ValueError(f'more than {page.FILES_LIMIT} files')
    return out


def descriptions(m):
    """{language: description} of an info.ini or links/<id>.ini; the catalog shows one where it shows a tagline."""
    return {k.partition('.')[2]: page.text(v, k, 160) for k, v in m.items() if k in DESCRIPTIONS and v}


def points(m):
    """{language: lines} of a links/<id>.ini's point.1 to point.6, 'en' for the ones without a language. A language has
    the lines of the English ones or none."""
    out = {}
    for key, value in m.items():
        p = POINT_KEY.match(key)
        if p:
            out.setdefault(p.group(2) or 'en', {})[int(p.group(1))] = page.text(value, key, 160)
    for lang, got in out.items():
        if sorted(got) != list(range(1, len(got) + 1)):
            raise ValueError(f'the points ({lang}) are numbered 1, 2, 3 without a gap')
        if len(got) != len(out.get('en', {})):
            raise ValueError(f'the points ({lang}) are not as many as the English ones')
    return {lang: [got[i] for i in sorted(got)] for lang, got in out.items()}


def check_texts(m, needed):
    """The texts of an info.ini or links/<id>.ini: the needed ones are there, and the game can keep each."""
    for need in needed:
        if not m.get(need, '').strip():
            raise ValueError(f'needs {need}=')
    for k, most in TEXT_LIMITS.items():
        if m.get(k):
            page.text(m[k], k, most)
    if m.get('homepage') and not HTTPS.match(m['homepage']):
        raise ValueError('homepage must be an https:// link, in plain characters (others as %-escapes)')


def file_entry(name, data):
    return {'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def check_pictures(files, cover, gallery, others):
    """The pictures among files: each one used, within the limits. Those of a tutorial are page.check_texts's, but for the total,
    and nothing says which of art/ are used."""
    art = {n for n in files if page.is_artwork(n)}
    names = {n for n in files if n.endswith(('.png', '.jpg')) and not page.TIP_PATH.match(n)} - art
    used = {n for n in (cover, *gallery, *others) if n}
    if used - names:
        raise ValueError(f'missing pictures: {", ".join(sorted(used - names))}')
    if names - used:
        raise ValueError(f'pictures nothing shows: {", ".join(sorted(names - used))}')
    for n in sorted(names):
        page.check_picture(n, files[n], cover=n == cover, wide=n == cover or n in gallery)
    for n in sorted(art):
        page.check_picture(n, files[n], wide=False)
    total = sum(len(d) for n, d in files.items() if n.endswith(('.png', '.jpg')))
    if total > page.PICTURES_LIMIT:
        raise ValueError(f'the pictures have {total // 1024} KB together; at most {page.PICTURES_LIMIT // 1024} KB')


def pictures(path, files, cover, gallery):
    """An entry's "pictures": the ones the catalog shows before the mod is installed."""
    out = {'path': path}
    if cover:
        out['cover'] = file_entry(cover, files[cover])
    if gallery:
        out['gallery'] = [file_entry(n, files[n]) for n in gallery]
    return out if len(out) > 1 else None


def check_mod_ini(folder, mid):
    m = read_kv(folder / 'mod.ini', MANIFEST_KEYS, MANIFEST_LIMIT)
    if m.get('id') != mid:
        raise ValueError('mod.ini id differs from the folder name')
    if m.get('api') not in ('1', '2') or m.get('language') != 'lua55-basic-v1':
        raise ValueError('mod.ini needs api=1 or api=2, and language=lua55-basic-v1')
    if m.get('coop') not in (None, 'shared', 'local', 'never'):
        raise ValueError('mod.ini coop must be shared, local or never')
    if not VERSION.match(m.get('version', '')) or len(m['version']) > 31:
        raise ValueError('mod.ini version must be three numbers, like 1.0.0')
    name = m.get('name', mid)
    page.text(name, 'mod.ini name', 96)
    requires = m['requires'].split(',') if m.get('requires') else []
    if any(not ID.match(r) for r in requires) or len(set(requires)) != len(requires) or len(requires) > 16:
        raise ValueError('mod.ini requires must be at most 16 distinct ids separated by commas')
    return m


class Bytes:
    """A part of a module, read from its start (docs of the format: webassembly.github.io/spec/core/binary)."""
    def __init__(self, data, name):
        self.data, self.at, self.name = data, 0, name

    def damaged(self):
        return ValueError(f'{self.name} is cut off or damaged')

    def take(self, size):
        if size > len(self.data) - self.at:
            raise self.damaged()
        self.at += size
        return self.data[self.at - size:self.at]

    def number(self):   # an unsigned LEB128 of at most 32 bits
        value = 0
        for shift in range(0, 35, 7):
            byte = self.take(1)[0]
            value |= (byte & 127) << shift
            if byte < 128 and value < 1 << 32:
                return value
        raise self.damaged()

    def count(self, most, what):
        n = self.number()
        if n > most:
            raise ValueError(f'{self.name} has {n} {what}, more than the {most} the game takes')
        return n

    def word(self):
        return self.take(self.number())


def plain(name):
    """A name from a module as a message may show it: it ends in the log of a pull request's check."""
    return re.sub(rb'[^ -~]', b'?', name[:40]).decode('ascii')


def check_module(data, name):
    """What the game checks before it makes a library of a module (runtime/wasm_check.c), but for the types of the calls it asks for:
    its sections in their order, those calls, its memory, how much it holds, and what goes out. The code itself is the game's to
    check. Gives the names of the functions that go out. Of the sections that only describe it, those compilers write are allowed.
    Debug information holds the folder it was built in, so nobody else could build the same file from the source."""
    if len(data) > WASM_LIMIT:
        raise ValueError(f'{name} is larger than 1 MB, the most the game takes')
    if data[:8] != b'\0asm\1\0\0\0':
        raise ValueError(f'{name} is not a WebAssembly module (version 1)')
    whole, last = Bytes(data[8:], name), -1
    types, asked, functions, out, bodies, memory = [], set(), [], {}, 0, False
    while whole.at < len(whole.data):
        kind = whole.take(1)[0]
        r = Bytes(whole.word(), name)
        if kind == 0:
            what = r.word()
            if what.startswith(b'.debug_') or what in (b'sourceMappingURL', b'external_debug_info'):
                raise ValueError(f'{name} has debug information, with the folder it was built in. Build it without, so that '
                                 'others get the same file: -Wl,--strip-all in C, -C strip=symbols in Rust')
            if what not in CUSTOM:
                raise ValueError(f'{name} has a section {what[:40]!r}, which the game does not use: strip it')
            continue
        if kind not in SECTIONS or SECTIONS.index(kind) <= last:
            raise r.damaged()
        last = SECTIONS.index(kind)
        if kind == 1:
            for _ in range(r.count(256, 'function types')):
                if r.take(1) != b'\x60':
                    raise ValueError(f'{name} has a type of a kind the game does not run')
                types.append(tuple(r.take(r.count(32, 'values in a function type')) for _ in range(2)))
        elif kind == 2:
            for _ in range(r.number()):
                where, what = r.word(), r.word()
                if where != b'host' or r.take(1) != b'\0' or what.decode('ascii', 'replace') not in CALLS:
                    raise ValueError(f'{name} asks for {plain(where)}.{plain(what)}, which the game does not have')
                if what in asked:
                    raise ValueError(f'{name} asks for host.{what.decode()} twice, which the game refuses')
                asked.add(what)
                if r.number() >= len(types):
                    raise r.damaged()
        elif kind == 3:
            functions = [r.number() for _ in range(r.count(1000, 'functions'))]
        elif kind == 4:
            for _ in range(r.count(1, 'tables')):
                if r.take(1) != b'\x70':
                    raise ValueError(f'{name} has a table of a kind the game does not run')
                capped = r.take(1)[0]
                low = r.count(1024, 'table entries')
                if capped > 1 or capped and r.number() < low:
                    raise r.damaged()
        elif kind == 5:
            count = r.number()
            flags = r.take(1)[0] if count else 0
            if count != 1 or flags != 1 or not r.number() <= (most := r.number()) <= WASM_PAGES:
                raise ValueError(f'{name} needs one memory with a largest size, {WASM_PAGES} pages (1 MB) at most: '
                                 '-Wl,--max-memory=131072 in C, -C link-arg=-zstack-size=8192 -C link-arg=--max-memory=1048576 in Rust')
            memory = most > 0
        elif kind == 7:
            for _ in range(r.number()):
                raw, of, index = r.word(), r.take(1)[0], r.number()
                what = raw.decode('ascii', 'replace')
                if what in out or (of, index) != (2, 0) and what == 'memory' or what != 'memory' and (
                        of or what not in HANDLERS | PAGE_CALLS | {'draw'}):
                    raise ValueError(f'{name} exports {plain(raw)}{" twice" if what in out else ""}, which the game does not use: it refuses such a module')
                out[what] = index
        elif kind == 10:
            bodies = r.number()
            for _ in range(bodies):
                size = r.number()
                if size > BODY_LIMIT:
                    raise ValueError(f'{name} has a function of more than {BODY_LIMIT // 1024} KB, the most the game takes')
                body, held = Bytes(r.take(size), name), 0
                for _ in range(body.count(1000, 'groups of local variables in one function')):
                    held += body.number()
                    body.take(1)
                if held > 1000:
                    raise ValueError(f'{name} has more than 1000 local variables in one function, the most the game takes')
            if len(r.data) > CODE_LIMIT:
                raise ValueError(f'{name} has more than {CODE_LIMIT // 1024} KB of code, the most the game takes')
        elif kind == 8:
            r.number()
        else:   # globals, segments
            r.count(256 if kind == 6 else 1000, 'globals' if kind == 6 else 'segments')
            if kind != 12:
                r.at = len(r.data)
        if r.at != len(r.data):
            raise r.damaged()
    if bodies != len(functions):
        raise whole.damaged()
    if not memory or out.pop('memory', None) is None or not out:
        raise ValueError(f'{name} must export its memory and a function the game calls')
    for what, index in out.items():
        own = index - len(asked)   # the calls come first
        if not 0 <= own < len(functions) or functions[own] >= len(types):
            raise whole.damaged()
        if types[functions[own]] != EXPORTS.get(what, (b'', b'')):
            raise ValueError(f'{name}: {what} takes or gives other values than the game\'s: compare it with docs/wasm-mods.md of the game')
    return set(out)


def check_modules(files, modules, used):
    """Each module, and that it has the functions of what mod.json names it for. used: {key: file} (page.modules_of)."""
    out = {n: check_module(files[n], n) for n in modules}
    for n, does in out.items():
        if does & PAGE_CALLS and PAGE_CALLS - does:
            raise ValueError(f'{n} has part of a page: the game wants all of {", ".join(sorted(PAGE_CALLS))}, or none')
    for key, needed in (('draw', {'draw'}), ('menu', PAGE_CALLS)):
        lacks = sorted(needed - out[used[key]]) if key in used else ()
        if lacks:
            raise ValueError(f'mod.json: "{key}" names {used[key]}, which does not export {", ".join(lacks)}')
    if used.get('script') in out and not out[used['script']] - PAGE_CALLS - {'draw'}:
        raise ValueError(f'mod.json: "script" names {used["script"]}, which exports no function of a script, such as init')


def check_source(files, modules, info):
    """What a reviewer needs of a mod with .wasm files: the source, in src/ or behind a link that can't change, and how the
    files are built from it. src/ is not in the lists, so players don't download it."""
    src = {n: d for n, d in files.items() if n.startswith('src/')}
    if not modules:
        if src or info.get('source') or info.get('build'):
            raise ValueError('src/, source= and build= belong to a mod with a .wasm file')
        return
    if bool(src) == bool(info.get('source')):
        raise ValueError('a mod with a .wasm file needs its source: in src/, or in info.ini as source=, not both')
    if info.get('source'):
        page.text(info['source'], 'source', 256)
        if not COMMIT.match(info['source']) or {'.', '..'} & set(info['source'].split('/')):   # /../ would lead to another page
            raise ValueError('source must be a link to one commit on github.com, gitlab.com or codeberg.org, with its 40 '
                             'digits, such as https://github.com/you/mod/tree/<commit>: what a branch or tag shows can change')
    build = page.text(info.get('build', ''), 'info.ini: build= (the compiler with its version, and the command)', 600)
    if not re.search(r'[0-9]+\.[0-9]', build) or any(n not in build for n in modules):
        raise ValueError(f'info.ini: build= needs the compiler\'s version and the command that makes {", ".join(modules)}')
    if len(src) > SRC_FILES or sum(map(len, src.values())) > SRC_LIMIT:
        raise ValueError(f'src/ may hold {SRC_FILES} files and {SRC_LIMIT // 1024} KB; link a larger source with source=')
    for n, data in src.items():
        try:
            body = data.decode('utf-8')
        except UnicodeDecodeError:
            raise ValueError(f'{n} is not a text in UTF-8') from None
        if page.CONTROL.search(body.replace('\n', '').replace('\t', '')) or any(unicodedata.category(c) == 'Cf' or c in '\u115f\u1160\u3164\uffa0' for c in body):   # it would read otherwise than it compiles
            raise ValueError(f'{n} has a control character, or a mark that is not seen or reorders what is shown')


def check_zip(info, ini):
    """The "zip" of an entry, from the info.ini of a mod whose game files are on its author's page; None for one without."""
    got = [k for k in ('url', 'sha256', 'size') if info.get(k)]
    if not got:
        return None
    if len(got) < 3:
        raise ValueError('info.ini: url, sha256 and size go together: the zip with the mod\'s game files')
    if not info.get('homepage'):
        raise ValueError('info.ini: url needs homepage=, the page the zip is on')
    if ini:
        raise ValueError('a mod.ini can\'t go with game files from a zip; leave it out and name the script in mod.json')
    if SIZE.match(info['size']) and int(info['size']) > ZIP_LIMIT:
        raise ValueError('info.ini: the zip may have at most 1 GB')
    out = check_file_fields(info, False, 'info.ini: ')
    if len(out['url'].encode()) > ZIP_URL_LIMIT:
        raise ValueError(f'info.ini: url may have at most {ZIP_URL_LIMIT} bytes')
    return out


def check_package(folder):
    mid = folder.name
    if not ID.match(mid):
        raise ValueError('folder name is not a valid id (a-z first, then a-z 0-9 . _ -, at most 64, no dot at the end)')
    page.check_name(mid)
    files = package_files(folder)
    ini, lua, mj = 'mod.ini' in files, 'main.lua' in files, 'mod.json' in files
    modules = sorted(n for n in files if n.endswith('.wasm') and '/' not in n)
    spoken = [n for n in files if n.startswith(('text/', 'tutorial/'))]
    if ini and modules:
        raise ValueError('a .wasm file is named by mod.json, in a mod without a mod.ini')
    if ini and spoken:
        raise ValueError(f'{spoken[0]} has no effect beside a mod.ini; leave out mod.ini and name the script in mod.json')
    fourth = [n for n in files if n.startswith(('art/', 'romfs/'))]
    if ini and fourth:
        raise ValueError(f'{fourth[0]} can\'t go with a mod.ini; leave it out and name the script in mod.json')
    if 'info.ini' not in files:
        raise ValueError('info.ini is missing')
    if not ini and not mj:
        raise ValueError('mod.ini or mod.json is missing')
    if ini and not lua:
        raise ValueError('main.lua is missing')
    info = read_kv(folder / 'info.ini', INFO_KEYS, INFO_LIMIT)
    pin = check_zip(info, ini)
    m = check_mod_ini(folder, mid) if ini else {}
    j = page.check_mod_json(files['mod.json'], mid, lua and not ini, modules, bool(pin)) if mj else {}
    check_modules(files, modules, page.modules_of(j))
    if ini and mj:
        # the game reads these only of a mod that is on in the game-file mods' list, which one with a mod.ini isn't
        dead = sorted(k for k in j if k in page.DATA_KEYS | {'requires', 'all_or_nothing', 'game_versions', 'tutorial'})
        if dead:
            raise ValueError(f'mod.json: {", ".join(dead)} have no effect beside a mod.ini; leave out mod.ini and name '
                             'the script in mod.json')
        for key in ('name', 'version'):
            if j.get(key, m.get(key)) != m.get(key):
                raise ValueError(f'mod.ini and mod.json give a different {key}')
        if {'both': 'shared'}.get(j.get('coop'), j.get('coop', m.get('coop', 'shared'))) != m.get('coop', 'shared'):
            raise ValueError('mod.ini and mod.json give a different coop')
    fourth += ['"features"'] if 'features' in j else []
    if pin and fourth:
        raise ValueError(f'a mod whose game files are in a zip can\'t have {fourth[0]} here: the game installs one or the other')
    patches = page.check_patches(files)
    page.check_texts(files, j)
    if not ini and 'version' not in j:
        raise ValueError('mod.json needs a "version"')
    if not ini and len(mid) > 63:   # what the game keeps of the id for a mod.json's flags and rules
        raise ValueError('the id of a mod without a mod.ini has at most 63 characters')
    script = lua or 'script' in j
    if not script and not pin and not patches and not set(j) & {'draw', 'menu', 'tutorial'} and not (set(j) & (page.DATA_KEYS | {'settings'}) or any(n.startswith('collections/') for n in files)):
        raise ValueError('the mod does nothing: no script, and a mod.json without settings, logic, flags or the like')
    if lua:
        src = files['main.lua']
        if not src or len(src) > SOURCE_LIMIT or src[:1] == b'\x1b':
            raise ValueError('main.lua must be Lua source of 1 byte to 64 KiB (no bytecode)')
        for name in (b'init', b'shutdown'):   # the game starts no script without both
            if not re.search(rb'\b' + name + rb'\b', src):
                raise ValueError(f'main.lua has no {name.decode()} function: the game needs init and shutdown')
    for n in ('LICENSE', 'LICENSE.txt'):
        if len(files.get(n, b'')) > page.TEXT_LIMIT:
            raise ValueError(f'{n} is larger than {page.TEXT_LIMIT} bytes')
    check_texts(info, ('description', 'author', 'license'))
    check_source(files, modules, info)
    card = j.get('card', {})
    gallery = page.gallery(card.get('gallery', []), 'card.gallery')
    if len(set(gallery)) != len(gallery):
        raise ValueError('card.gallery names a picture twice')
    shown = [p for n, data in files.items() if page.doc_lang(n) for p in page.doc_pictures(data, n)]
    shown += [page.check_collection(data, n) for n, data in files.items() if page.COLLECTION_PATH.match(n)]
    if sum(1 for n in files if n.startswith('collections/')) > 4:
        raise ValueError('collections/ may hold at most 4 files')
    check_pictures(files, card.get('cover'), gallery, shown)
    entry = {'id': mid, 'kind': 'lua' if script else 'romfs', 'name': m.get('name') or j.get('name') or mid,
             'version': m.get('version') or j['version'], 'requires': m['requires'].split(',') if m.get('requires') else [],
             'description': info['description'], 'author': info['author'], 'license': info['license'],
             'homepage': info.get('homepage', ''), 'path': f'mods/{mid}'}
    old = None
    if ini and m['api'] == '1' and 'coop' not in m and set(j) <= page.SHOWN_KEYS:
        old = dict(entry, files=[file_entry(n, d) for n, d in files.items() if n in OLD_FILES])
    entry['files'] = [file_entry(n, d) for n, d in files.items() if not n.startswith('src/')]
    if pin:
        entry['zip'] = pin
    elif not script and not patches:
        entry['gamefiles'] = 'no'
    if patches:
        entry[PATCHES] = patches
    if modules:
        entry[MODULE] = {k: hashlib.sha256(files[j[k]]).hexdigest() for k in ('script', 'draw') if j.get(k) in modules}
    entry[USES] = [('feature', f) for f in j.get('features', [])] + ([('build', j['build'])] if 'build' in j else [])
    entry[DEPENDS] = [d if isinstance(d, str) else d['id'] for d in j.get('depends', [])]
    coop = {'coop': m['coop']} if m.get('coop') else {}   # mod.ini's, for a page the mod.json gives none
    return finish(entry, old, page.needs(j, script), page.page_of({**coop, **j}, descriptions(info)),
                  pictures(f'mods/{mid}', files, card.get('cover'), gallery), INSTALL_ZIP if pin else INSTALL_PATCH if fourth else INSTALL_WASM if modules or spoken else INSTALL)


def finish(entry, old, needs, shown, pics, install=INSTALL):
    """An entry of index-4.json, with its form in the older lists beside it."""
    entry.update(install=install, needs=needs)
    if pics:
        entry['pictures'] = pics
    if shown:
        entry['about'] = shown   # not "page": a mod downloaded by hand has its download address there
    entry[OLD] = old
    return entry


def link_pictures(path):
    """(files, cover, gallery) of links/<id>/, the pictures of a linked mod."""
    folder = path.parent / path.name[:-len('.ini')]
    if folder.is_symlink():
        raise ValueError(f'{folder.name}/ is a link')
    if not folder.is_dir():
        return {}, None, []
    files = {}
    for p in sorted(folder.iterdir()):
        if p.is_symlink() or not p.is_file() or not re.fullmatch(r'(cover|[1-8])\.(png|jpg)', p.name):
            raise ValueError(f'{folder.name}/{p.name}: the folder holds cover.jpg or .png and 1 to 8 .jpg or .png')
        files[p.name] = p.read_bytes()
    by_name = {}
    for n in files:
        if by_name.setdefault(n.split('.')[0], n) != n:
            raise ValueError(f'{folder.name}/ has two pictures {n.split(".")[0]}')
    gallery = [by_name[k] for k in sorted(by_name) if k != 'cover']
    if [n.split('.')[0] for n in gallery] != [str(i + 1) for i in range(len(gallery))]:
        raise ValueError(f'{folder.name}/: the pictures are numbered 1, 2, 3 and so on')
    check_pictures(files, by_name.get('cover'), gallery, ())
    return files, by_name.get('cover'), gallery


def check_file_fields(m, manual, where):
    """The download fields of an entry or a part: (page and file) or url, sha256 and size."""
    link = ('page', 'file') if manual else ('url',)
    for need in (*link, 'sha256', 'size'):
        if not m.get(need):
            raise ValueError(f'{where}needs {need}=')
    if manual and m.get('url'):
        raise ValueError(f'{where}a download=manual entry has page= and file=, not url=')
    if not manual and (m.get('page') or m.get('file')):
        raise ValueError(f'{where}page= and file= belong to download=manual entries')
    link = m['page' if manual else 'url']
    if not HTTPS.match(link) or len(link.encode()) > LINK_URL_LIMIT:
        raise ValueError(f'{where}' + ('page' if manual else 'url') +
                         f' must be an https:// link of at most {LINK_URL_LIMIT} bytes, in plain characters (others as %-escapes)')
    if manual and re.search(r'[/\\]', page.text(m['file'], f'{where}file', 200)):
        raise ValueError(f'{where}file must be the downloaded file\'s name, without a folder')
    if not SHA.match(m['sha256']):
        raise ValueError(f'{where}sha256 must be 64 lowercase hex digits')
    if not SIZE.match(m['size']) or not 0 < int(m['size']) <= 4 << 30:
        raise ValueError(f'{where}size must be the file size in bytes')
    if not manual and int(m['size']) > DOWNLOAD_LIMIT:
        raise ValueError(f'{where}size is more than 1 GB, the most the library lists by url=, since the game doesn\'t install more; list the mod with download=manual')
    out = {'page': m['page'], 'file': m['file']} if manual else {'url': m['url']}
    out.update(sha256=m['sha256'], size=int(m['size']))
    return out


def check_link(path):
    mid = path.stem
    if not ID.match(mid):
        raise ValueError('file name is not a valid id (a-z first, then a-z 0-9 . _ -, at most 64, no dot at the end)')
    page.check_name(mid)
    if path.is_symlink():
        raise ValueError('is a link')
    m = read_kv(path, LINK_KEYS, LINK_LIMIT)
    manual = m.get('download') == 'manual'
    if m.get('download') not in (None, 'manual'):
        raise ValueError('download may only be manual')
    if m.get('archive') not in (None, 'zip', 'rar'):
        raise ValueError('archive may only be zip or rar')
    check_texts(m, ('name', 'version', 'description', 'author', 'homepage'))
    page.text(m['name'], 'name', NAME_LIMIT)
    page.text(m['version'], 'version', 31)
    if m.get('archive') == 'rar' and (manual or any(PART_KEY.match(k) for k in m)):
        raise ValueError('archive=rar is for url entries; the manager reads a picked file or a part by its bytes')
    if m.get('gamefiles') not in (None, 'no'):
        raise ValueError('gamefiles may only be no (a mod without romfs/)')
    files, cover, gallery = link_pictures(path)
    if files and not m.get('pictures_from', '').strip():
        raise ValueError('needs pictures_from=: whose the pictures are, and where they allow their use here')
    shown = {'card': {'category': m['category'].split(',')}} if m.get('category') else {}
    if shown:
        page.categories(shown['card']['category'])
    lines = points(m)
    if lines:
        card = shown.setdefault('card', {})
        card['points'] = lines.pop('en')
        if lines:
            card['text'] = {lang: {'points': got} for lang, got in lines.items()}
    if m.get('coop') not in (None, 'never'):
        raise ValueError('coop may only be never (the mod is not for co-op)')
    if m.get('saves_need') not in (None, 'none'):
        raise ValueError('saves_need may only be none (saves keep working without the mod)')
    if m.get('coop'):
        shown['coop'] = m['coop']
    if m.get('saves_need'):
        shown['saves_need'] = {'which': m['saves_need']}
    pics = pictures(f'links/{mid}', files, cover, gallery)
    needs = page.check_needs([n for n in m.get('needs', '').split(',') if n], 'needs')
    if set(page.MODULE_NEEDS.values()) & set(needs):
        raise ValueError(f'needs: a linked mod can\'t bring a .wasm, which {", ".join(page.MODULE_NEEDS.values())} are for; host the mod here (README.md, "A WebAssembly module")')
    shown = page.page_of(shown, descriptions(m))

    def done(entry):
        # one that needs something of a newer game, or has no game files, is not for the older lists
        extra = {'gamefiles': 'no'} if m.get('gamefiles') else {}
        return finish(dict(entry, **extra), None if needs or m.get('gamefiles') else entry, needs, shown, pics)
    parts = {}
    for key, value in m.items():
        p = PART_KEY.match(key)
        if p:
            parts.setdefault(p.group(1), {})[p.group(2)] = value
    entry = {'id': mid, 'kind': 'romfs', 'name': m['name'], 'version': m['version'], 'requires': [],
             'description': m['description'], 'author': m['author'], 'license': m.get('license', ''),
             'homepage': m['homepage']}
    if manual:
        entry['download'] = 'manual'
    if m.get('archive') == 'rar':
        entry['archive'] = 'rar'
    if not parts:
        entry.update(check_file_fields(m, manual, ''))
        entry['notes'] = m.get('notes', '')
        return done(entry)
    if any(m.get(k) for k in ('url', 'page', 'file', 'sha256', 'size')):
        raise ValueError('an entry with parts has its url/page/file/sha256/size on each part, not at the top')
    out = []
    for pid, fields in parts.items():
        where = f'part.{pid}: '
        if not ID.match(f'{mid}.{pid}'):
            raise ValueError(f'{where}{mid}.{pid} is longer than 64 characters')
        page.text(fields.get('name'), f'{where}name', NAME_LIMIT)
        page.text(fields.get('description', ''), f'{where}description', 799, empty=True)
        part = {'id': pid, 'name': fields['name'], 'description': fields.get('description', '')}
        part.update(check_file_fields(fields, manual, where))
        includes = [i for i in fields.get('includes', '').split(',') if i]
        bad = [i for i in includes if i not in parts or i == pid]
        if bad:
            raise ValueError(f'{where}includes names no other part: {", ".join(bad)}')
        if len(set(includes)) != len(includes):
            raise ValueError(f'{where}includes names a part twice')
        part['includes'] = includes
        out.append(part)
    if len({p['sha256'] for p in out}) != len(out):
        raise ValueError('two parts have the same sha256')
    inside = {p['id']: set(p['includes']) for p in out}
    for pid in inside:   # a part can't contain a part that contains it, directly or through others
        seen, todo = set(), list(inside[pid])
        while todo:
            i = todo.pop()
            if i == pid:
                raise ValueError(f'part.{pid}: includes itself through other parts')
            if i not in seen:
                seen.add(i)
                todo += inside[i]
    entry['parts'] = out
    entry['notes'] = m.get('notes', '')
    return done(entry)


def build():
    mods, errors = [], []
    for folder in sorted(MODS.iterdir()) if MODS.is_dir() else []:   # git keeps no empty folder
        try:
            if not folder.is_dir():
                raise ValueError('only folders, one for each mod, belong in mods/')
            mods.append(check_package(folder))
        except (ValueError, UnicodeDecodeError) as e:
            errors.append(f'mods/{folder.name}: {e}')
    for path in sorted(LINKS.glob('*')) if LINKS.is_dir() else []:
        if path.is_dir() and path.with_name(path.name + '.ini').is_file():
            continue   # its pictures, read with it
        try:
            if path.suffix != '.ini' or not path.is_file():
                raise ValueError('only <id>.ini files, and folders with the pictures of one, belong in links/')
            mods.append(check_link(path))
        except (ValueError, UnicodeDecodeError) as e:
            errors.append(f'links/{path.name}: {e}')
    seen = set()
    for m in sorted(mods, key=lambda m: m['id']):   # a part installs as the mod <id>.<part id>: ids share one space
        for mid in [m['id']] + [f'{m["id"]}.{p["id"]}' for p in m.get('parts', [])]:
            if mid in seen:
                errors.append(f'{mid}: the id is used twice (as a mod, or as an entry\'s part)')
            seen.add(mid)
    mods.sort(key=lambda m: m['id'])
    scripts = {m['id'] for m in mods if m['kind'] == 'lua'}   # the only mods the game looks for these among
    for m in mods:
        for r in m['requires']:
            if r not in scripts:
                errors.append(f'mods/{m["id"]}: requires {r}, which is no mod with a script in this repository')
    first = {}
    for m in mods:   # the game runs one of two mods with the same script, and draws one of two with the same drawing
        for what, sha in m.get(MODULE, {}).items():
            if first.setdefault((what, sha), m['id']) != m['id']:
                errors.append(f'mods/{m["id"]}: its {what} is the same file as that of {first[what, sha]}')
    old = {m['id'] for m in mods if m[OLD]}
    while True:   # a mod the older lists have needs those it requires there too
        lost = {m['id'] for m in mods if m['id'] in old and not set(m['requires']) <= old}
        if not lost:
            break
        old -= lost
    for m in mods:
        if m['id'] not in old:
            m[OLD] = None
    hold(mods)
    errors += read_withdrawals(mods)[1]
    return mods, errors


def uses(m):
    """[(kind, name)] of what an entry needs of the game, as in tools/capabilities.json. One of the older lists needs no way to
    install: the releases that read those install it."""
    way = [] if m.get(OLD) else [('install', f'install-{m.get("install", INSTALL)}')]
    return [('capability', n) for n in m.get('needs', [])] + m.get(USES, []) + way


def by_id(mods):
    """{id: entry} for every id a mod or a part installs as."""
    return {i: m for m in mods for i in [m['id']] + [f'{m["id"]}.{p["id"]}' for p in m.get('parts', [])]}


def reached(m, entry_of):
    """The entries m needs, directly or through others; m itself when it is in a circle."""
    out, todo = {}, [m]
    while todo:
        one = todo.pop()
        for i in one['requires'] + one.get(DEPENDS, []):
            if i in entry_of and entry_of[i]['id'] not in out:
                out[entry_of[i]['id']] = entry_of[i]
                todo.append(entry_of[i])
    return list(out.values())


def hold(mods):
    """Marks the entries that wait for a release (WAITS), and takes them out of the older lists: those that need something no full
    release has, and those that need such a mod, since nobody could install that."""
    for m in mods:
        lacks = [f'{capabilities.KINDS[kind]} {name}' for kind, name in uses(m) if not page.KNOWN.released(kind, name)]
        if lacks:
            m[WAITS] = lacks
    entry_of = by_id(mods)
    more = True
    while more:
        more = False
        for m in mods:
            needed = sorted({i for i in m['requires'] + m.get(DEPENDS, []) if i in entry_of and WAITS in entry_of[i]})
            if needed and WAITS not in m:
                m[WAITS] = [f'the mod {i}, which waits too' for i in needed]
                more = True
    for m in mods:
        if WAITS in m:
            m[OLD] = None
            continue
        since = [page.KNOWN.since(*use) for one in [m, *reached(m, entry_of)] for use in uses(one)]
        newest = max(since, key=capabilities.number, default=FIRST)
        if capabilities.number(newest) > capabilities.number(FIRST):
            m['from'] = newest   # only in index-4.json: a game older than that can say which release has all of it


def check_withdrawal(path, listed, taken):
    """The record of "withdrawn" that withdrawn/<id>.ini or withdrawn/<id>.<part>.ini gives. listed: {id: entry} of mods/
    and links/; taken: every id a listed mod or part installs as."""
    stem = path.stem
    if not ID.match(stem):
        raise ValueError('file name is not a valid id (a-z first, then a-z 0-9 . _ -, at most 64, no dot at the end)')
    page.check_name(stem)
    m = read_kv(path, WITHDRAWN_KEYS, WITHDRAWN_LIMIT)
    page.text(m.get('name'), 'name', NAME_LIMIT)
    if m.get('reason') not in REASONS:
        raise ValueError(f'reason must be one of: {", ".join(REASONS)}')
    date = m.get('date', '')
    try:
        if not DATE.match(date):
            raise ValueError
        datetime.date.fromisoformat(date)
    except ValueError:
        raise ValueError('date must be a day, such as 2000-12-31') from None
    mid, part = stem, m.get('part')   # ids may have dots: only part= tells a part's record from a mod's
    if part is not None:
        mid = stem[:-len(part) - 1]
        if not PART_ID.match(part) or not stem.endswith(f'.{part}') or not ID.match(mid):
            raise ValueError('part= is the end of the file\'s name, after the entry\'s id and a dot')
    out = {'id': mid}
    if part:
        out['part'] = part
    out.update(reason=m['reason'], date=date)
    if 'versions' not in m:
        if stem in taken:
            raise ValueError(f'{stem} is still listed: remove it from mods/ or links/, or name the withdrawn versions=')
    else:
        entry = listed.get(mid)
        if not entry or part and part not in [p['id'] for p in entry.get('parts', [])]:
            raise ValueError(f'versions= withdraws some versions of a listed mod, and {stem} is not listed' +
                             ('' if part or stem not in taken else ': a part\'s record has part='))
        versions = m['versions'].split(',')
        for v in versions:
            page.text(v, 'each of versions=', 31)
            if v != v.strip():   # any form: the entry may have been a link then
                raise ValueError(f'versions= has {v!r}: exact versions, separated by commas')
        if len(set(versions)) != len(versions):
            raise ValueError('versions= names a version twice')
        if entry['version'] in versions:
            raise ValueError(f'the listed version, {entry["version"]}, is one of the withdrawn ones')
        out['versions'] = versions
    notes = {k.partition('.')[2] or 'en': page.text(v, k, 160) for k, v in m.items() if k == 'note' or k in NOTES}
    if notes:
        if 'en' not in notes:
            raise ValueError('needs note=, the English one, beside its translations')
        out['note'] = notes
    return out


def read_withdrawals(mods):
    """(records, errors) of withdrawn/, against the listed mods."""
    listed = {m['id']: m for m in mods}
    taken = set(listed) | {f'{m["id"]}.{p["id"]}' for m in mods for p in m.get('parts', [])}
    records, errors = [], []
    if WITHDRAWN.is_symlink() or WITHDRAWN.exists() and not WITHDRAWN.is_dir():
        errors.append('withdrawn: must be a folder')
    for path in sorted(WITHDRAWN.iterdir()) if WITHDRAWN.is_dir() else []:
        try:
            if path.suffix != '.ini' or path.is_symlink() or not path.is_file():
                raise ValueError('only <id>.ini and <id>.<part>.ini files belong in withdrawn/')
            records.append(check_withdrawal(path, listed, taken))
        except (ValueError, UnicodeDecodeError) as e:
            errors.append(f'withdrawn/{path.name}: {e}')
    if len(records) > WITHDRAWN_MOST:
        errors.append(f'withdrawn/: more than {WITHDRAWN_MOST} records')
    gone = {f'{r["id"]}.{r["part"]}' if 'part' in r else r['id'] for r in records if 'versions' not in r}
    whole = tuple(r['id'] + '.' for r in records if 'versions' not in r and 'part' not in r)   # its parts went with it
    gone_of = lambda refs: sorted(r for r in refs if r in gone or r not in taken and r.startswith(whole))
    named = lambda refs: {r if isinstance(r, str) else r['id'] for r in refs}   # as page.check_related takes them
    for m in mods:
        folder = MODS / m['id']
        mj = folder / 'mod.json'
        depends = json.loads(mj.read_bytes()).get('depends', []) if 'path' in m and mj.is_file() else []
        for r in gone_of(set(m['requires']) | named(depends)):
            errors.append(f'mods/{m["id"]}: requires {r}, which is withdrawn')
        for f in sorted(folder.glob('collections/*.json')) if 'path' in m else []:
            for r in gone_of(named(json.loads(f.read_bytes())['mods'])):
                errors.append(f'mods/{m["id"]}: collections/{f.name} names {r}, which is withdrawn')
    return sorted(records, key=lambda r: (r['id'], r.get('part', ''))), errors


def listed_in(was):
    """({id: entry} that players get, {id: entry} that waits) of was, the text of an index-4.json; None when it can't be read."""
    try:
        data = json.loads(was)
        return tuple({m['id']: m for m in some} for some in (data['mods'], data.get('waiting', [])))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None   # to be written anew


def where(m):
    return f'mods/{m["id"]}' if 'path' in m else f'links/{m["id"]}.ini'


def unseen_zips(mods, was):
    """Errors for the mods whose zip is another than in was, the text of an index-4.json, at the same version."""
    got = listed_in(was)
    old = got[0] if got else {}   # nobody has one that waits
    return [f'mods/{m["id"]}: the zip changed but the version didn\'t: players get an update by its version' for m in mods
            if 'path' in m and m['id'] in old and old[m['id']].get('version') == m['version']
            and (old[m['id']].get('zip') or m.get('zip')) and old[m['id']].get('zip') != m.get('zip')]


def taken_away(mods, was):
    """Errors for the mods that players get by was, the text of an index-4.json, and that would wait now. A list has one version of
    a mod, so an update that waits would leave them without any."""
    got = listed_in(was)
    entry_of = by_id(mods)
    out = []
    for m in mods if got else []:
        if WAITS in m and m['id'] in got[0]:
            version = got[0][m['id']].get('version')
            new = sorted({o['id'] for o in reached(m, entry_of) if WAITS in o} - set(got[0]) - set(got[1]))
            if new and version == m['version']:   # it named one from elsewhere, which is added now
                out.append(f'{", ".join(new)}: waits for a release, and {m["id"]}, which is listed, needs it and would have to wait too: players would '
                           f'lose version {version} of that. Add {", ".join(new)} once a release has what it needs')
            else:
                out.append(f'{where(m)}: waits for a release with {", ".join(m[WAITS])}, and players would lose version {version}, which they can '
                           'install now: keep that one here until a release has what the new one needs')
    return out


def waiting_on_shelves(mods):
    """Warnings for the listed mods with a collection that names one that waits. The game turns on the others, and has only the id of
    that one to show."""
    entry_of = by_id(mods)
    out = []
    for m in mods:
        for f in sorted((MODS / m['id']).glob('collections/*.json')) if 'path' in m and WAITS not in m else []:
            for r in json.loads(f.read_bytes())['mods']:
                r = r if isinstance(r, str) else r['id']
                if WAITS in entry_of.get(r, {}):
                    out.append(f'{where(m)}: collections/{f.name} names {r}, which waits for a release. Until then players see its id there, as not '
                               'installed and not in the library')
    return out


def deprecated_names(mods, was):
    """(errors, warnings) for the mods that use a name that goes or is gone: an error for one that was, the text of an index-4.json,
    doesn't have yet."""
    got = listed_in(was)
    errors, warnings = [], []
    for m in mods:
        for kind, name in uses(m):
            notice = page.KNOWN.notice(kind, name)
            if notice:
                new = got is not None and m['id'] not in got[0] and m['id'] not in got[1]
                if new and not notice[0]:
                    errors.append(f'{where(m)}: {notice[1]}. A new mod can\'t use it')
                else:
                    warnings.append(f'{where(m)}: {notice[1]}')
    return errors, warnings


def for_every_manager(entry):
    """Whether an entry belongs in index.json too: one every manager installs, a Lua mod or a zip downloaded from its
    url."""
    return entry['kind'] == 'lua' or not (entry.get('download') or entry.get('parts') or entry.get('archive') == 'rar')


def lists(mods):
    """{path: text} of the lists."""
    records = read_withdrawals(mods)[0]
    withdrawn = {'withdrawn': records} if records else {}
    dump = lambda data: json.dumps(data, indent=1, ensure_ascii=False) + '\n'
    old = [m[OLD] for m in mods if m[OLD]]
    entries = lambda waits: [{k: v for k, v in m.items() if not k.startswith('_')} for m in mods if (WAITS in m) == waits]
    waiting = {'waiting': entries(True)} if any(WAITS in m for m in mods) else {}
    return {INDEX: dump({'format': 2, 'mods': [m for m in old if for_every_manager(m)]}),
            INDEX3: dump({'format': 3, 'mods': old}),
            INDEX4: dump({'format': 4, 'mods': entries(False), **waiting, **withdrawn})}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--check', action='store_true', help='fail when a list is out of date')
    ap.add_argument('--part', nargs=2, metavar=('PART', 'FILE'),
                    help='print the file=, sha256= and size= lines of a download=manual part from its '
                         'downloaded FILE, and stop')
    ap.add_argument('--was', type=Path, metavar='FILE', help='the index-4.json before a change, for what depends on it: a zip that changed without a '
                         'new version, a listed mod that would wait, a new mod with a deprecated name')
    args = ap.parse_args()
    if args.part:
        pid, path = args.part[0], Path(args.part[1])
        if not PART_ID.match(pid):
            print(f'{pid}: a part id is a-z first, then a-z 0-9 -, at most 32', file=sys.stderr)
            return 1
        h, size = hashlib.sha256(), 0
        try:
            with open(path, 'rb') as f:
                for block in iter(lambda: f.read(1 << 20), b''):
                    h.update(block)
                    size += len(block)
        except OSError as e:
            print(f'{path}: {e.strerror}', file=sys.stderr)
            return 1
        print(f'part.{pid}.file={path.name}\npart.{pid}.sha256={h.hexdigest()}\npart.{pid}.size={size}')
        return 0
    mods, errors = build()
    warnings = waiting_on_shelves(mods)
    was = args.was or (None if args.check else INDEX4)
    if was and was.is_file():
        text = was.read_text(encoding='utf-8')
        found = unseen_zips(mods, text) + taken_away(mods, text)
        if args.was:
            errors += found
        else:   # a mod that isn't out yet may keep its version, or start to wait
            warnings += found
    before = was or INDEX4
    refused, warned = deprecated_names(mods, before.read_text(encoding='utf-8') if before.is_file() else '')
    errors += refused
    for w in warnings + warned:
        print(page.CONTROL.sub('?', f'warning: {w}'), file=sys.stderr)
    for e in errors:
        print(page.CONTROL.sub('?', e), file=sys.stderr)   # names and keys of a pull request end in the log of its check
    if errors:
        return 1
    for m in mods:
        if PATCHES in m:
            print(f'mods/{m["id"]}: {m[PATCHES]}')
    newer = [m['id'] for m in mods if not m[OLD] and WAITS not in m]
    if newer:
        print(f'only in index-4.json, as they need a game that reads it: {", ".join(newer)}')
    for m in mods:
        if WAITS in m:
            print(f'{where(m)}: not shown to players yet. It waits for a release with {", ".join(m[WAITS])}')
    out = lists(mods)
    if args.check:
        stale = [p.name for p, text in out.items() if not p.is_file() or p.read_text(encoding='utf-8') != text]
        if stale:
            print(f'{" and ".join(stale)} out of date: run python tools/build_index.py and commit', file=sys.stderr)
            return 1
        print(f'{len(mods)} mods checked, the lists are up to date')
        return 0
    for path, text in out.items():
        path.write_text(text, encoding='utf-8', newline='\n')
    print(f'{len(mods)} mods checked, the lists are written')
    return 0


if __name__ == '__main__':
    sys.exit(main())
