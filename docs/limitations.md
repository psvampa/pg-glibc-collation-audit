# Known limitations

The blind spots. Each one is a way this tool can report a clean result while
something it cannot see has changed.

1. [`C.UTF-8` is invisible to a tag diff](#cutf-8-is-invisible-to-a-tag-diff)
2. [Upstream tags are not your distro's glibc](#upstream-tags-are-not-your-distros-glibc)
3. [Below glibc 2.24 the method rests on one measured pair](#below-glibc-224-the-method-rests-on-one-measured-pair)
4. [No step compares localedef's or strcoll's code](#no-step-compares-localedefs-or-strcolls-code)
5. [What step 11 does not see](#what-step-11-does-not-see)
6. [`LC_CTYPE` is compared by step 11 alone](#lc_ctype-is-compared-by-step-11-alone)
7. [A locale you compiled yourself is read as glibc's](#a-locale-you-compiled-yourself-is-read-as-glibcs)

## `C.UTF-8` is invisible to a tag diff

Its source file exists upstream only from glibc 2.35, and RHEL8 and RHEL9 ship
one anyway. Over RHEL8 to RHEL9 the file is therefore on both your machines and
in neither tag. Over RHEL9 to RHEL10 the new tag holds upstream's copy and the
old tag still has none. Either way step 2, reading the tags, cannot see what
your old machine runs, and says so with a `!!`.

It is worth knowing about because it is usually the default. Almost anywhere
`initdb` runs in a container the database collation is `C.UTF-8`, so every
text column without an explicit `COLLATE` sits on it. Its order did change
between RHEL8 and RHEL9.

PostgreSQL does not cover the gap either. It records no collation version for
any name beginning with `C.`, so no version mismatch can fire for this locale
and no warning will reach you.

Naming the two builds instead of the tags (command 1.a) compares their own
`C.UTF-8` files (step 2). Its order needs your machines: give `audit.sh`
one file from each machine, as in command 1.b, and step 11 measures how each
machine sorts it. [`sql/c_utf8_probe.sql`](../sql/c_utf8_probe.sql) measures
the order inside PostgreSQL, on the builds you actually run. What the file
comparison and the probe found is in [results.md](results.md).

## Upstream tags are not your distro's glibc

Your machines do not run upstream glibc. RHEL8 ships `glibc-2.28` carrying
hundreds of backported patches, and a collation change among them is invisible
to a comparison of the two upstream tags.

Given a build's name instead of a tag (command 1.a), `audit.sh` reads that
build's own `localedata/` and `locale/`, its patches applied. What it does
not read of a build, every such run prints under "Not checked for these
builds".

Give `audit.sh` one file from each machine and it reads each machine's own
locale sources and charmaps, which the file holds, as that build's, unless
a file holds none, which the run says; what it does not read of a machine,
the run prints under "Not checked for these machines". No file comparison
reaches a
backported change to glibc's *code*, between two tags or two builds
([below](#no-step-compares-localedefs-or-strcolls-code)).

Step 11 reaches it, because it measures the glibc actually installed, patches
and all. For
[what step 11 does not see](#what-step-11-does-not-see), and
for the order inside PostgreSQL, do not skip
[confirming on the real machines](confirming-on-a-real-system.md).

## Below glibc 2.24 the method rests on one measured pair

Exactly one pair older than glibc 2.24 has been run end to end, and there is
no version guard. One pair is not every pair.

If both your versions are that old, read the result as thinner evidence than
the two RHEL pairs carry, and confirm it on the machines.

## No step compares localedef's or strcoll's code

Step 2 compares the rules `localedef` reads, every `copy` followed. What
`localedef` compiles them into, and how `strcoll` walks the result, is code,
and no step compares it: not between two tags, not between two builds, and
not a build's own patches to it. Every run says so under *What was
compared*, and in the same warning that no route looks for a function of a
user or of an extension that calls glibc's locale functions itself.

localedef's and strcoll's code can change an order with every locale file
the same. Bug 22668, fixed in glibc 2.34, changed how `localedef` expands an
ellipsis range, and `ko_KR` sorts differently between RHEL8 and RHEL9 with
its file unchanged in both tags. Step 2 finds its rules the same, and without
the machines' files nothing in the run names it.

Step 11, in command 1.b, measures every locale it can on both machines, which
is what that code does, and
[confirming on the machines](confirming-on-a-real-system.md) measures inside
PostgreSQL.

## What step 11 does not see

Step 11 asks each machine's glibc where every character a locale can hold
sorts, and how each two neighbours in that order are told apart. With the
characters it measures every lone byte, and every other sequence of bytes
that glibc's character set for the locale or PostgreSQL reads as one
character, so text stored through `COPY ... ENCODING 'SQL_ASCII'`, or in a
SQL_ASCII database, is in the order too, one string at a time. Given each
machine's measurement, it also compares each locale's compiled sort table, the
part of the locale glibc reads when PostgreSQL sorts. A locale
whose table is the same on both machines sorts the same for any text, longer
strings and contractions included, and one whose table differs is reported
as changed. It does not see:

- whether the two machines compare strings with the same glibc code. The
  same table proves the same order only if they do, and the run says so
  beside its result. Where step 11 finds a change in a locale whose table is
  the same on both machines, or keeps every order, or whose compared parts
  are the same bytes, the code differs, and where it finds one in a locale
  whose table could not be compared, whether it differs is not known.
  Either way the run says so and takes no locale as unchanged by its table
  alone;
- in a locale whose table it could not compare, what one character at a
  time cannot show: a rule that shows only in strings of several letters,
  such as a contraction (`ch` sorted as one letter), an expansion (`ß`
  sorted like `ss`) or accents compared from the end of the word backwards;
  a change in how a character is told apart from its neighbour where glibc
  ignores that character at some level; and how two neighbours are told
  apart at a level where no pair could be found to measure it. A table is
  not compared when a file comes from an earlier version, when it could not
  be read or did not pass its check, or when the two machines store numbers
  in a different byte order.
  The run names those locales, and an unchanged one as unchanged only as far
  as measured;
- a locale whose encoding PostgreSQL does not know, in a database of
  another encoding, which CREATE DATABASE and CREATE COLLATION allow with
  only a WARNING ("could not determine encoding for locale"). On the RHEL 8,
  9 and 10 machines this
  project measured, these are ten: `th_TH`, `th_TH.tis620` and `thai`
  (TIS-620), `ka_GE` and `ka_GE.georgianps` (GEORGIAN-PS), `kk_KZ` and
  `kk_KZ.pt154` (PT154), `tg_TJ` and `tg_TJ.koi8t` (KOI8-T), and
  `hy_AM.armscii8` (ARMSCII-8). Step 11 measures their order over every
  byte, as for any locale of one byte per character, and reports one whose
  order changed as changed. In a database of another encoding, a UTF8 one
  say, PostgreSQL hands the locale that database's bytes, not the ones
  measured. Where the locale's sort table is the same on both machines,
  glibc orders those bytes alike on both. Otherwise the run does not
  identify which strings sort differently there, and a locale it reports
  unchanged is not shown to sort the same there.
  Command 3 does not confirm that order either. PostgreSQL imports no
  collation for these locales, and in a UTF8 database the collation named
  `th_TH` is `th_TH.utf8`, another locale. The run names each such locale,
  with what it measured of how its bytes convert;
- a sequence of bytes that no character set of glibc 2.28, 2.34 or 2.39
  gives a character, such as one a later glibc or a distro's patch adds. The
  sequences those three releases give a character, and that are not UTF-8,
  that PostgreSQL does not accept in EUC-TW, or that Python does not read in
  another encoding of more than one byte, are measured from a list made from
  them, and a locale of an encoding of more than one byte the list does not
  cover is named as not measured. Given each machine's file from `--extract`,
  the run compares the list with the machine's own character sets, and names
  a locale whose character set gives a character to a sequence the list
  lacks as measured in part; without that file it says it did not check. A
  locale its sort table decides needs no such check;
- a locale that is not installed, because it measures what `locale -a` lists
  and nothing else.

The template of command 3 sorts strings you choose inside PostgreSQL, and
reaches a rule that shows only in strings of several letters when the
strings contain it.

Not tried yet, so a failure there would be new: Python 3.14 on a real
machine, where only a simulation was run, a machine on cgroup v1, and ARM.

## `LC_CTYPE` is compared by step 11 alone

The other sections are ways a sort-order change can be missed. This one is
a whole category only one step compares.

`LC_COLLATE` decides sort order. `LC_CTYPE` decides `upper()`, `lower()`,
`initcap()`, character classification and pattern matching, and under the
`libc` provider PostgreSQL takes it from glibc too. A functional index on
`lower(email)`, a unique index on `lower(username)` or a `CHECK` constraint
calling `upper()` breaks on a glibc upgrade for the same reason a `COLLATE`
index does. The function's output moves under an index built from the old
output.

PostgreSQL warns less here than it does for collation, not more. There is no
ctype version to compare, so a ctype change leaves no trail at all and there
is no mismatch for anything to detect.

Step 11, given both machines' files, compares what glibc's character rules
answer and names the characters and bytes whose rules change. It says where it
could not look.
Nothing else here compares the character rules, neither a run without the two
files nor step 2, which reads the transliterations of `LC_CTYPE` only for the
collating elements they build, which are sort order. No verdict
this project publishes says anything about them in either direction, including
"unchanged".
A 🟢 on the results table is a statement about sort order and nothing else. If
a `lower()`-based index matters to you, run step 11 with both machines' files,
and confirm it the way this project confirms collation — on both machines,
naming the builds.

The remaining categories (`LC_NUMERIC`, `LC_TIME`, `LC_MONETARY`,
`LC_MESSAGES`) are out of scope. They move `to_char()` output and
message text rather than index order. The one exception is the number of
decimals of the `money` type, from `LC_MONETARY`, which changes what a stored
value means: step 11 compares it on both machines.

## A locale you compiled yourself is read as glibc's

The name of a locale is traced to the file it is built from as glibc's
own build does: the name without the part from the dot up to any @.
A locale compiled with `localedef -i` from a file of your own, under a name
that reads as one of glibc's files (`sv_SE.custom`, say, which reads as
`sv_SE`), is taken for that file: step 2's list, and the rules set beside
step 11's verdict, speak of glibc's file, not of the one you compiled. A
compiled locale does not record which file it was compiled from. Step 11's
verdict, and command 3, sort with the locale as you compiled it.

Step 11 reads up to four levels of a locale's sort table: no locale on the
RHEL 8, 9 and 10 machines this project measured has more. Where it reads a
table with more, such as one compiled from a file of your own, it names the
locale as not measured, with that reason.

---

[Documentation index](README.md) · [Scope](scope.md) ·
[Confirming on a real system](confirming-on-a-real-system.md) ·
[Glossary](glossary.md)
