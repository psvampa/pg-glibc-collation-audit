"""Layer 1: the algorithmic core, with no git and no glibc clone.

Every case here freezes a failure this tool actually shipped, and its docstring
says which, because a test whose purpose is forgotten is a test somebody
deletes during a refactor.
"""
import ast
import bz2
import contextlib
import gzip
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

import _harness  # also puts scripts/ on sys.path
from _harness import SCRIPTS_DIR, flat

import glibc_locale_data as g
import glibc_tree
import filter_lc_collate_changes as f
import collation_keys as ck
import node_charmaps as nc
import test_published_claims as tpc


def listed_of(report, skipped=False):
    """What the character set check lists of REPORT for the summary, each
    file with what it settled of it, and, with SKIPPED, also what it left
    out because step 2 lists it already: from the facts it keeps
    (node_charmaps.charmap_facts, every changed pair given its sizes or
    None), by collation_keys.listed_sources, as step 2 and report_data
    draw them."""
    report = report._replace(sizes={p: report.sizes.get(p)
                                    for p in report.changed})
    return ck.listed_sources(nc.charmap_facts(report), skipped=skipped)


def collate(*body):
    """A minimal locale file with an LC_COLLATE block, as glibc writes them."""
    return '\n'.join(['comment_char %', 'escape_char /', '',
                      'LC_COLLATE', *body, 'END LC_COLLATE', ''])


class WhatTheWarningsAreTold(unittest.TestCase):
    """What the steps' `!!` are told of the run, by their arguments:
    whether step 11 compared (never, in a hand run: the comment of
    glibc_locale_data.STEP11_MEASURES), and what the tags' `!!` asks
    for."""

    def test_the_tags_warning_takes_build_or_none(self):
        """'build' asks to name the side as its build; 'none' asks for
        nothing."""
        for ask, words in (('build', 'name that side as its build'),
                           ('none', None)):
            with self.subTest(ask=ask):
                text = g.tag_sides_text(['glibc-2.28'], None, ask)
                if words:
                    self.assertIn(words, text)
                else:
                    self.assertTrue(text.endswith(
                        'Of its locale sources, this run read only what '
                        'that tag holds.'), text)

    def test_step_11_by_its_argument(self):
        """The C.UTF-8 `!!` says what measuring shows as its STEP11 says
        step 11 compared (c_utf8_bang); a hand run of step 2 says it did
        not (print_c_utf8), of either kind."""
        said = lambda step11: flat(f.c_utf8_bang('c_utf8_differs', [], True,
                                                 step11)[1])
        self.assertTrue(said(False).endswith(flat(f.C_NO_VERSION)))
        self.assertTrue(said(True).endswith(flat(f.C_NO_VERSION_STEP11)))
        tree = lambda *names: mock.Mock(names=set(names))
        for sides, differs, kind in (
                ((('t1', tree('aa_DJ'), 't1'), ('t2', tree('C'), 't2')),
                 set(), 'c_utf8_no_source'),
                ((('t1', tree('C'), 't1'), ('t2', tree('C'), 't2')),
                 {'C'}, 'c_utf8_differs')):
            with self.subTest(kind=kind):
                out, recs = _harness.held_warnings(
                    lambda: f.print_c_utf8(sides, differs))
                self.assertEqual([w['kind'] for w in recs], [kind])
                self.assertTrue(flat(out).endswith(flat(f.C_NO_VERSION)),
                                out)

    def test_the_C_UTF_8_sentence_with_step_11_keeps_the_probe(self):
        """With step 11 the sentence says what measuring shows, never what
        it found, and still names the probe, the one check of C.UTF-8 inside
        PostgreSQL where step 11's SQL tests none of it (16.210)."""
        self.assertIn(g.STEP11_MEASURES, f.C_NO_VERSION_STEP11)
        self.assertIn('sql/c_utf8_probe.sql, run on both machines, compares '
                      "C.UTF-8's order inside PostgreSQL.",
                      f.C_NO_VERSION_STEP11)
        self.assertNotIn('step 11', f.C_NO_VERSION)


class CorpusFloorIsShared(unittest.TestCase):
    """Every side that holds files refuses the same size of corpus, and the
    number is read in one place: glibc_locale_data.below_floor. That a tag's
    side and a machine's follow it is test_git_helpers.OneFloorForEverySide,
    on the clone; this class needs none."""

    def test_the_floor_is_read_in_one_place(self):
        """MIN_LOCALE_FILES is named by below_floor alone in scripts/, and
        below_floor is called only by the refusal that words it
        (_require_corpus, for every side that holds files). A second number
        typed anywhere is a second floor: until 7.1 the node modes took
        theirs from a --min-files default."""
        readers, callers = set(), set()
        for name in sorted(os.listdir(SCRIPTS_DIR)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(SCRIPTS_DIR, name), encoding='utf-8') as fh:
                tree = ast.parse(fh.read())
            for fn in ast.walk(tree):
                if not isinstance(fn, ast.FunctionDef):
                    continue
                for node in ast.walk(fn):
                    if (isinstance(node, (ast.Name, ast.Attribute))
                            and getattr(node, 'id', getattr(node, 'attr', None))
                            == 'MIN_LOCALE_FILES'):
                        readers.add((name, fn.name))
                    if (isinstance(node, ast.Call)
                            and getattr(node.func, 'id',
                                        getattr(node.func, 'attr', None))
                            == 'below_floor'):
                        callers.add((name, fn.name))
        self.assertEqual(readers, {('glibc_locale_data.py', 'below_floor')})
        self.assertEqual(callers, {
            ('glibc_locale_data.py', '_require_corpus')})

    def test_the_floor_follows_the_constant(self):
        for floor in (7, 4321):
            with self.subTest(floor=floor), \
                    mock.patch.object(g, 'MIN_LOCALE_FILES', floor):
                self.assertEqual(g.below_floor(floor - 1), floor)
                self.assertIsNone(g.below_floor(floor))


    def test_the_floor_is_below_every_pinned_tag_and_measured_node(self):
        """286 is glibc-2.12, the smallest tag the suite pins; 355 the
        smallest measured node."""
        self.assertLess(g.MIN_LOCALE_FILES, 286)
        self.assertGreater(g.MIN_LOCALE_FILES, 3)


class ScriptsParseOnTheOldestPythonTheyServe(unittest.TestCase):
    """locale_order.py runs on the machine measured, where RHEL 8's
    platform-python is 3.6 (README.md, docs/requirements.md); the rest runs
    where audit.sh does, which refuses a python3 older than 3.7. From #154
    to 10.2, two `:=` (3.8) made locale_order.py a SyntaxError on RHEL 8,
    measured on collaudit8, while CI, on the newest Python, saw nothing.

    ast.parse with feature_version refuses what the parser knows to be
    newer: `:=`, positional-only parameters, match. It does not refuse
    every newer form (f"{x=}", an f-string's own quotes nested inside it,
    a parenthesised with), and it does not check the library a script calls
    (str.isascii is 3.7); running --extract on the RHEL 8 fixture with
    platform-python is the check of the whole. A Python too old to refuse
    `:=` this way (3.9 accepts it) fails the control, so the test never
    passes without having checked."""

    OLDEST = {'locale_order.py': (3, 6)}

    def test_the_parser_here_refuses_a_newer_form(self):
        with self.assertRaises(SyntaxError):
            ast.parse('(u := 1)', feature_version=(3, 7))

    def test_every_script_parses_on_its_oldest_python(self):
        names = sorted(n for n in os.listdir(SCRIPTS_DIR) if n.endswith('.py'))
        self.assertIn('locale_order.py', names)
        for name in names:
            version = self.OLDEST.get(name, (3, 7))
            with self.subTest(script=name, python=version), \
                    open(os.path.join(SCRIPTS_DIR, name),
                         encoding='utf-8') as fh:
                ast.parse(fh.read(), filename=name, feature_version=version)


class GeneratedNames(unittest.TestCase):
    """"locale -a does not spell locales the way the audit printed them".

    Printing the SUPPORTED spelling sends people to COLLATE "sv_SE.UTF-8",
    which fails with `collation ... does not exist`.
    """

    def test_codeset_is_lowercased_and_punctuation_dropped(self):
        self.assertEqual(g.normalize_locale_name('sv_SE.UTF-8'), 'sv_SE.utf8')

    def test_modifier_is_preserved_after_the_codeset(self):
        self.assertEqual(g.normalize_locale_name('ca_ES.UTF-8@valencia'),
                         'ca_ES.utf8@valencia')

    def test_a_name_with_no_codeset_is_unchanged(self):
        self.assertEqual(g.normalize_locale_name('sv_FI@euro'), 'sv_FI@euro')
        self.assertEqual(g.normalize_locale_name('or_IN'), 'or_IN')

    def test_an_all_digit_codeset_gains_the_iso_prefix(self):
        self.assertEqual(g.normalize_locale_name('sv_SE.ISO-8859-1'),
                         'sv_SE.iso88591')
        self.assertEqual(g.normalize_locale_name('ja_JP.EUC-JP'),
                         'ja_JP.eucjp')


class CollateBounds(unittest.TestCase):
    """Where the LC_COLLATE block starts and ends, by a plain line
    reading (_harness.collate_bounds): test_glibc_reader compares
    glibc_reader with it on every real file."""

    def test_finds_the_block(self):
        text = 'LC_TIME\nx\nEND LC_TIME\nLC_COLLATE\ncopy "a"\nEND LC_COLLATE\n'
        self.assertEqual(_harness.collate_bounds(text), (4, 6))

    def test_an_unterminated_block_runs_to_end_of_file(self):
        text = 'LC_TIME\nEND LC_TIME\nLC_COLLATE\ncopy "a"\n'
        start, end = _harness.collate_bounds(text)
        self.assertEqual(start, 3)
        self.assertEqual(end, len(text.split('\n')))

    def test_no_block_returns_none(self):
        self.assertIsNone(_harness.collate_bounds('LC_TIME\nx\nEND LC_TIME\n'))

    def test_a_block_on_the_very_first_line_is_found(self):
        """The glibc <= 2.23 shape, and the whole of the old 2.24 version
        floor: a block at the very first line is found."""
        text = 'LC_COLLATE\ncopy "a"\nEND LC_COLLATE\n'
        self.assertEqual(_harness.collate_bounds(text), (1, 3))


class PrintCharacters(unittest.TestCase):
    """How the list reads on a terminal."""

    def printed(self, chars):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            f.print_characters(chars)
        return buf.getvalue()

    def test_a_character_a_terminal_would_not_show_is_its_code_point(self):
        """or_IN's change over 2.28..2.34 names U+0008, U+000F and U+001E."""
        out = self.printed(['W', '\x0f', ' '])
        self.assertIn('W (U+0057)', out)
        self.assertIn('U+000F', out)
        self.assertIn('U+0020', out)
        self.assertNotIn('\x0f', out)

    def test_a_long_list_is_wrapped_without_losing_or_splitting_an_entry(self):
        chars = [chr(0x0100 + i) for i in range(60)]   # Latin Extended-A
        out = self.printed(chars)
        self.assertIn('characters in the changed rules (60):', out)
        self.assertEqual(
            re.findall(r'(\S) \(U\+([0-9A-F]{4,6})\)', out),
            [(c, f'{ord(c):04X}') for c in chars])
        self.assertLessEqual(max(len(line) for line in out.splitlines()), 78)

    def test_wide_characters_are_counted_by_the_columns_they_take(self):
        """A CJK character takes two columns on a terminal (16.337)."""
        chars = [chr(0x4E00 + i) for i in range(60)]
        out = self.printed(chars)
        self.assertEqual(
            re.findall(r'(\S) \(U\+([0-9A-F]{4,6})\)', out),
            [(c, f'{ord(c):04X}') for c in chars])
        self.assertEqual(_harness.wide_lines(out), [])
        self.assertGreater(max(map(_harness.columns, out.splitlines())), 60)


class StepTwoPrintsWhatCompareRulesAnswered(unittest.TestCase):
    """Step 2's printing of glibc_tree.compare_rules' answers (step 9.2),
    driven with answers made by hand: two of the four ways the characters
    of a locale whose rules differ are printed -- not known, and named by
    no line -- come out of no real pair, and sort_out's refusal of a state
    it does not know comes out of none."""

    R = glibc_tree.Rules

    class Tree:
        def __init__(self, *names):
            self.names = list(names)

    def printed(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(*args)
        return out.getvalue()

    def report(self, got, differs):
        return _harness.Step2Report(
            'The sort rules localedef builds for each locale at a and at b:\n'
            '  %d name(s), locale files and locale.alias aliases: 0 the '
            'same, %d differ, 0 not compared.\n'
            % (len(differs), len(differs))
            + self.printed(f.print_differs, f.differ_groups(got, differs),
                           '/out/chars.tsv')
            + '\n' + _harness.STEP2_LISTED + ' (0): none\n',
            data=self.record(got, differs))

    def record(self, got, differs):
        """The record step 2 would write beside what report() prints."""
        return {'state': 'compared',
                'totals': {'names': len(differs), 'same': 0,
                           'differ': len(differs), 'not_compared': 0},
                'differ': f.differ_groups(got, differs),
                'added': {'state': 'none', 'rows': []}, 'removed': [],
                'unread': [], 'unbuilt': {'state': 'listed', 'names': []},
                'not_ascii': []}

    def test_each_of_the_four_printings(self):
        got = {
            'aa': self.R(glibc_tree.DIFFERS, 'a line it cannot name', None,
                         False),
            'bb': self.R(glibc_tree.DIFFERS, None, (), False),
            'cc': self.R(glibc_tree.DIFFERS, None, (0x41, 0x42), False),
            'dd': self.R(glibc_tree.DIFFERS, None, (0x41, 0x42), True),
            'ee': self.R(glibc_tree.DIFFERS, 'another', None, True),
        }
        r = self.report(got, sorted(got))
        self.assertEqual(r.differs, {'aa': (None, False), 'bb': ((), False),
                                     'cc': ([0x41, 0x42], False),
                                     'dd': (2, True), 'ee': (None, True)})
        groups = f.differ_groups(got, sorted(got))
        text = flat(self.printed(f.print_differs, groups,
                                 '/out/chars.tsv'))
        # Not known is never a count, and says why.
        self.assertIn('aa which characters is not known: a line it cannot '
                      'name', text)
        self.assertIn('ee which characters is not known: another a changed '
                      'line decides', text)
        # No character is said in words, never as 0.
        self.assertIn('bb the lines that count name no character', text)
        self.assertNotIn('0 character(s)', text)
        self.assertNotIn('(0)', text)

    def test_a_text_with_no_record(self):
        """A step 2 text whose run kept no record (a run by hand) is read
        strictly all the same; one that names entries not read is refused
        without one, which alone says which of them the totals count."""
        text = ('The sort rules localedef builds for each locale at a and '
                'at b:\n  0 name(s), locale files and locale.alias '
                'aliases: 0 the same, 0 differ, 0 not compared.\n\n'
                'Rules differ: none.\n\n' + _harness.STEP2_LISTED
                + ' (0): none\n')
        self.assertEqual(_harness.Step2Report(text).totals, (0, 0, 0, 0))
        unread = text.replace(
            '0 not compared.', '1 not compared.').replace(
            '\n\n' + _harness.STEP2_LISTED,
            "\n\nNot compared, not read among a machine's locale sources "
            "(1): zz (symlink on the old machine)\n\n"
            + _harness.STEP2_LISTED).replace('0 name(s)', '1 name(s)')
        with self.assertRaisesRegex(AssertionError, 'no record of the run'):
            _harness.Step2Report(unread)

    def test_names_with_one_answer_are_one_group_and_two_answers_two(self):
        got = {n: self.R(glibc_tree.DIFFERS, None, (0x57, 0x77), False)
               for n in ('sv_FI', 'sv_SE')}
        got['th_TH'] = self.R(glibc_tree.DIFFERS, None, (0x41,), True)
        groups = f.differ_groups(got, sorted(got))
        text = self.printed(f.print_differs, groups,
                            '/out/chars.tsv')
        self.assertIn('\n  sv_FI, sv_SE\n', text)
        self.assertIn('\n  th_TH\n', text)
        self.assertEqual(sorted(self.report(got, sorted(got)).differs),
                         ['sv_FI', 'sv_SE', 'th_TH'])

    def test_the_characters_file_says_not_known_never_an_empty_list(self):
        got = {'aa': self.R(glibc_tree.DIFFERS, 'why', None, True),
               'bb': self.R(glibc_tree.DIFFERS, None, (0x41,), False),
               'C': self.R(glibc_tree.DIFFERS, None, (0x42,), True)}
        # glibc's file C is C.UTF-8, as the step prints it (16.185).
        self.assertEqual(f.characters_rows(got, ['C', 'aa', 'bb']), [
            '# name\tstate\tevery rule can change\tcharacters',
            'C.UTF-8\tdiffers\tyes\tU+0042',
            'aa\tdiffers\tyes\tnot known: why',
            'bb\tdiffers\tno\tU+0041'])

    def test_sort_out_splits_by_the_sides_that_have_a_file(self):
        """Not by the words of `why`: an alias one side cannot resolve has
        files on both sides' trees, and is listed."""
        nc = glibc_tree.NOT_COMPARED
        got = {'new_only': self.R(nc, 'no file new_only on the old side',
                                  None, False),
               'old_only': self.R(nc, 'no file old_only on the new side',
                                  None, False),
               'doubt': self.R(nc, 'old side: x:3: something', None, False),
               'alias': self.R(nc, "an alias in the new side's locale.alias "
                                   "only", None, False),
               'same': self.R(glibc_tree.SAME, None, (), False),
               'diff': self.R(glibc_tree.DIFFERS, None, (0x41,), False)}
        old = self.Tree('old_only', 'doubt', 'same', 'diff')
        new = self.Tree('new_only', 'doubt', 'same', 'diff')
        rows = f.rule_rows(got, old, new, {})
        self.assertEqual({n: r.trees for n, r in rows.items()}, {
            'new_only': 'new', 'old_only': 'old', 'doubt': 'both',
            'alias': 'neither', 'same': 'both', 'diff': 'both'})
        self.assertEqual(f.sort_out(rows, {}),
                         (['diff'], ['new_only'], ['old_only'],
                          ['alias', 'doubt']))
        # An entry of a machine's sources not read is neither added nor
        # removed; one the other side's tree holds stays listed.
        self.assertEqual(f.sort_out(rows, {'new_only': [], 'old_only': [],
                                           'doubt': []}),
                         (['diff'], [], [], ['alias', 'doubt']))

    def test_sort_out_refuses_a_state_it_does_not_know(self):
        import run_store as rs
        got = {'x': rs.Rule('both', 'maybe', None, [], False, None, None)}
        with self.assertRaises(ValueError):
            f.sort_out(got, {})

    def test_the_listed_block_joins_both_sides_only_when_they_agree(self):
        nc = glibc_tree.NOT_COMPARED
        got = {'a': self.R(nc, 'old side: r; new side: r', None, False),
               'b': self.R(nc, 'old side: r; new side: r', None, False),
               'c': self.R(nc, 'old side: r; new side: s', None, False)}
        text = self.printed(f.print_listed, got, ['a', 'b', 'c'])
        self.assertTrue(text.startswith(
            '\n' + _harness.STEP2_NOT_COMPARED + '3):'), text)
        self.assertIn('\n     a, b: both sides: r\n', text)
        self.assertIn('\n     c: old side: r; new side: s\n', text)

    def test_nothing_listed_prints_nothing(self):
        self.assertEqual(self.printed(f.print_listed, {}, []), '')


class OneDiffForBothQuestions(unittest.TestCase):
    """split_raw: step 2 reads git's list of changed files (`--raw`) for
    what the new side deleted or renamed, which the summary's Removed lists.
    A line it cannot read must not drop a file from that list, and text with
    no list above it must not read as nothing removed. The split of a list
    from a patch below it is kept and tested: git writes one after the other
    when asked for both."""

    DIFF = (
        'diff --git a/localedata/locales/sv_SE b/localedata/locales/sv_SE\n'
        'index 111..222 100644\n'
        '--- a/localedata/locales/sv_SE\n'
        '+++ b/localedata/locales/sv_SE\n'
        '@@ -100,2 +100,3 @@\n-old\n+new\n')

    RAW = (':100644 100644 1a2b3c4 5d6e7f8 M\tlocaledata/locales/sv_SE\n'
           ':100644 100644 0a1b2c3 4d5e6f7 R087\t'
           'localedata/locales/aa_ER@saaho\tlocaledata/locales/ssy_ER\n'
           ':000000 100644 0000000 9a8b7c6 A\tlocaledata/locales/ckb_IQ\n'
           '\n')

    def refused(self, text):
        with self.assertRaises(SystemExit), \
                contextlib.redirect_stderr(io.StringIO()):
            f.split_raw(text)

    def test_the_list_is_the_name_status_and_the_rest_is_the_patch(self):
        status, patch = f.split_raw(self.RAW + self.DIFF)
        self.assertEqual(status, [
            'M\tlocaledata/locales/sv_SE',
            'R087\tlocaledata/locales/aa_ER@saaho\tlocaledata/locales/ssy_ER',
            'A\tlocaledata/locales/ckb_IQ'])
        self.assertEqual(patch, self.DIFF)

    def test_nothing_changed_is_two_empty_answers(self):
        self.assertEqual(f.split_raw(''), ([], ''))

    def test_a_list_line_of_another_shape_is_refused(self):
        for bad in (':100644 100644 1a2b3c4 5d6e7f8 M localedata/locales/x\n',
                    ':100644 M\tlocaledata/locales/x\n'):
            with self.subTest(line=bad):
                self.refused(bad + '\n' + self.DIFF)

    def test_a_list_cut_off_inside_a_line_is_refused(self):
        self.refused(':100644 100644 1a2b3c4 5d6e7f8 M\tlocaledata/locales/x')

    def test_a_patch_with_no_list_above_it_is_refused(self):
        self.refused(self.DIFF)


class LocaleSource(unittest.TestCase):
    """glibc's rule from a locale name to the file it is built from
    (localedata/Makefile builds locales/<name> with everything from the first
    dot up to any @ removed). Backlog 13.1: every spelling of a locale reaches
    one name."""

    def test_the_codeset_goes_and_the_modifier_stays(self):
        # The Makefile's sed takes everything from the first dot up to the
        # next @, or to the end. So a dot after the @ goes when it is the
        # first dot (glibc-2.12's SUPPORTED has tt_RU@iqtelif.UTF-8) and
        # stays when one came before it. No name has two dots today.
        for name, source in (('sv_SE.utf8', 'sv_SE'), ('sv_SE.UTF-8', 'sv_SE'),
                             ('sv_SE.iso885915', 'sv_SE'),
                             ('sv_FI.iso885915@euro', 'sv_FI@euro'),
                             ('ca_ES.UTF-8@valencia', 'ca_ES@valencia'),
                             ('C.utf8', 'C'), ('sv_SE', 'sv_SE'),
                             ('swedish', 'swedish'),
                             ('tt_RU@iqtelif.UTF-8', 'tt_RU@iqtelif'),
                             ('a.b.c', 'a'), ('sv_SE.utf8@x.y', 'sv_SE@x.y')):
            with self.subTest(name=name):
                self.assertEqual(g.locale_source(name), source)


class TheTemplateComparesByGlibcsRule(unittest.TestCase):
    """sql/collation_confirmation_template.sql lists the collations built
    from each locale on the list, and sorts the test values under one of
    them (backlog 13.1, step 11.2). Its listing reads each collation's
    locale from collcollate as the locale it is built from, and matches the
    list's names by the same rule. That regular expression must be
    glibc_locale_data.locale_source, so this reads it from the template and
    runs it over every collcollate PostgreSQL imported on the three machines
    (tests/locale_order/*.pg_collation.txt), plus spellings a name on the
    list can take. regexp_replace without flags replaces the first match
    only, hence count=1."""

    # Each statement as it was run on PostgreSQL 14 to 18 (steps 11.2 and
    # 11.4), its comments stripped and its whitespace collapsed outside
    # literals (test_published_claims.psql_script). A change to one is run on
    # PostgreSQL again and then written here.
    STOP = '\\set ON_ERROR_STOP on'
    IMPORT = ("DO $$ BEGIN IF (SELECT rolsuper FROM pg_roles WHERE rolname "
              "= current_user) THEN PERFORM "
              "pg_import_system_collations('pg_catalog'); END IF; END $$")
    LISTING = (
        "SELECT n AS listed, c.collname, c.collcollate, "
        "pg_encoding_to_char(c.collencoding) AS encoding, c.collversion, "
        "pg_collation_actual_version(c.oid) AS actual "
        "FROM unnest(ARRAY['<LOCALE>']) AS n "
        "LEFT JOIN pg_collation c ON c.collprovider = 'c' "
        "AND lower(regexp_replace(c.collcollate, '[.][^@]*', '')) "
        "= lower(regexp_replace(n COLLATE \"C\", '[.][^@]*', '')) "
        "ORDER BY n COLLATE \"C\", c.collname, encoding")
    TABLE = ("SET client_min_messages = warning",
             "DROP TABLE IF EXISTS pg_temp.collation_test",
             "RESET client_min_messages",
             "CREATE TEMPORARY TABLE pg_temp.collation_test "
             "(w text COLLATE \"<LOCALE>\")",
             "INSERT INTO pg_temp.collation_test VALUES ('<value1>'), "
             "('<value2>'), ('<value3>')",
             "CREATE INDEX ON pg_temp.collation_test (w)")
    # The guard after the INSERT (16.219): a column that is not under
    # glibc's locale data, or values still the placeholders, stops the run.
    GUARD = (
        "DO $$ DECLARE prov \"char\"; loc text; cname text; left_over bigint; "
        "BEGIN SELECT c.collprovider, c.collcollate, c.collname INTO prov, "
        "loc, cname FROM pg_attribute a JOIN pg_collation c ON c.oid = "
        "a.attcollation WHERE a.attrelid = 'pg_temp.collation_test'::regclass "
        "AND a.attname = 'w'; IF prov IS DISTINCT FROM 'c' THEN RAISE "
        "EXCEPTION "
        "'collation % has provider %, not libc; this template confirms "
        "glibc''s ' 'order only.', cname, prov; END IF; IF loc IN ('C', "
        "'POSIX') THEN RAISE EXCEPTION 'collation % is locale %, which "
        "PostgreSQL compares without glibc. ' 'Step 2''s list writes C.UTF-8 "
        "as C; run sql/c_utf8_probe.sql for it.', cname, loc; END IF; IF loc "
        "~* '^c[.]' THEN RAISE EXCEPTION 'collation % is locale %, which "
        "reads the opposite way; run ' 'sql/c_utf8_probe.sql for it.', "
        "cname, loc; END IF; SELECT count(*) INTO left_over FROM "
        "pg_temp.collation_test WHERE w ~ '^<value[0-9]+>$'; IF left_over > 0 "
        "THEN RAISE EXCEPTION '% value(s) are still the <valueN> placeholders; "
        "put the strings to ' 'compare in their place.', left_over; END IF; "
        "END $$")
    HEADING = "\\echo '--- ORDER BY under <LOCALE> ---'"
    # By the column, so under the collation the guard reads. A COLLATE of
    # its own here could name another locale than the column's, and C there
    # would sort by bytes past the guard.
    SORT = ("SELECT ROW_NUMBER() OVER (ORDER BY w, w COLLATE \"C\") AS pos, "
            "w FROM pg_temp.collation_test ORDER BY pos")
    DONE = "\\echo '=== done. diff this output against the other node. ==='"

    def test_the_template_s_regex_is_the_rule(self):
        text = self.template()
        found = re.findall(r"regexp_replace\([^;]*?'([^']+)', ''\)", text,
                           re.S)
        # The two sides of the listing's join. Read from what the collation
        # loads, never from its name: "sv_SE" is three collations, and
        # CREATE COLLATION mine (locale = 'sv_SE.utf8') is named mine.
        self.assertEqual(len(found), 2, found)
        self.assertEqual(len(set(found)), 1, found)
        # A server with standard_conforming_strings off reads a backslash in a
        # literal as an escape, and '\.' then matches any first character:
        # every name came back empty, measured on PostgreSQL 18.6.
        self.assertNotIn('\\', found[0])
        # glibc reads an alias in any case (Swedish is swedish), so the
        # listing lowers both sides, and lower() runs under C: under a
        # Turkish locale lower('I') is a dotless i and or_IN matched nothing
        # (measured on PostgreSQL 18.6).
        self.assertIn("lower(regexp_replace(c.collcollate, '", text)
        self.assertIn("lower(regexp_replace(n COLLATE \"C\", '", text)
        self.assertIn("FROM unnest(ARRAY['<LOCALE>']) AS n\nLEFT JOIN "
                      "pg_collation c", text)
        # The ISO_8859 spellings are where glibc's rule and PostgreSQL's
        # alias rule (`\.[A-Za-z0-9-]*`) part: glibc normalises the whole
        # codeset, so sv_SE.ISO_8859-1 loads sv_SE.iso88591.
        names = ['sv_SE.UTF-8', 'sv_FI.ISO-8859-15@euro', 'th_TH.TIS-620',
                 'sv_SE.ISO_8859-1', 'sv_FI.ISO_8859-15@euro']
        for machine in ('rhel8', 'rhel9', 'rhel10'):
            with open(os.path.join(_harness.TESTS_DIR, 'locale_order',
                                   f'{machine}.pg_collation.txt'),
                      encoding='utf-8') as fh:
                names += [ln.rstrip('\n').split('|')[2] for ln in fh if ln.strip()]
        self.assertGreater(len(names), 3000)
        wrong = [n for n in names
                 if re.sub(found[0], '', n, count=1) != g.locale_source(n)]
        self.assertEqual(wrong, [])

    @staticmethod
    def template():
        with open(os.path.join(_harness.REPO_ROOT, 'sql',
                               'collation_confirmation_template.sql'),
                  encoding='utf-8') as fh:
            return fh.read()

    @staticmethod
    def code(text):
        """`text` without its `--` comments, read as PostgreSQL's scanner
        reads them (src/backend/parser/scan.l, `comment`): from `--` to the
        end of the line, outside a quoted literal."""
        return re.sub(r"('(?:[^']|'')*')|--[^\n]*",
                      lambda m: m.group(1) or '', text)

    def statement(self, text, anchor):
        """The statement that starts at `anchor`, up to its `;`, without its
        comments. A `;` in a comment or a literal is not the statement's end:
        a cut that stopped there hid what follows from every assertion that
        something is absent. A missing or doubled anchor, or a missing `;`, is
        refused. What psql would not run at all is the next test's."""
        self.assertEqual(text.count(anchor), 1, anchor)
        body = self.code(text[text.index(anchor):])
        ends = [m.start() for m in re.finditer(r"'(?:[^']|'')*'|;", body)
                if m.group(0) == ';']
        self.assertTrue(ends, f'no ; after {anchor!r}')
        return body[:ends[0]]

    def test_psql_runs_every_statement(self):
        """A statement inside a block comment, or after a `\\q`, is never run:
        psql's scanner reads a block comment in an exclusive state where `;`
        and backslash commands are only text (src/fe_utils/psqlscan.l, `%x
        xc`, REL_18_6). Both machines then print nothing for it, the diff
        agrees, and every assertion here still reads the statement. So the
        template is read by psql's own rules (psql_script), which refuses a
        block comment and every psql command it does not model, and holds no
        psql command but the ones below."""
        kinds = {kind for kind, _, _, _ in tpc.psql_script(self.template())}
        self.assertEqual(kinds, {'sql', 'set', 'echo'})

    def test_the_template_runs_these_statements_and_nothing_else(self):
        """What the template runs, in order. Step 11.2 took out the lists of
        indexes, partition keys, columns and constraints, the view they
        read, the question about the database's default collation and both
        collversion queries: the template lists the collations and sorts.
        Forbidding the words of what went did not hold in 13.1 (a WHERE, a
        second JOIN, a LIMIT, a comma join each passed in turn), so the whole
        sequence is pinned: a statement added, dropped, moved or changed
        fails here, and a deliberate change is run on PostgreSQL again and
        then written above."""
        self.assertEqual(
            [words for _, _, words, _ in tpc.psql_script(self.template())],
            [self.STOP, self.IMPORT,
             self.LISTING, *self.TABLE, self.GUARD, self.HEADING, self.SORT,
             self.DONE])

    def test_every_mention_of_the_table_names_pg_temp(self):
        """16.341: `DROP TABLE IF EXISTS collation_test` looked the name up
        in the whole search_path (RelnameGetRelid, namespace.c, REL_14 to
        REL_18), and with `search_path = app, public` it dropped a user's
        public.collation_test, its row with it (measured on PostgreSQL 14 to
        18, handoff-19.1-2026-11-15). Named pg_temp, each statement reaches
        this session's own temporary schema and nothing else
        (LookupExplicitNamespace); left bare, a statement could still reach a
        user's table of that name, even one in a schema listed before
        pg_temp. So every mention in the code, comments aside, is
        pg_temp.collation_test, and there are seven: the DROP, the CREATE,
        the INSERT, the index, and the guard's two and the sort's reads."""
        code = self.code(self.template())
        prefixes = re.findall(r'([\w.]*)\bcollation_test\b', code)
        self.assertEqual(prefixes, ['pg_temp.'] * 7)

    def test_the_version_query_is_the_one_measured(self):
        """The listing, word for word. It starts from the list, so a name
        that matches no collation still prints a row: a locale this database
        does not have, or <LOCALE> left unreplaced. Both sides go through
        glibc's rule, and lower() under C, so a spelling or an alias in
        another case matches and a Turkish database loses nothing. It
        prints the glibc version recorded for each collation and the one the
        server runs; they differ only where glibc changed after the version
        was recorded, and equal ones prove nothing. Its ORDER BY reads the
        names under C and
        ends in the encoding: under the database's default collation th_TH
        and its alias thai changed places between an en_US and a C.UTF-8
        database, and the three collations named sv_SE (LATIN1, LATIN9,
        UTF8), which tie on n and collname, changed order between databases
        and between clusters (measured on PostgreSQL 14 to 18, step 11.2):
        differences between two machines that are not glibc's."""
        self.assertEqual(
            flat(self.statement(self.template(), 'SELECT n AS listed')),
            self.LISTING)

    def test_the_sort_is_the_one_measured(self):
        """The statement whose output the two machines' diff compares. The
        position comes from the column's order with C after it, which only
        states the intent: PostgreSQL already breaks a strcoll tie by bytes
        for every libc collation (varlena.c). A WHERE, a LIMIT or another
        ORDER BY here changes or empties what both machines print alike,
        and the diff agrees over nothing."""
        self.assertEqual(
            flat(self.statement(self.template(), 'SELECT ROW_NUMBER()')),
            self.SORT)


class ReadingCharsReadsLikeGlibc(unittest.TestCase):
    """The comment and escape characters a file is read with, found the way
    glibc's reader finds the directives, not by their spelling (review of
    backlog 13.7). get_ident keeps the character after an escape inside a
    word and lr_next joins a line ending in the escape to the next, so these
    are the directive to localedef, between two categories, where it acts."""

    BASE = collate('<a>')

    def hidden(self, line):
        return self.BASE.replace('\nLC_COLLATE\n', f'\n{line}LC_COLLATE\n', 1)

    def test_a_plain_file_settles(self):
        self.assertEqual(g.reading_chars(self.BASE), ('%', '/'))

    def test_a_directive_spelt_with_the_escape_does_not_settle(self):
        for line in ('comment_c/har #\n', 'comment_/\nchar #\n',
                     'escape_c/har \\\n'):
            with self.subTest(line=line):
                self.assertIsNone(g.reading_chars(self.hidden(line)))

    def test_a_continued_comment_line_drops_only_itself(self):
        """lr_token drops a physical line that opens with the comment
        character, and when that line is continued the logical line goes on
        with the next one: the directive below it is read. Without the drop
        the two would be read as one comment and the directive missed."""
        self.assertEqual(g._directive_words(['# note \\', 'comment_char %']),
                         ['comment_char'])
        self.assertEqual(g._directive_words(['# note', 'comment_char %']),
                         ['comment_char'])
        # lr_token skips white space before it looks for the comment
        # character, and that skip runs on into a continued line (round 2 of
        # false-negative-reviewer: either form, read as text, hid the
        # directive and left the characters settled and wrong).
        for lines in (['  # note \\', 'comment_char %'],
                      ['   \\', '# note \\', 'comment_char %']):
            with self.subTest(lines=lines):
                self.assertEqual(g._directive_words(lines), ['comment_char'])
        for line in ('  % note /\ncomment_c/har #\n',
                     '   /\n% note /\ncomment_c/har #\n'):
            with self.subTest(line=line):
                self.assertIsNone(g.reading_chars(self.hidden(line)))

    def test_the_control_a_commented_directive_settles(self):
        """Under `comment_char %` this line is a comment to glibc too."""
        self.assertEqual(g.reading_chars(self.hidden('% comment_char #\n')),
                         ('%', '/'))


# --- step 2's character set check (backlog 13.7, PR B) ----------------------

_PROLOG = ('<code_set_name> TEST', '<comment_char> %', '<escape_char> /',
           '<mb_cur_min> 1', '<mb_cur_max> 4')


def charmap(*body, prolog=_PROLOG, tail=()):
    """A charmap as glibc's files are written: prolog, body, END CHARMAP."""
    return '\n'.join([*prolog, 'CHARMAP', *body, 'END CHARMAP', *tail, ''])


class CharmapReader(unittest.TestCase):
    """read_charmap models charmap.c strictly: what it reads it reads as
    glibc does, and any other shape is Unsettled, which keeps every build in
    that charmap listed. The prototype it replaced counted only data lines at
    column 0, so an indented line glibc reads was skipped in silence."""

    def test_singles_and_ranges_get_glibc_s_bytes(self):
        cm = ck.read_charmap(charmap('<U0041>     /x41         A',
                                     '<U0100>..<U0102> /xc4/x80 <A>'), 'T')
        self.assertEqual(ck.key(cm, 0x41), '/x41')
        self.assertEqual(ck.key(cm, 0x101), '/xc4/x81')
        self.assertIsNone(ck.key(cm, 0x103))
        self.assertEqual(cm.code_set_name, 'TEST')

    def test_the_first_definition_wins_whatever_the_spelling(self):
        """charmap.c stores <U> names as U and eight digits, and the hash
        keeps the first (charmap.c:983-984)."""
        cm = ck.read_charmap(charmap('<U00000041> /x41', '<U0041> /x42'), 'T')
        self.assertEqual(ck.key(cm, 0x41), '/x41')

    def test_an_indented_data_line_is_read(self):
        cm = ck.read_charmap(charmap('<U0041> /x41', '   <U0042> /x42'), 'T')
        self.assertEqual(ck.key(cm, 0x42), '/x42')

    def test_a_comment_line_ending_in_the_escape_drops_only_itself(self):
        """linereader.c:216-231@2.39, measured in M3 of the 13.7 handoff."""
        cm = ck.read_charmap(charmap('% a comment /', '<U0042> /x42'), 'T')
        self.assertEqual(ck.key(cm, 0x42), '/x42')

    def test_width_sections_after_the_body_are_skipped(self):
        cm = ck.read_charmap(charmap('<U0041> /x41',
                                     tail=('WIDTH', '<U0041> 1', 'END WIDTH',
                                           'WIDTH_DEFAULT 1')), 'T')
        self.assertEqual(ck.key(cm, 0x41), '/x41')

    def test_body_lines_glibc_reads_another_way_are_unsettled(self):
        bad = {'one hex digit': ['<U0041> /x4 A'],
               # /x4 then /x42 would read as one byte if one digit passed:
               # the byte count alone does not catch it.
               'one hex digit, then a byte': ['<U0041> /x4/x42 A'],
               'decimal byte': ['<U0041> /d65'],
               'seventeen bytes': ['<U0041> ' + '/x41' * 17],
               'more bytes than mb_cur_max': ['<U0041> /x41/x42/x43/x44/x45'],
               'absolute range': ['<U0041>...<U0043> /x41'],
               'decimal range': ['<U0041>....<U0043> /x41'],
               'step range': ['<U0041>..(2)..<U0043> /x41'],
               'a name that is not <U>': ['<ch> /x41'],
               'lower-case u': ['<u0041> /x41'],
               'an escape inside the name': ['<U00/41> /x41'],
               'garbage after the bytes': ['<U0041> /x414'],
               'a data line continued': ['<U0041> /x41 A /', '<U0042> /x42'],
               'a range that ends below its start': ['<U0045>..<U0041> /x45'],
               'a range past one byte': ['<U0000>..<U0002> /xfe'],
               'overlapping ranges': ['<U0100>..<U0105> /xc4/x80',
                                      '<U0104>..<U0108> /xc5/x80'],
               'a single inside a range': ['<U0100>..<U0105> /xc4/x80',
                                           '<U0103> /xc6/x80'],
               'END of another section': ['<U0041> /x41', 'END WIDTH'],
               'a line of no shape': ['<U0041> /x41', 'nonsense']}
        for why, body in bad.items():
            with self.subTest(why):
                with self.assertRaises(ck.Unsettled):
                    ck.read_charmap(charmap(*body), 'T')

    def test_prologs_and_ends_it_does_not_model_are_unsettled(self):
        bad = {'include': _PROLOG + ('<include> X',),
               'repertoiremap (H10)': _PROLOG + ('<repertoiremap> X',),
               'escape_char |': ('<code_set_name> T', '<escape_char> |'),
               'comment_char !': ('<code_set_name> T', '<comment_char> !'),
               'mb_cur_max twice': _PROLOG + ('<mb_cur_max> 4',),
               'mb_cur_min over mb_cur_max': ('<code_set_name> T',
                                              '<mb_cur_min> 4',
                                              '<mb_cur_max> 2'),
               'no code_set_name': ('<comment_char> %', '<escape_char> /')}
        # A word glibc reads as a keyword is no name: it stores none
        # (round 4 of the PR D review).
        for word in ('CHARMAP', 'END', 'WIDTH', 'WIDTH_VARIABLE',
                     'WIDTH_DEFAULT'):
            bad[f'<code_set_name> {word}'] = (f'<code_set_name> {word}',
                                              ) + _PROLOG[1:]
        for why, prolog in bad.items():
            with self.subTest(why):
                with self.assertRaises(ck.Unsettled):
                    ck.read_charmap(charmap('<U0041> /x41', prolog=prolog),
                                    'T')
        with self.subTest('no END CHARMAP: a truncated file'):
            with self.assertRaises(ck.Unsettled):
                ck.read_charmap('\n'.join(_PROLOG + ('CHARMAP',
                                                      '<U0041> /x41')), 'T')
        with self.subTest('END of something else, and no END CHARMAP'):
            with self.assertRaises(ck.Unsettled):
                ck.read_charmap('\n'.join(_PROLOG + ('CHARMAP', '<U0041> /x41',
                                                      'END WIDTH', '')), 'T')
        with self.subTest('the file ends inside WIDTH'):
            with self.assertRaises(ck.Unsettled):
                ck.read_charmap(charmap('<U0041> /x41',
                                        tail=('WIDTH', '<U0041> 1')), 'T')


class CharmapDelta(unittest.TestCase):
    """K: the code points whose bytes differ, are added or removed. The
    time-gate prototype counted U+20086 and U+20088 of GB18030 as changed
    (2.34 -> 2.39: 38 against 30), because they moved from single lines to
    a range with the same bytes."""

    def k(self, old, new):
        return ck.delta(ck.read_charmap(charmap(*old), 'T'),
                        ck.read_charmap(charmap(*new), 'T'))

    def test_a_move_between_a_single_and_a_range_is_no_change(self):
        singles = ['<U0100> /xc4/x80', '<U0101> /xc4/x81', '<U0102> /xc4/x82']
        ranged = ['<U0100>..<U0102> /xc4/x80']
        self.assertEqual(self.k(singles, ranged), set())
        self.assertEqual(self.k(ranged, singles), set())

    def test_added_removed_and_other_bytes(self):
        old = ['<U0041> /x41', '<U0042> /x42', '<U0044> /x44']
        new = ['<U0041> /x61', '<U0043> /x43']
        self.assertEqual(self.k(old, new), {0x41, 0x42, 0x43, 0x44})
        kk = ck.K(self.k(old, new), ck.read_charmap(charmap(*old), 'T'),
                  ck.read_charmap(charmap(*new), 'T'))
        self.assertEqual((kk.size, kk.added, kk.removed), (4, 1, 2))

    def test_swapped_duplicates_change_the_key(self):
        self.assertEqual(self.k(['<U0041> /x41', '<U0041> /x42'],
                                ['<U0041> /x42', '<U0041> /x41']), {0x41})

    def test_a_range_that_grows_adds_its_new_end(self):
        self.assertEqual(self.k(['<U0100>..<U0104> /xc4/x80'],
                                ['<U0100>..<U0105> /xc4/x80']), {0x105})

    def test_a_range_with_other_first_bytes_changes_every_member(self):
        self.assertEqual(self.k(['<U0100>..<U0102> /xc4/x80'],
                                ['<U0100>..<U0102> /xc4/x81']),
                         {0x100, 0x101, 0x102})


def locale_text(*collate_body, head=('comment_char %', 'escape_char /')):
    return '\n'.join([*head, '', 'LC_COLLATE', *collate_body,
                      'END LC_COLLATE', ''])


class LcCollateSearch(unittest.TestCase):
    """What the search reads in an LC_COLLATE block. It must be a superset
    of what glibc resolves through the charmap: what it misses, a charmap
    change can move unseen."""

    def test_every_spelling_of_a_name_is_found(self):
        scan = ck.Scan(locale_text('copy "x"', '<U00E9> IGNORE',
                                   '<U000000E8> IGNORE', '<U00/E7> IGNORE',
                                   '\u00f1 IGNORE'))
        names = scan.names()
        self.assertLessEqual({'00E9', '000000E8', '000000E7'}, names.spell)
        self.assertIn(0xF1, names.raw)
        self.assertIn(ord('x'), names.raw)      # the copy string (H6)
        self.assertEqual(scan.copies, ('x',))

    def test_a_comment_starts_only_where_a_token_does(self):
        cs = ck._certain_comment_start
        pct = ('%', '/')
        self.assertEqual(cs('foo%bar <U4E00>', pct), 15)
        self.assertEqual(cs('<U0041> % <U4E00>', pct), 8)
        self.assertEqual(cs('"a%b" <U4E00>', pct), 13)
        self.assertEqual(cs('<U0041>%<U4E00>', pct), 7)
        self.assertEqual(cs('<U0041> % x', None), 11)

    def test_only_the_file_s_escape_character_escapes(self):
        """With escape_char /, a backslash in a string is a plain character
        and `/"` an escaped quote, so the string runs on past the `%`
        (get_string, linereader.c:773ff@2.39). Reading both as escapes cut
        the line at the `%` and dropped the <U00E9> after it."""
        line = 'collating-element <e-x> from "<U0041>\\/" % <U00E9>"'
        self.assertEqual(ck._certain_comment_start(line, ('%', '/')),
                         len(line))
        self.assertEqual(
            ck._certain_comment_start('from "<U0041>\\" % x', ('%', '/')), 16)

    def test_a_hit_only_in_a_comment_is_dropped_and_one_in_code_kept(self):
        k = ck.K(frozenset({0xE9}))
        only = ck.Scan(locale_text('% <U00E9> is not named here',
                                   '<U0041> IGNORE'))
        code = ck.Scan(locale_text('<U00E9> IGNORE % <U00E9>'))
        word = ck.Scan(locale_text('foo%bar <U00E9>'))
        continued = ck.Scan(locale_text('<U0041> IGNORE /', '% <U00E9>'))
        self.assertFalse(ck.confirmed_hit(only, k))
        self.assertTrue(ck.confirmed_hit(code, k))
        self.assertTrue(ck.confirmed_hit(word, k))
        self.assertTrue(ck.confirmed_hit(continued, k))

    def test_every_spelling_is_read_where_it_stands(self):
        """The upper-case spelling in a comment does not clear a lower-case
        or escaped one in code: glibc reads both as the code point
        (get_symname, linereader.c:502-546@2.39). Only the upper-case one
        was looked for, found in the comment, and the hit dropped."""
        k = ck.K(frozenset({0xE9}))
        for spelt in ('<U00e9> <U00e9>', '<U00/E9> <U00/E9>'):
            with self.subTest(spelt):
                scan = ck.Scan(locale_text('% <U00E9> is e-acute', spelt))
                self.assertTrue(ck.confirmed_hit(scan, k))

    def test_an_escape_before_the_u_is_read_too(self):
        """`</U00E9>` is U+00E9: get_symname keeps the character after the
        escape, whichever it is (linereader.c:516-524@2.39). The pattern
        wanted an escape after the U, so the name was not read, and a
        comment spelling it plainly cleared the hit (false-negative-
        reviewer, round 2)."""
        k = ck.K(frozenset({0xE9}))
        alone = ck.Scan(locale_text('</U00E9> IGNORE'))
        self.assertIn(0xE9, k.named(alone.names()))
        commented = ck.Scan(locale_text('% <U00E9> e-acute',
                                        '</U00E9> IGNORE'))
        self.assertTrue(ck.confirmed_hit(commented, k))

    def test_a_raw_character_in_code_keeps_the_hit(self):
        k = ck.K(frozenset({0xE9}))
        scan = ck.Scan(locale_text('% <U00E9> e-acute', '\u00e9 IGNORE'))
        self.assertTrue(ck.confirmed_hit(scan, k))

    def test_a_member_spelt_by_a_copy_string_keeps_the_hit(self):
        """The copy string is translated through the charmap (H6); a member
        spelt there keeps the hit even when its plain spelling sits in a
        comment."""
        k = ck.K(frozenset({ord('x')}))
        scan = ck.Scan(locale_text('copy "x"', '% <U0078>'))
        self.assertTrue(ck.confirmed_hit(scan, k))

    def test_an_escape_character_it_does_not_read_with_is_odd(self):
        """glibc takes any one-character word as escape_char
        (locfile.c:123-149@2.39); every search here knows only `/` and
        `\\`, so `<U00!E9>` under `escape_char !` would go unread."""
        odd = ck.Scan(locale_text('<U00!E9> IGNORE',
                                  head=('comment_char %', 'escape_char !')))
        self.assertIsNotNone(odd.odd)
        self.assertIsNone(ck.Scan(locale_text('<U00E9> IGNORE')).odd)
        # A directive line ending in the escape in force reads its argument
        # from the next line (lr_next; locfile.c:126): `\\` by default, `/`
        # once `escape_char /` was read (false-negative-reviewer, round 3).
        for head in (('escape_char \\', 'X'),
                     ('escape_char /', 'escape_char /', 'X')):
            with self.subTest(head):
                self.assertIsNotNone(ck.Scan(locale_text('<U00XE9> IGNORE',
                                                         head=head)).odd)

    def test_a_file_read_with_unsettled_characters_keeps_its_hit(self):
        """glibc_locale_data.reading_chars gives None for a comment_char
        line below the first rule: nothing is then a certain comment."""
        text = locale_text('% <U00E9>', head=('LC_CTYPE', 'END LC_CTYPE',
                                              'comment_char %'))
        self.assertIsNone(ck._reading(text))
        # The range readers take reading_chars, not the transliteration
        # reader: one name for both once gave them the other (round 6 of
        # the 13.7 review). `LC_TI\ME` opens LC_TIME, so the directives
        # below it are not read: reading_chars says so, the other does not.
        shadow = ('LC_TI\\ME\ncomment_char %\nescape_char /\nEND LC_TIME\n'
                  'LC_COLLATE\norder_start forward\n<U0041>\norder_end\n'
                  'END LC_COLLATE\n')
        self.assertIsNone(ck._reading(shadow))
        self.assertTrue(ck.confirmed_hit(ck.Scan(text), ck.K(frozenset({0xE9}))))

    def test_a_name_split_at_an_escaped_line_end_is_read(self):
        """lr_next joins `<U00/` and `E9>` into <U00E9>
        (linereader.c:152-171@2.39)."""
        for esc in ('/', '\\'):
            with self.subTest(esc):
                scan = ck.Scan(locale_text(f'<U00{esc}', 'E9> <U0041>'))
                self.assertIn('00E9', scan.names().spell)

    def test_a_range_split_at_an_escaped_line_end_is_odd(self):
        """`./` then `.` is `..` to glibc (lr_next): a range on a continued
        line cannot be placed. Kept even when the same text stands as a
        plain line above, which a set of lines lost (false-negative-
        reviewer, round 2)."""
        for body in (('<U00E0>', './', '.', '<U00EF>'),
                     ('<U0041>', '..', '<U0045>', '<U00E0>', './', '.',
                      '<U00EF>')):
            with self.subTest(body):
                self.assertIsNotNone(ck.Scan(locale_text(*body)).odd)

    def test_a_copy_split_at_an_escaped_line_end_is_followed(self):
        scan = ck.Scan(locale_text('co/', 'py "tmpl"'))
        self.assertEqual(scan.copies, ('tmpl',))

    def test_a_copy_after_a_form_feed_is_followed(self):
        """glibc follows it; the closure did not (false-negative-reviewer,
        round 3)."""
        self.assertEqual(ck.Scan(locale_text('\fcopy "tmpl"')).copies,
                         ('tmpl',))

    def test_a_copy_with_no_blank_before_the_string_is_followed(self):
        """Backlog 13.17: get_ident ends `copy` at the `"`."""
        for line in ('copy"tmpl"', 'copy\v"tmpl"'):
            with self.subTest(line=line):
                self.assertEqual(ck.Scan(locale_text(line)).copies,
                                 ('tmpl',))

    def test_the_range_readers_ask_reading_chars(self):
        """Scan's ranges and range_interval, for the range's own file and
        for another file of the run, take the comment and escape
        characters from _reading (glibc_locale_data.reading_chars), never
        from the transliteration reader: one name for both once gave them
        the other (round 6 of the 13.7 review)."""
        def refuse(text):
            raise AssertionError('a range reader asked _ctype_reading')
        texts = {name: locale_text('order_start forward', lo, '..', hi,
                                   'order_end')
                 for name, lo, hi in (('loc', '<U0041>', '<U0045>'),
                                      ('two', '<U0050>', '<U0055>'))}
        real = ck._ctype_reading
        ck._ctype_reading = refuse
        try:
            ck.reset()
            side = ck.Side('t', set(texts), texts, {}, {})
            off = side.scan('loc').line_ranges[-1]
            self.assertEqual(ck.range_interval(side, ('loc', 'two'), 'loc',
                                               off), (0x41, 0x45))
        finally:
            ck._ctype_reading = real

    def test_a_line_range_settles_only_between_two_order_lines(self):
        """H4: glibc starts a `..` range at its cursor, which an order line
        naming something already defined does not move."""
        def interval(*body, others=()):
            texts = {'loc': locale_text('order_start forward', *body,
                                        'order_end')}
            texts.update(others)
            side = ck.Side('t', set(texts), texts, {}, {})
            scan = side.scan('loc')
            off = scan.line_ranges[-1]          # the last range in the block
            return ck.range_interval(side, ('loc',) + tuple(others), 'loc',
                                     off)
        self.assertEqual(interval('<U0041>', '..', '<U0045>'), (0x41, 0x45))
        self.assertIsNone(interval('<U0041>', '<U0042>', '<U0041>', '..',
                                   '<U0045>'))
        self.assertIsNone(interval('<U0041>', '..'))     # order_end below
        self.assertIsNone(interval('<SYM>', '..', '<U0045>'))
        self.assertIsNone(interval('<U0041>', '..', '<U0045>',
                                   others={'base': locale_text('<U0041>')}))
        # The line above is a weight of a continued line, which leaves the
        # cursor at <U0030>; the same with the start defined by an escaped
        # name, by a raw character, or by an earlier range of the run.
        self.assertIsNone(interval('<U0030> <U0030>;/', '<U0041>', '..',
                                   '<U0050>'))
        # The line above runs on into the `..` line: one statement, no
        # range of its own.
        self.assertIsNone(interval('<U0041>/', '..', '<U0050>'))
        # A head after a form feed is a head: lr_token skips every isspace.
        self.assertIsNone(interval('<U0030>', '\f<U0041> IGNORE', '<U0039>',
                                   '<U0041>', '..', '<U00FF>'))
        self.assertIsNone(interval('<U00/41>', '<U0035>', '<U0041>', '..',
                                   '<U0050>'))
        self.assertIsNone(interval('\u00e0', '<U0035>', '<U00E0>', '..',
                                   '<U00F0>'))
        self.assertIsNone(interval('<U0040>', '..', '<U0042>', '<U0035>',
                                   '<U0041>', '..', '<U0050>'))
        # Defined by a range that opens a line, by a name split across a
        # continued line, by a raw character in another file of the run.
        self.assertIsNone(interval('<U0020>..<U0035> IGNORE', '<U0030>',
                                   '..', '<U0050>'))
        self.assertIsNone(interval('<U00/', 'E0>', '<U0035>', '<U00E0>',
                                   '..', '<U00F0>'))
        self.assertIsNone(interval('<U00E0>', '..', '<U00F0>',
                                   others={'base': locale_text(
                                       '\u00e0 IGNORE')}))

    def test_range_forms(self):
        decimal = ck.Scan(locale_text('<U0041>....<U0050> IGNORE'))
        self.assertEqual(decimal.inline, ((0x41, 0x50),))    # H5
        self.assertIsNone(decimal.odd)
        self.assertTrue(ck.Scan(locale_text('<U0041>', '...', '<U0050>'))
                        .absolute)                           # H8
        self.assertIsNotNone(ck.Scan(locale_text('<U0041>', '..(2)..',
                                                 '<U0050>')).odd)
        weights = ck.Scan(locale_text('<U4E00> <U4E00>;IGNORE',
                                      '.. ..;IGNORE', '<U9FA5> <U9FA5>;IGNORE'))
        self.assertIsNone(weights.odd)
        self.assertEqual(len(weights.line_ranges), 1)
        symbols = ck.Scan(locale_text('collating-symbol <S0041>..<S005A>'))
        self.assertEqual((symbols.odd, symbols.inline), (None, ()))

    def test_a_repertoiremap_is_odd_and_a_comment_naming_one_is_not(self):
        """H10: with a repertoire map loaded, a name the charmap lacks
        resolves through it (ld-collate.c:966-971@2.39). Unused upstream;
        sgs_LT names it in a comment."""
        self.assertIsNotNone(ck.Scan('repertoiremap mnemonic\n'
                                     + locale_text('<U0041>')).odd)
        self.assertIsNone(ck.Scan('% repertoiremap mnemonic\n'
                                  + locale_text('<U0041>')).odd)

    def test_a_section_the_search_does_not_read_is_odd(self):
        """H11: glibc reads every LC_COLLATE section and the keyword after
        blanks; an argument naming the category is neither."""
        two = locale_text('<U0041>') + 'LC_COLLATE\n<U0042>\nEND LC_COLLATE\n'
        self.assertIsNotNone(ck.Scan(two).odd)
        indented = 'comment_char %\n  LC_COLLATE\n<U0041>\nEND LC_COLLATE\n'
        self.assertIsNotNone(ck.Scan(indented).odd)
        ident = locale_text('<U0041>') + (
            'LC_IDENTIFICATION\ncategory "i18n:2012";LC_COLLATE\n'
            'END LC_IDENTIFICATION\n')
        self.assertIsNone(ck.Scan(ident).odd)


def sides(old_texts, new_texts, old_cm, new_cm):
    """Two Sides from {name: text} and {charmap: text}; a charmap's blob id
    is its text, so identical texts compare as one blob."""
    def side(tag, texts, cms):
        return ck.Side(tag, set(texts), dict(texts),
                       {n: f'id:{hash(t)}' for n, t in cms.items()},
                       dict(cms))
    return side('t1', old_texts, old_cm), side('t2', new_texts, new_cm)


class CompareBuilds(unittest.TestCase):
    """compare() over two Sides built in memory: which builds it lists,
    counts, or cannot settle."""

    UTF8_OLD = charmap('<U0041> /x41', '<U0042> /x42')
    UTF8_NEW = charmap('<U0041> /x41', '<U0042> /x42', '<U00E9> /xc3/xa9')

    def builds(self, *lines):
        return ck.supported_builds('SUPPORTED-LOCALES=\\\n' + ''.join(
            f'{ln} \\\n' for ln in lines), 't')

    def run_compare(self, texts, old_cm, new_cm, supported, listed=(),
                    new_texts=None):
        old, new = sides(texts, new_texts or texts, old_cm, new_cm)
        b = self.builds(*supported)
        return ck.compare(old, new, b, b, lambda: set(listed))

    def test_a_build_whose_rules_name_a_changed_character_is_listed(self):
        r = self.run_compare({'loc_a': locale_text('<U00E9> IGNORE'),
                              'loc_b': locale_text('<U0041> IGNORE')},
                             {'UTF-8': self.UTF8_OLD}, {'UTF-8': self.UTF8_NEW},
                             ['loc_a.UTF-8/UTF-8', 'loc_b.UTF-8/UTF-8'])
        self.assertEqual([(f.source, f.chars, f.reason) for f in r.found],
                         [('loc_a', {0xE9}, None)])
        self.assertEqual(listed_of(r), {'loc_a': 'changed'})

    def test_a_copier_is_listed_through_the_file_it_copies(self):
        r = self.run_compare({'loc_c': locale_text('copy "tmpl"'),
                              'tmpl': locale_text('<U00E9> IGNORE')},
                             {'UTF-8': self.UTF8_OLD}, {'UTF-8': self.UTF8_NEW},
                             ['loc_c.UTF-8/UTF-8'])
        # tmpl itself is listed too, by point 5: no SUPPORTED entry builds
        # it, and a file with rules is a locale a distro can build (ab_GE at
        # glibc-2.39 is one, outside SUPPORTED).
        self.assertEqual([(f.source, f.entry, f.via) for f in r.found],
                         [('loc_c', 'loc_c.UTF-8', ['tmpl']),
                          ('tmpl', None, ['tmpl'])])

    def test_a_line_range_spanning_a_changed_character_is_a_hit(self):
        r = self.run_compare({'loc': locale_text('order_start forward',
                                                 '<U00E0>', '..', '<U00EF>',
                                                 'order_end')},
                             {'UTF-8': self.UTF8_OLD}, {'UTF-8': self.UTF8_NEW},
                             ['loc.UTF-8/UTF-8'])
        self.assertEqual([f.chars for f in r.found], [{0xE9}])

    def test_an_identical_blob_is_not_read(self):
        r = self.run_compare({'loc_a': locale_text('<U00E9> IGNORE')},
                             {'UTF-8': self.UTF8_NEW}, {'UTF-8': self.UTF8_NEW},
                             ['loc_a.UTF-8/UTF-8'])
        self.assertEqual((r.changed, r.found), ([], []))

    def test_a_build_listed_anyway_is_counted_not_repeated(self):
        r = self.run_compare({'loc_a': locale_text('<U00E9> IGNORE')},
                             {'UTF-8': self.UTF8_OLD}, {'UTF-8': self.UTF8_NEW},
                             ['loc_a.UTF-8/UTF-8'], listed={'loc_a'})
        self.assertEqual(([f.source for f in r.skipped], r.found),
                         (['loc_a'], []))

    def test_a_source_a_distro_can_build_in_a_changed_charmap(self):
        """H3: Red Hat builds en_US in ISO-8859-15, which SUPPORTED never
        does. A source with no build in a changed charmap whose rules name a
        changed character is listed, with no SUPPORTED entry; not in a
        charmap PostgreSQL never uses on a server (GB18030)."""
        old15 = charmap('<U0041> /x41', '<U00E9> /xe9',
                        prolog=('<code_set_name> ISO-8859-15',) + _PROLOG[1:])
        new15 = charmap('<U0041> /x41', '<U00E9> /xea',
                        prolog=('<code_set_name> ISO-8859-15',) + _PROLOG[1:])
        texts = {'en_XX': locale_text('<U00E9> IGNORE'),
                 'de_XX': locale_text('<U0041> IGNORE')}
        supported = ['en_XX.UTF-8/UTF-8', 'de_XX/CS']
        r = self.run_compare(texts, {'UTF-8': self.UTF8_NEW, 'CS': old15},
                             {'UTF-8': self.UTF8_NEW, 'CS': new15}, supported)
        self.assertEqual([(f.source, f.entry, f.charmaps[1]) for f in r.found],
                         [('en_XX', None, 'CS')])
        gb_old = old15.replace('ISO-8859-15', 'GB18030')
        gb_new = new15.replace('ISO-8859-15', 'GB18030')
        r = self.run_compare(texts, {'UTF-8': self.UTF8_NEW, 'CS': gb_old},
                             {'UTF-8': self.UTF8_NEW, 'CS': gb_new}, supported)
        self.assertEqual(r.found, [])

    def test_an_entry_renamed_between_the_tags_is_one_build(self):
        """A build is a source in a charmap: az_AZ.UTF-8 at one tag and
        az_AZ at the next (2.12..2.17) is the same build. Matched by entry
        it was compared by neither path."""
        old, new = sides({'xx_YY': locale_text('<U00E9> IGNORE')},
                         {'xx_YY': locale_text('<U00E9> IGNORE')},
                         {'UTF-8': self.UTF8_OLD}, {'UTF-8': self.UTF8_NEW})
        r = ck.compare(old, new, self.builds('xx_YY.UTF-8/UTF-8'),
                       self.builds('xx_YY/UTF-8'), set)
        self.assertEqual([(f.source, f.entry) for f in r.found],
                         [('xx_YY', 'xx_YY')])

    def test_a_build_only_at_one_tag_is_searched_as_a_distro_s(self):
        """At the old tag only a distro could build loc in CS, H3's own
        case, so a build SUPPORTED adds at the new tag does not exempt it
        from the search."""
        cs_old = charmap('<U0041> /x41', '<U00E9> /xe9',
                         prolog=('<code_set_name> CS',) + _PROLOG[1:])
        cs_new = cs_old.replace('/xe9', '/xea')
        texts = {'loc': locale_text('<U00E9> IGNORE'),
                 'de_XX': locale_text('<U0041> IGNORE')}
        old, new = sides(texts, texts, {'UTF-8': self.UTF8_NEW, 'CS': cs_old},
                         {'UTF-8': self.UTF8_NEW, 'CS': cs_new})
        r = ck.compare(old, new,
                       self.builds('loc.UTF-8/UTF-8', 'de_XX/CS'),
                       self.builds('loc.UTF-8/UTF-8', 'de_XX/CS', 'loc/CS'),
                       set)
        self.assertEqual([(f.source, f.entry, f.charmaps[1])
                          for f in r.found], [('loc', None, 'CS')])

    def test_what_it_cannot_settle_is_listed_with_its_reason(self):
        cases = {
            'a charmap it does not read':
                ({'loc': locale_text('<U0041> IGNORE')},
                 charmap('<U0041> /x41', prolog=_PROLOG + ('<include> X',))),
            'a code_set_name that changes':
                ({'loc': locale_text('<U0041> IGNORE')},
                 charmap('<U0041> /x41',
                         prolog=('<code_set_name> OTHER',) + _PROLOG[1:])),
            'a copy target that is not there':
                ({'loc': locale_text('copy "gone"')}, self.UTF8_NEW),
            'copies in a cycle':
                ({'loc': locale_text('copy "loop"'),
                  'loop': locale_text('copy "loc"')}, self.UTF8_NEW),
            'a second section':
                ({'loc': locale_text('<U0041> IGNORE')
                  + 'LC_COLLATE\n<U0042>\nEND LC_COLLATE\n'}, self.UTF8_NEW),
        }
        for why, (texts, new_cm) in cases.items():
            with self.subTest(why):
                r = self.run_compare(texts, {'UTF-8': self.UTF8_OLD},
                                     {'UTF-8': new_cm}, ['loc.UTF-8/UTF-8'])
                got = {f.source: f.reason for f in r.found if f.entry}
                self.assertEqual(list(got), ['loc'])
                self.assertIsNotNone(got['loc'])

    def test_an_absolute_range_is_unsettled_even_when_k_is_empty(self):
        """H8: `...` walks the charmap's byte table, which a blob that
        changes only in its comments can still reorder (the first name of
        a byte sequence)."""
        r = self.run_compare({'loc': locale_text('<U0041>', '...', '<U0042>')},
                             {'UTF-8': self.UTF8_OLD},
                             {'UTF-8': self.UTF8_OLD.replace(
                                 'CHARMAP', '% changed\nCHARMAP', 1)},
                             ['loc.UTF-8/UTF-8'])
        self.assertEqual(r.sizes, {('UTF-8', 'UTF-8'): (0, 0, 0)})
        self.assertEqual([f.source for f in r.found], ['loc'])
        self.assertIn('`...`', r.found[0].reason)

    def test_a_distro_build_with_an_absolute_range_and_k_empty(self):
        """Point 5 ran only when K had members, and `...` can move with K
        empty: a source no SUPPORTED entry builds in the charmap, with `...`
        in its rules, was never evaluated (false-negative-reviewer, round
        2)."""
        r = self.run_compare({'loc': locale_text('<U0041> IGNORE'),
                              'other': locale_text('<U0041>', '...',
                                                   '<U0042>')},
                             {'UTF-8': self.UTF8_OLD},
                             {'UTF-8': self.UTF8_OLD.replace(
                                 'CHARMAP', '% changed\nCHARMAP', 1)},
                             ['loc.UTF-8/UTF-8'])
        self.assertEqual([(f.source, f.entry) for f in r.found],
                         [('other', None)])
        self.assertIn('`...`', r.found[0].reason)

    def test_a_keyword_the_search_does_not_read_with_k_empty(self):
        """With K empty only a `...` range can move, and glibc reads every
        LC_COLLATE section: a `...` in a second section or under a keyword
        after blanks was dropped with every other odd reason when K was
        empty, for SUPPORTED builds and for point 5 (false-negative-
        reviewer, round 3)."""
        second = (locale_text('<U0041> IGNORE')
                  + 'LC_COLLATE\n<U0041>\n...\n<U0042>\nEND LC_COLLATE\n')
        r = self.run_compare({'loc': second}, {'UTF-8': self.UTF8_OLD},
                             {'UTF-8': self.UTF8_OLD.replace(
                                 'CHARMAP', '% changed\nCHARMAP', 1)},
                             ['loc.UTF-8/UTF-8'])
        self.assertEqual([(f.source, f.entry) for f in r.found],
                         [('loc', 'loc.UTF-8')])
        self.assertIsNotNone(r.found[0].reason)

    def test_point_5_reads_a_file_whose_keyword_has_blanks_before_it(self):
        indented = ('comment_char %\nescape_char /\n  LC_COLLATE\n'
                    '<U00E9> IGNORE\nEND LC_COLLATE\n')
        r = self.run_compare({'loc': locale_text('<U0041> IGNORE'),
                              'ind': indented},
                             {'UTF-8': self.UTF8_OLD}, {'UTF-8': self.UTF8_NEW},
                             ['loc.UTF-8/UTF-8'])
        self.assertEqual([(f.source, f.entry) for f in r.found],
                         [('ind', None)])
        self.assertIsNotNone(r.found[0].reason)

    def test_a_charmap_supported_names_that_is_not_there_is_not_run(self):
        old, new = sides({'loc': locale_text('<U0041>')},
                         {'loc': locale_text('<U0041>')},
                         {'UTF-8': self.UTF8_OLD}, {})
        b = self.builds('loc.UTF-8/UTF-8')
        r = ck.compare(old, new, b, b, set)
        self.assertIn('UTF-8 at t2', r.not_run)

    def test_supported_lines_it_does_not_read_are_unsettled(self):
        for line in ('a/b/c', 'a b/c', '/c', 'a/'):
            with self.subTest(line):
                with self.assertRaises(ck.Unsettled):
                    self.builds(line)
        self.assertEqual([b.entry for b in self.builds('sv_SE.UTF-8/UTF-8')],
                         ['sv_SE.UTF-8'])


class StepTwoWarningsAsData(unittest.TestCase):
    """print_added's and print_listed's `!!`, each printed as before and
    written with its data (_harness.held_warnings): two members each."""

    def test_the_files_only_the_new_side_has(self):
        """An upstream tag on the old side: the files it lacks but C, and
        those whose rules are not known at the new side, C among them,
        each with its reason. A build on the old side: the second only."""
        import run_store as rs
        nc = glibc_tree.NOT_COMPARED
        rows = {n: rs.Rule('new', nc, f'no file {n} on the old side', None,
                           False, None, sp)
                for n, sp in (('C', None), ('ab_CD', ['ab_CD.UTF-8']),
                              ('ef_GH', None))}
        rows['ef_OLD'] = rs.Rule('old', nc, 'no file ef_OLD on the new side',
                                 None, False, 'ef_GH', None)
        unread = {'C': 'why c', 'ef_GH': 'why ef'}
        rules = ('added_rules_unknown', {
            'old': 'glibc-2.28', 'new': 'glibc-2.34',
            'locales': [{'name': 'C.UTF-8', 'why': 'why c'},
                        {'name': 'ef_GH', 'why': 'why ef'}]})
        for named, want in (
                ('tag', [('added_not_at_old', {
                    'at': 'glibc-2.28', 'named': 'tag',
                    'locales': ['ab_CD', 'ef_GH']}), rules]),
                ('build', [rules])):
            with self.subTest(named=named):
                drawn = f.rules_drawn(rows, None, f.RulesFacts(
                    'glibc-2.28', 'glibc-2.34', named, 'tag', False, None,
                    None), {}, None)
                _, recs = _harness.held_warnings(lambda: f.print_added(
                    drawn, 'glibc-2.28', unread, 'glibc-2.34'))
                self.assertEqual([(w['kind'], w['data']) for w in recs],
                                 want)

    def test_the_rules_not_compared(self):
        """Grouped by reason, a reason both sides give said once."""
        got = {'a': mock.Mock(why='old side: x; new side: x'),
               'b': mock.Mock(why='old side: x; new side: x'),
               'c': mock.Mock(why='r')}
        _, recs = _harness.held_warnings(
            lambda: f.print_listed(got, ['a', 'b', 'c']))
        self.assertEqual([(w['kind'], w['data']) for w in recs], [
            ('rules_not_compared', {'groups': [
                {'names': ['a', 'b'], 'why': 'both sides: x'},
                {'names': ['c'], 'why': 'r'}]})])


class CharmapReportLines(unittest.TestCase):
    """Lines print_charmap_report writes that no real pair reaches."""

    def lines(self, **fields):
        base = dict(not_run=None, builds=2, charmaps=['UTF-8'],
                    changed=[('UTF-8', 'UTF-8')],
                    sizes={('UTF-8', 'UTF-8'): (1, 1, 0)}, found=[],
                    skipped=[], not_compared=[], unsearched=[],
                    translit=None, translit_skipped=[])
        base.update(fields)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rec = f.print_charmap_report(ck.Report(**base), 't1', 't2',
                                         bang=f.by_hand)
        _harness.charmaps_held(buf.getvalue(), rec, 'CharmapReportLines')
        self.record = rec
        return buf.getvalue()

    def test_the_clean_line_says_compared_when_entries_were_not(self):
        out = self.lines(not_compared=['ghost.UTF-8'])
        self.assertIn("No compared build's LC_COLLATE names one of those "
                      "characters.", out)
        self.assertIn('!! 1 SUPPORTED entry at both tags is not compared',
                      out)
        self.assertIn("No build's LC_COLLATE", self.lines())

    def test_each_warning_is_written_as_data(self):
        """Every `!!` the report prints, each written with its data (no
        audit.sh run of the suite reaches these): builds it could not
        settle, sources a distro can build in a changed charmap, the
        charmaps the search skipped, entries not compared, and the
        transliteration's builds it could not settle; two of each."""
        found = [ck.Found('a', 'a.UTF-8', ('UTF-8', 'UTF-8'), {0xe9},
                          ['a'], 'its LC_COLLATE could not be read'),
                 ck.Found('e', 'e.ISO-8859-2', ('ISO-8859-2',) * 2, set(),
                          [], 'why e'),
                 ck.Found('b', None, ('UTF-8', 'ISO-8859-15'), {0xe9},
                          ['b'], 'a reason of b'),
                 ck.Found('c', None, ('UTF-8', 'ISO-8859-15'), {0xe9},
                          ['c'], None),
                 ck.Found('d', None, ('UTF-8', 'ISO-8859-15'), {0x41},
                          ['d'], None)]
        tr = [ck.Translit('t', 't.UTF-8', ('UTF-8', 'UTF-8'), 0, set(),
                          ['t'], 'why t'),
              ck.Translit('u', 'u.UTF-8', ('UTF-8', 'UTF-8'), 0, set(),
                          ['u'], 'why u')]
        base = dict(not_run=None, builds=2, charmaps=['UTF-8'],
                    changed=[('UTF-8', 'UTF-8')],
                    sizes={('UTF-8', 'UTF-8'): (1, 1, 0)}, found=found,
                    skipped=[], not_compared=['x.UTF-8', 'y.UTF-8'],
                    unsearched=['ISO-8859-2', 'UTF-8'],
                    translit=ck.TranslitReport(1, 2, 0, tr),
                    translit_skipped=[])
        _, recs = _harness.held_warnings(
            lambda: f.print_charmap_report(ck.Report(**base), 't1', 't2',
                                           bang=f.by_hand))
        self.assertEqual([(w['kind'], w['data']) for w in recs], [
            ('charmap_builds_unsettled', {'builds': [
                {'build': 'a.UTF-8', 'charmap': 'UTF-8',
                 'why': 'its LC_COLLATE could not be read'},
                {'build': 'e.ISO-8859-2', 'charmap': 'ISO-8859-2',
                 'why': 'why e'},
                {'build': 'b', 'charmap': 'ISO-8859-15',
                 'why': 'a reason of b'}]}),
            ('charmap_distro_buildable', {'locales': [
                {'source': 'c', 'charmap': 'ISO-8859-15'},
                {'source': 'd', 'charmap': 'ISO-8859-15'}]}),
            ('charmap_search_not_run', {'charmaps': [
                {'charmap': 'ISO-8859-2', 'why': 'why e'},
                {'charmap': 'UTF-8',
                 'why': 'its LC_COLLATE could not be read'}]}),
            ('translit_unsettled', {'builds': [
                {'build': 't.UTF-8', 'charmap': 'UTF-8', 'why': 'why t'},
                {'build': 'u.UTF-8', 'charmap': 'UTF-8', 'why': 'why u'}]}),
            ('charmap_sources_missing',
             {'entries': ['x.UTF-8', 'y.UTF-8'], 'basis': 'SUPPORTED'})])
        # The distro block holds its characters' lines.
        self.assertIn('\xe9 (U+00E9)', recs[1]['text'])
        self.assertIn('A (U+0041)', recs[1]['text'])
        # Its two NOT RUN: the report's own, and no build compared, on
        # the machines' words.
        for fields, words, why in (
                ({'not_run': 'UTF-8 at t2 is missing'}, f.STEP2_WORDS,
                 'UTF-8 at t2 is missing'),
                ({'builds': 0, 'found': [], 'unsearched': [],
                  'not_compared': [], 'translit': None},
                 f.step2_words('builds', machines=True),
                 f.step2_words('builds', machines=True).none_compared)):
            with self.subTest(why=why):
                _, recs = _harness.held_warnings(
                    lambda: f.print_charmap_report(
                        ck.Report(**dict(base, **fields)), 't1', 't2',
                        words, bang=f.by_hand))
                self.assertEqual([(w['kind'], w['data']) for w in recs],
                                 [('charmaps_not_run', {'why': why})])

    def test_every_line_without_a_warning_from_its_record(self):
        """Three pairs (one of two charmaps with its counts, one not
        compared with the build the check could not settle, one of one
        charmap), two builds listed, and two the summary lists anyway,
        one not compared with its reason and one no SUPPORTED entry
        builds; the pair of two charmaps and the build listed anyway not
        compared are lines no run of the suite reaches. The record says
        each, and a record that says one thing otherwise is refused by
        the holder."""
        P, Q, R = (('ISO-8859-1', 'ISO-8859-15'), ('UTF-8', 'UTF-8'),
                   ('KOI8-R', 'KOI8-R'))
        found = [ck.Found('aa', 'aa.UTF-8', Q, {0x41, 0xe9}, ['aa'], None),
                 ck.Found('bb', 'bb.ISO-8859-15', P, {0x42}, ['bb', 'cc'],
                          None),
                 ck.Found('kk', 'kk.KOI8-R', R, set(), [], 'bad koi')]
        skipped = [ck.Found('dd', 'dd.UTF-8', Q, set(), [], 'dd uses `...`'),
                   ck.Found('ee', None, Q, {0x43, 0x44, 0x45}, ['ee'],
                            None)]
        out = self.lines(charmaps=['ISO-8859-1', 'ISO-8859-15', 'KOI8-R',
                                   'UTF-8'], changed=[P, R, Q],
                         sizes={P: (3, 1, 0), Q: (2, 2, 0), R: None},
                         found=found, skipped=skipped)
        rec = self.record
        self.assertEqual(rec['changed'], [
            {'old': 'ISO-8859-1', 'new': 'ISO-8859-15', 'state': 'compared',
             'added': 1, 'removed': 0, 'other': 2,
             'text': 'ISO-8859-1 -> ISO-8859-15: 1 character added, 2 '
                     'given other bytes.'},
            {'old': 'KOI8-R', 'new': 'KOI8-R', 'state': 'not compared',
             'text': 'KOI8-R: could not be compared (see below).'},
            {'old': 'UTF-8', 'new': 'UTF-8', 'state': 'compared',
             'added': 2, 'removed': 0, 'other': 0,
             'text': 'UTF-8: 2 characters added.'}])
        # Each sentence it printed, kept once, as printed: the head and
        # the two headings (no line on builds that name none: two lists
        # hold builds), each row its line.
        self.assertEqual(sorted(rec['text']), ['anyway', 'head', 'listed'])
        self.assertEqual([x['text'] for x in rec['listed']], [
            'aa.UTF-8 (UTF-8): 2 characters, named in aa',
            'bb.ISO-8859-15 (ISO-8859-15): 1 character, named in bb, cc'])
        self.assertEqual([x['text'] for x in rec['anyway']], [
            'dd.UTF-8 (UTF-8): could not be compared: dd uses `...`',
            'ee (not in SUPPORTED in this charmap) (UTF-8): 3 characters, '
            'named in ee'])
        self.assertFalse(any('text' in x for x in rec['unsettled']))
        self.assertEqual([(x['entry'], x['codepoints'], x['via'])
                          for x in rec['listed']],
                         [('aa.UTF-8', [0x41, 0xe9], ['aa']),
                          ('bb.ISO-8859-15', [0x42], ['bb', 'cc'])])
        self.assertEqual([(x['entry'], x['state'], x.get('why'),
                           x.get('count')) for x in rec['anyway']],
                         [('dd.UTF-8', 'not compared', 'dd uses `...`', None),
                          ('-', 'named', None, 3)])
        self.assertEqual([(x['entry'], x['why']) for x in rec['unsettled']],
                         [('kk.KOI8-R', 'bad koi')])
        self.assertIn('ISO-8859-1 -> ISO-8859-15: 1 character added, 2 '
                      'given other bytes.', flat(out))
        self.assertIn('KOI8-R: could not be compared (see below).',
                      flat(out))
        self.assertIn('  dd.UTF-8 (UTF-8): could not be compared: dd uses '
                      '`...`', out)
        self.assertIn('  ee (not in SUPPORTED in this charmap) (UTF-8): 3 '
                      'characters, named in ee', out)
        for field, value in (('builds', 3),
                             ('charmaps', rec['charmaps'] + ['ZZ'])):
            with self.subTest(field=field):
                with self.assertRaises(AssertionError):
                    _harness.charmaps_held(out, {**rec, field: value}, 'x')
        for part, i, field, value in (
                ('changed', 0, 'other', 1), ('changed', 1, 'state',
                                            'compared'),
                ('listed', 1, 'via', ['bb']), ('listed', 0, 'codepoints',
                                               [0x41]),
                ('anyway', 0, 'why', 'other'), ('anyway', 1, 'count', 2),
                ('anyway', 1, 'entry', 'ee.UTF-8'),
                # A line kept otherwise than printed: a prefix of it, the
                # line of another row, a row with none, a row of a `!!`
                # with one.
                ('changed', 0, 'text', 'ISO-8859-1 -> ISO-8859-15: 1 '
                                       'character added'),
                ('changed', 2, 'text', rec['changed'][0]['text']),
                ('listed', 1, 'text', rec['listed'][0]['text']),
                ('anyway', 0, 'text', None),
                ('unsettled', 0, 'text', 'kk.KOI8-R (KOI8-R): bad koi')):
            with self.subTest(part=part, i=i, field=field):
                bad = {**rec, part: [dict(x) for x in rec[part]]}
                bad[part][i][field] = value
                with self.assertRaises(AssertionError):
                    _harness.charmaps_held(out, bad, 'x')
        # And a paragraph kept otherwise: a heading cut short, the head
        # of the other wording, a line it did not print, one it did left
        # out.
        said = rec['text']
        for text in (dict(said, listed=said['listed'][:-1]),
                     dict(said, head=said['head'].replace('3 of', '2 of')),
                     dict(said, none_named="No build's LC_COLLATE names one "
                                           "of those characters."),
                     {k: v for k, v in said.items() if k != 'anyway'}):
            with self.subTest(text=text):
                with self.assertRaises(AssertionError):
                    _harness.charmaps_held(out, {**rec, 'text': text}, 'x')

    def test_a_name_broken_at_its_hyphen_is_read_whole(self):
        """textwrap breaks a charmap's name at its hyphen where it
        starts near the end of the line (EUC-JP at column 71 to 73): the
        holder reads it whole, and reads it wrong where the record names
        another charmap."""
        P, Q = ('ARMSCII-8', 'ARMSCII-8'), ('EUC-JP', 'EUC-JP')
        out = self.lines(charmaps=['ARMSCII-8', 'EUC-JP'], changed=[P, Q],
                         sizes={P: (8146, 3456, 1234), Q: (3, 3, 0)})
        self.assertRegex(out, r'(?m) EUC-$')
        rec = self.record
        self.assertEqual([x['new'] for x in rec['changed']],
                         ['ARMSCII-8', 'EUC-JP'])
        bad = {**rec, 'changed': [rec['changed'][0],
                                  {**rec['changed'][1], 'old': 'EUC-KR',
                                   'new': 'EUC-KR'}]}
        with self.assertRaises(AssertionError):
            _harness.charmaps_held(out, bad, 'x')

    def test_the_line_where_nothing_was_compared(self):
        """The one line step 2 prints of the check where it compares
        nothing, and each machine's reason under it (two), as
        filter_lc_collate_changes prints them: held whole to the record's
        line and reasons; a line cut short or longer, a reason left out
        or the two the other way round, a transliteration record that
        keeps a line, and a NOT RUN that keeps one, refused."""
        line = ("Character sets and transliterations: not compared, a "
                "machine's file holds no charmaps this reads.")
        whys = ["The file of the machine that runs glibc-2.28-251.el8_10.40 "
                "holds none, because its charmaps folder was left out of "
                "the measurement.",
                "The file of the machine that runs glibc-2.34-275.el9_8 "
                "holds none, because it is of an earlier format."]
        out = '\n'.join(['Rules: not compared, x.', f._fill(line, '', '   ')]
                        + [f._fill(w, '  ') for w in whys]) + '\n'
        self.assertGreater(out.count('\n'), 4)
        rec = {'state': 'not read', 'why': whys, 'text': {'line': line}}
        _harness.charmaps_held(out, rec, 'x')
        _harness.translit_held(out, {'state': 'not read', 'why': whys}, 'x')
        for bad in ({**rec, 'text': {'line': line[:-1]}},
                    {**rec, 'text': {'line': line + ' x'}},
                    {**rec, 'text': {}},
                    {**rec, 'why': whys[:1]},
                    {**rec, 'why': whys[::-1]}):
            with self.subTest(bad=bad):
                with self.assertRaises(AssertionError):
                    _harness.charmaps_held(out, bad, 'x')
        with self.assertRaises(AssertionError):
            _harness.translit_held(out, {'state': 'not read', 'why': whys,
                                         'text': {'line': line}}, 'x')
        one = f._fill("Character sets and transliterations: not compared, "
                      "the two machines' files hold the same locale "
                      "sources.", '', '   ')
        rec = {'state': 'one tree', 'text': {'line': flat(one)}}
        _harness.charmaps_held(one + '\n', rec, 'x')
        for bad in ({'state': 'one tree', 'text': {'line': flat(one)[:-9]}},
                    {'state': 'one tree', 'why': ['w'],
                     'text': {'line': flat(one)}}):
            with self.subTest(bad=bad):
                with self.assertRaises(AssertionError):
                    _harness.charmaps_held(one + '\n', bad, 'x')
        with self.assertRaises(AssertionError):
            _harness.charmaps_held('', {'state': 'not run', 'why': 'w',
                                        'not_compared': [],
                                        'text': {'line': 'x'}}, 'x')

    def test_a_code_point_beyond_unicode_is_printed_as_a_number(self):
        found = ck.Found('loc', 'loc.UTF-8', ('UTF-8', 'UTF-8'),
                         {0x41, 0x110000}, ['loc'], None)
        out = self.lines(found=[found])
        self.assertIn('2 characters, named in loc', out)
        self.assertIn('A (U+0041)  U+110000', out)


# --- step 2's transliteration check (backlog 13.7, PR C) --------------------

def _ascii_charmap(*extra):
    """ISO-8859-1's shape: ASCII, no U+02BB and no U+2018."""
    return charmap(*[f'<U{c:04X}> /x{c:02x}' for c in range(0x20, 0x7f)],
                   *extra)


def ctype_text(ctype=None, collate=None, ctype_first=True):
    """A locale file with an LC_CTYPE body and an LC_COLLATE body, in that
    order or the other."""
    head = 'comment_char %\nescape_char /\n'
    c = f'LC_CTYPE\n{ctype}\nEND LC_CTYPE\n' if ctype is not None else ''
    o = (f'LC_COLLATE\n{collate}\nEND LC_COLLATE\n' if collate is not None
         else '')
    return head + (c + o if ctype_first else o + c)


def translit(*lines):
    return 'translit_start\n' + '\n'.join(lines) + '\ntranslit_end'


# i18n as glibc writes it: `copy "i18n_ctype"`, then an include whose only
# answer for U+02BB is U+2018, which the charmap lacks (M1 c and d).
I18N = {
    'i18n_ctype': ctype_text('upper <U0041>'),
    'i18n': ctype_text('copy "i18n_ctype"\n\n'
                       + translit('include "translit_neutral";""')),
    'translit_neutral': ctype_text(translit('<U02BB> "<U2018>"')),
    'Z': ctype_text(translit('<U02BB> "<U0060>"')),
}
ELEMENT = ('collating-element <gtc> from "g<U02BB>"\norder_start forward\n'
           '<gtc>\norder_end')
GRAVE = '<U02BB> "<U0060>"'
APOS = '<U02BB> "<U0027>"'


class TranslitTable(unittest.TestCase):
    """TranslitRun against M1 of the 13.7 handoff: the element
    `g` + U+02BB, which ISO-8859-1 cannot hold, built with the table glibc
    has when it reads the from string, on RHEL 8, 9 and 10. D defines the
    element; M is the build's source. Every expected key is the measured
    one (`.claude/glibc-study/m137/pr2-rediseno/nodes/README.md`)."""

    CASES = {
        # M's LC_CTYPE writes into i18n's table before its LC_COLLATE copies D.
        'a': ({'D': ctype_text('copy "i18n"', ELEMENT),
               'M': ctype_text('copy "i18n"\n' + translit(GRAVE),
                               'copy "D"')}, 'D', '/x67/x60'),
        # The same, M's LC_COLLATE first: M's entry is read too late.
        'b': ({'D': ctype_text('copy "i18n"', ELEMENT),
               'M': ctype_text('copy "i18n"\n' + translit(GRAVE), 'copy "D"',
                               ctype_first=False)}, 'D', None),
        'c': ({'D': ctype_text('copy "i18n"', ELEMENT),
               'M': ctype_text('copy "i18n"', 'copy "D"')}, 'D', None),
        # A table without `copy` is M's own.
        'e': ({'D': ctype_text('copy "i18n"', ELEMENT),
               'M': ctype_text(translit(GRAVE), 'copy "D"')}, 'D', None),
        # An include M adds goes to the end of the shared table.
        'g': ({'D': ctype_text('copy "i18n"', ELEMENT),
               'M': ctype_text('copy "i18n"\n' + translit('include "Z";""'),
                               'copy "D"')}, 'D', '/x67/x60'),
        # D with no LC_CTYPE never transliterates.
        'h': ({'D': ctype_text(None, ELEMENT),
               'M': ctype_text('copy "i18n"\n' + translit(GRAVE),
                               'copy "D"')}, 'D', None),
        # D's own entry is read at the lookup, after M's, and wins.
        'i': ({'D': ctype_text('copy "i18n"\n' + translit(APOS), ELEMENT),
               'M': ctype_text('copy "i18n"\n' + translit(GRAVE),
                               'copy "D"')}, 'D', '/x67/x27'),
        # A file reached by `copy` in LC_COLLATE is read for LC_COLLATE only.
        'j': ({'D': ctype_text('copy "i18n"', ELEMENT),
               'X': ctype_text('copy "i18n"\n' + translit(GRAVE), 'copy "D"'),
               'M': ctype_text('copy "i18n"', 'copy "X"')}, 'D', None),
        # M copied D's LC_CTYPE first, so M's own entry is the newer one.
        'k': ({'Down': ctype_text('copy "i18n"\n' + translit(APOS), ELEMENT),
               'M': ctype_text('copy "Down"\n' + translit(GRAVE),
                               'copy "Down"')}, 'Down', '/x67/x60'),
        'l': ({'Down': ctype_text('copy "i18n"\n' + translit(APOS), ELEMENT),
               'M': ctype_text('copy "Down"\n' + translit(GRAVE),
                               'copy "Down"', ctype_first=False)},
              'Down', '/x67/x27'),
        # N3c: the later of two lines wins; the first alternative the
        # charmap has; an entry with none leaves the answer to the includes.
        'later line': ({'D': ctype_text('copy "i18n"\n' + translit(APOS, GRAVE),
                                        ELEMENT),
                        'M': ctype_text('copy "i18n"', 'copy "D"')},
                       'D', '/x67/x60'),
        'first available': ({'D': ctype_text(
            'copy "i18n"\n' + translit('<U02BB> "<U2018>";"<U0060>"'),
            ELEMENT), 'M': ctype_text('copy "i18n"', 'copy "D"')},
            'D', '/x67/x60'),
        # A bare <U....> is not checked when it is read, only when it is
        # looked up (find_translit2): the next alternative answers.
        'first available bare': ({'D': ctype_text(
            'copy "i18n"\n' + translit('<U02BB> <U2018>;<U0060>'), ELEMENT),
            'M': ctype_text('copy "i18n"', 'copy "D"')}, 'D', '/x67/x60'),
        'include answers': ({'D': ctype_text(
            'copy "i18n"\n' + translit('include "Z";""', '<U02BB> "<U2018>"'),
            ELEMENT), 'M': ctype_text('copy "i18n"', 'copy "D"')},
            'D', '/x67/x60'),
        # A trailing `;` is an empty alternative: the character is dropped.
        'empty alternative': ({'D': ctype_text(
            'copy "i18n"\n' + translit('<U02BB> "<U2018>";'), ELEMENT),
            'M': ctype_text('copy "i18n"', 'copy "D"')}, 'D', '/x67'),
        # The newest entry has no alternative the charmap holds: the
        # older entries of the table are not asked, only the includes.
        'newest without answer': ({'D': ctype_text(
            'copy "i18n"\n' + translit('<U02BB> "<U2018>"'), ELEMENT),
            'M': ctype_text('copy "i18n"\n' + translit(GRAVE), 'copy "D"')},
            'D', None),
        # A line glibc cannot read is no entry: the older line answers.
        'dropped newest': ({'D': ctype_text(
            'copy "i18n"\n' + translit(GRAVE, '<U02BB> ;"<U0027>"'), ELEMENT),
            'M': ctype_text('copy "i18n"', 'copy "D"')}, 'D', '/x67/x60'),
    }

    def key(self, files, defining):
        texts = dict(I18N, **files)
        ck.reset()
        cm = ck.read_charmap(_ascii_charmap(), 'TEST')
        side = ck.Side('t', set(texts), texts, {'TEST': '1'}, {})
        run = ck.TranslitRun(side, cm, 'M')
        parts = ck.elements_of(side.scan(defining))['<gtc>']
        return ck._element_key(parts, cm, run, defining)[0]

    def test_every_measured_case(self):
        for name, (files, defining, want) in self.CASES.items():
            with self.subTest(name):
                self.assertEqual(self.key(files, defining), want)

    def unsettled(self, files, defining='D'):
        with self.assertRaises(ck.Unsettled) as cm:
            self.key(files, defining)
        return str(cm.exception)

    def test_translit_ignore_is_not_settled(self):
        """H12: find_translit2 never moves past a translit_ignore range that
        does not answer, so glibc does not finish."""
        why = self.unsettled({'D': ctype_text(
            'copy "i18n"\n' + translit('translit_ignore <U0300>'), ELEMENT),
            'M': ctype_text('copy "i18n"', 'copy "D"')})
        self.assertIn('translit_ignore', why)

    def test_a_cycle_is_not_settled(self):
        """H12 too: a copy cycle, and an include that leads back to the
        table being searched, never come back with an answer."""
        self.assertIn('cycle', self.unsettled({
            'D': ctype_text('copy "E"', ELEMENT),
            'E': ctype_text('copy "D"'),
            'M': ctype_text('copy "i18n"', 'copy "D"')}))
        self.assertIn('leads back', self.unsettled({
            'D': ctype_text('copy "i18n"\n' + translit('include "i18n";""'),
                            ELEMENT),
            'M': ctype_text('copy "i18n"', 'copy "D"')}))

    def test_a_source_spelled_with_escapes_is_refused(self):
        """M's LC_CTYPE head and END built with the escape: glibc reads
        it before M's LC_COLLATE; the run is refused, never built without
        it."""
        m = ctype_text('copy "i18n"\n' + translit(GRAVE), 'copy "D"') \
            .replace('LC_CTYPE', 'LC_C/TYPE')
        self.assertIn('LC_CTYPE', self.unsettled(
            {'D': ctype_text('copy "i18n"', ELEMENT), 'M': m}))

    def test_lookups_in_two_files_are_not_settled(self):
        files = {'D': ctype_text('copy "i18n"', ELEMENT),
                 'M': ctype_text('copy "i18n"', 'copy "D"')}
        texts = dict(I18N, **files)
        ck.reset()
        cm = ck.read_charmap(_ascii_charmap(), 'TEST')
        run = ck.TranslitRun(ck.Side('t', set(texts), texts, {}, {}), cm, 'M')
        run.lookup('D', 0x2BB)
        with self.assertRaises(ck.Unsettled):
            run.lookup('M', 0x2BB)

    def test_a_missing_include_is_not_settled(self):
        self.assertIn('is not there', self.unsettled({
            'D': ctype_text('copy "i18n"\n' + translit('include "nope";""'),
                            ELEMENT),
            'M': ctype_text('copy "i18n"', 'copy "D"')}))


class TranslitLines(unittest.TestCase):
    """How a translit line is read: its head, and its alternatives as
    read_translit_entry and get_string take them (ld-ctype.c:1786-1917,
    linereader.c:773-1000@2.39)."""

    CHARS = ('%', '/')

    def alts(self, rest):
        return ck._alternatives(rest, self.CHARS)

    def test_alternatives(self):
        for rest, want in (
                (' "<U2018>";"<U0027>" % a comment', [[0x2018], [0x27]]),
                (' <U0068><U0065>', [[0x68, 0x65]]),
                (' "<U2018>";', [[0x2018], []]),
                (' "<U2018>";;"<U0027>"', [[0x2018], [], [0x27]]),
                (' ""', [None]),
                (' <foo>;"x"', [None, [0x78]]),
                (' "<foo>";"x"', [None, [0x78]]),
                (' "a/"b"', [[0x61, 0x22, 0x62]]),
                (' ;"x"', None),
                ('', None),
                ('  % nothing but a comment', None)):
            with self.subTest(rest):
                self.assertEqual(self.alts(rest), want)

    def test_a_string_the_charmap_cannot_hold_is_dropped_as_glibc_reads(self):
        """get_string with no locale drops a string naming a `<U....>` the
        charmap lacks (linereader.c:897-899@2.39), and what the alternative
        had collected stays in glibc's buffer for the next one: Unsettled.
        Alone in its alternative it is just dropped."""
        has = lambda c: c != 0x2018
        self.assertEqual(ck._alternatives(' "<U2018>";"<U0060>"', self.CHARS,
                                          has), [None, [0x60]])
        with self.assertRaises(ck.Unsettled):
            ck._alternatives(' <U0067>"<U2018>";"<U0060>"', self.CHARS, has)

    def test_what_is_not_read_is_unsettled(self):
        for rest in (' /x27', ' "<foo>" "x";"y"', ' "‘"', ' "x',
                     ' default_missing', ' 39'):
            with self.subTest(rest), self.assertRaises(ck.Unsettled):
                self.alts(rest)

    def ct(self, *lines):
        text = ctype_text(translit(*lines))
        return text, ck.ctype_of(text)

    def heads(self, *lines, cp=0x2BB):
        text, ct = self.ct(*lines)
        self.assertIsNone(ct.odd)
        return [rest for _, rest in ck._translit_lines(text, ct, cp)]

    def test_heads(self):
        """A `<U....>` head in either case of hex and either length; a
        quoted head followed by strings, a comment and another code point
        are not entries for U+02BB."""
        self.assertEqual(self.heads('<U02bb> "a"', '<U000002BB> "b"',
                                    '"<U02BB>" "d"', '% <U02BB> "e"',
                                    '<U02BC> "f"'),
                         [' "a"', ' "b"'])

    def test_a_head_spelled_another_way_is_refused(self):
        """`<u02bb>` is a symbol whose entry glibc drops, leaving the rest
        of the line read as an entry of its own; `<U02/BB>` names U+02BB
        through the escape; a raw head is read as the code point from 2.36
        on and not before. The first two make the block unread, the third
        refuses the lookup of that code point only."""
        for line in ('<u02bb> "c"', '<U02/BB> "a"', '"" <U02BB> "a"',
                     '"" include "Z";""'):
            with self.subTest(line):
                self.assertIsNotNone(self.ct(line)[1].odd)
        text, ct = self.ct('ʻ "a"', '<U02BC> "b"')
        self.assertIsNone(ct.odd)
        with self.assertRaises(ck.Unsettled):
            ck._translit_lines(text, ct, 0x2BB)
        self.assertEqual(len(ck._translit_lines(text, ct, 0x2BC)), 1)


class TranslitCtype(unittest.TestCase):
    """ctype_of reads LC_CTYPE as ctype_read does for the forms every
    LC_CTYPE from 2.12 to 2.42 uses, and refuses every other: the four
    rounds of false-negative-reviewer on PR C each found a spelling the
    narrower checks before it read differently from glibc."""

    def test_copy_includes_and_blocks(self):
        ct = ck.ctype_of(ctype_text('copy "i18n"\n\n' + translit(
            'include "a";""', 'include  "<U0062>";""', '<U0041> "a"')
            + '\n' + translit('include "c";""')))
        self.assertIsNone(ct.odd)
        self.assertEqual((ct.copy, ct.includes), ('i18n', ('a', 'b', 'c')))
        self.assertEqual(len(ct.blocks), 2)
        self.assertIsNone(ck.ctype_of(ctype_text(None, ELEMENT)))
        ident = ('comment_char %\nLC_IDENTIFICATION\ncategory '
                 '"i18n:2012";LC_CTYPE\nEND LC_IDENTIFICATION\n')
        self.assertIsNone(ck.ctype_of(ident))

    def test_spellings_glibc_reads_as_copy_and_include(self):
        """get_ident ends a word at `"` and keeps the character after the
        escape inside it (linereader.c:569-589@2.39): `copy"X"` and
        `co/py "X"` are copies, `include"X";""` an include."""
        for body in ('copy"i18n"', 'co/py "i18n"'):
            with self.subTest(body):
                ct = ck.ctype_of(ctype_text(body))
                self.assertEqual((ct.odd, ct.copy), (None, 'i18n'))
                self.assertIn('i18n', ck._named_files(ctype_text(body)))
        ct = ck.ctype_of(ctype_text(translit('include"Z";""')))
        self.assertEqual((ct.odd, ct.includes), (None, ('Z',)))
        # Spellings it does not take are refused, and still followed by
        # the search for names, as a superset.
        for body in (translit('in/clude "i18n";""'), translit('inc/\nlude '
                                                              '"i18n";""')):
            with self.subTest(body):
                self.assertIsNotNone(ck.ctype_of(ctype_text(body)).odd)
                self.assertIn('i18n', ck._named_files(ctype_text(body)))

    def test_what_is_odd(self):
        body = translit('<U02BB> "a"')
        good = ctype_text(body)
        self.assertIsNone(ck.ctype_of(good).odd)
        for name, text in (
                ('second section', good + 'LC_CTYPE\nEND LC_CTYPE\n'),
                ('indented keyword', 'comment_char %\n  LC_CTYPE\n'
                 'copy "i18n"\nEND LC_CTYPE\n'),
                ('indented beside one', good + '  LC_CTYPE\nEND LC_CTYPE\n'),
                ('no END', 'comment_char %\nLC_CTYPE\ncopy "i18n"\n'),
                ('copy not first', ctype_text('upper <U0041>\ncopy "i18n"')),
                ('another word for copy', ctype_text('copying "x"')),
                ('repertoire include', ctype_text(translit(
                    'include "a";"rep"'))),
                ('include outside', ctype_text('include "a";""')),
                ('unquoted include', ctype_text(translit('include a;""'))),
                ('escaped include', ctype_text(translit(
                    'include "trans/lit";""'))),
                ('translit_ignore', ctype_text(translit(
                    'translit_ignore <U0300>'))),
                ('escaped translit_ignore', ctype_text(translit(
                    'translit_ig/nore <U0300>'))),
                ('continued keyword', ctype_text('upper <U0041>;/\n' + body)),
                ('continued entry', ctype_text(translit('<U0041> "a";/',
                                                        '"b"'))),
                ('unclosed block', ctype_text('translit_start\n<U0041> "a"')),
                ('joined block', ctype_text('copy "i18n"\ntranslit_st/\nart\n'
                                            '<U02BB> "<U0060>"\ntranslit_e/\n'
                                            'nd')),
                ('balanced', ctype_text(translit('translit_ignore/x',
                                                 'translit_ignore/y')
                                        + '\ntranslit_st/\nart\n<U02BB> "a"\n'
                                          'translit_e/\nnd')),
                ('head continued', good.replace('LC_CTYPE\n',
                                                'LC_CTYPE /\n', 1)),
                ('above continued', good.replace(
                    'LC_CTYPE\n', 'END LC_IDENTIFICATION/\nLC_CTYPE\n', 1)),
                ('past a comment', good.replace(
                    'LC_CTYPE\n', 'END LC_IDENTIFICATION/\n% note /\n'
                    'LC_CTYPE\n', 1)),
                ('escaped head', good.replace('LC_CTYPE\n', 'LC_CT/YPE\n',
                                              1)),
                ('escaped head and end', good.replace('LC_CTYPE',
                                                      'LC_CT/YPE')),
                ('indented END', ctype_text('  END LC_CTYPE\n' + body)),
                ('bare END', ctype_text('END\n' + body)),
                ('END of another', ctype_text('END LC_COLLATE\n' + body)),
                ('escaped END', ctype_text('EN/D LC_CTYPE\n' + body)),
                ('END escaped name', ctype_text('END LC_C/TYPE\n' + body)),
                ('END after a word', ctype_text('xyz END LC_CTYPE\n' + body)),
                ('line above END', ctype_text(body + '\nupper <U0041>/')),
                ('other comment above END', ctype_text(body + '\n#x/')),
                ('directive above END', ctype_text(body + '\nescape_char /')),
                ('second, escaped', good + 'LC_C/TYPE\n' + body
                 + '\nEND LC_C/TYPE\n'),
                ('escape alone', ctype_text('/\n' + body)),
                ('escape alone above', good.replace('LC_CTYPE\n',
                                                    '/\nLC_CTYPE\n', 1)),
                # Joined to a blank line, so only the escape-alone check
                # sees it.
                ('escape alone, then a blank line', ctype_text(
                    'copy "i18n"\n/\n\n' + body)),
                # The comment takes the next physical line with it.
                ('head with a comment continued', good.replace(
                    'LC_CTYPE\n', 'LC_CTYPE % note /\n', 1)),
                ('keyword after a known statement', ctype_text(
                    'upper <U0041> END LC_CTYPE\n' + body)),
                ('copy naming a keyword', ctype_text('copy "x END"')),
                ('keyword joined after the section', good
                 + 'foo /\nLC_CTYPE\n'),
                ('escape before a second keyword', good + '/ LC_CTYPE\n'
                 + body + '\nEND LC_CTYPE\n'),
                # Round 5. A comment does not stop the join: the next line
                # joins the entry, or lr_ignore_rest drops it.
                ('block comment continued', ctype_text(translit(
                    '<U02BB> "<U0060>" % note /', '<U02BB> "<U0027>"'))),
                ('include comment continued', ctype_text(translit(
                    'include "Z";"" % note /', '<U02BB> "<U0027>"'))),
                ('marker comment continued', ctype_text(
                    'translit_start % note /\n<U02BB> "a"\ntranslit_end')),
                ('END comment continued', good.replace(
                    'END LC_CTYPE\n', 'END LC_CTYPE % note /\n')),
                ('inside another section', good.replace(
                    'LC_CTYPE\n', 'LC_IDENTIFICATION\nLC_CTYPE\n', 1)
                 + 'END LC_IDENTIFICATION\n'),
                ('the END above joined', good.replace(
                    'LC_CTYPE\n', 'LC_IDENTIFICATION\nx /\n'
                    'END LC_IDENTIFICATION\nLC_CTYPE\n', 1)),
                ('a word above that only starts like END', good.replace(
                    'LC_CTYPE\n', 'LC_IDENTIFICATION\nENDING\n'
                    'LC_CTYPE\n', 1)),
                ('two dropped strings, then ;', ctype_text(translit(
                    '"" "";""', 'include "Z";""'))),
                ('the default escape alone', good.replace(
                    'escape_char /\n', '\\\n\nescape_char /\n', 1)),
                ('bytes that are not UTF-8', ctype_text(translit(
                    '<U02BB> "\ufffd"'))),
                # A syntax error on `foo` drops the head with it.
                ('head joined to a plain line above', good.replace(
                    'LC_CTYPE\n', 'foo /\nLC_CTYPE\n', 1)),
                # `#` is no comment where comment_char is `%`.
                ('head joined to a # line above', good.replace(
                    'LC_CTYPE\n', '#x /\nLC_CTYPE\n', 1)),
                # get_ident keeps the character after the escape: glibc
                # opens the section, and LC_CTYPE is inside it.
                ('a section above opened with the escape', good.replace(
                    'LC_CTYPE\n', 'LC_IDENT/IFICATION\nLC_CTYPE\n', 1)),
                ('an opening above in another form', good.replace(
                    'LC_CTYPE\n', 'LC_IDENTIFICATION x\n'
                    'END LC_IDENTIFICATION\nLC_CTYPE\n', 1)),
                # Round 6. The END above is indented; the line that joins
                # it is still the one above its line.
                ('an indented END above joined', good.replace(
                    'LC_CTYPE\n', 'LC_IDENTIFICATION\nx /\n'
                    '  END LC_IDENTIFICATION\nLC_CTYPE\n', 1)),
                ('a tab-indented END above joined', good.replace(
                    'LC_CTYPE\n', 'LC_IDENTIFICATION\nx /\n'
                    '\tEND LC_IDENTIFICATION\nLC_CTYPE\n', 1)),
                # 0x1A ended the file for glibc before 2.36, wherever it
                # stands above the end of LC_CTYPE.
                ('0x1A in a statement', ctype_text(
                    'upper <U0041>\x1a\n' + body)),
                ('0x1A alone above', good.replace(
                    'LC_CTYPE\n', '\x1a\nLC_CTYPE\n', 1)),
                ('0x1A in a comment above', good.replace(
                    'escape_char /\n', 'escape_char /\n% \x1a\n', 1)),
                ('0x1A in a block', ctype_text(translit(
                    '<U02BB> "a" % \x1a'))),
                ('unknown statement', ctype_text('frobnicate <U0041>\n'
                                                 + body)),
                ('a comment run into the block', ctype_text(
                    'upper <U0041>/\n% note /\n' + body)),
                ('repertoiremap', good.replace(
                    'escape_char /\n', 'escape_char /\nrepertoiremap x\n')),
                ('escaped repertoiremap', good.replace(
                    'escape_char /\n', 'escape_char /\nrepertoire/map x\n'))):
            with self.subTest(name):
                ct = ck.ctype_of(text)
                self.assertIsNotNone(ct)
                self.assertIsNotNone(ct.odd)
        # A section above that ends above (with its END indented or not),
        # an entry headed by a string followed by one string (scn_IT at
        # 2.41), and a 0x1A below LC_CTYPE, which glibc meets only after
        # reading it, are read.
        for text in (good.replace('LC_CTYPE\n', 'LC_IDENTIFICATION\n'
                                  'title "x"\nEND LC_IDENTIFICATION\n\n'
                                  'LC_CTYPE\n', 1),
                     good.replace('LC_CTYPE\n', 'LC_IDENTIFICATION\n'
                                  'title "x"\n  END LC_IDENTIFICATION\n'
                                  'LC_CTYPE\n', 1),
                     good + 'LC_TIME\n% \x1a\nEND LC_TIME\n',
                     # Bytes that are not UTF-8 in a comment (with the
                     # comment character in force there) or in a string
                     # are skipped or end only the string.
                     good.replace('escape_char /\n',
                                  'escape_char /\n% caf\ufffd\n', 1),
                     '# caf\ufffd\n' + good,
                     good.replace('LC_CTYPE\n', 'LC_IDENTIFICATION\ntitle '
                                  '"caf\ufffd"\nEND LC_IDENTIFICATION\n'
                                  'LC_CTYPE\n', 1),
                     ctype_text(translit('"a" "b"', '<U02BB> "a"'))):
            with self.subTest(text[:60]):
                self.assertIsNone(ck.ctype_of(text).odd)
        # A comment run into the next line drops only itself, and a
        # directive's argument does not join: neither is refused.
        for text in (good.replace('LC_CTYPE\n', '% a comment /\nLC_CTYPE\n',
                                  1),
                     'comment_char %\nescape_char /\nLC_CTYPE\ncopy "i18n"\n'
                     'END LC_CTYPE\n'):
            with self.subTest(text[:40]):
                self.assertIsNone(ck.ctype_of(text).odd)
        self.assertEqual(ck._joined('a/\n% c /\nb\n% d\nc', '%', '/'),
                         'ab\n\nc')

    def test_a_0xff_byte_is_odd_wherever_it_stands(self):
        """A text read from bytes that held 0xFF (read_blobs_at records it)
        is odd wherever the byte stands, a file with no LC_CTYPE in sight
        included: before 2.36 it ends a string, a section or the file, so
        what glibc reads cannot be told from the text, where it and every
        other byte that is not UTF-8 are one U+FFFD (round 8 of the 13.7
        review). The same texts not so recorded are read."""
        body = translit('<U02BB> "a"')
        good = ctype_text(body)
        texts = {
            'top level': good.replace('LC_CTYPE\n', '\ufffd\nLC_CTYPE\n', 1),
            'in a string above': good.replace(
                'LC_CTYPE\n', 'LC_IDENTIFICATION\ntitle "\ufffd\ufffd '
                'x"\nEND LC_IDENTIFICATION\nLC_CTYPE\n', 1),
            'in a comment': good.replace('escape_char /\n',
                                         'escape_char /\n% \ufffd\n', 1),
            'below LC_CTYPE': good + 'LC_TIME\n% \ufffd\nEND LC_TIME\n',
            'no LC_CTYPE in sight': ctype_text(None, ELEMENT).replace(
                'escape_char /\n', 'escape_char /\ntitle "\ufffd'
                'LC_CTYPE"\n', 1),
            # Two 0xFF end the string and the section before 2.36, so the
            # escape_char in it is read at the top level, and LC_C!TYPE is
            # then LC_CTYPE: nothing but the record says the file names it.
            'an escape set inside a string': (
                'comment_char %\nescape_char /\nLC_IDENTIFICATION\n'
                'title "\ufffd\ufffd escape_char !"\nEND LC_IDENTIFICATION\n'
                'LC_C!TYPE\ncopy "i18n"\nEND LC_C!TYPE\nLC_COLLATE\n'
                + ELEMENT + '\nEND LC_COLLATE\n')}
        for name, text in texts.items():
            with self.subTest(name):
                ck.reset()
                self.assertTrue(ck.ctype_of(text) is None
                                or ck.ctype_of(text).odd is None)
                g.TEXTS_WITH_0XFF.add(text)
                try:
                    ck.reset()
                    self.assertIsNotNone(ck.ctype_of(text))
                    self.assertIn('0xFF', ck.ctype_of(text).odd)
                    self.assertTrue(ck._names_ctype(text))
                finally:
                    g.TEXTS_WITH_0XFF.discard(text)
                    ck.reset()

    def test_a_0xff_record_wins_over_an_earlier_look(self):
        """The caches are keyed by text value, and a text with the same
        value, decoded from another invalid byte, can be looked at before
        the one read from 0xFF is recorded (ctype_moved runs before the
        unchanged files are read): with no reset in between, the record
        still decides (round 9 of the 13.7 review)."""
        text = ('comment_char %\nescape_char /\nLC_IDENTIFICATION\n'
                'title "\ufffd\ufffd x"\nEND LC_IDENTIFICATION\n'
                'LC_C!TYPE\ncopy "i18n"\nEND LC_C!TYPE\n')
        ck.reset()
        self.assertIsNone(ck.ctype_of(text))
        self.assertFalse(ck._names_ctype(text))
        g.TEXTS_WITH_0XFF.add(text)
        try:
            self.assertIn('0xFF', ck.ctype_of(text).odd)
            self.assertTrue(ck._names_ctype(text))
        finally:
            g.TEXTS_WITH_0XFF.discard(text)
            ck.reset()

    def test_reading_characters(self):
        """`%` or `#` and `/` or `\\`, set by plain directive lines before
        the first section: what every file from 2.12 to 2.42 does. glibc
        takes any one character, reads a directive's argument from the next
        line when its line ends in the escape in force, and reads
        directives only at the top level (locfile.c:107-150@2.39)."""
        base = ctype_text(translit('<U02BB> "a"'))
        self.assertEqual(ck._ctype_reading(base), ('%', '/'))
        self.assertEqual(ck._ctype_reading(base.replace('escape_char /\n', '')
                                     .replace('comment_char %\n', '')),
                         ('#', '\\'))
        # escape_char above comment_char, as af_ZA writes it at 2.12: a
        # directive line ending in the escape joins nothing.
        self.assertEqual(ck._ctype_reading('escape_char /\ncomment_char %\n'
                                     + base.split('\n', 2)[2]), ('%', '/'))
        for name, text in (
                ('escape !', base.replace('escape_char /', 'escape_char !')),
                ('comment !', base.replace('comment_char %', 'comment_char !')),
                ('escaped word', base.replace('escape_char /',
                                              'escape_ch/ar !')),
                ('comment char /', base.replace('comment_char %',
                                                'comment_char /')),
                ('argument below', base.replace('escape_char /',
                                                'escape_char \\\n!')),
                ('word split', base.replace('escape_char /',
                                            'escape_\\\nchar !')),
                ('escape_char \\ alone', base.replace('escape_char /',
                                                      'escape_char \\')),
                # A valid argument, so that only the position refuses it.
                ('a valid directive after a section', base.replace(
                    'escape_char /\n', 'escape_char /\nLC_IDENTIFICATION\n'
                    'END LC_IDENTIFICATION\ncomment_char #\n', 1)),
                ('directive continued from above', base.replace(
                    'escape_char /\n', 'escape_char /\nupper /\n'
                    'comment_char #\n', 1)),
                # The syntax error on `x` drops the logical line, both
                # continued lines with it (round 5, finding 6).
                ('directive past a continued comment', base.replace(
                    'escape_char /\n', 'x \\\n% c \\\nescape_char /\n', 1)),
                ('after a section', 'comment_char %\nLC_IDENTIFICATION\n'
                 'END LC_IDENTIFICATION\nescape_char !\n'
                 + base.split('\n', 2)[2])):
            with self.subTest(name):
                self.assertIsNone(ck._ctype_reading(text))
                self.assertTrue(ck._names_ctype(text))
                self.assertIsNotNone(ck.ctype_of(text).odd)
        bang = 'comment_char %\nescape_char !\nLC_C!TYPE\nEND LC_C!TYPE\n'
        self.assertTrue(ck._names_ctype(bang))
        self.assertIsNotNone(ck.ctype_of(bang).odd)
        self.assertIn(-1, ck._quick_cps(ck.Scan(ctype_text(None, ELEMENT)
                      .replace('escape_char /', 'escape_char !'))))
        # Scan's own refusal knows escape_char only: comment_char is this
        # check's alone.
        bang = ck.Scan(ctype_text(None, ELEMENT).replace('comment_char %',
                                                          'comment_char !'))
        self.assertIsNone(bang.odd_keyword)
        self.assertIn(-1, ck._quick_cps(bang))
        odd = ctype_text(None, 'collating-element <x> from "g<U02!BB>"') \
            .replace('escape_char /', 'escape_char \\\n!')
        self.assertIn(-1, ck._quick_cps(ck.Scan(odd)))

    def test_the_escape_free_text_of_a_large_file(self):
        """Over 1 MB _bare goes by position (iso14651_t1_common, 3.4 MB,
        holds four escapes): the same text as for a small one."""
        tail = 'collating-ele/\nment <x> from "a\\"b"'
        for text in (tail, 'x' * (1 << 20) + tail):
            with self.subTest(len(text)):
                ck.reset()
                self.assertTrue(ck._bare(text).endswith(
                    'collating-element <x> from "a"b"'))

    def test_elements(self):
        scan = ck.Scan(ctype_text(None, 'collating-element <D-Z<> from '
                                  '"<U0044><U017D>"\n'
                                  'collating-element <x> from "a/"<U0042>"'))
        self.assertEqual(ck.elements_of(scan),
                         {'<D-Z<>': (('u', 0x44), ('u', 0x17D)),
                          '<x>': (('a', 'a'), ('a', '"'), ('u', 0x42))})
        with self.assertRaises(ck.Unsettled):
            ck.reset()
            ck.elements_of(ck.Scan(ctype_text(None, 'collating-element <x> '
                                              'from "a"\ncollating-element '
                                              '<x> from "b"')))
        # The keyword built with the escape (round 2 of the reviewer).
        for line in ('collating-ele/ment <x> from "g<U02BB>"',
                     'collating-ele/\nment <x> from "g<U02BB>"'):
            with self.subTest(line):
                ck.reset()
                sc = ck.Scan(ctype_text('copy "i18n"', line))
                side = ck.Side('t', {'D'}, {'D': sc.text}, {}, {})
                self.assertTrue(ck._defines_elements(side, 'D'))
                self.assertIn(-1, ck._quick_cps(sc))
                with self.assertRaises(ck.Unsettled):
                    ck.elements_of(sc)
        # One block, read with two escape characters: two answers.
        ck.reset()
        body = 'collating-element <x> from "a/"<U02BB>"'
        slash = ctype_text(None, body)
        back = slash.replace('escape_char /', 'escape_char \\')
        self.assertEqual(ck.elements_of(ck.Scan(slash)),
                         {'<x>': (('a', 'a'), ('a', '"'), ('u', 0x2BB))})
        with self.assertRaises(ck.Unsettled):
            ck.elements_of(ck.Scan(back))
        for line in ('collating-element <x> from "a" junk',
                     'collating-element <x> from "ʻ"',
                     'collating-element <x> from /\n"a"'):
            with self.subTest(line), self.assertRaises(ck.Unsettled):
                ck.reset()
                ck.elements_of(ck.Scan(ctype_text(None, line)))


class WhatTheCheckLeavesOut(unittest.TestCase):
    """collation_keys.left_out, 16.322: what the character set check lists
    and what it leaves out because step 2 lists it already, which step
    11's cross is still told (listed_sources(skipped=True)); a
    transliteration is left out where step 2 lists its source, and where
    the check lists its build already (false-negative-reviewer, round
    1)."""

    P = ('UTF-8', 'UTF-8')

    def test_each_left_out_is_kept(self):
        aa = ck.Found('aa', 'aa.UTF-8', self.P, set(), [], 'a `...` range')
        cc = ck.Found('cc', 'cc.UTF-8', self.P, {0x41}, ['cc'], None)
        t_aa = ck.Translit('aa', 'aa.UTF-8', self.P, 1, {0x42}, [], None)
        t_bb = ck.Translit('bb', 'bb.UTF-8', self.P, 1, {0x43}, [], None)
        t_cc = ck.Translit('cc', 'cc.UTF-8', self.P, 1, {0x44}, [], None)
        found, skipped, kept, tskipped = ck.left_out(
            [aa, cc], [t_aa, t_bb, t_cc], {'cc'})
        self.assertEqual((found, skipped, kept, tskipped),
                         ([aa], [cc], [t_bb], [t_aa, t_cc]))

    def test_nothing_listed_leaves_nothing_out(self):
        t_bb = ck.Translit('bb', 'bb.UTF-8', self.P, 1, {0x43}, [], None)
        self.assertEqual(ck.left_out([], [t_bb], set()), ([], [], [t_bb], []))


class TranslitCompare(unittest.TestCase):
    """compare()'s point 6 over two Sides: when it compares, what it lists,
    and what it does not settle."""

    SUP = 'SUPPORTED-LOCALES=\\\nM/TEST \\\n'

    def run_compare(self, old_texts, new_texts, old_cm=None, new_cm=None,
                    listed=(), ask_utf8=None):
        old_cm = old_cm or _ascii_charmap()
        new_cm = new_cm or old_cm
        old, new = sides(dict(I18N, **old_texts), dict(I18N, **new_texts),
                         {'TEST': old_cm}, {'TEST': new_cm})
        if isinstance(ask_utf8, tuple):
            old.ask_utf8, new.ask_utf8 = ask_utf8
        else:
            old.ask_utf8 = new.ask_utf8 = ask_utf8
        b = ck.supported_builds(self.SUP, 't')
        return ck.compare(old, new, b, b, lambda: set(listed))

    BASE = {'D': ctype_text('copy "i18n"', ELEMENT),
            'M': ctype_text('copy "i18n"', 'copy "D"')}

    def test_a_charmap_change_alone_is_found(self):
        """H1, measured as M2: the charmap gains U+2018, which D's
        transliteration names and no LC_COLLATE does. The character set
        search finds nothing; point 6 does."""
        files = {'D': ctype_text('copy "i18n"\n'
                                 + translit('<U02BB> "<U2018>";"<U0027>"'),
                                 ELEMENT),
                 'M': ctype_text('copy "i18n"', 'copy "D"')}
        r = self.run_compare(files, files,
                             new_cm=_ascii_charmap('<U2018> /x91'))
        self.assertEqual(r.found, [])
        self.assertEqual([(f.source, f.changed, f.chars, f.via, f.reason)
                          for f in r.translit.found],
                         [('M', 1, {0x2BB}, ['D'], None)])
        self.assertEqual(listed_of(r), {'M': 'transliteration'})

    def test_a_change_in_the_source_s_lc_ctype_is_found(self):
        """H2: neither D nor anything its LC_CTYPE reaches changes; M's
        LC_CTYPE, read before its LC_COLLATE, gains the entry."""
        new = dict(self.BASE, M=ctype_text('copy "i18n"\n' + translit(GRAVE),
                                           'copy "D"'))
        r = self.run_compare(self.BASE, new)
        self.assertEqual([(f.source, f.changed) for f in r.translit.found],
                         [('M', 1)])

    def test_a_change_in_an_include_is_found(self):
        new = dict(self.BASE)
        new['translit_neutral'] = ctype_text(translit(APOS))
        r = self.run_compare(self.BASE, new)
        self.assertEqual([(f.source, f.changed) for f in r.translit.found],
                         [('M', 1)])

    def test_d_gaining_lc_ctype_is_found(self):
        old = dict(self.BASE, D=ctype_text(None, ELEMENT))
        new = dict(self.BASE, D=ctype_text('copy "i18n"\n' + translit(APOS),
                                           ELEMENT))
        r = self.run_compare(old, new)
        self.assertEqual([(f.source, f.changed) for f in r.translit.found],
                         [('M', 1)])

    def test_nothing_that_changed_is_not_compared(self):
        """With no charmap changed, no LC_CTYPE read differently: no point
        6 at all. With a charmap changed and nothing the run reads, the
        build is counted as not compared, never as compared and equal."""
        r = self.run_compare(self.BASE, dict(self.BASE))
        self.assertIsNone(r.translit)
        r = self.run_compare(self.BASE, dict(self.BASE),
                             new_cm=_ascii_charmap('<U00E9> /xe9'))
        self.assertIsNotNone(r.translit)
        self.assertEqual((r.translit.elements, r.translit.unmoved), (1, 0))
        unrelated = dict(self.BASE, other=ctype_text('upper <U0042>'))
        r = self.run_compare(dict(self.BASE, other=ctype_text('upper <U0041>')),
                             unrelated)
        self.assertEqual((r.translit.elements, r.translit.unmoved,
                          r.translit.found), (0, 1, []))

    def test_a_raw_character_in_a_from_string_is_listed(self):
        """The quick search takes a raw non-ASCII character as the code
        point it is, so the build is planned and the strict read refuses
        the string; missed there, the build would never be compared."""
        raw = ELEMENT.replace('g<U02BB>', 'gʻ')
        old = dict(self.BASE, D=ctype_text('copy "i18n"', raw))
        new = dict(old, M=ctype_text('copy "i18n"\n' + translit(GRAVE),
                                     'copy "D"'))
        r = self.run_compare(old, new)
        self.assertEqual([(f.source, f.changed) for f in r.translit.found],
                         [('M', 0)])
        self.assertIn('raw non-ASCII', r.translit.found[0].reason)
        self.assertEqual(listed_of(r),
                         {'M': 'transliteration not compared'})

    def test_a_raw_character_is_read_only_where_localedef_reads_utf8(self):
        """Before UTF8_READER (2.36) a raw head is bytes that make glibc
        swallow the next line: the build is compared only where git says
        the tag holds the commit, and listed where it does not or cannot
        say. A raw character in a comment is skipped by every glibc."""
        def files(entry, comment=''):
            return dict(self.BASE, D=ctype_text(
                'copy "i18n"\n' + translit('é "e"' + comment, entry),
                ELEMENT))
        old, new = files(APOS), files(GRAVE)
        r = self.run_compare(old, new, ask_utf8=lambda: True)
        self.assertEqual([(f.source, f.changed, f.reason)
                          for f in r.translit.found], [('M', 1, None)])
        for ask, why in ((lambda: False, 'does not hold it'),
                         (lambda: None, 'could not tell'),
                         (None, 'could not tell')):
            with self.subTest(why):
                r = self.run_compare(old, new, ask_utf8=ask)
                self.assertEqual([(f.source, f.changed)
                                  for f in r.translit.found], [('M', 0)])
                self.assertIn(why, r.translit.found[0].reason)
                self.assertIn('raw non-ASCII', r.translit.found[0].reason)
                # The side is named as the reason names it (16.183), never
                # "this tag": a build or a commit is read here too.
                self.assertRegex(r.translit.found[0].reason,
                                 r'(and \S+ does not hold it|whether \S+ '
                                 r'holds it)$')
        def commented(entry):
            return dict(self.BASE, D=ctype_text(
                'copy "i18n"\n' + translit(entry + ' % ‘ -> x'), ELEMENT))
        r = self.run_compare(commented(APOS), commented(GRAVE))
        self.assertEqual([(f.source, f.changed, f.reason)
                          for f in r.translit.found], [('M', 1, None)])

    def test_an_unchanged_raw_table_is_compared_across_the_utf8_reader(self):
        """The same raw head reads as other code points on either side of
        UTF8_READER, so a file that did not change is compared there: with
        nothing else changed (compare runs point 6 for it), and with point 6
        running for another reason (the shortcut does not count it as
        unchanged). Two sides that read alike, or that git places neither
        way, leave it alone."""
        raw = dict(self.BASE, translit_neutral=ctype_text(translit(
            'é "e"', '<U02BB> "<U2018>"')))
        yes, no, unknown = (lambda: True), (lambda: False), (lambda: None)
        moved = dict(raw, other=ctype_text('upper <U0042>'))
        for name, new in (('nothing else changed', raw),
                          ('another file moved', moved)):
            old = dict(raw, other=ctype_text('upper <U0041>')) \
                if new is moved else raw
            for asks, why in (((no, yes), 'does not hold it'),
                              ((unknown, yes), 'could not tell')):
                with self.subTest(name, why=why):
                    r = self.run_compare(old, new, ask_utf8=asks)
                    self.assertEqual([(f.source, f.changed)
                                      for f in r.translit.found], [('M', 0)])
                    self.assertIn(why, r.translit.found[0].reason)
            for asks in ((yes, yes), (unknown, unknown)):
                with self.subTest(name, asks=asks):
                    r = self.run_compare(old, new, ask_utf8=asks)
                    if new is raw:
                        self.assertIsNone(r.translit)
                    else:
                        self.assertEqual((r.translit.found,
                                          r.translit.unmoved), ([], 1))

    def test_an_unchanged_raw_from_string_is_compared_across_the_reader(self):
        """A raw character in a from string is bytes before UTF8_READER and
        a code point from it, so an unchanged defining file is compared
        where the readers differ: on the element line, or on the line a
        continued from string goes on to. In a comment it is skipped."""
        yes, no = (lambda: True), (lambda: False)
        for name, el in (
                ('on the line', ELEMENT.replace('g<U02BB>', 'gʻ')),
                ('on a continued line', ELEMENT.replace(
                    'from "g<U02BB>"', 'from /\n"gʻ"')),
                # The string goes on across the join; get_string knows no
                # comment (round 8 of the review).
                ('continued past a %', ELEMENT.replace(
                    'from "g<U02BB>"', 'from "g/\n%ʻ"')),
                # A line joined to the one above is no comment line, so
                # the join goes on past it (round 9).
                ('three lines, the middle one opening with %',
                 ELEMENT.replace('from "g<U02BB>"', 'from "g/\n%/\n%ʻ"'))):
            files = dict(self.BASE, D=ctype_text('copy "i18n"', el))
            with self.subTest(name):
                r = self.run_compare(files, files, ask_utf8=(no, yes))
                self.assertEqual([(f.source, f.changed)
                                  for f in r.translit.found], [('M', 0)])
                self.assertIsNone(self.run_compare(
                    files, files, ask_utf8=(yes, yes)).translit)
        files = dict(self.BASE, D=ctype_text('copy "i18n"', ELEMENT.replace(
            'from "g<U02BB>"', 'from "g<U02BB>" % ʻ')))
        r = self.run_compare(files, files, ask_utf8=(no, yes))
        self.assertEqual((r.translit.found, r.translit.unmoved), ([], 1))

    def test_a_byte_that_is_not_utf8_above_counts_from_2_36(self):
        """From 2.36 a byte that is not UTF-8 ends a string as illegal, and
        LC_IDENTIFICATION's string fields go on reading the rest of the line
        as statements; before, it is a byte of the string, and only 0xFF
        (recorded apart) changes anything. So a build whose source has one
        above LC_CTYPE is listed where a tag reads UTF-8 or git cannot
        say, and compared where neither does; unchanged, it is compared
        where the readers differ."""
        yes, no, unknown = (lambda: True), (lambda: False), (lambda: None)
        def m(entry):
            return ('comment_char %\nescape_char /\nLC_IDENTIFICATION\n'
                    'title "caf\ufffd"\nEND LC_IDENTIFICATION\n'
                    + 'LC_CTYPE\ncopy "i18n"\n' + translit(entry)
                    + '\nEND LC_CTYPE\nLC_COLLATE\ncopy "D"\nEND LC_COLLATE\n')
        old, new = dict(self.BASE, M=m(GRAVE)), dict(self.BASE, M=m(APOS))
        r = self.run_compare(old, new, ask_utf8=(no, no))
        self.assertEqual([(f.source, f.changed, f.reason)
                          for f in r.translit.found], [('M', 1, None)])
        for asks in ((yes, yes), (unknown, unknown), (no, yes)):
            with self.subTest(asks=asks):
                r = self.run_compare(old, new, ask_utf8=asks)
                self.assertEqual([(f.source, f.changed)
                                  for f in r.translit.found], [('M', 0)])
                self.assertIn('not UTF-8', r.translit.found[0].reason)
        r = self.run_compare(old, old, ask_utf8=(no, yes))
        self.assertEqual([(f.source, f.changed)
                          for f in r.translit.found], [('M', 0)])
        self.assertIsNone(self.run_compare(old, old,
                                           ask_utf8=(no, no)).translit)

    def test_a_0xff_byte_anywhere_in_the_run_lists_every_build(self):
        """One gate for the byte read_blobs_at records: with one in any
        locale file or charmap the run holds, every build is listed, so no
        path of the plan can pass over it -- an unrelated file; the build's
        own source, whose two 0xFF let an escape_char inside a string act
        and spell `<U02!BB>` (round 10 of the 13.7 review); a charmap read
        only once the plan is made. Not recorded, the same run compares."""
        new_neutral = ctype_text(translit('<U02BB> "<U2018>"', APOS))
        zz = ctype_text('upper <U0041>') + '% \ufffd\n'
        esc = ('comment_char %\nescape_char /\nLC_IDENTIFICATION\n'
               'title "\ufffd\ufffd escape_char !"\nEND LC_IDENTIFICATION\n'
               'LC_CTYPE\ncopy "i18n"\nEND LC_CTYPE\nLC_COLLATE\n'
               + ELEMENT.replace('<U02BB>', '<U02!BB>') + '\nEND LC_COLLATE\n')
        for name, old, recorded in (
                ('an unrelated file', dict(self.BASE, zz=zz), zz),
                ('the source itself', dict(self.BASE, M=esc), esc)):
            new = dict(old, translit_neutral=new_neutral)
            with self.subTest(name):
                ck.reset()
                self.assertNotIn('0xFF', str(self.run_compare(old, new)))
                g.TEXTS_WITH_0XFF.add(recorded)
                try:
                    r = self.run_compare(old, new)
                    self.assertEqual([(f.source, f.changed)
                                      for f in r.translit.found], [('M', 0)])
                    self.assertIn('0xFF', r.translit.found[0].reason)
                finally:
                    g.TEXTS_WITH_0XFF.discard(recorded)
                    ck.reset()
        # A charmap the Sides do not hold until the plan asks for it.
        cm = _ascii_charmap()
        old, new = sides(dict(I18N, **self.BASE),
                         dict(I18N, **self.BASE, translit_neutral=new_neutral),
                         {'TEST': cm}, {'TEST': cm})
        for side in (old, new):
            del side.charmap_texts['TEST']

        def read_more(charmaps, locales=False):
            # Only what the plan asks for: a read of locale files alone
            # brings no charmap.
            for side in (old, new):
                if 'TEST' in charmaps.get(side.tag, ()):
                    side.charmap_texts['TEST'] = cm
        b = ck.supported_builds(self.SUP, 't')
        g.TEXTS_WITH_0XFF.add(cm)
        try:
            ck.reset()
            r = ck.compare(old, new, b, b, lambda: set(), read_more)
            self.assertEqual([(f.source, f.changed)
                              for f in r.translit.found], [('M', 0)])
            self.assertIn('TEST at t1', r.translit.found[0].reason)
        finally:
            g.TEXTS_WITH_0XFF.discard(cm)
            ck.reset()

    def test_a_raw_table_is_read_with_its_own_characters(self):
        """One LC_CTYPE section, two files: under escape `/` the raw é is
        in a comment, under the default `\\` the backslash escapes the
        quote and é is in the string. The first look must not answer for
        the other file (round 10 of the 13.7 review)."""
        section = ('LC_CTYPE\ntranslit_start\n<U02BB> "x\\" % é"\n'
                   'translit_end\nEND LC_CTYPE\n')
        f = dict(I18N)
        for n, head in (('1', 'comment_char %\nescape_char /\n'),
                        ('2', 'comment_char %\n')):
            f['T' + n] = head + section
            f['D' + n] = ctype_text('copy "i18n"\n' + translit(
                f'include "T{n}";""'), ELEMENT.replace('<gtc>', f'<gt{n}>'))
            f['M' + n] = ctype_text('copy "i18n"', f'copy "D{n}"')
        sup = 'SUPPORTED-LOCALES=\\\nM1/TEST \\\nM2/TEST \\\n'
        cm = _ascii_charmap('<U00E9> /xe9')
        old, new = sides(f, dict(f), {'TEST': cm}, {'TEST': cm})
        old.ask_utf8, new.ask_utf8 = (lambda: False), (lambda: True)
        b = ck.supported_builds(sup, 't')
        ck.reset()
        r = ck.compare(old, new, b, b, lambda: set())
        self.assertEqual([(x.source, x.changed) for x in r.translit.found],
                         [('M2', 0)])
        self.assertIn('raw non-ASCII', r.translit.found[0].reason)
        self.assertEqual(r.translit.unmoved, 1)

    def test_which_readers_differ(self):
        """Across UTF8_READER, or where git places one side and not the
        other; two sides git places neither way are one reader (the
        repository does not hold the commit; a shallow clone is refused
        before this is asked)."""
        def side(ans):
            s = ck.Side('t', set(), {}, {}, {})
            s.ask_utf8 = lambda: ans
            return s
        for a, b, want in ((True, True, False), (False, False, False),
                           (None, None, False), (True, False, True),
                           (False, True, True), (True, None, True),
                           (None, False, True)):
            with self.subTest(a=a, b=b):
                self.assertIs(ck._readers_differ(side(a), side(b)), want)

    def test_what_cannot_be_settled_is_listed(self):
        bad = dict(self.BASE, D=ctype_text(
            'copy "i18n"\n' + translit('translit_ignore <U0300>'), ELEMENT))
        r = self.run_compare(bad, dict(bad, M=ctype_text(
            'copy "i18n"\n' + translit(GRAVE), 'copy "D"')))
        self.assertEqual(len(r.translit.found), 1)
        self.assertIn('translit_ignore', r.translit.found[0].reason)
        self.assertEqual(listed_of(r),
                         {'M': 'transliteration not compared'})
        # Not counted among the compared, which the line above the `!!`
        # would otherwise call "none is built differently".
        self.assertEqual((r.translit.elements, r.translit.builds), (0, 0))

    def test_a_continued_element_line_is_not_settled(self):
        """The from string is on the next line, which glibc joins: the
        quick search sees no code point on the line it reads, and must
        still send the file to the strict reader, which refuses it."""
        d = ctype_text('copy "i18n"', 'collating-element <x> from /\n'
                       '"g<U02BB>"\norder_start forward\n<x>\norder_end')
        old = dict(self.BASE, D=d)
        new = dict(old, M=ctype_text('copy "i18n"\n' + translit(GRAVE),
                                     'copy "D"'))
        r = self.run_compare(old, new)
        self.assertEqual([f.source for f in r.translit.found], ['M'])
        self.assertIn('continued', r.translit.found[0].reason)

    def test_elements_that_differ_between_the_tags_are_listed(self):
        """Round 2 of the reviewer, on 2.27..2.28: fi_FI gains its
        elements, so they are not compared, and the line said "no compared
        locale build builds a collating element out of a transliteration".
        Now each such build is listed with that reason: counted as listed
        anyway when step 2's list has it, a `!!` when it does not."""
        new = dict(self.BASE, D=ctype_text(
            'copy "i18n"', ELEMENT.replace(
                'order_start', 'collating-element <y> from "h<U02BB>"\n'
                'order_start')))
        r = self.run_compare(self.BASE, new, listed=['M'])
        self.assertEqual((r.translit.found, [x.source for x in
                                              r.translit_skipped],
                          r.translit.elements), ([], ['M'], 0))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            nc.print_translit_report(r, 't2', bang=f.by_hand)
        self.assertEqual(flat(buf.getvalue()), flat(
            'Transliteration (LC_CTYPE): the 1 locale build that may build a '
            'collating element out of a transliteration is listed already, '
            'so none was compared.'))
        r = self.run_compare(self.BASE, new)
        self.assertIn('differ between the two sides',
                      r.translit.found[0].reason)

    def test_a_build_listed_anyway_is_counted(self):
        """Counted, and its changed elements still in the printed total:
        the line read "none is built differently" over it (reviewer of PR
        C)."""
        new = dict(self.BASE, M=ctype_text('copy "i18n"\n' + translit(GRAVE),
                                           'copy "D"'))
        r = self.run_compare(self.BASE, new, listed=['M'])
        self.assertEqual((r.translit.found,
                          [x.source for x in r.translit_skipped]), ([], ['M']))
        self.assertEqual(listed_of(r), {})
        # What step 11's cross is told of M (16.322).
        self.assertEqual(listed_of(r, skipped=True),
                         {'M': 'transliteration'})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            nc.print_translit_report(r, 't2', bang=f.by_hand)
        self.assertIn('1 is built differently at t2.', flat(buf.getvalue()))

    def test_a_second_lc_collate_in_the_defining_file_is_refused(self):
        """glibc reads every LC_COLLATE section of a file (H11); an element
        defined in a second one is not in elements_of's block."""
        d = (ctype_text('copy "i18n"', ELEMENT)
             + 'LC_COLLATE\ncollating-element <y> from "h<U02BB>"\n'
               'END LC_COLLATE\n')
        old = dict(self.BASE, D=d)
        new = dict(old, M=ctype_text('copy "i18n"\n' + translit(GRAVE),
                                     'copy "D"'))
        r = self.run_compare(old, new)
        self.assertEqual([f.source for f in r.translit.found], ['M'])
        self.assertIn('second LC_COLLATE', r.translit.found[0].reason)

    def test_elements_only_in_a_second_section_are_refused(self):
        """The first block defines none, the second one does: the file
        is still planned, and refused."""
        d = (ctype_text('copy "i18n"', 'order_start forward\n<U0041>\n'
                        'order_end')
             + 'LC_COLLATE\ncollating-element <y> from "h<U02BB>"\n'
               'END LC_COLLATE\n')
        old = dict(self.BASE, D=d)
        new = dict(old, M=ctype_text('copy "i18n"\n' + translit(GRAVE),
                                     'copy "D"'))
        r = self.run_compare(old, new)
        self.assertEqual([f.source for f in r.translit.found], ['M'])
        self.assertIsNotNone(r.translit.found[0].reason)

    def test_what_cannot_be_read_is_refused_before_the_shortcut(self):
        """Round 3 of the reviewer: M's LC_COLLATE keyword after blanks
        (glibc reads it), D includes Z2, Z2 changes, no charmap change.
        The shortcut "nothing it reads changed" ran first and said so."""
        m = ctype_text('copy "i18n"', 'copy "D"').replace(
            '\nLC_COLLATE', '\n  LC_COLLATE')
        old = dict(self.BASE, M=m, Z2=ctype_text(translit(GRAVE)),
                   D=ctype_text('copy "i18n"\n' + translit('include "Z2";""'),
                                ELEMENT))
        new = dict(old, Z2=ctype_text(translit(APOS)))
        r = self.run_compare(old, new)
        self.assertEqual([f.source for f in r.translit.found], ['M'])
        self.assertIsNotNone(r.translit.found[0].reason)
        self.assertEqual(r.translit.unmoved, 0)

    def test_an_include_read_with_another_escape_stops_the_shortcut(self):
        """Z, identical at both tags, is read with `!` and includes Z2
        as `in!clude`, which the search for names cannot see; Z2 changes.
        Z is not read as it looks, so nothing is taken as unchanged."""
        z = ctype_text(translit('in!clude "Z2";""')).replace(
            'escape_char /', 'escape_char !')
        old = dict(self.BASE, Z=z, Z2=ctype_text(translit(GRAVE)),
                   D=ctype_text('copy "i18n"\n' + translit('include "Z";""'),
                                ELEMENT))
        new = dict(old, Z2=ctype_text(translit(APOS)))
        r = self.run_compare(old, new)
        self.assertEqual([f.source for f in r.translit.found], ['M'])
        self.assertEqual(r.translit.unmoved, 0)

    def test_a_source_with_an_escaped_head_is_refused(self):
        """`LC_C/TYPE` before LC_COLLATE: glibc reads M's LC_CTYPE
        first; the run was built without it."""
        m = ctype_text('copy "i18n"\n' + translit(GRAVE), 'copy "D"').replace(
            'LC_CTYPE', 'LC_C/TYPE')
        r = self.run_compare(dict(self.BASE, M=m), dict(self.BASE, M=m),
                             new_cm=_ascii_charmap('<U00E9> /xe9'))
        self.assertEqual([f.source for f in r.translit.found], ['M'])
        self.assertIsNotNone(r.translit.found[0].reason)

    def test_a_copy_spelled_without_a_blank_is_followed(self):
        """`copy"i18n"` is a copy to glibc: a change in what it reaches
        is compared."""
        old = dict(self.BASE, D=ctype_text('copy"i18n"', ELEMENT))
        new = dict(old, translit_neutral=ctype_text(translit(APOS)))
        r = self.run_compare(old, new)
        self.assertEqual([(f.source, f.changed) for f in r.translit.found],
                         [('M', 1)])

    def test_a_table_read_with_another_escape_is_refused(self):
        """translit_neutral, reached through i18n, is read with `!` as its
        escape: refused, never compared as if `/` were."""
        odd = ctype_text(translit(APOS)).replace('escape_char /',
                                                 'escape_char !')
        new = dict(self.BASE, translit_neutral=odd)
        r = self.run_compare(self.BASE, new)
        self.assertEqual([f.source for f in r.translit.found], ['M'])
        self.assertIsNotNone(r.translit.found[0].reason)


class CtypeMoved(unittest.TestCase):
    """ctype_moved decides that nothing needs reading: every way an
    LC_CTYPE can be read differently must say yes."""

    def moved(self, old, new, old_present=None, new_present=None):
        o = ck.Side('t1', set(old_present or old), dict(old), {}, {})
        n = ck.Side('t2', set(new_present or new), dict(new), {}, {})
        return ck.ctype_moved(o, n)

    def test_each_way(self):
        base = ctype_text('copy "i18n"', 'copy "x"')
        for name, new in (
                ('LC_CTYPE', ctype_text('copy "i18n"\n' + translit(GRAVE),
                                        'copy "x"')),
                ('order', ctype_text('copy "i18n"', 'copy "x"',
                                     ctype_first=False)),
                ('comment char', base.replace('comment_char %',
                                              'comment_char #')),
                ('repertoiremap', 'repertoiremap x\n' + base)):
            with self.subTest(name):
                self.assertTrue(self.moved({'a': base}, {'a': new}))
        self.assertTrue(self.moved({'a': base}, {'a': base},
                                   new_present={'a', 'b'}))
        # An escaped head: its section is compared as the whole text.
        esc = base.replace('LC_CTYPE', 'LC_C/TYPE')
        self.assertTrue(self.moved({'a': esc}, {'a': esc.replace(
            'copy "i18n"', 'copy "i18n"\n' + translit(GRAVE))}))
        self.assertFalse(self.moved({'a': base}, {'a': ctype_text(
            'copy "i18n"', 'copy "y"')}))
        # Two blobs whose bytes differ only where they decode as U+FFFD:
        # equal texts, two objects (round 5, finding 7).
        a = base + '% \ufffd\n'
        b = ''.join([base, '% \ufffd\n'])
        self.assertIsNot(a, b)
        self.assertTrue(self.moved({'a': a}, {'a': b}))


class TranslitReportLines(unittest.TestCase):
    """Lines print_translit_report writes, each held to the record it
    returns (_harness.translit_held)."""

    def lines(self, translit, builds=2, skipped=(), new='t2'):
        r = ck.Report(None, builds, ['TEST'], [], {}, [], [], [], [],
                      translit, list(skipped))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rec = nc.print_translit_report(r, new, old='t1', bang=f.by_hand)
        out = buf.getvalue()
        _harness.translit_held(out, rec, 'lines', ('t1', new), 'tags')
        self.rec = rec
        return out

    def test_every_form_held_to_its_record(self):
        """Every line, list and count print_translit_report prints, two of
        each list, held to its record, the record asserted; and the holder
        refuses the text with one field of the record changed. No real
        pair measured prints the list or the "more" line; 2.35..2.36
        prints the unmoved line and 2.27..2.28 the line of builds listed
        already (24.3b-2a, final review)."""
        def T(source, n, chars, via, why=None, cm=('TEST', 'TEST')):
            return ck.Translit(source, source + '.UTF-8', cm, n, set(chars),
                               via, why)
        a = T('aa_XX', 1, {0x2BB}, ['aa_XX'])
        b = T('bb_XX', 2, {0x7, 0x110005, 0x2BC}, ['bb_XX', 'tr_x'])
        u1 = T('cc_XX', 0, (), [], 'reason one')
        u2 = T('dd_XX', 0, (), [], 'reason two')
        s1, s2 = T('ee_XX', 1, {0x41}, ['ee_XX']), T('ff_XX', 0, (), [], 'r')
        # Longer than a line, so that textwrap cuts it at a hyphen.
        long = ('glibc-2.34-275.el9_8-with-a-very-long-build-name-that-'
                'does-not-fit-on-one-line')
        listed = [
            {'entry': 'aa_XX.UTF-8', 'source': 'aa_XX', 'old': 'TEST',
             'new': 'TEST', 'count': 1, 'codepoints': [0x2BB],
             'via': ['aa_XX']},
            {'entry': 'bb_XX.UTF-8', 'source': 'bb_XX', 'old': 'TEST',
             'new': 'TEST', 'count': 2, 'codepoints': [0x7, 0x2BC, 0x110005],
             'via': ['bb_XX', 'tr_x']}]
        unsettled = [
            {'entry': x + '.UTF-8', 'source': x, 'old': 'TEST', 'new': 'TEST',
             'why': w} for x, w in (('cc_XX', 'reason one'),
                                    ('dd_XX', 'reason two'))]
        base = {'state': 'compared', 'listed': [], 'unsettled': [],
                'skipped': []}
        S1 = {'entry': 'ee_XX.UTF-8', 'source': 'ee_XX', 'old': 'TEST',
              'new': 'TEST', 'state': 'built differently', 'count': 1}
        S2 = {'entry': 'ff_XX.UTF-8', 'source': 'ff_XX', 'old': 'TEST',
              'new': 'TEST', 'state': 'not compared', 'why': 'r'}
        cases = [
            (ck.TranslitReport(5, 2, 0, [a, b, u1, u2], 6), [s1, s2], long,
             dict(base, line='elements', elements=5, builds=2, changed=6,
                  listed=listed, unsettled=unsettled, skipped=[S1, S2]),
             'changed', 7),
            (ck.TranslitReport(1, 1, 0, [a], 1), [s1], 't2',
             dict(base, line='elements', elements=1, builds=1, changed=1,
                  listed=listed[:1], skipped=[S1]), 'elements', 2),
            (ck.TranslitReport(3, 1, 0, [], 0), [], 't2',
             dict(base, line='elements', elements=3, builds=1, changed=0),
             'builds', 2),
            (ck.TranslitReport(0, 0, 1, [], 0), [s1], 't2',
             dict(base, line='unmoved', unmoved=1, skipped=[S1]), 'unmoved',
             2),
            (ck.TranslitReport(0, 0, 2, [u1], 0), [], 't2',
             dict(base, line='unmoved', unmoved=2, unsettled=unsettled[:1]),
             'unmoved', 1),
            (ck.TranslitReport(0, 0, 0, [], 0), [], 't2',
             dict(base, line='none'), None, None),
            (ck.TranslitReport(0, 0, 0, [], 0), [s2], 't2',
             dict(base, line='listed already', skipped=[S2]), 'skipped',
             [S1, S2]),
            (ck.TranslitReport(0, 0, 0, [], 0), [s1, s2], 't2',
             dict(base, line='listed already', skipped=[S1, S2]),
             'skipped', [S1]),
            (ck.TranslitReport(0, 0, 0, [u1, u2], 0), [s1, s2], 't2',
             dict(base, line='no line', unsettled=unsettled,
                  skipped=[S1, S2]), 'skipped', [S2]),
            (ck.TranslitReport(0, 0, 0, [u1], 0), [], 't2',
             dict(base, line='no line', unsettled=unsettled[:1]), None,
             None),
            (None, [], 't2', {'state': 'no change'}, None, None),
        ]
        # The sentences each case keeps as it prints them: its line where
        # it prints one, the heading over its list, the line on those
        # listed already where its line leaves them to it.
        parts = [['line', 'listed', 'more'], ['line', 'listed', 'more'],
                 ['line'], ['line', 'more'], ['line'], ['line'], ['line'],
                 ['line'], ['more'], [], ['line']]
        self.assertEqual(len(parts), len(cases))

        def bare(rec):
            return {k: ([{j: w for j, w in x.items() if j != 'text'}
                         for x in v] if k == 'listed' else v)
                    for k, v in rec.items() if k != 'text'}
        # The message of each field's check (translit_held's no()).
        WHY = {'changed': 'printed changed ', 'elements': 'printed elements ',
               'builds': 'printed builds ', 'unmoved': 'printed unmoved ',
               'skipped': 'printed (skipped |"more locale builds)'}
        for (tr, skipped, new, want, field, other), said in zip(cases, parts):
            with self.subTest(want=want):
                out = self.lines(tr, skipped=skipped, new=new)
                self.assertEqual(bare(self.rec), want)
                self.assertEqual(sorted(self.rec['text']), said)
                if field:
                    # The record the run wrote, one field changed: refused
                    # for that field, its sentences being right.
                    bad = dict(self.rec, **{field: other})
                    with self.assertRaisesRegex(AssertionError, WHY[field]):
                        _harness.translit_held(out, bad, 'x', ('t1', new),
                                               'tags')
        # The line the record names another than the one printed, its
        # sentences and counts the run's: elements read as a line with no
        # counts, unmoved as the line on those listed already (backlog
        # 16.427).
        for case, line in ((cases[2], 'none'), (cases[3], 'listed already')):
            with self.subTest(line=line):
                out = self.lines(case[0], skipped=case[1], new=case[2])
                with self.assertRaisesRegex(AssertionError,
                                            'printed the line '):
                    _harness.translit_held(out, dict(self.rec, line=line),
                                           'x', ('t1', case[2]), 'tags')
        # A list changed in one field of one build, and the sides.
        out = self.lines(cases[0][0], skipped=cases[0][1], new=long)
        self.assertEqual([x['text'] for x in self.rec['listed']], [
            'aa_XX.UTF-8 (TEST): 1 element, defined in aa_XX',
            'bb_XX.UTF-8 (TEST): 2 elements, defined in bb_XX, tr_x'])
        # A sentence kept otherwise than printed: the line cut short, the
        # heading of another list, the line on those listed already left
        # out, a row's line another row's, a row of the `!!` with one.
        rec, said = self.rec, self.rec['text']
        rows = [dict(x) for x in rec['listed']]
        rows[1]['text'] = rows[0]['text']
        for bad in (dict(rec, text=dict(said, line=said['line'][:-1])),
                    dict(rec, text=dict(said, listed=said['listed'].replace(
                        '(2)', '(1)'))),
                    dict(rec, text={k: v for k, v in said.items()
                                    if k != 'more'}),
                    dict(rec, listed=rows),
                    dict(rec, unsettled=[dict(rec['unsettled'][0], text='x'),
                                         rec['unsettled'][1]])):
            with self.subTest(bad=bad['text']):
                with self.assertRaises(AssertionError):
                    _harness.translit_held(out, bad, 'x', ('t1', long),
                                           'tags')
        for k, v in (('count', 3), ('codepoints', [0x2BB, 0x2BC]),
                     ('via', ['aa_XX', 'x']), ('entry', 'zz.UTF-8'),
                     ('new', 'UTF-8')):
            with self.subTest(k=k):
                bad = dict(self.rec, listed=[
                    dict(self.rec['listed'][0], **{k: v}),
                    self.rec['listed'][1]])
                with self.assertRaisesRegex(AssertionError,
                                            'printed the builds it lists'):
                    _harness.translit_held(out, bad, 'x', ('t1', long),
                                           'tags')
        with self.assertRaisesRegex(AssertionError, 'printed the new side'):
            _harness.translit_held(out, self.rec, 'x', ('t1', 't3'), 'tags')
        self.assertIn('with-a-\nvery', self.lines(cases[0][0],
                                                   skipped=cases[0][1],
                                                   new=long))
        out = self.lines(cases[3][0], skipped=cases[3][1])
        for word in ('builds', None):
            with self.assertRaisesRegex(AssertionError,
                                        'printed the sides as'):
                _harness.translit_held(out, self.rec, 'x',
                                       machines=word is None, word=word)
        # Text printed where the record says only builds it could not
        # compare, whose `!!` is all it prints.
        out = self.lines(cases[5][0])
        with self.assertRaisesRegex(AssertionError,
                                    'printed its transliteration lines'):
            _harness.translit_held(out, dict(cases[9][3], text={}), 'x')
        out = self.lines(None)
        for word in ('builds', None):
            with self.assertRaisesRegex(AssertionError,
                                        'printed the sides as'):
                _harness.translit_held(out, self.rec, 'x',
                                       machines=word is None, word=word)
        # Where no build was compared, nothing is printed, and a record
        # that says otherwise is refused.
        self.assertEqual(self.lines(None, builds=0), '')
        self.assertEqual(self.rec['state'], 'not run')
        with self.assertRaisesRegex(AssertionError,
                                    'printed none of its transliteration'):
            _harness.translit_held('', want, 'x')

    def test_each_line(self):
        self.assertIn('24 collating elements of 3 locale builds depend on a '
                      'transliteration; none is built differently at t2.',
                      flat(self.lines(ck.TranslitReport(24, 3, 0, []))))
        self.assertIn('no character set and no locale file\'s LC_CTYPE '
                      'changed', flat(self.lines(None)))
        found = ck.Translit('uz_XX', 'uz_XX', ('TEST', 'TEST'), 4, {0x2BB},
                            ['uz_XX'], None)
        out = self.lines(ck.TranslitReport(4, 1, 0, [found]))
        self.assertIn('4 are built differently at t2.', flat(out))
        self.assertIn('  uz_XX (TEST): 4 elements, defined in uz_XX', out)
        self.assertIn('ʻ (U+02BB)', out)
        why = ck.Translit('fi_XX', 'fi_XX', ('TEST', 'TEST'), 0, set(), [],
                          'a reason')
        out = self.lines(ck.TranslitReport(0, 0, 0, [why]))
        self.assertTrue(any(b.startswith('!! 1 locale build(s) could not be '
                                         'compared for the collating '
                                         'elements') and 'fi_XX (TEST): a '
                            'reason' in b for b in _bang_blocks(out)), out)
        self.assertEqual(self.lines(None, builds=0), '')
        self.assertEqual(self.rec, {
            'state': 'not run',
            'why': 'No locale build is in SUPPORTED at both tags with its '
                   'source file at both, so none was compared.'})


def _cm_file(root, entry, text):
    """A charmap file as a machine installs it: plain, .gz or .bz2."""
    data = text.encode('utf-8')
    if entry.endswith('.gz'):
        data = gzip.compress(data, mtime=0)
    elif entry.endswith('.bz2'):
        data = bz2.compress(data)
    with open(os.path.join(root, entry), 'wb') as fh:
        fh.write(data)


def _named(code_set_name, *body):
    return charmap(*(body or ('<U0041> /x41',)),
                   prolog=(f'<code_set_name> {code_set_name}',) + _PROLOG[1:])


class MachineCharmapsDir(unittest.TestCase):
    """A machine's /usr/share/i18n/charmaps/ as node_charmaps reads it: one
    file per charmap, and the codeset glibc stores for each, or the folder
    is refused whole (the table of codesets has to hold every file)."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='pg-glibc-cmdir-')
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def cms(self, files):
        for entry, text in files.items():
            _cm_file(self.root, entry, text)
        return nc.CharmapsDir(self.root)

    def test_plain_gzip_and_bzip2_are_read_uncompressed(self):
        text = _named('A')
        c = self.cms({'A': text, 'B.gz': text, 'C.bz2': text})
        self.assertEqual(sorted(c.files), ['A', 'B', 'C'])
        for name in 'ABC':
            self.assertEqual(c.raw(name), text.encode())
        # git's id of the uncompressed bytes, whatever the file's form.
        self.assertEqual({c.oid(n) for n in 'ABC'}, {c.oid('A')})
        self.assertEqual(c.text('B'), text)
        self.assertIsNone(c.text('missing'))

    def test_what_is_not_one_charmap_file_is_refused(self):
        os.mkdir(os.path.join(self.root, 'sub'))
        with self.assertRaisesRegex(nc.Unusable, 'sub is not a file'):
            nc.CharmapsDir(self.root)
        os.rmdir(os.path.join(self.root, 'sub'))
        _cm_file(self.root, 'X', _named('X'))
        os.symlink('X', os.path.join(self.root, 'Y'))
        with self.assertRaisesRegex(nc.Unusable, 'Y is not a file'):
            nc.CharmapsDir(self.root)
        os.remove(os.path.join(self.root, 'Y'))
        _cm_file(self.root, 'X.gz', _named('X'))
        with self.assertRaisesRegex(nc.Unusable, 'X and X.gz are one charmap'):
            nc.CharmapsDir(self.root)
        os.remove(os.path.join(self.root, 'X.gz'))
        _cm_file(self.root, 'a b', _named('X'))
        with self.assertRaisesRegex(nc.Unusable, 'not a charmap name'):
            nc.CharmapsDir(self.root)

    def test_an_empty_or_missing_folder_is_refused(self):
        with self.assertRaisesRegex(nc.Unusable, 'holds no charmap'):
            nc.CharmapsDir(self.root)
        with self.assertRaisesRegex(nc.Unusable, 'cannot be listed'):
            nc.CharmapsDir(os.path.join(self.root, 'none'))

    def test_a_file_that_does_not_uncompress_is_refused(self):
        with open(os.path.join(self.root, 'Z.gz'), 'wb') as fh:
            fh.write(b'not gzip at all')
        c = nc.CharmapsDir(self.root)
        with self.assertRaisesRegex(nc.Unusable, 'cannot be uncompressed'):
            c.raw('Z')
        with self.assertRaisesRegex(nc.Unusable, 'cannot be uncompressed'):
            c.codesets()

    def test_the_codeset_glibc_stores_for_each_file(self):
        """A prolog read whole gives its <code_set_name>, or the file's own
        name when it has none (charmap.c:200-203@2.28). One read loosely --
        an invalid definition glibc skips, no CHARMAP line -- could give any
        name a <code_set_name> line spells, or the file's."""
        c = self.cms({
            'UTF-8.gz': _named('UTF-8'),
            'NONAME': charmap('<U0041> /x41', prolog=_PROLOG[1:]),
            'ODD.gz': '<code_set_name> ODDNAME\n<comment> %\n'
                      + charmap('<U0041> /x41', prolog=_PROLOG[1:]),
            'NOLINE': '<U0041> /x41\n<code_set_name> LATE\n',
        })
        certain, loose = c.codesets()
        self.assertEqual(dict(certain), {'UTF-8': ['UTF-8'],
                                         'NONAME': ['NONAME']})
        # A superset (_loose_names): what glibc reads and the file's name
        # are in it.
        self.assertEqual(sorted(loose), ['NOLINE', 'ODD'])
        self.assertLessEqual({'ODDNAME', 'ODD'}, loose['ODD'])
        self.assertLessEqual({'LATE', 'NOLINE'}, loose['NOLINE'])
        self.assertNotIn('UTF-8', loose['ODD'] | loose['NOLINE'])

    def test_a_prolog_longer_than_the_first_read_is_read_whole(self):
        """Only the start of a .gz file is uncompressed when its CHARMAP
        line is there; a longer prolog is read whole, not cut."""
        # `#` is the comment character until <comment_char> changes it
        # (lr_create, linereader.c:79-80@2.39).
        long = '\n'.join(['# a comment line of some length'] * 2000)
        c = self.cms({'L.gz': long + '\n' + _named('LONGNAME')})
        self.assertEqual(dict(c.codesets()[0]), {'LONGNAME': ['L']})


class MachineBuilds(unittest.TestCase):
    """measured_builds: the builds of a machine, one per source and
    charmap, traced from each name `locale -a` listed by the codeset
    measured under it; a name it cannot trace is named, never dropped."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='pg-glibc-builds-')
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.cmroot = os.path.join(self.root, 'cm')
        os.mkdir(self.cmroot)

    def cms(self, files):
        for entry, text in files.items():
            _cm_file(self.cmroot, entry, text)
        return nc.CharmapsDir(self.cmroot)

    @staticmethod
    def built(path, c, aliases, tag_ids=None):
        """measured_builds with every charmap its tag's own, unless
        `tag_ids` says otherwise."""
        if tag_ids is None:
            tag_ids = {n: c.oid(n) for n in c.files}
        return nc.measured_builds(path, 'b-1', c, aliases, 't', tag_ids)

    def measurement(self, locales, build='b-1', raw=None):
        path = os.path.join(self.root, 'm.json')
        with open(path, 'w', encoding='ascii') as fh:
            fh.write(raw if raw is not None else json.dumps(
                {'glibc_build': build,
                 'locales': {n: ({'codeset': c} if c else {})
                             for n, c in locales.items()}}))
        return path

    def test_names_become_one_build_per_source_and_charmap(self):
        c = self.cms({'UTF-8.gz': _named('UTF-8'),
                      'ISO-8859-1.gz': _named('ISO-8859-1')})
        m = self.built(self.measurement({
            'de_DE': 'ISO-8859-1', 'de_DE.iso88591': 'ISO-8859-1',
            'deutsch': 'ISO-8859-1', 'de_DE.utf8': 'UTF-8',
            'C': 'ANSI_X3.4-1968', 'POSIX': 'ANSI_X3.4-1968'}), c, {'deutsch': 'de_DE.ISO-8859-1'})
        self.assertEqual(m.builds, [ck.Build('de_DE', 'de_DE', 'ISO-8859-1'),
                                    ck.Build('de_DE.utf8', 'de_DE', 'UTF-8')])
        self.assertEqual((m.unmapped, m.names), ([], 6))

    def test_a_build_is_named_after_its_own_locale_not_an_alias(self):
        """With no name spelled as its source alone, the shortest of those
        spelled after it, not a shorter alias (french)."""
        c = self.cms({'ISO-8859-1': _named('ISO-8859-1')})
        m = self.built(self.measurement({
            'fr_FR.iso88591': 'ISO-8859-1', 'french': 'ISO-8859-1'}), c, {'french': 'fr_FR.ISO-8859-1'})
        self.assertEqual(m.builds,
                         [ck.Build('fr_FR.iso88591', 'fr_FR', 'ISO-8859-1')])

    def test_an_alias_is_traced_to_the_locale_it_names(self):
        """bokmal is nb_NO.ISO-8859-1 in intl/locale.alias; locale_source
        alone would make it a source named bokmal."""
        c = self.cms({'ISO-8859-1': _named('ISO-8859-1')})
        m = self.built(self.measurement({'bokmal': 'ISO-8859-1'}), c,
                       {'bokmal': 'nb_NO.ISO-8859-1'})
        self.assertEqual(m.builds, [ck.Build('bokmal', 'nb_NO', 'ISO-8859-1')])

    def test_a_name_traced_to_no_single_charmap_is_named(self):
        c = self.cms({'A': _named('X'), 'B': _named('X'), 'Z': _named('Z'),
                      'ODD': '<code_set_name> Y\n<comment> %\n'
                             + charmap('<U0041> /x41', prolog=_PROLOG[1:])})
        m = self.built(self.measurement({
            'n1': None, 'n2': 'Q', 'n3': 'X', 'n4': 'Y', 'n5': 'ODD',
            'n6': 'Z'}), c, {})
        self.assertEqual(m.unmapped, [
            ('n1', 'its encoding was not measured'),
            ('n2', 'no charmap on the machine declares its encoding Q'),
            ('n3', 'its encoding X is declared by A, B'),
            ('n4', 'its encoding Y is declared by ODD'),
            ('n5', 'its encoding ODD is declared by ODD')])
        self.assertEqual(m.builds, [ck.Build('n6', 'n6', 'Z')])

    def test_a_loose_name_is_read_as_glibc_reads_it(self):
        """A second charmap glibc reads as declaring FOO-BAR, spelled so
        that only glibc's reader makes FOO-BAR of it: an escape inside the
        word or the keyword, a word joined across lines, a stop character
        after it, the argument on the next line, a CHARMAP line swallowed by
        the line above it. With that file its tag's own, the build is not
        mapped while that file could have built it (false-negative-reviewer,
        round 2 of PR D)."""
        head = '<comment_char> %\n<escape_char> /\n'
        body = 'CHARMAP\n<U0041> /x41\nEND CHARMAP\n'
        for spelling in ('<code_set_name> FOO/-BAR\n',
                         '<code_set_name> FOO-/\nBAR\n',
                         '<code_set_name> FOO-BAR,X\n',
                         '<code_set_name> FOO-BAR;X\n',
                         '<code_set_n/ame> FOO-BAR\n',
                         '</code_set_name> FOO-BAR\n',
                         '<code_set_name> /\nFOO-BAR\n',
                         '<code_set_name> "FOO-BAR"\n',
                         '<mb_cur_max> 1 /\nCHARMAP\n'
                         '<code_set_name> FOO-BAR\n'):
            with self.subTest(spelling=spelling):
                root = tempfile.mkdtemp(prefix='pg-glibc-loose-')
                self.addCleanup(shutil.rmtree, root, ignore_errors=True)
                _cm_file(root, 'AAA', _named('FOO-BAR'))
                _cm_file(root, 'LLL.gz', head + spelling + body)
                c = nc.CharmapsDir(root)
                self.assertIn('LLL', c.codesets()[1])
                m = self.built(self.measurement({'x': 'FOO-BAR'}), c, {})
                self.assertEqual(m.unmapped, [
                    ('x', 'its encoding FOO-BAR is declared by AAA, LLL')])

    def test_a_charmap_of_the_tag_the_machine_lacks_stops_the_check(self):
        """With IBM1133 gone, a build made with it would be traced to
        IBM1162, which declares the same codeset (round 4 of PR D)."""
        c = self.cms({'IBM1162': _named('IBM1133')})
        with self.assertRaisesRegex(
                nc.Unusable, "The machine lacks 1 of t's charmaps "
                             r"\(IBM1133\)"):
            self.built(self.measurement({'lo_LA.ibm1133': 'IBM1133'}), c, {},
                       {'IBM1133': 'id1', 'IBM1162': c.oid('IBM1162')})

    def test_a_charmap_that_names_a_keyword_is_held_to_its_tag(self):
        """`<code_set_name> END`: glibc stores the file's name, not END.
        Read as loose, a file that is not the tag's stops the check."""
        c = self.cms({'SAMI-WS2': _named('WIN-SAMI-2'),
                      'WIN-SAMI-2': _named('END')})
        self.assertIn('WIN-SAMI-2', c.codesets()[1])
        with self.assertRaisesRegex(nc.Unusable, 'WIN-SAMI-2 on the machine '
                                                 "is not t's"):
            self.built(self.measurement({'se_NO.winsami2': 'WIN-SAMI-2'}), c,
                       {}, {'SAMI-WS2': c.oid('SAMI-WS2')})

    def test_a_loose_charmap_not_the_tag_s_stops_the_check(self):
        """A loose charmap added or changed on the machine: what codeset
        glibc stores from it is not known (round 3 of PR D found forms no
        model of the reader here covers), so no build is traced."""
        loose = '<comment> %\n' + _named('FOO-BAR')
        for name, ids in (('added', lambda c: {'AAA': c.oid('AAA')}),
                          ('changed', lambda c: {'AAA': c.oid('AAA'),
                                                 'LLL': 'another blob'})):
            with self.subTest(name):
                root = tempfile.mkdtemp(prefix='pg-glibc-loose-')
                self.addCleanup(shutil.rmtree, root, ignore_errors=True)
                _cm_file(root, 'AAA', _named('X'))
                _cm_file(root, 'LLL.gz', loose)
                c = nc.CharmapsDir(root)
                with self.assertRaisesRegex(
                        nc.Unusable, "LLL.gz on the machine is not t's and "
                                     "could not be read whole"):
                    self.built(self.measurement({'x': 'X'}), c, {}, ids(c))

    def test_a_measurement_that_cannot_stand_for_the_machine_is_refused(self):
        c = self.cms({'A': _named('A')})
        for raw, why in (('not json', 'does not read'),
                         ('{"glibc_build": "b-1"}', 'lists no locale'),
                         ('{"glibc_build": "b-1", "locales": {"x": 1}}',
                          'lists no locale')):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(nc.Unusable, why):
                    self.built(self.measurement({}, raw=raw), c, {})
        with self.assertRaisesRegex(nc.Unusable, "taken on 'b-2', not on b-1"):
            self.built(self.measurement({'x': 'A'}, build='b-2'), c, {})



class ChecksWithoutTheUnbuiltSearch(unittest.TestCase):
    """compare(search_unbuilt=False), for machines: their builds are
    measured, and a locale a machine does not build is not there for
    PostgreSQL to use."""

    def test_point_5_runs_only_when_asked(self):
        old15 = _named('CS', '<U0041> /x41', '<U00E9> /xe9')
        new15 = _named('CS', '<U0041> /x41', '<U00E9> /xea')
        texts = {'en_XX': locale_text('<U00E9> IGNORE'),
                 'de_XX': locale_text('<U0041> IGNORE')}
        b = ck.supported_builds('SUPPORTED-LOCALES=\\\nde_XX/CS \\\n', 't')
        for unbuilt, expect in ((True, ['en_XX']), (False, [])):
            with self.subTest(search_unbuilt=unbuilt):
                old, new = sides(texts, texts, {'CS': old15}, {'CS': new15})
                r = ck.compare(old, new, b, b, set,
                               search_unbuilt=unbuilt)
                self.assertEqual([f.source for f in r.found], expect)


class ReadersShared(unittest.TestCase):
    """Two Sides given one ask_utf8 are read by one localedef; git is not
    asked."""

    def test_one_reader_is_not_asked_and_two_are(self):
        calls = []

        def ask():
            calls.append(1)
            return True
        a, b = (ck.Side(t, set(), {}, {}, {}) for t in ('a', 'b'))
        a.ask_utf8 = b.ask_utf8 = ask
        self.assertFalse(ck._readers_differ(a, b))
        self.assertEqual(calls, [])
        a, b = (ck.Side(t, set(), {}, {}, {}) for t in ('a', 'b'))
        a.ask_utf8, b.ask_utf8 = (lambda: True), (lambda: False)
        self.assertTrue(ck._readers_differ(a, b))


class ReadingCharsOnce(unittest.TestCase):
    """g.reading_chars_once: each text read once inside the block, and the
    reader put back on the way out, an exception included."""

    def test_a_text_is_read_once_and_the_reader_restored(self):
        real = g.reading_chars
        with mock.patch.object(g, '_glibc_chars',
                               wraps=g._glibc_chars) as spy:
            with g.reading_chars_once():
                text = locale_text('<U0041> IGNORE')
                self.assertEqual(g.reading_chars(text),
                                 g.reading_chars(text))
                self.assertEqual(spy.call_count, 1)
            self.assertIs(g.reading_chars, real)
            with self.assertRaises(KeyError):
                with g.reading_chars_once():
                    raise KeyError('x')
            self.assertIs(g.reading_chars, real)


class DecodedTexts(unittest.TestCase):

    def test_a_0xff_byte_is_recorded(self):
        self.assertIn(g.decoded(b'a\xffb'), g.TEXTS_WITH_0XFF)
        self.assertEqual(g.decoded(b'a\xc3\xa9'), 'a\u00e9')
        self.assertNotIn(g.decoded(b'plain text 13.7'), g.TEXTS_WITH_0XFF)


def _bang_blocks(out):
    blocks, cur = [], None
    for line in out.split('\n'):
        if line.startswith('!!'):
            cur = [line]
            blocks.append(cur)
        elif cur is not None and line.startswith('   '):
            cur.append(line)
        else:
            cur = None
    return [' '.join(x.strip() for x in b) for b in blocks]



class CharmapCheckSaysWhyItDidNotRun(unittest.TestCase):
    """check_charmaps gives DRAW the facts it found (node_charmaps.
    charmap_facts), the reason it said NOT RUN among them, on each route:
    the report's own, and no build in common; none when it ran; and what
    it settled of every source, those it left out because step 2 lists
    them already included (16.322), drawn from them (listed_sources), as
    step 11's cross prints it (9.4c, false-negative-reviewer: two of its
    three routes gave none). What it lists is {source: what the check
    settled of it}, an empty one on the routes where it did not run
    (17.2)."""

    def run_check(self, report):
        """(what the check lists, why it did not run, what it settled), of
        the facts check_charmaps gives DRAW, the report's printer given
        them as step 2's gives them (print_charmap_report)."""
        reads = mock.Mock()
        side = lambda tag: mock.Mock(tag=tag)
        given = []

        def draw(cm):
            given.append(cm)
            return nc.charmap_drawn(cm, f.STEP2_WORDS, 'o', 'n')
        with mock.patch.object(f.ck, 'compare', return_value=report), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertIsNone(f.check_charmaps(
                reads, None, side('o'), side('n'), {}, set(),
                builds=([], []), draw=draw))
        (cm,) = given
        return (ck.listed_sources(cm), cm.check['why'],
                ck.listed_sources(cm, skipped=True))

    def test_the_reports_own(self):
        P = ('UTF-8', 'UTF-8')
        report = ck.Report('a charmap is missing', 3, ['UTF-8'], [P],
                           {P: None}, [], [], [], [], None, [])
        self.assertEqual(self.run_check(report),
                         ({}, 'a charmap is missing', {}))

    def test_its_own_not_run_lists_an_empty_dict(self):
        """Its two NOT RUN before any comparison, SUPPORTED missing and a
        SUPPORTED it cannot read: nothing listed, as a dict like every
        other route's, with its reason."""
        side = lambda tag: mock.Mock(tag=tag)
        for sup, why in (
                ({'o': None, 'n': None},
                 f"{g.SUPPORTED} does not exist at o and n"),
                ({'o': 'text', 'n': None},
                 f"a line of {g.SUPPORTED} at o this tool does not read: "
                 "'text'")):
            with self.subTest(why=why), \
                    mock.patch.object(f, 'step2_warn') as said:
                given = []
                got = f.check_charmaps(
                    mock.Mock(), None, side('o'), side('n'), sup, set(),
                    draw=lambda cm: given.append(cm) or (
                        {'why': cm.check['why']}, {}))
                self.assertIsNone(got)
                self.assertEqual(
                    [(c.check['why'], ck.listed_sources(c),
                      ck.listed_sources(c, skipped=True)) for c in given],
                    [(why, {}, {})])
                self.assertEqual(said.call_count, 1)
                kind, stored, made = said.call_args[0]
                self.assertEqual((kind, stored, made()[0]),
                                 ('charmaps_not_run', {}, {'why': why}))

    def test_its_own_not_run_is_kept(self):
        """The same two NOT RUN give step 2's DRAW the check's facts once:
        not run, with the reason (filter_lc_collate_changes.charmap_check),
        which the run's database keeps under audit.sh; kept before the
        `!!` is printed, which says the reason as DRAW gives it back
        (not_run_kept), and a DRAW that cannot keep it stops step 2
        before the `!!`."""
        side = lambda tag: mock.Mock(tag=tag)
        for sup, why in (
                ({'o': None, 'n': None},
                 f"{g.SUPPORTED} does not exist at o and n"),
                ({'o': 'text', 'n': None},
                 f"a line of {g.SUPPORTED} at o this tool does not read: "
                 "'text'")):
            with self.subTest(why=why), \
                    mock.patch.object(f, 'step2_warn') as said:
                done = []
                said.side_effect = lambda kind, stored, made: done.append(
                    ('printed', made()[0]['why']))
                draw = mock.Mock(side_effect=lambda cm: done.append(
                    ('kept', cm)) or ({'why': 'drawn back'}, {}))
                got = f.check_charmaps(mock.Mock(), None, side('o'),
                                       side('n'), sup, set(), draw=draw)
                self.assertIsNone(got)
                self.assertEqual(done, [
                    ('kept', f.charmap_check('not run', why)),
                    ('printed', 'drawn back')])
                said.reset_mock()
                with self.assertRaises(SystemExit):
                    f.check_charmaps(mock.Mock(), None, side('o'),
                                     side('n'), sup, set(),
                                     draw=mock.Mock(side_effect=SystemExit(2)))
                said.assert_not_called()

    def test_its_own_not_run_is_written_as_data(self):
        """The same two NOT RUN, unpatched: printed and written with the
        reason (SUPPORTED missing is refused by step 2 before it gets
        here, so no run reaches it)."""
        side = lambda tag: mock.Mock(tag=tag)
        for sup, why in (
                ({'o': None, 'n': None},
                 f"{g.SUPPORTED} does not exist at o and n"),
                ({'o': 'text', 'n': None},
                 f"a line of {g.SUPPORTED} at o this tool does not read: "
                 "'text'")):
            with self.subTest(why=why):
                _, recs = _harness.held_warnings(
                    lambda: f.check_charmaps(mock.Mock(), None, side('o'),
                                             side('n'), sup, set()))
                self.assertEqual([(w['kind'], w['data']) for w in recs],
                                 [('charmaps_not_run', {'why': why})])

    def test_each_source_with_what_was_settled_of_it(self):
        """The report's own findings, through the facts the check keeps
        (collation_keys.listed_sources): a build the check could not
        settle is 'not compared', never 'changed' (16.147). What it left
        out because step 2 lists it already is in the third value only,
        which step 11's cross reads, never in what the check lists
        (16.322): C, whose rules
        name a character a charmap changed, as on RHEL 8 -> 9; dd_XX, not
        compared; and a transliteration of ee_XX."""
        P = ('UTF-8', 'UTF-8')
        report = ck.Report(None, 3, ['UTF-8'], [P], {P: None}, [
            ck.Found('aa_XX', 'aa_XX.UTF-8', P, {0x41}, ['aa_XX'], None),
            ck.Found('bb_XX', 'bb_XX.UTF-8', P, set(), [],
                     'bb_XX at t2 uses a `...` range')], [
            ck.Found('C', 'C.utf8', P, {0x42}, ['C'], None),
            ck.Found('dd_XX', 'dd_XX.UTF-8', P, set(), [],
                     'dd_XX at t2 uses a `...` range')], [], [],
            ck.TranslitReport(0, 0, 0, []), [
                ck.Translit('ee_XX', 'ee_XX.UTF-8', P, 1, {0x43}, [], None)])
        self.assertEqual(self.run_check(report),
                         ({'aa_XX': 'changed', 'bb_XX': 'not compared'},
                          None,
                          {'aa_XX': 'changed', 'bb_XX': 'not compared',
                           'C': 'changed', 'dd_XX': 'not compared',
                           'ee_XX': 'transliteration'}))

    def test_no_build_in_common(self):
        report = ck.Report(None, 0, [], [], {}, [], [], ['aa_XX.UTF-8'], [],
                           None, [])
        listed, why, settled = self.run_check(report)
        self.assertEqual((listed, why, settled), ({}, f.STEP2_WORDS
                         .none_compared.format(old='o', new='n'), {}))

    def test_it_ran(self):
        P = ('UTF-8', 'UTF-8')
        report = ck.Report(None, 3, ['UTF-8'], [P], {P: (1, 0, 0)}, [
            ck.Found('sv_SE', 'sv_SE.UTF-8', P, {0x41}, ['sv_SE'], None)],
            [], [], [], None, [])
        self.assertEqual(self.run_check(report),
                         ({'sv_SE': 'changed'}, None, {'sv_SE': 'changed'}))


class StepTwoKeepsWhichMachineCouldNotTrace(unittest.TestCase):
    """untraced_by_side: the names each machine could not trace to its
    charmap (machine_builds' unmapped), on the side of the machine that
    said so; none where machine_builds gave a reason; a machine of neither
    side refused."""

    def test_each_on_its_side(self):
        got = f.untraced_by_side(
            [('glibc-new', [('x', 'w')]), ('glibc-old', [('y', 'v'),
                                                         ('z', 'u')])],
            'glibc-old', 'glibc-new')
        self.assertEqual(got, ({'y': 'v', 'z': 'u'}, {'x': 'w'}))
        self.assertEqual(f.untraced_by_side(None, 'o', 'n'), ({}, {}))
        self.assertEqual(f.untraced_by_side([], 'o', 'n'), ({}, {}))
        with self.assertRaisesRegex(ValueError, 'neither o nor n'):
            f.untraced_by_side([('m', [('x', 'w')])], 'o', 'n')


class StepTwoSetsApartWhatItCouldNotCompare(unittest.TestCase):
    """not_compared_names: the names of step 2's list it could not compare,
    which the summary sets apart: what compare_rules did not compare, an
    entry not read, a file whose character set or transliterations the
    check could not settle, and the aliases built from that file, unless
    the alias differs itself (it names another file at one side and was
    compared: false-negative-reviewer, 17.2). A file the check settled, or
    found changed, is not one of them (16.147)."""

    def test_each_kind(self):
        aliases = ({'ca': 'cc.UTF-8', 'xa': 'cc.ISO-8859-1',
                    'ea': 'ee.UTF-8'},
                   {'ca': 'cc.UTF-8', 'xa': 'zz.ISO-8859-1',
                    'ea': 'ee.UTF-8'})
        names = ['aa', 'bb', 'ca', 'cc', 'dd', 'ea', 'ee', 'ff', 'xa', 'zz']
        got = f.not_compared_names(
            names, listed=['aa'], unread={'bb': ['why']},
            keyed={'cc': 'not compared', 'dd': 'transliteration not compared',
                   'ee': 'changed', 'ff': 'transliteration'},
            differs=['xa', 'zz'], aliases=aliases)
        self.assertEqual(got, ['aa', 'bb', 'ca', 'cc', 'dd'])

    def test_each_file_set_apart_has_its_warning(self):
        """The summary says the reason for each name it sets apart, or for
        the locale it is an alias of, is in the warnings: a file the check
        could not settle comes from a Found or Translit with a reason, and
        the check prints each as a `!!` that names its build. From a real
        report through check_charmaps and its printer, unmocked
        (false-negative-reviewer, 17.2, round 2)."""
        P = ('UTF-8', 'UTF-8')
        report = ck.Report(
            None, 3, ['UTF-8'], [P], {P: (1, 0, 0)},
            [ck.Found('bb_XX', 'bb_XX.UTF-8', P, set(), [],
                      'bb_XX at t2 uses a `...` range'),
             ck.Found('cc_XX', 'cc_XX.UTF-8', P, {0x41}, ['cc_XX'], None)],
            [], [], [], ck.TranslitReport(0, 0, 0, [
                ck.Translit('tt_XX', 'tt_XX.UTF-8', P, 0, set(), [],
                            'a translit_ignore line')]), [])
        side = lambda tag: mock.Mock(tag=tag)
        out = io.StringIO()
        given = []

        def draw(cm):
            given.append(cm)
            return nc.charmap_drawn(cm, f.STEP2_WORDS, 't1', 't2')
        with mock.patch.object(f.ck, 'compare', return_value=report), \
                contextlib.redirect_stdout(out):
            f.check_charmaps(
                mock.Mock(), None, side('t1'), side('t2'), {}, set(),
                builds=([], []), draw=draw)
        (cm,) = given
        self.assertIsNone(cm.check['why'])
        keyed = ck.listed_sources(cm)
        aliases = ({'bb_alias': 'bb_XX.UTF-8'}, {'bb_alias': 'bb_XX.UTF-8'})
        names = sorted(set(keyed) | {'bb_alias'})
        apart = f.not_compared_names(names, [], {}, keyed, [], aliases)
        self.assertEqual(apart, ['bb_XX', 'bb_alias', 'tt_XX'])
        blocks, block = [], None
        for line in out.getvalue().split('\n'):
            if line.startswith('!! '):
                block = [line]
                blocks.append(block)
            elif block is not None and line.startswith('   '):
                block.append(line)
            else:
                block = None
        warned = ' '.join(' '.join(b) for b in blocks)
        for name in apart:
            source = g.locale_source(aliases[0].get(name, name))
            with self.subTest(name=name):
                self.assertRegex(warned, r'(?<![\w@.])%s\.UTF-8 \(UTF-8\): '
                                 % re.escape(source))
        # The file found changed is above, and named outside the warnings.
        self.assertNotIn('cc_XX', apart)
        self.assertNotIn('cc_XX', warned)


class CharmapCheckNamesWhatItSettled(unittest.TestCase):
    """collation_keys.listed_sources: each source the check lists, with
    what the check settled of it (16.147, 16.316). A charmap that changed
    a character its rules name, a collating element built differently out
    of a transliteration, and each of the two not compared, are four
    facts; a source with several gets the strongest, in that order."""

    P = ('UTF-8', 'UTF-8')

    def found(self, source, reason=None, entry=True):
        return ck.Found(source, f'{source}.UTF-8' if entry else None, self.P,
                        set() if reason else {0x41}, [], reason)

    def translit(self, source, reason=None):
        return ck.Translit(source, f'{source}.UTF-8', self.P,
                           0 if reason else 1, set() if reason else {0x2BB},
                           [] if reason else ['D'], reason)

    def report(self, found, translit):
        return ck.Report(None, 9, ['UTF-8'], [self.P], {}, found, [], [], [],
                         ck.TranslitReport(1, 1, 0, translit)
                         if translit is not None else None, [])

    def test_each_state_once(self):
        got = listed_of(self.report(
            [self.found('aa'), self.found('bb', 'a `...` range'),
             self.found('dd', entry=False)],
            [self.translit('tt'), self.translit('uu', 'a translit_ignore')]))
        self.assertEqual(got, {'aa': 'changed', 'bb': 'not compared',
                               'dd': 'changed', 'tt': 'transliteration',
                               'uu': 'transliteration not compared'})

    def test_the_strongest_of_several(self):
        got = listed_of(self.report(
            [self.found('p1', 'why'), self.found('p2'),
             self.found('p2', 'why'), self.found('p3', 'why'),
             self.found('p4', 'why')],
            [self.translit('p1'), self.translit('p2'),
             self.translit('p3', 'why'), self.translit('p5'),
             self.translit('p5', 'why')]))
        self.assertEqual(got, {'p1': 'transliteration', 'p2': 'changed',
                               'p3': 'not compared', 'p4': 'not compared',
                               'p5': 'transliteration'})

    def test_no_transliteration_report(self):
        self.assertEqual(listed_of(self.report(
            [self.found('aa', 'why')], None)), {'aa': 'not compared'})

    def test_no_check_is_refused(self):
        """No facts at all is refused, never read as a check that listed
        nothing."""
        for skipped in (False, True):
            with self.subTest(skipped=skipped):
                with self.assertRaisesRegex(ValueError,
                                            'no character set check'):
                    ck.listed_sources(None, skipped=skipped)


class StepTwoRulesByMeasuredName(unittest.TestCase):
    """rules_by_name: step 2's rules for every locale name measured on
    either machine, the answer audit.sh sets beside step 11's verdict.
    Each name goes to the name compare_rules answered for; C and POSIX are
    glibc's built-in locale, never the files C and POSIX; an entry that was
    not read is not compared whatever compare_rules says; a name no file
    builds says so; the character set check is carried per name."""

    R = glibc_tree.Rules

    def got(self):
        return {'C': self.R(glibc_tree.DIFFERS, None, (), False),
                'POSIX': self.R(glibc_tree.SAME, None, None, False),
                'sv_SE': self.R(glibc_tree.DIFFERS, None, (), False),
                'swedish': self.R(glibc_tree.DIFFERS, None, (), False),
                'ko_KR': self.R(glibc_tree.SAME, None, None, False),
                'de_IT': self.R(glibc_tree.SAME, None, None, False),
                'aa_ER@saaho': self.R(glibc_tree.NOT_COMPARED,
                                      'no file aa_ER@saaho on the new side',
                                      None, False)}

    def answer(self, old, new, unread=None, keyed=None, untraced=()):
        aliases = ({'swedish': 'sv_SE.ISO-8859-1'},
                   {'swedish': 'sv_SE.ISO-8859-1'})
        return f.rules_by_name((sorted(old), sorted(new)), aliases,
                               self.got(), unread or {}, keyed or {},
                               set(untraced))

    def test_each_name_to_the_name_compare_rules_answered_for(self):
        got = self.answer(['sv_SE.iso88591', 'swedish', 'ko_KR.utf8',
                           'C.utf8', 'aa_ER.utf8@saaho'],
                          ['sv_SE.utf8', 'ko_KR.euckr'])
        self.assertEqual(got, {
            'C.utf8': ['C', 'differs', '', '-', 'C'],
            'aa_ER.utf8@saaho': ['aa_ER@saaho', 'not compared',
                                 'no file aa_ER@saaho on the new side', '-',
                                 'aa_ER@saaho'],
            'ko_KR.euckr': ['ko_KR', 'same', '', '-', 'ko_KR'],
            'ko_KR.utf8': ['ko_KR', 'same', '', '-', 'ko_KR'],
            'sv_SE.iso88591': ['sv_SE', 'differs', '', '-', 'sv_SE'],
            'sv_SE.utf8': ['sv_SE', 'differs', '', '-', 'sv_SE'],
            'swedish': ['swedish', 'differs', '', '-', 'sv_SE']})

    def test_c_and_posix_are_built_into_glibc(self):
        """The file C is C.UTF-8's, and differs here: the built-in C must
        not take its answer."""
        got = self.answer(['C', 'POSIX'], ['C'])
        for name in ('C', 'POSIX'):
            self.assertEqual(got[name], [None, 'built in',
                                         'built into glibc, no locale file',
                                         '-', None])

    def test_a_name_no_file_builds(self):
        got = self.answer(['mine.utf8'], ['ko_KR'])
        self.assertEqual(got['mine.utf8'], ['mine', 'not compared',
                                            'no locale file of that name',
                                            '-', 'mine'])

    def test_an_entry_not_read_is_not_compared(self):
        got = self.answer(['de_IT.utf8'], ['de_IT'],
                          unread={'de_IT': ['symlink on the new machine']})
        for name in ('de_IT.utf8', 'de_IT'):
            self.assertEqual(got[name], [
                'de_IT', 'not compared', "not read among the machines' "
                'locale sources: symlink on the new machine', '-', 'de_IT'])

    def test_the_character_set_check_per_name(self):
        got = self.answer(['ko_KR.utf8', 'sv_SE.utf8', 'swedish'], ['C'],
                          keyed={'ko_KR': 'changed'},
                          untraced=['swedish'])
        self.assertEqual(got['ko_KR.utf8'][3], 'changed')
        self.assertEqual(got['sv_SE.utf8'][3], '-')
        self.assertEqual(got['swedish'][3], 'not compared')

    def test_each_name_carries_what_the_check_settled(self):
        """Not 'changed' for every source the check lists: one it could not
        settle is not compared, and a transliteration is not a charmap
        (16.147, 16.316)."""
        for state in ('changed', 'not compared', 'transliteration',
                      'transliteration not compared'):
            with self.subTest(state=state):
                got = self.answer(['ko_KR.utf8', 'swedish'], ['C'],
                                  keyed={'ko_KR': state, 'sv_SE': state})
                self.assertEqual(got['ko_KR.utf8'][3], state)
                # swedish is built from sv_SE, which the check names.
                self.assertEqual(got['swedish'][3], state)

    def test_an_alias_carries_its_files_charmap(self):
        """swedish is a key of compare_rules (an alias) and is built from
        sv_SE: the character set check, which lists files, lists it through
        sv_SE, as step 2's list does (false-negative-reviewer, 9.4c)."""
        got = self.answer(['swedish', 'sv_SE.utf8'], ['C'],
                          keyed={'sv_SE': 'changed'})
        self.assertEqual(got['swedish'], ['swedish', 'differs', '',
                                          'changed', 'sv_SE'])
        self.assertEqual(got['sv_SE.utf8'][3], 'changed')

    def test_a_state_it_does_not_know_is_refused(self):
        bad = self.got()
        bad['ko_KR'] = self.R('similar', None, None, False)
        with self.assertRaises(SystemExit), \
                mock.patch('sys.stderr', new_callable=io.StringIO) as err:
            f.rules_by_name((['ko_KR.utf8'], ['C']), ({}, {}), bad, {}, {},
                            set())
        self.assertIn("compare_rules answered 'similar' for ko_KR",
                      flat(err.getvalue()))


class ADeletedStepIsNamedInEverySpelling(unittest.TestCase):
    """_harness.DELETED_STEP, which the runs and the examples are held to,
    finds a deleted step in every spelling the deleted texts used, step 1
    among them since step 9.5, and leaves alone what names no deleted
    step: step 11, a step of the plan."""

    def test_the_spellings(self):
        for text, found in (
                ('as step 1 says', ['step 1']),
                ('Steps 1 and 2 read only what the tags hold', ['Steps 1']),
                ('(step 1).', ['step 1']),
                ('steps 1, 2 and 11', ['steps 1']),
                ('Steps 1 to 5', ['Steps 1 to 5']),
                ('step 4', ['step 4']),
                ('run scripts/audit-locale-diff.sh first',
                 ['audit-locale-diff']),
                ('Full list in /tmp/x/changed_locales.txt',
                 ['changed_locales.']),
                ('Full report: step 11 above.', []),
                ('step 9.3 deleted it', []),
                ('step 2 reads the tags', [])):
            with self.subTest(text=text):
                self.assertEqual(_harness.deleted_steps_named(text), found)


if __name__ == '__main__':
    unittest.main()
