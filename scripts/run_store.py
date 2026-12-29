#!/usr/bin/env python3
"""The run's facts, run.<pair>.sqlite in the output folder: made by
audit.sh before step 0, its tables, no run and 'not ended' (create), in a
folder audit.sh makes for it under TMPDIR, where step 0 writes what it read
of each side (glibc_locale_data's `machines`) and latest-elN what it
resolved of each N (glibc_locale_data's `latest`), and moved into the
output folder under the pair's name once the pair is named, with what
audit.sh alone knows of the run written first (place), or as
run.stopped.<the sides as typed>.sqlite when the run stops before that
(stopped); then the commit made for each build, what 'What was compared'
says but each machine's measurement, each side's class, step 1's `!!` and the
order check's words, written
by the sides (glibc_locale_data.compared_sides), then step 2's aliases,
rules, names not traced, character set check and `!!`, written by step 2
(filter_lc_collate_changes), and step 11's verdicts, machines, groups of
what changed, checks, what its SQL files test, the encoding of its output,
`!!` and what two of them give in part, whole, written before the sides by
step 11 (locale_order.compare), from which its report, its summary, its
characters file and its SQL files are printed; and last how the run ended,
written by audit.sh (ended, stopped); read by step 0, latest-elN, the
sides, audit.sh, the steps after them and report_data.py, which draws
everything else from them. This file holds the schema and the only code
that writes or reads it.

Its tables. `outcome`, one row from the moment the database is made: when
the run began, and how it ended (the comment above OUTCOMES).

`run`, one row:
  old, new           each side as the run reads it (a tag, a commit, or a
                     build: without its architecture, and resolved when
                     typed as latest-elN)
  machine_old,       each machine's file exactly as given (its bytes),
  machine_new        both or neither; NULL without the machines' files
  out_dir            the output folder as given (its bytes)
  old_asked,         each side as typed, only when one was latest-elN;
  new_asked          both or neither
  old_class,         each side's class, the order check's third and
  new_class          fourth words: written by the sides once they are
                     read, before step 1's first `!!`
                     (glibc_locale_data.write_side_classes), both or
                     neither; NULL until then
  ord,               the order check's first two words, written by the
  nothing_compared   sides last (glibc_locale_data.write_order_words), with
                     the classes already written, if they were; NULL until
                     then, so that a run cut before them is told apart from
                     one that got there; never without the classes

`build`, a row for each build the run reads (a side named as `rpm -q
glibc` names it, without the architecture), written once the sides are
read (compared_sides), which the steps after them read instead of making
it again:
  name               the build
  commit_id          the commit the sides made for it (40 or 64 hex)

Six tables of what 'What was compared' says, each value once, written by
the sides before they print it; a side's name, a build's commit, tag and
version and the tarball's line are drawn from the two tables above, and each
machine's `rpm -q glibc` word and its measurement's sha256 from `step11`
(glibc_locale_data.compared_record), never written:
  tag                each tag the sides read, by position: its commit's
                     12 hex, verify_tag's status and detail
  machine            each machine's build (one row where both run one): the
                     locale sources counted, the charmaps counted or why
                     there are none
  rebuilt            each rebuilt build: the patches applied of the SRPM's
  rebuilt_file       each file fetched for it: package, URL, sha256 and
                     whether metadata lists it (only the SRPM may not be)
  rebuilt_line       each line build_sources verified for it, in order
  tag_version        the glibc version of each side that is a tag or a
                     commit, NULL where its version.h holds none

`step0`, a row for each side when the machines' files are given, written
by step 0 (glibc_locale_data's `machines`) before the run's row: the side
as given, the build its machine's file names, and why that build cannot
be read (NULL when it can); its note and its `!!` are drawn from them
(glibc_locale_data.step0_draw), never written.

`latest`, a row for each N a side was typed as latest-elN, written by
glibc_locale_data's `latest` before the run's row: the folder of the
mirror whose metadata it read and that metadata's date as the metadata
gives it (NULL when it gives none); the name typed and the build it
resolved to are the run's (old_asked/new_asked, old/new). Its line is
drawn from these rows and the two sides as typed and as resolved
(glibc_locale_data.latest_draw), never written.

`warning`, a row for each `!!` step 1 (compared_sides), step 2
(filter_lc_collate_changes) and step 11 (locale_order.compare; but those of
report_data.ORDER_KINDS) print, step 1's and step 2's written as each prints
it, step 11's with its verdicts before it prints its report: its step, its
position among that step's, its kind and, as a JSON object, what of its data no
other table holds; the rest of its data is drawn
(glibc_locale_data.step1_items, filter_lc_collate_changes.step2_items,
report_data.step11_warnings), never written, and so is its text; where a
character of step 11's is shown beside its code point, as the output it was
printed to could show it (step11_output).

`rule`, a row for each name step 2's comparison answered for
(glibc_tree.compare_rules) but an alias both sides give for one file both
hold, whose answer is that file's (_of_one_file): its answer (the same,
differs with the characters the lines that count name or every rule, or not
compared with why, but for a file only one side has, whose name and side say
it), which trees hold a file of that name, the file git found it renamed
to and the names the new side builds a file only it holds under; and
`rules_notes`, one row, which says step 2 got to the end of its rules: the
names of its list no SUPPORTED lists; where it compared, the last of step 2's
rows, where it compared nothing, which the run's row says, the first. `rules`
gives every answer back. What step 2 prints of its rules, its characters
file, its Removed list and report_data's three parts of them are drawn from
these two, `alias`, the run's row, the machines' rows and step 1's `!!` of the
entries not read (filter_lc_collate_changes.rules_from_db), never written.

`charmap_check`, `charmap_pair`, `charmap_build` and
`charmap_unsearched`, step 2's character set check and its
transliterations, written where step 2 got to the check, where it
compared nothing too (the comment above CHARMAP_STATES). What step 2
prints of them and report_data's two parts of them are drawn from these
four, the run's row, the build table and the machines' rows
(filter_lc_collate_changes.charmaps_from_db), never written.

`alias`, each side's intl/locale.alias as step 2 read it, written where
it compared, before its rules; and `traced`, where both sides are
machines' files, a row for each machine with the names step 2 could not
trace to its charmap and why, {} where it traced them all (the comment
above NAMES_SCHEMA). The names measured on each machine are step 11's
(`verdict` and change_locale), never written again. Step 2's list, its
part not compared, and what it compared with its rules for each measured
name are drawn from these two, step 11's verdicts, step 2's rules and
notes, its
character set check, the run's row, the machines' rows and step 1's `!!`
of the entries not read (filter_lc_collate_changes.listed_from_db and
by_name_from_db), never written.

`step11`, a row for each machine, `verdict`, a row for each locale of either
machine but the changed ones, the groups of what changed (change_group,
change_locale, change_moved, change_finding), the locales measured in part and
the sequences not measured (in_part_locale, in_part_sequence), those not
compared by their sort tables and why (table_not_compared, table_reason), its
checks (check_part, check_line), whether it was asked for SQL files and what
they test that nothing else tells (sql_state, table_test, charmap_byte,
ctype_initcap), the encoding of its output (step11_output) and its `!!`
(rows of `warning`), written by step 11 (locale_order.compare) in one
transaction, before it writes any file; its report, its summary, its
characters file and its SQL files are printed from these rows: the machine's
glibc version and build and the measurement's sha256; each other locale's name
(its bytes) with step 11's verdict and what decided it
(locale_order.VERDICT_WORDS) and the old machine's encoding of it; each group
of what changed (locale_order.stored_groups), a row for each of its locales,
with its encoding on each machine, one for each run of strings that moved and
one for each other finding stored_groups gives it, less the counts and marks
that the rest gives (step11_groups); each check part, and each locale's line
of the character rules and of upper(), lower() and ILIKE, less what the rest
gives (step11_checks), as locale_order.stored_checks gives them; what the SQL
files test, as locale_order.SqlFacts holds it; each `!!` but those the
machines' rows decide (report_data.ORDER_KINDS), its data as
report_data.stored11 gives it, none for a kind of CALLED11; and where a
finding, a check or a `!!` gives a sentence step 11 made of values
(locale_order.Said), those values in its place, from which report_data makes it
again. A changed locale's verdict is its row of change_locale (step11). The
names PostgreSQL may know a locale of the old
machine by, and where it lets it be used, are drawn from that machine's
encoding of every one (old_codesets; report_data._old_names), and so are the
encodings step 11 lists locales by, where they are that machine's in every case
(report_data.step11_checks, report_data.DRAWN11). The names measured on each
machine, for which step 2's rules by name are drawn, are drawn from these
(measured), each verdict's words from what decided it, the page's step 11
counts (each machine's label and how many locales fall under each verdict,
report_data.step11_counts), what its findings hold beside the groups
(report_data.step11_findings: whether each names a string by its bytes, the
place of the heading each is printed under, several, and tables_only, C and
POSIX from their verdict and control), what its checks hold beside these rows
and what it says of its SQL files (report_data.step11_stored: the line on the
character sets from its `!!` too) and what its `!!` hold beside them
(report_data.step11_warnings) from these tables: none of these is a row of its
own. A run has none where step 11 did not run (no machines' files), stopped
before it wrote them, or gave up after it did (remove_step11).

The functions that open the file with _open refuse one that is missing, not
a database, with no table (the run was cut while it was put there) or that
does not carry the number of these tables (FORMAT): another version of this
tool made it. Those that write, but write_outcome, refuse too once the folder
of the machines' files is gone (MACHINES_ENV). Those that read it check no
row again: a value outside the rules below was never stored, for its writer
or the table's own CHECKs and keys refused it (step11_groups and
step11_checks also refuse a group and checks locale_order cannot draw,
drawn_groups and drawn_checks). They still refuse, never read
as a default, a database with no `run` row (read, read_run), the order words
not written yet (unless asked for during the run, read_run) and names not
traced where step 11 wrote no verdicts (measured); where a step wrote none of
its rows they give none. The rows of `warning` are held to the rest of the
run's each time a step's `!!` are drawn, once that step ended: they must be
those the rest calls for, in that order (bangs_held); a kind that nothing else
tells of is taken from its own rows.

The writer of `outcome` refuses a database that is another run's (began) and
a second end, but for a run that ended and is then stopped, which stays
ended.

The writer of `run` and `build` refuses a value outside its set, one
machine's file or one typed side without the other, an empty value, a second
write of the classes or of the order words, order words whose classes are
not those written, a commit that is not 40 or 64 lowercase hex, and a build
already written (one given twice in one write, with one commit, is one row).
The six tables' writers refuse a value outside its type or set, no tag,
files other than none or the three packages in order, a file metadata does
not list that is not the SRPM, more patches applied than the SRPM has, and a
row already written. The writer of `warning` refuses a step it does not
hold, an empty kind and data that is not a JSON object; step 11's are
written with its verdicts and read with the encoding of its output
(step11_warnings), never by write_warning and warnings. The writer of
`step0` refuses anything but two sides, an empty value and a second write.
The writer of `latest` refuses no N, an N that is not a whole number, an
empty folder or date, and an N written twice. The writers of `rule` and
`rules_notes` refuse an answer outside compare_rules' (_rule_row), no rule,
an alias of one file whose answer is not that file's, rules that do not read
back as they were given, a name written twice and the notes written twice.
The writer of the character set check's four tables
(write_charmaps) refuses a value outside its type or set, a fact that does
not go with the check's state or with the list it is in, a pair given twice
and a second write. The writers of `alias` and `traced` refuse anything but
two sides, a side with no name, an empty name or reason, a name measured
twice on one side, names measured that are not step 11's, a name untraced
that was not measured, a name that is no bytes `locale -a` gives, and a
second write. The writer of step 11's tables (write_step11) refuses anything
but two machines, an empty glibc version or build, a sha256 that is not 64
lowercase hex, no locale, a name that is no bytes `locale -a` gives, a
verdict and what decided it that are not a pair of VERDICT_BASES, a firm C
or POSIX not built in or a firm built-in locale that is neither, encodings
of the old machine that are not one for each locale it holds, a group, a run
that moved or a finding that is not of its shape, a locale in two groups or
with a verdict too, a charmap measured in part with no locale or no
sequence, a reason with no locale, a locale or a sequence twice there,
checks not of the form stored_checks gives (_stored_rows: a part missing,
added or holding a key of CHECK_DRAWN, a control outside its set, a line
missing, of no locale on both machines, stored though it is drawn or neither
stored nor drawn), a test of an SQL file
of no group or not of its shape (_sql_rows, the tables' CHECKs), a `!!` not
of its shape (_bang_rows), an encoding of its output that is no name, and a
second write.

usage: run_store.py create --db=PATH
       run_store.py place --db=PATH --to=DEST --old=OLD --new=NEW
                          --out-dir=DIR [--old-node=FILE --new-node=FILE]
                          [--old-asked=SIDE --new-asked=SIDE]
       run_store.py ended --db=PATH --began=WHEN
       run_store.py stopped --db=PATH --began=WHEN --said=FILE [--code=N]
                            [--to=DEST] [--half=PATH]
"""
import argparse
import collections
import contextlib
import json
import os
import re
import signal
import sqlite3
import sys
import urllib.parse
import zlib

ORDERS = ('same', 'forward', 'undetermined')
NOTHING = ('commit', 'tree', 'none')
CLASSES = ('tag', 'commit', 'build')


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
         (old_class IS NULL) = (new_class IS NULL) AND
         (ord IS NULL OR old_class IS NOT NULL))
)
"""

BUILD_SCHEMA = """
CREATE TABLE build (
  name TEXT PRIMARY KEY NOT NULL CHECK (typeof(name) = 'text' AND name <> ''),
  commit_id TEXT NOT NULL CHECK (typeof(commit_id) = 'text'
                                 AND length(commit_id) IN (40, 64)
                                 AND commit_id NOT GLOB '*[^0-9a-f]*')
)
"""

# What 'What was compared' says (glibc_locale_data.compared_sides), each
# value once, written by the sides as they print it: what each tag read
# (its commit's 12 hex as printed, verify_tag's status and detail, by
# position; its name is drawn from the sides), what each machine's file
# gave but its measurement, and how each build was rebuilt (by the build's
# name, a row of the table build), and the glibc version of each side that is
# a tag or a commit (by its name). A side's name, a build's commit, tag and
# version, the tarball's line, and each machine's `rpm -q glibc` word and its
# measurement's sha256 (step 11's rows) are drawn
# (glibc_locale_data.compared_record), never written twice.
# glibc_locale_data.SIGNATURE_MARKS's statuses (verify_tag): 'bad' too,
# written before the run dies on it.
TAG_STATUSES = ('good', 'bad', 'no-key', 'no-gpg', 'unverifiable',
                'revoked-key', 'expired-key', 'expired-sig', 'untrusted',
                'unsigned', 'not-a-tag')
# glibc_locale_data.BUILD_FILES's packages, in its order.
PACKAGES = ('srpm', 'glibc-locale-source', 'glibc-common')


def _name(col):
    return f"typeof({col}) = 'text' AND {col} <> ''"


def _count(col):
    return f"typeof({col}) = 'integer' AND {col} >= 0"


def _hex(col, n):
    return (f"typeof({col}) = 'text' AND length({col}) = {n} "
            f"AND {col} NOT GLOB '*[^0-9a-f]*'")


COMPARED_COLUMNS = {
    'tag': ('pos', 'commit_id', 'status', 'detail'),
    'machine': ('name', 'locales', 'charmaps', 'charmaps_why'),
    'rebuilt': ('name', 'patches_applied', 'patches_of'),
    'rebuilt_file': ('name', 'package', 'url', 'sha256', 'listed'),
    'rebuilt_line': ('name', 'pos', 'line'),
    'tag_version': ('name', 'version'),
}

COMPARED_SCHEMA = (
    f"""
CREATE TABLE tag (
  pos INTEGER PRIMARY KEY CHECK (pos >= 0),
  commit_id TEXT NOT NULL CHECK ({_hex('commit_id', 12)}),
  status TEXT NOT NULL CHECK ({_in('status', TAG_STATUSES)}),
  detail TEXT NOT NULL CHECK ({_name('detail')})
)""", f"""
CREATE TABLE machine (
  name TEXT PRIMARY KEY NOT NULL CHECK ({_name('name')}),
  locales INTEGER NOT NULL CHECK ({_count('locales')}),
  charmaps INTEGER CHECK (charmaps IS NULL OR ({_count('charmaps')})),
  charmaps_why TEXT CHECK (charmaps_why IS NULL OR ({_name('charmaps_why')})),
  CHECK ((charmaps IS NULL) <> (charmaps_why IS NULL))
)""", f"""
CREATE TABLE rebuilt (
  name TEXT PRIMARY KEY NOT NULL CHECK ({_name('name')}),
  patches_applied INTEGER NOT NULL CHECK ({_count('patches_applied')}),
  patches_of INTEGER NOT NULL CHECK ({_count('patches_of')}),
  CHECK (patches_applied <= patches_of)
)""", f"""
CREATE TABLE rebuilt_file (
  name TEXT NOT NULL CHECK ({_name('name')}),
  package TEXT NOT NULL CHECK ({_in('package', PACKAGES)}),
  url TEXT NOT NULL CHECK ({_name('url')}),
  sha256 TEXT NOT NULL CHECK ({_hex('sha256', 64)}),
  listed INTEGER NOT NULL CHECK (typeof(listed) = 'integer'
                                 AND listed IN (0, 1)),
  CHECK (listed = 1 OR package = 'srpm'),
  PRIMARY KEY (name, package)
)""", f"""
CREATE TABLE rebuilt_line (
  name TEXT NOT NULL CHECK ({_name('name')}),
  pos INTEGER NOT NULL CHECK ({_count('pos')}),
  line TEXT NOT NULL CHECK ({_name('line')}),
  PRIMARY KEY (name, pos)
)""", f"""
CREATE TABLE tag_version (
  name TEXT PRIMARY KEY NOT NULL CHECK ({_name('name')}),
  version TEXT CHECK (version IS NULL OR ({_name('version')}))
)""")

# The steps whose `!!` are rows of `warning`: steps 1 and 2 write each as
# they print it (write_warning), step 11 its own, but those of
# report_data.ORDER_KINDS, with its verdicts (write_step11); step 0's are drawn
# from `step0` (glibc_locale_data.step0_draw).
WARNING_STEPS = (1, 2, 11)
# The kinds of step 11's `!!` the rest of the run calls for, data and all
# (report_data._called11): a row of one holds nothing.
CALLED11 = (
    'control_failed', 'control_not_checked', 'money_earlier_format',
    'money_changed', 'money_not_checked', 'libc_earlier_format',
    'glibc_replaced', 'libc_stale', 'libc_other', 'libc_not_checked',
    'libc_no_process', 'use_earlier_format', 'use_error_new',
    'use_error_both', 'ctype_characters_changed', 'ctype_bytes_changed',
    'euc_characters_changed', 'euc_same', 'euc_ascii_same', 'euc_not_checked',
    'closing', 'not_on_new_machine', 'tables_not_compared',
    'measured_in_part', 'tables_disagree', 'tag_names_no_release',
    'version_names_no_release')

WARNING_SCHEMA = f"""
CREATE TABLE warning (
  step INTEGER NOT NULL CHECK (typeof(step) = 'integer'
                               AND step IN ({', '.join(map(str, WARNING_STEPS))})),
  pos INTEGER NOT NULL CHECK ({_count('pos')}),
  kind TEXT NOT NULL CHECK ({_name('kind')}),
  data TEXT NOT NULL CHECK (typeof(data) = 'text' AND data GLOB '{{*}}'),
  CHECK (step <> 11 OR data = '{{}}' OR NOT {_in('kind', CALLED11)}),
  PRIMARY KEY (step, pos)
)"""

STEP0_SCHEMA = f"""
CREATE TABLE step0 (
  side TEXT PRIMARY KEY NOT NULL CHECK (side IN ('old', 'new')),
  given TEXT NOT NULL CHECK ({_name('given')}),
  build TEXT NOT NULL CHECK ({_name('build')}),
  unread TEXT CHECK (unread IS NULL OR ({_name('unread')}))
)"""

Step0 = collections.namedtuple('Step0', ['given', 'build', 'unread'])

# Step 2's rules (filter_lc_collate_changes): compare_rules' answer for
# each name it compared (glibc_tree.Rules), which trees hold a file of that
# name, the file git found it renamed to, and the names the new side builds
# a file only it holds under; and, once, what it adds under its list, which
# says it got to the end of its rules (rules_notes). An alias that is one file
# on both sides has no row, and a file only one side has no reason: rules()
# puts them back. Its text, its characters file, its Removed list and
# report_data's three parts of them are drawn from these, each side's aliases,
# the run's row, the machines' rows and step 1's `!!` of the entries not read
# (filter_lc_collate_changes.rules_from_db).
RULE_STATES = ('same', 'differs', 'not compared')
RULE_TREES = ('both', 'old', 'new', 'neither')
RULE_COLUMNS = ('name', 'trees', 'state', 'why', 'chars', 'every_rule',
                'renamed_to', 'spellings')

RULE_SCHEMA = f"""
CREATE TABLE rule (
  name TEXT PRIMARY KEY NOT NULL CHECK ({_name('name')}),
  trees TEXT NOT NULL CHECK ({_in('trees', RULE_TREES)}),
  state TEXT NOT NULL CHECK ({_in('state', RULE_STATES)}),
  why TEXT CHECK (why IS NULL OR ({_name('why')})),
  chars TEXT CHECK (chars IS NULL OR (typeof(chars) = 'text'
                                      AND chars GLOB '[[]*]')),
  every_rule INTEGER NOT NULL CHECK (typeof(every_rule) = 'integer'
                                     AND every_rule IN (0, 1)),
  renamed_to TEXT CHECK (renamed_to IS NULL OR ({_name('renamed_to')})),
  spellings TEXT CHECK (spellings IS NULL OR (typeof(spellings) = 'text'
                                              AND spellings GLOB '[[]*]')),
  CHECK (state <> 'same' OR (why IS NULL AND chars IS '[]'
                             AND every_rule = 0)),
  CHECK (state <> 'differs' OR ((why IS NULL) <> (chars IS NULL))),
  CHECK (state <> 'not compared' OR (chars IS NULL AND every_rule = 0)),
  CHECK (trees IN ('both', 'neither') OR (state = 'not compared'
                                          AND why IS NULL)),
  CHECK (trees IN ('old', 'new') OR state <> 'not compared'
         OR why IS NOT NULL),
  CHECK (renamed_to IS NULL OR trees = 'old'),
  CHECK (spellings IS NULL OR (trees = 'new' AND state = 'not compared'))
)"""

RULES_NOTES_SCHEMA = f"""
CREATE TABLE rules_notes (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  unbuilt TEXT CHECK (unbuilt IS NULL OR (typeof(unbuilt) = 'text'
                                          AND unbuilt GLOB '[[]*]'))
)"""

Rule = collections.namedtuple('Rule', [
    'trees', 'state', 'why', 'chars', 'every_rule', 'renamed_to',
    'spellings'])
RulesNotes = collections.namedtuple('RulesNotes', ['unbuilt'])

# Step 2's character set check and the collating elements its builds
# build out of transliterations (node_charmaps.charmap_facts), each fact
# once, a reason as the check gives it: `charmap_check`, one row written where
# step 2 got to the check, on every route (its row says it got there):
# what became of the check (compared; not run, with why, unless it is that a
# machine's file holds no charmaps, which that machine's row says; or nothing,
# where step 2 compared nothing, whose reason the run's row and the
# machines' rows hold), how many builds it compared,
# the charmaps they use and the entries it did not compare, and, where it
# compared, what the transliterations' check found (no change; or
# compared, with the counts of the line it prints); `charmap_pair`, each
# pair of charmaps that changed, by position, with its sizes, NULL where
# it could not be compared; `charmap_build`, each build the two checks
# name, by list and position (the four lists of the character set check,
# the three of the transliterations); `charmap_unsearched`, each changed
# charmap the search for locales a distro can build skipped, whose builds
# in `charmap_build` say why.
# What step 2 prints of them and report_data's two parts are drawn from
# these (filter_lc_collate_changes.charmaps_from_db), never written.
CHARMAP_STATES = ('compared', 'not run', 'nothing')
TRANSLIT_STATES = ('no change', 'compared')
CHARMAP_CHECK_COLUMNS = ('id', 'state', 'why', 'builds', 'charmaps',
                         'not_compared', 'translit', 'elements',
                         'translit_builds', 'changed', 'unmoved')
CHARMAP_PAIR_COLUMNS = ('pos', 'old', 'new', 'added', 'removed', 'other')
# The lists of each check (node_charmaps.charmap_facts).
CHARMAP_PARTS = ('listed', 'anyway', 'unsettled', 'distro')
TRANSLIT_PARTS = ('translit listed', 'translit unsettled',
                  'translit skipped')
CHARMAP_BUILD_COLUMNS = ('part', 'pos', 'entry', 'source', 'old', 'new',
                         'codepoints', 'via', 'count', 'why')
CHARMAP_UNSEARCHED_COLUMNS = ('pos', 'charmap')


def _list(col):
    return f"typeof({col}) = 'text' AND {col} GLOB '[[]*]'"


CHARMAP_SCHEMA = (f"""
CREATE TABLE charmap_check (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  state TEXT NOT NULL CHECK ({_in('state', CHARMAP_STATES)}),
  why TEXT CHECK (why IS NULL OR ({_name('why')})),
  builds INTEGER CHECK (builds IS NULL OR (typeof(builds) = 'integer'
                                           AND builds > 0)),
  charmaps TEXT CHECK (charmaps IS NULL OR ({_list('charmaps')})),
  not_compared TEXT CHECK (not_compared IS NULL OR
                           ({_list('not_compared')})),
  translit TEXT CHECK (translit IS NULL OR
                       {_in('translit', TRANSLIT_STATES)}),
  elements INTEGER CHECK (elements IS NULL OR (typeof(elements) = 'integer'
                                               AND elements > 0)),
  translit_builds INTEGER CHECK (translit_builds IS NULL OR
                                 ({_count('translit_builds')})),
  changed INTEGER CHECK (changed IS NULL OR ({_count('changed')})),
  unmoved INTEGER CHECK (unmoved IS NULL OR (typeof(unmoved) = 'integer'
                                             AND unmoved > 0)),
  CHECK (state <> 'compared' OR (why IS NULL AND builds IS NOT NULL
                                 AND charmaps IS NOT NULL
                                 AND not_compared IS NOT NULL
                                 AND translit IS NOT NULL)),
  CHECK (state <> 'not run' OR (builds IS NULL AND charmaps IS NULL
                                AND not_compared IS NOT NULL
                                AND translit IS NULL)),
  CHECK (state <> 'nothing' OR (why IS NULL AND builds IS NULL
                                AND charmaps IS NULL AND not_compared IS NULL
                                AND translit IS NULL)),
  CHECK ((elements IS NULL) = (translit_builds IS NULL)
         AND (elements IS NULL) = (changed IS NULL)),
  CHECK (elements IS NULL OR unmoved IS NULL),
  CHECK (translit IS 'compared' OR (elements IS NULL AND unmoved IS NULL))
)""", f"""
CREATE TABLE charmap_pair (
  pos INTEGER PRIMARY KEY CHECK ({_count('pos')}),
  old TEXT NOT NULL CHECK ({_name('old')}),
  new TEXT NOT NULL CHECK ({_name('new')}),
  added INTEGER CHECK (added IS NULL OR ({_count('added')})),
  removed INTEGER CHECK (removed IS NULL OR ({_count('removed')})),
  other INTEGER CHECK (other IS NULL OR ({_count('other')})),
  CHECK ((added IS NULL) = (removed IS NULL)
         AND (added IS NULL) = (other IS NULL)),
  UNIQUE (old, new)
)""", f"""
CREATE TABLE charmap_build (
  part TEXT NOT NULL CHECK ({_in('part', CHARMAP_PARTS + TRANSLIT_PARTS)}),
  pos INTEGER NOT NULL CHECK ({_count('pos')}),
  entry TEXT CHECK (entry IS NULL OR ({_name('entry')})),
  source TEXT NOT NULL CHECK ({_name('source')}),
  old TEXT NOT NULL CHECK ({_name('old')}),
  new TEXT NOT NULL CHECK ({_name('new')}),
  codepoints TEXT CHECK (codepoints IS NULL OR ({_list('codepoints')})),
  via TEXT CHECK (via IS NULL OR ({_list('via')})),
  count INTEGER CHECK (count IS NULL OR ({_count('count')})),
  why TEXT CHECK (why IS NULL OR ({_name('why')})),
  PRIMARY KEY (part, pos),
  CHECK (part NOT IN ('listed', 'distro', 'translit listed')
         OR (codepoints IS NOT NULL AND via IS NOT NULL AND why IS NULL)),
  CHECK (part NOT IN ('listed', 'distro') OR count IS NULL),
  CHECK (part <> 'translit listed' OR count IS NOT NULL),
  CHECK (part NOT IN ('unsettled', 'translit unsettled')
         OR (why IS NOT NULL AND codepoints IS NULL AND via IS NULL
             AND count IS NULL)),
  CHECK (part NOT IN ('anyway', 'translit skipped')
         OR (codepoints IS NULL AND (why IS NULL) <> (count IS NULL))),
  CHECK (part <> 'anyway' OR (via IS NULL) = (count IS NULL)),
  CHECK (part <> 'translit skipped' OR via IS NULL),
  CHECK ((entry IS NULL) = (part = 'distro')
         OR part IN ('unsettled', 'anyway'))
)""", f"""
CREATE TABLE charmap_unsearched (
  pos INTEGER PRIMARY KEY CHECK ({_count('pos')}),
  charmap TEXT NOT NULL CHECK ({_name('charmap')})
)""")

# Step 2's names of what it compared, besides compare_rules' answers: each
# side's intl/locale.alias as step 2 read it, where it compared
# (glibc_locale_data.locale_aliases: compare_rules answers for every alias
# too, and the list adds those built from a file the character set check
# lists); and, where both sides are machines' files, each name `locale -a`
# gave on each machine (its measurement's locale_order.out) is step 11's
# (`verdict` and change_locale), and step 2 writes, for each machine, the
# names it could not trace to the charmap they are built with and why
# (names_untraced), as a JSON object of name to reason, {} where it traced
# them all. Step 2's
# list, its part not compared and its rules for each measured name, which
# step 11 sets beside its verdict, are drawn from these, step 11's
# verdicts, step 2's rules and its character set check
# (filter_lc_collate_changes.listed_from_db and by_name_from_db), never
# written.
SIDES = ('old', 'new')

NAMES_SCHEMA = (f"""
CREATE TABLE alias (
  side TEXT NOT NULL CHECK ({_in('side', SIDES)}),
  name TEXT NOT NULL CHECK ({_name('name')}),
  target TEXT NOT NULL CHECK ({_name('target')}),
  PRIMARY KEY (side, name)
)""", f"""
CREATE TABLE traced (
  side TEXT PRIMARY KEY NOT NULL CHECK ({_in('side', SIDES)}),
  untraced TEXT NOT NULL CHECK (typeof(untraced) = 'text'
                                AND untraced GLOB '{{*}}')
)""")

# Step 11's verdicts (locale_order.compare): each machine's measurement as
# step 11 read it, the glibc version it was made on (confstr), the build
# `rpm -q` gave there, NULL where not known, and its sha256, by side; and each
# locale of either machine but the changed ones, its bytes, with the verdict
# step 11 gives it and what decided it (locale_order.VERDICT_WORDS, whose words
# are drawn from the pair), and its encoding on the old machine, as nl_langinfo
# gives it, in bytes ('unknown' where not read, NULL where only the new machine
# has the locale). A changed locale is a row of change_locale, below, and
# step11() gives it the verdict CHANGED. The names measured on each machine,
# for which step 2's rules by name are drawn, are drawn from these, never
# written.
CHANGED = ('changed', '-')
VERDICT_BASES = (('firm', 'built in'),
                 ('firm', 'no levels'), ('firm', 'no levels, not measured'),
                 ('firm', 'sort table'), ('firm', 'sort table, not measured'),
                 ('far', '-'), ('unmeasured', '-'), ('refused', 'both'),
                 ('refused', 'old'), ('refused', 'new'), ('only old', '-'),
                 ('only new', '-'))
# glibc's built-in locales, as the table holds their names.
BUILT_IN = (b'C', b'POSIX')
# Step 11's groups of what changed (locale_order.change_groups), each once: a
# row per group, a row per changed locale (its group and its encoding on each
# machine, kept as its name is, in bytes), a row per run of strings that moved
# (its first and its last string, the string that kept its place its first is
# tested against and how that first sorted against it on the old machine, the
# opposite of what it does on the new one), and a row per other finding of a
# group (its kind, and its details as compact JSON; why its sort tables were
# not read as the values that reason is made of, and no such row where it is
# why its locales were not compared by them, table_reason). No row holds what
# locale_order.drawn_groups gives back of the rest (step11_groups): how many
# strings, pairs and sequences they name, how a group was found and its pairs
# compared, what did not move, the pairs with no test text, and the new
# machine's side of a test; nor how many strings moved, which
# locale_order.moved_data counts. A group step 11 found with no row of a run is
# one where no string moved. C or POSIX where its sort table alone found it
# unchanged, step 11 not measuring it, is drawn from its verdict and its
# control, and so are the heading the report prints each group under, from what
# it prints of it, and whether it names a string by its bytes
# (report_data.step11_findings); none of them is written.
FINDING_KINDS = ('reversed', 'not from tables', 'probes changed',
                 'left out', 'told apart', 'undecided', 'proven')
GROUP_KEYS = ('findings', 'locales', 'moved', 'sort_table')
# How the first string of a run that moved sorted on the old machine against
# the one it is tested against.
SIGNS = ('<', '>')
# The four tables of what a `!!` of step 11 gives in part, whole
# (locale_order.Answer): each locale measured in part, with the machine and the
# charmap that gives a character to sequences not measured, and those
# sequences, once a charmap of a machine; and each locale not compared by its
# sort table, with the number of its reason, each reason once, with whether it
# is a check of a table whose items are the same bytes on both machines.

# Step 11's checks beside the order (locale_order.compare's check_data), each
# value once, and what its SQL files test: the checks in the form
# locale_order.stored_checks gives them: each check part as compact JSON, less
# what the rest of step 11's rows gives, which step11_checks gives back
# (locale_order.drawn_checks) or report_data.step11_stored draws (money's
# count compared, three counts of the lines of upper(), lower() and ILIKE, a
# control's 'not in the file'; the line on the character sets is drawn whole,
# and is no part), each reason made of values as those values
# (locale_order.stored_values); a row for each locale on both machines with
# its line of each, where either part has lines (NULL for a line
# locale_order.drawn_lines draws, and for a part with no lines); whether the
# SQL files were asked for; and what they test that no other table tells
# (locale_order.SqlFacts): each test the changed sort table of a group gives a
# string of several characters (a against b, how a sorts on the old machine,
# the opposite of what it does on the new one), in the order of the file; the
# bytes of each character of a pair in an encoding other than UTF-8, on the
# old machine; and what initcap() gives each character of a group of the
# character rules, written twice, where the two machines differ, under the
# locale the UTF8 file asks them of. Every file and what no file checks are
# drawn from these and the other rows of step 11 (locale_order.sql_drawn),
# never written.
# locale_order.compare's check_data keys but 'charmaps'; CHECK_DRAWN, the keys
# of each part itself drawn, never written: a key drawn of what a part holds
# (a row's kind, a group's label) is refused when it is drawn
# (locale_order.with_drawn).
CHECK_PARTS = ('control', 'money', 'postgres_libc', 'postgres_use', 'ctype')
CHECK_DRAWN = {'money': ('state', 'side', 'compared'),
               'postgres_libc': ('note',),
               'postgres_use': ('state', 'back', 'part_unknown', 'lines',
                                'converts', 'one_byte', 'elsewhere'),
               'ctype': ('state', 'lines')}
# These lists of step 11's values are written only here. locale_order
# checks what it writes against USE_STATES, USE_LINES, CTYPE_STATES,
# CTYPE_LINES and CONTROL_STATES (use_held, ctype_held, control_data)
# and writes CTYPE_UNKNOWN and, by UNKNOWN_VERDICTS, UNKNOWN_WHYS
# (confirm_groups); report_data reads USE_LINES and UNKNOWN_VERDICTS; the
# tables below hold what a part stores.
# What step 11 could check of upper(), lower() and ILIKE: on both
# machines, on one (the other's file is of an earlier format), or on
# neither.
USE_STATES = ('checked', 'partly', 'not checked')
# The line each locale goes to (locale_order.use_texts, from
# TextModel.use_records' 'line'; 'none' where that gives none, only another
# line naming it), which the counts of the line on what converts are counted
# from.
USE_LINES = ('one byte', 'left out', 'error', 'unknown', 'elsewhere',
             'converts', 'back unknown', 'none')
# What step 11 could compare of the character rules: the tables of both
# machines, or not, a file being of a format before them
# (locale_order.ctype_texts).
CTYPE_STATES = ('compared', 'earlier format')
# The line each locale on both machines goes to (locale_order.ctype_texts):
# its characters and its bytes compared, a UTF8 database can use it
# ('utf8'); its bytes alone, of an encoding no UTF8 database can use
# ('other encoding', or 'euc' where an EUC database can, which the line
# on EUC says); C and POSIX, not compared ('built in'); one glibc refuses
# on either side, named among those ('refused'); one whose rules either
# side could not measure ('not checked'). A row holds the lines
# locale_order.drawn_lines does not draw: CTYPE_STORED of these, USE_STORED
# of the others.
CTYPE_LINES = ('utf8', 'other encoding', 'euc', 'built in', 'refused',
               'not checked')
CTYPE_STORED = tuple(x for x in CTYPE_LINES
                     if x not in ('built in', 'refused', 'not checked'))
USE_STORED = ('one byte', 'left out', 'converts')
# What C or POSIX measured on one machine against
# locale_order.control_fingerprint(): byte order, something else, not in
# its file, or not measured there (with the error the machine recorded).
# A part holds them less 'not in the file', drawn from the verdicts.
CONTROL_STATES = ('byte order', 'not byte order', 'not in the file',
                  'not measured')
CONTROL_STORED = tuple(x for x in CONTROL_STATES if x != 'not in the file')
# Whether compare was given --sql-to; the three reasons of the entries, among
# what no SQL file checks, of the locales not known to be unchanged; and the
# reason of the entry of the locales whose character rules step 11 could not
# compare (locale_order.confirm_groups).
SQL_STATES = ('written', 'not asked')
UNKNOWN_WHYS = ('glibc refuses it on at least one machine',
                'step 11 could not measure it on both machines',
                'it is not on the new machine')
# The verdict of the locales each of those reasons is about.
UNKNOWN_VERDICTS = dict(zip(UNKNOWN_WHYS,
                            ('refused', 'unmeasured', 'only old')))
CTYPE_UNKNOWN = ('its character rules (LC_CTYPE): step 11 could not '
                 'compare them on both machines')


def _string(col):
    """COL, a string as step 11's data name it: a character ('U+0057'), or
    its bytes ('bytes 80')."""
    return (f"typeof({col}) = 'text' AND ({col} GLOB 'U+[0-9A-F]*' OR "
            f"{col} GLOB 'bytes [0-9A-F]*')")


def _character(col):
    """COL, one character as step 11's data name it: 'U+0057'."""
    return (f"typeof({col}) = 'text' AND {col} GLOB 'U+[0-9A-F]*' "
            f"AND {col} NOT GLOB '* *'")


def _characters(col):
    """COL, a string of several characters: 'U+0057 U+00DC'."""
    return (f"typeof({col}) = 'text' AND "
            f"{col} GLOB 'U+[0-9A-F]* U+[0-9A-F]*'")


def _pair(v, b):
    return f"(verdict = '{v}' AND basis = '{b}')"


STEP11_SCHEMA = (f"""
CREATE TABLE step11 (
  side TEXT PRIMARY KEY NOT NULL CHECK ({_in('side', SIDES)}),
  version TEXT NOT NULL CHECK ({_name('version')}),
  build TEXT CHECK (build IS NULL OR ({_name('build')})),
  measurement_sha256 TEXT NOT NULL CHECK ({_hex('measurement_sha256', 64)})
)""", f"""
CREATE TABLE verdict (
  name BLOB PRIMARY KEY NOT NULL CHECK (typeof(name) = 'blob'
                                        AND length(name) > 0),
  verdict TEXT NOT NULL,
  basis TEXT NOT NULL CHECK ({' OR '.join(_pair(v, b)
                                          for v, b in VERDICT_BASES)}),
  codeset_old BLOB CHECK (codeset_old IS NULL
                          OR (typeof(codeset_old) = 'blob'
                              AND length(codeset_old) > 0)),
  CHECK ((codeset_old IS NULL) = (verdict = 'only new')),
  CHECK (verdict <> 'firm' OR (basis = 'built in') = (name IN (
         {', '.join("X'" + n.hex() + "'" for n in BUILT_IN)})))
)""", f"""
CREATE TABLE change_group (
  grp INTEGER PRIMARY KEY CHECK ({_count('grp')}),
  sort_table TEXT NOT NULL CHECK (typeof(sort_table) = 'text'
                                  AND sort_table GLOB '{{*}}')
)""", f"""
CREATE TABLE change_locale (
  name BLOB PRIMARY KEY NOT NULL CHECK (typeof(name) = 'blob'
                                        AND length(name) > 0),
  grp INTEGER NOT NULL CHECK ({_count('grp')}),
  codeset_old BLOB NOT NULL CHECK (typeof(codeset_old) = 'blob'
                                 AND length(codeset_old) > 0),
  codeset_new BLOB NOT NULL CHECK (typeof(codeset_new) = 'blob'
                                 AND length(codeset_new) > 0)
)""", f"""
CREATE TABLE change_moved (
  grp INTEGER NOT NULL CHECK ({_count('grp')}),
  pos INTEGER NOT NULL CHECK ({_count('pos')}),
  first TEXT NOT NULL CHECK ({_string('first')}),
  last TEXT NOT NULL CHECK ({_string('last')}),
  against TEXT NOT NULL CHECK ({_string('against')}),
  before TEXT NOT NULL CHECK ({_in('before', SIGNS)}),
  PRIMARY KEY (grp, pos)
)""", f"""
CREATE TABLE change_finding (
  grp INTEGER NOT NULL CHECK ({_count('grp')}),
  pos INTEGER NOT NULL CHECK ({_count('pos')}),
  kind TEXT NOT NULL CHECK ({_in('kind', FINDING_KINDS)}),
  data TEXT NOT NULL CHECK (typeof(data) = 'text' AND data GLOB '{{*}}'),
  PRIMARY KEY (grp, pos)
)""", f"""
CREATE TABLE in_part_locale (
  name BLOB NOT NULL CHECK (typeof(name) = 'blob' AND length(name) > 0),
  side TEXT NOT NULL CHECK ({_in('side', SIDES)}),
  charmap TEXT NOT NULL CHECK ({_name('charmap')}),
  PRIMARY KEY (name, side)
)""", f"""
CREATE TABLE in_part_sequence (
  side TEXT NOT NULL CHECK ({_in('side', SIDES)}),
  charmap TEXT NOT NULL CHECK ({_name('charmap')}),
  sequence TEXT NOT NULL CHECK (typeof(sequence) = 'text'
                                AND sequence GLOB '[0-9A-F][0-9A-F]*'),
  PRIMARY KEY (side, charmap, sequence)
)""", f"""
CREATE TABLE table_reason (
  id INTEGER PRIMARY KEY CHECK ({_count('id')}),
  why TEXT UNIQUE NOT NULL CHECK ({_name('why')}),
  same_items INTEGER NOT NULL CHECK (same_items IN (0, 1))
)""", f"""
CREATE TABLE table_not_compared (
  name BLOB PRIMARY KEY NOT NULL CHECK (typeof(name) = 'blob'
                                        AND length(name) > 0),
  reason INTEGER NOT NULL CHECK ({_count('reason')})
)""", f"""
CREATE TABLE check_part (
  part TEXT PRIMARY KEY NOT NULL CHECK ({_in('part', CHECK_PARTS)}),
  data TEXT NOT NULL CHECK (typeof(data) = 'text' AND data GLOB '{{*}}')
)""", f"""
CREATE TABLE check_line (
  name BLOB PRIMARY KEY NOT NULL CHECK (typeof(name) = 'blob'
                                        AND length(name) > 0),
  ctype_line TEXT CHECK (ctype_line IS NULL OR
                         {_in('ctype_line', CTYPE_STORED)}),
  use_line TEXT CHECK (use_line IS NULL OR {_in('use_line', USE_STORED)})
)""", f"""
CREATE TABLE step11_output (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  encoding TEXT NOT NULL CHECK ({_name('encoding')})
)""", f"""
CREATE TABLE sql_state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  state TEXT NOT NULL CHECK ({_in('state', SQL_STATES)})
)""", f"""
CREATE TABLE table_test (
  grp INTEGER NOT NULL CHECK ({_count('grp')}),
  pos INTEGER NOT NULL CHECK ({_count('pos')}),
  a TEXT NOT NULL CHECK ({_characters('a')}),
  b TEXT NOT NULL CHECK (typeof(b) = 'text' AND b GLOB 'U+[0-9A-F]*'),
  before TEXT NOT NULL CHECK ({_in('before', SIGNS)}),
  PRIMARY KEY (grp, pos)
)""", f"""
CREATE TABLE charmap_byte (
  codeset TEXT NOT NULL CHECK ({_name('codeset')} AND codeset <> 'UTF-8'),
  code_point TEXT NOT NULL CHECK ({_character('code_point')}),
  bytes TEXT NOT NULL CHECK (typeof(bytes) = 'text'
                             AND bytes GLOB 'bytes [0-9A-F]*'),
  PRIMARY KEY (codeset, code_point)
)""", f"""
CREATE TABLE ctype_initcap (
  grp INTEGER NOT NULL CHECK ({_count('grp')}),
  code_point TEXT NOT NULL CHECK ({_character('code_point')}),
  old TEXT NOT NULL CHECK ({_characters('old')}),
  new TEXT NOT NULL CHECK ({_characters('new')}),
  PRIMARY KEY (grp, code_point),
  CHECK (old <> new)
)""")

# How the run ended, one row from the moment the database is made
# (create): 'not ended' until audit.sh says otherwise, so that a run cut
# with no warning (kill -9, a power cut) stays so; 'ended', written by its
# last line alone; or 'stopped', written by on_exit, with its exit code
# (NULL where bash gives none: it was ended from outside) and why
# (why_stopped).
OUTCOMES = ('not ended', 'stopped', 'ended')

OUTCOME_SCHEMA = f"""
CREATE TABLE outcome (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  began TEXT NOT NULL CHECK (typeof(began) = 'text' AND began <> ''),
  state TEXT NOT NULL CHECK ({_in('state', OUTCOMES)}),
  code INTEGER CHECK (code IS NULL OR (typeof(code) = 'integer'
                                       AND code BETWEEN 0 AND 255)),
  why TEXT CHECK (why IS NULL OR (typeof(why) = 'text' AND why <> '')),
  CHECK (CASE state WHEN 'not ended' THEN code IS NULL AND why IS NULL
                    WHEN 'ended' THEN code IS 0 AND why IS NULL
                    ELSE code IS NOT 0 AND why IS NOT NULL END)
)
"""

LATEST_SCHEMA = f"""
CREATE TABLE latest (
  major INTEGER PRIMARY KEY CHECK ({_count('major')}),
  folder TEXT NOT NULL CHECK ({_name('folder')}),
  stamp TEXT CHECK (stamp IS NULL OR ({_name('stamp')}))
)"""

Latest = collections.namedtuple('Latest', ['folder', 'stamp'])

# Every table, in the order create() makes them, and the number a database
# made with them carries (SQLite's user_version): drawn from their text, so
# a table, a column or a word of a list a table's CHECK holds added, taken
# out or renamed gives another, and the database is refused where it is
# opened (_open). A list no table's text holds is not in it.
TABLES = (SCHEMA, OUTCOME_SCHEMA, BUILD_SCHEMA, *COMPARED_SCHEMA,
          WARNING_SCHEMA, STEP0_SCHEMA, LATEST_SCHEMA, RULE_SCHEMA,
          RULES_NOTES_SCHEMA, *CHARMAP_SCHEMA, *NAMES_SCHEMA, *STEP11_SCHEMA)
FORMAT = zlib.crc32('\n'.join(TABLES).encode()) & 0x7fffffff

Machine = collections.namedtuple('Machine', [
    'locales', 'charmaps', 'charmaps_why'])
Rebuilt = collections.namedtuple('Rebuilt', [
    'patches_applied', 'patches_of', 'files', 'lines'])
Compared = collections.namedtuple('Compared', [
    'tags', 'machines', 'rebuilt', 'versions'])

Run = collections.namedtuple('Run', [
    'old', 'new', 'machine_old', 'machine_new', 'out_dir', 'old_asked',
    'new_asked', 'order', 'nothing_compared', 'old_class', 'new_class'])


class StoreError(Exception):
    pass


# The folder audit.sh lays the machines' files of its run out in, each in
# old/ and new/, for as long as the run lasts.
MACHINES_ENV = 'PG_GLIBC_AUDIT_MACHINES'


def _connect(path, mode):
    """The database at PATH, opened read-only ('ro'), read-write ('rw'),
    or created ('rwc'): never created by a reader or by a later write. The
    address names no host ('file://' and the path): a path that starts
    with two slashes is then a path, never a host SQLite refuses."""
    uri = 'file://' + urllib.parse.quote(os.fsencode(os.path.abspath(path))) \
        + '?mode=' + mode
    try:
        return sqlite3.connect(uri, uri=True, isolation_level=None)
    except sqlite3.Error as e:
        raise StoreError(f'{path}: cannot open: {e}')


def _open(path, mode, ending=False):
    """The database at PATH (_connect), which must carry the number of this
    code's tables (FORMAT): one of another version, whose columns or words
    this code could read past, is refused, and so is one with no table.
    Nor is it opened to write once the folder MACHINES_ENV names is gone,
    except for how the run ended (ENDING): a step that goes on after
    audit.sh alone was killed would store as a fact of the machines what it
    could no longer read."""
    c = _connect(path, mode)
    try:
        got = c.execute('PRAGMA user_version').fetchone()[0]
        tables = c.execute('SELECT count(*) FROM sqlite_master').fetchone()[0]
    except sqlite3.Error as e:
        c.close()
        raise StoreError(f'{path}: cannot read: {e}')
    if not tables:
        c.close()
        raise StoreError(f'{path} holds no table: the run was cut while it '
                         f'was put there')
    if got != FORMAT:
        c.close()
        raise StoreError(f'{path} was made by another version of this tool')
    laid = os.environ.get(MACHINES_ENV)
    if mode == 'rw' and not ending and laid and not os.path.isdir(laid):
        c.close()
        raise StoreError(f'{path}: the run ended, and its machines\' files '
                         f'are gone; nothing more is written there')
    return c


def rolled_back(path):
    """Undo the write the process that was writing the database at PATH was
    killed in, if one was: it leaves its journal, and a reader, opened
    read-only, can only refuse the two. SQLite undoes it when a connection
    that may write reads."""
    if not os.path.exists(path + '-journal'):
        return
    with contextlib.closing(_connect(path, 'rw')) as c:
        try:
            c.execute('SELECT count(*) FROM sqlite_master').fetchone()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot undo the write it was cut in: '
                             f'{e}')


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


def create(path):
    """A new database at PATH holding every table and no run yet
    (write_run), but when it began, which is returned: only who gives it
    back writes how the run ended (write_outcome). PATH must not exist, nor
    its journal."""
    import datetime
    began = datetime.datetime.now().astimezone().isoformat(' ')
    for p in (path, path + '-journal'):
        if os.path.lexists(p):
            raise StoreError(f'{p} is there already: an earlier run\'s')
    with contextlib.closing(_connect(path, 'rwc')) as c:
        try:
            c.execute('BEGIN')
            for table in TABLES:
                c.execute(table)
            c.execute(f'PRAGMA user_version = {FORMAT}')
            c.execute('INSERT INTO outcome (id, began, state) '
                      "VALUES (1, ?, 'not ended')", (began,))
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot make the tables: {e}')
    return began


def write_run(path, old, new, out_dir, machines=None, asked=None):
    """The run's first facts, once, into the database PATH holds
    (create): the sides, the output folder, each machine's file (a pair of
    bytes, or None) and each side as typed when one was latest-elN (a
    pair, or None)."""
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
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            c.execute('INSERT INTO run (id, old, new, machine_old, '
                      'machine_new, out_dir, old_asked, new_asked) '
                      'VALUES (1, ?, ?, ?, ?, ?, ?, ?)',
                      (old, new, m[0], m[1], out_dir, k[0], k[1]))
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write the run: {e}')


def write_outcome(path, began, state, code, why=None):
    """How the run PATH holds ended, once: 'ended', or 'stopped' with its
    exit code (None: bash gave none) and WHY. A run that ended stays so:
    a signal between its last line and its exit takes nothing back. BEGAN is
    what create gave this run: another run of the same two sides, at the
    same time in the same folder, has put its own database there."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw', ending=True)) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            cur = c.execute('UPDATE outcome SET state = ?, code = ?, why = ? '
                            "WHERE began = ? AND state = 'not ended'",
                            (state, code, why, began))
            if cur.rowcount != 1:
                now = c.execute('SELECT began, state FROM outcome').fetchall()
                c.execute('ROLLBACK')
                if [b for b, _ in now] != [began]:
                    raise StoreError(f'{path} is not of this run any more: '
                                     f'another one with the same two sides '
                                     f'began in the same folder')
                if state != 'stopped' or now != [(began, 'ended')]:
                    raise StoreError(f'{path}: {state!r} written over {now}')
                return
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write how the run ended: {e}')


def synced(path):
    """Put on the disk every file of the pair of the run PATH holds, beside
    it, before the run is said to have ended: after a power cut, 'ended' is
    not there without them."""
    folder, name = os.path.split(os.path.abspath(path))
    pair = name[len('run.'):-len('.sqlite')]
    found = [folder]
    for n in os.listdir(folder):
        if f'.{pair}.' in n and n != name:
            found.append(os.path.join(folder, n))
    for f in found:
        if not os.path.isfile(f) and not os.path.isdir(f):
            continue
        fd = os.open(f, os.O_RDONLY)
        try:
            os.fsync(fd)
        except OSError:
            # Some file systems refuse it for a folder, never a file.
            if not os.path.isdir(f):
                raise
        finally:
            os.close(fd)


def outcome(path):
    """(when it began, state, exit code, why) of the run PATH holds: how it
    ended."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            return c.execute('SELECT began, state, code, why '
                             'FROM outcome').fetchone()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')


def why_stopped(said, code):
    """WHY of a run that stopped: SAID, the bytes it printed on its error
    output, those that are not UTF-8 written as \\xNN, after a line on how
    it ended where CODE is None or above 128; where it printed nothing,
    that it did not."""
    text = said.replace(b'\0', b'').decode('utf-8', 'backslashreplace')
    text = text.strip('\n')
    if code is None:
        by = ('the run was ended from outside (for example a kill, Ctrl-C, '
              'or its terminal closed)')
    elif code <= 128:
        return text or f'the run printed no reason; its exit code is {code}'
    else:
        # Not that the signal ended it: git gives 129 for an option it does
        # not know.
        try:
            by = signal.Signals(code - 128).name
        except ValueError:
            by = f'signal {code - 128}'
        by = f'the run stopped with exit code {code}, the one {by} gives'
    return by + (f'. It printed:\n{text}' if text else
                 ', and printed no reason')


def half_placed(path, began):
    """Remove the database at PATH if a run cut while it was put there left
    it: this run's own (BEGAN), or one with no table yet."""
    if not os.path.isfile(path):
        return
    rolled_back(path)
    with contextlib.closing(_connect(path, 'ro')) as c:
        try:
            ours = not c.execute('SELECT count(*) FROM sqlite_master'
                                 ).fetchone()[0] or \
                c.execute('SELECT began FROM outcome').fetchall() == [(began,)]
        except sqlite3.Error:
            return
    if ours:
        os.remove(path)


def move(path, dest):
    """The database PATH holds copied whole into DEST through SQLite,
    then PATH removed. DEST must not exist, nor its journal: audit.sh, or
    `stopped`, removes those an earlier run left; a folder DEST cannot be
    made in is refused as SQLite words it."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    for p in (dest, dest + '-journal'):
        if os.path.lexists(p):
            raise StoreError(f'{p} is there already: an earlier run\'s')
    with contextlib.closing(_connect(path, 'ro')) as src, \
            contextlib.closing(_connect(dest, 'rwc')) as dst:
        try:
            src.backup(dst)
        except sqlite3.Error as e:
            # Not left there: a file with no table says nothing of its run.
            with contextlib.suppress(OSError):
                os.remove(dest)
            raise StoreError(f'{dest}: cannot write the run: {e}')
    try:
        os.remove(path)
    except OSError as e:
        raise StoreError(f'{path}: cannot remove it once moved: {e}')


def write_classes(path, old_class, new_class):
    """Each side's class, once, into the run PATH holds, before its order
    words (write_order)."""
    _one_of('old class', old_class, CLASSES)
    _one_of('new class', new_class, CLASSES)
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            cur = c.execute('UPDATE run SET old_class = ?, new_class = ? '
                            'WHERE id = 1 AND old_class IS NULL',
                            (old_class, new_class))
            if cur.rowcount != 1:
                c.execute('ROLLBACK')
                raise StoreError(f'{path}: no run whose sides\' classes are '
                                 f'still to be written')
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write the classes: {e}')


def write_order(path, order, nothing, old_class, new_class):
    """The order check's first four words, once, into the run PATH holds:
    the two classes the same as written before (write_classes), if they
    were."""
    _one_of('order', order, ORDERS)
    _one_of('nothing compared', nothing, NOTHING)
    _one_of('old class', old_class, CLASSES)
    _one_of('new class', new_class, CLASSES)
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT ord, old_class, new_class FROM run '
                            'WHERE id = 1').fetchone()
            if row is None or row[0] is not None:
                c.execute('ROLLBACK')
                raise StoreError(f'{path}: no run whose order words are '
                                 f'still to be written')
            if row[1] is not None and (row[1], row[2]) != (old_class,
                                                           new_class):
                c.execute('ROLLBACK')
                raise StoreError(f'{path}: the classes written are '
                                 f'{row[1]!r} and {row[2]!r}, not '
                                 f'{old_class!r} and {new_class!r}')
            c.execute('UPDATE run SET ord = ?, nothing_compared = ?, '
                      'old_class = ?, new_class = ? WHERE id = 1',
                      (order, nothing, old_class, new_class))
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
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            c.executemany('INSERT INTO build (name, commit_id) VALUES (?, ?)',
                          rows)
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write the builds: {e}')


def _is_count(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _is_hex(v, n):
    return isinstance(v, str) and len(v) == n and \
        not v.strip('0123456789abcdef')


def _write(path, what, statements):
    """Each (sql, rows) of STATEMENTS into the run PATH holds, in one
    transaction; a row a table holds already is refused by its key."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            for sql, rows in statements:
                c.executemany(sql, rows)
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write {what}: {e}')


def _tag_row(row):
    commit, status, detail = row
    if not _is_hex(commit, 12):
        raise StoreError(f'tag commit {commit!r} is not 12 hex')
    _one_of('tag status', status, TAG_STATUSES)
    _text('tag detail', detail)
    return commit, status, detail


def write_tags(path, tags):
    """What 'Tag provenance' read of each tag, in the order it prints
    them: (commit's 12 hex, status, detail) each; once."""
    rows = [_tag_row(t) for t in tags]
    if not rows:
        raise StoreError('no tag to write')
    _write(path, 'the tags', [(
        'INSERT INTO tag (pos, commit_id, status, detail) VALUES (?, ?, ?, ?)',
        [(i,) + r for i, r in enumerate(rows)])])


def _machine_row(name, row):
    _text('machine', name)
    m = Machine(*row)
    if not _is_count(m.locales):
        raise StoreError(f'machine {name}: locales {m.locales!r}')
    if (m.charmaps is None) == (m.charmaps_why is None):
        raise StoreError(f'machine {name}: charmaps {m.charmaps!r} and why '
                         f'{m.charmaps_why!r}: one of the two')
    if m.charmaps is not None and not _is_count(m.charmaps):
        raise StoreError(f'machine {name}: charmaps {m.charmaps!r}')
    if m.charmaps_why is not None:
        _text(f'machine {name} charmaps why', m.charmaps_why)
    return m


def write_machines(path, machines):
    """What each machine's file gave 'Machine provenance' that step 11 did not
    write of it (step11), {build: (locale sources, charmaps or None, why none
    or None)}; once."""
    rows = [(n,) + tuple(_machine_row(n, r)) for n, r in machines.items()]
    _write(path, 'the machines', [(
        'INSERT INTO machine (name, locales, charmaps, charmaps_why) '
        'VALUES (?, ?, ?, ?)', rows)])


def _rebuilt_row(name, row):
    _text('build', name)
    b = Rebuilt(*row)
    if not (_is_count(b.patches_applied) and _is_count(b.patches_of)
            and b.patches_applied <= b.patches_of):
        raise StoreError(f'build {name}: patches {b.patches_applied!r} of '
                         f'{b.patches_of!r}')
    files = list(b.files)
    if [f[0] for f in files] not in ([], list(PACKAGES)):
        raise StoreError(f'build {name}: files {files!r}')
    for package, url, sha, listed in files:
        _text(f'build {name} url', url)
        if not _is_hex(sha, 64):
            raise StoreError(f'build {name}: {package} sha256 {sha!r}')
        if listed not in (True, False) or not (listed or package == 'srpm'):
            raise StoreError(f'build {name}: {package} listed {listed!r}')
    for line in b.lines:
        _text(f'build {name} line', line)
    return b._replace(files=files, lines=list(b.lines))


def write_rebuilt(path, builds):
    """How each build was rebuilt, as 'Build provenance' prints it,
    {build: (patches applied, patches of the SRPM's, [(package, url,
    sha256, listed)] in PACKAGES' order or none, [each line build_sources
    verified, in order])}; once."""
    rows = {n: _rebuilt_row(n, r) for n, r in builds.items()}
    _write(path, 'the rebuilt builds', [
        ('INSERT INTO rebuilt (name, patches_applied, patches_of) '
         'VALUES (?, ?, ?)',
         [(n, b.patches_applied, b.patches_of) for n, b in rows.items()]),
        ('INSERT INTO rebuilt_file (name, package, url, sha256, listed) '
         'VALUES (?, ?, ?, ?, ?)',
         [(n, p, u, s, int(li)) for n, b in rows.items()
          for p, u, s, li in b.files]),
        ('INSERT INTO rebuilt_line (name, pos, line) VALUES (?, ?, ?)',
         [(n, i, line) for n, b in rows.items()
          for i, line in enumerate(b.lines)])])


def write_tag_versions(path, versions):
    """The glibc version of each side that is a tag or a commit, {name:
    version or None (version.h holds none)}; once."""
    for n, v in versions.items():
        _text('tag', n)
        if v is not None:
            _text(f'tag {n} version', v)
    _write(path, 'the versions', [(
        'INSERT INTO tag_version (name, version) VALUES (?, ?)',
        list(versions.items()))])


def _step0_row(side, row):
    r = Step0(*row)
    _text(f'{side} side given', r.given)
    _text(f'{side} build', r.build)
    if r.unread is not None:
        _text(f'{side} build unread', r.unread)
    return r


def write_step0(path, sides):
    """What step 0 read of each machine's file, (side as given, the
    build the file names, why that build cannot be read or None) for the
    old side and the new; once."""
    if len(sides) != 2:
        raise StoreError(f'step 0 {sides!r} is not two sides')
    rows = [(s,) + tuple(_step0_row(s, r))
            for s, r in zip(('old', 'new'), sides)]
    _write(path, "step 0's sides", [(
        'INSERT INTO step0 (side, given, build, unread) VALUES (?, ?, ?, ?)',
        rows)])


def step0(path):
    """[Step0 of the old side, of the new] that step 0 wrote into the run
    PATH holds; [] when it wrote none; a StoreError otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute('SELECT side, given, build, unread FROM '
                             'step0').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    by_side = {side: Step0(*row) for side, *row in rows}
    return [by_side[s] for s in SIDES] if rows else []


def _latest_row(major, row):
    if not _is_count(major):
        raise StoreError(f'latest-el{major!r}: not a whole number')
    r = Latest(*row)
    _text(f'latest-el{major} folder', r.folder)
    if r.stamp is not None:
        _text(f'latest-el{major} date', r.stamp)
    return r


def write_latest(path, rows):
    """What latest-elN resolved of each N, {N: (the folder of the mirror
    it read, the date its metadata gives or None)}, at least one N; an N
    already written is refused by the table's key."""
    if not rows:
        raise StoreError('latest-elN resolved nothing to write')
    got = [(n,) + tuple(_latest_row(n, r)) for n, r in rows.items()]
    _write(path, 'what latest-elN resolved', [(
        'INSERT INTO latest (major, folder, stamp) VALUES (?, ?, ?)', got)])


def latest(path):
    """{N: Latest} of what latest-elN wrote into the run PATH holds; {}
    when it wrote none; a StoreError otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute('SELECT major, folder, stamp FROM latest '
                             'ORDER BY major').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    return {n: Latest(folder, stamp) for n, folder, stamp in rows}


def _named(what, value):
    """VALUE, a name of a list step 2 keeps as JSON: any text but the
    empty one, a name a machine's file holds that is not UTF-8 included
    (JSON writes its lone surrogates as escapes)."""
    if not isinstance(value, str) or value == '':
        raise StoreError(f'{what} {value!r} is not a name')
    return value


def _names_json(what, value):
    """VALUE, a list of names, as the tables of step 2's rules hold it:
    JSON text; a StoreError for anything but a list of names."""
    if not isinstance(value, list):
        raise StoreError(f'{what} {value!r} is not a list')
    for v in value:
        _named(what, v)
    return json.dumps(value)


def _rule_row(name, r):
    """R, a Rule, checked as step 2 gives it and rules() gives it back:
    compare_rules' answer (glibc_tree.Rules' rules for each state), and the
    rename and the spellings only where they can be."""
    _text('rule name', name)
    _one_of(f'{name}: trees', r.trees, RULE_TREES)
    _one_of(f'{name}: state', r.state, RULE_STATES)
    if r.why is not None:
        _text(f'{name}: why', r.why)
    if r.trees in ('old', 'new') and (r.state, r.why) != (
            'not compared', _no_file(name, r.trees)):
        raise StoreError(f'{name}: {r.state} with why {r.why!r}, and only '
                         f'the {r.trees} side has a file of that name')
    if r.every_rule not in (True, False):
        raise StoreError(f'{name}: every rule {r.every_rule!r}')
    chars = r.chars
    if chars is not None:
        if not isinstance(chars, (list, tuple)) or \
                not all(_is_count(c) for c in chars):
            raise StoreError(f'{name}: characters {chars!r}')
        chars = list(chars)
    ok = {'same': r.why is None and chars == [] and not r.every_rule,
          'differs': (r.why is None) != (chars is None),
          'not compared': r.why is not None and chars is None
          and not r.every_rule}[r.state]
    if not ok:
        raise StoreError(f'{name}: {r.state} with why {r.why!r}, '
                         f'characters {chars!r} and every rule '
                         f'{r.every_rule!r}')
    if r.renamed_to is not None:
        _text(f'{name}: renamed to', r.renamed_to)
        if r.trees != 'old':
            raise StoreError(f'{name}: renamed to {r.renamed_to!r}, '
                             f'and its file is in {r.trees!r}')
    if r.spellings is not None:
        if (r.trees, r.state) != ('new', 'not compared'):
            raise StoreError(f'{name}: spellings, and it is {r.state} '
                             f'in {r.trees!r}')
        _names_json(f'{name}: spellings', list(r.spellings))
    return r._replace(chars=chars, every_rule=bool(r.every_rule),
                      spellings=None if r.spellings is None
                      else list(r.spellings))


def _no_file(name, trees):
    """Why a file only the side TREES ('old' or 'new') holds was not
    compared, as compare_rules says it."""
    import glibc_locale_data as g
    return g.no_file(name, 'new' if trees == 'old' else 'old')


def _of_one_file(al, trees):
    """{alias: file} of the aliases of AL ((old, new), each side's {alias:
    locale}; None where step 2 wrote none) both sides give for one locale file
    both hold, TREES ({name: which trees hold a file of that name}): what
    compare_rules answers for one is what it answers for that file. Not an
    alias that names another file on each side, one only one side has, one
    whose file a side lacks, nor one spelled as a file, which is that file."""
    import glibc_locale_data as g
    if al is None:
        return {}
    out = {}
    for name in sorted(set(al[0]) & set(al[1])):
        files = {g.locale_source(side[name]) for side in al}
        if trees.get(name, 'neither') == 'neither' and len(files) == 1:
            file, = files
            if trees.get(file) == 'both':
                out[name] = file
    return out


def write_rules(path, given):
    """Step 2's rules, GIVEN, {name: Rule} for every name compare_rules
    answered (at least one: a compared corpus holds files), after its aliases
    (write_aliases); a name already written is refused. An alias of one file
    both sides hold (_of_one_file) gets no row: its answer is that file's,
    refused where it is not, and rules() gives it back. Nor is why a file only
    one side has was not compared (_no_file), refused where it is another.
    Read back, and refused where rules() does not give GIVEN whole."""
    if not given:
        raise StoreError('no rule to write')
    given = {name: _rule_row(name, r) for name, r in given.items()}
    same = _of_one_file(aliases(path), {n: r.trees for n, r in given.items()})
    for name, file in same.items():
        if given.get(name) != given[file]._replace(trees='neither'):
            raise StoreError(f'{name}: an alias of {file} on both sides, and '
                             + ('its answer is another' if name in given
                                else 'it has no answer'))
    rows = []
    for name, r in given.items():
        if name in same:
            continue
        rows.append((name, r.trees, r.state,
                     None if r.trees in ('old', 'new') else r.why,
                     None if r.chars is None else json.dumps(r.chars),
                     int(r.every_rule), r.renamed_to,
                     None if r.spellings is None else json.dumps(r.spellings)))
    _write(path, "step 2's rules", [(
        'INSERT INTO rule (name, trees, state, why, chars, every_rule, '
        'renamed_to, spellings) VALUES (?, ?, ?, ?, ?, ?, ?, ?)', rows)])
    back = rules(path)[0]
    if back != given:
        other = sorted(n for n in set(back) | set(given)
                       if back.get(n) != given.get(n))
        raise StoreError(f"{path}: step 2's rules of {', '.join(other[:5])} "
                         f'are not read back as they were written')


def write_rules_notes(path, unbuilt):
    """Once, after its rules' rows where it compared, what step 2 says
    of its rules besides each name's: what it adds under its list, the names
    of it no SUPPORTED lists (UNBUILT, a list of names; None where SUPPORTED
    is not read, two machines' files, and where it compared nothing, which
    the run's row says). Its row says step 2 got there. Its names that are
    not ASCII, the other note under its list, are drawn with the list
    (filter_lc_collate_changes.listed_drawn)."""
    u = None if unbuilt is None else _names_json('unbuilt', unbuilt)
    _write(path, "step 2's notes", [(
        'INSERT INTO rules_notes (id, unbuilt) VALUES (1, ?)', [(u,)])])


def rules(path):
    """({name: Rule}, RulesNotes or None) of what step 2 wrote of its
    rules into the run PATH holds, every name compare_rules answered for, each
    alias write_rules gave no row and each reason it left out put back: no
    notes where step 2 did not get there; a StoreError otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute(f'SELECT {", ".join(RULE_COLUMNS)} FROM rule '
                             'ORDER BY name').fetchall()
            notes = c.execute('SELECT unbuilt FROM rules_notes').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    out = {name: Rule(trees, state, _no_file(name, trees)
                      if trees in ('old', 'new') else why,
                      _back(chars), bool(every), renamed, _back(spellings))
           for name, trees, state, why, chars, every, renamed, spellings
           in rows}
    if out:
        same = _of_one_file(aliases(path),
                            {n: r.trees for n, r in out.items()})
        out.update({name: out[file]._replace(trees='neither')
                    for name, file in same.items()})
        out = {name: out[name] for name in sorted(out)}
    if not notes:
        return out, None
    (unbuilt,), = notes
    return out, RulesNotes(_back(unbuilt))


def _back(text):
    return None if text is None else json.loads(text)


Charmaps = collections.namedtuple('Charmaps', ['check', 'pairs', 'builds',
                                               'unsearched'])
Charmaps.__doc__ = """Step 2's character set check and its transliterations,
as the four tables hold them: check, {column: value} of `charmap_check`
but its id; pairs, [(old, new, added, removed, other)] in order, the
three sizes None where the pair could not be compared; builds, {part:
[{column: value} of `charmap_build` but part and pos]} for every part of
CHARMAP_PARTS and TRANSLIT_PARTS, in order; unsearched, [charmap] in
order."""

BUILD_KEYS = ('entry', 'source', 'old', 'new', 'codepoints', 'via', 'count',
              'why')


def _ints_json(what, value):
    if not isinstance(value, list) or not all(_is_count(v) for v in value):
        raise StoreError(f'{what} {value!r} is not a list of counts')
    return json.dumps(value)


def _charmap_build(part, b):
    """B, a build of PART, checked as `charmap_build` holds it."""
    if not isinstance(b, dict) or tuple(sorted(b)) != tuple(sorted(
            BUILD_KEYS)):
        raise StoreError(f'{part}: {b!r} is not a build')
    if b['entry'] is not None:
        _text(f'{part}: entry', b['entry'])
    for k in ('source', 'old', 'new'):
        _text(f'{part}: {k}', b[k])
    if b['why'] is not None:
        _text(f'{part}: why', b['why'])
    if b['count'] is not None and not _is_count(b['count']):
        raise StoreError(f'{part}: count {b["count"]!r}')
    if b['codepoints'] is not None:
        _ints_json(f'{part}: code points', b['codepoints'])
    if b['via'] is not None:
        _names_json(f'{part}: via', b['via'])
    has = {k: b[k] is not None for k in BUILD_KEYS}
    ok = {'listed': has['entry'] and has['codepoints'] and has['via']
          and not has['count'] and not has['why'],
          'distro': not has['entry'] and has['codepoints'] and has['via']
          and not has['count'] and not has['why'],
          'unsettled': has['why'] and not has['codepoints']
          and not has['via'] and not has['count'],
          'anyway': not has['codepoints'] and has['why'] != has['count']
          and has['via'] == has['count'],
          'translit listed': has['entry'] and has['codepoints']
          and has['via'] and has['count'] and not has['why'],
          'translit unsettled': has['entry'] and has['why']
          and not has['codepoints'] and not has['via']
          and not has['count'],
          'translit skipped': has['entry'] and not has['codepoints']
          and not has['via'] and has['why'] != has['count']}[part]
    if not ok:
        raise StoreError(f'{part}: {b!r}')
    return b


def _charmaps_rows(cm):
    """CM, a Charmaps, checked as the four tables hold it."""
    if not isinstance(cm, Charmaps):
        raise StoreError(f'{cm!r} is not the character set check')
    k = cm.check
    want = tuple(c for c in CHARMAP_CHECK_COLUMNS if c != 'id')
    if not isinstance(k, dict) or tuple(sorted(k)) != tuple(sorted(want)):
        raise StoreError(f'the check {k!r}')
    state = _one_of('the check', k['state'], CHARMAP_STATES)
    if k['why'] is not None:
        _text('why', k['why'])
    if k['builds'] is not None and not (_is_count(k['builds'])
                                        and k['builds'] > 0):
        raise StoreError(f'builds {k["builds"]!r}')
    if k['charmaps'] is not None:
        _names_json('charmaps', k['charmaps'])
    if k['not_compared'] is not None:
        _names_json('entries not compared', k['not_compared'])
    if k['translit'] is not None:
        _one_of('transliterations', k['translit'], TRANSLIT_STATES)
    for c in ('elements', 'translit_builds', 'changed', 'unmoved'):
        if k[c] is not None and not _is_count(k[c]):
            raise StoreError(f'{c} {k[c]!r}')
    for c in ('elements', 'unmoved'):
        if k[c] == 0:
            raise StoreError(f'{c} 0')
    has = {c: k[c] is not None for c in want}
    ok = {'compared': not has['why'] and has['builds'] and has['charmaps']
          and has['not_compared'] and has['translit'],
          'not run': not has['builds'] and not has['charmaps']
          and has['not_compared'] and not has['translit'],
          'nothing': not any(has[c] for c in (
              'why', 'builds', 'charmaps', 'not_compared', 'translit'))}[state]
    ok = ok and has['elements'] == has['translit_builds'] == has['changed'] \
        and not (has['elements'] and has['unmoved']) \
        and (k['translit'] == 'compared'
             or not (has['elements'] or has['unmoved']))
    if not ok:
        raise StoreError(f'the check {k!r}')
    if not isinstance(cm.pairs, list):
        raise StoreError(f'pairs {cm.pairs!r}')
    seen = set()
    for p in cm.pairs:
        if not (isinstance(p, tuple) and len(p) == 5):
            raise StoreError(f'pair {p!r}')
        _text('pair old', p[0])
        _text('pair new', p[1])
        sizes = p[2:]
        if not (all(s is None for s in sizes)
                or all(_is_count(s) for s in sizes)):
            raise StoreError(f'pair {p!r}')
        if p[:2] in seen:
            raise StoreError(f'the pair {p[:2]!r} twice')
        seen.add(p[:2])
    if not (isinstance(cm.builds, dict)
            and tuple(sorted(cm.builds)) == tuple(sorted(
                CHARMAP_PARTS + TRANSLIT_PARTS))):
        raise StoreError(f'builds {cm.builds!r}')
    for part, rows in cm.builds.items():
        if not isinstance(rows, list):
            raise StoreError(f'{part} {rows!r}')
        for b in rows:
            _charmap_build(part, b)
    if not isinstance(cm.unsearched, list):
        raise StoreError(f'unsearched {cm.unsearched!r}')
    for u in cm.unsearched:
        _text('unsearched charmap', u)
    if state != 'compared' and (cm.pairs or cm.unsearched or any(
            cm.builds.values())):
        raise StoreError(f'the check {state}, with pairs, builds or '
                         f'charmaps unsearched')
    if k['translit'] != 'compared' and any(
            cm.builds[p] for p in TRANSLIT_PARTS):
        raise StoreError(f'transliterations {k["translit"]!r}, '
                         f'with builds')
    return cm


def write_charmaps(path, cm):
    """Once, where step 2 got to its character set check, what it found
    of it and of the transliterations, CM, a Charmaps; written twice is
    refused."""
    cm = _charmaps_rows(cm)
    k = cm.check
    j = lambda v, f: None if v is None else f('', v)
    check = (k['state'], k['why'], k['builds'],
             j(k['charmaps'], _names_json), j(k['not_compared'], _names_json),
             k['translit'], k['elements'], k['translit_builds'],
             k['changed'], k['unmoved'])
    builds = []
    for part in CHARMAP_PARTS + TRANSLIT_PARTS:
        for pos, b in enumerate(cm.builds[part]):
            builds.append((part, pos, b['entry'], b['source'], b['old'],
                           b['new'], j(b['codepoints'], _ints_json),
                           j(b['via'], _names_json), b['count'], b['why']))
    _write(path, "step 2's character set check", [
        ('INSERT INTO charmap_check (id, state, why, builds, charmaps, '
         'not_compared, translit, elements, translit_builds, changed, '
         'unmoved) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', [check]),
        ('INSERT INTO charmap_pair (pos, old, new, added, removed, other) '
         'VALUES (?, ?, ?, ?, ?, ?)',
         [(i,) + p for i, p in enumerate(cm.pairs)]),
        ('INSERT INTO charmap_build (part, pos, entry, source, old, new, '
         'codepoints, via, count, why) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
         builds),
        ('INSERT INTO charmap_unsearched (pos, charmap) VALUES (?, ?)',
         list(enumerate(cm.unsearched)))])


def charmaps(path):
    """The Charmaps of what step 2 wrote of its character set check into
    the run PATH holds; None where step 2 did not get there; a StoreError
    otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            check = c.execute(
                f'SELECT {", ".join(CHARMAP_CHECK_COLUMNS)} '
                f'FROM charmap_check').fetchall()
            pairs = c.execute(
                f'SELECT {", ".join(CHARMAP_PAIR_COLUMNS)} FROM charmap_pair '
                f'ORDER BY pos').fetchall()
            builds = c.execute(
                f'SELECT {", ".join(CHARMAP_BUILD_COLUMNS)} '
                f'FROM charmap_build ORDER BY part, pos').fetchall()
            unsearched = c.execute(
                f'SELECT {", ".join(CHARMAP_UNSEARCHED_COLUMNS)} '
                f'FROM charmap_unsearched ORDER BY pos').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    if not check:
        return None
    k = dict(zip(CHARMAP_CHECK_COLUMNS, check[0]))
    del k['id']
    for c in ('charmaps', 'not_compared'):
        k[c] = _back(k[c])
    out = {part: [] for part in CHARMAP_PARTS + TRANSLIT_PARTS}
    for row in builds:
        b = dict(zip(CHARMAP_BUILD_COLUMNS, row))
        part = b.pop('part')
        del b['pos']
        for c in ('codepoints', 'via'):
            b[c] = _back(b[c])
        out[part].append(b)
    return Charmaps(k, [tuple(r[1:]) for r in pairs], out,
                    [charmap for _, charmap in unsearched])


def _empty(c, table, path, what):
    """Refuse a second write: TABLE holds rows already."""
    if c.execute(f'SELECT count(*) FROM {table}').fetchone()[0]:
        c.execute('ROLLBACK')
        raise StoreError(f'{path}: {what} written already')


def _alias_rows(aliases):
    """ALIASES, the two sides' maps (old, new), each {alias: locale}, as
    the table holds them: two maps, none empty (glibc_locale_data.
    locale_aliases refuses a file with none), every name and target a
    name."""
    if not (isinstance(aliases, (list, tuple)) and len(aliases) == 2):
        raise StoreError(f'aliases {aliases!r} are not two sides\'')
    rows = []
    for side, al in zip(SIDES, aliases):
        if not isinstance(al, dict) or not al:
            raise StoreError(f'the {side} side\'s aliases {al!r}')
        for name, target in al.items():
            _text(f'{side} alias', name)
            _text(f'{side} alias {name}: locale', target)
            rows.append((side, name, target))
    return rows


def write_aliases(path, aliases):
    """Once, where step 2 compared, each side's locale.alias as it read
    it, ALIASES (old, new), each {alias: locale}."""
    rows = _alias_rows(aliases)
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            _empty(c, 'alias', path, "step 2's aliases")
            c.executemany('INSERT INTO alias (side, name, target) '
                          'VALUES (?, ?, ?)', rows)
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write step 2\'s aliases: {e}')


def aliases(path):
    """(old, new), each side's {alias: locale} step 2 wrote into the run
    PATH holds; None where it wrote none; a StoreError otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute('SELECT side, name, target FROM alias '
                             'ORDER BY side, name').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    if not rows:
        return None
    out = {side: {} for side in SIDES}
    for side, name, target in rows:
        out[side][name] = target
    return out['old'], out['new']


def _measured_name(what, name):
    """NAME, a name `locale -a` gave or an encoding measured with it, as
    step 11's tables hold it: its bytes (a name not UTF-8 is read with
    surrogateescape, as locale_order writes it)."""
    if not isinstance(name, str) or name == '':
        raise StoreError(f'{what} {name!r} is not a name')
    try:
        return name.encode('utf-8', 'surrogateescape')
    except UnicodeEncodeError:
        raise StoreError(f'{what} {name!r} is no name `locale -a` gives')


def _side_names(verdicts):
    """(old, new), the names measured on each machine, sorted, drawn from
    VERDICTS ({name: (verdict, basis)}): the old machine holds every
    locale but those only on the new one, the new machine every locale
    but those only on the old one."""
    return (sorted(n for n, (v, _) in verdicts.items() if v != 'only new'),
            sorted(n for n, (v, _) in verdicts.items() if v != 'only old'))


def _traced_rows(names, untraced):
    """UNTRACED, (old, new), each {name: why} of the names that machine
    could not trace to its charmap, as the table holds them, held to
    NAMES, (old, new), the names measured on each machine: two sides,
    each untraced name one measured there with a reason."""
    if not (isinstance(names, (list, tuple)) and len(names) == 2
            and isinstance(untraced, (list, tuple)) and len(untraced) == 2):
        raise StoreError(f'measured names {names!r} and untraced '
                         f'{untraced!r} are not two sides\'')
    rows = []
    for side, got, un in zip(SIDES, names, untraced):
        if not isinstance(got, (list, tuple)) or not got:
            raise StoreError(f'the {side} machine measured {got!r}')
        if not isinstance(un, dict):
            raise StoreError(f'the {side} machine untraced {un!r}')
        if len(set(got)) != len(got):
            raise StoreError(f'the {side} machine measured a name '
                             f'twice')
        stray = sorted(set(un) - set(got))
        if stray:
            raise StoreError(f'the {side} machine could not trace '
                             f'{stray[:3]!r}, which it did not measure')
        for name in got:
            _measured_name(f'{side} measured', name)
        for name, why in un.items():
            _text(f'{side} {name!r}: why untraced', why)
        rows.append((side, json.dumps(un, sort_keys=True)))
    return rows


def write_traced(path, names, untraced):
    """Once, where step 2 compared two machines' files: UNTRACED, (old,
    new), each {name: why} of the names that machine could not trace to
    its charmap where step 2 said so (names_untraced), else {}; NAMES,
    (old, new), the names step 2 read of each machine (its measurement),
    must be those step 11 wrote (step11), whose verdicts are drawn as each
    machine's names."""
    rows = _traced_rows(names, untraced)
    got = step11(path)
    if got is None:
        raise StoreError(f'{path}: step 2 read names measured, and step 11 '
                         f'wrote no verdicts')
    drawn = _side_names(got[1])
    for side, mine, its in zip(SIDES, names, drawn):
        if sorted(mine) != its:
            extra = sorted(set(mine) - set(its))
            gone = sorted(set(its) - set(mine))
            raise StoreError(
                f'{path}: step 2 read on the {side} machine '
                + (f'{extra[:3]!r}, which step 11 did not' if extra else
                   f'none of {gone[:3]!r}, which step 11 measured'))
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            _empty(c, 'traced', path, "the names not traced")
            c.executemany('INSERT INTO traced (side, untraced) '
                          'VALUES (?, ?)', rows)
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write the names not traced: '
                             f'{e}')


def measured(path):
    """((old, new), (old, new)): the names measured on each machine, sorted,
    drawn from step 11's verdicts (step11), and each {name: why} of those it
    could not trace to its charmap, as step 2 wrote them into the run PATH
    holds; None where step 2 wrote none; a StoreError otherwise, and where
    step 2 wrote them and step 11 wrote no verdicts."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute('SELECT side, untraced FROM traced').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    if not rows:
        return None
    un = {side: json.loads(text) for side, text in rows}
    s11 = step11(path)
    if s11 is None:
        raise StoreError(f'{path}: step 2 wrote the names not traced, and '
                         f'step 11 wrote no verdicts')
    return _side_names(s11[1]), (un['old'], un['new'])


def _verdict_rows(verdicts):
    """VERDICTS, {name: (verdict, basis)}, as the table holds them: each
    name a name `locale -a` gives, each pair one of VERDICT_BASES (none
    changed: a changed locale is a row of change_locale), a firm locale
    built in exactly when it is C or POSIX."""
    if not isinstance(verdicts, dict):
        raise StoreError(f'step 11 gave the verdicts {verdicts!r}')
    rows = []
    for name, got in verdicts.items():
        b = _measured_name('verdict of', name)
        if not (isinstance(got, (list, tuple))
                and tuple(got) in VERDICT_BASES):
            raise StoreError(f'step 11 gave {name!r} the verdict '
                             f'{got!r}, which is none of VERDICT_BASES')
        if got[0] == 'firm' and (got[1] == 'built in') != (b in BUILT_IN):
            raise StoreError(f'step 11 gave {name!r} the verdict '
                             f'{tuple(got)!r}')
        rows.append((b, got[0], got[1]))
    return rows


def _codesets(verdicts, codesets):
    """{name: bytes} of CODESETS, {name: the old machine's encoding of it,
    'unknown' where not read}, which must hold exactly the locales of
    VERDICTS that machine holds: all but those only on the new one."""
    held = {n for n, (v, _) in verdicts.items() if v != 'only new'}
    if not isinstance(codesets, dict) or set(codesets) != held:
        raise StoreError('step 11 gave the encodings of the old machine '
                         f'{codesets!r}, not one for each of its locales')
    return {n: _measured_name(f'{n!r} old codeset', cs)
            for n, cs in codesets.items()}


def _step11_rows(sides):
    """SIDES, (old, new), each (glibc version, build or None, measurement's
    sha256), as the table holds them."""
    if not (isinstance(sides, (list, tuple)) and len(sides) == 2):
        raise StoreError(f'step 11 gave the machines {sides!r}')
    rows = []
    for side, got in zip(SIDES, sides):
        if not (isinstance(got, (list, tuple)) and len(got) == 3):
            raise StoreError(f'step 11 gave the {side} machine '
                             f'{got!r}')
        version, build, sha = got
        _text(f'{side} machine glibc version', version)
        if build is not None:
            _text(f'{side} machine build', build)
        if not _is_hex(sha, 64):
            raise StoreError(f'the {side} measurement sha256 {sha!r} '
                             f'is not 64 lowercase hex')
        rows.append((side, version, build, sha))
    return rows


def _compact(what, value):
    """VALUE, an object, as compact JSON text, its keys in order."""
    if not isinstance(value, dict):
        raise StoreError(f'{what} {value!r} is not an object')
    try:
        return json.dumps(value, sort_keys=True, separators=(',', ':'))
    except (TypeError, ValueError) as e:
        raise StoreError(f'{what} {value!r} is not JSON: {e}')


def _group_rows(groups, verdicts):
    """GROUPS, step 11's groups of what changed (locale_order.stored_groups),
    as the four tables hold them: a list, each group with its keys
    (GROUP_KEYS), at least one locale, none in two groups nor with a verdict of
    VERDICTS (one verdict per locale), its sort table and each finding an
    object, each finding of a kind of FINDING_KINDS, and each run that moved
    its two strings, the one its first is tested against and a sign, none in a
    group its sort table alone found."""
    if not isinstance(groups, list):
        raise StoreError(f'step 11 gave the groups {groups!r}')
    grows, lrows, mrows, frows, seen = [], [], [], [], set()
    for k, g in enumerate(groups):
        w = f'group {k}'
        if not isinstance(g, dict) or sorted(g) != sorted(GROUP_KEYS):
            raise StoreError(f'{w} is {g!r}')
        if not (isinstance(g['locales'], dict) and g['locales']):
            raise StoreError(f'{w}: its locales are {g["locales"]!r}')
        table = _compact(f'{w}: sort table', g['sort_table'])
        if not isinstance(g['moved'], list) or (g['moved'] and g[
                'sort_table'].get('step11', 'changed') != 'changed'):
            raise StoreError(f'{w}: what moved is {g["moved"]!r}, its sort '
                             f'table {table}')
        if not isinstance(g['findings'], list):
            raise StoreError(f'{w}: its findings are {g["findings"]!r}')
        grows.append((k, table))
        for p, r in enumerate(g['moved']):
            if not (isinstance(r, (list, tuple)) and len(r) == 4):
                raise StoreError(f'{w}: the run {p} that moved is {r!r}')
            for what, x in zip(('first', 'last', 'against'), r):
                _text(f'{w}: the {what} string of the run {p}', x)
            _one_of(f'{w}: before, of the run {p}', r[3], SIGNS)
            mrows.append((k, p, *r))
        for name, e in g['locales'].items():
            b = _measured_name(f'{w}: locale', name)
            if name in seen or name in verdicts:
                raise StoreError(f'{w}: {name!r} has another verdict '
                                 'already')
            seen.add(name)
            if not (isinstance(e, dict) and sorted(e) == ['codeset']
                    and isinstance(e['codeset'], dict)
                    and sorted(e['codeset']) == ['new', 'old']):
                raise StoreError(f'{w}: {name!r} is {e!r}')
            lrows.append((b, k, *(
                _measured_name(f'{w}: {name!r} {side} codeset',
                               e['codeset'][side]) for side in SIDES)))
        for p, x in enumerate(g['findings']):
            if not isinstance(x, dict):
                raise StoreError(f'{w}: finding {p} is {x!r}')
            _one_of(f'{w}: finding {p} kind', x.get('kind'), FINDING_KINDS)
            frows.append((k, p, x['kind'], _compact(
                f'{w}: finding {p}',
                {a: v for a, v in x.items() if a != 'kind'})))
    return grows, lrows, mrows, frows


def _in_part_rows(in_part):
    """IN_PART (locale_order.in_part_groups) as its two tables hold it: the
    locales of each charmap of a machine, and its sequences, at least one of
    each; the tables' keys refuse a locale of two charmaps of one machine and
    a sequence twice."""
    lrows, qrows = [], []
    for g in in_part:
        w = f'measured in part, {g["side"]!r} {g["charmap"]!r}'
        _one_of(f'{w}: the machine', g['side'], SIDES)
        _text(f'{w}: the charmap', g['charmap'])
        if not (g['names'] and g['sequences']):
            raise StoreError(f'{w}: no locale or no sequence')
        for x in g['sequences']:
            _text(f'{w}: a sequence', x)
        lrows += [(_measured_name(f'{w}: locale', name), g['side'],
                   g['charmap']) for name in g['names']]
        qrows += [(g['side'], g['charmap'], x) for x in g['sequences']]
    return lrows, qrows


def _not_compared_rows(not_compared):
    """NOT_COMPARED (locale_order.table_verdicts' findings) as its two
    tables hold it: each reason once, by its place, with whether it is a check
    of a table that is the same on both machines; and each of its
    locales, at least one, which the table's key refuses under two
    reasons."""
    rrows, nrows = [], []
    for k, g in enumerate(not_compared):
        w = f'not compared by the sort tables, reason {k}'
        _text(w, g['why'])
        if not isinstance(g['same_items'], bool) or not g['names']:
            raise StoreError(f'{w} is {g!r}')
        rrows.append((k, g['why'], int(g['same_items'])))
        nrows += [(_measured_name(f'{w}: locale', name), k)
                  for name in g['names']]
    return rrows, nrows


def _part_rows(parts):
    """PARTS, {part: object}, each check part as the table holds it:
    every part of CHECK_PARTS, each an object less its keys drawn
    (CHECK_DRAWN), and a control whose 'not in the file' is drawn."""
    if not (isinstance(parts, dict) and sorted(parts) == sorted(CHECK_PARTS)):
        gave = sorted(parts) if isinstance(parts, dict) else parts
        raise StoreError(f'step 11 gave the check parts {gave!r}')
    rows = []
    for part in CHECK_PARTS:
        p = parts[part]
        data = _compact(f'the check part {part}', p)
        drawn = [k for k in CHECK_DRAWN.get(part, ()) if k in p]
        if drawn:
            raise StoreError(f'the check part {part} holds {drawn}, '
                             'which are drawn')
        rows.append((part, data))
    c = parts['control']
    if not (isinstance(c, dict) and sorted(c) == sorted(SIDES)):
        raise StoreError(f'the control is {c!r}')
    for side in SIDES:
        if not (isinstance(c[side], dict)
                and set(c[side]) <= {'C', 'POSIX'}):
            raise StoreError(f'the control of {side} is {c[side]!r}')
        for name, x in c[side].items():
            if not isinstance(x, dict):
                raise StoreError(f'the control of {name} on {side} '
                                 f'is {x!r}')
            _one_of(f'the control of {name} on {side}',
                    x.get('state'), CONTROL_STORED)
    return rows


def _line_rows(lines, parts, bangs, verdicts):
    """LINES, {name: (its line of the character rules, its line of
    upper(), lower() and ILIKE)}, as the table holds them: where either
    part has lines (PARTS), a row for each locale on both machines
    (VERDICTS, {name: (verdict, basis)}, the changed ones CHANGED), none
    otherwise; each line one the table takes, NULL exactly where
    locale_order.drawn_lines draws it from the rest, step 11's `!!` (BANGS)
    among it, or its part has none."""
    import locale_order
    both = sorted(n for n, (v, _) in verdicts.items()
                  if v not in ('only old', 'only new'))
    if not isinstance(lines, dict):
        raise StoreError(f'step 11 gave the lines {lines!r}')
    want = both if ('character_groups' in parts['ctype']
                    or 'rows' in parts['postgres_use']) else []
    if sorted(lines) != want:
        raise StoreError(f'step 11 gave a line to '
                         f'{len(lines)} locale(s), not to the {len(want)} '
                         'on both machines')
    left_out = _left_out(parts['postgres_use'])
    if not left_out <= set(want):
        raise StoreError(f'step 11 left out '
                         f'{sorted(left_out - set(want))[:5]}, of no line')
    rows = []
    for name in want:
        got = lines[name]
        if not (isinstance(got, (list, tuple)) and len(got) == 2):
            raise StoreError(f'the lines of {name!r} are {got!r}')
        for what, x, held in (
                ('the character rules', got[0], CTYPE_STORED),
                ('upper(), lower() and ILIKE', got[1], USE_STORED)):
            if x is not None:
                _one_of(f'{what} of {name!r}', x, held)
        if got[1] == 'left out' and 'left_out' in parts['postgres_use']:
            raise StoreError(f'upper(), lower() and ILIKE of '
                             f'{name!r} are left out, and the list of '
                             'those left out does not name it')
        rows.append((_measured_name('line of', name), *got))
    try:
        locale_order.drawn_lines(parts, lines, bangs, verdicts)
    except (LookupError, TypeError, ValueError) as e:
        raise StoreError(f'the lines of the locales: {e}')
    return rows


def _left_out(use):
    """The names of USE's list of the locales left out (locale_order.
    use_texts' left_out, where upper(), lower() and ILIKE are checked
    wholly: by encoding, each name once), a set; empty where it has
    none."""
    groups = use.get('left_out', [])
    if not (isinstance(groups, list)
            and all(isinstance(g, dict) and isinstance(g.get('names'), list)
                    and all(isinstance(n, str) and n for n in g['names'])
                    for g in groups)):
        raise StoreError(f'postgres_use.left_out is {groups!r}')
    names = [n for g in groups for n in g['names']]
    if len(set(names)) != len(names):
        raise StoreError('postgres_use.left_out names a locale '
                         'twice')
    return set(names)


def _sql_rows(sql, ngroups, nctype):
    """SQL, what step 11's SQL files test that nothing else tells
    (locale_order.SqlFacts), or None where it was not asked for them, as the
    four tables hold it: each test of a sort table of one of NGROUPS groups, by
    its place; the bytes of each character of an encoding; and initcap()'s two
    answers of each character of one of NCTYPE groups of the character
    rules."""
    if sql is None:
        return ('not asked',), [], [], []
    trows, brows, irows = [], [], []
    for what, keys, n in (('what changed', list(sql.tests), ngroups),
                          ('the character rules', [k for k, _ in sql.initcap],
                           nctype)):
        none = sorted(set(keys) - set(range(n)))
        if none:
            raise StoreError(f'the SQL files test the groups {none} of '
                             f'{what}, which has {n}')
    for k, tests in sorted(sql.tests.items()):
        for pos, (a, b, before) in enumerate(tests):
            w = f'the test {pos} of the sort table of group {k}'
            _text(w, a)
            _text(w, b)
            trows.append((k, pos, a, b, _one_of(w, before, SIGNS)))
    for (codeset, char), raw in sorted(sql.raw.items()):
        w = 'the bytes of a character'
        brows.append(tuple(_text(w, x) for x in (codeset, char, raw)))
    for (k, char), answers in sorted(sql.initcap.items()):
        w = f'initcap() of a character of group {k}'
        irows.append((k, *(_text(w, x) for x in (char, *answers))))
    return ('written',), trows, brows, irows


def _stored_rows(stored, bangs, verdicts):
    """STORED, {'parts', 'lines'} (locale_order.stored_checks), as the two
    tables hold it (_part_rows, _line_rows)."""
    if not (isinstance(stored, dict) and sorted(stored) == ['lines', 'parts']):
        raise StoreError(f'step 11 gave the checks {stored!r}')
    return (_part_rows(stored['parts']),
            _line_rows(stored['lines'], stored['parts'], bangs, verdicts))


def _bang_rows(bangs):
    """BANGS, [(kind, data)], the `!!` write_step11 is given, in the order step
    11 prints them, as `warning` holds them: each kind a
    name, its data an object (what of it no other table holds,
    report_data.stored11) as compact JSON with its keys in their order,
    in which they are drawn back."""
    if not isinstance(bangs, (list, tuple)):
        raise StoreError(f'step 11 gave the `!!` {bangs!r}')
    rows = []
    for pos, b in enumerate(bangs):
        if not (isinstance(b, (list, tuple)) and len(b) == 2):
            raise StoreError(f'`!!` {pos} is {b!r}')
        kind, data = b
        _text(f'the kind of `!!` {pos}', kind)
        if not isinstance(data, dict):
            raise StoreError(f'`!!` {pos}, {kind}: data {data!r} is '
                             'not an object')
        try:
            stored = json.dumps(data, separators=(',', ':'))
        except (TypeError, ValueError) as e:
            raise StoreError(f'`!!` {pos}, {kind}: data {data!r} is '
                             f'not JSON: {e}')
        rows.append((11, pos, kind, stored))
    return rows


def write_step11(path, sides, verdicts, codesets, groups, checks, bangs,
                 encoding, in_part, not_compared, sql):
    """Once, before step 11 prints its report: SIDES, (old, new), each
    machine's glibc version and build and the measurement's sha256;
    VERDICTS, {name: (verdict, basis)}, step 11's verdict for each locale
    of either machine but the changed ones and what decided it
    (VERDICT_BASES); CODESETS, the old machine's encoding of each of those
    it holds (_codesets); GROUPS, its groups of what changed
    (locale_order.stored_groups), whose locales are the changed ones; CHECKS,
    its checks beside the order, as locale_order.stored_checks gives them
    (_stored_rows); BANGS, its `!!` in the order it prints them, but those its
    machines alone decide, each (kind, what of its data no
    other table holds) (_bang_rows); ENCODING, that of the output it
    prints its report to, as Python names it, which decides the characters
    shown beside their code points (locale_order.glyph); and, whole, what two
    `!!` give in part: IN_PART, the sequences not measured (_in_part_rows),
    and NOT_COMPARED, the locales their sort tables did not compare
    (_not_compared_rows); and SQL, what its SQL files test that nothing else
    tells, None where it was not asked for them (_sql_rows). At least one
    locale."""
    srows = _step11_rows(sides)
    vrows = _verdict_rows(verdicts)
    old = _codesets(verdicts, codesets)
    vrows = [(b, v, basis, old.get(name)) for name, (b, v, basis)
             in zip(verdicts, vrows)]
    grows, lrows, mrows, frows = _group_rows(groups, verdicts)
    every = dict(verdicts)
    every.update((name, CHANGED) for g in groups for name in g['locales'])
    wrows = _bang_rows(bangs)
    prows, crows = _stored_rows(checks, bangs, every)
    qrow, ttrows, cbrows, icrows = _sql_rows(sql, len(groups), len(
        checks['parts']['ctype'].get('character_groups', ())))
    ilrows, iqrows = _in_part_rows(in_part)
    trows, nrows = _not_compared_rows(not_compared)
    _text("the encoding of step 11's output", encoding)
    if not vrows and not lrows:
        raise StoreError('step 11 gave no locale')
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            # Every table of step 11 is written here, together: the
            # machines' rows say whether they were.
            _empty(c, 'step11', path, "step 11's machines")
            c.executemany('INSERT INTO step11 (side, version, build, '
                          'measurement_sha256) VALUES (?, ?, ?, ?)', srows)
            c.executemany('INSERT INTO verdict (name, verdict, basis, '
                          'codeset_old) VALUES (?, ?, ?, ?)', vrows)
            c.executemany('INSERT INTO change_group (grp, sort_table) '
                          'VALUES (?, ?)', grows)
            c.executemany('INSERT INTO change_locale (name, grp, '
                          'codeset_old, codeset_new) '
                          'VALUES (?, ?, ?, ?)', lrows)
            c.executemany('INSERT INTO change_moved (grp, pos, first, last, '
                          'against, before) VALUES (?, ?, ?, ?, ?, ?)', mrows)
            c.executemany('INSERT INTO change_finding (grp, pos, kind, '
                          'data) VALUES (?, ?, ?, ?)', frows)
            c.executemany('INSERT INTO in_part_locale (name, side, charmap) '
                          'VALUES (?, ?, ?)', ilrows)
            c.executemany('INSERT INTO in_part_sequence (side, charmap, '
                          'sequence) VALUES (?, ?, ?)', iqrows)
            c.executemany('INSERT INTO table_reason (id, why, same_items) '
                          'VALUES (?, ?, ?)', trows)
            c.executemany('INSERT INTO table_not_compared (name, reason) '
                          'VALUES (?, ?)', nrows)
            c.executemany('INSERT INTO check_part (part, data) '
                          'VALUES (?, ?)', prows)
            c.executemany('INSERT INTO check_line (name, ctype_line, '
                          'use_line) VALUES (?, ?, ?)', crows)
            c.execute('INSERT INTO step11_output (id, encoding) '
                      'VALUES (1, ?)', (encoding,))
            c.execute('INSERT INTO sql_state (id, state) VALUES (1, ?)',
                      qrow)
            c.executemany('INSERT INTO table_test (grp, pos, a, b, before) '
                          'VALUES (?, ?, ?, ?, ?)', ttrows)
            c.executemany('INSERT INTO charmap_byte (codeset, code_point, '
                          'bytes) VALUES (?, ?, ?)', cbrows)
            c.executemany('INSERT INTO ctype_initcap (grp, code_point, old, '
                          'new) VALUES (?, ?, ?, ?)', icrows)
            c.executemany('INSERT INTO warning (step, pos, kind, data) '
                          'VALUES (?, ?, ?, ?)', wrows)
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write what step 11 found: {e}')


def remove_step11(path):
    """Every row step 11 wrote into the run PATH holds (write_step11), gone:
    what a comparison that gives up after it wrote them leaves."""
    tables = [re.search(r'CREATE TABLE (\w+)', x)[1] for x in STEP11_SCHEMA]
    _write(path, "that step 11's rows are gone",
           [(f'DELETE FROM {t}', [()]) for t in tables]
           + [('DELETE FROM warning WHERE step = 11', [()])])


Step11 = collections.namedtuple('Step11', ['version', 'build',
                                           'measurement_sha256'])


def step11(path):
    """((old, new), {name: (verdict, basis)}): each machine of step 11's
    measurements (Step11) and step 11's verdict for each locale of
    either machine (a changed one's, CHANGED, from its row of
    change_locale), as step 11 wrote them into the run PATH holds; None
    where it wrote none; a StoreError otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            srows = c.execute('SELECT side, version, build, '
                              'measurement_sha256 FROM step11').fetchall()
            vrows = c.execute('SELECT name, verdict, basis FROM verdict '
                              'ORDER BY name').fetchall()
            crows = c.execute('SELECT name FROM change_locale '
                              'ORDER BY name').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    if not srows:
        return None
    by = {side: Step11(*machine) for side, *machine in srows}
    verdicts = {b.decode('utf-8', 'surrogateescape'): (v, basis)
                for b, v, basis in vrows}
    verdicts.update((b.decode('utf-8', 'surrogateescape'), CHANGED)
                    for b, in crows)
    return (by['old'], by['new']), verdicts


def old_codesets(path):
    """{locale: the old machine's encoding of it, 'unknown' where not read},
    of every locale that machine holds, the changed ones (their rows of
    change_locale) and the others (`verdict`) alike, as step 11 wrote them
    into the run PATH holds. None where step 11 wrote no machines (step11); a
    StoreError where step11 refuses the run or the tables cannot be read."""
    if step11(path) is None:
        return None
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute('SELECT name, codeset_old FROM verdict WHERE '
                             'codeset_old IS NOT NULL UNION ALL SELECT name, '
                             'codeset_old FROM change_locale '
                             'ORDER BY name').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    return {b.decode('utf-8', 'surrogateescape'):
            cs.decode('utf-8', 'surrogateescape') for b, cs in rows}


def step11_groups(path):
    """Step 11's groups of what changed, from the rows it wrote into the run
    PATH holds (write_step11), as stored_groups gives them, with what
    locale_order.drawn_groups gives back of the rest, which every reader takes
    from here. Each is a dict with its keys in the order of their
    names, the groups in their order and each group's locales in the order of
    their names. None where step 11 wrote no machines (step11); a StoreError
    otherwise."""
    import locale_order
    if step11(path) is None:
        return None
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            grows = c.execute('SELECT sort_table FROM change_group '
                              'ORDER BY grp').fetchall()
            lrows = c.execute('SELECT name, grp, codeset_old, codeset_new '
                              'FROM change_locale ORDER BY name').fetchall()
            mrows = c.execute('SELECT grp, pos, first, last, against, before '
                              'FROM change_moved ORDER BY grp, pos').fetchall()
            frows = c.execute('SELECT grp, pos, kind, data FROM '
                              'change_finding ORDER BY grp, pos').fetchall()
            nrows = c.execute('SELECT name FROM '
                              'table_not_compared').fetchall()
            not_used, = c.execute(
                "SELECT count(*) FROM warning WHERE step = 11 AND "
                "kind = 'tables_not_used'").fetchone()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    groups = [{'findings': [], 'locales': {}, 'moved': [],
               'sort_table': json.loads(st)} for st, in grows]
    named = {}
    for b, k, *parts in lrows:
        co, cn = (x.decode('utf-8', 'surrogateescape') for x in parts)
        named[b.decode('utf-8', 'surrogateescape')] = (k, {
            'codeset': {'new': cn, 'old': co}})
    for name in sorted(named):
        k, e = named[name]
        groups[k]['locales'][name] = e
    for k, _, *run in mrows:
        groups[k]['moved'].append(run)
    for k, _, kind, data in frows:
        groups[k]['findings'].append({**json.loads(data), 'kind': kind})
    try:
        return locale_order.drawn_groups(
            groups, {b.decode('utf-8', 'surrogateescape') for b, in nrows},
            bool(not_used))
    except (LookupError, TypeError, ValueError) as e:
        raise StoreError(f'{path}: what changed cannot be drawn from the rows '
                         f'of step 11: {e!r}')


def step11_beside(path):
    """(in part, not compared): what two `!!` of step 11 give in part, whole,
    as it wrote them into the run PATH holds (write_step11), in the form it
    gave them (locale_order.in_part_groups; table_verdicts' findings, the
    reasons in their order). None where step 11 wrote no machines (step11); a
    StoreError where step11 refuses the run or the tables cannot be read."""
    if step11(path) is None:
        return None
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            lrows = c.execute('SELECT side, charmap, name FROM '
                              'in_part_locale').fetchall()
            qrows = c.execute('SELECT side, charmap, sequence FROM '
                              'in_part_sequence ORDER BY sequence').fetchall()
            trows = c.execute('SELECT id, why, same_items FROM table_reason '
                              'ORDER BY id').fetchall()
            nrows = c.execute('SELECT name, reason FROM '
                              'table_not_compared').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')

    def names(rows):
        return sorted(b.decode('utf-8', 'surrogateescape') for b in rows)
    return ([{'side': side, 'charmap': charmap,
              'names': names(b for s, m, b in lrows if (s, m) == key),
              'sequences': [x for s, m, x in qrows if (s, m) == key]}
             for key in sorted({r[:2] for r in lrows})
             for side, charmap in [key]],
            [{'why': why, 'names': names(b for b, r in nrows if r == k),
              'same_items': bool(same)} for k, why, same in trows])


def step11_checks(path):
    """Step 11's checks beside the order as it wrote them into the run PATH
    holds (write_step11), in the form it gave them (_stored_rows: {'parts',
    'lines'}), with what locale_order.drawn_checks gives back of the rest,
    which every reader takes from here. None where step 11 wrote no machines
    (step11); a StoreError where step11 refuses the run, the tables cannot be
    read or the checks cannot be drawn."""
    import locale_order
    s11 = step11(path)
    if s11 is None:
        return None
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            prows = c.execute('SELECT part, data FROM check_part').fetchall()
            lrows = c.execute('SELECT name, ctype_line, use_line FROM '
                              'check_line ORDER BY name').fetchall()
            wrows = c.execute('SELECT kind, data FROM warning WHERE '
                              'step = 11 ORDER BY pos').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    try:
        return locale_order.drawn_checks(
            {p: json.loads(d) for p, d in prows},
            {b.decode('utf-8', 'surrogateescape'): (ctype, use)
             for b, ctype, use in lrows},
            [(kind, json.loads(d)) for kind, d in wrows], s11[1])
    except (LookupError, TypeError, ValueError) as e:
        raise StoreError(f'{path}: the checks cannot be drawn from the rows '
                         f'of step 11: {e!r}')


def step11_sql(path):
    """(whether step 11 was asked for SQL files, of SQL_STATES; tests, raw,
    initcap): what it wrote of them into the run PATH holds (write_step11), in
    the form it gave it (locale_order.SqlFacts), each empty where it was not
    asked. None where step 11 wrote no machines (step11); a StoreError where
    step11 refuses the run or the tables cannot be read."""
    if step11(path) is None:
        return None
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            state, = c.execute('SELECT state FROM sql_state').fetchone()
            trows = c.execute('SELECT grp, a, b, before FROM table_test '
                              'ORDER BY grp, pos').fetchall()
            brows = c.execute('SELECT codeset, code_point, bytes FROM '
                              'charmap_byte').fetchall()
            irows = c.execute('SELECT grp, code_point, old, new FROM '
                              'ctype_initcap').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    tests = {}
    for k, *test in trows:
        tests.setdefault(k, []).append(tuple(test))
    return (state, tests,
            {(codeset, char): raw for codeset, char, raw in brows},
            {(k, char): (old, new) for k, char, old, new in irows})


def step11_warnings(path):
    """(encoding, [(kind, data)]): the encoding of the output step 11 prints
    its report to, and the `!!` it wrote into the run PATH holds
    (write_step11), in the order it prints them, each one's kind and what of
    its data no other table holds. None where step 11 wrote no machines
    (step11); a StoreError where step11 refuses the run or the tables cannot
    be read."""
    if step11(path) is None:
        return None
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            encoding, = c.execute('SELECT encoding FROM '
                                  'step11_output').fetchone()
            rows = c.execute('SELECT kind, data FROM warning WHERE '
                             'step = 11 ORDER BY pos').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    return encoding, [(kind, json.loads(data)) for kind, data in rows]


def _warning_data(what, data):
    """DATA as the warning table holds it: a JSON object."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError as e:
            raise StoreError(f'{what}: data {data!r} is not JSON: {e}')
    if not isinstance(data, dict):
        raise StoreError(f'{what}: data {data!r} is not an object')
    return data


def write_warning(path, step, kind, data):
    """A `!!` of STEP (WARNING_STEPS), of KIND, with DATA (an object:
    what of its data no other table holds), at the next position of that
    step's; returns the position. Step 11's are written with its verdicts
    (write_step11)."""
    _one_of('step', step, WARNING_STEPS)
    if step == 11:
        raise StoreError("step 11's `!!` are written with its verdicts "
                         '(write_step11)')
    _text('warning kind', kind)
    text = json.dumps(_warning_data(f'warning {kind}', data))
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there: the run was never created')
    with contextlib.closing(_open(path, 'rw')) as c:
        try:
            c.execute('BEGIN IMMEDIATE')
            pos = c.execute('SELECT count(*) FROM warning WHERE step = ?',
                            (step,)).fetchone()[0]
            c.execute('INSERT INTO warning (step, pos, kind, data) '
                      'VALUES (?, ?, ?, ?)', (step, pos, kind, text))
            c.execute('COMMIT')
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot write a `!!` of step {step}: '
                             f'{e}')
    return pos


def warnings(path, step):
    """[(kind, data)] of the `!!` STEP wrote into the run PATH holds, in
    their order; a StoreError otherwise. Step 11's are read with the
    encoding of its output (step11_warnings)."""
    _one_of('step', step, WARNING_STEPS)
    if step == 11:
        raise StoreError("step 11's `!!` are read with the encoding of its "
                         'output (step11_warnings)')
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute('SELECT pos, kind, data FROM warning WHERE '
                             'step = ? ORDER BY pos', (step,)).fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    return [(kind, json.loads(data)) for _, kind, data in rows]


def bangs_held(path, step, rows, called):
    """The `!!` of STEP the run PATH holds, ROWS [(kind, data)], are those the
    rest of the run calls for, CALLED [(kind, data)], worked out from its
    other rows but for what a `!!`'s own row alone holds: the same kinds in
    the same order, each with the same data. A StoreError that names those
    missing and those not called for, or those whose data is other, or both
    orders where only that differs."""
    texts = [[(kind, json.dumps(data, sort_keys=True)) for kind, data in given]
             for given in (rows, called)]
    if texts[0] == texts[1]:
        return
    got, want = map(collections.Counter, texts)
    lost, more = (sorted(k for k, _ in x.elements())
                  for x in (want - got, got - want))
    if lost and lost == more:
        raise StoreError(f'{path}: step {step} gave its `!!` {lost} with '
                         f'other data than what the run holds gives')
    raise StoreError(f'{path}: step {step} ' + '; '.join(
        [f'gave no `!!` {k}, and what the run holds calls for one'
         for k in lost]
        + [f'gave a `!!` {k} that what the run holds does not call for'
           for k in more]
        or [f'gave its `!!` in the order {[k for k, _ in rows]}, and what '
            f'the run holds calls for {[k for k, _ in called]}']))


def compared(path):
    """What the sides wrote of 'What was compared' in the run PATH holds,
    Compared(tags [(commit, status, detail)] in order,
    machines {build: Machine}, rebuilt {build: Rebuilt}, versions {name:
    version or None}); a StoreError otherwise. Rows not written yet are
    none: the callers hold them to the sides (glibc_locale_data.
    compared_record, and report_data._compared on what that draws)."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    got = {}
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            for table, want in COMPARED_COLUMNS.items():
                got[table] = c.execute(
                    f'SELECT {", ".join(want)} FROM {table} '
                    f'ORDER BY {", ".join(want[:2])}').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    files, lines = {}, {}
    for name, package, url, sha, listed in got['rebuilt_file']:
        files.setdefault(name, []).append((package, url, sha, bool(listed)))
    for name, _, line in got['rebuilt_line']:
        lines.setdefault(name, []).append(line)
    return Compared(
        [tuple(row) for _, *row in got['tag']],
        {name: Machine(*row) for name, *row in got['machine']},
        {name: Rebuilt(applied, of,
                       sorted(files.get(name, []),
                              key=lambda f: PACKAGES.index(f[0])),
                       lines.get(name, []))
         for name, applied, of in got['rebuilt']},
        dict(got['tag_version']))


def builds(path):
    """{build: commit} of the run PATH holds; a StoreError otherwise."""
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
            rows = c.execute('SELECT name, commit_id FROM build').fetchall()
        except sqlite3.Error as e:
            raise StoreError(f'{path}: cannot read: {e}')
    return dict(rows)


def read(path):
    """The run PATH holds; a StoreError otherwise, and where its order words
    were never written."""
    return _read(path, during=False)


def read_run(path):
    """The run PATH holds while it runs: as read(), but the order words
    may still be NULL, each side's class written or not (the sides read
    the run before they write them)."""
    return _read(path, during=True)


def _read(path, during):
    if not os.path.isfile(path):
        raise StoreError(f'{path} is not there')
    with contextlib.closing(_open(path, 'ro')) as c:
        try:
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
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = ap.add_subparsers(dest='cmd')
    cr = sub.add_parser('create')
    cr.add_argument('--db', required=True)
    pl = sub.add_parser('place')
    pl.add_argument('--db', required=True)
    pl.add_argument('--to', required=True)
    pl.add_argument('--old', required=True)
    pl.add_argument('--new', required=True)
    pl.add_argument('--out-dir', required=True)
    pl.add_argument('--old-node')
    pl.add_argument('--new-node')
    pl.add_argument('--old-asked')
    pl.add_argument('--new-asked')
    en = sub.add_parser('ended')
    en.add_argument('--db', required=True)
    en.add_argument('--began', required=True)
    st = sub.add_parser('stopped')
    st.add_argument('--db', required=True)
    st.add_argument('--began', required=True)
    st.add_argument('--code', type=int)
    st.add_argument('--said', required=True)
    st.add_argument('--to')
    st.add_argument('--half')
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'create':
            print(create(a.db))
        elif a.cmd == 'place':
            nodes = (a.old_node, a.new_node)
            if (nodes[0] is None) != (nodes[1] is None):
                raise StoreError('--old-node and --new-node go together')
            asked = (a.old_asked, a.new_asked)
            if (asked[0] is None) != (asked[1] is None):
                raise StoreError('--old-asked and --new-asked go together')
            write_run(a.db, a.old, a.new, os.fsencode(a.out_dir),
                      None if nodes[0] is None else
                      tuple(os.fsencode(n) for n in nodes),
                      None if asked[0] is None else asked)
            move(a.db, a.to)
        elif a.cmd == 'ended':
            synced(a.db)
            write_outcome(a.db, a.began, 'ended', 0)
        elif a.cmd == 'stopped':
            with open(a.said, 'rb') as f:
                said = f.read()
            # The room it took, for the write below on a full disk.
            os.remove(a.said)
            write_outcome(a.db, a.began, 'stopped', a.code,
                          why_stopped(said, a.code))
            if a.half:
                half_placed(a.half, a.began)
            if a.to:
                os.makedirs(os.path.dirname(a.to), exist_ok=True)
                for p in (a.to, a.to + '-journal'):
                    if os.path.lexists(p):
                        os.remove(p)
                move(a.db, a.to)
        else:
            ap.error('create, place, ended or stopped')
    except (StoreError, OSError) as e:
        print(f'error: run_store: {e}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
