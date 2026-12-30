"""Layer 4: ./audit.sh, the one-command wrapper, end to end.

The wrapper's whole job is to remove a manual handoff -- step 2 prints locale
names, the user retyped them into step 3 -- and automating a handoff is how you
get a leftover result from a different version pair, analysed silently and
reported as if it were the answer.

So these tests are mostly about the wrapper's failure modes, not its happy
path. Every one of them fails if a specific guard is deleted; that is the
point. A wrapper that returns a plausible clean audit when a step crashed is
worse than five commands.
"""
import ast
import contextlib
import copy
import glob
import hashlib
import html
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import unittest.mock

from _harness import (COMPARED_BANNER, DEFAULT_OUT_DIR, STEP2_LISTED,
                      SUMMARY_STEP2, EXPECTED_SHA, MID, NEW, OLD,
                      assert_collation_version, assert_no_route_looks,
                      pg_version_of,
                      REPO_ROOT, SCRIPTS_DIR,
                      before_compared, compared_text,
                      deleted_steps_named, flat,
                      needs_clone, assert_no_deleted_block,
                      nothing_compared_lines, summary_warnings,
                      run_wrapper, summary_block,
                      check_report, run_report, printed_plants,
                      printed_held, report_path,
                      refuses, early_one, early_warns)


import filter_lc_collate_changes as step2
import glibc_locale_data as g
import locale_order as lom
import run_store as rs

from _harness import (ANSWERS_DIR, CONSOLES_DIR, GLIBC_CLONE, NO_GPG,
                      PAGES_DIR, Step2Report, console_held, materialise_tag,
                      no_key_gpg, nothing_laid_out, outcome_held, step11_kept,
                      swap_alpha_beta,
                      tag_charmaps)
from test_locale_order import (CHANGED_8_TO_9, CHANGED_9_TO_10, RHEL8, RHEL9,
                               RHEL10, changes_in, parse_characters,
                               parse_summary, parse_rules_beside,
                               step11_check, step11_groups, step11_verdicts,
                               step11_warned, step11_warnings, step11_warns,
                               trimmed)


# The classes that run audit.sh on the recorded measurements read them cut
# to the locales they assert about, every part cut and the sort tables
# repacked (cut_to_pair): the fourteen that change from RHEL8 to RHEL9, the
# two RHEL9 removes, C and POSIX (the control, and C's charmap line), the
# three in ISO-8859-7 the hand-made greek charmap reaches, and one unchanged
# locale. The classes that assert nothing of the fourteen (refusals, node
# files without sources or with other charmaps) read them cut to FEW_NAMES,
# the same with one of the fourteen, C.utf8 (built from the C the stand-in
# sources lack, and a change step 11's charmap lines are about): describing
# a change is most of what step 11 costs.
FEW_NAMES = ('C', 'POSIX', 'en_US@ampm', 'en_US.utf8@ampm', 'el_CY', 'el_GR',
             'el_GR@euro', 'en_US.utf8', 'C.utf8')
PAIR_NAMES = tuple(sorted(CHANGED_8_TO_9 | set(FEW_NAMES)))
_CUT = {}


def cut_to_pair(path, names=PAIR_NAMES):
    """path cut to names (those it holds), written once per process."""
    key = (path, names)
    if key not in _CUT:
        with open(path, encoding='utf-8') as f:
            text = f.read()
        held = set(json.loads(text)['locales'])
        out = tempfile.mkdtemp(prefix='pg-glibc-wrapper-cut-')
        dest = os.path.join(out, os.path.basename(path))
        with open(dest, 'w', encoding='utf-8') as f:
            f.write(trimmed(text, [n for n in names if n in held],
                            repack=True))
        _CUT[key] = dest
    return _CUT[key]


def cut_few(path):
    """path cut to FEW_NAMES."""
    return cut_to_pair(path, FEW_NAMES)


def pair_slug(old, new):
    return f"{old}..{new}"


def charmaps_state(out_dir):
    """What step 2's rules by name say became of its character set check,
    drawn from the one database of the run (filter_lc_collate_changes.
    by_name_from_db): its 'charmaps' field."""
    found = glob.glob(os.path.join(out_dir, 'run.*.sqlite'))
    if len(found) != 1:
        raise AssertionError(f'run.*.sqlite: {found}')
    return step2.by_name_from_db(found[0])['charmaps']


# The `!!` step 2 prints for the files only the new side has when the old
# side is an upstream tag (16.123), up to its count.
ADDED_AT_OLD_TAG = ('!! Not compared, no file at {} ({}). A file added at '
                    'the new side')


def section_body(summary, heading):
    """The body under a summary heading, whitespace collapsed.

    Stops at the next heading as well as at a blank line: on a run given the
    NEW directory alone, the scan of the side that ran follows the NOT RUN
    block with no blank line between them, so splitting on a blank line alone
    would swallow it and carry its text into the assertions.
    """
    body = []
    for line in summary.split(heading, 1)[1].splitlines()[1:]:
        if not line.strip() or line.startswith('--'):
            break
        body.append(line)
    return flat('\n'.join(body))


REMOVED = '-- Removed: locale files the old side has and the new side does not'
WARNINGS = '-- Warnings the clean results above do NOT cover'
# Removed's line when a machine's file made both sides read their tags.
MACHINE_FILE_MADE_TAGS = ("A machine's file made both sides read their tags; "
                          "why is the first warning below.")
# What a run that stops before it writes in its output folder says of the
# files there (16.211), with that folder.
LEFT_NOTHING = ('This run left nothing in {}; none of the files there is '
                'from this run.')
# And of one that had started: its database, under the sides as typed.
LEFT_ONLY = ('This run left only {}/run.stopped.{}.sqlite, which says why it '
             'stopped; no other file there is from this run.')


def nothing_gone(word, old, new):
    """Removed's "none", as its two lines (under 78 columns with builds)."""
    return [f'Between the {word}: none -- no locale file at {old}',
            f'is gone at {new}']


# audit.sh's usage text, whole, with the script's own path as "audit.sh".
USAGE = [
    'usage: audit.sh <old> <new>',
    '         [--old-node FILE --new-node FILE]',
    '       e.g. audit.sh glibc-2.28 glibc-2.34',
    '            audit.sh glibc-2.28-251.el8_10.40 glibc-2.34-275.el9_8',
    '            audit.sh glibc-2.34-275.el9_8 latest-el10',
    '       each side is a glibc tag, glibc-<version> (run `ldd --version` on',
    '       the node), or a build as `rpm -q glibc` names it without the',
    '       architecture, rebuilt from its source RPM, or latest-elN for a',
    '       machine not installed yet: the newest build of RHEL N on Rocky',
    "       Linux's mirror, named before anything is read.",
    '       OLD first, NEW second: a reversed pair is refused, not',
    '       answered. Distance is NOT checked: RHEL8 to RHEL10 is one',
    '       pair, glibc-2.28 glibc-2.39, not two runs added up. What',
    '       that reports was measured with glibc-2.34 in the middle',
    '       (docs/scope.md). Every --* option takes a value.',
    '',
    '       The --*-node options are OPTIONAL and go together. Each is the',
    '       one file scripts/locale_order.py --extract wrote on that',
    '       machine, with its measurement, its build, its locale sources and',
    '       its charmaps (a file without them says why). The measurement is',
    "       how the machine's own glibc sorts every locale, which step 11",
    '       compares: it sees what a comparison of files cannot, a locale',
    '       whose files did not change can still sort differently. Step 2',
    "       reads each machine's own locale sources and charmaps, as the",
    '       build its file names, in place of the tag (the side given is',
    '       that build or its tag), and downloads nothing. A file without',
    '       the sources, or naming a build that is not of RHEL 8, 9 or 10,',
    '       makes both sides read their tags when that side was given as',
    '       its tag, and the run says so; given as the build itself, the',
    "       run is refused. When step 2 compares the two machines' own",
    '       locale sources, each locale of the old machine step 11 names is',
    "       set beside step 2's rules for it; otherwise the run says what",
    '       step 2 compared.',
    '',
    '       Exit code 0 means the run finished. Any other means it did',
    '       not, and what it printed may not be the whole answer.',
]

REINDEX = SUMMARY_STEP2
MEASURED = "-- Measured order: each machine's own glibc"
MEASURED_NOT_RUN = '-- Measured order: NOT RUN'
MEASURED_NOT_RUN_BODY = [
    "Pass --old-node and --new-node, each machine's file written by",
    'scripts/locale_order.py --extract. Without them nothing above',
    "asked either machine's glibc how it sorts, and a locale whose files",
    'did not change can still sort differently. Nor did anything compare',
    'the decimals of money, check which C library PostgreSQL runs on',
    'either machine, check that each machine accepts every locale and',
    "converts its text, or compare what each machine's character rules",
    '(LC_CTYPE) answer.',
]
MEASURED_FOOTER = '     Full report: step 11 above.'




def step_text(out, n):
    """What step `n` printed, from its banner to the next step's, or to
    the summary's.

    Its banner must be a line exactly once, and a later banner must end it,
    so a missing step or a cut that would run to the end of the output fails
    rather than reading more than the step printed.
    """
    lines = out.splitlines()
    at = [i for i, line in enumerate(lines)
          if line.startswith(f'== STEP {n} ')]
    if len(at) != 1:
        raise AssertionError(f'the step {n} banner is a line {len(at)} '
                             f'time(s):\n{out}')
    for j in range(at[0] + 1, len(lines)):
        if lines[j].startswith(('== STEP ', '== AUDIT SUMMARY ')):
            return '\n'.join(lines[at[0]:j])
    raise AssertionError(f'no banner ends step {n}:\n{out}')


def rules_beside(out):
    """What the run printed of step 2's rules beside step 11's verdict, as
    parse_rules_beside reads it: the lines under the Measured order footer
    of the summary, which step 11's section must end with, the same (drawn
    once, printed twice). Refuses a footer that is not there once."""
    summary = out.split('AUDIT SUMMARY', 1)[-1]
    lines = summary.splitlines()
    at = [i for i, line in enumerate(lines) if line == MEASURED_FOOTER]
    if len(at) != 1:
        raise AssertionError(f'{MEASURED_FOOTER!r} is a whole line '
                             f'{len(at)} time(s):\n{summary}')
    body = []
    for line in lines[at[0] + 1:]:
        if not line.strip() or line.startswith('--'):
            break
        body.append(line)
    text = '\n'.join(body) + '\n'
    step11 = out.split('\n== STEP 11  MEASURED ORDER  ', 1)[1].split(
        '\n== AUDIT SUMMARY', 1)[0]
    step11 = step11.rsplit('\n' + '=' * 64, 1)[0]
    if not body or not (step11.rstrip('\n') + '\n').endswith('\n' + text):
        raise AssertionError(f'step 11 does not end with the lines the '
                             f'summary prints:\n{text}\n---\n{step11[-2000:]}')
    return parse_rules_beside(text)


# The one line rules_beside prints where step 2 compared the two tags, not
# the machines' own locale sources.
RULES_OF_THE_TAGS = (f"Rules (step 2) are not set beside each locale: step "
                     f"2 compared the tags {OLD} and {MID}, not the "
                     f"machines' own locale sources.")


def measured_block(out):
    """The Measured order block of the summary as written, indentation kept,
    without its heading and its footer. Refuses a block that appears other
    than once or does not end at its footer."""
    summary = out.split('AUDIT SUMMARY', 1)[-1]
    lines = summary.splitlines()
    at = [i for i, line in enumerate(lines) if line == MEASURED]
    if len(at) != 1:
        raise AssertionError(f'{MEASURED!r} is a whole line {len(at)} '
                             f'time(s):\n{summary}')
    body = []
    for line in lines[at[0] + 1:]:
        if line == MEASURED_FOOTER:
            return '\n'.join(body) + '\n'
        if not line.strip() or line.startswith('--'):
            break
        body.append(line)
    raise AssertionError(f'the Measured order block does not end at its '
                         f'footer:\n{summary}')


def removed_lines(out):
    """The body of the summary's Removed section, one stripped line each.

    Refuses rather than widening: the heading must be in the summary exactly
    once, and the body must end at a blank line or the next heading -- a cut
    that never finds its end would run on into the sections below it.
    """
    summary = out.split('AUDIT SUMMARY', 1)[-1]
    if summary.count(REMOVED) != 1:
        raise AssertionError(f'the Removed heading appears '
                             f'{summary.count(REMOVED)} time(s):\n{summary}')
    body = []
    for line in summary.split(REMOVED, 1)[1].splitlines()[1:]:
        if not line.strip() or line.startswith('--'):
            return body
        body.append(line.strip())
    raise AssertionError(f'the Removed section never ends:\n{summary}')


# The `!!` under 'What was compared' on the code no step compares
# (glibc_locale_data.CODE_NOT_COMPARED), whitespace collapsed, up to the end of its first
# sentence: what has to reach the reader on every route.
CODE_NOT_COMPARED_HEAD = (
    "!! Not compared on any route: the code that compiles and compares the "
    "rules (localedef's and strcoll's, each build's patches to it "
    "included).")


class _CodeNotComparedAndNoDeletedStep:
    """Two properties of every run, asserted on the routes the summary can
    take: tags (Wrapper), one commit (WrapperEmptyPair) and the two
    machines' files (WrapperNodeFiles); the runs on builds and on a tag and
    a build are test_build_sources._AuditOnBuilds.

    Step 9.3 deleted steps 4 and 5, which were what a run without the
    machines had to say about localedef's and strcoll's code: ko_KR.utf8
    moved between RHEL 8 and 9 through localedef's code, its file the same
    in both tags. So 'What was compared' says, on every route, that no step
    compares that
    code, and the summary repeats it once, under its warnings. And nothing a
    run prints or writes names a deleted step or its script: a sentence that
    still points to step 4 or 5 sends the reader to an answer that is not
    there. FILES_ARE_THIS_RUNS says whether the class's output folder holds
    one run's files only."""

    FILES_ARE_THIS_RUNS = True
    # The class's two sides, whose glibc versions 'What was compared'
    # compares as PostgreSQL does (16.166).
    SIDES = (OLD, MID)

    def test_what_postgresql_warns_about_is_said_once(self):
        """16.166: one sentence for the pair, from each side's glibc
        version; and 13.9: no route looks for a user's or an extension's
        function, said once and repeated once by the summary."""
        self.assertEqual(self.rc, 0, self.out[-2000:])
        r = run_report(self.out_dir)
        assert_collation_version(self, self.out, r,
                                 *map(pg_version_of, self.SIDES))
        assert_no_route_looks(self, self.out, r)

    def test_the_code_no_step_compares_is_said_once_in_the_summary(self):
        self.assertEqual(self.rc, 0, self.out[-2000:])
        self.assertTrue(early_warns(run_report(self.out_dir), 'step1',
                                    'code_not_compared'))
        summary = self.out.split('AUDIT SUMMARY', 1)[1]
        warnings = summary.partition(
            '-- Warnings the clean results above do NOT cover')
        self.assertTrue(warnings[1], summary[-2000:])
        self.assertEqual(flat(warnings[2]).count(CODE_NOT_COMPARED_HEAD), 1)
        # Once, not also inside another block of the warnings.
        self.assertEqual(flat(warnings[2]).count('Not compared on any route'),
                         1)
        self.assertNotIn('Not compared on any route', flat(warnings[0]))
        # 'What was compared' printed it, once, before the summary repeated
        # it, and nothing else before the summary did.
        self.assertEqual(flat(compared_text(self.out))
                         .count(CODE_NOT_COMPARED_HEAD), 1)
        self.assertEqual(flat(warnings[0]).count(CODE_NOT_COMPARED_HEAD) +
                         flat(before_compared(self.out))
                         .count(CODE_NOT_COMPARED_HEAD), 0)

    def test_nothing_printed_or_written_names_a_deleted_step(self):
        self.assertEqual(deleted_steps_named(self.out), [])
        if not self.FILES_ARE_THIS_RUNS:
            return
        files = sorted(os.listdir(self.out_dir))
        self.assertTrue(files)
        for name in files:
            path = os.path.join(self.out_dir, name)
            if not os.path.isfile(path):
                continue
            self.assertEqual(deleted_steps_named(name), [], name)
            with open(path, encoding='utf-8', errors='replace') as fh:
                self.assertEqual(deleted_steps_named(fh.read()), [], name)




def assert_prints_the_example(test, out, out_dir, name):
    """examples/<name> is, byte for byte, what audit.sh printed (16.45).

    Only the output folder differs: the run wrote to its own, the example
    names the default one. A folder of 13 characters or more breaks no line
    differently from the default's 29; mkdtemp's are 30 or more."""
    test.assertGreaterEqual(len(out_dir), 13, out_dir)
    test.assertIn(out_dir, out)
    with open(os.path.join(REPO_ROOT, 'examples', name),
              encoding='utf-8') as fh:
        want = fh.read()
    got = out.replace(out_dir, DEFAULT_OUT_DIR)
    if got != want:
        import difflib
        test.fail(f'examples/{name} is not what audit.sh prints; regenerate '
                  'it, or fix what changed the output:\n' + ''.join(
                      list(difflib.unified_diff(
                          want.splitlines(True), got.splitlines(True),
                          f'examples/{name}', 'audit.sh', n=1))[:60]))


def read_page_data(page):
    """The data the summary page PAGE is drawn from, read from the run's
    database beside it."""
    import report_data
    d, name = os.path.split(page)
    return report_data.read(os.path.join(
        d, f"run.{name[len('report.'):-len('.html')]}.sqlite"))


def warnings_data(out_dir, step):
    """The `!!` of a step as the page's data holds them, (kind, data)
    each, or the step's state when it was not reported."""
    [name] = [n for n in os.listdir(out_dir)
              if n.startswith('report.') and n.endswith('.html')]
    w = read_page_data(os.path.join(out_dir, name))['warnings'][step]
    if w['state'] != 'reported':
        return w['state']
    return [(i['kind'], i['data']) for i in w['items']]


def earlier_run_with_machines(out_dir, old, new):
    """The facts an earlier run of OLD -> NEW in OUT_DIR would have left
    there, machines' files given (scripts/run_store.py): the same pair and
    folder, its order words written. audit.sh removes them before it
    writes its own."""
    import run_store
    db = os.path.join(out_dir, f'run.{pair_slug(old, new)}.sqlite')
    run_store.create(db)
    run_store.write_run(db, old, new, os.fsencode(out_dir),
                        (b'/earlier/old.tar.gz', b'/earlier/new.tar.gz'))
    run_store.write_order(db, 'forward', 'none', 'tag', 'tag')


class _PrintedHeldRefuses:
    """24.5b: values printed_held holds, planted one at a time in a copy of
    the class's run or of its report (printed_plants), are refused in their
    own words; the run itself passes."""

    def test_printed_held_refuses_each_value_planted(self):
        self.assertEqual(self.rc, 0, self.out[-2000:])
        r = run_report(self.out_dir)
        refuses(self, self.out, r, self.out_dir,
                printed_plants(self.out, r, self.out_dir))


@needs_clone
class Wrapper(_CodeNotComparedAndNoDeletedStep, _PrintedHeldRefuses,
              unittest.TestCase):
    """A pair with real findings: the wrapper must not change the answer."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-')
        # An earlier run's facts, left in the folder on purpose
        # (test_an_earlier_runs_facts_are_not_read).
        earlier_run_with_machines(cls.out_dir, OLD, MID)
        cls.rc, cls.out = run_wrapper(OLD, MID, out_dir=cls.out_dir)

    def test_an_earlier_runs_facts_are_not_read(self):
        """setUpClass left in the folder the facts of an earlier run of
        the same pair and folder, with machines' files given. This run had
        none: its facts and its report say so, never the earlier run's."""
        import run_store
        db = os.path.join(self.out_dir, f'run.{pair_slug(OLD, MID)}.sqlite')
        self.assertEqual((run_store.read(db).machine_old,
                          run_store.read(db).machine_new), (None, None))
        self.assertEqual(run_report(self.out_dir)['run']['machines'],
                         {'state': 'not given',
                          'why': 'no --old-node and --new-node'})

    def test_no_step_11_to_keep(self):
        """Step 11 did not run: _harness.step11_kept fails, never an empty
        answer."""
        import _harness
        with self.assertRaisesRegex(AssertionError,
                                    "step 11 of .* is 'not run'"):
            _harness.step11_kept(self.out_dir, pair_slug(OLD, MID))

    def test_the_warnings_of_steps_0_to_2_as_data(self):
        """Step 0 did not run (no machine files); step 1's three `!!` and
        step 2's two, each its kind and data: code_not_compared, drawn
        from the run's facts (no machines' files), says step 11 did not
        measure."""
        self.assertEqual(warnings_data(self.out_dir, 'step0'), 'not run')
        self.assertEqual(warnings_data(self.out_dir, 'step1'), [
            ('signatures_unchecked',
             {'refs': [{'ref': OLD, 'status': 'no-gpg'},
                       {'ref': MID, 'status': 'no-gpg'}]}),
            ('sides_read_as_tags',
             {'refs': [OLD, MID], 'classes': ['tag', 'tag'],
              'ask': 'build'}),
            ('code_not_compared', {'step11': False})])
        self.assertEqual(warnings_data(self.out_dir, 'step2'), [
            ('added_not_at_old',
             {'at': OLD, 'named': 'tag', 'locales': ['ckb_IQ', 'mnw_MM']}),
            ('c_utf8_no_source', {'sides': [OLD, MID]})])

    def test_check_report_holds_each_warning_to_what_step_2_printed(self):
        """The same run with step 2's last warning dropped from its page's
        data: check_report refuses it, because step 2's section still holds
        the block (check_warnings; a copy of the folder, the run's own
        left as it is)."""
        tmp = tempfile.mkdtemp(prefix='pg-glibc-wrapper-dropped-')
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        copy = os.path.join(tmp, 'out')
        shutil.copytree(self.out_dir, copy)
        path = os.path.join(self.out_dir, f'report.{pair_slug(OLD, MID)}.html')
        r = read_page_data(path)
        self.assertEqual(r['warnings']['step2']['items'][-1]['kind'],
                         'c_utf8_no_source')
        r['warnings']['step2']['items'].pop()
        with self.assertRaisesRegex(
                AssertionError, '^step 2 prints the !! blocks '):
            check_report(self.rc, self.out, copy, r)

    def test_check_report_holds_the_summary_to_the_warnings(self):
        """The same run's output with step 2's last warning taken out of
        the summary's warnings block, the page's data as it is:
        check_report refuses it."""
        last = warnings_data(self.out_dir, 'step2')
        self.assertEqual(last[-1][0], 'c_utf8_no_source')
        head = '-- Warnings the clean results above do NOT cover\n'
        before, after = self.out.split(head)
        block, rest = after.split('!! glibc-2.28 and glibc-2.34 hold no', 1)
        rest = rest.split('\n(see docs/limitations.md)', 1)[1]
        cut = before + head + block + '(see docs/limitations.md)' + rest
        check_report(self.rc, self.out, self.out_dir)
        with self.assertRaises(AssertionError):
            check_report(self.rc, cut, self.out_dir)

    def test_check_report_sees_a_warning_printed_and_not_kept(self):
        """The same run's output with one more `!!` printed under 'What was
        compared', or by step 2, that the run's database does not hold: the
        summary, drawn from there, does not repeat it, and check_report
        refuses the run."""
        more = '!! Injected: printed, and not kept.\n   Its second line.\n\n'
        for banner, words in (
                ('== WHAT WAS COMPARED\n' + '=' * 64 + '\n',
                 'the summary repeats the warnings'),
                ("== STEP 2  Which locales' sort rules changed\n" + '=' * 64
                 + '\n', 'step 2 prints the !! blocks')):
            with self.subTest(banner=banner):
                self.assertEqual(self.out.count(banner), 1)
                with self.assertRaisesRegex(AssertionError, words):
                    check_report(self.rc, self.out.replace(
                        banner, banner + more), self.out_dir)

    def test_prints_the_published_example_whole(self):
        """examples/rhel8-to-rhel9-tags-only.txt is this run's output."""
        self.assertEqual(self.rc, 0, self.out)
        assert_prints_the_example(self, self.out, self.out_dir,
                                  'rhel8-to-rhel9-tags-only.txt')

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_exits_zero_on_a_pair_with_findings(self):
        """A finding is not an error. Step 2 reports locales whose rules
        differ and returns 0."""
        self.assertEqual(self.rc, 0, self.out)

    def test_answer_matches_the_published_result(self):
        """The published set for 2.28..2.34: locales, and the alias glibc gives
        one of them (backlog 13.1).

        examples/rhel8-to-rhel9-tags-only.txt prints these. A wrapper that
        changes an answer is a bug, not a feature.
        """
        listed = os.path.join(
            self.out_dir, f'step2_changed_collate.{pair_slug(OLD, MID)}.txt')
        with open(listed, encoding='utf-8') as fh:
            names = sorted(n.strip() for n in fh if n.strip())
        self.assertEqual(names, ['or_IN', 'sv_FI', 'sv_FI@euro', 'sv_SE',
                                 'swedish'])


    def test_the_names_with_no_file_at_the_old_tag_reach_the_warnings(self):
        """An upstream tag cannot show that the old system lacked them
        (16.123): step 2's `!!` names ckb_IQ and mnw_MM, and the summary
        repeats it once, whole."""
        r = run_report(self.out_dir)
        d = early_one(r, 'step2', 'added_not_at_old')['data']
        self.assertEqual(d, {'at': OLD, 'named': 'tag',
                             'locales': ['ckb_IQ', 'mnw_MM']})
        self.assertEqual([(x['name'], x['spellings'], x['renamed_from'])
                          for x in r['step2']['rules']['added']['rows']],
                         [('ckb_IQ', ['ckb_IQ'], '-'),
                          ('mnw_MM', ['mnw_MM'], '-')])
        warnings = summary_warnings(self.out)
        head = flat(ADDED_AT_OLD_TAG.format(d['at'], len(d['locales'])))
        self.assertEqual(warnings.count(head), 1, self.out)
        block = warnings.split(head, 1)[1].split(' !! ', 1)[0]
        self.assertIn('Confirm with `locale -a` on the OLD machine', block)

    def test_the_character_set_check_is_written_as_compared(self):
        """2.1: a state with its reason on every route, never a bare
        null; over two tags the check ran."""
        self.assertEqual(charmaps_state(self.out_dir),
                         {'state': 'compared', 'why': None})

    def test_sv_FI_reached_through_its_copy_of_sv_SE(self):
        """Between 2.28 and 2.34 sv_FI's own file does not change; its rules
        differ because step 2 follows its `copy "sv_SE"`, and they name
        sv_SE's two characters."""
        self.assertEqual(Step2Report(step_text(self.out, 2)).differs['sv_FI'],
                         ([0x57, 0x77], False))

    def test_step_2_list_is_written_and_feeds_the_summary(self):
        """The file the summary's step 2 list reads exists, is named for the
        pair, and holds the names.

        Reverting step 2's write makes this fail with the file missing, which
        is the mutation test for that write.
        """
        path = os.path.join(
            self.out_dir, f'step2_changed_collate.{pair_slug(OLD, MID)}.txt')
        self.assertTrue(os.path.exists(path), f"{path} missing\n{self.out}")
        with open(path, encoding='utf-8') as fh:
            self.assertEqual(sorted(n.strip() for n in fh if n.strip()),
                             ['or_IN', 'sv_FI', 'sv_FI@euro', 'sv_SE',
                              'swedish'])

    def test_what_was_compared_names_no_machines_file_without_one(self):
        r = run_report(self.out_dir)
        self.assertEqual(r['run']['machines']['state'], 'not given')
        self.assertEqual(r['compared']['machines'], [])
        compared = compared_text(self.out)
        self.assertTrue(compared.startswith('Tag provenance'), compared)
        self.assertNotIn("Machines' files", self.out)

    def test_the_summary_says_c_utf8_was_not_compared(self):
        """Absent is not empty, at the summary level (16.123).

        Neither tag holds glibc's file C, so nothing compared C.UTF-8's
        rules, and PostgreSQL gives it no collation version. A summary that
        simply omits it reads exactly like one that cleared it, which is
        false negative #1 in a new costume. Step 2's `!!` says so, once, and
        the warnings block repeats it."""
        r = run_report(self.out_dir)
        i = early_one(r, 'step2', 'c_utf8_no_source')
        self.assertEqual(i['data'], {'sides': [OLD, MID]})
        # The form without step 11: this run was given no machines' files.
        self.assertEqual(r['step11']['state'], 'not run')
        summary = flat(self.out.split('AUDIT SUMMARY')[1])
        self.assertEqual(summary.count(flat(i['text'])), 1, summary)

    def test_reindex_points_nowhere_else_without_the_measurements(self):
        self.assertEqual(run_report(self.out_dir)['run']['machines']['state'],
                         'not given')
        self.assertFalse([x for x in summary_block(self.out, REINDEX)
                          if x.startswith('This list is from')])

    def test_the_summary_says_the_measured_order_was_NOT_RUN(self):
        """Absent is not empty: without the two machines' measurements the
        summary says what went unasked, not nothing."""
        self.assertEqual(run_report(self.out_dir)['step11'], {
            'state': 'not run', 'why': "no machines' files",
            'not_done': ['how each machine sorts every locale',
                         'the decimals of money',
                         'which C library PostgreSQL runs on either machine',
                         'that each machine accepts every locale and '
                         'converts its text',
                         "what each machine's character rules (LC_CTYPE) "
                         "answer"]})
        self.assertEqual(summary_block(self.out, MEASURED_NOT_RUN),
                         MEASURED_NOT_RUN_BODY)


    def test_what_the_tags_cannot_see_is_said_before_their_none(self):
        """Over 2.28..2.34 the tags remove nothing, and the
        upgrade removes en_US@ampm, a file only RHEL8 ships. A "none" as the
        section's first line is that false negative, so the line saying what
        the tags cannot check comes first."""
        r = run_report(self.out_dir)
        rem = r['step2']['removed']
        self.assertEqual((rem['source'], rem['between'], rem['rows']),
                         ('tags', 'tags', []))
        self.assertEqual((r['pair']['old'], r['pair']['new']), (OLD, MID))
        self.assertEqual(removed_lines(self.out), [
            f"The {rem['between']} cannot show what your distro adds or "
            f"drops: NOT CHECKED.",
            "Pass --old-node and --new-node, each machine's file, to check "
            "it.",
            *nothing_gone(rem['between'], r['pair']['old'],
                          r['pair']['new'])])

    def test_the_removed_section_is_on_the_first_screen(self):
        """Directly under the summary's step 2 list, above the long lists and
        the warnings: the defect was a finding nobody reading the summary
        would reach."""
        summary = self.out.split('AUDIT SUMMARY')[1]
        self.assertLess(summary.index(REINDEX), summary.index(REMOVED))
        self.assertLess(summary.index(REMOVED),
                        summary.index(MEASURED_NOT_RUN))


@needs_clone
class WrapperTakesTheKeyedListToReindex(_PrintedHeldRefuses,
                                        unittest.TestCase):
    """What step 2's character set check lists (backlog 13.7, PR B) reaches
    the summary's step 2 list, beside the locales whose rules differ. No pinned
    pair lists a locale there, so the check's answer is injected: a
    sitecustomize on PYTHONPATH, which every Python the run starts imports,
    makes collation_keys.listed_sources answer sv_SE, as changed.
    glibc-2.34 to 2.39, where th_TH and thai differ and sv_SE does not."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-keyed-')
        hook = os.path.join(cls.out_dir, 'hook')
        os.makedirs(hook)
        with open(os.path.join(hook, 'sitecustomize.py'), 'w',
                  encoding='utf-8') as fh:
            fh.write(f"import sys\n"
                     f"sys.path.insert(0, {SCRIPTS_DIR!r})\n"
                     f"import collation_keys as ck\n"
                     f"ck.listed_sources = lambda facts, skipped=False: "
                     f"{{'sv_SE': 'changed'}}\n"
                     f"del sys.path[0]\n")
        cls.rc, cls.out = run_wrapper(MID, NEW, out_dir=cls.out_dir,
                                      env_extra={'PYTHONPATH': hook})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_step_2_lists_what_the_check_lists(self):
        self.assertEqual(self.rc, 0, self.out)
        # swedish is sv_SE's alias (sv_SE.ISO-8859-1): it goes with it. Its
        # rules are sv_SE's, the same at both tags, so compare_rules alone
        # does not list it (false-negative-reviewer, 9.2).
        self.assertEqual(Step2Report(step_text(self.out, 2)).reindex,
                         ['sv_SE', 'swedish', 'th_TH', 'thai'])

    def test_the_keyed_locale_reaches_the_reindex_list_without_its_copiers(self):
        """The character set check followed every copy each listed build
        reads, at both tags, so the keyed locales are listed as they are,
        with their aliases: sv_FI copies sv_SE and sorts by its own
        charmap, which the check compared for sv_FI's own builds. The
        summary's sentence that the list holds the aliases holds here."""
        listed = run_report(self.out_dir)['step2']['listed']
        names = listed['compared'] + listed['not_compared']
        self.assertIn('sv_SE', names)
        self.assertIn('swedish', names)
        self.assertNotIn('sv_FI', names)
        self.assertIn('th_TH', names)


# What the check settled, injected as the check's own report, so that
# what step 2 prints and records of it and what it gives each name come
# from one answer: ko_KR's charmap not settled; a collating element of
# sv_SE.utf8 built differently out of a transliteration, which the check
# leaves to step 2's list since sv_SE's rules differ (left_out); one of
# el_CY, whose rules are the same, which the check lists; and el_GR's
# transliterations not compared.
SETTLED_HOOK = """import sys
sys.path.insert(0, '@SCRIPTS@')
import collation_keys as ck
_compare = ck.compare


def compare(*a, **k):
    r = _compare(*a, **k)
    U, G = ('UTF-8', 'UTF-8'), ('ISO-8859-7', 'ISO-8859-7')
    found = list(r.found) + [ck.Found('ko_KR', 'ko_KR.utf8', U, set(), [],
                                      'injected: not settled')]
    left = [ck.Translit('sv_SE', 'sv_SE.utf8', U, 1, {0x41}, ['sv_SE'],
                        None)]
    t = [ck.Translit('el_CY', 'el_CY', G, 1, {0x41}, ['el_CY'], None),
         ck.Translit('el_GR', 'el_GR', G, 0, set(), [],
                     'injected: not compared')]
    return r._replace(found=found, translit_skipped=left,
                      translit=ck.TranslitReport(2, 2, 0, t, 2))


ck.compare = compare
del sys.path[0]
"""


@needs_clone
class WrapperSaysWhatTheCharmapCheckSettled(_PrintedHeldRefuses,
                                            unittest.TestCase):
    """What step 2's character set check settled of each source reaches
    the summary and the cross with step 11 as it was settled: one it could
    not compare is listed apart, under the line that says so, and its line
    beside step 11's verdict says not compared; one whose collating element
    a transliteration builds differently is said so, never as a charmap,
    beside every name built from its file, aliases included (16.147,
    16.316). No pinned pair has either, so the check's own report is
    injected (SETTLED_HOOK) on the RHEL8 -> RHEL9 machines' files of
    WrapperNodeFiles: ko_KR (rules the same, ko_KR.utf8's order changes)
    not compared, sv_SE (rules differ) and el_CY (rules the same) through
    a transliteration, and el_GR's transliterations not compared; the
    page's data holds the marks to the check's rows."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-settled-')
        hook = os.path.join(cls.out_dir, 'hook')
        os.makedirs(hook)
        with open(os.path.join(hook, 'sitecustomize.py'), 'w',
                  encoding='utf-8') as fh:
            fh.write(SETTLED_HOOK.replace('@SCRIPTS@', SCRIPTS_DIR))
        old = node_file('old.tar', cut_to_pair(RHEL8), OLD)
        new = node_file('new.tar', cut_to_pair(RHEL9), MID)
        cls.rc, cls.out = run_wrapper(
            OLD, MID, '--old-node', old, '--new-node', new,
            out_dir=cls.out_dir, env_extra={'PYTHONPATH': hook})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_the_cross_says_what_was_settled(self):
        self.assertEqual(self.rc, 0, self.out[-2000:])
        got, alone = rules_beside(self.out)
        by_name = {name: line for names, line in got.items()
                   for name in names}
        self.assertEqual(by_name['ko_KR.utf8'],
                         'the order changes; its rules (step 2) do not; its '
                         'character set (step 2): not compared')
        # swedish is built from sv_SE (locale.alias): it carries the
        # file's transliteration through its source.
        for name in ('sv_SE.utf8', 'swedish'):
            self.assertEqual(by_name[name],
                             'the order changes, and so do its rules (step '
                             '2); a collating element it builds out of a '
                             'transliteration is built differently (step 2)')
        self.assertNotIn('changed in a charmap', flat(self.out))

    def test_one_not_compared_is_listed_apart(self):
        """In the summary, ko_KR and el_GR under the line that says step 2
        could not compare them, with the aliases built from them, never
        among the rest; above it el_CY, listed only for its
        transliteration (its rules are the same), and sv_SE, whose rules
        differ."""
        self.assertEqual(self.rc, 0, self.out[-2000:])
        body = summary_block(self.out, REINDEX)
        sub = ("Listed because step 2 could not compare them (the reason "
               "for each one, or for the locale it is an alias of, is in the "
               "warnings below):")
        at = [i for i in range(len(body) - 1)
              if flat(body[i] + ' ' + body[i + 1]) == sub]
        self.assertEqual(len(at), 1, body)
        listed = run_report(self.out_dir)['step2']['listed']
        above, apart = listed['compared'], listed['not_compared']
        # greek is el_GR's alias, korean and korean.euc ko_KR's.
        self.assertEqual(apart, ['el_GR', 'greek', 'ko_KR', 'korean',
                                 'korean.euc'])
        self.assertIn('el_CY', above)
        self.assertIn('sv_SE', above)
        self.assertFalse(set(apart) & set(above), body)


@needs_clone
class WrapperEmptyPair(_CodeNotComparedAndNoDeletedStep,
                       _PrintedHeldRefuses, unittest.TestCase):
    """A pair with no LC_COLLATE change at all.

    glibc-2.39 against itself: no new tag to pin, so EXPECTED_SHA and
    has_tags() stay as they are. Step 2 compares nothing and says so, and
    the summary's step 2 list says nothing was compared.
    """

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-empty-')
        cls.rc, cls.out = run_wrapper(NEW, NEW, out_dir=cls.out_dir,
                                      env_extra=no_key_gpg())

    SIDES = (NEW, NEW)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_exits_zero(self):
        self.assertEqual(self.rc, 0, self.out)

    def test_there_is_no_step_3(self):
        """Step 9.2 made step 3's copy walk part of step 2: no banner, and
        no step that refuses an empty list (argparse's complaint, exit 2,
        which a wrapper that drops child status would hide at rc 0)."""
        self.assertNotIn('== STEP 3', self.out)
        self.assertNotIn('the following arguments are required', self.out)

    def test_step_2_and_reindex_say_nothing_was_compared(self):
        """Over one commit compared with itself, an empty list is not a
        clean result: step 2 says nothing was compared, and so does the
        summary's step 2 list, whose other branch is
        WrapperDirectionUndetermined's
        (doc-sweep, 2026-09-30, of step 3's notice then)."""
        report = Step2Report(step_text(self.out, 2))
        self.assertEqual(report.nothing, 'the two tags are one commit.')
        r = run_report(self.out_dir)
        self.assertEqual((r['step2']['listed']['state'], r['run']['word']),
                         ('not compared', 'tags'))
        self.assertEqual(summary_block(self.out, REINDEX),
                         nothing_compared_lines(r['run']['word']))

    def test_the_character_set_check_is_written_as_one_commit(self):
        self.assertEqual(charmaps_state(self.out_dir),
                         {'state': 'one commit', 'why': None})

    def test_tag_provenance_names_the_tag_once(self):
        """The tag given twice is one tag: one line under 'Tag provenance'
        (16.173). The run's gpg finds no key for it (no_key_gpg), the
        answer of GitHub's runner, which every other run of the suite that
        reaches its summary turns off: so the no-key route goes through audit.sh on every machine."""
        tags = run_report(self.out_dir)['compared']['tags']
        self.assertEqual([e['ref'] for e in tags], [NEW])
        self.assertEqual(tags[0]['status'], 'no-key')
        self.assertIn('signed with key DC2B16215ED5412A, which is not in your '
                      'keyring', tags[0]['detail'])
        lines = re.findall(r'(?m)^  (?:OK|INVALID|UNCHECKED|UNSIGNED) +'
                           + re.escape(tags[0]['ref']) + ' = ',
                           compared_text(self.out))
        self.assertEqual(len(lines), 1, self.out)

    def test_empty_list_is_written_not_absent(self):
        """Written-and-empty is a different fact from missing.

        Missing means step 2 never got there. The wrapper treats the two
        differently and this pins the protocol.
        """
        path = os.path.join(
            self.out_dir, f'step2_changed_collate.{pair_slug(NEW, NEW)}.txt')
        self.assertTrue(os.path.exists(path), self.out)
        with open(path, encoding='utf-8') as fh:
            self.assertEqual(fh.read().strip(), '')

    def test_one_tag_compared_with_itself_says_nothing_was_compared(self):
        """An intra-major upgrade -- RHEL 8.1 -> 8.10 -- is two builds of one
        upstream release, so the tag pair is 2.28..2.28 and the steps that
        compare the two tags have nothing to compare. C.UTF-8's order moved
        across exactly such a bump
        (glibc-2.28-93.el8), so "nothing changed" here must not read as a
        clean result."""
        r = run_report(self.out_dir)
        for step in ('step1', 'step2'):
            self.assertEqual(early_one(r, step, 'same_commit')['data'],
                             {'old': NEW, 'new': NEW}, step)
        # Through flat(): the notice is one `warn()` block, wrapped at 78
        # columns, so the phrase is split across lines in the raw text.
        self.assertIn('are the same commit', flat(self.out))
        # Repeated at the bottom, where a reader who scrolled past it will
        # see it, and once: the sides and step 2 each print it, and the
        # warnings block keeps one of two identical blocks (16.168).
        self.assertEqual(summary_warnings(self.out).count(
            'are the same commit'), 1, self.out)
        # And said nowhere else in the summary, in other words (10.1).
        assert_no_deleted_block(self, self.out)

    def test_the_one_commit_notice_names_every_step_that_still_has_evidence(self):
        """The notice once said the evidence was "the node-to-node check
        and sql/c_utf8_probe.sql, nothing else". Each machine's own file
        and the measured order can show a change on this pair too. The
        summary says it with the order check's own `!!`, in its warnings,
        compared whole, so an "only" cannot come back in other words."""
        r = run_report(self.out_dir)
        d = early_one(r, 'step1', 'same_commit')['data']
        self.assertEqual((d, r['run']['route'], r['run']['word'],
                          r['step11']['state']),
                         ({'old': NEW, 'new': NEW}, 'tags', 'tags',
                          'not run'))
        self.assertEqual(summary_warnings(self.out).count(flat(
            f"!! {d['old']} and {d['new']} are the same commit. Step 2 "
            f"compares nothing: it would compare upstream source against "
            f"itself. "
            f"{g._NOTHING_COMPARED_REST.format(on='the ' + r['run']['word'])}"
            )), 1, self.out)

    def test_the_removed_none_sits_above_the_one_commit_notice(self):
        """The tags' "none" is printed on one commit compared with itself
        too, and it is the notice below it, not the section, that says
        nothing was compared: the order check's `!!`, in the warnings. This
        pins the arrangement: the notice must come after the section."""
        r = run_report(self.out_dir)
        rem = r['step2']['removed']
        self.assertEqual((rem['between'], rem['rows'], r['pair']['old'],
                          r['pair']['new']), ('tags', [], NEW, NEW))
        lines = removed_lines(self.out)
        self.assertEqual(lines[-2:], nothing_gone(
            rem['between'], r['pair']['old'], r['pair']['new']))
        summary = self.out.split('AUDIT SUMMARY')[1]
        self.assertGreater(summary.index(WARNINGS), summary.index(REMOVED))
        self.assertIn('are the same commit', summary_warnings(self.out))

    def test_the_summary_counts_without_a_shell_error(self):
        """The summary's counts in the shell were once `grep -c . FILE ||
        echo 0` (of step 2's list and of Removed, whose lines Python draws
        since 29.5c and 29.10a). grep -c prints "0" AND
        exits 1 on no match, so the fallback printed a second 0, `[ "0\\n0"
        -gt 0 ]` failed with "integer expression expected" on stderr, and the
        summary fell into the else branch -- the right one, by luck. Every
        clean run printed that error. Restore that form and this fails.
        """
        self.assertNotIn('integer expression expected', self.out)
        self.assertEqual(
            run_report(self.out_dir)['step2']['listed']['state'],
            'not compared')
        self.assertIn('none -- nothing was compared', self.out)


@needs_clone
class WrapperSameCommitSpeltTwoWays(_PrintedHeldRefuses, unittest.TestCase):
    """"The same-tag guard compared text, not commits."

    `./audit.sh glibc-2.39 ef321e23...` -- the tag and the sha this run's own
    provenance line prints for it -- is one commit compared with itself, and
    the string comparison never fired: rc 0, no "nothing was compared", and a
    summary reading "none -- no locale\'s LC_COLLATE changed". That is the
    same-tag false negative reopened by spelling. Mutation: put the
    text comparison back and this class fails.
    """

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-samesha-')
        cls.rc, cls.out = run_wrapper(NEW, EXPECTED_SHA[NEW],
                                      out_dir=cls.out_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_it_says_nothing_was_compared(self):
        self.assertEqual(self.rc, 0, self.out)
        r = run_report(self.out_dir)
        self.assertEqual(early_one(r, 'step1', 'same_commit')['data'],
                         {'old': NEW, 'new': EXPECTED_SHA[NEW]})
        self.assertIn('are the same commit', flat(self.out))
        summary = flat(self.out.split('AUDIT SUMMARY')[1])
        self.assertEqual(summary_warnings(self.out).count(
            'are the same commit'), 1, self.out)
        # Compared as text, the tag and its sha are two commits, and step 5
        # (deleted in step 9.3) printed its clean sentence over this pair
        # (false-negative-reviewer, 2026-09-30). The summary says so instead.
        # A tag and a commit are two sides, not two tags (16.183).
        self.assertEqual((r['step2']['listed']['state'], r['run']['word']),
                         ('not compared', 'sides'))
        self.assertIn(f"none -- nothing was compared: the two "
                      f"{r['run']['word']} are one commit or one source tree",
                      summary)

    def test_the_summary_calls_the_pair_two_sides(self):
        """16.183: a tag and its sha are a tag and a commit, so the summary
        names them as sides, and the order check's `!!` speaks of upstream
        commits; once each among the warnings."""
        r = run_report(self.out_dir)
        rem, run = r['step2']['removed'], r['run']
        self.assertEqual((rem['source'], rem['between'], rem['rows'],
                          r['pair']['old'], r['pair']['new']),
                         ('tags', 'sides', [], NEW, EXPECTED_SHA[NEW]))
        self.assertEqual((run['route'], run['word'], run['old_class'],
                          run['new_class']), ('tags', 'sides', 'tag',
                                              'commit'))
        self.assertEqual(removed_lines(self.out), [
            f"The {rem['between']} cannot show what your distro adds or "
            f"drops: NOT CHECKED.",
            "Pass --old-node and --new-node, each machine's file, to check "
            "it.",
            *nothing_gone(rem['between'], r['pair']['old'],
                          r['pair']['new'])])
        self.assertEqual(summary_warnings(self.out).count(
            'says nothing about an intra-major upgrade'), 1, self.out)

    def test_the_sha_is_called_a_commit(self):
        """The sha is a commit, not an upstream tag; the tag stays one
        (16.155), in the data of the `!!` for the sides read as tags."""
        i = early_one(run_report(self.out_dir), 'step1', 'sides_read_as_tags')
        self.assertEqual(i['data'], {'refs': [NEW, EXPECTED_SHA[NEW]],
                                     'classes': ['tag', 'commit'],
                                     'ask': 'build'})
        self.assertNotIn('they are upstream tags', flat(self.out))
        # Step 2 says the same of the pair, two screens below.
        self.assertEqual(Step2Report(step_text(self.out, 2)).nothing,
                         'the two sides are one commit.')

    def test_postgresql_warns_about_none_of_one_commit(self):
        """The sha's version is read from version.h at that commit, as the
        tag's is (16.166): one version, so the `!!`."""
        assert_collation_version(self, self.out,
                                 run_report(self.out_dir), '2.39', '2.39')


@needs_clone
class WrapperDirectionUndetermined(unittest.TestCase):
    """The fourth state of the pair: neither commit is an ancestor of the
    other, and the newest glibc tag behind each one does not order them either
    -- a master snapshot against a backport branch off the same release, say.
    The wrapper cannot be pointed at a fabricated clone, so the order
    check's words are stood in for by a `python3` shim, and every other
    invocation goes to the real interpreter: words a run can hold are
    written over the ones the sides wrote into the run's database, as the
    sides would have written them; answers no run's database can hold
    (a word outside its set, or a pair's word missing, extra or not the
    one class_word draws) are given for its reader (order-words); or git's
    answer about the pair, to the sides and to step 2 alike (git_says).
    Silence here would read as "the direction was checked and is
    fine"."""

    def setUp(self):
        self.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-undet-')
        self.addCleanup(shutil.rmtree, self.out_dir, ignore_errors=True)
        self.env = self.shim("'undetermined none tag tag tags'", stored=True)

    def shim(self, answer, stored=False):
        """PATH with a python3 that stands in for the order check's words:
        STORED, the four of `answer` written over those the sides wrote
        into the run's database (its reader then gives them with the
        pair's word), the run stopped when the sides wrote none; else
        `answer` given for its reader (order-words)."""
        import sys
        shim_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-undetshim-')
        self.addCleanup(shutil.rmtree, shim_dir, ignore_errors=True)
        shim = os.path.join(shim_dir, 'python3')
        if stored:
            words = ' '.join(answer.strip("'").split()[:4])
            put = ("import os, sqlite3, sys; c = sqlite3.connect("
                   "os.environ['PG_GLIBC_AUDIT_RUN_DB']); n = c.execute("
                   "'UPDATE run SET ord = ?, nothing_compared = ?, "
                   "old_class = ?, new_class = ? WHERE ord IS NOT NULL', "
                   "sys.argv[1:]).rowcount; c.commit(); "
                   "sys.exit(0 if n == 1 else 'the sides wrote no order "
                   "words to stand in for')")
            case = ('    if [ "$2" = sides ]; then '
                    f'"{sys.executable}" "$@" || exit $?; '
                    f'exec "{sys.executable}" -c "{put}" {words}; fi ;;\n')
        else:
            case = (f'    if [ "$2" = order-words ]; then echo {answer}; '
                    'exit 0; fi ;;\n')
        with open(shim, 'w', encoding='utf-8') as fh:
            fh.write('#!/bin/sh\n'
                     'case "$1" in\n'
                     '  *glibc_locale_data.py)\n'
                     + case +
                     'esac\n'
                     f'exec "{sys.executable}" "$@"\n')
        os.chmod(shim, 0o755)
        return {'PATH': shim_dir + os.pathsep + os.environ.get('PATH', '')}

    DETAIL = (f'the new commit {NEW} does not descend from the old one '
              f'{OLD}, nor the other way round')

    def git_says(self, order, nothing):
        """PATH with a python3 that runs the sides and step 2 with ORDER and
        NOTHING as what git answers of the pair (glibc_locale_data.
        pair_order, nothing_compared), whatever it is."""
        import sys
        d = tempfile.mkdtemp(prefix='pg-glibc-wrapper-gitsays-')
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, 'says.py'), 'w', encoding='utf-8') as fh:
            fh.write(f'''import os, sys
sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(sys.argv[0])
import glibc_locale_data as g
g.pair_order = lambda *a: ({order!r}, {self.DETAIL!r})
g.nothing_compared = lambda *a: {nothing!r}
if sys.argv[0].endswith('glibc_locale_data.py'):
    sys.exit(g._main(sys.argv[1:]))
import filter_lc_collate_changes as f
sys.exit(f.main(sys.argv[1:]))
''')
        shim = os.path.join(d, 'python3')
        with open(shim, 'w', encoding='utf-8') as fh:
            fh.write('#!/bin/sh\n'
                     'case "$1" in\n'
                     '  *glibc_locale_data.py|*filter_lc_collate_changes.py)\n'
                     f'    exec "{sys.executable}" "{d}/says.py" "$@" ;;\n'
                     'esac\n'
                     f'exec "{sys.executable}" "$@"\n')
        os.chmod(shim, 0o755)
        return {'PATH': d + os.pathsep + os.environ.get('PATH', '')}

    def test_step_2_and_the_run_apart_stop_it(self):
        """What the run holds of whether anything is compared is the sides'
        answer, and step 2 asks git again: with another in its place, a run
        of one commit that says two were compared, step 2 stops, and no
        summary says that nothing it compared differs."""
        rc, out = run_wrapper(NEW, NEW, out_dir=self.out_dir,
                              env_extra=self.env)
        self.assertEqual(rc, 2, out)
        self.assertIn("error: cannot record step 2's rules: ", out)
        self.assertNotIn('AUDIT SUMMARY', out)

    def test_an_unrecognised_state_stops_the_run(self):
        """The branch that keeps the four states honest: a word the wrapper
        does not know means the check did not answer, and "the pair is in
        order" is the assumption that runs the audit against the wrong tag.
        Each of the first two words, apart."""
        for answer, said in (('perhaps none', "answered 'perhaps'"),
                             ('forward perhaps', "answered 'forward perhaps', "
                                                 "whose second word"),
                             ('forward', "answered 'forward', whose second "
                                         "word")):
            with self.subTest(answer=answer):
                rc, out = run_wrapper(NEW, NEW, out_dir=self.out_dir,
                                      env_extra=self.shim(repr(answer)))
                self.assertNotEqual(rc, 0)
                self.assertIn(said, out)
                self.assertNotIn('AUDIT SUMMARY', out)

    def test_the_sides_words_are_checked(self):
        """16.183: after its two words the order check's words, as audit.sh
        reads them back (order-words), give each side's class and the
        pair's word, which the summary's sentences use. Three words out of
        place, one too few or one too many stop the run, after the checks
        of the first two."""
        for answer in ('forward none tags tag tags', 'forward none tag tag',
                       'forward none tag commit tags',
                       'forward none tag tag tags more'):
            with self.subTest(answer=answer):
                rc, out = run_wrapper(NEW, NEW, out_dir=self.out_dir,
                                      env_extra=self.shim(repr(answer)))
                self.assertNotEqual(rc, 0)
                self.assertIn(f"answered '{answer}', whose last three words",
                              out)
                self.assertNotIn('AUDIT SUMMARY', out)

    def test_one_tree_git_cannot_order_compares_nothing(self):
        """Two commits of one source tree that neither descends from the
        other, as a master commit and the same patch on a wip branch are in
        the clone (158e939a and 42f22e7c). Both states are said:
        the direction was not established, and nothing was compared -- the
        summary's step 2 list must not call the empty list a real result
        (false-negative-reviewer, round 1 of 7.1, of step 3's notice then).
        """
        rc, out = run_wrapper(OLD, NEW, out_dir=self.out_dir,
                              env_extra=self.git_says('undetermined', 'tree'))
        self.assertEqual(rc, 0, out)
        # audit.sh's own decision: the line never calls the empty list a
        # result. What the pair is, and that its direction is not known,
        # the steps' `!!` say.
        r = run_report(self.out_dir)
        for step in ('step1', 'step2'):
            self.assertEqual([(i['kind'], i['data']) for i in
                              r['warnings'][step]['items'][:2]], [
                ('same_tree', {'old': OLD, 'new': NEW}),
                ('direction_undetermined', {'old': OLD, 'new': NEW,
                                            'detail': self.DETAIL})])
        self.assertEqual((r['run']['nothing_compared'],
                          r['step2']['listed']['state'], r['run']['word']),
                         ('tree', 'not compared', 'tags'))
        # The order check's four words as the run holds them
        # (scripts/run_store.py), and the order as its report reads it.
        import run_store
        f = run_store.read(os.path.join(
            self.out_dir, f'run.{pair_slug(OLD, NEW)}.sqlite'))
        self.assertEqual((f.order, f.nothing_compared, f.old_class,
                          f.new_class), ('undetermined', 'tree', 'tag', 'tag'))
        self.assertEqual(r['run']['order'], 'undetermined')
        self.assertEqual(summary_block(out, REINDEX),
                         nothing_compared_lines(r['run']['word']))
        assert_no_deleted_block(self, out)


@needs_clone
class WrapperRefusesBadInput(unittest.TestCase):
    """The failure modes that would otherwise produce a clean-looking audit."""

    def setUp(self):
        self.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-bad-')
        self.addCleanup(shutil.rmtree, self.out_dir, ignore_errors=True)

    def test_bogus_tag_fails_and_prints_no_summary(self):
        """Non-zero means a real error. A summary here would be a lie."""
        rc, out = run_wrapper(OLD, 'glibc-9.99-nope', out_dir=self.out_dir)
        self.assertEqual(rc, 2, out)
        # By its message: every refusal of audit.sh exits 2.
        self.assertIn("error: unknown git ref 'glibc-9.99-nope' even after "
                      "fetching tags", out)
        self.assertNotIn('Tag provenance', out)
        self.assertNotIn('== STEP 2', out)
        self.assertNotIn('AUDIT SUMMARY', out)

    def python3_saying(self, version):
        """PATH with a python3 that prints `version` for audit.sh's version
        question and runs the real interpreter for everything else."""
        import sys
        d = tempfile.mkdtemp(prefix='pg-glibc-wrapper-py-')
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        shim = os.path.join(d, 'python3')
        with open(shim, 'w', encoding='utf-8') as fh:
            fh.write('#!/bin/sh\n'
                     'case "$2" in *sys.version_info*) '
                     + (f'echo {version}; exit 0' if version else 'exit 1')
                     + ' ;; esac\n'
                     f'exec {sys.executable} "$@"\n')
        os.chmod(shim, 0o755)
        return {'PATH': d + os.pathsep + os.environ['PATH']}

    def test_a_python3_older_than_3_7_is_refused_first(self):
        """The steps need 3.7; an older python3 stopped the first of them
        with a traceback (2.28). Refused before anything runs, by its
        message, and nothing after it: the pair given is refused right
        after the check, so a run that printed the message and went on
        would print that refusal too. 3.7 and 3.10 (not a string order)
        pass and reach it; a version that cannot be read, and a python3 that
        does not run, are each said so."""
        later = 'error: --old-node and --new-node go together'
        for version, said in (
                ('3.6', 'error: audit.sh needs python3 3.7 or newer; '
                        'python3 here is 3.6'),
                ('2.7', 'error: audit.sh needs python3 3.7 or newer; '
                        'python3 here is 2.7'),
                ('x', "error: could not read python3's version ('x')"),
                (None, 'error: python3 did not run here; audit.sh needs '
                       'python3 3.7 or newer'),
                ('3.7', later), ('3.10', later)):
            with self.subTest(version=version):
                rc, out = run_wrapper(OLD, MID, '--old-node', 'x',
                                      out_dir=self.out_dir,
                                      env_extra=self.python3_saying(version))
                self.assertEqual(rc, 2, out)
                self.assertEqual(flat(out).count('error:'), 1, out)
                self.assertIn(said, flat(out))

    def test_wrong_argc_is_exit_2(self):
        rc, out = run_wrapper(OLD, out_dir=self.out_dir)
        self.assertEqual(rc, 2)
        self.assertIn('usage:', out)

    def test_the_usage_claims_no_single_step_for_C_UTF_8(self):
        """The usage text once called step 8 "the only source-level evidence
        there is about C.UTF-8". Compared whole, so no such claim comes back
        in other words."""
        rc, out = run_wrapper(OLD, out_dir=self.out_dir)
        self.assertEqual(rc, 2)
        script = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'audit.sh')
        self.assertEqual(out.replace(script, 'audit.sh').rstrip('\n')
                         .split('\n'), USAGE)

    def test_a_reversed_pair_is_refused_before_any_summary(self):
        """"Nothing stopped a reversed pair." Reversed, every step ran to
        the end, and step 2 reported a locale DELETED in the real upgrade as an
        addition it did not analyse.
        Nothing in the output said which direction it had been given."""
        rc, out = run_wrapper(MID, OLD, out_dir=self.out_dir)
        self.assertEqual(rc, 2, out)
        self.assertNotIn('AUDIT SUMMARY', out)
        self.assertIn('This pair is REVERSED', flat(out))
        self.assertIn('Every step takes <old_tag> <new_tag>', flat(out))
        self.assertIn('Swap the arguments', flat(out))
        # The refusal once told the reader to pass --allow-reverse, which
        # audit.sh refuses as an unknown argument (the next test).
        self.assertNotIn('--allow-reverse', out)

    def test_the_wrapper_offers_no_way_to_run_a_reversed_pair(self):
        """A reversed audit answers no question of the method, so no option
        runs one: a flag for it is refused as unknown, never ignored."""
        rc, out = run_wrapper(MID, OLD, '--allow-reverse',
                              out_dir=self.out_dir)
        self.assertEqual(rc, 2, out)
        self.assertIn("unknown argument '--allow-reverse'", out)
        self.assertNotIn('AUDIT SUMMARY', out)

    def test_the_folder_and_build_id_options_are_gone(self):
        """--*-locales-dir and --*-build-id fed steps 6 to 8, deleted in
        step 9.4b, and --*-order took a plain measurement, deleted in step
        11.1: each is refused as an unknown argument, before anything runs,
        never taken for an option that still exists."""
        for opt in ('--old-locales-dir', '--new-locales-dir',
                    '--old-build-id', '--new-build-id',
                    '--old-order', '--new-order'):
            with self.subTest(opt=opt):
                rc, out = run_wrapper(OLD, MID, opt, 'x',
                                      out_dir=self.out_dir)
                self.assertEqual(rc, 2, out)
                self.assertIn(f"error: unknown argument '{opt}'", out)
                self.assertNotIn(COMPARED_BANNER, out)
                self.assertNotIn('Tag provenance', out)

    def test_an_option_without_a_value_says_so(self):
        """An option as the last word on the line died in `shift 2` under
        `set -e`: exit 1, no message at all. An empty value is refused for
        the same reason -- it leaves the variable unset, which is
        indistinguishable from never having asked for it."""
        options = ('--old-node', '--new-node')
        # Every branch of the case, not one of them: a branch once asserted
        # by nothing let a mutation to it leave the suite green.
        cases = [(opt,) for opt in options] + [(opt, '') for opt in options]
        for tail in cases:
            with self.subTest(args=tail):
                rc, out = run_wrapper(OLD, MID, *tail, out_dir=self.out_dir)
                self.assertEqual(rc, 2, out)
                self.assertIn(f'error: {tail[0]} needs a value', out)
                self.assertIn('usage:', out)



    def test_step_2_rewrites_the_list_so_a_seed_cannot_survive(self):
        """The protection on the list file step 2 writes for the pair.

        audit.sh removes step2_changed_collate.<pair>.txt before step 2
        runs, and step 2 writes it unconditionally for the pair being
        audited, so nothing a previous run or another process left there
        stays in it. Revert the write and this fails: the run stops at
        audit.sh's check after step 2. Revert the removal too and the
        seeded line survives into the file. The run's text does not show
        it, and cannot: since 29.5c the summary draws the list from the
        run's database and never reads the file. (Until step 9.2 these
        names became step 3's argv, and audit.sh also refused anything
        that was not a locale file name.)
        """
        import glibc_locale_data as g
        os.makedirs(self.out_dir, exist_ok=True)
        paths = [os.path.join(self.out_dir,
                              f'step2_{kind}.{g.pair_slug(NEW, NEW)}.txt')
                 for kind in ('changed_collate',)]
        for path in paths:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write('--repo /nonexistent/elsewhere\n')
        rc, out = run_wrapper(NEW, NEW, out_dir=self.out_dir)
        self.assertEqual(rc, 0, out)
        for path in paths:
            with self.subTest(os.path.basename(path)):
                with open(path, encoding='utf-8') as fh:
                    self.assertNotIn('nonexistent', fh.read())
        self.assertNotIn('/nonexistent/elsewhere', out)

    def test_a_stale_step_3_list_is_not_summarised(self):
        """The bug this project already removed once, in a new place.

        step3_affected_locales.txt is named for no particular pair, nor is
        step 1's changed_locales.txt, so a
        leftover from a different audit sits where the summary reads. Seed it,
        then audit a pair that finds nothing: the stale locale must not appear
        as this pair's answer.

        Since step 9.2 no step writes it and the summary does not read it;
        audit.sh still removes it up front, so a list an earlier version
        left there is gone after the run. The same for changed_locales.txt
        since step 9.5, for step2_keyed_locales.<pair>.txt since step
        12.4, for step2_rules.<pair>.json since 29.5a, for
        step2_character_sets.<pair>.json and step2_transliteration.<pair>.json
        since 29.5b, for step2_rules_by_name.<pair>.json and
        step2_not_compared.<pair>.txt since 29.5c, for
        step2.<pair>.warnings.jsonl since 29.5d, for
        measured_order_verdicts.<pair>.json since 29.6a-1, for
        step11.<pair>.data.json and its .partial since 29.6c, and for
        step11.<pair>.warnings.jsonl since 29.6d.
        """
        os.makedirs(self.out_dir, exist_ok=True)
        stale = os.path.join(self.out_dir, 'step3_affected_locales.txt')
        with open(stale, 'w', encoding='utf-8') as fh:
            fh.write('no_SUCH_locale\n')
        changed = os.path.join(self.out_dir, 'changed_locales.txt')
        with open(changed, 'w', encoding='utf-8') as fh:
            fh.write('localedata/locales/no_SUCH_locale\n')
        keyed = os.path.join(self.out_dir, 'step2_keyed_locales.'
                             + pair_slug(NEW, NEW) + '.txt')
        with open(keyed, 'w', encoding='utf-8') as fh:
            fh.write('no_SUCH_locale\n')
        rules = os.path.join(self.out_dir, 'step2_rules.'
                             + pair_slug(NEW, NEW) + '.json')
        with open(rules, 'w', encoding='utf-8') as fh:
            fh.write('{"state": "no_SUCH_locale"}\n')
        charmaps = [os.path.join(self.out_dir, f'step2_{k}.'
                                 + pair_slug(NEW, NEW) + '.json')
                    for k in ('character_sets', 'transliteration')]
        for path in charmaps:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write('{"state": "no_SUCH_locale"}\n')
        # Step 2's `!!` as data, written until 29.5d; removed by audit.sh's
        # glob of every step's warnings file.
        warned = os.path.join(self.out_dir, 'step2.' + pair_slug(NEW, NEW)
                              + '.warnings.jsonl')
        with open(warned, 'w', encoding='utf-8') as fh:
            fh.write('{"kind": "no_SUCH_locale"}\n')
        # Step 11's, written until 29.6d, which audit.sh no longer names:
        # removed by the same glob.
        warned11 = os.path.join(self.out_dir, 'step11.'
                                + pair_slug(NEW, NEW) + '.warnings.jsonl')
        with open(warned11, 'w', encoding='utf-8') as fh:
            fh.write('{"kind": "no_SUCH_locale"}\n')
        by_name = os.path.join(self.out_dir, 'step2_rules_by_name.'
                               + pair_slug(NEW, NEW) + '.json')
        with open(by_name, 'w', encoding='utf-8') as fh:
            fh.write('{"names": ["no_SUCH_locale"]}\n')
        apart = os.path.join(self.out_dir, 'step2_not_compared.'
                             + pair_slug(NEW, NEW) + '.txt')
        with open(apart, 'w', encoding='utf-8') as fh:
            fh.write('no_SUCH_locale\n')
        # And step 11's list of characters, which a run given no measurements
        # never writes: only audit.sh's removal up front clears it, since
        # locale_order.py, which removes it too, does not run.
        listed = os.path.join(self.out_dir, 'measured_order_characters.'
                              + pair_slug(NEW, NEW) + '.tsv')
        # And the data file step 11 wrote until 29.6c, and one a run cut
        # short left half written, which nothing writes now: only
        # audit.sh's removal up front clears them.
        data = os.path.join(self.out_dir, 'step11.' + pair_slug(NEW, NEW)
                            + '.data.json')
        # And the verdicts file step 11 wrote until 29.6a-1, which nothing
        # writes now: only audit.sh's removal up front clears it.
        verdicts = os.path.join(self.out_dir, 'measured_order_verdicts.'
                                + pair_slug(NEW, NEW) + '.json')
        # And the lists, the characters file and the page a run killed outright
        # left half written.
        half = [os.path.join(self.out_dir, name + '.partial') for name in (
            f'step2_changed_collate.{pair_slug(NEW, NEW)}.txt',
            f'step2_removed_locales.{pair_slug(NEW, NEW)}.txt',
            f'step2_rules_characters.{pair_slug(NEW, NEW)}.tsv',
            f'measured_order_characters.{pair_slug(NEW, NEW)}.tsv',
            f'report.{pair_slug(NEW, NEW)}.html')]
        for path in (listed, data, data + '.partial', verdicts, *half):
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write('left by an earlier run\n')
        # And its SQL files, one per database encoding, and one a run cut
        # short left half written.
        sql = [os.path.join(self.out_dir, 'measured_order_confirm.'
                            + pair_slug(NEW, NEW) + f'.{enc}')
               for enc in ('UTF8.sql', 'LATIN1.sql', 'EUC_JP.sql',
                           'LATIN9.sql.partial')]
        # Not those of another pair of the same old side whose new side is
        # this one's with ".N" after it, as builds are named (16.109).
        other = [os.path.join(self.out_dir, 'measured_order_confirm.'
                              + pair_slug(NEW, NEW + '.4') + f'.{enc}.sql')
                 for enc in ('UTF8', 'LATIN1')]
        for path in sql + other:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write('left by an earlier run\n')
        rc, out = run_wrapper(NEW, NEW, out_dir=self.out_dir)
        self.assertEqual(rc, 0, out)
        self.assertNotIn('no_SUCH_locale', out)
        self.assertFalse(os.path.exists(stale))
        self.assertFalse(os.path.exists(changed))
        self.assertFalse(os.path.exists(keyed))
        self.assertFalse(os.path.exists(rules))
        self.assertFalse(os.path.exists(warned))
        self.assertFalse(os.path.exists(warned11))
        self.assertEqual([x for x in charmaps if os.path.exists(x)], [])
        self.assertFalse(os.path.exists(by_name))
        self.assertFalse(os.path.exists(apart))
        self.assertFalse(os.path.exists(listed))
        self.assertFalse(os.path.exists(data))
        self.assertFalse(os.path.exists(data + '.partial'))
        self.assertFalse(os.path.exists(verdicts))
        self.assertEqual([x for x in sql + half if os.path.exists(x)], [])
        self.assertEqual([x for x in other if os.path.exists(x)], other)


@needs_clone
class WrapperTagsRemoveALocale(_PrintedHeldRefuses, unittest.TestCase):
    """Tags only, over the one published pair whose tags remove a locale
    file: aa_ER@saaho, renamed to ssy_ER at 2.39. Step 2 printed the rename
    in its own output and the summary never named it."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-tagsgone-')
        cls.rc, cls.out = run_wrapper(MID, NEW, out_dir=cls.out_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_prints_the_published_example_whole(self):
        """examples/rhel9-to-rhel10-tags-only.txt is this run's output."""
        self.assertEqual(self.rc, 0, self.out)
        assert_prints_the_example(self, self.out, self.out_dir,
                                  'rhel9-to-rhel10-tags-only.txt')

    def test_the_removed_list_file_is_held_to_the_runs_data(self):
        """The file the summary points to, which it no longer reads: one
        that names one file less or one more, gives the rename as a
        deletion or names other sides is refused (removed_held); so is a
        summary printed where the data has none of it."""
        r = run_report(self.out_dir)
        path = report_path(self.out_dir)
        [listed] = glob.glob(os.path.join(self.out_dir,
                                          'step2_removed_locales.*.txt'))
        with open(listed, encoding='utf-8') as fh:
            text = fh.read()
        self.addCleanup(self.put, listed, text)
        head = f'# locale files at {MID} and not at {NEW}\n'
        row = 'aa_ER@saaho (renamed to ssy_ER)\n'
        self.assertEqual(text, head + row)
        for name, changed in (
                ('one less', head), ('one more', text + 'xx_YY (deleted)\n'),
                ('a rename as a deletion', head + 'aa_ER@saaho (deleted)\n'),
                ('other sides', head.replace(MID, OLD) + row)):
            with self.subTest(name):
                self.put(listed, changed)
                with self.assertRaisesRegex(AssertionError,
                                            'the removed list file'):
                    printed_held(self.out, r, self.out_dir, path)
        self.put(listed, text)
        printed_held(self.out, r, self.out_dir, path)
        gone = copy.deepcopy(r)
        gone['step2']['removed'] = {'state': 'not reported', 'why': 'x'}
        with self.assertRaisesRegex(AssertionError, 'but audit.sh went on'):
            printed_held(self.out, gone, self.out_dir, path)

    @staticmethod
    def put(path, text):
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)

    def test_the_rename_away_is_named_with_where_it_went(self):
        self.assertEqual(self.rc, 0, self.out)
        r = run_report(self.out_dir)
        rem = r['step2']['removed']
        self.assertEqual((rem['source'], rem['between'], r['pair']['new']),
                         ('tags', 'tags', NEW))
        self.assertEqual(rem['rows'], [{'name': 'aa_ER@saaho',
                                        'how': 'renamed', 'to': 'ssy_ER'}])
        lines = removed_lines(self.out)
        self.assertEqual(lines[0], f"The {rem['between']} cannot show what "
                         f"your distro adds or drops: NOT CHECKED.")
        at = lines.index(f"Between the {rem['between']}, gone at "
                         f"{r['pair']['new']}:")
        m = re.fullmatch(r'\((\d+) name\(s\); full list: (\S+)\)',
                         lines[at + 1 + len(rem['rows'])])
        self.assertIsNotNone(m, lines)
        self.assertEqual(m.group(2), os.path.join(
            self.out_dir, f'step2_removed_locales.{pair_slug(MID, NEW)}.txt'))
        self.assertNotIn('none', ' '.join(lines))


class _PrintsTheMachinesExample(_PrintedHeldRefuses):
    """16.45: the example run with both machines' recorded files, whole.

    The files are given as the example gives them, relative to the
    checkout ("Machines' files, as given" prints them as typed). They hold
    the trees of the three fixture builds, which _harness.fill_reader_cache
    reads, so this run finds the reader's answers already kept."""
    sides = ()
    example = ''

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-example-')
        old, new, old_file, new_file = cls.sides
        cls.rc, cls.out = run_wrapper(
            old, new, '--old-node', f'tests/locale_order/{old_file}',
            '--new-node', f'tests/locale_order/{new_file}',
            out_dir=cls.out_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_prints_the_published_example_whole(self):
        self.assertEqual(self.rc, 0, self.out)
        assert_prints_the_example(self, self.out, self.out_dir, self.example)

    def test_step_11_of_the_page_held_to_the_database(self):
        """_harness.check_step11_counts, which check_report runs on every
        audit.sh run that reaches its summary: step 11's verdicts, findings
        and checks of the page's data are what the run's database gives (its
        rows, and what is drawn from them), each refused changed, a count
        changed to a number of another type too; SQL files not asked for,
        refused; step 11 not reported in a run that reached its
        summary, refused; verdicts in a database of a run whose report says
        step 11 did not run, refused; and so is a report printed by a run
        whose database holds no verdicts."""
        import _harness
        import report_data
        [name] = [n for n in os.listdir(self.out_dir)
                  if n.startswith('report.') and n.endswith('.html')]
        path = os.path.join(self.out_dir, name)
        r = read_page_data(path)
        _harness.check_step11_counts(r, self.out, self.out_dir, path)
        for part, change, holder in (
                ('verdicts', lambda s: s['verdicts'].popitem(),
                 "the run's database gives"),
                ('findings', lambda s: s['findings']['groups'].pop(),
                 "the run's database gives"),
                ('checks', lambda s: s['checks']['money'].update(
                    compared=s['checks']['money']['compared'] + 1),
                 "the run's database gives"),
                # The same count, as a number of another type.
                ('checks', lambda s: s['checks']['money'].update(
                    compared=float(s['checks']['money']['compared'])),
                 "the run's database gives")):
            bad = copy.deepcopy(r)
            change(bad['step11'])
            # The message quotes both sides, megabytes for the findings:
            # read plainly, never by a pattern that backtracks over them.
            with self.subTest(part=part):
                with self.assertRaises(AssertionError) as e:
                    _harness.check_step11_counts(bad, self.out,
                                                 self.out_dir, path)
                said = str(e.exception)
                self.assertTrue(said.startswith(f'{path}: step 11 {part} '),
                                said[:200])
                self.assertIn(holder, said)
        with self.assertRaisesRegex(AssertionError, "step 11 is 'not "
                                    "reported', but audit.sh reached its "
                                    'summary'):
            _harness.check_step11_counts(
                dict(r, step11={'state': 'not reported', 'why': 'x'}),
                self.out, self.out_dir, path)
        from unittest import mock
        real = report_data.step11_stored
        with mock.patch.object(
                report_data, 'step11_stored',
                lambda db: dict(real(db), sql={'state': 'not asked'})):
            with self.assertRaisesRegex(AssertionError, "step 11's SQL files "
                                        "'not asked', but audit.sh always "
                                        'asks for them'):
                _harness.check_step11_counts(r, self.out, self.out_dir, path)
        slug = name[len('report.'):-len('.html')]
        alone = tempfile.mkdtemp(prefix='pg-glibc-s11-')
        self.addCleanup(shutil.rmtree, alone)
        shutil.copy(os.path.join(self.out_dir, f'run.{slug}.sqlite'), alone)
        with self.assertRaisesRegex(AssertionError, 'step 11 wrote its '
                                    'verdicts, but did not run'):
            _harness.check_step11_counts(
                dict(r, step11={'state': 'not run'}), self.out, alone,
                os.path.join(alone, name))
        import sqlite3
        bare = os.path.join(tempfile.mkdtemp(prefix='pg-glibc-s11-'), 'out')
        self.addCleanup(shutil.rmtree, os.path.dirname(bare))
        shutil.copytree(self.out_dir, bare)
        c = sqlite3.connect(os.path.join(bare, f'run.{slug}.sqlite'))
        for table in ('verdict', 'step11', 'change_group',
                      'change_locale', 'change_finding', 'check_part',
                      'check_line', 'step11_output', 'sql_state',
                      'table_test', 'charmap_byte', 'ctype_initcap'):
            c.execute(f'DELETE FROM {table}')
        # Its `!!`, rows of `warning` beside steps 1 and 2's.
        c.execute('DELETE FROM warning WHERE step = 11')
        c.commit()
        c.close()
        with self.assertRaisesRegex(AssertionError, 'step 11 printed its '
                                    'report and wrote no verdicts'):
            _harness.check_step11_counts(r, self.out, bare,
                                         os.path.join(bare, name))

    def test_a_step_11_warnings_file_in_the_folder_is_refused(self):
        """_harness.check_step11_warnings, which check_report runs on every
        audit.sh run that reaches its summary: audit.sh names no file for
        step 11's `!!` (they are drawn from the run's database), so one in
        the run's folder, even empty (as audit.sh's `: >` made it until
        29.6d), is refused; the same folder without it is not."""
        import _harness
        [name] = [n for n in os.listdir(self.out_dir)
                  if n.startswith('report.') and n.endswith('.html')]
        r = read_page_data(os.path.join(self.out_dir, name))
        slug = name[len('report.'):-len('.html')]
        folder = os.path.join(tempfile.mkdtemp(prefix='pg-glibc-s11w-'),
                              'out')
        self.addCleanup(shutil.rmtree, os.path.dirname(folder))
        shutil.copytree(self.out_dir, folder)
        path = os.path.join(folder, name)
        _harness.check_step11_warnings(r, self.out, folder, path)
        f = os.path.join(folder, f'step11.{slug}.warnings.jsonl')
        open(f, 'w', encoding='utf-8').close()
        with self.assertRaisesRegex(AssertionError, f'^{re.escape(f)} is '
                                    'there: audit.sh names no such file$'):
            _harness.check_step11_warnings(r, self.out, folder, path)

    def kept(self):
        """What the run wrote of step 11 (_harness.step11_kept), its one
        pair named by its page."""
        [name] = [n for n in os.listdir(self.out_dir)
                  if n.startswith('report.') and n.endswith('.html')]
        return step11_kept(self.out_dir, name[len('report.'):-len('.html')])


@needs_clone
class PrintsTheRhel8ToRhel9Example(_PrintsTheMachinesExample,
                                   unittest.TestCase):
    sides = (OLD, MID, 'rhel8.extract.tar.gz', 'rhel9.extract.tar.gz')
    example = 'rhel8-to-rhel9-audit-output.txt'

    def test_step_11s_answer_as_data(self):
        """The one run of the two machines' whole files, with their
        charmaps: what step 11 wrote of it, as its text says (which
        check_report holds to it)."""
        self.assertEqual(self.rc, 0, self.out[-2000:])
        k = self.kept()
        d = k['data']
        self.assertEqual(step11_verdicts(k, 'changed'), CHANGED_8_TO_9)
        self.assertEqual(set(step11_groups(k)), CHANGED_8_TO_9)
        self.assertEqual({x: y for x, y in k['counts'].items()
                          if x not in ('machines', 'state')},
                         {'changed': 14, 'unchanged': 851,
                          'unchanged_as_far_as_measured': 0,
                          'not_measured': 0, 'refused': 0, 'only_old': 2,
                          'only_new': 4})
        self.assertEqual(step11_verdicts(k, 'only old'),
                         {'en_US.utf8@ampm', 'en_US@ampm'})
        self.assertEqual(step11_verdicts(k, 'only new'),
                         {'ckb_IQ', 'ckb_IQ.utf8', 'mnw_MM', 'mnw_MM.utf8'})
        # Both machines' charmaps read: checked, no `!!` on them.
        self.assertEqual(d['checks']['charmaps'],
                         {'state': 'checked', 'checked': 14, 'by_table': 849,
                          'builtin': ['C', 'POSIX']})
        self.assertEqual(step11_warned(k), [
            'not_on_new_machine', 'use_error_new', 'use_error_any_db',
            'use_error_partial', 'use_wrong_result',
            'ctype_characters_changed', 'euc_ascii_same', 'other_encoding',
            'closing'])
        self.assertEqual(d['sql']['state'], 'written')
        self.assertEqual([(x['encoding'], x['tests'])
                          for x in d['sql']['files']],
                         [('LATIN1', 10), ('LATIN9', 12), ('UTF8', 48762)])
        [group] = d['checks']['ctype']['character_groups']
        self.assertEqual((len(group['names']),
                          sum(len(c['chars']) for c in group['changes']),
                          sum(len(c['chars']) for c in group['changes']
                              if c['classified'])), (486, 6525, 40))

    def test_the_cross_says_what_step_2_settled_of_c_utf8(self):
        """16.322: step 2's character set check finds a character C's rules
        name changed in UTF-8 and leaves C.utf8 out of its own list, since
        step 2 lists it already (its rules differ); the cross with step 11
        still says what it found, and of no locale it did not find."""
        self.assertEqual(self.rc, 0, self.out[-2000:])
        self.assertIn('C.utf8 (UTF-8): 1546 characters, named in C',
                      flat(step_text(self.out, 2)))
        got, alone = rules_beside(self.out)
        by_name = {name: line for names, line in got.items()
                   for name in names}
        self.assertEqual(by_name['C.utf8'],
                         'the order changes, and so do its rules (step 2); a '
                         "character its file's rules name changed in a "
                         'charmap (step 2)')
        self.assertEqual([n for n, line in by_name.items()
                          if 'charmap' in line], ['C.utf8'])

    def test_a_character_is_never_cut_from_its_code_point(self):
        """In what a sort table names "among them", in step 11's report and
        in the summary, a character and its "(U+...)" stay on one line
        (16.337): no line under the paragraph's first starts with one."""
        lines = self.out.split('\n')
        paragraphs = 0
        for i, line in enumerate(lines):
            if 'its compiled sort table changed' not in line:
                continue
            paragraphs += 1
            more = ' ' * (len(line) - len(line.lstrip()) + 2)
            for x in lines[i + 1:]:
                if not (len(x) > len(more) and x.startswith(more)
                        and x[len(more)] != " "):
                    break
                self.assertFalse(x.lstrip().startswith('(U+'), (line, x))
        self.assertGreaterEqual(paragraphs, 4)


@needs_clone
class PrintsTheRhel9ToRhel10Example(_PrintsTheMachinesExample,
                                    unittest.TestCase):
    sides = (MID, NEW, 'rhel9.extract.tar.gz', 'rhel10.extract.tar.gz')
    example = 'rhel9-to-rhel10-audit-output.txt'

    def test_step_11s_answer_as_data(self):
        """The one run of the two machines' whole files, with their
        charmaps: what step 11 wrote of it, as its text says (which
        check_report holds to it)."""
        self.assertEqual(self.rc, 0, self.out[-2000:])
        k = self.kept()
        d = k['data']
        self.assertEqual(step11_verdicts(k, 'changed'), CHANGED_9_TO_10)
        self.assertEqual(set(step11_groups(k)), CHANGED_9_TO_10)
        self.assertEqual({x: y for x, y in k['counts'].items()
                          if x not in ('machines', 'state')},
                         {'changed': 4, 'unchanged': 863,
                          'unchanged_as_far_as_measured': 0,
                          'not_measured': 0, 'refused': 0, 'only_old': 2,
                          'only_new': 18})
        self.assertEqual(step11_verdicts(k, 'only old'),
                         {'aa_ER.utf8@saaho', 'aa_ER@saaho'})
        self.assertEqual(len(step11_verdicts(k, 'only new')), 18)
        self.assertEqual(d['checks']['charmaps'],
                         {'state': 'checked', 'checked': 4, 'by_table': 861,
                          'builtin': ['C', 'POSIX']})
        self.assertEqual(step11_warned(k), [
            'not_on_new_machine', 'use_error_both', 'use_error_any_db',
            'ctype_characters_changed', 'euc_ascii_same', 'other_encoding',
            'closing'])
        self.assertEqual(d['sql']['state'], 'written')
        self.assertEqual([(x['encoding'], x['tests'])
                          for x in d['sql']['files']], [('UTF8', 44936)])
        [group] = d['checks']['ctype']['character_groups']
        self.assertEqual((len(group['names']),
                          sum(len(c['chars']) for c in group['changes']),
                          sum(len(c['chars']) for c in group['changes']
                              if c['classified'])), (488, 5961, 7))


class _CommitSides(_PrintedHeldRefuses):
    """16.183: one side or both given by its commit id, over the pair whose
    tags remove a locale file (WrapperTagsRemoveALocale). The route is the
    tags', the words are the sides': each sentence about both says sides,
    and each about one side names its class. SIDES is set by each
    subclass."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-commit-')
        cls.rc, cls.out = run_wrapper(*cls.SIDES, out_dir=cls.out_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_removed_names_the_sides(self):
        self.assertEqual(self.rc, 0, self.out)
        r = run_report(self.out_dir)
        rem = r['step2']['removed']
        self.assertEqual((rem['source'], rem['between'], r['pair']['new'],
                          rem['rows']),
                         ('tags', 'sides', self.SIDES[1],
                          [{'name': 'aa_ER@saaho', 'how': 'renamed',
                            'to': 'ssy_ER'}]))
        lines = removed_lines(self.out)
        self.assertEqual(lines[:3], [
            f"The {rem['between']} cannot show what your distro adds or "
            f"drops: NOT CHECKED.",
            "Pass --old-node and --new-node, each machine's file, to check "
            "it.",
            f"Between the {rem['between']}, gone at {r['pair']['new']}:"])

    def test_step_2_names_the_sides(self):
        step2 = flat(self.out.split('== STEP 2', 1)[1].split(
            'AUDIT SUMMARY', 1)[0])
        self.assertIn('in SUPPORTED at both sides use differ between', step2)


@needs_clone
class WrapperCommitOnTheOldSide(_CommitSides, unittest.TestCase):
    SIDES = (EXPECTED_SHA[MID], NEW)

    def test_the_unproven_additions_name_the_old_commit(self):
        """What only the new side has is not compared, in a `!!` naming the
        old side as a commit, with its eleven names, once among the
        warnings (the gate is _is_tag of the old side, false-negative-
        reviewer F3)."""
        sha = EXPECTED_SHA[MID]
        r = run_report(self.out_dir)
        d = early_one(r, 'step2', 'added_not_at_old')['data']
        self.assertEqual((d['at'], d['named'], len(d['locales'])),
                         (sha, 'commit', 11))
        rows = {x['name']: (x['spellings'], x['renamed_from'])
                for x in r['step2']['rules']['added']['rows']}
        self.assertEqual(rows['ab_GE'], ({'state': 'not in SUPPORTED'}, '-'))
        self.assertEqual(rows['ssy_ER'], (['ssy_ER'], 'aa_ER@saaho'))
        self.assertEqual(rows['zgh_MA'], (['zgh_MA'], '-'))
        warnings = summary_warnings(self.out)
        self.assertEqual(warnings.count(
            f"!! Not compared, no file at {d['at']} ({len(d['locales'])}). A "
            f"file added at the new side cannot change what PostgreSQL "
            f"already stored ONLY IF the locale did not exist on the old "
            f"system, and an upstream {d['named']} cannot establish that -- "
            f"distros backport."), 1, self.out)
        # C.UTF-8's `!!` names the old commit too (print_c_utf8's gate).
        self.assertEqual(early_one(r, 'step2', 'c_utf8_no_source')['data'],
                         {'sides': [sha]})

    def test_the_new_tag_stays_a_tag(self):
        """Control: the new side is a tag, and step 2 says so of it."""
        self.assertIn('Unless its distro ships the file anyway, which an '
                      'upstream tag cannot show', flat(self.out))


@needs_clone
class WrapperCommitOnTheNewSide(_CommitSides, unittest.TestCase):
    SIDES = (MID, EXPECTED_SHA[NEW])

    def test_the_removed_files_name_the_new_commit(self):
        self.assertIn('Unless its distro ships the file anyway, which an '
                      'upstream commit cannot show', flat(self.out))

    def test_the_old_tag_stays_a_tag(self):
        """Control: the old side is a tag, and the `!!` says so of it."""
        d = early_one(run_report(self.out_dir), 'step2',
                      'added_not_at_old')['data']
        self.assertEqual((d['at'], d['named'], len(d['locales'])),
                         (MID, 'tag', 11))
        self.assertIn(f"!! Not compared, no file at {d['at']} "
                      f"({len(d['locales'])}). A file added at the new side "
                      f"cannot change what PostgreSQL already stored ONLY IF "
                      f"the locale did not exist on the old system, and an "
                      f"upstream {d['named']} cannot establish that",
                      summary_warnings(self.out))


@needs_clone
class WrapperCommitOnBothSides(_CommitSides, unittest.TestCase):
    """Two commits: the one pair of classes no other run of audit.sh gives
    (false-negative-reviewer, final round of 10.4)."""
    SIDES = (EXPECTED_SHA[MID], EXPECTED_SHA[NEW])


@needs_clone
class WrapperStaleStepLog(unittest.TestCase):
    """Its own output directory, so the stale log it plants reaches no other
    test."""


    def test_a_previous_runs_step_log_does_not_supply_this_runs_warnings(self):
        """Until 29.8 the warnings block read every step*.PAIR.log in OUT_DIR,
        and a run given both nodes' directories once left its notices behind
        for the next run of the same pair to reprint as its own. No log is
        written or read now; one an earlier version left, and the texts of step
        11 it kept to print again, are removed, so that none is taken for this
        run's."""
        out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-stalelog-')
        self.addCleanup(shutil.rmtree, out_dir, ignore_errors=True)
        stale = os.path.join(out_dir, f'step9.{NEW}..{NEW}.log')
        with open(stale, 'w', encoding='utf-8') as fh:
            fh.write('!! a warning from a run that read a node\n'
                     '   with its indented continuation line\n')
        left = [os.path.basename(stale)]
        for name in ('step0.{}.log', 'step1.{}.log', 'step2.{}.log',
                     'measured_order.{}.log', 'measured_order_summary.{}.txt',
                     'measured_order_rules.{}.txt',
                     'measured_order_rules.{}.log'):
            left.append(name.format(f'{NEW}..{NEW}'))
            shutil.copy(stale, os.path.join(out_dir, left[-1]))
        rc, out = run_wrapper(NEW, NEW, out_dir=out_dir)
        self.assertEqual(rc, 0, out)
        self.assertNotIn('a warning from a run that read a node', out)
        self.assertEqual(sorted(set(left) & set(os.listdir(out_dir))), [])


# --- --old-node and --new-node -------------------------------------------------

# Where a node file says its sources were not found. Short, so that the reason
# wraps between words in the summary, and absent from every machine.
NO_SOURCES_DIR = '/nonexistent-pg-glibc-audit/locales'

NO_SOURCES_REASON = (f'{NO_SOURCES_DIR} does not exist; it comes with the '
                     'package glibc-locale-source.')
_NODE_FILES = {}


def node_file(name, measurement, tag, sources=True, charmaps='tag'):
    """A node file as --extract writes it, with the writer itself: the real
    measurement of that machine, and a tag's locale sources and charmaps
    standing in for the node's (CI has no node).
    Without sources it names NO_SOURCES_DIR for both.
    `charmaps`: 'tag', the tag's; 'greek', the tag's with alpha and beta
    swapped in ISO-8859-7, a distro's patch made by hand; 'link', the tag's
    and a link, a folder CharmapsDir refuses to read; 'before', none and no
    entry for them, as a file written before --extract packed them.
    Built once per module."""
    key = (name, measurement, tag, sources, charmaps)
    if key not in _NODE_FILES:
        base = tempfile.mkdtemp(prefix='pg-glibc-node-file-')
        directory = (materialise_tag(GLIBC_CLONE, tag, base) if sources
                     else NO_SOURCES_DIR)
        kind = charmaps
        if not sources:
            charmaps = NO_SOURCES_DIR
        elif kind == 'before':
            charmaps = None
        else:
            charmaps = tag_charmaps(
                tag, os.path.join(base, 'charmaps'),
                {'ISO-8859-7': swap_alpha_beta} if kind == 'greek' else None)
            if kind == 'link':
                os.symlink('UTF-8.gz', os.path.join(charmaps, 'LINKED.gz'))
        with open(measurement, encoding='ascii') as f:
            text = f.read()
        data, _ = lom.archive(text, json.loads(text), directory, charmaps)
        path = os.path.join(base, name)
        with open(path, 'wb') as f:
            f.write(data)
        _NODE_FILES[key] = path
    return _NODE_FILES[key]


def tearDownModule():
    for path in list(_NODE_FILES.values()) + list(_CUT.values()):
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    # Called by test_build_sources too, in a process that may run this
    # module's classes afterwards: a cached path to a removed file would be
    # handed out, and a refusal of a missing file read as the one a test
    # asserts. Emptied, they are made again when asked.
    _NODE_FILES.clear()
    _CUT.clear()


def build_of(measurement):
    with open(measurement, encoding='ascii') as f:
        return json.load(f)['glibc_build']


COULD_NOT_COMPARE_NODES = 'error: step 11 could not compare the measurements in'


def first_warning(summary):
    """The first `!!` block under the summary's warnings, whitespace
    collapsed: step 0's, which names the files."""
    warnings = section_body(summary, WARNINGS)
    if not warnings.startswith('!! '):
        raise AssertionError(f'no warning opens the block:\n{summary}')
    return warnings.split(' !! ', 1)[0]


OPTIONAL_SECTIONS = ('MEASURED ORDER',)


def numbered(out):
    """Each optional section's banner as (its step number, its name), in the
    order printed. Only a banner that carries its number counts: the docs
    name these sections by number, and a banner without one is a section the
    reader cannot find."""
    names = '|'.join(OPTIONAL_SECTIONS)
    return [(int(n), name) for n, name in
            re.findall(rf'^== STEP (\d+)  ({names})  ', out, re.M)]


def banners(out):
    """How many times each optional section's banner was printed."""
    found = [name for _, name in numbered(out)]
    return {name: found.count(name) for name in OPTIONAL_SECTIONS}


@needs_clone
class WrapperNodeFiles(_CodeNotComparedAndNoDeletedStep,
                       _PrintedHeldRefuses, unittest.TestCase):
    """--old-node and --new-node on RHEL8 -> RHEL9, each file holding a
    tag's locale sources and charmaps in place of its machine's: the run
    reads each machine's own files as the build it runs, and step 11
    measures both."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-node-')
        cls.old_file = node_file('old.tar', cut_to_pair(RHEL8), OLD)
        cls.new_file = node_file('new.tar', cut_to_pair(RHEL9), MID)
        cls.rc, cls.out = run_wrapper(
            OLD, MID, '--old-node', cls.old_file, '--new-node', cls.new_file,
            out_dir=cls.out_dir)
        # The two builds the files name, as audit.sh names the pair.
        cls.pair = pair_slug(g.without_arch(build_of(RHEL8)),
                             g.without_arch(build_of(RHEL9)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)


    def test_step_11_kept_as_the_run_wrote_it(self):
        """_harness.step11_kept: the run's step 11 checks and SQL as drawn
        from its database, and the `!!`, verdicts, counts and findings the
        page's data holds, the last three what the run's database gives
        (_harness.step11_drawn)."""
        import _harness
        import report_data
        k = _harness.step11_kept(self.out_dir, self.pair)
        self.assertEqual(sorted(k), ['counts', 'data', 'findings',
                                     'verdicts',
                                     'warnings'])
        self.assertEqual(k['data'], report_data.step11_stored(os.path.join(
            self.out_dir, f'run.{self.pair}.sqlite')))
        self.assertTrue(k['warnings']['items'])
        drawn = _harness.step11_drawn(os.path.join(
            self.out_dir, f'run.{self.pair}.sqlite'))
        self.assertEqual(k['verdicts'], drawn['verdicts'])
        self.assertEqual(k['counts'], drawn['counts'])
        self.assertEqual(k['findings'], drawn['findings'])
        self.assertTrue(k['verdicts'])

    def test_the_warnings_of_steps_0_and_1_as_data(self):
        """Step 0 ran and printed none; step 1's `!!` with their data, step
        11 having measured both machines."""
        self.assertEqual(warnings_data(self.out_dir, 'step0'), [])
        got = warnings_data(self.out_dir, 'step1')
        self.assertEqual([k for k, _ in got],
                         ['signatures_unchecked', 'machine_not_checked',
                          'code_not_compared'])
        self.assertEqual(got[1:], [('machine_not_checked', {}),
                                   ('code_not_compared', {'step11': True})])

    def test_every_section_ran(self):
        self.assertEqual(run_report(self.out_dir)['step11']['state'],
                         'reported')
        self.assertEqual(banners(self.out), {'MEASURED ORDER': 1})
        self.assertEqual(re.findall(r'^== STEP (\d+)', self.out, re.M),
                         ['2', '11'])
        # 'What was compared' once, before every step.
        self.assertNotIn('== STEP', before_compared(self.out))

    def test_the_machines_files_are_named_as_given(self):
        """What was compared names each machine's file as the reader gave
        it, before what the run read from it."""
        m = run_report(self.out_dir)['run']['machines']
        self.assertEqual(m, {'state': 'given', 'old': self.old_file,
                             'new': self.new_file})
        said = compared_text(self.out).split('\n')
        self.assertEqual(said[:3], ["Machines' files, as given:",
                                    f"  old  {m['old']}",
                                    f"  new  {m['new']}"])

    def test_step_11_carries_its_number(self):
        """The number the docs use. Steps 3 to 10 were deleted in branch 9
        and their numbers are not reused."""
        self.assertEqual(numbered(self.out), [(11, 'MEASURED ORDER')])

    def test_step_11_names_the_fourteen_locales(self):
        """As step 11 wrote them, which check_report holds the summary
        to."""
        k = step11_kept(self.out_dir, self.pair)
        self.assertEqual(step11_verdicts(k, 'changed'), CHANGED_8_TO_9)
        self.assertEqual(set(step11_groups(k)), CHANGED_8_TO_9)
        r = run_report(self.out_dir)
        self.assertEqual(r['step11']['state'], 'reported')
        self.assertFalse(early_warns(r, 'step2', 'charmaps_not_run'))
        self.assertNotIn('NOT RUN', self.out.split('AUDIT SUMMARY')[1])

    def test_a_run_that_prints_step_11_does_not_point_to_its_log(self):
        """The control of WrapperNamesStep11sReportWhenALaterStepStops:
        the report was printed, so nothing points to where it is."""
        self.assertEqual(self.rc, 0, self.out[-2000:])
        self.assertNotIn(STEP11_NOT_PRINTED, self.out)

    def test_the_summary_names_this_runs_characters_file(self):
        """Every character, other string and pair step 11 found, in a file
        named for the pair in this run's output folder, holding all fourteen
        locales."""
        path = os.path.join(self.out_dir, 'measured_order_characters.'
                            + self.pair + '.tsv')
        self.assertEqual(
            parse_summary(measured_block(self.out))['characters_file'], path)
        with open(path, encoding='utf-8') as f:
            names = set().union(*map(set, changes_in(parse_characters(
                f.read()))))
        self.assertEqual(names, CHANGED_8_TO_9)

    def test_step_11_names_this_runs_sql_files(self):
        """One SQL file per database encoding, named for the pair in this
        run's output folder, in step 11's block with the command that reads
        two servers' outputs; nothing of them in the summary."""
        step11 = self.out.split('\n== STEP 11  MEASURED ORDER  ')[1].split(
            'AUDIT SUMMARY')[0]
        sql = step11_kept(self.out_dir, self.pair)['data']['sql']
        self.assertEqual((sql['state'], [x['encoding'] for x in sql['files']]),
                         ('written', ['LATIN1', 'LATIN9', 'UTF8']))
        prefix = os.path.join(self.out_dir, 'measured_order_confirm.'
                              + self.pair)
        for x in sql['files']:
            path = f'{prefix}.{x["encoding"]}.sql'
            self.assertTrue(os.path.isfile(path), path)
            # Named where step 11 prints it, with its tests.
            self.assertIn(f'  {x["encoding"]} database, {x["tests"]:,} '
                          f'test(s):\n    {path}\n', step11)
        self.assertIn('  python3 scripts/confirm_sql.py read FILE old.out '
                      'new.out', step11.split('\n'))
        self.assertNotIn('measured_order_confirm.',
                         self.out[self.out.index('AUDIT SUMMARY'):])

    def test_the_block_sits_under_removed(self):
        """Removed stays directly under step 2's list, where it was put so
        that a locale the upgrade deletes is on the first screen: this block
        is long, and above Removed it pushed that section down."""
        summary = self.out.split('AUDIT SUMMARY')[1]
        self.assertLess(summary.index(REINDEX), summary.index(REMOVED))
        self.assertLess(summary.index(REMOVED), summary.index(MEASURED))
        self.assertNotIn(MEASURED_NOT_RUN, summary)

    def test_the_warnings_block_does_not_repeat_step_11(self):
        """Its `!!` headers there would stand over lists the block does not
        carry: "4 locale(s):" and nothing under it."""
        warnings = flat(self.out.split('-- Warnings the clean results above '
                                       'do NOT cover')[1])
        for header in ('!! Could not be measured', '!! Not on the new machine',
                       '!! Unchanged only as far as measured'):
            with self.subTest(header=header):
                self.assertNotIn(header, warnings)

    def test_each_locale_beside_its_rules(self):
        """Step 2's rules beside step 11's verdict, every locale step 11
        names: or_IN's order changes with its rules, ko_KR.utf8's does
        not, and the two RHEL9 removes get step 11's words first. The
        stand-in sources are the tags', which hold no C: C.utf8's rules are
        not compared, never "do not"."""
        got, alone = rules_beside(self.out)
        self.assertEqual(alone, [lom.RULES_LEAD])
        by_name = {name: line for names, line in got.items()
                   for name in names}
        self.assertEqual(set(by_name), CHANGED_8_TO_9
                         | {'en_US@ampm', 'en_US.utf8@ampm'})
        changes = 'the order changes, and so do its rules (step 2)'
        for name in ('or_IN', 'or_IN.utf8', 'sv_SE', 'swedish'):
            self.assertEqual(by_name[name], changes)
        self.assertEqual(by_name['ko_KR.utf8'],
                         'the order changes; its rules (step 2) do not')
        self.assertEqual(by_name['C.utf8'],
                         'the order changes; rules (step 2): not compared, '
                         'no locale file of that name')
        # No stand-in holds the file en_US@ampm, Red Hat's (the recorded
        # 8 -> 9 example names it "no file en_US@ampm on the new side").
        self.assertEqual(
            got[('en_US.utf8@ampm', 'en_US@ampm')],
            'not on the new machine; rules (step 2): not compared, no locale '
            'file of that name; this does not show the order')

    def test_no_step_sends_the_reader_to_the_package_changelog(self):
        """Steps 6 to 10, since deleted, suggested `rpm -q --changelog glibc | grep -i
        collat` on each node, and that search cannot decide whether the order
        changed. RHEL9 and RHEL10 trim the changelog when the package is
        built, and a search for a word finds only the entries that use it. An
        empty result reads as "nothing changed" over what the search cannot
        see, so the output does not send the reader to the changelog.

        This run reaches only some branches of the steps, so the tool's code
        is searched too. Both searches take "change log", rpm's --changes and
        %{CHANGELOGTEXT} as well as the word that was removed, and the code
        search also looks across the quotes and line breaks where the source
        splits a message."""
        # The absence below proves nothing about a run that stopped early.
        self.assertEqual(self.rc, 0, self.out[-2000:])
        # [\s_-]* rather than [\s_-]?, because g.warn breaks "change-log"
        # after its hyphen and flat() rejoins it as "change- log". Nothing
        # after "log", so %{CHANGELOGTEXT} and its siblings match too.
        advice = re.compile(r'(?i)\bchange[\s_-]*log|--changes\b')
        self.assertEqual(advice.findall(flat(self.out)), [])
        # The same words with the quotes, `f` prefixes and `echo` of a split
        # message between them. A message split across two calls is caught
        # by joining a .py file's strings in the order they appear.
        across = re.compile(r'(?i)\bchange'
                            r'(?:[^a-z$]|\b(?:[bfru]{1,2}|echo)\b)*?log'
                            r'|--changes\b')
        code = sorted(glob.glob(os.path.join(REPO_ROOT, 'scripts', '*.py'))
                      + glob.glob(os.path.join(REPO_ROOT, 'scripts', '*.sh'))
                      + glob.glob(os.path.join(REPO_ROOT, 'sql', '*.sql'))
                      + [os.path.join(REPO_ROOT, 'audit.sh')])
        # An empty search over the wrong directory would pass, so the files
        # that print the steps' advice must be among those read (the scripts
        # of steps 6 to 10 that printed it are deleted).
        self.assertTrue({'audit.sh', 'filter_lc_collate_changes.py',
                         'glibc_locale_data.py', 'locale_order.py'}
                        <= {os.path.basename(path) for path in code})
        hits = []
        for path in code:
            with open(path, encoding='utf-8', errors='surrogateescape') as f:
                text = f.read()
            found = across.findall(text)
            if path.endswith('.py'):
                strings = sorted(
                    (node for node in ast.walk(ast.parse(text))
                     if isinstance(node, ast.Constant)
                     and isinstance(node.value, str)),
                    key=lambda node: (node.lineno, node.col_offset))
                found += advice.findall(
                    flat(' '.join(node.value for node in strings)))
            hits += [(os.path.relpath(path, REPO_ROOT), m) for m in found]
        self.assertEqual(hits, [])


@needs_clone
class WrapperMachinesReadTheirOwnFiles(unittest.TestCase):
    """The run reads each machine's own locale sources and charmaps
    from its file (step 9.4a): what a machine's file holds that a build's
    sources do not. Each file holds a tag's sources and charmaps in place
    of its machine's, as node_file's do.

    link:          the new machine's de_IT is a link to de_DE and a link
                   zz_LINK sits beside it: neither is read (its file is
                   not in the commit), neither is added or removed, both
                   are named as not compared and listed. The same file
                   holds no charmaps: the rules are compared and the
                   character sets are NOT RUN, with the reason, never
                   compared against the tag's charmaps.
    same_sources:  two builds of glibc 2.34 whose files hold the same
                   sources: ordered by rpm, forward, and said to hold the
                   same sources, never "nothing was compared".
    one_build:     two machines of one build: one commit, said as such,
                   and step 11's `!!` that this compares two machines.
                   Each machine's de_IT is a link to de_DE: where
                   nothing is compared, no entry is said not read."""

    @classmethod
    def machine_file(cls, name, text, tag, links=(), charmaps=True):
        base = tempfile.mkdtemp(prefix='pg-glibc-machine-file-')
        cls.made.append(base)
        directory = materialise_tag(GLIBC_CLONE, tag, base)
        for link, target in links:
            path = os.path.join(directory, link)
            if os.path.exists(path):
                os.remove(path)
            os.symlink(target, path)
        cm = (tag_charmaps(tag, os.path.join(base, 'charmaps'))
              if charmaps else None)
        data, _ = lom.archive(text, json.loads(text), directory, cm)
        path = os.path.join(base, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    @classmethod
    def measurement(cls, path, build=None):
        """The text of the measurement at `path`, with its glibc build
        replaced by `build`: a second machine of the same release (an
        injected value; no recorded measurement is of two builds of one
        release)."""
        with open(path, encoding='utf-8') as f:
            text = f.read()
        if build:
            # Resealed, as test_locale_order.trimmed reseals a cut one.
            data = json.loads(text)
            data['glibc_build'] = build
            data['content'] = lom.content_digest(data)
            text = json.dumps(data, sort_keys=True) + '\n'
        return text

    @classmethod
    def setUpClass(cls):
        # Three runs, each measurement cut to FEW_NAMES but one (two
        # machines of one build need two measurements): step 11 is most of
        # what a run costs. The link and the missing charmaps share a run.
        cls.made, cls.runs = [], {}
        few8 = cls.measurement(cut_few(RHEL8))
        few9 = cls.measurement(cut_few(RHEL9))
        b9 = json.loads(few9)['glibc_build']
        later9 = b9.replace('-275.', '-283.')
        assert later9 != b9
        files = {
            'link': (cls.machine_file('old.tar', few8, OLD,
                                      links=(('de_IT', 'de_DE'),
                                             ('it_CH', 'it_IT'))),
                     cls.machine_file('new.tar', few9, MID,
                                      links=(('de_IT', 'de_DE'),
                                             ('zz_LINK', 'de_DE')),
                                      charmaps=False)),
            'same_sources': (cls.machine_file('old.tar', few9, MID),
                             cls.machine_file('new.tar', cls.measurement(
                                 cut_few(RHEL9), later9), MID)),
            'one_build': (cls.machine_file('old.tar', few9, MID,
                                           links=(('de_IT', 'de_DE'),)),
                          cls.machine_file('new.tar', cls.measurement(
                              cut_to_pair(RHEL9)), MID,
                              links=(('de_IT', 'de_DE'),))),
            # The same sources and neither file with charmaps: one tree,
            # no charmap read.
            'same_no_charmaps': (
                cls.machine_file('old.tar', few9, MID, charmaps=False),
                cls.machine_file('new.tar', cls.measurement(
                    cut_few(RHEL9), later9), MID, charmaps=False)),
        }
        tags = {'link': (OLD, MID), 'same_sources': (MID, MID),
                'one_build': (MID, MID), 'same_no_charmaps': (MID, MID)}
        cls.files = files
        for label, (old, new) in files.items():
            out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-machines-')
            cls.made.append(out_dir)
            cls.runs[label] = (out_dir,) + run_wrapper(
                *tags[label], '--old-node', old, '--new-node', new,
                out_dir=out_dir)

    @classmethod
    def tearDownClass(cls):
        for d in cls.made:
            shutil.rmtree(d, ignore_errors=True)

    def out(self, label):
        _, rc, out = self.runs[label]
        self.assertEqual(rc, 0, out[-3000:])
        self.assertIn('AUDIT SUMMARY', out)
        return out

    def test_printed_held_refuses_each_value_planted(self):
        """24.5b, on each of the class's runs (_PrintedHeldRefuses)."""
        for label, (out_dir, _, _) in self.runs.items():
            with self.subTest(label):
                out, r = self.out(label), run_report(out_dir)
                refuses(self, out, r, out_dir,
                        printed_plants(out, r, out_dir))

    def step(self, out, n):
        """Step n's output: from the line after its banner to the next
        banner, which must be there."""
        after = out.split(f'== STEP {n} ', 1)[1].split('\n', 2)[2]
        body, end, _ = after.partition('\n====')
        self.assertTrue(end, n)
        return body

    def test_two_machines_of_one_build_each_with_its_measurement(self):
        """The sha256 printed for each machine is its own file's."""
        shas = []
        for path in self.files['one_build']:
            with tarfile.open(path) as tar:
                shas.append(hashlib.sha256(tar.extractfile(
                    'locale_order.out').read()).hexdigest())
        self.assertNotEqual(*shas)
        r = run_report(self.runs['one_build'][0])
        self.assertEqual([m['measurement_sha256']
                          for m in r['compared']['machines']], shas)
        self.assertEqual(re.findall(r'measurement    sha256 (\S+)',
                                    self.out('one_build')), shas)

    def test_links_on_both_machines_each_with_its_reasons(self):
        """An entry skipped on both machines, one on the old machine only that
        the new one holds as a file, one on the new machine only: the page's
        data is held (check_report ran on it), and step2.rules names each with
        its reasons, old first, and whether the totals count it."""
        out_dir = self.runs['link'][0]
        [path] = glob.glob(os.path.join(out_dir, 'report.*.html'))
        unread = read_page_data(path)['step2']['rules']['unread']
        self.assertEqual(unread, [
            {'name': 'de_IT', 'counted': False,
             'why': ['symlink on the old machine',
                     'symlink on the new machine']},
            {'name': 'it_CH', 'counted': True,
             'why': ['symlink on the old machine']},
            {'name': 'zz_LINK', 'counted': False,
             'why': ['symlink on the new machine']}])

    def test_a_link_is_named_not_compared_never_added_or_removed(self):
        out = self.out('link')
        step2 = flat(self.step(out, 2))
        self.assertIn("Not compared, not read among a machine's locale "
                      "sources (3): de_IT (symlink on the old machine; "
                      "symlink on the new machine), it_CH (symlink on the "
                      "old machine), zz_LINK (symlink on the new machine)",
                      step2)
        listed = re.search(
            r'Listed in the summary \(\d+\): ([^.]*?)(?: Not |$)', step2)
        self.assertTrue(listed, step2)
        names = listed.group(1).replace(',', ' ').split()
        for name in ('de_IT', 'it_CH', 'zz_LINK'):
            with self.subTest(name=name):
                self.assertIn(name, names)
        # Step 2's own list of what is gone, which the summary's Removed
        # points to: no link is in it, nor among the files added.
        out_dir = self.runs['link'][0]
        lists = glob.glob(os.path.join(out_dir, 'step2_removed_locales.*.txt'))
        self.assertEqual(len(lists), 1, lists)
        with open(lists[0], encoding='utf-8') as f:
            gone = f.read()
        for name in ('de_IT', 'it_CH', 'zz_LINK'):
            self.assertNotIn(name, gone)
        unread_line = 'Not compared, not read among'
        self.assertEqual(step2.count(unread_line), 1, step2)
        self.assertNotIn('de_IT', step2.split('Not compared, no file at')[-1]
                         .split(unread_line)[0])
        self.assertNotIn('zz_LINK', step2.split(STEP2_LISTED)[0]
                         .split(unread_line)[0])
        # As data: each machine's entries and why, old first; `new` is
        # the new machine's.
        r = run_report(self.runs['link'][0])
        [old, new] = [i for i in r['warnings']['step1']['items']
                      if i['kind'] == 'machine_entries_skipped']
        self.assertEqual(old['data']['entries'], [
            {'entry': 'de_IT', 'why': 'symlink'},
            {'entry': 'it_CH', 'why': 'symlink'}])
        self.assertEqual(new['data']['entries'], [
            {'entry': 'de_IT', 'why': 'symlink'},
            {'entry': 'zz_LINK', 'why': 'symlink'}])
        # A `!!`, so the summary has its warnings block.
        warnings = out.split('AUDIT SUMMARY', 1)[1].split(
            '-- Warnings the clean results above do NOT cover', 1)
        self.assertEqual(len(warnings), 2, out[-2000:])

    def test_two_builds_of_one_release_with_the_same_sources(self):
        out = self.out('same_sources')
        r = run_report(self.runs['same_sources'][0])
        self.assertEqual(r['run']['order'], 'forward')
        self.assertFalse(early_warns(r, 'step1', 'direction_undetermined'))
        self.assertNotIn('DIRECTION', flat(out))
        self.assertIn('Rules: not compared, the two machines\' files hold '
                      'the same locale sources and charmaps.',
                      flat(self.step(out, 2)))
        i = early_one(r, 'step1', 'same_tree_machines')
        self.assertEqual((i['data']['new'], i['data']['charmaps']),
                         ('glibc-2.34-283.el9_8', True))
        same = ("the two machines' files hold the same locale sources"
                + (' and charmaps' if i['data']['charmaps'] else '')
                + ", so no locale's sort rules can differ between them")
        self.assertIn(f"{i['data']['new']}: {same}", flat(compared_text(out)))
        # The summary says it with the order check's `!!` alone, once, and
        # its line under step 2's list points there (10.1).
        self.assertEqual(summary_warnings(out).count(same), 1, out)
        self.assertEqual((r['step2']['listed']['state'], r['run']['word']),
                         ('not compared', 'builds'))
        self.assertEqual(summary_block(out, REINDEX)[:2],
                         nothing_compared_lines(r['run']['word']))
        assert_no_deleted_block(self, out)
        # One tree holds its charmaps once: no line of step 2's beside step
        # 11's verdict says they were not compared.
        self.assertEqual(rules_beside(out), ({}, [
            "Rules (step 2) are not set beside each locale: step 2 compared "
            "nothing, the two machines' files hold the same locale sources "
            "and charmaps."]))
        self.assertEqual(r['warnings']['step0']['items'], [])
        self.assertNotIn('cannot read', flat(before_compared(out)))

    def test_the_same_sources_without_charmaps_never_claim_the_charmaps(self):
        """Neither file holds charmaps, so no charmap was read: one source
        tree, said as the same locale sources, and the character sets as
        not compared, under 'What was compared', in step 2 and in the line
        beside step 11's verdict -- never "the same charmaps", there nor in
        the summary's warnings (false-negative-reviewer and doc-sweep,
        round 2 of 9.4a)."""
        out = self.out('same_no_charmaps')
        r = run_report(self.runs['same_no_charmaps'][0])
        self.assertEqual(r['run']['order'], 'forward')
        self.assertFalse(early_warns(r, 'step1', 'direction_undetermined'))
        self.assertNotIn('DIRECTION', flat(out))
        compared, step2 = (flat(compared_text(out)),
                           flat(self.step(out, 2)))
        # Nor the data: one tree, no charmap read.
        i = early_one(r, 'step1', 'same_tree_machines')
        self.assertFalse(i['data']['charmaps'])
        self.assertIn("the two machines' files hold the same locale sources, "
                      "so no locale's sort rules can differ between them, "
                      "and step 2 has nothing to compare; their "
                      "character sets were not compared, as a file holds no "
                      "charmaps this reads.", compared)
        self.assertIn("Rules: not compared, the two machines' files hold the "
                      "same locale sources.", step2)
        self.assertIn("Character sets and transliterations: not compared, a "
                      "machine's file holds no charmaps this reads.", step2)
        # Each file's own reason, which no other line of a one-tree run
        # carries: one line per machine, the two builds being two.
        self.assertEqual(len(re.findall(
            r"The file of the machine that runs \S+ holds none, because "
            r"the file was written by an --extract that did not pack",
            step2)), 2, step2)
        self.assertEqual((r['step2']['listed']['state'], r['run']['word']),
                         ('not compared', 'builds'))
        self.assertEqual(summary_block(out, REINDEX)[:2],
                         nothing_compared_lines(r['run']['word']))
        warnings = summary_warnings(out)
        reindex = section_body(out.split('AUDIT SUMMARY', 1)[1], REINDEX)
        # Beside step 11's verdict too (2.1): step 2's state for its
        # charmaps is "not read", and the line gives each file's reason.
        got, alone = rules_beside(out)
        self.assertEqual(got, {})
        self.assertEqual(len(alone), 2, alone)
        self.assertEqual(len(re.findall(
            r"The file of the machine that runs \S+ holds none, because "
            r"the file was written by an --extract that did not pack",
            flat(alone[1]))), 2, alone)
        self.assertTrue(flat(alone[1]).startswith(
            'Character sets (step 2): not compared. '), alone)
        for text in (compared, step2, reindex, warnings, flat(' '.join(
                alone))):
            with self.subTest(text=text[:40]):
                self.assertNotIn('the same locale sources and charmaps',
                                 text)

    def test_two_machines_of_one_build(self):
        out = self.out('one_build')
        out_dir = self.runs['one_build'][0]
        r = run_report(out_dir)
        self.assertEqual((r['step2']['listed']['state'], r['run']['word']),
                         ('not compared', 'builds'))
        # The link step 0 skips (29.5a): the run finishes (out()), and
        # step 2's rules are not compared, with no entry not read.
        self.assertEqual(r['step2']['rules']['state'], 'not compared')
        self.assertTrue(early_warns(r, 'step1', 'same_commit'))
        self.assertTrue(step11_warns(step11_kept(out_dir, r['pair']['slug']),
                                     'same_build'))
        summary = out.split('AUDIT SUMMARY', 1)[1]
        self.assertEqual(summary_block(out, REINDEX)[:2],
                         nothing_compared_lines(r['run']['word']))
        self.assertEqual(summary_warnings(out).count('are the same commit'),
                         1, out)
        assert_no_deleted_block(self, out)
        self.assertIn('!! Both machines run the same glibc build. This '
                      'compares two machines, not an upgrade.', flat(summary))

    def test_each_route_writes_what_became_of_the_character_sets(self):
        """2.1: a closed state with its reason on every route: the check
        did not run (a file without charmaps), one tree whose charmaps are
        read once, one tree whose charmaps no file holds (each file's
        reason), one commit."""
        state = {label: charmaps_state(self.runs[label][0])
                 for label in self.runs}
        self.assertEqual(state['link']['state'], 'not run')
        self.assertRegex(state['link']['why'], r'^The file of the machine '
                         r'that runs \S+ holds no charmaps this reads, '
                         r'because ')
        self.assertEqual(state['same_sources'],
                         {'state': 'one tree', 'why': None})
        self.assertEqual(state['one_build'],
                         {'state': 'one commit', 'why': None})
        self.assertEqual(state['same_no_charmaps']['state'], 'not read')
        self.assertEqual(len(state['same_no_charmaps']['why']), 2)

    def test_the_names_step_2_could_not_compare_come_apart(self):
        """13.31: the links step 2 did not read are listed apart,
        under the line that says why, and the rest above it (the count,
        the whole list's, check_report holds)."""
        out = self.out('link')
        body = summary_block(out, REINDEX)
        sub = ("Listed because step 2 could not compare them (the reason "
               "for each one, or for the locale it is an alias of, is in the "
               "warnings below):")
        at = [i for i in range(len(body) - 1)
              if flat(body[i] + ' ' + body[i + 1]) == sub]
        self.assertEqual(len(at), 1, body)
        listed = run_report(self.runs['link'][0])['step2']['listed']
        above, apart = listed['compared'], listed['not_compared']
        self.assertEqual(apart, ['de_IT', 'it_CH', 'zz_LINK'])
        self.assertTrue(above, body)
        self.assertFalse({'de_IT', 'it_CH', 'zz_LINK'} & set(above),
                         body)

    def test_a_file_without_charmaps(self):
        out = self.out('link')
        step2 = flat(self.step(out, 2))
        self.assertIn('Rules differ', step2)
        self.assertRegex(step2, r'NOT RUN: the comparison of .*\. The file '
                                r'of the machine that runs \S+ holds no '
                                r'charmaps this reads, because ')
        [new] = [m for m in run_report(self.runs['link'][0])['compared'][
            'machines'] if m['charmaps']['state'] == 'none']
        self.assertRegex(new['charmaps']['why'], r'^the file was written by '
                         r'an --extract that did not pack')
        self.assertIn('charmaps none, because', flat(compared_text(out)))
        # Beside step 11's verdict too, once, with step 2's reason.
        got, alone = rules_beside(out)
        self.assertEqual(alone[0], lom.RULES_LEAD)
        self.assertEqual(len(alone), 2)
        self.assertRegex(flat(alone[1]), r'^Character sets \(step 2\): not '
                         r'compared\. The file of the machine that runs \S+ '
                         r'holds no charmaps this reads, because ')


class NodeFileWithoutSources(_PrintedHeldRefuses):
    """One side's file holds no locale sources. Both sides read their tags
    (glibc_locale_data.machine_sides), the first warning names that side's
    file and why, and Removed points to it instead of telling the reader to
    pass options the files replace.

    Two classes, one per side: a block that named a FIXED side would pass a
    test of one side alone.
    """
    BARE = None   # 'old' or 'new'

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-node-bare-')
        cls.old = node_file('old.tar', cut_few(RHEL8), OLD,
                            sources=cls.BARE != 'old')
        cls.new = node_file('new.tar', cut_few(RHEL9), MID,
                            sources=cls.BARE != 'new')
        cls.bare = cls.old if cls.BARE == 'old' else cls.new
        cls.rc, cls.out = run_wrapper(OLD, MID, '--old-node', cls.old,
                                      '--new-node', cls.new,
                                      out_dir=cls.out_dir)
        cls.summary = cls.out.split('AUDIT SUMMARY', 1)[-1]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_the_run_ends_cleanly(self):
        self.assertEqual(self.rc, 0, self.out[-2000:])

    def test_only_the_measured_order_ran(self):
        self.assertEqual(run_report(self.out_dir)['step11']['state'],
                         'reported')
        self.assertEqual(banners(self.out), {'MEASURED ORDER': 1})
        self.assertEqual(re.findall(r'^== STEP (\d+)', self.out, re.M),
                         ['2', '11'])
        self.assertNotIn('== STEP', before_compared(self.out))

    def test_removed_points_to_the_warning_that_says_which_file_and_why(self):
        r = run_report(self.out_dir)
        rem = r['step2']['removed']
        self.assertEqual((rem['source'], rem['between'], rem['rows'],
                          r['pair']['old'], r['pair']['new']),
                         ("tags, because of a machine's file", 'tags', [],
                          OLD, MID))
        self.assertEqual(
            section_body(self.summary, REMOVED),
            f"The {rem['between']} cannot show what your distro adds or "
            f"drops: NOT CHECKED. {MACHINE_FILE_MADE_TAGS} Between the "
            f"{rem['between']}: none -- no locale file at {r['pair']['old']} "
            f"is gone at {r['pair']['new']}")
        i = early_one(r, 'step0', 'machine_falls_back_to_tags')
        self.assertEqual([(u['side'], u['why']) for u in i['data']['unread']],
                         [(self.BARE, 'it holds no locale sources, because '
                           + NO_SOURCES_REASON.rstrip('.'))])
        self.assertEqual(first_warning(self.summary), flat(i['text']))


    def test_no_block_asks_for_the_options_the_files_replace(self):
        self.assertNotIn('Pass --', flat(self.summary))

    def test_step0s_warning_as_data(self):
        """The side whose file holds no sources, and the two tags read."""
        [(kind, data)] = warnings_data(self.out_dir, 'step0')
        self.assertEqual(kind, 'machine_falls_back_to_tags')
        self.assertEqual([u['side'] for u in data['unread']], [self.BARE])
        self.assertEqual(data['tags'], [OLD, MID])
        # And step 1's: the tags read, asking for no build, which the
        # machines' files already name.
        [ask] = [d['ask'] for k, d in warnings_data(self.out_dir, 'step1')
                 if k == 'sides_read_as_tags']
        self.assertEqual(ask, 'none')


@needs_clone
class WrapperNodeFileOldWithoutSources(NodeFileWithoutSources,
                                       unittest.TestCase):
    BARE = 'old'


@needs_clone
class WrapperNodeFileNewWithoutSources(NodeFileWithoutSources,
                                       unittest.TestCase):
    BARE = 'new'


class NodeFileCharmaps(_PrintedHeldRefuses):
    """13.7 PR D in the summary: what a node file's character set check
    found, per side, or why it did not run. A side's charmaps are 'greek'
    (alpha and beta swapped by hand in ISO-8859-7, so its step lists the
    Greek locales), 'before' (a file written before --extract packed them)
    or 'link' (a folder CharmapsDir refuses to read).

    Three classes, so that every kind is on each side in one of them: a
    block that read a FIXED side's list, file or reason would pass a test
    of one side alone.
    """
    KINDS = None   # {'old': kind, 'new': kind}

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-charmaps-')
        cls.old = node_file(f'old-{cls.KINDS["old"]}.tar', cut_few(RHEL8), OLD,
                            charmaps=cls.KINDS['old'])
        cls.new = node_file(f'new-{cls.KINDS["new"]}.tar', cut_few(RHEL9), MID,
                            charmaps=cls.KINDS['new'])
        cls.rc, cls.out = run_wrapper(OLD, MID, '--old-node', cls.old,
                                      '--new-node', cls.new,
                                      out_dir=cls.out_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_the_run_ends_cleanly(self):
        self.assertEqual(self.rc, 0, self.out[-2000:])


    def test_step_11_is_handed_each_side_s_charmaps(self):
        """Step 11 checks the strings it measured against a side's charmaps
        when the file holds them ('greek': the tag's, whose sequences the
        list holds, so nothing is said), and otherwise says, in its report
        and in the summary, which side was not checked and why."""
        r = run_report(self.out_dir)
        k = step11_kept(self.out_dir, r['pair']['slug'])
        why = {}
        for d in step11_warnings(k, 'charmaps_machine_not_checked'):
            why.setdefault(d['side'], []).append(d['why'])
        text = flat(self.out)
        for side, path in (('old', self.old), ('new', self.new)):
            with self.subTest(side=side, kind=self.KINDS[side]):
                kind = self.KINDS[side]
                said = why.get(side, [])
                if kind == 'greek':
                    self.assertEqual(said, [])
                elif kind == 'before':
                    # The path whole: a cut one could not be copied.
                    self.assertEqual(said, [f'{path} holds no charmaps, '
                                            f'because the file was written by '
                                            f'an --extract that did not pack '
                                            f'the machine\'s charmaps '
                                            f'(/usr/share/i18n/charmaps); '
                                            f'extract it again with this '
                                            f'checkout\'s '
                                            f'scripts/locale_order.py'])
                else:
                    self.assertEqual(len(said), 1)
                    self.assertTrue(said[0].startswith(
                        'its charmaps cannot be read: '), said)
                    self.assertIn('LINKED.gz is not a file', said[0])
                # Its reason, in step 11's report and in the summary's copy.
                head = (f'!! NOT checked whether the character sets of the '
                        f'{side} machine give a character to byte sequences '
                        f'that are not among the strings measured, because ')
                printed = [x.split(' Where one does,')[0][len(head):]
                           for x in re.findall(re.escape(head) + r'.+? Where '
                                               r'one does,', text)]
                self.assertEqual(printed, [flat(w) + '.' for w in said] * 2)
        self.assertFalse(step11_warns(k, 'charmaps_not_checked',
                                      'measured_in_part'))
        self.assertNotEqual(step11_check(k, 'charmaps')['state'], 'checked')
        self.assertNotIn('either machine', text)
        self.assertNotIn('!! Measured in part', text)
        # One side is not checked whole, so nothing says both were.
        self.assertNotIn('Character sets: every byte sequence', text)


@needs_clone
class WrapperNodeFileCharmapsOld(NodeFileCharmaps, unittest.TestCase):
    KINDS = {'old': 'greek', 'new': 'before'}


@needs_clone
class WrapperNodeFileCharmapsNew(NodeFileCharmaps, unittest.TestCase):
    KINDS = {'old': 'before', 'new': 'greek'}


@needs_clone
class WrapperNodeFileCharmapsUnread(NodeFileCharmaps, unittest.TestCase):
    KINDS = {'old': 'link', 'new': 'link'}

    def test_the_reason_is_kept_once(self):
        """The check did not run because a machine's file holds no charmaps:
        its row keeps no reason, which is that machine's row's."""
        import sqlite3
        db, = glob.glob(os.path.join(self.out_dir, 'run.*.sqlite'))
        with contextlib.closing(sqlite3.connect(db)) as c:
            self.assertEqual(c.execute('SELECT state, why FROM '
                                       'charmap_check').fetchall(),
                             [('not run', None)])
            whys = [w for w, in c.execute('SELECT charmaps_why FROM machine')]
        self.assertTrue(len(whys) == 2 and all(whys), whys)


@needs_clone
class WrapperNodeFilesWithoutSources(_PrintedHeldRefuses, unittest.TestCase):
    """Neither file holds sources: no step reads a node's files, and every
    block names both files, the old one first."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-node-bare2-')
        cls.old = node_file('old.tar', cut_few(RHEL8), OLD, sources=False)
        cls.new = node_file('new.tar', cut_few(RHEL9), MID, sources=False)
        cls.rc, cls.out = run_wrapper(OLD, MID, '--old-node', cls.old,
                                      '--new-node', cls.new,
                                      out_dir=cls.out_dir)
        cls.summary = cls.out.split('AUDIT SUMMARY', 1)[-1]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_only_the_measured_order_ran(self):
        self.assertEqual(self.rc, 0, self.out[-2000:])
        self.assertEqual(run_report(self.out_dir)['step11']['state'],
                         'reported')
        self.assertEqual(banners(self.out), {'MEASURED ORDER': 1})

    def test_no_rules_beside_each_locale_from_the_tags(self):
        """Both sides read their tags because of the files: no locale gets
        the tags' rules as if they were the machines'."""
        self.assertEqual(rules_beside(self.out), ({}, [RULES_OF_THE_TAGS]))

    def test_the_tags_warning_asks_for_nothing(self):
        """The files were given and hold no sources: the `!!` for the two
        tags says what a tag does not hold and asks for nothing, never to
        name each side as its build, which with these files is refused
        (ask none, drawn from the machines' files given;
        false-negative-reviewer, 11.1)."""
        i = early_one(run_report(self.out_dir), 'step1', 'sides_read_as_tags')
        self.assertEqual(i['data'], {'refs': [OLD, MID],
                                     'classes': ['tag', 'tag'],
                                     'ask': 'none'})
        self.assertNotIn('name each side as its build', flat(self.out))

    def test_step_2s_list_says_where_the_measured_answer_is(self):
        """Step 2's list, from the tags, comes first; the block that lists
        what each machine's glibc says is further down. Without a pointer
        the list reads as the whole answer. It names the tags, which both
        sides read here, never the machines' own sources."""
        r = run_report(self.out_dir)
        listed = r['step2']['listed']
        self.assertEqual((r['run']['machines']['state'], r['run']['route']),
                         ('given', 'tags'))
        self.assertEqual((len(listed['compared']), 'C' in listed['compared'],
                          listed['not_compared']), (5, False, []))
        body = summary_block(self.out, REINDEX)
        self.assertEqual(body[-2:], [
            f"This list is from the {r['run']['route']}. What each machine's "
            f"own glibc says", "is under '-- Measured order', below."])
        self.assertEqual(len(body), len(listed['compared']) + 1 + 5 + 2)
        self.assertNotIn("each machine's own locale sources", ' '.join(body))

    def test_the_C_UTF_8_warning_names_step_11_and_the_probe(self):
        """The tags hold no file C, so step 2 did not compare C.UTF-8; step
        11 measured each machine, and the `!!` says so beside the probe,
        once in the summary (16.210)."""
        r = run_report(self.out_dir)
        i = early_one(r, 'step2', 'c_utf8_no_source')
        self.assertEqual((i['data'], r['step11']['state']),
                         ({'sides': [OLD, MID]}, 'reported'))
        summary = flat(self.summary)
        self.assertEqual(summary.count(flat(i['text'])), 1, summary)
        self.assertNotIn(step2.C_NO_VERSION, summary)


    def test_removed_points_to_the_reason(self):
        """Both sides read their tags because of the files: Removed says
        so and points to the warning that names each file and its reason,
        the first one, which is repeated from the run's opening lines."""
        r = run_report(self.out_dir)
        rem = r['step2']['removed']
        self.assertEqual((rem['source'], rem['between'], rem['rows'],
                          r['pair']['old'], r['pair']['new']),
                         ("tags, because of a machine's file", 'tags', [],
                          OLD, MID))
        self.assertEqual(
            section_body(self.summary, REMOVED),
            f"The {rem['between']} cannot show what your distro adds or "
            f"drops: NOT CHECKED. {MACHINE_FILE_MADE_TAGS} Between the "
            f"{rem['between']}: none -- no locale file at {r['pair']['old']} "
            f"is gone at {r['pair']['new']}")
        i = early_one(r, 'step0', 'machine_falls_back_to_tags')
        self.assertEqual([(u['side'], u['why']) for u in i['data']['unread']],
                         [(side, 'it holds no locale sources, because '
                           + NO_SOURCES_REASON.rstrip('.'))
                          for side in ('old', 'new')])
        self.assertEqual(first_warning(self.summary), flat(i['text']))
        self.assertNotIn('Pass --', flat(self.summary))


@needs_clone
class WrapperOneTagFromTheFiles(_PrintedHeldRefuses, unittest.TestCase):
    """Two machines of one RHEL 9 build whose files hold no sources, given
    as its tag on both sides: both sides read that one tag, so nothing is
    compared. The one-commit block must not send the reader to the files
    already given; it points to the warning that says why they were not
    read as the build (false-negative-reviewer, 9.4b)."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-one-tag-')
        old = node_file('one-old.tar', cut_few(RHEL9), MID, sources=False)
        new = node_file('one-new.tar', cut_to_pair(RHEL9), MID, sources=False)
        cls.rc, cls.out = run_wrapper(MID, MID, '--old-node', old,
                                      '--new-node', new, out_dir=cls.out_dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def test_the_one_commit_block_points_to_why(self):
        """The warnings say both: why the files were not read as their
        builds (the first one, step0's), and that the two tags are one
        commit, with what can still show a change."""
        self.assertEqual(self.rc, 0, self.out[-2000:])
        r = run_report(self.out_dir)
        self.assertEqual((r['step2']['listed']['state'], r['run']['route'],
                          r['run']['word'], r['step11']['state']),
                         ('not compared', 'tags', 'tags', 'reported'))
        summary = self.out.split('AUDIT SUMMARY', 1)[1]
        self.assertEqual(summary_block(self.out, REINDEX)[:2],
                         nothing_compared_lines(r['run']['word']))
        i = early_one(r, 'step0', 'machine_falls_back_to_tags')
        self.assertEqual([(u['side'], u['why']) for u in i['data']['unread']],
                         [(side, 'it holds no locale sources, because '
                           + NO_SOURCES_REASON.rstrip('.'))
                          for side in ('old', 'new')])
        self.assertEqual(first_warning(summary), flat(i['text']))
        d = early_one(r, 'step1', 'same_commit')['data']
        self.assertEqual(d, {'old': MID, 'new': MID})
        rest = g._NOTHING_COMPARED_REST_STEP11.format(
            On='The ' + r['run']['word'])
        self.assertEqual(summary_warnings(self.out).count(flat(
            f"!! {d['old']} and {d['new']} are the same commit. Step 2 "
            f"compares nothing: it would compare upstream source against "
            f"itself. {rest}")), 1, self.out)
        # Step 11 ran: the files were given, and nothing asks for them.
        self.assertNotIn('With each machine\'s file (--old-node',
                         flat(self.out))
        assert_no_deleted_block(self, self.out)

    def test_no_rules_beside_each_locale_of_one_commit(self):
        self.assertEqual(rules_beside(self.out), ({}, [
            'Rules (step 2) are not set beside each locale: step 2 compared '
            'nothing, the two tags are one commit.']))


@needs_clone
class WrapperCutShortBeforeItWrites(unittest.TestCase):
    """A run cut short by SIGTERM (a kill) while
    latest-elN waits for the mirror leaves only its database in its folder,
    and says so: bash 3.2 hands the EXIT trap 0 after SIGTERM, so the
    sentence may not hang on the exit code (16.211)."""

    def test_sigterm_while_the_mirror_does_not_answer(self):
        out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-cut-')
        self.addCleanup(shutil.rmtree, out_dir, ignore_errors=True)
        earlier = os.path.join(out_dir, 'left-by-an-earlier-run.txt')
        with open(earlier, 'w', encoding='utf-8') as f:
            f.write('earlier\n')
        server = socket.socket()
        self.addCleanup(server.close)
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        server.settimeout(120)
        env = dict(os.environ, PG_GLIBC_AUDIT_OUT=out_dir,
                   PG_GLIBC_BUILD_MIRROR='http://127.0.0.1:%d/'
                   % server.getsockname()[1],
                   PG_GLIBC_BUILD_SOURCES_CACHE=os.path.join(out_dir + '-c'))
        self.addCleanup(shutil.rmtree, out_dir + '-c', ignore_errors=True)
        p = subprocess.Popen([os.path.join(REPO_ROOT, 'audit.sh'), OLD,
                              'latest-el9'], cwd=REPO_ROOT, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             start_new_session=True)
        try:
            # The run is waiting for the mirror's answer, which never comes.
            conn, _ = server.accept()
            self.addCleanup(conn.close)
            os.killpg(p.pid, signal.SIGTERM)
            got = p.communicate(timeout=60)[0].decode('utf-8', 'replace')
        finally:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
        # Killed by the signal; or bash's 128 + 15, as some bash report it.
        self.assertIn(p.returncode, (-signal.SIGTERM, 128 + signal.SIGTERM),
                      got)
        name = 'glibc-2.28..latest-el9'
        self.assertEqual(sorted(os.listdir(out_dir)),
                         [os.path.basename(earlier),
                          f'run.stopped.{name}.sqlite'])
        self.assertEqual(flat(got).count(LEFT_ONLY.format(out_dir, name)), 1,
                         got)


class HeldRun:
    """An audit.sh run stopped at one of its steps for a test to signal: a
    python3 earlier in PATH holds the step named until the test lets it go,
    so the signal lands while that step runs, every time."""

    HOLD = ('#!/bin/sh\n'
            'if printf \'%s\\n\' "$*" | grep -qE -- "$HOLD_WHAT"; then\n'
            '  : > "$HOLD_DIR/held"\n'
            '  while [ ! -e "$HOLD_DIR/go" ]; do sleep 0.02; done\n'
            'fi\n'
            'exec "$REAL_PYTHON3" "$@"\n')

    # A terminal of its own with a shell in it, audit.sh its child, as a
    # user's is; the shell's pid, their process group's, goes to the file its
    # first argument names. Killed, the terminal closes, and once the shell
    # has gone nothing can read it.
    TERMINAL = ('import os, pty, sys\n'
                'pid, fd = pty.fork()\n'
                'if pid == 0:\n'
                '    os.execv("/bin/bash", ["bash", "-c", "\\"$@\\"; exit"]\n'
                '             + ["sh"] + sys.argv[2:])\n'
                'with open(sys.argv[1] + ".new", "w") as f:\n'
                '    f.write(str(pid))\n'
                'os.rename(sys.argv[1] + ".new", sys.argv[1])\n'
                'try:\n'
                '    while os.read(fd, 65536):\n'
                '        pass\n'
                'except OSError:\n'
                '    pass\n')

    # Holds `place` between the database copied into the folder and its
    # removal from TMPDIR: run_store.move calls os.remove there.
    HALFWAY = ('import os, sys, time\n'
               'real = os.remove\n'
               'def remove(path, **k):\n'
               '    if sys.argv[1:2] == ["place"]:\n'
               '        d = os.environ["HOLD_DIR"]\n'
               '        open(d + "/held", "w").close()\n'
               '        while not os.path.exists(d + "/go"):\n'
               '            time.sleep(0.02)\n'
               '    real(path, **k)\n'
               'os.remove = remove\n')

    @classmethod
    def setUpClass(cls):
        cls.old = node_file('old.tar', cut_few(RHEL8), OLD, sources=False)
        cls.new = node_file('new.tar', cut_few(RHEL9), MID, sources=False)

    # A program that says it is held, and ends with STEP_CODE a moment after a
    # Ctrl-C comes to it. It sleeps a little at a time: a Ctrl-C that comes
    # right before a sleep begins does not cut that sleep.
    OWN_CODE = ('import os, signal, time\n'
                'def end(*_):\n'
                '    time.sleep(0.2)\n'
                '    os._exit(int(os.environ["STEP_CODE"]))\n'
                'signal.signal(signal.SIGINT, end)\n'
                'open(os.environ["HOLD_DIR"] + "/held", "w").close()\n'
                'for _ in range(1200):\n'
                '    time.sleep(0.05)\n')

    def start(self, args, hold='^$', env_extra=None, folder=None,
              terminal=False, programs=None):
        """audit.sh in a process group of its own, a step held; the folders
        it writes in (its output folder, FOLDER when given, and TMPDIR)
        and the hold's. In a TERMINAL, the process is the terminal's.
        PROGRAMS ({name: shell script}) go before those of PATH too."""
        work = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-')
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        out, tmp, bin_ = (os.path.join(work, d) for d in ('out', 'tmp', 'bin'))
        out = folder or out
        for d in (out, tmp, bin_):
            os.makedirs(d, exist_ok=True)
        with open(os.path.join(out, 'left-by-an-earlier-run.txt'), 'w',
                  encoding='utf-8') as f:
            f.write('earlier\n')
        for name, text in dict(programs or {}, python3=self.HOLD).items():
            fake = os.path.join(bin_, name)
            with open(fake, 'w', encoding='utf-8') as f:
                f.write(text)
            os.chmod(fake, 0o755)
        env = dict(os.environ, PG_GLIBC_AUDIT_OUT=out, TMPDIR=tmp,
                   PATH=bin_ + os.pathsep + os.environ['PATH'],
                   HOLD_WHAT=hold, HOLD_DIR=work,
                   REAL_PYTHON3=shutil.which('python3'),
                   **(env_extra or {}))
        run = [os.path.join(REPO_ROOT, 'audit.sh'), *args]
        if terminal:
            run = [sys.executable, '-c', self.TERMINAL,
                   os.path.join(work, 'pid'), *run]
        p = subprocess.Popen(run,
                             cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True)

        def stop():
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                # PermissionError: see run_left.
                pass
            p.wait()
            p.stdout.close()
        self.addCleanup(stop)
        return p, work, out, tmp

    def wait_held(self, p, work):
        deadline = time.monotonic() + 120
        while not os.path.exists(os.path.join(work, 'held')):
            if p.poll() is not None:
                self.fail('the run ended before the step was held: '
                          + p.stdout.read().decode('utf-8', 'replace'))
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)

    def run_left(self, p, seconds):
        """Whether a process of the run is still there after `seconds`.

        macOS answers EPERM, not ESRCH, while the group's last process has
        ended and is not yet reaped (measured 2026-11-16): none is running."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                os.killpg(p.pid, 0)
            except (ProcessLookupError, PermissionError):
                return False
            time.sleep(0.05)
        return True

    def assertEndsBy(self, p, sig, out, tmp, codes=None,
                     name='glibc-2.28..glibc-2.34'):
        try:
            p.wait(timeout=120)
        except subprocess.TimeoutExpired:
            self.fail('audit.sh did not end')
        # A process the run left holds its output open: stopped first, so
        # that the output can be read and the failure says what it printed.
        left = self.run_left(p, 10)
        if left:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        got = p.stdout.read().decode('utf-8', 'replace')
        self.assertFalse(left, 'a process of the run was left: ' + got)
        # Ended by the signal itself, as a run cut short ends today, or by
        # one of the codes the caller gives.
        self.assertIn(p.returncode, codes or (-sig,), got)
        stored = f'run.stopped.{name}.sqlite'
        self.assertEqual(sorted(os.listdir(out)),
                         ['left-by-an-earlier-run.txt', stored], got)
        self.cleaned(tmp, got)
        self.assertEqual(flat(got).count(LEFT_ONLY.format(out, name)), 1, got)
        state, code, why = self.ended(os.path.join(out, stored))
        # The code it ended with: 131 for a SIGQUIT, 128 and the signal
        # where the step ended by it before bash got its own; or none.
        self.assertEqual((state, code), (
            'stopped', p.returncode if p.returncode > 0 else None))
        self.assertTrue(why.startswith(
            f'the run stopped with exit code {code}' if code else
            'the run was ended from outside'), why)
        return got

    def cleaned(self, tmp, got):
        """on_exit has removed what is its to remove; the steps' TMPDIR goes
        with it or right after, once no step is left to use it."""
        self.assertEqual([n for n in os.listdir(tmp)
                          if not n.startswith('pg-glibc-steps.')], [], got)
        self.emptied(tmp)

    def emptied(self, tmp):
        """What on_exit does not remove from TMPDIR goes once the run and its
        step have ended, by a process of its own."""
        deadline = time.monotonic() + 60
        while os.listdir(tmp) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(os.listdir(tmp), [])

    def ended(self, path):
        """(state, exit code, why) of the run the database at PATH holds."""
        return rs.outcome(path)[1:]

    def go(self, work):
        open(os.path.join(work, 'go'), 'w').close()


@needs_clone
class WrapperKilledAlone(HeldRun, unittest.TestCase):
    """A signal to audit.sh alone (kill <pid>, pkill -f audit.sh) reaches no
    step it runs. Until the run's database is in its folder it waits for
    the local step under way, so that step cannot lay a file out again
    after on_exit removed it (16.339), and stops latest-elN, which may
    wait on the mirror
    for minutes; either way it then ends by that signal (a SIGQUIT, with
    131), or with the code of a step that ended first, and no process of the
    run is left. Once the
    database is there, a SIGTERM or a SIGHUP ends it at once, as before."""

    def test_while_each_machines_file_is_laid_out(self):
        for side, name, sig in (('old', 'old', signal.SIGTERM),
                                ('new', 'new', signal.SIGHUP)):
            with self.subTest(side=side, signal=sig.name):
                p, work, out, tmp = self.start(
                    (OLD, MID, '--old-node', self.old, '--new-node', self.new),
                    hold=r'--unpack \S*/' + name + r'\.tar ')
                self.wait_held(p, work)
                os.kill(p.pid, sig)
                time.sleep(0.5)
                open(os.path.join(work, 'go'), 'w').close()
                self.assertEndsBy(p, sig, out, tmp)

    def test_while_the_sides_are_resolved(self):
        """resolve writes its file in TMPDIR, which on_exit removes."""
        p, work, out, tmp = self.start((OLD, MID),
                                       hold='glibc_locale_data.py resolve ')
        self.wait_held(p, work)
        os.kill(p.pid, signal.SIGTERM)
        time.sleep(0.5)
        open(os.path.join(work, 'go'), 'w').close()
        self.assertEndsBy(p, signal.SIGTERM, out, tmp)

    def test_while_latest_waits_on_a_mirror_that_does_not_answer(self):
        """The kill does not wait on the mirror, and the step asking it is
        stopped: no process of the run is left to print after the prompt.
        Ctrl-C and Ctrl-\\ reach the whole group, and a step run in the
        background ignores both: audit.sh stops it itself."""
        for sig, group in ((signal.SIGTERM, False), (signal.SIGHUP, False),
                           (signal.SIGINT, True), (signal.SIGQUIT, True)):
            with self.subTest(signal=sig.name, group=group):
                server = socket.socket()
                self.addCleanup(server.close)
                server.bind(('127.0.0.1', 0))
                server.listen(1)
                server.settimeout(120)
                cache = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-c-')
                self.addCleanup(shutil.rmtree, cache, ignore_errors=True)
                p, work, out, tmp = self.start(
                    (OLD, 'latest-el9'), env_extra={
                        'PG_GLIBC_BUILD_MIRROR': 'http://127.0.0.1:%d/'
                        % server.getsockname()[1],
                        'PG_GLIBC_BUILD_SOURCES_CACHE': cache})
                conn, _ = server.accept()
                self.addCleanup(conn.close)
                (os.killpg if group else os.kill)(p.pid, sig)
                self.assertEndsBy(
                    p, sig, out, tmp, name='glibc-2.28..latest-el9',
                    codes=(131,) if sig == signal.SIGQUIT else None)

    def end_and_signal(self, step, p, sig):
        """STEP ends and SIG comes to audit.sh, before it runs again if that
        can be had: on Linux it is left the processor this test keeps busy,
        as a process that does not take it from another; elsewhere the one
        goes right after the other."""
        if not hasattr(os, 'sched_setaffinity'):
            os.kill(step, signal.SIGTERM)
            os.kill(p.pid, sig)
            return
        every = os.sched_getaffinity(0)
        here = {sorted(every)[p.pid % len(every)]}
        try:
            os.sched_setaffinity(step, every - here or every)
            os.sched_setscheduler(p.pid, os.SCHED_BATCH, os.sched_param(0))
            os.sched_setaffinity(p.pid, here)
            os.sched_setaffinity(0, here)
            os.kill(step, signal.SIGTERM)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    with open(f'/proc/{step}/stat', encoding='utf-8') as f:
                        if f.read().rpartition(')')[2].split()[0] == 'Z':
                            break
                except OSError:
                    break  # audit.sh has run, and taken its end
            os.kill(p.pid, sig)
        finally:
            os.sched_setaffinity(0, every)
            with contextlib.suppress(ProcessLookupError):
                os.sched_setaffinity(p.pid, every)
                os.sched_setscheduler(p.pid, os.SCHED_OTHER,
                                      os.sched_param(0))

    def test_a_signal_right_as_latest_ends(self):
        """bash can take the end of the step and forget it, and the run ends
        all the same."""
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT,
                    signal.SIGQUIT):
            with self.subTest(signal=sig.name):
                server = socket.socket()
                self.addCleanup(server.close)
                server.bind(('127.0.0.1', 0))
                server.listen(1)
                server.settimeout(120)
                cache = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-c-')
                self.addCleanup(shutil.rmtree, cache, ignore_errors=True)
                p, _, out, tmp = self.start(
                    (OLD, 'latest-el9'), env_extra={
                        'PG_GLIBC_BUILD_MIRROR': 'http://127.0.0.1:%d/'
                        % server.getsockname()[1],
                        'PG_GLIBC_BUILD_SOURCES_CACHE': cache})
                conn, _ = server.accept()
                self.addCleanup(conn.close)
                ps = subprocess.run(['ps', '-axo', 'pid=,ppid=,command='],
                                    capture_output=True, text=True,
                                    check=True).stdout
                [step] = re.findall(
                    r'(?m)^ *(\d+) +%d .*glibc_locale_data\.py latest '
                    % p.pid, ps)
                self.end_and_signal(int(step), p, sig)
                try:
                    p.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    self.fail('audit.sh waits for a step that has ended')
                got = p.stdout.read().decode('utf-8', 'replace')
                # By the signal, or with the step's own code where bash saw
                # the step end first; and that code can be noted before the
                # signal ends the run.
                step_code = 128 + signal.SIGTERM
                by = 131 if sig == signal.SIGQUIT else -sig
                self.assertIn(p.returncode, (by, step_code), got)
                state, code, _ = self.ended(os.path.join(
                    out, 'run.stopped.glibc-2.28..latest-el9.sqlite'))
                self.assertEqual(state, 'stopped', got)
                self.assertIn(code, (p.returncode if p.returncode > 0
                                     else None, step_code), got)
                self.cleaned(tmp, got)

    def test_once_the_run_writes_a_kill_ends_it_at_once(self):
        """Past the stretch where it waits, audit.sh does not wait for the
        step under way (here step 11): it ends when the signal comes, and
        leaves in TMPDIR only the steps' own folder, for as long as that
        step goes on (audit.sh's on_exit says why)."""
        p, work, out, tmp = self.start(
            (OLD, MID, '--old-node', self.old, '--new-node', self.new),
            hold=r'locale_order\.py --compare ')
        self.wait_held(p, work)
        os.kill(p.pid, signal.SIGTERM)
        try:
            got = p.communicate(timeout=10)[0].decode('utf-8', 'replace')
        except subprocess.TimeoutExpired:
            self.fail('audit.sh waited for the step under way')
        self.assertEqual(p.returncode, -signal.SIGTERM, got)
        self.assertNotIn('This run left', flat(got))
        self.assertEqual([n.split('.')[0] for n in os.listdir(tmp)],
                         ['pg-glibc-steps'], got)
        self.go(work)
        self.emptied(tmp)
        nothing_laid_out(out, tmp, pair_slug(OLD, MID))

    # Holds step 11 where it is about to list a machine's charmaps, both
    # measurements read, and says when it has ended.
    AT_THE_CHARMAPS = (
        'import sys\n'
        'if sys.argv[1:2] == ["--compare"]:\n'
        '    import atexit, os, time\n'
        '    d = os.environ["HOLD_DIR"]\n'
        '    atexit.register(lambda: open(d + "/done", "w").close())\n'
        '    def hold(event, args):\n'
        '        if (event == "os.listdir"\n'
        '                and str(args[0]).endswith("/charmaps")):\n'
        '            open(d + "/held", "w").close()\n'
        '            while not os.path.exists(d + "/go"):\n'
        '                time.sleep(0.02)\n'
        '    sys.addaudithook(hold)\n')
    # An rm half way through the machines' files, their charmaps gone and
    # the folder still there, while step 11 goes on to its end.
    HALF_REMOVED = (
        '#!/bin/bash\n'
        'if [[ "$*" == *pg-glibc-nodes.* ]]; then\n'
        '  for d in "$@"; do\n'
        '    case $d in -*) ;; *) /bin/rm -rf "$d"/*/charmaps ;; esac\n'
        '  done\n'
        '  : > "$HOLD_DIR/go"\n'
        '  for ((i = 0; i < 1200; i++)); do\n'
        '    [ ! -e "$HOLD_DIR/done" ] || break\n'
        '    sleep 0.05\n'
        '  done\n'
        '  [ ! -e "$HOLD_DIR/done" ] || : > "$HOLD_DIR/inside"\n'
        'fi\n'
        'exec /bin/rm "$@"\n')

    def test_the_step_left_stores_nothing_of_files_that_are_gone(self):
        """audit.sh alone is killed while step 11 is about to read the
        charmaps, and step 11 goes on to its end while the machines' files
        are being removed: it stores nothing, where it would have stored
        that the machines' charmaps cannot be read."""
        import sqlite3
        hook = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-h-')
        self.addCleanup(shutil.rmtree, hook, ignore_errors=True)
        with open(os.path.join(hook, 'sitecustomize.py'), 'w',
                  encoding='utf-8') as f:
            f.write(self.AT_THE_CHARMAPS)
        # With their sources and charmaps, so the pair is the two builds.
        old = node_file('old.tar', cut_few(RHEL8), OLD)
        new = node_file('new.tar', cut_few(RHEL9), MID)
        p, work, out, tmp = self.start(
            (OLD, MID, '--old-node', old, '--new-node', new),
            env_extra={'PYTHONPATH': hook},
            programs={'rm': self.HALF_REMOVED})
        self.wait_held(p, work)
        os.kill(p.pid, signal.SIGTERM)
        got = p.communicate(timeout=120)[0].decode('utf-8', 'replace')
        self.assertEqual(p.returncode, -signal.SIGTERM, got)
        self.assertTrue(os.path.exists(os.path.join(work, 'inside')),
                        'step 11 did not end while the files were removed')
        pair = pair_slug(g.without_arch(build_of(RHEL8)),
                         g.without_arch(build_of(RHEL9)))
        db = os.path.join(out, f'run.{pair}.sqlite')
        self.assertEqual(self.ended(db)[:2], ('stopped', None))
        c = sqlite3.connect(db)
        self.addCleanup(c.close)
        for table in ('step11', 'verdict', 'warning WHERE step = 11'):
            self.assertEqual(c.execute(
                f'SELECT count(*) FROM {table}').fetchall(), [(0,)], table)
        self.cleaned(tmp, got)
        nothing_laid_out(out, tmp, pair)


@needs_clone
class WrapperStoresHowItEnds(HeldRun, unittest.TestCase):
    """What on_exit and the script's last line leave of how a run ended, in
    its database and on its error output, where the run is cut, meets
    another of its pair, or cannot write (29.36)."""

    def test_a_signal_while_the_end_is_stored_does_not_cut_it(self):
        """As the second of Ctrl-C twice, `timeout` or a terminal that
        closes comes: while on_exit stores how the run ended."""
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig.name):
                p, work, out, tmp = self.start(
                    (OLD, MID, '--old-node', self.old),
                    hold=r'run_store\.py stopped ')
                self.wait_held(p, work)
                os.killpg(p.pid, sig)
                time.sleep(0.3)
                self.go(work)
                got = p.communicate(timeout=60)[0].decode('utf-8', 'replace')
                self.assertEqual(p.returncode, 2, got)
                name = f'run.stopped.{OLD}..{MID}.sqlite'
                state, code, why = self.ended(os.path.join(out, name))
                self.assertEqual((state, code), ('stopped', 2))
                self.assertIn('go together', why)
                self.assertEqual(os.listdir(tmp), [], got)

    def test_a_terminal_that_closes(self):
        """The hangup of a closed terminal, before the run's database is in
        its folder and after: where on_exit ran, the end is stored, though
        Python does not start on that terminal (macOS); where a second hangup
        ended bash before it, the database stays not ended, and goes with the
        rest if it was not in the folder yet."""
        for hold, name in ((r'--unpack \S*/new\.tar ',
                            f'stopped.{OLD}..{MID}'),
                           (r'filter_lc_collate_changes\.py ',
                            pair_slug(OLD, MID))):
            with self.subTest(hold):
                self.closed_at(hold, f'run.{name}.sqlite')

    def test_ctrl_backslash_with_the_machines_files(self):
        """SIGQUIT to the group while a file is laid out, and once the
        run's database is in its folder: on_exit runs, macOS's bash 3.2
        included, and nothing of the machines' files is left."""
        for hold, name in ((r'--unpack \S*/new\.tar ',
                            f'stopped.{OLD}..{MID}'),
                           (r'locale_order\.py --compare ',
                            pair_slug(OLD, MID))):
            with self.subTest(hold):
                p, work, out, tmp = self.start(
                    (OLD, MID, '--old-node', self.old, '--new-node',
                     self.new), hold=hold)
                self.wait_held(p, work)
                os.killpg(p.pid, signal.SIGQUIT)
                got = p.communicate(timeout=60)[0].decode('utf-8', 'replace')
                self.assertEqual(p.returncode, 131, got)
                state, code, why = self.ended(
                    os.path.join(out, f'run.{name}.sqlite'))
                self.assertEqual((state, code), ('stopped', 131), why)
                self.assertEqual(os.listdir(tmp), [], got)
                nothing_laid_out(out, tmp, pair_slug(OLD, MID))

    # Says that on_exit has begun its work, the signals ignored: tr is the
    # first program it runs, and nothing else in audit.sh runs it.
    TR = ('#!/bin/sh\n'
          ': > "$HOLD_DIR/cleaning"\n'
          'exec /usr/bin/tr "$@"\n')

    def closed_at(self, hold, name):
        p, work, out, tmp = self.start(
            (OLD, MID, '--old-node', self.old, '--new-node', self.new),
            hold=hold, terminal=True, programs={'tr': self.TR})
        self.wait_held(p, work)
        with open(os.path.join(work, 'pid'), encoding='utf-8') as f:
            pid = int(f.read())

        def stop():
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        self.addCleanup(stop)
        p.kill()
        p.wait()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                os.killpg(pid, 0)
            except (ProcessLookupError, PermissionError):
                break
            time.sleep(0.05)
        else:
            self.fail('the run outlived its terminal')
        self.emptied(tmp)
        path = os.path.join(out, name)
        if not os.path.exists(os.path.join(work, 'cleaning')):
            # In the folder already, it stays there; not yet, it went with
            # the rest.
            there = not name.startswith('run.stopped.')
            self.assertEqual(os.path.exists(path), there)
            if there:
                self.assertEqual(self.ended(path), ('not ended', None, None))
            return
        state, code, why = self.ended(path)
        self.assertEqual(state, 'stopped')
        self.assertIn(code, (None, 128 + signal.SIGHUP))
        self.assertTrue(why.startswith(
            f'the run stopped with exit code {code}' if code else
            'the run was ended from outside'), why)

    def test_cut_while_its_database_is_put_in_the_folder(self):
        """Copied there and not yet removed from TMPDIR: the copy goes, and
        the run's database is left as run.stopped, as that of any other run
        cut before then."""
        hook = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-h-')
        self.addCleanup(shutil.rmtree, hook, ignore_errors=True)
        with open(os.path.join(hook, 'sitecustomize.py'), 'w',
                  encoding='utf-8') as f:
            f.write(self.HALFWAY)
        p, work, out, tmp = self.start((OLD, MID),
                                       env_extra={'PYTHONPATH': hook})
        self.wait_held(p, work)
        self.assertIn('run.%s.sqlite' % pair_slug(OLD, MID), os.listdir(out))
        os.killpg(p.pid, signal.SIGTERM)
        self.assertEndsBy(p, signal.SIGTERM, out, tmp, codes=(
            -signal.SIGTERM, 128 + signal.SIGTERM))

    def test_two_runs_of_one_pair_in_one_folder(self):
        """The first, at its last line, does not say that the second ended,
        whose database took the place of its own: it stops, and says so.
        The database a run of these sides left when it stopped before its
        pair was named goes once a later one names it."""
        a, work_a, out, _ = self.start((OLD, MID),
                                       hold=r'run_store\.py ended ')
        self.wait_held(a, work_a)
        for end in ('', '-journal'):
            with open(os.path.join(out, f'run.stopped.{OLD}..{MID}.sqlite'
                                   + end), 'w', encoding='utf-8') as f:
                f.write('earlier\n')
        b, work_b, _, _ = self.start(
            (OLD, MID), hold=r'filter_lc_collate_changes\.py ', folder=out)
        self.wait_held(b, work_b)
        self.go(work_a)
        got = a.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertEqual(a.returncode, 2, got)
        self.assertIn('is not of this run any more', flat(got))
        db = os.path.join(out, 'run.%s.sqlite' % pair_slug(OLD, MID))
        self.assertEqual(self.ended(db), ('not ended', None, None))
        self.go(work_b)
        got = b.communicate(timeout=120)[0].decode('utf-8', 'replace')
        self.assertEqual(b.returncode, 0, got)
        self.assertEqual(self.ended(db), ('ended', 0, None))
        self.assertEqual([n for n in os.listdir(out)
                          if n.startswith('run.stopped.')], [])

    def test_a_folder_nothing_can_be_written_in(self):
        """The reason is printed all the same, and so is why the database
        could not be kept."""
        fd, taken = tempfile.mkstemp(prefix='pg-glibc-wrapper-killed-f-')
        os.close(fd)
        self.addCleanup(os.remove, taken)
        out = os.path.join(taken, 'out')
        p = subprocess.run([os.path.join(REPO_ROOT, 'audit.sh'), OLD, MID,
                            '--old-node', self.old], cwd=REPO_ROOT,
                           env=dict(os.environ, PG_GLIBC_AUDIT_OUT=out),
                           capture_output=True)
        got = flat(p.stderr.decode('utf-8', 'replace'))
        self.assertEqual(p.returncode, 2, got)
        self.assertTrue(got.startswith('error: --old-node and --new-node go '
                                       'together'), got)
        self.assertIn('error: run_store: ', got)
        self.assertEqual(got.count(LEFT_NOTHING.format(out)), 1, got)

    def test_the_error_output_closed(self):
        """What the run says goes to its database, and nothing of bash's
        own on the closed output."""
        out = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-c-')
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        p = subprocess.run(['bash', '-c', './audit.sh "$@" 2>&-', 'x', OLD,
                            MID, '--old-node', self.old], cwd=REPO_ROOT,
                           env=dict(os.environ, PG_GLIBC_AUDIT_OUT=out),
                           capture_output=True)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (2, b'', b''))
        self.assertEqual(self.ended(os.path.join(
            out, f'run.stopped.{OLD}..{MID}.sqlite')), (
                'stopped', 2, "error: --old-node and --new-node go together: "
                "one machine's file\n       alone compares nothing"))

    def failing(self, program, text):
        """audit.sh with TEXT, a shell script, run in PROGRAM's place."""
        work = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-s-')
        self.addCleanup(shutil.rmtree, work, ignore_errors=True)
        out, tmp, bin_ = (os.path.join(work, d) for d in ('out', 'tmp', 'bin'))
        for d in (out, tmp, bin_):
            os.makedirs(d)
        with open(os.path.join(bin_, program), 'w', encoding='utf-8') as f:
            f.write(text)
        os.chmod(os.path.join(bin_, program), 0o755)
        p = subprocess.run(
            [os.path.join(REPO_ROOT, 'audit.sh'), OLD, MID], cwd=REPO_ROOT,
            env=dict(os.environ, PG_GLIBC_AUDIT_OUT=out, TMPDIR=tmp,
                     PATH=bin_ + os.pathsep + os.environ['PATH'],
                     REAL_PYTHON3=shutil.which('python3')),
            capture_output=True)
        self.assertEqual(os.listdir(tmp), [])
        return p.returncode, flat(p.stderr.decode('utf-8', 'replace')), out

    def test_a_step_that_stops_the_run_and_says_nothing(self):
        rc, got, out = self.failing(
            'python3', '#!/bin/sh\ncase "$*" in *" resolve "*) exit 7 ;; '
            'esac\nexec "$REAL_PYTHON3" "$@"\n')
        self.assertEqual(rc, 7, got)
        self.assertTrue(got.startswith(
            'error: the run stopped, exit code 7, and printed no reason.'),
            got)
        self.assertEqual(self.ended(os.path.join(
            out, f'run.stopped.{OLD}..{MID}.sqlite')),
            ('stopped', 7, 'the run printed no reason; its exit code is 7'))

    def test_no_room_for_what_the_run_says(self):
        """The room is taken before anything can be kept there: what the
        program that takes it says is the reason, and the run does not say
        that there was none."""
        rc, got, out = self.failing(
            'head', '#!/bin/sh\necho "head: no space" >&2\nexit 1\n')
        self.assertEqual(rc, 1, got)
        self.assertTrue(got.startswith('head: no space'), got)
        self.assertNotIn('printed no reason', got)
        self.assertEqual(got.count(LEFT_NOTHING.format(out)), 1, got)
        self.assertEqual(os.listdir(out), [])


@needs_clone
class WrapperCutBesideAnEarlierRun(HeldRun, unittest.TestCase):
    """What a run cut short leaves in the folder where an earlier run of its
    pair left its own files: run.<pair>.sqlite never sits beside a page or a
    list of another run (29.37), and no file is left half written
    (29.40)."""

    # One commit twice, the shortest run there is.
    PAIR = f'{NEW}..{NEW}'
    LISTS = [f'step2_changed_collate.{PAIR}.txt',
             f'step2_removed_locales.{PAIR}.txt',
             f'step2_rules_characters.{PAIR}.tsv',
             f'measured_order_characters.{PAIR}.tsv',
             f'measured_order_confirm.{PAIR}.UTF8.sql',
             f'report.{PAIR}.html']
    # The one before 29.9 too, and its own database.
    EARLIER = LISTS + [f'report.{PAIR}.json', f'run.{PAIR}.sqlite']
    # Another pair of the same old side, whose name goes on after this one's
    # (16.109).
    OTHER = [f'measured_order_confirm.{PAIR}.4.UTF8.sql',
             f'report.{PAIR}.4.html']

    # One sleep, not a loop of them, which a Ctrl-C between two leaves going.
    HOLD = ('#!/bin/sh\n'
            'if printf \'%s\\n\' "$*" | grep -qE -- "$HOLD_WHAT"; then\n'
            '  : > "$HOLD_DIR/held"\n'
            '  exec sleep 60\n'
            'fi\n'
            'exec "$REAL_PYTHON3" "$@"\n')
    # Holds the run once `place` has ended: the rmdir after it.
    RMDIR = ('#!/bin/sh\n'
             '/bin/rmdir "$@"\n'
             ': > "$HOLD_DIR/held"\n'
             'exec sleep 60\n')
    # Holds the page's program with half of the page on the disk.
    HALF = ('import builtins, os, sys, time\n'
            'if sys.argv[0].endswith("report_html.py"):\n'
            '    real = builtins.open\n'
            '    def opened(path, mode="r", **k):\n'
            '        f = real(path, mode, **k)\n'
            '        if mode == "w":\n'
            '            write = f.write\n'
            '            def half(text):\n'
            '                write(text[:len(text) // 2])\n'
            '                f.flush()\n'
            '                d = os.environ["HOLD_DIR"]\n'
            '                real(d + "/held", "w").close()\n'
            '                while not os.path.exists(d + "/go"):\n'
            '                    time.sleep(0.02)\n'
            '                write(text[len(text) // 2:])\n'
            '            f.write = half\n'
            '        return f\n'
            '    builtins.open = opened\n')

    def hook(self, text):
        """A folder for PYTHONPATH whose sitecustomize is TEXT."""
        d = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-h-')
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, 'sitecustomize.py'), 'w',
                  encoding='utf-8') as f:
            f.write(text)
        return d

    def plant(self, out, names):
        for name in names:
            with open(os.path.join(out, name), 'w', encoding='utf-8') as f:
                f.write('left by an earlier run\n')

    def cut(self, sig, planted=(), late=(), sides=(NEW, NEW), **start):
        """A run held, given the files PLANTED before it began and those LATE
        once held, then cut by SIG to its group: what is in its folder. Its
        database says that it stopped, and holds the code it ended with. Where
        SIG ended bash there is none, or 128 and SIG: bash had seen by then
        that the program held had ended by it."""
        folder = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-o-')
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        self.plant(folder, planted)
        p, work, out, tmp = self.start(sides, folder=folder, **start)
        self.wait_held(p, work)
        self.plant(out, late)
        os.killpg(p.pid, sig)
        got = p.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertIn(p.returncode, (-sig, 128 + sig), got)
        self.cleaned(tmp, got)
        names = set(os.listdir(out)) - {'left-by-an-earlier-run.txt'}
        db = [n for n in names if re.fullmatch(r'run\..*\.sqlite', n)]
        self.assertEqual(len(db), 1, sorted(names))
        state, code, _ = self.ended(os.path.join(out, db[0]))
        self.assertEqual(state, 'stopped', got)
        self.assertIn(code, (None, 128 + sig) if p.returncode == -sig
                      else (p.returncode,), got)
        return out, names, flat(got)

    def test_once_its_database_is_in_the_folder(self):
        _, names, _ = self.cut(signal.SIGINT, self.EARLIER + self.OTHER,
                               programs={'rmdir': self.RMDIR})
        self.assertEqual(names, {f'run.{self.PAIR}.sqlite', *self.OTHER})

    def test_before_its_database_is_there(self):
        """The earlier run's database, which says that it ended, goes first
        and its files with it; its SQL files, which a program of their own
        removes, next. The run says that its database is all it left."""
        stopped = f'run.stopped.{self.PAIR}.sqlite'
        for hold, left in ((r'run_store\.py place ', []),
                           (r'locale_order\.py --remove-sql ',
                            [f'measured_order_confirm.{self.PAIR}.UTF8.sql'])):
            with self.subTest(hold):
                out, names, got = self.cut(
                    signal.SIGINT, self.EARLIER + self.OTHER, hold=hold)
                self.assertEqual(names, {stopped, *left, *self.OTHER})
                self.assertEqual(got.count(LEFT_ONLY.format(out, self.PAIR)),
                                 1, got)

    def test_no_file_is_left_half_written(self):
        """Ctrl-C with the page half written, and Ctrl-\\, which macOS's
        bash 3.2 does not run on_exit for by itself, as the page's program
        starts; beside it what a step cut in each other file leaves, put
        there by the test."""
        others = [n + '.partial' for n in self.OTHER]
        for sig, half, start in (
                (signal.SIGINT, self.LISTS[:-1],
                 {'env_extra': {'PYTHONPATH': self.hook(self.HALF)}}),
                (signal.SIGQUIT, self.LISTS, {'hold': r'report_html\.py '})):
            with self.subTest(sig.name):
                _, names, _ = self.cut(
                    sig, late=[n + '.partial' for n in half] + others, **start)
                self.assertEqual(
                    names, {f'run.{self.PAIR}.sqlite', *self.LISTS[:3],
                            *others})

    def test_the_page_half_written_when_audit_sh_alone_is_killed(self):
        """The page's program goes on once its .partial is gone, and cannot
        write the page: the database holds no word of that, which is the
        clean-up's doing."""
        p, work, out, _ = self.start(
            (NEW, NEW), env_extra={'PYTHONPATH': self.hook(self.HALF)})
        self.wait_held(p, work)
        partial = os.path.join(out, f'report.{self.PAIR}.html.partial')
        self.assertTrue(os.path.exists(partial))
        os.kill(p.pid, signal.SIGTERM)
        deadline = time.monotonic() + 60
        while os.path.exists(partial):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.002)
        self.go(work)
        got = p.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertEqual(p.returncode, -signal.SIGTERM, got)
        state, code, why = self.ended(
            os.path.join(out, f'run.{self.PAIR}.sqlite'))
        self.assertEqual((state, code), ('stopped', None))
        self.assertTrue(why.endswith('and printed no reason'), why)
        self.assertEqual([n for n in os.listdir(out) if 'report.' in n], [])

    def test_the_folder_is_a_file(self):
        """The run says so, and nothing of files it never wrote."""
        out = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-f-')
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        path = os.path.join(out, 'file')
        self.plant(out, ['file'])
        p = subprocess.run(
            [os.path.join(REPO_ROOT, 'audit.sh'), NEW, NEW], cwd=REPO_ROOT,
            env=dict(os.environ, PG_GLIBC_AUDIT_OUT=path), timeout=120,
            capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn('File exists', p.stderr)
        self.assertNotIn('.partial', p.stderr)

    # What `latest` writes for audit.sh, without a mirror.
    LATEST = ('import os, sys\n'
              'if sys.argv[1:2] == ["latest"]:\n'
              '    with open(sys.argv[3], "w") as f:\n'
              '        f.write("glibc-2.39\\nglibc-2.34-275.el9_8\\n")\n'
              '    os._exit(0)\n')

    def test_ctrl_backslash_once_latest_is_resolved(self):
        """Ctrl-\\ still ends the run through on_exit once latest-elN is
        resolved, on macOS's bash 3.2 too, which needs a trap for that."""
        out, names, _ = self.cut(
            signal.SIGQUIT, sides=(NEW, 'latest-el9'),
            env_extra={'PYTHONPATH': self.hook(self.LATEST)},
            programs={'rmdir': self.RMDIR})
        [db] = names
        self.assertEqual(self.ended(os.path.join(out, db))[:2],
                         ('stopped', 131))

    def test_ctrl_c_once_latest_is_resolved(self):
        """Ctrl-C is the run's again once latest-elN is resolved, even where
        the program under way ends with 0."""
        self.cut(signal.SIGINT, sides=(NEW, 'latest-el9'),
                 env_extra={'PYTHONPATH': self.hook(self.LATEST),
                            'OWN_CODE': self.OWN_CODE, 'STEP_CODE': '0'},
                 programs={'rmdir': '#!/bin/sh\n/bin/rmdir "$@"\n'
                                    'exec "$REAL_PYTHON3" -c "$OWN_CODE"\n'})

    def test_a_list_takes_its_name_whole(self):
        """write_list cut half way: nothing under the list's own name."""
        def items():
            yield 'aa_DJ'
            raise KeyboardInterrupt
        out = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-l-')
        self.addCleanup(shutil.rmtree, out, ignore_errors=True)
        with unittest.mock.patch.object(g, 'OUT_DIR', out):
            with self.assertRaises(KeyboardInterrupt):
                g.write_list('list.txt', items())
            self.assertEqual(os.listdir(out), ['list.txt.partial'])
            g.write_list('list.txt', ['aa_DJ', 'af_ZA'])
        self.assertEqual(os.listdir(out), ['list.txt'])
        with open(os.path.join(out, 'list.txt'), encoding='utf-8') as f:
            self.assertEqual(f.read(), 'aa_DJ\naf_ZA\n')


@needs_clone
class WrapperCutAsItEnds(HeldRun, unittest.TestCase):
    """A run cut as it ends, or where on_exit does not run: nothing of it is
    left in TMPDIR (29.43). And what a step's 0 or 1 is taken for (29.45)."""

    # Read by bash before audit.sh: sends it SEND once, right before the first
    # command of on_exit, as a signal that comes late does.
    AS_ON_EXIT_STARTS = (
        'set -T\n'
        "trap '[ \"${FUNCNAME[0]:-}\" != on_exit ] || "
        '[ "$BASH_SUBSHELL" != 0 ] || [ -e "$HOLD_DIR/sent" ] || '
        '{ : > "$HOLD_DIR/sent"; kill -"$SEND" $$; }\' DEBUG\n')
    # The step held ends by SEND before bash gets its own, and leaves a file
    # in its TMPDIR. RHEL's sh does not end by a SIGQUIT: 99 there.
    HOLD = ('#!/bin/sh\n'
            'if printf \'%s\\n\' "$*" | grep -qE -- "$HOLD_WHAT"; then\n'
            '  : > "$TMPDIR/left-by-the-step"\n'
            '  trap - "$SEND"\n'
            '  kill -"$SEND" $$\n'
            '  exit 99\n'
            'fi\n'
            'exec "$REAL_PYTHON3" "$@"\n')
    # The NTH makes its file and never says its name.
    MKTEMP = ('#!/bin/sh\n'
              'echo >> "$HOLD_DIR/made"\n'
              'f=$(/usr/bin/mktemp "$@") || exit\n'
              'if [ "$(grep -c "" "$HOLD_DIR/made")" = "$NTH" ]; then\n'
              '  : > "$HOLD_DIR/held"\n'
              '  exec sleep 60\n'
              'fi\n'
              'echo "$f"\n')
    SIGNALS = (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP)

    def late(self, sig, args, hold='^$'):
        env = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-e-')
        self.addCleanup(shutil.rmtree, env, ignore_errors=True)
        path = os.path.join(env, 'bash-env')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(self.AS_ON_EXIT_STARTS)
        p, work, out, tmp = self.start(
            args, hold=hold, env_extra={'BASH_ENV': path,
                                        'SEND': sig.name[3:]})
        got = p.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertTrue(os.path.exists(os.path.join(work, 'sent')), got)
        self.assertEqual(os.listdir(tmp), [], got)
        [db] = [n for n in os.listdir(out) if n.endswith('.sqlite')]
        return p.returncode, db, self.ended(os.path.join(out, db)), got

    def test_a_signal_as_on_exit_starts(self):
        """The step ends by the signal first, and bash gets its own once
        on_exit has begun: it goes on to its end, and the run's database
        says that it stopped. Two of the signals before that database is in
        its folder, two after."""
        for i, sig in enumerate(self.SIGNALS):
            hold, stopped = ((r'glibc_locale_data\.py resolve ', True),
                             (r'filter_lc_collate_changes\.py ', False))[i % 2]
            with self.subTest(signal=sig.name, hold=hold):
                rc, db, (state, code, _), got = self.late(
                    sig, (NEW, NEW), hold)
                self.assertEqual(db.startswith('run.stopped.'), stopped)
                self.assertEqual((state, code), ('stopped', rc), got)
                self.assertIn(rc, (128 + sig, 99) if
                              sig == signal.SIGQUIT else (128 + sig,))

    def test_a_signal_as_a_refused_run_ends(self):
        for sig in self.SIGNALS:
            with self.subTest(signal=sig.name):
                rc, _, (state, code, why), got = self.late(
                    sig, (OLD, MID, '--old-node', self.old))
                self.assertEqual((rc, state, code), (2, 'stopped', 2), got)
                self.assertIn('go together', why)

    def test_a_signal_as_a_whole_run_ends(self):
        for sig in self.SIGNALS:
            with self.subTest(signal=sig.name):
                rc, _, ended, got = self.late(sig, (NEW, NEW))
                self.assertEqual((rc, ended), (0, ('ended', 0, None)), got)

    def test_a_step_cut_is_not_one_that_refused(self):
        """The two steps whose failure the run says in words of its own, a
        file laid out and the measurements compared: ended by a signal, they
        refused nothing."""
        for sig, hold in ((signal.SIGINT, r'--unpack \S*/new\.tar '),
                          (signal.SIGTERM, r'locale_order\.py --compare ')):
            with self.subTest(hold):
                rc, _, (state, code, why), got = self.late(
                    sig, (OLD, MID, '--old-node', self.old, '--new-node',
                          self.new), hold)
                self.assertEqual((rc, state, code),
                                 (128 + sig, 'stopped', 128 + sig), got)
                for text in (flat(got), flat(why)):
                    self.assertNotIn('could not be used', text)
                    self.assertNotIn('could not compare', text)

    # OWN_CODE runs in place of the step. HeldRun's ends with a code of its
    # own on a Ctrl-C, as Python does where one comes as it starts (1) or
    # ends (0); not at once, so that audit.sh has its own Ctrl-C by then.
    ITS_OWN_CODE = ('#!/bin/sh\n'
                    'if printf \'%s\\n\' "$*" | grep -qE -- "$HOLD_WHAT"; '
                    'then\n'
                    '  exec "$REAL_PYTHON3" -c "$OWN_CODE"\n'
                    'fi\n'
                    'exec "$REAL_PYTHON3" "$@"\n')

    def test_a_ctrl_c_is_the_runs_whatever_its_step_ends_with(self):
        """A Ctrl-C ends the run, and its database holds no code, where the
        step under way ends with a code of its own: 0 is no reason to go on,
        and 1 refused nothing."""
        self.HOLD = self.ITS_OWN_CODE
        machines = (OLD, MID, '--old-node', self.old, '--new-node', self.new)
        for args, hold, code in (
                (machines, r'locale_order\.py --remove-sql ', 0),
                ((NEW, NEW), r'report_html\.py ', 0),
                (machines, r'--unpack \S*/new\.tar ', 1),
                (machines, r'locale_order\.py --compare ', 1)):
            with self.subTest(hold=hold, code=code):
                p, work, out, tmp = self.start(
                    args, hold=hold, env_extra={'OWN_CODE': self.OWN_CODE,
                                                'STEP_CODE': str(code)})
                self.wait_held(p, work)
                os.killpg(p.pid, signal.SIGINT)
                self.stopped_unblamed(p, out, tmp, -signal.SIGINT, None)

    def test_a_step_that_ends_with_1_refused_nothing(self):
        """Python's own code, for a Ctrl-C as it starts or an error of its
        own: the run stops with it, and blames no file and no measurement."""
        self.HOLD = self.ITS_OWN_CODE
        for hold in (r'--unpack \S*/old\.tar ', r'--unpack \S*/new\.tar ',
                     r'locale_order\.py --compare '):
            with self.subTest(hold):
                p, _, out, tmp = self.start(
                    (OLD, MID, '--old-node', self.old, '--new-node',
                     self.new), hold=hold,
                    env_extra={'OWN_CODE': 'raise SystemExit(1)'})
                self.stopped_unblamed(p, out, tmp, 1, 1)

    def stopped_unblamed(self, p, out, tmp, rc, code):
        """The run stopped by RC, CODE in its database, with neither step's
        refusal said."""
        got = p.communicate(timeout=60)[0].decode('utf-8', 'replace')
        self.assertEqual(p.returncode, rc, got)
        [db] = [n for n in os.listdir(out) if n.endswith('.sqlite')]
        state, stored, why = self.ended(os.path.join(out, db))
        self.assertEqual((state, stored), ('stopped', code), got)
        for text in (flat(got), flat(why)):
            self.assertNotIn('could not be used', text)
            self.assertNotIn('could not compare', text)
        self.emptied(tmp)

    def test_killed_with_no_clean_up(self):
        """SIGKILL, which on_exit never sees, while the machines' files are
        read. To audit.sh alone: they stay while the step left is there,
        and go after it. To the whole group: they go. The run's database
        stays in its folder, not ended."""
        # The step left ends once let go, with nothing compared.
        self.HOLD = HeldRun.HOLD.replace('done\n', 'done\n  exit 0\n')
        self.assertNotEqual(self.HOLD, HeldRun.HOLD)
        for group in (False, True):
            with self.subTest(group=group):
                p, work, out, tmp = self.start(
                    (OLD, MID, '--old-node', self.old, '--new-node',
                     self.new), hold=r'locale_order\.py --compare ')
                self.wait_held(p, work)
                (os.killpg if group else os.kill)(p.pid, signal.SIGKILL)
                p.wait()
                if not group:
                    time.sleep(0.5)
                    self.assertTrue(any('nodes' in n
                                        for n in os.listdir(tmp)))
                    self.go(work)
                self.emptied(tmp)
                self.assertEqual(self.ended(os.path.join(
                    out, 'run.%s.sqlite' % pair_slug(OLD, MID))),
                    ('not ended', None, None))

    def test_a_file_made_and_not_yet_named(self):
        """Cut while mktemp has made the file and audit.sh does not have its
        name."""
        for nth, sig in enumerate((*self.SIGNALS, signal.SIGINT), 1):
            with self.subTest(mktemp=nth, signal=sig.name):
                p, work, _, tmp = self.start(
                    (OLD, MID, '--old-node', self.old, '--new-node',
                     self.new), env_extra={'NTH': str(nth)},
                    programs={'mktemp': self.MKTEMP})
                self.wait_held(p, work)
                self.assertTrue(os.listdir(tmp))
                os.killpg(p.pid, sig)
                p.communicate(timeout=60)
                self.emptied(tmp)

    # Read by bash before audit.sh: holds the process that removes what on_exit
    # does not before its first command, the one after `exec 4>` that is not
    # audit.sh's own next (bash 3.2 gives both the same BASH_SUBSHELL).
    AS_THE_CLEANER_STARTS = (
        'set -T\n'
        "trap 'case ${forked:-}$BASH_COMMAND in "
        '"exec 4"*) forked=1 ;; '
        '"1trap "*|1SAID=*) forked= ;; '
        '1*) forked=; : > "$HOLD_DIR/held"; '
        'while [ ! -e "$HOLD_DIR/go" ]; do sleep 0.02; done ;; '
        "esac' DEBUG\n")

    def test_cut_before_the_cleaner_is_on_its_own(self):
        """The process that removes what on_exit does not is still in the
        run's group when a signal comes to it, as audit.sh starts: before its
        first command, and before its session."""
        self.HOLD = HeldRun.HOLD
        env = tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-e-')
        self.addCleanup(shutil.rmtree, env, ignore_errors=True)
        path = os.path.join(env, 'bash-env')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(self.AS_THE_CLEANER_STARTS)
        for sig, hold, extra in (
                (signal.SIGHUP, r'os\.setsid', {}),
                *((s, '^$', {'BASH_ENV': path}) for s in self.SIGNALS)):
            with self.subTest(signal=sig.name, hold=hold):
                p, work, _, tmp = self.start(
                    (NEW, NEW), hold=hold, env_extra={'NTH': '1', **extra},
                    programs={'mktemp': self.MKTEMP.replace('/held',
                                                            '/named')})
                self.wait_held(p, work)
                deadline = time.monotonic() + 60
                while not os.listdir(tmp) and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(os.listdir(tmp))
                os.killpg(p.pid, sig)
                p.wait(timeout=60)
                self.go(work)
                self.emptied(tmp)

    def test_started_as_sh(self):
        """macOS's bash 3.2 started as sh takes no process substitution
        unless it is told to."""
        out, tmp = (tempfile.mkdtemp(prefix='pg-glibc-wrapper-killed-s-')
                    for _ in range(2))
        for d in (out, tmp):
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        p = subprocess.run(
            ['bash', '--posix', os.path.join(REPO_ROOT, 'audit.sh'), OLD, MID,
             '--old-node', self.old], cwd=REPO_ROOT, capture_output=True,
            text=True, env=dict(os.environ, PG_GLIBC_AUDIT_OUT=out,
                                TMPDIR=tmp))
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn('go together', p.stderr)
        self.emptied(tmp)


@needs_clone
class WrapperNodeFileRefused(unittest.TestCase):
    """A node file that cannot be trusted, or node files given the wrong way,
    stop the run before the sides are read ('What was compared'): no step,
    no summary, and the message names the reason."""

    def setUp(self):
        self.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-node-bad-')
        self.addCleanup(shutil.rmtree, self.out_dir, ignore_errors=True)
        self.old = node_file('old.tar', cut_few(RHEL8), OLD, sources=False)
        self.new = node_file('new.tar', cut_few(RHEL9), MID, sources=False)

    def assertRefusedBeforeTheSides(self, *args, tags=(OLD, MID),
                                    untouched=True):
        """The run is refused, and a file already in its folder (an earlier
        run's, or the user's) is still there; a run refused before its pair
        was named says that no file there but its database is its own, one
        refused after it (untouched=False) does not (16.211)."""
        earlier = os.path.join(self.out_dir, 'step2_changed_collate.'
                               'glibc-2.28-1.el8..glibc-2.34-1.el9.txt')
        with open(earlier, 'w', encoding='utf-8') as f:
            f.write('left by an earlier run\n')
        name = '..'.join(tags)
        before = set(os.listdir(self.out_dir))
        rc, out = run_wrapper(*tags, *args, out_dir=self.out_dir)
        if untouched:
            # What the sentence says: the run left only its database there.
            self.assertEqual(set(os.listdir(self.out_dir)),
                             before | {f'run.stopped.{name}.sqlite'})
        self.assertEqual(rc, 2, out[-2000:])
        self.assertNotIn(COMPARED_BANNER, out)
        self.assertNotIn('Tag provenance', out)
        self.assertNotIn('AUDIT SUMMARY', out)
        self.assertTrue(os.path.exists(earlier))
        self.assertEqual(flat(out).count(LEFT_ONLY.format(self.out_dir, name)),
                         1 if untouched else 0, out[-2000:])
        self.assertEqual(flat(out).count('This run left'),
                         1 if untouched else 0)
        return flat(out)

    def copy_of(self, path, prefix=b'', cut=None):
        with open(path, 'rb') as f:
            data = f.read()
        dest = os.path.join(self.out_dir, 'changed.tar')
        with open(dest, 'wb') as f:
            f.write(prefix + data[:cut])
        return dest

    def test_one_file_alone(self):
        for args in (('--old-node', self.old), ('--new-node', self.new)):
            with self.subTest(args=args):
                self.assertIn('--old-node and --new-node go together',
                              self.assertRefusedBeforeTheSides(*args))

    def test_an_old_file_cut_short(self):
        cut = self.copy_of(self.old, cut=100000)
        out = self.assertRefusedBeforeTheSides('--old-node', cut,
                                            '--new-node', self.new)
        self.assertIn(f'{cut} is not a whole file written by --extract', out)
        self.assertIn("the old node's file could not be used", out)

    def test_text_printed_before_the_new_file(self):
        banner = self.copy_of(self.new, prefix=b'Welcome to el9\n')
        out = self.assertRefusedBeforeTheSides('--old-node', self.old,
                                            '--new-node', banner)
        self.assertIn('such as a login message', out)
        self.assertIn("the new node's file could not be used", out)

    def test_the_same_file_twice(self):
        """Step 11 refuses, and the characters file, the SQL and the page an
        earlier run left, and the report.json one before 29.9 and the data
        file step 11 wrote until 29.6c, are gone: a refused run leaves
        nothing that reads as its list."""
        stale = os.path.join(self.out_dir, 'measured_order_characters.'
                             + pair_slug(OLD, OLD) + '.tsv')
        sql = os.path.join(self.out_dir, 'measured_order_confirm.'
                           + pair_slug(OLD, OLD) + '.UTF8.sql')
        report = os.path.join(self.out_dir,
                              'report.' + pair_slug(OLD, OLD) + '.json')
        data = os.path.join(self.out_dir,
                            'step11.' + pair_slug(OLD, OLD) + '.data.json')
        page = report[:-len('.json')] + '.html'
        for path in (stale, sql, report, report + '.partial', data,
                     data + '.partial', page, page + '.partial'):
            with open(path, 'w', encoding='utf-8') as f:
                f.write('left by an earlier run\n')
        # The folders a run before 29.10b left each machine's file in go too;
        # another pair's stay.
        laid = [os.path.join(self.out_dir, f'node_file.{pair}.{side}',
                             'locales', 'C')
                for pair in (pair_slug(OLD, OLD), pair_slug(OLD, MID))
                for side in ('old', 'new')]
        for path in laid:
            os.makedirs(os.path.dirname(path))
            with open(path, 'w', encoding='utf-8') as f:
                f.write('left by an earlier run\n')
        out = self.assertRefusedBeforeTheSides('--old-node', self.old,
                                            '--new-node', self.old,
                                            tags=(OLD, OLD), untouched=False)
        self.assertIn('the two files hold the same measurement', out)
        self.assertIn(f'{COULD_NOT_COMPARE_NODES} {self.old} and {self.old}',
                      out)
        self.assertFalse(os.path.exists(stale))
        self.assertFalse(os.path.exists(sql))
        self.assertFalse(os.path.exists(report))
        self.assertFalse(os.path.exists(report + '.partial'))
        self.assertFalse(os.path.exists(data))
        self.assertFalse(os.path.exists(data + '.partial'))
        self.assertFalse(os.path.exists(page))
        self.assertFalse(os.path.exists(page + '.partial'))
        self.assertEqual([os.path.exists(path) for path in laid],
                         [False, False, True, True])

    def test_step_11_names_the_file_it_refuses(self):
        """By the path it was given, not by where it was laid out, which is
        gone when the run ends: on each side, a machine's file measured with
        another copy of locale_order.py."""
        for side, path in (('old', self.old), ('new', self.new)):
            with self.subTest(side=side):
                with tarfile.open(path) as tar:
                    data = json.load(tar.extractfile('locale_order.out'))
                data['corpus'] = '0' * 64
                other = os.path.join(self.out_dir, f'other-{side}.tar')
                with open(other, 'wb') as f:
                    f.write(lom.archive(json.dumps(data) + '\n', data,
                                        NO_SOURCES_DIR, NO_SOURCES_DIR)[0])
                files = {'old': self.old, 'new': self.new, side: other}
                out = self.assertRefusedBeforeTheSides(
                    '--old-node', files['old'], '--new-node', files['new'],
                    untouched=False)
                self.assertIn(f'{other} was measured over a different set of '
                              f'strings', out)
                self.assertNotIn('locale_order.out', out)

    def test_latest_with_the_machines_files(self):
        """A side typed as latest-elN stands for a machine not installed
        yet; the machine's file names the build it runs."""
        out = self.assertRefusedBeforeTheSides('--old-node', self.old,
                                            '--new-node', self.new,
                                            tags=(OLD, 'latest-el9'))
        self.assertIn('latest-el9 stands for a machine not installed yet',
                      out)

    def test_the_files_the_wrong_way_round(self):
        out = self.assertRefusedBeforeTheSides('--old-node', self.new,
                                            '--new-node', self.old)
        self.assertIn('pass the machine you upgrade FROM first', out)

    def test_a_second_run_lays_the_files_out_again(self):
        """The folders a run lays the files out in are its own: a second run
        in the same output folder reads its own files, never the first
        run's.

        The two runs are given different files on both sides, so a second run
        that read the first one's folders would print the first one's answer.
        """
        first = self.assertRefusedBeforeTheSides('--old-node', self.new,
                                              '--new-node', self.old)
        self.assertIn('pass the machine you upgrade FROM first', first)
        rhel10 = node_file('rhel10.tar', cut_few(RHEL10), NEW, sources=False)
        second = self.assertRefusedBeforeTheSides('--old-node', self.old,
                                               '--new-node', rhel10)
        self.assertIn("the new side given is glibc-2.34", second)
        self.assertNotIn('pass the machine you upgrade FROM first', second)

    def test_a_removed_file_is_made_again(self):
        """tearDownModule is called by test_build_sources too, in a process
        that may run this module's classes after it: the cut measurements it
        removed must not be handed out again. (A node file is keyed by its
        cut's path, so once the cut is made again under a new name an old
        node file is never asked for.)"""
        cut = cut_few(RHEL9)
        made = node_file('new.tar', cut, MID, sources=False)
        self.assertTrue(os.path.exists(cut) and os.path.exists(made))
        tearDownModule()
        self.assertFalse(os.path.exists(cut) or os.path.exists(made))
        again = cut_few(RHEL9)
        self.assertTrue(os.path.exists(again), again)
        self.assertTrue(os.path.exists(node_file('new.tar', again, MID,
                                                 sources=False)))

    def test_the_files_of_another_upgrade(self):
        rhel10 = node_file('rhel10.tar', cut_few(RHEL10), NEW, sources=False)
        out = self.assertRefusedBeforeTheSides('--old-node', self.new,
                                            '--new-node', rhel10)
        self.assertIn("the old side given is glibc-2.28: give that build's "
                      "tag, glibc-2.34", out)


# What audit.sh says when a run stops after step 11 compared the two
# measurements and before its report was printed (16.144).
STEP11_NOT_PRINTED = ('note: step 11 compared the two measurements before '
                      'the run stopped;')


def cut_in_a_write(test, db):
    """Leave the run's database DB as a step killed while it writes there
    does (kill -9, a power cut): with its journal."""
    w = subprocess.Popen([sys.executable, '-c', (
        'import sqlite3, time\n'
        f'c = sqlite3.connect({db!r}, isolation_level=None)\n'
        'c.execute("PRAGMA cache_size = 1")\n'
        'c.execute("BEGIN IMMEDIATE")\n'
        'c.execute("CREATE TABLE cut (x)")\n'
        'for i in range(3000):\n'
        '    c.execute("INSERT INTO cut VALUES (?)", ("x" * 900,))\n'
        'print("writing", flush=True)\n'
        'time.sleep(60)\n')], stdout=subprocess.PIPE)
    test.addCleanup(w.stdout.close)
    test.assertEqual(w.stdout.readline(), b'writing\n')
    w.kill()
    w.wait()
    test.assertTrue(os.path.getsize(db + '-journal'))


@needs_clone
class WrapperNamesStep11sReportWhenALaterStepStops(unittest.TestCase):
    """16.144: step 11 is worked out first and printed after 'What was
    compared' and step 2. When either of those stops the run, the exit code
    stays theirs, no summary is printed, and the run names the command that
    prints step 11's report from the run's database. Each stop injected by a
    sitecustomize: the sides refusing (a first clone with no network, say),
    step 2 failing. The machines' files hold no sources, so the pair is the two
    tags and the run's database is named for them."""

    def run_stopped(self, where):
        out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-stop11-')
        self.addCleanup(shutil.rmtree, out_dir, ignore_errors=True)
        hook = os.path.join(out_dir, 'hook')
        os.makedirs(hook)
        with open(os.path.join(hook, 'sitecustomize.py'), 'w',
                  encoding='utf-8') as fh:
            fh.write("import sys\n"
                     f"if {where}:\n"
                     "    sys.exit('injected: this step stops the run')\n")
        rc, out = run_wrapper(
            OLD, MID,
            '--old-node', node_file('old.tar', cut_few(RHEL8), OLD,
                                    sources=False),
            '--new-node', node_file('new.tar', cut_few(RHEL9), MID,
                                    sources=False),
            out_dir=out_dir, env_extra={'PYTHONPATH': hook})
        return out_dir, rc, out

    def test_each_stop_names_the_report(self):
        """The command as printed, run by a shell, prints the report kept for
        this test."""
        import subprocess
        import _harness
        for label, where in (
                ('sides', "sys.argv[0].endswith('glibc_locale_data.py') "
                          "and sys.argv[1:2] == ['sides']"),
                ('step 2', "sys.argv[0].endswith("
                           "'filter_lc_collate_changes.py')")):
            with self.subTest(stop=label):
                out_dir, rc, out = self.run_stopped(where)
                self.assertNotEqual(rc, 0, out[-2000:])
                self.assertIn('injected: this step stops the run', out)
                self.assertNotIn('AUDIT SUMMARY', out)
                self.assertNotIn('== STEP 11', out)
                lines = out.split('\n')
                at = lines.index(STEP11_NOT_PRINTED)
                self.assertEqual(lines[at + 1], '      its report, not '
                                 'printed above, is what this prints:')
                db = os.path.join(out_dir, 'run.%s.sqlite'
                                  % pair_slug(OLD, MID))
                self.assertEqual(lines[at + 2:], [
                    f'        python3 {_harness.REPO_ROOT}/scripts/'
                    f'locale_order.py --report {db}', ''])
                p = subprocess.run(['bash', '-c', lines[at + 2]],
                                   capture_output=True)
                self.assertEqual((p.returncode, p.stderr), (0, b''))
                # The report opens with how the run it is from ended.
                text = p.stdout.decode('utf-8')
                begins = text.index('Old machine: ')
                ended, report = text[:begins], text[begins:]
                import sqlite3
                c = sqlite3.connect(db)
                why, = c.execute('SELECT why FROM outcome').fetchone()
                c.close()
                self.assertEqual(ended, (
                    '!! The run this is from stopped before its end (exit '
                    'code 1). Why:\n' + ''.join(
                        f'   {x}\n' for x in why.split('\n')) + '\n'))
                self.assertIn('injected: this step stops the run', why)
                self.assertTrue(report.startswith('Old machine: '),
                                report[:300])
                _harness.answers_held({'report.txt': report})
        # The last run's again, its database cut in a write: a step after step
        # 11 killed there with audit.sh (kill -9, a power cut) leaves its
        # journal, which a reader opened read-only refuses
        # (run_store.rolled_back).
        cut_in_a_write(self, db)
        again = subprocess.run(['bash', '-c', lines[at + 2]],
                               capture_output=True)
        self.assertEqual((again.returncode, again.stderr, again.stdout),
                         (0, b'', p.stdout))
        self.assertFalse(os.path.exists(db + '-journal'))
        # stored_texts gives the encoding step 11 stored.
        import sqlite3
        import locale_order
        c = sqlite3.connect(db)
        c.execute("UPDATE step11_output SET encoding = 'iso8859-1'")
        c.commit()
        c.close()
        self.assertEqual(locale_order.stored_texts(db)[2], 'iso8859-1')


@needs_clone
class WrapperPageThatCannotBeWritten(unittest.TestCase):
    """The disk fills up (injected by a sitecustomize, where the page takes
    its name) when audit.sh writes the summary page, its last file: the run
    fails, and says why in its database too. The page is then written by
    hand from that database."""

    @classmethod
    def setUpClass(cls):
        cls.out_dir = tempfile.mkdtemp(prefix='pg-glibc-wrapper-no-page-')
        hook = tempfile.mkdtemp(prefix='pg-glibc-wrapper-no-page-hook-')
        with open(os.path.join(hook, 'sitecustomize.py'), 'w',
                  encoding='utf-8') as fh:
            fh.write("import os, sys\n"
                     "if sys.argv[0].endswith('report_html.py'):\n"
                     "    def full(a, b):\n"
                     "        assert os.path.getsize(a)\n"
                     "        raise OSError(28, 'No space left on device')\n"
                     "    os.replace = full\n")
        cls.db = os.path.join(cls.out_dir, f'run.{pair_slug(OLD, MID)}.sqlite')
        # Not through run_wrapper: check_report asks for the page of every
        # run that printed its summary.
        p = subprocess.run(
            [os.path.join(REPO_ROOT, 'audit.sh'), OLD, MID], cwd=REPO_ROOT,
            env=dict(os.environ, **NO_GPG, PG_GLIBC_AUDIT_OUT=cls.out_dir,
                     PYTHONPATH=hook), capture_output=True)
        shutil.rmtree(hook)
        cls.rc, cls.out = p.returncode, p.stdout.decode('utf-8')
        cls.err = p.stderr.decode('utf-8')
        cls.why = outcome_held(cls.rc, cls.err, cls.out_dir, {})

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.out_dir, ignore_errors=True)

    def reports(self):
        return sorted(n for n in os.listdir(self.out_dir)
                      if n.startswith('report.'))

    def test_the_run_fails_and_its_page_is_written_by_hand(self):
        why = ('error: cannot write the summary page of the run in '
               f'{self.db}: [Errno 28] No space left on device')
        self.assertEqual((self.rc, self.why), (1, why), self.err)
        self.assertIn('AUDIT SUMMARY', self.out)
        self.assertEqual(self.reports(), [])
        name = f'report.{pair_slug(OLD, MID)}.html'
        pages = []
        for cut in (False, True):
            if cut:
                cut_in_a_write(self, self.db)
            p = subprocess.run(
                [sys.executable, os.path.join(SCRIPTS_DIR, 'report_html.py'),
                 self.db], capture_output=True, text=True)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, '', ''))
            self.assertEqual(self.reports(), [name])
            path = os.path.join(self.out_dir, name)
            with open(path, encoding='utf-8') as fh:
                pages.append(re.sub(r'(data-d="generated">)[^<]*', r'\1T',
                                    fh.read()))
            os.remove(path)
        # The write cut short is undone, and the page is the same.
        self.assertEqual(pages[0], pages[1])
        self.assertFalse(os.path.exists(self.db + '-journal'))
        [box] = re.findall(r'<div class="banner" data-part="not ended"><pre>'
                           r'(.*?)</pre></div>', pages[0], re.S)
        self.assertEqual(html.unescape(box),
                         'The run this is from stopped before its end (exit '
                         f'code 1). Why:\n{why}')


@needs_clone
class WrapperRunFromInsideAnotherClone(unittest.TestCase):
    """16.156: audit.sh reads the clone 'What was compared' cloned and
    fetched (scripts/glibc), whatever directory the user runs it from. Until
    13.3 the order check and step 2 looked for a clone in the working
    directory first (find_repo): run from inside the user's own glibc
    checkout they read that one, and with each machine's file the run
    stopped with git's "bad object" (the machines' commits are made in
    scripts/glibc only); run from one of its subfolders, step 2 refused with
    "only 0 file(s)".

    The clone the run stands in is a user's older checkout, made before
    glibc-2.34: a step that reads it fetches the tags into it and prints
    that it does, whichever step it is. Read scripts/glibc and the run
    prints the published example whole and writes nothing there. It is a
    --shared clone of the suite's, whose origin is the suite's clone:
    objects through alternates, a fetch reads the suite's clone, and
    nothing the run might write reaches it."""

    @classmethod
    def setUpClass(cls):
        import subprocess
        cls.tmp = tempfile.mkdtemp(prefix='pg-glibc-other-clone-')
        cls.out_dir = os.path.join(cls.tmp, 'out')
        cls.other = os.path.join(cls.tmp, 'glibc')

        def git(*args):
            return subprocess.run(['git', '-C', cls.other, *args], check=True,
                                  capture_output=True, text=True).stdout

        subprocess.run(['git', 'clone', '-q', '--shared', '--no-checkout',
                        GLIBC_CLONE, cls.other], check=True,
                       capture_output=True)
        newer = [t for t in git('tag', '-l', 'glibc-2.3[4-9]*',
                                'glibc-2.4*').split('\n') if t]
        assert MID in newer, newer
        git('tag', '-d', *newer)
        cls.refs_before = git('for-each-ref')
        env = dict(os.environ, PG_GLIBC_AUDIT_OUT=cls.out_dir, **NO_GPG)
        p = subprocess.run([os.path.join(REPO_ROOT, 'audit.sh'), OLD, MID],
                           cwd=cls.other, env=env, capture_output=True)
        cls.rc = p.returncode
        cls.out = (p.stdout + p.stderr).decode('utf-8', 'replace')
        outcome_held(p.returncode, p.stderr.decode(
            'utf-8', 'backslashreplace'), cls.out_dir, {})
        check_report(cls.rc, cls.out, cls.out_dir)
        console_held(cls.out, cls.out_dir)
        cls.refs_after = git('for-each-ref')
        cls.fetched = os.path.exists(os.path.join(cls.other, '.git',
                                                  'FETCH_HEAD'))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_prints_the_published_example_whole(self):
        self.assertEqual(self.rc, 0, self.out)
        assert_prints_the_example(self, self.out, self.out_dir,
                                  'rhel8-to-rhel9-tags-only.txt')

    def test_writes_nothing_in_the_clone_it_stands_in(self):
        self.assertEqual(self.refs_after, self.refs_before)
        self.assertFalse(self.fetched)


class ExpectedConsolesNameTestsThatExist(unittest.TestCase):
    """Each console kept in tests/consoles, with the page of its run in
    tests/pages, and each answer of step 11 kept in tests/step11, names a
    test that exists, and the runs of a test are
    numbered from 0 with none missing: a test renamed or deleted would leave
    its files kept and read by no run, which the cleanups of console_held
    and _run_and_read, added only by a test that runs, cannot see."""

    def test_each_kept_console_names_a_test(self):
        import importlib
        # The files console_held counts; another (Finder's .DS_Store) is
        # none of the suite's.
        names = sorted(n for n in os.listdir(CONSOLES_DIR)
                       if n.endswith('.txt'))
        self.assertTrue(names)
        runs = {}
        for name in names:
            m = re.fullmatch(r'(test_\w+)\.(\w+)\.(\w+)\.(\d+)\.txt', name)
            self.assertIsNotNone(m, name)
            cls = getattr(importlib.import_module(m[1]), m[2], None)
            self.assertTrue(isinstance(cls, type)
                            and issubclass(cls, unittest.TestCase), name)
            if m[3] == 'setUpClass':
                self.assertIsNot(cls.setUpClass.__func__,
                                 unittest.TestCase.setUpClass.__func__, name)
            else:
                self.assertTrue(m[3].startswith('test')
                                and callable(getattr(cls, m[3], None)), name)
            runs.setdefault(name.rsplit('.', 2)[0], []).append(int(m[4]))
        for tid, ns in runs.items():
            self.assertEqual(sorted(ns), list(range(len(ns))), tid)
        # Each run that has a console has a page, and no other.
        self.assertEqual(sorted(n for n in os.listdir(PAGES_DIR)
                                if n.endswith('.html')),
                         [n[:-len('.txt')] + '.html' for n in names])

    def test_each_kept_answer_of_step_11_names_a_test(self):
        import importlib
        names = sorted(n for n in os.listdir(ANSWERS_DIR)
                       if not n.startswith('.'))
        self.assertTrue(names)
        runs = {}
        for name in names:
            m = re.fullmatch(r'(test_\w+)\.(\w+)\.(\w+)\.(\d+)\..+',
                             name)
            self.assertIsNotNone(m, name)
            cls = getattr(importlib.import_module(m[1]), m[2], None)
            self.assertTrue(isinstance(cls, type)
                            and issubclass(cls, unittest.TestCase), name)
            self.assertTrue(callable(getattr(cls, m[3], None)), name)
            runs.setdefault((m[1], m[2], m[3]), set()).add(int(m[4]))
        for tid, ns in runs.items():
            self.assertEqual(sorted(ns), list(range(len(ns))), tid)


if __name__ == '__main__':
    unittest.main()
