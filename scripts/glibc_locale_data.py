#!/usr/bin/env python3
"""
Shared helpers for reading glibc locale data out of a git clone.

The scripts in this directory need the same handful of primitives: locate the
glibc clone and read blobs at a tag. They used to each spawn one `git show`
per locale file (~350 subprocesses) with a 30s timeout and an ignored return
code, so a slow blob fetch on a `--filter=blob:none` clone silently dropped
files from the analysis and the locale was reported unaffected. Everything
here fails loudly instead, and blobs are read in a single
`git cat-file --batch` stream.

Also runnable directly; audit.sh uses sides, order-words, resolve,
machines, latest, step2-list, step2-removed, warnings and pair-slug, and
the project's CI uses provenance:
  python3 glibc_locale_data.py provenance <tag> [<tag> ...]
  python3 glibc_locale_data.py order-words <run database>
      for audit.sh, after the sides: the order check's words the sides
      wrote into the run's database (write_order_words), the direction
      (same, forward, undetermined), whether nothing is compared (commit,
      tree, none) and each side's class (tag, commit, build), then the
      pair's word drawn from the two classes (tags, builds, sides;
      class_word), on one line
  python3 glibc_locale_data.py pair-slug <old> <new>
  python3 glibc_locale_data.py sides <old> <new>
      what the run compares (compared_sides), printed under audit.sh's
      "What was compared": each side a tag of the clone, or a build named as
      glibc-2.34-283.el9_8, fetched and made a commit of the clone
      (build_sources), or, under audit.sh given each machine's file, made
      a commit from that file with nothing fetched (machine_side, through
      machine_folders); checks the order and the floor and prints the
      provenance and where PostgreSQL warns about a collation's version
      between the sides; under audit.sh it also records each build's commit for
      the steps after it (RUN_DB_ENV), writes what it prints of the tags,
      the machines (but their measurements, which step 11 wrote), the
      rebuilt builds and the glibc versions, each
      side's class and each of its `!!` into the run's database and
      prints them from there (compared_record, step1_items), then writes
      the order check's words (write_order_words) and, last, holds its `!!`
      to the rest of what it wrote (step1_items)
  python3 glibc_locale_data.py resolve --to F <old> <new>
      for audit.sh, before anything runs: writes to F `<side>\t<kind>` a
      line each, the side without the architecture `rpm -q` prints
      (without_arch), kind `tag` or `build` (is_build_name); latest-elN is
      a build with a third field `latest`
  python3 glibc_locale_data.py machines --to F <old> <new> <old_build>
          <new_build> <old_folder> <new_folder>
      for audit.sh, given each machine's file: <old_build> and <new_build>
      are what `rpm -q glibc` printed on each, each folder that file laid
      out (whether it holds locales/, else the sources-not-included
      reason); writes to F, a line each, the side the run reads, its
      kind and its upstream tag, and prints which each side reads; under
      audit.sh (RUN_DB_ENV) writes what it read of each side into the
      run's database first and prints what that draws (step0_draw)
  python3 glibc_locale_data.py latest --to F <old> <new>
      for audit.sh, once: writes to F each side a line, latest-elN
      replaced by the newest build of RHEL N the mirror lists, and prints
      which it took; under audit.sh (RUN_DB_ENV) writes what it resolved
      of each N into the run's database first and prints what that draws
      (latest_draw)
  python3 glibc_locale_data.py step2-list <run database> <list file>
      for audit.sh's summary, after step 2: the lines under "-- Listed
      by step 2", step 2's list drawn from the run's database
      (filter_lc_collate_changes.summary_from_db) by the function step 2
      drew it with (listed_drawn), naming <list file> as the full list;
      refused where step 2 did not get to the end of its list
  python3 glibc_locale_data.py step2-removed <run database> <list file>
      for audit.sh's summary, after step 2: the locale files the old side
      has and the new side does not, as its "-- Removed" block names them,
      drawn from the run's database (filter_lc_collate_changes.
      removed_from_db), naming <list file> as the full list; refused where
      step 2 did not get to the end of its rules
  python3 glibc_locale_data.py warnings <run database>
      for audit.sh's summary: the `!!` of steps 0, 1 and 2, drawn from the
      run's database, each block once (warning_blocks); refused where a
      step left none of what it always leaves, or other `!!` than the rest
      of the run calls for
"""
import collections
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import textwrap

LOCALES_DIR = 'localedata/locales'
SUPPORTED = 'localedata/SUPPORTED'

# Where a build's commit lives in the clone (build_sources.build_ref): its
# own namespace, outside refs/tags, so `git describe` never reads a build as
# a release and no bare name resolves to it.
BUILD_REFS = 'refs/pg-glibc-audit/builds/'
# The committer of every commit build_sources.build_commit makes. A step that
# resolves its refs refuses a commit with it (refuse_build_commits): such a
# commit holds the upstream tag's tree outside localedata/ and locale/, so
# read as a tag it hides the build's patches to strcoll's code.
BUILD_EMAIL = 'pg-glibc-audit@invalid'

# Fewer files than this under localedata/locales/ is not a glibc locale corpus.
# The five pinned tags carry 286 (2.12), 312 (2.17), 353 (2.28), 355 (2.34) and
# 366 (2.39). Read by below_floor alone, which side() applies to every side,
# a tag's or a machine's. The tag modes once did not check at all, so a tag
# whose tree lacks localedata/locales/ or holds too few files -- a
# restructured checkout, a tag of an old glibc -- produced "0 files
# changed", "No locale uses ellipsis ranges here" and exit 0.
MIN_LOCALE_FILES = 200


def below_floor(count):
    """The floor, when `count` locale files are too few to be a glibc locale
    corpus; None when they are enough.

    The one place that reads MIN_LOCALE_FILES. Every side that holds files
    (side(), through _require_corpus: a tag, a build's commit or a
    machine's commit) is refused by the same number: two copies of it
    drift."""
    return MIN_LOCALE_FILES if count < MIN_LOCALE_FILES else None


# A directory entry becomes a path and a git argument. read_blobs' batch
# protocol desynchronises on an embedded newline, and audit.sh already made
# this decision for the same reason.
SAFE_NAME = re.compile(r'^[A-Za-z0-9_@.+-]+$')


def shown(name):
    """`name` as a message or a list line can carry it: bare when it is a
    plain file name (SAFE_NAME, the characters a locale file name is made
    of), else ascii(), quoted with every character outside printable ASCII
    escaped. Defined by what is safe to print rather than by what is not:
    the empty name (cases c17 and c54), a blank, a comma, a newline, a
    control character, a character that draws as nothing visible
    (U+3164) and a combining mark all fall outside it
    (false-negative-reviewer, rounds 1 to 3 of 13.44). fullmatch, not
    SAFE_NAME.match: `$` also matches before a final newline, so "zz\\n"
    passed the check and was written as two lines."""
    return name if SAFE_NAME.fullmatch(name) else ascii(name)


def unshown(text):
    """The name shown() printed as TEXT: TEXT itself when bare, else the
    string ascii() wrote, read back; a ValueError for text shown() does
    not print."""
    import ast
    if SAFE_NAME.fullmatch(text):
        return text
    try:
        name = ast.literal_eval(text)
    except (ValueError, SyntaxError) as e:
        raise ValueError(f'{text!r} is no name as shown() prints it: {e}')
    if not isinstance(name, str) or shown(name) != text:
        raise ValueError(f'{text!r} is no name as shown() prints it')
    return name


def node_entries(root):
    """Depth-1 regular files with usable names, plus everything skipped.

    Every skipped entry is returned so it can be printed. An unreported skip
    shrinks the corpus, and a smaller corpus produces a cleaner answer.
    """
    names, skipped = [], []
    for entry in sorted(os.listdir(root)):
        path = os.path.join(root, entry)
        if entry.startswith('.'):
            skipped.append((entry, 'dotfile'))
        elif os.path.islink(path):
            skipped.append((entry, 'symlink'))
        elif os.path.isdir(path):
            skipped.append((entry, 'directory'))
        elif not os.path.isfile(path):
            skipped.append((entry, 'not a regular file'))
        elif not SAFE_NAME.match(entry):
            skipped.append((entry, 'unsafe name'))
        else:
            names.append(entry)
    return names, skipped


# Prepended to every git invocation. `git diff` obeys the user's config, and
# these four settings were the first measured to change the text this tool
# parses. Measured with git 2.50 on the
# 2.34..2.39 pair: diff.noprefix=true drops the a/ b/ that the file-header
# regex in filter_lc_collate_changes.py expects (the step then dies, correctly,
# with "the diff does not cover"); diff.renameLimit=1 turns the one rename into
# delete+add with only a warning on stderr, so the added file lands in "not
# analysed" -- silently; diff.renames=false does the same; color.ui=always
# writes escape codes
# into the pipe. -c on the command line outranks every configuration source.
# diff.srcPrefix/dstPrefix replace the a/ b/ as noprefix does (git 2.54):
# step 2 then died saying "Drop --diff-file" when none was passed. The two
# settings below them move where a hunk starts and ends. For the diffs a step
# reads, git_diff's flags already hold them -- and only the flag beats a
# per-driver `diff.<driver>.algorithm` from the reader's attributes file --
# so here they are for any other git call, not the guarantee.
GIT_CONFIG_OVERRIDES = ['-c', 'color.ui=false',
                        '-c', 'diff.noprefix=false',
                        '-c', 'diff.mnemonicPrefix=false',
                        '-c', 'diff.srcPrefix=a/',
                        '-c', 'diff.dstPrefix=b/',
                        '-c', 'diff.renames=true',
                        '-c', 'diff.renameLimit=0',
                        '-c', 'diff.algorithm=myers',
                        '-c', 'diff.indentHeuristic=true']

# Every `git diff` whose TEXT a step reads goes through git_diff() and carries
# these. On a machine with no configuration none of them changes the text --
# the locale sources are text, so even --text is what git would do anyway.
# Each one is here because a setting this run does not control changed that
# text and a step read the result as an answer. Measured with git 2.50 for
# step 5 (deleted in step 9.3; its cases are kept as the evidence for each
# flag) and git 2.54 for step 2:
#
#   --text         `-diff` or `binary` in the reader's core.attributesFile makes
#                  git print "Binary files a/x and b/x differ" -- no hunk. With
#                  `localedata/locales/* -diff`, step 2 put every locale in
#                  'other', and the full audit of 2.28..2.34 printed "Reindex:
#                  none" at exit 0 over or_IN and sv_SE.
#   --no-textconv  a `diff.<driver>.textconv` reached the same way. Git numbers
#                  the hunks on the converted text, and step 2 places them on
#                  the raw file: a textconv that prepends 300 lines lost sv_SE
#                  at exit 0. One that empties both sides left step 5 an EMPTY
#                  diff, which its hunk-less guard never sees.
#   --no-ext-diff  `diff.external`, or GIT_EXTERNAL_DIFF in the environment
#                  (which beats config, so pinning config alone is not
#                  enough). GIT_EXTERNAL_DIFF=/usr/bin/true made all 39 files
#                  step 5 diffs over 2.28..2.34 read as unchanged, with 6 hunks
#                  in ld-collate.c alone.
#   --no-color     `color.diff` beats the `color.ui=false` above (more specific
#                  wins). With `color.diff.frag=normal` the hunk headers stay
#                  plain so they still match, every body line starts with an
#                  escape, each hunk comes back empty and therefore all-noise,
#                  and step 5 printed its clean sentence over the pair that
#                  carries Bug 22668.
#   --inter-hunk-context=0
#                  how far apart two changes must be to stay two hunks.
#                  diff.interHunkContext=50 merges them: step 5 counts 31 hunks
#                  over 2.34..2.39 instead of 52, and step 2 flags 5 files over
#                  2.28..2.34 instead of 2. Noise, not a hidden change, but a
#                  published number must not move with a reader's config.
#   --diff-algorithm=myers, --indent-heuristic
#                  patience and histogram pair the same changed lines into
#                  different hunks: 731 `>>` lines in step 5 instead of 733, and
#                  a different list of changed characters in step 2. Nothing
#                  hidden -- again a number that moved. The flag, not the
#                  `-c diff.algorithm` above, is what holds: `* diff=alg` with
#                  `diff.alg.algorithm=patience` beats the setting.
#
# The context count is not here: no step reads context lines since step 5
# was deleted (step 9.3), and GIT_DIFF_OPTS would beat it, so run_git drops
# it from the environment.
DIFF_FLAGS = ['--text', '--no-textconv', '--no-ext-diff', '--no-color',
              '--inter-hunk-context=0', '--diff-algorithm=myers',
              '--indent-heuristic']


# What localedef's line reader counts as space (isspace in the C locale).
# Python's str.strip() also strips U+00A0 and other Unicode spaces, which
# glibc reads as part of a word.
_SPACE = ' \t\n\r\f\v'

# The two directives, in the one place _glibc_chars reads them.
_DIRECTIVE_RE = re.compile(r'(comment_char|escape_char)[ \t\r\f\v]+(\S)')


# glibc's symbolic notation for a character. localedef decodes it wherever a
# string is read (locale/programs/linereader.c, get_string), so
# `copy "<U0069><U0073><U006F>..."` names iso14651_t1 as surely as spelling it
# out -- and ky_KG and uk_UA spell it exactly that way at glibc-2.12 and 2.17.
# Left undecoded, those two dropped out of the iso14651_t1 closure and the
# floor pair reported them as unaffected.
_UCHAR_RE = re.compile(r'<U([0-9A-Fa-f]{4,8})>')


def die(msg, code=2):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(code)


def _is_glibc_clone(path):
    """Is `path` a git clone of glibc?

    Asked of git, not of the filesystem. compared_sides clones with
    `--no-checkout`, so the clone has no working tree at all and a
    `localedata/locales` directory never appears on disk -- every step used to
    die asking for the clone on the very run that had just made it.
    """
    if not os.path.isdir(path):
        return False
    if run_git(['rev-parse', '--git-dir'], path, allow_fail=True).returncode != 0:
        return False
    if os.path.isdir(os.path.join(path, LOCALES_DIR)):
        return True
    # No working tree: ask the object store instead. `--filter=blob:none`
    # keeps every tree, so this needs no network.
    return run_git(['cat-file', '-e', f'HEAD:{LOCALES_DIR}'],
                   path, allow_fail=True).returncode == 0


def find_repo(explicit=None):
    """Locate the glibc clone.

    Accepts being run from the clone itself, from scripts/, or from the repo
    root, so that a wrong working directory can no longer produce an empty
    diff that later gets mistaken for "nothing changed".
    """
    candidates = []
    if explicit:
        candidates.append(explicit)
    else:
        here = os.path.dirname(os.path.abspath(__file__))
        candidates += [os.getcwd(),
                       os.path.join(os.getcwd(), 'glibc'),
                       os.path.join(here, 'glibc'),
                       os.path.join(here, os.pardir, 'glibc')]
    for c in candidates:
        if _is_glibc_clone(c):
            return os.path.abspath(c)
    die("could not find the glibc clone (no git repository containing "
        "localedata/locales among the paths tried). Run ./audit.sh "
        "first, which makes it, or pass --repo <path-to-glibc-clone>.")


def run_git(args, repo, allow_fail=False):
    """Run git, aborting on failure unless explicitly allowed.

    `allow_fail=True` is for EXISTENCE PROBES only -- where the caller inspects
    `returncode` and a non-zero exit is itself the answer. Never use it to
    READ CONTENT. git prints nothing on stdout when it fails, so a suppressed
    failure is indistinguishable from "there is nothing here", and in this
    tool "nothing here" means "this file did not change" -- a clean verdict,
    produced by not having looked. That is what
    `report_file` and `check_paths` used to do, on a --filter=blob:none clone
    whose fetches really do fail:

        fatal: could not fetch <oid> from promisor remote

    `cat-file --batch` does NOT fail that way: it exits 0 and prints the
    unfetchable blob as `missing` (read_blobs).
    """
    # GIT_DIFF_OPTS is applied AFTER the command line, so `-U3` on the argv
    # does not win: measured, `GIT_DIFF_OPTS=-u0 git diff -U3` returns zero
    # context lines, and step 5's comment tracking (deleted in step 9.3), which
    # read those lines, then hid a comment that closes on one. It is dropped
    # rather than overridden because there is no flag that outranks it.
    env = {k: v for k, v in os.environ.items() if k != 'GIT_DIFF_OPTS'}
    p = subprocess.run(['git', *GIT_CONFIG_OVERRIDES, *args], cwd=repo,
                       capture_output=True, env=env)
    if p.returncode != 0 and not allow_fail:
        die(f"`git {' '.join(args)}` failed in {repo}:\n"
            f"{p.stderr.decode('utf-8', 'replace').strip()}")
    return p


def git_diff(repo, args):
    """`git diff` with DIFF_FLAGS, decoded: the one way a step reads a diff.

    The flags lived in step 5's single call until step 2 was found reading a
    diff shaped by the reader's attributes file (DIFF_FLAGS, above). A step
    that asks git for a diff through here cannot forget one of them.
    """
    return run_git(['diff', *DIFF_FLAGS, *args],
                   repo).stdout.decode('utf-8', 'replace')


_COMMIT_LINE_RE = re.compile(rb'([0-9a-f]{40}|[0-9a-f]{64}) commit \d+')


def resolve_commits(repo, refs):
    """{ref: commit id} for each ref that names a commit, asked of git in ONE
    `cat-file --batch-check` rather than one `rev-parse` per ref.

    Each request line gets one answer line, in order, at exit 0: the commit,
    or the request followed by `missing` or `ambiguous`. A ref with a newline
    in it would be two requests, so it is not sent and stays unresolved.
    Measured with git 2.54 on the pinned clone against what this replaced,
    `rev-parse --verify <ref>^{commit}`: the same commit for tags and for
    full and short ids, and unresolved wherever rev-parse exits 1 -- a name
    that does not exist, an ambiguous short id, a tree, an empty name, a name
    with spaces or a leading `-`, a tag spelt in the other Unicode form once
    the refs are packed.

    An answer it cannot read dies: a ref left out of the result is called
    missing by check_refs, so an unread line must not become one.
    """
    asked = [r for r in refs if '\n' not in r]
    if not asked:
        return {}
    # Bytes, as argv carries them: a ref that is not UTF-8 is sent as given,
    # and git echoes it back byte for byte.
    requests = [f'{r}^{{commit}}'.encode('utf-8', 'surrogateescape')
                for r in asked]
    env = {k: v for k, v in os.environ.items() if k != 'GIT_DIFF_OPTS'}
    p = subprocess.run(['git', *GIT_CONFIG_OVERRIDES, 'cat-file',
                        '--batch-check'], cwd=repo, env=env,
                       input=b''.join(q + b'\n' for q in requests),
                       capture_output=True)
    if p.returncode != 0:
        die(f"`git cat-file --batch-check` failed in {repo}:\n"
            f"{p.stderr.decode('utf-8', 'replace').strip()}")
    lines = p.stdout.split(b'\n')
    if lines[-1] == b'':
        lines.pop()
    if len(lines) != len(asked):
        die(f"`git cat-file --batch-check` answered {len(lines)} line(s) for "
            f"{len(asked)} ref(s) in {repo}, so no answer can be matched to "
            f"its ref.")
    found = {}
    for ref, request, line in zip(asked, requests, lines):
        m = _COMMIT_LINE_RE.fullmatch(line)
        if m:
            found[ref] = m.group(1).decode()
        elif line not in (request + b' missing', request + b' ambiguous'):
            die(f"unreadable `git cat-file --batch-check` answer for {ref!r}: "
                f"{line!r}")
    return found


def check_refs(repo, *refs):
    """Verify every ref resolves, fetching tags once if some are missing.

    A stale clone from an earlier run simply does not have newer tags, and
    `git diff` against a missing tag is a confusing failure at best.

    Returns {ref: commit id}, read after any fetch, for pair_order to take
    instead of asking git again. A ref whose commit build_commit made is
    refused (refuse_build_commits).
    """
    refuse_latest(refs)
    commits = resolve_commits(repo, refs)
    missing = [r for r in refs if r not in commits]
    if not missing:
        refuse_build_commits(repo, commits)
        return commits
    print(f"note: {', '.join(missing)} not present in {repo}, fetching tags...",
          file=sys.stderr)
    run_git(['fetch', '--tags', '--quiet'], repo)
    # Every ref again, not only the missing ones: the fetch also updates
    # remote-tracking branches, and the steps read every ref after it.
    commits = resolve_commits(repo, refs)
    still = [r for r in refs if r not in commits]
    if still:
        die(f"unknown git ref(s) after fetching tags: {', '.join(still)}")
    refuse_build_commits(repo, commits)
    return commits


def refuse_build_commits(repo, commits):
    """Die when a ref of {ref: commit id} names a commit build_commit made
    (its committer is BUILD_EMAIL), however it is spelt: its id as the
    run prints it, its ref under BUILD_REFS, an id from an older run. Read as a
    tag, such a commit is the upstream tag outside localedata/ and locale/,
    and the run then calls it an upstream tag and names none of the
    build's patches (false-negative-reviewer, round 1: `./audit.sh
    glibc-2.34 <the 275 build's id>` ran to exit 0 with its five strcoll
    patches nowhere). A build is read only by its name, through build_side."""
    shas = sorted(set(commits.values()))
    if not shas:
        return
    out = run_git(['log', '--no-walk', '--format=%H %ce', *shas],
                  repo).stdout.decode('utf-8', 'replace').split('\n')
    made = {ln.split(' ', 1)[0] for ln in out
            if ln.partition(' ')[2] == BUILD_EMAIL}
    for ref, sha in commits.items():
        if sha in made:
            die(f"{ref} is a commit this tool made for a distro build: "
                f"outside localedata/ and locale/ it holds the upstream "
                f"tag's tree, so read as an upstream commit it hides the "
                f"build's own "
                f"patches. Name the build itself (glibc-2.34-283.el9_8) "
                f"instead.")


# The file a hand run names for its `!!`: step 11's report
# (locale_order.report_warnings), every warn() and node_charmaps.by_hand,
# run with no run's database, also write one line of JSON a block there,
# its kind, its data and the block as printed. Under audit.sh the steps
# write theirs into the run's database instead (step1_warn,
# filter_lc_collate_changes.step2_warn, locale_order.verdicts_stored),
# step 0's are drawn from what it writes there (step0_draw), and no such
# file is named. Unset, nothing is written.
WARNINGS_ENV = 'PG_GLIBC_AUDIT_WARNINGS'


def record_warning(kind, data, text):
    """Append the `!!` block `text`, as printed, with its kind and data to
    the file WARNINGS_ENV names. A file that cannot be written ends the
    step: a block printed and not written would be a warning the file
    leaves out. A build's commit id in the text or in a value of the
    data is written as its name, as _Named prints it (named): step 2,
    run by hand with the file named, reads a build by its commit, and a
    reason that names the side names the commit."""
    path = os.environ.get(WARNINGS_ENV)
    if not path:
        return
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'kind': kind, 'data': named_data(data),
                            'text': named(text)}) + '\n')


def named_data(v, names=None):
    """The data V of a `!!` with each build commit of NAMES (name_commits'
    by default) in each of its strings replaced by its name (named): what
    record_warning writes, and what is drawn of step 2's `!!`
    (filter_lc_collate_changes.step2_said)."""
    if isinstance(v, str):
        return named(v, names)
    if isinstance(v, dict):
        return {k: named_data(x, names) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [named_data(x, names) for x in v]
    return v


def warn(text, kind, data, split_words):
    """A `!!` block of step 1 run by hand (step1_warn), printed, and
    written as data under `kind` (record_warning); under audit.sh a `!!` is
    drawn from the run's database instead, in the same shape (bang_block).
    No argument has a default, so that no block goes unwritten.

    One copy, in the shared module, because two copies of a formatter drift and
    this repository has already paid for that: the suite's `flat()` exists
    because output wrapped at 78 columns made a negative assertion vacuous, and
    its holders read a block as `^!!` followed by three-space continuation
    lines (_harness.text_bang_blocks).

    `split_words=False` keeps a path or an option name whole: textwrap breaks
    at hyphens by default, and a temp directory's name printed as `pg-glibc-` /
    `distro-...` cannot be pasted back into a shell. Each kind says which it
    is (STEP1_KINDS).
    """
    block = bang_block(text, split_words)
    print(block)
    record_warning(kind, data, block)


def bang_block(text, split_words=True):
    """TEXT as the `!!` block warn() prints (its docstring says why
    split_words)."""
    return textwrap.fill(text, width=78,
                         initial_indent='!! ', subsequent_indent='   ',
                         break_on_hyphens=split_words,
                         break_long_words=split_words)


def require_full_history(repo, step, why):
    """Die unless git says this clone is not shallow; `why` says what the
    step could not tell on a shallow one. Only `true` and `false` are
    answers. `--is-shallow-repository` dates from git 2.15, and an older
    `rev-parse` ECHOES an option it does not know and exits 0 -- which is
    not `true`, so the guard would be off with nothing said. "Could not
    ask" is its own case. Step 2 asks it when descends_from does not
    answer yes (13.7 PR C, node_charmaps.reads_utf8)."""
    shallow = run_git(['rev-parse', '--is-shallow-repository'],
                      repo).stdout.strip()
    if shallow not in (b'true', b'false'):
        die(f"`git rev-parse --is-shallow-repository` answered "
            f"{shallow!r}, which is neither true nor false, so whether "
            f"this clone has the history {step} needs is unknown "
            f"(git older than 2.15?).", 2)
    if shallow == b'true':
        die(f"this glibc clone is shallow, so {why}. Clone without --depth "
            f"(--filter=blob:none is fine).", 2)


def descends_from(repo, ancestor, rev):
    """True or False when git can say whether `rev` descends from
    `ancestor`; None when it cannot (a commit this clone does not hold, a
    fabricated repository). The caller counts None as not known, never as
    no: unlike _is_ancestor, nothing here orders a pair."""
    p = run_git(['merge-base', '--is-ancestor', ancestor, rev], repo,
                allow_fail=True)
    return {0: True, 1: False}.get(p.returncode)


def _is_ancestor(repo, maybe_ancestor, descendant):
    """Does git say the first commit is an ancestor of the second?

    `merge-base --is-ancestor` exits 0 for yes, 1 for no, and anything else is
    git failing to answer -- which must not read as "no". That third case is
    why this is not written as `== 0`: allow_fail is for existence probes, and
    everywhere else in this tool a swallowed git failure has meant a clean
    verdict produced by not having looked.
    """
    p = run_git(['merge-base', '--is-ancestor', maybe_ancestor, descendant],
                repo, allow_fail=True)
    if p.returncode not in (0, 1):
        die(f"`git merge-base --is-ancestor {maybe_ancestor[:12]} "
            f"{descendant[:12]}` exited {p.returncode} in {repo}:\n"
            f"       {p.stderr.decode('utf-8', 'replace').strip()}\n"
            f"       That is not an answer. Refusing to treat a failed probe "
            f"as 'the pair is in order'.")
    return p.returncode == 0


_GLIBC_TAG_RE = re.compile(r'^glibc-(\d+)\.(\d+)')


def nearest_glibc_tag(repo, rev):
    """The newest glibc tag this commit descends from, and which RELEASE it is.

    Returns three different things, because three different facts reach the
    caller and only one of them can order a pair:

      (tag, (major, minor))  -- the tag, and the release it belongs to
      (tag, None)            -- a tag whose NAME this tool does not read as a
                                release, `glibc-2x-tps` in shape. No tag in
                                the mirror looks like that today: all 125 that
                                the `describe` glob matches parse, the oddly
                                spelt ones (`glibc-2.16-tps`,
                                `glibc-2.16-ports-merge`, `glibc-2.0.5b`)
                                included -- they read as 2.16 and 2.0, which
                                is what they are. The state is kept because a
                                name nobody parsed is not a release, and only
                                a fabricated tag exercises it.
      None                   -- `describe` answered no name

    `git describe --tags --abbrev=0 --match 'glibc-[0-9]*'` asks it: the tag
    itself for a release commit, `glibc-2.28` for anything on
    `release/2.28/master`, `glibc-2.28.9000` for a master commit just after
    2.28. That is what orders two commits on different branches, where
    ancestry cannot.

    **The release is the first two components, and nothing after them.** What
    follows is either a point release (`glibc-2.12.2`) or a development
    snapshot -- `glibc-2.28.9000`, the tag one commit after `glibc-2.28` that
    opens master for 2.29, and `glibc-2.17.90` in the older style. Both say
    where inside or after a release a commit sits, and neither can order two
    commits on DIFFERENT lines off that release: master after 2.12 describes as
    `glibc-2.12` while `release/2.12/master`'s tip describes as `glibc-2.12.2`,
    and reading that third component as a version ranked the branch above
    master -- an unearned `forward` one way and a false refusal the other,
    measured on the pinned clone. Between two commits on ONE line ancestry has
    already answered, before this is asked.

    Compared as NUMBERS, never as text: `glibc-2.4` is a much older release
    than `glibc-2.34`, and every string comparison gets that backwards.

    A tag reached but not read, and no name at all, are kept apart because the
    caller prints which one happened -- "no glibc tag behind it" over a ref
    whose own name is a tag would be a false sentence. Neither ever reads as
    "the pair is in order".

    What the None branch does NOT claim is a cause. `git describe` exits 128
    for several -- a commit no tag describes, a glob that matches nothing, a
    rev this clone cannot read -- and what it prints for each is git's own
    prose, which differs by cause and by git build. Measured on the pinned
    clone with git 2.50.1: `No names found, cannot describe anything.` for the
    glob that matches nothing, `<rev> is neither a commit nor blob` for a rev
    the clone has no object for; and in a repository where NO tag matches the
    glob, git checks the empty name set first and every cause collapses into
    the first message. None of it is parsed: the phrase says what describe
    answered. Both refs are resolved to commits before `pair_order` asks --
    by check_refs, or by its own `rev-parse --verify` -- which removes the
    unreadable-rev cause for its calls; a clone that never fetched tags can
    still reach the glob case, and lands on undetermined with neither side
    named, which is the conservative direction.
    """
    p = run_git(['describe', '--tags', '--abbrev=0', '--match',
                 'glibc-[0-9]*', rev], repo, allow_fail=True)
    if p.returncode != 0:
        return None
    name = p.stdout.decode('utf-8', 'replace').strip()
    if not name:
        return None
    m = _GLIBC_TAG_RE.match(name)
    if not m:
        return name, None
    return name, (int(m.group(1)), int(m.group(2)))


def lineage_phrase(ref, found):
    """How pair_order says what it learnt about one side's lineage."""
    if not found:
        return f'git describe found no glibc tag behind {ref}'
    name, release = found
    if release is None:
        return (f'the newest glibc tag behind {ref} is {name}, whose name this '
                f'tool does not read as a release')
    return (f'the newest glibc tag behind {ref} is {name} '
            f'(release {release[0]}.{release[1]})')


def pair_order(repo, old, new, commits=None):
    """Which direction this pair runs in. Returns (status, detail).

    status is one of:
      'same'         -- both refs resolve to ONE commit, however each is spelt
      'forward'      -- new is newer than old: what every step assumes
      'reversed'     -- new is the OLDER of the two
      'undetermined' -- two commits nothing here can order. Named rather than
                        folded into 'forward', because "could not tell" and
                        "in order" are different facts and only one of them is
                        a clean result.

    A status and not a bool because the four cases are treated differently and
    two of them are not errors -- the same reason verify_tag() returns one.

    The questions, in the order they are asked:

    1. Do both refs resolve to one commit? `glibc-2.39` and
       `ef321e23c20eebc6d6fb4044425c00e6df27b05f` are one commit spelt two
       ways, and the string comparison this replaces let that pair through as
       if it were two versions.
    2. Is one an ancestor of the other? That is git's own answer about which
       came first, and it needs no heuristic. It settles every pair of release
       tags -- 2.12..2.17, 2.28..2.34, 2.34..2.39 -- and also a tag against a
       later commit on its own release branch.
    3. Divergent commits are ordered by the RELEASE each one descends from
       (nearest_glibc_tag above): a commit on `release/2.28/master` is a 2.28,
       whatever its date. Only the release counts, never a point-release or
       snapshot suffix, so two lines off one release stay unordered instead of
       being ranked by a `.2` or a `.9000`.
    4. Anything left is undetermined, and says so.

    Commit dates decide nothing, and are not read. They were this helper's
    first signal, and glibc's release branches are the reason they are not:
    `origin/release/2.28/master` carries commits dated years AFTER
    `glibc-2.34`, so "the newer commit date wins" declared
    `glibc-2.34 -> a 2.28 backport commit` a forward pair -- exactly the
    reversed run this guard exists to refuse -- and refused the same pair given
    in the correct order. Measured on the pinned clone before this shipped.

    Why the question is asked at all: nothing here used to compare the order,
    and a reversed pair ran to the end at exit 0 with a plausible summary --
    step 5 (deleted in step 9.3) a substantive hunk count, no `!!` anywhere.
    What it hides: step 2 names a locale
    DELETED in the real upgrade as one with no file at the old side, a
    harmless-looking addition.
    """
    return order(repo, old, new, commits)


def _shas(repo, old, new, commits):
    """The commit of each of two refs: check_refs' answer when the caller
    has it, so they are not asked twice, else `rev-parse --verify`."""
    if commits is not None:
        return [commits[old], commits[new]]
    shas = []
    for ref in (old, new):
        p = run_git(['rev-parse', '--verify', f'{ref}^{{commit}}'], repo)
        shas.append(p.stdout.decode('utf-8', 'replace').strip())
    return shas


def _is_tag(s):
    return isinstance(s, str) or s.kind == 'tag'


def _ref(s):
    """What git reads for a side: a tag's name, a build's commit."""
    return s if isinstance(s, str) else s.ref


def label(s):
    """How a side is named in what is printed: a tag by its name, a build by
    the name it was asked for (Built.build without its `.src`), a machine by
    its build words."""
    if isinstance(s, str) or s.kind == 'tag':
        return _ref(s)
    return _asked(s.build) if s.kind == 'build' else (s.build or '')


def order(repo, old, new, commits=None):
    """The one function that orders two sides of the pair. Returns (status,
    detail), status one of 'same', 'forward', 'reversed', 'undetermined'
    (pair_order says what each means).

    A side is a Side or, for a tag, its ref. By kind:
      two tags          git, the questions pair_order lists: one commit,
                        ancestry, the release each descends from.
      two machines      the glibc version of each, then, within one
                        version, the build by rpm's own rule
                        (locale_order.build_parts and rpm_vercmp): a
                        distro can change the order inside a release, as
                        RHEL8 did at glibc-2.28-93. 'same' when their
                        words and versions are equal, or rpm says the
                        builds are one; otherwise 'undetermined' when a
                        version or, within one version, a build cannot
                        be read.
      two builds, or a  the same rule as two machines: a build named
      build and a       from its SRPM (side(named=...)) is ordered by rpm,
      machine           never by git, although it is a commit of the
                        clone: two builds of one version are two commits
                        on one tag, which git cannot order (measured:
                        .40/.48 and 275/283 read "could not be
                        established"). Its build ends in `.src`
                        (build_sources.identity), which build_parts reads
                        as the architecture.
      a tag and a       the release of each: the tag's through describe,
      build or machine  the build's or machine's from its version. One
                        release on both sides is 'undetermined': nothing
                        here says whether a machine's build is that tag or
                        later, and a named build is ordered like one.

    rpm's rule stays in locale_order.py, which is copied alone to a
    machine and uses only the standard library; it is imported here, only
    for a pair that holds a machine or a build, so a run on tags never
    loads it.
    """
    if _is_tag(old) and _is_tag(new):
        return _order_by_git(repo, _ref(old), _ref(new), commits)
    # Imported here: rpm's rule lives with the measurement (see above).
    import locale_order as lo
    if not _is_tag(old) and not _is_tag(new):
        return _order_by_build(lo, old, new)
    return _order_by_release(repo, lo, old, new)


def _order_by_git(repo, old, new, commits):
    shas = _shas(repo, old, new, commits)
    if shas[0] == shas[1]:
        return 'same', f'{old} and {new} are one commit, {shas[0][:12]}'

    pair = (f'the new {ref_kind(repo, new)} {new} against the old '
            f'{ref_kind(repo, old)} {old}')
    if _is_ancestor(repo, shas[0], shas[1]):
        return 'forward', f'{pair}: {old} is an ancestor of {new}'
    if _is_ancestor(repo, shas[1], shas[0]):
        return 'reversed', f'{pair}: {new} is an ancestor of {old}'

    v_old = nearest_glibc_tag(repo, shas[0])
    v_new = nearest_glibc_tag(repo, shas[1])
    described = (f'{lineage_phrase(old, v_old)}, and '
                 f'{lineage_phrase(new, v_new)}')
    r_old = v_old[1] if v_old else None
    r_new = v_new[1] if v_new else None
    if r_old and r_new and r_old != r_new:
        detail = (f'{pair}: they are on different branches, and {described}')
        return ('reversed' if r_new < r_old else 'forward'), detail
    return 'undetermined', (
        f'{pair}: neither is an ancestor of the other, and {described}')


def _order_by_build(lo, old, new):
    pair = f'the new build {label(new)} against the old build {label(old)}'
    # Equal words of equal versions are one build, a version that cannot be
    # read included: a machine known only by its measurement (step 11) has
    # the id it recorded, and a free-text id gives none (backlog 16.62). One
    # side's version
    # missing is not that: nothing says the two are one.
    if old.build and old.build == new.build and old.version == new.version:
        return 'same', f'{pair}: the same words'
    ov, nv = lo.version_tuple(old.version), lo.version_tuple(new.version)
    if ov is None or nv is None:
        return 'undetermined', (f'{pair}: the glibc version of '
                                f'{"the old" if ov is None else "the new"} '
                                f'side cannot be read')
    if ov != nv:
        return ('forward' if ov < nv else 'reversed'), (
            f'{pair}: {old.version} against {new.version}')
    op, np_ = lo.build_parts(old.build), lo.build_parts(new.build)
    if op and np_:
        c = lo.rpm_vercmp(op[0], np_[0]) or lo.rpm_vercmp(op[1], np_[1])
        return {-1: 'forward', 0: 'same', 1: 'reversed'}[c], (
            f'{pair}: one glibc version, ordered by rpm')
    return 'undetermined', (f'{pair}: one glibc version, and the build of at '
                            f'least one cannot be read')


def _order_by_release(repo, lo, old, new):
    def release(s):
        if _is_tag(s):
            found = nearest_glibc_tag(repo, _ref(s))
            return found[1] if found else None
        return lo.version_tuple(s.version)
    r_old, r_new = release(old), release(new)
    pair = f'the new side {label(new)} against the old side {label(old)}'
    if r_old and r_new and r_old != r_new:
        return ('forward' if r_old < r_new else 'reversed'), (
            f'{pair}: release {r_old[0]}.{r_old[1]} against '
            f'{r_new[0]}.{r_new[1]}')
    upstream = old if _is_tag(old) else new
    return 'undetermined', (f'{pair}: one release on both sides, or one that '
                            f'cannot be read, and nothing here places a build '
                            f'against a {ref_kind(repo, _ref(upstream))} of '
                            f'its own release')


def pair_noun(old, new):
    """The route the pair takes: 'tags' (two refs of the clone, a tag or a
    commit each), 'builds', or 'sides' (a ref of the clone and a build). It
    decides what each step reads and which block the summary prints; a
    sentence names the sides by pair_word, which tells a commit from a
    tag."""
    return class_route('tag' if _is_tag(old) else 'build',
                       'tag' if _is_tag(new) else 'build')


def class_route(old_class, new_class):
    """pair_noun's rule over each side's class (side_class): a tag or a
    commit is a ref of the clone, so 'tags' when both are one, 'builds'
    when both are builds, else 'sides'. report_data draws the route from
    the classes the run stored (run_store) by it."""
    kinds = (old_class != 'build', new_class != 'build')
    return 'tags' if all(kinds) else 'sides' if any(kinds) else 'builds'


ONE = {'tags': 'tag', 'builds': 'build', 'sides': 'side'}


def nothing_compared(repo, old, new, commits=None):
    """'commit' when two refs are one commit, 'tree' when they are two
    commits of one source tree, else None.

    Kept apart from order(): two builds of one glibc version can be in
    order by rpm and still hold the same sources (measured 2026-11-02:
    .40/.48, 275/283 and 128/145 have the same locale sources), and then
    every step that compares the two refs compares a tree with itself.
    That is not a clean result, whatever the order. For two upstream tags
    the two answers coincide: the five pinned tags have five trees
    (measured on the pinned clone)."""
    shas = _shas(repo, _ref(old), _ref(new), commits)
    if shas[0] == shas[1]:
        return 'commit'
    out = run_git(['rev-parse', f'{shas[0]}^{{tree}}', f'{shas[1]}^{{tree}}'],
                  repo).stdout.decode('utf-8', 'replace').split()
    if len(out) != 2:
        die(f"`git rev-parse` gave {len(out)} tree id(s) for 2 commits in "
            f"{repo}, so whether the two hold the same sources is unknown.")
    return 'tree' if out[0] == out[1] else None


# For two builds, or a tag and a build: what was not compared is what this
# tool does not read of a build at all, not a distro's patches.
_NOTHING_COMPARED_BUILDS = (
    "The two {noun} hold the same locale "
    "sources and the same code under locale/. What can still differ is "
    "what this tool does not read of a build, which the run prints under "
    "'Not checked for these builds'. sql/c_utf8_probe.sql and "
    "docs/confirming-on-a-real-system.md check the order on the machines "
    "themselves.")


# For two machines' files (machine_side): the two hold the same locale
# sources, and the same charmaps when both files hold them, which is a
# result; what no step reads of a machine is said where the run names them
# (report_machine_provenance).
# A file without charmaps leaves them out of its commit (machine_commit), so
# two such files of one source tree are one tree with no charmap read: the
# sentence then says the character sets were not compared, never that they
# are the same (false-negative-reviewer and doc-sweep, 9.4a round 2).
def nothing_compared_machines(charmaps):
    """The machines' sentence for one source tree; `charmaps` is whether
    both files hold charmaps this reads."""
    same = ("The two machines' files hold the same locale sources and "
            "charmaps, so no locale's sort rules can differ between them, "
            "and step 2 has nothing to compare."
            if charmaps else
            "The two machines' files hold the same locale sources, so no "
            "locale's sort rules can differ between them, and step 2 "
            "has nothing to compare; their character sets were not "
            "compared, as a file holds no charmaps this reads.")
    return (same + " What can still differ is what no step reads of a "
            "machine, which the run prints under 'Not checked for these "
            "machines', and how each machine's glibc sorts, which step 11 "
            "measures. sql/c_utf8_probe.sql and "
            "docs/confirming-on-a-real-system.md check the order on the "
            "machines themselves.")


def machines_charmaps(old, new):
    """Do both machine sides' files hold charmaps this reads?"""
    return all(s.prov.get('charmaps') is not None for s in (old, new))


def is_machine(s):
    """Is the side a build read from a machine's own files (machine_side)?"""
    return (not _is_tag(s) and isinstance(s.prov, dict)
            and bool(s.prov.get('machine')))


# What step 11 does, said in one sentence for every `!!` that names it.
# Whether step 11 compared in this run, the `!!` of steps 1 and 2 under
# audit.sh draw from the run's facts: step 11 compares, or ends the run,
# exactly when the machines' files were given (step1_data,
# filter_lc_collate_changes._bang_drawn). A hand run of them, with no
# run's database, has no machine's side (machine_folders) and no step 11:
# what it computes says step 11 did not compare (pair_facts,
# compared_sides, filter_lc_collate_changes.print_c_utf8).
STEP11_MEASURES = ("step 11 measures how each machine's glibc sorts every "
                   "locale its locale -a lists")


_NOTHING_COMPARED_REST = (
    "A run on {on} says nothing about an intra-major upgrade "
    "(RHEL 8.1 -> 8.2, say): the distro's own "
    "builds are where such a change lives. With each machine's file "
    "(--old-node and --new-node), step 11 measures how each machine "
    "sorts, and step 2 compares the two machines' own locale "
    "sources, when the files hold them; "
    "sql/c_utf8_probe.sql checks C.UTF-8 on each "
    "machine. C.UTF-8's order moved in glibc-2.28-93.el8 with the "
    "upstream tag unchanged. See docs/results.md.")
# The same, once step 11 has compared: the machines' files were given, and
# their reason for leaving step 2 on the tags is the run's first warning.
_NOTHING_COMPARED_REST_STEP11 = (
    "{On} say nothing about an intra-major upgrade "
    "(RHEL 8.1 -> 8.2, say): the distro's own "
    "builds are where such a change lives. " + STEP11_MEASURES[0].upper()
    + STEP11_MEASURES[1:] + ", and sql/c_utf8_probe.sql checks C.UTF-8 on "
    "each machine. C.UTF-8's order moved in glibc-2.28-93.el8 with the "
    "upstream tag unchanged. See docs/results.md.")


def pair_check(repo, old, new, commits=None, *, bang):
    """The pair's order, and what it found: (status,
    nothing_compared's answer). The steps that skip a read, or refuse a
    clean verdict, when nothing was compared take the second; the
    direction is the first. Its `!!` (pair_given), from what pair_facts
    says of the run, each given to BANG, step 2's
    (filter_lc_collate_changes.step2_warn: under audit.sh a row of the
    run's database that keeps its kind alone, drawn with step 1's row of
    the kind, which keeps the direction's detail; by hand, printed as
    found, node_charmaps.by_hand); step 1 gives its own through
    step1_warn (compared_sides)."""
    status, nothing, given = pair_given(repo, old, new, commits)
    facts = pair_facts(repo, old, new)
    for kind, data in given:
        bang(kind, {},
             lambda kind=kind, data=data: (data, bang_block(
                 order_text(kind, data, *facts), ORDER_SPLIT[kind])),
             blank=False)
    return status, nothing


# Whether the sentence of each `!!` of pair_check breaks a word
# (bang_block).
ORDER_SPLIT = {'same_commit': False, 'same_tree_machines': False,
               'same_tree': False, 'direction_undetermined': True}


def pair_facts(repo, old, new):
    """What order_text reads of the run besides a `!!`'s data, from the
    two sides, as a hand run has it, its one reader (under audit.sh each
    `!!` is drawn from the run's database: step1_items,
    filter_lc_collate_changes._Held.order): the route (pair_noun), the
    pair's word (pair_word), whether step 11 compared and the machines'
    charmaps (no step 11 and no machine's side: the comment of
    STEP11_MEASURES)."""
    return (pair_noun(old, new), pair_word(repo, old, new), False, None)


def order_text(kind, d, route, word, step11, charmaps):
    """The sentence of pair_check's `!!` of KIND with the data D (its
    sides, old and new, as printed; the direction's detail), the run's
    ROUTE, WORD and STEP11 and the machines' CHARMAPS (by hand pair_facts;
    under audit.sh step1_items and filter_lc_collate_changes._Held.order,
    from the run's database)."""
    old, new = d['old'], d['new']
    one = ONE[word]
    on = 'the tags' if word == 'tags' else 'upstream commits'
    rest = ((_NOTHING_COMPARED_REST_STEP11.format(On=on[0].upper() + on[1:])
             if step11 else _NOTHING_COMPARED_REST.format(on=on))
            if route == 'tags' else
            nothing_compared_machines(charmaps)
            if charmaps is not None else
            _NOTHING_COMPARED_BUILDS.format(noun=route, one=one))
    source = 'upstream source' if route == 'tags' else 'that commit'
    if kind == 'same_commit':
        return (f"{old} and {new} are the same commit. Step 2 compares "
                f"nothing: it would compare {source} against itself. {rest}")
    if kind == 'same_tree_machines':
        return f"{old} and {new}: {rest[0].lower()}{rest[1:]}"
    if kind == 'same_tree':
        return (f"{old} and {new} are two commits of one source tree. Step "
                f"2 compares nothing: it would compare that tree against "
                f"itself. {rest}")
    if kind == 'direction_undetermined':
        # The summary repeats this block at its end, and it is all the
        # summary says of the direction: "below" would be false there.
        return (f"The DIRECTION of this pair could not be established: "
                f"{d['detail']}. Nothing in this run has checked it: if the "
                f"two arguments are the wrong way round, every step still "
                f"runs, and step 2 reports a deleted locale as a harmless "
                f"addition. Confirm which {one} is the older one.")
    die(f"pair_check gives no `!!` of kind {kind!r}")


def pair_given(repo, old, new, commits=None):
    """pair_check's answer, (status, nothing_compared's answer, [(kind,
    data)] of the `!!` it gives, in order), with nothing printed; a
    reversed pair dies."""
    status, detail = pair_order(repo, old, new, commits)
    word = pair_word(repo, old, new)
    one = ONE[word]
    if status == 'reversed':
        die(f"{detail}.\n"
            f"       This pair is REVERSED. Every step takes <old_{one}> "
            f"<new_{one}>: the other way\n"
            f"       round, a deleted locale would read as a harmless "
            f"addition. Swap the\n"
            f"       arguments.")
    # Whatever the order: a pair git cannot order, of one source tree,
    # compares nothing either; the clone holds such pairs on glibc's own
    # branches.
    nothing = nothing_compared(repo, old, new, commits)
    machines = is_machine(old) and is_machine(new)
    pair = {'old': label(old), 'new': label(new)}
    given = []
    if nothing == 'commit':
        given.append(('same_commit', pair))
    elif nothing == 'tree' and machines:
        given.append(('same_tree_machines',
                      {**pair, 'charmaps': machines_charmaps(old, new)}))
    elif nothing == 'tree':
        given.append(('same_tree', pair))
    if status == 'undetermined':
        given.append(('direction_undetermined', {**pair, 'detail': detail}))
    return status, nothing, given


def verify_tag(repo, tag):
    """Check a tag's GPG signature. Returns (status, detail).

    status is one of:
      'good'      -- git verify-tag accepts it: GOODSIG and exit 0
      'bad'       -- signature present and INVALID (BADSIG). Stop.
      'no-key'    -- signed, but the signing key is not in the keyring
      'unverifiable', 'revoked-key', 'expired-key', 'expired-sig',
      'untrusted' -- gpg answered, git exits 1, and nothing says the
                     source was altered: reported as UNCHECKED, the run goes on
      'no-gpg'    -- gpg is not installed, so nothing was checked
      'unsigned'  -- the tag carries no signature
      'not-a-tag' -- a lightweight tag or a commit; nothing to verify

    Why this exists: this audit reads glibc from a THIRD-PARTY MIRROR
    (github.com/bminor/glibc), and a git tag is a mutable pointer. Nothing else
    in the tool checks that the source it diffed is the source the glibc
    maintainers released. The release tags are signed; this is the only
    mechanism available that answers that question.

    Why it returns a status instead of a bool: `git verify-tag` exits 1 for
    "gpg is missing", "I do not have that key" and "the signature is forged"
    alike. Collapsing those loses the only distinction that matters -- the
    first two mean "unchecked", the third means "stop". A tool that reports
    "unverified" identically to "invalid" trains people to ignore both.
    """
    kind = run_git(['cat-file', '-t', tag], repo, allow_fail=True)
    if kind.returncode != 0:
        return 'not-a-tag', f'{tag} does not resolve'
    if kind.stdout.strip() != b'tag':
        return 'not-a-tag', 'lightweight tag or commit -- no signature to check'

    body = run_git(['cat-file', 'tag', tag], repo).stdout
    if b'-----BEGIN PGP SIGNATURE-----' not in body:
        return 'unsigned', 'the tag object carries no signature'

    # The tagger is the tag's own text, which nothing checks: it is said
    # apart from the key gpg names, never as who signed (16.286).
    tagged = 'the tag names no tagger'
    for line in body.decode('utf-8', 'replace').split('\n'):
        if line.startswith('tagger '):
            tagged = (f"the tag names {line[len('tagger '):].rsplit(' ', 2)[0]}"
                      ' as its tagger')
            break

    p = run_git(['verify-tag', '--raw', tag], repo, allow_fail=True)
    err = p.stderr.decode('utf-8', 'replace')
    if 'cannot run gpg' in err or 'gpg: not found' in err:
        return 'no-gpg', 'gpg is not installed; the signature was NOT checked'
    # gpg's status keywords (gnupg doc/DETAILS), one per line after
    # "[GNUPG:] ". Exactly one of GOODSIG, BADSIG, EXPSIG, EXPKEYSIG,
    # REVKEYSIG or ERRSIG is given per signature, and VALIDSIG comes with the
    # four that checked the math -- so VALIDSIG says nothing about whether
    # git accepts the signature. git exits 0 only on GOODSIG with the trust
    # gpg.minTrustLevel asks for (gpg-interface.c, check_signature).
    lines = [ln.split() for ln in err.split('\n')
             if ln.startswith('[GNUPG:] ') and len(ln.split()) > 1]
    said = {fields[1] for fields in lines}
    key = signing_key(lines)
    if 'BADSIG' in said:
        return 'bad', f'INVALID signature on {tag}'
    if 'NO_PUBKEY' in said:
        return 'no-key', (f'signed with {key}, which is not in your '
                          f'keyring; {tagged}')
    if 'ERRSIG' in said:
        return 'unverifiable', (f'signed with {key}; gpg could not check '
                                f'the signature, and not for a missing key; '
                                f'{tagged}')
    if 'REVKEYSIG' in said:
        return 'revoked-key', (f'signed with {key}, which has been revoked; '
                               f'git does not accept it; {tagged}')
    if 'EXPKEYSIG' in said:
        return 'expired-key', (f'signed with {key}, which has expired; git '
                               f'does not accept it; {tagged}')
    if 'EXPSIG' in said:
        return 'expired-sig', (f'signed with {key}; the signature has '
                               f'expired; git does not accept it; {tagged}')
    if 'GOODSIG' in said and p.returncode == 0:
        return 'good', f'good signature from {key}; {tagged}'
    if 'GOODSIG' in said:
        return 'untrusted', (f'signed with {key}; gpg calls the signature '
                             f'good, but git does not accept it '
                             f'(gpg.minTrustLevel, for example); {tagged}')
    return 'no-key', f'could not verify ({err.strip()[:80]}); {tagged}'


# The status keywords that name the key of a signature (gnupg doc/DETAILS):
# the first argument of each is the signing key's long id, or its
# fingerprint "if it is available". NO_PUBKEY comes with ERRSIG.
_KEY_NAMING = ('GOODSIG', 'EXPSIG', 'EXPKEYSIG', 'REVKEYSIG', 'BADSIG',
               'ERRSIG', 'NO_PUBKEY')


def signing_key(lines):
    """'key <long id>' of the key that made the signature, from gpg's
    status lines (each split on whitespace, "[GNUPG:]" first).

    The long id, because it is what every state gives: with the key in the
    keyring EXPKEYSIG and GOODSIG name it, without the key ERRSIG and
    NO_PUBKEY do, and the same tag then reads the same key on every machine
    (glibc-2.39: the subkey DC2B16215ED5412A in both; VALIDSIG's last field
    is the primary key, given only with the keyring). A v4 fingerprint, which
    gpg may give instead, ends in that id. An old signature has no
    fingerprint at all (ERRSIG's last field "-", glibc-2.12) and still has
    the id. When no line names one, it says so rather than print nothing."""
    for word in _KEY_NAMING:
        for fields in lines:
            if fields[1] == word and len(fields) > 2:
                key = fields[2]
                if re.fullmatch(r'[0-9A-Fa-f]{40}', key):
                    key = key[-16:]
                return f'key {key}'
    return 'a key gpg did not name'


# The mark each status of verify_tag is printed with under 'Tag provenance'.
SIGNATURE_MARKS = {
    'good': 'OK      ', 'bad': 'INVALID ', 'no-key': 'UNCHECKED',
    'no-gpg': 'UNCHECKED', 'unverifiable': 'UNCHECKED',
    'revoked-key': 'UNCHECKED', 'expired-key': 'UNCHECKED',
    'expired-sig': 'UNCHECKED', 'untrusted': 'UNCHECKED',
    'unsigned': 'UNSIGNED', 'not-a-tag': 'UNSIGNED'}
TAG_PROVENANCE_HEAD = ("Tag provenance (this audit reads a third-party "
                       "mirror; a tag is a mutable pointer):")


def tag_provenance(repo, tags):
    """Each tag of `tags` once, in order, as 'Tag provenance' prints it:
    its name (ref), the 12 hex of its commit printed (commit), verify_tag's
    status and detail."""
    out = []
    for tag in dict.fromkeys(tags):
        status, detail = verify_tag(repo, tag)
        sha = run_git(['rev-parse', f'{tag}^{{commit}}'],
                      repo).stdout.decode().strip()
        out.append({'ref': tag, 'commit': sha[:12], 'status': status,
                    'detail': detail})
    return out


def tag_provenance_lines(entries):
    """What 'Tag provenance' prints of `entries` (tag_provenance)."""
    lines = textwrap.fill(TAG_PROVENANCE_HEAD, width=78).split('\n')
    for e in entries:
        lines += textwrap.fill(
            f"{SIGNATURE_MARKS[e['status']]} {e['ref']} = {e['commit']}  "
            f"{e['detail']}", width=78, initial_indent='  ',
            subsequent_indent='    ', break_long_words=False,
            break_on_hyphens=False).split('\n')
    return lines


def report_tag_provenance(repo, *tags):
    """Print what is known about where each tag's content came from, and
    return it as printed: tag_provenance's entries, or under audit.sh what
    the run's database holds of them (drawn_tags).

    Aborts on a bad signature. Everything else is reported and the audit
    continues -- an unchecked signature is a gap in evidence, not proof of
    tampering, and refusing to run without gpg would make the tool unusable on
    a stock container for no gain in truth.
    """
    import run_store as rs
    entries = tag_provenance(repo, tags)
    drawn = _stored(lambda p: rs.write_tags(
        p, [(e['commit'], e['status'], e['detail']) for e in entries]),
        drawn_tags)
    if drawn is not None:
        entries = drawn
    for line in tag_provenance_lines(entries):
        print(line)
    if any(e['status'] == 'bad' for e in entries):
        die("a tag's signature is INVALID. The source this would audit is not "
            "what the glibc maintainers released. Refusing to continue.")
    unchecked = {e['ref']: e['status'] for e in entries
                 if e['status'] != 'good'}
    if unchecked:
        # A `!!`, so that the summary's warnings repeat it (16.154): every
        # status but good and bad, UNCHECKED (no gpg, no key, a signature
        # git does not accept) and UNSIGNED (no signature, or a commit given
        # by its id) alike. A commit is no tag: "signatures", not "tag
        # signatures".
        step1_warn('signatures_unchecked', {
            'refs': [{'ref': r, 'status': s} for r, s in unchecked.items()]})
    return entries


def read_blobs(repo, tag, paths, raw=False):
    """Read many blobs at `tag` in one pass.

    Returns (contents, missing): a {path: text} map and the set of paths that
    came back without a body. Distinguishing "missing" from "failed" is what
    lets callers report a locale added in the new tag instead of silently
    skipping it.

    "Missing" is not only "not at that tag". On a --filter=blob:none clone a
    blob that cannot be fetched -- GIT_NO_LAZY_FETCH=1, or a promisor that
    answers "I do not have it" -- is printed by `cat-file --batch` as
    `<request> missing` at exit 0 (measured, git 2.50), the same line as a path
    that does not exist. A caller whose paths came from that tag's own tree
    treats `missing` as a read that failed, as require_read does.

    raw=True gives each blob's bytes as they are, for glibc_reader, which
    reads bytes the way glibc does and never a decoded text.
    """
    return read_blobs_at(repo, [(tag, paths)], raw=raw)[0]


# The texts read_blobs_at decoded from bytes that held 0xFF. errors='replace'
# turns 0xFF and every other byte that is not UTF-8 into the same U+FFFD,
# and glibc before 2.36 reads only 0xFF as the end of a string, a section
# or the file (signed char, linereader.h:137@2.35). No locale or charmap
# file at 2.12..2.42 holds one (measured 2026-10-11, 3045 blobs).
TEXTS_WITH_0XFF = set()


def decoded(raw):
    """A locale or charmap file's bytes as the readers here take them:
    UTF-8 with errors='replace', and the text registered in TEXTS_WITH_0XFF
    when the bytes held 0xFF. read_blobs_at decodes every blob this way, a
    machine commit's included, so that collation_keys reads them all
    alike."""
    text = raw.decode('utf-8', 'replace')
    if b'\xff' in raw:
        TEXTS_WITH_0XFF.add(text)
    return text


def read_blobs_at(repo, groups, raw=False):
    """read_blobs for several (tag, paths) groups in ONE `git cat-file
    --batch`, so a step that reads at two tags starts one git, not one per
    read. Returns [(contents, missing), ...], one pair per group, in order;
    with raw=True the contents are the blobs' bytes, not decoded().
    """
    groups = [(tag, list(paths)) for tag, paths in groups]
    results = [({}, set()) for _ in groups]
    wanted = [(i, tag, path) for i, (tag, paths) in enumerate(groups)
              for path in paths]
    if not wanted:
        return results
    req = ''.join(f'{tag}:{p}\n' for _, tag, p in wanted).encode()
    p = subprocess.run(['git', 'cat-file', '--batch'], cwd=repo,
                       input=req, capture_output=True)
    if p.returncode != 0:
        die(f"`git cat-file --batch` failed in {repo}:\n"
            f"{p.stderr.decode('utf-8', 'replace').strip()}")
    out = p.stdout
    pos = 0
    for i, tag, path in wanted:
        contents, missing = results[i]
        nl = out.find(b'\n', pos)
        if nl < 0:
            read = sum(len(c) for c, _ in results)
            die(f"truncated `git cat-file --batch` output while reading "
                f"{tag}:{path} (read {read} of {len(wanted)} blobs)")
        header = out[pos:nl].decode('utf-8', 'replace')
        pos = nl + 1
        # "<oid> missing" / "<oid> ambiguous" carry no body.
        if header.endswith(' missing') or header.endswith(' ambiguous'):
            missing.add(path)
            continue
        try:
            size = int(header.split()[2])
        except (IndexError, ValueError):
            die(f"unparsable `git cat-file --batch` header for {tag}:{path}: "
                f"{header!r}")
        # The body and the newline after it, or the stream was cut short:
        # a slice past the end is shorter, not an error, and a cut file
        # would be judged as if it were whole.
        if out[pos + size:pos + size + 1] != b'\n':
            die(f"truncated `git cat-file --batch` output inside {tag}:{path}: "
                f"its header promised {size} bytes")
        body = out[pos:pos + size]
        contents[path] = body if raw else decoded(body)
        pos += size + 1  # body plus its trailing newline
    if pos != len(out):
        die(f"`git cat-file --batch` printed {len(out) - pos} byte(s) more "
            f"than the {len(wanted)} answer(s) asked for, so they may not "
            f"line up with the requests.")
    return results


def require_read(tag, paths, missing, what):
    """Abort when a path in `paths`, listed from the tree at `tag`, came
    back `missing` from read_blobs or read_blobs_at.

    Such a path is not "that file isn't there" but "I could not read
    what I was just told exists". Dropping it silently shrinks whatever
    is built from the files -- the `copy` chains, the include walk --
    and a smaller set yields a shorter affected-locale list, which is
    the reassuring direction. `what` names what was being read, so the
    error says which analysis is incomplete."""
    if missing:
        die(f"{len(missing)} of {len(paths)} file(s) listed at {tag} could not "
            f"be read while building {what}: "
            f"{', '.join(sorted(missing)[:5])}"
            f"{', ...' if len(missing) > 5 else ''}.\n"
            f"       These came from the tree at {tag}, so they exist -- the "
            f"read failed. On a --filter=blob:none clone that usually means a "
            f"fetch could not happen, or that GIT_NO_LAZY_FETCH=1 is set. "
            f"Re-run with the promisor reachable and that variable unset.")


def require_absent(repo, tag, path, what):
    """Abort through require_read when `path`, which read_blobs gave back
    `missing`, is in the tree at `tag`; return when it is not.

    read_blobs says `missing` both for a path the tag does not hold and for
    a blob git did not fetch (GIT_NO_LAZY_FETCH=1 on a --filter=blob:none
    clone, measured 2026-11-12 with git 2.54; a promisor that cannot be
    reached fails the whole read instead). The tree objects are in such a
    clone, so `git ls-tree` tells the two apart without a fetch, and only a
    path it does not list may be called absent (16.46)."""
    listed = run_git(['ls-tree', tag, '--', path], repo).stdout
    if listed.strip():
        require_read(tag, [path], {path}, what)


def list_locale_files(repo, tag):
    """Every file under localedata/locales/ at `tag`, as repo-relative paths:
    side(repo, tag).paths, so the floor is applied where every side is
    built. Kept under this name for the callers that only need the list."""
    return side(repo, tag).paths


def _require_corpus(paths, tag, kind='tag', repo=None):
    """Aborts below the floor. Every caller builds a result from this list,
    and a result built from nothing reads as "nothing changed", which is
    the reassuring direction. The node-reading modes had this guard from
    the start; the tag modes did not. A side of the clone is named by its
    class (ref_kind), asked of `repo` only when the floor refuses it."""
    floor = below_floor(len(paths))
    if floor is not None:
        if kind == 'tag' and repo is not None:
            kind = ref_kind(repo, tag)
        die(f"only {len(paths)} file(s) under {LOCALES_DIR}/ at {tag}, below "
            f"the floor of {floor}. That is not a glibc locale "
            + (f"corpus -- a restructured tree, or a {kind} of an old "
               "glibc whose locale sources were fewer, or not there yet. "
               if kind in ('tag', 'commit')
               else "corpus. ")
            + f"Refusing to report: an empty corpus reads "
            f"as 'nothing changed' and 'no locale uses ellipsis ranges', "
            f"which is indistinguishable from a clean run.")


def list_tree_ids(repo, tag, extra):
    """(locale paths as list_locale_files gives them, {path: blob id}) of
    the locales and of every file under the `extra` paths, from ONE `git
    ls-tree -r`: side(repo, tag, extra=extra). Step 2 compares charmaps by
    blob id (collation_keys), and asking for them in the listing it already
    makes costs no git process."""
    s = side(repo, tag, extra=extra)
    return s.paths, s.ids


# One side of an audited pair. kind is 'tag' (a glibc ref of the clone:
# ref, paths and ids), 'build' (a build named from its SRPM, made a commit
# of the clone: ref is that commit, build Built.build, version 'glibc X.Y',
# paths and ids as a tag's) or 'machine' (a machine known only by its
# measurement, as step 11 knows it: its glibc in build, the words `rpm -q
# glibc` printed, and version, the measurement's 'glibc X.Y'; no paths,
# no ref). prov is a build's provenance (build_sources: what was
# fetched, checked and applied, its tag, its patches to strcoll's code),
# None on a tag or a machine; no default, so a constructor cannot forget it.
# A 'build' Side is also made from a machine's own file (machine_side: its
# commit made from the file, build `<name>.src`, prov naming the machine's
# folder, `rpm -q` word, measurement sha256, what was skipped and its
# charmaps; is_machine).
Side = collections.namedtuple(
    'Side', 'kind ref build version paths ids prov')


def side(repo, ref=None, extra=(), build=None, version=None, named=None,
         make=False):
    """The one function that builds a side of the pair, and applies the
    floor of locale files to it.

    Where the side comes from, in this order: a build named as `rpm -q
    glibc` names it without the architecture (`named`,
    glibc-2.34-283.el9_8: build_side), a machine known by its measurement
    only (`build` and `version`, no directory, so nothing to count), else
    the tag `ref` of the clone, listed with one `git ls-tree -r` over
    localedata/locales/ and the `extra` paths. `build=` is a machine's and
    `named=` a build's: two keywords, so that neither is ever read as the
    other, and both at once is refused. `make` is build_side's, which
    compared_sides passes.

    The floor (below_floor) is applied here once for every side that holds
    files, so no step can refuse a smaller corpus on one side than on the
    other. A tag side's list is split on newlines only: git ends each name
    there, and under core.quotePath=false prints U+0085, U+2028 and U+2029
    as they are, where splitlines() also cuts -- a file
    `x<U+2028>localedata/locales/C` listed a C that is not there, and step
    2 then dropped its C.UTF-8 note (false-negative-reviewer, measured with
    git 2.54). A line that is not `<mode> <type> <id>` and a tab dies,
    because a path read without its id would compare as missing.
    """
    if named is None and build is None and is_build_name(ref):
        # A build given where a tag goes (a step's argument): read as a
        # build, never asked of git by its name.
        named, ref = ref, None
    if named is not None:
        if build is not None or version is not None:
            die("side() takes a machine's build= and version= or a build's "
                "named=, not both")
        return build_side(repo, named, extra, make=make)[0]
    if ref is None:
        return Side('machine', None, build, version, None, None, None)
    return _listed('tag', repo, ref, extra, build, version)


def _listed(kind, repo, ref, extra, build=None, version=None, prov=None):
    """A side of the clone at `ref`, a tag or a build's commit, listed with
    one `git ls-tree -r` and held to the floor."""
    out = run_git(['ls-tree', '-r', ref, '--', LOCALES_DIR + '/', *extra],
                  repo).stdout.decode('utf-8', 'replace')
    paths, ids = [], {}
    for ln in out.split('\n'):
        if not ln.strip():
            continue
        meta, tab, path = ln.partition('\t')
        fields = meta.split(' ')
        if not tab or len(fields) != 3:
            die(f"unreadable `git ls-tree` line at {ref}: {ln!r}")
        ids[path] = fields[2]
        if path.startswith((LOCALES_DIR + '/', f'"{LOCALES_DIR}/')):
            paths.append(path)
    _require_corpus(paths, ref if kind == 'tag' else _asked(build), kind,
                    repo if kind == 'tag' else None)
    return Side(kind, ref, build, version, paths, ids, prov)


# The fetch build_side uses; a test hands its own (no network).
def _fetch(name, repo):
    import build_sources as bs
    return bs.fetch_build(name, repo=repo)


def release_el(release):
    """(major, minor or None) from a release's `.elN` or `.elN_M`; None
    unless there is exactly one."""
    found = re.findall(r'\.el(\d+)(?:_(\d+))?(?=\.|$)', release)
    if len(found) != 1:
        return None
    major, minor = found[0]
    return int(major), (int(minor) if minor else None)


def build_name(name):
    """(version, release, major, minor) of a build named as `rpm -q glibc`
    names it without the architecture, `glibc-2.34-283.el9_8`, or None.
    Read whole: no word is taken for an architecture and dropped, since
    glibc-2.39-46.el10_0 is a real build and so is glibc-2.39-46.el10_0.4.
    The release has the shape of the 66 on Rocky's mirror (251.el8_10.48,
    83.el9.12, 189.1.el8): numbers, `.elN` or `.elN_M`, numbers. Here, and
    not in build_sources, so that a run on two tags never imports it."""
    m = re.match(r'^glibc-(\d+\.\d+(?:\.\d+)?)-'
                 r'(\d+(?:\.\d+)*\.el\d+(?:_\d+)?(?:\.\d+)*)$',
                 name or '')
    el = release_el(m.group(2)) if m else None
    if not m or el is None:
        return None
    return m.group(1), m.group(2), el[0], el[1]


def is_build_name(name):
    """Does `name` read as a build, glibc-2.34-283.el9_8? No glibc tag does
    (125 tags glibc-[0-9]* in the mirror, none with an .elN release;
    measured 2026-11-03), so such a name is never asked of git as a ref: a
    build is read only through build_side."""
    return build_name(name) is not None


def without_arch(name):
    """`name` without the architecture `rpm -q glibc` ends each word with,
    when what is left is a build: glibc-2.34-275.el9_8.x86_64 is
    glibc-2.34-275.el9_8 (backlog 16.79). Anything else is returned as it
    is: a tag, a build without one, and a word whose last part is a
    release's own (glibc-2.39-46.el10_0, glibc-2.28-251.el8_10.40), which
    locale_order.build_parts does not read as an architecture."""
    if is_build_name(name):
        return name
    import locale_order as lo
    parts = lo.build_parts(name) if len((name or '').split()) == 1 else None
    if parts:
        bare = 'glibc-%s-%s' % parts
        if is_build_name(bare):
            return bare
    return name


def machine_build(words):
    """The build a machine runs, from what `rpm -q glibc` printed there
    (a machine's file keeps it whole): each word without its
    architecture. A machine with glibc of 64 and of 32 bits prints two
    words, and they are one build: dnf installs and moves the two
    together (measured 2026-11-04 on Rocky 9, glibc.i686 beside x86_64).
    Dies when the words give two builds, since then which one the steps
    should read is not known, and when a word does not read as `rpm -q`
    prints one."""
    import locale_order as lo
    got = []
    for w in (words or '').split():
        parts = lo.build_parts(w)
        if parts is None:
            die(f"`rpm -q glibc` printed {words!r} on that machine, and "
                f"{w!r} does not read as a package and its architecture, "
                f"so the build it runs is not known.")
        got.append('glibc-%s-%s' % parts)
    if not got:
        die("that machine's file names no glibc build")
    if len(set(got)) != 1:
        die(f"`rpm -q glibc` printed {words!r} on that machine: two builds, "
            f"{' and '.join(sorted(set(got)))}, so which one the run "
            f"should read is not known.")
    return got[0]


def machine_sides(given, words, no_sources=(None, None)):
    """What the run reads for each side when audit.sh is given each
    machine's file: [(name, kind, tag)], kind 'build' or 'tag', tag the
    upstream tag of that side, which step 11 reads; and what step 0 read
    of each side, [(the side as given, the build its file names, why that
    build cannot be read or None)], from which its note and its `!!` are
    drawn (step0_draw).

    `given` are the two sides as typed, `words` what `rpm -q glibc` printed
    on each machine, `no_sources` for each side None when its file holds
    the machine's locale sources, else the reason the file gives for
    holding none. A side typed must be that machine's build, with or
    without the architecture, or its upstream tag; anything else dies, as
    does latest-elN (the machine exists, its file names its build).

    A side whose build is read is read from the machine's own files
    (machine_side, through machine_folders): nothing is downloaded. When a
    side cannot be read that way -- its file holds no locale sources, or
    its build is not a RHEL build this tool reads -- BOTH sides read their
    tags, and a `!!` says which machine, why, and what the tags lack: a tag
    against a build of one release cannot even be ordered. That holds for
    a side typed as its tag; a side typed as the build itself dies."""
    builds = [machine_build(w) for w in words]
    sides = ('old', 'new')
    # machine_build gives glibc-<version>-<release>.
    own = [('glibc-' + b.split('-', 2)[1], b) for b in builds]
    typed = [without_arch(t) for t in given]
    if typed[0] not in own[0] and typed[1] not in own[1] and \
            typed[0] in own[1] and typed[1] in own[0]:
        die(f"the old machine's file names {builds[0]} and the new "
            f"machine's {builds[1]}, which are the other way round from "
            f"{given[0]} -> {given[1]}: pass the machine you upgrade FROM "
            f"first.")
    tags = []
    for side, typed, b in zip(sides, given, builds):
        tag = 'glibc-' + b.split('-', 2)[1]
        if latest_major(typed) is not None:
            die(f"{typed} stands for a machine not installed yet, and the "
                f"{side} machine's file names the build it runs, {b}: give "
                f"{tag} or {b}.")
        if without_arch(typed) not in (b, tag):
            die(f"the {side} machine's file names {b}, and the {side} side "
                f"given is {typed}: give that build's tag, {tag}, or the "
                f"build itself.")
        tags.append(tag)
    import glibc_reader as gr
    unread = []
    for side, typed, b, why in zip(sides, given, builds, no_sources):
        # A side typed as the build itself asks for that build: one that
        # cannot be read is refused, as it is without a machine's file.
        # Only a side typed as its tag reads the tag in its place. A build
        # of a RHEL major whose keyword tables this tool does not hold
        # (glibc_reader.RHEL_BUILDS: 8, 9 and 10) is not read as one: its
        # localedef could read words the tag's tables do not have.
        asked = without_arch(typed) == b
        major = (build_name(b) or (None, None, None))[2]
        if not is_build_name(b) or f'rhel{major}' not in gr.RHEL_BUILDS:
            why = ("the name does not read as a build of RHEL 8, 9 or 10, "
                   "the releases whose localedef this tool reads")
        elif why is not None:
            why = f"it holds no locale sources, because {why}"
        else:
            continue
        if asked:
            die(f"cannot read the build {b}: {why}", 2)
        unread.append((side, b, why))
    whys = {side: why for side, _, why in unread}
    facts = [(g, b, whys.get(side))
             for side, g, b in zip(sides, given, builds)]
    if not unread:
        return [(b, 'build', t) for b, t in zip(builds, tags)], facts
    return [(t, 'tag', t) for t in tags], facts


# The kind of step 0's `!!` (step0_draw), one: where neither machine's
# build is read and both sides read their tags.
STEP0_KINDS = ('machine_falls_back_to_tags',)


def step0_draw(facts):
    """Step 0's note (machine_note; 'fallback' where both sides read
    their tags), the lines it prints and its `!!` [(kind, data, block)],
    from what it read of each machine's file, FACTS [(the side as given,
    the build its file names, why that build cannot be read or None)] for
    the old side and the new (machine_sides): the one function the
    console and the report (report_data) draw them with."""
    given = [f[0] for f in facts]
    builds = [f[1] for f in facts]
    unread = [(side, f[1], f[2]) for side, f in zip(('old', 'new'), facts)
              if f[2] is not None]
    if not unread:
        note = machine_note(given, builds)
        return note, machine_note_lines(note), []
    tags = ['glibc-' + b.split('-', 2)[1] for b in builds]
    said = '; and '.join(f"the {side} machine's file names {b}, which this "
                         f"run cannot read: {why}" for side, b, why in unread)
    block = bang_block(f"{said[0].upper()}{said[1:]}. So step 2 reads the "
                       f"tags {tags[0]} and {tags[1]}, which hold neither "
                       f"build's patches.", split_words=False)
    data = {'unread': [{'side': side, 'build': b, 'why': why}
                       for side, b, why in unread],
            'tags': tags}
    kind, = STEP0_KINDS
    return {'state': 'fallback'}, block.split('\n'), [(kind, data, block)]


def step0_drawn(path):
    """step0_draw of what step 0 wrote into the run's database PATH;
    None when it wrote nothing; a StoreError when it cannot be read."""
    import run_store as rs
    rows = rs.step0(path)
    if not rows:
        return None
    return step0_draw([tuple(r) for r in rows])


def machine_note(given, builds):
    """What step 0 says of the sides given (`given`) where each machine's
    build (`builds`) is read: 'printed' (builds, given) where a side was
    given as its tag, else 'not printed'."""
    if list(given) != list(builds):
        return {'state': 'printed', 'builds': list(builds),
                'given': list(given)}
    return {'state': 'not printed'}


def machine_note_lines(note):
    """The line machine_note's state 'printed' prints."""
    if note['state'] != 'printed':
        return []
    b, g = note['builds'], note['given']
    return textwrap.fill(
        f"Each machine's file names the build it runs: step 2 "
        f"reads {b[0]} and {b[1]}, in place of {g[0]} "
        f"and {g[1]}, from each machine's own locale sources.",
        width=78, break_long_words=False,
        break_on_hyphens=False).split('\n')


def latest_major(name):
    """N of `latest-elN`, which stands for the newest build of RHEL N
    Rocky Linux's mirror lists, else None. Only audit.sh reads it, and
    resolves it once for the whole run (`latest`); every step that asks git
    for its sides refuses it (refuse_latest). Step 11's --tags, which asks
    no git, reads it as it reads a build's name: "names no glibc release"."""
    m = re.fullmatch(r'latest-el(\d+)', name or '')
    return int(m.group(1)) if m else None


def refuse_latest(names):
    """Die on the first of `names` that is latest-elN, before git is asked
    anything: read as a tag it made git fetch every tag and then call it an
    unknown ref."""
    for n in names:
        if latest_major(n) is not None:
            die(f"{n} is resolved only by audit.sh, once for the whole run, "
                f"so that every step reads the same build: run audit.sh, or "
                f"give the build's name it prints.")


def latest_entry(name, build, folder, stamp):
    """What audit.sh prints for `name` (latest-elN) resolved to `build`,
    the newest build in `folder`, by metadata whose date is `stamp` (as
    the metadata gives it, or None), as data: the name, the build, the
    folder, and the date as printed (when), or that none is read ('no
    date')."""
    stamp = stamp or ''
    if stamp.isdigit():
        import datetime
        when = {'state': 'dated', 'utc': datetime.datetime.fromtimestamp(
            int(stamp), datetime.timezone.utc).strftime(
                '%Y-%m-%d %H:%M UTC')}
    else:
        when = {'state': 'no date'}
    return {'name': name, 'build': build, 'folder': folder, 'when': when}


class LatestUnfit(ValueError):
    """What latest-elN wrote does not fit the sides typed (latest_draw)."""


def latest_draw(asked, sides, rows):
    """The entries (latest_entry) of each N a side of ASKED (the two sides
    as typed) names as latest-elN, once, in the order of the sides: named
    as first typed, resolved to the build of SIDES (the two sides as the
    run reads them), the folder and the date of ROWS {N: (folder, stamp)}
    (run_store.latest): the one function the console and the report
    (report_data) draw them with. LatestUnfit where ROWS hold an N no
    side names or lack one a side names."""
    out, seen = [], set()
    for typed, side in zip(asked, sides):
        n = latest_major(typed)
        if n is None or n in seen:
            continue
        seen.add(n)
        if n not in rows:
            raise LatestUnfit(f'{typed} resolved to nothing written')
        folder, stamp = rows[n]
        out.append(latest_entry(typed, side, folder, stamp))
    if set(rows) != seen:
        raise LatestUnfit(f'latest-elN written for N {sorted(rows)}, the '
                          f'sides typed {list(asked)}')
    return out


def latest_drawn(path, asked, sides):
    """latest_draw of what latest-elN wrote into the run's database PATH;
    a StoreError when it cannot be read or does not fit the sides."""
    import run_store as rs
    try:
        return latest_draw(asked, sides, rs.latest(path))
    except LatestUnfit as e:
        raise rs.StoreError(f'{path}: {e}')


def latest_lines(e):
    """The lines audit.sh prints of `e` (latest_entry): which build, where
    and as of when. Printed once, before the sides are read; neither the
    URL nor the date is ever cut, so the one can be copied whole and the
    other read on one line."""
    if e['when']['state'] == 'dated':
        # Held together while wrapping: NUL is in no date and no URL.
        when = "by its metadata of " + e['when']['utc'].replace(' ', '\x00')
    else:
        when = "and its metadata gives no date this reads"
    return textwrap.fill(
        f"{e['name']} is {e['build']}: the newest glibc build in "
        f"{e['folder']}, {when}.", width=78,
        break_long_words=False,
        break_on_hyphens=False).replace('\x00', ' ').split('\n')


def _asked(build):
    """A build as it is asked for: Built.build without the `.src`
    build_sources.identity adds."""
    b = build or ''
    return b[:-len('.src')] if b.endswith('.src') else b


# What the steps read of glibc's line reader by ANCESTRY, not from a tree:
# whether a commit holds LR_GETC_FIX (glibc_tree._pre236, step 2's
# predates_lr_getc_fix) and collation_keys.UTF8_READER (step 2's
# reads_utf8). Those two commits change these two files and NEWS, nothing
# else (measured 2026-11-03). A build's commit has the ancestry of its
# upstream tag, so the answer speaks for the build only while the build
# leaves these files as the tag has them.
LINE_READER = ('locale/programs/linereader.c', 'locale/programs/linereader.h')


def _git_said(argv, cwd=None):
    """Run a git command that reaches the network. What it says on its error
    output is an error only when it fails: then it goes there, and this
    process ends with its exit code (128 and its number for a signal, as a
    shell gives it); otherwise it is printed as the rest is."""
    p = subprocess.run(argv, cwd=cwd, stderr=subprocess.PIPE)
    said = p.stderr.decode('utf-8', 'backslashreplace')
    if p.returncode:
        sys.stderr.write(said)
        sys.exit(p.returncode if p.returncode > 0 else 128 - p.returncode)
    print(said, end='', flush=True)


def _need_tags(repo, tags):
    """Fetch tags once when one of `tags` is missing from the clone; die
    naming any still missing. A clone older than a build lacks the tag the
    build is made on, so a build side needs this as much as a tag does."""
    tags = list(dict.fromkeys(tags))
    if not tags:
        return
    missing = [t for t in tags if t not in resolve_commits(repo, tags)]
    if not missing:
        return
    print("Refs not present locally: %s -- fetching tags..."
          % ' '.join(missing), flush=True)
    _git_said(['git', 'fetch', '--tags', '--quiet'], cwd=repo)
    found = resolve_commits(repo, tags)
    for t in tags:
        if t not in found:
            print(f"error: unknown git ref '{t}' even after fetching tags",
                  file=sys.stderr)
            sys.exit(2)


# Under audit.sh, the run's database (scripts/run_store.py): given to step 0
# (`machines`) and to `latest` while it is still under TMPDIR, where step 0
# writes what it read of each side (run_store.write_step0) and `latest` what
# it resolved of each N (run_store.write_latest), and exported to the steps
# once it is in the output folder: compared_sides records there the commit it
# made for each build of the run (its table build), and the steps after it
# take the commit from there instead of making it again. A step run on its
# own makes the commit. The sides also write there what 'What was compared'
# says of the tags, the machines (but their measurements, which step 11
# records), the rebuilt builds and the glibc versions,
# each side's class and each `!!` of step 1, and print them
# from there (compared_record, step1_items), and last the order check's words
# (write_order_words). Step 2 writes its rules there and prints them, its
# characters file and its Removed list from them
# (filter_lc_collate_changes.rules_from_db), its character set check,
# whose lines it prints from there (filter_lc_collate_changes.
# charmaps_from_db), each of its `!!`, which it prints as drawn from there
# (filter_lc_collate_changes.step2_warn, step2_items), and each side's
# aliases and, for two machines' files,
# the names on each it could not trace to their charmap; with the rest,
# and the names step 11 measured on each machine, its list and its rules
# for each measured name are drawn from there (filter_lc_collate_changes.
# listed_from_db, by_name_from_db): audit.sh's summary draws the list and
# what is gone from there too (step2-list, step2-removed). Step 11 records
# each machine's glibc version, its build and the sha256 of its measurement,
# each locale's verdict, its
# groups of what changed, its checks, what its SQL files test, the encoding of
# its output, its `!!` and the locales measured in part or not compared by
# their sort tables (run_store.write_step11), from which its report, its
# summary, its characters file and its SQL files are printed
# (locale_order.verdicts_stored, print_stored). Set, it also says that the
# run is still going (locale_order.not_ended_lines).
RUN_DB_ENV = 'PG_GLIBC_AUDIT_RUN_DB'


def write_recorded(builds):
    """Record each build Side's commit in the run's database (RUN_DB_ENV);
    nothing when the variable is unset. One build given as both sides is
    one row."""
    import run_store as rs
    path = os.environ.get(RUN_DB_ENV)
    if not path:
        return
    try:
        rs.write_builds(path, [(_asked(s.build), s.ref) for s in builds])
    except rs.StoreError as e:
        die(f"cannot record the builds' commits: {e}", 2)


def write_side_classes(repo, sides):
    """Each side's class (side_class) into the run's database
    (RUN_DB_ENV), once the sides are read and before step 1's first
    `!!`, whose sentences are drawn from it; nothing when the variable is
    unset. Dies when it cannot be written."""
    import run_store as rs
    path = os.environ.get(RUN_DB_ENV)
    if not path:
        return
    try:
        rs.write_classes(path, side_class(repo, sides[0]),
                         side_class(repo, sides[1]))
    except rs.StoreError as e:
        die(f"cannot record each side's class: {e}", 2)


def write_order_words(repo, sides, status, nothing):
    """The order check's first four words into the run's database
    (RUN_DB_ENV), once: pair_check's direction and nothing_compared's
    answer ('none' for none), then each side's class (side_class), asked
    after the clone and the tags are there, held by run_store.write_order
    to those write_side_classes wrote; nothing when the variable is
    unset. audit.sh reads them back (order-words), report_data at the
    end. Dies when they cannot be written."""
    import run_store as rs
    path = os.environ.get(RUN_DB_ENV)
    if not path:
        return
    try:
        rs.write_order(path, status, nothing or 'none',
                       side_class(repo, sides[0]), side_class(repo, sides[1]))
    except rs.StoreError as e:
        die(f"cannot record the order check's words: {e}", 2)


def _recorded(repo, name, built):
    """The commit compared_sides made in this run for `name`, from the
    run's database (RUN_DB_ENV), checked to be a commit build_commit made (its
    committer) for this very build (its message names the tag, the build
    and the SRPM's sha256). Dies when the database cannot be read, does not
    name the build, or names a commit that fails either check."""
    import build_sources as bs
    return _recorded_commit(
        repo, name, bs.commit_message(built),
        f"another build or another SRPM (its message does not name "
        f"{built.tag}, {built.build} and the SRPM's sha256)")


def _recorded_commit(repo, name, message, other):
    """The commit the run's database (RUN_DB_ENV) records for `name`,
    checked to be a commit this tool made (its committer) whose message is
    `message`; `other` says what a commit with another message was made
    for."""
    import run_store as rs
    path = os.environ.get(RUN_DB_ENV)
    try:
        recorded = rs.builds(path)
    except rs.StoreError as e:
        die(f"cannot read the build {name}: the run's database, where this "
            f"run records each build's commit, cannot be read ({e}).", 2)
    if name not in recorded:
        die(f"cannot read the build {name}: {path}, where this run "
            f"records each build's commit, does not name it.", 2)
    commit = recorded[name]
    out = run_git(['log', '-1', '--format=%ce%x00%B', commit],
                  repo).stdout.decode('utf-8', 'replace')
    email, _, got = out.partition('\0')
    if email != BUILD_EMAIL:
        die(f"cannot read the build {name}: {path} names {commit}, which "
            f"this tool did not make for a build (its committer is "
            f"{email!r}).", 2)
    if got.rstrip('\n') != message.rstrip('\n'):
        die(f"cannot read the build {name}: {path} names {commit}, a "
            f"commit this tool made for {other}.", 2)
    return commit


MACHINE_REFS = 'refs/pg-glibc-audit/machines/'


def machine_folders(name):
    """The folders the machines' files of this run (RUN_DB_ENV) are laid
    out in for the build `name`, the old side's first: audit.sh lays each
    file out in old/ or new/ of the folder run_store.MACHINES_ENV names, for
    as long as the run lasts, and a side that is the build `name` is read
    from its own (a side whose file fell back is its tag, and build_side
    asks only for a build). No folder when RUN_DB_ENV is unset, the run was
    given no machines' files, or no side is `name`. A database that cannot
    be read, or no word of where the files are laid out, dies: read as "no
    machine" it would send the step to download the build in place of the
    machine's own files."""
    import run_store as rs
    path = os.environ.get(RUN_DB_ENV)
    if not path:
        return []
    try:
        r = rs.read_run(path)
    except rs.StoreError as e:
        die(f"cannot read the build {name}: the run's database, where this "
            f"run records each build's commit and each machine's file, "
            f"cannot be read ({e}).", 2)
    if r.machine_old is None:
        return []
    laid = os.environ.get(rs.MACHINES_ENV)
    if not laid:
        die(f"cannot read the build {name}: the run was given the machines' "
            f"files, and {rs.MACHINES_ENV} does not say where they are laid "
            f"out.", 2)
    return [f'{laid}/{side}'
            for side, n in (('old', r.old), ('new', r.new))
            if n == name]


def machine_message(tag, name, sha):
    """The message of the commit made from a machine's own files: the tag
    it is made on, the build the machine runs and the sha256 of its
    measurement, so two machines' commits are two commits and the run's
    record can be checked against the machine it names."""
    return ('pg-glibc-audit: %s with localedata/locales/ and '
            'localedata/charmaps/ of the machine that runs %s\n\n'
            'measurement sha256 %s\n' % (tag, name, sha))


def _machine_files(folder):
    """(locale names, skipped entries, node_charmaps.CharmapsDir or None,
    why there is none or None) of a machine's laid-out file. The names are
    those node_entries reads as regular files: a link or a folder among the
    sources is skipped and named, never refused. The charmaps are read as
    glibc's charmap_open finds them (NAME, NAME.gz or NAME.bz2); a folder
    CharmapsDir cannot read whole gives none, with its reason, never a part
    of them."""
    import node_charmaps as nc
    names, skipped = node_entries(os.path.join(folder, 'locales'))
    cdir = os.path.join(folder, 'charmaps')
    if os.path.isdir(cdir):
        try:
            return names, skipped, nc.CharmapsDir(cdir), None
        except nc.Unusable as e:
            return names, skipped, None, str(e)
    try:
        with open(os.path.join(folder, 'charmaps-not-included'),
                  encoding='utf-8') as fh:
            why = fh.read().strip()
    except OSError:
        why = ''
    return names, skipped, None, why or "the file gives no reason"


def machine_commit(repo, tag, folder, name, sha):
    """The commit of the machine that runs `name`, made from its laid-out
    file `folder`, and MACHINE_REFS + name pointed at it.

    Its one parent is `tag`; its tree is the tag's with
    localedata/locales/ replaced by the machine's locale sources and
    localedata/charmaps/ by its charmaps, or left out when the file holds
    none: a charmap of the tag in its place would be compared as if the
    machine had it. Everything else is the tag's (locale/, SUPPORTED,
    intl/locale.alias), as a machine's file holds none of it; the run says
    so where it names each machine. Made with build_sources' fixed identity
    and the same checks as build_commit: one parent, nothing outside
    localedata/locales/ and localedata/charmaps/ different from the tag."""
    import tempfile
    import build_sources as bs
    import node_charmaps as nc
    names, _, charmaps, _ = _machine_files(folder)

    def hashed(paths, files):
        # git runs in the clone: a relative TMPDIR is not its folder.
        paths = [os.path.abspath(p) for p in paths]
        ids = bs._git(repo, ['hash-object', '-w', '--no-filters',
                             '--stdin-paths'],
                      ''.join(p + '\n' for p in paths).encode()) \
            .decode().split()
        if len(ids) != len(paths):
            raise bs.Refused('`git hash-object` gave %d id(s) for %d file(s) '
                             'of %s' % (len(ids), len(paths), folder))
        return {f: ('blob', '100644', i) for f, i in zip(files, ids)}

    try:
        local = {}
        cm_tree = None
        if charmaps is not None:
            # Uncompressed, under the name glibc opens: the tag's charmap
            # and the machine's same bytes are one blob.
            cm_names = sorted(charmaps.files)
            with tempfile.TemporaryDirectory() as tmp:
                paths = []
                for i, c in enumerate(cm_names):
                    p = os.path.join(tmp, str(i))
                    try:
                        with open(p, 'wb') as fh:
                            fh.write(charmaps.raw(c))
                    except OSError as e:
                        raise bs.Refused(f'its charmaps cannot be written '
                                         f'in {tempfile.gettempdir()}: '
                                         f'{e.strerror}')
                    paths.append(p)
                cm_tree = hashed(paths, cm_names)
        for ent in bs._git(repo, ['ls-tree', '-z', tag + ':localedata']) \
                .split(b'\0'):
            if not ent:
                continue
            meta, _, n = ent.partition(b'\t')
            mode, kind, oid = meta.decode().split(' ')
            local[n.decode('utf-8', 'surrogateescape')] = (kind, mode, oid)
        local['locales'] = ('tree', hashed(
            [os.path.join(folder, 'locales', n) for n in names], names))
        local.pop('charmaps', None)
        if cm_tree is not None:
            local['charmaps'] = ('tree', cm_tree)
        root = {}
        for ent in bs._git(repo, ['ls-tree', '-z', tag + '^{tree}']) \
                .split(b'\0'):
            if not ent:
                continue
            meta, _, n = ent.partition(b'\t')
            mode, kind, oid = meta.decode().split(' ')
            root[n.decode('utf-8', 'surrogateescape')] = (kind, mode, oid)
        root['localedata'] = ('tree', '040000',
                              bs._mktree(repo, local, missing=True))
        tree = bs._mktree(repo, root, missing=True)
        parent = bs._git(repo, ['rev-parse', '--verify',
                                tag + '^{commit}']).decode().strip()
        commit = bs._git(repo, ['commit-tree', '--no-gpg-sign', tree, '-p',
                                parent],
                         machine_message(tag, name, sha).encode()) \
            .decode().strip()
        parents = bs._git(repo, ['rev-list', '--parents', '-n', '1',
                                 commit]).decode().split()
        if parents != [commit, parent]:
            raise bs.Refused('the commit made for the machine that runs %s '
                             'has parents %r, not %s alone'
                             % (name, parents[1:], tag))
        outside = bs._git(repo, ['diff-tree', '-r', '--name-only', parent,
                                 commit, '--', '.',
                                 ':(exclude)localedata/locales',
                                 ':(exclude)localedata/charmaps']) \
            .decode().split('\n')
        outside = [p for p in outside if p]
        if outside:
            raise bs.Refused('the commit made for the machine that runs %s '
                             'differs from %s outside localedata/locales/ '
                             'and localedata/charmaps/: %s'
                             % (name, tag, ', '.join(outside[:5])))
        bs._git(repo, ['update-ref', MACHINE_REFS + name, commit])
    except (bs.Refused, nc.Unusable) as e:
        die(f"cannot read the machine that runs {name}: {e}", 2)
    return commit


def _measurement_sha(folder):
    """The sha256 of the measurement a machine's laid-out file holds."""
    import hashlib
    try:
        with open(os.path.join(folder, 'locale_order.out'), 'rb') as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError as e:
        die(f"cannot read the measurement in {folder}: {e.strerror}", 2)


def machine_side(repo, name, folders, extra=(), make=False):
    """(Side, None) of the build `name` read from the machines' own files
    in `folders` (machine_folders): no download. A build Side like
    build_side's -- its build `<name>.src` and its version 'glibc X.Y', so
    it is ordered and printed as a build is -- whose commit is
    machine_commit's and whose prov says which machine's files it holds.

    Two machines that run one build (both sides of a pair) are one side
    only when their files hold the same locale sources and charmaps; two
    machines of one build whose files differ die, since which of them a
    step reads would be a guess. Under audit.sh a step after the sides
    takes the commit compared_sides recorded (RUN_DB_ENV), checked against
    its message."""
    parsed = build_name(name)
    tag = 'glibc-' + parsed[0]
    _need_tags(repo, [tag])
    folder = folders[0]
    for f in folders:
        if not os.path.isdir(os.path.join(f, 'locales')):
            die(f"cannot read the machine that runs {name}: its file, laid "
                f"out in {f}, holds no locale sources", 2)
    sha = _measurement_sha(folder)
    if os.environ.get(RUN_DB_ENV) and not make:
        commit = _recorded_commit(
            repo, name, machine_message(tag, name, sha),
            "another machine (its message does not name "
            f"{tag}, {name} and that machine's measurement)")
    else:
        commit = machine_commit(repo, tag, folder, name, sha)
        for other in folders[1:]:
            twin = machine_commit(repo, tag, other, name,
                                  _measurement_sha(other))
            trees = [run_git(['rev-parse', '--verify', c + '^{tree}'], repo)
                     .stdout.decode().strip() for c in (commit, twin)]
            if trees[0] != trees[1]:
                die(f"the two machines run {name} and their files hold "
                    f"different locale sources or charmaps, so which of them "
                    f"a step should read is not known.", 2)
        # The ref names the commit of the first folder, the one recorded.
        run_git(['update-ref', MACHINE_REFS + name, commit], repo)
    names, skipped, charmaps, why = _machine_files(folder)
    try:
        with open(os.path.join(folder, 'build-id'), encoding='utf-8') as fh:
            word = fh.read().strip()
    except OSError as e:
        die(f"cannot read the build id in {folder}: {e.strerror}", 2)
    prov = {'tag': tag, 'machine': folder, 'word': word,
            'measurement_sha256': sha, 'locales': len(names),
            'skipped': list(skipped),
            'charmaps': None if charmaps is None else len(charmaps.files),
            'charmaps_dir': None if charmaps is None else charmaps.root,
            'charmaps_why': why}
    return _listed('build', repo, commit, extra, f'{name}.src',
                   f'glibc {parsed[0]}', prov), None


def build_side(repo, name, extra=(), make=False):
    """(Side, Built) of the build `name`: fetched and rebuilt from its SRPM
    with the clone (build_sources.fetch_build, the tarball compared with the
    upstream tag), made a commit of the clone again (build_commit), and
    listed at that commit and held to the floor like a tag. Its upstream
    tag is fetched first when the clone lacks it. Any refusal dies with its
    reason: a build that cannot be read is never replaced by its tag, whose
    sources are not the build's. So does a build that changes glibc's line
    reader (LINE_READER): how localedef reads 0x1A, 0xFF and UTF-8 is
    answered here by the tag's ancestry, which would not speak for it.

    Under audit.sh (RUN_DB_ENV set) a step after the sides takes from the
    run's database the commit compared_sides made (_recorded) instead of
    making it again. compared_sides passes `make`: it always makes the
    commit, and then records it (write_recorded), so it never reads a
    commit it has not recorded.

    When a machine's file of the run holds `name` (machine_folders), none
    of the above: the build is read
    from the machines' own files (machine_side), nothing is fetched, and
    the commit leaves locale/ as the tag's, so LINE_READER cannot differ."""
    import build_sources as bs
    parsed = build_name(name)
    folders = machine_folders(name) if parsed else []
    if folders:
        # A machine's file of this run names this build: its own locale
        # sources are read, and nothing is downloaded.
        return machine_side(repo, name, folders, extra, make)
    if parsed:
        _need_tags(repo, ['glibc-' + parsed[0]])
    try:
        built = _fetch(name, repo)
        if not built.provenance.get('tarball'):
            raise bs.Refused("the SRPM's tarball was not compared with %s"
                             % built.tag)
        if os.environ.get(RUN_DB_ENV) and not make:
            commit = _recorded(repo, name, built)
        else:
            commit = bs.build_commit(repo, built)
    except bs.Refused as e:
        die(f"cannot read the build {name}: {e}", 2)
    changed = [p for p in run_git(
        ['diff-tree', '-r', '--name-only', built.tag, commit, '--',
         *LINE_READER], repo).stdout.decode('utf-8', 'replace').split('\n')
               if p]
    if changed:
        die(f"cannot read the build {name}: it changes glibc's line reader "
            f"({', '.join(changed)}), and how localedef reads the bytes 0x1A "
            f"and 0xFF and UTF-8 input is answered here by the ancestry of "
            f"{built.tag}, which does not speak for that change.", 2)
    prov = dict(built.provenance, tag=built.tag)
    return _listed('build', repo, commit, extra, built.build,
                   built.version, prov), built


def step_sides(repo, *names):
    """The sides a step reads, (sides, commits): each argument a tag of the
    clone, kept as its name, or a build (is_build_name), made a Side by
    side() and read by its commit -- a build's name never reaches git.
    commits maps what git reads (a tag's name, a build's commit) to the
    commit, for pair_check and nothing_compared. The tags are checked as
    check_refs checks them, a commit build_commit made refused among them.

    Every line the step writes from then on names a build by its name:
    name_commits replaces the commit's id with it."""
    tags = [n for n in names if not is_build_name(n)]
    commits = check_refs(repo, *tags) if tags else {}
    sides = []
    for n in names:
        if n in tags:
            sides.append(n)
        else:
            s = side(repo, n)
            commits[s.ref] = s.ref
            sides.append(s)
    name_commits({s.ref: label(s) for s in sides if not _is_tag(s)})
    return sides, commits


class _Named(io.TextIOBase):
    """A text stream that writes through to `out` with each commit id of
    `names` replaced by its name. The id is the full 40 or 64 hex digits
    git gives, which no other text a step prints holds."""

    def __init__(self, out, names):
        super().__init__()
        self.out, self.names = out, names

    def write(self, text):
        return self.out.write(named(text, self.names))

    def writable(self):
        return True

    def flush(self):
        self.out.flush()

    @property
    def encoding(self):
        return self.out.encoding

    def isatty(self):
        return self.out.isatty()


_NAMES = {}


def named(text, names=None):
    """`text` with each build commit of `names` (name_commits' by default)
    replaced by its name: what _Named prints, what record_warning writes,
    and what report_data draws of step 2's `!!`."""
    for sha, name in (_NAMES if names is None else names).items():
        text = text.replace(sha, name)
    return text


def name_commits(names):
    """From now on the build commits of {commit: name} are printed by name,
    on stdout and stderr, and written by name in the warnings file
    (record_warning): both through named(). Installed once per process; a
    later call adds names."""
    if not names:
        return
    _NAMES.update(names)
    for attr in ('stdout', 'stderr'):
        stream = getattr(sys, attr)
        if not isinstance(stream, _Named):
            setattr(sys, attr, _Named(stream, _NAMES))


def decode_symbolic(name):
    """`<U0069><U0073><U006F>` -> `iso`, and anything else unchanged.

    A locale name written in glibc's symbolic notation is the same name to
    localedef, and was a different one here: the graph kept the escaped
    spelling as a key nothing matched, so the locale looked like a leaf that
    copies nothing reachable. Two files in the corpus do this.
    """
    return _UCHAR_RE.sub(lambda m: chr(int(m.group(1), 16)), name)


# Where get_ident (linereader.c, glibc-2.39) ends a word, besides EOF.
_IDENT_STOP = frozenset(_SPACE + '";<,')


def _directive_words(lines):
    """The directive keywords localedef reads first on a logical line, in
    order, or None when a directive's argument leaves the characters in
    force unsettled.

    Read the way glibc reads them, not by their spelling. lr_next joins a
    line that ends in the escape character to the next one; lr_token drops
    a physical line that opens with the comment character, and on a
    continued line only that physical line; get_ident keeps the character
    after an escape inside a word, so `comment_c/har #` is the directive
    (glibc-2.39). A search for the plain keyword finds none of that, and the
    characters it reported were the ones before the hidden directive.
    _glibc_chars compares the two readings and refuses where they differ.
    """
    cc, ec = '#', '\\'
    words, i = [], 0
    while i < len(lines):
        text = ''
        while i < len(lines):
            line = lines[i]
            i += 1
            if not text.strip(_SPACE) and line.lstrip(_SPACE).startswith(cc):
                if line.endswith(ec):
                    continue
                text = None
                break
            if line.endswith(ec):
                text += line[:-len(ec)]
                continue
            text += line
            break
        if not text:
            continue
        s = text.lstrip(_SPACE)
        word, j = '', 0
        # An escape opening a token is a byte value (get_toplvl_escape),
        # never the start of a word.
        if s[:1] != ec:
            while j < len(s) and s[j] not in _IDENT_STOP:
                if s[j] == ec:
                    j += 1
                    if j == len(s):
                        break
                word += s[j]
                j += 1
        if word in ('comment_char', 'escape_char'):
            arg = s[j:].strip(_SPACE)
            if len(arg) != 1:
                return None
            words.append(word)
            if word == 'comment_char':
                cc = arg
            else:
                ec = arg
    return words


def _glibc_chars(lines):
    """(comment char, escape char) localedef reads this file with, or None.

    linereader starts every file at `#` and `\\` (lr_create,
    locale/programs/linereader.c:79-80@2.39), and a `comment_char` or
    `escape_char` line at top level changes them from that line on
    (locfile.c:123-149), in order, so the last one read wins. The answer is
    certain only in one shape: the directives come first, with nothing but
    blank lines before them, so no earlier line can be continued into one,
    and none appears anywhere else, where it would change the characters for
    what follows. Each value must be one glibc's own files use or the default
    it restates: glibc refuses an argument it does not read as a
    one-character word ("bad argument"; `<` reads as a symbol, a digit as a
    number, linereader.c lr_token), and keeps the old character. A directive
    line ending in the escape character in force when it is read is joined
    to the next line before its argument is (lr_next :162-171; locfile.c:126
    reads it with lr_token), so `escape_char \\` with `/` below it sets `/`.
    Any of these shapes is None: the characters are not known.
    """
    # A directive glibc reads that the line-by-line search below does not
    # see, or the other way round (_directive_words).
    plain = []
    for line in lines:
        m = re.match(r'(comment_char|escape_char)(?![A-Za-z0-9_])',
                     line.strip(_SPACE))
        if m:
            plain.append(m.group(1))
    if _directive_words(lines) != plain:
        return None
    chars = {'comment_char': '#', 'escape_char': '\\'}
    allowed = {'comment_char': '%#', 'escape_char': '/\\'}
    leading = True
    for line in lines:
        stripped = line.strip(_SPACE)
        directive = re.match(r'(comment_char|escape_char)(?![A-Za-z0-9_])',
                             stripped)
        if directive:
            word = directive.group(1)
            m = _DIRECTIVE_RE.fullmatch(stripped)
            if (not leading or m is None
                    or m.group(2) not in allowed[word]
                    or line.endswith(chars['escape_char'])):
                return None
            chars[word] = m.group(2)
        elif stripped:
            leading = False
    return chars['comment_char'], chars['escape_char']


def reading_chars(text):
    """(comment char, escape char) localedef reads this file with, or None
    when _glibc_chars cannot settle them.

    They belong to a file's rules as much as its LC_COLLATE text does. The
    same block read with another comment character keeps or drops other
    lines, and another escape character joins other lines and splits weight
    strings elsewhere (locfile_read, lr_next and collate_read at glibc-2.39).
    Measured on the RHEL 8, 9 and 10 builds: a block identical byte for byte
    sorts differently under another `comment_char` (backlog 13.7).
    """
    return _glibc_chars(text.split('\n'))


@contextlib.contextmanager
def reading_chars_once():
    """For the length of the block, reading_chars answers each text once.

    One run of step 2 asks it of the same texts several times (13.7 PR D).
    The step's main wraps its run in this, and the reader is
    restored on the way out, so nothing is kept past the run: a test that calls two
    steps in one process gets two fresh readings.
    """
    global reading_chars
    real, memo = reading_chars, {}

    def once(text):
        got = memo.get(text, memo)
        if got is memo:
            got = memo[text] = real(text)
        return got
    reading_chars = once
    try:
        yield
    finally:
        reading_chars = real


# The glibc commit from which lr_getc no longer reads 0x1A, or 0xFF through
# a signed char, as the end of the file ("locale: Fix signed char bug in
# lr_getc", first in glibc-2.36; linereader.h:138@2.34 before it). Two
# commits before collation_keys.UTF8_READER, so a tag holding that one holds
# this one; a commit between the two does not hold both.
LR_GETC_FIX = '19d494445981a09503e4a0175732745c39dd7c21'


_CODESET_RE = re.compile(r'\.([^.@]+)(?=@|$)')
_SOURCE_RE = re.compile(r'\.[^@]*')


def normalize_locale_name(entry):
    """A SUPPORTED entry as `locale -a` and pg_collation actually spell it.

    localedef normalises the codeset when it builds the locale -- lowercase,
    punctuation dropped, `iso` prefixed to an all-digit codeset -- so
    `sv_SE.UTF-8` is installed, listed and imported into pg_collation as
    `sv_SE.utf8`. Printing the raw SUPPORTED spelling and calling it "the name
    locale -a shows" sends people to `COLLATE "sv_SE.UTF-8"`, which fails with
    `collation ... does not exist`.
    """
    def norm(m):
        cs = ''.join(c for c in m.group(1) if c.isalnum()).lower()
        return '.' + ('iso' + cs if cs.isdigit() else cs)
    return _CODESET_RE.sub(norm, entry)


def locale_source(name):
    """The locale source file a locale name is built from.

    glibc's own rule: localedata/Makefile builds each SUPPORTED entry from
    `locales/<name>` with everything from the first dot up to the next @, or
    to the end, removed (`sed 's/\\([^.]*\\)[^@]*\\(.*\\)/\\1\\2/'`, the same
    at 2.12 and 2.39). setlocale reads a codeset the same way only when its
    dot comes before any @ (intl/explodename.c): glibc-2.12's
    tt_RU@iqtelif.UTF-8 is built from tt_RU@iqtelif, and setlocale reads
    iqtelif.UTF-8 as its modifier. So sv_SE.utf8, sv_SE.iso885915, sv_SE and
    a database's sv_SE.UTF-8 are all sv_SE, sv_FI.iso885915@euro is
    sv_FI@euro, and a.b.c is a, as the sed makes it. The one rule this module
    uses for it: supported_map derives its source names with it too, and
    sql/collation_confirmation_template.sql applies the same expression.
    """
    return _SOURCE_RE.sub('', name, count=1)


def locale_aliases(repo, tag):
    """{alias: locale} from intl/locale.alias at `tag`.

    These are names too: `locale -a` lists swedish, and PostgreSQL imports it
    as a collation, because the locale archive adds every alias whose locale
    is built (locale/programs/locarchive.c, add_locale_to_archive). Parsed as
    glibc parses it (intl/localealias.c, read_alias_file): a line whose first
    non-blank character is `#` is a comment, and an entry is the first two
    words of a line. A missing file is an error rather than no aliases: an
    empty map would drop swedish from the list and read as nothing to add.

    glibc reads the file as bytes, words split at what C's isspace calls a
    blank, which bytes.split() splits at too. The file of glibc-2.1.93 to
    2.21 has two names in Latin-1 (bokm\xe5l, fran\xe7ais; none since 2.22,
    measured over the clone's tags), so each word is decoded byte for byte:
    the name keeps its bytes, and two names that differ in a byte that is
    not UTF-8 stay two names (16.124).
    """
    path = 'intl/locale.alias'
    contents, missing = read_blobs(repo, tag, [path], raw=True)
    if missing:
        require_absent(repo, tag, path,
                       'the list of aliases glibc gives a locale')
        die(f"{path} does not exist at {tag}; cannot name the aliases glibc "
            f"gives a locale (swedish for sv_SE).")
    out = {}
    for line in contents[path].split(b'\n'):
        words = line.split()
        if len(words) < 2 or words[0].startswith(b'#'):
            continue
        out[words[0].decode('latin-1')] = words[1].decode('latin-1')
    if not out:
        die(f"{path} at {tag} holds no alias at all; that is a reader or a "
            f"corpus problem, not an answer.")
    return out


def no_file(name, side):
    """Why `name` was not compared where the SIDE ('old' or 'new') holds no
    locale file of that name: what glibc_tree.compare_rules answers, and what
    run_store.rules puts back."""
    return f"no file {shown(name)} on the {side} side"


def _aliases_reaching(sources, aliases):
    return {alias: locale_source(target) for alias, target in aliases.items()
            if locale_source(target) in sources
            and alias != locale_source(target)}


def supported_map(repo, tag):
    """{source file name: [names SUPPORTED installs it under]} from
    localedata/SUPPORTED, in the spelling localedef gives them (sv_FI.utf8).

    Step 2 prints these names for the files only the new side has, and
    reads the map to say which locales are not built by default. They are not
    every name a locale takes: the archive and RHEL add others
    (sv_SE.iso885915), and locale.alias adds swedish (backlog 13.1).
    """
    contents, missing = read_blobs(repo, tag, [SUPPORTED])
    if missing:
        require_absent(repo, tag, SUPPORTED,
                       'the list of locales built by default')
    return parse_supported(contents.get(SUPPORTED), tag)


def parse_supported(text, tag):
    """supported_map, for a caller that read SUPPORTED in a batch of its own.
    `text` is None when the read found nothing, and that dies here too."""
    if text is None:
        # Returning {} here made every locale print as "not listed in
        # SUPPORTED, so normally absent from `locale -a`" -- a false and
        # reassuring claim -- and wrote an empty step4 list under the heading
        # "full list of generated names".
        die(f"localedata/SUPPORTED does not exist at {tag}; cannot tell which "
            f"locales are built by default, or the names they are installed "
            f"under.")
    out = {}
    for line in text.split('\n'):
        line = line.strip().rstrip('\\').strip()
        if not line or line.startswith('#') or '=' in line:
            continue
        entry = line.split('/')[0].strip()
        if not entry:
            continue
        source = locale_source(entry)
        generated = normalize_locale_name(entry)
        if generated not in out.setdefault(source, []):
            out[source].append(generated)
    return out


OUT_DIR = os.environ.get('PG_GLIBC_AUDIT_OUT', '/tmp/pg-glibc-collation-audit')


def pair_slug(old_tag, new_tag):
    """Filename fragment identifying a version pair.

    A result list named after the pair it describes cannot be mistaken for a
    leftover from a different one.
    """
    safe = lambda tag: re.sub(r'[^A-Za-z0-9_.@+-]', '_', tag)
    return f"{safe(old_tag)}..{safe(new_tag)}"


def write_list(name, items):
    """Write a long result list to OUT_DIR and return the path.

    Keeps terminal output scannable: the scripts print counts and a sample,
    and park the full several-hundred-entry lists here. Written under
    .partial and given its name once whole: a run cut short leaves no list
    that reads as all of it (audit.sh's on_exit removes the .partial).
    """
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name)
    with open(path + '.partial', 'w', encoding='utf-8') as fh:
        for item in items:
            fh.write(f"{item}\n")
    os.replace(path + '.partial', path)
    return path


MIRROR_URL = 'https://github.com/bminor/glibc.git'


def compared_sides(here, old, new):
    """The run's two sides, (repo, old Side or tag, new Side or tag), and
    what audit.sh prints of them under "What was compared": clone glibc
    into `here`/glibc when it is not there, fetch tags once when a tag is
    missing, refuse a reversed pair, print the provenance, where
    PostgreSQL warns about a collation's version between the two sides
    (print_collation_version, a `!!` when it never does or cannot be
    told), a `!!` for the sides read as tags (tag_sides_text) and one for
    what no step compares (CODE_NOT_COMPARED), and hold each side to the
    floor; under audit.sh, what it prints of the tags, the machines (but
    their measurements, which step 11 wrote before), the
    rebuilt builds and the glibc versions is written into the run's
    database first and printed from what the database holds (_stored),
    and so is each `!!`, after each side's class (step1_warn); then,
    under audit.sh, the order check's words (write_order_words), so that
    a run cut before them has none; and last its `!!` are held to the
    rest of what it wrote (step1_items).
    A build name (is_build_name) is never asked of git: build_side
    fetches it and makes its commit again, or makes it from a machine's own
    file under audit.sh (machine_side). latest-elN is refused
    (refuse_latest)."""
    refuse_latest((old, new))
    repo = os.path.join(here, 'glibc')
    if not os.path.isdir(repo):
        # Not --depth: step 2 asks git which tag holds the commits that
        # change how localedef reads its input (require_full_history), and a
        # shallow clone can answer no for a tag that holds one.
        print("Cloning glibc (full history, blobs on demand)...", flush=True)
        _git_said(['git', 'clone', '--filter=blob:none', '--no-checkout',
                   MIRROR_URL, repo])
    names = (old, new)
    tags = [n for n in names if not is_build_name(n)]
    # The tags git must hold: the arguments that are tags, and the upstream
    # tag each build is made on, which a clone older than the build lacks
    # (build_side fetches it too, for a step run on its own).
    _need_tags(repo, tags + ['glibc-' + build_name(n)[0] for n in names
                             if n not in tags])
    if tags:
        refuse_build_commits(repo, resolve_commits(repo, tags))
    sides = [n if n in tags else side(repo, n, make=True) for n in names]
    status, nothing, given = pair_given(repo, sides[0], sides[1])
    builds = [sd for sd in sides if not _is_tag(sd)]
    machines = [sd for sd in builds if is_machine(sd)]
    rebuilt = [sd for sd in builds if not is_machine(sd)]
    # Under audit.sh, for the steps after this one (RUN_DB_ENV): after the
    # order check, so a refused pair records nothing.
    write_recorded(builds)
    # Under audit.sh, what the `!!` below are drawn from besides their own
    # rows, written before the first of them: each side's class and the
    # machines' rows (their charmaps).
    write_side_classes(repo, sides)
    store_machines(machines)
    facts = pair_facts(repo, sides[0], sides[1])
    for kind, data in given:
        step1_warn(kind, data, facts)
    # What is printed below, written into the run's database part by
    # part and printed from it (_stored); the machines' rows, written
    # above (store_machines), and their measurements, written by step 11,
    # only read back (_drawn).
    if not builds:
        report_tag_provenance(repo, old, new)
    else:
        under = []
        for sd in sides:
            t = sd if _is_tag(sd) else sd.prov['tag']
            if t not in under:
                under.append(t)
        report_tag_provenance(repo, *under)
        if machines:
            report_machine_provenance(machines)
        if rebuilt:
            report_build_provenance(rebuilt)
    print_collation_version(repo, sides[0], sides[1])
    if tags:
        step1_warn('sides_read_as_tags', {
            'refs': list(tags), 'classes': [side_class(repo, t) for t in tags],
            'ask': 'build'})
    # A hand run's step 11 did not compare (STEP11_MEASURES' comment).
    step1_warn('code_not_compared', {'step11': False})
    # The corpus floor: both tags must hold a real locale corpus, or the
    # diff is empty for a reason that has nothing to do with collation and
    # reads as "nothing changed". A build was held to it by build_side.
    for n in tags:
        side(repo, n)
    write_order_words(repo, sides, status, nothing)
    # Its `!!`, held to what it wrote of the rest (step1_items), before
    # anything else is read.
    path = os.environ.get(RUN_DB_ENV)
    if path:
        import run_store as rs
        try:
            step1_items(path)
        except rs.StoreError as e:
            die(f"step 1's `!!`: {e}", 2)
    return repo, sides[0], sides[1]


def _drawn(draw):
    """Under audit.sh (RUN_DB_ENV), what `draw` draws from the run's
    database (written before: the machines' rows by compared_sides, their
    measurements by step 11); None by hand."""
    import run_store as rs
    path = os.environ.get(RUN_DB_ENV)
    if not path:
        return None
    try:
        return draw(path)
    except rs.StoreError as e:
        die(f"cannot read back what was compared: {e}", 2)


def _stored(write, draw):
    """Under audit.sh (RUN_DB_ENV), a part of what 'What was compared'
    says: written into the run's database by `write`, and returned as
    the database holds it, drawn by `draw` (compared_record's parts),
    which is what is printed; None by hand, where nothing is written.
    Dies when it cannot be written or read back."""
    import run_store as rs
    path = os.environ.get(RUN_DB_ENV)
    if not path:
        return None
    try:
        write(path)
        return draw(path)
    except rs.StoreError as e:
        die(f"cannot record what was compared: {e}", 2)


def step1_warn(kind, data, facts=None):
    """A `!!` of step 1 of KIND, DATA its data whole as a hand run
    computes it: under audit.sh (RUN_DB_ENV) written into the run's
    database as (1, its position, KIND, the keys of DATA STEP1_KINDS
    names, which no other table holds) and printed as the database draws
    it (step1_items); by hand, printed by warn() from DATA, and FACTS for
    pair_check's (pair_facts). Dies when it cannot be written or read
    back."""
    import run_store as rs
    keys, split, _ = STEP1_KINDS[kind]
    path = os.environ.get(RUN_DB_ENV)
    if not path:
        warn(warning_text(kind, data, facts), kind, data, split_words=split)
        return
    try:
        pos = rs.write_warning(path, 1, kind, {k: data[k] for k in keys})
        drawn = step1_items(path)
    except rs.StoreError as e:
        die(f"cannot record step 1's `!!`: {e}", 2)
    if pos != len(drawn) - 1:
        die(f"step 1's `!!` {pos} of {kind} is not its last", 2)
    print(drawn[pos][2])


def warning_text(kind, d, facts=None):
    """The sentence of step 1's `!!` of KIND with the data D (whole),
    FACTS what pair_check's read of the run besides (pair_facts)."""
    if kind not in STEP1_KINDS:
        die(f"step 1 gives no `!!` of kind {kind!r}")
    return STEP1_KINDS[kind][2](d, facts)


def _signatures_text(d, _):
    return (f"Signatures NOT checked for "
            f"{', '.join(r['ref'] for r in d['refs'])} (why is on each one's "
            f"line under 'Tag provenance', in 'What was compared'). The "
            f"commit ids printed there are what was read; compare them "
            f"against a source you trust (sourceware.org/git/glibc.git) if "
            f"it matters.")


def _skipped_text(d, _):
    n = len(d['entries'])
    return (f"{d['machine']}: {n} entr{'y' if n == 1 else 'ies'} of the "
            f"machine's files {'was' if n == 1 else 'were'} not read, so a "
            f"locale that is, or copies, one of them is not compared: "
            + ', '.join(f"{e['entry']} ({e['why']})" for e in d['entries'])
            + '.')


def _build_not_checked_text(d, _):
    import build_sources as bs
    items = list(bs.NOT_CHECKED)
    gpg = [i for i, t in enumerate(items) if 'GPG signatures' in t]
    tarball = [i for i, t in enumerate(items)
               if t.startswith('localedata/SUPPORTED and locale/')]
    if len(gpg) != 1 or len(tarball) != 1:
        die("build_sources.NOT_CHECKED no longer names the GPG signatures "
            "and the tarball once each, so what was not checked cannot be "
            "said.")
    if d['metadata']:
        items[gpg[0]] += (", and the mirror metadata's (the sha256 it "
                          "records for each file is checked)")
        u = d['unlisted']
        if u:
            many = len(u) > 1
            whose = "each one's" if many else 'its'
            items[gpg[0]] += (
                f", but no metadata gives one for the "
                f"SRPM{'s' if many else ''} of "
                + ' and '.join(f"{x['build']} ({x['folder']} publishes no "
                               f"source metadata)" for x in u)
                + f": {whose} sha256 is the file's as downloaded")
    items[tarball[0]] = ("localedata/SUPPORTED and locale/ are in no binary "
                         "package: they are the SRPM's tarball, checked above "
                         "against the upstream tag, and its patches")
    return "Not checked for these builds: " + '; '.join(items) + '.'


# The `!!` step 1 prints (compared_sides and what it calls), each kind:
# the keys of its data written into the run's database (the rest is drawn
# from what the database holds, step1_data), whether its sentence breaks a
# word (warn), and its sentence (warning_text).
STEP1_KINDS = {
    'same_commit': ((), False, lambda d, f: order_text(
        'same_commit', d, *f)),
    'same_tree_machines': ((), False, lambda d, f: order_text(
        'same_tree_machines', d, *f)),
    'same_tree': ((), False, lambda d, f: order_text('same_tree', d, *f)),
    'direction_undetermined': (('detail',), True, lambda d, f: order_text(
        'direction_undetermined', d, *f)),
    'signatures_unchecked': ((), False, _signatures_text),
    'sides_read_as_tags': ((), False, lambda d, _: tag_sides_text(
        d['refs'], d['classes'], d['ask'])),
    'code_not_compared': ((), False, lambda d, _: CODE_NOT_COMPARED),
    'collation_version_unknown': ((), False, lambda d, _: (
        "Whether PostgreSQL warns about a collation's version is NOT "
        f"known: no glibc version could be read for "
        f"{', '.join(d['sides'])}.")),
    'collation_version_same': ((), True, lambda d, _: (
        "PostgreSQL warns about no libc collation between these two "
        f"sides: both are glibc {d['version']}, the version a PostgreSQL "
        "that runs it records for a collation and compares. Whatever this "
        "run finds changed between them, PostgreSQL does not report.")),
    'machine_entries_skipped': (('machine', 'entries'), False,
                                _skipped_text),
    'machine_not_checked': ((), False, lambda d, _: MACHINE_NOT_CHECKED),
    'build_charmaps_unchecked': (('build',), False, lambda d, _: (
        f"{d['build']}: charmaps NOT checked against {d['package']}: "
        f"{d['why']}")),
    'build_not_checked': ((), False, _build_not_checked_text),
}


def step1_data(kind, stored, path, run):
    """The data of step 1's `!!` of KIND, whole, from its row's STORED
    and what the run's database PATH holds (RUN its run row): the sides'
    names, each side's class, whether the machines' files were given (and
    so step 11 run), the machines' charmaps, the tags, the versions and
    the rebuilt builds; a StoreError when they do not hold what it needs."""
    import run_store as rs
    pair = {'old': run.old, 'new': run.new}
    given = run.machine_old is not None
    if kind in ('same_commit', 'same_tree'):
        return pair
    if kind == 'same_tree_machines':
        cm = _drawn_charmaps(path, run)
        if cm is None:
            raise rs.StoreError(f'{path}: one source tree of two machines, '
                                f'and the sides are not two machines')
        return {**pair, 'charmaps': cm}
    if kind == 'direction_undetermined':
        return {**pair, 'detail': stored['detail']}
    if kind == 'signatures_unchecked':
        return {'refs': [{'ref': e['ref'], 'status': e['status']}
                         for e in drawn_tags(path) if e['status'] != 'good']}
    if kind == 'sides_read_as_tags':
        tags = [(n, c) for n, c in ((run.old, run.old_class),
                                    (run.new, run.new_class)) if c != 'build']
        return {'refs': [n for n, _ in tags], 'classes': [c for _, c in tags],
                'ask': 'none' if given else 'build'}
    if kind == 'code_not_compared':
        return {'step11': given}
    if kind in ('collation_version_unknown', 'collation_version_same'):
        v = drawn_version(path)
        want = kind[len('collation_version_'):]
        if v['state'] != want:
            raise rs.StoreError(f'{path}: a `!!` {kind} where the versions '
                                f'are {v!r}')
        return ({'sides': v['sides']} if want == 'unknown'
                else {'version': v['version']})
    if kind == 'machine_entries_skipped':
        if stored['machine'] not in (run.old, run.new):
            raise rs.StoreError(f'{path}: entries skipped of '
                                f'{stored["machine"]!r}, no side of the run')
        return {'machine': stored['machine'], 'entries': stored['entries']}
    if kind == 'machine_not_checked':
        return {}
    if kind == 'build_charmaps_unchecked':
        got = [u for e in drawn_rebuilt(path) if e['build'] == stored['build']
               for u in e['charmaps_unchecked']]
        if len({repr(u) for u in got}) != 1:
            raise rs.StoreError(f'{path}: charmaps not checked of '
                                f'{stored["build"]!r}: {got!r}')
        return dict(got[0], build=stored['build'])
    if kind == 'build_not_checked':
        entries = drawn_rebuilt(path)
        try:
            return build_not_checked_data(entries)
        except ValueError as e:
            raise rs.StoreError(f'{path}: {e}')
    raise rs.StoreError(f'{path}: a `!!` of step 1 of kind {kind!r}')


def build_not_checked_data(entries):
    """build_not_checked's data from the rebuilt builds' entries
    (build_entry): whether any file was fetched, and each build whose SRPM
    no metadata lists, with the folder it was taken from
    (build_sources.unlisted_folder); ValueError for an SRPM's URL that
    folder cannot be cut from."""
    import build_sources as bs
    unlisted = []
    for e in entries:
        for f in e['files']:
            if not f['listed']:
                folder = bs.unlisted_folder(f['url'])
                if folder is None:
                    raise ValueError(f"{e['build']}: no folder in the URL "
                                     f"{f['url']!r} of an SRPM no metadata "
                                     f"lists")
                unlisted.append({'build': e['build'], 'folder': folder})
    return {'metadata': any(e['files'] for e in entries),
            'unlisted': unlisted}


def _drawn_charmaps(path, run):
    """Whether both machines' files hold charmaps this reads, from the
    run's machines' rows; None unless both sides are machines."""
    import run_store as rs
    rows = rs.compared(path).machines
    if run.old not in rows or run.new not in rows:
        return None
    return all(rows[n].charmaps is not None for n in (run.old, run.new))


def order_called(run, machines):
    """The kinds of the order check's `!!` the RUN row calls for, MACHINES
    the builds that have a machine's row, in the order it gives them
    (pair_given, which this is worked out apart from)."""
    out = []
    if run.nothing_compared == 'commit':
        out.append('same_commit')
    elif run.nothing_compared == 'tree':
        out.append('same_tree_machines' if {run.old, run.new} <= set(machines)
                   else 'same_tree')
    if run.order == 'undetermined':
        out.append('direction_undetermined')
    return out


def step1_called(path, run, rows):
    """[(kind, what its row keeps)] of the `!!` of step 1 that the rest of the
    run PATH holds calls for, in the order step 1 prints them, once it ended
    (RUN's order words): worked out from the rows of what was compared, never
    by a function that decides one where it is printed. Of ROWS, step 1's
    `!!`, it takes what no other row holds: the entries skipped of a machine,
    which nothing else tells of, one a side at most and the old one's first,
    and the direction's detail. A StoreError where a side that is no build has
    no row of its version."""
    import run_store as rs
    got = rs.compared(path)
    versions = {n: parsed[0] for n in (run.old, run.new)
                for parsed in [build_name(n)] if parsed}
    for n in (run.old, run.new):
        if n not in versions and n not in got.versions:
            raise rs.StoreError(f'{path}: step 1 ended, and wrote no glibc '
                                f'version of {n!r}')
    skipped, kept = [x for x in rows if x[0] == 'machine_entries_skipped'], []
    for n in (run.old, run.new):
        mine = next((x for x in skipped if x[1].get('machine') == n), None)
        if mine:
            skipped.remove(mine)
            kept.append(mine)
    own = {k: d for k, d in rows if k == 'direction_undetermined'}
    out = [(k, own.get(k, {})) for k in order_called(run, got.machines)]
    if any(status != 'good' for _, status, _ in got.tags):
        out.append(('signatures_unchecked', {}))
    if got.machines:
        out += kept + [('machine_not_checked', {})]
    if got.rebuilt:
        # A build given as both sides is printed as each (drawn_rebuilt).
        for name in (run.old, run.new):
            if name in got.rebuilt:
                out += [('build_charmaps_unchecked', {'build': name})
                        for line in got.rebuilt[name].lines
                        if line.startswith('!!')]
        out.append(('build_not_checked', {}))
    old, new = ({**got.versions, **versions}[n] for n in (run.old, run.new))
    if None in (old, new):
        out.append(('collation_version_unknown', {}))
    elif old == new:
        out.append(('collation_version_same', {}))
    if (run.old_class, run.new_class) != ('build', 'build'):
        out.append(('sides_read_as_tags', {}))
    return out + [('code_not_compared', {})]


def step1_items(path):
    """[(kind, data, block)] of step 1's `!!` in the run's database
    PATH, in order: each one's data drawn whole from its row and what the
    database holds (step1_data), its block from them (warning_text, as
    warn prints it); a StoreError when a row is not one step 1 writes, or
    when step 1 ended and its rows are not those the rest of the run calls
    for (step1_called, run_store.bangs_held)."""
    import run_store as rs
    rows = rs.warnings(path, 1)
    run = rs.read_run(path)
    if not rows and run.order is None:
        return []
    if run.old_class is None:
        raise rs.StoreError(f'{path}: step 1 wrote its `!!` before each '
                            f'side\'s class')
    if run.order is not None:
        rs.bangs_held(path, 1, rows, step1_called(path, run, rows))
    facts = (class_route(run.old_class, run.new_class),
             class_word(run.old_class, run.new_class),
             run.machine_old is not None, _drawn_charmaps(path, run))
    out = []
    for i, (kind, stored) in enumerate(rows):
        if kind not in STEP1_KINDS:
            raise rs.StoreError(f'{path}: `!!` {i} of step 1 is of kind '
                                f'{kind!r}, which step 1 does not give')
        keys, split, text = STEP1_KINDS[kind]
        if sorted(stored) != sorted(keys):
            raise rs.StoreError(f'{path}: `!!` {i} of step 1, {kind}, holds '
                                f'{sorted(stored)}, not {sorted(keys)}')
        d = step1_data(kind, stored, path, run)
        out.append((kind, d, bang_block(text(d, facts), split)))
    return out


def warning_blocks(path):
    """The `!!` blocks of steps 0, 1 and 2 in the run's database PATH, in
    the order the run printed them, each by the function its step printed it
    with (step0_drawn, step1_items, filter_lc_collate_changes.step2_said):
    what audit.sh's summary repeats. Each block once, by the whole block: the
    sides and step 2 each give the order check's, and printing it twice
    trains the reader to skip the section; two that differ by one word are
    two. A StoreError or a ValueError where a step that ran left none of what
    it always leaves (step 0 its rows, with the machines' files; step 1 a `!!`;
    step 2 the end of its own), or a row cannot be drawn, or the `!!` of step 1
    or 2 are not those the rest of the run calls for: never a summary with
    fewer warnings than the run gave."""
    import filter_lc_collate_changes as flc
    import run_store as rs
    step0 = step0_drawn(path)
    if step0 is None and rs.read_run(path).machine_old is not None:
        raise rs.StoreError(f'{path}: step 0 wrote nothing')
    step1, step2 = step1_items(path), flc.step2_said(path)
    if not step1:
        raise rs.StoreError(f'{path}: step 1 wrote none of its `!!`')
    if step2 is None:
        raise rs.StoreError(f'{path}: step 2 did not get to the end of its '
                            f'`!!`')
    return list(dict.fromkeys(
        block for _, _, block in (step0[2] if step0 else []) + step1 + step2))


def store_machines(machines):
    """Under audit.sh (RUN_DB_ENV), the rows of the machine Sides
    MACHINES (machine_row), one a build (_by_build), written before step
    1's first `!!`, whose sentences read their charmaps; nothing by hand
    or without machines."""
    import run_store as rs
    if machines:
        _stored(lambda p: rs.write_machines(
            p, _by_build(machines, machine_row)), lambda p: None)


def _by_build(sides, row):
    """{build: row(sd)} of the build Sides `sides`, one row a build: two
    Sides of one build (both sides of the pair) give one row; dies when
    they give two, since which of them was compared could not be said."""
    out = {}
    for sd in sides:
        r = row(sd)
        if out.setdefault(label(sd), r) != r:
            die(f"the two sides of {label(sd)} were read apart, so what was "
                f"compared of it cannot be said once", 2)
    return out


def upstream_tag(name):
    """A side's upstream tag: a tag's or a commit's own name, a build's
    glibc-X.Y (machine_side and build_side: prov['tag'])."""
    parsed = build_name(name)
    return name if parsed is None else 'glibc-' + parsed[0]


def _drawn_sides(path):
    """The run's two sides as its database holds them."""
    import run_store as rs
    r = rs.read_run(path)
    return r.old, r.new


def drawn_tags(path):
    """'Tag provenance' of the run's database: each tag the sides read,
    in their order and once (compared_sides), with the row written for
    it (tag_provenance)."""
    import run_store as rs
    refs = list(dict.fromkeys(upstream_tag(n) for n in _drawn_sides(path)))
    rows = rs.compared(path).tags
    if len(rows) != len(refs):
        raise rs.StoreError(f'{path}: {len(rows)} tag row(s) for the tags '
                            f'{refs}')
    return [{'ref': ref, 'commit': c, 'status': s, 'detail': d}
            for ref, (c, s, d) in zip(refs, rows)]


def _drawn_builds(path, table):
    """[(side's build, its commit, its row of `table`)] in the sides'
    order, for each side of the run whose build has one."""
    import run_store as rs
    rows = getattr(rs.compared(path), table)
    commits = rs.builds(path)
    sides = _drawn_sides(path)
    for name in rows:
        if name not in sides or name not in commits:
            raise rs.StoreError(f'{path}: {table} {name!r} is no build side '
                                f'of the run')
    return [(n, commits[n], rows[n]) for n in sides if n in rows]


def drawn_machines(path):
    """'Machine provenance' of the run's database (machine_entry): each
    side's row, with the build and the sha256 of that side's own measurement
    as step 11, which ran before the sides, wrote them; two machines of one
    build have one row and two measurements."""
    import run_store as rs
    rows = _drawn_builds(path, 'machines')
    if not rows:
        return []
    s11 = rs.step11(path)
    if s11 is None or len(rows) != len(s11[0]):
        raise rs.StoreError(f'{path}: {len(rows)} machine side(s), and the '
                            f'measurements step 11 wrote are '
                            f'{None if s11 is None else len(s11[0])}')
    return [machine_entry(*e, m.build, m.measurement_sha256)
            for e, m in zip(rows, s11[0])]


def drawn_rebuilt(path):
    """'Build provenance' of the run's database (build_entry)."""
    return [build_entry(*e) for e in _drawn_builds(path, 'rebuilt')]


def drawn_version(path):
    """collation_version's state from the run's database: each side
    that is a tag or a commit by its row, a build by its name."""
    import run_store as rs
    versions = rs.compared(path).versions
    sides = _drawn_sides(path)
    tags = [n for n in sides if not is_build_name(n)]
    if sorted(versions) != sorted(set(tags)):
        raise rs.StoreError(f'{path}: versions of {sorted(versions)}, the '
                            f'tag sides {tags}')
    return version_state(sides, versions)


def compared_record(path):
    """What 'What was compared' printed, drawn from the run's database
    (report_data reads it): its tags, its machines, its rebuilt builds
    and collation_version's state."""
    rebuilt = drawn_rebuilt(path)
    return {'tags': drawn_tags(path), 'machines': drawn_machines(path),
            'builds': ({'state': 'rebuilt', 'entries': rebuilt} if rebuilt
                       else {'state': 'none'}),
            'collation_version': drawn_version(path)}


# What no comparison of sources reads, said once: compared_sides prints it as
# a `!!` under "What was compared" on every run, whatever the sides are, and
# the summary repeats it (warning_blocks). Step 2
# compares the rules localedef reads; what localedef compiles them into and
# how strcoll walks the result is code, which two
# tags or two builds can change with every locale file the same (Bug 22668
# reordered ko_KR between glibc 2.28 and 2.34, its file unchanged). Steps 4
# and 5 looked at that code until step 9.3. With both machines' files, step
# 11 measures the order it produces. Nor does any route look for code of a
# user or of an extension that calls glibc's locale functions itself: a
# backend sets the database's LC_COLLATE and LC_CTYPE with setlocale
# (postinit.c:420, :427@REL_18_6), so such a function in C gets them too.
CODE_NOT_COMPARED = (
    "Not compared on any route: the code that compiles and compares the "
    "rules (localedef's and strcoll's, each build's patches to it "
    "included). Only step 11 sees what it does, when it measures both "
    "machines; docs/confirming-on-a-real-system.md says how to confirm the "
    "order on them. No route looks either for a function of a user or of "
    "an extension that calls glibc's locale functions itself.")


def side_glibc_version(repo, s):
    """glibc's VERSION on the side `s`, a tag or a commit, whole ("2.34",
    "2.34.9000"): the string a PostgreSQL that runs that glibc records as
    a libc collation's version, gnu_get_libc_version()
    (pg_locale_libc.c:669@REL_18_6), read from version.h at that ref,
    probed for, then read as content (run_git dies if it cannot). None
    when the ref has no version.h or no VERSION in it. A build's is the
    'X.Y' of its name (version_state)."""
    spec = f'{_ref(s)}:version.h'
    if run_git(['cat-file', '-e', spec], repo, allow_fail=True).returncode:
        return None
    out = run_git(['show', spec], repo).stdout
    m = re.search(rb'^#define VERSION "([^"\n]+)"', out, re.M)
    return m.group(1).decode('ascii', 'replace') if m else None


def collation_version(repo, old, new):
    """16.166: whether PostgreSQL warns about a collation's version, said
    once for the pair, as a state: 'unknown' (sides: those whose version
    could not be read), 'same' (version) or 'differ' (old, new).
    PostgreSQL records glibc's version for every libc
    locale but C, C.* and POSIX, and warns where the recorded string is not
    the one it now runs (strcmp): a named collation
    (pg_locale.c:1596-1629@REL_14_25), a database's default collation from
    15 (postinit.c:440-480@REL_18_6). What it recorded under the new glibc
    never warns: initdb's collations, a restore (pg_dump omits the version,
    pg_dump.c:3426-3435, :15006-15011@REL_18_6), pg_upgrade's pg_catalog
    collations (pg_dump leaves pg_catalog out, pg_dump.c:1570-1578@REL_13_23),
    from 12 or older every collation (12 records none for libc,
    pg_locale.c:1686-1713@REL_12_22; pg_dump carries only one recorded,
    pg_dump.c:14136-14147@REL_13_23, and CREATE COLLATION takes the running
    glibc's, collationcmds.c:237-238@REL_13_23) and, from 14 or older, its
    database defaults (no datcollversion there, pg_dump.c:3293@REL_18_6;
    createdb takes the running glibc's, dbcommands.c:1300-1316@REL_18_6).
    So the line collation_version_lines prints says where a warning comes
    from, and what records the version that never warns."""
    return version_state((label(old), label(new)),
                         tag_versions(repo, old, new))


def tag_versions(repo, old, new):
    """{name: side_glibc_version} of each side that is a tag or a
    commit (run_store's table tag_version); a build's is its name's."""
    return {_ref(s): side_glibc_version(repo, s) for s in (old, new)
            if _is_tag(s)}


def version_state(sides, versions):
    """collation_version's state for the two sides' names: a tag's or
    a commit's version is versions[name] (None when its version.h holds
    none), a build's the 'X.Y' of its name, the rpm Version (a machine's,
    which load() holds to the machine's own confstr; a rebuilt build's,
    which build_sources.fetch_build holds to its SRPM)."""
    got = [(n, build_name(n)[0] if is_build_name(n) else versions[n])
           for n in sides]
    (_, ov), (_, nv) = got
    if ov is None or nv is None:
        return {'state': 'unknown', 'sides': [n for n, v in got if v is None]}
    if ov == nv:
        return {'state': 'same', 'version': nv}
    return {'state': 'differ', 'old': ov, 'new': nv}


def collation_version_lines(v):
    """The line collation_version's state 'differ' prints; the other two
    are `!!` (print_collation_version)."""
    if v['state'] != 'differ':
        return []
    ov, nv = v['old'], v['new']
    return textwrap.fill(
        f"glibc {ov} on the old side, {nv} on the new: the version a "
        "PostgreSQL that runs it records for a libc collation, where it "
        "records one. PostgreSQL warns about a collation, and "
        "PostgreSQL 15 or later about a database's default collation, "
        "where "
        f"the version it recorded is not {nv} ({ov} if it was recorded "
        "on the old side), whether that locale's order changed or not. "
        f"Where it recorded {nv}, it does not warn, whatever changed: "
        f"initdb and a restore on the new side record {nv} for every "
        "collation, and pg_upgrade there for those of pg_catalog, for "
        "every collation from PostgreSQL 12 or older, and for a "
        "database's default from 14 or older.",
        width=78).split('\n')


def print_collation_version(repo, old, new):
    """Print collation_version's state, and return it."""
    import run_store as rs
    v = _stored(lambda p: rs.write_tag_versions(
        p, tag_versions(repo, old, new)), drawn_version)
    if v is None:
        v = collation_version(repo, old, new)
    if v['state'] == 'unknown':
        step1_warn('collation_version_unknown', {'sides': v['sides']})
    elif v['state'] == 'same':
        step1_warn('collation_version_same', {'version': v['version']})
    else:
        for line in collation_version_lines(v):
            print(line)
    return v


_REF_KINDS = {}


def ref_kind(repo, name):
    """ref_kind_asked, once per repository and name in a process: every
    step asks it of the same two sides several times."""
    if (repo, name) not in _REF_KINDS:
        _REF_KINDS[repo, name] = ref_kind_asked(repo, name)
    return _REF_KINDS[repo, name]


def ref_kind_asked(repo, name):
    """'tag' for an annotated tag, named as a tag (glibc-2.34,
    tags/glibc-2.34, refs/tags/glibc-2.34) or by its object's full id;
    'commit' for any other ref that resolves to a commit (a sha, a branch,
    a lightweight tag). A short hex id is a commit: git would read it as a
    prefix of any object, and an id that also prefixes a tag object is
    not the tag the user named. A name that resolves to no commit is
    refused, never called a commit: the caller asks only after the sides
    were checked and missing tags fetched."""
    if run_git(['rev-parse', '--verify', '-q', f'{name}^{{tag}}'], repo,
               allow_fail=True).returncode == 0:
        full = run_git(['rev-parse', '--symbolic-full-name', name], repo,
                       allow_fail=True)
        if (full.stdout.decode('utf-8', 'replace').startswith('refs/tags/')
                or re.fullmatch(r'[0-9a-fA-F]{40}', name)):
            return 'tag'
    if run_git(['rev-parse', '--verify', '-q', f'{name}^{{commit}}'], repo,
               allow_fail=True).returncode:
        die(f"{name} resolves to no commit in {repo}, so whether it is a "
            f"tag or a commit cannot be said")
    return 'commit'


def side_class(repo, s):
    """What a side is, as a sentence about it names it: 'tag', 'commit'
    (any other ref of the clone) or 'build'. Apart from the route
    (pair_noun, _is_tag), which keeps a commit on the tags route."""
    return ref_kind(repo, _ref(s)) if _is_tag(s) else 'build'


def pair_word(repo, old, new):
    """The word a sentence about both sides uses: 'tags' only when both
    are annotated tags, 'builds' when both are builds, else 'sides'."""
    return class_word(side_class(repo, old), side_class(repo, new))


def class_word(old_class, new_class):
    """pair_word's rule over each side's class: report_data, and
    order-words for audit.sh, draw the pair's word from the classes the
    run stored (run_store) by it."""
    classes = {old_class, new_class}
    return ('tags' if classes == {'tag'} else
            'builds' if classes == {'build'} else 'sides')


def tag_sides_text(tags, kinds, ask):
    """The `!!` for the sides read as upstream tags: what a tag does not
    hold, said once here (the summary repeats it: warning_blocks), and what
    to pass instead by ASK: 'build' (name a side as
    its build), or 'none' when the machines' files were given (a tag is
    then read only where a file holds no locale sources or names a build
    that is not of RHEL 8, 9 or 10, and step 0's `!!` says so)."""
    one = len(tags) == 1
    kinds = kinds or ['tag'] * len(tags)
    if len(set(kinds)) == 1:
        k = kinds[0]
        what = (f"it is an upstream {k}" if one
                else f"they are upstream {k}s")
        read = f"that {k} holds" if one else f"the {k}s hold"
    else:
        what = (f"{tags[0]} is an upstream {kinds[0]} and {tags[1]} an "
                f"upstream {kinds[1]}")
        read = "they hold"
    text = (f"Not checked for {' and '.join(tags)}: {what}"
            f", which hold{'s' if one else ''} none of a distro's own locale "
            f"files or patches. Step 2 reads only what {read}.")
    if ask == 'build':
        text += (f" If {'that machine runs' if one else 'the machines run'} "
                 f"RHEL 8, 9 or 10, name {'that side' if one else 'each side'} "
                 f"as its build instead, as rpm -q glibc prints it on the "
                 f"machine without the architecture (glibc-2.34-283.el9_8), "
                 f"or as latest-el8, latest-el9 or latest-el10.")
    return text


# What no step reads of a machine whose own files are read (machine_side),
# said once, where "What was compared" names the machines; every other block
# points here.
MACHINE_NOT_CHECKED = (
    "Not checked for these machines: their locale sources and charmaps are "
    "read as each machine's file holds them, with no check against the "
    "glibc-locale-source package they came from; localedata/SUPPORTED and "
    "intl/locale.alias are the upstream tag's, as a machine's file holds "
    "neither (step 2 takes which locales each machine builds with each "
    "charmap from its measurement instead); localedef's keyword tables are "
    "the tag's with what Red Hat's patches are known to add for that RHEL "
    "major, and how localedef reads the bytes 0x1A and 0xFF and UTF-8 input "
    "is answered by the tag's ancestry.")


MACHINE_PROVENANCE_HEAD = (
    "Machine provenance (each machine's own locale sources and charmaps, "
    "from its file, on its upstream tag above, as one commit of the clone; "
    "nothing downloaded):")


def machine_row(sd):
    """What the machine Side `sd`'s file gave 'Machine provenance' besides
    its measurement (run_store's table machine): the count of locale sources,
    and the count of charmaps or why there are none."""
    prov = sd.prov
    return (prov['locales'], prov['charmaps'],
            prov['charmaps_why'] if prov['charmaps'] is None else None)


def machine_entry(name, commit, row, word, sha):
    """What 'Machine provenance' prints of the machine side whose build
    is `name` and commit `commit`, from its row (machine_row) and its
    measurement: `rpm -q glibc`'s word there and the sha256."""
    locales, charmaps, why = row
    return {'build': name, 'commit': commit[:12], 'tag': upstream_tag(name),
            'word': word, 'measurement_sha256': sha, 'locales': locales,
            'charmaps': ({'state': 'none', 'why': why} if charmaps is None
                         else {'state': 'counted', 'count': charmaps})}


def machine_provenance_lines(entries):
    """What 'Machine provenance' prints of `entries` (machine_entry)."""
    lines = textwrap.fill(MACHINE_PROVENANCE_HEAD, width=78).split('\n')
    for e in entries:
        lines.append(f"  {e['build']} = {e['commit']}, one parent: "
                     f"{e['tag']}")
        lines.append(f"    rpm -q glibc   {e['word']}")
        lines.append(f"    measurement    sha256 {e['measurement_sha256']}")
        lines.append(f"    locale sources {e['locales']} file(s)")
        cm = e['charmaps']
        if cm['state'] == 'none':
            lines += textwrap.fill(
                f"charmaps       none, because {cm['why']}",
                width=78, initial_indent='    ', subsequent_indent=' ' * 19,
                break_long_words=False, break_on_hyphens=False).split('\n')
        else:
            lines.append(f"    charmaps       {cm['count']} file(s)")
    return lines


def measurements_held(entries):
    """Why ENTRIES (machine_entry, the old side's and the new's) are not of
    the measurements laid out for this run, each side's in its folder of the
    one run_store.MACHINES_ENV names: the sha256 step 11 wrote of one is not
    its file's; None where each is, where there are none, or once the run has
    ended, whose files are gone. OSError where a file cannot be read."""
    import hashlib
    import run_store as rs
    laid = os.environ.get(rs.MACHINES_ENV)
    for side, e in zip(rs.SIDES, entries if laid else ()):
        path = os.path.join(laid, side, 'locale_order.out')
        with open(path, 'rb') as fh:
            sha = hashlib.sha256(fh.read()).hexdigest()
        if e['measurement_sha256'] != sha:
            return (f"{e['build']!r} measurement "
                    f"{e['measurement_sha256']!r}, {path} is {sha}")
    return None


def report_machine_provenance(machines):
    """Print, for each Side read from a machine's own files, which file and
    what it held (machine_entry, returned); a `!!` for the entries of its
    sources that were not read; one `!!` for what no step reads of a
    machine (MACHINE_NOT_CHECKED)."""
    entries = _drawn(drawn_machines)
    if entries is None:
        entries = [machine_entry(label(sd), sd.ref, machine_row(sd),
                                 sd.prov['word'],
                                 sd.prov['measurement_sha256'])
                   for sd in machines]
    elif [e['build'] for e in entries] != [label(sd) for sd in machines]:
        die(f"the run's database holds the machines "
            f"{[e['build'] for e in entries]}, the sides are "
            f"{[label(sd) for sd in machines]}", 2)
    else:
        try:
            wrong = measurements_held(entries)
        except OSError as e:
            wrong = e
        if wrong:
            die(f"the machines' files are not the ones step 11 compared: "
                f"{wrong}", 2)
    for line in machine_provenance_lines(entries):
        print(line)
    for sd in machines:
        skipped = sd.prov['skipped']
        if skipped:
            step1_warn('machine_entries_skipped', {
                'machine': label(sd),
                'entries': [{'entry': shown(e), 'why': why}
                            for e, why in skipped]})
    step1_warn('machine_not_checked', {})
    return entries


def _checked(text):
    """A "checked:" line of the build provenance, cut at 78 columns."""
    return textwrap.fill(f"checked: {text}", width=78, initial_indent='    ',
                         subsequent_indent=' ' * 13, break_long_words=False,
                         break_on_hyphens=False)


BUILD_PROVENANCE_HEAD = [
    "Build provenance (each build is rebuilt here: its upstream tag above, "
    "with",
    "localedata/ and locale/ from its source RPM, as one commit of the "
    "clone):"]
# The files of a build, in the order printed, with the title of each.
BUILD_FILES = (('srpm', 'SRPM'),
               ('glibc-locale-source', 'glibc-locale-source'),
               ('glibc-common', 'glibc-common'))


def _charmaps_unchecked(name, verified):
    """What the `!!` among the lines build_sources verified of the build
    `name` say of its charmaps not checked (build_sources.check_charmaps,
    the one `!!` it writes): [{package, why}]. Dies on another `!!`."""
    unchecked = []
    for line in verified:
        if line.startswith('!!'):
            m = re.fullmatch(r'!! charmaps NOT checked against (\S+): '
                             r'(.+)', line, re.S)
            if not m:
                die(f"a line of {name}'s provenance opens with !! "
                    f"and is not the charmaps one: {line!r}")
            unchecked.append({'package': m[1], 'why': m[2]})
    return unchecked


def build_row(sd):
    """How the build Side `sd` was rebuilt (run_store's table rebuilt):
    the patches applied of the SRPM's, each file fetched (package, url,
    sha256, whether metadata lists it) in BUILD_FILES' order, and each
    line build_sources verified, in order."""
    prov = sd.prov
    files = (prov.get('fetched') or {}).get('files') or {}
    verified = list(prov.get('verified') or ())
    _charmaps_unchecked(label(sd), verified)
    return (len(prov.get('applied') or ()), prov.get('patches'),
            [(key, files[key]['url'], files[key]['sha256'],
              files[key].get('listed') is not False)
             for key, _ in BUILD_FILES if files.get(key)],
            verified)


def build_entry(name, commit, row):
    """What 'Build provenance' prints of the build `name`, whose commit
    is `commit`, from its row (build_row): its name, the 12 hex of its
    commit, its tag, each file fetched (url, sha256 and whether metadata
    lists it), each "checked:" line in order, the tarball's against its
    tag first, and the patches applied of the SRPM's; and what its `!!`
    of charmaps not checked says (build_sources.check_charmaps), printed
    under the block as build_charmaps_unchecked."""
    import build_sources as bs
    applied, of, files, verified = row
    tag = upstream_tag(name)
    return {'build': name, 'commit': commit[:12], 'tag': tag,
            'charmaps_unchecked': _charmaps_unchecked(name, verified),
            'files': [{'package': key, 'url': url, 'sha256': sha,
                       'listed': listed}
                      for key, url, sha, listed in files],
            'checked': [bs.TARBALL_IS_TAG % tag] + [
                line for line in verified if not line.startswith('!!')],
            'patches': {'applied': applied, 'of': of}}


def build_provenance_lines(entries):
    """What 'Build provenance' prints of `entries` (build_entry). URLs are
    never wrapped, so they can be copied whole."""
    titles = dict(BUILD_FILES)
    lines = list(BUILD_PROVENANCE_HEAD)
    for e in entries:
        lines.append(f"  {e['build']} = {e['commit']}, one parent: "
                     f"{e['tag']}")
        for f in e['files']:
            lines.append(f"    {titles[f['package']]:<20} {f['url']}")
            lines.append(f"    {'':<20} sha256 {f['sha256']}")
            if not f['listed']:
                # build_sources.where_from: a folder with no source
                # metadata (vault 9.3), the SRPM taken from its listing.
                lines += textwrap.fill(
                    "no metadata gives this sha256: it is the file's as "
                    "downloaded", width=78, initial_indent=' ' * 25,
                    subsequent_indent=' ' * 25).split('\n')
        # Cut at 78 columns under "checked:" (16.335).
        for c in e['checked']:
            lines += _checked(c).split('\n')
        p = e['patches']
        text = (f"patches: {p['applied']} of the SRPM's {p['of']} change "
                f"localedata/ or locale/, applied in the order rpm "
                f"recorded")
        lines += textwrap.fill(text, width=78, initial_indent='    ',
                               subsequent_indent='             ',
                               break_on_hyphens=False,
                               break_long_words=False).split('\n')
    return lines


def report_build_provenance(builds):
    """Print where each build Side came from and what was checked
    (build_entry, returned); a `!!` for each build's charmaps not checked,
    and one for what is not checked for any build."""
    import run_store as rs
    entries = _stored(lambda p: rs.write_rebuilt(
        p, _by_build(builds, build_row)), drawn_rebuilt)
    if entries is None:
        entries = [build_entry(label(sd), sd.ref, build_row(sd))
                   for sd in builds]
    for line in build_provenance_lines(entries):
        print(line)
    for e in entries:
        for u in e['charmaps_unchecked']:
            step1_warn('build_charmaps_unchecked', dict(u, build=e['build']))
    try:
        data = build_not_checked_data(entries)
    except ValueError as e:
        die(f"what is not checked for these builds cannot be said: {e}", 2)
    step1_warn('build_not_checked', data)
    return entries


def _main(argv):
    if len(argv) == 3 and argv[0] == 'pair-slug':
        # audit.sh names every file a Python step also writes with this rather
        # than with bash's own replacement, which under LC_ALL=C replaces each
        # byte of a character outside ASCII where this replaces the character
        # once. The summary then looked for a file the step, which uses this
        # function, had written under another name.
        print(pair_slug(argv[1], argv[2]))
        return 0
    if len(argv) >= 2 and argv[0] == 'provenance':
        repo = find_repo()
        check_refs(repo, *argv[1:])
        report_tag_provenance(repo, *argv[1:])
        return 0
    if argv and argv[0] == 'sides':
        # What the run compares (compared_sides), which audit.sh prints
        # under "What was compared"; its errors, when the run ends.
        if len(argv) != 3:
            die("usage: glibc_locale_data.py sides <old> <new>")
        here = os.path.dirname(os.path.abspath(__file__))
        compared_sides(here, argv[1], argv[2])
        return 0
    if argv and argv[0] == 'resolve':
        # audit.sh, before anything runs: the kind of each side, by the one
        # rule every step applies (is_build_name), so that it picks each
        # sentence of its summary by what the side is. latest-elN is a
        # build, marked `latest` in a third field, and asks nothing of the
        # network here: audit.sh lays out the machines' files first
        # (machine_sides refuses latest-elN with them), then has `latest`
        # resolve it.
        if len(argv) != 5 or argv[1] != '--to':
            die("usage: glibc_locale_data.py resolve --to <file> <old> <new>")
        with open(argv[2], 'w', encoding='utf-8') as fh:
            for name in argv[3:]:
                if latest_major(name) is not None:
                    fh.write(f"{name}\tbuild\tlatest\n")
                else:
                    bare = without_arch(name)
                    kind = 'build' if is_build_name(bare) else 'tag'
                    fh.write(f"{bare}\t{kind}\n")
        return 0
    if argv and argv[0] == 'machines':
        # audit.sh, given each machine's file, before the sides are read:
        # which side the run reads (machine_sides), its kind and its tag, a
        # line each in --to; what it read of each side into the run's
        # database (RUN_DB_ENV), and on stdout what that draws (step0_draw).
        # Each machine's laid-out file says whether it holds the locale
        # sources, and why not (sources-not-included).
        if len(argv) != 9 or argv[1] != '--to':
            die("usage: glibc_locale_data.py machines --to <file> <old> "
                "<new> <old_build> <new_build> <old_folder> <new_folder>")
        no_sources = []
        for folder in argv[7:9]:
            if os.path.isdir(os.path.join(folder, 'locales')):
                no_sources.append(None)
                continue
            try:
                with open(os.path.join(folder, 'sources-not-included'),
                          encoding='utf-8') as fh:
                    why = fh.read().strip()
            except OSError:
                why = ''
            no_sources.append(why or "the file gives no reason")
        sides, facts = machine_sides(argv[3:5], argv[5:7], no_sources)
        with open(argv[2], 'w', encoding='utf-8') as fh:
            for name, kind, tag in sides:
                fh.write(f"{name}\t{kind}\t{tag}\n")
        path = os.environ.get(RUN_DB_ENV)
        if path:
            import run_store as rs
            try:
                rs.write_step0(path, facts)
                drawn = step0_drawn(path)
            except rs.StoreError as e:
                die(f"cannot record what step 0 read: {e}", 2)
        else:
            drawn = step0_draw(facts)
        _, lines, _ = drawn
        for ln in lines:
            print(ln, flush=True)
        return 0
    if argv and argv[0] == 'latest':
        # audit.sh, once for the whole run: each latest-elN replaced by the
        # newest build of RHEL N the mirror lists (build_sources.latest,
        # which reads the metadata every time), each N asked once, all of it
        # before anything is written. A refusal dies with its reason: a
        # side that cannot be resolved is never read as a tag.
        if len(argv) != 5 or argv[1] != '--to':
            die("usage: glibc_locale_data.py latest --to <file> <old> <new>")
        found = {}
        for name in argv[3:]:
            major = latest_major(name)
            if major is None or major in found:
                continue
            import build_sources as bs
            try:
                found[major] = bs.latest(major)
            except bs.Refused as e:
                die(f"cannot resolve {name}: {e}")
        sides = [found[latest_major(name)].build
                 if latest_major(name) is not None else name
                 for name in argv[3:]]
        with open(argv[2], 'w', encoding='utf-8') as fh:
            for side in sides:
                fh.write(side + '\n')
        rows = {n: (got.mirror + got.tree, got.timestamp)
                for n, got in found.items()}
        path = os.environ.get(RUN_DB_ENV)
        if path:
            import run_store as rs
            try:
                rs.write_latest(path, rows)
                entries = latest_drawn(path, argv[3:], sides)
            except rs.StoreError as e:
                die(f"cannot record what latest-elN resolved: {e}", 2)
        else:
            entries = latest_draw(argv[3:], sides, rows)
        for e in entries:
            for line in latest_lines(e):
                print(line, flush=True)
        return 0
    if argv and argv[0] == 'order-words':
        # audit.sh, after the sides: the order check's words as the sides
        # wrote them (write_order_words), read by run_store.read, which
        # refuses a run whose words were never written, then the pair's
        # word drawn from the two classes as report_data draws it
        # (class_word). Words on stdout and nothing else, because audit.sh
        # captures them in a variable; a refusal goes to stderr.
        if len(argv) != 2:
            die("usage: glibc_locale_data.py order-words <run database>")
        import run_store as rs
        try:
            r = rs.read(argv[1])
        except rs.StoreError as e:
            die(f"cannot read the order check's words: {e}")
        print(r.order, r.nothing_compared, r.old_class, r.new_class,
              class_word(r.old_class, r.new_class))
        return 0
    if argv and argv[0] in ('step2-list', 'step2-removed'):
        # audit.sh's summary, under "-- Listed by step 2" and under
        # "-- Removed": step 2's list and what is gone, each drawn from the
        # run's database (filter_lc_collate_changes.summary_from_db and
        # removed_from_db) by the function step 2 drew it with
        # (listed_drawn, rules_drawn), for the list file named; refused
        # where step 2 did not get to the end of it.
        # Ctrl-C ends it as it ends the shell lines it replaced, with no
        # traceback; its lines are written as bytes, the list file's path
        # as given (a folder whose name is not UTF-8 included).
        import signal
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        if len(argv) != 3:
            die(f"usage: glibc_locale_data.py {argv[0]} <run database> "
                f"<list file>")
        import filter_lc_collate_changes as flc
        import run_store as rs
        draw, what = {
            'step2-list': (flc.summary_from_db, "step 2's list"),
            'step2-removed': (flc.removed_from_db, "what step 2 found gone"),
        }[argv[0]]
        # The bytes of the path, whatever encoding the locale gave them.
        listed = os.fsencode(argv[2]).decode('utf-8', 'surrogateescape')
        try:
            lines = draw(argv[1], listed)
        except (rs.StoreError, ValueError) as e:
            die(f"cannot draw {what} from the run's database: {e}")
        sys.stdout.flush()
        sys.stdout.buffer.write(''.join(line + '\n' for line in lines)
                                .encode('utf-8', 'surrogateescape'))
        sys.stdout.flush()
        return 0
    if argv and argv[0] == 'warnings':
        # audit.sh's summary, under "-- Warnings the clean results above do
        # NOT cover" (warning_blocks). Refused rather than cut short;
        # Ctrl-C as in step2-list.
        import signal
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        if len(argv) != 2:
            die("usage: glibc_locale_data.py warnings <run database>")
        import run_store as rs
        try:
            blocks = warning_blocks(argv[1])
        except (rs.StoreError, ValueError) as e:
            die(f"cannot draw the run's `!!` from its database: {e}")
        for block in blocks:
            print(block)
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(_main(sys.argv[1:]))
