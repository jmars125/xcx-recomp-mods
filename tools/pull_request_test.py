"""Tests for tools/pull_request.py, with repositories made for them: what the check of a pull request says, and how the lists get to
main with it.

    python tools/pull_request_test.py
"""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import build_index as b
import pull_request as pr

SHA = 'a' * 64
WORKFLOWS = b.ROOT / '.github/workflows'


def link(name='Example', version='1', owner='ann', sha=SHA):
    return (f'name={name}\nversion={version}\ndescription=One line.\nauthor=Someone\nhomepage=https://example.com/\n'
            f'url=https://example.com/{version}.zip\nsha256={sha}\nsize=10\n' + (f'owner={owner}\n' if owner else ''))


def lua(mid, version='1.0.0', owner='ann'):
    return {f'mods/{mid}/mod.ini': f'id={mid}\napi=1\nlanguage=lua55-basic-v1\nversion={version}\nname={mid}\n',
            f'mods/{mid}/main.lua': f'-- {version}\nreturn {{init = function() end, shutdown = function() end}}\n',
            f'mods/{mid}/info.ini': 'description=One line.\nauthor=Someone\nlicense=MIT\n' + (f'owner={owner}\n' if owner else '')}


class Repositories(unittest.TestCase):
    """A library and its clone here, with ways to make the commits of a pull request."""
    made = None
    START = {'README.md': 'x\n', 'index-4.json': '{"format": 4, "mods": []}', 'links/old.ini': link('Old'), 'links/free.ini': link('Free', owner=None), **lua('tool')}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)   # git leaves files read-only on Windows
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        env = {**{k: v for k, v in os.environ.items() if not k.startswith(('GIT_', 'GITHUB_'))}, 'GIT_CONFIG_GLOBAL': os.devnull,
               'GIT_CONFIG_NOSYSTEM': '1', **{f'GIT_{who}_{what}': 'x@example.com' for who in ('AUTHOR', 'COMMITTER') for what in ('NAME', 'EMAIL')}}
        patched = mock.patch.dict(os.environ, env, clear=True)
        patched.start()
        self.addCleanup(patched.stop)
        self.library, self.here = self.top / 'library.git', self.top / 'here'
        if not Repositories.made:   # once: a copy is faster
            for repo in (self.library, self.here):
                subprocess.run(['git', 'init', '-q', '-b', 'main', *(['--bare'] if repo == self.library else []), str(repo)], check=True)
            bare = self.commit(None, self.START)
            self.publish(pr.with_lists(self.here, bare, bare, self.checked(bare, bare), 'lists'))
            kept = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            unittest.addModuleCleanup(kept.cleanup)
            for repo in (self.library, self.here):
                shutil.copytree(repo, Path(kept.name) / repo.name)
            Repositories.made = Path(kept.name)
        else:
            for repo in (self.library, self.here):
                shutil.copytree(self.made / repo.name, repo)
        self.main = pr.git(self.library, 'rev-parse', 'main').decode().strip()

    def commit(self, parent, files, drop=(), modes=()):
        """A commit on parent with files changed, and those below drop gone. In one run of git, which is slow to start on Windows."""
        say = [b'commit refs/made', b'mark :1', b'committer x <x@example.com> 1000000000 +0000', b'data 1', b'x']
        say += [f'from {parent}'.encode()] if parent else []
        say += [f'D {path}'.encode() for path in drop]
        for path, data in files.items():
            data = data.encode('utf-8')
            say += [f'M {dict(modes).get(path, "100644")} inline {path}'.encode(), b'data %d' % len(data), data]
        start = [] if parent else [b'reset refs/made']
        return pr.git(self.here, 'fast-import', '--quiet', '--force', input=b'\n'.join([*start, *say, b'', b'get-mark :1', b''])).decode().strip()

    def checked(self, base, head, by='ann'):
        return pr.check(self.here, base, head, by)

    def publish(self, commit, ref='refs/heads/main', to=None):
        pr.git(self.here, 'push', '-q', '--force', str(to or self.library), f'{commit}:{ref}')

    def sent(self, files, by='ann', drop=(), **more):
        return self.checked(self.main, self.commit(self.main, files, drop, **more), by)


class Check(Repositories):
    def fine(self, r, ready=False):
        self.assertEqual((r.errors, r.decide, r.ready), ([], [], ready), r.said)

    def asks(self, r, *why):
        self.assertEqual((r.errors, len(r.decide)), ([], len(why)), (r.decide, r.said))
        for said, w in zip(r.decide, why):
            self.assertIn(w, said)

    def refuses(self, r, why):
        self.assertIn(why, '\n'.join([*r.errors, r.said]))
        self.assertTrue(r.errors)

    def test_a_mod_without_lists_passes(self):
        self.fine(self.sent({'links/new.ini': link('New')}))
        self.fine(self.sent(lua('new')))
        self.fine(self.sent({'links/old.ini': link('Old', '2')}, by='Ann'))   # names on GitHub have no case
        self.fine(self.sent({'links/new.ini': link('New', owner='bob,ann')}))

    def test_the_lists_of_a_pull_request_are_never_used(self):
        r = self.sent({'links/new.ini': link('New'), 'index.json': '{}', 'index-4.json': 'not json'})
        self.fine(r)
        self.assertEqual([m['id'] for m in json.loads(r.lists['index-4.json'])['mods']], ['free', 'new', 'old', 'tool'])
        full = pr.with_lists(self.here, self.main, self.commit(self.main, {'links/new.ini': link('New')}), r, 'x')
        self.fine(self.checked(self.main, full), ready=True)

    def test_lists_that_conflict(self):
        ours = self.commit(self.main, {'index.json': 'ours\n', 'links/new.ini': link('New')})
        self.fine(self.checked(self.commit(self.main, {'index.json': 'main\'s\n'}), ours))

    def test_a_conflict_in_a_mod(self):
        r = self.checked(self.commit(self.main, {'links/old.ini': link('Old', '2')}), self.commit(self.main, {'links/old.ini': link('Old', '3')}))
        self.refuses(r, 'links/old.ini. Merge main')

    def test_an_older_branch_is_checked_as_it_will_be_in_main(self):
        mine = self.commit(self.main, {'links/new.ini': link('New')})
        r = self.checked(self.commit(self.main, {'links/old.ini': link('Old', '2')}), mine, 'ann')
        self.fine(r)   # main's change of old is not the pull request's
        self.assertIn('2.zip', r.lists['index.json'].decode())

    def test_an_error_in_a_mod(self):
        self.refuses(self.sent({'links/new.ini': link('New') + 'what=1\n'}), "links/new.ini: new.ini: unknown or malformed line 'what=1'")

    def test_the_zip_of_a_listed_mod_is_compared_with_mains_list(self):
        mod = {'mods/mixed/mod.json': '{"id": "mixed", "version": "1.0.0"}', 'mods/mixed/info.ini':
               'description=One line.\nauthor=Someone\nlicense=MIT\nowner=ann\nhomepage=https://example.com/\n'
               f'url=https://example.com/a.zip\nsize=10\nsha256={SHA}\n'}
        listed = {'id': 'mixed', 'version': '1.0.0', 'zip': {'url': 'https://example.com/a.zip', 'sha256': SHA, 'size': 10}}
        self.main = self.commit(self.main, {**mod, 'index-4.json': json.dumps({'format': 4, 'mods': [listed]})})
        other = {'mods/mixed/info.ini': mod['mods/mixed/info.ini'].replace(SHA, 'b' * 64)}
        self.refuses(self.sent(other), 'the zip changed but the version didn')

    def test_a_new_mod_names_its_owner(self):
        self.refuses(self.sent({'links/new.ini': link('New', owner=None)}), 'new: a new mod needs a line owner=ann in its links/new.ini')
        self.refuses(self.sent(lua('new', owner=None)), 'in its mods/new/info.ini')
        self.asks(self.sent({'links/new.ini': link('New', owner='bob')}), 'new, sent by ann, and its owner= names bob')

    def test_a_change_by_somebody_else(self):
        self.asks(self.sent({'links/old.ini': link('Old', '2')}, by='eve'), 'old: changed by eve, and its owner is ann')
        # its own owner= counts for nothing
        self.asks(self.sent({'links/old.ini': link('Old', '2', owner='ann,eve')}, by='eve'), 'its owner is ann. It makes the owner ann or eve')
        self.fine(self.sent({'links/old.ini': link('Old', owner='bob')}), ready=True)   # the owner hands it on: nothing of it is in the lists
        r = self.sent({'links/old/cover.jpg': 'x'}, by='eve')   # a picture alone, and no good one
        self.assertIn('old: changed by eve', r.decide[0])
        self.asks(self.sent({}, by='eve', drop=['links/old.ini']), 'old: leaves the library without', 'its owner is ann')
        self.asks(self.sent({}, drop=['links/old.ini']), 'old: leaves the library without')
        self.asks(self.sent({'mods/tool/README.md': 'x\n'}, by='eve'), 'tool: changed by eve')
        self.asks(self.sent(lua('old'), by='eve', drop=['links/old.ini']), 'old: changed by eve')   # moved to mods/
        self.asks(self.sent({'links/free.ini': link('Free', '2', owner=None)}), 'free: main names no owner=')
        self.asks(self.sent({'links/old.ini': link('Old', '2')}, by=''), 'old: changed by')

    def test_withdrawals(self):
        record = 'name=Old\ndate=2000-12-31\nreason=author\n'
        gone = {'withdrawn/old.ini': record}
        self.fine(self.sent(gone, drop=['links/old.ini']))
        self.asks(self.sent(gone, by='eve', drop=['links/old.ini']), 'old: changed by eve')
        self.asks(self.sent({'withdrawn/old.ini': record + 'versions=0\n'}, by='eve'), 'old: changed by eve')   # the entry stays as it is
        self.asks(self.sent({'withdrawn/other.ini': record}), 'withdraws a mod that main doesn\'t list')
        self.main = self.commit(self.main, gone, drop=['links/old.ini'])
        self.asks(self.sent({'links/old.ini': link('Old', '2')}, drop=['withdrawn/old.ini']), 'undoes a withdrawal')

    def test_the_record_of_a_part(self):
        top = 'name=P\nversion=1\ndescription=One line.\nauthor=S\nhomepage=https://example.com/\nowner=ann\n'
        part = lambda p, c: f'part.{p}.name={p}\npart.{p}.url=https://example.com/{p}\npart.{p}.sha256={c * 64}\npart.{p}.size=1\n'
        self.main = self.commit(self.main, {'links/some.pack.ini': top + part('a', 'a') + part('b', 'b')})
        change = {'links/some.pack.ini': top + part('a', 'a'), 'withdrawn/some.pack.b.ini': 'name=b\ndate=2000-12-31\nreason=broken\npart=b\n'}
        self.fine(self.sent(change))
        self.asks(self.sent({'links/some.pack.ini': change['links/some.pack.ini']}), 'some.pack.b: leaves the library without')
        whole = 'name=P\ndate=2000-12-31\nreason=broken\n'
        self.asks(self.sent({'links/some.pack.ini': change['links/some.pack.ini'], 'withdrawn/some.pack.ini': whole + 'versions=0\n'}),
                  'some.pack.b: leaves the library without')   # a record of other versions is none for the part
        self.fine(self.sent({'withdrawn/some.pack.ini': whole}, drop=['links/some.pack.ini']))
        self.asks(self.sent({'links/some.pack.c.ini': link('C')}), 'begins with that of some.pack')
        self.asks(self.sent(change, by='eve'), 'some.pack: changed by eve')
        self.main = self.commit(self.main, {'withdrawn/some.pack.ini': whole}, drop=['links/some.pack.ini'])
        self.asks(self.sent({'links/some.pack.c.ini': link('C')}), 'begins with that of some.pack')
        self.fine(self.sent({'links/some.thing.ini': link('C')}))

    def test_the_check_itself(self):
        for path in ('tools/build_index.py', 'tools/json.py', '.github/workflows/pull-request.yml', '.gitattributes'):
            r = self.sent({path: 'raise SystemExit("run")\n', 'links/new.ini': link('New')})
            self.asks(r, f'this changes the check itself ({path})', 'the lists are not what main\'s tools make of it')   # and main's tools did the check
            self.assertNotIn('run', r.said)
            self.assertTrue(r.own_tools)
        r = self.sent({'README.md': 'y\n', 'main.lua': 'x\n'})
        self.asks(r, 'no mod\'s: README.md, main.lua')
        self.assertTrue(r.ready)

    def test_files_that_are_none(self):
        self.refuses(self.sent({'mods/tool/README.md': '/etc/passwd'}, modes={'mods/tool/README.md': '120000'}), 'is a link')
        for path in ('links/a:b.ini', 'links/a\\b.ini', 'mods/tool/con /x', 'links/a\n::error::x.ini'):
            with self.subTest(path), mock.patch.object(pr, 'git', side_effect=AssertionError('read')):
                files = {path: ('100644', '0' * 40)}
                with self.assertRaisesRegex(ValueError, 'not every system'):
                    pr.write_data(self.here, files, self.top)
        with self.assertRaisesRegex(ValueError, 'differ only in case'):
            pr.write_data(self.here, {p: ('100644', '0' * 40) for p in ('mods/a/README.md', 'mods/a/readme.md')}, self.top)

        with self.assertRaisesRegex(ValueError, 'is a link or a repository'):
            pr.write_data(self.here, {'mods/a': ('160000', '0' * 40)}, self.top)

    def test_a_list_that_is_a_link(self):
        full = {n: d.decode() for n, d in self.checked(self.main, self.main).lists.items()}
        self.refuses(self.sent(full, modes={'index-4.json': '120000'}), 'index-4.json: a link')

    def test_main_without_a_list_to_compare_with(self):
        for broken in ('{}', 'no json', '[]'):
            self.main = self.commit(self.main, {'index-4.json': broken})
            self.asks(self.sent({'links/new.ini': link('New')}), 'index-4.json of main can\'t be read')   # no error: that could not be repaired

    def test_a_file_that_can_not_be_written(self):
        with mock.patch.object(pr, 'write_data', side_effect=OSError('name too long')):
            self.refuses(self.sent({}), 'name too long')

    def test_paths_are_merged_as_they_are(self):
        """Not into a folder that git takes for the renamed one."""
        moved = {p.replace('tool/', 'new/'): d for p, d in lua('tool').items()}
        tree = pr.merged(self.here, self.commit(self.main, {'mods/tool/README.md': 'x\n'}), self.commit(self.main, moved, drop=['mods/tool']))
        self.assertIn('mods/tool/README.md', pr.files_of(self.here, tree))

    def test_bytes_are_kept(self):
        r = self.sent({'mods/tool/README.md': 'a\r\nb\n'})
        self.refuses(r, 'README.md has Windows line endings')

    def test_no_common_history(self):
        self.refuses(self.checked(self.main, self.commit(None, {'README.md': 'another\n'})), 'can\'t merge')


class Report(unittest.TestCase):
    def shown(self, role='NONE', hub=True, **what):
        r = pr.Result()
        for k, v in what.items():
            setattr(r, k, v)
        with tempfile.TemporaryDirectory() as tmp:
            files = {k: str(Path(tmp) / k) for k in ('GITHUB_OUTPUT', 'GITHUB_STEP_SUMMARY')} if hub else {}
            kept = {k: v for k, v in os.environ.items() if not k.startswith('GITHUB_')}
            out = io.StringIO()
            with mock.patch.dict(os.environ, {**kept, **files, **({'GITHUB_ACTIONS': 'true'} if hub else {})}, clear=True), contextlib.redirect_stdout(out):
                code = pr.report(r, role)
            return code, out.getvalue(), *(Path(f).read_text(encoding='utf-8') for f in files.values())

    def test_what_the_build_says_is_no_command(self):
        code, said, outputs, summary = self.shown(said='::set-output name=lists::ready\n# x', ready=False)
        first, *_, last = said.splitlines()[:4]
        self.assertRegex(first, r'::stop-commands::[0-9a-f]{32}\Z')
        self.assertEqual(last, f'::{first.split("::")[2]}::')
        self.assertEqual((code, outputs), (0, 'lists=missing\ndecide=false\n'))
        self.assertTrue(all(line.startswith('    ') for line in summary.splitlines()))   # code, not Markdown

    def test_what_a_person_decides(self):
        _, said, outputs, _ = self.shown(decide=['who\n100%'], ready=True)
        self.assertIn('::warning::for a maintainer to decide: who%0A100%25', said)
        self.assertEqual(outputs, 'lists=ready\ndecide=true\n')
        self.assertEqual(self.shown('COLLABORATOR', decide=['who'])[2], 'lists=missing\ndecide=false\n')
        self.assertEqual(self.shown('CONTRIBUTOR', decide=['who'])[2], 'lists=missing\ndecide=true\n')   # once had a commit here: no role
        self.assertEqual(self.shown(own_tools=True)[2], 'lists=missing\ndecide=false\n')
        self.assertEqual(self.shown('COLLABORATOR', own_tools=True)[2], 'lists=ready\ndecide=false\n')   # the job "tools" compares them
        self.assertNotIn('lists are in', self.shown(own_tools=True, ready=True)[1])

    def test_errors(self):
        self.assertEqual(self.shown(hub=False, errors=['no'])[:2], (1, 'error: no\n'))
        self.assertEqual(self.shown('OWNER', errors=['no'], own_tools=True, ready=True)[0], 1)


class Merging(Repositories):
    """From a pull request without lists to main, and back out: no main on the way may have lists that aren't its own."""
    def setUp(self):
        super().setUp()
        self.fork = self.top / 'fork.git'
        subprocess.run(['git', 'init', '-q', '--bare', str(self.fork)], check=True)

    def opened(self, number, head, edits=True, by='ann', role='NONE'):
        """GitHub's side of a new pull request."""
        self.publish(head, f'refs/heads/mod-{number}', self.fork)
        self.publish(head, f'refs/pull/{number}/head')
        return {'number': number, 'state': 'open', 'user': {'login': by}, 'author_association': role, 'maintainer_can_modify': edits,
                'base': {'ref': 'main', 'repo': {'clone_url': str(self.library)}},
                'head': {'sha': head, 'ref': f'mod-{number}', 'repo': {'clone_url': str(self.fork)}}}

    def add(self, pull, commit=None, **more):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return pr.add_lists(self.here, str(self.library), pull, commit or pull['head']['sha'], **more)

    def moved(self, pull):
        """The pull request as it is once its branch was pushed to."""
        head = pr.git(self.fork, 'rev-parse', pull['head']['ref']).decode().strip()
        self.publish(head, f'refs/pull/{pull["number"]}/head')
        return {**pull, 'head': {**pull['head'], 'sha': head}}

    def merge(self, made):
        """Merges as GitHub does it with the newest main in the branch; main has to have its own lists."""
        pr.git(self.here, 'merge-base', '--is-ancestor', self.main, made)
        tree = pr.git(self.here, 'rev-parse', made + '^{tree}').decode().strip()
        self.main = pr.git(self.here, 'commit-tree', tree, '-p', self.main, '-p', made, '-m', 'merge').decode().strip()
        self.publish(self.main)
        self.assertTrue(self.checked(self.main, self.main).ready)

    def test_two_open_pull_requests(self):
        one = self.opened(1, self.commit(self.main, {'links/old.ini': link('Old', '2'), **lua('yota')}))
        two = self.opened(2, self.commit(self.main, lua('zeta')))
        first, second = self.add(one, push=True)[0], self.add(two, push=True)[0]
        one, two = self.moved(one), self.moved(two)
        self.assertEqual((one['head']['sha'], two['head']['sha']), (first, second))
        self.merge(first)
        self.assertFalse(self.checked(self.main, second).ready)   # its lists are from before, and conflict
        self.merge(self.add(two, push=True)[0])
        ids = [m['id'] for m in json.loads(pr.content(self.here, pr.files_of(self.here, self.main), 'index-4.json'))['mods']]
        self.assertEqual(ids, ['free', 'old', 'tool', 'yota', 'zeta'])

    def test_a_fork_that_takes_no_push(self):
        pull = self.opened(3, self.commit(self.main, lua('zeta')), edits=False)
        before = pr.git(self.fork, 'for-each-ref')
        made, branch = self.add(pull, push=True)
        self.assertEqual((branch, pr.git(self.library, 'rev-parse', 'lists/3').decode().strip()), ('lists/3', made))
        self.assertEqual(pr.git(self.fork, 'for-each-ref'), before)
        other = self.opened(4, self.commit(self.main, lua('eta')))
        self.merge(self.add(other, push=True)[0])
        made, _ = self.add(pull, push=True)   # the branch from before is replaced
        self.merge(made)
        pr.git(self.here, 'merge-base', '--is-ancestor', pull['head']['sha'], self.main)   # so GitHub marks it as merged

    def test_where_the_lists_go(self):
        pull = self.opened(3, self.commit(self.main, lua('zeta')))
        self.assertEqual(self.add(pull)[1], None)
        self.assertEqual(self.add(pull, landing=True)[1], 'lists/3')
        self.assertEqual(self.add({**pull, 'head': {**pull['head'], 'repo': None}})[1], 'lists/3')   # the fork is gone
        here = {**pull, 'maintainer_can_modify': False, 'head': {**pull['head'], 'repo': pull['base']['repo']}}
        self.assertEqual(self.add(here)[1], None)   # a branch of the library: GitHub never says true for one

    def test_a_branch_that_moved_is_not_overwritten(self):
        pull = self.opened(3, self.commit(self.main, lua('zeta')))
        later = self.commit(pull['head']['sha'], {'mods/zeta/README.md': 'later\n'})
        self.publish(later, 'refs/heads/mod-3', self.fork)
        with self.assertRaisesRegex(ValueError, 'git push'):
            self.add(pull, push=True)
        self.assertEqual(pr.git(self.fork, 'rev-parse', 'mod-3').decode().strip(), later)

    def test_tools_that_are_not_mains(self):
        pull = self.opened(3, self.commit(self.main, lua('zeta')))
        (self.here / 'tools').mkdir()
        (self.here / 'tools/json.py').write_text('x')
        with self.assertRaisesRegex(ValueError, 'not those of main'):
            self.add(pull)
        (self.here / 'tools/json.py').unlink()
        self.publish(self.commit(self.main, {'tools/x.py': 'x\n'}))
        with self.assertRaisesRegex(ValueError, 'not those of main'):
            self.add(pull)

    def test_lists_that_are_in(self):
        pull = self.opened(5, self.commit(self.main, lua('zeta')))
        made, _ = self.add(pull, push=True)
        self.assertEqual(self.add(self.moved(pull), push=True), (made, None))
        self.assertEqual(len(pr.git(self.here, 'rev-list', '--parents', '-1', made).split()), 2)   # main was in it: no merge

    def test_nothing_is_pushed(self):
        head = self.commit(self.main, lua('zeta'))
        pull = self.opened(6, head)
        later = self.commit(head, {'mods/zeta/README.md': 'later\n'})
        for why, asked, more in (
                ('review that one', {**pull, 'head': {**pull['head'], 'sha': later}}, {'commit': head}),
                ('pushed to just now', {**pull, 'head': {**pull['head'], 'sha': later}}, {}),
                ('give all 40', pull, {'commit': head[:10]}),
                ('not an open', {**pull, 'state': 'closed'}, {}),
                ('not an open', {**pull, 'base': {**pull['base'], 'ref': 'other'}}, {}),
                ('decide the above', {**pull, 'user': {'login': 'eve'}}, {}),
                ('nothing was added', self.opened(7, self.commit(self.main, {'links/x.ini': 'name=X\n'})), {}),
                ('read it as code', self.opened(8, self.commit(self.main, {'tools/x.py': 'x\n'})), {'decided': True}),
                ('read it as code', self.opened(9, self.commit(self.main, {'.github/workflows/x.yml': 'x\n'}), edits=False), {'decided': True})):
            with self.subTest(why), self.assertRaisesRegex(ValueError, why):
                self.add(asked, push=True, **more)
        self.add(pull)   # without push
        self.assertEqual(pr.git(self.fork, 'rev-parse', 'mod-6').decode().strip(), head)
        self.assertTrue(self.add({**pull, 'user': {'login': 'eve'}}, decided=True)[0])
        self.assertTrue(self.add({**pull, 'user': {'login': 'eve'}, 'author_association': 'COLLABORATOR'})[0])


class Workflow(unittest.TestCase):
    def test_nothing_of_the_pull_request_is_run(self):
        trusted = [p for p in WORKFLOWS.glob('*.yml') if 'pull_request_target:' in p.read_text(encoding='utf-8')]
        self.assertEqual([p.name for p in trusted], ['pull-request.yml'])
        text = trusted[0].read_text(encoding='utf-8')
        self.assertEqual(text.count('uses: actions/checkout@'), 1)
        self.assertIn('          ref: main ', text)
        self.assertIn('persist-credentials: false', text)
        self.assertNotIn('secrets.', text)
        self.assertNotRegex(text, r':\s*write')
        for run in text.split('run: ')[1:]:   # what an expression gives would be part of the command
            self.assertNotIn('${{', run.split('\n        env:')[0].split('\n\n')[0])

    def test_a_name_from_an_expression_is_never_skipped(self):
        """GitHub shows the expression itself as the name of a job that is skipped, such as after an error in the one it needs."""
        text = (WORKFLOWS / 'pull-request.yml').read_text(encoding='utf-8')
        for job in text.split('\njobs:\n')[1].split('\n\n'):
            if '    name: ${{' in job:
                self.assertIn('    if: ${{ !cancelled() }}', job)
                break
        else:
            self.fail('no job is named by an expression')


if __name__ == '__main__':
    unittest.main()
