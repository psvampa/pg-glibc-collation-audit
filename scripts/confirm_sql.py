#!/usr/bin/env python3
"""
Confirm in PostgreSQL what step 11 measured: write one SQL file per
database encoding, and read what the two servers answered.

Step 11 (locale_order.py --compare) finds, for each locale whose sort order
changed, pairs of strings the two machines' glibc sort the other way round.
`locale_order.py --compare ... --sql-to PREFIX` hands those pairs here, and
sql_text() turns them into PREFIX.<ENCODING>.sql, one file per database
encoding (UTF8, LATIN1, LATIN9...), each holding the pairs a database of
that encoding can store: the bytes step 11 measured, or, for a chain of
neighbours it read from the two machines' compiled sort tables, the test
text it found there, labelled as from the tables. The UTF8 file also
holds a pair for each string of several characters a changed compiled sort
table names, taken from the two machines' tables, and every LC_CTYPE answer
(upper(), lower(), initcap(), the character classes) that differs between
the two machines, under one locale of each group with the same changes.

The same file runs unchanged on both servers, in a database of its
encoding, and only reads (SELECT, one SET for the session, and psql
commands):

    psql -X -d DATABASE -f FILE > old.out 2>&1     (on the old server)
    psql -X -d DATABASE -f FILE > new.out 2>&1     (on the new server)

Each row says whether the server answered like the OLD machine, like the
NEW machine or like NEITHER machine; a collation that cannot be used (not
there, or there without its locale, as on a replica built from another
machine) prints CANNOT BE USED and the run goes on. Then:

    python3 confirm_sql.py read FILE old.out new.out

reads the two outputs against the SQL file, never against what the outputs
say they expected, and refuses -- naming why -- unless every test of the
file is answered exactly once in each output, both outputs come from this
file, every collation could be used, psql gave no error outside a
collation's own check, no row answered like neither machine, the old output
answers every test like the old machine and the new one like the new
machine, and, where PostgreSQL reports a glibc version, it is that of each
machine's file; where it reports none, that is said. It repeats
PostgreSQL's warnings without refusing. It never says that
anything is unchanged: what the file does not test is listed in it, and
repeated.
"""
import argparse
import hashlib
import re
import sys

FORMAT = 'pg-glibc-audit confirmation/1'
# The file's id is the sha256 of its text with the id written as this.
PLACEHOLDER = '0' * 64
# A name is written into the SQL only when it needs no quoting beyond the
# double quotes of an identifier and the single quotes of a literal or of
# psql's \echo, which reads a backslash as an escape.
SAFE_NAME = re.compile(r'[A-Za-z0-9_.@=+,-]+')
WORDS = {'both': 'measured on both machines',
         'old': 'measured on the old machine, the new one by the characters '
                'between',
         'new': 'measured on the new machine, the old one by the characters '
                'between',
         'table': 'from both machines\' compiled sort tables'}
# What an LC_CTYPE row asks of a character x: upper(), lower(), initcap()
# of x twice, each answered as the hexadecimal of its UTF-8; or whether x
# is in a class, answered t or f.
CTYPE_TEXT = ('upper', 'lower', 'initcap')
CTYPE_CLASSES = ('alpha', 'upper', 'lower', 'digit', 'space', 'punct',
                 'alnum', 'print', 'graph', 'xdigit')
CTYPE_ROW = re.compile(
    r"\((\d+), '(text|class)', '(\w+)', '([0-9A-F]{4,6})', '[0-9a-f]+', "
    r"'([0-9a-f]+|[tf])', '([0-9a-f]+|[tf])'\),?")
LIKE = {'old': 'like the OLD machine', 'new': 'like the NEW machine',
        None: 'like NEITHER machine'}
SETTINGS = ('lc_messages', 'lc_monetary', 'lc_numeric', 'lc_time')
# glibc's rule for the encoding part of a locale name (_nl_normalize_codeset,
# intl/l10nflist.c): letters in lower case, digits kept, anything else
# dropped, and "iso" in front of a part of digits only; what a database
# stores (en_US.UTF-8) and what `locale -a` prints (en_US.utf8) then match.
NORM = ("CASE WHEN {x} ~ '^[^@.]*[.]' THEN substring({x} from '^[^@.]*') "
        "|| '.' || (SELECT CASE WHEN c ~ '^[0-9]+$' THEN 'iso' || c ELSE c "
        "END FROM (SELECT lower(regexp_replace(substring({x} from "
        "'^[^@.]*[.]([^@]*)'), '[^A-Za-z0-9]', '', 'g')) AS c) AS s) || "
        "coalesce(substring({x} from '@.*$'), '') ELSE {x} END")


def die(msg, path):
    """Refuse the SQL file at path, which msg names."""
    say('confirm_sql.py: ', msg, file=sys.stderr, keep=(path,))
    sys.exit(2)


def literal(text):
    """text as a SQL string literal; only ASCII is ever written."""
    if not text.isascii():
        raise ValueError(f'not ASCII: {text!r}')
    return "'" + text.replace("'", "''") + "'"


def echo(text):
    """A psql \\echo of text, which holds no quote or backslash."""
    if not text.isascii() or "'" in text or '\\' in text:
        raise ValueError(f'cannot echo {text!r}')
    return f"\\echo '{text}'"


def comment(text):
    """A SQL comment of text, kept ASCII: what a report line names (a
    character, a locale name) can be anything."""
    return '-- ' + text.replace('\n', ' ').encode(
        'ascii', 'backslashreplace').decode('ascii')


# --------------------------------------------------------------- write ----

def sql_text(encoding, old, new, groups, not_checked=(), elsewhere=(),
             gone=(), notes=()):
    """(text, id, tests) of the SQL file for a database of encoding.

    old, new: {'label': how step 11 names the machine, 'version': the
    glibc version PostgreSQL reports there ('2.28'), or None}.
    groups: [{'locales': names measured alike, 'collations': the names a
    database of this encoding knows them by, 'tests': [(a, b, old sign,
    new sign, 'both'|'old'|'new'|'table')], 'ctype': [(code point,
    kind, name, old answer, new answer)] (locale_order.ctype_tests, UTF8
    only), 'untested': [(count or None, why)], 'unstorable': pairs whose
    strings this encoding cannot store}].
    not_checked: [(locales, why, about)] no file tests
      (locale_order.confirm_groups).
    elsewhere: the other encodings a file was written for.
    gone: the locale names of the old machine the new one lacks.
    notes: more of what the file does not test, each a sentence.
    A test whose two machines agree is a bug of the caller: it raises,
    since a row that cannot answer unlike one machine proves nothing; and
    so are a file of no test, which would read as "0 of 0", a group of none,
    which nothing would name, and an encoding whose file
    locale_order.remove_sql would not see."""
    if not re.fullmatch('[A-Z0-9_]+', encoding):
        raise ValueError(f'the encoding {encoding!r} names no SQL file')
    out = []
    w = out.append
    tests = 0
    w(comment(f'{FORMAT}: step 11 of audit.sh, confirmed in PostgreSQL'))
    w(comment(f'id: {PLACEHOLDER}'))
    w(comment(f'encoding: {encoding}'))
    for side, d in (('old', old), ('new', new)):
        w(comment(f'{side}: {d["label"]}|{d["version"] or "unknown"}'))
    w(comment(f'Run this file unchanged on both servers, in a database of '
              f'encoding {encoding}; it only reads:'))
    w(comment('  psql -X -d DATABASE -f FILE > old.out 2>&1   (the old '
              'server)'))
    w(comment('  psql -X -d DATABASE -f FILE > new.out 2>&1   (the new '
              'server)'))
    w(comment('then read the two outputs, not by diff:'))
    w(comment('  python3 scripts/confirm_sql.py read FILE old.out new.out'))
    for g in groups:
        for count, why in g['untested']:
            w(comment('not tested: ' + ', '.join(g['locales']) + ': '
                      + (f'{count:,} ' if count is not None else '') + why))
        if g['unstorable']:
            w(comment('not tested: ' + ', '.join(g['locales'])
                      + f': {g["unstorable"]:,} pair(s) whose strings a '
                      f'{encoding} database cannot store'))
    for locales, why, _about in not_checked:
        w(comment('not checked in PostgreSQL by this file: '
                  + ', '.join(locales) + ': ' + why))
    if elsewhere:
        w(comment('the locales of other encodings are in the files written '
                  'beside this one: ' + ', '.join(elsewhere)))
    for note in notes:
        w(comment('not tested: ' + note))
    w('\\set QUIET on')
    # Each message with its SQLSTATE, which the reader goes by: the words
    # around it are translated, by the client's LANG (DETALLE, LINEA) and
    # by the server's lc_messages (FEHLER).
    w('\\set VERBOSITY verbose')
    w('\\set ON_ERROR_STOP on')
    w('\\set ECHO none')
    w('\\pset pager off')
    w('\\pset format unaligned')
    w('\\pset tuples_only on')
    w('\\pset footer off')
    w('\\pset expanded off')
    w('\\timing off')
    w('SET client_min_messages = warning;')
    w(echo(f'pg-glibc-audit confirmation|{PLACEHOLDER}|{encoding}'))
    w("SELECT 'database encoding|' || getdatabaseencoding();")
    w("SELECT 'server|' || current_setting('server_version');")
    # In a database of another encoding a collation of the same name can be
    # another locale (sv_FI is ISO-8859-1 in LATIN1): nothing is compared.
    w(f"SELECT getdatabaseencoding() = {literal(encoding)} AS encoding_ok "
      "\\gset")
    w('\\if :encoding_ok')
    w('\\else')
    w('\\quit')
    w('\\endif')
    number = 0
    seen = set()
    for g in groups:
        rows = []
        for a, b, so, sn, measured in g['tests']:
            if so == sn or so not in '<>' or sn not in '<>':
                raise ValueError(f'a test pair the two machines do not answer '
                                 f'apart: {so} {sn}')
            number += 1
            rows.append(f"({number}, '{a.hex()}', '{b.hex()}', '{so}', "
                        f"'{sn}', '{measured}')")
        crows = []
        for cp, kind, f, x, y in g.get('ctype', ()):
            answer = {'text': '[0-9a-f]+', 'class': '[tf]'}.get(kind)
            if (x == y or answer is None or encoding != 'UTF8'
                    or f not in (CTYPE_TEXT if kind == 'text'
                                 else CTYPE_CLASSES)
                    or not re.fullmatch(answer, x)
                    or not re.fullmatch(answer, y)):
                raise ValueError(f'an LC_CTYPE test the two machines do not '
                                 f'answer apart: {cp:04X} {kind} {f} {x} {y}')
            number += 1
            crows.append(f"({number}, '{kind}', '{f}', '{cp:04X}', "
                         f"'{chr(cp).encode('utf-8').hex()}', '{x}', '{y}')")
            if not CTYPE_ROW.fullmatch(crows[-1]):
                raise ValueError(f'an LC_CTYPE test this reader cannot read: '
                                 f'{crows[-1]}')
        if not rows and not crows:
            raise ValueError(f'no test of {", ".join(g["locales"])} in a SQL '
                             f'file of {encoding}')
        for name in g['collations']:
            if name in seen or not SAFE_NAME.fullmatch(name):
                raise ValueError(f'collation name {name!r} twice or unsafe')
            seen.add(name)
            var = f'c{len(seen)}'
            ident = '"' + name + '"'
            w(comment(f'collation {name}: ' + ', '.join(g['locales'])))
            w(f'\\unset {var}')
            w('\\set ON_ERROR_STOP off')
            w(f"SELECT ('a' < 'b' COLLATE {ident}) IS NOT NULL AS {var} \\gset")
            w('\\set ON_ERROR_STOP on')
            w(f'\\if :{{?{var}}}')
            w(f"SELECT 'collation|{name}|usable|glibc ' || coalesce((SELECT "
              f"pg_collation_actual_version(c.oid) FROM pg_collation c WHERE "
              f"c.collname = {literal(name)} AND c.collencoding IN (-1, "
              f"(SELECT encoding FROM pg_database WHERE datname = "
              f"current_database())) AND pg_collation_is_visible(c.oid)), "
              f"'NULL');")
            if crows:
                ctype_query(w, name, ident, crows)
            if not rows:
                w('\\else')
                w(echo(f'collation|{name}|CANNOT BE USED'))
                w('\\endif')
                tests += len(crows)
                continue
            # Every value of m by name: one left to an ELSE would print
            # another's words.
            w(f"SELECT 'test|' || id || '|{name}|' || r || '|old ' || o || "
              f"', new ' || n || '|' || CASE m "
              + ' '.join(f'WHEN {literal(k)} THEN {literal(v)}'
                         for k, v in WORDS.items()) + " END || "
              f"'|' || CASE WHEN r = o THEN {literal(LIKE['old'])} WHEN r = n "
              f"THEN {literal(LIKE['new'])} ELSE {literal(LIKE[None])} END")
            # COLLATE on each comparison: carried out of a subquery it
            # becomes implicit, and conflicts with b's default.
            w(f"FROM (SELECT id, o, n, m, CASE WHEN a < b COLLATE {ident} THEN "
              f"'<' WHEN a > b COLLATE {ident} THEN '>' ELSE '=' END AS r")
            w('      FROM (VALUES')
            w(',\n'.join(rows))
            w('      ) AS v(id, ah, bh, o, n, m)')
            w(f"      CROSS JOIN LATERAL (SELECT convert_from(decode(ah, "
              f"'hex'), {literal(encoding)}) AS a, convert_from(decode(bh, "
              f"'hex'), "
              f"{literal(encoding)}) AS b) AS s) AS t")
            w('ORDER BY id;')
            w('\\else')
            w(echo(f'collation|{name}|CANNOT BE USED'))
            w('\\endif')
            tests += len(rows) + len(crows)
    if gone:
        names = ', '.join(f'({literal(x)})' for x in gone)
        w(comment('the databases, libc collations and lc_* settings that use '
                  'a locale name of the old machine the new one lacks: a '
                  'list, not a test'))
        w("SELECT DISTINCT 'gone|' || u.kind || '|' || u.obj || '|' || "
          "u.value FROM (")
        w("  SELECT 'database', datname, datcollate FROM pg_database")
        w("  UNION ALL SELECT 'database', datname, datctype FROM pg_database")
        w("  UNION ALL SELECT 'collation', collname, collcollate FROM "
          "pg_collation WHERE collprovider = 'c'")
        w("  UNION ALL SELECT 'collation', collname, collctype FROM "
          "pg_collation WHERE collprovider = 'c'")
        w("  UNION ALL SELECT 'setting', name, setting FROM pg_settings WHERE "
          "name IN (" + ', '.join(literal(x) for x in SETTINGS) + ")")
        w(f') AS u(kind, obj, value) JOIN (VALUES {names}) AS g(name)')
        w(f'  ON {NORM.format(x="u.value")} = {NORM.format(x="g.name")}')
        w('ORDER BY 1;')
    if not tests:
        raise ValueError(f'a SQL file of {encoding} with no test')
    w(echo(f'end|{PLACEHOLDER}|{tests} tests'))
    text = '\n'.join(out) + '\n'
    ident = hashlib.sha256(text.encode('ascii')).hexdigest()
    return text.replace(PLACEHOLDER, ident), ident, tests


def ctype_query(w, name, ident, crows):
    """The query of a collation's LC_CTYPE rows: what the server answers
    for each, and whom that is like. The kind of a row (text or class)
    decides what is asked: two classes, upper and lower, have the names of
    two functions."""
    w(f"SELECT 'ctype|' || id || '|{name}|' || r || '|old ' || o || ', new ' "
      f"|| n || '|' || CASE k WHEN 'class' THEN '[[:' || f || ':]]' ELSE f "
      f"|| '()' END || ' of U+' || cp || '|' || CASE WHEN r = o THEN "
      f"{literal(LIKE['old'])} WHEN r = n THEN {literal(LIKE['new'])} ELSE "
      f"{literal(LIKE[None])} END")
    w(f"FROM (SELECT id, k, f, cp, o, n, CASE WHEN k = 'class' THEN CASE "
      f"WHEN x COLLATE {ident} ~ ('^[[:' || f || ':]]$') THEN 't' ELSE 'f' "
      f"END WHEN f = 'upper' THEN encode(convert_to(upper(x COLLATE "
      f"{ident}), 'UTF8'), 'hex') WHEN f = 'lower' THEN encode(convert_to("
      f"lower(x COLLATE {ident}), 'UTF8'), 'hex') WHEN f = 'initcap' THEN "
      f"encode(convert_to(initcap((x || x) COLLATE {ident}), 'UTF8'), "
      f"'hex') END AS r")
    w('      FROM (VALUES')
    w(',\n'.join(crows))
    w('      ) AS v(id, k, f, cp, xh, o, n)')
    w("      CROSS JOIN LATERAL (SELECT convert_from(decode(xh, 'hex'), "
      "'UTF8') AS x) AS s) AS t")
    w('ORDER BY id;')


# ---------------------------------------------------------------- read ----

class Sql:
    """What a file sql_text() wrote says: its id, encoding, the two
    machines, every collation with the line of its check and its tests'
    expected signs, and what it does not test."""

    def __init__(self, path):
        try:
            with open(path, 'rb') as f:
                raw = f.read()
        except OSError as e:
            die(f'cannot read {path}: {e}', path)
        try:
            text = raw.decode('ascii')
        except UnicodeDecodeError:
            die(f'{path} is not a file confirm_sql.py wrote: it is not '
                'ASCII', path)
        lines = text.split('\n')
        m = re.fullmatch(r'-- id: ([0-9a-f]{64})', lines[1] if len(lines) > 1
                         else '')
        if not lines[0].startswith('-- ' + FORMAT) or not m:
            die(f'{path} is not a file confirm_sql.py wrote', path)
        self.ident = m.group(1)
        if hashlib.sha256(text.replace(self.ident, PLACEHOLDER)
                          .encode('ascii')).hexdigest() != self.ident:
            die(f'{path} is not the file confirm_sql.py wrote: its text does '
                'not match its id (cut short or edited)', path)
        self.path = path
        self.encoding = None
        self.machines = {}
        self.notes = []
        self.collations = {}    # name: (line of its check, {id: (old, new)})
        self.end = None
        current = None
        for number, line in enumerate(lines, 1):
            m = re.fullmatch(r'-- encoding: (\w+)', line)
            if m:
                self.encoding = m.group(1)
                continue
            m = re.fullmatch(r'-- (old|new): (.*)\|(.*)', line)
            if m:
                self.machines[m.group(1)] = (
                    m.group(2), None if m.group(3) == 'unknown' else m.group(3))
                continue
            if line.startswith(('-- not tested: ', '-- not checked in ',
                                '-- the locales of other encodings')):
                self.notes.append(line[3:])
                continue
            m = re.fullmatch(r"SELECT \('a' < 'b' COLLATE \"(.+)\"\) IS NOT "
                             r"NULL AS c\d+ \\gset", line)
            if m:
                current = {}
                self.collations[m.group(1)] = (number, current)
                continue
            m = re.fullmatch(r"\((\d+), '[0-9a-f]+', '[0-9a-f]+', '([<>])', "
                             r"'([<>])', '(both|old|new|table)'\),?", line)
            if m:
                current[int(m.group(1))] = (m.group(2), m.group(3))
                continue
            m = CTYPE_ROW.fullmatch(line)
            if m:
                current[int(m.group(1))] = (m.group(5), m.group(6))
                continue
            m = re.fullmatch(r"\\echo 'end\|[0-9a-f]{64}\|(\d+) tests'", line)
            if m:
                self.end = int(m.group(1))
        tests = sum(len(t) for line_, t in self.collations.values())
        if (self.encoding is None or set(self.machines) != {'old', 'new'}
                or self.end != tests):
            die(f'{path} is not a whole file confirm_sql.py wrote', path)
        self.tests = tests
        self.checks = {line_: name
                       for name, (line_, t) in self.collations.items()}


# A message of the server, as psql prints it under VERBOSITY verbose: the
# file and line it ran, a severity in the server's language, the SQLSTATE,
# the text. Class 01 is a warning (00 a notice); every other, an error.
MESSAGE = re.compile(r'(?:psql:(.*?):(\d+): )?([^\s:]+):  ([0-9A-Z]{5}): (.*)')
RECORDS = ('pg-glibc-audit confirmation', 'database encoding', 'server',
           'collation', 'test', 'ctype', 'gone', 'end')


class Out:
    """One server's output of an Sql: what it answered, and every reason it
    cannot be read as an answer to that file (problems)."""

    def __init__(self, path, sql, side):
        self.path, self.side = path, side
        self.problems = []
        self.warnings = []
        self.server = None
        self.encoding = None
        self.collations = {}     # name: ('usable', version) or ('cannot',)
        self.errors = {}         # name: [lines of its check's error]
        self.answers = {}        # (name, id): result
        self.gone = []
        self.before = []         # what psql printed before the file ran
        self.files = set()       # the files psql names in its lines
        self.headers = 0
        self.ends = 0
        try:
            with open(path, 'rb') as f:
                raw = f.read()
        except OSError as e:
            self.problems.append(f'cannot be read: {e}')
            return
        if not raw:
            self.problems.append('is empty')
            return
        text = raw.decode('utf-8', errors='replace')
        lines = text.split('\n')
        if lines and lines[-1] == '':
            lines.pop()
        message = None          # the message the lines under it belong to
        unknown = []
        for line in lines:
            # Each message psql prints while it runs a file begins with
            # "psql:FILE:LINE: ", never translated: a server's message, and
            # psql's own (a connection lost halfway).
            named = re.match(r'psql:(.*?):\d+: ', line)
            if named:
                self.files.add(named.group(1))
            fields = line.split('|')
            head = fields[0]
            if len(fields) > 1 and head in RECORDS:
                message = None
            else:
                m = MESSAGE.fullmatch(line)
                if m:
                    message = [line]
                    number, state = m.group(2), m.group(4)
                    if state[:2] in ('00', '01'):
                        self.warnings.append(message)
                    elif number is not None and int(number) in sql.checks:
                        self.errors.setdefault(sql.checks[int(number)],
                                               []).append(message)
                    else:
                        self.problems.append(
                            f'psql reported an error outside the check of a '
                            f'collation: {line}')
                    continue
                if message is not None and not line.startswith('psql:'):
                    # DETAIL, HINT, LINE and its caret, LOCATION, in any
                    # language: under the message, never a line of psql's
                    # own, which starts with its name.
                    message.append(line)
                    continue
                message = None
                if self.headers == 0 and not line.startswith('psql:'):
                    # Before the file's first line: what psql says on
                    # connecting (a database's collation version, PostgreSQL
                    # 15 on). Nothing of the file has run.
                    self.before.append(line)
                    continue
            if head == 'pg-glibc-audit confirmation' and len(fields) == 3:
                self.headers += 1
                if fields[1] != sql.ident:
                    self.problems.append(
                        f'is the output of another SQL file (id '
                        f'{fields[1][:12]}..., not {sql.ident[:12]}... of '
                        f'{sql.path})')
            elif head == 'database encoding' and len(fields) == 2:
                self.encoding = fields[1]
            elif head == 'server' and len(fields) == 2:
                self.server = fields[1]
            elif head == 'collation' and len(fields) in (3, 4):
                name = fields[1]
                if name in self.collations:
                    self.problems.append(f'collation {name} is reported twice')
                if len(fields) == 3 and fields[2] == 'CANNOT BE USED':
                    self.collations[name] = ('cannot',)
                elif (len(fields) == 4 and fields[2] == 'usable'
                      and fields[3].startswith('glibc ')):
                    version = fields[3][len('glibc '):]
                    self.collations[name] = ('usable',
                                             None if version == 'NULL'
                                             else version)
                else:
                    unknown.append(line)
            elif (head == 'test' and len(fields) == 7 and fields[1].isdigit()
                  and fields[3] in ('<', '>', '=')) or (
                    head == 'ctype' and len(fields) == 7
                    and fields[1].isdigit()
                    and re.fullmatch('[0-9a-f]*|[tf]', fields[3])):
                key = (fields[2], int(fields[1]))
                if key in self.answers:
                    self.problems.append(f'test {key[1]} of collation '
                                         f'{key[0]} is answered twice')
                self.answers[key] = fields[3]
            elif head == 'gone' and len(fields) == 4:
                self.gone.append(f'{fields[1]} {fields[2]}: {fields[3]}')
            elif head == 'end' and len(fields) == 3:
                self.ends += 1
                if fields[1] != sql.ident:
                    self.problems.append('ends as the output of another '
                                         'SQL file')
            else:
                unknown.append(line)
        for line in unknown[:5]:
            self.problems.append(f'holds a line this SQL file does not print: '
                                 f'{line[:120]}')
        if len(unknown) > 5:
            self.problems.append(f'and {len(unknown) - 5} more such line(s)')
        if self.headers == 0:
            self.problems.append(
                f'is not an output of {sql.path}: it lacks the line that '
                'names the file (did psql connect? run with -X and -f FILE)')
        elif self.headers > 1:
            self.problems.append('holds the output of more than one run')
        if self.headers and self.encoding != sql.encoding:
            # The file stops there: what it did not get to is that.
            self.problems = [p for p in self.problems
                             if p.startswith('is the output of another')] + [
                f'comes from a database of encoding '
                f'{self.encoding or "unknown"}; this file is for a '
                f'{sql.encoding} database, and stops in any other']
            return
        if self.headers == 1 and self.ends == 0:
            self.problems.append('is cut short: it lacks the last line')
        for name, (line_, tests) in sql.collations.items():
            got = self.collations.get(name)
            if got is None:
                if self.headers:
                    self.problems.append(f'says nothing of collation {name}')
                continue
            if got[0] == 'cannot':
                why = [' / '.join(x) for x in self.errors.get(name, [])]
                self.problems.append(
                    f'collation {name} CANNOT BE USED'
                    + (': ' + '; '.join(why) if why else ''))
                continue
            if name in self.errors:
                self.problems.append(
                    f'collation {name} is reported usable after an error in '
                    'its check: ' + ' / '.join(self.errors[name][0]))
            missing = [i for i in tests if (name, i) not in self.answers]
            if missing:
                self.problems.append(
                    f'collation {name}: test(s) {ranges(missing)} missing')
        extra = [k for k in self.answers
                 if k[0] not in sql.collations or k[1] not in
                 sql.collations[k[0]][1]]
        for name in sorted(set(self.collations) - set(sql.collations)):
            self.problems.append(f'reports collation {name}, which this file '
                                 'does not check')
        if extra:
            self.problems.append(f'answers {len(extra)} test(s) this file does '
                                 'not hold')

    def likeness(self, sql):
        """{('old'|'new'|None): [(name, id)]}: whom each answer is like."""
        out = {'old': [], 'new': [], None: []}
        for name, (line_, tests) in sql.collations.items():
            for i, (o, n) in tests.items():
                r = self.answers.get((name, i))
                if r is None:
                    continue
                out['old' if r == o else 'new' if r == n else None].append(
                    (name, i))
        return out


def ranges(ids):
    """'4120 to 6493, 7000': a sorted list of numbers as runs."""
    ids = sorted(ids)
    runs, start = [], ids[0]
    for a, b in zip(ids, ids[1:] + [None]):
        if b != a + 1:
            runs.append(str(start) if start == a else f'{start} to {a}')
            start = b
    return ', '.join(runs)


def say(first, text, more=3, file=None, keep=()):
    """Print first + text to file (stdout by default), within 78 terminal
    columns (locale_order.wrap_columns: a wide character takes two), the
    lines after the first indented by more spaces (16.355). Never cut
    inside a word, nor at a space of a path in keep (unless the text holds
    all four private-use characters that stand for those spaces): a path
    is printed whole, so it can be copied. A word or kept path too wide
    for any line goes whole on a line past 78: on the line of first when
    it begins the text, else on a line of its own."""
    import locale_order
    pad = next((c for c in '\ue000\ue001\ue002\ue003' if c not in text), None)
    if pad is not None:
        for name in sorted(keep, key=len, reverse=True):
            text = text.replace(name, name.replace(' ', pad))
    for line in locale_order.wrap_columns(
            text, width=78, initial_indent=first,
            subsequent_indent=' ' * more, break_on_hyphens=False,
            break_long_words=False):
        print(line if pad is None else line.replace(pad, ' '),
              file=file or sys.stdout)


def read(sql_path, old_path, new_path):
    """Read the old and new servers' outputs of sql_path; print what they
    confirm, or every reason they confirm nothing. 0 when confirmed, 1
    when refused."""
    sql = Sql(sql_path)
    outs = [Out(old_path, sql, 'old'), Out(new_path, sql, 'new')]
    problems = []
    for out in outs:
        problems += [f'{out.path}: {p}' for p in out.problems]
    notes = []
    if all(not out.problems for out in outs):
        likes = [out.likeness(sql) for out in outs]
        for out, like in zip(outs, likes):
            if like[None]:
                problems.append(
                    f'{out.path}: {len(like[None])} test(s) answer like '
                    f'NEITHER machine, first test {like[None][0][1]} of '
                    f'collation {like[None][0][0]}')
        (old_like, new_like), total = likes, sql.tests
        if len(old_like['new']) == total and len(new_like['old']) == total:
            problems.append(f'{old_path} answers like the NEW machine and '
                            f'{new_path} like the OLD one: the two outputs '
                            'are given the other way round')
        elif len(old_like['old']) == total and len(new_like['old']) == total:
            problems.append('both outputs answer like the OLD machine: '
                            f'{new_path} does not come from the new server')
        elif len(old_like['new']) == total and len(new_like['new']) == total:
            problems.append('both outputs answer like the NEW machine: '
                            f'{old_path} does not come from the old server')
        else:
            for out, like in zip(outs, likes):
                if len(like[out.side]) != total:
                    other = 'new' if out.side == 'old' else 'old'
                    problems.append(
                        f'{out.path}: {len(like[out.side])} of {total} '
                        f'test(s) answer like the {out.side.upper()} machine '
                        f'and {len(like[other])} like the {other.upper()} '
                        'machine: not every test answers like its machine')
        for out in outs:
            label, wanted = sql.machines[out.side]
            for name, got in sorted(out.collations.items()):
                if got[0] != 'usable':
                    continue
                if got[1] is None:
                    notes.append(f'{out.path}: PostgreSQL gives no glibc '
                                 f'version for collation {name} (it gives none '
                                 'for C, C.* and POSIX), so its version is '
                                 'not checked')
                elif wanted is None:
                    notes.append(f'{out.path}: collation {name} reports glibc '
                                 f'{got[1]}; the {out.side} machine\'s version '
                                 'is not known, so it is not checked')
                elif got[1] != wanted:
                    problems.append(
                        f'{out.path}: collation {name} reports glibc {got[1]}, '
                        f'and the {out.side} machine\'s file was measured on '
                        f'{wanted} ({label})')
        if sql.machines['old'][1] == sql.machines['new'][1]:
            notes.append('Both machines run glibc '
                         f'{sql.machines["old"][1] or "of an unknown version"}:'
                         ' two builds of one version cannot be told apart '
                         'from SQL, so which server ran which build is not '
                         'checked.')
    keep = {sql_path, old_path, new_path, sql.path}
    for out in outs:
        keep |= out.files

    def tell(first, text, more=3):
        say(first, text, more, keep=keep)

    tell('SQL file: ', f'{sql.path} ({sql.encoding} database; '
         f'{sql.machines["old"][0]} -> {sql.machines["new"][0]})')
    for out in outs:
        if out.server:
            tell(f'{out.side.upper()} output: ', f'{out.path}, PostgreSQL '
                 f'{out.server}, database encoding {out.encoding}')
    if problems:
        tell('REFUSED: ', f'these outputs do not confirm {sql.path}:')
        for p in problems:
            tell('  ', p, 4)
        code = 1
    else:
        tell('Confirmed in PostgreSQL: ', f'{sql.tests} of {sql.tests} '
             f'tests answer like the old machine in {old_path} and like the '
             f'new one in {new_path}.')
        code = 0
    for out in outs:
        if out.before:
            tell('!! ', f'{out.path}: psql printed before the file ran: '
                 + ' / '.join(out.before))
        seen = set()
        for message in out.warnings:
            key = tuple(message)
            if key in seen:
                continue
            seen.add(key)
            tell('!! ', f'{out.path}: PostgreSQL warned: '
                 + ' / '.join(message))
    for note in notes:
        tell('!! ', note)
    for out in outs:
        if out.gone:
            tell('!! ', f'{out.path}: uses a locale name the new machine '
                 'does not have:')
            for item in out.gone:
                tell('     ', item, 7)
    tell('!! ', 'This file confirms only the changes it tests; it does not '
         'say that anything else is unchanged. Not tested by it:')
    for note in sql.notes:
        tell('     ', note, 7)
    return code


def main():
    ap = argparse.ArgumentParser(
        description='Read two servers\' outputs of a SQL file that '
                    'locale_order.py --compare --sql-to wrote.')
    sub = ap.add_subparsers(dest='command', required=True)
    r = sub.add_parser('read', help='read the old and the new server\'s '
                                    'outputs of SQL')
    r.add_argument('sql', metavar='SQL')
    r.add_argument('old', metavar='OLD.out')
    r.add_argument('new', metavar='NEW.out')
    args = ap.parse_args()
    return read(args.sql, args.old, args.new)


if __name__ == '__main__':
    sys.exit(main())
