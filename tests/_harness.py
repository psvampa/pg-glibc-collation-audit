"""Shared setup for the test suite: import paths, the glibc clone, subprocesses.

It exists so that a test that needs the real
glibc clone SKIPS with a reason instead of failing, and so that running the
suite never writes into the shared /tmp output directory the scripts default to.
"""
import atexit
import collections
import contextlib
import functools
import glob
import gzip
import io
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unicodedata
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TESTS_DIR)
SCRIPTS_DIR = os.path.join(REPO_ROOT, 'scripts')
GLIBC_CLONE = os.path.join(SCRIPTS_DIR, 'glibc')

# Where audit.sh and every step write when PG_GLIBC_AUDIT_OUT is unset.
# audit.sh and glibc_locale_data.OUT_DIR each spell it; test_parallel_runner ties every one of them to this name, because
# run_parallel watches this folder and a guard watching a folder nothing
# writes to any more would pass for ever.
DEFAULT_OUT_DIR = '/tmp/pg-glibc-collation-audit'

# Every folder a test makes, and every TMPDIR a subprocess sees, is under one
# folder whose path is the same length on every machine: a link
# /tmp/pgcons<8 characters> to a folder of the process's own TMPDIR. audit.sh
# breaks a `!!` block at 78 columns, and a path inside one (a machine's file,
# the output folder) broke its lines at another place under a TMPDIR of
# another length, so its expected console (console_held) could not be the
# same on the Mac, on GitHub and in a scratch copy. The link has no hyphen,
# where a line may break, and the files stay in the caller's TMPDIR.
_TMP_REAL = tempfile.mkdtemp(prefix='pg-glibc-tmp-')
SUITE_TMP = None
for _ in range(100):
    _name = '/tmp/pgcons' + ''.join(random.choices(
        'abcdefghijklmnopqrstuvwxyz0123456789', k=8))
    try:
        os.symlink(_TMP_REAL, _name)
    except FileExistsError:
        continue
    SUITE_TMP = _name
    break
if SUITE_TMP is None:
    raise RuntimeError('no free /tmp/pgcons link name')
atexit.register(shutil.rmtree, _TMP_REAL, True)
atexit.register(lambda: os.path.islink(SUITE_TMP) and os.unlink(SUITE_TMP))
tempfile.tempdir = SUITE_TMP
os.environ['TMPDIR'] = SUITE_TMP

# The name of each folder this process makes with mkdtemp, whose random
# part (its last eight characters) bare numbers in what a run prints.
_MADE = set()
_mkdtemp = tempfile.mkdtemp


def _mkdtemp_kept(*args, **kwargs):
    d = _mkdtemp(*args, **kwargs)
    _MADE.add(os.path.basename(d))
    return d


tempfile.mkdtemp = _mkdtemp_kept

# Every process that imports this module sends the steps' output to a folder
# of its own, before any script module is imported (glibc_locale_data reads
# the variable at import), and whatever the caller had set, since a value
# inherited from the shell can be a real audit's folder too. A test that
# passes out_dir= still gets the folder it names; one that forgets, or that
# launches a step through a helper of its own, lands here. In the default
# folder it would overwrite the step 2 list that a real audit.sh running at
# the same time writes for its user (backlog 13.37).
SUITE_OUT_DIR = tempfile.mkdtemp(prefix='pg-glibc-audit-suite-')
os.environ['PG_GLIBC_AUDIT_OUT'] = SUITE_OUT_DIR
atexit.register(shutil.rmtree, SUITE_OUT_DIR, True)
# The same for scripts/build_sources.py's cache: a test that forgets cache=
# keeps its builds in the suite's folder, not in scripts/build-sources-cache.
os.environ['PG_GLIBC_BUILD_SOURCES_CACHE'] = os.path.join(SUITE_OUT_DIR,
                                                          'build-sources')
# And its mirror: a test that forgets mirror= reads a folder that is not
# there and is refused, instead of reaching the network or a mirror named in
# the shell.
os.environ['PG_GLIBC_BUILD_MIRROR'] = 'file://' + os.path.join(SUITE_OUT_DIR,
                                                               'no-mirror/')

# The scripts import each other as top-level modules (`import glibc_locale_data
# as g`), so they are only importable with scripts/ on the path.
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

# The three tags the published results are stated against.
OLD, MID, NEW = 'glibc-2.28', 'glibc-2.34', 'glibc-2.39'

# The pair below the OLD version floor. Not audited and not published as a
# result -- it is the pair that demonstrates what the pre-2.24 failure looked
# like, and test_known_answers asserts numbers from it. Those numbers need the
# same pinning as any other: the last figure published for this pair went
# stale without anyone noticing, which is exactly what a test is for.
FLOOR_OLD, FLOOR_NEW = 'glibc-2.12', 'glibc-2.17'

# The commit each of those tags MUST resolve to.
#
# A git tag is a mutable pointer, and this audit reads a third-party mirror
# (github.com/bminor/glibc). Without this, the known-answer tests assert numbers
# derived from "whatever glibc-2.39 points at today" -- and if that ever moved,
# they would fail with "the count is 51, expected 53", which reads exactly like
# a regression in our own code. Pinning turns an ambiguous failure into a
# precise one: the tag moved, or the mirror is not serving what it used to.
#
# Verified against the signed release tags. To re-derive:
#     git -C scripts/glibc rev-parse glibc-2.39^{commit}
EXPECTED_SHA = {
    'glibc-2.28': '3c03baca37fdcb52c3881e653ca392bba7a99c2b',
    'glibc-2.34': 'ae37d06c7d127817ba43850f0f898b793d42aea7',
    'glibc-2.39': 'ef321e23c20eebc6d6fb4044425c00e6df27b05f',
    'glibc-2.12': 'e28c88707ef0529593fccedf1a94c3fce3df0ef3',
    'glibc-2.17': 'c758a6861537815c759cba2018a3b1abb1943842',
}


@functools.lru_cache(maxsize=None)
def have_clone():
    """Is there a usable glibc clone to run the git-backed layers against?

    Asked of git, not of the filesystem: glibc_locale_data.compared_sides
    clones with
    --no-checkout, so localedata/locales never appears on disk.

    Asked once per process. Every decorated class of a module asks when the
    module is imported, and run_parallel imports each module once per class,
    so unremembered the answer cost thousands of git calls a run. A process
    imports its test modules before its tests run, so a test that changes
    the clone (one fetches tags into it) cannot change an answer a decorator
    was given. One test imports them while it runs:
    test_parallel_runner's test_it_counts_what_unittest_discover_counts,
    which reads only how many tests each module holds, and a skip does not
    change that. A test that needs the clone to look absent replaces this
    function, which the decorators below look up each time they run
    (test_published_claims, tests_without_a_clone).
    """
    if not os.path.isdir(GLIBC_CLONE):
        return False
    import glibc_locale_data as g
    return g._is_glibc_clone(GLIBC_CLONE)


@functools.lru_cache(maxsize=None)
def has_tags(*tags):
    """Are these tags present locally? A shallow or fresh clone may lack them.

    Asked once per process for each list of tags, in the order given, as
    have_clone is."""
    for tag in tags:
        p = subprocess.run(['git', 'rev-parse', '--verify', '--quiet',
                            f'{tag}^{{commit}}'],
                           cwd=GLIBC_CLONE, capture_output=True)
        if p.returncode != 0:
            return False
    return True


_SKIP_NO_CLONE = (
    "no glibc clone at scripts/glibc -- run ./audit.sh "
    "glibc-2.28 glibc-2.34 first. The pure-function layer still runs.")
_SKIP_NO_TAGS = (
    f"the glibc clone is missing one of {OLD}, {MID}, {NEW}; "
    f"run `git -C scripts/glibc fetch --tags`.")
_SKIP_NO_FLOOR_TAGS = (
    f"the glibc clone is missing {FLOOR_OLD} or {FLOOR_NEW}; "
    f"run `git -C scripts/glibc fetch --tags`.")



def fill_reader_cache(parts=None):
    """Compute, with every processor, the localedef runs most of the suite
    asks scripts/reader_cache.py for: every locale of the five tags, and of
    MID read as RHEL 9 reads it (codepoint_collation is a keyword there),
    and what step 2 asks over the three fixture builds of
    tests/build_sources/.
    Most trees the tests build are one of these with a file or two changed,
    so after this they find nearly every run kept. Without it, the classes
    that run at once each computed nearly the same tree on their own, one
    processor each: on GitHub's four processors that took a class past its
    600 s limit and the job past 20 minutes (backlog 15.2, measured
    2026-10-14). Changes no answer: a kept run is the run.

    The parts (FILL_PARTS) run at once on the processors reader_cache gives
    its own runs (rc._jobs: PG_GLIBC_READER_JOBS, or one per processor),
    in fill_plan's order, each after the parts it waits for. A tag whose
    tree is kept is not read again, and step 2 is not run again while its
    record holds (fill_record_holds). `parts` limits the fill to those
    parts, for the tests of the fill.

    tests/run_parallel.py calls this before the classes start. Without a
    usable clone it does nothing; the tests that need one skip."""
    if not have_clone():
        return
    import reader_cache as rc
    step2_done = not has_tags(OLD, MID, NEW) or fill_record_holds()
    todo = [(p, j) for p, j in fill_plan(rc._jobs())
            if (parts is None or p in parts) and not (
                step2_done if _is_step2(p) else _tag_part_done(p))]
    if todo:
        _fill_parts(todo, rc._jobs())


# The parts of the fill: a tag's tree read for a build (the tag's own, or
# with what a RHEL major adds), or step 2 over one pair of FIXTURES; and the
# parts each waits for.
#  - The five tags, each for its own build.
#  - MID as RHEL 9 reads it (codepoint_collation is a keyword there): the
#    machine files the wrapper tests make from MID's files with an el9
#    build, which step 2 reads as that build (WrapperMachinesReadTheirOwnFiles,
#    NodeFileCharmaps).
#  - Step 2 over the three fixture builds, el8 -> el9 -> el10, as
#    test_build_sources.AStepReadsTheFixtureBuilds runs it, by that class's
#    own code. None of their trees is one of the tags above, and on GitHub
#    each class gets one processor: with nothing kept the class ran past
#    the 600 s limit there (main after #145, 2026-11-04).
# A locale's run file in the reader's cache keeps up to 32 candidates and
# is read, added to and written back by the part that computes it
# (reader_cache.tree_runs, under a lock per tree only), so two parts that
# write other trees into one build directory at once can leave one's
# candidates out: a later tree that would have found one computes it again.
# Only time is at stake, never an answer. So the parts that may run at once
# write other directories, or one same tree, and every wait below is
# between two parts that write other trees into one directory:
# test_build_sources.TheFillRecordsEveryTreeStep2Asks derives the
# directories from reader_cache.build_id and the record, and fails on
# either.
FILL_PARTS = {
    '2.12': ((FLOOR_OLD, None), ()),
    '2.17': ((FLOOR_NEW, None), ('2.12',)),
    '2.28': ((OLD, None), ()),
    '2.34': ((MID, None), ('2.28',)),
    'el9': ((MID, '.el9'), ()),
    '2.39': ((NEW, None), ()),
    's1': (0, ('2.28', '2.34', 'el9')),
    's2': (1, ('2.39', 'el9')),
}


def _is_step2(part):
    return isinstance(FILL_PARTS[part][0], int)


def fill_plan(n):
    """[(part, processors)] for n processors, in the order the fill starts
    them, two at a time above four processors: the order measured fastest
    in step 13.6, against one part after another, with the cache empty and
    with it full. Every part of FILL_PARTS once, each given 1 to n
    processors."""
    if n <= 4:
        plan = [('2.28', n), ('2.34', n), ('el9', n), ('2.39', n - 1),
                ('s1', 1), ('2.12', 1), ('s2', 1), ('2.17', n - 1)]
    else:
        h = n // 2
        plan = [('2.28', h), ('el9', n - h), ('2.34', h), ('2.39', n - h),
                ('s1', h), ('s2', n - h), ('2.12', h), ('2.17', h)]
    return [(p, max(1, min(n, j))) for p, j in plan]


def _tag_part(part):
    """(tag, Build) of a tag part."""
    import glibc_tree
    tag, rhel = FILL_PARTS[part][0]
    return tag, glibc_tree.build_at(GLIBC_CLONE, tag, rhel)


def kept_tree(ids, build, cache_dir=None):
    """Is an answer kept for the tree whose files have these git blob ids
    ({name: id}), read for `build`? Asked without reading a file, from a
    `git ls-tree` alone: fill_reader_cache skips a tree that has one. Says
    only that the entry exists, where reader_cache.tree_runs writes it:
    tree_runs still refuses one it cannot read, and computes it again."""
    import hashlib
    import reader_cache as rc
    root = cache_dir if cache_dir is not None else os.environ.get(
        'PG_GLIBC_READER_CACHE') or rc.DEFAULT_DIR
    tree = hashlib.sha1(repr(sorted(ids.items())).encode('utf-8')).hexdigest()
    return os.path.isfile(os.path.join(root, rc.VERSION, rc.build_id(build),
                                       'tree-%s.json' % tree))


def _tag_part_done(part):
    """No such tag in the clone, or its tree is kept for the part's build:
    from the listing alone, so a full cache costs a git ls-tree per tree and
    no file read (0.75 s where reading them took 2.4 s)."""
    import glibc_locale_data as g
    if not has_tags(FILL_PARTS[part][0][0]):
        return True
    tag, build = _tag_part(part)
    paths, ids = g.list_tree_ids(GLIBC_CLONE, tag, [])
    return kept_tree({os.path.basename(p).encode(
        'utf-8', 'surrogateescape'): ids[p] for p in paths}, build)


def fill_tag_part(part):
    """Every locale of a tag part's tree, read for its build: what the fill
    runs in a process of its own (FILL_TASK)."""
    import glibc_tree
    tag, build = _tag_part(part)
    glibc_tree.Tree.at_tag(GLIBC_CLONE, tag, build)


FILL_TASK = 'import _harness; _harness.fill_tag_part(%r)'


def run_parts(todo, waits, n, start):
    """Run start(part, jobs) for each (part, jobs) of `todo`, in order, each
    in a thread of its own, a part once every part it waits for has ended
    (a part not in `todo` is done already), and never more than n jobs at
    once. Returns the most jobs that were in use at once.

    A part that raises stops further starts; the parts already running are
    waited for, then RuntimeError names each failed part. Parts that can no
    longer start (they wait for each other, or for more than n) raise too,
    instead of waiting for ever."""
    import threading
    left = list(todo)
    names = {p for p, _ in todo}
    cv = threading.Condition()
    st = {'free': n, 'ended': set(), 'failed': [], 'most': 0}

    def run(part, jobs):
        why = None
        try:
            start(part, jobs)
        except BaseException as exc:  # noqa: B902 -- named below
            why = '%s (%s: %s)' % (part, type(exc).__name__, exc)
        with cv:
            st['free'] += jobs
            st['ended'].add(part)
            if why:
                st['failed'].append(why)
            cv.notify_all()

    threads = []
    try:
        with cv:
            while left and not st['failed']:
                for i, (part, jobs) in enumerate(left):
                    if jobs <= st['free'] and all(
                            w in st['ended'] or w not in names
                            for w in waits.get(part, ())):
                        st['free'] -= jobs
                        st['most'] = max(st['most'], n - st['free'])
                        th = threading.Thread(target=run, args=(part, jobs),
                                              name='fill ' + part)
                        th.start()
                        threads.append(th)
                        del left[i]
                        break
                else:
                    if st['free'] == n:
                        st['failed'].append('%s cannot start' % ', '.join(
                            p for p, _ in left))
                        break
                    cv.wait()
    finally:
        for th in threads:
            th.join()
    if st['failed']:
        raise RuntimeError('a part of the fill failed: '
                           + '; '.join(st['failed']))
    return st['most']


def _fill_parts(todo, n):
    """The parts of `todo` on run_parts: a tag in a process of its own
    (FILL_TASK), in this process's group so that the runner's cut ends it;
    a pair of step 2 by _step2_pair. Then the record, when step 2 ran."""
    spied = {}

    def start(part, jobs):
        if _is_step2(part):
            spied[part] = _step2_pair(FILL_PARTS[part][0], jobs)
        else:
            subprocess.run([sys.executable, '-c', FILL_TASK % part],
                           cwd=TESTS_DIR, check=True, env=dict(
                               os.environ, PG_GLIBC_READER_JOBS=str(jobs)))
    run_parts(todo, {p: w for p, (_, w) in FILL_PARTS.items()}, n, start)
    if spied:
        write_fill_record(spied)


def _step2_pair(i, jobs):
    """What the spy saw of step 2 over FIXTURES[i] -> FIXTURES[i + 1], run by
    test_build_sources.AStepReadsTheFixtureBuilds' own code in a class of
    its own (its own repository, builds and output folder), its process
    started on STEP2_SPY with `jobs` processors."""
    import json
    import test_build_sources as tb
    base = tb.AStepReadsTheFixtureBuilds

    def command(self, script, old, new):
        return [sys.executable, '-c', STEP2_SPY, SCRIPTS_DIR,
                os.path.realpath(REPO_ROOT), self.spy, script] + \
            base.step2_command(self, script, old, new)[2:]

    def environ(self, env):
        return dict(base.step2_environ(self, env),
                    PG_GLIBC_READER_JOBS=str(jobs))
    cls = type('FillPair%d' % i, (base,), {'step2_command': command,
                                           'step2_environ': environ})
    cls.setUpClass()
    try:
        cls.spy = os.path.join(cls.tmp, 'spy.json')
        (old, _), (new, _) = tb.FIXTURES[i], tb.FIXTURES[i + 1]
        cls('test_rhel8_to_rhel9').step2(old, new)
        with open(cls.spy, encoding='utf-8') as fh:
            return json.load(fh)
    finally:
        cls.tearDownClass()


# The record of what step 2 over the fixture builds asked the reader, kept
# beside the reader's answers. With it, a fill whose every asked tree is
# kept, and whose inputs are what they were when the record was made, skips
# step 2: only the time of asking again is saved, never an answer. The
# inputs are not a list: they are the repository's modules that the fill
# and the step 2 processes imported, their bytes, the whole of
# tests/build_sources/ and the commits of the three tags.
FILL_RECORD = 'fill-fixture-step2.json'

# Runs step 2 as the class runs it, with reader_cache.tree_runs spied: every
# tree asked (names and blob ids, the build's fields) and every module of the
# repository the process imported are written to `record` at exit.
STEP2_SPY = r"""
import atexit, json, os, runpy, sys
scripts, root, record, script = sys.argv[1:5]
sys.argv = [script] + sys.argv[5:]
sys.path.insert(0, scripts)
import reader_cache as rc
real, asked = rc.tree_runs, []
def lst(x):
    return [lst(v) for v in x] if isinstance(x, (list, tuple)) else (
        x.decode('latin-1') if isinstance(x, bytes) else x)
def spy(files, build, cache_dir=None):
    asked.append(None if cache_dir is not None else [
        sorted([k.decode('latin-1'), rc.blob_id(v)] for k, v in files.items()),
        [bool(build.pre236), bool(build.signed_char),
         lst(sorted(build.locfile_kw.items())),
         lst(sorted(build.charmap_kw.items()))], rc.build_id(build)])
    return real(files, build, cache_dir)
rc.tree_runs = spy
def dump():
    mods = sorted({os.path.realpath(m.__file__) for m in list(sys.modules.values())
                   if getattr(m, '__file__', None)} | {os.path.realpath(script)})
    with open(record, 'w') as fh:
        json.dump({'asked': asked, 'modules': [m for m in mods
                   if m.startswith(root + os.sep)]}, fh)
atexit.register(dump)
runpy.run_path(script, run_name='__main__')
"""


def _fill_build(fields):
    """A stand-in with the four fields reader_cache.build_id reads, from the
    record's JSON: bytes back from latin-1, lists back to tuples."""
    import types

    def kw(items):
        return {k.encode('latin-1'): tuple(v) for k, v in items}
    pre236, signed, lk, ck = fields
    return types.SimpleNamespace(pre236=pre236, signed_char=signed,
                                 locfile_kw=kw(lk), charmap_kw=kw(ck))


def _fill_inputs(modules):
    """{what: sha1} of every input the record holds the fill to."""
    import hashlib

    def sha(path):
        with open(path, 'rb') as fh:
            return hashlib.sha1(fh.read()).hexdigest()
    real = os.path.realpath(REPO_ROOT)
    out = {os.path.relpath(m, real): sha(m) for m in sorted(modules)}
    h = hashlib.sha1()
    top = os.path.join(TESTS_DIR, 'build_sources')
    for d, dirs, files in sorted(os.walk(top)):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(d, f)
            h.update(os.path.relpath(p, top).encode('utf-8', 'surrogateescape')
                     + b'\0' + sha(p).encode('ascii') + b'\0')
    out['tests/build_sources/'] = h.hexdigest()
    p = subprocess.run(['git', 'rev-parse'] + ['%s^{commit}' % t for t in
                                               (OLD, MID, NEW)],
                       cwd=GLIBC_CLONE, capture_output=True, check=True)
    out['tags'] = p.stdout.decode('ascii').split()
    return out


def fill_record_path():
    import reader_cache as rc
    root = os.environ.get('PG_GLIBC_READER_CACHE') or rc.DEFAULT_DIR
    return os.path.join(root, rc.VERSION, FILL_RECORD)


def _fill_kept(rec):
    """Every tree the record lists is kept, for the build it names."""
    import reader_cache as rc
    for _, ids, fields, bid in rec['trees']:
        build = _fill_build(fields)
        if rc.build_id(build) != bid or not kept_tree(
                {k.encode('latin-1'): v for k, v in ids}, build):
            return False
    return True


def fill_record_holds(path=None):
    """True only when the record exists, holds every step 2 part of
    FILL_PARTS, every input it names has the bytes it had, and every tree
    step 2 asked is kept. Anything else, including a record that does not
    read, is False: step 2 then runs."""
    import json
    path = path or fill_record_path()
    try:
        with open(path, encoding='utf-8') as fh:
            rec = json.load(fh)
        modules = [os.path.join(os.path.realpath(REPO_ROOT), m)
                   for m in rec['inputs']
                   if m not in ('tests/build_sources/', 'tags')]
        if {t[0] for t in rec['trees']} != {
                p for p in FILL_PARTS if _is_step2(p)}:
            return False
        if _fill_inputs(modules) != rec['inputs']:
            return False
        return _fill_kept(rec)
    except (OSError, ValueError, KeyError, TypeError, AttributeError,
            subprocess.CalledProcessError):
        return False


def write_fill_record(spied):
    """Write the record of {part: what its spy saw}, only when every tree
    it lists is kept and no spy saw a tree asked with a cache of its own;
    through reader_cache's own writer (a file of this process's own, renamed
    over the record). Returns False when it does not write for one of those
    reasons. A write that fails leaves the record as it was, which holds
    only for the inputs and trees it names; the function returns True even
    then."""
    import reader_cache as rc
    trees = []
    modules = {os.path.realpath(m.__file__) for m in list(sys.modules.values())
               if getattr(m, '__file__', None)}
    for part in sorted(spied):
        if None in spied[part]['asked']:
            return False
        trees += [[part] + t for t in spied[part]['asked']]
        modules |= set(spied[part]['modules'])
    root = os.path.realpath(REPO_ROOT) + os.sep
    rec = {'trees': trees, 'inputs': _fill_inputs(
        {m for m in modules if m.startswith(root)})}
    if not _fill_kept(rec):
        return False
    rc._write_json(fill_record_path(), rec)
    return True


def collate_bounds(text):
    """1-based (start_line, end_line) of the LC_COLLATE block as a plain
    line reading finds it, or None: the first line that starts with
    LC_COLLATE, to the first after it that starts with END LC_COLLATE,
    or to the last line of the file. The tests compare glibc_reader
    with it on every real file (test_glibc_reader) and read the
    published files with it (test_published_claims)."""
    lines = text.split('\n')
    start = None
    for idx, line in enumerate(lines, start=1):
        if start is None:
            if line.startswith('LC_COLLATE'):
                start = idx
        elif line.startswith('END LC_COLLATE'):
            return start, idx
    return (start, len(lines)) if start is not None else None


def glibc_commit(base, files, tmp):
    """(repo, commit): a clone of scripts/glibc sharing its objects, made in
    `tmp`, with one commit on top of `base` whose localedata/locales holds
    `files` ({name: bytes}) added or replaced, or, given None, taken away.
    Called again with the same `tmp`, it adds the commit to the clone made
    the first time, so `base` can be a commit an earlier call returned: a
    pair of refs for step 2.

    For a step that needs a glibc git can place: glibc_tree refuses a ref it
    cannot put before or after glibc's lr_getc fix, which a fabricated
    repository never can. Nothing is written to scripts/glibc; the commit
    carries its own identity, as a fabricated repository must."""
    repo = os.path.join(tmp, 'glibc')
    if not os.path.isdir(repo):
        subprocess.run(['git', 'clone', '-q', '--shared', '--no-checkout',
                        GLIBC_CLONE, repo], check=True)
    env = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, 'index'),
               GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.invalid',
               GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.invalid')

    def git(*args, data=None):
        p = subprocess.run(['git', '-C', repo] + list(args), env=env,
                           input=data, stdout=subprocess.PIPE, check=True)
        return p.stdout.decode('ascii').strip()
    git('read-tree', base)
    for name, data in sorted(files.items()):
        if data is None:
            git('update-index', '--force-remove',
                'localedata/locales/' + name)
            continue
        oid = git('hash-object', '-w', '--stdin', data=data)
        git('update-index', '--add', '--cacheinfo',
            '100644,%s,localedata/locales/%s' % (oid, name))
    # --missing-ok: on CI's --filter=blob:none clone, write-tree checks every
    # blob of a tree it rebuilds, localedata/C.UTF-8.in among them, which
    # only an on-demand fetch would bring; one failed there on 2026-10-15.
    # The commit needs none of them to exist. A step that reads a file of
    # the tree reads it through require_read, so one it cannot read is
    # refused, never read as empty.
    tree = git('write-tree', '--missing-ok')
    commit = git('commit-tree', tree, '-p', '%s^{commit}' % base,
                 '-m', 'test locales on top of %s' % base)
    return repo, commit


def glibc_shaped(root, base=MID):
    """Make `root` a git repository whose first commit sits on `base`, a
    real glibc tag, and holds only what the fixture writes there plus
    glibc's two keyword tables and the tag's intl/locale.alias. Step 2
    reads the aliases at both sides, and compare_rules leaves out every
    alias whose locale has no file on either side, which is all of them
    unless the fixture writes a locale of that name.

    For a fabricated history that a step reads with glibc_reader: the step
    refuses a ref git cannot place before or after glibc's lr_getc fix,
    which a repository of its own never can, and reads the keyword tables
    at each ref. The objects and the tags come from scripts/glibc by
    reference (objects/info/alternates and a copy of its packed-refs), so
    nothing is copied and nothing is written there; this costs about
    0.06 s against 0.4 s for a --shared clone that checks out and deletes
    the tag's 355 locale files (backlog 15.2 B3, measured on the Mac). The
    fixture's commits carry its own identity, as before. `root` may hold
    the fixture's files already; the caller adds and commits them.

    A class that calls it needs the clone, and says so with @needs_clone,
    so that it skips without one and test_published_claims counts it.
    One that does not fails here, saying which mark it lacks, rather than
    with a FileNotFoundError (review of the whole of block 15)."""
    if not have_clone():
        raise RuntimeError('glibc_shaped needs the glibc clone; mark the '
                           'calling class @needs_clone')

    def git_(*args):
        return subprocess.run(['git', '-C', root] + list(args), check=True,
                              stdout=subprocess.PIPE).stdout.decode().strip()
    os.makedirs(root, exist_ok=True)
    git_('init', '-q')
    common = os.path.join(GLIBC_CLONE, '.git')
    with open(os.path.join(root, '.git', 'objects', 'info', 'alternates'),
              'w') as fh:
        fh.write(os.path.join(common, 'objects') + '\n')
    shutil.copyfile(os.path.join(common, 'packed-refs'),
                    os.path.join(root, '.git', 'packed-refs'))
    git_('update-ref', 'HEAD', git_('rev-parse', base + '^{commit}'))
    git_('read-tree', '--empty')
    git_('checkout', base, '--', 'locale/programs/locfile-kw.gperf',
         'locale/programs/charmap-kw.gperf', 'intl/locale.alias')


def needs_clone(cls):
    """Class decorator: skip the whole TestCase without a usable clone.

    Skipping rather than failing is deliberate. The clone is gitignored and
    several GB, so a contributor who has not built it should still get a green
    run of everything that does not need it -- and a reason printed for what
    was not checked, so a skip is never mistaken for a pass.
    """
    if not have_clone():
        return unittest.skip(_SKIP_NO_CLONE)(cls)
    if not has_tags(OLD, MID, NEW):
        return unittest.skip(_SKIP_NO_TAGS)(cls)
    return cls


def needs_floor_pair(cls):
    """Class decorator: skip without the two tags below the old version floor.

    Separate from needs_clone because these two are not part of any published
    audit. A contributor whose clone was built for one audited pair should not
    have the whole suite refuse over tags no result depends on -- but CI fetches
    every tag and fails on any skip, so there it runs.
    """
    if not have_clone():
        return unittest.skip(_SKIP_NO_CLONE)(cls)
    if not has_tags(FLOOR_OLD, FLOOR_NEW):
        return unittest.skip(_SKIP_NO_FLOOR_TAGS)(cls)
    return cls


_STEP_CACHE = {}


def run_step(script, *args, out_dir=None):
    """Run one audit script as a subprocess. Returns (exit_code, stdout+stderr).

    Memoised per (script, args, out_dir): the same step is asserted on from
    several tests, and a step can take seconds a call. No test loses its
    independence: these scripts are read-only against a fixed tag, so a second
    run cannot print anything different.

    Note that a cached call does NOT repeat the step's side effects. Step 2
    writes its locale list to out_dir (for audit.sh to read), so a test that
    deletes that file and calls run_step again gets the memoised output and no
    new file. Assert on files from the same (script, args, out_dir) that wrote
    them, or use run_wrapper, which is not cached.

    A subprocess, not an in-process main(), for two reasons. The scripts read
    PG_GLIBC_AUDIT_OUT at import time (glibc_locale_data.OUT_DIR), so only a
    fresh process can be pointed at a scratch directory other than this
    process's SUITE_OUT_DIR. And the
    contract these tools actually offer a user is their
    printed output and their exit status, which is what this returns.
    """
    env = dict(os.environ)
    if out_dir:
        env['PG_GLIBC_AUDIT_OUT'] = out_dir
    cmd = ([sys.executable, os.path.join(SCRIPTS_DIR, script)]
           if script.endswith('.py')
           else [os.path.join(SCRIPTS_DIR, script)])
    key = (script, args, out_dir)
    if key not in _STEP_CACHE:
        p = subprocess.run(cmd + list(args), cwd=SCRIPTS_DIR, env=env,
                           capture_output=True)
        _STEP_CACHE[key] = (p.returncode,
                            (p.stdout + p.stderr).decode('utf-8', 'replace'))
        if script == 'filter_lc_collate_changes.py':
            step2_ran(_STEP_CACHE[key][1], env.get('PG_GLIBC_AUDIT_OUT'),
                      list(args))
    return _STEP_CACHE[key]


def run_databases(out_dir):
    """{path: what tells a file written anew} of the runs' databases in
    OUT_DIR, for outcome_held."""
    found = {}
    for path in glob.glob(os.path.join(glob.escape(out_dir),
                                       'run.*.sqlite')):
        st = os.stat(path)
        found[path] = (st.st_ino, st.st_mtime_ns, st.st_size)
    return found


def nothing_laid_out(out_dir, tmp=None, pair=None):
    """An audit.sh run leaves none of its temporary files in the TMPDIR it
    was given (TMP; the suite's by default), nor in OUT_DIR a folder a
    machine's file was laid out in: one of its own, or, where the run named
    its PAIR, one a version before 29.10b left for that pair."""
    left = [p for n in ('nodes', 'run', 'said', 'resolve', 'steps')
            for p in glob.glob(os.path.join(glob.escape(tmp or SUITE_TMP),
                                            f'pg-glibc-{n}.*'))]
    left += glob.glob(os.path.join(glob.escape(out_dir), 'node_files.*'))
    if pair:
        left += glob.glob(os.path.join(glob.escape(out_dir),
                                       f'node_file.{glob.escape(pair)}.*'))
    if left:
        raise AssertionError(f'the run left {left}')


def outcome_held(rc, err, out_dir, before):
    """How an audit.sh run ended, as its database says, held to its exit
    code RC (negative, as subprocess gives a signal) and to ERR, what it
    printed on its error output: a run that exits 0 leaves one database,
    'ended', and prints nothing there; any other leaves one, 'stopped', with
    the same exit code (none for a signal) and a reason ERR opens with; one
    refused before it starts (its command line, an old python3) leaves none.
    Not for a run ended by a signal nor one that printed no reason, whose
    reason is run_store.why_stopped's words: their tests read the database.
    However it ended, it left none of its temporary files, nor a folder of
    the machines' files (nothing_laid_out).
    BEFORE: run_databases before the run. Returns the reason."""
    import sqlite3
    wrote = [p for p, was in run_databases(out_dir).items()
             if before.get(p) != was]
    named = [os.path.basename(p)[len('run.'):-len('.sqlite')] for p in wrote]
    nothing_laid_out(out_dir, pair=named[0] if len(named) == 1 and
                     not named[0].startswith('stopped.') else None)
    if rc and not wrote and re.search(
            r'^(usage: |error: (audit\.sh needs python3|python3 did not run|'
            r"could not read python3's version))", err, re.M):
        return None
    if len(wrote) != 1:
        raise AssertionError(f'exit {rc}, and the databases written are '
                             f'{wrote}: {err[-2000:]}')
    with contextlib.closing(sqlite3.connect(wrote[0])) as c:
        rows = c.execute('SELECT state, code, why FROM outcome').fetchall()
    if rc == 0:
        if rows != [('ended', 0, None)] or err:
            raise AssertionError(f'exit 0, its database says {rows}, and it '
                                 f'printed as errors {err!r}')
        return None
    (state, code, why), = rows
    if state != 'stopped' or code != (rc if rc > 0 else None) or not (
            err.startswith(why)):
        raise AssertionError(f'exit {rc}, and its database says {rows}; it '
                             f'printed as errors {err!r}')
    return why


def run_wrapper(*args, out_dir=None, env_extra=None, check=True):
    """Run ./audit.sh as a subprocess. Returns (exit_code, stdout+stderr).
    check=False leaves check_report to the caller: only for a run whose
    steps a test made contradict each other, which no real run does, and
    whose test asserts that check_report refuses it. How the run ended is
    held either way (outcome_held).

    Deliberately NOT memoised: every wrapper test asserts on the files the run
    leaves in out_dir, and a cached call would skip writing them.
    """
    env = dict(os.environ, **NO_GPG)
    if out_dir:
        env['PG_GLIBC_AUDIT_OUT'] = out_dir
    if env_extra:
        env.update(env_extra)
    RUN_REPORTS.pop(os.path.realpath(env.get('PG_GLIBC_AUDIT_OUT',
                                             DEFAULT_OUT_DIR)), None)
    before = run_databases(env['PG_GLIBC_AUDIT_OUT'])
    p = subprocess.run([os.path.join(REPO_ROOT, 'audit.sh'), *args],
                       cwd=REPO_ROOT, env=env, capture_output=True)
    out = (p.stdout + p.stderr).decode('utf-8', 'replace')
    outcome_held(p.returncode, p.stderr.decode('utf-8', 'backslashreplace'),
                 env['PG_GLIBC_AUDIT_OUT'], before)
    if check:
        check_report(p.returncode, out, env['PG_GLIBC_AUDIT_OUT'], env=env)
    console_held(out, env['PG_GLIBC_AUDIT_OUT'])
    return p.returncode, out


# git's gpg.program set to a program that does not exist: git says "cannot
# run gpg-...", which verify_tag reads as no-gpg, the state the examples were
# written in. Without it the tag provenance lines depend on the machine: one
# without gpg prints no-gpg, GitHub's runner has gpg without the glibc
# maintainers' keys (no-key), and one with the keys prints no `!!` about the
# signatures (its lines say OK). Every audit.sh run of the suite that
# reaches its summary has it or no_key_gpg(), so that its console can be held
# to an expected one (console_held).
NO_GPG = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'gpg.program',
          'GIT_CONFIG_VALUE_0': 'gpg-absent-for-the-tests'}


def no_key_gpg():
    """git's gpg.program set to a gpg that answers every signature as a
    gpg without the glibc maintainers' keys does (GitHub's runner): ERRSIG
    and NO_PUBKEY for glibc-2.39's signing subkey, exit 2. The route
    verify_tag reads as no-key, the same on every machine."""
    d = tempfile.mkdtemp(prefix='pg-glibc-no-key-gpg-')
    path = os.path.join(d, 'gpg')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('#!/bin/sh\n'
                'cat >/dev/null\n'
                'echo "[GNUPG:] NEWSIG"\n'
                'echo "[GNUPG:] ERRSIG DC2B16215ED5412A 1 8 00 1706745600 9 -"\n'
                'echo "[GNUPG:] NO_PUBKEY DC2B16215ED5412A"\n'
                'exit 2\n')
    os.chmod(path, 0o755)
    return dict(NO_GPG, GIT_CONFIG_VALUE_0=path)

# Each audit.sh run of the suite that reaches its summary prints, byte for
# byte, the console kept in tests/consoles/<test id>.<n>.txt, n counting,
# from 0, the test's runs that reach their summary (console_held).
# Its summary page is, byte for byte but for the time it was written, the
# one kept in tests/pages/<test id>.<n>.html (page_bare).
# PG_GLIBC_WRITE_CONSOLES=1 writes those files instead.
CONSOLES_DIR = os.path.join(TESTS_DIR, 'consoles')
PAGES_DIR = os.path.join(TESTS_DIR, 'pages')
WRITE_CONSOLES = 'PG_GLIBC_WRITE_CONSOLES'
_CONSOLE_RUNS = {}


def _console_test():
    """The test whose code is running: its id and what a cleanup is added
    to (the test, or its class in setUpClass): the first frame up the
    stack whose `self` is a TestCase or whose `cls` is a TestCase class;
    none raises."""
    import inspect
    for fr in inspect.stack(0):
        loc = fr.frame.f_locals
        s, c = loc.get('self'), loc.get('cls')
        if isinstance(s, unittest.TestCase):
            return f'{_named(type(s))}.{s._testMethodName}', s
        if isinstance(c, type) and issubclass(c, unittest.TestCase):
            return _named(c) + '.setUpClass', c
    raise AssertionError('an audit.sh run outside any test')


def _broken(s):
    """A pattern for S as printed: a line may break between any two of its
    characters (a newline and the next line's blanks), as locale_order's
    wrap breaks a long word anywhere."""
    return r'(?:\n *)?'.join(re.escape(c) for c in s)


def _put(m, new):
    """NEW in place of the match M of _broken(old), each line break where
    M had it: NEW has old's length, so the lines break as they did."""
    got, i = [], 0
    for piece in re.split(r'(\n *)', m[0]):
        if piece.startswith('\n'):
            got.append(piece)
        else:
            got.append(new[i:i + len(piece)])
            i += len(piece)
    return ''.join(got)


def console_bare(out, out_dir):
    """OUT, an audit.sh run's console, with its folders made fixed (bare).
    The output folder must be under SUITE_TMP, so that its path has one
    length on every machine."""
    if not os.path.realpath(out_dir).startswith(os.path.realpath(SUITE_TMP)
                                                 + os.sep):
        raise AssertionError(f'{out_dir} is not under {SUITE_TMP}')
    return bare([out])[0]


def page_bare(out_dir):
    """The summary page of the run in OUT_DIR, its folders made fixed
    (bare) and the time it was written, read as one, by T."""
    page, n = re.subn(
        r'(data-d="generated">)\d{4}-\d\d-\d\d \d\d:\d\d '
        r'\(UTC[+-]\d\d:\d\d\)', r'\1T', _whole(report_path(out_dir)))
    if n != 1:
        raise AssertionError(f'{out_dir}: its page says {n} times when it '
                             'was written')
    return bare([page])[0]


def console_held(out, out_dir):
    """A run that reached its summary printed the console kept for its test
    and its place among the test's runs that reached it (CONSOLES_DIR), once
    its folders are replaced (console_bare), and wrote the page kept for them
    (PAGES_DIR, page_bare); a missing file fails. Whether the run reached its
    summary is not taken on the run's word alone: at the test's first audit.sh
    run, whatever it printed, a cleanup is added that fails when the test ends
    unless it compared as many consoles as are kept for it, and as many pages,
    so a run that no longer prints its summary banner leaves a kept file
    unread, and fails. Under PG_GLIBC_WRITE_CONSOLES=1 the files are written
    instead. What the run left of step 11 in OUT_DIR is held to its own kept
    answers first (answers_held), whether or not it reached its summary."""
    answers_held(answers_in(out_dir))
    tid, owner = _console_test()
    writing = os.environ.get(WRITE_CONSOLES) == '1'
    if tid not in _CONSOLE_RUNS:
        _CONSOLE_RUNS[tid] = 0

        def all_read():
            for what, d, ext in (('console', CONSOLES_DIR, 'txt'),
                                 ('page', PAGES_DIR, 'html')):
                kept = glob.glob(os.path.join(
                    d, f'{glob.escape(tid)}.*.{ext}'))
                if len(kept) != _CONSOLE_RUNS[tid] and not writing:
                    raise AssertionError(
                        f'{tid}: {len(kept)} kept {what}(s), '
                        f'{_CONSOLE_RUNS[tid]} compared')
        if isinstance(owner, type):
            owner.addClassCleanup(all_read)
        else:
            owner.addCleanup(all_read)
    if not re.search(r'^== AUDIT SUMMARY  ', out, re.M):
        return
    n = _CONSOLE_RUNS[tid]
    _CONSOLE_RUNS[tid] = n + 1
    _kept_same(os.path.join(CONSOLES_DIR, f'{tid}.{n}.txt'),
               console_bare(out, out_dir), 'console', writing)
    _kept_same(os.path.join(PAGES_DIR, f'{tid}.{n}.html'),
               page_bare(out_dir), 'page', writing)


def _kept_same(path, got, what, writing):
    """GOT, the WHAT (a console, a page) of an audit.sh run, is the one kept
    in PATH; WRITING, it is written there instead."""
    if writing:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(got)
        return
    if not os.path.exists(path):
        raise AssertionError(f'no expected {what} {path}; write it with '
                             f'{WRITE_CONSOLES}=1 once the run is right')
    want = _whole(path)
    if got != want:
        import difflib
        raise AssertionError(
            f'audit.sh gave another {what} than {path}:\n' + ''.join(
                list(difflib.unified_diff(want.splitlines(True),
                                          got.splitlines(True), path,
                                          'audit.sh', n=1))[:80]))


# Every output of step 11 the suite makes -- its report, its summary, its
# characters file, its SQL files and the rules beside its verdicts; of an
# audit.sh run, its characters and SQL files -- is,
# byte for byte, the one kept in tests/step11 for its test
# (answers_held): <test id>.<n>.<name>, n counting, from 0, the test's runs
# that made any (a refused comparison makes none); the characters and SQL
# files, large, are kept with gzip. PG_GLIBC_WRITE_CONSOLES=1 writes those
# files instead, with the consoles.
ANSWERS_DIR = os.path.join(TESTS_DIR, 'step11')
_ANSWER_RUNS = {}


def bare(texts):
    """TEXTS, the outputs of one run, with what differs from one run to the
    next made fixed, keeping every line where it breaks: the eight random
    characters of SUITE_TMP by XXXXXXXX, then those of each folder this
    process made with mkdtemp (_MADE) by its number in the order the run
    first names them (00000000, 00000001...), so that two folders stay
    apart; and the checkout by <ROOT>. A text that names the real folder
    behind SUITE_TMP fails."""
    for t in texts:
        for real in {_TMP_REAL, os.path.realpath(_TMP_REAL)}:
            if real in t:
                raise AssertionError(f'the run names {real}, the folder '
                                     f'behind {SUITE_TMP}')
    # What each text prints after SUITE_TMP, where a folder is first named,
    # its lines joined: the patterns below, slow on a large characters file,
    # run only for the folders found there.
    joined = []
    for t in texts:
        j = re.sub(r'\n *', '', t)
        joined.append(' '.join(j[m.start():m.start() + 500] for m in
                               re.finditer(re.escape(SUITE_TMP), j)))
    texts = [re.sub(_broken(SUITE_TMP),
                    lambda m: _put(m, SUITE_TMP[:-8] + 'X' * 8), t)
             if SUITE_TMP in j else t for t, j in zip(texts, joined)]
    found = []
    for s in _MADE:
        for i, (t, j) in enumerate(zip(texts, joined)):
            m = s in j and re.search(_broken(s) + r'(?![a-z0-9_])', t)
            if m:
                found.append((i, m.start(), s))
                break
    for n, (_, _, s) in enumerate(sorted(found)):
        texts = [re.sub(_broken(s) + r'(?![a-z0-9_])',
                        lambda m, s=s, n=n: _put(m, s[:-8] + f'{n:08d}'), t)
                 if s in j else t for t, j in zip(texts, joined)]
    return [t.replace(REPO_ROOT, '<ROOT>') for t in texts]


def _answer_path(tid, n, name):
    """Where the output NAME of the run N of the test TID is kept."""
    return os.path.join(ANSWERS_DIR, f'{tid}.{n}.{name}'
                        + ('.gz' if name.endswith(('.tsv', '.sql')) else ''))


def _answer_text(path):
    """The text kept in PATH."""
    with open(path, 'rb') as f:
        data = f.read()
    return (gzip.decompress(data) if path.endswith('.gz')
            else data).decode('utf-8')


def _answers_kept(tid):
    """{run: its kept files} of the test TID."""
    runs = {}
    for name in (os.listdir(ANSWERS_DIR) if os.path.isdir(ANSWERS_DIR)
                 else ()):
        if name.startswith(tid + '.'):
            runs.setdefault(int(name[len(tid) + 1:].split('.')[0]),
                            set()).add(os.path.join(ANSWERS_DIR, name))
    return runs


def _answers_read(tid):
    """As many runs of the test TID were compared as are kept; under
    WRITE_CONSOLES the runs kept and not made are removed instead."""
    runs, made = _answers_kept(tid), _ANSWER_RUNS.pop(tid, 0)
    if os.environ.get(WRITE_CONSOLES) == '1':
        for p in {p for n in runs if n >= made for p in runs[n]}:
            os.remove(p)
    elif len(runs) != made:
        raise AssertionError(f'{tid}: step 11 answers kept of {len(runs)} '
                             f'run(s), {made} compared')


def _named(cls):
    """CLS as its module is imported, also where the module runs on its own
    (python3 tests/test_x.py), as __main__."""
    module = cls.__module__
    if module == '__main__':
        module = os.path.splitext(os.path.basename(
            sys.modules[module].__file__))[0]
    return f'{module}.{cls.__qualname__}'


_test_run = unittest.TestCase.run


def _run_and_read(self, result=None):
    """TestCase.run, with _answers_read when the test ends and, once per
    class, when the class does, for what its setUpClass ran. Added to every
    test when it starts, not at its first run of step 11, so that kept
    answers no run asks for any more fail too."""
    cls = type(self)
    if '_answers_read_at_end' not in vars(cls):
        cls._answers_read_at_end = True
        cls.addClassCleanup(_answers_read, _named(cls) + '.setUpClass')
    self.addCleanup(_answers_read, f'{_named(cls)}.{self._testMethodName}')
    return _test_run(self, result)


unittest.TestCase.run = _run_and_read


def answers_held(outputs):
    """OUTPUTS ({name: text}, every output one run of step 11 made; empty
    where it made none) are, byte for byte, the ones kept for the run's
    test and its place among the test's runs that made some (ANSWERS_DIR),
    once its folders are replaced (bare): the same names, each the same
    text. That every kept run was compared is _answers_read's."""
    tid = _console_test()[0]
    writing = os.environ.get(WRITE_CONSOLES) == '1'
    if not outputs:
        return
    n = _ANSWER_RUNS.get(tid, 0)
    _ANSWER_RUNS[tid] = n + 1
    got = {_answer_path(tid, n, name): text
           for name, text in zip(outputs, bare(list(outputs.values())))}
    there = _answers_kept(tid).get(n, set())
    if writing:
        os.makedirs(ANSWERS_DIR, exist_ok=True)
        for p in there - set(got):
            os.remove(p)
        for p, text in got.items():
            # One whose text did not change is left as it is: another zlib
            # would write other bytes for the same text.
            if p not in there or _answer_text(p) != text:
                data = text.encode('utf-8')
                with open(p, 'wb') as f:
                    f.write(gzip.compress(data, 9, mtime=0)
                            if p.endswith('.gz') else data)
        return
    if there != set(got):
        raise AssertionError(
            f'{tid}, run {n} of step 11: it wrote '
            f'{sorted(map(os.path.basename, got))}, kept are '
            f'{sorted(map(os.path.basename, there))} in {ANSWERS_DIR}; write '
            f'them with {WRITE_CONSOLES}=1 once the run is right')
    for p, text in got.items():
        want = _answer_text(p)
        if text != want:
            a, b = want.split('\n'), text.split('\n')
            i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y),
                     min(len(a), len(b)))
            raise AssertionError(
                f'step 11 wrote another text than {p} keeps, from line '
                f'{i + 1} on ({len(a)} lines kept, {len(b)} written):\n'
                + ''.join(f'- {x[:300]}\n' for x in a[i:i + 3])
                + ''.join(f'+ {x[:300]}\n' for x in b[i:i + 3]))


def _whole(path):
    """The text of PATH, its line ends as they are."""
    with open(path, encoding='utf-8', newline='') as f:
        return f.read()


def answers_of(out, argv=()):
    """What one comparison made, for answers_held: its report OUT and each
    file its ARGV asks for; nothing where it printed no report (refused)."""
    if not any(ln.startswith('Old machine: ') for ln in out.split('\n')):
        return {}
    argv = [str(x) for x in argv]
    asked = {flag: argv[argv.index(flag) + 1] for flag in
             ('--summary-to', '--characters-to', '--sql-to') if flag in argv}
    got = {'report.txt': out}
    if '--summary-to' in asked:
        got['summary.txt'] = _whole(asked['--summary-to'])
    if '--characters-to' in asked:
        got['characters.tsv'] = _whole(asked['--characters-to'])
    if '--sql-to' in asked:
        start = asked['--sql-to'] + '.'
        for p in sorted(glob.glob(glob.escape(start) + '*.sql')):
            got['confirm.' + p[len(start):]] = _whole(p)
    return got


def answers_in(out_dir):
    """What an audit.sh run left of step 11 in OUT_DIR, for answers_held:
    where its characters file is, that file and the SQL files of its pair,
    under their own names; nothing where step 11 did not run or refused. Its
    report, its summary and the rules beside, which a run that reaches them
    prints on its console (console_held), are in no file."""
    got = {}
    start = os.path.join(out_dir, 'measured_order')
    for chars in sorted(glob.glob(glob.escape(start) + '_characters.*.tsv')):
        slug = chars[len(start) + len('_characters.'):-len('.tsv')]
        for p in sorted(glob.glob(glob.escape(start) + '*.'
                                  + glob.escape(slug) + '.*')):
            got[os.path.basename(p)] = _whole(p)
    return got


# The summary's headings that check_report reads, as audit.sh prints them.
LISTED = '-- Listed by step 2'
REMOVED_HEADING = ('-- Removed: locale files the old side has and the new '
                   'side does not')
MEASURED_RUN = "-- Measured order: each machine's own glibc"
MEASURED_NOT_RUN = '-- Measured order: NOT RUN'


def page_data(db, env=None):
    """The data the summary page of the run in DB is drawn from
    (report_data.read), as the run's own Pythons read it: a test that puts a
    sitecustomize on PYTHONPATH (ENV, the run's) changes what they answer."""
    import report_data
    if not (env or {}).get('PYTHONPATH'):
        return report_data.read(db)
    p = subprocess.run([sys.executable, '-c', (
        'import json, sys; sys.path.insert(0, sys.argv[1]); '
        'import report_data; '
        'json.dump(report_data.read(sys.argv[2]), sys.stdout)'),
        SCRIPTS_DIR, db], env=env, capture_output=True)
    if p.returncode:
        raise AssertionError(p.stderr.decode('utf-8', 'replace'))
    return json.loads(p.stdout)


def check_report(returncode, out, out_dir, r=None, env=None):
    """A run that printed its summary wrote its page, report.<pair>.html,
    drawn from the page's data (page_data; R where a test gives it, ENV
    the run's environment); what the run printed above 'What was compared' and
    the machines' files at its top, in step 2's section, in step 11's outputs,
    among the `!!` and in the summary is held to that data or, for step 11's
    texts, to what the run's database gives; the summary's step 1 `!!`, to
    those the run printed under 'What was compared'. A run that printed the
    summary and has no page fails here, whatever its exit code; no run leaves a
    report.*.partial, nor a report.*.json, the data file of the versions
    before 29.9. Called on every run of the suite that reaches the
    summary, with no run of its own, until the text is turned off (branch 24 of
    the plan); a run that stopped before the summary is not checked here beyond
    those two. The data of the page of a run that passes is kept for its tests
    (run_report)."""
    import glibc_locale_data
    names = os.listdir(out_dir) if os.path.isdir(out_dir) else []
    partial = [n for n in names
               if n.startswith('report.')
               and n.endswith(('.partial', '.json'))]
    if partial:
        raise AssertionError(f'a run left {partial} in {out_dir}')
    m = re.search(r'^== AUDIT SUMMARY  (.+) -> (.+)$', out, re.M)
    if not m:
        return
    slug = glibc_locale_data.pair_slug(m[1], m[2])
    path = os.path.join(out_dir, f'report.{slug}.html')
    if not os.path.isfile(path):
        raise AssertionError(f'summary printed, exit {returncode}, and no '
                             f'{path}; written: {names}')
    if r is None:
        r = page_data(os.path.join(out_dir, f'run.{slug}.sqlite'), env)
    s2 = r['step2']
    # What step 2 printed of what it compared, and of its character set
    # check, against step2.rules_by_name as the page's data holds it.
    rb = s2['rules_by_name']
    if rb['state'] != 'reported':
        raise AssertionError(f'{path}: step 2 rules by name {rb!r}')
    step2 = flat(out.split('\n== STEP 2 ', 1)[1].split('\n== ', 1)[0]) \
        if '\n== STEP 2 ' in out else ''
    nothing = rb['nothing']
    said = (f"Rules: not compared, {nothing['what']}." in step2
            if nothing['state'] != 'something compared' else
            'Rules: not compared,' not in step2)
    if not said:
        raise AssertionError(f'{path}: step 2 nothing {nothing!r}, step 2 '
                             'printed otherwise')
    state = rb['charmaps']['state']
    printed = {
        'compared': 'Character sets (' in step2,
        'not run': '!! NOT RUN: the comparison of' in step2,
        'not read': ("Character sets and transliterations: not compared, a "
                     "machine's file holds no charmaps this reads.") in step2,
    }
    printed['one commit'] = printed['one tree'] = (
        f"Character sets and transliterations: not compared, "
        f"{nothing.get('what')}." in step2)
    if not printed[state] or (state != 'not run'
                              and printed['not run']):
        raise AssertionError(f'{path}: charmaps {state!r}, step 2 printed '
                             f'{printed!r}')
    # What step 2 printed of its rules against the report's step2.rules.
    rules = s2['rules']
    if rules['state'] == 'not reported':
        raise AssertionError(f'{path}: step 2 rules {rules!r}')
    section = step2_printed(out, path)
    Step2Report(section, data=rules)
    STEP2_RUNS.append((out, rules))
    # What it printed of its character set check against the report's
    # step2.character_sets.
    cs = s2['character_sets']
    if cs['state'] == 'not reported':
        raise AssertionError(f'{path}: step 2 character sets {cs!r}')
    charmaps_held(section, cs, path,
                  (r['pair']['old'], r['pair']['new']), r['run']['word'])
    # And of its transliterations against step2.transliteration.
    tr = s2['transliteration']
    if tr['state'] == 'not reported':
        raise AssertionError(f'{path}: step 2 transliteration {tr!r}')
    translit_held(section, tr, path,
                  (r['pair']['old'], r['pair']['new']), r['run']['word'],
                  machines=cs.get('basis') == 'measured')
    # Two machines' own sources read: the route the summary names.
    machines = (r['run']['machines']['state'] == 'given'
                and r['run']['route'] == 'builds')
    if rb['machines'] != machines:
        raise AssertionError(f'{path}: step 2 machines={rb["machines"]}, '
                             f'run {r["run"]["route"]!r} with machines '
                             f'{r["run"]["machines"]["state"]!r}')
    # Step 11, and its rules beside step 2's.
    s11 = r['step11']['state']
    summary = out.split('AUDIT SUMMARY', 1)[-1].splitlines()
    ran = (MEASURED_RUN in summary, MEASURED_NOT_RUN in summary)
    if ran != {'not run': (False, True)}.get(s11, (True, False)):
        raise AssertionError(f'{path}: step 11 {s11!r}, summary headings '
                             f'{ran!r}')
    if s11 == 'reported':
        beside = r['step11']['rules_beside']['state']
        tail = flat(out.split('AUDIT SUMMARY', 1)[-1])
        said = ('not set beside' if 'Rules (step 2) are not set beside each '
                'locale:' in tail else 'set beside')
        if said != beside:
            raise AssertionError(f'{path}: rules beside {beside!r}, summary '
                                 f'reads {said!r}')
        if beside == 'not set beside' and \
                r['step11']['rules_beside']['why'] + '.' not in tail:
            raise AssertionError(f'{path}: why {r["step11"]["rules_beside"]!r}'
                                 ' is not what the summary says')
    check_warnings(r, out, path)
    check_summary_warnings(r, out, path)
    check_step11_warnings(r, out, out_dir, path)
    check_step11_counts(r, out, out_dir, path)
    compared_held(out, r, path)
    report_page_held(path, r)
    printed_held(out, r, out_dir, path)
    RUN_REPORTS[os.path.realpath(out_dir)] = r


def step2_printed(out, path):
    """Step 2's section of a run's output, below its banner, which must be
    there once and end at the next."""
    lines = out.split('\n')
    at = [i for i, x in enumerate(lines) if x.startswith('== STEP 2 ')]
    if len(at) != 1:
        raise AssertionError(f'{path}: step 2 banner {len(at)} times')
    end = next(j for j in range(at[0] + 2, len(lines))
               if lines[j].startswith('== '))
    return '\n'.join(lines[at[0] + 2:end - 1])


def step11_printed(out, path):
    """What a run printed of step 11, each as its lines: (its report, its
    summary, step 2's rules beside its verdicts). Its section is the report,
    a blank line and the rules; the summary's block is the summary, the line
    that says where the report is and the same rules."""
    lines = out.split('\n')
    at = [i for i, x in enumerate(lines)
          if x.startswith('== STEP 11  MEASURED ORDER')]
    if len(at) != 1:
        raise AssertionError(f'{path}: step 11\'s banner {len(at)} times')
    end = [j for j in range(at[0] + 2, len(lines))
           if lines[j].startswith('== AUDIT SUMMARY')]
    if not end:
        raise AssertionError(f'{path}: nothing ends step 11\'s section')
    section = lines[at[0] + 2:end[0] - 2]
    block = _summary_body(out, MEASURED_RUN, path)
    if block.count(MEASURED_FOOTER_LINE) != 1:
        raise AssertionError(f'{path}: {MEASURED_FOOTER_LINE!r} is not once '
                             f'in the measured order block: {block!r}')
    k = block.index(MEASURED_FOOTER_LINE)
    brief, rules = block[:k], block[k + 1:]
    if not rules or section[-len(rules) - 1:] != [''] + rules:
        raise AssertionError(f'{path}: step 11\'s section does not end with '
                             f'the rules the summary prints: '
                             f'{section[-len(rules) - 1:]!r}, {rules!r}')
    return section[:-len(rules) - 1], brief, rules


def page_unsettled(g):
    """What step 11 could not settle for group G, in this check's words:
    each of its findings of kind 'probes changed', 'left out',
    'no test text' and 'undecided', in the order of
    report_data.FINDING_KINDS (the one order, never one written here),
    then what its compiled sort table changed where step 11 could not
    measure it, and which sequences that table changed where they cannot
    be named; [] where it has none of these."""
    import report_data as rd
    words = {
        'probes changed': lambda x: (
            'the pairs that tell letters, accents and case apart are '
            'told apart differently themselves'),
        'left out': lambda x: ' and '.join(x['left_out']) + ' NOT COMPARED',
        'no test text': lambda x: (
            f'{x["count"]:,} chain(s) of pairs told apart differently with '
            'no test text'),
        'undecided': lambda x: f'{x["count"]:,} pair(s) not decided'}
    out = []
    for x in g['findings']:
        if x['kind'] in words:
            out.append((rd.FINDING_KINDS.index(x['kind']),
                        words[x['kind']](x)))
    last = len(rd.FINDING_KINDS)
    st = g['sort_table']
    if st['state'] == 'changed' and st['step11'] == 'unmeasured':
        out.append((last, 'what its compiled sort table changed NOT '
                          'MEASURED'))
    if st.get('naming', {}).get('state') in ('unread', 'levels'):
        out.append((last + 1, 'which sequences its compiled sort table '
                              'changed NOT NAMED'))
    return [w for _, w in sorted(out, key=lambda kw: kw[0])]


def page_marked(g):
    """The code points past ASCII that group G's sort table names as marked
    as changed, each one a sequence of its own."""
    out = set()
    for kind, tok in g['sort_table'].get('naming', {}).get('items', []):
        m = re.fullmatch(r'U\+([0-9A-F]+)(?:\.\.U\+([0-9A-F]+))?', tok)
        if kind == 'marked' and m:
            out |= {c for c in range(int(m[1], 16),
                                     int(m[2] or m[1], 16) + 1) if c > 127}
    return out


# What a group says of its locales' sort rules in glibc's locale files, by
# step 2's answer on the rules and on what they take from the character set.
_RULES_LEAD = "Its sort rules in glibc's locale files "
PAGE_RULES_SAID = {
    ('differs', '-'): 'changed too.',
    ('differs', 'changed'): 'changed too, and so did a character they name, '
                            'in its character set.',
    ('differs', 'transliteration'): 'changed too, and so did a sequence they '
                                    'build out of a transliteration.',
    ('differs', 'not compared'): 'changed too. Its character set was not '
                                 'compared.',
    ('differs', 'transliteration not compared'):
        'changed too. The sequences they build out of transliterations were '
        'not compared.',
    ('same', '-'): 'did not change, so they do not explain the new order.',
    ('same', 'changed'): 'did not change, but a character they name did, in '
                         'its character set.',
    ('same', 'transliteration'): 'did not change, but a sequence they build '
                                 'out of a transliteration did.',
    ('same', 'not compared'): 'did not change. Its character set was not '
                              'compared.',
    ('same', 'transliteration not compared'):
        'did not change. The sequences they build out of transliterations '
        'were not compared.'}


def page_rules_beside(r, g):
    """The sentences of group G on its locales' sort rules: one where step
    2 answers them alike, else one per answer with its locales. Not known
    where step 2 did not compare the two machines' own files; where it
    found them one tree, that they are the same."""
    by = r['step2']['rules_by_name']
    own = by['state'] == 'reported' and by['machines']
    if not own:
        return ["Whether its sort rules in glibc's locale files changed is "
                "not known: this run did not compare the two machines' own "
                'locale files.']
    if by['nothing']['state'] != 'something compared':
        # One tree: what it holds is the same, whatever file each locale
        # was built from.
        return ['The locale files read from the two machines are the same, so '
                'no change in them explains the new order.'
                + (' Its character set was not compared.'
                   if by['charmaps']['state'] == 'not read' else '')]
    unread = by['charmaps']['state'] in ('not run', 'not read')

    def said(name):
        x = by['locales']['by_name'][name]
        if x['rules'] == 'built in':
            return ('It has no sort rules in a locale file: it is built into '
                    'glibc.')
        if x['rules'] == 'not compared':
            tail = PAGE_RULES_SAID['same', 'not compared' if unread
                                   else x['charmap']].partition('. ')[2] \
                if unread or 'not compared' in x['charmap'] else ''
            return (_RULES_LEAD + f"were not compared: {x['why']}."
                    + (' ' + tail if tail else ''))
        return _RULES_LEAD + PAGE_RULES_SAID[
            x['rules'], 'not compared' if unread and x['charmap'] == '-'
            else x['charmap']]
    out = {}
    for k in g['locales']:
        out.setdefault(said(k), []).append(k)
    if len(out) == 1:
        return list(out)
    return [', '.join(v) + ': ' + k[0].lower() + k[1:]
            for k, v in out.items()]


def page_group_tree(r, i):
    """Step 11's group I of locales whose order changed as a summary page
    shows it (report_html.group_html), rebuilt here from that group's
    data by this check's own rules, as a tree (_e): its line (names,
    encodings, NOT VERIFIED in PostgreSQL where no SQL file checks its
    order, NOT SETTLED in part where step 11 left something of it
    unsettled, what changed) and what opening it shows: what else
    PostgreSQL calls its locales, its compiled sort table, why its pairs
    were not read from the sort tables, what moved, the pairs told apart
    differently, the lists folded in it, and what
    step 11 could not settle for it. Only the words of the text that the
    page repeats are taken from it: how two strings are told apart
    (locale_order.RELATION_WORDS), what a changed sort table is
    (locale_order.table_change_lines) and how the SQL files write a
    locale's name (locale_order.ascii_name)."""
    import locale_order as lo
    import report_data as rd
    g = r['step11']['findings']['groups'][i]
    f = {x['kind']: x for x in g['findings']}
    sql = r['step11']['sql']
    reported = r['step11']['characters']['state'] == 'reported'
    file = 'measured_order_characters.' + r['pair']['slug'] + '.tsv'
    cap, pairs_shown = 60, 10

    def all_in():
        return [', all listed in', _e('code', file)] if reported else []

    def one(tok, named=False):
        m = rd.STRING.fullmatch(tok)
        return _cell(int(m[1], 16) if m[1] else None, tok, named)

    marked = page_marked(g)

    def drawn(runs, count, named=False):
        # Every string while there are no more than `cap`; past that, a
        # sample of `cap` code points that draw, those past ASCII the
        # group's sort table marks as changed first; then how many more
        # and the file that holds them all.
        sample, cells, stands = count > cap, [], 0
        for a, b in () if sample else runs:
            ka, kb = rd.STRING.fullmatch(a), rd.STRING.fullmatch(b)
            if not ka[1]:
                cells.append(one(a, named) if a == b else _e(
                    'span', _e('code', a + '..' + b[len('bytes '):]),
                    c='ch'))
                stands += rd._run_size('run', [a, b])
                continue
            for cp in range(int(ka[1], 16), int(kb[1], 16) + 1):
                cells.append(one(f'U+{cp:04X}', named))
                stands += 1
        if sample:
            def points(want):
                return itertools.islice((
                    cp for a, b in runs if a.startswith('U+')
                    for cp in range(int(a[2:], 16), int(b[2:], 16) + 1)
                    if (cp in marked) == want and _glyph_of(cp)), cap)
            own = list(points(True))
            got = (own + list(points(False)))[:cap]
            cells = [one(f'U+{cp:04X}', named) for cp in got]
            stands = len(got)
        out = [_e('div', *cells, c='chars named' if named else 'chars')]
        if sample:
            out.append(_e('p', (
                f'A sample: the first {len(cells)} that draw as a character.'
                if not own else
                f"A sample: the first {len(cells)} outside ASCII that this "
                "locale's sort table marks as changed."
                if len(own) == len(cells) else
                "A sample: first the ones outside ASCII that this locale's "
                'sort table marks as changed, then the first others that '
                'draw as a character.'), c='hint'))
        if count > stands:
            out.append(_e('p', f'and {count - stands:,} more', *all_in(),
                          c='more'))
        return out

    names = list(g['locales'])
    encs = []
    for v in g['locales'].values():
        o, n = (x.upper() if x == 'unknown' else x
                for x in (v['codeset']['old'], v['codeset']['new']))
        e = n if o == n else f'{o} \u2192 {n}'
        if e not in encs:
            encs.append(e)
    shown = [lo.ascii_name(x) for x in names]
    unchecked = [x for x in sql['not_checked']
                 if x['about'] == 'order' and x['names'] == shown]
    head = []
    if g['found_by'] == 'its sort table alone':
        head.append('found by its compiled sort table alone')
    if 'moved' in f:
        m = f['moved']
        head.append(f'{m["characters"]:,} character(s)'
                    + (f' and {m["other_strings"]:,} other string(s)'
                       if m['other_strings'] else '') + ' moved'
                    if m['count'] else
                    'the order changes, though no character moved')
    if 'told apart' in f:
        told = f'{f["told apart"]["count"]:,} pair(s) told apart differently'
        if 'moved' in f and f['moved']['count'] == 0:
            head.append(head.pop() + ': ' + told)
        else:
            head.append(told)
    summary = _e(
        'summary', _e('span', ', '.join(names), c='loc'),
        _e('span', '(' + ', '.join(encs) + ')', c='enc'),
        _e('span', 'NOT VERIFIED in PostgreSQL', c='badge warn')
        if unchecked else None,
        _e('span', 'NOT SETTLED in part', c='badge warn')
        if page_unsettled(g) else None,
        _e('span', '; '.join(head), c='what'))
    body = []
    also = []
    for v in g['locales'].values():
        q = v['postgres']
        named = (f'collation "{q["alias"]}" where the database encoding is '
                 + v['codeset']['old'])
        if q['alias'] != 'none' and named not in also:
            also.append(named)
        if q['spelling'] != 'none' and \
                f'database locale {q["spelling"]}' not in also:
            also.append(f'database locale {q["spelling"]}')
    if also:
        body.append(_e('p', 'Also, in PostgreSQL: ' + '; '.join(also) + '.',
                       c='hint'))
    if g['sort_table']['state'] == 'changed':
        t = lo.table_change_lines(g['sort_table'])[2]
        body.append(_e('p', t[:1].upper() + t[1:] + '.', c='hint'))
    body += [_e('p', x, c='hint') for x in page_rules_beside(r, g)]
    if 'not from tables' in f:
        body.append(_e('p', 'Pairs compared by the measured test pairs, not '
                       'by the sort tables: '
                       + f['not from tables']['text'] + '.', c='hint'))
    if 'moved' in f:
        m = f['moved']
        if m['count']:
            body += [_e('h4', f'Moved: {m["count"]:,}'),
                     _e('p', 'They now sort in another place.', c='hint')]
            body += drawn(m['runs'], m['count'], m['listed'] == 'each')
        else:
            body.append(_e('p', 'No character moved.'))
    if 'told apart' in f:
        t = f['told apart']
        body.append(_e('h4', f'Pairs told apart differently: {t["count"]:,}'))
        if t['listed'] == 'each':
            body.append(_e('table', _e('tr', *[_e('th', w) for w in (
                'one', 'other', 'before', 'now')]), *[_e(
                    'tr', _e('td', one(x['strings'][0], True)),
                    _e('td', one(x['strings'][1], True)),
                    *((_e('td', one_relation_said(x['before'], x['now'])
                          + ', the same on both machines'),
                       _e('td', 'but text beside them sorts them '
                          'differently'))
                      if one_relation(x['before'], x['now']) else
                      (_e('td', lo.RELATION_WORDS[x['before']]),
                       _e('td', lo.RELATION_WORDS[x['now']]))))
                    for x in t['pairs']]))
        else:
            body.append(_e('p', 'Too many to list here', *all_in(), '.',
                           c='hint'))
    # Each folded list: its own summary and words, apart from the group's.
    if 'did not move' in f:
        d = f['did not move']
        body.append(_e('details', _e(
            'summary', f'Among them, {d["count"]:,} string(s) that did not '
            'move'), *drawn(d['runs'], d['count']), c='sub'))
    if 'reversed' in f:
        v = f['reversed']
        body.append(_e('details', _e(
            'summary', ('all ' if v['all'] else '')
            + f'{v["characters"]:,} character(s) and {v["other_strings"]:,} '
            'other string(s) now compare differently against at least one '
            'other'), *drawn(v['runs'], v['count']), c='sub'))
    gaps = []
    if 'probes changed' in f:
        pc = f['probes changed']

        def side(k):
            return _e('tr', _e('th', k), *[_e(
                'td', *([one(x['pair'][0]), '/', one(x['pair'][1])]
                        if x['state'] == 'pair' else
                        [_e('b', x['state'].upper())])) for x in pc[k]])
        gaps.append(_e('li', 'The pairs that tell letters, accents and case '
                       'apart here are told apart differently themselves:',
                       _e('table', _e('tr', _e('th'), *[_e('th', w) for w in (
                           'letters', 'accents', 'case')]),
                          side('before'), side('now'))))
    if 'left out' in f:
        x = f['left out']
        gaps.append(_e('li', ('Pairs compared only by '
                              + ' and '.join(x['compared']) + '; '
                              if x['compared'] else 'No pair can be '
                              'compared; ') + ' and '.join(x['left_out']),
                       _e('b', 'NOT COMPARED'), 'here.'))
    def pairs_gap(head, u):
        return _e(
            'li', head,
            _e('ul', *[_e('li', one(a), 'and', one(b))
                       for a, b in u['pairs'][:pairs_shown]], c='pairs'),
            _e('p', f'and {u["count"] - pairs_shown:,} more', *all_in(),
               c='more') if u['count'] > pairs_shown else None)

    if 'no test text' in f:
        u = f['no test text']
        gaps.append(pairs_gap(
            f'Of the pairs told apart differently, {u["count"]:,} chain(s) '
            'of neighbours told apart differently for which no test text '
            'was found, each named by its first pair:', u))
    if 'undecided' in f:
        u = f['undecided']
        gaps.append(pairs_gap(
            f'{u["count"]:,} more pair(s) ' + (
                'not decided: this run could not show from the two sort '
                'tables that text beside them sorts them alike on both '
                'machines, and no test text found sorts them differently:'
                if u['why'] == 'tables' else 'may be told apart '
                'differently; what was measured cannot decide:'), u))
    st = g['sort_table']
    if st['state'] == 'changed' and st['step11'] == 'unmeasured':
        gaps.append(_e('li', 'What its compiled sort table changed:',
                       _e('b', 'NOT MEASURED'), '.'))
    if st.get('naming', {}).get('state') in ('unread', 'levels'):
        gaps.append(_e('li', 'Which sequences its compiled sort table '
                       'changed:', _e('b', 'NOT NAMED'), '(the line "Its '
                       'compiled sort table changed" says why).'))
    for x in unchecked:
        gaps.append(_e('li', _e('b', 'NOT VERIFIED in PostgreSQL'),
                       ': no SQL file checks these locales \u2014 '
                       + x['why'] + '.'))
    if gaps:
        body.append(_e('div', _e('b', 'Not settled for this group'),
                       _e('ul', *gaps), c='gap'))
    return _e('details', summary, *body, c='grp')


def page_group_said(r, i):
    """The words a summary page says of step 11's group I (page_group_tree
    read, blanks collapsed), as (all its words, [(the words of its
    <summary>, the words of its own body) for the group and each list
    folded in it, in order]): what a reader sees with each closed, and
    what opening each shows, so no word sits under another fold."""
    tree = page_group_tree(r, i)
    folds = []

    def walk(n):
        if isinstance(n, str):
            return
        tag, cls, p, d, kids = n
        if tag == 'details':
            head = next(k for k in kids if not isinstance(k, str)
                        and k[0] == 'summary')
            own = [k for k in kids if k is not head and (
                isinstance(k, str) or k[0] != 'details')]
            folds.append((_tree_words(head),
                          _tree_words(('div', '', None, None, own))))
        for k in kids:
            walk(k)
    walk(tree)
    return _tree_words(tree), folds


def page_ctype_route(r):
    """What the LC_CTYPE section of a summary page can say, in this
    check's words: 'step11' or 'warnings/step11' where that record is not
    done (its box), else the state of the character rules, 'compared' or
    'earlier format'."""
    s11 = r['step11']
    if s11['state'] != 'reported':
        return 'step11'
    if r['warnings']['step11']['state'] != 'reported':
        return 'warnings/step11'
    return s11['checks']['ctype']['state']


def page_ctype_left_at(r):
    """Where the page sends a reader for what of the LC_CTYPE section was
    not compared, in this check's words: 'Not verified' for a locale on
    the line 'not checked' or a warning of class "not checked" of
    CTYPE_LEFT_KINDS, 'Locales added and removed' for a locale on the
    line 'refused'; [] where nothing was left, or where the section
    shows a box instead (page_ctype_route), with no list."""
    if page_ctype_route(r) not in ('compared', 'earlier format'):
        return []
    lines = set(r['step11']['checks']['ctype'].get('lines', {}).values())
    out = []
    for w in r['warnings']['step11']['items']:
        k = w['kind']
        if w['class'] == 'not checked' and any(
                k == x or (x.endswith('_') and k.startswith(x))
                for x in CTYPE_LEFT_KINDS):
            out = ['Not verified']
    if 'not checked' in lines:
        out = ['Not verified']
    if 'refused' in lines:
        out.append('Locales added and removed')
    return out


def page_ctype_left(r):
    """Whether something of the LC_CTYPE section was not compared
    (page_ctype_left_at): its empty list then says "(none among the
    locales compared)", and, with a group or a card and the rules
    compared, a line at its end says where to look."""
    return bool(page_ctype_left_at(r))


def page_ctype_drawn(r):
    """Each warning of step 11 of CTYPE_DRAWN, in the text's order, as
    (its index, the warning, the data it is drawn from): the n-th of a
    kind with the n-th group of that kind in step 11's data, the
    sequences of UTF-8 with the locales of UTF-8; [] where the section
    shows a box instead."""
    if page_ctype_route(r) not in ('compared', 'earlier format'):
        return []
    c = r['step11']['checks']['ctype']
    of = {'ctype_characters_changed': list(c.get('character_groups', [])),
          'ctype_bytes_changed': list(c.get('byte_groups', [])),
          'euc_characters_changed': list(
              c.get('euc', {}).get('character_groups', []))}
    out = []
    for i, w in enumerate(r['warnings']['step11']['items']):
        k = w['kind']
        if k in of:
            out.append((i, w, of[k].pop(0)))
        elif k == 'utf8_changed':
            out.append((i, w, c['utf8']['names']))
        elif k == 'euc_sequences_changed':
            out.append((i, w, None))
    return out


def _page_drawn(r, runs, count, named=False):
    """A list of characters as a summary page draws it: every string while
    there are no more than 60; past that, the first 60 code points that
    draw, as a sample; then how many more and the file that holds them
    all, where step 11 reported it."""
    import report_data as rd
    cap = 60
    file = 'measured_order_characters.' + r['pair']['slug'] + '.tsv'
    reported = r['step11']['characters']['state'] == 'reported'

    def one(tok):
        m = rd.STRING.fullmatch(tok)
        return _cell(int(m[1], 16) if m[1] else None, tok, named)
    sample, cells, stands = count > cap, [], 0
    for a, b in runs:
        ka, kb = rd.STRING.fullmatch(a), rd.STRING.fullmatch(b)
        if not ka[1]:
            if not sample:
                cells.append(one(a) if a == b else _e(
                    'span', _e('code', a + '..' + b[len('bytes '):]),
                    c='ch'))
                stands += rd._run_size('run', [a, b])
            continue
        for cp in range(int(ka[1], 16), int(kb[1], 16) + 1):
            if len(cells) == cap:
                break
            if not sample or _glyph_of(cp):
                cells.append(one(f'U+{cp:04X}'))
                stands += 1
    out = [_e('div', *cells, c='chars named' if named else 'chars')]
    if sample:
        out.append(_e('p', f'A sample: the first {len(cells)} that draw as '
                      'a character.', c='hint'))
    if count > stands:
        out.append(_e('p', f'and {count - stands:,} more',
                      *([', all listed in', _e('code', file)]
                        if reported else []), c='more'))
    return out


def page_ctype_tree(r, i):
    """Warning I of step 11 (one of CTYPE_DRAWN) as the LC_CTYPE section
    draws it (report_html.ctype_group), rebuilt here from the data by
    this check's own rules: closed, how many locales and how many
    characters, bytes or byte sequences change; opened, its locales
    folded (by encoding for EUC), then, for characters, those the old
    machine already classified with their change and the others by what
    they now are, each heading only over something; for bytes, who reads
    them (the words step 11 prints, locale_order.BYTES_READ_BY) and each
    byte with its change; for byte sequences, each with the character
    before and after. Only the words the text prints are taken from it."""
    import locale_order as lo
    _, w, data = next(x for x in page_ctype_drawn(r) if x[0] == i)
    k, d = w['kind'], w['data']

    def names(n, ns):
        return _e('details', _e('summary', f'The {n:,} locale(s)'),
                  _e('ul', *[_e('li', x) for x in ns], c='names'), c='sub')

    def by_enc(gs):
        return _e('details', _e('summary', f'The '
                                f'{sum(len(g["names"]) for g in gs):,} '
                                'locale(s)'),
                  _e('ul', *[_e('li', _e('b', g['encoding']),
                                ': ' + ', '.join(g['names'])) for g in gs],
                     c='names'), c='sub')

    def cell(tok, named=True):
        return _cell(int(tok[2:], 16), tok, named)

    def chars(changes, classified, named):
        out = []
        if classified:
            out += [_e('h4', f'Rules changed: {len(classified):,} '
                       'character(s) the old machine already classified'),
                    _e('ul', *[_e('li', cell(x['character']),
                                  ': ' + x['change']) for x in classified],
                       c='plain')]
        what = {'letters': [], 'punctuation': [], 'other': []}
        for x in changes:
            if x['classified']:
                continue
            new = x['classes']['new'] if 'classes' in x else []
            what['letters' if 'alpha' in new else 'punctuation'
                 if 'punct' in new else 'other'] += x['chars']
        n = sum(map(len, what.values()))
        if n:
            out += [_e('h4', f'New: {n:,} character(s) the old machine did '
                       'not classify'),
                    _e('p', ', '.join(f'{len(v):,} now {w}'
                                      for w, v in what.items() if v) + '.',
                       c='hint')]
            for w, v in what.items():
                if v:
                    out.append(_e('p', w.capitalize() + ':', c='hint'))
                    out += _page_drawn(r, [(x, x) for x in v], len(v), named)
        return out

    def summary(where, what):
        return _e('summary', _e('span', where, c='loc'),
                  _e('span', what, c='what'))
    change = ' character(s) get another upper case, lower case or class'
    if k == 'ctype_characters_changed':
        n = len(data['names'])
        kids = [summary(f'{n:,} locales a UTF8 database can use',
                        f'{d["count"]:,}' + change),
                names(n, data['names']),
                *chars(data['changes'], d['classified'], False)]
    elif k == 'ctype_bytes_changed':
        n = len(data['names'])
        kids = [summary(f'{n:,} locale(s) of one byte per character',
                        f'{len(d["bytes"]):,} byte(s) get another upper '
                        'case, lower case or class'),
                names(n, data['names']),
                _e('p', lo.BYTES_READ_BY + '.', c='hint'),
                _e('ul', *[_e('li', _e('code', 'byte ' + b['byte']),
                              ': ' + b['change']) for b in d['bytes']],
                   c='plain')]
    elif k == 'euc_characters_changed':
        n = sum(len(g['names']) for g in d['groups'])
        kids = [summary(f'{n:,} locale(s) an EUC database can use ('
                        + ', '.join(g['encoding'] for g in d['groups'])
                        + ')', f'{d["count"]:,}' + change),
                by_enc(d['groups']),
                *chars(data['changes'], d['classified'], True)]
    else:
        if k == 'euc_sequences_changed':
            n = sum(len(g['names']) for g in d['groups'])
            where = (f'{n:,} locale(s) an EUC database can use ('
                     + ', '.join(g['encoding'] for g in d['groups']) + ')')
            fold = by_enc(d['groups'])
        else:
            n = len(data)
            where = f'{n:,} locale(s) of UTF-8'
            fold = names(n, data)
        kids = [summary(where, f'{len(d["sequences"]):,} byte sequence(s) '
                        'now read as another character'), fold,
                _e('ul', *[_e('li', _e('code', s['bytes']), ':',
                              cell(s['old']), '\u2192', cell(s['new']))
                           for s in d['sequences']], c='plain')]
    return _e('details', *kids, c='grp')


def page_ctype_said(r, i):
    """The words a summary page says of warning I's group of character
    rules (page_ctype_tree read), as page_group_said gives them: all its
    words, and what each fold shows closed and what opening it shows."""
    tree = page_ctype_tree(r, i)
    folds = []

    def walk(n):
        if isinstance(n, str):
            return
        tag, cls, p, d, kids = n
        if tag == 'details':
            head = next(k for k in kids if not isinstance(k, str)
                        and k[0] == 'summary')
            own = [k for k in kids if k is not head and (
                isinstance(k, str) or k[0] != 'details')]
            folds.append((_tree_words(head),
                          _tree_words(('div', '', None, None, own))))
        for k in kids:
            walk(k)
    walk(tree)
    return _tree_words(tree), folds


# The title of the page's section on step 2's rules: what changed in the
# rules of the locale files, which explains a change and does not measure
# one (Pablo, 2026-11-29); in this check's own words, not report_html's.
STEP2_SECTION = ("Sort rule changes in glibc's locale files (likely cause, "
                 'not measured)')
# The tags a summary page is written with (report_html): any other could
# keep words from a reader (a <template>, a <dialog> not open, a
# <noscript>) while the check reads them.
PAGE_TAGS = {'b', 'body', 'code', 'details', 'div', 'h1', 'h2', 'h3', 'h4',
             'head', 'html', 'li', 'main', 'meta', 'p', 'pre', 'span',
             'style', 'summary', 'table', 'td', 'th', 'title', 'tr', 'ul'}
# The section each sentence said whole (data-f), each label (data-l) and
# each list said empty (data-e) sits in: the section whose <details>
# holds it, None above every section.
_ADDED = 'Locales added and removed'
_CHANGED = 'Locales that sort differently (measured on both machines)'
_NV = 'Not verified'
_HOW = 'How this was compared'
_CONFIRM = 'Confirm in PostgreSQL'
_OTHER = 'Other changes the run found'
_CTYPE = ('Locales whose character rules changed (LC_CTYPE, measured on '
          'both machines)')
# The warnings of class "change" the LC_CTYPE section draws as a group of
# its own instead of their cards (page_ctype_tree).
CTYPE_DRAWN = ('ctype_characters_changed', 'ctype_bytes_changed',
               'euc_characters_changed', 'euc_sequences_changed',
               'utf8_changed')
# What leaves something of the LC_CTYPE section not compared, in this
# check's words (page_ctype_left): a locale on the line 'refused' or 'not
# checked' of the character rules; a warning of step 11 of class "not
# checked" on the character rules, on upper(), lower() and ILIKE, or on a
# database of another encoding.
CTYPE_LEFT_KINDS = ('ctype_', 'euc_', 'utf8_', 'use_', 'other_encoding')
# The section each warning of class "change" is shown in, as its card, by
# its kind: this check's own table; any other kind in _OTHER, so none is
# left off the page; but those of CTYPE_DRAWN, drawn as groups, no
# cards.
WARN_HOME = {'not_on_new_machine': _ADDED, 'glibc_refused': _ADDED,
             'collation_version_same': _HOW,
             'c_utf8_differs': STEP2_SECTION,
             'charmap_distro_buildable': STEP2_SECTION,
             # upper(), lower() and ILIKE, the whole family (Pablo,
             # 2026-12-02).
             **{k: _CTYPE for k in (
                 'use_error_new', 'use_error_both', 'use_error_moved',
                 'use_error_any_db', 'use_error_one_side',
                 'use_error_partial', 'use_wrong_result',
                 'use_back_changed')}}
# The properties the page's style is written with and the values
# style_hides allows them (a size of 10px and up, a colour from its
# tokens, no length below 0): a help for reviewing PAGE_STYLE, which is
# what holds the page. It does not know every way a style hides a word
# (a text colour set to a background token passes it).
_LEN = r'(0|\d+(\.\d+)?(px|em|%))'
_LENS = rf'{_LEN}( {_LEN}){{0,3}}( auto)?|0 auto'
_VAR = r'var\(--(bg|fg|mute|line|card|bad|badbg|ok|okbg|warn|warnbg)\)'
STYLE_VALUES = {
    'align-items': r'baseline', 'background': rf'none|{_VAR}',
    'border': rf'\d+px solid {_VAR}', 'border-bottom': rf'\d+px solid {_VAR}',
    'border-left': rf'\d+px solid {_VAR}',
    'border-top': rf'\d+px solid {_VAR}',
    'border-collapse': r'collapse',
    # A box's outline only, never a text: no contrast to check.
    'border-color': r'var\(--(red|green|yellow)\)',
    'border-radius': _LEN,
    'color': _VAR, 'columns': r'\d+ \d+px', 'content': r'"\\25B[0-9A-F]"',
    'cursor': r'pointer', 'display': r'block|flex|grid|inline|inline-flex',
    'flex-basis': r'100%', 'flex-wrap': r'wrap',
    'font': r'(\d+)px(/[\d.]+)? [-\w ,"]+', 'font-size': r'(\d+)px',
    'font-weight': r'600|normal|bold', 'gap': _LEN,
    'grid-template-columns': r'repeat\(auto-fit,minmax\(\d+px,1fr\)\)',
    'list-style': r'none', 'margin': _LENS, 'margin-left': _LEN,
    'margin-top': _LEN, 'max-width': r'(\d{3,})px', 'min-width': _LEN,
    'overflow-x': r'auto', 'padding': _LENS, 'padding-left': _LEN,
    'text-align': r'center|left', 'vertical-align': r'top',
    'white-space': r'pre-wrap', 'width': r'100%'}
STYLE_TOKENS = {'fore': ('fg', 'mute', 'bad', 'ok', 'warn'),
                'back': ('bg', 'card', 'badbg', 'okbg', 'warnbg')}


def _luminance(hexcolour):
    h = hexcolour.lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


# The page's <style>, as reviewed: the page must carry exactly this.
# A rule list cannot say every way a style hides a word (a text colour
# set to a background token, a margin that moves it off the page...), so
# the style is pinned: a deliberate change of report_html.CSS changes
# this copy too, in the same change, where a reviewer reads it, and
# style_hides must find nothing in it
# (test_report_data.TheSummaryPage.test_the_pinned_style_hides_nothing).
PAGE_STYLE = r'''
:root{--bg:#fff;--fg:#1d1d1f;--mute:#6b6b70;--line:#e3e3e6;--card:#f6f6f8;--bad:#b42318;--badbg:#fef3f2;--ok:#067647;--okbg:#ecfdf3;--warn:#b54708;--warnbg:#fffaeb;--red:#d92d20;--green:#17b26a;--yellow:#e0a800}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#151517;--fg:#ececee;--mute:#a0a0a8;--line:#2e2e33;--card:#1e1e22;--bad:#ff8a80;--badbg:#2a1715;--ok:#6ce9a6;--okbg:#10241a;--warn:#fdb022;--warnbg:#2a210f;--red:#d92d20;--green:#17b26a;--yellow:#e0a800}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,system-ui,"Segoe UI",sans-serif;margin:0}
main{max-width:980px;margin:0 auto;padding:24px 16px 80px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:18px;margin:0}h3{font-size:15px;margin:16px 0 4px}h4{margin:12px 0 4px;font-size:14px}
.sub0{color:var(--mute);margin:0 0 6px}
.disc{font-size:13px;color:var(--mute);border-left:3px solid var(--line);padding-left:10px;margin:10px 0 18px}
.banner{background:var(--warnbg);color:var(--warn);border-radius:8px;padding:10px 14px;margin:10px 0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin:14px 0 22px}
.tile{background:var(--card);border-radius:10px;padding:12px;border:2px solid var(--line)}
.tile b{display:block;font-size:26px}.tile>span{font-size:13px}.tile ul{margin:2px 0;padding-left:18px;font-size:13px}
.tile.red{border-color:var(--red)}.tile.green{border-color:var(--green)}.tile.yellow{border-color:var(--yellow)}
.gen{color:var(--mute);margin:0 0 14px;font-size:14px}.sumh{font-size:18px;font-weight:600;margin:6px 0 4px}
.side{margin:6px 0}.side ul{margin:2px 0}
details.sec{border:1px solid var(--line);border-radius:10px;margin:12px 0}
details.sec>summary{padding:12px 14px;cursor:pointer;list-style:none;display:flex;gap:10px;align-items:baseline}
details.sec>summary::before{content:"\25B8";color:var(--mute)}details.sec[open]>summary::before{content:"\25BE"}
.secb{padding:0 14px 14px}
details.grp{border-top:1px solid var(--line);padding:8px 0}details.grp>summary{cursor:pointer}
details.sub{padding:4px 0}details.sub>summary{cursor:pointer;font-size:14px}
.loc{font-weight:600}.enc{font-size:12px;color:var(--mute)}.what{color:var(--bad);font-size:14px;margin-left:6px}
.chars{display:flex;flex-wrap:wrap;gap:6px;margin:4px 0}.ch{display:inline-flex;align-items:baseline;gap:6px;background:var(--card);border-radius:6px;padding:2px 8px}
.chars.named .ch{flex-basis:100%;background:none;padding:2px 0}.g{font-size:20px;min-width:1.2em;text-align:center}
.nm{font-size:12px;color:var(--mute)}.more{font-size:13px;color:var(--mute)}
.gap{background:var(--warnbg);border-radius:8px;padding:8px 12px;margin-top:10px;font-size:14px}.gap ul{margin:4px 0 0;padding-left:18px}.gap b{color:var(--warn)}
ul.pairs{columns:2 240px;padding-left:18px}
details.card{border-top:1px solid var(--line);padding:8px 0}details.card>summary{cursor:pointer}
.nd-card{border-top:1px solid var(--line);padding:8px 0}
.nd{background:var(--warnbg);border-radius:8px;padding:6px 10px;margin:6px 0;font-size:14px}.nd b{color:var(--warn)}
.nd ul{margin:4px 0 0;padding-left:18px}
.hint{font-size:13px;color:var(--mute);margin:4px 0}.none{color:var(--mute);font-size:14px}
ul.names{columns:3 180px;padding-left:18px;margin:4px 0}ul.plain{padding-left:18px}
code{font:12px ui-monospace,Menlo,monospace;color:var(--mute)}
table{border-collapse:collapse;font-size:13px;margin:6px 0;width:100%}td,th{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
.badge{font-size:12px;padding:1px 8px;border-radius:10px}.badge.ok{background:var(--okbg);color:var(--ok)}.badge.warn{background:var(--warnbg);color:var(--warn)}
pre{white-space:pre-wrap;font:12px/1.45 ui-monospace,Menlo,monospace;background:var(--card);padding:10px;border-radius:8px;overflow-x:auto}
'''


def style_hides(css):
    """What STYLE_VALUES and the colour tokens refuse in a <style>: each
    declaration not in STYLE_VALUES (its property, or a value it does not
    allow), `content` outside a ::before, a font below 10px, a theme whose
    text colours read on its backgrounds at a contrast below 3, or text
    this reader cannot take as rules. [] where none. A help for reviewing
    PAGE_STYLE, not a proof that a style hides nothing: it does not know,
    for one, which token a colour should take."""
    bad = []
    body = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    themes = []
    # @media blocks open one brace more; take every rule `sel{decls}`.
    flat_css = re.sub(r'@media[^{]*\{', '', body)
    rules = re.findall(r'([^{}]+)\{([^{}]*)\}', flat_css)
    rest = re.sub(r'([^{}]+)\{([^{}]*)\}', '', flat_css)
    if rest.strip(' \n}'):
        bad.append(f'text not read as rules: {rest.strip()[:80]!r}')
    for sel, decls in rules:
        sel = sel.strip()
        tokens = {}
        for d in decls.split(';'):
            if not d.strip():
                continue
            if ':' not in d:
                bad.append(f'{sel}: {d.strip()!r}')
                continue
            prop, val = (x.strip() for x in d.split(':', 1))
            if prop.startswith('--'):
                if not re.fullmatch(r'#[0-9a-fA-F]{3}([0-9a-fA-F]{3})?', val):
                    bad.append(f'{sel}: {prop}:{val}')
                tokens[prop[2:]] = val
                continue
            rx = STYLE_VALUES.get(prop)
            m = re.fullmatch(rx, val) if rx else None
            if m is None:
                bad.append(f'{sel}: {prop}:{val}')
                continue
            if prop == 'content' and not sel.endswith('::before'):
                bad.append(f'{sel}: content outside ::before')
            if prop in ('font', 'font-size') and int(m.group(1)) < 10:
                bad.append(f'{sel}: {prop}:{val}')
        if tokens:
            themes.append((sel, tokens))
    if not themes:
        bad.append('no colour tokens')
    for sel, t in themes:
        for f in STYLE_TOKENS['fore']:
            for b in STYLE_TOKENS['back']:
                if f not in t or b not in t:
                    bad.append(f'{sel}: no --{f} or --{b}')
                    continue
                hi, lo = sorted((_luminance(t[f]), _luminance(t[b])),
                                reverse=True)
                if (hi + 0.05) / (lo + 0.05) < 3:
                    bad.append(f'{sel}: --{f} {t[f]} on --{b} {t[b]}')
    return bad

# Every attribute the summary page is written with; every class it is
# written with; and the attributes whose value is fixed, with every (tag,
# value) allowed.
PAGE_ATTRS = {'charset', 'class', 'content', 'data-as', 'data-d', 'data-e',
              'data-f', 'data-k', 'data-l', 'data-p', 'data-part', 'data-t',
              'data-v', 'data-w', 'lang', 'name', 'open'}
PAGE_CLASSES = {'bad', 'badge', 'banner', 'card', 'ch', 'chars', 'disc',
                'enc', 'g', 'gap', 'gen', 'green', 'grp', 'hint', 'how',
                'loc', 'more', 'named', 'names', 'nd', 'nd-card', 'nm',
                'none', 'ok', 'pairs', 'plain', 'red', 'sec', 'secb', 'side',
                'sub', 'sub0', 'sumh', 'tile', 'tiles', 'warn', 'what',
                'yellow'}
PAGE_FIXED_ATTRS = {
    'lang': {('html', 'lang', 'en')},
    'charset': {('meta', 'charset', 'utf-8')},
    'name': {('meta', 'name', 'viewport')},
    'content': {('meta', 'content', 'width=device-width,initial-scale=1')},
    'open': {('details', 'open', None)},
}
# The elements a browser closes an open <p> before (HTML's "close a p
# element"), of those the page could be written with.
CLOSES_P = {'address', 'article', 'aside', 'blockquote', 'details', 'div',
            'dl', 'fieldset', 'figcaption', 'figure', 'footer', 'form',
            'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'header', 'hgroup', 'hr',
            'li', 'main', 'menu', 'nav', 'ol', 'p', 'pre', 'section',
            'summary', 'table', 'ul'}

# The tags a browser draws as blocks: a part's words are apart at them,
# as a reader sees them (what PAGE_STYLE draws apart besides is in
# _shown_apart).
PART_BLOCKS = {'p', 'div', 'h1', 'h2', 'h3', 'h4', 'li', 'ul', 'table', 'tr',
               'td', 'th', 'summary', 'details', 'pre'}

HOME = {
    'data-f': {'disc': None, 'nothing': None, 'sub measured': None,
               'sub sources': None, 'sub unreported': None,
               'changed': _CHANGED, 'changed not run': _CHANGED,
               'changed yours': _CHANGED, 'step2 yours': STEP2_SECTION,
               'psql read': _CONFIRM,
               'step2 not here': STEP2_SECTION, 'step2 heads': STEP2_SECTION,
               'nv': _NV, 'nd-list': _NV, 'block step0': _NV,
               'other step0': _OTHER, 'other step1': _OTHER,
               'other step2': _OTHER, 'other step11': _OTHER,
               'block step1': _NV, 'block step2': _NV, 'block step11': _NV,
               'psql': _CONFIRM, 'ctype': _CTYPE, 'ctype left': _CTYPE},
    'data-l': dict(
        {k: None for k in ('changed', 'far', 'generated', 'measured new',
                           'measured old', 'not compared', 'not measured',
                           'not measured count', 'not verified', 'refused',
                           'tile only new', 'tile only old', 'unchanged')},
        **{k: _ADDED for k in ('gone', 'new', 'only new', 'only old')},
        **{k: _HOW for k in ('build', 'charmaps', 'commit', 'cv new',
                             'cv old', 'cv same', 'latest', 'locales',
                             'machine new', 'machine old', 'postgres runs',
                             'tag', 'word')},
        **{'characters file': _CHANGED, 'rules file': STEP2_SECTION,
           'nv not checked': _NV, 'not checked': _CONFIRM,
           'sql': _CONFIRM}),
    'data-e': {'step11/findings/groups': _CHANGED,
               'step11/sql/files': _CONFIRM,
               'step11/verdicts:only new': _ADDED,
               'step11/verdicts:only old': _ADDED,
               'step2/removed/rows': _ADDED,
               'step2/rules/added/rows': _ADDED,
               'step2/rules/differ': STEP2_SECTION,
               'compared/machines': _HOW,
               'not verified': _NV, 'other changes': _OTHER,
               'ctype': _CTYPE}}


def _glyph_of(cp):
    """How the page draws code point CP: a letter, number, punctuation or
    symbol as itself, a combining mark over a dotted circle, anything
    else as nothing."""
    if cp > 0x10FFFF:
        return ''
    c = unicodedata.category(chr(cp))
    return (chr(cp) if c[0] in 'LNPS' else
            '\u25cc' + chr(cp) if c[0] == 'M' else '')


def _cell(cp, tok, named=False):
    """One string drawn, as this check's tree: the character where it
    draws, its code TOK, and its Unicode name where NAMED and it has one;
    a string named by its bytes (CP None) as its bytes."""
    if cp is None:
        return _e('span', _e('code', tok), c='ch')
    g = _glyph_of(cp)
    name = unicodedata.name(chr(cp), '') if cp <= 0x10FFFF else ''
    return _e('span', _e('span', g, c='g') if g else None, _e('code', tok),
              _e('span', name, c='nm') if named and name else None, c='ch')


def page_rules_trees(r):
    """What a summary page says of step 2's rules (report_html.sources),
    rebuilt here from the data by this check's own rules, as [(its place,
    its tree)] in the order the page must say them: the totals, what
    their "not compared" counts (where it counts any), each group of
    locales whose rules differ, the entries not read. Only the words step
    2 prints are taken from it (filter_lc_collate_changes' *_WORDS); how
    a character is drawn, the sample, how many more and what "not
    compared" counts are this check's own."""
    import filter_lc_collate_changes as flc
    ru = r['step2']['rules']
    if ru['state'] != 'reported':
        return []
    # The characters file is reported with the rules (report_data.held).
    where = 'step2_rules_characters.' + r['pair']['slug'] + '.tsv'
    cap = 60
    t = ru['totals']
    out = [('totals', _e('p', flc.TOTALS_WORDS.format(
        **{k: f'{v:,}' for k, v in t.items()})))]
    if t['not_compared']:
        # What it counts, by this check's own rule: the files of one side
        # only, the entries not read and counted, and the rest, the names
        # step 2's warnings give a reason for.
        pair = r['pair']
        n_new, n_old = len(ru['added']['rows']), len(ru['removed'])
        n_un = len([u for u in ru['unread'] if u['counted']])
        n_rest = t['not_compared'] - n_new - n_old - n_un
        # Step 2's `!!` are reported wherever its rules are (held).
        said = [w for k, w in (
            (n_new, f'{n_new:,} only at {pair["new"]}'),
            (n_old, f'{n_old:,} only at {pair["old"]}'),
            (n_un, f"{n_un:,} not read among a machine's sources"),
            (n_rest > 0, f'{n_rest:,} not compared, each with its reason '
                         'under Not verified')) if k]
        out.append(('not compared', _e(
            'p', f'Of the {t["not_compared"]:,} not compared: '
            + '; '.join(said) + '.', c='hint')))
    for i, d in enumerate(ru['differ']):
        c = d['characters']
        what = []
        if c['state'] == 'listed':
            cps = c['codepoints']
            sample = len(cps) > cap
            shown = [x for x in cps if _glyph_of(x)][:cap] if sample else cps
            what += [_e('div', f'{flc.LISTED_WORDS} ({len(cps):,}):'),
                     _e('div', *[_cell(x, 'U+%04X' % x, True) for x in shown],
                        c='chars named')]
            if sample:
                what.append(_e('p', f'A sample: the first {len(shown)} that '
                               'draw as a character.', c='hint'))
            if len(cps) > len(shown):
                what.append(_e('p', f'and {len(cps) - len(shown):,} more',
                               ', all listed in', _e('code', where),
                               c='more'))
        elif c['state'] == 'counted':
            what += [f'{c["count"]:,} {flc.COUNTED_WORDS}', '; listed in',
                     _e('code', where)]
        elif c['state'] == 'none named':
            what.append(flc.NONE_NAMED_WORDS)
        else:
            what.append(f'{flc.NOT_KNOWN_WORDS} {c["why"]}')
        if d['every_rule']:
            what.append(_e('p', flc.EVERY_RULE_WORDS, c='hint'))
        out.append((f'differ#{i}', _e('tr', _e('td', ', '.join(d['names'])),
                                      _e('td', *what))))
    if ru['unread']:
        out.append(('unread', _e(
            'div', _e('b', f'{flc.UNREAD_WORDS} ({len(ru["unread"]):,}):'),
            _e('ul', *[_e('li', f'{u["name"]} ({"; ".join(u["why"])})')
                       for u in ru['unread']]), c='gap')))
    return out


def page_rules_said(r):
    """The words of each part of page_rules_trees, as (its place, its
    words, blanks collapsed): that tree read (_tree_words)."""
    return [(k, _tree_words(t)) for k, t in page_rules_trees(r)]


def want_w_of(r):
    """Each warning of class "change" of `r`, once by its text, with the
    section of the summary page it is shown in (WARN_HOME); but those of
    CTYPE_DRAWN, drawn as groups, no cards, where the LC_CTYPE section can
    draw them, and cards of that section where it shows a box instead."""
    out, texts = [], set()
    boxed = page_ctype_route(r) not in ('compared', 'earlier format')
    for st in ('step0', 'step1', 'step2', 'step11'):
        for i, w in enumerate(r['warnings'][st].get('items', [])):
            if w['text'] not in texts:
                texts.add(w['text'])
                if w['class'] != 'change':
                    continue
                if w['kind'] in CTYPE_DRAWN:
                    if boxed:
                        out.append((f'warnings/{st}/items#{i}', _CTYPE))
                    continue
                out.append((f'warnings/{st}/items#{i}',
                            WARN_HOME.get(w['kind'], _OTHER)))
    return out


# ------------------------------------------------------------------
# 24.4-3a-2: ONE registry of the summary page's parts.

# Each record the summary page reads (report_html.render) and each state
# report_data.held, or the run's database, allows it: 'done'; 'group', not
# done and said by its group of step 11 (NOT SETTLED in part,
# page_unsettled); or the keys beside the state that hold its reason ([]
# where the data gives none).
# tests/test_report_data.TheSummaryPage.test_the_state_table_is_closed holds
# this table, with PAGE_NOT_READ, to every _stated/_one_of call of
# report_data (PAGE_STATE_SITES) and to run_store's lists
# (PAGE_STATES_STORED), and the records the renderer reads on the pages that
# test builds from a run to this table.
PAGE_STATES = {
    'run/machines': {'given': 'done', 'not given': ['why']},
    'warnings/step0': {'reported': 'done', 'not run': ['why'],
                       'not reported': ['why']},
    'warnings/step1': {'reported': 'done', 'not reported': ['why']},
    'warnings/step2': {'reported': 'done', 'not reported': ['why']},
    'warnings/step11': {'reported': 'done', 'not run': ['why'],
                        'not reported': ['why']},
    'compared': {'reported': 'done', 'not reported': ['why']},
    'compared/note': {'printed': 'done', 'not printed': 'done',
                      'fallback': [], 'not run': ['why'],
                      'not reported': ['why']},
    'compared/latest': {'reported': 'done', 'not asked': 'done',
                        'not reported': ['why']},
    'compared/latest/resolved#/when': {'dated': 'done', 'no date': []},
    'compared/machines#/charmaps': {'counted': 'done', 'none': ['why']},
    'compared/builds': {'none': 'done', 'rebuilt': 'done'},
    'compared/collation_version': {'differ': 'done', 'same': 'done',
                                   'unknown': ['sides']},
    'compared/tags#/status': dict(
        {'good': 'done'},
        **{s: ['detail'] for s in ('no-gpg', 'no-key', 'unverifiable',
                                   'revoked-key', 'expired-key',
                                   'expired-sig', 'untrusted', 'unsigned',
                                   'not-a-tag')}),
    'step2/removed': {'reported': 'done', 'not reported': ['why']},
    'step2/rules': {'reported': 'done', 'not compared': ['why'],
                    'not reported': ['why']},
    'step2/rules/added': {'none': 'done', 'plain': 'done', 'notice': 'done'},
    'step2/rules/added/rows#/spellings': {
        'not in SUPPORTED': [], 'not measured on that machine': [],
        'in the C.UTF-8 notice': []},
    'step2/rules/differ#/characters': {'listed': 'done', 'counted': 'done',
                                       'none named': 'done',
                                       'not known': ['why']},
    'step2/rules_characters': {'reported': 'done', 'not compared': ['why'],
                               'not reported': ['why']},
    'step11': {'reported': 'done', 'not run': ['why', 'not_done'],
               'not reported': ['why']},
    'step11/characters': {'reported': 'done', 'not reported': ['why']},
    'step2/rules_by_name': {'reported': 'done', 'not reported': []},
    # What a group of step 11 says of its locales' sort rules
    # (page_rules_beside): that they are not known or not compared, there.
    'step11/rules_beside': {'set beside': 'done', 'not set beside': [],
                            'not reported': []},
    'step2/rules_by_name/nothing': {'something compared': 'done',
                                    'commit': 'done', 'tree': 'done'},
    'step2/rules_by_name/charmaps': {
        'compared': 'done', 'one commit': 'done', 'one tree': 'done',
        'not run': [], 'not read': []},
    # A machine's line of PostgreSQL, only where clean: a warning says any
    # other result.
    'step11/checks/postgres_libc#/result': {
        'clean': 'done', 'no process found': [], 'flagged': []},
    # Read since 24.4-3b-2 (the LC_CTYPE section).
    'step11/checks/ctype': {'compared': 'done', 'earlier format': []},
    'step11/findings/groups#/findings#/probes#': {
        'pair': 'done', 'none': [], 'not measured': []},
    # Read since 24.4-3a-2 (what report_html reads).
    'run/nothing_compared': {'none': 'done', 'commit': [], 'tree': []},
    'run/old_class': {'tag': 'done', 'commit': 'done', 'build': 'done'},
    'run/new_class': {'tag': 'done', 'commit': 'done', 'build': 'done'},
    'run/word': {'tags': 'done', 'builds': 'done', 'sides': 'done'},
    'step2/removed/source': {
        'machine sources': 'done', 'build packages': 'done',
        'old side is a tag': [], 'new side is a tag': [], 'tags': [],
        "tags, because of a machine's file": []},
    'step2/removed/rows#/how': {'deleted': 'done', 'renamed': 'done'},
    'step11/verdicts#/verdict': {
        'changed': 'done', 'firm': 'done', 'far': [],
        'unmeasured': [], 'refused': 'done', 'only old': 'done',
        'only new': 'done'},
    'step11/findings/groups#/found_by': {'step 11': 'done',
                                         'its sort table alone': 'done'},
    'step11/findings/groups#/findings#/kind': {
        'moved': 'done', 'reversed': 'done', 'not from tables': 'done',
        'probes changed': 'group', 'left out': 'group', 'told apart': 'done',
        'did not move': 'done', 'no test text': 'group',
        'undecided': 'group', 'proven': 'done'},
    'step11/findings/groups#/findings#/why:undecided': {
        'measured': 'done', 'tables': 'done'},
    'step11/findings/groups#/findings#/listed:moved': {
        'none': 'done', 'each': 'done', 'runs': 'done', 'too many': 'done'},
    'step11/findings/groups#/findings#/listed:told apart': {
        'each': 'done', 'too many': 'done'},
    'step11/findings/groups#/sort_table/state': {'no line': 'done',
                                                 'changed': 'done'},
    'step11/findings/groups#/sort_table/step11': {
        'changed': 'done', 'same': 'done', 'unmeasured': 'group'},
    'step11/findings/groups#/sort_table/reason': {
        'no levels on one machine': 'done', 'items differ': 'done'},
    'step11/findings/groups#/sort_table/naming': {
        'named': 'done', 'record': 'done', 'numbering': 'done',
        'unread': 'group', 'levels': 'group'},
}
# Where report_data.held decides each record of PAGE_STATES: (the
# function holding the call, the source of its first argument), a
# `run.{k}` of a loop named by its key.
PAGE_STATE_SITES = {
    'run/machines': ('held', "'run.machines'"),
    'run/nothing_compared': ('held', 'run.nothing_compared'),
    'run/old_class': ('held', 'run.old_class'),
    'run/new_class': ('held', 'run.new_class'),
    'run/word': ('held', 'run.word'),
    'warnings/step0': ('held', "'warnings.step0'"),
    'warnings/step1': ('held', "'warnings.step1'"),
    'warnings/step2': ('held', "'warnings.step2'"),
    'warnings/step11': ('held', "'warnings.step11'"),
    'compared': ('_compared', "'compared'"),
    'compared/note': ('_compared', "'compared.note'"),
    'compared/latest': ('_latest', "'compared.latest'"),
    'compared/latest/resolved#/when': ('_latest', "f'{at}.when'"),
    'compared/machines#/charmaps': ('_compared', "f'{at}.charmaps'"),
    'compared/builds': ('_compared', "'compared.builds'"),
    'compared/collation_version': ('_compared',
                                   "'compared.collation_version'"),
    'compared/tags#/status': ('_compared', "f'{at}.status'"),
    'step2/removed': ('held', "'step2.removed'"),
    'step2/removed/source': ('removed', "f'{where}.source'"),
    'step2/removed/rows#/how': ('removed', "f'{where}.rows[{i}].how'"),
    'step2/rules': ('_rules', 'where'),
    'step2/rules/added': ('_rules', "f'{where}.added.state'"),
    'step2/rules/added/rows#/spellings': ('_rules', "f'{at}.spellings'"),
    'step2/rules/differ#/characters': ('_rules', "f'{at}.characters'"),
    'step2/rules_characters': ('held', "'step2.rules_characters'"),
    'step11': ('held', "'step11'"),
    'step11/characters': ('s11', "f'{where}.characters'"),
    'step11/rules_beside': ('s11', "f'{where}.rules_beside'"),
    'step2/rules_by_name': ('held', "'step2.rules_by_name'"),
    'step2/rules_by_name/nothing': ('by_name', "f'{where}.nothing'"),
    'step2/rules_by_name/charmaps': ('by_name', "f'{where}.charmaps'"),
    'step11/checks/postgres_libc#/result': ('libc', "f'{at}.result'"),
    'step11/verdicts#/verdict': ('s11',
                                 "f'{where}.verdicts[{name!r}].verdict'"),
    'step11/findings/groups#/findings#/probes#': ('_probes', "f'{w}.state'"),
    'step11/findings/groups#/found_by': ('_findings', "f'{w}.found_by'"),
    'step11/findings/groups#/findings#/kind': ('_finding',
                                               "f'{where}.kind'"),
    'step11/findings/groups#/findings#/listed:moved': (
        '_finding', "f'{where}.listed'", ('none', 'each', 'runs',
                                          'too many')),
    'step11/findings/groups#/findings#/listed:told apart': (
        '_told_apart', "f'{where}.listed'"),
    'step11/findings/groups#/findings#/why:undecided': (
        '_finding', "f'{where}.why'", ('measured', 'tables')),
    'step11/findings/groups#/sort_table/state': ('_sort_table',
                                                 "f'{where}.state'"),
    'step11/findings/groups#/sort_table/step11': ('_sort_table',
                                                  "f'{where}.step11'"),
    'step11/findings/groups#/sort_table/reason': ('_sort_table',
                                                  "f'{where}.reason'"),
    'step11/findings/groups#/sort_table/naming': ('_sort_table',
                                                  "f'{w}.state'"),
}
# The records of PAGE_STATES whose state held() does not decide, because
# it is drawn as one of a closed list: run_store's (locale_order.drawn_checks).
PAGE_STATES_STORED = {'step11/checks/ctype': 'CTYPE_STATES'}
# Every other _stated/_one_of of report_data: a record the summary page does
# not read (measured: no render of the pages of
# test_the_state_table_is_closed reads it; of step 11's counts and
# findings, step 2's rules by name and a machine's PostgreSQL processes the
# page shows values, and never reads the state), and, where the text or the characters file
# shows it, which.
_LATER = 'not on the summary page'
_TEXT = 'not on the summary page; the text and its warnings say it'
_BY_STEP11 = ("wherever step 11 is reported, 'reported' exactly where its "
              "rules_beside is 'set beside', which the page reads; a group "
              'says their rules')
_CLEAN = ("the page reads a machine's result, which only one checked has, "
          'and shows it where clean; the warnings say any other')
_FILE = ("not on the summary page; the characters file gives each pair's "
         'relation and reasons')
_ONE = ("one state, 'reported', wherever step 11 is: its counts are drawn "
        'from its verdicts; the page shows the counts, never the state')
_GROUPS = ("one state, 'reported', wherever step 11 is: its findings are "
           "drawn from what it wrote into the run's database; the page "
           'shows the groups, never the state')
PAGE_NOT_READ = {
    ('held', 'run.route'): _TEXT,
    ('held', 'run.order'): _TEXT,
    ('held', "'step2.listed'"): _TEXT,
    ('by_name', "f'{where}.compared'"): _TEXT,
    ('by_name', "f'{where}.locales'"): _BY_STEP11,
    ('removed', "f'{where}.between'"): _TEXT,
    ('_rules', "f'{where}.unbuilt'"): _TEXT,
    ('_character_sets', "f'{where}.state'"): _LATER,
    ('_character_sets', "f'{where}.basis'"): _LATER,
    ('_character_sets', 'at', ('compared', 'not compared')): _LATER,
    ('_character_sets', 'at', ('named', 'not compared')): _LATER,
    ('_transliteration', "f'{where}.state'"): _LATER,
    ('_transliteration', "f'{where}.line'"): _LATER,
    ('_transliteration', 'at'): _LATER,
    ('s11', "f'{where}.counts'"): _ONE,
    ('s11', "f'{where}.findings'"): _GROUPS,
    ('_checks', "f'{w}.side'"): _LATER,
    ('_checks', "f'{w}.{side}'"): _CLEAN,
    ('_use_shape', "f'{where}.earlier'"): _LATER,
    ('_use_shape', "f'{at}.kind'"): _LATER,
    ('_finding', "f'{where}.listed'", ('runs', 'too many')): _TEXT,
    ('_finding', "f'{where}.why'", ('not compared', 'tables', 'order',
                                    'tie', 'unsegmented')): _TEXT,
    ('_told_apart', "f'{w}.before'"): _TEXT,
    ('_told_apart', "f'{w}.now'"): _TEXT,
    ('_told_apart', "f'{w}.measured'"): _TEXT,
    ('_told_apart', "f'{w}.test.state'"): _TEXT,
    ('_told_apart', "f'{w}.test.level'"): _TEXT,
    ('_told_apart', "f'{w}.test.before'"): _TEXT,
    ('_told_apart', "f'{w}.test.now'"): _TEXT,
    ('_findings', "f'{lw}.postgres.reach'"): _TEXT,
    ('_findings', "f'{w}.pairs_by'"): _TEXT,
    ('_undecided_why', "f'{where}.relations[{i}]'"): _FILE,
    ('_undecided_why', "f'{w}[{k}].machine'"): _FILE,
    ('_undecided_why', "f'{w}[{k}].reason'"): _FILE,
}
# Where each not-done state is said besides its home part: its own entry
# of Not verified, unless a card of class "not checked" there already
# says it (its kinds), or step 11's entry does (STEP11).
PAGE_COVER = {
    'compared/tags#/status': ('signatures_unchecked',),
    'compared/collation_version:unknown': ('collation_version_unknown',),
    'compared/note:fallback': ('machine_falls_back_to_tags',),
    'step2/rules:not compared': ('same_commit', 'same_tree',
                                 'same_tree_machines'),
    'step2/rules_characters:not compared': ('same_commit', 'same_tree',
                                            'same_tree_machines'),
    'run/nothing_compared': ('same_commit', 'same_tree',
                             'same_tree_machines'),
    'step2/removed/source': ('sides_read_as_tags',),
    "step2/removed/source:tags, because of a machine's file": (
        'machine_falls_back_to_tags',),
    'step11/verdicts#/verdict': ('not_measured',),
    'step11/checks/ctype:earlier format': ('ctype_earlier_format',),
    'run/machines:not given': 'STEP11', 'compared/note:not run': 'STEP11',
    'warnings/step0:not run': 'STEP11', 'warnings/step11:not run': 'STEP11',
}
# Records (a record, or a record and one state) never said in an entry
# of Not verified of their own (nv:nd): shown in their home part only,
# what a locale is beside its name (step 2's new files), a probe of a
# group of step 11 (its group says it) and a locale unchanged only as
# far as step 11 measured it (its tile counts it, 16.423, and the
# locales whose order changed name it); and step 11 and the warnings of
# steps 1 and 2, whose states not done have entries of another kind
# there (nv:step11, nv:block).
PAGE_HOME_ONLY = ('step2/rules/added/rows#/spellings',
                  'step11/findings/groups#/findings#/probes#', 'step11',
                  'warnings/step1', 'warnings/step2',
                  'step11/verdicts#/verdict:far')

def report_data_state_calls(src=None):
    """Every _stated/_one_of call of scripts/report_data.py (or of SRC,
    a source read with report_data's names) but the one
    inside _stated itself, read from its source: {key: (first line, last
    line, its states, a tuple, or None where they cannot be read)}. The
    key is (the function holding the call, the source of its first
    argument), with the states added where two calls share both; a
    call inside a loop over a literal tuple of (key, states), as
    `run.{k}`, is one key per member, its where spelt out."""
    import ast
    import report_data
    if src is None:
        with open(report_data.__file__, encoding='utf-8') as f:
            src = f.read()
    ns = vars(report_data)
    found = []

    def states_of(node, env):
        try:
            return tuple(eval(ast.get_source_segment(src, node), ns,
                              dict(env)))
        except Exception:
            return None

    def walk(node, fn, loops):
        for ch in ast.iter_child_nodes(node):
            f = ch.name if isinstance(ch, ast.FunctionDef) else fn
            lp = loops
            if isinstance(ch, ast.For) and isinstance(ch.iter, ast.Tuple) \
                    and isinstance(ch.target, ast.Tuple):
                lp = loops + [ch]
            if isinstance(ch, ast.Call) and isinstance(ch.func, ast.Name) \
                    and ch.func.id in ('_stated', '_one_of') \
                    and fn != '_stated':
                where = ast.get_source_segment(src, ch.args[0])
                envs = [{}]
                if lp and isinstance(ch.args[0], ast.JoinedStr):
                    loop = lp[-1]
                    names = [t.id for t in loop.target.elts]
                    envs = [dict(zip(names, v)) for v in eval(
                        ast.get_source_segment(src, loop.iter), ns)]
                for env in envs:
                    w = (eval(where, ns, dict(env)) if env else where)
                    found.append(((f, w), ch.lineno, ch.end_lineno,
                                  states_of(ch.args[2], env)))
            walk(ch, f, lp)
    walk(ast.parse(src), None, [])
    count = {}
    for k, *_ in found:
        count[k] = count.get(k, 0) + 1
    out = {}
    for k, a, b, st in found:
        key = k if count[k] == 1 else (*k, st)
        if key in out:
            raise AssertionError(f'two calls of report_data are {key}')
        out[key] = (a, b, st)
    return out


# The side(s) a source of step 2's Removed list reads as a tag, which a
# card of sides_read_as_tags names (report_data.REMOVED_SOURCES).
PAGE_TAG_SIDES = {'old side is a tag': ('old',),
                  'new side is a tag': ('new',), 'tags': ('old', 'new')}


def home_only(table, state):
    return table in PAGE_HOME_ONLY or f'{table}:{state}' in PAGE_HOME_ONLY


def page_not_done(r):
    """Each record the page reads that is not done, by PAGE_STATES, in
    the order of Not verified, as (its place, its state, its record of
    PAGE_STATES): this check's own walk."""
    out = []

    def one(table, place, state):
        if PAGE_STATES[table][state] != 'done':
            out.append((place, state, table))
    s11, s2, c = r['step11'], r['step2'], r['compared']
    one('step11', 'step11', s11['state'])
    for st in ('step1', 'step2'):
        one(f'warnings/{st}', f'warnings/{st}', r['warnings'][st]['state'])
    if s11['state'] == 'reported':
        one('step11/characters', 'step11/characters',
            s11['characters']['state'])
        one('step11/checks/ctype', 'step11/checks/ctype',
            s11['checks']['ctype']['state'])
        for k, v in s11['verdicts'].items():
            one('step11/verdicts#/verdict', f'step11/verdicts/{k}',
                v['verdict'])
        for g, x in enumerate(s11['findings']['groups']):
            gp = f'step11/findings/groups#{g}'
            one('step11/findings/groups#/found_by', gp + '/found_by',
                x['found_by'])
            st = x['sort_table']
            one('step11/findings/groups#/sort_table/state',
                gp + '/sort_table', st['state'])
            for k in ('step11', 'reason'):
                if k in st:
                    one(f'step11/findings/groups#/sort_table/{k}',
                        f'{gp}/sort_table/{k}', st[k])
            if 'naming' in st:
                one('step11/findings/groups#/sort_table/naming',
                    gp + '/sort_table/naming', st['naming']['state'])
            for f, y in enumerate(x['findings']):
                one('step11/findings/groups#/findings#/kind',
                    f'{gp}/findings#{f}/kind', y['kind'])
                if y['kind'] in ('moved', 'told apart'):
                    one('step11/findings/groups#/findings#/listed:'
                        + y['kind'], f'{gp}/findings#{f}/listed',
                        y['listed'])
                if y['kind'] == 'undecided':
                    one('step11/findings/groups#/findings#/why:'
                        'undecided', f'{gp}/findings#{f}/why', y['why'])
                # The probe pairs of each machine where they changed,
                # and those told apart carries, which measure it
                # where it is not read from the sort tables (its
                # levels left out are its group's "NOT COMPARED
                # here").
                for k in {'probes changed': ('before', 'now'),
                          'told apart': ('probes',)}.get(y['kind'], ()):
                    for i, z in enumerate(y[k]):
                        one('step11/findings/groups#/findings#/probes#',
                            f'step11/findings/groups#{g}/findings#{f}/'
                            f'{k}#{i}', z['state'])
    one('step2/removed', 'step2/removed', s2['removed']['state'])
    if s2['removed']['state'] == 'reported':
        one('step2/removed/source', 'step2/removed/source',
            s2['removed']['source'])
        for i, x in enumerate(s2['removed']['rows']):
            one('step2/removed/rows#/how', f'step2/removed/rows#{i}/how',
                x['how'])
    ru = s2['rules']
    one('step2/rules', 'step2/rules', ru['state'])
    if ru['state'] == 'reported':
        one('step2/rules/added', 'step2/rules/added', ru['added']['state'])
        for i, x in enumerate(ru['added']['rows']):
            if isinstance(x['spellings'], dict):
                one('step2/rules/added/rows#/spellings',
                    f'step2/rules/added/rows#{i}/spellings',
                    x['spellings']['state'])
        for i, d in enumerate(ru['differ']):
            one('step2/rules/differ#/characters',
                f'step2/rules/differ#{i}/characters', d['characters']['state'])
    one('step2/rules_characters', 'step2/rules_characters',
        s2['rules_characters']['state'])
    for k in ('nothing_compared', 'old_class', 'new_class', 'word'):
        one(f'run/{k}', f'run/{k}', r['run'][k])
    one('run/machines', 'run/machines', r['run']['machines']['state'])
    for st in ('step0', 'step11'):
        one(f'warnings/{st}', f'warnings/{st}', r['warnings'][st]['state'])
    one('compared', 'compared', c['state'])
    if c['state'] == 'reported':
        one('compared/note', 'compared/note', c['note']['state'])
        for i, m in enumerate(c['machines']):
            one('compared/machines#/charmaps',
                f'compared/machines#{i}/charmaps', m['charmaps']['state'])
        one('compared/builds', 'compared/builds', c['builds']['state'])
        one('compared/latest', 'compared/latest', c['latest']['state'])
        for i, x in enumerate(c['latest'].get('resolved', [])):
            one('compared/latest/resolved#/when',
                f'compared/latest/resolved#{i}/when', x['when']['state'])
        for i, t in enumerate(c['tags']):
            one('compared/tags#/status', f'compared/tags#{i}', t['status'])
        one('compared/collation_version', 'compared/collation_version',
            c['collation_version']['state'])
    return out


# What an entry of Not verified of its own calls each record, in this
# check's words.
PAGE_ND_WORDS = {
    'step11/characters': 'The file of every character found',
    'step11/checks/ctype': 'Which character rules (LC_CTYPE) changed',
    'step2/removed': 'The list of the locale files gone',
    'step2/rules': 'The sort rules of the locale sources',
    'step2/rules/differ': 'The characters of the changed rules of',
    'step2/rules_characters': 'The file of the characters of the changed '
                              'rules',
    'compared': 'How this was compared',
    'compared/note': 'The note on what each machine was compared as',
    'compared/machines': 'The charmaps of the',
    'compared/latest': 'Which build each latest-elN names',
    'compared/latest/resolved': 'The date of the build of',
    'compared/tags': 'The signature of',
    'compared/collation_version': 'The collation version PostgreSQL '
                                  'records',
    'run/machines': "The machines' files",
    'warnings/step0': "The warnings of the machines' files",
    'warnings/step11': 'The warnings of the measured order',
}
_BLOCK_WORDS = {'step0': "the machines' files", 'step1': 'the two sides',
                'step2': 'the comparison of the sort rules',
                'step11': 'the measured order'}


# 24.4-3a-2: each part of the summary page as a tree, its
# elements, their classes, its values marked and its words in it, in
# order: (tag, classes sorted, data-p, data-d, [children]), a child a
# tree or a string of words. The words a part says are this tree read
# as the page's reader reads them (_tree_words), and the page's own
# tree is held to it element by element (_tree_tokens), so a word in
# another element, a class changed or an element moved is refused.
def _e(tag, *kids, c='', p=None, d=None):
    return (tag, ' '.join(sorted(c.split())), p, d,
            [k for k in kids if k not in ('', None)])


def _shown_apart(tag, cls, up_cls):
    """Whether PAGE_STYLE shows an element's words apart from the words
    around it: a block, a count over its words in a tile, a character of
    a list drawn (flex, with a gap) and each of its pieces."""
    return (tag in PART_BLOCKS or (tag == 'b' and 'tile' in up_cls.split())
            or 'ch' in cls.split() or 'ch' in up_cls.split())


def _tree_words(tree):
    """The words a part's tree says, as report_page_held reads a part's
    words off the page: a value as {its place}, a worked-out value as
    {d:its rule}, a block apart from the words before it, blanks
    collapsed; the words inside a value are the value's."""
    out = []

    def walk(n, up, in_mark):
        if isinstance(n, str):
            if not in_mark:
                out.append(n)
            return
        tag, cls, p, d, kids = n
        if _shown_apart(tag, cls, up):
            out.append(' ')
        if p is not None or d is not None:
            out.append(' {' + (p if p is not None else 'd:' + d) + '} ')
        for i, k in enumerate(kids):
            # Two pieces side by side are two words, but a comma, a
            # semicolon, a colon, a stop or a closing bracket sits on the
            # word before it.
            if i and not (isinstance(k, str) and k[:1] in ',;:.)'):
                out.append(' ')
            walk(k, cls, in_mark or p is not None or d is not None)
    walk(tree, '', False)
    return re.sub(r'\s+', ' ', ''.join(out)).strip()


def _tree_tokens(tree, out=None, in_mark=False):
    """TREE in order, as the page check reads a page: each element as
    ('<', tag, classes, data-p, data-d) and its end as ('>',), each
    piece of words outside a value as ('t', words)."""
    out = [] if out is None else out
    if isinstance(tree, str):
        if not in_mark:
            out.append(('t', tree))
        return out
    tag, cls, p, d, kids = tree
    out.append(('<', tag, cls, p, d))
    for k in kids:
        _tree_tokens(k, out, in_mark or p is not None or d is not None)
    out.append(('>',))
    return out


def _norm_tokens(toks):
    """TOKS with the words between two elements joined, blanks collapsed
    and trimmed, and blank words dropped: the page's spacing around an
    element is the style's, not a word."""
    out = []
    for t in toks:
        if t[0] == 't' and out and out[-1][0] == 't':
            out[-1] = ('t', out[-1][1] + t[1])
        else:
            out.append(t)
    return [('t', re.sub(r'\s+', ' ', t[1]).strip()) if t[0] == 't' else t
            for t in out if t[0] != 't' or t[1].strip()]


def page_nv_called_for(r):
    """The entries of Not verified, in order, as (part id, its tree):
    each warnings block not reported, step 11 not done, each record of
    page_not_done no card or step 11's entry already says (but those
    shown in their home part only, PAGE_HOME_ONLY), each group
    step 11 could not settle in part (page_unsettled, "NOT SETTLED in
    part"), each warning of class "not checked" (each text once, its
    card), each entry no SQL file checks; [] where none (the page says
    "(none)")."""
    out = []
    w = r['warnings']

    def entry(*kids):
        return _e('div', *kids, c='card nd-card')
    for st in ('step0', 'step1', 'step2', 'step11'):
        if w[st]['state'] == 'not reported':
            out.append((f'nv:block {st}', entry(
                _e('b', 'The warnings of', _e('span', _BLOCK_WORDS[st])),
                _nd_box(r, f'warnings/{st}'),
                _e('p', 'Whatever they say is not on this page.',
                   c='hint'))))
    s11 = r['step11']
    if s11['state'] != 'reported':
        nd = s11.get('not_done') or []
        out.append(('nv:step11', entry(
            _e('b', 'How each machine sorts every locale (the measured '
               'order)'), _nd_box(r, 'step11'),
            _e('p', 'So none of these was checked:') if nd else None,
            _e('ul', *[_e('li', _e('span', p=f'step11/not_done#{i}'))
                       for i in range(len(nd))]) if nd else None)))
    cards, texts, nc_cards = [], set(), []
    for st in ('step0', 'step1', 'step2', 'step11'):
        for i, x in enumerate(w[st].get('items', [])):
            if x['text'] in texts:
                continue
            texts.add(x['text'])
            if x['class'] == 'not checked':
                cards.append(x)
                nc_cards.append(f'warnings/{st}/items#{i}')
    settled = set()
    for place, state, table in page_not_done(r):
        if PAGE_STATES[table][state] == 'group':
            settled.add(int(place.split('groups#')[1].split('/')[0]))
            continue          # nv:settled, below
        if home_only(table, state):
            continue
        if table.startswith('warnings/') and state == 'not reported':
            continue          # nv:block, above
        if page_covered(r, table, state, place, cards):
            continue
        base = re.sub(r'#\d+.*', '', place)
        if table == 'step11/verdicts#/verdict':
            out.append((f'nv:nd:{place}', entry(
                _e('b', 'Whether this locale sorts differently:',
                   _e('span', place.split('/')[2], c='loc')),
                _e('div', _e('b', p=place + '/verdict'), '\u2014 it could '
                   'not be measured', c='nd'))))
            continue
        if table == 'step2/removed/source':
            out.append((f'nv:nd:{place}', entry(
                _e('b', 'What each distro adds to its locale files or '
                   'drops'),
                _e('div', _e('b', 'NOT CHECKED'), '\u2014 see Gone at, '
                   'under Locales added and removed.', c='nd'))))
            continue
        if table == 'run/nothing_compared':
            out.append((f'nv:nd:{place}', entry(
                _e('b', 'What changed between the two sides'),
                _e('div', _e('b', 'NOTHING COMPARED'), '\u2014 see the top '
                   'of this page.', c='nd'))))
            continue
        words = PAGE_ND_WORDS[base]
        if base == 'compared/tags':
            body = entry(_e('b', words, _e('span', p=place + '/ref')),
                         _e('b', p=place + '/status'), '\u2014',
                         _e('span', p=place + '/detail'))
        elif base == 'compared/collation_version':
            body = entry(_e('b', words), _e(
                'div', _e('b', p=place + '/state'), '\u2014 no glibc version '
                'for', *_joined(f'{place}/sides#{i}' for i in range(
                    len(r['compared']['collation_version']['sides']))),
                c='nd'))
        elif base == 'compared/latest/resolved':
            e = place[:-len('/when')]
            body = entry(_e('b', words, _e('span', p=e + '/name')),
                         _nd_box(r, place))
        elif base == 'compared/machines':
            body = entry(_e('b', words + (
                ' old' if place.startswith('compared/machines#0')
                else ' new') + ' machine'), _nd_box(r, place))
        elif base == 'step2/rules/differ':
            d = r['step2']['rules']['differ'][int(
                place.split('#')[1].split('/')[0])]
            body = entry(_e('b', words + ' ' + ', '.join(d['names'])),
                         _nd_box(r, place))
        else:
            body = entry(_e('b', words), _nd_box(r, place))
        out.append((f'nv:nd:{place}', body))
    if s11['state'] == 'reported':
        for i, g in enumerate(s11['findings']['groups']):
            gaps = page_unsettled(g)
            if bool(gaps) != (i in settled):
                raise AssertionError(
                    f'the registry: group {i} unsettled {gaps}, its records '
                    f'of PAGE_STATES not settled: {i in settled}')
            if gaps:
                out.append((f'nv:settled#{i}', entry(
                    _e('b', 'NOT SETTLED in part'),
                    ': ' + ', '.join(g['locales']) + ' \u2014 '
                    + '; '.join(gaps) + '.',
                    _e('span', 'Open the group under Locales that sort '
                       'differently.', c='hint'))))
    for p in nc_cards:
        out.append((f'card:{p}', _e(
            'details', _e('summary', _e('span', p=p + '/title')),
            _e('pre', p=p + '/text'), c='card')))
    if s11['state'] == 'reported':
        for i, g in enumerate(s11['sql']['not_checked']):
            out.append((f'nv:not checked#{i}', entry(
                _e('span', _e('b', 'NOT VERIFIED in PostgreSQL'),
                   ': no SQL file checks'),
                *page_unchecked_kids(f'step11/sql/not_checked#{i}', g))))
    return out


def page_covered(r, table, state, place, cards):
    """Whether the record at PLACE, not done, is already said under Not
    verified by another entry whose data names it: step 11's
    entry where step 11 did not run, since without the machines' files
    none of these was run; or a warning of class "not checked" of CARDS
    that names that record (PAGE_COVER), by its data, or by its kind
    alone where the card speaks for the whole run."""
    cov = PAGE_COVER.get(f'{table}:{state}') or PAGE_COVER.get(table)
    if cov is None:
        return False
    if cov == 'STEP11':
        return r['step11']['state'] == 'not run'
    for x in cards:
        d = x['data']
        if x['kind'] not in cov:
            continue
        if table == 'step11/verdicts#/verdict':
            if place.split('/')[2] in [y['name'] for y in d['locales']]:
                return True
        elif table == 'step2/removed/source' and \
                x['kind'] == 'sides_read_as_tags':
            if all(r['pair'][s] in d['refs'] for s in PAGE_TAG_SIDES[state]):
                return True
        elif table == 'compared/tags#/status':
            t = r['compared']['tags'][int(place.split('#')[1])]
            if {'ref': t['ref'], 'status': t['status']} in d.get('refs', []):
                return True
        elif table == 'compared/collation_version':
            if d.get('sides') == r['compared']['collation_version']['sides']:
                return True
        else:
            return True
    return False


# Each list said empty ("(none)"), by its part, and the records it is
# made from: called for only where each record listed here is done
# (PAGE_STATES), and no member of it is left out (_empty_sources_done);
# where a record is not done, its own not-done part is shown instead,
# and where a member is left out, the list is said empty among what was
# read or measured. Not
# verified's sources are every record of page_not_done but the ones
# shown in their home part only (PAGE_HOME_ONLY).
EMPTY_SOURCES = {
    'added:only old': ('step11',), 'added:only new': ('step11',),
    'added:gone': ('step2/removed',), 'added:new': ('step2/rules',),
    'changed:none': ('step11',),
    's2:differ none': ('step2/rules',),
    'other:none': ('warnings/step0', 'warnings/step1', 'warnings/step2',
                   'warnings/step11'),
    'how:machines none': ('compared', 'run/machines', 'compared/note'),
    'confirm:files none': ('step11',),
    'nv:none': 'every record',
}


def _empty_sources_done(r, pid):
    """Refuse a "(none)" this registry would call for beside a source not
    done or a member left out: a defect of the registry itself, not of
    the page."""
    src = EMPTY_SOURCES[pid]
    if src == 'every record':
        bad = [p for p, s, t in page_not_done(r) if not home_only(t, s)]
    else:
        bad = [p for p, s, t in page_not_done(r) if t in src]
    # Its members too: entries of a machine's sources step 2 did not read
    # are in neither list of locale files, so neither is "(none)".
    ru = r['step2']['rules']
    if pid in ('added:gone', 'added:new') and ru['state'] == 'reported' \
            and ru['unread']:
        bad.append('step2/rules/unread')
    # And a locale step 11 could not measure, glibc refused, or measured
    # unchanged only in part, is not known to be unchanged, so the locales
    # whose order changed are not "(none)".
    s11 = r['step11']
    if pid == 'changed:none' and s11['state'] == 'reported':
        bad += [f'step11/verdicts {w}'
                for w in ('unmeasured', 'refused', 'far')
                if any(v['verdict'] == w for v in s11['verdicts'].values())]
    if bad:
        raise AssertionError(f'the registry calls for {pid} "(none)" beside '
                             f'{bad}')


def _place_value(r, place):
    v = r
    for part in place.split('/'):
        k, _, i = part.partition('#')
        v = v[k] if k else v
        v = v[int(i)] if i else v
    return v


def _why_kids(r, place):
    """A record's reason as the page draws it: its why, or each why of a
    list, one per line; nothing where the data gives none."""
    w = _place_value(r, place).get('why')
    if w is None:
        return []
    if isinstance(w, list):
        return [_e('ul', *[_e('li', _e('span', p=f'{place}/why#{i}'))
                           for i in range(len(w))])]
    return ['\u2014', _e('span', p=place + '/why')]


def _nd_box(r, place):
    """A record not done, in its box: its state, then its reason."""
    return _e('div', _e('b', p=place + '/state'), *_why_kids(r, place),
              c='nd')


def _joined(places, sep=','):
    """Values one after another, SEP between two."""
    out = []
    for i, x in enumerate(places):
        if i:
            out.append(sep)
        out.append(_e('span', p=x))
    return out


def page_sides_tree(r):
    """The head of a summary page with no machine's files: the two sides,
    old first, and where each one's sources come from."""
    of = {'tag': "glibc's published sources",
          'commit': "glibc's published sources",
          'build': "its package's sources"}
    run = r['run']
    old, new = _e('span', p='pair/old'), _e('span', p='pair/new')
    a, b = run['old_class'], run['new_class']
    end = "; no machine's files given."
    if 'build' in (a, b) and a != b:
        return _e('p', 'Compared', old, f'(old, from {of[a]}) with', new,
                  f'(new, from {of[b]})' + end, c='sub0')
    whence = (', from ' + ("their packages' sources" if a == 'build'
                           else of[a]) + end)
    if run['nothing_compared'] != 'none':
        return _e('p', 'The two sides:', old, '(old) and', new,
                  '(new)' + whence, c='sub0')
    return _e('p', 'Compared', old, '(old) with', new, '(new)' + whence,
              c='sub0')


def page_rules_left(r):
    """How many locales' sort rules step 2 could not compare, by its
    warning that names them."""
    return sum(len(g['names']) for w in r['warnings']['step2']['items']
               if w['kind'] == 'rules_not_compared'
               for g in w['data']['groups'])


def page_answer_tree(r):
    """The line under the sides, where step 2 compared the rules and no
    machine was measured: the locales whose rules changed, by name up to
    20 and else where they are; then those that could not be compared,
    and C.UTF-8 where a side has no file of it."""
    names = sorted(n for d in r['step2']['rules']['differ']
                   for n in d['names'])
    n = len(names)
    if not n:
        kids = [_e('b', 'No sort rules changed.'),
                'Whether a locale sorts differently was not measured.']
    else:
        what = 'locale' + 's' * (n != 1)
        few = n <= 20
        kids = [_e('b', 'Sort rules changed in', _e('span', d='rules changed'),
                   what + (': ' + ', '.join(names) if few else '') + '.')]
        if not few:
            kids.append("They are under Sort rule changes in glibc's locale "
                        'files.')
    left = page_rules_left(r)
    c = 'c_utf8_no_source' in {w['kind']
                               for w in r['warnings']['step2']['items']}
    end = 'could not be compared: see Not verified.'
    if left:
        kids += [_e('span', d='rules left'), 'locale' + 's' * (left != 1)
                 + (' and C.UTF-8 ' if c else ' ') + end]
    elif c:
        kids.append('C.UTF-8 ' + end)
    # Two sentences side by side are one run of words.
    if len(kids) > 2 and not left:
        kids[1:] = [' '.join(kids[1:])]
    return _e('p', *kids, c='sub0')


def page_version_tree(r):
    """When PostgreSQL warns about a collation's version, where the two
    sides' versions differ; None where they do not, or one is not
    known."""
    c = r['compared']
    if c['state'] != 'reported' or \
            c['collation_version']['state'] != 'differ':
        return None
    q = 'compared/collation_version/'
    return _e(
        'p', _e('b', 'PostgreSQL does not tell you which locales changed.'),
        'It only compares glibc versions. On the new server it warns about a '
        'collation recorded with', _e('span', p=q + 'old'),
        '(from PostgreSQL 15 also about the default collation of a '
        'database), whether its order changed or not. It does not warn about '
        'one recorded with', _e('span', p=q + 'new'),
        ', even if its order changed: initdb and a restore on the new server '
        'record', _e('span', p=q + 'new'),
        'for every collation, and pg_upgrade does it for the ones that come '
        'with PostgreSQL and for the default collation of a database that '
        'comes from PostgreSQL 14 or older. It never warns about C.UTF-8.',
        c='hint')


# How a reader finds a collation's locale in each section, whole.
PAGE_YOURS = {
    'changed yours': 'To find yours here, look at the locale of your '
                     'databases and collations of the libc provider. The '
                     'encoding can be spelled in more than one way: '
                     'sv_SE.UTF-8 and sv_SE.utf8 are the same locale. One '
                     'named exactly C or POSIX is never here, because '
                     'PostgreSQL sorts it without glibc; C.UTF-8 is not one '
                     'of those.',
    'step2 yours': 'To find yours here, take the locale of your databases '
                   'and collations of the libc provider without what goes '
                   'from the dot to the @: sv_SE.UTF-8, sv_SE.utf8 and '
                   'sv_SE.iso885915 are all sv_SE. One named exactly C or '
                   'POSIX is never here, because PostgreSQL sorts it without '
                   'glibc; C.UTF-8 is not one of those.'}


def page_yours_tree(key):
    lead = 'To find yours here'
    return _e('p', _e('b', lead), PAGE_YOURS[key][len(lead):], c='hint')


def page_bytes_same(r):
    """In how many locales of one byte per character (_use_shape's line
    'one byte') step 11 compared the character rules of each byte, where no
    group of them changed; 0 where one did, none was compared, or which
    are of one byte was not checked on both machines."""
    c, u = (r['step11']['checks'][k] for k in ('ctype', 'postgres_use'))
    if c['state'] != 'compared' or c['byte_groups'] or \
            u['state'] != 'checked':
        return 0
    left = {k for k, v in c['lines'].items()
            if v in ('refused', 'not checked', 'built in')}
    return len({k for k, v in u['lines'].items() if v == 'one byte'} - left)


def page_clean_postgres(r, side):
    """How many PostgreSQL processes ran the glibc measured on SIDE, where
    step 11 read them all and no other ran there; else 0."""
    if r['step11']['state'] != 'reported':
        return 0
    x = r['step11']['checks']['postgres_libc'][side]
    return x['processes'] if x.get('result') == 'clean' else 0


def parts_called_for(r):
    """Every part the summary page of `r` must show, in page order, as
    (part id, its section (None above every section), its tree): its
    elements and classes in order, each value marked by its place
    (data-p) or its rule (data-d), its words in it (_e); what the part
    says is that tree read (_tree_words). A group of step 11 and a part
    of step 2's rules are rebuilt whole (page_group_tree,
    page_rules_trees).
    The words are this check's own; only the words the text prints are
    imported from the module that prints them. A list said empty
    ("(none)") is called for only where every record EMPTY_SOURCES lists
    for it is done and no member is left out; else that record's own
    not-done part is, or the list is said empty among what was read or
    measured."""
    import filter_lc_collate_changes as flc
    out = []

    def add(pid, sec, tree):
        if isinstance(tree, str) or len(tree) != 5:
            raise AssertionError(f'the registry gives {pid!r} no tree')
        words = _tree_words(tree)
        if pid in EMPTY_SOURCES and '(none)' in words or pid in (
                's2:differ none', 'confirm:files none', 'other:none',
                'nv:none', 'how:machines none'):
            _empty_sources_done(r, pid)
        out.append((pid, sec, tree))
    run, s11 = r['run'], r['step11']
    counts = s11.get('counts', {})
    measured = s11['state'] == 'reported'
    w_home = want_w_of(r)
    ru = r['step2']['rules']

    def card(p):
        return _e('details', _e('summary', _e('span', p=p + '/title')),
                  _e('pre', p=p + '/text'), c='card')

    def cards(sec):
        for p, s in w_home:
            if s == sec:
                add(f'card:{p}', sec, card(p))

    def none(words='(none)'):
        return _e('p', words, c='none')
    # The head.
    add('h1', None, _e('h1', 'pg-glibc-collation-audit report'))
    add('generated', None, _e('p', _e('span', 'Generated:'),
                              _e('span', d='generated'), c='gen'))
    add('summary', None, _e('div', 'Summary', c='sumh'))
    if measured:
        m = 'step11/counts/machines/'

        def side(k, words):
            return _e('span', _e('span', words), _e('span', p=m + k + '/label'),
                      ',', _e('span', p=m + k + '/locales'), 'locales')
        add('sub', None, _e('p', side('old', 'Old machine measured:'), ';',
                            side('new', 'new machine measured:'), '.',
                            c='sub0'))
    elif run['machines']['state'] == 'given':
        add('sub', None, _e('p', "The two machines' files were given; what "
                            'they measured is not reported (see below).',
                            c='sub0'))
    else:
        add('sub', None, page_sides_tree(r))
        if ru['state'] == 'reported':
            add('answer', None, page_answer_tree(r))
    if run['nothing_compared'] != 'none':
        add('nothing', None, _e('div', _e('b', 'Nothing was compared'),
                                ': the two sides are one',
                                _e('span', p='run/nothing_compared'), '.',
                                c='banner'))
    add('disc', None, _e('p', 'This report is a complement to testing on '
                         'your own servers, not a guarantee. What it could '
                         'not verify is listed under \u201cNot '
                         'verified\u201d.', c='disc'))
    # The boxes: a count over its words, an outline of the colour its
    # count calls for; or step 11's state where it is not run or not
    # reported.
    def red_or_green(n):
        return 'red' if n else 'green'

    def yellow_or_green(n):
        return 'yellow' if n else 'green'

    def tile(value, words, colour):
        return _e('div', _e('b', value), _e('span', words),
                  c='tile ' + colour)
    if not measured:
        place = 'step11'
        why = _place_value(r, place).get('why')
        kids = _why_kids(r, place)
        if why is not None and not isinstance(why, list):
            kids = kids[1:]
        add('tile:not measured', None, _e(
            'div', _e('b', _e('span', p=place + '/state')),
            _e('span', 'how many locales sort differently, are gone or '
               'new:'),
            *kids, c='tile yellow'))
    else:
        c = 'step11/counts/'
        nc = counts['not_measured'] + counts['refused']
        far = counts['unchanged_as_far_as_measured']
        add('tile:changed', None, tile(
            _e('span', p=c + 'changed'), 'locales sort differently',
            red_or_green(counts['changed'])))
        add('tile:tile only old', None, tile(
            _e('span', p=c + 'only_old'), 'locales gone on the new machine',
            red_or_green(counts['only_old'])))
        add('tile:tile only new', None, tile(
            _e('span', p=c + 'only_new'), 'locales new on the new machine',
            yellow_or_green(counts['only_new'])))
        add('tile:unchanged', None, tile(
            _e('span', p=c + 'unchanged'), 'locales sort the same', 'green'))
        add('tile:far', None, tile(
            _e('span', p=c + 'unchanged_as_far_as_measured'),
            'of those, not fully confirmed', yellow_or_green(far)))
        add('tile:not compared', None, tile(
            _e('span', d='not_measured+refused'),
            'locales cannot be compared', red_or_green(nc)))
        add('tile:not measured count', None, tile(
            _e('span', p=c + 'not_measured'),
            'locales a machine could not measure',
            red_or_green(counts['not_measured'])))
        add('tile:refused', None, tile(
            _e('span', p=c + 'refused'),
            'locales glibc cannot load on a machine',
            red_or_green(counts['refused'])))
    nv = len(page_nv_called_for(r))
    add('tile:not verified', None, tile(
        _e('span', d='not_verified'),
        'checks this run could not do (see Not verified)',
        yellow_or_green(nv)))
    # Locales added and removed.
    sec = _ADDED
    add('added:machines head', sec, _e('h3', 'On the machines (what each '
                                       'machine measured)'))
    if s11['state'] != 'reported':
        add('added:nd:step11', sec, _nd_box(r, 'step11'))
        cards(sec)
    else:
        for verdict, words, card_after in (
                ('only old', 'Not on the new machine', True),
                ('only new', 'Only on the new machine', False)):
            names = [k for k, v in s11['verdicts'].items()
                     if v['verdict'] == verdict]
            add('added:' + verdict, sec, _e(
                'div', _e('h4', words),
                _e('ul', *[_e('li', p=f'step11/verdicts/{k}/verdict')
                           for k in names], c='names')
                if names else none()))
            if card_after:
                cards(sec)
    add('added:sources head', sec, _e('h3', 'Locale source files between '
                                      'the', _e('span', p='run/word')))
    rm, ru = r['step2']['removed'], r['step2']['rules']
    # Entries of a machine's sources step 2 did not read are in neither
    # list (filter_lc_collate_changes drops them from both): each list
    # said empty says so, and a line under each says how many.
    unread = ru['unread'] if ru['state'] == 'reported' else []
    empty = '(none among the files read)' if unread else '(none)'
    one = len(unread) == 1
    unread_line = _e('p', _e('span', d='unread'), ' '.join((
        'entry' if one else 'entries', "of a machine's locale sources",
        'was' if one else 'were', 'not read, so',
        'it is' if one else 'they are',
        "in neither list: see Sort rule changes in glibc's locale "
        'files.')), c='hint') if unread else None
    gone_head = _e('h4', 'Gone at', _e('span', p='pair/new'))
    if rm['state'] != 'reported':
        add('added:gone', sec, _e('div', gone_head,
                                  _nd_box(r, 'step2/removed')))
    else:
        rows = []
        for i, x in enumerate(rm['rows']):
            q = f'step2/removed/rows#{i}/'
            rows.append(_e('li', _e('span', p=q + 'name'),
                           _e('span', p=q + 'how', c='how'),
                           _e('span', p=q + 'to')
                           if x['how'] == 'renamed' else None))
        add('added:gone', sec, _e(
            'div', gone_head,
            _e('ul', *rows, c='names') if rows else none(empty),
            _e('p', p='step2/removed/source', c='hint'), unread_line))
    new_head = _e('h4', 'New at', _e('span', p='pair/new'))
    if ru['state'] != 'reported':
        add('added:new', sec, _e('div', new_head,
                                 _nd_box(r, 'step2/rules')))
    else:
        rows = []
        for i, x in enumerate(ru['added']['rows']):
            q = f'step2/rules/added/rows#{i}/'
            sp = x['spellings']
            rows.append(_e(
                'li', _e('span', p=q + 'name'),
                _e('span', 'renamed from', _e('span', p=q + 'renamed_from'),
                   c='hint') if x['renamed_from'] != '-' else None,
                _e('span', 'as', *_joined(f'{q}spellings#{j}'
                                          for j in range(len(sp))), c='hint')
                if isinstance(sp, list) else
                _e('span', p=q + 'spellings/state', c='hint')))
        add('added:new', sec, _e(
            'div', new_head,
            _e('ul', *rows, c='names') if rows else none(empty), unread_line,
            _e('p', _e('span', p='run/old_class'),
               p='step2/rules/added/state', c='hint')
            if ru['added']['state'] == 'notice' else None))
    # Locales that sort differently (measured on both machines).
    sec = _CHANGED

    def file_line(words, rule, place, rec):
        # The file every character is in; where it is not reported, the
        # box saying so, in a <div> (a <p> cannot hold it).
        if rec['state'] == 'reported':
            return _e('p', _e('span', words), _e('code', _e('span', d=rule)),
                      c='hint')
        return _e('div', _e('span', words), _nd_box(r, place), c='hint')
    # Each locale step 11 could not measure, each glibc refused, and each
    # unchanged only as far as step 11 measured it, named under the
    # locales whose order changed, groups or none: not known to be
    # unchanged.
    verdicts = s11['verdicts'] if s11['state'] == 'reported' else {}
    unknown = {w: [k for k, v in verdicts.items() if v['verdict'] == w]
               for w in ('unmeasured', 'refused', 'far')}

    def unmeasured_part():
        for w, pid, words, after in (
                ('unmeasured', 'changed:unmeasured', 'Could not be measured,',
                 '. Why is under Not verified.'),
                ('refused', 'changed:refused', 'Refused by glibc,',
                 '. See Locales added and removed.'),
                ('far', 'changed:far',
                 'Unchanged only as far as was measured,', '.')):
            names = []
            for i, k in enumerate(unknown[w]):
                names += ([','] if i else []) + [
                    _e('span', c='loc', p=f'step11/verdicts/{k}/verdict')]
            if names:
                add(pid, sec, _e('p', words + ' so NOT known to be '
                                 'unchanged:', *names, after, c='hint'))
    if s11['state'] != 'reported':
        add('changed:nd:step11', sec, _nd_box(r, 'step11'))
        add('changed:not run hint', sec, _e(
            'p', 'Only the measurements of the two machines show which '
            'locales sort differently: a locale whose rules did not change '
            'can still do it. To measure them, run scripts/locale_order.py '
            '--extract on each server, as the README shows in 1.b, and give '
            'both files to audit.sh with --old-node and --new-node. '
            "The sort rule changes in glibc's "
            'locale files are under their own heading below.', c='hint'))
    elif not s11['findings']['groups']:
        add('changed:none', sec, none(
            '(none among the locales measured)'
            if any(unknown.values()) else '(none)'))
        unmeasured_part()
    else:
        add('changed:hint', sec, _e(
            'p', 'Anything that compares or sorts text in these locales can '
            'give other results after the upgrade, for example indexes '
            '(including exclusion constraints), range partitions, CHECK '
            'constraints, materialized views and generated columns whose '
            'expressions compare text, ORDER BY and keyset pagination; and '
            'rows written after it can break unique and exclusion '
            'constraints and stay that way. Open a group for its '
            'characters.', c='hint'))
        if page_version_tree(r):
            add('changed:version', sec, page_version_tree(r))
        add('changed:yours', sec, page_yours_tree('changed yours'))
        add('changed:characters file', sec, file_line(
            'Every character, other string and pair found:',
            'characters file', 'step11/characters', s11['characters']))
        for i in range(len(s11['findings']['groups'])):
            add(f'grp#{i}', sec, page_group_tree(r, i))
        unmeasured_part()
    # The locales whose character rules changed.
    sec = _CTYPE
    route = page_ctype_route(r)
    if route in ('step11', 'warnings/step11'):
        add(f'ctype:nd:{route}', sec, _nd_box(r, route))
        cards(sec)
    else:
        if route == 'earlier format':
            add('ctype:earlier', sec, _e(
                'div', _e('b', 'NOT COMPARED'), '\u2014',
                _e('span', d='ctype earlier format'), c='nd'))
        drawn_w = page_ctype_drawn(r)
        if drawn_w:
            add('ctype:hint', sec, _e(
                'p', 'upper(), lower(), initcap(), ILIKE, regular expressions '
                'and full-text search can give other results after the '
                'upgrade for text that holds these characters, and so can '
                'indexes, CHECK constraints and generated columns built on '
                'them. Open a group to see what changes.', c='hint'))
        for i, _, _ in drawn_w:
            add(f'ctype#{i}', sec, page_ctype_tree(r, i))
        n = len(out)
        cards(sec)
        m = len(out)
        if (drawn_w or m > n) and page_bytes_same(r):
            add('ctype:bytes', sec, _e(
                'p', 'In a database of one byte per character (LATIN1, LATIN9 '
                'and the like) the character rules did not change: those of '
                'each byte are the same in the',
                _e('span', d='bytes compared'), 'locales compared.',
                c='hint'))
        if (drawn_w or m > n) and page_ctype_left(r) and \
                route == 'compared':
            add('ctype:left', sec, _e(
                'p', "Some locales' character rules or upper(), lower() and "
                'ILIKE were not compared in full: see '
                + ' and '.join(page_ctype_left_at(r)) + '.', c='hint'))
        if route == 'compared' and not drawn_w and m == n:
            add('ctype:none', sec, none(
                '(none among the locales compared)' if page_ctype_left(r)
                else '(none)'))
    # Step 2's rules.
    sec = STEP2_SECTION
    if ru['state'] != 'reported':
        add('s2:nd:step2/rules', sec, _nd_box(r, 'step2/rules'))
    else:
        said = dict(page_rules_trees(r))
        add('s2:totals', sec, said['totals'])
        if 'not compared' in said:
            add('s2:not compared', sec, said['not compared'])
        add('s2:not here', sec, _e(
            'p', flc.CODE_NOT_COMPARED_HERE + '; of the comparison of '
            'the character sets, only its warnings are on this page.',
            c='hint'))
        if s11['state'] == 'not run':
            add('s2:yours', sec, page_yours_tree('step2 yours'))
            if page_version_tree(r):
                add('s2:version', sec, page_version_tree(r))
        if ru['differ']:
            # Reported with the rules (report_data.held).
            add('s2:rules file', sec, _e(
                'p', _e('span', 'Every character of the changed rules:'),
                _e('code', _e('span', d='rules file')), c='hint'))
            add('s2:heads', sec, _e('tr', _e('th', 'locales whose rules '
                                             'differ'),
                                    _e('th', flc.LISTED_WORDS)))
            for i in range(len(ru['differ'])):
                add(f's2:differ#{i}', sec, said[f'differ#{i}'])
        else:
            add('s2:differ none', sec, none(flc.NONE_DIFFER_WORDS))
        if ru['unread']:
            add('s2:unread', sec, said['unread'])
    cards(sec)
    # Other changes the run found.
    sec = _OTHER
    nd = False
    for st in ('step0', 'step1', 'step2', 'step11'):
        if r['warnings'][st]['state'] != 'reported':
            nd = True
            add(f'other:block {st}', sec, _e(
                'div', 'The warnings of', _e('span', _BLOCK_WORDS[st]),
                _nd_box(r, f'warnings/{st}'), c='nd-card'))
    n = len(out)
    cards(sec)
    if not nd and len(out) == n:
        add('other:none', sec, none())
    money = s11['checks']['money'] if measured else {'state': None}
    if money['state'] == 'compared' and not money['changed'] and \
            money['compared'] > 0:
        add('other:money', sec, _e(
            'p', 'Checked, and the same on both machines: the decimals of '
            'the money type, in the',
            _e('span', p='step11/checks/money/compared'),
            'locales that could be read on both.' if money['not_checked']
            else 'locales measured on both.', c='hint'))
    # Not verified.
    sec = _NV
    add('nv:hint', sec, _e('p', 'What this run could not check. None of it '
                           'means \u201cno change\u201d.', c='hint'))
    nv = page_nv_called_for(r)
    for pid, tree in nv or [('nv:none', none())]:
        add(pid, sec, tree)
    # How this was compared.
    sec = _HOW
    c = r['compared']
    if c['state'] != 'reported':
        add('how:nd:compared', sec, _nd_box(r, 'compared'))
    else:
        add('how:machines head', sec, _e('h4', 'Machines'))
        note = c['note']['state']
        if run['machines']['state'] != 'given':
            add('how:nd:run/machines', sec, _nd_box(r, 'run/machines'))
        elif note == 'fallback':
            add('how:nd:compared/note', sec, _e(
                'div', _e('b', p='compared/note/state'),
                "\u2014 a machine's file made both sides read their "
                'upstream tags; why is under Not verified', c='nd'))
        else:
            if note == 'not reported':
                add('how:nd:compared/note', sec,
                    _nd_box(r, 'compared/note'))
            elif not c['machines']:
                add('how:machines none', sec, none())
            for i, x in enumerate(c['machines']):
                q = f'compared/machines#{i}/'
                ch = x['charmaps']['state'] == 'counted'
                runs = page_clean_postgres(r, ('old', 'new')[i])

                def item(words, *kids):
                    return _e('li', _e('span', words), *kids)
                add(f'how:machine#{i}', sec, _e(
                    'div', _e('b', ('old', 'new')[i]), _e(
                        'ul',
                        item('rpm -q glibc:', _e('span', p=q + 'word')),
                        item('locale sources:', _e('span', p=q + 'locales')),
                        item('charmaps:', _e('span', p=q + 'charmaps/count')
                             if ch else _nd_box(r, q + 'charmaps')),
                        item('compared as:', 'its locale sources and '
                             'charmaps on' if ch else 'its locale sources '
                             'on', _e('span', p=q + 'tag'), ', as commit',
                             _e('code', _e('span', p=q + 'commit'))),
                        item('PostgreSQL:', _e(
                            'span', p='step11/checks/postgres_libc/'
                            + ('old', 'new')[i] + '/processes'),
                            'process, running the glibc measured here'
                            if runs == 1 else 'processes, all running the '
                            'glibc measured here') if runs else None,
                        c='plain'), c='side'))
        if c['builds']['state'] == 'rebuilt':
            add('how:builds head', sec, _e('h4', 'Builds rebuilt from their '
                                           'packages'))
            for i in range(len(c['builds']['entries'])):
                q = f'compared/builds/entries#{i}/'
                add(f'how:build#{i}', sec, _e(
                    'li', _e('span', _e('span', p=q + 'build'), ':'),
                    _e('span', p=q + 'tag'), 'with localedata/ and locale/ '
                    'from its source RPM (', _e('span', p=q + 'patches/'
                                                'applied'),
                    'of its', _e('span', p=q + 'patches/of'), 'patches '
                    'change them), as commit',
                    _e('code', _e('span', p=q + 'commit'))))
        la = c['latest']
        if la['state'] == 'reported':
            add('how:latest head', sec, _e('h4', 'latest-elN'))
            for i, x in enumerate(la['resolved']):
                q = f'compared/latest/resolved#{i}/'
                add(f'how:latest#{i}', sec, _e(
                    'li', _e('span', _e('span', p=q + 'name'), '='),
                    _e('span', p=q + 'build'), ', the newest glibc build in',
                    _e('span', p=q + 'folder'),
                    *([', by its metadata of', _e('span', p=q + 'when/utc')]
                      if x['when']['state'] == 'dated' else
                      [', and its metadata gives',
                       _e('b', p=q + 'when/state'), 'this reads'])))
        elif la['state'] == 'not reported':
            add('how:latest head', sec, _e('h4', 'latest-elN'))
            add('how:nd:compared/latest', sec,
                _nd_box(r, 'compared/latest'))
        add('how:tags head', sec, _e('h4', 'Upstream tags'))
        for i, t in enumerate(c['tags']):
            q = f'compared/tags#{i}/'
            add(f'how:tag#{i}', sec, _e(
                'li', _e('span', _e('span', p=q + 'ref'), '='),
                _e('code', _e('span', p=q + 'commit')),
                _e('span', _e('span', p=q + 'detail'), p=q + 'status',
                   c='badge ' + ('ok' if t['status'] == 'good'
                                 else 'warn'))))
        add('how:cv head', sec, _e('h4', 'Collation version PostgreSQL '
                                   'records'))
        cv, q = c['collation_version'], 'compared/collation_version'

        def said(words, place):
            return _e('span', _e('span', words), _e('span', p=place))
        if cv['state'] == 'differ':
            add('how:cv', sec, _e('p', said('old side:', q + '/old'), ';',
                                  said('new side:', q + '/new'), '.'))
        elif cv['state'] == 'same':
            add('how:cv', sec, _e('p', said('both sides:', q + '/version'),
                                  '.'))
        else:
            add('how:nd:' + q, sec, _e(
                'div', _e('b', p=q + '/state'), '\u2014 no glibc version '
                'for', *_joined(f'{q}/sides#{i}'
                                for i in range(len(cv['sides']))), c='nd'))
    cards(sec)
    # Confirm in PostgreSQL.
    sec = _CONFIRM
    if s11['state'] != 'reported':
        add('confirm:nd:step11', sec, _nd_box(r, 'step11'))
        add('confirm:not run hint', sec, _e(
            'p', 'The SQL files that confirm a change are written from the '
            "machines' measurements.", c='hint'))
    else:
        if not s11['sql']['files']:
            add('confirm:files none', sec, none('(no SQL file was written)'))
        else:
            add('confirm:what', sec, _e(
                'p', 'Each SQL file below asks PostgreSQL about changes this '
                'report found, such as which of two strings sorts first, so '
                'that you can confirm them on your own servers. The files '
                'only read. They are in the output folder of this run, beside '
                'this report.'))
            add('confirm:run each', sec, _e(
                'p', _e('b', '1.'), "On each server, run the file of your "
                "database's encoding, unchanged. FILE is its name in the "
                'list below:'))
            add('confirm:psql', sec, _e(
                'pre', 'psql -X -d DATABASE -f FILE > old.out 2>&1 # on the '
                'old server psql -X -d DATABASE -f FILE > new.out 2>&1 # on '
                'the new server'))
            add('confirm:read', sec, _e(
                'p', _e('b', '2.'), 'Bring both outputs together and read '
                'them, with the same FILE, from the folder where you have '
                'pg-glibc-collation-audit:'))
            add('confirm:psql read', sec, _e(
                'pre', 'python3 scripts/confirm_sql.py read FILE old.out '
                'new.out'))
            for i in range(len(s11['sql']['files'])):
                q = f'step11/sql/files#{i}/'
                add(f'confirm:sql#{i}', sec, _e(
                    'li', _e('span', _e('span', p=q + 'encoding'),
                             'database:'),
                    _e('code', _e('span', p=q + 'file')), '\u2014',
                    _e('span', p=q + 'tests'), 'test(s)'))
        for i, g in enumerate(s11['sql']['not_checked']):
            add(f'confirm:not checked#{i}', sec, _e(
                'div', _e('span', _e('b', 'NOT VERIFIED'), 'by these files:'),
                *page_unchecked_kids(f'step11/sql/not_checked#{i}', g),
                c='nd'))
    return out


def page_unchecked_kids(p, g):
    """An entry no SQL file checks, as the page draws it after its
    heading: its names, its reason and what else PostgreSQL calls it."""
    return (_joined(f'{p}/names#{j}' for j in range(len(g['names'])))
            + ['\u2014', _e('span', p=p + '/why')]
            + ([_e('div', 'also, in PostgreSQL:', _e('span', p=p + '/also'),
                   c='hint')] if 'also' in g else []))


# The parts each list or table of the page holds, by kind: a run of parts
# of one container in a row sits in one of it.
PAGE_CONTAINERS = {'s2:heads': ('table', 's2'), 's2:differ#': ('table', 's2'),
                   'how:tag#': ('ul plain', 'tag'),
                   'how:build#': ('ul plain', 'build'),
                   'how:latest#': ('ul plain', 'latest'),
                   'confirm:sql#': ('ul plain', 'sql')}
PAGE_SECTION_ORDER = (_ADDED, _CHANGED, _CTYPE, STEP2_SECTION, _OTHER, _NV,
                      _HOW, _CONFIRM)


def page_frame(parts):
    """The page's elements outside its parts, in order, built from the
    parts this check calls for (parts_called_for), each part as ('part',
    its id) where it starts: the head (its title and its style), the
    page's <main> with the parts above every section, the tiles in their
    <div class="tiles">, the eight sections, each a <details class="sec">
    with its <summary> and <h2> and its <div class="secb"> holding its
    parts, a run of parts of one list or table in one of it
    (PAGE_CONTAINERS)."""
    def el(tag, cls=''):
        return ('<', tag, cls, None, None)
    end = ('>',)
    out = [el('html'), el('head'), el('title'), end, el('style'), end, end,
           el('body'), el('main')]
    top = [pid for pid, sec, _ in parts if sec is None]
    tiles = [pid for pid in top if pid.startswith('tile:')]
    out += [('part', pid) for pid in top if not pid.startswith('tile:')]
    out += [el('div', 'tiles')] + [('part', pid) for pid in tiles] + [end]
    for sec in PAGE_SECTION_ORDER:
        out += [el('details', 'sec'), el('summary'), el('h2'), end, end,
                el('div', 'secb')]
        box = None
        for pid, s, _ in parts:
            if s != sec:
                continue
            want = PAGE_CONTAINERS.get(re.sub(r'#\d+$', '#', pid))
            if want != box:
                if box is not None:
                    out.append(end)
                if want is not None:
                    tag, _, cls = want[0].partition(' ')
                    out.append(el(tag, cls))
                box = want
            out.append(('part', pid))
        if box is not None:
            out.append(end)
        out += [end, end]
    return out + [end, end, end]


def report_page_held(path, r):
    """The summary page `path`, report.<pair>.html, held to the page's data
    `r` (report_data.read; scripts/report_html.py).

    - The page is the parts the data calls for (parts_called_for, each
      marked data-part), each once, in order, in its section (the frame,
      below), with no
      word outside them but a section's <h2>, the <title> and the
      <style>; each part is the tree the data calls for, its
      elements, their classes, its marks and its words in it, and around
      the parts the frame they call for (page_frame), compared element
      by element; every attribute and class is one the page is written
      with (PAGE_ATTRS, PAGE_CLASSES), and the <title> is the tool's name.
    - Every value marked data-p in the body is the value at its place in
      `r`, in the page's spelling: a whole number with thousands
      separators; a state in capitals, but step 11 not run as NOT
      MEASURED; step 2's file C as C.UTF-8; a warning's text without its
      `!!` margin and with the characters file by its name alone; a closed word (data-v) in
      the words this check gives it, but a tag's signature, held by the
      colour of its badge in the list of tags and by the words NOT
      VERIFIED in its entry of Not verified; a name a map is keyed by
      (data-k) with its verdict.
    - Every value marked data-d is worked out again by this check's rule.
    - Each label (data-l) carries the words this check's table gives it
      (data-t), and holds only values of the places that table allows;
      a label whose words are its own first value (a build, a latest-elN,
      a tag, an SQL file) holds one entry's places in the order they are
      said, as does a machine's "compared as"; a latest-elN's whole line
      is held to its entry, its date or NO DATE included, and so are an
      SQL file's (its number of tests) and each entry no SQL file checks
      (its names, reason and "also" line), in Confirm in PostgreSQL and
      in Not verified. So a value under the wrong words, the wrong side
      or in another order is refused.
    - The labels the data calls for are there, as many times as it calls
      for each: when the page was written, every count or step 11's
      state where it is not 'reported', the locales on one machine
      only, step 2's files gone and new, each machine, build, latest-elN,
      tag, SQL file and entry no SQL file checks (in each of its two
      places), those last kinds each entry once and in the data's order,
      the characters file where a group is shown, and step 2's
      characters file where a group of its rules differs. So are the
      sentences the page says whole (data-f), each in this check's
      words, the one at the top the route's; the cards it places outside
      Not verified; and every member of step 2's rows and of step 11's
      list of what it did not do.
    - The Not verified entries are which and in which order the data
      gives; each block not done shows its state in the section the data
      calls for, and its reason once in that section where the data gives
      one (its why, or the sides a collation version is unknown for); the
      lists that hold nothing are the ones marked data-e,
      compared as a set, not by where each sits.
    - Each list that holds nothing says "(none)" ("(no SQL file was
      written)" for the SQL files, step 2's own "Rules differ: none."
      for its rules); step 2's files gone and new say "(none among the
      files read)" where step 2 left entries unread, and how many under
      each list; the locales whose order changed say "(none among the
      locales measured)" where a locale is not known to be unchanged
      (step 11 could not measure it, glibc refused it, or it is unchanged
      only as far as step 11 measured it) and step 11 found no group, and
      name each such locale under the list, groups or none; the locales
      whose character rules changed say "(none among the locales
      compared)" where something of them was not compared
      (page_ctype_left).
    - Each group of locales whose order changed (a part of kind grp#) is
      shown
      once, in step 11's order, in its section, and says, blanks
      collapsed, exactly the words page_group_said rebuilds from that
      group's data; and so does each fold of it, the group and each list
      folded in it, its <summary> what shows with it closed and its own
      body what opening it shows, so no word sits under another fold.
    - Step 2's totals, what their "not compared" counts, each of its
      groups of locales whose rules differ and its entries not read
      (parts of kind s2:) are shown once each, in the
      data's order, in their section, each saying, blanks collapsed,
      exactly the words page_rules_said rebuilds from the data.
    - The eight sections are there, once each, in the page's order, each
      open; step 2's under its own title (STEP2_SECTION), with
      nothing folded inside it but a warning's card. A part's section is
      the one whose <details>
      holds it; each sentence said whole, label and list said empty sits
      in its own (HOME). The page uses only the tags it is written with
      (PAGE_TAGS). Each section is a <details> right in the page's
      <main>; any other <details> is a group or a warning's card right in
      a section's body, or a list folded in a group, and every <summary>
      has words. Step 2's table heads are its first row, of two cells,
      and each of its rows has two cells.
    - No sentence names a step of the run or a heading of the text, but
      why a record a run cut short did not write is missing.
    - Every <details> has one <summary>; a list folded in a group sits in
      the group's own body; no element carries a hidden or a style
      attribute; the page has one <style>, with no attribute, and it is
      PAGE_STYLE, the one reviewed.
    - Each warning's card holds its <summary> with its own title, and its
      own text, and no other element nor word.
      Each warning of class "change" (each text once) is shown once, as
      its card, in the section WARN_HOME gives its kind, any other kind
      under "Other changes the run found", in each section in the order
      the text gives them, but a warning of the character rules the
      LC_CTYPE section draws (CTYPE_DRAWN), which is no card: it is its
      group there, once, in step 11's order, saying exactly the words
      page_ctype_said rebuilds from its data, each fold too. "Other
      changes the run found" also shows the state and
      reason of each warnings block not reported or not run, and says
      "(none)" only where every block was reported and none is there.
    - Each tag, build and latest-elN is shown once, in the data's order.
    - Every other word of the page outside marks, labels' words, data-e,
      data-f, data-part, <title> and <style> is in a section's heading, so a
      sentence the data does not call for is refused; a label whose words
      are its first value says that value and this check's word after it."""
    import html
    import html.parser
    if not os.path.exists(path):
        raise AssertionError(f'{path}: no page')
    with open(path, encoding='utf-8') as f:
        page = f.read()

    def fail(what):
        raise AssertionError(f'{path}: {what}')

    def shown_apart(node):
        """Whether PAGE_STYLE shows NODE's words apart from the words
        around it: a block, a count over its words in a tile, a character
        of a list drawn (flex, with a gap) and each of its pieces."""
        up = node['parent'] or {'a': {}}
        cls = node['a'].get('class', '').split()
        ucls = up['a'].get('class', '').split()
        return (node['tag'] in PART_BLOCKS
                or (node['tag'] == 'b' and 'tile' in ucls)
                or 'ch' in cls or 'ch' in ucls)

    class Page(html.parser.HTMLParser):
        VOID = {'meta', 'br', 'hr', 'img', 'input', 'link'}
        BLOCKS = {'p', 'div', 'h4', 'li', 'ul', 'table', 'tr', 'td', 'th',
                  'summary', 'details'}

        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack, self.marks, self.labels, self.loose = [], [], [], []
            self.fixed, self.empties, self.groups = [], [], []
            self.s2, self.sections, self.cards = [], [], []
            self.styles, self.titles = [], []
            self.section = None
            self.parts, self.outside = [], []
            # The page's elements outside its parts, in order,
            # each part where it starts as ('part', its id).
            self.frame = []

        def handle_starttag(self, tag, attrs):
            if tag not in PAGE_TAGS:
                fail(f'a <{tag}>, which the page is not written with')
            # The tree a browser builds is the one read here: a block
            # inside a <p> closes the <p> first, and a table keeps only
            # its rows, each only its cells.
            up_tag = self.stack[-1]['tag'] if self.stack else None
            if tag in CLOSES_P and any(x['tag'] == 'p' for x in self.stack):
                fail(f'a <{tag}> inside a <p>, which a browser closes '
                     'before it')
            if (up_tag == 'table') != (tag == 'tr') or \
                    (up_tag == 'tr') != (tag in ('td', 'th')):
                fail(f'a <{tag}> inside a <{up_tag}>')
            for k, v in attrs:
                # 24.4-3a-2: the attributes the page is written with, and
                # its classes: a word in a tooltip, or a class that colours
                # a not-done box as a hint, is no word this check reads.
                if k not in PAGE_ATTRS:
                    fail(f'<{tag}> with the attribute {k!r}')
                if k == 'class' and not set((v or '').split()) <= \
                        PAGE_CLASSES:
                    fail(f'<{tag}> with the class {v!r}')
                if k in PAGE_FIXED_ATTRS and (tag, k, v) not in \
                        PAGE_FIXED_ATTRS[k]:
                    fail(f'<{tag} {k}={v!r}>')
            card = next((x for x in reversed(self.stack)
                         if 'data-w' in x['a']), None)
            if card is not None:
                # A warning's card holds its <summary> with its title in
                # it, and its text, nothing else: not a part of the page
                # folded away under it.
                w, at = card['a']['data-w'], dict(attrs)
                up = self.stack[-1]
                if not ((tag == 'summary' and up is card)
                        or (tag == 'span' and up['tag'] == 'summary'
                            and up['parent'] is card
                            and at == {'data-p': w + '/title'})
                        or (tag == 'pre' and up is card
                            and at == {'data-p': w + '/text'})):
                    fail(f'the card of {w} holds a <{tag}> {at}')
            if tag == 'style':
                # Its words read whole: exactly one <style>, no
                # attributes, PAGE_STYLE.
                self.styles.append([attrs, ''])
            if tag in self.VOID:
                return
            a = {k: (v or '') for k, v in attrs}
            # A group of step 11 and a part of step 2's rules are kinds
            # of part (grp#I, s2:...), read also as data-grp and data-s2.
            pid = a.get('data-part')
            if pid is not None:
                if re.fullmatch(r'grp#\d+', pid):
                    a['data-grp'] = pid[4:]
                elif re.fullmatch(r'ctype#\d+', pid):
                    a['data-grp'] = pid
                elif re.fullmatch(r's2:(totals|not compared|unread|'
                                  r'differ#\d+)', pid):
                    a['data-s2'] = pid[3:]
            # Its section: the one whose <details> holds it, not the last
            # heading read, so a part put after a section is not in it.
            home = next((x['sec'] for x in reversed(self.stack)
                         if 'sec' in x), None)
            node = {'tag': tag, 'a': a, 'text': [], 'section': home,
                    'marks': [], 'label': None,
                    'parent': self.stack[-1] if self.stack else None}
            if tag == 'tr':
                # A table's rows in order, and each row's cells.
                t = next((x for x in reversed(self.stack)
                          if x['tag'] == 'table'), None)
                if t is not None:
                    node['row'] = t['rows'] = t.get('rows', 0) + 1
            if tag in ('td', 'th') and self.stack and \
                    self.stack[-1]['tag'] == 'tr':
                self.stack[-1]['cells'] = self.stack[-1].get('cells', 0) + 1
            if 'data-p' in a or 'data-d' in a:
                self.marks.append(node)
                for x in self.stack:
                    if 'data-l' in x['a'] or 'data-w' in x['a']:
                        x['marks'].append(node)
            if 'data-w' in a:
                self.cards.append(node)
            if 'data-l' in a:
                self.labels.append(node)
            if 'data-f' in a:
                self.fixed.append(node)
            if 'data-e' in a:
                self.empties.append(node)
            if 'hidden' in a or 'style' in a:
                # A word the page hides, or styles out of sight, is not
                # said: the page uses neither.
                fail(f'<{tag}> hidden or styled: {sorted(a)}')
            if pid is not None:
                # Each part whole and apart: never inside another.
                if any('pw' in x for x in self.stack):
                    fail(f'the part {pid!r} inside another part')
                node['pw'] = []
                self.parts.append(node)
            if pid is not None:
                node['raw'] = []
            up = next((x for x in reversed(self.stack + [node])
                       if 'pw' in x), None)
            node['part'] = up['a']['data-part'] if up is not None else None
            tok = ('<', tag, ' '.join(sorted(a.get('class', '').split())),
                   a.get('data-p'), a.get('data-d'))
            if pid is not None:
                node['tok'] = [tok]
                self.frame.append(('part', pid))
            elif up is not None:
                up['tok'].append(tok)
            else:
                self.frame.append(tok)
            if up is not None and shown_apart(node):
                # A block's words are apart from the ones before it.
                up['pw'].append(' ')
                up['raw'].append(' ')
            if ('data-p' in a or 'data-d' in a) and up is not None:
                # One placeholder per marked element, at its
                # opening tag, so a value said twice is two.
                up['pw'].append(' {' + a['data-p'] + '} ' if 'data-p' in a
                                else ' {d:' + a['data-d'] + '} ')
                # Where a value starts and ends, so that a value
                # glued to the word beside it is seen.
                up['raw'].append('\x00')
                node['own'] = []
            if 'data-grp' in a:
                node['folds'] = []
                self.groups.append(node)
            if 'data-s2' in a:
                self.s2.append(node)
            if tag == 'details':
                up0 = self.stack[-1] if self.stack else None
                card_in_body = ('data-w' in a and up0 is not None
                                and 'secb' in up0['a'].get('class', '')
                                .split() and up0['parent'] is not None
                                and 'sec' in up0['parent'])
                if home == STEP2_SECTION and not card_in_body:
                    # Step 2's parts are said open, none folded away.
                    fail("a <details> inside step 2's section")
                node['fold'] = {'summary': [], 'body': [], 'heads': 0}
                g = next((x for x in reversed(self.stack + [node])
                          if 'data-grp' in x['a']), None)
                if g is not None:
                    # A list folded in a group sits in the group's own
                    # body: never inside another list folded there, nor
                    # in the group's <summary>.
                    up = next((x for x in reversed(self.stack)
                               if x['tag'] == 'details'), None)
                    if g is not node and (up is not g or any(
                            x['tag'] == 'summary' for x in
                            self.stack[self.stack.index(g) + 1:])):
                        fail(f'a <details> of group {g["a"]["data-grp"]} '
                             'outside its own body')
                    g['folds'].append(node['fold'])
                    if g is not node:
                        node['in group'] = True
            if tag == 'summary':
                if not self.stack or self.stack[-1]['tag'] != 'details':
                    fail('a <summary> outside a <details>')
                self.stack[-1]['fold']['heads'] += 1
            if tag in self.BLOCKS:
                # Inside a group, a block's words are apart from the ones
                # before it, as the reader sees them.
                self.said(' ', node)
                for x in self.stack:
                    if 'data-s2' in x['a']:
                        x['text'].append(' ')
            if 'data-t' in a:
                owner = next((x for x in reversed(self.stack)
                              if 'data-l' in x['a']), None)
                if owner is None or owner['label'] is not None:
                    fail(f'words {tag} outside a label or twice in one')
                owner['label'] = node
            self.stack.append(node)
            if tag == 'h2':
                self.section = ''

        def handle_endtag(self, tag):
            if tag in self.VOID:
                return
            if not self.stack or self.stack[-1]['tag'] != tag:
                fail(f'</{tag}> closes nothing open')
            node = self.stack.pop()
            owner = next((x for x in reversed(self.stack + [node])
                          if 'tok' in x), None)
            (owner['tok'] if owner is not None else self.frame).append(
                ('>',))
            up = next((x for x in reversed(self.stack + [node])
                       if 'raw' in x), None)
            if up is not None:
                if 'own' in node:
                    up['raw'].append('\x01')
                if shown_apart(node):
                    up['raw'].append(' ')
            if 'raw' in node:
                glued = re.search(r'(.{0,20}[^\W_])\x00|\x01([^\W_].{0,20})',
                                  ''.join(node['raw']), re.S)
                if glued:
                    fail(f'part {node["a"]["data-part"]!r}: a value touches '
                         'the word beside it: '
                         + repr(glued.group(0).replace(chr(0), '<')
                                .replace(chr(1), '>')))
            if tag == 'h2':
                self.sections.append(self.section)
                sec = next((x for x in reversed(self.stack)
                            if x['tag'] == 'details'), None)
                # A section is a <details> right in the page's <main>,
                # with one heading: never inside another, which closing
                # would hide it with.
                if sec is None or 'sec' in sec or \
                        sec['parent'] is None or \
                        sec['parent']['tag'] != 'main':
                    fail(f'the section {self.section!r} is not a <details> '
                         'of its own right in the page')
                sec['sec'] = self.section
                if 'open' not in sec['a']:
                    # A section closed keeps its NOT RUN, its NOT VERIFIED
                    # or its "(none)" from a reader until clicked.
                    fail(f'the section {self.section!r} is not open')
            if tag == 'summary':
                if not ''.join(node['text']).strip():
                    fail('a <summary> with no words to open it by')
            if tag == 'tr':
                if node['a'].get('data-f') == 'step2 heads' and (
                        node.get('row') != 1 or node.get('cells') != 2):
                    fail("step 2's table heads are not its first row of "
                         'two cells')
                if node['a'].get('data-s2', '').startswith('differ#') and \
                        node.get('cells') != 2:
                    fail(f"step 2's row {node['a']['data-s2']} has "
                         f"{node.get('cells')} cells, not its names and "
                         'its characters')
            if tag == 'details':
                if node['fold']['heads'] != 1:
                    # Folded with no words to open it by, or with two.
                    fail(f'a <details> with {node["fold"]["heads"]} '
                         '<summary>')
                # The folds the page is written with: a section, a group
                # or a warning's card right in a section's body, a list
                # folded in a group. Any other could fold away what a
                # reader must see (Not verified's list, a banner).
                up = node['parent']
                in_body = (up is not None and up['tag'] == 'div'
                           and 'secb' in up['a'].get('class', '').split()
                           and up['parent'] is not None
                           and 'sec' in up['parent'])
                if not ('sec' in node or node.get('in group')
                        or (in_body and ('data-grp' in node['a']
                                         or 'data-w' in node['a']))):
                    fail('a <details> that is no section, group, warning '
                         'card or list folded in a group')

        def said(self, d, starting=None):
            """D inside a group: to the group's words, and to the fold it
            is under, its summary or its own body."""
            stack = self.stack + ([starting] if starting else [])
            for x in self.stack:
                if 'data-grp' in x['a']:
                    x['text'].append(d)
            k = next((i for i in range(len(stack) - 1, -1, -1)
                      if stack[i]['tag'] == 'details'), None)
            if k is None or not any('data-grp' in x['a']
                                    for x in stack[:k + 1]):
                return
            part = ('summary' if any(x['tag'] == 'summary'
                                     for x in stack[k + 1:]) else 'body')
            stack[k]['fold'][part].append(d)

        def handle_data(self, d):
            # 24.4-3a-2: every word in one part, a value as {its place}.
            pi = next((i for i in range(len(self.stack) - 1, -1, -1)
                       if 'pw' in self.stack[i]), None)
            if pi is None:
                if d.strip() and not any(x['tag'] in ('h2', 'title',
                                                      'style')
                                         for x in self.stack):
                    self.outside.append(d.strip())
            else:
                # A value's words are its placeholder, put at its opening
                # tag; every other word is said as it is.
                mk = next((x for x in reversed(self.stack[pi:])
                           if 'own' in x), None)
                if mk is None:
                    self.stack[pi]['pw'].append(d)
                    self.stack[pi]['tok'].append(('t', d))
                else:
                    mk['own'].append(d)
                self.stack[pi]['raw'].append(d)
            if self.stack and self.stack[-1]['tag'] == 'title':
                self.titles.append(d)
            if self.stack and self.stack[-1]['tag'] == 'h2':
                self.section += d
            if self.stack and self.stack[-1]['tag'] == 'style':
                self.styles[-1][1] += d
            card = next((x for x in reversed(self.stack)
                         if 'data-w' in x['a']), None)
            if card is not None and d.strip():
                w = card['a']['data-w']
                if self.stack[-1]['a'].get('data-p') not in (
                        w + '/title', w + '/text'):
                    fail(f'the card of {w} holds the words {d.strip()!r}')
            for x in self.stack:
                if 'data-grp' not in x['a']:
                    x['text'].append(d)
            self.said(d)
            held = any(('data-p' in x['a'] or 'data-d' in x['a']
                        or 'data-e' in x['a'] or 'data-f' in x['a']
                        or 'data-t' in x['a'] or 'data-grp' in x['a']
                        or 'data-s2' in x['a'] or 'data-part' in x['a']
                        or x['tag'] in ('style', 'title'))
                       for x in self.stack)
            if not held:
                self.loose.append(d)

    p = Page()
    p.feed(page)
    p.close()
    if p.stack:
        fail(f'{p.stack[-1]["tag"]} never closed')
    # No sentence sends a reader to a step of the run or to a heading of
    # the text, which the page has none of; but why a record a run cut
    # short did not write, 'not reported', is missing.
    def but_cut_short(m):
        return '' if _place_value(r, html.unescape(m[2])).get(
            'state') == 'not reported' else m[0]
    said = html.unescape(re.sub(r'<[^>]+>', ' ', re.sub(
        r'<(\w+) data-p="([^"]*)/why(?:#\d+)?">.*?</\1>', but_cut_short,
        re.sub(r'<style>.*?</style>', '', page, flags=re.S), flags=re.S)))
    named = re.search(r"\b[Ss]teps?\s+\d+|Tag\s+provenance|What\s+was\s+"
                      r'compared|in\s+the\s+summary|the\s+run\s+prints',
                      said)
    if named:
        fail('a part of the text, not of the page: '
             + repr(said[max(0, named.start() - 60):named.end() + 40]))
    # Every section, once, in its order: "under their own heading below"
    # says where step 2's is.
    order = ['Locales added and removed', _CHANGED, _CTYPE,
             STEP2_SECTION, _OTHER, 'Not verified', 'How this was compared',
             'Confirm in PostgreSQL']
    if p.sections != order:
        fail(f'sections {p.sections}, not {order}')
    # The tab's title, in this check's words: the tool's name.
    if ''.join(p.titles) != 'pg-glibc-collation-audit report' or \
            page.count('<title>') != 1:
        fail(f'the title {"".join(p.titles)!r}')
    # The styles: none that can keep a word out of sight.
    if len(p.styles) != 1:
        fail(f'{len(p.styles)} <style> elements')
    if p.styles[0][0] or p.styles[0][1] != PAGE_STYLE:
        fail('the <style> is not the one reviewed (PAGE_STYLE), or has '
             f'attributes: {p.styles[0][0]}')
    # The page's only words in no part, mark, title or style are its
    # sections' headings, so that no sentence the data does not call for (a
    # count, "none", "sorts as before") reaches the page unseen.
    for d in p.loose:
        d = re.sub(r'\s+', ' ', d).strip()
        if d and d not in order:
            fail(f'words outside any mark this check does not know: {d!r}')

    def text(node):
        return ''.join(node['text'])

    for kind, nodes in (('data-f', p.fixed), ('data-l', p.labels),
                        ('data-e', p.empties)):
        for n in nodes:
            k = n['a'][kind]
            if k not in HOME[kind] or n['section'] != HOME[kind][k]:
                fail(f'{kind} {k!r} in {n["section"]!r}, not in '
                     f'{HOME[kind].get(k, "a section this check knows")!r}')

    def at(place):
        v = r
        for part in place.split('/'):
            key, _, idx = part.partition('#')
            if key:
                if not isinstance(v, dict) or key not in v:
                    fail(f'no {place} in the data')
                v = v[key]
            if idx:
                if not isinstance(v, list) or int(idx) >= len(v):
                    fail(f'no {place} in the data')
                v = v[int(idx)]
        return v

    def spelt(v):
        return (f'{v:,}' if isinstance(v, int) and not isinstance(v, bool)
                else str(v))

    def body(t):
        # The characters file by its name: the page sits beside it.
        name = 'measured_order_characters.' + r['pair']['slug'] + '.tsv'
        t = re.split(r'(\bis in:?\s+)', t)
        t = ''.join(x[x.index('/' + name) + 1:]
                    if i and i % 2 == 0 and '/' + name in x else x
                    for i, x in enumerate(t))
        lines = t.split('\n')
        return '\n'.join([lines[0][3:]] + [ln[3:] if ln.startswith('   ')
                                           else ln for ln in lines[1:]])

    run = r['run']
    notice = ('The old side is an upstream ' + run['old_class'] + ': a file '
              'it does not have does not prove the locale was absent on the '
              'old system (see Not verified).')
    sources = {
        'machine sources': "Each machine's locale files are its own locale "
                           'sources as its file holds them, checked against '
                           'no package.',
        'build packages': "Each build's locale files are the ones its "
                          'glibc-locale-source package installs, checked '
                          'one by one.',
        'old side is a tag': 'The old side is an upstream '
                             + run['old_class'] + ', so what the old distro '
                             'adds to it is NOT CHECKED: a file only that '
                             'distro ships, and the new side does not, is '
                             'not listed. Name the old side as a build to '
                             'check it.',
        'new side is a tag': 'The new side is an upstream '
                             + run['new_class'] + ', so what the new distro '
                             'adds to it or drops is NOT CHECKED: a file '
                             'listed here may still ship there, and one it '
                             'drops is not listed. Name the new side as a '
                             'build to check it.',
        'tags': 'The ' + run['word'] + ' cannot show what your distro adds '
                'or drops: NOT '
                "CHECKED. Pass --old-node and --new-node, each machine's "
                'file, to check it.',
        "tags, because of a machine's file": 'The ' + run['word']
                                             + ' cannot show what your '
                                             'distro adds or drops: NOT '
                                             "CHECKED. A machine's file made "
                                             'both sides read their tags; why '
                                             'is under Not verified.'}
    for m in p.marks:
        a, t = m['a'], text(m)
        if 'data-p' not in a:
            continue
        place = a['data-p']
        if 'data-k' in a:          # a name a map is keyed by, and its value
            key = place[len(a['data-k']) + 1:].split('/')[0]
            if t != key or at(place) != a.get('data-v'):
                fail(f'{place} shows {t!r} as {a.get("data-v")!r}')
            continue
        v = at(place)
        if 'data-v' in a:
            if v != a['data-v']:
                fail(f'{place} is {v!r}, the page says {a["data-v"]!r}')
            if place.endswith('/status'):
                if ('ok' in a.get('class', '').split()) != (v == 'good'):
                    fail(f'{place} {v!r} shown as {a.get("class")!r}')
                # Its own words, besides the detail it holds:
                # NOT VERIFIED in its entry of Not verified, none in the
                # list of tags (its badge's colour and detail say it).
                own = re.sub(r'\s+', ' ', ''.join(m.get('own', []))).strip()
                want = ('NOT VERIFIED' if (m.get('part') or '').startswith(
                    'nv:nd:compared/tags#') else '')
                if own != want or (want and v == 'good'):
                    fail(f'{place} {v!r} says {own!r}')
                continue
            words = (sources.get(v) if place == 'step2/removed/source'
                     else notice if place == 'step2/rules/added/state'
                     else {'renamed': 'renamed to',
                           'in the C.UTF-8 notice':
                               'C.UTF-8: see Not verified',
                           'unmeasured': 'NOT MEASURED'}.get(v, v))
            if t != words:
                fail(f'{place} {v!r} shown as {t!r}')
            continue
        if (place, v) == ('step11/state', 'not run'):
            # Only the machines' files not given: nothing failed.
            want = 'NOT MEASURED'
        elif place.endswith('/state'):
            want = v.upper()
        elif place.endswith('/text'):
            want = body(v)
        elif 'data-as' in a:
            if (v, a['data-as']) != ('C', 'C.UTF-8'):
                fail(f'{place} {v!r} shown as {a["data-as"]!r}')
            want = 'C.UTF-8'
        else:
            want = spelt(v)
        if t != want:
            fail(f'{place} shows {t!r}, the data holds {want!r}')

    def shown(place, section=False):
        return [m for m in p.marks if m['a'].get('data-p') == place
                and (section is False or m['section'] == section)]

    # The labels: the words this check gives each, the places it holds.
    new_at = r['pair']['new']
    words = {
        'generated': ('Generated:', r'd:generated$'),
        'not measured': ('how many locales sort differently, are gone or '
                         'new:', r'step11/(state|why.*)$'),
        'changed': ('locales sort differently', r'step11/counts/changed$'),
        'tile only old': ('locales gone on the new machine',
                          r'step11/counts/only_old$'),
        'tile only new': ('locales new on the new machine',
                          r'step11/counts/only_new$'),
        'unchanged': ('locales sort the same', r'step11/counts/unchanged$'),
        'far': ('of those, not fully confirmed',
                r'step11/counts/unchanged_as_far_as_measured$'),
        'not compared': ('locales cannot be compared',
                         r'd:not_measured\+refused$'),
        'not measured count': ('locales a machine could not measure',
                               r'step11/counts/not_measured$'),
        'refused': ('locales glibc cannot load on a machine',
                    r'step11/counts/refused$'),
        'not verified': ('checks this run could not do (see Not verified)',
                         r'd:not_verified$'),
        'gone': ('Gone at ' + new_at,
                 r'pair/new$|step2/removed/(state|why|source|rows#)'
                 r'|d:unread$'),
        'new': ('New at ' + new_at,
                r'pair/new$|run/old_class$|step2/rules/(state|why|added/)'
                r'|d:unread$'),
        'machine old': ('old', r'compared/machines#0/|step11/checks/'
                               r'postgres_libc/old/processes$'),
        'machine new': ('new', r'compared/machines#1/|step11/checks/'
                               r'postgres_libc/new/processes$'),
        'word': ('rpm -q glibc:', r'compared/machines#\d+/word$'),
        'locales': ('locale sources:', r'compared/machines#\d+/locales$'),
        'charmaps': ('charmaps:', r'compared/machines#\d+/charmaps/'),
        'commit': ('compared as:', r'compared/machines#\d+/(tag|commit)$'),
        'postgres runs': ('PostgreSQL:', r'step11/checks/postgres_libc/'
                                         r'(old|new)/processes$'),
        'build': (None, r'compared/builds/entries#(\d+)/'),
        'latest': (None, r'compared/latest/resolved#(\d+)/'),
        'tag': (None, r'compared/tags#(\d+)/'),
        'sql': (None, r'step11/sql/files#(\d+)/'),
        'not checked': ('NOT VERIFIED by these files:',
                        r'step11/sql/not_checked#(\d+)/'),
        'nv not checked': ('NOT VERIFIED in PostgreSQL: no SQL file checks',
                           r'step11/sql/not_checked#(\d+)/'),
        'characters file': ('Every character, other string and pair found:',
                            r'd:characters file$|step11/characters/'
                            r'(state|why)$'),
        'rules file': ('Every character of the changed rules:',
                       r'd:rules file$'),
        'cv old': ('old side:', r'compared/collation_version/old$'),
        'cv new': ('new side:', r'compared/collation_version/new$'),
        'cv same': ('both sides:', r'compared/collation_version/version$'),
        'measured old': ('Old machine measured:',
                         r'step11/counts/machines/old/'),
        'measured new': ('new machine measured:',
                         r'step11/counts/machines/new/'),
    }
    def entry(key, i):
        """The places of one entry's label, in the order it says them."""
        if key == 'latest':
            x = r['compared']['latest']['resolved'][int(i)]
            return ['name', 'build', 'folder',
                    'when/utc' if x['when']['state'] == 'dated'
                    else 'when/state']
        return {'build': ['build', 'tag', 'patches/applied', 'patches/of',
                          'commit'],
                'tag': ['ref', 'commit', 'status', 'detail'],
                'sql': ['encoding', 'file', 'tests']}[key]

    lists = {'only old': 'Not on the new machine',
             'only new': 'Only on the new machine'}
    seen = {}
    # Which entry each SQL file's and each unchecked entry's label shows,
    # in page order: each once, in the data's order (shown_order below).
    shown_order = {'sql': [], 'not checked': [], 'nv not checked': [],
                   'tag': [], 'build': [], 'latest': []}
    for lab in p.labels:
        key = lab['a']['data-l']
        if lab['label'] is None:
            fail(f'label {key!r} without its words')
        said = text(lab['label'])
        places = [m['a'].get('data-p') or 'd:' + m['a']['data-d']
                  for m in lab['marks']]
        if key in lists:
            if said != lists[key] or any(
                    m['a'].get('data-v', key) != key for m in lab['marks']):
                fail(f'label {key!r} says {said!r} over {places}')
            seen[key] = seen.get(key, 0) + 1
            continue
        if key not in words:
            fail(f'a label this check does not know: {key!r}')
        want, rx = words[key]
        if want is None:       # its words are its first value: one entry
            idx = {re.match(rx, x).group(1) for x in places
                   if re.match(rx, x)}
            if len(idx) != 1 or not all(re.match(rx, x) for x in places):
                fail(f'label {key!r} holds {places}')
            i = idx.pop()
            if key in shown_order:
                shown_order[key].append(int(i))
            if key == 'latest':
                x = r['compared']['latest']['resolved'][int(i)]
                whole = (f'{x["name"]} = {x["build"]}, the newest glibc build '
                         f'in {x["folder"]}' + (
                             f', by its metadata of {x["when"]["utc"]}'
                             if x['when']['state'] == 'dated' else
                             ', and its metadata gives NO DATE this reads'))
                if re.sub(r'\s+', ' ', text(lab)).strip() != whole:
                    fail(f'latest-elN said {text(lab)!r}, not {whole!r}')
            first = text(lab['marks'][0]) if lab['marks'] else ''
            if said != first + {'build': ':', 'latest': ' =', 'tag': ' =',
                                'sql': ' database:'}[key]:
                fail(f'label {key!r} says {said!r}')
            if [x[re.match(rx, x).end():] for x in places] != entry(key, i):
                fail(f'label {key!r} holds {places}, not in the order '
                     f'{entry(key, i)}')
            if key == 'sql':
                x = r['step11']['sql']['files'][int(i)]
                whole = (f'{x["encoding"]} database: {x["file"]} \u2014 '
                         f'{x["tests"]:,} test(s)')
                if re.sub(r'\s+', ' ', text(lab)).strip() != whole:
                    fail(f'SQL file said {text(lab)!r}, not {whole!r}')
        else:
            if said != want:
                fail(f'label {key!r} says {said!r}, not {want!r}')
            bad = [x for x in places if not re.match(rx, x)]
            if bad:
                fail(f'label {key!r} holds {bad}')
            if key == 'commit' and [x.rsplit('/', 1)[1] for x in places] != [
                    'tag', 'commit']:
                fail(f'label {key!r} holds {places}')
            if key in ('not checked', 'nv not checked'):
                # One entry, whole, in its order: its names, its reason
                # and what else PostgreSQL calls it, where it says.
                i = re.match(rx, places[0]).group(1) if places else None
                shown_order[key].append(None if i is None else int(i))
                g = (r['step11']['sql']['not_checked'][int(i)]
                     if i is not None else None)
                p0 = f'step11/sql/not_checked#{i}/'
                if g is None or places != (
                        [p0 + f'names#{j}' for j in range(len(g['names']))]
                        + [p0 + 'why']
                        + ([p0 + 'also'] if 'also' in g else [])):
                    fail(f'label {key!r} holds {places}')
                whole = (want + ' '
                         + ', '.join(g['names']) + ' \u2014 ' + g['why']
                         # its own line (a div), joined with no blank
                         + ('also, in PostgreSQL: ' + g['also']
                            if 'also' in g else ''))
                if re.sub(r'\s+', ' ', text(lab)).strip() != whole:
                    fail(f'not checked said {text(lab)!r}, not {whole!r}')
        if key == 'not verified' and [m['a'].get('data-d') for m in
                                      lab['marks']] != ['not_verified']:
            fail('the count of what was not verified is not under its words')
        seen[key] = seen.get(key, 0) + 1

    # What the page works out, by this check's own rules.
    s11 = r['step11']
    counts = s11.get('counts', {})
    texts, nc = set(), []
    for st in ('step0', 'step1', 'step2', 'step11'):
        if r['warnings'][st]['state'] == 'not reported':
            nc.append(f'warnings/{st}')
    if s11['state'] != 'reported':
        nc.append('step11')
    for st in ('step0', 'step1', 'step2', 'step11'):
        for i, w in enumerate(r['warnings'][st].get('items', [])):
            if w['text'] in texts:
                continue
            texts.add(w['text'])
            if w['class'] == 'not checked':
                nc.append(f'warnings/{st}/items#{i}')
    if s11['state'] == 'reported':
        nc += [f'step11/sql/not_checked#{i}'
               for i in range(len(s11['sql']['not_checked']))]
    nv_parts = page_nv_called_for(r)
    rules = {'not_verified': len(nv_parts),
             'unread': len(r['step2']['rules'].get('unread', [])),
             'characters file': 'measured_order_characters.'
                                + r['pair']['slug'] + '.tsv',
             'rules file': 'step2_rules_characters.' + r['pair']['slug']
                           + '.tsv'}
    if r['step2']['rules']['state'] == 'reported':
        rules['rules changed'] = sum(
            len(d['names']) for d in r['step2']['rules']['differ'])
        rules['rules left'] = page_rules_left(r)
    if s11['state'] == 'reported':
        rules['bytes compared'] = page_bytes_same(r)
    early = page_ctype_route(r) == 'earlier format'
    if early:
        rules['ctype earlier format'] = next(
            w['title'] for w in r['warnings']['step11']['items']
            if w['kind'] == 'ctype_earlier_format')
    measured = s11['state'] == 'reported'
    if measured:
        rules['not_measured+refused'] = (counts['not_measured']
                                         + counts['refused'])
    for m in p.marks:
        rule = m['a'].get('data-d')
        if rule == 'generated':
            if not re.fullmatch(r'\d{4}-\d\d-\d\d \d\d:\d\d '
                                r'\(UTC[+-]\d\d:\d\d\)', text(m)):
                fail(f'generated shows {text(m)!r}')
            continue
        if rule is not None and (rule not in rules
                                 or text(m) != spelt(rules[rule])):
            fail(f'{rule} shows {text(m)!r}, worked out {rules.get(rule)!r}')

    # The labels the data calls for, once each.
    need = ['generated', 'not verified', 'gone', 'new']
    if measured:
        need += ['changed', 'tile only old', 'tile only new', 'unchanged',
                 'far', 'not compared', 'not measured count', 'refused',
                 'measured old', 'measured new']
    else:
        need.append('not measured')
    if s11['state'] == 'reported':
        need += ['only old', 'only new']
    c = r['compared']
    if c['state'] == 'reported':
        if run['machines']['state'] == 'given' and \
                c['note']['state'] != 'fallback':
            for i, _ in enumerate(c['machines']):
                need += ['machine ' + ('old', 'new')[i], 'word', 'locales',
                         'charmaps', 'commit']
                if page_clean_postgres(r, ('old', 'new')[i]):
                    need.append('postgres runs')
        need += ['tag'] * len(c['tags'])
        need += ['build'] * len(c['builds'].get('entries', []))
        if c['latest']['state'] == 'reported':
            need += ['latest'] * len(c['latest']['resolved'])
        need += {'differ': ['cv old', 'cv new'], 'same': ['cv same'],
                 'unknown': []}[c['collation_version']['state']]
    if s11['state'] == 'reported':
        need += ['sql'] * len(s11['sql']['files'])
        need += ['not checked'] * len(s11['sql']['not_checked'])
        need += ['nv not checked'] * len(s11['sql']['not_checked'])
    groups = (s11['findings']['groups'] if s11['state'] == 'reported'
              else [])
    if groups:
        need.append('characters file')
    if r['step2']['rules']['state'] == 'reported' and \
            r['step2']['rules']['differ']:
        need.append('rules file')
    want = {}
    for k in need:
        want[k] = want.get(k, 0) + 1
    if seen != want:
        fail(f'labels {sorted(seen.items())}, the data calls for '
             f'{sorted(want.items())}')
    # A count of labels is not which entries they show: one file or group
    # shown twice and another left out keeps the count.
    c_ok = r['compared']['state'] == 'reported'
    for key, entries in (
            ('tag', r['compared'].get('tags', []) if c_ok else []),
            ('build', r['compared'].get('builds', {}).get('entries', [])
             if c_ok else []),
            ('latest', r['compared'].get('latest', {}).get('resolved', [])
             if c_ok else [])):
        if shown_order[key] != list(range(len(entries))):
            fail(f'label {key!r} shows the entries {shown_order[key]}, the '
                 f'data gives {len(entries)} in order')
    for key, entries in (('sql', s11.get('sql', {}).get('files', [])),
                         ('not checked',
                          s11.get('sql', {}).get('not_checked', [])),
                         ('nv not checked',
                          s11.get('sql', {}).get('not_checked', []))):
        if shown_order[key] != list(range(len(entries) if s11['state'] ==
                                          'reported' else 0)):
            fail(f'label {key!r} shows the entries {shown_order[key]}, the '
                 f'data gives {len(entries)} in order')
    if s11['state'] == 'reported':
        for verdict in ('only old', 'only new'):
            names = [k for k, v in s11['verdicts'].items()
                     if v['verdict'] == verdict]
            got = [text(m) for m in p.marks
                   if m['a'].get('data-k') == 'step11/verdicts'
                   and m['a'].get('data-v') == verdict]
            if got != names:
                fail(f'{verdict} shows {got}, the data gives {names}')

    # The groups of locales whose order changed: each once, in step 11's
    # order, in their section, each said whole.
    order_groups = [n for n in p.groups
                    if not n['a']['data-grp'].startswith('ctype#')]
    got = [int(n['a']['data-grp']) for n in order_groups]
    if got != list(range(len(groups))):
        fail(f'groups shown {got}, the data gives {len(groups)} in order')
    for n in order_groups:
        if n['section'] != _CHANGED:
            fail(f'group {n["a"]["data-grp"]} shown under {n["section"]!r}')
        said = re.sub(r'\s+', ' ', text(n)).strip()
        want, folds = page_group_said(r, int(n['a']['data-grp']))
        if said != want:
            fail(f'group {n["a"]["data-grp"]} said {said!r}, not {want!r}')
        # What shows with the group, or a list folded in it, closed, and
        # what opening each shows: no word under another fold.
        got = [tuple(re.sub(r'\s+', ' ', ''.join(x[k])).strip()
                     for k in ('summary', 'body')) for x in n['folds']]
        if got != folds:
            fail(f'group {n["a"]["data-grp"]} folds {got!r}, not {folds!r}')

    # The groups of character rules step 11 drew: each once, in step 11's
    # order, in their section, each said whole, and each fold of it.
    drawn_w = page_ctype_drawn(r)
    got = [n['a']['data-grp'] for n in p.groups
           if n['a']['data-grp'].startswith('ctype#')]
    if got != [f'ctype#{i}' for i, _, _ in drawn_w]:
        fail(f'groups of character rules shown {got}, the data gives '
             f'{[i for i, _, _ in drawn_w]}')
    for n in p.groups:
        g = n['a']['data-grp']
        if not g.startswith('ctype#'):
            continue
        if n['section'] != _CTYPE:
            fail(f'group {g} shown under {n["section"]!r}')
        want, folds = page_ctype_said(r, int(g[len('ctype#'):]))
        said = re.sub(r'\s+', ' ', text(n)).strip()
        if said != want:
            fail(f'group {g} said {said!r}, not {want!r}')
        got_f = [tuple(re.sub(r'\s+', ' ', ''.join(x[k])).strip()
                       for k in ('summary', 'body')) for x in n['folds']]
        if got_f != folds:
            fail(f'group {g} folds {got_f!r}, not {folds!r}')

    # Step 2's rules: each part once, in the data's order, in its
    # section, said whole.
    want_s2 = page_rules_said(r)
    got = [n['a']['data-s2'] for n in p.s2]
    if got != [k for k, _ in want_s2]:
        fail(f"step 2's parts shown {got}, the data gives "
             f"{[k for k, _ in want_s2]}")
    for n, (k, w) in zip(p.s2, want_s2):
        if n['section'] != STEP2_SECTION:
            fail(f'step 2 {k} shown under {n["section"]!r}')
        said = re.sub(r'\s+', ' ', text(n)).strip()
        if said != w:
            fail(f'step 2 {k} said {said!r}, not {w!r}')

    # Fixed sentences, and each value whose data calls for it.
    fixed = sorted(re.findall(r'data-f="([^"]*)"', page))
    other_f = ['other ' + st for st in ('step0', 'step1', 'step2', 'step11')
               if r['warnings'][st]['state'] != 'reported']
    sub = ('sub measured' if measured else 'sub unreported'
           if run['machines']['state'] == 'given' else 'sub sources')
    want_f = sorted(['disc', 'nv', sub]
                    + (['step2 not here']
                       if r['step2']['rules']['state'] == 'reported'
                       else [])
                    + (['step2 heads']
                       if r['step2']['rules']['state'] == 'reported'
                       and r['step2']['rules']['differ'] else [])
                    + (['nothing'] if run['nothing_compared'] != 'none'
                       else [])
                    + (['nd-list'] if s11['state'] != 'reported'
                       and s11.get('not_done') else [])
                    + (['changed not run'] if s11['state'] != 'reported'
                       else [])
                    + (['changed', 'changed yours'] if groups else [])
                    + (['step2 yours'] if s11['state'] == 'not run'
                       and r['step2']['rules']['state'] == 'reported'
                       else [])
                    + (['ctype'] if drawn_w else [])
                    + (['ctype left'] if page_ctype_left(r)
                       and page_ctype_route(r) == 'compared' and (
                        drawn_w or any(s == _CTYPE
                                       for _, s in want_w_of(r))) else [])
                    + (['psql', 'psql read'] if s11['state'] == 'reported'
                       and s11['sql']['files'] else [])
                    + ['block ' + st for st in ('step0', 'step1', 'step2',
                                                'step11')
                       if r['warnings'][st]['state'] == 'not reported']
                    + other_f)
    if fixed != want_f:
        fail(f'fixed sentences {fixed}, the data calls for {want_f}')
    said_f = {
        'disc': 'This report is a complement to testing on your own '
                'servers, not a guarantee. What it could not verify is '
                'listed under \u201cNot verified\u201d.',
        'nv': 'What this run could not check. None of it means \u201cno '
              'change\u201d.',
        'nothing': 'Nothing was compared',
        'nd-list': 'So none of these was checked:',
        'psql': 'psql -X -d DATABASE -f FILE > old.out 2>&1 # on the old '
                'server psql -X -d DATABASE -f FILE > new.out 2>&1 # on the '
                'new server',
        'block step0': "the machines' files", 'block step1': 'the two sides',
        'block step2': 'the comparison of the sort rules',
        'block step11': 'the measured order',
        'other step0': "the machines' files", 'other step1': 'the two sides',
        'other step2': 'the comparison of the sort rules',
        'other step11': 'the measured order',
        'changed not run': 'Only the measurements of the two machines show '
                           'which locales sort differently: a locale whose '
                           'rules did not change can still do it. To measure '
                           'them, run scripts/locale_order.py --extract on '
                           'each server, as the README shows in 1.b, and '
                           'give both files to audit.sh with --old-node and '
                           '--new-node. The sort rule '
                           "changes in glibc's locale files are under their "
                           'own heading below.',
        'step2 not here': __import__('filter_lc_collate_changes')
                          .CODE_NOT_COMPARED_HERE + '; of the '
                          'comparison of the character sets, only its '
                          'warnings are on this page.',
        'step2 heads': 'locales whose rules differ characters in the '
                       'changed rules',
        'changed': 'Anything that compares or sorts text in these '
                   'locales can give other results after the upgrade, for '
                   'example indexes (including exclusion constraints), range '
                   'partitions, CHECK constraints, materialized views and '
                   'generated columns whose expressions compare text, ORDER '
                   'BY and keyset pagination; and rows written after it can '
                   'break unique and exclusion constraints and stay that '
                   'way. Open a group for its characters.',
        'sub unreported': "The two machines' files were given; what they "
                          'measured is not reported (see below).',
        'ctype left': "Some locales' character rules or upper(), lower() "
                      'and ILIKE were not compared in full: see '
                      + ' and '.join(page_ctype_left_at(r)) + '.',
        'ctype': 'upper(), lower(), initcap(), ILIKE, regular expressions '
                 'and full-text search can give other results after the '
                 'upgrade for text that holds these characters, and so can '
                 'indexes, CHECK constraints and generated columns built on '
                 'them. Open a group to see what changes.',
        **PAGE_YOURS,
        'psql read': 'python3 scripts/confirm_sql.py read FILE old.out '
                     'new.out'}
    if sub == 'sub sources':
        # Its values are held to the data by their marks.
        said_f[sub] = _tree_words(page_sides_tree(r)).replace(
            '{pair/old}', r['pair']['old']).replace(
            '{pair/new}', r['pair']['new'])
    if measured:
        m2 = counts['machines']
        said_f['sub measured'] = (
            f'Old machine measured: {m2["old"]["label"]}, '
            f'{spelt(m2["old"]["locales"])} locales; new machine measured: '
            f'{m2["new"]["label"]}, {spelt(m2["new"]["locales"])} locales.')
    for n in p.fixed:
        k = n['a']['data-f']
        if re.sub(r'\s+', ' ', text(n)).strip() != said_f[k]:
            fail(f'fixed sentence {k!r} says {text(n)!r}')
    if s11['state'] != 'reported':
        got = [m['a']['data-p'] for m in p.marks
               if m['a'].get('data-p', '').startswith('step11/not_done#')]
        if got != [f'step11/not_done#{i}'
                   for i in range(len(s11.get('not_done', [])))]:
            fail(f"step 11's list of what it did not do shown as {got}")
    if run['nothing_compared'] != 'none' and \
            len(shown('run/nothing_compared')) != 1:
        fail('nothing compared, and the page does not say it once')
    rm, ru = r['step2']['removed'], r['step2']['rules']
    if rm['state'] == 'reported':
        if len(shown('step2/removed/source')) != 1:
            fail("where the files gone come from not said once")
        for i, x in enumerate(rm['rows']):
            if len(shown(f'step2/removed/rows#{i}/to')) != (
                    x['how'] == 'renamed'):
                fail(f'removed row {i}: where it went, shown or not, '
                     'against the data')
        n = [m['a']['data-p'] for m in p.marks if re.match(
            r'step2/removed/rows#\d+/name$', m['a'].get('data-p', ''))]
        if n != [f'step2/removed/rows#{i}/name'
                 for i in range(len(rm['rows']))]:
            fail(f'removed rows shown {n}')
    if ru['state'] == 'reported':
        n = [m['a']['data-p'] for m in p.marks if re.match(
            r'step2/rules/added/rows#\d+/name$', m['a'].get('data-p', ''))]
        if n != [f'step2/rules/added/rows#{i}/name'
                 for i in range(len(ru['added']['rows']))]:
            fail(f'added rows shown {n}')
        for i, x in enumerate(ru['added']['rows']):
            sp = x['spellings']
            got = [m['a']['data-p'] for m in p.marks if m['a'].get(
                'data-p', '').startswith(f'step2/rules/added/rows#{i}/'
                                         'spellings')]
            want = ([f'step2/rules/added/rows#{i}/spellings#{j}'
                     for j in range(len(sp))] if isinstance(sp, list)
                    else [f'step2/rules/added/rows#{i}/spellings/state'])
            if got != want:
                fail(f'added row {i} spelt {got}, the data gives {want}')
            if len(shown(f'step2/rules/added/rows#{i}/renamed_from')) != (
                    x['renamed_from'] != '-'):
                fail(f'added row {i}: renamed from, shown or not, against '
                     'the data')
        if (ru['added']['state'] == 'notice') != bool(
                shown('step2/rules/added/state')):
            fail('the notice on an upstream old side, said or not, against '
                 'the data')

    # Each part not done shows its state where the data calls for it.
    states = []
    if s11['state'] != 'reported':
        states += [('step11/state', s) for s in
                   (None, 'Locales added and removed',
                    _CHANGED, _CTYPE, 'Not verified',
                    'Confirm in PostgreSQL')]
    else:
        if groups and s11['characters']['state'] != 'reported':
            states.append(('step11/characters/state', _CHANGED))
    # The LC_CTYPE section's box, where its route is a record not done.
    if page_ctype_route(r) == 'warnings/step11':
        states.append(('warnings/step11/state', _CTYPE))
    for st in ('step0', 'step1', 'step2', 'step11'):
        if r['warnings'][st]['state'] == 'not reported':
            states.append((f'warnings/{st}/state', 'Not verified'))
        if r['warnings'][st]['state'] != 'reported':
            states.append((f'warnings/{st}/state', _OTHER))
    for place, b in (('step2/removed', rm), ('step2/rules', ru)):
        if b['state'] != 'reported':
            states.append((place + '/state', 'Locales added and removed'))
    if ru['state'] != 'reported':
        states.append(('step2/rules/state', STEP2_SECTION))
    if c['state'] != 'reported':
        states.append(('compared/state', 'How this was compared'))
    else:
        if run['machines']['state'] != 'given':
            states.append(('run/machines/state', 'How this was compared'))
        elif c['note']['state'] == 'fallback':
            states.append(('compared/note/state', 'How this was compared'))
        for i, x in enumerate(c['machines']):
            if run['machines']['state'] == 'given' and \
                    c['note']['state'] != 'fallback' and \
                    x['charmaps']['state'] != 'counted':
                states.append((f'compared/machines#{i}/charmaps/state',
                               'How this was compared'))
        if c['latest']['state'] == 'not reported':
            states.append(('compared/latest/state', 'How this was compared'))
        for i, x in enumerate(c['latest'].get('resolved', [])):
            if x['when']['state'] != 'dated':
                states.append((f'compared/latest/resolved#{i}/when/state',
                               'How this was compared'))
        if c['collation_version']['state'] == 'unknown':
            states.append(('compared/collation_version/state',
                           'How this was compared'))
    for place, section in states:
        if len(shown(place, section)) != 1:
            fail(f'{place} not shown once in {section or "the counts"}')
        # And its reason once in the same section, where the data gives
        # one: its why, or the sides a collation version is unknown for.
        base = place[:-len('/state')]
        for key in ('why', 'sides'):
            why = at(base).get(key)
            for w in ([] if why is None else [f'{base}/{key}']
                      if not isinstance(why, list) else
                      [f'{base}/{key}#{i}' for i in range(len(why))]):
                if len(shown(w, section)) != 1:
                    fail(f'{w} not shown once in '
                         f'{section or "the counts"}')

    # Each list that holds nothing said where it would be, and only those.
    gaps = []
    if s11['state'] == 'reported':
        for verdict in ('only old', 'only new'):
            if not any(v['verdict'] == verdict
                       for v in s11['verdicts'].values()):
                gaps.append('step11/verdicts:' + verdict)
        if not s11['sql']['files']:
            gaps.append('step11/sql/files')
        if not groups:
            gaps.append('step11/findings/groups')
    if rm['state'] == 'reported' and not rm['rows']:
        gaps.append('step2/removed/rows')
    if ru['state'] == 'reported' and not ru['added']['rows']:
        gaps.append('step2/rules/added/rows')
    if ru['state'] == 'reported' and not ru['differ']:
        gaps.append('step2/rules/differ')
    if c['state'] == 'reported' and run['machines']['state'] == 'given' \
            and c['note']['state'] not in ('fallback', 'not reported') \
            and not c['machines']:
        gaps.append('compared/machines')
    if not nv_parts:
        gaps.append('not verified')
    if page_ctype_route(r) == 'compared' and not drawn_w and not [
            x for x in want_w_of(r) if x[1] == _CTYPE]:
        gaps.append('ctype')
    if not [x for x in want_w_of(r) if x[1] == _OTHER] and all(
            r['warnings'][st]['state'] == 'reported'
            for st in ('step0', 'step1', 'step2', 'step11')):
        gaps.append('other changes')
    said = re.findall(r'data-e="([^"]*)"', page)
    # The locale files gone and new, where step 2 left entries of a
    # machine's sources unread, are empty only among the files read.
    files = ('(none among the files read)' if ru['state'] == 'reported'
             and ru['unread'] else '(none)')
    # The locales whose order changed, where a locale is not known to be
    # unchanged, are empty only among the locales measured.
    changed = ('(none among the locales measured)'
               if s11['state'] == 'reported' and any(
                   v['verdict'] in ('unmeasured', 'refused', 'far')
                   for v in s11['verdicts'].values()) else '(none)')
    for n in p.empties:
        import filter_lc_collate_changes as flc
        words = {'step11/sql/files': '(no SQL file was written)',
                 'step2/rules/differ': flc.NONE_DIFFER_WORDS,
                 'step2/removed/rows': files,
                 'step2/rules/added/rows': files,
                 'step11/findings/groups': changed,
                 'ctype': '(none among the locales compared)'
                 if page_ctype_left(r) else '(none)'}.get(
                     n['a']['data-e'], '(none)')
        if text(n) != words:
            fail(f'{n["a"]["data-e"]} empty, said as {text(n)!r}')
    if sorted(said) != sorted(gaps):
        fail(f'empty lists said {said}, the data gives {gaps}')

    # Which Not verified entries, and in which order, the registry holds
    # (page_nv_called_for, through parts_called_for). Each warning of
    # class "not checked" shows its text once.
    for place in nc:
        if 'items#' in place and len(shown(place + '/text')) != 1:
            fail(f'{place} without its text')
    # Each warning's card whole: its own title and its text, nothing
    # else; with each title once in its section (below), each text is.
    for card_node in p.cards:
        w = card_node['a']['data-w']
        held_here = [m['a'].get('data-p') for m in card_node['marks']]
        if held_here != [w + '/title', w + '/text']:
            fail(f'the card of {w} holds {held_here}')

    # The warnings of class "change" this part places, each once in its
    # section; no other warning outside Not verified.
    want_w = want_w_of(r)
    got_w = [(m['a']['data-p'][:-len('/title')], m['section'])
             for m in p.marks if m['a'].get('data-p', '').endswith('/title')
             and 'items#' in m['a']['data-p']
             and m['section'] != 'Not verified']
    # One list per section, the page's against the data's, in the order
    # the text gives the warnings (steps in order, each step's in its
    # own): a card missing, doubled, in another section or out of order
    # changes one.
    if any([x for x, s in got_w if s == sec]
           != [x for x, s in want_w if s == sec]
           for sec in {s for _, s in want_w + got_w}):
        fail(f'warnings placed {got_w}, the data gives {want_w}')
    # 24.4-3a-2: the page's parts are the ones the data calls for, each
    # once, in order, in its section, each saying exactly its words.
    if p.outside:
        fail(f'words outside every part: {p.outside[0]!r}')
    # Which parts, in which order and section, the comparison of the
    # whole page below holds: the frame calls for each part where the
    # data puts it. Here each part's words, part by part by its id: a
    # part missing, doubled or out of place is the comparison's.
    want_parts = parts_called_for(r)
    shown = {}
    for n in p.parts:
        shown.setdefault(n['a']['data-part'], n)
    for pid, _, tree in want_parts:
        if pid not in shown:
            continue
        words = _tree_words(tree)
        said = re.sub(r'\s+', ' ', ''.join(shown[pid]['pw'])).strip()
        if said != words:
            fail(f'part {pid!r} says {said!r}, not {words!r}')
    # The whole page, element by element, each part's tree
    # with its words in it, and around them the frame the parts call for.
    trees = {pid: tree for pid, _, tree in want_parts}
    got = []
    for t in p.frame:
        if t[0] != 'part':
            got.append((t, None))
            continue
        n = next(x for x in p.parts if x['a']['data-part'] == t[1])
        got += [(x, t[1]) for x in _norm_tokens(n['tok'])]
    want = []
    for t in page_frame(want_parts):
        if t[0] != 'part':
            want.append((t, None))
            continue
        want += [(x, t[1]) for x in _norm_tokens(_tree_tokens(trees[t[1]]))]
    if got != want:
        i = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b),
                 min(len(got), len(want)))
        where = (got[i][1] if i < len(got) else None) or \
            (want[i][1] if i < len(want) else None)
        fail(f'the page\'s elements differ from what the data calls for at '
             f'{i} (part {where!r}): {[x for x, _ in got[i:i + 4]]}, not '
             f'{[x for x, _ in want[i:i + 4]]}')


def check_warnings(r, out, path):
    """The `!!` of steps 0, 1 and 2 in `r`, the data of the page `path`:
    each step that ran is reported; for step 2, every block its section of
    the run's output `out` prints (text_bang_blocks) is a warning
    of the page's data, one by one and in order, with the same text, and
    each one's data is held to its text (data_in_text). The data and text
    of steps 0 and 1 are drawn from the run's database by the function
    that printed them (glibc_locale_data.step0_draw, step1_items), so only
    their state is checked here; step 2's are drawn the same way
    (filter_lc_collate_changes.step2_said), and are held to its section all
    the same, which sees a `!!` it printed and did not keep, or kept and
    did not print."""
    for step in ('step0', 'step1', 'step2'):
        w = r['warnings'][step]
        if w['state'] == 'not run':
            continue
        if w['state'] != 'reported':
            raise AssertionError(f'{path}: warnings of {step} {w!r}, but '
                                 'audit.sh reached its summary')
        if step in ('step0', 'step1'):
            # Drawn, data and text, from what steps 0 and 1 wrote into
            # the run's database (glibc_locale_data.step0_draw,
            # step1_items), as they printed them.
            continue
        blocks = text_bang_blocks(step2_printed(out, path))
        texts = [i['text'] for i in w['items']]
        if blocks != texts:
            raise AssertionError(f'step 2 prints the !! blocks {blocks!r}, '
                                 f'{path} holds the warnings {texts!r}')
        for i in w['items']:
            data_in_text(i['kind'], i['data'], i['text'])


WARNINGS_END = '(see docs/limitations.md)'


def summary_warning_blocks(out):
    """The `!!` blocks of the summary's warnings block of a run's output,
    as printed; [] when the run printed no such block. A heading with no
    end or over no block, a second heading, or a line of no block is
    refused: a block cut short would hold fewer warnings than the run
    printed."""
    tail = out.split('AUDIT SUMMARY', 1)[-1].split('\n')
    heads = [i for i, ln in enumerate(tail) if ln == SUMMARY_WARNINGS]
    if not heads:
        return []
    if len(heads) != 1:
        raise AssertionError(f'{len(heads)} warnings headings in the summary')
    rest = tail[heads[0] + 1:]
    if WARNINGS_END not in rest:
        raise AssertionError('the summary\'s warnings block has no end')
    blocks, cur = [], None
    for line in rest[:rest.index(WARNINGS_END)]:
        if line.startswith('!!'):
            if cur is not None:
                blocks.append('\n'.join(cur))
            cur = [line]
        elif cur is not None and line.startswith('   '):
            cur.append(line)
        else:
            raise AssertionError(f'not a line of a !! block in the '
                                 f'summary\'s warnings: {line!r}')
    if cur is not None:
        blocks.append('\n'.join(cur))
    if not blocks:
        raise AssertionError('the summary prints its warnings heading over '
                             'no warning')
    return blocks


def check_summary_warnings(r, out, path):
    """The summary's warnings block of the run `out` is, in order, the
    `!!` blocks the run printed above 'What was compared' (step 0) and under
    it (step 1), and the warnings of step 2 of `r`, the data of the page
    `path`, each text once (audit.sh repeats a block two steps printed
    once): one a step printed and did not keep in the run's database, which
    the summary is drawn from, is not lost unseen."""
    texts = (text_bang_blocks(before_compared(out))
             + text_bang_blocks(compared_text(out)))
    w = r['warnings']['step2']
    if w['state'] == 'reported':
        texts += [i['text'] for i in w['items']]
    want = list(dict.fromkeys(texts))
    got = summary_warning_blocks(out)
    if got != want:
        raise AssertionError(f'the summary repeats the warnings {got!r}, '
                             f'{path} holds {want!r}')


# Data keys whose value is a word of a closed list (a side, a state, the
# kind of reason, or a reason the block prints in fixed words, as
# libc_not_checked's; how two machines' refusals compare, and the sides
# whose file cannot say, of the lines on upper()), not a name the block
# prints: checked by
# report_data.KINDS, not as a name of the text; step 11's kinds hold each
# such word to its block too (closed_phrases).
CLOSED_WORDS = {'status', 'classes', 'ask', 'side', 'state', 'reason',
                'alike', 'unknown_on', 'code'}
# The side each kind's block names first: "{old} and {new} ...", or "the
# new side ... against the old side ..." (the direction's). Only same_commit
# names one side twice.
FIRST_SIDE = {'same_commit': 'old', 'same_tree': 'old',
              'same_tree_machines': 'old', 'direction_undetermined': 'new',
              'added_rules_unknown': 'new'}


def closed_phrases(kind, data):
    """[(phrase, whether the block holds it)]: what step 11's block says
    of each closed word or flag its data holds (CLOSED_WORDS: a side, a
    state, a reason), of how many names its lists hold,
    and each entry of a list as the line that prints it, from that
    entry's own values, and, for the checks beside the order, the
    block's words around its data (_check_phrases): so that the word
    itself is checked too, as data_in_text checks a name, a list of data
    that leaves one out does not pass because each name it holds is in
    the block, and two entries that swap a value (a count, a reason, a
    name) do not pass because each value is somewhere in it."""
    import locale_order as lo

    def on(side):
        return 'both machines' if side == 'both' else f'{side} machine'

    def names(d):
        return len(d['names']) + d['more']
    counted = {
        'not_on_new_machine': lambda: [
            f"NOT known to be unchanged: {len(data['locales'])} locale(s). "
            f"Either"],
        'partly_measured': lambda: [
            f"Unchanged only as far as measured: {len(data['locales'])} of "
            f"them."],
        'glibc_refused': lambda: [
            f"does not open: {len({x['name'] for x in data['locales']})} "
            f"locale(s)."],
        'not_measured': lambda: [
            f"NOT known to be unchanged: "
            f"{len({x['name'] for x in data['locales']})} locale(s):"],
        'tables_disagree': lambda: [
            f"found a change in {names(data)} locale(s) whose"],
        'tables_not_compared': lambda: [
            f"sort tables: {sum(map(names, data['groups']))} locale(s)."]
            + [f"{g['why']}: {names(g)}:" for g in data['groups']],
        'measured_in_part': lambda: [
            f"Measured in part: "
            f"{len({x for g in data['groups'] for x in g['names']})} "
            f"locale(s)."],
        'charmaps_not_checked': lambda: [
            f"for {sum(len(g['names']) for g in data['groups'])} locale(s) "
            f"of the"],
    }
    out = [(x, True) for x in counted.get(kind, lambda: [])()]
    return out + [(x, True) for x in _entry_lines(kind, data, on)] \
        + _closed_words(kind, data, lo, on)


# Opens a phrase that is an entry line of its own, printed at two blanks
# with its continuation at four: it is matched only from where such a
# line starts to where it ends (data_in_text), so that an entry that
# leaves out its first name, or cuts its last value short, is not found
# inside the line that names it.
LINE = '\0'
# Opens a phrase that is the whole list of its block, every line after the
# block's first paragraph, each at two blanks (partly_measured and
# tables_disagree print their list so): matched only as those lines joined,
# so that a name with something before or after it is not found inside
# the name printed.
WHOLE = '\1'


def _entry_lines(kind, data, on):
    """closed_phrases' entries: each one's printed line, rebuilt from its
    own values (the printers of step 11's lists; locale_order.py); LINE
    before those printed as a line of their own, WHOLE before the lists
    of partly_measured and tables_disagree, each one line wrapped at two
    blanks, whose counts hold their length."""
    def listed(d):
        return ', '.join(d['names']) + (f", and {d['more']} more"
                                        if d['more'] else '')

    def such_as(ex, count):
        said = (', '.join(ex[:-1]) + ' and ' + ex[-1] if len(ex) > 1
                else ex[0])
        return (', such as ' if count > 3 else ': ') + said
    if kind == 'partly_measured':
        return [WHOLE + ', '.join(f"{x['name']} ({x['count']})"
                                  for x in data['locales'])]
    if kind == 'tables_disagree':
        return [WHOLE + listed(data)]
    if kind == 'tables_not_compared':
        return [LINE + f"{g['why']}: {len(g['names']) + g['more']}: "
                f"{listed(g)}" for g in data['groups']]
    if kind == 'measured_in_part':
        return [LINE + f"{', '.join(g['names'])} ({g['side']} machine): "
                f"{g['charmap']} gives a character to {g['count']} "
                f"sequence(s) not measured{such_as(g['examples'], g['count'])}"
                for g in data['groups']]
    if kind == 'charmaps_not_checked':
        return [LINE + f"{', '.join(g['names'])}: {g['why']}"
                for g in data['groups']]
    if kind == 'glibc_refused':
        return [LINE + f"{x['name']} ({on(x['side'])}): "
                f"{' and '.join(x['categories'])} refused"
                for x in data['locales']]
    if kind == 'not_measured':
        return [LINE + (f"{x['name']}: {x['why']}"
                        if x['reason'] == 'different strings'
                        else f"{x['name']} ({on(x['side'])}): {x['why']}")
                for x in data['locales']]
    return []


def _closed_words(kind, data, lo, on):
    """closed_phrases' words."""
    if kind == 'tag_names_no_release':
        return [(f"The {data['side'].upper()} tag, {data['tag']},", True)]
    if kind == 'version_names_no_release':
        return [(f"The {data['side'].upper()} file was measured on "
                 f"{data['version']},", True)]
    if kind == 'charmaps_not_checked':
        return [(f"of the {data['side']} machine", True),
                (lo.NAMED_BY_BYTES_LOCALES, data['named_by_bytes'])]
    if kind == 'charmaps_machine_not_checked':
        return [('either machine' if data['side'] == 'either'
                 else f"the {data['side']} machine", True),
                (lo.NAMED_BY_BYTES_MACHINE, data['named_by_bytes']),
                (lo.UNLESS_BY_TABLE, data['tables_decide'])]
    if kind == 'tables_not_used':
        # Each why of no pair read from the sort tables, written out here
        # (locale_order.TABLES_NOT_USED): the block says its own, whole,
        # and not the other.
        said = {'differs': 'the two machines may compare with different '
                           'code (another warning says why)',
                'open': 'the measurement found a change in a locale whose '
                        'sort table '
                        'could not be compared, so whether the two machines '
                        'compare with the same code is not known'}
        return [("!! Every locale's pairs were compared by the measured test "
                 'pairs, not by the sort tables: ' + said[data['code']],
                 True)] + [(w, False) for k, w in said.items()
                           if k != data['code']]
    if kind == 'closing':
        # Written out here, not read from lo.CLOSINGS: the map the block was
        # written with is what this checks.
        return [({'plain': lo.CLOSING, 'tables': lo.CLOSING_TABLES,
                  'mixed': lo.CLOSING_MIXED}[data['state']], True)]
    return [(x, True) for x in _check_phrases(kind, data)] + [
        (x, False) for x in _ctype_absent(kind, data)]


def _ctype_absent(kind, data):
    """The parts of step 11's lines on the character rules and on another
    encoding that their data says they leave out: the count of the
    characters the old machine did not classify where it classified every
    one, and, on another encoding, each clause whose list is empty, so
    that a list cut to nothing does not pass because its words are no
    longer looked for, and what a line says where no machine told, in a
    line a machine told."""
    if kind in ('ctype_characters_changed', 'euc_characters_changed'):
        return (['it did not classify']
                if data['count'] == len(data['classified']) else [])
    if kind == 'other_encoding':
        return [x for x, empty in (
            ('Nor is whether upper()', not data['unknown']),
            ('does not convert (', not data['errors']),
            ('convert every byte', not data['whole']),
            ('converts every byte', not data['whole']),
            ('On the new machine glibc converts', not data['other']),
            # What only a line no machine told says, never in one that a
            # machine told.
            ('give an error there is not known', data['told']),
            ('neither its order nor whether', data['told'])) if empty]
    return []


def _check_phrases(kind, data):
    """closed_phrases of step 11's control, decimals of money and
    PostgreSQL processes (control_texts, money_texts, libc_texts), and of
    its lines on upper(), lower() and ILIKE (use_texts, _use_phrases): each
    block's words around its data, written out here from the data alone,
    from its `!!` (and money_changed's list from the words opening it) to
    the fixed words after the last value the data gives, so that a
    value cut short, a name left out or two entries that swap a value
    are not in it."""
    def up(side):
        return side.upper()

    def machines(side):
        return 'both machines' if side == 'both' else f"the {up(side)} machine"

    def earlier(side):
        files = ('the OLD and NEW files were' if side == 'both'
                 else f"the {up(side)} file was")
        return (f"{files} written by an earlier version of locale_order.py, "
                f"which did not measure this; run it again on "
                f"{machines(side)}.")
    if kind == 'control_failed':
        return [f"!! Control FAILED on the {up(data['side'])} machine: "
                f"{' and '.join(data['names'])} did not measure as byte "
                f"order,"]
    if kind == 'control_not_checked':
        # In the order the control reads them: the old machine first, C
        # before POSIX.
        said = {(x['side'], x['name']): f"{x['name']} is not in the "
                f"{up(x['side'])} file" for x in data['absent']}
        said.update({(x['side'], x['name']): f"{x['name']} could not be "
                     f"measured on the {up(x['side'])} machine "
                     f"({x['error']})" for x in data['unmeasured']})
        order = [(s, n) for s in ('old', 'new') for n in ('C', 'POSIX')]
        if len(said) != len(data['absent']) + len(data['unmeasured']):
            # One locale twice, or in both lists: an entry the block
            # cannot hold (review of 24.1c-2, round 1).
            raise AssertionError(f'{kind}: an entry twice in {data!r}')
        return ["!! Control NOT checked: "
                + '; '.join(said[k] for k in order if k in said) + '.']
    if kind == 'money_earlier_format':
        return ["!! Decimals of money NOT checked: " + earlier(data['side'])]
    if kind == 'money_changed':
        return [f"!! Decimals of money CHANGE in {len(data['locales'])} "
                f"locale(s):",
                "larger or smaller: " + ', '.join(
                    f"{x['name']} ({x['old']} -> {x['new']})"
                    for x in data['locales']) + '.']
    if kind == 'money_not_checked':
        names = {x['name'] for x in data['locales']}
        return [f"!! Decimals of money NOT checked in {len(names)} "
                f"locale(s): " + '; '.join(
                    f"{x['name']} ({x['side']} machine): {x['why']}"
                    for x in data['locales']) + '.']
    if kind == 'libc_earlier_format':
        return [f"!! PostgreSQL processes NOT checked on "
                f"{machines(data['side'])}: " + earlier(data['side'])]
    if kind == 'glibc_replaced':
        return [f"!! The glibc of the {up(data['side'])} machine was "
                f"replaced on disk"]
    if kind == 'libc_stale':
        return [f"!! PostgreSQL on the {up(data['side'])} machine: "
                f"{data['processes']} process(es) still run the glibc"]
    if kind == 'libc_other':
        return [f"!! PostgreSQL on the {up(data['side'])} machine: "
                f"{data['processes']} process(es) run another C library"]
    if kind == 'libc_not_checked':
        why = list(data['machine'])
        why += [f"{x['count']} of {x['processes']} process(es) named "
                f"{' or '.join(x['looked_for'])} {x['reason']}"
                for x in data['named']]
        if data['unnamed']:
            why.append(f"the name of {data['unnamed']} other process(es) "
                       f"could not be read")
        return [f"!! PostgreSQL processes NOT checked on the "
                f"{up(data['side'])} machine: " + '; '.join(why)
                + ". Run locale_order.py there"]
    if kind == 'libc_no_process':
        return [f"!! PostgreSQL on the {up(data['side'])} machine: no "
                f"process named {' or '.join(data['looked_for'])} was found,"]
    if kind.startswith('use_'):
        return _use_phrases(kind, data, earlier)
    if kind.startswith(('ctype_', 'euc_', 'utf8_', 'other_encoding')):
        return _ctype_phrases(kind, data, earlier)
    return []


def _use_phrases(kind, data, earlier):
    """_check_phrases of step 11's lines on upper(), lower() and ILIKE
    (use_texts): the line's `!!` with its count and the words of its
    data, and its list whole, from the words before it to its full stop
    (the pointer to the characters file, after it, is not data)."""
    fn = 'upper(), lower() and ILIKE'
    gconv = 'measure that machine again. '
    machines = {'both': 'both machines', 'new': 'the new machine',
                'old': 'the old machine'}

    def codesets(groups):
        return '; '.join(f"{g['encoding']}: {', '.join(g['names'])}"
                         for g in groups)

    def count(groups):
        return sum(len(g['names']) for g in groups)

    def lacking(p, unit):
        cs, sides = p['encoding'], p['sides']
        if p['alike'] == 'same':
            return f"{cs}: {sides[0]['count']} {unit} on both machines"
        if p['alike'] == 'as many':
            return (f"{cs}: {sides[0]['count']} {unit} on each machine, not "
                    f"the same ones")
        return f"{cs}: " + ' and '.join(
            f"{x['count']} {unit} on the {x['side']} machine"
            for x in sides) + (', not all the same'
                               if p['alike'] == 'mixed' else '')

    def entries(said):
        return '; '.join(f"{said(e)} ({', '.join(e['names'])})"
                         for e in data['entries'])

    def partial(e):
        return (' and '.join(lacking(p, 'sequence(s)') for p in e['parts'])
                + ''.join(f", not known on the {s} machine"
                          for s in e['unknown_on']))

    def wrong(e):
        text = ' and '.join(lacking(p, 'character(s)') for p in e['parts'])
        if len(e['lower']) == 1:
            k = e['lower'][0]['count']
            return text + (f", {k} of them through lower()" if k
                           else ", none through lower()")
        return text + ', through lower(): ' + ' and '.join(
            f"{x['count']} on the {x['side']} machine" for x in e['lower'])

    def names(es):
        return sum(len(e['names']) for e in es)
    if kind == 'use_earlier_format':
        return [f"!! {fn} NOT checked: " + earlier(data['side'])]
    if kind == 'use_error_new':
        return [f"!! {fn} give an ERROR on the new machine in "
                f"{count(data['groups'])} locale(s) whose encoding the old",
                gconv + codesets(data['groups']) + '.']
    if kind == 'use_error_both':
        return [f"!! {fn} give an ERROR on both machines in "
                f"{count(data['groups'])} locale(s), as before the upgrade:",
                gconv + codesets(data['groups']) + '.']
    if kind == 'use_error_moved':
        x, y = data['from'], data['to']
        before = ''.join(f"; what they do on the old machine is not known "
                         f"({w})" for w in data['why'])
        return [f"!! {fn} give an ERROR on {machines[data['side']]} in "
                f"{count(data['groups'])} locale(s) whose encoding changed "
                f"from {x} on the old machine to {y} on the new one: a "
                f"database of {x} made on the old machine opens there under "
                f"{y}, and a glibc that cannot convert {y} converts no text "
                f"that is not ASCII (\"ERROR: invalid multibyte character for "
                f"locale\"){before}. On RHEL",
                gconv + codesets(data['groups']) + '.']
    if kind == 'use_error_any_db':
        return [f"!! {fn} give an ERROR on {machines[data['side']]} in "
                f"{count(data['groups'])} locale(s) that databases of an "
                f"encoding not known here may use ({data['why']}): in such",
                gconv + codesets(data['groups']) + '.']
    if kind == 'use_error_one_side':
        other = 'old' if data['side'] == 'new' else 'new'
        said = {'refused': f" that glibc refused on the {other} machine, "
                           f"where no database could use them",
                'absent': " that the old machine does not have",
                'unknown': ''.join(f", where it is not known what they do "
                                   f"on the {other} machine ({w})"
                                   for w in data['why'])}[data['reason']]
        return [f"!! {fn} give an ERROR on the {data['side']} machine in "
                f"{count(data['groups'])} locale(s){said}. In a database",
                gconv + codesets(data['groups']) + '.']
    if kind == 'use_error_partial':
        return [f"!! {fn} give an ERROR on part of the text in "
                f"{names(data['entries'])} locale(s): in a database",
                'character for locale". ' + entries(partial) + '.']
    if kind == 'use_wrong_result':
        return [f"!! {fn} give a wrong result on part of the text in "
                f"{names(data['entries'])} locale(s): in a database",
                'or as other bytes). ' + entries(wrong) + '.']
    if kind == 'use_back_changed':
        return [f"!! {fn} CHANGE on part of the text in "
                f"{names(data['entries'])} locale(s): glibc's",
                'than on the old one. ' + entries(
                    lambda e: f"{e['encoding']}: {e['count']} character(s)")
                + '.']
    if kind == 'use_partial_unknown':
        n = sum(count(p['groups']) for p in data['places'])
        return [f"!! {fn}: whether they give an ERROR on part of the text is "
                f"NOT known in {n} locale(s): a file",
                "can refuse others. " + ' '.join(
                    f"On {machines[p['side']]}: {codesets(p['groups'])}."
                    for p in data['places'])]
    if kind == 'use_back_not_checked':
        n = sum(x['count'] for x in data['encodings'])
        nor = (f", nor, in {data['utf8']} of UTF-8, whether glibc reads all "
               f"their text as it is" if data['utf8'] else '')
        return [f"!! {fn}: whether their result converts back to the "
                f"database's bytes is NOT checked in {n} locale(s){nor}: "
                + earlier(data['side']) + ' ' + '; '.join(
                    f"{x['encoding']}: {x['count']} locale(s)"
                    for x in data['encodings']) + '.']
    if kind == 'use_not_checked':
        n = sum(count(r['groups']) for r in data['reasons'])
        return [f"!! {fn} NOT checked in {n} locale(s): " + ' '.join(
            f"{r['why']}: {codesets(r['groups'])}." for r in data['reasons'])]
    raise AssertionError(f'{kind}: no phrases for it')


def _ctype_phrases(kind, data, earlier):
    """_check_phrases of step 11's lines on the character rules
    (ctype_texts, euc_texts, utf8_texts) and on a database of another
    encoding (other_encoding_text): the line's `!!` with its counts and
    the words of its data, its list whole and in order to its full stop,
    and each part the data says the line holds. A character is written
    as the report writes one (locale_order.character, and wide for what
    UTF-8's converter gives): what is checked is that each value is the
    data's, in its place."""
    import locale_order as lo
    c = 'Character rules (LC_CTYPE)'
    euc = f'{c} in an EUC_JP, EUC_KR, EUC_CN or EUC_TW database'
    utf8 = f'{c} in a UTF8 database'
    on = {'both': 'on both machines', 'old': 'on the old machine',
          'new': 'on the new machine'}

    def cp(u):
        return int(u[2:], 16)

    def names(xs):
        return ', '.join(map(lo.shown, xs))

    def codesets(groups):
        return '; '.join(f"{g['encoding']}: {names(g['names'])}"
                         for g in groups)

    def count(groups):
        return sum(len(g['names']) for g in groups)

    def listed(items):
        """A list of items, each ended by ';' but the last by '.'."""
        return ' '.join(x + (';' if i + 1 < len(items) else '.')
                        for i, x in enumerate(items))

    def group(d, which=''):
        if not d['names']:
            return (f"the {d['locales']} locale(s) compared on both "
                    f"machines{which}")
        return f"{d['locales']} locale(s): {names(d['names'])}"

    def who(want):
        # A group's locales as its head names them, kept in its data
        # ('who'), which report_data reads whole from the head: the words
        # this rebuilds from the rest of the data, which the head is then
        # held to in its place.
        if data.get('who') != want:
            raise AssertionError(f'{kind}: who is {data.get("who")!r}, its '
                                 f'data gives {want!r}')
        return want

    def classified(d, head):
        known = d['classified']
        out = [f"holds one. {len(known)} of them the old machine already "
               f"classified{':' if known else '.'}"]
        if known:
            out.append(head + ' ' + listed(
                [f"{lo.character(cp(x['character']))}: {x['change']}"
                 for x in known]))
        return out

    def sequences(d, said):
        return listed([f"{x['bytes']}: {said(cp(x['old']))} -> "
                       f"{said(cp(x['new']))}" for x in d['sequences']])

    def lacking(p):
        cs, sides = p['encoding'], p['sides']
        if p['alike'] == 'same':
            return f"{cs}: {sides[0]['count']} byte(s) on both machines"
        if p['alike'] == 'as many':
            return (f"{cs}: {sides[0]['count']} byte(s) on each machine, not "
                    f"the same ones")
        return f"{cs}: " + ' and '.join(
            f"{x['count']} byte(s) on the {x['side']} machine"
            for x in sides) + (', not all the same'
                               if p['alike'] == 'mixed' else '')
    if kind == 'ctype_earlier_format':
        return [f"!! {c} NOT checked: " + earlier(data['side'])]
    if kind == 'ctype_characters_changed':
        other = data['count'] - len(data['classified'])
        return ([f"!! {c} CHANGE for {data['count']} character(s) in "
                 f"{who(group(data, ' that a UTF8 database can use'))}: "
                 f"each gets"]
                + classified(data, 'classified:')
                + ([f"The other {other} it did not classify;"]
                   if other else []))
    if kind == 'ctype_bytes_changed':
        return [f"!! {c} CHANGE for {len(data['bytes'])} byte(s) in "
                f"{who(group(data))}. A database",
                'in regular expressions: ' + listed(
                    [f"byte {x['byte']}: {x['change']}"
                     for x in data['bytes']])]
    if kind == 'ctype_not_checked':
        where = {'both': 'both machines', 'old': 'old machine',
                 'new': 'new machine'}
        n = len({x['name'] for x in data['locales']})
        return [f"!! {c} NOT checked in {n} locale(s): " + '; '.join(
            f"{lo.shown(x['name'])} ({where[x['side']]}): {x['why']}"
            for x in data['locales']) + '.']
    if kind == 'euc_sequences_changed':
        return [f"!! {euc}: CHANGE for {len(data['sequences'])} byte "
                f"sequence(s) in " + who(
                    f"{count(data['groups'])} locale(s) "
                    f"({codesets(data['groups'])})") + ": glibc converts",
                'text that holds one: ' + sequences(data, lo.character)]
    if kind == 'euc_characters_changed':
        other = data['count'] - len(data['classified'])
        return ([f"!! {euc}: CHANGE for {data['count']} character(s) in "
                 + who(f"{count(data['groups'])} locale(s) "
                       f"({codesets(data['groups'])})") + ": each gets"]
                + classified(data, 'classified:')
                + ([f"The other {other} it did not classify."]
                   if other else []))
    if kind == 'euc_same':
        return [f"!! {euc}: the same in the "
                f"{'other ' if data['other'] else ''}"
                f"{count(data['groups'])} locale(s) compared on both "
                f"machines:",
                f"rules change. {codesets(data['groups'])}."]
    if kind == 'euc_ascii_same':
        machine = {'both': "neither machine's glibc can",
                   'old': "the old machine's glibc could not",
                   'new': "the new machine's glibc cannot"}[data['side']]
        return [f"!! {euc}: the same for ASCII, the only text compared, in "
                f"{count(data['groups'])} locale(s), since {machine} convert "
                f"their encoding;",
                f"of the text. {codesets(data['groups'])}."]
    if kind == 'euc_not_checked':
        n = len({x for r in data['reasons'] for g in r['groups']
                 for x in g['names']})
        return [f"!! {euc}: NOT checked in {n} locale(s). " + ' '.join(
            f"{r['why']} ({on[r['side']]}): {codesets(r['groups'])}."
            for r in data['reasons'])]
    if kind == 'utf8_changed':
        return [f"!! {utf8}: CHANGE for {len(data['sequences'])} byte "
                f"sequence(s) in "
                + who(f"{data['locales']} locale(s) of UTF-8")
                + ": glibc converts",
                'text that holds one: ' + sequences(data, lo.wide)]
    if kind == 'utf8_one_side':
        other = 'old' if data['side'] == 'new' else 'new'
        said = (f"the {other.upper()} file did not measure this"
                if not data['why'] else
                f"the {other} machine could not measure this "
                f"({data['why'][0]})")
        return [f"!! {utf8}: on the {data['side']} machine glibc reads "
                f"{len(data['sequences'])} byte sequence(s) as another "
                f"character than the one they encode, in "
                + who(f"{data['locales']} locale(s) of UTF-8") + ",",
                f"holds one; {said}, so whether it changed is not known: "
                + sequences(data, lo.wide)]
    if kind == 'other_encoding':
        n, same = count(data['groups']), data['same']
        listed = codesets(data['groups']) + '.'
        out = [f"!! Not measured in a database of another encoding: {n} "
               f"locale(s) whose encoding PostgreSQL does not know,"]
        if not same:
            out.append(', so neither its order nor whether upper(), lower() '
                       'and ILIKE give an error there is known. ' + listed
                       if not data['told'] else
                       ', so its order there is not known. ' + listed)
        elif len(same) == n:
            out.append('its order there is the same on both machines. '
                       + listed)
        else:
            out.append(f"Its order there is the same on both machines in "
                       f"the {len(same)} whose compiled sort table")
            out.append(f"in the other {n - len(same)} it is not known. "
                       f"{listed} The same sort table on both machines: "
                       f"{names(same)}.")
        if same and not data['told']:
            out.append('Whether upper(), lower() and ILIKE give an error '
                       'there is not known.')
        if data['unknown']:
            out.append('there known ' + '; '.join(
                f"{on[x['side']]}: {codesets(x['groups'])}"
                for x in data['unknown']) + '.')
        if data['errors']:
            out.append('does not convert (' + '; '.join(
                map(lacking, data['errors'])) + ')')
        for x in data['whole']:
            many = len(x['encodings']) > 1
            out.append(f"glibc's converter{'s' if many else ''} of "
                       f"{' and '.join(x['encodings'])} "
                       f"convert{'' if many else 's'} every byte "
                       f"{on[x['side']]}")
        for x in data['other']:
            out.append(f"On the new machine glibc converts {x['count']} "
                       f"byte(s) of {x['encoding']} to another character")
        return out
    raise AssertionError(f'{kind}: no phrases for it')


# The `!!` of step 11 whose data keeps the label the characters file gives
# its group (locale_order: LC_CTYPE_group_N).
LABELLED = ('ctype_characters_changed', 'ctype_bytes_changed',
            'euc_sequences_changed', 'euc_characters_changed',
            'utf8_changed', 'utf8_one_side')


def data_in_text(kind, data, text):
    """Every name and reason a warning's data holds is in the block it was
    printed in, every count above 0 is a number of it, what
    closed_phrases rebuilds from the data is in it (an entry line whole,
    from where its line opens to where the next one opens, the line of
    the names PostgreSQL also knows it by opens, or the block ends; a
    list printed whole under its paragraph, as those lines), and
    its two sides are two names, in the order the block
    names them (FIRST_SIDE): so a value taken from another variable, or
    the two sides swapped, does not pass because its
    shape is right. Compared with every blank removed, as the block wraps
    at 78 columns and may break a name at a hyphen. A group's label
    (LABELLED) is the characters file's name of it, which the block does
    not print: step11_ctype_held holds it there."""
    bare = re.sub(r'\s', '', text)

    def leaves(v, key=None):
        if isinstance(v, dict):
            for k, x in v.items():
                yield from leaves(x, k)
        elif isinstance(v, list):
            for x in v:
                yield from leaves(x, key)
        elif isinstance(v, str) and key not in CLOSED_WORDS:
            yield key, v
        elif isinstance(v, int) and not isinstance(v, bool) and v > 0:
            # A count, written as the block prints it (0 is a part the
            # block leaves out, as "and N more" with none more).
            yield key, v
    # The PostgreSQL names of the locales not known to be unchanged
    # (locale_order.postgres_data) print as the "also" line they make,
    # which step11_names_held rebuilds whole from them, not as values.
    for key, v in leaves({k: x for k, x in data.items() if k != 'postgres'}):
        if key == 'label' and kind in LABELLED:
            continue
        if isinstance(v, int):
            if not re.search(rf'(?<![\d,]){v}(?![\d,])', text):
                raise AssertionError(f'{kind}: {key} {v} is not a number '
                                     f'of its block {text!r}')
        elif re.sub(r'\s', '', v) not in bare:
            raise AssertionError(f'{kind}: {key} {v!r} is not in its block '
                                 f'{text!r}')
    # Each line that opens at two blanks and no third, marked LINE; an
    # entry ends where the next one opens, at the end of the block, or at
    # the line of the names PostgreSQL also knows it by (ALSO).
    import locale_order as lo
    lines = re.sub(r'\s', '', re.sub(r'\n  (?! )', LINE, '\n' + text))
    ends = '(?=' + '|'.join([re.escape(LINE), '$', re.escape(
        re.sub(r'\s', '', lo.ALSO))]) + ')'
    for phrase, held in closed_phrases(kind, data):
        p = re.sub(r'\s', '', phrase)
        if phrase.startswith(LINE):
            found = re.search(re.escape(p) + ends, lines) is not None
        elif phrase.startswith(WHOLE):
            found = p[1:] == re.sub(r'\s', '', ''.join(
                x for x in text.split('\n')[1:] if re.match(r'  (?! )', x)))
        else:
            found = p in bare
        if found != held:
            said = 'holds' if held else 'does not hold'
            raise AssertionError(f'{kind}: its data says its block {said} '
                                 f'{phrase!r}: {text!r}')
    if kind in FIRST_SIDE:
        if data['old'] == data['new'] and kind != 'same_commit':
            raise AssertionError(f'{kind}: old and new are both '
                                 f'{data["old"]!r}')
        first = FIRST_SIDE[kind]
        second = 'new' if first == 'old' else 'old'
        a, b = (bare.find(re.sub(r'\s', '', data[k]))
                for k in (first, second))
        if data['old'] != data['new'] and a > b:
            raise AssertionError(f'{kind}: {first} {data[first]!r} after '
                                 f'{second} {data[second]!r} in {text!r}')


def step_warnings(path):
    """The `!!` a run by hand wrote to the file it named (glibc_locale_data.
    WARNINGS_ENV, record_warning), one JSON object a line, each read by
    report_data.warning_item; no file is 'not reported'. A line that is not
    JSON or not a warning, a file cut short, is a report_data.ReportError:
    audit.sh names no such file, every step's `!!` being rows of the run's
    database or drawn from them."""
    import report_data as rd
    if not os.path.isfile(path):
        return rd.not_reported(path)
    items = []
    for i, line in enumerate(rd._lines(path), 1):
        where = f'{path}:{i}'
        try:
            w = json.loads(line)
        except ValueError as e:
            raise rd.ReportError(f'{where}: not JSON: {e}')
        if not isinstance(w, dict) or set(w) != {'kind', 'data', 'text'}:
            raise rd.ReportError(f'{where}: not a warning: {line!r}')
        items.append(rd.warning_item(where, w['kind'], w['data'], w['text']))
    return {'state': 'reported', 'items': items}


def written_warnings(call):
    """call() under glibc_locale_data.WARNINGS_ENV, as a hand run names a
    file for its `!!` (a printer of steps 1 and 2, called here with no
    run's database, prints through warn() or node_charmaps.by_hand and
    writes there too): (what it printed, each `!!` it wrote as data). Each
    one written is a block it printed, as step_warnings reads it, and its
    data is in its text (data_in_text)."""
    import contextlib
    import tempfile
    from unittest import mock
    import glibc_locale_data as g
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, 'w.jsonl')
        out = io.StringIO()
        with mock.patch.dict(os.environ, {g.WARNINGS_ENV: path}), \
                contextlib.redirect_stdout(out):
            call()
        recs = (step_warnings(path)['items'] if os.path.exists(path)
                else [])
    for w in recs:
        assert w['text'] + '\n' in out.getvalue(), w['text']
        data_in_text(w['kind'], w['data'], w['text'])
    return out.getvalue(), recs


def held_warnings(call):
    """written_warnings, and the converse: every `!!` block call() printed,
    as text_bang_blocks reads it, is one it wrote, in order. For
    a step 2 printer called directly, whose blocks no audit.sh run of the
    suite reaches."""
    out, recs = written_warnings(call)
    blocks = text_bang_blocks(out)
    texts = [w['text'] for w in recs]
    assert blocks == texts, (blocks, texts)
    return out, recs


def step11_blocks(text):
    """The `!!` blocks of step 11's report: a line opening with `!!` and
    every line after it that opens with a blank (its lists among them), up
    to one that does not or an empty one."""
    blocks, cur = [], None
    for line in text.split('\n'):
        if line.startswith('!!'):
            if cur is not None:
                blocks.append('\n'.join(cur))
            cur = [line]
        elif cur is not None and line.startswith(' '):
            cur.append(line)
        else:
            if cur is not None:
                blocks.append('\n'.join(cur))
            cur = None
    if cur is not None:
        blocks.append('\n'.join(cur))
    return blocks


def step11_written(text, recs, where, whence):
    """The `!!` step 11 printed in `text` against RECS, the run's own
    ({'kind', 'data', 'text'}, drawn from the run's database by
    report_data.step11_warnings; or those with their class and title too,
    read from the file a hand run names; WHENCE says which), one by one
    and in order, with
    the same text; each one is read by report_data.warning_item (a kind it
    does not know is refused) and its data is in its text (data_in_text).
    A text drawn back is written by the function step 11 prints it with
    (locale_order.bang_block): this sees a block printed and not kept, or
    kept and not printed; a mistake inside that function, the fixed answers
    do (answers_held). Returns RECS."""
    import report_data as rd
    texts = [w['text'] for w in recs]
    blocks = step11_blocks(text)
    if blocks != texts:
        raise AssertionError(f'{where} prints the !! blocks {blocks!r}, '
                             f'{whence} holds {texts!r}')
    for w in recs:
        if set(w) - {'class', 'title'} != {'kind', 'data', 'text'}:
            raise AssertionError(f'{whence}: not a warning: {w!r}')
        rd.warning_item(whence, w['kind'], w['data'], w['text'])
        data_in_text(w['kind'], w['data'], w['text'])
    return recs


def step11_recs(db, out, characters_to):
    """Step 11's `!!`, from the run's database DB, each
    {'kind', 'data', 'text'} as report_data draws it
    (report_data.step11_warnings), where it printed its report (OUT, its
    stdout), CHARACTERS_TO the path of its characters file or None; none
    where it printed none: refused before its report, it leaves no row of
    its own, or says that it could not take them back
    (locale_order.verdicts_removed)."""
    import report_data as rd
    if not any(ln.startswith('Old machine: ') for ln in out.split('\n')):
        return []
    return rd.step11_warnings(db, characters_to) or []


# Words of each sentence step 11 makes of values (locale_order.Said); one
# that joins several reasons holds the words of one of these.
OF_VALUES = ('ncoding changed from ', 'measured over different strings',
             ' sort tables on the ', ' is not made of sequences of ',
             "'s sort table orders ", "'s sort table tells ")


def step11_values_held(db, where):
    """No row of `warning`, check_part or change_finding step 11 wrote into the
    run's database DB holds a sentence it made of values: the values are there
    in its place, each value once (locale_order.stored_values), and report_data
    makes the sentence again.
    A step 11 that wrote none holds none."""
    import contextlib
    import sqlite3
    with contextlib.closing(sqlite3.connect(db)) as c:
        rows = c.execute(
            "SELECT 'warning', data FROM warning WHERE step = 11 UNION ALL "
            "SELECT 'check_part', data FROM check_part UNION ALL "
            "SELECT 'change_finding', data FROM change_finding").fetchall()
    for table, data in rows:
        for words in OF_VALUES:
            if words in data:
                raise AssertionError(f'{where}: a row of {table} in {db} '
                                     f'holds the sentence "...{words}..."')


def no_warnings_file(path, where):
    """A comparison under the run's database (glibc_locale_data.
    RUN_DB_ENV) writes its `!!` there, never to the file a caller names
    (WARNINGS_ENV, set to PATH)."""
    if os.path.exists(path):
        raise AssertionError(f'{where} wrote its `!!` to {path} too, with '
                             "the run's database given")


def check_step11_warnings(r, out, out_dir, path):
    """Step 11's `!!` in the run whose page is `path` and its data `r`:
    where it ran, its database gives some (every report closes with one),
    and the blocks of the report the run printed (`out`) are those, one by
    one; where it did not run, no warnings; and no warnings file of step 11
    in the folder (audit.sh names none: an older run's is removed). Those
    the page shows are held by the page kept for the run (page_bare) and by
    report_data.held."""
    import report_data as rd
    slug = os.path.basename(path)[len('report.'):-len('.html')]
    f = os.path.join(out_dir, f'step11.{slug}.warnings.jsonl')
    if os.path.exists(f):
        raise AssertionError(f'{f} is there: audit.sh names no such file')
    w = r['warnings']['step11']
    if r['step11']['state'] == 'not run':
        if w['state'] != 'not run':
            raise AssertionError(f'{path}: step 11 did not run, its '
                                 f'warnings are {w!r}')
        return
    db = os.path.join(out_dir, f'run.{slug}.sqlite')
    # The characters file audit.sh gave step 11, in the folder the run was
    # given (this one can be a copy of it).
    import run_store as rs
    ran = os.fsdecode(rs.read(db).out_dir)
    recs = rd.step11_warnings(
        db, f'{ran}/measured_order_characters.{slug}.tsv')
    if not recs:
        raise AssertionError(f'step 11 ran and wrote none of its `!!` in '
                             f'{db}')
    step11_written('\n'.join(step11_printed(out, path)[0]), recs,
                   f'{path}: step 11', db)


def check_step11_counts(r, out, out_dir, path):
    """Step 11's counts, verdicts, findings, checks and SQL files in the run
    whose page is `path` and its data `r`: what step 11 wrote into the run's
    database (step11_drawn, and its checks and SQL as report_data draws them,
    step11_stored) holds what its report and its summary print in the run's
    output `out` and what its SQL files hold (step11_counts_held, given the
    --sql-to audit.sh always gives); step11.verdicts, step11.findings and
    step11.checks of the page's data are what the database gives (its rows,
    and what is drawn from them), since the page does not show all of them; no
    verdicts where step 11 did not run."""
    import report_data as rd
    slug = os.path.basename(path)[len('report.'):-len('.html')]
    db = os.path.join(out_dir, f'run.{slug}.sqlite')
    drawn = step11_drawn(db)
    s11 = r['step11']
    if s11['state'] == 'not run':
        if drawn is not None:
            raise AssertionError(f'{out_dir}: step 11 wrote its verdicts, '
                                 'but did not run')
        return
    if s11['state'] != 'reported':
        raise AssertionError(f'{path}: step 11 is {s11["state"]!r}, but '
                             'audit.sh reached its summary')
    report, brief = ('\n'.join(x) + '\n'
                     for x in step11_printed(out, path)[:2])
    where = f'{path}: step 11'
    # audit.sh always asks step 11 for its characters file, written
    # before the report: one that is not there fails here.
    chars = os.path.join(out_dir, f'measured_order_characters.{slug}.tsv')
    with open(chars, encoding='utf-8') as fh:
        text = fh.read()
    prefix = os.path.join(out_dir, f'measured_order_confirm.{slug}')
    if drawn is None:
        raise AssertionError(f'{out_dir}: step 11 printed its report and '
                             'wrote no verdicts')
    for k in ('verdicts', 'findings'):
        if s11[k] != drawn[k]:
            raise AssertionError(f'{path}: step 11 {k} {s11[k]!r}, the '
                                 f'run\'s database gives {drawn[k]!r}')
    data = rd.step11_stored(db)
    # The checks of the page's data, whole, against what the run's database
    # gives: the page does not show some of them (the locales whose money was
    # compared, each locale's line of upper()), and no other control sees one
    # changed between the two. Each as its JSON text, so a value of another
    # type (2.0, True) is not taken for it (as locale_order.drawn_apart
    # compares).
    def as_json(x):
        return json.dumps(x, sort_keys=True)
    if as_json(s11['checks']) != as_json({'state': 'reported',
                                          **data['checks']}):
        raise AssertionError(f'{path}: step 11 checks {s11["checks"]!r}, '
                             f"the run's database gives {data['checks']!r}")
    sql = data['sql']
    if sql['state'] != 'written':
        raise AssertionError(f"{db}: step 11's SQL files {sql['state']!r}, "
                             'but audit.sh always asks for them')
    step11_counts_held(report, brief, data, where, characters=text,
                       warnings=r['warnings']['step11'],
                       verdicts=drawn['verdicts'], counts=drawn['counts'],
                       findings=drawn['findings'], sql_to=prefix, db=db)
    step11_also_rows_held(text, db, where)


def step11_also_rows_held(characters, db, where):
    """Each group of locales of the characters file (CHARACTERS, its text,
    None where the run wrote none) closes with the row of the names
    PostgreSQL gives them that the old machine's encodings, as the run's
    database DB holds them (run_store.old_codesets), give, or with none
    where they give none."""
    import locale_order as lo
    import report_data as rd
    import run_store as rs
    if characters is None:
        return
    old, pg = rd._old_names(rs.old_codesets(db))
    postgres = lo.postgres_data(old, pg, old)
    every = {lo.shown(n).translate(lo.TSV_ESCAPES): n
             for n in rs.step11(db)[1]}
    said = {}
    for line in characters.split('\n')[2:]:
        if line and not line.startswith('# '):
            label, finding, _, how = line.split('\t')[:4]
            said.setdefault(label, None)
            if finding == 'also in PostgreSQL':
                said[label] = how
    for label, got in said.items():
        # A group's rows can stand under its label, which is no locale's
        # name.
        names = ([] if re.fullmatch(r'\w+_group_\d+', label) else
                 [every[x] for x in label.split(',')])
        rows = lo.also_rows(names, postgres)
        want = rows[0][2] if rows else None
        if got != want:
            raise AssertionError(
                f'{where}: the characters file closes {label[:200]} with the '
                f'PostgreSQL names {got!r}, {db} gives {want!r}')


def step11_drawn(db):
    """What step 11 wrote into the run's database DB, as report_data
    draws it into the page's data (step11_counts, step11_findings):
    {'verdicts': {locale: {'verdict', 'words'}}, 'counts':
    report_data.step11_counts, 'measurements': each machine's sha256,
    'findings': report_data.step11_findings}; None where it wrote none."""
    import report_data as rd
    import run_store as rs
    got = rs.step11(db)
    if got is None:
        return None
    sides, v = got
    return {'verdicts': {n: {'verdict': x, 'words': rd.VERDICT_WORDS[x, b]}
                         for n, (x, b) in sorted(v.items())},
            'counts': rd.step11_counts(sides, v),
            'measurements': [m.measurement_sha256 for m in sides],
            'findings': rd.step11_findings(db)}


def table_alone_group(names):
    """A group of what changed (locale_order.stored_groups) of NAMES that
    its sort table alone found: no finding of step 11, its table changed
    with no levels on one machine; each locale's encodings not known."""
    return {'findings': [],
            'locales': {n: {'codeset': {'new': 'unknown', 'old': 'unknown'}}
                        for n in sorted(names)},
            'moved': [], 'sort_table': {'step11': 'same'}}


def bare_checks(verdicts):
    """Step 11's checks as the run's database holds them
    (locale_order.stored_checks), of a run whose VERDICTS, {name:
    (verdict, basis)} as step 11 writes them, are all a test writes: C
    and POSIX measured as byte order on each machine that holds them,
    money, the C library's processes, upper(), lower() and ILIKE and the
    character rules of files of an earlier format: no line of any locale (the
    character sets are drawn from the verdicts, the groups and step 11's
    `!!`)."""
    on = {'old': {n for n, (v, _) in verdicts.items() if v != 'only new'},
          'new': {n for n, (v, _) in verdicts.items() if v != 'only old'}}
    return {'parts': {
        'control': {s: {n: {'state': 'byte order'} for n in ('C', 'POSIX')
                        if n in on[s]} for s in ('old', 'new')},
        'money': {}, 'postgres_libc': {'old': {}, 'new': {}},
        'postgres_use': {}, 'ctype': {'utf8': {'names': []}}},
        'lines': {}}


# Step 11's `!!` in the order it prints them; libc_stale's place is the old
# machine's, the new one's comes after libc_earlier_format.
STEP11_PRINTS = (
    'tag_names_no_release', 'version_names_no_release', 'tables_disagree',
    'tables_not_used', 'control_failed', 'control_not_checked',
    'glibc_replaced', 'libc_stale', 'libc_other', 'tables_not_compared',
    'partly_measured', 'measured_in_part', 'charmaps_machine_not_checked',
    'charmaps_not_checked', 'glibc_refused', 'not_measured',
    'not_on_new_machine', 'money_earlier_format', 'money_changed',
    'money_not_checked', 'libc_earlier_format', 'libc_not_checked',
    'libc_no_process', 'use_earlier_format', 'use_error_new',
    'use_error_both', 'use_error_moved', 'use_error_any_db',
    'use_error_one_side', 'use_error_partial', 'use_wrong_result',
    'use_back_changed', 'use_partial_unknown', 'use_not_checked',
    'use_back_not_checked', 'ctype_earlier_format',
    'ctype_characters_changed', 'ctype_bytes_changed',
    'euc_sequences_changed', 'euc_characters_changed', 'utf8_changed',
    'utf8_one_side', 'ctype_not_checked', 'euc_same', 'euc_ascii_same',
    'euc_not_checked', 'other_encoding', 'closing')


def step11_whole(bangs, verdicts, parts, codesets=(), in_part=(),
                 not_compared=()):
    """BANGS, the `!!` a test gives step 11, [(kind, data)], with those a run
    of VERDICTS, {name: (verdict, basis)}, of the checks PARTS
    (locale_order.stored_checks' parts), of IN_PART and of NOT_COMPARED gives
    besides and BANGS leaves out, in the order step 11 prints them, each as
    report_data.stored11 keeps it (CODESETS, {name: encoding}, lists the
    locales of one by encoding). In words of the tests' own: what the tool
    refuses a run without (report_data._called11) is not asked here. A run
    that calls for another kind, whose data a test must give, is refused by
    the tool."""
    out, codesets = list(bangs), dict(codesets)
    have = {k for k, _ in out}

    def add(there, kind, data=None):
        if there and kind not in have:
            out.extend([(kind, data or {})] * int(there))
    states = {s: {parts['control'][s].get(n, {}).get('state', 'absent')
                  for n in ('C', 'POSIX')} for s in ('old', 'new')}
    add(sum('not byte order' in x for x in states.values()),
        'control_failed')
    add(bool({'absent', 'not measured'} & (states['old'] | states['new'])),
        'control_not_checked')
    add(bool(not_compared), 'tables_not_compared')
    add(bool(in_part), 'measured_in_part')
    refused = sorted(n for n, (v, _) in verdicts.items() if v == 'refused')
    add(bool(refused), 'glibc_refused', {'locales': [
        {'name': n, 'categories': ['LC_COLLATE']} for n in refused]})
    add(any(v == 'only old' for v, _ in verdicts.values()),
        'not_on_new_machine')
    old_file = not parts['money']
    add(old_file, 'money_earlier_format')
    add(old_file, 'libc_earlier_format')
    use, ctype = parts['postgres_use'], parts['ctype']
    add('rows' not in use, 'use_earlier_format')
    said = {n for k, d in out if k in (
        'use_error_moved', 'use_error_any_db', 'use_error_one_side')
        for n in d.get('names') or [
            n for g in d.get('groups', ()) for n in g['names']]}
    errors = [(x['rows'][0]['before'], x['rows'][0]['now'])
              for x in use.get('rows', ()) if 'rows' in x
              and x['name'] not in said]
    add(('converts', 'error') in errors, 'use_error_new')
    add(('error', 'error') in errors, 'use_error_both')
    why = {}
    for x in use.get('rows', ()):
        if 'why' in x:
            why.setdefault(str(x['why']), {}).setdefault(
                codesets.get(x['name'], 'unknown'), []).append(x['name'])
    add(bool(why), 'use_not_checked', {'reasons': [{'groups': [
        {'encoding': cs, 'names': sorted(names)}
        for cs, names in sorted(by.items())]} for _, by in sorted(
            why.items())]})
    add('character_groups' not in ctype, 'ctype_earlier_format',
        {'side': 'both'})
    add(len(ctype.get('character_groups', ())), 'ctype_characters_changed')
    add(len(ctype.get('byte_groups', ())), 'ctype_bytes_changed')
    euc = ctype.get('euc', {})
    add(len(euc.get('character_groups', ())), 'euc_characters_changed')
    add(bool(euc.get('not_checked')), 'euc_not_checked')
    add(True, 'closing')
    return sorted(out, key=lambda b: STEP11_PRINTS.index(b[0]))


def codesets_of(verdicts, over=()):
    """The old machine's encoding of each locale of VERDICTS it holds, the
    changed ones aside (their groups give theirs), as run_store.write_step11
    takes them: UTF-8, but what OVER, {name: encoding}, gives."""
    import run_store as rs
    return {**{n: 'UTF-8' for n, x in verdicts.items()
               if x[0] != 'only new' and tuple(x) != rs.CHANGED}, **dict(over)}


def write_step11(db, sides, verdicts, groups=(), checks=None, bangs=(),
                 codesets=(), encoding='utf-8', in_part=(), not_compared=(),
                 sql=None):
    """SIDES and VERDICTS, {name: (verdict, basis)} as a test gives them,
    written into DB as step 11 writes them (run_store.write_step11): each
    changed locale a locale of the one group of GROUPS that holds it, or,
    where none does, of a group of its own that its sort table alone
    found (table_alone_group); a group of GROUPS that holds no changed
    locale is left out (one that holds a locale not changed besides,
    run_store's writer refuses); CHECKS, its checks as
    locale_order.stored_checks gives them, or, where None, those of a run
    whose verdicts are all a test writes (bare_checks); BANGS, its `!!` as
    run_store.write_step11 takes them, with those such a run always gives
    (step11_whole); CODESETS, codesets_of's OVER; ENCODING, its
    output's; what two `!!` give in part, whole (IN_PART,
    NOT_COMPARED), none by default; and SQL, what its SQL files test
    (locale_order.SqlFacts), None, by default, where not asked for them."""
    import run_store as rs
    changed = sorted(n for n, x in verdicts.items()
                     if tuple(x) == rs.CHANGED)
    out = [g for g in groups if set(g['locales']) & set(changed)]
    held = {n for g in out for n in g['locales']}
    out += [table_alone_group([n]) for n in changed if n not in held]
    checks = bare_checks(verdicts) if checks is None else checks
    rs.write_step11(db, sides, {n: x for n, x in verdicts.items()
                                if n not in changed},
                    codesets_of(verdicts, codesets), out, checks,
                    step11_whole(bangs, verdicts, checks['parts'],
                                 codesets_of(verdicts, codesets), in_part,
                                 not_compared), encoding, list(in_part),
                    list(not_compared), sql)


def _with_db(tmp, argv):
    """A run's database of its own in TMP (run_store.create), which the
    comparison ARGV writes what it writes of step 11 into as under audit.sh
    (glibc_locale_data.RUN_DB_ENV), so that every comparison's is read; with
    what step 0 wrote of two builds of its --tags, where it has them: audit.sh
    makes each tag of the build of its machine's file."""
    import run_store as rs
    db = os.path.join(tmp, 'run.sqlite')
    rs.create(db)
    argv = [str(x) for x in argv]
    if '--tags' in argv:
        i = argv.index('--tags')
        rs.write_step0(db, [(t, t + '-1.el9', None)
                            for t in argv[i + 1:i + 3]])
    return db


def step11_counts_held(report, summary, data, where, *, warnings, verdicts,
                       counts, findings, db, unread=None,
                       characters=None, sql_to=None):
    """What step 11 says of its checks and SQL files, DATA, {'checks',
    'sql', 'files'} as report_data draws them from the run's database
    (report_data.step11_stored, None where it wrote none), held on every
    comparison in two halves. report_data's readers, which audit.sh
    runs on the data at the end of a run, read it here too, against the
    run's `!!` (WARNINGS, step 11's warnings as the page's data holds them or,
    for a comparison on its own, step11_written's records under 'items', with
    no class nor title), its verdicts and its characters file (`characters`,
    its text, None where none was written), the report read or not. And where
    the report is read, the holders of this module hold the data to what
    test_locale_order's readers take from the text it printed:
    parse_report of its report (`report`) and parse_summary of its
    summary (`summary`, None where it wrote none). Which part each
    function below holds is said in its own docstring, not here, so that
    a check added below leaves nothing here to correct.
    VERDICTS, COUNTS and FINDINGS: the verdicts and the groups of what
    changed the run wrote into its database, and the counts and the
    findings drawn from its rows, as the page's data holds them
    (step11_drawn's verdicts, counts and findings), which report_data's
    readers hold the data to; None where it wrote none (the three come
    together, and DATA with them): VERDICTS None refused once a report was
    printed, as verdicts written with no report printed are. DB: that
    database, which the holders of the groups name.
    SQL_TO: the run's --sql-to, None where it was given none; what step
    11 says of its SQL files is held to it on every comparison
    (step11_sql_files_held).
    UNREAD is why the readers cannot read this
    report (a test whose locale names they cannot split): then the text
    is not read, and the data only by report_data's readers and
    step11_sql_files_held."""
    import report_data as rd
    printed = any(ln.startswith('Old machine: ')
                  for ln in report.split('\n'))
    if not printed and verdicts is not None:
        raise AssertionError(f'{where} wrote its verdicts and printed no '
                             'report')
    if verdicts is None:
        if printed:
            raise AssertionError(f'{where} printed a report and wrote no '
                                 'verdicts')
        return
    path = db
    c = counts
    checks = data['checks']
    # report_data's reader of the checks, which audit.sh runs only on
    # its own pairs: here on every comparison, the readers' or not.
    rd._checks(f'{where}: step11.checks', checks, c, warnings)
    # report_data's reader of each group's rows in the characters file,
    # on every comparison too (its sort tables through _findings below).
    fnd = findings
    if characters is not None:
        rows = [ln.split('\t') for ln in characters.split('\n')[2:]
                if ln and not ln.startswith('# ')]
        rd._table_rows_held(where, fnd['groups'], rows)
    rd._tables_held(where, fnd['groups'], warnings)
    # report_data's reader of how each group's pairs were compared,
    # against the run's `!!`, on every comparison too (each finding
    # through _findings below).
    rd._table_route_held(where, fnd['groups'], warnings)
    cm = data['checks']['charmaps']
    # report_data's readers that hold the data to the verdicts of the same
    # run, on every comparison too.
    basis = rd._verdicts_held(f'{where}: verdicts', verdicts, warnings)
    rd._closing_held(where, basis, warnings)
    rd._charmaps_held(f'{where}: checks.charmaps', cm, fnd['groups'],
                      basis, warnings)
    rd._counts_held(f'{where}: counts', c, verdicts)
    rd._findings(f'{where}: findings', fnd, verdicts)
    rd._warned_held(where, verdicts, fnd['groups'], warnings)
    if characters is not None:
        rd._ctype_labels_held(f'{where}: characters', checks, warnings,
                              rows)
    sql = data['sql']
    if sql['state'] == 'written':
        rd._sql_groups_held(f'{where}: sql.not_checked', sql['not_checked'],
                            fnd['groups'])
        rd._sql_also_held(f'{where}: sql.not_checked', sql['not_checked'],
                          warnings)
    step11_sql_files_held(sql, sql_to, path, where)
    if unread is not None:
        if not (isinstance(unread, str) and unread):
            raise AssertionError(f'no reason why {where} is not read')
        return
    import test_locale_order as t
    m = c['machines']
    totals = {'old': m['old']['locales'], 'changed': c['changed'],
              'unchanged': c['unchanged'],
              'partly': c['unchanged_as_far_as_measured'],
              'not measured': c['not_measured'], 'refused': c['refused'],
              'not on new': c['only_old']}
    r = t.parse_report(report)
    got = {'old': r['old'], 'new': r['new'],
           'changed': len({x for ch in r['changes'] for x in ch['names']}),
           'unchanged': r['unchanged'], 'totals': r['totals'],
           'not measured': len(r['unmeasured']), 'refused': len(r['refused']),
           'not on new': len(r['not_on_new']),
           'only new': len(r['only_new'])}
    want = {'old': (m['old']['label'], m['old']['locales']),
            'new': (m['new']['label'], m['new']['locales']),
            'changed': c['changed'], 'unchanged': c['unchanged'],
            'totals': totals, 'not measured': c['not_measured'],
            'refused': c['refused'], 'not on new': c['only_old'],
            'only new': c['only_new']}
    if got != want:
        raise AssertionError(f'{where} prints the counts {got!r}, the '
                             f"run's database gives {want!r}")
    if summary is not None:
        s = t.parse_summary(summary)
        got = {'machines': s['machines'], 'changed': len(s['changes']),
               'not known': len(s['refused']) + len(s['unmeasured'])
               + len(s['not_on_new']),
               'only new': len(s['only_new']),
               'totals': t.totals_of(s['totals'])}
        want = {'machines': (m['old']['label'], m['new']['label']),
                'changed': c['changed'],
                'not known': c['refused'] + c['not_measured']
                + c['only_old'],
                'only new': c['only_new'], 'totals': totals}
        if got != want:
            raise AssertionError(f'the summary of {where} prints the counts '
                                 f"{got!r}, the run's database gives "
                                 f'{want!r}')
    step11_names_held(r, s if summary is not None else None, verdicts,
                      warnings, path, where)
    files = (t.parse_characters(characters) if characters is not None
             else None)
    step11_groups_held(r, s if summary is not None else None, fnd, db,
                       where, files, characters)
    step11_table_held(r, s if summary is not None else None, fnd, db,
                      where, files)
    step11_checks_held(r, s if summary is not None else None, files,
                       data['checks'], path, where)
    step11_use_held(r, s if summary is not None else None, files,
                    data['checks']['postgres_use'], path, where)
    step11_ctype_held(r, s if summary is not None else None, files,
                      data['checks']['ctype'], warnings, path, where)
    step11_charmaps_held(r, s if summary is not None else None, files, cm,
                         warnings, path, where)
    step11_tables_only_held(r, s if summary is not None else None, files,
                            fnd['tables_only'], db, where)
    step11_sql_held(r, sql, sql_to, path, where)
    if summary is not None:
        step11_summary_bangs_held(r, s, warnings, path, where)


# What test_locale_order.warning_kind reads of each `!!` of the run's
# head (test_locale_order.HEAD_KINDS, which step11_summary_bangs_held holds
# to these keys).
HEAD_SAID = {'same_build': lambda d: 'same build',
             'machines_order_undetermined': lambda d: 'order unknown',
             'tag_names_no_release':
                 lambda d: f"{d['side'].upper()} tag unchecked",
             'version_names_no_release':
                 lambda d: f"{d['side'].upper()} file unchecked"}


def step11_summary_bangs_held(r, s, warnings, path, where):
    """The `!!` of step 11 the summary (S, parse_summary) repeats, each
    held by name to its record in the run's warnings: those it prints
    whole, which its checks lines read as the report's do (R,
    parse_report, whose blocks step11_written holds to the records), and
    those it prints in brief, each field to the data of its kind. The
    locales measured in part are compared in no order: the summary lists
    them by locale, the data by the charmap that lacks sequences."""
    import locale_order as lo
    import test_locale_order as t
    if set(HEAD_SAID) != set(t.HEAD_KINDS):
        raise AssertionError(f'HEAD_SAID reads {sorted(HEAD_SAID)}, step '
                             f'11 heads its run with {t.HEAD_KINDS}')
    items = [(i['kind'], i['data']) for i in warnings['items']]

    def one(kind):
        got = [d for k, d in items if k == kind]
        if len(got) > 1:
            raise AssertionError(f'{where}: {len(got)} `!!` {kind} in {path}')
        return got[0] if got else None

    def held(field, got, want):
        if got != want:
            raise AssertionError(f'{where}: the summary prints {field} '
                                 f'{got!r}, the `!!` of {path} {want!r}')
    held('the warnings', s['warnings'],
         [HEAD_SAID[k](d) for k, d in items if k in HEAD_SAID])
    held('the checks', s['checks'], r['checks'])
    d = one('tables_disagree')
    held('the tables that disagree',
         (s['disagree'], s.get('disagree_count')),
         ([lo.shown(x) for x in d['names']], len(d['names']) + d['more'])
         if d else ([], None))
    d = one('tables_not_used')
    held('the pairs not read from the tables', s['tables_not_used'],
         d['code'] if d else None)
    d = one('tables_not_compared')
    held('the locales not compared by their tables', s['not_compared'],
         {g['why']: ([lo.shown(x) for x in g['names']],
                     len(g['names']) + g['more']) for g in d['groups']}
         if d else {})
    d = one('partly_measured')
    held('the locales unchanged only as far as measured', s['partly'],
         [lo.shown(x['name']) for x in d['locales']] if d else [])
    d = one('measured_in_part')
    held('the locales measured in part', sorted(s['in_part']),
         sorted(lo.shown(x) for x in dict.fromkeys(
             x for g in d['groups'] for x in g['names'])) if d else [])
    want, by_bytes = [], []
    for k, d in items:
        if k == 'charmaps_machine_not_checked':
            side = ('either machine' if d['side'] == 'either'
                    else f"the {d['side']} machine")
            want.append((side, d['why'], 'unless the same table'
                         if d['tables_decide'] else None))
        elif k == 'charmaps_not_checked':
            side = d['side']
            want.append((side, None, {lo.shown(x): g['why']
                                      for g in d['groups']
                                      for x in g['names']}))
        else:
            continue
        if d['named_by_bytes']:
            by_bytes.append(side)
    held('the charmaps not checked', s['charmaps_unchecked'], want)
    held('the charmaps that name by bytes', s['charmaps_by_bytes'], by_bytes)


def step11_names_held(r, s, verdicts, warnings, path, where):
    """The names the report (R, parse_report) and the summary (S,
    parse_summary, None where none was written) list, held by name to
    what step 11 wrote of them, not by their number: the locales only on
    the new machine to the verdicts 'only new' and those not on the new
    machine to the verdicts 'only old' (VERDICTS); in the summary, the
    locales glibc refuses, each under where it is
    refused, and those that could not be measured, to the data of their
    `!!` (in the report the `!!` blocks print them, held to their data);
    and the "also, in PostgreSQL" line under each locale glibc refuses,
    that could not be measured or that is not on the new machine, in
    the report one per locale and in the summary one per list (the
    refused: one per place glibc refuses them, both machines, the old one
    or the new one, as refused_brief), to
    what locale_order.also_from says of the PostgreSQL names their `!!`
    write (postgres_data), none where it says nothing."""
    import test_locale_order as t
    import locale_order as lo
    if warnings['state'] != 'reported':
        raise AssertionError(f'{where}: no warnings of {path} to hold its '
                             'names to')
    bang = {it['kind']: it['data'] for it in warnings['items']
            if it['kind'] in ('glibc_refused', 'not_measured',
                              'not_on_new_machine')}
    by = {}
    for name, v in sorted(verdicts.items()):
        by.setdefault(v['verdict'], []).append(name)
    only_new = [lo.shown(x) for x in by.get('only new', [])]
    for text, got in (('report', r['only_new']),
                      ('summary', s and s['only_new'])):
        if not (text == 'summary' and s is None) and got != only_new:
            raise AssertionError(
                f'{where}: the {text} lists {got!r} only on the new '
                f'machine, the verdicts {only_new!r}')
    only_old = [lo.shown(x) for x in by.get('only old', [])]
    for text, got in (('report', r['not_on_new']),
                      ('summary', s and s['not_on_new'])):
        if not (text == 'summary' and s is None) and got != only_old:
            raise AssertionError(
                f'{where}: the {text} lists {got!r} as not on the new '
                f'machine, the verdicts {only_old!r}')

    def also(kind, names):
        pg = bang[kind]['postgres']
        said = lo.also_from(names, lo.postgres_entries(
            {x: pg[x] for x in names}))
        return t.parse_also(flat(said)) if said else None

    # The names each `!!` gives, kept by its kind, so that a locale
    # listed under another kind is refused by name.
    names = {kind: {lo.shown(x['name'] if isinstance(x, dict) else x):
                    (x['name'] if isinstance(x, dict) else x)
                    for x in bang.get(kind, {'locales': []})['locales']}
             for kind in ('glibc_refused', 'not_measured',
                          'not_on_new_machine')}
    got = {('glibc_refused', n): e['also'] for n, e in r['refused'].items()}
    got.update({('not_measured', n): e['also']
                for n, e in r['unmeasured'].items()})
    got.update({('not_on_new_machine', n): r['not_on_new_also'].get(n)
                for n in r['not_on_new']})
    for (kind, n), said in got.items():
        if n not in names[kind]:
            raise AssertionError(f'{where}: the report lists {n!r}, which '
                                 f'no {kind} `!!` of {path} names')
        want = also(kind, [names[kind][n]])
        if said != want:
            raise AssertionError(
                f'{where}: the report says {n!r} is also {said!r}, the '
                f'PostgreSQL names {path} gives it {want!r}')
    if s is None:
        return
    # The summary groups the refused by where glibc refuses them
    # (locale_order.refused_brief): on both machines a locale refused
    # on each, whatever categories each refuses (the data then names it
    # once a side), else on its one machine.
    sides = {}
    for x in bang.get('glibc_refused', {'locales': []})['locales']:
        sides.setdefault(x['name'], set()).add(x['side'])
    groups = {}
    for name, sd in sides.items():
        side = ('both' if 'both' in sd or {'old', 'new'} <= sd
                else next(iter(sd)))
        groups.setdefault(side, []).append(name)
    # Each refused locale by name, under where it is refused, in the
    # order printed.
    places = {'both': 'both machines', 'old': 'the old machine',
              'new': 'the new machine'}
    want = [(lo.shown(n), places[side]) for side in ('both', 'old', 'new')
            for n in groups.get(side, [])]
    if list(s['refused'].items()) != want:
        raise AssertionError(f'{where}: the summary lists the refused as '
                             f'{list(s["refused"].items())!r}, {path} '
                             f'{want!r}')
    want = [a for a in (also('glibc_refused', groups[side])
                        for side in ('both', 'old', 'new')
                        if side in groups) if a is not None]
    if s['refused_also'] != want:
        raise AssertionError(f'{where}: the summary says the refused are '
                             f'also {s["refused_also"]!r}, {path} gives '
                             f'{want!r}')
    # Those not measured by name, one name a locale, in the order
    # printed (those not on the new machine are held above).
    want = [lo.shown(n) for n in dict.fromkeys(
        x['name'] for x in bang.get('not_measured',
                                    {'locales': []})['locales'])]
    if s['unmeasured'] != want:
        raise AssertionError(f'{where}: the summary lists {s["unmeasured"]!r}'
                             f' as not measured, {path} {want!r}')
    for kind, key in (('not_measured', 'unmeasured_also'),
                      ('not_on_new_machine', 'not_on_new_also')):
        if kind not in bang:
            want = None
        else:
            # One name a locale, as the summary prints them: the data of
            # not_measured names a locale once per line it prints
            # (unmeasured_data).
            ls = bang[kind]['locales']
            want = also(kind, list(dict.fromkeys(
                x['name'] if isinstance(x, dict) else x for x in ls)))
        if s[key] != want:
            raise AssertionError(f'{where}: the summary says {kind} are '
                                 f'also {s[key]!r}, {path} gives {want!r}')


def step11_sql_files_held(sql, sql_to, path, where):
    """What step 11 says of its SQL files (locale_order.sql_data), as
    report_data draws it from the run's database PATH, against the run: written
    where it was given --sql-to (SQL_TO), not asked where it was not; and
    against the files themselves, read by confirm_sql: the encodings it
    wrote, each one's number of tests (its last line), and the entries no
    file checks, each file's own notes of them, in order."""
    import confirm_sql
    if sql_to is None:
        if sql != {'state': 'not asked'}:
            raise AssertionError(f'{where} was given no --sql-to and wrote '
                                 f'{sql!r} to {path}')
        return
    if not isinstance(sql, dict) or sql['state'] != 'written':
        raise AssertionError(f'{where} was given --sql-to and wrote {sql!r} '
                             f'to {path}')
    folder, base = os.path.split(sql_to)
    on_disk = sorted(n[len(base) + 1:-len('.sql')]
                     for n in os.listdir(folder or '.')
                     if n.startswith(base + '.') and n.endswith('.sql')
                     and re.fullmatch(r'[A-Z0-9_]+',
                                      n[len(base) + 1:-len('.sql')]))
    if [x['encoding'] for x in sql['files']] != on_disk:
        raise AssertionError(f'{where} wrote the SQL files of {on_disk}, '
                             f'{path} names {sql["files"]!r}')
    notes = ['not checked in PostgreSQL by this file: '
             + ', '.join(g['names']) + ': ' + g['why']
             for g in sql['not_checked']]
    for x in sql['files']:
        f = confirm_sql.Sql(f'{sql_to}.{x["encoding"]}.sql')
        said = [n for n in f.notes if n.startswith('not checked in ')]
        if f.tests != x['tests'] or said != notes:
            raise AssertionError(
                f'{sql_to}.{x["encoding"]}.sql holds {f.tests} test(s) and '
                f'{said!r}; {path} gives {x["tests"]} and {notes!r}')


def step11_sql_held(r, sql, sql_to, path, where):
    """What the report says of the SQL files, read by parse_report (R),
    against what report_data draws of them from the run's database PATH
    (SQL): each file's
    encoding, number of tests and name, in order; each entry no file
    checks, its line whole from its names and reason, and the line under
    it whole from its "also" words, or none; and no such block where the
    run was given no --sql-to (SQL_TO)."""
    got = r['sql']
    if sql_to is None:
        if got is not None:
            raise AssertionError(f'{where} prints SQL files it was not '
                                 'asked for')
        return
    want = {'files': [(x['encoding'], x['tests'],
                       f'{sql_to}.{x["encoding"]}.sql')
                      for x in sql['files']],
            'not_checked': ['Not checked in PostgreSQL by these files: '
                            + ', '.join(g['names']) + ': ' + g['why'] + '.'
                            for g in sql['not_checked']],
            'also_text': ['also, in PostgreSQL: ' + g['also']
                          if 'also' in g else None
                          for g in sql['not_checked']]}
    if got is None or {k: got[k] for k in want} != want:
        raise AssertionError(f'{where} prints of its SQL files {got!r}, '
                             f'{path} holds {want!r}')


def step11_tables_only_held(r, s, files, only, db, where):
    """The line on the locales step 11 could not measure that their sort
    table alone found unchanged, ONLY as drawn from what step 11 wrote into
    the run's database DB (findings['tables_only']), against the names the
    readers take from the
    report and the summary (the first LIST_LIMIT; the count the report
    prints is held to its names by parse_report, not to the data) and from
    the characters file's note (every one)."""
    import locale_order as lo
    names = [lo.shown(x) for x in only]
    shown = names[:lo.LIST_LIMIT]
    for what, got in (('report', r['tables_only']),
                      ('summary', s['tables_only'] if s is not None else None),
                      ('characters file',
                       files.tables_only if files is not None else None)):
        if got is None:
            continue
        want = names if what == 'characters file' else shown
        if got != want:
            raise AssertionError(f'{where}: the {what} names {got!r} '
                                 f'unchanged by their tables alone, {db} '
                                 f'holds {want!r}')


def step11_charmaps_held(r, s, files, cm, warnings, path, where):
    """The line without `!!` on the character sets, as report_data draws
    it from step 11's verdicts, groups and `!!` in the run's database
    PATH (report_data._charmaps_drawn), against what check_kind reads of
    the report,
    the summary (S None where none was written) and the characters
    file's notes (FILES None where none was written): none where the
    data says 'not checked', else its counts and C and POSIX aside; and
    the closing, as the readers take it from the three, the text of the
    state step 11's warnings hold."""
    import locale_order as lo
    if cm['state'] == 'not checked':
        want = []
    elif cm['state'] == 'not needed':
        want = [('charmaps', {'needed': False, 'by_table': cm['by_table'],
                              'builtin': cm['builtin']})]
    else:
        want = [('charmaps', dict({'checked': cm['checked']},
                                  **({'by_table': cm['by_table']}
                                     if cm['by_table'] else {}),
                                  builtin=cm['builtin']))]
    closing = [i['data']['state'] for i in warnings['items']
               if i['kind'] == 'closing']
    # Written out here, not read from lo.CLOSINGS (_closed_words).
    text = {'plain': lo.CLOSING, 'tables': lo.CLOSING_TABLES,
            'mixed': lo.CLOSING_MIXED}[closing[0]] if closing else None
    for what, checks, said in (
            ('report', r['checks'], r['closing']),
            ('summary', s['checks'] if s is not None else None,
             s['closing'] if s is not None else None),
            ('characters file', files.checks if files is not None else None,
             files.closing if files is not None else None)):
        if checks is None:
            continue
        got = [x for x in checks if x[0] == 'charmaps']
        if got != want:
            raise AssertionError(f'{where}: the {what} prints the character '
                                 f'sets as {got!r}, {path} holds {want!r}')
        if text is not None and said != text:
            raise AssertionError(f'{where}: the {what} closes with {said!r}, '
                                 f'the warnings hold {closing!r}')


# The control's words for C or POSIX not checked on a side (control_texts),
# and the words of why a machine's processes were not all checked
# (libc_why), the tests' own.
CONTROL_SAID = {'not in the file': '{name} is not in the {side} file',
                'not measured': '{name} could not be measured on the {side} '
                                'machine ({error})'}


def _libc_why_said(n):
    why = list(n['machine'])
    why += [f'{x["count"]} of {x["processes"]} process(es) named '
            f'{" or ".join(x["looked_for"])} {x["reason"]}'
            for x in n['named']]
    if n['unnamed']:
        why.append(f'the name of {n["unnamed"]} other process(es) could not '
                   'be read')
    return '; '.join(why)


def _checks_said(c, where):
    """[(kind, data)]: what check_kind reads of the control's, the
    decimals of money's and the PostgreSQL processes' lines, as the
    checks C step 11 wrote say it, in no particular order."""
    out = []
    ctl = c['control']
    for side in ('old', 'new'):
        names = [n for n in ('C', 'POSIX')
                 if ctl[side][n]['state'] == 'not byte order']
        if names:
            out.append(('control', {'failed': side.upper(), 'names': names}))
    unknown = [CONTROL_SAID[x['state']].format(name=n, side=side.upper(),
                                               error=x.get('error'))
               for side in ('old', 'new') for n in ('C', 'POSIX')
               for x in [ctl[side][n]] if x['state'] in CONTROL_SAID]
    if unknown:
        out.append(('control', {'unknown': '; '.join(unknown)}))
    if all(x['state'] == 'byte order' for s in ctl.values()
           for x in s.values()):
        out.append(('control', {'held': True}))
    m = c['money']
    if m['state'] == 'earlier format':
        out.append(('money', {'earlier': ['OLD', 'NEW'] if m['side'] == 'both'
                              else [m['side'].upper()]}))
    else:
        if m['changed']:
            out.append(('money', {'changed': {
                x['name']: [x['old'], x['new']] for x in m['changed']}}))
        if m['not_checked']:
            unknown = {}
            for x in m['not_checked']:
                unknown.setdefault(x['name'], {})[x['side']] = x['why']
            out.append(('money', {'unknown': unknown}))
        if not m['changed']:
            out.append(('money', {'same': m['compared']}))
    lc = c['postgres_libc']
    earlier = [s.upper() for s in ('old', 'new')
               if lc[s]['state'] == 'earlier format']
    if earlier:
        out.append(('libc', {'earlier': earlier}))
    for s in ('old', 'new'):
        p = lc[s]
        if p['state'] == 'earlier format':
            continue
        S = s.upper()
        if p['replaced']:
            out.append(('libc', {'side': S, 'replaced': True}))
        if p['stale']:
            out.append(('libc', {'side': S, 'stale': p['stale']}))
        if p['other']:
            out.append(('libc', {'side': S, 'other': p['other']}))
        why = _libc_why_said(p['not_checked'])
        if why:
            out.append(('libc', {'side': S, 'why': why}))
        if p['result'] in ('clean', 'no process found'):
            # check_kind reads these two lines with the names step 11
            # looks for written out.
            if p['looked_for'] != ['postgres', 'postmaster']:
                raise AssertionError(f'{where}: the {s} machine looked for '
                                     f'{p["looked_for"]!r}')
            out.append(('libc', {'side': S, 'clean': p['processes']}
                        if p['result'] == 'clean' else
                        {'side': S, 'none': True}))
    if lc['note']:
        out.append(('libc', {'note': True}))
    return out


def _checks_read(found):
    """check_kind's (kind, data) of the three checks, as _checks_said
    gives them: the control's reasons not checked joined again, each
    money change a list."""
    out = []
    for kind, data in found:
        if kind not in ('control', 'money', 'libc'):
            continue
        if kind == 'control' and 'unknown' in data:
            data = {'unknown': '; '.join(data['unknown'])}
        if kind == 'money' and 'changed' in data:
            data = {'changed': {k: list(v)
                                for k, v in data['changed'].items()}}
        out.append((kind, data))
    return out


def step11_checks_held(r, s, files, checks, path, where):
    """step 11's checks beside the order, as it wrote them into the run's
    database PATH (control_data, money_data, libc_data, as report_data
    draws them), against what check_kind reads
    of the report (parse_report), of the summary (parse_summary; S None
    where none was written) and of the characters file's notes
    (parse_characters; FILES None where none was written): the same
    lines, each with the same states, counts, sides and reasons."""
    want = sorted(json.dumps(x, sort_keys=True)
                  for x in _checks_said(checks, where))
    for text, found in (('report', r['checks']),
                        ('summary', s['checks'] if s is not None else None),
                        ('characters file',
                         files.checks if files is not None else None)):
        if found is None:
            continue
        got = sorted(json.dumps(x, sort_keys=True)
                     for x in _checks_read(found))
        if got != want:
            raise AssertionError(f'{where}: the {text} prints the checks '
                                 f'{got!r}, {path} holds {want!r}')


# The rows of the characters file on upper(), lower() and ILIKE, and the
# words the tests give each machine and an escape of a reason (the tests'
# own, beside locale_order's).
USE_ROW_FINDINGS = ('upper/lower/ILIKE error', 'upper/lower/ILIKE not checked',
                    'upper/lower/ILIKE group', 'upper/lower back not checked',
                    'upper/lower back group', 'upper/lower back error',
                    'upper/lower back changed')
USE_WHERE = {'both': 'on both machines', 'old': 'on the old machine',
             'new': 'on the new machine'}
USE_ESCAPES = {9: '\\t', 10: '\\n', 13: '\\r', 92: '\\\\'}


def _use_measured(before, now):
    if 'not measured' not in (before, now):
        return USE_WHERE['both']
    return USE_WHERE['old' if now == 'not measured' else 'new']


def _use_spaced(h):
    return ' '.join(f'{b:02X}' for b in bytes.fromhex(h))


def _use_rows_said(u):
    """{locales: [row]}: the rows parse_characters reads of upper(),
    lower() and ILIKE, as step 11's data U say them."""
    out = {}

    def row(key, finding, **kw):
        r = {'finding': finding, 'how': None, 'test': None, 'before': None,
             'now': None, 'measured': None}
        r.update(kw)
        out.setdefault(key, []).append(r)
    for x in u.get('rows', []):
        if x['kind'] == 'not checked':
            row((x['name'],), 'upper/lower/ILIKE not checked',
                why=x['why'].translate(USE_ESCAPES))
            continue
        for r in x['rows']:
            row((x['name'],), 'upper/lower/ILIKE error',
                chars=[r['char']] if 'char' in r else [],
                bytes=_use_spaced(r['bytes']), before=r['before'],
                now=r['now'], measured=_use_measured(r['before'], r['now']))
    for i, g in enumerate(u.get('groups', []), 1):
        label = f'upper_lower_ILIKE_group_{i}'
        row(tuple(g['names']), 'upper/lower/ILIKE group', label=label,
            encoding=g['encoding'])
        for h, b, n in sorted(((bytes.fromhex(h), s['before'], s['now'])
                               for s in g['sequences'] for h in s['bytes'])):
            row((label,), 'upper/lower/ILIKE error', chars=[],
                bytes=_use_spaced(h.hex()), before=b, now=n,
                measured=_use_measured(b, n))
    for i, g in enumerate(u.get('back_groups', []), 1):
        label = f'upper_lower_back_group_{i}'
        row(tuple(g['names']), 'upper/lower back group', label=label,
            encoding=g['encoding'])
        for c in g['characters']:
            how = '; '.join(
                f"{t['fn']}(): U+{t['to']:04X}"
                + (' (itself)' if t['to'] == c['char'] else '')
                + f", which glibc's converter of {g['encoding']} does not "
                  'turn back into bytes' for t in c['through'])
            row((label,), 'upper/lower back error', chars=[c['char']],
                how=how, before=c['before'], now=c['now'],
                measured=_use_measured(c['before'], c['now']))

    def side(x):
        return (_use_spaced(x['bytes']) if x['state'] == 'bytes'
                else x['state'])
    for x in u.get('back_changed', []):
        for c in x['characters']:
            row((x['name'],), 'upper/lower back changed', chars=[c['char']],
                how=f"bytes {side(c['old'])} -> {side(c['new'])}",
                measured=USE_WHERE['both'])
    for x in u.get('part_unknown', []):
        row((x['name'],), 'upper/lower/ILIKE not checked',
            why='whether part of the text gives an error: not known '
                + USE_WHERE[x['side']])
    for x in u.get('back_not_checked', []):
        row((x['name'],), 'upper/lower back not checked',
            why=('whether glibc reads all the text as it is, and '
                 if x['utf8'] else '')
            + 'whether the result converts back to bytes: not known '
            + USE_WHERE[x['side']])
    return out


def step11_use_held(r, s, files, u, path, where):
    """step 11's data on upper(), lower() and ILIKE (use_texts), as it
    wrote them into the run's database PATH (as report_data draws them),
    against what check_kind reads of the line on what
    converts and of the line on what converts back, in the report, the
    summary and the characters file's notes, and against every row
    parse_characters reads of them (S, FILES None where not written)."""
    want = []
    if u['state'] == 'checked':
        d = {'converts': u['converts'], 'one byte': u['one_byte'],
             'left out': {n: g['encoding'] for g in u['left_out']
                          for n in g['names']}}
        if u['elsewhere']:
            d['elsewhere'] = u['elsewhere']
        want.append(d)
    if u['state'] != 'not checked' and u['back']:
        want.append({'back': {n: g['encoding'] for g in u['back']
                              for n in g['names']}})
    want = sorted(json.dumps(x, sort_keys=True) for x in want)
    for text, found in (('report', r['checks']),
                        ('summary', s['checks'] if s is not None else None),
                        ('characters file',
                         files.checks if files is not None else None)):
        if found is None:
            continue
        got = sorted(json.dumps(d, sort_keys=True) for k, d in found
                     if k == 'use' and ('converts' in d or 'back' in d))
        if got != want:
            raise AssertionError(f'{where}: the {text} prints {got!r}, '
                                 f'{path} holds {want!r}')
    if files is not None:
        got = {k: [x for x in rows if x['finding'] in USE_ROW_FINDINGS]
               for k, rows in files.items()}
        got = {k: v for k, v in got.items() if v}
        said = _use_rows_said(u)
        if got != said:
            keys = sorted(set(got) | set(said))
            bad = next(k for k in keys if got.get(k) != said.get(k))
            raise AssertionError(f'{where}: the characters file prints the '
                                 f'rows {got.get(bad)!r} under {bad!r}, '
                                 f'{path} holds {said.get(bad)!r}')



# What check_kind reads of the lines without `!!` this data prints: the
# same, the built-in locales and those of another encoding (the one on EUC
# compared for ASCII alone is read by its own keys, in step11_ctype_held).
CTYPE_SAID_KEYS = ({'same', 'count', 'other', 'utf8'}, {'builtin'},
                   {'elsewhere', 'with euc'})
# The words the tests give a side of a locale whose character rules were
# not checked (the tests' own, beside locale_order's).
CTYPE_WHERE = {'both': 'both machines', 'old': 'old machine',
               'new': 'new machine'}


def _ctype_how(how, own):
    """What parse_characters reads of an LC_CTYPE changed row's 'how'
    ('upper: itself -> U+A7C5; classes: none -> alpha alnum'), as the
    data writes a change: OWN, the row's own character or byte, for
    'itself'; each class list, [] for 'none'."""
    out = {}
    for part in how.split('; '):
        k, v = part.split(': ', 1)
        a, b = v.split(' -> ')
        if k == 'classes':
            out[k] = {'old': [] if a == 'none' else a.split(' '),
                      'new': [] if b == 'none' else b.split(' ')}
        else:
            out[k] = {'old': own if a == 'itself' else a,
                      'new': own if b == 'itself' else b}
    return out


def step11_ctype_held(r, s, files, c, warned, path, where):
    """step 11's data on the character rules (ctype_texts, euc_texts,
    utf8_texts), as it wrote them into the run's database PATH (as
    report_data draws them), against what check_kind reads
    of the lines on what is the same, what is not compared and what was
    compared for ASCII alone in EUC, in the report, the summary and the
    characters file's notes; and against every group parse_characters
    reads, in the order the file numbers them (characters, bytes, EUC by
    their locales with the byte sequences before the characters, UTF-8),
    each row of each from the data or from its `!!` (WARNED), and every
    row of a locale not checked (S, FILES None where not written)."""
    import locale_order as lo
    want = []
    if c['state'] == 'compared':
        lines = c['lines']

        def count(*kinds):
            return sum(1 for v in lines.values() if v in kinds)
        for what, key, kinds in (('character', 'character_groups', ('utf8',)),
                                 ('byte', 'byte_groups',
                                  ('utf8', 'other encoding', 'euc'))):
            same = count(*kinds) - sum(len(g['names']) for g in c[key])
            if same:
                want.append({'same': what, 'count': same,
                             'other': bool(c[key]),
                             'utf8': what == 'character'})
        builtin = [n for n in ('C', 'POSIX') if lines.get(n) == 'built in']
        if builtin:
            want.append({'builtin': builtin})
        if count('other encoding', 'euc'):
            want.append({'elsewhere': count('other encoding', 'euc'),
                         'with euc': bool(count('euc'))})
        # The lines on EUC compared for ASCII alone (no `!!`).
        want += [{'euc ascii': x['side'], 'same': False,
                  'names': {n: g['encoding'] for g in x['groups']
                            for n in g['names']}}
                 for x in c['euc']['ascii_alone']]
    want = sorted(json.dumps(x, sort_keys=True) for x in want)
    for text, found in (('report', r['checks']),
                        ('summary', s['checks'] if s is not None else None),
                        ('characters file',
                         files.checks if files is not None else None)):
        if found is None:
            continue
        got = sorted(json.dumps(d, sort_keys=True) for k, d in found
                     if k == 'ctype' and (set(d) in CTYPE_SAID_KEYS or (
                         'euc ascii' in d and not d['same'])))
        if got != want:
            raise AssertionError(f'{where}: the {text} prints {got!r}, '
                                 f'{path} holds {want!r}')
    if files is None:
        return
    bangs = {}
    if warned['state'] == 'reported':
        for item in warned['items']:
            bangs.setdefault(item['kind'], []).append(item['data'])

    def changed_rows(g, unit):
        said = []
        each = [dict({k: v for k, v in e.items() if k != unit + 's'},
                     **{unit: u}) for e in g['changes']
                for u in e[unit + 's']]
        for x in sorted(each, key=lambda x: int(
                x[unit][2:] if unit == 'char' else x[unit], 16)):
            change = {k: v for k, v in x.items()
                      if k not in (unit, 'classified')}
            own = x[unit]
            said.append((own if unit == 'char' else f'byte {own}', change,
                         ('classified' if x['classified'] else
                          'not classified') if unit == 'char' else '-'))
        return said

    def sequence_rows(d, measured):
        return [(f"bytes {x['bytes']}", f"{x['old']} -> {x['new']}",
                 measured) for x in d['sequences']]
    # Every group the file names, in the order it numbers them: of
    # characters, of bytes, of EUC (by their locales, the byte sequences
    # converted before the characters), of UTF-8.
    groups = []
    if c['state'] == 'compared':
        for what, key, unit in (('character', 'character_groups', 'char'),
                                ('byte', 'byte_groups', 'byte')):
            groups += [(tuple(g['names']), what, changed_rows(g, unit))
                       for g in c[key]]
        euc = [(sorted(n for x in d['groups'] for n in x['names']), 0,
                'byte sequence', sequence_rows(d, 'on both machines'))
               for d in bangs.get('euc_sequences_changed', [])]
        euc += [(g['names'], 1, 'character', changed_rows(g, 'char'))
                for g in c['euc']['character_groups']]
        groups += [(tuple(n), what, rows)
                   for n, _, what, rows in sorted(euc, key=lambda x: x[:2])]
    for kind in ('utf8_changed', 'utf8_one_side'):
        groups += [(tuple(c['utf8']['names']), 'byte sequence',
                    sequence_rows(d, 'on both machines' if 'side' not in d
                                  else f"on the {d['side']} machine"))
                   for d in bangs.get(kind, [])]
    # The label each group's `!!` keeps (locale_order) is the one this
    # numbering gives it, of the same kind of group, in the order printed.
    kept = [(item['data']['label'], item['kind'])
            for item in (warned['items'] if warned['state'] == 'reported'
                         else ()) if 'label' in item['data']]
    of = {'ctype_characters_changed': 'character',
          'ctype_bytes_changed': 'byte',
          'euc_sequences_changed': 'byte sequence',
          'euc_characters_changed': 'character',
          'utf8_changed': 'byte sequence', 'utf8_one_side': 'byte sequence'}
    if warned['state'] == 'reported' and \
            [(lb, of.get(k)) for lb, k in kept] != [
                (f'LC_CTYPE_group_{i}', what)
                for i, (_, what, _) in enumerate(groups, 1)]:
        raise AssertionError(f'{where}: the `!!` keep the labels {kept!r}, '
                             f'{path} numbers {len(groups)} group(s)')
    for i, (names, what, said) in enumerate(groups, 1):
        label = f'LC_CTYPE_group_{i}'
        if files.ctype_groups.get(label) != (names, what):
            raise AssertionError(
                f'{where}: the characters file names {label} '
                f'{files.ctype_groups.get(label)!r}, {path} holds '
                f'{(names, what)!r}')
        if what == 'byte sequence':
            got = [(row['chars'], row['how'], row['measured'])
                   for row in files.get((label,), [])
                   if row['finding'] == 'LC_CTYPE converted']
        else:
            got = [(row['chars'],
                    _ctype_how(row['how'], row['chars'] if what == 'character'
                               else row['chars'][5:]),
                    row['before'])
                   for row in files.get((label,), [])
                   if row['finding'] == 'LC_CTYPE changed']
        if got != said:
            bad = next((a, b) for a, b in zip(got + [None] * len(said),
                                              said + [None] * len(got))
                       if a != b)
            raise AssertionError(f'{where}: the characters file prints '
                                 f'under {label} {bad[0]!r}, {path} '
                                 f'holds {bad[1]!r}')
    # No group more: where step 11 did not report its warnings, the
    # groups their `!!` give are not known here.
    if warned['state'] == 'reported' and set(files.ctype_groups) != {
            f'LC_CTYPE_group_{i}' for i in range(1, len(groups) + 1)}:
        raise AssertionError(f'{where}: the characters file names the groups '
                             f'{sorted(files.ctype_groups)!r}, {path} and '
                             f'the `!!` hold {len(groups)}')
    # Every locale with a row not checked: those on that line, whose rows
    # the `!!` gives, and those the data on EUC give, with their rows.
    rowed = {k[0] for k, rows in files.items()
             if len(k) == 1 and any(row['finding'] == 'LC_CTYPE not checked'
                                    for row in rows)}
    names = sorted(n for n, v in c.get('lines', {}).items()
                   if v == 'not checked')
    held = {}
    for x in c.get('euc', {}).get('not_checked', []):
        held.setdefault(x['name'], []).append(
            f"{CTYPE_WHERE[x['side']]}: {x['why']}".translate(
                lo.TEXT_ESCAPES))
    if set(names) & set(held) or sorted(rowed) != sorted(set(names)
                                                         | set(held)):
        raise AssertionError(f'{where}: the characters file has rows not '
                             f'checked of {sorted(rowed)!r}, {path} holds '
                             f'{names!r} and {sorted(held)!r}')
    got = {n: [row['why'] for row in files.get((n,), [])
               if row['finding'] == 'LC_CTYPE not checked'] for n in held}
    if got != held:
        raise AssertionError(f'{where}: the characters file prints the rows '
                             f'not checked {got!r}, {path} holds {held!r}')
    if warned['state'] != 'reported':
        return
    told = {}
    for item in warned['items']:
        if item['kind'] == 'ctype_not_checked':
            for x in item['data']['locales']:
                told.setdefault(x['name'], []).append(
                    f'{CTYPE_WHERE[x["side"]]}: {x["why"]}'.translate(
                        lo.TEXT_ESCAPES))
    got = {n: [row['why'] for row in files.get((n,), [])
               if row['finding'] == 'LC_CTYPE not checked'] for n in names}
    if got != {n: told.get(n) for n in names}:
        raise AssertionError(f'{where}: the characters file prints the rows '
                             f'not checked {got!r}, the `!!` say {told!r}')


def _codeset_label(cs):
    # heading()'s label of a locale's two encodings, 'unknown' as data
    # writes a codeset it did not read.
    a, b = (None if x == 'unknown' else x for x in (cs['old'], cs['new']))
    if a == b:
        return a or 'encoding unknown'
    return f'{a or "encoding unknown"} before, {b or "unknown"} now'


def _also_of(names, locales):
    """What parse_also reads of the 'also, in PostgreSQL' line of the
    locales NAMES, from their entries of step 11's data (None where the
    line has nothing to say)."""
    aliases, spellings, who = {}, [], {'anywhere': [], 'superuser': []}
    spelt = []
    for x in sorted(names):
        cs = locales[x]['codeset']['old']
        p = locales[x]['postgres']
        if p['alias'] != 'none':
            aliases.setdefault(cs, []).append(p['alias'])
        sp = p['spelling']
        if p['reach'] == 'superuser':
            if sp != 'none' and sp not in names:
                spelt.append(sp)
        elif sp != 'none' and sp not in names and sp not in spellings:
            spellings.append(sp)
        if p['reach'] != 'imported':
            who[p['reach']].append(x)
    out = {'aliases': aliases, 'spellings': spellings}
    for reach, group in who.items():
        if not group:
            continue
        if len(group) < len(names):
            w = ', '.join(group)
        else:
            w = 'this name' if len(group) == 1 else 'these names'
        out[reach] = [w] if reach == 'anywhere' else [(w, spelt)]
    return out if (aliases or spellings or len(out) > 2) else None


# How the outputs say each relation step 11's data write
# (locale_order.relation_state), and each side a chain is measured on: the
# tests' own words, so that a state printed with another's words is seen.
RELATION_SAID = {
    'not at all': 'not at all (the bytes decide)', 'told apart': 'told apart',
    'less than letters': 'by less than a letter',
    'less than accents': 'by less than an accent',
    'less than case': 'by less than case',
    'letters': 'as different letters', 'accents': 'like an accent',
    'case': 'by case',
    'letters or accents': 'as different letters or like an accent',
    'accents or case': 'like an accent or by case',
    'letters or accents or case':
        'as different letters or like an accent or by case',
    # Read from the sort tables (locale_order.table_state).
    **{f'table {k}': f'at level {k}' for k in range(1, 5)},
    **{f'table {k} start': f'at level {k}, one the beginning of the other'
       for k in range(1, 5)},
    'bytes': 'by their bytes',
    'bytes start': 'by their bytes, one the beginning of the other'}
SIDE_SAID = {'both': 'on both machines',
             'old': 'on the old machine; the new one by the characters '
                    'between',
             'new': 'on the new machine; the old one by the characters '
                    'between',
             'table': "read from both machines' sort tables"}


def _probes_said(levels, text, escapes=None):
    """Whether TEXT is how the outputs print one machine's probe pairs
    LEVELS (locale_order.probe_data): each level in its place, a pair's
    strings each as the character itself or its code point, or its bytes;
    the whole line, both ends anchored. ESCAPES, the characters file's."""
    def one(t):
        if t.startswith('U+'):
            ch = chr(int(t[2:], 16))
            if escapes:
                ch = ch.translate(escapes)
            return f'(?:{re.escape(ch)}|{re.escape(t)})'
        return re.escape(t)
    parts = []
    for word, x in zip(('letters', 'accent', 'case'), levels):
        if x['state'] == 'pair':
            parts.append(re.escape(word + ' ') + one(x['pair'][0]) + '/'
                         + one(x['pair'][1])
                         + (re.escape(' from the end') if x['from_the_end']
                            else ''))
        else:
            parts.append(re.escape(f'{word} {x["state"]}'))
    return re.fullmatch(', '.join(parts), text) is not None


def _in_bytes(e, codeset, where):
    """A string of the characters file (an int, a code point, or its
    bytes) as bytes in CODESET."""
    if isinstance(e, bytes):
        return e
    try:
        return chr(e).encode(codeset)
    except (LookupError, UnicodeError, TypeError) as x:
        raise AssertionError(f'{where}: U+{e:04X} in {codeset!r}: {x}')


def one_relation(before, now):
    """Whether two table states, the old machine's and the new one's, are
    one relation: the same state, or a machine that compares bytes against
    a table's level 1 (level 0 of both), with "start" on both or neither."""
    return before == now or {before, now} in (
        {'bytes', 'table 1'}, {'bytes start', 'table 1 start'})


def one_relation_said(before, now):
    """The words of one relation as the report, the characters file and
    the page say it inside "the same on both machines": the state's, or
    each machine's where the two states differ."""
    import locale_order as lo
    if before == now:
        return lo.RELATION_WORDS[now]
    return (f'on the old machine {lo.RELATION_WORDS[before]}; on the new '
            f'machine {lo.RELATION_WORDS[now]}')


def table_test_fits(h0, h1, a, b, differs):
    """Whether H0 against H1 is a test text of the pair A, B as step 11
    writes one from the tables: each string with one text after it, or
    each with one text before it (table_witness); or p+a+s against p+b+s,
    the same p and s on both sides, cut at the same place (the decision's
    and the search's witness); or, where the pair's relation DIFFERS on
    the two machines, one of the two with text after it against the other
    alone (a+u against b, a against b+u: table_pair_text). Never the pair
    alone."""
    if h0 == a and h1 == b:
        return False
    if differs and ((h1 == b and h0.startswith(a) and h0 != a) or (
            h0 == a and h1.startswith(b) and h1 != b)):
        return True
    if h0 == a or h1 == b:
        return False
    if (h0.startswith(a) and h1.startswith(b)) or (
            h0.endswith(a) and h1.endswith(b)):
        return True
    for i in range(len(h0) - len(a) + 1):
        if (h0[i:i + len(a)] == a
                and h1 == h0[:i] + b + h0[i + len(a):]):
            return True
    return False


def step11_levels_held(f, details, brief, rows, where, codeset=None):
    """Step 11's probes changed, left out and told apart of one change
    (F, {kind: data}) against what test_locale_order's readers take from
    its text: DETAILS, parse_details of its lines in the report (or the
    change parse_report gives), BRIEF, parse_brief of its phrase in the
    summary, ROWS, its rows of parse_characters; BRIEF and ROWS None where
    that output was not written. The probe pairs of each machine, each
    line whole; the levels compared and those no pair measured; the pairs
    told apart differently, counted, and each named with how it was told
    apart before and now where the report lists them; and in the
    characters file every chain of neighbours whole and in order, with
    its test pair rebuilt from its level and the old machine's probe
    pairs, or, for a chain read from the sort tables, its test of two
    whole strings, each the chain's first pair with one text after it or
    before it, in bytes of CODESET, the group's on the old machine."""
    import test_locale_order as t
    import locale_order as lo
    pc, left, ta = (f.get(k) for k in ('probes changed', 'left out',
                                       'told apart'))
    want = {'compared': None, 'not_measured': None, 'pairs': None,
            'pairs_count': None}
    if left:
        want['compared'] = left['compared']
        if not pc:
            want['not_measured'] = left['left_out']
    table = bool(ta) and ta['compared'] == ['table']
    if table and (left or pc):
        raise AssertionError(f'{where}: pairs read from the sort tables, '
                             'and the measured test pairs changed or left '
                             'out beside them')
    if ta:
        # What told apart compares is printed only where a level is left
        # out; else it is every level the old machine has a pair for; read
        # from the sort tables, the tables.
        compared = (['table'] if table else left['compared'] if left else
                    [e['level'] for e in ta['probes'] if e['state'] == 'pair'])
        if ta['compared'] != compared:
            raise AssertionError(f'{where}: told apart compares '
                                 f'{ta["compared"]!r}, the text {compared!r}')
        if pc and ta['probes'] != pc['before']:
            raise AssertionError(f'{where}: told apart takes other probe '
                                 'pairs than the old machine printed')
        want['pairs_count'] = ta['count']
        if ta['listed'] == 'each':
            want['pairs'] = [(t.element(p['strings'][0]),
                              t.element(p['strings'][1]),
                              RELATION_SAID[p['before']],
                              RELATION_SAID[p['now']])
                             for p in ta['pairs']]
    got = {k: details.get(k) for k in want}
    if got != want:
        raise AssertionError(f'{where}: the report prints the levels and '
                             f'pairs as {got!r}, the data hold {want!r}')
    # The pairs listed say which way they were read, in that way's words.
    if ta and ta['listed'] == 'each' and \
            details.get('from_tables') is not table:
        raise AssertionError(f'{where}: the report lists pairs read '
                             f'{"from the tables" if table else "by the probes"}'
                             f' in the words of the other way')
    said = details.get('probes')
    if (said is not None) != bool(pc) or pc and not all(
            _probes_said(pc[k], x) for k, x in zip(('before', 'now'), said)):
        raise AssertionError(f'{where}: the report prints the probe pairs '
                             f'as {said!r}, the data hold {pc!r}')
    if brief is not None:
        want_b = {'probes': bool(pc), 'compared': want['compared'],
                  'pairs_count': want['pairs_count'],
                  'pairs': ([p[:2] for p in want['pairs']]
                            if want['pairs'] is not None else None)}
        got = {k: brief.get(k) for k in want_b}
        if got != want_b:
            raise AssertionError(f'{where}: the summary prints the levels and '
                                 f'pairs as {got!r}, the data hold {want_b!r}')
    if rows is None:
        return
    said = [r['probes'] for r in rows if r['finding'] == 'pairs changed']
    if len(said) != bool(pc) or pc and not all(
            _probes_said(pc[k], x, lo.TEXT_ESCAPES)
            for k, x in zip(('before', 'now'), said[0])):
        raise AssertionError(f'{where}: the characters file prints the '
                             f'probe pairs as {said!r}, the data hold {pc!r}')
    said = [r['levels'] for r in rows if r['finding'] == 'not compared']
    if said != ([left['left_out']] if left else []):
        raise AssertionError(f'{where}: the characters file leaves out '
                             f'{said!r}, the data {left!r}')

    def chain_row(c):
        s = [e for a, b in c['runs']
             for e in t.run_elements(t.element(a), t.element(b))]
        x = c['test']
        if x['state'] == 'none':
            test = before = now = None
        elif table:
            # Two whole strings, the chain's first pair with text beside it
            # (table_test_fits): the texts are in no data, so the file's
            # own are taken where they fit.
            got = next((r['test'] for r in rows
                        if r['finding'] == 'told apart differently'
                        and r['chars'] == s), None)
            if codeset is None:
                raise AssertionError(f'{where}: a chain read from the '
                                     'tables, and no codeset to read its '
                                     'test in')
            a_, b_ = (_in_bytes(e, codeset, where) for e in s[:2])
            h = ([b''.join(_in_bytes(e, codeset, where) for e in half)
                  for half in got] if got is not None else None)
            if (x['level'] != 'table' or h is None
                    or not table_test_fits(
                        h[0], h[1], a_, b_,
                        not one_relation(c['before'], c['now']))):
                raise AssertionError(f'{where}: the characters file tests '
                                     f'the chain {s[:2]!r} with {got!r}')
            test, before, now = got, x['before'], x['now']
        else:
            probe = ta['probes'][lo.LEVEL_NAMES.index(x['level'])]
            if probe['state'] != 'pair':
                raise AssertionError(f'{where}: a chain is tested at '
                                     f'{x["level"]}, which has no pair')
            low, high = (t.element(v) for v in probe['pair'])
            test = (([high, s[0]], [low, s[1]]) if probe['from_the_end']
                    else ([s[0], high], [s[1], low]))
            before, now = x['before'], x['now']
        return {'chars': s, 'how': (RELATION_SAID[c['before']],
                                    RELATION_SAID[c['now']]),
                'test': test, 'before': before, 'now': now,
                'measured': SIDE_SAID[c['measured']]}
    said = [{k: r[k] for k in ('chars', 'how', 'test', 'before', 'now',
                               'measured')}
            for r in rows if r['finding'] == 'told apart differently']
    if said != ([chain_row(c) for c in ta['chains']] if ta else []):
        raise AssertionError(f'{where}: the characters file prints the '
                             'chains told apart differently otherwise than '
                             'the data')


# The rows of the characters file that step 11's findings of a change
# write (locale_order.LOCALE_KINDS' rows), not those of its sort table.
STEP11_ROWS = ('moved', 'sorts differently', 'pairs changed',
               'not compared', 'told apart differently', 'not decided',
               'pairs compared by the measured test pairs, not by the sort '
               'tables')


def _table_said(t):
    """((why, said), named) as test_locale_order.table_phrase reads the
    line of a group's sort table T, items left out; None where it prints
    no line."""
    import locale_order as lo
    if t['state'] == 'no line':
        return None
    why = lo.NO_LEVELS_ONE if t['reason'] == 'no levels on one machine' \
        else None
    said = lo.TABLE_SAID[t['step11']]
    nm = t.get('naming')
    if nm is None:
        return (why, said), None
    if nm['state'] == 'named':
        return (why, said), {'counts': nm['counts'], 'more': nm['more'],
                             'unnamed': None}
    unnamed = nm['state']
    if nm['state'] == 'unread':
        unnamed = '; '.join(nm['reasons'])
    elif nm['state'] == 'levels':
        unnamed = (nm['old'], nm['new'])
    return (why, said), {'counts': None, 'more': 0, 'unnamed': unnamed}


def step11_table_held(r, s, findings, db, where, files=None):
    """Each group's sort_table, as drawn from what step 11 wrote into the
    run's database DB (change_groups), against the line the readers take from
    the report
    (parse_details), the summary (parse_brief) and the characters file's
    row of it (parse_characters): no line where the data says none, else
    why, what step 11 said, and what the table names, its counts and how
    many more than the report lists, or why it names nothing; and the
    report's names among them, as many as the file's rows and in their
    order."""
    import test_locale_order as t
    import locale_order as lo
    by = t.by_name(r)
    for g in findings['groups']:
        names = sorted(g['locales'])
        want = _table_said(g['sort_table'])
        ch = by[names[0]]
        got = None if ch.get('table') is None else (
            ch['table'], ch.get('named') and {
                k: v for k, v in ch['named'].items() if k != 'items'})
        if got != want:
            raise AssertionError(f'{where}: the report prints the sort table '
                                 f'of {names} as {got!r}, {db} holds '
                                 f'{want!r}')
        if s is not None:
            b = t.parse_brief(s['changes'][names[0]]['brief'])
            sgot = None if b.get('table') is None else (
                b['table'], b.get('named') and {
                    k: v for k, v in b['named'].items() if k != 'items'})
            if sgot != want:
                raise AssertionError(f'{where}: the summary prints the sort '
                                     f'table of {names} as {sgot!r}, {db} '
                                     f'holds {want!r}')
            if want and want[1] and b['named']['items'] != \
                    ch['named']['items']:
                raise AssertionError(f'{where}: the summary names otherwise '
                                     f'than the report in the table of '
                                     f'{names}')
        if files is None:
            continue
        rows = [x for x in files.get(tuple(names), [])
                if x['finding'] == 'sort table changed']
        heads = [x for x in rows if 'table' in x]
        fgot = None if not heads else (
            heads[0]['table'], heads[0]['named'] and {
                k: v for k, v in heads[0]['named'].items() if k != 'items'})
        # The file's line counts and names nothing: its rows hold the
        # names (held to the data's items by report_data._table_rows_held,
        # the items to the counts by _table_items_held).
        fwant = want and (want[0], want[1] and dict(want[1], more=0))
        if len(heads) > 1 or fgot != fwant:
            raise AssertionError(f'{where}: the characters file holds the '
                                 f'sort table of {names} as {fgot!r}, '
                                 f'{db} holds {want!r}')
        if want and want[1] and want[1]['counts'] is not None:
            items = ch['named']['items']
            listed = [x['chars'] for x in rows if 'kind' in x]
            # A character the report prints by its glyph, as the file
            # names it: by its code point (table_naming).
            plain = [re.sub(r'^.+ \((U\+[0-9A-F]{4,6})\)$', r'\1', x)
                     for x in items]
            if plain != listed[:len(plain)] or \
                    len(plain) != min(len(listed), lo.LIST_LIMIT):
                raise AssertionError(f'{where}: the report lists {plain[:3]} '
                                     f'... of the sort table of {names}, the '
                                     f'file {listed[:3]} ...')


def step11_groups_held(r, s, findings, db, where, files=None,
                       text=None):
    """step 11's findings, as drawn from what it wrote into the run's
    database DB (change_groups), against
    what test_locale_order's readers take from the text: each group's
    locales under one heading of the report (parse_report), the summary's
    changed locales by name exactly the groups' (parse_summary), with the
    encodings and the PostgreSQL names the heading prints, the groups that
    share a heading exactly those that say so; and what moved, what sorts
    differently, what did not move and the pairs no measurement decides,
    counted and named as parse_details and parse_brief read them; and the
    note under the changes, whole, as locale_order.names_note writes it from
    the data; and, where the run wrote its characters file (TEXT, and FILES,
    parse_characters of it; else None), every run that moved or sorts
    differently and every pair no measurement decides, as its rows name
    them, what did not move, as the strings of its chains that no moved row
    names, and each group's names_bytes, as whether its rows of step 11 name
    a string by its bytes; and the probe pairs that changed, the levels left
    out and the pairs told apart differently (step11_levels_held), in the
    report and the characters file, and in the summary what its phrase says
    of them. What did not move is counted, not named, where the report lists
    too many; then only the characters file holds it. S is None where no
    summary was written."""
    import test_locale_order as t
    import locale_order as lo
    by = t.by_name(r)
    groups = findings['groups']
    # Whether each group's rows of step 11 name a string by its bytes,
    # the separator of a test pair aside (two U+0001, named alike on
    # every machine): the characters file names every string the report
    # and the summary name or count, and more.
    in_bytes = {}
    if text is not None:
        sep = 'bytes ' + lo.spaced(lo.SEPARATOR)
        for line in text.split('\n'):
            f_ = line.split('\t')
            if len(f_) == 8 and f_[1] in STEP11_ROWS:
                in_bytes[f_[0]] = in_bytes.get(f_[0], False) or any(
                    x != sep for x in re.findall(
                        r'\bbytes [0-9A-F]{2}(?: [0-9A-F]{2})*',
                        '\t'.join(f_[2:])))
    printed = {}
    for g in groups:
        names = sorted(g['locales'])
        heads = {id(by.get(x)) for x in names}
        if any(x not in by for x in names) or len(heads) != 1:
            raise AssertionError(f'{where}: {db} groups {names}, which the '
                                 'report does not print under one heading')
        printed.setdefault(g['printed_under'], set()).update(heads)
    # The summary's changed locales by name: every one the groups hold,
    # and no other (its count alone passes a name spelt otherwise).
    if s is not None:
        named = {x for g in groups for x in g['locales']}
        if set(s['changes']) != named:
            raise AssertionError(
                f'{where}: the summary lists '
                f'{sorted(set(s["changes"]) ^ named)!r} otherwise than '
                f'{db}')
    if any(len(v) != 1 for v in printed.values()) or \
            len({next(iter(v)) for v in printed.values()}) != len(printed) \
            or len(printed) != len(r['changes']):
        raise AssertionError(f'{where}: {db} puts its groups under '
                             f'{len(printed)} heading(s), the report prints '
                             f'{len(r["changes"])}')
    for g in groups:
        names = sorted(g['locales'])
        ch = by[names[0]]
        k = g['printed_under']
        if k >= len(r['changes']) or r['changes'][k] is not ch:
            raise AssertionError(f'{where}: {db} puts {names} under '
                                 f'heading {k}, the report under another')
        union = sorted(x for h in groups
                       if h['printed_under'] == g['printed_under']
                       for x in h['locales'])
        locales = {x: e for h in groups for x, e in h['locales'].items()
                   if x in union}
        want = {x: _codeset_label(g['locales'][x]['codeset']) for x in names}
        got = {x: ch['names'][x] for x in names}
        if got != want:
            raise AssertionError(f'{where}: the heading of {names} prints '
                                 f'{got!r}, {db} holds {want!r}')
        also = _also_of(union, locales)
        if ch['also'] != also:
            raise AssertionError(f'{where}: the PostgreSQL names of {union} '
                                 f'print {ch["also"]!r}, {db} holds '
                                 f'{also!r}')
        if s is not None:
            sa = s['changes'][names[0]]['also']
            if sa != also:
                raise AssertionError(f'{where}: the summary prints the '
                                     f'PostgreSQL names of {union} as '
                                     f'{sa!r}, {db} holds {also!r}')
        if g['found_by'] == 'its sort table alone':
            if ch['moved'] is not None or ch['moved_count'] is not None:
                raise AssertionError(f'{where}: the report prints what moved '
                                     f'in {names}, which {db} says its '
                                     'sort table alone found')
            continue
        f = {x['kind']: x for x in g['findings']}
        m = f['moved']

        def runs(x):
            return [(t.element(a), t.element(b)) for a, b in x['runs']]

        def strings(x):
            return [e for a, b in runs(x) for e in t.run_elements(a, b)]

        want = {'moved_count': m['count'], 'moved': None, 'moved_runs': None,
                'moved_others': None, 'reversed': None,
                'reversed_others': None, 'all_reversed': False,
                'still_count': None, 'still_others': None, 'still': None,
                'undecided': 0, 'undecided_why': None, 'filed': None,
                'no_text': 0, 'no_text_pairs': None, 'unfit': None}
        if 'not from tables' in f:
            want['unfit'] = flat(f['not from tables']['text'])
        if m['listed'] == 'none':
            want['moved'] = []
        elif m['listed'] == 'each':
            want['moved'] = strings(m)
        else:
            want['moved_others'] = m['other_strings']
            if m['listed'] == 'runs':
                want['moved_runs'] = runs(m)
        if 'reversed' in f:
            want.update(reversed=f['reversed']['count'],
                        reversed_others=f['reversed']['other_strings'],
                        all_reversed=f['reversed']['all'])
        if 'did not move' in f:
            d = f['did not move']
            want.update(still_count=d['count'],
                        still_others=d['other_strings'])
            if d['listed'] == 'runs':
                want['still'] = runs(d)
        if 'undecided' in f:
            want['undecided'] = f['undecided']['count']
            want['undecided_why'] = f['undecided']['why']
            # From the sort tables, the line sends to the characters file
            # where the run wrote one.
            if f['undecided']['why'] == 'tables':
                want['filed'] = files is not None
        if 'no test text' in f:
            want['no_text'] = f['no test text']['count']
            if want['no_text'] <= lo.LIST_LIMIT:
                want['no_text_pairs'] = [
                    (t.element(a), t.element(b))
                    for a, b in f['no test text']['pairs']]
        got = {k: ch.get(k) for k in want}
        if got['unfit'] is not None:
            got['unfit'] = flat(got['unfit'])
        if m['listed'] == 'each':
            got['moved_others'] = None
            if sum(isinstance(e, bytes) for e in ch['moved']) != \
                    m['other_strings']:
                raise AssertionError(f'{where}: the report names other '
                                     f'strings that moved in {names} '
                                     f'otherwise than {db}')
        if got != want:
            raise AssertionError(f'{where}: the report prints what changed in '
                                 f'{names} as {got!r}, {db} holds {want!r}')
        if files is not None:
            rows = files.get(tuple(names), [])

            def pair_key(p):
                return (t.run_key(p[0]), t.run_key(p[1]))
            in_data = {'moved': runs(m),
                       'sorts differently': (runs(f['reversed'])
                                             if 'reversed' in f else []),
                       'not decided': sorted(
                           ([t.element(a), t.element(b)]
                            for a, b in (f['undecided']['pairs']
                                         if 'undecided' in f else [])),
                           key=pair_key),
                       # From the sort tables: each pair with its relation,
                       # in the file's words (one_relation_said), and its
                       # reasons.
                       'why': sorted([
                           ([t.element(a), t.element(b)],
                            one_relation_said(*rel),
                            [(e['machine'], e['reason'], e['beside'])
                             for e in rs])
                           for u in [f.get('undecided')]
                           if u and u['why'] == 'tables'
                           for (a, b), rs, rel in zip(
                               u['pairs'], u['reasons'], u['relations'])],
                           key=lambda x: pair_key(x[0])),
                       'no test text': [
                           [t.element(a), t.element(b)]
                           for a, b in (f['no test text']['pairs']
                                        if 'no test text' in f else [])],
                       'not from tables': (
                           [f['not from tables']['text']]
                           if 'not from tables' in f else [])}
            in_rows = {'moved': [x for r_ in rows if r_['finding'] == 'moved'
                                 for x in r_['runs']],
                       'sorts differently': [
                           x for r_ in rows
                           if r_['finding'] == 'sorts differently'
                           for x in r_['runs']],
                       'not decided': sorted(
                           (r_['chars'] for r_ in rows
                            if r_['finding'] == 'not decided'),
                           key=pair_key),
                       'why': sorted([
                           (r_['chars'], r_['relation'], r_['reasons'])
                           for r_ in rows if r_['finding'] == 'not decided'
                           and r_['tables']],
                           key=lambda x: pair_key(x[0])),
                       'no test text': [
                           r_['chars'][:2] for r_ in rows
                           if r_['finding'] == 'told apart differently'
                           and r_['measured'] == t.MEASURED_TABLES
                           and r_['test'] is None],
                       'not from tables': [
                           r_['why'] for r_ in rows
                           if r_['finding'] == STEP11_ROWS[-1]]}
            if in_rows != in_data:
                raise AssertionError(f'{where}: the characters file names '
                                     f'what changed in {names} otherwise '
                                     f'than {db}')
            # Asked only where something moved (locale_findings).
            moved = set(strings(m))
            still = sorted({e for r_ in rows
                            if r_['finding'] == 'told apart differently'
                            for e in r_['chars']} - moved,
                           key=t.run_key) if moved else []
            dn = f.get('did not move')
            if still != (strings(dn) if dn else []):
                raise AssertionError(f'{where}: the chains of the characters '
                                     f'file leave {len(still)} string(s) of '
                                     f'{names} that did not move, {db} '
                                     'says otherwise')
            if g['names_bytes'] != in_bytes.get(','.join(names), False):
                raise AssertionError(f'{where}: {db} says {names} name a '
                                     f'string by its bytes: '
                                     f'{g["names_bytes"]}, its rows say '
                                     'otherwise')
        if s is not None:
            b = t.parse_brief(s['changes'][names[0]]['brief'])
            want = {'moved_count': m['count'],
                    'moved': (strings(m) if m['listed'] in ('none', 'each')
                              else None),
                    'reversed': want['reversed'],
                    'still_count': want['still_count'],
                    'still_others': want['still_others'],
                    'still': want['still'], 'undecided': want['undecided'],
                    'undecided_why': want['undecided_why'],
                    'no_text': want['no_text'],
                    'no_text_pairs': want['no_text_pairs'],
                    'unfit': want['unfit']}
            got = {k: b.get(k) for k in want}
            if got['unfit'] is not None:
                got['unfit'] = flat(got['unfit'])
            if got != want:
                raise AssertionError(f'{where}: the summary prints what '
                                     f'changed in {names} as {got!r}, {db} '
                                     f'holds {want!r}')
        codesets = {e['codeset']['old'] for e in g['locales'].values()}
        step11_levels_held(
            f, ch, t.parse_brief(s['changes'][names[0]]['brief'])
            if s is not None else None,
            files.get(tuple(names), []) if files is not None else None,
            f'{where}: {names} in {db}',
            codesets.pop() if len(codesets) == 1 else None)
    # The note under the changes, whole: how a string named by its bytes
    # reads where a group or its table names one, and how a name of
    # several code points reads where the groups name one (findings.
    # several, which report_data draws from their items and test texts,
    # several_named).
    want = lo.names_note(any(
        g['names_bytes']
        or g['sort_table'].get('naming', {}).get('others', False)
        for g in groups), findings['several'])
    for text, said in (('report', r.get('others_note')),
                       ('summary', s and s.get('others_note'))):
        if text == 'summary' and s is None:
            continue
        if said != want:
            raise AssertionError(f'{where}: the {text} notes {said!r} on '
                                 f'how names read, {db} calls for '
                                 f'{want!r}')


def _summary_of(argv, out, where):
    """The summary a comparison wrote to the file its argv's --summary-to
    names; None where it was given none, or printed no report (refused).
    A summary asked for and not written beside a printed report raises:
    compare writes it before the report."""
    argv = [str(x) for x in argv]
    if '--summary-to' not in argv:
        return None
    if not any(ln.startswith('Old machine: ') for ln in out.split('\n')):
        return None
    path = argv[argv.index('--summary-to') + 1]
    if not os.path.exists(path):
        raise AssertionError(f'{where} printed a report and wrote no '
                             f'summary to {path}')
    with open(path, encoding='utf-8') as f:
        return f.read()


def _sql_to_of(argv):
    """The --sql-to of a comparison's argv, or None where it has none."""
    argv = [str(x) for x in argv]
    return (argv[argv.index('--sql-to') + 1] if '--sql-to' in argv
            else None)


def _characters_to_of(argv):
    """The --characters-to of a comparison's argv, or None where it has
    none."""
    argv = [str(x) for x in argv]
    return (argv[argv.index('--characters-to') + 1]
            if '--characters-to' in argv else None)


def _characters_of(argv, out):
    """The characters file a comparison wrote to its argv's
    --characters-to; None where it was given none, or printed no report
    (refused). compare writes it before the report, so one asked for and
    not there beside a printed report raises in open()."""
    argv = [str(x) for x in argv]
    if '--characters-to' not in argv:
        return None
    if not any(ln.startswith('Old machine: ') for ln in out.split('\n')):
        return None
    with open(argv[argv.index('--characters-to') + 1],
              encoding='utf-8') as f:
        return f.read()


def held_main(main, stdout, kept=None):
    """main() of locale_order.py, run in process with its stdout sent to
    the StringIO `stdout`, under glibc_locale_data.WARNINGS_ENV, which it
    writes nothing to: the `!!` it printed and those its database gives
    agree, and so do its checks and SQL files in its
    database and its outputs
    (step11_counts_held, its summary and characters file read
    from the --summary-to and --characters-to of sys.argv, its SQL files
    from its --sql-to), on a refusal too; the
    run given a database of its own in its temporary folder (_with_db),
    whose verdicts and groups, and the counts and findings drawn from its
    rows, step11_counts_held holds the data to. What it printed and wrote
    is, besides, what is kept for its test (answers_held). KEPT, where
    given, a dict filled with the run's step 11 checks and SQL, `!!`,
    verdicts, counts, measurements and findings (_keep), which fails where
    the run wrote no verdicts.
    Returns what main() returns."""
    import tempfile
    from unittest import mock
    import glibc_locale_data as g
    start = len(stdout.getvalue())
    with tempfile.TemporaryDirectory() as tmp:
        argv = [str(a) for a in sys.argv]
        db = _with_db(tmp, argv)
        path = os.path.join(tmp, 'w.jsonl')
        with mock.patch.dict(os.environ, {g.WARNINGS_ENV: path,
                                          g.RUN_DB_ENV: db}), \
                mock.patch.object(sys, 'argv', argv):
            try:
                rc = main()
            finally:
                out = stdout.getvalue()[start:]
                no_warnings_file(path, 'main()')
                recs = step11_written(out, step11_recs(
                    db, out, _characters_to_of(argv)), 'main()', db)
                step11_values_held(db, 'main()')
                drawn = step11_drawn(db) or {}
                data = step11_data_of(db)
                step11_counts_held(out, _summary_of(argv, out, 'main()'),
                                   data, 'main()', db=db,
                                   characters=_characters_of(argv, out),
                                   warnings={'state': 'reported',
                                             'items': recs},
                                   verdicts=drawn.get('verdicts'),
                                   counts=drawn.get('counts'),
                                   findings=drawn.get('findings'),
                                   sql_to=_sql_to_of(argv))
                if drawn:
                    step11_also_rows_held(_characters_of(argv, out), db,
                                          'main()')
                if kept is not None:
                    _keep(kept, data, recs, drawn)
                answers_held(answers_of(out, argv))
    return rc


def held_compare(argv, *, counts_unread=None, data_to=None, kept=None,
                 **kw):
    """subprocess.run(argv, capture_output=True, **kw) of a
    `locale_order.py --compare`, under glibc_locale_data.WARNINGS_ENV,
    which it writes nothing to: the `!!` it printed and those its database
    gives agree, and so do its checks and SQL files in
    its database and its outputs
    (step11_counts_held, with the summary of its --summary-to,
    the characters file of its --characters-to and the SQL files of its
    --sql-to), on a refusal too. ARGV is run
    with a database of its own in its temporary folder (_with_db), whose
    verdicts and groups, and the counts and findings drawn from its rows,
    step11_counts_held holds the data to. What it printed and wrote is,
    besides, what is kept for its test (answers_held).
    COUNTS_UNREAD is why the readers cannot read its report
    (step11_counts_held's unread); DATA_TO, where to keep a copy of the
    database it wrote; KEPT, where given, a dict filled with its step 11
    checks and SQL, `!!`, verdicts, counts, measurements and findings
    (_keep), which fails where the comparison wrote no verdicts. Returns
    the CompletedProcess, whose args are those run."""
    import tempfile
    import glibc_locale_data as g
    env = dict(kw.pop('env', None) or os.environ)
    with tempfile.TemporaryDirectory() as tmp:
        argv = [str(a) for a in argv]
        db = _with_db(tmp, argv)
        path = os.path.join(tmp, 'w.jsonl')
        env[g.WARNINGS_ENV] = path
        env[g.RUN_DB_ENV] = db
        p = subprocess.run(argv, capture_output=True, env=env, **kw)
        out = p.stdout
        if isinstance(out, bytes):
            out = out.decode('utf-8')
        where = ' '.join(map(str, argv))
        no_warnings_file(path, where)
        recs = step11_written(out, step11_recs(
            db, out, _characters_to_of(argv)), where, db)
        step11_values_held(db, where)
        drawn = step11_drawn(db) or {}
        data = step11_data_of(db)
        step11_counts_held(out, _summary_of(argv, out, where), data, where,
                           db=db, unread=counts_unread,
                           characters=_characters_of(argv, out),
                           warnings={'state': 'reported', 'items': recs},
                           verdicts=drawn.get('verdicts'),
                           counts=drawn.get('counts'),
                           findings=drawn.get('findings'),
                           sql_to=_sql_to_of(argv))
        if drawn:
            step11_also_rows_held(_characters_of(argv, out), db, where)
        if data_to is not None:
            shutil.copy(db, data_to)
        if kept is not None:
            _keep(kept, data, recs, drawn)
        answers_held(answers_of(out, argv))
    return p


def step11_data_of(db):
    """{'checks', 'sql', 'files'}, step 11's checks and its SQL files, as
    report_data draws them from the run's database DB
    (report_data.step11_stored); None where it wrote none."""
    import report_data as rd
    return rd.step11_stored(db)


def _keep(kept, data, recs, drawn):
    """Fill KEPT with what a comparison wrote of step 11: its checks and
    SQL (DATA, step11_data_of), its `!!` as step11_written gives them, and its
    verdicts, counts, measurements and findings as drawn from its database
    (DRAWN, step11_drawn). A comparison that wrote none fails here, rather
    than leave a test that asks for them nothing to read; KEPT is then
    left as it was."""
    if data is None:
        raise AssertionError('no step 11 data to keep: the comparison '
                             'wrote no verdicts')
    kept.clear()
    kept.update(data=data,
                warnings={'state': 'reported', 'items': recs}, **drawn)


def step11_kept(out_dir, slug):
    """What an audit.sh run in OUT_DIR wrote of step 11 for the pair SLUG:
    its checks and SQL as drawn from its database (step11_data_of), and
    its `!!`, verdicts, counts and findings as the page's data holds them
    (report_data.read), in the form _keep gives a comparison's, its `!!` with
    their class and title. Step
    11 not run, or step 11 or its warnings not reported, fails here."""
    import report_data as rd
    r = rd.read(os.path.join(out_dir, f'run.{slug}.sqlite'))
    if r['step11']['state'] != 'reported' or \
            r['warnings']['step11']['state'] != 'reported':
        raise AssertionError(f'{out_dir}: step 11 of {slug} is '
                             f"{r['step11']['state']!r}, its warnings "
                             f"{r['warnings']['step11']['state']!r}")
    return {'data': step11_data_of(os.path.join(
                out_dir, f'run.{slug}.sqlite')),
            'warnings': r['warnings']['step11'],
            'verdicts': r['step11']['verdicts'],
            'counts': r['step11']['counts'],
            'findings': r['step11']['findings']}


# The page's data check_report read for the last run in each output folder that
# printed its summary, by the folder's real path. run_wrapper forgets a
# folder's before each run there, so a run that stopped before its summary,
# or was refused, in a folder used before leaves none: never the report of
# another run.
RUN_REPORTS = {}


def run_report(out_dir):
    """The data of the page of the last run in OUT_DIR, as check_report
    read it and held the page to it; a run it did not hold fails here."""
    r = RUN_REPORTS.get(os.path.realpath(out_dir))
    if r is None:
        raise AssertionError(f'{out_dir}: no run that check_report held '
                             f'wrote its report here')
    return r


def reports_alike(a, a_dir, b, b_dir):
    """The reports A and B of two runs, written in A_DIR and B_DIR, as two
    deep copies to compare whole: each folder replaced by OUT in every
    string, and compared.latest taken out of both only where one run asked
    for a latest-elN (state 'reported') and the other did not ('not
    asked'), the one key the two can differ in for that reason; any other
    pair of different latest states fails, and equal ones are compared as
    they are."""
    import copy

    def bare(r, d):
        folders = sorted({d, os.path.realpath(d)}, key=len, reverse=True)

        def walk(x):
            if isinstance(x, dict):
                return {walk(k): walk(v) for k, v in x.items()}
            if isinstance(x, list):
                return [walk(v) for v in x]
            if isinstance(x, str):
                for f in folders:
                    x = x.replace(f, 'OUT')
            return x
        return walk(copy.deepcopy(r))
    a, b = bare(a, a_dir), bare(b, b_dir)
    states = {a['compared']['latest']['state'],
              b['compared']['latest']['state']}
    if states == {'reported', 'not asked'}:
        del a['compared']['latest'], b['compared']['latest']
    elif len(states) != 1:
        raise AssertionError(f'compared.latest {states!r}')
    return a, b


# The functions of glibc_locale_data.py whose `!!` each step prints:
# audit.sh's step 0 runs its `machines`, whose `!!` step0_draw gives, of
# the kinds glibc_locale_data.STEP0_KINDS names; step 1, its
# `sides`, gives each of its own through step1_warn, of the kinds
# glibc_locale_data.STEP1_KINDS names (the order check's among them,
# pair_given); step 2, filter_lc_collate_changes.py, runs the order check
# again (pair_check, of the kinds ORDER_SPLIT names, each given to
# step2_warn). Every `!!` that
# filter_lc_collate_changes.py and node_charmaps.py, which step 2 runs,
# give step2_warn, bang or warned is step 2's.
EARLY_FUNCTIONS = {
    'step0_draw': ('step0',),
    'step1_warn': ('step1',),
    'pair_check': ('step2',),
}
_EARLY_KINDS = {}


def early_kinds(step):
    """The kinds of `!!` STEP ('step0', 'step1' or 'step2') can write: the
    ones in the table of each function EARLY_FUNCTIONS gives it, and the ones
    read from the calls that print one, every step2_warn(), bang() and
    warned() of filter_lc_collate_changes.py and node_charmaps.py for step 2
    and a warn() of glibc_locale_data.py for its function's step (in a
    function EARLY_FUNCTIONS does not name it raises). A kind that is not a
    literal raises, but in warned and step1_warn."""
    if not _EARLY_KINDS:
        import ast
        import glibc_locale_data as g
        # Each of these has its kinds in a table, read here instead of its
        # calls.
        tables = {'step0_draw': g.STEP0_KINDS, 'step1_warn': g.STEP1_KINDS,
                  'pair_check': g.ORDER_SPLIT}
        found = {'step0': set(), 'step1': set(), 'step2': set()}
        for fn, kinds in tables.items():
            for st in EARLY_FUNCTIONS[fn]:
                found[st] |= set(kinds)
        at = {'warn': 1, 'step2_warn': 0, 'bang': 0, 'warned': 0}
        for name in ('glibc_locale_data.py', 'filter_lc_collate_changes.py',
                     'node_charmaps.py'):
            with open(os.path.join(SCRIPTS_DIR, name), encoding='utf-8') as f:
                tree = ast.parse(f.read())

            class Calls(ast.NodeVisitor):
                stack = []

                def visit_FunctionDef(self, n):
                    self.stack.append(n.name)
                    self.generic_visit(n)
                    self.stack.pop()

                def visit_Call(self, n):
                    fn = getattr(n.func, 'id', getattr(n.func, 'attr', ''))
                    here = self.stack[-1] if self.stack else None
                    if fn in at and (name != 'glibc_locale_data.py'
                                     or fn == 'warn'):
                        k = n.args[at[fn]] if len(n.args) > at[fn] else None
                        if not isinstance(k, ast.Constant):
                            if here not in ('warned', 'step1_warn'):
                                raise AssertionError(
                                    f'{name}:{n.lineno}: a `!!` whose kind '
                                    f'is not a literal')
                        else:
                            steps = (EARLY_FUNCTIONS.get(here)
                                     if name == 'glibc_locale_data.py'
                                     else ('step2',))
                            if steps is None:
                                raise AssertionError(
                                    f'{name}:{n.lineno}: a `!!` in {here}, '
                                    f'which EARLY_FUNCTIONS gives no step')
                            for st in steps:
                                found[st].add(k.value)
                    self.generic_visit(n)
            Calls().visit(tree)
        _EARLY_KINDS.update({k: sorted(v) for k, v in found.items()})
    return _EARLY_KINDS[step]


def early_warned(r, step):
    """[(kind, data)] of STEP's `!!` in the report R, in the order printed;
    [] where the step did not run (step 0 without the machines' files); a
    step whose `!!` were not reported fails here."""
    w = r['warnings'][step]
    if w['state'] == 'not run':
        return []
    if w['state'] != 'reported':
        raise AssertionError(f'the `!!` of {step} are {w["state"]!r}')
    return [(i['kind'], i['data']) for i in w['items']]


def early_warns(r, step, *kinds):
    """Whether STEP gave a `!!` of any of KINDS; a kind STEP cannot write
    (early_kinds) raises, so that asking for one as absent never passes
    for a misspelt or misplaced kind."""
    unknown = sorted(set(kinds) - set(early_kinds(step)))
    if not kinds or unknown:
        raise AssertionError(f'{step} writes no `!!` {unknown!r} (of '
                             f'{kinds!r})')
    return any(k in kinds for k, _ in early_warned(r, step))


def early_one(r, step, kind):
    """The one `!!` of KIND that STEP gave in the report R, as its item
    (its kind, data and text); none, more than one, or a kind STEP cannot
    write (early_warns) raises."""
    early_warns(r, step, kind)
    got = [i for i in r['warnings'][step].get('items', ())
           if i['kind'] == kind]
    if len(got) != 1:
        raise AssertionError(f'{step} gave {len(got)} `!!` {kind!r}')
    return got[0]


def _without_bangs(lines):
    """LINES without the `!!` blocks (text_bang_blocks' rule): those
    printed above 'What was compared' are step 0's, which copies_held
    holds."""
    out, inside = [], False
    for line in lines:
        if line.startswith('!!'):
            inside = True
        elif inside and line.startswith('   '):
            pass
        else:
            inside = False
            out.append(line)
    return out


def compared_held(out, r, path):
    """What the run printed before 'What was compared' and at its top,
    without its `!!` (copies_held holds those), against the report's
    compared and run.machines, line by line: step 0's note, latest-elN's
    lines, the machines' files as given; nothing else is printed above
    the block. What the block says of the tags, the
    machines, the rebuilt builds and the glibc versions is drawn from the
    run's database, as the report's compared is (glibc_locale_data.
    compared_record), and the run's expected console holds it
    (console_held)."""
    import glibc_locale_data as g
    c = r['compared']

    def no(what, got, want):
        raise AssertionError(f'{path}: printed {what} {got!r}, the data '
                             f'{want!r}')
    if c['state'] != 'reported':
        no('a block', None, c)
    lines, at = _compared_at(out)
    before = lines[:at]
    if before[-2:] != ['', '=' * 64]:
        no('above the banner', before[-2:], ['', '=' * 64])
    before = _without_bangs(before[:-2])
    note = c['note']
    if note['state'] == 'not reported':
        no("step 0's note", None, note)
    latest = c['latest']
    if latest['state'] == 'not reported':
        no("latest-elN's line", None, latest)
    if note['state'] == 'not run':
        # Nothing, or latest-elN's lines.
        want = [x for e in (latest.get('resolved') or ())
                for x in g.latest_lines(e)]
        if before != want:
            no('before the block', before, want)
    elif latest['state'] != 'not asked':
        no("latest-elN's line beside the machines' files", None, latest)
    elif before != g.machine_note_lines(note):
        no("step 0's note", before, note)
    body = compared_text(out).split('\n')
    m = r['run']['machines']
    if m['state'] == 'given':
        given = ["Machines' files, as given:", '  old  ' + m['old'],
                 '  new  ' + m['new']]
        if body[:3] != given:
            no("the machines' files", body[:3], given)


# --- what check_report holds of the summary, step 11 and the `!!` ----------
#
# Each value the run prints, checked against its data in this file's own
# words, never through the functions the tool prints with (a slip inside
# one would be the same in both halves), but for step 11's texts, which
# measured_held and copies_held hold whole to those functions
# (step11_texts), beside check_step11_counts, which reads them in this
# file's words. Each value is checked in its
# block, and at its
# line where the block's shape gives one: a whole line, an entry from
# where its line opens to where the next one opens, or a block's last
# sentence. A fixed sentence is left to the tests of the text's shape; a
# variant is told by its own words.

# What the summary's NOT RUN says of each item of step11.not_done.
NOT_DONE_SAID = {
    'how each machine sorts every locale':
        "asked either machine's glibc how it sorts",
    'the decimals of money': 'compare the decimals of money',
    'which C library PostgreSQL runs on either machine':
        'check which C library PostgreSQL runs on either machine',
    'that each machine accepts every locale and converts its text':
        'check that each machine accepts every locale and converts its text',
    "what each machine's character rules (LC_CTYPE) answer":
        "compare what each machine's character rules (LC_CTYPE) answer",
}
MEASURED_FOOTER_LINE = '     Full report: step 11 above.'


def _collapsed(text):
    return re.sub(r'\s+', ' ', text).strip()


def _blankless(text):
    return re.sub(r'\s', '', text)


def _summary_body(out, heading, path):
    """The lines under a summary heading, as printed, up to a blank line
    or the next heading; the heading a whole line once."""
    lines = out.split('AUDIT SUMMARY', 1)[-1].split('\n')
    at = [i for i, x in enumerate(lines) if x == heading]
    if len(at) != 1:
        raise AssertionError(f'{path}: {heading!r} is a line {len(at)} '
                             f'time(s)')
    body = []
    for x in lines[at[0] + 1:]:
        if not x.strip() or x.startswith('--'):
            return body
        body.append(x)
    raise AssertionError(f'{path}: {heading!r} never ends')


def _held(path, what, got, want):
    if got != want:
        raise AssertionError(f'{path}: {what}: printed {got!r}, the data '
                             f'{want!r}')


def _shown_c(name):
    return 'C.UTF-8' if name == 'C' else name


def listed_held(out, r, out_dir, path):
    """The summary's step 2 list against step2.listed and the run's own
    facts (its word and route, whether the machines' files were given):
    each value at its line; and the list file the summary points to,
    which the user opens, against step2.listed: its names, sorted, one a
    line, none where step 2 listed none or compared nothing (both drawn
    from the run's database since 29.5c, the summary no longer reading
    the file)."""
    run, li = r['run'], r['step2']['listed']
    lines = [x.strip() for x in _summary_body(out, LISTED, path)]
    if run['machines']['state'] == 'given':
        if run['route'] == 'builds':
            pointer = ["This list is from each machine's own locale sources. "
                       "What each", "machine's own glibc says is under "
                       "'-- Measured order', below."]
        else:
            pointer = [f"This list is from the {run['route']}. What each "
                       f"machine's own glibc says", "is under '-- Measured "
                       "order', below."]
        _held(path, 'the list\'s pointer', lines[-2:], pointer)
        lines = lines[:-2]
    if any(x.startswith('This list is from') for x in lines):
        raise AssertionError(f'{path}: a pointer under step 2\'s list with '
                             f'no machines\' files: {lines!r}')
    if li['state'] == 'not reported':
        raise AssertionError(f'{path}: step 2 list {li!r}, but audit.sh '
                             f'went on')
    listed = os.path.join(out_dir, f'step2_changed_collate.{_slug(path)}.txt')
    with open(listed, encoding='utf-8') as fh:
        _held(path, 'the list file', fh.read(), ''.join(
            f'{n}\n' for n in sorted(li.get('compared', [])
                                     + li.get('not_compared', []))))
    if li['state'] == 'not compared':
        _held(path, 'nothing compared', lines,
              [f"none -- nothing was compared: the two {run['word']} are one "
               f"commit or one", 'source tree (the warnings below say which, '
               'and what that leaves)'])
        return
    names = li['compared'] + li['not_compared']
    if not names:
        _held(path, 'nothing differs', lines,
              ['none -- of what step 2 compared, nothing differs; step 2, '
               'above,', 'names what it did not compare'])
        return
    at = [i for i, x in enumerate(lines)
          if x.startswith('(') and 'name(s); full list:' in x]
    if len(at) != 1:
        raise AssertionError(f'{path}: {len(at)} count lines under step 2\'s '
                             f'list: {lines!r}')
    _held(path, 'the list\'s count', lines[at[0]],
          f'({len(names)} name(s); full list: {listed})')
    head = lines[:at[0]]
    k = len(li['compared'])
    _held(path, 'the names compared', head[:k],
          [_shown_c(n) for n in li['compared']])
    if li['not_compared']:
        if head[k:k + 1] != ['Listed because step 2 could not compare them '
                             '(the reason for each']:
            raise AssertionError(f'{path}: no not-compared lines: '
                                 f'{head[k:]!r}')
        _held(path, 'the names not compared', head[k + 2:],
              [_shown_c(n) for n in li['not_compared']])
    else:
        _held(path, 'the names compared', head[k:], [])
    _held(path, 'the lines on C.UTF-8',
          "glibc's locale file C" in ' '.join(lines[at[0] + 1:]),
          'C' in names)


def _slug(path):
    return os.path.basename(path)[len('report.'):-len('.html')]


def removed_held(out, r, out_dir, path):
    """The summary's Removed block against step2.removed and the run's own
    facts: its source told by its own words, each other value at its line;
    and the list file it points to, which the user opens, against
    step2.removed: its heading and each file with what became of it, C
    written C (both drawn from the run's database since 29.10a, the summary
    no longer reading the file)."""
    run, rem = r['run'], r['step2']['removed']
    old, new = r['pair']['old'], r['pair']['new']
    word = run['word']
    lines = [x.strip() for x in _summary_body(out, REMOVED_HEADING, path)]
    flat_ = _collapsed(' '.join(lines))
    if rem['state'] == 'not reported':
        raise AssertionError(f'{path}: removed {rem!r}, but audit.sh went on')
    listed = os.path.join(out_dir, f'step2_removed_locales.{_slug(path)}.txt')
    with open(listed, encoding='utf-8') as fh:
        _held(path, 'the removed list file', fh.read(), ''.join(
            [f'# locale files at {old} and not at {new}\n']
            + [f"{x['name']} (deleted)\n" if x['how'] == 'deleted' else
               f"{x['name']} (renamed to {x['to']})\n"
               for x in rem['rows']]))
    cannot = (f'The {word} cannot show what your distro adds or drops: NOT '
              f'CHECKED.')
    sources = {
        'machine sources':
            "Each machine's locale files are its own locale sources as its "
            "file holds them, checked against no package",
        'build packages':
            "Each build's locale files are the ones its glibc-locale-source "
            "package installs, checked one by one",
        'old side is a tag':
            f"{old} is an upstream {run['old_class']}, so what your old "
            f"distro adds to it is NOT CHECKED: a file only that distro "
            f"ships, and {new} does not, is not listed.",
        'new side is a tag':
            f"{new} is an upstream {run['new_class']}, so what your new "
            f"distro adds to it or drops is NOT CHECKED",
        'tags': f"{cannot} Pass --old-node and --new-node, each machine's "
                f"file, to check it.",
        "tags, because of a machine's file":
            f"{cannot} A machine's file made both sides read their tags"}
    for source, said in sources.items():
        _held(path, f'Removed says its source is {source!r}', said in flat_,
              source == rem['source'])
    rows = [f"{_shown_c(x['name'])} (deleted)" if x['how'] == 'deleted' else
            f"{_shown_c(x['name'])} (renamed to {x['to']})"
            for x in rem['rows']]
    if rows:
        at = [i for i, x in enumerate(lines) if x.startswith('Between the ')]
        if len(at) != 1:
            raise AssertionError(f'{path}: {len(at)} Between lines under '
                                 f'Removed: {lines!r}')
        _held(path, 'Removed\'s rows', lines[at[0]:],
              [f'Between the {word}, gone at {new}:'] + rows
              + [f'({len(rows)} name(s); full list: {listed})'])
    else:
        at = [i for i, x in enumerate(lines) if x.startswith('Between the ')]
        if len(at) != 1:
            raise AssertionError(f'{path}: {len(at)} Between lines under '
                                 f'Removed: {lines!r}')
        _held(path, 'Removed\'s none', lines[at[0]:],
              [f'Between the {word}: none -- no locale file at {old}',
               f'is gone at {new}'])


_STEP11_TEXTS = {}


def step11_texts(out_dir, path):
    """(report, summary, rules beside), each as its lines, as the run's
    database gives them (locale_order.stored_texts, rules_lines): what
    audit.sh prints of step 11. Read once for each state of the database
    (its file, time and size), since the tests that plant one wrong value
    at a time ask many times of one run."""
    import locale_order as lo
    db = os.path.join(out_dir, f'run.{_slug(path)}.sqlite')
    st = os.stat(db)
    key = os.path.realpath(db), st.st_mtime_ns, st.st_size
    if key not in _STEP11_TEXTS:
        _STEP11_TEXTS[key] = tuple(
            '\n'.join(x).split('\n') for x in (
                *lo.stored_texts(db)[:2], lo.rules_lines(db)))
    return _STEP11_TEXTS[key]


def measured_held(out, r, out_dir, path):
    """The summary's measured order block: step 11's summary and the rules
    beside, as the run's database gives them (step11_texts); or, without step
    11, each item of step11.not_done said in its NOT RUN."""
    s11 = r['step11']
    if s11['state'] == 'not run':
        body = _collapsed(' '.join(_summary_body(out, MEASURED_NOT_RUN,
                                                 path)))
        for item in s11['not_done']:
            if NOT_DONE_SAID[item] not in body:
                raise AssertionError(f'{path}: NOT RUN does not say '
                                     f'{item!r}: {body!r}')
        return
    _, brief, rules = step11_texts(out_dir, path)
    _held(path, 'the measured order block',
          _summary_body(out, MEASURED_RUN, path),
          brief + [MEASURED_FOOTER_LINE] + rules)


def copies_held(out, r, out_dir, path):
    """Step 11's section is its report, a blank line and the rules beside,
    as the run's database gives them (step11_texts); and the `!!` printed
    above 'What was compared' are step 0's alone, as the report draws them, in
    order."""
    lines = out.split('\n')
    at = [i for i, x in enumerate(lines)
          if x.startswith('== STEP 11  MEASURED ORDER')]
    if r['step11']['state'] == 'not run':
        _held(path, 'step 11\'s banner', len(at), 0)
    else:
        if len(at) != 1:
            raise AssertionError(f'{path}: step 11\'s banner {len(at)} times')
        end = [j for j in range(at[0] + 2, len(lines))
               if lines[j].startswith('== AUDIT SUMMARY')]
        if not end:
            raise AssertionError(f'{path}: nothing ends step 11\'s section')
        report, _, rules = step11_texts(out_dir, path)
        _held(path, 'step 11\'s section', lines[at[0] + 2:end[0] - 2],
              report + [''] + rules)
    w = r['warnings']['step0']
    _held(path, 'the `!!` above \'What was compared\'',
          text_bang_blocks(before_compared(out)),
          [i['text'] for i in w['items']] if w['state'] == 'reported' else [])


_ONE = {'tags': 'tag', 'builds': 'build', 'sides': 'side'}
# A phrase that ends the block; and the list of the block's entry lines
# (each at five blanks, continued at seven), in order.
ENDS_BLOCK, ENTRIES = 'ends', 'entries'
# The openings of the block's entry lines, in order, where each entry goes
# on over lines of its own (code points).
ENTRY_HEADS = 'entry heads'


def _block_entries(text):
    out = []
    for x in text.split('\n')[1:]:
        if re.match(r'     (?! )', x):
            out.append(x.strip())
        elif x.startswith('       ') and out:
            out[-1] += ' ' + x.strip()
    return [_collapsed(e) for e in out]


def early_phrases(kind, d, r):
    """[(how, phrase, whether the block holds it)] for a `!!` of step 2:
    what its data, or the run's own facts (its route and word, whether
    step 11 ran, the machines' charmaps), decide in its words; how says
    where the block holds it: None anywhere, else ENDS_BLOCK, ENTRIES or
    ENTRY_HEADS (their comment). A kind whose data holds only names and
    reasons, which data_in_text holds, has none."""
    run = r['run']
    step11 = r['step11']['state'] != 'not run'
    machines = run['machines']['state'] == 'given'
    out = []
    if kind == 'same_tree_machines':
        # Whether both files hold charmaps, from what 'What was compared'
        # says of each machine, not the flag the sentence was chosen by.
        ms = r['compared']['machines']
        cm = bool(ms) and all(m['charmaps']['state'] != 'none' for m in ms)
        out += [(None, 'hold the same locale sources and charmaps', cm),
                (None, 'their character sets were not compared', not cm)]
    elif kind in ('same_commit', 'same_tree'):
        if run['route'] == 'tags':
            on = 'the tags' if run['word'] == 'tags' else 'upstream commits'
            out.append((None, f'{on[0].upper()}{on[1:]} say nothing about an '
                              f'intra-major upgrade' if step11 else
                              f'A run on {on} says nothing about an '
                              f'intra-major upgrade', True))
            if kind == 'same_commit':
                out.append((None, 'that would compare upstream source against '
                                  'itself.', True))
        else:
            if machines:
                cm = bool(r['compared']['machines']) and all(
                    m['charmaps']['state'] != 'none'
                    for m in r['compared']['machines'])
                out += [(None, 'hold the same locale sources and charmaps',
                         cm),
                        (None, 'their character sets were not compared',
                         not cm)]
            else:
                out.append((None, f"The two {run['route']} hold the same "
                                  f"locale sources", True))
            if kind == 'same_commit':
                out.append((None, 'that would compare that commit against '
                                  'itself.', True))
    elif kind == 'direction_undetermined':
        out += [(None, f"could not be established: {d['detail']}.", True),
                (ENDS_BLOCK, f"Confirm which {_ONE[run['word']]} is the "
                             f"older one.", True)]
    elif kind in ('c_utf8_no_source', 'c_utf8_differs'):
        if kind == 'c_utf8_no_source':
            s = d['sides']
            out.append((None, f"{' and '.join(s)} "
                              f"{'holds' if len(s) == 1 else 'hold'} no "
                              f"localedata/locales/C", True))
        out += [(None, "only measuring both machines shows how each one's "
                       "glibc sorts "
                       "every locale its locale -a lists, and "
                       "sql/c_utf8_probe.sql", step11),
                (None, 'C.UTF-8; sql/c_utf8_probe.sql, run on both machines, '
                       'compares its order', not step11)]
    elif kind == 'added_not_at_old':
        out += [(None, f"Not compared, no file at {d['at']} "
                       f"({len(d['locales'])}).", True),
                (None, f"an upstream {d['named']} cannot establish that",
                 True)]
    elif kind == 'added_rules_unknown':
        out += [(None, f"not at {d['old']} ({len(d['locales'])}), for the "
                       f"reason on each line:", True),
                (ENTRIES, [f"{x['name']}: {x['why']}" for x in d['locales']],
                 True)]
    elif kind == 'names_untraced':
        out += [(None, f"{len(d['names'])} locale name(s) measured on "
                       f"{d['machine']} could not be traced", True),
                (ENTRIES, [f"{x['name']}: {x['why']}" for x in d['names']],
                 True)]
    elif kind == 'charmap_builds_unsettled':
        out += [(None, f"{len(d['builds'])} locale build(s) could not be "
                       f"compared", True),
                (ENTRIES, [f"{x['build']} ({x['charmap']}): {x['why']}"
                           for x in d['builds']], True)]
    elif kind == 'translit_unsettled':
        out += [(None, f"{len(d['builds'])} locale build(s) could not be "
                       f"compared for the collating elements", True),
                (ENTRIES, [f"{x['build']} ({x['charmap']}): {x['why']}"
                           for x in d['builds']], True)]
    elif kind == 'charmap_search_not_run':
        out.append((ENTRIES, [f"{x['charmap']}: {x['why']}"
                              for x in d['charmaps']], True))
    elif kind == 'rules_not_compared':
        n = sum(len(x['names']) for x in d['groups'])
        out += [(None, f"Sort rules not compared ({n}):",
                 True),
                (ENTRIES, [f"{', '.join(x['names'])}: {x['why']}"
                           for x in d['groups']], True)]
    elif kind == 'charmap_distro_buildable':
        out += [(None, f"{len(d['locales'])} locale(s) that SUPPORTED never "
                       f"builds", True),
                (ENTRY_HEADS, [f"{x['source']} ({x['charmap']}):"
                               for x in d['locales']], True)]
    elif kind == 'charmap_sources_missing':
        n = len(d['entries'])
        one = n == 1
        is_are = 'is' if one else 'are'
        out += [(None, f"{n} locale build{'' if one else 's'} measured on "
                       f"both machines {is_are} not compared"
                 if d['basis'] == 'measured' else
                 f"{n} SUPPORTED entr{'y' if one else 'ies'} at both "
                 f"{run['word']} {is_are} not compared", True),
                (ENTRIES, [', '.join(d['entries'])], True)]
    return out


def early_facts(kind, r):
    """{key: value}: values of a `!!` of KIND's data that this file takes
    from the run's own facts, not from its sentence, so that a value
    written with its sentence, wrong in both, is refused; {} for any other
    kind."""
    run = r['run']

    def tags():
        return [s for s in ('old', 'new') if run[f'{s}_class'] != 'build']

    def charmaps():
        ms = r['compared']['machines']
        return bool(ms) and all(m['charmaps']['state'] != 'none' for m in ms)
    return {
        # step11.state is drawn by report_data.run_args: step 11 runs
        # exactly when the run stored the machines' files.
        'code_not_compared': lambda: {
            'step11': r['step11']['state'] != 'not run'},
        'same_tree_machines': lambda: {'charmaps': charmaps()},
        'sides_read_as_tags': lambda: {
            'refs': [r['pair'][s] for s in tags()],
            'classes': [run[f'{s}_class'] for s in tags()],
            # Nothing is asked when the machines' files were given
            # (glibc_locale_data.step1_data).
            'ask': 'none' if run['machines']['state'] == 'given'
                   else 'build'},
        'added_not_at_old': lambda: {'named': run['old_class']},
    }.get(kind, dict)()


def early_held(r, path):
    """Each `!!` of step 2 against what its data and the run's own
    facts decide in its words (early_phrases), and the values of the data
    of each `!!` of steps 1 and 2 that early_facts takes from the run's own
    facts. Step 0's `!!` holds none of those, and its words, like those of
    steps 1 and 2, are drawn from the run's database by the function that
    printed them (glibc_locale_data.step0_draw, step1_items;
    filter_lc_collate_changes.step2_items)."""
    for step in ('step1', 'step2'):
        w = r['warnings'][step]
        if w['state'] != 'reported':
            continue
        for i in w['items']:
            text, kind = i['text'], i['kind']
            for what, want in early_facts(kind, r).items():
                _held(path, f'{kind}\'s {what}', i['data'][what], want)
            for how, phrase, held in (early_phrases(kind, i['data'], r)
                                      if step == 'step2' else ()):
                if how == ENTRIES:
                    _held(path, f'{step} {kind}\'s entries',
                          _block_entries(text),
                          [_collapsed(x) for x in phrase])
                    continue
                if how == ENTRY_HEADS:
                    got = [x.strip() for x in text.split('\n')[1:]
                           if re.match(r'     (?! )', x)]
                    _held(path, f'{step} {kind}\'s entries',
                          [x[:len(h)] for x, h in zip(got, phrase)]
                          + got[len(phrase):], phrase)
                    continue
                if how == ENDS_BLOCK:
                    found = _blankless(text).endswith(_blankless(phrase))
                elif phrase[:1].isdigit():
                    # A count: no digit or comma right before it, so 12
                    # is not read as 2.
                    found = re.search(r'(?<![\d,])'
                                      + re.escape(_blankless(phrase)),
                                      _blankless(text)) is not None
                else:
                    found = _blankless(phrase) in _blankless(text)
                if found != held:
                    raise AssertionError(
                        f"{path}: {step} {kind}: its data says its block "
                        f"{'holds' if held else 'does not hold'} {phrase!r}: "
                        f"{text!r}")


def printed_held(out, r, out_dir, path):
    """What the run printed of its summary, of step 11 and of the `!!` of
    steps 0 and 2: step 11's texts against what the run's database gives
    (step11_texts), the rest against R, the data of the page PATH, in this
    file's own words (a `!!` of step 2 through the report's copy of it, which
    check_warnings and check_summary_warnings hold to the printed text; those
    of steps 0, 1 and 2 are drawn from the run's database by the function that
    printed them,
    glibc_locale_data.step0_draw and step1_items,
    filter_lc_collate_changes.step2_items: step 0's are held above 'What was
    compared' as the report draws them, copies_held, and of step 1's only their
    facts, early_facts); called by check_report on every run that printed its
    summary, and by the tests that plant one wrong value at a time."""
    listed_held(out, r, out_dir, path)
    removed_held(out, r, out_dir, path)
    measured_held(out, r, out_dir, path)
    copies_held(out, r, out_dir, path)
    early_held(r, path)


def report_path(out_dir):
    """The one report.<pair>.html in OUT_DIR."""
    found = [n for n in os.listdir(out_dir)
             if n.startswith('report.') and n.endswith('.html')]
    if len(found) != 1:
        raise AssertionError(f'{out_dir}: report files {found!r}')
    return os.path.join(out_dir, found[0])


def sub_once(text, old, new):
    """TEXT with OLD, which it holds exactly once, replaced by NEW."""
    if text.count(old) != 1:
        raise AssertionError(f'{old!r} is in the text {text.count(old)} '
                             f'time(s)')
    return text.replace(old, new)


def _with_item_data(r, kind, key, value):
    """A deep copy of the report R in which the data of its first `!!` of
    KIND among steps 0 to 2 has KEY set to VALUE."""
    import copy
    r = copy.deepcopy(r)
    items = [i for step in ('step0', 'step1', 'step2')
             if r['warnings'][step]['state'] == 'reported'
             for i in r['warnings'][step]['items'] if i['kind'] == kind]
    if not items:
        raise AssertionError(f'no `!!` {kind}')
    items[0]['data'][key] = value
    return r


def with_item_text(r, kind, old, new):
    """A deep copy of the report R in which the text of its first `!!` of
    KIND among steps 0 to 2, and of each copy of that same text (a block
    steps 1 and 2 both print), has OLD replaced by NEW once (_sub, a
    sentence matched across the lines it wraps over)."""
    import copy
    r = copy.deepcopy(r)
    items = [i for step in ('step0', 'step1', 'step2')
             if r['warnings'][step]['state'] == 'reported'
             for i in r['warnings'][step]['items'] if i['kind'] == kind]
    if not items:
        raise AssertionError(f'no `!!` {kind}')
    first = items[0]['text']
    for i in items:
        if i['text'] == first:
            i['text'] = _sub(first, old, new, exact=False)
    return r


def refuses(case, out, r, out_dir, plants):
    """printed_held passes on the run (OUT, its report R in OUT_DIR), and
    each plant (name, out, report, words) makes it raise with WORDS in
    its message."""
    path = report_path(out_dir)
    printed_held(out, r, out_dir, path)
    for name, o, rr, words in plants:
        with case.subTest(name):
            with case.assertRaisesRegex(AssertionError, words):
                printed_held(o, rr, out_dir, path)


def _sub(text, old, new, exact=True):
    """TEXT with OLD replaced by NEW once: exactly (sub_once), or with each
    run of blanks inside OLD matching any run of blanks and line ends, as a
    sentence wraps where its line ends; the blanks that open or close OLD
    are matched as they are, so that one anchored at an entry's opening
    finds that entry."""
    if exact:
        return sub_once(text, old, new)
    core = old.strip()
    lead, trail = old[:len(old) - len(old.lstrip())], old[len(old.rstrip()):]
    pattern = (re.escape(lead) + r'\s+'.join(map(re.escape, core.split()))
               + re.escape(trail))
    found = list(re.finditer(pattern, text))
    if len(found) != 1:
        raise AssertionError(f'{old!r} is in the text {len(found)} time(s)')
    return text[:found[0].start()] + new + text[found[0].end():]


def _edit_region(out, start, end, old, new, exact=True):
    """OUT with OLD replaced by NEW once between line indices START and
    END of its lines (_sub); building the plant fails unless OLD is there
    once."""
    lines = out.split('\n')
    region = '\n'.join(lines[start:end])
    return '\n'.join(lines[:start] + _sub(region, old, new, exact).split('\n')
                     + lines[end:])


def _summary_region(out, heading):
    lines = out.split('\n')
    at = max(i for i, x in enumerate(lines) if x.startswith('== AUDIT SUM'))
    head = [i for i in range(at, len(lines)) if lines[i] == heading]
    if len(head) != 1:
        raise AssertionError(f'{heading!r} is a line {len(head)} time(s)')
    end = head[0] + 1
    while end < len(lines) and lines[end].strip() and \
            not lines[end].startswith('--'):
        end += 1
    return head[0] + 1, end


def printed_plants(out, r, out_dir):
    """[(name, out, report, words)]: copies of the run or of its report R,
    each with one value printed_held holds changed, added or cut, and the
    words printed_held's refusal of it says. Built from the run's own
    data, so that each run of the classes that call it plants what that
    run printed."""
    import copy
    plants = []

    def summ(name, heading, old, new, words, exact=True):
        a, b = _summary_region(out, heading)
        plants.append((name, _edit_region(out, a, b, old, new, exact), r,
                       words))

    def item(name, kind, old, new, words):
        plants.append((name, out, with_item_text(r, kind, old, new), words))

    run, li, rem = r['run'], r['step2']['listed'], r['step2']['removed']
    old, new, word = r['pair']['old'], r['pair']['new'], run['word']
    # The summary's step 2 list.
    if li['state'] == 'not compared':
        summ('listed word', LISTED, f'the two {word} are',
             f'the two {word}x are', 'nothing compared')
    elif li['compared'] or li['not_compared']:
        names = li['compared'] + li['not_compared']
        if li['compared']:
            n = _shown_c(li['compared'][0])
            summ('listed name', LISTED, f'     {n}\n', f'     {n}x\n',
                 'names compared')
        if li['not_compared']:
            n = _shown_c(li['not_compared'][-1])
            summ('listed not compared', LISTED, f'     {n}\n', f'     {n}x\n',
                 'names not compared')
        summ('listed count', LISTED, f'({len(names)} name(s); full list:',
             f'({len(names) + 1} name(s); full list:', 'count')
        summ('listed path', LISTED, 'step2_changed_collate.',
             'step2_removed_locales.', 'count')
        if 'C' in names:
            summ('listed C lines', LISTED, "glibc's locale file C",
                 "glibc's locale file X", 'C.UTF-8')
    else:
        summ('listed nothing differs', LISTED, 'nothing differs;',
             'nothing differed;', 'nothing differs')
    if run['machines']['state'] == 'given':
        summ('listed pointer', LISTED, 'This list is from ',
             'This list is from x', 'pointer')
    else:
        a, b = _summary_region(out, LISTED)
        ls = out.split('\n')
        plants.append(('listed pointer', '\n'.join(
            ls[:b] + ["     This list is from the tags. What each machine's "
                      "own glibc says"] + ls[b:]), r, 'pointer'))
    if li['state'] == 'reported' and li['compared'] and \
            not li['not_compared']:
        n = _shown_c(li['compared'][-1])
        summ('listed one name more', LISTED, f'     {n}\n',
             f'     {n}\n     xx_YY\n', 'names compared')
    # Removed.
    src = rem['source']
    said = {'machine sources': ("Each machine's locale files",
                                "Each machine's locale filez"),
            'build packages': ("Each build's locale files",
                               "Each build's locale filez"),
            'old side is a tag': (f"is an upstream {run['old_class']},",
                                  f"is an upstream {run['old_class']}x,"),
            'new side is a tag': (f"is an upstream {run['new_class']},",
                                  f"is an upstream {run['new_class']}x,"),
            'tags': ('cannot show what your distro', 'can show what your '
                     'distro'),
            "tags, because of a machine's file": (
                'cannot show what your distro', 'can show what your distro')}
    summ('removed source', REMOVED_HEADING, *said[src], 'source',
         exact=False)
    files_said = {'machine sources': ('checked against no package',
                                      'checked against its package'),
                  'build packages': ('checked one by one',
                                     'checked as a whole')}
    if src in files_said:
        summ('removed distro files', REMOVED_HEADING, *files_said[src],
             'source', exact=False)
    if rem['rows']:
        x = rem['rows'][0]
        summ('removed row', REMOVED_HEADING, f"{_shown_c(x['name'])} (",
             f"{_shown_c(x['name'])}x (", 'rows')
        summ('removed word', REMOVED_HEADING, f'Between the {word},',
             f'Between the {word}x,', 'rows')
        summ('removed new', REMOVED_HEADING, f'gone at {new}:',
             f'gone at {new}x:', 'rows')
        summ('removed count', REMOVED_HEADING,
             f"({len(rem['rows'])} name(s); full list:",
             f"({len(rem['rows']) + 1} name(s); full list:", 'rows')
    else:
        summ('removed none word', REMOVED_HEADING, f'Between the {word}:',
             f'Between the {word}x:', 'none')
        summ('removed none old', REMOVED_HEADING, f'no locale file at {old}',
             f'no locale file at {old}x', 'none')
    # The measured order block, and step 11's section.
    lines = out.split('\n')
    if r['step11']['state'] == 'not run':
        summ('not run', MEASURED_NOT_RUN, 'the decimals of money',
             'the decimals of salary', 'NOT RUN does not say')
        at = max(i for i, x in enumerate(lines)
                 if x.startswith('== AUDIT SUM'))
        plants.append(('step 11 banner', '\n'.join(
            lines[:at] + ['== STEP 11  MEASURED ORDER  x'] + lines[at:]), r,
            "step 11's banner"))
    else:
        a, b = _summary_region(out, MEASURED_RUN)
        plants.append(('measured relay', '\n'.join(lines[:a + 1]
                                                   + lines[a + 2:]), r,
                       'measured order block'))
        at = [i for i, x in enumerate(lines)
              if x.startswith('== STEP 11  MEASURED ORDER')][0]
        plants.append(('step 11 section', '\n'.join(
            lines[:at + 2] + [lines[at + 2] + 'x'] + lines[at + 3:]), r,
            "step 11's section"))
    # The `!!` above 'What was compared'.
    _, at = _compared_at(out)
    w0 = r['warnings']['step0']
    if w0['state'] == 'reported' and w0['items']:
        side = w0['items'][0]['data']['unread'][0]['side']
        plants.append(('step 0 above', _edit_region(
            out, 0, at, f"{side} machine's file names",
            f"{side} machine's file namez"), r, "above 'What was compared'"))
    else:
        plants.append(('step 0 above', '\n'.join(
            lines[:at - 2] + ['!! Not printed by step 0.'] + lines[at - 2:]),
            r, "above 'What was compared'"))
    # The `!!` of steps 1 and 2, in the report's copy of each (step 0's is
    # drawn from the run's database as it printed it, and above 'What was
    # compared' it is planted above).
    kinds = {}
    for step in ('step1', 'step2'):
        if r['warnings'][step]['state'] == 'reported':
            for i in r['warnings'][step]['items']:
                kinds.setdefault(i['kind'], i)
    step11 = r['step11']['state'] != 'not run'
    for kind, i in kinds.items():
        d = i['data']
        if kind == 'sides_read_as_tags':
            for what, value in (('refs', d['refs'] + d['refs'][:1]),
                                ('classes', ['commit' if x == 'tag' else 'tag'
                                             for x in d['classes']]),
                                ('ask', 'none' if d['ask'] == 'build'
                                 else 'build')):
                plants.append((f'tags data {what}', out,
                               _with_item_data(r, kind, what, value),
                               f"{kind}'s {what}"))
        elif kind in ('same_tree_machines', 'same_commit', 'same_tree'):
            for a, b in (('hold the same locale sources and charmaps',
                          'hold the same locale sources and charmapz'),
                         ('their character sets were not compared',
                          'their character sets were not comparex'),
                         ('says nothing about', 'says little about'),
                         ('say nothing about', 'say little about'),
                         ('hold the same locale sources and the same code',
                          'hold the same locale sourcez and the same code')):
                if a in i['text']:
                    item(f'{kind} words', kind, a, b, kind)
                    break
            if kind == 'same_commit':
                item('same commit against itself', kind, 'against itself.',
                     'against itselfx.', kind)
            if kind == 'same_tree_machines':
                plants.append(('tree data charmaps', out, _with_item_data(
                    r, kind, 'charmaps', not d['charmaps']),
                    f"{kind}'s charmaps"))
        elif kind == 'direction_undetermined':
            item('direction word', kind, 'is the older one.',
                 'is the newer one.', kind)
            item('direction detail', kind, f"established: {d['detail']}",
                 f"established: {d['detail']}x", kind)
        elif kind in ('c_utf8_no_source', 'c_utf8_differs'):
            item('C.UTF-8 variant', kind, 'sql/c_utf8_probe.sql',
                 'sql/c_utf8.sql', kind)
            if kind == 'c_utf8_no_source':
                item('C.UTF-8 sides', kind, f"{d['sides'][-1]} hold",
                     f"{d['sides'][-1]}x hold", kind)
        elif kind == 'added_not_at_old':
            item('added count', kind, f"({len(d['locales'])}).",
                 f"({len(d['locales']) + 1}).", kind)
            item('added named', kind, f"an upstream {d['named']} cannot",
                 f"an upstream x{d['named']} cannot", kind)
            plants.append(('added data named', out, _with_item_data(
                r, kind, 'named', 'commit' if d['named'] == 'tag' else 'tag'),
                f"{kind}'s named"))
        elif kind in ('names_untraced', 'added_rules_unknown'):
            n = (d.get('names') or d['locales'])[0]['name']
            item(f'{kind} entry', kind, f'     {n}: ', f'     {n}x: ',
                 'entries')
            if kind == 'names_untraced':
                k = len(d['names'])
                item(f'{kind} count', kind, f"!! {k} locale",
                     f"!! 1{k} locale", kind)
        elif kind in ('translit_unsettled', 'charmap_search_not_run',
                      'rules_not_compared', 'charmap_distro_buildable'):
            first = {'translit_unsettled': lambda: d['builds'][0]['build'],
                     'charmap_search_not_run':
                         lambda: d['charmaps'][0]['charmap'],
                     'rules_not_compared':
                         lambda: d['groups'][0]['names'][0],
                     'charmap_distro_buildable':
                         lambda: d['locales'][0]['source']}[kind]()
            item(f'{kind} entry', kind, f'     {first}', f'     {first}x',
                 'entries')
            if kind in ('translit_unsettled', 'charmap_distro_buildable'):
                k = len(d['builds'] if kind == 'translit_unsettled'
                        else d['locales'])
                item(f'{kind} count', kind, f"!! {k} locale",
                     f"!! 1{k} locale", kind)
        elif kind == 'charmap_sources_missing':
            n = len(d['entries'])
            item(f'{kind} count', kind, f"!! {n} ", f"!! 1{n} ", kind)
        elif kind == 'charmap_builds_unsettled':
            k = len(d['builds'])
            item(f'{kind} count', kind, f"!! {k} locale",
                 f"!! 1{k} locale", kind)
            n = d['builds'][0]['build']
            item(f'{kind} entry', kind, f'     {n} (', f'     {n}x (',
                 'entries')
        elif kind == 'code_not_compared':
            rr = copy.deepcopy(r)
            for step in ('step1',):
                for x in rr['warnings'][step]['items']:
                    if x['kind'] == kind:
                        x['data']['step11'] = not step11
            plants.append(('code_not_compared step11', out, rr, 'step11'))
    return plants


def text_bang_blocks(text):
    """The `!!` blocks of a step's output: a line opening with `!!` and the
    lines after it that open with three blanks."""
    blocks, cur = [], None
    for line in text.split('\n'):
        if line.startswith('!!'):
            if cur is not None:
                blocks.append('\n'.join(cur))
            cur = [line]
        elif cur is not None and line.startswith('   '):
            cur.append(line)
        else:
            if cur is not None:
                blocks.append('\n'.join(cur))
            cur = None
    if cur is not None:
        blocks.append('\n'.join(cur))
    return blocks


# --- fixtures for C.UTF-8 ----------------------------------------------------
#
# C.UTF-8's source file exists upstream only from glibc 2.35, while RHEL8 and
# RHEL9 ship one anyway. Test modules need both shapes, and none
# can get RHEL8's from the clone -- fabricating it is the only way
# to test the locale this project's first false negative was about.

def summary_block(out, heading):
    """The body under a summary heading, one stripped line each.

    It refuses the same things removed_lines below does. The heading must be
    a whole line of the summary, exactly once, so text appended to it is
    caught, and the body must end at a blank line or the next heading.
    """
    summary = out.split('AUDIT SUMMARY', 1)[-1]
    lines = summary.splitlines()
    at = [i for i, line in enumerate(lines) if line == heading]
    if len(at) != 1:
        raise AssertionError(f'{heading!r} is a whole line {len(at)} '
                             f'time(s):\n{summary}')
    body = []
    for line in lines[at[0] + 1:]:
        if not line.strip() or line.startswith('--'):
            return body
        body.append(line.strip())
    raise AssertionError(f'{heading!r} never ends:\n{summary}')


# The summary's warnings block, whose `!!` blocks are each step's own,
# repeated once (glibc_locale_data.warning_blocks).
SUMMARY_WARNINGS = '-- Warnings the clean results above do NOT cover'


def summary_warnings(out):
    """The summary's warnings block, whitespace collapsed; refused when the
    run printed none (summary_block refuses a heading not there once)."""
    return flat(' '.join(summary_block(out, SUMMARY_WARNINGS)))


def nothing_compared_lines(noun):
    """The summary's line under step 2's list when the two sides are one
    commit or one source tree (10.1): the order check's `!!`, in the
    warnings, says which, and what that leaves."""
    return [f'none -- nothing was compared: the two {noun} are one commit '
            f'or one',
            'source tree (the warnings below say which, and what that '
            'leaves)']


# The headings of the summary blocks 10.1 deleted, each of which said the
# order check's `!!` again in other words: none may come back.
DELETED_SUMMARY_BLOCKS = ('-- One commit, compared with itself',
                          '-- One source tree, compared with itself',
                          '-- Direction of the pair: NOT ESTABLISHED')


def assert_no_deleted_block(case, out):
    summary = out.split('AUDIT SUMMARY', 1)[-1]
    for heading in DELETED_SUMMARY_BLOCKS:
        case.assertNotIn(heading, summary)


def materialise_tag(repo, tag, dest):
    """Extract localedata/locales at `tag` into `dest`, byte-exact, and
    return the folder: a machine's locale sources as a test builds them.
    git archive rather than read_blobs, so the files are the tag's bytes."""
    p = subprocess.run(['git', 'archive', tag, 'localedata/locales'],
                       cwd=repo, capture_output=True)
    if p.returncode != 0:
        raise AssertionError(f"git archive {tag} failed: "
                             f"{p.stderr.decode('utf-8', 'replace').strip()}")
    with tempfile.TemporaryFile() as fh:
        fh.write(p.stdout)
        fh.seek(0)
        with tarfile.open(fileobj=fh, mode='r|') as tar:
            tar.extractall(dest)
    return os.path.join(dest, 'localedata', 'locales')


def flat(text):
    """Output with every run of whitespace collapsed to one space.

    glibc_locale_data.warn wraps at 78 columns, so a phrase of more than a few words is split
    across lines. Asserting on the raw text makes a POSITIVE assertion brittle
    and -- far worse -- makes a NEGATIVE one vacuous: `assertNotIn` on a phrase
    that is always broken up passes whether the warning is printed or not.
    Caught by exactly that, on 2026-09-06. Every layer that asserts on
    wrapped output goes through
    this one copy; a second copy is how two helpers drift.
    """
    return ' '.join(text.split())


# A delimiter row of a markdown table, read a little more loosely than GitHub
# does: cells of dashes with optional colons, the outer pipes optional.
# Taking a line for a delimiter that GitHub would not can only make a reader
# of one table refuse.
TABLE_DELIMITER = re.compile(r' {0,3}\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*')


def section_table(text, heading):
    """(lines, first, rows): the file's lines, the index of the table's first
    line among them, and the lines of the one table under `heading`, read
    the way GitHub delimits a table, or a refusal.

    The section runs from the heading to the next heading of level 2 up to
    its own; a level-1 heading is not looked for, since a shell comment in a
    code block starts the same way. The table is the row above a delimiter
    row and every line below it down to the first blank line, a blank line
    being one of spaces or tabs only (a no-break space is not blank to
    GitHub). It refuses: a missing or doubled heading; a section nothing
    closes; no table, or a second one, in the section; a table with no
    header row, or glued to the line above it; a line of the table that does
    not start with `|`; and any other line of the section with a `|` in it.
    The one rule for both tables the results pages publish: the verdict
    table (test_published_claims) and the character rules table
    (ctype_table)."""
    lines = text.split('\n')
    starts = [i for i, line in enumerate(lines) if line == heading]
    if len(starts) != 1:
        raise AssertionError(
            f'{heading!r} appears {len(starts)} time(s), once expected')
    level = len(heading) - len(heading.lstrip('#'))
    closes = tuple('#' * n + ' ' for n in range(2, level + 1))
    rest = lines[starts[0] + 1:]
    ends = [i for i, line in enumerate(rest) if line.startswith(closes)]
    if not ends:
        raise AssertionError(
            f'nothing closes the section under {heading!r}, so reading it '
            f'would run to the end of the file')
    section = rest[:ends[0]]
    delimiters = [i for i, line in enumerate(section)
                  if ('|' in line or ':' in line)
                  and TABLE_DELIMITER.fullmatch(line)]
    if len(delimiters) != 1:
        raise AssertionError(
            f'{len(delimiters)} table(s) under {heading!r}, one expected')
    top = delimiters[0] - 1
    if top < 0 or not section[top].strip(' \t'):
        raise AssertionError(
            f'the table under {heading!r} has no header row')
    if top > 0 and section[top - 1].strip(' \t'):
        raise AssertionError(
            f'the table under {heading!r} is glued to the line above it, '
            f'{section[top - 1]!r}')
    bottom = next((i for i in range(delimiters[0], len(section))
                   if not section[i].strip(' \t')), len(section))
    rows = section[top:bottom]
    odd = [row for row in rows if not row.startswith('|')]
    if odd:
        raise AssertionError(
            f'GitHub shows {odd[0]!r} as part of the table under '
            f'{heading!r}, and it does not start with "|"')
    stray = [line for line in section[:top] + section[bottom:]
             if '|' in line]
    if stray:
        raise AssertionError(
            f'{stray[0]!r} sits outside the table under {heading!r} and '
            f'has a "|" in it, so a reader can take it for a row')
    return lines, starts[0] + 1 + top, rows


CTYPE_HEADING = '### Character rules (`LC_CTYPE`)'

CtypeTable = collections.namedtuple('CtypeTable', 'pairs rhel rows lines')


def ctype_table(text):
    """The table of character rules (LC_CTYPE) for the two RHEL pairs, as
    the README and docs/results.md publish it, read by section_table: pairs,
    [(old, new), ...] of glibc versions, and rhel, [(old, new), ...] of RHEL
    majors, one per column from its header; rows, {row label: [cell, ...]},
    one cell per column; lines, the table's lines as written.

    Besides section_table's refusals it refuses a header cell that is not
    exactly 'RHELn -> RHELm<br>glibc X.Y -> X.Y' (arrows U+2192), a row
    that does not end with `|` or whose cells are not one per column, a
    label twice, a table with no rows, and, anywhere else in the file, a
    line that starts with `|` and whose first cell is one of its labels: a
    second copy, or an old one left behind. Used by test_published_claims
    (the figures, against the examples, and the two copies, against each
    other) and test_known_answers (the Unicode versions, against glibc's
    tags)."""
    whole, first, lines = section_table(text, CTYPE_HEADING)

    def cells(line):
        if not line.rstrip(' \t').endswith('|'):
            raise AssertionError(f'{line!r} is not a whole table row')
        return [c.strip() for c in line.rstrip(' \t')[1:-1].split('|')]
    header = cells(lines[0])[1:]
    pairs, rhel = [], []
    for cell in header:
        m = re.fullmatch(r'RHEL(\d+) \u2192 RHEL(\d+)<br>'
                         r'glibc (\d+\.\d+) \u2192 (\d+\.\d+)', cell)
        if not m:
            raise AssertionError(f'header cell {cell!r} is not one RHEL pair '
                                 f'over one glibc pair')
        rhel.append(m.group(1, 2))
        pairs.append(m.group(3, 4))
    rows = {}
    for line in lines[2:]:
        row = cells(line)
        if len(row) != len(header) + 1:
            raise AssertionError(f'{line!r} has {len(row) - 1} cell(s) for '
                                 f'{len(header)} column(s)')
        if row[0] in rows:
            raise AssertionError(f'the label {row[0]!r} appears twice')
        rows[row[0]] = row[1:]
    if not rows:
        raise AssertionError('the character rules table has no rows')
    own = range(first, first + len(lines))
    for i, line in enumerate(whole):
        if i in own or not line.lstrip(' \t').startswith('|'):
            continue
        if line.strip(' \t').strip('|').split('|')[0].strip() in rows:
            raise AssertionError(f'{line!r} carries a row of the character '
                                 f'rules table outside it')
    return CtypeTable(pairs, rhel, rows, lines)


def columns(text):
    """The terminal columns text takes: 2 for a wide or full-width
    character (East Asian Width W or F, such as 七), 0 for a combining
    mark, 1 for the rest. Written here and not imported, so that a fault
    in the scripts' own count cannot hide from the tests (16.337)."""
    return sum(0 if unicodedata.combining(c) else
               2 if unicodedata.east_asian_width(c) in 'WF' else 1
               for c in text)


def wide_lines(text):
    """The lines of text wider than 78 terminal columns that a wrap could
    have broken (16.186, 16.200, 16.337). A line holding a word of 40
    characters or more (a path, a commit id, a sha256) is left out."""
    return [line for line in text.split('\n')
            if columns(line) > 78 and not any(len(w) >= 40 for w in line.split())]


# A step deleted in branch 9 (3 in step 9.2; 4, 5, 9 and 10 in step 9.3;
# 6, 7 and 8 in step 9.4b; 1 in step 9.5, which became 'What was compared')
# named in text the tool prints or writes, in any of the spellings the
# deleted texts used: "step 4", "Steps 1 to 5", "steps 2 and 5", "steps
# 9/10", "Steps 1-5", "steps 6 to 10", "steps 6 and 7", "steps 1 and 2",
# "step 1". "step 11" is not step 1, and "step 9.3" is a step of the plan,
# not of the run: neither counts. And the scripts of
# the deleted steps by name, and the names of the lists steps 1 and 6 to 8
# wrote, and step 2's list of what the character set check listed until
# step 12.4, so that a leftover one is never taken for this run's.
DELETED_STEP = re.compile(
    r'\b[Ss]teps?\s+(?:\d+\s*(?:,|and|to|-|/)\s*)*'
    r'(?:1|3|4|5|6|7|8|9|10)\b(?!\.\d)'
    r'|audit-locale-diff|changed_locales\.'
    r'|flag_algorithmic_ranges|diff_collation_code'
    r'|diff_distro_locales|diff_node_locales'
    r'|copy_missing\.|backports_inside_collate\.|distro_keyed_locales\.'
    r'|node_collate_diffs\.|node_collate_inherited\.'
    r'|node_removed_locales\.|node_removed_undetermined\.'
    r'|node_keyed_locales\.|step2_keyed_locales\.')


def deleted_steps_named(text):
    """Every place `text`, whitespace collapsed, names a deleted step or
    its script (DELETED_STEP)."""
    return [m.group(0) for m in DELETED_STEP.finditer(flat(text))]


# The block audit.sh prints where step 1 stood until step 9.5: each side,
# where it was read from, and what no step reads.
COMPARED_BANNER = '== WHAT WAS COMPARED'


def _compared_at(out):
    """The index of the one line that is COMPARED_BANNER; refuses none
    or two, so that a cut never runs from a banner that is not there."""
    lines = out.split('\n')
    at = [i for i, line in enumerate(lines) if line == COMPARED_BANNER]
    if len(at) != 1:
        raise AssertionError(f'{COMPARED_BANNER!r} is a line {len(at)} '
                             f'time(s):\n{out[-3000:]}')
    return lines, at[0]


def compared_text(out):
    """What audit.sh printed under 'What was compared', from the line
    after its banner's closing rule to the next banner, which must be there
    (a step's or the summary's)."""
    lines, at = _compared_at(out)
    for j in range(at + 2, len(lines)):
        if lines[j].startswith(('== STEP ', '== AUDIT SUMMARY ')):
            # The rule above the next banner, and the blank line above it,
            # are the banner's.
            return '\n'.join(lines[at + 2:j - 2])
    raise AssertionError(f'no banner ends {COMPARED_BANNER!r}:\n'
                         f'{out[-3000:]}')


def before_compared(out):
    """Everything audit.sh printed before 'What was compared', whose
    banner must be a line exactly once."""
    lines, at = _compared_at(out)
    return '\n'.join(lines[:at])


def after_compared(out):
    """Everything from 'What was compared' to the end, its banner
    included; the banner must be a line exactly once."""
    lines, at = _compared_at(out)
    return '\n'.join(lines[at:])


# Step 2's and the summary's words for step 2's list, read by the
# parsers below and by the tests (16.122): one spelling, so a rewording
# reddens the positive parsers instead of silencing a negative test.
STEP2_LISTED = 'Listed in the summary'
# How step 2 prints the locale built from glibc's file C, everywhere it
# names it (filter_lc_collate_changes.shown_name); its files keep "C".
STEP2_C = 'C.UTF-8'
STEP2_NOT_COMPARED = '!! Sort rules not compared ('
# Step 2's `!!` for the files only the new side has, when the old side is an
# upstream tag (16.123); with a build or a machine there it is a plain
# heading, without the `!! `.
STEP2_ADDED = 'Not compared, no file at '
SUMMARY_STEP2 = '-- Listed by step 2'
# The `!!` report_tag_provenance prints where a tag's signature was not
# checked (16.154), which the summary's warnings repeat.
SIGNATURES_UNCHECKED = '!! Signatures NOT checked for '
# What 'What was compared' says of PostgreSQL's collation version (16.166,
# glibc_locale_data.print_collation_version), written here and never
# imported from the script, so that a rewording reddens the tests instead of
# being followed by them. Two sides of one glibc version: a `!!`, which the
# summary's warnings repeat; two versions: a plain line, which they do not.
PG_VERSION_SAME = (
    "!! PostgreSQL warns about no libc collation between these two sides: "
    "both are glibc {v}, the version a PostgreSQL that runs it records for a "
    "collation and compares. Whatever this run finds changed between them, "
    "PostgreSQL does not report.")
PG_VERSION_DIFFER = (
    "glibc {old} on the old side, {new} on the new: the version a PostgreSQL "
    "that runs it records for a libc collation, where it records one. "
    "PostgreSQL warns about a collation, and PostgreSQL 15 or later about a "
    "database's default collation, where the version it recorded is not "
    "{new} ({old} if it was recorded on the old side), whether that locale's "
    "order changed or not. Where it recorded {new}, it does not warn, "
    "whatever changed: initdb and a restore on the new side record {new} for "
    "every collation, and pg_upgrade there for those of pg_catalog, for "
    "every collation from PostgreSQL 12 or older, and for a database's "
    "default from 14 or older.")
PG_VERSION_UNKNOWN = ("!! Whether PostgreSQL warns about a collation's "
                      "version is NOT known: no glibc version could be read "
                      "for ")
# Words only one of the three says, to count each across a whole run.
_PG_VERSION_MARKS = {
    'same': 'PostgreSQL warns about no libc collation',
    'differ': 'records for a libc collation, where it records one',
    'unknown': "Whether PostgreSQL warns about a collation's version",
}
# The sentence the `!! Not compared on any route` block ends with (13.9,
# the P13 line): no route looks for a user's or an extension's function.
NO_ROUTE_LOOKS = ("No route looks either for a function of a user or of an "
                  "extension that calls glibc's locale functions itself.")


def pg_version_of(name):
    """The glibc version a test expects for a side it names: X.Y of a
    release tag or a build (glibc-2.34, glibc-2.34-275.el9_8), and the
    release latest-elN resolves to in the suite's mirrors."""
    latest = {'latest-el8': '2.28', 'latest-el9': '2.34',
              'latest-el10': '2.39'}
    if name in latest:
        return latest[name]
    # A pinned tag's commit, given by its id, is that release (16.183).
    name = {sha: tag for tag, sha in EXPECTED_SHA.items()}.get(name, name)
    m = re.match(r'glibc-(\d+\.\d+)(?:$|-)', name)
    if not m:
        raise AssertionError(f'no version known for side {name!r}')
    return m.group(1)


def assert_collation_version(case, out, r, old, new, label=None):
    """16.166 on one whole run, OUT with its report R, whose sides are
    glibc `old` and `new`: the report holds those versions (one, or two
    that differ); 'What was compared' says once, in full, what PostgreSQL
    does about them, and no other of the three sentences is said
    anywhere; a `!!` (one version) is repeated once among the summary's
    warnings, the plain line (two versions) never."""
    kind = 'same' if old == new else 'differ'
    v = r['compared']['collation_version']
    case.assertEqual(v, {'state': 'same', 'version': new} if kind == 'same'
                     else {'state': 'differ', 'old': old, 'new': new}, label)
    case.assertEqual(early_warns(r, 'step1', 'collation_version_same'),
                     kind == 'same', label)
    want = (PG_VERSION_SAME.format(v=v['version']) if kind == 'same' else
            PG_VERSION_DIFFER.format(old=v['old'], new=v['new']))
    case.assertEqual(flat(compared_text(out)).count(want), 1,
                     (label, want, compared_text(out)[-3000:]))
    for k, mark in _PG_VERSION_MARKS.items():
        case.assertEqual(flat(out).count(mark),
                         (2 if k == 'same' else 1) if k == kind else 0,
                         (label, k))
    case.assertEqual(summary_warnings(out).count(want),
                     1 if kind == 'same' else 0, label)


def assert_no_route_looks(case, out, r, label=None):
    """13.9 on one whole run, OUT with its report R: the report holds step
    1's `!!` that no route compares the code (code_not_compared); its P13
    sentence is said once under 'What was compared', inside that block,
    and once among the summary's warnings, and nowhere else."""
    case.assertTrue(early_warns(r, 'step1', 'code_not_compared'), label)
    case.assertEqual(flat(compared_text(out)).count(NO_ROUTE_LOOKS), 1, label)
    case.assertEqual(summary_warnings(out).count(NO_ROUTE_LOOKS), 1, label)
    case.assertEqual(flat(out).count(NO_ROUTE_LOOKS), 2, label)


# What the step 2 text of each audit.sh run was cut from (check_report),
# with that run's step2.rules: a test that cuts the step's text out of
# the run its own way reads a part of one of these.
STEP2_RUNS = []


def step2_ran(text, out_dir, args):
    """Hold what TEXT, the output of a run of step 2 whose arguments are
    ARGS (its two sides the first two that are not options or --repo's
    value), says of the character set check and of the transliterations,
    read strictly (charmaps_read, translit_read and, where it compared
    nothing, nothing_said: a line of no shape they read, a paragraph
    printed twice, is refused), to the sides it names: those of ARGS.
    Given no run's database, step 2 keeps no record of them: it draws
    what it prints from what it computed by the function audit.sh's runs
    draw it with from the run's database
    (filter_lc_collate_changes.charmaps_drawn), and check_report holds
    those runs' lines to the page's data."""
    sides = [a for a in args if not a.startswith('-')]
    if len(sides) < 2 or not out_dir:
        return
    if '--repo' in args:
        repo = args[args.index('--repo') + 1]
        sides = [a for a in sides if a != repo]
    got = charmaps_read(text)
    if got is not None and got['sides'] != tuple(sides[:2]):
        raise AssertionError(f'step2_ran: step 2 printed the sides '
                             f'{got["sides"]!r}, run with {sides[:2]!r}')
    if NOTHING_LINE in text:
        nothing_said(text)
    tr = translit_read(text)
    if tr is not None and tr['line'] == 'elements' and \
            tr['at'] != sides[1]:
        raise AssertionError(f'step2_ran: step 2 printed the new side '
                             f'{tr["at"]!r}, run with {sides[1]!r}')


CS_HEAD = re.compile(
    r"Character sets \((?P<label>[^)]*)\): (?:the (?P<n>\d+) that the "
    r"(?P<b>\d+) locale builds (?P<words>.+?) use are identical at "
    r"(?P<o>\S+) and (?P<w>\S+?)\.|(?P<k>\d+) of the (?P<n2>\d+) that "
    r"the (?P<b2>\d+) locale builds (?P<words2>.+?) use "
    r"(?P<verb>differs|differ) between (?P<o2>\S+) and (?P<w2>\S+?)\.)"
    r"(?: |$)")
CS_SIZE = re.compile(
    r"(?P<name>\S+(?: -> \S+)?): (?:(?P<none>no character changed)|"
    r"(?P<bad>could not be compared \(see below\))|(?P<parts>\d+ "
    r"characters? (?:added|removed|given other bytes)(?:, \d+ "
    r"(?:added|removed|given other bytes))*))\.(?: |$)")
CS_NONE = re.compile(r"No (?P<c>compared )?build's LC_COLLATE names one of "
                     r"those characters\.(?: |$)")
CS_LISTED = ("Locale builds whose LC_COLLATE names one of those characters "
             "({n}), listed in the summary:")
CS_ANYWAY = ("Locale builds the summary lists anyway, whose LC_COLLATE "
             "names one of those characters or could not be compared ({n}):")
CS_PHRASE = re.compile(r"(?P<n>\d+) characters?, named in (?P<via>.+)")


def _cs_block(text):
    """The lines of the character set check's paragraph without `!!`, from
    its "Character sets (" line to a blank line, a `!!` or the
    transliteration's line; None where there is none."""
    lines = text.split('\n')
    at = [i for i, x in enumerate(lines) if x.startswith('Character sets (')]
    if not at:
        return None
    if len(at) > 1:
        raise AssertionError('step 2 printed "Character sets (" twice')
    out = []
    for x in lines[at[0]:]:
        if not x.strip() or x.startswith('!!') or \
                x.startswith('Transliteration (LC_CTYPE)') or \
                x.startswith('Locale builds whose collating elements') or \
                re.match(r'\d+ more locale build', x):
            break
        out.append(x)
    return out


NOTHING_LINE = 'Character sets and transliterations: not compared, '
NOTHING_WHY = 'The file of the machine that runs '


def nothing_said(text):
    """(line, [reason]) of step 2's route that compares nothing: its one
    line on the character sets, from where it starts to its last
    continued line (three blanks), joined as printed; and each reason
    under it of a machine's file that holds no charmaps (two blanks),
    from its first word to the next reason's or the end. Raises where
    the line is not printed exactly once."""
    lines = text.split('\n')
    at = [i for i, x in enumerate(lines) if x.startswith(NOTHING_LINE)]
    if len(at) != 1:
        raise AssertionError(f'step 2 printed {NOTHING_LINE!r} '
                             f'{len(at)} times')
    i = at[0]
    line = [lines[i]]
    i += 1
    while i < len(lines) and lines[i].startswith('   ') and \
            not lines[i].startswith('    '):
        line.append(lines[i].strip())
        i += 1
    whys = []
    while i < len(lines) and lines[i].startswith('  ') and \
            not lines[i].startswith('   '):
        x = lines[i][2:]
        if x.startswith(NOTHING_WHY):
            whys.append(x)
        elif whys:
            whys[-1] += ' ' + x
        else:
            raise AssertionError(f'unexpected line: {lines[i]!r}')
        i += 1
    return ' '.join(line), whys


def charmaps_read(text):
    """What step 2 printed of its character set check without `!!`, read
    strictly: None where it printed no "Character sets (" line, else
    {'n', 'builds', 'words', 'changed': [(name, state, added, removed,
    other)], 'none': None or 'compared ' or '', 'listed': [(entry,
    charmap, count, via, codepoints)], 'anyway': [(what, charmap, state,
    why or (count, via))], 'said': each sentence as printed}. 'said'
    holds the paragraph's lines joined as printed (a line ending in a
    hyphen joined with none), cut where each part starts and where the
    next one starts: 'head', 'sizes' [each pair's], 'none_named' where
    printed, 'listed' and 'anyway' (their heading) where printed, and
    'listed_rows', 'anyway_rows' [each build's line]. A line it cannot
    place raises."""
    block = _cs_block(text)
    if block is None:
        return None
    segs = []        # [prose, [rows]]
    for x in block:
        if x.startswith('      '):
            if not segs or not segs[-1][1]:
                raise AssertionError(f'characters with no build: {x!r}')
            segs[-1][1][-1].append(x.strip())
        elif x.startswith('  ') and not x.startswith('   '):
            if not segs:
                raise AssertionError(f'a build with no heading: {x!r}')
            segs[-1][1].append([x[2:]])
        elif x.startswith(' '):
            raise AssertionError(f'unexpected line: {x!r}')
        elif segs and not segs[-1][1]:
            # textwrap breaks a name at its hyphen (EUC-JP): the line then
            # ends in the hyphen, and goes on with no blank.
            segs[-1][0] += ('' if segs[-1][0].endswith('-') else ' ') + x
        else:
            segs.append([x, []])
    got = {'changed': [], 'none': None, 'listed': [], 'anyway': []}
    said = got['said'] = {'sizes': [], 'listed_rows': [], 'anyway_rows': []}
    t = segs[0][0]
    m = CS_HEAD.match(t)
    if not m:
        raise AssertionError(f'unreadable "Character sets" line: {t!r}')
    said['head'] = m[0].rstrip(' ')
    if m['n'] is not None:
        got.update(n=int(m['n']), builds=int(m['b']), words=m['words'],
                   k=0, sides=(m['o'], m['w']))
    else:
        got.update(n=int(m['n2']), builds=int(m['b2']), words=m['words2'],
                   k=int(m['k']), sides=(m['o2'], m['w2']))
        if (m['verb'] == 'differs') != (got['k'] == 1):
            raise AssertionError(f'{m["verb"]} with {got["k"]}')
    t = t[m.end():]
    while True:
        m = CS_SIZE.match(t)
        if not m:
            break
        said['sizes'].append(m[0].rstrip(' '))
        if m['none']:
            x = (m['name'], 'compared', 0, 0, 0)
        elif m['bad']:
            x = (m['name'], 'not compared', None, None, None)
        else:
            parts = m['parts'].split(', ')
            parts[0] = re.sub(r' characters? ', ' ', parts[0], count=1)
            v = {'added': 0, 'removed': 0, 'given other bytes': 0}
            for part in parts:
                n, what = part.split(' ', 1)
                v[what] = int(n)
            x = (m['name'], 'compared', v['added'], v['removed'],
                 v['given other bytes'])
        got['changed'].append(x)
        t = t[m.end():]
    if len(got['changed']) != got['k']:
        raise AssertionError(f'{got["k"]} differ and {len(got["changed"])} '
                             f'said: {segs[0][0]!r}')
    m = CS_NONE.match(t)
    if m:
        got['none'] = m['c'] or ''
        said['none_named'] = m[0].rstrip(' ')
        t = t[m.end():]
    heads = [t] + [x for x, _ in segs[1:]]
    rowss = [r for _, r in segs]
    for head, rows in zip(heads, rowss):
        if head == '' and not rows:
            continue
        for kind, form in (('listed', CS_LISTED), ('anyway', CS_ANYWAY)):
            n = len(rows)
            if head == form.format(n=n):
                break
        else:
            raise AssertionError(f'unreadable heading {head!r} over {rows!r}')
        if got[kind]:
            raise AssertionError(f'{kind} printed twice')
        said[kind] = head
        for row in rows:
            said[kind + '_rows'].append(row[0])
            if kind == 'listed':
                m = re.fullmatch(r'(\S+) \((\S+)\): (.+)', row[0])
                ph = CS_PHRASE.fullmatch(m[3]) if m else None
                if not ph or len(row) < 2:
                    raise AssertionError(f'unreadable build {row!r}')
                chars = ' '.join(row[1:])
                c = re.fullmatch(r'characters its character set changed '
                                 r'\((\d+)\): (.+)', chars)
                cps = ([int(h, 16) for h in
                        re.findall(r'U\+([0-9A-F]{4,6})', c[2])]
                       if c else None)
                if not c or len(cps) != int(c[1]) or \
                        len(cps) != int(ph['n']):
                    raise AssertionError(f'unreadable characters {row!r}')
                got['listed'].append((m[1], m[2], int(ph['n']), ph['via'],
                                      cps))
            else:
                if len(row) != 1:
                    raise AssertionError(f'unreadable build {row!r}')
                m = re.fullmatch(r'(.+?) \((\S+)\): (?:could not be '
                                 r'compared: (.+)|(.+))', row[0])
                if not m:
                    raise AssertionError(f'unreadable build {row!r}')
                if m[3] is not None:
                    got['anyway'].append((m[1], m[2], 'not compared', m[3]))
                else:
                    ph = CS_PHRASE.fullmatch(m[4])
                    if not ph:
                        raise AssertionError(f'unreadable build {row!r}')
                    got['anyway'].append((m[1], m[2], 'named',
                                          (int(ph['n']), ph['via'])))
    return got


def charmaps_held(text, rec, where, sides=None, word=None):
    """What step 2 printed of its character set check without `!!`
    (charmaps_read) against REC, a record of the check as step 2 draws it
    (filter_lc_collate_changes.charmaps_drawn), such as the report's
    step2.character_sets: where it compared nothing, its one line and
    each machine's reason under it (nothing_said), whole, as the record
    keeps them; a NOT RUN, none of its lines and no sentence kept; else
    each line field by field, and
    each sentence the record keeps (its text, each row's text) the whole
    part of the paragraph it is printed as, from where it starts to
    where the next starts; SIDES, the two sides' names, and WORD, what
    the builds are said at both of (tags, builds or sides), where the
    caller has them. Its `!!` are held to the run's warnings elsewhere
    (check_report), and report_data ties them to the record."""
    def no(what, a, b):
        raise AssertionError(f'{where}: step 2 printed {what} {a!r}, its '
                             f'record says {b!r}')
    got = charmaps_read(text)
    if rec['state'] not in ('compared', 'reported'):
        if got is not None:
            no('"Character sets ("', got, rec)
        if rec['state'] == 'not run':
            # Only its `!!`, each held as a warning.
            if 'text' in rec:
                no('a NOT RUN, whose record keeps', rec['text'], None)
            return
        line, whys = nothing_said(text)
        if rec.get('text') != {'line': line}:
            no('the line', line, rec.get('text'))
        if whys != rec.get('why', []):
            no('the reasons', whys, rec.get('why'))
        return
    if got is None:
        no('no "Character sets (" line', None, rec)
    measured = rec['basis'] == 'measured'
    if (got['words'] == 'measured on both machines') != measured or \
            (not measured and not got['words'].startswith(
                'in SUPPORTED at both ')):
        no('the builds as', got['words'], rec['basis'])
    if word is not None and not measured and \
            got['words'] != f'in SUPPORTED at both {word}':
        no('the builds as', got['words'], word)
    if sides is not None and got['sides'] != tuple(sides):
        no('the sides', got['sides'], sides)
    if (got['n'], got['builds']) != (len(rec['charmaps']), rec['builds']):
        no('the counts', (got['n'], got['builds']),
           (len(rec['charmaps']), rec['builds']))
    changed = [(x['new'] if x['old'] == x['new']
                else f"{x['old']} -> {x['new']}", x['state'],
                x.get('added'), x.get('removed'), x.get('other'))
               for x in rec['changed']]
    if got['changed'] != changed:
        no('the charmaps that changed', got['changed'], changed)
    rows = any(rec[k] for k in ('listed', 'anyway', 'unsettled', 'distro'))
    none = (None if not changed or rows else
            'compared ' if rec['not_compared'] else '')
    if got['none'] != none:
        no('"No build\'s LC_COLLATE"', got['none'], none)
    listed = [(x['entry'], x['new'], len(x['codepoints']),
               ', '.join(x['via']) or '?', x['codepoints'])
              for x in rec['listed']]
    if got['listed'] != listed:
        no('the builds it lists', got['listed'], listed)
    anyway = [(x['entry'] if x['entry'] != '-' else
               f"{x['source']} (not in SUPPORTED in this charmap)",
               x['new'], x['state'],
               x['why'] if x['state'] == 'not compared' else
               (x['count'], ', '.join(x['via']) or '?'))
              for x in rec['anyway']]
    if got['anyway'] != anyway:
        no('the builds the summary lists anyway', got['anyway'], anyway)
    # Each sentence kept as printed, whole: the paragraph's part from
    # where it starts to where the next starts, never a fill() of the
    # record (a build's commit is cut there before named() names it) nor
    # a search inside the text (which any prefix passes).
    said = got['said']
    want = {k: said[k] for k in ('head', 'none_named', 'listed', 'anyway')
            if k in said}
    if rec.get('text') != want:
        no('the sentences', want, rec.get('text'))
    for k, rows in (('sizes', 'changed'), ('listed_rows', 'listed'),
                    ('anyway_rows', 'anyway')):
        if said[k] != [x.get('text') for x in rec[rows]]:
            no(f'the lines of {rows}', said[k],
               [x.get('text') for x in rec[rows]])
    for k in ('unsettled', 'distro'):
        if any('text' in x for x in rec[k]):
            no(f'the `!!` of {k}, whose rows keep', rec[k], None)


TR_HEAD = 'Transliteration (LC_CTYPE): '
TR_LIST = re.compile(r"Locale builds whose collating elements are built "
                     r"differently \((?P<n>\d+)\), listed in the summary:")
TR_MORE = re.compile(r"(?P<n>\d+) more locale builds? with collating "
                     r"elements built differently, or not compared, "
                     r"(?P<verb>is|are) listed already\.")
TR_LINE = [
    ('no change', re.compile(
        r"no character set and no locale file's LC_CTYPE changed "
        r"(?P<between>between the \w+), so no collating element is built "
        r"differently\.")),
    ('elements', re.compile(
        r"(?P<e>\d+) collating elements? of (?P<b>\d+) locale builds? "
        r"(?P<dep>depends?) on a transliteration; (?P<n>none|\d+) "
        r"(?P<verb>is|are) built differently at (?P<at>\S+?)\.")),
    ('unmoved', re.compile(
        r"(?P<u>\d+) locale builds? may build a collating element out of a "
        r"transliteration, and nothing (?P<read>they read|it reads) changed "
        r"(?P<between>between the \w+)\.")),
    ('none', re.compile(r"no compared locale build builds a collating "
                        r"element out of a transliteration\.")),
    ('listed already', re.compile(
        r"the (?P<k>\d+) locale builds? that may build a collating element "
        r"out of a transliteration (?P<verb>is|are) listed already, so none "
        r"was compared\.")),
]


def _tr_block(text):
    """The lines of the transliterations' part without `!!`, from the
    first of its lines (its "Transliteration (LC_CTYPE):" line, else its
    list, else its "N more" line) to a blank line or a `!!`; None where
    there is none."""
    lines = text.split('\n')
    at = [i for i, x in enumerate(lines)
          if x.startswith(TR_HEAD)
          or x.startswith('Locale builds whose collating elements')
          or re.match(r'\d+ more locale builds? with collating', x)]
    if not at:
        return None
    out = []
    for x in lines[at[0]:]:
        if not x.strip() or x.startswith('!!'):
            break
        out.append(x)
    if len(out) < at[-1] - at[0] + 1:
        raise AssertionError(f'step 2 printed its transliterations in two '
                             f'places: {[lines[i] for i in at]!r}')
    return out


def translit_read(text):
    """What step 2 printed of its transliterations without `!!`, read
    strictly: None where it printed none of its lines, else {'line': one
    of report_data.TR_LINES or 'no change', its numbers and words,
    'listed': [(entry, charmap, count, via, codepoints)], 'more': N or
    None, 'said': each sentence as printed}. 'said' holds the lines joined
    as printed (a line ending in a hyphen joined with none), cut where
    each part starts and where the next one starts: 'line', 'listed'
    (its heading) and 'more' where printed, and 'listed_rows' [each
    build's line]. A line it cannot place raises."""
    block = _tr_block(text)
    if block is None:
        return None
    segs = []        # [prose, [rows]]
    for x in block:
        if x.startswith('      '):
            if not segs or not segs[-1][1]:
                raise AssertionError(f'characters with no build: {x!r}')
            segs[-1][1][-1].append(x.strip())
        elif x.startswith('  ') and not x.startswith('   '):
            if not segs:
                raise AssertionError(f'a build with no heading: {x!r}')
            segs[-1][1].append([x[2:]])
        elif x.startswith(' '):
            raise AssertionError(f'unexpected line: {x!r}')
        elif segs and not segs[-1][1]:
            # textwrap breaks a name at its hyphen: the line then ends in
            # the hyphen, and goes on with no blank.
            segs[-1][0] += ('' if segs[-1][0].endswith('-') else ' ') + x
        else:
            segs.append([x, []])
    got = {'line': 'no line', 'listed': [], 'more': None}
    said = got['said'] = {'listed_rows': []}
    t = segs[0][0]
    if t.startswith(TR_HEAD):
        t = t[len(TR_HEAD):]
        for name, form in TR_LINE:
            m = re.compile(form.pattern + r'(?= |$)').match(t)
            if m:
                break
        else:
            raise AssertionError(f'unreadable transliteration line: {t!r}')
        got['line'] = name
        said['line'] = TR_HEAD + m[0]
        d = m.groupdict()
        if name == 'elements':
            e, b = int(d['e']), int(d['b'])
            n = 0 if d['n'] == 'none' else int(d['n'])
            if d['n'] == '0' or (d['dep'] == 'depends') != (e == 1) or \
                    (d['verb'] == 'is') != (n < 2) or \
                    m[0].startswith(f"{e} collating elements ") == (e == 1):
                raise AssertionError(f'unreadable transliteration line: '
                                     f'{t!r}')
            got.update(elements=e, builds=b, changed=n, at=d['at'])
        elif name == 'unmoved':
            u = int(d['u'])
            if (d['read'] == 'it reads') != (u == 1):
                raise AssertionError(f'{d["read"]} with {u}: {t!r}')
            got.update(unmoved=u, between=d['between'])
        elif name == 'listed already':
            k = int(d['k'])
            if (d['verb'] == 'is') != (k == 1):
                raise AssertionError(f'{d["verb"]} with {k}: {t!r}')
            got.update(skipped=k)
        elif name == 'no change':
            got.update(between=d['between'])
        t = t[m.end():].lstrip(' ')
    heads = [t] + [x for x, _ in segs[1:]]
    rowss = [r for _, r in segs]
    for head, rows in zip(heads, rowss):
        m = TR_LIST.match(head)
        if m:
            if got['listed'] or int(m['n']) != len(rows) or not rows:
                raise AssertionError(f'unreadable list {head!r} over '
                                     f'{rows!r}')
            said['listed'] = m[0]
            for row in rows:
                said['listed_rows'].append(row[0])
                r = re.fullmatch(r'(\S+) \((\S+)\): (\d+) elements?, '
                                 r'defined in (.+)', row[0])
                chars = ' '.join(row[1:])
                c = re.fullmatch(r'transliterated characters \((\d+)\):'
                                 r'(?: (.+))?', chars)
                cps = ([int(h, 16) for h in
                        re.findall(r'U\+([0-9A-F]{4,})', c[2] or '')]
                       if c else None)
                if not r or not c or len(cps) != int(c[1]):
                    raise AssertionError(f'unreadable build {row!r}')
                got['listed'].append((r[1], r[2], int(r[3]), r[4], cps))
            head = head[m.end():].lstrip(' ')
        elif rows:
            raise AssertionError(f'unreadable heading {head!r} over '
                                 f'{rows!r}')
        if head:
            m = TR_MORE.fullmatch(head)
            if not m or got['more'] is not None or \
                    (m['verb'] == 'is') != (m['n'] == '1'):
                raise AssertionError(f'unreadable line {head!r}')
            got['more'] = int(m['n'])
            said['more'] = head
    return got


def translit_held(text, rec, where, sides=None, word=None, machines=False):
    """What step 2 printed of its transliterations without `!!`
    (translit_read) against REC, a record of the transliterations as step
    2 draws it (filter_lc_collate_changes.charmaps_drawn), such as the
    report's step2.transliteration: none of its lines and no sentence
    kept where the check compared no build, or where all it has are
    builds it could not compare (their
    `!!`), else each line field by field, and each sentence the record
    keeps (its text, each listed build's text) the whole part of the
    lines it is printed as; SIDES, the two sides' names, and WORD, what
    the sides are (tags, builds or sides; MACHINES, two machines), where
    the caller has them. Its `!!` is held to the run's warnings elsewhere
    (check_report), and report_data ties it to the record."""
    def no(what, a, b):
        raise AssertionError(f'{where}: step 2 printed {what} {a!r}, its '
                             f'record says {b!r}')
    got = translit_read(text)
    if rec['state'] not in ('compared', 'reported', 'no change'):
        if got is not None:
            no('its transliteration lines', got, rec)
        # Nothing printed of it: the character set check's line or `!!`
        # says what became of both, and only its record keeps that line.
        if 'text' in rec:
            no('nothing, and its record keeps', rec['text'], None)
        return
    more = (len(rec['skipped']) if rec.get('skipped') and rec.get('line')
            in ('elements', 'unmoved', 'no line') else None)
    if rec['state'] != 'no change' and rec['line'] == 'no line' and \
            more is None:
        # Only builds it could not compare: their `!!` is all it prints.
        if got is not None:
            no('its transliteration lines', got, rec)
        if rec.get('text') != {} or any('text' in x for x in
                                        rec['unsettled'] + rec['skipped']):
            no('nothing, and its record keeps', rec.get('text'), {})
        return
    if got is None:
        no('none of its transliteration lines', None, rec)
    between = ('between the machines' if machines else
               f'between the {word}' if word else None)
    # Each sentence kept as printed, whole, from where it starts to where
    # the next starts (never a fill() of the record, nor a search).
    said = got['said']
    want = {k: said[k] for k in ('line', 'listed', 'more') if k in said}
    if rec.get('text') != want:
        no('the sentences', want, rec.get('text'))
    if rec['state'] == 'no change':
        if got['line'] != 'no change' or got['listed'] or got['more'] \
                is not None:
            no('its transliterations', got, rec)
        if between and got['between'] != between:
            no('the sides as', got['between'], between)
        return
    if said['listed_rows'] != [x.get('text') for x in rec['listed']] or \
            any('text' in x for x in rec['unsettled'] + rec['skipped']):
        no('the lines of its list', said['listed_rows'], rec['listed'])
    if got['line'] != rec['line']:
        no('the line', got['line'], rec['line'])
    want = {'elements': ('elements', 'builds', 'changed'),
            'unmoved': ('unmoved',), 'listed already': ('skipped',)}
    for k in want.get(rec['line'], ()):
        v = len(rec[k]) if k == 'skipped' else rec[k]
        if got[k] != v:
            no(k, got[k], v)
    if sides is not None and rec['line'] == 'elements' and \
            got['at'] != sides[1]:
        no('the new side', got['at'], sides[1])
    if between and rec['line'] == 'unmoved' and got['between'] != between:
        no('the sides as', got['between'], between)
    listed = [(x['entry'], x['new'], x['count'], ', '.join(x['via']),
               x['codepoints']) for x in rec['listed']]
    if got['listed'] != listed:
        no('the builds it lists', got['listed'], listed)
    if got['more'] != more:
        no('"more locale builds ... listed already"', got['more'], more)


MISSING_WORDS = {'not in SUPPORTED': '(not in SUPPORTED)',
                 'not measured on that machine':
                 '(not measured on that machine)'}


def step2_held(rep, d, where):
    """What Step2Report REP read of step 2's text against D, the record
    a test passes (data=) or the report's step2.rules of the audit.sh run
    that printed it (STEP2_RUNS): every line it prints of its rules,
    field by field."""
    def no(what, a, b):
        raise AssertionError(f'{where}: step 2 printed {what} {a!r}, its '
                             f'record says {b!r}')
    if d['state'] == 'not compared':
        if rep.nothing != d['why'] + '.':
            no('"Rules: not compared"', rep.nothing, d['why'])
        return
    t = d['totals']
    want = (t['names'], t['same'], t['differ'], t['not_compared'])
    if rep.totals != want:
        no('the totals', rep.totals, want)
    groups = []
    for x in d['differ']:
        c = x['characters']
        chars = (c['codepoints'] if c['state'] == 'listed' else
                 c['count'] if c['state'] == 'counted' else
                 () if c['state'] == 'none named' else
                 ('not known', c['why']))
        groups.append((x['names'], chars, x['every_rule']))
    if rep.groups != groups:
        no('the groups whose rules differ', rep.groups, groups)
    a = d['added']
    added = {}
    for x in a['rows']:
        if a['state'] == 'notice' and x['name'] == STEP2_C:
            added[STEP2_C] = 'C.UTF-8 !!'
            continue
        sp = x['spellings']
        tail = ', '.join(sp) if isinstance(sp, list) else \
            MISSING_WORDS[sp['state']]
        if x['renamed_from'] != '-':
            tail += f"; renamed from {x['renamed_from']}"
        added[x['name']] = tail
    if rep.added != added:
        no('the files only the new side has', rep.added, added)
    if rep.added_warned != (a['state'] == 'notice' and
                            any(n != STEP2_C for n in added)):
        no('the files only the new side has as a `!!`', rep.added_warned,
           a['state'])
    removed = {x['name']: '' if x['renamed_to'] == '-' else
               f"(renamed to {x['renamed_to']})" for x in d['removed']}
    if rep.removed != removed:
        no('the files only the old side has', rep.removed, removed)
    unread = (flat(f"Not compared, not read among a machine's locale "
                   f"sources ({len(d['unread'])}): "
                   + ', '.join(f"{x['name']} ({'; '.join(x['why'])})"
                               for x in d['unread']))
              if d['unread'] else None)
    if rep.unread != unread:
        no('the entries not read', rep.unread, unread)
    ub = d['unbuilt']
    unbuilt = ub['names'] if ub['state'] == 'listed' else []
    if rep.unbuilt != unbuilt:
        no('the names not in SUPPORTED', rep.unbuilt, unbuilt)
    if rep.not_ascii != d['not_ascii']:
        no('the names not ASCII', rep.not_ascii, d['not_ascii'])


class Step2Report:
    """What step 2 (filter_lc_collate_changes.py) printed, read strictly.

    totals: (names, same, differ, not compared) from its first lines, or
      None when it said nothing was compared (nothing holds why);
    differs: {name: (chars, every)}, chars a list of code points when the
      line lists them, an int when it counts them and names the file, None
      when it says which characters is not known, () when it says the
      lines name none; every is True under "every rule can change";
    added: {name: what follows its arrow}, the not-compared files only the
      new side has, as a plain block or as the `!!` block printed when the
      old side is a tag, whose C is said by the C.UTF-8 `!!` alone (C is
      then added under STEP2_C as 'C.UTF-8 !!' when that `!!` names the old
      side only);
      added_warned: whether they came as the `!!` block;
      removed: {name: its "(renamed to ...)" or ''};
    listed: {name: why}, the `!!` block of names listed in the summary;
    reindex: the names of the "Listed in the summary" line; unbuilt and
      not_ascii: the two notes under it, as printed;
    groups: [(names, characters, every)] as printed, characters read as
      in differs, or ('not known', why); unread: the paragraph of the
      entries of a machine's sources not read, flattened, or None.

    Held to the record of what printed it (step2_held): DATA, or the
    step2.rules of the audit.sh runs whose output holds it, when they
    agree; a run of step 2 by hand writes no record.

    Every count a heading prints must equal the names under it, every line
    of a block it reads must be one of the block's forms, and the totals
    must add up: a block it cannot read raises, never reads as empty. A
    name printed as a bare "C" raises too: step 2 prints that locale as
    STEP2_C everywhere (16.139).
    """

    def __init__(self, out, data=None):
        self.out = out
        self.groups, self.unread = [], None
        self.totals = self.nothing = None
        self.differs, self.added, self.removed = {}, {}, {}
        self.added_warned = False
        self.sides = None
        self.listed, self.reindex = {}, []
        self.unbuilt, self.not_ascii = [], []
        self.reindex_line = False
        # A blank line ends a block, and so does the next heading: pair_check
        # prints its `!!` right above the totals, with no blank line. The
        # next block's indentation is kept.
        out = re.sub(r'(?m)^(?=The sort rules localedef builds|Rules differ|'
                     r'Not compared, no file at |!! Not compared, so listed|'
                     r'!! Not compared, no file at |'
                     r'Listed in the summary \()', '\n', out)
        # These three headings are wrapped at 78, going on at three blanks
        # (16.186), and read here as one line each: the removed heading
        # then still ends in its colon. The names under them are at two.
        joined = None
        while joined != out:
            joined, out = out, re.sub(
                r'(?m)^((?:Not compared, no file at |Rules: not compared, |'
                r'Character sets and transliterations: not compared, )'
                r'[^\n]*)\n   (?=\S)', r'\1 ', out)
        paras = [p.strip('\n') for p in re.split(r'\n(?:[ \t]*\n)+', out)
                 if p.strip()]
        for para in paras:
            lines = para.split('\n')
            head = lines[0]
            if head.startswith('The sort rules localedef builds'):
                self._totals(para)
            elif head == 'Rules differ: none.':
                self._seen('differs')
            elif head.startswith('Rules differ ('):
                self._seen('differs')
                self._differs(lines)
            elif head.startswith('Not compared, no file at ') and \
                    head.endswith('listed under Removed in the summary:'):
                self._seen('removed')
                self._removed(lines)
            elif head.startswith(STEP2_ADDED):
                self._seen('added')
                self._added(lines)
            elif head.startswith('!! ' + STEP2_ADDED):
                self._seen('added')
                self._added_warned(lines)
            elif head.startswith(STEP2_NOT_COMPARED):
                self._seen('listed')
                self._listed(lines)
            elif head.startswith(STEP2_LISTED + ' ('):
                self._seen('reindex')
                self._reindex(lines)
            elif head.startswith("Not compared, not read among a "
                                 "machine's locale sources ("):
                self._seen('unread')
                self.unread = flat(para)
        # Printed right under pair_check's `!!`, with no blank line between.
        nothing = re.findall(r'(?m)^Rules: not compared, (.+)$', out)
        if len(nothing) > 1:
            raise AssertionError('"Rules: not compared" printed twice')
        self.nothing = nothing[0] if nothing else None
        if self.nothing is not None and self.totals is not None:
            raise AssertionError('step 2 printed its totals and "not '
                                 'compared"')
        if self.nothing is None and self.totals is None:
            raise AssertionError(f'step 2 printed neither its totals nor '
                                 f'"not compared":\n{out[:1500]}')
        if self.totals is not None and self.sides:
            # The C.UTF-8 `!!` of a tag without the file C: when it names
            # the old side alone, C is a file only the new side has, which
            # the `!!` of the added files leaves to it.
            old = self.sides[0]
            if re.search(r'(?m)^!! ' + re.escape(old) + r' holds no '
                         r'localedata/locales/C,', out):
                if STEP2_C in self.added:
                    raise AssertionError('C named among the added files '
                                         'and in the C.UTF-8 `!!`')
                self.added[STEP2_C] = 'C.UTF-8 !!'
        for what, names in (('added', self.added), ('removed', self.removed),
                            ('differs', self.differs),
                            ('listed', self.listed),
                            ('listed in the summary', self.reindex),
                            ('not in SUPPORTED', self.unbuilt)):
            if 'C' in names:
                raise AssertionError(f'step 2 printed a bare C among the '
                                     f'{what} names, not {STEP2_C}')
        if self.totals is not None:
            n, same, differ, nc = self.totals
            if n != same + differ + nc:
                raise AssertionError(f'step 2 totals do not add up: '
                                     f'{self.totals}')
            if differ != len(self.differs):
                raise AssertionError(f'{differ} differ and {len(self.differs)}'
                                     f' named under "Rules differ"')
            named = len(self.added) + len(self.removed) + len(self.listed)
            # An entry of a machine's sources not read that the other side
            # holds is counted, and named only on its own line: the run's
            # step2.rules says which (its unread, counted); a run by hand
            # reads no machine's file (glibc_locale_data.machine_folders).
            d_ = self._record(data)
            if d_ is not None and d_.get('state') != 'not compared':
                named += sum(1 for x in d_['unread'] if x['counted'])
            elif self.unread is not None:
                raise AssertionError(
                    'Step2Report read a step 2 text that names entries not '
                    'read, and no record of the run that printed it says '
                    'which of them the totals count: check_report keeps an '
                    'audit.sh run\'s, or the test passes data=')
            if nc != named:
                raise AssertionError(f'{nc} not compared and {named} named '
                                     f'under the not-compared headings')
            if not self.reindex_line:
                raise AssertionError('step 2 compared and printed no '
                                     f'"{STEP2_LISTED}" line')
        d = self._record(data)
        if d is not None:
            step2_held(self, d, 'Step2Report')

    _once = None

    def _record(self, data):
        """The record of what printed this text: DATA, or the step2.rules
        of the audit.sh runs whose output holds it, when they agree; None
        when there is none (a run of step 2 by hand)."""
        if data is not None:
            return data
        runs = [d for out, d in STEP2_RUNS if self.out in out]
        if runs and all(d == runs[0] for d in runs):
            return runs[0]
        return None

    def _seen(self, block):
        self._once = self._once or set()
        if block in self._once:
            raise AssertionError(f'step 2 printed its {block} block twice')
        self._once.add(block)

    def _count(self, head):
        m = re.search(r'\((\d+)\)', head)
        if not m:
            raise AssertionError(f'no count in {head!r}')
        return int(m.group(1))

    def _totals(self, para):
        m = re.search(r'(\d+) name\(s\), locale files and locale\.alias '
                      r'aliases: (\d+) the same, (\d+) differ, '
                      r'(\d+) not compared\.', flat(para))
        if not m:
            raise AssertionError(f'unreadable step 2 totals: {para!r}')
        self.totals = tuple(int(x) for x in m.groups())
        m = re.search(r'The sort rules localedef builds for each locale at '
                      r'(\S+) and at (\S+?)[,:]', flat(para))
        if not m:
            raise AssertionError(f'step 2 totals name no sides: {para!r}')
        self.sides = m.groups()

    def _differs(self, lines):
        want = self._count(lines[0])
        groups, names, desc = [], None, None
        for line in lines[1:]:
            if line.startswith('      '):
                if names is None:
                    raise AssertionError(f'a description with no names '
                                         f'above it: {line!r}')
                desc.append(line.strip())
            elif line.startswith('  ') and not line.startswith('   '):
                if desc:
                    groups.append((names, desc))
                    names, desc = None, None
                names = (names or []) + [line.strip()]
                desc = desc if desc is not None else []
            else:
                raise AssertionError(f'unexpected line under Rules differ: '
                                     f'{line!r}')
        if names is not None:
            if not desc:
                raise AssertionError(f'names with no description: {names}')
            groups.append((names, desc))
        for names, desc in groups:
            text = flat(' '.join(desc))
            every = False
            tail = (', so every rule can change')
            if text.endswith(tail):
                every = True
                text = text[:-len(tail)]
                end = (' a changed line decides how other lines are read or '
                       'where other rules sort')
                if not text.endswith(end):
                    raise AssertionError(f'unreadable every-rule line: '
                                         f'{text!r}')
                text = text[:-len(end)].strip()
            if text.startswith('which characters is not known: '):
                chars = None
                why = ('not known',
                       text[len('which characters is not known: '):])
            elif text == 'the lines that count name no character':
                chars = ()
            elif text == '' and every:
                raise AssertionError('an every-rule line with nothing '
                                     'about the characters above it')
            else:
                m = re.fullmatch(r'(\d+) character\(s\) named by the lines '
                                 r'that changed or are read otherwise; '
                                 r'listed in (\S+)', text)
                if m:
                    chars = int(m.group(1))
                else:
                    m = re.fullmatch(r'characters in the changed rules '
                                     r'\((\d+)\): (.+)', text)
                    if not m:
                        raise AssertionError(f'unreadable characters line: '
                                             f'{text!r}')
                    chars = [int(h, 16) for h in
                             re.findall(r'U\+([0-9A-F]{4,6})', m.group(2))]
                    if len(chars) != int(m.group(1)):
                        raise AssertionError(f'says {m.group(1)} characters '
                                             f'and prints {len(chars)}')
            group = ' '.join(names).split(', ')
            self.groups.append((group, why if chars is None else chars,
                                every))
            for name in group:
                if not name or name in self.differs:
                    raise AssertionError(f'name {name!r} empty or twice')
                self.differs[name] = (chars, every)
        if len(self.differs) != want:
            raise AssertionError(f'Rules differ ({want}) names '
                                 f'{len(self.differs)}')

    def _added(self, lines):
        want = self._count(lines[0])
        for line in lines[1:]:
            if line.startswith('   ') and not line.startswith('    '):
                continue        # the note under the names
            m = re.fullmatch(r'  (\S+) -> (.+)', line)
            if not m:
                raise AssertionError(f'unexpected line under {lines[0]!r}: '
                                     f'{line!r}')
            self.added[m.group(1)] = m.group(2)
        if len(self.added) != want:
            raise AssertionError(f'{lines[0]!r} names {len(self.added)}')

    def _added_warned(self, lines):
        """The `!!` block: a heading wrapped at three blanks that ends in
        ':', then one line per file at five (seven for a line that goes
        on)."""
        want = self._count(lines[0])
        self.added_warned = True
        at = 0
        while not lines[at].endswith(':'):
            at += 1
            if at == len(lines) or not lines[at].startswith('   ') or \
                    lines[at].startswith('     '):
                raise AssertionError(f'unreadable heading {lines[0]!r}')
        for line in lines[at + 1:]:
            m = re.fullmatch(r'     (\S+) -> (.+)', line)
            if not m:
                raise AssertionError(f'unexpected line under {lines[0]!r}: '
                                     f'{line!r}')
            if m.group(1) in self.added:
                raise AssertionError(f'{m.group(1)} named twice')
            self.added[m.group(1)] = m.group(2)
        if len(self.added) != want:
            raise AssertionError(f'{lines[0]!r} names {len(self.added)}')

    def _removed(self, lines):
        want = self._count(lines[0])
        for line in lines[1:]:
            if line.startswith('   ') and not line.startswith('    '):
                continue
            m = re.fullmatch(r'  (\S+)( \(renamed to \S+\))?', line)
            if not m:
                raise AssertionError(f'unexpected line under {lines[0]!r}: '
                                     f'{line!r}')
            self.removed[m.group(1)] = (m.group(2) or '').strip()
        if len(self.removed) != want:
            raise AssertionError(f'{lines[0]!r} names {len(self.removed)}')

    def _listed(self, lines):
        want = self._count(lines[0])
        entries = []
        for line in lines[1:]:
            if line.startswith('     ') and not line.startswith('      '):
                entries.append(line.strip())
            elif line.startswith('       ') and entries:
                entries[-1] += ' ' + line.strip()
            elif line.startswith('   ') and not entries:
                continue        # the heading's own wrapped lines
            else:
                raise AssertionError(f'unexpected line in the listed block: '
                                     f'{line!r}')
        for entry in entries:
            names, sep, why = entry.partition(': ')
            if not sep:
                raise AssertionError(f'a listed entry with no reason: '
                                     f'{entry!r}')
            for name in names.split(', '):
                if name in self.listed:
                    raise AssertionError(f'{name} listed twice')
                self.listed[name] = why
        if len(self.listed) != want:
            raise AssertionError(f'listed ({want}) names {len(self.listed)}')

    def _reindex(self, lines):
        self.reindex_line = True
        want = self._count(lines[0])
        part, notes = [lines[0].split(': ', 1)[1]], []
        for line in lines[1:]:
            if line.startswith('  Not in ') or line.startswith('  Not listed'):
                notes.append([line.strip()])
            elif line.startswith('  ') and notes:
                notes[-1].append(line.strip())
            elif line.startswith('  '):
                part.append(line.strip())
            else:
                raise AssertionError(f'unexpected line under '
                                     f'{STEP2_LISTED}: {line!r}')
        text = ' '.join(part)
        self.reindex = [] if text == 'none' else text.split(', ')
        if len(self.reindex) != want:
            raise AssertionError(f'{STEP2_LISTED} ({want}) names '
                                 f'{len(self.reindex)}')
        for note in notes:
            text = ' '.join(note)
            what, _, names = text.rpartition(': ')
            if what.startswith('Not listed in localedata/SUPPORTED'):
                self.unbuilt = names.split(', ')
            elif what.startswith('Not listed: alias(es) whose name is not '
                                 'ASCII'):
                self.not_ascii = names.split(', ')
            else:
                raise AssertionError(f'unreadable note: {text!r}')


def step2_characters_file(path):
    """{name: (every rule can change, [code point, ...] or None)} from step
    2's step2_rules_characters.<pair>.tsv. Refuses a header or a row of
    another shape, a name twice, and a bare "C": step 2 names glibc's file
    C as STEP2_C there too, as it prints it (16.185)."""
    with open(path, encoding='utf-8') as fh:
        rows = fh.read().split('\n')
    if rows[-1] == '':
        rows.pop()
    if not rows or rows[0] != ('# name\tstate\tevery rule can change\t'
                               'characters'):
        raise AssertionError(f'{path}: no header: {rows[:1]}')
    got = {}
    for row in rows[1:]:
        cells = row.split('\t')
        if (len(cells) != 4 or cells[1] != 'differs'
                or cells[2] not in ('yes', 'no') or cells[0] in got
                or cells[0] == 'C'):
            raise AssertionError(f'{path}: unreadable row {row!r}')
        if cells[3].startswith('not known: '):
            chars = None
        else:
            chars = [int(c[2:], 16) for c in cells[3].split()]
            if any(not re.fullmatch(r'U\+[0-9A-F]{4,}', c)
                   for c in cells[3].split()):
                raise AssertionError(f'{path}: unreadable characters {row!r}')
        got[cells[0]] = (cells[2] == 'yes', chars)
    return got


def locale_file(*body, comment='%'):
    """A minimal locale source file with an LC_COLLATE block."""
    return '\n'.join([f'comment_char {comment}', 'escape_char /', '',
                      'LC_COLLATE', *body, 'END LC_COLLATE', ''])


def backported_c():
    """localedata/locales/C as RHEL8 actually ships it.

    Copied from glibc-2.28-251.el8_10.40 on collaudit8, 2026-09-06 -- not
    invented. Six ellipsis ranges.
    """
    return locale_file(
        'order_start forward',
        '<U0000>', '..', '<UFFFF>',
        '<U00010000>', '..', '<U0001FFFF>',
        '<U00020000>', '..', '<U0002FFFF>',
        '<U000E0000>', '..', '<U000EFFFF>',
        '<U000F0000>', '..', '<U000FFFFF>',
        '<U00100000>', '..', '<U0010FFFF>',
        'UNDEFINED',
        'order_end')


def upstream_c():
    """What replaced all of that: upstream from glibc 2.35, and RHEL9 by
    backport -- collaudit9's and collaudit10's C are byte-identical to each
    other.

    The prose above the keyword is quoted from the real file, and is the trap:
    it names codepoint_collation before declaring it.
    """
    return locale_file(
        "% The keyword 'codepoint_collation' in any part of any LC_COLLATE",
        '% immediately discards all collation information and causes the',
        '% locale to use strcmp/wcscmp for collation comparison.',
        'codepoint_collation')


def tag_charmaps(tag, dest, edit=None):
    """The tag's localedata/charmaps/ in dest, each file gzipped as RHEL
    installs them in /usr/share/i18n/charmaps/, standing in for a machine's
    as a tag's sources stand in for its locale sources. `edit` maps a
    charmap's name to a function of its text: a distro's patch, made by
    hand."""
    arc = subprocess.run(['git', 'archive', tag, 'localedata/charmaps'],
                         cwd=GLIBC_CLONE, capture_output=True,
                         check=True).stdout
    os.mkdir(dest)
    with tarfile.open(fileobj=io.BytesIO(arc)) as tf:
        for member in tf.getmembers():
            if member.isfile():
                name = os.path.basename(member.name)
                data = tf.extractfile(member).read()
                if edit and name in edit:
                    data = edit[name](data.decode('latin-1')).encode('latin-1')
                with open(os.path.join(dest, name + '.gz'), 'wb') as fh:
                    # Level 6, gzip's own default: nothing that reads these
                    # depends on the level, and
                    # gzip.compress's default of 9 took several times as
                    # long per tag.
                    fh.write(gzip.compress(data, compresslevel=6, mtime=0))
    return dest


def swap_alpha_beta(text):
    """ISO-8859-7 with the bytes of alpha and beta swapped: a charmap change
    no RHEL makes, which every Greek build's rules name (through
    iso14651_t1_common)."""
    a = next(ln for ln in text.split('\n') if ln.startswith('<U03B1>'))
    b = next(ln for ln in text.split('\n') if ln.startswith('<U03B2>'))
    assert '/xe1' in a and '/xe2' in b, (a, b)
    return text.replace(a, a.replace('/xe1', '/xe2')).replace(
        b, b.replace('/xe2', '/xe1'))
