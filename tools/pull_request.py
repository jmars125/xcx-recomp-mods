"""Checks a pull request with this library's own tools, and adds the lists to it just before the merge.

    python tools/pull_request.py check BASE HEAD --by ACCOUNT --role ROLE   # .github/workflows/pull-request.yml
    python tools/pull_request.py lists NUMBER COMMIT                        # a maintainer: what --push would add, and where
    python tools/pull_request.py lists NUMBER COMMIT --push                 # adds it

An author sends a mod's own files and no list. Players download both from main, so both have to arrive in one merge: a list
built after it would leave an updated mod with the wrong SHA-256 until it is there. "lists" makes one commit with main, the pull request
and the lists of the two together. COMMIT is the one that was reviewed: if the author pushed another since, nothing is added.

The pull request is a stranger's, so its files are only data here. They are never checked out: git merges the commit with main among its
objects, mods/, links/ and withdrawn/ of the result are written to a temporary folder byte for byte, and the build_index.py
beside this file reads them there. Its tools/ and its workflows are not run, and not looked at, only reported.

"check" fails for a mod with an error. What needs a person, such as a change by somebody who isn't the mod's owner (owner= in
main's file, not in the pull request's), is a warning, since others may send fixes too. Whether the lists are in is no error either: the author
has no part in that. In GitHub's workflow both are outputs, "decide" and "lists".
"""
import argparse
import contextlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

import build_index as b
import mod_page as page

LIBRARY = 'jmars125/xcx-recomp-mods'
LISTS = ('index.json', 'index-3.json', 'index-4.json')
DATA = ('mods', 'links', 'withdrawn')
OWN = ('tools', '.github', '.gitattributes')   # what the check is made of: how it reads, and what git makes of a file
TRUSTED = ('OWNER', 'MEMBER', 'COLLABORATOR')  # GitHub's words for an account with a role here
UNSAFE = re.compile(r'[\x00-\x1f\\:*?"<>|]|[. ]\Z')   # in a part of a path: not a file, or another one, on Windows
COMMIT = re.compile(r'[0-9a-f]{40}\Z')


def clean(text):
    """A text of the pull request as a log may show it."""
    return page.CONTROL.sub('?', text)


def git(repo, *args, ok=(0,), **more):
    """What git prints. Nothing here makes it run a program the pull request names."""
    r = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, **more)
    if r.returncode not in ok:
        raise ValueError(f'git {args[0]}: ' + clean(r.stderr.decode('utf-8', 'replace').strip().replace('\n', ' ')))
    return r.stdout


def files_of(repo, tree):
    """{path: (mode, object)} of a commit or tree."""
    out = {}
    for line in git(repo, 'ls-tree', '-r', '-z', '--full-tree', tree).split(b'\0'):
        if line:
            about, _, path = line.partition(b'\t')
            mode, _, sha = about.decode().split(' ')
            out[path.decode('utf-8', 'surrogateescape')] = mode, sha
    return out


def merged(repo, base, head):
    """The tree of head merged into base. The lists may conflict: they are built anew. Raises ValueError for anything else."""
    # by path alone: git would else follow a folder it takes for renamed, and put a file where nobody did
    got = subprocess.run(['git', '-C', str(repo), '-c', 'merge.renames=false', '-c', 'merge.directoryRenames=false', 'merge-tree', '--write-tree', '-z', '--name-only', '--no-messages', base, head],
                         capture_output=True)
    if got.returncode not in (0, 1):
        raise ValueError('git can\'t merge this with main: ' + clean(got.stderr.decode('utf-8', 'replace').strip().replace('\n', ' ')))
    tree, *names = [n.decode('utf-8', 'surrogateescape') for n in got.stdout.split(b'\0') if n]
    bad = sorted(set(names) - set(LISTS))
    if bad:
        raise ValueError(f'this changes what main has changed since: {clean(", ".join(bad[:10]))}. Merge main into the branch and settle it there')
    return tree


def write_data(repo, files, folder):
    """Writes the entries among files below folder, as git stores them: that is what players download."""
    paths, seen = sorted(p for p in files if p.split('/')[0] in DATA), {}
    for p in paths:
        if files[p][0] not in ('100644', '100755'):
            raise ValueError(f'{clean(p)} is a link or a repository of its own, not a file')
        parts = p.split('/')
        if any(UNSAFE.search(n) for n in parts) or {'', '.', '..'} & set(parts) or page.CONTROL.search(p):
            raise ValueError(f'{clean(p)}: a name that not every system can hold')
        for i in range(1, len(parts) + 1):
            one = '/'.join(parts[:i])
            if seen.setdefault(one.lower(), one) != one:
                raise ValueError(f'{one} and {seen[one.lower()]} differ only in case: Windows keeps one of them')
    with tempfile.TemporaryFile() as wanted:   # not a pipe: git would stop reading it when its own is full
        wanted.write(''.join(files[p][1] + '\n' for p in paths).encode())
        wanted.seek(0)
        with subprocess.Popen(['git', '-C', str(repo), 'cat-file', '--batch'], stdin=wanted, stdout=subprocess.PIPE) as cat:
            for p in paths:
                size = int(cat.stdout.readline().split()[2])
                to = folder / p
                to.parent.mkdir(parents=True, exist_ok=True)
                to.write_bytes(cat.stdout.read(size))
                cat.stdout.read(1)


def content(repo, files, path):
    return git(repo, 'cat-file', 'blob', files[path][1]) if path in files else None


def owners(repo, files, mid):
    """The accounts that owner= of an entry names, in lower case; [] for none."""
    for path in (f'mods/{mid}/info.ini', f'links/{mid}.ini'):
        for line in (content(repo, files, path) or b'').decode('utf-8', 'replace').split('\n'):
            key, _, value = line.rstrip('\r').partition('=')
            if key == 'owner':
                return [o.lower() for o in value.split(',') if o]
    return []


def part_ids(repo, files, mid):
    """The ids that the parts of an entry of links/ install as."""
    text = (content(repo, files, f'links/{mid}.ini') or b'').decode('utf-8', 'replace')
    return {f'{mid}.{p}' for p in re.findall(r'^part\.([a-z][a-z0-9-]*)\.', text, re.M)}


def entries(files):
    """The ids in mods/ and links/."""
    out = set()
    for p in files:
        parts = p.split('/')
        if parts[0] == 'mods' and len(parts) > 2:
            out.add(parts[1])
        elif parts[0] == 'links' and len(parts) == 2 and p.endswith('.ini'):
            out.add(parts[1][:-len('.ini')])
    return out


def for_a_person(repo, old, new, changed, by):
    """(errors, what a person has to decide) about who changes what. old, new: files_of main, and of it with the pull request."""
    errors, decide = [], []
    own = [p for p in changed if p.split('/')[0] in OWN]
    if own:
        decide.append(f'this changes the check itself ({clean(", ".join(own[:10]))}{" and more" if len(own) > 10 else ""}): read it as code. '
                      'The mods were checked with main\'s tools')
    other = [p for p in changed if p.split('/')[0] not in (*OWN, *DATA) and p not in LISTS]
    if other:
        decide.append(f'this changes files that are no mod\'s: {clean(", ".join(other[:10]))}{" and more" if len(other) > 10 else ""}')
    had, has, touched = entries(old), entries(new), set()
    for p in changed:
        parts = p.split('/')
        if parts[0] in ('mods', 'links') and len(parts) > 1:
            touched.add(parts[1][:-len('.ini')] if parts[0] == 'links' and len(parts) == 2 and p.endswith('.ini') else parts[1])
        elif parts[0] == 'withdrawn':
            stem = parts[-1].removesuffix('.ini')
            about = {i for i in had if stem == i or stem.startswith(i + '.')}   # of a mod, or of a part
            touched |= about
            if p in old:
                decide.append(f'{clean(p)}: changes or undoes a withdrawal')
            elif not about:
                decide.append(f'{clean(p)}: withdraws a mod that main doesn\'t list')
    for mid in sorted(touched):
        name, known, named = clean(mid), owners(repo, old, mid), owners(repo, new, mid)
        before = ({mid} if mid in had else set()) | part_ids(repo, old, mid)
        for gone in sorted(before - ({mid} if mid in has else set()) - part_ids(repo, new, mid)):
            if f'withdrawn/{gone}.ini' not in new and (mid in has or f'withdrawn/{mid}.ini' not in new):   # anybody could list another mod by its id
                decide.append(f'{clean(gone)}: leaves the library without a record in withdrawn/')
        if mid in had and by.lower() not in known:
            decide.append((f'{name}: changed by {by}, and its owner is {" or ".join(known)}' if known else
                           f'{name}: main names no owner= for it, so nothing tells whether {by} may change it') +
                          (f'. It makes the owner {clean(" or ".join(named)) or "nobody"}' if mid in has and named != known else ''))
        if mid in had or mid not in has:
            continue
        for at in (i for i, c in enumerate(mid) if c == '.'):
            if mid[:at] in had or f'withdrawn/{mid[:at]}.ini' in old:   # a part of that may have had this id
                decide.append(f'{name}: new, and its id begins with that of {clean(mid[:at])}, whose parts install under such ids')
        if not named:
            errors.append(f'{name}: a new mod needs a line owner={by or "your GitHub account"} in its ' +
                          (f'mods/{name}/info.ini' if any(p.startswith(f'mods/{mid}/') for p in new) else f'links/{name}.ini') +
                          ': the GitHub accounts that may change or withdraw it')
        elif by.lower() not in named:
            decide.append(f'{name}: new, sent by {by}, and its owner= names {clean(" or ".join(named))}')
    return errors, decide


def readable(path):
    """Whether path is an index-4.json with its mods."""
    try:
        return isinstance(json.loads(path.read_bytes())['mods'], list)
    except (ValueError, KeyError, TypeError):
        return False


class Result:
    """Of check(). errors: for the author; said: what build_index.py printed; decide: for a person; ready: whether the lists are
    those of main with this merged, by main's tools; own_tools: whether it changes one of OWN; lists: {name: bytes} as they have to be,
    without errors."""
    def __init__(self):
        self.errors, self.said, self.decide, self.ready, self.lists, self.tree, self.own_tools = [], '', [], False, {}, None, False


def check(repo, base, head, by):
    """Checks head, a commit, as it will be in base."""
    out = Result()
    old = files_of(repo, base)
    try:
        out.tree = merged(repo, base, head)
        new = files_of(repo, out.tree)
        changed = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))
        out.own_tools = any(p.split('/')[0] in OWN for p in changed)
        bad = [n for n in LISTS if n in new and new[n][0] != '100644']
        if bad:
            raise ValueError(f'{", ".join(bad)}: a link, or a program. Leave the lists out')
        out.errors, out.decide = for_a_person(repo, old, new, changed, by)
        with tempfile.TemporaryDirectory() as tmp:
            root, was = Path(tmp) / 'library', Path(tmp) / 'was.json'
            root.mkdir()
            write_data(repo, new, root)
            was.write_bytes(content(repo, old, 'index-4.json') or b'')
            if not readable(was):   # build_index.py would compare with nothing, and say nothing
                out.decide.append('index-4.json of main can\'t be read, so this wasn\'t compared with what players have')
            ran = subprocess.run([sys.executable, str(Path(__file__).with_name('build_index.py')), '--root', str(root), '--was', str(was)],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1'})
            out.said = '\n'.join(clean(line) for line in ran.stdout.decode('utf-8', 'replace').splitlines())
            if ran.returncode:
                out.errors.insert(0, 'an entry has an error: see what build_index.py says')
            else:
                out.lists = {n: (root / n).read_bytes() for n in LISTS}
                out.ready = all(content(repo, new, n) == data for n, data in out.lists.items())
                if out.own_tools and not out.ready:
                    out.decide.append('the lists are not what main\'s tools make of it. That is right only if its own tools are to write others: compare them by hand')
    except (ValueError, OSError) as e:
        out.errors.append(clean(str(e)))
    return out


def report(r, role):
    """Prints a Result, in GitHub's workflow also as annotations, the summary of the run and the outputs. The exit code."""
    hub = 'GITHUB_ACTIONS' in os.environ
    ready = r.ready or r.own_tools and role in TRUSTED   # a stranger's change of the tools is no excuse for other lists
    told = 'this changes the tools, so the job "tools" compares the lists with its own' if r.own_tools else 'the lists are in' if r.ready else \
        'a maintainer adds the lists just before the merge: there is nothing for the author to do'
    if r.said:
        word = secrets.token_hex(16)   # a name in the pull request can't be a command to GitHub in between
        print(*([f'::stop-commands::{word}'] if hub else []), r.said, *([f'::{word}::'] if hub else []), sep='\n')
    say = lambda kind, t: print(f'::{kind}::' + t.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A') if hub else f'{kind}: {t}')
    for e in r.errors:
        say('error', e)
    for d in r.decide:
        say('warning', f'for a maintainer to decide: {d}')
    if not r.errors:
        print(f'no errors; {told}')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        lines = [*(f'error: {e}' for e in r.errors), *(f'for a maintainer to decide: {d}' for d in r.decide), *([] if r.errors else [f'no errors; {told}']),
                 '', *r.said.splitlines()]
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
            f.write('\n'.join('    ' + line for line in lines)[:60000] + '\n')   # as code: nothing in it is a link or a picture
    if os.environ.get('GITHUB_OUTPUT'):
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as f:
            f.write(f'lists={"ready" if ready else "missing"}\n'
                    f'decide={"true" if r.decide and role not in TRUSTED else "false"}\n')
    return 1 if r.errors else 0


def with_lists(repo, main, head, r, title):
    """The commit of main, head and the lists; None when head has all of it already."""
    newest = subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', main, head]).returncode == 0
    if newest and r.ready:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, 'GIT_INDEX_FILE': str(Path(tmp) / 'index')}   # no checkout and no other index is touched
        git(repo, 'read-tree', r.tree, env=env)
        for name, data in r.lists.items():
            sha = git(repo, 'hash-object', '-w', '--stdin', input=data).decode().strip()
            git(repo, 'update-index', '--add', '--replace', '--cacheinfo', f'100644,{sha},{name}', env=env)
        tree = git(repo, 'write-tree', env=env).decode().strip()
    return git(repo, 'commit-tree', tree, '-p', head, *([] if newest else ['-p', main]), '-m', title).decode().strip()


def fetch(repo, url, ref):
    git(repo, 'fetch', '--quiet', '--no-tags', '--no-recurse-submodules', url, ref)
    return git(repo, 'rev-parse', 'FETCH_HEAD').decode().strip()


def add_lists(repo, url, pull, commit, push=False, decided=False, landing=False):
    """Adds the lists to a pull request, GitHub's record of which is pull. Gives (the commit to merge, the branch of the library it is
    on, None for the pull request's own). url: the library's."""
    number, head = pull['number'], pull['head']['sha']
    if pull['state'] != 'open' or pull['base']['ref'] != 'main':
        raise ValueError(f'#{number} is not an open pull request for main')
    if not COMMIT.match(commit) or commit != head:
        raise ValueError(f'#{number} is at {head}, not at {commit}: review that one, and give all 40 digits')
    main = fetch(repo, url, 'refs/heads/main')
    if fetch(repo, url, f'refs/pull/{number}/head') != head:
        raise ValueError(f'#{number} was pushed to just now: review it again')
    if git(repo, 'diff', '--name-only', main, '--', 'tools') or git(repo, 'ls-files', '--others', '--exclude-standard', '--', 'tools'):
        raise ValueError('the tools here are not those of main: run this in a checkout of main')
    by, role = (pull['user'] or {}).get('login', ''), pull['author_association']
    r = check(repo, main, head, by)
    if report(r, role):
        raise ValueError('nothing was added')
    if r.own_tools:
        raise ValueError('this changes tools/, .github/ or .gitattributes, so nothing is added: read it as code first. Its author merges main into it, runs its own build_index.py and '
                         'commits the lists')   # on a branch of the library, a workflow of it would run before the merge
    if r.decide and role not in TRUSTED and not decided:
        raise ValueError('nothing was added: decide the above first, then say --decided')
    made = with_lists(repo, main, head, r, f'Merge main and add the lists for #{number}')
    if not made:
        print(f'#{number} has main and the lists already')
        return head, None
    fork = pull['head']['repo']
    theirs = fork and (pull['maintainer_can_modify'] or fork['clone_url'] == pull['base']['repo']['clone_url']) and not landing
    where = (fork['clone_url'], pull['head']['ref']) if theirs else (url, f'lists/{number}')
    print(f"{f'pushing {made}' if push else '--push would push the lists'} to {where[1]} of {where[0]}")
    if push:   # the branch for it is ours alone: one from before, without the newest main, is replaced
        git(repo, 'push', '--quiet', where[0], f'{"" if theirs else "+"}{made}:refs/heads/{where[1]}')
    return made, None if theirs else where[1]


def next_steps(number, made, branch):
    """What the maintainer does once the lists are pushed."""
    if branch:
        print(f'''The fork takes no push from here, so the lists are on a branch of the library. Open a pull request of it, unless it is open already:
    gh pr create -R {LIBRARY} --base main --head {branch} --title "Merge #{number} with the lists" --body "For #{number}."
Merging that marks #{number} as merged too, since it has its commits. When its checks have passed:
    gh pr merge {branch} -R {LIBRARY} --merge --delete-branch --match-head-commit {made}''')
    else:
        print(f'''When the checks have passed:
    gh pr merge {number} -R {LIBRARY} --merge --match-head-commit {made}''')
    print('If main gets another merge before that, run this again' + ('.' if branch else ' with that commit.'))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest='what', required=True)
    c = sub.add_parser('check', help='check a pull request\'s commit as it will be in main')
    c.add_argument('base')
    c.add_argument('head')
    c.add_argument('--by', default='', help='the GitHub account that opened it')
    c.add_argument('--role', default='NONE', help='GitHub\'s author_association of that account')
    p = sub.add_parser('lists', help='add the lists to a reviewed pull request, just before its merge')
    p.add_argument('number', type=int)
    p.add_argument('commit', help='the commit that was reviewed')
    p.add_argument('--push', action='store_true', help='push it, instead of only saying what would be')
    p.add_argument('--decided', action='store_true', help='a person has decided what the check asks')
    p.add_argument('--landing', action='store_true', help='use a branch of the library, for a fork that refuses the push')
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError):
            stream.reconfigure(encoding='utf-8', errors='replace')
    try:
        if args.what == 'check':
            return report(check(b.ROOT, args.base, args.head, args.by), args.role)
        got = subprocess.run(['gh', 'api', f'repos/{LIBRARY}/pulls/{args.number}'], capture_output=True)
        if got.returncode:
            raise ValueError('gh: ' + clean(got.stderr.decode('utf-8', 'replace').strip()))
        made, branch = add_lists(b.ROOT, f'https://github.com/{LIBRARY}.git', json.loads(got.stdout), args.commit, args.push, args.decided, args.landing)
        if args.push:
            next_steps(args.number, made, branch)
        return 0
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
