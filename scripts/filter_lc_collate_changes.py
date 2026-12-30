#!/usr/bin/env python3
"""
Step 2: compare the sort rules localedef builds for every locale on the two
sides, every `copy` followed (glibc_tree.compare_rules), and list, for the
summary, the locales whose rules differ or could not be compared.

Each name is a locale file of either side or an alias of either side's
intl/locale.alias. Its answer is one of three: the same rules, rules that
differ (with the characters the lines that count name), or not compared,
with the reason. A locale whose rules this step could not compare -- the
reader cannot settle how localedef builds it, or LC_COLLATE is stored on one
side only -- is listed with a `!!`, never cleared. A name with no file on the
old side is not compared and is named, with what the old machine may still
have (distros backport: C.UTF-8 is in RHEL 8 and 9 and in no tag before
2.35); one with no file on the new side is what the summary's Removed lists.

When the two sides are one commit, or two commits of one source tree,
nothing is compared and this step says so before anything else: the
comparison of a tree with itself answers "the same" for every locale.

It also compares, between the two sides, the charmaps the SUPPORTED builds
use (for two machines' own files, the builds measured on each machine) and
the collating elements they build out of transliterations
(collation_keys.py); what that check lists goes to that list too.

Writes, each named for the pair: step2_changed_collate.<pair>.txt (the
names listed, one a line, which the summary points to),
step2_removed_locales.<pair>.txt (files of the old side not on the new
one), step2_rules_characters.<pair>.tsv (each name whose rules differ, and
the characters named). Under audit.sh, each `!!` it prints is a row of
the run's database, its kind and what of it no other table holds
(step2_warn), printed as drawn from there by the function report_data
draws it with (step2_items); by hand, printed from what it computed
(node_charmaps.by_hand). What it prints of its rules
(its `!!` aside), the characters file and the Removed list are drawn from
what it writes into the run's database, each side's locale.alias
(run_store.write_aliases) and compare_rules' answer for each name
(run_store.write_rules), and then its notes
(run_store.write_rules_notes), which say it got to the end of its rules,
and from what the sides and step 1 wrote there; by hand, from what it
computed, by the same function (rules_drawn). audit.sh's summary draws
what is gone with it too (removed_from_db). Step 2's list, the
"Listed in the summary" line and the list file, is drawn the same way,
by one function (listed_drawn), which audit.sh's summary
(summary_from_db) and report_data draw it with too; so are, for step 11
(locale_order --rules-beside) and report_data, what it compared and, for
two machines' files whose sources it compared, the rules of every locale
name measured on either machine (by_name_from_db), from the names step 11
measured on each machine, held to those step 2 read, and the names each
machine could not trace to its charmap, written there too (run_store.
write_traced).
So is what it prints of
its character set check and of the transliterations: drawn from the
machines' rows and what the
check found, written there once wherever step 2 gets to the check,
before it prints the check's lines, where it compared nothing too
(run_store.write_charmaps), by the one function report_data draws them
with (charmaps_drawn); by hand, nothing written, from what the check
found, by the same function.

Usage:
  python3 filter_lc_collate_changes.py <old_tag> <new_tag> [--repo <path>]
  each a glibc tag, or a build named as `rpm -q glibc` names it
  without the architecture (glibc-2.34-283.el9_8),
  fetched and read by its commit, or, under audit.sh given each machine's
  file, read from that machine's file (glibc_locale_data.machine_side)

Example:
  python3 filter_lc_collate_changes.py glibc-2.28 glibc-2.34
"""
import argparse
import collections
import os
import sys
import textwrap
import threading

import collation_keys as ck
import glibc_locale_data as g
import glibc_tree

# The character set check's report, and the helpers it prints with,
# live in node_charmaps.py, which also reads a machine's charmaps for
# this step and for step 11. Named here as well: this step and its
# tests use these names.
from node_charmaps import (
    print_characters, _named_under, reads_utf8, STEP2_WORDS,
    by_hand, warn_text, not_run_bang, print_charmap_report)

WIDTH = 78


def predates_lr_getc_fix(repo, tag):
    """A zero-argument question: does `tag`'s localedef read 0x1A and 0xFF
    as the end of the file? True, False, or None when git cannot place
    glibc_locale_data.LR_GETC_FIX (a shallow clone, a fabricated
    repository). main asks it of both tags before anything is compared
    and refuses a None (glibc_tree.builds_at), and two "predates" on a
    shallow clone. Asked of git at most once per tag."""
    box = []

    def ask():
        if not box:
            got = g.descends_from(repo, g.LR_GETC_FIX, tag)
            box.append(None if got is None else not got)
        return box[0]
    return ask


def lr_getc_sides(repo, early, tags):
    """{tag: predates LR_GETC_FIX} for the two tags, which decides how
    their localedef reads 0x1A and 0xFF. A tag git cannot place is left as
    None, and glibc_tree.builds_at refuses it before anything is read. Two
    "predates" on a shallow clone are refused here: git can answer no
    there for a tag that holds the fix (round 2 of the 13.18 review), as
    reads_utf8 refuses."""
    pre = {tag: ask() for tag, ask in zip(tags, early)}
    if all(v is True for v in pre.values()):
        g.require_full_history(
            repo, 'step 2', 'git cannot say which tag holds the commit from '
            'which localedef reads 0x1A and 0xFF as ordinary bytes')
    return pre



def split_raw(text):
    """([name-status line, ...], what follows the list) from a `--raw`
    diff.

    git writes one `:` line per changed file; with nothing changed,
    nothing. A `:` line is `:<old mode> <new mode> <old id> <new id>
    <status>` and a tab before the path or paths, so what follows its fourth
    space is the line `--name-status` prints for that file. Measured with
    git 2.54 on every pair the tests run, renames and the same commit twice
    included. Step 2 asks for `--raw` alone, so what follows the list is
    empty (measured on 2.34..2.39: 318 lines, nothing after them). A `:`
    line of another shape dies: a deletion or a rename it could not read
    would be missing from Removed. So does text with no list above it,
    which would read as nothing removed.
    """
    status, pos = [], 0
    while text.startswith(':', pos):
        nl = text.find('\n', pos)
        line = text[pos:nl if nl >= 0 else len(text)]
        fields = line.split(' ', 4)
        if nl < 0 or len(fields) != 5 or '\t' not in fields[4]:
            g.die(f"unreadable line in git's list of changed files: {line!r}")
        status.append(fields[4])
        pos = nl + 1
    if status and text.startswith('\n', pos):
        pos += 1
    if not status and text:
        g.die(f"git's diff has no list of changed files above it, so nothing "
              f"says what changed: {text[:80]!r}")
    return status, text[pos:]



class CharmapReads:
    """What step 2's one batch reads for the character set check, and the
    texts that come back (collation_keys).

    Always SUPPORTED at both tags. When a charmap differs between the tags
    -- by blob id, in the listing already made -- also those charmaps at
    both tags and every locale file not read for the verdicts: the search
    reads every LC_COLLATE block a build can reach. A locale file with the
    same blob at both tags is read once, at the new tag, and the old side
    shares the text.
    """

    def __init__(self, old, new, ids, content_changed, new_paths):
        self.old, self.new, self.ids = old, new, ids
        self._early = self._ahead = None
        self.cm = {t: _named_under(ids[t], ck.CHARMAPS_DIR) for t in (old, new)}
        self.loc = {t: _named_under(ids[t], g.LOCALES_DIR) for t in (old, new)}
        differ = sorted(c for c in self.cm[old].keys() & self.cm[new].keys()
                        if self.cm[old][c] != self.cm[new][c])
        self.groups = [(old, [g.SUPPORTED])]
        self.charmap_paths = [f'{ck.CHARMAPS_DIR}/{c}' for c in differ]
        self.all_read = bool(differ)
        if differ:
            self.groups += [(old, self.charmap_paths),
                            (new, self.charmap_paths)]
            have_new, have_old = set(new_paths), set(content_changed)
            self.groups.append((new, [
                f'{g.LOCALES_DIR}/{n}' for n in sorted(self.loc[new])
                if f'{g.LOCALES_DIR}/{n}' not in have_new]))
            self.groups.append((old, [
                f'{g.LOCALES_DIR}/{n}' for n, i in sorted(self.loc[old].items())
                if f'{g.LOCALES_DIR}/{n}' not in have_old
                and self.loc[new].get(n) != i]))

    def sides(self, results, old_contents, new_contents, sup_new):
        """(old Side, new Side, SUPPORTED texts {tag: text or None}) once the
        batch is back. `results` holds this object's groups, in order. A
        file in the tree that comes back unread dies, as every read of a
        listed file does (require_read); one not in the tree is None."""
        got = self._sides(results, old_contents, new_contents, sup_new,
                          strict=True)
        self._early = None
        return got

    def prefetch(self, repo, results, old_contents, new_contents, sup_new):
        """Start reading, in a thread, the charmaps the transliteration
        check (collation_keys point 6) will read, while the step judges its
        verdicts: one `git cat-file`, about 20 ms on the Mac, that would
        otherwise be waited for. Only when the batch read every locale file
        and nothing came back unread; otherwise read_more reads them when
        they are needed, and sides() names whatever is missing, as before.
        The read goes through g.read_blobs_at like every other."""
        if not self.all_read:
            return
        got = self._sides(results, old_contents, new_contents, sup_new,
                          strict=False)
        if got is None:
            return
        side_old, side_new, sup = got
        try:
            builds = [ck.supported_builds(sup[t], t) for t in
                      (self.old, self.new) if sup[t] is not None]
        except ck.Unsettled:
            return
        if len(builds) != 2:
            return
        need = ck.translit_charmaps(side_old, side_new, *builds)
        groups = [(side.tag, [f'{ck.CHARMAPS_DIR}/{c}' for c in sorted(
                      need.get(side.tag, ())) if c in side.charmap_oids
                      and c not in side.charmap_texts])
                  for side in (side_old, side_new)]
        if not any(paths for _, paths in groups):
            return
        box = {}

        def work():
            try:
                box['read'] = g.read_blobs_at(repo, groups)
            except BaseException as e:
                box['error'] = e
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self._early = got
        self._ahead = (thread, groups, box)

    def _join(self, side_old, side_new):
        """The prefetched charmaps into the Sides, or what the read
        raised (die's SystemExit included)."""
        ahead, self._ahead = self._ahead, None
        if ahead is None:
            return
        thread, groups, box = ahead
        thread.join()
        if 'error' in box:
            raise box['error']
        for (tag, paths), (contents, missing), side in zip(
                groups, box['read'], (side_old, side_new)):
            g.require_read(tag, paths, missing, 'the character set check')
            for path, text in contents.items():
                side.charmap_texts[path.rsplit('/', 1)[1]] = text

    def _sides(self, results, old_contents, new_contents, sup_new, strict):
        if self._early is not None:
            return self._early
        old, new = self.old, self.new
        sup = {}
        sup_old = results[0]
        for tag, (contents, missing), present in (
                (old, sup_old, g.SUPPORTED in self.ids[old]),
                (new, sup_new, g.SUPPORTED in self.ids[new])):
            if present:
                if not strict and missing:
                    return None
                g.require_read(tag, [g.SUPPORTED], missing,
                               'the character set check')
            sup[tag] = contents.get(g.SUPPORTED)
        cm_texts = {old: {}, new: {}}
        texts = {old: {}, new: {}}
        for path, text in old_contents.items():
            texts[old][os.path.basename(path)] = text
        for path, text in new_contents.items():
            texts[new][os.path.basename(path)] = text
        if self.all_read:
            for (tag, paths), (contents, missing) in zip(self.groups[1:],
                                                         results[1:]):
                if not strict and missing:
                    return None
                g.require_read(tag, paths, missing,
                               'the character set check')
                for path, text in contents.items():
                    if path.startswith(ck.CHARMAPS_DIR + '/'):
                        cm_texts[tag][path.rsplit('/', 1)[1]] = text
                    else:
                        texts[tag][path.rsplit('/', 1)[1]] = text
            for n, i in self.loc[old].items():
                if n not in texts[old] and self.loc[new].get(n) == i:
                    texts[old][n] = texts[new][n]
        mk = lambda tag: ck.Side(tag, set(self.loc[tag]), texts[tag],
                                 self.cm[tag], cm_texts[tag])
        return mk(old), mk(new), sup

    def read_more(self, repo, side_old, side_new, charmaps):
        """Read `charmaps` at both tags where they are, and, if the batch
        read no locale file beyond the verdicts', every one, in one more
        `git cat-file --batch`."""
        self._join(side_old, side_new)
        old, new = self.old, self.new
        want = {old: [], new: []}
        for tag, side in ((old, side_old), (new, side_new)):
            want[tag] += [f'{ck.CHARMAPS_DIR}/{c}' for c in charmaps
                          if c in side.charmap_oids
                          and c not in side.charmap_texts]
            if not self.all_read:
                want[tag] += [f'{g.LOCALES_DIR}/{n}' for n in sorted(
                    self.loc[tag]) if n not in side.texts]
        groups = [(old, want[old]), (new, want[new])]
        for (tag, paths), (contents, missing), side in zip(
                groups, g.read_blobs_at(repo, groups), (side_old, side_new)):
            g.require_read(tag, paths, missing, 'the character set check')
            for path, text in contents.items():
                if path.startswith(ck.CHARMAPS_DIR + '/'):
                    side.charmap_texts[path.rsplit('/', 1)[1]] = text
                else:
                    side.texts[path.rsplit('/', 1)[1]] = text
        self.all_read = True


def check_charmaps(reads, repo, side_old, side_new, sup, already,
                   words=None, builds=None, draw=None):
    """Run collation_keys.compare over the two sides, print what it found,
    and give what it found to DRAW (below). `already` is
    the set of source names the comparison lists already (their rules
    differ or could not be compared), which the check does not list again.
    `builds` is [old, new] when the caller has them from the machines'
    measurements (machine_builds), in place of SUPPORTED's.

    What it found is what DRAW, step 2's (_main), is given once, on
    every route (run_store.Charmaps: node_charmaps.charmap_facts, or
    charmap_check where it stopped before compare()): what the check
    lists, and what it settled of every source, are drawn from those
    facts (collation_keys.listed_sources), never from the report. DRAW
    gives back what is printed of them (charmaps_drawn); by itself, the
    check draws them
    where it prints a report (print_charmap_report), and prints a NOT RUN
    found before compare() as found (not_run_kept)."""
    old, new = side_old.tag, side_new.tag
    # The charmaps read ahead of time (CharmapReads.prefetch) are back by
    # now: the verdicts above took far longer than one `git cat-file`.
    # Joined first, so that a git that failed says so here, whatever path
    # the check takes.
    reads._join(side_old, side_new)
    if builds is not None:
        builds_old, builds_new = builds
    else:
        try:
            builds_old = (ck.supported_builds(sup[old], old)
                          if sup[old] is not None else None)
            builds_new = (ck.supported_builds(sup[new], new)
                          if sup[new] is not None else None)
        except ck.Unsettled as e:
            not_run_kept(draw, str(e))
            return
    if builds_old is None or builds_new is None:
        where = ' and '.join(t for t in (old, new) if sup[t] is None)
        why = f"{g.SUPPORTED} does not exist at {where}"
        not_run_kept(draw, why)
        return
    by_entry = {b.entry: b.charmap for b in builds_old}
    cross = {(by_entry[b.entry], b.charmap) for b in builds_new
             if b.entry in by_entry and by_entry[b.entry] != b.charmap}
    if cross:
        # A build whose entry stays and whose charmap does not. The batch
        # read only the charmaps whose blob changed under one name, so its
        # two are read here, in one more batch, with every locale file the
        # batch did not read if it read none.
        reads.read_more(repo, side_old, side_new,
                        sorted({a for a, _ in cross} | {b for _, b in cross}))

    def already_listed():
        # What the comparison lists: compare_rules follows every `copy`,
        # so a locale that copies a changed one differs itself.
        return set(already)

    def read_more(charmaps, locales=False):
        # Point 6 of collation_keys: the charmaps of the builds whose
        # collating elements may be transliterated, and, when no charmap
        # changed, every locale file the batch did not read.
        names = sorted(set().union(*charmaps.values())) if charmaps else []
        if names or locales:
            reads.read_more(repo, side_old, side_new, names)

    for side in (side_old, side_new):
        # Asked when compare needs to know whether the two tags read bytes
        # alike (collation_keys._readers_differ).
        side.ask_utf8 = (lambda tag=side.tag: reads_utf8(repo, tag))
    # Point 5 (a source no build uses, searched in a changed charmap) only
    # for builds read from SUPPORTED: a machine's builds are what was
    # measured on it, and a locale it does not build is not there for a
    # database to use (collation_keys.compare, search_unbuilt).
    report = ck.compare(side_old, side_new, builds_old, builds_new,
                        already_listed, read_more, fresh=False,
                        search_unbuilt=builds is None)
    words = words or STEP2_WORDS
    print_charmap_report(report, old, new, words, draw=draw,
                         bang=step2_warn)


def _measured_names(sd):
    """The locale names measured on the machine a side reads (its file's
    locale_order.out, glibc_locale_data.machine_side), sorted; refused
    when the measurement cannot be read or lists none."""
    import json
    path = os.path.join(sd.prov['machine'], 'locale_order.out')
    try:
        with open(path, encoding='ascii') as fh:
            locales = json.load(fh).get('locales')
    except (OSError, ValueError, AttributeError) as e:
        g.die(f"cannot read the measurement {path}: {e}")
    if not isinstance(locales, dict) or not locales:
        g.die(f"the measurement {path} lists no locale")
    return sorted(locales)


def _measured(sd, aliases):
    """{source name: [names measured on that machine]} for a side read
    from a machine's own files (glibc_locale_data.machine_side): what
    SUPPORTED says for a tag or a build, which a machine's file does not
    hold. Each name goes to the locale file it is built from, through the
    side's locale.alias, as measured_builds maps it."""
    out = collections.defaultdict(list)
    for name in _measured_names(sd):
        out[g.locale_source(aliases.get(name, name))].append(name)
    return dict(out)


# The states rules_by_name gives a measured name: compare_rules' three,
# and glibc's built-in locale, which no file builds.
BUILT_IN = 'built in'
RULES_STATES = (glibc_tree.SAME, glibc_tree.DIFFERS, glibc_tree.NOT_COMPARED,
                BUILT_IN)


def rules_by_name(measured, aliases, got, unread, keyed, untraced):
    """{measured name: [key, state, why, charmap, source]}: step 2's rules for
    every locale name measured on either machine (MEASURED, (old, new),
    each machine's names, sorted), for the cross with step 11's verdict
    (locale_order.rules_beside), which takes it from by_name_drawn and
    never works it out again.

    key is the name compare_rules answered for: the name itself where
    compare_rules has it (a locale file or a locale.alias alias), else the
    file the name is built from through the side's locale.alias, as
    _measured maps it. C and POSIX are glibc's built-in locale whatever a
    machine holds (node_charmaps.BUILTIN), never the files C and POSIX:
    the file C is C.UTF-8's. An entry of a machine's sources that was not
    read is not compared, whatever compare_rules says of the name (it
    never saw the file); a name no file builds is not compared, "no locale
    file of that name" (a locale an admin built with localedef -i under a
    name of their own). charmap is what the character set check settled
    of the file the name is built from, including a file it left out
    because step 2 lists it already (KEYED is collation_keys.
    listed_sources(skipped=True), {file: one of collation_keys.
    LISTED_STATES}; an alias such as swedish is
    built from sv_SE, as step 2's list adds it): 'changed', 'not
    compared', 'transliteration' or 'transliteration not compared'
    (16.147, 16.316); else 'not compared' where a machine could not trace
    the name to its charmap (UNTRACED, the names step 2's names_untraced
    names); else '-'. source is the file the name
    is built from, which charmap was looked up under after key (None for
    C and POSIX): report_data finds the check's rows of a name through
    it (_charmap_by_name)."""
    import node_charmaps as nc
    out = {}
    for names, al in zip(measured, aliases):
        for name in names:
            if name in out:
                continue
            if name in nc.BUILTIN:
                out[name] = [None, BUILT_IN,
                             'built into glibc, no locale file', '-', None]
                continue
            source = g.locale_source(al.get(name, name))
            key = name if name in got else source
            if key in unread:
                state = glibc_tree.NOT_COMPARED
                why = ("not read among the machines' locale sources: "
                       + '; '.join(unread[key]))
            elif key in got:
                state, why = got[key].state, got[key].why or ''
            else:
                state, why = glibc_tree.NOT_COMPARED, \
                    'no locale file of that name'
            if state not in RULES_STATES:
                g.die(f"compare_rules answered {state!r} for {key}, which "
                      f"is none of {', '.join(RULES_STATES)}")
            charmap = (keyed.get(key) or keyed.get(source)
                       or ('not compared' if name in untraced else '-'))
            out[name] = [key, state, why, charmap, source]
    return out


def not_compared_names(names, listed, unread, keyed, differs, aliases):
    """The names of step 2's list it could not compare, each said with its
    reason in a `!!`: those compare_rules did not compare (print_listed),
    an entry of a machine's sources not read (glibc_locale_data's
    report_machine_provenance), and a file whose character set or
    transliterations the check could not settle (KEYED's two not-compared
    states, print_charmap_report), with the locale.alias aliases built from
    it. The check never lists a file whose rules differ (compare() leaves
    out `already`), but an alias can name another file at each side and
    differ itself: it was compared, and is not one of these
    (false-negative-reviewer, 17.2)."""
    unsettled = {s for s, state in keyed.items()
                 if state in ('not compared', 'transliteration not compared')}
    reaching = set()
    for al in aliases:
        reaching |= set(g._aliases_reaching(unsettled, al))
    apart = set(listed) | set(unread) | unsettled | (reaching - set(differs))
    return [n for n in names if n in apart]


def no_charmaps_said(name, why):
    """Why the character set check did not run where the file of the
    machine that runs NAME holds no charmaps this reads, for WHY."""
    return (f"The file of the machine that runs {name} holds no charmaps "
            f"this reads, because {why}")


def machine_rows(path, facts):
    """[(name, run_store.Machine)] of the two sides (FACTS), the old one
    first, from the run PATH holds; [] unless both are machines' files; a
    run_store.StoreError for a side with no row."""
    import run_store as rs
    if not facts.machine:
        return []
    rows = rs.compared(path).machines
    for name in (facts.old, facts.new):
        if name not in rows:
            raise rs.StoreError(f'{path}: no machine row of {name}')
    return [(name, rows[name]) for name in (facts.old, facts.new)]


def no_charmaps_of(path, facts):
    """no_charmaps_said of the first machine (machine_rows) whose file holds
    no charmaps this reads; None where neither is so. A check that did not run
    for it keeps no reason of its own (charmaps_from_db)."""
    for name, row in machine_rows(path, facts):
        if row.charmaps is None:
            return no_charmaps_said(name, row.charmaps_why)
    return None


def reason_once(path, facts, cm):
    """CM (run_store.Charmaps) as the run PATH holds keeps it: a check that
    did not run for the very reason the machines' rows give (no_charmaps_of)
    without it, any other with its own."""
    why = cm.check['why']
    if why is None or why != no_charmaps_of(path, facts):
        return cm
    return cm._replace(check=dict(cm.check, why=None))


def machine_builds(repo, sides, aliases):
    """For two sides read from machines' own files: ([old builds, new
    builds], [(machine, unmapped names)], None) from each machine's
    measurement (node_charmaps.measured_builds), in place of SUPPORTED,
    which a machine's file does not hold; or (None, None, reason) when a
    machine's charmaps cannot be read, which makes the check NOT RUN."""
    import node_charmaps as nc
    builds, unmapped = [], []
    for sd, al in zip(sides, aliases):
        p = sd.prov
        if p['charmaps'] is None:
            return None, None, no_charmaps_said(g.label(sd),
                                                p['charmaps_why'])
        try:
            m = nc.measured_builds(
                os.path.join(p['machine'], 'locale_order.out'), p['word'],
                nc.CharmapsDir(p['charmaps_dir']), al, p['tag'],
                nc._tag_charmaps(repo, p['tag']))
        except nc.Unusable as e:
            return None, None, (f"On the machine that runs {g.label(sd)}: "
                                f"{str(e).rstrip('.')}")
        builds.append(m.builds)
        if m.unmapped:
            unmapped.append((g.label(sd), m.unmapped))
    return builds, unmapped, None


def untraced_by_side(unmapped, old, new):
    """(old, new): each {name: why} of the names each machine could not
    trace to the charmap it is built with, from machine_builds' UNMAPPED
    ([(machine, [(name, why)])], or None where it gave a reason), OLD and
    NEW the names label() gives the two machines; a ValueError for a
    machine that is neither."""
    out = ({}, {})
    for who, names_ in unmapped or ():
        if who not in (old, new):
            raise ValueError(f'{who} could not trace names, and it is '
                             f'neither {old} nor {new}')
        out[0 if who == old else 1].update(names_)
    return out


def step2_words(noun, machines=False):
    """STEP2_WORDS for two tags, else the same words naming the two sides
    as `noun` says (glibc_locale_data.pair_word); for two machines' own
    files, the builds are the ones measured on them (machine_builds), not
    SUPPORTED's."""
    if machines:
        return STEP2_WORDS._replace(
            builds="measured on both machines",
            none_compared="No locale build is measured on both machines "
                          "with its source file on both, so none was "
                          "compared.",
            not_compared="{n} locale build{s} measured on both machines "
                         "{is_are} not compared: {its_their} source file is "
                         "not on both.",
            changed_between="between the machines")
    if noun == 'tags':
        return STEP2_WORDS
    return STEP2_WORDS._replace(**{
        f: getattr(STEP2_WORDS, f).replace('both tags', f'both {noun}')
        .replace('between the tags', f'between the {noun}')
        for f in ('builds', 'none_compared', 'not_compared',
                  'changed_between')})


# What this step does not compare. The rules compare_rules reads are
# statements; what localedef compiles them into and how strcoll walks the
# result is code, which no step compares: a `!!` under "What was compared"
# says so once (glibc_locale_data.CODE_NOT_COMPARED), and this line points to
# it.
# The summary page says its first part too (report_html.sources).
CODE_NOT_COMPARED_HERE = (
    "Not compared here: the code that compiles and compares the rules "
    "(localedef's and strcoll's)")
NOT_COMPARED_HERE = (
    CODE_NOT_COMPARED_HERE + ", as said under 'What was compared'; the "
    "character sets are "
    "compared below.")

# The words this step prints of its rules, which the summary page
# (report_html.sources) says too, so the two cannot drift apart.
TOTALS_WORDS = ("{names} name(s), locale files and locale.alias aliases: "
                "{same} the same, {differ} differ, {not_compared} not "
                "compared.")
LISTED_WORDS = 'characters in the changed rules'
COUNTED_WORDS = ("character(s) named by the lines that changed or are read "
                 "otherwise")
NONE_NAMED_WORDS = "the lines that count name no character"
NOT_KNOWN_WORDS = "which characters is not known:"
EVERY_RULE_WORDS = ("a changed line decides how other lines are read or "
                    "where other rules sort, so every rule can change")
UNREAD_WORDS = "Not compared, not read among a machine's locale sources"
NONE_DIFFER_WORDS = "Rules differ: none."


# What PostgreSQL does with C.UTF-8, said once, by this step: a libc
# collation or database whose locale is C, C.<anything> or POSIX gets no
# version (pg_locale.c:1708-1724@REL_13_23, which also skips POSIX.<any>;
# pg_locale.c:1671-1674@REL_14_19, :1697-1700@REL_16_10;
# pg_locale_libc.c:663-665@REL_18_RC1), so nothing in PostgreSQL warns when
# its order changes.
C_NO_VERSION = (
    "PostgreSQL records no collation version for a libc collation or "
    "database whose locale is C, C.<anything> or POSIX, so no version "
    "mismatch warns about C.UTF-8; sql/c_utf8_probe.sql, run on both "
    "machines, compares its order inside PostgreSQL.")
# The same once step 11 has compared the machines' measurements in this run
# (c_utf8_bang's STEP11: under audit.sh from the run's facts; never by
# hand, g.STEP11_MEASURES' comment): it says what step 11 measures, never
# what step 11 found for C.utf8, which its own report says; the probe
# stays, the one check of C.UTF-8's order inside PostgreSQL wherever the
# SQL step 11 writes tests none of it.
C_NO_VERSION_STEP11 = (
    "PostgreSQL records no collation version for a libc collation or "
    "database whose locale is C, C.<anything> or POSIX, so no version "
    f"mismatch warns about C.UTF-8; {g.STEP11_MEASURES}, and "
    "sql/c_utf8_probe.sql, run on both machines, compares C.UTF-8's order "
    "inside PostgreSQL.")


def _fill(text, first='      ', rest=None):
    return textwrap.fill(text, width=WIDTH, initial_indent=first,
                         subsequent_indent=first if rest is None else rest,
                         break_long_words=False, break_on_hyphens=False)


def shown_name(name):
    """A name as this step prints it: glibc's file C is C.UTF-8, a name a
    terminal cannot carry is escaped (glibc_locale_data.shown)."""
    return 'C.UTF-8' if name == 'C' else g.shown(name)


def sort_out(got, unread):
    """(differs, added, removed, listed) from compare_rules' answer as
    step 2 keeps it ({name: run_store.Rule}, rule_rows), each sorted: the
    names whose rules differ; the not-compared FILES that only the new
    side has; those only the old side has; and every other name not
    compared (the reader in doubt, LC_COLLATE stored on one side, an alias
    one side cannot resolve), which is listed for the summary. Sorted by
    which side has the file, never by the words of `why`. An entry of a
    machine's sources not read (UNREAD) is neither added nor removed,
    whatever the other side holds: its file was not read."""
    differs, added, removed, listed = [], [], [], []
    for name in sorted(got):
        r = got[name]
        if r.state == glibc_tree.DIFFERS:
            differs.append(name)
        elif r.state == glibc_tree.NOT_COMPARED:
            if r.trees == 'new':
                if name not in unread:
                    added.append(name)
            elif r.trees == 'old':
                if name not in unread:
                    removed.append(name)
            else:
                listed.append(name)
        elif r.state != glibc_tree.SAME:
            raise ValueError(f"compare_rules answered {r.state!r} for "
                             f"{g.shown(name)}, which is none of its states")
    return differs, added, removed, listed


def differ_groups(got, differs):
    """Each group of names with the same answer, as print_differs prints
    it: the names, whether every rule can change, and its characters:
    'listed' (printed, every_rule false), 'counted' (their count, every
    rule can change; the code points are in the characters file),
    'none named', or 'not known' with why."""
    groups = collections.OrderedDict()
    for name in differs:
        r = got[name]
        chars = None if r.chars is None else tuple(r.chars)
        groups.setdefault((chars, r.every_rule, r.why), []).append(name)
    out = []
    for (chars, every, why), names in groups.items():
        if chars is None:
            if not isinstance(why, str):
                raise ValueError(f'characters not known, with why {why!r}')
            c = {'state': 'not known', 'why': why}
        elif not chars:
            c = {'state': 'none named'}
        elif every:
            c = {'state': 'counted', 'count': len(chars)}
        else:
            c = {'state': 'listed', 'codepoints': list(chars)}
        out.append({'names': [shown_name(n) for n in names],
                    'every_rule': bool(every), 'characters': c})
    return out


def print_differs(groups, tsv_path):
    """Each group of differ_groups, and what it names. Every rule can
    change: the count, and the characters in `tsv_path`; a count of
    characters is never printed where it is not known, and an empty list
    is said in words."""
    print()
    if not groups:
        print(NONE_DIFFER_WORDS)
        return
    print(f"Rules differ ({sum(len(x['names']) for x in groups)}):")
    for x in groups:
        print(_fill(', '.join(x['names']), '  '))
        c = x['characters']
        if c['state'] == 'not known':
            print(_fill(f"{NOT_KNOWN_WORDS} {c['why']}"))
        elif c['state'] == 'none named':
            print(_fill(NONE_NAMED_WORDS))
        elif c['state'] == 'counted':
            print(_fill(f"{c['count']} {COUNTED_WORDS}; listed in "
                        f"{tsv_path}"))
        elif c['state'] == 'listed':
            print_characters([chr(v) if v < 0x110000 else v
                              for v in c['codepoints']], label=LISTED_WORDS)
        else:
            raise ValueError(f"characters {c!r}")
        if x['every_rule']:
            print(_fill(EVERY_RULE_WORDS))


def characters_rows(got, differs):
    rows = ["# name\tstate\tevery rule can change\tcharacters"]
    for name in differs:
        r = got[name]
        chars = (f"not known: {r.why}" if r.chars is None else
                 ' '.join(f'U+{c:04X}' for c in r.chars))
        rows.append(f"{shown_name(name)}\t{r.state}\t"
                    f"{'yes' if r.every_rule else 'no'}\t{chars}")
    return rows


def print_added(drawn, old_name, unread=None, new_name=None):
    """The not-compared files only the new side has, as rules_drawn draws
    them (DRAWN). `unread` is {name: why} for those of them
    glibc_tree.Tree.unresolved names at `new_name`, each with its reason:
    said in a `!!` of its own, which the summary repeats, since nothing
    else says so (step 1's fan-in did until step 9.5).

    With an upstream tag on the old side, whether the old system lacked
    them is not known, so the list is a `!!` the summary repeats (16.123);
    C is left to print_c_utf8's `!!`, which a tag without the file always
    prints, so that the fact is said once."""
    record, added = drawn.record['added'], drawn.added
    if not added:
        return
    lines = [(name, added_line(row))
             for name, row in zip(added, record['rows'])]
    if record['state'] == 'notice':
        got = added_bang(drawn, old_name)
        if got is not None:
            step2_warn('added_not_at_old', {}, lambda: got)
    else:
        print()
        print(f"Not compared, no file at {old_name} ({len(added)}):")
        for name, line in lines:
            print(f"  {line}")
        # The old side is the build's own sources, distro patches and all,
        # verified against its glibc-locale-source, or a machine's own
        # sources as its file holds them (glibc_locale_data.machine_side).
        print(_fill(f"{old_name}'s own locale sources do not have these "
                    f"files, so that build ships none of these locales.",
                    '   '))
    got = unknown_bang(drawn, unread or {}, old_name, new_name)
    if got is not None:
        step2_warn('added_rules_unknown',
                   {'unread': {n: unread[n] for n in added if n in unread}},
                   lambda: got)


def added_bang(drawn, old_name):
    """(data, block) of the `!!` of the files only the new side has,
    under an old side that is no build (DRAWN, rules_drawn's, OLD_NAME
    its name), C left to the C.UTF-8 `!!`; None where there is none."""
    record, added = drawn.record['added'], drawn.added
    if record['state'] != 'notice':
        return None
    rest = [(name, added_line(row))
            for name, row in zip(added, record['rows']) if name != 'C']
    if not rest:
        return None
    named = drawn.facts.old_class
    return ({'at': old_name, 'named': named,
             'locales': [shown_name(name) for name, _ in rest]},
            warn_text(
                f"Not compared, no file at {old_name} ({len(rest)}). A file "
                f"added at the new side cannot change what PostgreSQL "
                f"already stored ONLY IF the locale did not exist on the old "
                f"system, and an upstream {named} cannot establish that -- "
                f"distros backport. Confirm with `locale -a` on the OLD "
                f"machine, under the names on each line, before treating "
                f"these as out of scope:", [line for _, line in rest]))


def unknown_bang(drawn, unread, old_name, new_name):
    """(data, block) of the `!!` of the files only the new side has whose
    rules the reader could not settle at NEW_NAME (UNREAD, {name: why},
    Tree.unresolved's of them), in DRAWN's order (rules_drawn's); None
    where there is none."""
    names = [n for n in drawn.added if n in unread]
    if not names:
        return None
    return ({'old': old_name, 'new': new_name,
             'locales': [{'name': shown_name(n), 'why': unread[n]}
                         for n in names]},
            warn_text(f"Sort rules not known, of the locale files at "
                      f"{new_name} and not at {old_name} ({len(names)}), "
                      f"for the reason on each line:",
                      [f"{shown_name(n)}: {unread[n]}" for n in names]))


def added_line(row):
    """A file only the new side has, as print_added prints it, from its
    record."""
    sp = row['spellings']
    if sp == {'state': C_NOTICE}:
        return None     # never printed: the C.UTF-8 `!!` says it
    tail = (', '.join(sp) if isinstance(sp, list) else
            {v: k for k, v in MISSING_STATES.items()}[sp['state']])
    if row['renamed_from'] != '-':
        tail += f"; renamed from {row['renamed_from']}"
    return f"{row['name']} -> {tail}"


# The words print_added puts where a file only the new side has is in no
# list of the builds, and the state its record gives them.
MISSING_STATES = {'(not in SUPPORTED)': 'not in SUPPORTED',
                  '(not measured on that machine)':
                  'not measured on that machine'}
# C under an old tag: its line is the C.UTF-8 `!!`'s (print_c_utf8).
C_NOTICE = 'in the C.UTF-8 notice'


def print_c_utf8(sides, differs):
    """The `!!` for C.UTF-8 (glibc's file C), from the trees, never from a
    list of what a distro ships: a tag side without the file, whose rules
    were then not compared (a distro build can ship its own: Red Hat's for
    RHEL 8, 9 and 10 do), or rules that differ. Nothing when C was compared
    and is the same. Never says its order changes where nothing compared
    it (#151: RHEL 9 and 10 ship one C). `sides` is ((side, tree, name),
    (side, tree, name)), old first."""
    lacking = [name for sd, tree, name in sides
               if g._is_tag(sd) and 'C' not in tree.names]
    # STEP11 as a hand run has it, no (g.STEP11_MEASURES' comment); under
    # audit.sh step2_warn prints what the run's facts draw (_bang_drawn).
    got = c_utf8_bang('c_utf8_no_source', lacking, 'C' in differs, False)
    if got is not None:
        step2_warn('c_utf8_no_source', {}, lambda: got)
    got = c_utf8_bang('c_utf8_differs', lacking, 'C' in differs, False)
    if got is not None:
        step2_warn('c_utf8_differs', {}, lambda: got)


def c_utf8_bang(kind, lacking, differs, step11):
    """(data, block) of the `!!` of KIND for C.UTF-8: LACKING the sides
    without its file (each a tag or a commit), DIFFERS whether its rules
    differ, STEP11 whether step 11 compared; None where they call for
    none of KIND (one at most: no file is said before rules that
    differ)."""
    said = C_NO_VERSION_STEP11 if step11 else C_NO_VERSION
    if kind == 'c_utf8_no_source':
        if not lacking:
            return None
        return {'sides': list(lacking)}, warn_text(
            f"{' and '.join(lacking)} "
            f"{'holds' if len(lacking) == 1 else 'hold'} no "
            f"localedata/locales/C, the file C.UTF-8 is built from, "
            f"and a distro's build can ship its own, so C.UTF-8's "
            f"sort rules were not compared. {said}", [])
    if kind == 'c_utf8_differs':
        if lacking or not differs:
            return None
        return {}, warn_text(
            f"C.UTF-8's sort rules differ, and it is listed in the "
            f"summary. {said}", [])
    raise ValueError(f"C.UTF-8 gives no `!!` of kind {kind!r}")


def print_removed(drawn, new_name):
    """The not-compared files only the old side has, as rules_drawn draws
    them (DRAWN): [{name, renamed_to or '-'}]."""
    record = drawn.record['removed']
    if not record:
        return
    print()
    print(_fill(f"Not compared, no file at {new_name} ({len(record)}), "
                f"listed under Removed in the summary:", '', '   '))
    for x in record:
        extra = (f" (renamed to {x['renamed_to']})"
                 if x['renamed_to'] != '-' else '')
        print(f"  {x['name']}{extra}")
    if drawn.facts.new_class != 'build':
        print(_fill("Unless its distro ships the file anyway, which an "
                    f"upstream {drawn.facts.new_class} cannot show, on the "
                    "new system a database whose locale is one of these "
                    "does not connect, and a collation of one gives an "
                    "error when it is used.", '   '))
    else:
        print(_fill("On the new system, a database whose locale is one "
                    "of these does not connect, and a collation of one "
                    "gives an error when it is used.", '   '))


# What rules_drawn draws step 2's rules for, besides their rows: the two
# sides (the run's names of them), each side's class (side_class), whether
# both are machines' files, and, where nothing was compared, 'commit' or
# 'tree' and the reason it says (nothing_what); else None twice.
RulesFacts = collections.namedtuple('RulesFacts', [
    'old', 'new', 'old_class', 'new_class', 'machine', 'nothing', 'what'])
# What rules_drawn draws: the record (step2.rules of the page's data; without
# unbuilt and not_ascii before step 2 writes its notes), the characters
# file's lines, the Removed list's rows ((name, renamed to or None),
# removed_line), the names whose rules differ, those only the new side
# has and the rest not compared (sort_out), as they are, and FACTS.
Drawn = collections.namedtuple('Drawn', [
    'record', 'characters', 'removed_rows', 'differs', 'added', 'listed',
    'facts'])


def nothing_what(nothing, word, machine, charmaps):
    """Why step 2 compared nothing, as it says it: NOTHING 'commit' or
    'tree', WORD the pair's (class_word), MACHINE whether both sides are
    machines' files and CHARMAPS whether both of those hold charmaps this
    reads (never "the same charmaps" where one holds none)."""
    return (f"the two {word} are one commit" if nothing == 'commit'
            else "the two machines' files hold the same locale sources "
                 "and charmaps" if machine and charmaps
            else "the two machines' files hold the same locale sources"
            if machine
            else f"the two {word} are two commits of one source tree")


def rule_rows(got, old_tree, new_tree, renamed_to):
    """{name: run_store.Rule} of compare_rules' answer GOT: each answer,
    its why as named() prints it; which trees hold a file of that name
    (sort_out reads it); and the file git found it renamed to
    (RENAMED_TO). The names the new side builds a file only it has under
    are the caller's to add (spellings)."""
    import run_store as rs
    old_files, new_files = set(old_tree.names), set(new_tree.names)
    out = {}
    for name, r in got.items():
        trees = ('both' if name in old_files and name in new_files else
                 'old' if name in old_files else
                 'new' if name in new_files else 'neither')
        out[name] = rs.Rule(
            trees, r.state, None if r.why is None else g.named(r.why),
            None if r.chars is None else list(r.chars), bool(r.every_rule),
            renamed_to.get(name), None)
    return out


def rules_drawn(rules, notes, facts, unread, not_ascii):
    """Drawn: what step 2 prints of its rules and step2.rules of the
    page's data, its characters file and its Removed list, from RULES
    ({name: run_store.Rule}), NOTES (run_store.RulesNotes; None before
    step 2 writes them, and the record then holds no unbuilt and
    not_ascii), FACTS (RulesFacts), UNREAD ({entry: [why, ...]}, the
    entries of a machine's sources not read) and NOT_ASCII, the names of
    its list that are not ASCII where it compared and wrote its notes
    (listed_drawn; else None): the one function the screen,
    the two files and report_data draw them with. An entry not read is
    neither added nor removed, whatever the other side holds; counted
    where compare_rules answered for it. A ValueError when the rows do not
    go with the facts."""
    if facts.nothing:
        if rules or (notes is not None and notes.unbuilt is not None) \
                or unread:
            raise ValueError(f"step 2 compared nothing ({facts.what}), and "
                             f"holds {len(rules)} rule(s), the notes "
                             f"{notes!r} and the entries not read "
                             f"{sorted(unread)!r}")
        return Drawn({'state': 'not compared', 'why': facts.what},
                     characters_rows({}, []), [], [], [], [], facts)
    if not rules:
        raise ValueError("step 2 compared something, and holds no rule")
    names = sorted(rules)
    differs, added, removed, listed = sort_out(rules, unread)
    n_same = sum(1 for n in names if rules[n].state == glibc_tree.SAME)
    renamed_from = {r.renamed_to: n for n, r in rules.items()
                    if r.renamed_to is not None}
    notice = facts.old_class != 'build'
    missing = ('not measured on that machine' if facts.machine
               else 'not in SUPPORTED')
    rows = []
    for n in added:
        sp = rules[n].spellings
        rows.append({
            'name': shown_name(n),
            # Under an old tag, C is said by the C.UTF-8 `!!` alone.
            'spellings': {'state': C_NOTICE} if notice and n == 'C'
            else list(sp) if sp else {'state': missing},
            'renamed_from': shown_name(renamed_from[n])
            if n in renamed_from else '-'})
    record = {
        'state': 'compared',
        'totals': {'names': len(names), 'same': n_same,
                   'differ': len(differs),
                   'not_compared': len(names) - n_same - len(differs)},
        'differ': differ_groups(rules, differs),
        'added': {'state': 'none' if not added else
                  'notice' if notice else 'plain', 'rows': rows},
        'removed': [{'name': shown_name(n),
                     'renamed_to': '-' if rules[n].renamed_to is None
                     else shown_name(rules[n].renamed_to)}
                    for n in removed],
        # counted: whether the totals count it among the names not
        # compared (compare_rules has it: the other side's tree holds it).
        'unread': [{'name': shown_name(n), 'why': list(w),
                    'counted': n in rules} for n, w in sorted(unread.items())]}
    if notes is not None:
        if not_ascii is None or (notes.unbuilt is None) != facts.machine:
            raise ValueError(f"step 2's notes {notes!r} with "
                             f"machines={facts.machine} and the names not "
                             f"ASCII {not_ascii!r}")
        record['unbuilt'] = (
            {'state': 'not applicable',
             'why': "a machine's file holds no SUPPORTED"}
            if facts.machine else
            {'state': 'listed',
             'names': [shown_name(n) for n in notes.unbuilt]})
        record['not_ascii'] = [g.shown(n) for n in not_ascii]
    return Drawn(record, characters_rows(rules, differs),
                 [(n, rules[n].renamed_to) for n in removed],
                 differs, added, listed, facts)


def removed_line(name, renamed_to):
    """A row of the Removed list (rules_drawn's removed_rows), as written."""
    return (f"{name} (deleted)" if renamed_to is None
            else f"{name} (renamed to {renamed_to})")


def rules_facts(path):
    """RulesFacts of the run PATH holds (run_store): the sides, their
    classes and whether anything is compared, as the sides wrote them;
    whether both are machines' files (the machines' files given and both
    sides builds: machine_sides makes both sides machines or neither); and,
    where nothing is ('commit' or 'tree'), why, drawn as step 2 says it
    (nothing_what), with whether both machines' files hold charmaps from
    their rows."""
    import run_store as rs
    run = rs.read(path)
    nothing = None if run.nothing_compared == 'none' else run.nothing_compared
    machine = (run.machine_old is not None
               and run.old_class == run.new_class == 'build')
    cm = None
    if machine and nothing == 'tree':
        cm = g._drawn_charmaps(path, run)
        if cm is None:
            raise rs.StoreError(f'{path}: one source tree of two machines, '
                                f'and no machine row of each side')
    what = None if nothing is None else nothing_what(
        nothing, g.class_word(run.old_class, run.new_class), machine, cm)
    return RulesFacts(run.old, run.new, run.old_class, run.new_class,
                      machine, nothing, what)


def unread_drawn(path, facts):
    """{entry: [why on the old machine, why on the new]} of the entries of
    the machines' sources not read (each an entry of its locales/ folder,
    glibc_locale_data.node_entries), from step 1's `!!` of them in the run
    PATH holds (glibc_locale_data.step1_items), each entry as it is named
    (glibc_locale_data.unshown), old machine first, in the order step 1
    wrote them; {} unless both sides are machines' files."""
    out = {}
    if not facts.machine:
        return out
    items = [d for kind, d, _ in g.step1_items(path)
             if kind == 'machine_entries_skipped']
    for which, side in (('old', facts.old), ('new', facts.new)):
        for d in items:
            if d['machine'] == side:
                for e in d['entries']:
                    out.setdefault(g.unshown(e['entry']), []).append(
                        f"{e['why']} on the {which} machine")
    return out


def rules_from_db(path, during=False):
    """rules_drawn of what the run PATH holds: step 2's rows
    (run_store.rules), the run's facts (rules_facts) and step 1's entries
    not read (unread_drawn); None where step 2 did not get to its notes,
    unless DURING (step 2 drawing what it prints before them). A
    run_store.StoreError or a ValueError when the rows cannot be read or
    do not hold together."""
    import run_store as rs
    rules, notes = rs.rules(path)
    if notes is None and not during:
        return None
    facts = rules_facts(path)
    # The names of its list that are not ASCII, drawn with the list once
    # it got to its notes.
    not_ascii = (listed_from_db(path).not_ascii
                 if notes is not None and not facts.nothing else None)
    # The entries not read count only where step 2 compared: step 1 names
    # them on every route.
    return rules_drawn(rules, notes, facts, {} if facts.nothing
                       else unread_drawn(path, facts), not_ascii)


def removed_from_db(path, list_path):
    """What audit.sh's summary prints under "-- Removed" of the locale
    files the old side has and the new side does not, from what the run
    PATH holds (rules_from_db): each file, with what git found it renamed
    to, as the list file LIST_PATH names it (removed_line) but C as
    C.UTF-8, the count and that file; or none
    (glibc_locale_data.py's step2-removed). A run_store.StoreError where
    step 2 did not get to its notes (none would read as nothing removed),
    or the rows cannot be read or do not hold together (a ValueError
    too)."""
    import run_store as rs
    drawn = rules_from_db(path)
    if drawn is None:
        raise rs.StoreError(f'step 2 did not get to the end of its rules in '
                            f'{path}')
    facts, rows = drawn.facts, drawn.removed_rows
    word = g.class_word(facts.old_class, facts.new_class)
    if not rows:
        return [f"     Between the {word}: none -- no locale file at "
                f"{facts.old}",
                f"     is gone at {facts.new}"]
    return ([f"     Between the {word}, gone at {facts.new}:"]
            + ['       ' + removed_line('C.UTF-8' if n == 'C' else n, to)
               for n, to in rows]
            + [f"   ({len(rows)} name(s); full list: {list_path})"])


def charmap_check(state, why=None):
    """run_store.Charmaps of a character set check that compared no build
    of a report: STATE 'not run' with WHY (a reason found before
    collation_keys.compare: the machines' charmaps, SUPPORTED), as found
    (node_charmaps.charmap_facts; reason_once takes out one a machine's row
    gives before it is stored), or 'nothing' (step 2 compared
    nothing)."""
    import run_store as rs
    check = dict.fromkeys(c for c in rs.CHARMAP_CHECK_COLUMNS if c != 'id')
    check.update(state=state, why=why,
                 not_compared=[] if state == 'not run' else None)
    return rs.Charmaps(check, [], {p: [] for p in rs.CHARMAP_PARTS
                                   + rs.TRANSLIT_PARTS}, [])


def not_run_kept(draw, why):
    """The NOT RUN of a character set check that stops before
    collation_keys.compare, for WHY: given to DRAW first (step 2's: under
    audit.sh the run's database gives it back, by hand it is drawn in memory)
    and its `!!` given to step2_warn as DRAW gives it back; with no DRAW,
    as found."""
    if draw is not None:
        why = draw(charmap_check('not run', why))[0]['why']
    step2_warn('charmaps_not_run', {}, lambda: not_run_bang(why, True))


def named_facts(cm, names):
    """CM (run_store.Charmaps) with each reason's build commits named
    as NAMES ({commit: name}) gives them (glibc_locale_data.named): what
    step 2's stream prints of a reason, which report_data keeps."""
    n = lambda v: None if v is None else g.named(v, names)
    return cm._replace(
        check=dict(cm.check, why=n(cm.check['why'])),
        builds={p: [dict(b, why=n(b['why'])) for b in rows]
                for p, rows in cm.builds.items()})


def charmap_words(facts):
    """The Words the character set check says the two sides with, from
    FACTS (RulesFacts): for two machines' own files, the builds measured
    on them; else the pair's word (glibc_locale_data.class_word)."""
    return (step2_words(None, machines=True) if facts.machine else
            step2_words(g.class_word(facts.old_class, facts.new_class)))


NOT_READ_LINE = ("Character sets and transliterations: not compared, a "
                 "machine's file holds no charmaps this reads.")


def charmaps_drawn(cm, facts, no_charmaps, old, new):
    """(step2.character_sets, step2.transliteration) drawn: what step 2
    prints of its character set check and of its transliterations, from
    CM (run_store.Charmaps), FACTS (RulesFacts), NO_CHARMAPS ([(machine,
    why)], each machine whose file holds no charmaps this reads, once, the
    old one first) and OLD and NEW, the names of the two sides: the one
    function the screen and report_data draw them with. Where the check
    ran or stopped, node_charmaps.charmap_drawn; where step 2 compared
    nothing, what became of the check: one commit or one tree, with the
    line it printed of it ('nothing compared' as the rules say it), or,
    for one source tree of two machines' files one of which holds no
    charmaps, not read, with each file's reason. A ValueError where the
    check and the facts do not go together."""
    import node_charmaps as nc
    state = cm.check['state']
    if (state == 'nothing') != bool(facts.nothing):
        raise ValueError(f"the character set check is {state!r}, and step "
                         f"2 compared "
                         f"{'nothing' if facts.nothing else 'something'}")
    if state != 'nothing':
        return nc.charmap_drawn(cm, charmap_words(facts), old, new)
    if facts.machine and facts.nothing == 'tree' and no_charmaps:
        whys = [f"The file of the machine that runs {name} holds none, "
                f"because {why}." for name, why in no_charmaps]
        return ({'state': 'not read', 'why': whys,
                 'text': {'line': NOT_READ_LINE}},
                {'state': 'not read', 'why': list(whys)})
    state = 'one commit' if facts.nothing == 'commit' else 'one tree'
    return ({'state': state, 'text': {'line': (
        f"Character sets and transliterations: not compared, "
        f"{facts.what}.")}}, {'state': state})


def no_charmaps_drawn(path, facts):
    """[(machine, why)] for charmaps_drawn: each machine of the two sides
    whose file holds no charmaps this reads, once, the old one first,
    with the reason its row gives (the run PATH holds); [] unless both
    sides are machines' files of one source tree (rules_facts reads
    their rows there too)."""
    if facts.nothing != 'tree':
        return []
    out = {}
    for name, row in machine_rows(path, facts):
        if row.charmaps is None:
            out[name] = row.charmaps_why
    return list(out.items())


def charmaps_from_db(path, commits=False):
    """charmaps_drawn of what the run PATH holds: step 2's character set
    check (run_store.charmaps), the run's facts (rules_facts) and the
    machines' rows (no_charmaps_drawn, and no_charmaps_of where the check did
    not run and keeps no reason); None where step 2 did not get to its
    character set check. A build is named by its name in the
    sides and in each reason (named_facts), or, with COMMITS, by its
    commit (run_store.builds), as the check gives it and step 2 wraps its
    lines before its stream prints the name (glibc_locale_data.named). A
    run_store.StoreError or a ValueError when the rows cannot be read or
    do not hold together."""
    import run_store as rs
    cm = rs.charmaps(path)
    if cm is None:
        return None
    facts = rules_facts(path)
    if cm.check['state'] == 'not run' and cm.check['why'] is None:
        why = no_charmaps_of(path, facts)
        if why is None:
            raise rs.StoreError(f'{path}: the character set check did not '
                                f'run, and nothing says why')
        cm = cm._replace(check=dict(cm.check, why=why))
    old, new = facts.old, facts.new
    built = rs.builds(path)
    if commits:
        for name, cls in ((old, facts.old_class), (new, facts.new_class)):
            if cls == 'build' and name not in built:
                raise rs.StoreError(f'{path}: no commit of the build {name}')
        old, new = built.get(old, old), built.get(new, new)
    else:
        cm = named_facts(cm, {c: n for n, c in built.items()})
    return charmaps_drawn(cm, facts, no_charmaps_drawn(path, facts),
                          old, new)


# What listed_drawn draws: the names of step 2's list (written to
# step2_changed_collate, sorted), those of them it could not compare
# (in the list's order), its names that are not ASCII, which the list
# leaves out, and step2.listed of the page's data.
Listed = collections.namedtuple('Listed', ['names', 'not_compared',
                                           'not_ascii', 'record'])


def listed_drawn(rules, facts, unread, keyed, aliases):
    """Listed: step 2's list, from RULES ({name: run_store.Rule}), FACTS
    (RulesFacts), UNREAD (the entries of a machine's sources not read),
    KEYED (collation_keys.listed_sources) and ALIASES (each side's
    locale.alias, old first): the one function step 2's "Listed in the
    summary" line, its list file, audit.sh's summary and report_data draw
    it with. The names whose rules differ or were not compared, the
    entries not read, every file the character set check lists, and the
    aliases of each side's locale.alias built from one of those files
    (compare_rules adds the aliases of what it compares itself, but an
    alias of a file the check lists whose rules are the same comes out
    "same" there: false-negative-reviewer, 9.2); those of them it could
    not compare are not_compared_names'. Where step 2 compared nothing,
    no list: 'not compared', with why."""
    if facts.nothing:
        return Listed([], [], [], {'state': 'not compared',
                                   'why': facts.what})
    differs, _, _, listed = sort_out(rules, unread)
    keyed_aliases = set()
    for al in aliases:
        keyed_aliases |= set(g._aliases_reaching(set(keyed), al))
    every = sorted(set(differs) | set(listed) | set(keyed) | keyed_aliases
                   | set(unread))
    names = [n for n in every if n.isascii()]
    not_compared = not_compared_names(names, listed, unread, keyed,
                                      differs, aliases)
    return Listed(names, not_compared, [n for n in every if not n.isascii()],
                  {'state': 'reported',
                   'compared': [n for n in names if n not in not_compared],
                   'not_compared': not_compared})


def listed_from_db(path, during=False):
    """listed_drawn of what the run PATH holds: step 2's rules, its notes,
    its aliases and its character set check (run_store), the run's facts
    (rules_facts) and step 1's entries not read (unread_drawn); None where
    step 2 did not get to its notes, unless DURING (step 2 drawing its
    list before it writes them). A run_store.StoreError or a ValueError
    when the rows cannot be read or do not hold together."""
    import run_store as rs
    rules, notes = rs.rules(path)
    if notes is None and not during:
        return None
    facts = rules_facts(path)
    if facts.nothing:
        return listed_drawn({}, facts, {}, {}, ())
    aliases = rs.aliases(path)
    cm = rs.charmaps(path)
    if aliases is None or cm is None:
        missing = 'aliases' if aliases is None else 'character set check'
        raise rs.StoreError(f'{path}: step 2 compared, and holds no '
                            f'{missing}')
    return listed_drawn(rules, facts, unread_drawn(path, facts),
                        ck.listed_sources(cm), aliases)


def by_name_drawn(facts, charmaps, locales):
    """What step 2 compared, for step 11's cross (locale_order.
    rules_beside) and step2.rules_by_name of the page's data: the route
    (glibc_locale_data.class_route of the classes), the two sides' names,
    whether both are machines' files, why it compared nothing and what it
    says of it (FACTS, RulesFacts), what became of the character set check
    (CHARMAPS: one of report_data.CHARMAPS_STATES and its reason, as
    charmaps_drawn draws it) and, for
    two machines' files it compared, its rules for every measured name
    (LOCALES, rules_by_name; else None)."""
    return {'compared': g.class_route(facts.old_class, facts.new_class),
            'names': [facts.old, facts.new], 'machines': facts.machine,
            'nothing': facts.nothing, 'what': facts.what,
            'charmaps': charmaps, 'locales': locales}


def by_name_from_db(path):
    """by_name_drawn of what the run PATH holds: the run's facts
    (rules_facts), the character set check as
    report_data draws it, a build named by its name (charmaps_from_db),
    and, for two machines' files step 2 compared, its rules for every
    name measured on either machine (rules_by_name) from its rules, its
    aliases, the names measured, the check's facts (collation_keys.
    listed_sources) and step 1's entries not read; None where step 2 did
    not get to its notes or, where it compared nothing, to its character
    set check. A
    run_store.StoreError or a ValueError when the rows cannot be read or
    do not hold together."""
    import run_store as rs
    rules, notes = rs.rules(path)
    if notes is None:
        return None
    facts = rules_facts(path)
    drawn = charmaps_from_db(path)
    if drawn is None:
        if not facts.nothing:
            raise rs.StoreError(f'{path}: step 2 compared, and holds no '
                                f'character set check')
        return None
    cs = drawn[0]
    charmaps = {'state': cs['state'], 'why': cs.get('why')}
    locales = None
    machine_rows(path, facts)       # refused where a machine has none
    if facts.machine and not facts.nothing:
        got = rs.measured(path)
        aliases = rs.aliases(path)
        if got is None or aliases is None:
            missing = ('record of the names it could not trace'
                       if got is None else 'aliases')
            raise rs.StoreError(f'{path}: step 2 compared two machines\' '
                                f'files, and holds no {missing}')
        (names, untraced) = got
        locales = rules_by_name(
            names, aliases, rules, unread_drawn(path, facts),
            ck.listed_sources(rs.charmaps(path), skipped=True),
            {n for un in untraced for n in un})
    return by_name_drawn(facts, charmaps, locales)


def not_beside(by_name):
    """Why step 2's rules are set beside no locale step 11 names, from
    BY_NAME (by_name_drawn), or None: step 2 compared nothing, or not the
    two machines' own locale sources (the tags, when a file holds no
    sources or its build is not of RHEL 8, 9 or 10; or no machine file at
    all). The one sentence locale_order.rules_beside prints and
    report_data's step11.rules_beside says."""
    if by_name['nothing']:
        return f"step 2 compared nothing, {by_name['what']}"
    if not by_name['machines']:
        a, b = by_name['names']
        return (f"step 2 compared the {by_name['compared']} {a} and {b}, "
                f"not the machines' own locale sources")
    return None


# The lines of audit.sh's summary under "-- Listed by step 2", which say
# what the list holds (summary_lines).
SUMMARY_APART = (
    "   Listed because step 2 could not compare them (the reason for each",
    "   one, or for the locale it is an alias of, is in the warnings below):")
SUMMARY_LOCALES = (
    "   These are locales, not spellings. A collation or a database uses one",
    "   when its locale, without the part from the dot up to any @, is in this",
    "   list (sv_SE.UTF-8, sv_SE.utf8 and sv_SE.iso885915 are all sv_SE). The",
    "   list also holds the aliases glibc's locale.alias gives these locales.",
    "   sql/collation_confirmation_template.sql reads collations the same way.")
SUMMARY_C = (
    "   C.UTF-8 is glibc's locale file C, written C in the full list; C.utf8",
    "   and C.UTF-8 are its spellings. A collation or a database whose locale",
    "   is exactly C or POSIX is compared by PostgreSQL itself, without glibc.")


def summary_lines(listed, run, list_path):
    """What audit.sh's summary prints under "-- Listed by step 2", from
    LISTED (listed_drawn), RUN (run_store.read: the order check's words)
    and LIST_PATH, the list file: the names compared, then those step 2
    could not compare, under a line that says why they are listed (their
    reasons are in the warnings, each in its own step's words, an alias's
    under the locale it is built from: 13.31, 17.2), C as C.UTF-8
    (glibc's file C is C.UTF-8: PostgreSQL sorts a locale that is exactly
    C without glibc), the count and the file, and what the names are
    (locales, not spellings: backlog 13.1); else none, nothing compared
    (the order check's word: one commit or one source tree) or nothing
    differs. The order check's `!!`, which every step taking the pair
    prints and the warnings block repeats once, says which, and for two
    machines' files whether their charmaps were read: this line never
    says it again in other words."""
    shown = lambda n: '     ' + ('C.UTF-8' if n == 'C' else n)
    if listed.names:
        out = [shown(n) for n in listed.record['compared']]
        if listed.not_compared:
            out += list(SUMMARY_APART)
            out += [shown(n) for n in listed.not_compared]
        out.append(f"   ({len(listed.names)} name(s); full list: "
                   f"{list_path})")
        out += list(SUMMARY_LOCALES)
        if 'C' in listed.names:
            out += list(SUMMARY_C)
        return out
    if run.nothing_compared in ('commit', 'tree'):
        word = g.class_word(run.old_class, run.new_class)
        return [f"     none -- nothing was compared: the two {word} are one "
                f"commit or one",
                "     source tree (the warnings below say which, and what "
                "that leaves)"]
    return ["     none -- of what step 2 compared, nothing differs; step 2, "
            "above,",
            "     names what it did not compare"]


def summary_from_db(path, list_path):
    """summary_lines of what the run PATH holds (listed_from_db, the
    order check's words), for the list file LIST_PATH: audit.sh's
    summary under "-- Listed by step 2" (glibc_locale_data.py's
    step2-list). A run_store.StoreError where step 2 did not get to the
    end of its list (an empty list would read as nothing changed), or the
    rows cannot be read or do not hold together (a ValueError too)."""
    import run_store as rs
    listed = listed_from_db(path)
    if listed is None:
        raise rs.StoreError(f'step 2 did not get to the end of its list in '
                            f'{path}')
    return summary_lines(listed, rs.read(path), list_path)


def print_listed(got, listed):
    found = listed_bang(got, listed)
    if found is not None:
        step2_warn('rules_not_compared', {}, lambda: found)


def listed_bang(got, listed):
    """(data, block) of the `!!` of the names compare_rules did not
    compare (LISTED, sort_out's), each with its why (GOT, {name: an
    answer with .why}), grouped by why; None where there is none."""
    if not listed:
        return None
    whys = collections.OrderedDict()
    for name in listed:
        why = got[name].why
        if why.startswith('old side: ') and '; new side: ' in why:
            a, b = why[len('old side: '):].split('; new side: ', 1)
            if a == b:
                why = 'both sides: ' + a
        whys.setdefault(why, []).append(name)
    return ({'groups': [{'names': [shown_name(n) for n in names], 'why': why}
                        for why, names in whys.items()]},
            warn_text(
                f"Not compared, so listed in the summary ({len(listed)}): "
                f"the reader could not settle how localedef builds them, or "
                f"LC_COLLATE is stored on one side only, or an alias does "
                f"not resolve on both sides:",
                [f"{', '.join(shown_name(n) for n in names)}: {why}"
                 for why, names in whys.items()]))


def untraced_bang(who, names):
    """(data, block) of the `!!` of the names measured on the machine
    WHO that it could not trace to the charmap they are built with
    (NAMES, [(name, why)], machine_builds' order)."""
    return ({'machine': who,
             'names': [{'name': n, 'why': w} for n, w in names]},
            warn_text(f"{len(names)} locale name(s) measured on {who} "
                      f"could not be traced to the charmap they are "
                      f"built with, so their character set is not "
                      f"compared:", [f"{n}: {w}" for n, w in names]))


# The `!!` step 2 prints, each kind, with the keys its row of the run's
# database keeps besides the kind: what no other table holds (the reasons
# of added_rules_unknown) or the side it is of (the machine of
# names_untraced); step2_items draws the rest of its data and its block
# from the tables, by the function step 2 printed it with. The order
# check's four (ORDER_KINDS) are step 1's kinds too
# (glibc_locale_data.STEP1_KINDS), drawn with step 1's row of the kind.
STEP2_KINDS = {
    'same_commit': (),
    'same_tree_machines': (),
    'same_tree': (),
    'direction_undetermined': (),
    'added_not_at_old': (),
    'added_rules_unknown': ('unread',),
    'c_utf8_no_source': (),
    'c_utf8_differs': (),
    'rules_not_compared': (),
    'names_untraced': ('machine',),
    'charmaps_not_run': (),
    'charmap_builds_unsettled': (),
    'charmap_distro_buildable': (),
    'charmap_search_not_run': (),
    'charmap_sources_missing': (),
    'translit_unsettled': (),
}
ORDER_KINDS = ('same_commit', 'same_tree_machines', 'same_tree',
               'direction_undetermined')


def step2_warn(kind, stored, made, blank=True):
    """A `!!` of step 2 of KIND: under audit.sh (RUN_DB_ENV) written into
    the run's database as (2, its position, KIND, STORED, what of its data
    no other table holds: STEP2_KINDS) and printed as the database draws
    it (step2_items); by hand, printed from what was computed, MADE()
    giving its data and block (node_charmaps.by_hand). After a blank line
    unless not BLANK. Dies when it cannot be written or read back."""
    db = os.environ.get(g.RUN_DB_ENV)
    if not db:
        by_hand(kind, stored, made, blank)
        return
    import run_store as rs
    try:
        pos = rs.write_warning(db, 2, kind, stored)
        drawn = step2_items(db, during=True)
    except (rs.StoreError, ValueError) as e:
        g.die(f"cannot record step 2's `!!`: {e}", 2)
    if pos != len(drawn) - 1:
        g.die(f"step 2's `!!` {pos} of {kind} is not its last", 2)
    if blank:
        print()
    print(drawn[pos][2])


def step2_ended(path):
    """Did step 2 get to the end of its `!!` in the run PATH holds: its
    notes (run_store.rules_notes), which it writes after its last `!!`,
    where it compared (its last row) and where it compared nothing (after
    the order check's `!!`; its character set check, written after them,
    prints none)."""
    import run_store as rs
    return rs.rules(path)[1] is not None


class _Held:
    """What step2_items draws step 2's `!!` from, read from the run PATH
    holds once, when a `!!` needs it."""

    def __init__(self, path):
        self.path = path
        self._got = {}

    def _once(self, what, make):
        if what not in self._got:
            self._got[what] = make()
        return self._got[what]

    def run(self):
        import run_store as rs
        return self._once('run', lambda: rs.read(self.path))

    def order(self):
        # What order_text reads of the run besides a `!!`'s data, as step
        # 1's are drawn (glibc_locale_data.step1_items).
        run = self.run()
        return self._once('order', lambda: (
            g.class_route(run.old_class, run.new_class),
            g.class_word(run.old_class, run.new_class),
            run.machine_old is not None, g._drawn_charmaps(self.path, run)))

    def rows(self):
        import run_store as rs
        return self._once('rows', lambda: rs.rules(self.path))

    def rules(self):
        # What step 2 drew of its rules when it printed them, before its
        # notes (rules_drawn).
        def make():
            rules, _ = self.rows()
            facts = rules_facts(self.path)
            return rules_drawn(rules, None, facts,
                               {} if facts.nothing
                               else unread_drawn(self.path, facts), None)
        return self._once('rules', make)

    def charmaps(self):
        def make():
            got = charmaps_from_db(self.path, commits=True)
            if got is None:
                import run_store as rs
                raise rs.StoreError(f'{self.path}: a `!!` of the character '
                                    f'set check, and no check')
            return got
        return self._once('charmaps', make)

    def untraced(self):
        import run_store as rs
        got = self._once('measured', lambda: rs.measured(self.path))
        if got is None:
            raise rs.StoreError(f'{self.path}: a `!!` of names not traced, '
                                f'and step 2 recorded none')
        return got[1]


def _bang_drawn(kind, stored, held):
    """(data, block) of step 2's `!!` of KIND, from its row's STORED and
    what HELD reads of the run: by the function step 2 printed it with;
    None where what the run holds calls for no such `!!`."""
    import run_store as rs
    if kind in ORDER_KINDS:
        # The order check's: step 1 gave the same (pair_given), and its
        # row keeps what of it no table holds (the direction's detail).
        run = held.run()
        mine = [s for k, s in rs.warnings(held.path, 1) if k == kind]
        if len(mine) != 1:
            raise rs.StoreError(f'{held.path}: step 2 gave the order '
                                f'check\'s `!!` {kind}, and step 1 gave '
                                f'{len(mine)}')
        d = g.step1_data(kind, mine[0], held.path, run)
        return d, g.bang_block(g.order_text(kind, d, *held.order()),
                               g.ORDER_SPLIT[kind])
    if kind == 'added_not_at_old':
        drawn = held.rules()
        return added_bang(drawn, drawn.facts.old)
    if kind == 'added_rules_unknown':
        drawn, unread = held.rules(), stored['unread']
        if not isinstance(unread, dict) or not unread or not all(
                isinstance(n, str) and n in drawn.added
                and isinstance(w, str) and w for n, w in unread.items()):
            raise rs.StoreError(f'{held.path}: rules not known of '
                                f'{unread!r}, not files only the new side '
                                f'has, each with why')
        return unknown_bang(drawn, unread, drawn.facts.old, drawn.facts.new)
    if kind in ('c_utf8_no_source', 'c_utf8_differs'):
        drawn = held.rules()
        f = drawn.facts
        c = held.rows()[0].get('C')
        has = {'old': c is not None and c.trees in ('both', 'old'),
               'new': c is not None and c.trees in ('both', 'new')}
        lacking = [name for name, cls, side in ((f.old, f.old_class, 'old'),
                                                (f.new, f.new_class, 'new'))
                   if cls != 'build' and not has[side]]
        return c_utf8_bang(kind, lacking, 'C' in drawn.differs,
                           held.run().machine_old is not None)
    if kind == 'rules_not_compared':
        return listed_bang(held.rows()[0], held.rules().listed)
    if kind == 'names_untraced':
        run, who = held.run(), stored['machine']
        sides = [s for s, n in (('old', run.old), ('new', run.new))
                 if n == who]
        if len(sides) != 1:
            raise rs.StoreError(f'{held.path}: names not traced on '
                                f'{who!r}, not one side of the run')
        names = held.untraced()[0 if sides[0] == 'old' else 1]
        return (untraced_bang(who, sorted(names.items())) if names
                else None)
    rec, tr = held.charmaps()
    import node_charmaps as nc
    facts = rules_facts(held.path)
    return nc.charmap_bang(kind, rec, tr, charmap_words(facts), facts.old,
                           facts.new)


def step2_called(path, rows):
    """[(kind, what its row keeps)] of the `!!` of step 2 that the rest of the
    run PATH holds calls for, in the order step 2 prints them, once it ended
    (step2_ended): worked out from its rows, never by a function that decides
    one where it is printed (added_bang, listed_bang, c_utf8_bang,
    charmap_bang, sort_out). Where it compared nothing, the order check's
    alone. Of ROWS, step 2's `!!`, it takes added_rules_unknown, one at most,
    whose reasons nothing else tells of."""
    import run_store as rs
    run = rs.read(path)
    out = [(k, {}) for k in g.order_called(run, rs.compared(path).machines)]
    if run.nothing_compared != 'none':
        return out
    rules, _ = rs.rules(path)
    if run.old_class != 'build' and any(
            r.trees == 'new' for n, r in rules.items() if n != 'C'):
        out.append(('added_not_at_old', {}))
    out += [(k, d) for k, d in rows if k == 'added_rules_unknown'][:1]
    if any(r.state == glibc_tree.NOT_COMPARED
           and r.trees in ('both', 'neither') for r in rules.values()):
        out.append(('rules_not_compared', {}))
    c = rules.get('C')
    if any(cls != 'build' and (c is None or c.trees not in ('both', side))
           for side, cls in (('old', run.old_class), ('new', run.new_class))):
        out.append(('c_utf8_no_source', {}))
    elif c is not None and c.state == glibc_tree.DIFFERS:
        out.append(('c_utf8_differs', {}))
    traced = rs.measured(path)
    if traced is not None:
        out += [('names_untraced', {'machine': name}) for name, untraced in
                zip((run.old, run.new), traced[1]) if untraced]
    cm = rs.charmaps(path)
    if cm is None:
        raise rs.StoreError(f'{path}: step 2 compared, and holds no '
                            f'character set check')
    for kind, there in (
            ('charmaps_not_run', cm.check['state'] == 'not run'),
            ('charmap_builds_unsettled', cm.builds['unsettled']),
            ('charmap_distro_buildable', cm.builds['distro']),
            ('charmap_search_not_run', cm.unsearched),
            ('translit_unsettled', cm.builds['translit unsettled']),
            ('charmap_sources_missing', cm.check['not_compared'])):
        if there:
            out.append((kind, {}))
    return out


def step2_items(path, during=False):
    """[(kind, data, block)] of step 2's `!!` in the run's database PATH,
    in order: each drawn from its row and what the database holds by the
    function step 2 printed it with (_bang_drawn), a build named by its
    commit as step 2 gives it to its stream, which prints its name
    (step2_said names it); None where step 2
    did not get to the end of its `!!` (step2_ended), unless DURING
    (step 2 drawing what it prints). A run_store.StoreError or a
    ValueError when a row is not one step 2 writes, what the database
    holds calls for no such `!!`, or, once step 2 ended, its rows are not
    those the rest of the run calls for (step2_called,
    run_store.bangs_held)."""
    import run_store as rs
    if not during and not step2_ended(path):
        return None
    held = _Held(path)
    out = []
    rows = rs.warnings(path, 2)
    if step2_ended(path):
        rs.bangs_held(path, 2, rows, step2_called(path, rows))
    for i, (kind, stored) in enumerate(rows):
        if kind not in STEP2_KINDS:
            raise rs.StoreError(f'{path}: `!!` {i} of step 2 is of kind '
                                f'{kind!r}, which step 2 does not give')
        if sorted(stored) != sorted(STEP2_KINDS[kind]):
            raise rs.StoreError(f'{path}: `!!` {i} of step 2, {kind}, holds '
                                f'{sorted(stored)}, not '
                                f'{sorted(STEP2_KINDS[kind])}')
        got = _bang_drawn(kind, stored, held)
        if got is None:
            raise rs.StoreError(f'{path}: `!!` {i} of step 2, {kind}, which '
                                f'what the run holds calls for none of')
        out.append((kind, got[0], got[1]))
    return out


def step2_said(path):
    """step2_items with each build's commit named, in the text and in each
    value of the data, as step 2's stream prints it (glibc_locale_data.
    named): what the summary repeats and what the page's data holds. None where
    step 2 did not get to the end of its `!!`."""
    import run_store as rs
    items = step2_items(path)
    if items is None:
        return None
    names = {c: n for n, c in rs.builds(path).items()}
    return [(k, g.named_data(d, names), g.named(t, names))
            for k, d, t in items]


def main(argv):
    ap = argparse.ArgumentParser(
        description="Compare the sort rules localedef builds for every "
                    "locale on the two sides, every copy followed, and the "
                    "charmaps the SUPPORTED builds use (or, for two "
                    "machines' own files, the builds measured on each) and "
                    "the collating elements they build out of "
                    "transliterations.")
    side_help = ("a glibc tag, or a build named as `rpm -q glibc` names it "
                 "(glibc-2.34-283.el9_8)")
    ap.add_argument('old_tag', help=side_help)
    ap.add_argument('new_tag', help=side_help)
    ap.add_argument('--repo', help="path to the glibc clone (autodetected)")
    opts = ap.parse_args(argv)
    with g.reading_chars_once():
        return _main(opts)


def _main(opts):
    repo = g.find_repo(opts.repo)
    # Each side a tag or a build (step_sides): from here on git reads a
    # build by its commit, and every line printed names it by its name.
    # The names are kept for the lists, which audit.sh's summary points to.
    (old_side, new_side), commits = g.step_sides(repo, opts.old_tag,
                                                 opts.new_tag)
    old_name, new_name = opts.old_tag, opts.new_tag
    old, new = g._ref(old_side), g._ref(new_side)
    slug = g.pair_slug(old_name, new_name)

    # Which of the two is newer, asked of git rather than assumed, and
    # whether the two compare anything at all.
    _, nothing = g.pair_check(repo, old_side, new_side, commits=commits,
                              bang=step2_warn)

    # The corpus floor (list_tree_ids dies below it), and the blob ids the
    # character set check compares.
    ids = {}
    for tag in (old, new):
        if tag not in ids:
            _, ids[tag] = g.list_tree_ids(
                repo, tag, [ck.CHARMAPS_DIR + '/', g.SUPPORTED])

    # git's list of the files that differ: where a file was renamed to,
    # which Removed gives beside it (what is gone it takes from
    # compare_rules' answer); and the files whose content changed, whose
    # two texts the transliteration check compares (collation_keys: an
    # LC_CTYPE that changed builds a collating element otherwise). Through
    # git_diff, so the reader's git config cannot change it.
    status, _ = split_raw(g.git_diff(
        repo, ['--raw', '--find-renames', f'{old}..{new}', '--',
               g.LOCALES_DIR + '/']))
    renamed_to, content_changed, new_path = {}, [], {}
    for line in status:
        parts = line.split('\t')
        if parts[0].startswith('R'):
            renamed_to[os.path.basename(parts[1])] = os.path.basename(
                parts[2])
            content_changed.append(parts[1])
            new_path[parts[1]] = parts[2]
        elif parts[0] == 'D':
            # Gone: Removed lists it from compare_rules' answer, which
            # names every file of either tree (rule_rows, sort_out).
            continue
        elif parts[0] != 'A':
            content_changed.append(parts[1])
            new_path[parts[1]] = parts[1]

    tsv = os.path.join(g.OUT_DIR, f"step2_rules_characters.{slug}.tsv")
    machine = g.is_machine(old_side) and g.is_machine(new_side)
    db = os.environ.get(g.RUN_DB_ENV)

    def stored(write, by_hand, during):
        # What step 2 prints of its rules, its characters file and its
        # Removed list: under audit.sh (RUN_DB_ENV), drawn from the run's
        # database (rules_from_db) once WRITE has written its part there;
        # by hand, nothing written, the drawing of what was computed
        # (BY_HAND), by the same function (rules_drawn).
        if not db:
            return by_hand()
        import run_store as rs
        try:
            write(db)
            return rules_from_db(db, during)
        except (rs.StoreError, ValueError) as e:
            g.die(f"cannot record step 2's rules: {e}", 2)

    # The two sides, their classes, whether anything is compared and whether
    # both are machines' files:
    # under audit.sh what the run holds of them (rules_facts), with the
    # entries of the machines' sources not read that step 1 wrote
    # (unread_drawn); by hand, what this step read (no machine's file is
    # read by hand: glibc_locale_data.machine_folders).
    if db:
        import run_store as rs
        try:
            facts = rules_facts(db)
            unread = {} if nothing else unread_drawn(db, facts)
        except (rs.StoreError, ValueError) as e:
            g.die(f"cannot read back what the run holds for step 2's "
                  f"rules: {e}", 2)
    else:
        classes = (g.side_class(repo, old_side), g.side_class(repo, new_side))
        facts = RulesFacts(
            old_name, new_name, *classes, machine, nothing or None,
            nothing_what(nothing, g.class_word(*classes), machine,
                         machine and g.machines_charmaps(old_side, new_side))
            if nothing else None)
        unread = {}

    found = []

    def charmaps_stored(cm):
        # What step 2 prints of its character set check and of its
        # transliterations: under audit.sh (RUN_DB_ENV), drawn from the
        # run's database (charmaps_from_db) once CM, the check's facts, is
        # written there (reason_once); by hand, nothing written, drawn from
        # CM by the
        # same function (charmaps_drawn), and CM kept for the list
        # (collation_keys.listed_sources); a build named by its commit,
        # sides and reasons, which the stream prints by name
        # (glibc_locale_data.named).
        found.append(cm)
        if not db:
            return charmaps_drawn(cm, facts, [], old, new)
        import run_store as rs
        try:
            rs.write_charmaps(db, reason_once(db, facts, cm))
            return charmaps_from_db(db, commits=True)
        except (rs.StoreError, ValueError) as e:
            g.die(f"cannot record step 2's character set check: {e}", 2)

    if nothing:
        # A tree compared with itself answers "the same" for every locale
        # the reader settles: nothing was compared, and that is said first.
        # A commit given as a side is no tag (16.155): the pair is then two
        # sides, as pair_check says it (nothing_what).
        import run_store as rs
        drawn = stored(lambda p: rs.write_rules_notes(p, None),
                       lambda: rules_drawn({}, rs.RulesNotes(None), facts,
                                           unread, None), during=False)
        what = drawn.record['why']
        print(_fill(f"Rules: not compared, {what}.", '', '   '))
        # Nor the character sets: one commit, one tree, or, for one source
        # tree of two machines' files one of which holds no charmaps
        # (never "the same charmaps": a file without them left them out of
        # its commit, and none was read), not read, with each file's own
        # reason, which no other line of the run carries for one tree
        # (charmaps_drawn).
        cs, _ = charmaps_stored(charmap_check('nothing'))
        print(_fill(cs['text']['line'], '', '   '))
        for why in cs.get('why', []):
            print(_fill(why, '  '))
        # The list: none, drawn as on the compared route (listed_drawn).
        names = listed_drawn({}, facts, {}, {}, ()).names
        g.write_list(f"step2_rules_characters.{slug}.tsv", drawn.characters)
    else:
        early = (predates_lr_getc_fix(repo, old),
                 predates_lr_getc_fix(repo, new))
        pre = lr_getc_sides(repo, early, (old, new))
        builds = glibc_tree.builds_at(repo, [old, new], pre)
        # A machine's commit holds the tag's keyword tables, not its
        # build's: read with what the build's RHEL major adds
        # (glibc_tree.build_at).
        for sd in (old_side, new_side):
            if g.is_machine(sd):
                builds[g._ref(sd)] = glibc_tree.build_at(
                    repo, g._ref(sd), g._asked(sd.build))
        old_tree = glibc_tree.Tree.at_tag(repo, old, builds[old])
        new_tree = glibc_tree.Tree.at_tag(repo, new, builds[new])
        aliases = (g.locale_aliases(repo, old), g.locale_aliases(repo, new))
        # A machine's file holds no SUPPORTED: what it builds is what was
        # measured on it.
        supported = tuple(
            _measured(sd, al) if g.is_machine(sd) else g.supported_map(repo, t)
            for sd, al, t in ((old_side, aliases[0], old),
                              (new_side, aliases[1], new)))
        got = glibc_tree.compare_rules(old_tree, new_tree, aliases)
        # compare_rules' answer as step 2 keeps it, with the names the new
        # side builds each file only it has under (SUPPORTED's, or those
        # measured on the new machine), stored before anything of it is
        # printed: the text below, the characters file and the Removed list
        # are what rules_drawn draws of it.
        import run_store as rs
        rows = rule_rows(got, old_tree, new_tree, renamed_to)
        for n in sort_out(rows, unread)[1]:
            if supported[1].get(n):
                rows[n] = rows[n]._replace(spellings=list(supported[1][n]))
        def write_rules(p):
            # The aliases compare_rules answered with, before its answers:
            # the list (listed_drawn) reads both.
            rs.write_aliases(p, aliases)
            rs.write_rules(p, rows)
        drawn = stored(write_rules,
                       lambda: rules_drawn(rows, None, facts, unread,
                                           None),
                       during=True)
        differs, added, listed = drawn.differs, drawn.added, drawn.listed
        rec = drawn.record

        print(_fill(f"The sort rules localedef builds for each locale at "
                    f"{old_name} and at {new_name}, every `copy` followed, "
                    f"compared statement by statement:", ''))
        print(_fill(TOTALS_WORDS.format(**rec['totals']), '  '))
        print(_fill(NOT_COMPARED_HERE, '  '))
        print_differs(rec['differ'], tsv)
        g.write_list(f"step2_rules_characters.{slug}.tsv", drawn.characters)
        unresolved = new_tree.unresolved()
        print_added(drawn, old_name,
                    {n: unresolved[n] for n in added if n in unresolved},
                    new_name)
        print_removed(drawn, new_name)
        print_listed(rows, listed)
        if rec['unread']:
            print()
            print(_fill(f"{UNREAD_WORDS} ({len(rec['unread'])}): "
                        + ', '.join(f"{x['name']} ({'; '.join(x['why'])})"
                                    for x in rec['unread']),
                        '', '  '))
        print_c_utf8(((old_side, old_tree, old_name),
                      (new_side, new_tree, new_name)), differs)

        # The character set check, with what this step lists already. It
        # reads both texts of every content-changed file, in one batch with
        # SUPPORTED and what CharmapReads adds: given none, the
        # transliteration check said no LC_CTYPE changed over a changed
        # translit_neutral (found writing the 9.2 tests). A file of git's
        # list that comes back unread is refused, never read as absent.
        new_paths = sorted({new_path[p] for p in content_changed})
        charmap_reads = CharmapReads(old, new, ids, content_changed,
                                     new_paths)
        read = g.read_blobs_at(repo, [(old, content_changed),
                                      (new, new_paths), (new, [g.SUPPORTED])]
                               + charmap_reads.groups)
        (old_contents, old_missing), (new_contents, new_missing) = read[:2]
        g.require_read(old, content_changed, old_missing,
                       'the transliteration check')
        g.require_read(new, new_paths, new_missing,
                       'the transliteration check')
        if not machine:
            # Reads ahead from SUPPORTED's builds, which a machine's file
            # does not hold.
            charmap_reads.prefetch(repo, read[3:], old_contents,
                                   new_contents, read[2])
        side_old, side_new, sup = charmap_reads.sides(
            read[3:], old_contents, new_contents, read[2])
        sources = set(old_tree.names) | set(new_tree.names)
        already = {n for n in differs + listed if n in sources}
        if machine:
            measured, unmapped, why = machine_builds(
                repo, (old_side, new_side), aliases)
            # The names each machine could not trace to its charmap,
            # which the `!!` below names, beside the names measured on each
            # machine, which step 11 wrote (its verdicts) and these must be:
            # what step 11's cross reads of step 2 (by_name_from_db).
            if db:
                try:
                    rs.write_traced(db, (_measured_names(old_side),
                                           _measured_names(new_side)),
                                      untraced_by_side(
                                          unmapped, g.label(old_side),
                                          g.label(new_side)))
                except (rs.StoreError, ValueError) as e:
                    g.die(f"cannot record the names not traced: {e}", 2)
            for who, names_ in unmapped or ():
                step2_warn('names_untraced', {'machine': who},
                           lambda who=who, names_=names_: untraced_bang(
                               who, names_))
            if why:
                not_run_kept(charmaps_stored, why)
            else:
                check_charmaps(
                    charmap_reads, repo, side_old, side_new, sup, already,
                    charmap_words(facts), builds=measured,
                    draw=charmaps_stored)
        else:
            check_charmaps(
                charmap_reads, repo, side_old, side_new, sup, already,
                charmap_words(facts), draw=charmaps_stored)

        # The list (listed_drawn): under audit.sh drawn from the run's
        # database, by hand from what this step found, by the same
        # function.
        if db:
            try:
                lst = listed_from_db(db, during=True)
            except (rs.StoreError, ValueError) as e:
                g.die(f"cannot draw step 2's list: {e}", 2)
        else:
            lst = listed_drawn(rows, facts, unread,
                               ck.listed_sources(found[-1]), aliases)
        names, not_ascii = lst.names, lst.not_ascii
        print()
        print(_fill(f"Listed in the summary ({len(names)}): "
                    + (', '.join(shown_name(n) for n in names) or 'none'),
                    '', '  '))
        # SUPPORTED's note: a machine's file holds no SUPPORTED, and what a
        # machine builds is what was measured on it (step 11). The two notes
        # are stored last: they say step 2 got there.
        unbuilt = None if machine else [
            n for n in names if n in sources
            and n not in supported[0] and n not in supported[1]]
        drawn = stored(lambda p: rs.write_rules_notes(p, unbuilt),
                       lambda: rules_drawn(rows, rs.RulesNotes(unbuilt),
                                           facts, unread, not_ascii),
                       during=False)
        ub = drawn.record['unbuilt']
        if ub['state'] == 'listed' and ub['names']:
            print(_fill("Not listed in localedata/SUPPORTED (not built by "
                        "default, so normally absent from `locale -a`): "
                        + ', '.join(ub['names']), '  '))
        if drawn.record['not_ascii']:
            print(_fill("Not listed: alias(es) whose name is not ASCII; "
                        "PostgreSQL never imports such a name as a "
                        "collation: " + ', '.join(drawn.record['not_ascii']),
                        '  '))

    # Its `!!`, held to what it wrote of the rest (step2_items).
    if db:
        try:
            step2_items(db)
        except (rs.StoreError, ValueError) as e:
            g.die(f"step 2's `!!`: {e}", 2)
    # Written whether or not it is empty, and named after the pair: an
    # empty file for THIS pair is a different fact from a leftover one.
    g.write_list(f"step2_changed_collate.{slug}.txt", names)
    g.write_list(f"step2_removed_locales.{slug}.txt",
                 [f"# locale files at {drawn.facts.old} and not at "
                  f"{drawn.facts.new}"]
                 + [removed_line(*r) for r in drawn.removed_rows])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
