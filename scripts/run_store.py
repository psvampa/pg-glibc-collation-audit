#!/usr/bin/env python3
"""The run's facts, run.<pair>.sqlite in the output folder: what audit.sh
alone knows of the run, written by audit.sh as it learns it, and the
commit made for each build, written by the sides
(glibc_locale_data.compared_sides); read by the sides, the steps after
them and report_data.py, which draws everything else from them. This file
holds the schema and the only code that writes or reads it.

Two tables. `run`, one row:
  old, new           each side as the run reads it (a tag, a commit, or a
                     build: without its architecture, and resolved when
                     typed as latest-elN)
  machine_old,       each machine's file exactly as given (its bytes),
  machine_new        both or neither; NULL without the machines' files
  out_dir            the output folder as given (its bytes)
  old_asked,         each side as typed, only when one was latest-elN;
  new_asked          both or neither
  ord, nothing_compared, old_class, new_class
                     the order check's first four words (audit.sh reads and
                     checks them first); NULL until the second write, so
                     that a run cut before them is told apart from one that
                     got there

`build`, a row for each build the run reads (a side named as `rpm -q
glibc` names it, without the architecture), written once the sides are
read (compared_sides), which the steps after them read instead of making
it again:
  name               the build
  commit_id          the commit the sides made for it (40 or 64 hex)

The writer refuses a value outside its set, one machine's file or one
typed side without the other, an empty value, a second write of the order
words, a commit that is not 40 or 64 lowercase hex, and a build already
written (one given twice in one write, with one commit, is one row). The
reader refuses a file that is missing or not a database, without its table
or with other columns, a `run` with no row or more than one, a NULL where
a value is required, a value outside its set, a build named twice or whose
commit is not one, and the order words not written yet (unless asked for
during the run, read_run): never a default.

usage: run_store.py create --db=PATH --old=OLD --new=NEW --out-dir=DIR
                           [--old-node=FILE --new-node=FILE]
                           [--old-asked=SIDE --new-asked=SIDE]
       run_store.py order --db=PATH --order=ORDER --nothing=NOTHING
                          --old-class=CLASS --new-class=CLASS
"""
import argparse
import collections
import contextlib
import os
import sqlite3
import sys
import urllib.parse

ORDERS = ('same', 'forward', 'undetermined')
NOTHING = ('commit', 'tree', 'none')
CLASSES = ('tag', 'commit', 'build')

COLUMNS = ('id', 'old', 'new', 'machine_old', 'machine_new', 'out_dir',
           'old_asked', 'new_asked', 'ord', 'nothing_compared', 'old_class',
           'new_class')


def _in(col, values):
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


SCHEMA = f"""
CREATE TABLE run (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  old TEXT NOT NULL CHECK (typeof(old) = 'text' AND old <> ''),
  new TEXT NOT NULL CHECK (typeof(new) = 'text' AND new <> ''),
  machine_old BLOB CHECK (machine_old IS NULL OR
                          (typeof(machine_old) = 'blob'
                           AND length(machine_old) > 0)),
  machine_new BLOB CHECK (machine_new IS NULL OR
                          (typeof(machine_new) = 'blob'
                           AND length(machine_new) > 0)),
  out_dir BLOB NOT NULL CHECK (typeof(out_dir) = 'blob'
                               AND length(out_dir) > 0),
  old_asked TEXT CHECK (old_asked IS NULL OR
                        (typeof(old_asked) = 'text' AND old_asked <> '')),
  new_asked TEXT CHECK (new_asked IS NULL OR
                        (typeof(new_asked) = 'text' AND new_asked <> '')),
  ord TEXT CHECK (ord IS NULL OR {_in('ord', ORDERS)}),
  nothing_compared TEXT CHECK (nothing_compared IS NULL OR
                               {_in('nothing_compared', NOTHING)}),
  old_class TEXT CHECK (old_class IS NULL OR {_in('old_class', CLASSES)}),
  new_class TEXT CHECK (new_class IS NULL OR {_in('new_class', CLASSES)}),
  CHECK ((machine_old IS NULL) = (machine_new IS NULL)),
  CHECK ((old_asked IS NULL) = (new_asked IS NULL)),
  CHECK ((ord IS NULL) = (nothing_compared IS NULL) AND
         (ord IS NULL) = (old_class IS NULL) AND
         (ord IS NULL) = (new_class IS NULL))
)
"""

BUILD_COLUMNS = ('name', 'commit_id')

BUILD_SCHEMA = """
CREATE TABLE build (
  name TEXT PRIMARY KEY NOT NULL CHECK (typeof(name) = 'text' AND name <> ''),
  commit_id TEXT NOT NULL CHECK (typeof(commit_id) = 'text'
                                 AND length(commit_id) IN (40, 64)
                                 AND commit_id NOT GLOB '*[^0-9a-f]*')
)
"""

Run = collections.namedtuple('Run', [
    'old', 'new', 'machine_old', 'machine_new', 'out_dir', 'old_asked',
    'new_asked', 'order', 'nothing_compared', 'old_class', 'new_class'])


class StoreError(Exception):
    pass


def _connect(path, mode):
    """The database at PATH, opened read-only ('ro'), read-write ('rw'),
    or created ('rwc'): never created by a reader or by the second write,
    which would read an empty file as a run that wrote nothing. The
    address names no host ('file://' and the path): a path that starts
    with two slashes is then a path, never a host SQLite refuses."""
    uri = 'file://' + urllib.parse.quote(os.fsencode(os.path.abspath(path))) \
        + '?mode=' + mode
    try:
        return sqlite3.connect(uri, uri=True, isolation_level=None)
    except sqlite3.Error as e:
        raise StoreError(f'{path}: cannot open: {e}')


def _text(what, value):
    if not isinstance(value, str) or value == '':
        raise StoreError(f'{what} {value!r} is not a name')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        raise StoreError(f'{what} {value!r} is not UTF-8')
    return value


def _bytes(what, value):
    if not isinstance(value, bytes) or value == b'':
        raise StoreError(f'{what} {value!r} is not a path')
    return value


def _one_of(what, value, allowed):
    if value not in allowed:
        raise StoreError(f'{what} {value!r} is none of {allowed}')
    return value


def create(path, old, new, out_dir, machines=None, asked=None):
    """A new database at PATH with the run's first facts: the sides, the
    output folder, each machine's file (a pair of bytes, or None) and each
    side as typed when one was latest-elN (a pair, or None). PATH must not
    exist, nor its journal: audit.sh removes those an earlier run left."""
    old = _text('old', old)
    new = _text('new', new)
    out_dir = _bytes('out_dir', out_dir)
    if machines is None:
        m = (None, None)
    else:
        if len(machines) != 2:
            raise StoreError(f'machines {machines!r} is not two files')
        m = (_bytes('old machine file', machines[0]),
             _bytes('new machine file', machines[1]))
    if asked is None:
        k = (None, None)
    else:
        if len(asked) != 2:
            raise StoreError(f'asked {asked!r} is not two sides')
        k = (_text('old side asked', asked[0]),
             _text('new side asked', asked[1]))
    for p in (path, path + '-journal'):
        if os.path.lexists(p):
            raise StoreError(f'{p} is there already: an earlier run\'s')
    with contextlib.closing(_connect(path, 'rwc')) as c:
        try:
            c.execute('BEGIN')
            c.execute(SCHEMA)
            c.execute(BUILD_SCHEMA)
            c.execute('INSERT INTO run (id, old, new, machine_old, '
                      'machine_new, out_dir, old_asked, new_asked) '
                      'VALUES (1, ?, ?, ?, ?, ?, ?, ?)',
                      (old, new, m[0], m[1], out_dir, k[0], k[1]))
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write the run: {e}')


def write_order(path, order, nothing, old_class, new_class):
    """The order check's first four words, once, into the run PATH holds."""
    _one_of('order', order, ORDERS)
    _one_of('nothing compared', nothing, NOTHING)
    _one_of('old class', old_class, CLASSES)
    _one_of('new class', new_class, CLASSES)
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_connect(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            cur = c.execute('UPDATE run SET ord = ?, nothing_compared = ?, '
                            'old_class = ?, new_class = ? '
                            'WHERE id = 1 AND ord IS NULL',
                            (order, nothing, old_class, new_class))
            if cur.rowcount != 1:
                c.execute('ROLLBACK')
                raise StoreError(f'{path}: no run whose order words are '
                                 f'still to be written')
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write the order words: {e}')


def write_builds(path, builds):
    """Each build the run reads, (name, commit) pairs, into the run PATH
    holds: once, by the sides; a pair given twice is one row."""
    rows = list(dict.fromkeys(builds))
    for name, commit in rows:
        _text('build', name)
        if not isinstance(commit, str) or len(commit) not in (40, 64) or \
                commit.strip('0123456789abcdef'):
            raise StoreError(f'build {name}: {commit!r} is not a commit')
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_connect(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            c.executemany('INSERT INTO build (name, commit_id) VALUES (?, ?)',
                          rows)
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write the builds: {e}')


def builds(path):
    """{build: commit} of the run PATH holds, every row checked; a
    StoreError otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_connect(path, 'ro')) as c:
        try:
            cols = tuple(r[1] for r in c.execute('PRAGMA table_info(build)'))
            if sorted(cols) != sorted(BUILD_COLUMNS):
                raise StoreError(f'{path}: the table build has the columns '
                                 f'{cols}')
            rows = c.execute('SELECT name, commit_id FROM build').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    out = {}
    for name, commit in rows:
        _text('build', name)
        if name in out:
            raise StoreError(f'{path}: the build {name} twice')
        if not isinstance(commit, str) or len(commit) not in (40, 64) or \
                commit.strip('0123456789abcdef'):
            raise StoreError(f'{path}: build {name}: {commit!r} is not a '
                             f'commit')
        out[name] = commit
    return out


def read(path):
    """The run PATH holds, every fact checked; a StoreError otherwise."""
    return _read(path, during=False)


def read_run(path):
    """The run PATH holds while it runs: as read(), but the order words
    may still be all NULL (the sides and the order check run before they
    are written)."""
    return _read(path, during=True)


def _read(path, during):
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_connect(path, 'ro')) as c:
        try:
            cols = tuple(r[1] for r in c.execute('PRAGMA table_info(run)'))
            if not cols:
                raise StoreError(f'{path} holds no table run')
            if sorted(cols) != sorted(COLUMNS):
                raise StoreError(f'{path}: the table run has the columns '
                                 f'{cols}')
            rows = c.execute('SELECT old, new, machine_old, machine_new, '
                             'out_dir, old_asked, new_asked, ord, '
                             'nothing_compared, old_class, new_class '
                             'FROM run').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    if len(rows) != 1:
        raise StoreError(f'{path} holds {len(rows)} runs, not one')
    r = Run(*rows[0])
    if r.order is None and not during:
        raise StoreError(f'{path}: the order words were never written: the '
                         f'run stopped before them')
    _text('old', r.old)
    _text('new', r.new)
    _bytes('out_dir', r.out_dir)
    if (r.machine_old is None) != (r.machine_new is None):
        raise StoreError(f'{path}: one machine file without the other')
    if r.machine_old is not None:
        _bytes('old machine file', r.machine_old)
        _bytes('new machine file', r.machine_new)
    if (r.old_asked is None) != (r.new_asked is None):
        raise StoreError(f'{path}: one side asked without the other')
    if r.old_asked is not None:
        _text('old side asked', r.old_asked)
        _text('new side asked', r.new_asked)
    if not during or any(w is not None for w in (
            r.order, r.nothing_compared, r.old_class, r.new_class)):
        _one_of('order', r.order, ORDERS)
        _one_of('nothing compared', r.nothing_compared, NOTHING)
        _one_of('old class', r.old_class, CLASSES)
        _one_of('new class', r.new_class, CLASSES)
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='cmd')
    cr = sub.add_parser('create')
    cr.add_argument('--db', required=True)
    cr.add_argument('--old', required=True)
    cr.add_argument('--new', required=True)
    cr.add_argument('--out-dir', required=True)
    cr.add_argument('--old-node')
    cr.add_argument('--new-node')
    cr.add_argument('--old-asked')
    cr.add_argument('--new-asked')
    od = sub.add_parser('order')
    od.add_argument('--db', required=True)
    od.add_argument('--order', required=True)
    od.add_argument('--nothing', required=True)
    od.add_argument('--old-class', required=True)
    od.add_argument('--new-class', required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'create':
            nodes = (a.old_node, a.new_node)
            if (nodes[0] is None) != (nodes[1] is None):
                raise StoreError('--old-node and --new-node go together')
            asked = (a.old_asked, a.new_asked)
            if (asked[0] is None) != (asked[1] is None):
                raise StoreError('--old-asked and --new-asked go together')
            create(a.db, a.old, a.new, os.fsencode(a.out_dir),
                   None if nodes[0] is None else
                   tuple(os.fsencode(n) for n in nodes),
                   None if asked[0] is None else asked)
        elif a.cmd == 'order':
            write_order(a.db, a.order, a.nothing, a.old_class, a.new_class)
        else:
            ap.error('create or order')
    except StoreError as e:
        print(f'error: run_store: {e}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
