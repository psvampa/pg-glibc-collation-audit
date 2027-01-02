"""scripts/report_data.py: the data the summary page is drawn from, made from
the run's database and the files the steps wrote, and held(), which checks it
whole; and scripts/report_html.py, the summary page (TheSummaryPage).

What each audit.sh run of the suite that reaches its summary is checked
against is in _harness.check_report. This module holds the files of each kind
of run read back, and what no run reaches: a file a step did not write (each
one said as 'not reported', never as an empty list), a file cut short, and a
page's data that held() must refuse (a key missing or added, a state outside
its list, a null, facts that do not hang together). The `!!`: one of every
kind with its title (warning_item); step 11's, rows of the run's database
(warnings_rows), and the items of them held() refuses (AWarningRefused); step
0's, drawn from its rows of the run's database (step0_rows); and those of
steps 1 and 2, rows of the run's database (step1_rows, StepOnesWarningsStored;
step2_warnings, StepTwosWarningsStored)."""
import contextlib
import copy
import hashlib
import html
import io
import html.parser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import _harness  # noqa: F401  (puts scripts/ on the path)
import locale_order
import report_data as rd
import run_store as rs

PAIR = 'glibc-2.28..glibc-2.34'


def held_whole(r):
    """A copy of R, a page's data a test made, as rd.held gives it back."""
    return rd.held(copy.deepcopy(r))


def page_main(argv):
    """report_html.main() as audit.sh runs it at its end, its run still
    going (glibc_locale_data.RUN_DB_ENV)."""
    import glibc_locale_data as g
    import report_html
    with mock.patch.dict(os.environ, {g.RUN_DB_ENV: argv[0]}):
        return report_html.main(argv)


def write(d, name, text):
    with open(os.path.join(d, name), 'w', encoding='utf-8') as f:
        f.write(text)


def step2_files(d, removed=(('en_US@ampm', None), ('xx', 'yy')),
                machines=False, nothing=None, measurements=None,
                charmaps=None, locales=None):
    """Step 2's rows of the run's database (step2_rows, charmap_rows,
    step2_names): no rules where it compared NOTHING, else ten names the
    same, or_IN's rules differing (two characters, every rule can change)
    and REMOVED, the files only the old side has ((name, renamed to or
    None)), and no SUPPORTED on two MACHINES; its check of the character
    sets in the state CHARMAPS gives, else compared. With LOCALES, its
    rules for the names measured on two machines ({name: [key, rules,
    why, charmap, source]}), each key's rule, each name measured on both
    machines with step 11's verdict of it (step11_stored; C and POSIX
    built in), the alias of a name built from another file, a name whose
    charmap is not compared untraced, and, with MEASUREMENTS, each
    machine's row and its measurement's sha256."""
    if nothing:
        step2_rows(d, {}, (None,))
        step2_names(d, None, measurements=measurements)
    else:
        rules = {f'same{i}': rule('both') for i in range(10)}
        rules['or_IN'] = rule('both', 'differs', chars=[0, 1], every=True)
        for name, to in removed:
            rules[name] = rule('old', 'not compared', renamed_to=to)
        # An alias of a file neither side holds: compare_rules answers none.
        aliases = {'dutch': 'nl_NL.ISO-8859-1'}
        if locales is not None:
            for name, (key, state, why, charmap, source) in locales.items():
                if key is None:
                    continue
                # A rule that differs reads as or_IN's (two characters,
                # every rule can change): one group of the two.
                plain = state == 'differs' and not why
                rules[key] = rule('both', state, why=why or None,
                                  chars=[0, 1] if plain else None,
                                  every=plain)
                if source != _source(name):
                    aliases[name] = source + '.UTF-8'
        step2_rows(d, rules, (None if machines else [],))
        step2_names(d, (dict(aliases), dict(aliases)), locales, measurements)
    cm = charmaps or {'state': 'compared'}
    charmap_rows(d, {'state': 'compared', 'builds': 1,
                     'charmaps': ['UTF-8'], 'changed': [], 'listed': [],
                     'anyway': [], 'unsettled': [], 'distro': [],
                     'unsearched': [], 'not_compared': []}
                 if cm['state'] == 'compared' else
                 dict(cm, not_compared=[]) if cm['state'] == 'not run'
                 else {'state': cm['state']},
                 {'state': 'compared', 'line': 'none', 'listed': [],
                  'unsettled': [], 'skipped': []})


# Step 2's rules of the run in a folder, as step2_rows records them:
# {folder: (rules, notes)}.
_STEP2_ROWS = {}


def rule(trees, state='same', why=None, chars=None, every=False,
         renamed_to=None, spellings=None):
    """A row of step 2's rules (run_store.Rule) as compare_rules answers:
    the same with no characters, a name not compared with its reason (none
    here for a file one side has: write_rules makes it of its name), rules
    that differ with CHARS or WHY."""
    if state == 'same':
        chars = []
    if state == 'not compared' and why is None:
        why = {'neither': "an alias in the new side's locale.alias only",
               'both': 'old side: x'}.get(trees)
    return rs.Rule(trees, state, why, chars, every, renamed_to, spellings)


def write_rules(db, rules):
    """RULES ({name: Rule}) into DB as step 2 writes them
    (run_store.write_rules): each file only one side has with
    compare_rules' reason where RULES gives none, and each alias both sides
    give for one file both hold with that file's answer where RULES has
    none."""
    import glibc_locale_data as g
    rules = {n: r._replace(why=g.no_file(n, 'new' if r.trees == 'old'
                                         else 'old'))
             if r.trees in ('old', 'new') and r.why is None else r
             for n, r in rules.items()}
    for alias, file in rs._of_one_file(rs.aliases(db), {
            n: r.trees for n, r in rules.items()}).items():
        rules.setdefault(alias, rules[file]._replace(trees='neither'))
    rs.write_rules(db, rules)


def step2_rows(d, rules, notes):
    """Step 2's rules of the run in the folder D, which run_db writes into
    each database it creates for D from now on (run_store.write_rules and
    write_rules_notes, as step 2 writes them): RULES {name: Rule}, NOTES
    (unbuilt,) or None (step 2 did not get there: no
    row).
    report_data draws step2.rules, rules_characters and removed from them
    (filter_lc_collate_changes.rules_drawn)."""
    _STEP2_ROWS[d] = (dict(rules), notes)


# What step 2 records of the names of what it compared, besides its
# rules, of the run in a folder (step2_names): {folder: (aliases or None,
# (the names measured on each machine, those not traced) or None,
# machines' measurements or None)}; step2_stored writes step 11's verdicts
# of the names (step11_stored) and step 2's names not traced.
_STEP2_NAMES = {}


def _source(name):
    import glibc_locale_data as g
    return g.locale_source(name)


def step2_names(d, aliases, locales=None, measurements=None):
    """What step 2 stores of the run in the folder D besides its rules,
    which run_db writes into each database it creates for D from now on:
    ALIASES, each side's locale.alias (old, new; None where step 2
    compared nothing), as run_store.write_aliases; for two machines'
    files it compared, each name of LOCALES (its rules by name) measured
    on both machines, one whose charmap is not compared untraced on the
    old one, as run_store.write_traced (with step 11's verdicts of those
    names, step11_stored); and MEASUREMENTS, each machine's measurement's
    sha256, as step 11 writes them (step11_stored), with the machines' rows
    (run_store.write_machines), unless the test writes those rows
    itself (compared_stored)."""
    measured = None
    if locales is not None:
        names = sorted(locales)
        measured = ((names, list(names)),
                    ({n: 'its encoding was not measured'
                      for n, v in locales.items() if v[3] == 'not compared'},
                     {}))
    _STEP2_NAMES[d] = (aliases, measured, measurements)


# Step 2's `!!` of the run in a folder, as step2_warnings records them:
# {folder: [(kind, stored)]}.
_STEP2_WARNINGS = {}
# The commit of each build of the run in a folder, as build_rows records
# them: {folder: [(build, commit)]}.
_BUILD_ROWS = {}


def build_rows(d, rows):
    """The commit the sides made for each build of the run in the folder
    D, [(build, commit)], which run_db writes into each database it
    creates for D from now on (run_store.write_builds, as the sides write
    them): step 2's `!!` are drawn with each build's commit, as step 2
    gives them to its stream (filter_lc_collate_changes.step2_items)."""
    _BUILD_ROWS[d] = list(rows)


def step2_warnings(d, rows):
    """Step 2's `!!` of the run in the folder D, which run_db writes into
    each database it creates for D from now on, through
    run_store.write_warning as step 2 writes them
    (filter_lc_collate_changes.step2_warn): ROWS, [(kind, stored)] in
    their order, STORED only the keys STEP2_KINDS names for the kind; the
    rest of each one's data and its text are drawn from step 2's other
    rows, which must call for it (filter_lc_collate_changes.step2_items).
    With ROWS run_db writes those such a run always gives (step2_given),
    where step 2 got to the end of them (its notes)."""
    _STEP2_WARNINGS[d] = [(k, dict(s)) for k, s in rows]


def worded(rec):
    """A record of step 2's character set check (it has 'charmaps') or of
    its transliterations, with the sentences the page's data holds of it
    worded as step 2 words them (node_charmaps), the sides' words left as
    their field names; a text it had is worded again."""
    import node_charmaps as nc
    rec = {k: ([{j: w for j, w in x.items() if j != 'text'} for x in v]
               if isinstance(v, list) and v and isinstance(v[0], dict)
               else v)
           for k, v in rec.items() if k != 'text'}
    (nc._charmap_said if 'charmaps' in rec else nc._translit_said)(
        rec, lambda field: field)
    return rec


# Step 2's character set check of the run in a folder, as charmap_rows
# records it: {folder: run_store.Charmaps}.
_STEP2_CHARMAPS = {}


def charmap_rows(d, cs, tr=None):
    """Step 2's character set check and its transliterations of the run
    in the folder D, CS and TR as step2.character_sets and
    step2.transliteration of the page's data hold them (their text aside), TR
    read only where CS compared: their facts (run_store.Charmaps), which run_db
    writes into each database it creates for D from now on
    (run_store.write_charmaps), as step 2 writes them; one commit, one
    tree and not read are step 2's nothing compared, which the run's row and
    the machines' rows say. report_data draws the two parts from them
    (filter_lc_collate_changes.charmaps_drawn)."""
    check = dict.fromkeys(c for c in rs.CHARMAP_CHECK_COLUMNS if c != 'id')
    parts = {p: [] for p in rs.CHARMAP_PARTS + rs.TRANSLIT_PARTS}
    state = cs['state']
    if state in ('one commit', 'one tree', 'not read'):
        check['state'] = 'nothing'
        _STEP2_CHARMAPS[d] = rs.Charmaps(check, [], parts, [])
        return
    if state == 'not run':
        check.update(state='not run', why=cs['why'],
                     not_compared=list(cs['not_compared']))
        _STEP2_CHARMAPS[d] = rs.Charmaps(check, [], parts, [])
        return

    def row(x, **more):
        b = dict.fromkeys(rs.BUILD_KEYS)
        b.update(entry=None if x['entry'] == '-' else x['entry'],
                 source=x['source'], old=x['old'], new=x['new'], **more)
        return b
    for p in ('listed', 'distro'):
        parts[p] = [row(x, codepoints=x['codepoints'], via=x['via'])
                    for x in cs[p]]
    parts['unsettled'] = [row(x, why=x['why']) for x in cs['unsettled']]
    parts['anyway'] = [row(x, why=x['why']) if x['state'] == 'not compared'
                       else row(x, count=x['count'], via=x['via'])
                       for x in cs['anyway']]
    check.update(state='compared', builds=cs['builds'],
                 charmaps=list(cs['charmaps']),
                 not_compared=list(cs['not_compared']))
    if tr['state'] == 'no change':
        check['translit'] = 'no change'
    else:
        check['translit'] = 'compared'
        parts['translit listed'] = [
            row(x, count=x['count'], codepoints=x['codepoints'],
                via=x['via']) for x in tr['listed']]
        parts['translit unsettled'] = [row(x, why=x['why'])
                                       for x in tr['unsettled']]
        parts['translit skipped'] = [
            row(x, why=x['why']) if x['state'] == 'not compared'
            else row(x, count=x['count']) for x in tr['skipped']]
        if tr['line'] == 'elements':
            check.update(elements=tr['elements'],
                         translit_builds=tr['builds'], changed=tr['changed'])
        elif tr['line'] == 'unmoved':
            check.update(unmoved=tr['unmoved'])
    _STEP2_CHARMAPS[d] = rs.Charmaps(
        check, [(x['old'], x['new'])
                + ((x['added'], x['removed'], x['other'])
                   if x['state'] == 'compared' else (None,) * 3)
                for x in cs['changed']], parts,
        [x['charmap'] for x in cs['unsearched']])


MACHINES = dict(
    machines=True, measurements=['a' * 64, 'b' * 64],
    locales={'C': [None, 'built in', 'built into glibc, no locale file', '-',
                   None],
             'sv_SE': ['sv_SE', 'differs', '', '-', 'sv_SE']})


def nothing_files(d, nothing='commit'):
    """What step 2 stores when it compares nothing: no rules. Returns why,
    in its words for two tags (filter_lc_collate_changes.nothing_what)."""
    what = ('the two tags are one commit' if nothing == 'commit' else
            'the two tags are two commits of one source tree')
    step2_files(d, removed=(), nothing=nothing,
                charmaps={'state': 'one ' + nothing, 'why': None})
    return what


def step11_files(d):
    # Its verdicts, its checks and what its SQL files test, which the run's
    # database holds (step11_stored).
    _STEP11[d] = {'C': ('firm', 'built in'), 'sv_SE': ('changed', '-')}
    _STEP11_CHECKS[d] = CHECKS
    _STEP11_SQL[d] = SQL_FACTS
    write(d, f'measured_order_characters.{PAIR}.tsv',
          '# Step 11, x -> y: every character.\n'
          'locales\tfinding\tcharacters\thow\ttest\tbefore\tnow\tmeasured\n'
          'sv_SE\tsort table changed\t-\tits compiled sort table '
          'changed\t-\t-\t-\t-\n'
          'sv_SE\tmoved\tU+00E5\t-\tx\t>\t<\ton both machines\n'
          'sv_SE,sv_SE.utf8\tmoved\tU+00E4\t-\tx\t>\t<\ton both machines\n'
          '# Control: held.\n'
          '# end: 2 locale group(s), 3 row(s)\n')
    write(d, f'measured_order_confirm.{PAIR}.LATIN1.sql', 'select 1;\n')
    # Another pair's, whose new side's name extends this one's (16.109).
    write(d, f'measured_order_confirm.{PAIR}.1.UTF8.sql', 'select 1;\n')


def SQL_FACTS():
    """What the one SQL file of step11_files' run, sv_SE's, tests that the
    rest of the run does not tell (locale_order.SqlFacts): the bytes in
    ISO-8859-1 of each character of its two tests, what moved against U+0061
    and the chain told apart by letters."""
    import locale_order
    return locale_order.SqlFacts({}, {
        ('ISO-8859-1', f'U+00{h}'): f'bytes {h}'
        for h in ('61', '62', 'E4', 'E5')}, {})


# What a report says of the SQL files of a run (report_data.step11_sql), for
# the pages: two files, and one entry no file checks, the character rules of
# every locale ('ctype'). An entry of locales not known to be unchanged
# ('unknown') comes with the `!!` that names them: UNKNOWN_SQL is one.
SQL = {'state': 'reported',
       'files': [{'encoding': e, 'tests': n,
                  'file': f'measured_order_confirm.{PAIR}.{e}.sql'}
                 for e, n in (('LATIN1', 4), ('UTF8', 38761))],
       'not_checked': [
           {'names': ['the character rules (LC_CTYPE) of every locale'],
            'why': 'not compared', 'about': 'ctype'}]}
UNKNOWN_SQL = {'names': ['en_US.utf8@ampm', 'en_US@ampm'],
               'why': 'it is not on the new machine', 'about': 'unknown',
               'also': 'collation "en_US@ampm" where the database encoding '
                       'is UTF-8; database locale en_US.UTF-8@ampm'}
# The PostgreSQL names of UNKNOWN_SQL's two locales, as their `!!` gives
# them (locale_order.postgres_data), from which its also is said.
PG_AMPM = {'en_US.utf8@ampm': {'codeset': 'UTF-8', 'alias': 'en_US@ampm',
                               'spelling': 'en_US.UTF-8@ampm',
                               'reach': 'imported'},
           'en_US@ampm': {'codeset': 'ISO-8859-1', 'alias': 'none',
                          'spelling': 'none', 'reach': 'imported'}}


def pg_of(*names):
    """The PostgreSQL names of each of NAMES as a `!!` of locales not
    known to be unchanged writes them (locale_order.postgres_data): an
    encoding read, no alias, no other spelling, imported by initdb;
    a new dict on every call."""
    return {n: {'codeset': 'UTF-8', 'alias': 'none', 'spelling': 'none',
                'reach': 'imported'} for n in names}


# The findings of step11_files' changed locale, sv_SE, as
# report_data.step11_findings draws them from what step 11 wrote into the
# run's database: eight kinds of finding (no 'no test text' and no
# 'proven'), and a pair named by its bytes.
FINDINGS = {'state': 'reported', 'groups': [{
    'locales': {'sv_SE': {
        'codeset': {'old': 'ISO-8859-1', 'new': 'ISO-8859-1'},
        'postgres': {'alias': 'none', 'spelling': 'none',
                     'reach': 'imported'}}},
    'printed_under': 0, 'found_by': 'step 11', 'pairs_by': 'measured',
    'findings': [
        {'kind': 'moved', 'count': 1, 'characters': 1, 'other_strings': 0,
         'runs': [['U+00E5', 'U+00E5']], 'listed': 'each'},
        {'kind': 'reversed', 'count': 2, 'characters': 2,
         'other_strings': 0, 'all': False, 'runs': [['U+00E4', 'U+00E5']]},
        {'kind': 'not from tables', 'why': 'tables',
         'text': 'its locales use 2 sort tables on the old machine'},
        {'kind': 'probes changed',
         'before': [{'level': 'letters', 'state': 'pair',
                     'pair': ['U+0061', 'U+0062'], 'from_the_end': False},
                    {'level': 'accents', 'state': 'pair',
                     'pair': ['U+0061', 'U+00E1'], 'from_the_end': True},
                    {'level': 'case', 'state': 'pair',
                     'pair': ['U+0061', 'U+0041'], 'from_the_end': False}],
         'now': [{'level': 'letters', 'state': 'pair',
                  'pair': ['U+0061', 'U+0062'], 'from_the_end': False},
                 {'level': 'accents', 'state': 'not measured'},
                 {'level': 'case', 'state': 'pair',
                  'pair': ['U+0061', 'U+0041'], 'from_the_end': False}]},
        {'kind': 'left out', 'compared': ['letters', 'case'],
         'left_out': ['accents']},
        {'kind': 'told apart', 'count': 2, 'compared': ['letters', 'case'],
         'probes': [{'level': 'letters', 'state': 'pair',
                     'pair': ['U+0061', 'U+0062'], 'from_the_end': False},
                    {'level': 'accents', 'state': 'pair',
                     'pair': ['U+0061', 'U+00E1'], 'from_the_end': True},
                    {'level': 'case', 'state': 'pair',
                     'pair': ['U+0061', 'U+0041'], 'from_the_end': False}],
         'listed': 'each',
         'pairs': [{'strings': ['U+00E4', 'U+00E5'],
                    'before': 'accents or case', 'now': 'letters'},
                   {'strings': ['U+00E5', 'U+00E4'], 'before': 'not at all',
                    'now': 'less than case'}],
         'chains': [{'runs': [['U+00E4', 'U+00E5']],
                     'before': 'accents or case', 'now': 'letters',
                     'measured': 'both',
                     'test': {'state': 'pair', 'level': 'letters',
                              'before': '>', 'now': '<'}},
                    {'runs': [['U+00E5', 'U+00E5'], ['U+00E4', 'U+00E4']],
                     'before': 'not at all', 'now': 'less than case',
                     'measured': 'new', 'test': {'state': 'none'}}]},
        {'kind': 'did not move', 'count': 1, 'characters': 1,
         'other_strings': 0, 'runs': [['U+00E4', 'U+00E4']],
         'listed': 'runs'},
        {'kind': 'undecided', 'count': 1, 'pairs': [['U+0061', 'bytes 80']],
         'why': 'measured'}],
    'names_bytes': True, 'sort_table': {
        'state': 'changed', 'step11': 'changed',
        'reason': 'no levels on one machine'}}], 'tables_only': [],
    'several': False}


# The counts of step11_files' two locales, C unchanged (firm, built into
# glibc) and sv_SE changed, as report_data draws them from the verdicts.
COUNTS = {'machines': {'old': {'label': 'glibc-2.28-251.el8', 'locales': 2},
                       'new': {'label': 'glibc-2.34-100.el9', 'locales': 2}},
          'changed': 1, 'unchanged': 1, 'unchanged_as_far_as_measured': 0,
          'not_measured': 0, 'refused': 0, 'only_old': 0, 'only_new': 0}


# The checks of step11_files' two machines, as locale_order.compare
# prints them (check_data).
_LIBC = {'state': 'checked', 'replaced': False, 'stale': 0, 'other': 0,
         'processes': 1, 'looked_for': ['postgres', 'postmaster'],
         'not_checked': {'machine': [], 'named': [], 'unnamed': 0},
         'result': 'clean'}
CHECKS = {'control': {s: {'C': {'state': 'byte order'},
                          'POSIX': {'state': 'not in the file'}}
                      for s in ('old', 'new')},
          'money': {'state': 'compared', 'compared': 2, 'changed': [],
                    'not_checked': []},
          'postgres_libc': {'old': _LIBC, 'new': _LIBC, 'note': True},
          'postgres_use': {'state': 'checked', 'rows': [],
                           'lines': {'C': 'one byte', 'sv_SE': 'converts'},
                           'added': {}, 'back': [],
                           'groups': [], 'back_groups': [],
                           'back_changed': [], 'part_unknown': [],
                           'back_not_checked': [], 'converts': 1,
                           'one_byte': 1, 'left_out': [], 'elsewhere': 0},
          'ctype': {'state': 'compared',
                    'lines': {'C': 'built in', 'sv_SE': 'utf8'},
                    'character_groups': [], 'byte_groups': [],
                    'euc': {'ascii_alone': [], 'character_groups': [],
                            'not_checked': []},
                    'utf8': {'names': []}},
          'charmaps': {'state': 'checked', 'checked': 1, 'by_table': 0,
                       'builtin': ['C']}}


# One `!!` of each kind as the page's data holds it (kind, data), with the
# title KINDS makes of it: every kind, so that a title no run of the suite
# reaches is still read here.
SAMPLES = {
    'same_commit': ({'old': 'glibc-2.34', 'new': 'glibc-2.34'},
                    'Nothing compared: glibc-2.34 and glibc-2.34 are the '
                    'same commit'),
    'same_tree_machines': ({'old': 'a', 'new': 'b', 'charmaps': True},
                           'Nothing compared: the two machines hold the same '
                           'locale sources'),
    'same_tree': ({'old': 'a', 'new': 'b'},
                  'Nothing compared: a and b are one source tree'),
    'direction_undetermined': ({'old': 'a', 'new': 'b', 'detail': 'd'},
                               'Which of a and b is the older one'),
    'signatures_unchecked': (
        {'refs': [{'ref': 'glibc-2.28', 'status': 'no-gpg'},
                  {'ref': 'glibc-2.34', 'status': 'no-gpg'}]},
        'Tag signatures of glibc-2.28, glibc-2.34 (gpg is not installed)'),
    'machine_falls_back_to_tags': (
        {'unread': [{'side': 'old', 'build': 'glibc-2.28-1.el8',
                     'why': 'w'}], 'tags': ['glibc-2.28', 'glibc-2.34']},
        "The old machine's build glibc-2.28-1.el8 could not be read; this run read the tags"),
    'sides_read_as_tags': (
        {'refs': ['glibc-2.28', 'glibc-2.34'], 'classes': ['tag', 'tag'],
         'ask': 'build'},
        "The distro's own locale files and patches (glibc-2.28 and "
        "glibc-2.34 are upstream tags)"),
    'code_not_compared': ({'step11': False},
                          "glibc's code that compiles and compares the rules"),
    'collation_version_unknown': (
        {'sides': ['abc']}, "Whether PostgreSQL warns about a collation's "
        "version (no glibc version for abc)"),
    'collation_version_same': (
        {'version': '2.28'},
        'PostgreSQL will not warn: both sides are glibc 2.28'),
    'machine_entries_skipped': (
        {'machine': 'm', 'entries': [{'entry': 'x', 'why': 'y'},
                                     {'entry': 'z', 'why': 'y'}]},
        "2 entries of m's files not read"),
    'machine_not_checked': (
        {}, "The machines' locale sources against the package they came "
        "from"),
    'build_charmaps_unchecked': (
        {'build': 'b', 'package': 'p', 'why': 'w'},
        'The character sets of b against its package'),
    'build_not_checked': (
        {'metadata': True, 'unlisted': []},
        "The builds' compiler, code patches and GPG signatures"),
    'added_not_at_old': (
        {'at': 'glibc-2.28', 'named': 'tag', 'locales': ['ab_CD', 'ef_GH']},
        'Whether 2 locales with no file at glibc-2.28 existed on the old '
        'system'),
    'added_rules_unknown': (
        {'old': 'a', 'new': 'b', 'locales': [{'name': 'x', 'why': 'w'},
                                             {'name': 'y', 'why': 'w'}]},
        'Sort rules of 2 locale files at b and not at a'),
    'c_utf8_no_source': (
        {'sides': ['glibc-2.28', 'glibc-2.34']},
        "C.UTF-8's sort rules (no source file at glibc-2.28 and "
        "glibc-2.34)"),
    'c_utf8_differs': ({}, "C.UTF-8's sort rules differ"),
    'rules_not_compared': (
        {'groups': [{'names': ['a', 'b'], 'why': 'w'},
                    {'names': ['c'], 'why': 'v'}]},
        'Sort rules of 3 locales not compared'),
    'names_untraced': (
        {'machine': 'm', 'names': [{'name': 'x', 'why': 'w'},
                                   {'name': 'y', 'why': 'w'}]},
        'Character set of 2 locale names measured on m'),
    'charmaps_not_run': (
        {'why': 'w'}, 'The character sets locales are built with, and the '
        'collating elements built out of transliterations'),
    'charmap_builds_unsettled': (
        {'builds': [{'build': 'x', 'charmap': 'UTF-8', 'why': 'w'},
                    {'build': 'y', 'charmap': 'UTF-8', 'why': 'w'}]},
        'What the character set does to 2 locale builds'),
    'charmap_distro_buildable': (
        {'locales': [{'source': 'x', 'charmap': 'ISO-8859-15'},
                     {'source': 'y', 'charmap': 'ISO-8859-15'}]},
        '2 locales a distro can build in a changed character set'),
    'charmap_search_not_run': (
        {'charmaps': [{'charmap': 'A', 'why': 'w'},
                      {'charmap': 'B', 'why': 'w'}]},
        'Locales a distro can build in 2 changed character sets'),
    'charmap_sources_missing': (
        {'entries': ['x', 'y'], 'basis': 'SUPPORTED'},
        'Character sets of 2 SUPPORTED entries whose source file is not on '
        'both sides'),
    'translit_unsettled': (
        {'builds': [{'build': 'x', 'charmap': 'UTF-8', 'why': 'w'},
                    {'build': 'y', 'charmap': 'UTF-8', 'why': 'w'}]},
        'Collating elements built out of transliterations, of 2 locale '
        'builds'),
    # Step 11's.
    'tag_names_no_release': (
        {'side': 'old', 'tag': 'abc'},
        'Whether the old machine runs the glibc of abc'),
    'version_names_no_release': (
        {'side': 'new', 'version': 'glibc 2.34.9000', 'tag': 'glibc-2.34'},
        'Whether glibc 2.34.9000, measured on the new machine, is the glibc '
        'of glibc-2.34'),
    'same_build': ({}, 'Two machines on the same glibc build, not an '
                   'upgrade'),
    'machines_order_undetermined': (
        {'version': 'glibc 2.34'},
        'Which machine is the older one (both run glibc 2.34)'),
    'tables_disagree': (
        {'names': ['a', 'b'], 'more': 3},
        '5 locales changed whose sort tables find no change: the machines '
        'compare with different code'),
    'tables_not_used': (
        {'code': 'open'},
        "No locale's pairs read from the sort tables: whether the machines "
        'compare with the same code is not known'),
    'tables_not_compared': (
        {'groups': [{'why': 'w', 'names': ['a'], 'more': 0},
                    {'why': 'v', 'names': ['b', 'c'], 'more': 1}]},
        'Sort tables of 4 locales not compared'),
    'partly_measured': (
        {'locales': [{'name': 'a', 'count': 2}, {'name': 'b', 'count': 1}]},
        '2 locales unchanged only as far as measured: some neighbours not '
        'measured at every level'),
    'measured_in_part': (
        {'groups': [{'names': ['a', 'b'], 'side': 'old', 'charmap': 'X',
                     'count': 4, 'examples': ['bytes 80']},
                    {'names': ['b'], 'side': 'new', 'charmap': 'Y',
                     'count': 1, 'examples': ['bytes 81']}]},
        '2 locales measured in part: their character set has sequences not '
        'measured'),
    'charmaps_not_checked': (
        {'side': 'new', 'named_by_bytes': False,
         'groups': [{'names': ['a', 'b'], 'why': 'w'},
                    {'names': ['c'], 'why': 'v'}]},
        'The character sets of 3 locales of the new machine'),
    'charmaps_machine_not_checked': (
        {'side': 'either', 'why': 'w', 'named_by_bytes': True,
         'tables_decide': True},
        'The character sets of either machine'),
    'glibc_refused': (
        {'locales': [{'name': 'a', 'side': 'old',
                      'categories': ['LC_COLLATE']},
                     {'name': 'a', 'side': 'new',
                      'categories': ['LC_CTYPE']},
                     {'name': 'b', 'side': 'both',
                      'categories': ['LC_COLLATE', 'LC_CTYPE']}],
         'postgres': pg_of('a', 'b')},
        '2 locales glibc refuses: a database that uses one does not open'),
    'not_measured': (
        {'locales': [{'name': 'a', 'reason': 'error', 'side': 'old',
                      'why': 'w'},
                     {'name': 'b', 'reason': 'different strings',
                      'side': 'both', 'why': 'v'}],
         'postgres': pg_of('a', 'b')},
        '2 locales that could not be measured'),
    'not_on_new_machine': (
        {'locales': ['a', 'b'], 'postgres': pg_of('a', 'b')},
        '2 locales not on the new machine: a database that uses one cannot '
        'use it there'),
    'closing': ({'state': 'tables'},
                'Whether the two machines compare strings with the same glibc '
                'code'),
    'control_failed': (
        {'side': 'new', 'names': ['C', 'POSIX']},
        'What was measured on the new machine: the control failed (C and '
        'POSIX did not measure as byte order)'),
    'control_not_checked': (
        {'absent': [{'name': 'C', 'side': 'old'}],
         'unmeasured': [{'name': 'POSIX', 'side': 'new', 'error': 'e'}]},
        'The control of the measurement on both machines: C and POSIX as '
        'byte order'),
    'money_earlier_format': (
        {'side': 'both'},
        'Decimals of money on both machines (a file of an earlier '
        'version)'),
    'money_changed': (
        {'locales': [{'name': 'a', 'old': 2, 'new': 3},
                     {'name': 'b', 'old': 0, 'new': 2}]},
        'Decimals of money change in 2 locales'),
    'money_not_checked': (
        {'locales': [{'name': 'a', 'side': 'old', 'why': 'w'},
                     {'name': 'a', 'side': 'new', 'why': 'v'}]},
        'Decimals of money of 1 locale'),
    'libc_earlier_format': (
        {'side': 'old'},
        'Which C library PostgreSQL runs on the old machine (a file of an '
        'earlier version)'),
    'glibc_replaced': (
        {'side': 'new'},
        'What the new machine runs now: its glibc was replaced while it '
        'was measured'),
    'libc_stale': (
        {'side': 'new', 'processes': 2},
        '2 PostgreSQL processes of the new machine still run the glibc '
        'replaced on disk'),
    'libc_other': (
        {'side': 'old', 'processes': 3},
        '3 PostgreSQL processes of the old machine run another C library '
        'than the one measured'),
    'libc_not_checked': (
        {'side': 'old', 'machine': ['m'],
         'named': [{'reason': 'could not be read', 'count': 1,
                    'processes': 2, 'looked_for': ['postgres']}],
         'unnamed': 0},
        'Which C library every PostgreSQL process of the old machine runs'),
    'libc_no_process': (
        {'side': 'new', 'looked_for': ['postgres', 'postmaster']},
        'Which C library PostgreSQL runs on the new machine: no process '
        'named postgres or postmaster found'),
    # Step 11's lines on upper(), lower() and ILIKE.
    'use_earlier_format': (
        {'side': 'old'},
        'upper(), lower() and ILIKE on the old machine (a file of an earlier '
        'version)'),
    'use_error_new': (
        {'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP', 'japanese']},
                    {'encoding': 'EUC-KR', 'names': ['ko_KR']}]},
        'upper(), lower() and ILIKE give an error on the new machine in 3 '
        'locales: its glibc cannot convert their encoding'),
    'use_error_both': (
        {'groups': [{'encoding': 'EUC-TW', 'names': ['zh_TW.euctw']}]},
        'upper(), lower() and ILIKE give an error on both machines in 1 '
        'locale, as before the upgrade'),
    'use_error_moved': (
        {'side': 'new', 'from': 'EUC-JP', 'to': 'BIG5', 'why': [],
         'groups': [{'encoding': 'BIG5', 'names': ['zh_TW']}]},
        'upper(), lower() and ILIKE give an error on the new machine in 1 '
        'locale whose encoding changed from EUC-JP to BIG5'),
    'use_error_any_db': (
        {'side': 'both', 'why': 'w',
         'groups': [{'encoding': 'TIS-620', 'names': ['th_TH', 'thai']}]},
        'upper(), lower() and ILIKE give an error on both machines in 2 '
        'locales that a database of any encoding may use'),
    'use_error_one_side': (
        {'side': 'new', 'reason': 'refused', 'why': [],
         'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP']}]},
        'upper(), lower() and ILIKE give an error on the new machine in 1 '
        'locale that glibc refused on the old machine'),
    'use_error_partial': (
        {'entries': [{'parts': [{'encoding': 'EUC-JP', 'alike': 'one side',
                                 'sides': [{'side': 'old', 'count': 4726}]}],
                      'unknown_on': ['new'], 'names': ['ja_JP']}]},
        'upper(), lower() and ILIKE give an error on part of the text in 1 '
        'locale'),
    'use_wrong_result': (
        {'entries': [{'parts': [{'encoding': 'GB2312', 'alike': 'same',
                                 'sides': [{'side': 'old', 'count': 38},
                                           {'side': 'new', 'count': 38}]}],
                      'lower': [{'side': 'both', 'count': 12}],
                      'names': ['zh_CN', 'zh_SG']}]},
        'upper(), lower() and ILIKE give a wrong result on part of the text '
        'in 2 locales'),
    'use_back_changed': (
        {'entries': [{'encoding': 'EUC-KR', 'count': 2,
                      'names': ['ko_KR']}]},
        'upper(), lower() and ILIKE give another result on part of the text '
        'in 1 locale'),
    'use_partial_unknown': (
        {'places': [{'side': 'new', 'groups': [
            {'encoding': 'EUC-JP', 'names': ['ja_JP']}]}]},
        'Whether upper(), lower() and ILIKE give an error on part of the '
        'text in 1 locale (a file of an earlier version)'),
    'use_back_not_checked': (
        {'side': 'both', 'utf8': 1,
         'encodings': [{'encoding': 'EUC-JP', 'count': 2},
                       {'encoding': 'UTF-8', 'count': 1}]},
        "Whether the result of upper(), lower() and ILIKE converts back to "
        "the database's bytes in 3 locales (a file of an earlier version)"),
    'use_not_checked': (
        {'reasons': [{'why': 'w', 'groups': [
            {'encoding': 'EUC-JP', 'names': ['ja_JP']}]}]},
        'upper(), lower() and ILIKE in 1 locale'),
    # Step 11's lines on the character rules and on a database of another
    # encoding.
    'ctype_earlier_format': (
        {'side': 'new'},
        'Character rules (LC_CTYPE) on the new machine (a file of an '
        'earlier version)'),
    'ctype_characters_changed': (
        {'locales': 486, 'names': [], 'count': 6525, 'classified': [
            {'character': 'U+0282', 'change': 'gains the capital'}],
         'label': 'LC_CTYPE_group_1', 'who': 'the 486 locale(s)'},
        'Character rules (LC_CTYPE) change for 6525 characters in 486 '
        'locales that a UTF8 database can use'),
    'ctype_bytes_changed': (
        {'locales': 2, 'names': ['tr_TR', 'tr_TR.iso88599'],
         'bytes': [{'byte': 'FD', 'change': 'letter -> punctuation'}],
         'label': 'LC_CTYPE_group_2', 'who': '2 locale(s): tr_TR'},
        'Character rules (LC_CTYPE) change for 1 byte in 2 locales'),
    'ctype_not_checked': (
        {'locales': [{'name': 'a', 'side': 'old', 'why': 'w'},
                     {'name': 'a', 'side': 'new', 'why': 'v'}]},
        'Character rules (LC_CTYPE) in 1 locale'),
    'euc_sequences_changed': (
        {'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP', 'japanese']}], 'sequences': [
            {'bytes': 'A1 C1', 'old': 'U+301C', 'new': 'U+FF5E'}],
         'label': 'LC_CTYPE_group_3', 'who': '2 locale(s) (EUC-JP)'},
        'In an EUC database glibc converts 1 byte sequence to another '
        'character in 2 locales'),
    'euc_characters_changed': (
        {'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP', 'japanese']}],
         'count': 3, 'classified': [],
         'label': 'LC_CTYPE_group_4', 'who': '2 locale(s) (EUC-JP)'},
        'Character rules (LC_CTYPE) in an EUC database change for 3 '
        'characters in 2 locales'),
    'euc_same': (
        {'other': False, 'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP', 'japanese']}]},
        'Character rules (LC_CTYPE) in an EUC database in 2 locales: the '
        'same for the text glibc converts on both machines'),
    'euc_ascii_same': (
        {'side': 'new', 'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP', 'japanese']}]},
        "Character rules (LC_CTYPE) in an EUC database in 2 locales: only "
        "ASCII compared, as the new machine's glibc cannot convert their "
        "encoding"),
    'euc_not_checked': (
        {'reasons': [{'why': 'W', 'side': 'both', 'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP', 'japanese']}]}]},
        'Character rules (LC_CTYPE) in an EUC database in 2 locales'),
    'utf8_changed': (
        {'locales': 3, 'sequences': [
            {'bytes': 'EF BF BD', 'old': 'U+FFFD', 'new': 'U+0041'},
            {'bytes': 'C2 80', 'old': 'U+0080', 'new': 'U+0041'}],
         'label': 'LC_CTYPE_group_5', 'who': '3 locale(s) of UTF-8'},
        'In a UTF8 database glibc converts 2 byte sequences to another '
        'character in 3 locales'),
    'utf8_one_side': (
        {'side': 'old', 'why': [], 'locales': 1, 'sequences': [
            {'bytes': 'C2 80', 'old': 'U+0080', 'new': 'U+0041'}],
         'label': 'LC_CTYPE_group_6', 'who': '1 locale(s) of UTF-8'},
        'In a UTF8 database, whether 1 byte sequence glibc reads as another '
        'character on the old machine changed, in 1 locale'),
    'other_encoding': (
        {'groups': [{'encoding': 'TIS-620', 'names': ['th_TH', 'thai']}],
         'same': ['th_TH'], 'told': True,
         'unknown': [{'side': 'old', 'groups': [
             {'encoding': 'TIS-620', 'names': ['thai']}]}],
         'errors': [{'encoding': 'TIS-620', 'alike': 'within', 'sides': [
             {'side': 'old', 'count': 0}, {'side': 'new', 'count': 2}]}],
         'whole': [], 'other': [{'encoding': 'TIS-620', 'count': 1}]},
        '2 locales whose encoding PostgreSQL does not know, in a database '
        'of another encoding'),
}


# Step 11's `!!` of the run in a folder, as warnings_rows records them,
# each as run_store.write_step11 takes it: {folder: [(kind, data)]}.
_STEP11_WARNINGS = {}


# SAMPLES' `!!` that names locales whose verdicts it is drawn from, as a run
# of step11_files gives it: of sv_SE, the one locale it holds besides C; and
# the one on the build of STEP0_ODD.
OF_A_RUN = {'tag_names_no_release': {'side': 'old', 'tag': 'glibc-2.28.9000'},
            'other_encoding': {
    'groups': [{'encoding': 'TIS-620', 'names': ['sv_SE']}], 'same': [],
    'told': False, 'unknown': [], 'errors': [], 'whole': [], 'other': []}}


def warnings_rows(d, step, kinds):
    """The `!!` step 11 writes into the run's database with its verdicts
    (step11_stored writes them), for the run in D: one of each of KINDS,
    its data SAMPLES' or OF_A_RUN's, and, where
    step11_files recorded the checks of D, each `!!` they print
    (report_data._check_bangs: CHECKS' POSIX, in neither machine's file)
    of a kind not among KINDS, as step 11 writes it whenever its checks
    are so; each one's data less what is drawn (report_data.stored11), its
    reasons as texts. The others such a run always gives, and the order step
    11 prints them in, _harness.step11_whole. The `!!` of steps 0, 1 and 2 are
    recorded by step0_rows, step1_rows and step2_warnings."""
    if step in (0, 1, 2):
        recorder = ('step0_rows', 'step1_rows', 'step2_warnings')[step]
        raise AssertionError(f"step {step}'s `!!` are recorded by {recorder}")
    recs = [(k, OF_A_RUN.get(k, SAMPLES[k][0])) for k in kinds]
    if step == 11 and d in _STEP11_CHECKS:
        recs += [(k, data) for k, data in rd._check_bangs(
            _STEP11_CHECKS[d]) if k not in kinds]
    _STEP11_WARNINGS[d] = [(k, rd.stored11(k, data)) for k, data in recs]


# Step 1's `!!` of the run in a folder, as step1_rows records them:
# {folder: (rows, versions)}.
_STEP1_ROWS = {}

# The `!!` step 1 gives on every run (code_not_compared), which report_data
# holds to no other part of the report. What else a run calls for, step1_given
# adds.
STEP1_EVERY_RUN = [('code_not_compared', {})]


# Step 1's `!!` in the order it prints them, and step 2's.
STEP1_PRINTS = ('same_commit', 'same_tree_machines', 'same_tree',
                'direction_undetermined', 'signatures_unchecked',
                'machine_entries_skipped', 'machine_not_checked',
                'build_charmaps_unchecked', 'build_not_checked',
                'collation_version_unknown', 'collation_version_same',
                'sides_read_as_tags', 'code_not_compared')
STEP2_PRINTS = ('same_commit', 'same_tree_machines', 'same_tree',
                'direction_undetermined', 'added_not_at_old',
                'added_rules_unknown', 'rules_not_compared',
                'c_utf8_no_source', 'c_utf8_differs', 'names_untraced',
                'charmaps_not_run', 'charmap_builds_unsettled',
                'charmap_distro_buildable', 'charmap_search_not_run',
                'translit_unsettled', 'charmap_sources_missing')


def with_those(rows, prints, called):
    """ROWS, the `!!` a test records, [(kind, stored)], and each of CALLED it
    leaves out, in the order PRINTS, the step's."""
    have = {k for k, _ in rows}
    return sorted([*rows, *((k, s) for k, s in called if k not in have)],
                  key=lambda row: [*prints, row[0]].index(row[0]))


def order_given(a, machines):
    """The order check's `!!` a run of A's order words (args()) gives, each
    kind with what step 1 keeps of it."""
    order, nothing, *_ = a.order_words.split()
    tree = 'same_tree_machines' if machines else 'same_tree'
    return ([({'commit': 'same_commit', 'tree': tree}[nothing], {})]
            if nothing != 'none' else []) + (
        [('direction_undetermined', {'detail': 'no tag holds both'})]
        if order == 'undetermined' else [])


def step1_given(a, versions, machines=False, c=None):
    """The `!!` step 1 gives in the run A (args()) with
    the glibc VERSIONS of its two sides, MACHINES whether their machines' rows
    are written, and what C, a report's compared, holds of its tags and
    rebuilt builds."""
    classes = a.order_words.split()[2:4]
    es = c['builds'].get('entries', []) if c else []
    out = order_given(a, machines)
    if c and any(t['status'] != 'good' for t in c['tags']):
        out.append(('signatures_unchecked', {}))
    if machines:
        out.append(('machine_not_checked', {}))
    out += [('build_charmaps_unchecked', {'build': e['build']})
            for e in es for _ in e['charmaps_unchecked']]
    if es:
        out.append(('build_not_checked', {}))
    if None in versions:
        out.append(('collation_version_unknown', {}))
    elif versions[0] == versions[1]:
        out.append(('collation_version_same', {}))
    if classes != ['build', 'build']:
        out.append(('sides_read_as_tags', {}))
    return out + STEP1_EVERY_RUN


def step2_given(a, rules, charmaps, machines=False):
    """The `!!` step 2 gives of the run A (args()) whose rules are RULES and
    whose character set check is CHARMAPS (run_store.Charmaps), but those a
    test records itself (added_rules_unknown and names_untraced)."""
    if a.order_words.split()[1] != 'none':
        return [(k, {}) for k, _ in order_given(a, machines)]
    out = [(k, {}) for k, _ in order_given(a, machines)]
    old, new = (c != 'build' for c in a.order_words.split()[2:4])
    if old and any(r.trees == 'new' for n, r in rules.items() if n != 'C'):
        out.append(('added_not_at_old', {}))
    if any(r.state == 'not compared' and r.trees in ('both', 'neither')
           for r in rules.values()):
        out.append(('rules_not_compared', {}))
    c = rules.get('C')
    there = c.trees if c else 'neither'
    if (old and there not in ('both', 'old')) or (
            new and there not in ('both', 'new')):
        out.append(('c_utf8_no_source', {}))
    elif c and c.state == 'differs':
        out.append(('c_utf8_differs', {}))
    parts = charmaps.builds
    return out + [(k, {}) for k, yes in (
        ('charmaps_not_run', charmaps.check['state'] == 'not run'),
        ('charmap_builds_unsettled', parts['unsettled']),
        ('charmap_distro_buildable', parts['distro']),
        ('charmap_search_not_run', charmaps.unsearched),
        ('translit_unsettled', parts['translit unsettled']),
        ('charmap_sources_missing', charmaps.check['not_compared'])) if yes]


def step1_rows(d, rows, versions=None):
    """Step 1's `!!` of the run in the folder D, which run_db writes into
    each database it creates for D from now on, right after the order
    words, which write each side's class here
    (glibc_locale_data.step1_items refuses a `!!` written before each
    side's class), through run_store.write_warning as the sides write them
    (glibc_locale_data.step1_warn): ROWS, [(kind, stored)] in their
    order, STORED only the keys STEP1_KINDS names for the kind (the rest
    of each one's data and its text are drawn from the database); and
    VERSIONS, {side: glibc version}, the tag_version rows a
    collation_version `!!` is drawn from, or None, those the sides' names
    say. run_db writes with ROWS those such a run always gives
    (step1_given). TheSummaryPage.fresh() forgets them with the folder's
    files."""
    _STEP1_ROWS[d] = ([(k, dict(s)) for k, s in rows], versions)


# What step 0 read of each side of the run in a folder, as step0_rows
# records it: {folder: facts}.
_STEP0_ROWS = {}
_LATEST_ROWS = {}


def latest_rows(d, rows):
    """What latest-elN resolved in the run of the folder D, {N: (folder,
    date as the metadata gives it or None)}, which run_db writes into each
    database it creates for D from now on (run_store.write_latest, as
    audit.sh's `latest` writes it); its lines are drawn from them and the
    run's sides (glibc_locale_data.latest_draw)."""
    _LATEST_ROWS[d] = dict(rows)


def step0_rows(d, facts):
    """What step 0 read of each machine's file in the run of the folder
    D, which run_db writes into each database it creates for D from now on
    (run_store.write_step0, as audit.sh's `machines` writes it): FACTS
    [(the side as given, the build its file names, why that build cannot
    be read or None)] for the old side and the new, from which its note
    and its `!!` are drawn (glibc_locale_data.step0_draw).
    TheSummaryPage.fresh() forgets them with the folder's files."""
    _STEP0_ROWS[d] = [tuple(f) for f in facts]


# Step 0 on two machines whose builds it reads, given as their tags: its
# note printed, no `!!`.
STEP0_READ = [('glibc-2.28', 'glibc-2.28-251.el8_10.40', None),
              ('glibc-2.34', 'glibc-2.34-275.el9_8', None)]
# The same with an old build whose name gives no release of glibc, which step
# 11 says in a `!!` (tag_names_no_release).
STEP0_ODD = [('glibc-2.28', 'glibc-2.28.9000-251.el8', None),
             ('glibc-2.34', 'glibc-2.34-275.el9_8', None)]
# The same with the old machine's file holding no locale sources: both
# sides read their tags, and one `!!` says so.
STEP0_FELL = [('glibc-2.28', 'glibc-2.28-251.el8_10.40',
               'it holds no locale sources, because one'),
              ('glibc-2.34', 'glibc-2.34-275.el9_8', None)]


ON_MACHINES = dict(route='builds', old_node='/a', new_node='/b',
                   order_words='forward none build build builds',
                   step11=True)


def args(d, **over):
    a = dict(out_dir=d, pair=PAIR, old='glibc-2.28', new='glibc-2.34',
             route='tags', order_words='forward none tag tag tags',
             old_node='', new_node='', tag_side='', step11=False,
             old_asked='', new_asked='')
    a.update(over)
    return SimpleNamespace(**a)


def pair_of(old, new):
    """PAIR, which every file this module writes is named with, set to the
    name audit.sh gives OLD -> NEW (pair_slug) for as long as the block
    runs: report_data draws the pair's name from the sides the run
    stored, so a run of two builds is read from files named for them."""
    import glibc_locale_data as g
    return mock.patch.object(sys.modules[__name__], 'PAIR',
                             g.pair_slug(old, new))


def run_db(a, c=None):
    """The run's facts A gives (args()), written through run_store as
    audit.sh and the sides write them into A's folder; the path of the
    database. What
    the database does not store (the route, the pair's word, the side that
    is a tag, whether step 11 ran, the pair's name) report_data draws from
    what it does, and it must be what A asked for: a test that asks for
    what no run can be is refused here, never run on something else.
    Then what step 0 read, recorded for the folder (step0_rows), the glibc
    version of each side that is no build, and step 1's `!!` recorded for it
    (step1_rows), after the order words, with those such a run always gives:
    C, a report's compared, is what compared_stored writes of the sides after
    this, its versions among it."""
    order, nothing, old_class, new_class, _ = a.order_words.split()
    db = os.path.join(a.out_dir, f'run.{a.pair}.sqlite')
    for p in (db, db + '-journal'):
        if os.path.lexists(p):
            os.remove(p)
    rs.create(db)
    rs.write_run(db, a.old, a.new, os.fsencode(a.out_dir),
                 (os.fsencode(a.old_node), os.fsencode(a.new_node))
                 if a.old_node or a.new_node else None,
                 (a.old_asked, a.new_asked)
                 if a.old_asked or a.new_asked else None)
    if a.out_dir in _STEP0_ROWS:
        rs.write_step0(db, _STEP0_ROWS[a.out_dir])
    if a.out_dir in _LATEST_ROWS:
        rs.write_latest(db, _LATEST_ROWS[a.out_dir])
    rs.write_order(db, order, nothing, old_class, new_class)
    machines = step1_stored(db, a, c)
    step2_stored(db, a, machines, c)
    drawn = vars(rd.run_args(db))
    if drawn != vars(a):
        raise AssertionError(f'the run stored draws {drawn!r}, the test '
                             f'asked for {vars(a)!r}')
    return db


def step1_stored(db, a, c=None):
    """What step 1 of the run A (args()) writes into the database DB once its
    order words are there: the glibc version of each side that is no build and
    its `!!` (step1_rows, step1_given), C as run_db takes it. Whether it has
    the machines' rows, which step2_stored or compared_stored write."""
    import glibc_locale_data as g
    rows, versions = _STEP1_ROWS.get(a.out_dir, ([], None))
    if versions is None:
        versions = {n: m and m[1] for n in (a.old, a.new)
                    if not g.is_build_name(n)
                    for m in [re.fullmatch(r'glibc-(\d+\.\d+)', n)]}
    if c is None:
        rs.write_tag_versions(db, versions)
        both = [g.build_name(n)[0] if g.is_build_name(n) else versions[n]
                for n in (a.old, a.new)]
    else:
        both = compared_versions(c, (a.old, a.new))
    machines = bool(c and c['machines']
                    or _STEP2_NAMES.get(a.out_dir, (None,) * 3)[2])
    for kind, stored in with_those(rows, STEP1_PRINTS, step1_given(
            a, both, machines, c)):
        rs.write_warning(db, 1, kind, stored)
    return machines


# Step 11's verdicts of the run in a folder, as step11_files records them:
# {folder: {name: (verdict, basis)}}, or None for none written.
_STEP11 = {}
# Its checks, as compare prints them (CHECKS), and what its SQL files test
# (SQL_FACTS), or None where it was not asked for them, where step11_files
# recorded them: {folder: checks}, {folder: a function that gives it, or None}.
_STEP11_CHECKS, _STEP11_SQL = {}, {}
# Each machine of step 11's measurements, its glibc version and its build, the
# name COUNTS has.
STEP11_MACHINES = (('glibc 2.28', 'glibc-2.28-251.el8'),
                   ('glibc 2.34', 'glibc-2.34-100.el9'))


def step11_stored(db, d, measured, measurements, c=None):
    """What step 11 of the run in the folder D wrote into the database DB
    (run_store.write_step11), before step 2's names not traced: the
    verdicts step11_files recorded, the groups of FINDINGS, the checks
    of the folder (step11_checks_of), what its SQL files test and the `!!`
    warnings_rows recorded for it, with those such a run always gives
    (_harness.step11_whole), and, where step 2 measured names
    (MEASURED, step2_names), one for each of the others that goes with the
    machine it was measured on (measured_verdicts); nothing where a test
    recorded None for the folder. Each machine's build is STEP11_MACHINES', or
    the word C, a report's compared, gives it."""
    v = _STEP11.get(d, ())
    if v is None:
        return
    if measured is not None:
        # Each name step 2 measured has a verdict: those step11_files
        # recorded, the others' from the machines they were measured on.
        v = {**measured_verdicts(measured[0]), **dict(v)}
    facts = _STEP11_SQL.get(d)
    machines = STEP11_MACHINES
    if c and c['machines']:
        machines = [(v, m['word'])
                    for (v, _), m in zip(machines, c['machines'])]
    _harness.write_step11(db, [(*x, sha) for x, sha in zip(
                              machines, measurements
                              or ('a' * 64, 'b' * 64))], v,
                          groups_written(FINDINGS['groups']),
                          step11_checks_of(d, v),
                          _STEP11_WARNINGS.get(d, ()),
                          {n: cs for n, cs in CODESETS.items() if n in v},
                          sql=facts and facts())


# The encodings of the old machine a run of step11_files holds that are not
# UTF-8.
CODESETS = {'en_US@ampm': 'ISO-8859-1'}


def groups_written(groups):
    """GROUPS, as report_data.step11_findings draws them, as step 11 writes
    them (locale_order.stored_groups): without what drawn_groups gives back,
    the names PostgreSQL gives their locales, the heading each is printed
    under and whether it names a string by its bytes, which are drawn; what
    moved as its runs alone, each tested against U+0061; why the sort tables
    of one were not read stays a text."""
    import locale_order
    return locale_order.stored_groups([dict(
        g, findings=[dict(x, against=[['U+0061', '<']] * len(x['runs']))
                     if x['kind'] == 'moved' else x for x in g['findings']],
        locales={n: {'codeset': e['codeset']}
                 for n, e in g['locales'].items()}) for g in groups], [])


def step11_checks_of(d, verdicts):
    """The checks of the run in the folder D, as the run's
    database holds them (locale_order.stored_checks): those step11_files
    recorded, or, where it recorded none, those of
    a run whose VERDICTS are all a test writes (_harness.bare_checks)."""
    import locale_order
    got = _STEP11_CHECKS.get(d)
    if got is None:
        return _harness.bare_checks(verdicts)
    out = locale_order.stored_checks(copy.deepcopy(got))
    # The line of a locale a `!!` of the run says is of an encoding PostgreSQL
    # does not know is drawn from it.
    for kind, data in _STEP11_WARNINGS.get(d, ()):
        for n in (data['groups'][0]['names'] if kind == 'other_encoding'
                  else ()):
            out['lines'][n] = (out['lines'][n][0], None)
    # A locale on both machines step 2 measured besides those of CHECKS,
    # given the lines a locale step 11 compared and found alike is given:
    # its character rules alike in UTF-8 (drawn for C, POSIX and a locale
    # glibc refuses), and one byte a character in PostgreSQL.
    if out['lines']:
        for name, (v, _) in verdicts.items():
            if v not in ('only old', 'only new') and name not in out['lines']:
                out['lines'][name] = (
                    None if v == 'refused' or name in ('C', 'POSIX')
                    else 'utf8', 'one byte')
    return out


def measured_verdicts(names):
    """{name: (verdict, basis)} for NAMES (old, new), the names measured
    on each machine: a name on one machine only that, C and POSIX on
    both built in, any other name on both unchanged by its sort table."""
    old, new = map(set, names)
    out = {}
    for n in old | new:
        out[n] = (('only old', '-') if n not in new else
                  ('only new', '-') if n not in old else
                  ('firm', 'built in') if n in ('C', 'POSIX') else
                  ('firm', 'sort table'))
    return out


def measured_stored(db, names, untraced):
    """NAMES and UNTRACED (run_store.write_traced's) written into DB as
    step 11 and step 2 write them: step 11's verdicts of the names first
    (measured_verdicts), then step 2's names not traced."""
    v = measured_verdicts(names)
    rs.write_step11(db, [('o', None, 'a' * 64), ('n', None, 'b' * 64)], v,
                    _harness.codesets_of(v), [], _harness.bare_checks(v), [],
                    'utf-8', [], [], None)
    rs.write_traced(db, names, untraced)


def step2_stored(db, a, machines, c=None):
    """What step 2 of the run in the folder D wrote, recorded by
    step2_rows, step2_names and charmap_rows, written into the database
    DB, as step 2 writes it, with the machines' rows its rules by name
    read, for the sides of A (args()), where step2_names gives their
    measurements, and the `!!` such a run always gives (step2_given, MACHINES
    whether their rows are written), where step 2 got to its notes; each
    machine named as C, a report's compared, names it."""
    d, sides = a.out_dir, (a.old, a.new)
    aliases, measured, measurements = _STEP2_NAMES.get(d, (None, None, None))
    if measurements is not None:
        names = list(dict.fromkeys(sides))
        rs.write_machines(db, {n: (1, 0, None) for n in names})
    if aliases is not None:
        rs.write_aliases(db, aliases)
    if d in _STEP11 or measured is not None:
        step11_stored(db, d, measured, measurements, c)
    if measured is not None:
        rs.write_traced(db, *measured)
    rules, notes = _STEP2_ROWS.get(d, ({}, None))
    if rules:
        write_rules(db, rules)
    if notes is not None:
        rs.write_rules_notes(db, *notes)
    if d in _STEP2_CHARMAPS:
        rs.write_charmaps(db, _STEP2_CHARMAPS[d])
    if d in _BUILD_ROWS:
        rs.write_builds(db, _BUILD_ROWS[d])
    bangs = _STEP2_WARNINGS.get(d, [])
    if notes is not None and d in _STEP2_CHARMAPS:
        bangs = with_those(bangs, STEP2_PRINTS, step2_given(
            a, rs.rules(db)[0], _STEP2_CHARMAPS[d], machines))
    for kind, stored in bangs:
        rs.write_warning(db, 2, kind, stored)


def compared_stored(a, c):
    """The run's facts A gives (run_db), and what the sides of such a run
    write of 'What was compared', from C, a report's compared: each
    build's commit (its 12 hex, then 0), the tags, the machines, the
    rebuilt builds and the version of each side that is not a build;
    through run_store, as compared_sides writes them; and each machine's
    measurement as step 11 writes it (measured), where the run has none. The
    path of the database."""
    import glibc_locale_data as g
    db = run_db(a, c)
    es = c['builds'].get('entries', [])
    rs.write_builds(db, [(e['build'], e['commit'] + '0' * 28)
                         for e in c['machines'] + es])
    rs.write_tags(db, [(t['commit'], t['status'], t['detail'])
                       for t in c['tags']])
    if c['machines'] and not rs.compared(db).machines:
        rs.write_machines(db, {m['build']: (
            m['locales'], m['charmaps'].get('count'),
            m['charmaps'].get('why')) for m in c['machines']})
    if c['machines'] and rs.step11(db) is None:
        measured(db, [(m['word'], m['measurement_sha256'])
                      for m in c['machines']])
    if es:
        rs.write_rebuilt(db, {e['build']: (
            e['patches']['applied'], e['patches']['of'],
            [(f['package'], f['url'], f['sha256'], f['listed'])
             for f in e['files']],
            e['checked'][1:] + [
                f"!! charmaps NOT checked against {u['package']}: "
                f"{u['why']}" for u in e['charmaps_unchecked']])
            for e in es})
    rs.write_tag_versions(db, {
        n: x for n, x in zip((a.old, a.new),
                             compared_versions(c, (a.old, a.new)))
        if not g.is_build_name(n)})
    return db


def compared_versions(c, sides):
    """The glibc version of each of SIDES (old, new) that C, a report's
    compared, gives; where it names those not known, the other's is its
    name's."""
    v = c['collation_version']
    if v['state'] == 'unknown':
        return tuple(None if n in v['sides'] else n[len('glibc-'):]
                     for n in sides)
    return ((v['version'],) * 2 if v['state'] == 'same'
            else (v['old'], v['new']))


class _Folder(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='report_data_')
        self.addCleanup(shutil.rmtree, self.d, True)

    def written(self, c=None, **over):
        """The data the page of the run in the folder is drawn from (read),
        with what the sides wrote of 'What was compared' where C, a report's
        compared, gives it."""
        a = args(self.d, **over)
        return rd.read(compared_stored(a, c) if c else run_db(a))


class EveryFileWritten(_Folder):
    """The files of a run of each kind, read back as data."""

    def test_tags_without_machines(self):
        step2_files(self.d)
        r = self.written()
        self.assertEqual(r['step2']['listed'], {
            'state': 'reported', 'compared': ['or_IN'],
            'not_compared': []})
        self.assertEqual(r['step2']['removed']['rows'], [
            {'name': 'en_US@ampm', 'how': 'deleted', 'to': '-'},
            {'name': 'xx', 'how': 'renamed', 'to': 'yy'}])
        self.assertEqual(r['step2']['removed']['source'], 'tags')
        self.assertEqual(r['step2']['rules_characters']['rows'],
                         [['or_IN', 'differs', 'yes', 'U+0000 U+0001']])
        self.assertEqual(r['step11'], {
            'state': 'not run', 'why': "no machines' files",
            'not_done': list(rd.STEP11_NOT_DONE)})
        self.assertEqual(r['run']['machines']['state'], 'not given')
        self.assertEqual(r['step2']['character_sets']['state'],
                         'reported')
        self.assertEqual(r['compared']['state'], 'not reported')
        self.assertEqual(r['step2']['transliteration'], {
            'state': 'reported', 'line': 'none', 'listed': [],
            'unsettled': [], 'skipped': [], 'text': {
                'line': 'Transliteration (LC_CTYPE): no compared locale '
                        'build builds a collating element out of a '
                        'transliteration.'}})
        self.assertEqual(r['step2']['rules']['totals'], {
            'names': 13, 'same': 10, 'differ': 1, 'not_compared': 2})
        self.assertEqual(r['warnings']['step11'], {
            'state': 'not run', 'why': "no machines' files"})
        self.assertEqual(r['warnings']['step0']['state'], 'not run')
        self.assertEqual([i['kind'] for i in r['warnings']['step1']['items']],
                         ['sides_read_as_tags', 'code_not_compared'])
        # Step 2 got to the end of its `!!` (its notes): neither side has C.
        self.assertEqual([i['kind'] for i in r['warnings']['step2']['items']],
                         ['c_utf8_no_source'])

    def test_machines(self):
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        r = self.written(route='builds', old_node='/m/old', new_node='/m/new',
                         order_words='forward none build build builds',
                         step11=True)
        s11 = r['step11']
        self.assertEqual(s11['state'], 'reported')
        self.assertEqual(s11['verdicts']['sv_SE'],
                         {'verdict': 'changed', 'words': 'the order changes'})
        self.assertEqual(len(s11['characters']['rows']), 3)
        self.assertEqual(s11['sql'], {
            'state': 'reported',
            'files': [{'encoding': 'LATIN1',
                       'file': f'measured_order_confirm.{PAIR}.LATIN1.sql',
                       'tests': 2}],
            'not_checked': []})
        self.assertEqual(s11['rules_beside']['state'], 'set beside')
        self.assertEqual(s11['counts'], {'state': 'reported', **COUNTS})
        self.assertEqual(s11['findings'], FINDINGS)
        self.assertEqual(r['step2']['rules_by_name']['locales'], {
            'state': 'reported', 'by_name': {
                'C': {'key': 'none', 'rules': 'built in',
                      'why': 'built into glibc, no locale file',
                      'charmap': '-', 'source': 'none'},
                'sv_SE': {'key': 'sv_SE', 'rules': 'differs', 'why': '',
                          'charmap': '-', 'source': 'sv_SE'}}})
        self.assertEqual(r['step2']['removed']['source'], 'machine sources')
        self.assertEqual(r['run']['machines'],
                         {'state': 'given', 'old': '/m/old', 'new': '/m/new'})

    def test_each_state_of_the_character_set_check(self):
        """Step 2's character set check, run or not run, kept with its
        reason where it has one; 'compared' has none (one commit and one
        tree, which have none either, are test_nothing_compared's)."""
        for cm, want, bangs in (
                ({'state': 'not run', 'why': 'SUPPORTED does not exist'},
                 {'state': 'not run', 'why': 'SUPPORTED does not exist'},
                 [('charmaps_not_run', {})]),
                ({'state': 'compared', 'why': None}, {'state': 'compared'},
                 [])):
            with self.subTest(cm=cm):
                step2_files(self.d, charmaps=cm)
                step2_warnings(self.d, bangs)
                self.assertEqual(
                    self.written()['step2']['rules_by_name']['charmaps'], want)

    def test_nothing_compared(self):
        """One commit or one tree: step 2's lists are 'not compared' with
        its own words, never an empty list read as nothing found; and step
        11's rules are not set beside, with why."""
        for nothing in ('commit', 'tree'):
            with self.subTest(nothing=nothing):
                what = nothing_files(self.d, nothing)
                step11_files(self.d)
                r = self.written(order_words=f'same {nothing} tag tag tags',
                                 old_node='/a', new_node='/b', step11=True)
                for part in ('listed', 'rules_characters'):
                    self.assertEqual(r['step2'][part],
                                     {'state': 'not compared', 'why': what})
                self.assertEqual(r['step11']['rules_beside'], {
                    'state': 'not set beside',
                    'why': 'step 2 compared nothing, ' + what})

    def test_step_11_wrote_nothing_in_the_database(self):
        """Step 11 run (the machines' files given)
        and no verdict in the run's database: not reported, naming the
        database, never a step 11 of no locale."""
        step2_files(self.d)
        step11_files(self.d)
        _STEP11[self.d] = None
        self.addCleanup(_STEP11.pop, self.d, None)
        s11 = self.written(old_node='/a', new_node='/b', step11=True)['step11']
        self.assertEqual(s11, {'state': 'not reported',
                               'why': 'step 11 wrote nothing in '
                                      f'run.{PAIR}.sqlite'})

    def test_step_11s_verdicts_that_cannot_be_read(self):
        """An error naming step 11's verdicts, never 'not reported'."""
        import sqlite3
        step2_files(self.d)
        step11_files(self.d)
        a = args(self.d, old_node='/a', new_node='/b', step11=True)
        c = sqlite3.connect(run_db(a))
        c.execute('DROP TABLE verdict')
        c.commit()
        c.close()
        with self.assertRaisesRegex(rd.ReportError,
                                    "^step 11's verdicts: .*cannot read: no "
                                    'such table: verdict'):
            rd.build(a)

    def test_rules_not_set_beside_on_the_tags(self):
        """Step 2 compared the tags (a machine's file without sources):
        no rule is beside step 11's verdicts, and why."""
        step2_files(self.d)
        step11_files(self.d)
        r = self.written(old_node='/a', new_node='/b', step11=True)
        self.assertEqual(r['step11']['rules_beside'], {
            'state': 'not set beside',
            'why': "step 2 compared the tags glibc-2.28 and glibc-2.34, not "
                   "the machines' own locale sources"})

    def test_a_machine_path_that_is_not_utf8(self):
        """A Latin-1 file name on a Linux machine: written escaped, and
        the run goes on."""
        step2_files(self.d)
        step11_files(self.d)
        old = os.fsdecode(b'/home/dba/caf\xe9/rhel8.tar.gz')
        r = self.written(old_node=old, new_node='/b', step11=True)
        self.assertEqual(r['run']['machines']['old'],
                         '/home/dba/caf\\xe9/rhel8.tar.gz')

    def test_where_removed_comes_from(self):
        """Each of the summary's Removed sources, from the route."""
        for over, want in (
                (dict(route='builds',
                      order_words='forward none build build builds'),
                 'build packages'),
                (dict(route='sides', tag_side='old',
                      order_words='forward none tag build sides'),
                 'old side is a tag'),
                (dict(route='sides', tag_side='new',
                      order_words='forward none build tag sides'),
                 'new side is a tag'),
                (dict(old_node='/a', new_node='/b', step11=True),
                 "tags, because of a machine's file")):
            with self.subTest(over=over):
                step2_files(self.d)
                if over.get('step11'):
                    step11_files(self.d)
                r = self.written(**over)
                self.assertEqual(r['step2']['removed']['source'], want)


class Warnings(_Folder):
    """The `!!` of step 11, each drawn from its rows of the run's database
    (warnings_rows), with its list and its title; every kind's (SAMPLES),
    which no one run gives, through warning_item (every_kind), which
    report_data reads each one with. Step 0's are drawn from its rows of
    the run's database (step0_rows), and step 1's and step 2's are rows of
    it (StepOnesWarningsStored, step2_warnings)."""

    @staticmethod
    def every_kind():
        """One `!!` of every kind (SAMPLES), its text '!! KIND', each the
        item warning_item reads it as."""
        return [rd.warning_item(f'x:{i}', k, SAMPLES[k][0], f'!! {k}')
                for i, k in enumerate(SAMPLES)]

    def test_every_kind_and_its_title(self):
        items = self.every_kind()
        self.assertEqual([i['kind'] for i in items], list(SAMPLES))
        for i in items:
            with self.subTest(kind=i['kind']):
                self.assertEqual(i['title'], SAMPLES[i['kind']][1])
                self.assertEqual(i['data'], SAMPLES[i['kind']][0])
                self.assertEqual(i['text'], f"!! {i['kind']}")
        self.assertEqual(sorted(SAMPLES), sorted(rd.KINDS))

    def test_a_build_is_written_by_its_name(self):
        """A build's commit id in a block or its data is written as the
        build's name, as the screen shows it (glibc_locale_data.named),
        in the file a hand run of step 2 names: step 2 reads a build by
        its commit (review of 24.1b-2, round 1); under audit.sh
        report_data names them (StepTwosWarningsStored)."""
        import glibc_locale_data as g
        sha = 'a' * 40
        text = f'!! NOT RUN: ... KOI8-R at {sha}.'
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(g._NAMES, {sha: 'glibc-2.34-100.el9'}), \
                mock.patch.dict(os.environ, {
                    g.WARNINGS_ENV: os.path.join(tmp, 'w')}):
            g.record_warning('charmaps_not_run',
                             {'why': f'KOI8-R at {sha}'}, text)
            g.record_warning('charmap_builds_unsettled', {'builds': [
                {'build': 'x', 'charmap': 'UTF-8', 'why': f'at {sha}'}]},
                f'!! x (UTF-8): at {sha}')
            g.record_warning('c_utf8_no_source', {'sides': (sha,)},
                             f'!! {sha} holds no C')
            with open(os.path.join(tmp, 'w'), encoding='utf-8') as f:
                w, w2, w3 = (json.loads(ln) for ln in f.read().splitlines())
        self.assertEqual(w2['data']['builds'][0]['why'],
                         'at glibc-2.34-100.el9')
        self.assertEqual(w3['data'], {'sides': ['glibc-2.34-100.el9']})
        self.assertEqual(w, {'kind': 'charmaps_not_run',
                             'data': {'why': 'KOI8-R at glibc-2.34-100.el9'},
                             'text': '!! NOT RUN: ... KOI8-R at '
                                     'glibc-2.34-100.el9.'})

    def test_every_kind_written_is_a_kind_read(self):
        """The kinds the calls that print a `!!` write are KINDS:
        glibc_locale_data's step1_warn calls (each kind a literal once, but
        the order check's, passed on from pair_given; together, every kind
        of STEP1_KINDS), and no warn() outside step1_warn, since warn()
        writes nothing into the run's database; step 0's (STEP0_KINDS),
        step 2's step2_warn, bang and warned calls (node_charmaps,
        filter_lc_collate_changes), each a literal, and step 11's
        (step11_kinds, which names those that are not a literal); a call
        without one would be a block with no data. Step 2's literals, with
        the order check's it gives (ORDER_KINDS), are its table
        (STEP2_KINDS), which every row of it is held to (step2_items)."""
        import ast
        import filter_lc_collate_changes as flc
        where = {'warn': 1, 'step2_warn': 0, 'bang': 0, 'warned': 0}
        kinds = []
        for name in ('glibc_locale_data.py', 'node_charmaps.py',
                     'filter_lc_collate_changes.py'):
            src = os.path.join(os.path.dirname(rd.__file__), name)
            with open(src, encoding='utf-8') as f:
                tree = ast.parse(f.read())
            # warned hands its own kind on to bang, step1_warn its own to
            # warn (its table, below).
            inner = {id(x) for d in ast.walk(tree)
                     if isinstance(d, ast.FunctionDef)
                     and d.name in ('warned', 'step1_warn')
                     for x in ast.walk(d)}
            for n in ast.walk(tree):
                if id(n) in inner:
                    continue
                fn = n.func if isinstance(n, ast.Call) else None
                fn = getattr(fn, 'id', getattr(fn, 'attr', ''))
                if fn in where and not (name == 'glibc_locale_data.py'
                                        and fn != 'warn'):
                    i = where[fn]
                    self.assertTrue(len(n.args) > i and isinstance(
                        n.args[i], ast.Constant), f'{name}:{n.lineno}')
                    kinds.append((name, n.args[i].value))
        self.assertEqual([k for f, k in kinds
                          if f == 'glibc_locale_data.py'], [])
        step2 = {k for f, k in kinds if f != 'glibc_locale_data.py'}
        self.assertEqual(sorted(step2 | set(flc.ORDER_KINDS)),
                         sorted(flc.STEP2_KINDS))
        # Step 1's, through step1_warn: each literal once, of its table,
        # which is every one of them and the order check's.
        import glibc_locale_data as g
        src = os.path.join(os.path.dirname(rd.__file__),
                           'glibc_locale_data.py')
        with open(src, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        step1 = [n.args[0].value for n in ast.walk(tree)
                 if isinstance(n, ast.Call)
                 and getattr(n.func, 'id', None) == 'step1_warn'
                 and n.args and isinstance(n.args[0], ast.Constant)]
        self.assertEqual(len(step1), len(set(step1)))
        self.assertEqual(sorted(set(step1) | set(g.ORDER_SPLIT)
                                & set(g.STEP1_KINDS)), sorted(g.STEP1_KINDS))
        kinds += [('glibc_locale_data.py', k)
                  for k in set(g.STEP1_KINDS) | set(g.ORDER_SPLIT)
                  | set(g.STEP0_KINDS)]
        kinds += [('locale_order.py', k) for k in self.step11_kinds()]
        self.assertEqual(sorted({k for _, k in kinds}), sorted(rd.KINDS))

    def step11_kinds(self):
        """The kinds step 11 writes (locale_order.py): each a literal of a call
        that prints one (bang, bang_block, changed_finding), but the ones those
        pass on; and they are the kinds that have a sentence (SAID), no
        more."""
        import ast
        import locale_order as lo
        src = os.path.join(os.path.dirname(rd.__file__), 'locale_order.py')
        with open(src, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        kinds, passed = [], []
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, 'id', '') in (
                    'bang', 'bang_block', 'changed_finding'):
                k = n.args[0]
                got = [k.body, k.orelse] if isinstance(k, ast.IfExp) else [k]
                if all(isinstance(x, ast.Constant) for x in got):
                    kinds += [x.value for x in got]
                else:
                    passed.append(ast.unparse(k))
        # changed_finding, which gives bang its own; each `!!` of the run:
        # held to what is read back (verdicts_back), made again (Places),
        # printed (report_text) and held to what was printed (compare).
        self.assertEqual(sorted(passed), ['kind'] * 4 + ['x.kind'])
        self.assertEqual(sorted(set(kinds)), sorted(lo.SAID))
        return kinds

    def test_the_lists(self):
        items = self.every_kind()
        self.assertEqual([i['kind'] for i in items if i['class'] == 'change'],
                         ['collation_version_same', 'c_utf8_differs',
                          'charmap_distro_buildable', 'glibc_refused',
                          'not_on_new_machine', 'money_changed', 'libc_stale',
                          'libc_other', 'use_error_new', 'use_error_both',
                          'use_error_moved', 'use_error_any_db',
                          'use_error_one_side', 'use_error_partial',
                          'use_wrong_result', 'use_back_changed',
                          'ctype_characters_changed', 'ctype_bytes_changed',
                          'euc_sequences_changed', 'euc_characters_changed',
                          'utf8_changed'])

    def test_titles_by_the_data(self):
        """What the data changes in a title: two signature statuses and
        a commit among the refs, both machines unread, one class of side
        or two, one entry skipped."""
        t = lambda k, d: rd.KINDS[k][2](d)
        self.assertEqual(t('signatures_unchecked', {'refs': [
            {'ref': 'glibc-2.28', 'status': 'no-key'},
            {'ref': 'abc', 'status': 'not-a-tag'}]}),
            'Signatures of glibc-2.28, abc (not verified: no signing key, '
            'or gpg failed; a commit or a lightweight tag, which carries no '
            'signature)')
        self.assertEqual(t('machine_falls_back_to_tags', {
            'unread': [{'side': 'old', 'build': 'x', 'why': 'w'},
                       {'side': 'new', 'build': 'y', 'why': 'w'}],
            'tags': ['a', 'b']}),
            "Neither machine's build could be read; this run read the tags")
        self.assertEqual(t('sides_read_as_tags', {
            'refs': ['abc'], 'classes': ['commit'], 'ask': 'none'}),
            "The distro's own locale files and patches (abc is an upstream "
            "commit)")
        self.assertEqual(t('sides_read_as_tags', {
            'refs': ['glibc-2.28', 'abc'], 'classes': ['tag', 'commit'],
            'ask': 'build'}),
            "The distro's own locale files and patches (glibc-2.28 and abc "
            "are an upstream tag and an upstream commit)")
        self.assertEqual(t('machine_entries_skipped', {
            'machine': 'm', 'entries': [{'entry': 'x', 'why': 'y'}]}),
            "1 entry of m's files not read")
        # Step 2's, with one member, and the builds measured on two
        # machines.
        self.assertEqual(t('added_not_at_old', {
            'at': 'abc', 'named': 'commit', 'locales': ['x']}),
            'Whether 1 locale with no file at abc existed on the old system')
        self.assertEqual(t('c_utf8_no_source', {'sides': ['glibc-2.34']}),
                         "C.UTF-8's sort rules (no source file at "
                         "glibc-2.34)")
        self.assertEqual(t('rules_not_compared', {
            'groups': [{'names': ['a'], 'why': 'w'}]}),
            'Sort rules of 1 locale not compared')
        self.assertEqual(t('charmap_sources_missing', {
            'entries': ['x'], 'basis': 'measured'}),
            'Character sets of 1 locale build whose source file is not on '
            'both sides')
        self.assertEqual(t('charmap_sources_missing', {
            'entries': ['x'], 'basis': 'SUPPORTED'}),
            'Character sets of 1 SUPPORTED entry whose source file is not on '
            'both sides')
        self.assertEqual(t('charmap_search_not_run', {
            'charmaps': [{'charmap': 'A', 'why': 'w'}]}),
            'Locales a distro can build in 1 changed character set')
        # Step 11's checks: one machine, the other or both; one process.
        self.assertEqual(t('control_not_checked', {
            'absent': [], 'unmeasured': [
                {'name': 'C', 'side': 'old', 'error': 'e'},
                {'name': 'POSIX', 'side': 'old', 'error': 'e'}]}),
            'The control of the measurement on the old machine: C and POSIX '
            'as byte order')
        self.assertEqual(t('money_earlier_format', {'side': 'new'}),
                         'Decimals of money on the new machine (a file of an '
                         'earlier version)')
        self.assertEqual(t('libc_earlier_format', {'side': 'both'}),
                         'Which C library PostgreSQL runs on both machines (a '
                         'file of an earlier version)')
        self.assertEqual(t('libc_stale', {'side': 'old', 'processes': 1}),
                         '1 PostgreSQL process of the old machine still runs '
                         'the glibc replaced on disk')
        self.assertEqual(t('libc_other', {'side': 'new', 'processes': 1}),
                         '1 PostgreSQL process of the new machine runs '
                         'another C library than the one measured')
        # upper(), lower() and ILIKE: each reason of one machine, both
        # machines, and a locale named in two places counted once.
        g = [{'encoding': 'EUC-JP', 'names': ['a', 'b']}]
        for reason, side, said in (
                ('refused', 'old', 'that glibc refused on the new machine'),
                ('absent', 'new', 'the old machine does not have'),
                ('unknown', 'new', 'not known on the old machine')):
            self.assertEqual(t('use_error_one_side', {
                'side': side, 'reason': reason, 'why': [], 'groups': g}),
                f'upper(), lower() and ILIKE give an error on the {side} '
                f'machine in 2 locales {said}')
        self.assertEqual(t('use_error_moved', {
            'side': 'both', 'from': 'X', 'to': 'Y', 'why': [], 'groups': g}),
            'upper(), lower() and ILIKE give an error on both machines in 2 '
            'locales whose encoding changed from X to Y')
        self.assertEqual(t('use_earlier_format', {'side': 'both'}),
                         'upper(), lower() and ILIKE on both machines (a file '
                         'of an earlier version)')
        self.assertEqual(t('use_not_checked', {'reasons': [
            {'why': 'w', 'groups': g}, {'why': 'v', 'groups': g}]}),
            'upper(), lower() and ILIKE in 2 locales')

    def test_what_a_step_cannot_write_is_refused(self):
        """Values each right alone and wrong together: the control's
        lists holding no locale, one twice or one in both; a decimals of
        money that does not change; processes not checked for no reason
        (review of 24.1c-2, round 1); the lines on upper(), lower() and
        ILIKE (use_impossible); and the lines on the character rules and
        on another encoding (ctype_impossible)."""
        c = {'name': 'C', 'side': 'old'}
        e = dict(c, error='e')
        for kind, data in (
                ('control_not_checked', {'absent': [], 'unmeasured': []}),
                ('control_not_checked', {'absent': [c, c], 'unmeasured': []}),
                ('control_not_checked', {'absent': [c], 'unmeasured': [e]}),
                ('money_changed', {'locales': [
                    {'name': 'a', 'old': 2, 'new': 3},
                    {'name': 'b', 'old': 2, 'new': 2}]}),
                ('libc_not_checked', {'side': 'old', 'machine': [],
                                      'named': [], 'unnamed': 0})) + \
                self.use_impossible() + self.ctype_impossible():
            with self.subTest(kind=kind, data=data), \
                    self.assertRaisesRegex(rd.ReportError,
                                           'cannot be written'):
                rd.warning_item('w', kind, data, '!! x')
        for kind in ('control_not_checked', 'money_changed',
                     'libc_not_checked') + tuple(
                         k for k in rd.KINDS if k.split('_')[0] in (
                             'use', 'ctype', 'euc', 'utf8', 'other')):
            rd.warning_item('w', kind, SAMPLES[kind][0], '!! x')

    def use_impossible(self):
        """The lines on upper(), lower() and ILIKE: one locale twice, an
        encoding that does not change, a reason where none is given or
        none where one is, a locale the old machine lacks named on the old
        one, what two machines refuse told apart against their counts, two
        parts of one encoding or of one machine, counts through lower() of
        a machine the
        parts do not name (two of one machine, one of the old machine
        where both refuse, one of both or two where one refuses),
        more of UTF-8 than in all."""
        def lack(alike, *counts, enc='E'):
            return {'encoding': enc, 'alike': alike, 'sides': [
                {'side': s, 'count': n} for s, n in zip(('old', 'new'),
                                                        counts)]}
        two = [{'encoding': 'E', 'names': ['a']},
               {'encoding': 'F', 'names': ['a']}]
        g = [{'encoding': 'E', 'names': ['a']}]
        out = [(k, {'groups': two}) for k in ('use_error_new',
                                              'use_error_both')]
        out += [
            ('use_error_moved', {'side': 'new', 'from': 'E', 'to': 'E',
                                 'why': [], 'groups': g}),
            ('use_error_one_side', {'side': 'new', 'reason': 'refused',
                                    'why': ['w'], 'groups': g}),
            ('use_error_one_side', {'side': 'new', 'reason': 'unknown',
                                    'why': [], 'groups': g}),
            ('use_error_one_side', {'side': 'old', 'reason': 'absent',
                                    'why': [], 'groups': g}),
            ('use_back_not_checked', {'side': 'old', 'utf8': 3, 'encodings': [
                {'encoding': 'UTF-8', 'count': 2}]})]
        for parts in ([lack('same', 2, 3)], [lack('mixed', 2, 2)],
                      [lack('one side', 2, 2)], [lack('within', 2)],
                      [lack('one side', 2), lack('one side', 3)],
                      [lack('one side', 2), lack('one side', 3, enc='F')]):
            out.append(('use_error_partial', {'entries': [
                {'parts': parts, 'unknown_on': [], 'names': ['a']}]}))
        for lower, part in (
                ([{'side': 'old', 'count': 1}, {'side': 'old', 'count': 1}],
                 lack('within', 2, 3)),
                ([{'side': 'old', 'count': 1}], lack('within', 2, 3)),
                ([{'side': 'both', 'count': 1}], lack('one side', 2)),
                ([{'side': 'old', 'count': 1}, {'side': 'new', 'count': 1}],
                 lack('one side', 2))):
            out.append(('use_wrong_result', {'entries': [
                {'parts': [part], 'lower': lower, 'names': ['a']}]}))
        out.append(('use_back_changed', {'entries': [
            {'encoding': 'E', 'count': 1, 'names': ['a']},
            {'encoding': 'F', 'count': 1, 'names': ['a']}]}))
        return tuple(out)

    def ctype_impossible(self):
        """The lines on the character rules and on a database of another
        encoding: more characters the old machine classified than change,
        one twice; names that are not as many as the locales counted, or
        one twice; a byte or a byte sequence twice, or a sequence both
        machines convert alike; a locale given a side twice, or both and
        one; a locale twice; on another encoding, a locale twice, one of
        the same sort table not among them, what only a machine that told
        says where none did, an encoding twice among the errors and those
        that convert every byte, one that converts otherwise not among
        them, what two machines refuse told apart against their counts,
        and a locale not known that is not among them."""
        cl = {'character': 'U+0041', 'change': 'x'}
        seq = {'bytes': 'A1', 'old': 'U+0041', 'new': 'U+0042'}
        g = [{'encoding': 'E', 'names': ['a']}]
        two = [{'encoding': 'E', 'names': ['a']},
               {'encoding': 'F', 'names': ['a']}]
        other = {'groups': [{'encoding': 'E', 'names': ['a', 'b']}],
                 'same': [], 'told': True, 'unknown': [], 'errors': [],
                 'whole': [], 'other': []}
        lack = {'encoding': 'E', 'alike': 'same', 'sides': [
            {'side': 'old', 'count': 1}, {'side': 'new', 'count': 1}]}
        # A group's label and its locales as its head names them, which
        # every group's data keeps (locale_order).
        lw = {'label': 'LC_CTYPE_group_1', 'who': 'w'}
        return tuple((k, dict(d, **lw) if k in rd.CTYPE_GROUP_KINDS else d)
                     for k, d in (
            ('ctype_characters_changed', {'locales': 1, 'names': [],
                                          'count': 1, 'classified': [cl, cl]}),
            ('ctype_characters_changed', {'locales': 2, 'names': ['a', 'b'],
                                          'count': 2, 'classified': [cl, cl]}),
            ('ctype_characters_changed', {'locales': 2, 'names': ['a'],
                                          'count': 1, 'classified': []}),
            ('ctype_characters_changed', {'locales': 2, 'names': ['a', 'a'],
                                          'count': 1, 'classified': []}),
            ('ctype_bytes_changed', {'locales': 1, 'names': [], 'bytes': [
                {'byte': 'E0', 'change': 'x'}, {'byte': 'E0', 'change': 'y'}]}),
            ('ctype_not_checked', {'locales': [
                {'name': 'a', 'side': 'old', 'why': 'w'},
                {'name': 'a', 'side': 'old', 'why': 'v'}]}),
            ('ctype_not_checked', {'locales': [
                {'name': 'a', 'side': 'both', 'why': 'w'},
                {'name': 'a', 'side': 'new', 'why': 'v'}]}),
            ('euc_sequences_changed', {'groups': g, 'sequences': [seq, seq]}),
            ('euc_sequences_changed', {'groups': g, 'sequences': [
                dict(seq, new='U+0041')]}),
            ('euc_sequences_changed', {'groups': two, 'sequences': [seq]}),
            ('euc_characters_changed', {'groups': g, 'count': 1,
                                        'classified': [cl, cl]}),
            ('euc_same', {'other': False, 'groups': two}),
            ('euc_ascii_same', {'side': 'old', 'groups': two}),
            ('euc_not_checked', {'reasons': [
                {'why': 'w', 'side': 'old', 'groups': g},
                {'why': 'v', 'side': 'old', 'groups': g}]}),
            ('utf8_changed', {'locales': 1, 'sequences': [seq, seq]}),
            ('utf8_changed', {'locales': 1, 'sequences': [
                dict(seq, new='U+0041')]}),
            ('utf8_one_side', {'side': 'old', 'why': [], 'locales': 1,
                               'sequences': [seq, seq]}),
            ('other_encoding', dict(other, groups=two)),
            ('other_encoding', dict(other, same=['c'])),
            ('other_encoding', dict(other, told=False, unknown=[
                {'side': 'old', 'groups': g}])),
            ('other_encoding', dict(other, errors=[lack], whole=[
                {'side': 'both', 'encodings': ['E']}])),
            ('other_encoding', dict(other, other=[
                {'encoding': 'E', 'count': 1}])),
            ('other_encoding', dict(other, errors=[
                dict(lack, alike='within')])),
            ('other_encoding', dict(other, unknown=[
                {'side': 'old', 'groups': [{'encoding': 'E',
                                            'names': ['c']}]}])),
        ))

    def test_step0_with_the_machines(self):
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        over = dict(ON_MACHINES)
        self.addCleanup(_STEP0_ROWS.pop, self.d, None)
        self.assertEqual(self.written(**over)['warnings']['step0'], {
            'state': 'not reported',
            'why': f'step 0 wrote nothing in run.{PAIR}.sqlite'})
        step0_rows(self.d, STEP0_READ)
        self.assertEqual(self.written(**over)['warnings']['step0'],
                         {'state': 'reported', 'items': []})
        step0_rows(self.d, STEP0_FELL)
        self.assertEqual(
            [i['kind'] for i in
             self.written(**over)['warnings']['step0']['items']],
            ['machine_falls_back_to_tags'])

    def test_step11_with_the_machines(self):
        """Step 11's rows, read once step 11 ran: a step 11 that wrote
        nothing is not reported, one that did holds its closing, and each
        `!!` they hold comes with its list and title."""
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        over = dict(ON_MACHINES)
        a = args(self.d, **over)
        with mock.patch.dict(_STEP11, {self.d: None}), \
                mock.patch.dict(_STEP2_NAMES, {self.d: (None,) * 3}):
            run_db(a)
        self.assertEqual(rd.step11_warnings_of(a), {
            'state': 'not reported',
            'why': f'step 11 wrote nothing in run.{PAIR}.sqlite'})
        # Each with the `!!` of CHECKS' control (warnings_rows).
        warnings_rows(self.d, 11, ['closing'])
        self.assertEqual([i['kind'] for i in self.written(
            **over)['warnings']['step11']['items']],
            ['control_not_checked', 'closing'])
        kinds = ['tag_names_no_release', 'other_encoding', 'closing']
        step0_rows(self.d, STEP0_ODD)
        warnings_rows(self.d, 11, kinds)
        items = self.written(**over)['warnings']['step11']['items']
        self.assertEqual(items.pop(1)['kind'], 'control_not_checked')
        self.assertEqual([(i['kind'], i['class'], i['title'])
                          for i in items],
                         [(k, rd.KINDS[k][0], rd.KINDS[k][2](
                             OF_A_RUN.get(k, SAMPLES[k][0])))
                          for k in kinds])

    def test_step0_rows_without_the_machines_are_not_read(self):
        step2_files(self.d)
        self.addCleanup(_STEP0_ROWS.pop, self.d, None)
        step0_rows(self.d, STEP0_FELL)
        self.assertEqual(self.written()['warnings']['step0']['state'],
                         'not run')

    def test_a_step_2_of_no_warning(self):
        """Step 2 that got to the end of its `!!` (its notes) and wrote
        none reported none; one that did not get there, not reported,
        with why."""
        step2_files(self.d)
        # C on both sides, alike: a run that calls for none.
        _STEP2_ROWS[self.d][0]['C'] = rule('both')
        self.assertEqual(self.written()['warnings']['step2'],
                         {'state': 'reported', 'items': []})
        step2_rows(self.d, _STEP2_ROWS[self.d][0], None)
        self.assertEqual(self.written()['warnings']['step2'], {
            'state': 'not reported',
            'why': f'step 2 did not get to the end of its `!!` in '
                   f'run.{PAIR}.sqlite'})


_RULE = '=' * 64


class ThePrintedAgainstTheFile(_Folder):
    """_harness.check_warnings and check_summary_warnings, which every
    audit.sh run of the suite that reaches its summary passes through: the
    `!!` blocks step 2 prints are the step's warnings in the page's data, one
    by one (drawn from the run's database, like those of steps 0 and 1, and
    held to what it printed all the same); and the
    summary's warnings block is the blocks printed above 'What was compared'
    and under it and those of step 2, each text once, in order."""

    LOG = ('Tag provenance:\n'
           '!! first block,\n'
           '   its second line\n'
           '     an item\n'
           'a line of no block\n'
           '!! second block\n')
    BLOCKS = ['!! first block,\n   its second line\n     an item',
              '!! second block']

    def report(self, texts, step1=()):
        item = lambda t: {'kind': 'machine_not_checked', 'data': {},
                          'text': t}
        return {'warnings': {
            'step0': {'state': 'not run', 'why': 'x'},
            'step1': {'state': 'reported',
                      'items': [item(t) for t in step1]},
            'step2': {'state': 'reported',
                      'items': [item(t) for t in texts]}}}

    # A run's output: what steps 0, 1 and 2 print, then the summary.
    OUT = ('{}\n' + _RULE + '\n== WHAT WAS COMPARED\n' + _RULE + '\n{}\n'
           + _RULE + '\n== STEP 2  x\n' + _RULE + '\n{}\n' + _RULE
           + '\n== AUDIT SUMMARY  a -> b\n' + _RULE + '\n')

    def check(self, texts, step1=''):
        _harness.check_warnings(self.report(texts),
                                self.OUT.format('', step1, self.LOG),
                                os.path.join(self.d, f'report.{PAIR}.html'))

    def test_the_blocks_of_a_step(self):
        self.assertEqual(_harness.text_bang_blocks(self.LOG), self.BLOCKS)
        self.assertEqual(_harness.text_bang_blocks('no block\n'), [])

    def test_the_same_blocks_pass(self):
        self.check(self.BLOCKS)

    def test_each_difference_is_refused(self):
        for texts in (self.BLOCKS[:1], self.BLOCKS + ['!! third'],
                      self.BLOCKS[::-1], ['!! first block,', '!! second block'],
                      []):
            with self.subTest(texts=texts):
                with self.assertRaises(AssertionError):
                    self.check(texts)

    def test_each_data_value_is_in_its_block(self):
        """data_in_text: a name or reason not in the block, or old and new
        swapped, is refused; closed words and a name broken at a hyphen
        are not."""
        text = ('!! glibc-2.34-275.el9_8 and glibc-2.34-283.el9_8 are two '
                'commits of one\n   source tree; why: no zstd reader')
        ok = {'old': 'glibc-2.34-275.el9_8', 'new': 'glibc-2.34-283.el9_8'}
        _harness.data_in_text('same_tree', ok, text)
        _harness.data_in_text('x', {'why': 'no zstd reader', 'ask': 'none',
                                    'side': 'old'}, text)
        _harness.data_in_text('x', {'old': 'glibc-2.34-', 'new': 'glibc-2.34-'},
                              'glibc-2.34-\n   275')
        for kind, data in (
                ('same_tree', {'old': ok['new'], 'new': ok['old']}),
                ('same_tree', {'old': 'qqq', 'new': ok['new']}),
                ('same_tree', {'old': ok['new'], 'new': ok['new']}),
                ('direction_undetermined', ok),
                ('x', {'entries': [{'entry': 'de_IT', 'why': 'symlink'}]}),
                ('x', {'why': 'qqq'})):
            with self.subTest(data=data):
                with self.assertRaises(AssertionError):
                    _harness.data_in_text(kind, data, text)
        # The run's `!!` on pairs not read from the sort tables: its own
        # why, and not the other's beside it.
        head = ("!! Every locale's pairs were compared by the measured "
                'test pairs, not by the sort tables: ')
        why = {'differs': 'the two machines may compare with different '
                          'code (another warning says why)',
               'open': 'the measurement found a change in a locale whose sort '
                       'table could not be compared, so whether the two '
                       'machines compare with the same code is not known'}
        for code, other in (('open', 'differs'), ('differs', 'open')):
            _harness.data_in_text('tables_not_used', {'code': code},
                                  head + why[code])
            for said in (head + why[other],
                         head + why[code] + '; ' + why[other]):
                with self.subTest(code=code, said=said):
                    with self.assertRaises(AssertionError):
                        _harness.data_in_text('tables_not_used',
                                              {'code': code}, said)

    def test_a_step_not_reported_is_refused(self):
        r = self.report(self.BLOCKS)
        r['warnings']['step1'] = {'state': 'not reported', 'why': 'x'}
        with self.assertRaisesRegex(AssertionError, 'warnings of step1'):
            _harness.check_warnings(r, self.OUT.format('', '', self.LOG),
                                    os.path.join(
                                        self.d, f'report.{PAIR}.html'))

    def test_step1_is_not_held_to_what_it_printed(self):
        """Step 1's are drawn, data and text, from the rows it wrote
        into the run's database (glibc_locale_data.step1_items), as it
        printed them: check_summary_warnings holds what it printed."""
        self.check(self.BLOCKS, '!! not in the data\n')

    SUMMARY = ('Listed:\n'
               '!! not this one, above the block\n'
               '\n'
               '-- Warnings the clean results above do NOT cover\n'
               '{}'
               '(see docs/limitations.md)\n')

    def summary(self, step1, step2, printed, step0=()):
        _harness.check_summary_warnings(
            self.report(step2, step1=step1),
            self.OUT.format(*(''.join(b + '\n' for b in x)
                              for x in (step0, step1, step2)))
            + self.SUMMARY.format(''.join(b + '\n' for b in printed)),
            os.path.join(self.d, f'report.{PAIR}.html'))

    def test_the_summary_repeats_steps_0_to_2_once_each(self):
        """In order, a text two steps printed once; no warning, no block.
        A block missing, added, out of order or repeated is refused, and
        so is a block with no end or a line that is not of a block."""
        one, two = '!! one\n   wrapped', '!! two'
        self.summary([one], [two, one], [one, two])
        self.summary([one], [two, one], ['!! zero', one, two], ['!! zero'])
        with self.assertRaises(AssertionError):
            self.summary([one], [two, one], [one, two], ['!! zero'])
        r = os.path.join(self.d, f'report.{PAIR}.html')
        none = self.OUT.format('', '', '')
        _harness.check_summary_warnings(self.report([]), none, r)
        for printed in ([one], [two, one], [one, two, one],
                        [one, two, '!! three'], []):
            with self.subTest(printed=printed):
                with self.assertRaises(AssertionError):
                    self.summary([one], [two, one], printed)
        with self.assertRaises(AssertionError):
            _harness.check_summary_warnings(
                self.report([]), none + self.SUMMARY.format(''), r)
        for out in (self.SUMMARY.format(one + '\n').replace(
                        '(see docs/limitations.md)\n', ''),
                    self.SUMMARY.format(one + '\nnot a block line\n')):
            with self.subTest(out=out):
                with self.assertRaises(AssertionError):
                    _harness.check_summary_warnings(
                        self.report([]), self.OUT.format('', one + '\n', '')
                        + out, r)


class TheSummarysWarnings(_Folder):
    """The `!!` of steps 0, 1 and 2 audit.sh's summary repeats
    (glibc_locale_data.warning_blocks, which its `warnings` prints), drawn
    from the run's database: each step's, in order, as report_data gives
    them; a block once, by the whole block; and never fewer than the run
    gave: a step that left none of what it always leaves is refused."""

    def run_fallen(self):
        """A run on two machines' files that read the tags, so that step 0
        gives a `!!`, with two of step 1 and three of step 2."""
        step2_files(self.d)
        _STEP2_ROWS[self.d][0]['zz_NEW'] = rule('new', 'not compared')
        step2_warnings(self.d, [('added_not_at_old', {}), (
            'added_rules_unknown', {'unread': {'zz_NEW': 'x'}})])
        step0_rows(self.d, STEP0_FELL)
        step1_rows(self.d, STEP1_EVERY_RUN)
        step11_files(self.d)
        return dict(old_node='/a', new_node='/b', step11=True)

    def test_each_steps_in_order_as_the_report_gives_them(self):
        import glibc_locale_data as g
        over = self.run_fallen()
        w = self.written(**over)['warnings']
        want = [i['text'] for s in ('step0', 'step1', 'step2')
                for i in w[s]['items']]
        self.assertEqual([len(w[s]['items']) for s in
                          ('step0', 'step1', 'step2')], [1, 2, 3])
        db = os.path.join(self.d, f'run.{PAIR}.sqlite')
        self.assertEqual(g.warning_blocks(db), want)
        p = subprocess.run([sys.executable, g.__file__, 'warnings', db],
                           capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout, p.stderr),
                         (0, ''.join(t + '\n' for t in want), ''))

    def test_a_build_is_named_as_on_the_screen(self):
        """Step 2 reads a build by its commit and its stream prints its name:
        so does the summary."""
        import glibc_locale_data as g
        sha = 'a' * 40
        with pair_of(B8, B9):
            step2_files(self.d, charmaps={
                'state': 'not run', 'why': f'no SUPPORTED at {sha}'})
            build_rows(self.d, [(B8, sha), (B9, 'b' * 40)])
            self.addCleanup(_BUILD_ROWS.pop, self.d, None)
            step2_warnings(self.d, [('charmaps_not_run', {})])
            step1_rows(self.d, STEP1_EVERY_RUN)
            db = run_db(args(self.d, route='builds', old=B8, new=B9,
                             order_words='forward none build build builds'))
            *_, last = g.warning_blocks(db)
        self.assertIn(f'no SUPPORTED at {B8}.', _harness.flat(last))
        self.assertNotIn(sha, last)

    def test_identical_blocks_once_and_different_blocks_each(self):
        """16.168: two blocks that open with the same line and go on
        otherwise are two (a key on the `!!` line alone would drop the
        second)."""
        import filter_lc_collate_changes as flc
        import glibc_locale_data as g
        a, b, c = ('!! One opening line.\n   tail A.',
                   '!! One opening line.\n   tail B.', '!! C.')
        step2_files(self.d)
        db = run_db(args(self.d))
        with mock.patch.object(g, 'step1_items', return_value=[
                ('k', {}, a), ('k', {}, a), ('k', {}, b)]), \
                mock.patch.object(flc, 'step2_said', return_value=[
                    ('k', {}, a), ('k', {}, c)]):
            self.assertEqual(g.warning_blocks(db), [a, b, c])

    def test_a_step_that_left_nothing_is_refused(self):
        import glibc_locale_data as g

        def step0():
            over = self.run_fallen()
            del _STEP0_ROWS[self.d]
            return over

        def step1():
            step2_files(self.d)
            return {}

        def step2():
            step2_files(self.d)
            step1_rows(self.d, STEP1_EVERY_RUN)
            step2_rows(self.d, _STEP2_ROWS[self.d][0], None)
            return {}
        none = 'DELETE FROM warning WHERE step = 1'
        for make, sql, words in (
                (step0, [], 'step 0 wrote nothing'),
                # Cut before its first, and ended with none.
                (step1, [none, 'DELETE FROM rules_notes',
                         'UPDATE run SET ord = NULL, nothing_compared = '
                         'NULL'], 'step 1 wrote none of its `!!`'),
                (step1, [none], 'step 1 gave no `!!` code_not_compared, and '
                 'what the run holds calls for one; gave no `!!` '
                 'sides_read_as_tags, and what the run holds calls for one'),
                (step2, [], 'step 2 did not get to the end of its `!!`')):
            with self.subTest(step=make.__name__, words=words):
                db = run_db(args(self.d, **make()))
                with contextlib.closing(rs._connect(db, 'rw')) as con:
                    for x in sql:
                        con.execute(x)
                p = subprocess.run([sys.executable, g.__file__, 'warnings',
                                    db], capture_output=True, text=True)
                self.assertEqual((p.returncode, p.stdout, p.stderr), (2, '', (
                    "error: cannot draw the run's `!!` from its database: "
                    f'{db}: {words}\n')))


class AWarningRefused(_Folder):
    """A `!!` of step 11 in the page's data that is not a known kind with its
    data: refused by held() (its keys, warning_item), planted after the
    three `!!` of a machines' run step 11 gives (the other tests' good rows)
    and the control's they add; no kind of these is one report_data holds to
    step 11's records. And a line of the file a hand run names for its `!!`
    that is not one, refused by its reader (_harness.step_warnings)."""

    def setUp(self):
        super().setUp()
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        step0_rows(self.d, STEP0_ODD)
        step1_rows(self.d, STEP1_EVERY_RUN)
        warnings_rows(self.d, 11, ['tag_names_no_release', 'other_encoding',
                                   'closing'])
        self.good = self.written(**ON_MACHINES)

    def planted(self, item):
        r = copy.deepcopy(self.good)
        r['warnings']['step11']['items'].append(item)
        return r

    def refused(self, item, said):
        """ITEM planted, refused by held() in the words SAID (a pattern):
        a refusal is held by its message, so that one for another reason
        (a title not its kind's) does not stand in for it."""
        with self.assertRaisesRegex(rd.ReportError, said):
            held_whole(self.planted(item))

    def line(self, kind='same_tree', data=None, text='!! x', **more):
        """An item of KIND, its class its kind's (KINDS) and its title its
        sample's (SAMPLES), 'change' and 'x' for a kind that is neither;
        its DATA same_tree's sample by default."""
        return {'kind': kind,
                'class': rd.KINDS[kind][0] if kind in rd.KINDS else 'change',
                'title': SAMPLES[kind][1] if kind in SAMPLES else 'x',
                'data': SAMPLES['same_tree'][0] if data is None else data,
                'text': text, **more}

    def test_the_good_line_is_read(self):
        # Three of warnings_rows, the control's it adds and this one.
        self.assertEqual(len(held_whole(self.planted(self.line()))['warnings'][
            'step11']['items']), 5)

    def test_an_unknown_kind(self):
        self.refused(self.line(kind='same_thing'), 'unknown kind')

    def test_data_of_another_shape(self):
        keys = 'same_tree data .* has not the keys'
        self.refused(self.line(data={'old': 'a'}), keys)
        self.refused(self.line(data={'old': 'a', 'new': 'b', 'x': 1}), keys)
        self.refused(self.line(data={'old': 'a', 'new': ''}),
                     'same_tree data new is')
        self.refused(self.line(data={'old': 'a', 'new': 3}),
                     'same_tree data new is')
        self.refused(self.line(data=['a', 'b']), keys)

    def test_each_value_check(self):
        """One bad value per kind whose values are more than text."""
        bad = {
            'same_tree_machines': {'old': 'a', 'new': 'b', 'charmaps': 'yes'},
            'signatures_unchecked': {'refs': [{'ref': 'x', 'status': 'good'}]},
            'machine_falls_back_to_tags': {
                'unread': [{'side': 'both', 'build': 'x', 'why': 'w'}],
                'tags': ['a', 'b']},
            'sides_read_as_tags': {'refs': ['a'], 'classes': ['build'],
                                   'ask': 'build'},
            'code_not_compared': {'step11': 1},
            'collation_version_unknown': {'sides': []},
            'machine_entries_skipped': {'machine': 'm', 'entries': []},
            'build_not_checked': {'metadata': True,
                                  'unlisted': [{'build': 'b'}]},
        }
        for kind, data in bad.items():
            with self.subTest(kind=kind):
                self.refused(self.line(kind=kind, data=data),
                             re.escape(kind) + ' data ')

    def test_a_text_that_is_not_a_block(self):
        self.refused(self.line(text='Not checked'), 'is not a !! block')

    def test_a_key_added_or_missing(self):
        self.refused(self.line(step=1), r'items\[4\] has the keys')
        w = self.line()
        del w['text']
        self.refused(w, r'items\[4\] has the keys')

    def test_not_json_or_cut_short(self):
        """The file a hand run names: a line that is not JSON, one that is
        JSON and no warning (a key missing), and a last line with no
        newline (cut short), after a good one."""
        good = json.dumps({'kind': 'same_tree', 'text': '!! x',
                           'data': SAMPLES['same_tree'][0]}) + '\n'
        path = os.path.join(self.d, 'w.jsonl')
        for line, said in (('{"kind": \n', 'not JSON'),
                           ('{"kind": "same_tree"}\n', 'not a warning'),
                           (good.rstrip('\n'), 'cut short')):
            with self.subTest(said=said):
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(good + line)
                with self.assertRaisesRegex(rd.ReportError, said):
                    _harness.step_warnings(path)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(good)
        self.assertEqual(len(_harness.step_warnings(path)['items']), 1)


class AFileNotWritten(_Folder):
    """A file or the rows a step did not write are 'not reported', with
    where, or refused where another part was drawn from them; never an
    empty list, which would read as nothing found."""

    def test_rules_beside_where_step2_did_not_get_there(self):
        """Step 2 did not get to the end of its rules: the rules beside step
        11's verdicts are 'not reported', naming the database; and data
        that says they are set beside is refused for that (held), never a
        crash on the rules by name that are not there."""
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        _STEP2_ROWS[self.d] = (_STEP2_ROWS[self.d][0], None)
        r = self.written(**ON_MACHINES)
        self.assertEqual(r['step11']['rules_beside'], {
            'state': 'not reported',
            'why': f'step 2 did not get to the end of its rules in '
                   f'run.{PAIR}.sqlite'})
        r['step11']['rules_beside'] = {'state': 'set beside'}
        with self.assertRaisesRegex(rd.ReportError, 'is set beside with no '
                                    'rules by name from step 2'):
            held_whole(r)

    def test_step2_list_not_written(self):
        """Step 2 did not get to the end of its rules (no notes): its list
        and its rules by name, drawn from its rows like its rules, are
        'not reported', naming the database (29.5c)."""
        step2_files(self.d)
        _STEP2_ROWS[self.d] = (_STEP2_ROWS[self.d][0], None)
        s2 = self.written()['step2']
        for part in ('listed', 'rules_by_name', 'rules'):
            with self.subTest(part=part):
                self.assertEqual(s2[part], {
                    'state': 'not reported',
                    'why': f'step 2 did not get to the end of its rules in '
                           f'run.{PAIR}.sqlite'})

    def test_step2_charmaps_not_written(self):
        """Step 2 stopped before its character set check: the check and the
        transliterations, drawn together, are each 'not reported', naming
        the database."""
        step2_files(self.d)
        del _STEP2_CHARMAPS[self.d]
        _STEP2_ROWS[self.d] = (_STEP2_ROWS[self.d][0], None)
        s2 = self.written()['step2']
        for part in ('character_sets', 'transliteration'):
            self.assertEqual(s2[part], {
                'state': 'not reported',
                'why': f'step 2 did not get to its character set check in '
                       f'run.{PAIR}.sqlite'})

    def test_step2_rules_not_written(self):
        """Step 2 stopped before its notes (none of its rules' rows, or
        its rows and no notes): its rules, their characters and Removed,
        drawn together, are each 'not reported', naming the database."""
        for rows in ({}, {'or_IN': rule('both', 'differs', chars=[0],
                                        every=True)}):
            with self.subTest(rows=sorted(rows)):
                step2_files(self.d)
                step2_rows(self.d, rows, None)
                s2 = self.written()['step2']
                for part in ('rules', 'rules_characters', 'removed'):
                    self.assertEqual(s2[part], {
                        'state': 'not reported',
                        'why': f'step 2 did not get to the end of its rules in '
                               f'run.{PAIR}.sqlite'})

    def test_step11_characters_file_not_written(self):
        name = f'measured_order_characters.{PAIR}.tsv'
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        os.remove(os.path.join(self.d, name))
        got = self.written(
            route='builds', old_node='/a', new_node='/b',
            order_words='forward none build build builds',
            step11=True)['step11']['characters']
        self.assertEqual(got['state'], 'not reported')
        self.assertIn(name, got['why'])


class AFileCutShort(_Folder):
    """Files cut short or that do not agree (a row of another width, the
    characters file without its count or with a count its rows do not
    make, a rule where step 2 compared nothing): refused, and nothing
    written under the report's name."""

    def refused(self, **over):
        a = args(self.d, **over)
        self.assertEqual(page_main([run_db(a)]), 1)
        self.assertEqual([n for n in os.listdir(self.d)
                          if n.startswith('report.')], [])

    def test_names_where_nothing_was_compared(self):
        """A rule step 2 compared, where it compared nothing
        (filter_lc_collate_changes.rules_drawn)."""
        nothing_files(self.d)
        step2_rows(self.d, {'de_DE': rule('both', 'differs', chars=[0x41])},
                   (None,))
        self.refused(order_words='same commit tag tag tags')

    def test_the_characters_file(self):
        for cut in ('# end: 2 locale group(s), 3 row(s)\n',
                    '# end: 2 locale group(s), 3 row(s)'):
            with self.subTest(cut=cut):
                step2_files(self.d, **MACHINES)
                step11_files(self.d)
                p = os.path.join(self.d,
                                 f'measured_order_characters.{PAIR}.tsv')
                text = open(p, encoding='utf-8').read()
                write(self.d, os.path.basename(p), text.replace(cut, ''))
                self.refused(**ON_MACHINES)
        for wrong in ('# end: 2 locale group(s), 4 row(s)\n',
                      '# end: 1 locale group(s), 3 row(s)\n'):
            with self.subTest(wrong=wrong):
                step2_files(self.d, **MACHINES)
                step11_files(self.d)
                p = os.path.join(self.d,
                                 f'measured_order_characters.{PAIR}.tsv')
                text = open(p, encoding='utf-8').read()
                write(self.d, os.path.basename(p), text.replace(
                    '# end: 2 locale group(s), 3 row(s)\n', wrong))
                self.refused(**ON_MACHINES)

    def test_a_row_of_another_width(self):
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        p = os.path.join(self.d, f'measured_order_characters.{PAIR}.tsv')
        text = open(p, encoding='utf-8').read()
        write(self.d, os.path.basename(p),
              text.replace('\ton both machines\n', '\n', 1))
        self.refused(**ON_MACHINES)


class TheReaderIsStrict(_Folder):
    """Data that held() passed whole, with one thing changed in each case:
    refused."""

    def setUp(self):
        super().setUp()
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        step0_rows(self.d, STEP0_ODD)
        # Step 1's: one not checked and, [1], one of a change, each drawn
        # from the run's database with 'What was compared' not reported
        # (no tag row): collation_version_same from the sides' versions.
        step1_rows(self.d, [('machine_not_checked', {}),
                            ('collation_version_same', {})],
                   versions={'glibc-2.28': '2.28', 'glibc-2.34': '2.28'})
        warnings_rows(self.d, 11, ['tag_names_no_release', 'other_encoding',
                                   'closing'])
        good = self.written(**ON_MACHINES)
        # Step 2's: one of a change and, [1], one not checked, each the
        # item warning_item reads it as (no run of these rows gives them:
        # C differs in none, and no name is untraced), which held() passes
        # back whole.
        good['warnings']['step2']['items'] = [
            rd.warning_item(f'x:{i}', k, SAMPLES[k][0], f'!! {k}')
            for i, k in enumerate(('c_utf8_differs', 'names_untraced'))]
        self.good = held_whole(good)

    def refuses(self, change):
        r = copy.deepcopy(self.good)
        change(r)
        with self.assertRaises(rd.ReportError):
            held_whole(r)

    def test_findings_that_do_not_hang_together(self):
        """Step 11's findings, each written wrong alone, refused for the
        reason named: a count that is not its characters and other
        strings, or not what its runs or pairs hold; a run backwards, out
        of order or naming no string; a kind unknown, out of order, or
        where what moved says it cannot be; a pair in bytes the group
        says it names none of; probe pairs, levels left out and pairs told
        apart differently written wrong, each check and each half of a check of
        two parts with its own case; a change its sort table alone found
        with findings; a
        locale in two groups or in none, groups out of order, a heading
        skipped; and a value outside its list."""
        def group(r):
            return r['step11']['findings']['groups'][0]

        def found(r, kind):
            return next(x for x in group(r)['findings']
                        if x['kind'] == kind)

        def drop(r, kind):
            group(r)['findings'].remove(found(r, kind))

        def swap(r):
            f = group(r)['findings']
            f[1], f[2] = f[2], f[1]

        def two(r):
            g = copy.deepcopy(group(r))
            g['locales']['zz'] = g['locales']['sv_SE']
            r['step11']['findings']['groups'].append(g)
        def probe(r, side, i):
            return found(r, 'probes changed')[side][i]

        def probe_side(r, side):
            return found(r, 'probes changed')[side]

        def untested_bytes(r, k):
            # No pairs changed, the accents with no pair, and a byte in
            # the pair of level K of told apart (letters is tested).
            drop(r, 'probes changed')
            drop(r, 'left out')
            p = found(r, 'told apart')['probes']
            p[1] = {'level': 'accents', 'state': 'none'}
            p[k]['pair'] = ['U+0061', 'bytes FF']

        def chain(r, i):
            return found(r, 'told apart')['chains'][i]

        def no_bytes(r):
            found(r, 'undecided')['pairs'] = [['U+0061', 'U+0062']]
            group(r)['names_bytes'] = False
        cases = [
            ('a level missing', lambda r: found(r, 'probes changed')[
                'now'].pop(), 'is not three levels'),
            ('a level misnamed', lambda r: probe(r, 'now', 2).update(
                level='accents'), '.now[2].level is'),
            ('a probe state', lambda r: probe(r, 'now', 1).update(
                state='unknown'), '.now[1].state is'),
            ('a pair of one', lambda r: probe(r, 'before', 0).update(
                pair=['U+0061']), '.before[0].pair is'),
            ('from the end', lambda r: probe(r, 'before', 1).update(
                from_the_end='yes'), '.before[1].from_the_end is'),
            ('a pair where none is', lambda r: probe(r, 'now', 1).update(
                pair=['U+0061', 'U+0062']), 'has the keys'),
            ('a level unknown', lambda r: found(r, 'left out').update(
                left_out=['tone']), 'is not a list of levels'),
            ('levels out of order', lambda r: found(r, 'left out').update(
                compared=['case', 'letters']), 'is not a list of levels'),
            ('a level twice', lambda r: found(r, 'left out').update(
                compared=['letters', 'letters']), 'is not a list of levels'),
            ('nothing left out', lambda r: found(r, 'left out').update(
                left_out=[]), 'leaves out []'),
            ('left out and compared', lambda r: found(r, 'left out').update(
                left_out=['accents', 'case']),
             "leaves out ['accents', 'case']"),
            ('compared otherwise', lambda r: found(r, 'left out').update(
                compared=['letters']), 'levels compared are not those'),
            ('no pair told apart', lambda r: found(r, 'told apart').update(
                count=0), '.count is 0'),
            ('listed otherwise', lambda r: found(r, 'told apart').update(
                listed='runs'), '.listed is'),
            ('no chain', lambda r: found(r, 'told apart').update(chains=[]),
             '.chains is []'),
            ('a chain of one', lambda r: chain(r, 1).update(
                runs=[['U+00E4', 'U+00E4']]), 'is not a chain'),
            ('a state the levels cannot give', lambda r: chain(r, 0).update(
                now='accents'), '.chains[0].now is'),
            ('alike before and now', lambda r: chain(r, 1).update(
                now='not at all'), 'alike before and now'),
            ('a machine', lambda r: chain(r, 1).update(measured='either'),
             '.chains[1].measured is'),
            ('a test at a level not compared', lambda r: chain(r, 0)[
                'test'].update(level='accents'),
             '.chains[0].test.level is'),
            ('a test answered alike', lambda r: chain(r, 0)['test'].update(
                now='>'), 'answered alike'),
            ('a test with a pair', lambda r: chain(r, 0)['test'].update(
                pair=['U+0061', 'U+0062']), 'has the keys'),
            ('told apart with no probe pairs', lambda r: found(
                r, 'told apart').pop('probes'), 'has the keys'),
            ('a level compared with no pair', lambda r: (
                found(r, 'told apart')['probes'][2].update(state='none'),
                found(r, 'told apart')['probes'][2].pop('pair'),
                found(r, 'told apart')['probes'][2].pop('from_the_end')),
             'a level with no probe pair'),
            ('compared otherwise than the pairs', lambda r: (
                drop(r, 'probes changed'), drop(r, 'left out')),
             "its probe pairs ['letters', 'accents', 'case']"),
            ('other probe pairs', lambda r: found(r, 'told apart')[
                'probes'][0].update(pair=['U+0061', 'U+0063']),
             'other probe pairs'),
            ('pairs changed and nothing left out', lambda r: (
                drop(r, 'left out'),
                [(x[1].update(state='none'), x[1].pop('pair'),
                  x[1].pop('from_the_end'))
                 for x in (found(r, 'told apart')['probes'],
                           found(r, 'probes changed')['before'])]),
             'no level is left out'),
            ('changed pairs compared', lambda r: (
                probe(r, 'now', 0).update(pair=['U+0061', 'U+0063']),
                found(r, 'left out').update(left_out=['accents']),
                found(r, 'told apart')['probes'][0].update(
                    pair=['U+0061', 'U+0062'])),
             'letters is compared with pairs that changed'),
            ('a level compared the pairs differ on', lambda r: (
                probe(r, 'now', 2).update(from_the_end=True)),
             'case is compared with pairs that changed'),
            ('a level no machine measured, not left out', lambda r: (
                drop(r, 'told apart'), drop(r, 'did not move'),
                probe_side(r, 'before').__setitem__(
                    1, {'level': 'accents', 'state': 'not measured'}),
                found(r, 'left out').update(compared=['letters'],
                                            left_out=['case'])),
             'accents is compared with pairs that changed'),
            ('a level compared with no pair on either machine',
             lambda r: (drop(r, 'told apart'), drop(r, 'did not move'),
                        [(x.update(state='none'), x.pop('pair'),
                          x.pop('from_the_end'))
                         for x in (probe(r, 'before', 2),
                                   probe(r, 'now', 2))]),
             'case is compared with no pair'),
            ('listed each beyond the limit', lambda r: found(
                r, 'told apart').update(count=rd.LIST_LIMIT + 1),
             'is listed \'each\' with 21 pairs'),
            ('too many within the limit', lambda r: found(
                r, 'told apart').update(listed='too many', pairs=[]),
             "is listed 'too many' with 2 pairs"),
            ('a test state', lambda r: chain(r, 1)['test'].update(
                state='maybe'), '.chains[1].test.state is'),
            ('pairs miscounted by the chains', lambda r: found(
                r, 'told apart').update(count=3), 'its chains hold 2'),
            ('a pair listed otherwise', lambda r: found(r, 'told apart')[
                'pairs'][1].update(now='letters'),
             'lists its pairs otherwise'),
            ('pairs not listed', lambda r: found(r, 'told apart').update(
                pairs=[]), 'lists its pairs otherwise'),
            ('did not move otherwise', lambda r: found(
                r, 'did not move').update(runs=[['U+00E1', 'U+00E1']]),
             'what did not move is not'),
            ('did not move missing', lambda r: drop(r, 'did not move'),
             'what did not move is not'),
            ('a probe in bytes and no note', lambda r: (
                no_bytes(r), probe(r, 'now', 1).update(
                    state='pair', pair=['U+0061', 'bytes FF'],
                    from_the_end=True)), 'says it names none'),
            ('a test pair in bytes and no note', lambda r: (
                no_bytes(r), untested_bytes(r, 0)), 'says it names none'),
            ('a probe of told apart in bytes and no note', lambda r: (
                no_bytes(r), [x[1].update(pair=['U+0061', 'bytes FF'])
                              for x in (found(r, 'told apart')['probes'],
                                        probe_side(r, 'before'))]),
             'says it names none'),
            ('a count', lambda r: found(r, 'moved').update(count=2),
             'are not its characters and other strings'),
            ('runs short', lambda r: found(r, 'moved').update(
                count=2, characters=2), 'its runs hold 1'),
            ('a run backwards', lambda r: found(r, 'reversed').update(
                runs=[['U+00E5', 'U+00E4']]), 'is not a run'),
            ('a run of two kinds', lambda r: found(r, 'reversed').update(
                runs=[['U+0041', 'bytes 80']]), 'is not a run'),
            ('a run of two lengths', lambda r: found(r, 'reversed').update(
                runs=[['bytes 80', 'bytes 80 81']]), 'is not a run'),
            ('a count below zero', lambda r: found(r, 'moved').update(
                characters=-1, other_strings=2),
             'are not its characters and other strings'),
            ('runs out of order', lambda r: found(r, 'did not move').update(
                count=2, characters=2,
                runs=[['U+00E4', 'U+00E4'], ['U+00E1', 'U+00E1']]),
             'is not after the run before it'),
            ('no string', lambda r: found(r, 'moved').update(
                runs=[['X+00E5', 'X+00E5']]), 'is not a string step 11'),
            ('an unknown kind', lambda r: found(r, 'reversed').update(
                kind='sorted'), 'none of'),
            ('kinds out of order', swap, 'not in the order step 11'),
            ('moved and nothing sorts differently',
             lambda r: drop(r, 'reversed'), 'with 1 strings moved'),
            ('did not move with no pairs', lambda r: drop(r, 'told apart'),
             'with 1 strings moved'),
            ('pairs miscounted', lambda r: found(r, 'undecided').update(
                count=2), 'lists otherwise'),
            ('a pair of one', lambda r: found(r, 'undecided').update(
                pairs=[['U+0061']]), 'pairs[0] is'),
            ('listed as none', lambda r: found(r, 'moved').update(
                listed='none'), "is listed 'none' with 1 strings"),
            ('bytes and no note', lambda r: group(r).update(
                names_bytes=False), 'says it names none'),
            ('a table change with findings', lambda r: group(r).update(
                found_by='its sort table alone', names_bytes=False,
                pairs_by='none'),
             'its sort table alone'),
            ('a table change naming bytes', lambda r: group(r).update(
                found_by='its sort table alone', findings=[],
                pairs_by='none'),
             'its sort table alone'),
            ('in two groups', two, 'is in two groups'),
            ('in no group', lambda r: group(r).update(locales={
                'sv_FI': group(r)['locales']['sv_SE']}),
             'otherwise than the verdicts'),
            ('groups out of order', lambda r: r['step11']['findings'][
                'groups'].append(copy.deepcopy(group(r))),
             'is not after the group before it'),
            ('a heading skipped', lambda r: group(r).update(printed_under=1),
             'the headings are [1]'),
            ('a reach', lambda r: group(r)['locales']['sv_SE']['postgres']
             .update(reach='nowhere'), 'none of'),
            ('no codeset', lambda r: group(r)['locales']['sv_SE']['codeset']
             .update(old=''), "locales['sv_SE'] is"),
            ('the sort table', lambda r: group(r).update(sort_table={
                'state': 'reported', 'why': 'x'}), 'sort_table.state is'),
            ('a key less', lambda r: group(r).pop('names_bytes'),
             'has the keys'),
        ]
        # A byte in the pair of a level no chain is tested at, the pairs
        # unchanged, is named nowhere (as th_TH's accents pair in TIS-620
        # on RHEL 8 and 9, FF 5F): read.
        r = copy.deepcopy(self.good)
        no_bytes(r)
        untested_bytes(r, 2)
        self.assertEqual(held_whole(r), r)
        # The string of bytes E5 moved, and U+00E5, the same number, did
        # not: spans of strings of two kinds are kept apart.
        r = copy.deepcopy(self.good)
        found(r, 'moved').update(characters=0, other_strings=1,
                                 runs=[['bytes E5', 'bytes E5']])
        found(r, 'did not move').update(count=2, characters=2,
                                        runs=[['U+00E4', 'U+00E5']])
        self.assertEqual(held_whole(r), r)
        for name, change, msg in cases:
            with self.subTest(case=name):
                r = copy.deepcopy(self.good)
                change(r)
                with self.assertRaisesRegex(rd.ReportError, re.escape(msg)):
                    held_whole(r)

    def test_pairs_read_from_the_tables_that_do_not_hang_together(self):
        """A group whose pairs were read from the sort tables (told apart
        compares ['table'], each chain measured 'table' in a table state,
        the chain with no test named by no test text, undecided 'tables'
        with each pair's reasons and relations), read whole, and with a
        count of pairs proven unchanged; then it, the sample group
        (compared by the measured test pairs, with why the tables were not
        read) and the run's `!!` on the tables, each written wrong alone,
        refused for the reason named, each check and each half of a check
        of two parts with its own case."""
        def group(r):
            return r['step11']['findings']['groups'][0]

        def found(r, kind):
            return next(x for x in group(r)['findings']
                        if x['kind'] == kind)

        def drop(r, kind):
            group(r)['findings'].remove(found(r, kind))

        def chain(r, i):
            return found(r, 'told apart')['chains'][i]

        def add(r, kind, before):
            x = copy.deepcopy(next(y for y in group(self.good)['findings']
                                   if y['kind'] == kind))
            f = group(r)['findings']
            f.insert([y['kind'] for y in f].index(before), x)

        def warn(r, kind, data):
            r['warnings']['step11']['items'].append(rd.warning_item(
                os.path.join(self.d, 'warned.jsonl'), kind, data, '!! x'))

        def tables(r):
            group(r)['pairs_by'] = 'tables'
            for kind in ('not from tables', 'probes changed', 'left out'):
                drop(r, kind)
            t = found(r, 'told apart')
            t.update(compared=['table'], pairs=[
                {'strings': ['U+00E4', 'U+00E5'], 'before': 'table 2',
                 'now': 'table 1'},
                {'strings': ['U+00E5', 'U+00E4'], 'before': 'not at all',
                 'now': 'table 3 start'}])
            t['chains'][0].update(before='table 2', now='table 1',
                                  measured='table', test={
                                      'state': 'pair', 'level': 'table',
                                      'before': '>', 'now': '<',
                                      'text': ['U+00E4', 'U+00E5']})
            t['chains'][1].update(before='not at all', now='table 3 start',
                                  measured='table')
            found(r, 'undecided').update(
                why='tables', relations=[['table 1 start', 'table 1 start']],
                reasons=[[{'machine': 'both', 'reason': 'backward',
                           'beside': False},
                          {'machine': 'none', 'reason': 'joins',
                           'beside': False},
                          {'machine': 'old', 'reason': 'ends',
                           'beside': True}]])
            f = group(r)['findings']
            f.insert([y['kind'] for y in f].index('undecided'), {
                'kind': 'no test text', 'count': 1,
                'pairs': [['U+00E5', 'U+00E4']]})
            return r

        def on_tables(change):
            return lambda r: (tables(r), change(r))

        def undecided(r):
            return found(r, 'undecided')

        def reason(r, **more):
            undecided(r)['reasons'][0][0].update(more)

        def no_text(r):
            return found(r, 'no test text')

        PROVEN = 'alike_with_the_same_text_before_and_after_both'

        def bang(r, code):
            warn(r, 'tables_not_used', {'code': code})

        def no_pairs(r):
            drop(r, 'told apart')
            drop(r, 'did not move')
            # Its chains with no test text go with it.
            if any(x['kind'] == 'no test text' for x in group(r)['findings']):
                drop(r, 'no test text')

        def measured(r):
            # Undecided by the measured test pairs: no reasons, no
            # relations.
            undecided(r).update(why='measured')
            for k in ('reasons', 'relations'):
                undecided(r).pop(k)

        def bare(r):
            # No finding that says how the pairs were compared.
            no_pairs(r)
            for kind in ('not from tables', 'probes changed', 'left out',
                         'undecided'):
                drop(r, kind)

        cases = [
            # told apart, read from the tables
            ('a relation of the measured test pairs', on_tables(
                lambda r: chain(r, 0).update(before='letters')),
             '.chains[0].before is'),
            ('a chain measured on both machines', on_tables(
                lambda r: chain(r, 0).update(measured='both')),
             '.chains[0].measured is'),
            ('alike, not one the beginning of the other, with no test',
             on_tables(lambda r: chain(r, 0).update(
                 before='table 1', test={'state': 'none'})),
             'alike before and now'),
            # the kinds and the why step 11 no longer writes
            ('read otherwise', on_tables(lambda r: group(r)[
                'findings'].append({'kind': 'read otherwise', 'count': 1,
                                    'pairs': [['U+00E4', 'U+00E5']]})),
             "kind is 'read otherwise'"),
            ('undecided, each the beginning of the other', on_tables(
                lambda r: undecided(r).update(why='start on both')),
             "why is 'start on both'"),
            # no test text: the chains told apart with no test, by their
            # first pair, all of them and only them
            ('no test text, counted otherwise', on_tables(
                lambda r: no_text(r).update(count=2)),
             'counts 2 pairs and lists'),
            ('no test text, with a why', on_tables(
                lambda r: no_text(r).update(why='tables')),
             "has the keys ['count', 'kind', 'pairs', 'why']"),
            ('no test text, left out', on_tables(
                lambda r: group(r)['findings'].remove(no_text(r))),
             'no test text names 0 pair(s), told apart has 1 chain(s)'),
            ('no test text, another pair', on_tables(
                lambda r: no_text(r).update(pairs=[['U+00E4', 'U+00E5']])),
             'no test text names 1 pair(s), told apart has 1 chain(s)'),
            ('no test text, the chain tested', on_tables(
                lambda r: chain(r, 1).update(test={
                    'state': 'pair', 'level': 'table', 'before': '>',
                    'now': '<',
                    'text': ['U+00E4', 'U+00E5']})),
             'no test text names 1 pair(s), told apart has 0 chain(s)'),
            # The test text of a chain read from the tables (TEST_TEXT),
            # and only there.
            ('a test text left out', on_tables(
                lambda r: chain(r, 0)['test'].pop('text')),
             ".test has the keys ['before', 'level', 'now', 'state'], not "
             "['before', 'level', 'now', 'state', 'text']"),
            ('a test text of a pair measured',
             lambda r: chain(r, 0)['test'].update(text=['U+00E4', 'U+00E5']),
             ".test has the keys ['before', 'level', 'now', 'state', "
             "'text'], not ['before', 'level', 'now', 'state']"),
            ('a test text not a list', on_tables(
                lambda r: chain(r, 0)['test'].update(text='U+00E4')),
             ".test.text is 'U+00E4'"),
            ('a test text of one string', on_tables(
                lambda r: chain(r, 0)['test'].update(text=['U+00E4'])),
             ".test.text is ['U+00E4']"),
            ('a test text of three strings', on_tables(
                lambda r: chain(r, 0)['test'].update(
                    text=['U+00E4', 'U+00E5', 'U+00E6'])),
             ".test.text is ['U+00E4', 'U+00E5', 'U+00E6']"),
            ('a test text not named', on_tables(
                lambda r: chain(r, 0)['test'].update(text=['U+00E4', 'x'])),
             ".test.text is ['U+00E4', 'x']"),
            ('a test text in lower case', on_tables(
                lambda r: chain(r, 0)['test'].update(
                    text=['U+00e4', 'U+00E5'])),
             ".test.text is ['U+00e4', 'U+00E5']"),
            # findings.several, a key held() asks for, and a bool.
            ('several left out',
             lambda r: r['step11']['findings'].pop('several'),
             "has the keys ['groups', 'state', 'tables_only'], not "
             "['groups', 'several', 'state', 'tables_only']"),
            ('several not a bool',
             lambda r: r['step11']['findings'].update(several=1),
             '.several is 1'),

            # undecided from the tables: relations and reasons
            ('undecided from the tables, no reasons', on_tables(
                lambda r: undecided(r).pop('reasons')),
             "has the keys ['count', 'kind', 'pairs', 'relations', 'why']"),
            ('undecided by the measurement, with reasons', on_tables(
                lambda r: (no_pairs(r), undecided(r).update(
                    why='measured'))),
             "has the keys ['count', 'kind', 'pairs', 'reasons', "
             "'relations', 'why']"),
            ('relations, one too many', on_tables(
                lambda r: undecided(r)['relations'].append(
                    ['table 1', 'table 1'])),
             '.relations are not one per pair'),
            ('relations, not two', on_tables(
                lambda r: undecided(r)['relations'][0].pop()),
             ".relations[0] is ['table 1 start']"),
            ('a relation of the measured test pairs', on_tables(
                lambda r: undecided(r).update(
                    relations=[['letters', 'letters']])),
             ".relations[0] is 'letters'"),
            ('a relation read otherwise on the two machines', on_tables(
                lambda r: undecided(r)['relations'][0].__setitem__(
                    1, 'table 2 start')),
             "a pair not decided is read 'table 1 start' and "
             "'table 2 start'"),
            ('bytes against a level other than 1', on_tables(
                lambda r: undecided(r).update(
                    relations=[['bytes start', 'table 2 start']])),
             "a pair not decided is read 'bytes start' and "
             "'table 2 start'"),
            ('bytes against level 1, one the beginning of the other on one '
             'only', on_tables(
                lambda r: undecided(r).update(
                    relations=[['bytes', 'table 1 start']])),
             "a pair not decided is read 'bytes' and 'table 1 start'"),
            ('reasons, one too many', on_tables(
                lambda r: undecided(r)['reasons'].append(
                    [{'machine': 'both', 'reason': 'limit',
                      'beside': False}])),
             '.reasons are not one per pair'),
            ('no reason', on_tables(
                lambda r: undecided(r).update(reasons=[[]])),
             '.reasons[0] is []'),
            ('a reason with no beside', on_tables(
                lambda r: undecided(r)['reasons'][0][0].pop('beside')),
             "has the keys ['machine', 'reason']"),
            ('a reason of no machine', on_tables(
                lambda r: reason(r, machine='all')),
             ".machine is 'all'"),
            ('a reason of no code', on_tables(
                lambda r: reason(r, reason='start on both')),
             ".reason is 'start on both'"),
            ('a reason whose beside is no boolean', on_tables(
                lambda r: reason(r, beside=0)),
             '.beside is 0'),
            ('a reason twice', on_tables(
                lambda r: undecided(r)['reasons'][0].append(
                    {'machine': 'old', 'reason': 'backward',
                     'beside': False})),
             "gives 'backward' twice"),
            # proven: a count, in the data alone
            ('proven, no pair', on_tables(
                lambda r: group(r)['findings'].append(
                    {'kind': 'proven', PROVEN: 0})),
             'counts 0 pairs'),
            ('proven, another key', on_tables(
                lambda r: group(r)['findings'].append(
                    {'kind': 'proven', 'count': 3})),
             "has the keys ['count', 'kind']"),
            ('proven, by the measured test pairs', lambda r: group(r)[
                'findings'].append({'kind': 'proven', PROVEN: 3}),
             'both by the sort tables and by the measured test pairs'),
            ('alike, one the beginning of the other, with no test',
             on_tables(lambda r: chain(r, 1).update(before='table 3 start')),
             'alike before and now'),
            ('the measured test pairs beside', on_tables(
                lambda r: add(r, 'left out', 'told apart')),
             'the measured test pairs said changed or left out beside them'),
            # not from tables, undecided
            ('a why of the run', lambda r: found(
                r, 'not from tables').update(why='code'), '.why is'),
            ('no why', lambda r: found(r, 'not from tables').update(text=''),
             '.text is'),
            ('a why that is no text', lambda r: found(
                r, 'not from tables').update(text=5), '.text is'),
            ('undecided for another why', lambda r: found(
                r, 'undecided').update(why='table'), '.why is'),
            # the run's `!!` on pairs not read from the tables
            ('a code of no why', lambda r: (
                drop(r, 'not from tables'), bang(r, 'open'),
                r['warnings']['step11']['items'][-1]['data'].update(
                    code='unknown')), "data code is 'unknown'"),
            ('said twice', on_tables(lambda r: (bang(r, 'open'),
                                                bang(r, 'open'))),
             'tables_not_used said 2 times'),
            ('differs, the tables agreeing', lambda r: (
                drop(r, 'not from tables'), bang(r, 'differs')),
             "tables_not_used says 'differs' and tables_disagree is said: "
             'False'),
            ('the tables disagreeing, no `!!`', on_tables(lambda r: warn(
                r, 'tables_disagree', {'names': ['xx'], 'more': 0})),
             'tables_not_used says None and tables_disagree is said: True'),
            # how a group's pairs were compared
            ('read from the tables, undecided by the measurement',
             on_tables(measured),
             'both by the sort tables and by the measured test pairs'),
            ('undecided from the tables, probes changed', on_tables(
                lambda r: (no_pairs(r),
                           add(r, 'probes changed', 'undecided'))),
             'both by the sort tables and by the measured test pairs'),
            ('undecided from the tables, a level left out', on_tables(
                lambda r: (no_pairs(r), add(r, 'left out', 'undecided'))),
             'both by the sort tables and by the measured test pairs'),
            ('read from the tables, and why not', on_tables(
                lambda r: add(r, 'not from tables', 'told apart')),
             'and reads them there'),
            ('the `!!`, and pairs read from the tables', on_tables(
                lambda r: bang(r, 'open')),
             "no pair is read from the sort tables ('open')"),
            ('the `!!`, and a group that says why', lambda r: bang(
                r, 'open'), "no pair is read from the sort tables ('open')"),
            ('no `!!`, and a group that says not why', lambda r: drop(
                r, 'not from tables'), 'says not why'),
            # how its pairs were compared (pairs_by)
            ('by the measured test pairs, no line and nothing else',
             lambda r: (bare(r), group(r).update(pairs_by='measured')),
             "pairs by 'measured', and its findings and the run say "
             "'tables'"),
            ('by the run, with no `!!`', lambda r: (
                bare(r), group(r).update(pairs_by='run')),
             "pairs by 'run', and its findings and the run say 'tables'"),
            ('by the tables, with the line that says why', lambda r: group(
                r).update(pairs_by='tables'),
             "pairs by 'tables', and its findings and the run say "
             "'measured'"),
            ('by the tables, with the line, no `!!` reported', lambda r: (
                group(r).update(pairs_by='tables'), r['warnings'].update(
                    step11={'state': 'not reported', 'why': 'x'})),
             "pairs by 'tables', and its findings say otherwise"),
            ('none, found by step 11', lambda r: group(r).update(
                pairs_by='none'), "pairs by 'none', found by 'step 11'"),
            ('another way', lambda r: group(r).update(pairs_by='x'),
             '.pairs_by is'),
        ]
        r = tables(copy.deepcopy(self.good))
        self.assertEqual(held_whole(r), r)
        # Read alike, not one the beginning of the other, with a test
        # text; and pairs proven unchanged, counted: both read whole.
        chain(r, 0).update(before='table 1')
        found(r, 'told apart')['pairs'][0]['before'] = 'table 1'
        group(r)['findings'].append({'kind': 'proven', PROVEN: 3})
        self.assertEqual(held_whole(r), r)
        # A pair not decided between two machines that compare bytes:
        # its relation, 'bytes start', names no string, and a group that
        # names none by its bytes is read whole.
        undecided(r).update(pairs=[['U+0061', 'U+0062']],
                            relations=[['bytes start', 'bytes start']])
        group(r)['names_bytes'] = False
        self.assertEqual(held_whole(r), r)
        # Between a machine that compares bytes and one whose table tells
        # the pair apart at level 1, either way round: read whole.
        for rel in (['bytes start', 'table 1 start'],
                    ['table 1 start', 'bytes start'], ['bytes', 'table 1']):
            undecided(r)['relations'] = [rel]
            self.assertEqual(held_whole(r), r)
        undecided(r)['relations'] = [['bytes start', 'bytes start']]
        # A test text of several code points, which the note under the
        # changes explains; one in bytes with a space, which it does not;
        # and two strings named alike (two byte strings of one character):
        # each read whole.
        for txt in (['U+0063 U+0068', 'U+00E5'], ['bytes 80 81', 'U+00E5'],
                    ['U+00E4', 'U+00E4']):
            t = tables(copy.deepcopy(self.good))
            chain(t, 0)['test']['text'] = txt
            self.assertEqual(held_whole(t), t)
        for name, change, msg in cases:
            with self.subTest(case=name):
                r = copy.deepcopy(self.good)
                change(r)
                with self.assertRaisesRegex(rd.ReportError, re.escape(msg)):
                    held_whole(r)

    def test_the_postgres_names_of_the_locales_not_known(self):
        """Each `!!` of locales not known to be unchanged writes the
        PostgreSQL names of exactly the locales it names (KINDS'
        _postgres_names, WHOLE): each written otherwise alone refused."""
        datas = {
            'glibc_refused': {'locales': [
                {'name': 'a', 'side': 'old', 'categories': ['LC_COLLATE']},
                {'name': 'a', 'side': 'new', 'categories': ['LC_CTYPE']}]},
            'not_measured': {'locales': [
                {'name': 'a', 'reason': 'error', 'side': 'both',
                 'why': 'w'}]},
            'not_on_new_machine': {'locales': ['a']}}
        for kind, d in datas.items():
            ok = dict(d, postgres=pg_of('a'))
            rd.warning_item('x', kind, ok, '!! x')
            entry = pg_of('a')['a']
            for name, pg, msg in (
                    ('left out', None, 'has not the keys'),
                    ('not an object', [], 'data postgres is []'),
                    ('empty', {}, 'data postgres is {}'),
                    ('a key more', {'a': dict(entry, x=1)},
                     'data postgres is'),
                    ('a key less', {'a': {k: v for k, v in entry.items()
                                          if k != 'alias'}},
                     'data postgres is'),
                    ('a reach of none', {'a': dict(entry, reach='nowhere')},
                     'data postgres is'),
                    ('an alias not a string', {'a': dict(entry, alias=0)},
                     'data postgres is'),
                    ('a locale more', pg_of('a', 'b'), 'cannot be written'),
                    ('another locale', pg_of('b'), 'cannot be written')):
                with self.subTest(kind=kind, case=name):
                    bad = dict(d) if pg is None else dict(d, postgres=pg)
                    with self.assertRaisesRegex(rd.ReportError,
                                                re.escape(msg)):
                        rd.warning_item('x', kind, bad, '!! x')

    def only_old_folder(self):
        """setUp's run in a folder of its own, made self.d, with
        UNKNOWN_SQL's two locales only on the old machine (their verdicts,
        and their `!!`, not_on_new_machine, with the PostgreSQL names
        PG_AMPM gives them; report_data.step11_stored draws the also of
        their entry no SQL file checks from their encodings, CODESETS)."""
        self.d = tempfile.mkdtemp(prefix='report_data_')
        self.addCleanup(shutil.rmtree, self.d, True)
        step2_files(self.d, **MACHINES)
        # Step 2 read them on the old machine, as it reads every locale of
        # a machine.
        aliases, ((old, new), untraced), sums = _STEP2_NAMES[self.d]
        _STEP2_NAMES[self.d] = (aliases, ((sorted(old + list(PG_AMPM)), new),
                                          untraced), sums)
        step11_files(self.d)
        _STEP11[self.d].update({n: ('only old', '-') for n in PG_AMPM})
        step0_rows(self.d, STEP0_ODD)
        step1_rows(self.d, [('machine_not_checked', {}),
                            ('collation_version_same', {})],
                   versions={'glibc-2.28': '2.28', 'glibc-2.34': '2.28'})
        with mock.patch.dict(SAMPLES, not_on_new_machine=(
                {'locales': sorted(PG_AMPM), 'postgres': PG_AMPM}, '-')):
            warnings_rows(self.d, 11, [
                'tag_names_no_release', 'other_encoding',
                'not_on_new_machine', 'closing'])

    def test_the_also_of_each_entry_no_sql_file_checks(self):
        """_sql_also_held: the "also" of an entry about locales not known to
        be unchanged is what also_from says of the PostgreSQL names the data
        gives them (the `!!`'s), none where it says nothing; an entry about
        a group's order or the character rules is not held, nor one of
        locales not known where the warnings were not reported. Each written
        otherwise alone refused; and held() runs it on the run's entries and
        step 11's `!!`."""
        pg = copy.deepcopy(PG_AMPM)
        warned = {'state': 'reported', 'items': [rd.warning_item(
            'x', 'not_on_new_machine', {'locales': sorted(pg),
                                        'postgres': pg}, '!! x')]}
        order = {'about': 'order', 'names': ['sv_SE'], 'why': 'w'}
        ctype = SQL['not_checked'][0]
        held = [order, dict(UNKNOWN_SQL), ctype]
        rd._sql_also_held('x', held, warned)
        # The warnings not reported: the entry of locales not known is not
        # held.
        rd._sql_also_held('x', [order, dict(UNKNOWN_SQL, also='y'), ctype],
                          {'state': 'not reported', 'why': 'w'})
        for name, entries, w, msg in (
                ('locales not known also called otherwise',
                 [dict(UNKNOWN_SQL, also='database locale x')],
                 warned, "x[0].also is 'database locale x', its names say "
                 "'collation \"en_US@ampm\" where the database encoding is "
                 "UTF-8; database locale en_US.UTF-8@ampm'"),
                ('locales not known, no `!!` names them', [UNKNOWN_SQL],
                 {'state': 'reported', 'items': []},
                 "x[0] names ['en_US.utf8@ampm', 'en_US@ampm'], whose "
                 "PostgreSQL names the data does not give")):
            with self.subTest(case=name):
                with self.assertRaisesRegex(rd.ReportError, re.escape(msg)):
                    rd._sql_also_held('x', entries, w)
        # held() runs it on the run's entries and step 11's `!!`: the entry
        # the run's database draws of two locales only on the old machine, its
        # also from their encodings, read whole; written otherwise in the
        # report than their `!!` say, refused.
        self.only_old_folder()
        r = self.written(**ON_MACHINES)
        self.assertEqual(r['step11']['sql']['not_checked'][0], UNKNOWN_SQL)
        r['step11']['sql']['not_checked'][0]['also'] = 'database locale x'
        with self.assertRaisesRegex(rd.ReportError, re.escape(
                "step11.sql.not_checked[0].also is 'database locale x', its "
                "names say 'collation \"en_US@ampm\" where the database "
                "encoding is UTF-8; database locale en_US.UTF-8@ampm'")):
            held_whole(r)

    def sort_table(self, r, table, rows=(), found_by='step 11'):
        """R with its one group's sort table TABLE, found by FOUND_BY,
        and ROWS of the characters file under the line of its table
        (where the table changed): (characters, kind) each. A table that
        names items and writes none (naming.items) is given ROWS as its
        items, as locale_order.table_data writes them."""
        g = r['step11']['findings']['groups'][0]
        nm = table.get('naming') if isinstance(table, dict) else None
        if isinstance(nm, dict) and nm.get('state') == 'named' and \
                'items' not in nm:
            table = dict(table, naming=dict(nm, items=[
                [kind, chars] for chars, kind in rows]))
        g['sort_table'] = table
        if found_by != 'step 11':
            g.update(found_by=found_by, findings=[], names_bytes=False,
                     pairs_by='none')
        old = r['step11']['characters']['rows']
        rest = [x for x in old if x[1] != 'sort table changed']
        head = []
        if isinstance(table, dict) and table.get('state') == 'changed':
            head = [['sv_SE', 'sort table changed', '-',
                     'its compiled sort table changed', '-', '-', '-', '-']]
            head += [['sv_SE', 'sort table changed', chars,
                      rd.NAMED_HOW[kind], '-', '-', '-', 'compiled table']
                     for chars, kind in rows]
        r['step11']['characters']['rows'] = head + rest
        return r

    def tables_warned(self, r, disagree=(), not_compared=(), more=0):
        """R with the tables' `!!` naming DISAGREE and NOT_COMPARED, each
        list cutting MORE names it does not print."""
        items = r['warnings']['step11']['items']
        p = os.path.join(self.d, 'warned.jsonl')
        if disagree:
            items.append(rd.warning_item(p, 'tables_disagree', {
                'names': list(disagree), 'more': more}, '!! x'))
            # Then no pair is read from the tables (table_verdicts), and no
            # group says why on its own line: the run says it once.
            items.append(rd.warning_item(p, 'tables_not_used', {
                'code': 'differs'}, '!! x'))
            for g in r['step11']['findings']['groups']:
                g['findings'] = [x for x in g['findings']
                                 if x['kind'] != 'not from tables']
                if g['pairs_by'] != 'none':
                    g['pairs_by'] = 'run'
        if not_compared:
            items.append(rd.warning_item(p, 'tables_not_compared', {
                'groups': [{'why': 'x', 'names': list(not_compared),
                            'more': more}]}, '!! x'))
        return r

    def second_changed(self, r):
        """R with a second changed locale, xx, beside sv_SE in its group,
        every count and line of the run that holds a locale holding it too:
        a list of the tables' `!!` can then name one and cut the other, as
        a real run's list cuts past its first 20."""
        s = r['step11']
        g = s['findings']['groups'][0]
        g['locales']['xx'] = copy.deepcopy(g['locales']['sv_SE'])
        s['verdicts']['xx'] = {'verdict': 'changed',
                               'words': 'the order changes'}
        s['counts']['changed'] += 1
        for m in s['counts']['machines'].values():
            m['locales'] += 1
        c = s['checks']
        c['charmaps']['checked'] += 1
        c['money']['compared'] += 1
        c['postgres_use']['lines']['xx'] = 'converts'
        c['postgres_use']['converts'] += 1
        c['ctype']['lines']['xx'] = 'utf8'
        by_name = r['step2']['rules_by_name']['locales']['by_name']
        by_name['xx'] = copy.deepcopy(by_name['sv_SE'])
        return r

    def test_sort_tables_that_do_not_hang_together(self):
        """A group's sort table (locale_order.table_data), its rows in the
        characters file and the tables' `!!`, each written wrong alone,
        refused for the reason named, each check and each half of a check
        of two parts with its own case; and each state the tool writes
        read, those no real run prints among them."""
        named = {'state': 'changed', 'step11': 'changed',
                 'reason': 'items differ',
                 'naming': {'state': 'named',
                            'counts': {'marked': 2, 'old': 0, 'new': 1,
                                       'flip': 1},
                            'more': 0, 'others': True}}
        rows = [('U+0061..U+0062', 'marked'), ('bytes 80', 'new'),
                ('U+0063', 'flip')]
        many = [(f'U+{0x100 + 2 * k:04X}', 'marked') for k in range(21)]
        # A name of several code points, which the note under the changes
        # then explains.
        several = rows[:2] + [('U+0063 U+0068', 'flip')]

        def table(**over):
            t = copy.deepcopy(named)
            t.update({k: v for k, v in over.items() if k != 'naming'})
            if 'naming' in over:
                t['naming'] = over['naming']
            return t

        def naming(**over):
            return dict(copy.deepcopy(named['naming']), **over)

        def counts(**over):
            return naming(counts=dict(named['naming']['counts'], **over))

        bare = {'state': 'changed', 'step11': 'changed',
                'reason': 'no levels on one machine'}
        reads = [
            ('named', lambda r: self.sort_table(r, named, rows)),
            ('more than the report lists', lambda r: self.sort_table(
                r, table(naming=naming(counts={'marked': 21, 'old': 0,
                                               'new': 0, 'flip': 0},
                                       more=1, others=False)), many)),
            ('one code point twice', lambda r: self.sort_table(
                r, table(naming=counts(marked=3)),
                [('U+0061..U+0062', 'marked'), ('U+0062', 'marked')]
                + rows[1:])),
            ('no levels', lambda r: self.sort_table(r, bare)),
            ('no line', lambda r: self.tables_warned(self.sort_table(
                r, {'state': 'no line'}), not_compared=['sv_SE'])),
            ('no line, a list cut', lambda r: self.tables_warned(
                self.second_changed(self.sort_table(r, {'state': 'no line'})),
                disagree=['xx'], more=1)),
            ('the record', lambda r: self.tables_warned(self.sort_table(
                r, table(naming={'state': 'record'})), disagree=['sv_SE'])),
            ('the numbering, step 11 the same', lambda r: self.sort_table(
                r, table(step11='same', naming={'state': 'numbering'}),
                found_by='its sort table alone')),
            ('unread, not measured', lambda r: self.sort_table(
                r, table(step11='unmeasured', naming={
                    'state': 'unread', 'reasons': ['on the old machine, x']}),
                found_by='its sort table alone')),
            ('levels, not measured', lambda r: self.sort_table(
                r, table(step11='unmeasured', naming={
                    'state': 'levels', 'old': 4, 'new': 3}),
                found_by='its sort table alone')),
            ('no levels, not measured', lambda r: self.sort_table(
                r, dict(bare, step11='unmeasured'),
                found_by='its sort table alone')),
            ('a name of several code points', lambda r: self.sort_table(
                r, named, several)),
        ]
        for name, change in reads:
            with self.subTest(reads=name):
                r = change(copy.deepcopy(self.good))
                if name.endswith(', not measured'):
                    r['step11']['checks']['charmaps']['checked'] = 0
                self.assertEqual(held_whole(r), r)

        def wrong(t, rws=rows, found_by='step 11'):
            return lambda r: self.sort_table(r, t, rws, found_by)
        cases = [
            # _sort_table.
            ('not an object', wrong([]), 'sort_table is []'),
            ('a state', wrong({'state': 'same'}), '.sort_table.state is'),
            ('no line, a key more', wrong({'state': 'no line', 'x': 1}),
             'has the keys'),
            ('no line of the table alone', wrong(
                {'state': 'no line'}, found_by='its sort table alone'),
             'no line of a table that alone'),
            ('step 11 unknown', wrong(table(step11='moved')),
             '.sort_table.step11 is'),
            ('a reason', wrong(table(reason='other')),
             '.sort_table.reason is'),
            ('step 11 said the same of its own change', wrong(
                table(step11='same')), "said 'same' of a change found by "
             "step 11"),
            ('step 11 said changed of the table alone', wrong(
                table(), found_by='its sort table alone'),
             "said 'changed' of a change found by its sort table alone"),
            ('no levels, naming', wrong(dict(bare, naming=named['naming'])),
             'has the keys'),
            ('items differ, no naming', wrong(dict(
                bare, reason='items differ')), 'has the keys'),
            ('naming not an object', wrong(table(naming=[])),
             '.naming is []'),
            ('a naming state', wrong(table(naming={'state': 'some'})),
             '.naming.state is'),
            ('the record, a key more', wrong(
                table(naming={'state': 'record', 'more': 0}), ()),
             'has the keys'),
            ('no reason', wrong(table(naming={'state': 'unread',
                                              'reasons': []}), ()),
             '.reasons is []'),
            ('an empty reason', wrong(table(naming={'state': 'unread',
                                                    'reasons': ['']}), ()),
             ".reasons is ['']"),
            ('reasons not a list', wrong(table(naming={'state': 'unread',
                                                       'reasons': 'x'}), ()),
             ".reasons is 'x'"),
            ('the same levels', wrong(table(naming={
                'state': 'levels', 'old': 3, 'new': 3}), ()),
             'has the levels 3 and 3'),
            ('no levels counted', wrong(table(naming={
                'state': 'levels', 'old': 0, 'new': 3}), ()),
             'has the levels 0 and 3'),
            ('a count missing', wrong(table(naming=naming(counts={
                'marked': 2, 'old': 0, 'new': 1}))), 'has the keys'),
            ('a count not a number', wrong(table(naming=counts(new='1'))),
             '.naming is'),
            ('more not a number', wrong(table(naming=naming(more=-1))),
             '.naming is'),
            ('others not a bool', wrong(table(naming=naming(others=1))),
             '.naming is'),
            ('nothing named but flips', wrong(table(naming=counts(
                marked=0, new=0, flip=1)), [('U+0063', 'flip')]),
             'names no sequence marked or on one side only'),
            ('flips beside none marked', wrong(table(naming=counts(
                marked=0)), rows[1:]), 'flip(s) beside none marked'),
            # _table_rows_held, and the rules of _table_items_held on
            # the items sort_table() gives from the rows.
            ('no rows', lambda r: self.sort_table(r, named, rows).__setitem__(
                'step11', dict(r['step11'], characters=dict(
                    r['step11']['characters'], rows=[
                        x for x in r['step11']['characters']['rows']
                        if x[1] != 'sort table changed']))),
             'the sort table rows are of []'),
            ('rows of no changed table', lambda r: self.tables_warned(
                self.sort_table(r, named, rows), not_compared=['sv_SE'])
             ['step11']['findings']['groups'][0].update(
                 sort_table={'state': 'no line'}),
             "the sort table rows are of ['sv_SE'], the changed sort "
             "tables of []"),
            ('another label', lambda r: [x.__setitem__(0, 'sv_SE,sv_FI')
                                         for x in self.sort_table(
                                             r, named, rows)['step11'][
                                             'characters']['rows']
                                         if x[1] == 'sort table changed'],
             "the sort table rows are of ['sv_SE,sv_FI']"),
            ('two runs of one label', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'].insert(
                    2, ['sv_SE', 'moved', 'U+00E5', '-', 'x', '>', '<',
                        'on both machines']),
             "the sort table rows are of ['sv_SE', 'sv_SE']"),
            ('a line with characters', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'][0]
             .__setitem__(2, 'U+0061'), 'do not open with its line'),
            ('a line with no words', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'][0]
             .__setitem__(3, '-'), 'do not open with its line'),
            ('a line with a test', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'][0]
             .__setitem__(4, 'x'), 'do not open with its line'),
            ('names where it names none', wrong(bare, rows[:1]),
             'name 1 sequence(s), its table none'),
            ('names beside the record', lambda r: self.tables_warned(
                self.sort_table(r, table(naming={'state': 'record'}),
                                rows[:1]), disagree=['sv_SE']),
             'name 1 sequence(s), its table none'),
            ('a how unknown', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'][1]
             .__setitem__(3, 'moved'), "'U+0061..U+0062', 'moved'"),
            ('not measured by the table', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'][1]
             .__setitem__(7, 'on both machines'), "'on both machines']"),
            ('a kind in two runs', wrong(table(naming=counts(marked=3)), [
                ('U+0061..U+0062', 'marked'), ('bytes 80', 'new'),
                ('U+0064', 'marked'), ('U+0063', 'flip')]),
             'the marked names are not in one run'),
            ('kinds out of order', wrong(named, [rows[1], rows[0], rows[2]]),
             "the kinds are in the order ['new', 'marked', 'flip']"),
            ('a name before the one before it', wrong(named, [
                ('U+0063..U+0064', 'marked'), ('U+0061', 'marked')]
                + rows[1:]), "'U+0061' is not after the name before it"),
            ('bytes before a character', wrong(table(naming=counts(new=2)), [
                rows[0], ('bytes 80', 'new'), ('U+0041', 'new'), rows[2]]),
             "'U+0041' is not after"),
            ('a count otherwise', wrong(table(naming=counts(marked=3))),
             "the data counts {'marked': 3"),
            ('a flip counted otherwise', wrong(table(naming=counts(flip=2))),
             "the data counts {'marked': 2, 'old': 0, 'new': 1, 'flip': 2}"),
            ('more otherwise', wrong(table(naming=naming(more=1))),
             'and the data leaves 1 out of the report'),
            ('more left out', wrong(table(naming=naming(counts={
                'marked': 21, 'old': 0, 'new': 0, 'flip': 0}, others=False)),
                many), 'and the data leaves 0 out of the report'),
            ('bytes not said', wrong(table(naming=naming(others=False))),
             'a name in bytes is True, the data says False'),
            ('bytes said of none, counted', wrong(table(naming=naming(
                counts={'marked': 2, 'old': 0, 'new': 0, 'flip': 2})),
                [rows[0], ('U+0063..U+0064', 'flip')]),
             'a name in bytes is False, the data says True'),
            ('a range backwards', wrong(table(naming=counts(new=2)), [
                rows[0], ('bytes 81..80', 'new'), rows[2]]),
             "'bytes 81..80' is not a range of strings of one length"),
            ('a range of two lengths', wrong(table(naming=counts(new=2)), [
                rows[0], ('bytes 80..80 00', 'new'), rows[2]]),
             'is not a range of strings of one length'),
            ('a name of nothing', wrong(named, [rows[0], ('80', 'new'),
                                                rows[2]]),
             "'80' is not a name of a sequence"),
            # The items, written wrong alone where the rows are right
            # (_table_items_held, then _table_rows_held).
            ('items left out', lambda r: self.sort_table(
                r, named, rows)['step11']['findings']['groups'][0][
                'sort_table']['naming'].pop('items'),
             "naming has the keys ['counts', 'more', 'others', 'state'], "
             "not ['counts', 'items', 'more', 'others', 'state']"),
            ('no items', lambda r: self.sort_table(
                r, named, rows)['step11']['findings']['groups'][0][
                'sort_table']['naming'].update(items=[]), '.items is []'),
            ('an item not a pair', lambda r: self.sort_table(
                r, named, rows)['step11']['findings']['groups'][0][
                'sort_table']['naming']['items'].__setitem__(0, ['marked']),
             ".items is [['marked'], ['new', 'bytes 80'], ['flip', "
             "'U+0063']]"),
            ('an item of no kind', lambda r: self.sort_table(
                r, named, rows)['step11']['findings']['groups'][0][
                'sort_table']['naming']['items'][2].__setitem__(0, 'moved'),
             ".items: 'moved' is not a kind"),
            ('an item named otherwise', lambda r: self.sort_table(
                r, named, rows)['step11']['findings']['groups'][0][
                'sort_table']['naming']['items'][2].__setitem__(1, 'U+0064'),
             '3 name(s), the data 3; the first that differs is number 3'),
            ('a row named otherwise', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'][3]
             .__setitem__(2, 'U+0064'),
             '3 name(s), the data 3; the first that differs is number 3'),
            ('a row of another kind', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'][3]
             .__setitem__(3, rd.NAMED_HOW['new']),
             '3 name(s), the data 3; the first that differs is number 3'),
            ('a row left out', lambda r: self.sort_table(
                r, named, rows)['step11']['characters']['rows'].pop(3),
             '2 name(s), the data 3; the first that differs is number 3'),
            # _tables_held.
            ('no line in no list', wrong({'state': 'no line'}),
             "'sv_SE' is said otherwise by the tables' warnings"),
            ('no line, another not compared', lambda r: self.tables_warned(
                self.sort_table(r, {'state': 'no line'}),
                not_compared=['xx']), "'sv_SE' is said otherwise"),
            ('no line, another in disagree', lambda r: self.tables_warned(
                self.sort_table(r, {'state': 'no line'}), disagree=['xx']),
             "'sv_SE' is said otherwise"),
            ('the record, another in disagree', lambda r: self.tables_warned(
                self.sort_table(r, table(naming={'state': 'record'}), ()),
                disagree=['xx']), "'sv_SE' is said otherwise"),
            ('the record, the other list cut', lambda r: self.tables_warned(
                self.sort_table(r, table(naming={'state': 'record'}), ()),
                not_compared=['xx'], more=1), "'sv_SE' is said otherwise"),
            ('the record not in disagree', wrong(
                table(naming={'state': 'record'}), ()),
             "'sv_SE' is said otherwise"),
            ('the numbering not compared too', lambda r: self.tables_warned(
                self.sort_table(r, table(naming={'state': 'numbering'})),
                disagree=['sv_SE'], not_compared=['sv_SE']),
             "'sv_SE' is said otherwise"),
            ('a change named and in disagree', lambda r: self.tables_warned(
                self.sort_table(r, named, rows), disagree=['sv_SE']),
             "'sv_SE' is said otherwise"),
            ('a change named and not compared', lambda r: self.tables_warned(
                self.sort_table(r, named, rows), not_compared=['sv_SE']),
             "'sv_SE' is said otherwise"),
            ('the record of the table alone in disagree',
             lambda r: self.tables_warned(self.sort_table(
                 r, table(step11='same', naming={'state': 'record'}),
                 found_by='its sort table alone'), disagree=['sv_SE']),
             "'sv_SE' is said otherwise"),
        ]
        for name, change, msg in cases:
            with self.subTest(case=name):
                r = copy.deepcopy(self.good)
                change(r)
                with self.assertRaisesRegex(rd.ReportError, re.escape(msg)):
                    held_whole(r)

    def test_verdicts_closing_and_character_sets_that_do_not_hang_together(
            self):
        """Step 11's verdicts' words, its closing, the locales its tables
        alone decided and its line on the character sets, each written
        wrong alone in the reader's example, refused for the reason named:
        what held() runs each check on."""
        def closing(state):
            def change(r):
                for i in r['warnings']['step11']['items']:
                    if i['kind'] == 'closing':
                        i['data']['state'] = state
                        i['title'] = rd.CLOSING_TITLES[state]
            return change

        def refused_bang(r):
            r['warnings']['step11']['items'].append(rd.warning_item(
                os.path.join(self.d, 'w.jsonl'), 'glibc_refused', {
                    'locales': [{'name': 'sv_SE', 'side': 'old',
                                 'categories': ['LC_COLLATE']}],
                    'postgres': pg_of('sv_SE')}, '!! x'))
        cases = [
            ('not checked beside no `!!`', lambda r: r['step11'][
                'checks'].update(charmaps={'state': 'not checked'}),
             "is 'not checked' beside 0 `!!`"),
            ('the closing', closing('plain'),
             "step 11 closes ['plain'], its verdicts 'tables'"),
            ('words of another verdict', lambda r: r['step11']['verdicts'][
                'sv_SE'].update(words='built into glibc'),
             "['sv_SE'] is 'changed' in the words"),
            ('C firm by a table', lambda r: r['step11']['verdicts'][
                'C'].update(words=rd.VERDICT_WORDS['firm', 'sort table']),
             "['C'] is firm 'sort table'"),
            ('refused by a `!!` and not by its verdict', refused_bang,
             "refuse {}, the `!!` of glibc refusing {'sv_SE': 'old'}"),
            ('tables alone, a list', lambda r: r['step11'][
                'findings'].update(tables_only='C'), 'tables_only is'),
            ('tables alone, a name twice', lambda r: r['step11'][
                'findings'].update(tables_only=['C', 'C']),
             'tables_only is'),
        ]
        for name, change, msg in cases:
            with self.subTest(case=name):
                r = copy.deepcopy(self.good)
                change(r)
                with self.assertRaisesRegex(rd.ReportError, re.escape(msg)):
                    held_whole(r)

    def test_each_tie_of_the_closing_and_the_character_sets(self):
        """Each check of _verdict_basis, _verdicts_held, _closing_held and
        _charmaps_held, and each half of one of two parts, with a case only
        it refuses, on the verdicts and `!!` the tool writes; and the states
        no run of the suite reaches read: a locale of no levels step 11
        could not measure, two machines refusing a locale for different
        categories."""
        W = rd.VERDICT_WORDS

        def basis(**v):
            return rd._verdict_basis('v', {
                n: {'verdict': a, 'words': W[a, b]}
                for n, (a, b) in v.items()})

        def warned(*items):
            return {'state': 'reported', 'items': [
                {'kind': k, 'data': d} for k, d in items]}

        firm = basis(C=('firm', 'built in'), a=('firm', 'sort table'))
        checked = {'state': 'checked', 'checked': 1, 'by_table': 0,
                   'builtin': []}
        cases = [
            # (case, call, the refusal it raises, or None where it reads)
            ('words of no verdict', lambda: rd._verdict_basis('v', {
                'a': {'verdict': 'firm', 'words': 'unchanged'}}),
             "['a'] is 'firm' in the words 'unchanged'"),
            ('words of another verdict', lambda: rd._verdict_basis('v', {
                'a': {'verdict': 'far', 'words': W['changed', '-']}}),
             "['a'] is 'far' in the words"),
            ('C not built in', lambda: basis(C=('firm', 'no levels')),
             "['C'] is firm 'no levels'"),
            ('built in, not C', lambda: basis(a=('firm', 'built in')),
             "['a'] is firm 'built in'"),
            ('no levels step 11 could not measure', lambda: basis(
                a=('firm', 'no levels, not measured')), None),
            ('refused on the old machine, the `!!` the new', lambda:
             rd._verdicts_held('v', {'a': {'verdict': 'refused',
                                          'words': W['refused', 'old']}},
                               warned(('glibc_refused', {'locales': [
                                   {'name': 'a', 'side': 'new'}]}))),
             "refuse {'a': 'old'}, the `!!` of glibc refusing {'a': 'new'}"),
            ('refused with no `!!`', lambda: rd._verdicts_held(
                'v', {'a': {'verdict': 'refused',
                            'words': W['refused', 'both']}}, warned()),
             "refuse {'a': 'both'}, the `!!` of glibc refusing {}"),
            ('refused on both, for different categories', lambda:
             rd._verdicts_held('v', {'a': {'verdict': 'refused',
                                          'words': W['refused', 'both']}},
                               warned(('glibc_refused', {'locales': [
                                   {'name': 'a', 'side': 'old'},
                                   {'name': 'a', 'side': 'new'}]}))), None),
            ('tables, a locale only as far as measured', lambda:
             rd._closing_held('w', basis(a=('firm', 'sort table'),
                                         b=('far', '-')),
                              warned(('closing', {'state': 'tables'}))),
             "closes ['tables'], its verdicts 'mixed'"),
            ('mixed, every one firm', lambda: rd._closing_held(
                'w', firm, warned(('closing', {'state': 'mixed'}))),
             "closes ['mixed'], its verdicts 'tables'"),
            ('mixed, none firm by its table', lambda: rd._closing_held(
                'w', basis(a=('firm', 'no levels'), b=('far', '-')),
                warned(('closing', {'state': 'mixed'}))),
             "closes ['mixed'], its verdicts 'plain'"),
            ('plain, one firm by its table', lambda: rd._closing_held(
                'w', basis(a=('firm', 'sort table, not measured'),
                           b=('far', '-')),
                warned(('closing', {'state': 'plain'}))),
             "closes ['plain'], its verdicts 'mixed'"),
            ('no locale unchanged', lambda: rd._closing_held(
                'w', basis(a=('changed', '-')),
                warned(('closing', {'state': 'plain'}))), None),
            ('two closings', lambda: rd._closing_held(
                'w', firm, warned(('closing', {'state': 'tables'}),
                                  ('closing', {'state': 'tables'}))),
             "closes ['tables', 'tables']"),
            # A locale of no levels step 11 found changed is in the tables'
            # `!!` of disagreeing, and one with an identical table can stay
            # firm beside it (table_verdicts): read.
            ('firm by its table, the tables disagreeing', lambda:
             rd._closing_held('w', basis(a=('firm', 'sort table'),
                                         b=('changed', '-')), warned(
                ('tables_disagree', {'names': ['b'], 'more': 0}),
                ('closing', {'state': 'tables'}))), None),
            ('checked beside a `!!`', lambda: rd._charmaps_held(
                'c', checked, [], basis(a=('changed', '-')),
                warned(('measured_in_part', {}))),
             "is 'checked' beside 1 `!!`"),
            ('not needed, a `!!` printed instead', lambda:
             rd._charmaps_held('c', {'state': 'not checked'}, [], firm,
                               warned(('charmaps_machine_not_checked', {
                                   'named_by_bytes': False}))),
             'is not checked where it was not needed'),
            ('a `!!` naming by bytes', lambda: rd._charmaps_held(
                'c', {'state': 'not checked'}, [], firm,
                warned(('charmaps_not_checked', {'named_by_bytes': True}))),
             None),
            ('a machine `!!`: a table decides, none firm', lambda:
             rd._charmaps_held('c', {'state': 'not checked'}, [],
                               basis(a=('changed', '-')),
                               warned(('charmaps_machine_not_checked', {
                                   'side': 'either', 'named_by_bytes': False,
                                   'tables_decide': True}))),
             'says a sort table decides: True, the verdicts count 0'),
            ('a machine `!!`: no table decides, one firm', lambda:
             rd._charmaps_held('c', {'state': 'not checked'}, [],
                               basis(a=('firm', 'sort table'),
                                     b=('far', '-')),
                               warned(('charmaps_machine_not_checked', {
                                   'side': 'old', 'named_by_bytes': False,
                                   'tables_decide': False}))),
             'says a sort table decides: False, the verdicts count 1'),
            ('a machine `!!`: a table decides, one firm', lambda:
             rd._charmaps_held('c', {'state': 'not checked'}, [],
                               basis(a=('firm', 'sort table'),
                                     b=('far', '-')),
                               warned(('charmaps_machine_not_checked', {
                                   'side': 'old', 'named_by_bytes': False,
                                   'tables_decide': True}))), None),
            ('no `!!` read', lambda: rd._charmaps_held(
                'c', {'state': 'not checked'}, [], firm,
                {'state': 'not reported', 'why': 'x'}), None),
        ]
        for name, call, msg in cases:
            with self.subTest(case=name):
                if msg is None:
                    call()
                    continue
                with self.assertRaisesRegex(rd.ReportError, re.escape(msg)):
                    call()

    def test_the_closing_and_character_set_constants_are_locale_orders(
            self):
        """The verdicts, their words and the closings that the reader allows
        are those locale_order writes by, the verdicts and what decides them
        that the run's database allows (run_store.VERDICT_BASES and CHANGED)
        are locale_order's, and C and POSIX, as the reader and the database
        name them, are node_charmaps' built-in locales; locale_order refuses
        to print outside them: one it added and the reader or the database
        did not would refuse a real run."""
        import locale_order as lo
        import node_charmaps as nc
        import run_store as rs
        for name in ('VERDICTS', 'VERDICT_WORDS'):
            with self.subTest(name=name):
                self.assertEqual(getattr(rd, name), getattr(lo, name))
        self.assertNotIn(rs.CHANGED, rs.VERDICT_BASES)
        self.assertEqual(sorted(rs.VERDICT_BASES + (rs.CHANGED,)),
                         sorted(lo.VERDICT_WORDS))
        self.assertEqual(len(set(rs.VERDICT_BASES)), len(rs.VERDICT_BASES))
        self.assertEqual(rd.BUILTIN, tuple(nc.BUILTIN))
        self.assertEqual(rs.BUILT_IN,
                         tuple(n.encode() for n in nc.BUILTIN))
        self.assertEqual(set(rd.CLOSING_TITLES), set(lo.CLOSINGS))
        for d in ({'state': 'not checked'}, {'state': 'x'},
                  {'state': 'checked', 'checked': 1, 'by_table': 0,
                   'builtin': ['POSIX', 'C']}):
            with self.subTest(charmaps=d), self.assertRaises(ValueError):
                lo.charmaps_text(d)
        for args in (('firm',), ('firm', 'x'), ('refused', 'either')):
            with self.subTest(words=args), self.assertRaises(ValueError):
                lo.verdict_of(*args)
        with self.assertRaises(ValueError):
            lo.run_findings({}, {}, [], [], [], [], closing='x',
                            levels={})

    def test_the_sort_table_constants_are_locale_orders(self):
        """What step 11 said, the states of what a table names, the words
        of each kind of name and the escapes of a label the reader allows
        are those locale_order writes by, and so are the reasons, each
        written here; and locale_order refuses to write a sort table
        outside them: one it added and the reader did not would refuse a
        real run."""
        import locale_order as lo
        for name in ('TABLE_STEP11', 'TABLE_NAMED', 'NAMED_HOW',
                     'TSV_ESCAPES', 'TABLE_LEVELS'):
            with self.subTest(name=name):
                self.assertEqual(getattr(rd, name), getattr(lo, name))
        # Why a locale was not measured, and why a sort table changed: each
        # as locale_order writes it.
        side = {'corpus': 'x', 'chars': 1, 'codeset': 'UTF-8'}
        self.assertEqual(
            [x['reason'] for old, levels in (
                (dict(side, corpus='y'), []), ({'error': 'w'}, []),
                (side, [('old', 9)]))
             for x in lo.unmeasured_data({'name': 'a', 'old': old,
                                          'new': side, 'levels': levels})],
            list(rd.UNMEASURED_REASONS))
        self.assertEqual(
            (lo.table_data(lo.NO_LEVELS_ONE, 'same', None)['reason'],
             lo.table_data(None, 'same', lo.table_named(
                 {'state': 'record'}))['reason']), rd.TABLE_REASONS)
        for args in (({'state': 'same'}, ()),
                     ({'state': 'named', 'counts': {}}, ()),
                     ({'state': 'record'}, (('marked', 'U+0061'),))):
            with self.subTest(named=args), self.assertRaises(ValueError):
                lo.table_named(*args)
        record = lo.table_named({'state': 'record'})
        for args in ((None, 'moved', record), (lo.NO_LEVELS_ONE, 'same',
                                                record),
                     (None, 'same', None), ('other', 'same', None)):
            with self.subTest(data=args[:2]), self.assertRaises(ValueError):
                lo.table_data(*args)
        self.assertEqual(lo.table_data(None, 'same', record),
                         {'state': 'changed', 'step11': 'same',
                          'reason': 'items differ',
                          'naming': {'state': 'record'}})

    def test_the_unchanged_report_is_read(self):
        self.assertEqual(held_whole(self.good), self.good)

    def test_a_section_missing(self):
        for key in ('run', 'compared', 'step2', 'step11', 'warnings'):
            with self.subTest(key=key):
                self.refuses(lambda r: r.pop(key))

    def test_a_key_added(self):
        self.refuses(lambda r: r['step2'].update(extra=1))
        self.refuses(lambda r: r['step11']['verdicts']['C'].update(x='y'))

    def test_a_key_missing_inside(self):
        self.refuses(lambda r: r['step2']['listed'].pop('not_compared'))
        self.refuses(lambda r: r['step2']['removed']['rows'][0].pop('to'))
        self.refuses(lambda r: r['step11'].pop('rules_beside'))

    def test_step_2s_rules_not_reported_in_part(self):
        """Step 2's rules, their characters and Removed are one drawing
        of its rows: one or two of them not reported is refused; the three
        together are read (step 2 did not get to its notes)."""
        nr = {'state': 'not reported', 'why': 'no rules'}
        three = ('rules', 'rules_characters', 'removed')
        for parts in ([('rules',), ('rules_characters',), ('removed',)]
                      + [tuple(p for p in three if p != q) for q in three]):
            with self.subTest(parts=parts):
                r = copy.deepcopy(self.good)
                for p in parts:
                    r['step2'][p] = dict(nr)
                with self.assertRaisesRegex(rd.ReportError,
                                            r'only \[.*\] of the rules, '
                                            'their characters and Removed '
                                            'are not reported'):
                    held_whole(r)
        # The three, and step 2's `!!`, which it reports where it got to
        # its notes, not reported (filter_lc_collate_changes.step2_ended).
        r = copy.deepcopy(self.good)
        for p in three:
            r['step2'][p] = dict(nr)
        r['warnings']['step2'] = {'state': 'not reported', 'why': 'no notes'}
        self.assertEqual(held_whole(r)['step2']['rules'], nr)
        # Step 2's `!!` reported where its rules are not, or not where they
        # are: refused.
        for gone in (three, ()):
            with self.subTest(gone=gone):
                r = copy.deepcopy(self.good)
                for p in gone:
                    r['step2'][p] = dict(nr)
                if not gone:
                    r['warnings']['step2'] = {'state': 'not reported',
                                              'why': 'no notes'}
                with self.assertRaisesRegex(rd.ReportError,
                                            'warnings.step2 is '):
                    held_whole(r)

    def test_a_state_outside_its_list(self):
        for path in (('step2', 'listed'), ('step2', 'removed'),
                     ('step2', 'rules_by_name'), ('step11',),
                     ('step11', 'rules_beside'), ('step11', 'characters'),
                     ('run', 'machines'), ('warnings', 'step0'),
                     ('warnings', 'step1'), ('warnings', 'step2'),
                     ('compared',),
                     ('step2', 'rules')):
            with self.subTest(path=path):
                def change(r):
                    x = r
                    for k in path:
                        x = x[k]
                    x['state'] = 'clean'
                self.refuses(change)

    def test_counts_reported_wherever_step_11_is(self):
        """Step 11's counts, drawn from its verdicts, are reported wherever
        step 11 is: data that says they are not, refused by their
        state."""
        r = copy.deepcopy(self.good)
        self.assertEqual(r['step11']['state'], 'reported')
        r['step11']['counts'] = {'state': 'not reported',
                                 'why': 'the step wrote no verdicts'}
        with self.assertRaisesRegex(rd.ReportError,
                                    r'step11\.counts\.state'):
            held_whole(r)

    def test_findings_reported_wherever_step_11_is(self):
        """Step 11's findings, drawn from what it wrote into the run's
        database, are reported wherever step 11 is: data that
        says they are not, refused by their state."""
        r = copy.deepcopy(self.good)
        self.assertEqual(r['step11']['state'], 'reported')
        r['step11']['findings'] = {'state': 'not reported',
                                   'why': 'the step wrote no groups'}
        with self.assertRaisesRegex(rd.ReportError,
                                    r'step11\.findings\.state'):
            held_whole(r)

    def test_checks_and_sql_reported_wherever_step_11_is(self):
        """In the report this class reads, of a run whose step 11 wrote
        them, step 11's checks and what it says of its SQL files, drawn
        from what it wrote into the run's database with its verdicts, are
        reported."""
        for part in ('checks', 'sql'):
            with self.subTest(part=part):
                r = copy.deepcopy(self.good)
                self.assertEqual(r['step11']['state'], 'reported')
                self.assertEqual(r['step11'][part]['state'], 'reported')

    def test_counts_that_do_not_add_up(self):
        """Step 11's counts, each written wrong alone: every count and
        each machine's number of locales, by one more, against the sums
        of its line of totals and the verdicts beside them; a count that
        is not a count; a machine with no name; old and new swapped
        where they differ."""
        for k in rd.COUNT_KEYS:
            with self.subTest(count=k):
                self.refuses(lambda r: r['step11']['counts'].update(
                    {k: r['step11']['counts'][k] + 1}))
        for side in ('old', 'new'):
            with self.subTest(side=side):
                self.refuses(lambda r: r['step11']['counts']['machines']
                             [side].update(locales=3))
                self.refuses(lambda r: r['step11']['counts']['machines']
                             [side].update(label=''))
        # Both machines one more: the new machine's count still follows
        # from the old one's, and the verdicts are kept; only the old
        # machine's sum is wrong.
        self.refuses(lambda r: [r['step11']['counts']['machines'][s].update(
            locales=3) for s in ('old', 'new')])
        self.refuses(lambda r: r['step11']['counts'].update(changed=True))
        self.refuses(lambda r: r['step11']['counts'].update(changed=-1))

        def right(r):
            # One locale only on the new machine, with step 2's rules
            # for it: the new machine holds three.
            c = r['step11']['counts']
            r['step11']['verdicts']['de_DE'] = {
                'verdict': 'only new', 'words': 'only on the new machine'}
            by_name = r['step2']['rules_by_name']['locales']['by_name']
            by_name['de_DE'] = dict(by_name['sv_SE'])
            c['only_new'] = 1
            c['machines']['new']['locales'] = 3

        def swapped(r):
            # The same, the two machines swapped.
            right(r)
            m = r['step11']['counts']['machines']
            m['old'], m['new'] = m['new'], m['old']
        self.refuses(swapped)
        r = copy.deepcopy(self.good)
        right(r)
        self.assertEqual(held_whole(r), r)

    def test_the_sql_files_held_to_the_folder(self):
        """The SQL files the run's database gives, where an audit.sh run
        cannot have left them (not asked for, not the folder's, or of a
        character without its bytes): refused,
        never read as SQL files. Every other shape of the checks and SQL
        is refused where it is written or read back
        (StepElevensChecksStored)."""
        path = os.path.join(self.d, f'measured_order_confirm.{PAIR}.%s.sql')

        def held(*encodings):
            for e in ('LATIN1', 'EUC_JP'):
                if os.path.exists(path % e):
                    os.remove(path % e)
            for e in encodings:
                write(self.d, os.path.basename(path % e), 'select 1;\n')
        for facts, on_disk, message in (
                # audit.sh always asks for the SQL files.
                (None, ('LATIN1',), "'not asked', but audit.sh asks"),
                # Files printed that the folder does not hold, held and
                # not printed.
                (SQL_FACTS, (), r"printed the SQL files of \['LATIN1'\], "
                 r'the folder holds those of \[\]'),
                (SQL_FACTS, ('EUC_JP', 'LATIN1'),
                 r"the folder holds those of \['EUC_JP', 'LATIN1'\]"),
                # A character whose bytes the database does not hold.
                (lambda: SQL_FACTS()._replace(raw={}), ('LATIN1',),
                 r"step 11's SQL files: .*the bytes of U\+00E5 in ISO-8859-1 "
                 'are not among those kept')):
            with self.subTest(message=message):
                _STEP11_SQL[self.d] = facts
                held(*on_disk)
                a = args(self.d, **ON_MACHINES)
                run_db(a)
                with self.assertRaisesRegex(rd.ReportError, message):
                    rd.build(a)
        _STEP11_SQL[self.d] = SQL_FACTS
        held('LATIN1')

    def test_checks_that_do_not_hang_together(self):
        """Step 11's checks beside the order, each written wrong alone,
        refused for the reason named: the keys of a control and its error,
        the decimals of money and the PostgreSQL processes, each half of a
        check of two parts with its own case; each machine's keys as its
        result picks them; a result or the note the data do not decide; and
        a `!!` of the three checks the data do not print, or one they print
        that step 11 did not write."""
        def ctl(r, side='old', name='C'):
            return r['step11']['checks']['control'][side][name]

        def money(r):
            return r['step11']['checks']['money']

        def libc(r, side='old'):
            return r['step11']['checks']['postgres_libc'][side]

        def named(**over):
            return dict({'reason': 'could not be read', 'count': 1,
                         'processes': 2, 'looked_for': ['postgres']}, **over)

        def flagged(r, **over):
            p = libc(r)
            del p['processes'], p['looked_for']
            p.update(result='flagged', **over)

        keys, nc = 'has the keys', r'old\.not_checked is'
        typed = r'postgres_libc\.old is \{'
        cases = [
            # The control.
            (keys, lambda r: ctl(r).update(state='not measured')),
            (keys, lambda r: ctl(r).update(error='x')),
            (r'C\.error is', lambda r: ctl(r).update(state='not measured',
                                                     error='')),
            # The decimals of money.
            (r'compared is -1', lambda r: money(r).update(compared=-1)),
            (r'money\.changed is', lambda r: money(r).update(changed=[
                {'name': 'C', 'old': 2, 'new': 2}])),
            (r'money\.changed is', lambda r: money(r).update(changed=[
                {'name': 'C', 'old': 2, 'new': 11}])),
            (r'money\.changed is', lambda r: money(r).update(changed=[
                {'name': 'C', 'old': 2}])),
            ('twice', lambda r: money(r).update(changed=[
                {'name': 'C', 'old': 2, 'new': 3},
                {'name': 'C', 'old': 2, 'new': 3}])),
            ('twice', lambda r: money(r).update(
                compared=1, changed=[{'name': 'C', 'old': 2, 'new': 3}],
                not_checked=[{'name': 'C', 'side': 'old', 'why': 'w'}])),
            ('twice', lambda r: money(r).update(compared=1, not_checked=[
                {'name': 'C', 'side': 'old', 'why': 'w'},
                {'name': 'C', 'side': 'old', 'why': 'v'}])),
            (r'money\.side is', lambda r: r['step11']['checks'].update(money={
                'state': 'earlier format', 'side': 'either'})),
            # The PostgreSQL processes.
            (r'result is', lambda r: libc(r).update(result='fine')),
            (keys, lambda r: libc(r).pop('processes')),
            (keys, lambda r: libc(r).pop('looked_for')),
            (keys, lambda r: libc(r).update(result='no process found')),
            (keys, lambda r: libc(r).update(result='flagged', stale=1)),
            (typed, lambda r: libc(r).update(processes=0)),
            (typed, lambda r: libc(r).update(looked_for=[])),
            (typed, lambda r: libc(r).update(replaced=1)),
            (typed, lambda r: libc(r).update(stale=-1)),
            (typed, lambda r: libc(r).update(other=True)),
            (nc, lambda r: flagged(r, not_checked={
                'machine': ['a', 'b'], 'named': [], 'unnamed': 0})),
            (nc, lambda r: flagged(r, not_checked={
                'machine': [''], 'named': [], 'unnamed': 0})),
            (nc, lambda r: flagged(r, not_checked={
                'machine': [], 'named': [named(reason='gone')],
                'unnamed': 0})),
            (nc, lambda r: flagged(r, not_checked={
                'machine': [], 'named': [named(), named()], 'unnamed': 0})),
            (nc, lambda r: flagged(r, not_checked={
                'machine': [], 'named': [named(count=0)], 'unnamed': 0})),
            (nc, lambda r: flagged(r, not_checked={
                'machine': [], 'named': [], 'unnamed': -1})),
            (keys, lambda r: flagged(r, not_checked={
                'machine': [], 'named': []})),
            ('two sets', lambda r: flagged(r, not_checked={
                'machine': [], 'unnamed': 0, 'named': [
                    named(), named(reason='show no C library',
                                   processes=3)]})),
            ('two sets', lambda r: flagged(r, not_checked={
                'machine': [], 'unnamed': 0, 'named': [
                    named(), named(reason='show no C library',
                                   looked_for=['postmaster'])]})),
            ('more processes', lambda r: flagged(r, stale=2, not_checked={
                'machine': [], 'named': [named()], 'unnamed': 0})),
            ('more processes', lambda r: flagged(r, other=2, not_checked={
                'machine': [], 'named': [named()], 'unnamed': 0})),
            ('flag nothing', lambda r: flagged(r)),
            ('flag it', lambda r: libc(r).update(replaced=True)),
            ('flag it', lambda r: libc(r).update(not_checked={
                'machine': [], 'named': [], 'unnamed': 1})),
            ('note is False',
             lambda r: r['step11']['checks']['postgres_libc'].update(
                 note=False)),
            ('note is True',
             lambda r: r['step11']['checks']['postgres_libc'].update(
                 old={'state': 'earlier format'},
                 new={'state': 'earlier format'})),
            (keys, lambda r: r['step11']['checks']['postgres_libc'].update(
                old={'state': 'earlier format', 'result': 'clean'})),
            # The `!!` of the three checks, against the data.
            ('other `!!`', lambda r: r['warnings']['step11']['items'].append(
                {'kind': 'money_changed', 'class': 'change',
                 'title': rd.KINDS['money_changed'][2](
                     {'locales': [{'name': 'C', 'old': 2, 'new': 3}]}),
                 'data': {'locales': [{'name': 'C', 'old': 2, 'new': 3}]},
                 'text': '!! money'})),
            ('other `!!`', lambda r: ctl(r).update(state='not byte order')),
        ]
        for why, change in cases:
            with self.subTest(why=why, line=change.__code__.co_firstlineno):
                r = copy.deepcopy(self.good)
                change(r)
                with self.assertRaisesRegex(rd.ReportError, why):
                    held_whole(r)

    def test_the_checks_constants_are_locale_orders(self):
        """The results and reasons the reader allows are those locale_order
        writes: one it added and the reader did not would refuse a real
        run."""
        import locale_order as lo
        self.assertEqual(rd.LIBC_RESULTS, lo.LIBC_RESULTS)
        self.assertEqual(rd.LIBC_NAMED_REASONS,
                         tuple(reason for _, reason in lo.LIBC_NAMED))

    def test_the_check_kinds_are_those_the_checks_print(self):
        """CHECK_KINDS, the `!!` _checks holds to the data, are every kind
        the three checks print (control_texts, money_texts, libc_texts),
        each a literal: one they printed and CHECK_KINDS lacked would pass
        the cross-check unseen on both sides."""
        import ast
        src = os.path.join(os.path.dirname(rd.__file__), 'locale_order.py')
        with open(src, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        kinds = []
        for fn in tree.body:
            if isinstance(fn, ast.FunctionDef) and fn.name in (
                    'control_texts', 'money_texts', 'libc_texts'):
                for n in ast.walk(fn):
                    if (isinstance(n, ast.Call)
                            and getattr(n.func, 'id', None) == 'bang'):
                        self.assertIsInstance(n.args[0], ast.Constant)
                        kinds.append(n.args[0].value)
        self.assertEqual(sorted(kinds), sorted(rd.CHECK_KINDS))

    @staticmethod
    def use_rich(r):
        """step11_files' run made to name sv_SE in every row and line of
        upper(), lower() and ILIKE, each with the `!!` that names it: an
        error of the new machine with a reason not checked, sequences
        refused, characters not turned back, one turned back otherwise, a
        file that tried one character on the old machine and one before
        the back part on the new: what _use ties, every part present."""
        def bang(kind, data):
            r['warnings']['step11']['items'].append(
                {'kind': kind, 'class': rd.KINDS[kind][0],
                 'title': rd.KINDS[kind][2](data), 'data': data,
                 'text': f'!! {kind}'})

        def utf8():
            # A list of its own for each line, as each line writes it.
            return [{'encoding': 'UTF-8', 'names': ['sv_SE']}]
        r['step11']['checks']['postgres_use'] = {
            'state': 'checked',
            'rows': [{'name': 'sv_SE', 'kind': 'not checked', 'why': 'w'},
                     {'name': 'sv_SE', 'kind': 'error', 'rows': [
                         {'char': 0xE5, 'bytes': 'c3a5', 'before': 'converts',
                          'now': 'error'}]}],
            'lines': {'C': 'one byte', 'sv_SE': 'error'}, 'added': {},
            'back': [],
            'groups': [{'names': ['sv_SE'], 'encoding': 'UTF-8',
                        'label': 'upper_lower_ILIKE_group_1', 'sequences': [
                {'before': 'error', 'now': 'error', 'bytes': ['c3a5']},
                {'before': 'error', 'now': 'not measured', 'bytes': ['c3a6']}]}],
            'back_groups': [{'names': ['sv_SE'], 'encoding': 'UTF-8',
                             'label': 'upper_lower_back_group_1',
                             'characters': [
                {'char': 0xC5, 'through': [{'fn': 'lower', 'to': 0xE5}],
                 'before': 'not turned back', 'now': 'turned back'},
                {'char': 0xE5, 'through': [{'fn': 'upper', 'to': 0xC5}],
                 'before': 'not turned back', 'now': 'turned back'}]}],
            'back_changed': [{'name': 'sv_SE', 'characters': [
                {'char': 0x41, 'old': {'state': 'bytes', 'bytes': '41'},
                 'new': {'state': 'no bytes'}}]}],
            'part_unknown': [{'name': 'sv_SE', 'side': 'old'}],
            'back_not_checked': [{'name': 'sv_SE', 'utf8': True,
                                  'side': 'new'}],
            'converts': 0, 'one_byte': 1, 'left_out': [], 'elsewhere': 0}
        # Each group's label row in the characters file, as step 11
        # writes it (locale_order.refused_rows_of, back_rows_of).
        r['step11']['characters']['rows'] += [
            ['sv_SE', 'upper/lower/ILIKE group', '-',
             'upper_lower_ILIKE_group_1: the byte sequence(s) a database of '
             'these locale(s) accepts ...', '-', '-', '-', '-'],
            ['sv_SE', 'upper/lower back group', '-',
             'upper_lower_back_group_1: the character(s) a database of '
             'these locale(s) holds ...', '-', '-', '-', '-']]
        bang('use_error_new', {'groups': utf8()})
        bang('use_error_partial', {'entries': [{
            'parts': [{'encoding': 'UTF-8', 'alike': 'within',
                       'sides': [{'side': 'old', 'count': 2},
                                 {'side': 'new', 'count': 1}]}],
            'unknown_on': [], 'names': ['sv_SE']}]})
        bang('use_wrong_result', {'entries': [{
            'parts': [{'encoding': 'UTF-8', 'alike': 'one side',
                       'sides': [{'side': 'old', 'count': 2}]}],
            'lower': [{'side': 'old', 'count': 1}], 'names': ['sv_SE']}]})
        bang('use_back_changed', {'entries': [
            {'encoding': 'UTF-8', 'count': 1, 'names': ['sv_SE']}]})
        bang('use_partial_unknown', {'places': [{'side': 'old',
                                                 'groups': utf8()}]})
        bang('use_back_not_checked', {'side': 'new', 'utf8': 1, 'encodings': [
            {'encoding': 'UTF-8', 'count': 1}]})
        bang('use_not_checked', {'reasons': [{'why': 'w', 'groups': utf8()}]})

    def test_use_that_does_not_hang_together(self):
        """Step 11's data on upper(), lower() and ILIKE, each written
        wrong alone over a run that names a locale in every row and line,
        refused for the reason named: the keys each state picks; the line
        of each locale against the comparison's locales; each row against
        the `!!` that names it, the states of an error row as its line
        gives them, each half of a check of two parts with its own case.
        The run itself is read whole."""
        def use(r):
            return r['step11']['checks']['postgres_use']

        def bang(r, kind):
            return next(i['data'] for i in r['warnings']['step11']['items']
                        if i['kind'] == kind)

        def retitle(r):
            for i in r['warnings']['step11']['items']:
                if i['kind'].startswith('use_'):
                    i['title'] = rd.KINDS[i['kind']][2](i['data'])

        def error_row(r):
            return use(r)['rows'][1]['rows'][0]

        def as_kind(r, kind, data, row):
            # sv_SE's error under another `!!` (or the line on what
            # converts back), with the row given.
            items = r['warnings']['step11']['items']
            items[:] = [i for i in items if i['kind'] != 'use_error_new']
            if kind == 'back':
                use(r)['back'] = [{'encoding': 'UTF-8', 'names': ['sv_SE']}]
            else:
                data = dict(data, groups=[{'encoding': 'UTF-8',
                                           'names': ['sv_SE']}])
                items.append({'kind': kind, 'class': rd.KINDS[kind][0],
                              'title': rd.KINDS[kind][2](data),
                              'data': data, 'text': f'!! {kind}'})
            use(r)['rows'][1]['rows'] = row

        def r_(before, now, b='c3a5', **k):
            return dict({'bytes': b, 'before': before, 'now': now}, **k)

        def label_row(r, i):
            return [x for x in r['step11']['characters']['rows']
                    if x[1].endswith(' group')][i]
        keys, rows = 'has the keys', r'its line'
        cases = [
            # The keys each state picks.
            (keys, lambda r: use(r).update(earlier='old')),
            ('not by encoding', lambda r: use(r).update(left_out=[
                {'encoding': 'B', 'names': ['x']},
                {'encoding': 'A', 'names': ['y']}])),
            ('not by encoding', lambda r: use(r).update(back=[
                {'encoding': 'A', 'names': ['y', 'x']}])),
            # A locale under two encodings, in back (a name twice in left_out
            # the run's database refuses, run_store._left_out).
            ('not by encoding', lambda r: use(r).update(back=[
                {'encoding': 'A', 'names': ['sv_SE']},
                {'encoding': 'B', 'names': ['sv_SE']}])),
            (r'earlier is', lambda r: r['step11']['checks'].update(
                postgres_use={**{k: v for k, v in use(r).items() if k not in (
                    'converts', 'one_byte', 'left_out', 'elsewhere')},
                    'state': 'partly', 'earlier': 'both'})),
            ('a line twice', lambda r: use(r)['added'].update(C='none')),
            (r'kind is', lambda r: use(r)['rows'][0].update(kind='odd')),
            (r'rows\[1\]\.rows is', lambda r: use(r)['rows'][1]['rows'].extend(
                [r_('error', 'error'), r_('error', 'converts')])),
            (r'rows\[1\]\.rows is', lambda r: error_row(r).update(
                before='converts', now='converts')),
            (r'rows\[1\]\.rows is', lambda r: error_row(r).update(
                bytes='C3A5')),
            (r'rows\[1\]\.rows is', lambda r: error_row(r).update(char=True)),
            (r'rows\[1\]\.rows is', lambda r: error_row(r).update(odd=1)),
            (r'rows\[0\]\.why is', lambda r: use(r)['rows'][0].update(why='')),
            (keys, lambda r: use(r)['rows'][0].update(rows=[])),
            ('again', lambda r: use(r)['rows'].append(
                {'name': 'sv_SE', 'kind': 'not checked', 'why': 'v'})),
            (r'groups\[0\] is', lambda r: use(r)['groups'][0]['sequences'][0]
             .update(bytes=['c3a6', 'c3a5'])),
            (r'groups\[0\] is', lambda r: use(r)['groups'][0]['sequences'][0]
             .update(now='lost')),
            ('not grouped by state', lambda r: use(r)['groups'][0].update(
                sequences=use(r)['groups'][0]['sequences'][::-1])),
            ('not grouped by state', lambda r: use(r)['groups'][0][
                'sequences'][1].update(bytes=['c3a5'])),
            ('not grouped by state', lambda r: use(r)['groups'][0][
                'sequences'][0].update(before='converts', now='converts')),
            (r'back_groups\[0\] is', lambda r: use(r)['back_groups'][0][
                'characters'][0].update(before='turned back')),
            (r'back_groups\[0\] is', lambda r: use(r)['back_groups'][0][
                'characters'][0]['through'][0].update(fn='title')),
            (r'back_changed is', lambda r: use(r)['back_changed'][0][
                'characters'][0].update(new={'state': 'refused'})),
            (r'back_changed is', lambda r: use(r)['back_changed'][0][
                'characters'][0].update(new={'state': 'bytes',
                                             'bytes': '41'})),
            (r"part_unknown is \[\{'name'", lambda r: use(r)[
                'part_unknown'][0].update(side='either')),
            (r'left_out is \[\{', lambda r: use(r).update(left_out=[
                {'encoding': 'A', 'names': []}])),
            (keys, lambda r: use(r)['rows'][1].update(why='w')),
            ("names '' again", lambda r: use(r)['rows'][0].update(name='')),
            (r'back_not_checked is', lambda r: use(r)['back_not_checked'][0]
             .update(utf8=1)),
            # The lines, against the rows and the counts.
            (r'locale\(s\) only on the new machine a line', lambda r: use(r)[
                'added'].update(X='none')),
            (r'rows \(errors\) is .* the lines say', lambda r: use(r)[
                'lines'].update(sv_SE='unknown')),
            ('not checked, and the lines', lambda r: use(r)['lines'].update(
                C='unknown', sv_SE='error')),
            ('not checked, and the lines', lambda r: use(r)['rows'].append(
                {'name': 'C', 'kind': 'not checked', 'why': 'w'})),
            ('leaves out', lambda r: use(r)['lines'].update(
                C='back unknown')),
            ('a locale whose line is not an error', lambda r: use(r).update(
                back=[{'encoding': 'UTF-8', 'names': ['C']}])),
            # Each row against the `!!` that names it.
            ('printed the earlier format', lambda r: (
                r['warnings']['step11']['items'].append(
                    {'kind': 'use_earlier_format', 'class': 'not checked',
                     'title': rd.KINDS['use_earlier_format'][2](
                         {'side': 'old'}),
                     'data': {'side': 'old'}, 'text': '!! x'}))),
            (r'rows \(errors\) is .* the `!!` say', lambda r: bang(
                r, 'use_error_new')['groups'][0].update(names=['C'])),
            (rows, lambda r: error_row(r).update(before='error')),
            (rows, lambda r: as_kind(r, 'use_error_both', {},
                                     [r_('converts', 'error')])),
            (rows, lambda r: as_kind(r, 'back', {}, [r_('converts', 'error')])),
            (rows, lambda r: as_kind(r, 'use_error_one_side',
                                     {'side': 'new', 'reason': 'refused',
                                      'why': []},
                                     [r_('error', 'error')])),
            (rows, lambda r: as_kind(r, 'use_error_one_side',
                                     {'side': 'new', 'reason': 'refused',
                                      'why': []},
                                     [r_('error', 'not measured')])),
            (rows, lambda r: as_kind(r, 'use_error_one_side',
                                     {'side': 'old', 'reason': 'refused',
                                      'why': []},
                                     [r_('error', 'not measured'),
                                      r_('error', 'not measured', 'c3a6')])),
            (rows, lambda r: as_kind(r, 'use_error_one_side',
                                     {'side': 'new', 'reason': 'refused',
                                      'why': []},
                                     [r_('converts', 'error')])),
            (rows, lambda r: as_kind(r, 'use_error_one_side',
                                     {'side': 'old', 'reason': 'refused',
                                      'why': []},
                                     [r_('error', 'converts')])),
            (rows, lambda r: as_kind(r, 'use_error_one_side',
                                     {'side': 'new', 'reason': 'absent',
                                      'why': []},
                                     [r_('converts', 'error')])),
            (rows, lambda r: as_kind(r, 'use_error_any_db',
                                     {'side': 'new', 'why': 'w'},
                                     [r_('error', 'converts')])),
            (rows, lambda r: as_kind(r, 'use_error_any_db',
                                     {'side': 'new', 'why': 'w'},
                                     [r_('not measured', 'error'),
                                      r_('error', 'error', 'c3a6')])),
            (rows, lambda r: as_kind(r, 'use_error_moved',
                                     {'side': 'both', 'from': 'A', 'to': 'B',
                                      'why': []},
                                     [r_('not measured', 'error')])),
            (r'rows \(not checked\)', lambda r: use(r)['rows'][0].update(
                why='v')),
            (r'groups \(names\)', lambda r: bang(r, 'use_error_partial')[
                'entries'][0].update(names=['C'])),
            ('do not give sv_SE', lambda r: use(r)['groups'][0].update(
                encoding='EUC-JP')),
            (r'groups\[0\] \(sv_SE\)', lambda r: bang(r, 'use_error_partial')[
                'entries'][0]['parts'][0]['sides'][0].update(count=3)),
            (r'groups\[0\] \(sv_SE\)', lambda r: use(r)['groups'][0].update(
                sequences=[{'before': 'error', 'now': 'error',
                            'bytes': ['c3a5', 'c3a6']}])),
            ('refuse the same sequences', lambda r: (
                use(r)['groups'][0].update(sequences=[
                    {'before': 'converts', 'now': 'error', 'bytes': ['c3a6']},
                    {'before': 'error', 'now': 'converts', 'bytes': ['c3a5']}]),
                bang(r, 'use_error_partial')['entries'][0]['parts'][0].update(
                    alike='same', sides=[{'side': 'old', 'count': 1},
                                         {'side': 'new', 'count': 1}]))),
            (r'back_groups \(names\)', lambda r: bang(r, 'use_wrong_result')[
                'entries'][0].update(names=['C'])),
            ('do not give sv_SE', lambda r: use(r)['back_groups'][0].update(
                encoding='EUC-JP')),
            (r'back_groups\[0\] \(sv_SE\)', lambda r: use(r)['back_groups'][0][
                'characters'][0].update(before='turned back',
                                        now='not turned back')),
            (r'through lower\(\)', lambda r: use(r)['back_groups'][0][
                'characters'][0]['through'][0].update(fn='upper')),
            (r'through lower\(\)', lambda r: (
                use(r)['back_groups'][0]['characters'][0].update(
                    now='not turned back'),
                use(r)['back_groups'][0]['characters'][1].update(
                    now='not turned back'),
                bang(r, 'use_wrong_result')['entries'][0].update(
                    parts=[{'encoding': 'UTF-8', 'alike': 'same', 'sides': [
                        {'side': 'old', 'count': 2},
                        {'side': 'new', 'count': 2}]}],
                    lower=[{'side': 'old', 'count': 1},
                           {'side': 'new', 'count': 0}]))),
            (r'back_changed is .* the `!!`', lambda r: bang(
                r, 'use_back_changed')['entries'][0].update(count=2)),
            (r'part_unknown is .* the `!!`', lambda r: use(r)['part_unknown'][0]
             .update(side='new')),
            (r'back_not_checked is .* the `!!`', lambda r: bang(
                r, 'use_back_not_checked').update(utf8=0)),
            (r'back_not_checked is .* the `!!`', lambda r: bang(
                r, 'use_back_not_checked').update(side='both')),
            (r'back_not_checked is .* the `!!`', lambda r: bang(
                r, 'use_back_not_checked')['encodings'][0].update(count=2,
                                                                 encoding='B')),
            # Each group's label (refused_groups_of, back_groups_of): its
            # place, and its row in the characters file of its kind and
            # its locales, no row more and none less.
            (r'groups\[0\] is labelled', lambda r: use(r)['groups'][0]
             .update(label='upper_lower_ILIKE_group_2')),
            (r'back_groups\[0\] is labelled', lambda r: use(r)[
                'back_groups'][0].update(label='upper_lower_ILIKE_group_1')),
            ('label rows', lambda r: label_row(r, 0).__setitem__(0, 'de_DE')),
            ('label rows', lambda r: label_row(r, 1).__setitem__(
                1, 'upper/lower/ILIKE group')),
            ('label rows', lambda r: label_row(r, 0).__setitem__(
                3, 'upper_lower_ILIKE_group_1, the byte sequence(s)')),
            ('label rows', lambda r: r['step11']['characters']['rows']
             .remove(label_row(r, 1))),
            ('label row upper_lower_ILIKE_group_1 twice', lambda r: r[
                'step11']['characters']['rows'].append(list(label_row(r, 0)))),
            ('label rows', lambda r: r['step11']['characters']['rows']
             .append(['sv_SE', 'LC_CTYPE group', '-', 'LC_CTYPE_group_1: '
                      'the character(s) whose rules change ...', '-', '-',
                      '-', '-'])),
        ]
        good = copy.deepcopy(self.good)
        self.use_rich(good)
        self.assertEqual(held_whole(good), good)
        # sv_SE's error on the new machine alone, where what the old one
        # does is not known because its file tried one character: the old
        # machine's column converts (UNSAID), read whole.
        unsaid = copy.deepcopy(good)
        as_kind(unsaid, 'use_error_one_side',
                {'side': 'new', 'reason': 'unknown', 'why': ['w']},
                [r_('converts', 'error')])
        self.assertEqual(held_whole(unsaid), unsaid)
        for why, change in cases:
            with self.subTest(why=why, line=change.__code__.co_firstlineno):
                r = copy.deepcopy(good)
                change(r)
                retitle(r)
                with self.assertRaisesRegex(rd.ReportError, why):
                    held_whole(r)

    def test_the_use_constants_are_locale_orders(self):
        """The kinds the reader allows for upper(), lower() and ILIKE
        are those locale_order writes, and the `!!` whose locales get
        an error row each are every such kind use_texts prints: one it added
        and the reader did not would refuse a real run, or leave its rows
        untied."""
        import ast
        import locale_order as lo
        for name in ('USE_LOCALE_KINDS',
                     'SEQUENCE_STATES', 'BACK_STATES'):
            with self.subTest(name=name):
                self.assertEqual(getattr(rd, name), getattr(lo, name))
        src = os.path.join(os.path.dirname(rd.__file__), 'locale_order.py')
        with open(src, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        kinds = []
        for fn in tree.body:
            if isinstance(fn, ast.FunctionDef) and fn.name == 'use_texts':
                for n in ast.walk(fn):
                    if (isinstance(n, ast.Call)
                            and getattr(n.func, 'id', None) == 'bang'):
                        self.assertIsInstance(n.args[0], ast.Constant)
                        kinds.append(n.args[0].value)
        self.assertEqual(sorted(k for k in kinds if k.startswith('use_error_')
                                and k != 'use_error_partial'),
                         sorted(rd.USE_ERROR_KINDS))

    def ctype_rich(self):
        """(data, warnings) of step 11's character rules over ten
        locales, every line given one at least: a group of characters naming its locale
        (two changes of one character each and one of two characters), a
        group of bytes of every locale compared, a locale not checked;
        three of EUC: one whose characters change, compared for ASCII
        alone, one the same, one not checked on each machine (a reason
        kept as it is, one capitalized); and the locale of UTF-8 under the
        rows of the line on UTF-8's converter; each with the `!!` a run
        prints of it."""
        lines = {'C': 'built in', 'POSIX': 'built in', 'de_DE': 'utf8',
                 'sv_SE': 'utf8', 'ja_JP': 'euc', 'th_TH': 'other encoding',
                 'xx_XX': 'refused', 'yy_YY': 'not checked', 'ko_KR': 'euc',
                 'zh_TW': 'euc'}
        letters = ['alpha', 'alnum', 'print', 'graph']
        data = {'state': 'compared', 'lines': lines, 'character_groups': [
            {'names': ['sv_SE'], 'changes': [
                {'chars': ['U+0282'], 'classified': True,
                 'upper': {'old': 'U+0282', 'new': 'U+A7C5'}},
                {'chars': ['U+08BE', 'U+08BF'], 'classified': False,
                 'classes': {'old': [], 'new': letters}},
                {'chars': ['U+1E9E'], 'classified': True,
                 'upper': {'old': 'U+1E9E', 'new': 'U+00DF'},
                 'lower': {'old': 'U+00DF', 'new': 'U+1E9E'}}]}],
            'byte_groups': [
            {'names': ['de_DE', 'ja_JP', 'ko_KR', 'sv_SE', 'th_TH',
                       'zh_TW'], 'changes': [
                {'bytes': ['A0', 'AD'], 'classes': {'old': ['print'],
                                                    'new': []}},
                {'bytes': ['B5'], 'upper': {'old': 'B5', 'new': 'CC'},
                 'classes': {'old': ['print'], 'new': letters}}]}],
            'euc': {'character_groups': [
                {'names': ['ja_JP'], 'changes': [
                    {'chars': ['U+3000', 'U+3001'], 'classified': False,
                     'classes': {'old': [],
                                 'new': ['punct', 'print', 'graph']}}]}],
                'ascii_alone': [{'side': 'new', 'groups': [
                    {'encoding': 'EUC-JP', 'names': ['ja_JP']}]}],
                'not_checked': [
                    {'name': 'zh_TW', 'side': 'old',
                     'why': "glibc's converter of EUC-TW could not be "
                            'measured: x'},
                    {'name': 'zh_TW', 'side': 'new',
                     'why': 'the converter part holds no EUC-TW'}]},
            'utf8': {'names': ['sv_SE']}}
        items = [
            ('ctype_characters_changed', {
                'locales': 1, 'names': ['sv_SE'], 'count': 4,
                'classified': [{'character': 'U+0282', 'change': 'x'},
                               {'character': 'U+1E9E', 'change': 'y'}],
                'label': 'LC_CTYPE_group_1', 'who': '1 locale(s): sv_SE'}),
            ('ctype_bytes_changed', {
                'locales': 6, 'names': [], 'bytes': [
                    {'byte': 'A0', 'change': 'z'},
                    {'byte': 'AD', 'change': 'z'},
                    {'byte': 'B5', 'change': 'z'}],
                'label': 'LC_CTYPE_group_2',
                'who': 'the 6 locale(s) compared on both machines'}),
            ('ctype_not_checked', {'locales': [
                {'name': 'yy_YY', 'side': 'new', 'why': 'w'}]}),
            ('euc_characters_changed', {
                'groups': [{'encoding': 'EUC-JP', 'names': ['ja_JP']}],
                'count': 2, 'classified': [], 'label': 'LC_CTYPE_group_3',
                'who': '1 locale(s) (ja_JP: EUC-JP)'}),
            ('euc_same', {'other': True, 'groups': [
                {'encoding': 'EUC-KR', 'names': ['ko_KR']}]}),
            ('euc_not_checked', {'reasons': [
                {'why': "glibc's converter of EUC-TW could not be "
                        'measured: x', 'side': 'old',
                 'groups': [{'encoding': 'EUC-TW', 'names': ['zh_TW']}]},
                {'why': 'The converter part holds no EUC-TW', 'side': 'new',
                 'groups': [{'encoding': 'EUC-TW', 'names': ['zh_TW']}]}]}),
            ('utf8_changed', {'locales': 1, 'sequences': [
                {'bytes': 'C3 A9', 'old': 'U+00E9', 'new': 'U+00EA'}],
                'label': 'LC_CTYPE_group_4', 'who': '1 locale(s) of UTF-8'})]
        # Each group's head as step 11 prints it, around its locales.
        head = {
            'ctype_characters_changed':
                '!! Character rules (LC_CTYPE) CHANGE for 4 character(s) in '
                '1 locale(s): sv_SE: each gets another upper case, lower\n'
                '   case or class.',
            'ctype_bytes_changed':
                '!! Character rules (LC_CTYPE) CHANGE for 3 byte(s) in the 6\n'
                '   locale(s) compared on both machines. A database of one '
                'byte per character',
            'euc_characters_changed':
                '!! Character rules (LC_CTYPE) in an EUC database: CHANGE for '
                '2 character(s) in\n   1 locale(s) (ja_JP: EUC-JP): each gets '
                'another upper case',
            'utf8_changed':
                '!! Character rules (LC_CTYPE) in a UTF8 database: CHANGE for '
                '1 byte sequence(s) in 1 locale(s) of UTF-8: glibc converts '
                'each'}
        warned = {'state': 'reported',
                  'items': [{'kind': k, 'data': d,
                             'text': head.get(k, f'!! {k}')}
                            for k, d in items]}
        return data, warned

    def test_each_group_held_to_its_label_and_place(self):
        """Step 11's groups of character rules, two of each kind whose
        groups step 11's data holds (characters, bytes, characters in
        EUC), each held to its
        `!!` in the order both are printed (V1: two groups whose `!!` come
        the other way round were read), each `!!` labelled by its place
        (LC_CTYPE_group_N, as the characters file numbers them) and naming
        its locales as its data's 'who', read whole between the fixed words
        around it; and UTF-8's group in a file of an earlier format."""
        data, warned = self.ctype_rich()
        letters = ['alpha', 'alnum', 'print', 'graph']
        data['character_groups'].insert(0, {'names': ['de_DE'], 'changes': [
            {'chars': ['U+0100'], 'classified': False,
             'classes': {'old': [], 'new': letters}}]})
        data['byte_groups'] = [
            {'names': ['de_DE', 'ja_JP', 'ko_KR'], 'changes': [
                {'bytes': ['A0', 'AD'], 'classes': {'old': ['print'],
                                                    'new': []}}]},
            {'names': ['sv_SE', 'th_TH', 'zh_TW'], 'changes': [
                {'bytes': ['B5'], 'upper': {'old': 'B5', 'new': 'CC'}}]}]
        data['euc']['character_groups'].append({
            'names': ['ko_KR'], 'changes': [
                {'chars': ['U+3002'], 'classified': False,
                 'classes': {'old': [], 'new': ['punct', 'print',
                                                'graph']}}]})
        G = lambda e, n: [{'encoding': e, 'names': [n]}]  # noqa: E731
        items = [
            ('ctype_characters_changed', {
                'locales': 1, 'names': ['de_DE'], 'count': 1,
                'classified': [], 'who': '1 locale(s): de_DE'}),
            ('ctype_characters_changed', {
                'locales': 1, 'names': ['sv_SE'], 'count': 4,
                'classified': [{'character': 'U+0282', 'change': 'x'},
                               {'character': 'U+1E9E', 'change': 'y'}],
                'who': '1 locale(s): sv_SE'}),
            ('ctype_bytes_changed', {
                'locales': 3, 'names': ['de_DE', 'ja_JP', 'ko_KR'],
                'bytes': [{'byte': 'A0', 'change': 'z'},
                          {'byte': 'AD', 'change': 'z'}],
                'who': '3 locale(s): de_DE, ja_JP, ko_KR'}),
            ('ctype_bytes_changed', {
                'locales': 3, 'names': ['sv_SE', 'th_TH', 'zh_TW'],
                'bytes': [{'byte': 'B5', 'change': 'z'}],
                'who': '3 locale(s): sv_SE, th_TH, zh_TW'}),
            ('ctype_not_checked', {'locales': [
                {'name': 'yy_YY', 'side': 'new', 'why': 'w'}]}),
            ('euc_characters_changed', {
                'groups': G('EUC-JP', 'ja_JP'), 'count': 2, 'classified': [],
                'who': '1 locale(s) (ja_JP: EUC-JP)'}),
            ('euc_characters_changed', {
                'groups': G('EUC-KR', 'ko_KR'), 'count': 1, 'classified': [],
                'who': '1 locale(s) (ko_KR: EUC-KR)'}),
            ('euc_not_checked', next(i['data'] for i in warned['items']
                                     if i['kind'] == 'euc_not_checked')),
            ('utf8_changed', {'locales': 1, 'sequences': [
                {'bytes': 'C3 A9', 'old': 'U+00E9', 'new': 'U+00EA'}],
                'who': '1 locale(s) of UTF-8'})]

        def bangs(items, number=True):
            out, n = [], 0
            for kind, d in items:
                d = copy.deepcopy(d)
                text = f'!! {kind}'
                if kind in rd.CTYPE_GROUP_KINDS:
                    n += 1
                    if number:
                        d['label'] = f'LC_CTYPE_group_{n}'
                    _, before, after = rd.CTYPE_GROUP_KINDS[kind]
                    text = f'!! x {before(d)}{d["who"]}{after} y'
                out.append({'kind': kind, 'data': d, 'text': text})
            return {'state': 'reported', 'items': out}

        def read(d, w):
            rd._ctype('step11.checks.ctype', copy.deepcopy(d), w)
        read(data, bangs(items))
        # Two groups of a kind whose `!!` come the other way round, each
        # labelled by its place: the data's groups in order are refused.
        for at, what in ((0, 'character_groups'), (2, 'byte_groups'),
                         (5, r'euc\.character_groups')):
            swapped = list(items)
            swapped[at], swapped[at + 1] = swapped[at + 1], swapped[at]
            with self.subTest(swapped=what):
                with self.assertRaisesRegex(rd.ReportError, what + ' are'):
                    read(data, bangs(swapped))
        good = bangs(items)

        def data_of(w, n):
            return [i['data'] for i in w['items']
                    if 'label' in i['data']][n]
        cases = [
            # A label not its place: two swapped, one missing, one more.
            ('labelled', lambda w: (data_of(w, 0).update(
                label='LC_CTYPE_group_2'), data_of(w, 1).update(
                    label='LC_CTYPE_group_1'))),
            ('labelled', lambda w: data_of(w, 6).update(
                label='LC_CTYPE_group_8')),
            ('labelled', lambda w: data_of(w, 3).pop('label')),
            ('labelled', lambda w: data_of(w, 4).update(label=None)),
            # Who: another group's, cut short, longer, or missing.
            ('names its locales otherwise', lambda w: data_of(w, 0).update(
                who='1 locale(s): sv_SE')),
            ('names its locales otherwise', lambda w: data_of(w, 2).update(
                who='3 locale(s): de_DE, ja_JP')),
            ('names its locales otherwise', lambda w: data_of(w, 5).update(
                who='1 locale(s)')),
            ('names its locales otherwise', lambda w: data_of(w, 6).update(
                who='1 locale(s) of UTF-8, and more')),
            ('names its locales otherwise', lambda w: data_of(w, 4).update(
                who='')),
            ('names its locales otherwise', lambda w: data_of(w, 1).pop(
                'who')),
            # A head that names its locales otherwise than its who.
            ('names its locales otherwise', lambda w: w['items'][1].update(
                text=w['items'][1]['text'].replace('sv_SE', 'sv_SE, de_DE'))),
            ('names its locales otherwise', lambda w: w['items'][0].update(
                text=w['items'][0]['text'].replace(': each', ' each'))),
        ]
        for why, change in cases:
            with self.subTest(why=why, line=change.__code__.co_firstlineno):
                w = copy.deepcopy(good)
                change(w)
                with self.assertRaisesRegex(rd.ReportError, why):
                    read(data, w)
        # A file of an earlier format: UTF-8's group, labelled the first.
        early = {'state': 'earlier format', 'utf8': {'names': ['sv_SE']}}
        one = [('ctype_earlier_format', {'side': 'old'}),
               ('utf8_one_side', {'side': 'new', 'why': [], 'locales': 1,
                                  'sequences': [{'bytes': 'C3 A9',
                                                 'old': 'U+00E9',
                                                 'new': 'U+00EA'}],
                                  'who': '1 locale(s) of UTF-8'})]
        read(early, bangs(one))
        for change in (
                lambda w: data_of(w, 0).update(label='LC_CTYPE_group_2'),
                lambda w: data_of(w, 0).update(who='2 locale(s)')):
            w = bangs(one)
            change(w)
            with self.assertRaises(rd.ReportError):
                read(early, w)

    def test_each_label_row_of_a_group_of_character_rules(self):
        """_ctype_labels_held over each of the six kinds of group of step
        11's character rules (CTYPE_GROUP_KINDS): two of characters, two
        of bytes (the first with the same locales as the first of
        characters, so that only the word of what its rows are of tells
        their label rows apart), of EUC the byte sequences and then the
        characters of one group, and UTF-8's, measured on both machines or
        on one; the rows as step 11 writes them are read, and each row
        naming another group's locales, saying another kind, under
        another label, or left out, refused. Where step 11 did not report
        its warnings, its groups' label rows are not known and not held,
        and the rows of upper(), lower() and ILIKE still are."""
        t = {'character_groups': [{'names': ['de_DE']}, {'names': ['sv_SE']}],
             'byte_groups': [{'names': ['de_DE']},
                             {'names': ['ja_JP', 'sv_SE', 'th_TH']}],
             'utf8': {'names': ['de_DE', 'sv_SE']}}
        c = {'ctype': t, 'postgres_use': {'state': 'not checked'}}
        euc = [{'encoding': 'EUC-JP', 'names': ['ja_JP']}]

        def warned(utf8):
            kinds = ['ctype_characters_changed', 'ctype_characters_changed',
                     'ctype_bytes_changed', 'ctype_bytes_changed',
                     'euc_sequences_changed', 'euc_characters_changed', utf8]
            self.assertEqual(sorted(set(kinds)),
                             sorted(set(rd.CTYPE_GROUP_KINDS) - (
                                 {'utf8_changed', 'utf8_one_side'} - {utf8})))
            return {'state': 'reported', 'items': [
                {'kind': k, 'data': dict({'label': f'LC_CTYPE_group_{n}'},
                                         **({'groups': euc} if 'euc' in k
                                            else {}))}
                for n, k in enumerate(kinds, 1)]}
        said = [('de_DE', 'character'), ('sv_SE', 'character'),
                ('de_DE', 'byte'), ('ja_JP,sv_SE,th_TH', 'byte'),
                ('ja_JP', 'byte sequence'), ('ja_JP', 'character'),
                ('de_DE,sv_SE', 'byte sequence')]

        def rows(said):
            return [[names, 'LC_CTYPE group', '-',
                     f'LC_CTYPE_group_{n}: the {what}(s) whose rules change '
                     'in these locale(s), each a row under that name', '-',
                     '-', '-', '-'] for n, (names, what) in enumerate(said, 1)]
        for utf8 in ('utf8_changed', 'utf8_one_side'):
            w = warned(utf8)
            rd._ctype_labels_held('w', c, w, rows(said))
            for why, bad in (
                    ('two labels swapped', [said[2], said[1], said[0]]
                     + said[3:]),
                    ('a byte group said of characters', said[:2]
                     + [('de_DE', 'character')] + said[3:]),
                    ('the byte sequences of EUC said of characters',
                     said[:4] + [('ja_JP', 'character')] + said[5:]),
                    ('the two groups of EUC swapped', said[:4]
                     + [said[5], said[4]] + said[6:]),
                    ('an EUC group with the locales of UTF-8', said[:5]
                     + [('de_DE,sv_SE', 'character')] + said[6:]),
                    ("UTF-8's group said of characters", said[:6]
                     + [('de_DE,sv_SE', 'character')]),
                    ("the second group of characters with the first one's "
                     "locales", said[:1] + [('de_DE', 'character')]
                     + said[2:]),
                    ("the second group of bytes with the first one's",
                     said[:3] + [('de_DE', 'byte')] + said[4:]),
                    ('a group left out', said[:6])):
                with self.subTest(utf8=utf8, why=why):
                    with self.assertRaisesRegex(rd.ReportError,
                                                'label rows'):
                        rd._ctype_labels_held('w', c, w, rows(bad))
        # Step 11's warnings not reported: its groups' rows, whatever
        # they say, are not held; a row of upper(), lower() and ILIKE is.
        unsaid = {'state': 'not reported', 'why': 'x'}
        rd._ctype_labels_held('w', c, unsaid, rows(said))
        rd._ctype_labels_held('w', c, unsaid, rows(said[:2]))
        ilike = ['sv_SE', 'upper/lower/ILIKE group', '-',
                 'upper_lower_ILIKE_group_1: the byte sequence(s) ...', '-',
                 '-', '-', '-']
        with self.assertRaisesRegex(rd.ReportError, 'label rows'):
            rd._ctype_labels_held('w', c, unsaid, rows(said) + [ilike])

    def test_ctype_that_does_not_hang_together(self):
        """Step 11's data on the character rules (_ctype), each written
        wrong alone over data that puts a locale
        on every line, refused for the reason named: the keys each state
        picks; each group's locales and changes; each group against its
        `!!`, the locales
        not checked and those of EUC against theirs, each half of a check
        of two parts with its own case. The data itself is read whole,
        and so is a change two characters share and a locale of EUC a
        UTF8 database can use too."""
        good = self.ctype_rich()

        def chars(r):
            return r[0]['character_groups'][0]

        def byts(r):
            return r[0]['byte_groups'][0]

        def bang(r, kind):
            return next(i['data'] for i in r[1]['items'] if i['kind'] == kind)

        def drop(r, kind):
            r[1]['items'][:] = [i for i in r[1]['items'] if i['kind'] != kind]

        def add(r, kind, data):
            r[1]['items'].append({'kind': kind, 'data': data})

        def euc(r):
            return r[0]['euc']
        keys, group, ours = 'has the keys', r'names is', 'the `!!` say'
        cases = [
            # The keys each state picks.
            (keys, lambda r: r[0].update(state='earlier format')),
            (keys, lambda r: r[0].pop('byte_groups')),
            (r'character_groups is', lambda r: r[0].update(
                character_groups={})),
            (group, lambda r: byts(r).update(names=['th_TH', 'de_DE',
                                                    'ja_JP', 'sv_SE'])),
            (keys, lambda r: r[0].pop('euc')),
            (keys, lambda r: r[0].pop('utf8')),
            (keys, lambda r: euc(r).pop('ascii_alone')),
            (keys, lambda r: r[0]['utf8'].update(odd=1)),
            (group, lambda r: byts(r).update(names=['de_DE', 'de_DE'])),
            (group, lambda r: byts(r).update(names=[])),
            (group, lambda r: chars(r).update(names=['th_TH'])),
            (group, lambda r: byts(r).update(names=['C'])),
            (r'changes is', lambda r: chars(r).update(changes=[])),
            (keys, lambda r: chars(r).update(odd=1)),
            (keys, lambda r: chars(r)['changes'][0].pop('classified')),
            (keys, lambda r: chars(r)['changes'][0].update(odd=1)),
            (keys, lambda r: byts(r)['changes'][0].update(classified=True)),
            (r'changes\[0\] is', lambda r: chars(r)['changes'][0].pop(
                'upper')),
            (r'changes\[0\] is', lambda r: chars(r)['changes'][0].update(
                chars=[])),
            (r'changes\[0\] is', lambda r: chars(r)['changes'][0].update(
                chars=['U+12'])),
            (r'changes\[0\] is', lambda r: chars(r)['changes'][0].update(
                chars='U+0282')),
            (r'changes\[0\] is', lambda r: chars(r)['changes'][0].update(
                classified=1)),
            (r'changes\[1\] is', lambda r: byts(r)['changes'][1].update(
                bytes=['b5'])),
            (r'upper is', lambda r: chars(r)['changes'][0]['upper'].update(
                new='U+0282')),
            (r'upper is', lambda r: chars(r)['changes'][0]['upper'].update(
                new='A7C5')),
            (r'upper is', lambda r: byts(r)['changes'][1]['upper'].update(
                new='U+00CC')),
            (keys, lambda r: chars(r)['changes'][0]['upper'].pop('new')),
            (r'classes is', lambda r: chars(r)['changes'][1]['classes'].update(
                new=['print', 'alpha'])),
            (r'classes is', lambda r: chars(r)['changes'][1]['classes'].update(
                new=['alpha', 'alpha'])),
            (r'classes is', lambda r: chars(r)['changes'][1]['classes'].update(
                new=['letter'])),
            (r'classes is', lambda r: chars(r)['changes'][1]['classes'].update(
                new=[])),
            (r'classes is', lambda r: chars(r)['changes'][1]['classes'].update(
                old=None)),
            ('not in order', lambda r: chars(r)['changes'][1].update(
                chars=['U+08BF', 'U+08BE'])),
            ('not in order', lambda r: chars(r).update(
                changes=chars(r)['changes'][::-1])),
            ('not in order', lambda r: chars(r)['changes'][2].update(
                chars=['U+08BE'])),
            ('not in order', lambda r: byts(r)['changes'][0].update(
                bytes=['A0', 'A0'])),
            ('twice or out of order', lambda r: r[0]['byte_groups'].append(
                {'names': ['th_TH'], 'changes': [
                    {'bytes': ['41'], 'classes': {'old': [],
                                                  'new': ['print']}}]})),
            ('twice or out of order', lambda r: (
                byts(r).update(names=['th_TH']),
                r[0]['byte_groups'].append(
                    {'names': ['de_DE'], 'changes': [
                        {'bytes': ['41'], 'classes': {
                            'old': [], 'new': ['print']}}]}))),
            # Each group against its `!!`.
            ('printed the earlier format', lambda r: add(
                r, 'ctype_earlier_format', {'side': 'old'})),
            (r'character_groups are .* ' + ours, lambda r: bang(
                r, 'ctype_characters_changed').update(count=3)),
            (r'character_groups are .* ' + ours, lambda r: bang(
                r, 'ctype_characters_changed').update(names=[], locales=1)),
            (r'character_groups are .* ' + ours, lambda r: chars(r)[
                'changes'][1].update(classified=True)),
            (r'character_groups are .* ' + ours, lambda r: drop(
                r, 'ctype_characters_changed')),
            (r'byte_groups are .* ' + ours, lambda r: bang(
                r, 'ctype_bytes_changed')['bytes'].pop()),
            (r'byte_groups are .* ' + ours, lambda r: bang(
                r, 'ctype_bytes_changed').update(names=[
                    'de_DE', 'ja_JP', 'sv_SE', 'th_TH'])),
            (r'byte_groups are .* ' + ours, lambda r: add(
                r, 'ctype_bytes_changed', bang(r, 'ctype_bytes_changed'))),
            # The locales not checked and those of EUC against theirs.
            (r'lines \(not checked\)', lambda r: r[0]['lines'].update(
                yy_YY='refused', xx_XX='not checked')),
            (r'lines \(not checked\)', lambda r: bang(
                r, 'ctype_not_checked')['locales'].append(
                    {'name': 'th_TH', 'side': 'old', 'why': 'w'})),
            ('give EUC', lambda r: r[0]['lines'].update(
                ko_KR='other encoding')),
            ('give EUC', lambda r: r[0]['lines'].update(th_TH='euc')),
            ('give EUC', lambda r: bang(r, 'euc_same')['groups'].append(
                {'encoding': 'TIS-620', 'names': ['th_TH']})),
            ('give EUC', lambda r: bang(r, 'euc_same')['groups'].append(
                {'encoding': 'X', 'names': ['C']})),
            # The groups of EUC, read as those of characters and held to
            # their `!!`.
            (r'euc\.character_groups\[0\]\.names is', lambda r: euc(r)[
                'character_groups'][0].update(names=['th_TH'])),
            (r'euc\.character_groups\[0\]\.changes\[0\] is', lambda r: euc(
                r)['character_groups'][0]['changes'][0].update(chars=[])),
            (r'euc\.character_groups are .* ' + ours, lambda r: bang(
                r, 'euc_characters_changed').update(count=1)),
            (r'euc\.character_groups are .* ' + ours, lambda r: euc(r)[
                'character_groups'][0]['changes'][0].update(classified=True)),
            (r'euc\.character_groups are .* ' + ours, lambda r: bang(
                r, 'euc_characters_changed').update(classified=[
                    {'character': 'U+3000', 'change': 'x'}])),
            (r'euc\.character_groups are .* ' + ours, lambda r: bang(
                r, 'euc_characters_changed')['groups'][0]['names'].append(
                    'ko_KR')),
            # Compared for ASCII alone: its shape, and each half of its
            # tie to the lines on EUC.
            (r'ascii_alone is', lambda r: euc(r)['ascii_alone'][0].update(
                side='odd')),
            (r'ascii_alone is', lambda r: euc(r)['ascii_alone'].append(
                {'side': 'new', 'groups': [
                    {'encoding': 'EUC-KR', 'names': ['ko_KR']}]})),
            (r'ascii_alone names', lambda r: euc(r)['ascii_alone'].append(
                {'side': 'old', 'groups': [
                    {'encoding': 'EUC-JP', 'names': ['ja_JP']}]})),
            (r'ascii_alone names', lambda r: euc(r)['ascii_alone'][0][
                'groups'].append({'encoding': 'TIS-620',
                                  'names': ['th_TH']})),
            (r'euc\.ascii_alone names .* change', lambda r: euc(r)[
                'ascii_alone'][0]['groups'].append(
                    {'encoding': 'EUC-KR', 'names': ['ko_KR']})),
            (r'euc\.ascii_alone names .* change', lambda r: add(
                r, 'euc_ascii_same', {'side': 'new', 'groups': [
                    {'encoding': 'EUC-JP', 'names': ['ja_JP']}]})),
            # The locales of EUC not checked: their shape, and against
            # their `!!`, the reason as a sentence starts with it.
            (r'not_checked is', lambda r: euc(r)['not_checked'][0].update(
                side='odd')),
            (r'not_checked is', lambda r: euc(r)['not_checked'][0].update(
                odd=1)),
            (r"ascii_alone names \['ja_JP', 'th_TH'\]$", lambda r: (
                r[1].update(state='not reported', why=['x']),
                euc(r)['ascii_alone'][0]['groups'].append(
                    {'encoding': 'TIS-620', 'names': ['th_TH']}))),
            (r'not_checked is', lambda r: euc(r)['not_checked'][0].update(
                side='both')),
            (r'not_checked is', lambda r: euc(r)['not_checked'].append(
                {'name': 'ko_KR', 'side': 'old', 'why': 'w'})),
            (r'not_checked is', lambda r: euc(r)['not_checked'].insert(
                0, {'name': 'th_TH', 'side': 'old', 'why': 'w'})),
            (r'euc\.not_checked are', lambda r: bang(
                r, 'euc_not_checked')['reasons'][0].update(side='new')),
            (r'euc\.not_checked are', lambda r: bang(
                r, 'euc_not_checked')['reasons'][0].update(
                    why="Glibc's converter of EUC-TW could not be "
                        'measured: x')),
            (r'euc\.not_checked are', lambda r: bang(
                r, 'euc_not_checked')['reasons'][1].update(
                    why='the converter part holds no EUC-TW')),
            (r'euc\.not_checked are', lambda r: bang(
                r, 'euc_not_checked')['reasons'][1]['groups'].append(
                    {'encoding': 'EUC-KR', 'names': ['ko_KR']})),
            (r'euc\.not_checked are', lambda r: euc(r)['not_checked'].pop()),
            # The locales of UTF-8 under the rows of its converter's line.
            (r'utf8\.names is', lambda r: r[0]['utf8'].update(
                names=['sv_SE', 'de_DE'])),
            (r'utf8\.names is', lambda r: r[0]['utf8'].update(
                names=['sv_SE', 'sv_SE'])),
            (r'utf8\.names is', lambda r: r[0]['utf8'].update(
                names=['th_TH'])),
            (r'utf8\.names are', lambda r: r[0]['utf8'].update(
                names=['de_DE', 'sv_SE'])),
            (r'utf8\.names are', lambda r: r[0]['utf8'].update(names=[])),
            (r'utf8\.names are', lambda r: drop(r, 'utf8_changed')),
        ]

        def read(r):
            rd._ctype('step11.checks.ctype', r[0], r[1])
        read(copy.deepcopy(good))
        # Two characters that share one change of capital, and a locale of
        # EUC a UTF8 database can use too: read whole.
        shared = copy.deepcopy(good)
        chars(shared)['changes'][0].update(
            chars=['U+0282', 'U+0283'], upper={'old': 'U+0282',
                                              'new': 'U+A7C5'})
        bang(shared, 'ctype_characters_changed').update(count=5, classified=[
            {'character': 'U+0282', 'change': 'x'},
            {'character': 'U+0283', 'change': 'x'},
            {'character': 'U+1E9E', 'change': 'y'}])
        for i in shared[1]['items']:
            if i['kind'] == 'ctype_characters_changed':
                i['text'] = i['text'].replace('for 4 ', 'for 5 ')
        add(shared, 'euc_ascii_same', {'side': 'new', 'groups': [
            {'encoding': 'EUC-JP', 'names': ['de_DE']}]})
        read(shared)
        # A file of an earlier format, whose line on UTF-8's converter is
        # one machine's: its locales read, held to their number alone.
        early = ({'state': 'earlier format', 'utf8': {'names': ['sv_SE']}},
                 {'state': 'reported', 'items': [
                     {'kind': 'ctype_earlier_format', 'data': {'side': 'old'}},
                     {'kind': 'utf8_one_side', 'data': {
                         'side': 'new', 'why': [], 'locales': 1,
                         'sequences': [{'bytes': 'C3 A9', 'old': 'U+00E9',
                                        'new': 'U+00EA'}],
                         'label': 'LC_CTYPE_group_1',
                         'who': '1 locale(s) of UTF-8'},
                      'text': '!! x: on the new machine glibc reads 1 byte '
                              'sequence(s) as another character than the one '
                              'they encode, in 1 locale(s) of UTF-8, so '
                              'upper(), lower()'}]})
        read(early)
        early[0]['utf8']['names'] = []
        with self.assertRaisesRegex(rd.ReportError, r'utf8\.names are'):
            read(early)
        for why, change in cases:
            with self.subTest(why=why, line=change.__code__.co_firstlineno):
                r = copy.deepcopy(good)
                change(r)
                with self.assertRaisesRegex(rd.ReportError, why):
                    read(r)

    def refuses_by(self, change):
        r = copy.deepcopy(self.good)
        change(r)
        held_whole(r)

    def test_the_euc_side_is_that_of_upper_and_lower(self):
        """The machine whose converter of EUC does not open, for each
        locale of EUC compared (_euc_ascii_sides): as the lines on EUC
        say it, compared for ASCII alone or the same for ASCII, and as the
        lines on upper(), lower() and ILIKE say it, an error on the new
        machine, on the old one or on both; each wrong alone, in either
        direction, is refused; a locale of another encoding in those lines
        is not one of them; and the check runs through held()."""
        def run(alone, same, new, back, both, other=()):
            c = {'ctype': {'state': 'compared', 'euc': {'ascii_alone': [
                {'side': s, 'groups': [{'encoding': 'E', 'names': n}]}
                for s, n in alone]}},
                 'postgres_use': {'state': 'checked', 'back': [
                     {'encoding': 'E', 'names': back}] if back else []}}
            items = [{'kind': 'euc_ascii_same', 'data': {
                'side': s, 'groups': [{'encoding': 'E', 'names': n}]}}
                for s, n in same]
            items += [{'kind': k, 'data': {'groups': [
                {'encoding': 'E', 'names': n}]}}
                for k, n in (('use_error_new', new), ('use_error_both', both))
                if n]
            items += [{'kind': 'euc_same', 'data': {'other': False, 'groups': [
                {'encoding': 'E', 'names': list(other)}]}}] if other else []
            rd._euc_ascii_sides('x', c, {'state': 'reported', 'items': items})
        good = dict(alone=[('new', ['a'])], same=[('both', ['b']),
                                                  ('old', ['c'])],
                    new=['a', 'th_TH'], back=['c'], both=['b'], other=['d'])
        run(**good)
        for why, over in (
                ('a side', dict(alone=[('old', ['a'])])),
                ('a side', dict(same=[('new', ['b']), ('old', ['c'])])),
                ('missing on EUC', dict(same=[('both', ['b'])],
                                        other=['c', 'd'])),
                ('missing on upper', dict(back=[])),
                ('a locale of EUC the same', dict(new=['a', 'd'])),
                ('a locale of EUC changed', dict(both=['b', 'a']))):
            with self.subTest(why=why):
                with self.assertRaisesRegex(rd.ReportError,
                                            'compare ASCII alone on'):
                    run(**dict(good, **over))

        def change(r):
            d = {'side': 'new', 'groups': [{'encoding': 'UTF-8',
                                            'names': ['sv_SE']}]}
            r['warnings']['step11']['items'].append(
                {'kind': 'euc_ascii_same',
                 'class': rd.KINDS['euc_ascii_same'][0],
                 'title': rd.KINDS['euc_ascii_same'][2](d), 'data': d,
                 'text': '!! x'})
        with self.assertRaisesRegex(rd.ReportError, 'compare ASCII alone on'):
            self.refuses_by(change)

    def test_the_ctype_constants_are_locale_orders(self):
        """The classes and sides the reader allows for the character rules,
        the lines each kind of group compares, and the words a reason keeps
        as they are where it starts a sentence (with _sentence against
        sentence), are those locale_order writes and prints by; and
        locale_order refuses to write a state, line, class or side outside
        its own constants: a class or side it added and the reader did not
        would refuse a real run."""
        import locale_order as lo
        for name in ('CTYPE_CLASSES',
                     'CTYPE_COMPARED', 'CTYPE_SIDES', 'SENTENCE_AS_IS'):
            with self.subTest(name=name):
                self.assertEqual(getattr(rd, name), getattr(lo, name))
        data = self.ctype_rich()[0]
        self.assertIs(lo.ctype_held(data), data)
        # The reader's sentence of a reason is locale_order's.
        for why in ("glibc's converter", 'iconv_open said', 'its encoding',
                    'Its encoding', 'glibcx', 'g', ''):
            with self.subTest(why=why):
                self.assertEqual(rd._sentence(why), lo.sentence(why))
        for change in (lambda d: d.update(state='same'),
                       lambda d: d['lines'].update(C='odd'),
                       lambda d: d['byte_groups'][0]['changes'][0][
                           'classes'].update(new=['letter']),
                       lambda d: d['euc']['character_groups'][0]['changes'][
                           0]['classes'].update(new=['letter']),
                       lambda d: d['euc']['ascii_alone'][0].update(
                           side='either'),
                       lambda d: d['euc']['not_checked'][0].update(
                           side='either')):
            d = copy.deepcopy(data)
            change(d)
            with self.assertRaisesRegex(ValueError, 'outside their'):
                lo.ctype_held(d)

    def test_a_value_outside_its_list(self):
        self.refuses(lambda r: r['run'].update(order='reversed'))
        self.refuses(lambda r: r['step11']['verdicts']['C'].update(
            verdict='same'))
        self.refuses(lambda r: r['step2']['removed']['rows'][0].update(
            how='gone'))

    def test_a_null(self):
        self.refuses(lambda r: r['step2']['listed'].update(compared=None))
        # Where no other check looks at the type: only the null rule.
        self.refuses(lambda r: r['step11']['verdicts']['C'].update(
            words=None))
        self.refuses(lambda r: r['pair'].update(slug=None))

    def test_facts_that_do_not_hang_together(self):
        """Each a report a run cannot write: rules set beside with a
        locale step 2 gave no rules for; step 2's per-locale rules kept
        where it read no machines; its lists reported where its record says
        it compared nothing; the check ended as one commit where something
        was compared."""
        self.refuses(lambda r: r['step2']['rules_by_name']['locales']
                     ['by_name'].pop('sv_SE'))
        self.refuses(lambda r: r['step2']['rules_by_name'].update(
            nothing={'state': 'commit', 'what': 'x'}))
        self.refuses(lambda r: r['step2']['rules_by_name'].update(
            charmaps={'state': 'one commit'}))
        self.refuses(lambda r: r['step2']['rules_by_name'].update(
            machines=False))

    def test_each_rule_of_step2s_record_alone(self):
        """Each rule broken alone, the others kept, so that no case is
        refused by a rule other than the one it names."""
        unset = {'state': 'not reported', 'why': 'x'}
        na = {'state': 'not applicable', 'why': 'x'}

        def rules_without_machines(r):
            # Per-locale rules where step 2 did not read two machines.
            rb = r['step2']['rules_by_name']
            rb.update(machines=False)
            r['step11']['rules_beside'] = unset
        self.refuses(rules_without_machines)

        def lists_where_nothing_was_compared(r):
            rb = r['step2']['rules_by_name']
            rb.update(nothing={'state': 'commit', 'what': 'x'},
                      charmaps={'state': 'one commit'}, locales=na)
            r['step11']['rules_beside'] = unset
        self.refuses(lists_where_nothing_was_compared)

        def all_three_kept(r):
            # The control: the same report, each rule kept, is read.
            lists_where_nothing_was_compared(r)
            for part in ('listed', 'rules_characters', 'rules'):
                r['step2'][part] = {'state': 'not compared', 'why': 'x'}
            r['step2']['character_sets'] = {'state': 'one commit',
                                            'text': {'line': 'x'}}
            r['step2']['transliteration'] = {'state': 'one commit'}
        r = copy.deepcopy(self.good)
        all_three_kept(r)
        self.assertEqual(held_whole(r), r)

    def test_a_warning_whose_list_or_title_is_not_its_kinds(self):
        """Each item is held to KINDS: its list, its title, its data."""
        item = lambda r: r['warnings']['step1']['items'][1]
        self.refuses(lambda r: item(r).update({'class': 'not checked'}))
        self.refuses(lambda r: item(r).update(title='Nothing changed'))
        self.refuses(lambda r: item(r).update(kind='same_commit'))
        self.refuses(lambda r: item(r)['data'].update(version=''))
        self.refuses(lambda r: item(r).pop('title'))
        step2 = lambda r: r['warnings']['step2']['items'][1]
        self.refuses(lambda r: step2(r).update(title='Nothing changed'))
        self.refuses(lambda r: step2(r)['data']['names'].pop())
        self.refuses(lambda r: r['warnings'].update(step2=NOT_YET))
        step11 = lambda r: r['warnings']['step11']['items'][1]
        self.refuses(lambda r: step11(r).update(title='Nothing changed'))
        self.refuses(lambda r: step11(r)['data'].update(told='yes'))
        self.refuses(lambda r: r['warnings'].update(step11=NOT_YET))

    def test_step11_warnings_not_run_exactly_when_step11_did_not_run(self):
        """Step 11's warnings are not run where step 11 is, and only
        there: refused by that check, not by another."""
        def no_warnings(r):
            r['warnings']['step11'] = {'state': 'not run', 'why': 'x'}

        def no_step11(r):
            r['step11'] = {'state': 'not run', 'why': "no machines' files",
                           'not_done': list(rd.STEP11_NOT_DONE)}
        for change in (no_warnings, no_step11):
            r = copy.deepcopy(self.good)
            change(r)
            with self.subTest(change=change.__name__), \
                    self.assertRaisesRegex(rd.ReportError,
                                           'warnings.step11 is not run'):
                held_whole(r)

    def test_step0_not_run_with_the_machines_given(self):
        def change(r):
            r['warnings']['step0'] = {'state': 'not run', 'why': 'x'}
        self.refuses(change)

    def test_not_run_says_what_it_leaves(self):
        def change(r):
            r['step11'] = {'state': 'not run', 'why': 'x', 'not_done': []}
        self.refuses(change)

    def test_a_warning_that_names_a_locale_otherwise_than_its_verdict(self):
        """held() holds step 11's `!!` named by verdict to the verdicts
        (_warned_held): a locale said not on the new machine that the
        verdicts say changed is refused."""
        def change(r):
            r['warnings']['step11']['items'].append(rd.warning_item(
                'x', 'not_on_new_machine',
                {'locales': ['sv_SE'], 'postgres': pg_of('sv_SE')}, '!! x'))
        r = copy.deepcopy(self.good)
        change(r)
        with self.assertRaisesRegex(rd.ReportError,
                                    r"not_on_new_machine names \['sv_SE'\], "
                                    r"the verdicts \[\]"):
            held_whole(r)


    def test_a_warning_that_counts_a_changed_locale_its_table_names(self):
        """held() hands _warned_held the groups of step 11's findings: C
        unchanged only as far as measured, and a cut list of the locales
        not compared by their sort table that counts one more than C,
        where the only changed one, sv_SE, has a line of its table:
        refused (read with every changed one counted, it would pass)."""
        r = copy.deepcopy(self.good)
        s = r['step11']
        self.assertEqual(s['findings']['groups'][0]['sort_table']['state'],
                         'changed')
        s['verdicts']['C'] = {
            'verdict': 'far',
            'words': 'unchanged only as far as step 11 measured it'}
        s['counts']['unchanged_as_far_as_measured'] = 1
        r = self.tables_warned(r, not_compared=['C'], more=1)
        items = r['warnings']['step11']['items']
        k = [n for n, i in enumerate(items) if i['kind'] == 'closing']
        self.assertEqual(len(k), 1)
        items[k[0]] = rd.warning_item('x', 'closing', {'state': 'plain'},
                                      items[k[0]]['text'])
        with self.assertRaisesRegex(rd.ReportError,
                                    'tables_not_compared counts 2, more than '
                                    'the 1 it can name'):
            held_whole(r)


class StepElevensWarningsNameTheVerdicts(unittest.TestCase):
    """report_data._warned_held: the `!!` of step 11 that name locales by
    their verdict, against the verdicts of the same run. A run of every
    verdict, each `!!` right, read; then each rule, and each half of a rule
    of two, written wrong alone and refused for its reason."""

    VERDICTS = {'c1': 'changed', 'c2': 'changed', 'f1': 'far', 'f2': 'far',
                'f3': 'far', 'u1': 'unmeasured', 'o1': 'only old',
                'n1': 'only new', 'x': 'firm'}

    def verdicts(self):
        return {n: {'verdict': v, 'words': '-'}
                for n, v in self.VERDICTS.items()}

    def groups(self):
        # c1's sort table printed no line; c2's changed.
        return [{'locales': {'c1': {}}, 'sort_table': {'state': 'no line'}},
                {'locales': {'c2': {}}, 'sort_table': {'state': 'changed'}}]

    def data(self):
        """{kind: data} of a run whose `!!` say each what the verdicts
        say."""
        return {
            'not_measured': {'locales': [
                {'name': 'u1', 'reason': 'error', 'side': 'both',
                 'why': 'x'}], 'postgres': pg_of('u1')},
            'not_on_new_machine': {'locales': ['o1'],
                                   'postgres': pg_of('o1')},
            'partly_measured': {'locales': [{'name': 'f1', 'count': 1}]},
            'measured_in_part': {'groups': [
                {'names': ['c2', 'f2'], 'side': 'old', 'charmap': 'UTF-8',
                 'count': 1, 'examples': ['x']}]},
            'tables_disagree': {'names': ['c1'], 'more': 0},
            'tables_not_compared': {'groups': [
                {'why': 'x', 'names': ['c1', 'f1', 'f2', 'f3', 'u1'],
                 'more': 0}]},
        }

    def warned(self, data):
        return {'state': 'reported', 'items': [
            rd.warning_item('x', kind, d, '!! x')
            for kind, d in data.items()]}

    def held(self, data, verdicts=None):
        rd._warned_held('run', verdicts or self.verdicts(), self.groups(),
                        self.warned(data))

    def cut(self, names, more):
        d = self.data()
        d['tables_not_compared']['groups'][0].update(names=names, more=more)
        return d

    def test_each_warning_as_its_verdicts_say_is_read(self):
        self.held(self.data())
        # No `!!` at all, where no verdict calls for one.
        self.held({}, verdicts={n: {'verdict': v, 'words': '-'}
                                for n, v in (('c1', 'changed'),
                                             ('x', 'firm'))})
        # A list cut: as many as the unchanged ones as far as measured
        # (3), and as many as it can name (3, c1 and u1): 5.
        self.held(self.cut(['f1'], 2))
        self.held(self.cut(['f1'], 4))
        # The warnings not reported: which locales they name is not known.
        rd._warned_held('run', self.verdicts(), self.groups(),
                        {'state': 'not reported', 'why': ['x']})

    def test_each_rule_written_wrong_alone(self):
        def edit(kind, **to):
            d = self.data()
            if to.get('drop'):
                del d[kind]
            else:
                d[kind].update(to)
                # Its PostgreSQL names those of the locales it names, as
                # report_data's WHOLE asks, so the case is refused by the
                # rule it names.
                if 'postgres' in d[kind]:
                    d[kind]['postgres'] = pg_of(*(
                        x['name'] if isinstance(x, dict) else x
                        for x in d[kind]['locales']))
            return d
        nm = self.data()['not_measured']['locales'][0]
        cases = [
            ('not measured left out', edit('not_measured', drop=True),
             r"not_measured names \[\], the verdicts \['u1'\]"),
            ('not measured, one more', edit('not_measured', locales=[
                nm, dict(nm, name='x')]),
             r"not_measured names \['u1', 'x'\]"),
            ('not on the new machine twice',
             edit('not_on_new_machine', locales=['o1', 'o1']),
             'not_on_new_machine names a locale twice'),
            ('not on the new machine left out',
             edit('not_on_new_machine', drop=True),
             r"not_on_new_machine names \[\], the verdicts \['o1'\]"),
            ('not on the new machine, one only new',
             edit('not_on_new_machine', locales=['o1', 'n1']),
             r"not_on_new_machine names \['n1', 'o1'\]"),
            ('partly twice', edit('partly_measured', locales=[
                {'name': 'f1', 'count': 1}, {'name': 'f1', 'count': 2}]),
             'partly_measured names a locale twice'),
            ('partly, a changed one', edit('partly_measured', locales=[
                {'name': 'c1', 'count': 1}]),
             r"partly_measured names \['c1'\], not unchanged only"),
            ('in part, a firm one', edit('measured_in_part', groups=[
                {'names': ['x'], 'side': 'new', 'charmap': 'UTF-8',
                 'count': 1, 'examples': ['x']}]),
             r"measured_in_part names \['x'\], neither"),
            ('in part, one not measured', edit('measured_in_part', groups=[
                {'names': ['u1'], 'side': 'new', 'charmap': 'UTF-8',
                 'count': 1, 'examples': ['x']}]),
             r"measured_in_part names \['u1'\], neither"),
            ('disagree, an unchanged one',
             edit('tables_disagree', names=['f1']),
             r"tables_disagree names \['f1'\], not changed"),
            ('disagree, more than the changed',
             edit('tables_disagree', more=2),
             'tables_disagree counts more than the 2 changed'),
            ('not compared, a firm one', self.cut(['f1', 'f2', 'f3', 'x'], 0),
             r"tables_not_compared names \['x'\], neither"),
            ('not compared, a changed one its table names',
             self.cut(['c2', 'f1', 'f2', 'f3'], 0),
             r"tables_not_compared names \['c2'\], neither"),
            ('not compared, one left out', self.cut(['c1', 'f1', 'f2'], 0),
             r"leaves out 1 unchanged only as far as measured, such as "
             r"\['f3'\], and cuts 0"),
            ('not compared, cut short of them', self.cut(['f1'], 1),
             r"leaves out 2 .* such as \['f2', 'f3'\], and cuts 1"),
            ('not compared, others printed, them cut short',
             self.cut(['c1', 'f1', 'u1'], 1),
             r"leaves out 2 .* such as \['f2', 'f3'\], and cuts 1"),
            ('not compared, more than it can name', self.cut(['f1'], 5),
             'tables_not_compared counts 6, more than the 5'),
        ]
        for name, data, message in cases:
            with self.subTest(case=name):
                with self.assertRaisesRegex(rd.ReportError, message):
                    self.held(data)


class StepTwosRulesHangTogether(_Folder):
    """step2.rules (drawn from step 2's rows), each fact written wrong alone,
    refused by held() for the reason named, on two machines and on two
    tags; and the controls that a right change is read."""

    def read(self, r):
        return held_whole(r)

    def check(self, good, cases, controls=()):
        self.assertEqual(self.read(copy.deepcopy(good)), good)
        for why, change in cases:
            with self.subTest(why=why, line=change.__code__.co_firstlineno):
                r = copy.deepcopy(good)
                change(r)
                self.reworded(r)
                with self.assertRaisesRegex(rd.ReportError, why):
                    self.read(r)
        for change in controls:
            with self.subTest(control=change.__code__.co_firstlineno):
                r = copy.deepcopy(good)
                change(r)
                self.reworded(r)
                self.assertEqual(self.read(r), r)

    @staticmethod
    def reworded(r):
        """The sentences the page's data holds of step 2's character set
        check and of its transliterations worded again from the records
        as a case left them (worded), so that each case is refused for
        the fact it changes; the sentences' own rule has cases of its own
        (StepTwosSentences)."""
        s2 = r['step2']
        for k in ('character_sets', 'transliteration'):
            if s2[k]['state'] in ('reported', 'no change'):
                try:
                    s2[k] = worded(s2[k])
                except (TypeError, KeyError):
                    pass        # a shape no wording reads: refused first

    def machines(self):
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        step0_rows(self.d, STEP0_ODD)
        step1_rows(self.d, STEP1_EVERY_RUN)
        warnings_rows(self.d, 11, ['tag_names_no_release', 'other_encoding',
                                   'closing'])
        return self.written(**ON_MACHINES)

    def test_on_two_machines(self):
        good = self.machines()

        def R(r):
            return r['step2']['rules']

        def more(r, **k):
            for key, n in k.items():
                R(r)['totals'][key] += n
                R(r)['totals']['names'] += n

        def added(r, spellings, renamed_from='xx', name='yy'):
            R(r)['added'] = {'state': 'plain', 'rows': [
                {'name': name, 'spellings': spellings,
                 'renamed_from': renamed_from}]}
            more(r, not_compared=1)

        def group(r, **k):
            R(r)['differ'][0].update(k)

        def CH(r):
            return r['step2']['rules_characters']['rows']

        cases = [
            ('totals do not add up',
             lambda r: R(r)['totals'].update(names=99)),
            ('names in its groups', lambda r: more(r, differ=1)),
            (r'differ\[0\]: ', lambda r: group(
                r, characters={'state': 'listed', 'codepoints': [0, 1]})),
            (r'differ\[0\]: ', lambda r: group(
                r, every_rule=False)),
            ('names one locale twice', lambda r: R(r)['differ'].append(
                copy.deepcopy(R(r)['differ'][0]))),
            # The characters file's rows: a name twice, a row of rules not
            # said to differ, characters of no known form.
            (r'rules_characters\.rows\[2\]', lambda r: CH(r).append(
                list(CH(r)[0]))),
            (r'rules_characters\.rows\[0\]', lambda r: CH(r)[0].__setitem__(
                1, 'same')),
            (r'rules_characters\.rows\[0\]', lambda r: CH(r)[0].__setitem__(
                3, 'U+41')),
            (r'rules_characters\.rows\[0\]', lambda r: CH(r)[0].__setitem__(
                2, 'maybe')),

            ('which Removed gives', lambda r: added(
                r, {'state': 'not measured on that machine'}, 'qq')),
            ('added.state is', lambda r: (
                added(r, {'state': 'not measured on that machine'}),
                R(r)['added'].update(state='notice'))),
            ('is no measured name of', lambda r: added(r, ['zz_ZZ'])),
            ('with machines=True', lambda r: added(
                r, {'state': 'not in SUPPORTED'})),
            ('counted, yet not read on both machines',
             lambda r: R(r)['unread'].append(
                 {'name': 'zz_U', 'counted': True,
                  'why': ['symlink on the old machine',
                          'symlink on the new machine']})),
            ('not_compared', lambda r: more(r, not_compared=1)),
            ('unbuilt is', lambda r: R(r).update(
                unbuilt={'state': 'listed', 'names': []})),
            ('printed bare', lambda r: R(r)['not_ascii'].append('zz_ZZ')),
            ('where step 2 compared something', lambda r: r['step2'].update(
                rules={'state': 'not compared', 'why': 'x'})),
            ('added files give as from', lambda r: added(
                r, {'state': 'not measured on that machine'}, '-')),
            # sv_SE is measured, and step 11 calls it on the new machine.
            ('measured on the new machine under it', lambda r: added(
                r, {'state': 'not measured on that machine'}, '-', 'sv_SE')),
            ('yet a `!!`', lambda r: r['warnings']['step2']['items'].append(
                rd.warning_item('x', 'added_not_at_old',
                                {'at': 'glibc-2.28', 'named': 'tag',
                                 'locales': ['zz']}, '!! added_not_at_old'))),
            ('in the list', lambda r: (
                r['step2']['listed']['compared'].append('zz Z'),
                R(r)['not_ascii'].append(ascii('zz Z')))),
        ]
        self.check(good, cases, controls=[
            # A file only the new side has, renamed from a removed one,
            # that no name measured on the new machine is built from.
            lambda r: added(r, {'state': 'not measured on that machine'}),
            # The names measured on the new machine under the file.
            lambda r: added(r, ['sv_SE'], '-', 'sv_SE'),
        ])

    def test_on_two_tags(self):
        step2_files(self.d)
        step1_rows(self.d, STEP1_EVERY_RUN)
        # A file only the new side has, in no SUPPORTED.
        _STEP2_ROWS[self.d][0]['zz_NEW'] = rule('new', 'not compared')
        step2_warnings(self.d, [('added_not_at_old', {})])
        good = self.written()

        def items(r):
            return r['warnings']['step2']['items']

        def warning(kind, data):
            return rd.warning_item('x', kind, data, f'!! {kind}')

        def no_c(r):
            # Without the run's own `!!` on C, which neither side has.
            items(r)[:] = [x for x in items(r)
                           if x['kind'] != 'c_utf8_no_source']

        def c_added(r):
            no_c(r)
            rules = r['step2']['rules']
            rules['added']['rows'].append(
                {'name': 'C.UTF-8', 'renamed_from': '-',
                 'spellings': {'state': rd.MISSING_STATES[2]}})
            rules['totals']['not_compared'] += 1
            rules['totals']['names'] += 1

        def notice_names(r, names):
            items(r)[0]['data']['locales'] = names
            items(r)[0]['title'] = rd.KINDS['added_not_at_old'][2](
                items(r)[0]['data'])

        cases = [
            ('the `!!`', lambda r: notice_names(r, ['zz_OTHER'])),
            ('the `!!`', lambda r: items(r).clear()),
            ('added.state is', lambda r: r['step2']['rules']['added'].update(
                state='plain')),
            ('rules not known names', lambda r: items(r).append(warning(
                'added_rules_unknown', {'old': 'glibc-2.28',
                                        'new': 'glibc-2.34',
                                        'locales': [{'name': 'zz_X',
                                                     'why': 'w'}]}))),
            ('not among the added files', lambda r: (
                no_c(r), items(r).append(warning(
                    'c_utf8_no_source', {'sides': ['glibc-2.28']})))),
            ('not among the removed files', lambda r: (
                no_c(r), items(r).append(warning(
                    'c_utf8_no_source', {'sides': ['glibc-2.34']})))),
            ('with no machines', lambda r: r['step2']['rules'][
                'unread'].append({'name': 'zz_U', 'counted': False,
                                  'why': ['symlink on the new machine']})),
            ('C.UTF-8 has no file at the old', lambda r: c_added(r)),
            ('with the added state', lambda r: (c_added(r), r['step2'][
                'rules']['added']['rows'][-1].update(
                    spellings={'state': 'not in SUPPORTED'}), items(r).append(
                warning('c_utf8_no_source', {'sides': ['glibc-2.28']})))),
            ('not all in the list', lambda r: r['step2']['rules'][
                'unbuilt']['names'].append('zz_ZZ')),
            ('neither in the list', lambda r: (
                r['step2']['rules']['differ'].append(
                    {'names': ['zz_A'], 'every_rule': False,
                     'characters': {'state': 'none named'}}),
                r['step2']['rules']['totals'].update(
                    differ=2, names=r['step2']['rules']['totals']['names']
                    + 1),
                r['step2']['rules_characters']['rows'].append(
                    ['zz_A', 'differs', 'no', '']))),
        ]
        self.check(good, cases, controls=[
            lambda r: items(r).append(warning(
                'added_rules_unknown', {'old': 'glibc-2.28',
                                        'new': 'glibc-2.34',
                                        'locales': [{'name': 'zz_NEW',
                                                     'why': 'w'}]})),
            # Both tags without C: C.UTF-8 is neither added nor removed.
            lambda r: items(r).append(warning(
                'c_utf8_no_source', {'sides': ['glibc-2.28',
                                               'glibc-2.34']})),
            # C at the new tag alone: added, and the `!!` says so.
            lambda r: (c_added(r), items(r).append(warning(
                'c_utf8_no_source', {'sides': ['glibc-2.28']}))),
        ])

    def test_where_nothing_was_compared(self):
        what = nothing_files(self.d)
        good = self.written(order_words='same commit tag tag tags')
        self.assertEqual(good['step2']['rules'],
                         {'state': 'not compared', 'why': what})
        self.check(good, [
            ('is not', lambda r: r['step2']['rules'].update(why='x')),
        ])

    def test_the_constants_are_step_2s(self):
        """The states the reader takes are the ones step 2 writes: each of
        a group whose rules differ, and each of the files only the new side
        has, drawn here (rules_drawn)."""
        import filter_lc_collate_changes as f
        self.assertEqual(rd.MISSING_STATES,
                         tuple(f.MISSING_STATES.values()) + (f.C_NOTICE,))

        def drawn(side, **rows):
            return f.rules_drawn(
                {n: rs.Rule(trees, state, why, chars, every, None, None)
                 for n, (trees, state, why, chars, every) in rows.items()},
                None, f.RulesFacts('a', 'b', side, 'tag', False, None, None),
                {}, None).record
        got = drawn('tag', aa=('both', 'differs', None, [0x61], False),
                    bb=('both', 'differs', None, [0x61], True),
                    cc=('both', 'differs', None, [], True),
                    dd=('both', 'differs', 'w', None, True))
        self.assertEqual([x['characters']['state'] for x in got['differ']],
                         list(rd.CHARACTER_STATES))
        new = {'ee': ('new', 'not compared', 'w', None, False)}
        self.assertEqual((got['added']['state'],
                          drawn('build', **new)['added']['state'],
                          drawn('tag', **new)['added']['state']),
                         rd.ADDED_STATES)


class StepTwosTransliterationHangsTogether(_Folder):
    """step2.transliteration (drawn from step 2's character set check in
    the run's database), each fact
    written wrong alone, refused by held() for the reason named, on two
    tags, on two machines and where the character set check did not run;
    and the controls that a right change is read. On two machines also
    step 2's rules by name, each name's mark held to the rows of both
    checks of its file, and their five fields, read as step 2 writes
    them."""

    read = StepTwosRulesHangTogether.read
    check = StepTwosRulesHangTogether.check
    reworded = staticmethod(StepTwosRulesHangTogether.reworded)

    def files(self, **by_name):
        """The check compared 3 builds in GB18030 and UTF-8, of which UTF-8
        changed; the
        transliterations: 5 elements of 2 builds, sv_SE listed with 3
        built differently, C not compared, and its `!!`."""
        step2_files(self.d, **by_name)
        machines = by_name.get('machines')
        sv, c = (('sv_SE', 'C.utf8') if machines
                 else ('sv_SE.UTF-8', 'C.UTF-8'))
        charmap_rows(self.d, {
            'state': 'compared', 'builds': 3,
            'charmaps': ['GB18030', 'UTF-8'],
            'changed': [{'old': 'UTF-8', 'new': 'UTF-8', 'state': 'compared',
                         'added': 2, 'removed': 0, 'other': 0}],
            'listed': [], 'anyway': [], 'unsettled': [], 'distro': [],
            'unsearched': [], 'not_compared': []}, {
            'state': 'compared', 'line': 'elements',
            'elements': 5, 'builds': 2, 'changed': 3, 'skipped': [],
            'listed': [{'entry': sv, 'source': 'sv_SE', 'old': 'UTF-8',
                        'new': 'UTF-8', 'count': 3, 'codepoints': [699],
                        'via': ['sv_SE']}],
            'unsettled': [{'entry': c, 'source': 'C', 'old': 'UTF-8',
                           'new': 'UTF-8', 'why': 'bad'}]})
        step2_warnings(self.d, [('translit_unsettled', {})])

    @staticmethod
    def T(r):
        return r['step2']['transliteration']

    def test_on_two_tags(self):
        self.files()
        step1_rows(self.d, STEP1_EVERY_RUN)
        good = self.written()
        T = self.T
        self.assertEqual(T(good)['line'], 'elements')

        def at(part, i=0):
            return lambda r, **k: T(r)[part][i].update(**k)

        def line(name, **more):
            def change(r):
                for k in ('elements', 'builds', 'changed', 'unmoved'):
                    T(r).pop(k, None)
                T(r).update(line=name, **more)
            return change
        cases = [
            ("'not run' where the character set check compared",
             lambda r: r['step2'].update(transliteration={
                 'state': 'not run', 'why': 'x'})),
            ("'not reported', step2.character_sets", lambda r: r[
                'step2'].update(transliteration=rd.not_reported('x'))),
            ('with 1 charmap', lambda r: r['step2'].update(
                transliteration={'state': 'no change'})),
            ('has the keys', lambda r: T(r).update(unmoved=1)),
            ('line is', lambda r: T(r).update(line='other')),
            ('element.*of .* build', lambda r: T(r).update(builds=6)),
            ('element.*of .* build', lambda r: T(r).update(builds=4)),
            ('element.*of .* build', lambda r: T(r).update(changed=6)),
            ('its list', lambda r: T(r).update(changed=2)),
            ('its list', lambda r: T(r).update(changed=4)),
            ('builds is', lambda r: T(r).update(builds=0)),
            ('built differently with the line', line('unmoved',
                                                     unmoved=1)),
            ('unmoved is', lambda r: (T(r).update(listed=[]),
                                      line('unmoved', unmoved=4)(r))),
            ("the line 'none'", lambda r: (T(r).update(listed=[]),
                                           line('none')(r))),
            ("the line 'listed already'", lambda r: (
                T(r).update(listed=[], unsettled=[]),
                r['warnings']['step2']['items'].clear(),
                line('listed already')(r))),
            ('no line, and no build', lambda r: (
                T(r).update(listed=[], unsettled=[]),
                r['warnings']['step2']['items'].clear(),
                line('no line')(r))),
            ('skipped is not a list', lambda r: T(r).update(skipped=1)),
            # Each bound alone.
            ('element.*of .* build', lambda r: (
                at('listed')(r, count=1), T(r).update(elements=1, changed=1))),
            ('element.*of .* build', lambda r: (
                T(r).update(builds=1, changed=5), T(r)['skipped'].append(
                    {'entry': 'or_IN.UTF-8', 'source': 'or_IN',
                     'old': 'UTF-8', 'new': 'UTF-8',
                     'state': 'built differently', 'count': 2}))),
            ('left to the list, of 3 build', lambda r: (
                line('listed already')(r),
                T(r).update(listed=[], unsettled=[], skipped=[
                    {'entry': e, 'source': 'or_IN', 'old': 'UTF-8',
                     'new': 'UTF-8', 'state': 'not compared', 'why': 'w'}
                    for e in ('or_IN', 'or_IN.UTF-8', 'or_IN.GB18030',
                              'or_IN.ISO-8859-1')]),
                r['warnings']['step2']['items'].clear())),
            ('the `!!`', lambda r: (
                r['step2']['character_sets'].update(changed=[]),
                r['step2'].update(transliteration={'state': 'no change'}))),
            ('listed by nothing else', lambda r: (
                T(r).update(unsettled=[]),
                r['warnings']['step2']['items'].clear(),
                T(r)['skipped'].append(
                    {'entry': 'sv_SE.UTF-8', 'source': 'sv_SE',
                     'old': 'UTF-8', 'new': 'UTF-8', 'state': 'not compared',
                     'why': 'w'}))),
            ('its list and those left', lambda r: T(r)['skipped'].append(
                {'entry': 'or_IN.UTF-8', 'source': 'or_IN', 'old': 'UTF-8',
                 'new': 'UTF-8', 'state': 'built differently', 'count': 2})),
            ('element.*of .* build', lambda r: T(r)['skipped'].append(
                {'entry': 'or_IN.UTF-8', 'source': 'or_IN', 'old': 'UTF-8',
                 'new': 'UTF-8', 'state': 'not compared', 'why': 'w'})),
            ('built differently with the line', lambda r: (
                T(r).update(listed=[], changed=0),
                T(r)['skipped'].append(
                    {'entry': 'or_IN.UTF-8', 'source': 'or_IN',
                     'old': 'UTF-8', 'new': 'UTF-8',
                     'state': 'built differently', 'count': 3}),
                line('unmoved', unmoved=1)(r))),
            ('skipped.*count is', lambda r: T(r)['skipped'].append(
                {'entry': 'or_IN.UTF-8', 'source': 'or_IN', 'old': 'UTF-8',
                 'new': 'UTF-8', 'state': 'built differently', 'count': 0})),
            ('unsettled .*the `!!`', lambda r: at('unsettled')(
                r, old='GB18030', new='GB18030')),
            ('unsettled .*the `!!`', lambda r: at('unsettled')(r, why='x')),
            ('built from', lambda r: at('listed')(r, source='zz')),
            ('built from', lambda r: at('unsettled')(r, entry='zz.UTF-8')),
            ('not among the charmaps', lambda r: at('listed')(
                r, old='KOI8-R')),
            ('count is', lambda r: at('listed')(r, count=0)),
            ('codepoints is', lambda r: at('listed')(r, codepoints=[2, 1])),
            ('via is', lambda r: at('listed')(r, via=[])),
            ('among the names whose rules', lambda r: at('listed')(
                r, entry='or_IN.UTF-8', source='or_IN')),
            ("not in step 2's list", lambda r: at('listed')(
                r, entry='zz_ZZ.UTF-8', source='zz_ZZ')),
            ('which the character set check lists', lambda r: r['step2'][
                'character_sets']['listed'].append(
                    {'entry': 'sv_SE.UTF-8', 'source': 'sv_SE',
                     'old': 'UTF-8', 'new': 'UTF-8', 'codepoints': [65],
                     'via': ['sv_SE']})),
        ]
        controls = [
            # Some built differently in builds step 2 lists already.
            lambda r: (T(r).update(changed=5), T(r)['skipped'].append(
                {'entry': 'or_IN.UTF-8', 'source': 'or_IN', 'old': 'UTF-8',
                 'new': 'UTF-8', 'state': 'built differently', 'count': 2})),
        ]
        self.check(good, cases, controls)

    def test_on_two_machines(self):
        locales = dict(MACHINES['locales'],
                       sv_SE=['sv_SE', 'same', '', 'transliteration', 'sv_SE'])
        locales['C.utf8'] = ['C', 'same', '', 'transliteration not compared',
                             'C']
        self.files(**dict(MACHINES, locales=locales))
        # Step 11's verdicts are of the three names step 2 measured, and
        # its checks give C.utf8 a line too (step11_stored,
        # step11_checks_of): what is held here is step 2's.
        step11_files(self.d)
        step0_rows(self.d, STEP0_ODD)
        step1_rows(self.d, STEP1_EVERY_RUN)
        build_rows(self.d, [('glibc-2.28', 'a' * 40),
                            ('glibc-2.34', 'b' * 40)])
        self.addCleanup(_BUILD_ROWS.pop, self.d, None)
        warnings_rows(self.d, 11, ['tag_names_no_release', 'other_encoding',
                                   'closing'])
        good = self.written(**ON_MACHINES)
        bn = lambda r: r['step2']['rules_by_name']['locales']['by_name']
        cases = [
            ("rules by name", lambda r: bn(r)['sv_SE'].update(charmap='-')),
            ("rules by name", lambda r: bn(r)['sv_SE'].update(
                charmap='transliteration not compared')),
            ("rules by name", lambda r: bn(r)['C.utf8'].update(charmap='-')),
            # What its rows found, no more and no less.
            ('charmap is', lambda r: bn(r)['sv_SE'].update(
                charmap='changed')),
            ('charmap is', lambda r: bn(r)['C.utf8'].update(
                charmap='not compared')),
            ('built into glibc', lambda r: bn(r)['C'].update(
                charmap='transliteration not compared')),
            ('built into glibc', lambda r: bn(r)['C'].update(source='C')),
            ('built into glibc', lambda r: bn(r)['C'].update(key='C')),
            # A name compare_rules does not have goes to its file.
            ('the key', lambda r: bn(r)['C.utf8'].update(source='D')),
            ('source is', lambda r: bn(r)['sv_SE'].update(source='none')),
            ('source is', lambda r: bn(r)['sv_SE'].update(source=5)),
            # A name of a file the check lists, not marked.
            ('charmap is', lambda r: bn(r).update(zz=dict(
                self.zz('-'), source='sv_SE'))),
            # Not compared, with no row behind it and no `!!` naming it.
            ('charmap is', lambda r: bn(r).update(zz=self.zz('not compared'))),
            # Named by the `!!` of names not traced, yet not marked.
            ('charmap is', lambda r: (
                bn(r).update(zz=self.zz('-')), self.untraced(r, 'zz'))),
            # The strongest of two rows of one file: transliteration over
            # not compared (collation_keys.LISTED_STATES).
            ('charmap is', lambda r: self.two_rows(r, 'not compared')),
            # With step 2's `!!` not reported (its rules with them, held),
            # a mark with no row is still refused where it is not 'not
            # compared'.
            ('charmap is', lambda r: (
                self.unreported(r), bn(r).update(zz=self.zz('changed')))),
        ]
        controls = [
            # An alias of a file the check lists carries what it found.
            lambda r: bn(r).update(swedish=dict(bn(r)['sv_SE'],
                                                key='swedish')),
            # The key first: sv_SE's own rows, whatever its source holds.
            lambda r: bn(r)['sv_SE'].update(source='C'),
            # Each name the `!!` says was not traced is not compared, the
            # second as the first.
            lambda r: (bn(r).update(zz=self.zz('not compared'),
                                    yy=dict(self.zz('not compared'),
                                            key='yy', source='yy')),
                       self.untraced(r, 'yy', 'zz')),
            lambda r: self.two_rows(r, 'transliteration'),
            # Of C's file, a charmap not settled (Cx) and transliterations
            # not compared (C.utf8): the stronger marks both.
            self.c_unsettled,
            # or_IN's transliterations, left to step 2's list: its one row.
            self.or_in_skipped,
            # With step 2's `!!` not reported, whether a name was traced is
            # not known: its 'not compared' is not checked.
            lambda r: (self.unreported(r),
                       bn(r).update(zz=self.zz('not compared'))),
        ]
        self.check(good, cases, controls)

    @staticmethod
    def unreported(r):
        """Step 2's `!!` not reported, and its rules, their characters and
        Removed with them (held()): step 2 did not get to its notes."""
        r['warnings'].update(step2=rd.not_reported('x'))
        for part in ('rules', 'rules_characters', 'removed'):
            r['step2'][part] = rd.not_reported('x')

    @staticmethod
    def zz(charmap):
        """A name measured on a machine, built from a file of its own."""
        return {'key': 'zz', 'rules': 'same', 'why': '', 'charmap': charmap,
                'source': 'zz'}

    @staticmethod
    def untraced(r, *names):
        r['warnings']['step2']['items'].append(rd.warning_item(
            'x', 'names_untraced', {'machine': 'glibc-2.28', 'names': [
                {'name': name, 'why': 'w'} for name in names]},
            '!! names_untraced'))

    @staticmethod
    def two_rows(r, charmap):
        """sv_SE.utf8, a second build of sv_SE, whose charmap the check
        could not settle, beside sv_SE's transliteration; the name is
        marked CHARMAP."""
        r['step2']['character_sets']['unsettled'].append(
            {'entry': 'sv_SE.utf8', 'source': 'sv_SE', 'old': 'UTF-8',
             'new': 'UTF-8', 'why': 'w'})
        r['warnings']['step2']['items'].append(rd.warning_item(
            'x', 'charmap_builds_unsettled',
            {'builds': [{'build': 'sv_SE.utf8', 'charmap': 'UTF-8',
                         'why': 'w'}]}, '!! charmap_builds_unsettled'))
        r['step2']['rules_by_name']['locales']['by_name']['sv_SE.utf8'] = {
            'key': 'sv_SE', 'rules': 'same', 'why': '', 'charmap': charmap,
            'source': 'sv_SE'}

    @staticmethod
    def c_unsettled(r):
        r['step2']['character_sets']['unsettled'].append(
            {'entry': 'Cx', 'source': 'C', 'old': 'UTF-8', 'new': 'UTF-8',
             'why': 'w'})
        r['warnings']['step2']['items'].append(rd.warning_item(
            'x', 'charmap_builds_unsettled',
            {'builds': [{'build': 'Cx', 'charmap': 'UTF-8', 'why': 'w'}]},
            '!! charmap_builds_unsettled'))
        bn = r['step2']['rules_by_name']['locales']['by_name']
        bn['Cx'] = dict(bn['C.utf8'], charmap='not compared')
        bn['C.utf8']['charmap'] = 'not compared'

    @staticmethod
    def or_in_skipped(r):
        r['step2']['character_sets']['builds'] = 4
        r['step2']['transliteration']['skipped'].append(
            {'entry': 'or_IN', 'source': 'or_IN', 'old': 'UTF-8',
             'new': 'UTF-8', 'state': 'not compared', 'why': 'w'})
        r['step2']['rules_by_name']['locales']['by_name']['or_IN'] = {
            'key': 'or_IN', 'rules': 'differs', 'why': '',
            'charmap': 'transliteration not compared', 'source': 'or_IN'}

    def test_the_strongest_in_collation_keys_order(self):
        """The strongest of what the check found of a file is in
        collation_keys' order (listed_sources)."""
        import collation_keys as ck
        self.assertEqual(rd.LISTED_STATES, ck.LISTED_STATES)

    def test_where_the_check_did_not_run(self):
        step2_files(self.d, charmaps={'state': 'not run', 'why': 'no file'})
        step1_rows(self.d, STEP1_EVERY_RUN)
        step2_warnings(self.d, [('charmaps_not_run', {})])
        good = self.written()
        self.assertEqual(self.T(good), {'state': 'not run', 'why': 'no file'})
        T = self.T
        cases = [
            ('step2.character_sets', lambda r: T(r).update(why='other')),
            ('step2.character_sets', lambda r: r['step2'].update(
                transliteration={'state': 'no change'})),
            ('with no build compared', lambda r: r['warnings']['step2'][
                'items'].append(rd.warning_item(
                    'x', 'translit_unsettled',
                    {'builds': [{'build': 'a', 'charmap': 'b', 'why': 'c'}]},
                    '!! translit_unsettled'))),
        ]
        self.check(good, cases)

    def test_the_states_are_the_records(self):
        """The states, lines and keys report_data takes are those step 2
        draws (node_charmaps.charmap_drawn of charmap_facts), for every
        one it draws (each of its five lines, a build left to the list
        built differently and one not compared, nothing changed, the
        check not run for its two reasons), and, where the check compared
        nothing, step 2's own states of it (CHARMAPS_STATES)."""
        import collation_keys as ck
        import node_charmaps as nc
        P = ('UTF-8', 'UTF-8')
        TR_COMPARED = ['line', 'listed', 'skipped', 'state', 'text',
                       'unsettled']

        def drawn(r):
            return nc.charmap_drawn(nc.charmap_facts(r, nc.STEP2_WORDS, 't1',
                                                     't2'),
                                    nc.STEP2_WORDS, 't1', 't2')[1]
        a = ck.Translit('aa', 'aa.UTF-8', P, 2, {65}, ['aa'], None)
        u = ck.Translit('bb', 'bb.UTF-8', P, 0, set(), [], 'w')
        report = ck.Report(None, 3, ['UTF-8'], [P], {P: (1, 1, 0)}, [], [],
                           [], [], ck.TranslitReport(4, 2, 0, [a], 2),
                           [a, u])
        seen = set()
        for t in (ck.TranslitReport(4, 2, 0, [a], 2),
                  ck.TranslitReport(0, 0, 1, [], 0),
                  ck.TranslitReport(0, 0, 0, [], 0),
                  ck.TranslitReport(0, 0, 0, [u], 0)):
            for skipped in ([], [a, u]):
                rec = drawn(report._replace(
                    translit=t, translit_skipped=skipped))
                seen.add(rec['line'])
                self.assertEqual(
                    sorted(rec),
                    sorted(TR_COMPARED + rd.TR_LINES[rec['line']]))
                if skipped:
                    self.assertEqual(
                        [x['state'] for x in rec['skipped']],
                        list(rd.TR_SKIPPED_STATES))
        self.assertEqual(seen, set(rd.TR_LINES))
        rec = drawn(report._replace(translit=None))
        self.assertEqual(sorted(rec), ['state', 'text'])
        for r in (report._replace(not_run='w'), report._replace(builds=0)):
            got = drawn(r)
            self.assertEqual(sorted(got), ['state', 'why'])
            self.assertEqual(got['state'], 'not run')
        self.assertEqual(
            set(rd.TR_STATES),
            {'reported' if s == 'compared' else s
             for s in rd.CHARMAPS_STATES} | {'no change'})


class StepTwosCharacterSetsHangTogether(_Folder):
    """step2.character_sets (drawn from step 2's character set check in
    the run's database), each fact
    written wrong alone, refused by held() for the reason named, on two
    tags, on two machines and where the check did not run; and the
    controls that a right change is read."""

    read = StepTwosRulesHangTogether.read
    check = StepTwosRulesHangTogether.check
    reworded = staticmethod(StepTwosRulesHangTogether.reworded)

    def cs(self, **over):
        """A record of the check that compared: UTF-8 changed and
        compared, GB18030 changed and not compared; sv_SE listed, or_IN
        (whose rules differ) listed anyway, C not settled in GB18030."""
        rec = {'step': 2, 'state': 'compared', 'basis': 'SUPPORTED',
               'builds': 3, 'charmaps': ['GB18030', 'UTF-8'],
               'changed': [
                   {'old': 'UTF-8', 'new': 'UTF-8', 'state': 'compared',
                    'added': 2, 'removed': 0, 'other': 0,
                    'text': 'UTF-8: 2 characters added.'},
                   {'old': 'GB18030', 'new': 'GB18030',
                    'state': 'not compared',
                    'text': 'GB18030: could not be compared (see below).'}],
               'listed': [{'entry': 'sv_SE.UTF-8', 'source': 'sv_SE',
                           'old': 'UTF-8', 'new': 'UTF-8',
                           'codepoints': [65], 'via': ['sv_SE'],
                           'text': 'sv_SE.UTF-8 (UTF-8): 1 character, ...'}],
               'anyway': [{'entry': 'or_IN', 'source': 'or_IN',
                           'old': 'UTF-8', 'new': 'UTF-8', 'state': 'named',
                           'count': 2, 'via': ['or_IN'],
                           'text': 'or_IN (UTF-8): 2 characters, ...'}],
               'text': {'head': 'Character sets (h): 2 of the 2 ...',
                        'listed': 'Locale builds whose LC_COLLATE ...:',
                        'anyway': 'Locale builds the summary lists ...:'},
               'unsettled': [{'entry': 'C.GB18030', 'source': 'C',
                              'old': 'GB18030', 'new': 'GB18030',
                              'why': 'bad gb'}],
               'distro': [], 'unsearched': [], 'not_compared': []}
        rec.update(over)
        charmap_rows(self.d, rec, {'state': 'compared', 'line': 'none',
                                   'listed': [], 'unsettled': [],
                                   'skipped': []})
        step2_warnings(self.d, [('charmap_builds_unsettled', {})])

    @staticmethod
    def C(r):
        return r['step2']['character_sets']

    @staticmethod
    def warning(r, kind, data):
        r['warnings']['step2']['items'].append(
            rd.warning_item('x', kind, data, f'!! {kind}'))

    def test_on_two_tags(self):
        step2_files(self.d)
        step1_rows(self.d, STEP1_EVERY_RUN)
        self.cs()
        good = self.written()
        self.assertEqual(self.C(good)['state'], 'reported')
        C, warning = self.C, self.warning

        def at(part, i=0):
            return lambda r, **k: C(r)[part][i].update(**k)

        def distro(r):
            C(r)['distro'].append(
                {'entry': '-', 'source': 'sv_SE', 'old': 'UTF-8',
                 'new': 'UTF-8', 'codepoints': [66], 'via': ['sv_SE']})
        cases = [
            ("rules by name", lambda r: C(r).update(
                state='not run', why='x', not_compared=[])),
            ('has the keys', lambda r: C(r).update(extra=1)),
            ('has the keys', lambda r: C(r).pop('distro')),
            ('basis is', lambda r: C(r).update(basis='measured')),
            ('the charmaps', lambda r: C(r).update(
                charmaps=['UTF-8', 'GB18030'])),
            ('not among the charmaps', lambda r: at('changed')(
                r, old='KOI8-R', new='KOI8-R')),
            ('the pair twice', lambda r: C(r)['changed'].append(
                dict(C(r)['changed'][0]))),
            ('is no pair that changed', lambda r: at('listed')(
                r, new='GB18030')),
            ('not compared, its builds', lambda r: C(r)['changed'].__setitem__(
                0, {'old': 'UTF-8', 'new': 'UTF-8', 'state': 'not compared',
                    'text': 'x'})),
            ('not compared, its builds', lambda r: C(r)['anyway'].append(
                {'entry': 'or_IN.GB18030', 'source': 'or_IN',
                 'old': 'GB18030', 'new': 'GB18030', 'state': 'not compared',
                 'why': 'another reason', 'text': 'x'})),
            ('unsettled .*the `!!`', lambda r: at('unsettled')(r, why='x')),
            ('built from', lambda r: at('unsettled')(r, source='zz')),
            ('built from', lambda r: at('listed')(r, source='zz')),
            ('is not among the names whose rules', lambda r: at('anyway')(
                r, entry='sv_SE', source='sv_SE')),
            ('is among the names whose rules', lambda r: at('listed')(
                r, entry='or_IN', source='or_IN')),
            ("not in step 2's list", lambda r: at('listed')(
                r, entry='zz_ZZ', source='zz_ZZ')),
            (r'listed\[0\]: entry', lambda r: at('listed')(r, entry='-')),
            ('codepoints is', lambda r: at('listed')(r, codepoints=[66, 65])),
            ('count is', lambda r: at('anyway')(r, count=0)),
            ('distro .*the `!!`', distro),
            ('unsearched .*the `!!`', lambda r: C(r)['unsearched'].append(
                {'charmap': 'UTF-8', 'why': 'w'})),
            ('unsearched', lambda r: (
                C(r)['unsearched'].append({'charmap': 'KOI8-R', 'why': 'w'}),
                warning(r, 'charmap_search_not_run',
                        {'charmaps': [{'charmap': 'KOI8-R', 'why': 'w'}]}))),
            # UTF-8 was compared: the search ran for it.
            ('its pair', lambda r: (
                C(r)['unsearched'].append({'charmap': 'UTF-8', 'why': 'w'}),
                warning(r, 'charmap_search_not_run',
                        {'charmaps': [{'charmap': 'UTF-8', 'why': 'w'}]}))),
            # KOI8-R compared, its one build not compared for the same
            # reason as the search.
            ('its pair', lambda r: (
                C(r).update(charmaps=['GB18030', 'KOI8-R', 'UTF-8']),
                C(r)['changed'].append(
                    {'old': 'KOI8-R', 'new': 'KOI8-R', 'state': 'compared',
                     'added': 1, 'removed': 0, 'other': 0, 'text': 'x'}),
                C(r)['anyway'].append(
                    {'entry': 'or_IN.KOI8-R', 'source': 'or_IN',
                     'old': 'KOI8-R', 'new': 'KOI8-R',
                     'state': 'not compared', 'why': 'w', 'text': 'x'}),
                C(r)['unsearched'].append({'charmap': 'KOI8-R', 'why': 'w'}),
                warning(r, 'charmap_search_not_run',
                        {'charmaps': [{'charmap': 'KOI8-R', 'why': 'w'}]}))),
            # GB18030, for a reason its builds do not give.
            ('its pair', lambda r: (
                C(r)['unsearched'].append({'charmap': 'GB18030',
                                           'why': 'other'}),
                warning(r, 'charmap_search_not_run',
                        {'charmaps': [{'charmap': 'GB18030',
                                       'why': 'other'}]}))),
            # A distro row of a pair whose charmap changes name.
            (r'distro\[0\]: UTF-8 -> GB18030', lambda r: (
                C(r)['changed'].append(
                    {'old': 'UTF-8', 'new': 'GB18030', 'state': 'compared',
                     'added': 1, 'removed': 0, 'other': 0, 'text': 'x'}),
                C(r)['distro'].append(
                    {'entry': '-', 'source': 'sv_SE', 'old': 'UTF-8',
                     'new': 'GB18030', 'codepoints': [66],
                     'via': ['sv_SE']}),
                warning(r, 'charmap_distro_buildable',
                        {'locales': [{'source': 'sv_SE',
                                      'charmap': 'GB18030'}]}))),
            # More characters than changed in the pair.
            ('more than changed', lambda r: at('changed')(r, added=1)),
            ('more than changed', lambda r: at('anyway')(r, count=3)),
            ('not_compared .*the `!!`', lambda r: C(r)['not_compared'].append(
                'zz.UTF-8')),
            ('the `!!` of the check not run', lambda r: warning(
                r, 'charmaps_not_run', {'why': 'x'})),
            ('the `!!` of entries not compared', lambda r: (
                C(r)['not_compared'].append('zz.UTF-8'),
                warning(r, 'charmap_sources_missing',
                        {'entries': ['zz.UTF-8'], 'basis': 'measured'}))),
            # Step 2's rules by name says not run, the check's record
            # compared.
            ("rules by name", lambda r: r['step2']['rules_by_name'].update(
                charmaps={'state': 'not run', 'why': 'x'})),
            # No rules by name: the run's own answer that step 2 compared
            # something.
            ('where step 2 compared something', lambda r: (
                r['step2'].update(rules_by_name={'state': 'not reported',
                                                 'why': 'x'}),
                C(r).clear(), C(r).update(state='one commit'))),
            # GB18030, not compared, with no build and no `!!` left.
            ('not compared, its builds', lambda r: (
                C(r)['unsettled'].clear(),
                r['warnings']['step2']['items'].clear())),
        ]
        self.check(good, cases, controls=[
            # A locale a distro can build, with its `!!`.
            lambda r: (distro(r), warning(
                r, 'charmap_distro_buildable',
                {'locales': [{'source': 'sv_SE', 'charmap': 'UTF-8'}]})),
            # The search not run for GB18030, not compared, for the
            # reason its builds give.
            lambda r: (C(r)['unsearched'].append(
                {'charmap': 'GB18030', 'why': 'bad gb'}), warning(
                r, 'charmap_search_not_run',
                {'charmaps': [{'charmap': 'GB18030', 'why': 'bad gb'}]})),
            # Entries not compared, with their `!!`.
            lambda r: (C(r)['not_compared'].append('zz.UTF-8'), warning(
                r, 'charmap_sources_missing',
                {'entries': ['zz.UTF-8'], 'basis': 'SUPPORTED'})),
            # A source no SUPPORTED entry builds in the charmap, listed
            # anyway and not settled by the check.
            lambda r: C(r)['anyway'].append(
                {'entry': '-', 'source': 'or_IN', 'old': 'UTF-8',
                 'new': 'UTF-8', 'state': 'not compared', 'why': 'w'}),
        ])

    def test_on_two_machines(self):
        step2_files(self.d, **dict(MACHINES, locales={
            'C': [None, 'built in', 'built into glibc, no locale file', '-',
                  None],
            'sv_SE': ['sv_SE', 'differs', '', 'changed', 'sv_SE']}))
        step11_files(self.d)
        step0_rows(self.d, STEP0_ODD)
        step1_rows(self.d, STEP1_EVERY_RUN)
        warnings_rows(self.d, 11, ['tag_names_no_release', 'other_encoding',
                                   'closing'])
        anyway = {'entry': 'sv_SE', 'source': 'sv_SE', 'old': 'UTF-8',
                  'new': 'UTF-8', 'state': 'named', 'count': 2,
                  'via': ['sv_SE']}
        self.cs(basis='measured', changed=[
            {'old': 'UTF-8', 'new': 'UTF-8', 'state': 'compared',
             'added': 2, 'removed': 0, 'other': 0}],
                listed=[], anyway=[anyway], unsettled=[])
        step2_warnings(self.d, [])
        # sv_SE's rules differ: the rules' record names it.
        _STEP2_ROWS[self.d][0]['sv_SE'] = rule('both', 'differs',
                                               chars=[0, 1], every=True)
        good = self.written(**ON_MACHINES)
        C = self.C
        rb = lambda r: r['step2']['rules_by_name']['locales']['by_name']  # noqa: E731
        self.check(good, [
            ('basis is', lambda r: C(r).update(basis='SUPPORTED')),
            ("in step 2's rules by name", lambda r: rb(r)['sv_SE'].update(
                charmap='-')),
            ("in step 2's rules by name", lambda r: rb(r)['sv_SE'].update(
                charmap='not compared')),
            ("in step 2's rules by name", lambda r: C(r)['anyway'][0].update(
                entry='zz_ZZ')),
            # A locale a distro can build, which two machines never
            # search for.
            ('point 5', lambda r: (C(r)['distro'].append(
                {'entry': '-', 'source': 'sv_SE', 'old': 'UTF-8',
                 'new': 'UTF-8', 'codepoints': [65], 'via': ['sv_SE']}),
                self.warning(r, 'charmap_distro_buildable',
                             {'locales': [{'source': 'sv_SE',
                                           'charmap': 'UTF-8'}]}))),
        ], controls=[
            # A build listed anyway that was not settled: its file is
            # 'not compared' in step 2's rules by name, or stronger.
            lambda r: (C(r)['anyway'].__setitem__(0, dict(
                {k: v for k, v in anyway.items()
                 if k not in ('count', 'via')},
                state='not compared', why='w')),
                rb(r)['sv_SE'].update(charmap='not compared')),
        ])

    def test_where_the_check_did_not_run(self):
        step2_files(self.d, charmaps={'state': 'not run', 'why': 'no builds'})
        step1_rows(self.d, STEP1_EVERY_RUN)
        charmap_rows(self.d, {'state': 'not run', 'why': 'no builds',
                              'not_compared': ['zz.UTF-8']})
        step2_warnings(self.d, [('charmaps_not_run', {}),
                                ('charmap_sources_missing', {})])
        good = self.written()
        self.assertEqual(self.C(good), {'state': 'not run', 'why': 'no builds',
                                        'not_compared': ['zz.UTF-8']})
        self.check(good, [
            ("rules by name", lambda r: self.C(r).update(why='x')),
            ('not_compared .*the `!!`', lambda r: self.C(r).update(
                not_compared=[])),
            ('the `!!` of the check not run',
             lambda r: r['warnings']['step2']['items'].remove(next(
                 x for x in r['warnings']['step2']['items']
                 if x['kind'] == 'charmaps_not_run'))),
        ])

    def test_a_reason_that_names_a_build(self):
        """A NOT RUN whose reason names a build side by its commit (step
        2 reads a build by its commit) is drawn by the build's name
        (named_facts), as the screen prints it, and written so in the
        rules by name, and the
        two agree (false-negative-reviewer, final review of 24.3b-1)."""
        import filter_lc_collate_changes as f
        import glibc_locale_data as g
        import node_charmaps as nc
        sha, name = 'a' * 40, 'glibc-2.34-100.el9'
        why = f"{g.SUPPORTED} does not exist at {sha}"
        db = os.path.join(self.d, 'run.p.sqlite')
        rs.create(db)
        rs.write_run(db, 'o', name, os.fsencode(self.d))
        rs.write_order(db, 'forward', 'none', 'tag', 'build')
        rs.write_builds(db, [(name, sha)])
        rs.write_aliases(db, ({'swedish': 'sv_SE.ISO-8859-1'},) * 2)
        write_rules(db, {'a': rule('both')})
        rs.write_charmaps(db, f.charmap_check('not run', why))
        rs.write_rules_notes(db, [])
        rb = rd.rules_by_name(SimpleNamespace(pair='p'),
                              f.by_name_from_db(db))
        cs = nc.charmap_drawn(f.named_facts(f.charmap_check('not run', why),
                                            {sha: name}),
                              nc.STEP2_WORDS, 'o', 'n')[0]
        named = why.replace(sha, name)
        self.assertEqual((rb['charmaps']['why'], cs['why']), (named, named))
        rd._character_sets('x', {'character_sets': cs, 'rules_by_name': rb},
                           True, {'step2': {'state': 'reported',
                                            'items': [{'kind':
                                                       'charmaps_not_run',
                                                       'data': {'why':
                                                                named}}]}})

    def test_the_states_are_the_records(self):
        """The states and keys report_data takes are those step 2 draws
        (node_charmaps.charmap_drawn of charmap_facts), for every state
        it draws (a pair compared and one not, a build listed anyway with
        its characters and one not compared, the check run and not run,
        for its two reasons), and, where nothing was compared, step 2's
        own states of the check (CHARMAPS_STATES)."""
        import collation_keys as ck
        import node_charmaps as nc
        P, Q = ('UTF-8', 'UTF-8'), ('GB18030', 'GB18030')
        report = ck.Report(
            None, 2, ['GB18030', 'UTF-8'], [P, Q], {P: (1, 1, 0), Q: None},
            [], [ck.Found('aa', 'aa.UTF-8', P, {65}, ['aa'], None),
                 ck.Found('bb', 'bb.GB18030', Q, set(), [], 'w')],
            [], [], None, [])
        def drawn(r):
            return nc.charmap_drawn(nc.charmap_facts(r, nc.STEP2_WORDS, 't1',
                                                     't2'),
                                    nc.STEP2_WORDS, 't1', 't2')[0]
        rec = drawn(report)
        self.assertEqual(sorted(x['state'] for x in rec['changed']),
                         sorted(rd.CS_PAIR_STATES))
        self.assertEqual(sorted(x['state'] for x in rec['anyway']),
                         sorted(rd.CS_ANYWAY_STATES))
        self.assertEqual(sorted(rec), rd.CS_KEYS['reported'])
        self.assertIn(rec['basis'], rd.CS_BASES)
        for r in (report._replace(not_run='w'), report._replace(builds=0)):
            got = drawn(r)
            self.assertEqual(sorted(got), rd.CS_KEYS['not run'])
            self.assertEqual(got['state'], 'not run')
        self.assertEqual(
            tuple('reported' if s == 'compared' else s
                  for s in rd.CHARMAPS_STATES), rd.CS_STATES)


B8, B9 = 'glibc-2.28-251.el8_10.40', 'glibc-2.34-275.el9_8'
# The name audit.sh gives a run of B8 -> B9 (pair_of).
BPAIR = __import__('glibc_locale_data').pair_slug(B8, B9)
DETAIL = 'gpg is not installed; the signature was NOT checked'


def _items(*pairs):
    return {'state': 'reported', 'items': [
        {'kind': k, 'data': d, 'text': f'!! {k}'} for k, d in pairs]}


# A state no section of the page's data has.
NOT_YET = {'state': 'not yet reported', 'why': 'x'}


def compared_run(machines=False):
    """The parts of a report _compared reads, as a real run of 2.28 ->
    2.34 has them: on the tags, or on the two machines' files."""
    sig = ('signatures_unchecked', {'refs': [
        {'ref': 'glibc-2.28', 'status': 'no-gpg'},
        {'ref': 'glibc-2.34', 'status': 'no-gpg'}]})
    tags = [{'ref': 'glibc-2.28', 'commit': '3c03baca37fd',
             'status': 'no-gpg', 'detail': DETAIL},
            {'ref': 'glibc-2.34', 'commit': 'ae37d06c7d12',
             'status': 'no-gpg', 'detail': DETAIL}]
    version = {'state': 'differ', 'old': '2.28', 'new': '2.34'}
    if not machines:
        return {
            'pair': {'old': 'glibc-2.28', 'new': 'glibc-2.34', 'slug': PAIR},
            'run': {'route': 'tags', 'old_class': 'tag', 'new_class': 'tag',
                    'nothing_compared': 'none',
                    'machines': {'state': 'not given', 'why': 'x'}},
            'warnings': {'step0': {'state': 'not run', 'why': 'x'},
                         'step1': _items(sig, ('sides_read_as_tags', {
                             'refs': ['glibc-2.28', 'glibc-2.34'],
                             'classes': ['tag', 'tag'], 'ask': 'build'}),
                             ('code_not_compared', {'step11': False}))},
            'compared': {'state': 'reported', 'tags': tags, 'machines': [],
                         'builds': {'state': 'none'},
                         'collation_version': version,
                         'latest': {'state': 'not asked'},
                         'note': {'state': 'not run', 'why': 'x'}}}
    machine = lambda b, sha, n: {
        'build': b, 'commit': sha[:12], 'tag': b[:10], 'word': b + '.x86_64',
        'measurement_sha256': sha, 'locales': n,
        'charmaps': {'state': 'counted', 'count': 233}}
    return {
        'pair': {'old': B8, 'new': B9, 'slug': PAIR},
        'run': {'route': 'builds', 'old_class': 'build',
                'nothing_compared': 'none',
                'new_class': 'build',
                'machines': {'state': 'given', 'old': '/a', 'new': '/b'}},
        'warnings': {'step0': _items(),
                     'step1': _items(sig, ('machine_not_checked', {}),
                                     ('code_not_compared', {'step11': True}))},
        'compared': {'state': 'reported', 'tags': tags,
                     'machines': [machine(B8, 'a' * 64, 355),
                                  machine(B9, 'b' * 64, 356)],
                     'builds': {'state': 'none'},
                     'collation_version': version,
                     'latest': {'state': 'not asked'},
                     'note': {'state': 'printed', 'builds': [B8, B9],
                              'given': ['glibc-2.28', 'glibc-2.34']}}}


R8, R9 = 'glibc-2.28-251.el8_10.40', 'glibc-2.34-275.el9_8'
ROCKY = 'https://dl.rockylinux.org/'


def build_entry(b, sha, listed=True):
    """A rebuilt build as glibc_locale_data.build_entry gives it, its
    files on Rocky's mirror (its SRPM in vault 9.3's listing when not
    `listed`)."""
    import build_sources as bs
    ver, rel = b[len('glibc-'):].split('-', 1)
    n = rel.split('.el')[1][:1] if '.el' in rel else '9'
    tree = 'vault/rocky/9.3' if not listed else f'pub/rocky/{n}'
    return {'build': b, 'commit': sha[:12], 'tag': 'glibc-' + ver,
            'files': [
                {'package': 'srpm', 'listed': listed, 'sha256': sha,
                 'url': f'{ROCKY}{tree}/BaseOS/source/tree/Packages/g/'
                        f'{b}.src.rpm'},
                {'package': 'glibc-locale-source', 'listed': True,
                 'sha256': 'c' * 64,
                 'url': f'{ROCKY}{tree}/AppStream/x86_64/os/Packages/g/'
                        f'glibc-locale-source-{ver}-{rel}.x86_64.rpm'},
                {'package': 'glibc-common', 'listed': True,
                 'sha256': 'd' * 64,
                 'url': f'{ROCKY}{tree}/BaseOS/x86_64/os/Packages/g/'
                        f'glibc-common-{ver}-{rel}.x86_64.rpm'}],
            'checked': [bs.TARBALL_IS_TAG % ('glibc-' + ver),
                        f'locale sources: 356, each the sha256 '
                        f'glibc-locale-source-{ver}-{rel} records'],
            'patches': {'applied': 21, 'of': 1109},
            'charmaps_unchecked': []}


def builds_run(old=R8, new=R9, latest=None):
    """The parts of a report _compared reads, as a real run of two builds
    rebuilt from their packages has them; `latest` the sides as typed,
    each latest-elN resolved to its side."""
    sig = ('signatures_unchecked', {'refs': [
        {'ref': 'glibc-2.28', 'status': 'no-gpg'},
        {'ref': 'glibc-2.34', 'status': 'no-gpg'}]})
    tags = [{'ref': 'glibc-2.28', 'commit': '3c03baca37fd',
             'status': 'no-gpg', 'detail': DETAIL},
            {'ref': 'glibc-2.34', 'commit': 'ae37d06c7d12',
             'status': 'no-gpg', 'detail': DETAIL}]
    r = {
        'pair': {'old': old, 'new': new, 'slug': PAIR},
        'run': {'route': 'builds', 'old_class': 'build',
                'new_class': 'build', 'nothing_compared': 'none',
                'machines': {'state': 'not given', 'why': 'x'}},
        'warnings': {'step0': {'state': 'not run', 'why': 'x'},
                     'step1': _items(sig, ('build_not_checked', {
                         'metadata': True, 'unlisted': []}),
                         ('code_not_compared', {'step11': False}))},
        'compared': {'state': 'reported', 'tags': tags, 'machines': [],
                     'builds': {'state': 'rebuilt', 'entries': [
                         build_entry(old, 'a' * 64),
                         build_entry(new, 'b' * 64)]},
                     'collation_version': {'state': 'differ', 'old': '2.28',
                                           'new': '2.34'},
                     'latest': {'state': 'not asked'},
                     'note': {'state': 'not run', 'why': 'x'}}}
    if latest:
        r['compared']['latest'] = {
            'state': 'reported', 'asked': list(latest),
            'resolved': [{'name': t, 'build': b,
                          'folder': f'{ROCKY}pub/rocky/{t[-1]}',
                          'when': {'state': 'dated',
                                   'utc': '2026-11-21 06:02 UTC'}}
                         for t, b in dict(
                             (t, b) for t, b in zip(latest, (old, new))
                             if t.startswith('latest-')).items()]}
    return r


class StepTwosSentences(_Folder):
    """The sentences the page's data holds of step 2's character set check
    and of its transliterations (node_charmaps: text, and each printed
    row's text),
    against the rule held() holds them to by their state and lists
    (report_data._step2_said): each part and each row's line missing,
    empty, of another part or more than printed, refused, on both
    records (rows: the character set check's two of each printed list,
    the transliterations' one listed build) and on every state that
    keeps one; the parts a record's lists call for, read, two members of
    each list."""

    read = StepTwosRulesHangTogether.read

    def refused(self, good, cases):
        self.assertEqual(self.read(copy.deepcopy(good)), good)
        for why, change in cases:
            with self.subTest(why=why, line=change.__code__.co_firstlineno):
                r = copy.deepcopy(good)
                change(r)
                with self.assertRaisesRegex(rd.ReportError, why):
                    self.read(r)

    def test_the_character_sets(self):
        """Two pairs changed, two builds listed, two listed anyway and
        one not settled: the head and the two headings, no line that no
        build names a character, each row of the three printed lists its
        line, none on the row of the `!!`."""
        step2_files(self.d)
        step1_rows(self.d, STEP1_EVERY_RUN)
        StepTwosCharacterSetsHangTogether.cs(
            self, listed=[
                {'entry': x + '.UTF-8', 'source': x, 'old': 'UTF-8',
                 'new': 'UTF-8', 'codepoints': [65], 'via': [x]}
                for x in ('sv_SE', 'de_DE')],
            anyway=[{'entry': x, 'source': x, 'old': 'UTF-8',
                     'new': 'UTF-8', 'state': 'named', 'count': 2,
                     'via': [x]} for x in ('or_IN', 'ta_IN')])
        _STEP2_ROWS[self.d][0]['ta_IN'] = rule('both', 'differs',
                                               chars=[0, 1], every=True)
        good = self.written()
        C = StepTwosCharacterSetsHangTogether.C
        self.assertEqual(sorted(C(good)['text']),
                         ['anyway', 'head', 'listed'])
        said = "which is not the sentences"

        def text(**k):
            def change(r):
                t = C(r)['text']
                t.update(k)
                for x in [x for x, v in k.items() if v is None]:
                    del t[x]
            return change

        def row(part, i, v):
            def change(r):
                if v is None:
                    del C(r)[part][i]['text']
                else:
                    C(r)[part][i]['text'] = v
            return change
        self.refused(good, [
            (said, text(head=None)),
            (said, text(listed=None)),
            (said, text(anyway=None)),
            (said, text(none_named="No build's LC_COLLATE names one of "
                                   "those characters.")),
            (said, text(more='x')),
            (said, text(head='')),
            (said, text(anyway=5)),
            (said, lambda r: C(r).update(text=C(r)['text']['head'])),
            ('text is', lambda r: C(r).update(text=None)),
            ('has the keys', row('changed', 0, None)),
            (r'changed\[1\]\.text is', row('changed', 1, '')),
            ('has the keys', row('listed', 0, None)),
            (r'listed\[1\]\.text is', row('listed', 1, ['x'])),
            (r'anyway\[0\]\.text is', row('anyway', 0, '')),
            ('has the keys', row('anyway', 1, None)),
            ('has the keys', lambda r: C(r)['unsettled'][0].update(
                text='C.GB18030 (GB18030): bad gb')),
            ('has the keys', lambda r: C(r).pop('text')),
        ])

    def test_the_parts_a_record_calls_for(self):
        """Every part the rule calls for, from the record's own lists:
        each list of the character set check alone, none, and two pairs
        with none of the four lists (the line that no build names one of
        the characters); each line of the transliterations with and
        without its list and those left to the list. Each record worded
        by step 2 is read, and refused with one part more or one less."""
        import node_charmaps as nc
        cs = {'state': 'reported', 'basis': 'SUPPORTED', 'builds': 3,
              'charmaps': ['GB18030', 'UTF-8'], 'changed': [
                  {'old': 'UTF-8', 'new': 'UTF-8', 'state': 'compared',
                   'added': 2, 'removed': 0, 'other': 0},
                  {'old': 'GB18030', 'new': 'GB18030', 'state': 'compared',
                   'added': 1, 'removed': 0, 'other': 0}],
              'listed': [], 'anyway': [], 'unsettled': [], 'distro': [],
              'unsearched': [], 'not_compared': []}
        b = {'entry': 'sv_SE.UTF-8', 'source': 'sv_SE', 'old': 'UTF-8',
             'new': 'UTF-8'}
        members = {'listed': dict(b, codepoints=[65], via=['sv_SE']),
                   'anyway': dict(b, state='named', count=1, via=['sv_SE']),
                   'unsettled': dict(b, why='w'),
                   'distro': dict(b, entry='-', codepoints=[65],
                                  via=['sv_SE'])}
        records = [dict(cs), dict(cs, changed=[])]
        records += [dict(cs, **{k: [v, dict(v, source='de_DE')]})
                    for k, v in members.items()]
        tr = {'state': 'reported', 'listed': [], 'unsettled': [],
              'skipped': []}
        t = dict(b, count=1, codepoints=[65], via=['sv_SE'])
        s1 = dict(b, state='built differently', count=1)
        lines = {'elements': {'elements': 2, 'builds': 1, 'changed': 1},
                 'unmoved': {'unmoved': 2}, 'none': {},
                 'listed already': {}, 'no line': {}}
        for line, more in lines.items():
            for listed, skipped in (([], []), ([], [s1, dict(s1, entry='y')]),
                                    ([t, dict(t, entry='x')],
                                     [s1, dict(s1, entry='y')])):
                if line in ('none', 'listed already', 'no line') and listed:
                    continue
                records.append(dict(tr, line=line, listed=listed,
                                    skipped=skipped, **more))
        records.append({'state': 'no change'})
        for rec in records:
            kind = 'character_sets' if 'charmaps' in rec else \
                'transliteration'
            s2 = {'character_sets': {'state': 'not run'},
                  'transliteration': {'state': 'not run'}}
            s2[kind] = worded(rec)
            with self.subTest(rec=rec):
                rd._step2_said('step2', s2)
                said = s2[kind]['text']
                if kind == 'character_sets':
                    want = ['head'] + ['listed'] * bool(rec['listed']) + \
                        ['anyway'] * bool(rec['anyway']) + \
                        ['none_named'] * bool(rec['changed'] and not any(
                            rec[k] for k in members))
                else:
                    want = ['line'] * (rec.get('line') != 'no line') + \
                        ['listed'] * bool(rec.get('listed')) + \
                        ['more'] * bool(rec.get('skipped') and rec['line']
                                        in ('elements', 'unmoved',
                                            'no line'))
                self.assertEqual(sorted(said), sorted(want))
                for part in ('head', 'line', 'listed', 'anyway', 'more',
                             'none_named'):
                    bad = copy.deepcopy(s2)
                    if part in said:
                        del bad[kind]['text'][part]
                    else:
                        bad[kind]['text'][part] = 'x'
                    with self.assertRaisesRegex(rd.ReportError,
                                                'not the sentences'):
                        rd._step2_said('step2', bad)
        self.assertTrue(callable(nc._translit_said))

    def test_the_characters_file_by_its_name(self):
        """step11.characters names the file step 11 wrote: another name,
        or none, refused."""
        step2_files(self.d, **MACHINES)
        step11_files(self.d)
        self.addCleanup(_STEP0_ROWS.pop, self.d, None)
        step0_rows(self.d, STEP0_ODD)
        step1_rows(self.d, STEP1_EVERY_RUN)
        warnings_rows(self.d, 11, ['tag_names_no_release', 'other_encoding',
                                   'closing'])
        good = self.written(**ON_MACHINES)
        self.assertEqual(good['step11']['characters']['file'],
                         f'measured_order_characters.{PAIR}.tsv')
        self.refused(good, [
            ('file is', lambda r: r['step11']['characters'].update(
                file=f'measured_order_characters.{PAIR}.1.tsv')),
            ('has the keys', lambda r: r['step11']['characters'].pop(
                'file')),
        ])

    def test_the_transliterations_rows(self):
        """The transliterations' list (one build listed, one not
        compared): its row's line missing, empty, not a sentence, and the
        row of the `!!` with one, refused."""
        StepTwosTransliterationHangsTogether.files(self)
        step1_rows(self.d, STEP1_EVERY_RUN)
        good = self.written()
        T = StepTwosTransliterationHangsTogether.T
        self.assertEqual(sorted(T(good)['text']), ['line', 'listed'])
        self.assertTrue(T(good)['listed'][0]['text'])
        self.refused(good, [
            ('has the keys', lambda r: T(r)['listed'][0].pop('text')),
            (r'listed\[0\]\.text is', lambda r: T(r)['listed'][0].update(
                text='')),
            (r'listed\[0\]\.text is', lambda r: T(r)['listed'][0].update(
                text=['x'])),
            ('has the keys', lambda r: T(r)['unsettled'][0].update(
                text='C.UTF-8 (UTF-8): bad')),
        ])

    def test_where_nothing_was_compared(self):
        """One commit: the character set check keeps its one line, the
        transliterations none; the line missing, empty, or another part,
        and a transliteration that keeps one, refused."""
        nothing_files(self.d)
        step1_rows(self.d, STEP1_EVERY_RUN)
        good = self.written(order_words='forward commit tag tag tags')
        C = lambda r: r['step2']['character_sets']  # noqa: E731
        T = lambda r: r['step2']['transliteration']  # noqa: E731
        self.assertEqual(sorted(C(good)['text']), ['line'])
        self.assertNotIn('text', T(good))
        said = 'which is not the sentences'
        self.refused(good, [
            ('has the keys', lambda r: C(r).pop('text')),
            (said, lambda r: C(r).update(text={})),
            (said, lambda r: C(r).update(text={'head': 'x'})),
            (said, lambda r: C(r).update(text={'line': ''})),
            (said, lambda r: C(r)['text'].update(more='x')),
            ('step2.transliteration is', lambda r: T(r).update(
                text={'line': 'x'})),
        ])
        # The other two states that compare nothing keep it the same way.
        for state, why in (('one tree', None), ('not read', ['w', 'v'])):
            r = copy.deepcopy(good)
            r['step2']['rules_by_name']['charmaps'] = dict(
                {'state': state}, **({'why': why} if why else {}))
            C(r)['state'] = T(r)['state'] = state
            if why:
                C(r)['why'] = T(r)['why'] = why
            with self.subTest(state=state):
                self.assertEqual(self.read(copy.deepcopy(r)), r)
                C(r)['text'] = {'line': 'x', 'listed': 'y'}
                with self.assertRaisesRegex(rd.ReportError, said):
                    self.read(r)


class WhatWasComparedHangsTogether(unittest.TestCase):
    """compared in held(): the facts report_data._compared ties to others
    of the same run, a case for each tie that refuses one wrong value, and
    the forms of a real run no run of the suite prints."""

    def ok(self, r):
        rd._compared(r)

    def refused(self, r, message):
        with self.assertRaisesRegex(rd.ReportError, message):
            rd._compared(r)

    def test_a_real_run_of_each_kind(self):
        for machines in (False, True):
            with self.subTest(machines=machines):
                self.ok(compared_run(machines))

    def test_forms_no_run_of_the_suite_prints(self):
        """A good signature (gpg and the key there), a glibc version not
        read, two machines on one build, glibc of 32 and 64 bits on one
        machine, both sides given as their builds."""
        r = compared_run()
        r['compared']['tags'][0]['status'] = 'good'
        r['warnings']['step1']['items'][0]['data']['refs'].pop(0)
        self.ok(r)
        r = compared_run()
        r['compared']['tags'][1]['status'] = 'good'
        r['compared']['tags'][0]['status'] = 'good'
        del r['warnings']['step1']['items'][0]
        self.ok(r)
        r = compared_run()
        r['compared']['collation_version'] = {'state': 'unknown',
                                              'sides': ['glibc-2.28']}
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_unknown',
             'data': {'sides': ['glibc-2.28']}, 'text': '!! x'})
        self.ok(r)
        r = compared_run(True)
        r['pair']['new'] = B8
        r['compared']['machines'][1] = dict(r['compared']['machines'][0])
        r['compared']['tags'].pop()
        r['warnings']['step1']['items'][0]['data']['refs'].pop()
        r['compared']['collation_version'] = {'state': 'same',
                                              'version': '2.28'}
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_same',
             'data': {'version': '2.28'}, 'text': '!! x'})
        r['compared']['note']['builds'] = [B8, B8]
        r['compared']['note']['given'] = ['glibc-2.28', 'glibc-2.28']
        self.ok(r)
        r = compared_run(True)
        r['compared']['machines'][1]['word'] = (B9 + '.x86_64 ' + B9
                                                + '.i686')
        self.ok(r)
        r = compared_run(True)
        r['compared']['note'] = {'state': 'not printed'}
        self.ok(r)

    def test_the_tags(self):
        def tags(f):
            r = compared_run()
            f(r['compared']['tags'])
            return r
        self.refused(tags(lambda t: t[0].update(ref='glibc-2.29')),
                     "not the sides'")
        self.refused(tags(lambda t: t.reverse()), "not the sides'")
        self.refused(tags(lambda t: t.pop()), "not the sides'")
        self.refused(tags(lambda t: t.append(dict(t[0]))), "not the sides'")
        self.refused(tags(lambda t: t[0].update(commit='3c03baca37f')),
                     r'compared\.tags\[0\] is')
        self.refused(tags(lambda t: t[0].update(status='bad')),
                     r'tags\[0\]\.status')
        self.refused(tags(lambda t: t[0].update(x=1)), 'has the keys')
        # A build side is read on its version's tag.
        r = compared_run(True)
        r['compared']['tags'][0]['ref'] = 'glibc-2.29'
        self.refused(r, "not the sides'")

    def test_the_signatures_not_checked_are_the_warnings(self):
        for status in ('good', 'no-key'):
            with self.subTest(status=status):
                r = compared_run()
                r['compared']['tags'][0]['status'] = status
                self.refused(r, 'the `!!` of signatures')
        # The `!!` is one block for every tag.
        r = compared_run()
        items = r['warnings']['step1']['items']
        items.insert(1, dict(items[0]))
        self.refused(r, 'the `!!` of signatures')

    def test_the_machines(self):
        def machines(f):
            r = compared_run(True)
            f(r['compared']['machines'])
            return r
        self.refused(machines(lambda m: m.__setitem__(0, dict(m[1]))),
                     'are not the build sides')
        self.refused(machines(lambda m: m[0].update(
            build='glibc-2.39-1.el10', tag='glibc-2.39',
            word='glibc-2.39-1.el10.x86_64')), 'are not the build sides')
        self.refused(machines(lambda m: m[0].update(tag='glibc-2.29')),
                     'is not that of')
        self.refused(machines(lambda m: m[0].update(word=B9 + '.x86_64')),
                     'word')
        self.refused(machines(lambda m: m[1].update(
            word=B9 + '.x86_64 glibc-2.34-283.el9_8.i686')), 'word')
        self.refused(machines(lambda m: m[0].update(word='glibc')), 'word')
        self.refused(machines(lambda m: m.pop()), 'are not the build sides')
        self.refused(machines(lambda m: m.reverse()),
                     'are not the build sides')
        self.refused(machines(lambda m: m.clear()),
                     'what no step reads of a machine')
        self.refused(machines(lambda m: m[0].update(
            measurement_sha256='x')), r'machines\[0\] is')
        self.refused(machines(lambda m: m[0].update(locales='355')),
                     r'machines\[0\] is')
        self.refused(machines(lambda m: m[0].update(
            charmaps={'state': 'none'})), 'charmaps has the keys')
        self.refused(machines(lambda m: m[0]['charmaps'].update(
            count='233')), 'charmaps is')
        self.refused(machines(lambda m: m[0].update(
            charmaps={'state': 'none', 'why': ['x']})), 'charmaps is')
        r = compared_run(True)
        r['warnings']['step1']['items'].append(
            {'kind': 'machine_entries_skipped',
             'data': {'machine': 'glibc-2.39-1.el10',
                      'entries': [{'entry': 'x', 'why': 'y'}]},
             'text': '!! x'})
        self.refused(r, 'entries skipped')
        # A build side that is neither a machine nor a rebuilt build.
        r = compared_run(True)
        r['compared']['machines'] = []
        r['warnings']['step1']['items'].pop(1)
        self.refused(r, 'neither machines nor rebuilt builds')

    def test_the_builds(self):
        self.ok(builds_run())

        def builds(f):
            r = builds_run()
            f(r['compared']['builds']['entries'])
            return r
        self.refused(builds(lambda e: e.reverse()), 'are not the build sides')
        self.refused(builds(lambda e: e.pop()), 'are not the build sides')
        self.refused(builds(lambda e: e.append(dict(e[0]))),
                     'are not the build sides')
        self.refused(builds(lambda e: e.clear()), 'compared.builds is')
        self.refused(builds(lambda e: e[0].update(tag='glibc-2.29')),
                     'is not that of')
        self.refused(builds(lambda e: e[1]['checked'].__setitem__(
            0, 'the SRPM\'s tarball is glibc-2.28 in localedata/ and '
               'locale/')), 'the tarball')
        self.refused(builds(lambda e: e[0]['checked'].clear()), 'is')
        self.refused(builds(lambda e: e[0].update(commit='4ad85b6ccbe')),
                     r'entries\[0\] is')
        self.refused(builds(lambda e: e[0]['patches'].update(applied=1110,
                                                             of=1109)),
                     'patches is')
        self.refused(builds(lambda e: e[0]['patches'].update(of=None)),
                     'patches is')
        self.refused(builds(lambda e: e[0]['files'].reverse()), 'files are')
        self.refused(builds(lambda e: e[0]['files'].pop()), 'files are')
        self.refused(builds(lambda e: e[0]['files'][0].update(sha256='x')),
                     r'files\[0\] is')
        self.refused(builds(lambda e: e[0]['files'][1].update(listed=False)),
                     r'files\[1\] is')
        self.refused(builds(lambda e: e[0]['files'][0].update(listed='no')),
                     r'files\[0\] is')
        self.refused(builds(lambda e: e[0]['files'][0].update(x=1)),
                     'has the keys')
        # What is not checked for builds, as its `!!` says it.
        r = builds_run()
        for e in r['compared']['builds']['entries']:
            e['files'] = []
        self.refused(r, 'what is not checked for builds')
        r = builds_run()
        r['compared']['builds']['entries'][1]['files'][0]['listed'] = False
        self.refused(r, 'what is not checked for builds')
        r = builds_run()
        r['warnings']['step1']['items'][1]['data']['unlisted'].append(
            {'build': R9, 'folder': ROCKY + 'vault/rocky/9.3'})
        self.refused(r, 'what is not checked for builds')
        r = builds_run(new='glibc-2.34-83.el9.12')
        r['compared']['builds']['entries'][1] = build_entry(
            'glibc-2.34-83.el9.12', 'b' * 64, listed=False)
        r['warnings']['step1']['items'][1]['data']['unlisted'].append(
            {'build': 'glibc-2.34-83.el9.12',
             'folder': ROCKY + 'vault/rocky/9.2'})
        self.refused(r, 'what is not checked for builds')
        r = builds_run()
        r['warnings']['step1']['items'].pop(1)
        self.refused(r, 'what is not checked for builds')
        r = builds_run()
        items = r['warnings']['step1']['items']
        items.insert(1, dict(items[1]))
        self.refused(r, 'what is not checked for builds')
        # The `!!` of charmaps not checked are the builds', in order.
        U = {'package': 'glibc-locale-source-2.34-275.el9_8',
             'why': 'no zstd reader'}

        def charmaps(warned, unchecked):
            r = builds_run()
            r['warnings']['step1']['items'] += [
                {'kind': 'build_charmaps_unchecked',
                 'data': dict(U, build=x), 'text': '!! x'} for x in warned]
            for i in unchecked:
                r['compared']['builds']['entries'][i][
                    'charmaps_unchecked'].append(dict(U))
            return r
        self.ok(charmaps([R9], [1]))
        self.ok(charmaps([R8, R9], [0, 1]))
        for warned, unchecked in (([R9], []), ([], [1]), ([R8], [1]),
                                  ([R9, R8], [0, 1]), ([R9, R9], [1]),
                                  (['glibc-2.39-1.el10'], [1])):
            with self.subTest(warned=warned, unchecked=unchecked):
                self.refused(charmaps(warned, unchecked),
                             'charmaps not checked')
        r = charmaps([R9], [1])
        r['compared']['builds']['entries'][1]['charmaps_unchecked'][0][
            'why'] = 'x'
        self.refused(r, 'charmaps not checked')
        r = charmaps([R9], [1])
        r['compared']['builds']['entries'][1]['charmaps_unchecked'][0][
            'x'] = 1
        self.refused(r, 'charmaps_unchecked is')
        r = compared_run()
        r['compared']['builds'] = {'state': 'rebuilt', 'entries': []}
        self.refused(r, 'compared.builds is')
        r = compared_run(True)
        r['compared']['builds'] = builds_run(B8, B9)['compared']['builds']
        r['warnings']['step1']['items'].append(
            {'kind': 'build_not_checked',
             'data': {'metadata': True, 'unlisted': []}, 'text': '!! x'})
        self.refused(r, 'are not the build sides')

    def test_builds_no_run_of_the_suite_prints(self):
        """A build whose SRPM no metadata lists (vault 9.3), its folder in
        the `!!`; one build as both sides, its charmaps not checked on
        each (an el9 build with no zstd reader, a `!!` a side); a Side
        made with no file fetched."""
        v = 'glibc-2.34-83.el9.12'
        r = builds_run(new=v)
        r['compared']['builds']['entries'][1] = build_entry(v, 'b' * 64,
                                                            listed=False)
        r['warnings']['step1']['items'][1]['data']['unlisted'] = [
            {'build': v, 'folder': ROCKY + 'vault/rocky/9.3'}]
        self.ok(r)
        r = builds_run(new=R8)
        r['compared']['builds']['entries'][1] = build_entry(R8, 'a' * 64)
        r['compared']['tags'].pop()
        r['warnings']['step1']['items'][0]['data']['refs'].pop()
        r['compared']['collation_version'] = {'state': 'same',
                                              'version': '2.28'}
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_same', 'data': {'version': '2.28'},
             'text': '!! x'})
        for e in r['compared']['builds']['entries']:
            e['charmaps_unchecked'] = [{'package': 'p', 'why': 'w'}]
        r['warnings']['step1']['items'] += [
            {'kind': 'build_charmaps_unchecked',
             'data': {'build': R8, 'package': 'p', 'why': 'w'},
             'text': '!! x'}] * 2
        self.ok(r)
        r = builds_run()
        for e in r['compared']['builds']['entries']:
            e['files'] = []
        r['warnings']['step1']['items'][1]['data']['metadata'] = False
        self.ok(r)

    def test_latest(self):
        """Each latest-elN typed, once, resolved to its side's build; the
        date as latest_entry writes it from the metadata's timestamp."""
        import glibc_locale_data as g
        when = g.latest_entry('latest-el9', R9, ROCKY + 'pub/rocky/9',
                              '1762000000')['when']
        self.assertEqual(when['state'], 'dated')
        self.assertTrue(rd.LATEST_WHEN.fullmatch(when['utc']), when)
        for typed in (('latest-el8', 'latest-el9'), (R8, 'latest-el9'),
                      ('latest-el8', R9), (R8 + '.x86_64', 'latest-el9')):
            with self.subTest(typed=typed):
                self.ok(builds_run(latest=typed))
        r = builds_run(new=R8, latest=('latest-el8', 'latest-el8'))
        r['compared']['builds']['entries'][1] = build_entry(R8, 'a' * 64)
        r['compared']['tags'].pop()
        r['warnings']['step1']['items'][0]['data']['refs'].pop()
        r['compared']['collation_version'] = {'state': 'same',
                                              'version': '2.28'}
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_same', 'data': {'version': '2.28'},
             'text': '!! x'})
        self.assertEqual(len(r['compared']['latest']['resolved']), 1)
        self.ok(r)
        r = builds_run(latest=('latest-el8', 'latest-el9'))
        r['compared']['latest']['resolved'][0]['when'] = {'state': 'no date'}
        self.ok(r)
        # One N typed two ways: one entry, named as first typed.
        r = builds_run(new=R8, latest=('latest-el8', 'latest-el08'))
        r['compared']['builds']['entries'][1] = build_entry(R8, 'a' * 64)
        r['compared']['tags'].pop()
        r['warnings']['step1']['items'][0]['data']['refs'].pop()
        r['compared']['collation_version'] = {'state': 'same',
                                              'version': '2.28'}
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_same', 'data': {'version': '2.28'},
             'text': '!! x'})
        r['compared']['latest']['resolved'].pop()
        self.ok(r)
        r['compared']['latest']['resolved'][0]['name'] = 'latest-el08'
        self.refused(r, 'the sides typed')

        def latest(f, typed=('latest-el8', 'latest-el9')):
            r = builds_run(latest=typed)
            f(r['compared']['latest'])
            return r
        self.refused(latest(lambda x: x['resolved'].reverse()),
                     'the sides typed')
        self.refused(latest(lambda x: x['resolved'].pop()), 'the sides typed')
        self.refused(latest(lambda x: x['resolved'][1].update(
            build='glibc-2.34-283.el9_8')), 'the sides typed')
        self.refused(latest(lambda x: x['resolved'][1].update(
            folder=ROCKY + 'pub/rocky/8')), r'resolved\[1\] is')
        self.refused(latest(lambda x: x['resolved'][1].update(
            name='latest-el10')), r'resolved\[1\] is')
        self.refused(latest(lambda x: x['resolved'][0]['when'].update(
            utc='2026-11-21')), 'when is')
        self.refused(latest(lambda x: x.update(asked=['latest-el8'])),
                     'asked is')
        self.refused(latest(lambda x: x.update(asked=[R8, R9])),
                     'no side typed')
        self.refused(latest(lambda x: x.update(asked=['glibc-2.28', R9]),
                            typed=(R8, 'latest-el9')), 'typed, the side')
        self.refused(latest(lambda x: x.update(asked=[
            'glibc-2.28-251.el8_10.41.x86_64', R9]),
            typed=(R8, 'latest-el9')), 'typed, the side')
        self.refused(latest(lambda x: x.update(state='not asked')),
                     'has the keys')
        # One N typed for two builds of that RHEL.
        r8b = 'glibc-2.28-251.el8_10.41'
        r = builds_run(new=r8b, latest=('latest-el8', 'latest-el8'))
        r['compared']['builds']['entries'][1] = build_entry(r8b, 'b' * 64)
        r['compared']['tags'].pop()
        r['warnings']['step1']['items'][0]['data']['refs'].pop()
        r['compared']['collation_version'] = {'state': 'same',
                                              'version': '2.28'}
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_same', 'data': {'version': '2.28'},
             'text': '!! x'})
        r['compared']['latest']['resolved'] = [
            dict(r['compared']['latest']['resolved'][0], build=R8)]
        self.refused(r, "'latest-el8' is")
        # A latest-elN whose build is of another RHEL than N.
        r = builds_run(latest=(R8, 'latest-el8'))
        r['compared']['latest']['resolved'][0].update(
            folder=ROCKY + 'pub/rocky/8')
        self.refused(r, r'resolved\[0\] is')
        # A latest-elN resolved to a side no rebuilt build is (a machine's).
        r = compared_run(True)
        r['compared']['latest'] = {
            'state': 'reported', 'asked': ['latest-el8', B9],
            'resolved': [{'name': 'latest-el8', 'build': B8,
                          'folder': ROCKY + 'pub/rocky/8',
                          'when': {'state': 'no date'}}]}
        self.refused(r, 'not rebuilt')

    def test_the_glibc_versions(self):
        def version(v, *warned):
            r = compared_run(True)
            r['compared']['collation_version'] = v
            r['warnings']['step1']['items'] += [
                {'kind': k, 'data': d, 'text': '!! x'} for k, d in warned]
            return r
        self.refused(version({'state': 'differ', 'old': '2.29',
                              'new': '2.34'}), 'the build')
        self.refused(version({'state': 'differ', 'old': '2.34',
                              'new': '2.34'}), 'collation_version is')
        r = compared_run()
        r['compared']['collation_version']['old'] = 2.28
        self.refused(r, 'collation_version is')
        self.refused(version({'state': 'same', 'version': '2.34'},
                             ('collation_version_same', {'version': '2.34'})),
                     'the build')
        r = compared_run()
        r['compared']['collation_version'] = {'state': 'same',
                                              'version': '2.34'}
        self.refused(r, 'its `!!`')
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_same', 'data': {'version': '2.28'},
             'text': '!! x'})
        self.refused(r, 'its `!!`')
        r = compared_run()
        r['compared']['collation_version'] = {'state': 'unknown',
                                              'sides': ['x']}
        self.refused(r, 'its `!!`')
        r = compared_run()
        r['warnings']['step1']['items'].append(
            {'kind': 'collation_version_same', 'data': {'version': '2.34'},
             'text': '!! x'})
        self.refused(r, 'its `!!`')

    def test_step_0s_note(self):
        def note(n, machines=True):
            r = compared_run(machines)
            r['compared']['note'] = n
            return r
        self.refused(note({'state': 'not run', 'why': 'x'}), 'machines')
        self.refused(note({'state': 'printed', 'builds': [B8, B9],
                           'given': ['glibc-2.28', 'glibc-2.34']}, False),
                     'machines')
        self.refused(note({'state': 'fallback'}),
                     'machines that read their tags')
        # A note of builds on a run whose sides are tags, where step 0's
        # `!!` (which a fallback writes) is not there to say why.
        r = compared_run()
        r['run']['machines'] = {'state': 'given', 'old': '/a', 'new': '/b'}
        r['warnings']['step0'] = {'state': 'not reported', 'why': 'x'}
        r['compared']['note'] = {'state': 'not printed'}
        self.refused(r, 'on sides')
        self.refused(note({'state': 'printed', 'builds': [B9, B8],
                           'given': ['glibc-2.28', 'glibc-2.34']}),
                     'note is')
        self.refused(note({'state': 'printed', 'builds': [B8, B9],
                           'given': ['glibc-2.34', 'glibc-2.28']}),
                     'note is')
        self.refused(note({'state': 'printed', 'builds': [B8, B9],
                           'given': [B8, B9]}), 'note is')
        r = compared_run(True)
        r['warnings']['step0'] = _items(('machine_falls_back_to_tags', {
            'unread': [{'side': 'old', 'build': B8, 'why': 'w'}],
            'tags': ['glibc-2.28', 'glibc-2.34']}))
        self.refused(r, 'machines that read their tags')


class WhatWasComparedAgainstTheText(unittest.TestCase):
    """_harness.compared_held on a run's text and data made here, with
    the machines' files given, for two notes no audit.sh run of the suite
    meets: 'not printed' (both sides typed as their builds), held; and
    'not reported', refused."""

    def text(self, r):
        import glibc_locale_data as g
        c, rule = r['compared'], '=' * 64
        return '\n'.join(
            ['', rule, '== WHAT WAS COMPARED', rule,
             "Machines' files, as given:", '  old  /a', '  new  /b']
            + g.tag_provenance_lines(c['tags'])
            + g.machine_provenance_lines(c['machines'])
            + g.collation_version_lines(c['collation_version'])
            + ['', rule, '== STEP 2  x', rule, ''])

    def test_the_note_not_printed_and_not_reported(self):
        r = compared_run(True)
        r['compared']['note'] = {'state': 'not printed'}
        _harness.compared_held(self.text(r), r, 'x')
        r['compared']['note'] = {'state': 'not reported', 'why': 'x'}
        with self.assertRaisesRegex(AssertionError, "step 0's note"):
            _harness.compared_held(self.text(r), r, 'x')


class BuildsAgainstTheText(unittest.TestCase):
    """_harness.compared_held on a run of two builds made here, for
    latest-elN whose metadata gives no date, which no audit.sh run of the
    suite prints: held, and lines above the block the data does not give,
    refused; and the words the block prints for it and for a SRPM no
    metadata lists (vault 9.3)."""

    def text(self, r, before=None):
        import glibc_locale_data as g
        c, rule = r['compared'], '=' * 64
        if before is None:
            before = [x for e in c['latest'].get('resolved') or ()
                      for x in g.latest_lines(e)]
        return '\n'.join(
            before + ['', rule, '== WHAT WAS COMPARED', rule]
            + g.tag_provenance_lines(c['tags'])
            + g.build_provenance_lines(c['builds']['entries'])
            + g.collation_version_lines(c['collation_version'])
            + ['', rule, '== STEP 2  x', rule, ''])

    def test_held_and_refused(self):
        v = 'glibc-2.34-83.el9.12'
        r = builds_run(new=v, latest=('latest-el8', v))
        r['compared']['builds']['entries'][1] = build_entry(v, 'b' * 64,
                                                            listed=False)
        r['compared']['latest']['resolved'][0]['when'] = {'state': 'no date'}
        text = self.text(r)
        self.assertIn('no metadata gives this sha256', _harness.flat(text))
        self.assertIn('gives no date this reads', _harness.flat(text))
        _harness.compared_held(text, r, 'x')
        for before in ([], ['latest-el8 is x']):
            with self.subTest(before=before):
                with self.assertRaisesRegex(AssertionError, 'before'):
                    _harness.compared_held(self.text(r, before), r, 'x')


class WhatWasComparedRead(_Folder):
    """compared as the files of a run give it: what the sides, and step 11 of
    each machine's measurement, wrote into the run's database, step 0's note
    drawn from what step 0 wrote there on the machines' files, and each
    machine's measurement against the file the run laid out."""

    def a(self):
        return args(self.d, old=B8, new=B9, **ON_MACHINES)

    def pair(self, old, new):
        """PAIR named for OLD -> NEW until the test ends (pair_of)."""
        p = pair_of(old, new)
        p.start()
        self.addCleanup(p.stop)

    def files(self, sha_old=None):
        import hashlib
        self.pair(B8, B9)
        step2_files(self.d)
        run = compared_run(True)
        for side, m in zip(('old', 'new'), run['compared']['machines']):
            data = f'measurement of {side}'.encode()
            os.makedirs(os.path.join(self.d, 'laid', side), exist_ok=True)
            write(self.d, f'laid/{side}/locale_order.out', data.decode())
            m['measurement_sha256'] = hashlib.sha256(data).hexdigest()
        if sha_old:
            run['compared']['machines'][0]['measurement_sha256'] = sha_old
        note = run['compared']['note']
        self.addCleanup(_STEP0_ROWS.pop, self.d, None)
        step0_rows(self.d, [(g_, b, None) for g_, b in zip(note['given'],
                                                         note['builds'])])
        compared_stored(self.a(), run['compared'])
        return run

    def section(self):
        with mock.patch.dict(os.environ, {
                rs.MACHINES_ENV: os.path.join(self.d, 'laid')}):
            return rd.compared_section(self.a())

    def test_the_record_and_the_note(self):
        run = self.files()
        got = self.section()
        self.assertEqual(got, run['compared'])

    def test_a_measurement_that_is_not_the_files(self):
        self.files(sha_old='c' * 64)
        with self.assertRaisesRegex(rd.ReportError, 'measurement'):
            self.section()

    def test_the_machines_are_one_of_each_side(self):
        """Each measurement is held to its side's file by its place: machines
        in another order, or one alone, are refused first."""
        import glibc_locale_data as g
        self.files()
        record = g.compared_record(os.path.join(
            self.d, f'run.{self.a().pair}.sqlite'))
        two = record['machines']
        for machines in (two[::-1], two[:1], [two[0]] * 2):
            with self.subTest(n=len(machines)), mock.patch.object(
                    g, 'compared_record',
                    return_value=dict(record, machines=machines)):
                with self.assertRaisesRegex(rd.ReportError,
                                            'not one of each side'):
                    self.section()

    def test_the_page_is_refused_over_a_measurement_not_the_files(self):
        """report_html.main() as audit.sh runs it, the machines' files still
        laid out: a page where each measurement is its file's; none, and
        exit 1, where one is not. By hand, once the run has ended, the files
        are gone and the page is written."""
        import report_html
        with pair_of(B8, B9):
            laid = os.path.join(self.d, 'laid')
            c = compared_run(True)['compared']
            a = args(self.d, old=B8, new=B9, **ON_MACHINES)
            for side, m in zip(('old', 'new'), c['machines']):
                os.makedirs(os.path.join(laid, side))
                write(laid, f'{side}/locale_order.out', side)
                m['measurement_sha256'] = hashlib.sha256(
                    side.encode()).hexdigest()
            step2_files(self.d, **dict(MACHINES, measurements=[
                m['measurement_sha256'] for m in c['machines']]))
            step11_files(self.d)
            db = compared_stored(a, c)
            with contextlib.closing(rs._connect(db, 'rw')) as con:
                con.executemany('UPDATE step11 SET build = ? WHERE side = ?',
                                [(B8 + '.x86_64', 'old'),
                                 (B9 + '.x86_64', 'new')])
            page = os.path.join(self.d, f'report.{PAIR}.html')

            def drawn(main=page_main):
                err = io.StringIO()
                with mock.patch('sys.stderr', err):
                    rc = main([db])
                there = os.path.exists(page)
                if there:
                    os.remove(page)
                return rc, there, err.getvalue()
            with mock.patch.dict(os.environ, {rs.MACHINES_ENV: laid}):
                self.assertEqual(drawn(), (0, True, ''))
                for side in ('old', 'new'):
                    with self.subTest(side=side):
                        write(laid, f'{side}/locale_order.out', 'another')
                        rc, there, err = drawn()
                        self.assertEqual((rc, there), (1, False), err)
                        self.assertIn('error: cannot write the summary page',
                                      err)
                        self.assertIn(f'{laid}/{side}/locale_order.out is '
                                      + hashlib.sha256(b'another')
                                      .hexdigest(), err)
                        write(laid, f'{side}/locale_order.out', side)
                self.assertEqual(drawn(), (0, True, ''))
            shutil.rmtree(laid)
            self.assertEqual(drawn(report_html.main)[:2], (0, True))

    def builds_args(self, asked=(R8, 'latest-el9')):
        return args(self.d, old=R8, new=R9, route='builds',
                    order_words='forward none build build builds',
                    old_asked=asked[0] if asked else '',
                    new_asked=asked[1] if asked else '')

    def builds(self, latest=True):
        """A run of two builds rebuilt from their packages, as its files
        and its database give it, latest-elN on its new side."""
        self.pair(R8, R9)
        step2_files(self.d)
        run = builds_run(latest=(R8, 'latest-el9') if latest else None)
        run['compared']['note']['why'] = 'no --old-node and --new-node'
        self.addCleanup(_LATEST_ROWS.pop, self.d, None)
        if latest:
            # 2026-11-21 06:02 UTC, as builds_run gives it.
            latest_rows(self.d, {9: (ROCKY + 'pub/rocky/9', '1795240920')})
        else:
            _LATEST_ROWS.pop(self.d, None)
        compared_stored(self.builds_args(
            (R8, 'latest-el9') if latest else None), run['compared'])
        return run

    def builds_section(self, asked=(R8, 'latest-el9')):
        return rd.compared_section(self.builds_args(asked))

    def test_the_builds_and_latest(self):
        """compared.latest drawn from what latest-elN wrote into the run's
        database and the run's sides; 'not reported' when it wrote
        nothing; refused when what it wrote does not fit the sides typed."""
        import sqlite3
        run = self.builds()
        self.assertEqual(self.builds_section(), run['compared'])
        db = os.path.join(self.d, f'run.{PAIR}.sqlite')

        def sql(statement):
            c = sqlite3.connect(db)
            c.execute(statement)
            c.commit()
            c.close()
        sql('DELETE FROM latest')
        self.assertEqual(self.builds_section()['latest'], {
            'state': 'not reported',
            'why': f'latest-elN wrote nothing in run.{PAIR}.sqlite'})
        run = self.builds(latest=False)
        self.assertEqual(self.builds_section(None), run['compared'])
        for statement, message in (
                ("INSERT INTO latest VALUES (8, 'f', NULL)",
                 r'written for N \[8, 9\]'),
                ('UPDATE latest SET major = 8',
                 'latest-el9 resolved to nothing written')):
            with self.subTest(statement=statement):
                self.builds()
                sql(statement)
                with self.assertRaisesRegex(rs.StoreError, message):
                    self.builds_section()

    def test_no_note_beside_the_machines(self):
        run = self.files()
        _STEP0_ROWS.pop(self.d)
        compared_stored(self.a(), run['compared'])
        self.assertEqual(self.section()['note']['state'], 'not reported')

    def test_nothing_the_sides_wrote_is_not_reported(self):
        """A run whose sides wrote nothing of 'What was compared': not
        reported, as the summary page says (_harness.compared_held refuses
        such a run of audit.sh)."""
        self.pair(B8, B9)
        run_db(self.a())
        self.assertEqual(self.section(), {
            'state': 'not reported',
            'why': f'the sides wrote none of it in run.{PAIR}.sqlite'})

    def test_what_the_sides_wrote_is_held_to_the_sides(self):
        """What compared_record draws refuses rows that are not the run's
        sides': a tag row more or less, a machine whose build is no side,
        a version of a build side or none of a tag side."""
        import sqlite3

        def tags(db):
            with contextlib.closing(sqlite3.connect(db)) as c:
                c.execute('DELETE FROM tag WHERE pos = 1')
                c.commit()

        def machine(db):
            with contextlib.closing(sqlite3.connect(db)) as c:
                c.execute('UPDATE machine SET name = ? WHERE name = ?',
                          ('glibc-2.39-128.el10_2', B9))
                c.commit()

        def version(db):
            rs.write_tag_versions(db, {B8: '2.28'})
        for change, message in ((tags, 'tag row'), (machine, 'no build side'),
                                (version, 'versions of')):
            with self.subTest(change.__name__):
                self.files()
                change(os.path.join(self.d, f'run.{PAIR}.sqlite'))
                with self.assertRaisesRegex(rs.StoreError, message):
                    self.section()

    def test_a_refusal_of_what_the_sides_wrote_ends_main(self):
        """report_html.main() on a run whose sides wrote a version of no
        side: the refusal named after 'error: cannot write', exit 1, and
        neither the page nor its .partial left."""
        step2_files(self.d)
        db = run_db(args(self.d))
        rs.write_tags(db, [('a' * 12, 'no-gpg', 'd')] * 2)
        rs.write_tag_versions(db, {'glibc-2.99': '2.99'})
        err = io.StringIO()
        with mock.patch('sys.stderr', err):
            self.assertEqual(page_main([db]), 1)
        self.assertIn('error: cannot write', err.getvalue())
        self.assertIn('versions of', err.getvalue())
        self.assertEqual([n for n in os.listdir(self.d)
                          if n.startswith('report.')], [])


# The records of _harness.PAGE_STATE_SITES the pages of
# TheSummaryPage.test_the_state_table_is_closed do not decide (measured).
UNSEEN_STATES = {('_rules', "f'{at}.spellings'"),
                 ('_sort_table', "f'{w}.state'")}


class TheSummaryPage(_Folder):
    """scripts/report_html.py: the summary page of a report, held to it by
    _harness.report_page_held, the check that every audit.sh run of the
    suite reaching its summary passes through check_report. Here, states
    of a report that no run of the suite prints: most drawn by
    report_data.read() from this module's files of a run, then one part
    changed and passed through held(); some built straight and not
    passed (load=False), which held() refuses: their change does not
    keep what held() checks against the rest of the report. And pages
    broken one way at a time, each refused, beside a change the check
    does not hold (a line break); and report_html.main()."""

    def loaded(self, r):
        """`r` passed by held()."""
        return held_whole(r)

    def fresh(self):
        """The folder emptied of the files of the case before, and what
        steps 0, 1, 2 and 11 recorded for the folder forgotten (step0_rows,
        step1_rows, step2_rows, step11_files, warnings_rows)."""
        for name in os.listdir(self.d):
            os.remove(os.path.join(self.d, name))
        _STEP11.pop(self.d, None)
        _STEP11_CHECKS.pop(self.d, None)
        _STEP11_SQL.pop(self.d, None)
        _STEP11_WARNINGS.pop(self.d, None)
        _STEP0_ROWS.pop(self.d, None)
        _STEP1_ROWS.pop(self.d, None)
        _STEP2_ROWS.pop(self.d, None)
        _STEP2_WARNINGS.pop(self.d, None)

    def on_machines(self):
        """Two machines' files, each machine on its build, and what the
        sides recorded of them."""
        self.fresh()
        with pair_of(B8, B9):
            step2_files(self.d, **MACHINES)
            step11_files(self.d)
            c = compared_run(True)['compared']
            r = self.written(c, route='builds', old=B8, new=B9,
                             old_node='/m/old', new_node='/m/new',
                             order_words='forward none build build builds',
                             step11=True)
        r['compared'] = c
        # Two files and an entry, for the pages.
        r['step11']['sql'] = copy.deepcopy(SQL)
        return self.loaded(r)

    @staticmethod
    def c_far(r):
        """R, the machines' report, with C unchanged only as far as step 11
        measured it, not compared by its sort table: its verdict, its count
        and the `!!` such a run gives."""
        r['step11']['verdicts']['C'] = {
            'verdict': 'far',
            'words': 'unchanged only as far as step 11 measured it'}
        r['step11']['counts']['unchanged_as_far_as_measured'] = 1
        w = r['warnings']['step11']
        if w['state'] == 'reported' and w['items']:
            w['items'][-1:] = [
                rd.warning_item('x', 'tables_not_compared', {'groups': [
                    {'why': 'w', 'names': ['C'], 'more': 0}]}, '!! Not.'),
                rd.warning_item('x', 'closing', {'state': 'plain'},
                                '!! Not measured.')]

    @staticmethod
    def no_version(r, *sides):
        """R, a report of two tags, with the glibc version of SIDES not
        known: what the sides say, and step 1's `!!`."""
        r['compared']['collation_version'] = {'state': 'unknown',
                                              'sides': list(sides)}
        items = r['warnings']['step1']['items']
        items.insert([i['kind'] for i in items].index('sides_read_as_tags'),
                     rd.warning_item('x', 'collation_version_unknown',
                                     {'sides': list(sides)}, '!! Not known.'))

    def on_machines_no_bangs(self):
        """on_machines with the `!!` of steps 1 and 11 not reported: no card
        of theirs, and what the page says where each would stand. A run cut
        before them gives no page: for the page alone."""
        return self.no_bangs(self.on_machines())

    def on_cv_unknown_no_bangs(self):
        """on_cv_unknown, the same."""
        return self.no_bangs(self.on_cv_unknown())

    def no_bangs(self, r):
        for st in ('step1', 'step11'):
            if r['warnings'][st]['state'] == 'reported':
                r['warnings'][st] = {'state': 'not reported',
                                     'why': f'{st} wrote none of its `!!`'}
        return self.loaded(r)

    def on_machines_unknown(self):
        """on_machines with, first among the entries no SQL file checks,
        one of locales not known to be unchanged (UNKNOWN_SQL), and no
        `!!` that names them: a run no step 11 writes, for the page alone,
        not passed by held()."""
        r = self.on_machines()
        r['step11']['sql']['not_checked'].insert(0, dict(UNKNOWN_SQL))
        return r

    def on_machines_unreported(self):
        """Two machines' files, step 11 not reported, and its
        `!!` of a locale not on the new machine, which the page places
        among the locales added and removed."""
        r = self.on_machines()
        r['step11'] = {'state': 'not reported', 'why': 'no verdicts'}
        r['warnings']['step11'] = {'state': 'reported', 'items': [
            rd.warning_item('x', 'not_on_new_machine',
                            {'locales': ['xx_YY'],
                             'postgres': pg_of('xx_YY')},
                            '!! Not on the new machine: xx_YY')]}
        return self.loaded(r)

    def on_tags(self, versions=None, **files):
        """Two tags, and what the sides recorded of them; VERSIONS, what
        they give of their glibc versions where it is not a plain run's."""
        self.fresh()
        step2_files(self.d, **files)
        c = compared_run()['compared']
        c['collation_version'] = versions or c['collation_version']
        r = self.written(c)
        r['compared'] = c
        return self.loaded(r)

    def on_tags_added(self):
        """Two tags, and the locale file step 2 removed renamed to one it
        found new, spelt two ways, which its `!!` names (an upstream tag
        cannot show the old system lacked it)."""
        self.fresh()
        step2_files(self.d)
        _STEP2_ROWS[self.d][0]['yy'] = rule('new', 'not compared',
                                            spellings=['yy', 'yy.utf8'])
        c = compared_run()['compared']
        r = self.written(c)
        r['compared'] = c
        return self.loaded(r)

    def on_builds(self):
        """Two builds rebuilt from their packages, the new one typed as
        latest-el9."""
        self.fresh()
        with pair_of(R8, R9):
            step2_files(self.d)
            c = builds_run(latest=(R8, 'latest-el9'))['compared']
            r = self.written(c, route='builds', old=R8, new=R9,
                             order_words='forward none build build builds')
        r['compared'] = c
        return self.loaded(r)

    def on_one_commit(self):
        """Two tags that are one commit: step 2 compared nothing, and the
        sides and step 2 print the same `!!`, each drawn from its row of
        the run's database (glibc_locale_data.step1_items,
        filter_lc_collate_changes.step2_items)."""
        self.fresh()
        nothing_files(self.d, 'commit')
        step1_rows(self.d, [('same_commit', {}), ('code_not_compared', {})])
        step2_warnings(self.d, [('same_commit', {})])
        return self.written(order_words='same commit tag tag tags')

    def on_every_kind(self):
        """Two machines' files, and a warning of every kind
        report_data.KINDS knows, each block reported: so the page shows
        each warning of class "change" in its section and each of class
        "not checked" under Not verified. Not passed by held(), whose
        check of each warning's data against the run these do not pass;
        the page check reads only their kind, class, title and text, but
        for the warnings the LC_CTYPE section draws as groups
        (CTYPE_DRAWN), whose data and step 11's groups are given here
        alike."""
        r = self.on_machines()
        for st in ('step0', 'step1', 'step2'):
            r['warnings'][st] = {'state': 'reported', 'items': []}
        enc = [{'encoding': 'EUC-KR', 'names': ['ko_KR']}]
        seq = [{'bytes': 'A1 A2', 'old': 'U+3001', 'new': 'U+3002'}]
        drawn = {
            'ctype_characters_changed': {'count': 1, 'classified': []},
            'ctype_bytes_changed': {
                'bytes': [{'byte': 'FD', 'change': 'no class -> letter'}]},
            'euc_characters_changed': {'groups': enc, 'count': 1,
                                       'classified': []},
            'euc_sequences_changed': {'groups': enc, 'sequences': seq},
            'utf8_changed': {'sequences': seq}}
        r['warnings']['step11'] = {'state': 'reported', 'items': [
            {'kind': k, 'class': v[0], 'title': f'The title of {k}',
             'data': drawn.get(k, {}), 'text': f'!! The text of {k}.'}
            for k, v in rd.KINDS.items()]}

        def one(*chars, new='alpha'):
            return [{'chars': list(chars), 'classified': False,
                     'classes': {'old': [], 'new': [new]}}]
        c = r['step11']['checks']['ctype']
        c['character_groups'] = [{'names': ['xx_XX.utf8'],
                                  'changes': one('U+0282')}]
        c['byte_groups'] = [{'names': ['xx_XX'], 'changes': [
            {'bytes': ['FD'], 'classes': {'old': [], 'new': ['alpha']}}]}]
        c['euc']['character_groups'] = [{'names': ['ko_KR'],
                                         'changes': one('U+3000',
                                                        new='punct')}]
        c['utf8']['names'] = ['xx_XX.utf8']
        return r

    def page(self, r, load=True):
        """The page of `r` (passed by held() first, unless not
        `load`), where the check looks for it, held; its text, the tags
        taken out."""
        import report_html
        if load:
            r = self.loaded(r)
        path = os.path.join(self.d, f'report.{PAIR}.html')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(report_html.render(r))
        _harness.report_page_held(path, r)
        with open(path, encoding='utf-8') as f:
            page = f.read()
        os.remove(path)
        page = re.sub(r'<style>.*?</style>', '', page, flags=re.S)
        return self.flat(html.unescape(re.sub(r'<[^>]+>', ' ', page)))

    @staticmethod
    def flat(text):
        """TEXT as page() gives the page's: each run of white space one
        space, no space inside a parenthesis or before a stop."""
        text = re.sub(r'\s+', ' ', text.replace('\u2014', '-'))
        return re.sub(r'\( ', '(', re.sub(r' ([.,;:)])', r'\1', text))

    def test_the_counts_and_not_measured(self):
        """On the machines, step 11's counts over their words, each
        shown also at 0; on the tags, step 11's state over what it would
        have counted, with the reason, and no count of step 11."""
        text = self.page(self.on_machines())
        self.assertIn('1 locales sort differently', text)
        self.assertIn('1 locales sort the same 0 of those, not fully '
                      'confirmed 0 locales cannot be compared 0 locales a '
                      'machine could not measure 0 locales glibc cannot '
                      'load on a machine', text)
        self.assertNotIn('how many locales sort differently', text)
        text = self.page(self.on_tags())
        self.assertIn('NOT MEASURED how many locales sort differently, are '
                      "gone or new: no machines' files", text)
        self.assertNotIn('locales sort differently 0', text)
        self.assertIn('en_US@ampm deleted', text)
        self.assertIn('xx renamed to yy', text)

    @staticmethod
    def version(old, new):
        """What the page says of when PostgreSQL warns, between two
        versions of glibc."""
        return (
            'PostgreSQL does not tell you which locales changed. It only '
            'compares glibc versions. On the new server it warns about a '
            f'collation recorded with {old} (from PostgreSQL 15 also about '
            'the default collation of a database), whether its order changed '
            f'or not. It does not warn about one recorded with {new}, even if '
            'its order changed: initdb and a restore on the new server '
            f'record {new} for every collation, and pg_upgrade does it for '
            'the ones that come with PostgreSQL and for the default collation '
            'of a database that comes from PostgreSQL 14 or older. It never '
            'warns about C.UTF-8.')

    def test_when_postgresql_warns_only_between_two_versions(self):
        """Said beside the locales that changed, or, with no machine's
        file, the rules that did, where the two versions differ; not where
        they are one, whose warning says PostgreSQL warns of none, nor
        where one is not known, which Not verified says."""
        lead = 'PostgreSQL does not tell you which locales changed.'
        for base in ('on_machines', 'on_tags'):
            for cv, said in (
                    ({'state': 'differ', 'old': '2.17', 'new': '2.28'},
                     self.version('2.17', '2.28')),
                    ({'state': 'same', 'version': '2.28'}, None),
                    ({'state': 'unknown', 'sides': ['x']}, None)):
                with self.subTest(base=base, cv=cv):
                    r = getattr(self, base)()
                    r['compared']['collation_version'] = cv
                    text = self.page(r, load=False)
                    self.assertEqual(text.count(lead), said is not None)
                    if said:
                        self.assertIn(said, text)

    def test_what_was_compared_with_no_machine(self):
        """The two sides, old first, and where each one's sources come
        from, by their classes; where nothing was compared, that they are
        the two sides, never that they were compared."""
        pub, pack = "glibc's published sources", "its package's sources"
        none = "; no machine's files given."
        for old, new, said in (
                ('tag', 'tag', f'(old) with B (new), from {pub}'),
                ('commit', 'tag', f'(old) with B (new), from {pub}'),
                ('build', 'build',
                 "(old) with B (new), from their packages' sources"),
                ('tag', 'build',
                 f'(old, from {pub}) with B (new, from {pack})'),
                ('build', 'commit',
                 f'(old, from {pack}) with B (new, from {pub})')):
            with self.subTest(old=old, new=new):
                r = self.on_tags()
                r['run'].update(old_class=old, new_class=new)
                r['pair'].update(old='A', new='B')
                self.assertIn('Compared A ' + said + none,
                              self.page(r, load=False))
        text = self.page(self.on_one_commit())
        self.assertIn('The two sides: glibc-2.28 (old) and glibc-2.34 (new), '
                      f'from {pub}{none}', text)
        self.assertNotIn('Compared glibc', text)
        self.assertNotIn('ort rules changed', text)

    def test_the_answer_with_no_machine(self):
        """Under the two sides, the locales whose rules changed, by name up
        to 20 and how many past it, how many could not be compared and
        C.UTF-8 by its name; no such line with the machines' files."""
        def text(n, left, c):
            r = self.on_tags()
            ru = r['step2']['rules']
            names = [f'l{i:02d}' for i in range(n)]
            d = copy.deepcopy(ru['differ'][0])
            ru['differ'] = [dict(copy.deepcopy(d), names=names[i:i + 15])
                            for i in range(0, n, 15)][::-1]
            w = r['warnings']['step2']['items']
            w[:] = [x for x in w if x['kind'] != 'c_utf8_no_source']
            if c:
                w.append(rd.warning_item('x', 'c_utf8_no_source',
                                         {'sides': [PAIR]}, '!! No C.'))
            if left:
                w.append(rd.warning_item(
                    'x', 'rules_not_compared', {'groups': [
                        {'names': [f'x{i}' for i in range(left)],
                         'why': 'w'}]}, '!! Not compared.'))
            ru['totals']['not_compared'] = (
                left + len(ru['added']['rows']) + len(ru['removed']))
            return self.page(r, load=False)
        twenty = ', '.join(f'l{i:02d}' for i in range(20))
        see = ' could not be compared: see Not verified.'
        for n, left, c, said in (
                (0, 0, False, 'No sort rules changed. Whether a locale sorts '
                              'differently was not measured. This report'),
                (1, 0, True, 'Sort rules changed in 1 locale: l00. '
                             f'C.UTF-8{see}'),
                (2, 1, False, 'Sort rules changed in 2 locales: l00, l01. '
                              f'1 locale{see}'),
                (20, 2, True, f'Sort rules changed in 20 locales: {twenty}. '
                              f'2 locales and C.UTF-8{see}'),
                (21, 0, False, 'Sort rules changed in 21 locales. They are '
                               "under Sort rule changes in glibc's locale "
                               'files. This report')):
            with self.subTest(n=n, left=left, c=c):
                self.assertIn(said, text(n, left, c))
        text = self.page(self.on_machines())
        self.assertNotIn('Sort rules changed in', text)
        self.assertNotIn('No sort rules changed', text)

    def test_whether_the_rules_changed_too(self):
        """Each group says of its locales' sort rules what step 2 found of
        them and of the character set they are built with, each answer with
        its locales where they differ; that they are not known where step 2
        did not compare the two machines' own files, and that those are the
        same where they are one tree, which says nothing of the file one
        locale was built from."""
        lead = "Its sort rules in glibc's locale files "
        seqs = 'a sequence they build out of a transliteration'
        seqs_left = (' The sequences they build out of transliterations were '
                     'not compared.')
        cs_left = ' Its character set was not compared.'
        end = ' Pairs compared by'

        def with_rules(rules, charmap, check='compared'):
            r = self.on_machines()
            by = r['step2']['rules_by_name']
            by['locales']['by_name']['sv_SE'].update(
                rules=rules, charmap=charmap,
                why='its reason' if rules == 'not compared' else '')
            by['charmaps'] = ({'state': check} if check == 'compared' else
                              {'state': check, 'why': 'w'})
            return r
        same = 'did not change'
        for rules, charmap, check, said in (
                ('differs', '-', 'compared', 'changed too.'),
                ('differs', 'changed', 'compared', 'changed too, and so did a '
                 'character they name, in its character set.'),
                ('differs', 'transliteration', 'compared',
                 f'changed too, and so did {seqs}.'),
                ('differs', 'not compared', 'compared',
                 'changed too.' + cs_left),
                ('differs', 'transliteration not compared', 'compared',
                 'changed too.' + seqs_left),
                ('differs', '-', 'not run', 'changed too.' + cs_left),
                ('same', '-', 'compared',
                 f'{same}, so they do not explain the new order.'),
                ('same', 'changed', 'compared', f'{same}, but a character they '
                 'name did, in its character set.'),
                ('same', 'transliteration', 'compared',
                 f'{same}, but {seqs} did.'),
                ('same', 'not compared', 'compared', same + '.' + cs_left),
                ('same', 'transliteration not compared', 'compared',
                 same + '.' + seqs_left),
                ('same', '-', 'not run', same + '.' + cs_left),
                ('not compared', '-', 'compared',
                 'were not compared: its reason.'),
                ('not compared', 'not compared', 'compared',
                 'were not compared: its reason.' + cs_left),
                ('not compared', '-', 'not read',
                 'were not compared: its reason.' + cs_left)):
            with self.subTest(rules=rules, charmap=charmap, check=check):
                self.assertIn(lead + said + end, self.page(
                    with_rules(rules, charmap, check), load=False))
        self.assertIn('It has no sort rules in a locale file: it is built '
                      'into glibc.' + end, self.page(
                          with_rules('built in', '-'), load=False))
        # Two answers in one group, each with its locales.
        r = with_rules('same', '-')
        ls = r['step11']['findings']['groups'][0]['locales']
        by = r['step2']['rules_by_name']['locales']['by_name']
        for k in ('sv_FI', 'swedish'):
            ls[k] = copy.deepcopy(ls['sv_SE'])
            by[k] = dict(by['sv_SE'], rules='differs')
        self.assertIn(
            "sv_SE: its sort rules in glibc's locale files did not change, so "
            'they do not explain the new order. sv_FI, swedish: its sort '
            "rules in glibc's locale files changed too." + end,
            self.page(r, load=False))
        # The two machines' own files: not compared, or one tree.
        one = ('The locale files read from the two machines are the same, so '
               'no change in them explains the new order.')
        unknown = ("Whether its sort rules in glibc's locale files changed is "
                   "not known: this run did not compare the two machines' own "
                   'locale files.')
        for change, said in (
                ({'machines': False}, unknown),
                ({'machines': False, 'nothing': {'state': 'commit',
                                                 'what': 'w'}}, unknown),
                ({'nothing': {'state': 'tree', 'what': 'w'},
                  'charmaps': {'state': 'one tree'}},
                 one),
                ({'nothing': {'state': 'tree', 'what': 'w'},
                  'charmaps': {'state': 'not read', 'why': ['w']}},
                 one + cs_left)):
            with self.subTest(change=change):
                r = self.on_machines()
                r['step2']['rules_by_name'].update(
                    change, locales={'state': 'not applicable', 'why': 'w'})
                r['step11']['rules_beside'] = {'state': 'not set beside',
                                               'why': 'w'}
                self.assertIn(said + end, self.page(r, load=False))

    def test_a_sample_opens_with_what_its_table_marks(self):
        """A list too long for the page opens with the characters past
        ASCII that the group's own sort table marks as changed, each alone
        or in a run, not those only in a string of several, by their bytes
        or of another kind; the first that draw where there are none."""
        def text(*items):
            r = self.on_machines()
            g = r['step11']['findings']['groups'][0]
            g['sort_table'] = {
                'state': 'changed', 'step11': 'changed',
                'reason': 'items differ', 'naming': {
                    'state': 'named', 'more': 0, 'others': False,
                    'counts': {'marked': 1, 'old': 0, 'new': 0, 'flip': 0},
                    'items': [list(x) for x in items]}}
            f = {x['kind']: x for x in g['findings']}
            runs = [['U+0041', 'U+03C4']]
            f['reversed'].update(count=900, characters=900, runs=runs)
            f['moved'].update(count=900, characters=900, runs=runs,
                              listed='runs')
            f['did not move'].update(count=900, runs=runs)
            return self.page(r, load=False)
        heads = ('differently against at least one other ',
                 'They now sort in another place. ',
                 '900 string(s) that did not move ')
        for items, first, said in (
                ([('marked', 'U+0041..U+007A')], 'A U+0041 B U+0042',
                 'A sample: the first 60 that draw as a character.'),
                ([('marked', 'U+0061 U+0301'), ('marked', 'bytes E9'),
                  ('new', 'U+0107')], 'A U+0041 B U+0042',
                 'A sample: the first 60 that draw as a character.'),
                ([('marked', 'U+0041..U+007A'), ('marked', 'U+00E9'),
                  ('marked', 'U+0105..U+0106')],
                 '\u00e9 U+00E9 \u0105 U+0105 \u0106 U+0106 A U+0041',
                 "A sample: first the ones outside ASCII that this locale's "
                 'sort table marks as changed, then the first others that '
                 'draw as a character.'),
                ([('marked', 'U+0001..U+0200')], '\u00a1 U+00A1 \u00a2 U+00A2',
                 "A sample: the first 60 outside ASCII that this locale's "
                 'sort table marks as changed.')):
            with self.subTest(items=items):
                got = text(*items)
                for head in heads:
                    self.assertIn(head + first, got)
                self.assertEqual(got.count(said + ' and 840 more'), 3)

    def test_no_character_moved(self):
        """A group none of whose characters moved says its order changes,
        with what does where there is something to say."""
        r = self.on_machines()
        g = r['step11']['findings']['groups'][0]
        m = next(x for x in g['findings'] if x['kind'] == 'moved')
        m.update(count=0, characters=0, other_strings=0, runs=[],
                 listed='none')
        said = 'the order changes, though no character moved'
        self.assertIn(said + ': 2 pair(s) told apart differently Its',
                      self.page(r, load=False))
        g['findings'] = [x for x in g['findings']
                         if x['kind'] not in ('told apart', 'did not move')]
        self.assertIn(said + ' Its', self.page(r, load=False))

    def test_a_collation_of_one_encoding(self):
        """The name PostgreSQL gives a locale's collation with the encoding
        of the database it is that locale in: two locales of one name are
        two."""
        r = self.on_machines()
        ls = r['step11']['findings']['groups'][0]['locales']
        v = ls['sv_SE']
        v['postgres'].update(alias='sv_SE', spelling='none')
        v['codeset'] = {'old': 'ISO-8859-1', 'new': 'unknown'}
        ls['sv_SE.utf8'] = dict(copy.deepcopy(v), codeset={
            'old': 'UTF-8', 'new': 'UTF-8'})
        by = r['step2']['rules_by_name']['locales']['by_name']
        by['sv_SE.utf8'] = dict(by['sv_SE'])
        self.assertIn(
            'Also, in PostgreSQL: collation "sv_SE" where the database '
            'encoding is ISO-8859-1; collation "sv_SE" where the database '
            'encoding is UTF-8.', self.page(r, load=False))

    def test_what_was_checked_and_is_the_same(self):
        """The decimals of money, the C library PostgreSQL runs on each
        machine and the character rules of each byte, each said only where
        it was checked and found alike, or clean."""
        money = ('Checked, and the same on both machines: the decimals of the '
                 'money type, in the ')
        for change, said in (
                ({}, money + '2 locales measured on both.'),
                ({'compared': 1, 'not_checked': [
                    {'name': 'sv_SE', 'side': 'old', 'why': 'w'}]},
                 money + '1 locales that could be read on both.'),
                ({'compared': 0, 'not_checked': [
                    {'name': 'sv_SE', 'side': 'old', 'why': 'w'}]}, None),
                ({'changed': [{'name': 'sv_SE', 'old': 2, 'new': 0}]}, None),
                (None, None)):
            with self.subTest(money=change):
                r = self.on_machines()
                c = r['step11']['checks']
                if change is None:
                    c['money'] = {'state': 'earlier format', 'side': 'old'}
                else:
                    c['money'].update(change)
                text = self.page(r, load=False)
                self.assertEqual(text.count('decimals of the money type'),
                                 said is not None)
                if said:
                    self.assertIn(said, text)
        r = self.on_machines()
        lc = r['step11']['checks']['postgres_libc']
        lc['old']['processes'] = 12
        text = self.page(r, load=False)
        self.assertEqual(text.count('the glibc measured here'), 2)
        self.assertIn('PostgreSQL: 12 processes, all running the glibc '
                      'measured here new ', text)
        self.assertIn('PostgreSQL: 1 process, running the glibc measured here',
                      text)
        lc['old'].update(result='flagged', stale=1)
        lc['new'] = {'state': 'earlier format'}
        self.assertNotIn('the glibc measured here', self.page(r, load=False))
        rules = ('In a database of one byte per character (LATIN1, LATIN9 and '
                 'the like) the character rules did not change: those of each '
                 'byte are the same in the 2 locales compared.')
        r = self.on_every_kind()
        c = r['step11']['checks']['ctype']
        c['lines'] = {'C': 'built in', 'xx_XX': 'other encoding'}
        r['step11']['checks']['postgres_use']['lines'] = {
            'C': 'one byte', 'xx_XX': 'one byte'}
        # Bytes changed: never that they did not.
        self.assertTrue(c['byte_groups'])
        self.assertNotIn('those of each byte', self.page(r, load=False))
        c['byte_groups'] = []
        r['warnings']['step11']['items'] = [
            x for x in r['warnings']['step11']['items']
            if x['kind'] != 'ctype_bytes_changed']
        # Only the locales of one byte: not one of UTF-8, of EUC or of
        # GBK, which no such database uses, nor one not compared.
        c['lines'] = {'C': 'built in', 'a': 'utf8', 'b': 'other encoding',
                      'b2': 'other encoding', 'c': 'euc', 'd': 'refused',
                      'e': 'not checked', 'f': 'other encoding'}
        u = r['step11']['checks']['postgres_use']
        u['lines'] = {'C': 'one byte', 'a': 'converts', 'b': 'one byte',
                      'b2': 'one byte', 'c': 'error', 'd': 'one byte',
                      'e': 'one byte', 'f': 'left out'}
        self.assertIn(rules, self.page(r, load=False))
        u['state'] = 'partly'
        self.assertNotIn('those of each byte', self.page(r, load=False))
        u['state'] = 'checked'
        for k in ('b', 'b2'):
            del c['lines'][k], u['lines'][k]
        self.assertNotIn('those of each byte', self.page(r, load=False))
        # Nothing changed in the section: "(none)" says it of them all.
        r = self.on_machines()
        c = r['step11']['checks']
        c['ctype']['lines']['sv_SE'] = 'other encoding'
        c['postgres_use']['lines']['sv_SE'] = 'one byte'
        text = self.page(r, load=False)
        self.assertIn(self.CT + ' (none) Sort rule changes', text)
        self.assertNotIn('those of each byte', text)

    def test_the_characters_file_by_its_name(self):
        """A warning that names the characters file by its whole path, which
        the text gives to copy, names it on the page by its name alone,
        beside which it is: every place, in a folder whose name holds
        blanks and breaks at them; no other path is touched."""
        name = f'measured_order_characters.{PAIR}.tsv'
        r = self.on_machines()
        r['pair']['slug'] = PAIR
        w = r['warnings']['step11']['items'][-1]
        w['text'] = (f'!! In /a/b.tsv. Every such byte is in /o/{name}. Every '
                     'such\n   sequence is in:\n  /my out/run of\n   today/'
                     f'{name}')
        text = self.page(r, load=False)
        self.assertIn(f'In /a/b.tsv. Every such byte is in {name}. Every '
                      f'such sequence is in: {name}', text)

    def test_no_sentence_names_a_step(self):
        """A page that sends its reader to a step of the run, or to a
        heading of the text, is refused, in a warning or in the reason of a
        locale no SQL file checks; but not why a record a run cut short did
        not write is missing."""
        r = self.on_machines()
        w = r['warnings']['step11']['items'][-1]
        for words in ('step 11 says', 'Step 2 reads', "'Tag provenance'",
                      'What was compared', 'listed in the summary'):
            with self.subTest(words=words):
                w['text'] = f'!! It is so: {words}.'
                with self.assertRaisesRegex(AssertionError, 'a part of the '
                                            'text, not of the page'):
                    self.page(r, load=False)
        r = self.on_machines()
        r['step11']['sql']['not_checked'].append({
            'names': ['sv_SE'], 'why': 'step 11 says', 'about': 'order'})
        with self.assertRaisesRegex(AssertionError, 'a part of the text, not '
                                    'of the page'):
            self.page(r, load=False)
        r = self.on_machines()
        r['step11'] = {'state': 'not reported', 'why': 'step 11 wrote nothing'}
        self.assertIn('NOT REPORTED - step 11 wrote nothing',
                      self.page(r, load=False))

    def test_parts_not_done(self):
        """A part the run did not do or could not know, in the states no
        run of the suite prints, shown with its state in capitals and its
        reason where the page's data gives one; and lists that hold
        nothing, said where they would be."""
        cases = [
            ('on_machines', lambda r: r.__setitem__('step11', {
                'state': 'not reported', 'why': 'no verdicts'}),
             ['NOT REPORTED how many locales sort differently, are gone '
              'or new: no verdicts', 'NOT REPORTED - no verdicts']),
            ('on_machines', lambda r: r['compared']['machines'][0]
             .__setitem__('charmaps', {'state': 'none',
                                       'why': 'none in the file'}),
             ['charmaps: NONE - none in the file',
              'compared as: its locale sources on glibc-2.28,']),
            ('on_machines', lambda r: r['step11']['sql'].__setitem__(
                'files', []),
             ['(no SQL file was written) NOT VERIFIED by these files: '
              'the character rules (LC_CTYPE) of every locale - not '
              'compared']),
            ('on_machines_unreported', lambda r: None,
             ['NOT REPORTED how many locales sort differently, are gone '
              'or new: no verdicts',
              'NOT REPORTED - no verdicts 1 locale not on the new '
              'machine: a database that uses one cannot use it there Not on '
              'the new machine: xx_YY Locale source files between']),
            ('on_tags', lambda r: r.__setitem__('compared', {
                'state': 'not reported', 'why': 'no record'}),
             ['NOT REPORTED - no record']),
            # Step 2's rules, their characters and Removed, and its `!!`:
            # not reported together (report_data.held).
            ('on_tags', lambda r: [r['step2'].__setitem__(p, {
                'state': 'not reported', 'why': 'no rules'})
                for p in ('rules', 'rules_characters', 'removed')]
             + [r['warnings'].__setitem__('step2', {
                 'state': 'not reported', 'why': 'no notes'})],
             ['Gone at glibc-2.34 NOT REPORTED - no rules',
              'New at glibc-2.34 NOT REPORTED - no rules',
              'The warnings of the comparison of the sort rules NOT '
              'REPORTED - no notes']),
            ('on_tags', lambda r: self.no_version(r, 'glibc-2.34'),
             ['UNKNOWN - no glibc version for glibc-2.34']),
            ('on_tags', lambda r: r['compared'].__setitem__('latest', {
                'state': 'not reported', 'why': 'no latest record'}),
             ['latest-elN NOT REPORTED - no latest record']),
            ('on_builds', lambda r: r['compared']['latest']['resolved'][0]
             .__setitem__('when', {'state': 'no date'}),
             ['and its metadata gives NO DATE this reads'])]
        for n, (base, change, want) in enumerate(cases):
            with self.subTest(n=n):
                r = getattr(self, base)()
                change(r)
                text = self.page(r)
                for w in want:
                    self.assertIn(w, text)
        text = self.page(self.on_tags(removed=''))
        self.assertIn('Gone at glibc-2.34 (none)', text)
        self.fresh()
        step2_files(self.d)
        c = compared_run()['compared']
        r = self.written(c, order_words='forward none tag commit sides')
        r['compared'] = c
        text = self.page(r)
        self.assertIn('The sides cannot show what your distro adds or drops',
                      text)
        text = self.page(self.on_tags_added())
        self.assertIn('New at glibc-2.34 yy renamed from xx as yy, yy.utf8 '
                      'The old side is an upstream tag: a file it does not '
                      'have does not prove the locale was absent on the old '
                      'system (see Not verified).', text)
        text = self.page(self.on_machines())
        self.assertIn('Not on the new machine (none)', text)
        self.assertIn('Only on the new machine (none)', text)

    def test_one_commit(self):
        """Nothing compared: said at the top; step 2's new files NOT
        COMPARED with its reason; the `!!` the sides and step 2 print
        alike, one card, counted once, as the text's warnings block
        prints it once."""
        r = self.on_one_commit()
        text = self.page(r)
        self.assertIn('Nothing was compared: the two sides are one commit',
                      text)
        self.assertIn('New at glibc-2.34 NOT COMPARED - the two tags are '
                      'one commit', text)
        # Its text, once: one `!!` of each step, the same text, its words
        # on the page once.
        said = [i['text'] for st in ('step1', 'step2')
                for i in r['warnings'][st]['items']
                if i['kind'] == 'same_commit']
        self.assertEqual(len(said), 2)
        self.assertEqual(said[0], said[1])
        self.assertEqual(text.count(self.flat(said[0][len('!! '):])), 1)
        # 24.4-3a-2: and its own entry for how it was compared, NOT
        # REPORTED here, which no card says; and one for what the distros
        # add or drop, NOT CHECKED on two tags, where no card of
        # sides_read_as_tags says it (a run of tags prints one).
        r['warnings']['step1']['items'] = [
            i for i in r['warnings']['step1']['items']
            if i['kind'] != 'sides_read_as_tags']
        text = self.page(r, load=False)
        self.assertIn('5 checks this run could not do', text)
        self.assertIn('What each distro adds to its locale files or drops '
                      'NOT CHECKED - see Gone at, under Locales added and '
                      'removed.', text)

    def test_unchanged_only_as_far_as_measured(self):
        """A locale unchanged only as far as step 11 measured it: counted
        with the unchanged, and said apart under its own words."""
        r = self.on_machines()
        self.c_far(r)
        text = self.page(r)
        self.assertIn('1 locales sort the same 1 of those, not fully '
                      'confirmed', text)  # each count, then its words

    def test_each_box_takes_the_colour_of_its_count(self):
        """Each box's outline by its count (24.4-4a), with a locale only
        on the new machine and one only on the old, which no other page
        built here draws in the boxes: their boxes turn yellow and red.
        Not passed by held(), which refuses them (step 2 gives no
        rules for those names)."""
        r = self.on_machines()
        r['step11']['verdicts']['zz_ZZ'] = {
            'verdict': 'only new', 'words': 'only on the new machine'}
        r['step11']['counts']['only_new'] += 1
        r['step11']['counts']['machines']['new']['locales'] += 1
        r['step11']['verdicts']['yy_YY'] = {
            'verdict': 'only old', 'words': 'not on the new machine'}
        r['step11']['counts']['only_old'] += 1
        r['step11']['counts']['machines']['old']['locales'] += 1
        self.page(r, load=False)
        import report_html
        page = report_html.render(r)
        got = dict((k, c) for c, k in re.findall(
            r'<div class="tile (\w+)" data-l="([^"]*)"', page))
        self.assertEqual(got, {
            'changed': 'red', 'tile only old': 'red',
            'tile only new': 'yellow', 'unchanged': 'green', 'far': 'green',
            'not compared': 'green', 'not measured count': 'green',
            'refused': 'green', 'not verified': 'yellow'})

    def test_no_test_text_and_not_decided_on_the_page(self):
        """28.3: a group whose pairs are read from the sort tables, one
        chain told apart differently with no test text and one pair not
        decided: their entries under Not settled, each with its pair, and
        their words in the group's closed line, held by
        report_page_held."""
        r = self.on_machines()
        g = r['step11']['findings']['groups'][0]
        g['findings'] = [x for x in g['findings'] if x['kind'] not in (
            'not from tables', 'probes changed', 'left out', 'undecided')]
        g['names_bytes'] = False
        g['pairs_by'] = 'tables'
        t = next(x for x in g['findings'] if x['kind'] == 'told apart')
        t.update(compared=['table'], pairs=[
            {'strings': ['U+00E4', 'U+00E5'], 'before': 'table 2',
             'now': 'table 1'},
            {'strings': ['U+00E5', 'U+00E4'], 'before': 'not at all',
             'now': 'table 3 start'}])
        t['chains'][0].update(before='table 2', now='table 1',
                              measured='table', test={
                                  'state': 'pair', 'level': 'table',
                                  'before': '>', 'now': '<',
                                  'text': ['U+00E4', 'U+00E5']})
        t['chains'][1].update(before='not at all', now='table 3 start',
                              measured='table')
        g['findings'].append({'kind': 'no test text', 'count': 1,
                              'pairs': [['U+00E5', 'U+00E4']]})
        g['findings'].append({
            'kind': 'undecided', 'count': 1, 'pairs': [['U+0061', 'U+0062']],
            'why': 'tables', 'relations': [['table 1', 'table 1']],
            'reasons': [[{'machine': 'new', 'reason': 'position',
                          'beside': False}]]})
        text = self.page(r)
        self.assertIn(
            'Not settled for this group Of the pairs told apart '
            'differently, 1 chain(s) of neighbours told apart differently '
            'for which no test text was found, each named by its first '
            'pair: \u00e5 U+00E5 and \u00e4 U+00E4 1 more pair(s) not '
            'decided: this run could not show from the two sort tables that '
            'text beside them sorts them alike on both machines, and no '
            'test text found sorts them differently: a U+0061 and b U+0062',
            text)
        self.assertIn('1 chain(s) of pairs told apart differently with no '
                      'test text; 1 pair(s) not decided', text)

    def test_bytes_against_level_1_told_apart_as_one_relation(self):
        """A pair one machine compares by bytes and the other's table tells
        apart at level 1, one the beginning of the other on both, with a
        test text: one relation, said for each machine with the text beside
        them, never as a change of relation; either way round, held by
        report_page_held. A relation said apart that is not one (bytes
        against level 2) stays a change."""
        for before, now, said in (
                ('bytes start', 'table 1 start',
                 'on the old machine by their bytes, one the beginning of '
                 'the other; on the new machine at level 1, one the '
                 'beginning of the other, the same on both machines but '
                 'text beside them sorts them differently'),
                ('table 1 start', 'bytes start',
                 'on the old machine at level 1, one the beginning of the '
                 'other; on the new machine by their bytes, one the '
                 'beginning of the other, the same on both machines but '
                 'text beside them sorts them differently'),
                ('bytes start', 'table 2 start',
                 'by their bytes, one the beginning of the other at level 2, '
                 'one the beginning of the other')):
            with self.subTest(before=before, now=now):
                r = self.on_machines()
                g = r['step11']['findings']['groups'][0]
                g['findings'] = [x for x in g['findings'] if x['kind'] not in (
                    'not from tables', 'probes changed', 'left out',
                    'undecided')]
                # report_data counts a relation 'bytes start' among the
                # strings named by their bytes (16.442).
                g['names_bytes'] = True
                g['pairs_by'] = 'tables'
                t = next(x for x in g['findings']
                         if x['kind'] == 'told apart')
                t.update(compared=['table'], count=1, pairs=[
                    {'strings': ['U+00E4', 'U+00E5'], 'before': before,
                     'now': now}])
                t['chains'] = t['chains'][:1]
                t['chains'][0].update(before=before, now=now,
                                      measured='table', test={
                                          'state': 'pair', 'level': 'table',
                                          'before': '>', 'now': '<',
                                          'text': ['U+00E4', 'U+00E5']})
                self.assertIn(said, self.page(r))

    def test_two_kinds_not_settled_in_their_order(self):
        """A group with 2 chains with no test text and 1 pair not
        decided: the page says them in that order, and the check holds
        that order from report_data.FINDING_KINDS, not from the words (by
        the words, "1 ..." sorts before "2 ...")."""
        r = self.on_machines()
        g = r['step11']['findings']['groups'][0]
        g['findings'] = [x for x in g['findings'] if x['kind'] not in (
            'not from tables', 'probes changed', 'left out', 'undecided')]
        g['names_bytes'] = False
        g['pairs_by'] = 'tables'
        t = next(x for x in g['findings'] if x['kind'] == 'told apart')
        t.update(compared=['table'], pairs=[
            {'strings': ['U+00E4', 'U+00E5'], 'before': 'table 2',
             'now': 'table 1'},
            {'strings': ['U+00E5', 'U+00E4'], 'before': 'not at all',
             'now': 'table 3 start'}])
        t['chains'][0].update(before='table 2', now='table 1',
                              measured='table', test={'state': 'none'})
        t['chains'][1].update(before='not at all', now='table 3 start',
                              measured='table')
        g['findings'].append({'kind': 'no test text', 'count': 2,
                              'pairs': [['U+00E4', 'U+00E5'],
                                        ['U+00E5', 'U+00E4']]})
        g['findings'].append({
            'kind': 'undecided', 'count': 1, 'pairs': [['U+0100', 'U+0101']],
            'why': 'tables', 'relations': [['table 2', 'table 2']],
            'reasons': [[{'machine': 'both', 'reason': 'limit',
                          'beside': False}]]})
        text = self.page(r)
        self.assertIn('2 chain(s) of pairs told apart differently with no '
                      'test text; 1 pair(s) not decided', text)

    def test_the_groups_whose_order_changed(self):
        """Each group of locales whose order changed, in its section, said
        whole: its names and encoding, its sort table, what moved drawn
        with names, the pairs told apart differently, what did not move,
        what compares differently against another, and what it leaves
        unsettled; a list too long for the page as a sample, how many
        more and the file that has them all."""
        r = self.on_machines()
        text = self.page(r)
        self.assertIn(
            'Locales that sort differently (measured on both machines) '
            'Anything that compares or sorts text in these locales can give '
            'other results after the upgrade, for example indexes (including '
            'exclusion constraints), range partitions, CHECK constraints, '
            'materialized views and generated columns whose expressions '
            'compare text, ORDER BY and keyset pagination; and rows written '
            'after it can break unique and exclusion constraints and stay '
            'that way. Open a group for its characters. '
            + self.version('2.28', '2.34') +
            ' To find yours here, look at the locale of your databases and '
            'collations of the libc provider. The encoding can be spelled in '
            'more than one way: sv_SE.UTF-8 and sv_SE.utf8 are the same '
            'locale. One named exactly C or POSIX is never here, because '
            'PostgreSQL sorts it without glibc; C.UTF-8 is not one of those. '
            'Every character, other string and pair found: '
            f'measured_order_characters.{BPAIR}.tsv sv_SE (ISO-8859-1) NOT '
            'SETTLED in part 1 character(s) moved; 2 pair(s) told apart '
            'differently Its '
            'compiled sort table changed: on one machine it has no levels, so '
            "glibc compares bytes there. Its sort rules in glibc's locale "
            'files changed too. Pairs compared by the measured test '
            'pairs, not by the sort tables: its locales use 2 sort tables on '
            'the old machine. Moved: 1 They now sort in another '
            'place. \u00e5 U+00E5 LATIN SMALL LETTER A WITH RING ABOVE Pairs '
            'told apart differently: 2 one other before now \u00e4 U+00E4 '
            'LATIN SMALL LETTER A WITH DIAERESIS \u00e5 U+00E5 LATIN SMALL '
            'LETTER A WITH RING ABOVE like an accent or by case as different '
            'letters', text)
        self.assertIn(
            'Among them, 1 string(s) that did not move \u00e4 U+00E4 2 '
            'character(s) and 0 other string(s) now compare differently '
            'against at least one other \u00e4 U+00E4 \u00e5 U+00E5 Not '
            'settled for this group The pairs that tell letters, accents and '
            'case apart here are told apart differently themselves: letters '
            'accents case before a U+0061 / b U+0062 a U+0061 / \u00e1 U+00E1 '
            'a U+0061 / A U+0041 now a U+0061 / b U+0062 NOT MEASURED a '
            'U+0061 / A U+0041 Pairs compared only by letters and case; '
            'accents NOT COMPARED here. 1 more pair(s) may be told apart '
            'differently; what was measured cannot decide: a U+0061 and '
            "bytes 80 Locales whose character rules changed (LC_CTYPE, "
            'measured on both machines)', text)
        # 24.4-3a-2: step 0's `!!` not reported, the cards of steps 1 and
        # 11, and an entry of its own for the group step 11 could not
        # settle in part.
        self.assertIn('8 checks this run could not do', text)
        # A list longer than the page draws: a sample of what draws, how
        # many more and where; and more undecided pairs than it shows.
        f = {x['kind']: x for x in r['step11']['findings']['groups'][0]
             ['findings']}
        f['reversed'].update(count=256, characters=256,
                             runs=[['U+0000', 'U+00FF']])
        f['undecided'].update(count=12, pairs=[
            [f'U+{0x41 + i:04X}', f'U+{0x42 + i:04X}'] for i in range(12)])
        text = self.page(r)
        self.assertIn(
            'now compare differently against at least one other ! U+0021',
            text)
        self.assertIn(
            '[ U+005B \\ U+005C A sample: the first 60 that draw as a '
            'character. '
            'and 196 more, all listed in measured_order_characters.'
            f'{BPAIR}.tsv Not settled', text)
        self.assertIn('J U+004A and K U+004B and 2 more, all listed in '
                      f'measured_order_characters.{BPAIR}.tsv Locales '
                      'whose character rules changed (LC_CTYPE, measured '
                      'on both machines)',
                      text)
        # The characters file not reported: said once, and no list points
        # to it.
        r['step11']['characters'] = {'state': 'not reported',
                                     'why': 'no characters file'}
        text = self.page(r)
        self.assertIn('Every character, other string and pair found: NOT '
                      'REPORTED - no characters file sv_SE', text)
        self.assertIn('and 196 more Not settled', text)
        self.assertNotIn('all listed in', text)

    def test_what_no_sql_file_checks(self):
        """16.413: an entry no SQL file checks is in Not verified, counted
        there; a group whose locales it names says NOT VERIFIED in
        PostgreSQL beside its names and why among what it leaves
        unsettled."""
        r = self.on_machines()
        r['step11']['sql']['not_checked'].append({
            'names': ['sv_SE'], 'why': 'PostgreSQL imports no collation of '
            'its encoding, ISO-8859-1', 'about': 'order'})
        text = self.page(r)
        self.assertIn('sv_SE (ISO-8859-1) NOT VERIFIED in PostgreSQL NOT '
                      'SETTLED in part 1 character(s) moved', text)
        self.assertIn('NOT VERIFIED in PostgreSQL: no SQL file checks these '
                      'locales - PostgreSQL imports no collation of its '
                      'encoding, ISO-8859-1. Locales whose character rules '
                      'changed (LC_CTYPE, measured on both machines)', text)
        self.assertIn('NOT VERIFIED in PostgreSQL: no SQL file checks sv_SE '
                      '- PostgreSQL imports no collation of its encoding, '
                      'ISO-8859-1 How this was compared', text)
        # 24.4-3a-2: step 0's `!!` not reported, the cards of steps 1 and
        # 11, and an entry of its own for the group step 11 could not
        # settle in part.
        self.assertIn('9 checks this run could not do', text)
        self.assertEqual(text.count('NOT VERIFIED in PostgreSQL'), 4)

    def test_a_group_has_one_entry_of_its_order_at_most(self):
        """held(): a group has one entry no SQL file checks about its
        order at most; an entry about the
        character rules (LC_CTYPE) of the same locales is not that group's
        (16.413): the group is not marked, the entry is counted in Not
        verified."""
        r = self.on_machines()
        x = {'names': ['sv_SE'], 'why': 'w', 'about': 'order'}
        for entries, why in (
                ([x, dict(x, why='v')], 'second entry of group 0'),):
            with self.subTest(why=why):
                r['step11']['sql']['not_checked'] = entries
                with self.assertRaisesRegex(rd.ReportError, why):
                    self.loaded(r)
        r['step11']['sql']['not_checked'] = [dict(x, about='ctype')]
        text = self.page(r)
        self.assertNotIn('NOT VERIFIED in PostgreSQL 1', text)
        self.assertNotIn('no SQL file checks these locales', text)
        self.assertIn('NOT VERIFIED in PostgreSQL: no SQL file checks sv_SE '
                      '- w How this', text)
        # 24.4-3a-2: step 0's `!!` not reported, the cards of steps 1 and
        # 11, and an entry of its own for the group step 11 could not
        # settle in part.
        self.assertIn('8 checks this run could not do', text)
        # Where step 1's and step 11's are not reported, no card of theirs:
        # an entry of its own for each tag's signature, NOT VERIFIED.
        self.assertNotIn('The signature of glibc-2.28', text)
        for st in ('step1', 'step11'):
            r['warnings'][st] = {'state': 'not reported', 'why': 'gone'}
        text = self.page(r)
        self.assertIn('7 checks this run could not do', text)
        for tag in ('glibc-2.28', 'glibc-2.34'):
            self.assertIn(f'The signature of {tag} NOT VERIFIED', text)

    def test_a_short_list_of_bytes_and_every_string(self):
        """A run of strings named by their bytes in a list the page shows
        whole, drawn first..last; "all" said where every string compares
        differently, as the text says it; no level compared, said so."""
        r = self.on_machines()
        f = {x['kind']: x for x in r['step11']['findings']['groups'][0]
             ['findings']}
        f['reversed'].update(count=5, characters=2, other_strings=3,
                             all=True, runs=[['U+00E4', 'U+00E5'],
                                             ['bytes 80', 'bytes 82']])
        text = self.page(r)
        self.assertIn('all 2 character(s) and 3 other string(s) now compare '
                      'differently against at least one other \u00e4 U+00E4 '
                      '\u00e5 U+00E5 bytes 80..82 Not settled', text)
        g = r['step11']['findings']['groups'][0]
        g['findings'] = [x for x in g['findings']
                         if x['kind'] not in ('told apart', 'did not move')]
        f['left out'].update(compared=[],
                             left_out=['letters', 'accents', 'case'])
        self.assertIn('No pair can be compared; letters and accents and case '
                      'NOT COMPARED here.', self.page(r))

    def test_groups_not_known_or_none(self):
        """Step 11 not run: the section says so, with the reason, and
        shows no group; no group changed: "(none)"; an encoding a machine
        did not give, in capitals, and one that changed, old to new."""
        text = self.page(self.on_tags())
        self.assertIn('Locales that sort differently (measured on both '
                      "machines) NOT MEASURED - no machines' files Only the "
                      'measurements of the two machines show which locales '
                      'sort differently: a locale whose rules did not change '
                      'can still do it. To measure them, run '
                      'scripts/locale_order.py --extract on each server, as '
                      'the README shows in 1.b, and give both files to '
                      'audit.sh with --old-node and --new-node. '
                      "The sort rule changes in glibc's "
                      'locale files are under their own heading below. '
                      'Locales whose character rules changed (LC_CTYPE, '
                      'measured on both machines)', text)
        r = self.on_machines()
        r['step11']['findings']['groups'] = []
        r['step11']['verdicts']['sv_SE'] = {
            'verdict': 'firm', 'words': 'unchanged by its compiled sort table'}
        r['step11']['counts'].update(changed=0, unchanged=2)
        r['step11']['characters']['rows'] = []
        r['step11']['checks']['charmaps'] = {
            'state': 'not needed', 'by_table': 1, 'builtin': ['C']}
        text = self.page(r)
        self.assertIn('Locales that sort differently (measured on both '
                      'machines) (none) Locales whose character rules changed '
                      '(LC_CTYPE, measured on both machines)',
                      text)
        r = self.on_machines()
        cs = r['step11']['findings']['groups'][0]['locales']['sv_SE'][
            'codeset']
        cs['old'] = 'unknown'
        self.assertIn('sv_SE (UNKNOWN \u2192 ISO-8859-1) NOT SETTLED in '
                      'part 1', self.page(r))
        cs['old'] = 'ISO-8859-15'
        self.assertIn('sv_SE (ISO-8859-15 \u2192 ISO-8859-1) NOT SETTLED in '
                      'part 1', self.page(r))

    def with_rules(self, r, differ, rows):
        """`r` with step 2's groups of locales whose rules differ, its
        totals and the rows of its characters file to match."""
        ru = r['step2']['rules']
        t = ru['totals']
        n = sum(len(x['names']) for x in differ)
        t.update(names=t['names'] - t['differ'] + n, differ=n)
        ru['differ'] = differ
        r['step2']['rules_characters']['rows'] = rows
        ls = r['step2']['listed']
        names = {'C' if x == 'C.UTF-8' else x for g_ in differ
                 for x in g_['names']}
        ls['compared'] = sorted((set(ls['compared']) | names)
                                - set(ls['not_compared']))
        return r

    def on_rules(self):
        """Two tags, and two of step 2's ways of a group's characters not
        listed: counted (with every rule) and none named."""
        return self.with_rules(self.on_tags(), [
            {'names': ['C.UTF-8', 'or_IN'], 'every_rule': True,
             'characters': {'state': 'counted', 'count': 1234}},
            {'names': ['sv_SE'], 'every_rule': True,
             'characters': {'state': 'none named'}},
        ], [['C.UTF-8', 'differs', 'yes', ' '.join(['U+0041'] * 1234)],
            ['or_IN', 'differs', 'yes', ' '.join(['U+0041'] * 1234)],
            ['sv_SE', 'differs', 'yes', '']])

    def on_rules_unlisted(self):
        """Two tags, and step 2's rules, their characters and Removed not
        reported, together, and its `!!`: step 2 did not get to the end of
        its rules."""
        r = self.on_tags()
        for part in ('rules', 'rules_characters', 'removed'):
            r['step2'][part] = {
                'state': 'not reported',
                'why': f'step 2 did not get to the end of its rules '
                       f'in run.{PAIR}.sqlite'}
        r['warnings']['step2'] = {
            'state': 'not reported',
            'why': f'step 2 did not get to the end of its `!!` in '
                   f'run.{PAIR}.sqlite'}
        return self.loaded(r)

    def on_cv_unknown(self):
        """Two tags, the collation version of one side unknown."""
        return self.on_tags(versions={'state': 'unknown',
                                      'sides': ['glibc-2.34']})

    def test_what_changed_in_the_sources(self):
        """Step 2's rules, after the locales whose order changed: the
        totals, each group with its characters in step 2's words, the
        characters file; counted with its count and file, none named,
        not known with its reason, every rule can change; no group,
        "Rules differ: none."; nothing compared, its state and reason."""
        f = f'step2_rules_characters.{PAIR}.tsv'
        self.assertIn(
            "Sort rule changes in glibc's locale files (likely cause, not "
            'measured) 13 name(s), locale '
            'files and locale.alias aliases: 10 the same, 1 differ, 2 not '
            'compared. Of the 2 not compared: 2 only at glibc-2.28. '
            "Not compared here: the code that compiles and "
            "compares the rules (localedef's and strcoll's); of the "
            'comparison of the character sets, only its warnings are on '
            'this page. To find yours here, take the locale of your databases '
            'and collations of the libc provider without what goes from the '
            'dot to the @: sv_SE.UTF-8, sv_SE.utf8 and sv_SE.iso885915 are '
            'all sv_SE. One named exactly C or POSIX is never here, because '
            'PostgreSQL sorts it without glibc; C.UTF-8 is not one of those. '
            + self.version('2.28', '2.34') + ' Every character'
            f' of the changed rules: {f} locales '
            'whose rules differ characters in the changed rules or_IN 2 '
            'character(s) named by the lines that changed or are read '
            f'otherwise; listed in {f} a changed line decides how other '
            'lines are read or where other rules sort, so every rule can '
            'change Other changes the run found', self.page(self.on_tags()))
        text = self.page(self.on_rules())
        self.assertIn(
            '15 name(s), locale files and locale.alias aliases: 10 the '
            'same, 3 differ, 2 not compared.', text)
        self.assertIn(
            'C.UTF-8, or_IN 1,234 character(s) named by the lines that '
            f'changed or are read otherwise; listed in {f} a changed line '
            'decides how other lines are read or where other rules sort, so '
            'every rule can change sv_SE the lines that count name no '
            'character a changed line decides', text)
        r = self.on_rules()
        r['step2']['rules']['differ'][1].update(
            every_rule=False, characters={'state': 'not known',
                                          'why': 'a copy names no file'})
        r['step2']['rules_characters']['rows'][2] = [
            'sv_SE', 'differs', 'no', 'not known: a copy names no file']
        self.assertIn('sv_SE which characters is not known: a copy names no '
                      'file Other changes the run found', self.page(r))
        # Step 2 did not get to the end of its rules: the three parts not
        # reported together, its `!!` with them, and no group drawn.
        for part in ('rules', 'rules_characters', 'removed'):
            r['step2'][part] = {
                'state': 'not reported',
                'why': f'step 2 did not get to the end of its rules '
                       f'in run.{PAIR}.sqlite'}
        r['warnings']['step2'] = {
            'state': 'not reported',
            'why': f'step 2 did not get to the end of its `!!` in '
                   f'run.{PAIR}.sqlite'}
        text = self.page(r)
        self.assertIn("Sort rule changes in glibc's locale files (likely "
                      'cause, not measured) NOT REPORTED - step 2 did not get '
                      f'to the end of its rules in run.{PAIR}.sqlite Other '
                      'changes the run found', text)
        self.assertNotIn('1,234 character(s)', text)
        r = self.on_tags()
        self.with_rules(r, [], [])
        self.assertIn('It never warns about C.UTF-8. Rules differ: none. '
                      'Other changes the run found', self.page(r))
        self.assertIn("Sort rule changes in glibc's locale files (likely "
                      'cause, not measured) NOT '
                      'COMPARED - the two tags are one commit Other changes '
                      'the run found',
                      self.page(self.on_one_commit()))

    def test_the_characters_of_the_changed_rules(self):
        """A group whose characters step 2 lists: each drawn with its code
        and name, a mark over a dotted circle, a code point past Unicode
        and past six hex digits as its code alone; past 60, a sample of
        the first 60 that draw, how many more and the file; step 2's
        rules not reported, their state and reason, and no character
        drawn."""
        cps = [0x0300, 0x0041, 0x0001, 0x110000, 0x12345678]
        r = self.with_rules(self.on_tags(), [
            {'names': ['or_IN'], 'every_rule': False,
             'characters': {'state': 'listed', 'codepoints': cps}}],
            [['or_IN', 'differs', 'no',
              ' '.join(f'U+{c:04X}' for c in cps)]])
        self.assertIn(
            'or_IN characters in the changed rules (5): \u25cc\u0300 U+0300 '
            'COMBINING GRAVE ACCENT A U+0041 LATIN CAPITAL LETTER A U+0001 '
            'U+110000 U+12345678 Other changes the run found', self.page(r))
        cps = [0x0001] * 3 + list(range(0x0100, 0x0100 + 70))
        r = self.with_rules(self.on_tags(), [
            {'names': ['or_IN'], 'every_rule': False,
             'characters': {'state': 'listed', 'codepoints': cps}}],
            [['or_IN', 'differs', 'no',
              ' '.join(f'U+{c:04X}' for c in cps)]])
        text = self.page(r)
        self.assertIn('or_IN characters in the changed rules (73): \u0100 '
                      'U+0100 LATIN CAPITAL LETTER A WITH MACRON \u0101 '
                      'U+0101',
                      text)
        self.assertIn('U+013B LATIN CAPITAL LETTER L WITH CEDILLA A sample: '
                      'the first 60 that draw as a '
                      'character. and 13 more, all listed in '
                      f'step2_rules_characters.{PAIR}.tsv Other changes the '
                      'run found', text)
        self.assertNotIn('U+013C', text)
        for part in ('rules', 'rules_characters', 'removed'):
            r['step2'][part] = {
                'state': 'not reported',
                'why': f'step 2 did not get to the end of its rules '
                       f'in run.{PAIR}.sqlite'}
        r['warnings']['step2'] = {
            'state': 'not reported',
            'why': f'step 2 did not get to the end of its `!!` in '
                   f'run.{PAIR}.sqlite'}
        text = self.page(r)
        self.assertIn("Sort rule changes in glibc's locale files (likely "
                      'cause, not measured) NOT REPORTED - step 2 did not get '
                      f'to the end of its rules in run.{PAIR}.sqlite Other '
                      'changes the run found', text)
        self.assertNotIn('U+0100', text)
        self.assertNotIn('Every character of the changed rules', text)

    def on_unread(self):
        """Two machines, and two entries of a machine's sources step 2 did
        not read."""
        r = self.on_machines()
        r['step2']['rules']['unread'] = [
            {'name': 'de_DE~', 'why': ['a backup on the old machine'],
             'counted': True},
            {'name': 'xx', 'why': ['a link on the old machine',
                                   'a link on the new machine'],
             'counted': False}]
        # Not compared: the entry not read step 2 counted, one name more
        # (held() holds the sum to step 2's warnings).
        t = r['step2']['rules']['totals']
        t.update(names=t['names'] + 1, not_compared=t['not_compared'] + 1)
        return self.loaded(r)

    def on_unread_none_gone(self):
        """Two machines, the two entries step 2 did not read, and no
        locale file gone: both lists of locale files empty."""
        r = self.on_unread()
        r['step2']['removed']['rows'] = []
        r['step2']['rules']['removed'] = []
        # Not compared: the one entry not read that step 2 counted.
        r['step2']['rules']['totals'].update(names=13, not_compared=1)
        return self.loaded(r)

    def test_what_step_2_did_not_read(self):
        """On two machines, each entry of a machine's sources step 2 did
        not read, with its reasons, in step 2's words."""
        self.assertIn(
            "Not compared, not read among a machine's locale sources (2): "
            'de_DE~ (a backup on the old machine) xx (a link on the old '
            'machine; a link on the new machine) Other changes the run found',
            self.page(self.on_unread()))

    def test_entries_not_read_are_in_neither_list(self):
        """Where step 2 left entries of a machine's sources unread, the
        locale files gone and new are said among the files read: an empty
        list says "(none among the files read)", and under each list, with
        rows or without, a line says how many entries were not read and
        where they are listed. One entry is said in the singular; without
        any, neither list says it; and the check's own registry refuses a
        bare "(none)" beside them."""
        line = ("2 entries of a machine's locale sources were not read, so "
                "they are in neither list: see Sort rule changes in "
                "glibc's locale files.")
        r = self.on_unread()
        page = self.page(r)
        self.assertIn('renamed to yy Each machine\'s locale files are its '
                      'own locale sources as its file holds them, checked '
                      'against no package. ' + line + ' New at', page)
        self.assertIn('(none among the files read) ' + line
                      + ' Locales that sort differently', page)
        self.assertNotIn('(none)', page[page.index('Gone at'):
                                        page.index('Locales that sort ')])
        # The first entry alone, the one step 2 counted as not compared.
        r['step2']['rules']['unread'] = r['step2']['rules']['unread'][:1]
        self.assertEqual(self.page(r).count(
            "1 entry of a machine's locale sources was not read, so it is "
            "in neither list: see Sort rule changes in glibc's locale "
            'files.'), 2)
        page = self.page(self.on_unread_none_gone())
        self.assertIn('(none among the files read) Each machine\'s locale '
                      'files are its own locale sources as its file holds '
                      'them, checked against no package. ' + line
                      + ' New at', page)
        page = self.page(self.on_machines())
        self.assertNotIn('not read, so', page)
        self.assertNotIn('among the files read', page)
        with self.assertRaisesRegex(AssertionError,
                                    'added:new "\\(none\\)" beside '
                                    "\\['step2/rules/unread'\\]"):
            _harness._empty_sources_done(self.on_unread(), 'added:new')

    def no_group(self, r):
        """R (the machines' report) with no group of locales whose order
        changed: sv_SE unchanged by its compiled sort table."""
        r['step11']['findings']['groups'] = []
        r['step11']['verdicts']['sv_SE'] = {
            'verdict': 'firm',
            'words': 'unchanged by its compiled sort table'}
        r['step11']['counts'].update(changed=0, unchanged=2)
        r['step11']['characters']['rows'] = []
        r['step11']['checks']['charmaps'] = {
            'state': 'not needed', 'by_table': 1, 'builtin': ['C']}

    def more_locales(self, r, n):
        """R with N more locales on each machine in step 11's counts,
        since each locale a helper here adds to step 11's verdicts is on
        both machines."""
        for m in r['step11']['counts']['machines'].values():
            m['locales'] += n

    def not_measured(self, r, names):
        """R with no group (no_group) and each of NAMES a locale step 11
        could not measure, counted; not passed by held(), which refuses
        it (step 2 gives no rules for these names)."""
        self.no_group(r)
        for n in names:
            r['step11']['verdicts'][n] = {
                'verdict': 'unmeasured',
                'words': 'step 11 could not measure it'}
        r['step11']['counts']['not_measured'] += len(names)
        self.more_locales(r, len(names))

    def refused(self, r, names):
        """R with each of NAMES a locale glibc refused on both machines,
        counted, and the `!!` of step 11 that says so, in locale_order's
        REFUSED words (its kind glibc_refused, its title report_data's),
        its block reported; not passed by held(), which refuses it."""
        import locale_order
        import report_data
        for n in names:
            r['step11']['verdicts'][n] = {
                'verdict': 'refused',
                'words': 'refused by glibc on both machines'}
        r['step11']['counts']['refused'] += len(names)
        self.more_locales(r, len(names))
        b = r['warnings']['step11']
        if b['state'] != 'reported':
            # A run where glibc refused a locale reports step 11's `!!`.
            r['warnings']['step11'] = b = {'state': 'reported', 'items': []}
        b['items'].append(report_data.warning_item(
            'refused()', 'glibc_refused',
            {'locales': [{'name': n, 'side': 'both',
                          'categories': ['LC_COLLATE']} for n in names],
             'postgres': pg_of(*names)},
            locale_order.REFUSED.format(len(names)) + '\n' + '\n'.join(
                f'  {n} (both machines): LC_COLLATE refused'
                for n in names)))

    def far(self, r, names):
        """R with each of NAMES a locale unchanged only as far as step 11
        measured it, counted with the unchanged."""
        for n in names:
            r['step11']['verdicts'][n] = {
                'verdict': 'far',
                'words': 'unchanged only as far as step 11 measured it'}
        c = r['step11']['counts']
        c['unchanged'] += len(names)
        c['unchanged_as_far_as_measured'] += len(names)
        self.more_locales(r, len(names))

    def test_locales_unchanged_only_as_far_as_measured_are_named(self):
        """A locale unchanged only as far as step 11 measured it is not
        known to be unchanged either: with no group, the locales whose
        order changed say "(none among the locales measured)" and a line
        names each such locale in its verdict's words; with groups, the
        same line under the last group. The registry refuses a bare
        "(none)" beside one, and the check a page that says "(none)"
        there, leaves the line out, or renames a name."""
        import report_html
        head = 'Locales that sort differently (measured on both machines) '
        line = ('Unchanged only as far as was measured, so NOT known to '
                'be unchanged: yy_YY. ')
        r = self.on_machines()
        self.no_group(r)
        self.far(r, ('yy_YY',))
        page = self.page(r, load=False)
        self.assertIn(head + '(none among the locales measured) ' + line
                      + 'Locales whose character rules changed', page)
        # Two, each named, in step 11's order.
        r = self.on_machines()
        self.no_group(r)
        self.far(r, ('xx_XX', 'yy_YY'))
        self.assertIn('so NOT known to be unchanged: xx_XX, yy_YY. Locales',
                      self.page(r, load=False))
        r = self.on_machines()
        self.far(r, ('yy_YY',))
        page = self.page(r, load=False)
        sec = page[page.index(head):
                   page.index('Locales whose character rules')]
        self.assertTrue(sec.endswith(line), sec[-200:])
        self.assertNotIn('(none', sec)
        r = self.on_machines()
        self.no_group(r)
        self.far(r, ('yy_YY',))
        with self.assertRaisesRegex(AssertionError,
                                    'changed:none "\\(none\\)" beside '
                                    "\\['step11/verdicts far'\\]"):
            _harness._empty_sources_done(r, 'changed:none')
        good = report_html.render(r)
        path = os.path.join(self.d, f'report.{PAIR}.html')
        y = ('<span class="loc" data-k="step11/verdicts" data-p="step11/'
             'verdicts/yy_YY/verdict" data-v="far">yy_YY</span>')
        whole = re.search(r'<p class="hint" data-part="changed:far">'
                          r'.*?</p>', good).group(0)
        for old, new, why in (
                ('>(none among the locales measured)<', '>(none)<',
                 r"step11/findings/groups empty, said as '\(none\)'"),
                (whole, '', r"elements differ from what the data calls for "
                 r"at \d+ \(part 'changed:far'\)"),
                (y, y.replace('>yy_YY<', '>xx_XX<'),
                 "step11/verdicts/yy_YY/verdict shows 'xx_XX'")):
            with self.subTest(old=old):
                self.assertEqual(good.count(old), 1)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(good.replace(old, new))
                with self.assertRaisesRegex(AssertionError, why):
                    _harness.report_page_held(path, r)

    def test_locales_glibc_refused_are_named(self):
        """A locale glibc refused is not known to be unchanged either:
        with no group, the locales whose order changed say "(none among
        the locales measured)" and a line names each locale glibc refused
        and points to its card; with groups, the same line under the last
        group; with locales step 11 could not measure too, their line
        first. The registry refuses a bare "(none)" beside a locale glibc
        refused, and the check a page that says "(none)" there, leaves the
        line out, or renames a name."""
        import report_html
        head = 'Locales that sort differently (measured on both machines) '
        line = ('Refused by glibc, so NOT known to be unchanged: yy_YY. See '
                'Locales added and removed. ')
        r = self.on_machines()
        self.no_group(r)
        self.refused(r, ('yy_YY',))
        page = self.page(r, load=False)
        self.assertIn(head + '(none among the locales measured) ' + line
                      + 'Locales whose character rules changed', page)
        self.assertIn('Refused by glibc, so a database that uses one does '
                      'not open', page[page.index('Locales added and '
                                                  'removed'):
                                       page.index(head)])
        r2 = self.on_machines()
        self.no_group(r2)
        self.refused(r2, ('xx_XX', 'yy_YY'))
        self.assertIn('Refused by glibc, so NOT known to be unchanged: '
                      'xx_XX, yy_YY. See', self.page(r2, load=False))
        self.not_measured(r, ('zz_ZZ',))
        page = self.page(r, load=False)
        self.assertIn(head + '(none among the locales measured) Could not '
                      'be measured, so NOT known to be unchanged: zz_ZZ. '
                      'Why is under Not verified. ' + line, page)
        r = self.on_machines()
        self.refused(r, ('yy_YY',))
        page = self.page(r, load=False)
        sec = page[page.index(head):
                   page.index('Locales whose character rules')]
        self.assertTrue(sec.endswith(line), sec[-200:])
        self.assertNotIn('(none', sec)
        r = self.on_machines()
        self.no_group(r)
        self.refused(r, ('yy_YY',))
        with self.assertRaisesRegex(AssertionError,
                                    'changed:none "\\(none\\)" beside '
                                    "\\['step11/verdicts refused'\\]"):
            _harness._empty_sources_done(r, 'changed:none')
        good = report_html.render(r)
        path = os.path.join(self.d, f'report.{PAIR}.html')
        y = ('<span class="loc" data-k="step11/verdicts" data-p="step11/'
             'verdicts/yy_YY/verdict" data-v="refused">yy_YY</span>')
        whole = re.search(r'<p class="hint" data-part="changed:refused">'
                          r'.*?</p>', good).group(0)
        for old, new, why in (
                ('>(none among the locales measured)<', '>(none)<',
                 r"step11/findings/groups empty, said as '\(none\)'"),
                (whole, '', r"elements differ from what the data calls for "
                 r"at \d+ \(part 'changed:refused'\)"),
                (y, y.replace('>yy_YY<', '>xx_XX<'),
                 "step11/verdicts/yy_YY/verdict shows 'xx_XX'")):
            with self.subTest(old=old):
                self.assertEqual(good.count(old), 1)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(good.replace(old, new))
                with self.assertRaisesRegex(AssertionError, why):
                    _harness.report_page_held(path, r)

    def test_none_among_the_locales_measured(self):
        """With no group of locales whose order changed and a locale
        step 11 could not measure, that section says "(none among the
        locales measured)" and the line under it names each such locale,
        in step 11's order; with groups, the same line under the last
        group; with every locale measured, "(none)" and no line. The
        check's own registry refuses a bare "(none)" beside a locale not
        measured, and the check refuses a page that says "(none)" there,
        leaves out, swaps or renames a name or marks it with another
        verdict, or leaves out the line under the groups."""
        import report_html
        head = 'Locales that sort differently (measured on both machines) '
        for names in (('zz_ZZ',), ('yy_YY', 'zz_ZZ')):
            with self.subTest(names=names):
                r = self.on_machines()
                self.not_measured(r, names)
                page = self.page(r, load=False)
                self.assertIn(
                    head + '(none among the locales measured) Could not be '
                    'measured, so NOT known to be unchanged: '
                    + ', '.join(names) + '. Why is under Not verified. '
                    'Locales whose character rules changed', page)
        r = self.on_machines()
        r['step11']['verdicts']['C']['verdict'] = 'unmeasured'
        r['step11']['counts']['unchanged'] -= 1
        r['step11']['counts']['not_measured'] += 1
        page = self.page(r, load=False)
        sec = page[page.index(head):
                   page.index('Locales whose character rules')]
        self.assertTrue(sec.endswith(
            'Could not be measured, so NOT known to be unchanged: C. Why is '
            'under Not verified. '), sec[-200:])
        self.assertNotIn('(none', sec)
        good = report_html.render(r)
        path = os.path.join(self.d, f'report.{PAIR}.html')
        line = re.search(r'<p class="hint" data-part="changed:unmeasured">'
                         r'.*?</p>', good).group(0)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(good.replace(line, ''))
        with self.assertRaisesRegex(
                AssertionError, r"elements differ from what the data calls "
                r"for at \d+ \(part 'changed:unmeasured'\)"):
            _harness.report_page_held(path, r)
        r = self.on_machines()
        self.no_group(r)
        page = self.page(r)
        self.assertIn(head + '(none) Locales whose character rules '
                      'changed', page)
        self.assertNotIn('among the locales measured', page)
        r = self.on_machines()
        self.not_measured(r, ('zz_ZZ',))
        with self.assertRaisesRegex(AssertionError,
                                    'changed:none "\\(none\\)" beside '
                                    "\\['step11/verdicts unmeasured'\\]"):
            _harness._empty_sources_done(r, 'changed:none')
        r = self.on_machines()
        self.not_measured(r, ('yy_YY', 'zz_ZZ'))
        good = report_html.render(r)
        path = os.path.join(self.d, f'report.{PAIR}.html')
        loc = ('<span class="loc" data-k="step11/verdicts" data-p="step11/'
               'verdicts/{0}/verdict" data-v="unmeasured">{0}</span>')
        y, z = loc.format('yy_YY'), loc.format('zz_ZZ')
        shows = 'step11/verdicts/yy_YY/verdict shows '
        says = "part 'changed:unmeasured' says "
        for old, new, why in (
                ('>(none among the locales measured)<', '>(none)<',
                 r"step11/findings/groups empty, said as '\(none\)'"),
                (y + ', ', '', says),
                (y + ', ' + z, z + ', ' + y, says),
                (y, y.replace('>yy_YY<', '>xx_XX<'), shows + "'xx_XX'"),
                (y, y.replace('data-v="unmeasured"', 'data-v="changed"'),
                 shows + "'yy_YY' as 'changed'")):
            with self.subTest(old=old, new=new):
                self.assertEqual(good.count(old), 1)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(good.replace(old, new))
                with self.assertRaisesRegex(AssertionError, why):
                    _harness.report_page_held(path, r)

    def test_the_registry_refuses_itself(self):
        """The check's own tables refuse being written wrong, each by its
        message: two calls of report_data under one key; a part the
        registry gives no tree; a group step 11 could not settle whose
        records of PAGE_STATES say it settled (or the other way)."""
        with self.assertRaisesRegex(AssertionError,
                                    'two calls of report_data are '):
            _harness.report_data_state_calls(
                'def f(r):\n'
                "    _stated('x', r, ('a',), {})\n"
                "    _stated('x', r, ('a',), {})\n")
        with mock.patch.object(_harness, 'page_group_tree',
                               lambda r, i: 'words'), \
                self.assertRaisesRegex(AssertionError,
                                       "the registry gives 'grp#0' no tree"):
            _harness.parts_called_for(self.on_machines())
        r = dict(self.fabricated())['machines, a table not named by levels']
        with mock.patch.object(_harness, 'page_unsettled', lambda g: []), \
                self.assertRaisesRegex(AssertionError,
                                       r'the registry: group \d+ unsettled '
                                       r'\[\], its records'):
            _harness.page_nv_called_for(r)

    def test_a_page_broken_is_refused(self):
        """One break at a time, each a way a page can say what the data
        does not: a count, a member of a list, words over the wrong
        values, values of an entry in another order, a card, a warning's
        text, a state, a sentence the data calls for or the sentence of
        another route, words the page never says, 0 for what was not
        measured, a list emptied without saying so, a warning's card
        without its text or out of order, a style not the one reviewed; a
        state word out of its emphasis, a box styled as another, a value
        said twice or glued to a word, a block inside a <p>, a <p> right
        in a table, a class or a fixed attribute the page is not written
        with, a part inside another, left out or in another section, a
        value outside every part, and each part only rare data reaches
        (on pages of fabricated()). And a line break, which the check does
        not hold and passes."""
        import report_html
        path = os.path.join(self.d, f'report.{PAIR}.html')
        UNREAD = (r'<p class="hint"><span data-d="unread">2</span> '
                  r'entries[^<]*</p>')
        cases = (
            ('on_machines', r'(data-p="step11/counts/changed">)(\d+)',
             lambda m: m.group(1) + str(int(m.group(2)) + 1), 'shows'),
            ('on_machines', r'(data-p="compared/machines#0/locales">)(\d+)',
             lambda m: m.group(1) + str(int(m.group(2)) + 1), 'shows'),
            ('on_machines', r'Not on the new machine',
             lambda m: 'Only on the new machine', 'label'),
            ('on_machines', r'locales sort differently',
             lambda m: 'locales sort the same', 'label'),
            ('on_machines', r'<b data-t="">old</b>',
             lambda m: '<b data-t="">new</b>', 'label'),
            ('on_machines', r'(data-d="not_verified">)(\d+)',
             lambda m: m.group(1) + str(int(m.group(2)) + 1), 'worked out'),
            ('on_machines', r'data-l="cv old"><span data-t="">old side:'
             r'(.*?)data-l="cv new"><span data-t="">new side:',
             lambda m: 'data-l="cv new"><span data-t="">new side:'
             + m.group(1) + 'data-l="cv old"><span data-t="">old side:',
             'holds'),
            ('on_machines', r'<div class="tile red" data-l="changed">.*?'
             r'</div>', lambda m: '', 'calls for'),
            ('on_machines_unreported', r'<details class="card" data-w='
             r'"warnings/step11/items#0">.*?</details>', lambda m: '',
             'placed'),
            ('on_machines', r'class="badge warn"( data-p="compared/tags#)',
             lambda m: 'class="badge ok"' + m.group(1), 'shown as'),
            # A group's badge NOT SETTLED in part, green.
            ('on_machines', r'<span class="badge warn">NOT SETTLED',
             lambda m: '<span class="badge ok">NOT SETTLED',
             "elements differ"),
            ('on_tags', r'<div class="tile yellow" data-l="not measured"'
             r'.*?</div>',
             lambda m: '<div class="tile"><b>0</b></div>', 'outside'),
            ('on_tags', r'(<b data-p="step11/state">)NOT MEASURED(</b>)',
             lambda m: m.group(1) + '(none)' + m.group(2), 'shows'),
            ('on_tags', r'<div class="nd"><b data-p="step11/state">NOT MEASURED'
             r'</b>[^<]*<span[^>]*>[^<]*</span></div>(<h3>)',
             lambda m: m.group(1), 'not shown once'),
            ('on_tags', r'Gone at', lambda m: 'New at', 'label'),
            ('on_tags', r'data-v="renamed">renamed to',
             lambda m: 'data-v="renamed">deleted', 'shown as'),
            ('on_tags', r'<li><span data-p="step2/removed/rows#0/name">'
             r'.*?</li>', lambda m: '', 'removed rows'),
            ('on_tags', r'<p class="hint" data-p="step2/removed/'
             r'source"[^>]*>[^<]*</p>', lambda m: '', 'come from'),
            ('on_tags', r'<li><span data-p="step11/not_done#4">.*?</li>',
             lambda m: '', 'did not do'),
            ('on_tags', r'(<div class="nd"><b data-p="step11/state">)',
             lambda m: '<p>Every other locale sorts as before.</p>'
             + m.group(1), 'does not know'),
            ('on_tags', r'<p class="sub0" data-f="sub '
             r'sources">.*?</p>', lambda m: '<p class="sub0" '
             'data-f="sub unreported">The two machines\' files were given; '
             'what they measured is not reported (see below).</p>',
             'fixed sentences'),
            ('on_tags', r' <span data-p="step2/removed/rows#1/to">yy</span>',
             lambda m: '', 'where it went'),
            ('on_machines', r'(<div class="tile green" data-l="unchanged">'
             r'<b>'
             r'<span data-p="step11/counts/)unchanged(">)1',
             lambda m: m.group(1) + 'unchanged_as_far_as_measured'
             + m.group(2) + '0', 'holds'),
            ('on_builds', r'(<span data-p="compared/builds/entries#0/patches/)'
             r'applied(">)(\d+)(</span> of its <span data-p="compared/builds/'
             r'entries#0/patches/)of(">)([\d,]+)',
             lambda m: m.group(1) + 'of' + m.group(2) + m.group(6) + m.group(4)
             + 'applied' + m.group(5) + m.group(3), 'order'),
            ('on_builds', r'(<span data-p="compared/latest/resolved#0/)build'
             r'(">)([^<]*)(</span>, the newest glibc build in <span data-p="'
             r'compared/latest/resolved#0/)folder(">)([^<]*)',
             lambda m: m.group(1) + 'folder' + m.group(2) + m.group(6)
             + m.group(4) + 'build' + m.group(5) + m.group(3),
             'latest-elN said'),
            ('on_tags', r'<p class="none" data-e="step2/rules/added/'
             r'rows">\(none\)</p>', lambda m: '', 'empty lists'),
            ('on_tags', r'(<h2>How this was compared)',
             lambda m: m.group(1) + ' (2 sides)', 'sections'),
            ('on_tags', r'<p class="disc" data-f="disc">'
             r'.*?</p>',
             lambda m: '', 'fixed sentences'),
            ('on_one_commit', r'<div class="banner">.*?</div>',
             lambda m: '', 'fixed sentences'),
            ('on_one_commit', r'<details class="card" data-w="[^"]*">'
             r'.*?</details>', lambda m: '', 'Not verified|without its text'),
            ('on_one_commit', r'(<pre data-p="warnings/step1/items#0/'
             r'text">)', lambda m: m.group(1) + 'x', 'shows'),
            ('on_tags_added', r', <span data-p="step2/rules/added/rows#0/'
             r'spellings#1">yy.utf8</span>', lambda m: '', 'spelt'),
            ('on_tags', r'not a guarantee', lambda m: 'a guarantee',
             'fixed sentence'),
            ('on_tags', r'(data-p="compared/tags#0/ref">glibc-2.28</span>)'
             r' =', lambda m: m.group(1) + ' = verified, no change:',
             'says'),
            ('on_machines', r'read FILE old.out new.out',
             lambda m: 'read FILE new.out old.out', 'fixed sentence'),
            ('on_machines', r'(data-e="step11/verdicts:only old">)\(none\)',
             lambda m: m.group(1) + 'no change', 'empty, said'),
            ("tags, not reported: step 2's rules",
             r'(data-f="block step2">)the comparison of the sort rules',
             lambda m: m.group(1) + 'the measured order', 'fixed sentence'),
            ('on_builds', r', by its metadata of', lambda m: ', and its '
             'metadata gives', 'latest-elN said'),
            # 16.408: each file's tests and each entry no file checks,
            # held to its value, its words and its order.
            ('on_machines', r'(data-p="step11/sql/files#1/tests">)38,761',
             lambda m: m.group(1) + '4', 'shows'),
            ('on_machines', r' test\(s\)', lambda m: ' tests', 'does not know|SQL file said'),
            ('on_machines', r'<b>NOT VERIFIED</b>', lambda m: '<b>NOTED</b>',
             'says'),
            ('on_machines_unknown',
             r', <span data-p="step11/sql/not_checked#0/'
             r'names#1">en_US@ampm</span>', lambda m: '', 'holds'),
            ('on_machines_unknown',
             r'<div class="hint">also, in PostgreSQL: <span '
             r'data-p="step11/sql/not_checked#0/also">[^<]*</span></div>',
             lambda m: '', 'holds'),
            ('on_machines_unknown',
             r'<div class="nd" data-l="not checked">.*?'
             r'</div>(?=<div class="nd" data-l="not checked">)',
             lambda m: '', 'labels'),
            # Each entry once and in the data's order: the two entries,
            # and the two files, swapped.
            ('on_machines_unknown',
             r'(<div class="nd" data-l="not checked">.*?'
             r'</div></div>)(<div class="nd" data-l="not checked">.*?'
             r'</div>)(?=</div></details>)',
             lambda m: m.group(2) + m.group(1), 'shows the entries'),
            ('on_machines', r'(<li data-l="sql">.*?</li>)'
             r'(<li data-l="sql">.*?</li>)',
             lambda m: m.group(2) + m.group(1), 'shows the entries'),
            # 24.4-2a: a group said otherwise, out of its order, out of its
            # section; an entry no SQL file checks left out of Not verified.
            ('on_machines', r'U\+00E5</code> <span class="nm">',
             lambda m: 'U+00E4</code> <span class="nm">', 'group 0 said'),
            ('on_machines', r'data-grp="0"', lambda m: 'data-grp="1"',
             'groups shown'),
            ('on_machines', r'<details class="grp" data-grp="0">.*?</details>'
             r'(?=</div></details>)', lambda m: '', 'groups shown'),
            ('on_machines', r'(<details class="grp" data-grp="0">.*?'
             r'</details>)(?=</div></details>)(.*?<h2>Not verified</h2>'
             r'</summary><div class="secb">)',
             lambda m: m.group(2) + m.group(1), 'shown under'),
            ('on_machines_unknown',
             r'<div class="card nd-card" data-l="nv not '
             r'checked">.*?</div></div>', lambda m: '', 'labels'),
            ('on_machines', r'(data-d="characters file">)measured',
             lambda m: m.group(1) + 'Measured', 'characters file'),
            # 24.4-2b: step 2's rules said otherwise, out of their order or
            # their section, left out, twice.
            ('on_tags', r'(data-s2="totals">13 name)', lambda m:
             m.group(1).replace('13', '14'), 'step 2 totals said'),
            ('on_rules', r'1,234 character', lambda m: '1,235 character',
             r'step 2 differ#0 said'),
            ('on_rules', r'<td>C.UTF-8, or_IN', lambda m: '<td>or_IN',
             r'step 2 differ#0 said'),
            ('on_rules', r'(<tr data-s2="differ#0">.*?</tr>)'
             r'(<tr data-s2="differ#1">.*?</tr>)',
             lambda m: m.group(2) + m.group(1), "step 2's parts shown"),
            ('on_rules', r'<tr data-s2="differ#1">.*?</tr>',
             lambda m: '', "step 2's parts shown"),
            ('on_rules', r'(<tr data-s2="differ#1">.*?</tr>)',
             lambda m: m.group(1) * 2, "step 2's parts shown"),
            ('on_rules', r'(<p class="hint">a changed line[^<]*</p>)'
             r'(</td></tr><tr data-s2="differ#1">)',
             lambda m: m.group(2), r'step 2 differ#0 said'),
            ('on_rules', r'the lines that count name no character',
             lambda m: 'the lines that changed name no character',
             r'step 2 differ#1 said'),
            ('on_tags', r'(<h2>Locales that sort differently \(measured on '
             r'both machines\)</h2>'
             r'</summary><div class="secb">)(.*?)(<p data-s2="totals">.*?'
             r'</p>)', lambda m: m.group(1) + m.group(3) + m.group(2),
             'shown under'),
            ('on_unread', r'xx \(a link on the old machine; ', lambda m:
             'xx (', 'step 2 unread said'),
            ('on_unread', r'(<li>de_DE~[^<]*</li>)(<li>xx[^<]*</li>)',
             lambda m: m.group(2) + m.group(1), 'step 2 unread said'),
            ('on_tags', r'<p class="hint" data-l="rules file">.*?</p>',
             lambda m: '', 'labels'),
            ('on_tags', r'(data-d="rules file">)step2', lambda m:
             m.group(1) + 'step3', 'rules file'),
            ('on_tags', r'Every character of the changed rules',
             lambda m: 'Every character found', 'label'),
            ('on_rules', r'; listed in <code>[^<]*</code>(<p class="hint">'
             r'a changed line[^<]*</p></td></tr><tr data-s2="differ#1">)',
             lambda m: m.group(1), r'step 2 differ#0 said'),
            ('on_one_commit', r'(<h2>Sort rule changes in glibc&#x27;s locale '
             r'files \(likely cause, not measured\)</h2></summary>'
             r'<div class="secb">)<div class="nd">'
             r'.*?</div>', lambda m: m.group(1), 'not shown once'),
            ('on_rules_unlisted', r'<div class="nd"><b data-p="step2/'
             r'rules/state">NOT REPORTED.*?</div>', lambda m: '',
             'not shown once'),
            ('on_tags', r'(<details class="sec" open><summary><h2>Locales '
             r'that sort differently.*?</details>)(<details class="sec" '
             r'open><summary><h2>Sort rule changes.*?'
             r'</details>)', lambda m: m.group(2) + m.group(1), 'sections'),
            ('on_rules', r'(<table>.*?</table>)', lambda m: '<details>'
             '<summary>locales whose rules differ</summary>' + m.group(1)
             + '</details>', 'inside step 2'),
            ('on_tags', r'(<td>or_IN</td><td>)(.*?)(</td></tr></table>)',
             lambda m: m.group(1) + '<details><summary>or_IN</summary>'
             + m.group(2) + '</details>' + m.group(3), 'inside step 2'),
            ('on_tags', r'(<h2>Not verified</h2></summary><div class="secb">)',
             lambda m: m.group(1) + '<p>locales whose rules differ</p>',
             'does not know'),
            ('on_tags', r'are on this page\.', lambda m: 'are compared '
             'below.', 'fixed sentence'),
            ('on_tags', r'<p class="hint" data-f="step2 not here">.*?</p>',
             lambda m: '', 'fixed sentences'),
            # Round 2 of 24.4-2b: a part's section is the <details> that
            # holds it; each sentence, label and empty list in its own;
            # no tag the page is not written with; the table's heads.
            ('on_rules', r'(<table>.*?</table>)(</div></details>)',
             lambda m: m.group(2) + '<details><summary>Machines</summary>'
             + m.group(1) + '</details>', 'step2 heads|no section'),
            ('on_rules', r'(<table>.*?</table>)(</div></details>)',
             lambda m: m.group(2) + m.group(1), 'step2 heads'),
            ('on_tags', r'(<p class="hint" data-f="step2 not here">.*?</p>)'
             r'(.*?<h2>Not verified</h2></summary><div class="secb">)',
             lambda m: m.group(2) + m.group(1), 'data-f .step2 not here.'),
            ('on_tags', r'(<p class="hint" data-l="rules file">.*?</p>)'
             r'(.*?<h2>Not verified</h2></summary><div class="secb">)',
             lambda m: m.group(2) + m.group(1), 'data-l .rules file.'),
            ('on_one_commit', r'(<p class="disc" data-f="disc">.*?</p>)'
             r'(.*?<h2>Not verified</h2></summary><div class="secb">)',
             lambda m: m.group(2) + m.group(1), 'data-f .disc.'),
            ('on_tags', r'(<p class="none" data-e="step2/rules/added/rows">'
             r'.*?</p>)(.*?<h2>Not verified</h2></summary><div class="secb">)',
             lambda m: m.group(2) + m.group(1),
             'data-e .step2/rules/added/rows.'),
            ('on_rules', r'(<table>.*?</table>)',
             lambda m: '<template>' + m.group(1) + '</template>',
             'not written with'),
            ('on_machines', r'(<details class="grp" data-grp="0">)',
             lambda m: '<noscript>' + m.group(1), 'not written with'),
            ('on_rules', r'<th>locales whose rules differ</th> <th>'
             r'characters in the changed rules</th>', lambda m: '<th>'
             'characters in the changed rules</th> <th>locales whose rules '
             'differ</th>', 'fixed sentence'),
            ('on_rules', r'<tr data-f="step2 heads">.*?</tr>', lambda m: '',
             'fixed sentences'),
            # The final read of 24.4-2b: no other fold; every <summary>
            # has words; no tag the page is not written with; a section
            # right in the page; a state's reason once in its section; the
            # table's shape.
            ('on_tags', r'(<p class="hint" data-f="nv">.*?</p>)(.*?)'
             r'(</div></details>)', lambda m: '<details><summary>'
             + m.group(1) + '</summary>' + m.group(2) + '</details>'
             + m.group(3), 'no section, group'),
            ('on_tags', r'(<h2>How this was compared</h2></summary><div '
             r'class="secb">)(.*?)(</div></details>)', lambda m: m.group(1)
             + '<details><summary></summary>' + m.group(2) + '</details>'
             + m.group(3), 'no words'),
            ('on_one_commit', r'<div class="banner">.*?</div>', lambda m:
             '<details><summary>Machines</summary>' + m.group(0)
             + '</details>', 'no section, group'),
            ('on_tags', r'(</div></details>)(<details class="sec" open>'
             r'<summary><h2>Sort rule changes.*?</details>)', lambda m:
             m.group(2) + m.group(1), 'of its own right in the page'),
            ('on_one_commit', r'(<h2>Sort rule changes in glibc&#x27;s locale '
             r'files \(likely cause, not measured\)</h2></summary>'
             r'<div class="secb"><div class="nd">'
             r'<b data-p="step2/rules/state">NOT COMPARED</b>) &mdash; '
             r'<span data-p="step2/rules/why">[^<]*</span>',
             lambda m: m.group(1), 'step2/rules/why not shown once'),
            ('on_rules_unlisted', r' &mdash; <span data-p="step2/rules/'
             r'why">[^<]*</span>', lambda m: '',
             'rules/why not shown once'),
            ('on_rules', r'(<tr data-f="step2 heads">.*?</tr>)(.*?)'
             r'(</table>)', lambda m: m.group(2) + m.group(1) + m.group(3),
             'first row'),
            ('on_tags', r'</div></details><details class="sec" open><summary>'
             r'(<h2>How this was compared</h2>)</summary>', lambda m:
             '</div>' + m.group(1), 'of its own right in the page'),
            ('on_cv_unknown', r' <span data-p="compared/collation_version/'
             r'sides#0">[^<]*</span>', lambda m: '',
             'sides#0 not shown once|nv:nd:compared/collation_version'),
            ('on_machines', r'<details class="grp" data-grp="0">.*?</details>'
             r'(?=</div></details>)', lambda m: '<div>' + m.group(0)
             + '</div>', 'no section, group'),
            ('on_tags', r'(<h2>How this was compared</h2></summary><div '
             r'class="secb">)', lambda m: m.group(1) + '<hr>',
             'not written with'),
            ('on_rules', r'<tr data-s2="differ#0">', lambda m:
             '<tr data-s2="differ#0"><td></td>', 'cells'),
            ('on_every_kind', r'<details class="card" data-w="[^"]*">'
             r'<summary><span[^>]*>The title of use_error_new</span>.*?'
             r'</details>', lambda m: '', 'placed'),
            ('on_every_kind', r'<details class="card" data-w="[^"]*">'
             r'<summary><span[^>]*>The title of glibc_refused</span>.*?'
             r'</details>', lambda m: '', 'placed'),
            ('on_every_kind', r'<details class="card" data-w="[^"]*">'
             r'<summary><span[^>]*>The title of c_utf8_differs</span>.*?'
             r'</details>', lambda m: m.group(0) * 2, 'placed'),
            ('on_tags', r'<details class="sec" open>(<summary><h2>Confirm)',
             lambda m: '<details class="sec">' + m.group(1), 'not open'),
            ('on_tags', r'<style>', lambda m: '<style>.nd{display:none}',
             'not the one reviewed'),
            ('on_tags', r'<style>', lambda m: '<style>main{color:var(--bg)}',
             'not the one reviewed'),
            ('on_every_kind', r'(<span data-p="(warnings/step11/items#\d+)/'
             r'title">The title of use_error_new</span></summary>)<pre '
             r'data-p="[^"]*">.*?</pre>', lambda m: m.group(1),
             'holds'),
            ('on_every_kind', r'(<span data-p="warnings/step11/items#\d+/'
             r'title">The title of not_on_new_machine</span></summary>)(<pre '
             r'data-p="[^"]*">.*?</pre>)(</details>)',
             lambda m: m.group(1) + m.group(3) + m.group(2), 'holds'),
            ('on_every_kind', r'(<details class="card" data-w="[^"]*">'
             r'<summary><span[^>]*>The title of use_error_new</span>.*?'
             r'</details>)'
             r'(<details class="card" data-w="[^"]*"><summary><span[^>]*>The '
             r'title of use_error_both</span>.*?</details>)',
             lambda m: m.group(2) + m.group(1), 'placed'),
            ('on_tags', r'<div class="nd-card">The warnings of <span '
             r'data-f="other step11">.*?</div></div>', lambda m: '',
             'fixed sentences'),
            ('on_tags', r'(data-f="other step11">the measured order</span> <div '
             r'class="nd">)<b data-p="warnings/step11/state">NOT RUN</b>',
             lambda m: m.group(1), 'warnings/step11/state not shown once'),
            ('on_tags', r'(data-f="other step11">the measured order</span> <div '
             r'class="nd"><b data-p="warnings/step11/state">NOT RUN</b>) '
             r'&mdash; <span data-p="warnings/step11/why">[^<]*</span>',
             lambda m: m.group(1), 'warnings/step11/why not shown once'),
            ('on_tags', r'Of the 2 not compared: 2 only',
             lambda m: 'Of the 2 not compared: 1 only',
             'step 2 not compared said'),
            ('on_tags', r'(<li data-l="tag">.*?</li>)<li data-l="tag">.*?'
             r'</li>', lambda m: m.group(1) * 2, 'shows the entries'),
            ('on_builds', r'(<li data-l="build">.*?</li>)<li data-l="build">'
             r'.*?</li>', lambda m: m.group(1) * 2, 'shows the entries'),
            ('on_every_kind', r'(The title of c_utf8_differs</span>'
             r'</summary>)', lambda m: m.group(1) + '<p class="hint" data-f='
             '"step2 not here">x</p>', 'holds a <p>'),
            ('on_every_kind', r'(The title of c_utf8_differs</span>'
             r'</summary><pre data-p="[^"]*">[^<]*</pre>)',
             lambda m: m.group(1) + 'test(s)', 'holds the words'),
            ('on_tags', r'</head>', lambda m: '<style media="all">[data-s2]'
             '{display:none}</style></head>', "the attribute 'media'"),
            ('on_tags', r'</head>', lambda m: '<STYLE>[data-s2]{display:none}'
             '</STYLE></head>', '2 <style>'),
            # 24.4-3a-2: entries of a machine's sources step 2
            # did not read are in neither list of locale files.
            ('on_unread', r'(data-e="step2/rules/added/rows">)\(none among '
             r'the files read\)', lambda m: m.group(1) + '(none)',
             'step2/rules/added/rows empty'),
            ('on_unread_none_gone', r'(data-e="step2/removed/rows">)\(none '
             r'among the files read\)', lambda m: m.group(1) + '(none)',
             'step2/removed/rows empty'),
            ('on_unread', r'(data-v="machine sources">[^<]*</p>)' + UNREAD,
             lambda m: m.group(1), "part 'added:gone' says"),
            ('on_unread', r'(data-e="step2/rules/added/rows">[^<]*</p>)'
             + UNREAD, lambda m: m.group(1), "part 'added:new' says"),
            ('on_unread', r'(<span data-d="unread">)2',
             lambda m: m.group(1) + '3', 'unread shows'),
            ('on_unread', r'(data-d="unread">2</span> entries) of a machine',
             lambda m: m.group(1) + ' of each machine',
             "part 'added:gone' says"),
            ('on_machines', r'(data-e="step2/rules/added/rows">)\(none\)',
             lambda m: m.group(1) + '(none among the files read)',
             'step2/rules/added/rows empty'),
            ('on_machines', r'(data-e="step2/rules/added/rows">\(none\)</p>)',
             lambda m: m.group(1) + '<p class="hint"><span data-d="unread">'
             "2</span> entries of a machine's locale sources were not read, "
             "so they are in neither list: see Sort rule changes in "
             "glibc's locale files.</p>", 'unread shows'),
            # A state word out of its emphasis (a state
            # out of its <b>, a <b> on other words, a badge emptied, names
            # out of their span).
            ('on_machines', r'<b>NOT VERIFIED</b> by these files:', lambda m:
             'NOT VERIFIED <b>by these files:</b>', 'elements differ'),
            ('on_machines', r'; ([a-z]+) <b>NOT COMPARED</b>', lambda m:
             f'; <b>{m.group(1)}</b> NOT COMPARED', 'elements differ'),
            ('machines, a group no SQL file checks', r'<span class="badge '
             r'warn">NOT VERIFIED in PostgreSQL</span>', lambda m: '<span '
             'class="badge warn"></span> NOT VERIFIED in PostgreSQL',
             'elements differ'),
            ('on_machines', r'<span class="badge warn">NOT SETTLED in part'
             r'</span>', lambda m: '<span class="badge warn"></span> NOT '
             'SETTLED in part', 'elements differ'),
            ('on_machines', r'<b>NOT VERIFIED in PostgreSQL</b>:', lambda m:
             'NOT VERIFIED in PostgreSQL:', 'elements differ'),
            ('on_machines', r'<b>NOT SETTLED in part</b>:', lambda m:
             'NOT SETTLED in part<b>:</b>', 'elements differ'),
            ('on_machines', r'<span class="loc">([^<]*)</span> <span class="'
             r'enc">', lambda m: '<span class="loc"></span> <span class="enc">'
             + m.group(1) + ' ', 'elements differ'),
            # A not-done box, a
            # tile or a group's box styled as something else; the tab's
            # title; a tooltip; a value twice or padded; two values of a
            # part swapped; a value moved to the next part.
            ('on_machines', r'(<div class="nd")>',
             lambda m: '<div class="hint">',
             'elements differ'),
            ('on_machines', r'(<div class="nd")>',
             lambda m: '<div class="none">',
             'elements differ'),
            ('on_machines', r'(<div class="nd")>',
             lambda m: '<div class="sub0">',
             'elements differ'),
            ('on_machines', r'class="tile red"', lambda m:
             'class="tile green"', 'elements differ'),
            ('on_machines', r'class="tile yellow"', lambda m: 'class="tile"',
             'elements differ'),
            ('on_machines_unreported', r'class="tile yellow"', lambda m:
             'class="tile green"', 'elements differ'),
            ('on_machines', r'class="tile green"', lambda m:
             'class="tile red"', 'elements differ'),
            # A box at 0 left out; a box at 0 in red or yellow.
            ('on_machines', r'<div class="tile green" data-l="far".*?</div>',
             lambda m: '', 'calls for'),
            ('on_machines', r'class="tile green" data-l="refused"', lambda m:
             'class="tile red" data-l="refused"', 'elements differ'),
            ('on_machines', r'class="tile green" data-l="far"', lambda m:
             'class="tile yellow" data-l="far"', 'elements differ'),
            # The head: the title, when it was written, its words.
            ('on_machines', r'(<h1 data-part="h1">)[^<]*', lambda m:
             m.group(1) + 'Nothing to reindex', "part 'h1' says"),
            ('on_machines', r'(data-d="generated">)[^<]*', lambda m:
             m.group(1) + 'today', 'generated shows'),
            ('on_machines', r'<span data-t="">Generated:', lambda m:
             '<span data-t="">Checked:', 'label'),
            ('on_machines', r'<div class="sumh" data-part="summary">Summary'
             r'</div>', lambda m: '', 'calls for'),
            ('on_machines', r'<title>[^<]*</title>', lambda m: '<title>No '
             'change: nothing to reindex</title>', 'the title'),
            ('on_machines', r'<p class="disc"', lambda m: '<p title="Nothing '
             'changed" class="disc"', "the attribute 'title'"),
            # The same, after the element's own attribute.
            ('on_machines', r'<p class="disc"', lambda m: '<p class="disc" '
             'title="Nothing changed"', "the attribute 'title'"),
            ('on_machines', r'<div class="gap">', lambda m:
             '<div class="hint">', 'elements differ'),
            ('on_machines', r'<span data-p="step11/counts/changed">[^<]*'
             r'</span>', lambda m: m.group(0) * 2, 'says'),
            ('on_machines', r'(<span data-p="step11/counts/changed">)([^<]*)',
             lambda m: m.group(1) + ' ' + m.group(2) + ' ', 'shows'),
            ('on_machines', r'(<span data-p="step11/counts/changed">[^<]*'
             r'</span>)(</b>.*?<b>)', lambda m: m.group(2) + m.group(1),
             'holds'),
            ('on_machines_no_bangs', r'(data-p="compared/tags#0/status" '
             r'data-v="[^"]*">)NOT VERIFIED',
             lambda m: m.group(1) + 'VERIFIED', 'says'),
            ('on_machines_no_bangs', r'(data-p="compared/tags#0/status" '
             r'data-v="[^"]*">)NOT VERIFIED',
             lambda m: m.group(1) + 'SIGNATURE GOOD', 'says'),
            # The parts only rare data reaches, each broken.
            ('machines, a locale not measured', r'class="tile red" data-l="'
             r'not compared"', lambda m: 'class="tile green" data-l="not '
             'compared"',
             'elements differ'),
            ('machines, a run of strings named by their bytes', r'(<code>bytes '
             r'80\.\.)85', lambda m: m.group(1) + '86', 'group 0 said'),
            ('machines, a run of strings named by their bytes', r'<span class='
             r'"ch">(<code>bytes 80)', lambda m: '<span>' + m.group(1),
             'elements differ'),
            ('tags, a sample of the characters', r'<p class="hint">A sample: '
             r'the first 60', lambda m: '<p class="hint">A sample: the first '
             '59', 'step 2 differ#0 said'),
            ('tags, a sample of the characters', r'<p class="hint">(A sample: '
             r'the first 60 that draw as a character\.</p>)', lambda m:
             '<p class="more">' + m.group(1), 'elements differ'),
            ('tags, a sample of the characters', r'and 13 more, all listed',
             lambda m: 'and 12 more, all listed', 'step 2 differ#0 said'),
            ('tags, a sample of the characters', r'<p class="more">(and 13 '
             r'more, all listed)', lambda m: '<p class="hint">' + m.group(1),
             'elements differ'),
            # A block a browser closes an open <p> before, inside one.
            ('on_tags', r'(<p[ >][^<]*)', lambda m: m.group(1)
             + '<li></li>', r'a <li> inside a <p>'),
            ('on_tags', r'(<p[ >][^<]*)', lambda m: m.group(1)
             + '<summary></summary>', r'a <summary> inside a <p>'),
            ('on_tags', r'(<p[ >][^<]*)', lambda m: m.group(1)
             + '<div></div>', r'a <div> inside a <p>'),
            ('on_tags', r'(<p[ >][^<]*<span[^>]*>)', lambda m: m.group(1)
             + '<div></div>', r'a <div> inside a <p>'),
            # A class the page is not written with; a fixed attribute
            # changed; a part inside another; a marked value outside
            # every part.
            ('on_tags', r'<p class="hint"', lambda m: '<p class="hint foo"',
             r"with the class 'hint foo'"),
            ('on_tags', r'<meta charset="utf-8">',
             lambda m: '<meta charset="latin1">', r"<meta charset='latin1'>"),
            ('on_tags', r'data-part="sub">', lambda m: m.group(0)
             + '<span data-part="h1"></span>',
             r"the part 'h1' inside another part"),
            ('on_tags', r'<main>', lambda m: '<main><span data-p="pair/old">'
             'glibc-2.28</span>', r"words outside every part: 'glibc-2.28'"),
            # A <p> right in a table; a part left out; a part moved to
            # the end of the section before (one with no label: a part
            # with one is refused first by its label's section).
            ('on_rules', r'<table>', lambda m: '<table><p></p>',
             r'a <p> inside a <table>'),
            ('on_tags', r'<h3 data-part="added:machines head">On the '
             r'machines \(what each machine measured\)</h3>', lambda m: '',
             r"elements differ from what the data calls for at \d+ "
             r".*, not \[\('<', 'h3', '', None, None\)"),
            ('on_tags', r'(</div></details>)(<details class="sec" open>'
             r'<summary><h2>How this was compared</h2></summary><div '
             r'class="secb">)(<h4 data-part="how:machines head">Machines'
             r'</h4>)', lambda m: m.group(3) + m.group(1) + m.group(2),
             r"elements differ from what the data calls for at \d+ "
             r"\(part 'how:machines head'\)"),
            # 24.4-3b-2, the LC_CTYPE section, one break at a time.
            ('ctype, every kind', r'<li><span class="ch"><span class="g">A'
             r'</span> <code>U\+0041</code>.*?</li>', lambda m: '',
             r'group ctype#\d+ said'),
            ('ctype, every kind', r'(<span class="what">)73 character',
             lambda m: m.group(1) + '74 character', r'group ctype#\d+ said'),
            ('ctype, every kind', r'(byte FD</code>: )no class -&gt; letter',
             lambda m: m.group(1) + 'letter -&gt; no class',
             r'group ctype#\d+ said'),
            ('ctype, every kind', r'<details class="card" data-w="[^"]*">'
             r'<summary><span[^>]*>The title of use_error_both</span>.*?'
             r'</details>', lambda m: '', 'placed'),
            ('ctype, every kind', r'(<h2>Other changes the run found</h2>'
             r'</summary><div class="secb">)', lambda m: m.group(1)
             + '<details class="card" data-w="warnings/step11/items#%d" '
             'data-part="card:warnings/step11/items#%d"><summary><span '
             'data-p="warnings/step11/items#%d/title">The title of '
             'ctype_characters_changed 0</span></summary><pre data-p="'
             'warnings/step11/items#%d/text">The text of '
             'ctype_characters_changed 0.</pre></details>' % ((list(
                 rd.KINDS).index('ctype_characters_changed'),) * 4),
             'placed'),
            ('ctype, every kind', r'(<details class="grp" data-part="'
             r'ctype#\d+">.*?</details>(?=<details class="grp" data-part='
             r'"ctype#))(<details class="grp" data-part="ctype#\d+">.*?'
             r'</details>(?=<details class="grp" data-part="ctype#))',
             lambda m: m.group(2) + m.group(1),
             'groups of character rules shown'),
            ('ctype, every kind', r'(<details class="grp" data-part="'
             r'ctype#\d+">.*?</details>)(?=<details class="card")(.*?'
             r'<h2>Other changes the run found</h2></summary><div class="'
             r'secb">)', lambda m: m.group(2) + m.group(1),
             r'group ctype#\d+ shown under'),
            ('on_machines_no_bangs',
             r'<div class="nd" data-part="ctype:nd:warnings/'
             r'step11">.*?</div>', lambda m: '',
             'warnings/step11/state not shown once'),
            ('ctype, none', r'(data-e="ctype">)\(none\)', lambda m:
             m.group(1) + '(none among the locales compared)', 'empty'),
            ('ctype, earlier format', r'(data-d="ctype earlier format">)'
             r'Character', lambda m: m.group(1) + 'Xharacter',
             'worked out'),
            ('on_tags', r'<main>', lambda m: '<main>\n', None))
        def parted(rx):
            # 24.4-3a-2: a start tag may carry its data-part last; a group
            # and a part of step 2's rules are kinds of part.
            rx = re.sub(r'data-grp="', 'data-part="grp#', rx)
            rx = re.sub(r'data-s2="', 'data-part="s2:', rx)
            rx = rx.replace('">', '"(?: data-part="[^"]*")?>')
            return re.sub(r'<(\w+)>', r'<\1(?: data-part="[^"]*")?>', rx)

        def renamed(f):
            return lambda m: re.sub(r'data-s2="', 'data-part="s2:', re.sub(
                r'data-grp="', 'data-part="grp#', f(m)))
        fab = dict(self.fabricated())
        for n, (base, rx, repl, why) in enumerate(cases):
            with self.subTest(n=n, rx=rx):
                r = (getattr(self, base)() if base.startswith('on_')
                     else copy.deepcopy(fab[base]))
                page = report_html.render(r)
                broken, k = re.subn(parted(rx), renamed(repl), page, count=1,
                                    flags=re.S)
                self.assertEqual(k, 1)
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(broken)
                if why is None:
                    _harness.report_page_held(path, r)
                else:
                    with self.assertRaisesRegex(AssertionError, why):
                        _harness.report_page_held(path, r)

    # 24.4-3b-2: the locales whose character rules changed.
    CT = ('Locales whose character rules changed (LC_CTYPE, measured on '
          'both machines)')

    def ctype_run(self):
        """on_every_kind with every kind of group the LC_CTYPE section
        draws: two of characters (UTF-8), of bytes and of characters
        (EUC), one of byte sequences (EUC) and one (UTF-8); among them
        characters the old machine classified, new ones that are now
        letters, punctuation or another class, a list past the 60 the
        page draws, a group with no new character and one with none
        classified, two bytes in a group, two sequences. Not passed by
        held()."""
        r = self.on_every_kind()
        items = r['warnings']['step11']['items']
        kinds = [w['kind'] for w in items]
        c = r['step11']['checks']['ctype']

        def char(cp, classified, new='alpha', upper=None):
            x = {'chars': [cp], 'classified': classified,
                 'classes': {'old': ['punct'] if classified else [],
                             'new': [new]}}
            return x
        many = [f'U+{0x4E00 + k:04X}' for k in range(70)]
        c['character_groups'] = [
            {'names': ['aa_DJ.utf8', 'xx_XX.utf8'], 'changes': [
                char('U+0282', True), char('U+0300', False, 'punct'),
                {'chars': many, 'classified': False,
                 'classes': {'old': [], 'new': ['alpha']}},
                char('U+20C0', False, 'print')]},
            {'names': ['yy_YY.utf8'], 'changes': [char('U+0041', True)]}]
        c['byte_groups'] = [
            {'names': ['de_DE', 'fr_FR'], 'changes': [
                {'bytes': ['A0', 'FD'],
                 'classes': {'old': [], 'new': ['alpha']}}]},
            {'names': ['ru_RU'], 'changes': [
                {'bytes': ['B3'], 'classes': {'old': ['alpha'],
                                              'new': []}}]}]
        c['euc']['character_groups'] = [
            {'names': ['ja_JP', 'ko_KR'],
             'changes': [char('U+3000', False, 'punct'),
                         char('U+3001', True)]},
            {'names': ['zh_CN'], 'changes': [char('U+3002', False)]}]
        c['utf8']['names'] = ['aa_DJ.utf8', 'xx_XX.utf8']
        enc2 = [{'encoding': 'EUC-JP', 'names': ['ja_JP']},
                {'encoding': 'EUC-KR', 'names': ['ko_KR']}]
        seq2 = [{'bytes': 'A1 A2', 'old': 'U+3001', 'new': 'U+3002'},
                {'bytes': 'C3 A9', 'old': 'U+00E9', 'new': 'U+00EA'}]
        data = {
            'ctype_characters_changed': [
                {'count': 73, 'classified': [
                    {'character': 'U+0282',
                     'change': 'gains the capital \ua7c5 (U+A7C5)'}]},
                {'count': 1, 'classified': [
                    {'character': 'U+0041', 'change': 'leaves [[:upper:]]'}]}],
            'ctype_bytes_changed': [
                {'bytes': [{'byte': 'A0', 'change': 'no class -> letter'},
                           {'byte': 'FD', 'change': 'no class -> letter'}]},
                {'bytes': [{'byte': 'B3', 'change': 'letter -> no class'}]}],
            'euc_characters_changed': [
                {'groups': enc2, 'count': 2, 'classified': [
                    {'character': 'U+3001', 'change': 'joins [[:punct:]]'}]},
                {'groups': [{'encoding': 'GB2312', 'names': ['zh_CN']}],
                 'count': 1, 'classified': []}],
            'euc_sequences_changed': [{'groups': enc2, 'sequences': seq2}],
            'utf8_changed': [{'sequences': seq2}]}
        out = []
        for w in items:
            if w['kind'] not in data:
                out.append(w)
                continue
            for j, d in enumerate(data[w['kind']]):
                out.append(dict(w, data=d,
                                title=f'The title of {w["kind"]} {j}',
                                text=f'!! The text of {w["kind"]} {j}.'))
        r['warnings']['step11']['items'] = out
        self.assertEqual(len(out), len(kinds) + 3)
        return r

    def ctype_section(self, page):
        """The LC_CTYPE section of the text of a page, from its title to
        the next section's."""
        return page[page.index(self.CT):page.index(
            "Sort rule changes in glibc's locale files (likely cause")]

    def test_the_ctype_groups(self):
        """Each warning of the character rules step 11 drew (ctype_run),
        as a group in step 11's order: closed, how many locales and
        how many characters, bytes or byte sequences, from the data; open,
        the locales, the characters the old machine classified with their
        change, the others by what they are now (each heading only over
        something), a list past 60 as a sample with the rest in the
        characters file; a byte as step 11 prints it, with who reads it;
        each sequence with the character before and after. None of them is
        a card."""
        import report_html
        r = self.ctype_run()
        page = self.page(r, load=False)
        sec = self.ctype_section(page)
        html_page = report_html.render(r)
        closed = [re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ',
                                                            m))).strip()
                  for m in re.findall(
                      r'<details class="grp" data-part="ctype#\d+">'
                      r'<summary>(.*?)</summary>', html_page)]
        self.assertEqual(closed, [
            '2 locales a UTF8 database can use 73 character(s) get another '
            'upper case, lower case or class',
            '1 locales a UTF8 database can use 1 character(s) get another '
            'upper case, lower case or class',
            '2 locale(s) of one byte per character 2 byte(s) get another '
            'upper case, lower case or class',
            '1 locale(s) of one byte per character 1 byte(s) get another '
            'upper case, lower case or class',
            '2 locale(s) an EUC database can use (EUC-JP, EUC-KR) 2 byte '
            'sequence(s) now read as another character',
            '2 locale(s) an EUC database can use (EUC-JP, EUC-KR) 2 '
            'character(s) get another upper case, lower case or class',
            '1 locale(s) an EUC database can use (GB2312) 1 character(s) '
            'get another upper case, lower case or class',
            '2 locale(s) of UTF-8 2 byte sequence(s) now read as another '
            'character'])
        # In step 11's order: the warnings' own.
        drawn = [i for i, w in enumerate(r['warnings']['step11']['items'])
                 if w['kind'] in report_html.CTYPE_DRAWN]
        self.assertEqual(re.findall(r'data-part="ctype#(\d+)"', html_page),
                         [str(i) for i in drawn])
        self.assertIn('The 2 locale(s) aa_DJ.utf8 xx_XX.utf8 Rules changed: '
                      '1 character(s) the old machine already classified '
                      '\u0282 U+0282 LATIN SMALL LETTER S WITH HOOK: gains '
                      'the capital \ua7c5 (U+A7C5) New: 72 character(s) the '
                      'old machine did not classify 70 now letters, 1 now '
                      'punctuation, 1 now other. Letters: \u4e00 U+4E00',
                      sec)
        self.assertIn('A sample: the first 60 that draw as a character. '
                      'and 10 more, all listed in '
                      f'measured_order_characters.{BPAIR}.tsv Punctuation: '
                      '\u25cc\u0300 U+0300 Other: \u20c0 U+20C0', sec)
        # No heading over nothing: the second group has no new character.
        self.assertIn('The 1 locale(s) yy_YY.utf8 Rules changed: 1 '
                      'character(s) the old machine already classified A '
                      'U+0041 LATIN CAPITAL LETTER A: leaves [[:upper:]] 2 '
                      'locale(s) of one byte', sec)
        # A byte as step 11 prints it, no character drawn (Pablo,
        # 2026-12-02), and who reads it in step 11's words.
        import locale_order
        self.assertIn('The 2 locale(s) de_DE fr_FR '
                      + locale_order.BYTES_READ_BY + '. byte A0: no class '
                      '-> letter byte FD: no class -> letter', sec)
        self.assertNotIn('\u00fd', sec)
        self.assertIn('The 2 locale(s) EUC-JP: ja_JP EUC-KR: ko_KR Rules '
                      'changed: 1 character(s) the old machine already '
                      'classified \u3001 U+3001 IDEOGRAPHIC COMMA: joins '
                      '[[:punct:]] New: 1 character(s) the old machine did '
                      'not classify 1 now punctuation. Punctuation: U+3000 '
                      'IDEOGRAPHIC SPACE 1 locale(s) an EUC', sec)
        self.assertIn('A1 A2: \u3001 U+3001 IDEOGRAPHIC COMMA \u2192 \u3002 '
                      'U+3002 IDEOGRAPHIC FULL STOP C3 A9: \u00e9 U+00E9 '
                      'LATIN SMALL LETTER E WITH ACUTE \u2192 \u00ea U+00EA '
                      'LATIN SMALL LETTER E WITH CIRCUMFLEX', sec)
        self.assertIn('2 locale(s) of UTF-8 2 byte sequence(s) now read as '
                      'another character The 2 locale(s) aa_DJ.utf8 '
                      'xx_XX.utf8 A1 A2', sec)
        for kind in report_html.CTYPE_DRAWN:
            self.assertNotIn(f'The title of {kind}', page)
            self.assertNotIn(f'The text of {kind}', page)
        self.assertTrue(sec.startswith(
            self.CT + ' upper(), lower(), initcap(), ILIKE, regular '
            'expressions and full-text search can give other results after '
            'the upgrade for text that holds these characters, and so can '
            'indexes, CHECK constraints and generated columns built on '
            'them. Open a group to see what changes.'), sec[:300])

    def test_the_ctype_cards(self):
        """The cards of upper(), lower() and ILIKE of class "change", the
        whole family, in the LC_CTYPE section, in step 11's order, after
        its groups; none under "Other changes the run found"."""
        r = self.ctype_run()
        page = self.page(r, load=False)
        sec = self.ctype_section(page)
        family = ('use_error_new', 'use_error_both', 'use_error_moved',
                  'use_error_any_db', 'use_error_one_side',
                  'use_error_partial', 'use_wrong_result', 'use_back_changed')
        want = [w['kind'] for w in r['warnings']['step11']['items']
                if w['kind'] in family]
        self.assertEqual(len(want), len(family))
        got = re.findall(r'The title of (use_\w+) ', sec)
        self.assertEqual(got, want)
        self.assertGreater(sec.index('The title of use_'),
                           sec.index('2 locale(s) of UTF-8'))
        other = page[page.index('Other changes the run found'):
                     page.index('Not verified What this run')]
        self.assertNotIn('The title of use_', other)

    def test_the_ctype_section_says_what_it_does_not_know(self):
        """Where step 11 did not run or is not reported, or its warnings
        are not reported, the section shows that state and reason; where a
        machine's file of an earlier format left the rules not compared,
        NOT COMPARED and the title of that warning (and under Not verified
        that warning's card, or, without step 11's warnings, an entry of
        its own); where nothing changed, "(none)", or "(none among the
        locales compared)" where something of them was not compared: a
        warning of class "not checked" of those LEFT names (every kind of
        that class is in LEFT or OUTSIDE), or a locale glibc refused or
        whose rules were not checked. Where the section shows a box and
        step 11's warnings are there, the warnings it would draw and the
        cards of upper(), lower() and ILIKE are there as their cards."""
        nxt = " Sort rule changes in glibc's locale files"
        self.assertIn(self.CT + " NOT MEASURED - no machines' files" + nxt,
                      self.page(self.on_tags()))
        r = self.on_machines()
        r['warnings']['step11'] = {
            'state': 'not reported',
            'why': f'step 11 wrote nothing in run.{BPAIR}.sqlite'}
        self.assertIn(self.CT + ' NOT REPORTED - step 11 wrote nothing in '
                      f'run.{BPAIR}.sqlite' + nxt, self.page(r))
        # A box, and step 11's warnings there: those the section would
        # draw and those of upper(), lower() and ILIKE, as their cards.
        import report_html
        q = self.ctype_run()
        q['step11'] = {'state': 'not reported', 'why': 'no file'}
        sec = self.ctype_section(self.page(q, load=False))
        want = [w['title'] for w in q['warnings']['step11']['items']
                if w['kind'] in report_html.CTYPE_DRAWN
                or w['kind'].startswith('use_')
                and w['class'] == 'change']
        self.assertEqual(len(want), 16)
        self.assertTrue(sec.startswith(self.CT + ' NOT REPORTED - no file'),
                        sec[:200])
        self.assertEqual(re.findall(r'The title of \w+(?: \d)?', sec),
                         want)
        # The earlier format: NOT COMPARED with its warning's title.
        r = self.on_machines()
        r['step11']['checks']['ctype'] = {'state': 'earlier format',
                                          'utf8': {'names': []}}
        early = rd.warning_item('x', 'ctype_earlier_format', {'side': 'new'},
                                '!! Character rules (LC_CTYPE) NOT checked: '
                                'the NEW file was written by an earlier '
                                'version.')
        r['warnings']['step11'] = {'state': 'reported', 'items': [early]}
        text = self.page(r, load=False)
        self.assertIn(self.CT + ' NOT COMPARED - ' + early['title'] + nxt,
                      text)
        self.assertEqual(text.count(early['title']), 2)   # and its card
        self.assertNotIn('Which character rules (LC_CTYPE) changed', text)
        r['warnings']['step11'] = {'state': 'not reported', 'why': 'gone'}
        text = self.page(r, load=False)
        self.assertIn('Which character rules (LC_CTYPE) changed '
                      'EARLIER FORMAT', text)
        # Nothing changed.
        r = self.on_machines()
        r['warnings']['step11'] = {'state': 'reported', 'items': []}
        self.assertIn(self.CT + ' (none)' + nxt, self.page(r, load=False))
        r['warnings']['step11']['items'] = [rd.warning_item(
            'x', 'ctype_not_checked',
            {'locales': [{'name': 'sv_SE', 'side': 'new', 'why': 'w'}]},
            '!! Character rules (LC_CTYPE) NOT checked in sv_SE.')]
        self.assertIn(self.CT + ' (none among the locales compared)' + nxt,
                      self.page(r, load=False))
        # Every warning of class "not checked" on the character rules, on
        # upper(), lower() and ILIKE or on a database of another encoding,
        # each alone, and every other kind of that class (OUTSIDE), which
        # leaves nothing of the section; then a locale glibc refused or
        # not checked.
        LEFT = ('use_earlier_format', 'use_partial_unknown',
                'use_back_not_checked', 'use_not_checked',
                'ctype_earlier_format', 'ctype_not_checked', 'euc_same',
                'euc_ascii_same', 'euc_not_checked', 'utf8_one_side',
                'other_encoding')
        OUTSIDE = (
            'same_commit', 'same_tree_machines', 'same_tree',
            'direction_undetermined',
            'signatures_unchecked', 'machine_falls_back_to_tags',
            'sides_read_as_tags', 'code_not_compared',
            'collation_version_unknown', 'machine_entries_skipped',
            'machine_not_checked', 'build_charmaps_unchecked',
            'build_not_checked', 'added_not_at_old', 'added_rules_unknown',
            'c_utf8_no_source', 'rules_not_compared', 'names_untraced',
            'charmaps_not_run', 'charmap_builds_unsettled',
            'charmap_search_not_run', 'charmap_sources_missing',
            'translit_unsettled', 'tag_names_no_release',
            'version_names_no_release', 'same_build',
            'machines_order_undetermined', 'tables_disagree',
            'tables_not_compared', 'tables_not_used', 'partly_measured',
            'measured_in_part', 'charmaps_not_checked',
            'charmaps_machine_not_checked', 'not_measured', 'closing',
            'control_failed', 'control_not_checked', 'money_earlier_format',
            'money_not_checked', 'libc_earlier_format', 'glibc_replaced',
            'libc_not_checked', 'libc_no_process')
        # Every kind of class "not checked" is sorted, once: a new one
        # fails here until it is put in one list or the other.
        every = [k for k, v in rd.KINDS.items() if v[0] == 'not checked']
        self.assertEqual(sorted(LEFT + OUTSIDE), sorted(every))
        for kind in every:
            with self.subTest(kind=kind):
                r['warnings']['step11']['items'] = [
                    {'kind': kind, 'class': 'not checked',
                     'title': f'The title of {kind}', 'data': {},
                     'text': f'!! The text of {kind}.'}]
                self.assertIn(self.CT + (
                    ' (none among the locales compared)' if kind in LEFT
                    else ' (none)') + nxt, self.page(r, load=False))
        # With a group or a card there, a line at the section's end says
        # what "(none among the locales compared)" says alone; never
        # where nothing was left.
        line = ("Some locales' character rules or upper(), lower() and "
                'ILIKE were not compared in full: see Not verified.')
        q = self.ctype_run()
        sec = self.ctype_section(self.page(q, load=False))
        self.assertTrue(sec.endswith(line + ' '), sec[-200:])
        self.assertEqual(sec.count(line), 1)
        q['warnings']['step11']['items'] = [
            w for w in q['warnings']['step11']['items']
            if w['class'] == 'change']
        sec = self.ctype_section(self.page(q, load=False))
        self.assertNotIn('not compared in full', sec)
        self.assertIn('The title of use_error_new', sec)
        # Over cards alone; where to look by what was left: a locale glibc
        # refused is under Locales added and removed; both.
        base = line[:-len('Not verified.')]
        q = self.on_machines()
        card = rd.warning_item('x', 'use_error_new', {'groups': [
            {'encoding': 'EUC-JP', 'names': ['ja_JP']}]}, '!! upper(), '
            'lower() and ILIKE give an ERROR on the new machine.')
        other = {'kind': 'other_encoding', 'class': 'not checked',
                 'title': 'The title of other_encoding', 'data': {},
                 'text': '!! The text of other_encoding.'}
        for items, refused, where in (
                ([card, other], False, 'Not verified.'),
                ([card], True, 'Locales added and removed.'),
                ([card, other], True,
                 'Not verified and Locales added and removed.')):
            with self.subTest(where=where):
                x = copy.deepcopy(q)
                x['warnings']['step11'] = {'state': 'reported',
                                           'items': items}
                if refused:
                    x['step11']['checks']['ctype']['lines']['sv_SE'] = \
                        'refused'
                sec = self.ctype_section(self.page(x, load=False))
                self.assertTrue(sec.endswith(base + where + ' '), sec[-200:])
        # Not where a machine's file of an earlier format left the rules
        # not compared: the box says it whole.
        x = copy.deepcopy(q)
        x['step11']['checks']['ctype'] = {'state': 'earlier format',
                                          'utf8': {'names': []}}
        x['warnings']['step11'] = {'state': 'reported', 'items': [
            rd.warning_item('x', 'ctype_earlier_format', {'side': 'new'},
                            '!! Character rules (LC_CTYPE) NOT checked.'),
            card]}
        sec = self.ctype_section(self.page(x, load=False))
        self.assertNotIn('not compared in full', sec)
        self.assertIn('NOT COMPARED', sec)
        r['warnings']['step11']['items'] = []
        for line in ('refused', 'not checked'):
            with self.subTest(line=line):
                q = copy.deepcopy(r)
                q['step11']['checks']['ctype']['lines']['sv_SE'] = line
                self.assertIn(self.CT + ' (none among the locales compared)'
                              + nxt, self.page(q, load=False))

    def test_every_warning_in_its_section(self):
        """A warning of every kind: each of class "change" once, as its
        card, in its section (the locales gone, the comparison, step 2's,
        the LC_CTYPE section's for upper(), lower() and ILIKE, or "Other
        changes the run found" for every other kind), but those the
        LC_CTYPE section draws as groups (CTYPE_DRAWN), which are their
        group and no card; each of class "not checked" under Not
        verified. And both tables of where
        a warning goes, the page's and the check's, name only kinds of
        class "change"."""
        import report_html
        text = self.page(self.on_every_kind(), load=False)

        def section(kind):
            # Two entries of Not verified name a section by its title (a
            # group step 11 could not settle, what each distro adds or
            # drops): not a heading.
            t = text.replace('Open the group under Locales that sort '
                             'differently.', 'Open the group.').replace(
                'see Gone at, under Locales added and removed.',
                'see Gone at.')
            i = t.index(f'The title of {kind} ')
            heads = [h for h in (
                'Locales added and removed', 'Locales that sort '
                'differently (measured on both machines)', 'Locales whose '
                'character rules changed (LC_CTYPE, measured on both '
                'machines)', "Sort rule "
                "changes in glibc's locale files (likely cause, not "
                'measured)',
                'Other changes the run found', 'Not verified', 'How this was '
                'compared', 'Confirm in PostgreSQL')
                if t.rfind(h, 0, i) >= 0]
            return max(heads, key=lambda h: t.rfind(h, 0, i))
        for kind, where in (
                ('not_on_new_machine', 'Locales added and removed'),
                ('glibc_refused', 'Locales added and removed'),
                ('collation_version_same', 'How this was compared'),
                ('c_utf8_differs', "Sort rule changes in glibc's locale "
                                   'files (likely cause, not measured)'),
                ('charmap_distro_buildable', "Sort rule changes in glibc's "
                                             'locale files (likely cause, '
                                             'not measured)'),
                ('use_error_new', 'Locales whose character rules '
                                  'changed (LC_CTYPE, measured on both '
                                  'machines)'),
                ('use_back_changed', 'Locales whose character rules '
                                     'changed (LC_CTYPE, measured on both '
                                     'machines)'),
                ('libc_stale', 'Other changes the run found'),
                ('same_commit', 'Not verified'),
                ('ctype_not_checked', 'Not verified')):
            with self.subTest(kind=kind):
                self.assertEqual(text.count(f'The title of {kind} '), 1)
                self.assertEqual(section(kind), where)
        # A warning the LC_CTYPE section draws is on the page as its
        # group, not as its card.
        for kind in report_html.CTYPE_DRAWN:
            with self.subTest(kind=kind):
                self.assertNotIn(f'The title of {kind}', text)
                self.assertNotIn(f'The text of {kind}', text)
        self.assertIn('1 locales a UTF8 database can use 1 character(s) get '
                      'another upper case, lower case or class', text)
        # And where the record of how it compared, or of step 2's rules,
        # is not reported: their cards are still in their section (the
        # locales gone, with step 11 not reported: on_machines_unreported).
        step2 = ("Sort rule changes in glibc's locale files (likely "
                 'cause, not measured)')
        for part, kinds in (
                ('compared', (('collation_version_same',
                               'How this was compared'),)),
                ('rules', (('c_utf8_differs', step2),
                           ('charmap_distro_buildable', step2)))):
            r = self.on_every_kind()
            off = {'state': 'not reported', 'why': 'no file'}
            if part == 'compared':
                r['compared'] = off
            else:
                r['step2']['rules'] = off
            text = self.page(r, load=False)
            for kind, where in kinds:
                with self.subTest(part=part, kind=kind):
                    self.assertEqual(text.count(f'The title of {kind} '), 1)
                    self.assertEqual(section(kind), where)
        change = {k for k, v in rd.KINDS.items() if v[0] == 'change'}
        self.assertEqual(len(change), 21)
        for table in (report_html.WARN_HOME, _harness.WARN_HOME):
            self.assertLessEqual(set(table), change)

    def test_other_changes_says_what_it_could_not_hold(self):
        """"Other changes the run found": each warnings block the run did
        not report or run, with its state and reason, since its warnings
        cannot be there; "(none)" only where every block was reported and
        no warning is there. Every section open."""
        r = self.on_tags()
        r['warnings']['step1'] = {
            'state': 'not reported',
            'why': f'step 1 wrote none of its `!!` in run.{PAIR}.sqlite'}
        text = self.page(r)
        self.assertIn(
            "Other changes the run found The warnings of the machines' "
            'files NOT RUN - no --old-node and --new-node The warnings of '
            'the two sides NOT REPORTED - step 1 wrote none of its `!!` in '
            f'run.{PAIR}.sqlite', text)
        self.assertIn('The warnings of the measured order NOT RUN - no '
                      "machines' files "
                      'Not verified', text)
        r = self.on_every_kind()
        r['warnings']['step11']['items'] = [
            x for x in r['warnings']['step11']['items']
            if x['class'] == 'not checked']
        self.assertIn('Other changes the run found (none) Checked, and the '
                      'same on both machines: the decimals of the money type, '
                      'in the 2 locales measured on both. Not verified',
                      self.page(r, load=False))
        import report_html
        page = report_html.render(self.on_tags())
        self.assertEqual(page.count('<details class="sec" open>'), 8)
        self.assertEqual(page.count('<details class="sec"'), 8)

    def test_the_pinned_style_hides_nothing(self):
        """The style every page must carry (_harness.PAGE_STYLE) is one
        style_hides finds nothing in."""
        self.assertEqual(_harness.style_hides(_harness.PAGE_STYLE), [])

    def test_what_not_compared_counts(self):
        """Under step 2's totals, what their "not compared" counts: the
        files of one side only and, the rest, the names step 2's
        warnings give a reason for, a number (held() holds the sum: step
        2's warnings are reported wherever its rules are)."""
        r = self.on_tags()
        t = r['step2']['rules']['totals']
        t.update(names=t['names'] + 1, not_compared=t['not_compared'] + 1)
        # As held() holds it: step 2's warnings name the one left.
        r['warnings']['step2'] = {'state': 'reported', 'items': [
            {'kind': 'rules_not_compared', 'class': 'not checked',
             'title': 'Sort rules of 1 locale not compared',
             'data': {'groups': [{'names': ['xx_YY'], 'why': 'w'}]},
             'text': '!! Sort rules not compared: xx_YY (w).'}]}
        text = self.page(r, load=False)
        self.assertIn('Of the 3 not compared: 2 only at glibc-2.28; 1 not '
                      'compared, each with its reason under Not verified. '
                      'Not compared here', text)
        self.assertIn('Sort rules of 1 locale not compared Sort '
                      'rules not compared: xx_YY (w).',
                      text[text.index('Not verified What this run'):])

    def test_the_state_table_is_closed(self):
        """Every state report_data.held decides is either a record of the
        page's table (_harness.PAGE_STATES, its call in PAGE_STATE_SITES,
        the same states) or in PAGE_NOT_READ, never both; every other record
        of the table is one drawn as one of a list of run_store
        (PAGE_STATES_STORED, the same states); and on the pages built from a
        run and passed by held() (on_machines ... on_unread_none_gone),
        the renderer reads no record of PAGE_NOT_READ and every record of
        PAGE_STATE_SITES that held() decided there; those pages decide every
        record of PAGE_STATE_SITES but the two named below. A call added to
        report_data, a state added to a record of PAGE_STATES, or a record
        of PAGE_NOT_READ the renderer starts reading on those pages is red
        here until the table says what the page does with it."""
        import report_html
        calls = _harness.report_data_state_calls()
        sites = _harness.PAGE_STATE_SITES
        stored = _harness.PAGE_STATES_STORED
        self.assertEqual(set(sites) | set(stored), set(_harness.PAGE_STATES))
        self.assertFalse(set(sites) & set(stored))
        for rec, name in stored.items():
            with self.subTest(record=rec):
                self.assertEqual(set(getattr(rs, name)),
                                 set(_harness.PAGE_STATES[rec]))
        self.assertEqual(len(set(sites.values())), len(sites))
        self.assertFalse(set(sites.values()) & set(_harness.PAGE_NOT_READ))
        self.assertEqual(set(calls), set(sites.values())
                         | set(_harness.PAGE_NOT_READ))
        for rec, key in sites.items():
            with self.subTest(record=rec):
                self.assertIsNotNone(calls[key][2])
                self.assertEqual(set(calls[key][2]),
                                 set(_harness.PAGE_STATES[rec]))
        for rec, states in _harness.PAGE_STATES.items():
            for s, how in states.items():
                self.assertTrue(how in ('done', 'group')
                                or isinstance(how, list), (rec, s))
        # Each value held() decided, by its call, on each page; then what
        # the renderer reads of it.
        by_line = [(a, b, k) for k, (a, b, _) in calls.items()]

        def key_of(line, path):
            hit = [k for a, b, k in by_line if a <= line <= b]
            if len(hit) > 1:     # one call, a loop: its where spelt out
                hit = [k for k in hit if k[1] == '.'.join(map(str, path))]
            self.assertEqual(len(hit), 1, (line, path, hit))
            return hit[0]

        def path_of(where):
            out = []
            for m in re.finditer(r"\.?([^.\[\]]+)|\[(\d+)\]|\[('(?:[^'\\]"
                                 r"|\\.)*'|\"(?:[^\"\\]|\\.)*\")\]", where):
                out.append(m.group(1) if m.group(1) is not None else
                           int(m.group(2)) if m.group(2) is not None else
                           ast_literal(m.group(3)))
            return tuple(out)
        import ast
        ast_literal = ast.literal_eval
        decided = []
        real_stated, real_one_of = rd._stated, rd._one_of

        def stated(where, obj, states, check):
            p = path_of(where)
            decided.append((key_of(sys._getframe(1).f_lineno, p),
                            p + ('state',)))
            return real_stated(where, obj, states, check)

        def one_of(where, value, allowed):
            f = sys._getframe(1)
            if f.f_code.co_name != '_stated':
                p = path_of(where)
                decided.append((key_of(f.f_lineno, p), p))
            return real_one_of(where, value, allowed)
        reads = set()

        class D(dict):
            def __init__(self, d, p):
                super().__init__({k: wrap(v, p + (k,)) for k, v in d.items()})
                self.p = p

            def __getitem__(self, k):
                reads.add(self.p + (k,))
                return super().__getitem__(k)

            def get(self, k, *a):
                reads.add(self.p + (k,))
                return super().get(k, *a)

            def items(self):
                reads.update(self.p + (k,) for k in self.keys())
                return super().items()

            def values(self):
                reads.update(self.p + (k,) for k in self.keys())
                return super().values()

        class L(list):
            def __init__(self, x, p):
                super().__init__(wrap(v, p + (i,)) for i, v in enumerate(x))
                self.p = p

            def __getitem__(self, i):
                for j in (range(len(self))[i] if isinstance(i, slice)
                          else [i % len(self)]):
                    reads.add(self.p + (j,))
                return super().__getitem__(i)

            def __iter__(self):
                reads.update(self.p + (i,) for i in range(len(self)))
                return super().__iter__()

        def wrap(v, p):
            return (D(v, p) if isinstance(v, dict) else
                    L(v, p) if isinstance(v, list) else v)
        pages = [getattr(self, b)() for b in (
            'on_machines', 'on_machines_unreported', 'on_tags',
            'on_tags_added', 'on_builds', 'on_one_commit', 'on_rules',
            'on_rules_unlisted', 'on_cv_unknown', 'on_unread',
            'on_unread_none_gone')]
        read_by_render, seen = set(), set()
        for r in pages:
            decided.clear()
            with mock.patch.object(rd, '_stated', stated), \
                    mock.patch.object(rd, '_one_of', one_of):
                r = self.loaded(r)
            reads.clear()
            report_html.render(wrap(r, ()))
            for key, p in decided:
                seen.add(key)
                if p in reads:
                    read_by_render.add(key)
        self.assertEqual(read_by_render & set(_harness.PAGE_NOT_READ),
                         set())
        self.assertEqual(set(sites.values()) & seen - read_by_render, set())
        # Those pages decide every record of PAGE_STATE_SITES but these two,
        # measured: a group's naming (a table that changed) and a new
        # locale's spellings (step 2's rows of new locales).
        self.assertEqual(set(sites.values()) - seen, UNSEEN_STATES)

    def on_states(self, change):
        """The machines' report, a second group of step 11 (its first
        finding only, sv_SE renamed xx_YY), and CHANGE(r) applied; not
        passed by held(), which refuses it."""
        r = self.on_machines()
        gs = r['step11']['findings']['groups']
        g = copy.deepcopy(gs[0])
        g['locales'] = {'xx_YY': g['locales'].pop('sv_SE')}
        by = r['step2']['rules_by_name']['locales']['by_name']
        by['xx_YY'] = copy.deepcopy(by['sv_SE'])
        g['findings'] = g['findings'][:1]
        gs.append(g)
        change(r)
        return r

    def test_states_the_page_reads_said_where_they_are(self):
        """A not-done state the page reads is said under Not verified,
        unless a warning there says it, by its data or, where one card
        speaks for the whole run, by its kind alone, or step 11's own
        entry where step 11 did not run, or it is shown in its own part
        only (_harness.PAGE_HOME_ONLY); what a group's compiled sort
        table leaves unknown is that group's NOT SETTLED in part."""
        def table(**st):
            def f(r):
                g = r['step11']['findings']['groups'][1]
                g['sort_table'] = dict({'state': 'changed', 'reason':
                                        'items differ'}, **st)
                if st['step11'] != 'changed':
                    g['found_by'] = 'its sort table alone'
                    g['pairs_by'] = 'none'
            return f

        def nv(text):
            return text[text.index('Not verified What this run'):]
        settled = ('NOT SETTLED in part: xx_YY - ')
        for n, (st, words, gap) in enumerate([
                (dict(step11='changed', naming={'state': 'levels', 'old': 3,
                                                'new': 4}),
                 'which sequences its compiled sort table changed NOT NAMED',
                 'Which sequences its compiled sort table changed: NOT NAMED '
                 '(the line "Its compiled sort table changed" says why).'),
                (dict(step11='changed', naming={'state': 'unread',
                                                'reasons': ['no record']}),
                 'which sequences its compiled sort table changed NOT NAMED',
                 'Which sequences its compiled sort table changed: NOT NAMED '
                 '(the line "Its compiled sort table changed" says why).'),
                (dict(step11='unmeasured', naming={'state': 'record'}),
                 'what its compiled sort table changed NOT MEASURED',
                 'What its compiled sort table changed: NOT MEASURED.'),
                (dict(step11='unmeasured', naming={'state': 'unread',
                                                   'reasons': ['no record']}),
                 'what its compiled sort table changed NOT MEASURED; which '
                 'sequences its compiled sort table changed NOT NAMED',
                 'What its compiled sort table changed: NOT MEASURED. Which sequences its compiled sort table changed: NOT '
                 'NAMED (the line "Its compiled sort table changed" says '
                 'why).')]):
            with self.subTest(n=n):
                text = self.page(self.on_states(table(**st)), load=False)
                self.assertIn('xx_YY (ISO-8859-1) NOT SETTLED in part', text)
                self.assertIn(settled + words + '. Open the group', nv(text))
                self.assertIn('Not settled for this group ' + gap, text)
        # Named, or no levels on one machine: settled, nothing said.
        for st in (dict(step11='changed', naming={
                'state': 'record'}), dict(step11='changed',
                                          reason='no levels on one machine')):
            text = self.page(self.on_states(table(**st)), load=False)
            self.assertNotIn(settled, text)
            self.assertNotIn('xx_YY (ISO-8859-1) NOT SETTLED', text)

        # A locale step 11 could not measure: its entry, unless a card of
        # not_measured names it.
        def unmeasured(card, after=False):
            def f(r):
                r['step11']['verdicts']['zz_ZZ'] = {
                    'verdict': 'unmeasured',
                    'words': 'step 11 could not measure it'}
                r['step11']['counts']['not_measured'] += 1
                self.more_locales(r, 1)
                if card:
                    w = r['warnings']['step11']
                    if w['state'] != 'reported':
                        r['warnings']['step11'] = w = {'state': 'reported',
                                                       'items': []}
                    if after:
                        # Another card of class "not checked" first.
                        w['items'].append(rd.warning_item(
                            'x', 'measured_in_part', {'groups': [{
                                'names': ['xx_YY'], 'side': 'new',
                                'charmap': 'UTF-8', 'count': 1,
                                'examples': ['a']}]},
                            '!! Measured in part: 1 locale(s).'))
                    w['items'].append(rd.warning_item(
                        'x', 'not_measured', {'locales': [{
                            'name': card, 'reason': 'error', 'side': 'both',
                            'why': 'w'}], 'postgres': pg_of(card)},
                            f'!! Could not be measured: {card}'))
            return f
        entry = ('Whether this locale sorts differently: zz_ZZ NOT '
                 'MEASURED - it could not be measured')
        self.assertIn(entry, nv(self.page(self.on_states(unmeasured(None)),
                                          load=False)))
        self.assertIn(entry, nv(self.page(self.on_states(
            unmeasured('yy_YY')), load=False)))
        for after in (False, True):
            text = nv(self.page(self.on_states(unmeasured('zz_ZZ', after)),
                                load=False))
            self.assertNotIn('zz_ZZ NOT MEASURED', text)
            self.assertIn('Could not be measured: zz_ZZ', text)

        # What a distro adds or drops, NOT CHECKED on a tag side: its entry
        # unless a card of sides_read_as_tags names every tag side.
        removed = ('What each distro adds to its locale files or drops NOT '
                   'CHECKED - see Gone at, under Locales added and '
                   'removed.')
        for refs, said in ((None, True), (['glibc-2.28'], True),
                           (['glibc-2.28', 'glibc-2.34'], False)):
            with self.subTest(refs=refs):
                r = self.on_tags()
                r['warnings']['step1'] = {'state': 'reported', 'items': [
                    rd.warning_item('x', 'sides_read_as_tags', {
                        'refs': refs, 'classes': ['tag'] * len(refs),
                        'ask': 'build'}, '!! Read as tags.')]} if refs else {
                            'state': 'not reported', 'why': 'gone'}
                text = nv(self.page(r, load=False))
                self.assertEqual(removed in text, said)

        # Nothing compared: its entry unless a card says so.
        r = self.on_one_commit()
        for st in ('step1', 'step2'):
            r['warnings'][st]['items'] = [
                w for w in r['warnings'][st]['items']
                if w['kind'] != 'same_commit']
        nothing = ('What changed between the two sides NOTHING COMPARED - '
                   'see the top of this page.')
        self.assertIn(nothing, nv(self.page(r)))
        self.assertNotIn(nothing, self.page(self.on_one_commit()))

    def fabricated(self):
        """Each page built here, as (name, report): each report of a
        state no run of the suite prints, passed by held() where held()
        accepts it; a part not done of each kind; what step 11 could not
        settle of a group; the parts of the page only rare data reaches;
        and two members of the lists the page draws that no other page
        built here gives two.
        EachPartOfThePageBroken breaks the first element of each kind it
        meets on them."""
        out = []

        def add(name, base, change=None, load=True):
            r = getattr(self, base)()
            if change:
                change(r)
            out.append((name, self.loaded(r) if load else r))

        def setp(path, value):
            def f(r):
                x = r
                for k in path[:-1]:
                    x = x[k]
                x[path[-1]] = dict(value)
            return f
        nr = {'state': 'not reported', 'why': 'no file'}
        for base in ('on_machines_no_bangs', 'on_cv_unknown_no_bangs',
                     'on_machines', 'on_machines_unreported', 'on_tags',
                     'on_tags_added', 'on_builds', 'on_one_commit',
                     'on_cv_unknown', 'on_rules', 'on_rules_unlisted',
                     'on_unread', 'on_unread_none_gone'):
            add(base, base)

        def one_byte(r):
            # The rules of each byte compared in one locale and the same,
            # beside what else changed.
            c = r['step11']['checks']
            c['ctype']['byte_groups'] = []
            c['ctype']['lines']['sv_SE'] = 'other encoding'
            c['postgres_use']['lines']['sv_SE'] = 'one byte'
            w = r['warnings']['step11']
            w['items'] = [x for x in w['items']
                          if x['kind'] != 'ctype_bytes_changed']
        add('machines, each byte the same', 'on_every_kind', one_byte,
            load=False)
        add('on_every_kind', 'on_every_kind', load=False)
        for what, path in (('step11', ['step11']),
                           ('characters', ['step11', 'characters']),
                           ('note', ['compared', 'note'])):
            add('machines, not reported: ' + what, 'on_machines',
                setp(path, nr))
        # 24.4-3b-2: the LC_CTYPE section, every kind it draws;
        # nothing changed; some locales not compared; the earlier format.
        add('ctype, every kind', 'ctype_run', load=False)
        add('ctype, not reported with its warnings: step11', 'ctype_run',
            setp(['step11'], nr), load=False)

        def items(*its):
            def f(r):
                r['warnings']['step11'] = {'state': 'reported',
                                           'items': list(its)}
            return f
        add('ctype, none', 'on_machines', items(), load=False)
        # A card of upper(), lower() and ILIKE and no group: no "(none)".
        add('ctype, cards only', 'on_machines', items(rd.warning_item(
            'x', 'use_error_new', {'groups': [
                {'encoding': 'EUC-JP', 'names': ['ja_JP']}]},
            '!! upper(), lower() and ILIKE give an ERROR on the new '
            'machine in 1 locale(s).')), load=False)
        add('ctype, none among those compared', 'on_machines', items(
            rd.warning_item('x', 'ctype_not_checked', {'locales': [
                {'name': 'sv_SE', 'side': 'new', 'why': 'w'}]},
                '!! Character rules (LC_CTYPE) NOT checked in sv_SE.')),
            load=False)

        def early(r):
            r['step11']['checks']['ctype'] = {'state': 'earlier format',
                                              'utf8': {'names': []}}
            items(rd.warning_item('x', 'ctype_earlier_format',
                                  {'side': 'new'}, '!! Character rules '
                                  '(LC_CTYPE) NOT checked.'),
                  rd.warning_item('x', 'use_error_new', {'groups': [
                      {'encoding': 'EUC-JP', 'names': ['ja_JP']}]},
                      '!! upper(), lower() and ILIKE give an ERROR on the '
                      'new machine in 1 locale(s).'))(r)
        add('ctype, earlier format', 'on_machines', early, load=False)
        add('machines, charmaps none', 'on_machines',
            lambda r: r['compared']['machines'][0].__setitem__(
                'charmaps', {'state': 'none', 'why': 'none in the file'}))
        add('machines, no SQL file', 'on_machines',
            lambda r: r['step11']['sql'].__setitem__('files', []))
        for what, path in (('compared', ['compared']),
                           ('latest', ['compared', 'latest'])):
            add('tags, not reported: ' + what, 'on_tags', setp(path, nr))
        # Step 2's rules, their characters and Removed, and its `!!`: not
        # reported together (report_data.held).
        add("tags, not reported: step 2's rules", 'on_tags',
            lambda r: [setp(['step2', p], nr)(r)
                       for p in ('rules', 'rules_characters', 'removed')]
            + [setp(['warnings', 'step2'], nr)(r)])
        add('builds, latest with no date', 'on_builds',
            lambda r: r['compared']['latest']['resolved'][0].__setitem__(
                'when', {'state': 'no date'}))
        add('tags, characters not known', 'on_tags',
            lambda r: self.with_rules(r, [
                {'names': ['sv_SE'], 'every_rule': False,
                 'characters': {'state': 'not known',
                                'why': 'its file could not be read'}}],
                [['sv_SE', 'differs', 'no',
                  'not known: its file could not be read']]))
        cps = [0x0001] * 3 + list(range(0x0100, 0x0100 + 70))
        add('tags, a sample of the characters', 'on_tags',
            lambda r: self.with_rules(r, [
                {'names': ['or_IN'], 'every_rule': False,
                 'characters': {'state': 'listed', 'codepoints': cps}}],
                [['or_IN', 'differs', 'no',
                  ' '.join(f'U+{c:04X}' for c in cps)]]))

        far = self.c_far
        add('machines, unchanged as far as measured', 'on_machines', far)
        def no_sql_file(r):
            # Its "also" and the spelling it says, both written here by
            # hand.
            r['step11']['findings']['groups'][0]['locales']['sv_SE'][
                'postgres']['spelling'] = 'sv_SE.ISO-8859-1'
            r['step11']['sql']['not_checked'].append({
                'about': 'order', 'names': ['sv_SE'],
                'why': 'PostgreSQL imports no collation of its encoding, '
                       'ISO-8859-1',
                'also': 'database locale sv_SE.ISO-8859-1'})
        add('machines, a group no SQL file checks', 'on_machines',
            no_sql_file)
        r = self.on_one_commit()
        for st in ('step1', 'step2'):
            r['warnings'][st]['items'] = [
                w for w in r['warnings'][st]['items']
                if w['kind'] != 'same_commit']
        out.append(('one commit, no card says so', self.loaded(r)))
        no_group = self.no_group
        add('machines, no group', 'on_machines', no_group)

        # Two members of each list the page draws that no other page built
        # here gives two: a list cut to its first member changes one of
        # these pages.

        unknown = {'state': 'not known', 'why': 'its file could not be read'}
        add('tags, two groups whose characters are not known', 'on_tags',
            lambda r: self.with_rules(r, [
                {'names': ['or_IN', 'sv_SE'], 'every_rule': False,
                 'characters': dict(unknown)},
                {'names': ['C.UTF-8'], 'every_rule': False,
                 'characters': dict(unknown)}],
                [[n, 'differs', 'no', 'not known: its file could not be read']
                 for n in ('C.UTF-8', 'or_IN', 'sv_SE')]))

        def two_latest(r):
            r['compared'] = builds_run(
                latest=('latest-el8', 'latest-el9'))['compared']
            for x in r['compared']['latest']['resolved']:
                x['when'] = {'state': 'no date'}
        add('builds, two latest with no date', 'on_builds', two_latest)
        add('tags, the collation version unknown on both sides', 'on_tags',
            lambda r: self.no_version(r, 'glibc-2.28', 'glibc-2.34'))

        def two_unread(r):
            ru = r['step2']['rules']
            ru['unread'][1].update(why=['a link on the old machine'],
                                   counted=True)
            ru['totals'].update(names=ru['totals']['names'] + 1,
                                not_compared=ru['totals']['not_compared'] + 1)
        add('machines, two entries not read, both counted', 'on_unread',
            two_unread)

        def two_charmaps(r):
            for x in r['compared']['machines']:
                x['charmaps'] = {'state': 'none', 'why': 'none in the file'}
        add('machines, the charmaps of both none', 'on_machines', two_charmaps)

        # Not passed by held(), which refuses each of these: their
        # change does not keep what held() checks against the rest of the
        # report.

        def all_done(r):
            for st in ('step0', 'step1', 'step2', 'step11'):
                r['warnings'][st] = {'state': 'reported', 'items': []}
            for x in r['compared']['tags']:
                x['status'] = 'good'
            r['step11']['sql']['not_checked'] = []
        add('machines, all done', 'on_machines', all_done, load=False)
        add('machines, all done, far', 'on_machines',
            lambda r: (all_done(r), far(r)), load=False)
        add('machines, none listed', 'on_machines',
            lambda r: r['compared'].__setitem__('machines', []), load=False)
        add('machines, none listed, note not reported', 'on_machines',
            lambda r: (r['compared'].__setitem__('machines', []),
                       setp(['compared', 'note'], nr)(r)), load=False)
        add('every kind, step 0 not reported', 'on_every_kind',
            setp(['warnings', 'step0'], nr), load=False)
        add('machines, no group, all done', 'on_machines',
            lambda r: (no_group(r), all_done(r)), load=False)
        add('machines, no group, two locales not measured', 'on_machines',
            lambda r: self.not_measured(r, ('yy_YY', 'zz_ZZ')), load=False)
        add('machines, no group, two locales refused', 'on_machines',
            lambda r: (no_group(r), self.refused(r, ('xx_XX', 'yy_YY'))),
            load=False)
        add('machines, no group, two locales unchanged as far as measured',
            'on_machines', lambda r: (no_group(r),
                                      self.far(r, ('xx_XX', 'yy_YY'))),
            load=False)
        # Two members too, not passed by held(): step 2 gives no rules
        # for the names not measured, and the verdicts do not give the
        # group the locale added to it.

        def card_two(r):
            names = ('yy_YY', 'zz_ZZ')
            for n in names:
                r['step11']['verdicts'][n] = {
                    'verdict': 'unmeasured',
                    'words': 'step 11 could not measure it'}
            r['step11']['counts']['not_measured'] += len(names)
            self.more_locales(r, len(names))
            w = r['warnings']['step11']
            if w['state'] != 'reported':
                r['warnings']['step11'] = w = {'state': 'reported',
                                               'items': []}
            w['items'].append(rd.warning_item(
                'card_two()', 'not_measured', {'locales': [
                    {'name': n, 'reason': 'error', 'side': 'both',
                     'why': 'w'} for n in names], 'postgres': pg_of(*names)},
                '!! Could not be measured: ' + ', '.join(names)))
        add('machines, a card names two locales not measured', 'on_machines',
            card_two, load=False)

        def two_encodings(r):
            g = r['step11']['findings']['groups'][0]
            v = copy.deepcopy(g['locales']['sv_SE'])
            v['codeset'] = {'old': 'UTF-8', 'new': 'UTF-8'}
            g['locales']['sv_SE.utf8'] = v
            by = r['step2']['rules_by_name']['locales']['by_name']
            by['sv_SE.utf8'] = copy.deepcopy(by['sv_SE'])
        add('machines, a group of two encodings', 'on_machines',
            two_encodings, load=False)

        def table(**st):
            def f(r):
                g = r['step11']['findings']['groups'][1]
                g['sort_table'] = dict({'state': 'changed', 'reason':
                                        'items differ'}, **st)
                if st['step11'] != 'changed':
                    g['found_by'] = 'its sort table alone'
                    g['pairs_by'] = 'none'
            return f
        out.append(('machines, a table not measured nor named', self.on_states(
            table(step11='unmeasured', naming={'state': 'unread',
                                               'reasons': ['no record']}))))
        out.append(('machines, a table not named by levels', self.on_states(
            table(step11='changed', naming={'state': 'levels', 'old': 3,
                                            'new': 4}))))

        def unmeasured(r):
            r['step11']['verdicts']['zz_ZZ'] = {
                'verdict': 'unmeasured',
                'words': 'step 11 could not measure it'}
            r['step11']['counts']['not_measured'] = 1
            self.more_locales(r, 1)
        out.append(('machines, a locale not measured',
                    self.on_states(unmeasured)))

        def bytes_run(r):
            mv = r['step11']['findings']['groups'][0]['findings'][0]
            mv.update(count=6, characters=0, other_strings=6,
                      runs=[['bytes 80', 'bytes 85']])
        add('machines, a run of strings named by their bytes', 'on_machines',
            bytes_run, load=False)
        return out

    def test_written_beside_the_database(self):
        """main(): the page beside the run's database, nothing printed; a
        run read() refuses gives exit 1, why on stderr, and no page nor
        .partial; a wrong call, exit 2."""
        import contextlib
        import io
        import report_html
        step2_files(self.d)
        db = run_db(args(self.d))
        path = os.path.join(self.d, f'report.{PAIR}.html')
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(page_main([db]), 0)
        self.assertEqual((out.getvalue(), err.getvalue()), ('', ''))
        self.assertEqual(sorted(n for n in os.listdir(self.d)
                                if n.startswith('report.')),
                         [f'report.{PAIR}.html'])
        _harness.report_page_held(path, rd.read(db))
        os.remove(path)
        real = rd.build
        err = io.StringIO()
        with mock.patch.object(rd, 'build', lambda a: dict(
                real(a), step11={'state': 'not yet run'})), \
                contextlib.redirect_stderr(err):
            self.assertEqual(report_html.main([db]), 1)
        self.assertIn('error: cannot write', err.getvalue())
        self.assertEqual([n for n in os.listdir(self.d)
                          if n.startswith('report.')], [])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(report_html.main([]), 2)
            self.assertEqual(report_html.main([db, db]), 2)
            self.assertEqual(report_html.main([path]), 2)


class ThePageOfARunThatDidNotEnd(_Folder):
    """report_html.py by hand on the database of a run that did not get to
    its end: the page opens with a box that says so, with why where the run
    stopped; none where it ended, nor under audit.sh."""

    def box(self, change):
        import sqlite3
        import report_html
        step2_files(self.d)
        db = run_db(args(self.d))
        with contextlib.closing(sqlite3.connect(db)) as c:
            c.execute(change)
            c.commit()
        self.assertEqual(report_html.main([db]), 0)
        with open(os.path.join(self.d, f'report.{PAIR}.html'),
                  encoding='utf-8') as f:
            page = f.read()
        got = re.findall(r'<div class="banner" data-part="not ended">(.*?)'
                         r'</div>', page, re.S)
        return [html.unescape(re.sub(r'<[^>]+>', '|', x)) for x in got]

    def test_each_way_a_run_ended(self):
        self.assertEqual(self.box('UPDATE outcome SET began = began'), [
            '|The run this is from did not get to its end, or has not '
            'yet: it was cut\nshort with no reason written, or is still '
            'running.|'])
        self.assertEqual(self.box(
            "UPDATE outcome SET state = 'stopped', code = 7, "
            "why = 'error: a < b'"), [
            '|The run this is from stopped before its end (exit code '
            '7). Why:\nerror: a < b|'])
        self.assertEqual(self.box(
            "UPDATE outcome SET state = 'ended', code = 0"), [])


class _Elements(html.parser.HTMLParser):
    """Each element of a page: its tag, attributes, start and end tag
    spans (offsets in the page), depth, and what tells it apart from
    another element: the kind of part it is in (its data-part, numbers
    taken out, or 'frame' outside every part) and its place there (the
    tags from that part's root down to it)."""

    def __init__(self, text):
        super().__init__(convert_charrefs=False)
        self.lines = [0]
        for ln in text.split('\n')[:-1]:
            self.lines.append(self.lines[-1] + len(ln) + 1)
        self.stack, self.out = [], []

    def at(self):
        ln, col = self.getpos()
        return self.lines[ln - 1] + col

    def handle_starttag(self, tag, attrs):
        if tag == 'meta':
            return
        a = dict(attrs)
        s = self.at()
        part = next((x['part'] for x in reversed(self.stack) if x['part']),
                    None)
        kind = (re.sub(r'#\d+', '#', a['data-part']) if 'data-part' in a
                else part[0] if part else 'frame')
        path = '/'.join([x['tag'] for x in self.stack
                         if part is None or x['depth'] >= part[1]] + [tag])
        self.stack.append({
            'tag': tag, 'a': a, 's': (s, s + len(self.get_starttag_text())),
            'kind': kind, 'path': path, 'depth': len(self.stack),
            'part': (kind, len(self.stack)) if 'data-part' in a else None})

    def handle_endtag(self, tag):
        if tag == 'meta':
            return
        node = self.stack.pop()
        self.assertTag(node, tag)
        s = self.at()
        node['e'] = (s, s + len(f'</{tag}>'))
        self.out.append(node)

    @staticmethod
    def assertTag(node, tag):
        if node['tag'] != tag:
            raise AssertionError(f'<{node["tag"]}> closed by </{tag}>')


class EachPartOfThePageBroken(_Folder):
    """24.4-3a-2: every page TheSummaryPage.fabricated() builds, each
    element broken one way at a time, and each broken page refused by
    _harness.report_page_held: its class changed, dropped or added; its
    tag changed; the word after it moved into it, or its last word out of
    it; its words moved out (emptied); its tags taken off (unwrapped);
    swapped with the element beside it (a tag changed only among
    TAGS). Of the elements of one kind of part, at one place in it, with
    one set of classes, the first met on the pages is broken; the
    <style> and the <title> are held by their own checks, not broken
    here. Three changes no reader sees each pass: blanks
    between two blocks, an element's attributes or its classes in another
    order. How many kinds of part and elements it broke is counted."""

    TAGS = {'span': 'b', 'b': 'span', 'p': 'div', 'div': 'p', 'h4': 'h3',
            'h3': 'h4', 'td': 'th', 'th': 'td', 'code': 'span', 'li': 'li',
            'pre': 'p', 'summary': 'summary', 'h1': 'h2'}
    OTHER = ('hint', 'ok', 'warn', 'bad', 'nd', 'none')

    def held(self, r, page):
        """Whether the check passes PAGE as the page of R."""
        path = os.path.join(self.d, f'report.{PAIR}.html')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(page)
        try:
            _harness.report_page_held(path, r)
            return True
        except AssertionError:
            return False

    def broken(self, page, n, nxt):
        """(how, page) for each way element N is broken; NXT the element
        right after it at its level, or None."""
        (s0, s1), (e0, e1) = n['s'], n['e']
        st = page[s0:s1]
        out = []
        cls = n['a'].get('class')
        if cls is not None:
            first = cls.split()[0]
            other = next(x for x in self.OTHER if x != first)
            out.append(('class changed', page[:s0] + st.replace(
                f'class="{cls}"', 'class="%s"' % cls.replace(first, other, 1),
                1) + page[s1:]))
            out.append(('class dropped', page[:s0] + st.replace(
                f' class="{cls}"', '', 1) + page[s1:]))
        else:
            out.append(('class added', page[:s0] + st.replace(
                '<' + n['tag'], '<' + n['tag'] + ' class="hint"', 1)
                + page[s1:]))
        new = self.TAGS.get(n['tag'])
        if new and new != n['tag'] and n['kind'] != 'frame':
            out.append(('tag changed', page[:s0] + '<' + new
                        + st[1 + len(n['tag']):] + page[s1:e0] + f'</{new}>'
                        + page[e1:]))
        after = re.match(r'(\s*)([^<\s]+)', page[e1:])
        if after:
            out.append(('word after moved in', page[:e0] + after.group(1)
                        + after.group(2) + page[e0:e1]
                        + page[e1 + after.end():]))
        inner = page[s1:e0]
        last = re.search(r'(\s+)([^<\s]+)(\s*)$', inner)
        if last and '<' not in inner[last.start():]:
            out.append(('last word moved out', page[:s1]
                        + inner[:last.start()] + page[e0:e1] + last.group(1)
                        + last.group(2) + page[e1:]))
        if inner.strip() and '<' not in inner:
            out.append(('emptied', page[:s1] + page[e0:e1] + ' ' + inner
                        + page[e1:]))
        if n['kind'] != 'frame' or n['tag'] not in ('html', 'head', 'body'):
            out.append(('unwrapped', page[:s0] + inner + page[e1:]))
        if nxt is not None and not page[e1:nxt['s'][0]].strip():
            (t0, _), (_, t3) = nxt['s'], nxt['e']
            out.append(('swapped with the next', page[:s0] + page[t0:t3]
                        + page[e1:t0] + page[s0:e1] + page[t3:]))
        return out

    def test_every_element_broken_every_way(self):
        import report_html
        maker = TheSummaryPage('fresh')
        maker.d = self.d
        fab = maker.fabricated()
        seen, kinds, passed, cases = set(), set(), [], 0
        for name, r in fab:
            page = report_html.render(r)
            self.assertTrue(self.held(r, page), name)
            for label, rx, rep in (
                    ('blanks between blocks', r'</h3>', '</h3>\n  \n'),
                    ('attributes in another order',
                     r'<div class="tile (\w+)" data-l="([^"]*)"',
                     r'<div data-l="\2" class="tile \1"'),
                    ('classes in another order', r'class="tile (\w+)"',
                     r'class="\1 tile"')):
                same = re.sub(rx, rep, page, count=1)
                if same != page:
                    self.assertTrue(self.held(r, same), (name, label))
            p = _Elements(page)
            p.feed(page)
            els = sorted(p.out, key=lambda x: x['s'][0])
            for k, n in enumerate(els):
                kinds.add(n['kind'])
                key = (n['kind'], n['path'],
                       tuple(sorted(n['a'].get('class', '').split())))
                if key in seen or n['tag'] in ('style', 'title'):
                    continue
                seen.add(key)
                # The next element at its level, inside the same parent.
                end = min((x['e'][1] for x in els if x['depth'] < n['depth']
                           and x['e'][1] > n['e'][1]), default=len(page))
                nxt = next((x for x in els[k + 1:] if x['depth'] == n['depth']
                            and n['e'][1] <= x['s'][0] < end), None)
                for how, b in self.broken(page, n, nxt):
                    if b == page:
                        continue
                    cases += 1
                    if self.held(r, b):
                        passed.append((name, key, how))
        self.assertEqual(passed, [])
        # Counted on the pages fabricated() builds: a kind of part or an
        # element the pages no longer reach is red here, as is one they
        # newly do.
        # Every case of rama-29's (2374) and the 16 of a card of step 2's
        # `!!`, which on_tags_added draws (29.5d phase 0, pagecases.py);
        # less the page of step 11's counts not reported, which no run
        # reaches since they are drawn from its verdicts (29.6a-2: one
        # kind, five elements, 26 cases); less the page of its findings
        # not reported, which no run reaches since they are drawn from
        # what it wrote into the run's database (29.6b: two kinds, eight
        # elements, 41 cases); less the pages of its checks and of its SQL
        # files not reported, which no run reaches since both are drawn
        # from what it wrote into the run's database with its verdicts
        # (29.6c: four kinds, 16 elements, 82 cases); and two more, of
        # elements the pages with no card of steps 1 and 11 draw beside
        # another (29.10f); and ten kinds more, 20 elements and 114 cases,
        # with the texts of 24.26: what was compared and its answer, when
        # PostgreSQL warns, how to find one's own locale, what was checked
        # and is the same, and the steps of reading the SQL files.
        self.assertEqual((len(kinds), len(seen), cases), (114, 485, 2357))



def _early_report(step, kind, data, text, word='tags', step11=False):
    """A report of steps 0 to 2 holding one `!!` of KIND in STEP, with what
    early_phrases reads of the run: its route and word, whether step 11
    ran, the machines (none)."""
    steps = {'step0': {'state': 'not run', 'why': 'x'},
             'step1': {'state': 'reported', 'items': []},
             'step2': {'state': 'reported', 'items': []}}
    steps[step]['items'].append({'kind': kind, 'data': data, 'text': text})
    return {'run': {'route': word, 'word': word,
                    'machines': {'state': 'not given', 'why': 'x'}},
            'step11': {'state': 'reported' if step11 else 'not run'},
            'compared': {'machines': []}, 'warnings': steps}


def _block(head, entries):
    """A `!!` block of step 2 as node_charmaps.warn_text gives one: its
    head at `!! ` and three blanks, each entry at five blanks and seven."""
    import textwrap
    return '\n'.join(
        [textwrap.fill(head, width=78, initial_indent='!! ',
                       subsequent_indent='   ')]
        + [textwrap.fill(e, width=78, initial_indent='     ',
                         subsequent_indent='       ') for e in entries])


class EarlyWarningsHeld(unittest.TestCase):
    """24.5b: the `!!` of steps 0 to 2, read by step (early_kinds,
    early_warns), and those of step 2 held to what their data
    decides in their words (early_held) for the kinds, or the variant of
    a kind, no run of the suite prints; what a run prints is planted on
    that run (printed_plants)."""

    def test_each_kind_of_steps_0_to_2_has_its_step(self):
        """The kinds the three steps can write are every kind but step
        11's; step 0's only its fallback to the tags."""
        s11 = set(Warnings('step11_kinds').step11_kinds())
        kinds = set().union(*(_harness.early_kinds(s)
                              for s in ('step0', 'step1', 'step2')))
        self.assertEqual(sorted(kinds), sorted(set(rd.KINDS) - s11))
        self.assertEqual(_harness.early_kinds('step0'),
                         ['machine_falls_back_to_tags'])

    def test_early_functions_match_their_callers(self):
        """EARLY_FUNCTIONS against the code, followed from steps 1 and 2
        through glibc_locale_data.py's functions: a function it gives step
        1 is reached from compared_sides, one it gives step 2 from a call of
        filter_lc_collate_changes.py or node_charmaps.py, and the reverse
        for each function of either that holds a warn() or gives a `!!` to
        the bang it is given (pair_check); only
        glibc_locale_data.py's own _main, step 0, and the summary's block
        (warning_blocks) draw step 0's `!!` (step0_draw, step0_drawn), and
        no step 2 module does."""
        import ast

        def tree(name):
            with open(os.path.join(_harness.SCRIPTS_DIR, name),
                      encoding='utf-8') as f:
                return ast.parse(f.read())

        def called(node):
            return {getattr(n.func, 'id', getattr(n.func, 'attr', None))
                    for n in ast.walk(node) if isinstance(n, ast.Call)}

        def defs(t):
            return {n.name: n for n in ast.walk(t)
                    if isinstance(n, ast.FunctionDef)}
        gld = defs(tree('glibc_locale_data.py'))
        steps = _harness.EARLY_FUNCTIONS
        self.assertEqual(steps['step1_warn'], ('step1',))
        self.assertEqual(steps['pair_check'], ('step2',))
        self.assertIn('pair_check', called(tree(
            'filter_lc_collate_changes.py')))
        self.assertEqual(steps['step0_draw'], ('step0',))
        self.assertEqual(sorted(n for n, d in gld.items()
                                if 'step0_draw' in called(d)),
                         ['_main', 'step0_drawn'])
        self.assertEqual(sorted(n for n, d in gld.items()
                                if 'step0_drawn' in called(d)),
                         ['_main', 'warning_blocks'])
        for name in ('filter_lc_collate_changes.py', 'node_charmaps.py'):
            with self.subTest(name):
                self.assertFalse({'step0_draw', 'step0_drawn'}
                                 & called(tree(name)))

        def reach(start):
            seen, todo = set(), [x for x in start if x in gld]
            while todo:
                fn = todo.pop()
                if fn not in seen:
                    seen.add(fn)
                    todo += [x for x in called(gld[fn]) if x in gld]
            return seen
        def g_calls(t):
            # glibc_locale_data's functions a step 2 module calls, as g.<f>.
            return {n.func.attr for n in ast.walk(t)
                    if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and getattr(n.func.value, 'id', None) == 'g'}
        step2 = reach(g_calls(tree('filter_lc_collate_changes.py'))
                      | g_calls(tree('node_charmaps.py')))
        warns = {n for n, d in gld.items() if {'warn', 'bang'} & called(d)
                 and n != 'warn'}
        for fn, start in (('step1', reach({'compared_sides'})),
                          ('step2', step2)):
            with self.subTest(fn):
                self.assertEqual(
                    sorted(n for n in warns & start),
                    sorted(n for n, w in steps.items() if fn in w))

    def test_a_kind_its_step_cannot_write_is_refused(self):
        r = _early_report('step1', 'code_not_compared', {'step11': False},
                          '!! x')
        self.assertTrue(_harness.early_warns(r, 'step1', 'code_not_compared'))
        self.assertFalse(_harness.early_warns(r, 'step0',
                                              'machine_falls_back_to_tags'))
        for step, kind in (('step1', 'added_not_at_old'),
                           ('step0', 'code_not_compared'),
                           ('step2', 'machine_falls_back_to_tags'),
                           ('step2', 'tables_disagree'),
                           ('step1', 'code_not_compare')):
            with self.subTest(kind), self.assertRaisesRegex(
                    AssertionError, 'writes no `!!`'):
                _harness.early_warns(r, step, kind)

    def test_early_one_takes_one_and_refuses_the_rest(self):
        """early_one gives the one `!!` of a kind; none (the step did not
        run, or gave none), two, or a kind the step does not write, each
        raises in its own words."""
        r = _early_report('step1', 'code_not_compared', {'step11': False},
                          '!! x')
        self.assertEqual(_harness.early_one(r, 'step1', 'code_not_compared'),
                         {'kind': 'code_not_compared',
                          'data': {'step11': False}, 'text': '!! x'})
        two = _early_report('step1', 'code_not_compared', {'step11': False},
                            '!! x')
        two['warnings']['step1']['items'].append(
            {'kind': 'code_not_compared', 'data': {'step11': True},
             'text': '!! y'})
        for case, (rep, step, kind), words in (
                ('none', (r, 'step1', 'same_commit'), 'gave 0'),
                ('not run', (r, 'step0', 'machine_falls_back_to_tags'),
                 'gave 0'),
                ('two', (two, 'step1', 'code_not_compared'), 'gave 2'),
                ('unknown', (r, 'step1', 'added_not_at_old'),
                 'writes no `!!`')):
            with self.subTest(case), self.assertRaisesRegex(AssertionError,
                                                            words):
                _harness.early_one(rep, step, kind)

    def held(self, r, plants):
        _harness.early_held(r, 'the page')
        for name, old, new, words in plants:
            with self.subTest(name), self.assertRaisesRegex(AssertionError,
                                                            words):
                kind = next(i['kind'] for s in ('step0', 'step1', 'step2')
                            if r['warnings'][s]['state'] == 'reported'
                            for i in r['warnings'][s]['items'])
                _harness.early_held(_harness.with_item_text(r, kind, old, new),
                                    'the page')

    def test_added_rules_unknown(self):
        text = _block('Sort rules not known, of the locale files at '
                      'glibc-2.34 and not at glibc-2.28 (2), for the reason '
                      'on each line:', ['xx_YY: no file', 'zz_ZZ: unread'])
        r = _early_report('step2', 'added_rules_unknown', {
            'old': 'glibc-2.28', 'new': 'glibc-2.34',
            'locales': [{'name': 'xx_YY', 'why': 'no file'},
                        {'name': 'zz_ZZ', 'why': 'unread'}]}, text)
        self.held(r, [('count', '(2),', '(3),', 'added_rules_unknown'),
                      ('a reason', ': no file', ': unread', 'entries'),
                      ('the order', 'xx_YY: no file\n     zz_ZZ: unread',
                       'zz_ZZ: unread\n     xx_YY: no file', 'entries')])

    def test_rules_not_compared(self):
        text = _block('Sort rules not compared (3): the '
                      'reader could not settle how localedef builds them, '
                      'or LC_COLLATE is stored on one side only, or an alias '
                      'does not resolve on both sides:',
                      ['aa_BB, cc_DD: both sides: a reason',
                       'ee_FF: old side: another'])
        r = _early_report('step2', 'rules_not_compared', {'groups': [
            {'names': ['aa_BB', 'cc_DD'], 'why': 'both sides: a reason'},
            {'names': ['ee_FF'], 'why': 'old side: another'}]}, text)
        self.held(r, [('count', '(3):', '(2):', 'rules_not_compared'),
                      ('a name', 'aa_BB, cc_DD', 'aa_BB', 'entries'),
                      ('a reason changed', 'a reason', 'another',
                       'entries')])

    def test_charmap_search_not_run(self):
        text = _block('The search for locales a distro can build in a '
                      'changed charmap, which SUPPORTED does not build in it, '
                      'did not run for these charmaps, so no such locale is '
                      'listed for them:', ['KOI8-R: why one', 'CP1251: '
                                           'why two'])
        r = _early_report('step2', 'charmap_search_not_run', {'charmaps': [
            {'charmap': 'KOI8-R', 'why': 'why one'},
            {'charmap': 'CP1251', 'why': 'why two'}]}, text)
        self.held(r, [('a reason changed', 'why one', 'why three',
                       'entries')])

    def test_charmap_distro_buildable(self):
        text = ('!! 2 locale(s) that SUPPORTED never builds in a charmap '
                'that changed name one of the characters it changed. A '
                'distro can build them in it (Red Hat builds en_US in '
                'ISO-8859-15):\n'
                '     en_US (ISO-8859-15): one character\n'
                '       U+20AC\n'
                '     de_DE (ISO-8859-15): one character\n'
                '       U+20AC')
        r = _early_report('step2', 'charmap_distro_buildable', {'locales': [
            {'source': 'en_US', 'charmap': 'ISO-8859-15'},
            {'source': 'de_DE', 'charmap': 'ISO-8859-15'}]}, text)
        self.held(r, [('count', '!! 2 locale', '!! 3 locale',
                       'charmap_distro_buildable'),
                      ('a charmap', 'de_DE (ISO-8859-15)', 'de_DE (KOI8-R)',
                       'entries')])


def measured(db, machines):
    """Step 11's rows in DB for MACHINES, [(build, measurement's sha256)] of
    the old one and the new one, as step 11 writes them before the sides
    run."""
    v = {'C': ('firm', 'built in')}
    _harness.write_step11(db, [('v', b, sha) for b, sha in machines], v, [],
                          _harness.bare_checks(v), (), {})


class WhatWasComparedStored(unittest.TestCase):
    """run_store's tables of what 'What was compared' says (29.4c), which the
    sides write and print from (glibc_locale_data._stored), and report_data
    reads (compared_record): each written once and read back as written, the
    values of routes no audit.sh run of the suite meets included (a good and a
    bad signature, a version.h with no version, an SRPM no metadata lists, a
    machine of two architectures, a charmaps `!!` of a build); refused by the
    writers and by the tables' own checks for a row past them; drawn back with
    each side's name, each build's commit, tag and version and the tarball's
    line from the run and the table build, and each machine's word and sha256
    from step 11's rows; and the sides die when they cannot
    write them."""

    TAG = 'glibc-2.39'
    WORD = B8 + '.x86_64\n' + B8 + '.i686'
    SRPM = (ROCKY + 'vault/rocky/9.3/BaseOS/source/tree/Packages/g/'
            + R9 + '.src.rpm')
    LINES = ['locale sources: 356, each the sha256 glibc-locale-source '
             'records',
             '!! charmaps NOT checked against glibc-locale-source-2.34-275.'
             'el9_8: no zstd reader']

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='compared_store_')
        self.addCleanup(shutil.rmtree, self.d, True)

    def made(self, old, new, classes):
        db = os.path.join(self.d, f'run.{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        rs.write_run(db, old, new, os.fsencode(self.d))
        if classes:
            rs.write_order(db, 'forward', 'none', *classes)
        return db

    def tags(self):
        return [('3c03baca37fd', 'good', 'key 0123456789ABCDEF'),
                ('a4d4e2bd2a5c', 'bad', 'key 0123456789ABCDEF')]

    def machine(self):
        return (355, None, 'the file holds none')

    def rebuilt(self):
        return (21, 1109, [('srpm', self.SRPM, 'b' * 64, False),
                           ('glibc-locale-source', ROCKY + 'l', 'c' * 64,
                            True),
                           ('glibc-common', ROCKY + 'c', 'd' * 64, True)],
                list(self.LINES))

    def test_written_and_read_back(self):
        db = self.made(B8, self.TAG, ('build', 'tag'))
        rs.write_tags(db, self.tags())
        rs.write_machines(db, {B8: self.machine()})
        rs.write_rebuilt(db, {R9: self.rebuilt()})
        rs.write_tag_versions(db, {self.TAG: None})
        self.assertEqual(rs.compared(db), rs.Compared(
            self.tags(), {B8: rs.Machine(*self.machine())},
            {R9: rs.Rebuilt(*self.rebuilt())}, {self.TAG: None}))
        empty = self.made(B8, self.TAG, ('build', 'tag'))
        self.assertEqual(rs.compared(empty), rs.Compared([], {}, {}, {}))

    def test_the_writers_refuse(self):
        """Each value outside its kind or set, files not the three of
        BUILD_FILES in order or an unlisted one that is not the SRPM, a
        second write of a row, a run never created: refused, no row
        written."""
        good = self.rebuilt()
        cases = [
            ('no tag', lambda db: rs.write_tags(db, []), 'no tag'),
            ('a long commit', lambda db: rs.write_tags(
                db, [('3c03baca37fda', 'good', 'd')]), 'not 12 hex'),
            ('a status outside', lambda db: rs.write_tags(
                db, [('3c03baca37fd', 'fine', 'd')]), 'is none of'),
            ('no detail', lambda db: rs.write_tags(
                db, [('3c03baca37fd', 'good', '')]), 'not a name'),
            ('a count that is a bool', lambda db: rs.write_machines(
                db, {B8: (True, 1, None)}), 'locales'),
            ('charmaps and why', lambda db: rs.write_machines(
                db, {B8: (1, 1, 'w')}), 'one of the two'),
            ('neither', lambda db: rs.write_machines(
                db, {B8: (1, None, None)}), 'one of the two'),
            ('more patches applied', lambda db: rs.write_rebuilt(
                db, {R9: (1110,) + good[1:]}), 'patches'),
            ('no patches counted', lambda db: rs.write_rebuilt(
                db, {R9: (0, None) + good[2:]}), 'patches'),
            ('files out of order', lambda db: rs.write_rebuilt(
                db, {R9: good[:2] + (good[2][::-1], good[3])}), 'files'),
            ('one file', lambda db: rs.write_rebuilt(
                db, {R9: good[:2] + (good[2][:1], good[3])}), 'files'),
            ('an unlisted package', lambda db: rs.write_rebuilt(
                db, {R9: good[:2] + ([good[2][0], good[2][1][:3] + (False,),
                                      good[2][2]], good[3])}), 'listed'),
            ('an empty line', lambda db: rs.write_rebuilt(
                db, {R9: good[:3] + ([''],)}), 'not a name'),
            ('an empty version', lambda db: rs.write_tag_versions(
                db, {self.TAG: ''}), 'not a name')]
        for what, write, message in cases:
            with self.subTest(what):
                db = self.made(B8, self.TAG, ('build', 'tag'))
                with self.assertRaisesRegex(rs.StoreError, message):
                    write(db)
                self.assertEqual(rs.compared(db), rs.Compared([], {}, {}, {}))
        db = self.made(B8, self.TAG, ('build', 'tag'))
        rs.write_tags(db, self.tags())
        rs.write_machines(db, {B8: self.machine()})
        rs.write_rebuilt(db, {R9: self.rebuilt()})
        rs.write_tag_versions(db, {self.TAG: '2.39'})
        for what, write, message in (
                ('the tags', lambda: rs.write_tags(db, self.tags()),
                 'cannot write the tags'),
                ('a machine', lambda: rs.write_machines(
                    db, {B8: self.machine()}), 'cannot write the machines'),
                ('a build', lambda: rs.write_rebuilt(
                    db, {R9: self.rebuilt()}), 'cannot write the rebuilt'),
                ('a version', lambda: rs.write_tag_versions(
                    db, {self.TAG: '2.39'}), 'cannot write the versions')):
            with self.subTest(f'{what} twice'):
                with self.assertRaisesRegex(rs.StoreError, message):
                    write()
        with self.assertRaisesRegex(rs.StoreError, 'never created'):
            rs.write_tags(os.path.join(self.d, 'none.sqlite'), self.tags())

    def test_the_tables_refuse(self):
        """A row written past the writers: refused by the table."""
        import sqlite3
        for what, sql in (
                ('a commit of 11', "INSERT INTO tag VALUES (0, "
                 "'3c03baca37f', 'good', 'd')"),
                ('an upper-case commit', "INSERT INTO tag VALUES (0, "
                 "'3C03BACA37FD', 'good', 'd')"),
                ('a status outside', "INSERT INTO tag VALUES (0, "
                 "'3c03baca37fd', 'fine', 'd')"),
                ('no detail', "INSERT INTO tag VALUES (0, '3c03baca37fd', "
                 "'good', '')"),
                ('a negative position', "INSERT INTO tag VALUES (-1, "
                 "'3c03baca37fd', 'good', 'd')"),
                ('locales as a word', "INSERT INTO machine VALUES ('b', "
                 "'x', 1, NULL)"),
                ('charmaps and why', "INSERT INTO machine VALUES ('b', 1, "
                 "1, 'w')"),
                ('neither', "INSERT INTO machine VALUES ('b', 1, NULL, "
                 "NULL)"),
                ('more patches applied', "INSERT INTO rebuilt VALUES ('b', "
                 "2, 1)"),
                ('a package outside', "INSERT INTO rebuilt_file VALUES ('b', "
                 "'glibc', 'u', '%s', 1)" % ('a' * 64)),
                ('an unlisted package', "INSERT INTO rebuilt_file VALUES "
                 "('b', 'glibc-common', 'u', '%s', 0)" % ('a' * 64)),
                ('listed 2', "INSERT INTO rebuilt_file VALUES ('b', 'srpm', "
                 "'u', '%s', 2)" % ('a' * 64)),
                ('an empty line', "INSERT INTO rebuilt_line VALUES ('b', 0, "
                 "'')"),
                ('an empty version', "INSERT INTO tag_version VALUES "
                 "('t', '')"),
                ('a negative N', "INSERT INTO latest VALUES (-1, 'f', NULL)"),
                ('an empty folder', "INSERT INTO latest VALUES (9, '', NULL)"),
                ('a folder as bytes', "INSERT INTO latest VALUES (9, x'66', "
                 "NULL)"),
                ('an empty date', "INSERT INTO latest VALUES (9, 'f', '')")):
            with self.subTest(what):
                db = self.made(B8, self.TAG, ('build', 'tag'))
                c = sqlite3.connect(db)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql)
                finally:
                    c.close()

    def test_the_reader_refuses(self):
        """No database: refused, never read as nothing compared."""
        with self.assertRaisesRegex(rs.StoreError, 'is not there'):
            rs.compared(os.path.join(self.d, 'none.sqlite'))

    def test_drawn_from_the_run(self):
        """compared_record: the tags named by the sides, a machine's and a
        build's name, commit, tag and version from the run and the table
        build, the tarball's line first and the charmaps `!!` apart; the
        versions of a tag with none, of two the same, of two apart."""
        import build_sources as bs
        import glibc_locale_data as g
        db = self.made(B8, B8, ('build', 'build'))
        rs.write_builds(db, [(B8, 'e' * 40)])
        rs.write_tags(db, self.tags()[:1])
        rs.write_machines(db, {B8: self.machine()})
        rs.write_tag_versions(db, {})
        with self.assertRaisesRegex(rs.StoreError, r'2 machine side\(s\), and '
                                    'the measurements step 11 wrote are None'):
            g.compared_record(db)
        measured(db, [(B8 + '.x86_64', 'a' * 64), (self.WORD, 'b' * 64)])
        # Two machines of one build: one row, each its own measurement.
        self.assertEqual(g.compared_record(db), {
            'tags': [{'ref': 'glibc-2.28', 'commit': '3c03baca37fd',
                      'status': 'good', 'detail': 'key 0123456789ABCDEF'}],
            'machines': [{'build': B8, 'commit': 'e' * 12,
                          'tag': 'glibc-2.28', 'word': word,
                          'measurement_sha256': sha, 'locales': 355,
                          'charmaps': {'state': 'none',
                                       'why': 'the file holds none'}}
                         for word, sha in ((B8 + '.x86_64', 'a' * 64),
                                           (self.WORD, 'b' * 64))],
            'builds': {'state': 'none'},
            'collation_version': {'state': 'same', 'version': '2.28'}})
        # One machine side alone, which no run has.
        db = self.made(B8, self.TAG, ('build', 'tag'))
        rs.write_builds(db, [(B8, 'e' * 40)])
        rs.write_machines(db, {B8: self.machine()})
        measured(db, [(B8, 'a' * 64), (B8, 'b' * 64)])
        with self.assertRaisesRegex(rs.StoreError, r'1 machine side\(s\), and '
                                    'the measurements step 11 wrote are 2'):
            g.drawn_machines(db)
        db = self.made(R8, R9, ('build', 'build'))
        rs.write_builds(db, [(R8, 'f' * 64), (R9, 'e' * 40)])
        rs.write_tags(db, self.tags())
        rs.write_rebuilt(db, {R9: self.rebuilt(), R8: self.rebuilt()})
        rs.write_tag_versions(db, {})
        got = g.compared_record(db)['builds']
        self.assertEqual([e['build'] for e in got['entries']], [R8, R9])
        self.assertEqual(got['entries'][1], {
            'build': R9, 'commit': 'e' * 12, 'tag': 'glibc-2.34',
            'charmaps_unchecked': [{
                'package': 'glibc-locale-source-2.34-275.el9_8',
                'why': 'no zstd reader'}],
            'files': [{'package': 'srpm', 'url': self.SRPM,
                       'sha256': 'b' * 64, 'listed': False},
                      {'package': 'glibc-locale-source', 'url': ROCKY + 'l',
                       'sha256': 'c' * 64, 'listed': True},
                      {'package': 'glibc-common', 'url': ROCKY + 'c',
                       'sha256': 'd' * 64, 'listed': True}],
            'checked': [bs.TARBALL_IS_TAG % 'glibc-2.34', self.LINES[0]],
            'patches': {'applied': 21, 'of': 1109}})
        for versions, want in (
                ({'glibc-2.28': None, self.TAG: '2.39'},
                 {'state': 'unknown', 'sides': ['glibc-2.28']}),
                ({'glibc-2.28': '2.39', self.TAG: '2.39'},
                 {'state': 'same', 'version': '2.39'})):
            with self.subTest(versions=versions):
                db = self.made('glibc-2.28', self.TAG, ('tag', 'tag'))
                rs.write_tags(db, self.tags())
                rs.write_tag_versions(db, versions)
                self.assertEqual(g.compared_record(db)['collation_version'],
                                 want)

    def test_each_side_is_held_to_its_own_file(self):
        """Two machines of one build, each with its own measurement: held to
        the file laid out for its side before the sides print a machine;
        another one there, or none, stops them, nothing of the machines
        printed."""
        import glibc_locale_data as g
        db = self.made(B8, B8, None)
        # As the sides print them, before their order words.
        rs.write_classes(db, 'build', 'build')
        rs.write_builds(db, [(B8, 'e' * 40)])
        rs.write_machines(db, {B8: self.machine()})
        sha = lambda x: hashlib.sha256(x.encode()).hexdigest()
        measured(db, [(B8, sha('old')), (B8, sha('new'))])
        laid = os.path.join(self.d, 'laid')
        sides = [SimpleNamespace(kind='build', build=B8 + '.src',
                                 ref='e' * 40, prov={'skipped': []})] * 2

        def said(**files):
            for side in ('old', 'new'):
                os.makedirs(os.path.join(laid, side), exist_ok=True)
                name = f'{side}/locale_order.out'
                if files.get(side, side) is None:
                    os.remove(os.path.join(laid, name))
                else:
                    write(laid, name, files.get(side, side))
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {g.RUN_DB_ENV: db,
                                              rs.MACHINES_ENV: laid}), \
                    contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                try:
                    g.report_machine_provenance(sides)
                except SystemExit as e:
                    return e.code, out.getvalue(), err.getvalue()
            return 0, out.getvalue(), err.getvalue()
        rc, out, err = said()
        self.assertEqual((rc, err), (0, ''))
        self.assertLess(out.index(sha('old')), out.index(sha('new')))
        for side in ('old', 'new'):
            with self.subTest(side=side):
                rc, out, err = said(**{side: 'another'})
                self.assertEqual((rc, out), (2, ''))
                self.assertIn('the machines\' files are not the ones step 11 '
                              'compared', err)
                self.assertIn(f'{laid}/{side}/locale_order.out is '
                              f'{sha("another")}', err)
                rc, out, err = said(**{side: None})
                self.assertEqual((rc, out), (2, ''))
                self.assertIn('the machines\' files are not the ones step 11 '
                              'compared: [Errno 2]', err)
        shutil.rmtree(laid)
        with mock.patch.dict(os.environ, {rs.MACHINES_ENV: laid}):
            with self.assertRaises(OSError):
                g.measurements_held(g.drawn_machines(db))
        self.assertIsNone(g.measurements_held(g.drawn_machines(db)))

    def test_two_sides_of_one_build_read_apart_die(self):
        """Both sides of the pair one build, each read with another row:
        the sides die where they write the machines' rows
        (store_machines, which compared_sides calls before step 1's
        first `!!` and before 'Machine provenance'), writing and printing
        nothing, never one row in the other's place."""
        import glibc_locale_data as g
        db = self.made(B8, B8, ('build', 'build'))

        def side(charmaps):
            return SimpleNamespace(kind='build', build=B8 + '.src',
                                   ref='e' * 40, prov={
                                       'word': self.WORD, 'locales': 1,
                                       'measurement_sha256': 'a' * 64,
                                       'charmaps': charmaps,
                                       'charmaps_why': None})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: db}), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            g.store_machines([side(2), side(3)])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn(f'the two sides of {B8} were read apart',
                      err.getvalue())
        self.assertEqual((out.getvalue(), rs.compared(db).machines), ('', {}))

    def test_the_sides_die_when_they_cannot_record(self):
        """glibc_locale_data._stored: a run's database the sides cannot
        write what they compared into (never created, or the part written
        already) stops them, naming why, before they print it; never a
        block printed from what the database does not hold."""
        import glibc_locale_data as g
        none = os.path.join(self.d, 'none.sqlite')
        db = self.made('glibc-2.28', self.TAG, ('tag', 'tag'))
        rs.write_tags(db, self.tags())
        for what, path, said in ((
                'never created', none, 'the run was never created'),
                ('written already', db, 'cannot write the tags')):
            with self.subTest(what):
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.dict(os.environ, {g.RUN_DB_ENV: path}), \
                        mock.patch.object(g, 'tag_provenance',
                                          lambda repo, tags: [
                                              {'ref': t, 'commit': c,
                                               'status': s, 'detail': d}
                                              for t, (c, s, d) in zip(
                                                  tags, self.tags())]), \
                        contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(err), \
                        self.assertRaises(SystemExit) as cm:
                    g.report_tag_provenance(None, 'glibc-2.28', self.TAG)
                self.assertEqual(cm.exception.code, 2)
                self.assertIn('cannot record what was compared',
                              err.getvalue())
                self.assertIn(said, err.getvalue())
                self.assertEqual(out.getvalue(), '')


class StepTwosWarningsStored(_Folder):
    """Step 2's `!!` as rows of the run's database (table warning, step 2)
    drawn back by the function step 2 printed them with
    (filter_lc_collate_changes.step2_items), where the audit.sh runs of
    the suite leave a case out: the kinds no console prints, drawn from
    the rows that call for them and kept by the printer that gives them;
    the order check's, drawn with step 1's row of its kind wherever step 1
    wrote it; the C.UTF-8 `!!` naming each side with no file C, the names
    not traced in their names' order, and the check's NOT RUN where it
    compared no build; each refusal of a row step 2 does not write, as step 2
    draws it and, once step 2 ended, behind report_data's prefix, and of a
    `!!` of the character set check with no check, as step 2 draws it; a build
    named in a `!!`, which report_data names as the screen does; and
    step2_warn's own refusals, and what it prints: the block the database
    draws, not the one it computed."""

    def items(self, r):
        return [(i['kind'], i['data'], _harness.flat(i['text']))
                for i in r['warnings']['step2']['items']]

    def refused(self, message, ended=None, **over):
        """The refusal of the run's rows, recorded for the folder, with
        MESSAGE, as step 2 draws them while it prints them, before its notes;
        and, once it got to the end of them, with the others such a run
        gives, report_data's with ENDED (MESSAGE unless given), behind the
        prefix it gives every refusal of step 2's `!!` and the run's
        database; no report written."""
        import filter_lc_collate_changes as flc
        rules, notes = _STEP2_ROWS[self.d]
        step2_rows(self.d, rules, None)
        db = run_db(args(self.d, **over))
        with self.assertRaisesRegex((rs.StoreError, ValueError),
                                    re.escape(message)):
            flc.step2_items(db, during=True)
        step2_rows(self.d, rules, notes)
        message = ended or message
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            db = run_db(args(self.d, **over))
            self.assertEqual(page_main([db]), 1)
        self.assertIn(f"step 2's `!!`: {db}: ", err.getvalue())
        self.assertIn(message, err.getvalue())
        self.assertEqual([n for n in os.listdir(self.d)
                          if n.startswith('report.')], [])

    def added(self, unread):
        step2_files(self.d)
        _STEP2_ROWS[self.d][0]['zz_NEW'] = rule('new', 'not compared')
        step2_warnings(self.d, [('added_not_at_old', {}),
                                ('added_rules_unknown', {'unread': unread})])

    def test_the_rules_not_known_of_a_file_only_the_new_side_has(self):
        self.added({'zz_NEW': 'localedef stops (x)'})
        _, (kind, data, text), (c, _, _) = self.items(self.written())
        self.assertEqual(c, 'c_utf8_no_source')
        self.assertEqual((kind, data), ('added_rules_unknown', {
            'old': 'glibc-2.28', 'new': 'glibc-2.34',
            'locales': [{'name': 'zz_NEW', 'why': 'localedef stops (x)'}]}))
        self.assertEqual(text, '!! Sort rules not known, of the locale files '
                         'at glibc-2.34 and not at glibc-2.28 (1), for the '
                         'reason on each line: zz_NEW: localedef stops (x)')

    def test_what_a_distro_can_build_and_the_charmaps_not_searched(self):
        step2_files(self.d)
        charmap_rows(self.d, {
            'state': 'compared', 'builds': 2,
            'charmaps': ['ISO-8859-15', 'KOI8-R'],
            'changed': [{'old': 'ISO-8859-15', 'new': 'ISO-8859-15',
                         'state': 'compared', 'added': 0, 'removed': 0,
                         'other': 1},
                        {'old': 'KOI8-R', 'new': 'KOI8-R',
                         'state': 'not compared'}],
            'listed': [], 'anyway': [],
            'unsettled': [{'entry': 'ru_RU.KOI8-R', 'source': 'ru_RU',
                           'old': 'KOI8-R', 'new': 'KOI8-R',
                           'why': 'no file'}],
            'distro': [{'entry': '-', 'source': 'en_US',
                        'old': 'ISO-8859-15', 'new': 'ISO-8859-15',
                        'codepoints': [164], 'via': ['en_US']}],
            'unsearched': [{'charmap': 'KOI8-R', 'why': 'no file'}],
            'not_compared': []},
            {'state': 'compared', 'line': 'none', 'listed': [],
             'unsettled': [], 'skipped': []})
        step2_warnings(self.d, [('charmap_builds_unsettled', {}),
                                ('charmap_distro_buildable', {}),
                                ('charmap_search_not_run', {})])
        got = self.items(self.written())[2:]
        self.assertEqual([(k, d) for k, d, _ in got], [
            ('charmap_distro_buildable',
             {'locales': [{'source': 'en_US', 'charmap': 'ISO-8859-15'}]}),
            ('charmap_search_not_run',
             {'charmaps': [{'charmap': 'KOI8-R', 'why': 'no file'}]})])
        self.assertTrue(got[0][2].startswith(
            '!! 1 locale(s) that SUPPORTED never builds in a charmap that '
            'changed name one of the characters it changed.'))
        self.assertIn('en_US (ISO-8859-15): 1 character, named in en_US',
                      got[0][2])
        self.assertTrue(got[1][2].endswith('KOI8-R: no file'))

    def test_the_direction_is_step_1s(self):
        """The order check's `!!`, which step 1 gave first: drawn with
        what step 1's row keeps (the direction's detail)."""
        direction = ('direction_undetermined',
                     {'detail': 'no tag holds both'})
        # First of step 1's, and after another of the order check's.
        for nothing, at in (('none', 0), ('tree', 1)):
            with self.subTest(nothing=nothing):
                if nothing == 'none':
                    step2_files(self.d)
                else:
                    nothing_files(self.d, nothing)
                step1_rows(self.d, [direction])
                r = self.written(
                    order_words=f'undetermined {nothing} tag tag tags')
                kind, data, _ = self.items(r)[at]
                self.assertEqual((kind, data), ('direction_undetermined', {
                    'old': 'glibc-2.28', 'new': 'glibc-2.34',
                    'detail': 'no tag holds both'}))
                self.assertEqual(r['warnings']['step2']['items'][at]['text'],
                                 r['warnings']['step1']['items'][at]['text'])

    def test_rows_step2_does_not_write_are_refused(self):
        for rows, message in (
                ([('same_build', {})],
                 "is of kind 'same_build', which step 2 does not give"),
                ([('c_utf8_differs', {'x': 1})],
                 "c_utf8_differs, holds ['x'], not []"),
                ([('added_not_at_old', {})],
                 'added_not_at_old, which what the run holds calls for '
                 'none of'),
                ([('names_untraced', {'machine': 'm'})],
                 "names not traced on 'm', not one side of the run"),
                ([('names_untraced', {'machine': 'glibc-2.28'})],
                 'a `!!` of names not traced, and step 2 recorded none'),
                ([('same_commit', {})],
                 "step 2 gave the order check's `!!` same_commit, and step "
                 "1 gave 0"),
                ([('charmaps_not_run', {})],
                 'charmaps_not_run, which what the run holds calls for '
                 'none of'),
                ([('translit_unsettled', {})],
                 'translit_unsettled, which what the run holds calls for '
                 'none of')):
            with self.subTest(rows=rows):
                step2_files(self.d)
                step2_warnings(self.d, rows)
                (kind, _), = rows
                self.refused(message, f'step 2 gave a `!!` {kind} that what '
                             f'the run holds does not call for')
        for unread in ([], {}, ['zz_NEW'], {'zz': 'w'}, {'zz_NEW': ''}):
            with self.subTest(unread=unread):
                self.added(unread)
                self.refused('rules not known of')
        for cs, tr in (({'state': 'not run', 'why': 'x'}, None),
                       (None, {'state': 'no change'})):
            with self.subTest(rows='translit_unsettled, transliterations '
                                   'not compared', cs=cs, tr=tr):
                step2_files(self.d, **({'charmaps': cs} if cs else {}))
                if tr is not None:
                    charmap_rows(self.d, {
                        'state': 'compared', 'builds': 1,
                        'charmaps': ['UTF-8'], 'changed': [], 'listed': [],
                        'anyway': [], 'unsettled': [], 'distro': [],
                        'unsearched': [], 'not_compared': []}, tr)
                step2_warnings(self.d, [('translit_unsettled', {})])
                self.refused('translit_unsettled, which what the run holds '
                             'calls for none of',
                             'gave a `!!` translit_unsettled that what the '
                             'run holds does not call for')
        with self.subTest(rows='a check step 2 did not write'):
            # step2_warn's drawing, as step 2 prints it: report_data
            # refuses such a run before (its rules by name).
            import filter_lc_collate_changes as flc
            step2_files(self.d)
            del _STEP2_CHARMAPS[self.d]
            step2_warnings(self.d, [('charmaps_not_run', {})])
            for notes, message in (
                    (None, 'a `!!` of the character set check, and no check'),
                    ([], 'step 2 compared, and holds no character set '
                         'check')):
                step2_rows(self.d, _STEP2_ROWS[self.d][0],
                           None if notes is None else (notes,))
                with self.assertRaisesRegex(rs.StoreError, message):
                    flc.step2_items(run_db(args(self.d)), during=True)
        with self.subTest(rows='a file only the new side has, under a '
                               'build'), pair_of(B8, B9):
            self.added({})
            step2_warnings(self.d, [('added_not_at_old', {})])
            build_rows(self.d, [(B8, 'a' * 40), (B9, 'b' * 40)])
            self.addCleanup(_BUILD_ROWS.pop, self.d, None)
            self.refused('added_not_at_old, which what the run holds calls '
                         'for none of', 'gave a `!!` added_not_at_old that '
                         'what the run holds does not call for',
                         route='builds', old=B8, new=B9,
                         order_words='forward none build build builds')
        with self.subTest(rows='no name untraced on that machine'):
            step2_files(self.d, **MACHINES)
            step11_files(self.d)
            step2_warnings(self.d, [('names_untraced',
                                     {'machine': 'glibc-2.28'})])
            self.refused('names_untraced, which what the run holds calls '
                         'for none of', 'gave a `!!` names_untraced that '
                         'what the run holds does not call for',
                         **ON_MACHINES)

    def test_a_build_in_a_warning_is_named(self):
        """A reason the check keeps names a build by its commit, as step 2
        gives it to its stream; report_data names it in the `!!`'s text
        and data, as the screen shows it (glibc_locale_data.named)."""
        sha = 'a' * 40
        with pair_of(B8, B9):
            step2_files(self.d, charmaps={
                'state': 'not run', 'why': f'no SUPPORTED at {sha}'})
            build_rows(self.d, [(B8, sha), (B9, 'b' * 40)])
            self.addCleanup(_BUILD_ROWS.pop, self.d, None)
            step2_warnings(self.d, [('charmaps_not_run', {})])
            r = self.written(route='builds', old=B8, new=B9,
                             order_words='forward none build build builds')
        (kind, data, text), = self.items(r)
        self.assertEqual(data, {'why': f'no SUPPORTED at {B8}'})
        self.assertIn(f'no SUPPORTED at {B8}.', text)
        self.assertNotIn(sha, json.dumps(r['warnings']))

    def test_c_utf8_names_each_side_without_its_file(self):
        """The C.UTF-8 `!!` names each side that is no build and whose
        tree holds no C: under a tag and a build without one, the tag
        alone; under two tags, C only at the old one, the new one alone."""
        for over, c, want in (
                (dict(route='sides', tag_side='old',
                      order_words='forward none tag build sides'),
                 None, ['glibc-2.28']),
                ({}, rule('old', 'not compared'), ['glibc-2.34'])):
            with self.subTest(over=over):
                step2_files(self.d)
                if c is not None:
                    _STEP2_ROWS[self.d][0]['C'] = c
                step2_warnings(self.d, [('c_utf8_no_source', {})])
                (kind, data, _), = self.items(self.written(**over))
                self.assertEqual((kind, data),
                                 ('c_utf8_no_source', {'sides': want}))

    def test_names_not_traced_in_name_order(self):
        """The names measured on a machine and not traced to their charmap,
        in the order of their names, however they were stored."""
        locales = dict(MACHINES['locales'])
        for name in ('zz_ZZ', 'aa_AA'):
            locales[name] = [name, 'same', '', 'not compared', name]
        # Step 11's verdicts, of the four names step 2 measured
        # (step11_stored), and no more of step 11, so step 2's `!!` are read
        # apart from the rest of the report.
        step2_files(self.d, **dict(MACHINES, locales=locales))
        step2_warnings(self.d, [('names_untraced',
                                 {'machine': 'glibc-2.28'})])
        a = args(self.d, **ON_MACHINES)
        run_db(a)
        (kind, data, _), = self.items(
            {'warnings': {'step2': rd.step2_warnings(a)}})
        self.assertEqual((kind, [n['name'] for n in data['names']]),
                         ('names_untraced', ['aa_AA', 'zz_ZZ']))

    def test_none_compared_is_the_second_sentence(self):
        """The check's NOT RUN where its reason is its own words for no
        build compared: the sentence of compare() that compared none, not
        the one of a check stopped before it compared."""
        import node_charmaps as nc
        why = nc.STEP2_WORDS.none_compared
        step2_files(self.d, charmaps={'state': 'not run', 'why': why})
        step2_warnings(self.d, [('charmaps_not_run', {})])
        _, (kind, data, text) = self.items(self.written())
        self.assertEqual((kind, data), ('charmaps_not_run', {'why': why}))
        self.assertEqual(text, _harness.flat(
            '!! NOT RUN: the comparison of the character sets locales are '
            'built with, and of the collating elements they build out of '
            'transliterations. ' + why))

    def kept(self, call, db):
        """CALL, a printer of step 2, under the run's database DB: the
        kinds of the rows it kept, and whether it printed the blocks the
        database draws of them, each on lines of its own, in their order,
        among its other lines."""
        import filter_lc_collate_changes as flc
        import glibc_locale_data as g
        out = io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: db}), \
                contextlib.redirect_stdout(out):
            call()
        drawn = flc.step2_items(db, during=True)
        at, printed = 0, out.getvalue()
        for _, _, b in drawn:
            at = printed.find('\n' + b + '\n', at)
            if at < 0:
                break
            at += len(b) + 2
        return [k for k, _ in rs.warnings(db, 2)], at >= 0

    def test_each_kind_no_run_reaches_is_kept_by_its_printer(self):
        """The four kinds no console prints, each through the printer that
        gives it, under a run's database: its row is written, and what is
        printed is what the database draws of it."""
        import collation_keys as ck
        import filter_lc_collate_changes as flc
        db = run_db(args(self.d))
        rows = {'xx_YY': rule('both', 'not compared'),
                'zz_NEW': rule('new', 'not compared')}
        write_rules(db, rows)
        self.assertEqual(self.kept(
            lambda: flc.print_listed(rows, ['xx_YY']), db),
            (['rules_not_compared'], True))
        drawn = flc.rules_from_db(db, during=True)
        db = run_db(args(self.d))
        write_rules(db, rows)
        self.assertEqual(self.kept(lambda: flc.print_added(
            drawn, 'glibc-2.28', {'zz_NEW': 'localedef stops (x)'},
            'glibc-2.34'), db),
            (['added_not_at_old', 'added_rules_unknown'], True))
        self.assertEqual(rs.warnings(db, 2)[1][1],
                         {'unread': {'zz_NEW': 'localedef stops (x)'}})
        db = run_db(args(self.d))
        found = [ck.Found('c', None, ('UTF-8', 'ISO-8859-15'), {0xe9},
                          ['c'], None)]
        report = ck.Report(
            not_run=None, builds=2, charmaps=['UTF-8'],
            changed=[('UTF-8', 'ISO-8859-15'), ('KOI8-R', 'KOI8-R')],
            sizes={('UTF-8', 'ISO-8859-15'): (1, 1, 0),
                   ('KOI8-R', 'KOI8-R'): None},
            found=found + [ck.Found('r', 'r.KOI8-R', ('KOI8-R', 'KOI8-R'),
                                    set(), ['r'], 'why k')],
            skipped=[], not_compared=[], unsearched=['KOI8-R'],
            translit=None, translit_skipped=[])

        def draw(cm):
            rs.write_charmaps(db, cm)
            return flc.charmaps_from_db(db, commits=True)
        self.assertEqual(self.kept(lambda: flc.print_charmap_report(
            report, 'glibc-2.28', 'glibc-2.34', draw=draw,
            bang=flc.step2_warn), db),
            (['charmap_builds_unsettled', 'charmap_distro_buildable',
              'charmap_search_not_run'], True))

    def test_step2_warn_refusals(self):
        """A database that cannot take the row stops step 2 with its
        reason, nothing printed; a row that is not the last drawn, too."""
        import filter_lc_collate_changes as flc
        import glibc_locale_data as g
        made = lambda: ({}, '!! x')
        for db, patch, message in (
                (os.path.join(self.d, 'never.sqlite'), None,
                 "cannot record step 2's `!!`"),
                (run_db(args(self.d)), [('c', {}, '!! a'), ('c', {}, '!! b')],
                 "step 2's `!!` 0 of c_utf8_differs is not its last")):
            with self.subTest(message=message):
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.dict(os.environ, {g.RUN_DB_ENV: db}), \
                        mock.patch.object(flc, 'step2_items',
                                          return_value=patch) \
                        if patch else contextlib.nullcontext(), \
                        contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(err), \
                        self.assertRaises(SystemExit) as cm:
                    flc.step2_warn('c_utf8_differs', {}, made)
                self.assertEqual(cm.exception.code, 2)
                self.assertIn(message, err.getvalue())
                self.assertEqual(out.getvalue(), '')

    def test_printed_as_the_database_draws_it(self):
        """Under audit.sh step 2 prints what the run's database draws, not
        what it computed: no machines' files, so the C.UTF-8 `!!` says no
        step 11, where what it computed says step 11 compared."""
        import filter_lc_collate_changes as flc
        import glibc_locale_data as g
        db = run_db(args(self.d))
        write_rules(db, {'C': rule('both', 'differs', chars=[65])})
        made = lambda: flc.c_utf8_bang('c_utf8_differs', [], True, True)
        out = io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: db}), \
                contextlib.redirect_stdout(out):
            flc.step2_warn('c_utf8_differs', {}, made)
        drawn = flc.step2_items(db, during=True)
        self.assertEqual(out.getvalue(), '\n' + drawn[0][2] + '\n')
        self.assertTrue(_harness.flat(drawn[0][2]).endswith(
            _harness.flat(flc.C_NO_VERSION)))
        self.assertNotEqual(drawn[0][2], made()[1])


class StepOnesWarningsStored(unittest.TestCase):
    """run_store's table warning, a row for each `!!` step 1 prints
    (glibc_locale_data.step1_warn), and what draws them back
    (glibc_locale_data.step1_items, report_data.step1_warnings), on what no
    audit.sh run of the suite reaches: each refusal of the writer, of warnings
    for a step it does not read, and of step1_items for a row step 1 does not
    write, with its message, as step 1 draws them while it prints them; a run
    cut before the first, 'not reported'; and the rows of each kind
    the run's row alone draws, drawn back with the data and the text
    warning_text gives that data built by hand."""

    COMMIT = 'a4d4e2bd2a5c0c1d9b7e6f5a4b3c2d1e0f9a8b7c'
    OTHER = '3c03baca37fd6e5d4c3b2a1f0e9d8c7b6a5f4e3d'
    # Whether each kind's sentence breaks a word: the order check's as
    # step 2 prints them (pair_check, ORDER_SPLIT), the other two not.
    SPLIT = {'same_commit': False, 'same_tree': False,
             'direction_undetermined': True, 'sides_read_as_tags': False,
             'code_not_compared': False}

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step1_store_')
        self.addCleanup(shutil.rmtree, self.d, True)

    def made(self, old='glibc-2.28', new='glibc-2.34',
             words=('forward', 'none', 'tag', 'tag'), machines=None):
        """A run's database as step 1 prints its `!!`: with each side's
        class (the last two of WORDS; none where None) and before the order
        words, which say it gave all of them; each machine's file where
        MACHINES gives them."""
        db = os.path.join(self.d, f'run.{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        rs.write_run(db, old, new, os.fsencode(self.d), machines)
        if words:
            rs.write_classes(db, *words[2:])
        return db

    def refused(self, call, message, error=rs.StoreError):
        with self.assertRaises(error) as cm:
            call()
        self.assertEqual(str(cm.exception), message)

    def test_the_writer_refuses(self):
        """A step whose `!!` the table does not hold, or step 11's, which
        are written with its verdicts, an empty kind, data that is not a
        JSON object: refused, no row written."""
        db = self.made()
        for what, call, message in (
                ('step 3', lambda: rs.write_warning(
                    db, 3, 'code_not_compared', {}),
                 'step 3 is none of (1, 2, 11)'),
                ('step 11', lambda: rs.write_warning(db, 11, 'closing', {}),
                 "step 11's `!!` are written with its verdicts "
                 '(write_step11)'),
                ('no kind', lambda: rs.write_warning(db, 1, '', {}),
                 "warning kind '' is not a name"),
                ('a list', lambda: rs.write_warning(
                    db, 1, 'code_not_compared', [1]),
                 'warning code_not_compared: data [1] is not an object'),
                ('the JSON of a list', lambda: rs.write_warning(
                    db, 1, 'code_not_compared', '[1]'),
                 'warning code_not_compared: data [1] is not an object'),
                ('not JSON', lambda: rs.write_warning(
                    db, 1, 'code_not_compared', 'x'),
                 "warning code_not_compared: data 'x' is not JSON: "
                 "Expecting value: line 1 column 1 (char 0)")):
            with self.subTest(what):
                self.refused(call, message)
        self.assertEqual(rs.warnings(db, 1), [])

    def test_the_reader_refuses(self):
        """Step 11's, read with the encoding of its output by another
        function; and a step whose `!!` are no rows of the table."""
        self.refused(lambda: rs.warnings(self.made(), 11),
                     "step 11's `!!` are read with the encoding of its "
                     'output (step11_warnings)')
        self.refused(lambda: rs.warnings(self.made(), 3),
                     'step 3 is none of (1, 2, 11)')

    def test_rows_step1_does_not_write_are_refused(self):
        """step1_items: a kind step 1 does not give; stored keys that are
        not its kind's, one more or one less; a row written before each
        side's class; entries skipped of a machine that is no side of the
        run; collation_version_same where the versions differ."""
        import glibc_locale_data as g
        b8, b9 = 'glibc-2.28-251.el8_10.40', 'glibc-2.34-275.el9_8'

        def versions(db):
            rs.write_tag_versions(db, {'glibc-2.28': '2.28',
                                       'glibc-2.34': '2.34'})
        for what, made, kind, stored, before, message in (
                ('a kind of step 11', {}, 'closing', {}, None,
                 "{db}: `!!` 0 of step 1 is of kind 'closing', which step 1 "
                 "does not give"),
                ('a key more', {}, 'code_not_compared', {'step11': False},
                 None, "{db}: `!!` 0 of step 1, code_not_compared, holds "
                       "['step11'], not []"),
                ('a key less', {'words': ('undetermined', 'none', 'tag',
                                          'tag')},
                 'direction_undetermined', {}, None,
                 "{db}: `!!` 0 of step 1, direction_undetermined, holds [], "
                 "not ['detail']"),
                ('before the classes', {'words': None},
                 'code_not_compared', {}, None,
                 "{db}: step 1 wrote its `!!` before each side's class"),
                ('a machine no side', {
                    'old': b8, 'new': b9, 'machines': (b'/a', b'/b'),
                    'words': ('forward', 'none', 'build', 'build')},
                 'machine_entries_skipped', {
                     'machine': 'glibc-2.28-1.el8',
                     'entries': [{'entry': 'de_IT', 'why': 'symlink'}]},
                 None, "{db}: entries skipped of 'glibc-2.28-1.el8', no "
                       "side of the run"),
                ('versions that differ', {}, 'collation_version_same', {},
                 versions, "{db}: a `!!` collation_version_same where the "
                           "versions are {{'state': 'differ', 'old': "
                           "'2.28', 'new': '2.34'}}")):
            with self.subTest(what):
                db = self.made(**made)
                if before:
                    before(db)
                rs.write_warning(db, 1, kind, stored)
                self.refused(lambda: g.step1_items(db),
                             message.format(db=db))

    def test_no_row_is_not_reported(self):
        """report_data.step1_warnings: a run cut before the first, 'not
        reported' with the database's name; rows, each item as warning_item
        makes it of its drawn kind, data and text."""
        import glibc_locale_data as g
        a = args(self.d)
        self.addCleanup(_STEP1_ROWS.pop, self.d, None)
        db = os.path.join(self.d, f'run.{PAIR}.sqlite')
        rs.create(db)
        rs.write_run(db, a.old, a.new, os.fsencode(self.d))
        self.assertEqual(rd.step1_warnings(a), {
            'state': 'not reported',
            'why': f'step 1 wrote none of its `!!` in run.{PAIR}.sqlite'})
        step1_rows(self.d, [('sides_read_as_tags', {}),
                            ('code_not_compared', {})])
        db = run_db(a)
        self.assertEqual(rd.step1_warnings(a), {
            'state': 'reported',
            'items': [rd.warning_item('x', k, d, t)
                      for k, d, t in g.step1_items(db)]})
        self.assertEqual([i['kind'] for i in rd.step1_warnings(a)['items']],
                         ['sides_read_as_tags', 'code_not_compared'])

    def test_printed_as_the_database_draws_it(self):
        """Under audit.sh step 1 prints what the run's database draws, not
        what it computed: a side the database holds as a commit is named
        a commit, whatever the data handed in says."""
        import glibc_locale_data as g
        db = self.made(words=('forward', 'none', 'tag', 'commit'))
        out = io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: db}), \
                contextlib.redirect_stdout(out):
            g.step1_warn('sides_read_as_tags', {
                'refs': ['glibc-2.28', 'glibc-2.34'],
                'classes': ['tag', 'tag'], 'ask': 'build'})
        drawn = g.step1_items(db)
        self.assertEqual(out.getvalue(), drawn[0][2] + '\n')
        self.assertIn('glibc-2.34 an upstream commit', _harness.flat(out.getvalue()))

    def test_the_charmaps_of_both_machines(self):
        """One source tree of two machines: the sentence says the
        character sets are the same only where both machines' rows hold
        charmaps, whichever side has none."""
        import glibc_locale_data as g
        old, new = 'glibc-2.34-275.el9_8', 'glibc-2.34-283.el9_8'
        row = lambda cm: (1, cm, None if cm else 'none here')
        for cms, want in (((3, 3), True), ((None, 3), False),
                          ((3, None), False)):
            with self.subTest(cms=cms):
                db = self.made(old, new, ('forward', 'tree', 'build', 'build'),
                               (b'/a', b'/b'))
                rs.write_machines(db, {old: row(cms[0]), new: row(cms[1])})
                rs.write_warning(db, 1, 'same_tree_machines', {})
                (kind, data, text), = g.step1_items(db)
                self.assertEqual(data['charmaps'], want)
                self.assertEqual(
                    'hold the same locale sources and charmaps' in _harness.flat(text),
                    want)

    def test_a_refusal_to_record_stops_step_1(self):
        """A run's database that cannot take the row stops step 1 with
        its reason, before the block is printed."""
        import glibc_locale_data as g
        none = os.path.join(self.d, 'never.sqlite')
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: none}), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            g.step1_warn('code_not_compared', {'step11': False})
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("cannot record step 1's `!!`", err.getvalue())
        self.assertIn('the run was never created', err.getvalue())
        self.assertEqual(out.getvalue(), '')

    def test_the_srpms_no_metadata_lists_are_the_rebuilt_ones(self):
        """build_not_checked, drawn from the rebuilt rows alone: each build
        whose SRPM no metadata lists, with the folder cut from that URL
        (build_sources.unlisted_folder), and whether any file was fetched;
        a URL of no such shape refused; no file fetched, no metadata."""
        import glibc_locale_data as g
        old, new = 'glibc-2.28-251.el8_10.40', 'glibc-2.34-275.el9_8'
        srpm = ('https://m/vault/rocky/9.3/BaseOS/source/tree/Packages/g/'
                'x.src.rpm')
        rest = [('glibc-locale-source', 'https://m/l.rpm', 'd' * 64, True),
                ('glibc-common', 'https://m/c.rpm', 'e' * 64, True)]
        for files, lines, want in (
                ([('srpm', srpm, 'c' * 64, False)] + rest, ['locale sources'],
                 {'metadata': True, 'unlisted': [
                     {'build': old, 'folder': 'https://m/vault/rocky/9.3'}]}),
                ([('srpm', 'https://m/x.src.rpm', 'c' * 64, True)] + rest,
                 ['locale sources'], {'metadata': True, 'unlisted': []}),
                ([], [], {'metadata': False, 'unlisted': []}),
                ([('srpm', 'https://m/x.src.rpm', 'c' * 64, False)] + rest,
                 ['locale sources'], None)):
            with self.subTest(files=files):
                db = self.made(old, new, ('forward', 'none', 'build', 'build'))
                rs.write_builds(db, [(old, 'a' * 40), (new, 'b' * 40)])
                rs.write_rebuilt(db, {old: (0, 1, files, lines)})
                rs.write_warning(db, 1, 'build_not_checked', {})
                if want is None:
                    self.refused(lambda: g.step1_items(db),
                                 f"{db}: {old}: no folder in the URL "
                                 f"'https://m/x.src.rpm' of an SRPM no "
                                 f"metadata lists")
                    continue
                (_, data, text), = g.step1_items(db)
                self.assertEqual(data, want)
                self.assertEqual(text, g.bang_block(
                    g.warning_text('build_not_checked', want), False))
                self.assertEqual(
                    'no metadata gives one for the SRPM of ' in
                    _harness.flat(text), bool(want['unlisted']))

    def test_no_version_for_a_side(self):
        """collation_version_unknown, drawn from the versions the run's
        database holds: the side whose version.h holds none named."""
        import glibc_locale_data as g
        db = self.made()
        rs.write_tag_versions(db, {'glibc-2.28': None, 'glibc-2.34': '2.34'})
        rs.write_warning(db, 1, 'collation_version_unknown', {})
        (_, data, text), = g.step1_items(db)
        self.assertEqual(data, {'sides': ['glibc-2.28']})
        self.assertEqual(text, g.bang_block(g.warning_text(
            'collation_version_unknown', data), False))

    def test_drawn_as_warning_text_words_them(self):
        """The rows of each kind the run's row alone draws, each drawn
        back by step1_items as (kind, its data whole, the block of the
        sentence warning_text gives that data built by hand, with the
        run's route, word, step 11 and charmaps, also by hand); three in
        one run come back in their order."""
        import glibc_locale_data as g
        t28, t34, b8 = 'glibc-2.28', 'glibc-2.34', 'glibc-2.28-251.el8_10.40'
        b9, c, o = 'glibc-2.34-275.el9_8', self.COMMIT, self.OTHER
        both = (b'/a', b'/b')
        tags = ('tags', 'tags', False, None)
        sides = ('tags', 'sides', False, None)
        why = 'git finds neither side an ancestor of the other'
        refs = lambda r, k, ask='build': {  # noqa: E731
            'refs': r, 'classes': k, 'ask': ask}
        for what, run, words, rows, facts in (
                ('code_not_compared, no machines', (t28, t34, None),
                 ('forward', 'none', 'tag', 'tag'),
                 [('code_not_compared', {}, {'step11': False})], tags),
                ('code_not_compared, the machines given', (b8, b9, both),
                 ('forward', 'none', 'build', 'build'),
                 [('code_not_compared', {}, {'step11': True})],
                 ('builds', 'builds', True, None)),
                ('two tags', (t28, t34, None),
                 ('forward', 'none', 'tag', 'tag'),
                 [('sides_read_as_tags', {},
                   refs([t28, t34], ['tag', 'tag']))], tags),
                ('a tag and a commit', (t28, c, None),
                 ('forward', 'none', 'tag', 'commit'),
                 [('sides_read_as_tags', {},
                   refs([t28, c], ['tag', 'commit']))], sides),
                ('one build side', (b8, t34, None),
                 ('forward', 'none', 'build', 'tag'),
                 [('sides_read_as_tags', {}, refs([t34], ['tag']))],
                 ('sides', 'sides', False, None)),
                ('the machines given, read as tags', (t28, t34, both),
                 ('forward', 'none', 'tag', 'tag'),
                 [('sides_read_as_tags', {},
                   refs([t28, t34], ['tag', 'tag'], 'none'))],
                 ('tags', 'tags', True, None)),
                ('same_commit, the word tags', (t34, t34, None),
                 ('same', 'commit', 'tag', 'tag'),
                 [('same_commit', {}, {'old': t34, 'new': t34})], tags),
                ('same_commit, the word sides', (t34, c, None),
                 ('same', 'commit', 'tag', 'commit'),
                 [('same_commit', {}, {'old': t34, 'new': c})], sides),
                ('same_commit, step 11 run', (t34, t34, both),
                 ('same', 'commit', 'tag', 'tag'),
                 [('same_commit', {}, {'old': t34, 'new': t34})],
                 ('tags', 'tags', True, None)),
                ('same_tree, the word tags', (t28, t34, None),
                 ('forward', 'tree', 'tag', 'tag'),
                 [('same_tree', {}, {'old': t28, 'new': t34})], tags),
                ('same_tree, the word sides', (o, c, None),
                 ('forward', 'tree', 'commit', 'commit'),
                 [('same_tree', {}, {'old': o, 'new': c})], sides),
                ('direction_undetermined', (t28, c, None),
                 ('undetermined', 'none', 'tag', 'commit'),
                 [('direction_undetermined', {'detail': why},
                   {'old': t28, 'new': c, 'detail': why})], sides),
                ('two tags of one commit, in order', (t34, t34, None),
                 ('same', 'commit', 'tag', 'tag'),
                 [('same_commit', {}, {'old': t34, 'new': t34}),
                  ('sides_read_as_tags', {},
                   refs([t34, t34], ['tag', 'tag'])),
                  ('code_not_compared', {}, {'step11': False})], tags)):
            with self.subTest(what):
                db = self.made(run[0], run[1], words, run[2])
                for k, stored, _ in rows:
                    rs.write_warning(db, 1, k, stored)
                self.assertEqual(g.step1_items(db), [
                    (k, d, g.bang_block(g.warning_text(k, d, facts),
                                        self.SPLIT[k]))
                    for k, _, d in rows])


class HowTheRunEnded(unittest.TestCase):
    """run_store's table outcome: 'not ended' from the moment the database
    is made, then one end, written by the run it is of; what its writer, its
    reader and the table's own checks refuse; why a run stopped, from what
    it printed; and the commands audit.sh writes it with."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='run_store_')
        self.addCleanup(shutil.rmtree, self.d, True)
        self.db = os.path.join(self.d, f'run.{PAIR}.sqlite')

    def sql(self, path, *statements):
        import sqlite3
        c = sqlite3.connect(path)
        try:
            for s, *values in statements:
                c.execute(s, values)
            c.commit()
        finally:
            c.close()

    def ran(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = rs.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_born_not_ended_and_ended_once(self):
        rc, began, err = self.ran('create', f'--db={self.db}')
        began = began.rstrip('\n')
        self.assertEqual((rc, err), (0, ''))
        self.assertEqual(rs.outcome(self.db),
                         (began, 'not ended', None, None))
        self.assertEqual(self.ran('ended', f'--db={self.db}',
                                  f'--began={began}'), (0, '', ''))
        self.assertEqual(rs.outcome(self.db), (began, 'ended', 0, None))
        # Cut between its last line and its exit: it ended.
        rs.write_outcome(self.db, began, 'stopped', None, 'cut')
        self.assertEqual(rs.outcome(self.db), (began, 'ended', 0, None))
        with self.assertRaisesRegex(rs.StoreError, "'ended' written over"):
            rs.write_outcome(self.db, began, 'ended', 0)

    def test_a_run_that_stopped_never_ends(self):
        began = rs.create(self.db)
        rs.write_outcome(self.db, began, 'stopped', 2, 'why')
        for state, code, why in (('ended', 0, None), ('stopped', 1, 'x')):
            with self.subTest(state), self.assertRaisesRegex(
                    rs.StoreError, f"'{state}' written over"):
                rs.write_outcome(self.db, began, state, code, why)
        self.assertEqual(rs.outcome(self.db), (began, 'stopped', 2, 'why'))

    def test_the_writer_refuses(self):
        with self.assertRaisesRegex(rs.StoreError, 'never created'):
            rs.write_outcome(self.db, 'x', 'ended', 0)
        self.assertEqual(os.listdir(self.d), [])
        began = rs.create(self.db)
        for state in ('ended', 'stopped'):
            with self.subTest(state), self.assertRaisesRegex(
                    rs.StoreError, 'is not of this run any more'):
                rs.write_outcome(self.db, 'another', state, 0)
        with self.assertRaisesRegex(rs.StoreError,
                                    'cannot write how the run ended'):
            rs.write_outcome(self.db, began, 'stopped', 2, '')
        self.assertEqual(rs.outcome(self.db),
                         (began, 'not ended', None, None))

    def test_the_table_refuses(self):
        """Each row only one of its checks refuses."""
        import sqlite3
        rs.create(self.db)
        self.sql(self.db, ('DELETE FROM outcome',))
        put = 'INSERT INTO outcome VALUES (?, ?, ?, ?, ?)'
        for what, row in (
                ('a second row', (2, 'b', 'not ended', None, None)),
                ('no beginning', (1, None, 'not ended', None, None)),
                ('an empty beginning', (1, '', 'not ended', None, None)),
                ('a beginning in bytes', (1, b'b', 'not ended', None, None)),
                ('no state', (1, 'b', None, 2, 'w')),
                ('a state outside its set', (1, 'b', 'cut', 2, 'w')),
                ('a code that is no number', (1, 'b', 'stopped', 'x', 'w')),
                ('a code that is not whole', (1, 'b', 'stopped', 2.5, 'w')),
                ('a code below 0', (1, 'b', 'stopped', -1, 'w')),
                ('a code above 255', (1, 'b', 'stopped', 256, 'w')),
                ('an empty why', (1, 'b', 'stopped', 2, '')),
                ('a why in bytes', (1, 'b', 'stopped', 2, b'w')),
                ('not ended with a code', (1, 'b', 'not ended', 2, None)),
                ('not ended with a why', (1, 'b', 'not ended', None, 'w')),
                ('ended with no code', (1, 'b', 'ended', None, None)),
                ('ended with another code', (1, 'b', 'ended', 1, None)),
                ('ended with a why', (1, 'b', 'ended', 0, 'w')),
                ('stopped with code 0', (1, 'b', 'stopped', 0, 'w')),
                ('stopped with no why', (1, 'b', 'stopped', 2, None))):
            with self.subTest(what), \
                    self.assertRaises(sqlite3.IntegrityError):
                self.sql(self.db, (put, *row))
        for row in ((1, 'b', 'not ended', None, None),
                    (1, 'b', 'ended', 0, None),
                    (1, 'b', 'stopped', None, 'w'),
                    (1, 'b', 'stopped', 255, 'w')):
            with self.subTest(row):
                self.sql(self.db, (put, *row), ('DELETE FROM outcome',))

    def test_the_reader_refuses(self):
        with self.assertRaisesRegex(rs.StoreError, 'is not there'):
            rs.outcome(self.db)
        write(self.d, 'other', 'not a database\n' * 99)
        with self.assertRaisesRegex(rs.StoreError, 'cannot read: '):
            rs.outcome(os.path.join(self.d, 'other'))

    def test_why_a_run_stopped(self):
        outside = ('the run was ended from outside (for example a kill, '
                   'Ctrl-C, or its terminal closed)')
        gives = 'the run stopped with exit code {}, the one {} gives'
        for said, code, want in (
                (b'error: x\n  y\n\0\0', 2, 'error: x\n  y'),
                (b'\0\0', 2, 'the run printed no reason; its exit code is 2'),
                (b'caf\xe9\n', 128, 'caf\\xe9'),
                (b'', None, outside + ', and printed no reason'),
                (b'x\n', None, outside + '. It printed:\nx'),
                (b'', 129, gives.format(129, 'SIGHUP')
                 + ', and printed no reason'),
                (b'x', 141, gives.format(141, 'SIGPIPE')
                 + '. It printed:\nx'),
                (b'x', 255, gives.format(255, 'signal 127')
                 + '. It printed:\nx')):
            with self.subTest(said=said, code=code):
                self.assertEqual(rs.why_stopped(said, code), want)

    def test_stopped_puts_it_in_the_folder(self):
        """In place of the one an earlier run left, its journal too, the
        folder made when it is not there, and what the run said removed."""
        for earlier in (False, True):
            with self.subTest(earlier=earlier):
                made = os.path.join(self.d, 'made.sqlite')
                began = rs.create(made)
                out = os.path.join(self.d, 'out')
                to = os.path.join(out, 'run.stopped.a..b.sqlite')
                if earlier:
                    write(out, os.path.basename(to), 'x')
                    write(out, os.path.basename(to) + '-journal', 'x')
                write(self.d, 'said', 'error: x\n')
                self.assertEqual(self.ran(
                    'stopped', f'--db={made}', f'--began={began}',
                    '--code=2', f'--said={self.d}/said', f'--to={to}'),
                    (0, '', ''))
                self.assertEqual(os.listdir(self.d), ['out'])
                self.assertEqual(os.listdir(out), [os.path.basename(to)])
                self.assertEqual(rs.outcome(to),
                                 (began, 'stopped', 2, 'error: x'))

    def test_stopped_after_a_step_killed_in_a_write(self):
        """Its journal is there: the write it was cut in is undone, and the
        end stored."""
        began = rs.create(self.db)
        w = subprocess.Popen([sys.executable, '-c', (
            'import sqlite3, time\n'
            f'c = sqlite3.connect({self.db!r}, isolation_level=None)\n'
            'c.execute("PRAGMA cache_size = 1")\n'
            'c.execute("BEGIN IMMEDIATE")\n'
            'c.execute("CREATE TABLE cut (x)")\n'
            'for i in range(3000):\n'
            '    c.execute("INSERT INTO cut VALUES (?)", ("x" * 900,))\n'
            'print("writing", flush=True)\n'
            'time.sleep(60)\n')], stdout=subprocess.PIPE)
        self.addCleanup(w.stdout.close)
        self.assertEqual(w.stdout.readline(), b'writing\n')
        w.kill()
        w.wait()
        self.assertTrue(os.path.getsize(self.db + '-journal'))
        write(self.d, 'said', 'error: x\n')
        self.assertEqual(self.ran(
            'stopped', f'--db={self.db}', f'--began={began}', '--code=1',
            f'--said={self.d}/said'), (0, '', ''))
        self.assertEqual(os.listdir(self.d), [os.path.basename(self.db)])
        self.assertEqual(rs.outcome(self.db),
                         (began, 'stopped', 1, 'error: x'))
        import sqlite3
        c = sqlite3.connect(self.db)
        self.addCleanup(c.close)
        self.assertEqual(c.execute("SELECT count(*) FROM sqlite_master "
                                   "WHERE name = 'cut'").fetchone(), (0,))

    def test_ended_puts_the_files_on_the_disk_first(self):
        began = rs.create(self.db)
        states = []
        with mock.patch.object(rs, 'synced', lambda path: states.append(
                rs.outcome(path)[1])):
            self.assertEqual(self.ran('ended', f'--db={self.db}',
                                      f'--began={began}'), (0, '', ''))
        self.assertEqual(states, ['not ended'])

    def test_stopped_says_what_it_could_not_do(self):
        began = rs.create(self.db)
        rc, out, err = self.ran('stopped', f'--db={self.db}',
                                f'--began={began}', '--code=2',
                                f'--said={self.d}/none')
        self.assertEqual((rc, out), (2, ''))
        self.assertTrue(err.startswith('error: run_store: '), err)

    def test_a_copy_cut_half_way_is_removed(self):
        """This run's own copy, or one with no table yet; never another
        run's, a file that is no database, or one not there."""
        began = rs.create(self.db)
        rs.half_placed(self.db, 'another')
        self.assertEqual(os.listdir(self.d), [os.path.basename(self.db)])
        rs.half_placed(self.db, began)
        self.assertEqual(os.listdir(self.d), [])
        rs.half_placed(self.db, began)
        write(self.d, os.path.basename(self.db), '')
        rs.half_placed(self.db, began)
        self.assertEqual(os.listdir(self.d), [])
        write(self.d, os.path.basename(self.db), 'not a database\n' * 99)
        rs.half_placed(self.db, began)
        self.assertEqual(os.listdir(self.d), [os.path.basename(self.db)])

    def test_a_copy_that_fails_leaves_nothing(self):
        """The disk full while the database is copied into the folder."""
        import sqlite3
        made = os.path.join(self.d, 'made.sqlite')
        rs.create(made)
        real = rs._connect

        class Full:
            def __init__(self, c):
                self.c = c

            def backup(self, to):
                to.execute('CREATE TABLE half (x)')
                raise sqlite3.OperationalError('disk is full')

            def close(self):
                self.c.close()

        with mock.patch.object(rs, '_connect', lambda p, mode: (
                Full(real(p, mode)) if mode == 'ro' else real(p, mode))), \
                self.assertRaisesRegex(rs.StoreError, 'disk is full'):
            rs.move(made, self.db)
        self.assertEqual(os.listdir(self.d), ['made.sqlite'])

    def test_every_file_of_the_pair_is_on_the_disk_before_the_end(self):
        """The pair's files and no other pair's; a file that cannot be put
        there stops the run, a folder some file systems refuse does not."""
        rs.create(self.db)
        write(self.d, f'report.{PAIR}.html', 'x')
        write(self.d, 'report.other..pair.html', 'x')
        real, seen = os.fsync, []

        def fsync(fd):
            seen.append(os.fstat(fd).st_ino)
            real(fd)
        with mock.patch.object(rs.os, 'fsync', fsync):
            rs.synced(self.db)
        self.assertEqual(sorted(seen), sorted(
            os.stat(os.path.join(self.d, n)).st_ino for n in (
                '.', f'report.{PAIR}.html')))

        def refused(folders):
            def fsync(fd):
                if (os.fstat(fd).st_mode & 0o170000 == 0o040000) == folders:
                    raise OSError(22, 'refused')
            return mock.patch.object(rs.os, 'fsync', fsync)
        with refused(True):
            rs.synced(self.db)
        with refused(False), self.assertRaisesRegex(OSError, 'refused'):
            rs.synced(self.db)

    def test_the_suites_check_of_every_run_refuses(self):
        """_harness.outcome_held: each way the exit code, the errors and
        the database of a run can disagree."""
        held = _harness.outcome_held
        with self.assertRaisesRegex(AssertionError, 'the databases written'):
            held(2, 'error: x', self.d, {})
        self.assertIsNone(held(2, 'usage: audit.sh', self.d, {}))
        with self.assertRaisesRegex(AssertionError, 'the databases written'):
            held(0, '', self.d, {})
        began = rs.create(self.db)
        for rc in (0, 2):
            with self.assertRaisesRegex(AssertionError, 'its database says'):
                held(rc, '', self.d, {})
        before = _harness.run_databases(self.d)
        with self.assertRaisesRegex(AssertionError, 'the databases written'):
            held(2, 'error: x', self.d, before)
        rs.write_outcome(self.db, began, 'stopped', 2, 'error: x')
        self.assertEqual(held(2, 'error: x\n', self.d, {}), 'error: x')
        for rc, err in ((1, 'error: x'), (2, 'error: y'), (0, ''),
                        (-15, 'error: x')):
            with self.subTest(rc=rc, err=err), self.assertRaisesRegex(
                    AssertionError, 'its database says'):
                held(rc, err, self.d, {})
        os.remove(self.db)
        rs.write_outcome(self.db, rs.create(self.db), 'ended', 0)
        self.assertIsNone(held(0, '', self.d, {}))
        for rc, err in ((0, 'x'), (2, 'x')):
            with self.subTest(rc=rc, err=err), self.assertRaisesRegex(
                    AssertionError, 'its database says'):
                held(rc, err, self.d, {})
        # What no run may leave: a temporary file of its own, or a folder of
        # the machines' files.
        name = os.path.basename(self.db)[len('run.'):-len('.sqlite')]
        for folder, left in (
                (_harness.SUITE_TMP, 'pg-glibc-nodes.x'),
                (_harness.SUITE_TMP, 'pg-glibc-nodes.x.gone'),
                (_harness.SUITE_TMP, 'pg-glibc-run.x'),
                (_harness.SUITE_TMP, 'pg-glibc-said.x'),
                (_harness.SUITE_TMP, 'pg-glibc-resolve.x'),
                (_harness.SUITE_TMP, 'pg-glibc-steps.x'),
                (self.d, 'node_files.x'), (self.d, f'node_file.{name}.old'),
                (self.d, f'node_file.{name}.new')):
            os.mkdir(os.path.join(folder, left))
            with self.subTest(left=left), self.assertRaisesRegex(
                    AssertionError, 'the run left'):
                held(0, '', self.d, {})
            os.rmdir(os.path.join(folder, left))
        os.mkdir(os.path.join(self.d, 'node_file.other..pair.old'))
        self.assertIsNone(held(0, '', self.d, {}))


class ADatabaseOfAnotherVersion(_Folder):
    """The number run_store draws from the text of its tables (FORMAT) and
    writes into each database it makes: another word, column or table gives
    another number, and a database with another, or with no table at all, is
    refused by the page, by step 11's report and by every function that
    opens one with run_store._open, never read past."""

    SIDES = ('glibc-2.28', 'glibc-2.34')
    READ = {
        'read': 'run', 'read_run': 'run', 'outcome': 'outcome',
        'step0': 'step0', 'latest': 'latest', 'rules': 'rules_notes',
        'charmaps': 'charmap_unsearched', 'aliases': 'alias',
        'measured': 'traced', 'compared': 'tag_version', 'builds': 'build',
        'warnings': 'warning', 'step11': 'change_locale',
        'old_codesets': None, 'step11_groups': 'change_finding',
        'step11_beside': 'table_reason', 'step11_checks': 'check_line',
        'step11_sql': 'ctype_initcap', 'step11_warnings': 'step11_output'}

    def reads(self):
        for name in self.READ:
            f = getattr(rs, name)
            yield name, (lambda db, f=f: f(db, 1)) if name == 'warnings' \
                else f

    def writes(self):
        ok = {'a': ('firm', 'sort table')}
        for name, *given in (
                ('write_run', *self.SIDES, b'/o'),
                ('write_outcome', 'when', 'ended', 0),
                ('write_classes', 'tag', 'tag'),
                ('write_order', 'forward', 'none', 'tag', 'tag'),
                ('write_builds', [(B8, 'a' * 40)]),
                ('write_tags', [('3c03baca37fd', 'good', 'd')]),
                ('write_warning', 1, 'code_not_compared', {}),
                ('write_aliases', ({'a': 'b'}, {'a': 'b'})),
                ('write_step11', (rs.Step11('v', None, 'a' * 64),
                                  rs.Step11('v', 'n', 'b' * 64)), ok,
                 {'a': 'UTF-8'}, [], _harness.bare_checks(ok), [], 'utf-8',
                 [], [], None)):
            yield name, lambda db, f=getattr(rs, name), a=given: f(db, *a)

    def changed(self, name, sql):
        import sqlite3
        db = os.path.join(self.d, f'{name}.sqlite')
        rs.create(db)
        c = sqlite3.connect(db)
        try:
            c.executescript(sql)
        finally:
            c.close()
        return db

    def numbers(self):
        """The number of run_store.py as it is, and with each of its texts
        changed."""
        with open(rs.__file__, encoding='utf-8') as f:
            text = f.read()

        def number(old, new):
            self.assertEqual(text.count(old), 1, old)
            made = {'__name__': 'changed', '__file__': rs.__file__}
            exec(compile(text.replace(old, new), rs.__file__, 'exec'), made)
            return made['FORMAT']
        yield 'as it is', number('TABLES = (', 'TABLES = (')
        yield 'a word more', number(
            "TRANSLIT_STATES = ('no change', 'compared')",
            "TRANSLIT_STATES = ('no change', 'compared', 'new')")
        yield 'a table more', number(
            'TABLES = (', "TABLES = ('CREATE TABLE more (x)', ")
        for table in re.findall(r'^CREATE TABLE (\w+) \($', text, re.M):
            yield f'{table}, a column more', number(
                f'CREATE TABLE {table} (', f'CREATE TABLE {table} (x,')

    def test_the_number_changes_with_the_tables(self):
        import sqlite3
        got = dict(self.numbers())
        self.assertEqual(got['as it is'], rs.FORMAT)
        self.assertEqual(len(got), len(rs.TABLES) + 3)
        self.assertEqual(len(set(got.values())), len(got))
        db = self.changed('as-made', '')
        c = sqlite3.connect(db)
        try:
            self.assertEqual(
                sorted(x for x, in c.execute(
                    "SELECT sql FROM sqlite_master WHERE type = 'table'")),
                sorted(x.strip() for x in rs.TABLES))
        finally:
            c.close()

    def test_every_function_refuses_it(self):
        db = self.changed('other', 'PRAGMA user_version = 5')
        with open(db, 'rb') as f:
            before = f.read()
        for name, call in (*self.reads(), *self.writes()):
            with self.subTest(name), self.assertRaisesRegex(
                    rs.StoreError, 'was made by another version of this '
                                   'tool$'):
                call(db)
        with open(db, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_a_database_with_no_table(self):
        """What a run cut while its database was copied into the folder
        leaves."""
        db = os.path.join(self.d, 'empty.sqlite')
        for name, call in (*self.reads(), *self.writes()):
            open(db, 'w').close()
            with self.subTest(name), self.assertRaisesRegex(
                    rs.StoreError, 'holds no table: the run was cut while '
                                   'it was put there$'):
                call(db)

    def traced_over(self, db, env):
        """write_traced under ENV, over step 11's names in DB."""
        real = rs.write_traced
        with mock.patch.object(rs, 'write_traced', lambda *a: (
                os.environ.update(env), real(*a))), \
                mock.patch.dict(os.environ):
            measured_stored(db, (['a'], ['a']), ({}, {}))

    def test_nothing_is_written_once_the_machines_files_are_gone(self):
        """The folder MACHINES_ENV names not there: a step goes on after
        audit.sh alone was killed. Each function that writes refuses and
        writes nothing, but the one that says how the run ended. With the
        folder there, or none named, it is written."""
        db = os.path.join(self.d, 'gone.sqlite')
        began = rs.create(db)
        with open(db, 'rb') as f:
            before = f.read()
        gone = {rs.MACHINES_ENV: os.path.join(self.d, 'none')}
        said = "the run ended, and its machines' files are gone"
        for name, call in self.writes():
            if name == 'write_outcome':
                continue
            with self.subTest(name), mock.patch.dict(os.environ, gone), \
                    self.assertRaisesRegex(rs.StoreError, said):
                call(db)
        with open(db, 'rb') as f:
            self.assertEqual(f.read(), before)
        # Step 2's names not traced, written only over step 11's names.
        other = os.path.join(self.d, 'traced.sqlite')
        rs.create(other)
        self.assertRaisesRegex(rs.StoreError, said, self.traced_over, other,
                               gone)
        for i, laid in enumerate((self.d, '')):
            with mock.patch.dict(os.environ, {rs.MACHINES_ENV: laid}):
                rs.write_builds(db, [(B8, f'{i}' * 39 + 'a')])
                with contextlib.closing(rs._connect(db, 'rw')) as c:
                    self.assertEqual(c.execute(
                        'DELETE FROM build').rowcount, 1)
        with mock.patch.dict(os.environ, gone):
            rs.write_outcome(db, began, 'stopped', 2, 'x')
            self.assertEqual(rs.outcome(db), (began, 'stopped', 2, 'x'))

    def test_a_table_that_cannot_be_read(self):
        """In SQLite's words, by the function that reads it."""
        rows = ("INSERT INTO sql_state VALUES (1, 'not asked'); "
                + ''.join(f"INSERT INTO step11 VALUES ('{s}', 'v', NULL, "
                          f"'{x * 64}');" for s, x in (('old', 'a'),
                                                       ('new', 'b'))))
        for name, call in self.reads():
            table = self.READ[name]
            db = self.changed(name, rows + (
                f'DROP TABLE {table}' if table else
                'ALTER TABLE verdict RENAME COLUMN codeset_old TO x'))
            with self.subTest(name), self.assertRaisesRegex(
                    rs.StoreError, 'cannot read: no such '
                    + (f'table: {table}$' if table else 'column: ')):
                call(db)

    def test_the_page_and_step_11s_report_refuse_it(self):
        import contextlib
        import io
        import sqlite3
        import locale_order
        import report_html
        step2_files(self.d)
        db = run_db(args(self.d))
        for what, said in (
                ('another number', 'was made by another version of this '
                                   'tool\n'),
                ('no table', 'holds no table: the run was cut while it was '
                             'put there')):
            if what == 'no table':
                open(db, 'w').close()
            else:
                with contextlib.closing(sqlite3.connect(db)) as c:
                    c.execute('PRAGMA user_version = 5')
            for call in (report_html.main,
                         lambda a: locale_order.print_stored(*a)):
                out, err = io.StringIO(), io.StringIO()
                with self.subTest(what, call=call), \
                        contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(err):
                    try:
                        code = call([db])
                    except SystemExit as e:
                        code = e.code
                    self.assertIn(code, (1, 2))
                    self.assertIn(said, err.getvalue())
                    self.assertEqual(out.getvalue(), '')
            self.assertEqual([n for n in os.listdir(self.d)
                              if n.startswith('report.')], [])


class TheRunsFacts(unittest.TestCase):
    """scripts/run_store.py: the database made with no run and not ended,
    and moved whole once its run is written (create, place); what step 0
    read of each side, and step 0 stopped when the run's database is not
    there; what only audit.sh knows of the run and the order check's words,
    which the sides write and report_data reads (run_args); each build's
    commit, which the sides record and the steps read back, and the folder
    of each machine's file drawn from the run (glibc_locale_data). Each
    value outside its set, one machine's file or one typed side without the
    other, an empty value, a second write of the order words: refused by
    the writer, and by the table's own checks for a row written past it. A
    file missing or not a database, one with no run or two, the order words
    not written yet: refused when it is read, never read as a run. And no
    page is written from a database report_data
    refuses, nor from one that is not the file of the folder and pair it
    names."""

    SIDES = ('glibc-2.28', 'glibc-2.34')

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='run_store_')
        self.addCleanup(shutil.rmtree, self.d, True)
        self.db = os.path.join(self.d, f'run.{PAIR}.sqlite')

    def made(self, machines=None, asked=None, order=True):
        rs.create(self.db)
        rs.write_run(self.db, *self.SIDES, os.fsencode(self.d), machines,
                     asked)
        if order:
            rs.write_order(self.db, 'forward', 'none', 'tag', 'tag')
        return self.db

    def test_written_and_read_back(self):
        """Each fact as given: the machines' files as bytes, a name that
        is not UTF-8 included; the sides typed."""
        self.made((b'/home/caf\xe9/a.tar.gz', b'/b'), ('latest-el8', 'x'))
        r = rs.read(self.db)
        self.assertEqual(r, rs.Run(
            'glibc-2.28', 'glibc-2.34', b'/home/caf\xe9/a.tar.gz', b'/b',
            os.fsencode(self.d), 'latest-el8', 'x', 'forward', 'none', 'tag',
            'tag'))

    def test_a_machine_file_not_utf8_reaches_the_report(self):
        """A Latin-1 machine's file name stored as its bytes: the report
        names it with its byte that is not UTF-8 written \\xNN, the other
        file as given."""
        step2_files(self.d)
        step11_files(self.d)
        self.made((b'/home/dba/caf\xe9/rhel8.tar.gz', b'/m/new'))
        a = args(self.d)
        step2_stored(self.db, a, step1_stored(self.db, a))
        r = rd.read(self.db)
        self.assertEqual(r['run']['machines'],
                         {'state': 'given',
                          'old': '/home/dba/caf\\xe9/rhel8.tar.gz',
                          'new': '/m/new'})

    def test_the_writer_refuses(self):
        """A refused run writes nothing: the database made for it holds
        no run."""
        rs.create(self.db)
        for what, call, message in (
                ('old empty', lambda: rs.write_run(
                    self.db, '', 'b', b'/o'), 'not a name'),
                ('new empty', lambda: rs.write_run(
                    self.db, 'a', '', b'/o'), 'not a name'),
                ('out_dir empty', lambda: rs.write_run(
                    self.db, 'a', 'b', b''), 'not a path'),
                ('out_dir as text', lambda: rs.write_run(
                    self.db, 'a', 'b', '/o'), 'not a path'),
                ('one machine file empty', lambda: rs.write_run(
                    self.db, 'a', 'b', b'/o', (b'/a', b'')), 'not a path'),
                ('three machine files', lambda: rs.write_run(
                    self.db, 'a', 'b', b'/o', (b'/a', b'/b', b'/c')),
                 'not two files'),
                ('one side asked empty', lambda: rs.write_run(
                    self.db, 'a', 'b', b'/o', None, ('latest-el9', '')),
                 'not a name'),
                ('a side not UTF-8', lambda: rs.write_run(
                    self.db, os.fsdecode(b'caf\xe9'), 'b', b'/o'),
                 'not UTF-8')):
            with self.subTest(what):
                with self.assertRaisesRegex(rs.StoreError, message):
                    call()
                self.assertEqual(os.listdir(self.d),
                                 [os.path.basename(self.db)])
                with self.assertRaisesRegex(rs.StoreError, 'holds 0 runs'):
                    rs.read_run(self.db)

    def test_made_with_no_run(self):
        """Made with every table and no run: refused when it is read
        as a run, and its run is written once."""
        rs.create(self.db)
        for read in (rs.read, rs.read_run):
            with self.assertRaisesRegex(rs.StoreError, 'holds 0 runs'):
                read(self.db)
        self.assertEqual(rs.builds(self.db), {})
        self.assertEqual(rs.warnings(self.db, 1), [])
        self.assertEqual(rs.compared(self.db), rs.Compared([], {}, {}, {}))
        rs.write_run(self.db, *self.SIDES, os.fsencode(self.d))
        with self.assertRaisesRegex(rs.StoreError, 'cannot write the run'):
            rs.write_run(self.db, *self.SIDES, os.fsencode(self.d))
        self.assertEqual(rs.read_run(self.db).old, self.SIDES[0])

    def test_written_where_it_was_made_then_moved(self):
        """place: the run written into the database made for it, which
        is then in DEST alone, every table and fact as written."""
        import sqlite3
        made = os.path.join(self.d, 'made', 'run.sqlite')
        os.mkdir(os.path.dirname(made))
        rs.create(made)
        with sqlite3.connect(made) as c:
            schema = sorted(c.execute('SELECT name, sql FROM sqlite_master'))
            self.assertEqual(c.execute('PRAGMA user_version').fetchone(),
                             (rs.FORMAT,))
        c.close()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = rs.main(['place', f'--db={made}', f'--to={self.db}',
                           f'--old={self.SIDES[0]}', f'--new={self.SIDES[1]}',
                           f'--out-dir={self.d}', '--old-node=/a',
                           '--new-node=/b', '--old-asked=latest-el8',
                           '--new-asked=latest-el9'])
        self.assertEqual((got, err.getvalue()), (0, ''))
        self.assertEqual(os.listdir(os.path.dirname(made)), [])
        self.assertEqual(sorted(os.listdir(self.d)),
                         ['made', os.path.basename(self.db)])
        self.assertEqual(rs.read_run(self.db), rs.Run(
            *self.SIDES, b'/a', b'/b', os.fsencode(self.d), 'latest-el8',
            'latest-el9', None, None, None, None))
        with sqlite3.connect(self.db) as c:
            self.assertEqual(sorted(c.execute(
                'SELECT name, sql FROM sqlite_master')), schema)
            self.assertEqual(c.execute('PRAGMA user_version').fetchone(),
                             (rs.FORMAT,))
        c.close()

    def test_moved_only_where_nothing_is(self):
        """move refuses an earlier run's file or journal at DEST, and a
        folder DEST cannot be made in, in SQLite's words: the database made
        for the run stays where it was, for on_exit to store as stopped."""
        made = os.path.join(self.d, 'made.sqlite')
        rs.create(made)
        rs.write_run(made, *self.SIDES, os.fsencode(self.d))
        for name in (self.db, self.db + '-journal'):
            with self.subTest(name):
                write(self.d, os.path.basename(name), 'x')
                with self.assertRaisesRegex(rs.StoreError, 'there already'):
                    rs.move(made, self.db)
                os.remove(name)
                self.assertEqual(os.listdir(self.d), ['made.sqlite'])
        nowhere = os.path.join(self.d, 'no-such-folder', 'run.sqlite')
        with self.assertRaisesRegex(
                rs.StoreError, f'^{re.escape(nowhere)}: cannot open: '):
            rs.move(made, nowhere)
        self.assertEqual(os.listdir(self.d), ['made.sqlite'])
        with self.assertRaisesRegex(rs.StoreError, 'never created'):
            rs.move(os.path.join(self.d, 'none.sqlite'), self.db)

    def test_latest_written_and_read_back(self):
        """What latest-elN resolved of each N, once, read back as written;
        none written reads as none; refused: no N, an N that is not a whole
        number, an empty folder or date, an N twice."""
        rs.create(self.db)
        self.assertEqual(rs.latest(self.db), {})
        rows = {8: ('https://m/pub/rocky/8', '1763704920'),
                9: ('https://m/pub/rocky/9', None)}
        for bad, message in (
                ({}, 'nothing to write'),
                ({'9': ('f', None)}, 'not a whole number'),
                ({-1: ('f', None)}, 'not a whole number'),
                ({True: ('f', None)}, 'not a whole number'),
                ({9: ('', None)}, 'not a name'),
                ({9: ('f', '')}, 'not a name')):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(rs.StoreError, message):
                    rs.write_latest(self.db, bad)
                self.assertEqual(rs.latest(self.db), {})
        rs.write_latest(self.db, rows)
        self.assertEqual({n: tuple(r) for n, r in rs.latest(self.db).items()},
                         rows)
        with self.assertRaisesRegex(rs.StoreError,
                                    'cannot write what latest-elN'):
            rs.write_latest(self.db, {9: ('f', None)})
        os.remove(self.db)
        with self.assertRaisesRegex(rs.StoreError, 'is not there'):
            rs.latest(self.db)
        write(self.d, os.path.basename(self.db), 'not a database')
        with self.assertRaisesRegex(rs.StoreError, 'cannot read'):
            rs.latest(self.db)

    def test_a_refusal_to_record_stops_latest(self):
        """glibc_locale_data.py latest, under audit.sh, with no run's
        database at the path RUN_DB_ENV names: stopped with its reason,
        exit 2, before anything is printed."""
        import build_sources as bs
        import glibc_locale_data as g
        got = bs.Latest('glibc-2.34-275.el9_8', 'https://m/', 'pub/rocky/9',
                        '1763704920')
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: self.db}), \
                mock.patch.object(bs, 'latest', lambda n: got), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            g._main(['latest', '--to', os.path.join(self.d, 'sides'),
                     'glibc-2.28', 'latest-el9'])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn('cannot record what latest-elN resolved',
                      err.getvalue())
        self.assertIn('the run was never created', err.getvalue())
        self.assertEqual(out.getvalue(), '')

    def test_latest_drawn_from_the_rows_and_the_sides(self):
        """latest_draw: each N typed, once, in the order of the sides,
        named as first typed, its build the side's; the folder and the
        date of its row; refused: a row of an N no side names, an N typed
        with no row."""
        import glibc_locale_data as g
        rows = {9: ('https://m/pub/rocky/9', '1763704920'),
                10: ('https://m/pub/rocky/10', None)}
        b9, b10 = 'glibc-2.34-1.el9', 'glibc-2.39-1.el10'
        self.assertEqual(g.latest_draw(
            ['latest-el9', 'latest-el10'], [b9, b10], rows), [
            {'name': 'latest-el9', 'build': b9,
             'folder': 'https://m/pub/rocky/9',
             'when': {'state': 'dated', 'utc': '2025-11-21 06:02 UTC'}},
            {'name': 'latest-el10', 'build': b10,
             'folder': 'https://m/pub/rocky/10',
             'when': {'state': 'no date'}}])
        self.assertEqual([e['name'] for e in g.latest_draw(
            ['latest-el9', 'latest-el09'], [b9, b9], {9: rows[9]})],
            ['latest-el9'])
        self.assertEqual([e['name'] for e in g.latest_draw(
            ['latest-el09', 'latest-el9'], [b9, b9], {9: rows[9]})],
            ['latest-el09'])
        self.assertEqual([e['name'] for e in g.latest_draw(
            ['glibc-2.28', 'latest-el10'], ['glibc-2.28', b10],
            {10: rows[10]})], ['latest-el10'])
        for asked, got, message in (
                (['glibc-2.28', 'latest-el10'], rows, r'written for N'),
                (['latest-el9', 'latest-el10'], {9: rows[9]},
                 'latest-el10 resolved to nothing')):
            with self.subTest(asked=asked):
                with self.assertRaisesRegex(g.LatestUnfit, message):
                    g.latest_draw(asked, [b9, b10], got)

    def test_step0_written_and_read_back(self):
        """What step 0 read of each side, once, read back as written;
        none written reads as none; refused: not two sides, an empty
        value, a second write."""
        rs.create(self.db)
        self.assertEqual(rs.step0(self.db), [])
        facts = [('glibc-2.28', 'glibc-2.28-1.el8', 'why'),
                 ('glibc-2.34-1.el9', 'glibc-2.34-1.el9', None)]
        for bad, message in (
                (facts[:1], 'not two sides'),
                ([('', 'b', None), facts[1]], 'not a name'),
                ([('a', '', None), facts[1]], 'not a name'),
                ([('a', 'b', ''), facts[1]], 'not a name')):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(rs.StoreError, message):
                    rs.write_step0(self.db, bad)
                self.assertEqual(rs.step0(self.db), [])
        rs.write_step0(self.db, facts)
        self.assertEqual([tuple(r) for r in rs.step0(self.db)], facts)
        with self.assertRaisesRegex(rs.StoreError, "cannot write step 0's"):
            rs.write_step0(self.db, facts)

    def test_a_refusal_to_record_stops_step_0(self):
        """glibc_locale_data.py machines, under audit.sh, with no run's
        database at the path RUN_DB_ENV names: stopped with its reason,
        exit 2, before anything is printed."""
        import glibc_locale_data as g
        folders = []
        for side in ('old', 'new'):
            folders.append(os.path.join(self.d, side))
            os.makedirs(os.path.join(folders[-1], 'locales'))
        b8, b9 = 'glibc-2.28-251.el8_10.40', 'glibc-2.34-275.el9_8'
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: self.db}), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            g._main(['machines', '--to', os.path.join(self.d, 'sides'),
                     'glibc-2.28', b9, b8 + '.x86_64', b9 + '.x86_64']
                    + folders)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn('cannot record what step 0 read', err.getvalue())
        self.assertIn('the run was never created', err.getvalue())
        self.assertEqual(out.getvalue(), '')

    def test_one_without_the_other_on_the_command_line(self):
        rs.create(self.db)
        dest = os.path.join(self.d, 'placed.sqlite')
        for more, message in (
                (['--old-node=/a'], '--old-node and --new-node go together'),
                (['--new-node=/b'], '--old-node and --new-node go together'),
                (['--old-asked=latest-el9'],
                 '--old-asked and --new-asked go together'),
                (['--old-node=', '--new-node=/b'], 'not a path')):
            with self.subTest(more):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    got = rs.main(['place', f'--db={self.db}',
                                   f'--to={dest}', '--old=a', '--new=b',
                                   f'--out-dir={self.d}'] + more)
                self.assertEqual(got, 2)
                self.assertIn(message, err.getvalue())
                self.assertEqual(os.listdir(self.d),
                                 [os.path.basename(self.db)])

    def test_an_earlier_runs_file_is_not_written_over(self):
        for name in (self.db, self.db + '-journal'):
            with self.subTest(name):
                write(self.d, os.path.basename(name), 'x')
                with self.assertRaisesRegex(rs.StoreError, 'there already'):
                    self.made()
                os.remove(name)

    def test_the_order_words_refused(self):
        for i, (what, allowed) in enumerate((
                ('order', rs.ORDERS), ('nothing compared', rs.NOTHING),
                ('old class', rs.CLASSES), ('new class', rs.CLASSES))):
            with self.subTest(what):
                self.made(order=False)
                words = ['forward', 'none', 'tag', 'tag']
                words[i] = 'reversed'
                with self.assertRaisesRegex(rs.StoreError,
                                            f'{what} .* is none of'):
                    rs.write_order(self.db, *words)
                with self.assertRaisesRegex(rs.StoreError, 'never written'):
                    rs.read(self.db)
                os.remove(self.db)

    def test_the_order_words_once_and_on_a_run(self):
        with self.assertRaisesRegex(rs.StoreError, 'never created'):
            rs.write_order(self.db, 'forward', 'none', 'tag', 'tag')
        self.assertEqual(os.listdir(self.d), [])
        self.made()
        with self.assertRaisesRegex(rs.StoreError, 'still to be written'):
            rs.write_order(self.db, 'same', 'commit', 'tag', 'tag')
        self.assertEqual(rs.read(self.db).order, 'forward')

    def test_the_classes_before_the_order_words(self):
        """Each side's class, once, before the order words: read during
        the run, the run refused until the order words are there, which
        then take the same classes, never others."""
        self.made(order=False)
        rs.write_classes(self.db, 'tag', 'commit')
        r = rs.read_run(self.db)
        self.assertEqual((r.old_class, r.new_class, r.order),
                         ('tag', 'commit', None))
        with self.assertRaisesRegex(rs.StoreError,
                                    'the order words were never written'):
            rs.read(self.db)
        with self.assertRaisesRegex(rs.StoreError, 'still to be written'):
            rs.write_classes(self.db, 'tag', 'tag')
        with self.assertRaisesRegex(rs.StoreError,
                                    "the classes written are 'tag' and "
                                    "'commit', not 'tag' and 'tag'"):
            rs.write_order(self.db, 'forward', 'none', 'tag', 'tag')
        rs.write_order(self.db, 'forward', 'none', 'tag', 'commit')
        self.assertEqual(rs.read(self.db).order, 'forward')

    def test_the_builds_written_and_read_back(self):
        """Each build's commit, once a build: one given twice is one row;
        read back as written, during the run (the order words not written
        yet) as after it."""
        self.made(order=False)
        c40, c64 = 'a' * 40, 'b' * 64
        rs.write_builds(self.db, [(B8, c40), (B9, c64), (B8, c40)])
        self.assertEqual(rs.builds(self.db), {B8: c40, B9: c64})
        self.assertEqual(rs.read_run(self.db).order, None)
        rs.write_order(self.db, 'forward', 'none', 'build', 'build')
        self.assertEqual(rs.builds(self.db), {B8: c40, B9: c64})
        self.assertEqual(rs.read_run(self.db), rs.read(self.db))

    def test_the_builds_refused(self):
        """A build that is not a name, a commit that is not 40 or 64
        lowercase hex, one build with two commits, a run never created:
        refused by the writer, which writes no row of them; and a row
        past the writer refused by the table."""
        import sqlite3
        self.made()
        for what, builds, message in (
                ('an empty build', [('', 'a' * 40)], 'not a name'),
                ('a short commit', [(B8, 'a' * 12)], 'not a commit'),
                ('an upper-case commit', [(B8, 'A' * 40)], 'not a commit'),
                ('not hex', [(B8, 'g' * 40)], 'not a commit'),
                ('no commit', [(B8, None)], 'not a commit'),
                ('one build, two commits', [(B8, 'a' * 40), (B8, 'b' * 40)],
                 'cannot write the builds')):
            with self.subTest(what):
                with self.assertRaisesRegex(rs.StoreError, message):
                    rs.write_builds(self.db, builds)
                self.assertEqual(rs.builds(self.db), {})
        with self.assertRaisesRegex(rs.StoreError, 'never created'):
            rs.write_builds(os.path.join(self.d, 'none.sqlite'),
                            [(B8, 'a' * 40)])
        for what, sql in (
                ('an empty build', "INSERT INTO build VALUES ('', '%s')"
                 % ('a' * 40)),
                ('a short commit', "INSERT INTO build VALUES ('b', 'abc')"),
                ('not hex', "INSERT INTO build VALUES ('b', '%s')"
                 % ('g' * 40)),
                ('a build as bytes', "INSERT INTO build VALUES (x'62', '%s')"
                 % ('a' * 40)),
                ('a commit as bytes', "INSERT INTO build VALUES ('b', x'%s')"
                 % ('61' * 40)),
                ('no commit', "INSERT INTO build (name) VALUES ('b')")):
            with self.subTest(what):
                c = sqlite3.connect(self.db)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql)
                finally:
                    c.close()

    def test_the_builds_reader_refuses(self):
        """No database: refused, never read as a run with no builds."""
        with self.assertRaisesRegex(rs.StoreError, 'is not there'):
            rs.builds(self.db)

    def test_read_during_the_run(self):
        """read_run reads a run whose order words are not written yet."""
        self.made(order=False)
        self.assertEqual(rs.read_run(self.db).order, None)

    def test_the_sides_die_when_they_cannot_record(self):
        """glibc_locale_data.write_recorded: a run's database it cannot
        write the builds into stops the sides, naming why; never a run
        whose steps find no commit later."""
        import glibc_locale_data as g
        sd = SimpleNamespace(build=B8, ref='a' * 40)
        err = io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: self.db}), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            g.write_recorded([sd])
        self.assertEqual(cm.exception.code, 2)
        self.assertIn("cannot record the builds' commits", err.getvalue())
        self.assertIn('the run was never created', err.getvalue())

    def test_the_sides_die_when_they_cannot_record_the_order_words(self):
        """glibc_locale_data.write_order_words: a run's database it cannot
        write the order check's words into (never created, or its words
        written already) stops the sides, naming why; never a run whose
        words audit.sh finds unwritten later, nor one written twice."""
        import glibc_locale_data as g
        sides = (SimpleNamespace(kind='build', build=B8, ref='a' * 40),
                 SimpleNamespace(kind='build', build=B9, ref='b' * 40))
        for what, made, said in (('never created', False,
                                  'the run was never created'),
                                 ('written already', True,
                                  'still to be written')):
            with self.subTest(what):
                if made:
                    self.made()
                err = io.StringIO()
                with mock.patch.dict(os.environ, {g.RUN_DB_ENV: self.db}), \
                        contextlib.redirect_stderr(err), \
                        self.assertRaises(SystemExit) as cm:
                    g.write_order_words(None, sides, 'same', 'commit')
                self.assertEqual(cm.exception.code, 2)
                self.assertIn("cannot record the order check's words",
                              err.getvalue())
                self.assertIn(said, err.getvalue())
                if made:
                    self.assertEqual(rs.read(self.db).order, 'forward')
                else:
                    self.assertEqual(os.listdir(self.d), [])

    def test_a_step_dies_when_the_builds_cannot_be_read(self):
        """glibc_locale_data._recorded_commit: a run's database whose table
        build cannot be read stops the step, naming the build and why;
        never read as a run that recorded none."""
        import sqlite3
        import glibc_locale_data as g
        self.made()
        c = sqlite3.connect(self.db)
        try:
            c.execute('DROP TABLE build')
            c.commit()
        finally:
            c.close()
        err = io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: self.db}), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            g._recorded_commit(self.d, B8, 'm', 'x')
        self.assertEqual(cm.exception.code, 2)
        self.assertIn(f"cannot read the build {B8}: the run's database",
                      err.getvalue())
        self.assertIn('cannot be read', err.getvalue())

    def test_the_machines_folders_drawn_from_the_run(self):
        """glibc_locale_data.machine_folders: the folder audit.sh lays each
        machine's file out in, old/ or new/ of the one MACHINES_ENV names,
        for a side that is `name` and a build; the old side's first when
        both are; none without the machines' files, when both sides are
        read as their tags (a file that fell back), or for another build; a
        database that cannot be read dies, and so does a side to be read
        with nothing that says where."""
        import glibc_locale_data as g
        cases = (
            ((B8, B9), True, B8, ['old']),
            ((B8, B9), True, B9, ['new']),
            ((B8, B8), True, B8, ['old', 'new']),
            ((B8, B9), True, 'glibc-2.39-1.el10', []),
            ((B8, B9), False, B8, []),
            (('glibc-2.28', 'glibc-2.34'), True, B8, []))
        for sides, machines, name, want in cases:
            with self.subTest(sides=sides, machines=machines, name=name):
                for n in os.listdir(self.d):
                    os.remove(os.path.join(self.d, n))
                rs.create(self.db)
                rs.write_run(self.db, *sides, os.fsencode(self.d),
                             (b'/a', b'/b') if machines else None)
                with mock.patch.dict(os.environ, {
                        g.RUN_DB_ENV: self.db, rs.MACHINES_ENV: '/laid'}):
                    self.assertEqual(g.machine_folders(name),
                                     [f'/laid/{s}' for s in want])
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(g.RUN_DB_ENV, None)
            self.assertEqual(g.machine_folders(B8), [])
        # Nothing says where the files are laid out: unset, or empty, as
        # audit.sh exports it without them.
        for p in (self.db, self.db + '-journal'):
            if os.path.exists(p):
                os.remove(p)
        rs.create(self.db)
        rs.write_run(self.db, B8, B9, os.fsencode(self.d), (b'/a', b'/b'))
        for laid in (None, ''):
            err = io.StringIO()
            with self.subTest(laid=laid), mock.patch.dict(os.environ, {
                    g.RUN_DB_ENV: self.db}), mock.patch('sys.stderr', err):
                os.environ.pop(rs.MACHINES_ENV, None)
                if laid is not None:
                    os.environ[rs.MACHINES_ENV] = laid
                with self.assertRaises(SystemExit) as e:
                    g.machine_folders(B8)
                self.assertEqual(e.exception.code, 2)
                self.assertIn('does not say where they are laid out',
                              ' '.join(err.getvalue().split()))
        os.remove(self.db)
        err = io.StringIO()
        with mock.patch.dict(os.environ, {g.RUN_DB_ENV: self.db}), \
                contextlib.redirect_stderr(err), \
                self.assertRaises(SystemExit) as cm:
            g.machine_folders(B8)
        self.assertEqual(cm.exception.code, 2)
        self.assertIn(f"cannot read the build {B8}: the run's database",
                      err.getvalue())

    def test_the_tables_checks(self):
        """A row the writer did not check is refused by the table."""
        import sqlite3
        self.made(order=False)
        for what, sql in (
                ('one machine', "UPDATE run SET machine_old = x'2f61'"),
                ('one side asked', "UPDATE run SET old_asked = 'a'"),
                ('an order outside', "UPDATE run SET ord = 'backward', "
                 "nothing_compared = 'none', old_class = 'tag', "
                 "new_class = 'tag'"),
                ('a class outside', "UPDATE run SET ord = 'forward', "
                 "nothing_compared = 'none', old_class = 'ref', "
                 "new_class = 'tag'"),
                ('words in part', "UPDATE run SET ord = 'forward'"),
                ('a path as text', "UPDATE run SET out_dir = '/o'"),
                ('a second row', "INSERT INTO run (id, old, new, out_dir) "
                 "VALUES (2, 'a', 'b', x'2f')"),
                ('an empty side', "UPDATE run SET old = ''"),
                ('a side as bytes', "UPDATE run SET old = x'61'"),
                ('an empty new side', "UPDATE run SET new = ''"),
                ('a new side as bytes', "UPDATE run SET new = x'61'"),
                ('an empty folder', "UPDATE run SET out_dir = x''"),
                ('an old machine as text', "UPDATE run SET machine_old = "
                 "'/a', machine_new = x'2f62'"),
                ('an old machine empty', "UPDATE run SET machine_old = x'', "
                 "machine_new = x'2f62'"),
                ('a new machine as text', "UPDATE run SET machine_old = "
                 "x'2f61', machine_new = '/b'"),
                ('a new machine empty', "UPDATE run SET machine_old = "
                 "x'2f61', machine_new = x''"),
                ('an old side asked empty', "UPDATE run SET old_asked = '', "
                 "new_asked = 'b'"),
                ('an old side asked as bytes', "UPDATE run SET old_asked = "
                 "x'61', new_asked = 'b'"),
                ('a new side asked empty', "UPDATE run SET old_asked = 'a', "
                 "new_asked = ''"),
                ('a new side asked as bytes', "UPDATE run SET old_asked = "
                 "'a', new_asked = x'62'"),
                ('nothing compared outside', "UPDATE run SET ord = "
                 "'forward', nothing_compared = 'all', old_class = 'tag', "
                 "new_class = 'tag'"),
                ('a new class outside', "UPDATE run SET ord = 'forward', "
                 "nothing_compared = 'none', old_class = 'tag', "
                 "new_class = 'ref'")):
            with self.subTest(what):
                c = sqlite3.connect(self.db)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql)
                finally:
                    c.close()

    def test_the_reader_refuses(self):
        def twice():
            import sqlite3
            c = sqlite3.connect(self.made())
            try:
                c.executescript('CREATE TABLE two AS SELECT * FROM run; '
                                'INSERT INTO two SELECT * FROM run; '
                                'DROP TABLE run; '
                                'ALTER TABLE two RENAME TO run')
            finally:
                c.close()
        cases = (
            ('missing', lambda: None, 'is not there'),
            ('not a database', lambda: write(
                self.d, os.path.basename(self.db), 'x' * 200),
             'not a database'),
            ('no row', lambda: rs.create(self.db), 'holds 0 runs, not one'),
            ('two rows', twice, 'holds 2 runs, not one'),
            ('the words not written', lambda: self.made(order=False),
             'never written'))
        for what, make, message in cases:
            with self.subTest(what):
                for n in os.listdir(self.d):
                    os.remove(os.path.join(self.d, n))
                make()
                with self.assertRaisesRegex(rs.StoreError, message):
                    rs.read(self.db)

    def no_report(self, db=None):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            got = page_main([db or self.db])
        self.assertEqual(got, 1)
        self.assertEqual([n for n in os.listdir(self.d)
                          if n.startswith('report.')], [])
        return err.getvalue()

    def test_report_data_writes_no_report_from_a_run_it_refuses(self):
        step2_files(self.d)
        self.assertIn('is not there', self.no_report())
        self.made(order=False)
        self.assertIn('never written', self.no_report())

    def test_report_data_reads_the_folders_own_file(self):
        """The database of another pair, or of another folder, is not
        this run's."""
        step2_files(self.d)
        step1_stored(self.made(), args(self.d))
        other = os.path.join(self.d, 'run.glibc-2.28..glibc-2.39.sqlite')
        shutil.copy(self.db, other)
        self.assertIn('the file of the run it holds', self.no_report(other))
        os.remove(other)
        d2 = tempfile.mkdtemp(prefix='run_store_')
        self.addCleanup(shutil.rmtree, d2, True)
        there = os.path.join(d2, os.path.basename(self.db))
        shutil.copy(self.db, there)
        self.assertIn('the file of the run it holds', self.no_report(there))
        self.assertEqual(page_main([self.db]), 0)

    def test_a_folder_named_with_two_slashes(self):
        """//tmp/x is the folder /tmp/x as given (PG_GLIBC_AUDIT_OUT, or
        $HOME/x with HOME=/): written, read back and reported, as a path
        never taken for the name of a host."""
        step2_files(self.d)
        out = '/' + self.d
        db = os.path.join(out, os.path.basename(self.db))
        rs.create(db)
        rs.write_run(db, *self.SIDES, os.fsencode(out))
        rs.write_order(db, 'forward', 'none', 'tag', 'tag')
        step1_stored(db, args(self.d))
        self.assertEqual(rs.read(db).out_dir, os.fsencode(out))
        self.assertEqual(page_main([db]), 0)
        self.assertEqual([n for n in os.listdir(self.d)
                          if n.startswith('report.')], [f'report.{PAIR}.html'])

    def test_what_report_data_draws(self):
        """The route and the word by pair_noun's and pair_word's rules,
        the side that is a tag on the sides route, step 11 exactly with
        the machines' files, for each pair of classes audit.sh accepts."""
        for oc, nc, route, word, tag_side in (
                ('tag', 'tag', 'tags', 'tags', ''),
                ('tag', 'commit', 'tags', 'sides', ''),
                ('commit', 'tag', 'tags', 'sides', ''),
                ('commit', 'commit', 'tags', 'sides', ''),
                ('build', 'build', 'builds', 'builds', ''),
                ('tag', 'build', 'sides', 'sides', 'old'),
                ('commit', 'build', 'sides', 'sides', 'old'),
                ('build', 'tag', 'sides', 'sides', 'new'),
                ('build', 'commit', 'sides', 'sides', 'new')):
            for machines in (None, (b'/a', b'/b')):
                with self.subTest(oc=oc, nc=nc, machines=machines):
                    for n in os.listdir(self.d):
                        os.remove(os.path.join(self.d, n))
                    rs.create(self.db)
                    rs.write_run(self.db, *self.SIDES, os.fsencode(self.d),
                                 machines)
                    rs.write_order(self.db, 'forward', 'none', oc, nc)
                    a = rd.run_args(self.db)
                    self.assertEqual(
                        (a.route, a.order_words, a.tag_side, a.step11,
                         a.old_node, a.new_node, a.pair, a.out_dir),
                        (route, f'forward none {oc} {nc} {word}', tag_side,
                         machines is not None,
                         '/a' if machines else '', '/b' if machines else '',
                         PAIR, self.d))


class StepElevensVerdictsStored(unittest.TestCase):
    """run_store's step11 and verdict: written once by step 11 and read back
    as written, a name not UTF-8 included, changed and not; every refusal of
    the writer, and each CHECK of the two tables by a row only it refuses."""

    SIDES = [('glibc 2.28', 'glibc-2.28-251.el8', 'a' * 64),
             ('glibc 2.34', 'glibc-2.34-100.el9', 'b' * 64)]

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step11-stored-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def made(self):
        db = os.path.join(self.d, f'run{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        return db

    def refused(self, call, message):
        with self.assertRaisesRegex(rs.StoreError, message):
            call()

    def test_written_and_read_back(self):
        db = self.made()
        self.assertIsNone(rs.step11(db))
        odd = b'caf\xe9'.decode('utf-8', 'surrogateescape')
        # Every pair VERDICT_BASES allows, each at least once.
        v = {'C': ('firm', 'built in'), 'POSIX': ('firm', 'built in'),
             odd: ('changed', '-'), 'th_TH': ('refused', 'new'),
             'sv_SE': ('firm', 'sort table, not measured'),
             'x': ('only old', '-'), 'y': ('only new', '-'),
             'C.utf8': ('firm', 'no levels'),
             'en_US': ('firm', 'sort table'),
             'zz_NL': ('firm', 'no levels, not measured'),
             'xx_YY': ('far', '-'), 'ja_JP': ('unmeasured', '-'),
             'ko_KR': ('refused', 'both'), 'zh_TW': ('refused', 'old'),
             b'ni\xf1o'.decode('utf-8', 'surrogateescape'): ('far', '-')}
        self.assertEqual(sorted(set(v.values())),
                         sorted(rs.VERDICT_BASES + (rs.CHANGED,)))
        self.assertIsNone(rs.old_codesets(db))
        # An encoding not UTF-8, one not read, and none for 'y', which the
        # old machine does not hold; odd's, changed, from its group.
        _harness.write_step11(db, self.SIDES, v, codesets={
            'x': b'E\xe9'.decode('utf-8', 'surrogateescape'),
            'ja_JP': 'unknown'})
        sides, got = rs.step11(db)
        self.assertEqual([tuple(x) for x in sides], self.SIDES)
        self.assertEqual(got, v)
        self.assertEqual(rs.old_codesets(db), {
            **{n: 'UTF-8' for n in v if n != 'y'}, odd: 'unknown',
            'x': 'E\udce9', 'ja_JP': 'unknown'})
        self.assertEqual(rs.measured(db), None)

    def test_the_writer_refuses(self):
        db = self.made()
        odd = '\ud83d'
        ok = {'a': ('firm', 'sort table')}
        g = [_harness.table_alone_group(['b'])]
        B = _harness.bare_checks(ok)
        C = {'a': 'UTF-8'}
        for call, message in (
                (lambda: rs.write_step11(db, self.SIDES[:1], ok, C, g, B, [],
                                         'utf-8', [], [], None),
                 'gave the machines'),
                (lambda: rs.write_step11(db, 'ab', ok, C, g, B, [],
                'utf-8', [], [], None),
                 'gave the machines'),
                (lambda: rs.write_step11(db, [('o',), self.SIDES[1]], ok, C, g,
                                         B, [],
                                         'utf-8',
                                         [], [], None), 'gave the old machine'),
                (lambda: rs.write_step11(db, ['ab', self.SIDES[1]], ok, C, g,
                                         B, [],
                                         'utf-8',
                                         [], [], None), 'gave the old machine'),
                (lambda: rs.write_step11(db, [('', 'o', 'a' * 64),
                                              self.SIDES[1]], ok, C, g, B, [],
                                         'utf-8', [], [], None),
                 'old machine glibc version'),
                (lambda: rs.write_step11(db, [(None, 'o', 'a' * 64),
                                              self.SIDES[1]], ok, C, g, B, [],
                                         'utf-8', [], [], None),
                 'old machine glibc version'),
                (lambda: rs.write_step11(db, [('v', '', 'a' * 64),
                                              self.SIDES[1]], ok, C, g, B, [],
                                         'utf-8', [], [], None),
                 'old machine build'),
                (lambda: rs.write_step11(db, [('v', '\udcff', 'a' * 64),
                                              self.SIDES[1]], ok, C, g, B, [],
                                         'utf-8', [], [], None),
                 'old machine build .* is not UTF-8'),
                (lambda: rs.write_step11(db, [('v', None, 'A' * 64),
                                              self.SIDES[1]], ok, C, g, B, [],
                                         'utf-8', [], [], None),
                 'old measurement sha256 .* is not 64 lowercase hex'),
                (lambda: rs.write_step11(db, [self.SIDES[0], ('v', None,
                                                              'b' * 63)],
                                         ok, C, g, B, [], 'utf-8', [], [],
                                         None),
                 'new measurement sha256 .* is not 64 lowercase hex'),
                (lambda: rs.write_step11(db, self.SIDES, {}, {}, [], B, [],
                                         'utf-8', [], [], None),
                 'gave no locale'),
                (lambda: rs.write_step11(db, self.SIDES, [('a', 'firm')], C, g,
                                         B, [],
                                         'utf-8', [], [], None),
                 'gave the verdicts'),
                (lambda: rs.write_step11(db, self.SIDES,
                                         {'a': ('moved', '-')}, C, g, B, [],
                                         'utf-8', [], [], None),
                 'none of VERDICT_BASES'),
                (lambda: rs.write_step11(db, self.SIDES,
                                         {'a': ('changed', '-')}, C, g, B, [],
                                         'utf-8', [], [], None),
                 'none of VERDICT_BASES'),
                (lambda: rs.write_step11(db, self.SIDES, {'a': 'firm'}, C, g,
                                         B, [],
                                         'utf-8',
                                         [], [], None),
                 'none of VERDICT_BASES'),
                (lambda: rs.write_step11(db, self.SIDES,
                                         {'a': {'firm': 0, '-': 0}}, C, g,
                                         B, [], 'utf-8', [], [], None),
                 'none of VERDICT_BASES'),
                (lambda: rs.write_step11(db, self.SIDES,
                                         {'C': ('firm', 'sort table')}, C, g,
                                         B, [],
                                         'utf-8',
                                         [], [], None), "gave 'C' the verdict"),
                (lambda: rs.write_step11(db, self.SIDES,
                                         {'a': ('firm', 'built in')}, C, g,
                                         B, [], 'utf-8', [], [], None),
                 "gave 'a' the verdict"),
                (lambda: rs.write_step11(db, self.SIDES, {'': ok['a']}, C, g,
                                         B, [],
                                         'utf-8', [], [], None),
                 'is not a name'),
                (lambda: rs.write_step11(db, self.SIDES, {odd: ok['a']}, C, g,
                                         B, [], 'utf-8', [], [], None),
                 'is no name `locale -a` gives'),
                # An encoding of each locale the old machine holds, and of
                # no other.
                (lambda: rs.write_step11(db, self.SIDES, ok, ['a'], g,
                                         B, [], 'utf-8', [], [], None),
                 'gave the encodings of the old machine'),
                (lambda: rs.write_step11(db, self.SIDES, ok, {}, g, B, [],
                                         'utf-8', [], [], None),
                 'gave the encodings of the old machine'),
                (lambda: rs.write_step11(db, self.SIDES, ok,
                                         dict(C, b='UTF-8'), g, B, [],
                                         'utf-8', [], [], None),
                 'gave the encodings of the old machine'),
                (lambda: rs.write_step11(db, self.SIDES,
                                         {'a': ('only new', '-')}, C, g, B,
                                         [], 'utf-8', [], [], None),
                 'gave the encodings of the old machine'),
                (lambda: rs.write_step11(db, self.SIDES, ok, {'a': None}, g,
                                         B, [], 'utf-8', [], [], None),
                 "'a' old codeset None is not a name"),
                (lambda: rs.write_step11(db, self.SIDES, ok, {'a': ''}, g,
                                         B, [], 'utf-8', [], [], None),
                 "'a' old codeset '' is not a name"),
                (lambda: rs.write_step11(db, self.SIDES, ok, {'a': odd}, g,
                                         B, [], 'utf-8', [], [], None),
                 "'a' old codeset .* is no name `locale -a` gives"),
                (lambda: rs.write_step11(os.path.join(self.d, 'no'),
                                         self.SIDES, ok, C, g, B, [],
                                         'utf-8', [], [], None),
                 'is not there')):
            with self.subTest(message=message):
                self.refused(call, message)
        self.assertIsNone(rs.step11(db))
        rs.write_step11(db, self.SIDES, ok, C, g, B, [], 'utf-8', [], [], None)
        self.refused(lambda: rs.write_step11(db, self.SIDES, ok, C, g, B, [],
                                             'utf-8', [], [], None),
                     "step 11's machines written already")

    def test_the_tables_refuse(self):
        """A row the writer would refuse, put in by hand: each CHECK, a
        row each refuses alone; and a key twice."""
        import sqlite3
        side = ('INSERT INTO step11 (side, version, build, '
                'measurement_sha256) VALUES (?, ?, ?, ?)')
        verdict = ('INSERT INTO verdict (name, verdict, basis, codeset_old) '
                   'VALUES (?, ?, ?, ?)')
        U = b'UTF-8'
        for sql, row in (
                (side, ('mid', 'v', 'o', 'a' * 64)),
                (side, ('old', '', 'o', 'a' * 64)),
                (side, ('old', None, 'o', 'a' * 64)),
                (side, ('old', b'v', 'o', 'a' * 64)),
                (side, ('old', 'v', '', 'a' * 64)),
                (side, ('old', 'v', b'o', 'a' * 64)),
                (side, ('old', 'v', 'o', 'A' * 64)),
                (side, ('old', 'v', 'o', 'a' * 63)),
                (side, ('old', 'v', 'o', 'g' * 64)),
                (side, ('old', 'v', 'o', b'a' * 64)),
                (verdict, ('a', 'firm', 'sort table', U)),
                (verdict, (b'', 'firm', 'sort table', U)),
                (verdict, (None, 'firm', 'sort table', U)),
                (verdict, (b'a', 'moved', '-', U)),
                (verdict, (b'a', 'changed', '-', U)),
                (verdict, (b'a', 'changed', 'both', U)),
                (verdict, (b'a', 'firm', '-', U)),
                (verdict, (b'a', 'firm', 'built in', U)),
                (verdict, (b'C', 'firm', 'sort table', U)),
                (verdict, (b'POSIX', 'firm', 'no levels', U)),
                (verdict, (b'a', 'firm', 'sort table', 'UTF-8')),
                (verdict, (b'a', 'firm', 'sort table', b'')),
                # An encoding of each locale the old machine holds, and of
                # no other.
                (verdict, (b'a', 'firm', 'sort table', None)),
                (verdict, (b'a', 'only new', '-', U))):
            with self.subTest(row=row):
                db = self.made()
                c = sqlite3.connect(db, isolation_level=None)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql, row)
                finally:
                    c.close()
        db = self.made()
        c = sqlite3.connect(db, isolation_level=None)
        try:
            c.execute(side, ('old', 'v', None, 'a' * 64))
            c.execute(verdict, (b'C', 'firm', 'built in', U))
            c.execute(verdict, (b'C.utf8', 'firm', 'sort table', U))
            c.execute(verdict, (b'POSIX', 'far', '-', U))
            c.execute(verdict, (b'a', 'only new', '-', None))
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(side, ('old', 'v', 'n', 'b' * 64))
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(verdict, (b'C', 'far', '-', U))
        finally:
            c.close()

    def test_the_reader_refuses(self):
        """No database: refused, never read as a run with no verdicts."""
        self.refused(lambda: rs.step11(
            os.path.join(self.d, 'none.sqlite')), 'is not there')


class StepElevensGroupsStored(unittest.TestCase):
    """run_store's change_group, change_locale, change_moved and
    change_finding: step 11's groups of what changed, written once with its
    verdicts and read back whole (step11_groups), a name not UTF-8
    included, each changed locale read by step11 as changed; every refusal of
    the writer, and each CHECK of the four tables by a row only it refuses."""

    SIDES = [('glibc 2.28', 'glibc-2.28-251.el8', 'a' * 64),
             ('glibc 2.34', 'glibc-2.34-100.el9', 'b' * 64)]

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step11-groups-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def made(self):
        db = os.path.join(self.d, f'run{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        return db

    def refused(self, call, message):
        with self.assertRaisesRegex(rs.StoreError, message):
            call()

    @staticmethod
    def group(names):
        """A group step 11 found: two runs that moved and two findings,
        its locales' encodings known."""
        return {'moved': [['U+0061', 'U+0062', 'bytes 80', '<'],
                          ['bytes 81', 'bytes 81', 'U+0063', '>']],
                'findings': [
                    {'kind': 'reversed', 'all': True,
                     'runs': [['U+0061', 'U+0062'], ['bytes 81', 'bytes 83']]},
                    {'kind': 'told apart',
                     'probes': [{'state': 'none'}] * 3,
                     'chains': [{'runs': [['U+0061', 'U+0063']],
                                 'before': 'table 1', 'now': 'table 2',
                                 'test': {}}]}],
                'locales': {n: {'codeset': {'new': 'UTF-8', 'old': 'UTF-8'}}
                            for n in names},
                'sort_table': {'naming': {'items': [['old', 'U+0061']],
                                          'state': 'named'},
                               'step11': 'changed'}}

    # group(), whole: what drawn_groups gives back of it.
    WHOLE = {
        'found_by': 'step 11', 'pairs_by': 'tables',
        'sort_table': {
            'naming': {'counts': {'flip': 0, 'marked': 0, 'new': 0, 'old': 1},
                       'items': [['old', 'U+0061']], 'more': 0,
                       'others': False, 'state': 'named'},
            'reason': 'items differ', 'state': 'changed',
            'step11': 'changed'},
        'findings': [
            {'all': True, 'characters': 2, 'count': 5, 'kind': 'reversed',
             'other_strings': 3,
             'runs': [['U+0061', 'U+0062'], ['bytes 81', 'bytes 83']]},
            {'chains': [{'before': 'table 1', 'measured': 'table',
                         'now': 'table 2', 'runs': [['U+0061', 'U+0063']],
                         'test': {'state': 'none'}}],
             'compared': ['table'], 'count': 2, 'kind': 'told apart',
             'listed': 'each',
             'pairs': [{'before': 'table 1', 'now': 'table 2',
                        'strings': ['U+0061', 'U+0062']},
                       {'before': 'table 1', 'now': 'table 2',
                        'strings': ['U+0062', 'U+0063']}],
             'probes': [{'level': k, 'state': 'none'}
                        for k in ('letters', 'accents', 'case')]},
            {'characters': 1, 'count': 1, 'kind': 'did not move',
             'listed': 'runs', 'other_strings': 0,
             'runs': [['U+0063', 'U+0063']]},
            {'count': 1, 'kind': 'no test text',
             'pairs': [['U+0061', 'U+0062']]}]}

    def test_written_and_read_back(self):
        db = self.made()
        odd = b'caf\xe9'.decode('utf-8', 'surrogateescape')
        groups = [self.group([odd, 'de_DE']),
                  _harness.table_alone_group(['sv_SE'])]
        groups[0]['locales'][odd]['codeset']['old'] = odd
        v = {'C': ('firm', 'built in'), 'en_US': ('firm', 'sort table')}
        rs.write_step11(db, self.SIDES, v, _harness.codesets_of(v), groups,
                        _harness.bare_checks(v), [], 'utf-8', [], [], None)
        back = rs.step11_groups(db)
        # Each group's locales in the order of their names, each dict's
        # keys in the order of their names, as the page's data holds them.
        want = json.loads(json.dumps([
            dict(groups[0], **self.WHOLE),
            dict(groups[1], found_by='its sort table alone', pairs_by='none',
                 sort_table={'reason': 'no levels on one machine',
                             'state': 'changed', 'step11': 'same'})],
            sort_keys=True))
        want[0]['locales'] = dict(sorted(want[0]['locales'].items()))
        self.assertEqual(back, want)
        self.assertEqual(json.dumps(back), json.dumps(want))
        sides, got = rs.step11(db)
        self.assertEqual(got, {**v, odd: rs.CHANGED, 'de_DE': rs.CHANGED,
                               'sv_SE': rs.CHANGED})
        # How their pairs were compared, as the run's other rows say it.
        for bangs, apart, want in (
                ([], [{'why': 'one', 'names': ['de_DE'],
                       'same_items': False}], 'measured'),
                ([('tables_not_used', {'code': 'open'})], [], 'run')):
            db = self.made()
            rs.write_step11(db, self.SIDES, v, _harness.codesets_of(v),
                            [dict(groups[0], findings=[]), groups[1]],
                            _harness.bare_checks(v), bangs, 'utf-8', [],
                            apart, None)
            self.assertEqual([g['pairs_by'] for g in rs.step11_groups(db)],
                             [want, 'none'])
        # No group: read back empty, not None.
        db = self.made()
        rs.write_step11(db, self.SIDES, v, _harness.codesets_of(v), [],
                        _harness.bare_checks(v), [], 'utf-8', [], [], None)
        self.assertEqual(rs.step11_groups(db), [])
        # No machines written: None.
        self.assertIsNone(rs.step11_groups(self.made()))

    def test_the_writer_refuses(self):
        db = self.made()
        ok = {'a': ('firm', 'sort table')}
        B = _harness.bare_checks(ok)
        C = {'a': 'UTF-8'}

        def g(**to):
            x = self.group(['b'])
            x.update(to)
            return [x]

        def loc(**to):
            x = self.group(['b'])
            e = x['locales']['b']
            for k, v in to.items():
                if k in ('old', 'new'):
                    e['codeset'][k] = v
                else:
                    x['locales']['b'] = v
            return [x]

        def fnd(f):
            x = self.group(['b'])
            x['findings'] = [f]
            return [x]

        def run(*r):
            return g(moved=[['U+0061', 'U+0061', 'U+0062', '<'], list(r)])
        for groups, message in (
                ({'b': 1}, 'gave the groups'),
                (['x'], 'group 0 is'),
                ([{k: v for k, v in self.group(['b']).items()
                   if k != 'findings'}], 'group 0 is'),
                ([dict(self.group(['b']), more=1)], 'group 0 is'),
                (g(locales={}), 'its locales are'),
                (g(locales=['b']), 'its locales are'),
                (g(moved={}), 'what moved is'),
                (g(sort_table={'step11': 'same'}, findings=[]),
                 'what moved is .*, its sort table ."step11":"same".'),
                (run('U+0061', 'U+0062', '<'), 'the run 1 that moved is'),
                (g(moved=['U+0']), 'the run 0 that moved is'),
                (run('', 'U+0062', 'U+0063', '<'), 'the first string of the '
                                                   'run 1'),
                (run('U+0061', None, 'U+0063', '<'), 'the last string of the '
                                                     'run 1'),
                (run('U+0061', 'U+0062', 3, '<'), 'the against string of the '
                                                  'run 1'),
                (run('U+0061', 'U+0062', 'U+0063', '='), 'before, of the run '
                                                         '1'),
                (g(findings={}), 'its findings are'),
                (g(sort_table=[]), 'sort table .* is not an object'),
                (g(sort_table={'x': {1, 2}}),
                 'sort table .* is not JSON'),
                (g(locales={'': self.group(['b'])['locales']['b']}),
                 'is not a name'),
                (g(locales={'\ud83d': self.group(['b'])['locales']['b']}),
                 'is no name `locale -a` gives'),
                ([self.group(['b']), self.group(['b'])],
                 "'b' has another verdict already"),
                (g(locales=self.group(['a'])['locales']),
                 "'a' has another verdict already"),
                (loc(entry={'codeset': {}}), "'b' is"),
                (loc(entry=dict(self.group(['b'])['locales']['b'], x=1)),
                 "'b' is"),
                (loc(entry={'codeset': {'new': 'x', 'old': 'x', 'x': 'x'}}),
                 "'b' is"),
                (loc(entry={'codeset': ['new', 'old']}), "'b' is"),
                (loc(entry=['codeset']), "'b' is"),
                (loc(old=''), 'old codeset'),
                (loc(new=None), 'new codeset'),
                (loc(new='\ud83d'),
                 'new codeset .* is no name `locale -a` gives'),
                (fnd('moved'), 'finding 0 is'),
                (fnd({'kind': 'x'}), 'finding 0 kind'),
                (fnd({'listed': 'all'}), 'finding 0 kind'),
                (fnd({'kind': 'moved'}), 'finding 0 kind'),
                (fnd({'kind': 'did not move'}), 'finding 0 kind'),
                (fnd({'kind': 'no test text'}), 'finding 0 kind'),
                (fnd({'kind': 'reversed', 'x': {1}}),
                 'finding 0 .* is not JSON')):
            with self.subTest(message=message, groups=str(groups)[:60]):
                self.refused(lambda: rs.write_step11(
                    db, self.SIDES, ok, C, groups, B, [],
                    'utf-8', [], [], None), message)
        self.assertIsNone(rs.step11(db))
        self.assertIsNone(rs.step11_groups(db))
        self.refused(lambda: rs.write_step11(
            db, self.SIDES, {}, {}, [], _harness.bare_checks({}), [],
            'utf-8', [], [], None),
            'gave no locale')
        # Every refusal above wrote nothing: the run takes a good one.
        rs.write_step11(db, self.SIDES, ok, C, [self.group(['b'])], B, [],
                        'utf-8', [], [], None)
        self.assertEqual(len(rs.step11_groups(db)), 1)

    def test_the_tables_refuse(self):
        """A row the writer would refuse, put in by hand: each CHECK, a
        row each refuses alone; and a key twice."""
        import sqlite3
        grp = 'INSERT INTO change_group (grp, sort_table) VALUES (?, ?)'
        loc = ('INSERT INTO change_locale (name, grp, codeset_old, '
               'codeset_new) VALUES (?, ?, ?, ?)')
        mov = ('INSERT INTO change_moved (grp, pos, first, last, against, '
               'before) VALUES (?, ?, ?, ?, ?, ?)')
        fnd = ('INSERT INTO change_finding (grp, pos, kind, data) '
               'VALUES (?, ?, ?, ?)')
        G = (0, '{}')
        L = (b'a', 0, b'UTF-8', b'UTF-8')
        M = (0, 0, 'U+0061', 'U+0062', 'bytes 80', '<')
        F = (0, 0, 'reversed', '{}')

        def at(row, i, v):
            return row[:i] + (v,) + row[i + 1:]
        cases = [(grp, at(G, 0, v)) for v in (-1, 'x', 0.5)]
        cases += [(grp, at(G, 1, v)) for v in ('x', '[]', b'{}', None)]
        cases += [(loc, at(L, 0, v)) for v in ('a', b'', None)]
        cases += [(loc, at(L, 1, v)) for v in (-1, 'x', None)]
        for i in (2, 3):
            cases += [(loc, at(L, i, v)) for v in (b'', 'x', None)]
        for i in (0, 1):
            cases += [(mov, at(M, i, v)) for v in (-1, 'x', None)]
        for i in (2, 3, 4):
            cases += [(mov, at(M, i, v)) for v in (
                'x', '', 'U+', 'bytes ', 'xU+0061', b'U+0061', None)]
        cases += [(mov, at(M, 5, v)) for v in ('=', '', None)]
        cases += [(fnd, at(F, 0, v)) for v in (-1, 'x', None)]
        cases += [(fnd, at(F, 1, v)) for v in (-1, 'x', None)]
        cases += [(fnd, at(F, 2, v)) for v in (
            'x', 'moved', 'did not move', 'no test text', None)]
        cases += [(fnd, at(F, 3, v)) for v in ('x', '[]', b'{}', None)]
        for sql, row in cases:
            with self.subTest(row=row):
                db = self.made()
                c = sqlite3.connect(db, isolation_level=None)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql, row)
                finally:
                    c.close()
        db = self.made()
        c = sqlite3.connect(db, isolation_level=None)
        try:
            # Each table takes its good row and refuses its key twice.
            for sql, row, again in (
                    (grp, G, at(G, 1, '{"step11":"same"}')),
                    (loc, L, at(L, 1, 1)),
                    (mov, M, at(M, 5, '>')),
                    (fnd, F, at(F, 2, 'proven'))):
                c.execute(sql, row)
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute(sql, again)
            c.execute(grp, (1, '{}'))
        finally:
            c.close()

    def test_the_reader_refuses(self):
        """No database: refused, never read as a run with no groups; and a
        count stored though it is drawn, naming it."""
        self.refused(lambda: rs.step11_groups(
            os.path.join(self.d, 'none.sqlite')), 'is not there')
        import sqlite3
        db = self.made()
        v = {'a': ('firm', 'sort table')}
        rs.write_step11(db, self.SIDES, v, _harness.codesets_of(v),
                        [self.group(['b'])], _harness.bare_checks(v), [],
                        'utf-8', [], [], None)
        c = sqlite3.connect(db, isolation_level=None)
        c.execute("UPDATE change_finding SET data = "
                  "json_set(data, '$.count', 5) WHERE kind = 'reversed'")
        c.close()
        self.refused(lambda: rs.step11_groups(db), "what changed cannot be "
                     r"drawn from the rows of step 11: .*\['count'\] stored, "
                     'though drawn')


class StepElevensPartsStored(unittest.TestCase):
    """run_store's in_part_locale, in_part_sequence, table_reason and
    table_not_compared: what two `!!` of step 11 give in part, whole, written
    once with its verdicts and read back as written (step11_beside); every
    refusal of the writer, each CHECK and key of the four tables by a row only
    it refuses; and the `!!` report_data draws from them."""

    SIDES = [('glibc 2.28', 'glibc-2.28-251.el8', 'a' * 64),
             ('glibc 2.34', 'glibc-2.34-100.el9', 'b' * 64)]
    ODD = b'caf\xe9'.decode('utf-8', 'surrogateescape')

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step11-parts-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def made(self):
        db = os.path.join(self.d, f'run{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        return db

    def in_part(self):
        return [{'side': 'new', 'charmap': 'UTF-8', 'names': ['a'],
                 'sequences': ['C0 80']},
                {'side': 'old', 'charmap': 'GB18030', 'names': ['b'],
                 'sequences': ['80', '81 30', '81 30 81', 'FF', 'FF FE']},
                {'side': 'old', 'charmap': 'UTF-8', 'names': ['a', self.ODD],
                 'sequences': ['C0 80']}]

    def not_compared(self):
        return [{'why': 'no file', 'names': ['b', self.ODD],
                 'same_items': False},
                {'why': 'a check', 'names': ['a'], 'same_items': True}]

    def write(self, db, in_part=(), not_compared=(), bangs=()):
        v = {x: ('far', '-') for x in ('a', 'b', self.ODD)}
        _harness.write_step11(db, self.SIDES, v, bangs=bangs,
                              in_part=in_part, not_compared=not_compared)

    def test_written_and_read_back(self):
        db = self.made()
        self.assertIsNone(rs.step11_beside(db))
        self.write(db, self.in_part(), self.not_compared())
        self.assertEqual(rs.step11_beside(db),
                         (self.in_part(), self.not_compared()))
        db = self.made()
        self.write(db)
        self.assertEqual(rs.step11_beside(db), ([], []))

    def test_the_writer_refuses(self):
        def part(**to):
            return {'in_part': [dict(self.in_part()[0], **to)]}

        def why(**to):
            return {'not_compared': [dict(self.not_compared()[0], **to)]}
        db = self.made()
        for to, message in (
                (part(side='x'), 'the machine'),
                (part(charmap=''), 'the charmap'),
                (part(names=[]), 'no locale or no sequence'),
                (part(sequences=[]), 'no locale or no sequence'),
                (part(sequences=[1]), 'a sequence 1'),
                (part(names=['\ud83d']), 'is no name `locale -a` gives'),
                (part(names=['a', 'a']), 'UNIQUE constraint failed: '
                                         'in_part_locale'),
                (part(sequences=['80', '80']), 'UNIQUE constraint failed: '
                                               'in_part_sequence'),
                (why(why=''), 'not compared by the sort tables, reason 0'),
                (why(names=[]), 'reason 0 is'),
                (why(same_items=1), 'reason 0 is'),
                (why(names=['\ud83d']), 'is no name `locale -a` gives'),
                (why(names=['a', 'a']), 'UNIQUE constraint failed: '
                                        'table_not_compared'),
                ({'not_compared': self.not_compared()[:1] * 2},
                 'UNIQUE constraint failed: table_reason')):
            with self.subTest(to=to), self.assertRaisesRegex(rs.StoreError,
                                                             message):
                self.write(db, **to)
        # Every refusal above wrote nothing: the run takes a good one.
        self.assertIsNone(rs.step11(db))
        self.write(db, self.in_part(), self.not_compared())

    def test_the_tables_refuse(self):
        """A row the writer would refuse, put in by hand: each CHECK, a row
        each refuses alone; and each key twice."""
        import sqlite3
        rows = {'in_part_locale': (b'a', 'old', 'UTF-8'),
                'in_part_sequence': ('old', 'UTF-8', 'C0 80'),
                'table_reason': (0, 'why', 0),
                'table_not_compared': (b'a', 0)}
        bad = {'in_part_locale': ((b'', 'a', None), ('x', None),
                                  ('', b'x', None)),
               'in_part_sequence': (('x', None), ('', b'x', None),
                                    ('', 'C', 'x0', 'c0 80', b'C0', None)),
               'table_reason': ((-1, 'x'), ('', b'x', None),
                                (2, -1, 'x', None)),
               'table_not_compared': ((b'', 'a', None), (-1, 'x', None))}
        again = {'in_part_locale': (b'a', 'old', 'X'),
                 'in_part_sequence': rows['in_part_sequence'],
                 'table_reason': (0, 'other', 1),
                 'table_not_compared': (b'a', 1)}
        db = self.made()
        c = sqlite3.connect(db, isolation_level=None)
        try:
            for table, row in rows.items():
                sql = (f'INSERT INTO {table} VALUES '
                       f'({", ".join("?" * len(row))})')
                for i, vs in enumerate(bad[table]):
                    for v in vs:
                        with self.subTest(table=table, at=i, value=v), \
                                self.assertRaises(sqlite3.IntegrityError):
                            c.execute(sql, row[:i] + (v,) + row[i + 1:])
                c.execute(sql, row)
                with self.subTest(table=table, twice=True), \
                        self.assertRaises(sqlite3.IntegrityError):
                    c.execute(sql, again[table])
            # A reason twice, under another number.
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute('INSERT INTO table_reason VALUES (1, ?, 0)',
                          ('why',))
        finally:
            c.close()

    def test_the_bangs_drawn_from_them(self):
        """The `!!` on the locales measured in part and on those not compared
        by their sort tables, written with no data: the first drawn with how
        many sequences and its first three, the second with each reason and
        its locales; one written with data refused."""
        db = self.made()
        self.write(db, self.in_part(), self.not_compared(),
                   [('tables_not_compared', {}), ('measured_in_part', {})])
        one, two = [w for w in rd.step11_warnings(db, None) if w['kind'] in (
            'tables_not_compared', 'measured_in_part')]
        self.assertEqual(one['data'], {'groups': [
            {'names': ['b', self.ODD], 'more': 0, 'why': 'no file'},
            {'names': ['a'], 'more': 0, 'why': 'a check'}]})
        self.assertEqual(two['data'], {'groups': [
            {'names': ['a'], 'side': 'new', 'charmap': 'UTF-8', 'count': 1,
             'examples': ['C0 80']},
            {'names': ['b'], 'side': 'old', 'charmap': 'GB18030', 'count': 5,
             'examples': ['80', '81 30', '81 30 81']},
            {'names': ['a', self.ODD], 'side': 'old', 'charmap': 'UTF-8',
             'count': 1, 'examples': ['C0 80']}]})
        for kind in ('measured_in_part', 'tables_not_compared',
                     'tables_disagree'):
            db = self.made()
            with self.subTest(kind=kind), self.assertRaisesRegex(
                    rs.StoreError, 'CHECK constraint failed'):
                self.write(db, bangs=[(kind, {'groups': []})])
            self.assertIsNone(rs.step11(db))
            # Tables that cannot be read refuse the run, as every other.
            db = self.made()
            self.write(db, bangs=[(kind, {})])
            with self.subTest(kind=kind, read=False), \
                    mock.patch.object(
                        rs, 'step11_beside',
                        side_effect=rs.StoreError('planted')), \
                    self.assertRaisesRegex(rd.ReportError, 'planted'):
                rd.step11_warnings(db, None)

    def test_a_long_list_drawn_whole_and_cut(self):
        """Every locale is written, and the `!!` lists LIST_LIMIT of them,
        and says how many more there are."""
        L = locale_order.LIST_LIMIT
        names = [f'x{i:03}' for i in range(L + 3)]
        db = self.made()
        _harness.write_step11(
            db, self.SIDES, {n: ('far', '-') for n in names},
            not_compared=[{'why': 'w', 'names': names, 'same_items': False}])
        self.assertEqual(rs.step11_beside(db)[1][0]['names'], names)
        self.assertEqual([w['data'] for w in rd.step11_warnings(db, None)
                          if w['kind'] == 'tables_not_compared'], [{
            'groups': [{'names': names[:L], 'more': 3, 'why': 'w'}]}])


class TheTablesContradict(unittest.TestCase):
    """locale_order.tables_disagreeing: the changed locales whose sort tables
    find no change of order, worked out from what the run's database holds,
    each case alone; and locale_order.reasons_joined."""

    def groups(self, table, *names):
        return [{'locales': dict.fromkeys(names), 'sort_table': table}]

    def test_each_case(self):
        def changed(step11, state):
            return {'state': 'changed', 'step11': step11,
                    'naming': {'state': state}}
        line = {'state': 'no line'}
        by_check = {'why': 'c', 'names': ['a'], 'same_items': True}
        unread = {'why': 'u', 'names': ['a'], 'same_items': False}
        for table, apart, want in (
                (line, [], ['a', 'b']), (line, [unread], ['b']),
                (line, [by_check], ['a', 'b']),
                (line, [unread, dict(by_check, names=['b'])], ['b']),
                (changed('changed', 'record'), [], ['a', 'b']),
                (changed('changed', 'numbering'), [], ['a', 'b']),
                (changed('changed', 'named'), [], []),
                (changed('changed', 'unread'), [], []),
                (changed('same', 'record'), [], []),
                (changed('unmeasured', 'numbering'), [], []),
                ({'state': 'changed', 'step11': 'changed',
                  'reason': 'no levels on one machine'}, [], [])):
            with self.subTest(table=table, apart=apart):
                self.assertEqual(locale_order.tables_disagreeing(
                    self.groups(table, 'b', 'a'), apart), want)

    def test_the_reasons_of_a_group(self):
        """Each reason once, in the order of the locales' names, not of the
        reasons; None where each was compared."""
        apart = [{'why': 'two', 'names': ['b', 'd']},
                 {'why': 'one', 'names': ['a', 'c']}]
        joined = locale_order.reasons_joined
        self.assertEqual(joined({'d': 0, 'b': 0, 'a': 0}, apart), 'one; two')
        self.assertEqual(joined(['b', 'c'], apart), 'two; one')
        self.assertEqual(joined(['c', 'x'], apart), 'one')
        self.assertIsNone(joined(['x'], apart))

    def test_a_reason_written_once(self):
        """stored_groups: why a group's pairs were not read from the sort
        tables is not written where it is why its locales were not compared
        by them, and is where it is another."""
        def stored(why, text):
            g = {'locales': {'a': 0}, 'pairs_by': 'measured',
                 'sort_table': {'state': 'no line'}, 'findings': [
                {'kind': 'moved', 'runs': [['U+0061', 'U+0062']],
                 'against': [['U+0063', '<']], 'count': 2},
                {'kind': 'not from tables', 'why': why, 'text': text}]}
            got, = locale_order.stored_groups(
                [g], [{'why': 'one', 'names': ['a']}])
            self.assertEqual(got['moved'],
                             [['U+0061', 'U+0062', 'U+0063', '<']])
            return got['findings']
        self.assertEqual(stored('not compared', 'one'), [])
        self.assertEqual(stored('not compared', 'other'), [
            {'kind': 'not from tables', 'why': 'not compared',
             'text': 'other'}])


class StepElevensChecksStored(unittest.TestCase):
    """run_store's six tables of step 11's checks and of what its SQL files
    test (check_part, check_line, sql_state, table_test, charmap_byte,
    ctype_initcap), written once with its verdicts, groups and `!!`
    (write_step11) and read back (step11_checks, with what the rest gives;
    step11_sql, as written), and
    what report_data draws back from them, from its `!!` and from the old
    machine's encodings (step11_stored):
    each refusal of the writer, each CHECK and key of the tables by a row
    only it refuses, one refusal of step11 reached through each reader, and
    each refusal of the drawing, with its message."""

    SIDES = [('glibc 2.28', 'glibc-2.28-251.el8', 'a' * 64),
             ('glibc 2.34', 'glibc-2.34-100.el9', 'b' * 64)]
    # C and POSIX on both machines; a and zh_TW unchanged by their sort
    # tables; r refused on both; o only on the old machine; b changed,
    # of the one group (groups()).
    VERDICTS = {'C': ('firm', 'built in'), 'POSIX': ('firm', 'built in'),
                'a': ('firm', 'sort table'), 'zh_TW': ('firm', 'sort table'),
                'r': ('refused', 'both'), 'o': ('only old', '-')}
    # Why no file tests the order of the one group, its encoding not read.
    NO_ENCODING = 'its encoding is not known'
    # The old machine's encodings of them: BIG5 and GBK are of the client
    # only in PostgreSQL, which says so of zh_TW and r.
    CODESETS = {'C': 'ANSI_X3.4-1968', 'POSIX': 'ANSI_X3.4-1968',
                'a': 'UTF-8', 'zh_TW': 'BIG5', 'r': 'GBK', 'o': 'UTF-8'}

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step11-checks-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def made(self):
        db = os.path.join(self.d, f'run{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        return db

    def groups(self):
        return [StepElevensGroupsStored.group(['b'])]

    @staticmethod
    def stored():
        """The checks of VERDICTS and the groups, as
        locale_order.stored_checks gives them: every part, both lines of
        each locale on both machines (zh_TW left out in PostgreSQL, r not
        checked there), and a group of the character rules, a's and b's."""
        return {
            'parts': {
                'control': {s: {n: {'state': 'byte order'}
                                for n in ('C', 'POSIX')}
                            for s in ('old', 'new')},
                'money': {'changed': [], 'not_checked': []},
                'postgres_libc': {s: {
                    'replaced': False, 'stale': 0, 'other': 0, 'not_checked': {
                        'machine': [], 'named': [], 'unnamed': 0},
                    'processes': 3, 'looked_for': ['postgres']}
                    for s in ('old', 'new')},
                'postgres_use': {
                    'rows': [{'name': 'r', 'why': 'w'}], 'added': [],
                    'groups': [], 'back_groups': [], 'back_changed': [],
                    'back_not_checked': [],
                    'left_out': [{'encoding': 'BIG5', 'names': ['zh_TW']}]},
                'ctype': {'character_groups': [
                              {'names': ['a', 'b'], 'changes': [
                                  {'chars': ['U+0282'], 'classified': True,
                                   'upper': {'old': 'U+0282',
                                             'new': 'U+A7C5'}}]}],
                          'byte_groups': [],
                          'euc': {'character_groups': [],
                                  'not_checked': []},
                          'utf8': {'names': []}}},
            'lines': {'C': (None, None), 'POSIX': (None, None),
                      'a': ('utf8', 'converts'),
                      'zh_TW': ('other encoding', None),
                      'r': (None, None), 'b': ('utf8', 'converts')}}

    @classmethod
    def whole(cls):
        """stored(), with what the rest of its rows gives
        (locale_order.drawn_checks)."""
        s = cls.stored()
        p = s['parts']
        p['money']['state'] = 'compared'
        for side in ('old', 'new'):
            p['postgres_libc'][side].update(state='checked', result='clean')
        p['postgres_libc']['note'] = True
        p['postgres_use'].update(state='checked', added={}, back=[],
                                 part_unknown=[])
        p['postgres_use']['rows'][0]['kind'] = 'not checked'
        p['ctype']['state'] = 'compared'
        p['ctype']['euc']['ascii_alone'] = []
        return {'parts': p, 'lines': {
            'C': ('built in', 'one byte'), 'POSIX': ('built in', 'one byte'),
            'a': ('utf8', 'converts'), 'zh_TW': ('other encoding', 'left out'),
            'r': ('refused', 'unknown'), 'b': ('utf8', 'converts')}}

    # zh_TW's character rules not compared: the `!!` that says so.
    NOT_READ = ('ctype_not_checked', {'locales': [
        {'name': 'zh_TW', 'side': 'both', 'why': 'w'}]})

    @staticmethod
    def named_group():
        """b, whose sort table alone changed, naming two strings of several
        characters and one character."""
        return dict(_harness.table_alone_group(['b']), locales={
            'b': {'codeset': {'new': 'UTF-8', 'old': 'UTF-8'}}}, sort_table={
                'step11': 'same', 'naming': {
                    'state': 'named', 'items': [['marked', x] for x in (
                        'U+0061', 'U+0063 U+0068', 'U+006C U+00B7')]}})

    @staticmethod
    def facts(**to):
        """What the SQL files of such a run test (locale_order.SqlFacts): two
        tests of the sort table of the one group, the second before the first
        by its text; the bytes of two characters; and an answer of
        initcap()."""
        import locale_order
        return locale_order.SqlFacts(
            {0: [('U+006C U+00B7', 'U+004C', '<'),
                 ('U+0063 U+0068', 'U+0063 U+0069', '>')]},
            {('ISO-8859-15', 'U+0178'): 'bytes BE',
             ('EUC-JP', 'U+3042'): 'bytes A4 A2'},
            {(0, 'U+0282'): ('U+0282 U+0282', 'U+A7C5 U+0282')})._replace(**to)

    @staticmethod
    def bangs():
        """The `!!` of VERDICTS as run_store.write_step11 takes them
        (report_data.stored11): r refused and o not on the new machine, and
        the closing."""
        return [('glibc_refused',
                 {'locales': [{'name': 'r', 'categories': ['LC_COLLATE']}]}),
                ('not_on_new_machine', {}), ('closing', {})]

    def written(self, stored=None, verdicts=None, bangs=None, sql=None,
                groups=None):
        db = self.made()
        rs.write_step11(db, self.SIDES, verdicts or self.VERDICTS,
                        self.CODESETS, groups or self.groups(),
                        stored or self.stored(),
                        self.bangs() if bangs is None else bangs,
                        'utf-8', [], [], sql)
        return db

    def refused(self, call, message, error=rs.StoreError):
        with self.assertRaisesRegex(error, message):
            call()

    def test_written_and_read_back(self):
        self.assertEqual(rs.step11_checks(self.written()), self.whole())
        # What the SQL files test, the tests of a group in their order; asked
        # for and none; not asked.
        for sql, state in ((self.facts(), 'written'),
                           (self.facts(tests={}, raw={}, initcap={}),
                            'written'), (None, 'not asked')):
            with self.subTest(state=state, sql=sql):
                self.assertEqual(rs.step11_sql(self.written(sql=sql)),
                                 (state, *(sql or ({}, {}, {}))))
        # No lines where neither part has any.
        s = _harness.bare_checks(self.VERDICTS)
        self.assertEqual(rs.step11_checks(self.written(s)), {
            'lines': {}, 'parts': {
                'control': s['parts']['control'],
                'money': {'state': 'earlier format', 'side': 'both'},
                'postgres_libc': {'old': {'state': 'earlier format'},
                                  'new': {'state': 'earlier format'},
                                  'note': False},
                'postgres_use': {'state': 'not checked'},
                'ctype': {'state': 'earlier format',
                          'utf8': {'names': []}}}})
        # No machines written: None.
        self.assertIsNone(rs.step11_checks(self.made()))
        self.assertIsNone(rs.step11_sql(self.made()))

    def test_the_writer_refuses(self):
        def ch(f):
            s = self.stored()
            f(s)
            return s

        def part(name, **to):
            return ch(lambda s: s['parts'][name].update(to))

        def line(name, value):
            return ch(lambda s: s['lines'].__setitem__(name, value))
        odd = '\ud83d'
        cases = [
            ([], 'gave the checks'),
            (ch(lambda s: s.pop('lines')), 'gave the checks'),
            (ch(lambda s: s.update(sql={})), 'gave the checks'),
            (ch(lambda s: s['parts'].pop('money')), 'gave the check parts'),
            (ch(lambda s: s['parts'].__setitem__('more', {})),
             'gave the check parts'),
            (ch(lambda s: s['parts'].__setitem__('money', [])),
             'the check part money .* is not an object'),
            (part('money', x={1}), 'the check part money .* is not JSON'),
            # Each key drawn, in its part.
            *((part(name, **{k: v}), rf"the check part {name} holds "
               rf"\['{k}'\], which are drawn") for name, k, v in (
                ('money', 'state', 'compared'), ('money', 'side', 'both'),
                ('money', 'compared', 1), ('postgres_libc', 'note', True),
                ('postgres_use', 'state', 'checked'),
                ('postgres_use', 'back', []),
                ('postgres_use', 'part_unknown', []),
                ('postgres_use', 'lines', {}), ('postgres_use', 'converts', 0),
                ('postgres_use', 'one_byte', 0),
                ('postgres_use', 'elsewhere', 0),
                ('ctype', 'state', 'compared'), ('ctype', 'lines', {}))),
            # The line on the character sets, drawn whole: no part.
            (ch(lambda s: s['parts'].__setitem__(
                'charmaps', {'state': 'checked'})), 'gave the check parts'),
            (ch(lambda s: s['parts']['control'].pop('new')),
             'the control is'),
            (ch(lambda s: s['parts'].__setitem__('control', [])),
             'the check part control .* is not an object'),
            (ch(lambda s: s['parts']['control']['old'].__setitem__(
                'C.utf8', {'state': 'byte order'})),
             'the control of old is'),
            (ch(lambda s: s['parts']['control'].__setitem__('old', [])),
             'the control of old is'),
            (ch(lambda s: s['parts']['control']['old'].__setitem__(
                'C', 'byte order')), "the control of C on old is"),
            (ch(lambda s: s['parts']['control']['old'].__setitem__(
                'C', {'state': 'not in the file'})),
             "the control of C on old 'not in the file' is none of"),
            # The lines.
            (ch(lambda s: s.__setitem__('lines', [])), 'gave the lines'),
            (ch(lambda s: s['lines'].pop('a')),
             'gave a line to 5 locale.s., not to the 6 on both machines'),
            (line('o', ('utf8', 'converts')),
             'gave a line to 7 locale.s., not to the 6'),
            (ch(lambda s: s['parts'].update(postgres_use={}, ctype={
                'utf8': {'names': []}})),
             'gave a line to 6 locale.s., not to the 0'),
            (line('a', ('utf8',)), "the lines of 'a' are"),
            (line('a', 'utf8'), "the lines of 'a' are"),
            # A line stored though it is drawn, each way it is.
            *((line(n, v), f"the line of '{n}' on {what} is '{kept}', and "
               f"'{drawn}' is drawn") for n, v, what, kept, drawn in (
                ('r', ('utf8', None), 'the character rules', 'utf8',
                 'refused'),
                ('C', ('utf8', None), 'the character rules', 'utf8',
                 'built in'),
                ('POSIX', (None, 'one byte'), 'upper.*', 'one byte',
                 'one byte'),
                ('zh_TW', ('euc', 'converts'), 'upper.*', 'converts',
                 'left out'),
                ('r', (None, 'converts'), 'upper.*', 'converts', 'unknown'))),
            (ch(lambda s: s['parts']['postgres_use'].update(
                back_not_checked=[{'name': 'a', 'side': 'old',
                                   'utf8': False}])),
             "the line of 'a' on upper.* is 'converts', and 'back unknown' "
             'is drawn'),
            # One neither stored nor drawn.
            (line('a', (None, 'converts')), "the line of 'a' on the character "
             'rules is neither stored nor drawn'),
            (line('a', ('utf8', None)), "the line of 'a' on upper.* is "
             'neither stored nor drawn'),
            # One of a part with no lines.
            (ch(lambda s: s['parts']['ctype'].pop('character_groups')),
             "the line of 'a' on the character rules is 'utf8', and there "
             'are no lines'),
            (ch(lambda s: s['parts']['postgres_use'].pop('rows')
                and s['parts']['postgres_use'].pop('left_out')),
             "the line of 'a' on upper.* is 'converts', and there are no "
             'lines'),
            *((line('a', (x, 'converts')),
               f"the character rules of 'a' '{x}' is none of")
              for x in ('refused', 'built in', 'not checked', 'x')),
            *((line('a', ('utf8', x)), f"upper.*of 'a' '{x}' is none of")
              for x in ('error', 'unknown', 'elsewhere', 'back unknown',
                        'none', 'x')),
            (line('a', ('utf8', 'left out')),
             "of 'a' are left out, and the list of those left out does not "
             'name it'),
            (ch(lambda s: s['parts']['postgres_use'].update(
                left_out=[{'encoding': 'BIG5', 'names': ['o']}])),
             r"left out \['o'\], of no line"),
            (ch(lambda s: s['parts']['postgres_use'].update(
                left_out={'BIG5': ['zh_TW']})),
             'postgres_use.left_out is'),
            (ch(lambda s: s['parts']['postgres_use'].update(
                left_out=[{'encoding': 'BIG5', 'names': ['']}])),
             'postgres_use.left_out is'),
            (ch(lambda s: s['parts']['postgres_use'].update(
                left_out=[{'encoding': 'BIG5', 'names': ['zh_TW']},
                          {'encoding': 'GBK', 'names': ['zh_TW']}])),
             'postgres_use.left_out names a locale twice'),
            # A name of a line.
            (ch(lambda s: s['lines'].__setitem__(odd, ('utf8', 'converts'))),
             'gave a line to 7'),
        ]
        db = self.made()
        for stored, message in cases:
            with self.subTest(message=message):
                self.refused(lambda: rs.write_step11(
                    db, self.SIDES, self.VERDICTS, self.CODESETS,
                    self.groups(), stored, [], 'utf-8', [], [], None), message)
        # A line stored that a `!!` gives.
        for bang, value, message in (
                (self.NOT_READ, ('euc', None), "'zh_TW' on the character "
                 "rules is 'euc', and 'not checked' is drawn"),
                (('other_encoding', {'groups': [{
                    'encoding': 'X', 'names': ['a']}]}), ('utf8', None),
                 "'a' on upper.* is 'converts', and 'elsewhere' is drawn")):
            with self.subTest(message=message):
                s = self.stored()
                if bang is self.NOT_READ:
                    s['lines']['zh_TW'] = value
                self.refused(lambda: rs.write_step11(
                    db, self.SIDES, self.VERDICTS, self.CODESETS,
                    self.groups(), s, [bang], 'utf-8', [], [], None), message)
        # A name `locale -a` cannot give, among the verdicts and so the
        # lines.
        v = dict(self.VERDICTS, **{odd: ('firm', 'sort table')})
        s = line(odd, ('utf8', 'converts'))
        self.refused(lambda: rs.write_step11(db, self.SIDES, v,
                                             _harness.codesets_of(v),
                                             self.groups(), s, [],
                                             'utf-8', [], [], None),
                     'is no name `locale -a` gives')
        # What the SQL files test.
        T, R, I = self.facts()
        for sql, message in (
                (self.facts(tests={1: T[0]}), r'the groups \[1\] of what '
                 'changed, which has 1'),
                (self.facts(initcap={(1, 'U+0282'): R}), r'the groups \[1\] '
                 'of the character rules, which has 1'),
                (self.facts(tests={0: [('', 'U+004C', '<')]}),
                 "the test 0 of the sort table of group 0 '' is not a name"),
                (self.facts(tests={0: [T[0][0], ('U+0063 U+0068', None,
                                                 '<')]}),
                 'the test 1 of the sort table of group 0 None is not'),
                (self.facts(tests={0: [('U+0063 U+0068', 'U+004C', '=')]}),
                 "the test 0 .* '=' is none of"),
                (self.facts(raw={('', 'U+0178'): 'bytes BE'}),
                 "the bytes of a character '' is not a name"),
                (self.facts(raw={('KOI8-R', 'U+0178'): b'\xbe'}),
                 'the bytes of a character .* is not a name'),
                (self.facts(initcap={(0, 'U+0282'): ('U+0282 U+0282', '')}),
                 r"initcap\(\) of a character of group 0 '' is not a name")):
            with self.subTest(message=message):
                self.refused(lambda: rs.write_step11(
                    db, self.SIDES, self.VERDICTS, self.CODESETS,
                    self.groups(), self.stored(), [], 'utf-8', [], [], sql),
                    message)
        # Every refusal above wrote nothing: the run takes a good one.
        self.assertIsNone(rs.step11(db))
        rs.write_step11(db, self.SIDES, self.VERDICTS, self.CODESETS,
                        self.groups(), self.stored(), [], 'utf-8', [], [], None)
        self.assertIsNotNone(rs.step11_checks(db))

    def test_the_tables_refuse(self):
        """A row the writer would refuse, put in by hand: each CHECK, a
        row each refuses alone; and a key twice."""
        import sqlite3
        part = 'INSERT INTO check_part (part, data) VALUES (?, ?)'
        line = ('INSERT INTO check_line (name, ctype_line, use_line) '
                'VALUES (?, ?, ?)')
        state = 'INSERT INTO sql_state (id, state) VALUES (?, ?)'
        test = ('INSERT INTO table_test (grp, pos, a, b, before) '
                'VALUES (?, ?, ?, ?, ?)')
        byte = ('INSERT INTO charmap_byte (codeset, code_point, bytes) '
                'VALUES (?, ?, ?)')
        cap = ('INSERT INTO ctype_initcap (grp, code_point, old, new) '
               'VALUES (?, ?, ?, ?)')
        P = ('money', '{}')
        L = (b'a', 'utf8', 'converts')
        Q = (1, 'written')
        T = (0, 0, 'U+006C U+00B7', 'U+004C', '<')
        B = ('ISO-8859-15', 'U+0178', 'bytes BE')
        I = (0, 'U+0282', 'U+0282 U+0282', 'U+A7C5 U+0282')

        def at(row, i, v):
            return row[:i] + (v,) + row[i + 1:]
        cases = [(part, at(P, 0, v)) for v in ('x', 'C', 'charmaps', None)]
        cases += [(part, at(P, 1, v)) for v in ('x', '[]', b'{}', None)]
        cases += [(line, at(L, 0, v)) for v in ('a', b'', None)]
        cases += [(line, at(L, 1, v)) for v in ('x', 'refused', 'built in',
                                                'not checked', b'utf8')]
        cases += [(line, at(L, 2, v)) for v in (
            'x', 'error', 'unknown', 'elsewhere', 'back unknown', 'none',
            b'converts')]
        cases += [(state, at(Q, 0, v)) for v in (2, 0)]
        cases += [(state, at(Q, 1, v)) for v in ('x', None, b'written')]
        cases += [(test, at(T, i, v)) for i in (0, 1)
                  for v in (-1, 'x', 0.5, None)]
        # Of several characters, by their code points.
        cases += [(test, at(T, 2, v)) for v in (
            'U+006C', 'bytes 6C C2', 'U+006C x', 'x U+006C', None,
            b'U+006C U+00B7')]
        cases += [(test, at(T, 3, v)) for v in ('bytes 80', 'x', None,
                                                b'U+004C')]
        cases += [(test, at(T, 4, v)) for v in ('=', None, b'<')]
        cases += [(byte, at(B, 0, v)) for v in ('UTF-8', '', None, b'x')]
        cases += [(byte, at(B, 1, v)) for v in ('U+0178 U+0179', '0178', None,
                                                b'U+0178')]
        cases += [(byte, at(B, 2, v)) for v in ('BE', 'bytes', 'U+0178', None,
                                                b'bytes BE')]
        cases += [(cap, at(I, 0, v)) for v in (-1, 'x', 0.5, None)]
        cases += [(cap, at(I, 1, v)) for v in ('U+0282 U+0283', '0282', None,
                                               b'U+0282')]
        cases += [(cap, at(I, i, v)) for i in (2, 3)
                  for v in ('U+0282', 'bytes CA 82', None, b'U+0282 U+0283')]
        cases += [(cap, at(I, 3, I[2]))]
        for sql, row in cases:
            with self.subTest(row=row):
                db = self.made()
                c = sqlite3.connect(db, isolation_level=None)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql, row)
                finally:
                    c.close()
        db = self.made()
        c = sqlite3.connect(db, isolation_level=None)
        try:
            # Each table takes its good rows and refuses its key twice.
            for sql, rows, again in (
                    (part, [P], at(P, 1, '{"a": 1}')),
                    (line, [L], at(L, 1, 'euc')), (state, [Q], Q),
                    (test, [T, at(T, 1, 1), at(T, 0, 1),
                            (1, 1, 'U+0063 U+0068', 'U+0063 U+0069', '>')],
                     at(T, 4, '>')),
                    (byte, [B, at(B, 0, 'EUC-JP'), at(B, 1, 'U+0179')],
                     at(B, 2, 'bytes A4 A2')),
                    (cap, [I, at(I, 0, 1), at(I, 1, 'U+0283')],
                     at(I, 2, 'U+0283 U+0282'))):
                for row in rows:
                    c.execute(sql, row)
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute(sql, again)
        finally:
            c.close()

    def test_the_reader_refuses(self):
        """One refusal of step11 reached through each reader: a file
        that is not there."""
        for reader in (rs.step11_checks, rs.step11_sql):
            with self.subTest(reader=reader.__name__):
                self.refused(lambda: reader(
                    os.path.join(self.d, 'no.sqlite')), 'is not there')

    def test_what_is_drawn(self):
        """report_data.step11_stored: each value not written drawn back
        from the rows of the same run: the control's POSIX of a machine
        without it, money's count compared, the line on the
        character sets ('checked'; 'not checked' where a `!!` on the
        character sets is printed instead; 'not needed' where none was
        checked and the tables decided some), the lines and counts of
        upper(), lower() and ILIKE (zh_TW left out), the character rules'
        'refused' and 'built in', the SQL files and every entry no file
        checks (r's and zh_TW's also from the old machine's encodings; the
        others have none), and the locales listed by them."""
        s = self.stored()
        s['lines']['zh_TW'] = (None, None)
        got = rd.step11_stored(self.written(
            s, bangs=self.bangs() + [self.NOT_READ],
            sql=self.facts(), groups=[_harness.table_alone_group(['b'])]))
        c = got['checks']
        self.assertEqual(c['control'], {s: {n: {'state': 'byte order'}
                                            for n in ('C', 'POSIX')}
                                        for s in ('old', 'new')})
        self.assertEqual(c['money']['compared'], 6)
        self.assertEqual(c['charmaps'], {'state': 'checked', 'by_table': 2,
                                         'builtin': ['C', 'POSIX'],
                                         'checked': 1})
        u = c['postgres_use']
        self.assertEqual(u['lines'], {'C': 'one byte', 'POSIX': 'one byte',
                                      'a': 'converts', 'zh_TW': 'left out',
                                      'r': 'unknown', 'b': 'converts'})
        self.assertEqual((u['converts'], u['one_byte'], u['elsewhere']),
                         (2, 2, 0))
        self.assertEqual(c['ctype']['lines'], {
            'C': 'built in', 'POSIX': 'built in', 'a': 'utf8',
            'zh_TW': 'not checked', 'r': 'refused', 'b': 'utf8'})
        # The character rules of the one group: upper() and initcap(), under
        # a; what each file holds is confirm_sql's.
        self.assertEqual(got['sql']['files'], [{'encoding': 'UTF8',
                                                'tests': 2}])
        (encoding, text, _, tests), = got['files']
        self.assertEqual((encoding, tests), ('UTF8', 2))
        self.assertIn("(2, 'text', 'initcap', '0282', 'ca82', 'ca82ca82', "
                      "'ea9f85ca82')", text)
        # The locales not known to be unchanged first, in the order of
        # their reasons (o's with no also); then the group's order; then the
        # locales whose character rules step 11 could not compare.
        client_only = ('this name only in a SQL_ASCII database, as its locale '
                       'or in CREATE COLLATION, which only initdb or a '
                       'superuser can set')
        self.assertEqual(got['sql']['not_checked'], [
            {'names': ['r'], 'why': 'glibc refuses it on at least one '
             'machine', 'about': 'unknown', 'also': client_only},
            {'names': ['o'], 'why': 'it is not on the new machine',
             'about': 'unknown'},
            {'names': ['b'], 'why': self.NO_ENCODING, 'about': 'order'},
            {'names': ['zh_TW'], 'why': rs.CTYPE_UNKNOWN, 'about': 'ctype',
             'also': client_only}])
        # The locales a part lists by encoding, from the rows and the `!!`.
        s = self.stored()
        s['parts']['postgres_use']['rows'] += [
            {'name': n, 'rows': [{'bytes': 'a1a1', 'before': 'error',
                                  'now': 'converts'}]} for n in ('a', 'zh_TW')]
        del s['parts']['postgres_use']['left_out'][0]
        s['lines']['a'] = ('utf8', None)
        c = rd.step11_stored(self.written(s, bangs=self.bangs() + [
            ('euc_sequences_changed', {'names': ['zh_TW']})]))['checks']
        self.assertEqual(c['postgres_use']['back'], [
            {'encoding': 'BIG5', 'names': ['zh_TW']},
            {'encoding': 'UTF-8', 'names': ['a']}])
        self.assertEqual(c['ctype']['euc']['ascii_alone'], [
            {'side': 'old', 'groups': [{'encoding': 'BIG5',
                                        'names': ['zh_TW']}]}])
        # The changed locale's names, from its encoding, each dict's keys in
        # the order the page's data holds them; ko_KR.utf8 has an alias and a
        # spelling, and an alias another locale of its encoding has is none.
        g = _harness.table_alone_group(['ko_KR.utf8', 'de_DE.utf8'])
        for e in g['locales'].values():
            e['codeset'].update(new='UTF-8', old='UTF-8')
        v = {'de_DE': ('firm', 'sort table'), 'xx': ('only new', '-')}
        for cs, alias in (('UTF-8', 'none'), ('ISO-8859-1', 'de_DE')):
            db = self.made()
            rs.write_step11(db, self.SIDES, v, {'de_DE': cs}, [g],
                            _harness.bare_checks(
                                {**v, 'ko_KR.utf8': rs.CHANGED,
                                 'de_DE.utf8': rs.CHANGED}), [],
                            'utf-8', [], [], None)
            self.assertEqual(
                json.dumps(rd.step11_findings(db)['groups'][0]['locales']),
                json.dumps({n: {
                    'codeset': {'new': 'UTF-8', 'old': 'UTF-8'},
                    'postgres': {'alias': a, 'reach': 'imported',
                                 'spelling': n[:5] + '.UTF-8'}}
                    for n, a in (('de_DE.utf8', alias),
                                 ('ko_KR.utf8', 'ko_KR'))}))
        # A machine without POSIX: 'not in the file' there.
        v = dict(self.VERDICTS, POSIX=('only old', '-'))
        s = self.stored()
        del s['parts']['control']['new']['POSIX']
        for k in ('lines',):
            s[k].pop('POSIX')
        got = rd.step11_stored(self.written(s, v))
        self.assertEqual(got['checks']['control']['new']['POSIX'],
                         {'state': 'not in the file'})
        # A table that names strings of several characters: their tests, in
        # the order they were written and not that of their text, before the
        # character rules'; the one sequence left, counted.
        got = rd.step11_stored(self.written(
            sql=self.facts(), groups=[self.named_group()]))
        self.assertEqual(got['sql']['files'], [{'encoding': 'UTF8',
                                                'tests': 4}])
        self.assertNotIn('order', [x['about'] for x in
                                   got['sql']['not_checked']])
        (_, text, _, _), = got['files']
        for row in ("(1, '6cc2b7', '4c', '<', '>', 'table'),\n"
                    "(2, '6368', '6369', '>', '<', 'table')\n",
                    '-- not tested: b: 1 sequence(s) its compiled sort table '
                    'names as changed, which no test here takes one by one\n',
                    "(3, 'text', 'upper', '0282',"):
            self.assertIn(row, text)
        # Not asked: no SQL drawn.
        got = rd.step11_stored(self.written())
        self.assertEqual((got['sql'], got['files']),
                         ({'state': 'not asked'}, []))
        # A `!!` on the character sets printed instead: not checked.
        for kind in ('charmaps_not_checked', 'charmaps_machine_not_checked',
                     'measured_in_part'):
            with self.subTest(kind=kind):
                db = self.written(bangs=self.bangs() + [
                    (kind, {} if kind == 'measured_in_part'
                     else {'groups': []})])
                self.assertEqual(rd.step11_stored(db)['checks']['charmaps'],
                                 {'state': 'not checked'})
        # Nothing compared and some decided by their tables: b unchanged
        # by its table, the group gone; not needed.
        v = dict(self.VERDICTS, b=('firm', 'sort table'))
        s = self.stored()
        db = self.made()
        rs.write_step11(db, self.SIDES, v, _harness.codesets_of(v), [], s,
                        self.bangs(), 'utf-8', [], [], None)
        self.assertEqual(rd.step11_stored(db)['checks']['charmaps'], {
            'state': 'not needed', 'by_table': 3,
            'builtin': ['C', 'POSIX']})
        # No machines written: None.
        self.assertIsNone(rd.step11_stored(self.made()))

    def test_why_the_tables_were_not_read_is_drawn(self):
        """report_data.step11_findings: the reason a group's pairs were not
        read from the sort tables, written as its side and how many tables
        or which strings, drawn as step 11 says it, a character shown where
        the output it was printed to could show it; one that is a text, as
        written; and none written, those its locales were not compared by
        their sort tables for."""
        e = '\u00e9 (U+00E9)'
        for why, written, said in (
                ('tables', {'side': 'old', 'tables': 2},
                 'its locales use 2 sort tables on the old machine'),
                ('unsegmented', {'side': 'new', 'strings': ['U+00E9']},
                 f"{e} is not made of sequences of the new machine's sort "
                 'table'),
                ('tie', {'side': 'old', 'strings': ['U+00E9', 'bytes FF']},
                 f"the old machine's sort table tells {e} and bytes FF "
                 'apart, and that machine measured them as equal'),
                ('order', {'side': 'new', 'strings': ['bytes FF', 'U+00E9']},
                 f"the new machine's sort table orders bytes FF and {e} "
                 'otherwise than that machine measured them'),
                ('not compared', 'no file', 'no file'),
                ('not compared', None, 'one')):
            for encoding in ('utf-8', 'ascii'):
                with self.subTest(why=why, encoding=encoding):
                    g = copy.deepcopy(self.groups()[0])
                    g['sort_table'] = {}
                    g['findings'] = [{'kind': 'not from tables', 'why': why,
                                      'text': written}]
                    apart = []
                    if written is None:
                        # After what sorts differently, as step 11 gives them.
                        g['findings'] = [
                            {'kind': 'reversed', 'all': False,
                             'runs': [['U+0061', 'U+0061']]},
                            {'kind': 'left out', 'compared': ['letters'],
                             'left_out': ['case']}]
                        apart = [{'why': 'one', 'names': list(g['locales']),
                                  'same_items': True}]
                    db = self.made()
                    rs.write_step11(db, self.SIDES, self.VERDICTS,
                                    self.CODESETS, [g], self.stored(), [],
                                    encoding, [], apart, None)
                    got = rd.step11_findings(db)['groups'][0]['findings']
                    if written is None:
                        self.assertEqual([x['kind'] for x in got], [
                            'moved', 'reversed', 'not from tables',
                            'left out'])
                        got = got[1:3]
                    self.assertEqual(
                        got[1:],
                        [{'kind': 'not from tables', 'why': why, 'text':
                          said if encoding == 'utf-8'
                          else said.replace(e, 'U+00E9')}])

    def test_the_drawing_refuses(self):
        """What the rows hold and no drawing can give back as step 11 prints
        it."""
        def ch(f, v=None):
            s = self.stored()
            f(s)
            return lambda: rd.step11_stored(self.written(s, v))
        only_old = dict(self.VERDICTS, POSIX=('only old', '-'))

        def no_posix_line(s):
            s['lines'].pop('POSIX')
        cases = [
            (ch(no_posix_line, only_old),
             "the control of POSIX on the new machine is {'state': 'byte "
             "order'}, and that machine does not hold it"),
            (ch(lambda s: s['parts']['control']['old'].pop('C')),
             'the control of C on the old machine is None, and that '
             'machine holds it'),
            (ch(lambda s: s['parts']['money'].update(not_checked={})),
             'money is'),
            (ch(lambda s: s['parts']['money'].update(
                not_checked=[{'name': 'a'}])), 'money is'),
            (ch(lambda s: s['parts']['postgres_use'].update(
                groups=[{'encoding': 'x'}])), 'postgres_use is'),
            # What the rows cannot give the checks back from
            # (locale_order.drawn_checks).
            *((ch(f), r'the checks cannot be drawn from the rows of step 11: '
               + message) for f, message in (
                (lambda s: s['parts']['postgres_use'].pop('groups'),
                 r"KeyError\('groups'\)"),
                (lambda s: s['parts']['postgres_use'].update(added=3),
                 'TypeError'),
                (lambda s: s['parts']['postgres_use'].update(rows=[
                    {'name': 'r', 'why': 'w', 'kind': 'error'}]),
                 r'ValueError.*kind.* stored, though drawn'),
                (lambda s: s['parts']['postgres_use']['rows'].append(
                    {'name': 'o', 'rows': [{'before': 'x', 'now': 'error'}]}),
                 r"KeyError\(\('x', 'error'\)\)"),
                (lambda s: s['parts']['postgres_use'].update(groups=[
                    {'names': ['a'], 'label': 'l'}]),
                 r'ValueError.*label.* stored, though drawn'),
                (lambda s: s['parts']['postgres_use'].update(back_groups=[
                    {'names': ['a'], 'label': 'l'}]),
                 r'ValueError.*label.* stored, though drawn'),
                (lambda s: s['parts']['postgres_use'].update(back_changed=[
                    {'name': 'a', 'characters': [{
                        'old': {'bytes': '41'},
                        'new': {'state': 'no bytes'}}]}]),
                 r'ValueError.*state.* stored, though drawn'),
                (lambda s: s['parts']['postgres_libc']['old'].update(
                    state='checked'),
                 r'ValueError.*state.* stored, though drawn'),
                (lambda s: s['parts']['postgres_libc']['new'].update(
                    result='clean'),
                 r'ValueError.*result.* stored, though drawn'),
                (lambda s: s['parts']['ctype']['euc'].update(ascii_alone=[]),
                 r'ValueError.*ascii_alone.* stored, though drawn'),
                # money and the processes came in one format of the files.
                (lambda s: s['parts'].update(money={}),
                 r'ValueError.*money holds \[\] where the files too old to '
                 r'are \[\]'),
                (lambda s: s['parts']['postgres_libc'].update(old={}),
                 r"ValueError.*money holds \['changed', 'not_checked'\] where "
                 r"the files too old to are \['old'\]"))),
        ]
        for call, message in cases:
            with self.subTest(message=message):
                self.refused(call, message, rd.ReportError)


class StepElevensWarningsStored(unittest.TestCase):
    """run_store's rows of `warning` of step 11, written once
    with its verdicts (write_step11) and read back as written
    (step11_warnings), and the `!!` report_data draws from them and from
    its machines' rows
    (report_data.step11_warnings, what of their data the database holds
    already drawn, report_data.stored11, and their text): each refusal of
    the writer of step 11's rows, each CHECK on a row of the table by a row
    only it refuses, what is drawn, in the order step 11 prints it, and
    each refusal report_data.step11_warnings makes of the rows it draws,
    with its message."""

    SIDES = StepElevensChecksStored.SIDES
    VERDICTS = StepElevensChecksStored.VERDICTS
    CODESETS = StepElevensChecksStored.CODESETS

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step11-warnings-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def made(self):
        db = os.path.join(self.d, f'run{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        return db

    def written(self, bangs, stored=None, codesets=None, encoding='utf-8',
                sides=None, whole=True, step0=()):
        """A database step 11 wrote BANGS into, with the others such a run
        gives (_harness.step11_whole), unless not WHOLE; STEP0 as step 0
        writes it."""
        db = self.made()
        if step0:
            rs.write_step0(db, step0)
        stored = stored or StepElevensChecksStored.stored()
        codesets = codesets or self.CODESETS
        rs.write_step11(db, sides or self.SIDES, self.VERDICTS, codesets,
                        StepElevensChecksStored().groups(), stored,
                        _harness.step11_whole(
                            bangs, self.VERDICTS, stored['parts'], codesets)
                        if whole else bangs,
                        encoding, [], [], None)
        return db

    @staticmethod
    def of(kinds, db):
        """The `!!` of KINDS of the run DB holds, as report_data draws
        them, in their order."""
        return [w for w in rd.step11_warnings(db, None) if w['kind'] in kinds]

    def refused(self, call, message, error=rs.StoreError):
        with self.assertRaisesRegex(error, message):
            call()

    def test_written_and_read_back(self):
        """Each `!!` as written, in order: its kind and its data with its keys
        in their order, a name not UTF-8 in it too; the encoding of the output
        beside them; none where step 11 wrote none, None where it wrote no
        machines."""
        bangs = [('partly_measured', {'z': 1, 'a': [{'y': 2, 'b': [
                     'sv_SE.\udce9']}]}), ('closing', {})]
        encoding, got = rs.step11_warnings(self.written(
            bangs, encoding='ISO-8859-15', whole=False))
        self.assertEqual(encoding, 'ISO-8859-15')
        self.assertEqual(json.dumps(got), json.dumps(
            [list(b) for b in bangs]))
        self.assertEqual(rs.step11_warnings(self.written([], whole=False)),
                         ('utf-8', []))
        self.assertIsNone(rs.step11_warnings(self.made()))

    def test_the_writer_refuses(self):
        """BANGS neither a list nor a tuple, a `!!` not of two, its kind
        not a name or not UTF-8, its data not an object or not JSON; an
        output with no encoding, or one that is no name: refused, nothing
        written."""
        db = self.made()
        for bangs, encoding, message in (
                ({}, 'utf-8', 'gave the `!!`'),
                ([('closing', {}, '!! x')], 'utf-8', '`!!` 0 is'),
                ([('', {})], 'utf-8', 'the kind of `!!` 0'),
                ([(3, {})], 'utf-8', 'the kind of `!!` 0'),
                ([('\udcff', {})], 'utf-8', 'is not UTF-8'),
                ([('closing', [])], 'utf-8', 'is not an object'),
                ([('closing', {'x': {1}})], 'utf-8', 'is not JSON'),
                ([], None, "the encoding of step 11's output"),
                ([], '', "the encoding of step 11's output")):
            with self.subTest(message=message, encoding=encoding):
                self.refused(lambda: rs.write_step11(
                    db, self.SIDES, self.VERDICTS, self.CODESETS,
                    StepElevensChecksStored().groups(),
                    StepElevensChecksStored.stored(), bangs, encoding, [], [],
                    None),
                    message)
        self.assertIsNone(rs.step11(db))

    def test_the_table_refuses(self):
        """A row the writer would refuse, put in by hand, that one CHECK
        alone refuses: a step the table does not hold, a position below 0, no
        kind, data that is not an object or not text, each of `warning`; a
        second row, and an encoding that is no name, of step11_output; and a
        position twice."""
        import sqlite3
        bang = ('INSERT INTO warning (step, pos, kind, data) '
                'VALUES (?, ?, ?, ?)')
        out = 'INSERT INTO step11_output (id, encoding) VALUES (?, ?)'
        good = [(bang, (11, 0, 'closing', '{}')), (out, (1, 'utf-8'))]
        for sql, row in ((bang, (12, 0, 'closing', '{}')),
                         (bang, (11, -1, 'closing', '{}')),
                         (bang, (11, 0, '', '{}')),
                         (bang, (11, 0, 'closing', '[]')),
                         (bang, (11, 0, 'closing', b'{}')),
                         (out, (2, 'utf-8')), (out, (1, '')),
                         (out, (1, None)), (out, (1, b'utf-8'))):
            with self.subTest(row=row):
                c = sqlite3.connect(self.made(), isolation_level=None)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql, row)
                    for x in good:
                        c.execute(*x)
                finally:
                    c.close()
        c = sqlite3.connect(self.made(), isolation_level=None)
        try:
            c.execute(*good[0])
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(bang, (11, 0, 'same_build', '{}'))
        finally:
            c.close()

    def test_what_is_drawn(self):
        """report_data.step11_warnings: each `!!` in its place, as
        written but for what the database holds already (DRAWN11): a
        check's data from the checks (control_failed, its C not byte order
        on the old machine), the closing's from the verdicts, the locales
        not on the new machine from theirs, before their PostgreSQL names,
        which, like those of the refused one, are drawn from the old
        machine's encodings; the text of each one from its data, the block
        step 11 prints (locale_order.bang_block); and what stored11 keeps
        of each."""
        import locale_order as lo
        stored = StepElevensChecksStored.stored()
        stored['parts']['control']['old']['C'] = {'state': 'not byte order'}
        # zh_TW's line is drawn from the `!!` on another encoding.
        stored['parts']['postgres_use']['left_out'] = []
        pg = {'o': {'codeset': 'UTF-8', 'alias': 'none', 'spelling': 'none',
                    'reach': 'imported'}}
        other = {'groups': [{'encoding': 'BIG5', 'names': ['zh_TW']}],
                 'same': [], 'told': False, 'unknown': [], 'errors': [],
                 'whole': [], 'other': []}
        kept = {k: v for k, v in other.items() if k not in ('same', 'whole')}
        bangs = [('control_failed', {}), ('not_on_new_machine', {}),
                 ('other_encoding', kept), ('closing', {})]
        # r's.
        refused = [b for b in StepElevensChecksStored.bangs()
                   if b[0] == 'glibc_refused']
        got = rd.step11_warnings(self.written(refused + bangs, stored), None)
        self.assertEqual([w['kind'] for w in got], [
            'control_failed', 'glibc_refused', 'not_on_new_machine',
            'use_not_checked', 'ctype_characters_changed', 'other_encoding',
            'closing'])
        self.assertEqual(json.dumps([
            w['data'] for w in got if w['kind'] in dict(refused + bangs)]),
            json.dumps([
                {'side': 'old', 'names': ['C']},
                {'locales': [{'name': 'r', 'side': 'both', 'categories': [
                    'LC_COLLATE']}], 'postgres': {'r': {
                        'codeset': 'GBK', 'alias': 'none', 'spelling': 'none',
                        'reach': 'superuser'}}},
                {'locales': ['o'], 'postgres': pg},
                dict(other, same=['zh_TW']), {'state': 'tables'}]))
        for w in got:
            self.assertEqual(w['text'], lo.bang_block(
                w['kind'], w['data'], lo.Printing('utf-8', None)))
        self.assertEqual(got[0]['text'].split('\n')[0],
                         '!! Control FAILED on the OLD machine: C did not '
                         'measure as byte order, which')
        self.refused(lambda: rd.step11_warnings(self.written(
            [], whole=False), None), 'gave no `!!` closing, and what the run '
            'holds calls for one', rd.ReportError)
        self.assertIsNone(rd.step11_warnings(self.made(), None))
        self.assertEqual(rd.stored11('closing', {'state': 'tables'}), {})
        self.assertEqual(rd.stored11('control_failed', {'side': 'old'}), {})
        self.assertEqual(rd.stored11('not_on_new_machine', {
            'locales': ['o'], 'postgres': pg}), {})
        self.assertEqual(rd.stored11('other_encoding', other), kept)
        for kind in ('glibc_refused', 'not_measured'):
            self.assertEqual(rd.stored11(kind, {
                'locales': [{'name': 'o'}], 'postgres': pg}),
                {'locales': [{'name': 'o'}]})

    def test_what_the_machines_decide_is_drawn(self):
        """The first `!!`, which has no row, from each machine's glibc version
        and build alone: one build on both, or an order that cannot be told, of
        the version of the old one; none where the new one is newer; the
        version a tag names no release of, from the machine of its side; and
        each machine as the counts name it, a build not known included."""
        import locale_order as lo
        A, B = 'glibc-2.34-60.el9.x86_64', 'glibc-2.34-100.el9.x86_64'
        V, X = 'glibc 2.34.9000', 'glibc 2.34.9001'
        self.assertEqual(rd.stored11('version_names_no_release', {
            'side': 'old', 'tag': 't', 'version': 'v'}), {})
        for (old, new), first in (
                (((V, A), (V, A)), [('same_build', {})]),
                (((V, None), (X, B)),
                 [('machines_order_undetermined', {'version': V})]),
                (((V, A), (X, B)), [])):
            with self.subTest(first=first):
                db = self.written([('version_names_no_release', {})] * 2,
                                  sides=[(*old, 'a' * 64), (*new, 'b' * 64)],
                                  step0=[('glibc-2.34', b, None)
                                         for b in (A, B)])
                got = rd.step11_warnings(db, None)
                self.assertEqual(
                    [(w['kind'], w['data']) for w in got][:len(first) + 2],
                    first + [('version_names_no_release',
                              {'side': s, 'version': v, 'tag': 'glibc-2.34'})
                             for s, (v, _) in (('old', old), ('new', new))])
                for w in got:
                    self.assertEqual(w['text'], lo.bang_block(
                        w['kind'], w['data'], lo.Printing('utf-8', None)))
                m = rd.step11_counts(*rs.step11(db))['machines']
                self.assertEqual(
                    [m['old']['label'], m['new']['label']],
                    [old[1] or f'{V} (build unknown)', new[1]])

    # A group of characters and one of bytes whose rules change, as the
    # checks hold it, and what its `!!` says of them on an output of UTF-8.
    CHANGED = {
        'ctype_characters_changed': (
            [{'chars': ['U+A7C5'], 'classified': True,
              'upper': {'old': 'U+A7C5', 'new': 'U+0282'}},
             {'chars': ['U+0378'], 'classified': False,
              'classes': {'old': [], 'new': ['alpha']}}],
            {'locales': 1, 'names': ['a'], 'label': 'LC_CTYPE_group_1',
             'count': 2, 'classified': [{
                 'character': 'U+A7C5',
                 'change': 'gains the capital \u0282 (U+0282)'}],
             'who': '1 locale(s): a'}, 'character_groups', ('classified',)),
        'ctype_bytes_changed': (
            [{'bytes': ['B7'], 'lower': {'old': 'B7', 'new': 'CC'}}],
            {'locales': 1, 'names': ['a'], 'label': 'LC_CTYPE_group_2',
             'bytes': [{'byte': 'B7',
                        'change': 'gains the small letter 0xCC'}],
             'who': '1 locale(s): a'},
            'byte_groups', ('bytes',)),
        'euc_characters_changed': (
            [{'chars': ['U+00E9'], 'classified': True,
              'upper': {'old': 'U+00E9', 'new': 'U+00C9'}}],
            {'groups': [{'encoding': 'UTF-8', 'names': ['a']}], 'count': 1,
             'classified': [{'character': 'U+00E9',
                             'change': 'gains the capital \u00c9 (U+00C9)'}],
             'label': 'LC_CTYPE_group_3', 'who': '1 locale(s) (UTF-8: a)'},
            'euc', ('classified', 'groups')),
    }

    def test_what_changes_in_a_group_is_drawn_from_the_checks(self):
        """The characters the old machine classified, with what changes in
        each, and the bytes, which a `!!` on the character rules says of its
        group, are drawn from the group the checks hold, two of one kind each
        from its own, and shown as the output of step 11 could print them:
        of UTF-8 with the character itself, of ASCII with its number alone;
        never as this process's output can."""
        stored = StepElevensChecksStored.stored()
        ctype = stored['parts']['ctype']
        ctype['character_groups'] = []
        bangs, want = [], []
        for kind, (changes, data, at, drawn) in self.CHANGED.items():
            groups = (ctype['euc']['character_groups'] if at == 'euc'
                      else ctype[at])
            for name in ('a', 'b'):
                here = json.loads(json.dumps(changes))
                said = json.loads(re.sub(r'(?<=["\s])a(?=["\)])', name,
                                         json.dumps(data)))
                if name == 'b' and kind == 'ctype_characters_changed':
                    here = here[1:]
                    said.update(count=1, classified=[])
                groups.append({'names': [name], 'changes': here})
                written = rd.stored11(kind, said)
                self.assertFalse(set(written) & {'who', 'label', *drawn},
                                 kind)
                said['label'] = f'LC_CTYPE_group_{len(want) + 1}'
                bangs.append((kind, written))
                want.append(said)
        for encoding in ('utf-8', 'ascii'):
            with self.subTest(encoding=encoding):
                got = self.of(self.CHANGED, self.written(
                    bangs, stored, encoding=encoding))
                there = json.loads(json.dumps(want))
                if encoding == 'ascii':
                    for d in there:
                        for x in d.get('classified', ()):
                            x['change'] = x['change'].replace(
                                '\u0282 (U+0282)', 'U+0282').replace(
                                '\u00c9 (U+00C9)', 'U+00C9')
                self.assertEqual(json.dumps([w['data'] for w in got]),
                                 json.dumps(there))
                self.assertEqual(
                    '\ua7c5 (U+A7C5 LATIN' in got[0]['text'],
                    encoding == 'utf-8')
                self.assertEqual(got[0]['text'].isascii(),
                                 encoding == 'ascii')

    def test_who_a_change_names_is_drawn(self):
        """Every kind whose head names its locales (locale_order.WHO) is
        written without those words, which are drawn from the rest of its
        data."""
        import locale_order as lo
        self.assertEqual({k for k, v in rd.DRAWN11.items()
                          if v and 'who' in v}, set(lo.WHO))
        sequences = [{'bytes': 'C3 A9', 'old': 'U+00E9', 'new': 'U+0041'}]
        for kind, more in (('utf8_changed', {}),
                           ('utf8_one_side', {'side': 'old', 'why': []})):
            with self.subTest(kind=kind):
                stored = StepElevensChecksStored.stored()
                stored['parts']['ctype']['utf8']['names'] = ['a', 'b']
                stored['parts']['ctype']['character_groups'] = []
                data = dict(more, locales=2, sequences=sequences,
                            label='LC_CTYPE_group_1',
                            who='2 locale(s) of UTF-8')
                written = rd.stored11(kind, data)
                self.assertFalse(set(written) & {'who', 'label', 'locales'})
                for encoding in ('utf-8', 'ascii'):
                    got, = self.of([kind], self.written(
                        [(kind, written)], stored, encoding=encoding))
                    self.assertEqual(json.dumps(got['data']),
                                     json.dumps(data))
                    self.assertEqual('\u00e9 (U+00E9 LATIN' in
                                     got['text'], encoding == 'utf-8')

    def test_reasons_made_of_values(self):
        """A reason step 11 makes of values is written as those values, with
        no word of the sentence and without the old machine's encoding,
        which the locale's row holds, and drawn as it said it: an encoding
        that changed, alone or beside another reason and its machine, first
        or not; a locale measured over different strings. One made of texts
        alone is written as its text."""
        import locale_order as lo
        change = lo.encoding_changed('EUC-JP', 'UTF-8')
        back = ('the way back is not known', 'old')
        for why, said, stored in (
                (change, 'its encoding changed from EUC-JP on the old machine '
                 'to UTF-8 on the new one', {'encoding_now': 'UTF-8'}),
                (lo.reasons_said([(change, None)]), 'Its encoding changed '
                 'from EUC-JP on the old machine to UTF-8 on the new one',
                 {'reasons': [{'encoding_now': 'UTF-8'}]}),
                (lo.reasons_said([(change, None), back]), 'Its encoding '
                 'changed from EUC-JP on the old machine to UTF-8 on the new '
                 'one and the way back is not known (on the old machine)',
                 {'reasons': [{'encoding_now': 'UTF-8'}, 'the way back is '
                              'not known (on the old machine)']}),
                (lo.reasons_said([back, (change, None)]), 'the way back is '
                 'not known (on the old machine) and its encoding changed '
                 'from EUC-JP on the old machine to UTF-8 on the new one',
                 {'reasons': ['the way back is not known (on the old '
                              'machine)', {'encoding_now': 'UTF-8'}]}),
                (lo.different_strings((9091, 'EUC-JP'), (12, 'UTF-8')),
                 'measured over different strings on the two machines (9,091 '
                 'as EUC-JP, then 12 as UTF-8), so the orders cannot be '
                 'compared', {'strings': [9091, 12],
                              'encoding_now': 'UTF-8'}),
                (lo.reasons_said([back]), 'the way back is not known (on the '
                 'old machine)', 'the way back is not known (on the old '
                 'machine)')):
            with self.subTest(said=said):
                self.assertEqual(why, said)
                got = json.loads(json.dumps(lo.stored_values([why])))
                self.assertEqual(got, [stored])
                again = rd._why_said(got[0], 'EUC-JP')
                self.assertIs(type(again), str)
                self.assertEqual(again, said)

    def test_the_euc_not_checked_are_drawn_from_the_checks(self):
        """The `!!` on the locales of EUC whose character rules were not
        checked is written with none of its data, drawn from the part of the
        checks that names each: its reasons once, each with its machine and
        its locales by encoding, the old machine's, or the new one's where
        only that is of EUC."""
        stored = StepElevensChecksStored.stored()
        stored['parts']['ctype']['euc']['not_checked'] = [
            {'name': 'a', 'side': 'both',
             'why': {'encoding_now': 'BIG5'}},
            {'name': 'zh_TW', 'side': 'both',
             'why': {'encoding_now': 'EUC-TW'}},
            {'name': 'r', 'side': 'old', 'why': 'iconv_open said x'}]
        data = {'reasons': [
            {'why': 'iconv_open said x', 'side': 'old', 'groups': [
                {'encoding': 'EUC-KR', 'names': ['r']}]},
            {'why': 'Its encoding changed from BIG5 on the old machine to '
                    'EUC-TW on the new one', 'side': 'both', 'groups': [
                        {'encoding': 'EUC-TW', 'names': ['zh_TW']}]},
            {'why': 'Its encoding changed from EUC-JP on the old machine to '
                    'BIG5 on the new one', 'side': 'both', 'groups': [
                        {'encoding': 'EUC-JP', 'names': ['a']}]}]}
        data['reasons'].sort(key=lambda x: (x['why'].lower(), x['side']))
        self.assertEqual(rd.stored11('euc_not_checked', data), {})
        got, = self.of(['euc_not_checked'], self.written(
            [('euc_not_checked', {})], stored,
            codesets=dict(self.CODESETS, a='EUC-JP', zh_TW='BIG5',
                          r='EUC-KR')))
        self.assertEqual(json.dumps(got['data']), json.dumps(data))

    def test_the_characters_file_as_audit_sh_gives_it(self):
        """The path step 11's `!!` name, joined as audit.sh joins it: a
        folder given with a / at its end keeps both."""
        for folder in ('/x', '/x/', 'x'):
            with self.subTest(folder=folder):
                self.assertEqual(
                    rd.characters_file(SimpleNamespace(out_dir=folder,
                                                       pair='a.b')),
                    folder + '/measured_order_characters.a.b.tsv')

    # Each `!!` whose locales are listed by encoding, always the old
    # machine's: what is drawn of a run whose old machine holds a in EUC-JP
    # and zh_TW in EUC-TW, and what is written of it beside their names, None
    # where nothing is (run_store.CALLED11).
    BY_ENCODING = [{'encoding': 'EUC-JP', 'names': ['a']},
                   {'encoding': 'EUC-TW', 'names': ['zh_TW']}]
    LISTED = {
        'use_error_new': ({'groups': BY_ENCODING}, None),
        'use_error_both': ({'groups': BY_ENCODING}, None),
        'use_error_moved': (
            {'side': 'new', 'from': 'EUC-JP', 'to': 'BIG5', 'why': ['w'],
             'groups': BY_ENCODING[:1]},
            {'side': 'new', 'to': 'BIG5', 'why': ['w']}),
        'euc_sequences_changed': (
            {'groups': BY_ENCODING, 'sequences': [
                {'bytes': 'A1 A1', 'old': 'U+0041', 'new': 'U+0042'}],
             'label': 'LC_CTYPE_group_1',
             'who': '2 locale(s) (EUC-JP: a; EUC-TW: zh_TW)'},
            {'sequences': [
                {'bytes': 'A1 A1', 'old': 'U+0041', 'new': 'U+0042'}]}),
        'euc_characters_changed': (
            {'groups': BY_ENCODING[1:], 'count': 1, 'classified': [],
             'label': 'LC_CTYPE_group_1',
             'who': '1 locale(s) (EUC-TW: zh_TW)'}, None),
        'euc_same': ({'other': False, 'groups': BY_ENCODING}, None),
        'euc_ascii_same': ({'side': 'old', 'groups': BY_ENCODING}, None)}

    def test_locales_listed_by_encoding_are_drawn(self):
        """Each `!!` that lists its locales by the old machine's encoding
        of them is written with their names alone, or with nothing where the
        rest of the run gives them (run_store.CALLED11), and drawn whole from
        them and the encodings, its keys in their order; every kind
        DRAWN11 says so of."""
        self.assertEqual(set(self.LISTED), {
            k for k, v in rd.DRAWN11.items() if v and 'groups' in v})
        cs = dict(self.CODESETS, a='EUC-JP', zh_TW='EUC-TW')
        for kind, (data, written) in self.LISTED.items():
            with self.subTest(kind=kind):
                kept = rd.stored11(kind, data)
                self.assertEqual(written is None, kind in rs.CALLED11)
                self.assertEqual(kept, {} if written is None else dict(
                    written, names=[n for g in data['groups']
                                    for n in g['names']]))
                s = StepElevensChecksStored.stored()
                if kind == 'euc_characters_changed':
                    s['parts']['ctype']['euc']['character_groups'] = [
                        {'names': ['zh_TW'], 'changes': [{
                            'chars': ['U+3000'], 'classified': False,
                            'classes': {'old': [], 'new': ['punct']}}]}]
                self.runs_of(kind, s)
                got, = self.of([kind], self.written(
                    [(kind, kept)], s, codesets=cs))
                self.assertEqual(json.dumps(got['data']),
                                 json.dumps(data))

    @staticmethod
    def runs_of(kind, s):
        """The stored checks S made those of a run that calls for the `!!` of
        KIND LISTED holds: a and zh_TW, of EUC."""
        use, ctype = s['parts']['postgres_use'], s['parts']['ctype']
        ctype['character_groups'] = []
        states = {'use_error_new': ('converts', 'error'),
                  'use_error_both': ('error', 'error'),
                  'use_error_moved': ('error', 'error'),
                  'euc_ascii_same': ('error', 'converts')}.get(kind)
        if states:
            use['left_out'] = []
            use['rows'] += [{'name': n, 'rows': [dict(zip(
                ('bytes', 'before', 'now'), ('a1a1', *states)))]}
                for n in ('a', 'zh_TW')]
            s['lines'].update(a=('utf8', None), zh_TW=('other encoding',
                                                       None))
        for n in {'euc_same': ('a', 'zh_TW'), 'euc_ascii_same': (
                'a', 'zh_TW'), 'euc_characters_changed': ('zh_TW',)}.get(
                    kind, ()):
            s['lines'][n] = ('euc', s['lines'][n][1])

    def test_the_drawing_refuses(self):
        """A `!!` written with what is drawn (a check's data, the
        closing's state, the locales not on the new machine and their
        PostgreSQL names), which the table refuses; a check's `!!` the rest of
        the run does not call for, and one it calls for that is not written;
        and, where what the rest calls for is not what the checks print, each
        way."""
        bad = StepElevensChecksStored.stored()
        bad['parts']['control']['old']['C'] = {'state': 'not byte order'}
        for bangs, stored in (
                ([('closing', {'state': 'tables'})], None),
                ([('control_failed', {'side': 'old'})], bad),
                ([('not_on_new_machine', {'locales': ['o'], 'postgres': {}})],
                 None)):
            with self.subTest(bangs=bangs):
                self.refused(lambda: self.written(bangs, stored),
                             'CHECK constraint failed')
        good = StepElevensChecksStored.stored()
        for s in (good, bad):
            s['parts']['ctype']['character_groups'] = []
        whole = lambda s: _harness.step11_whole(  # noqa: E731
            [], self.VERDICTS, s['parts'], self.CODESETS)
        for bangs, stored, said, printed in (
                ([('control_failed', {}), *whole(good)], good,
                 'gave a `!!` control_failed that what the run holds does not '
                 'call for', 'is a control_failed the checks do not print'),
                ([b for b in whole(bad) if b[0] != 'control_failed'], bad,
                 'gave no `!!` control_failed, and what the run holds calls '
                 'for one', r"the checks print \['control_failed'\], which "
                            'step 11 did not write')):
            with self.subTest(said=said):
                db = self.written(bangs, stored, whole=False)
                self.refused(lambda: rd.step11_warnings(db, None), said,
                             rd.ReportError)
                with mock.patch.object(rd, '_called11',
                                       lambda rows, *a: rows):
                    self.refused(lambda: rd.step11_warnings(db, None),
                                 printed, rd.ReportError)


class TheBangsTheRestCallsFor(unittest.TestCase):
    """Each `!!` of steps 1, 2 and 11 that is a row of `warning` has its
    presence and place, where the other rows of the run tell them, held to
    what they call for once its step ended (run_store.bangs_held;
    glibc_locale_data.step1_called, filter_lc_collate_changes.step2_called,
    report_data._called11). On runs made here, whose `!!` are listed by hand in
    the order each step prints them and hold, among them all, every kind the
    rest calls for: each run is read back; and with a row of such a kind
    forgotten, with any given twice or swapped with the next, with the machine
    or build of one that says only that changed, or with one more of a kind it
    does not give, it is refused, naming the `!!`."""

    # What the rest of the run calls for: every kind of it, by step.
    CALLED = {
        1: ('same_commit', 'same_tree_machines', 'same_tree',
            'direction_undetermined', 'signatures_unchecked',
            'machine_not_checked', 'build_charmaps_unchecked',
            'build_not_checked', 'collation_version_unknown',
            'collation_version_same', 'sides_read_as_tags',
            'code_not_compared'),
        2: ('same_commit', 'same_tree_machines', 'same_tree',
            'direction_undetermined', 'added_not_at_old',
            'rules_not_compared', 'c_utf8_no_source', 'c_utf8_differs',
            'names_untraced', 'charmaps_not_run', 'charmap_builds_unsettled',
            'charmap_distro_buildable', 'charmap_search_not_run',
            'translit_unsettled', 'charmap_sources_missing'),
        # Those after CALLED11 hold data nothing else does: utf8_changed or
        # utf8_one_side is called for, and which of the two only its row says.
        11: rs.CALLED11 + (
            'glibc_refused', 'not_measured', 'ctype_earlier_format',
            'use_not_checked', 'use_back_not_checked', 'use_back_changed',
            'use_error_partial', 'use_wrong_result', 'utf8_changed',
            'utf8_one_side')}

    # The others, whose presence the check takes from their own row. One of
    # these forgotten can go unseen:
    UNSEEN = {
        1: ('machine_entries_skipped',),
        2: ('added_rules_unknown',),
        11: ('charmaps_machine_not_checked', 'charmaps_not_checked',
             'other_encoding', 'partly_measured')}
    # and one of these stops the run, by what else is drawn from it (measured
    # on made-up pairs of machines, 29.10f).
    MISSED = {1: (), 2: (), 11: (
        'ctype_not_checked', 'euc_sequences_changed', 'tables_not_used',
        'use_error_any_db', 'use_error_moved', 'use_error_one_side',
        'use_partial_unknown')}

    def test_every_kind_has_its_condition_or_is_known_to_have_none(self):
        """Each kind of `!!` that is a row of `warning` is in CALLED, whose
        runs hold it, or in UNSEEN or MISSED, once: a new kind is red here
        until what calls for it is written (step1_called, step2_called,
        _called11), or that none is."""
        import filter_lc_collate_changes as flc
        import glibc_locale_data as g
        import locale_order as lo
        for step, given in ((1, g.STEP1_KINDS), (2, flc.STEP2_KINDS),
                            (11, set(lo.SAID) - set(rd.ORDER_KINDS))):
            with self.subTest(step=step):
                self.assertEqual(sorted(given), sorted(
                    self.CALLED[step] + self.UNSEEN[step]
                    + self.MISSED[step]))

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='bangs-called-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def path(self):
        return os.path.join(self.d, f'run{len(os.listdir(self.d))}.sqlite')

    # ------------------------------------------------------- the runs

    def run12(self, old, new, words, machines=(), tags=(), rebuilt=None,
              versions=None, rules=None, cm=None, bangs1=(), bangs2=None,
              untraced=(1, 1), ended=True):
        """A run of steps 1 and 2: the sides OLD and NEW, the order check's
        WORDS, what step 1 wrote of its MACHINES (builds), TAGS (each one's
        status), REBUILT and VERSIONS, step 2's RULES and character set check
        CM (a run_store.Charmaps), and their `!!`; UNTRACED, on which
        machines aa is not traced; neither step's last row unless ENDED."""
        db = self.path()
        rs.create(db)
        rs.write_run(db, old, new, os.fsencode(self.d),
                     (b'/a', b'/b') if machines else None)
        rs.write_classes(db, *words[2:])
        builds = [n for n, c in zip((old, new), words[2:]) if c == 'build']
        if builds:
            rs.write_builds(db, [(n, f'{i:040x}') for i, n in enumerate(
                dict.fromkeys(builds), 1)])
        if machines:
            rs.write_machines(db, {b: (1, 1, None) for b in machines})
        if tags:
            rs.write_tags(db, [(f'{i:012x}', s, 'd')
                               for i, s in enumerate(tags, 1)])
        if rebuilt:
            rs.write_rebuilt(db, rebuilt)
        if versions:
            rs.write_tag_versions(db, versions)
        for kind, data in bangs1:
            rs.write_warning(db, 1, kind, data)
        if ended or bangs2 is not None:
            rs.write_order(db, *words)
        if bangs2 is None:
            return db
        nothing = words[1] != 'none'
        if not nothing:
            rs.write_aliases(db, ({'x': 'x.UTF-8'},) * 2)
            write_rules(db, rules)
        if machines:
            names = (['C', 'aa'], ['C', 'aa'])
            v = measured_verdicts(names)
            _harness.write_step11(db, [('glibc 2.28', None, 'a' * 64),
                                       ('glibc 2.34', None, 'b' * 64)], v)
            if not nothing:
                rs.write_traced(db, names, tuple(
                    {'aa': 'w'} if x else {} for x in untraced))
        if not nothing:
            rs.write_charmaps(db, cm)
        for kind, data in bangs2:
            rs.write_warning(db, 2, kind, data)
        if ended:
            rs.write_rules_notes(db, None if nothing or machines else [])
        return db

    @staticmethod
    def check(state='compared', missing=(), **parts):
        """A character set check: each of PARTS given one build."""
        cm = StepTwosNamesStored.check()
        if state == 'not run':
            check = dict.fromkeys(cm.check)
            check.update(state='not run', why='w', not_compared=list(missing))
            return rs.Charmaps(check, [], cm.builds, [])
        b = dict(dict.fromkeys(rs.BUILD_KEYS), entry='aa.KOI8-R', source='aa',
                 old='KOI8-R', new='KOI8-R')
        more = {'unsettled': {'why': 'w'}, 'translit_unsettled': {'why': 'w'},
                'distro': {'entry': None, 'codepoints': [65], 'via': ['aa']}}
        for p in parts:
            cm.builds[p.replace('_', ' ')].append(dict(b, **more[p]))
        if 'translit_unsettled' in parts:
            cm.check['translit'] = 'compared'
        cm.check.update(not_compared=list(missing),
                        charmaps=['KOI8-R', 'UTF-8'])
        return cm._replace(pairs=[('KOI8-R', 'KOI8-R', None, None, None)],
                           unsearched=['KOI8-R'])

    def runs12(self):
        """[(name, step, what run12 takes)]: STEP the one whose `!!` its case
        is of."""
        T8, T9, tag = 'glibc-2.28', 'glibc-2.34', ('tag', 'tag')
        two = {T8: '2.28', T9: '2.34'}
        last = [('sides_read_as_tags', {}), ('code_not_compared', {})]
        lines = ['locale sources', '!! charmaps NOT checked against p: w']
        code = [('code_not_compared', {})]
        machine = [('machine_not_checked', {})]
        why = {'detail': 'no tag holds both'}
        build = ('build', 'build')
        diff = rule('both', 'differs', chars=[65])
        return [
            ('two tags of one commit', 1, dict(
                old=T8, new=T8, words=('same', 'commit', *tag),
                tags=('no-gpg',), versions={T8: '2.28'}, bangs1=[
                    ('same_commit', {}), ('signatures_unchecked', {}),
                    ('collation_version_same', {}), *last])),
            ('one tree, no order, a version not known', 1, dict(
                old=T8, new=T9, words=('undetermined', 'tree', *tag),
                tags=('good', 'bad'), versions={T8: '2.28', T9: None},
                bangs1=[('same_tree', {}), ('direction_undetermined', why),
                        ('signatures_unchecked', {}),
                        ('collation_version_unknown', {}), *last])),
            ('two machines of one tree', 1, dict(
                old=B8, new=B9, words=('forward', 'tree', *build),
                machines=(B8, B9), tags=('good', 'good'), bangs1=[
                    ('same_tree_machines', {}),
                    ('machine_entries_skipped', {'machine': B8, 'entries': [
                        {'entry': 'x', 'why': 'y'}]}), *machine, *code])),
            # One of each machine, alike, and the old one's first.
            ('two machines of one build', 1, dict(
                old=B8, new=B8, words=('same', 'commit', *build),
                machines=(B8,), tags=('good',), bangs1=[
                    ('same_commit', {}), *[('machine_entries_skipped', {
                        'machine': B8, 'entries': [
                            {'entry': 'x', 'why': 'y'}]})] * 2, *machine,
                    ('collation_version_same', {}), *code])),
            ('two machines, entries of both skipped', 1, dict(
                old=B8, new=B9, words=('forward', 'none', *build),
                machines=(B8, B9), tags=('good', 'good'), bangs1=[
                    *[('machine_entries_skipped', {'machine': b, 'entries': [
                        {'entry': 'x', 'why': 'y'}]}) for b in (B8, B9)],
                    *machine, *code])),
            ('two builds, one whose charmaps were not checked', 1, dict(
                old=B8, new=B9, words=('forward', 'none', *build),
                tags=('good', 'good'),
                rebuilt={B8: (0, 1, [], lines), B9: (0, 1, [], lines[:1])},
                bangs1=[('build_charmaps_unchecked', {'build': B8}),
                        ('build_not_checked', {}), *code])),
            ('a tag and a build', 1, dict(
                old=T8, new=B9, words=('forward', 'none', 'tag', 'build'),
                tags=('good', 'good'), versions={T8: '2.28'},
                rebuilt={B9: (0, 1, [], lines[:1])},
                bangs1=[('build_not_checked', {}), *last])),
            # As the sides print it: once a side.
            ('one build given as both sides, its charmaps not checked', 1,
             dict(old=B8, new=B8, words=('same', 'commit', *build),
                  tags=('good',), rebuilt={B8: (0, 1, [], lines)}, bangs1=[
                      ('same_commit', {}),
                      *[('build_charmaps_unchecked', {'build': B8})] * 2,
                      ('build_not_checked', {}),
                      ('collation_version_same', {}), *code])),
            *((f'step 2, {nothing} and no order', 2, dict(
                old=T8, new=T9, words=('undetermined', nothing, *tag),
                versions=two, bangs1=[
                    (kind, {}), ('direction_undetermined', why), *last],
                bangs2=[(kind, {}), ('direction_undetermined', {})]))
              for nothing, kind in (('commit', 'same_commit'),
                                    ('tree', 'same_tree'))),
            ('step 2, two machines of one tree', 2, dict(
                old=B8, new=B9, words=('forward', 'tree', *build),
                machines=(B8, B9),
                bangs1=[('same_tree_machines', {}), *machine, *code],
                bangs2=[('same_tree_machines', {})])),
            ('step 2 on tags', 2, dict(
                old=T8, new=T9, words=('forward', 'none', *tag), versions=two,
                bangs1=last, rules={
                    'nn': rule('new', 'not compared'),
                    'bb': rule('both', 'not compared')},
                cm=self.check(missing=['zz.UTF-8'], unsettled=1, distro=1,
                              translit_unsettled=1),
                bangs2=[('added_not_at_old', {}),
                        ('added_rules_unknown', {'unread': {'nn': 'w'}}),
                        ('rules_not_compared', {}), ('c_utf8_no_source', {}),
                        ('charmap_builds_unsettled', {}),
                        ('charmap_distro_buildable', {}),
                        ('charmap_search_not_run', {}),
                        ('translit_unsettled', {}),
                        ('charmap_sources_missing', {})])),
            # C is said of apart, never among the files only the new side has.
            ('step 2, C at the new tag alone, an alias of no file', 2, dict(
                old=T8, new=T9, words=('forward', 'none', *tag), versions=two,
                bangs1=last, rules={'C': rule('new', 'not compared'),
                                    'an_alias': rule('neither',
                                                     'not compared')},
                cm=StepTwosNamesStored.check(),
                bangs2=[('rules_not_compared', {}),
                        ('c_utf8_no_source', {})])),
            ('step 2, a name not traced on the new machine alone', 2, dict(
                old=B8, new=B9, words=('forward', 'none', *build),
                machines=(B8, B9), bangs1=[*machine, *code],
                rules={'aa': rule('both')}, untraced=(0, 1),
                cm=StepTwosNamesStored.check(),
                bangs2=[('names_untraced', {'machine': B9})])),
            ('step 2 on two machines, its check not run', 2, dict(
                old=B8, new=B9, words=('forward', 'none', *build),
                machines=(B8, B9), bangs1=[*machine, *code],
                rules={'C': diff, 'aa': rule('both')},
                cm=self.check('not run', missing=['zz.UTF-8']),
                bangs2=[('c_utf8_differs', {}),
                        ('names_untraced', {'machine': B8}),
                        ('names_untraced', {'machine': B9}),
                        ('charmaps_not_run', {}),
                        ('charmap_sources_missing', {})])),
        ]

    @staticmethod
    def items(step, db, during=False):
        """The `!!` of STEP drawn from DB: refused as the page refuses them."""
        import filter_lc_collate_changes as flc
        import glibc_locale_data as g
        if step == 1:
            return g.step1_items(db)
        if step == 2:
            return flc.step2_items(db, during=during)
        return [(w['kind'], w['data'], w['text'])
                for w in rd.step11_warnings(db, None)]

    # The locales of step 11's run and their encodings on the old machine;
    # x is the changed one.
    V11 = {'C': ('firm', 'built in'), 'POSIX': ('firm', 'built in'),
           'aa': ('far', '-'), 'bb': ('firm', 'sort table'),
           'gone': ('only old', '-'), 'ref': ('refused', 'both'),
           'un': ('unmeasured', '-'), **{n: ('firm', 'sort table') for n in (
               'e_same', 'e_new', 'e_both', 'e_old', 'e_moves', 'e_not', 'e_a',
               'e_b', 'e_c', 'e_z', 'e_bb', 'e_same2')}}
    CS11 = dict({n: 'EUC-JP' for n in V11 if n.startswith('e_')},
                C='ANSI_X3.4-1968', POSIX='ANSI_X3.4-1968', aa='UTF-8',
                bb='UTF-8', gone='UTF-8', ref='UTF-8', un='UTF-8')

    def run11(self, checks, bangs, versions=('glibc 2.28', 'glibc 2.34'),
              builds=('glibc-2.28-251.el8', 'glibc-2.34-100.el9'),
              in_part=(), not_compared=(), table=None, v=None):
        db = self.path()
        rs.create(db)
        rs.write_step0(db, [('glibc-2.28', builds[0], None),
                            ('glibc-2.34', builds[1], None)])
        v = v or self.V11
        rs.write_step11(
            db, [(n, b, c * 64) for n, b, c in zip(versions, builds, 'ab')],
            v, {n: cs for n, cs in self.CS11.items() if n in v},
            [dict(StepElevensGroupsStored.group(['x']), **(
                {'sort_table': table} if table is not None else {}))],
            checks, bangs, 'utf-8', list(in_part), list(not_compared), None)
        return db

    def checks11(self):
        """The checks of a run in which each thing they look at is wrong."""
        error = lambda n, before, now: {  # noqa: E731
            'name': n, 'rows': [{'bytes': 'a1a1', 'before': before,
                                 'now': now}]}
        one = [{'chars': ['U+3000'], 'classified': False,
                'classes': {'old': [], 'new': ['punct']}}]
        libc = lambda: {  # noqa: E731
            'replaced': True, 'stale': 1, 'other': 1, 'processes': 3,
            'looked_for': ['postgres'], 'not_checked': {
                'machine': ['m'], 'named': [], 'unnamed': 0}}
        line = {n: 'euc' for n in self.V11 if n.startswith('e_')}
        line.update(aa='utf8', bb='utf8')
        use = {'e_new': None, 'e_both': None, 'e_old': None, 'bb': None,
               'aa': None}
        return {
            'parts': {
                'control': {
                    'old': {'C': {'state': 'not byte order'},
                            'POSIX': {'state': 'not measured', 'error': 'e'}},
                    'new': {'C': {'state': 'not byte order'},
                            'POSIX': {'state': 'byte order'}}},
                'money': {'changed': [{'name': 'aa', 'old': 2, 'new': 3}],
                          'not_checked': [{'name': 'bb', 'side': 'old',
                                           'why': 'w'}]},
                'postgres_libc': {'old': libc(), 'new': libc()},
                'postgres_use': {
                    'rows': [error('e_new', 'converts', 'error'),
                             error('e_both', 'error', 'error'),
                             error('e_old', 'error', 'converts'),
                             {'name': 'bb', 'why': 'w'}],
                    'added': [],
                    'groups': [{'encoding': 'EUC-JP', 'names': ['e_same'],
                                'sequences': []}],
                    'back_groups': [{
                        'encoding': 'EUC-JP', 'names': ['e_same'],
                        'characters': [{
                            'char': 65, 'through': [],
                            'before': 'not turned back',
                            'now': 'turned back'}]}],
                    'back_changed': [{'name': 'e_moves', 'characters': [
                        {'char': 65, 'old': {'bytes': '41'}, 'new': {}}]}],
                    'back_not_checked': [{'name': 'aa', 'side': 'old',
                                          'utf8': True}],
                    'left_out': []},
                'ctype': {
                    'character_groups': [{'names': ['aa', 'bb', 'x'],
                                          'changes': one},
                                         {'names': ['aa'], 'changes': one}],
                    'byte_groups': [{'names': ['bb'], 'changes': [
                        {'bytes': ['B7'],
                         'lower': {'old': 'B7', 'new': 'CC'}}]}],
                    'euc': {'character_groups': [
                                {'names': ['e_moves'], 'changes': one},
                                {'names': ['e_same2', 'e_bb'],
                                 'changes': one}],
                            'not_checked': [{'name': 'e_not', 'side': 'old',
                                             'why': 'w'}]},
                    'utf8': {'names': ['aa', 'bb']}}},
            'lines': {**{n: (line.get(n), use.get(n, 'converts'))
                         for n, (v, _) in self.V11.items() if v != 'only old'},
                      'x': ('utf8', 'converts'), 'C': (None, None),
                      'POSIX': (None, None), 'ref': (None, None)}}

    SEQ = [{'bytes': 'C2 80', 'old': 'U+0080', 'new': 'U+0041'}]

    def runs11(self):
        """[(name, what run11 takes)]."""
        entry = {'names': ['e_same'], 'parts': [
            {'encoding': 'EUC-JP', 'alike': 'one side', 'sides': [
                {'side': 'old', 'count': 1}]}], 'unknown_on': []}
        bare = _harness.bare_checks({
            'C': ('firm', 'built in'), 'POSIX': ('firm', 'built in')})
        few = {n: self.V11[n] for n in ('C', 'POSIX')}
        no = lambda *kinds: [(k, {}) for k in kinds]  # noqa: E731
        early = copy.deepcopy(bare)
        early['parts']['ctype']['utf8']['names'] = ['x']
        clean = copy.deepcopy(bare)
        none = {'replaced': False, 'stale': 0, 'other': 0,
                'looked_for': ['postgres'], 'not_checked': {
                    'machine': [], 'named': [], 'unnamed': 0}}
        clean['parts'].update(
            money={'changed': [], 'not_checked': []},
            postgres_libc={'old': dict(none), 'new': dict(none)})
        return [
            ('everything wrong', dict(
                checks=self.checks11(),
                builds=('glibc-2.28.9000-1.el8', 'glibc-2.34-100.el9'),
                versions=('glibc 2.28.9000', 'glibc 2.34.9000'),
                table={},     # no line of its table
                in_part=[{'side': 'new', 'charmap': 'UTF-8', 'names': ['aa'],
                          'sequences': ['C0 80']}],
                not_compared=[{'why': 'w', 'names': ['aa', 'un'],
                               'same_items': False}],
                bangs=no('tag_names_no_release', 'version_names_no_release',
                         'tables_disagree', 'control_failed', 'control_failed',
                         'control_not_checked', 'glibc_replaced', 'libc_stale',
                         'libc_other', 'glibc_replaced', 'libc_other',
                         'tables_not_compared', 'measured_in_part')
                + [('glibc_refused', {'locales': [
                        {'name': 'ref', 'categories': ['LC_COLLATE']}]}),
                   ('not_measured', {'locales': [
                       {'name': 'un', 'reason': 'error', 'side': 'old',
                        'why': 'w'}]})]
                + no('not_on_new_machine', 'money_changed',
                     'money_not_checked', 'libc_not_checked', 'libc_stale',
                     'libc_not_checked', 'use_error_new', 'use_error_both')
                + [('use_error_partial', {'entries': [entry]}),
                   ('use_wrong_result', {'entries': [
                       {'lower': [], 'names': ['e_same']}]}),
                   ('use_back_changed', {'entries': [
                       {'encoding': 'EUC-JP', 'names': ['e_moves']}]}),
                   ('use_not_checked', {'reasons': [{'groups': [
                       {'encoding': 'UTF-8', 'names': ['bb']}]}]}),
                   ('use_back_not_checked', {'encodings': [
                       {'encoding': 'UTF-8', 'count': 1}]})]
                # Those of EUC by the names of their locales, whatever the
                # order they are listed in.
                + no('ctype_characters_changed', 'ctype_characters_changed',
                     'ctype_bytes_changed')
                + [('euc_sequences_changed', {'names': ['e_a'],
                                              'sequences': self.SEQ}),
                   ('euc_sequences_changed', {'names': ['e_z', 'e_b'],
                                              'sequences': self.SEQ}),
                   ('euc_characters_changed', {}),
                   ('euc_sequences_changed', {'names': ['e_c'],
                                              'sequences': self.SEQ})]
                + no('euc_characters_changed')
                + [('utf8_changed', {'sequences': self.SEQ}),
                   ('ctype_not_checked', {'locales': [
                       {'name': 'un', 'side': 'old', 'why': 'w'}]})]
                + no('euc_same', 'euc_ascii_same', 'euc_ascii_same',
                     'euc_ascii_same', 'euc_not_checked', 'closing'))),
            ('files of an earlier format', dict(
                checks=early, v=few, bangs=no(
                    'money_earlier_format', 'libc_earlier_format',
                    'use_earlier_format')
                + [('ctype_earlier_format', {'side': 'both'}),
                   ('utf8_one_side', {'side': 'old', 'why': [],
                                      'sequences': self.SEQ})]
                + no('closing'))),
            ('no process found', dict(
                checks=clean, v=few, bangs=no(
                    'libc_no_process', 'libc_no_process',
                    'use_earlier_format')
                + [('ctype_earlier_format', {'side': 'both'})]
                + no('closing'))),
        ]

    def runs(self):
        """[(name, step, its database, the `!!` it was given)]."""
        return [(name, step, self.run12(**to), to[f'bangs{step}'])
                for name, step, to in self.runs12()] + [
            (name, 11, self.run11(**to), to['bangs'])
            for name, to in self.runs11()]

    # ------------------------------------------------------ the tests

    def test_each_run_is_read_back(self):
        """And their `!!` hold every kind of CALLED."""
        seen = {1: set(), 2: set(), 11: set()}
        for name, step, db, bangs in self.runs():
            with self.subTest(name):
                kinds = [k for k, _ in bangs]
                self.assertEqual([k for k, *_ in self.items(step, db)], kinds)
                seen[step] |= set(kinds)
        for step, kinds in self.CALLED.items():
            self.assertEqual(set(kinds) - seen[step], set(), step)

    def rewritten(self, db, step, rows):
        """A copy of DB whose rows of STEP are ROWS."""
        to = self.path()
        shutil.copyfile(db, to)
        with contextlib.closing(rs._connect(to, 'rw')) as c:
            c.execute('BEGIN')
            c.execute('DELETE FROM warning WHERE step = ?', (step,))
            c.executemany('INSERT INTO warning VALUES (?, ?, ?, ?)', [
                (step, i, k, json.dumps(d)) for i, (k, d) in enumerate(rows)])
            c.execute('COMMIT')
        return to

    def refused(self, step, db, said):
        with self.assertRaisesRegex(
                rd.ReportError if step == 11 else rs.StoreError,
                f'step {step} (.*; )?{said}'):
            self.items(step, db)
        os.remove(db)

    def test_a_row_forgotten_repeated_moved_or_too_many_is_refused(self):
        for name, step, db, rows in self.runs():
            for i, (kind, data) in enumerate(rows):
                one = ('utf8_changed or utf8_one_side'
                       if kind.startswith('utf8_') else kind)
                none = f'gave no `!!` {one}, and what the run holds calls'
                more = f'gave a `!!` {kind} that what the run holds does not'
                cases = [('forgotten', rows[:i] + rows[i + 1:], none),
                         ('twice', rows[:i + 1] + rows[i:], more)]
                if kind not in self.CALLED[step]:
                    del cases[0]    # nothing else says it must be there
                if rows[i + 1:] and rows[i + 1] != rows[i]:
                    cases.append(('moved', rows[:i] + [rows[i + 1], rows[i]]
                                  + rows[i + 2:],
                                  'gave its `!!` in the order '))
                for what, given, said in cases:
                    with self.subTest(name, i=i, kind=kind, what=what):
                        self.refused(step, self.rewritten(db, step, given),
                                     said)

    # What a test gives of a kind that holds data of its own.
    KEPT = {'build_charmaps_unchecked': {'build': B8},
            'direction_undetermined': {'detail': 'd'},
            'names_untraced': {'machine': B8}}

    def test_one_of_a_kind_the_run_does_not_call_for_is_refused(self):
        """Each kind of CALLED, alone, before the last of a run that gives
        none of it."""
        for step, kinds in self.CALLED.items():
            runs = [r for r in self.runs() if r[1] == step]
            for kind in kinds:
                name, _, db, rows = next(
                    r for r in runs if kind not in dict(r[3])) \
                    if any(kind not in dict(r[3]) for r in runs) else (
                        None,) * 4
                if name is None:        # every run gives it
                    self.assertIn(kind, ('code_not_compared', 'closing'))
                    continue
                data = (self.KEPT.get(kind, {}) if step == 1 or
                        kind == 'names_untraced' else {})
                with self.subTest(kind=kind, step=step, run=name):
                    self.refused(step, self.rewritten(
                        db, step, rows[:-1] + [(kind, data)] + rows[-1:]),
                        # Of the two on UTF-8, one is too many.
                        'gave a `!!` ' + ('utf8_(changed|one_side)' if
                                          kind.startswith('utf8_') else kind)
                        + ' that what the run holds does not')

    def test_the_machine_of_a_row_is_held(self):
        """What a row holds that only says which of two it is of: another in
        its place, refused as other data."""
        for step, run, kind, data in (
                (1, 'two builds, one whose charmaps were not checked',
                 'build_charmaps_unchecked', {'build': B9}),
                (2, 'step 2 on two machines, its check not run',
                 'names_untraced', {'machine': 'm'})):
            (db, rows), = [(d, r) for n, _, d, r in self.runs() if n == run]
            i = [k for k, _ in rows].index(kind)
            with self.subTest(kind=kind):
                self.refused(step, self.rewritten(
                    db, step, rows[:i] + [(kind, data)] + rows[i + 1:]),
                    re.escape(f"gave its `!!` ['{kind}'] with other data"))

    def test_a_run_cut_in_steps_1_and_2_is_read_as_far_as_it_got(self):
        """Before its step's last row, the `!!` it gave so far are drawn, not
        held to what the rest calls for: step 1's, and step 2's while it
        prints them; after, None of step 2's."""
        cut = {'two tags of one commit': 1, 'step 2 on tags': 2}
        for name, step, to in self.runs12():
            if name not in cut:
                continue
            bangs = to[f'bangs{step}']
            for n in range(len(bangs) + 1):
                with self.subTest(name, n=n):
                    db = self.run12(**dict(to, **{f'bangs{step}': bangs[:n]}),
                                    ended=False)
                    self.assertEqual(
                        [k for k, *_ in self.items(step, db, during=True)],
                        [k for k, _ in bangs[:n]])
                    if step == 2:
                        self.assertIsNone(self.items(2, db))

    def test_what_a_step_that_ended_did_not_write_is_refused(self):
        """A side's version, step 2's character set check, or a build of step
        0's that is no build: refused, not a traceback."""
        import filter_lc_collate_changes as flc
        runs = {n: db for n, _, db, _ in self.runs()}
        for name, step, sql, said in (
                ('two tags of one commit', 1, 'DELETE FROM tag_version',
                 "step 1 ended, and wrote no glibc version of 'glibc-2.28'"),
                ('step 2 on tags', 2, 'DELETE FROM charmap_check',
                 'step 2 compared, and holds no character set check'),
                ('no process found', 11,
                 "UPDATE step0 SET build = 'glibc' WHERE side = 'old'",
                 "step 11's `!!`: IndexError")):
            with self.subTest(name):
                with contextlib.closing(rs._connect(runs[name], 'rw')) as c:
                    c.execute(sql)
                with self.assertRaisesRegex(
                        rd.ReportError if step == 11 else rs.StoreError, said):
                    self.items(step, runs[name])
        self.assertTrue(flc.step2_ended(runs['step 2 on tags']))

    def test_the_table_refuses_what_the_rest_gives(self):
        """A row of step 11 of a kind of CALLED11 holds nothing; of another
        kind, or of another step, it may."""
        import sqlite3
        db = self.path()
        rs.create(db)
        put = 'INSERT INTO warning VALUES (?, ?, ?, ?)'
        with contextlib.closing(rs._connect(db, 'rw')) as c:
            for i, kind in enumerate(rs.CALLED11):
                with self.subTest(kind=kind):
                    with self.assertRaisesRegex(sqlite3.IntegrityError,
                                                'CHECK constraint failed'):
                        c.execute(put, (11, i, kind, '{"a":1}'))
                    c.execute(put, (11, i, kind, '{}'))
                    c.execute(put, (1, i, kind, '{"a":1}'))
            c.execute(put, (11, 99, 'glibc_refused', '{"a":1}'))
        self.assertEqual(len(set(rs.CALLED11)), 27)

    def test_a_database_of_the_version_before_is_refused(self):
        """The rule of the table changes the number of the database: one that
        holds what this version draws reads as another version's."""
        db = self.path()
        rs.create(db)
        self.assertNotEqual(rs.FORMAT, 1656698703)
        with contextlib.closing(rs._connect(db, 'rw')) as c:
            c.execute('PRAGMA user_version = 1656698703')
        with self.assertRaisesRegex(rs.StoreError, 'was made by another '
                                                   'version of this tool'):
            rs.step11_warnings(db)


class TheRestGivesAWarning(unittest.TestCase):
    """What of a `!!` of step 11 the rest of the run's rows gives, and its row
    does not hold (report_data.DRAWN11, DRAWN11_EACH): each `!!` whole, by
    hand, and what is written of it, by hand too, each turned into the other
    beside the rows it is drawn from; and one written with what is drawn, or
    whose rows cannot give it."""

    V = {'C': ('firm', 'built in'), 'a': ('far', '-'), 'b': ('far', '-'),
         'f': ('firm', 'sort table'), 'ro': ('refused', 'old'),
         'rn': ('refused', 'new'), 'rb': ('refused', 'both'),
         'r2': ('refused', 'both'), 'new': ('only new', '-'),
         'gone': ('only old', '-')}

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step11-rest-')
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    @staticmethod
    def error(name, before, now):
        return {'name': name, 'rows': [
            {'bytes': 'a1', 'before': before, 'now': now}]}

    def drawn(self, bangs, use=None, utf8=(), changed='UTF-8',
              not_compared=(), v=None):
        """The `!!` of a run that holds BANGS as they are written: USE,
        what is stored of upper() (whose lines of a locale none gives are
        'converts'), the locales of UTF-8, and x, the changed locale, of
        CHANGED on the old machine."""
        import locale_order as lo
        v = v or self.V
        s = StepElevensChecksStored.stored()
        u = s['parts']['postgres_use']
        u.update(rows=[], left_out=[])
        u.update(use or {})
        s['parts']['ctype']['utf8']['names'] = list(utf8)
        s['parts']['ctype']['character_groups'] = []
        for c in s['parts']['control'].values():
            del c['POSIX']
        given = {*lo.use_lines_given(u, bangs, v),
                 *(x['name'] for x in u['back_not_checked'])}
        s['lines'] = {n: (None if x[0] == 'refused' or n == 'C' else 'utf8',
                          None if n in given else 'converts')
                      for n, x in {**v, 'x': rs.CHANGED}.items()
                      if x[0] not in ('only new', 'only old')}
        db = os.path.join(self.d, f'run{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        rs.write_step11(
            db, StepElevensChecksStored.SIDES, v, _harness.codesets_of(v),
            [dict(_harness.table_alone_group(['x']), locales={'x': {
                'codeset': {'new': 'UTF-8', 'old': changed}}})], s,
            _harness.step11_whole(bangs, v, s['parts'],
                                  _harness.codesets_of(v),
                                  not_compared=not_compared),
            'utf-8', [], list(not_compared), None)
        kinds = {k for k, _ in bangs}
        return [w['data'] for w in rd.step11_warnings(db, None)
                if w['kind'] in kinds]

    def held(self, kind, whole, written, before=(), **run):
        """WHOLE is written as WRITTEN, and drawn whole from it beside BEFORE
        (the names PostgreSQL gives its locales aside), of whose kinds it is
        none and after which step 11 prints it."""
        self.assertEqual(rd.stored11(kind, whole), written)
        self.assertNotIn(kind, dict(before))
        got = self.drawn([*before, (kind, written)], **run)[-1]
        self.assertEqual(json.dumps(got), json.dumps(
            {k: got['postgres'] if k == 'postgres' else whole[k]
             for k in rd.KINDS[kind][1]}))

    def test_the_machine_that_refuses(self):
        each = [('ro', 'old', ['LC_CTYPE']), ('rn', 'new', ['LC_COLLATE']),
                ('rb', 'both', ['LC_CTYPE']), ('r2', 'old', ['LC_CTYPE']),
                ('r2', 'new', ['LC_COLLATE'])]
        self.held('glibc_refused', {'locales': [
            {'name': n, 'side': s, 'categories': c} for n, s, c in each],
            'postgres': {}}, {'locales': [
                {'name': n, 'categories': c} for n, _, c in each]})

    def test_the_machine_and_the_reason_of_one_error(self):
        for name, before, now, why, side, reason in (
                ('rn', 'error', 'not measured', [], 'old', 'refused'),
                ('ro', 'not measured', 'error', [], 'new', 'refused'),
                ('new', 'not measured', 'error', [], 'new', 'absent'),
                ('a', 'converts', 'error', ['w'], 'new', 'unknown'),
                ('b', 'error', 'not measured', ['w'], 'old', 'unknown')):
            with self.subTest(name=name):
                groups = [{'encoding': 'EUC-JP', 'names': [name]}]
                self.held('use_error_one_side', {
                    'side': side, 'reason': reason, 'why': why,
                    'groups': groups}, {'why': why, 'groups': groups},
                    use={'rows': [self.error(name, before, now)]})
        groups = [{'encoding': 'EUC-JP', 'names': ['a', 'b']}]
        for rows, message in (
                ([self.error('a', 'error', 'converts'),
                  self.error('b', 'converts', 'error')], 'have 2 values'),
                ([self.error('a', 'error', 'error'),
                  self.error('b', 'error', 'converts')], "KeyError\\('a'\\)")):
            with self.subTest(message=message), \
                    self.assertRaisesRegex(rd.ReportError, message):
                self.drawn([('use_error_one_side', {
                    'why': ['w'], 'groups': groups})], use={'rows': rows})
        # One the old machine refuses beside one it does not have.
        with self.assertRaisesRegex(rd.ReportError, 'have 2 values'):
            self.drawn([('use_error_one_side', {'why': [], 'groups': [
                {'encoding': 'EUC-JP', 'names': ['new', 'ro']}]})],
                use={'rows': [self.error(n, 'not measured', 'error')
                              for n in ('new', 'ro')]})

    def test_why_it_is_not_checked(self):
        rows = [{'name': n, 'why': w} for n, w in (
            ('a', 'x'), ('b', 'y'), ('new', 'x'))]
        reasons = [{'why': 'x', 'groups': [
            {'encoding': 'EUC-JP', 'names': ['a', 'new']}]},
            {'why': 'y', 'groups': [{'encoding': 'UTF-8', 'names': ['b']}]}]
        self.held('use_not_checked', {'reasons': reasons}, {'reasons': [
            {'groups': x['groups']} for x in reasons]}, use={'rows': rows})
        with self.assertRaisesRegex(rd.ReportError, 'have 2 values'):
            self.drawn([('use_not_checked', {'reasons': [{'groups': [
                {'encoding': 'X', 'names': ['a', 'b']}]}]})],
                use={'rows': rows})

    def test_what_a_file_before_the_way_back_leaves(self):
        e = [{'encoding': 'UTF-8', 'count': 2}]
        for sides, side in ((('old', 'old'), 'old'), (('new', 'new'), 'new'),
                            (('old', 'new'), 'both'),
                            (('both', 'old'), 'both'),
                            (('both', 'both'), 'both')):
            with self.subTest(sides=sides):
                self.held('use_back_not_checked', {
                    'side': side, 'utf8': 1, 'encodings': e},
                    {'encodings': e}, use={'back_not_checked': [
                        {'name': n, 'side': s, 'utf8': n == 'a'}
                        for n, s in zip('ab', sides)]})

    def test_the_numbers_of_the_groups_and_the_locales_of_utf8(self):
        seq = [{'bytes': 'C2 80', 'old': 'U+0080', 'new': 'U+0041'}]
        one, two = (('euc_sequences_changed', {
            'names': [n], 'sequences': seq}) for n in 'ab')
        for before, label in (((), 'LC_CTYPE_group_1'),
                              ((one, two), 'LC_CTYPE_group_3')):
            for kind, more in (('utf8_changed', {}),
                               ('utf8_one_side', {'side': 'old', 'why': []})):
                with self.subTest(kind=kind, label=label):
                    self.held(kind, dict(
                        more, locales=2, sequences=seq, label=label,
                        who='2 locale(s) of UTF-8'), dict(
                            more, sequences=seq), before, utf8=['a', 'b'])

    def test_the_code_of_the_two_machines(self):
        self.assertEqual(self.drawn(
            [('tables_not_used', {})], not_compared=[
                {'why': 'w', 'names': ['a'], 'same_items': False}]),
            [{'code': 'open'}])
        self.assertEqual(rd.stored11('tables_not_used', {'code': 'open'}), {})
        real = rs.step11_groups
        with unittest.mock.patch.object(rs, 'step11_groups', lambda db: [
                dict(g, sort_table={'state': 'no line'}) for g in real(db)]):
            self.assertEqual(self.drawn([
                ('tables_disagree', {}), ('tables_not_used', {})]),
                [{'names': ['x'], 'more': 0}, {'code': 'differs'}])

    def test_what_a_machine_without_charmaps_leaves(self):
        far = {n: x for n, x in self.V.items() if n != 'f'}
        for side, changed, v, decide, named in (
                ('old', 'EUC-JP', None, True, True),
                ('either', 'EUC-JP', far, False, True),
                ('new', 'EUC-JP', None, True, False),
                ('old', 'UTF-8', None, True, False)):
            with self.subTest(side=side, changed=changed):
                self.held('charmaps_machine_not_checked', {
                    'side': side, 'why': 'w', 'named_by_bytes': named,
                    'tables_decide': decide}, {'side': side, 'why': 'w'},
                    changed=changed, v=v)
        for side, changed, names, named in (
                ('old', 'EUC-JP', ['x'], True), ('old', 'UTF-8', ['x'], False),
                ('old', 'EUC-JP', ['a'], False), ('new', 'EUC-JP', ['x'],
                                                  False)):
            with self.subTest(side=side, changed=changed, names=names):
                groups = [{'names': ['b'], 'why': 'v'},
                          {'names': names, 'why': 'w'}]
                self.held('charmaps_not_checked', {
                    'side': side, 'named_by_bytes': named, 'groups': groups},
                    {'side': side, 'groups': groups}, changed=changed)

    def test_the_encodings_postgresql_does_not_know(self):
        """'whole': an encoding with no error listed, on each machine that
        has a locale of it that is neither said not known there nor, by a `!!`
        on an error of upper(), one that does not convert there."""
        groups = [{'encoding': 'KOI8-T', 'names': ['a']},
                  {'encoding': 'PT154', 'names': ['b', 'new']},
                  {'encoding': 'TIS-620', 'names': ['f', 'gone', 'x']}]
        errors = [{'encoding': 'KOI8-T', 'alike': 'one side', 'sides': [
            {'side': 'old', 'count': 1}]}]
        def fails(kind, names, **d):
            return (kind, dict(d, **(
                {'names': names} if kind == 'use_error_moved' else
                {'groups': [{'encoding': 'X', 'names': names}]})))
        for unknown, before, rows, told, whole in (
                ([], (), [], True, [
                    {'side': 'both', 'encodings': ['PT154', 'TIS-620']}]),
                ([], (), [], False, []),
                ([{'side': 'old', 'groups': [
                    {'encoding': 'PT154', 'names': ['b']},
                    {'encoding': 'TIS-620', 'names': ['f', 'gone', 'x']}]}],
                 (), [], True, [
                     {'side': 'new', 'encodings': ['PT154', 'TIS-620']}]),
                ([{'side': 'both', 'groups': [
                    {'encoding': 'TIS-620', 'names': ['f', 'gone', 'x']}]}],
                 [fails('use_error_any_db', ['b', 'new'], side='new',
                        why='w')], [self.error('b', 'converts', 'error'),
                                    self.error('new', 'not measured',
                                               'error')], True,
                 [{'side': 'old', 'encodings': ['PT154']}]),
                ([], [fails('use_error_moved', ['f', 'x'], side='both',
                            to='TIS-620', why=[]),
                      fails('use_error_one_side', ['gone'], why=[])],
                 [self.error('f', 'error', 'error'),
                  self.error('x', 'error', 'error'),
                  self.error('gone', 'error', 'not measured')], True,
                 [{'side': 'both', 'encodings': ['PT154']}])):
            with self.subTest(unknown=unknown, before=before, told=told):
                d = {'groups': groups, 'told': told, 'errors': errors,
                     'other': []}
                self.held('other_encoding', dict(
                    d, same=['f'], unknown=unknown, whole=whole), dict(
                        d, unknown=[{'side': x['side'], 'names': [
                            n for g in x['groups'] for n in g['names']]}
                            for x in unknown]), before, use={'rows': rows})

    def test_what_does_not_turn_back(self):
        """What each machine does not turn back into bytes, counted from the
        groups of characters, on each way the two compare; of a locale of two
        encodings, the new machine's first."""
        no, yes = 'not turned back', 'turned back'
        def group(encoding, names, *states):
            return {'encoding': encoding, 'names': names, 'characters': [
                {'char': 65 + i, 'through': [], 'before': b, 'now': n}
                for i, (b, n) in enumerate(states)]}

        def part(encoding, alike, **sides):
            return {'encoding': encoding, 'alike': alike, 'sides': [
                {'side': s, 'count': n} for s, n in sides.items()]}
        for groups, parts in (
                ([group('E', ['a', 'b'], (no, no), (no, no))],
                 [part('E', 'same', old=2, new=2)]),
                ([group('E', ['a', 'b'], (no, yes), (yes, no))],
                 [part('E', 'as many', old=1, new=1)]),
                ([group('E', ['a', 'b'], (no, no), (yes, no))],
                 [part('E', 'within', old=1, new=2)]),
                ([group('E', ['a', 'b'], (no, yes), (yes, no), (yes, no))],
                 [part('E', 'mixed', old=1, new=2)]),
                ([group('E', ['a'], (no, yes)),
                  group('E', ['b'], (yes, yes), (no, yes))],
                 [part('E', 'one side', old=1)]),
                ([group('E', ['a', 'b'], (no, 'not measured')),
                  group('F', ['a', 'b'], ('not measured', no))],
                 [part('F', 'one side', new=1),
                  part('E', 'one side', old=1)])):
            with self.subTest(parts=parts):
                rest = {'lower': [], 'names': ['a', 'b']}
                self.held('use_wrong_result', {'entries': [
                    dict({'parts': parts}, **rest)]}, {'entries': [rest]},
                    use={'back_groups': groups})
        changed = [{'name': n, 'characters': [
            {'char': 65 + i, 'old': {'bytes': '41'}, 'new': {}}
            for i in range(k)]} for n, k in (('a', 2), ('b', 2), ('f', 1))]
        self.held('use_back_changed', {'entries': [
            {'encoding': 'E', 'count': 2, 'names': ['a', 'b']},
            {'encoding': 'E', 'count': 1, 'names': ['f']}]}, {'entries': [
                {'encoding': 'E', 'names': ['a', 'b']},
                {'encoding': 'E', 'names': ['f']}]},
            use={'back_changed': changed})
        with self.assertRaisesRegex(rd.ReportError, 'have 2 values'):
            self.drawn([('use_back_changed', {'entries': [
                {'encoding': 'E', 'names': ['a', 'f']}]})],
                use={'back_changed': changed})

    def test_one_written_with_what_is_drawn(self):
        """Each key DRAWN11 and DRAWN11_EACH name, alone, and one of each kind
        drawn whole: refused, by the table where the rest of the run gives the
        kind whole (run_store.CALLED11), else where it is drawn (what the
        run calls for taken as written, since most of these it does not)."""
        given = mock.patch.object(rd, '_called11', lambda rows, *a: rows)
        for kind, keys in rd.DRAWN11.items():
            for k in keys or ('state',):
                error, message = (
                    (rs.StoreError, 'CHECK constraint failed: step <> 11 OR')
                    if kind in rs.CALLED11 else
                    (rd.ReportError, rf"{kind}, holds \['{k}'\], which"))
                with self.subTest(kind=kind, key=k), given, \
                        self.assertRaisesRegex(error, message):
                    self.drawn([(kind, dict(
                        {'other_encoding': {'groups': [], 'unknown': []},
                         'use_error_one_side': {'groups': []},
                         'use_error_moved': {'names': []},
                         'euc_sequences_changed': {'names': []},
                         'glibc_refused': {'locales': []}}.get(kind, {}),
                        **{k: 1 if k != 'groups' else []}))])
        for kind, (key, keys) in rd.DRAWN11_EACH.items():
            for k in keys:
                with self.subTest(kind=kind, each=k), given, \
                        self.assertRaisesRegex(rd.ReportError,
                        rf"{kind}, holds \['{key}.{k}'\], which"):
                    self.drawn([(kind, dict(
                        {'groups': []} if kind == 'other_encoding' else {},
                        **{key: [{k: 1}]}))])


class StepTwosNamesStored(unittest.TestCase):
    """run_store's tables of the names step 2 compared besides its rules
    (alias, each side's locale.alias; traced, the names each of two machines
    could not trace and why, the names measured on each drawn from step 11's
    verdicts), and what draws from them step 2's list
    (filter_lc_collate_changes.listed_drawn, listed_from_db, summary_lines,
    summary_from_db; glibc_locale_data's step2-list) and its rules by name
    (by_name_drawn, by_name_from_db, not_beside), on what no audit.sh run of
    the suite reaches: each refusal of the writers and of the tables, with its
    message, and of the names not traced where step 11 wrote no verdicts; each
    refusal of the drawings; and what each draws."""

    AL = ({'swedish': 'sv_SE.ISO-8859-1', 'thai': 'th_TH.TIS-620'},
          {'swedish': 'sv_SE.ISO-8859-1', 'thai': 'th_TH.TIS-620'})

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step2_names_')
        self.addCleanup(shutil.rmtree, self.d, True)

    def made(self, machines=None, classes=('tag', 'tag'), nothing='none',
             old='glibc-2.28', new='glibc-2.34'):
        db = os.path.join(self.d, f'run.{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        rs.write_run(db, old, new, os.fsencode(self.d), machines)
        rs.write_order(db, 'same' if nothing != 'none' else 'forward',
                       nothing, *classes)
        return db

    def refused(self, call, message, error=rs.StoreError):
        with self.assertRaisesRegex(error, message):
            call()

    def compared(self, rules=None, cm=None, notes=True, aliases=None,
                 **made):
        """A run whose step 2 compared: its aliases, its rules, its
        character set check (CM; one that compared nothing listed by
        default) and its notes."""
        db = self.made(**made)
        rs.write_aliases(db, aliases or self.AL)
        write_rules(db, rules or {
            'sv_SE': rule('both'), 'th_TH': rule('both', 'differs',
                                                 chars=[65]),
            'ab_CD': rule('both', 'not compared')})
        if cm is not False:
            rs.write_charmaps(db, cm or self.check())
        if notes:
            rs.write_rules_notes(db, None if made.get('machines')
                                 else [])
        return db

    @staticmethod
    def check(listed=(), unsettled=(), anyway=()):
        """The facts of a check that compared, listing LISTED (changed),
        UNSETTLED (not compared) and ANYWAY (left out, changed)."""
        b = lambda source, **more: dict(dict.fromkeys(rs.BUILD_KEYS),
                                        entry=source + '.UTF-8',
                                        source=source, old='UTF-8',
                                        new='UTF-8', **more)
        parts = {p: [] for p in rs.CHARMAP_PARTS + rs.TRANSLIT_PARTS}
        parts['listed'] = [b(x, codepoints=[65], via=[x]) for x in listed]
        parts['unsettled'] = [b(x, why='w') for x in unsettled]
        parts['anyway'] = [b(x, count=1, via=[x]) for x in anyway]
        check = dict.fromkeys(c for c in rs.CHARMAP_CHECK_COLUMNS
                              if c != 'id')
        check.update(state='compared', builds=1, charmaps=['UTF-8'],
                     not_compared=[], translit='no change')
        return rs.Charmaps(check, [], parts, [])

    def test_written_and_read_back(self):
        db = self.made()
        self.assertIsNone(rs.aliases(db))
        self.assertIsNone(rs.measured(db))
        sides = (self.AL[0], {'thai': 'th_TH.TIS-620'})
        rs.write_aliases(db, sides)
        self.assertEqual(rs.aliases(db), sides)
        # A name not UTF-8, as locale_order reads it (surrogateescape),
        # kept as its bytes and given back in the order Python sorts it.
        odd = b'caf\xe9'.decode('utf-8', 'surrogateescape')
        names = (['C', 'sv_SE.utf8', odd, 'été'], ['C', 'th_TH'])
        measured_stored(db, names, ({odd: 'its encoding was not '
                                          'measured'}, {}))
        self.assertEqual(rs.measured(db), (
            (sorted(names[0]), names[1]),
            ({odd: 'its encoding was not measured'}, {})))

    def test_the_writers_refuse(self):
        db = self.made()
        odd = '\ud83d'
        for call, message in (
                (lambda: rs.write_aliases(db, self.AL[0]),
                 'are not two sides'),
                (lambda: rs.write_aliases(db, (self.AL[0],)),
                 'are not two sides'),
                (lambda: rs.write_aliases(db, (['x'], self.AL[1])),
                 "the old side's aliases"),
                (lambda: rs.write_aliases(db, (self.AL[0], {})),
                 "the new side's aliases"),
                (lambda: rs.write_aliases(db, ({}, self.AL[1])),
                 "the old side's aliases"),
                (lambda: rs.write_aliases(db, ({'': 'x'}, self.AL[1])),
                 'old alias .* is not a name'),
                (lambda: rs.write_aliases(db, ({'x': ''}, self.AL[1])),
                 'old alias x: locale .* is not a name'),
                (lambda: rs.write_aliases(db, ({odd: 'x'}, self.AL[1])),
                 'is not UTF-8'),
                (lambda: rs.write_aliases(os.path.join(self.d, 'no'),
                                          self.AL), 'is not there'),
                (lambda: rs.write_traced(db, (['a'],), ({}, {})),
                 'are not two sides'),
                (lambda: rs.write_traced(db, 'ab', ({}, {})),
                 'are not two sides'),
                (lambda: rs.write_traced(db, (['a'], ['b']), 'ab'),
                 'are not two sides'),
                (lambda: rs.write_traced(db, ('ab', ['b']), ({}, {})),
                 'the old machine measured'),
                (lambda: rs.write_traced(db, ([1], ['b']), ({}, {})),
                 'old measured 1 is not a name'),
                (lambda: rs.write_traced(db, (['a'], ['b']), ({},)),
                 'are not two sides'),
                (lambda: rs.write_traced(db, (['a'], []), ({}, {})),
                 'the new machine measured'),
                (lambda: rs.write_traced(db, ([], ['a']), ({}, {})),
                 'the old machine measured'),
                (lambda: rs.write_traced(db, (['a'], ['b']), ({}, [])),
                 'the new machine untraced'),
                (lambda: rs.write_traced(db, (['a', 'a'], ['b']),
                                         ({}, {})), 'a name twice'),
                (lambda: rs.write_traced(db, (['a'], ['b']),
                                         ({'b': 'w'}, {})),
                 'could not trace .*b.*, which it did not measure'),
                (lambda: rs.write_traced(db, (['a'], ['b']),
                                         ({'a': ''}, {})),
                 'why untraced .* is not a name'),
                (lambda: rs.write_traced(db, (['a'], ['b']),
                                         ({'a': odd}, {})),
                 'why untraced .* is not UTF-8'),
                (lambda: rs.write_traced(db, ([''], ['b']), ({}, {})),
                 'old measured .* is not a name'),
                (lambda: rs.write_traced(db, ([odd], ['b']), ({}, {})),
                 'is no name `locale -a` gives'),
                (lambda: rs.write_traced(os.path.join(self.d, 'no'),
                                         (['a'], ['b']), ({}, {})),
                 'is not there'),
                # Step 2's names are step 11's, which step 11 wrote first.
                (lambda: rs.write_traced(db, (['a'], ['b']), ({}, {})),
                 'step 11 wrote no verdicts')):
            with self.subTest(message=message):
                self.refused(call, message)
        rs.write_aliases(db, self.AL)
        self.refused(lambda: rs.write_aliases(db, ({'x': 'y'}, {'x': 'y'})),
                     "step 2's aliases written already")
        v = measured_verdicts((['a', 'c'], ['b', 'c']))
        rs.write_step11(db, [('o', None, 'a' * 64), ('n', None, 'b' * 64)], v,
                        _harness.codesets_of(v), [],
                        _harness.bare_checks(v), [], 'utf-8', [], [], None)
        for names, message in (
                ((['a', 'c', 'x'], ['b', 'c']),
                 "on the old machine \\['x'\\], which step 11 did not"),
                ((['a'], ['b', 'c']),
                 "on the old machine none of \\['c'\\], which step 11 "
                 'measured'),
                ((['a', 'c'], ['b']),
                 "on the new machine none of \\['c'\\]"),
                ((['a', 'c'], ['a', 'b', 'c']),
                 "on the new machine \\['a'\\], which step 11 did not")):
            with self.subTest(names=names):
                self.refused(lambda: rs.write_traced(db, names, ({}, {})),
                             message)
        rs.write_traced(db, (['a', 'c'], ['b', 'c']), ({}, {}))
        self.refused(lambda: rs.write_traced(db, (['a', 'c'], ['b', 'c']),
                                             ({}, {})),
                     'the names not traced written already')

    def test_the_tables_refuse(self):
        """A row the writers would refuse, put in by hand: each CHECK, a
        row each refuses alone."""
        import sqlite3
        alias = 'INSERT INTO alias (side, name, target) VALUES (?, ?, ?)'
        meas = 'INSERT INTO traced (side, untraced) VALUES (?, ?)'
        for sql, row in (
                (alias, ('mid', 'a', 'b')),
                (alias, ('old', '', 'b')),
                (alias, ('old', 'a', '')),
                (alias, ('old', None, 'b')),
                (meas, ('mid', '{}')),
                (meas, ('old', None)),
                (meas, ('old', '[]')),
                (meas, ('old', b'{}')),
                (meas, ('old', 'x'))):
            with self.subTest(row=row):
                db = self.made()
                c = sqlite3.connect(db, isolation_level=None)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql, row)
                finally:
                    c.close()
        db = self.made()
        c = sqlite3.connect(db, isolation_level=None)
        try:
            c.execute(alias, ('old', 'a', 'b'))
            c.execute(alias, ('new', 'a', 'b'))
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(alias, ('old', 'a', 'c'))
            c.execute(meas, ('old', '{}'))
            c.execute(meas, ('new', '{"a": "w"}'))
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(meas, ('old', '{}'))
        finally:
            c.close()

    def test_the_readers_refuse(self):
        """No database; and the names not traced of a run step 11 wrote no
        verdicts in, for which there is no name to give."""
        import sqlite3
        db = self.made()
        c = sqlite3.connect(db)
        try:
            for side in ('old', 'new'):
                c.execute("INSERT INTO traced VALUES (?, '{}')", (side,))
            c.commit()
        finally:
            c.close()
        self.refused(lambda: rs.measured(db), 'step 11 wrote no verdicts')
        for call in (rs.aliases, rs.measured):
            self.refused(lambda: call(os.path.join(self.d, 'no.sqlite')),
                         'is not there')

    def test_the_list_drawn(self):
        """listed_drawn: the names whose rules differ or were not
        compared, each file the check lists and the aliases of each side
        built from one, the entries not read; those not ASCII left out;
        those it could not compare apart (not_compared_names); none where
        step 2 compared nothing."""
        import filter_lc_collate_changes as f
        facts = f.RulesFacts('o', 'n', 'tag', 'tag', False, None, None)
        rules = {'aa': rule('both', 'differs', chars=[65]),
                 'bb': rule('neither', 'not compared'),
                 'cc': rule('both'), 'zz': rule('old', 'not compared')}
        al = ({'cc_alias': 'cc.UTF-8', 'gg_alias': 'gg.UTF-8',
               'bøk': 'cc.ISO-8859-1'},
              {'cc_alias': 'cc.UTF-8', 'dd_alias': 'dd.UTF-8'})
        got = f.listed_drawn(rules, facts, {'ee': ['why']},
                             {'cc': 'changed', 'dd': 'not compared'}, al)
        self.assertEqual(got.names, ['aa', 'bb', 'cc', 'cc_alias', 'dd',
                                     'dd_alias', 'ee'])
        self.assertEqual(got.not_ascii, ['bøk'])
        self.assertEqual(got.not_compared, ['bb', 'dd', 'dd_alias', 'ee'])
        self.assertEqual(got.record, {
            'state': 'reported', 'compared': ['aa', 'cc', 'cc_alias'],
            'not_compared': ['bb', 'dd', 'dd_alias', 'ee']})
        nothing = facts._replace(nothing='commit', what='one commit')
        self.assertEqual(f.listed_drawn({}, nothing, {}, {}, ()),
                         f.Listed([], [], [], {'state': 'not compared',
                                               'why': 'one commit'}))

    def test_the_list_from_the_run(self):
        """listed_from_db: none before the notes (unless during), drawn
        from the rows after them; refused where step 2 compared and holds
        no aliases or no check; the check's left-out rows not listed."""
        import filter_lc_collate_changes as f
        db = self.compared(cm=self.check(listed=['sv_SE'], unsettled=['zz'],
                                         anyway=['th_TH']))
        got = f.listed_from_db(db)
        self.assertEqual((got.names, got.not_compared),
                         (['ab_CD', 'sv_SE', 'swedish', 'th_TH', 'thai',
                           'zz'], ['ab_CD', 'zz']))
        db = self.compared(notes=False)
        self.assertIsNone(f.listed_from_db(db))
        self.assertEqual(f.listed_from_db(db, during=True).names,
                         ['ab_CD', 'th_TH', 'thai'])
        db = self.made()
        write_rules(db, {'a': rule('both')})
        rs.write_charmaps(db, self.check())
        rs.write_rules_notes(db, [])
        self.refused(lambda: f.listed_from_db(db),
                     'step 2 compared, and holds no aliases')
        db = self.compared(cm=False)
        self.refused(lambda: f.listed_from_db(db),
                     'step 2 compared, and holds no character set check')
        db = self.made(nothing='commit')
        rs.write_rules_notes(db, None)
        self.assertEqual(f.listed_from_db(db).record['state'],
                         'not compared')

    def test_the_names_not_ascii_drawn_with_the_list(self):
        """rules_from_db draws step2.rules' names not ASCII with the list
        (listed_from_db): an alias not ASCII of a file the check lists,
        left out of the list, said under it; none where the list holds
        none; and rules_drawn refuses notes with no such names given."""
        import filter_lc_collate_changes as f
        al = ({'b\u00f8k': 'sv_SE.ISO-8859-1'},
              {'b\u00f8k': 'sv_SE.ISO-8859-1'})
        db = self.compared(cm=self.check(listed=['sv_SE']), aliases=al)
        self.assertEqual(f.listed_from_db(db).not_ascii, ['b\u00f8k'])
        self.assertEqual(f.rules_from_db(db).record['not_ascii'],
                         [ascii('b\u00f8k')])
        self.assertEqual(f.rules_from_db(self.compared()).record['not_ascii'],
                         [])
        facts = f.RulesFacts('o', 'n', 'tag', 'tag', False, None, None)
        with self.assertRaisesRegex(ValueError, 'the names not ASCII None'):
            f.rules_drawn({'a': rule('both')}, rs.RulesNotes([]),
                          facts, {}, None)

    def test_the_summary_lines(self):
        """summary_lines: the names compared, those apart under their
        line, C as C.UTF-8 with its lines, the count and the file; none,
        by the order check's word."""
        import filter_lc_collate_changes as f
        run = SimpleNamespace(nothing_compared='none', old_class='tag',
                              new_class='build')
        ls = f.Listed(['C', 'aa', 'bb'], ['bb'], [],
                      {'state': 'reported', 'compared': ['C', 'aa'],
                       'not_compared': ['bb']})
        got = f.summary_lines(ls, run, '/o/l.txt')
        self.assertEqual(got[:2], ['     C.UTF-8', '     aa'])
        self.assertEqual(got[2:4], list(f.SUMMARY_APART))
        self.assertEqual(got[4:6], ['     bb',
                                    '   (3 name(s); full list: /o/l.txt)'])
        self.assertEqual(got[6:], list(f.SUMMARY_LOCALES + f.SUMMARY_C))
        ls = ls._replace(names=['aa'], not_compared=[],
                         record={'state': 'reported', 'compared': ['aa'],
                                 'not_compared': []})
        self.assertEqual(f.summary_lines(ls, run, 'l')[1:2],
                         ['   (1 name(s); full list: l)'])
        self.assertEqual(len(f.summary_lines(ls, run, 'l')), 2 + len(
            f.SUMMARY_LOCALES))
        empty = f.Listed([], [], [], {'state': 'reported', 'compared': [],
                                      'not_compared': []})
        self.assertEqual(f.summary_lines(empty, run, 'l')[0],
                         '     none -- of what step 2 compared, nothing '
                         'differs; step 2, above,')
        for word in ('commit', 'tree'):
            with self.subTest(word=word):
                self.assertEqual(f.summary_lines(
                    empty, run._replace(nothing_compared=word)
                    if hasattr(run, '_replace') else SimpleNamespace(
                        nothing_compared=word, old_class='tag',
                        new_class='build'), 'l')[0],
                    '     none -- nothing was compared: the two sides are '
                    'one commit or one')

    def test_the_summary_from_the_run(self):
        """summary_from_db and glibc_locale_data's step2-list: the lines of
        the run's list; refused where step 2 did not get to the end of it,
        or with arguments other than the database and the list file."""
        import contextlib
        import io
        import filter_lc_collate_changes as f
        import glibc_locale_data as g
        db = self.compared()
        # The list file's path as given, a folder not UTF-8 included:
        # written as its bytes.
        odd = os.fsdecode(b'/caf\xe9/l')
        lines = f.summary_from_db(db, odd)
        buf = io.BytesIO()
        out = io.TextIOWrapper(buf, encoding='utf-8')
        with contextlib.redirect_stdout(out):
            self.assertEqual(g._main(['step2-list', db, odd]), 0)
        out.flush()
        # A Ctrl-C under it ends it as it ends the shell lines it
        # replaced: no handler of Python's left.
        import signal
        self.assertIs(signal.getsignal(signal.SIGINT), signal.SIG_DFL)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        self.assertEqual(buf.getvalue(), ''.join(x + '\n' for x in lines)
                         .encode('utf-8', 'surrogateescape'))
        self.assertIn(b'full list: /caf\xe9/l)', buf.getvalue())
        db = self.compared(notes=False)
        self.refused(lambda: f.summary_from_db(db, '/l'),
                     'step 2 did not get to the end of its list')
        for argv, message in (
                (['step2-list', db, '/l'],
                 "cannot draw step 2's list from the run's database: .*did "
                 'not get to the end of its list'),
                (['step2-list', db], 'usage: glibc_locale_data.py '
                 'step2-list <run database> <list file>')):
            with self.subTest(argv=argv):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), \
                        self.assertRaises(SystemExit) as cm:
                    g._main(argv)
                self.assertEqual(cm.exception.code, 2)
                self.assertRegex(' '.join(err.getvalue().split()), message)

    def test_what_is_gone_from_the_run(self):
        """removed_from_db and glibc_locale_data's step2-removed: each
        file only the old side has, C as C.UTF-8, one renamed with its new
        name, the count and the list file, or none; refused where step 2
        did not get to its notes, or with arguments other than the
        database and the list file."""
        import contextlib
        import io
        import filter_lc_collate_changes as f
        import glibc_locale_data as g
        gone = lambda to=None: rule('old', 'not compared', renamed_to=to)
        db = self.compared(rules={
            'C': gone(), 'aa_ER@saaho': gone('ssy_ER'),
            'en_US@ampm': gone(), 'sv_SE': rule('both')},
            classes=('tag', 'build'))
        odd = os.fsdecode(b'/caf\xe9/l')
        lines = ['     Between the sides, gone at glibc-2.34:',
                 '       C.UTF-8 (deleted)',
                 '       aa_ER@saaho (renamed to ssy_ER)',
                 '       en_US@ampm (deleted)',
                 f'   (3 name(s); full list: {odd})']
        self.assertEqual(f.removed_from_db(db, odd), lines)
        buf = io.BytesIO()
        out = io.TextIOWrapper(buf, encoding='utf-8')
        import signal
        self.addCleanup(signal.signal, signal.SIGINT,
                        signal.default_int_handler)
        with contextlib.redirect_stdout(out):
            self.assertEqual(g._main(['step2-removed', db, odd]), 0)
        out.flush()
        self.assertIs(signal.getsignal(signal.SIGINT), signal.SIG_DFL)
        self.assertEqual(buf.getvalue(), ''.join(x + '\n' for x in lines)
                         .encode('utf-8', 'surrogateescape'))
        self.assertEqual(f.removed_from_db(self.compared(), '/l'), [
            '     Between the tags: none -- no locale file at glibc-2.28',
            '     is gone at glibc-2.34'])
        db = self.made(nothing='commit')
        rs.write_rules_notes(db, None)
        self.assertEqual(f.removed_from_db(db, '/l')[0].split(' -- ')[0],
                         '     Between the tags: none')
        db = self.compared(notes=False)
        self.refused(lambda: f.removed_from_db(db, '/l'),
                     'step 2 did not get to the end of its rules')
        for argv, message in (
                (['step2-removed', db, '/l'],
                 "cannot draw what step 2 found gone from the run's "
                 'database: .*did not get to the end of its rules'),
                (['step2-removed', db], 'usage: glibc_locale_data.py '
                 'step2-removed <run database> <list file>')):
            with self.subTest(argv=argv):
                err = io.StringIO()
                with contextlib.redirect_stderr(err), \
                        self.assertRaises(SystemExit) as cm:
                    g._main(argv)
                self.assertEqual(cm.exception.code, 2)
                self.assertRegex(' '.join(err.getvalue().split()), message)

    def test_the_list_files_path_under_a_latin_1_locale(self):
        """Python decodes an argument with the locale's encoding: under
        en_US.ISO-8859-1 the folder caf\\xc3\\xa9 arrives as
        two characters, and is printed as the two bytes it was given, by
        step2-list and by step2-removed."""
        import contextlib
        import io
        import signal
        import glibc_locale_data as g
        self.addCleanup(signal.signal, signal.SIGINT,
                        signal.default_int_handler)
        db = self.compared(rules={'en_US@ampm': rule('old', 'not compared'),
                                  'th_TH': rule('both', 'differs',
                                                chars=[65])})
        given = b'/caf\xc3\xa9/l'
        for command in ('step2-list', 'step2-removed'):
            with self.subTest(command=command):
                buf = io.BytesIO()
                out = io.TextIOWrapper(buf, encoding='latin-1')
                with contextlib.redirect_stdout(out), mock.patch.object(
                        os, 'fsencode', lambda s: s.encode('latin-1')):
                    self.assertEqual(g._main(
                        [command, db, given.decode('latin-1')]), 0)
                out.flush()
                self.assertIn(b'full list: ' + given + b')', buf.getvalue())

    def test_the_rules_by_name_from_the_run(self):
        """by_name_from_db: none before the notes, or, where step 2
        compared nothing, before its check; refused where it compared and
        holds no check, or, on two machines, no machine row, no record of
        the names not traced or no aliases; each measured name's rules
        drawn, an untraced one not compared; and not_beside's three
        answers."""
        import filter_lc_collate_changes as f
        self.assertIsNone(f.by_name_from_db(self.compared(notes=False)))
        db = self.made(nothing='commit')
        rs.write_rules_notes(db, None)
        self.assertIsNone(f.by_name_from_db(db))
        db = self.compared(cm=False)
        self.refused(lambda: f.by_name_from_db(db),
                     'step 2 compared, and holds no character set check')
        tags = f.by_name_from_db(self.compared())
        self.assertEqual(tags, {
            'compared': 'tags', 'names': ['glibc-2.28', 'glibc-2.34'],
            'machines': False, 'nothing': None, 'what': None,
            'charmaps': {'state': 'compared', 'why': None},
            'locales': None})
        self.assertEqual(f.not_beside(tags), "step 2 compared the tags "
                         "glibc-2.28 and glibc-2.34, not the machines' own "
                         "locale sources")
        # A commit given as a side is a ref of the clone: the route is the
        # tags' (glibc_locale_data.class_route), as step 2 said it.
        self.assertEqual(f.by_name_from_db(self.compared(
            classes=('commit', 'tag')))['compared'], 'tags')
        m = dict(machines=(b'/a', b'/b'), classes=('build', 'build'),
                 old=B8, new=B9)
        db = self.compared(**m)
        self.refused(lambda: f.by_name_from_db(db),
                     f'no machine row of {B8}')
        rows = {B8: (1, 1, None), B9: (1, 1, None)}
        rs.write_machines(db, rows)
        for kind in ('machine_not_checked', 'code_not_compared'):
            rs.write_warning(db, 1, kind, {})
        self.refused(lambda: f.by_name_from_db(db),
                     'holds no record of the names it could not trace')
        measured_stored(db, (['C', 'sv_SE.utf8', 'swedish', 'mine'],
                             ['th_TH.utf8', 'thai']),
                        ({'mine': 'its encoding was not measured'}, {}))
        got = f.by_name_from_db(db)
        self.assertEqual(got['locales'], {
            'C': [None, 'built in', 'built into glibc, no locale file', '-',
                  None],
            'mine': ['mine', 'not compared', 'no locale file of that name',
                     'not compared', 'mine'],
            'sv_SE.utf8': ['sv_SE', 'same', '', '-', 'sv_SE'],
            'swedish': ['swedish', 'same', '', '-', 'sv_SE'],
            'th_TH.utf8': ['th_TH', 'differs', '', '-', 'th_TH'],
            'thai': ['thai', 'differs', '', '-', 'th_TH']})
        self.assertIsNone(f.not_beside(got))
        db = self.made(**m)
        rs.write_machines(db, rows)
        write_rules(db, {'a': rule('both')})
        rs.write_charmaps(db, self.check())
        rs.write_rules_notes(db, None)
        measured_stored(db, (['a'], ['a']), ({}, {}))
        self.refused(lambda: f.by_name_from_db(db), 'holds no aliases')
        self.assertEqual(f.not_beside(dict(tags, nothing='commit',
                                           what='one commit')),
                         'step 2 compared nothing, one commit')

    def test_report_data_says_what_it_could_not_draw(self):
        """report_data's two drawings of step 2's list and rules by name:
        a database whose rows do not hold together is a ReportError
        naming which; none drawn, 'not reported'."""
        a = SimpleNamespace(out_dir=self.d, pair='p')
        db = os.path.join(self.d, 'run.p.sqlite')
        rs.create(db)
        rs.write_run(db, 'o', 'n', os.fsencode(self.d))
        rs.write_order(db, 'forward', 'none', 'tag', 'tag')
        self.assertEqual(rd.listed_drawn(a)['state'], 'not reported')
        self.assertIsNone(rd.by_name_drawn(a))
        write_rules(db, {'a': rule('both')})
        rs.write_charmaps(db, self.check())
        rs.write_rules_notes(db, [])
        with self.assertRaisesRegex(rd.ReportError, "step 2's list: .*holds "
                                    'no aliases'):
            rd.listed_drawn(a)
        os.remove(db)
        rs.create(db)
        rs.write_run(db, 'o', 'n', os.fsencode(self.d), (b'/a', b'/b'))
        rs.write_order(db, 'forward', 'none', 'build', 'build')
        rs.write_aliases(db, self.AL)
        write_rules(db, {'a': rule('both')})
        rs.write_charmaps(db, self.check())
        rs.write_rules_notes(db, None)
        with self.assertRaisesRegex(rd.ReportError, "step 2's rules by "
                                    'name: .*no machine row of o'):
            rd.by_name_drawn(a)


class StepTwosCharmapsStored(unittest.TestCase):
    """run_store's tables of step 2's character set check (charmap_check,
    charmap_pair, charmap_build, charmap_unsearched), and what draws them
    (node_charmaps.charmap_facts, charmap_drawn;
    filter_lc_collate_changes.charmap_check, charmaps_drawn,
    no_charmaps_drawn, charmaps_from_db), on what no audit.sh run of the
    suite reaches: each refusal of the writer and of the tables, with its
    message; the drawing's refusals; and what is drawn back, the same as
    what was computed."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step2_charmaps_')
        self.addCleanup(shutil.rmtree, self.d, True)

    def made(self, machines=None, classes=('tag', 'tag'),
             old='glibc-2.28', new='glibc-2.34'):
        db = os.path.join(self.d, f'run.{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        rs.write_run(db, old, new, os.fsencode(self.d), machines)
        rs.write_order(db, 'forward', 'none', *classes)
        return db

    def refused(self, call, message, error=rs.StoreError):
        with self.assertRaisesRegex(error, message):
            call()

    @staticmethod
    def report(**over):
        """A check that compared: UTF-8 changed and compared, GB18030
        changed and not; a build listed, one listed anyway of each kind,
        one not settled, one a distro can build, a charmap unsearched, an
        entry not compared; the transliterations: 5 elements of 2 builds,
        one listed, one not compared, one left to the list of each
        kind."""
        import collation_keys as ck
        P, Q = ('UTF-8', 'UTF-8'), ('GB18030', 'GB18030')
        t = ck.Translit
        fields = dict(
            not_run=None, builds=3, charmaps=['GB18030', 'UTF-8'],
            changed=[P, Q], sizes={P: (4, 2, 1), Q: None},
            found=[ck.Found('sv_SE', 'sv_SE.UTF-8', P, {65, 66}, ['sv_SE'],
                            None),
                   ck.Found('C', 'C.GB18030', Q, set(), [], 'bad gb'),
                   ck.Found('de_DE', None, P, {67}, ['de_DE'], None)],
            skipped=[ck.Found('or_IN', 'or_IN', P, {65}, ['or_IN'], None),
                     ck.Found('hi_IN', 'hi_IN', Q, set(), [], 'bad gb')],
            not_compared=['zz.UTF-8'], unsearched=['GB18030'],
            translit=ck.TranslitReport(5, 2, 0, [
                t('fi_FI', 'fi_FI.UTF-8', P, 3, {699}, ['fi_FI'], None),
                t('ee_XX', 'ee_XX.UTF-8', P, 0, set(), [], 'w')], 4),
            translit_skipped=[
                t('aa', 'aa.UTF-8', P, 2, {65}, ['aa'], None),
                t('bb', 'bb.UTF-8', P, 0, set(), [], 'v')])
        fields.update(over)
        return ck.Report(**fields)

    def facts(self, **over):
        import node_charmaps as nc
        return nc.charmap_facts(self.report(**over), nc.STEP2_WORDS,
                                't1', 't2')

    def test_what_is_drawn_back(self):
        """Stored and read back, the facts draw what they draw unstored,
        on every state the check reaches and each line of the
        transliterations."""
        import collation_keys as ck
        import node_charmaps as nc
        t = ck.Translit
        P = ('UTF-8', 'UTF-8')
        a = t('aa', 'aa.UTF-8', P, 2, {65}, ['aa'], None)
        u = t('bb', 'bb.UTF-8', P, 0, set(), [], 'w')
        for over in ({}, {'translit': None},
                     {'translit': ck.TranslitReport(0, 0, 1, [], 0)},
                     {'translit': ck.TranslitReport(0, 0, 0, [], 0),
                      'translit_skipped': []},
                     {'translit': ck.TranslitReport(0, 0, 0, [], 0),
                      'translit_skipped': [a]},
                     {'translit': ck.TranslitReport(0, 0, 0, [u], 0)},
                     {'not_run': 'a charmap is missing'},
                     {'builds': 0}):
            with self.subTest(over=sorted(over)):
                cm = self.facts(**over)
                db = self.made()
                rs.write_charmaps(db, cm)
                got = rs.charmaps(db)
                self.assertEqual(got, cm)
                self.assertEqual(
                    nc.charmap_drawn(got, nc.STEP2_WORDS, 't1', 't2'),
                    nc.charmap_drawn(cm, nc.STEP2_WORDS, 't1', 't2'))
        self.assertIsNone(rs.charmaps(self.made()))

    def test_a_reason_names_a_build_by_its_commit_until_drawn(self):
        """Kept as the check gives it, a build by its commit, which step 2
        wraps as it does today and its stream names; drawn for the report
        by the build's name, in every reason (the check's, each build's)."""
        import filter_lc_collate_changes as f
        sha, name = 'a' * 40, 'glibc-2.34-100.el9'
        cm = self.facts(found=[], skipped=[], unsearched=[], translit=None,
                        translit_skipped=[], not_run=f'no SUPPORTED at {sha}')
        self.assertEqual(cm.check['why'], f'no SUPPORTED at {sha}')
        self.assertEqual(f.charmap_check('not run', sha).check['why'], sha)
        cm = self.facts()
        cm.builds['unsettled'][0]['why'] = f'bad at {sha}'
        cm.builds['translit skipped'][1]['why'] = f'w {sha}'
        got = f.named_facts(cm, {sha: name})
        self.assertEqual(got.builds['unsettled'][0]['why'],
                         f'bad at {name}')
        self.assertEqual(got.builds['translit skipped'][1]['why'],
                         f'w {name}')
        self.assertEqual(cm.builds['unsettled'][0]['why'], f'bad at {sha}')

    def good(self):
        return self.facts()

    def test_why_a_charmap_was_not_searched_is_its_builds(self):
        """The one reason of the builds of its pair, listed or left out;
        refused where they give none or two."""
        import node_charmaps as nc
        draw = lambda cm: nc.charmap_drawn(cm, nc.STEP2_WORDS, 'a', 'b')[0]
        self.assertEqual(draw(self.good())['unsearched'],
                         [{'charmap': 'GB18030', 'why': 'bad gb'}])
        two = self.good()
        two.builds['anyway'][1]['why'] = 'another'
        for cm, message in (
                (two, r"GB18030 was not searched, .*\['another', 'bad gb'\]"),
                (self.good()._replace(unsearched=['UTF-8']),
                 r"UTF-8 was not searched, .*\['None'\]"),
                (self.good()._replace(unsearched=['KOI8-R']),
                 r'KOI8-R was not searched, .*\[\]')):
            with self.subTest(message=message):
                self.refused(lambda: draw(cm), message, ValueError)

    def test_the_charmaps_unsearched_in_their_order(self):
        """Read back as step 2 found them, not by name."""
        db = self.made()
        two = ['KOI8-R', 'BIG5']
        rs.write_charmaps(db, self.good()._replace(unsearched=two))
        self.assertEqual(rs.charmaps(db).unsearched, two)

    def test_the_writer_refuses(self):
        db = self.made()
        G = self.good

        def check(**k):
            cm = G()
            cm.check.update(k)
            return cm

        def build(part, i=0, **k):
            cm = G()
            cm.builds[part][i].update(k)
            return cm

        def not_run(**k):
            cm = self.facts(not_run='w')
            cm.check.update(k)
            return cm

        def nothing(**k):
            import filter_lc_collate_changes as f
            cm = f.charmap_check('nothing')
            cm.check.update(k)
            return cm
        cases = [
            ('x', 'is not the character set check'),
            (G()._replace(check={'state': 'nothing'}), 'the check'),
            (check(state='maybe'), "the check 'maybe' is none of"),
            (check(why=''), 'why .* is not a name'),
            (check(builds=0), 'builds 0'),
            (check(builds='1'), "builds '1'"),
            (check(charmaps=[''], ), 'charmaps .* is not a name'),
            (check(not_compared='x'), "entries not compared 'x' is not "
                                      "a list"),
            (check(translit='both'), "transliterations 'both' is none of"),
            (check(elements=-1), 'elements -1'),
            (check(unmoved=0), 'unmoved 0'),
            (check(elements=0), 'elements 0'),
            (check(why='w'), 'the check'),
            (check(translit=None), 'the check'),
            (check(state='not run'), 'the check'),
            (check(state='nothing', builds=None, charmaps=None,
                   not_compared=None, translit=None, elements=None,
                   translit_builds=None, changed=None),
             'with pairs, builds or charmaps unsearched'),
            (check(translit_builds=None), 'the check'),
            (check(unmoved=1), 'the check'),
            (check(translit='no change'), 'the check'),
            (G()._replace(pairs='x'), "pairs 'x'"),
            (G()._replace(pairs=[('a', 'b')]), 'pair '),
            (G()._replace(pairs=[('', 'b', 1, 1, 1)]), 'pair old'),
            (G()._replace(pairs=[('a', '', 1, 1, 1)]), 'pair new'),
            (G()._replace(pairs=[('a', 'b', 1, None, 1)]), 'pair '),
            (G()._replace(pairs=[('a', 'b', 1, 1, -1)]), 'pair '),
            (G()._replace(pairs=[('a', 'b', 1, 1, 1), ('a', 'b', 1, 1, 1)]),
             'twice'),
            (G()._replace(builds={}), 'builds'),
            (G()._replace(builds=dict(G().builds, listed='x')),
             "listed 'x'"),
            (G()._replace(builds=dict(G().builds, listed=['x'])),
             'is not a build'),
            (G()._replace(builds=dict(G().builds, listed=[{'entry': 'e'}])),
             'is not a build'),
            (not_run(builds=1), r'^the check \{'),
            (not_run(translit='compared'), r'^the check \{'),
            (nothing(why='w'), r'^the check \{'),
            (nothing(not_compared=[]), r'^the check \{'),
            (check(why='w'), r'^the check \{'),
            (self.facts(not_run='w')._replace(unsearched=['a']),
             'with pairs, builds or charmaps unsearched'),
            (self.facts(not_run='w')._replace(builds=dict(
                G().builds, **{p: [] for p in G().builds
                               if p != 'listed'})),
             'with pairs, builds or charmaps unsearched'),
            (build('listed', entry=''), 'entry .* is not a name'),
            (build('listed', source=''), 'source .* is not a name'),
            (build('listed', old=''), 'old .* is not a name'),
            (build('listed', new=''), 'new .* is not a name'),
            (build('unsettled', why=''), 'why .* is not a name'),
            (build('anyway', count=-1), 'count -1'),
            (build('listed', codepoints=[-1]), 'code points'),
            (build('listed', via=['']), 'via .* is not a name'),
            (build('listed', why='w'), 'listed: '),
            (build('listed', count=1), 'listed: '),
            (build('listed', entry=None), 'listed: '),
            (build('distro', entry='x'), 'distro: '),
            (build('distro', via=None), 'distro: '),
            (build('unsettled', via=['x']), 'unsettled: '),
            (build('anyway', why='w'), 'anyway: '),
            (build('anyway', via=None), 'anyway: '),
            (build('anyway', codepoints=[1]), 'anyway: '),
            (build('translit listed', count=None), 'translit listed: '),
            (build('translit listed', entry=None), 'translit listed: '),
            (build('translit unsettled', count=1), 'translit unsettled: '),
            (build('translit skipped', via=['x']), 'translit skipped: '),
            (build('translit skipped', why='w'), 'translit skipped: '),
            (G()._replace(unsearched='x'), "unsearched 'x'"),
            (G()._replace(unsearched=[('a', 'w')]), 'unsearched charmap'),
            (G()._replace(unsearched=['']), 'unsearched charmap'),
            (self.facts(not_run='w')._replace(pairs=[('a', 'b', 1, 1, 1)]),
             'with pairs, builds or charmaps unsearched'),
            (check(translit='no change', elements=None,
                   translit_builds=None, changed=None),
             "transliterations 'no change', with builds")]
        for cm, message in cases:
            with self.subTest(message=message):
                self.refused(lambda: rs.write_charmaps(db, cm), message)
        self.assertIsNone(rs.charmaps(db))
        rs.write_charmaps(db, G())
        self.refused(lambda: rs.write_charmaps(db, G()),
                     "cannot write step 2's character set check")

    def test_the_tables_refuse(self):
        """A row the writer would refuse, put in by hand: each CHECK, a row
        each refuses alone."""
        import sqlite3
        check = ('INSERT INTO charmap_check (id, state, why, builds, '
                 'charmaps, not_compared, translit, elements, '
                 'translit_builds, changed, unmoved) VALUES '
                 '(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)')
        pair = ('INSERT INTO charmap_pair (pos, old, new, added, removed, '
                'other) VALUES (?, ?, ?, ?, ?, ?)')
        build = ('INSERT INTO charmap_build (part, pos, entry, source, old, '
                 'new, codepoints, via, count, why) VALUES '
                 '(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)')
        unsearched = ('INSERT INTO charmap_unsearched (pos, charmap) '
                      'VALUES (?, ?)')
        C = (1, 'compared', None, 1, '[]', '[]', 'compared', 1, 1, 0, None)
        C0 = (1, 'compared', None, 1, '[]', '[]', 'no change', None, None,
              None, None)
        N = (1, 'not run', 'w', None, None, '[]', None, None, None, None,
             None)
        L = ('listed', 0, 'e', 's', 'o', 'n', '[1]', '["v"]', None, None)

        def at(row, i, v):
            return row[:i] + (v,) + row[i + 1:]
        for sql, row in (
                (check, at(C, 0, 2)),
                (check, at(N, 1, 'x')),
                (check, at(N, 2, '')),
                (check, at(C, 3, 0)),
                (check, at(C, 4, 'x')),
                (check, at(N, 5, 'x')),
                (check, at(C0, 6, 'x')),
                (check, at(C, 7, 0)),
                (check, at(C, 8, -1)),
                (check, at(C, 9, -1)),
                (check, at(at(at(at(C, 7, None), 8, None), 9, None), 10, 0)),
                (check, at(C, 2, 'w')),
                (check, at(N, 3, 1)),
                (check, (1, 'nothing', None, None, None, '[]', None, None,
                         None, None, None)),
                (check, at(C, 8, None)),
                (check, at(C, 10, 1)),
                (check, at(at(at(at(C, 6, 'no change'), 8, None), 9, None),
                           7, None)[:10] + (1,)),
                (pair, (-1, 'a', 'b', 1, 1, 1)),
                (pair, (0, '', 'b', 1, 1, 1)),
                (pair, (0, 'a', '', 1, 1, 1)),
                (pair, (0, 'a', 'b', -1, 1, 1)),
                (pair, (0, 'a', 'b', 1, -1, 1)),
                (pair, (0, 'a', 'b', 1, 1, -1)),
                (pair, (0, 'a', 'b', 1, None, None)),
                (build, at(L, 0, 'x')),
                (build, at(L, 1, -1)),
                (build, at(L, 2, '')),
                (build, at(L, 3, '')),
                (build, at(L, 4, '')),
                (build, at(L, 5, '')),
                (build, at(L, 6, 'x')),
                (build, at(L, 7, 'x')),
                (build, at(at(L, 0, 'anyway'), 8, -1)[:6]
                 + (None, '["v"]', -1, None)),
                (build, at(at(L, 0, 'unsettled'), 9, '')[:6]
                 + (None, None, None, '')),
                (build, at(L, 7, None)),
                (build, at(L, 8, 1)),
                (build, ('translit listed', 0, 'e', 's', 'o', 'n', '[1]',
                         '["v"]', None, None)),
                (build, ('unsettled', 0, 'e', 's', 'o', 'n', None, '["v"]',
                         None, 'w')),
                (build, ('anyway', 0, 'e', 's', 'o', 'n', None, None, None,
                         None)),
                (build, ('anyway', 0, 'e', 's', 'o', 'n', None, None, 1,
                         None)),
                (build, ('translit skipped', 0, 'e', 's', 'o', 'n', None,
                         '["v"]', 1, None)),
                (build, at(L, 2, None)),
                (build, at(at(L, 0, 'distro'), 2, 'e')),
                (unsearched, (-1, 'a')),
                (unsearched, (0, ''))):
            with self.subTest(row=row):
                db = self.made()
                c = sqlite3.connect(db, isolation_level=None)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql, row)
                finally:
                    c.close()
        db = self.made()
        c = sqlite3.connect(db, isolation_level=None)
        try:
            c.execute(pair, (0, 'a', 'b', 1, 1, 1))
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(pair, (1, 'a', 'b', 1, 1, 1))
            c.execute(build, L)
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute(build, L)
            c.execute('DELETE FROM charmap_build')
            c.execute(check, C)
            c.execute(build, L)
            c.execute(unsearched, (0, 'a'))
        finally:
            c.close()

    def test_the_reader_refuses(self):
        """No database: refused, never read as a run with no check."""
        self.refused(lambda: rs.charmaps(
            os.path.join(self.d, 'none.sqlite')), 'is not there')

    def test_the_drawing_refuses(self):
        import filter_lc_collate_changes as f
        import node_charmaps as nc
        facts = lambda nothing=None, machine=False: f.RulesFacts(
            'glibc-2.28', 'glibc-2.34', 'build' if machine else 'tag',
            'build' if machine else 'tag', machine, nothing,
            nothing and 'why')
        nothing = f.charmap_check('nothing')
        for call, message in (
                (lambda: f.charmaps_drawn(nothing, facts(), [], 'a', 'b'),
                 "'nothing', and step 2 compared something"),
                (lambda: f.charmaps_drawn(self.good(), facts('commit'), [],
                                          'a', 'b'),
                 "'compared', and step 2 compared nothing"),
                (lambda: nc.charmap_drawn(nothing, nc.STEP2_WORDS, 'a', 'b'),
                 "'nothing', which charmap_drawn does not draw")):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    call()

    def test_what_nothing_compared_draws(self):
        """One commit, one tree, and one source tree of two machines'
        files one of which holds no charmaps: not read, each file's
        reason once, the old one first, from the machines' rows."""
        import filter_lc_collate_changes as f
        nothing = f.charmap_check('nothing')
        facts = lambda n, machine=False: f.RulesFacts(
            'a', 'b', 'build' if machine else 'tag',
            'build' if machine else 'tag', machine, n, 'the why')
        self.assertEqual(f.charmaps_drawn(nothing, facts('commit'), [], 'a',
                                          'b'),
                         ({'state': 'one commit', 'text': {
                             'line': 'Character sets and transliterations: '
                                     'not compared, the why.'}},
                          {'state': 'one commit'}))
        self.assertEqual(f.charmaps_drawn(nothing, facts('tree'), [], 'a',
                                          'b')[1], {'state': 'one tree'})
        self.assertEqual(f.charmaps_drawn(nothing, facts('commit', True),
                                          [('a', 'w')], 'a', 'b')[1],
                         {'state': 'one commit'})
        self.assertEqual(f.charmaps_drawn(nothing, facts('tree'),
                                          [('a', 'w')], 'a', 'b')[1],
                         {'state': 'one tree'})
        self.assertEqual(f.charmaps_drawn(nothing, facts('tree', True), [],
                                          'a', 'b')[1], {'state': 'one tree'})
        cs, tr = f.charmaps_drawn(nothing, facts('tree', True),
                                  [('a', 'w'), ('b', 'v')], 'a', 'b')
        whys = ['The file of the machine that runs a holds none, because w.',
                'The file of the machine that runs b holds none, because v.']
        self.assertEqual(cs, {'state': 'not read', 'why': whys,
                              'text': {'line': f.NOT_READ_LINE}})
        self.assertEqual(tr, {'state': 'not read', 'why': whys})

    def test_the_machines_rows_and_the_commits(self):
        """no_charmaps_drawn reads the machines' rows only for one source
        tree of two machines' files, refuses a side with no row, names a
        machine once; charmaps_from_db names a build by its commit only
        when asked, and refuses a build with no commit."""
        import filter_lc_collate_changes as f
        b1, b2 = 'glibc-2.28-1.el8', 'glibc-2.34-1.el9'
        db = self.made(machines=(b'x', b'y'), classes=('build', 'build'),
                       old=b1, new=b2)
        facts = f.RulesFacts(b1, b2, 'build', 'build', True, 'tree', 'w')
        self.assertEqual(f.no_charmaps_drawn(db, facts._replace(
            nothing='commit')), [])
        self.refused(lambda: f.no_charmaps_drawn(db, facts),
                     f'no machine row of {b1}')
        rs.write_builds(db, [(b1, 'a' * 40)])
        rs.write_rules_notes(db, None)
        rs.write_charmaps(db, self.good())
        self.refused(lambda: f.charmaps_from_db(db, commits=True),
                     f'no commit of the build {b2}')
        rs.write_builds(db, [(b2, 'b' * 40)])
        named = f.charmaps_from_db(db)[0]['text']['head']
        commits = f.charmaps_from_db(db, commits=True)[0]['text']['head']
        self.assertIn(f'between {b1} and {b2}', named)
        self.assertIn(f"between {'a' * 40} and {'b' * 40}", commits)

    def test_a_reason_is_drawn_by_the_builds_name(self):
        """report_data's drawing (no COMMITS) names a build in a reason by
        the table build; step 2's keeps the commit."""
        import filter_lc_collate_changes as f
        b1, b2 = 'glibc-2.28-1.el8', 'glibc-2.34-1.el9'
        db = self.made(classes=('build', 'build'), old=b1, new=b2)
        rs.write_builds(db, [(b1, 'a' * 40), (b2, 'b' * 40)])
        rs.write_rules_notes(db, [])
        rs.write_charmaps(db, f.charmap_check(
            'not run', f"no SUPPORTED at {'b' * 40}"))
        self.assertEqual(f.charmaps_from_db(db)[0]['why'],
                         f'no SUPPORTED at {b2}')
        self.assertEqual(f.charmaps_from_db(db, commits=True)[0]['why'],
                         f"no SUPPORTED at {'b' * 40}")

    def test_the_machines_without_charmaps(self):
        """Each machine of the two sides with no charmaps, once, with its
        row's reason; one that holds charmaps names none."""
        import filter_lc_collate_changes as f
        b1, b2 = 'glibc-2.28-1.el8', 'glibc-2.34-1.el9'
        row = lambda cm: (1, cm, None if cm else 'why')
        for machines, old, new, want in (
                ({b1: row(None)}, b1, b1, [(b1, 'why')]),
                ({b1: row(3), b2: row(None)}, b1, b2, [(b2, 'why')]),
                ({b1: row(3), b2: row(4)}, b1, b2, [])):
            with self.subTest(want=want):
                db = self.made(machines=(b'x', b'y'),
                               classes=('build', 'build'), old=old, new=new)
                rs.write_machines(db, machines)
                self.assertEqual(f.no_charmaps_drawn(db, f.RulesFacts(
                    old, new, 'build', 'build', True, 'tree', 'w')), want)

    def test_a_check_not_run_for_a_machines_charmaps_keeps_no_reason(self):
        """Read back with the reason of the first machine whose file holds
        no charmaps, the old one first; refused where both hold them; a
        reason of another kind is kept as it is."""
        import filter_lc_collate_changes as f
        b1, b2 = 'glibc-2.28-1.el8', 'glibc-2.34-1.el9'
        said = lambda name, why: ('The file of the machine that runs '
                                  f'{name} holds no charmaps this reads, '
                                  f'because {why}')
        for old, new, kept, want in (
                ('w1', None, None, said(b1, 'w1')),
                (None, 'w2', None, said(b2, 'w2')),
                ('w1', 'w2', None, said(b1, 'w1')),
                ('w1', 'w2', 'other', 'other'),
                (None, None, 'other', 'other'),
                (None, None, None, 'did not run, and nothing says why')):
            with self.subTest(old=old, new=new, kept=kept):
                db = self.made(machines=(b'x', b'y'),
                               classes=('build', 'build'), old=b1, new=b2)
                rs.write_machines(db, {
                    n: (1, None if w else 3, w)
                    for n, w in ((b1, old), (b2, new))})
                rs.write_charmaps(db, f.reason_once(
                    db, f.rules_facts(db), f.charmap_check('not run', kept)))
                if (old, new, kept) == (None,) * 3:
                    self.refused(lambda: f.charmaps_from_db(db), want)
                    continue
                cs, tr = f.charmaps_from_db(db)
                self.assertEqual((cs['why'], tr['why']), (want, want))
                self.assertEqual(rs.charmaps(db).check['why'], kept)
                # The reason of the machine's row, given whole, is not kept.
                again = f.reason_once(db, f.rules_facts(db),
                                      f.charmap_check('not run', want))
                self.assertEqual(again.check['why'], kept)

    def test_a_tag_keeps_its_name_with_commits(self):
        import filter_lc_collate_changes as f
        db = self.made()
        rs.write_rules_notes(db, [])
        rs.write_charmaps(db, self.good())
        self.assertIn('between glibc-2.28 and glibc-2.34',
                      f.charmaps_from_db(db, commits=True)[0]['text']['head'])

    def test_report_data_refuses_rows_that_do_not_hold(self):
        """report_data draws the two parts with step 2's function, and
        refuses rows it refuses, naming the check."""
        import filter_lc_collate_changes as f
        from types import SimpleNamespace
        db = os.path.join(self.d, 'run.p.sqlite')
        rs.create(db)
        rs.write_run(db, 'glibc-2.28', 'glibc-2.34', os.fsencode(self.d))
        rs.write_order(db, 'forward', 'none', 'tag', 'tag')
        rs.write_rules_notes(db, [])
        rs.write_charmaps(db, f.charmap_check('nothing'))
        with self.assertRaisesRegex(rd.ReportError,
                                    "step 2's character set check: the "
                                    "character set check is 'nothing'"):
            rd.charmaps_drawn(SimpleNamespace(out_dir=self.d, pair='p'))

    def test_report_data_gives_the_keys_in_order(self):
        """Each object of the two parts with its keys in order, at every
        level (report_data._sorted)."""
        import json
        from types import SimpleNamespace
        db = os.path.join(self.d, 'run.p.sqlite')
        rs.create(db)
        rs.write_run(db, 'glibc-2.28', 'glibc-2.34', os.fsencode(self.d))
        rs.write_order(db, 'forward', 'none', 'tag', 'tag')
        rs.write_rules_notes(db, [])
        rs.write_charmaps(db, self.good())
        for part in rd.charmaps_drawn(SimpleNamespace(out_dir=self.d,
                                                      pair='p')):
            self.assertEqual(json.dumps(part), json.dumps(part,
                                                          sort_keys=True))

    def test_nothing_with_no_notes(self):
        import filter_lc_collate_changes as f
        db = self.made()
        rs.write_charmaps(db, f.charmap_check('nothing'))
        self.refused(lambda: f.charmaps_from_db(db),
                     "'nothing', and step 2 compared something",
                     ValueError)


class StepTwosRulesStored(unittest.TestCase):
    """run_store's tables of step 2's rules (rule, rules_notes), and what
    draws them (filter_lc_collate_changes.rules_drawn, rules_from_db,
    unread_drawn; glibc_locale_data.unshown), on what no audit.sh run of the
    suite reaches: each refusal of the writers and of the tables, with its
    message; the drawing's refusals; and the entries of a machine's sources
    not read, drawn from step 1's rows, an editor's backup quoted there and
    sorted by its own name."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix='step2_store_')
        self.addCleanup(shutil.rmtree, self.d, True)

    def made(self, machines=None, classes=('tag', 'tag'),
             old='glibc-2.28', new='glibc-2.34', nothing='none'):
        db = os.path.join(self.d, f'run.{len(os.listdir(self.d))}.sqlite')
        rs.create(db)
        rs.write_run(db, old, new, os.fsencode(self.d), machines)
        rs.write_order(db, 'forward', nothing, *classes)
        return db

    def refused(self, call, message, error=rs.StoreError):
        with self.assertRaisesRegex(error, message):
            call()

    def test_the_writers_refuse(self):
        db = self.made()
        R = rs.Rule
        for rules, message in (
                ({}, 'no rule to write'),
                ({'': R('both', 'same', None, [], False, None, None)},
                 'is not a name'),
                ({'a': R('here', 'same', None, [], False, None, None)},
                 "trees 'here' is none of"),
                ({'a': R('both', 'maybe', None, [], False, None, None)},
                 "state 'maybe' is none of"),
                ({'a': R('both', 'same', '', [], False, None, None)},
                 'why .* is not a name'),
                ({'a': R('both', 'same', None, [], 'yes', None, None)},
                 "^a: every rule 'yes'$"),
                ({'a': R('both', 'differs', None, [-1], False, None, None)},
                 'characters'),
                ({'a': R('both', 'same', 'w', [], False, None, None)},
                 'same with why'),
                ({'a': R('both', 'same', None, [1], False, None, None)},
                 'same with why'),
                ({'a': R('both', 'differs', 'w', [1], True, None, None)},
                 'differs with why'),
                ({'a': R('both', 'differs', None, None, True, None, None)},
                 'differs with why'),
                ({'a': R('both', 'not compared', None, None, False, None,
                         None)}, 'not compared with why'),
                ({'a': R('neither', 'not compared', 'w', None, True, None,
                         None)}, 'not compared with why'),
                ({'a': R('old', 'not compared', None, None, False, None,
                         None)}, 'and only the old side has a file of that'),
                ({'a': R('old', 'not compared', 'no file a on the old side',
                         None, False, None, None)},
                 'and only the old side has a file of that'),
                ({'a': R('new', 'same', None, [], False, None, None)},
                 'and only the new side has a file of that'),
                ({'a': R('new', 'not compared', 'no file a on the old side',
                         None, False, 'b', None)},
                 "renamed to 'b', and its file is in 'new'"),
                ({'a': R('both', 'not compared', 'w', None, False, None,
                         ['a'])}, 'spellings, and it is not compared'),
                ({'a': R('new', 'not compared', 'no file a on the old side',
                         None, False, None, [''])},
                 'spellings .* is not a name')):
            with self.subTest(message=message):
                self.refused(lambda: rs.write_rules(db, rules), message)
        self.assertEqual(rs.rules(db), ({}, None))
        for notes, message in (
                (([''],), 'unbuilt .* is not a name'),
                (('ab',), "unbuilt 'ab' is not a list")):
            with self.subTest(notes=notes):
                self.refused(lambda: rs.write_rules_notes(db, *notes),
                             message)
        rs.write_rules_notes(db, [])
        self.refused(lambda: rs.write_rules_notes(db, []),
                     "cannot write step 2's notes")
        rs.write_rules(db, {'a': R('both', 'same', None, [], False, None,
                                   None)})
        self.refused(lambda: rs.write_rules(db, {'a': R(
            'both', 'same', None, [], False, None, None)}),
            "cannot write step 2's rules")

    def test_the_tables_refuse(self):
        """A row the writers would refuse, put in by hand: each CHECK."""
        import sqlite3
        db = self.made()
        rule = ("INSERT INTO rule (name, trees, state, why, chars, every_rule, "
                "renamed_to, spellings) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
        notes = "INSERT INTO rules_notes (id, unbuilt) VALUES (?, ?)"
        for sql, row in (
                (rule, ('', 'both', 'same', None, '[]', 0, None, None)),
                (rule, ('a', 'x', 'same', None, '[]', 0, None, None)),
                (rule, ('a', 'both', 'x', None, '[]', 0, None, None)),
                (rule, ('a', 'both', 'same', '', '[]', 0, None, None)),
                (rule, ('a', 'both', 'differs', None, '1', 0, None, None)),
                (rule, ('a', 'both', 'same', None, '[]', 2, None, None)),
                (rule, ('a', 'both', 'differs', None, '[1]', 2, None, None)),
                (rule, ('a', 'old', 'not compared', '', None, 0, None,
                        None)),
                (rule, ('a', 'both', 'not compared', '', None, 0, None,
                        None)),
                (rule, ('a', 'old', 'not compared', None, None, 0, '',
                        None)),
                (rule, ('a', 'new', 'not compared', None, None, 0, None,
                        'x')),
                (rule, ('a', 'both', 'same', 'w', '[]', 0, None, None)),
                (rule, ('a', 'both', 'same', None, None, 0, None, None)),
                (rule, ('a', 'both', 'same', None, '[]', 1, None, None)),
                (rule, ('a', 'both', 'differs', 'w', '[1]', 0, None, None)),
                (rule, ('a', 'both', 'differs', None, None, 0, None, None)),
                (rule, ('a', 'both', 'not compared', None, None, 0, None,
                        None)),
                (rule, ('a', 'neither', 'not compared', None, None, 0, None,
                        None)),
                (rule, ('a', 'old', 'not compared', 'w', None, 0, None,
                        None)),
                (rule, ('a', 'old', 'not compared', None, '[]', 0, None,
                        None)),
                (rule, ('a', 'old', 'not compared', None, None, 1, None,
                        None)),
                (rule, ('a', 'new', 'not compared', None, None, 0, 'b',
                        None)),
                (rule, ('a', 'old', 'not compared', None, None, 0, None,
                        '[]')),
                (rule, ('a', 'new', 'same', None, '[]', 0, None, None)),
                (notes, (2, '[]')),
                (notes, (1, 'x'))):
            with self.subTest(row=row):
                c = sqlite3.connect(db, isolation_level=None)
                try:
                    with self.assertRaises(sqlite3.IntegrityError):
                        c.execute(sql, row)
                finally:
                    c.close()

    def rows(self, db):
        with contextlib.closing(rs._connect(db, 'ro')) as c:
            return dict((n, (t, w)) for n, t, w in c.execute(
                'SELECT name, trees, why FROM rule'))

    def test_an_alias_of_one_file_has_no_row(self):
        """thai and swedish name one file on both sides, in another charmap
        or not: no row, and rules() gives each the answer of its file. An
        alias of another file on each side, one only one side has, one whose
        file a side lacks and one spelled as a file keep their own."""
        al = {'thai': 'th_TH.TIS-620', 'swedish': 'sv_SE.ISO-8859-1',
              'norwegian': 'no_NO.ISO-8859-1', 'czech': 'cs_CZ.ISO-8859-2',
              'gone': 'xx_XX.UTF-8', 'ja_JP': 'ja_JP.eucJP',
              'none': 'zz_ZZ.UTF-8'}
        new = dict(al, swedish='sv_SE.UTF-8', norwegian='nb_NO.ISO-8859-1')
        del new['czech']
        why = ('locale.alias names xx_XX.UTF-8, which has no file on the '
               'new side')
        given = {
            'cs_CZ': rule('both'), 'ja_JP': rule('both'),
            'nb_NO': rule('both'), 'no_NO': rule('both'),
            'sv_SE': rule('both', 'not compared', why='old side: x'),
            'th_TH': rule('both', 'differs', chars=[65], every=True),
            'xx_XX': rule('old', 'not compared', renamed_to='yy_YY',
                          why='no file xx_XX on the new side'),
            'thai': rule('neither', 'differs', chars=[65], every=True),
            'swedish': rule('neither', 'not compared', why='old side: x'),
            'norwegian': rule('neither', 'differs', chars=[66]),
            'czech': rule('neither', 'not compared'),
            'gone': rule('neither', 'not compared', why=why)}
        db = self.made()
        rs.write_aliases(db, (al, new))
        rs.write_rules(db, given)
        self.assertEqual(rs.rules(db)[0], given)
        self.assertEqual(list(rs.rules(db)[0]), sorted(given))
        rows = self.rows(db)
        self.assertEqual(sorted(set(given) - set(rows)), ['swedish', 'thai'])
        self.assertEqual(rows['xx_XX'], ('old', None))
        self.assertEqual(rows['gone'], ('neither', why))

    def test_an_alias_that_does_not_answer_as_its_file_is_refused(self):
        al = ({'thai': 'th_TH.TIS-620'},) * 2
        file = rule('both', 'differs', chars=[65])
        for given, message in (
                ({'th_TH': file}, 'thai: an alias of th_TH on both sides, '
                 'and it has no answer'),
                ({'th_TH': file, 'thai': rule('neither')},
                 'thai: an alias of th_TH on both sides, and its answer is '
                 'another')):
            with self.subTest(message=message):
                db = self.made()
                rs.write_aliases(db, al)
                self.refused(lambda: rs.write_rules(db, given), message)
                self.assertEqual(rs.rules(db), ({}, None))

    def test_the_rules_are_read_back_as_written(self):
        """A name rules() does not give back stops step 2: its list would
        lack it."""
        db = self.made()
        rs.write_aliases(db, ({'thai': 'th_TH.TIS-620'},) * 2)
        real = rs._of_one_file
        with mock.patch.object(rs, '_of_one_file', side_effect=[
                real(rs.aliases(db), {'th_TH': 'both'}), {}]):
            self.refused(lambda: rs.write_rules(db, {
                'th_TH': rule('both'), 'thai': rule('neither')}),
                "step 2's rules of thai are not read back")

    def test_the_reader_refuses(self):
        """No database: refused, never read as a run with no rules."""
        self.refused(lambda: rs.rules(
            os.path.join(self.d, 'none.sqlite')), 'is not there')

    def drawn(self, rules, notes, machine=False, nothing=None, unread=None):
        import filter_lc_collate_changes as f
        not_ascii = None
        if notes is not None:
            notes, not_ascii = rs.RulesNotes(notes[0]), notes[1]
        return f.rules_drawn(rules, notes, f.RulesFacts(
            'glibc-2.28', 'glibc-2.34', 'build' if machine else 'tag',
            'build' if machine else 'tag', machine, nothing,
            nothing and 'why'), unread or {}, not_ascii)

    def test_the_drawing_refuses(self):
        same = {'a': rule('both')}
        for call, message in (
                (lambda: self.drawn(same, (None, None),
                                    nothing='commit'), 'compared nothing'),
                (lambda: self.drawn({}, ([], None),
                                    nothing='commit'), 'compared nothing'),
                (lambda: self.drawn({}, (None, None),
                                    nothing='commit', unread={'x': ['w']}),
                 'compared nothing'),
                (lambda: self.drawn({}, ([], [])),
                 'compared something, and holds no rule'),
                (lambda: self.drawn(same, ([], [])), None),
                (lambda: self.drawn(same, ([], []), machine=True),
                 'with machines=True'),
                (lambda: self.drawn(same, (None, []), machine=False),
                 'with machines=False')):
            with self.subTest(message=message):
                if message is None:
                    call()
                    continue
                with self.assertRaisesRegex(ValueError, message):
                    call()

    def test_what_is_drawn(self):
        """Removed, the files only the new side has and the totals from
        each row's side; an entry not read neither added nor removed,
        counted where compare_rules answered for it; Removed's rows by
        each file's own name; the characters file by the rows that
        differ."""
        rules = {'C': rule('new', 'not compared'),
                 'gone': rule('old', 'not compared', renamed_to='came'),
                 'came': rule('new', 'not compared', spellings=['came.UTF-8']),
                 'skip': rule('old', 'not compared'),
                 'or_IN': rule('both', 'differs', chars=[65], every=False),
                 'same': rule('both')}
        got = self.drawn(rules, (['or_IN'], ['fran\xe7ais']),
                         unread={'skip': ['symlink on the new machine'],
                                 'zz': ['symlink on the old machine']})
        r = got.record
        self.assertEqual(r['totals'], {'names': 6, 'same': 1, 'differ': 1,
                                       'not_compared': 4})
        self.assertEqual(r['added']['state'], 'notice')
        self.assertEqual(r['added']['rows'], [
            {'name': 'C.UTF-8', 'spellings': {'state': 'in the C.UTF-8 '
                                                       'notice'},
             'renamed_from': '-'},
            {'name': 'came', 'spellings': ['came.UTF-8'],
             'renamed_from': 'gone'}])
        self.assertEqual(r['removed'], [{'name': 'gone',
                                         'renamed_to': 'came'}])
        self.assertEqual(r['unread'], [
            {'name': 'skip', 'why': ['symlink on the new machine'],
             'counted': True},
            {'name': 'zz', 'why': ['symlink on the old machine'],
             'counted': False}])
        self.assertEqual((r['unbuilt'], r['not_ascii']),
                         ({'state': 'listed', 'names': ['or_IN']},
                          [ascii('fran\xe7ais')]))
        self.assertEqual(got.removed_rows, [('gone', 'came')])
        self.assertEqual(got.characters[1:], ['or_IN\tdiffers\tno\tU+0041'])
        self.assertEqual((got.added, got.listed), (['C', 'came'], []))

    def test_unshown(self):
        """shown()'s text read back: each name as it was, every name
        shown() quotes included; text shown() does not print, refused."""
        import glibc_locale_data as g
        for name in ('de_DE', 'de_DE~', 'a b', '', 'x\n', 'ㅤ', 'a,b',
                     '\udcff', "it's", 'a"b'):
            with self.subTest(name=name):
                self.assertEqual(g.unshown(g.shown(name)), name)
        for text in ("'a", '"de_DE~"', "'a' ", "b'x'", "'\\x41'", 'de_DE~'):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    g.unshown(text)

    def test_the_entries_not_read_are_step_1s(self):
        """Step 1's `!!` of the entries of each machine's sources not
        read: each entry as it is named (an editor's backup quoted there),
        old machine first, sorted by its own name, each machine's reason
        with the side; nothing but on two machines' files."""
        import filter_lc_collate_changes as f
        old, new = 'glibc-2.28-251.el8_10.40', 'glibc-2.34-275.el9_8'
        db = self.made(machines=(b'/a', b'/b'), classes=('build', 'build'),
                       old=old, new=new)
        rs.write_warning(db, 1, 'machine_entries_skipped', {
            'machine': old, 'entries': [
                {'entry': 'zz_LINK', 'why': 'symlink'},
                {'entry': ascii('de_DE~'), 'why': 'unsafe name'}]})
        rs.write_warning(db, 1, 'machine_entries_skipped', {
            'machine': new, 'entries': [{'entry': ascii('de_DE~'),
                                         'why': 'unsafe name'}]})
        rs.write_machines(db, {n: (1, 1, None) for n in (old, new)})
        for kind in ('machine_not_checked', 'code_not_compared'):
            rs.write_warning(db, 1, kind, {})
        facts = f.rules_facts(db)
        self.assertTrue(facts.machine)
        got = f.unread_drawn(db, facts)
        self.assertEqual(list(got), ['zz_LINK', 'de_DE~'])
        self.assertEqual(sorted(got.items()), [
            ('de_DE~', ['unsafe name on the old machine',
                        'unsafe name on the new machine']),
            ('zz_LINK', ['symlink on the old machine'])])
        record = self.drawn({'a': rule('both')}, (None, []),
                            machine=True, unread=got).record
        self.assertEqual([x['name'] for x in record['unread']],
                         [ascii('de_DE~'), 'zz_LINK'])
        db = self.made()
        self.assertEqual(f.unread_drawn(db, f.rules_facts(db)), {})
        # Where step 2 compared nothing, step 1 names them all the same
        # (one tree of two machines): not drawn, as step 2 reads none.
        db = self.made(machines=(b'/a', b'/b'), classes=('build', 'build'),
                       old=old, new=old, nothing='commit')
        rs.write_warning(db, 1, 'machine_entries_skipped', {
            'machine': old, 'entries': [{'entry': 'zz_LINK',
                                         'why': 'symlink'}]})
        rs.write_rules_notes(db, None)
        self.assertEqual(f.rules_from_db(db).record, {
            'state': 'not compared',
            'why': 'the two builds are one commit'})

    def test_its_why_is_step_2s(self):
        """report_data draws the rules where step 2 compared nothing with
        step 2's own why, held to what its rules by name say: another
        why, or rules where it says it compared nothing, refused."""
        def refused(**over):
            a = args(self.d, **over)
            self.assertEqual(page_main([run_db(a)]), 1)
        nothing_files(self.d)
        a = args(self.d, order_words='same commit tag tag tags')
        r = rd.read(run_db(a))
        r['step2']['rules_by_name']['nothing']['what'] = (
            'the two tags are other')
        with self.assertRaisesRegex(rd.ReportError, 'rules.why'):
            held_whole(r)
        nothing_files(self.d)
        step2_rows(self.d, {'a': rule('both')}, ([],))
        refused(order_words='same commit tag tag tags')

    def test_one_tree_of_two_machines_needs_their_rows(self):
        """Whether both machines' files hold charmaps is drawn from their
        rows: one source tree of two machines with none, refused."""
        import filter_lc_collate_changes as f
        two = dict(machines=(b'/a', b'/b'), classes=('build', 'build'),
                   old='glibc-2.34-1.el9', new='glibc-2.34-2.el9')
        self.refused(lambda: f.rules_facts(self.made(nothing='tree', **two)),
                     'one source tree of two machines, and no machine row')
        self.assertIsNone(f.rules_facts(self.made(**two)).what)


if __name__ == '__main__':
    unittest.main()
