# Results

## The answer

The results speak of two parts of a locale: `LC_COLLATE`, the sort order, and
`LC_CTYPE`, the character rules (whether a character is a letter or
punctuation, and what its upper and lower case are). Each has its own table.

### Sort order (`LC_COLLATE`)

| Locale | RHEL8 → RHEL9<br>glibc 2.28 → 2.34 | RHEL9 → RHEL10<br>glibc 2.34 → 2.39 | Caught by |
|---|---|---|---|
| `sv_SE`, `sv_FI`, `sv_FI@euro` | 🔴 **Changed** | 🟢 No difference | step 2 — `sv_FI` only via `copy`; the second pair is cleared by step 11's measurement |
| `or_IN` | 🔴 **Changed** | 🟢 No difference | step 2; the second pair is cleared by step 11's measurement |
| `ko_KR` | 🔴 **Changed** | 🟢 No difference | **step 11** measures it — its `LC_COLLATE` is unchanged in *both* pairs, and what changed is `localedef`'s code, which no step compares; the second pair is cleared by measurement |
| `C.UTF-8` | 🔴 **Changed** | 🟢 No difference | between two tags nothing compares it <sup>†</sup>; between the two builds of the first pair step 2 lists it from their rules, and step 11 or `sql/c_utf8_probe.sql` settles the order |
| `th_TH` | 🟢 No difference | 🔴 **Changed** | step 2; the first pair is cleared by step 11's measurement |
| `ber_DZ`, `kab_DZ` | 🟢 No difference | 🟢 No difference | step 2 finds the same rules in both pairs, though over the second their files changed by a role swap; step 11's measurement finds both unchanged |
| CJK range U+4E00–U+9FA5 in `iso14651_t1`,<br>the base table a locale inherits unless it<br>defines its own order | 🟢 No difference | 🟢 No difference | an ellipsis range: step 2 finds the same rules, which cannot clear it; cleared by measurement |
| `zh_CN`, `cmn_TW`, `iso14651_t1_pinyin`,<br>`cns11643_stroke` | 🟢 No difference | 🟢 No difference | they copy `iso14651_t1_common`'s ranges; cleared by measurement |
| everything else — `en_US`, `de_DE`,<br>`fr_FR`, … | 🟢 No difference | 🟢 No difference | step 2 finds the same rules, which cannot clear them alone; step 11's measurement clears both |

<sup>†</sup> `C.UTF-8`'s source file is in neither tag for the first pair, so
both verdicts come from the machines themselves
([below](#cutf-8--from-the-nodes-own-files-because-no-tag-has-them)).

`C.UTF-8`'s order also changed *within* RHEL8, in `glibc-2.28-93.el8`
(RHEL 8.2). Staying on one RHEL major is not a control for this locale. The
evidence is [below](#cutf-8--from-the-nodes-own-files-because-no-tag-has-them).

### Character rules (`LC_CTYPE`)

| | RHEL8 → RHEL9<br>glibc 2.28 → 2.34 | RHEL9 → RHEL10<br>glibc 2.34 → 2.39 |
|---|---|---|
| Unicode version glibc takes them from | 11.0 → 13.0 | 13.0 → 15.1 |
| Characters Unicode added, which the older glibc does not know | 6,485 | 5,954 |
| Characters that already existed and change their rules | 40 (`ʂ` gains the capital `Ʂ`, …) | 7 (`ꭩ` becomes a lower-case letter, …) |
| Locales | every UTF-8 locale on both machines, the same change | every UTF-8 locale on both machines, the same change |
| A database of a one-byte encoding (`LATIN1`, `KOI8-R`, …) | no change | no change |

Every UTF-8 locale on both machines gets the change, `es_ES.utf8` as much as
`zh_CN.utf8`, because every UTF-8 locale takes its character rules from
Unicode. It changes a result only where a text holds one of these characters.
Most are rare Chinese, Japanese and Korean ideographs, scripts of ancient or
minority languages, and new emoji. An ordinary Spanish or English text uses
none of them, though it may hold the emoji. Unicode never removes a character,
and step 11's report lists each one that already existed.

To see the added characters yourself, Unicode lists what each version added,
with charts that draw every new character:
[12.0](https://www.unicode.org/versions/Unicode12.0.0/),
[12.1](https://www.unicode.org/versions/Unicode12.1.0/) and
[13.0](https://www.unicode.org/versions/Unicode13.0.0/) between RHEL 8 and 9;
[14.0](https://www.unicode.org/versions/Unicode14.0.0/),
[15.0](https://www.unicode.org/versions/Unicode15.0.0/) and
[15.1](https://www.unicode.org/versions/Unicode15.1.0/) between RHEL 9 and 10.
Its emoji pages draw the new emoji of each version:
[12.0](https://unicode.org/emoji/charts-12.0/emoji-released.html),
[13.0](https://unicode.org/emoji/charts-13.0/emoji-released.html),
[14.0](https://unicode.org/emoji/charts-14.0/emoji-released.html) and
[15.0](https://unicode.org/emoji/charts-15.0/emoji-released.html); 12.1 and 15.1
added no new emoji character.

The same two tables are in [the README](../README.md#results-for-the-two-rhel-pairs).
The sections below are the evidence behind each row of the first.

## How to read the verdicts

- 🔴 **Changed** — sort order moves.
- 🟢 **No difference** — measured, or shown by a targeted test or a
  mechanism argument, not to move.

## Worked example: RHEL8 to RHEL9 (glibc 2.28 to 2.34)

Full output and the PostgreSQL confirmation files for this pair:
[`examples/rhel8-to-rhel9-audit-output.txt`](../examples/rhel8-to-rhel9-audit-output.txt),
[the SQL step 11 writes, with both servers' outputs](../examples/README.md#command-3--the-sql-step-11-writes).

### `or_IN` and the Swedish locales — from the locale data

**`or_IN`, `sv_SE`, `sv_FI`, `sv_FI@euro`** change sort order between glibc
2.28 and 2.34. `sv_FI` comes in only via inheritance from `sv_SE` and is
never flagged by a plain file diff.

### `ko_KR` — from the code, not the data

**`ko_KR` also changes**, and its data file is byte-identical between the two
tags. The cause is a single commit,
[`82292c99b2`](https://sourceware.org/bugzilla/show_bug.cgi?id=22668)
("LC_COLLATE: Fix last character ellipsis handling", Bug 22668), which landed
in glibc 2.34 and changed how `localedef` expands the ellipsis ranges that
`ko_KR` depends on.

Two independent checks agree: `localedata/locales/ko_KR` is unchanged across
both `2.28..2.34` and `2.31..2.36`, and
[ardentperf's](https://github.com/ardentperf/glibc-unicode-sorting)
checksums show `ko` changing on Debian exactly between 2.31 and 2.36 —
bracketing 2.34. This is the case a data-only audit gets wrong.

#### The `ko_KR` mechanism, and its minimal test case

`ko_KR`'s `LC_COLLATE` is `<UAC00>` / `..` / `<UD7A3>` (the Hangul
syllables), immediately followed by the Hanja list starting at `<U4F3D>`.
Before the fix the cursor was left on `<UD7A2>` instead of `<UD7A3>` after
expanding the ellipsis, so the first Hanja was linked in *before* `<UD7A3>` —
leaving the last Hangul syllable dangling at the very end of the section:

```
$ printf '가\n힢\n힣\n伽\n佳\n' | LC_ALL=ko_KR.UTF-8 sort | tr '\n' ' '
glibc 2.28:  가 힢 伽 佳 힣      <- U+D7A3 dangling at the end
glibc 2.34:  가 힢 힣 伽 佳      <- U+D7A3 back in place
```

That is the whole difference: `힣` (U+D7A3) versus any Hanja. It is also why
a hand-picked sample of everyday Korean text shows nothing — U+D7A3 is the
last syllable of the Hangul block, and text essentially never reaches it.
How to turn a rule like this one into the three values the template tests
with is in
[confirming-on-a-real-system.md](confirming-on-a-real-system.md#choosing-the-three-values).

### The CJK range — cleared by measurement

`iso14651_t1`'s CJK range (U+4E00..U+9FA5) is an
ellipsis range, whose weights `localedef` computes. That code changed in this
pair (Bug 22668), so the same rules cannot clear the locales that copy it
either.

Empirically they are fine. The range boundary (`一 龤 龥 龦`) sorts identically
under `en_US` and `zh_TW` on glibc 2.28 and 2.34.

Step 11 swept every character of `zh_TW.utf8`, `zh_HK.utf8` and
`zh_SG.utf8` on the three test machines and found their order unchanged in
either pair. It measures `zh_TW.euctw`'s order too, by its bytes, and finds it
unchanged as well.

ardentperf reports a `glibc` engine and an `icu` engine, and only the first
bears on a `libc` collation. Between RHEL8 and RHEL9 every locale changes
under ICU — a full CLDR jump — while of the locales they test, only `ko` and
`C.UTF-8` change under glibc. A `zh` change read off those tables is an ICU
result and carries no `REINDEX` implication here. Their set is a fixed list
and holds no `sv` or `or_IN`, so it says nothing either way about two of the
locales this tool finds for that pair.

### `C.UTF-8` — from the nodes' own files, because no tag has them

`localedata/locales/C` exists upstream only from glibc 2.35, so for a
`2.28..2.34` comparison it is in neither tag. RHEL8 and RHEL9 both ship one,
so it is on both **nodes** — and comparing the nodes to each other is what
settles it.

Measured, and re-measured unchanged, on `glibc-2.28-251.el8_10.40` and
`glibc-2.34-275.el9_8`, both PostgreSQL 18.6:

| | RHEL8 | RHEL9 |
|---|---|---|
| its `LC_COLLATE` | six **ellipsis ranges** — planes 0, 1, 2, 14, 15, 16, then `UNDEFINED` | the single keyword **`codepoint_collation`** |
| `C.utf8` equals byte order? | **no**, 40 of 41 probed code points in a different position | yes, 0 |
| database `datcollate` / `datcollversion` | `C.UTF-8` / NULL | `C.UTF-8` / NULL |

So it **changed**. RHEL8's file is Red Hat's own, not upstream's. Its ranges
give a code point a place only where the UTF-8 charmap it is built with gives
that code point's bytes, and every code point it cannot place sorts at the very
front. RHEL9 backported upstream's
`codepoint_collation`, which discards all collation information in favour of
`strcmp`. Step 11, which asks each node's glibc rather than reading the file,
measured the change too ([below](#what-step-11-measured)).

Two things make this row worth reading twice. The `datcollversion` was NULL on
both nodes — as it always is for a `C.*` name — so **nothing warned**, and the
databases' default collation was `C.UTF-8` on both, which is what an `initdb`
in a container gives you. And the [positive control](glossary.md) inverts here:
RHEL9's agreement with byte order is the *fix*, not the usual sign that a
locale was not applied.

**And it changed inside RHEL8 too.** `glibc-2.28-93.el8` (RHEL 8.2,
[RHSA-2020:1828](https://access.redhat.com/errata/RHSA-2020:1828), Red Hat bug
1361965) rewrote those ellipsis expressions so that the ones that had been
unused took effect.

Both sides of that upgrade are upstream glibc 2.28, so the tag pair is
`glibc-2.28..glibc-2.28`, between whose tags step 2 has nothing to
compare. **Staying on
one RHEL major is not a control for this locale.**

Full output:
[`examples/c-utf8-probe-rhel8-vs-rhel9.txt`](../examples/c-utf8-probe-rhel8-vs-rhel9.txt).

### Everything else

Every other locale step 11 measured (`en_US`, `de_DE`, `fr_FR`, ...) sorts the
same on both.
Step 2 finds their rules the same, which does not clear them by itself:
`localedef`'s code changed in this pair, and no step compares code. Real
`sort`/PostgreSQL tests on RHEL8 and RHEL9 nodes and step 11's measurement
clear them.

## Worked example: RHEL9 to RHEL10 (glibc 2.34 to 2.39)

`C.UTF-8`'s sort order does not change across this pair. Both nodes'
`/usr/share/i18n/locales/C` is byte-identical and declares
`codepoint_collation`, so there is no expansion logic left for a `localedef`
change to move, and the probe's order is identical on both nodes —
[`examples/c-utf8-probe-rhel9-vs-rhel10.txt`](../examples/c-utf8-probe-rhel9-vs-rhel10.txt).

Full output:
[`examples/rhel9-to-rhel10-audit-output.txt`](../examples/rhel9-to-rhel10-audit-output.txt).

### `ber_DZ`, `kab_DZ` and `th_TH` — from the locale data

**`th_TH`**, with its alias `thai`, is what step 2 lists.

The files of `ber_DZ` and `kab_DZ` changed, and step 2 compares their rules
and finds them the same: a [role swap](glossary.md) — the same collation
ruleset, relocated to the other file — not an actual rule change. Step 11
finds that both sort the same ([below](#what-step-11-measured)).

`th_TH` is a real rewrite, and it **does** move sort order.

The diff deletes the `collating-element` definitions that paired each of the
five Thai leading vowels (U+0E40–U+0E44) with a consonant, and replaces them
with `copy "iso14651_t1"` plus CLDR tailoring. A leading vowel is written
before its consonant but pronounced after, so each pair used to be one
collating element sorting at the consonant's position.

Two code points in the consonant range never had such an element: U+0E24 (ฤ)
and U+0E26 (ฦ), the vowel-like letters — and that asymmetry is where the order
moves:

```
glibc 2.34:  ก เก ไก ไก่ ฤ ฦ ฮ เฤ เฦ      <- เฤ/เฦ dangle after the last consonant
glibc 2.39:  ก เก ไก ไก่ ฤ เฤ ฦ เฦ ฮ      <- each sorts beside its own consonant
```

Confirmed by direct `strcoll`, not only `ORDER BY`, so it is not a tie-break
artifact: `เฤ` > `ฮ` at 2.34 and `เฤ` < `ฮ` at 2.39, and likewise for `เฦ`.
The SQL step 11 writes for this pair tests
`th_TH.utf8` in PostgreSQL, and each server answers like its machine
([examples/README.md, under Command 3](../examples/README.md#command-3--the-sql-step-11-writes)).

### `ko_KR` — cleared by measurement

Step 2 finds `ko_KR`'s rules the same here too, and no step compares
`localedef`'s code. What clears it is measurement.
Step 11 finds `ko_KR`'s order unchanged, and ardentperf's glibc checksum for
`ko` is the same on RHEL9 and RHEL10.

## What step 11 measured

Step 11 asks each machine's own glibc how it sorts every locale, rather than
reading source. Measured on the three test machines named under
[Tested on](#tested-on), with every language pack installed. The sort-order
measurements are kept whole in [`tests/locale_order/`](../tests/locale_order/),
and the suite checks against them which locales change.

**RHEL8 to RHEL9.** The locales that sort differently are the 🔴 rows of the
sort order table: `C.utf8`, `ko_KR.utf8`, `or_IN` and `or_IN.utf8`, and the
Swedish locales, in UTF-8 and in the legacy encodings. In `ko_KR.utf8` only
one character moved, 힣 (U+D7A3), the last Hangul syllable
([the mechanism above](#the-ko_kr-mechanism-and-its-minimal-test-case)).
Every other locale it measured sorts the same, `ber_DZ`, `kab_DZ`, `zh_CN.utf8`
and `en_US.utf8` among them. The comparison names those missing from the new
machine.

On those machines glibc also stops converting the text of the locales whose
encoding needs a converter from `glibc-gconv-extra`, the EUC ones and TIS-620
among them, on RHEL9, so in a database that converts that text `upper()`,
`lower()` and `ILIKE` stop with an error there. The RHEL9 machine has no
`glibc-gconv-extra`, which the RHEL8 one has, and without it glibc converts
only ASCII in those encodings. Even on RHEL8, which has it, most of those
converters leave some byte sequences such a database holds unconverted, and
the comparison counts them.
Measured on fresh Rocky Linux machines, installing `glibc-all-langpacks`
brings it in on 8 and not on 9 or 10.

**RHEL9 to RHEL10.** Only `th_TH` sorts differently, in TIS-620 (`th_TH`,
`th_TH.tis620`, `thai`) and in `th_TH.utf8`. Every other locale it measured
sorts the same, `ber_DZ`, `kab_DZ`, `C.utf8` and `ko_KR.utf8` among them. The
comparison names those missing from the new machine. The same locales that need `glibc-gconv-extra` stop `upper()`,
`lower()` and `ILIKE` with an error on both machines, for the same reason.

No published verdict moved. What step 11 does not see is in
[limitations.md](limitations.md#what-step-11-does-not-see).

## Tested on

| | RHEL8 | RHEL9 | RHEL10 |
|---|---|---|---|
| OS | Rocky Linux 8.9 | Rocky Linux 9.3 | Rocky Linux 10.1 |
| glibc | `glibc-2.28-251.el8_10.40` | `glibc-2.34-275.el9_8` | `glibc-2.39-128.el10_2` |
| PostgreSQL | 18.6 | 18.6 | 18.6 |

A build other than these can carry collation changes its distro backported,
which a comparison of the upstream tags does not see
([limitations.md](limitations.md#upstream-tags-are-not-your-distros-glibc)).

---

[Documentation index](README.md) ·
[Confirming on a real system](confirming-on-a-real-system.md) ·
[Known limitations](limitations.md) · [Glossary](glossary.md)
