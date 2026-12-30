#!/usr/bin/env bash
#
# Run the whole glibc collation audit for one version pair.
#
# The steps exist because the method asks distinct questions, not because a
# user should have to type one command per step. This runs them in order and
# ends with a consolidated summary, whose first list is step 2's.
#
# Usage:
#   ./audit.sh <old> <new>
#              [--old-node FILE --new-node FILE]
#
# Each side is a glibc tag, or a build named as `rpm -q glibc` names it
# without the architecture (glibc-2.34-275.el9_8): each step that reads that
# side then reads the build's own localedata/ and locale/, rebuilt from its
# source RPM, in place of the tag. A side can also be latest-elN, for a machine
# not installed yet: the newest build of RHEL N that Rocky Linux's mirror
# lists, resolved once, and named, before anything else reads the sides.
# Given each machine's file (--old-node, --new-node),
# the run reads that machine's own locale sources and charmaps, as the
# build the file names, in place of its tag; a file without the sources, or
# naming a build that is not of RHEL 8, 9 or 10, makes both sides read their
# tags when that side was given as its tag, and the run says so; given as
# the build itself, the run is refused.
#
# The order of the two tags is not a formality: every step assumes the second
# one is the newer. Given them the other way round the run used to go to the
# end at exit 0 with a plausible summary -- step 2 calling a deleted locale a
# harmless addition. A reversed pair is
# refused now. One commit spelt two ways -- a tag and its own sha -- is run,
# and the run says that nothing was compared.
#
# Direction is the ONLY property of the pair that is constrained. How far apart
# the two releases are is not checked anywhere: an upgrade that skips a release
# is one pair of tags, not two runs added up. Measured on one triple --
# glibc-2.28 against glibc-2.39 reports the union of what 2.28..2.34 and
# 2.34..2.39 report, C.UTF-8 included, except that a locale renamed on the way
# (aa_ER@saaho) is listed only as removed. One triple is not every triple.
#
# The --*-node options are optional, and go together. Each is the one file
# `scripts/locale_order.py --extract` wrote on that machine, holding its
# measurement (how its own glibc sorts every locale), its locale sources, its
# charmaps and its glibc build. A file without the sources or the charmaps
# says why, and the run repeats it where their checks would have answered.
# Step 11 compares the two measurements, so it answers from each machine's
# glibc rather than from locale sources, compares each locale's compiled sort
# table, names the characters and other strings that moved (outside UTF-8,
# by the old machine's charmaps), and checks what it measured against each
# machine's charmaps. When step 2 compares the two machines' own locale
# sources, each locale of the old machine step 11 names is set beside step
# 2's rules for it; otherwise the run says what step 2 compared.
#
# Example (the names are examples -- `ldd --version` on each node gives the
# tag, `rpm -q glibc` the build):
#   ./audit.sh glibc-2.28 glibc-2.34
#   ./audit.sh glibc-2.28 glibc-2.34 --old-node old.tar --new-node new.tar
#   ./audit.sh glibc-2.28-251.el8_10.40 glibc-2.34-275.el9_8
#   ./audit.sh glibc-2.34-275.el9_8 latest-el10
set -euo pipefail
# Started as sh (macOS), bash would not take the process substitution below.
set +o posix

usage() {
  echo "usage: $0 <old> <new>" >&2
  echo "         [--old-node FILE --new-node FILE]" >&2
  echo "       e.g. $0 glibc-2.28 glibc-2.34" >&2
  echo "            $0 glibc-2.28-251.el8_10.40 glibc-2.34-275.el9_8" >&2
  echo "            $0 glibc-2.34-275.el9_8 latest-el10" >&2
  echo "       each side is a glibc tag, glibc-<version> (run \`ldd --version\` on" >&2
  echo "       the node), or a build as \`rpm -q glibc\` names it without the" >&2
  echo "       architecture, rebuilt from its source RPM, or latest-elN for a" >&2
  echo "       machine not installed yet: the newest build of RHEL N on Rocky" >&2
  echo "       Linux's mirror, named before anything is read." >&2
  echo "       OLD first, NEW second: a reversed pair is refused, not" >&2
  echo "       answered. Distance is NOT checked: RHEL8 to RHEL10 is one" >&2
  echo "       pair, glibc-2.28 glibc-2.39, not two runs added up. What" >&2
  echo "       that reports was measured with glibc-2.34 in the middle" >&2
  echo "       (docs/scope.md). Every --* option takes a value." >&2
  echo >&2
  echo "       The --*-node options are OPTIONAL and go together. Each is the" >&2
  echo "       one file scripts/locale_order.py --extract wrote on that" >&2
  echo "       machine, with its measurement, its build, its locale sources and" >&2
  echo "       its charmaps (a file without them says why). The measurement is" >&2
  echo "       how the machine's own glibc sorts every locale, which step 11" >&2
  echo "       compares: it sees what a comparison of files cannot, a locale" >&2
  echo "       whose files did not change can still sort differently. Step 2" >&2
  echo "       reads each machine's own locale sources and charmaps, as the" >&2
  echo "       build its file names, in place of the tag (the side given is" >&2
  echo "       that build or its tag), and downloads nothing. A file without" >&2
  echo "       the sources, or naming a build that is not of RHEL 8, 9 or 10," >&2
  echo "       makes both sides read their tags when that side was given as" >&2
  echo "       its tag, and the run says so; given as the build itself, the" >&2
  echo "       run is refused. When step 2 compares the two machines' own" >&2
  echo "       locale sources, each locale of the old machine step 11 names is" >&2
  echo "       set beside step 2's rules for it; otherwise the run says what" >&2
  echo "       step 2 compared." >&2
  echo >&2
  echo "       Exit code 0 means the run finished. Any other means it did" >&2
  echo "       not, and what it printed may not be the whole answer." >&2
  exit 2
}

[ $# -ge 2 ] || usage
OLD=$1
NEW=$2
shift 2

# Every option here takes a value, and `shift 2` with only one argument left
# exits 1 under `set -e` printing NOTHING -- measured with an option as the
# last word on the line. An empty value is refused for the same reason it is
# not accepted from a file: `--old-node ""` leaves OLD_NODE empty, which is
# indistinguishable from not having passed the machine's file at all.
needs_value() {
  [ -n "${2:-}" ] || { echo "error: $1 needs a value" >&2; usage; }
}
# OLD_ORDER and NEW_ORDER are not options: they are the measurements laid
# out of the machines' files, below.
OLD_ORDER=""; NEW_ORDER=""; OLD_NODE=""; NEW_NODE=""
while [ $# -gt 0 ]; do
  case $1 in
    --old-node)        needs_value "$@"; OLD_NODE=$2;    shift 2 ;;
    --new-node)        needs_value "$@"; NEW_NODE=$2;    shift 2 ;;
    *) echo "error: unknown argument '$1'" >&2; usage ;;
  esac
done
# The Python steps need 3.7 (str.isascii, subprocess's capture_output); an
# older python3 would stop the first of them with a traceback. Each refusal
# below has its own message: a version that cannot be read is neither old
# nor new.
PY_VERSION=$(python3 -c \
  'import sys; print("%d.%d" % sys.version_info[:2])') || {
  echo "error: python3 did not run here; audit.sh needs python3 3.7" \
    "or newer" >&2
  exit 2; }
case $PY_VERSION in
  3.[7-9]|3.[1-9][0-9]|[4-9].*) ;;
  [0-2].*|3.[0-6])
    echo "error: audit.sh needs python3 3.7 or newer; python3 here is" \
      "$PY_VERSION" >&2
    exit 2 ;;
  *) echo "error: could not read python3's version ('$PY_VERSION')" >&2
     exit 2 ;;
esac
HERE=$(cd "$(dirname "$0")" && pwd)
SCRIPTS="$HERE/scripts"
# Inherit the user's setting. Never invent a private directory. The step scripts resolve this same variable
# independently.
OUT_DIR=${PG_GLIBC_AUDIT_OUT:-/tmp/pg-glibc-collation-audit}
export PG_GLIBC_AUDIT_OUT="$OUT_DIR"

# What each side is: a ref of the glibc clone (a tag, or a commit given by
# its id or a branch), or a build named as `rpm -q glibc` names it
# (glibc-2.34-275.el9_8), by the rule every step applies. The summary picks
# its blocks by it: a block about what upstream source cannot show is false
# of a build, whose own sources the steps read. latest-elN is a build too,
# and nothing here asks the network what it is: that is done once, below,
# after the machines' files are checked.
# What a run leaves when it ends, however it ends (but where bash ends without
# running this function whole: by SIGKILL, or by a second signal that comes as
# the first is ending it; its temporary files go then too, removed by the
# process started below, MARK): how it ended, in its database (below), its
# temporary files (the steps' own once no step is left) and any file a step
# was cut writing (WRITING, below) gone, and, where step 11 had compared the
# two measurements and a later step stopped the run before step 11's report
# was printed, the command that prints it (16.144): it is worked out first
# (below), and printed only after 'What was compared' and step 2. One
# function, set once, so that no trap replaces another; it changes no exit
# code.
#
# A run that stops before its pair is named -- refused for a machine's file
# cut short, the two files the other way round, a side that is not the
# build its file names, or cut short itself -- leaves in $OUT_DIR its
# database alone, under the sides as typed (STOPPED_DB, below, in place of
# the one an earlier such run left). Whatever else is there stays as it was:
# an earlier run's files, of whichever pair, or the user's own; and, when
# this function runs, it says that none of it is this run's (16.211). The
# machines' files are laid out under TMPDIR (NODE_TMP, below), and this
# function removes them, or that process where this one does not run whole.
# UNTOUCHED_OUT is cleared at the first file it removes or writes there,
# under the pair's name, and no run ends well before that. The exit code is
# not asked: bash 3.2 hands this function 0 after a SIGTERM or a SIGHUP.
#
# Until then a SIGTERM or a SIGHUP sent to this script alone (kill <pid>,
# pkill -f audit.sh) reaches no step it runs, and bash used to end at once
# and run this function while the step went on: --unpack laid its side out
# again after it had been removed, then in $OUT_DIR, and the run said it had
# left nothing there (16.339); resolve wrote RESOLVED again. So bash takes both
# signals until the run's database is in $OUT_DIR (RUN_DB, below), runs the
# trap once the step under way has ended (measured: about 0.3 s for
# --unpack), and ends by the same signal. latest-elN, which waits on the
# mirror, is stopped instead, below.
# A signal to the whole group (Ctrl-C, a closed terminal) ends the step too,
# as before, and the run ends by that signal or, where bash sees the step
# ended before its own signal comes, with the step's code: 128 and the
# signal's number, or Python's own 1. One ignored when the run started
# (nohup) stays ignored. The trap for Ctrl-C, below, says why it is taken for
# the whole run.
#
# How the run ended goes into its database (run_store.py, outcome) from
# two places alone: the script's last line writes that it ended, and this
# function that it stopped, whatever stopped it, with its exit code and
# what it had printed on its error output. All of that output, this
# script's own and every step's, goes to one file (SAID), which this
# function also prints, before any line of its own, on the real one
# (fd 3): nothing but an error is written there, so nothing waits for it.
# A run this function never sees end (SIGKILL, a power cut, a second signal
# that ends bash before its first line) leaves its database as it was made,
# not ended, if it was in $OUT_DIR by then, and none there if it was not.
UNTOUCHED_OUT=1
RESOLVED=""; NODE_TMP=""; ORDER_UNPRINTED=""; RUN_TMP=""
STEP_TMP=""; SAID=""; SAYING=""; RUN_DB=""; STOPPED_DB=""; ENDED=""; BEGAN=""
WRITING=(); ORDER_SQL=""
# The exit code of a run that stops: the one of the command that failed, or
# the one `stop` is given, which every refusal below uses. With none, the
# run was ended from outside (a signal, or no process to be had): $? after
# a signal is whatever the command before it left (measured on bash 3.2,
# 4.4, 5.1 and 5.2). From the moment a run begins to end (here, at the
# command that failed, or after the script's last line) its signals are
# ignored: one that came before on_exit's first line would end bash there,
# and on_exit would not run.
CODE=""
stop() { trap '' INT TERM HUP QUIT PIPE; CODE=$1; exit "$1"; }
# A step that failed, by its exit code: every refusal of --unpack and of
# --compare is a 2 (locale_order.die). Any other refused nothing, and the run
# stops with it: a signal ended the step (128 and its number), or Python ended
# with 1, as it does where a Ctrl-C comes as it starts, or on an error of its
# own.
FAILED=0
not_cut() { [ "$1" = 2 ] || stop "$1"; FAILED=$1; }
on_exit() {
  # A second signal (Ctrl-C twice, a terminal that closes, `timeout`), or a
  # reader that is gone, does not cut what is below, tenths of a second; the
  # run still ends as it was ending.
  trap '' INT TERM HUP QUIT PIPE
  local left="" silent="" unstored=""
  if [ -n "$SAID" ]; then
    exec 2>&3 3>&-
    # Its room was taken with zeros, which are not part of what was said.
    LC_ALL=C tr -d '\0' < "$SAID" >&2 || true
    if [ -n "$CODE" ] && [ -n "$SAYING" ] &&
       [ -z "$(LC_ALL=C tr -d '\0' < "$SAID" | head -c 1)" ]; then
      silent=1
    fi
  fi
  # First what takes the most room: the disk may be full. Renamed before it
  # is removed: a step this script alone was killed under goes on, and finds
  # all of it or none, and with none it writes nothing in the run's database
  # (run_store._open).
  if [ -n "$NODE_TMP" ]; then
    mv "$NODE_TMP" "$NODE_TMP.gone" 2>/dev/null || true
    rm -rf "$NODE_TMP" "$NODE_TMP.gone" || true
  fi
  [ -z "$RESOLVED" ] || rm -f "$RESOLVED" || true
  # Until `place` has moved it, the database is still under TMPDIR: it goes
  # into the folder under the sides as typed. `stopped` removes SAID once
  # read. Off the terminal: Python does not start on one that has closed.
  if [ -n "$ENDED" ] || [ -z "$BEGAN" ]; then
    :
  elif [ -n "$RUN_TMP" ] && [ -f "$RUN_TMP/run.sqlite" ]; then
    unstored=$(python3 "$SCRIPTS/run_store.py" stopped \
      --db="$RUN_TMP/run.sqlite" --began="$BEGAN" ${CODE:+"--code=$CODE"} \
      --said="$SAID" --to="$STOPPED_DB" ${RUN_DB:+"--half=$RUN_DB"} \
      2>&1 < /dev/null) && left=1 || true
  elif [ -n "$RUN_DB" ] && [ -f "$RUN_DB" ]; then
    unstored=$(python3 "$SCRIPTS/run_store.py" stopped --db="$RUN_DB" \
      --began="$BEGAN" ${CODE:+"--code=$CODE"} \
      --said="$SAID" 2>&1 < /dev/null) || true
  fi
  # After `stopped` has read SAID: a step this script alone was killed under
  # goes on, and says that it cannot write a file whose .partial is gone.
  if [ -z "$ENDED" ] && [ -n "$ORDER_SQL" ]; then
    rm -f "${WRITING[@]/%/.partial}" "$ORDER_SQL".[[:upper:]]*.sql.partial ||
      true
  fi
  [ -z "$SAID" ] || rm -f "$SAID" || true
  [ -z "$RUN_TMP" ] || rm -rf "$RUN_TMP" || true
  # With neither the run's end nor a code, it was ended from outside and a
  # step may be going on: without its TMPDIR git checks no tag's signature,
  # and the step would store a good one as not checked. The folder goes once
  # the step ends (MARK, below).
  if [ -n "$ENDED$CODE" ] && [ -n "$STEP_TMP" ]; then
    rm -rf "$STEP_TMP" 2>/dev/null || true
  fi
  # Printed last, and a line that cannot be printed changes nothing.
  exit_lines >&2 || true
}
exit_lines() {
  if [ -n "$silent" ]; then
    echo "error: the run stopped, exit code $CODE, and printed no reason."
  fi
  [ -z "$unstored" ] || printf '%s\n' "$unstored"
  if [ -n "$left" ]; then
    echo "       This run left only $STOPPED_DB,"
    echo "       which says why it stopped;" \
      "no other file there is from this run."
  elif [ -n "$UNTOUCHED_OUT" ]; then
    echo "       This run left nothing in $OUT_DIR;"
    echo "       none of the files there is from this run."
  fi
  if [ -n "$ORDER_UNPRINTED" ]; then
    echo "note: step 11 compared the two measurements before the run stopped;"
    echo "      its report, not printed above, is what this prints:"
    printf '        python3 %q --report %q\n' "$SCRIPTS/locale_order.py" \
      "$RUN_DB"
  fi
}
trap on_exit EXIT
set -E
trap 'CODE=$?; trap "" INT TERM HUP QUIT PIPE' ERR
# The sides as the user typed them, into the run's facts when one is
# latest-elN (run_store.py's --old-asked and --new-asked; LATEST_ASKED,
# below).
ASKED_OLD=$OLD; ASKED_NEW=$NEW; LATEST_ASKED=""
# A run started with its error output closed goes on, as it always did.
[ -e /dev/fd/2 ] || exec 2>/dev/null
exec 3>&2
# The temporary files on_exit does not get to remove (a second signal,
# SIGKILL), or leaves to a step that goes on, go all the same: a process of a
# session of its own, which no signal to this script's group reaches, waits
# until neither this script nor a step of it is left to hold the pipe, and
# removes the files under TMPDIR that carry this run's mark. Its output is
# turned away in an exec of its own: in one with python3, macOS's bash 3.2
# leaves it a copy of the run's output open, and who reads the run through a
# pipe would wait for it too.
#
# The signals are ignored while it is started, about a millisecond, so that it
# ignores them from its first instant: one to the group would end it, and the
# temporary file being made as the run is cut would stay.
MARK=$$.$RANDOM$RANDOM
trap '' INT TERM HUP QUIT
exec 4> >(exec > /dev/null 2>&1 3>&-
          exec python3 -c 'import glob, os, sys
os.setsid()
sys.stdin.buffer.read()
left = glob.glob(glob.escape(sys.argv[1]) + "/pg-glibc-*." + sys.argv[2] + ".*")
os.execvp("rm", ["rm", "-rf", "--", *left])' \
  "${TMPDIR:-/tmp}" "$MARK")
# Taken for the whole run: where a Ctrl-C comes as Python starts or ends, the
# step can end with 1 or with 0, and bash, with no trap for it, can take that
# code as the step's own answer and forget the Ctrl-C.
trap 'trap - INT; kill -INT $$' INT
trap 'trap - TERM; kill -TERM $$' TERM
trap 'trap - HUP; kill -HUP $$' HUP
# macOS's bash 3.2 does not run on_exit after a SIGQUIT (Ctrl-\) it has no
# trap for; 131, as bash 5 ends by one.
trap 'stop 131' QUIT
SAID=$(mktemp "${TMPDIR:-/tmp}/pg-glibc-said.$MARK.XXXXXX")
# 64 kB of it taken now: with the disk full when the run stops, what it
# says is written over them, and is not lost.
head -c 65536 /dev/zero > "$SAID"
exec 2<>"$SAID"
SAYING=1
slug() { python3 "$SCRIPTS/glibc_locale_data.py" pair-slug "$1" "$2"; }
STOPPED_DB="$OUT_DIR/run.stopped.$(slug "$OLD" "$NEW").sqlite"
# The run's database (scripts/run_store.py), made here with its tables, no
# run yet and 'not ended', in a folder of its own under TMPDIR, which
# on_exit removes; step 0 writes there what it read of each side, and
# latest-elN what it resolved of each N (below); its run is written once
# the pair is named, and it is moved into $OUT_DIR then (RUN_DB, below). A
# run that stops before that leaves it as STOPPED_DB.
RUN_TMP=$(mktemp -d "${TMPDIR:-/tmp}/pg-glibc-run.$MARK.XXXXXX")
BEGAN=$(python3 "$SCRIPTS/run_store.py" create --db="$RUN_TMP/run.sqlite")
RESOLVED=$(mktemp "${TMPDIR:-/tmp}/pg-glibc-resolve.$MARK.XXXXXX")
# TMPDIR of the steps, and of the git they run: a step cut short leaves there
# what it was writing (a machine's charmaps, 18 MB).
OWN_TMP=${TMPDIR:-/tmp}
STEP_TMP=$(mktemp -d "$OWN_TMP/pg-glibc-steps.$MARK.XXXXXX")
export TMPDIR=$STEP_TMP
python3 "$SCRIPTS/glibc_locale_data.py" resolve --to "$RESOLVED" "$OLD" "$NEW"
# A build typed as `rpm -q glibc` prints it, with the architecture, is read
# without it (glibc_locale_data.without_arch).
OLD=$(sed -n 1p "$RESOLVED" | cut -f1)
NEW=$(sed -n 2p "$RESOLVED" | cut -f1)
OLD_KIND=$(sed -n 1p "$RESOLVED" | cut -f2)
NEW_KIND=$(sed -n 2p "$RESOLVED" | cut -f2)
OLD_LATEST=$(sed -n 1p "$RESOLVED" | cut -f3)
NEW_LATEST=$(sed -n 2p "$RESOLVED" | cut -f3)
for kind in "$OLD_KIND" "$NEW_KIND"; do
  case $kind in
    tag|build) ;;
    *)
      echo "error: the sides came back as '$OLD_KIND' and '$NEW_KIND', not tag" >&2
      echo "       or build. Not continuing." >&2
      stop 1
      ;;
  esac
done
# The route the pair takes (glibc_locale_data.pair_noun): tags (two refs of
# the clone, a commit included), builds, or sides (a ref and a build). A
# sentence names the sides by WORD instead, drawn below from each side's
# class, which the sides write (order-words). Set again below once each
# machine's file has said what its side is.
set_noun() {
  if [ "$OLD_KIND" = tag ] && [ "$NEW_KIND" = tag ]; then
    NOUN=tags
  elif [ "$OLD_KIND" = build ] && [ "$NEW_KIND" = build ]; then
    NOUN=builds
  else
    NOUN=sides
  fi
}
set_noun

# One machine's file compares nothing.
if { [ -n "$OLD_NODE" ] && [ -z "$NEW_NODE" ]; } ||
   { [ -z "$OLD_NODE" ] && [ -n "$NEW_NODE" ]; }; then
  echo "error: --old-node and --new-node go together: one machine's file" >&2
  echo "       alone compares nothing" >&2
  stop 2
fi

# Each machine's file is checked and laid out here, before anything reads the
# sides, because it names the build that machine runs, and the run reads
# that build from the machine's own locale sources, which the file holds
# (glibc_locale_data.machine_sides; nothing is downloaded): the side typed
# must be that build or its tag. A file that holds no locale sources, or
# names a build that is not of RHEL 8, 9 or 10, makes both sides read their
# tags when that side was given as its tag (given as the build itself, the
# run is refused), and NODE_NOTE says so; the warnings block repeats it
# from what step 0 wrote into the run's database. Laid out in OWN_TMP,
# above, for as long as the run lasts.
OLD_TAG=$OLD; NEW_TAG=$NEW; NODE_NOTE=""
if [ -n "$OLD_NODE" ]; then
  # Removed by on_exit, above.
  NODE_TMP=$(mktemp -d "$OWN_TMP/pg-glibc-nodes.$MARK.XXXXXX")
  for side in old new; do
    if [ "$side" = old ]; then file=$OLD_NODE; else file=$NEW_NODE; fi
    python3 "$SCRIPTS/locale_order.py" --unpack "$file" "$NODE_TMP/$side" ||
      not_cut $?
    if [ "$FAILED" != 0 ]; then
      echo "error: the $side node's file could not be used (above). Not continuing." >&2
      stop 2
    fi
  done
  # What it read of each side goes into the run's database (RUN_TMP,
  # above; glibc_locale_data.RUN_DB_ENV), and what it prints is drawn from
  # there, as the summary page draws it.
  NODE_NOTE=$(PG_GLIBC_AUDIT_RUN_DB="$RUN_TMP/run.sqlite" \
    python3 "$SCRIPTS/glibc_locale_data.py" machines --to "$RESOLVED" \
    "$OLD" "$NEW" "$(cat "$NODE_TMP/old/build-id")" "$(cat "$NODE_TMP/new/build-id")" \
    "$NODE_TMP/old" "$NODE_TMP/new")
  [ -z "$NODE_NOTE" ] || printf '%s\n' "$NODE_NOTE"
  OLD=$(sed -n 1p "$RESOLVED" | cut -f1); NEW=$(sed -n 2p "$RESOLVED" | cut -f1)
  OLD_KIND=$(sed -n 1p "$RESOLVED" | cut -f2); NEW_KIND=$(sed -n 2p "$RESOLVED" | cut -f2)
  OLD_TAG=$(sed -n 1p "$RESOLVED" | cut -f3); NEW_TAG=$(sed -n 2p "$RESOLVED" | cut -f3)
  set_noun
fi

# latest-elN, the newest build of RHEL N that Rocky Linux's mirror lists,
# replaced by that build's name, once for the whole run and before PAIR, so
# that every file, step and sentence below reads the name and the run is the
# one that name would give. The line saying which build it took is printed
# here and nowhere else. A side that cannot be resolved stops the run.
#
# The mirror can take as long as it likes to answer, and a kill must not wait
# for it: latest runs in the background, and a signal stops it, waits for it
# and ends the run by that signal (Ctrl-\, with 131, as everywhere: its trap
# above says why). A step in the background ignores SIGINT and SIGQUIT
# (Ctrl-C, Ctrl-\), so those are taken here too. The traps are set before
# the step starts, and stop_latest takes the step from `jobs -p` when LATEST
# is not set yet: it lists the step from the moment bash starts it, and
# nothing before (this is the only step run in the background). Not
# $!: until the step starts it is the process that removes what on_exit does
# not (MARK, above), which jobs -p does not list (measured on bash 3.2).
if [ -n "$OLD_LATEST$NEW_LATEST" ]; then
  LATEST=""
  stop_latest() {
    trap - "$1"
    local pid=${LATEST:-$(jobs -p)}
    # Waited for only where kill finds it. Where the step ends right as the
    # signal comes, bash can take its end and forget it (3.2, 4.4, 5.1 and
    # 5.2), and a wait for it then goes on while bash has any other child: the
    # process started at MARK, above, which waits for this script to end.
    if [ -n "$pid" ] && kill -TERM "$pid" 2>/dev/null; then
      wait "$pid" 2>/dev/null || true
    fi
    [ "$1" != QUIT ] || stop 131
    kill -"$1" $$
  }
  trap 'stop_latest TERM' TERM
  trap 'stop_latest HUP' HUP
  trap 'stop_latest INT' INT
  trap 'stop_latest QUIT' QUIT
  # What it resolved of each N goes into the run's database (RUN_TMP,
  # above; glibc_locale_data.RUN_DB_ENV), and the line it prints takes
  # the folder and the date from there, through the function the summary
  # page draws it with (latest_draw).
  LATEST_ASKED=1
  PG_GLIBC_AUDIT_RUN_DB="$RUN_TMP/run.sqlite" \
    python3 "$SCRIPTS/glibc_locale_data.py" latest \
    --to "$RESOLVED" "$OLD" "$NEW" &
  LATEST=$!
  wait "$LATEST"
  LATEST=""
  trap 'trap - TERM; kill -TERM $$' TERM
  trap 'trap - HUP; kill -HUP $$' HUP
  trap 'trap - INT; kill -INT $$' INT
  trap 'stop 131' QUIT
  OLD=$(sed -n 1p "$RESOLVED"); NEW=$(sed -n 2p "$RESOLVED")
  if [ -z "$OLD" ] || [ -z "$NEW" ]; then
    echo "error: latest-elN came back as no build name. Not continuing." >&2
    stop 1
  fi
fi
# With a tag on one side only, that tag, which side it is, and the build on
# the other: set only now, so that the build is named as latest-elN resolved.
TAG_SIDE=""; TAG_NAME=""; BUILD_NAME=""
if [ "$NOUN" = sides ]; then
  if [ "$OLD_KIND" = tag ]; then
    TAG_SIDE=old; TAG_NAME=$OLD; BUILD_NAME=$NEW
  else
    TAG_SIDE=new; TAG_NAME=$NEW; BUILD_NAME=$OLD
  fi
fi

# Python block-buffers stdout when it is not a tty. Without this, what a
# step prints comes out only when a block fills or the step ends.
export PYTHONUNBUFFERED=1

# Every name below that a Python step also writes is spelled by the function
# that step uses, never by a second spelling here. bash's own
# ${x//[^A-Za-z0-9_.@+-]/_} replaces each byte of a character outside ASCII
# under LC_ALL=C, where pair_slug replaces the character once, and the summary
# then looked for a file the step had written under another name.
PAIR=$(slug "$OLD" "$NEW")

# Written until 29.4a by the sides and by this script: each build's commit,
# which the run's database holds now (RUN_DB, below), and the folder each
# machine's file was laid out in. Nothing reads them; removed below, so that
# one an earlier version left there is never taken for this run's.
OLD_SIDES_FILE="$OUT_DIR/build_sides.$PAIR.txt"
OLD_MACHINES_FILE="$OUT_DIR/machine_files.$PAIR.txt"
# Written by the sides until 29.4c: what 'What was compared' says of the
# tags, the machines, the rebuilt builds and the glibc versions, which the
# run's database holds now. Nothing reads it; removed below, like the two
# above.
OLD_COMPARED_FILE="$OUT_DIR/step1_compared.$PAIR.json"
# Written by audit.sh until 29.4f: step 0's note as data, which the run's
# database holds now; removed below like the files above (its `!!` file,
# step0.$PAIR.warnings.jsonl, goes with the steps' warnings files an
# earlier version left; since 29.6d audit.sh names none).
OLD_STEP0_NOTE="$OUT_DIR/step0.$PAIR.json"
# Written by audit.sh until 29.4g: what latest-elN printed, as data, which
# the run's database holds now; removed below like the files above.
OLD_LATEST_NOTE="$OUT_DIR/latest.$PAIR.json"
# Written by step 2 until 29.5a: what it printed of its rules, as data,
# which the run's database holds now; removed below like the files above.
OLD_STEP2_RULES="$OUT_DIR/step2_rules.$PAIR.json"
# Written by step 2 until 29.5b: what it printed of its character set check
# and of its transliterations, as data, which the run's database holds
# now; removed below like the files above.
OLD_STEP2_CHARACTER_SETS="$OUT_DIR/step2_character_sets.$PAIR.json"
OLD_STEP2_TRANSLITERATION="$OUT_DIR/step2_transliteration.$PAIR.json"
# Written by step 2 until 29.5c: the names of its list it could not
# compare, and what it compared with its rules for every measured name,
# which the run's database holds now; removed below like the files above.
OLD_STEP2_NOT_COMPARED="$OUT_DIR/step2_not_compared.$PAIR.txt"
OLD_RULES_FILE="$OUT_DIR/step2_rules_by_name.$PAIR.json"
# Written by step 11 until 29.6a-1: each locale's verdict and each
# measurement's sha256, which the run's database holds now; removed below
# like the files above.
OLD_VERDICTS="$OUT_DIR/measured_order_verdicts.$PAIR.json"
# Written by step 11 until 29.6c: its checks and what it said of its SQL
# files, which the run's database gives now; removed below like the files
# above, and so is one a run cut short left half written. Its `!!` as
# data, step11.$PAIR.warnings.jsonl until 29.6d, in the run's
# database now, goes with the steps' warnings files an earlier version
# left (since 29.6d audit.sh names none).
OLD_STEP11_DATA="$OUT_DIR/step11.$PAIR.data.json"
# Written by audit.sh until 29.8: step 11's report, its summary and its
# lines beside step 2's rules, kept to be printed again, which are drawn
# from the run's database now; removed below like the files above, and so
# are the logs of steps 0 to 2 (step[0-9]*.$PAIR.log).
OLD_ORDER_LOG="$OUT_DIR/measured_order.$PAIR.log"
OLD_ORDER_SUMMARY="$OUT_DIR/measured_order_summary.$PAIR.txt"
OLD_CROSS="$OUT_DIR/measured_order_rules.$PAIR.txt"
OLD_CROSS_LOG="$OUT_DIR/measured_order_rules.$PAIR.log"
STEP2_LIST="$OUT_DIR/step2_changed_collate.$PAIR.txt"
STEP2_REMOVED="$OUT_DIR/step2_removed_locales.$PAIR.txt"
# Written by step 2 until step 12.4: what the character set check listed,
# which step 2's list holds. Nothing reads it; removed below, so that a
# list an earlier version left there is never taken for this run's.
OLD_STEP2_KEYED="$OUT_DIR/step2_keyed_locales.$PAIR.txt"
# Written by step 3 until step 9.2 merged it into step 2. Only removed
# below, so that a list an earlier version left there is never read.
OLD_STEP3_LIST="$OUT_DIR/step3_affected_locales.txt"
# Written by step 4 until step 9.3 deleted it, under names that carry no
# pair. Only removed below, so that a list an earlier version left there
# is never taken for this run's.
OLD_STEP4_LIST="$OUT_DIR/step4_exposed_locales.txt"
OLD_STEP4_BYTE_ORDER="$OUT_DIR/step4_byte_order_locales.txt"
# Written by step 1 until step 9.5 made it 'What was compared', under a name
# that carries no pair. Nothing reads it; removed below, so that a list an
# earlier version left there is never taken for this run's.
OLD_STEP1_LIST="$OUT_DIR/changed_locales.txt"
# Every string of the changed rules, by file, which step 2 writes.
STEP2_CHARACTERS="$OUT_DIR/step2_rules_characters.$PAIR.tsv"
# The data file an earlier version wrote beside the page: never this run's.
REPORT_DATA="$OUT_DIR/report.$PAIR.json"
# The summary page (scripts/report_html.py), written at the end from the run's
# database: one left by an earlier run is never this run's.
REPORT_HTML="$OUT_DIR/report.$PAIR.html"
# Every character, other string and pair step 11 found, and every sequence
# a changed sort table names; its report and summary name it.
ORDER_CHARACTERS="$OUT_DIR/measured_order_characters.$PAIR.tsv"

# What the run reads of the node files, laid out above (locale_order.py
# --unpack checks each one whole): the measurement always, which step 11
# compares; the sources and the charmaps when the file holds them, which the
# sides and step 2 read from it (glibc_locale_data.machine_folders; a file
# without the sources was decided above, and NODE_NOTE says why).
#
# The charmaps also go to step 11, which checks the strings it measured
# against them and names, by the old machine's, the strings of a locale not
# in UTF-8; a file without them says why, and step 11 prints that reason
# under its NOT checked.
ORDER_CM=()
# From here the run removes and writes in $OUT_DIR under the pair's name
# (on_exit, above), and a SIGTERM or a SIGHUP ends it at once again once the
# run's database is there (below), unless it is ending already.
UNTOUCHED_OUT=""
# The run's database (scripts/run_store.py): what only this script knows of
# the run, each build's commit and what 'What was compared' says but each
# machine's measurement, which
# the sides write, step 11's verdicts, its groups of what changed, its
# checks, what its SQL files test, the encoding of its output, its
# `!!`, the locales measured in part or not compared by their sort tables and
# each machine's glibc version, build and the sha256 of its measurement, which
# step 11 writes, and from which its report, its summary, its characters file
# and its SQL files are printed, and step 2's
# aliases, rules, names not traced, character set check and
# `!!`, which step 2 writes and prints from; the sides, the steps and this
# script's summary read it, and at the end so does the summary page
# (report_html.py, through report_data.py). Made above (RUN_TMP), where step
# 0 and latest-elN have written what they read and
# resolved; its run is written and it is moved here, at the first write
# under the pair's name. Never one an earlier run left, nor its journal;
# the one a run of these sides left when it stopped before this
# (STOPPED_DB) goes too. How the run ended is written into it by the last
# line of this script or by on_exit.
# The sides write the order check's words into it last, read back below;
# before them, each side's class and every `!!` of step 1.
RUN_DB="$OUT_DIR/run.$PAIR.sqlite"
mkdir -p "$OUT_DIR"
# The files the steps write in $OUT_DIR beside the run's database, with step
# 11's SQL files (ORDER_SQL): each under its name and .partial until it is
# whole. on_exit removes the .partial of a run cut short; what a run it did
# not see end left, the next run of the pair removes, below.
WRITING=("$STEP2_LIST" "$STEP2_REMOVED" "$STEP2_CHARACTERS" \
         "$ORDER_CHARACTERS" "$REPORT_HTML")
# One SQL file per database encoding, $ORDER_SQL.<ENCODING>.sql, with the
# tests step 11 wrote; its report names each one and how to read the
# two servers' outputs.
ORDER_SQL="$OUT_DIR/measured_order_confirm.$PAIR"
# What an earlier run of the pair left goes before this run's database is
# there, the earlier run's own first: a run cut short never leaves $RUN_DB
# beside a page or a list of another run (29.37), nor the earlier run's,
# which says that it ended, without its files.
#
# The lists the summary names must be this run's, because who reads it opens
# them. A name that carries no pair (step 4's, until step 9.3) let a leftover
# from a different pair be summarised as if it were this pair's answer.
# Targeted removal only: $OUT_DIR is user-supplied and is not ours to wipe.
#
# The step logs an earlier version left (steps 0 to 10; none is written since
# 29.8) go too, so that none is taken for this run's.
rm -f "$RUN_DB" "$RUN_DB-journal" "$STOPPED_DB" "$STOPPED_DB-journal" \
      "${WRITING[@]}" "${WRITING[@]/%/.partial}" \
      "$OLD_STEP2_NOT_COMPARED" "$OLD_STEP2_KEYED" "$OLD_STEP3_LIST" \
      "$OLD_STEP4_LIST" "$OLD_STEP4_BYTE_ORDER" "$OLD_STEP1_LIST" \
      "$OLD_SIDES_FILE" "$OLD_MACHINES_FILE" "$OLD_RULES_FILE" \
      "$OLD_STEP2_RULES" "$OLD_STEP2_CHARACTER_SETS" \
      "$OLD_STEP2_TRANSLITERATION" \
      "$OLD_STEP0_NOTE" "$OLD_COMPARED_FILE" "$OLD_LATEST_NOTE" \
      "$OLD_VERDICTS" "$OLD_STEP11_DATA" "$OLD_STEP11_DATA.partial" \
      "$OLD_ORDER_LOG" "$OLD_ORDER_SUMMARY" "$OLD_CROSS" "$OLD_CROSS_LOG" \
      "$REPORT_DATA" "$REPORT_DATA.partial" \
      "$OUT_DIR"/step[0-9]*."$PAIR".log \
      "$OUT_DIR"/step[0-9]*."$PAIR".warnings.jsonl
# The folders each machine's file was laid out in, left there until 29.10b
# by a run given the two files: never this run's, which uses NODE_TMP.
rm -rf "$OUT_DIR/node_file.$PAIR.old" "$OUT_DIR/node_file.$PAIR.new"
# This pair's SQL files, by the rule step 11 writes them with: not
# "$ORDER_SQL".*.sql, which also took those of another pair of the same old
# side whose new side is this one's with ".N" after it, as builds are named
# (16.109).
python3 "$SCRIPTS/locale_order.py" --remove-sql "$ORDER_SQL"
python3 "$SCRIPTS/run_store.py" place --db="$RUN_TMP/run.sqlite" \
  --to="$RUN_DB" --old="$OLD" --new="$NEW" --out-dir="$OUT_DIR" \
  ${OLD_NODE:+"--old-node=$OLD_NODE" "--new-node=$NEW_NODE"} \
  ${LATEST_ASKED:+"--old-asked=$ASKED_OLD" "--new-asked=$ASKED_NEW"}
rmdir "$RUN_TMP"
RUN_TMP=""
trap - TERM HUP
# For the steps (glibc_locale_data.RUN_DB_ENV): the sides record each
# build's commit there, which the steps after them read back, what they
# print under 'What was compared' (its `!!` included, drawn from what
# it holds) but each machine's measurement, and last the order check's words,
# which this script reads back below; step 2 its aliases, its rules, the
# names on each machine it could not trace, its character set check and
# its `!!`, which it prints and draws its list from there; step 11 each
# machine's glibc version, build and the sha256 of its measurement, each
# locale's verdict, its groups of what changed, its checks, what its SQL files
# test, the encoding of its output, its `!!` and the locales measured in part
# or not compared by their sort tables, from which its report, its summary, its
# characters file and its SQL files are printed.
export PG_GLIBC_AUDIT_RUN_DB="$RUN_DB"
# For the steps too, and for the sides and the summary page, which hold each
# measurement to its sha256: the folder each machine's file is laid out in,
# old/ and new/ (run_store.MACHINES_ENV); empty without the two files.
export PG_GLIBC_AUDIT_MACHINES="$NODE_TMP"
if [ -n "$OLD_NODE" ]; then
  for side in old new; do
    if [ "$side" = old ]; then file=$OLD_NODE; else file=$NEW_NODE; fi
    dir="$NODE_TMP/$side"
    if [ ! -d "$dir/locales" ] && [ ! -s "$dir/sources-not-included" ]; then
      # Unreachable as --unpack stands: it lays out one of the two or fails.
      echo "error: the $side node's file laid out neither its locale sources" >&2
      echo "       nor why they are missing. Not continuing." >&2
      stop 2
    fi
    if [ -d "$dir/charmaps" ]; then
      ORDER_CM+=("--$side-charmaps" "$dir/charmaps")
    elif [ -s "$dir/charmaps-not-included" ]; then
      cmreason=$(cat "$dir/charmaps-not-included")
      if [ -z "$cmreason" ]; then
        # Unreachable as --unpack stands: it refuses a reason with nothing
        # printable. An empty one here would drop the side's summary line.
        cmreason="the file gives no reason that can be printed"
      fi
      ORDER_CM+=("--$side-no-charmaps" "$file holds no charmaps, because $cmreason")
    else
      # Unreachable as --unpack stands: it lays out one of the two or fails.
      echo "error: the $side node's file laid out neither its charmaps nor" >&2
      echo "       why they are missing. Not continuing." >&2
      stop 2
    fi
    if [ "$side" = old ]; then
      OLD_ORDER="$dir/locale_order.out"
    else
      NEW_ORDER="$dir/locale_order.out"
    fi
  done
fi

# Step 11 is worked out before the sides are read, so that a measurement the
# comparison refuses -- measured by another copy of locale_order.py over other
# strings, say; --unpack has already refused one cut short or damaged --
# stops the run here instead of after them and step 2. What it found goes
# into the run's database, from which its report and its summary are drawn
# once step 2 has run, below (locale_order.print_stored). What it prints
# here is dropped, but for why it refused, if it does, which goes where
# every error goes (SAID, above). It is not run in a $(...), nor with the
# real error output (fd 3) open: either would leave whoever reads this run
# through a pipe waiting for step 11 to end when this script alone is
# killed.
if [ -n "$OLD_ORDER" ]; then
  python3 "$SCRIPTS/locale_order.py" --compare "$OLD_ORDER" "$NEW_ORDER" \
       --tags "$OLD_TAG" "$NEW_TAG" --files "$OLD_NODE" "$NEW_NODE" \
       --characters-to "$ORDER_CHARACTERS" --sql-to "$ORDER_SQL" \
       ${ORDER_CM[@]+"${ORDER_CM[@]}"} \
       > /dev/null 3>&- || not_cut $?
  if [ "$FAILED" != 0 ]; then
    # What is wrong in a measurement is said above of the file it was given
    # in (--files).
    echo "error: step 11 could not compare the measurements in $OLD_NODE" >&2
    echo "       and $NEW_NODE (above). Not continuing." >&2
    stop 2
  fi
  # Said by on_exit if the run stops before the report is printed below.
  ORDER_UNPRINTED=1
fi

banner() {
  echo
  echo "================================================================"
  echo "== $1"
  echo "================================================================"
}

# A step's ordinary output, through a pipe, so that no step writes to a
# terminal; its errors go to SAID (on_exit, above). `set -o pipefail` is
# what makes the status the step's own rather than cat's.
# Steps 1 and 2 write their `!!` into the run's database
# (glibc_locale_data.step1_warn, filter_lc_collate_changes.step2_warn);
# step 11, which does not run through run_step, writes there what its
# own are drawn from (locale_order.verdicts_stored).
run_step() {
  "$@" | cat
}

# What was compared: each side, where it was read from, where PostgreSQL
# warns about a collation's version between them, and what no step reads
# (glibc_locale_data.compared_sides), with each machine's file named
# as it was given. What it says of the tags, the machines, the rebuilt
# builds and the glibc versions, and each of its `!!`, is printed from the
# run's database, which report_data.py reads too
# (glibc_locale_data.compared_record, step1_items). The warnings block
# below repeats each `!!` (CODE_NOT_COMPARED is the one line that covers
# ko_KR without the machines' files), after step 0's, whose note is "the
# first warning below".
# Never captured in a variable: what it prints comes out as it goes, and
# a refusal (a reversed pair, a tag git does not hold) ends the run through
# pipefail, its message printed by on_exit.
compared() {
  if [ -n "$OLD_NODE" ]; then
    echo "Machines' files, as given:"
    echo "  old  $OLD_NODE"
    echo "  new  $NEW_NODE"
  fi
  python3 "$SCRIPTS/glibc_locale_data.py" sides "$OLD" "$NEW"
}
banner "WHAT WAS COMPARED"
run_step compared

# Which pair this actually is, as the sides asked git -- they are what
# clone the repository, verify both refs and record each build's commit,
# so nothing before them can ask git anything -- and wrote last into the
# run's database (glibc_locale_data.write_order_words): read back here,
# which this script never asks again; step 2 asks it again for itself.
# The words:
#
#   reversed -- never: the sides refuse the pair, exit 2, and this script
#               stops with them, so that no finding is printed for a pair
#               that is about to be rejected.
#   same     -- one commit, however each side is spelt (the second word is
#               then `commit`). This used to be
#               `[ "$OLD" = "$NEW" ]`, a comparison of TEXT, so
#               `./audit.sh glibc-2.39 ef321e23...` -- the sha this run's own
#               provenance line prints -- skipped the notice entirely and
#               summarised "no locale's LC_COLLATE changed".
#
# The second word says whether the pair compares anything at all: `commit`
# (one commit), `tree` (two commits of one source tree, in whatever order;
# the clone holds such pairs, not only fabricated ones) or `none`. Then
# three more, read below: what each side is (tag, commit or build) and the
# word a sentence about both uses (tags, builds or sides), drawn from the
# two (class_word), apart from NOUN, the route, which keeps a commit on the
# tags route (TAG_SIDE, Removed).
ORDER_WORDS=$(python3 "$SCRIPTS/glibc_locale_data.py" order-words "$RUN_DB")
read -r ORDER NOTHING OLD_CLASS NEW_CLASS WORD EXTRA <<EOF
$ORDER_WORDS
EOF

# A minor-version upgrade inside one RHEL major is two builds of the SAME
# upstream release, so the steps that compare the two tags have nothing to
# compare. Step 2 reports that nothing was compared. That is not a clean result, and C.UTF-8 is the proof:
# its order changed between RHEL 8.1 and 8.2, both of them upstream glibc 2.28.
# The summary says so from this word as the run's database holds it
# (filter_lc_collate_changes.summary_lines); here it is only held to its
# three values.
case $NOTHING in
  commit|tree|none) ;;
  *)
    echo "error: the order check answered '$ORDER_WORDS', whose second word is none" >&2
    echo "       of commit, tree or none. Not continuing." >&2
    stop 1
    ;;
esac
case $ORDER in
  # The `!!` block for this case comes from the order check that every step
  # taking the pair runs: the sides and step 2 each print it and write it into
  # the run's database, which the warnings block at the bottom repeats it from,
  # once. It used to be echoed here, and then only the wrapper said it: a
  # hand-run step printed its clean sentence over a comparison that had not
  # happened.
  same|forward) ;;
  # The steps printed their own `!!` block; the summary repeats it, because a
  # warning 400 lines up has not been delivered.
  undetermined) ;;
  # No state falls through to the quiet branch: an unrecognised word means the
  # check did not answer, and "the pair is in order" is the assumption that
  # runs the whole audit against the wrong tag.
  *)
    echo "error: the order check answered '$ORDER', which is none of the" >&2
    echo "       states this script handles (same, forward, undetermined;" >&2
    echo "       a reversed pair never gets here, the sides refuse it)." >&2
    echo "       Not continuing." >&2
    stop 1
    ;;
esac
# Each side's class, then the pair's word: one of the nine pairs
# pair_word can answer, and nothing after them.
case "$OLD_CLASS $NEW_CLASS $WORD/$EXTRA" in
  "tag tag tags/"|"build build builds/") ;;
  "tag build sides/"|"build tag sides/"|"commit build sides/") ;;
  "build commit sides/"|"tag commit sides/"|"commit tag sides/") ;;
  "commit commit sides/") ;;
  *)
    echo "error: the order check answered '$ORDER_WORDS', whose last three words" >&2
    echo "       are not each side's class (tag, commit, build) and the pair's" >&2
    echo "       word (tags, builds, sides). Not continuing." >&2
    stop 1
    ;;
esac

banner "STEP 2  Which locales' sort rules changed"
run_step python3 "$SCRIPTS/filter_lc_collate_changes.py" \
  --repo "$SCRIPTS/glibc" "$OLD" "$NEW"
# Absent is not empty. Step 2 writes its list file on every route, so a
# missing file means step 2 did not get that far: an error to report.
#
# Unreachable today: under `set -e` a failing step 2 has already ended this
# script, and the suite cannot reach it -- so treat it as untested defence,
# not as a checked guarantee.
if [ ! -f "$STEP2_LIST" ]; then
  echo "error: step 2 did not write $STEP2_LIST." >&2
  echo "       Not continuing." >&2
  stop 1
fi

# Step 11's report, its summary, which the run's own summary prints, and step
# 2's rules beside its verdict, printed under both: drawn from the run's
# database, never worked out again (locale_order.print_stored, rules_beside),
# the first two from one reading, the summary handed over in this script's
# temporary file. All taken whole before any is printed: under set -e a
# refusal ends the run here, never step 11's answer alone as if the rules had
# been set beside it.
if [ -n "$OLD_ORDER" ]; then
  ORDER_REPORT=$(python3 "$SCRIPTS/locale_order.py" --report "$RUN_DB" \
    --summary-to "$RESOLVED")
  ORDER_BRIEF=$(cat "$RESOLVED")
  CROSS_LINES=$(python3 "$SCRIPTS/locale_order.py" --rules-beside "$RUN_DB")
fi

# Step 2's list is the summary's first block, drawn from the run's
# database by the function step 2 drew it with (glibc_locale_data.py
# step2-list, below), and printed, never passed on as an argument.

# Optional, and not part of the source audit: step 2 reads the clone and the
# builds, or each machine's own locale sources from its file, while step 11
# needs each machine's measurement. It runs only when you supply them. Every
# step keeps its number: in branch 9 step 1 became 'What was compared', and
# steps 3 to 10 were deleted.
if [ -n "$OLD_ORDER" ]; then
  banner "STEP 11  MEASURED ORDER  how each machine's own glibc sorts every locale"
  cat <<< "$ORDER_REPORT"
  ORDER_UNPRINTED=""
  echo
  cat <<< "$CROSS_LINES"
fi

# ---------------------------------------------------------------- summary ----

banner "AUDIT SUMMARY  $OLD -> $NEW"

echo
echo "-- Listed by step 2"
# Drawn from the run's database (filter_lc_collate_changes.summary_lines):
# the names compared, those step 2 could not compare apart, the count and
# the list file, what the names are; or none, nothing compared or nothing
# differs. Refused where step 2 did not get to the end of its list. Taken
# whole first and printed after, so that a run ended under it prints none
# of it, as the lines of a step that did not end. Assigned on its own:
# under set -e a refusal ends the run here.
LISTED_LINES=$(python3 "$SCRIPTS/glibc_locale_data.py" step2-list \
  "$RUN_DB" "$STEP2_LIST")
printf '%s\n' "$LISTED_LINES"
# With the two measurements the summary holds a second answer to the same
# question, and this one comes first: it says where the other is, so that the
# tags' list -- or their "none" -- is not read as the whole answer. The
# machines' files give two builds, or two tags when a file holds no locale
# sources or names a build that is not of RHEL 8, 9 or 10 (machine_sides).
if [ -n "$OLD_ORDER" ]; then
  if [ "$NOUN" = builds ]; then
    echo "     This list is from each machine's own locale sources. What each"
    echo "     machine's own glibc says is under '-- Measured order', below."
  else
    echo "     This list is from the $NOUN. What each machine's own glibc says"
    echo "     is under '-- Measured order', below."
  fi
fi

# What the upgrade removes. A locale that is gone is worse than one that sorts
# differently. Whatever is built on it has no collation at all on the new
# system. Step 2 says so in its own output, above, and a reader of the
# summary alone must not conclude that the upgrade removes nothing.
echo
echo "-- Removed: locale files the old side has and the new side does not"
# First, so it is never read as a footnote to a "none" below it. On RHEL8 ->
# RHEL9 the tags remove nothing and the upgrade removes en_US@ampm, a file
# only RHEL8 ships. A file the new distro drops is as invisible to the tags.
# A build's locale files are its distro's own, checked against the package
# that installs them (build_sources.check_locales); a machine's are its own
# locale sources as its file holds them, checked against no package
# (MACHINE_NOT_CHECKED): with two of either, what follows is what the
# upgrade removes. A tag on one side cannot say what that side's distro adds.
if [ "$NOUN" = builds ] && [ -n "$OLD_NODE" ]; then
  echo "     Each machine's locale files are its own locale sources as its file"
  echo "     holds them, checked against no package ('Not checked for these"
  echo "     machines', below)."
elif [ "$NOUN" = builds ]; then
  echo "     Each build's locale files are the ones its glibc-locale-source"
  echo "     package installs, checked one by one ('What was compared')."
elif [ "$NOUN" = sides ]; then
  if [ "$TAG_SIDE" = old ]; then
    text="$TAG_NAME is an upstream $OLD_CLASS, so what your old distro adds"
    text="$text to it is NOT CHECKED: a file only that distro ships, and"
    text="$text $NEW does not, is not listed. Name the old side as a build"
    text="$text to check it."
  else
    text="$TAG_NAME is an upstream $NEW_CLASS, so what your new distro adds"
    text="$text to it or drops is NOT CHECKED: a file listed below may still"
    text="$text ship there, and one it drops is not listed. Name the new side"
    text="$text as a build to check it."
  fi
  printf '%s\n' "$text" | fold -s -w 70 | sed 's/ *$//; s/^/     /'
else
  echo "     The $WORD cannot show what your distro adds or drops: NOT CHECKED."
  if [ -n "$OLD_NODE" ]; then
    # Both sides read their tags because of a machine's file
    # (machine_sides), whose reason the run printed first and the warnings
    # block repeats.
    echo "     A machine's file made both sides read their tags; why is the"
    echo "     first warning below."
  else
    echo "     Pass --old-node and --new-node, each machine's file, to check it."
  fi
fi
# Drawn from the run's database (filter_lc_collate_changes.removed_from_db):
# each file that is gone, the count and the list file, or none. Refused
# where step 2 did not get to the end of its rules, and taken whole first
# and printed after, both as the list above.
REMOVED_LINES=$(python3 "$SCRIPTS/glibc_locale_data.py" step2-removed \
  "$RUN_DB" "$STEP2_REMOVED")
printf '%s\n' "$REMOVED_LINES"

# What each machine's own glibc says, beside what the tags say. Below Removed,
# not above it: that section sits directly under step 2's list on purpose,
# and this block is long. Step 11 reads no locale source: over RHEL8 ->
# RHEL9 it names ko_KR.utf8, whose file is byte-identical in both tags, and
# eight Swedish locales in which no character moves. Absent is not empty:
# without the two files this says NOT RUN.
echo
if [ -n "$OLD_ORDER" ]; then
  echo "-- Measured order: each machine's own glibc"
  cat <<< "$ORDER_BRIEF"
  echo "     Full report: step 11 above."
  cat <<< "$CROSS_LINES"
else
  echo "-- Measured order: NOT RUN"
  echo "     Pass --old-node and --new-node, each machine's file written by"
  echo "     scripts/locale_order.py --extract. Without them nothing above"
  echo "     asked either machine's glibc how it sorts, and a locale whose files"
  echo "     did not change can still sort differently. Nor did anything compare"
  echo "     the decimals of money, check which C library PostgreSQL runs on"
  echo "     either machine, check that each machine accepts every locale and"
  echo "     converts its text, or compare what each machine's character rules"
  echo "     (LC_CTYPE) answer."
fi

# Repeated verbatim. A warning that scrolled past 400 lines ago has not been
# delivered, and these are the cases where a clean result means nothing.
#
# Drawn from the run's database, each block once, by the whole block
# (glibc_locale_data.warning_blocks): one at least, which step 1 gives on every
# run. Assigned on its own: a refusal ends the run here.
WARNINGS=$(python3 "$SCRIPTS/glibc_locale_data.py" warnings "$RUN_DB")

echo
echo "-- Warnings the clean results above do NOT cover"
# Whole block, not just the `!!` line. These warnings wrap onto indented
# continuation lines, and the first line alone stops before the part that
# says why the clean result does not cover the locale.
printf '%s\n' "$WARNINGS"
echo "(see docs/limitations.md)"

# The summary page, from the run's database (RUN_DB, above) and the files the
# steps wrote. Prints nothing when it is written; when it cannot be, says why
# on stderr and the run fails, so that a run never ends with no page and
# exit 0.
python3 "$SCRIPTS/report_html.py" "$RUN_DB"

echo
# The last line: the only one that says the run ended.
python3 "$SCRIPTS/run_store.py" ended --db="$RUN_DB" \
  --began="$BEGAN"
trap '' INT TERM HUP QUIT PIPE
ENDED=1
