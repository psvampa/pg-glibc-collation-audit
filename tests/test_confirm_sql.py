"""scripts/confirm_sql.py and `locale_order.py --compare --sql-to`.

The SQL files the comparison writes from the three recorded measurements
(tests/locale_order/rhel*.extract.tar.gz), and the reader of two servers'
outputs, on outputs PostgreSQL really printed for those very files
(tests/confirm_sql/, gzip), each run with the file on stdin as postgres,
stdout and stderr merged by the server's own shell (`psql -X -d DB -f -
2>&1`), nothing written in the database:

  rhel8-to-rhel9.UTF8.{el8,el9}.out        collaudit8 (glibc-2.28-251.el8_10.40)
                                           and collaudit9 (2.34-275.el9_8),
                                           PostgreSQL 18.6, database postgres
  rhel9-to-rhel10.UTF8.{el9,el10}.out      collaudit9 and collaudit10
                                           (2.39-128.el10_2), PostgreSQL 18.6
  rhel8-to-rhel9.UTF8.node{0,1}.pg1N.out   collaudittest node0 (el8, the same
                                           build as collaudit8) and node1 (el9,
                                           a replica of node0 never repaired,
                                           whose collations were made on 2.28:
                                           PostgreSQL warns), PostgreSQL 14.24,
                                           15.19, 16.15 and 17.11
  rhel8-to-rhel9.LATIN{1,9}.{el8,el9}.out  an environment of this change's own,
                                           el8 with PostgreSQL 18.6 and el9 with
                                           Percona's 17.11, glibc brought to the
                                           fixtures' builds by dnf (el9's from
                                           Rocky's vault of 9.8), in databases
                                           LATIN1 and LATIN9
  rhel8-to-rhel9.UTF8.wrongdb.el8.out      the UTF8 file in that LATIN1 database
  rhel8-to-rhel9.UTF8.nolangpack.el8.out   that el8 with every langpack but
                                           English removed and PostgreSQL
                                           restarted: the collations stay in the
                                           catalog, their locales are gone
  rhel8-to-rhel9.UTF8.es.el9.out           that el9 with PostgreSQL's
                                           translations installed, the database
                                           and its collations marked as made on
                                           2.28 (as a replica's are), run with
                                           `-f "/tmp/confirm 8.1.sql"`, LANG and
                                           lc_messages es_ES: PostgreSQL warns
                                           per collation in Spanish, and on
                                           connecting in English

Besides step 11's pairs, the UTF8 files test the strings of several
characters that a locale's compiled sort table names as changed (a pair
from the two tables) and, under one collation, every answer of the
characters whose rules (LC_CTYPE) change.

The SQL files under tests/confirm_sql/ are the ones the comparison writes
today (WrittenFromTheRecordedMeasurements checks it byte for byte): an
output names the file it answers by its id, a hash of the file, so a change
to what the files say needs the outputs recorded again. Four of them, each
with the two outputs of PostgreSQL 18.6 (UTF8) or of that environment
(LATIN1, LATIN9) and the reader's reading of the two, are command 3's
examples in examples/ (TheCommand3Examples).

A refusal is asserted by its message, and every case of a refusal is a
real output with the one thing the case names changed.
"""
import gzip
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

import _harness  # also puts scripts/ on sys.path

import confirm_sql as c
import locale_order as m

DATA = os.path.join(_harness.TESTS_DIR, 'confirm_sql')
MEASURED = os.path.join(_harness.TESTS_DIR, 'locale_order')
SCRIPT = os.path.join(_harness.SCRIPTS_DIR, 'confirm_sql.py')
LOCALE_ORDER = os.path.join(_harness.SCRIPTS_DIR, 'locale_order.py')

SEP = 'bytes ' + m.spaced(m.SEPARATOR)


def chains_of(compared, chains, probes=None, first='U+0041'):
    """A 'told apart' finding (locale_order.change_data) compared by COMPARED,
    one of CHAINS, (where it was measured, its test), for each, each of the
    character FIRST and the next; PROBES its probe pairs, one of letters,
    U+0063 and U+0064, by default."""
    probes = probes or [{'level': 'letters', 'state': 'pair', 'pair': [
        'U+0063', 'U+0064'], 'from_the_end': False}]
    after = f'U+{m.code_point(first) + 1:04X}'
    return {'kind': 'told apart', 'count': len(chains), 'compared': compared,
            'probes': probes, 'listed': 'too many', 'pairs': [],
            'chains': [{'runs': [[first, after]], 'before': 'letters',
                        'now': 'case', 'measured': side, 'test': test}
                       for side, test in chains]}
PAIRS = {'89': 'rhel8-to-rhel9', '910': 'rhel9-to-rhel10'}

_TMP = tempfile.mkdtemp(prefix='confirm_sql_tests_')


def tearDownModule():
    shutil.rmtree(_TMP, True)


def recorded(name):
    """A file of tests/confirm_sql/, ungzipped once into a folder of this
    module: its path."""
    path = os.path.join(_TMP, name)
    if not os.path.exists(path):
        with gzip.open(os.path.join(DATA, name + '.gz'), 'rb') as src, \
                open(path, 'wb') as f:
            shutil.copyfileobj(src, f)
    return path


def measurement(n):
    """The measurement inside tests/locale_order/rhelN.extract.tar.gz."""
    path = os.path.join(_TMP, f'rhel{n}.out')
    if not os.path.exists(path):
        with tarfile.open(os.path.join(MEASURED, f'rhel{n}.extract.tar.gz'),
                          'r:gz') as t:
            member = t.getmember('locale_order.out')
            with t.extractfile(member) as src, open(path, 'wb') as f:
                shutil.copyfileobj(src, f)
    return path


def sql(pair, encoding):
    return recorded(f'{PAIRS[pair]}.{encoding}.sql')


def out(pair, encoding, where):
    return recorded(f'{PAIRS[pair]}.{encoding}.{where}.out')


def mutant(path, change, name):
    """A copy of the output at path with change(text) applied, which must
    change it."""
    with open(path, encoding='utf-8') as f:
        text = f.read()
    new = change(text)
    if new == text:
        raise AssertionError(f'the change for {name} changed nothing')
    dest = os.path.join(_TMP, name)
    with open(dest, 'w', encoding='utf-8') as f:
        f.write(new)
    return dest


def joined(text):
    """What read printed, with each line it cut at 78 columns joined back
    to the line it continues: a line indented by 3 (under a line of its
    own), 4 (under a refusal) or 7 spaces (under a name or a note)."""
    out = []
    for line in text.split('\n'):
        lead = len(line) - len(line.lstrip(' '))
        if out and line.strip() and lead in (3, 4, 7):
            out[-1] += ' ' + line.strip()
        else:
            out.append(line)
    return '\n'.join(out)


def read(sql_path, old, new):
    """(exit status, stdout, stderr) of `confirm_sql.py read`, each
    joined(); no line of either is wider than 78 columns, but one holding
    a word of 40 characters or more (16.355)."""
    # Run from _TMP, where the files are, with short paths: a path of 40
    # characters or more (the suite's temporary folders are) would exempt
    # its line from the width check.
    args = [os.path.relpath(x, _TMP) if x.startswith(_TMP + os.sep) else x
            for x in (sql_path, old, new)]
    p = subprocess.run([sys.executable, SCRIPT, 'read', *args], cwd=_TMP,
                       capture_output=True, text=True)
    wide = _harness.wide_lines(p.stdout) + _harness.wide_lines(p.stderr)
    if wide:
        raise AssertionError(f'read printed {len(wide)} line(s) wider than 78 '
                             f'columns: {wide}')
    return p.returncode, joined(p.stdout), joined(p.stderr)


def refusals(stdout):
    """The reasons under REFUSED, one per line, or None when not refused."""
    lines = stdout.split('\n')
    if not any(x.startswith('REFUSED: ') for x in lines):
        return None
    start = next(i for i, x in enumerate(lines) if x.startswith('REFUSED: '))
    out = []
    for line in lines[start + 1:]:
        if not line.startswith('  '):
            break
        out.append(line[2:])
    return out


def confirmed(stdout):
    """(tests, total) of the Confirmed line, or None."""
    m_ = re.search(r'^Confirmed in PostgreSQL: (\d+) of (\d+) tests ', stdout,
                   re.M)
    return (int(m_.group(1)), int(m_.group(2))) if m_ else None


# --- the files the comparison writes ----------------------------------------

class WrittenFromTheRecordedMeasurements(unittest.TestCase):
    """--sql-to on the two RHEL pairs: which files, what each tests, under
    which names, what each says it does not test; counts and names parsed
    from the files, and the files the recorded outputs answer."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(dir=_TMP)
        cls.runs = {}
        for pair, (a, b) in (('89', (8, 9)), ('910', (9, 10))):
            prefix = os.path.join(cls.dir, f'confirm.{pair}')
            # The characters file of the same run, for the 8 -> 9 check below.
            p = _harness.held_compare(
                [sys.executable, LOCALE_ORDER, '--compare', measurement(a),
                 measurement(b), '--sql-to', prefix, '--characters-to',
                 os.path.join(cls.dir, f'chars.{pair}.tsv')],
                env=dict(os.environ, PYTHONIOENCODING='utf-8'),
                data_to=os.path.join(cls.dir, f'run.{pair}.sqlite'))
            cls.runs[pair] = (p.returncode, p.stdout.decode('utf-8'),
                              p.stderr.decode('utf-8'), prefix)

    def written(self, pair):
        rc, stdout, stderr, prefix = self.runs[pair]
        self.assertEqual((rc, stderr), (0, ''))
        base = os.path.basename(prefix)
        return {re.fullmatch(re.escape(base) + r'\.(\w+)\.sql', x).group(1):
                os.path.join(self.dir, x) for x in os.listdir(self.dir)
                if x.startswith(base + '.')}

    def test_one_file_per_database_encoding(self):
        self.assertEqual(sorted(self.written('89')),
                         ['LATIN1', 'LATIN9', 'UTF8'])
        self.assertEqual(sorted(self.written('910')), ['UTF8'])

    def test_each_file_is_written_with_its_count(self):
        """Each SQL file drawn from the run's database (whose lines in the
        report _harness.step11_sql_held holds to it) is on disk, under its
        encoding, with that many tests."""
        import report_data
        for pair in ('89', '910'):
            rc, stdout, stderr, prefix = self.runs[pair]
            said = report_data.step11_stored(os.path.join(
                self.dir, f'run.{pair}.sqlite'))['sql']['files']
            files = self.written(pair)
            self.assertEqual(sorted(x['encoding'] for x in said),
                             sorted(files))
            for x in said:
                self.assertEqual(c.Sql(files[x['encoding']]).tests,
                                 x['tests'])
            self.assertIn('  python3 scripts/confirm_sql.py read FILE old.out '
                          'new.out', stdout.split('\n'))

    def test_what_each_file_tests(self):
        """Distinct pairs per file, and the names each runs them under:
        every name `locale -a` gives the group and the alias PostgreSQL
        makes for it in that encoding."""
        got = {}
        for pair in ('89', '910'):
            for enc, path in self.written(pair).items():
                s = c.Sql(path)
                got[pair, enc] = {name: len(tests) for name, (line, tests)
                                  in s.collations.items()}
        self.assertEqual(got, {
            ('89', 'UTF8'): {'C.utf8': 2141, 'ko_KR': 1, 'ko_KR.utf8': 1,
                             'or_IN': 10520, 'or_IN.utf8': 10520, 'sv_FI': 12,
                             'sv_FI.utf8': 12, 'sv_SE': 12, 'sv_SE.utf8': 12,
                             'en_US.utf8': 25531},
            ('89', 'LATIN1'): {'sv_FI': 2, 'sv_FI.iso88591': 2, 'sv_SE': 2,
                               'sv_SE.iso88591': 2, 'swedish': 2},
            ('89', 'LATIN9'): {'sv_FI.iso885915@euro': 3, 'sv_FI@euro': 3,
                               'sv_SE': 3, 'sv_SE.iso885915': 3},
            ('910', 'UTF8'): {'th_TH': 10561, 'th_TH.utf8': 10561,
                              'en_US.utf8': 23814}})

    def notes(self, pair, enc):
        return c.Sql(self.written(pair)[enc]).notes

    def test_pairs_a_database_cannot_store_are_counted(self):
        self.assertIn('not tested: C.utf8: 264 pair(s) whose strings a UTF8 '
                      'database cannot store', self.notes('89', 'UTF8'))

    def test_a_change_without_a_pair_is_named_with_why(self):
        """On the two RHEL pairs every such group is read from the sort
        tables; the words of a group compared by the measured test pairs
        are held in test_each_route_names_a_change_without_a_pair."""
        notes = self.notes('89', 'UTF8')
        # ko_KR.utf8's three such pairs are decided unchanged (28.1).
        self.assertEqual([x for x in notes
                          if x.startswith('not tested: ko_KR.utf8:')
                          and 'cannot decide' in x], [])
        for name, count, why in (
                ('or_IN, or_IN.utf8', '1', 'chain(s) of neighbours told '
                 'apart differently for which no test text was found'),
                ('sv_FI.utf8, sv_SE.utf8', '12', 'pair(s) of neighbours the '
                 'sort tables cannot decide')):
            with self.subTest(name=name, why=why):
                self.assertIn(f'not tested: {name}: {count} {why}', notes)

    def test_a_chain_read_from_the_tables_is_labelled_so(self):
        """Point 2 of the 25.1 review: told_apart_sql gives each test the
        label its chain has, 'table' for one read from both machines' compiled
        sort tables and else the machine it was measured on."""
        for compared, side, want in ((['table'], 'table', 'table'),
                                     (['letters'], 'new', 'new'),
                                     (['letters'], 'both', 'both')):
            with self.subTest(compared=compared, side=side):
                test = {'state': 'pair', 'before': '<', 'now': '>',
                        **({'text': ['U+0061', 'U+0062']} if side == 'table'
                           else {'level': 'letters'})}
                self.assertEqual(m.told_apart_sql(chains_of(
                    compared, [(side, test)])), [(
                        'test', ('U+0061',), ('U+0062',), '<', '>', want)
                        if side == 'table' else (
                        'test', ('U+0041', SEP, 'U+0064'),
                        ('U+0042', SEP, 'U+0063'), '<', '>', want)])

    def test_each_route_names_a_change_without_a_pair(self):
        """What the SQL files say of a chain with no test and of pairs not
        decided, on each route of a group: its pairs read from the sort
        tables, or compared by the measured test pairs, which no RHEL pair
        takes since step 11 reads the tables (25.1)."""
        for compared, why, chains, pairs in (
                (['table'], 'tables', 'for which no test text was found',
                 'sort tables'),
                (['letters'], 'measured', 'at no level a measured pair '
                 'compares', 'measurement')):
            with self.subTest(compared=compared):
                self.assertEqual(m.told_apart_sql(chains_of(
                    compared, [('both', {'state': 'none'})] * 2)), [(
                        'untested', 2, 'chain(s) of neighbours told apart '
                        f'differently {chains}')])
                self.assertEqual(m.undecided_sql({'count': 3, 'why': why}), [(
                    'untested', 3, f'pair(s) of neighbours the {pairs} '
                    'cannot decide')])

    def test_a_locale_postgresql_does_not_import_is_named_in_every_file(self):
        rc, stdout, stderr, prefix = self.runs['910']
        line = ('not checked in PostgreSQL by this file: th_TH, th_TH.tis620, '
                'thai: PostgreSQL imports no collation of its encoding, '
                'TIS-620')
        self.assertIn(line, self.notes('910', 'UTF8'))
        # Written as the entry of that group's order (16.413), which the
        # summary page marks on the group.
        import report_data
        sql = report_data.step11_stored(os.path.join(
            self.dir, 'run.910.sqlite'))['sql']
        self.assertEqual([(x['names'], x['about'])
                          for x in sql['not_checked']],
                         [(['aa_ER.utf8@saaho', 'aa_ER@saaho'], 'unknown'),
                          (['th_TH', 'th_TH.tis620', 'thai'], 'order')])

    def test_a_locale_not_on_the_new_machine_is_named_in_every_file(self):
        for enc in ('UTF8', 'LATIN1', 'LATIN9'):
            with self.subTest(encoding=enc):
                self.assertIn('not checked in PostgreSQL by this file: '
                              'en_US.utf8@ampm, en_US@ampm: it is not on the '
                              'new machine', self.notes('89', enc))

    def test_the_names_that_disappear_are_a_list_not_a_test(self):
        for pair, names in (('89', ["('en_US.utf8@ampm'), ('en_US@ampm')"]),
                            ('910', ["('aa_ER.utf8@saaho'), ('aa_ER@saaho')"])):
            with open(self.written(pair)['UTF8']) as f:
                text = f.read()
            self.assertIn(f'JOIN (VALUES {names[0]}) AS g(name)', text)

    def test_every_pair_is_one_the_characters_file_names(self):
        """The pairs of the UTF8 file of 8 -> 9, against the test column
        of the characters file the same comparison writes, read the other
        way: tokens to bytes, the parts joined by ' + ' as written, the
        separator among them as its bytes (16.187). The file is never what the
        SQL is made from. That a name is of the bytes step 11 measured is
        BytesOfAnotherEncoding's."""
        chars = os.path.join(self.dir, 'chars.89.tsv')
        self.assertEqual(self.runs['89'][0], 0)

        def to_bytes(text):
            parts = []
            for piece in text.split(' + '):
                tokens = piece.split(' ')
                i = 0
                while i < len(tokens):
                    if tokens[i].startswith('U+'):
                        parts.append(chr(int(tokens[i][2:], 16)).encode('utf-8'))
                        i += 1
                    else:
                        self.assertEqual(tokens[i], 'bytes')
                        j = i + 1
                        while j < len(tokens) and re.fullmatch('[0-9A-F]{2}',
                                                               tokens[j]):
                            j += 1
                        parts.append(bytes.fromhex(''.join(tokens[i + 1:j])))
                        i = j
            return b''.join(parts)

        from_file, unstorable = set(), 0
        with open(chars, encoding='utf-8') as f:
            for line in f:
                cols = line.rstrip('\n').split('\t')
                if len(cols) != 8 or cols[1] not in ('moved',
                                                     'told apart differently'):
                    continue
                if cols[4] == '-' or 'UTF-8' not in self.codeset_of(cols[0]):
                    continue
                a, b = (to_bytes(x) for x in cols[4].split(' / '))
                try:
                    a.decode('utf-8'), b.decode('utf-8')
                except UnicodeDecodeError:
                    unstorable += 1
                    continue
                from_file.add((cols[0], a.hex(), b.hex(), cols[5], cols[6]))
        in_sql = set()
        # The pairs of the strings a changed table names are 'table' too:
        # the characters file has no test column for them.
        several = self.named_several('89')
        with open(self.written('89')['UTF8']) as f:
            group = None
            for line in f:
                m_ = re.match(r'-- collation (\S+): (.*)$', line)
                if m_:
                    group = m_.group(2).replace(', ', ',')
                m_ = re.match(r"\(\d+, '([0-9a-f]+)', '([0-9a-f]+)', "
                              r"'([<>])', '([<>])', '(both|old|new|table)'",
                              line)
                if m_ and not (m_.group(5) == 'table' and m_.group(1)
                               in several.get(group, ())):
                    in_sql.add((group,) + m_.groups()[:4])
        # With the pairs read from the sort tables (25.1): their test texts
        # are whole strings, each as its characters or its bytes.
        self.assertEqual(len(in_sql), 11803)
        # C.utf8 264, or_IN 2 and sv_FI.utf8 1, as the file's "not tested"
        # lines count them.
        self.assertEqual(unstorable, 267)
        self.assertEqual(in_sql, from_file)

    def named_several(self, pair):
        """{group: the hexadecimal of each string of several characters
        its changed table names}, from the characters file: the strings
        the SQL file pairs one each, labelled 'table' as the chains read
        from the sort tables are."""
        out = {}
        for cols in self.characters_file(pair):
            if cols[1] == 'sort table changed' and re.fullmatch(
                    r'U\+\w+( U\+\w+)+', cols[2]):
                out.setdefault(cols[0], set()).add(''.join(
                    chr(int(x[2:], 16)) for x in cols[2].split(' ')).encode(
                        'utf-8').hex())
        return out

    def rows_of(self, pair):
        """{(collation, kind): [the VALUES lines]} of the UTF8 file, kind
        'table' for a table's pair, 'ctype' for an LC_CTYPE row."""
        got = {}
        with open(self.written(pair)['UTF8']) as f:
            name = None
            for line in f:
                m_ = re.match(r'-- collation (\S+): ', line)
                if m_:
                    name = m_.group(1)
                if re.match(r"\(\d+, '[0-9a-f]+', '[0-9a-f]+', '[<>]', "
                            r"'[<>]', 'table'\)", line):
                    got.setdefault((name, 'table'), []).append(line)
                elif c.CTYPE_ROW.fullmatch(line.rstrip('\n')):
                    got.setdefault((name, 'ctype'), []).append(line)
        return got

    def characters_file(self, pair):
        """The rows of the characters file of the same comparison."""
        self.assertEqual(self.runs[pair][0], 0)
        with open(os.path.join(self.dir, f'chars.{pair}.tsv'),
                  encoding='utf-8') as f:
            return [line.rstrip('\n').split('\t') for line in f
                    if not line.startswith('#')]

    def test_a_table_names_strings_of_several_characters_with_a_pair(self):
        """Each string of several characters a changed table names gets one
        pair, the string against a single character or its own first
        character followed by one, under every name of its group; the
        characters file, read apart, says which strings those are."""
        for pair, group, names in (
                ('89', 'or_IN,or_IN.utf8', ('or_IN', 'or_IN.utf8')),
                ('910', 'th_TH.utf8', ('th_TH', 'th_TH.utf8'))):
            several = set()
            for cols in self.characters_file(pair):
                if (cols[0] == group and cols[1] == 'sort table changed'
                        and re.fullmatch(r'U\+\w+( U\+\w+)+', cols[2])):
                    several.add(''.join(chr(int(x[2:], 16)) for x in
                                        cols[2].split(' ')).encode('utf-8'))
            chained = sum(
                1 for cols in self.characters_file(pair)
                if cols[0] == group and cols[1] == 'told apart differently'
                and cols[4] != '-' and 'bytes' not in cols[4])
            self.assertGreater(chained, 0)
            rows = self.rows_of(pair)
            for name in names:
                with self.subTest(pair=pair, name=name):
                    got = [re.match(r"\(\d+, '(\w+)', '(\w+)'", x).groups()
                           for x in rows[name, 'table']]
                    # The chains read from the sort tables are labelled
                    # 'table' too, one test each: the strings the table
                    # names, apart.
                    named = [(a, b) for a, b in got
                             if bytes.fromhex(a) in several]
                    self.assertEqual(len(got) - len(named), chained)
                    strings = [bytes.fromhex(a) for a, b in named]
                    self.assertEqual(len(strings), 871)
                    self.assertEqual(set(strings), several)
                    for a, b in named:
                        a_, b_ = (bytes.fromhex(x).decode() for x in (a, b))
                        self.assertTrue(len(b_) == 1 or (
                            len(b_) == 2 and b_[0] == a_[0]), (a_, b_))

    def test_every_other_sequence_a_table_names_is_counted(self):
        """The count of what no test takes, against the characters file:
        every sequence its rows name (a run U+x..U+y is that many), less
        the pairs of the table in the file."""
        for pair, group, label, name in (
                ('89', 'or_IN,or_IN.utf8', 'or_IN, or_IN.utf8', 'or_IN'),
                ('89', 'sv_FI.utf8,sv_SE.utf8', 'sv_FI.utf8, sv_SE.utf8',
                 None),
                ('89', 'ko_KR.utf8', 'ko_KR.utf8', None),
                ('910', 'th_TH.utf8', 'th_TH.utf8', 'th_TH.utf8')):
            named = 0
            for cols in self.characters_file(pair):
                if cols[0] != group or cols[1] != 'sort table changed' \
                        or cols[2] == '-':
                    continue
                run = re.fullmatch(r'U\+(\w+)\.\.U\+(\w+)', cols[2])
                # A range of bytes is every string of its length between
                # its ends (16.249).
                runb = re.fullmatch(r'bytes ([0-9A-F ]+)\.\.([0-9A-F ]+)',
                                    cols[2])
                named += (int(run.group(2), 16) - int(run.group(1), 16) + 1
                          if run else
                          int(runb.group(2).replace(' ', ''), 16)
                          - int(runb.group(1).replace(' ', ''), 16) + 1
                          if runb else 1)
            several = self.named_several(pair).get(group, set())
            tested = sum(
                re.match(r"\(\d+, '(\w+)'", x).group(1) in several
                for x in self.rows_of(pair).get((name, 'table'), ()))
            with self.subTest(group=group):
                self.assertIn(f'not tested: {label}: {named - tested:,} '
                              'sequence(s) its compiled sort table names as '
                              'changed, which no test here takes one by one',
                              self.notes(pair, 'UTF8'))

    def test_the_characters_whose_rules_change_under_one_collation(self):
        """Every answer of upper(), lower() and the classes that differs,
        against the LC_CTYPE rows of the characters file read apart; under
        en_US.utf8 alone, the others of its group counted."""
        for pair in ('89', '910'):
            want = set()
            members = None
            for cols in self.characters_file(pair):
                if cols[1] == 'LC_CTYPE group':
                    members = cols[0].split(',')
                if cols[1] != 'LC_CTYPE changed':
                    continue
                cp = int(cols[2][2:], 16)
                for part in cols[3].split('; '):
                    what, change = part.split(': ', 1)
                    if what in ('upper', 'lower'):
                        want.add((cp, 'text', what))
                    else:
                        was, now = (set(x.split()) - {'none'}
                                    for x in change.split(' -> '))
                        want |= {(cp, 'class', k) for k in was ^ now}
            rows = self.rows_of(pair)
            with self.subTest(pair=pair):
                self.assertEqual([k for k in rows if k[1] == 'ctype'],
                                 [('en_US.utf8', 'ctype')])
                got = [c.CTYPE_ROW.fullmatch(x.rstrip('\n')).groups()
                       for x in rows['en_US.utf8', 'ctype']]
                self.assertEqual(
                    {(int(cp, 16), kind, f) for i, kind, f, cp, o, n in got
                     if f != 'initcap'}, want)
                self.assertTrue(all(o != n for i, kind, f, cp, o, n in got))
                self.assertIn(
                    f'not tested: character rules (LC_CTYPE) of '
                    f'{len(members) - 1:,} more locale(s), not run one by '
                    f'one: step 11 found in each the changes it found in '
                    f'en_US.utf8, which this file tests (the LC_CTYPE group '
                    f'of step 11\'s characters file names them)',
                    self.notes(pair, 'UTF8'))

    CODESETS = None

    def codeset_of(self, label):
        if self.CODESETS is None:
            data = m.load(measurement(8), m.corpus_digest())[0]
            type(self).CODESETS = {n: r.get('codeset') or ''
                                   for n, r in data['locales'].items()}
        return {self.CODESETS[n] for n in label.split(',')}

    def test_the_recorded_sql_files_are_the_ones_written_today(self):
        """The outputs under tests/confirm_sql/ answer these files; a file
        written otherwise today has outputs nobody recorded."""
        for pair in ('89', '910'):
            for enc, path in self.written(pair).items():
                with self.subTest(pair=pair, encoding=enc):
                    with open(path, 'rb') as a, open(sql(pair, enc), 'rb') as b:
                        self.assertEqual(a.read(), b.read())


class StaleFiles(unittest.TestCase):
    """A file an earlier run left under the prefix is gone whatever this
    run does, so that it never reads as this run's."""

    def test_a_refused_run_leaves_no_earlier_file(self):
        d = tempfile.mkdtemp(dir=_TMP)
        prefix = os.path.join(d, 'x')
        for name in ('x.LATIN2.sql', 'x.UTF8.sql.partial', 'y.UTF8.sql'):
            with open(os.path.join(d, name), 'w') as f:
                f.write('old')
        p = _harness.held_compare([sys.executable, LOCALE_ORDER, '--compare',
                                   measurement(8), measurement(8), '--sql-to',
                                   prefix], text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn('the two files hold the same measurement', p.stderr)
        self.assertEqual(os.listdir(d), ['y.UTF8.sql'])

    def test_sql_to_goes_with_compare(self):
        p = subprocess.run([sys.executable, LOCALE_ORDER, '--sql-to', 'x'],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn('--sql-to', p.stderr)
        self.assertIn('go with --compare', p.stderr)


# --- what the writer refuses to write ---------------------------------------

# Two machines as locale_order.confirm_groups takes them.
MACHINES = (('glibc 2.28', 'o'), ('glibc 2.34', 'n'))
NO_CTYPE = {'lines': {}, 'character_groups': []}


def unknown_of(**names):
    """An Answer's locales not known to be unchanged: NAMES by verdict."""
    return {'refused': [], 'unmeasured': [], 'only old': [], **names}


def kept(raw=None, initcap=None, tests=None):
    """locale_order.SqlKept of the facts given: no test of a sort table, no
    byte of a character and no answer of initcap() by default."""
    return m.SqlKept(m.SqlFacts(tests or {}, raw or {}, initcap or {}))


class Writer(unittest.TestCase):
    MACHINES = ({'label': 'old build', 'version': '2.28'},
                {'label': 'new build', 'version': '2.34'})

    def group(self, **kw):
        g = {'locales': ['xx_YY.utf8'], 'collations': ['xx_YY.utf8'],
             'tests': [(b'a', b'b', '<', '>', 'both')], 'untested': [],
             'unstorable': 0}
        g.update(kw)
        return g

    def test_a_pair_both_machines_answer_alike_is_a_bug(self):
        with self.assertRaisesRegex(ValueError, 'do not answer apart'):
            c.sql_text('UTF8', *self.MACHINES,
                       [self.group(tests=[(b'a', b'b', '<', '<', 'both')])])

    def test_a_file_or_a_group_of_no_test_is_a_bug(self):
        none = self.group(locales=['zz_ZZ.utf8'], tests=[], unstorable=1)
        for groups, said in (
                ([], 'a SQL file of UTF8 with no test'),
                ([none], 'no test of zz_ZZ.utf8 in a SQL file of UTF8'),
                ([self.group(), none], 'no test of zz_ZZ.utf8 in a SQL file')):
            with self.subTest(groups=len(groups)):
                with self.assertRaisesRegex(ValueError, said):
                    c.sql_text('UTF8', *self.MACHINES, groups)

    def test_an_encoding_whose_file_no_run_would_remove_is_a_bug(self):
        for encoding in ('UTF-8', 'utf8', '', 'UTF8.1'):
            with self.subTest(encoding=encoding):
                with self.assertRaisesRegex(ValueError, 'names no SQL file'):
                    c.sql_text(encoding, *self.MACHINES, [self.group()])

    def test_a_name_that_needs_quoting_is_never_written(self):
        for name in ('x"y', "x'y", 'x\\y', 'x|y', 'x y'):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, 'unsafe'):
                    c.sql_text('UTF8', *self.MACHINES,
                               [self.group(collations=[name])])

    def test_the_id_is_the_hash_of_the_file(self):
        text, ident, tests = c.sql_text('UTF8', *self.MACHINES, [self.group()])
        self.assertEqual(tests, 1)
        self.assertEqual(text.count(ident), 3)
        path = os.path.join(_TMP, 'one.sql')
        with open(path, 'w') as f:
            f.write(text)
        self.assertEqual(c.Sql(path).ident, ident)
        with open(path, 'w') as f:
            f.write(text.replace("'b'", "'c'", 1) if "'b'" in text
                    else text.replace('6162', '6163'))
        with self.assertRaises(SystemExit):
            c.Sql(path)

    def test_a_group_with_no_pair_a_database_stores_gets_no_file(self):
        """confirm_groups: no file reads "0 of 0"; the group is named."""
        files, not_checked = m.confirm_groups(
            [(['C.utf8'], 'UTF-8',
              [('test', ('bytes 80',), ('U+0061',), '<', '>', 'both'),
               ('untested', 3, 'pair(s) of neighbours the measurement cannot '
                'decide')])], {}, MACHINES, unknown_of(), NO_CTYPE, None,
            kept())
        self.assertEqual(files, [])
        self.assertEqual(not_checked, [(['C.utf8'], 'none of its 1 test '
                                        'pair(s) can be stored in a UTF8 '
                                        'database; 3 pair(s) of neighbours '
                                        'the measurement cannot decide',
                                        'order')])

    def test_every_group_in_no_file_is_an_entry_of_its_order(self):
        """confirm_groups: each way a group's order is in no file is an
        entry about that order (16.413): its encoding not one PostgreSQL
        imports a collation of, what a database of it stores not known
        here, no name of it a SQL file can hold, no pair it can store."""
        test = [('test', ('bytes 61',), ('bytes 62',), '<', '>', 'both')]
        files, not_checked = m.confirm_groups(
            [(['th_TH'], 'TIS-620', test), (['ja_JP.eucjp'], 'EUCJP', test),
             (['xx_YY.utf8@caf\u00e9'], 'UTF-8', test),
             (['C.utf8'], 'UTF-8', [('test', ('bytes 80',), ('U+0061',), '<',
                                     '>', 'both')])],
            {}, MACHINES, unknown_of(), NO_CTYPE, None, kept())
        self.assertEqual(files, [])
        self.assertEqual(not_checked, [
            (['C.utf8'], 'none of its 1 test pair(s) can be stored in a UTF8 '
             'database', 'order'),
            (['ja_JP.eucjp'], 'which strings a database of its encoding, '
             'EUC_JP, stores is not known here', 'order'),
            (['th_TH'], 'PostgreSQL imports no collation of its encoding, '
             'TIS-620', 'order'),
            ([m.ascii_name('xx_YY.utf8@caf\u00e9')], 'no name of it can be '
             'written into a SQL file', 'order')])

    def test_how_the_heads_name_a_machine(self):
        """confirm_groups: each head's build, or the version where the machine
        knows no build, and the version PostgreSQL reports, of two parts or
        three; 'unknown' where it is none of glibc's."""
        group = (['xx_YY.utf8'], 'UTF-8', [('test', ('U+0061',), ('U+0062',),
                                            '<', '>', 'both')])
        for machines, heads in (
                ((('glibc 2.28', 'a'), ('glibc 2.34.9000', None)),
                 ['-- old: a|2.28',
                  '-- new: glibc 2.34.9000 (build unknown)|2.34.9000']),
                ((('glibc x', 'a'), ('glibc 2.34', 'b')),
                 ['-- old: a|unknown', '-- new: b|2.34'])):
            with self.subTest(machines=machines):
                ((_, text, _, _),), _ = m.confirm_groups(
                    [group], {}, machines, unknown_of(), NO_CTYPE, None,
                    kept())
                self.assertEqual([x for x in text.split('\n') if x.startswith(
                    ('-- old: ', '-- new: '))], heads)

    def ctype(self, *rows):
        return c.sql_text('UTF8', *self.MACHINES, [self.group(
            tests=[], collations=['en_US.utf8'], ctype=list(rows))])

    def test_an_lc_ctype_row_both_machines_answer_alike_is_a_bug(self):
        for row in ((0x282, 'text', 'upper', 'ca82', 'ca82'),
                    (0x282, 'class', 'alpha', 't', 't')):
            with self.subTest(row=row):
                with self.assertRaisesRegex(ValueError, 'do not answer apart'):
                    self.ctype(row)

    def test_an_lc_ctype_row_of_the_wrong_kind_is_a_bug(self):
        """A class answered as text, a function answered t or f, a name of
        neither: each would be asked as the other, and answer like neither
        machine on every server."""
        for row in ((0x282, 'text', 'alpha', 'ca82', 'ea9f85'),
                    (0x282, 'class', 'initcap', 't', 'f'),
                    (0x282, 'class', 'upper', 'ca82', 'ea9f85'),
                    (0x282, 'text', 'upper', 't', 'f'),
                    (0x282, 'text', 'title', 'ca82', 'ea9f85')):
            with self.subTest(row=row):
                with self.assertRaisesRegex(ValueError, 'do not answer apart'):
                    self.ctype(row)

    def test_lc_ctype_rows_only_in_a_utf8_file(self):
        with self.assertRaisesRegex(ValueError, 'do not answer apart'):
            c.sql_text('LATIN1', *self.MACHINES, [self.group(
                tests=[], collations=['sv_SE'],
                ctype=[(0xE9, 'text', 'upper', 'c389', 'c3a9')])])

    def test_a_class_and_a_function_of_one_name_are_asked_apart(self):
        """[[:upper:]] by a regular expression, upper() as text: the kind
        of each row, in the file, is what the query goes by."""
        text, ident, tests = self.ctype(
            (0xA7BA, 'class', 'upper', 'f', 't'),
            (0xA7BA, 'text', 'lower', 'ea9eba', 'ea9ebb'))
        self.assertEqual(tests, 2)
        self.assertIn("(1, 'class', 'upper', 'A7BA', 'ea9eba', 'f', 't')",
                      text)
        self.assertIn("CASE WHEN k = 'class' THEN CASE WHEN x COLLATE "
                      "\"en_US.utf8\" ~ ('^[[:' || f || ':]]$')", text)
        path = os.path.join(_TMP, 'kinds.sql')
        with open(path, 'w') as f:
            f.write(text)
        self.assertEqual(c.Sql(path).collations['en_US.utf8'][1],
                         {1: ('f', 't'), 2: ('ea9eba', 'ea9ebb')})

    def test_the_collation_an_lc_ctype_group_runs_under(self):
        for members, want in (
                (['C.utf8', 'aa_DJ.utf8', 'en_US.utf8'], 'en_US.utf8'),
                (['C.utf8', 'de_DE.utf8', 'aa_DJ.utf8'], 'aa_DJ.utf8'),
                (['C.utf8', 'POSIX', 'x"y.utf8'], None)):
            with self.subTest(members=members):
                self.assertEqual(m.ctype_collation(members), want)


class EveryLocaleIsSaid(unittest.TestCase):
    """all_said, over what confirm_groups makes of one of each thing it is
    given: a group of what changed in a file and one in none, a group of the
    character rules in the file and one in none, a locale refused, one not
    measured, one only on the old machine, and one whose character rules were
    not compared; and with no file, why none tests any character rules. Each
    left out of where it is said, and each entry said twice, is refused and
    named.

    Freezes: a locale no file tests, named nowhere, which reads as one with
    nothing to test. One function draws both sides of the hold between memory
    and the database, so that hold does not see it."""

    TEST = [('test', ('U+0061',), ('U+0062',), '<', '>', 'both')]
    GROUPS = [(['aa_DJ.utf8', 'xx_YY.utf8@caf\u00e9'], 'UTF-8', TEST),
              (['th_TH'], 'TIS-620', TEST)]
    UNKNOWN = unknown_of(refused=['r1', 'r2'], unmeasured=['u1'],
                         **{'only old': ['o1', 'o2@caf\u00e9', "o'3"]})
    CTYPE = {'lines': {'n1': 'not checked', 'n2': 'not checked',
                       'de_DE.utf8': 'utf8'},
             'character_groups': [
                 {'names': ['de_DE.utf8', 'fr_FR.utf8'], 'changes': [
                     {'chars': ['U+0282'], 'classified': False,
                      'classes': {'old': [], 'new': ['alpha']}}]},
                 {'names': ['C.utf8'], 'changes': []}]}

    def given(self, groups=GROUPS, ctype=CTYPE, why=None):
        """What all_said is asked over a run of these, and the files."""
        from unittest import mock
        asked, real = [], m.all_said

        def spy(*a):
            asked.append(a)
            return real(*a)
        with mock.patch.object(m, 'all_said', spy):
            files, not_checked = m.confirm_groups(
                groups, {}, MACHINES, self.UNKNOWN, ctype, why, kept())
        (got,) = asked
        return got, files, not_checked

    def test_each_left_out_or_said_twice(self):
        import copy
        got, files, not_checked = self.given()
        self.assertEqual([x[0] for x in files], ['UTF8'])
        # The list of what is gone, of the names a SQL file can hold.
        self.assertIn("JOIN (VALUES ('o1')) AS g(name)", files[0][1])
        self.assertEqual([(names, about) for names, _, about in not_checked], [
            (['r1', 'r2'], 'unknown'), (['u1'], 'unknown'),
            (['o1', m.ascii_name('o2@caf\u00e9'), "o'3"], 'unknown'),
            (['th_TH'], 'order'),
            (['n1', 'n2'], 'ctype'), (['C.utf8'], 'ctype')])
        for i, (names, why, about) in enumerate(not_checked):
            for what in ('left out', 'one name less', 'twice'):
                x = copy.deepcopy(got)
                if what == 'twice':
                    x[5].append(x[5][i])
                elif what == 'left out':
                    del x[5][i]
                else:
                    x[5][i][0].pop()
                with self.subTest(entry=names, what=what), \
                        self.assertRaisesRegex(LookupError, (
                            r'beside what they were given \[\(' if what
                            == 'twice' else r'leave out \[\(') + f"'{about}'"):
                    m.all_said(*x)
        for i, about in enumerate(('order', 'ctype')):
            x = copy.deepcopy(got)
            del x[4]['UTF8'][i]
            with self.subTest(group=about), self.assertRaisesRegex(
                    LookupError, rf"leave out \[\('{about}'"):
                m.all_said(*x)

    def test_why_none_is_tested_left_out(self):
        import copy
        got, files, not_checked = self.given([], NO_CTYPE, 'a reason')
        self.assertEqual(files, [])
        self.assertIn(([m.EVERY_CTYPE], 'a reason', 'ctype'), not_checked)
        x = copy.deepcopy(got)
        x[5].pop()
        with self.assertRaisesRegex(LookupError, 'of every locale'):
            m.all_said(*x)


class CtypeNotes(unittest.TestCase):
    """confirm_groups on the character rules' groups: each way LC_CTYPE is not
    tested is said in the UTF8 file, or named among what no file checks,
    which the report prints whether or not a file is written; ctype_tests
    is replaced by the rows each case needs."""
    SORT = (['xx_YY.utf8'], 'UTF-8',
            [('test', ('U+0061',), ('U+0062',), '<', '>', 'both')])
    ROW = (0x282, 'text', 'upper', 'ca82', 'ea9f85')

    def files(self, ctype, rows=(ROW,), skipped=0, sort=True):
        saved = m.ctype_tests
        m.ctype_tests = lambda *a: (list(rows), skipped)
        try:
            files, not_checked = m.confirm_groups(
                [self.SORT] if sort else [], {}, MACHINES, unknown_of(),
                self.data(ctype), ctype['why'], kept())
        finally:
            m.ctype_tests = saved
        notes = []
        for enc, text, ident, tests in files:
            path = os.path.join(_TMP, f'ctype-notes.{enc}.sql')
            with open(path, 'w') as f:
                f.write(text)
            notes += c.Sql(path).notes
        return files, not_checked, notes

    @staticmethod
    def data(ctype):
        """CTYPE {'groups', 'unknown'} as ctype_texts' data give them."""
        return {'lines': dict.fromkeys(ctype['unknown'], 'not checked'),
                'character_groups': [{'names': names, 'changes': changes}
                                     for names, changes in ctype['groups']]}

    def group(self, *names):
        return list(names), []

    def test_why_none_was_compared_is_said(self):
        why = ('the OLD file was written by an earlier version of '
               'locale_order.py, which did not measure this; run it again on '
               'the old machine')
        for sort in (True, False):
            with self.subTest(file=sort):
                files, not_checked, notes = self.files(
                    {'groups': [], 'why': why, 'unknown': []}, sort=sort)
                self.assertIn((['the character rules (LC_CTYPE) of every '
                                'locale'], why, 'ctype'), not_checked)
                self.assertEqual(len(files), int(sort))
                if sort:
                    self.assertIn('not checked in PostgreSQL by this file: '
                                  'the character rules (LC_CTYPE) of every '
                                  f'locale: {why}', notes)
                self.assertIn('the character rules (LC_CTYPE) of every '
                              f'locale: {why}', '\n'.join(
                                  ' '.join(x.split()) for x in
                                  [' '.join(m.sql_lines('p', m.sql_data(
                                      files, not_checked, lambda x: None)))]))

    def test_an_earlier_file_gives_its_reason(self):
        """ctype_texts on a measurement that did not measure LC_CTYPE: the
        reason the SQL files give, from its data and its `!!`."""
        import types
        model = types.SimpleNamespace(machines=[], views={})
        for side, held in (('OLD', ([], ['ctype'])), ('NEW', (['ctype'], []))):
            with self.subTest(side=side):
                found, data = m.ctype_texts(*({'held': x} for x in held), [],
                                            set(), model)
                self.assertRegex(m.ctype_not_tested(data, [
                    (b.kind, b.data) for b in found if isinstance(b, m.Bang)]),
                    f'^the {side} file was written by an earlier version of '
                    r'locale_order\.py')

    def model(self, rule):
        """A stand-in for TextModel with one locale, ab_CD.utf8, whose
        table on each machine is rule(side); no encoding a UTF8 database
        or EUC reads, no converter."""
        import types
        machines = [types.SimpleNamespace(
            side=side, rule=lambda name, side=side: rule(side),
            forward=lambda codeset: types.SimpleNamespace(state='none'))
            for side in ('old', 'new')]
        return types.SimpleNamespace(
            machines=machines, views={'ab_CD.utf8': []},
            serves_utf8=lambda name: False,
            old=types.SimpleNamespace(data={}),
            new=types.SimpleNamespace(data={}))

    def test_no_locale_a_utf8_database_can_use_compared(self):
        """A locale whose rules one machine could not measure: its line says
        so, and with no locale a UTF8 database can use compared, why no file
        tests them is said; none where one was."""
        held = {'held': ['ctype'], 'ctype': {}}
        found, data = m.ctype_texts(
            held, held, ['ab_CD.utf8'], set(),
            self.model(lambda side: (None, 'not measured') if side == 'new'
                       else (('ok', 'ob'), None)))
        self.assertEqual(data['lines'], {'ab_CD.utf8': 'not checked'})
        self.assertEqual(m.ctype_not_tested(data, []), 'no locale a UTF8 '
                         'database can use was compared')
        self.assertIsNone(m.ctype_not_tested(dict(data, lines={
            'ab_CD.utf8': 'utf8'}), []))

    def test_locales_not_compared_are_named(self):
        for sort in (True, False):
            with self.subTest(file=sort):
                files, not_checked, notes = self.files(
                    {'groups': [], 'why': None,
                     'unknown': ['ab_CD.utf8', 'ef_GH']}, sort=sort)
                self.assertIn((['ab_CD.utf8', 'ef_GH'], 'its character rules '
                               '(LC_CTYPE): step 11 could not compare them on '
                               'both machines', 'ctype'), not_checked)

    def test_code_points_no_utf8_text_holds_are_counted(self):
        files, not_checked, notes = self.files(
            {'groups': [self.group('en_US.utf8')], 'why': None,
             'unknown': []}, skipped=3)
        self.assertIn('not tested: character rules (LC_CTYPE) of 3 code '
                      'point(s) that no UTF8 text holds', notes)

    def test_a_group_with_no_name_to_run_under(self):
        files, not_checked, notes = self.files(
            {'groups': [self.group('C.utf8', 'POSIX')], 'why': None,
             'unknown': []})
        self.assertIn((['C.utf8', 'POSIX'], 'its character rules (LC_CTYPE): '
                       'every name of it is C.* or POSIX, which PostgreSQL '
                       'may answer itself, cannot be written into a SQL '
                       'file, or already runs sort tests in this file',
                       'ctype'), not_checked)
        self.assertFalse(any('LC_CTYPE) of 1 more' in x for x in notes))

    def test_a_group_with_no_row_is_not_said_tested(self):
        files, not_checked, notes = self.files(
            {'groups': [self.group('en_US.utf8', 'fr_FR.utf8')], 'why': None,
             'unknown': []}, rows=())
        self.assertIn((['en_US.utf8', 'fr_FR.utf8'], 'its character rules '
                       '(LC_CTYPE): no change a UTF8 database can hold',
                       'ctype'), not_checked)
        self.assertFalse(any('which this file tests' in x for x in notes))

    def test_the_other_locales_of_a_group_are_counted(self):
        files, not_checked, notes = self.files(
            {'groups': [self.group('en_US.utf8', 'fr_FR.utf8', 'de_DE')],
             'why': None, 'unknown': []})
        self.assertIn('not tested: character rules (LC_CTYPE) of 2 more '
                      'locale(s), not run one by one: step 11 found in each '
                      'the changes it found in en_US.utf8, which this file '
                      'tests (the LC_CTYPE group of step 11\'s characters file '
                      'names them)', notes)

    def test_rows_never_under_a_name_a_sort_group_checks(self):
        """A sort group checks its tests under every name it has, and those
        names' rules may be others: the LC_CTYPE rows go under a member no
        sort group checks, and with none left the group is named."""
        sort2 = (['ww_WW.utf8', 'xx_YY.utf8'], 'UTF-8',
                 [('test', ('U+0061',), ('U+0062',), '<', '>', 'both')])
        saved = m.ctype_tests
        m.ctype_tests = lambda *a: ([self.ROW], 0)
        try:
            files, not_checked = m.confirm_groups(
                [sort2], {}, MACHINES, unknown_of(), self.data({
                    'groups': [self.group('xx_YY.utf8', 'zz_ZZ.utf8'),
                               self.group('ww_WW.utf8')], 'unknown': []}),
                None, kept())
        finally:
            m.ctype_tests = saved
        (enc, text, ident, tests), = files
        path = os.path.join(_TMP, 'own-name.sql')
        with open(path, 'w') as f:
            f.write(text)
        got = {name: sorted(t) for name, (line, t) in
               c.Sql(path).collations.items()}
        self.assertEqual(got, {'ww_WW.utf8': [1], 'xx_YY.utf8': [1],
                               'zz_ZZ.utf8': [2]})
        self.assertIn((['ww_WW.utf8'], 'its character rules (LC_CTYPE): every '
                       'name of it is C.* or POSIX, which PostgreSQL may '
                       'answer itself, cannot be written into a SQL file, or '
                       'already runs sort tests in this file', 'ctype'),
                      not_checked)

    def test_initcap_reads_the_first_character_mapped(self):
        """PostgreSQL maps the first character by towupper and asks
        iswalnum of what it got (formatting.c:1955-1964@REL_14_19): a
        character not alphanumeric whose capital is, on one machine only,
        gives initcap() of it twice another second character there. On
        the two RHEL pairs the character itself and its capital give the
        same rows, so these tables are built for the case: towupper maps
        U+0100 to U+0101, which is alphanumeric on the old machine only."""
        tables = {'o': ({0x100: 0x101}, {}, dict.fromkeys(
                      m.CTYPE_CLASSES, []) | {'alnum': [[0x101, 0x101]]}),
                  'n': ({0x100: 0x101}, {}, dict.fromkeys(
                      m.CTYPE_CLASSES, []))}
        saved = m.ctype_wide_of
        m.ctype_wide_of = lambda part, key: tables[key]
        try:
            got = m.initcap_answers(None, 'o', None, 'n',
                                    ['U+0100', 'U+0041'])
        finally:
            m.ctype_wide_of = saved
        self.assertEqual(got, {'U+0100': ('U+0101 U+0100', 'U+0101 U+0101')})
        self.assertEqual(m.ctype_tests([{'chars': ['U+0100']}], got), (
            [(0x100, 'text', 'initcap', 'āĀ'.encode().hex(),
              'āā'.encode().hex())], 0))

    def test_the_rows_of_a_change(self):
        """ctype_tests: each character's rows, by code point, in the order
        upper(), lower(), initcap(), then its classes in CTYPE_CLASSES'; none
        where the two machines answer alike; NUL and a surrogate, which no
        UTF8 text holds, counted."""
        changes = [
            {'chars': ['U+0282', 'U+0000', 'U+D800'],
             'upper': {'old': 'U+0282', 'new': 'U+A7C5'},
             'lower': {'old': 'U+0282', 'new': 'U+0283'},
             'classes': {'old': ['punct', 'alpha'], 'new': ['upper',
                                                            'alpha']}},
            {'chars': ['U+0041'], 'classes': {'old': [], 'new': ['xdigit']}}]
        rows, skipped = m.ctype_tests(changes, {'U+0282': (
            'U+0282 U+0282', 'U+A7C5 U+0282')})
        self.assertEqual(skipped, 2)
        self.assertEqual(rows, [
            (0x41, 'class', 'xdigit', 'f', 't'),
            (0x282, 'text', 'upper', 'ca82', 'ea9f85'),
            (0x282, 'text', 'lower', 'ca82', 'ca83'),
            (0x282, 'text', 'initcap', 'ca82ca82', 'ea9f85ca82'),
            (0x282, 'class', 'upper', 'f', 't'),
            (0x282, 'class', 'punct', 't', 'f')])

    def test_what_a_database_stores(self):
        for piece, codeset, want in (
                (b'\xc3\xa9', 'UTF-8', True), (b'\x80', 'UTF-8', False),
                (b'\xf4\x90\x80\x80', 'UTF-8', False),
                (b'\xed\xa0\x80', 'UTF-8', False),
                (m.SEPARATOR, 'EUC-JP', True), (b'\x8e', 'EUC-JP', False),
                (b'\xa4\xa2', 'EUC-JP', True), (b'\xff', 'ISO-8859-1', True),
                (b'\xa4\xa2', 'BIG5', None)):
            with self.subTest(piece=piece, codeset=codeset):
                self.assertIs(m.stores(piece, codeset), want)


# --- the reader on real outputs ---------------------------------------------

def euc_answer(tests):
    """An Answer of locale_order whose one changed group is ja_JP.eucjp's: a
    run that moved, from hiragana A, a string in bytes, and a chain told apart
    by accents and one by case, the first compared from the end; no `!!`, and
    character rules where no locale serves UTF8. TESTS: more findings."""
    J = 'ja_JP.eucjp'
    probes = [{'level': k, 'state': 'pair', 'pair': p, 'from_the_end': end}
              for k, p, end in (('letters', ['U+0061', 'U+0062'], False),
                                ('accents', ['U+0061', 'U+00E1'], True),
                                ('case', ['U+0061', 'U+0041'], False))]
    groups = [{
        'locales': {J: {'codeset': {'old': 'EUC-JP', 'new': 'EUC-JP'}}},
        'found_by': 'step 11', 'pairs_by': 'measured',
        'sort_table': {'state': 'no line'},
        'findings': [m.moved_data([('U+3042', 'U+3043', 'U+4E9C', '<'),
                                   ('bytes 8E', 'bytes 8E', 'U+3042', '>')])]
        + tests + [chains_of(['letters', 'accents', 'case'], [
            ('both', {'state': 'pair', 'level': k, 'before': '<', 'now': '>'})
            for k in ('accents', 'case')], probes, 'U+3044')]}]
    pg = m.postgres_data([J], {}, {J: {'codeset': 'EUC-JP'}})
    return m.Answer(
        None, [], [], m.named_groups(groups, pg), {'ctype': {
            'state': 'compared', 'lines': {J: 'euc'}, 'character_groups': []}},
        None, [], 'utf-8', [], [], [], pg, MACHINES,
        {'refused': [], 'unmeasured': [], 'only old': []}, None)


class BytesOfAnotherEncoding(unittest.TestCase):
    """sql_drawn on a group of an encoding other than UTF-8, whose strings the
    data name by their characters: the bytes of each come from the old
    machine's charmap, several a character in EUC-JP, which no RHEL pair
    changes a locale of.

    Freezes: the bytes 01 01 of a test, or its pieces joined, read as one
    string an EUC database cannot store, and so no test."""

    RAW = {'U+3042': b'\xa4\xa2', 'U+3044': b'\xa4\xa4',
           'U+3045': b'\xa4\xa5', 'U+4E9C': b'\xb0\xa1', 'U+0061': b'a',
           'U+00E1': b'\x8f\xab\xa1', 'U+0041': b'A'}

    def work(self):
        """SqlWork over a charmap of RAW's characters and one more."""
        import types
        table = {b: m.code_point(c) for c, b in self.RAW.items()}
        table[b'\xa1\xa1'] = 0x3000
        return m.SqlWork(None, types.SimpleNamespace(
            table=lambda codeset: (table, None)), None)

    def test_each_character_is_its_sequence_of_the_charmap(self):
        work = self.work()
        files, sql = m.sql_drawn(euc_answer([]), work)
        (encoding, text, ident, tests), = files
        self.assertEqual((encoding, tests), ('EUC_JP', 3))
        R = self.RAW
        for number, a, b, signs, where in (
                (1, R['U+3042'], R['U+4E9C'], "'<', '>'", 'both'),
                # From the end: the probe's string first.
                (2, R['U+00E1'] + m.SEPARATOR + R['U+3044'],
                 b'a' + m.SEPARATOR + R['U+3045'], "'<', '>'", 'both'),
                (3, R['U+3044'] + m.SEPARATOR + b'A',
                 R['U+3045'] + m.SEPARATOR + b'a', "'<', '>'", 'both')):
            with self.subTest(test=number):
                self.assertIn(f"({number}, '{a.hex()}', '{b.hex()}', {signs}, "
                              f"'{where}')", text)
        # The run of a lone byte is a pair no EUC_JP database stores.
        self.assertIn('-- not tested: ja_JP.eucjp: 1 pair(s) whose strings a '
                      'EUC_JP database cannot store\n', text)
        # Kept: the characters tested and no other.
        self.assertEqual(work.facts.raw, {
            ('EUC-JP', c): 'bytes ' + m.spaced(b) for c, b in R.items()})
        # And drawn again from what was kept, the same.
        self.assertEqual(m.sql_drawn(euc_answer([]), m.SqlKept(work.facts)),
                         (files, sql))

    def test_a_name_gives_back_the_bytes_measured(self):
        """Every string step 11 measures is named by its characters or its
        bytes (string_token, text_token, probe_token), and the SQL files take
        its bytes back from that name: the same, for each string of the list of
        a table of characters and for every shape of the list of UTF-8."""
        table = {bytes([b]): m.code_point(c) for b, c in (
            (0x41, 'U+0041'), (0xBE, 'U+0178'))}
        table.update({b: m.code_point(c) for c, b in self.RAW.items()})
        back = {c: b for b, c in table.items()}
        utf8 = [chr(c).encode('utf-8') for c in (
            0x61, 0x7F, 0x80, 0x7FF, 0x800, 0xD7FF, 0xE000, 0xFFFF, 0x10000,
            0x10FFFF)] + [b'\x80', b'\xff', b'\xc0\x80', b'\xed\xa0\x80',
                          b'\x01\x01', b'\xf4\x90\x80\x80']
        for codeset, strings, charmap, raw in (
                ('UTF-8', utf8, None, None),
                ('EUC-JP', sorted(table) + [b'\x8e', b'\xff\xff'], table,
                 lambda c: back[m.code_point(c)])):
            names = m.Names(strings, codeset, charmap)
            for i, s in enumerate(strings):
                with self.subTest(codeset=codeset, string=s):
                    self.assertEqual({m.token_bytes(t, raw) for t in (
                        m.string_token(names, i), m.text_token(names, s),
                        m.probe_token(names, s))}, {s})
            both = strings[0] + strings[1]
            self.assertEqual(m.token_bytes(m.text_token(names, both), raw),
                             both)

    def test_a_character_not_kept_stops_it(self):
        work = self.work()
        m.sql_drawn(euc_answer([]), work)
        del work.facts.raw['EUC-JP', 'U+4E9C']
        with self.assertRaisesRegex(LookupError, r'the bytes of U\+4E9C in '
                                    'EUC-JP are not among those kept'):
            m.sql_drawn(euc_answer([]), m.SqlKept(work.facts))

    def test_what_is_kept_draws_the_same_files(self):
        """SqlWork asked of a sort table, whose tests it keeps in the order
        of the file, and of initcap() under the locale the file asks it of,
        the first no sort test of the file runs under; the files drawn from
        what it kept are the ones it drew."""
        import types
        from unittest import mock
        table = {'state': 'changed', 'step11': 'changed',
                 'reason': 'items differ', 'naming': {
                     'state': 'named', 'more': 0, 'others': False,
                     'counts': {'marked': 0, 'old': 0, 'new': 2, 'flip': 0},
                     'items': [['new', x] for x in ('U+0063 U+0068',
                                                    'U+006C U+00B7')]}}
        names = ['aa_DJ.utf8', 'de_DE.utf8', 'fr_FR.utf8']
        pg = m.postgres_data(names, {}, {n: {'codeset': 'UTF-8'}
                                         for n in names})
        a = euc_answer([])._replace(
            groups=m.named_groups([{
                'locales': {names[0]: {'codeset': {'old': 'UTF-8',
                                                   'new': 'UTF-8'}}},
                'found_by': 'step 11', 'pairs_by': 'tables', 'findings': [],
                'sort_table': table}], pg), postgres=pg,
            checks={'ctype': {
                'state': 'compared', 'lines': dict.fromkeys(names, 'utf8'),
                'character_groups': [{'names': names, 'changes': [{
                    'chars': ['U+0100', 'U+0282'], 'classified': False,
                    'classes': {'old': [], 'new': ['alpha']}}]}]}})
        asked = []

        def machine(side):
            return types.SimpleNamespace(
                data={'ctype': None}, rule=lambda name: (
                    asked.append(name) or ((side, None), None)))
        classes = dict.fromkeys(m.CTYPE_CLASSES, [])
        tables = {'old': ({0x100: 0x101}, {}, classes),
                  'new': ({0x100: 0x102}, {}, classes)}
        work = m.SqlWork(
            types.SimpleNamespace(tests=lambda name: [
                (b'l\xc2\xb7', b'L', '<', '>'),
                (b'ch', b'ci', '>', '<')]), None,
            types.SimpleNamespace(machines=(machine('old'), machine('new'))))
        with mock.patch.object(m, 'ctype_wide_of',
                               lambda part, key: tables[key]):
            files, sql = m.sql_drawn(a, work)
        self.assertEqual(asked, ['de_DE.utf8'] * 2)
        self.assertEqual(work.facts, m.SqlFacts(
            {0: [('U+006C U+00B7', 'U+004C', '<'),
                 ('U+0063 U+0068', 'U+0063 U+0069', '>')]}, {},
            {(0, 'U+0100'): ('U+0101 U+0101', 'U+0102 U+0102')}))
        (encoding, text, ident, tests), = files
        self.assertEqual((encoding, tests), ('UTF8', 5))
        self.assertIn("(1, '6cc2b7', '4c', '<', '>', 'table'),\n"
                      "(2, '6368', '6369', '>', '<', 'table')\n", text)
        # Every sequence the table names tested: none counted as not.
        self.assertNotIn('sequence(s)', text)
        self.assertEqual(m.sql_drawn(a, m.SqlKept(work.facts)), (files, sql))

    def test_a_test_both_tables_answer_alike_is_a_bug(self):
        import types
        work = m.SqlWork(types.SimpleNamespace(tests=lambda name: [
            (b'l\xc2\xb7', b'L', '<', '<')]), None, None)
        with self.assertRaisesRegex(ValueError, r'do not answer apart: '
                                    r'U\+006C U\+00B7, U\+004C'):
            work.tests(0, ['x'])

    def test_no_byte_asked_of_an_encoding_with_no_file(self):
        """A group no file tests, its encoding none PostgreSQL imports a
        collation of: nothing is asked, and nothing kept."""
        a = euc_answer([])
        g = a.groups[0]
        g['locales']['ja_JP.eucjp']['codeset'].update(old='BIG5')
        work = self.work()
        files, sql = m.sql_drawn(a, work)
        self.assertEqual((files, work.facts.raw), ([], {}))
        self.assertEqual([x['about'] for x in sql['not_checked']],
                         ['order', 'ctype'])


class ReadsRealOutputs(unittest.TestCase):

    def test_rhel8_to_rhel9_on_postgresql_18(self):
        rc, stdout, stderr = read(sql('89', 'UTF8'), out('89', 'UTF8', 'el8'),
                                  out('89', 'UTF8', 'el9'))
        self.assertEqual((rc, refusals(stdout)), (0, None))
        self.assertEqual(confirmed(stdout), (48762, 48762))
        # C.utf8: PostgreSQL gives no version, said for each output.
        self.assertEqual(len(re.findall(r'gives no glibc version for collation '
                                        r'C\.utf8', stdout)), 2)
        # 16.196/16.274: C has none either; PostgreSQL 13 is outside the
        # project (14 and later).
        self.assertEqual(stdout.count('C.utf8 (it gives none for C, C.* and '
                                      'POSIX), so its version is not '
                                      'checked'), 2)
        self.assertNotIn('PostgreSQL 13', stdout)

    def test_rhel9_to_rhel10_on_postgresql_18(self):
        rc, stdout, stderr = read(sql('910', 'UTF8'),
                                  out('910', 'UTF8', 'el9'),
                                  out('910', 'UTF8', 'el10'))
        self.assertEqual((rc, confirmed(stdout)), (0, (44936, 44936)))

    def test_rhel8_to_rhel9_on_postgresql_14_to_17_with_warnings(self):
        """node1's collations were made on 2.28: PostgreSQL warns once per
        collation, and each warning is repeated, never refused."""
        for pg in (14, 15, 16, 17):
            with self.subTest(pg=pg):
                rc, stdout, stderr = read(
                    sql('89', 'UTF8'), out('89', 'UTF8', f'node0.pg{pg}'),
                    out('89', 'UTF8', f'node1.pg{pg}'))
                self.assertEqual((rc, confirmed(stdout)), (0, (48762, 48762)))
                warned = re.findall(r'^!! .*node1\.pg\d+\.out: PostgreSQL '
                                    r'warned: psql:<stdin>:\d+: WARNING: +'
                                    r'01000: collation "([^"]+)" has version '
                                    r'mismatch', stdout, re.M)
                self.assertEqual(sorted(warned), [
                    'en_US.utf8', 'ko_KR', 'ko_KR.utf8', 'or_IN',
                    'or_IN.utf8', 'sv_FI', 'sv_FI.utf8', 'sv_SE',
                    'sv_SE.utf8'])

    def test_latin1_and_latin9(self):
        for enc, n in (('LATIN1', 10), ('LATIN9', 12)):
            with self.subTest(encoding=enc):
                rc, stdout, stderr = read(sql('89', enc), out('89', enc, 'el8'),
                                          out('89', enc, 'el9'))
                self.assertEqual((rc, confirmed(stdout)), (0, (n, n)))

    def test_the_names_that_disappear_are_listed(self):
        rc, stdout, stderr = read(sql('89', 'UTF8'), out('89', 'UTF8', 'el8'),
                                  out('89', 'UTF8', 'el9'))
        block = stdout.split('uses a locale name the new machine does not '
                             'have:\n')[1].split('\n!!')[0]
        self.assertEqual(block.split('\n'),
                         ['     collation en_US.utf8@ampm: en_US.utf8@ampm',
                          '     collation en_US@ampm: en_US@ampm'])

    def test_what_the_file_does_not_test_is_repeated(self):
        rc, stdout, stderr = read(sql('89', 'UTF8'), out('89', 'UTF8', 'el8'),
                                  out('89', 'UTF8', 'el9'))
        said = stdout.split('Not tested by it:\n')[1].rstrip('\n').split('\n')
        self.assertEqual([x.strip() for x in said],
                         c.Sql(sql('89', 'UTF8')).notes)
        self.assertNotIn('unchanged', stdout.replace(
            'does not say that anything else is unchanged', ''))

    def test_psql_and_postgresql_in_spanish_with_a_file(self):
        """The labels psql prints in the client's language (DETALLE,
        SUGERENCIA, UBICACION), the server's text in its own, a file path
        with a space: read by the SQLSTATE, confirmed, each warning and what
        psql said before the file ran repeated."""
        rc, stdout, stderr = read(sql('89', 'UTF8'), out('89', 'UTF8', 'el8'),
                                  out('89', 'UTF8', 'es.el9'))
        self.assertEqual((rc, confirmed(stdout)), (0, (48762, 48762)))
        warned = re.findall(r'^!! .*es\.el9\.out: PostgreSQL warned: '
                            r'psql:/tmp/confirm 8\.1\.sql:\d+: WARNING: +'
                            r'01000: el ordenamiento \(collation\) .([^ ]+). '
                            r'tiene una discordancia de versi.n / DETALLE: +',
                            stdout,
                            re.M)
        self.assertEqual(sorted(warned), [
            'en_US.utf8', 'ko_KR', 'ko_KR.utf8', 'or_IN', 'or_IN.utf8',
            'sv_FI', 'sv_FI.utf8', 'sv_SE', 'sv_SE.utf8'])
        self.assertEqual(len(re.findall(r'^!! .*es\.el9\.out: psql printed '
                                        r'before the file ran: WARNING: +'
                                        r'database "postgres" ', stdout,
                                        re.M)), 1)

    def test_a_database_of_another_encoding(self):
        rc, stdout, stderr = read(sql('89', 'UTF8'),
                                  out('89', 'UTF8', 'wrongdb.el8'),
                                  out('89', 'UTF8', 'el9'))
        self.assertEqual(rc, 1)
        self.assertIsNone(confirmed(stdout))
        self.assertEqual([x.split(': ', 1)[1] for x in refusals(stdout)],
                         ['comes from a database of encoding LATIN1; this '
                          'file is for a UTF8 database, and stops in any '
                          'other'])

    def test_a_collation_in_the_catalog_whose_locale_is_gone(self):
        """C.utf8 is in glibc-minimal-langpack and stays usable; the
        others' locales went with glibc-all-langpacks."""
        rc, stdout, stderr = read(sql('89', 'UTF8'),
                                  out('89', 'UTF8', 'nolangpack.el8'),
                                  out('89', 'UTF8', 'el9'))
        self.assertEqual(rc, 1)
        self.assertIsNone(confirmed(stdout))
        cannot = re.findall(r'collation (\S+) CANNOT BE USED: psql:<stdin>:'
                            r'\d+: ERROR: +22023: could not create locale ',
                            stdout)
        self.assertEqual(sorted(cannot), [
            'ko_KR', 'ko_KR.utf8', 'or_IN', 'or_IN.utf8', 'sv_FI',
            'sv_FI.utf8', 'sv_SE', 'sv_SE.utf8'])
        self.assertEqual(len(refusals(stdout)), 8)


class ReadsALongPath(unittest.TestCase):
    """A path is printed whole, so it can be copied (16.355): one longer
    than a line (a server's output kept deep in a home directory; the
    suite's own temporary paths are shorter than a line), and one
    with spaces (an iCloud Drive folder, or the file psql was given). One
    that begins a line stays after the label or the !! that names it.
    Asserted on the output as printed; joined() only gives the count each
    name must match, and that it is there."""

    def test_a_path_longer_than_a_line_is_never_cut(self):
        where = os.path.join(_TMP, 'kept-from-the-servers-' + 'x' * 60)
        os.makedirs(where, exist_ok=True)
        paths = []
        for src in (sql('89', 'UTF8'), out('89', 'UTF8', 'el8'),
                    out('89', 'UTF8', 'el9')):
            paths.append(os.path.join(where, os.path.basename(src)))
            shutil.copyfile(src, paths[-1])
        self.assertTrue(all(len(x) > 78 for x in paths))
        p = subprocess.run([sys.executable, SCRIPT, 'read', *paths],
                           capture_output=True, text=True)
        self.assertEqual((p.returncode, _harness.wide_lines(p.stdout)),
                         (0, []))
        lines = p.stdout.split('\n')
        self.assertIn(f'SQL file: {paths[0]}', lines)
        self.assertIn(f'OLD output: {paths[1]},', lines)
        self.assertIn(f'NEW output: {paths[2]},', lines)
        # el8: no version for C.utf8, and the names it uses that 2.34
        # lacks; el9: no version for C.utf8.
        for x, n in ((paths[1], 2), (paths[2], 1)):
            self.assertEqual(lines.count(f'!! {x}:'), n, p.stdout)
        self.assertEqual(sum(line.count(x) for line in lines for x in paths),
                         sum(joined(p.stdout).count(x) for x in paths))

    def whole(self, args, names):
        """Run read from _TMP on args; each of names is on one line as
        often as in the output joined, and found at least once. A name is
        one word to the width check, so a name of 40 characters or more
        lets its line pass 78."""
        p = subprocess.run([sys.executable, SCRIPT, 'read', *args],
                           cwd=_TMP, capture_output=True, text=True)
        for text in (p.stdout, p.stderr):
            unspaced = text
            for name in names:
                unspaced = unspaced.replace(name, name.replace(' ', '_'))
            self.assertEqual(_harness.wide_lines(unspaced), [])
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(
                        sum(line.count(name) for line in text.split('\n')),
                        joined(text).count(name), text)
        self.assertTrue(all(name in joined(p.stdout + p.stderr)
                            for name in names))
        return p

    def test_a_path_with_spaces_is_never_cut(self):
        where = os.path.join('glibc upgrade', 'kept from the servers')
        os.makedirs(os.path.join(_TMP, where), exist_ok=True)
        paths = []
        for src in (sql('89', 'UTF8'), out('89', 'UTF8', 'el8'),
                    out('89', 'UTF8', 'es.el9')):
            paths.append(os.path.join(where, os.path.basename(src)))
            shutil.copyfile(src, os.path.join(_TMP, paths[-1]))
        # Confirmed, with the warnings of the file psql was given as
        # "/tmp/confirm 8.1.sql": in this folder, and beside the SQL file,
        # where the cut falls on that space unless it is kept.
        given = 'psql:/tmp/confirm 8.1.sql:'
        p = self.whole(paths, paths + [given])
        self.assertEqual(p.returncode, 0, p.stdout)
        p = self.whole([os.path.basename(x) for x in paths], [given])
        self.assertEqual(p.returncode, 0, p.stdout)
        # Refused: the two outputs the other way round.
        p = self.whole([paths[0], paths[2], paths[1]], paths)
        self.assertEqual(p.returncode, 1, p.stdout)
        # The SQL file is not there.
        missing = os.path.join(where, 'not there.sql')
        p = self.whole([missing, paths[1], paths[2]], [missing])
        self.assertEqual(p.returncode, 2, p.stderr)

    def test_psql_names_its_file_in_a_line_of_its_own(self):
        """The server lost halfway through the run: psql's own lines, not
        a server's message, name the file it was given; quoted in the
        refusal, it is not cut at its space."""
        with open(out('89', 'UTF8', 'el8'), encoding='utf-8') as f:
            head = f.read().split('\n')[:600]
        lost = ['psql:/tmp/confirm 8.1.sql:612: server closed the '
                'connection unexpectedly',
                '\tThis probably means the server terminated abnormally',
                '\tbefore or while processing the request.',
                'psql:/tmp/confirm 8.1.sql:612: error: connection to server '
                'was lost']
        with open(os.path.join(_TMP, 'o.out'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(head + lost) + '\n')
        p = self.whole([os.path.basename(sql('89', 'UTF8')), 'o.out',
                        os.path.basename(out('89', 'UTF8', 'el9'))],
                       ['psql:/tmp/confirm 8.1.sql:612:'])
        self.assertEqual(p.returncode, 1, p.stdout)


class RefusesTheSqlFile(unittest.TestCase):
    """A SQL file read cannot take is refused on stderr, exit 2, with
    nothing on stdout, by the message that says why; each message within
    78 columns (16.355). Each case is the LATIN1 file of 8 -> 9 changed in
    the one way it names."""

    OLD = NEW = None

    @classmethod
    def setUpClass(cls):
        cls.SQL = sql('89', 'LATIN1')
        cls.OLD = out('89', 'LATIN1', 'el8')
        cls.NEW = out('89', 'LATIN1', 'el9')
        with open(cls.SQL, encoding='ascii') as f:
            cls.TEXT = f.read()

    def written(self, name, text):
        path = os.path.join(_TMP, name)
        with open(path, 'wb') as f:
            f.write(text)
        return path

    def refused(self, path, message):
        rc, stdout, stderr = read(path, self.OLD, self.NEW)
        self.assertEqual((rc, stdout), (2, ''))
        self.assertRegex(stderr, '^confirm_sql.py: ' + message + '\n$')

    def test_a_file_that_is_not_there(self):
        self.refused(os.path.join(_TMP, 'not-there.sql'),
                     r"cannot read not-there\.sql: \[Errno 2\] No such file "
                     r"or directory: 'not-there\.sql'")

    def test_a_file_not_in_ascii(self):
        self.refused(self.written('not-ascii.sql', b'\xff\n'),
                     r'not-ascii\.sql is not a file confirm_sql\.py wrote: it '
                     r'is not ASCII')

    def test_another_file(self):
        self.refused(self.written('another.sql', b'SELECT 1;\n'),
                     r'another\.sql is not a file confirm_sql\.py wrote')

    def test_a_file_cut_short(self):
        cut = self.TEXT[:len(self.TEXT) // 2]
        self.refused(self.written('cut-short.sql', cut.encode('ascii')),
                     r'cut-short\.sql is not the file confirm_sql\.py wrote: '
                     r'its text does not match its id \(cut short or edited\)')

    def test_a_file_without_its_end(self):
        """Its id taken again over what is left: no longer the file the
        id says, but whole only if its tests and its end agree."""
        ident = c.Sql(self.SQL).ident
        cut = self.TEXT[:len(self.TEXT) // 2].replace(ident, c.PLACEHOLDER)
        cut = cut.replace(c.PLACEHOLDER, c.hashlib.sha256(
            cut.encode('ascii')).hexdigest(), 1)
        self.refused(self.written('no-end.sql', cut.encode('ascii')),
                     r'no-end\.sql is not a whole file confirm_sql\.py wrote')


# --- the reader's refusals, each a real output with one thing changed ------

def first_test(text):
    return re.search(r'^test\|\d+\|[^|]+\|[<>]\|.*$', text, re.M).group(0)


class Refuses(unittest.TestCase):
    """Each case is the 8 -> 9 UTF8 run of PostgreSQL 18 with the one thing
    the case names changed; the refusal is asserted by its message."""

    SQL = OLD = NEW = None

    @classmethod
    def setUpClass(cls):
        cls.SQL = sql('89', 'UTF8')
        cls.OLD = out('89', 'UTF8', 'el8')
        cls.NEW = out('89', 'UTF8', 'el9')

    def refused(self, old, new, pattern, count=1):
        rc, stdout, stderr = read(self.SQL, old, new)
        self.assertEqual(rc, 1, stdout)
        self.assertIsNone(confirmed(stdout))
        why = refusals(stdout)
        hits = [x for x in why if re.search(pattern, x)]
        self.assertEqual(len(hits), count, why)
        return why

    def test_cut_short(self):
        def cut(text):
            return text[:len(text) // 2].rsplit('\n', 1)[0] + '\n'
        why = self.refused(mutant(self.OLD, cut, 'cut.out'), self.NEW,
                           r'cut\.out: is cut short: it lacks the last line$')
        self.assertTrue(any(re.search(r'cut\.out: collation or_IN\.utf8: '
                                      r'test\(s\) \d+ to \d+ missing$', x)
                            for x in why), why)

    def test_empty(self):
        self.refused(mutant(self.OLD, lambda t: '', 'empty.out'), self.NEW,
                     r'empty\.out: is empty$')

    def test_a_test_missing(self):
        def drop(text):
            line = re.search(r'^test\|4120\|or_IN\|.*\n', text, re.M).group(0)
            return text.replace(line, '')
        self.refused(mutant(self.OLD, drop, 'missing.out'), self.NEW,
                     r'collation or_IN: test\(s\) 4120 missing$')

    def test_a_test_twice(self):
        def twice(text):
            line = first_test(text)
            return text.replace(line, line + '\n' + line, 1)
        self.refused(mutant(self.OLD, twice, 'twice.out'), self.NEW,
                     r'test 1 of collation C\.utf8 is answered twice$')

    def test_a_collation_that_cannot_be_used(self):
        def cannot(text):
            text = re.sub(r'^collation\|sv_SE\|usable\|glibc 2\.28$',
                          'collation|sv_SE|CANNOT BE USED', text, flags=re.M)
            return re.sub(r'^test\|\d+\|sv_SE\|.*\n', '', text, flags=re.M)
        self.refused(mutant(self.OLD, cannot, 'cannot.out'), self.NEW,
                     r'collation sv_SE CANNOT BE USED$')

    def test_a_row_like_neither_machine(self):
        def neither(text):
            line = first_test(text)
            fields = line.split('|')
            fields[3] = '='
            return text.replace(line, '|'.join(fields), 1)
        self.refused(mutant(self.OLD, neither, 'neither.out'), self.NEW,
                     r'1 test\(s\) answer like NEITHER machine, first test 1 '
                     r'of collation C\.utf8$')

    def test_a_row_like_the_other_machine(self):
        def other(text):
            line = first_test(text)
            fields = line.split('|')
            fields[3] = '<' if fields[3] == '>' else '>'
            return text.replace(line, '|'.join(fields), 1)
        self.refused(mutant(self.OLD, other, 'other.out'), self.NEW,
                     r'48761 of 48762 test\(s\) answer like the OLD machine '
                     r'and 1 like the NEW machine')

    def test_the_two_outputs_given_the_other_way_round(self):
        self.refused(self.NEW, self.OLD, r'given the other way round$')

    def test_both_outputs_from_one_server(self):
        self.refused(self.OLD, self.OLD, r'^both outputs answer like the OLD '
                     r'machine: ')
        self.refused(self.NEW, self.NEW, r'^both outputs answer like the NEW '
                     r'machine: ')

    def test_the_output_of_another_sql_file(self):
        self.refused(out('910', 'UTF8', 'el9'), self.NEW,
                     r'is the output of another SQL file')

    def test_another_glibc_version(self):
        def version(text):
            return text.replace('|usable|glibc 2.28', '|usable|glibc 2.27', 1)
        self.refused(mutant(self.OLD, version, 'version.out'), self.NEW,
                     r"collation ko_KR reports glibc 2\.27, and the old "
                     r"machine's file was measured on 2\.28 ")

    def test_an_error_outside_a_check(self):
        def error(text):
            return text.replace(
                'server|18.6\n', 'server|18.6\npsql:<stdin>:12: ERROR:  '
                '57014: canceling statement due to user request\n', 1)
        self.refused(mutant(self.OLD, error, 'error.out'), self.NEW,
                     r'psql reported an error outside the check of a '
                     r'collation: psql:<stdin>:12: ERROR: +57014: canceling')

    def test_an_error_in_another_language(self):
        """The severity in the server's language (FEHLER): an error by its
        SQLSTATE all the same."""
        def error(text):
            return text.replace(
                'server|18.6\n', 'server|18.6\npsql:<stdin>:12: FEHLER:  '
                '57014: storniere Anfrage wegen Benutzeraufforderung\n', 1)
        self.refused(mutant(self.OLD, error, 'fehler.out'), self.NEW,
                     r'psql reported an error outside the check of a '
                     r'collation: psql:<stdin>:12: FEHLER: +57014: ')

    def test_a_line_the_file_does_not_print(self):
        def line(text):
            return text.replace('server|18.6\n',
                                'server|18.6\nOutput format is unaligned.\n',
                                1)
        self.refused(mutant(self.OLD, line, 'psqlrc.out'), self.NEW,
                     r'holds a line this SQL file does not print: Output '
                     r'format is unaligned\.$')

    def test_a_psql_line_under_a_warning_is_not_part_of_it(self):
        """What follows a message is its DETAIL, HINT or LOCATION in any
        language, never a line of psql's own."""
        def line(text):
            return text.replace(
                'server|18.6\n', 'server|18.6\npsql:<stdin>:12: WARNING:  '
                '01000: w\npsql:<stdin>:13: error: unexpected\n', 1)
        self.refused(mutant(self.OLD, line, 'psqlline.out'), self.NEW,
                     r'holds a line this SQL file does not print: '
                     r'psql:<stdin>:13: error: unexpected$')


    def test_no_connection(self):
        def failed(text):
            return ('psql: error: connection to server on socket '
                    '"/run/postgresql/.s.PGSQL.5432" failed: FATAL:  database '
                    '"x" does not exist\n')
        self.refused(mutant(self.OLD, failed, 'noconn.out'), self.NEW,
                     r'noconn\.out: is not an output of .*: it lacks the line '
                     r'that names the file')

    def test_two_runs_in_one_output(self):
        self.refused(mutant(self.OLD, lambda t: t + t, 'two-runs.out'),
                     self.NEW, r'two-runs\.out: holds the output of more than '
                     r'one run$')

    def test_a_collation_not_reported(self):
        def drop(text):
            return re.sub(r'^collation\|or_IN\.utf8\|.*\n', '', text,
                          flags=re.M)
        self.refused(mutant(self.OLD, drop, 'nocoll.out'), self.NEW,
                     r'nocoll\.out: says nothing of collation or_IN\.utf8$')

    def test_an_error_in_a_check_reported_usable(self):
        line = c.Sql(self.SQL).collations['sv_SE'][0]

        def error(text):
            return text.replace(
                'collation|sv_SE|usable', f'psql:<stdin>:{line}: ERROR:  '
                '22023: could not create locale "sv_SE.utf8": No such file or '
                'directory\ncollation|sv_SE|usable', 1)
        self.refused(mutant(self.OLD, error, 'usable-error.out'), self.NEW,
                     r'collation sv_SE is reported usable after an error in '
                     r'its check: ')

    def ctype_line(self, text):
        return re.search(r'^ctype\|\d+\|en_US\.utf8\|.*$', text,
                         re.M).group(0)

    def test_an_lc_ctype_row_missing(self):
        def drop(text):
            line = self.ctype_line(text)
            return text.replace(line + '\n', '', 1), line.split('|')[1]
        number = drop(open(self.OLD).read())[1]
        self.refused(mutant(self.OLD, lambda t: drop(t)[0],
                            'ctype-missing.out'),
                     self.NEW, rf'collation en_US\.utf8: test\(s\) {number} '
                     r'missing$')

    def test_an_lc_ctype_row_like_neither_machine(self):
        def neither(text):
            line = self.ctype_line(text)
            fields = line.split('|')
            fields[3] = 'f' if fields[3] not in ('t', 'f') else '00'
            return text.replace(line, '|'.join(fields), 1)
        self.refused(mutant(self.OLD, neither, 'ctype-neither.out'), self.NEW,
                     r'1 test\(s\) answer like NEITHER machine, first test '
                     r'\d+ of collation en_US\.utf8$')

    def test_an_lc_ctype_row_like_the_other_machine(self):
        def other(text):
            line = self.ctype_line(text)
            fields = line.split('|')
            fields[3] = re.fullmatch(r'old (\w+), new (\w+)',
                                     fields[4]).group(2)
            return text.replace(line, '|'.join(fields), 1)
        self.refused(mutant(self.OLD, other, 'ctype-other.out'), self.NEW,
                     r'48761 of 48762 test\(s\) answer like the OLD machine '
                     r'and 1 like the NEW machine')

    def test_a_table_pair_like_the_other_machine(self):
        """A pair of a string of several characters (or_IN's table), in
        the new output, answered as the old machine does."""
        def other(text):
            line = re.search(r'^test\|\d+\|or_IN\|[<>]\|old ([<>]), new '
                             r'[<>]\|from both machines\' compiled sort '
                             r'tables\|.*$', text, re.M)
            fields = line.group(0).split('|')
            fields[3] = line.group(1)
            return text.replace(line.group(0), '|'.join(fields), 1)
        self.refused(self.OLD, mutant(self.NEW, other, 'table-other.out'),
                     r'48761 of 48762 test\(s\) answer like the NEW machine '
                     r'and 1 like the OLD machine')

    def test_a_test_the_file_does_not_hold(self):
        def extra(text):
            line = first_test(text)
            fields = line.split('|')
            fields[1] = '99999'
            return text.replace(line, line + '\n' + '|'.join(fields), 1)
        self.refused(mutant(self.OLD, extra, 'extra.out'), self.NEW,
                     r'extra\.out: answers 1 test\(s\) this file does not '
                     r'hold$')


class NullVersion(unittest.TestCase):
    """A version PostgreSQL does not give is said, and not refused: what
    it cannot check, it names."""

    def test_null_versions_are_said(self):
        old = mutant(out('89', 'UTF8', 'el8'),
                     lambda t: t.replace('|usable|glibc 2.28', '|usable|glibc '
                                         'NULL'), 'null.out')
        rc, stdout, stderr = read(sql('89', 'UTF8'), old,
                                  out('89', 'UTF8', 'el9'))
        self.assertEqual((rc, confirmed(stdout)), (0, (48762, 48762)))
        said = re.findall(r'null\.out: PostgreSQL gives no glibc version for '
                          r'collation (\S+) ', stdout)
        self.assertEqual(len(said), 10)

    def test_one_version_on_both_machines_is_said(self):
        """Two builds of 2.28 (RHEL 8 changed its order inside 2.28): the
        file's header and both outputs as such a pair writes them, the id
        taken again; what PostgreSQL cannot tell apart is said."""
        with open(sql('89', 'UTF8')) as f:
            text = f.read()
        old_id = c.Sql(sql('89', 'UTF8')).ident
        text = text.replace('-- new: glibc-2.34-275.el9_8.x86_64|2.34',
                            '-- new: glibc-2.28-251.el8_10.48.x86_64|2.28')
        new_id = c.hashlib.sha256(text.replace(old_id, c.PLACEHOLDER)
                                  .encode('ascii')).hexdigest()
        path = os.path.join(_TMP, 'same-version.sql')
        with open(path, 'w') as f:
            f.write(text.replace(old_id, new_id))
        outs = [mutant(out('89', 'UTF8', side), lambda t: t.replace(
            old_id, new_id).replace('glibc 2.34', 'glibc 2.28'),
            f'same-version.{side}.out') for side in ('el8', 'el9')]
        rc, stdout, stderr = read(path, *outs)
        self.assertEqual((rc, confirmed(stdout)), (0, (48762, 48762)))
        self.assertIn('!! Both machines run glibc 2.28: two builds of one '
                      'version cannot be told apart from SQL', stdout)
        rc, stdout, stderr = read(sql('89', 'UTF8'), out('89', 'UTF8', 'el8'),
                                  out('89', 'UTF8', 'el9'))
        self.assertNotIn('two builds of one version', stdout)


# --- the examples of command 3 ----------------------------------------------

EXAMPLES = os.path.join(_harness.REPO_ROOT, 'examples')
# (pair, encoding, where the old output was taken, where the new one was).
EXAMPLE_RUNS = (('89', 'UTF8', 'el8', 'el9'), ('89', 'LATIN1', 'el8', 'el9'),
                ('89', 'LATIN9', 'el8', 'el9'),
                ('910', 'UTF8', 'el9', 'el10'))


class TheCommand3Examples(unittest.TestCase):
    """examples/ shows command 3 with the SQL files step 11 writes for the
    two pairs, each beside the old and the new server's output and the
    reading of the two, the command above what it printed. They are copies:
    of the files tests/confirm_sql/ records, which
    WrittenFromTheRecordedMeasurements holds to what the comparison writes
    today, and of what confirm_sql.py read prints today. When either
    changes, this fails, instead of keeping an example no run prints."""

    @staticmethod
    def runs():
        """[(base name, [SQL, old output, new output])]."""
        out = []
        for pair, enc, old, new in EXAMPLE_RUNS:
            base = f'{PAIRS[pair]}.{enc}'
            out.append((base, [f'{base}.sql', f'{base}.{old}.out',
                               f'{base}.{new}.out']))
        return out

    def test_each_file_is_the_one_recorded(self):
        for base, names in self.runs():
            for name in names:
                with self.subTest(file=name):
                    with open(os.path.join(EXAMPLES, name), 'rb') as a, \
                            open(recorded(name), 'rb') as b:
                        self.assertEqual(a.read(), b.read())

    def test_each_reading_is_what_the_reader_prints_today(self):
        for base, names in self.runs():
            args = [f'examples/{x}' for x in names]
            p = subprocess.run([sys.executable, SCRIPT, 'read', *args],
                               cwd=_harness.REPO_ROOT, capture_output=True,
                               text=True)
            with self.subTest(file=base):
                self.assertEqual((p.returncode, p.stderr), (0, ''))
                self.assertIsNotNone(confirmed(p.stdout))
                with open(os.path.join(EXAMPLES, f'{base}.read.txt'),
                          encoding='utf-8') as f:
                    self.assertEqual(
                        f.read(), '$ python3 scripts/confirm_sql.py read '
                        + ' '.join(args) + '\n' + p.stdout)

    def test_examples_holds_these_files_and_names_each(self):
        """No other file named after a pair and a dot beside them (the
        hand-written rhel8-to-rhel9.sql was one), and examples/README.md
        links each."""
        want = {x for base, names in self.runs()
                for x in names + [f'{base}.read.txt']}
        got = {x for x in os.listdir(EXAMPLES)
               if re.fullmatch(r'rhel\d+-to-rhel\d+\..+', x)}
        self.assertEqual(got, want)
        # Every SQL file recorded, which holds every file the comparison
        # writes today (WrittenFromTheRecordedMeasurements), is one of them:
        # a file of another encoding cannot be written without its example.
        self.assertEqual(
            {x[:-len('.gz')] for x in os.listdir(DATA)
             if x.endswith('.sql.gz')},
            {x for x in want if x.endswith('.sql')})
        with open(os.path.join(EXAMPLES, 'README.md'), encoding='utf-8') as f:
            readme = f.read()
        for name in sorted(want):
            with self.subTest(file=name):
                self.assertIn(f']({name})', readme)


if __name__ == '__main__':
    unittest.main()
