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
  mod.json             a mod of settings, rules, flags or collections, without a script (kind "romfs": it is switched
                       in the same list as a game-file mod)
and the files its page uses: README.md, CHANGELOG.md, their translations, pictures/, card/, collections/. The checks
follow the game's own loader (runtime/mod_package.c in xcx-recomp) and tools/mod_page.py. Native providers (provider.ini,
native/) are not accepted here: they are trusted code and need a review of their own. Nor is romfs/: files made for the
game's own stay on their author's page.

An entry of links/ may have a folder links/<id>/ with cover.jpg (or .png) and 1.jpg to 8.jpg, shown before the mod is
installed.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import mod_page as page

ROOT = Path(__file__).resolve().parent.parent
MODS = ROOT / 'mods'
INDEX = ROOT / 'index.json'
INDEX3 = ROOT / 'index-3.json'
INDEX4 = ROOT / 'index-4.json'
INSTALL = 1   # the ways to install an entry of index-4.json; raised when one is added that its readers don't know
ID, VERSION = page.ID, page.VERSION
MANIFEST_KEYS = {'id', 'api', 'language', 'version', 'name', 'requires', 'coop'}
DESCRIPTIONS = {f'description.{lang}' for lang in page.LANGS}
TEXT_LIMITS = {'author': 63, 'description': 399, 'notes': 599, 'homepage': 199, 'license': 199}   # bytes the game keeps
INFO_KEYS = {'description', 'author', 'license', 'homepage'} | DESCRIPTIONS
SOURCE_LIMIT = 65536
MANIFEST_LIMIT = 4096
LINKS = ROOT / 'links'
LINK_KEYS = {'name', 'version', 'description', 'author', 'license', 'homepage', 'url', 'sha256', 'size', 'notes',
             'download', 'page', 'file', 'archive', 'gamefiles', 'category', 'needs', 'pictures_from'} | DESCRIPTIONS
PART_FIELDS = {'name', 'description', 'url', 'page', 'file', 'sha256', 'size', 'includes'}
PART_KEY = re.compile(r'part\.([a-z][a-z0-9-]{0,31})\.([a-z0-9]+)\Z')   # the part id as PART_ID
LINK_LIMIT = 16384
INFO_LIMIT = 16384    # room for the translated descriptions
PART_ID = re.compile(r'[a-z][a-z0-9-]{0,31}\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')
SIZE = re.compile(r'[0-9]{1,10}\Z')
NAME_LIMIT = 95    # bytes the game (mod_library.c) and XCX Setup's library.ini keep of a name
LINK_URL_LIMIT = 399   # bytes the game keeps of a url (mod_library.c); a longer one would be cut
HTTPS = page.HTTPS
OLD_FILES = {'mod.ini', 'main.lua', 'info.ini', 'README.md', 'LICENSE', 'LICENSE.txt'}   # what older managers install
CODE_FILES = OLD_FILES - {'README.md'} | {'mod.json'}
OLD = '_old'          # a key of an entry while it is built: its form in index.json and index-3.json, None when it has none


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
        if not sep or key not in keys and not (part and part.group(2) in PART_FIELDS):
            raise ValueError(f'{path.name}: unknown or malformed line {line!r}')
        if key in out:
            raise ValueError(f'{path.name}: {key} appears twice')
        out[key] = value
    return out


def package_files(folder):
    """{path below the folder: bytes} of a package; names that are no part of one are refused."""
    out = {}
    if folder.is_symlink():
        raise ValueError('the folder is a link')
    for p in sorted(folder.rglob('*'), key=lambda p: p.relative_to(folder).as_posix()):   # one order on every system
        name = p.relative_to(folder).as_posix()
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            raise ValueError(f'{name} is not a plain file')
        if p.is_dir():
            continue
        if not (name in CODE_FILES or page.doc_lang(name) or page.PICTURE_PATH.match(name) or
                page.COLLECTION_PATH.match(name)) or len(name) > page.PATH_LIMIT:
            raise ValueError(f'unexpected file: {name}')
        page.check_name(name)
        out[name] = p.read_bytes()
        if not out[name]:
            raise ValueError(f'{name} is empty')
        if not name.endswith(('.png', '.jpg')) and b'\r' in out[name]:   # git stores LF, and the hash is of what git stores
            raise ValueError(f'{name} has Windows line endings: save it with LF')
        if len(out) > page.FILES_LIMIT:
            raise ValueError(f'more than {page.FILES_LIMIT} files')
    return out


def descriptions(m):
    """{language: description} of an info.ini or links/<id>.ini; the catalog shows one where it shows a tagline."""
    return {k.partition('.')[2]: page.text(v, k, 160) for k, v in m.items() if k in DESCRIPTIONS and v}


def check_texts(m, needed):
    """The texts of an info.ini or links/<id>.ini: the needed ones are there, and the game can keep each."""
    for need in needed:
        if not m.get(need, '').strip():
            raise ValueError(f'needs {need}=')
    for k, most in TEXT_LIMITS.items():
        if m.get(k):
            page.text(m[k], k, most)
    if m.get('homepage') and not HTTPS.match(m['homepage']):
        raise ValueError('homepage must be an https:// link')


def file_entry(name, data):
    return {'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}


def check_pictures(files, cover, gallery, others):
    """The pictures among files: each one used, within the limits."""
    names = {n for n in files if n.endswith(('.png', '.jpg'))}
    used = {n for n in (cover, *gallery, *others) if n}
    if used - names:
        raise ValueError(f'missing pictures: {", ".join(sorted(used - names))}')
    if names - used:
        raise ValueError(f'pictures nothing shows: {", ".join(sorted(names - used))}')
    for n in sorted(names):
        page.check_picture(n, files[n], cover=n == cover, wide=n == cover or n in gallery)
    total = sum(len(files[n]) for n in names)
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
    if m.get('coop') not in (None, 'shared', 'local'):
        raise ValueError('mod.ini coop must be shared or local')
    if not VERSION.match(m.get('version', '')) or len(m['version']) > 31:
        raise ValueError('mod.ini version must be three numbers, like 1.0.0')
    name = m.get('name', mid)
    page.text(name, 'mod.ini name', 96)
    requires = m['requires'].split(',') if m.get('requires') else []
    if any(not ID.match(r) for r in requires) or len(set(requires)) != len(requires) or len(requires) > 16:
        raise ValueError('mod.ini requires must be at most 16 distinct ids separated by commas')
    return m


def check_package(folder):
    mid = folder.name
    if not ID.match(mid):
        raise ValueError('folder name is not a valid id (a-z first, then a-z 0-9 . _ -, at most 64, no dot at the end)')
    page.check_name(mid)
    files = package_files(folder)
    ini, lua, mj = 'mod.ini' in files, 'main.lua' in files, 'mod.json' in files
    if 'info.ini' not in files:
        raise ValueError('info.ini is missing')
    if not ini and not mj:
        raise ValueError('mod.ini or mod.json is missing')
    if ini and not lua:
        raise ValueError('main.lua is missing')
    m = check_mod_ini(folder, mid) if ini else {}
    j = page.check_mod_json(files['mod.json'], mid, lua and not ini) if mj else {}
    if ini and mj:
        # the game reads these only of a mod that is on in the game-file mods' list, which one with a mod.ini isn't
        dead = sorted(k for k in j if k in page.DATA_KEYS | {'requires', 'all_or_nothing', 'game_versions'})
        if dead:
            raise ValueError(f'mod.json: {", ".join(dead)} have no effect beside a mod.ini; leave out mod.ini and name '
                             'the script in mod.json')
        for key in ('name', 'version'):
            if j.get(key, m.get(key)) != m.get(key):
                raise ValueError(f'mod.ini and mod.json give a different {key}')
        if {'both': 'shared'}.get(j.get('coop'), j.get('coop', m.get('coop', 'shared'))) != m.get('coop', 'shared'):
            raise ValueError('mod.ini and mod.json give a different coop')
    if not ini and 'version' not in j:
        raise ValueError('mod.json needs a "version"')
    if not ini and len(mid) > 63:   # what the game keeps of the id for a mod.json's flags and rules
        raise ValueError('the id of a mod without a mod.ini has at most 63 characters')
    if not lua and not (set(j) & (page.DATA_KEYS | {'settings'}) or any(n.startswith('collections/') for n in files)):
        raise ValueError('the mod does nothing: no main.lua, and a mod.json without settings, logic, flags or the like')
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
    info = read_kv(folder / 'info.ini', INFO_KEYS, INFO_LIMIT)
    check_texts(info, ('description', 'author', 'license'))
    card = j.get('card', {})
    gallery = page.gallery(card.get('gallery', []), 'card.gallery')
    if len(set(gallery)) != len(gallery):
        raise ValueError('card.gallery names a picture twice')
    shown = [p for n, data in files.items() if page.doc_lang(n) for p in page.doc_pictures(data, n)]
    shown += [page.check_collection(data, n) for n, data in files.items() if page.COLLECTION_PATH.match(n)]
    if sum(1 for n in files if n.startswith('collections/')) > 4:
        raise ValueError('collections/ may hold at most 4 files')
    check_pictures(files, card.get('cover'), gallery, shown)
    entry = {'id': mid, 'kind': 'lua' if lua else 'romfs', 'name': m.get('name') or j.get('name') or mid,
             'version': m.get('version') or j['version'], 'requires': m['requires'].split(',') if m.get('requires') else [],
             'description': info['description'], 'author': info['author'], 'license': info['license'],
             'homepage': info.get('homepage', ''), 'path': f'mods/{mid}'}
    old = None
    if ini and m['api'] == '1' and 'coop' not in m and set(j) <= page.SHOWN_KEYS:
        old = dict(entry, files=[file_entry(n, d) for n, d in files.items() if n in OLD_FILES])
    entry['files'] = [file_entry(n, d) for n, d in files.items()]
    if not lua:
        entry['gamefiles'] = 'no'
    coop = {'coop': m['coop']} if m.get('coop') else {}   # mod.ini's, for a page the mod.json gives none
    return finish(entry, old, page.needs(j, lua), page.page_of({**coop, **j}, descriptions(info)),
                  pictures(f'mods/{mid}', files, card.get('cover'), gallery))


def finish(entry, old, needs, shown, pics):
    """An entry of index-4.json, with its form in the older lists beside it."""
    entry.update(install=INSTALL, needs=needs)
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
                         f' must be an https:// link of at most {LINK_URL_LIMIT} bytes')
    if manual and re.search(r'[/\\]', page.text(m['file'], f'{where}file', 200)):
        raise ValueError(f'{where}file must be the downloaded file\'s name, without a folder')
    if not SHA.match(m['sha256']):
        raise ValueError(f'{where}sha256 must be 64 lowercase hex digits')
    if not SIZE.match(m['size']) or not 0 < int(m['size']) <= 4 << 30:
        raise ValueError(f'{where}size must be the file size in bytes')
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
    pics = pictures(f'links/{mid}', files, cover, gallery)
    needs = page.check_needs([n for n in m.get('needs', '').split(',') if n], 'needs')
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
    for folder in sorted(MODS.iterdir()):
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
                errors.append(f'mods/{m["id"]}: requires {r}, which is no Lua mod of this repository')
    old = {m['id'] for m in mods if m[OLD]}
    while True:   # a mod the older lists have needs those it requires there too
        lost = {m['id'] for m in mods if m['id'] in old and not set(m['requires']) <= old}
        if not lost:
            break
        old -= lost
    for m in mods:
        if m['id'] not in old:
            m[OLD] = None
    return mods, errors


def for_every_manager(entry):
    """Whether an entry belongs in index.json too: one every manager installs, a Lua mod or a zip downloaded from its
    url."""
    return entry['kind'] == 'lua' or not (entry.get('download') or entry.get('parts') or entry.get('archive') == 'rar')


def lists(mods):
    """{path: text} of the lists."""
    dump = lambda data: json.dumps(data, indent=1, ensure_ascii=False) + '\n'
    old = [m[OLD] for m in mods if m[OLD]]
    return {INDEX: dump({'format': 2, 'mods': [m for m in old if for_every_manager(m)]}),
            INDEX3: dump({'format': 3, 'mods': old}),
            INDEX4: dump({'format': 4, 'mods': [{k: v for k, v in m.items() if k != OLD} for m in mods]})}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--check', action='store_true', help='fail when a list is out of date')
    ap.add_argument('--part', nargs=2, metavar=('PART', 'FILE'),
                    help='print the file=, sha256= and size= lines of a download=manual part from its '
                         'downloaded FILE, and stop')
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
    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        return 1
    newer = [m['id'] for m in mods if not m[OLD]]
    if newer:
        print(f'only in index-4.json, as they need a game that reads it: {", ".join(newer)}')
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
