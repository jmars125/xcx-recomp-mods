"""What XCX Recomp has for mods, and since which release: tools/capabilities.json, this library's copy of xcx-recomp's list
(tools/data/mod-capabilities.json there). tools/mod_page.py and tools/build_index.py read it, so they need no network and give
the same lists each time.

    python tools/capabilities.py     # after a release of xcx-recomp, or a change of its list: update the copy, then write the lists

    python tools/capabilities.py --list FILE --release 1.2.3 [--release-list FILE]     # the same from files, without the network

"release" in the copy is the newest full release; a preview or a candidate is none. Each of "names" has:
  kind        capability (a mod.json's "requires"), feature ("features"), build ("build"), or install: a way to install an
              entry of index-4.json, as install-1
  since       the first full release that has it, null while none does. As the list of the newest release says it, not
              master's. The releases before the first one with such a list: master's, as far as that release
  deprecated  {"in", "gone", "use", "guide"}: the release it is deprecated in, the earliest one without it, what to use instead
              and a page on how. This and removed, the release that took it out, are as on master: they are decided later. "in" and
              "removed" are null while that is on master and in no full release: the name still works in the newest one
A mod that needs a name no full release has is held back (build_index.py, hold), until this copy says otherwise.
"""
import argparse
import http.client
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COPY = ROOT / 'tools' / 'capabilities.json'
INDEX4 = ROOT / 'index-4.json'
WRITTEN = COPY, ROOT / 'index.json', ROOT / 'index-3.json', INDEX4
REPO = 'jmars125/xcx-recomp'
LIST = 'tools/data/mod-capabilities.json'
KINDS = {'capability': 'the capability', 'feature': 'the feature', 'build': 'the build', 'install': 'the way to install'}
NAME = re.compile(r'[a-z][a-z0-9._-]{0,62}\Z')   # as the game takes them (mod_id_ok, runtime/mod_state.c)
RELEASE = re.compile(r'[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}\Z')


def number(release):
    return tuple(int(n) for n in release.split('.'))


def checked(data, where):
    """{(kind, name): entry} of the text of a list, or of the copy."""
    def wrong(why):
        raise ValueError(f'{where}: {why}')
    version = lambda v: isinstance(v, str) and RELEASE.match(v)
    try:
        data = json.loads(data)
    except ValueError as e:
        wrong(f'not JSON: {e}')
    if not isinstance(data, dict) or data.get('format') != 1 or not isinstance(data.get('names'), list):
        wrong('not a list of format 1')
    out = {}
    for e in data['names']:
        if not isinstance(e, dict) or not isinstance(e.get('kind'), str) or e['kind'] not in KINDS or not isinstance(e.get('name'), str) or not NAME.match(e['name']):
            wrong(f'no entry with a kind and a name: {str(e)[:80]}')
        key = e['kind'], e['name']
        if key in out:
            wrong(f'{KINDS[key[0]]} {key[1]} is there twice')
        if 'since' not in e or e['since'] is not None and not version(e['since']):
            wrong(f'{key[1]}: "since" is a release such as "1.2.3", or null')
        if 'removed' in e and e['removed'] is not None and not version(e['removed']):
            wrong(f'{key[1]}: "removed" is a release such as "1.2.3", or null')
        d = e.get('deprecated')
        if 'deprecated' in e and not (isinstance(d, dict) and 'in' in d and (d['in'] is None or version(d['in'])) and version(d.get('gone')) and isinstance(d.get('guide', ''), str) and
                                      isinstance(d.get('use', []), list) and all(isinstance(n, str) for n in d.get('use', []))):
            wrong(f'{key[1]}: "deprecated" needs "in", a release or null, and "gone", a release, and may have "use", a list of names, and "guide"')
        out[key] = e
    return out


class Known:
    """The names of a copy, against its release."""
    def __init__(self, text, where=COPY.name):
        self.names = checked(text, where)
        self.release = json.loads(text).get('release')
        if not isinstance(self.release, str) or not RELEASE.match(self.release):
            raise ValueError(f'{where}: "release" is the newest full release, such as "1.2.3"')

    def of(self, kind):
        return tuple(sorted(n for k, n in self.names if k == kind))

    def out(self, release):
        """Whether that release is out; None: not."""
        return release is not None and number(release) <= number(self.release)

    def released(self, kind, name):
        """Whether a full release has it, or had it: one that was removed stays listed for those who play an older one."""
        return self.out(self.since(kind, name))

    def since(self, kind, name):
        """The first full release that has it; None: none yet."""
        return self.names.get((kind, name), {}).get('since')

    def comes_with(self, kind, name):
        """Whether each release with that feature or build has a capability of the same name too, for a mod to ask for: a game can't tell
        from the lists that it lacks the feature. A capability that came later would only keep a mod waiting."""
        since = self.since('capability', name), self.since(kind, name)
        return ('capability', name) in self.names and (since[1] is None or since[0] is not None and number(since[0]) <= number(since[1]))

    def notice(self, kind, name):
        """(whether a new mod may still use it, what an author is told) of a name that goes or went; None for the others."""
        e = self.names.get((kind, name), {})
        d = e.get('deprecated', {})
        if not d and 'removed' not in e:
            return None
        what = f'{KINDS[kind]} {name} '
        gone = self.out(e.get('removed'))
        end = e['removed'] or 'a coming release' if 'removed' in e else d['gone'] + ' at the earliest'
        if gone:
            what += f'is gone since XCX Recomp {end}'
        elif d:
            what += f'is deprecated from {"XCX Recomp " + d["in"] if d["in"] else "a coming release"} on and stops working in {end}'
        else:
            what += f'stops working in {end}'
        if e.get('urgent'):
            what += f' ({e["urgent"]})'
        if d.get('use'):
            what += f'; use {", ".join(d["use"])} instead'
        if d.get('guide'):
            what += f' ({d["guide"]} in xcx-recomp)'
        # before that release is out, what replaces the name may be in none
        return not (gone or self.out(d.get('in'))), what


def load():
    try:
        return Known(COPY.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        sys.exit(f'tools/{COPY.name} can\'t be read: {e}\nTake it from main: git checkout origin/main -- tools/{COPY.name}')


def merged(master, release, at_release, was):
    """(text of the copy, warnings) from master's list, the newest full release, its own list (None: it has none yet), and the
    copy before."""
    names = checked(master, 'the list on master')
    warnings = []
    if at_release is not None:
        had = checked(at_release, f'the list of {release}')
        for key, e in had.items():
            if key not in names:
                raise ValueError(f'the list on master lacks {key[1]}, which {release} has: an entry stays for good, also once removed')
            if e['since'] is None or number(e['since']) > number(release):
                warnings.append(f'{key[1]} is in the list of {release} without that release or an earlier one as its "since": mods that need it keep waiting')
        for key, e in names.items():
            own = had.get(key, {})
            e['since'] = own.get('since')
            # a release fills these in on its own branch, and master gets them a little later
            if e.get('removed', '') is None and own.get('removed'):
                e['removed'] = own['removed']
            if e.get('deprecated', {}).get('in', '') is None and own.get('deprecated', {}).get('in'):
                e['deprecated']['in'] = own['deprecated']['in']
    lost = sorted(n for _, n in set(checked(was, COPY.name)) - set(names)) if was else ()
    if lost:
        raise ValueError(f'the list on master lacks {", ".join(lost)}, which the copy has: an entry stays for good, also once removed')
    rows = ',\n'.join(' ' + json.dumps(e, ensure_ascii=False) for e in names.values())   # a line for each: what a release changes is easy to read
    return f'{{"format": 1, "release": "{release}", "names": [\n{rows}\n]}}\n', warnings


def newest(releases):
    """The newest full release of GitHub's list of them. Not its "latest": that may be a patch of an older one."""
    full = [r['tag_name'][1:] for r in releases if not r['draft'] and not r['prerelease'] and re.fullmatch('v' + RELEASE.pattern, r['tag_name'])]
    if not full:
        raise ValueError('no full release found')
    return max(full, key=number)


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'mod-library'}), timeout=30) as r:
        return r.read().decode('utf-8')


def download():
    """(master's list, the newest full release, its list or None)."""
    at = lambda ref: fetch(f'https://raw.githubusercontent.com/{REPO}/{ref}/{LIST}')
    release = newest(json.loads(fetch(f'https://api.github.com/repos/{REPO}/releases?per_page=100')))
    try:
        own = at(f'v{release}')
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        own = None
    return at('master'), release, own


def ids(text):
    """({id listed}, {id that waits}) of an index-4.json."""
    data = json.loads(text)
    return tuple({m['id'] for m in data.get(k, [])} for k in ('mods', 'waiting'))


def main():
    ap = argparse.ArgumentParser(description='Updates tools/capabilities.json from xcx-recomp, then writes the lists.')
    ap.add_argument('--list', type=Path, metavar='FILE', help=f'master\'s {LIST}, instead of downloading it; with --release')
    ap.add_argument('--release', metavar='X.Y.Z', help='the newest full release')
    ap.add_argument('--release-list', type=Path, metavar='FILE', help='that release\'s own list; left out: it has none')
    args = ap.parse_args()
    if bool(args.list) != bool(args.release) or args.release_list and not args.list:
        ap.error('--list and --release go together, and --release-list with them')
    if args.release and not RELEASE.match(args.release):
        ap.error('--release is three numbers, such as 1.2.3')
    kept = {p: p.read_bytes() if p.is_file() else None for p in WRITTEN}
    try:
        was = (kept[COPY] or b'').decode('utf-8')
        before = ids((kept[INDEX4] or b'{}').decode('utf-8'))
        if was:
            checked(was, COPY.name)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        print(f'{COPY.name} or {INDEX4.name} is damaged, as after a conflict: {e}\nTake both from main (git checkout origin/main -- tools/{COPY.name} {INDEX4.name}) '
              'and run this again', file=sys.stderr)
        return 1
    try:
        if args.list:
            got = args.list.read_text(encoding='utf-8'), args.release, args.release_list and args.release_list.read_text(encoding='utf-8')
        else:
            got = download()
        text, warnings = merged(*got, was)
        new = text.encode('utf-8')
    except (OSError, ValueError, http.client.HTTPException, KeyError, TypeError, RecursionError) as e:
        print(f'nothing was changed: {e}{" at " + e.url if isinstance(e, urllib.error.HTTPError) else ""}' +
              ('' if args.list else f'\nThis reads github.com/{REPO} over the network'), file=sys.stderr)
        return 1
    for w in warnings:
        print(f'warning: {w}', file=sys.stderr)
    done, stuck = False, []
    try:
        COPY.write_bytes(new)
        # a process of its own: it reads the copy as it starts. --was: no mod that players can install may go
        done = not subprocess.run([sys.executable, str(ROOT / 'tools' / 'build_index.py'), '--was', str(INDEX4)]).returncode
    except OSError as e:
        print(e, file=sys.stderr)
    finally:   # also when it is stopped half way
        for p, data in kept.items() if not done else []:
            try:
                if data is None:
                    p.unlink(missing_ok=True)
                elif not p.is_file() or p.read_bytes() != data:
                    p.write_bytes(data)
            except OSError as e:
                stuck.append(p.name)
                print(e, file=sys.stderr)
    if stuck:
        print(f'the lists could not be written, and {", ".join(stuck)} could not be put back: take the four files from git', file=sys.stderr)
        return 1
    if not done:
        print('the lists could not be written, so nothing was changed', file=sys.stderr)
        return 1
    after = ids(INDEX4.read_text(encoding='utf-8'))
    print(f'the copy is {"as it was" if text == was else "updated"}; the newest full release is {got[1]}')
    shown = sorted(after[0] - before[0])
    if shown:
        print(f'players see from now on: {", ".join(shown)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
