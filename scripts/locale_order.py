#!/usr/bin/env python3
"""
Measure how every locale on THIS machine sorts, or compare what two machines
measured. --extract packs the measurement with the machine's locale sources and
charmaps, or the reason it could not, into the one file audit.sh reads
(--old-node, --new-node).

The other checks in this repository read locale SOURCES. A source is not the
order: localedef computes weights when it builds a locale, so a byte-identical
file can sort differently on the next glibc (ko_KR, RHEL8 -> RHEL9), and a file
that changed can sort exactly as before (ber_DZ and kab_DZ swapped roles,
RHEL9 -> RHEL10). This asks the machine's own glibc instead.

Two things are measured for each locale that `locale -a` lists:

  1. Where every short string sorts that a database of the locale's
     encoding can hold (stored_strings: in a UTF-8 locale the UTF-8 of every
     Unicode scalar value but NUL, the 128 lone bytes 80 to FF and the
     sequences glibc's charmap gives a character that are not UTF-8; in a
     locale of one byte per character, the 255 bytes). Each is put in the
     order glibc's strcoll gives its bytes, the call PostgreSQL makes under
     a libc collation.
     Python's own locale.strcoll compares wide characters instead, and does
     not order them the same (see libc()). Strings strcoll calls equal stay
     in byte order, which is PostgreSQL's tie-break, and the tie is
     recorded too.
  2. How each two neighbours in that order are told apart: as different
     letters, by an accent, or by case. It is measured with strcoll, putting
     each neighbour beside a pair of strings this locale tells apart at each
     of those levels, two bytes 01 between (apart, SEPARATOR), the pair
     chosen per locale (choose_probes); glibc's strxfrm keys tell only at
     which level a pair itself differs (tells_itself). A string can keep its
     place and change how it is told apart from its neighbour, and then only
     strings of more than one letter sort differently.

Beside the order, the file holds each locale's decimals of money (frac_digits
of its LC_MONETARY, the one number there that changes what a stored money
value means); which PostgreSQL processes of the machine run another C library
than the one measured, because a glibc update replaced it on disk or because
they run another file, as in a container (root can see that, and so can the
user PostgreSQL runs as where /proc does not hide other users' processes;
otherwise the file says it was not checked); and how PostgreSQL can use each
locale: whether setlocale accepts it for LC_COLLATE and for LC_CTYPE, without
which a database that uses it does not open, and whether glibc converts a
character of its encoding to a wide character, without which upper(), lower()
and ILIKE stop with an error in a database of more than one byte per character
(postgres_use; for the encodings of
CONVERTER_CODESETS the converter part below holds it instead).
The file also holds what glibc's character rules (LC_CTYPE) answer for every
character and every byte, once for each distinct LC_CTYPE glibc loads
(ctype_tables), and the comparison reports the characters and bytes whose
rules change (ctype_texts). It holds too, for each encoding of
CONVERTER_CODESETS, what glibc's converter gives for every byte sequence
PostgreSQL can hand it under a locale of that encoding (converter_part),
which the comparison reads for those encodings in place of a test of one
character; and, for UTF-8 and those nine, what glibc gives converting each
character back to the encoding's bytes (back_of), the way PostgreSQL turns
what upper() and lower() give back into the database's text, and for
UTF-8 what its converter gives for every character (utf8_forward_of). And
it holds each locale's compiled sort table (LC_COLLATE) as glibc loaded
it, or why it could not be read: a fingerprint of the six items strcoll
reads, and a record of the table, checked once per table and encoding
against glibc's own strxfrm (collate_of, collate_check). C and POSIX,
which glibc sorts in byte order in every version, are the control: a
machine where they measured otherwise did not measure what this means to.

Each order and told-apart record is kept whole, compressed, once for all the
locales that share it, and so is each list of strings an order numbers, so
that the comparison can name the strings that moved without a second run on
the machines.

The comparison decides each locale by its sort table where both machines'
tables could be compared: the same six items sort any text alike, given the
same comparison code, and different ones are a change whatever the strings
showed (table_verdicts). A change the measured order finds under the same
table, or under one that keeps every order, still counts, and then no table
is trusted alone; under a table that could not be compared it leaves open
whether the code differs, and no table is trusted alone either. Where the
tables could not be compared, the measured order decides, as far as it was
measured. For every locale its table does not find unchanged, given each
machine's charmaps (--old-charmaps and --new-charmaps; audit.sh passes those
of a file --extract wrote), the comparison checks that every sequence they
give a character is among the strings measured, and names a locale whose
charmap gives one that is not as measured in part (charmap_check). The old
machine's charmaps also name the strings of a locale not in UTF-8, which
are named by their bytes without them (Names).

Not compared, in a locale whose table was not compared: a rule that shows
only in strings of several letters, such as a contraction ("ch" sorted as one
letter), an expansion (U+00DF, sharp s, sorted like "ss") or accents compared
from the end of the word backwards. The strings measured hold one character
at a time, so two machines whose measurements agree can still sort some
longer strings differently. Where a character counts for nothing at some
level (glibc ignores it there), how it is told apart from its neighbour is
read less reliably, so a change there may go unseen.

Usage:
  python3 locale_order.py > old.out          # on each machine
  python3 locale_order.py --compare old.out new.out
  python3 locale_order.py --extract > old.tar  # on each machine, for audit.sh

On RHEL8 the python3 command comes in a package of its own (python36) and may
be missing; /usr/libexec/platform-python, which dnf itself runs on, is always
there and is Python 3.6:
  /usr/libexec/platform-python locale_order.py > old.out

Measuring needs Python 3.6 or newer and the language packs of the locales to
be measured (on RHEL, glibc-all-langpacks or glibc-langpack-*). It needs no
PostgreSQL and no root, and runs at low priority; to see PostgreSQL's
processes it runs as root, or as their user where /proc does not hide other
users' processes. Comparing needs Python 3.7 or newer.
"""
import argparse
import array
import base64
import bisect
import codecs
import collections
import ctypes
import functools
import gc
import ctypes.util
import gzip
import hashlib
import io
import itertools
import operator
import json
import locale
import multiprocessing
import os
import platform
import re
import stat
import string
import struct
import subprocess
import sys
import tarfile
import textwrap
import time
import types
import unicodedata
import zlib
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

FORMAT = 'locale_order/7'

# The parts a file of each format holds, as its 'parts' says. A file of an
# earlier format lacks the parts added since, and the comparison says each
# part it reads was not checked and why, rather than refuse a file that is
# whole (one without 'converter' is read through the test of one
# character its 'postgres_use' holds for every encoding); a file
# that lacks a part its format holds is refused. The corpus digest starts
# with CORPUS_VERSION, not with FORMAT: it names the strings measured, and a
# file measured over other strings is refused whatever its format (load).
PARTS = {'locale_order/1': ('order',),
         'locale_order/2': ('order', 'money', 'postgres_libc'),
         'locale_order/3': ('order', 'money', 'postgres_libc', 'postgres_use'),
         'locale_order/4': ('order', 'money', 'postgres_libc', 'postgres_use',
                            'ctype'),
         'locale_order/5': ('order', 'money', 'postgres_libc', 'postgres_use',
                            'ctype', 'converter'),
         'locale_order/6': ('order', 'money', 'postgres_libc', 'postgres_use',
                            'ctype', 'converter', 'utf8_forward', 'back'),
         'locale_order/7': ('order', 'money', 'postgres_libc', 'postgres_use',
                            'ctype', 'converter', 'utf8_forward', 'back',
                            'collate')}
# The parts beside the order, each checked whole by load().
SIDE_PARTS = ('money', 'postgres_libc', 'postgres_use', 'ctype', 'converter',
              'utf8_forward', 'back', 'collate')
# 'locale_order/1' measured the characters Python could encode, each order
# a list of code points; this one measures stored_strings(), each order a
# list of places in that list (T4 step 4c). It names how two neighbours are
# told apart too (apart() and its SEPARATOR, tells_itself()): records taken
# another way are not comparable, so a change to either takes a new one.
CORPUS_VERSION = 'locale_order/strings-2'

# The file --extract writes holds the measurement, the machine's locale sources
# and charmaps, and its glibc build. The sources and the charmaps are what
# glibc-locale-source installs on RHEL, and each is copied as found or not at
# all, with the reason. A file written before the charmaps were packed has no
# entry for them, and --unpack says so in the reason (13.7 PR D).
EXTRACT_FORMAT = 'locale_order_extract/1'
LOCALE_SOURCES = '/usr/share/i18n/locales'
CHARMAPS = '/usr/share/i18n/charmaps'

# The peak memory of a whole run (its cgroup's memory.peak, --extract, on the
# fixtures' builds of glibc 2.28, 2.34 and 2.39, with 1 to 4, 8, 16 and 128
# processes, and 32 on 2.34): 545 to 554 MiB whatever the number of processes,
# and 187 to 198 MiB more for each one (least squares per build). One process
# alone peaked at 732 to 776 MiB, and one run measured twice differed by 50
# MiB. A process's own resident size is larger, up to 579 MiB, because it
# counts memory the processes share. The default number of processes is
# planned at these two figures, which hold every peak measured with 50 MiB to
# spare.
RUN_BYTES = 650 * 1024 * 1024
PROCESS_BYTES = 200 * 1024 * 1024

# Every Unicode scalar value but NUL, which neither a C string nor a
# PostgreSQL text value can hold. Ascending, which measured() relies on.
CODEPOINTS = [c for c in range(1, 0x110000) if not 0xD800 <= c <= 0xDFFF]

# Pairs that may tell two characters apart as different letters, by an accent
# and by case, tried in this order for each locale; choose_probes() keeps the
# first pair that behaves as a pair of that level there. A fixed pair does not
# work everywhere: in is_IS U+00E1 is a letter of its own, in da_DK "aa" reads
# as one letter, in fr_CA accents are compared from the end of the string. The
# list is where to look, not a ceiling: a level no pair measures is reported,
# not skipped. Built with chr() so that this file stays ASCII.
CANDIDATES = (
    (('a', 'b'), ('e', 'f'), ('o', 'p')),
    (('a', chr(0xE1)), ('a', chr(0xE0)), ('e', chr(0xE9)), ('e', chr(0xE8)),
     ('o', chr(0xF3)), ('u', chr(0xFC)),
     (chr(0x435), chr(0x451)),          # Cyrillic ie, io
     (chr(0x3B1), chr(0x3AC)),          # Greek alpha, alpha with tonos
     (chr(0x304B), chr(0x304C))),       # hiragana ka, ga
    (('a', 'A'), ('e', 'E'), ('b', 'B'),
     (chr(0x435), chr(0x415)),          # Cyrillic ie, IE
     (chr(0x3B1), chr(0x391)),          # Greek alpha, ALPHA
     (chr(0x3042), chr(0x30A2))),       # hiragana a, katakana a
)
ABSENT = 'absent'   # a level shown not to exist in a locale (derived_probe)

LIBC = None         # glibc, loaded only to measure
UTF8_BYTES = None   # CODEPOINTS in UTF-8; built once, before the workers fork
CORPORA = {}        # per encoding, what corpus_for() built, kept per process
STRINGS = {}        # per list, what stored_strings() built, kept per process

# The strings a database can hold that no encoding's own list here holds:
# the lone bytes 80 to FF. PostgreSQL refuses each where its encoding is
# checked, and stores it all the same through COPY ... ENCODING 'SQL_ASCII'
# (copyfrom.c:1693-1697, REL_18_6) or in a SQL_ASCII database (16.32); glibc
# reads each as an element of its own, weighed like U+0001, at every level
# (weight.h, 2.28 to 2.39; measured on the three fixtures, T4 step 4c).
LONE_BYTES = [bytes([b]) for b in range(0x80, 0x100)]
# What a database holds with a locale of one byte per character: every byte
# but NUL.
ONE_BYTE_STRINGS = [bytes([b]) for b in range(1, 0x100)]
# The encodings whose sequences PostgreSQL checks itself (accepted_sequences).
EUC_CODESETS = ('EUC-JP', 'EUC-KR', 'GB2312', 'EUC-TW')

# The sequences glibc's charmap of an encoding gives a character, at
# glibc-2.28, 2.34 or 2.39, that the list of that encoding here lacks
# (backlog 16.34): for UTF-8, those that are not UTF-8 (a range line whose
# last byte passes BF, walked as charmap.c walks it: the last byte plus one,
# with carry); for EUC-TW, those outside accepted_sequences (plane 15, 8E
# AF); for every other charmap of more than one byte glibc ships that
# Python has a codec for (BIG5, BIG5-HKSCS, CP949, EUC-JISX0213, GB18030,
# GBK, JOHAB, SHIFT_JIS, SHIFT_JISX0213, WINDOWS-31J), every sequence of
# more than one byte, since their list is Python's codec and differs by
# machine. EUC-JP, EUC-KR and GB2312 lack none. The keys are the charmaps'
# <code_set_name>, which nl_langinfo(CODESET) gives.
# Each sequence is left-aligned in four bytes and read as a number, and the
# numbers are packed as pack_order packs an order (charmap_only). A newer
# glibc can define others; that is a limit, written in docs/limitations.md.
# tests/test_locale_order.py builds it again from the clone's charmaps.
CHARMAP_ONLY = {
    'UTF-8': (
        'eNrt16ENgDAQQNGEJoyAZFaSOsZgEoJgATSGSepLAgZBeq/y8p/oqXbK5zx2z2dL'
        'AoEgapB7ixAIBAKB4EdBfZaQ4PWBYk0AAAAAAAAAAPhAAAAAAAAQBazW0iTYj6Ga'
        'XMnAwODDwe2z2PR1C04VIf8='),
    'EUC-TW': (
        'eNqtmFtq5TAMhiF8iL52011YH0TWMnsozLQdUsfW1WkeDhxbVmRdfv3K+9vHn9dj'
        'ffj5ZVk295hVqLU4LHGEGmRY4q7VUmy8Sb43jJ3rCINaV8629usfi8xdTm3z8I2e'
        'rPdsUUMdzpnOxfRIHqrKmf9o4QyxC+yD6kqxa7ylOhVOcz3VzYN3WbophzHdZjYb'
        'q7SY6mDZI7I4vbUc3fS8LG5fOLHXTD2eeDhLa+MU64Lh/NFrXED3wnScGOxiUynd'
        'ULrx1F0EymHpbJZwZ0tXIdlLk0lM7eaBq1wsjCV3sl0KxHUx7eg90D1Mo50X+Qso'
        'FPx/1aT9BKeZk6N9oVmmQsJVz3UfVhvvpZkSGr+411jPnw+Cb2f+XBrUygqKlmg7'
        'd2vh/LehR/9JKJKFFIYg7L53x+Z6pDX33BYie87mMdUqe4WEgBMyfZ7w0ChJppom'
        'm1EoWKEdZzRvpq3BhAJfoJPY4oJTiQ5cdWgOa7Qp84NpJAJZzY0ozhZToM89Ljx6'
        'GCs7z9VWSgND8GWAOxegRD9rI5x6BIoiNPPTe5fJzEOSBzCqv4c++IxA3KJqd4L4'
        'u0BIh/PmoysPon51dqiGFAZjL+ykXzHYClwMQrIz5mwTDXq5rjGljDln9JxxQ5Bt'
        'hqDNMy2vayQt3WGbUosiaypxtWiDBSCh4RJpJZxn6tCh433EHUG5ZRwLO2KaU92X'
        'Y/0Vf44ld0B9SqNWztAa0Ml60y/WhIyqC8NksZ1yJ/W5abWlIYhquKnOglbk/Dwr'
        '5xI1TBdk3zyHvD+dav0Lsf12CQ=='),
    'BIG5': (
        'eNrt1LEJgEAQRUEQBUMDC7AES/wlXGBgqYaKFQiisDDwwuVYduCSbHMylm3vKm//'
        'aa0H+6bpDmkR0na9fgzu4y8DCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYs'
        'WLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBg'
        'wYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIF'
        'CxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxYsWLBgwYIFCxbs'
        'Xy3PxtYTLaxn9g=='),
    'BIG5-HKSCS': (
        'eNrt3D1uo0AYBmDJilbZ7i0pU+aYlClTpswR9hg5wh5kD5AmkbJZy8vAMDDwSNMY'
        'Y4zn+X5GgDyO45+M433bUesbXy7NT73iePrRarLrCn/M+r/H/fXz843hy9Zhr/N/'
        'JXoerwXpMDmc01X8Pd81OelU/ch/Uj7TDpTy8yj6GcOas/bhtm3pPVHBXnvKXu56'
        '7mLfSVedrYfaX5S65TTHMDTqFNu6wTk9uF4vs4I+Vc87BzNcuI5JXzm5w1X7Xvpk'
        'Cvfpr7pm/c8+H2rR09Fqs12lzVFJH9cRjhWPpWxz2FDttyDL1SOGwDm6aL8jhXvK'
        'UheHwIIFCxZsv7ALL4t9uyzeGrPl/bKUvzXzaYTM3XPiTYq0ycNhO9Ld3WLJIStq'
        'lNPtVdO8EjaIphvXkwsYlz+m1fSpzixuAKURkZJuMfvOb4WHu278pKFegP2llCYP'
        'ns7GyTqtpXKRPGDfSz9977XTjvf70rbtxEqlmzx8ujc3rnaABQsWLFiwYMGCBQsW'
        'LFiwYMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWLFiw'
        'YMGCBQsWLNgdw379p5qr/+owYJSfZ4Z9a6z8IGNkDFiwYMGCBQsWLFiwYMGCBQsW'
        'LFiwYMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWLFiw'
        'YMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWLFiwYMGCBQsWbO2RCVt2RJrJG4uOsLFk'
        'TpKf6SrxcvNlWVqmVS60S8vsg2X5nqfvnEMPybku5ub5eYsxPYPMH++y2OUk'),
    'CP949': (
        'eNrt1rEKglAYhmECg3By9ioaGxu7rH90bHDwkhobuwRHx8YgZ0PpFOJ54NuEovc8'
        'phFNW0Uc0u204k+z+esKLAwLw8KwMCwMC8MCCyywwAILLLDAAgsssMACCyywMCwM'
        'C8PCsDAsDAsssMACCyywwAILLLDAAgsssMACCywMC8PCsDAsDAubu/veiZob3bD4'
        'asePV8+JvuWS6HNuDnIb6z2/M9nVSY+r3pu65EnsvveChkVOG5x6zns4/p8udn/4'
        'jpzf7prSj/fj/XWZ11jDwrAwLAwLwwILLLDAAgsssMACCyywwAILLLDAAgvDwrAw'
        'LAwLw8KwwAILLDbE4lmIN1W0VEGaxWlqFaiRRhpppJFGGmmkkcakkUYaaaSRRhpp'
        'pJHGpJFGGmmkkUYaaaSRRhpppJFGGmmkkUYaaaSRxqSRRhpppJFGGmmkkcbGvQBE'
        'txd7'),
    'EUC-JISX0213': (
        'eNrt2C8KwnAYx2HwD4gozCBYBKPHMBo90hsMBoNFEE+wI3kGu10MHmBMN1/3sG+w'
        'TD4+/KZgxOE+ixhl3f48iUHa6zjNHD8U31L8PHP80rER37H4Rx+9ePHixYsXL168'
        'ePHiG7jK07WX+C++7+4ypoAGTeXdECB4rfB0dOKLY1v7HUrnwg/KD9MUHzrqC4ei'
        '5naJPv+m+i2riPX7hYffI4AGDRo0aNCgQYPG0KBBgwYNGjRo0KAxNGjQoEGDBg0a'
        'NGgMDRo0aNCgQYMGDRo0FNCgQYMGDRo0aNCgMTRo0KBBgwYNGjRoDA0aNGjQoEGD'
        'Bg0aNBTQoEGDBg0aNGj+eU8GQM5D'),
    'JOHAB': (
        'eNrt1T2OggAUReGgxBArCgtLlmBpaekO3ILLeMuwZDEWLsXSJWikkigGQvyBL3kz'
        'Js7khrnnODeiPOYRt8silvfvtSsi9hExqX3NnrzX5v159Zq1vPzdLxQye80sU4UC'
        'r1DgFdq10MzWMV8m8DKBt3VKZb5M4GUCb+uUynyZwMsE3tbJZL5M4GUCb+tkMl8m'
        '8DKBt3XMVyjwCgVeobaO+QoFXqHAK9TWMV+hwIMEvK1TKvNlAi8TeFunVObLBF4m'
        '8LaO+cyXCbxM4G2dTObLBF4m8LZOJvNlAg+8Qm0d8xUKvEKBV6itY75CgVco8Aq1'
        'dcyXCbxM4G2dUpkvE3iZwNs6pTJfJvAygf/5QnftQ//0Dslo/tTmO6WYv/w8TL/+'
        'yM1PsGr86aanh9j21fB6QDKdx/W5ieRxSPKuGzOcVqb+cbraXUjRYi46X3xAyFhA'
        '6awCa1jDGtawhjWsYQ1rHGtYwxrWsIY1rGENa1jjWMMa1rCGNaxhDWtYwxrHGtaw'
        'hjWsYQ1rWMMa1jjWONawhjWsYQ1rWMMaV90VOxlIFA=='),
    'SHIFT_JIS': (
        'eNrt1LENgkAUgOFolFAyBlMYS8ZwBEd4BQUDWFAykmM4giW1icSId0TCl/zVBS5w'
        'fI+IuFUR5Wr7k4e/TKw331z8tvPEeh3RH2fdOa+0u9VrNvdLz8Pmp61J9DCp9rkX'
        '+Q8udvmP+Zr5HbrTVof2Y4OpFjSCBhpooIEGGmigETSCBhpooIEGGmigETSCBhpo'
        'oIEGGmiW77H3fUy6oIEGGmiggQYaaASNoNGiaNqSGvnVCBpooIEGGmiggUbQCBpo'
        'oIEGGmiggealEYZT1jo='),
    'SHIFT_JISX0213': (
        'eNrt16ENhEAQQFGDQCKRSMpAIilpBCVcAVcCJV0pKAwBAZsQ5vKSL5CEeZldIuLT'
        'RNRpS/3yeftW0OikHxwjB0df0tr4w8qtL1jovVeQ5q70nYzW2MqaEh0iw/XF0EX0'
        '24Nh+/sQNNBAAw000EADjaARNIIGGmiggQYaQSNoBA000EADDTTQQCNoBA000EAD'
        'DTTQQCNoBA000ECTCc1cUyOrRtBAAw000EADDTSCRtBAAw000EADDTSCRtBAAw00'
        '0EADDTSCRtAIGmiggQYaaKCBRtAIGmiggQYaaKCBRtAIGmgeagX1nFJc'),
    'WINDOWS-31J': (
        'eNrt3bENgkAUgOFo1FAyguWNYckKdo7gCK9gAAsLS0dwFEewdARLW2IkBgQC4Uv+'
        'WBC54PHda42Icx6RTbaRPPyh5nrR5Mtf29VcTxGXdas729XtamnK5v7ptZr9aSs6'
        'epiu1rlv+t+4WPS/zceef8Mpjd5V03W2lc9bPteZ9LOroSVoBA000EADDTTQQCNo'
        'BA000EADDTTQQCNoBA000EADDTTQDN9z6f046YIGGmiggQYaaKARNIJGg6IpM2pk'
        '1AgaaKCBBhpooIFG0AgaaKCBBhpooIHmo8feZskJEzTQQAMNNNBAA42gETTQQAMN'
        'NNBAk1X+ZCZxYHgYHmqI5g2mSEEL'),
    'GBK': (
        'eNrt2DEOwWAch+FINJFORqPREYxGx3AER/iPHQ0GR3CEHsXoCEYj0a2LoK2235O8'
        'sUioX5+WiIjjPGI22AZ98EPvMEVH6AgddNBBBx10hI7QQQcddNBBBx10hI7QQQcd'
        'dNBBBx10hI7QQQcddNBBR+gIHacQHXTQQQcddISO0EEHHXTQQQcddISO0EGnx51y'
        'K3w3zbqXB7344dmqMxEulno3KC5NTbBt6HU2n98Oqq/aawcnMybtv8c98Z89u3YO'
        '6fm46naKMmv6Ayz/dOb2r0Z/LyyytK+897e/3EAGMpCBDGQgf5v5xxUdoSN0hA46'
        '6KCDDjpCR+iggw466KCDDjpCR+iggw466KAjdISO0EEHHXTQQUfoCB100EEHHXTQ'
        'QUfoCB100EEHHXTQQUfoCB100EEHHXSEjtBBBx100EEHHXRUr2RFbjNCBx100EEH'
        'HaEjdNBBBx100EEHHaEjdNBBBx100EEHHaEjdNBBBx100BE6QscpRAcddNBBBx2h'
        'I3TQQQcddNBBBx2hI3TQQQcddNKjE7mBDGQgAxloLAM9ABI+Gq4='),
    'GB18030': (
        'eNrt3L9rE2EcB2C8e72GUrSioIO7a8FBwcXBRVz8MwQn3dxKCVG0lKBFQTq4dHPr'
        'H+Cgo+AidLBDwaWD1BCkFC1RTG1I0jY/rpfU6z3yHR7SNEnffvIx593rern8Yjra'
        '+7MZIyLiKPgsWAhERFWLiKhqERFR1SIiqlpERFWLiIiqFhFR1SIioqpFRBw1Fx7P'
        'zM6WcjvTeX7x+Z718qL3ECKiAyJERFWLiIiqFhFR1SIiqlpERFS1iIiqFhERVS0i'
        'oqpFRMw/bTQ0NhoiIjogQkRUtdYEEVHVIiKqWkREVLWIiKoWEVHVIiKiqkVEVLWI'
        'iAWmjYbGRkNERAdE2P8j0/eHPjKZVFMNomNEx4iO6IiO6IiO6BjRMaIjOqIjOqIj'
        'OqIjOkZ0zFiu3Qg9znfVDrmx+3vqXfd7OvWfnLibiqKteNhv/BGP8IVtd9xQuTD8'
        'w1zrfYfWqx/utVWn+96rmYZK6Pl4Ty70e7ow6Cub7LqlMp2rU8ZJ29thLdlFEoZ9'
        'lBCV6ofGMbQ0d7P3w5R6fnWqvhqaD9cK599fdej5PZMd76xG62s7cf+frHE1/cr+'
        'iAdf94MLYfeG5mvI9I29eqrv/ebfnB5J6Cb73e/nREZPV1+55DoQdAVV7jl/fZxP'
        '+qT5N9/C23N+Ay7ldzjoUn7EE8Pqp0fq16SYjQ9LsXcSjpVLqw/UlUkx32bfxdHz'
        '33fFx6SYWnk5Vr/tnAuD3zk5GT/71tkMH/PnnRG/4NlwwD+Cvw+jXKqQ6cPW4ihJ'
        'ds/Qdpy6C3snd0NGzxbaTwTXBvtZmicDm4sZ9k7s1NTDMbAeW4WjMUnZhu+vZH2y'
        'L1PWJ7puS7rul3R9w746qUy1fXk77n+qJhzxhZ8Z9kzI5YFOXgx32cm/G3bi6Omt'
        'gV5EiPpejjM0Swd+tTLwj7P7msqlfV/fzuR8cjgxXR/aL7w5ygM1Jg69z86Ngy+f'
        '+fuOqTr/Y1Kf/wmh9UEtaX4CS/b1+GRbIhvns3wPNS4e7/u38euMzy+IiK67QkRU'
        'tYiIqGoREVUtIqKqRUREVYuIqGoREYtG/wOR8T8QISI6IEJEVLXWBBFR1SIiqlpE'
        'RFS1iIiqFhFR1SIioqpFRFS1iIgFpo2GxkZDREQHRIiIqtaaICKqWkREVYuIiKoW'
        'EVHVIiKqWkREVLWIiKoWEbHAtNHQ2GiIiOiACBFR1VoTRERVi4ioahERUdUiYsG5'
        'uHLXBSQm1VSD6JgUs/FxOVbBmDFffrmnkIy/y4zoiI7oiI7oiI4RHSM6oiM6oiM6'
        'oiM6omNEx4iO6IiO6IiO6IiO6BjRMaIjOqIjOqIjOkZ0jOj4FYqO6IiO6IiO6BjR'
        'MaIjOqIjOqIjOqIjOkZ0jOiIjuiIjuiIjhEdIzpGdERHdERHdETHiI4RHdERHdER'
        'HdERHdExomNER3RER3RER3SM6BjRMaIjOqIjOqIjOkZ0jOiIjuiIjuiIjuiIjhlg'
        '6p8/xJtno70/m/FI2bg6jmfJAV9/ve0Na3S9ER3RER3RER3RMR2zsfY5dsCAiGPk'
        's2AhEBFHy4XHMw4NTIpZLy96DyEiOiBCRFS1iIioahERVS0ioqpFRERVi4ioahER'
        'UdUiIqpaRMT800ZDY6MhIqIDIkREVWtNEBFVLSKiqkVERFWLiKhqERFVLSIiqlpE'
        'RFWLiFhg2mhobDRERHRAhIioaq0JIqKqRURUtYiIqGoREVUtIqKqRUREVYuIqGoR'
        'EQtMGw2NjYaIiA6IEBFVrTVBRFS1iIiqFhERVS0ioqpFRFS1iIioahERVS0iYoFp'
        'o6Gx0RAR0QERIqKqtSaIiKoWEVHVIiKiqkVEVLWIiKoWERFVLSKiqkVELDBtNDQ2'
        'GiIiOiBCRFS11gQRUdUiIqpaRERUtYiIqhYRUdUiIqKqRURUtYiIBaaNhsZGQ0RE'
        'B0SIiKrWmiAiqlpERFWLiIiqFhFR1SIiqlpERFS1iIiqFhGxwLTR0NhoiIjogAgR'
        'UdVaE0REVYuIqGoREVHVIiKqWkREVYuIiKoWEVHVIiIWmDYaGhsNEREdECEiqlpr'
        'goioahERVS0iIqpaRERVi4ioahERUdUiIqpaRMQC00ZDY6MhIqIDIkREVWtNEBFV'
        'LSKiqkVERFWLiKhqERFVLSIiqlpERFWLiFhg2mhobDRERHRAhIioaq1JJ1+/uu9I'
        '0aSaahAdIzpGdERHdERHdETHiI4RHdERHdERHdERHdExomNER3RER3RER3RER3SM'
        '6BjRER3RER3RER0jOkZ0/ApFR3RER3RER3SM6BjRER3REZ2czx+MPcTq'),
}

# Characters or pairs named one by one under a changed locale. Past this
# many, characters are listed as runs of code points while the runs are no
# more than this, and only counted after that; pairs are only counted.
LIST_LIMIT = 20

# The levels of a told-apart record, as the report names them.
LEVEL_NAMES = ('letters', 'accents', 'case')


def die(msg):
    sys.stderr.write(f'locale_order.py: {msg}\n')
    sys.exit(2)


def corpus_digest():
    """What both machines must have measured for their results to compare.

    Taken from the data rather than from a description of it, so a copy of
    this script with a different corpus cannot pass for the same one: the
    code points, the candidate pairs, the charmaps' sequences
    (CHARMAP_ONLY) and what apart() puts between a neighbour and a pair
    (SEPARATOR). What stored_strings() builds from Python's codec differs
    by machine, and each locale's own digest covers it ('corpus'). Kept
    while CODEPOINTS, CANDIDATES and CHARMAP_ONLY are the very objects it
    was taken from and CORPUS_VERSION and SEPARATOR the same (CORPUS_DIGEST):
    a comparison asks once, the tests some 500 times, at 28 ms each.
    """
    global CORPUS_DIGEST
    if (CORPUS_DIGEST is None or CORPUS_DIGEST[0] is not CODEPOINTS
            or CORPUS_DIGEST[1] is not CANDIDATES
            or CORPUS_DIGEST[2] != CORPUS_VERSION
            or CORPUS_DIGEST[3] is not CHARMAP_ONLY
            or CORPUS_DIGEST[4] != SEPARATOR):
        h = hashlib.sha256(CORPUS_VERSION.encode())
        h.update(''.join(map(chr, CODEPOINTS)).encode('utf-8'))
        h.update('|'.join(','.join(p + q for p, q in level)
                          for level in CANDIDATES).encode('utf-8'))
        h.update(json.dumps(CHARMAP_ONLY, sort_keys=True).encode('ascii'))
        h.update(b'separator ' + SEPARATOR.hex().encode('ascii'))
        CORPUS_DIGEST = (CODEPOINTS, CANDIDATES, CORPUS_VERSION, CHARMAP_ONLY,
                         SEPARATOR, h.hexdigest())
    return CORPUS_DIGEST[5]


# What corpus_digest() last took: (CODEPOINTS, CANDIDATES, CORPUS_VERSION,
# CHARMAP_ONLY, SEPARATOR, the digest), or None.
CORPUS_DIGEST = None


def sign(r):
    """strcoll's answer as 0, 1 or 2: before, equal, after."""
    return 0 if r < 0 else (2 if r > 0 else 1)


def pack(data):
    return base64.b64encode(zlib.compress(data, 9)).decode('ascii')


def pack_order(seq):
    """A sequence of code points, stored as the step from each to the next.

    Most of an order is long runs of neighbouring code points, so the steps
    are mostly 1 and compress to almost nothing: measured on glibc 2.34, the
    123 distinct orders of 869 locales took 1.6 MB this way and 291 MB stored
    as the code points themselves.
    """
    out = bytearray()
    prev = 0
    for c in seq:
        d = c - prev
        prev = c
        z = d * 2 if d >= 0 else -d * 2 - 1
        while z > 0x7F:
            out.append(z & 0x7F | 0x80)
            z >>= 7
        out.append(z)
    return pack(bytes(out))


def content_digest(data):
    """A digest of the whole file, taken on the machine and again on load.

    It covers every key but itself, the build and the glibc version
    included, so damage anywhere is caught, even in a part the comparison
    would not otherwise open, and a file edited to claim another build does
    not pass. The serialisation is spelled out so that the Python that
    measured and the one that compares write the same bytes.
    """
    sealed = {k: v for k, v in data.items() if k not in ('content', 'path')}
    text = json.dumps(sealed, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=True)
    return hashlib.sha256(text.encode('ascii')).hexdigest()


# A one-byte step of pack_order, decoded.
ONE_BYTE_STEP = [z // 2 if not z & 1 else -(z + 1) // 2 for z in range(0x80)]
# bytes.translate tables: 1 for a byte with the high bit; 1 for any byte but 0.
HIGH_BIT = bytes(0x80) + bytes([1]) * 0x80
NONZERO = bytes(1) + bytes([1]) * 255
ONE = bytes([1])
# A locale name in the characters file, which is tab-separated and lists the
# names of one change separated by commas.
TSV_ESCAPES = {9: '\\t', 10: '\\n', 13: '\\r', 44: '\\x2c', 92: '\\\\'}
# Free text in one cell of it, such as why a locale was not measured.
TEXT_ESCAPES = {9: '\\t', 10: '\\n', 13: '\\r', 92: '\\\\'}
# A run of one byte other than 0, repeated.
SAME_BYTE_RUNS = re.compile(rb'([^\x00])\1*', re.DOTALL)
# An array type of four bytes.
CODE_POINT = 'I' if array.array('I').itemsize == 4 else 'L'


def unpack_order(raw):
    """pack_order's input back, or None when the bytes end mid-number.

    Most steps take one byte, and are decoded through a table between the
    bytes that carry the high bit, which are read one by one."""
    steps = []
    marks = raw.translate(HIGH_BIT)
    start = 0
    while True:
        end = marks.find(1, start)
        if end < 0:
            steps.extend(map(ONE_BYTE_STEP.__getitem__, raw[start:]))
            break
        steps.extend(map(ONE_BYTE_STEP.__getitem__, raw[start:end]))
        z = shift = 0
        while end < len(raw) and raw[end] & 0x80:
            z |= (raw[end] & 0x7F) << shift
            shift += 7
            end += 1
        if end == len(raw):
            return None
        z |= raw[end] << shift
        steps.append(z // 2 if not z & 1 else -(z + 1) // 2)
        start = end + 1
    return list(itertools.accumulate(steps))


def measure_one(name):
    """(name, result, data) for one locale.

    result holds two digests or an error, the locale's encoding once it was
    read, and its sort table once glibc accepted it and its encoding was
    read (collate_of; measure() takes it out of the result); data holds the
    two things measured, packed, or None. An error is returned, never raised
    and never turned into an empty result. A locale that could not be
    measured has to reach the comparison as exactly that, and not as a
    locale that did not change.
    """
    try:
        locale.setlocale(locale.LC_COLLATE, name)
    except (locale.Error, ValueError) as e:
        # ValueError covers a name Python cannot pass to C at all, such as
        # one `locale -a` printed in a legacy encoding.
        return name, {'error': f'cannot be selected: {e}'}, None
    codeset, mb_cur_max = codeset_of(name, with_width=True)
    if codeset is None or mb_cur_max is None:
        return name, {'error': 'cannot be measured: its encoding could not be '
                               'read, so neither could the bytes PostgreSQL '
                               'would compare'}, None
    # The compiled sort table, read before the strings, so that a locale
    # whose strings cannot be measured still has one. It travels in the
    # result, which measure() takes it out of before the file is written. A
    # locale that stopped above has none: its error says why.
    collate = collate_of(name)
    try:
        result, data = measured(codeset, mb_cur_max)
    except Exception as e:
        result, data = {'error': f'measuring failed: {e!r}'}, None
    # Kept for a locale that could not be measured too: the names PostgreSQL
    # gives it depend on it, and a reader looks it up by those names.
    result['codeset'] = codeset
    result['_collate'] = collate
    return name, result, data


# ---------------------------------------------------------------------------
# The compiled sort table of each locale (16.41 A').
#
# What strcoll_l reads of LC_COLLATE is six items: NRULES, RULESETS,
# TABLEMB, WEIGHTMB, EXTRAMB and INDIRECTMB, items 0 to 5 (strcoll_l.c:
# 257-284@2.39; langinfo.h:317-322, alike in 2.28, 2.34 and 2.39). Two
# machines whose six items are the same bytes give the same strcoll for any
# text, given the same comparison code. Each locale gets:
#   - a fingerprint: sha256 of the six items as the compiled file holds
#     them, cut by the file's own string index (collate_fingerprint);
#   - the reader's digest and record of the same tables (CollateTables,
#     ct_record), from which a changed table names its sequences, and
#     which controls 2 to 4 check against this machine's strxfrm
#     (collate_check).
#
# The file is the one glibc loaded, and glibc refused it already, before
# anything here reads it, if its magic number is not LC_COLLATE's, if it
# holds fewer items than glibc knows or MORE (CATTEST), if an item's offset
# lies past its end, or if NRULES is not an aligned word (loadlocale.c:
# 80-157@2.28 and 2.34, 134-219@2.39; the locale-archive goes through the
# same function, loadarchive.c:477). What glibc does not check is checked
# here: that the six items come in order, so each has a length, that the
# items glibc hands out are those of the file, and that the rule count the
# reader read is the file's.

COLLATE_NARROW = 6        # items 0 to 5, what strcoll_l reads
COLLATE_STATES = ('file', 'builtin', 'not read')


class CollateUnread(Exception):
    """Why a locale's compiled table was not read; that locale is not
    compared by its table."""


def collate_fingerprint(read, pointers, nrules_read):
    """(fingerprint, nrules in the file) of a compiled LC_COLLATE that glibc
    loaded, or raises CollateUnread with the reason. Pure: READ(offset, n)
    returns n bytes of the file at offset; POINTERS are the offsets
    nl_langinfo_l gave items 1 to 5 (pointer minus filedata), NRULES_READ
    the rule count the reader read (ct_word).

    Checked, each a reason of its own:
      c. the file's offsets of items 0 to 6 never go back, so that each of
         the six items has a length;
      d. each pointer nl_langinfo_l gave for items 1 to 5 is the file's own
         offset for it, exactly;
      e. the rule count the reader read is the uint32 the file holds as
         item 0, which a big-endian machine read from the wrong half of
         glibc's union would not be (ct_word).
    Integers are read in this machine's byte order, as glibc reads them.
    """
    index = struct.unpack('=%dI' % (COLLATE_NARROW + 1),
                          read(8, 4 * (COLLATE_NARROW + 1)))
    if any(index[k] > index[k + 1] for k in range(COLLATE_NARROW)):
        raise CollateUnread('the items strcoll reads are not in order in its '
                            'file')
    for k in range(1, COLLATE_NARROW):
        if pointers[k - 1] != index[k]:
            raise CollateUnread(f'glibc gives item {k} at offset '
                                f'{pointers[k - 1]}, the file\'s index at '
                                f'{index[k]}')
    nrules_file = struct.unpack('=I', read(index[0], 4))[0]
    if nrules_file != nrules_read:
        raise CollateUnread(f'the reader read {nrules_read} rule(s) and the '
                            f'file holds {nrules_file}')
    h = hashlib.sha256()
    for k in range(COLLATE_NARROW):
        n = index[k + 1] - index[k]
        h.update(struct.pack('>Q', n))
        h.update(read(index[k], n))
    return h.hexdigest(), nrules_file


def collate_view(loc):
    """(filedata, NRULES as read, offsets of items 1 to 5) of the LC_COLLATE
    of LOC, a newlocale object; filedata 0 for glibc's own C and POSIX.

    The struct offsets (__locales[LC_COLLATE] at 3 pointers into a
    locale_t, bits/types/__locale_t.h:28-31@2.28, :27-30@2.39; filedata at
    1 pointer into __locale_data, localeinfo.h:49-53) are the same in 2.28,
    2.34 and 2.39. Nothing at filedata is read
    here: collate_fingerprint compares the offsets with the file's index
    before it reads an item.
    """
    P = ctypes.sizeof(ctypes.c_void_p)
    data = ctypes.c_void_p.from_address(loc + CT_LC_COLLATE * P).value
    filedata = ctypes.c_void_p.from_address(data + P).value or 0
    nrules = ct_word(ct_item(0, loc))
    return filedata, nrules, [ct_item(k, loc) - filedata
                              for k in range(1, COLLATE_NARROW)]


def collate_of(name):
    """({'state', ...}, record or None) of NAME's LC_COLLATE.

    'builtin' for glibc's own C and POSIX (no file; NRULES 0, strcmp:
    C-collate.c:108-111@2.28, :31-34@2.39). 'file' with the fingerprint,
    the rule count and the reader's digest ('none' for NRULES 0, which needs
    no record). 'not read' with the reason. Never raises: a locale that was
    not read reaches the comparison as exactly that.
    """
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return {'state': 'not read', 'why': 'not a 64-bit Python'}, None
    loc = None
    try:
        lib = _ct_lib()
        loc = lib.newlocale(1 << CT_LC_COLLATE,
                            name.encode('utf-8', 'surrogateescape'), None)
        if not loc:
            raise CollateUnread('newlocale did not load it')
        filedata, nrules, pointers = collate_view(loc)
        if not filedata:
            if nrules != 0:
                raise CollateUnread(f'it has no file and {nrules} rule(s)')
            return {'state': 'builtin'}, None
        fingerprint, nrules_file = collate_fingerprint(
            lambda off, n: ctypes.string_at(filedata + off, n), pointers,
            nrules)
        if nrules == 0:
            table, record = 'none', None
        else:
            T = CollateTables(loc)
            table, record = T.digest, ct_record(T)
        return ({'state': 'file', 'fingerprint': fingerprint,
                 'nrules': nrules_file, 'table': table}, record)
    except CollateUnread as e:
        return {'state': 'not read', 'why': str(e)}, None
    except Exception as e:
        return {'state': 'not read', 'why': f'reading failed: {e!r}'}, None
    finally:
        if loc:
            _ct_lib().freelocale(loc)


def collate_check(job):
    """Controls 2 to 4 of one (table, encoding): its record rebuilt from a
    locale that uses it, each sequence alone and with its references,
    against this machine's strxfrm; and that record is the one stored.
    JOB is (locale name, sha256 of the stored record). Never raises."""
    name, stored_sha = job
    loc = None
    try:
        locale.setlocale(locale.LC_COLLATE, name)
        lib = _ct_lib()
        loc = lib.newlocale(1 << CT_LC_COLLATE,
                            name.encode('utf-8', 'surrogateescape'), None)
        if not loc:
            return {'locale': name, 'error': 'newlocale did not load it'}
        rec = ct_record(CollateTables(loc))
        if hashlib.sha256(rec).hexdigest() != stored_sha:
            return {'locale': name,
                    'error': 'the record checked is not the one stored'}
        seqs, rbad, rex = ct_record_check(rec)
        pairs, triples, pbad, pskip, punchecked, pex = ct_pair_check(rec)
        return {'locale': name, 'record_seqs': seqs, 'record_mismatch': rbad,
                'record_examples': rex, 'pairs': pairs, 'triples': triples,
                'pair_mismatch': pbad, 'pair_skipped': pskip,
                'pair_unchecked': punchecked, 'pair_examples': pex}
    except Exception as e:
        return {'locale': name, 'error': repr(e)}
    finally:
        if loc:
            _ct_lib().freelocale(loc)


def collate_check_ok(check):
    """None when a control result passed, else why not."""
    if check is None:
        return 'its table was not checked'
    if 'error' in check:
        return f'the check of its table failed: {check["error"]}'
    if check.get('record_mismatch') != 0 or check.get('pair_mismatch') != 0:
        return (f'its table does not match glibc\'s strxfrm '
                f'({check.get("record_mismatch")} sequence(s) alone, '
                f'{check.get("pair_mismatch")} with others)')
    if check.get('pair_unchecked') != 0:
        return (f'{check.get("pair_unchecked")} sequence(s) of its table '
                'could not be checked beside others against glibc\'s strxfrm')
    return None


def collate_part(entries, records, reps, mapper):
    """The 'collate' part of a measurement: ENTRIES by locale, the RECORDS
    packed, and controls 2 to 4 of one locale per (table, encoding), with a
    line of progress a tenth. REPS is {(table, codeset): name}."""
    checks = {}
    jobs = sorted(reps.items())
    if jobs:
        sys.stderr.write(f'Checking the sort tables (LC_COLLATE) against '
                         f'glibc\'s strxfrm: one locale for each of the '
                         f'{len(jobs)} distinct pairs of table and '
                         f'encoding...\n')
        sys.stderr.flush()
        started = time.time()
        results = mapper(collate_check,
                         [(n, hashlib.sha256(records[d]).hexdigest())
                          for (d, cs), n in jobs])
        for done, (((d, cs), _), r) in enumerate(zip(jobs, results), 1):
            checks[f'{d} {cs}'] = r
            line = progress(done, len(jobs), time.time() - started,
                            'sort table(s)')
            if line:
                sys.stderr.write(line)
                sys.stderr.flush()
    try:
        tables = base64.b64encode(ct_pack_all(records)).decode('ascii')
    except Exception as e:   # lzma, zlib or memory failing, say
        tables = None
        why = repr(e)
    part = {'byteorder': sys.byteorder, 'locales': entries,
            'checks': checks, 'tables': tables}
    if tables is None:
        part['tables_why'] = why
    return part


def collate_part_whole(part, locales):
    """Whether a file's 'collate' part has the shape measure writes."""
    if not isinstance(part, dict) or part.get('byteorder') not in ('little',
                                                                    'big'):
        return False
    entries, checks = part.get('locales'), part.get('checks')
    if not isinstance(entries, dict) or set(entries) != set(locales) \
            or not isinstance(checks, dict):
        return False
    if part.get('tables') is None and not isinstance(part.get('tables_why'),
                                                     str):
        return False
    if part.get('tables') is not None and not isinstance(part['tables'], str):
        return False
    for e in entries.values():
        if not isinstance(e, dict) or e.get('state') not in COLLATE_STATES:
            return False
        if e['state'] == 'file' and not (
                isinstance(e.get('fingerprint'), str)
                and re.fullmatch(r'[0-9a-f]{64}', e['fingerprint'])
                and type(e.get('nrules')) is int
                and isinstance(e.get('table'), str)
                and (e['nrules'] == 0) == (e['table'] == 'none')):
            return False
        if e['state'] == 'not read' and not (isinstance(e.get('why'), str)
                                             and e['why']):
            return False
    return all(isinstance(r, dict) and isinstance(r.get('locale'), str)
               for r in checks.values())


def collate_not_read(out):
    """The lines finished() writes on the sort tables, none when there is
    nothing to say: the locales measured whose table was not read, by
    reason (one that could not be measured is named under its own error);
    the tables whose controls did not pass or did not run, counted as
    tables, and named per encoding they were checked for by the locale
    checked, or the first that uses it when none was, and how many share
    it; and tables that could not be packed."""
    part, results = out['collate'], out['locales']
    lines = []
    unread = collections.defaultdict(list)
    for n, e in sorted(part['locales'].items()):
        if e['state'] == 'not read' and 'error' not in results[n]:
            unread[e['why']].append(n)
    if unread:
        total = sum(len(v) for v in unread.values())
        lines.append(filled(f'!! The sort tables (LC_COLLATE) of {total} '
                            'locale(s) could not be read, so the comparison '
                            'cannot compare them by their tables:'))
        for why, names in sorted(unread.items(), key=lambda kv: -len(kv[1])):
            listed = (', '.join(shown(x) for x in names[:LIST_LIMIT])
                      + (f', and {len(names) - LIST_LIMIT} more'
                         if len(names) > LIST_LIMIT else ''))
            lines.append(filled(f'{why}: {len(names)}: {listed}', 2, 4))
    # Every (table, encoding) a locale uses, as measure() keys its check:
    # one with no check is a table not checked, not a table that passed.
    users = collections.defaultdict(list)
    for n, e in sorted(part['locales'].items()):
        if e['state'] == 'file' and e['table'] != 'none':
            users[f'{e["table"]} {results[n].get("codeset")}'].append(n)
    bad = {k: collate_check_ok(part['checks'].get(k)) for k in users}
    bad = {k: why for k, why in bad.items() if why}

    def checked(k):
        return part['checks'].get(k, {}).get('locale') or users[k][0]
    if bad:
        tables = {k.split(' ', 1)[0] for k in bad}
        lines.append(filled(
            f'!! {len(tables)} sort table(s) (LC_COLLATE) did not pass their '
            'check against glibc\'s strxfrm, so the comparison cannot compare '
            f'by their tables the {sum(len(users[k]) for k in bad)} locale(s) '
            'that use them:'))
        for k in sorted(bad, key=checked):
            more = len(users[k]) - 1
            who = shown(checked(k)) + (f' and {more} more' if more > 0 else '')
            lines.append(filled(f'{who}: {bad[k]}', 2, 4))
    if part['tables'] is None:
        lines.append(filled(
            '!! The sort tables (LC_COLLATE) could not be packed into the '
            f'file ({part["tables_why"]}): the comparison can still tell '
            'whether each one changed, but cannot name what changed in it.'))
    return lines


CT_MAXU = (1 << 64) - 1
CT_LC_COLLATE = 3
CT_SORT_FORWARD, CT_SORT_BACKWARD, CT_SORT_POSITION = 1, 2, 4

_CT_LIBC = None


def _ct_lib():
    global _CT_LIBC
    if _CT_LIBC is None:
        lib = ctypes.CDLL('libc.so.6')
        lib.nl_langinfo_l.restype = ctypes.c_void_p
        lib.nl_langinfo_l.argtypes = [ctypes.c_int, ctypes.c_void_p]
        lib.newlocale.restype = ctypes.c_void_p
        lib.newlocale.argtypes = [ctypes.c_int, ctypes.c_char_p,
                                  ctypes.c_void_p]
        lib.freelocale.argtypes = [ctypes.c_void_p]
        lib.strxfrm.restype = ctypes.c_size_t
        lib.strxfrm.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                                ctypes.c_size_t]
        _CT_LIBC = lib
    return _CT_LIBC


def ct_item(k, loc):
    """nl_langinfo_l of item k of LC_COLLATE: the 8-byte union value
    (locale_data_value, localeinfo.h:81-86@2.28, :76-81@2.39) as an int."""
    return _ct_lib().nl_langinfo_l((CT_LC_COLLATE << 16) | k, loc) or 0


def ct_word(value):
    """The `unsigned int word` member of the union nl_langinfo_l returned
    whole: its first 4 bytes in memory, read in this machine's byte order.
    On a little-endian machine that is the low half of the value; on a
    big-endian one (s390x) the high half, where glibc wrote it
    (loadlocale.c:157-158@2.28, :219-220@2.39); the other half is malloc'd
    bytes nobody wrote."""
    raw = value.to_bytes(ctypes.sizeof(ctypes.c_void_p), sys.byteorder)
    return int.from_bytes(raw[:4], sys.byteorder)


def ct_u8(addr):
    return ctypes.c_uint8.from_address(addr).value


def ct_i32(addr):
    return ctypes.c_int32.from_address(addr).value


def ct_utf8_encode(val):
    """ld-collate.c:282-310 @2.39."""
    if val < 0x80:
        return bytes([val])
    for step in range(2, 6):
        if (val & ((0xFFFFFFFF << (5 * step + 1)) & 0xFFFFFFFF)) == 0:
            break
    buf = [0] * step
    buf[0] = (~0xff >> step) & 0xFF
    s = step - 1
    while True:
        buf[s] = 0x80 | (val & 0x3f)
        val >>= 6
        s -= 1
        if s <= 0:
            break
    buf[0] |= val
    return bytes(buf)


def ct_numbers(b):
    """The order numbers a level's weight bytes encode (inverse of
    ct_utf8_encode); raises on bytes ct_utf8_encode cannot produce."""
    out = []
    i = 0
    while i < len(b):
        c = b[i]
        if c < 0x80:
            out.append(c)
            i += 1
            continue
        n = 0
        while n < 7 and c & (0x80 >> n):
            n += 1
        if n < 2 or n > 6 or i + n > len(b):
            raise ValueError('bad weight bytes %s' % b.hex())
        v = c & (0xff >> (n + 1))
        for k in range(1, n):
            if b[i + k] & 0xC0 != 0x80:
                raise ValueError('bad weight bytes %s' % b.hex())
            v = (v << 6) | (b[i + k] & 0x3f)
        if ct_utf8_encode(v) != b[i:i + n]:
            raise ValueError('non-canonical weight bytes %s' % b.hex())
        out.append(v)
        i += n
    return out


class CollateTables:
    """The narrow tables of the LC_COLLATE of LOC (a newlocale object)."""

    def __init__(self, loc):
        self.nrules = ct_word(ct_item(0, loc))
        if self.nrules == 0:
            return
        if self.nrules > 32:
            raise ValueError('nrules %d' % self.nrules)
        self.p_rules, self.p_table, self.p_weights, self.p_extra, \
            self.p_indirect = [ct_item(k, loc) for k in range(1, 6)]
        self.table = [ct_i32(self.p_table + 4 * c) for c in range(256)]
        # HEAD[ch]: an int (direct) or the list of entries, in table order.
        self.head = [None] * 256
        extra_end = 4
        ind_max = 0
        values = set()
        nentries = 0
        for ch in range(1, 256):
            t = self.table[ch]
            if t >= 0:
                self.head[ch] = t
                values.add(t)
                continue
            off = -t
            entries = []
            while True:
                i = ct_i32(self.p_extra + off)
                off += 4
                n = ct_u8(self.p_extra + off)
                off += 1
                nentries += 1
                if nentries > 5000000:
                    raise ValueError('extra list does not end')
                if i >= 0:
                    seq = ctypes.string_at(self.p_extra + off, n)
                    off += n
                    if (1 + n) % 4:
                        off += 4 - (1 + n) % 4
                    if 0 in seq:
                        raise ValueError('NUL in a sequence')
                    entries.append((0, i, seq, n))
                    values.add(i)
                    if n == 0:
                        break
                else:
                    frm = ctypes.string_at(self.p_extra + off, n)
                    to = ctypes.string_at(self.p_extra + off + n, n)
                    off += 2 * n
                    if (1 + 2 * n) % 4:
                        off += 4 - (1 + 2 * n) % 4
                    if n == 0 or frm[:-1] != to[:-1] or frm[-1] > to[-1] \
                            or 0 in frm or 0 in to:
                        raise ValueError('range shape %r %r' % (frm, to))
                    vals = [ct_i32(self.p_indirect + 4 * (-i + k))
                            for k in range(to[-1] - frm[-1] + 1)]
                    ind_max = max(ind_max, -i + len(vals))
                    values.update(vals)
                    entries.append((1, i, frm, to, n, vals))
            extra_end = max(extra_end, off)
            self.head[ch] = entries
        self.nsets = max(v >> 24 for v in values) + 1
        self.rulesets = ctypes.string_at(self.p_rules,
                                         self.nsets * self.nrules)
        # The weights reachable from any value, read level by level.
        wend = 0
        for v in values:
            p = v & 0xFFFFFF
            for _ in range(self.nrules):
                p += 1 + ct_u8(self.p_weights + p)
            wend = max(wend, p)
        self.W = ctypes.string_at(self.p_weights, wend)
        h = hashlib.sha256()
        h.update(b'%d\n' % self.nrules)
        h.update(self.rulesets)
        h.update(ctypes.string_at(self.p_table, 1024))
        h.update(ctypes.string_at(self.p_extra, extra_end))
        h.update(ctypes.string_at(self.p_indirect, 4 * ind_max))
        h.update(self.W)
        self.digest = h.hexdigest()

    def levels(self, v):
        """The weight bytes of value v, one bytes per level."""
        W = self.W
        p = v & 0xFFFFFF
        out = []
        for _ in range(self.nrules):
            n = W[p]
            out.append(W[p + 1:p + 1 + n])
            p += 1 + n
        return out

    def rulevec(self, v):
        r = v >> 24
        return self.rulesets[r * self.nrules:(r + 1) * self.nrules]

    # --- strxfrm cached path (strxfrm_l.c:403-664, 716-738 @2.39)
    def strxfrm(self, s, fi):
        if self.nrules == 0:
            return s
        if not s:
            return b''
        W, nrules, rulesets = self.W, self.nrules, self.rulesets
        idxarr, rulearr = [], []
        p = 0
        while True:
            tmp, p = fi(p)
            rulearr.append(tmp >> 24)
            idxarr.append(tmp & 0xFFFFFF)
            if p >= len(s):
                break
        if len(idxarr) >= 4095:
            raise ValueError('uncached path')
        rulearr.append(0)
        idxmax = len(idxarr)
        dest = bytearray()
        last_needed = 0

        def take(k, withval, val):
            ln = W[idxarr[k]]
            idxarr[k] += 1
            if withval:
                if ln != 0:
                    dest.extend(ct_utf8_encode(val))
                    dest.extend(W[idxarr[k]:idxarr[k] + ln])
                    idxarr[k] += ln
                    return 1
                return val + 1
            dest.extend(W[idxarr[k]:idxarr[k] + ln])
            idxarr[k] += ln
            return val

        for pass_ in range(nrules):
            backw_stop = CT_MAXU
            rule = rulesets[rulearr[0] * nrules + pass_]
            position = rule & CT_SORT_POSITION
            last_needed = len(dest)
            val = 1
            for idxcnt in range(idxmax):
                if rule & CT_SORT_FORWARD:
                    if backw_stop != CT_MAXU:
                        backw = idxcnt
                        while backw > backw_stop:
                            backw -= 1
                            val = take(backw, position, val)
                        backw_stop = CT_MAXU
                    val = take(idxcnt, position, val)
                elif backw_stop == CT_MAXU:
                    backw_stop = idxcnt
                rule = rulesets[rulearr[idxcnt + 1] * nrules + pass_]
            if backw_stop != CT_MAXU:
                backw = idxmax - 1 if position else idxmax
                while backw > backw_stop:
                    backw -= 1
                    val = take(backw, position, val)
            dest.append(1 if pass_ + 1 < nrules else 0)
        needed = len(dest)
        if needed > 2 and needed == last_needed + 1:
            return bytes(dest[:last_needed - 1])
        return bytes(dest[:needed - 1])



def ct_elements(T):
    """Every byte sequence findidx can return a value for, with the value:
    the direct entries, each list entry, each range expanded (ranges vary in
    the last byte only, checked in CollateTables), and each list's closing
    entry, which matches the lead byte alone."""
    out = {}
    dup = 0
    for ch in range(1, 256):
        h = T.head[ch]
        if h.__class__ is int:
            out[bytes([ch])] = h
            continue
        for e in h:
            if e[0] == 0:
                seqs = [(bytes([ch]) + e[2], e[1])]
            else:
                _, i, frm, to, n, vals = e
                seqs = [(bytes([ch]) + frm[:-1] + bytes([b]),
                         vals[b - frm[-1]])
                        for b in range(frm[-1], to[-1] + 1)]
            for s, v in seqs:
                if s in out:
                    dup += 1
                else:
                    out[s] = v
    return out, dup


# ------------------------------------------------- the record of a table
def ct_varint(out, n):
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def ct_read_varint(b, i):
    n = shift = 0
    while True:
        c = b[i]
        i += 1
        n |= (c & 0x7F) << shift
        if c < 0x80:
            return n, i
        shift += 7


def ct_record(T):
    """The compact binary record of one table: nrules, rulesets, then every
    sequence glibc's findidx knows, sorted, with its rule vector and its order
    numbers per level."""
    els, _ = ct_elements(T)
    out = bytearray()
    ct_varint(out, T.nrules)
    ct_varint(out, len(T.rulesets))
    out += T.rulesets
    ct_varint(out, len(els))
    for s, v in sorted(els.items()):
        ct_varint(out, len(s))
        out += s
        out += T.rulevec(v)
        for level in T.levels(v):
            nums = ct_numbers(level)
            ct_varint(out, len(nums))
            for x in nums:
                ct_varint(out, x)
    return bytes(out)


# How an xz stream begins; a zlib stream begins with 78 (ct_unpack_all).
CT_XZ_MAGIC = b'\xfd7zXZ\x00'


def ct_pack_all(records):
    """Every record, under its digest, in one stream: xz, preset 6, the
    preset the cost was measured with (16.41), or zlib, level 6, where the
    Python measuring was built without lzma (imported here), which
    ct_unpack_all tells apart by its first bytes. Where packing fails all
    the same, the run says the tables could not be packed
    (collate_not_read)."""
    out = bytearray()
    for d in sorted(records):
        out += bytes.fromhex(d)
        ct_varint(out, len(records[d]))
        out += records[d]
    try:
        import lzma
    except ImportError:
        return zlib.compress(bytes(out), 6)
    return lzma.compress(bytes(out), preset=6)


def ct_unpack_all(raw, keep=None):
    """{digest: record} of what ct_pack_all packed; only the digests in KEEP
    where it is given, so that a comparison holds the records it names and
    no others. The stream is xz or zlib, as ct_pack_all wrote it; an xz
    one needs lzma here too."""
    if raw[:len(CT_XZ_MAGIC)] == CT_XZ_MAGIC:
        import lzma
        b = lzma.decompress(raw)
    elif raw[:1] == b'\x78':
        b = zlib.decompress(raw)
    else:
        raise ValueError('the packed tables are neither an xz nor a zlib '
                         'stream')
    out, i = {}, 0
    while i < len(b):
        d = b[i:i + 32].hex()
        n, i = ct_read_varint(b, i + 32)
        if i + n > len(b):
            raise ValueError('a record runs past the end of the tables')
        if keep is None or d in keep:
            out[d] = b[i:i + n]
        i += n
    return out


def ct_parse(rec):
    nrules, i = ct_read_varint(rec, 0)
    nr, i = ct_read_varint(rec, i)
    rulesets = rec[i:i + nr]
    i += nr
    count, i = ct_read_varint(rec, i)
    m = {}
    for _ in range(count):
        n, i = ct_read_varint(rec, i)
        s = rec[i:i + n]
        i += n
        rv = rec[i:i + nrules]
        i += nrules
        lv = []
        for _ in range(nrules):
            k, i = ct_read_varint(rec, i)
            nums = []
            for _ in range(k):
                x, i = ct_read_varint(rec, i)
                nums.append(x)
            lv.append(nums)
        m[s] = (rv, lv)
    if i != len(rec):
        raise ValueError('record has trailing bytes')
    return {'nrules': nrules, 'rulesets': rulesets, 'map': m}


# ------------------- controls 2 to 4: the record against glibc's strxfrm
def ct_real_key(b, buf=None):
    lib = _ct_lib()
    if buf is None:
        buf = ctypes.create_string_buffer(512)
    n = lib.strxfrm(buf, b, 512)
    if n < 512:
        return ctypes.string_at(buf, n)
    big = ctypes.create_string_buffer(n + 1)
    lib.strxfrm(big, b, n + 1)
    return ctypes.string_at(big, n)


class _CollateOne:
    """One element's weights, laid out as CollateTables.strxfrm reads them."""

    def __init__(self, nrules, rv, nums):
        W = bytearray()
        for level in nums:
            wb = b''.join(ct_utf8_encode(x) for x in level)
            W.append(len(wb))
            W += wb
        self.nrules, self.W, self.rulesets = nrules, bytes(W), bytes(rv)


def ct_record_check(rec):
    """The record as stored: for every sequence in it, the key strxfrm would
    give that sequence alone, built from the stored rule vector and order
    numbers, against glibc's own strxfrm of the sequence. Returns (sequences
    checked, mismatches, up to 5 examples)."""
    p = ct_parse(rec)
    buf = ctypes.create_string_buffer(512)
    bad, ex = 0, []
    for s, (rv, nums) in p['map'].items():
        mine = CollateTables.strxfrm(_CollateOne(p['nrules'], rv, nums), s,
                              lambda q, n=len(s): (0, n))
        if mine != ct_real_key(s, buf):
            bad += 1
            if len(ex) < 5:
                ex.append(s.hex())
    return len(p['map']), bad, ex


class _CollateMany:
    """Several elements' weights and rule vectors, as CollateTables.strxfrm
    reads them: element i at offset self.offs[i] with rule set i."""

    def __init__(self, nrules, elems):
        self.nrules, self.offs = nrules, []
        W = b''
        for rv, nums in elems:
            self.offs.append(len(W))
            W += _CollateOne(nrules, rv, nums).W
        self.W = W
        self.rulesets = b''.join(bytes(rv) for rv, _ in elems)


def _ct_preferred(s):
    return (not (len(s) == 1 and 0x20 < s[0] < 0x7f), len(s), s)


def _ct_wbytes(nums):
    return b''.join(ct_utf8_encode(x) for x in nums)


def _ct_commute(a, b):
    """Whether two weights give the same bytes in either order: then no
    reversal of the two can change a key."""
    x, y = _ct_wbytes(a), _ct_wbytes(b)
    return x + y == y + x


def _ct_backward_pair(p, k):
    """Two sequences read backward at level k whose weights there are not
    empty and give other bytes in the other order (None for the second when
    the record has no such pair; (None, None) when nothing is read backward
    there). If every weight read backward at k commutes with the first one,
    they are all powers of one byte string, and reversing any run of them
    changes no key."""
    m = p['map']
    back = [s for s in sorted(m, key=_ct_preferred)
            if m[s][0][k] & CT_SORT_BACKWARD and m[s][1][k]]
    if not back:
        return None, None
    za = back[0]
    zb = next((z for z in back
               if not _ct_commute(m[z][1][k], m[za][1][k])), None)
    return za, zb


def ct_references(p):
    """The elements put after each sequence: for every rule vector the
    record holds, one sequence (weights at every level if any has them;
    one-byte ASCII first, then the shortest); and for every level some rule
    vector reads backward, the two of _ct_backward_pair. Whatever weight s has
    at that level, unless it is empty or a power of the same byte string as
    every backward weight there, one of those two gives other bytes in the
    other order, so s followed by it shows the direction stored for s."""
    m = p['map']
    byrv = collections.defaultdict(list)
    for s in sorted(m, key=_ct_preferred):
        byrv[m[s][0]].append(s)
    out = []
    for rv in sorted(byrv):
        cands = byrv[rv]
        out.append(next((z for z in cands if all(m[z][1])), cands[0]))
    for k in range(p['nrules']):
        for z in _ct_backward_pair(p, k):
            if z is not None and z not in out:
                out.append(z)
    return out


def ct_surrounds(p):
    """The pairs put around each sequence: for every level some rule vector
    reads backward, the two of _ct_backward_pair, when there are two, in both
    orders (one order can be read as other sequences, as a lone lead byte
    followed by the next byte). A sequence whose weight there is empty
    shows the direction stored for it only between two such."""
    out = []
    for k in range(p['nrules']):
        za, zb = _ct_backward_pair(p, k)
        if zb is not None:
            out += [(za, zb), (zb, za)]
    return out


def _ct_segments_as(m, parts):
    """Whether glibc, which reads the longest sequence first, would read the
    bytes of PARTS as exactly those parts."""
    for i in range(len(parts)):
        rest = b''.join(parts[i:])
        if any(rest[:k] in m for k in range(len(parts[i]) + 1, len(rest) + 1)):
            return False
    return True


def ct_seq_check(m, nrules, s, stored, refs, surr, buf):
    """For one sequence s whose stored (rule vector, order numbers) are
    STORED: s followed by each reference and s between each surrounding
    pair, the key built from stored values only, against glibc's strxfrm.
    Returns (pairs checked, triples checked, mismatches, skipped, the bytes
    of the first mismatch or None)."""
    npair = ntrip = bad = skip = 0
    first = None
    cases = [((s, z), (stored, m[z])) for z in refs]
    cases += [((za, s, zb), (m[za], stored, m[zb]))
              for za, zb in surr]
    for parts, elems in cases:
        if not _ct_segments_as(m, parts):
            skip += 1
            continue
        t = b''.join(parts)
        many = _CollateMany(nrules, elems)
        bounds = []
        pos = 0
        for i, part in enumerate(parts):
            pos += len(part)
            bounds.append(((i << 24) | many.offs[i], pos))
        starts = {0: bounds[0]}
        pos = 0
        for i, part in enumerate(parts[:-1]):
            pos += len(part)
            starts[pos] = bounds[i + 1]
        mine = CollateTables.strxfrm(many, t, starts.__getitem__)
        if len(parts) == 2:
            npair += 1
        else:
            ntrip += 1
        if mine != ct_real_key(t, buf):
            bad += 1
            if first is None:
                first = t
    return npair, ntrip, bad, skip, first


def ct_pair_check(rec):
    """The record as stored, a few elements at a time: every sequence s
    followed by every reference (ct_references) and between every
    surrounding pair (ct_surrounds), each key built from the stored rule
    vectors and order numbers only, against glibc's strxfrm of the same
    bytes. One element alone cannot show whether a level is read forward
    or backward; these can. A case glibc would read as other sequences is
    skipped, and a sequence whose every case was skipped is counted apart:
    nothing checked how it is read beside others.
    Returns (pairs, triples, mismatches, skipped, sequences no case
    checked, up to 5 examples)."""
    p = ct_parse(rec)
    m = p['map']
    refs, surr = ct_references(p), ct_surrounds(p)
    buf = ctypes.create_string_buffer(512)
    npair = ntrip = bad = skip = unchecked = 0
    ex = []
    for s, stored in m.items():
        a, b, c, d, first = ct_seq_check(m, p['nrules'], s, stored, refs, surr,
                                      buf)
        npair += a
        ntrip += b
        bad += c
        skip += d
        if not a + b:
            unchecked += 1
        if first is not None and len(ex) < 5:
            ex.append(first.hex())
    return npair, ntrip, bad, skip, unchecked, ex


def libc():
    """glibc's strxfrm and strcoll, the functions PostgreSQL calls.

    Python's locale.strxfrm and locale.strcoll are wcsxfrm and wcscoll, which
    compare wide characters through tables of their own. PostgreSQL calls
    strcoll on the bytes of the database's encoding. Measured on glibc 2.34
    the two orders differ, by U+0001 in every UTF-8 locale tried. The
    argument types are declared, so that a str passed by mistake fails
    instead of reaching C as wide characters.
    """
    global LIBC
    if LIBC is None:
        lib = ctypes.CDLL(ctypes.util.find_library('c') or 'libc.so.6')
        lib.strxfrm.restype = ctypes.c_size_t
        lib.strxfrm.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t]
        lib.strcoll.restype = ctypes.c_int
        lib.strcoll.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.mbstowcs.restype = ctypes.c_size_t
        lib.mbstowcs.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t]
        LIBC = lib
    return LIBC


class Lconv(ctypes.Structure):
    """The head of glibc's struct lconv, up to frac_digits: ten strings, then
    int_frac_digits and frac_digits, each a char (locale/locale.h, in this
    order in 2.28, 2.34 and 2.39). Read as signed, as PostgreSQL reads it on
    x86_64; where char is unsigned a value past 127 differs, and cash.c
    takes every value outside 0 to 10 as 2 either way."""
    _fields_ = [(n, ctypes.c_char_p) for n in (
        'decimal_point', 'thousands_sep', 'grouping', 'int_curr_symbol',
        'currency_symbol', 'mon_decimal_point', 'mon_thousands_sep',
        'mon_grouping', 'positive_sign', 'negative_sign')] + [
        ('int_frac_digits', ctypes.c_byte), ('frac_digits', ctypes.c_byte)]


def money_digits(names):
    """{name: frac_digits, or why there is none}: the decimals PostgreSQL's
    money type keeps in each locale.

    cash.c reads frac_digits of the locale's LC_MONETARY: through
    setlocale and localeconv() up to PostgreSQL 17 (pg_locale.c), through
    nl_langinfo_l in 18 (pg_localeconv_r.c), the same data. glibc's
    localeconv() is called directly: Python's own decodes every string of
    the struct first, and failed in 86 locales on glibc 2.34 and 2.39
    (measured). What changes a stored value is this number alone.
    """
    lib = libc()
    lib.localeconv.restype = ctypes.POINTER(Lconv)
    lib.localeconv.argtypes = []
    saved = locale.setlocale(locale.LC_MONETARY)
    out = {}
    try:
        for name in names:
            try:
                locale.setlocale(locale.LC_MONETARY, name)
            except (locale.Error, ValueError) as e:
                out[name] = f'cannot be selected: {e}'
                continue
            out[name] = lib.localeconv().contents.frac_digits
    finally:
        put_back(locale.LC_MONETARY, saved)
    return out


def money_scale(digits):
    """The decimals cash.c keeps for frac_digits: outside 0 to 10 it takes 2
    (cash.c:201-202 in REL_13_23, :217-218 in REL_18_6; the same from 13 to
    18). C, POSIX and C.utf8 give 127, glibc's CHAR_MAX, and keep 2."""
    return digits if 0 <= digits <= 10 else 2


# What postgres_use() says of one category, and of the text it converts.
CATEGORY_STATES = ('accepted', 'refused', 'unknown')
TEXT_STATES = ('converts', 'fails', 'one byte', 'not checked', 'converter')
NO_CONVERTER = ('Python has no converter for their encoding, so no character '
                'of it could be built')
NO_CODESET = 'their encoding could not be read'
NO_CTYPE = 'LC_CTYPE could not be set to it'
# (size_t)-1, what mbstowcs returns for bytes it cannot convert.
NOT_CONVERTED = ctypes.c_size_t(-1).value


class NotPutBack(Exception):
    """A category of this process could not be put back as it was: what
    the process measures after that would be measured under another locale,
    so the run stops (measure())."""


def put_back(category, saved):
    """setlocale(category, saved), or NotPutBack saying why. glibc gives no
    locale back when it runs short of memory as well as when it refuses a
    name (setlocale.c, findlocale.c, 2.28 to 2.39), and saved is a name it
    accepted, so a failure here is most likely memory."""
    try:
        locale.setlocale(category, saved)
    except (locale.Error, ValueError) as e:
        names = {locale.LC_COLLATE: 'LC_COLLATE', locale.LC_CTYPE: 'LC_CTYPE',
                 locale.LC_MONETARY: 'LC_MONETARY'}
        raise NotPutBack(f'glibc could not set {names.get(category, category)} '
                         f'back to {saved!r} ({e}), as when the machine runs '
                         'short of memory') from None


def postgres_use(name):
    """What PostgreSQL does with a locale on this machine, as the calls it
    makes: {'collate', 'ctype', 'codeset', 'text'}.

    A database opens only when setlocale accepts its LC_COLLATE and its
    LC_CTYPE (CheckMyDatabase, postinit.c, REL_13_23 to REL_18_6; refused,
    it stops with "database locale is incompatible with operating system").
    Each is asked, the second whatever the first answered, as [state,
    why]: accepted, refused (setlocale gave no locale: glibc refuses the
    name, or ran short of memory, and does not say which, since a failed
    mmap of the locale archive ends in the same search of the folders as a
    name it does not have, findlocale.c and loadarchive.c in 2.39), or
    unknown (Python cannot pass the name to C at all, so glibc was not
    asked).

    Then the one thing PostgreSQL asks of LC_CTYPE that can fail outright:
    turning the database's bytes into wide characters (char2wchar, the only
    caller of mbstowcs, under upper(), lower(), initcap(), ILIKE and
    full-text search, and only in a database whose encoding has characters
    of more than one byte). glibc that cannot load the encoding's converter
    falls back to ASCII and fails on every other byte (__wcsmbs_load_conv,
    wcsmbsload.c, 2.28 to 2.39), so one character is enough: the first of
    more than one byte that Python's codec encodes (corpus_for), in byte
    order. 'text' is [converts or fails, [code point, bytes in
    hex]], ['one byte', None] when the encoding has no such character, or
    ['not checked', why]. For an encoding of CONVERTER_CODESETS it is
    ['converter', None]: the converter part measures every byte sequence
    PostgreSQL can hand glibc under such a locale, once per encoding
    (converter_part), so no character is tried here. Nothing here raises:
    a check that could not run says so. LC_COLLATE and LC_CTYPE are put
    back as they were.
    """
    out = {}
    for key, category in (('collate', locale.LC_COLLATE),
                          ('ctype', locale.LC_CTYPE)):
        saved = locale.setlocale(category)
        try:
            locale.setlocale(category, name)
            out[key] = ['accepted', None]
        except locale.Error as e:
            out[key] = ['refused', str(e) or 'refused']
        except ValueError as e:
            # A name `locale -a` printed in bytes Python cannot hand to C.
            out[key] = ['unknown', f'Python cannot pass the name to the C '
                                   f'library ({e})']
        finally:
            put_back(category, saved)
    out['codeset'] = None
    if out['ctype'][0] != 'accepted':
        out['text'] = ['not checked', NO_CTYPE]
        return out
    saved = locale.setlocale(locale.LC_CTYPE)
    try:
        locale.setlocale(locale.LC_CTYPE, name)
        out['codeset'] = locale.nl_langinfo(locale.CODESET) or None
        if out['codeset'] is None:
            out['text'] = ['not checked', NO_CODESET]
            return out
        if out['codeset'] in CONVERTER_CODESETS:
            # Measured once per encoding, over every byte sequence
            # PostgreSQL can hand glibc under such a locale (converter_part).
            out['text'] = ['converter', None]
            return out
        corpus = corpus_for(out['codeset'])
        if corpus is None:
            out['text'] = ['not checked', NO_CONVERTER]
        else:
            hit = next(((c, b) for c, b in zip(corpus[0], corpus[1])
                        if len(b) > 1), None)
            if hit is None:
                out['text'] = ['one byte', None]
            else:
                buf = (ctypes.c_wchar * (len(hit[1]) + 1))()
                r = libc().mbstowcs(buf, hit[1], len(hit[1]) + 1)
                out['text'] = ['fails' if r == NOT_CONVERTED else 'converts',
                               [hit[0], hit[1].hex()]]
    except Exception as e:
        out['text'] = ['not checked', f'checking failed: {e!r}']
    finally:
        put_back(locale.LC_CTYPE, saved)
    return out


def measure_locale(name):
    """(name, result, data, use, ctype): measure_one's answer, then
    postgres_use's, then ctype_identity's, in the same measuring process,
    where the locale's corpus is built."""
    name, result, data = measure_one(name)
    use = postgres_use(name)
    return name, result, data, use, ctype_identity(name, use)


# The character classes PostgreSQL asks glibc about, isw<class> of a wide
# character and is<class> of a byte, under upper(), lower(), initcap(),
# ILIKE, regular expressions and full-text search: nine as isw<class> by
# name, and xdigit through the full-text parser's p_iswhat, as isxdigit of a
# byte and iswxdigit of a wide character (wparser_def.c:461-469 in
# REL_13_23, :454-462 in REL_18_6). iswcntrl and
# iswblank appear nowhere in it (REL_13_23 and REL_18_6); its regular
# expressions fix [:cntrl:] and [:blank:] themselves (regc_locale.c).
CTYPE_CLASSES = ('alpha', 'upper', 'lower', 'digit', 'space', 'punct',
                 'alnum', 'print', 'graph', 'xdigit')
# 1 << LC_CTYPE, which is 0 in glibc.
LC_CTYPE_MASK = 1
# The first four bytes of a compiled LC_CTYPE: LIMAGIC (LC_CTYPE),
# locale/localeinfo.h:33-38 in 2.28, 2.34 and 2.39.
CTYPE_MAGIC = 0x20090720
# toupper, tolower and the classes, one byte each for each of the 256 bytes.
CTYPE_BYTES = (2 + len(CTYPE_CLASSES)) * 256
# What a locale's entry in the ctype part says, beside the table it uses:
# glibc refused it, Python could not pass it (both as postgres_use said), or
# its data could not be read.
CTYPE_STATES = ('table', 'refused', 'unknown', 'not checked')
CTYPE_UNREAD = ('glibc did not give its LC_CTYPE data the way glibc 2.28 to '
                '2.39 lay it out')
CTYPE_MOVED = ('its LC_CTYPE data changed while this machine was measured; '
               'measure it again')
# The identity of a compiled LC_CTYPE: its sha256, or glibc's own.
CTYPE_IDENTITY = re.compile(r'[0-9a-f]{64}|builtin')
CTYPE_FUNCTIONS = None   # glibc's LC_CTYPE functions, loaded once per process


def ctype_libc():
    """glibc with newlocale, freelocale and the functions of LC_CTYPE that
    PostgreSQL calls, their argument types declared: towupper, towlower and
    isw<class> take a wint_t, toupper, tolower and is<class> an int."""
    global CTYPE_FUNCTIONS
    if CTYPE_FUNCTIONS is None:
        lib = ctypes.CDLL(ctypes.util.find_library('c') or 'libc.so.6',
                          use_errno=True)
        lib.newlocale.restype = ctypes.c_void_p
        lib.newlocale.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p]
        lib.freelocale.restype = None
        lib.freelocale.argtypes = [ctypes.c_void_p]
        for n in ['towupper', 'towlower'] + ['isw' + c for c in CTYPE_CLASSES]:
            f = getattr(lib, n)
            f.argtypes = [ctypes.c_uint32]
            f.restype = ctypes.c_uint32 if n.startswith('tow') else ctypes.c_int
        for n in ['toupper', 'tolower'] + ['is' + c for c in CTYPE_CLASSES]:
            f = getattr(lib, n)
            f.argtypes = [ctypes.c_int]
            f.restype = ctypes.c_int
        CTYPE_FUNCTIONS = lib
    return CTYPE_FUNCTIONS


def ctype_identity(name, use):
    """[state, detail]: which LC_CTYPE data glibc loads for the locale.

    ['table', the sha256 of the data] for a compiled LC_CTYPE, whether glibc
    took it from the locale archive or from a folder, or ['table',
    'builtin'] for the one glibc carries inside itself (C and POSIX: no file,
    C-ctype.c). Two names with the same data answer every call of LC_CTYPE
    alike, so one table measured stands for both (ctype_tables). The data is
    what newlocale() loaded, read through the head of struct __locale_data
    (name, filedata, filesize; localeinfo.h:49-53 in 2.28, 2.34 and 2.39),
    the first entry of a locale_t (__locale_t.h); a compiled file starts with
    CTYPE_MAGIC, and anything else is not read as data.

    Whether glibc accepts the name is postgres_use's answer, copied for a
    name setlocale did not accept. newlocale is asked only about a name it
    did, and finds a locale by the same path (_nl_find_locale, setlocale.c:414
    and newlocale.c:169 in 2.39), but can still give none: for want of
    memory, or for a name holding ';', which it reads as a list of
    categories (newlocale.c:121-158 in 2.39). Its LC_CTYPE is then not
    checked, with the reason errno holds then, cleared before the call,
    and the run says so when it ends."""
    if use['ctype'][0] != 'accepted':
        return list(use['ctype'])
    if ctypes.sizeof(ctypes.c_void_p) != 8 or ctypes.sizeof(ctypes.c_long) != 8:
        return ['not checked', 'this machine is not 64-bit, and only the '
                               'layout of a 64-bit glibc is read']
    lib = ctype_libc()
    ctypes.set_errno(0)
    loc = lib.newlocale(LC_CTYPE_MASK, name.encode('utf-8', 'surrogateescape'),
                        None)
    if not loc:
        errno = ctypes.get_errno()
        return ['not checked', 'newlocale gave no locale for it: '
                + (os.strerror(errno) if errno else 'no reason given')]
    try:
        data = ctypes.c_void_p.from_address(loc).value
        if not data:
            return ['not checked', CTYPE_UNREAD]
        filedata = ctypes.c_void_p.from_address(data + 8).value
        size = ctypes.c_int64.from_address(data + 16).value
        if filedata is None:
            return ['table', 'builtin'] if size == 0 else ['not checked', CTYPE_UNREAD]
        if size < 4:
            return ['not checked', CTYPE_UNREAD]
        raw = ctypes.string_at(filedata, size)
        if int.from_bytes(raw[:4], sys.byteorder) != CTYPE_MAGIC:
            return ['not checked', CTYPE_UNREAD]
        return ['table', hashlib.sha256(raw).hexdigest()]
    except Exception as e:
        return ['not checked', f'reading it failed: {e!r}']
    finally:
        lib.freelocale(loc)


def ctype_tables(name):
    """(name, wide, bytes, why, identity): what glibc's LC_CTYPE functions
    answer under the locale, for every code point and for every byte, or why
    it could not be measured; and ctype_identity of the data they answered
    from, taken in this process right after setlocale loaded it (newlocale
    finds the data setlocale cached, by the same _nl_find_locale), so that
    ctype_part files the table under that data and no other.

    wide is canonical JSON: 'upper' and 'lower', the [code point, what
    towupper or towlower gives] of each code point it changes, and
    'classes', the runs of code points in each class of CTYPE_CLASSES. bytes
    is toupper, tolower and is<class> of the 256 bytes, one byte each. Both
    are asked of what a database hands glibc: wide characters or bytes.
    LC_CTYPE is put back as it was."""
    saved = locale.setlocale(locale.LC_CTYPE)
    try:
        locale.setlocale(locale.LC_CTYPE, name)
        identity = ctype_identity(name, {'ctype': ['accepted', None]})
        lib = ctype_libc()
        up = array.array(CODE_POINT, map(lib.towupper, CODEPOINTS))
        lo = array.array(CODE_POINT, map(lib.towlower, CODEPOINTS))
        # code_point_runs splits a run where CODEPOINTS skips the
        # surrogates, as the code points either side are not consecutive.
        wide = {'upper': [[c, u] for c, u in zip(CODEPOINTS, up) if u != c],
                'lower': [[c, u] for c, u in zip(CODEPOINTS, lo) if u != c],
                'classes': {k: code_point_runs(
                    [c for c, yes in zip(CODEPOINTS, map(
                        getattr(lib, 'isw' + k), CODEPOINTS)) if yes])
                    for k in CTYPE_CLASSES}}
        rows = [bytes(map(lib.toupper, range(256))),
                bytes(map(lib.tolower, range(256)))]
        rows += [bytes(map(bool, map(getattr(lib, 'is' + k), range(256))))
                 for k in CTYPE_CLASSES]
        return (name, json.dumps(wide, sort_keys=True,
                                 separators=(',', ':')).encode('ascii'),
                b''.join(rows), None, identity)
    except Exception as e:
        return name, None, None, f'measuring it failed: {e!r}', None
    finally:
        put_back(locale.LC_CTYPE, saved)


def ctype_part(identities, measure_tables):
    """The ctype part of a measurement: {'locales': each name's
    ctype_identity, 'tables': for each identity its [wide key, bytes key] or
    ['not checked', why], 'wide' and 'bytes': each table, packed, under the
    sha256 of its raw bytes (never of the packed text: zlib-ng packs the
    same bytes otherwise). measure_tables maps ctype_tables over the names
    given, one per identity, the first of its locales by name. A table
    measured on other data than its identity names (the locale changed on
    disk between the two passes) is not checked: filed under the old data,
    it would stand for rules nobody measured there."""
    members = collections.defaultdict(list)
    for name, entry in identities.items():
        if entry[0] == 'table':
            members[entry[1]].append(name)
    keys = sorted(members)
    tables, wide, byte = {}, {}, {}
    for key, (_, w, b, why, identity) in zip(keys, measure_tables(
            [min(members[k]) for k in keys])):
        if why is not None:
            tables[key] = ['not checked', why]
            continue
        if identity != ['table', key]:
            tables[key] = ['not checked', CTYPE_MOVED if identity[0] == 'table'
                           else f'its LC_CTYPE data could not be read again: '
                                f'{identity[1]}']
            continue
        wk, bk = hashlib.sha256(w).hexdigest(), hashlib.sha256(b).hexdigest()
        tables[key] = [wk, bk]
        wide.setdefault(wk, pack(w))
        byte.setdefault(bk, pack(b))
    return {'locales': dict(identities), 'tables': tables, 'wide': wide,
            'bytes': byte}


# The encodings whose bytes PostgreSQL hands to a converter glibc loads
# from a module of its own (gconv), which RHEL ships apart, in
# glibc-gconv-extra: the four EUC a database can be in (EUC_JP, EUC_KR,
# EUC_CN, EUC_TW), and the five of one byte PostgreSQL does not know, whose
# locales a database of any encoding may use (check_encoding_locale_matches,
# dbcommands.c, and chklocale.c, REL_13_23 and REL_18_6). Every other
# encoding of a glibc locale is UTF-8, of one byte in PostgreSQL (never
# converted), or one PostgreSQL allows only on the client (only a SQL_ASCII
# database, which never converts).
CONVERTER_CODESETS = ('EUC-JP', 'EUC-KR', 'GB2312', 'EUC-TW', 'TIS-620',
                      'KOI8-T', 'PT154', 'ARMSCII-8', 'GEORGIAN-PS')
# What the converter part says of an encoding: measured under one of its
# locales, no locale of it on the machine, or not checked, with why.
CONVERTER_STATES = ('measured', 'no locale', 'not checked')
# A sha256 in hex, as sequence_digest() gives it.
SHA256 = re.compile(r'[0-9a-f]{64}')
# What iconv_open said of the converter: it opens, it fails (errno), or it
# could not be asked.
ICONV_STATES = ('opens', 'fails', 'not asked')
EUC_BYTE = range(0xA1, 0xFF)
SEQUENCES = {}            # per encoding, accepted_sequences(), kept per process
SEQUENCE_DIGESTS = {}     # per encoding, sequence_digest(), kept per process
CONVERTER_FUNCTIONS = None   # glibc's iconv_open and mbrtowc, loaded once
# What iconv_open returns for a converter it cannot open, (iconv_t)-1.
NO_ICONV = ctypes.c_void_p(-1).value
# Written into the wide character before each mbrtowc: no wchar_t of glibc.
UNWRITTEN = 0xFFFFFFFF


def accepted_sequences(codeset):
    """Every character a database can hold in the encoding, as the bytes
    PostgreSQL stores, in byte order: ASCII but NUL, and what
    pg_eucjp_verifychar, pg_euckr_verifychar (EUC_CN's too) and
    pg_euctw_verifychar accept (wchar.c:1133-1267 in REL_13_23, where they
    are pg_*_verifier, and :1104-1320 in REL_18_6). For an encoding of one
    byte, every byte but NUL: a database of more than one byte per character
    hands glibc its own bytes, which the locale's converter reads one by
    one."""
    if codeset not in SEQUENCES:
        low = [bytes([b]) for b in range(1, 0x80)]
        two = [bytes([a, b]) for a in EUC_BYTE for b in EUC_BYTE]
        if codeset in ('EUC-KR', 'GB2312'):
            out = low + two
        elif codeset == 'EUC-JP':
            out = (low + two + [bytes([0x8E, b]) for b in range(0xA1, 0xE0)]
                   + [bytes([0x8F, a, b]) for a in EUC_BYTE for b in EUC_BYTE])
        elif codeset == 'EUC-TW':
            out = (low + [bytes([0x8E, p, a, b]) for p in range(0xA1, 0xA8)
                          for a in EUC_BYTE for b in EUC_BYTE]
                   + [bytes([a, b]) for a in range(0x80, 0x100)
                      if a not in (0x8E, 0x8F) for b in EUC_BYTE])
        else:
            out = [bytes([b]) for b in range(1, 0x100)]
        SEQUENCES[codeset] = sorted(out)
    return SEQUENCES[codeset]


def sequence_digest(codeset):
    """The sha256 of accepted_sequences(codeset), each in hex on a line of
    its own: a measured entry keeps it, so that a copy of this script with
    another list of sequences of the same length does not pair each value
    with another sequence's bytes."""
    if codeset not in SEQUENCE_DIGESTS:
        SEQUENCE_DIGESTS[codeset] = hashlib.sha256(b''.join(
            s.hex().encode('ascii') + b'\n'
            for s in accepted_sequences(codeset))).hexdigest()
    return SEQUENCE_DIGESTS[codeset]


def converter_libc():
    """glibc with iconv_open, iconv_close, mbrtowc and wcrtomb, their
    argument types declared."""
    global CONVERTER_FUNCTIONS
    if CONVERTER_FUNCTIONS is None:
        lib = ctypes.CDLL(ctypes.util.find_library('c') or 'libc.so.6',
                          use_errno=True)
        lib.mbrtowc.restype = ctypes.c_size_t
        lib.mbrtowc.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                ctypes.c_size_t, ctypes.c_void_p]
        lib.wcrtomb.restype = ctypes.c_size_t
        lib.wcrtomb.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                ctypes.c_void_p]
        lib.iconv_open.restype = ctypes.c_void_p
        lib.iconv_open.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.iconv_close.restype = ctypes.c_int
        lib.iconv_close.argtypes = [ctypes.c_void_p]
        CONVERTER_FUNCTIONS = lib
    return CONVERTER_FUNCTIONS


def converter_of(job):
    """(codeset, entry): what glibc's converter of codeset gives on this
    machine, job being (codeset, the locale to ask under, or None when the
    machine lists none of that encoding).

    entry is [state, iconv_open's answer, the locale, detail, the
    sequence_digest of what was measured, or None]. iconv_open
    (WCHAR_T, codeset) says whether glibc can load the converter, ['opens',
    None] or ['fails', strerror of errno, or 'no reason given' where errno
    was left 0]: without glibc-gconv-extra it fails, and
    glibc then converts every LC_CTYPE of that encoding as ASCII
    (__wcsmbs_load_conv finds the converter by the same
    __gconv_find_transform, wcsmbsload.c 2.28 to 2.39). Then, under the
    locale, mbrtowc of each of accepted_sequences, from a cleared state
    (glibc keeps the bytes of a character it has not seen whole in it,
    iconv/loop.c): detail is, packed, the code point of each whole, or 0
    where glibc refuses it (EILSEQ), what makes PostgreSQL stop with
    "invalid multibyte character for locale". Measured on collaudit8, glibc
    gives each of them whole or refuses it; where it reads one otherwise
    (in part, or as the start of a longer one), the encoding is not
    checked, with the first such sequence, as no value here says what
    PostgreSQL then does; so is one glibc reads whole without writing a
    character, which none of the nine converters does in 2.28 or 2.39
    (their BODY), as the value left from the sequence before would read as
    its own. ['no locale', answer, None, None, None] when there is no
    locale to ask under; ['not checked', answer, the locale, why, None]
    when a step failed. Nothing here raises but put_back's NotPutBack,
    which stops the run (measure()): LC_CTYPE is put back as it was."""
    codeset, name = job
    try:
        lib = converter_libc()
        opens = iconv_answer(lib, b'WCHAR_T', codeset.encode('ascii'))
    except Exception as e:
        return codeset, ['not checked', ['not asked', None], name,
                         f'asking glibc failed: {e!r}', None]
    if name is None:
        return codeset, ['no locale', opens, None, None, None]
    saved = locale.setlocale(locale.LC_CTYPE)
    try:
        locale.setlocale(locale.LC_CTYPE, name)
        read = WideReader(lib)
        got = []
        for s in accepted_sequences(codeset):
            v = read(s)
            if isinstance(v, str):
                return codeset, ['not checked', opens, name, v, None]
            got.append(v)
        return codeset, ['measured', opens, name, pack_order(got),
                         sequence_digest(codeset)]
    except Exception as e:
        return codeset, ['not checked', opens, name,
                         f'measuring it failed: {e!r}', None]
    finally:
        put_back(locale.LC_CTYPE, saved)


def iconv_answer(lib, to, frm):
    """What iconv_open(to, frm) says: ['opens', None], or ['fails',
    strerror of errno, or 'no reason given' where errno was left 0]."""
    ctypes.set_errno(0)
    handle = lib.iconv_open(to, frm)
    if handle in (None, NO_ICONV):
        errno = ctypes.get_errno()
        return ['fails', os.strerror(errno) if errno else 'no reason given']
    lib.iconv_close(handle)
    return ['opens', None]


class WideReader:
    """mbrtowc of one sequence under the LC_CTYPE in force, from a cleared
    state (glibc keeps the bytes of a character it has not seen whole in
    it, iconv/loop.c): the code point of a sequence read whole, 0 for one
    glibc refuses (EILSEQ), or, as text, how glibc read it otherwise (in
    part, as the start of a longer one, or whole without writing a
    character), which no value says."""

    def __init__(self, lib):
        self.lib = lib
        self.wc = ctypes.c_uint32()
        self.state = ctypes.create_string_buffer(16)

    def __call__(self, s):
        ctypes.memset(self.state, 0, len(self.state))
        # glibc's wchar_t holds 31 bits: a value left as written here
        # was not written by mbrtowc.
        self.wc.value = UNWRITTEN
        r = self.lib.mbrtowc(ctypes.byref(self.wc), s, len(s), self.state)
        if r == len(s) and self.wc.value != UNWRITTEN:
            return self.wc.value
        if r == NOT_CONVERTED:
            return 0
        how = ('as one character but wrote none' if r == len(s) else
               f'neither as one character nor as an error (mbrtowc '
               f'gave {ctypes.c_ssize_t(r).value})')
        return f'glibc read the bytes {spaced(s)} {how}'


def first_locales(use):
    """{codeset: the first locale by name whose encoding postgres_use read
    as it}."""
    first = {}
    for name in sorted(use):
        first.setdefault(use[name]['codeset'], name)
    return first


def converter_part(uses, mapper):
    """The converter part of a measurement: {codeset: converter_of's entry}
    for each of CONVERTER_CODESETS, asked under the first of its locales by
    name. One locale is enough: glibc picks the converter by the encoding's
    name alone, and every locale of each of the nine converted alike on
    glibc 2.28, 2.34 and 2.39 (measured, 2026-10-24). mapper maps
    converter_of over the jobs, as the pool's map does."""
    first = first_locales(uses)
    return dict(mapper(converter_of, [(cs, first.get(cs))
                                      for cs in CONVERTER_CODESETS]))


# The encodings whose conversion back from wide characters to bytes is
# measured (back_of): UTF-8 and the nine. PostgreSQL turns the wide
# characters upper(), lower() and initcap() give back into the database's
# bytes with wcstombs, or wcstombs_l, under the locale's converter
# (wchar2char: pg_locale.c:2002 in REL_13_23, :3082 in REL_17_6,
# pg_locale_libc.c:888 in REL_18_6).
BACK_CODESETS = ('UTF-8',) + CONVERTER_CODESETS
# The characters converted back, each on its own: every one a UTF-8
# database can hold, which covers every one the nine converters give.
BACK_POINTS = CODEPOINTS
POINT_DIGESTS = {}     # sha256 of BACK_POINTS, kept per process
# The most bytes a character is given here. glibc's MB_LEN_MAX
# (include/limits.h:32, 2.28 and 2.39): wcrtomb writes at most the
# locale's MB_CUR_MAX on 2.28, 6 at most in its charmaps, and at most
# MB_LEN_MAX on 2.39 (wcsmbs/wcrtomb.c).
MB_LEN_MAX = 16
# In a packed back table, the length that marks a character wcrtomb refused.
REFUSED_MARK = 0xFF


def points_digest():
    """The sha256 of BACK_POINTS in UTF-8: a measured entry of the back part
    or of UTF-8's forward part keeps it, so that a copy of this script with
    another list of characters does not pair a value with another
    character."""
    if 'points' not in POINT_DIGESTS:
        POINT_DIGESTS['points'] = hashlib.sha256(
            ''.join(map(chr, BACK_POINTS)).encode('utf-8')).hexdigest()
    return POINT_DIGESTS['points']


def varint(out, n):
    """n >= 0 appended to out, seven bits a byte, the high bit set on all
    but the last."""
    while n > 0x7F:
        out.append(n & 0x7F | 0x80)
        n >>= 7
    out.append(n)


def back_reference(codeset, c):
    """What a converter of codeset that needs no record gives for c: its
    UTF-8 for UTF-8, a refusal (None) for the nine. A packed back table
    holds only the characters that differ from it."""
    return chr(c).encode('utf-8') if codeset == 'UTF-8' else None


def back_of(job):
    """(codeset, entry): what glibc gives converting each character of
    BACK_POINTS back to the bytes of codeset on this machine, job being
    (codeset, the locale to ask under, or None when the machine lists none
    of that encoding).

    entry is [state, iconv_open's answer, the locale, detail, the
    points_digest of what was measured, or None], as converter_of's, with
    iconv_open asked the other way, (codeset, WCHAR_T). Under the locale,
    wcrtomb of each character from a cleared state gives its bytes, no
    bytes without an error, or a refusal (EILSEQ). No bytes is not a
    refusal: glibc's converters drop the 128 tag characters, U+E0000 to
    U+E007F (iconv/loop.c:267-274 in 2.28, :196-203 in 2.39), and the nine
    gave none for them on 2.28-251.el8_10.40, 2.34-283 and 2.39-145
    (measured). detail is, packed, each character whose answer is not
    back_reference's, with its answer. A count of bytes past MB_LEN_MAX,
    which glibc does not give, leaves the encoding not checked, naming
    the character. On 2.28 wcrtomb stops at the locale's MB_CUR_MAX and
    gives what it wrote, which glibc's own comment says a character never
    passes (wcsmbs/wcrtomb.c); the longest answers measured on the three
    fixtures are of their charmap's mb_cur_max."""
    codeset, name = job
    try:
        lib = converter_libc()
        opens = iconv_answer(lib, codeset.encode('ascii'), b'WCHAR_T')
    except Exception as e:
        return codeset, ['not checked', ['not asked', None], name,
                         f'asking glibc failed: {e!r}', None]
    if name is None:
        return codeset, ['no locale', opens, None, None, None]
    saved = locale.setlocale(locale.LC_CTYPE)
    try:
        locale.setlocale(locale.LC_CTYPE, name)
        buf = ctypes.create_string_buffer(MB_LEN_MAX)
        state = ctypes.create_string_buffer(16)
        out, prev = bytearray(), 0
        for c in BACK_POINTS:
            ctypes.memset(state, 0, len(state))
            r = lib.wcrtomb(buf, c, state)
            if r == NOT_CONVERTED:
                got = None
            elif r <= MB_LEN_MAX:
                got = buf.raw[:r]
            else:
                return codeset, ['not checked', opens, name,
                                 f'glibc gave {r} bytes for U+{c:04X}, more '
                                 f'than a character can have', None]
            if got != back_reference(codeset, c):
                varint(out, c - prev)
                prev = c
                if got is None:
                    out.append(REFUSED_MARK)
                else:
                    out.append(len(got))
                    out += got
        return codeset, ['measured', opens, name, pack(bytes(out)),
                         points_digest()]
    except Exception as e:
        return codeset, ['not checked', opens, name,
                         f'measuring it failed: {e!r}', None]
    finally:
        put_back(locale.LC_CTYPE, saved)


def utf8_forward_of(name):
    """What glibc's converter of UTF-8 gives for the UTF-8 of each
    character of BACK_POINTS, under the locale name (None when the machine
    lists no UTF-8 locale): an entry as converter_of's, iconv_open asked as
    (WCHAR_T, UTF-8), and detail, packed, each character mbrtowc does not
    read as itself, with what it gave (0 for a refusal). The nine are read
    over every sequence a database holds (converter_of); a UTF8 database
    holds the UTF-8 of a character of BACK_POINTS and nothing else
    (pg_utf8_islegal refuses the surrogates, what follows U+10FFFF and any
    longer form, wchar.c:1478-1530 in REL_13_23, and a text value holds no
    NUL)."""
    try:
        lib = converter_libc()
        opens = iconv_answer(lib, b'WCHAR_T', b'UTF-8')
    except Exception as e:
        return ['not checked', ['not asked', None], name,
                f'asking glibc failed: {e!r}', None]
    if name is None:
        return ['no locale', opens, None, None, None]
    saved = locale.setlocale(locale.LC_CTYPE)
    try:
        locale.setlocale(locale.LC_CTYPE, name)
        read = WideReader(lib)
        out, prev = bytearray(), 0
        for c in BACK_POINTS:
            v = read(chr(c).encode('utf-8'))
            if isinstance(v, str):
                return ['not checked', opens, name, v, None]
            if v != c:
                varint(out, c - prev)
                prev = c
                varint(out, v)
        return ['measured', opens, name, pack(bytes(out)), points_digest()]
    except Exception as e:
        return ['not checked', opens, name, f'measuring it failed: {e!r}', None]
    finally:
        put_back(locale.LC_CTYPE, saved)


def round_trip_of(job):
    """back_of(job[1:]), or utf8_forward_of(job[2]) for job[0] 'forward':
    one function, so that the pool runs the eleven at once."""
    if job[0] == 'forward':
        return 'forward', utf8_forward_of(job[2])
    return back_of(job[1:])


def round_trip_parts(uses, mapper):
    """(UTF-8's forward part, the back part {codeset: back_of's entry} for
    each of BACK_CODESETS), each asked under the first locale of its
    encoding by name, as converter_part. mapper maps round_trip_of over the
    jobs, as the pool's map does."""
    first = first_locales(uses)
    jobs = [('forward', 'UTF-8', first.get('UTF-8'))] + [
        ('back', cs, first.get(cs)) for cs in BACK_CODESETS]
    got = dict(mapper(round_trip_of, jobs))
    forward = got.pop('forward')
    return forward, got


# The names a PostgreSQL process has in /proc/PID/comm: the program's, which
# PostgreSQL never changes (its one prctl is PR_SET_PDEATHSIG; pmsignal.c),
# and postmaster, the link PostgreSQL 15 and earlier install beside it.
POSTGRES_NAMES = (b'postgres', b'postmaster')
# The C library in a line of /proc/PID/maps: libc.so.6 on glibc 2.34 and
# later, libc-2.28.so on 2.28 (measured on the three fixtures). The kernel
# ends the path with " (deleted)" once the file was replaced, as a glibc
# update replaces it; what comes before that must end the libc's name, or
# libc.so.6.old or libcrypto would count.
LIBC_PATH = re.compile(rb'/libc(?:-[0-9.]+)?\.so(?:\.[0-9]+)*$')
DELETED = b' (deleted)'


def hidden_processes(proc='/proc', mounts='/proc/mounts'):
    """Why /proc may hide other users' processes from this one, or None.

    Under hidepid an ordinary user lists none of them: measured on Rocky 9,
    a user saw no postgres process at all, where without it the same user
    sees every one and cannot read their maps. Seeing none would then read
    as "no PostgreSQL runs here".
    """
    try:
        with open(mounts, 'rb') as f:
            lines = f.read().split(b'\n')
    except OSError as e:
        return (f'{mounts} could not be read ({e.strerror}), so whether /proc '
                'hides other users\' processes is not known')
    found = None
    for line in lines:
        fields = line.split()
        if (len(fields) > 3 and fields[2] == b'proc'
                and fields[1] == proc.encode()):
            found = fields[3]     # the last mount over /proc is the one seen
    if found is None:
        return f'{mounts} lists no proc file system mounted on {proc}'
    hide = [o for o in found.split(b',') if o.startswith(b'hidepid=')
            and o not in (b'hidepid=0', b'hidepid=off')]
    if hide:
        return (f'{proc} is mounted with {hide[-1].decode("ascii", "replace")}, '
                'which hides other users\' processes')
    return None


def libc_lines(maps):
    """[(path, device, inode, deleted)] of the C library lines of a
    /proc/PID/maps text: libc.so.6 on glibc 2.34 and later, libc-2.28.so on
    2.28. The kernel ends the path with " (deleted)" once the file was
    replaced, as a glibc update replaces it."""
    out = []
    for line in maps.split(b'\n'):
        fields = line.split(None, 5)
        if len(fields) != 6:
            continue
        name, deleted = fields[5], fields[5].endswith(DELETED)
        if deleted:
            name = name[:-len(DELETED)]
        if LIBC_PATH.search(name):
            out.append((fields[5].decode('utf-8', 'surrogateescape'),
                        fields[3], fields[4], deleted))
    return out


def postgres_libc(proc='/proc', mounts='/proc/mounts', euid=None):
    """Which PostgreSQL processes of this machine do not run the C library
    this process measured with.

    Two ways, both measured. A glibc update replaces the file, and a process
    started before it keeps the old one, as does every process it forks
    (Rocky 9, glibc 2.34-83 to 2.34-283 with the postmaster running: every
    postgres process mapped "libc.so.6 (deleted)" until the restart). And a
    PostgreSQL in a container runs the container's C library, another file
    that was never deleted (false-negative-reviewer, round 1, measured on a
    host whose containers mapped twelve such files). So a process is clean
    only when it maps the very file this process does, by device and inode
    in /proc/PID/maps.

    Only root and the user PostgreSQL runs as can read a postgres process's
    maps. Every way of not knowing is said: a process whose maps could not
    be read or show no C library, a process whose name could not be read,
    this process's own C library not found, and a /proc that hides other
    users' processes. None of them reads as "none", and finding no postgres
    process at all is said too, by the outputs. This process's own C library
    deleted means glibc was replaced while it measured ('replaced'), which
    the outputs say voids what was measured (measured on Rocky 9: a process
    loaded before an update). A process whose maps read empty runs no code,
    a zombie or one exiting (measured: 0 bytes), and is passed over.
    """
    out = {'looked_for': [n.decode('ascii') for n in POSTGRES_NAMES],
           'processes': 0, 'stale': [], 'other': [], 'unreadable': 0,
           'no_libc': 0, 'unnamed': 0, 'not_checked': None,
           'replaced': False}
    try:
        pids = sorted(int(p) for p in os.listdir(proc) if p.isdigit())
    except OSError as e:
        out['not_checked'] = f'{proc} could not be read ({e.strerror})'
        return out
    why = []
    # This process's own C library, the one strcoll ran from, deleted or
    # not: a glibc update while it measured deletes it, and a process that
    # maps that very file runs what was measured.
    try:
        with open(f'{proc}/self/maps', 'rb') as f:
            mine = libc_lines(f.read())
    except OSError:
        mine = []
    own = {(dev, ino) for _, dev, ino, _ in mine}
    out['replaced'] = any(deleted for _, _, _, deleted in mine)
    if not own:
        why.append(f'the C library this process measured with is not in '
                   f'{proc}/self/maps')
    if (os.geteuid() if euid is None else euid) != 0:
        hidden = hidden_processes(proc, mounts)
        if hidden:
            why.append(hidden)
    out['not_checked'] = '; '.join(why) or None
    for pid in pids:
        try:
            with open(f'{proc}/{pid}/comm', 'rb') as f:
                comm = f.read().rstrip(b'\n')
        except (FileNotFoundError, ProcessLookupError):
            continue        # it ended between the listing and now
        except OSError:
            out['unnamed'] += 1
            continue
        if comm not in POSTGRES_NAMES:
            continue
        try:
            with open(f'{proc}/{pid}/maps', 'rb') as f:
                maps = f.read()
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            out['processes'] += 1
            out['unreadable'] += 1
            continue
        if not maps:
            continue        # no memory left to map: a zombie, or exiting
        out['processes'] += 1
        found = libc_lines(maps)
        gone = [p for p, dev, ino, deleted in found
                if deleted and (dev, ino) not in own]
        elsewhere = [p for p, dev, ino, deleted in found
                     if not deleted and own and (dev, ino) not in own]
        if not found:
            out['no_libc'] += 1
        elif gone:
            out['stale'].append([pid, gone[0]])
        elif elsewhere:
            out['other'].append([pid, elsewhere[0]])
    return out


def control_fingerprint():
    """What C and POSIX measure on every glibc: (order, pairs, probes).

    Both are the locale glibc carries inside itself (findlocale.c, from
    2.12 to 2.39), with no levels, so strcoll is strcmp (strcoll_l.c, the
    same versions), and its encoding has one byte per character, so the
    255 bytes are measured (stored_strings): every byte in byte order,
    every neighbour told apart as a different letter, the first pair of
    letters as the letters' pair and none for accents or case, which the C
    locale's 127 characters cannot spell. A machine whose C differs did not
    measure what this script means to measure, and nothing it measured can
    be trusted.
    """
    a, b = CANDIDATES[0][0]
    probes = f'{ord(a):X}.{ord(b):X}> ? ?'
    told = bytes([3 << 3 | 3 << 5]) * (len(ONE_BYTE_STRINGS) - 1)
    return (order_digest(ONE_BYTE_STRINGS),
            hashlib.sha256(probes.encode('utf-8') + b'\n' + told).hexdigest(),
            probes)


def order_digest(strings):
    """The digest of an order: each string in its place, as its length in
    one byte and then its bytes, so that no two orders read alike."""
    return hashlib.sha256(b''.join(bytes([len(s)]) + s for s in strings)).hexdigest()


def strings_digest(strings):
    """The digest of a list of strings, each in hex on a line of its own, as
    sequence_digest() takes it."""
    return hashlib.sha256(('\n'.join(map(bytes.hex, strings)) + '\n')
                          .encode('ascii') if strings else b'').hexdigest()


def string_number(s):
    """A string of one to four bytes, none of them NUL, as a number: its bytes
    left-aligned in four. Numbers keep the strings' byte order."""
    if not 1 <= len(s) <= 4 or 0 in s:
        raise ValueError(f'{s.hex()} is not a string of one to four bytes '
                         'without NUL')
    return int.from_bytes(s.ljust(4, b'\0'), 'big')


def pack_strings(strings):
    """A list of strings in byte order, packed as pack_order packs an order:
    most strings of a list follow one another, so the steps repeat. Each is
    checked as string_number() checks one, the whole list at once."""
    if strings and (max(map(len, strings)) > 4 or min(map(len, strings)) < 1
                    or b'\0' in b''.join(strings)):
        bad = next(s for s in strings if not 1 <= len(s) <= 4 or 0 in s)
        string_number(bad)
    return pack_order([int.from_bytes(s.ljust(4, b'\0'), 'big') for s in strings])


def unpack_strings(raw):
    """pack_strings' list back from its decompressed bytes, or None when it is
    not a list of distinct strings of one to four bytes without NUL, in byte
    order: numbers that rise from above 0 to below 2**32, none of them a
    string with a NUL inside (one at its end is the padding)."""
    numbers = unpack_order(raw)
    if (not numbers or numbers[0] <= 0 or numbers[-1] >= 1 << 32
            or not all(map(operator.lt, numbers, numbers[1:]))):
        return None
    strings = [v.to_bytes(4, 'big').rstrip(b'\0') for v in numbers]
    if b'\0' in b''.join(strings):
        return None
    return strings


# A string's length as one byte, as order_digest() frames each string.
FRAMES = [bytes([n]) for n in range(5)]


CHARMAP_STRINGS = {}   # per encoding, charmap_only()'s answer


def charmap_only(codeset):
    """CHARMAP_ONLY's sequences of an encoding, in byte order; [] for an
    encoding it has none of."""
    if codeset not in CHARMAP_STRINGS:
        packed = CHARMAP_ONLY.get(codeset)
        CHARMAP_STRINGS[codeset] = (
            [] if packed is None else unpack_strings(zlib.decompress(
                base64.b64decode(''.join(packed)))))
    return CHARMAP_STRINGS[codeset]


def stored_strings(codeset, mb_cur_max):
    """(strings, digest, packed) of what a database can hold with a locale of
    this encoding: the sequences its charmap, PostgreSQL or Python's codec
    reads as one character, and the lone bytes, in byte order; None when it
    cannot be built. This is the one place that decides what
    is measured.

    UTF-8: the UTF-8 of every scalar value but NUL, the lone bytes 80 to FF
    (LONE_BYTES) and CHARMAP_ONLY's UTF-8. EUC-JP, EUC-KR, GB2312 and
    EUC-TW: what PostgreSQL accepts in a database of that encoding
    (accepted_sequences), the lone bytes and CHARMAP_ONLY's. One byte per
    character (MB_CUR_MAX 1, C and the locales of an encoding PostgreSQL
    does not know among them): every byte but NUL. Another encoding of more
    than one byte (on RHEL, BIG5, BIG5-HKSCS, GBK and GB18030, which
    PostgreSQL allows only on the client): what Python's codec encodes
    (corpus_for), the lone bytes and CHARMAP_ONLY's; None, with why
    (unstored), when Python has no codec for it or CHARMAP_ONLY has no list
    of its charmap, since the codec alone can lack what glibc reads as a
    character (EUC-JISX0213: AE A1). Byte order, because the sort that
    follows is stable and PostgreSQL breaks a strcoll tie by the bytes, so
    equal strings end up in PostgreSQL's order.
    """
    if codeset == 'UTF-8':
        key = codeset
    elif codeset in EUC_CODESETS:
        key = codeset
    elif mb_cur_max == 1:
        key = 'one byte'
    else:
        key = codeset
    if key not in STRINGS:
        if key == 'UTF-8':
            utf8 = (UTF8_BYTES if UTF8_BYTES is not None
                    else [chr(c).encode('utf-8') for c in CODEPOINTS])
            strings = utf8 + LONE_BYTES + charmap_only(codeset)
        elif key in EUC_CODESETS:
            strings = accepted_sequences(key) + LONE_BYTES + charmap_only(key)
        elif key == 'one byte':
            strings = ONE_BYTE_STRINGS
        else:
            corpus = corpus_for(codeset)
            if corpus is None or codeset not in CHARMAP_ONLY:
                STRINGS[key] = None
                return None
            strings = corpus[1] + LONE_BYTES + charmap_only(codeset)
        strings = sorted(set(strings))
        STRINGS[key] = (strings, strings_digest(strings), pack_strings(strings))
    return STRINGS[key]


def unstored(codeset):
    """Why stored_strings() gives None for an encoding of more than one
    byte."""
    if corpus_for(codeset) is None:
        return (f'Python has no converter for {codeset}, the encoding of '
                'this locale, so the bytes PostgreSQL would compare cannot '
                'be built')
    return (f'its encoding, {codeset}, is not among those whose character '
            'sets this script lists the sequences of (CHARMAP_ONLY), so the '
            'strings PostgreSQL would compare cannot all be built')


def corpus_for(codeset):
    """(code points, their bytes, digest) of the characters Python's codec
    encodes in this encoding, in byte order; None when Python has no
    converter for it. stored_strings() takes the strings of an encoding of
    more than one byte that PostgreSQL allows only on the client from it,
    postgres_use() its first character of more than one byte.

    A character Python's codec cannot encode is left out, and so is a
    sequence it would build for one the encoding lacks (below). The digest
    covers each character and the bytes it was measured as.
    """
    try:
        codec = codecs.lookup(codeset).name
    except LookupError:
        return None
    if codec not in CORPORA:
        if codec == 'utf-8' and UTF8_BYTES is not None:
            pairs = list(zip(UTF8_BYTES, CODEPOINTS))   # already in byte order
        else:
            # One character of the encoding each: at most four bytes, and
            # bytes that decode to the character itself, or that Python
            # cannot decode and no other character encodes to. Not a sequence
            # Python builds for a character the encoding lacks (EUC-KR: the
            # 8,822 Hangul syllables outside KS X 1001, eight bytes each), nor
            # another character's bytes under a second name (EUC-JP: U+00A5
            # and U+203E encode to the bytes of '\' and '~'). U+3164 HANGUL
            # FILLER is the case the second clause keeps: glibc's EUC-KR has
            # it as A4 D4, which Python reads as the start of an eight-byte
            # sequence and will not decode alone.
            encoded = []
            for c in CODEPOINTS:
                try:
                    b = chr(c).encode(codec)
                except UnicodeError:
                    continue
                if len(b) <= 4:
                    encoded.append((b, c))
            count = collections.Counter(b for b, c in encoded)
            pairs = []
            for b, c in encoded:
                try:
                    keep = b.decode(codec) == chr(c)
                except UnicodeError:
                    keep = count[b] == 1
                if keep:
                    pairs.append((b, c))
            pairs.sort()
        cps = [c for b, c in pairs]
        CORPORA[codec] = (cps, [b for b, c in pairs], corpus_id(pairs))
    return CORPORA[codec]


def corpus_id(pairs):
    """A digest of (bytes, code point) pairs: each code point with the bytes it
    was measured as, in code point order."""
    h = hashlib.sha256()
    for b, c in sorted(pairs, key=lambda pair: pair[1]):
        h.update(b'%X:%s\n' % (c, b.hex().encode('ascii')))
    return h.hexdigest()


def codeset_of(name, with_width=False):
    """The locale's encoding as glibc names it ('UTF-8', 'ISO-8859-1'), or None.
    With with_width, (encoding, MB_CUR_MAX), the most bytes glibc reads as
    one character under it, either None where it could not be read.

    PostgreSQL compares a database's bytes, most often in the locale's own
    encoding (where else it may use the locale: postgres_reach), and gives
    the locale other names too (see
    postgres_names). So the encoding decides what is measured and which of a
    reader's names a change applies to. None means it could not be read.
    """
    saved = locale.setlocale(locale.LC_CTYPE)
    width = None
    try:
        locale.setlocale(locale.LC_CTYPE, name)
        codeset = locale.nl_langinfo(locale.CODESET) or None
        if with_width:
            # MB_CUR_MAX, a macro of glibc's stdlib.h that calls this.
            mb = libc().__ctype_get_mb_cur_max
            mb.restype, mb.argtypes = ctypes.c_size_t, []
            width = mb() or None
    except (locale.Error, ValueError, AttributeError):
        return (None, None) if with_width else None
    finally:
        put_back(locale.LC_CTYPE, saved)
    return (codeset, width) if with_width else codeset


def encoder(codeset):
    """How a candidate pair's text becomes the locale's bytes: Python's codec
    of the encoding, or, where Python has none, ASCII alone, which is the
    bytes 01 to 7F of the three such encodings of the fixtures' locales
    (tests/test_known_answers.py reads them in glibc's charmaps). In another
    such encoding the pair is still only a pair of bytes that strcoll tells
    apart at its level, kept as bytes. Raises UnicodeError for text it
    cannot encode."""
    try:
        codec = codecs.lookup(codeset).name
    except LookupError:
        codec = 'ascii'
    return lambda text: text.encode(codec)


# What apart() puts between a neighbour and the pair that measures a level,
# so that glibc reads each as itself. In every charmap of glibc 2.28, 2.34
# and 2.39 that a locale uses, byte 01 is U+0001 and never a byte after the
# first of a sequence, and no locale names it in a collating element, so no
# character and no contraction is read across it.
#
# Two bytes, not one. strcoll reads a run of elements compared from the end
# at a level and, when an element compared forward follows, skips the next
# to last of the run (get_next_seq, strcoll_l.c:144-170, alike in 2.28, 2.34
# and 2.39). U+0001 and the combining marks are both in <SPECIAL>, compared
# from the end at level 2 (iso14651_t1_common:54827), so one 01 after a mark
# made the mark the one skipped, and its accent was not compared: measured
# on the three RHEL builds, e + U+0301 against e + U+0300 answered as if they
# differed by less than case. With two, the one skipped is the first 01,
# which weighs nothing there.
#
# U+0001 is not ignored everywhere: ja_JP, ko_KR, ar_SA and POSIX give it a
# weight of its own. Measured on the three RHEL fixtures, every told-apart
# answer of every locale then agrees with the level at which glibc's own
# strxfrm keys of the two neighbours differ, save where the weights of one
# are the start of the other's, where the pair's weights decide either way.
SEPARATOR = b'\x01\x01'


def apart(strcoll, probe, x, y):
    """sign() of strcoll on x and y each with the probe's pair beside them,
    SEPARATOR between: x+hi against y+lo, or hi+x against lo+y where the
    level is compared from the end."""
    lo, hi, prepend = probe
    if prepend:
        return sign(strcoll(hi + SEPARATOR + x, lo + SEPARATOR + y))
    return sign(strcoll(x + SEPARATOR + hi, y + SEPARATOR + lo))


def first_level(key, a, b):
    """The first of glibc's levels at which a and b differ, read from their
    strxfrm keys (key): 0, 1 or 2, 3 for any level after those, None where
    the keys are equal.

    A key holds each level's weights followed by byte 01, and no weight of a
    level without `position` holds 00 or 01 (output_weight and utf8_encode in
    ld-collate.c@2.39, order numbers from 2). No locale of glibc 2.28, 2.34
    or 2.39 puts `position` on any of its first three levels, so the first
    three cuts are those levels' ends.
    """
    pa = key(a).split(b'\x01', 3)
    pb = key(b).split(b'\x01', 3)
    pa += [b''] * (4 - len(pa))
    pb += [b''] * (4 - len(pb))
    return next((k for k in range(4) if pa[k] != pb[k]), None)


def tells_itself(strcoll, key, probe):
    """Whether a pair (lo, hi, prepend), put beside itself as apart() puts
    it, sorts lo's side first, and glibc decides that at the level at which
    lo and hi themselves differ.

    The second half refuses a pair that only some later level tells apart
    there. In km_KH, U+0005 and U+17CE differ at level 2, but U+0005 weighs
    nothing at levels 1 to 3, so the two strings beside each other hold the
    same weights there in either order, and only the separator's own weight
    at level 4 parted them: taken as the accent pair, it called ASCII and
    Khmer digits apart by less than an accent (measured, 2.28, 2.34, 2.39).
    """
    lo, hi, prepend = probe
    if apart(strcoll, probe, lo, hi) != 0:
        return False
    a, b = ((hi + SEPARATOR + lo, lo + SEPARATOR + hi) if prepend
            else (lo + SEPARATOR + hi, hi + SEPARATOR + lo))
    own = first_level(key, lo, hi)
    return own is not None and first_level(key, a, b) == own


def told_records(data, order, plan, strcoll):
    """(told-apart record, neighbour pairs strcoll puts the other way round):
    one strcoll per neighbour pair and one per pair of each level that has
    one, in one walk."""
    disagree = 0
    told_apart = bytearray(len(order) - 1)
    for i in range(len(order) - 1):
        x, y = data[order[i]], data[order[i + 1]]
        r = strcoll(x, y)
        if r > 0 or (r == 0 and x > y):
            disagree += 1
        # Whether strcoll calls the neighbours equal: where it does, the
        # bytes decide, and a tie that later becomes an order moves strings
        # of more than one letter even where no string moves.
        v = 1 if r == 0 else 0
        # x+hi against y+lo: when x and y differ at least as strongly as lo
        # and hi do (different letters against an accent, say), x decides and
        # x+hi sorts first; when they differ more weakly, y+lo sorts first.
        # Where the level is compared from the end, hi+x against lo+y. The
        # answer is kept as strcoll gave it, equal included, so that nothing
        # here depends on a tie-break.
        for shift, probe in plan:
            if probe is None:
                v |= 3 << shift
            else:
                v |= apart(strcoll, probe, x, y) << shift
        told_apart[i] = v
    return told_apart, disagree


def measured(codeset, mb_cur_max):
    strings = stored_strings(codeset, mb_cur_max)
    if strings is None:
        return {'error': f'cannot be measured: {unstored(codeset)}'}, None
    data, corpus_digest_, packed_strings = strings
    lib = libc()
    strcoll, strxfrm = lib.strcoll, lib.strxfrm
    buf = ctypes.create_string_buffer(512)

    def key(b):
        n = strxfrm(buf, b, 512)
        if n < 512:
            return ctypes.string_at(buf, n)
        big = ctypes.create_string_buffer(n + 1)
        strxfrm(big, b, n + 1)
        return ctypes.string_at(big, n)

    keys = [key(b) for b in data]
    # The sort is stable and the strings are in byte order, so strings with
    # equal keys stay in the order PostgreSQL's tie-break gives them.
    order = sorted(range(len(data)), key=keys.__getitem__)
    del keys

    # The pairs that tell letters, accents and case apart in this locale; a
    # level without one is recorded as not built (3).
    probes = choose_probes(encoder(codeset), strcoll, key)
    plan = [(1 + 2 * k, p) for k, p in enumerate(probes)]

    # strxfrm is a shortcut to the sort; PostgreSQL compares with strcoll.
    # Every neighbour is checked with strcoll, and since strcoll is a
    # transitive order, neighbours that agree mean the whole order is
    # strcoll's. Where some do not, the strings are sorted with strcoll
    # itself, its ties broken by the bytes as PostgreSQL breaks them, and
    # checked again.
    told_apart, disagree = told_records(data, order, plan, strcoll)
    if disagree:
        def by_strcoll(i, j):
            r = strcoll(data[i], data[j])
            return r if r else (data[i] > data[j]) - (data[i] < data[j])
        order = sorted(range(len(data)), key=functools.cmp_to_key(by_strcoll))
        told_apart, disagree = told_records(data, order, plan, strcoll)
        if disagree:
            return {'error': f'strcoll puts {disagree} neighbouring pair(s) of '
                             'its own order the other way round, so it gives no '
                             'one order to measure'}, None

    # A level no candidate measured is looked for among the neighbours
    # themselves, and measured with the pair found there.
    for k, probe in enumerate(probes):
        if probe is None:
            probes[k] = derived_probe(k, probes, told_apart, data, order,
                                      strcoll, key)
            if isinstance(probes[k], tuple):
                shift, keep = 1 + 2 * k, ~(3 << (1 + 2 * k)) & 0xFF
                for i in range(len(order) - 1):
                    x, y = data[order[i]], data[order[i + 1]]
                    told_apart[i] = ((told_apart[i] & keep)
                                     | (apart(strcoll, probes[k], x, y)
                                        << shift))

    told_apart = bytes(told_apart)
    # Which pairs measured it goes into the digest: pairs chosen differently
    # on two machines mean those very pairs are told apart differently, which
    # is a change of its own.
    # Bytes in hex, so that a pair taken from the neighbours (a space, a '<')
    # cannot be misread.
    spec = ' '.join('?' if p is None else 'none' if p is ABSENT
                    else f'{p[0].hex().upper()}.{p[1].hex().upper()}'
                    + ('<' if p[2] else '>')
                    for p in probes)
    return ({'order': order_digest([data[i] for i in order]),
             'pairs': hashlib.sha256(spec.encode('utf-8') + b'\n' + told_apart)
             .hexdigest(),
             'chars': len(order), 'corpus': corpus_digest_, 'probes': spec,
             'partly': unclassified(probes, told_apart)},
            {'order': pack_order(order), 'pairs': pack(told_apart),
             'strings': packed_strings})


def choose_probes(encode, strcoll, key):
    """For each level, (lo bytes, hi bytes, prepend), or None.

    A candidate measures a level in this locale when the pairs chosen for the
    stronger levels do not tell its two characters apart, and when, put
    against itself, it tells them apart. That second test also finds the
    direction: where a level is compared from the end of the string, as
    accents are in fr_CA, the probe only works in front of the character, so
    it goes there (prepend), and that test has to be decided at the level
    at which the two differ (tells_itself). A candidate encode() cannot
    spell is skipped.
    """
    chosen = []
    for level in CANDIDATES:
        pick = None
        for p, q in level:
            try:
                pb, qb = encode(p), encode(q)
            except UnicodeError:
                continue
            r = strcoll(pb, qb)
            if r == 0:
                continue
            lob, hib = (pb, qb) if r < 0 else (qb, pb)
            if any(apart(strcoll, c, lob, hib) == 0 for c in chosen if c):
                continue      # a stronger level already tells them apart
            for prepend in (False, True):
                if tells_itself(strcoll, key, (lob, hib, prepend)):
                    pick = (lob, hib, prepend)
                    break
            if pick:
                break
        chosen.append(pick)
    return chosen


def derived_probe(k, probes, told_apart, data, order, strcoll, key):
    """A pair of neighbours that differ at level k exactly, as that level's
    probe (lo bytes, hi bytes, prepend); ABSENT when there is none; None
    when it cannot be told.

    It can be told only where a weaker level has a pair. A neighbour pair
    that the stronger levels' pairs do not tell apart, that tells itself
    apart, and that does not tell the weaker level's pair apart differs at
    level k exactly: less than a letter, more than case. Where no neighbour
    pair differs at that level, no two strings do (between any two, the
    level at which they differ is that of some pair of neighbours between
    them), so nothing is lost by not measuring it. In the Arabic locales the
    fixed candidates find no accent pair, and the neighbours with a
    difference below the letter are the case pairs and nine Arabic marks
    (measured on glibc 2.34). The pair is kept as bytes, whether or not they
    are a character.

    A pair that is not taken may still differ at level k: in km_KH,
    U+0005 and U+17CE differ by an accent, and only level 4 tells them
    apart beside each other. So the level is shown absent only where no
    neighbour pair the walk passes differs, by glibc's own keys
    (first_level), at a level between those of the stronger and the
    weaker pair; otherwise it cannot be told (None).
    """
    weaker = next((p for p in probes[k + 1:] if isinstance(p, tuple)), None)
    if weaker is None:
        return None
    stronger = [1 + 2 * j for j in range(k) if isinstance(probes[j], tuple)]
    above = max((first_level(key, p[0], p[1]) for p in probes[:k]
                 if isinstance(p, tuple)), default=-1)
    below = first_level(key, weaker[0], weaker[1])
    unsure = False
    for i, v in enumerate(told_apart):
        if v & 1 or 0 in [(v >> s) & 3 for s in stronger]:
            continue
        x, y = data[order[i]], data[order[i + 1]]
        for prepend in (False, True):
            if (tells_itself(strcoll, key, (x, y, prepend))
                    and apart(strcoll, (x, y, prepend), weaker[0],
                              weaker[1]) != 0):
                return (x, y, prepend)
        if not unsure:
            level = first_level(key, x, y)
            unsure = (level is not None and below is not None
                      and above < level < below)
    return None if unsure else ABSENT


def unclassified(probes, told_apart):
    """How many neighbour pairs differ by less than a letter in a way no pair
    could classify: 0 when everything was measured.

    Where a level has no pair and could not be shown absent, a difference at
    it cannot be told from a weaker one. Nor can a pair chosen for a level
    between the letters and the missing one be shown to measure its own
    level rather than the missing one: choose_probes tests a candidate only
    against the stronger levels, and derived_probe, which also tests against
    the weaker one, has none to test against here. So every pair the letters
    pair does not tell apart is counted: none of them is assured. C.utf8 has
    no accent or case pairs and loses nothing, since it tells every
    neighbour apart as a different letter; where some neighbours differ by
    less, they are counted.
    """
    if not any(p is None for p in probes):
        return 0
    letters = [1] if isinstance(probes[0], tuple) else []
    return sum(1 for v in told_apart
               if not v & 1 and all((v >> s) & 3 != 0 for s in letters))


def libc_version():
    """'glibc 2.34', or None on a system that is not glibc."""
    try:
        v = os.confstr('CS_GNU_LIBC_VERSION')
    except (AttributeError, ValueError, OSError):
        return None
    return v or None


def version_tuple(text):
    """(2, 34) from 'glibc 2.34'; None when it does not read that way."""
    try:
        return tuple(int(p) for p in text.split()[1].split('.')[:2])
    except (AttributeError, IndexError, ValueError):
        return None


def build_parts(build):
    """(version, release) from 'glibc-2.34-275.el9_8.x86_64', or None.

    `rpm -q glibc` prints one such word per installed architecture. None when
    there is no build, when a word does not read that way, or when two words
    disagree: then the build cannot be ordered, and the comparison says so.

    The last dotted word is the architecture only when it starts with a
    letter and is not a release's `.elN` mark. A name without one,
    glibc-2.28-251.el8_10.40 or glibc-2.39-46.el10_0, gives None: reading
    `.40` as the architecture made .40 and .48 one build ("same"), and
    `.el10_0` took 46.el10_0's release for 46 (measured 2026-11-02/03). A
    build named from its SRPM ends in `.src` (build_sources.identity).
    """
    if not isinstance(build, str):
        return None
    parts = set()
    for word in build.split():
        m = re.fullmatch(r'glibc-([^-]+)-(.+)\.([A-Za-z0-9_]+)', word)
        if not m or not re.fullmatch(r'(?!el\d)[A-Za-z][A-Za-z0-9_]*',
                                     m.group(3)):
            return None
        parts.add(m.groups()[:2])
    return parts.pop() if len(parts) == 1 else None


def rpm_vercmp(a, b):
    """rpm's own order of two version or release strings: -1, 0 or 1.

    A port of rpmvercmp() (rpmio/rpmvercmp.c): segments of digits or of
    letters, compared in turn; digits by value and newer than letters; '~'
    before everything and '^' after the base version. Checked against rpm
    itself (rpm.labelCompare) on rpm 4.14.3, 4.16.1.3 and 4.19.1.1: every
    pair of 55, 46 and 45 release strings, the glibc builds the repositories
    offered among them, with no disagreement.
    """
    if a == b:
        return 0
    letters, digits = frozenset(string.ascii_letters), frozenset(string.digits)
    i = j = 0
    while i < len(a) or j < len(b):
        while i < len(a) and a[i] not in letters | digits and a[i] not in '~^':
            i += 1
        while j < len(b) and b[j] not in letters | digits and b[j] not in '~^':
            j += 1
        ca, cb = a[i:i + 1], b[j:j + 1]
        if ca == '~' or cb == '~':
            if ca != '~':
                return 1
            if cb != '~':
                return -1
            i, j = i + 1, j + 1
            continue
        if ca == '^' or cb == '^':
            if not ca:
                return -1
            if not cb:
                return 1
            if ca != '^':
                return 1
            if cb != '^':
                return -1
            i, j = i + 1, j + 1
            continue
        if not (ca and cb):
            break
        kind = digits if ca in digits else letters
        si, sj = i, j
        while i < len(a) and a[i] in kind:
            i += 1
        while j < len(b) and b[j] in kind:
            j += 1
        sa, sb = a[si:i], b[sj:j]
        if not sb:
            return 1 if kind is digits else -1
        if kind is digits:
            sa, sb = sa.lstrip('0'), sb.lstrip('0')
            if len(sa) != len(sb):
                return 1 if len(sa) > len(sb) else -1
        if sa != sb:
            return 1 if sa > sb else -1
    if i >= len(a) and j >= len(b):
        return 0
    return -1 if i >= len(a) else 1


def glibc_build():
    """The package build, e.g. 'glibc-2.34-275.el9_8.x86_64', or None.

    Two builds of one glibc version are two measurements: a distro patch
    can sit between them, as one did inside RHEL8 at glibc-2.28-93.
    """
    try:
        p = subprocess.run(['rpm', '-q', 'glibc'], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
    except OSError:
        return None
    if p.returncode != 0:
        return None
    return ' '.join(p.stdout.split()) or None


def list_locales():
    try:
        p = subprocess.run(['locale', '-a'], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
    except OSError as e:
        die(f'cannot run `locale -a`: {e}')
    if p.returncode != 0:
        die(f'`locale -a` failed with exit {p.returncode}: '
            + p.stderr.decode('utf-8', 'replace').strip())
    names = sorted(set(p.stdout.decode('utf-8', 'surrogateescape').split()))
    if not names:
        die('`locale -a` listed no locale')
    return names


def read_number(path):
    """The first number in a file of /sys/fs/cgroup; None for 'max' or unreadable."""
    try:
        with open(path) as f:
            word = f.read().split()[0]
        return int(word)
    except (OSError, IndexError, ValueError):
        return None


def cgroup_limits():
    """(bytes this process's cgroup still allows, CPUs its quota allows).

    Inside a container /proc/meminfo and os.cpu_count() report the host:
    measured, the fixtures see 128 CPUs. A limit set on the container, or on
    any cgroup above this process, is read here instead: the smallest along
    the path, on cgroup v2 (memory.max, memory.current, cpu.max) and v1
    (memory.limit_in_bytes, memory.usage_in_bytes, cpu.cfs_quota_us). Each
    is None when no limit is set or none can be read.
    """
    memory = cpus = None
    try:
        with open('/proc/self/cgroup') as f:
            lines = f.read().splitlines()
    except OSError:
        return None, None
    for line in lines:
        hierarchy, controllers, path = (line.split(':', 2) + ['', ''])[:3]
        if hierarchy == '0':
            bases = [('/sys/fs/cgroup', 'v2')]
        else:
            names = controllers.split(',')
            bases = [('/sys/fs/cgroup/' + controllers, 'v1')] if (
                'memory' in names or 'cpu' in names) else []
        for base, version in bases:
            here = os.path.normpath(base + '/' + path)
            while True:
                # Inside a v1 container the cgroup is often mounted as the
                # root, so a path that does not exist is walked up, not taken
                # as "no limit".
                if version == 'v2':
                    limit = read_number(here + '/memory.max')
                    used = read_number(here + '/memory.current') or 0
                    quota = read_number(here + '/cpu.max')
                    period = _cpu_max_period(here)
                else:
                    limit = read_number(here + '/memory.limit_in_bytes')
                    limit = limit if limit is not None and limit < 1 << 60 else None
                    used = read_number(here + '/memory.usage_in_bytes') or 0
                    quota = read_number(here + '/cpu.cfs_quota_us')
                    quota = quota if quota is not None and quota > 0 else None
                    period = read_number(here + '/cpu.cfs_period_us')
                if limit is not None:
                    left = max(0, limit - used)
                    memory = left if memory is None else min(memory, left)
                if quota and period:
                    allowed = max(1, -(-quota // period))
                    cpus = allowed if cpus is None else min(cpus, allowed)
                if here == base or not here.startswith(base):
                    break
                here = os.path.dirname(here)
    return memory, cpus


def _cpu_max_period(directory):
    """The period of cgroup v2's cpu.max ('quota period'), or None."""
    try:
        with open(directory + '/cpu.max') as f:
            return int(f.read().split()[1])
    except (OSError, IndexError, ValueError):
        return None


def default_jobs():
    """One process per CPU this process may use, but no more than half the
    free memory holds, with the run's own share (RUN_BYTES) counted first, and
    always one.

    The machine measured is often a database server, and the other half is
    left to it wherever one process fits in it. Inside a container the
    container's limits count, not the host's (cgroup_limits). Where free
    memory cannot be read at all, four.
    """
    try:
        cpus = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        cpus = os.cpu_count() or 1
    memory, quota_cpus = cgroup_limits()
    if quota_cpus:
        cpus = min(cpus, quota_cpus)
    try:
        with open('/proc/meminfo') as f:
            fields = dict(line.split(':', 1) for line in f)
        available = int(fields['MemAvailable'].split()[0]) * 1024
    except (OSError, KeyError, ValueError, IndexError):
        available = None
    if memory is not None:
        available = memory if available is None else min(available, memory)
    if available is None:
        return min(cpus, 4)
    return max(1, min(cpus, (available // 2 - RUN_BYTES) // PROCESS_BYTES))


def fork_pool(jobs):
    """A pool of measuring processes, each one a copy of this process.

    Python 3.14 changed the default on Linux to start each one fresh
    (forkserver), and a fresh process reads the script again from its file.
    Run as `python3 -`, the script arrives on stdin and there is no file.
    Measured with forkserver on Python 3.12, every process died and the pool
    reported them killed. Copies also inherit UTF8_BYTES. Python 3.6 has no
    mp_context, and forks already, the default on Linux until 3.14.
    """
    if sys.version_info >= (3, 7):
        return ProcessPoolExecutor(
            jobs, mp_context=multiprocessing.get_context('fork'))
    return ProcessPoolExecutor(jobs)


# What measure() says, in place of advising a smaller --jobs, when the run
# that stopped had one process (16.59).
ONE_JOB = ', and this run measured with one process already'


def measure(jobs):
    """This machine's measurement as (the text of its file, what that holds,
    seconds taken).

    Nothing goes to stdout here, so that --extract has packed everything
    before the first byte leaves. A run that dies while measuring or packing
    leaves an empty file.
    """
    global UTF8_BYTES
    version = libc_version()
    if version is None:
        die('this machine does not run glibc, and only glibc is measured here')
    names = list_locales()
    build = glibc_build()
    try:
        os.nice(10)   # below the database, if one runs here
    except OSError:
        pass
    # Flushed, and so is each line of progress: before 3.9, Python holds
    # stderr back when it is not a terminal. Measured on RHEL8 over ssh, a
    # line written at the start arrived with the last one, minutes later.
    sys.stderr.write(f'Measuring {len(names)} locale(s) on {build or version} '
                     f'with {jobs} process(es)...\n')
    sys.stderr.flush()
    start = time.time()
    UTF8_BYTES = [chr(c).encode('utf-8') for c in CODEPOINTS]
    results, order_data, pair_data, uses, identities = {}, {}, {}, {}, {}
    strings_data = {}
    collate_entries, collate_records, collate_reps = {}, {}, {}
    try:
        with fork_pool(jobs) as pool:
            measured = pool.map(measure_locale, names)
            for done, (name, result, data, use, ident) in enumerate(measured, 1):
                line = progress(done, len(names), time.time() - start)
                if line:
                    sys.stderr.write(line)
                    sys.stderr.flush()
                # measure_one read the sort table of every locale glibc
                # accepted whose encoding it read; one it stopped at before
                # has none, and its entry gives the locale's own error.
                coll = result.pop('_collate', None)
                if coll is None:
                    entry = {'state': 'not read',
                             'why': result.get('error') or 'not read'}
                else:
                    entry, rec = coll
                    if rec is not None:
                        collate_records.setdefault(entry['table'], rec)
                        collate_reps.setdefault(
                            (entry['table'], result['codeset']), name)
                collate_entries[name] = entry
                results[name] = result
                uses[name] = use
                identities[name] = ident
                if data:
                    order_data.setdefault(result['order'], data['order'])
                    pair_data.setdefault(result['pairs'], data['pairs'])
                    strings_data.setdefault(result['corpus'], data['strings'])

            def measure_tables(reps):
                sys.stderr.write(f'Measuring the character rules (LC_CTYPE) of '
                                 f'one locale for each of the {len(reps)} '
                                 f'distinct LC_CTYPE glibc loaded...\n')
                sys.stderr.flush()
                tables, begun = [], time.time()
                for done, r in enumerate(pool.map(ctype_tables, reps), 1):
                    line = progress(done, len(reps), time.time() - begun,
                                    'LC_CTYPE')
                    if line:
                        sys.stderr.write(line)
                        sys.stderr.flush()
                    tables.append(r)
                return tables
            ctype = ctype_part(identities, measure_tables)
            converter = converter_part(uses, pool.map)
            forward, back = round_trip_parts(uses, pool.map)
            collate = collate_part(collate_entries, collate_records,
                                   collate_reps, pool.map)
    except NotPutBack as e:
        die(f'{e}; nothing was written'
            + (': run again with a smaller --jobs' if jobs > 1 else ONE_JOB))
    except BrokenProcessPool:
        # A process killed from outside, most often for want of memory. The
        # pool reports it rather than waiting forever for its answer.
        die('a measuring process was killed before it finished, most likely '
            'for lack of memory'
            + ('; run again with a smaller --jobs' if jobs > 1 else ONE_JOB))
    # money_digits runs in this process after the pool's processes are
    # gone, so a smaller --jobs would change nothing here (16.59).
    try:
        money = money_digits(names)
    except NotPutBack as e:
        die(f'{e}; nothing was written')
    out = {
        'format': FORMAT,
        'parts': list(PARTS[FORMAT]),
        'corpus': corpus_digest(),
        'glibc_version': version,
        'glibc_build': build,
        'python': platform.python_version(),
        'locales_listed': len(names),
        'locales': results,
        'order_data': order_data,
        'pair_data': pair_data,
        # Each list of strings an order numbers, under its digest, the
        # 'corpus' of every locale measured over it.
        'strings_data': strings_data,
        # After the measuring processes, which each select a locale of
        # their own: this one's LC_MONETARY is put back as it was.
        'money': money,
        'postgres_libc': postgres_libc(),
        'postgres_use': uses,
        'ctype': ctype,
        'converter': converter,
        'utf8_forward': forward,
        'back': back,
        'collate': collate,
    }
    out['content'] = content_digest(out)
    text = json.dumps(out, sort_keys=True) + '\n'
    return text, out, time.time() - start


def progress(done, total, seconds, what='locale(s)'):
    """The line that says how far a measurement has got, or None when this
    item starts no new tenth: a locale, or what says what else.

    One line a tenth, not one an item: a machine with every language pack
    lists some 870 locales, and some 80 distinct LC_CTYPE. None for the last
    item as well: the last line is finished()'s, written once both are done.
    "Done", not "measured": a locale that could not be measured is done
    too, and only finished() says how many were.
    """
    if done >= total or done * 10 // total == (done - 1) * 10 // total:
        return None
    return (f'  {done} of {total} {what} done '
            f'({done * 100 // total}%), {seconds:.0f} s so far\n')


def finished(out, seconds, size):
    """Report a measurement on stderr, once written; the exit status, 1 when
    some locale could not be measured, its order, its LC_CTYPE or its sort
    table, or the converter of some encoding, either way, or when the sort
    tables could not be packed."""
    results = out['locales']
    failed = sorted(n for n, r in results.items() if 'error' in r)
    sys.stderr.write(f'Done in {seconds:.0f} s: '
                     f'{out["locales_listed"] - len(failed)} locale(s) measured, '
                     f'{len(failed)} could not be; '
                     f'{size / 1e6:.1f} MB written.\n')
    for n in failed:
        sys.stderr.write(f'  {shown(n)}: {results[n]["error"]}\n')
    unread = ctype_not_checked(out['ctype'])
    if unread:
        sys.stderr.write(f'!! The character rules (LC_CTYPE) of {len(unread)} '
                         f'locale(s) could not be measured:\n')
        for n in sorted(unread):
            sys.stderr.write(f'  {shown(n)}: {unread[n]}\n')
    unconverted = [cs for cs in CONVERTER_CODESETS
                   if out['converter'][cs][0] == 'not checked']
    if unconverted:
        sys.stderr.write(f'!! What glibc\'s converter gives could not be '
                         f'measured for {len(unconverted)} encoding(s):\n')
        for cs in unconverted:
            sys.stderr.write(f'  {cs}: {out["converter"][cs][3]}\n')
    unturned = out['utf8_forward'][0] == 'not checked'
    if unturned:
        sys.stderr.write('!! What glibc\'s converter of UTF-8 gives for each '
                         'character could not be measured:\n')
        sys.stderr.write(f'  UTF-8: {out["utf8_forward"][3]}\n')
    unback = [cs for cs in BACK_CODESETS if out['back'][cs][0] == 'not checked']
    if unback:
        sys.stderr.write(f'!! What glibc gives converting characters back to '
                         f'bytes could not be measured for {len(unback)} '
                         f'encoding(s):\n')
        for cs in unback:
            sys.stderr.write(f'  {cs}: {out["back"][cs][3]}\n')
    unsorted = collate_not_read(out)
    for line in unsorted:
        sys.stderr.write(line + '\n')
    for line in machine_libc_lines(out['postgres_libc']):
        sys.stderr.write(line + '\n')
    return 1 if (failed or unread or unconverted or unturned or unback
                 or unsorted) else 0


def ctype_not_checked(part):
    """{name: why} of the locales glibc accepted whose LC_CTYPE was not
    measured: their data was not read, or their table could not be."""
    out = {}
    for name, entry in part['locales'].items():
        if entry[0] == 'not checked':
            out[name] = entry[1]
        elif entry[0] == 'table' and part['tables'][entry[1]][0] == 'not checked':
            out[name] = part['tables'][entry[1]][1]
    return out


def machine_libc_lines(p):
    """What the machine's own run says about its PostgreSQL processes, so
    that a check that could not look is fixed there and then."""
    out = []
    if p['replaced']:
        out.append(filled(
            '!! glibc was replaced on disk while this measured: what was '
            'measured may not be what this machine runs now; measure it '
            'again.'))
    if p['stale']:
        out.append(filled(
            f'!! {len(p["stale"])} PostgreSQL process(es) still run the glibc '
            'that was replaced on disk: what this machine measured is not '
            'what that PostgreSQL sorts with until it is restarted.'))
    if p['other']:
        out.append(filled(
            f'!! {len(p["other"])} PostgreSQL process(es) run another C '
            'library than the one measured here, as when PostgreSQL runs in '
            'a container: what this machine measured is not what that '
            'PostgreSQL sorts with.'))
    why = libc_why(p)
    if why:
        out.append(filled(
            f'!! PostgreSQL processes NOT checked: {why}. To check, run this '
            f'{ADVICE} (README, command 1.b).'))
    if not out and not p['processes']:
        out.append(filled(
            f'!! No process named {" or ".join(p["looked_for"])} was found, '
            'so nothing checked which C library PostgreSQL runs here.'))
    if not out:
        out.append(f'PostgreSQL processes: {libc_clean(p)}.')
    return out


def libc_why(p):
    """Why the PostgreSQL processes of a machine were not all checked, or
    None when every one was: what libc_why_data holds, as words."""
    return libc_why_said(libc_why_data(p))


def libc_why_said(d):
    """libc_why's words, of libc_why_data's D; None where it holds no
    reason."""
    why = list(d['machine'])
    why += [f'{x["count"]} of {x["processes"]} process(es) named '
            f'{" or ".join(x["looked_for"])} {x["reason"]}'
            for x in d['named']]
    if d['unnamed']:
        why.append(f'the name of {d["unnamed"]} other process(es) could not '
                   'be read')
    return '; '.join(why) or None


# What a PostgreSQL process found by its name says that leaves it not
# checked, by the count of postgres_libc() that holds how many.
LIBC_NAMED = (('unreadable', 'could not be read'),
              ('no_libc', 'show no C library'))


def libc_why_data(p):
    """Why the PostgreSQL processes of a machine were not all checked, as
    data (libc_why prints it): the reason the machine recorded for all of
    them (postgres_libc's not_checked, a list of none or one, its reasons
    joined in one), each reason of the processes found by their name
    (LIBC_NAMED) with how many of how many and the names looked for, and
    how many other processes' names could not be read."""
    return {'machine': [p['not_checked']] if p['not_checked'] else [],
            'named': [{'reason': reason, 'count': p[key],
                       'processes': p['processes'],
                       'looked_for': list(p['looked_for'])}
                      for key, reason in LIBC_NAMED if p[key]],
            'unnamed': p['unnamed']}


def libc_clean(p):
    """The line for a machine whose PostgreSQL processes were all read and
    all run the C library measured there."""
    return (f'{p["processes"]} process(es) named '
            f'{" or ".join(p["looked_for"])}, all running the C library '
            'measured there')


ADVICE = ('as root, or as the user PostgreSQL runs as where /proc does not '
          'hide other users\' processes')


def source_entries(directory):
    """Every entry under directory as (path relative to it, full path),
    parents first and each level sorted.

    A link is an entry and is not followed, as tar keeps it; the sides and
    step 2, which read the copy, name links and folders rather than compare them.
    Raises OSError on a folder it cannot list. A folder skipped here would be
    missing from the copy, and read on the other side as one the distro does
    not ship.
    """
    entries = []

    def walk(rel):
        for name in sorted(os.listdir(os.path.join(directory, rel))):
            path = os.path.join(rel, name)
            full = os.path.join(directory, path)
            entries.append((path, full))
            if os.path.isdir(full) and not os.path.islink(full):
                walk(path)

    walk('')
    return entries


def on_disk(directory):
    """What a folder holds, read from the disk, in the words of a manifest:
    {path relative to it: 'file sha256:...', 'link to ...', 'folder' or
    'other'}. Walked as source_entries walks it."""
    out = {}
    for rel, full in source_entries(directory):
        mode = os.lstat(full).st_mode
        if stat.S_ISLNK(mode):
            out[rel] = 'link to ' + os.readlink(full)
        elif stat.S_ISDIR(mode):
            out[rel] = 'folder'
        elif stat.S_ISREG(mode):
            with open(full, 'rb') as f:
                out[rel] = 'file sha256:' + hashlib.sha256(f.read()).hexdigest()
        else:
            out[rel] = 'other'
    return out


def pack_sources(tar, directory, prefix='locales/'):
    """Add the files of directory under `prefix` in tar, and return their
    manifest entry: the locale sources under 'locales/', the charmaps under
    'charmaps/'.

    All of them or none. When none, the entry says why, so that a copy is
    never handed on with a file missing. Owners and times are dropped, so
    that two runs over the same files write the same bytes.
    """
    if not os.path.isdir(directory):
        return {'directory': directory, 'not_included':
                f'{directory} does not exist; it comes with the package '
                'glibc-locale-source'}
    members, listed = [], {}
    try:
        for rel, full in source_entries(directory):
            ti = tar.gettarinfo(full, prefix + rel)
            if ti is None:
                raise OSError(f'{full} is a socket, which tar cannot hold')
            ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = 0, 0, 0, '', ''
            if ti.islnk():
                # A second name of a file packed above. Kept as a file of its
                # own, so that every name carries its content.
                ti.type, ti.linkname = tarfile.REGTYPE, ''
                ti.size = os.lstat(full).st_size
            data = None
            if ti.isfile():
                with open(full, 'rb') as f:
                    data = f.read()
                if len(data) != ti.size:
                    raise OSError(f'{full} changed while it was read')
                listed[rel] = 'file sha256:' + hashlib.sha256(data).hexdigest()
            elif ti.issym():
                listed[rel] = 'link to ' + ti.linkname
            elif ti.isdir():
                listed[rel] = 'folder'
            else:
                listed[rel] = 'other'
            members.append((ti, data))
    except OSError as e:
        return {'directory': directory,
                'not_included': f'{directory} could not be read whole: {e}'}
    if not listed:
        return {'directory': directory,
                'not_included': f'{directory} is empty'}
    for ti, data in members:
        tar.addfile(ti, io.BytesIO(data) if data is not None else None)
    return {'directory': directory, 'entries': listed}


def generated_member(name, data):
    ti = tarfile.TarInfo(name)
    ti.size, ti.mode, ti.mtime = len(data), 0o644, 0
    return ti, io.BytesIO(data)


def archive(text, out, directory=LOCALE_SOURCES, charmaps=None):
    """The file of --extract as (its bytes, the manifest written last in it).

    The measurement first, exactly the file a plain run writes; then the
    locale sources; then the charmaps; then extract.json, which describes
    them and is written last, so a file cut short lacks it. gzip without a
    name or a time, so that two runs on one machine write the same bytes.
    extract() passes CHARMAPS; with charmaps=None the manifest has no entry
    for them, as a file written before they were packed has none, and a
    test that builds a file never reads the charmaps of the machine it runs
    on.
    """
    buf = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=buf, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode='w',
                          format=tarfile.PAX_FORMAT) as tar:
            measurement = text.encode('ascii')
            tar.addfile(*generated_member('locale_order.out', measurement))
            manifest = {
                'format': EXTRACT_FORMAT,
                'glibc_version': out['glibc_version'],
                'glibc_build': out['glibc_build'],
                'measurement': {
                    'member': 'locale_order.out',
                    'sha256': hashlib.sha256(measurement).hexdigest()},
                'locale_sources': pack_sources(tar, directory),
            }
            if charmaps is not None:
                manifest['charmaps'] = pack_sources(tar, charmaps,
                                                    'charmaps/')
            tar.addfile(*generated_member(
                'extract.json',
                (json.dumps(manifest, sort_keys=True, indent=1) + '\n')
                .encode('ascii')))
    return buf.getvalue(), manifest


def extract(jobs):
    """Measure, pack, and write the one file of --extract to stdout."""
    if sys.stdout.isatty():
        die('--extract writes a compressed file, not text; send it to a file '
            '(python3 locale_order.py --extract > old.tar)')
    text, out, seconds = measure(jobs)
    data, manifest = archive(text, out, LOCALE_SOURCES, CHARMAPS)
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    status = finished(out, seconds, len(data))
    sources = manifest['locale_sources']
    if 'entries' in sources:
        files = sum(1 for v in sources['entries'].values()
                    if v.startswith('file '))
        others = len(sources['entries']) - files
        sys.stderr.write(f'Locale sources: {files} file(s) from '
                         f'{sources["directory"]}'
                         + (f', and {others} link(s) or folder(s)'
                            if others else '') + '.\n')
    else:
        sys.stderr.write(f'!! Locale sources NOT included: '
                         f'{sources["not_included"]}.\n')
    charmaps = manifest['charmaps']
    if 'entries' in charmaps:
        sys.stderr.write(f'Charmaps: {len(charmaps["entries"])} entr(ies) '
                         f'from {charmaps["directory"]}.\n')
    else:
        sys.stderr.write(f'!! Charmaps NOT included: '
                         f'{charmaps["not_included"]}. The character sets '
                         'its locales are built with cannot be compared.\n')
    return status


def unpack(path, dest):
    """--unpack: check a file --extract wrote, and lay it out in dest.

    dest must not exist. What audit.sh reads there: locale_order.out, the
    measurement; build-id, the glibc build; either locales/, the sources, or
    sources-not-included, the reason they are missing; and either charmaps/
    or charmaps-not-included, the same for the charmaps. Every entry must be
    the one the manifest describes, so a file cut short, edited, or with text
    in front of it stops here with the reason, and nothing is laid out. What
    is written is then read back and held to the manifest too.
    """
    incomplete = (f'{path} is not a whole file written by --extract. A run '
                  'that was cut short leaves such a file, and so does text '
                  'the machine printed before it, such as a login message; '
                  'extract again')
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except OSError as e:
        die(f'cannot read {path}: {e}')
    try:
        # One gzip member and nothing after it. gzip.decompress would join a
        # second file written after the first (`>>` over an old one), and tar
        # would then read the first and never say the second was there.
        gz = zlib.decompressobj(16 + zlib.MAX_WBITS)
        data = gz.decompress(raw) + gz.flush()
        if not gz.eof or gz.unused_data:
            die(incomplete)
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as tar:
            listed = tar.getmembers()
            # tar stops at its end marker, and at a block it cannot read,
            # without a word: past that point there must be nothing but the
            # zeros that pad the end.
            if data[tar.offset:].strip(b'\0'):
                die(incomplete)
            members = [(m, tar.extractfile(m).read() if m.isfile() else None)
                       for m in listed]
    except (OSError, EOFError, zlib.error, tarfile.TarError):
        die(incomplete)
    names = [m.name for m, _ in members]
    if (len(names) < 2 or names[0] != 'locale_order.out'
            or names[-1] != 'extract.json' or not members[0][0].isfile()
            or not members[-1][0].isfile()):
        die(incomplete)
    try:
        manifest = json.loads(members[-1][1].decode('ascii'))
    except ValueError:
        die(incomplete)
    if not isinstance(manifest, dict) or manifest.get('format') != EXTRACT_FORMAT:
        die(f'{path} was not written by this version of --extract; extract '
            'again with this checkout\'s scripts/locale_order.py')

    def refuse(what):
        die(f'{path} does not match its own manifest: {what}; extract again')

    measurement = members[0][1]
    described = manifest.get('measurement')
    if not isinstance(described, dict) or hashlib.sha256(
            measurement).hexdigest() != described.get('sha256'):
        refuse('the measurement is not the one it describes')
    build = manifest.get('glibc_build')
    if not isinstance(build, str) or not build.strip():
        die(f'{path} names no glibc build: rpm -q glibc printed none on that '
            'machine, and a result has to name the build it ran on')
    try:
        measured_on = json.loads(measurement.decode('ascii'))
    except ValueError:
        refuse('the measurement does not read')
    if not isinstance(measured_on, dict) or (
            measured_on.get('glibc_build'), measured_on.get('glibc_version')) != (
            build, manifest.get('glibc_version')):
        refuse('its build is not the one the measurement names')
    sources = manifest.get('locale_sources')
    entries = sources.get('entries') if isinstance(sources, dict) else None
    missing = sources.get('not_included') if isinstance(sources, dict) else None
    # A reason with nothing printable in it is none: audit.sh reads it with
    # $(cat), which drops newlines and NUL bytes and can leave nothing, and
    # a summary block with nothing to say about a side reads as a side with
    # nothing to report.
    if not ((isinstance(entries, dict) and entries and missing is None)
            or (_says_why(missing) and entries is None)):
        refuse('it says neither which locale sources it holds nor why it '
               'holds none')
    # The charmaps (13.7 PR D). A file written before --extract packed them
    # has no entry: step 2 then says the character sets were not compared,
    # and why, rather than refuse a file that is whole.
    if 'charmaps' in manifest:
        charmaps = manifest['charmaps']
        cm_entries = (charmaps.get('entries') if isinstance(charmaps, dict)
                      else None)
        cm_missing = (charmaps.get('not_included')
                      if isinstance(charmaps, dict) else None)
        if not ((isinstance(cm_entries, dict) and cm_entries
                 and cm_missing is None)
                or (_says_why(cm_missing) and cm_entries is None)):
            refuse('it says neither which charmaps it holds nor why it holds '
                   'none')
    else:
        cm_entries = None
        cm_missing = (f'the file was written by an --extract that did not '
                      f'pack the machine\'s charmaps ({CHARMAPS}); extract '
                      f'it again with this checkout\'s '
                      f'scripts/locale_order.py')
    groups = {'locales/': [], 'charmaps/': []}
    for m, content in members[1:-1]:
        prefix = m.name.split('/', 1)[0] + '/'
        if prefix not in groups:
            refuse(f'an entry, {m.name!r}, is outside locales/ and charmaps/')
        groups[prefix].append((m, content))
    check_entries(groups['locales/'], 'locales/', entries, refuse,
                  'its locale sources are not the ones it lists')
    check_entries(groups['charmaps/'], 'charmaps/', cm_entries, refuse,
                  'its charmaps are not the ones it lists')

    try:
        os.makedirs(dest)
        with open(os.path.join(dest, 'locale_order.out'), 'wb') as f:
            f.write(measurement)
        with open(os.path.join(dest, 'build-id'), 'w') as f:
            f.write(build.strip() + '\n')
        for name, why in (('sources-not-included', missing),
                          ('charmaps-not-included', cm_missing)):
            if why is not None:
                with open(os.path.join(dest, name), 'w') as f:
                    f.write(why + '\n')
    except OSError as e:
        die(f'cannot lay the file out in {dest}: {e}')
    for prefix, listed in (('locales/', entries), ('charmaps/', cm_entries)):
        if listed is not None:
            lay_out(groups[prefix], prefix, os.path.join(dest, prefix[:-1]),
                    listed, path, dest)
    return 0


def _says_why(reason):
    """Is `reason` a text with something printable in it?"""
    return isinstance(reason, str) and any(
        c.isprintable() and not c.isspace() for c in reason)


def check_entries(packed, prefix, entries, refuse, differs):
    """Hold the members under `prefix` to the manifest's `entries`, or
    refuse with the reason. Each name once, even to a disk that does not
    tell case apart (macOS, Windows): there two names that differ only in
    case are one file, and the second would land on the first, or go
    through it if it is a link."""
    found, folded = {}, {}
    for m, content in packed:
        rel = m.name[len(prefix):]
        parts = rel.split('/')
        if not rel or any(p in ('', '.', '..') for p in parts):
            refuse(f'an entry, {m.name!r}, is outside {prefix}')
        if rel in found:
            refuse(f'{m.name} appears twice')
        if rel.casefold() in folded:
            refuse(f'{prefix}{folded[rel.casefold()]} and {m.name} differ '
                   'only in case')
        folded[rel.casefold()] = rel
        parent = '/'.join(parts[:-1])
        if parent and found.get(parent, '').startswith('link '):
            refuse(f'{m.name} lies under a link')
        if parent and found.get(parent) != 'folder':
            refuse(f'{m.name} comes before, or without, the folder that '
                   'holds it')
        if m.isfile():
            found[rel] = 'file sha256:' + hashlib.sha256(content).hexdigest()
        elif m.issym():
            found[rel] = 'link to ' + m.linkname
        elif m.isdir():
            found[rel] = 'folder'
        else:
            refuse(f'{m.name} is not a file, a folder or a link')
    if found != (entries or {}):
        refuse(differs)


def lay_out(packed, prefix, root, entries, path, dest):
    """Write the members under `prefix` into root, then read root back and
    hold it to the manifest."""
    try:
        os.mkdir(root)
        for m, content in packed:
            target = os.path.join(root, m.name[len(prefix):])
            # Every folder above an entry is one made here, before it
            # (checked above). Each entry is made new: nothing that exists
            # is reused, and no link is followed, so none lands outside dest.
            if m.isdir():
                os.mkdir(target)
            elif m.issym():
                os.symlink(m.linkname, target)
            else:
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                             | os.O_NOFOLLOW, 0o644)
                with os.fdopen(fd, 'wb') as f:
                    f.write(content)
        # Read back from the disk and held to the manifest: a write that went
        # wrong would otherwise reach step 2 as the machine's files.
        written = on_disk(root)
    except OSError as e:
        die(f'cannot lay the file out in {dest}: {e}')
    if written != entries:
        die(f'what was written to {root} is not what {path} lists, so it '
            'cannot stand for that machine\'s files')


def shown(name):
    """A locale name that prints on any terminal, whatever bytes it holds."""
    return name.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace')


def load(path, digest, named=None):
    """One machine's measurement, refused unless it is whole. What is wrong
    with it is said of NAMED, the file it came in, where one is given; a
    PATH that cannot be read, of PATH."""
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except OSError as e:
        die(f'cannot read {path}: {e}')
    path = named or path
    try:
        data = json.loads(raw.decode('utf-8'))
    except ValueError:
        die(f'{path} is not a complete output of locale_order.py. A run that '
            'was cut short leaves exactly such a file; measure again.')
    if not isinstance(data, dict) or data.get('format') not in PARTS:
        die(f'{path} is not an output of this version of locale_order.py')
    held = PARTS[data['format']]
    # A file of the first format has no list; one of a later format lists
    # what its format holds, and holds each of it.
    if 'parts' in data or len(held) > 1:
        if data.get('parts') != list(held):
            die(f'{path} does not list the parts its format holds; it is not a '
                'whole measurement')
    for part in SIDE_PARTS:
        if (part in data) != (part in held):
            die(f'{path} lacks a part its format holds, or holds one it does '
                'not; it is not a whole measurement')
    if data.get('corpus') != digest:
        die(f'{path} was measured over a different set of strings than this '
            'script uses; measure both machines with the same copy of it')
    locales = data.get('locales')
    if not isinstance(locales, dict) or len(locales) != data.get('locales_listed'):
        die(f'{path} holds a different number of locales than its machine '
            'listed; it is not a whole measurement')
    order_data, pair_data = data.get('order_data'), data.get('pair_data')
    strings_data = data.get('strings_data')
    if not isinstance(order_data, dict) or not isinstance(pair_data, dict) \
            or not isinstance(strings_data, dict):
        die(f'{path} holds no measured orders; it is not a whole measurement')
    for name, r in locales.items():
        # A measurement, or an error that says why there is none. An error
        # with nothing to say is neither, and the report would stop half-way
        # through trying to print it.
        if not isinstance(r, dict) or not (
                ('error' in r and isinstance(r['error'], str) and r['error'])
                or ('error' not in r and 'order' in r and 'pairs' in r)):
            die(f'{path}: the entry for {shown(name)} is malformed')
        # The names PostgreSQL gives a locale that could not be measured are
        # built from its codeset, so one that is not text would stop the
        # comparison with a traceback instead of a refusal.
        if 'error' in r and 'codeset' in r and not (
                isinstance(r['codeset'], str) and r['codeset']):
            die(f'{path}: the entry for {shown(name)} is malformed')
        if 'error' not in r and not all(
                k in r for k in ('codeset', 'chars', 'corpus', 'probes', 'partly')):
            die(f'{path} is not an output of this version of locale_order.py')
        if 'error' not in r and not (
                all(isinstance(r[k], str) for k in ('order', 'pairs', 'corpus',
                                                     'probes', 'codeset'))
                and all(type(r[k]) is int for k in ('chars', 'partly'))):
            die(f'{path}: the entry for {shown(name)} is not of this version of '
                'locale_order.py, or is malformed')
        # The list of strings its order numbers, too: the comparison names
        # each string from it.
        if 'error' not in r and not (
                isinstance(order_data.get(r['order']), str)
                and isinstance(pair_data.get(r['pairs']), str)
                and isinstance(strings_data.get(r['corpus']), str)):
            die(f'{path}: what was measured for {shown(name)} is missing; it '
                'is not a whole measurement')
    if 'money' in held and not (
            isinstance(data['money'], dict) and set(data['money']) == set(locales)
            and all((type(v) is int and -128 <= v <= 127)
                    or (isinstance(v, str) and v) for v in data['money'].values())):
        die(f'{path}: the decimals of money are not one per locale; it is not '
            'a whole measurement')
    if 'postgres_libc' in held and not libc_part_whole(data['postgres_libc']):
        die(f'{path}: what it says of the PostgreSQL processes is malformed; '
            'it is not a whole measurement')
    if 'postgres_use' in held and not use_part_whole(data['postgres_use'],
                                                     locales, 'converter' in held):
        die(f'{path}: what it says of how PostgreSQL uses each locale is '
            'malformed; it is not a whole measurement')
    if 'ctype' in held and not ctype_part_whole(data['ctype'], locales):
        die(f'{path}: what it says of the character rules (LC_CTYPE) of each '
            'locale is malformed; it is not a whole measurement')
    if 'converter' in held and not converter_part_whole(data['converter'],
                                                        data['postgres_use']):
        die(f'{path}: what it says of the converter of each encoding is '
            'malformed; it is not a whole measurement')
    if 'converter' in held:
        other = [cs for cs in CONVERTER_CODESETS
                 if data['converter'][cs][0] == 'measured'
                 and data['converter'][cs][4] != sequence_digest(cs)]
        if other:
            die(f'{path} measured the converter of {", ".join(other)} over '
                'other byte sequences than this script uses; measure both '
                'machines with the same copy of it')
    if 'utf8_forward' in held and not entry_whole(
            data['utf8_forward'], 'UTF-8', first_locales(data['postgres_use']),
            lambda e, cs: (e[4] != points_digest()
                           or forward_unpacked(e[3]) is not None)):
        die(f'{path}: what it says of the converter of UTF-8 is malformed; it '
            'is not a whole measurement')
    if 'collate' in held and not collate_part_whole(data['collate'], locales):
        die(f'{path}: what it says of the sort table of each locale is '
            'malformed; it is not a whole measurement')
    if 'back' in held and not back_part_whole(data['back'], data['postgres_use']):
        die(f'{path}: what it says of the conversion of characters back to '
            'bytes is malformed; it is not a whole measurement')
    if 'utf8_forward' in held or 'back' in held:
        asked = ([('UTF-8 to wide characters', data['utf8_forward'])]
                 if 'utf8_forward' in held else [])
        if 'back' in held:
            asked += [(f'{cs} back to bytes', data['back'][cs])
                      for cs in BACK_CODESETS]
        other = [what for what, e in asked
                 if e[0] == 'measured' and e[4] != points_digest()]
        if other:
            die(f'{path} measured the conversion of {", ".join(other)} over '
                'other characters than this script uses; measure both '
                'machines with the same copy of it')
    if 'content' not in data:
        die(f'{path} is not an output of this version of locale_order.py')
    if data['content'] != content_digest(data):
        die(f'{path} does not match the digest its machine wrote into it; the '
            'file was damaged after it was written')
    if 'postgres_use' in held:
        # measure_one selects LC_COLLATE and then LC_CTYPE (codeset_of), and
        # postgres_use reads the same nl_langinfo right after it in the same
        # process: a locale either refused, or one Python could not hand to
        # C, has no order of its own, and both read one encoding. A file
        # that says otherwise was measured by two glibcs.
        for name, r in data['postgres_use'].items():
            # measure_one keeps no encoding after either refusal (it returns
            # before codeset_of, or codeset_of gave None).
            if ('accepted' != r['collate'][0] or 'accepted' != r['ctype'][0]) \
                    and ('error' not in locales[name] or 'codeset' in locales[name]):
                # A name Python cannot pass to C stops measure_one with the
                # same ValueError, whatever glibc: no second glibc explains it.
                if 'unknown' in (r['collate'][0], r['ctype'][0]):
                    die(f'{path}: the entry for {shown(name)} says Python could '
                        'not pass its name to the C library, and holds the order '
                        'or the encoding measured for it; the file contradicts '
                        'itself, so measure that machine again')
                die(f'{path}: the entry for {shown(name)} says glibc refused '
                    'it, and holds the order or the encoding measured for it; '
                    'glibc changed while that machine was measured, so measure '
                    'it again')
            # Both accepted: codeset_of and postgres_use read nl_langinfo under
            # the same LC_CTYPE, one right after the other, so they read the
            # same encoding, or neither read one.
            order_codeset = locales[name].get('codeset')
            if ('accepted' == r['collate'][0] == r['ctype'][0]
                    and r['codeset'] != order_codeset):
                first = (f'reads its encoding as {order_codeset} for the order'
                         if order_codeset else
                         'could not read its encoding for the order')
                second = ('could not read it' if not r['codeset'] else
                          f'as {r["codeset"]}' if order_codeset else
                          f'read it as {r["codeset"]}')
                die(f'{path}: the entry for {shown(name)} {first} and {second} '
                    'for how PostgreSQL uses it; glibc changed while that '
                    'machine was measured, so measure it again')
    if 'ctype' in held:
        # ctype_identity copies postgres_use's answer for a name setlocale
        # did not accept: the two say the same, in the same process.
        for name, r in data['postgres_use'].items():
            entry = data['ctype']['locales'][name]
            if r['ctype'][0] != 'accepted' and entry != r['ctype']:
                die(f'{path}: the entry for {shown(name)} says glibc did not '
                    'accept it for LC_CTYPE, and its character rules say '
                    'otherwise; the file contradicts itself, so measure that '
                    'machine again')
    if version_tuple(data.get('glibc_version')) is None:
        die(f'{path} does not say which glibc it was measured on')
    parts = build_parts(data.get('glibc_build'))
    if parts and version_tuple('glibc ' + parts[0]) != version_tuple(data['glibc_version']):
        die(f'{path} says it was measured on {data["glibc_version"]} but names '
            f'the build {data["glibc_build"]}; a measurement is bound to one '
            'build, so measure that machine again')
    data['path'] = path
    data['held'] = held
    return data, raw


def use_part_whole(use, locales, converter=False):
    """Is what a file says of how PostgreSQL uses each locale one entry per
    locale, each of the shape postgres_use() writes? A category accepted
    has no reason and one not accepted has one; an encoding is read only
    under an LC_CTYPE that was set, and a character is tried only with an
    encoding; a character is a code point and the bytes of more than one
    byte it was measured as, in lower-case hex. In a file with the
    converter part (converter), a locale of CONVERTER_CODESETS says only
    that the part holds it, and no other locale says so."""
    def category(c):
        return (isinstance(c, list) and len(c) == 2 and c[0] in CATEGORY_STATES
                and ((c[0] == 'accepted' and c[1] is None)
                     or (c[0] != 'accepted' and isinstance(c[1], str) and c[1])))

    def text(t, codeset):
        if not (isinstance(t, list) and len(t) == 2 and t[0] in TEXT_STATES):
            return False
        state, detail = t
        if state == 'not checked':
            return isinstance(detail, str) and bool(detail)
        if codeset is None:
            return False
        if converter and codeset in CONVERTER_CODESETS:
            return state == 'converter' and detail is None
        if state == 'converter':
            return False
        if state == 'one byte':
            return detail is None
        return (isinstance(detail, list) and len(detail) == 2
                and type(detail[0]) is int
                and 0 < detail[0] < 0x110000 and not 0xD800 <= detail[0] <= 0xDFFF
                and isinstance(detail[1], str)
                and re.fullmatch(r'(?:[0-9a-f]{2}){2,}', detail[1]) is not None)

    def entry(r):
        return (isinstance(r, dict)
                and set(r) == {'collate', 'ctype', 'codeset', 'text'}
                and category(r['collate']) and category(r['ctype'])
                and (r['codeset'] is None
                     or (isinstance(r['codeset'], str) and r['codeset']))
                and (r['ctype'][0] == 'accepted' or r['codeset'] is None)
                and text(r['text'], r['codeset']))
    return (isinstance(use, dict) and set(use) == set(locales)
            and all(entry(r) for r in use.values()))


def ctype_part_whole(part, locales):
    """Is the ctype part of a file of the shape ctype_part() writes: one
    entry per locale, every table an entry names present, every table
    present named, and each one unpacking to data of its shape whose sha256
    is its key? A table that does not match its key is damage, never "the
    same"; content_digest catches damage too, but only of a file whose
    digest was not rewritten with it."""
    if not (isinstance(part, dict)
            and set(part) == {'locales', 'tables', 'wide', 'bytes'}
            and all(isinstance(part[k], dict) for k in part)
            and set(part['locales']) == set(locales)):
        return False
    named = set()
    for name, entry in part['locales'].items():
        if not (isinstance(entry, list) and len(entry) == 2
                and entry[0] in CTYPE_STATES and isinstance(entry[1], str)
                and entry[1]):
            return False
        if entry[0] == 'table':
            # glibc gives its own LC_CTYPE to the names C and POSIX and to no
            # other (_nl_find_locale, findlocale.c:131-137 in 2.39), and
            # loads data for every other name.
            if not (CTYPE_IDENTITY.fullmatch(entry[1])
                    and (entry[1] == 'builtin') == (name in ('C', 'POSIX'))):
                return False
            named.add(entry[1])
    # Every table an entry names is present, and every one present is named.
    if set(part['tables']) != named:
        return False
    wide, byte = set(), set()
    for t in part['tables'].values():
        if not (isinstance(t, list) and len(t) == 2
                and all(isinstance(x, str) and x for x in t)):
            return False
        if t[0] == 'not checked':
            continue
        wide.add(t[0])
        byte.add(t[1])
    # Every table named is present, and every one present is named.
    if set(part['wide']) != wide or set(part['bytes']) != byte:
        return False
    return (all(ctype_unpacked(part['wide'], k, wide_whole) is not None
                for k in wide)
            and all(ctype_unpacked(part['bytes'], k, bytes_whole) is not None
                    for k in byte))


def ctype_unpacked(tables, key, whole):
    """The raw bytes of tables[key], when they unpack, their sha256 is the
    key and whole() says they are of their kind's shape; else None."""
    packed = tables[key]
    if not isinstance(packed, str):
        return None
    try:
        raw = zlib.decompress(base64.b64decode(packed.encode('ascii'),
                                               validate=True))
    except (ValueError, zlib.error, UnicodeError):
        return None
    if hashlib.sha256(raw).hexdigest() != key or not whole(raw):
        return None
    return raw


def converter_part_whole(part, use):
    """Is the converter part of the shape converter_part() writes: one
    entry per encoding of CONVERTER_CODESETS, each asked under the first of
    its locales by name in postgres_use, or under none where there is none;
    iconv_open's answer of one of its forms; and each measured list one
    value per accepted sequence?"""
    if not (isinstance(part, dict) and set(part) == set(CONVERTER_CODESETS)):
        return False
    first = first_locales(use)
    # Values measured over other sequences are not read here: load()
    # refuses them as such, whatever their number.
    return all(entry_whole(e, cs, first, lambda e, cs: (
        e[4] != sequence_digest(cs) or converter_unpacked(e[3], cs) is not None))
        for cs, e in part.items())


def entry_whole(e, cs, first, values):
    """Is e an entry of the shape converter_of(), back_of() and
    utf8_forward_of() write for the encoding cs: [state, iconv_open's
    answer of one of its forms, the first locale of cs by name in
    postgres_use (first) or None, detail, digest], and, measured, a sha256
    and values(e, cs) true?"""
    if not (isinstance(e, list) and len(e) == 5 and e[0] in CONVERTER_STATES
            and isinstance(e[1], list) and len(e[1]) == 2
            and e[1][0] in ICONV_STATES
            and ((isinstance(e[1][1], str) and bool(e[1][1]))
                 if e[1][0] == 'fails' else e[1][1] is None)):
        return False
    # Each asks under the locale it was handed, and is handed none only
    # where the machine lists none of the encoding; with none, it measures
    # nothing, and says not checked only when glibc could not be asked.
    if e[2] != first.get(cs):
        return False
    if e[0] == 'no locale' and e[2] is not None:
        return False
    if e[2] is None and not (e[0] == 'no locale' or e[1][0] == 'not asked'):
        return False
    if e[1][0] == 'not asked' and e[0] != 'not checked':
        return False
    if e[0] == 'no locale':
        return e[3] is None and e[4] is None
    if e[0] == 'not checked':
        return isinstance(e[3], str) and bool(e[3]) and e[4] is None
    return isinstance(e[4], str) and SHA256.fullmatch(e[4]) is not None \
        and bool(values(e, cs))


def back_part_whole(part, use):
    """Is the back part of the shape round_trip_parts() writes: one entry
    per encoding of BACK_CODESETS, each of entry_whole's shape, and each
    measured table one back_unpacked reads?"""
    if not (isinstance(part, dict) and set(part) == set(BACK_CODESETS)):
        return False
    first = first_locales(use)
    return all(entry_whole(e, cs, first, lambda e, cs: (
        e[4] != points_digest() or back_unpacked(e[3], cs) is not None))
        for cs, e in part.items())


def unpacked_raw(packed):
    """The bytes pack() packed, or None."""
    if not isinstance(packed, str):
        return None
    try:
        return zlib.decompress(base64.b64decode(packed.encode('ascii'),
                                                validate=True))
    except (ValueError, zlib.error, UnicodeError):
        return None


def read_varint(raw, i):
    """(the number varint() wrote at raw[i], the index past it), or None
    when raw ends inside it."""
    n = shift = 0
    while i < len(raw):
        b = raw[i]
        n |= (b & 0x7F) << shift
        i += 1
        if not b & 0x80:
            return n, i
        shift += 7
    return None


def is_back_point(c):
    """Is c a character of BACK_POINTS: a Unicode scalar value but NUL?"""
    return 0 < c < 0x110000 and not 0xD800 <= c <= 0xDFFF


BACK_TABLES = {}   # back_unpacked's answers, by encoding and packed text


def back_unpacked(packed, codeset):
    """{code point: its bytes, or None for a refusal} of a measured back
    table: the characters whose answer is not back_reference's, ascending,
    each a character of BACK_POINTS, of at most MB_LEN_MAX bytes; None when
    the table does not unpack to that. Kept per process by the very text
    it read, so that the tests, which load the same table hundreds of
    times, read it once, and handed out read-only: two machines with the
    same table get the same answer."""
    if not isinstance(packed, str):
        return None
    key = (codeset, packed)
    if key not in BACK_TABLES:
        got = back_read(packed, codeset)
        BACK_TABLES[key] = None if got is None else types.MappingProxyType(got)
    return BACK_TABLES[key]


def back_read(packed, codeset):
    """back_unpacked's answer, read each time."""
    raw = unpacked_raw(packed)
    if raw is None:
        return None
    out, i, prev = {}, 0, 0
    while i < len(raw):
        step = read_varint(raw, i)
        if step is None or step[0] == 0:
            return None
        c, i = prev + step[0], step[1]
        if not is_back_point(c) or i >= len(raw):
            return None
        k = raw[i]
        i += 1
        if k == REFUSED_MARK:
            got = None
        elif k <= MB_LEN_MAX and i + k <= len(raw):
            got = raw[i:i + k]
            i += k
        else:
            return None
        if got == back_reference(codeset, c):
            return None
        out[c] = got
        prev = c
    return out


def forward_unpacked(packed):
    """{code point: what mbrtowc gave for its UTF-8, 0 for a refusal} of
    UTF-8's measured forward table: the characters not read as themselves,
    ascending, each of BACK_POINTS, each value below 2**31 (glibc's wchar_t
    holds 31 bits); None when the table does not unpack to that."""
    raw = unpacked_raw(packed)
    if raw is None:
        return None
    out, i, prev = {}, 0, 0
    while i < len(raw):
        step = read_varint(raw, i)
        if step is None or step[0] == 0:
            return None
        c = prev + step[0]
        value = read_varint(raw, step[1])
        if (value is None or not is_back_point(c) or value[0] == c
                or value[0] >= 0x80000000):
            return None
        out[c], i, prev = value[0], value[1], c
    return out


def converter_unpacked(packed, codeset):
    """The values of a measured entry, one per accepted sequence of the
    encoding, each 0 or what mbrtowc wrote into a wchar_t (glibc's are
    of 31 bits); None when they do not unpack to that."""
    if not isinstance(packed, str):
        return None
    try:
        raw = zlib.decompress(base64.b64decode(packed.encode('ascii'),
                                               validate=True))
    except (ValueError, zlib.error, UnicodeError):
        return None
    got = unpack_order(raw)
    if (got is None or len(got) != len(accepted_sequences(codeset))
            or not all(0 <= c < 0x80000000 for c in got)):
        return None
    return got


def bytes_whole(raw):
    """toupper, tolower and one row of 0 and 1 per class, 256 bytes each."""
    return (len(raw) == CTYPE_BYTES
            and raw[512:].translate(None, b'\x00\x01') == b'')


def wide_whole(raw):
    """ctype_tables' JSON: each map a list of [code point, another value it
    maps to], ascending by code point, and each class of CTYPE_CLASSES a list
    of runs [first, last] of code points, ascending and apart. Every value
    is a code point of CODEPOINTS, which is what was measured, and no run
    holds a surrogate."""
    try:
        w = json.loads(raw.decode('ascii'))
    except ValueError:
        return False

    def point(c):
        return type(c) is int and 0 < c < 0x110000 and not 0xD800 <= c <= 0xDFFF

    def mapping(pairs):
        return (isinstance(pairs, list)
                and all(isinstance(p, list) and len(p) == 2 and point(p[0])
                        and point(p[1]) and p[0] != p[1] for p in pairs)
                and all(a[0] < b[0] for a, b in zip(pairs, pairs[1:])))

    def runs(rs):
        # A run never holds the surrogates: CODEPOINTS skips them, and
        # code_point_runs ends a run at the gap.
        return (isinstance(rs, list)
                and all(isinstance(r, list) and len(r) == 2 and point(r[0])
                        and point(r[1]) and r[0] <= r[1]
                        and not r[0] < 0xD800 < r[1] for r in rs)
                and all(a[1] + 1 < b[0] for a, b in zip(rs, rs[1:])))
    return (isinstance(w, dict) and set(w) == {'upper', 'lower', 'classes'}
            and mapping(w['upper']) and mapping(w['lower'])
            and isinstance(w['classes'], dict)
            and set(w['classes']) == set(CTYPE_CLASSES)
            and all(runs(w['classes'][k]) for k in CTYPE_CLASSES))


def libc_part_whole(p):
    """Is what a file says of its machine's PostgreSQL processes of the shape
    postgres_libc() writes, with counts that add up?"""
    counts = ('processes', 'unreadable', 'no_libc', 'unnamed')
    return (isinstance(p, dict)
            and set(p) == {'looked_for', 'stale', 'other',
                           'not_checked', 'replaced'} | set(counts)
            and type(p['replaced']) is bool
            and all(type(p[k]) is int and p[k] >= 0 for k in counts)
            and isinstance(p['looked_for'], list) and p['looked_for']
            and all(isinstance(n, str) and n for n in p['looked_for'])
            and (p['not_checked'] is None
                 or (isinstance(p['not_checked'], str) and p['not_checked']))
            and all(isinstance(p[k], list)
                    and all(isinstance(s, list) and len(s) == 2
                            and type(s[0]) is int and isinstance(s[1], str)
                            for s in p[k]) for k in ('stale', 'other'))
            and len(p['stale']) + len(p['other']) + p['unreadable']
            + p['no_libc'] <= p['processes'])


STRING_LISTS = {}   # per packed list, (its strings, each framed as in an order)


def strings_of(data, digest):
    """The list of strings a locale was measured over (its 'corpus'), checked
    against that digest, and each string framed as order_digest() frames
    it: (strings, framed)."""
    packed = data['strings_data'][digest]
    if packed not in STRING_LISTS:
        try:
            strings = unpack_strings(zlib.decompress(base64.b64decode(
                packed.encode('ascii'), validate=True)))
        except (ValueError, zlib.error):
            strings = None
        if strings is None or strings_digest(strings) != digest:
            die(f'{data["path"]}: a measured list of strings does not match its '
                'digest; the file was damaged after it was written')
        STRING_LISTS[packed] = (strings, [FRAMES[len(s)] + s for s in strings])
    return STRING_LISTS[packed]


def unpacked(data, kind, digest, count=None, probes=None, strings=None):
    """One measured order or told-apart record, checked against its digest.

    The digest was taken on the machine, so a copy damaged on the way cannot
    pass for the measurement. An order is a list of places in the list of
    strings its locale was measured over (strings, from strings_of), and
    must hold each of them once (count); its digest is of the strings in
    that order. A told-apart record's digest covers the pairs it was
    measured with (probes) as well, as measured() takes it.
    """
    try:
        raw = zlib.decompress(base64.b64decode(
            data[kind + '_data'][digest].encode('ascii'), validate=True))
        if kind == 'pair':
            if hashlib.sha256(probes.encode('utf-8') + b'\n' + raw).hexdigest() == digest:
                return raw
        else:
            seq = unpack_order(raw)
            listed, framed = strings
            if (seq is not None and len(seq) == count == len(listed)
                    and min(seq) >= 0
                    and hashlib.sha256(b''.join(map(framed.__getitem__, seq)))
                    .hexdigest() == digest):
                return seq
    except (ValueError, OverflowError, IndexError, zlib.error):
        # A damaged copy fails here, as a number out of range, bytes that do
        # not decompress, or text that is not base64.
        pass
    die(f'{data["path"]}: a measured {kind} record does not match its digest; '
        'the file was damaged after it was written')


def new_positions(old_seq, new_seq):
    """Where each string of the old order stands in the new one. A string is
    a number, its place in the list measured (stored_strings); the table
    goes as far as the largest."""
    position = [0] * (max(new_seq, default=-1) + 1)
    for i, c in enumerate(new_seq):
        position[c] = i
    return [position[c] for c in old_seq]


def reordering(old_seq, new_seq):
    """(positions, old_at, steps, apart) of two orders of the same
    characters: where each character of the old order stands in the new one;
    where in the old order each place of the new one was; the step from each
    character's new place to the next one's; and 1 where that step is not 1,
    that is, where two neighbours of the old order are not neighbours, in
    that order, in the new one. Worked out once for every use."""
    positions = new_positions(old_seq, new_seq)
    old_at = [0] * len(positions)
    for i, p in enumerate(positions):
        old_at[p] = i
    steps = list(map(operator.sub, positions[1:], positions))
    return positions, old_at, steps, bytes(map((1).__ne__, steps))


def kept_in_order(positions, apart=None):
    """1 for each character of the old order that is among the most that
    kept their relative order: the longest increasing subsequence of their
    new positions.

    Patience sorting, with two shortcuts that leave the answer as it was:
    once a character goes on the end, the rest of its run of consecutive
    positions goes on after it, in one step; and the subsequence is read
    back a run at a time.
    """
    n = len(positions)
    tail_positions, tail_indexes = [], []
    previous = [-1] * n
    # 1 for an index appended right after the index before it, as part of a
    # run; its previous is that index.
    batched = bytearray(n)
    if apart is None:
        apart = bytes(map((1).__ne__, map(operator.sub, positions[1:], positions)))
    ends = apart + ONE
    last = -1           # tail_positions[-1]
    i = 0
    while i < n:
        p = positions[i]
        if p > last:
            k = len(tail_positions)
            j = ends.find(1, i) + 1
            tail_positions.extend(positions[i:j])
            tail_indexes.extend(range(i, j))
            previous[i] = tail_indexes[k - 1] if k else -1
            batched[i + 1:j] = ONE * (j - i - 1)
            last = positions[j - 1]
            i = j
            continue
        k = bisect.bisect_left(tail_positions, p)
        tail_positions[k] = p
        tail_indexes[k] = i
        if k == len(tail_positions) - 1:
            last = p
        previous[i] = tail_indexes[k - 1] if k else -1
        i += 1
    kept = bytearray(n)
    i = tail_indexes[-1] if tail_indexes else -1
    while i >= 0:
        if batched[i]:
            start = batched.rfind(0, 0, i)
            kept[start:i + 1] = ONE * (i - start + 1)
            i = previous[start]
        else:
            kept[i] = 1
            i = previous[i]
    return kept


def in_a_reversed_pair(positions):
    """1 for each character of the old order that the two orders put on
    different sides of at least one other character, ties broken by the
    bytes as PostgreSQL breaks them.

    Unlike the moved characters, this does not depend on a choice: in ko_KR
    one character moved, and it and the 4,888 it moved past are each in such
    a pair. A character is in none exactly when every character before it in
    one order is before it in the other, which is what the two passes check:
    the largest new position before it, and the smallest after it.
    """
    n = len(positions)
    flag = bytearray(n)
    largest = -1
    for i, p in enumerate(positions):
        if largest > p:
            flag[i] = 1
        elif p > largest:
            largest = p
    smallest = n
    for i in range(n - 1, -1, -1):
        p = positions[i]
        if smallest < p:
            flag[i] = 1
        elif p < smallest:
            smallest = p
    return flag


def witnesses(old_seq, new_seq, moves, kept):
    """For each character that moved, one that kept its place and that the
    two orders put on the other side of it: the nearest such in the new
    order. There is always one, or the longest subsequence would not be the
    longest: a moved character that no kept character crossed could join
    it."""
    positions, old_at = moves[:2]
    kept_new = [p for p, k in zip(positions, kept) if k]   # increasing
    out = {}
    i = kept.find(0)
    while i >= 0:
        p = positions[i]
        j = bisect.bisect_left(kept_new, p)
        if j and old_at[kept_new[j - 1]] > i:
            out[old_seq[i]] = (new_seq[kept_new[j - 1]], '<')
        elif j < len(kept_new) and old_at[kept_new[j]] < i:
            out[old_seq[i]] = (new_seq[kept_new[j]], '>')
        else:
            raise ValueError(f'no kept string crosses string {old_seq[i]}')
        i = kept.find(0, i + 1)
    return out


def uncompared_levels(old_probes, new_probes):
    """The levels a told-apart record cannot be compared at: no pair measured
    them on one machine ('?'), or the pairs differ. A level shown not to exist
    on both ('none') is not one."""
    a, b = old_probes.split(' '), new_probes.split(' ')
    return tuple(k for k in range(3)
                 if a[k] != b[k] or '?' in (a[k], b[k]))


def comparable_levels(old_probes, new_probes):
    """The levels (0 letters, 1 accent, 2 case) measured with the same pair on
    both machines. Only there does a told-apart record mean the same thing on
    both sides; where the pairs differ, that is reported on its own."""
    a, b = old_probes.split(' '), new_probes.split(' ')
    return tuple(k for k in range(3)
                 if a[k] == b[k] and a[k] not in ('?', 'none'))


def relation_tables(levels):
    """Two bytes.translate tables over told-apart records. The first gives
    the relation over the levels compared: bit 0 when strcoll does not call
    the two equal, bit 1 + k when they differ at least as strongly as the
    pair of level k. The second gives 1 where that pair compared equal,
    which says nothing about the level, or where the record says the level
    had no pair, which a level compared on both machines had: either way two
    records that differ there are a pair the comparison cannot decide, never
    one it can drop."""
    rel, unsure = bytearray(256), bytearray(256)
    for v in range(256):
        r = 0 if v & 1 else 1
        for k in levels:
            f = (v >> (1 + 2 * k)) & 3
            if f == 0:
                r |= 2 << k
            elif f != 2:
                unsure[v] = 1
        rel[v] = r
    return bytes(rel), bytes(unsure)


def strength(rel):
    """0 tied, 1 told apart by less than every level compared, 2 + (2 - k)
    told apart at least as strongly as level k: higher is stronger."""
    if not rel & 1:
        return 0
    for k in range(3):
        if rel >> (1 + k) & 1:
            return 4 - k
    return 1


class Between:
    """How two characters of one order that are not neighbours are told
    apart, worked out from the neighbours between them: they tie only if
    every neighbour between them ties, and they differ at least as strongly
    as a level if some neighbour between them does.

    That holds for characters glibc weighs at every level, and is only
    trusted in one direction (level_changes): where glibc ignores a character
    at some level, a two-letter string compares the probe letter with the
    other character instead, and a strong neighbour between two characters
    does not make them differ strongly. Measured with strcoll on the three
    fixtures, 2026-10-18: a weaker relation worked out this way held for
    3,405 pairs of 3,405, a stronger one failed for 395 of 23,591.
    """

    def __init__(self, rel, unsure, bits):
        self.rel, self.unsure, self.bits = rel, unsure, bits
        self.counts = None

    def relation(self, i, j):
        """(relation, unsure) of the characters at positions i < j."""
        if j - i <= 64:
            r = 0
            for v in self.rel[i:j]:
                r |= v
            return r, 1 in self.unsure[i:j]
        if self.counts is None:
            self.counts = {}
            for b in self.bits:
                column = bytes((v >> b) & 1 for v in range(256))
                self.counts[b] = [0] + list(itertools.accumulate(
                    self.rel.translate(column)))
            self.counts['unsure'] = [0] + list(itertools.accumulate(self.unsure))
        r = 0
        for b in self.bits:
            if self.counts[b][j] - self.counts[b][i]:
                r |= 1 << b
        return r, self.counts['unsure'][j] - self.counts['unsure'][i] > 0


def level_changes(old_seq, old_told, new_seq, new_told, levels, moves=None):
    """Pairs told apart at a different level on the two machines.

    ([(side, first, last, old relation, new relation)], [(x, y)]): the
    changes, as runs of pairs that follow one another in one order (pair i
    is the i-th character of that order and the one after it; side 'both'
    and 'old' count in the old order, 'new' in the new one) and change alike;
    then the pairs whose change the measurement cannot decide. moves is
    reordering() of the two orders, or None when they are the same.

    A pair of neighbours in both orders is compared record to record, over
    the levels compared. A pair of neighbours in one order only, kept in the
    same order by the other, is compared with what the characters between
    them say there (Between); that is a change only when the other machine
    tells them apart more weakly, the one direction that reading can be
    trusted in. The other direction goes to the second list. So the ten Oriya
    digits of or_IN, RHEL 8 -> RHEL 9, are named: each was a neighbour of its
    ASCII digit, told apart like an accent, and on RHEL 9 seven zeros of other
    scripts stand between them, each told apart from the next by less than
    case ("0A" against U+0B66 "a" turns round; strcoll on the fixtures).
    """
    rel_table, unsure_table = relation_tables(levels)
    old_rel, old_unsure = old_told.translate(rel_table), old_told.translate(unsure_table)
    new_rel, new_unsure = new_told.translate(rel_table), new_told.translate(unsure_table)
    bits = (0,) + tuple(1 + k for k in levels)
    runs, undecided = [], []

    def change(side, i, before, now):
        last = runs[-1] if runs else None
        if (last and last[0] == side and last[2] == i - 1
                and last[3] == before and last[4] == now):
            last[2] = i
        else:
            runs.append([side, i, i, before, now])

    def weigh(seq, i, mine, mine_unsure, theirs, theirs_unsure, side):
        # theirs & ~1: a level worked out between, which only says "at least
        # this strongly" when every character between is weighed at it; the
        # real relation can be weaker, a change. Measured with strcoll on the
        # fixtures: 23 of 1,977 such equal readings were changes.
        if mine_unsure or theirs_unsure:
            undecided.append((seq[i], seq[i + 1]))
        elif strength(theirs) < strength(mine):
            change(side, i, *((mine, theirs) if side == 'old' else (theirs, mine)))
        elif theirs != mine or theirs & ~1:
            undecided.append((seq[i], seq[i + 1]))

    if moves is None:
        aligned, aligned_rel, aligned_unsure = new_told, new_rel, new_unsure
        positions = old_at = steps = None
        moved_apart = bytes(len(old_rel))
    else:
        positions, old_at, steps, moved_apart = moves
        # The new record from each character to the one after it there; the
        # last character has none, and its pair is never a neighbour pair.
        aligned = bytes(map((new_told + bytes(1)).__getitem__, positions[:-1]))
        aligned_rel = aligned.translate(rel_table)
        aligned_unsure = aligned.translate(unsure_table)
    # Pairs of neighbours in both orders whose record differs, and neither
    # record holds an equal answer, are found as runs: each byte the two
    # records side by side, or 0, and a run of one same byte is one row.
    size = len(old_rel)
    old_n, aligned_n = int.from_bytes(old_rel, 'big'), int.from_bytes(aligned_rel, 'big')
    unsure_n = int.from_bytes(old_unsure, 'big') | int.from_bytes(aligned_unsure, 'big')
    changed_n = int.from_bytes((old_n ^ aligned_n).to_bytes(size, 'big').translate(NONZERO), 'big')
    apart_n = int.from_bytes(moved_apart, 'big')
    both_n = changed_n & ~apart_n & ~unsure_n
    # Every record is below 16, so shifting the whole by four bits moves each
    # byte into its own upper half; a byte of 0 or 1 times 255 is 0 or 255.
    key = (((old_n << 4) | aligned_n) & (both_n * 255)).to_bytes(size, 'big')
    for m in SAME_BYTE_RUNS.finditer(key):
        runs.append(['both', m.start(), m.end() - 1, key[m.start()] >> 4,
                     key[m.start()] & 15])
    # The rest are looked at one by one: pairs that stopped being neighbours,
    # and neighbours whose records differ at all, the raw bytes, while one
    # holds an answer that cannot be compared. The relation of two such
    # records can read the same where the bytes do not; they are undecided.
    raw_n = int.from_bytes(old_told, 'big') ^ int.from_bytes(aligned, 'big')
    raw_changed_n = int.from_bytes(raw_n.to_bytes(size, 'big').translate(NONZERO), 'big')
    mark = (apart_n | (raw_changed_n & unsure_n)).to_bytes(size, 'big')
    new_between = old_between = None
    i = mark.find(1)
    while i >= 0:
        if steps is None or steps[i] == 1:
            undecided.append((old_seq[i], old_seq[i + 1]))
        elif steps[i] > 0:
            if new_between is None:
                new_between = Between(new_rel, new_unsure, bits)
            a = positions[i]
            theirs, theirs_unsure = new_between.relation(a, a + steps[i])
            weigh(old_seq, i, old_rel[i], old_unsure[i], theirs, theirs_unsure,
                  'old')
        i = mark.find(1, i + 1)
    runs.sort(key=lambda r: r[1])
    if steps is not None:
        apart = bytes(map((1).__lt__, map(operator.sub, old_at[1:], old_at)))
        j = apart.find(1)
        while j >= 0:
            if old_between is None:
                old_between = Between(old_rel, old_unsure, bits)
            a, b = old_at[j], old_at[j + 1]
            theirs, theirs_unsure = old_between.relation(a, b)
            weigh(new_seq, j, new_rel[j], new_unsure[j], theirs, theirs_unsure,
                  'new')
            j = apart.find(1, j + 1)
    return runs, undecided


def output_encoding():
    """The encoding of this process's output, as Python names it."""
    return sys.stdout.encoding or 'ascii'


def glyph(cp, encoding=None):
    """The character itself, where it is visible and an output of ENCODING
    (this process's own, where none is given) can print it."""
    ch = chr(cp)
    if unicodedata.category(ch)[0] not in 'LNPS':
        return ''
    try:
        ch.encode(encoding or output_encoding())
    except (UnicodeError, LookupError):
        return ''
    return ch


def character(cp, encoding=None):
    """'W (U+0057 LATIN CAPITAL LETTER W)', as glyph shows W."""
    name = unicodedata.name(chr(cp), '')
    detail = f'U+{cp:04X} {name}' if name else f'U+{cp:04X}'
    g = glyph(cp, encoding)
    return f'{g} ({detail})' if g else detail


def short_character(cp, encoding=None):
    """'W (U+0057)', as glyph shows W."""
    g = glyph(cp, encoding)
    return f'{g} (U+{cp:04X})' if g else f'U+{cp:04X}'


def named_short(token, encoding=None):
    """'W (U+0057)' of a string the data name 'U+0057', as glyph shows W on
    an output of ENCODING; one they name by its bytes, 'bytes 80', as it
    is."""
    return (short_character(code_point(token), encoding)
            if token.startswith('U+') else token)


def named_long(token, encoding=None):
    """'W (U+0057 LATIN CAPITAL LETTER W)' of 'U+0057', as named_short."""
    return (character(code_point(token), encoding)
            if token.startswith('U+') else token)


def named_glyph(token, encoding=None):
    """The character itself of 'U+0057' where an output of ENCODING can
    print it, else its name in the data."""
    return (glyph(code_point(token), encoding) or token
            if token.startswith('U+') else token)


def named_whole(text):
    """TEXT with its blanks as NUL, which report_lines() and wrapped() never
    break at and print as blanks: a string is never cut from its code
    point, nor a run inside."""
    return text.replace(' ', '\0')


def run_named(first, last):
    """A run of strings as the outputs write it, from the names the data
    give its first and its last: 'U+0041..U+005A', 'bytes 80..FF', or the
    one string."""
    if first == last:
        return first
    return first + '..' + (last[len('bytes '):]
                           if last.startswith('bytes ') else last)


def runs_named(runs):
    """RUNS, the runs the data hold, by ', ', each one whole (named_whole)."""
    return ', '.join(named_whole(run_named(a, b)) for a, b in runs)


def run_strings(first, last):
    """The name of every string of a run of the data, from its first to its
    last: characters of consecutive code points, or strings of one length
    whose bytes, read as a number, follow one another (Names)."""
    if first.startswith('U+'):
        return [f'U+{c:04X}' for c in range(code_point(first),
                                            code_point(last) + 1)]
    a, b = (bytes.fromhex(x[len('bytes '):]) for x in (first, last))
    return ['bytes ' + spaced(v.to_bytes(len(a), 'big')) for v in range(
        int.from_bytes(a, 'big'), int.from_bytes(b, 'big') + 1)]


def without_codeset(name):
    """The name with its encoding part removed: 'sv_FI.iso885915@euro' ->
    'sv_FI@euro'. The rule of normalize_libc_locale_name in PostgreSQL's
    collationcmds.c (the same at REL_14_24 and REL_18_6)."""
    return re.sub(r'\.[A-Za-z0-9-]*', '', name)


def postgres_names(locales):
    """For each locale, the other names PostgreSQL may know it by.

    {locale: (collation alias or None, database locale spelling or None)}.
    Importing the system locales, PostgreSQL also creates each one under its
    name without the encoding part, for the locale's own encoding, unless a
    collation of that name already exists for that encoding or for every
    encoding (C, POSIX, default); candidates are taken in the order of their
    locale names and the first wins. So in a UTF-8 database "ko_KR" is
    ko_KR.utf8, while `locale -a` gives the name ko_KR to a different,
    EUC-KR locale, and in a LATIN9 database "sv_SE" is sv_SE.iso885915.
    PostgreSQL imports no locale whose encoding it does not know (TIS-620),
    allows only on the client (BIG5) or reads as SQL_ASCII (US-ASCII)
    (pg_import_system_collations, collationcmds.c:606-615@REL_13_23,
    :715-729@REL_18_6), so none of those gets an alias.

    A database's own locale is written as initdb was given it, most often
    with the encoding spelled as glibc prints it (ko_KR.UTF-8); glibc reads
    that the same as ko_KR.utf8, since it compares encoding names in lower
    case without punctuation (_nl_normalize_codeset). That spelling is given
    for every name that carries an encoding part.
    """
    by_codeset = {}
    for n, r in locales.items():
        if r.get('codeset'):
            by_codeset.setdefault(r['codeset'], []).append(n)
    names = {}
    for codeset, group in by_codeset.items():
        imported = postgres_reach(codeset) == 'imported'
        taken = set(group) | {'C', 'POSIX', 'default'}
        for n in sorted(group):
            alias = without_codeset(n)
            if imported and alias != n and alias not in taken:
                taken.add(alias)
            else:
                alias = None
            head, at, modifier = n.partition('@')
            base, dot, _ = head.partition('.')
            spelling = base + '.' + codeset + at + modifier if dot else None
            names[n] = (alias, spelling)
    return names


def heading(locales):
    """The locale names of one change, each with its encoding: LOCALES,
    {name: {'codeset': {'old', 'new'}}} (change_groups), 'unknown' where not
    read."""
    by_codeset = {}
    for name in sorted(locales):
        before, now = (locales[name]['codeset'][s] for s in ('old', 'new'))
        if before == now:
            label = 'encoding unknown' if before == 'unknown' else before
        else:
            label = (f'{"encoding unknown" if before == "unknown" else before}'
                     f' before, {now} now')
        by_codeset.setdefault(label, []).append(shown(name))
    return '; '.join(f'{", ".join(group)} ({label})'
                     for label, group in sorted(by_codeset.items()))


def postgres_reach(codeset):
    """Where PostgreSQL 13 to 18 lets a locale of codeset be used:
    'imported' for an encoding a database can have, other than SQL_ASCII
    (pg_import_system_collations makes a collation of it, and a database or
    CREATE COLLATION of that encoding may use it); 'anywhere' for one it does
    not know or reads as SQL_ASCII (US-ASCII), which it never imports and
    which check_encoding_locale_matches lets a database, or CREATE
    COLLATION, of any encoding use; 'superuser' for one it allows only on
    the client, which it never imports and lets a database, or CREATE
    COLLATION, use only in SQL_ASCII, set there by initdb or by a superuser
    running the command, whoever then uses it
    (initdb.c:2264-2278, dbcommands.c:1596-1634, collationcmds.c:346-347
    and :715-729@REL_18_6; dbcommands.c:766-804, collationcmds.c:232-233 and
    :606-615@REL_13_23)."""
    client_only, known, _ = postgres_codesets()
    enc = codeset.upper()
    if enc not in known or enc == 'US-ASCII':
        return 'anywhere'
    if enc in client_only:
        return 'superuser'
    return 'imported'


def postgres_of(names, pg_names, locales):
    """{name: (codeset, alias, spelling, reach)}: for each locale of NAMES,
    its encoding on the machine of LOCALES (None where not read), the
    collation alias and database locale spelling PostgreSQL may know it by
    (postgres_names; None where it has none), and where PostgreSQL lets it
    be used (postgres_reach). The one place that works these out, for the
    data every output prints them from (postgres_data)."""
    out = {}
    for name in names:
        # An encoding that was not read keeps the line as it was: the names
        # come from the alias and spelling alone.
        # C and POSIX are collations of every encoding already, whatever
        # glibc calls their encoding (ANSI_X3.4-1968).
        codeset = locales.get(name, {}).get('codeset')
        reach = ('imported' if not codeset or name in ('C', 'POSIX')
                 else postgres_reach(codeset))
        alias, spelling = pg_names.get(name, (None, None))
        out[name] = (codeset, alias, spelling, reach)
    return out


def postgres_data(names, pg_names, locales):
    """{name: {'codeset', 'alias', 'spelling', 'reach'}}: postgres_of's
    entry of each locale of NAMES as data, 'unknown' for an encoding not
    read and 'none' for a name PostgreSQL does not give it: what the `!!`
    of the locales not known to be unchanged, and the groups of what changed
    (named_groups), hold of the names their "also" lines print, which also_from
    gives (postgres_entries); and what the Answer holds of every locale of the
    old machine, from which the characters file closes each group
    (also_rows) and the SQL files take their names (sql_drawn)."""
    return {x: {'codeset': c or 'unknown', 'alias': a or 'none',
                'spelling': sp or 'none', 'reach': r}
            for x, (c, a, sp, r) in postgres_of(names, pg_names,
                                                locales).items()}


# postgres_data's entry of a name the old machine does not hold.
NO_POSTGRES = {'codeset': 'unknown', 'alias': 'none', 'spelling': 'none',
               'reach': 'imported'}


def postgres_entries(data):
    """postgres_of's entries again from postgres_data's DATA."""
    def nm(v):
        return None if v in ('none', 'unknown') else v
    return {x: (nm(d['codeset']), nm(d['alias']), nm(d['spelling']),
                d['reach']) for x, d in data.items()}


def also_from(names, entries):
    """What else a PostgreSQL user may call the locales NAMES, and, for those
    PostgreSQL never imports, where a database or CREATE COLLATION can use
    them, from each one's entry of ENTRIES (postgres_of); None where nothing
    is to say."""
    aliases, spellings = {}, []
    elsewhere = {'anywhere': ([], []), 'superuser': ([], [])}
    for name in sorted(names):
        codeset, alias, spelling, reach = entries[name]
        if alias:
            aliases.setdefault(codeset, []).append(f'"{alias}"')
        if reach == 'superuser':
            if spelling and spelling not in names:
                elsewhere[reach][1].append(spelling)
        elif spelling and spelling not in names and spelling not in spellings:
            spellings.append(spelling)
        if reach != 'imported':
            elsewhere[reach][0].append(name)
    parts = []
    for codeset, group in sorted(aliases.items()):
        word = 'collation' if len(group) == 1 else 'collations'
        parts.append(f'{word} {", ".join(group)} where the database encoding '
                     f'is {codeset}')
    if spellings:
        word = 'database locale' if len(spellings) == 1 else 'database locales'
        parts.append(f'{word} {", ".join(spellings)}')
    for reach, (group, spelt) in elsewhere.items():
        if not group:
            continue
        if len(group) < len(names):
            which = ', '.join(shown(n) for n in group)
        else:
            which = 'this name' if len(group) == 1 else 'these names'
        if reach == 'anywhere':
            parts.append(f'{which} in a database of any encoding, as its '
                         'locale or in CREATE COLLATION')
        else:
            also = (f', also spelt {", ".join(spelt)},' if spelt else '')
            parts.append(f'{which}{also} only in a SQL_ASCII database, as its '
                         'locale or in CREATE COLLATION, which only initdb or '
                         'a superuser can set')
    return ALSO + '; '.join(parts) if parts else None


NAMES = {}   # per list of strings, encoding and charmap table, a Names


class Names:
    """How the comparison names the strings of one list (stored_strings)
    under a locale of one encoding: a string glibc reads as characters, by
    those characters, and any other by its bytes in hexadecimal ('bytes
    80'). Worked out once per list, encoding and table (names_for).

    What glibc reads (points): in UTF-8, a valid UTF-8 sequence, decoded as
    glibc's converter for UTF-8 decodes it, by rule and with no charmap
    (wcsmbsload.c:173-190, gconv_simple.c:717-801@2.39); in any other
    encoding, the bytes cut one way only into sequences of CHARMAP, the
    table of the old machine's charmap for the encoding
    (MachineCharmaps.table), and nothing at all without that table, so no
    string is named as a character glibc's charmap does not give it
    (TIS-620 has none at 80 to 9F). What names a string decides no order:
    the orders compare places in the list, the same on both machines. The
    SQL files take a string's bytes back from its name (token_bytes).

    The strings are listed characters first, by code point, then the
    others, shorter first and then by their bytes (rank); a run is
    characters of consecutive code points, or other strings of one length
    whose bytes, read as a number, follow one another, as glibc's charmaps
    write a range.
    """

    def __init__(self, strings, codeset, charmap=None):
        self.strings = strings
        self.codeset = codeset
        self.charmap = charmap if codeset != 'UTF-8' else None
        self.longest = max(map(len, self.charmap), default=0) \
            if self.charmap else 0
        cps = [self.code_point(s) for s in strings]
        chars = [i for i, c in enumerate(cps) if c is not None]
        chars.sort(key=cps.__getitem__)
        others = [i for i, c in enumerate(cps) if c is None]
        others.sort(key=lambda i: (len(strings[i]), strings[i]))
        self.cps = cps
        self.other = bytes(c is None for c in cps)
        self.display = chars + others
        self.rank = [0] * len(strings)
        for p, i in enumerate(self.display):
            self.rank[i] = p
        # 1 where the string in each place of display follows the one before
        # it in a run: the next code point, or, for the others, the same
        # length and the next number its bytes make. No other string follows
        # the last character: its key is a length shifted past every code
        # point.
        keys = ([cps[i] for i in chars]
                + [len(strings[i]) << 40 | int.from_bytes(strings[i], 'big')
                   for i in others])
        self.follows = b'\0' + bytes(map((1).__eq__,
                                         map(operator.sub, keys[1:], keys)))

    def points(self, s):
        """The code points glibc reads these bytes as, or None: the one
        place that decides it (code_point, sequence_points). Bytes that cut
        into the charmap's sequences in more than one way are None too."""
        if not s:
            return None
        if self.codeset == 'UTF-8':
            try:
                return tuple(map(ord, s.decode('utf-8')))
            except UnicodeDecodeError:
                return None
        if not self.charmap:
            return None
        # ways[i]: (how many cuts of s[:i], up to 2; its points when one)
        ways = [(1, ())] + [(0, None)] * len(s)
        for i in range(1, len(s) + 1):
            count, got = 0, None
            for k in range(1, min(self.longest, i) + 1):
                before = ways[i - k]
                cp = self.charmap.get(s[i - k:i]) if before[0] else None
                if cp is not None:
                    count += before[0]
                    got = before[1] + (cp,) if before[1] is not None else None
            ways[i] = (min(count, 2), got if count == 1 else None)
        return ways[-1][1] if ways[-1][0] == 1 else None

    def code_point(self, s):
        """The character glibc reads these bytes as, or None."""
        p = self.points(s)
        return p[0] if p is not None and len(p) == 1 else None


def count_words(chars, others, noun='character(s)'):
    """'3 character(s)', or '3 character(s) and 2 other string(s)', or
    '2 other string(s)' where no character is among them: a count of
    change_data's, as the outputs print it."""
    if not others:
        return f'{chars:,} {noun}'
    if not chars:
        return f'{others:,} other string(s)'
    return f'{chars:,} {noun} and {others:,} other string(s)'


def string_token(names, e):
    """The string at E of NAMES as the data name it: 'U+0057', or 'bytes
    80' for a string that is not a character."""
    c = names.cps[e]
    if c is not None:
        return f'U+{c:04X}'
    return 'bytes ' + spaced(names.strings[e])


def names_for(strings, codeset, charmap=None):
    key = (id(strings), codeset, id(charmap))
    got = NAMES.get(key)
    if got is None or got[0] is not strings or got[1] is not charmap:
        NAMES[key] = got = (strings, charmap, Names(strings, codeset, charmap))
    return got[2]


class Naming:
    """One locale's strings, in the order its Names list them, and the runs
    they make."""

    def __init__(self, names):
        self.names = names

    def ordered(self, elements):
        """The strings, characters first by code point, then the others."""
        return sorted(elements, key=self.names.rank.__getitem__)

    def runs(self, elements):
        """[(first, last)] of the runs the strings make, in the order the
        report lists them."""
        names = self.names
        n = len(names.strings)
        marked = bytearray(n)
        for e in elements:
            marked[names.rank[e]] = 1
        if not n:
            return []
        mask = (1 << 8 * n) - 1
        m, f = int.from_bytes(marked, 'big'), int.from_bytes(names.follows, 'big')
        # A byte's neighbour before it is the byte above it in the number.
        starts = (m & ~((m >> 8) & f)).to_bytes(n, 'big')
        ends = (m & ~(((m << 8) & mask) & ((f << 8) & mask))).to_bytes(n, 'big')
        out, s = [], starts.find(1)
        while s >= 0:
            e = ends.find(1, s)
            out.append((names.display[s], names.display[e]))
            s = starts.find(1, e + 1)
        return out

    def chain_runs(self, chain):
        """[(first, last)] of a chain of neighbours, in the chain's own order,
        which need not be the report's: each pair of the chain is two strings
        that follow one another in it, so the runs keep them in that order,
        joining only a string that follows the one before it in a run."""
        names, out = self.names, []
        for e in chain:
            p = names.rank[e]
            if out and p == names.rank[out[-1][1]] + 1 and names.follows[p]:
                out[-1][1] = e
            else:
                out.append([e, e])
        return [tuple(r) for r in out]


def text_token(names, s):
    """A text of one or several characters, such as a test text read from
    the sort tables, as the data name it: its code points ('U+00DC U+0057',
    as SEVERAL_CHARACTERS says), or its bytes where they cannot be read as
    characters (Names.points)."""
    p = names.points(s)
    if p is None:
        return 'bytes ' + spaced(s)
    return ' '.join(f'U+{c:04X}' for c in p)


def probe_token(names, s):
    """A probe's string as the data name it: 'U+0061', or 'bytes 80' where
    this comparison cannot name it as a character of the locale's encoding
    (Names.code_point)."""
    c = names.code_point(s)
    return f'U+{c:04X}' if c is not None else 'bytes ' + spaced(s)


def probe_data(spec, names):
    """[{'level', 'state', ...}] of one machine's probe pairs, letters,
    accents and case: 'pair' with the two strings and whether the level
    is compared from the end, 'none' where the level does not exist,
    'not measured' where no pair measured it."""
    out = []
    for level, token in zip(LEVEL_NAMES, spec.split(' ')):
        if token == '?':
            out.append({'level': level, 'state': 'not measured'})
        elif token == 'none':
            out.append({'level': level, 'state': 'none'})
        else:
            lo, hi = (bytes.fromhex(h) for h in token[:-1].split('.'))
            out.append({'level': level, 'state': 'pair',
                        'pair': [probe_token(names, lo),
                                 probe_token(names, hi)],
                        'from_the_end': token[-1] == '<'})
    return out


def readable_probes(levels, said):
    """probe_data's levels as 'letters a/b, accent a/U+00E1 from the end,
    case a/A', each string as SAID gives it (named_glyph)."""
    words = []
    for word, x in zip(('letters', 'accent', 'case'), levels):
        if x['state'] == 'not measured':
            words.append(f'{word} not measured')
        elif x['state'] == 'none':
            words.append(f'{word} none')
        else:
            words.append(f'{word} {"/".join(map(said, x["pair"]))}'
                         + (' from the end' if x['from_the_end'] else ''))
    return ', '.join(words)


def code_point_runs(cps):
    """[(first, last)] of runs of consecutive code points, in order."""
    runs = []
    for c in cps:
        if runs and c == runs[-1][1] + 1:
            runs[-1][1] = c
        else:
            runs.append([c, c])
    return runs


def columns(text):
    """The terminal columns text takes: 2 for a wide or full-width
    character (Unicode East Asian Width W or F, such as 七 or 힣), 0 for a
    combining mark, 1 for the rest."""
    return sum(0 if unicodedata.combining(c) else
               2 if unicodedata.east_asian_width(c) in 'WF' else 1
               for c in text)


def wrap_columns(text, width=70, **kw):
    """textwrap.wrap, with width in terminal columns rather than
    characters: each wide character carries a pad that textwrap counts and
    the lines drop (16.337). The pad is a control character the text does
    not hold; a text that holds all eight is cut by characters, as
    textwrap cuts it. A combining mark still counts one, which can only
    make a line shorter. A word of wide characters wider than the line,
    cut inside (break_long_words), can leave a line one column too wide:
    nothing this tool prints holds such a word."""
    pad = next((c for c in '\x01\x02\x03\x04\x05\x06\x07\x08'
                if c not in text), None)
    if pad is None:
        return textwrap.wrap(text, width, **kw)
    padded = ''.join(c + pad if unicodedata.east_asian_width(c) in 'WF'
                     else c for c in text)
    return [line.replace(pad, '') for line in textwrap.wrap(padded, width, **kw)]


def fill_columns(text, width=70, **kw):
    """textwrap.fill, in terminal columns (wrap_columns)."""
    return '\n'.join(wrap_columns(text, width, **kw))


def report_lines(text, indent):
    """A line of a change, cut to fit the report beside its four spaces, and
    never inside a run of strings (named_whole)."""
    return [line.replace('\0', ' ') for line in wrap_columns(
        text, width=74, initial_indent=indent, subsequent_indent=indent + '  ',
        break_on_hyphens=False, break_long_words=False)]


# How many levels of a sort table step 11 names, from 1 (RELATION_WORDS'
# 'table k'): as many as any locale has on the RHEL 8, 9 and 10 machines
# this project measured. glibc takes up to 32 (ld-collate.c:1572
# @glibc-2.34); a locale whose table has more on a machine is not
# measured (table_levels_over).
TABLE_LEVELS = 4
RELATION_WORDS = {
    'not at all': 'not at all (the bytes decide)',
    'told apart': 'told apart',
    **{'less than ' + LEVEL_NAMES[k]: 'by less than '
       + ('a letter', 'an accent', 'case')[k] for k in range(3)},
    **{' or '.join(LEVEL_NAMES[a:b + 1]): ' or '.join(
        ('as different letters', 'like an accent', 'by case')[a:b + 1])
       for a in range(3) for b in range(a, 3)},
    # Read from the sort tables (table_state): the level, from 1, glibc
    # tells the two strings apart at, and whether one is the beginning of
    # the other there; a machine that compares bytes.
    **{f'table {k}': f'at level {k}'
       for k in range(1, TABLE_LEVELS + 1)},
    **{f'table {k} start': f'at level {k}, one the beginning of the other'
       for k in range(1, TABLE_LEVELS + 1)},
    'bytes': 'by their bytes',
    'bytes start': 'by their bytes, one the beginning of the other'}
# A pair read the same on both machines whose test text sorts differently
# (table_witness: text after or before them, or each beside the other;
# the exact decision's or the search's: the same text before and after
# both).
SAME_WORDS = 'the same on both machines'
AFTER_WORDS = 'but text beside them sorts them differently'
# The relations of a machine that compares bytes and of a table's first
# level, which table_pair_changes reads as one relation (level 0 of both)
# and table_state names apart.
BYTES_AS_LEVEL_1 = ({'bytes', 'table 1'}, {'bytes start', 'table 1 start'})


def same_relation(before, now):
    """Whether two table_states, the old machine's and the new one's, are
    one relation: the same state, or bytes against a table's level 1."""
    return before == now or {before, now} in BYTES_AS_LEVEL_1


def same_relation_words(before, now):
    """The words of one relation (same_relation) in SAME_WORDS'
    parentheses: the state's, or each machine's where table_state names
    them apart."""
    if before == now:
        return RELATION_WORDS[now]
    return (f'on the old machine {RELATION_WORDS[before]}; on the new '
            f'machine {RELATION_WORDS[now]}')
# A pair read the same on both machines that text beside it may sort
# otherwise, for which no test text was found (table_pair_changes'
# undecided), whatever route put it there. The words name no route: each
# pair's reasons (REASON_WORDS) say why.
NOT_DECIDED = ('this run could not show from the two sort tables that '
               'text beside them sorts them alike on both machines, and '
               'no test text found sorts them differently')
# Why a pair read from the sort tables is not decided (ExactDecision): a
# code written where the decision gives up, the machine whose table gives
# the reason ('old', 'new', or 'none' where the reason is no one
# machine's), and whether it is a reason of the pair with text beside it
# that the decision derived (a join), at any depth.
Reason = collections.namedtuple('Reason', 'machine code beside')
# The one list of reason codes, in the order the characters file gives
# them (report_data reads its keys), and the words it prints. A code
# ending in ' tie' is its namesake's reason for a derived pair that ties
# on both machines, which no level tells apart.
REASON_WORDS = {
    'backward': 'a piece of one of the two is compared backward at a level '
                'up to the one that tells them apart',
    'backward tie': 'a piece of one of the two is compared backward at a '
                    'level',
    'ends': 'the two end with a different number of pieces that weigh '
            'nothing at a level that decides how text after them is read',
    'position mixed': 'a level up to the one that tells them apart '
                      'compares some pieces by position and others not',
    'position mixed tie': 'a level compares some pieces by position and '
                          'others not',
    'position': 'the level that tells them apart is compared by position',
    'pieces': 'the two are read as pieces that differ in number or in '
              'how a level reads them, or a piece of them is compared '
              'backward at the level that tells them apart',
    'table backward': 'a sort table compares pieces backward at the level '
                      'that tells them apart, and the two tables differ in '
                      'their pieces or in how that level reads them',
    'element witness': "the decision's model found pieces after them that "
                       'would sort them differently, but the text made of '
                       'them, compared whole, does not show it, or a sort '
                       'table cannot read it',
    'joins': 'text before or after them joins one of them into one '
             'sequence',
    'cycle': 'text beside them leads back to the same pair',
    'limit': 'deciding it reached one of step 11\'s limits',
    'automaton': 'the reading of text after them could not settle it',
    'unread': 'a sort table cannot read a text the decision needs',
    'witness': "the decision's test text sorts the same on both machines",
    'derived': 'they are told apart differently',
}


def reason_data(reasons):
    """[{'machine', 'reason', 'beside'}] of a pair the decision left
    undecided (REASONS, its Reasons): one per code and beside, the
    machines joined (old and new: 'both'), in REASON_WORDS' order, the
    pair's own before those of a pair derived from it. No reasons, or a
    code or machine outside the lists, raises."""
    if not reasons:
        raise LookupError('a pair not decided with no reason')
    got = {}
    for r in reasons:
        if not isinstance(r, Reason) or r.code not in REASON_WORDS or \
                r.machine not in ('old', 'new', 'none') or \
                not isinstance(r.beside, bool):
            raise LookupError(f'not a reason: {r!r}')
        got.setdefault((r.beside, r.code), set()).add(r.machine)
    out = []
    for beside in (False, True):
        for code in REASON_WORDS:
            ms = got.get((beside, code))
            if ms:
                m = ('both' if {'old', 'new'} <= ms else
                     'old' if 'old' in ms else 'new' if 'new' in ms
                     else 'none')
                out.append({'machine': m, 'reason': code,
                            'beside': beside})
    return out


def reason_text(rs):
    """The words of reason_data's RS, as the characters file prints
    them."""
    return '; '.join(
        ('on both machines, ' if r['machine'] == 'both' else
         '' if r['machine'] == 'none' else
         f'on the {r["machine"]} machine, ')
        + ('for the pair with that text beside it, ' if r['beside'] else '')
        + REASON_WORDS[r['reason']]
        for r in rs)

def relation_state(rel, levels):
    """How two strings are told apart, over the levels compared, as one of
    RELATION_WORDS: not at all; at a level, or somewhere between levels
    where one between them is not compared; less than the weakest level
    compared; or only told apart, where no level is compared."""
    if not rel & 1:
        return 'not at all'
    stronger = -1       # the strongest level compared that does not tell them apart
    for k in range(3):
        if k in levels:
            if rel >> (1 + k) & 1:
                # Somewhere between that level and this one; a level whose
                # pair differs on the two machines cannot narrow it.
                return ' or '.join(LEVEL_NAMES[stronger + 1:k + 1])
            stronger = k
    return 'less than ' + LEVEL_NAMES[stronger] if levels else 'told apart'


def test_level(before, now, levels):
    """(level, sign before, sign now) of the first of LEVELS whose answer
    differs between before and now, and how the test pair of that level sorts
    on each machine ('<' where the two are told apart at least as strongly as
    that level); None when no level compared shows the change."""
    for k in levels:
        if (before ^ now) >> (1 + k) & 1:
            return (k, '<' if before >> (1 + k) & 1 else '>',
                    '<' if now >> (1 + k) & 1 else '>')
    return None


MEASURED = {'both': 'on both machines',
            'old': 'on the old machine; the new one by the characters between',
            'new': 'on the new machine; the old one by the characters between',
            'table': "read from both machines' sort tables"}


# --- what a comparison found, and how each output prints it -------------------
#
# A comparison's answer is one list of findings, each a (kind, data): for
# every changed locale what changed in it (locale_findings), and for the run
# what is not known to be unchanged and what a reader must be warned of
# (run_findings). The report, the summary and the characters file are printed
# from its data alone, as the run's database gives it back or, by hand, as
# compare holds it (Answer; report_text, summary_text, characters_text), and
# the SQL files from it and SqlFacts (sql_drawn): the changes through
# LOCALE_KINDS, each `!!` and the lines of the checks a place at a time
# (Places). A kind with no entry, or a finding an output never printed, raises
# before the report is printed: the file and the summary are not second
# accounts of the comparison that could say less than the report.


def locale_findings(old, new, o, n, naming, tables=None, route=None):
    """[(kind, data)]: what changed between two measurements of a locale, in
    the order the report prints it.

    What moved and how many strings sort differently against another are
    found when the order changed; how pairs of strings are told apart,
    when the records or the order changed. A pair neither the measurement
    nor the sort tables can decide is a finding of its own, never dropped:
    the locale changed either way, and a reader of the list must know it
    is not the whole of what may differ.

    TABLES is table_gate's answer for the locale's group: read from the
    two sort tables (table_pair_changes), or why not, which a line says
    ('not from tables') before the pairs are compared as before by the
    measured test pairs; never for 'code', which the run says once. None:
    no answer was asked (a caller that compares no tables), as before.
    ROUTE, a list where given, gets how the pairs were compared:
    'tables', 'measured' (the line says why) or 'run' (the run's `!!`
    says why, 'code'), from where it is decided here.
    """
    strings = strings_of(old, o['corpus'])
    old_seq = unpacked(old, 'order', o['order'], o['chars'], strings=strings)
    same_order = n['order'] == o['order']
    new_seq = old_seq if same_order else unpacked(
        new, 'order', n['order'], n['chars'], strings=strings_of(new, n['corpus']))
    found = []
    if same_order:
        moved, moves = [], None
        found.append(('moved', {'moved': moved, 'runs': [], 'partner': {}}))
    else:
        moves = reordering(old_seq, new_seq)
        positions, old_at = moves[:2]
        kept = kept_in_order(positions, moves[3])
        moved = naming.ordered(c for c, k in zip(old_seq, kept) if not k)
        found.append(('moved', {
            'moved': moved, 'runs': naming.runs(moved),
            'partner': witnesses(old_seq, new_seq, moves, kept)}))
    if moved:
        flags = in_a_reversed_pair(positions)
        flagged = list(itertools.compress(old_seq, flags))
        found.append(('reversed', {'flagged': flagged,
                                   'all': len(flagged) == len(old_seq),
                                   'runs': naming.runs(flagged)}))
    unfit = tables if isinstance(tables, TableUnfit) else None
    if isinstance(tables, tuple):
        try:
            changes, undecided, proven = table_pair_changes(
                old_seq, new_seq, moves, tables[1], tables[2], strings[0],
                o['codeset'], tables[3],
                unpacked(old, 'pair', o['pairs'], probes=o['probes']),
                unpacked(new, 'pair', n['pairs'], probes=n['probes']))
        except TableUnfit as x:
            unfit = x
        else:
            if route is not None:
                route.append('tables')
            return found + table_findings(
                changes, undecided, proven, old_seq, new_seq, moves,
                moved, None if same_order else kept, naming)
    if unfit is not None and unfit.key != 'code':
        found.append(('not from tables', {
            'unfit': unfit, 'text': table_unfit_text(unfit, naming.names)}))
    if route is not None:
        route.append('run' if unfit is not None and unfit.key == 'code'
                     else 'measured')
    probes_differ = o['probes'] != n['probes']
    if probes_differ:
        found.append(('probes changed', {'before': o['probes'],
                                         'now': n['probes']}))
    if o['pairs'] != n['pairs'] or not same_order:
        levels = comparable_levels(o['probes'], n['probes'])
        old_told = unpacked(old, 'pair', o['pairs'], probes=o['probes'])
        new_told = unpacked(new, 'pair', n['pairs'], probes=n['probes'])
        changes, undecided = level_changes(old_seq, old_told, new_seq,
                                           new_told, levels, moves)
        # What the pairs are compared by, when not by every level: a level
        # whose pair differs is the finding above; one no pair measured is
        # said here. Either way it is not compared, and says so.
        left_out = uncompared_levels(o['probes'], n['probes'])
        if left_out:
            found.append(('left out', {'levels': levels, 'left_out': left_out,
                                       'probes_differ': probes_differ}))
        count = sum(last - first + 1 for side, first, last, b_, n_ in changes)
        if count:
            chains = []
            for side, first, last, before, now in changes:
                seq = new_seq if side == 'new' else old_seq
                chains.append((naming.chain_runs(seq[first:last + 2]), before,
                               now, side))
            pairs = None
            if count <= LIST_LIMIT:
                pairs = [(seq[i], seq[i + 1], before, now)
                         for side, first, last, before, now in changes
                         for seq in [new_seq if side == 'new' else old_seq]
                         for i in range(first, last + 1)]
            found.append(('told apart', {'count': count, 'pairs': pairs,
                                         'chains': chains,
                                         'levels': levels}))
            if moved:
                # The strings these pairs name that did not move, marked by
                # their place in the old order.
                named = bytearray(len(old_seq))
                for side, first, last, b_, n_ in changes:
                    if side == 'new':
                        for i in range(first, last + 2):
                            named[old_at[i]] = 1
                    else:
                        named[first:last + 2] = ONE * (last - first + 2)
                still = list(itertools.compress(
                    old_seq, bytes(map(operator.and_, named, kept))))
                if still:
                    found.append(('did not move', {
                        'still': still, 'runs': naming.runs(still)}))
        if undecided:
            found.append(('undecided', {'pairs': undecided}))
    return found


def table_findings(changes, undecided, proven, old_seq, new_seq, moves,
                   moved, kept, naming):
    """locale_findings' told apart, did not move, no test text, undecided
    and proven of pairs read from the sort tables (table_pair_changes'
    runs, undecided and proven). No test text: the first pair of each
    chain told apart differently that no test text shows."""
    found = []
    count = sum(r[2] - r[1] + 1 for r in changes)
    if count:
        chains = []
        for side, first, last, before, now, w in changes:
            seq = new_seq if side == 'new' else old_seq
            tb = None
            if w is not None:
                a, b, so, sn = w
                sg = '<>'
                tb = ((a,), (b,), sg[so > 0], sg[sn > 0])
            chains.append((naming.chain_runs(seq[first:last + 2]), before,
                           now, tb, side))
        pairs = None
        if count <= LIST_LIMIT:
            pairs = [(seq[i], seq[i + 1], before, now)
                     for side, first, last, before, now, w in changes
                     for seq in [new_seq if side == 'new' else old_seq]
                     for i in range(first, last + 1)]
        found.append(('told apart', {'count': count, 'pairs': pairs,
                                     'chains': chains, 'levels': None,
                                     'table': True}))
        if moved:
            old_at = moves[1]
            named = bytearray(len(old_seq))
            for side, first, last, b_, n_, w in changes:
                if side == 'new':
                    for i in range(first, last + 2):
                        named[old_at[i]] = 1
                else:
                    named[first:last + 2] = ONE * (last - first + 2)
            still = list(itertools.compress(
                old_seq, bytes(map(operator.and_, named, kept))))
            if still:
                found.append(('did not move', {'still': still,
                                               'runs': naming.runs(still)}))
        bare = [(seq[first], seq[first + 1])
                for side, first, last, before, now, w in changes
                if w is None
                for seq in [new_seq if side == 'new' else old_seq]]
        if bare:
            found.append(('no test text', {'pairs': bare}))
    if undecided:
        found.append(('undecided', {
            'pairs': [(a, b) for a, b, r, rel in undecided], 'table': True,
            'reasons': [r for a, b, r, rel in undecided],
            'relations': [rel for a, b, r, rel in undecided]}))
    if proven:
        found.append(('proven', {'count': proven}))
    return found


def run_size(first, last):
    """How many strings a run of the data holds, from its FIRST to its LAST
    (run_strings)."""
    a, b = (code_point(x) if x.startswith('U+') else
            int(x[len('bytes '):].replace(' ', ''), 16) for x in (first, last))
    return b - a + 1


def moved_data(runs):
    """The data of what moved, from RUNS, [(first, last, the string that kept
    its place the first is tested against, how the first sorted against it on
    the old machine)], which the run's database keeps a row each: how many
    strings, of them characters and other strings, and how the report lists
    them (LIST_LIMIT)."""
    chars, others = (sum(run_size(a, b) for a, b, _, _ in runs
                         if a.startswith('U+') == whole)
                     for whole in (True, False))
    count = chars + others
    return {'kind': 'moved', 'count': count, 'characters': chars,
            'other_strings': others, 'runs': [[a, b] for a, b, _, _ in runs],
            'against': [[w, sign] for _, _, w, sign in runs],
            'listed': ('none' if not count else 'each' if count <= LIST_LIMIT
                       else 'runs' if len(runs) <= LIST_LIMIT
                       else 'too many')}


def change_data(found, naming, probes):
    """[{'kind', ...}]: the data of a locale's findings (locale_findings), in
    their order, which every output is printed from (change_text, change_rows,
    group_tests), the strings named through NAMING.
    Moved, reversed and did not move get how many strings each holds, of them
    characters and other strings (Names.other), and their runs; moved, for
    each run, the string that kept its place its first is tested against, and
    how that first sorted against it before (witnesses), and runs that do not
    hold as many strings as moved are refused (LookupError); undecided its
    pairs and why (the measurement cannot decide them, or the sort tables
    cannot: then each pair's reasons, reason_data's, and both machines'
    relations, table_state's); no test text its pairs; proven how many pairs;
    each string as string_token names it, and moved and did not move how the
    report lists them (LIST_LIMIT). Not from tables gets why the pairs were not
    read from the sort tables (its TableUnfit's key) and the words its line
    prints. Probes changed gets each machine's probe pairs (probe_data); left
    out the levels compared and those left out; told apart how many pairs, the
    levels compared, the pairs where the report lists them (LIST_LIMIT), and
    every chain of neighbours with how it was told apart before and now
    (relation_state), the machine it was measured on and its test pair
    (test_level; the pairs it is taken from are written once, the old
    machine's, PROBES' probe_data), or 'none' where no level
    compared shows the change. Read from the sort tables, told apart compares
    ['table'], each chain's before and now are table_state's, it is measured
    'table', and its test is the text table_witness found, at level 'table',
    with its two strings as text_token names them ('text'), or 'none'."""
    names = naming.names

    def split(elements):
        others = sum(map(names.other.__getitem__, elements))
        return {'count': len(elements), 'characters': len(elements) - others,
                'other_strings': others}

    def runs(rs):
        return [[string_token(names, a), string_token(names, b)]
                for a, b in rs]

    out = []
    for kind, d in found:
        if kind == 'moved':
            x = moved_data([(
                string_token(names, a), string_token(names, b),
                string_token(names, d['partner'][a][0]), d['partner'][a][1])
                for a, b in d['runs']])
            if x['count'] != len(d['moved']):
                raise LookupError(f'{len(d["moved"])} strings moved, and '
                                  f'their runs hold {x["count"]}')
        elif kind == 'reversed':
            x = {'kind': kind, **split(d['flagged']), 'all': d['all'],
                 'runs': runs(d['runs'])}
        elif kind == 'did not move':
            x = {'kind': kind, **split(d['still']), 'runs': runs(d['runs']),
                 'listed': 'runs' if len(d['runs']) <= LIST_LIMIT
                 else 'too many'}
        elif kind == 'undecided':
            x = {'kind': kind, 'count': len(d['pairs']),
                 'pairs': runs(d['pairs']),
                 'why': 'tables' if d.get('table') else 'measured'}
            if d.get('table'):
                x['reasons'] = d['reasons']
                x['relations'] = d['relations']
        elif kind == 'proven':
            x = {'kind': kind,
                 'alike_with_the_same_text_before_and_after_both':
                 d['count']}
        elif kind == 'no test text':
            x = {'kind': kind, 'count': len(d['pairs']),
                 'pairs': runs(d['pairs'])}
        elif kind == 'not from tables':
            x = {'kind': kind, 'why': d['unfit'].key, 'text': d['text']}
        elif kind == 'probes changed':
            x = {'kind': kind, 'before': probe_data(d['before'], names),
                 'now': probe_data(d['now'], names)}
        elif kind == 'left out':
            x = {'kind': kind,
                 'compared': [LEVEL_NAMES[k] for k in d['levels']],
                 'left_out': [LEVEL_NAMES[k] for k in d['left_out']]}
        elif kind == 'told apart' and d.get('table'):
            chains = [{'runs': runs(chain), 'before': before, 'now': now,
                       'measured': 'table',
                       'test': ({'state': 'none'} if tb is None else
                                {'state': 'pair', 'level': 'table',
                                 'before': tb[2], 'now': tb[3],
                                 'text': [text_token(names, t)
                                          for t, in tb[:2]]})}
                      for chain, before, now, tb, side in d['chains']]
            x = {'kind': kind, 'count': d['count'], 'compared': ['table'],
                 'probes': probe_data(probes, names),
                 'listed': 'too many' if d['pairs'] is None else 'each',
                 'pairs': [{'strings': [string_token(names, a),
                                        string_token(names, b)],
                            'before': before, 'now': now}
                           for a, b, before, now in d['pairs'] or []],
                 'chains': chains}
        elif kind == 'told apart':
            lv = d['levels']
            chains = []
            for chain, before, now, side in d['chains']:
                got = test_level(before, now, lv)
                if got is None:
                    test = {'state': 'none'}
                else:
                    test = {'state': 'pair', 'level': LEVEL_NAMES[got[0]],
                            'before': got[1], 'now': got[2]}
                chains.append({'runs': runs(chain),
                               'before': relation_state(before, lv),
                               'now': relation_state(now, lv),
                               'measured': side, 'test': test})
            x = {'kind': kind, 'count': d['count'],
                 'compared': [LEVEL_NAMES[k] for k in lv],
                 'probes': probe_data(probes, names),
                 'listed': 'too many' if d['pairs'] is None else 'each',
                 'pairs': [{'strings': [string_token(names, a),
                                        string_token(names, b)],
                            'before': relation_state(before, lv),
                            'now': relation_state(now, lv)}
                           for a, b, before, now in d['pairs'] or []],
                 'chains': chains}
        else:
            raise LookupError(f'no data for a finding of kind {kind!r}')
        out.append(x)
    return out


def names_bytes(findings):
    """Whether FINDINGS (change_data) name or count a string that is not a
    character, which puts OTHER_STRINGS under the changes (a sort table that
    names one puts it there too, groups_note): the one rule for step 11's
    findings, over every string the outputs name or count: what moved and the
    string each run is tested against, what sorts differently, what did not
    move, the pairs no measurement or sort table decides, every string of a
    chain of neighbours told apart differently and its test (the two strings
    of the probe pair of its level or, read from the sort tables, its test
    text), the first pair of each chain no test text shows, the strings the
    line of pairs not read from the tables names, and the probe pairs that
    changed."""
    def named(x):
        kind = x['kind']
        if kind == 'moved':
            yield from (w for w, _ in x['against'])
        if kind in ('moved', 'reversed', 'did not move'):
            yield from (a for a, b in x['runs'])
        elif kind in ('undecided', 'no test text'):
            yield from itertools.chain.from_iterable(x['pairs'])
        elif kind == 'probes changed':
            for e in x['before'] + x['now']:
                yield from e.get('pair', ())
        elif kind == 'not from tables':
            yield from getattr(x['text'], 'values', {}).get('strings', ())
        elif kind == 'told apart':
            pairs = {e['level']: e.get('pair', ()) for e in x['probes']}
            for c in x['chains']:
                yield from (a for a, b in c['runs'])
                yield from c['test'].get('text', ())
                yield from pairs.get(c['test'].get('level'), ())
        elif kind not in ('left out', 'proven'):
            raise LookupError(f'no rule for the strings of kind {kind!r}')
    return any(t.startswith('bytes ') for x in findings for t in named(x))


def moved_lines(x, how):
    if x['listed'] == 'none':
        return ['no character moved']
    if x['listed'] == 'each':
        return ([f'{counts_of(x)} moved:']
                + [line for a, b in x['runs'] for t in run_strings(a, b)
                   for line in report_lines(named_long(t, how.encoding),
                                            '  ')])
    if x['listed'] == 'runs':
        return report_lines(f'{counts_of(x, "characters")} moved: '
                            f'{runs_named(x["runs"])}', '')
    return report_lines(f'{counts_of(x, "characters")} moved, too many '
                        'to list here', '')


def counts_of(x, noun='character(s)'):
    """count_words of one entry of change_data."""
    return count_words(x['characters'], x['other_strings'], noun)


def moved_brief(x, how):
    if x['listed'] == 'none':
        return ['no character moved']
    if x['listed'] == 'each':
        return [f'{counts_of(x)} moved: ' + ', '.join(
            named_short(t, how.encoding)
            for a, b in x['runs'] for t in run_strings(a, b))]
    return [f'{counts_of(x, "characters")} moved']


def moved_rows(x, how):
    """A run of moved strings and its test pair: the first of the run and
    a string that kept its place, which the two orders put on opposite
    sides of it."""
    rows = []
    for i, (a, b) in enumerate(x['runs']):
        w, sign = x['against'][i]
        rows.append(('moved', run_named(a, b), '-', f'{a} / {w}', sign,
                     '>' if sign == '<' else '<', MEASURED['both']))
    return rows


def moved_sql(x):
    """One test per run of moved strings: moved_rows' pair."""
    return [('test', (a,), (w,), sign, '>' if sign == '<' else '<', 'both')
            for (a, b), (w, sign) in zip(x['runs'], x['against'])]


def reversed_lines(x, how):
    everyone = 'all ' if x['all'] else ''
    return report_lines(f'{everyone}{counts_of(x)} sort '
                        'differently against at least one other', '')


def reversed_brief(x, how):
    return [f'{x["count"]:,} sort differently against another']


def reversed_rows(x, how):
    return [('sorts differently', run_named(a, b), '-', '-', '-', '-',
             MEASURED['both']) for a, b in x['runs']]


def reversed_sql(x):
    # Each sorts differently against a string that moved, and each run of
    # those is tested (moved_sql).
    return []


PROBES_CHANGED = ('the pairs that tell letters, accents and case apart here '
                  'are told apart differently themselves')


def probes_lines(x, how):
    def said(token):
        return named_glyph(token, how.encoding)
    return (report_lines(PROBES_CHANGED + ':', '')
            + report_lines(f'before: {readable_probes(x["before"], said)}',
                           '  ')
            + report_lines(f'now:    {readable_probes(x["now"], said)}',
                           '  '))


def probes_brief(x, how):
    return [PROBES_CHANGED.replace(' here ', ' ')]


def probes_rows(x, how):
    def said(token):
        return named_glyph(token, how.encoding)
    return [('pairs changed', '-',
             (f'before: {readable_probes(x["before"], said)}; '
              f'now: {readable_probes(x["now"], said)}')
             .translate(TEXT_ESCAPES), '-', '-', '-', '-')]


def probes_sql(x):
    return [('untested', None, PROBES_CHANGED.replace(' here ', ' ')
             + ', which no test here checks')]


def compared_by(x):
    return ' and '.join(x['compared'])


def left_out_lines(x, how):
    named = compared_by(x)
    if how.probes_changed:
        # Under the changed pairs, whose lines say why.
        return [f'  so pairs are compared only by {named}' if x['compared']
                else '  so no pair can be compared']
    return [(f'pairs are compared only by {named}' if x['compared']
             else 'no pair can be compared') + ': no pair measured '
            + ' and '.join(x['left_out'])]


def left_out_brief(x, how):
    return [f'pairs compared only by {compared_by(x)}' if x['compared']
            else 'no pair compared']


def left_out_rows(x, how):
    return [('not compared', '-', ' and '.join(x['left_out']), '-', '-', '-',
             '-')]


def left_out_sql(x):
    # Not a change: a level no pair measured, which the report names.
    return []


def told_apart_lines(x, how):
    if x['listed'] == 'too many':
        return [f'{x["count"]:,} pairs told apart differently, too many to '
                'list here']
    return ([f'{x["count"]} pair(s) told apart differently:']
            + [line for p in x['pairs'] for line in report_lines(
                f'{pair_named(p["strings"], how)}: '
                + (f'{SAME_WORDS} '
                   f'({same_relation_words(p["before"], p["now"])}), '
                   f'{AFTER_WORDS}'
                   if same_relation(p['before'], p['now']) else
                   f'before {RELATION_WORDS[p["before"]]}, now '
                   f'{RELATION_WORDS[p["now"]]}'), '  ')])


def pair_named(pair, how):
    """'W (U+0057) and w (U+0077)' of a PAIR the data name, each name
    whole (named_whole)."""
    return ' and '.join(named_whole(named_short(t, how.encoding))
                        for t in pair)


def told_apart_brief(x, how):
    if x['listed'] == 'too many':
        return [f'{x["count"]:,} pairs told apart differently']
    return [f'{x["count"]} pair(s) told apart differently: '
            + ', '.join(pair_named(p['strings'], how) for p in x['pairs'])]


def second_of(runs):
    """The second string of a chain of neighbours, as the data name it, from
    its RUNS: the one after the first in its run, or the first of the next
    run (Naming.chain_runs)."""
    a, b = runs[0]
    if a == b:
        return runs[1][0]
    if a.startswith('U+'):
        return f'U+{code_point(a) + 1:04X}'
    raw = bytes.fromhex(a[len('bytes '):])
    return 'bytes ' + spaced((int.from_bytes(raw, 'big') + 1).to_bytes(
        len(raw), 'big'))


def tested_parts(chain, probes):
    """The two strings whose order shows how the first two strings of a CHAIN
    are told apart (change_data's), each as its parts, named as the data name
    them: its test text, read from the sort tables, of one part; or the
    strings the measurement compared, of three, in the order apart() compares
    them: the string measured, SEPARATOR's bytes and one string of the pair of
    the level, taken from PROBES (probe_data), or that string first where the
    level is compared from the end (16.187)."""
    test = chain['test']
    if 'text' in test:
        a, b = test['text']
        return (a,), (b,)
    pair = next(e for e in probes if e['level'] == test['level'])
    lo, hi = pair['pair']
    x, y = chain['runs'][0][0], second_of(chain['runs'])
    sep = 'bytes ' + spaced(SEPARATOR)
    if pair['from_the_end']:
        return (hi, sep, x), (lo, sep, y)
    return (x, sep, hi), (y, sep, lo)


def tested_strings(chain, probes):
    """'a / b', the two strings of tested_parts, each named in its parts
    joined by ' + '."""
    return ' / '.join(' + '.join(parts)
                      for parts in tested_parts(chain, probes))


def told_apart_rows(x, how):
    """A chain of neighbours told apart differently, with its test where
    it has one: the test pair of its first two strings where a level
    compared shows the change, or, read from the sort tables, the test
    text table_witness found."""
    rows = []
    for c in x['chains']:
        tested = c['test']['state'] == 'pair'
        rows.append(('told apart differently',
                     ', '.join(run_named(a, b) for a, b in c['runs']),
                     (f'{SAME_WORDS} '
                      f'({same_relation_words(c["before"], c["now"])}), '
                      f'{AFTER_WORDS}'
                      if same_relation(c['before'], c['now']) else
                      f'{RELATION_WORDS[c["before"]]} -> '
                      f'{RELATION_WORDS[c["now"]]}'),
                     tested_strings(c, x['probes']) if tested else '-',
                     c['test']['before'] if tested else '-',
                     c['test']['now'] if tested else '-',
                     MEASURED[c['measured']]))
    return rows


def told_apart_sql(x):
    """A test per chain that has one (told_apart_rows' test, in its parts):
    the test pair a level compared shows, labelled by the machine(s) it was
    measured on ('old', 'new' or 'both'), or the test text read from the sort
    tables, labelled 'table', the tables' answer and not a measurement of
    either machine; the others counted."""
    tests = [('test', *tested_parts(c, x['probes']), c['test']['before'],
              c['test']['now'], c['measured'])
             for c in x['chains'] if c['test']['state'] == 'pair']
    none = len(x['chains']) - len(tests)
    if none:
        tests.append(('untested', none, NO_TEST_TEXT
                      if x['compared'] == ['table'] else
                      'chain(s) of neighbours told apart '
                      'differently at no level a measured pair compares'))
    return tests


def among(x):
    return f'among them {counts_of(x)} that did not move'


def still_lines(x, how):
    if x['listed'] == 'runs':
        return report_lines(f'{among(x)}: {runs_named(x["runs"])}', '  ')
    return report_lines(f'{among(x)}, too many to list here', '  ')


def still_brief(x, how):
    if x['listed'] == 'runs':
        return [f'{among(x)}: {runs_named(x["runs"])}']
    return [among(x)]


def still_rows(x, how):
    # No rows of their own: they are the strings of the told-apart rows
    # that no moved row names, each in the chain that shows how it changed.
    return []


def still_sql(x):
    # The strings of the chains told_apart_sql tests.
    return []


def undecided_lines(x, how):
    if x['why'] == 'tables':
        # Each pair's reasons are its row's how in the characters file.
        return report_lines(f'{x["count"]:,} more pair(s) not '
                            f'decided: {NOT_DECIDED}'
                            + ("; the characters file gives each pair's "
                               'reason' if how.filed else ''), '')
    return report_lines(f'{x["count"]:,} more pair(s) may be told '
                        'apart differently; what was measured cannot '
                        'decide', '')


def undecided_brief(x, how):
    if x['why'] == 'tables':
        return [f'{x["count"]:,} more pair(s) the sort tables cannot '
                'decide']
    return [f'{x["count"]:,} more pair(s) the measurement cannot '
            'decide']


def undecided_rows(x, how):
    # Two strings, by ", " as a chain of them is: "U+x U+y" is one string
    # of several characters (SEVERAL_CHARACTERS).
    if x['why'] != 'tables':
        return [('not decided', f'{a}, {b}',
                 'what was measured cannot decide', '-', '-', '-', '-')
                for a, b in x['pairs']]
    return [('not decided', f'{a}, {b}',
             f'{undecided_relation(rel)}; not decided: {reason_text(r)}',
             '-', '-', '-', '-')
            for (a, b), r, rel in zip(x['pairs'], x['reasons'],
                                      x['relations'])]


def undecided_relation(rel):
    """The words of the relation of a pair not decided, REL its
    table_state on the old and the new machine. A pair is undecided only
    where both machines read it alike (table_pair_changes), one relation
    (same_relation); any other two raise."""
    if same_relation(*rel):
        return f'{SAME_WORDS} ({same_relation_words(*rel)})'
    raise LookupError(f'a pair not decided read {rel[0]!r} and {rel[1]!r}')


def undecided_sql(x):
    return [('untested', x['count'], 'pair(s) of neighbours the '
             + ('sort tables' if x['why'] == 'tables' else 'measurement')
             + ' cannot decide')]


# The chains told apart differently, read from the sort tables, that no
# test text shows (table_findings' no test text): the words the SQL files
# write of them too (told_apart_sql).
NO_TEST_TEXT = ('chain(s) of neighbours told apart differently for which '
                'no test text was found')


def no_test_text_words(x, how, listed):
    """The sentence of no test text, the pairs (the first of each chain)
    where there are at most LIST_LIMIT; past it, LISTED says they are too
    many to list."""
    n = x['count']
    head = (f'of the pairs told apart differently, {n:,} {NO_TEST_TEXT}')
    if n > LIST_LIMIT:
        return head + (', too many to list here' if listed else '')
    return head + ', each named by its first pair: ' + ', '.join(
        pair_named(p, how) for p in x['pairs'])


def no_test_text_lines(x, how):
    return report_lines(no_test_text_words(x, how, True), '')


def no_test_text_brief(x, how):
    return [no_test_text_words(x, how, False)]


def no_test_text_rows(x, how):
    # Their rows are the told-apart rows with no test ('-').
    return []


def no_test_text_sql(x):
    # told_apart_sql counts them, in the words of NO_TEST_TEXT.
    return []


def proven_lines(x, how):
    # The count is in the data alone (change_data).
    return []


def proven_brief(x, how):
    return []


def proven_rows(x, how):
    return []


def proven_sql(x):
    return []


def unfit_lines(x, how):
    return report_lines(f'{NOT_FROM_TABLES}: {x["text"]}', '')


def unfit_brief(x, how):
    return [f'{NOT_FROM_TABLES}: {x["text"]}']


def unfit_rows(x, how):
    return [(NOT_FROM_TABLES, '-', x['text'], '-', '-', '-', '-')]


def unfit_sql(x):
    # The pairs compared as before give the SQL files what they give.
    return []


# kind: (lines of the report, phrases of the summary, rows of the characters
# file, each from the finding's data (change_data) and How it is printed;
# what it gives the SQL files of --sql-to, from that data too: its tests,
# ('test', the parts of a, those of b, how a sorts against b on the old
# machine and on the new one, where it was measured), the parts named as the
# data name them, and what has none, ('untested', how many or None, why)).
LOCALE_KINDS = {
    'moved': (moved_lines, moved_brief, moved_rows, moved_sql),
    'reversed': (reversed_lines, reversed_brief, reversed_rows, reversed_sql),
    'not from tables': (unfit_lines, unfit_brief, unfit_rows, unfit_sql),
    'probes changed': (probes_lines, probes_brief, probes_rows, probes_sql),
    'left out': (left_out_lines, left_out_brief, left_out_rows, left_out_sql),
    'told apart': (told_apart_lines, told_apart_brief, told_apart_rows,
                   told_apart_sql),
    'did not move': (still_lines, still_brief, still_rows, still_sql),
    'no test text': (no_test_text_lines, no_test_text_brief,
                     no_test_text_rows, no_test_text_sql),
    'undecided': (undecided_lines, undecided_brief, undecided_rows,
                  undecided_sql),
    'proven': (proven_lines, proven_brief, proven_rows, proven_sql),
}
# What the lines, phrases and rows of a finding take from outside its data: the
# encoding of the output, whether a characters file is written, and whether the
# group's probe pairs changed too.
How = collections.namedtuple('How', ['encoding', 'filed', 'probes_changed'])
REPORT, SUMMARY, FILE, SQL = 0, 1, 2, 3


def printer(table, kind, part):
    """What gives a kind of finding to one of the outputs; a kind the table
    lacks raises, rather than be left out of an output."""
    if kind not in table:
        raise LookupError(f'no way to print a finding of kind {kind!r}')
    return table[kind][part]


def describe_change(old, new, o, n, charmaps=None, tables=None, route=None):
    """What changed between two measurements of a locale: its findings as
    data (change_data), which every output is printed from (change_text,
    change_rows, group_tests). The strings are named under the old machine's
    encoding, the one a database made there holds, with the old machine's
    charmaps (CHARMAPS, a MachineCharmaps, or None). TABLES: table_gate's
    answer for the locale's group, ROUTE what locale_findings says of it."""
    naming = Naming(names_for(strings_of(old, o['corpus'])[0], o['codeset'],
                              charmap_table(charmaps, o['codeset'])))
    found = locale_findings(old, new, o, n, naming, tables, route)
    return change_data(found, naming, o['probes'])


def change_text(group, printing):
    """(lines, phrase): what the report and the summary print of one group
    of what changed, from the GROUP itself (change_groups) and PRINTING:
    what its sort table names, then its findings, in their order."""
    how = How(printing.encoding, bool(printing.characters_to),
              any(x['kind'] == 'probes changed' for x in group['findings']))
    lines, brief = [], []
    if group['sort_table']['state'] == 'changed':
        more, phrase, _ = table_change_lines(group['sort_table'],
                                             printing.encoding)
        lines, brief = list(more), [phrase]
    for x in group['findings']:
        lines += printer(LOCALE_KINDS, x['kind'], REPORT)(x, how)
        brief += printer(LOCALE_KINDS, x['kind'], SUMMARY)(x, how)
    return lines, '; '.join(brief)


def change_rows(group, printing):
    """The characters file's rows of one group of what changed, from the
    GROUP itself (change_groups) and PRINTING, in which nothing is cut
    short: what its sort table names, the first row the line and the others
    every item of it, then its findings, in their order."""
    how = How(printing.encoding, True, False)
    rows, table = [], group['sort_table']
    if table['state'] == 'changed':
        rows.append(('sort table changed', '-',
                     table_change_lines(table)[2].translate(TEXT_ESCAPES),
                     '-', '-', '-', '-'))
        rows += [('sort table changed', tok.translate(TSV_ESCAPES),
                  NAMED_HOW[kind], '-', '-', '-', 'compiled table')
                 for kind, tok in table.get('naming', {}).get('items', ())]
    for x in group['findings']:
        rows += printer(LOCALE_KINDS, x['kind'], FILE)(x, how)
    return rows


def changes_printed(groups, printing):
    """[({locale: its entry}, lines, phrase, [the places of its groups in
    GROUPS])]: each change as the report and the summary print it, groups
    whose lines are the same (change_text) under one heading, in the order
    of their locales' names."""
    alike = {}
    for k, g in enumerate(groups):
        lines, phrase = change_text(g, printing)
        locales, _, places = alike.setdefault(tuple(lines), ({}, phrase, []))
        locales.update(g['locales'])
        places.append(k)
    return sorted(((locales, list(lines), phrase, places)
                   for lines, (locales, phrase, places) in alike.items()),
                  key=lambda x: sorted(x[0]))


# Printed under the report and the summary, and at the head of the
# characters file, when a change names or counts a string that is not a
# character (names_bytes, or a sort table that names one): how such a
# string is named.
OTHER_STRINGS = ("In the sort orders, a string that this comparison cannot "
                 "name as a character of the locale's encoding is named by "
                 "its bytes in hexadecimal: bytes 80 is the single byte 80, "
                 "and bytes F0 AB A0 C0 the single string of those four "
                 "bytes. A range, such as bytes 80..FF or bytes F0 AB A0 "
                 "C0..F0 AB A0 DF, is every string of that length from the "
                 "first to the last.")
# After OTHER_STRINGS, or alone, where a sort table, or a test text read
# from the sort tables, names a string of several characters.
SEVERAL_CHARACTERS = ('A name of several code points, such as U+0063 U+0068 '
                      '(ch), is one string of those characters, in that '
                      'order.')


def names_note(in_bytes, several):
    """The note under the changes on how their names read, or None."""
    return ' '.join(([OTHER_STRINGS] if in_bytes else [])
                    + ([SEVERAL_CHARACTERS] if several else [])) or None


# Printed under the report, the summary and the characters file while no
# locale is found unchanged, or one found unchanged was not compared by its
# sort table and none was found unchanged by an identical one (CLOSING_MIXED
# when one was, CLOSING_TABLES when every one was by its table or compares
# bytes; closing_state): what two machines that agree here can still disagree
# on.
CLOSING = ('!! Not measured: a rule that shows only in strings of several '
           'letters, such as a contraction ("ch" sorted as one letter), an '
           'expansion (U+00DF, sharp s, sorted like "ss") or accents compared '
           'from the end of the word backwards, so two machines that agree '
           'here can still sort some longer strings apart. Where a character '
           'counts for nothing at some level (glibc ignores it there), how it '
           'is told apart from its neighbour is read less reliably, so a '
           'change there may go unseen.')


EARLIER = ('written by an earlier version of locale_order.py, which did not '
           'measure this; run it again on {}')


def which_machines(sides):
    """'the OLD machine', 'the NEW machine' or 'both machines'."""
    return 'both machines' if len(sides) == 2 else f'the {sides[0]} machine'


def side_of(sides):
    """'old', 'new' or 'both', of the sides which_machines names."""
    return 'both' if len(sides) == 2 else sides[0].lower()


def control_data(old, new):
    """{side: {name: {'state'[, 'error']}}}: C and POSIX on each machine
    against control_fingerprint(), one of run_store.CONTROL_STATES, with
    the error the machine recorded where it could not measure one. A file
    of any format holds them, so this needs nothing a file of an earlier
    format lacks. control_texts prints from it."""
    import run_store as rs
    order, pairs, probes = control_fingerprint()
    out = {}
    for side, data in (('old', old), ('new', new)):
        out[side] = {}
        for name in ('C', 'POSIX'):
            r = data['locales'].get(name)
            if r is None:
                got = {'state': 'not in the file'}
            elif 'error' in r:
                got = {'state': 'not measured', 'error': r['error']}
            elif (r['order'], r['pairs'], r['probes'], r['chars'],
                  r['partly']) != (order, pairs, probes,
                                   len(ONE_BYTE_STRINGS), 0):
                got = {'state': 'not byte order'}
            else:
                got = {'state': 'byte order'}
            if got['state'] not in rs.CONTROL_STATES:
                raise ValueError(f'a control state not in CONTROL_STATES: '
                                 f'{got!r}')
            out[side][name] = got
    return out


def control_texts(c):
    """[(text, is a warning)]: the control's lines, printed from
    control_data's C. A `!!` is a Bang with its kind and data
    (report_blocks)."""
    absent, unmeasured = [], []
    for side in ('old', 'new'):
        for name in ('C', 'POSIX'):
            x = c[side][name]
            if x['state'] == 'not in the file':
                absent.append({'name': name, 'side': side})
            elif x['state'] == 'not measured':
                unmeasured.append({'name': name, 'side': side,
                                   'error': x['error']})
    out = []
    for side in ('old', 'new'):
        names = [name for name in ('C', 'POSIX')
                 if c[side][name]['state'] == 'not byte order']
        if names:
            out.append((bang('control_failed',
                             {'side': side, 'names': names}), True))
    if absent or unmeasured:
        out.append((bang('control_not_checked',
                         {'absent': absent, 'unmeasured': unmeasured}), True))
    if all(x['state'] == 'byte order' for s in c.values() for x in s.values()):
        out.append(('Control: C and POSIX measured as byte order on both '
                    'machines, which is how glibc sorts them in every version.',
                    False))
    return out


def earlier_files(side):
    """The sides of side_of's SIDE, as which_machines names them, and the
    words on their files."""
    sides = ['OLD', 'NEW'] if side == 'both' else [side.upper()]
    return sides, ('the OLD and NEW files were' if len(sides) == 2
                   else f'the {sides[0]} file was')


def money_data(old, new, both):
    """The decimals of money of each locale on both machines, as cash.c
    keeps them: {'state': 'earlier format', 'side'} where a file holds no
    money part (side_of), else {'state': 'compared', 'compared': how many
    locales of BOTH were read on both machines, 'changed': [{'name', 'old',
    'new'}], 'not_checked': [{'name', 'side', 'why'}]}, each list in the
    order of BOTH. money_texts prints from it."""
    earlier = [side for side, data in zip(('OLD', 'NEW'), (old, new))
               if 'money' not in data['held']]
    if earlier:
        return {'state': 'earlier format', 'side': side_of(earlier)}
    changed, not_checked = [], []
    for name in both:
        a, b = old['money'][name], new['money'][name]
        if isinstance(a, str) or isinstance(b, str):
            not_checked += [{'name': name, 'side': side, 'why': v}
                            for side, v in (('old', a), ('new', b))
                            if isinstance(v, str)]
        elif money_scale(a) != money_scale(b):
            changed.append({'name': name, 'old': money_scale(a),
                            'new': money_scale(b)})
    return {'state': 'compared',
            'compared': len(both) - len({x['name'] for x in not_checked}),
            'changed': changed, 'not_checked': not_checked}


def money_texts(m):
    """[(text, is a warning)]: the decimals of money's lines, printed from
    money_data's M. A `!!` is a Bang with its kind and data
    (report_blocks)."""
    if m['state'] == 'earlier format':
        return [(bang('money_earlier_format', {'side': m['side']}), True)]
    out = []
    if m['changed']:
        out.append((bang('money_changed', {'locales': m['changed']}), True))
    if m['not_checked']:
        out.append((bang('money_not_checked',
                         {'locales': m['not_checked']}), True))
    if not m['changed']:
        out.append((f'Decimals of money: the same in the {m["compared"]} '
                    'locale(s) measured on both machines.', False))
    return out


# What a machine's PostgreSQL processes come to (libc_data): all of them
# run the C library measured there, none was found, or a `!!` says what
# is wrong (the glibc replaced, a process on the replaced or another C
# library, or a process or the machine not checked).
LIBC_RESULTS = ('clean', 'no process found', 'flagged')


def libc_data(old, new):
    """{'old': ..., 'new': ..., 'note': bool}: each machine's PostgreSQL
    processes against the C library measured there, {'state': 'earlier
    format'} where its file holds no such part, else {'state': 'checked',
    'replaced' (whether its glibc was replaced while it measured), 'stale'
    and 'other' (how many processes), 'not_checked'
    (libc_why_data), 'result' (LIBC_RESULTS)}, with what the line of its
    result says beside: how many processes and the names looked for where
    every one is clean, the names where none was found (a reason not
    checked carries both of its own); and whether the note on what this
    does not look at is printed (where either machine was checked).
    libc_texts prints from it."""
    out = {}
    for side, data in (('old', old), ('new', new)):
        if 'postgres_libc' not in data['held']:
            out[side] = {'state': 'earlier format'}
            continue
        p = data['postgres_libc']
        why = libc_why_data(p)
        flagged = bool(p['stale'] or p['other'] or p['replaced']
                       or why['machine'] or why['named'] or why['unnamed'])
        result = ('flagged' if flagged else 'clean' if p['processes']
                  else 'no process found')
        if result not in LIBC_RESULTS:
            raise ValueError(f'a result not in LIBC_RESULTS: {result!r}')
        out[side] = {'state': 'checked', 'replaced': p['replaced'],
                     'stale': len(p['stale']), 'other': len(p['other']),
                     'not_checked': why, 'result': result}
        if result == 'clean':
            out[side]['processes'] = p['processes']
        if result != 'flagged':
            out[side]['looked_for'] = list(p['looked_for'])
    out['note'] = any(out[s]['state'] == 'checked' for s in ('old', 'new'))
    return out


def libc_texts(lc):
    """[(text, is a warning, above)]: each machine's PostgreSQL processes
    against the C library measured there, and what that does not look at,
    printed from libc_data's LC.
    above marks what voids the comparison, drawn above the list of changes
    as the control is: the OLD machine's PostgreSQL on a replaced or another
    C library (its indexes were not built with what was measured there), the
    NEW machine's on another (it will not sort with what was measured there
    even after a restart), and a side whose glibc was replaced while it was
    measured. The NEW machine's PostgreSQL still on the replaced glibc is
    not above: the list is what changes when it restarts. A `!!` is a
    Bang with its kind and data (report_blocks)."""
    out = []
    earlier = [side for side in ('old', 'new')
               if lc[side]['state'] == 'earlier format']
    if earlier:
        side = 'both' if len(earlier) == 2 else earlier[0]
        out.append((bang('libc_earlier_format', {'side': side}), True, False))
    for at in ('old', 'new'):
        p, side = lc[at], at.upper()
        if p['state'] == 'earlier format':
            continue
        if p['replaced']:
            out.append((bang('glibc_replaced', {'side': at}), True, True))
        if p['stale']:
            out.append((bang('libc_stale',
                             {'side': at, 'processes': p['stale']}),
                        True, side == 'OLD'))
        if p['other']:
            out.append((bang('libc_other',
                             {'side': at, 'processes': p['other']}),
                        True, True))
        if libc_why_said(p['not_checked']):
            out.append((bang('libc_not_checked',
                             dict(p['not_checked'], side=at)), True, False))
        if p['result'] == 'clean':
            out.append((f'PostgreSQL on the {side} machine: '
                        f'{libc_clean(p)}.', False, False))
        elif p['result'] == 'no process found':
            out.append((bang('libc_no_process',
                             {'side': at,
                              'looked_for': list(p['looked_for'])}),
                        True, False))
    if lc['note']:
        out.append(('This looks at the C library PostgreSQL runs, not at its '
                    'locale data: a PostgreSQL that was not restarted can '
                    'already use locales installed after it started.', False,
                    False))
    return out


FN = 'upper(), lower() and ILIKE'
GCONV = ('On RHEL this is what a machine without glibc-gconv-extra does; '
         'install it and measure that machine again.')
CATEGORY_NAMES = (('collate', 'LC_COLLATE'), ('ctype', 'LC_CTYPE'))
REFUSED = ('!! Refused by glibc, so a database that uses one does not open: '
           '{} locale(s). locale -a lists them, but setlocale() did not '
           'accept them when that machine was measured: PostgreSQL stops a '
           'database created with one with "FATAL: database locale is '
           'incompatible with operating system", and CREATE DATABASE refuses '
           'it. Their sort order is not measured either. glibc does not say '
           'why. On RHEL this is what it does with the language packs '
           'installed as folders (glibc-langpack-*) and glibc-gconv-extra not '
           'installed, and a machine short of memory gets the same answer; '
           'install it, or free memory, and measure that machine again.')


def refused_sides(d):
    """[(where, categories)] of one refused locale: both machines when they
    refused the same, else each side that refused."""
    sides = d['sides']
    if len(sides) == 2 and sides['old'] == sides['new']:
        return [('both machines', sides['old'])]
    return [(f'{side} machine', sides[side]) for side in ('old', 'new')
            if side in sides]


def refused_bangs(items, ctx):
    return [bang('glibc_refused', {
        'locales': [{'name': d['name'], 'side': where.split()[0],
                     'categories': list(cats)}
                    for d in items for where, cats in refused_sides(d)],
        'postgres': postgres_data([d['name'] for d in items],
                                  ctx['pg_names'], ctx['o'])})]


def refused_rows(d):
    """The characters file's rows of the locales glibc refuses, from the data
    of their `!!`, the old machine's first."""
    rows = {}
    for side in ('old', 'new'):
        for x in d['locales']:
            if x['side'] in (side, 'both'):
                rows.setdefault(x['name'], []).append(
                    ('refused by glibc', '-', f'{side} machine: setlocale() '
                     f'does not accept {" and ".join(x["categories"])}', '-',
                     '-', '-', '-'))
    return [([name], got) for name, got in rows.items()]


def spaced(data):
    """Bytes as 'AD E2'."""
    return ' '.join(f'{b:02X}' for b in data)


def by_codeset_data(names, codesets):
    """[{'encoding', 'names'}]: the names by encoding, in the order
    by_codeset prints them; a name codesets gives no encoding is under
    'unknown'."""
    groups = {}
    for name in sorted(names):
        groups.setdefault(codesets.get(name) or 'unknown', []).append(name)
    return [{'encoding': cs, 'names': group}
            for cs, group in sorted(groups.items())]


def names_of(groups):
    """The names by_codeset_data's GROUPS list, from which, and each one's
    encoding, it gives them again."""
    return [n for g in groups for n in g['names']]


def codeset_said(groups):
    """by_codeset, printed from by_codeset_data's groups."""
    return '; '.join(f'{g["encoding"]}: {", ".join(map(shown, g["names"]))}'
                     for g in groups)


def by_codeset(names, codesets):
    """'EUC-JP: ja_JP, ja_JP.eucjp; EUC-KR: ko_KR', by encoding. Printed
    from its data (by_codeset_data)."""
    return codeset_said(by_codeset_data(names, codesets))


def postgres_codesets():
    """(the encodings PostgreSQL allows only on the client, every encoding it
    knows, those of a database of more than one byte per character), in
    upper case, as collation_keys keeps them; the comparison runs beside
    it, in scripts/."""
    try:
        import collation_keys
    except ImportError as e:
        die(f'cannot read which encodings PostgreSQL knows ({e}); run the '
            'comparison from this checkout\'s scripts/')
    return (collation_keys.CLIENT_ONLY_CODESETS, collation_keys.POSTGRES_CODESETS,
            collation_keys.MULTIBYTE_CODESETS)


def measured_of(before, now):
    """Where a row of the characters file was measured, from what each
    machine does (before, now): 'on both machines', or the one machine
    that measured it."""
    return ('on both machines' if 'not measured' not in (before, now) else
            'on the old machine' if now == 'not measured' else
            'on the new machine')


def error_row(cp, hexed, before, now):
    return ('upper/lower/ILIKE error', '-' if cp is None else f'U+{cp:04X}',
            f'bytes {spaced(bytes.fromhex(hexed))}, converted to a wide '
            'character as PostgreSQL does', '-', before, now,
            measured_of(before, now))


# The one model of a database's text on a machine (backlog 16.19).
#
# PostgreSQL 13 to 18 takes a database's text through four legs, each a call
# to glibc under the database's locale. It OPENS the database through
# setlocale of LC_COLLATE and LC_CTYPE (CheckMyDatabase, postinit.c:399-408
# in REL_13_23, :420-429 in REL_18_6). In a database of more than one byte
# per character it reads the text FORWARD into wide characters with
# mbstowcs, through the converter of the locale's encoding (char2wchar,
# pg_locale.c:2073 in REL_13_23, pg_locale_libc.c:942 in REL_18_6). It
# applies the character RULES: towupper, towlower and isw<class> of those, or
# toupper, tolower and is<class> of each byte where it reads bytes. And it
# turns the result BACK into bytes with wcstombs, through the same converter
# (wchar2char, pg_locale.c:2002, pg_locale_libc.c:888). Which databases can
# use a locale is PostgreSQL's rule when one is made
# (check_encoding_locale_matches, dbcommands.c:1596, and
# pg_get_encoding_from_locale, chklocale.c:301-383, in REL_18_6), and a
# database keeps its encoding on the new machine. TextModel answers, for
# each locale, each database that can use it and each machine, whether it
# opens, the forward leg and the back leg; the character rules are compared
# by the pair of tables a locale uses (ctype_texts), from the same
# machines. The lines of step 11 on that text are written from its answer.

# What one machine says of a locale: state 'refused' (glibc refused
# LC_COLLATE or LC_CTYPE), 'unread' (nothing was tried: a file of an earlier
# format, or a name Python could not pass to C), 'accepted', or 'absent' (the
# machine does not have it); the encoding glibc gave its LC_CTYPE (in a file
# of an earlier format, the one its order read; None where none was read);
# postgres_use's text [state, detail], read from the converter part where
# postgres_use points there, or ['not checked', why] for UTF-8 where the
# file measured its converter on every character and could not; why
# nothing is known, as (text, side); the side.
View = collections.namedtuple('View', 'state codeset text why side')
# What one machine's converter part says of an encoding: verdict 'converts'
# (iconv_open opened it and glibc converted text past ASCII), 'fails' (it did
# not open and glibc converted nothing past ASCII: it falls back to ASCII,
# wcsmbsload.c) or 'not checked'; detail, as postgres_use's text, the code
# point and bytes of the first sequence past ASCII it converts (None and the
# bytes of the first past ASCII where it fails), or why nothing is known;
# values, what glibc gave each accepted sequence; refused, the set of the
# sequences past ASCII it refuses.
Conv = collections.namedtuple('Conv', 'verdict detail values refused')
# What one machine's glibc does with a database's text through the
# converter of an encoding, for UTF-8 and the nine alike (Machine.forward):
# state 'converts', 'fails' (it does not open: ASCII alone), 'not checked'
# or 'earlier' (a file of a format before the part that measures it; never
# an encoding outside the ten); why, where it is not 'converts' or 'fails';
# refused, the sequences past ASCII it refuses; holds(seq), whether seq is
# a sequence of the encoding a database holds; read, what it gives: the
# nine's values (one per accepted sequence), UTF-8's {code point: what it
# gives} where that is not the code point itself.
Forward = collections.namedtuple('Forward', 'state why refused holds read')
CONVERTERS = {}   # per (encoding, iconv_open's state, packed values), a Conv
WIDE_MAPS = {}    # per wide table's key (its sha256), (towupper, towlower)
ACCEPTED_SETS = {}   # per encoding, accepted_sequences() as a set
# The back leg's answers, kept per process by what they were worked out
# from, the measured texts themselves, or by the side where the answer is
# only a reason that names it: the tests compare the same tables hundreds
# of times.
REACHES = {}       # TextModel.reach
BACK_ANSWERS = {}  # TextModel.back_on
BACK_CHANGES = {}  # TextModel.back_changed's characters turned back otherwise
BACK_OK = {}       # per encoding and back table, the characters it converts
UTF8_REFUSED = {}  # per UTF-8 forward table, the refusals of Machine.forward


def converter_reading(entry, codeset):
    """The Conv of an entry of the converter part: 'not checked' where the
    converter was not measured, or where iconv_open and mbrtowc disagree,
    which no machine measured gives."""
    state, opens, _, detail, _ = entry
    if state == 'not checked':
        return Conv('not checked', f"glibc's converter of {codeset} could not "
                                   f'be measured: {detail}', None, None)
    if state != 'measured':
        # load() ties every entry to the first locale of its encoding.
        return Conv('not checked', 'the converter part holds no measurement '
                                   f'of {codeset}', None, None)
    key = (codeset, opens[0], detail)
    if key not in CONVERTERS:
        values = tuple(converter_unpacked(detail, codeset))
        high = [(s, v) for s, v in zip(accepted_sequences(codeset), values)
                if s[0] >= 0x80]
        done = next(((s, v) for s, v in high if v), None)
        refused = frozenset(s for s, v in high if not v)
        if opens[0] == 'opens' and done:
            CONVERTERS[key] = Conv('converts', [done[1], done[0].hex()],
                                   values, refused)
        elif opens[0] == 'fails' and not done:
            CONVERTERS[key] = Conv('fails', [None, high[0][0].hex()],
                                   values, refused)
        else:
            CONVERTERS[key] = Conv(
                'not checked', f"iconv_open said glibc's converter of {codeset} "
                f"{'opens' if opens[0] == 'opens' else 'does not open'}, and "
                f"glibc converted {'nothing' if not done else 'text'} past ASCII",
                None, None)
    return CONVERTERS[key]


def converter_text(entry, codeset):
    """What the converter part says of a database of codeset, as
    postgres_use's text: ['converts', [code point, bytes]], ['fails', [None,
    bytes]] or ['not checked', why] (converter_reading)."""
    got = converter_reading(entry, codeset)
    return [got.verdict, got.detail]


def wide_maps(part, key):
    """(towupper, towlower) of a wide table, kept by its key, which is the
    sha256 of the table: two machines with one table read it once."""
    if key not in WIDE_MAPS:
        WIDE_MAPS[key] = ctype_wide_of(part, key)[:2]
    return WIDE_MAPS[key]


BACK_WHAT = 'the conversion back to bytes'


class Machine:
    """What one machine's file says of each leg of a database's text:
    whether glibc accepts a locale (view), what its converter does
    (converter), its character rules (rule) and the conversion back
    (back)."""

    def __init__(self, data, side):
        self.data, self.side, self.held = data, side, data['held']

    def earlier(self, what):
        return (f'the {self.side.upper()} file was written by an earlier '
                f'version of locale_order.py, which did not measure {what}')

    def refused(self, name):
        """The categories glibc refused for name on this machine; none where
        the file does not say or the machine lacks the locale. A database
        whose LC_COLLATE or LC_CTYPE setlocale refuses does not open. A name
        glibc was never asked about ('unknown') is not refused."""
        use = self.data.get('postgres_use') if 'postgres_use' in self.held else None
        if not use or name not in use:
            return []
        return [cat for key, cat in CATEGORY_NAMES if use[name][key][0] == 'refused']

    def view(self, name):
        """The View of a locale the machine has."""
        side = self.side
        if self.refused(name):
            return View('refused', None, None, None, side)
        if 'postgres_use' not in self.held:
            return View('unread', self.data['locales'][name].get('codeset'), None,
                        (f'the {side.upper()} file was written by an earlier '
                         'version of locale_order.py', None), side)
        r = self.data['postgres_use'][name]
        if 'accepted' != r['collate'][0] or 'accepted' != r['ctype'][0]:
            # Not refused, so a category was never asked.
            return View('unread', None, None, (r['text'][1], side), side)
        text = r['text']
        if text[0] == 'converter':
            text = converter_text(self.data['converter'][r['codeset']], r['codeset'])
        elif r['codeset'] == 'UTF-8' and self.forward('UTF-8').state == 'not checked':
            # Measured on every character, which a test of one character
            # does not outweigh: what it could not measure is not known.
            text = ['not checked', self.forward('UTF-8').why]
        return View('accepted', r['codeset'], text,
                    (text[1], side) if text[0] == 'not checked' else None, side)

    def codeset(self, name):
        """The encoding postgres_use read for name, or, in a file of an
        earlier format, the one its order read."""
        if 'postgres_use' in self.held:
            return self.data['postgres_use'][name]['codeset']
        return self.data['locales'][name].get('codeset')

    def converter(self, codeset):
        """The Conv of codeset's converter on this machine: 'not checked',
        with why, in a file of a format before the part and for an encoding
        outside CONVERTER_CODESETS."""
        if 'converter' not in self.held:
            return Conv('not checked', self.earlier("glibc's converter"), None, None)
        if codeset not in CONVERTER_CODESETS:
            return Conv('not checked', f"glibc's converter of {codeset} is not "
                                       'among those measured', None, None)
        return converter_reading(self.data['converter'][codeset], codeset)

    def rule(self, name):
        """(the pair of table keys [wide, byte] of name's character rules,
        None), or (None, why) where the machine could not measure them."""
        if 'ctype' not in self.held:
            return None, self.earlier('the character rules (LC_CTYPE)')
        entry = self.data['ctype']['locales'][name]
        table = (self.data['ctype']['tables'].get(entry[1])
                 if entry[0] == 'table' else None)
        if table is None or table[0] == 'not checked':
            return None, (table or entry)[1]
        return table, None

    def back(self, codeset):
        """({code point: bytes, b'' or None}, None), what glibc gives each
        character converting it back to codeset where that differs from
        back_reference, or (None, why)."""
        if 'back' not in self.held:
            return None, self.earlier(BACK_WHAT)
        e = self.data['back'].get(codeset)
        if e is None:
            return None, (f'the conversion back to {codeset} is not among those '
                          'measured')
        if e[0] == 'not checked':
            return None, (f"glibc's conversion back to {codeset} could not be "
                          f'measured: {e[3]}')
        if e[0] != 'measured':
            return None, f'the back part holds no measurement of {codeset}'
        return back_unpacked(e[3], codeset), None

    def back_text(self, codeset):
        """The packed back table of codeset, as measured: back()'s key."""
        return self.data['back'][codeset][3]

    def forward_utf8(self):
        """({code point: what UTF-8's converter gave, 0 for a refusal} of
        what it does not read as itself, None), or (None, why)."""
        if 'utf8_forward' not in self.held:
            return None, self.earlier("glibc's converter of UTF-8 on every character")
        e = self.data['utf8_forward']
        if e[0] == 'not checked':
            return None, f"glibc's converter of UTF-8 could not be measured: {e[3]}"
        if e[0] != 'measured':
            return None, 'the machine lists no locale of UTF-8'
        return forward_unpacked(e[3]), None

    def forward(self, codeset):
        """The Forward of codeset's converter on this machine: the one
        answer to what its glibc does with a database's text, for UTF-8
        (measured on every character from the sixth format) and the nine
        (from the fifth); 'earlier' in a file of a format before the part,
        'not checked' where it could not be measured or is not among those
        measured."""
        if codeset == 'UTF-8':
            diff, why = self.forward_utf8()
            if diff is None:
                return Forward('earlier' if 'utf8_forward' not in self.held
                               else 'not checked', why, None, None, None)
            key = self.data['utf8_forward'][3]
            if key not in UTF8_REFUSED:
                UTF8_REFUSED[key] = frozenset(chr(c).encode('utf-8')
                                              for c, v in diff.items() if v == 0)
            return Forward('converts', None, UTF8_REFUSED[key], utf8_one, diff)
        if codeset not in CONVERTER_CODESETS:
            # Never 'earlier': no format measured it.
            return Forward('not checked', self.converter(codeset).detail, None,
                           None, None)
        if 'converter' not in self.held:
            return Forward('earlier', self.earlier("glibc's converter"), None, None,
                           None)
        got = self.converter(codeset)
        if got.verdict == 'not checked':
            return Forward('not checked', got.detail, None, None, None)
        return Forward(got.verdict, None, got.refused,
                       accepted_set(codeset).__contains__, got.values)


def utf8_one(seq):
    """Is seq the UTF-8 of one character, which a UTF8 database can hold?"""
    try:
        return len(seq.decode('utf-8')) == 1
    except UnicodeDecodeError:
        return False


def use_kinds(view, client_only, known):
    """The databases a locale can serve, made on the machine view describes
    (PostgreSQL 13 to 18): none if glibc refuses it there (CREATE DATABASE
    refuses it, check_locale) or the machine does not have it; ('enc', X)
    for an encoding X PostgreSQL allows in a database
    (check_encoding_locale_matches, dbcommands.c); none for one it allows
    only on the client, where the database can only be SQL_ASCII, of one
    byte, which never converts; ('any',) for one it does not know, which a
    database of any encoding may use (with a WARNING); ('ascii',) for
    US-ASCII, which it reads as SQL_ASCII and lets a database of any encoding
    use as well (chklocale.c:185, check_encoding_locale_matches,
    dbcommands.c:1596 in REL_18_6); ('unread', why) where the encoding is
    not known."""
    state, enc, _, why, _ = view
    if state in ('refused', 'absent'):
        return []
    if enc is None:
        return [('unread', why)]
    if enc.upper() == 'US-ASCII':
        return [('ascii',)]
    if enc.upper() not in known:
        return [('any',)]
    if enc.upper() in client_only:
        return []
    return [('enc', enc)]


def use_on(view, kind, multibyte, change):
    """What one machine does with a database of kind, as (state, why, text):
    state 'closed' (glibc refuses the locale: the database does not open),
    'works', 'one byte' (PostgreSQL never converts), 'error', 'unknown'
    or 'elsewhere' (an encoding PostgreSQL does not know, named in the line
    on a database of another encoding), with why as (text, the machine it
    is about, or None). A database of an encoding PostgreSQL keeps in one
    byte per character never converts (multibyte, from pg_wchar_table). A
    database of the locale's encoding on that machine gets what was
    measured there. One of
    another encoding gets an error where that machine's glibc could not
    convert the locale's own encoding: glibc then falls back to ASCII for
    the whole LC_CTYPE and fails on every byte past 0x7F, whatever the
    encoding (wcsmbsload.c, gconv_simple.c, 2.28 and 2.34). One that uses a
    locale of US-ASCII is not known (ASCII_ANY)."""
    state, enc, text, why, side = view
    if state == 'refused':
        return 'closed', None, None
    if kind[0] == 'enc' and kind[1].upper() not in multibyte:
        return 'one byte', None, None
    if state == 'unread':
        return 'unknown', why, None
    if kind[0] == 'ascii':
        return 'unknown', (ASCII_ANY, None), None
    s, detail = text
    # Not checked is not known in a database of its own encoding, nor in
    # one of any other that a locale of an encoding PostgreSQL does not
    # know serves through the same converter.
    if s == 'not checked' and (enc is None or kind == ('enc', enc)
                               or kind[0] == 'any'):
        return 'unknown', why, None
    if kind == ('enc', enc):
        # 'one byte' of an encoding of more: no character of it failed.
        return {'converts': 'works', 'fails': 'error',
                'one byte': 'works'}[s], None, text
    if s == 'fails':
        return 'error', None, text
    if kind[0] == 'any':
        return 'elsewhere', ('its encoding is one PostgreSQL does not know, so '
                             'a database of any encoding can use it', None), None
    if kind[0] == 'unread':
        return 'unknown', kind[1], None
    return 'unknown', (change, None), None


USE_BEFORE = {'works': 'converts', 'error': 'error'}
ASCII_ANY = ('its encoding is US-ASCII, which PostgreSQL reads as SQL_ASCII, so '
             'a database of any encoding can use it, and what glibc does there '
             'with text that is not ASCII is not measured')
# Why a file of the format before the converter part says nothing of the
# rest of an encoding of CONVERTER_CODESETS: it tried one character.
UNSAID = ('whether part of the text gives an error there is not known: a file '
          'written by an earlier version of locale_order.py tried one '
          'character of their encoding')


def refused_in_own(view, machine, known):
    """(encoding, the sequences past ASCII glibc refuses) where view is a
    locale glibc accepts on that machine, of an encoding of
    CONVERTER_CODESETS that a database can be in, whose converter converts
    and refuses some sequence such a database accepts, or of UTF-8, whose
    converter, measured on every character, refuses the UTF-8 of some;
    else None. Those stop upper(), lower() and ILIKE with an error in that
    database even where the converter is there (measured on PostgreSQL
    17.11 and 18.6, 2026-10-24: exactly these, in the nine)."""
    state, enc = view[0], view[1]
    if state != 'accepted' or not enc or enc.upper() not in known:
        return None
    got = machine.forward(enc)
    if got.state != 'converts' or not got.refused:
        return None
    return enc, got.refused


def named_on_the_other(view, other):
    """view, where its converter part says glibc converts nothing past
    ASCII (no character, the first sequence past ASCII), with the sequence
    the other machine's glibc converts and its character: this machine
    refuses that one too, so its row is true on both machines, where the
    first sequence may be one the other machine refuses as well."""
    text, there = view[2], other[2]
    # A failure with a character is a test of one character (a file of a
    # format before the part), which keeps its own: untested, as no real
    # converter refuses the character that test tried (8E A1 of EUC-JP,
    # A1 A1 of EUC-KR and GB2312, measured on collaudit8).
    # Only under one encoding: the other machine's bytes of another are
    # not this machine's sequence, nor its character.
    if (text and text[0] == 'fails' and text[1][0] is None and there
            and there[0] == 'converts' and view[1] == other[1]):
        return view[:2] + (['fails', list(there[1])],) + view[3:]
    return view


def accepted_set(codeset):
    """accepted_sequences(codeset) as a set, kept per process."""
    if codeset not in ACCEPTED_SETS:
        ACCEPTED_SETS[codeset] = frozenset(accepted_sequences(codeset))
    return ACCEPTED_SETS[codeset]


def sequence_state(view, machine, hexed):
    """What one machine does with the bytes hexed of a database under the
    locale view describes there, as a row of the characters file says it:
    'converts' or 'error', or 'not measured'. glibc reads a database's bytes
    with the converter of the locale's encoding on that machine, whatever
    the database's encoding: its converter part says what it does with each
    sequence of that encoding, and nothing of bytes that are not one. A
    converter that does not open converts nothing past ASCII (glibc falls
    back to ASCII, wcsmbsload.c); so does glibc where postgres_use's test of
    one character failed (a file of a format before the part, or an
    encoding outside it), as use_on reads that failure. UTF-8's converter,
    where the file measured it on every character, says what it does with
    the UTF-8 of each. Where neither says, nothing is known."""
    seq = bytes.fromhex(hexed)
    if view[0] != 'accepted':
        return 'not measured'
    enc, text = view[1], view[2]
    got = machine.forward(enc) if enc == 'UTF-8' or enc in CONVERTER_CODESETS else None
    if got is not None and got.state == 'converts':
        if not got.holds(seq):
            return 'not measured'
        return 'error' if seq in got.refused else 'converts'
    if (got is not None and got.state == 'fails') or (text and text[0] == 'fails'):
        return 'converts' if seq[0] < 0x80 else 'error'
    return 'not measured'


# What a machine's converter does with a byte sequence a database holds
# (sequence_state), and with a character's upper or lower case on the way
# back (back_groups_of): the states the rows of the characters file print.
SEQUENCE_STATES = ('converts', 'error', 'not measured')
BACK_STATES = ('not turned back', 'turned back', 'not read', 'not measured')


def refused_groups_of(partial, views, machines):
    """The groups of the line on part of the text, as data: each sequence
    a machine's converter refuses (partial, from refused_in_own), with what
    each machine does with it (sequence_state, the answer the rows of an
    error read too), grouped per encoding and per what the machines do,
    its locales named once (a locale named on each row would make the file
    many times larger): [{'names', 'encoding', 'label', 'sequences':
    [{'before', 'now', 'bytes': [hex, ...]}]}], the sequences grouped by
    what the two machines do with them; 'label' the name the characters
    file gives the group (upper_lower_ILIKE_group_N, N its place), as
    refused_rows_of prints it, which the run's database gives again from
    that place (drawn_checks)."""
    groups = {}
    for name, sides in partial.items():
        for enc in sorted({e for e, _ in sides.values()}):
            refused = sorted(set().union(*(r for e, r in sides.values() if e == enc)))
            rows = tuple((seq, *(sequence_state(view, machine, seq.hex())
                                 for view, machine in zip(views[name], machines)))
                         for seq in refused)
            groups.setdefault((enc, rows), []).append(name)
    out = []
    for i, ((enc, rows), names) in enumerate(
            sorted(groups.items(), key=lambda g: sorted(g[1])), 1):
        by = {}
        for seq, before, now in rows:
            by.setdefault((before, now), []).append(seq.hex())
        out.append({'names': sorted(names), 'encoding': enc,
                    'label': f'upper_lower_ILIKE_group_{i}', 'sequences': [
                        {'before': b, 'now': n, 'bytes': got}
                        for (b, n), got in sorted(by.items())]})
    return out


def refused_rows_of(groups):
    """The characters file's rows of the line on part of the text, printed
    from refused_groups_of's groups: a row naming each group's locales,
    then a row each of its sequences, in their order, under the group's
    label."""
    out = []
    for g in groups:
        label = g['label']
        out.append((g['names'], [(
            'upper/lower/ILIKE group', '-', f'{label}: the byte sequence(s) a '
            f"database of these locale(s) accepts and glibc's converter of "
            f"{g['encoding']} does not convert on a machine, each a row under "
            'that name', '-', '-', '-', '-')]))
        out.append(([label], [
            error_row(None, h, b, n) for h, b, n in sorted(
                (h, s['before'], s['now']) for s in g['sequences']
                for h in s['bytes'])]))
    return out


def back_groups_of(back_error):
    """The groups of the line on what does not convert back, as data:
    each character a database holds whose conversion back, or that of its
    upper or lower case, a machine's converter refuses, with the functions
    that give what is refused and what each machine does (BACK_STATES),
    grouped per encoding and per what the machines do, its locales named
    once: [{'names', 'encoding', 'label', 'characters': [{'char',
    'through': [{'fn', 'to'}], 'before', 'now'}]}]; 'label' the name the
    characters file gives the group (upper_lower_back_group_N, N its
    place), as back_rows_of prints it, which the run's database gives again
    from that place (drawn_checks)."""
    groups = {}
    for name, (sides, reads) in back_error.items():
        for enc in sorted({e for e, _ in sides.values()}):
            got = {s: r for s, (e, r) in sides.items() if e == enc}
            rows = []
            for c in sorted(set().union(*got.values())):
                fns = tuple((f, t) for f, t in next(r[c] for r in got.values()
                                                    if c in r))
                # A machine read under another encoding was not measured
                # for this one.
                states = tuple(
                    'not turned back' if c in got.get(side, {}) else
                    ('turned back' if reads[side, enc](c) else 'not read')
                    if (side, enc) in reads else 'not measured' for side in ('old', 'new'))
                rows.append((c, fns) + states)
            groups.setdefault((enc, tuple(rows)), []).append(name)
    return [{'names': sorted(names), 'encoding': enc,
             'label': f'upper_lower_back_group_{i}', 'characters': [
                 {'char': c, 'through': [{'fn': f, 'to': t} for f, t in fns],
                  'before': before, 'now': now}
                 for c, fns, before, now in rows]}
            for i, ((enc, rows), names) in enumerate(
                sorted(groups.items(), key=lambda g: sorted(g[1])), 1)]


def back_rows_of(groups):
    """The characters file's rows of the line on what does not convert
    back, printed from back_groups_of's groups."""
    out = []
    for g in groups:
        label = g['label']
        enc = g['encoding']
        out.append((g['names'], [(
            'upper/lower back group', '-', f'{label}: the character(s) a database '
            'of these locale(s) holds whose upper or lower case '
            f"glibc's converter of {enc} does not turn back into bytes on a "
            'machine, each a row under that name', '-', '-', '-', '-')]))
        out.append(([label], [(
            'upper/lower back error', f'U+{x["char"]:04X}', '; '.join(
                f'{t["fn"]}(): U+{t["to"]:04X}'
                f'{" (itself)" if t["to"] == x["char"] else ""}, '
                f"which glibc's converter of {enc} does not turn "
                'back into bytes' for t in x['through']),
            '-', x['before'], x['now'], measured_of(x['before'], x['now']))
            for x in g['characters']]))
    return out


def back_side(data):
    """What one machine gives converting a character back that both turn
    back otherwise, as data: {'state': 'bytes', 'bytes': hex} or {'state':
    'no bytes'}. Never a refusal: back_changed leaves out a character
    either machine refuses, which is that machine's error (back_refused),
    and one that reaches here stops the comparison."""
    if data is None:
        raise ValueError('a character turned back otherwise with a refusal')
    return ({'state': 'bytes', 'bytes': data.hex()} if data else
            {'state': 'no bytes'})


def back_side_said(x):
    """What one machine gives back, printed from back_side's data: its
    bytes ('A3 C1') or 'no bytes'."""
    return (spaced(bytes.fromhex(x['bytes'])) if x['state'] == 'bytes'
            else x['state'])


# What a row of a locale on upper(), lower() and ILIKE is: its error, or
# why it is not checked (the reason the line on what is not checked
# gives).
USE_LOCALE_KINDS = ('error', 'not checked')


def use_row(cp, hexed, before, now):
    """An error row of a locale as data: its bytes, what each machine does
    with them, and the character they are, where one was measured (a
    machine that converts nothing past ASCII names none)."""
    row = {'bytes': hexed, 'before': before, 'now': now}
    if cp is not None:
        row['char'] = cp
    return row


def use_held(d):
    """D, use_texts' data, after checking each state, kind and line it holds
    is one of its constants (run_store.USE_STATES and USE_LINES, and its
    own USE_LOCALE_KINDS, SEQUENCE_STATES and BACK_STATES); a
    ValueError that names each other value."""
    import run_store as rs
    got = {('state', d['state'])}
    got |= {('line', v) for k in ('lines', 'added') for v in d.get(k, {}).values()}
    for x in d.get('rows', ()):
        got.add(('kind', x['kind']))
        got |= {('sequence', r[k]) for r in x.get('rows', ())
                for k in ('before', 'now')}
    got |= {('sequence', q[k]) for g in d.get('groups', ())
            for q in g['sequences'] for k in ('before', 'now')}
    got |= {('back', c[k]) for g in d.get('back_groups', ())
            for c in g['characters'] for k in ('before', 'now')}
    allowed = {'state': rs.USE_STATES, 'line': rs.USE_LINES,
               'kind': USE_LOCALE_KINDS, 'sequence': SEQUENCE_STATES,
               'back': BACK_STATES}
    bad = sorted((k, v) for k, v in got if v not in allowed[k])
    if bad:
        raise ValueError(f'upper(), lower() and ILIKE: values outside their '
                         f'constants: {bad!r}')
    return d


def use_rows_of(d):
    """The characters file's rows of upper(), lower() and ILIKE, printed
    from use_texts' data D, in the order the file holds them."""
    rows = []
    for x in d.get('rows', ()):
        if x['kind'] == 'not checked':
            rows.append(([x['name']], [(
                'upper/lower/ILIKE not checked', '-',
                x['why'].translate(TEXT_ESCAPES), '-', '-', '-', '-')]))
        else:
            rows.append(([x['name']], [
                error_row(r.get('char'), r['bytes'], r['before'], r['now'])
                for r in x['rows']]))
    rows += refused_rows_of(d.get('groups', ()))
    rows += back_rows_of(d.get('back_groups', ()))
    rows += [([x['name']], [(
        'upper/lower back changed', f'U+{c["char"]:04X}',
        f'bytes {back_side_said(c["old"])} -> {back_side_said(c["new"])}',
        '-', '-', '-', 'on both machines') for c in x['characters']])
        for x in d.get('back_changed', ())]
    rows += [([x['name']], [(
        'upper/lower/ILIKE not checked', '-',
        f'whether part of the text gives an error: not known '
        f'{SIDE_WHERE[x["side"]]}', '-', '-', '-', '-')])
        for x in d.get('part_unknown', ())]
    rows += [([x['name']], [(
        'upper/lower back not checked', '-',
        ('whether glibc reads all the text as it is, and ' if x['utf8']
         else '')
        + 'whether the result converts back to bytes: not known '
        f'{SIDE_WHERE[x["side"]]}', '-', '-', '-', '-')])
        for x in d.get('back_not_checked', ())]
    return rows


class TextModel:
    """The one answer to "what happens to a database's text under this
    locale on this machine", for the locales of a comparison: which glibc
    refuses on each machine (refused), what each machine says of each
    (views), which databases can use each and what each machine does with
    each of them, leg by leg (use_records), and whether a UTF8 database can
    use one (serves_utf8)."""

    def __init__(self, old, new, both, only_new=()):
        self.old, self.new = Machine(old, 'old'), Machine(new, 'new')
        self.machines = (self.old, self.new)
        self.both, self.only_new = list(both), list(only_new)
        self.client_only, self.known, self.multibyte = postgres_codesets()
        # A locale glibc refuses on either side is named as that, ahead of
        # what its order says: a database that uses it does not open there.
        self.refused = {}
        for name in self.both:
            for m in self.machines:
                cats = m.refused(name)
                if cats:
                    self.refused.setdefault(name, {})[m.side] = cats
        self.views = {}
        for name in self.both + self.only_new:
            self.views[name] = (
                self.old.view(name) if name in old['locales']
                else View('absent', None, None, None, 'old'),
                self.new.view(name))
        self.records = None
        self.backs = {}

    def kinds(self, name):
        """The databases that can use name: made on the old machine and
        carried over, then those made on the new one only."""
        vo, vn = self.views[name]
        carried = use_kinds(vo, self.client_only, self.known)
        return carried + [k for k in use_kinds(vn, self.client_only, self.known)
                          if k not in carried]

    def serves_utf8(self, name):
        """Can a database or collation of UTF8 use name, made on either
        machine? One whose encoding was not read counts as one that could."""
        return any(k[0] in ('any', 'ascii', 'unread')
                   or (k[0] == 'enc' and k[1].upper() in ('UTF-8', 'UTF8'))
                   for k in self.kinds(name))

    def reach(self, machine, name, view, kind):
        """('measured', (a test of whether a character is reached, the set
        reached or None where it is too large to list, a test of whether
        the converter reads a character, the set read or None), None, key)
        of what a database of kind holds as wide characters on machine
        before and after upper(), lower() or initcap(), or ('unknown', None,
        why, key), the key None where the character rules were not
        measured; key names what it was worked out from."""
        enc = view.codeset
        table, why = machine.rule(name)
        if table is None:
            return 'unknown', None, why, None
        # What the answer is worked out from, as measured.
        if enc == 'UTF-8':
            given = (machine.data['utf8_forward'][3]
                     if 'utf8_forward' in machine.held else machine.side)
        elif enc in CONVERTER_CODESETS and 'converter' in machine.held:
            given = tuple(machine.data['converter'][enc][:2]) + (
                machine.data['converter'][enc][3],)
        else:
            given = machine.side
        key = (enc, kind, table[0], str(given))
        if key in REACHES:
            return REACHES[key] + (key,)
        upper, lower = wide_maps(machine.data['ctype'], table[0])
        if enc == 'UTF-8':
            if kind[0] != 'enc' or kind[1].upper() not in ('UTF-8', 'UTF8'):
                got = ('unknown', None, f'a database of another encoding than '
                       'UTF8 read by the converter of UTF-8 is not measured')
            else:
                fwd = machine.forward('UTF-8')
                if fwd.state != 'converts':
                    got = ('unknown', None, fwd.why)
                else:
                    diff = fwd.read
                    gave = {v for v in diff.values() if v}

                    def read(c, diff=diff, gave=gave):
                        return (c not in diff and is_back_point(c)) or c in gave
                    image = ({u for c, u in upper.items() if read(c)}
                             | {w for c, w in lower.items() if read(c)})
                    got = ('measured', ((lambda c, read=read, image=image:
                                         read(c) or c in image), None, read, None),
                           None)
        elif enc in CONVERTER_CODESETS:
            conv = machine.converter(enc)
            one_byte = len(accepted_sequences(enc)) == 255
            if conv.verdict == 'not checked':
                got = ('unknown', None, conv.detail)
            elif kind != ('enc', enc) and not one_byte:
                got = ('unknown', None, f"a database of another encoding read by "
                       f"the converter of {enc} is not measured")
            else:
                read = {v for v in conv.values if v}
                reached = (read | {upper[c] for c in read if c in upper}
                           | {lower[c] for c in read if c in lower})
                got = ('measured', (reached.__contains__, reached,
                                    read.__contains__, read), None)
        else:
            got = ('unknown', None, f'the converter of {enc} is not measured')
        REACHES[key] = got
        return got + (key,)

    def back_on(self, machine, name, view, kind):
        """What one machine does converting back a database of kind under
        name: ('none', why) where PostgreSQL never converts back there,
        ('unknown', why), or ('measured', ({each character the converter
        reads whose upper() or lower() glibc does not turn back into bytes
        (the character itself where it has no other case): ((function, what
        it gives), ...)}, the characters reached it gives no bytes, the table, the
        reach, the key it is kept under))."""
        if view.state in ('refused', 'absent'):
            return 'none', 'the database does not open there'
        if kind[0] == 'enc' and kind[1].upper() not in self.multibyte:
            return 'none', 'a database of one byte per character'
        if view.state == 'unread':
            return 'unknown', view.why[0]
        if kind[0] == 'unread':
            return 'unknown', kind[1][0]
        # The conversion back first: a file without it says so, whatever
        # else it lacks.
        table, why = machine.back(view.codeset)
        if table is None:
            return 'unknown', why
        state, reach, why, rkey = self.reach(machine, name, view, kind)
        if state != 'measured':
            return 'unknown', why
        key = (rkey, machine.back_text(view.codeset))
        if key not in BACK_ANSWERS:
            test, reached, reads, read = reach
            cs = view.codeset
            upper, lower = wide_maps(machine.data['ctype'], machine.rule(name)[0][0])

            if read is None:
                # UTF-8: every character not in the table converts.
                bad = {c for c, b in table.items() if b is None}
                zero = [c for c, b in table.items() if b == b'' and test(c)]
            else:
                # The nine: what the table does not convert is refused.
                okey = (cs, key[1])
                if okey not in BACK_OK:
                    BACK_OK[okey] = frozenset(c for c, b in table.items() if b is not None)
                bad = reached - BACK_OK[okey]
                zero = [c for c in reached if table.get(c) == b'']
            # Only a character refused itself, or whose upper or lower case
            # is, can be named: those are looked at, not every one read.
            seen = (bad | {c for c, u in upper.items() if u in bad}
                    | {c for c, w in lower.items() if w in bad}) if bad else ()
            refused = {}
            for c in sorted(seen):
                if not reads(c):
                    continue
                # What upper() and lower() give it, the character itself
                # where it has no other case: that is what goes back.
                fns = tuple((f, t) for f, t in (('upper', upper.get(c, c)),
                                                ('lower', lower.get(c, c)))
                            if t in bad)
                if fns:
                    refused[c] = fns
            BACK_ANSWERS[key] = ('measured', (refused, zero, table, reach, key))
        return BACK_ANSWERS[key]

    def back_answers(self, name, kind, made=False):
        """[old machine's back_on, new machine's] of a database of kind
        under name, worked out once per comparison."""
        key = (name, kind, made)
        if key not in self.backs:
            self.backs[key] = [
                ('none', 'the database is made on the new machine only')
                if made and m is self.old else self.back_on(m, name, v, kind)
                for m, v in zip(self.machines, self.views[name])]
        return self.backs[key]

    def back_state(self, name, kind, made=False):
        """The back leg of a database of kind under name, on both machines:
        {'error': {side: the number of characters a database holds whose
        upper or lower case it refuses back (back_on)}, 'unknown':
        {side: why}, 'changes': the number of characters both machines reach
        and turn back into other bytes, neither refusing (back_changed), or
        None where the two were not both measured}; None where neither
        machine converts back. A database made on the new machine only
        (made) does not exist on the old one."""
        got = self.back_answers(name, kind, made)
        if all(g[0] == 'none' for g in got):
            return None
        out = {'error': {}, 'unknown': {}, 'changes': None}
        for m, g in zip(self.machines, got):
            if g[0] == 'unknown':
                out['unknown'][m.side] = g[1]
            elif g[0] == 'measured' and g[1][0]:
                out['error'][m.side] = len(g[1][0])
        if all(g[0] == 'measured' for g in got):
            out['changes'] = len(self.back_changed(name, got))
        return out

    def back_refused(self, name, kind, made=False):
        """{side: (encoding, back_on's characters refused)} of each machine
        that refuses some, for a database of kind under name."""
        out = {}
        for m, v, g in zip(self.machines, self.views[name],
                           self.back_answers(name, kind, made)):
            if g[0] == 'measured' and g[1][0]:
                out[m.side] = (v.codeset, g[1][0])
        return out

    def back_changed(self, name, got):
        """[(character, old bytes, new bytes)] of each character both
        machines reach and turn back into two different byte strings,
        neither a refusal, from both back_on answers (got)."""
        (_, _, to, (ot, oset, _, _), ko), (_, _, tn, (nt, nset, _, _), kn) = (
            got[0][1], got[1][1])
        # The same measured texts on both machines convert alike.
        if ko == kn:
            return []
        if (ko, kn) not in BACK_CHANGES:
            cs_o = self.views[name][0].codeset
            cs_n = self.views[name][1].codeset
            # Only what reaches the conversion back on both machines:
            # where one machine does not read a character at all, the
            # forward leg already says what happens there.
            if oset is not None and nset is not None:
                chars = oset & nset
            else:
                chars = [c for c in set(to) | set(tn) if ot(c) and nt(c)]
            # A refusal on either machine is an error of that machine,
            # named as one (back_refused), never a change.
            BACK_CHANGES[ko, kn] = [
                (c, a, b) for c in sorted(chars)
                for a, b in [(to.get(c, back_reference(cs_o, c)),
                              tn.get(c, back_reference(cs_n, c)))]
                if a != b and None not in (a, b)]
        return BACK_CHANGES[ko, kn]

    def back_changes(self, name, kind, made=False):
        """back_changed of a database of kind under name, where both
        machines measured it; else []."""
        got = self.back_answers(name, kind, made)
        if not all(g[0] == 'measured' for g in got):
            return []
        return self.back_changed(name, got)

    def use_records(self):
        """[record] of each locale upper(), lower(), initcap(), ILIKE and
        full-text search are asked about: those of both machines, and those
        only on the new one that glibc accepts there. Each says the line it
        goes to (line: 'one byte', 'left out', 'error', 'unknown',
        'elsewhere', 'converts', 'back unknown' where it converts but a
        file of a format before the back part cannot say what comes back,
        or None where only another line names it), what each machine says
        of it (views), the sequences each machine's converter refuses
        (partial) or whose file cannot say (unsaid), and, for each database
        that can use it, the back leg (back), with what the lines read of it
        (back_error, back_read, back_change, back_earlier, utf8_earlier,
        back_why).

        It follows the databases, not the machines. A database keeps the
        encoding it was made with, and PostgreSQL checks that encoding
        against the locale only when the database is made (createdb); on the
        new machine it opens through setlocale alone (postinit.c). So, for
        each locale: which databases can exist with it (use_kinds), made on
        the old machine and carried over, or made on the new one; what each
        machine does with each (use_on); and the locale goes in one line,
        that of its worst database: an error, then what is not known, then
        an encoding PostgreSQL does not know, then what works."""
        if self.records is not None:
            return self.records
        new = self.new.data
        known, multibyte = self.known, self.multibyte
        # A locale only on the new machine is checked only where it holds
        # what postgres_use said, and glibc did not refuse it there: no
        # database with it was made on the old machine, and where glibc
        # refuses it on the new one, none opens there.
        added = [name for name in self.only_new if 'postgres_use' in new['held']
                 and all(new['postgres_use'][name][k][0] != 'refused'
                         for k in ('collate', 'ctype'))]
        out = []
        for name in self.both + added:
            rec = {'name': name, 'line': None}
            out.append(rec)
            if name in ('C', 'POSIX'):
                rec['line'] = 'one byte'
                continue
            vo, vn = self.views[name]
            if vo[0] == vn[0] == 'refused':
                continue
            vo, vn = named_on_the_other(vo, vn), named_on_the_other(vn, vo)
            rec['views'] = (vo, vn)
            rec['partial'], rec['unsaid'] = {}, set()
            for view, machine in ((vo, self.old), (vn, self.new)):
                got = refused_in_own(view, machine, known)
                if got:
                    rec['partial'][view[4]] = got
                elif (view[0] == 'accepted' and (view[1] == 'UTF-8'
                                                 or view[1] in CONVERTER_CODESETS)
                      and machine.forward(view[1]).state == 'earlier'
                      and not (view[2] and view[2][0] == 'fails')):
                    # A file before the part tried one character, which says
                    # nothing of the sequences the converter refuses, unless
                    # it failed: then glibc converts nothing past ASCII there.
                    rec['unsaid'].add(view[4])
            change = encoding_changed(vo[1], vn[1])
            carried = use_kinds(vo, self.client_only, known)
            made = [k for k in use_kinds(vn, self.client_only, known)
                    if k not in carried]
            found = ([(k, use_on(vo, k, multibyte, change),
                       use_on(vn, k, multibyte, change)) for k in carried]
                     + [(k, ('none', None, None), use_on(vn, k, multibyte, change))
                        for k in made])
            rec['back'] = {k: self.back_state(name, k, k in made) for k, _, _ in found}
            # What the back leg says, over every database the locale serves:
            # the characters each machine refuses (back_error) and what of
            # them it reads (back_read), those both convert otherwise
            # (back_change), each machine whose file has no back part
            # (back_earlier) and why another cannot say (back_whys). A
            # measured answer is kept whatever the forward leg did; what is
            # not known, only on a machine whose forward leg reads text past
            # ASCII in that database: where it reads ASCII alone, the line
            # on its error says what happens to the rest.
            rec['back_error'], rec['back_read'], rec['back_change'] = {}, {}, []
            # The sides whose forward leg works in some database (16.24).
            rec['works'] = {m.side for _, so, sn in found
                            for m, s in zip(self.machines, (so, sn)) if s[0] == 'works'}
            # The encoding the line on a database of another encoding reads
            # the locale under (other_encoding_text): a machine under
            # another, or whose converter of it was not measured, is said
            # there to be not known.
            any_cs = next((v.codeset for v in self.views[name]
                           if ('any',) in use_kinds(v, self.client_only, known)), None)
            back_whys, earlier = [], set()
            for k, so, sn in found:
                st = rec['back'][k]
                if st is None:
                    continue
                for side, (enc, got) in self.back_refused(name, k, k in made).items():
                    was = rec['back_error'].get(side, (enc, {}))[1]
                    rec['back_error'][side] = (enc, {**was, **got})
                for m, v, g in zip(self.machines, self.views[name],
                                   self.back_answers(name, k, k in made)):
                    if g[0] == 'measured':
                        rec['back_read'].setdefault((m.side, v.codeset), g[1][3][2])
                rec['back_change'] += [c for c in self.back_changes(name, k, k in made)
                                       if c not in rec['back_change']]
                for m, v, s in zip(self.machines, self.views[name], (so, sn)):
                    why = st['unknown'].get(m.side)
                    # In a database of another encoding (elsewhere), what
                    # that line says not known is not said again here.
                    if why is None or not (s[0] == 'works' or (
                            s[0] == 'elsewhere' and v.codeset == any_cs
                            and v.codeset in CONVERTER_CODESETS
                            and m.converter(v.codeset).verdict != 'not checked')):
                        continue
                    if why == m.earlier(BACK_WHAT):
                        # Said of every locale at once: one line, counted.
                        earlier.add(m.side)
                    elif (why, m.side) not in back_whys:
                        back_whys.append((why, m.side))
            # A file that tried one character of UTF-8 says nothing of the
            # rest, on a side whose forward leg works: counted with the
            # line on such a file, not named (one of the nine is, untold).
            utf8_unsaid = {side for side in rec['unsaid'] if rec['views'][
                ('old', 'new').index(side)][1] == 'UTF-8'} & rec['works']
            if not found:
                # Every database it can serve is of one byte (SQL_ASCII), or
                # none can be made: named as refused, left out, or among
                # those only on the new machine.
                if name not in self.refused and name not in added:
                    rec['line'], rec['label'] = 'left out', vn[1] or vo[1]
                continue

            def rank(f):
                states = (f[1][0], f[2][0])
                return (0 if 'error' in states else 1 if 'unknown' in states
                        else 2 if 'elsewhere' in states else 3)
            kind, (b, bwhy, btext), (a, awhy, atext) = min(found, key=rank)
            rec['label'] = (kind[1] if kind[0] == 'enc'
                            else (atext and vn[1]) or vo[1] or vn[1])
            rec['b'], rec['a'] = b, a
            # A database that does not open on the new machine says nothing
            # more than its refusal: not counted in the line on a file
            # before the back part, as untold leaves it out.
            if a != 'closed':
                if earlier:
                    rec['back_earlier'] = earlier
                if utf8_unsaid:
                    rec['utf8_earlier'] = utf8_unsaid
            back_said = [(f'whether their result converts back to the database\'s '
                          f'bytes is not known: {w}', s) for w, s in back_whys]
            if 'error' in (b, a):
                # An error line says nothing of the back leg: what it cannot
                # say goes in the line on what is not checked as well.
                if back_said:
                    rec['back_why'] = ' and '.join(f'{w} (on the {s} machine)'
                                                   for w, s in back_said)
                rec['line'], rec['apart'] = 'error', None
                rec['text'] = atext if a == 'error' else btext
                if a == 'closed':
                    rec['group'] = ('one side', ('old', 'refused', ''))
                elif b == 'none' and vo[0] == 'refused':
                    rec['group'] = ('one side', ('new', 'refused', ''))
                elif b == 'none' and vo[0] == 'absent':
                    rec['group'] = ('one side', ('new', 'absent', ''))
                elif b == 'none':
                    rec['group'] = ('one side', ('new', 'unknown', change))
                elif kind[0] != 'enc':
                    # The databases' encoding is not known, and glibc that
                    # cannot convert the locale's own falls back to ASCII for
                    # every one of them.
                    where = ('both machines' if a == b == 'error' else
                             'the new machine' if a == 'error' else 'the old machine')
                    why = (kind[1] if kind[0] == 'unread' else
                           ('its encoding is one PostgreSQL does not know, so a '
                            'database of any encoding can use it', None))
                    rec['group'] = ('anydb', (where, why[0] + (
                        f' (on the {why[1]} machine)' if why[1] else '')))
                    rec['apart'] = (btext, atext)
                elif vn[0] == 'accepted' and vn[1] != kind[1] and a == 'error':
                    # A database of the old encoding under the new one, whose
                    # converter the new machine's glibc lacks.
                    where = 'both machines' if b == 'error' else 'the new machine'
                    rec['group'] = ('moved', (where, vo[1], vn[1], bwhy[0]
                                              if b == 'unknown' else ''))
                    rec['apart'] = (btext, atext)
                elif a == 'error' and b == 'error':
                    rec['group'] = ('both',)
                elif a == 'error' and b == 'works' and 'old' in rec['unsaid']:
                    # The old machine's file tried one character: what the
                    # rest of the text does there is not known.
                    rec['group'] = ('one side', ('new', 'unknown', UNSAID))
                elif a == 'error' and b == 'works':
                    rec['group'] = ('changed',)
                elif b == 'error' and a == 'works':
                    rec['group'] = ('back',)
                elif a == 'error':
                    rec['group'] = ('one side', ('new', 'unknown', bwhy[0]))
                else:
                    rec['group'] = ('one side', ('old', 'unknown', awhy[0]))
                continue
            # A database that does not open on the new machine says nothing
            # more than its refusal. Where the conversion back is not known,
            # neither is what upper() gives there.
            if a != 'closed' and ('unknown' in (b, a) or back_said):
                # Each reason once, with the machine it is about; one both
                # machines gave alike is said once, with neither.
                whys = []
                for s, w in ((b, bwhy), (a, awhy)):
                    if s == 'unknown' and w not in whys:
                        whys.append(w)
                for w in back_said:
                    if w not in whys:
                        whys.append(w)
                if (len(whys) == 2 and whys[0][0] == whys[1][0]
                        and None not in (whys[0][1], whys[1][1])):
                    whys = [(whys[0][0], None)]
                rec['line'] = 'unknown'
                rec['why'] = reasons_said(whys)
            elif name in self.refused or (name in added and 'elsewhere' not in (b, a)):
                # Named as refused, or among those only on the new machine;
                # one of an encoding PostgreSQL does not know is in that line
                # too.
                pass
            elif 'elsewhere' in (b, a):
                rec['line'] = 'elsewhere'
            elif b in ('one byte', 'none') and a == 'one byte':
                rec['line'] = 'one byte'
            else:
                rec['line'] = 'converts'
            # Converting forward is not converting back: where a file did
            # not measure the back leg, the locale leaves the line on what
            # works, and is counted in the line on that file.
            if ((rec.get('back_earlier') or rec.get('utf8_earlier'))
                    and rec['line'] == 'converts'):
                rec['line'] = 'back unknown'
        self.records = out
        return out


# The machines a line of use_texts names, and the side its data says it
# with; SIDE_WHERE as where_text says it.
WHERE_SIDE = {'both machines': 'both', 'the old machine': 'old',
              'the new machine': 'new'}
SIDE_WHERE = {side: 'on ' + where for where, side in WHERE_SIDE.items()}


def entries_said(entries, said):
    """The entries of a line of use_texts, each as said() prints its data
    and its names after it: 'EUC-JP: 3 character(s) (ja_JP, ja_JP.eucjp);
    ...'."""
    return '; '.join(f'{said(e)} ({", ".join(map(shown, e["names"]))})'
                     for e in entries)


def partial_said(d):
    """What one entry of the line on part of the text says glibc refuses:
    each part (lacking_data), and each side whose file cannot say."""
    return (' and '.join(lacking_said(p, 'sequence(s)') for p in d['parts'])
            + ''.join(f', not known on the {side} machine'
                      for side in d['unknown_on']))


def wrong_said(d):
    """What one entry of the line on a wrong result says: the characters
    each machine does not turn back (lacking_data), and how many of them
    through lower(): one count where the machines name one set of
    characters, else one count a machine."""
    text = ' and '.join(lacking_said(p, 'character(s)') for p in d['parts'])
    if len(d['lower']) == 1:
        k = d['lower'][0]['count']
        return text + (f', {k} of them through lower()' if k
                       else ', none through lower()')
    return text + ', through lower(): ' + ' and '.join(
        f'{x["count"]} on the {x["side"]} machine' for x in d['lower'])


def changed_said(d):
    """What one entry of the line on other bytes says."""
    return f'{d["encoding"]}: {d["count"]} character(s)'


def use_back_said(d):
    """The line on the locales whose text the new machine alone converts,
    from use_texts' data D; none where there is none."""
    if not d.get('back'):
        return []
    return [f'{FN} convert text on the new machine in '
            f'{names_count(d["back"])} locale(s) '
            'whose encoding the old machine\'s glibc could not convert: '
            + codeset_said(d['back']) + '.']


def use_converts_said(d):
    """The line on the locales whose text converts on both machines, those
    of one byte, those left out and those the line on another encoding
    names, from use_texts' data D; none where a file does not say."""
    if d['state'] != 'checked':
        return []
    line = (f'{FN}: text that is not ASCII converts on both machines in '
            f'{d["converts"]} locale(s); in the '
            f'{d["one_byte"]} of an encoding of one byte PostgreSQL '
            'never converts it in a database of that encoding.')
    if d['left_out']:
        line += (f' Left out: {names_count(d["left_out"])} '
                 'locale(s) of an encoding PostgreSQL allows only on the '
                 'client, so no database converts text with them ('
                 + codeset_said(d['left_out']) + ').')
    if d['elsewhere']:
        line += (f' The {d["elsewhere"]} locale(s) of an encoding '
                 'PostgreSQL does not know are in the line on a database of '
                 'another encoding.')
    return [line]


def use_texts(model):
    """([line], data): what upper(), lower(), initcap(), ILIKE and
    full-text search do with each locale, from the model's records
    (TextModel.use_records). In a database of more than one
    byte per character they turn its text into wide characters through
    glibc (char2wchar, PostgreSQL 13 to 18), and stop with an error where
    glibc cannot; and turn the result back into bytes (wchar2char), which
    upper(), lower() and initcap() never check (what each version of
    PostgreSQL then does is in the line on it).

    Each locale goes in the line of its worst database. A locale whose
    converter refuses some sequences a database of its encoding accepts
    (refused_in_own) is also named in the line on part of the text, which
    takes its place in the line on what works; so is one a machine does
    not turn every character back for (back_error), or turns back
    otherwise than the other (back_change), each in a line of its own,
    beside whatever line its forward leg is in; and one of the nine that
    a file of the format before the converter part tested with one
    character that converted (untold), on each side whose forward leg
    works, whatever its line (16.24). A file of a format before the back
    part cannot say what comes back for any locale: those whose text it
    reads past ASCII are counted in one line, each a row of the file. C
    and POSIX never reach glibc (asc_tolower). A locale glibc refuses on a
    side is named on its own, and here only beside an error of the other
    side, or, when the old machine refused it, beside a NOT checked of the
    new one; a locale only on the new machine only where its databases
    made there give an error, were not checked, or are of an encoding
    PostgreSQL does not know. A `!!` is a Bang with its kind and data
    (report_blocks), its lists printed from that data; the rest, and the
    characters file's rows (use_rows_of), are data too (the second value:
    state, one of run_store.USE_STATES, and what the lines and rows print),
    printed from it."""
    old, new = model.old.data, model.new.data
    earlier = [side for side, data in zip(('OLD', 'NEW'), (old, new))
               if 'postgres_use' not in data['held']]
    out = []
    if earlier:
        out.append(bang('use_earlier_format', {'side': side_of(earlier)}))
        if len(earlier) == 2:
            data = use_held({'state': 'not checked'})
            return use_said(out, data), data
    items = []   # the rows of each locale, in their order (use_rows_of)
    # The line each locale goes to, those on both machines and those only
    # on the new one apart: what the counts of the line on what converts
    # are counted from, held to the locales of the comparison.
    lines, added = {}, {}
    only_new = set(model.only_new)
    data = {'state': 'checked', 'rows': items, 'lines': lines,
            'added': added, 'back': [], 'groups': [], 'back_groups': [],
            'back_changed': [], 'part_unknown': [], 'back_not_checked': []}
    if earlier:
        data.update(state='partly', earlier=side_of(earlier))
    groups = {k: [] for k in ('changed', 'back', 'both', 'converts', 'one byte',
                              'left out', 'elsewhere', 'back unknown')}
    back_earlier = {}   # {name: the sides whose file has no back part}
    utf8_earlier = {}   # {name: the sides whose file tried one character of UTF-8}
    unknown, one_side, moved, anydb, rows, codesets = {}, {}, {}, {}, [], {}
    partial = {}   # {name: {side: (encoding, the sequences glibc refuses)}}
    unsaid = {}    # {name: the sides whose file says nothing of those}
    views = {}     # {name: (old view, new view)}
    back_error = {}   # {name: {side: (encoding, {character: what is refused})}}
    back_change = {}  # {name: [(character, old bytes, new bytes)]}
    works = {}        # {name: the sides whose forward leg works}

    def error(name, label, before, after, text, apart=None):
        # One row of the character measured; where the two machines
        # measured characters of two encodings (apart: (old's, new's)),
        # one row each, of each error, with what the other machine's
        # converter does with those bytes where it measured that encoding.
        codesets[name] = label
        if apart:
            vo, vn = views[name]
            out = []
            for side, s, t in (('old', before, apart[0]), ('new', after, apart[1])):
                if s != 'error':
                    continue
                other = (sequence_state(vn, model.new, t[1][1]) if side == 'old'
                         else sequence_state(vo, model.old, t[1][1]))
                b, n = ('error', other) if side == 'old' else (other, 'error')
                row = use_row(t[1][0], t[1][1], b, n)
                # Each machine's row, once where both say the same.
                if row not in out:
                    out.append(row)
            items.append({'name': name, 'kind': 'error', 'rows': out})
            return
        items.append({'name': name, 'kind': 'error', 'rows': [use_row(
            text[1][0], text[1][1], USE_BEFORE.get(before, 'not measured'),
            USE_BEFORE.get(after, 'not measured'))]})

    for rec in model.use_records():
        name, line = rec['name'], rec['line']
        (added if name in only_new else lines)[name] = line or 'none'
        if 'views' in rec:
            views[name] = rec['views']
            if rec['partial']:
                partial[name] = rec['partial']
            if rec['unsaid']:
                unsaid[name] = rec['unsaid']
            if rec.get('back_error'):
                back_error[name] = (rec['back_error'], rec.get('back_read', {}))
            if rec.get('back_change'):
                back_change[name] = rec['back_change']
            if rec.get('back_earlier'):
                back_earlier[name] = rec['back_earlier']
            if rec.get('utf8_earlier'):
                utf8_earlier[name] = rec['utf8_earlier']
            if rec.get('back_why'):
                # In an error line, which says nothing of the back leg.
                codesets.setdefault(name, rec['label'])
                unknown.setdefault(rec['back_why'], []).append(name)
                items.append({'name': name, 'kind': 'not checked',
                              'why': rec['back_why']})
            # A file before the converter part says nothing of the rest of
            # the text on a side whose forward leg works in some database,
            # whatever line the locale is in (16.24: only on the new
            # machine, refused on the old one, or not known for another
            # reason), but an error line, which says what it does, and a
            # database that does not open on the new machine.
            if 'a' in rec and rec['a'] != 'closed' and (
                    line != 'error' or rec.get('group') == ('back',)):
                works[name] = rec['works']
        if line == 'left out':
            codesets[name] = rec['label']
            groups['left out'].append(name)
        elif line == 'error':
            group = rec['group']
            if group[0] == 'one side':
                one_side.setdefault(group[1], []).append(name)
            elif group[0] == 'anydb':
                anydb.setdefault(group[1], []).append(name)
            elif group[0] == 'moved':
                moved.setdefault(group[1], []).append(name)
            else:
                groups[group[0]].append(name)
            error(name, rec['label'], rec['b'], rec['a'], rec['text'], rec['apart'])
        elif line == 'unknown':
            codesets[name] = rec['label']
            unknown.setdefault(rec['why'], []).append(name)
            items.append({'name': name, 'kind': 'not checked',
                          'why': rec['why']})
        elif line is not None:
            groups[line].append(name)
    if groups['changed']:
        out.append(bang('use_error_new', {'groups': by_codeset_data(
            groups['changed'], codesets)}))
    data['back'] = by_codeset_data(groups['back'], codesets)
    if groups['both']:
        out.append(bang('use_error_both', {'groups': by_codeset_data(
            groups['both'], codesets)}))
    for (where, x, y, why), group in sorted(moved.items()):
        out.append(bang('use_error_moved',
                        {'side': WHERE_SIDE[where], 'from': x, 'to': y,
                         'why': [why] if why else [],
                         'groups': by_codeset_data(group, codesets)}))
    for (where, why), group in sorted(anydb.items()):
        out.append(bang('use_error_any_db',
                        {'side': WHERE_SIDE[where], 'why': why,
                         'groups': by_codeset_data(group, codesets)}))
    for (side, kind, why), group in sorted(one_side.items()):
        out.append(bang('use_error_one_side',
                        {'side': side, 'reason': kind,
                         'why': [why] if kind == 'unknown' else [],
                         'groups': by_codeset_data(group, codesets)}))
    if partial:
        # Grouped by what each machine refuses, the locales of one
        # encoding together: one converter per encoding on a machine.
        said = {}
        for name, sides in partial.items():
            encs = {enc for enc, _ in sides.values()}
            parts = ([lacking_data(next(iter(encs)),
                                   {s: r for s, (e, r) in sides.items()})]
                     if len(encs) == 1 else
                     [lacking_data(e, {s: r})
                      for s, (e, r) in sorted(sides.items())])
            d = {'parts': parts, 'unknown_on': sorted(unsaid.get(name, ()))}
            said.setdefault(partial_said(d), (d, []))[1].append(name)
        entries = [dict(d, names=sorted(group))
                   for _, (d, group) in sorted(said.items())]
        out.append(bang('use_error_partial', {'entries': entries}))
        data['groups'] = refused_groups_of(partial, views, model.machines)
        # Counted there, never as converting.
        groups['converts'] = [n for n in groups['converts'] if n not in partial]
    if back_error:
        said = {}
        for name, (sides, _) in back_error.items():
            encs = {enc for enc, _ in sides.values()}
            parts = ([lacking_data(next(iter(encs)),
                                   {s: set(r) for s, (e, r) in sides.items()})]
                     if len(encs) == 1 else
                     [lacking_data(e, {s: set(r)})
                      for s, (e, r) in sorted(sides.items())])
            # lower() and what reads it fail only where the lower case
            # does not convert back.
            lowered = {s: {c for c, fns in r.items()
                           if any(f == 'lower' for f, _ in fns)}
                       for s, (_, r) in sides.items()}
            if len({frozenset(r) for _, r in sides.values()}) == 1:
                # One set of characters, on one machine or both: one count.
                lower = [{'side': side_of(sorted(lowered, reverse=True)),
                          'count': len(next(iter(lowered.values())))}]
            else:
                lower = [{'side': s, 'count': len(lowered[s])}
                         for s in ('old', 'new') if s in lowered]
            d = {'parts': parts, 'lower': lower}
            said.setdefault(wrong_said(d), (d, []))[1].append(name)
        entries = [dict(d, names=sorted(group))
                   for _, (d, group) in sorted(said.items())]
        out.append(bang('use_wrong_result', {'entries': entries}))
        data['back_groups'] = back_groups_of(back_error)
        groups['converts'] = [n for n in groups['converts'] if n not in back_error]
    if back_change:
        said = {}
        for name, chg in back_change.items():
            d = {'encoding': views[name][1][1] or views[name][0][1],
                 'count': len(chg)}
            said.setdefault(changed_said(d), (d, []))[1].append(name)
        entries = [dict(d, names=sorted(group))
                   for _, (d, group) in sorted(said.items())]
        out.append(bang('use_back_changed', {'entries': entries}))
        data['back_changed'] = [{'name': name, 'characters': [
            {'char': c, 'old': back_side(a), 'new': back_side(b)}
            for c, a, b in chg]} for name, chg in sorted(back_change.items())]
        groups['converts'] = [n for n in groups['converts'] if n not in back_change]
    # A file of the format before the converter part tried one character,
    # which says nothing of the sequences glibc refuses: a locale that the
    # line above does not name is not known to convert all its text on a
    # machine whose file is of that format.
    # Each side whose forward leg works, whatever line the locale is in: a
    # locale only on the new machine, or one glibc refused on the old one,
    # is in no line of its own here (16.24).
    untold = {}
    for name in sorted(unsaid):
        # UTF-8's are counted in the line on a file before the back part.
        sides = {s for s in unsaid[name] & works.get(name, set())
                 if views[name][('old', 'new').index(s)][1] != 'UTF-8'}
        if sides and name not in partial:
            untold.setdefault(where_text(sides), {})[name] = (
                views[name][1][1] or views[name][0][1])
    if untold:
        places = [{'side': WHERE_SIDE[where[3:]],
                   'groups': by_codeset_data(group, group)}
                  for where, group in sorted(untold.items())]
        out.append(bang('use_partial_unknown', {'places': places}))
        data['part_unknown'] = [{'name': n, 'side': WHERE_SIDE[where[3:]]}
                                for where, group in sorted(untold.items())
                                for n in sorted(group)]
        groups['converts'] = [n for n in groups['converts']
                              if not any(n in g for g in untold.values())]
    def compact():
        """The line on what a file of a format before the back part cannot
        say: of no locale, so the locales are counted, each a row of the
        file; one of UTF-8 there was tried on one character of its
        encoding too. Said also where the other file is too old for the
        lines on what each locale does."""
        if not (back_earlier or utf8_earlier):
            return
        either = {n: back_earlier.get(n, set()) | utf8_earlier.get(n, set())
                  for n in set(back_earlier) | set(utf8_earlier)}
        sides = sorted({s for g in either.values() for s in g}, reverse=True)
        counts = {}
        for name in either:
            enc = views[name][1][1] or views[name][0][1]
            counts[enc] = counts.get(enc, 0) + 1
        encodings = [{'encoding': enc, 'count': n}
                     for enc, n in sorted(counts.items())]
        out.append(bang('use_back_not_checked',
                        {'side': side_of(sides), 'utf8': len(utf8_earlier),
                         'encodings': encodings}))
        data['back_not_checked'] = [
            {'name': n, 'utf8': n in utf8_earlier,
             'side': WHERE_SIDE[where_text(either[n])[3:]]}
            for n in sorted(either)]

    if earlier:
        compact()
        return use_said(out, data), use_held(data)
    if unknown:
        reasons = [{'why': why, 'groups': by_codeset_data(group, codesets)}
                   for why, group in sorted(unknown.items())]
        out.append(bang('use_not_checked', {'reasons': reasons}))
    compact()
    data.update(converts=len(groups['converts']),
                one_byte=len(groups['one byte']),
                left_out=by_codeset_data(groups['left out'], codesets),
                elsewhere=len(groups['elsewhere']))
    return use_said(out, data), use_held(data)


CTYPE_LINE = 'Character rules (LC_CTYPE)'
# Who reads the bytes of a group of one-byte locales (ctype_byte_finding),
# as its head says it and the summary page repeats it under the group.
BYTES_READ_BY = (
    'A database of one byte per character, SQL_ASCII too, reads them in '
    'upper(), lower(), initcap(), ILIKE, regular expressions and full-text '
    'search. A database of any other encoding, UTF8 too, reads every byte in '
    "fuzzystrmatch and, on PostgreSQL 14 to 18.1, in ltree's labels, and "
    'reads the ASCII bytes in the character tests of full-text search, ltree '
    'and pg_trgm and, except in UTF8, in regular expressions')
# The encodings of the databases whose character rules are read through
# glibc's converter (euc_texts): EUC_JP, EUC_KR, EUC_CN and EUC_TW, as glibc
# names the locales' encodings (PostgreSQL reads GB2312 as EUC_CN,
# chklocale.c).
CTYPE_EUC = ('EUC-JP', 'EUC-KR', 'GB2312', 'EUC-TW')
CTYPE_BYTE_ROWS = ('toupper', 'tolower') + CTYPE_CLASSES
# What a reader calls the class a character is in, by the first class of
# these it is in.
CTYPE_KINDS = (('alpha', 'letter'), ('digit', 'digit'),
               ('punct', 'punctuation'), ('space', 'space'),
               ('print', 'another printable character'))
# The classes a change of kind accounts for; a change of any other is named.
CTYPE_NAMED = ('upper', 'lower', 'xdigit')


def ctype_wide_of(part, key):
    """(towupper, towlower, classes) of a wide table: two maps, and each
    class as its runs."""
    w = json.loads(ctype_unpacked(part['wide'], key, wide_whole).decode('ascii'))
    return dict(map(tuple, w['upper'])), dict(map(tuple, w['lower'])), w['classes']


def in_runs(runs, starts, c):
    """Is c in one of runs, whose first code points are starts?"""
    i = bisect.bisect_right(starts, c) - 1
    return i >= 0 and c <= runs[i][1]


def runs_differ(a, b):
    """The code points in one of two lists of runs and not in the other.
    Between two neighbouring edges of either list, a code point is in both,
    in one or in neither alike, so one look per stretch tells."""
    edges = sorted({x for r in a + b for x in (r[0], r[1] + 1)})
    sa, sb = [r[0] for r in a], [r[0] for r in b]
    out = []
    for lo, hi in zip(edges, edges[1:]):
        if in_runs(a, sa, lo) != in_runs(b, sb, lo):
            out.extend(range(lo, hi))
    return out


def ctype_kind(classes):
    return next((word for k, word in CTYPE_KINDS if k in classes), 'no class')


def ctype_how(cp, maps, was, now, shown_as, exact_as):
    """(what the report says, what the file says) of a character or byte
    whose rules changed: maps are ((old upper, new upper), (old lower, new
    lower)), was and now its classes on each machine; shown_as and exact_as
    write a value for the report and for the file."""
    words, exact = [], []
    for (x, y), name in zip(maps, ('capital', 'small letter')):
        if x == y:
            continue
        if x == cp:
            words.append(f'gains the {name} {shown_as(y)}')
        elif y == cp:
            words.append(f'loses the {name} {shown_as(x)}')
        else:
            words.append(f'{name} {shown_as(x)} -> {shown_as(y)}')
        exact.append(f'{"upper" if name == "capital" else "lower"}: '
                     f'{"itself" if x == cp else exact_as(x)} -> '
                     f'{"itself" if y == cp else exact_as(y)}')
    if was != now:
        exact.append(f'classes: {" ".join(was) or "none"} -> '
                     f'{" ".join(now) or "none"}')
        before, after = ctype_kind(was), ctype_kind(now)
        if before != after:
            words.insert(0, f'{before} -> {after}')
        for k in CTYPE_CLASSES if before == after else CTYPE_NAMED:
            if (k in was) != (k in now):
                words.append(f'{"joins" if k in now else "leaves"} [[:{k}:]]')
    return ', '.join(words), '; '.join(exact)


def ctype_change_data(maps, was, now, as_value):
    """A character's or byte's change of rules as data: of its upper and
    of its lower, each that changed, the old value and the new
    ({'old', 'new'}, as as_value writes one); of its classes, where they
    changed, the old ones and the new ones, each list in CTYPE_CLASSES'
    order. maps are ((old upper, new upper), (old lower, new lower))."""
    d = {}
    for (x, y), k in zip(maps, ('upper', 'lower')):
        if x != y:
            d[k] = {'old': as_value(x), 'new': as_value(y)}
    if was != now:
        d['classes'] = {'old': list(was), 'new': list(now)}
    return d


def ctype_change_said(d, cp, shown_as, exact_as, of_value):
    """ctype_how's (what the report says, what the file says) of the
    character or byte cp, printed from ctype_change_data's d; of_value
    reads a value d holds."""
    maps = tuple((of_value(d[k]['old']), of_value(d[k]['new'])) if k in d
                 else (cp, cp) for k in ('upper', 'lower'))
    c = d.get('classes', {'old': [], 'new': []})
    return ctype_how(cp, maps, c['old'], c['new'], shown_as, exact_as)


def ctype_wide_data(old_part, ok, new_part, nk):
    """[{'char', 'classified', and ctype_change_data's keys}] of every code
    point whose towupper, towlower or class differs between two wide
    tables, in order. Classified: the old table maps it or puts it in a
    class."""
    a, b = ctype_wide_of(old_part, ok), ctype_wide_of(new_part, nk)
    changed = set()
    for i in (0, 1):
        changed |= {c for c in set(a[i]) | set(b[i]) if a[i].get(c, c) != b[i].get(c, c)}
    starts = {}
    for k in CTYPE_CLASSES:
        changed.update(runs_differ(a[2][k], b[2][k]))
        starts[k] = ([r[0] for r in a[2][k]], [r[0] for r in b[2][k]])
    out = []
    for cp in sorted(changed):
        was = [k for k in CTYPE_CLASSES if in_runs(a[2][k], starts[k][0], cp)]
        now = [k for k in CTYPE_CLASSES if in_runs(b[2][k], starts[k][1], cp)]
        maps = tuple((a[i].get(cp, cp), b[i].get(cp, cp)) for i in (0, 1))
        out.append(dict({'char': f'U+{cp:04X}',
                         'classified': bool(was) or cp in a[0] or cp in a[1]},
                        **ctype_change_data(maps, was, now,
                                            lambda c: f'U+{c:04X}')))
    return out


def ctype_wide_said(x, encoding=None):
    """(code point, classified, report's words, file's words) of an entry
    of ctype_wide_data, printed from it, each character shown where an
    output of ENCODING can print it (glyph)."""
    cp = code_point(x['char'])
    words, exact = ctype_change_said(
        x, cp, lambda c: short_character(c, encoding),
        lambda c: f'U+{c:04X}', code_point)
    return cp, x['classified'], words, exact


def initcap_answers(old_part, ok, new_part, nk, chars):
    """{character of CHARS: (old answer, new answer)}, each named by its code
    points ('U+0282 U+0282'): what initcap() gives a UTF8 database of the
    character written twice, where two wide tables answer otherwise.
    PostgreSQL maps the first by towupper, and the second by towlower if the
    first, mapped, is alphanumeric (iswalnum), else by towupper
    (formatting.c:1955-1964@REL_14_19; pg_locale_libc.c:309-316@REL_18_6): of a
    character whose map or class does not change, the tables' answer, which
    what changes (ctype_wide_data) does not give."""
    sides = [(t[0], t[1], t[2]['alnum'], [r[0] for r in t[2]['alnum']])
             for t in (ctype_wide_of(old_part, ok),
                       ctype_wide_of(new_part, nk))]

    def answer(upper, lower, alnum, starts, cp):
        first = upper.get(cp, cp)
        second = lower.get(cp, cp) if in_runs(alnum, starts, first) else first
        return f'U+{first:04X} U+{second:04X}'
    out = {}
    for char in chars:
        old, new = (answer(*side, code_point(char)) for side in sides)
        if old != new:
            out[char] = (old, new)
    return out


def ctype_tests(changes, initcap):
    """([(code point, kind, name, old answer, new answer)], skipped):
    every answer a UTF8 database gets from a character of CHANGES, those of a
    group of the character rules (ctype_grouped), that differs between the two
    machines, for the SQL files of --sql-to; the answers never equal.

    kind 'text': name is the function upper, lower or initcap, whose answer
    is the UTF-8 of the text it gives, in hexadecimal. kind 'class': name
    is a class of CTYPE_CLASSES, whose answer is 't' or 'f'; two classes,
    upper and lower, have the names of two functions, so the kind is what
    tells them apart. upper() and lower() of the character map
    it by towupper and towlower. initcap() of the character twice: INITCAP,
    {character: (old answer, new answer)}, where they differ
    (initcap_answers). A class, by a regular expression, which PostgreSQL's
    own engine answers by isw<class> in a UTF8 database. NUL and the
    surrogates, which no UTF8 text holds, are skipped and counted."""
    out, skipped = [], 0
    for x in ctype_ungrouped(changes, 'char'):
        cp = code_point(x['char'])
        if cp == 0 or 0xD800 <= cp <= 0xDFFF:
            skipped += 1
            continue
        answers = [(k, x[k]['old'], x[k]['new']) for k in ('upper', 'lower')
                   if k in x]
        if x['char'] in initcap:
            answers.append(('initcap', *initcap[x['char']]))
        out += [(cp, 'text', k, *(token_bytes(v).hex() for v in both))
                for k, *both in answers]
        if 'classes' in x:
            sides = x['classes']['old'], x['classes']['new']
            out += [(cp, 'class', k, *('t' if k in s else 'f' for s in sides))
                    for k in CTYPE_CLASSES
                    if (k in sides[0]) != (k in sides[1])]
    return out, skipped


def ctype_byte_data(old_part, ok, new_part, nk):
    """[{'byte', and ctype_change_data's keys}] of every byte whose
    toupper, tolower or class differs between two byte tables, in
    order."""
    A = ctype_unpacked(old_part['bytes'], ok, bytes_whole)
    B = ctype_unpacked(new_part['bytes'], nk, bytes_whole)
    out = []
    for i in range(256):
        if all(A[r * 256 + i] == B[r * 256 + i] for r in range(len(CTYPE_BYTE_ROWS))):
            continue
        maps = tuple((A[r * 256 + i], B[r * 256 + i]) for r in (0, 1))
        was = [k for r, k in enumerate(CTYPE_CLASSES, 2) if A[r * 256 + i]]
        now = [k for r, k in enumerate(CTYPE_CLASSES, 2) if B[r * 256 + i]]
        out.append(dict({'byte': f'{i:02X}'},
                        **ctype_change_data(maps, was, now,
                                            lambda c: f'{c:02X}')))
    return out


def ctype_byte_said(x):
    """(byte, report's words, file's words) of an entry of
    ctype_byte_data, printed from it."""
    b = int(x['byte'], 16)
    words, exact = ctype_change_said(x, b, lambda c: f'0x{c:02X}',
                                     lambda c: f'{c:02X}',
                                     lambda v: int(v, 16))
    return b, words, exact


UTF8_USE = ' that a UTF8 database can use'


def ctype_group_data(members, compared):
    """How a line names its locales, as data: how many, and each by name,
    or none where they are all those compared."""
    return {'locales': len(members),
            'names': [] if len(members) == compared else list(members)}


def ctype_group(d, which=''):
    """How a line names its locales, printed from ctype_group_data's d: all
    those compared (which says of which kind), or each."""
    if not d['names']:
        return f'the {d["locales"]} locale(s) compared on both machines{which}'
    return f'{d["locales"]} locale(s): {", ".join(map(shown, d["names"]))}'


def code_point(u):
    """The code point of 'U+0282'."""
    return int(u[2:], 16)


# The lines whose locales each kind of group compares: the characters where
# a UTF8 database can use the locale, the bytes in every locale compared.
CTYPE_COMPARED = {'character_groups': ('utf8',),
                  'byte_groups': ('utf8', 'other encoding', 'euc')}
# The sides the lines on EUC name: where a converter converts ASCII alone,
# where a reason holds (euc_texts).
CTYPE_SIDES = ('both', 'old', 'new')


def ctype_held(d):
    """D, ctype_texts' data, after checking each state, line, class and side
    it holds is one of its constants (run_store.CTYPE_STATES and
    CTYPE_LINES, and its own CTYPE_CLASSES and CTYPE_SIDES); a
    ValueError that names each other value."""
    import run_store as rs
    got = {('state', d['state'])}
    got |= {('line', v) for v in d.get('lines', {}).values()}
    e = d.get('euc', {})
    got |= {('class', k) for g in (d.get('character_groups', [])
                                   + d.get('byte_groups', [])
                                   + e.get('character_groups', []))
            for x in g['changes']
            for side in x.get('classes', {}).values() for k in side}
    got |= {('side', x['side']) for key in ('ascii_alone', 'not_checked')
            for x in e.get(key, ())}
    allowed = {'state': rs.CTYPE_STATES, 'line': rs.CTYPE_LINES,
               'class': CTYPE_CLASSES, 'side': CTYPE_SIDES}
    bad = sorted((k, v) for k, v in got if v not in allowed[k])
    if bad:
        raise ValueError(f'character rules: values outside their '
                         f'constants: {bad!r}')
    return d


def ctype_unit_key(unit):
    """How an entry's character ('char', 'U+0282') or byte ('byte',
    'E0') is ordered: by its number."""
    return code_point if unit == 'char' else (lambda b: int(b, 16))


def ctype_grouped(entries, unit):
    """ENTRIES (ctype_wide_data's, or ctype_byte_data's, by UNIT 'char'
    or 'byte') grouped by what changes: [{'chars' or 'bytes': each
    character or byte of that change, in order, and the entry's other
    keys}], in the order of each one's first; so that 5,885 characters
    that become letters on 8 -> 9 are one entry, not 5,885."""
    by = {}
    for x in entries:
        rest = {k: v for k, v in x.items() if k != unit}
        by.setdefault(json.dumps(rest, sort_keys=True),
                      (rest, []))[1].append(x[unit])
    return [dict(rest, **{unit + 's': us}) for rest, us in by.values()]


def ctype_ungrouped(changes, unit):
    """ctype_grouped's CHANGES as the entries they were made of, in
    order of their character or byte."""
    out = [dict({k: v for k, v in g.items() if k != unit + 's'}, **{unit: u})
           for g in changes for u in g[unit + 's']]
    key = ctype_unit_key(unit)
    return sorted(out, key=lambda x: key(x[unit]))


def ctype_sames(d):
    """The lines on what was compared and found the same, and on what was
    not compared, printed from ctype_texts' data d, in their order."""
    lines = d['lines']

    def count(*kinds):
        return sum(1 for v in lines.values() if v in kinds)
    builtin = [n for n in ('C', 'POSIX') if lines.get(n) == 'built in']
    elsewhere = count('other encoding', 'euc')
    out = []
    for what, key in (('character', 'character_groups'),
                      ('byte', 'byte_groups')):
        same = (count(*CTYPE_COMPARED[key])
                - sum(len(g['names']) for g in d[key]))
        if same:
            out.append({'text': f'{CTYPE_LINE} of each {what}: the same in the '
                                f'{"other " if d[key] else ""}{same} '
                                'locale(s) compared on both machines'
                                f'{UTF8_USE if what == "character" else ""}.'})
        if what == 'byte' and builtin:
            out.append({'text': f'{CTYPE_LINE}: not compared in '
                                f'{" and ".join(builtin)}, which PostgreSQL '
                                "handles itself or asks of glibc's built-in "
                                'locale, not of a locale file.'})
        if what == 'character' and elsewhere:
            out.append({'text': f'{CTYPE_LINE} of each character: not compared '
                                f'in {elsewhere} locale(s) of an encoding '
                                'no UTF8 database can use; a database that can '
                                'use them reads their rules byte by byte'
                                + (', or, in EUC, as the line on EUC says'
                                   if count('euc') else '') + '.'})
    return out


def ctype_texts(old, new, names, refused, model):
    """([line], data): what glibc's character rules
    (LC_CTYPE) answer differently on the two machines, for the locales of
    names. The data: {'state'} of run_store.CTYPE_STATES and 'utf8',
    utf8_texts' data; where compared, also {'lines': {each locale of names: its
    line of run_store.CTYPE_LINES}, 'character_groups' and 'byte_groups':
    [{'names', 'changes'}] a group of locales per set of changes, in the order
    printed, its changes as ctype_grouped writes them; 'euc', euc_texts'
    data}. The lines on what was the same and on what was not compared are
    printed from it, and what euc_texts and utf8_texts print as their
    docstrings say; the characters file's rows, from it and the data of
    the `!!` (ctype_rows_of).

    PostgreSQL picks glibc's functions by the database's encoding, never the
    locale's: in a database of more than one byte per character the wide
    ones (towupper, towlower, isw<class>), on the characters glibc's
    converter makes of its text, or that PostgreSQL decodes itself for
    regular expressions in UTF8; the byte ones (toupper, tolower,
    is<class>) in a database of one byte per character, SQL_ASCII too, and
    in some functions of every other, which the line of ctype_byte_finding
    names. So the locales are
    compared by the pair of tables they use on the two machines, which are a
    handful, and every locale of a pair changes alike. A character the old
    table did not classify counts as much as one it did: regular expressions,
    initcap() and full-text search read it otherwise all the same (measured on
    PostgreSQL 17 and 18). The characters are compared only in the locales a
    UTF8 database can use, the bytes in all.

    C and POSIX are not compared, and where the rules are compared a line
    says so: PostgreSQL handles them itself or asks glibc's built-in locale,
    never a locale file. A locale glibc refused on either side is named as
    that (TextModel.refused); one whose rules either side could not measure
    is named with why, never counted as the same; one on the new machine
    only has nothing to be compared with. A database of EUC_JP, EUC_KR,
    EUC_CN or EUC_TW hands glibc the characters glibc's converter makes of
    its text, so its locales are compared on those, from each machine's
    converter part (euc_texts). Which locales a UTF8 database can use, and
    each machine's tables, are the model's (TextModel). Each `!!` is a
    Bang with its kind and data, its counts and lists printed from that
    data."""
    earlier = [side for side, data in zip(('OLD', 'NEW'), (old, new))
               if 'ctype' not in data['held']]
    if earlier:
        # What UTF-8's converter reads needs no table of rules: one
        # machine's measurement is said all the same (utf8_texts).
        bangs, utf8 = utf8_texts(model, [n for n in names
                                         if n not in refused
                                         and n not in ('C', 'POSIX')], 1)
        data = ctype_held({'state': 'earlier format', 'utf8': utf8})
        side = side_of(earlier)
        return ctype_said([bang('ctype_earlier_format', {'side': side})]
                          + bangs, data), data
    euc = {}
    for name in names:
        for view in model.views[name]:
            if view.codeset in CTYPE_EUC:
                euc[name] = view.codeset
                break
    wide_pairs, byte_pairs, unknown, wide_of = {}, {}, {}, {}
    lines = {}
    for name in names:
        if name in refused:
            lines[name] = 'refused'
            continue
        if name in ('C', 'POSIX'):
            lines[name] = 'built in'
            continue
        keys, why = [], []
        for machine in model.machines:
            table, because = machine.rule(name)
            if table is None:
                why.append((machine.side, because))
            else:
                keys.append(table)
        if why:
            # Each side's reason on its own, as the decimals of money say
            # theirs; one reason for both, once.
            unknown[name] = ([('both', why[0][1])] if len(why) == 2
                             and why[0][1] == why[1][1] else why)
            lines[name] = 'not checked'
            continue
        wide_of[name] = (keys[0][0], keys[1][0])
        # A database or collation of UTF8 opens with a locale of UTF-8, of
        # US-ASCII (SQL_ASCII to PostgreSQL, chklocale.c:185) or of an
        # encoding PostgreSQL does not know, and with no other
        # (check_encoding_locale_matches); one made on either machine opens
        # on the new one.
        if model.serves_utf8(name):
            wide_pairs.setdefault((keys[0][0], keys[1][0]), []).append(name)
            lines[name] = 'utf8'
        else:
            lines[name] = 'euc' if name in euc else 'other encoding'
        byte_pairs.setdefault((keys[0][1], keys[1][1]), []).append(name)
    data = {'state': 'compared', 'lines': lines}
    for key, pairs, of, unit in (
            ('character_groups', wide_pairs, ctype_wide_data, 'char'),
            ('byte_groups', byte_pairs, ctype_byte_data, 'byte')):
        groups = {}
        for (ok, nk), members in pairs.items():
            got = ctype_grouped(of(old['ctype'], ok, new['ctype'], nk), unit)
            if got:
                groups.setdefault(json.dumps(got, sort_keys=True),
                                  (got, []))[1].extend(members)
        data[key] = [{'names': sorted(members), 'changes': got}
                     for got, members in sorted(groups.values(),
                                                key=lambda g: sorted(g[1]))]
    bangs = []
    for what, key in (('character', 'character_groups'),
                      ('byte', 'byte_groups')):
        compared = sum(1 for v in lines.values()
                       if v in CTYPE_COMPARED[key])
        for g in data[key]:
            members = g['names']
            group = dict(ctype_group_data(members, compared),
                         label=ctype_label(len(bangs) + 1))
            if what == 'character':
                bangs.append(ctype_character_finding(
                    [ctype_wide_said(x)
                     for x in ctype_ungrouped(g['changes'], 'char')], group))
            else:
                bangs.append(ctype_byte_finding(
                    [ctype_byte_said(x)
                     for x in ctype_ungrouped(g['changes'], 'byte')], group))
    got, data['euc'] = euc_texts(
        model, {n: c for n, c in euc.items() if n in wide_of}, wide_of,
        len(bangs) + 1)
    bangs += got
    got, data['utf8'] = utf8_texts(
        model, [n for n in names if n not in refused
                and n not in ('C', 'POSIX')],
        sum(b.kind in CTYPE_ROWS for b in bangs) + 1)
    bangs += got
    ctype_held(data)
    if unknown:
        listed = [{'name': n, 'side': side, 'why': why}
                  for n, sides in sorted(unknown.items())
                  for side, why in sides]
        bangs.append(bang('ctype_not_checked', {'locales': listed}))
    return ctype_said(bangs, data), data


EUC_LINE = f'{CTYPE_LINE} in an EUC_JP, EUC_KR, EUC_CN or EUC_TW database'
# The names a reason that starts a sentence keeps as they are (sentence).
SENTENCE_AS_IS = ('glibc', 'iconv_open')


def sentence(why):
    """A reason as the start of a sentence: capitalized, but for the
    names of SENTENCE_AS_IS, which are written as they are."""
    return why if why.startswith(SENTENCE_AS_IS) else why[:1].upper() + why[1:]


def euc_texts(model, euc, wide_of, first):
    """([`!!`], data): what the character rules answer differently in a
    database of EUC_JP, EUC_KR, EUC_CN or EUC_TW, for the locales of euc
    ({name: encoding}) whose tables both machines measured (wide_of: {name:
    (old wide key, new wide key)}); FIRST, the number of the label of the first
    group here (ctype_label). The data: {'character_groups': [{'names',
    'changes'}] of the groups whose characters' rules change, in the order
    printed, its changes as ctype_grouped writes them; 'ascii_alone': [{'side',
    'groups'}] of the locales compared for ASCII alone whose other text
    changes, a machine's converter not opening (side: on which); 'not_checked':
    [{'name', 'side', 'why'}] of each locale and side that did not say}. The
    line on ASCII alone and the `!!` of the locales not checked are printed
    from it.

    Such a database hands glibc's wide functions the characters glibc's
    converter makes of its text (char2wchar, formatting.c REL_13_23,
    pg_locale_libc.c REL_18_6); its regular expressions read the byte
    functions only below 256, ASCII alone in such text (regc_pg_locale.c),
    which the byte tables answer (ctype_byte_data). So, per locale, from
    each machine's converter part: the sequences a database accepts that
    the two machines convert to two characters, and the rules that change
    of the characters both convert to alike. A sequence glibc refuses on a
    machine stops upper() there and is named by use_texts. A machine whose
    converter does not open converts ASCII alone, so only ASCII is
    compared; one that does not say is named with why, never read as the
    same. Each `!!` is a Bang with its kind and data, its counts and lists
    printed from that data; a group's change keeps the label the
    characters file gives it and 'who', its locales as the head names
    them."""
    old, new = model.old.data, model.new.data
    changes_of, by, unknown, ascii_only = {}, {}, {}, {}
    data = {'character_groups': [], 'ascii_alone': [], 'not_checked': []}
    for name, codeset in sorted(euc.items()):
        cs = [m.codeset(name) for m in model.machines]
        if cs[0] != cs[1]:
            unknown[name] = [('both', encoding_changed(*cs))]
            continue
        # The same on both sides, and so the one of euc: load() refuses a
        # file whose order and postgres_use read two encodings.
        codeset = cs[0]
        # A converter that does not open converts ASCII alone (converter_reading).
        got = [(None, c.detail) if c.verdict == 'not checked'
               else (c.values, c.verdict == 'fails')
               for c in (m.converter(codeset) for m in model.machines)]
        why = [(side, g[1]) for side, g in zip(('old', 'new'), got) if g[0] is None]
        if why:
            unknown[name] = why
            continue
        (vo, fo), (vn, fn) = got
        if fo or fn:
            ascii_only.setdefault('both' if fo and fn else 'old' if fo else 'new',
                                  []).append(name)
        key = (codeset, vo, vn, wide_of[name])
        if key not in changes_of:
            if wide_of[name] not in changes_of:
                changes_of[wide_of[name]] = ctype_wide_data(
                    old['ctype'], wide_of[name][0], new['ctype'], wide_of[name][1])
            other = tuple((s, a, b) for s, a, b in zip(accepted_sequences(codeset),
                                                        vo, vn)
                          if a and b and a != b)
            alike = {a for a, b in zip(vo, vn) if a and a == b}
            changes_of[key] = (other, json.dumps(
                [x for x in changes_of[wide_of[name]]
                 if code_point(x['char']) in alike], sort_keys=True))
        by.setdefault(changes_of[key], {})[name] = codeset
    bangs, same = [], {}
    apart = {n for group in ascii_only.values() for n in group}
    for (other, changed), group in sorted(by.items(), key=lambda g: sorted(g[1])):
        changed = json.loads(changed)
        if not other and not changed:
            # Where a machine converts ASCII alone, the line on that says
            # what was compared.
            same.update((n, c) for n, c in group.items() if n not in apart)
            continue
        groups = by_codeset_data(group, group)
        if other:
            bangs.append(changed_finding('euc_sequences_changed', {
                'groups': groups, 'sequences': sequences_data(
                    (spaced(s), a, b) for s, a, b in other),
                'label': ctype_label(first + len(bangs))}))
        if changed:
            g = {'names': sorted(group),
                 'changes': ctype_grouped(changed, 'char')}
            data['character_groups'].append(g)
            got = [ctype_wide_said(x)
                   for x in ctype_ungrouped(g['changes'], 'char')]
            bangs.append(changed_finding('euc_characters_changed', {
                'groups': groups, 'count': len(got),
                'classified': classified_data(got),
                'label': ctype_label(first + len(bangs))}))
    if same:
        d = {'other': bool(bangs), 'groups': by_codeset_data(same, same)}
        bangs.append(bang('euc_same', d))
    changed_names = {n for (o, c), group in by.items() if o or c != '[]'
                     for n in group}
    for where, group in sorted(ascii_only.items()):
        for names, same_ascii in (
                ([n for n in group if n not in changed_names], True),
                ([n for n in group if n in changed_names], False)):
            if not names:
                continue
            x = {'side': where, 'groups': by_codeset_data(names, euc)}
            if same_ascii:
                # Only ASCII compared, beside a clean answer: easy to
                # over-read, so it keeps its !!.
                bangs.append(bang('euc_ascii_same', x))
            else:
                data['ascii_alone'].append(x)
    data['not_checked'] = [{'name': n, 'side': side, 'why': why}
                           for n, sides in sorted(unknown.items())
                           for side, why in sides]
    if data['not_checked']:
        bangs.append(bang('euc_not_checked', euc_not_checked_data(
            data['not_checked'], euc)))
    return bangs, data


def euc_not_checked_data(not_checked, euc):
    """The data of the `!!` on the locales of euc_texts' NOT_CHECKED: each
    reason once, with the machine it is about and its locales by the
    encoding EUC, {name: encoding}, gives each."""
    whys = {}
    for x in not_checked:
        whys.setdefault((x['why'], x['side']), []).append(x['name'])
    return {'reasons': [{'why': sentence(why), 'side': side,
                         'groups': by_codeset_data(names, euc)}
                        for (why, side), names in sorted(whys.items())]}


def euc_who(groups):
    """The locales a change of euc_texts names, by_codeset_data's GROUPS,
    as its head names them."""
    return (f'{sum(len(g["names"]) for g in groups)} locale(s) '
            f'({codeset_said(groups)})')


def euc_ascii_said(x, same):
    """The line on the locales of EUC compared for ASCII alone, a
    machine's converter not opening (euc_texts' {'side', 'groups'}): the
    same for ASCII (same), or compared for ASCII alone where the rest of
    their text changes."""
    machine = {'both': "neither machine's glibc can",
               'old': "the old machine's glibc could not",
               'new': "the new machine's glibc cannot"}[x['side']]
    how = ('the same for ASCII, the only text compared,' if same
           else 'compared for ASCII alone')
    return (f'{"!! " if same else ""}{EUC_LINE}: {how} in '
            f'{sum(len(g["names"]) for g in x["groups"])} locale(s), '
            f'since {machine} convert their encoding; the warning on '
            'upper(), lower() and ILIKE says what that does '
            'to the rest of the text. ' + codeset_said(x['groups']) + '.')


def ctype_label(number):
    """The name the characters file gives the group of that NUMBER of what
    changed in the character rules, its rows under it and its locales named
    once: under every locale of a group of 863, the file of 2.28 -> 2.34 was
    61 MB (measured)."""
    return f'LC_CTYPE_group_{number}'


def ctype_group_rows(names, label, of):
    """The row that names the locales, NAMES, of the group of LABEL, whose
    rows are of what OF says."""
    return names, [('LC_CTYPE group', '-', f'{label}: {of} in these '
                    'locale(s), each a row under that name', '-', '-', '-',
                    '-')]


def ctype_not_checked_rows(entries):
    """The characters file's rows of each locale whose character rules a
    side did not say ([{'name', 'side', 'why'}], in order)."""
    by = {}
    for x in entries:
        by.setdefault(x['name'], []).append(
            ('LC_CTYPE not checked', '-', f'{machine_said(x["side"])}: '
             f'{x["why"]}'.translate(TEXT_ESCAPES), '-', '-', '-', '-'))
    return [([n], r) for n, r in by.items()]


def ctype_changed_rows(label, changes, unit):
    """The rows under LABEL of a group whose rules change, from its CHANGES
    (ctype_grouped), a character ('char') or a byte ('byte') each."""
    if unit == 'byte':
        return [label], [
            ('LC_CTYPE changed', f'byte {b:02X}', exact, '-', '-', '-',
             'on both machines') for b, _, exact in map(
                 ctype_byte_said, ctype_ungrouped(changes, unit))]
    return [label], [
        ('LC_CTYPE changed', f'U+{cp:04X}', exact, '-',
         'classified' if known else 'not classified', '-',
         'on both machines') for cp, known, _, exact in map(
             ctype_wide_said, ctype_ungrouped(changes, unit))]


def ctype_converted_rows(names, d):
    """The rows of the byte sequences glibc converts to another character in
    the locales NAMES, from D, the data of their `!!`, which names one
    machine where the other did not say."""
    measured = f'on the {d["side"]} machine' if 'side' in d else (
        'on both machines')
    return [ctype_group_rows(names, d['label'], 'the byte sequence(s) glibc '
                             'converts to another character'),
            ([d['label']], [
                ('LC_CTYPE converted', f'bytes {x["bytes"]}',
                 f'{x["old"]} -> {x["new"]}', '-', '-', '-', measured)
                for x in d['sequences']])]


def ctype_rows_of(bangs, d):
    """The characters file's rows of the character rules, from BANGS, the
    run's `!!` on them, in their order, and D, ctype_texts' data: each group
    of what changed and the locales not checked, those of EUC last."""
    euc = d.get('euc', {})
    groups = {'ctype_characters_changed': iter(d.get('character_groups', ())),
              'ctype_bytes_changed': iter(d.get('byte_groups', ())),
              'euc_characters_changed': iter(euc.get('character_groups', ()))}
    rows = []
    for b in bangs:
        if b.kind in groups:
            g = next(groups[b.kind])
            byte = b.kind == 'ctype_bytes_changed'
            rows += [ctype_group_rows(
                g['names'], b.data['label'], f'the {CTYPE_ROWS[b.kind]}(s) '
                'whose rules change'), ctype_changed_rows(
                    b.data['label'], g['changes'], 'byte' if byte else 'char')]
        elif b.kind == 'euc_sequences_changed':
            rows += ctype_converted_rows(sorted(names_of(b.data['groups'])),
                                         b.data)
        elif b.kind in CTYPE_ROWS:
            rows += ctype_converted_rows(d['utf8']['names'], b.data)
        elif b.kind == 'ctype_not_checked':
            rows += ctype_not_checked_rows(b.data['locales'])
    return rows + ctype_not_checked_rows(euc.get('not_checked', ()))


UTF8_LINE = f'{CTYPE_LINE} in a UTF8 database'


def utf8_texts(model, names, number):
    """([`!!`], data): the characters glibc's converter of UTF-8 reads
    otherwise on the two machines, in the locales of names of UTF-8 on both
    (where a file says nothing of how PostgreSQL uses a locale, its order's
    encoding), from each machine's Forward of UTF-8; NUMBER, that of the
    group's label (ctype_label). A UTF8 database hands glibc's wide functions
    what that converter reads (char2wchar), so upper(), lower(), initcap(),
    ILIKE and full-text search read another character there; its regular
    expressions decode the text themselves (pg_mb2wchar_with_len, regexp.c). A
    character one machine refuses is named by use_texts; one read as the same
    other character on both is no change. Where one machine cannot say, what
    the other measured is said as that machine's alone, with why (a side that
    cannot answer never hides what the other measured). The head is a Bang with
    its kind and data, its counts and list printed from that data, which keeps
    the label the characters file gives the group and 'who', its locales as the
    head names them. The data: {'names'} of the locales its rows are under,
    none where no line is printed; the rows are printed from the names and the
    head's data."""
    members = [n for n in names
               if all(v.codeset == 'UTF-8' and v.state in ('accepted', 'unread')
                      for v in model.views[n])
               and any(v.state == 'accepted' for v in model.views[n])]
    got = [m.forward('UTF-8') for m in model.machines]
    if not members:
        return [], {'names': []}
    if all(f.state == 'converts' for f in got):
        do, dn = (f.read for f in got)
        rows_of = [(c, do.get(c, c), dn.get(c, c)) for c in sorted(set(do) | set(dn))
                   if do.get(c, c) != dn.get(c, c) and do.get(c, c) and dn.get(c, c)]
        d = {}
    else:
        measured_on = [(m, f) for m, f in zip(model.machines, got) if f.state == 'converts']
        if len(measured_on) != 1:
            return [], {'names': []}
        (m, f), = measured_on
        of = next(g for x, g in zip(model.machines, got) if x is not m)
        rows_of = [(c, c, v) for c, v in sorted(f.read.items()) if v]
        d = {'side': m.side, 'why': [] if of.state == 'earlier' else [of.why]}
    if not rows_of:
        return [], {'names': []}
    data = {'names': sorted(members)}
    d.update(locales=len(data['names']), sequences=sequences_data(
        (spaced(chr(c).encode('utf-8')), a, b) for c, a, b in rows_of))
    d['label'] = ctype_label(number)
    return [changed_finding('utf8_one_side' if 'side' in d else 'utf8_changed',
                            d)], data


def sequences_data(got):
    """[{'bytes', 'old', 'new'}] of each (byte sequence as spaced writes it,
    the character one machine converts it to, the other's): the data of
    the lines on what glibc converts otherwise (euc_texts, utf8_texts)."""
    return [{'bytes': s, 'old': f'U+{a:04X}', 'new': f'U+{b:04X}'}
            for s, a, b in got]


def sequences_items(sequences, said, encoding=None):
    """The items of such a line, printed from sequences_data's list, each
    character as said writes it for an output of ENCODING (glyph)."""
    return [f'{x["bytes"]}: {said(code_point(x["old"]), encoding)} -> '
            f'{said(code_point(x["new"]), encoding)}' for x in sequences]


def wide(v, encoding=None):
    """character(v) of what glibc gave as a wide character, which can be
    past Unicode (glibc's wchar_t holds 31 bits): then its number alone."""
    return character(v, encoding) if v < 0x110000 else f'U+{v:04X}'


def classified_data(got):
    """[{'character', 'change'}] of each character of got (ctype_wide_said)
    the old machine classified: its code point and what the report says of
    it."""
    return [{'character': f'U+{cp:04X}', 'change': words}
            for cp, k, words, _ in got if k]


def classified_of(changes, encoding):
    """classified_data's list of a group of characters whose rules change,
    from its CHANGES (ctype_grouped), each character shown where an output of
    ENCODING can print it (glyph)."""
    return classified_data([ctype_wide_said(x, encoding)
                            for x in ctype_ungrouped(changes, 'char')])


def bytes_of(changes):
    """bytes_data's list of a group of bytes whose rules change, from its
    CHANGES (ctype_grouped)."""
    return bytes_data([ctype_byte_said(x)
                       for x in ctype_ungrouped(changes, 'byte')])


def classified_items(known, encoding=None):
    """The items of a finding, printed from classified_data's list, each
    character as glyph shows it on an output of ENCODING."""
    return [f'{character(code_point(x["character"]), encoding)}: '
            f'{x["change"]}' for x in known]


def ctype_character_finding(got, group):
    """The `!!` of a group of locales whose wide tables change alike. Its
    data is the group's (ctype_group_data, with the label the characters
    file gives it), how many characters change and those classified
    (classified_data)."""
    return changed_finding('ctype_characters_changed', dict(
        group, count=len(got), classified=classified_data(got)))


def ctype_byte_finding(got, group):
    """The `!!` of a group of locales whose byte tables change alike. Its
    data is the group's (ctype_group_data, with the label the characters
    file gives it) and each byte with what the report says of it
    (bytes_data)."""
    return changed_finding('ctype_bytes_changed',
                           dict(group, bytes=bytes_data(got)))


def bytes_data(got):
    """[{'byte', 'change'}] of each byte of got (ctype_byte_said): the byte
    and what the report says of it."""
    return [{'byte': f'{b:02X}', 'change': words} for b, words, _ in got]


def changed_finding(kind, d):
    """The `!!` of KIND, one of a list of what changed in the character
    rules (CTYPE_ROWS), from its data D less 'who' (WHO), which this
    adds."""
    return bang(kind, dict(d, who=WHO[kind](d)))


# How the head of each kind of these names its locales, from its data.
WHO = {
    'ctype_characters_changed': lambda d: ctype_group(d, UTF8_USE),
    'ctype_bytes_changed': lambda d: ctype_group(d),
    'euc_sequences_changed': lambda d: euc_who(d['groups']),
    'euc_characters_changed': lambda d: euc_who(d['groups']),
    'utf8_changed': lambda d: f'{d["locales"]} locale(s) of UTF-8',
    'utf8_one_side': lambda d: f'{d["locales"]} locale(s) of UTF-8'}


def rows_said(what, characters_to):
    """Where every WHAT of a line is: the characters file's path, whole,
    or the option that writes one."""
    return (f'Every such {what} is in {characters_to}.' if characters_to else
            f'Pass --characters-to FILE for every such {what}.')


def ctype_note(x, encoding):
    """The characters file's note of a line X on the character rules
    (ctype_said): a list whole on one line, its rows in the file itself."""
    if isinstance(x, Rows):
        return f'Every such {x} is a row of this file.'
    if isinstance(x, Bang) and x.kind in CTYPE_ROWS:
        listed, tail = ctype_items(x.kind, x.data, encoding)
        return ' '.join(t for t in (x, '; '.join(listed) + (
            '.' if listed else ''), tail) if t)
    return x


def where_text(sides):
    """'on both machines', 'on the old machine' or 'on the new machine'."""
    return ('on both machines' if len(sides) == 2
            else f'on the {next(iter(sides))} machine')


def lacking_data(codeset, got):
    """What a line says of what glibc refuses of an encoding on each
    machine, as data, from {side: what glibc refuses}: the bytes its
    converter does not convert (other_encoding_text), the byte sequences
    (partial_said) or the characters it does not convert back
    (wrong_said). It holds the encoding, how many each side refuses (old
    first), and how the two sides' compare (alike): 'same' ones, 'as many' and not the same ones,
    'mixed' where neither refuses every one the other does, 'within' where
    one does, or 'one side' where one side alone refuses."""
    if len(got) < 2:
        alike = 'one side'
    elif got['old'] == got['new']:
        alike = 'same'
    elif len(got['old']) == len(got['new']):
        alike = 'as many'
    elif (not set(got['old']) <= set(got['new'])
          and not set(got['new']) <= set(got['old'])):
        alike = 'mixed'
    else:
        alike = 'within'
    return {'encoding': codeset, 'alike': alike,
            'sides': [{'side': side, 'count': len(got[side])}
                      for side in ('old', 'new') if side in got]}


def lacking_said(d, unit='byte(s)'):
    """'TIS-620: 41 byte(s) on both machines', printed from lacking_data's
    d; two machines that refuse as many, not the same ones, are told apart,
    and so are two that refuse a different number where neither refuses
    every one the other does."""
    cs, sides = d['encoding'], d['sides']
    if d['alike'] == 'same':
        return f'{cs}: {sides[0]["count"]} {unit} on both machines'
    if d['alike'] == 'as many':
        return (f'{cs}: {sides[0]["count"]} {unit} on each machine, not the '
                'same ones')
    return f'{cs}: ' + ' and '.join(
        f'{x["count"]} {unit} on the {x["side"]} machine' for x in sides) + (
            ', not all the same' if d['alike'] == 'mixed' else '')


def other_encoding_text(names, model, firm):
    """The line that names the locales of names whose encoding PostgreSQL
    does not know, or None: a database of any encoding can use one, and
    nothing here measured its order there. What upper(), lower() and ILIKE
    do there is measured on each machine that measured the converter of
    the locale's encoding (converter_part): in a database of more than one
    byte per character PostgreSQL hands glibc the database's bytes to
    convert (char2wchar, under pg_database_encoding_max_length() > 1,
    formatting.c REL_13_23, pg_locale_libc.c REL_18_6), and glibc stops on
    a byte its converter does not convert (measured on PostgreSQL 17.11 and
    18.6, 2026-10-24); where it does not stop, the result is the database's
    bytes changed as if they were of the locale's encoding, so a byte that
    converts to another character on the new machine can give another
    result.
    A machine whose converter does not open is named by use_texts. A
    machine that does not say (an encoding outside CONVERTER_CODESETS,
    16.16; a file of a format before the part; a converter not checked;
    the locale of another encoding there) is named as not known there,
    beside what the other machine measured. C and POSIX are accepted with
    every encoding and convert nothing.
    FIRM are the locales unchanged by their sort tables: glibc orders any
    bytes by the table, so the order of such a locale in a database of
    another encoding is the same on both machines too, under the same
    assumption the table's verdict rests on (CLOSING_TABLES or
    CLOSING_MIXED).
    The line is a Bang with its data, printed from it (other_encoding_said)."""
    known = model.known
    codesets, unmeasured, lacking, told = {}, {}, {}, False
    for name in names:
        if name in ('C', 'POSIX'):
            continue
        # Either machine's: a locale whose encoding PostgreSQL does not know
        # on one side can serve a database of another encoding there.
        views = model.views[name]
        for view in views:
            if ('any',) in use_kinds(view, model.client_only, known):
                codesets[name] = view.codeset
                break
        else:
            continue
        cs = codesets[name]
        # Each side that has the locale, under that encoding or another.
        got = {}
        for machine, view in zip(model.machines, views):
            if view.state == 'absent':
                continue
            c = machine.converter(cs) if view.codeset == cs else None
            got[machine.side] = (None if c is None or c.verdict == 'not checked'
                                 else 'fails' if c.verdict == 'fails'
                                 else (c.refused, c.values))
        silent = {side for side, g in got.items() if g is None}
        if silent:
            unmeasured[name] = silent
        told = told or len(silent) < len(got)
        # A side whose converter does not open converts nothing past ASCII,
        # named among the errors (use_texts). One converter per encoding on
        # a machine: every locale of it answers alike there.
        for side, g in got.items():
            if g not in (None, 'fails'):
                lacking.setdefault(cs, {})[side] = g
    if not codesets:
        return None
    d = {'groups': by_codeset_data(codesets, codesets),
         'same': sorted(x for x in codesets if x in firm), 'told': told,
         'unknown': [], 'errors': [], 'whole': [], 'other': []}
    if told:
        groups = {}
        for name, sides in unmeasured.items():
            groups.setdefault(where_text(sides), {})[name] = codesets[name]
        d['unknown'] = [{'side': WHERE_SIDE[where.replace('on ', '', 1)],
                         'groups': by_codeset_data(group, group)}
                        for where, group in sorted(groups.items())]
        errs = {cs: {side: g[0] for side, g in got.items()}
                for cs, got in lacking.items() if any(g[0] for g in got.values())}
        d['errors'] = [lacking_data(cs, got) for cs, got in sorted(errs.items())]
        whole = {}
        for cs, got in lacking.items():
            if cs not in errs:
                whole.setdefault(where_text(got), []).append(cs)
        d['whole'] = [{'side': WHERE_SIDE[where.replace('on ', '', 1)],
                       'encodings': sorted(group)}
                      for where, group in sorted(whole.items())]
        for cs, got in sorted(lacking.items()):
            if len(got) == 2:
                other = sum(1 for x, y in zip(got['old'][1], got['new'][1])
                            if x and y and x != y)
                if other:
                    d['other'].append({'encoding': cs, 'count': other})
    return bang('other_encoding', d)


def other_encoding_said(d):
    """other_encoding_text's line, printed from its data d."""
    count = sum(len(g['names']) for g in d['groups'])
    same = d['same']
    text = (f'!! Not measured in a database of another encoding: '
            f'{count} locale(s) whose encoding PostgreSQL does not '
            'know, so that CREATE DATABASE and CREATE COLLATION let a database '
            'of any encoding use one, with only a WARNING ("could not '
            'determine encoding for locale"). In such a database, a UTF8 one '
            'say, PostgreSQL hands the locale the database\'s bytes, not the '
            'ones measured here')
    listed = codeset_said(d['groups']) + '.'
    if not same:
        if not d['told']:
            return (text + ', so neither its order nor whether upper(), '
                    'lower() and ILIKE give an error there is known. ' + listed)
        text += ', so its order there is not known. ' + listed
    else:
        if len(same) == count:
            text += ('. Each one\'s compiled sort table is the same on both '
                     'machines, and glibc orders any bytes by that table, so '
                     'its order there is the same on both machines. ' + listed)
        else:
            text += (f'. Its order there is the same on both machines in the '
                     f'{len(same)} whose compiled sort table is the same on '
                     'both, since glibc orders any bytes by that table; in the '
                     f'other {count - len(same)} it is not known. '
                     + listed + ' The same sort table on both machines: '
                     + ', '.join(shown(x) for x in same) + '.')
        if not d['told']:
            return (text + ' Whether upper(), lower() and ILIKE give an error '
                    'there is not known.')
    if d['unknown']:
        text += (' Nor is whether upper(), lower() and ILIKE give an error '
                 'there known ' + '; '.join(
                     f'{SIDE_WHERE[x["side"]]}: {codeset_said(x["groups"])}'
                     for x in d['unknown']) + '.')
    if d['errors'] or d['whole']:
        parts = []
        if d['errors']:
            parts.append('upper(), lower() and ILIKE stop with "ERROR: invalid '
                         'multibyte character for locale" on text holding a byte '
                         'that glibc\'s converter of the locale\'s encoding does '
                         'not convert (' + '; '.join(map(lacking_said, d['errors']))
                         + ')')
        for x in d['whole']:
            group = x['encodings']
            parts.append(f'glibc\'s converter{"s" if len(group) > 1 else ""} of '
                         f'{" and ".join(group)} '
                         f'convert{"" if len(group) > 1 else "s"} every byte '
                         f'{SIDE_WHERE[x["side"]]}')
        text += (' Measured: in a database of more than one byte per character, '
                 + ', and '.join(parts) + '; on other text upper(), lower() and '
                 'ILIKE change the database\'s bytes as if they were of the '
                 'locale\'s encoding, which can give text that is not valid in '
                 'the database\'s encoding.')
        for x in d['other']:
            text += (f' On the new machine glibc converts {x["count"]} byte(s) '
                     f'of {x["encoding"]} to another character than on the old '
                     'one, so upper(), lower() and ILIKE can give '
                     'another result there.')
    return text


def whole_words(text, indent, more):
    """wrapped(), but a word longer than the line, such as the path of the
    characters file audit.sh names, stays whole on a line of its own: cut,
    it could not be copied."""
    return wrap_columns(text, width=78, initial_indent=' ' * indent,
                        subsequent_indent=' ' * more, break_on_hyphens=False,
                        break_long_words=False)


# ---------------------------------------------------------------------------
# Each locale's verdict from its compiled sort table (16.41 A'), beside step
# 11's. Two machines whose six items strcoll_l reads are the same bytes sort
# any text alike, given the same comparison code; step 11 measures a sample
# of strings, so where both answer, the table decides and step 11 is the
# cross-check of that code: a change step 11 finds under the same table, or
# under a table that keeps every order, says the code differs, and then no
# table decides alone; under a changed table that could not be read, it
# leaves the question open, and no table decides alone either.

TABLE_EARLIER = ('written by an earlier version of locale_order.py, which did '
                 'not read the sort tables')
TABLE_CODE_DIFFERS = ('the measurement found a change in another locale '
                      'whose sort table keeps every order on both machines, so '
                      'the two machines compare with different code and the same '
                      'table does not prove the same order')
TABLE_CODE_OPEN = ('the measurement found a change in another locale whose '
                   'sort table could not be compared, so whether the two '
                   'machines compare with the same code is not known')


def table_sides_why_not(old, new):
    """Why no locale of this pair can be compared by its sort table, or
    None: a file of an earlier format, or two machines that store numbers
    in a different byte order, whose compiled tables differ in bytes for
    the same rules."""
    parts = [d.get('collate') for d in (old, new)]
    for side, part, d in zip(('OLD', 'NEW'), parts, (old, new)):
        if part is None:
            return (f'the {side} file was {TABLE_EARLIER} ({d["format"]}); '
                    f'run --extract again on the {side.lower()} machine')
    if parts[0]['byteorder'] != parts[1]['byteorder']:
        return ('the two machines store numbers in a different byte order '
                f'({parts[0]["byteorder"]}-endian, then '
                f'{parts[1]["byteorder"]}-endian), so their compiled tables '
                'cannot be compared byte for byte')
    return None


def table_same_items(old, new, name):
    """Whether both machines read NAME's six items and found them the same
    bytes, whatever their controls said."""
    a, b = (d['collate']['locales'].get(name) for d in (old, new))
    return bool(a and b and a['state'] == b['state'] == 'file'
                and a['nrules'] and b['nrules']
                and a['fingerprint'] == b['fingerprint'])


# Why a sort table that has no levels (NRULES 0: glibc's C and POSIX, a
# locale without LC_COLLATE, and one of codepoint_collation, upstream since
# 2.35 and in RHEL 9's 2.34 by backport) is
# read as it is: strcoll is then strcmp (strcoll_l.c:270@2.28, :269@2.39).
# "Levels", not "sort rules": step 2's rules are a locale file's LC_COLLATE
# statements, which such a locale still has (C.UTF-8 on RHEL 9).
NO_LEVELS_ONE = 'on one machine it has no levels, so glibc compares bytes there'
NO_LEVELS_BOTH = ('no levels on either machine, so glibc compares bytes on '
                  'both')


def table_levels_over(old, new, name):
    """[(side, levels)] of each machine whose compiled sort table of NAME
    has more levels than step 11 names (TABLE_LEVELS), [] where none has.
    A table not read on a side has no number there, and table_route
    says why. Neither the table nor the measured test pairs can then
    say how two strings are told apart below the last level named: the
    pairs name nothing below case (relation_state)."""
    out = []
    for side, d in (('old', old), ('new', new)):
        e = d['collate']['locales'].get(name)
        if e and e['state'] == 'file' and e['nrules'] > TABLE_LEVELS:
            out.append((side, e['nrules']))
    return out


def levels_why(levels):
    """Why a locale of that many levels is not measured."""
    return (f'its sort table has {levels} levels, more than the '
            f'{TABLE_LEVELS} this tool reads')


def table_route(old, new, name):
    """(route, why) of one locale measured on both machines, by its sort
    table alone, where table_sides_why_not() is None:
      ('bytes', why)        both machines compare bytes: unchanged;
      ('identical', None)   the six items are the same bytes, read as the
                            same table, whose controls passed on both
                            machines;
      ('changed', why)      the six items differ (why None), or one machine
                            compares bytes and the other has levels;
      ('not compared', why).
    The controls are looked up by the locale's own (table, encoding), as
    measure() keys them: a pair with no control is a table not checked,
    never one that passed."""
    entries = [d['collate']['locales'].get(name) for d in (old, new)]
    # Every side's reason: a side that cannot answer never hides what the
    # other one said, nor a table it read whose control failed.
    unread = [f'not read on the {side} machine: '
              + (e['why'] if e else 'no entry')
              for side, e in zip(('old', 'new'), entries)
              if e is None or e['state'] == 'not read']
    failed = []
    for side, d, e in zip(('old', 'new'), (old, new), entries):
        if e and e['state'] == 'file' and e['table'] != 'none':
            why = collate_check_ok(d['collate']['checks'].get(
                f'{e["table"]} {d["locales"][name].get("codeset")}'))
            if why:
                failed.append(f'on the {side} machine, {why}')
    if unread:
        return 'not compared', '; '.join(unread + failed)
    a, b = entries
    zero = [e['state'] == 'builtin' or e['nrules'] == 0 for e in entries]
    if all(zero):
        return 'bytes', NO_LEVELS_BOTH
    if any(zero):
        return 'changed', NO_LEVELS_ONE
    if a['fingerprint'] != b['fingerprint']:
        return 'changed', None
    if a['table'] != b['table']:
        # The reader reads its record from the very items the fingerprint
        # is taken of: the same items and two records is the reader's
        # fault, and neither can be trusted.
        return 'not compared', '; '.join(
            ['the same compiled items gave two different readings of the '
             'table'] + failed)
    if failed:
        return 'not compared', '; '.join(failed)
    return 'identical', None


def table_verdicts(old, new, both, refused, changed, same, unmeasured,
                   charmaps=None):
    """compare()'s lists after the sort tables: (changed, same, unmeasured,
    firm, by_table, findings, naming, (routes, code)). CHARMAPS: the old
    machine's MachineCharmaps, which TableNaming names the sequences with.

    firm: the unchanged locales whose table says so, for any text.
    by_table: {locale: (why, what step 11 said, named)} of the changed
    locales whose table changed, why None or the reason a line names, named
    what TableNaming names in it where why is None (table_named). A change
    step 11 finds under the same table, or under a table whose record keeps
    every order (named 'record' or 'numbering'), or the same six items on a
    route not
    compared, stands, and makes every other locale its table alone would
    clear 'not compared' (TABLE_CODE_DIFFERS); one under a table that could
    not be compared leaves the code question open, and those locales are
    not compared either (TABLE_CODE_OPEN).
    findings: the run's findings
    'tables not compared', 'tables disagree', 'tables only' and 'tables not
    used'.
    A locale whose table has more levels than step 11 names is
    unmeasured, its route ('not measured', [(side, levels)]).
    The last value, (routes, code): each locale's (route, why), and
    'differs', 'open' or None, which table_gate reads.
    naming: the TableNaming that named them, whose tests() SqlWork takes.

    C and POSIX are glibc's own locale whatever a machine holds
    (findlocale.c:131-136@2.39, :133-138@2.28), which has no levels and
    compares bytes (C-collate.c:108-111@2.28, :31-34@2.39), so they are
    compared by that, never 'not compared'. A locale not compared keeps
    step 11's verdict, and an unchanged one is unchanged only as far as
    step 11 measured."""
    whole = table_sides_why_not(old, new)
    step11 = dict.fromkeys(changed, 'changed')
    step11.update(dict.fromkeys(same, 'same'))
    step11.update(dict.fromkeys(unmeasured, 'unmeasured'))
    lists = {'changed': [], 'same': [], 'unmeasured': []}
    firm, by_table = set(), {}
    not_compared = collections.defaultdict(list)
    disagree, only = [], []
    routes = {}
    for name in both:
        if name in refused:
            continue
        if name in ('C', 'POSIX'):
            routes[name] = 'bytes', 'built into glibc'
        elif whole:
            routes[name] = 'not compared', whole
        else:
            over = table_levels_over(old, new, name)
            routes[name] = (('not measured', over) if over
                            else table_route(old, new, name))
    # A locale not measured for its levels: its own table's route, which
    # still answers whether the two machines compare with the same code.
    over = {name: table_route(old, new, name)
            for name, (route, why) in routes.items()
            if route == 'not measured'}
    naming = TableNaming(old, new, [
        name for name, (route, why) in list(routes.items())
        + list(over.items()) if route == 'changed'], charmaps)
    named = {name: naming(name) for name, (route, why) in routes.items()
             if route == 'changed' and why is None}
    # The same table, or a record that keeps every order, and a change step
    # 11 measured: the two machines compare with different code, so the
    # same table proves nothing on them, and every other locale its table
    # alone would clear keeps step 11's verdict. Comparing bytes (0 rules)
    # is strcmp, which reads no table.
    # The same six items on a route not compared prove it as well: the
    # fingerprint is taken of the file's items, not of the reader's record.
    # A table that could not be compared leaves it open: one machine did not
    # read it, its records could not be had, or its number of levels
    # changed, so whether it keeps every order is not known. One machine
    # comparing bytes and the other with rules is a change of order, which
    # step 11's change does not contradict.
    state = {name: json.loads(got[0])['state'] for name, got in named.items()}
    alike = {name for name, st in state.items()
             if st in ('record', 'numbering')}
    same_items = {name for name, (route, why) in routes.items()
                  if route == 'not compared' and not whole
                  and table_same_items(old, new, name)}
    unknown = {name for name, st in state.items()
               if st in ('unread', 'levels')} | {
        name for name, (route, why) in routes.items()
        if route == 'not compared' and not whole and name not in same_items}
    # Not measured for its levels, read the same on both machines or not
    # compared, and changed in what step 11 measured: whether the code
    # differs is left open (TABLE_CODE_OPEN: a table step 11 cannot read
    # whole), never cleared, and no `!!` lists it as changed.
    for name, (route, why) in over.items():
        st = (json.loads(naming(name)[0])['state']
              if route == 'changed' and why is None else None)
        if route in ('identical', 'not compared') or st in (
                'record', 'numbering', 'unread', 'levels'):
            unknown.add(name)
    differs = any((route == 'identical' or name in alike
                   or name in same_items) and step11[name] == 'changed'
                  for name, (route, why) in routes.items())
    unsure = not differs and any(name in unknown and step11[name] == 'changed'
                                 for name in routes)
    for name, (route, why) in routes.items():
        s11 = step11[name]
        if route == 'not measured':
            # More levels than step 11 names: not measured, whatever
            # its table or step 11's pairs say (table_levels_over).
            lists['unmeasured'].append(name)
            continue
        if (differs or unsure) and route == 'identical' and s11 != 'changed':
            route, why = 'not compared', (TABLE_CODE_DIFFERS if differs
                                          else TABLE_CODE_OPEN)
        if route in ('identical', 'bytes'):
            if s11 == 'changed':
                lists['changed'].append(name)
                disagree.append(name)
            else:
                lists['same'].append(name)
                firm.add(name)
                if s11 == 'unmeasured':
                    only.append(name)
        elif route == 'changed':
            lists['changed'].append(name)
            by_table[name] = (why, s11, named.get(name))
            if name in alike and s11 == 'changed':
                disagree.append(name)
        else:
            not_compared[why].append(name)
            lists[s11].append(name)
            if name in same_items and s11 == 'changed':
                disagree.append(name)
    findings = [('tables not compared', {
        'why': why, 'names': names,
        # The reason's: a check of a table that is the same on both machines
        # (table_route), or none (a table not read; the whole pair's; the
        # code's).
        'same_items': names[0] in same_items})
        for why, names in sorted(not_compared.items(),
                                 key=lambda kv: (-len(kv[1]), kv[0]))]
    if disagree:
        findings.append(('tables disagree', {'names': disagree}))
    if only:
        findings.append(('tables only', {'names': only}))
    # Whether the two machines may compare with different code: then no
    # pair is read from the tables either (table_gate), and the run says so
    # once, under the line that says why ('tables disagree', which every
    # locale of `differs` is in, and those that compare bytes on both).
    code = 'differs' if disagree else 'open' if unsure else None
    if code:
        findings.append(('tables not used', {'code': code}))
    return (lists['changed'], lists['same'], lists['unmeasured'], firm,
            by_table, findings, naming, (routes, code))


# What step 11 said of a locale whose table changed (TABLE_SAID), and why a
# changed table names nothing or what it names (TableNaming): its data in
# change_groups' sort_table, closed sets.
TABLE_STEP11 = ('changed', 'same', 'unmeasured')
TABLE_NAMED = ('named', 'record', 'numbering', 'unread', 'levels')
TABLE_SAID = {'changed': None,
              'same': 'no change was seen in the strings measured',
              'unmeasured': 'it could not be measured'}


def table_named(data, items=()):
    """What TableNaming names in a changed table, as one hashable value:
    (its data as JSON, its items [(kind, as the characters file names
    it)]). The data: {'state': 'named', 'counts': {'marked', 'old', 'new',
    'flip'}, 'more': how many items the report does not list, 'others':
    whether one is named by its bytes}; {'state': 'record'} or
    {'state': 'numbering'}, which name nothing; {'state': 'unread',
    'reasons': [why a side's record cannot be had]}; {'state': 'levels',
    'old', 'new': each side's number of levels}."""
    if data['state'] not in TABLE_NAMED or \
            bool(items) != (data['state'] == 'named'):
        raise ValueError(f'a sort table named as {data!r}')
    return json.dumps(data, sort_keys=True), tuple(items)


def table_data(why, s11, named):
    """The sort_table of a group whose table changed (change_groups), from
    table_verdicts' (why, what step 11 said, named): {'state': 'changed',
    'step11': TABLE_STEP11, 'reason': 'no levels on one machine' or
    'items differ', and, where the six items differ, 'naming':
    table_named's data, and where it names items, every one of them as
    [kind, how the characters file names it] under 'items', in their
    order}."""
    if s11 not in TABLE_STEP11:
        raise ValueError(f'step 11 said {s11!r} of a changed table')
    if why == NO_LEVELS_ONE and named is None:
        return {'state': 'changed', 'step11': s11,
                'reason': 'no levels on one machine'}
    if why is None and named is not None:
        naming = json.loads(named[0])
        if named[1]:
            naming['items'] = [list(x) for x in named[1]]
        return {'state': 'changed', 'step11': s11, 'reason': 'items differ',
                'naming': naming}
    raise ValueError(f'a changed table with why {why!r}')


def table_head(data):
    """What table_change_lines prints after "its compiled sort table
    changed", from DATA (table_data) alone."""
    if data['reason'] == 'no levels on one machine':
        return f': {NO_LEVELS_ONE}'
    nm = data['naming']
    if nm['state'] == 'record':
        return NAMED_RECORD
    if nm['state'] == 'numbering':
        return NAMED_NUMBERING
    if nm['state'] == 'unread':
        return NAMED_UNREAD + '; '.join(nm['reasons'])
    if nm['state'] == 'levels':
        return (f'{NAMED_LEVELS}{nm["old"]} to {nm["new"]}), so its '
                'sequences are not compared one by one')
    c = nm['counts']
    parts = []
    if c['marked']:
        parts.append(f'it marks {c["marked"]:,} sequence(s) as changed')
    if c['new']:
        parts.append(f'{c["new"]:,} appear only in the new machine\'s table')
    if c['old']:
        parts.append(f'{c["old"]:,} only in the old machine\'s'
                     if c['new'] else
                     f'{c["old"]:,} appear only in the old machine\'s table')
    if c['flip']:
        parts.append(f'{c["flip"]:,} more compare differently against one '
                     'marked as changed')
    return ': ' + (', '.join(parts[:-1]) + ' and ' + parts[-1]
                   if len(parts) > 1 else parts[0])


def table_change_lines(data, encoding=None):
    """(lines, phrase, counted) a changed locale gets from its table, from
    DATA (table_data), each character shown where an output of ENCODING can
    print it (glyph): its first LIST_LIMIT items "among them", with how many
    more the data says. phrase is the line for the summary, with the names;
    counted the one for the characters file, whose rows hold the names."""
    said = TABLE_SAID[data['step11']]
    text = 'its compiled sort table changed' + table_head(data)
    counted = text + (f'; {said}' if said else '')
    naming = data.get('naming', {})
    if naming.get('state') == 'named':
        more = naming['more']
        # A name of several words keeps its words on one line; a run, or a
        # string of several characters, is written as the data name it.
        text += ('; among them: ' + ', '.join(
            named_whole(named_short(tok, encoding)
                        if re.fullmatch(r'U\+[0-9A-F]+', tok) else tok)
            for _, tok in naming['items'][:LIST_LIMIT])
                 + (f', and {more:,} more' if more else ''))
    text += f'; {said}' if said else ''
    # Printed four columns in, like the lines of the change under it.
    return ([line.replace('\0', ' ') for line in wrap_columns(
        text + '.', width=74, subsequent_indent='  ', break_on_hyphens=False,
        break_long_words=False)], text, counted.replace('\0', ' '))


# Why a changed table names nothing: both machines hold the same record
# (the same digest, or the same bytes once both are opened), or records
# that keep every order.
NAMED_RECORD = (' in bytes its record of the sequences does not keep, so '
                'none is named')
NAMED_NUMBERING = (' only in its numbering: every sequence keeps its order '
                   'against every other, so none is named')
# Why a changed table names nothing: a record could not be had, or the two
# do not have the same number of levels.
NAMED_UNREAD = '; its sequences cannot be named: '
NAMED_LEVELS = ': the number of levels changed ('

# How a sequence the table names came to be named, in the characters file.
NAMED_HOW = {'marked': 'marked by the table as changed',
             'old': 'only in the old machine\'s table',
             'new': 'only in the new machine\'s table',
             'flip': 'compares differently against one marked as changed'}


def table_marked(o, n):
    """(marked, only_old, only_new) of two parsed records with the same
    number of rules: the sequences whose rule vector, number of weights or
    place among the others changed at some level, and those in one record
    only. A place changed is a weight that does not keep its order against
    the others: per level, the new weight that each old one most often
    goes to, kept along the longest run that keeps their order (the
    study's cmpw.py, 16.41). Nothing marked: every sequence keeps its order
    against every other, and only the numbers differ."""
    om, nm = o['map'], n['map']
    common = sorted(set(om) & set(nm))
    marked = {s for s in common if om[s][0] != nm[s][0]}
    for lvl in range(o['nrules']):
        pairs = collections.defaultdict(collections.Counter)
        users = collections.defaultdict(list)
        for s in common:
            a, b = om[s][1][lvl], nm[s][1][lvl]
            if len(a) != len(b):
                marked.add(s)
                continue
            for x, y in zip(a, b):
                pairs[x][y] += 1
                users[(x, y)].append(s)
        olds = sorted(pairs)
        best = [pairs[x].most_common(1)[0][0] for x in olds]
        keep = increasing_run(best)
        for i, x in enumerate(olds):
            for y in pairs[x]:
                if i not in keep or y != best[i]:
                    marked.update(users[(x, y)])
    return (sorted(marked), sorted(set(om) - set(nm)),
            sorted(set(nm) - set(om)))


def increasing_run(seq):
    """The places of a longest strictly increasing run of SEQ."""
    tails, places, prev = [], [], [None] * len(seq)
    for i, x in enumerate(seq):
        j = bisect.bisect_left(tails, x)
        if j == len(tails):
            tails.append(x)
            places.append(i)
        else:
            tails[j] = x
            places[j] = i
        prev[i] = places[j - 1] if j else None
    out, i = set(), places[-1] if places else None
    while i is not None:
        out.add(i)
        i = prev[i]
    return out


def table_flips(o, n, marked):
    """The sequences in both records, not marked, whose order against some
    marked one is not the same on both machines: at the first level where
    either machine tells the two apart, a tie that becomes an order counts.
    A level is looked at only among the sequences that tie at every
    earlier level on both machines: elsewhere an earlier level decides."""
    om, nm = o['map'], n['map']
    mset = set(marked)
    flips = set()
    classes = [sorted(set(om) & set(nm))]
    for lvl in range(o['nrules']):
        nxt = []
        for cls in classes:
            ms = [s for s in cls if s in mset]
            if not ms:
                continue
            ko = {s: tuple(om[s][1][lvl]) for s in cls}
            kn = {s: tuple(nm[s][1][lvl]) for s in cls}
            rest = [s for s in cls if s not in mset and s not in flips]
            if rest:
                flips.update(flipped(ms, rest, dense_rank(ko),
                                     dense_rank(kn)))
            ties = {}
            for s in cls:
                ties.setdefault((ko[s], kn[s]), []).append(s)
            nxt += [g for g in ties.values() if len(g) > 1]
        classes = nxt
    return sorted(flips)


def dense_rank(keys):
    order = {k: i for i, k in enumerate(sorted(set(keys.values())))}
    return {s: order[k] for s, k in keys.items()}


def flipped(marked, rest, ro, rn):
    """The members of REST whose order against some of MARKED differs
    between the old ranks RO and the new RN."""
    mk = sorted((ro[s], rn[s]) for s in marked)
    mro = [a for a, _ in mk]
    k = len(mk)
    before = [-1] * (k + 1)          # the highest new rank over mk[:i]
    for i in range(k):
        before[i + 1] = max(before[i], mk[i][1])
    after = [float('inf')] * (k + 1)  # the lowest new rank over mk[i:]
    for i in range(k - 1, -1, -1):
        after[i] = min(after[i + 1], mk[i][1])
    out = []
    for t in rest:
        a, b = ro[t], rn[t]
        lo = bisect.bisect_left(mro, a)
        hi = bisect.bisect_right(mro, a)
        if before[lo] >= b or after[hi] <= b \
                or any(mk[i][1] != b for i in range(lo, hi)):
            out.append(t)
    return out


class TableNaming:
    """What the packed records of the two machines name inside a locale
    whose six items differ (table_naming). Each side's records are opened
    once, when a locale first needs them, keeping only those of the locales
    asked for; a side that cannot be opened gives its reason, and the locale
    names nothing but stays changed. What a locale gets depends only on its
    two entries and encodings, so locales that share them share it: one
    instance names with one machine's charmaps, CHARMAPS (the old
    machine's MachineCharmaps, or None for none)."""

    def __init__(self, old, new, names, charmaps=None):
        """NAMES: every locale that will be asked for."""
        self.charmaps = charmaps
        self.sides = (old, new)
        self.records = [None, None]
        self.parsed = {}
        self.named = {}
        self.seqs = {}      # (o, n, table_sequences) by naming()'s key
        self.relating = {}  # (side, table): TableRelations
        # The tables of NAMES that a record holds (a machine that compares
        # bytes has none to open).
        self.wanted = [{e['table'] for n in names
                        for e in [d['collate']['locales'].get(n)]
                        if e and e['state'] == 'file' and e['nrules']}
                       for d in self.sides]

    def check(self, side, name):
        """Why the control of NAME's own (table, encoding) on SIDE did not
        pass, or None."""
        d = self.sides[side]
        e = d['collate']['locales'][name]
        bad = collate_check_ok(d['collate']['checks'].get(
            f'{e["table"]} {d["locales"][name].get("codeset")}'))
        return bad and f'on the {("old", "new")[side]} machine, {bad}'

    def record(self, side, name):
        """The parsed record of NAME's table on SIDE (0, 1), after the
        control that checked it, or CollateUnread with why not."""
        d = self.sides[side]
        which = ('OLD', 'NEW')[side]
        part, e = d['collate'], d['collate']['locales'][name]
        bad = self.check(side, name)
        if bad:
            raise CollateUnread(bad)
        if self.records[side] is None:
            if part['tables'] is None:
                self.records[side] = (f'the {which} file holds no packed '
                                      f'tables ({part["tables_why"]})')
            else:
                try:
                    self.records[side] = ct_unpack_all(
                        base64.b64decode(part['tables'], validate=True),
                        self.wanted[side])
                except Exception as x:
                    self.records[side] = (f'the packed tables of the {which} '
                                          f'file cannot be opened ({x!r})')
        recs = self.records[side]
        if isinstance(recs, str):
            raise CollateUnread(recs)
        if e['table'] not in recs:
            raise CollateUnread(f'the {which} file holds no record of its '
                                'table')
        if (side, e['table']) not in self.parsed:
            try:
                self.parsed[side, e['table']] = ct_parse(recs[e['table']])
            except Exception as x:
                self.parsed[side, e['table']] = CollateUnread(
                    f'the record of its table in the {which} file cannot be '
                    f'read ({x!r})')
        p = self.parsed[side, e['table']]
        if isinstance(p, CollateUnread):
            raise p
        if p['nrules'] != e['nrules']:
            raise CollateUnread(
                f'the record stored for its table in the {which} file has '
                f'{p["nrules"]} level(s), its table {e["nrules"]}')
        return p

    def __call__(self, name):
        a, b = (d['collate']['locales'][name] for d in self.sides)
        codesets = tuple(d['locales'][name].get('codeset')
                         for d in self.sides)
        key = (a['table'], a['nrules'], b['table'], b['nrules'], codesets)
        if key not in self.named:
            self.named[key] = self.naming(name, a, b, codesets[0])
        return self.named[key]

    def naming(self, name, a, b, codeset):
        # The same digest is the same record (the reader's digest hashes the
        # tables the record is built from): no record needs opening for it,
        # only the controls.
        checks = [self.check(side, name) for side in (0, 1)]
        if a['table'] == b['table'] and not any(checks):
            return table_named({'state': 'record'})
        reasons, parsed = [], []
        for side in (0, 1):
            try:
                parsed.append(self.record(side, name))
            except CollateUnread as x:
                reasons.append(str(x))
        if reasons:
            return table_named({'state': 'unread', 'reasons': reasons})
        # The same record under two digests too: the digest hashes bytes
        # of the table the record does not keep.
        if self.records[0][a['table']] == self.records[1][b['table']]:
            return table_named({'state': 'record'})
        o, n = parsed
        if o['nrules'] != n['nrules']:
            return table_named({'state': 'levels', 'old': o['nrules'],
                                'new': n['nrules']})
        seqs = table_sequences(o, n)
        self.seqs[a['table'], a['nrules'], b['table'], b['nrules'],
                  (codeset,)] = (o, n, seqs)
        return table_naming(o, n, codeset, seqs,
                            charmap_table(self.charmaps, codeset))

    def tests(self, name):
        """[(a, b, old sign, new sign)] for the SQL
        files of --sql-to: the test pairs of the strings of several characters
        the table names as changed in NAME (table_contraction_tests), where
        its encoding is UTF-8. LookupError where __call__ named nothing for
        NAME's tables: a caller that asks there would read "no sequence" for
        "not looked"."""
        a, b = (d['collate']['locales'][name] for d in self.sides)
        codeset = self.sides[0]['locales'][name].get('codeset')
        got = self.seqs.get((a['table'], a['nrules'], b['table'],
                             b['nrules'], (codeset,)))
        if got is None:
            raise LookupError(f'no sequences named for {name!r}')
        return table_contraction_tests(*got) if codeset == 'UTF-8' else []

    def relations(self, side, name):
        """TableRelations of NAME's table on SIDE (0, 1): none to read on
        a machine that compares bytes (built in, or a table of no levels);
        else its record, after its control (record()), or CollateUnread."""
        e = self.sides[side]['collate']['locales'][name]
        if e['state'] == 'builtin' or not e['nrules']:
            return TableRelations(None)
        key = (side, e['table'])
        got = self.relating.get(key)
        if got is None:
            got = self.relating[key] = TableRelations(self.record(side, name))
        return got

    def changed_sequences(self, name):
        """The sequences NAME's tables name as changed (marked, or in one
        record only), or None where nothing named them."""
        a, b = (d['collate']['locales'][name] for d in self.sides)
        codeset = self.sides[0]['locales'][name].get('codeset')
        got = self.seqs.get((a.get('table'), a.get('nrules'), b.get('table'),
                             b.get('nrules'), (codeset,)))
        if got is None:
            return None
        marked, only_old, only_new, flips = got[2]
        return set(marked) | set(only_old) | set(only_new)


def table_sequences(o, n):
    """(marked, only_old, only_new, flips) of two parsed records of the same
    number of rules: the sequences each names as changed (table_marked,
    table_flips), four lists with no sequence in two of them."""
    marked, only_old, only_new = table_marked(o, n)
    flips = table_flips(o, n, marked) if marked else []
    return marked, only_old, only_new, flips


def table_naming(o, n, codeset, seqs=None, charmap=None):
    """table_named's value of two parsed records of the same number of
    rules: the counts, how many names the report leaves out, whether a
    name is bytes, and every name (kind, as the characters file names
    it). Characters of consecutive code points are
    one run, as step 11 writes them; a string of several characters is
    named by its code points, and one glibc reads as no character by its
    bytes (Names, with CHARMAP, the old machine's table for codeset), those
    of one length that follow one another as a range (byte_runs). seqs:
    table_sequences(o, n), when already worked out."""
    marked, only_old, only_new, flips = seqs or table_sequences(o, n)
    if not (marked or only_old or only_new):
        return table_named({'state': 'numbering'})
    names = Names([], codeset, charmap)
    items, others = [], False
    for kind, seqs in (('marked', marked), ('old', only_old),
                       ('new', only_new), ('flip', flips)):
        # By code points where glibc reads them (Names), then the others by
        # their bytes; a run is single characters only.
        read = []
        for s in seqs:
            c = names.code_point(s)
            read.append(((c,) if c is not None else sequence_points(s, names),
                         s))
        read.sort(key=lambda x: (x[0] is None, x[0] or (), len(x[1]), x[1]))
        singles = []

        def flush():
            for first, last in table_runs(singles, lambda a, b: b == a + 1):
                items.append((kind, run_named(f'U+{first:04X}',
                                              f'U+{last:04X}')))
            singles.clear()
        raw = []
        for cps, s in read:
            if cps is not None and len(cps) == 1:
                singles.append(cps[0])
                continue
            flush()
            if cps is None:
                raw.append(s)
                continue
            items.append((kind, ' '.join(f'U+{c:04X}' for c in cps)))
        flush()
        # Strings glibc reads as no character, by their bytes, in ranges.
        for text in byte_runs(raw):
            others = True
            items.append((kind, text))
    return table_named({'state': 'named',
                        'counts': {'marked': len(marked), 'old': len(only_old),
                                   'new': len(only_new), 'flip': len(flips)},
                        'more': max(len(items) - LIST_LIMIT, 0),
                        'others': others}, items)


class TableKeys:
    """Sort keys of UTF-8 strings under one machine's parsed record
    (ct_parse), built as glibc's strxfrm builds them from the stored rule
    vectors and weights (CollateTables.strxfrm over _CollateMany, as
    ct_seq_check does): the string cut into the longest sequences the
    record holds, as findidx reads them. A string the record cannot cut
    so, or that glibc would read in other pieces (_ct_segments_as), has
    no key: ValueError."""

    def __init__(self, parsed):
        self.m, self.nrules = parsed['map'], parsed['nrules']
        self.longest = max(map(len, self.m))
        self.keys = {}

    def key(self, t):
        if t not in self.keys:
            parts, i = [], 0
            while i < len(t):
                for k in range(min(self.longest, len(t) - i), 0, -1):
                    if t[i:i + k] in self.m:
                        parts.append(t[i:i + k])
                        i += k
                        break
                else:
                    raise ValueError(f'no sequence of the table at byte {i}')
            if not _ct_segments_as(self.m, parts):
                raise ValueError('glibc would read other pieces')
            many = _CollateMany(self.nrules, [self.m[x] for x in parts])
            starts, pos = {}, 0
            for i, part in enumerate(parts):
                starts[pos] = ((i << 24) | many.offs[i], pos + len(part))
                pos += len(part)
            self.keys[t] = CollateTables.strxfrm(many, t, starts.__getitem__)
        return self.keys[t]

    def sign(self, a, b):
        """-1, 0 or 1: how a sorts against b; ValueError where either has no
        key."""
        ka, kb = self.key(a), self.key(b)
        return (ka > kb) - (ka < kb)


# ------- step 11's pairs read from the two machines' sort tables (25.1)
#
# Where both machines' records of a changed locale's table can be read,
# each pair of neighbours (in either machine's order) is read in each
# record: the first level at which glibc's weights of the two strings
# differ, how they sort there, and whether one's weights there are the
# beginning of the other's. A pair whose reading differs between the
# machines is told apart differently; one whose reading is the same,
# where neither is the beginning of the other, glibc reads both strings
# alike on the two machines (table_read_alike), neither reaches a level
# the two records may read in different directions (table_turn_reaches),
# and table_pair_changes' guard (unsure) does not send it on, is
# unchanged, as is a tie on both; any other read the same is a change
# where a test text sorts it differently (table_witness's list, the
# exact decision's, or the search's, table_search_witness), unchanged
# where the exact decision proves it so (table_decided_witness,
# table_guarded_witness), and otherwise undecided, with the decision's
# reasons (REASON_WORDS). A pair read differently with no test text of
# table_witness's is tried with table_pair_text's; one with none is
# still told apart differently, named apart as having no test text.
# Where a locale's table was not compared
# or its record cannot be had, its locales use more than one table on a
# machine, a reading contradicts what the machine measured, or a string
# is not made of a record's sequences, the group's pairs are compared as
# before, by the measured test pairs, and the group's line says why;
# where the two machines may compare with different code, every group's
# are, and the run says why once (table_gate, table_pair_changes,
# TABLE_UNFIT).
#
# strcoll over a stored record: get_next_seq and do_compare are the
# pesos-completos study's port of strcoll_l.c:64-368@2.39 (checked against
# every stored answer of the three machines and 9.6 M strings judged on the
# nodes, 0 wrong). A sequence's place is handed as (element, offset), never
# packed into one number, so no record is too large for it.

_TR_MAXU = (1 << 64) - 1


class _TRSeq:
    __slots__ = ('len', 'val', 'idxmax', 'idxcnt', 'backw', 'backw_stop',
                 'us', 'rule', 'idx', 'save_idx', 'back_us', 'fi', 'n',
                 'W', 'R')

    def __init__(self, n, fi, W, R):
        self.fi, self.n, self.W, self.R = fi, n, W, R
        self.len = self.idxmax = self.rule = self.val = 0
        self.save_idx = self.back_us = None


def _tr_get_next_seq(seq, pass_, nrules):
    W, rulesets = seq.W, seq.R
    fi, n = seq.fi, seq.n
    val = seq.val = 0
    len_ = seq.len
    backw_stop, backw = seq.backw_stop, seq.backw
    idxcnt, idxmax, idx, us = seq.idxcnt, seq.idxmax, seq.idx, seq.us
    while len_ == 0:
        val += 1
        if backw_stop != _TR_MAXU:
            if backw == backw_stop:
                if idxcnt < idxmax:
                    idx = seq.save_idx
                    backw_stop = _TR_MAXU
                else:
                    idx = 0
                    break
            else:
                i = backw_stop
                us = seq.back_us
                while i < backw:
                    _rule, idx, us = fi(us)
                    i += 1
                backw -= 1
                us = seq.us
        else:
            backw_stop = idxmax
            prev_idx = idx
            while us < n:
                rule, idx_, us = fi(us)
                prev_idx = idx
                idx = idx_
                idxcnt = idxmax
                idxmax += 1
                if idxcnt == 0:
                    seq.rule = rule
                if (rulesets[rule * nrules + pass_] & 2) == 0:
                    break
                idxcnt += 1
            if backw_stop >= idxcnt:
                if idxcnt == idxmax or backw_stop > idxcnt:
                    break
                backw_stop = _TR_MAXU
            else:
                seq.back_us = seq.us
                seq.us = us
                backw = idxcnt
                if idxmax > idxcnt:
                    backw -= 1
                    seq.save_idx = idx
                    idx = prev_idx
                if backw > backw_stop:
                    backw -= 1
        len_ = W[idx]
        idx += 1
        for _ in range(pass_):
            idx += len_
            len_ = W[idx]
            idx += 1
    seq.val, seq.len = val, len_
    seq.backw_stop, seq.backw = backw_stop, backw
    seq.idxcnt, seq.idxmax, seq.us, seq.idx = idxcnt, idxmax, us, idx


def _tr_do_compare(q1, q2, position):
    W1, W2 = q1.W, q2.W
    l1, l2, i1, i2 = q1.len, q2.len, q1.idx, q2.idx
    result = 0
    if position and q1.val != q2.val:
        result = 1 if q1.val > q2.val else -1
    else:
        while True:
            if W1[i1] != W2[i2]:
                result = W1[i1] - W2[i2]
                break
            i1 += 1
            i2 += 1
            l1 -= 1
            l2 -= 1
            if not (l1 > 0 and l2 > 0):
                if position and l1 != l2:
                    result = l1 - l2
                break
    q1.len, q2.len, q1.idx, q2.idx = l1, l2, i1, i2
    return result


class TableUnread(ValueError):
    """A string a record cannot read: not made of its sequences."""

    def __init__(self, text):
        ValueError.__init__(self, text)
        self.text = text


class TableUnfit(Exception):
    """Why a group's pairs are not read from the sort tables: KEY, one of
    TABLE_UNFIT, and the values its words take (table_unfit_text)."""

    def __init__(self, key, *values):
        if key not in TABLE_UNFIT:
            raise LookupError(f'no words for a table unfit as {key!r}')
        Exception.__init__(self, key, *values)
        self.key, self.values = key, values


# Why a group's pairs are compared by the measured test pairs, not by the
# sort tables; 'code' holds for the whole run and is said once, as its `!!`
# (tables_not_used_said), never on a group.
TABLE_UNFIT = ('code', 'not compared', 'tables', 'order', 'tie',
               'unsegmented')
NOT_FROM_TABLES = ('pairs compared by the measured test pairs, not by the '
                   'sort tables')


class TableRelations:
    """How strings are told apart under one machine's parsed record (None:
    a machine that compares bytes, glibc's NRULES 0): relation(), the first
    level at which glibc's weights of two strings differ, the sign there
    and whether one's weights there are the beginning of the other's;
    strcoll() itself."""

    def __init__(self, parsed):
        self.nrules = parsed['nrules'] if parsed else 0
        self.map = parsed['map'] if parsed else {}
        self.longest = max(map(len, self.map)) if self.map else 1
        self.pos = [any(rv[p] & 4 for rv, _ in self.map.values())
                    for p in range(self.nrules)]
        # The levels at which some element reads backward or by position
        # (table_read_alike).
        self.read = [any(rv[p] & 6 for rv, _ in self.map.values())
                     for p in range(self.nrules)]
        self.cache = {}
        self.layouts = {}

    def segment(self, t):
        """The sequences glibc reads T as, longest first (findidx), or
        TableUnread."""
        parts, i, m = [], 0, self.map
        while i < len(t):
            for k in range(min(self.longest, len(t) - i), 0, -1):
                if t[i:i + k] in m:
                    parts.append(t[i:i + k])
                    i += k
                    break
            else:
                raise TableUnread(t)
        return parts

    def layout(self, t):
        got = self.layouts.get(t)
        if got is None:
            got = self.layouts[t] = self._layout(t)
        return got

    def _layout(self, t):
        parts = self.segment(t)
        many = _CollateMany(self.nrules, [self.map[x] for x in parts])
        starts, pos = {}, 0
        for i, part in enumerate(parts):
            starts[pos] = (i, many.offs[i], pos + len(part))
            pos += len(part)
        return many.W, many.rulesets, starts.__getitem__

    def streams(self, s):
        """Per level: ('T', bytes) without position, ('I', ((val, bytes),
        ...)) with it: glibc's weights as get_next_seq emits them."""
        nrules = self.nrules
        if not s:
            return tuple(('I', ()) if self.pos[p] else ('T', b'')
                         for p in range(nrules))
        W, R, f = self.layout(s)
        q = _TRSeq(len(s), f, W, R)
        out = []
        for p in range(nrules):
            q.idxcnt = q.idx = q.len = q.us = 0
            q.backw_stop = q.backw = _TR_MAXU
            items = []
            while True:
                _tr_get_next_seq(q, p, nrules)
                if q.len == 0:
                    break
                items.append((q.val, bytes(W[q.idx:q.idx + q.len])))
                q.idx += q.len
                q.len = 0
            if self.pos[p]:
                out.append(('I', tuple(items)))
            else:
                out.append(('T', b''.join(w for _, w in items)))
        return tuple(out)

    def data(self, s):
        """streams(s): from the element weights directly where no level can
        reorder them, else from the emitter."""
        got = self.cache.get(s)
        if got is not None:
            return got
        if self.nrules == 0:
            got = s
        else:
            els = [self.map[p] for p in self.segment(s)]
            slow = False
            if len(els) > 1:
                for p in range(self.nrules):
                    bws = [e for e in els if e[0][p] & 2]
                    if len(bws) > 1 and len({tuple(e[1][p]) for e in bws}) > 1:
                        slow = True
                        break
            if slow:
                got = self.streams(s)
            else:
                out = []
                for p in range(self.nrules):
                    if self.pos[p]:
                        items, val = [], 0
                        for rv, lv in els:
                            val += 1
                            if lv[p]:
                                items.append((val, b''.join(
                                    ct_utf8_encode(x) for x in lv[p])))
                                val = 0
                        out.append(('I', tuple(items)))
                    else:
                        out.append(('T', b''.join(ct_utf8_encode(x)
                                                  for rv, lv in els
                                                  for x in lv[p])))
                got = tuple(out)
        self.cache[s] = got
        return got

    def relation(self, a, b):
        """(level, sign, beginning): the first level (0-based) at which a
        and b differ, how a sorts against b there (-1, 1), and whether one's
        weights there are the beginning of the other's; (None, 0, False)
        where strcoll calls them equal. A machine that compares bytes
        answers at level 0."""
        da, db = self.data(a), self.data(b)
        if self.nrules == 0:
            if da == db:
                return (None, 0, False)
            return (0, (da > db) - (da < db),
                    da.startswith(db) or db.startswith(da))
        for p, (x, y) in enumerate(zip(da, db)):
            if x[1] != y[1]:
                return (p,) + _tr_cmp(x, y)
        return (None, 0, False)

    def strcoll(self, s1, s2, keep=True):
        nrules = self.nrules
        if nrules == 0:
            return (s1 > s2) - (s1 < s2)
        if not s1 or not s2:
            return (len(s1) > 0) - (len(s2) > 0)
        lay = self.layout if keep else self._layout
        W1, R1, f1 = lay(s1)
        W2, R2, f2 = lay(s2)
        q1, q2 = _TRSeq(len(s1), f1, W1, R1), _TRSeq(len(s2), f2, W2, R2)
        result = rule = 0
        for pass_ in range(nrules):
            for q in (q1, q2):
                q.idxcnt = q.idx = q.us = 0
                q.backw_stop = q.backw = _TR_MAXU
            position = R1[rule * nrules + pass_] & 4
            while True:
                _tr_get_next_seq(q1, pass_, nrules)
                _tr_get_next_seq(q2, pass_, nrules)
                if q1.len == 0 or q2.len == 0:
                    if q1.len == q2.len:
                        if pass_ == 0 and s1 == s2:
                            return result
                        break
                    return -1 if q1.len == 0 else 1
                result = _tr_do_compare(q1, q2, position)
                if result != 0:
                    return result
            rule = q1.rule
        return result

    def pg_sign(self, a, b, keep=True):
        """How PostgreSQL orders a against b: strcoll, ties by the bytes.
        KEEP False: the two texts' layouts are not kept (a search's)."""
        c = self.strcoll(a, b, keep)
        if c == 0:
            c = (a > b) - (a < b)
        return (c > 0) - (c < 0)


def _tr_cmp(x, y):
    """(sign, beginning) at one level where x and y differ."""
    if x[0] == 'T':
        a, b = x[1], y[1]
        return ((a > b) - (a < b), a.startswith(b) or b.startswith(a))
    i1, i2 = x[1], y[1]
    start = i1[:len(i2)] == i2 or i2[:len(i1)] == i1
    for (v1, w1), (v2, w2) in zip(i1, i2):
        if v1 != v2:
            return (1 if v1 > v2 else -1, start)
        if w1 != w2:
            return ((w1 > w2) - (w1 < w2), start)
    return (-1 if len(i1) < len(i2) else 1, start)


# The texts put after (or before) a pair to look for one that sorts
# differently on the two machines: a fixed list, then up to
# TABLE_CHANGED_SUFFIXES of the sequences the tables name as changed.
TABLE_SUFFIXES_UTF8 = ['a', 'b', 'm', 'z', 'A', 'Z', '0', '5', '-', ' ', '.',
                       '\u00e1', '\u00e0', '\u00e4', '\u00f1', '\u00e9',
                       '\u0301', '\u0e01', '\u0e40', '\u0e48', '\u0b15',
                       '\u0b3e', '\u4e00', '\u00df']
TABLE_SUFFIXES_ASCII = TABLE_SUFFIXES_UTF8[:11]
TABLE_WITNESS_TRIES = 160
TABLE_CHANGED_SUFFIXES = 24


def table_suffix_pairs(old_tr, new_tr, codeset, changed=None):
    """[(s, t, level, sign)]: the pairs of texts of the suffix list whose
    own relation is the same on both machines and not one the beginning of
    the other (a suffix that itself changes would make every pair look
    changed; 25.1 phase 0, witness2), equal ones first. A suffix a record
    cannot read is not one."""
    if codeset == 'UTF-8':
        sufs = [s.encode('utf-8') for s in TABLE_SUFFIXES_UTF8]
    else:
        sufs = []
        for s in TABLE_SUFFIXES_ASCII + TABLE_SUFFIXES_UTF8[11:]:
            try:
                b = s.encode(codeset)
            except (LookupError, UnicodeError):
                if s in TABLE_SUFFIXES_ASCII:
                    b = s.encode('ascii')
                else:
                    continue
            if b not in sufs:
                sufs.append(b)
    if changed:
        for x in sorted(changed, key=lambda b: (len(b), b))[
                :TABLE_CHANGED_SUFFIXES]:
            if x not in sufs and x in old_tr.map and x in new_tr.map:
                sufs.append(x)
    out = []
    for s in sufs:
        for t in sufs:
            try:
                ro, rn = old_tr.relation(s, t), new_tr.relation(s, t)
            except TableUnread:
                continue
            if ro == rn and not ro[2]:
                out.append((s, t, ro[0], ro[1]))
    out.sort(key=lambda st: st[0] != st[1])
    return out


def table_witness(old_tr, new_tr, x, y, suffix_pairs, ro=None, rn=None):
    """(a, b, old sign, new sign): two test texts whose PostgreSQL order
    differs between the machines, or None: x and y each with a text
    after or before them, or, for a pair read the same on both machines
    (no RO), x+y against y+x, tried first unless a machine reads them
    across the join (table_joined). Where neither relation has one the
    beginning of the other, only the suffix pairs that can decide are
    tried: told apart between the two
    levels (each machine's first differing level of x+s and y+t is the
    stronger of the pair's and the suffixes'), or, against a tie, at the
    pair's level or weaker."""
    if ro is not None and not ro[2] and not rn[2] and ro[0] is not None \
            and rn[0] is not None and ro[0] != rn[0]:
        lo, hi = sorted((ro[0], rn[0]))
        cands = [st for st in suffix_pairs if st[2] is not None
                 and lo <= st[2] < hi and st[3] == -ro[1]][:4]
    elif ro is not None and (ro[0] is None) != (rn[0] is None) and \
            not (rn if ro[0] is None else ro)[2]:
        r = rn if ro[0] is None else ro
        by = (x > y) - (x < y)
        cands = ([st for st in suffix_pairs if st[2] is None][:1]
                 if by == -r[1] else []) + [
            st for st in suffix_pairs if st[2] is not None
            and st[2] >= r[0] and st[3] == -r[1]][:4]
    else:
        cands = suffix_pairs[:TABLE_WITNESS_TRIES]
    if ro is None and not table_joined(old_tr, new_tr, x, y):
        # Each beside the other, either way round: where glibc reads a
        # level of the pair in another direction on one machine (th_TH
        # 9->10: two tone marks, backward at level 2 on RHEL 10 only).
        so = old_tr.pg_sign(x + y, y + x)
        sn = new_tr.pg_sign(x + y, y + x)
        if so != sn:
            return x + y, y + x, so, sn
    for s, t, _l, _s in cands:
        for a, b in ((x + s, y + t), (s + x, t + y)):
            try:
                so, sn = old_tr.pg_sign(a, b), new_tr.pg_sign(a, b)
            except TableUnread:
                # Read across the join as a sequence a record lacks: not a
                # test text, and the next one is tried.
                continue
            if so != sn:
                return a, b, so, sn
    return None


def table_joined(old_tr, new_tr, x, y):
    """Whether a machine reads x+y or y+x across the join of the two
    (a sequence that holds the end of one and the start of the other),
    or cannot read it: then x+y against y+x tests that sequence, not the
    pair. A machine that compares bytes reads no sequences."""
    for tr in (old_tr, new_tr):
        if tr.nrules == 0:
            continue
        for a, b in ((x, y), (y, x)):
            try:
                if tr.segment(a + b) != tr.segment(a) + tr.segment(b):
                    return True
            except TableUnread:
                return True
    return False


def table_read_alike(old_tr, new_tr, x, y, level):
    """Whether glibc reads X and Y alike on the two machines up to
    LEVEL (0-based), where both tell them apart the same way: for each
    string, the direction (rule bit 2, get_next_seq's backward runs) and
    the position (bit 4, do_compare) of each of its elements, as each
    machine's table segments it, at every level from the first to
    LEVEL. A string none of whose elements has either bit there, or on a
    machine that compares bytes, is read forward without position;
    otherwise both machines give its elements the same bits. Read
    otherwise, text beside the pair can sort it differently although
    each machine tells the two apart the same way (th_TH 9->10: the tone
    marks, backward at level 2 on RHEL 10 only). Nor where an element of
    either reads LEVEL backward on a machine: text after the pair can
    make glibc skip an element of that backward run (get_next_seq,
    strcoll_l.c:144-170) and a weaker level decide, whose reading this
    does not compare; table_pair_changes takes as unchanged there by
    itself only strings of unchanged sequences that its guard (unsure)
    does not send on. Nor does it compare text beside the pair read in
    another direction (table_turn_reaches). Both strings were read by
    relation() on both machines, so segment() reads them."""
    upto = range(level + 1)

    def bits(tr, t):
        if not any(tr.read[k] for k in upto if k < tr.nrules):
            return None
        got = tuple(tuple(tr.map[p][0][k] & 6 for k in upto)
                    for p in tr.segment(t))
        return got if any(map(any, got)) else None

    for tr in (old_tr, new_tr):
        if tr.nrules and tr.read[level] and any(
                tr.map[p][0][level] & 2 for t in (x, y)
                for p in tr.segment(t)):
            return False
    return all(bits(old_tr, t) == bits(new_tr, t) for t in (x, y))


def table_turned(old_tr, new_tr):
    """The levels (0-based) at which the two records may read some text
    in different directions, of those at which either reads an element
    backward (rule bit 2): a sequence held by both records whose bit 2
    there differs, or a sequence held by one record only, which the
    other machine reads as other sequences. No level where a machine
    compares bytes: it reads no levels, and table_read_alike takes no
    pair as alike where the other machine reads an element of either
    string backward at a level up to the one that tells them apart."""
    if old_tr.nrules == 0 or new_tr.nrules == 0:
        return frozenset()
    om, nm = old_tr.map, new_tr.map
    n = min(old_tr.nrules, new_tr.nrules)
    back = {p for p in range(n)
            if any(rv[p] & 2 for m in (om, nm) for rv, _ in m.values())}
    if not back:
        return frozenset()
    if om.keys() != nm.keys():
        return frozenset(back)
    got = set()
    for q, (o, _) in om.items():
        w = nm[q][0]
        got.update(p for p in back if (o[p] ^ w[p]) & 2)
        if got == back:
            break
    return frozenset(got)


def table_turn_reaches(old_tr, new_tr, x, y, level, turned):
    """Whether an element of X or Y, as either machine's record
    segments it, reads backward a level up to LEVEL (0-based) that
    TURNED (table_turned) holds. Text beside the pair that holds a
    sequence read in another direction there joins that backward run
    on one machine and not on the other (get_next_seq,
    strcoll_l.c:144-170), and can sort the pair differently although
    each machine tells the two apart the same way and reads them
    alike. A string a record cannot segment counts as reaching."""
    near = [p for p in turned if p <= level]
    if not near:
        return False
    for tr in (old_tr, new_tr):
        m = tr.map
        for t in (x, y):
            try:
                parts = (t,) if t in m else tr.segment(t)
            except TableUnread:
                return True
            if any(m[s][0][p] & 2 for s in parts for p in near):
                return True
    return False


# ---------------------------------------------------------------------------
# The exact decision (28.1) of a pair of neighbours whose relation is the
# same on both machines: is there a text p before and a text s after, the
# same on both sides, such that PostgreSQL (strcoll, ties by the bytes)
# orders p+x+s and p+y+s differently on the two machines?
#
# Basis, glibc string/strcoll_l.c@2.39 (the same at 2.28 and 2.34 but for
# comments and the type of nrules): STRCOLL (:257-368) compares level by
# level, each string's weights handed by get_next_seq and compared by
# do_compare as one stream across elements (:227-243), the string that runs
# out first the smaller (:340-357); NRULES 0 is strcmp (:269-270).
# get_next_seq (:64-204) hands the elements in text order but a maximal run
# read backward at the level (rule bit 2), handed in reverse; when a
# forward element follows the run, the element before the run's last is
# not handed (:144-170). findidx takes the longest key of the table at
# each place.
#
# Models (ExactDecision._decide_one):
# - Joins first. A key of either table that starts in the text before the
#   pair and ends inside it, or starts inside the pair and ends in the text
#   after it, gives a derived pair (B+x, B+y) or (x+u, y+u), decided the
#   same way (depth <= EXACT_MAX_DEPTH, at most EXACT_MAX_SUB pairs).
# - Every element of x and y read forward at every level up to the deciding
#   one L on both machines, and where a level k <= L holds backward
#   elements in either table, or k < L is read by position, x and y end
#   with the same number of elements weighing nothing at k (exact_c1):
#   neither the beginning of the other: unchanged; one the beginning of the
#   other: on each machine x+s against y+s is S against R+S at L, whose sign
#   is S against R repeated, and a breadth-first search over the texts
#   after the pair decides it: over every sequence of keys where every key
#   is read the same way at L on both machines (exact_elem_bfs), else unit
#   by unit (exact_automaton).
# - Neither the beginning of the other, not under exact_c1: the pairwise
#   rule (exact_pairwise).
# - A tie on both machines, under exact_c1: unchanged.
# - Anything else: not decided, with the reason.
# A witness is checked whole on both machines before it is used
# (ExactDecision.decide); a search that reaches EXACT_MAX_STATES, a text a
# table cannot read and a witness that does not hold are not decided.
#
# Units of a text: in a UTF-8 table whose multi-byte keys are all whole
# characters, a character or a lone byte (Python's decoding with
# surrogateescape, which is findidx's segmentation then); otherwise every
# byte. A machine that compares bytes is a one-level table of bytes.

EXACT_MAX_STATES = 10000
EXACT_MAX_DEPTH = 12
EXACT_MAX_SUB = 400
EXACT_TICK = 2000
# What table_decided_witness and table_guarded_witness return for a pair
# proven unchanged.
TABLE_UNCHANGED = 'unchanged'


class ExactCostly(Exception):
    """Raised, while the decision is cheap (ExactDecision.cheap), where it
    would read the whole alphabet of both tables, or read a UTF-8 table by
    bytes; table_decided_witness then tries what main tries first and
    decides only where that finds no witness."""


def exact_weights(lv):
    """b''.join(ct_utf8_encode(v) for v in lv), by Python's own UTF-8
    codec: the same bytes for every value 0..0x10FFFF (surrogates through
    'surrogatepass'); ct_utf8_encode for a list holding a larger value."""
    try:
        return ''.join(map(chr, lv)).encode('utf-8', 'surrogatepass')
    except (ValueError, OverflowError):
        return b''.join(ct_utf8_encode(v) for v in lv)


def exact_units(b, mode):
    if mode == 'byte':
        return [bytes([c]) for c in b]
    return [c.encode('utf-8', 'surrogateescape')
            for c in b.decode('utf-8', 'surrogateescape')]


def exact_whole_chars(tr):
    """Whether every multi-byte key of a UTF-8 table is whole characters."""
    for k in tr.map:
        if len(k) > 1:
            try:
                k.decode('utf-8')
            except UnicodeDecodeError:
                return False
    return True


def exact_final(j):
    return j if isinstance(j, str) else '-'


def exact_joinable_lone(t):
    """Whether t holds a lone byte that, with bytes beside the pair, can be
    part of a valid UTF-8 character: a lone continuation byte at its start,
    a lone lead byte (C2-F4) at its end."""
    us = exact_units(t, 'char')
    if not us:
        return False
    a, b = us[0], us[-1]
    return ((len(a) == 1 and 0x80 <= a[0] <= 0xBF)
            or (len(b) == 1 and 0x80 <= b[0] <= 0xF4))


class ExactPhases:
    """Moves on R of one machine: per weight a function phase -> phase or
    sign, as a tuple; composition; identity."""

    def __init__(self, R):
        self.R = R
        self.ID = tuple(range(len(R)))
        self.cache = {}
        self.r = len(R)
        self.T = None

    def move(self, w):
        got = self.cache.get(w)
        if got is None:
            # Where w falls against R repeated from each place j: a prefix
            # of it advances the place, else the first byte that differs
            # gives the sign.
            r = self.r
            if self.T is None or len(self.T[0]) < len(w):
                k = (len(w) // r) + 2
                rr = self.R * k
                self.T = [rr[j:j + len(w) + r] for j in range(r)]
            out = []
            for j in range(r):
                t = self.T[j]
                if t.startswith(w):
                    out.append((j + len(w)) % r)
                else:
                    out.append('-' if w < t else '+')
            got = self.cache[w] = tuple(out)
        return got

    @staticmethod
    def comp(f, g):
        """f after g: apply g first."""
        return tuple(f[x] if isinstance(x, int) else x for x in g)

    @staticmethod
    def apply(f, j):
        return f[j] if isinstance(j, int) else j


class ExactRun:
    """The state of one machine at level L while reading text after the
    pair: pending prefix, open backward run (G, a1, a2), place in R."""

    def __init__(self, m, L, ph):
        self.m, self.L, self.ph = m, L, ph

    def elements(self, st, els):
        return exact_run_sig(self, st, (
            (self.m.bit(e, self.L), self.ph.move(self.m.w(e, self.L)))
            for e in els))

    def unit(self, st, u):
        B, run, j = st
        els, B2 = self.m.feed(B, u)
        return self.elements((B2, run, j), els)

    def end(self, st):
        B, run, j = st
        st = self.elements((b'', run, j), self.m.flush(B))
        _, run, j = st
        if run is not None:
            g, a1, a2 = run
            if a1 is not None:
                g = ExactPhases.comp(g, a1)
            j = ExactPhases.apply(ExactPhases.comp(g, a2), j)
        return exact_final(j)


def exact_run_sig(run, st, sig):
    """ExactRun.elements for elements given as (bit, move)."""
    B, rs, j = st
    for bit, mv in sig:
        if bit & 2:
            if rs is None:
                rs = (run.ph.ID, None, mv)
            else:
                g, a1, a2 = rs
                if a1 is not None:
                    g = ExactPhases.comp(g, a1)
                rs = (g, a2, mv)
        else:
            if rs is not None:
                g, a1, a2 = rs
                # A forward element follows: a1 is skipped
                # (strcoll_l.c:144-170).
                j = ExactPhases.apply(ExactPhases.comp(g, a2), j)
                rs = None
            j = ExactPhases.apply(mv, j)
    return (B, rs, j)


class ExactMach:
    """One machine's table as the models read it."""

    def __init__(self, tr, mode):
        self.tr = tr
        self.mode = mode
        self.bytes_only = tr.nrules == 0
        if self.bytes_only:
            self.map = {bytes([b]): None for b in range(1, 256)}
            self.nrules = 1
        else:
            self.map = tr.map
            self.nrules = tr.nrules
        self.longest = max(map(len, self.map))
        self.prefixes = set()
        self.multi = []
        # A key of one byte, or in 'char' mode of one character, is one
        # unit; each proper prefix of the others as a slice of the key.
        for k in self.map:
            if len(k) == 1:
                continue
            if mode == 'char' and len(
                    k.decode('utf-8', 'surrogateescape')) == 1:
                continue
            us = exact_units(k, mode)
            if len(us) > 1:
                self.multi.append(us)
                pos = 0
                for u in us[:-1]:
                    pos += len(u)
                    self.prefixes.add(k[:pos])
        self._w = {}
        if self.bytes_only:
            self.posuni = [True]
            self.poslevels = set()
            self.backlevels = set()
        else:
            rvs = {rv for rv, _ in self.map.values()}
            self.posuni = [len({rv[p] & 4 for rv in rvs}) == 1
                           for p in range(self.nrules)]
            self.poslevels = {p for p in range(self.nrules)
                              if any(rv[p] & 4 for rv in rvs)}
            self.backlevels = {p for p in range(self.nrules)
                               if any(rv[p] & 2 for rv in rvs)}

    def bit(self, k, L):
        if self.bytes_only:
            return 0
        return self.map[k][0][L] & 6

    def w(self, k, L):
        got = self._w.get((k, L))
        if got is None:
            got = self.w_raw(k, L)
            self._w[(k, L)] = got
        return got

    def w_raw(self, k, L):
        if self.bytes_only:
            return k
        return exact_weights(self.map[k][1][L])

    def feed(self, B, u):
        """(elements, new pending) after unit U with pending B: findidx's
        longest match, waiting while what is read may still grow into a
        key."""
        s = B + u
        out = []
        while s:
            if s in self.prefixes:
                return out, s
            for k in range(min(len(s), self.longest), 0, -1):
                if s[:k] in self.map:
                    break
            else:
                raise TableUnread(s)
            out.append(s[:k])
            s = s[k:]
        return out, b''

    def flush(self, B):
        out = []
        s = B
        while s:
            for k in range(min(len(s), self.longest), 0, -1):
                if s[:k] in self.map:
                    break
            else:
                raise TableUnread(s)
            out.append(s[:k])
            s = s[k:]
        return out

    def segment(self, t):
        if self.bytes_only:
            return [bytes([b]) for b in t]
        return self.tr.segment(t)


class ExactGroup:
    """Both machines' tables read in one mode, with what the models keep
    per group; the alphabet only when a model asks for it, and never while
    the decision is cheap (ExactCostly)."""

    def __init__(self, dec, o_tr, n_tr, codeset, force=None):
        self.dec = dec
        if force:
            self.mode = force
        elif codeset == 'UTF-8' and all(tr.nrules == 0 or exact_whole_chars(tr)
                                        for tr in (o_tr, n_tr)):
            self.mode = 'char'
        else:
            self.mode = 'byte'
        self.o, self.n = ExactMach(o_tr, self.mode), ExactMach(n_tr, self.mode)
        self.codeset = codeset
        self.posuni = [self.o.posuni, self.n.posuni]
        cont, starters = set(), set()
        self.cont_next = {}
        for m in (self.o, self.n):
            for ks in m.multi:
                cont.update(ks)
                starters.add(ks[0])
                for i in range(1, len(ks)):
                    self.cont_next.setdefault(b''.join(ks[:i]),
                                              set()).add(ks[i])
        self.cont = cont
        self._starters_set = starters
        self.starters = sorted(starters)
        # Units after the first place of some multi-unit key: only such a
        # unit, first in x or y, can be read with text before.
        self.later_any = set()
        for nxt in self.cont_next.values():
            self.later_any |= nxt
        self.poslevels = [self.o.poslevels, self.n.poslevels]
        self.backlevels = [self.o.backlevels, self.n.backlevels]
        self._wpairs = {}
        self._rawsig = {}
        self._elemidx = {}
        self._units = None
        self._emis = None
        self._elem_ok = {}
        # The units a table cannot read alone (emis): texts holding them
        # are not read by the automaton, which then decides nothing.
        self.unread = []

    @property
    def units(self):
        """Every unit: single-unit keys, units of contractions, every
        single byte."""
        if self._units is None:
            if self.dec.cheap:
                raise ExactCostly('alphabet')
            us = set(bytes([b]) for b in range(1, 256))
            multi = set()
            for m in (self.o, self.n):
                for ks in m.multi:
                    multi.add(b''.join(ks))
            for m in (self.o, self.n):
                for k in m.map:
                    if k not in multi:
                        us.add(k)
            us |= self.cont
            self._units = sorted(us, key=lambda b: (len(b), b))
        return self._units

    @property
    def emis(self):
        """Each plain unit's elements on each machine, read alone."""
        if self._emis is None:
            if self.dec.cheap:
                raise ExactCostly('alphabet')
            emis, unread = {}, []
            for u in self.units:
                if u in self._starters_set:
                    continue
                try:
                    eo = _exact_els(self.o, u)
                    en = _exact_els(self.n, u)
                except TableUnread:
                    unread.append(u)
                    continue
                emis[u] = (tuple(eo), tuple(en))
            self._emis, self.unread = emis, unread
        return self._emis

    def wpairs(self, L):
        """{(weight old, weight new): a key} at L, every key."""
        got = self._wpairs.get(L)
        if got is None:
            got = {}
            ow, nw = self.o.w_raw, self.n.w_raw
            for k in self.o.map:
                got.setdefault((ow(k, L), nw(k, L)), k)
            self._wpairs[L] = got
        return got

    def rawsig(self, L):
        """{((bit, weight) per element old, ... new): units} at L."""
        got = self._rawsig.get(L)
        if got is None:
            got = {}
            for u, (eo, en) in self.emis.items():
                key = (tuple((self.o.bit(e, L), self.o.w(e, L)) for e in eo),
                       tuple((self.n.bit(e, L), self.n.w(e, L)) for e in en))
                got.setdefault(key, []).append(u)
            self._rawsig[L] = got
        return got

    def elem_ok(self, L):
        """The same keys on both machines and every key read in the same
        direction at L and weighing something there on both or on neither:
        any text is then the same elements on both, handed at L in the same
        order (get_next_seq's path at L depends on each element's bit 2 and
        on whether it weighs there: strcoll_l.c:79-116, :159-160, :202)."""
        got = self._elem_ok.get(L)
        if got is None:
            o, n = self.o, self.n
            if o.bytes_only or n.bytes_only:
                got = (o.bytes_only == n.bytes_only
                       and o.map.keys() == n.map.keys()
                       and all(o.bit(k, L) & 2 == n.bit(k, L) & 2
                               and bool(o.w(k, L)) == bool(n.w(k, L))
                               for k in o.map))
            else:
                nm = n.map
                got = o.map.keys() == nm.keys()
                if got:
                    for k, (rv, lv) in o.map.items():
                        rn, ln = nm[k]
                        if ((rv[L] & 2) != (rn[L] & 2)
                                or bool(lv[L]) != bool(ln[L])):
                            got = False
                            break
            self._elem_ok[L] = got
        return got


def _exact_els(m, u):
    els, B = m.feed(b'', u)
    return els + m.flush(B)


def exact_c1(g, x, y, L, tie=False):
    """The failures of, as Reasons: every element of x and y read forward
    at every level up to L on both machines ('backward', in a TIE
    'backward tie'); and where a level k <= L holds backward elements in
    either table (a run in the text after is re-read from where
    get_next_seq's call began, before the pair's last weightless
    elements), or k < L is read by position, x and y end with the same
    number of elements weighing nothing at k ('ends')."""
    why = []
    for name, m in (('old', g.o), ('new', g.n)):
        if m.bytes_only:
            continue
        top = min(L, m.nrules - 1)
        for t in (x, y):
            if any(m.bit(e, k) & 2 for e in m.segment(t)
                   for k in range(top + 1)):
                why.append(Reason(name, 'backward tie' if tie else 'backward',
                                  False))
                break
    levels = set()
    for i in (0, 1):
        levels |= {k for k in g.backlevels[i] if k <= L}
        levels |= {k for k in g.poslevels[i] if k < L or (tie and k <= L)}
    for name, m in (('old', g.o), ('new', g.n)):
        if m.bytes_only:
            continue
        for k in sorted(levels):
            if k >= m.nrules:
                continue
            if _exact_tail_zero(m, x, k) != _exact_tail_zero(m, y, k):
                why.append(Reason(name, 'ends', False))
    return why


def _exact_tail_zero(m, t, k):
    n = 0
    for e in reversed(m.segment(t)):
        if m.w(e, k):
            return ('weighs', n)
        n += 1
    return ('nothing', n)


def exact_pos_guard(g, L, tie=False):
    """As Reasons, the machines on which the position bit differs between
    rules at a level up to L ('position mixed', in a TIE 'position mixed
    tie')."""
    why = []
    for name, uni in (('old', g.posuni[0]), ('new', g.posuni[1])):
        if not all(uni[:L + 1]):
            why.append(Reason(name, 'position mixed tie' if tie
                              else 'position mixed', False))
    return why


def exact_pairwise(g, x, y, L):
    """The failures of, as Reasons ('pieces', one per machine): on each
    machine the same number of elements, each pair with the same
    direction and position bits at every level up to L and the same
    weights before L, read forward at L."""
    why = []
    for name, m in (('old', g.o), ('new', g.n)):
        if m.bytes_only:
            continue
        sx, sy = m.segment(x), m.segment(y)
        if len(sx) != len(sy):
            why.append(Reason(name, 'pieces', False))
            continue
        for ex, ey in zip(sx, sy):
            (bx, wx), (by, wy) = m.map[ex], m.map[ey]
            if ((bx[L] & 6) != (by[L] & 6) or (bx[L] & 2) or (by[L] & 2)
                    or any((bx[k] & 6) != (by[k] & 6) or wx[k] != wy[k]
                           for k in range(L))):
                why.append(Reason(name, 'pieces', False))
                break
    return why


def exact_spans(m, a, b):
    """Whether glibc can read a then b with an element holding bytes of
    both: an element read so far crosses the boundary, or what is still
    pending (a proper prefix of some key) began before it (findidx's
    longest match over the whole text)."""
    st, els = b'', []
    for u in exact_units(a + b, m.mode):
        e, st = m.feed(st, u)
        els += e
    pos = 0
    for e in els:
        if pos < len(a) < pos + len(e):
            return True
        pos += len(e)
    if st and pos < len(a):
        return True
    for e in m.flush(st):
        if pos < len(a) < pos + len(e):
            return True
        pos += len(e)
    return False


def exact_heads(g, x, y):
    """Pending prefixes B (proper prefixes of a key) that some machine
    reads together with the start of x or y; one a table cannot read so is
    kept too."""
    out = set()
    firsts = set()
    for t in (x, y):
        us = exact_units(t, g.mode)
        if us:
            firsts.add(us[0])
    # Text before joins the pair only through a key that continues past a
    # pending prefix with the pair's first unit.
    if not firsts & g.later_any:
        return out
    for m in (g.o, g.n):
        if m.bytes_only:
            continue
        for B in m.prefixes:
            for t in (x, y):
                try:
                    if exact_spans(m, B, t):
                        out.add(B)
                        break
                except TableUnread:
                    out.add(B)
                    break
    return out


def exact_tails(g, x, y):
    """Units u that some machine reads together with the end of x or y;
    one a table cannot read so is kept too."""
    out = set()
    for m in (g.o, g.n):
        if m.bytes_only:
            continue
        for t in (x, y):
            st = b''
            for u in exact_units(t, g.mode):
                _, st = m.feed(st, u)
            if not st:
                continue
            # Only a unit of some multi-unit key can be read with what
            # precedes it.
            for u in g.cont:
                try:
                    if exact_spans(m, t, u):
                        out.add(u)
                except TableUnread:
                    out.add(u)
    return out


def _exact_brel(a, b):
    if a == b:
        return (None, 0, False)
    return (0, (a > b) - (a < b), a.startswith(b) or b.startswith(a))


def _exact_stream(m, t, L):
    if m.bytes_only:
        return t
    d = m.tr.data(t)[L]
    return d[1] if d[0] == 'T' else None


def exact_remainders(g, x, y, ro, L):
    o, n = g.o, g.n
    sxo, syo, sxn, syn = (_exact_stream(o, x, L), _exact_stream(o, y, L),
                          _exact_stream(n, x, L), _exact_stream(n, y, L))
    if None in (sxo, syo, sxn, syn):
        return None
    if ro[1] < 0:
        return syo[len(sxo):], syn[len(sxn):]
    return sxo[len(syo):], sxn[len(syn):]


class ExactElemIndex:
    """Every key's weights at L as a point (rank of its old weight, rank of
    its new weight) among the sorted distinct weights, with a merge-sort
    tree for counting points in a rectangle. A key's move from place j on
    R depends only on where its weight falls against R repeated from j: a
    prefix of it advances the place; below it gives '-', above it '+'. So
    the moves a state can take are found by counting points in a few
    rectangles, not by visiting every key."""

    def __init__(self, g, L):
        wp = g.wpairs(L)
        self.WO = sorted({wo for wo, _ in wp})
        self.WN = sorted({wn for _, wn in wp})
        self.ro = {w: i for i, w in enumerate(self.WO)}
        self.rn = {w: i for i, w in enumerate(self.WN)}
        self.maxo = max(map(len, self.WO)) if self.WO else 0
        self.maxn = max(map(len, self.WN)) if self.WN else 0
        pts = sorted((self.ro[wo], self.rn[wn], k)
                     for (wo, wn), k in wp.items())
        self.pset = {(a, b): k for a, b, k in pts}
        self.by_o, self.by_n = {}, {}
        for a, b, k in pts:
            self.by_o.setdefault(a, []).append((b, k))
            self.by_n.setdefault(b, []).append((a, k))
        self.A = [a for a, _, _ in pts]
        n = len(pts)
        # The bottom-up tree over exactly n leaves, built with the cyclic
        # garbage collector paused: it allocates one list per node, and each
        # collection it triggers walks step 11's whole heap.
        size = max(n, 1)
        self.size = size
        enabled = gc.isenabled()
        gc.disable()
        try:
            tree = [None] * (2 * size)
            for i, (_, b, _) in enumerate(pts):
                tree[size + i] = [b]
            if n == 0:
                tree[1] = []
            for i in range(size - 1, 0, -1):
                tree[i] = sorted(tree[2 * i] + tree[2 * i + 1])
            tree[0] = []
        finally:
            if enabled:
                gc.enable()
        self.tree = tree

    def count(self, a0, a1, b0, b1):
        """Points with a0 <= a < a1 and b0 <= b < b1."""
        if a0 >= a1 or b0 >= b1:
            return 0
        lo_ = bisect.bisect_left(self.A, a0) + self.size
        hi_ = bisect.bisect_left(self.A, a1) + self.size
        c = 0
        while lo_ < hi_:
            if lo_ & 1:
                t = self.tree[lo_]
                c += bisect.bisect_left(t, b1) - bisect.bisect_left(t, b0)
                lo_ += 1
            if hi_ & 1:
                hi_ -= 1
                t = self.tree[hi_]
                c += bisect.bisect_left(t, b1) - bisect.bisect_left(t, b0)
            lo_ //= 2
            hi_ //= 2
        return c

    @staticmethod
    def cats(W, rank, maxlen, R, j, total):
        """[(kind, value, left out, outcome)]: kind 'range' with (lo, hi)
        and the prefix ranks inside it to leave out, or 'rank' for one
        prefix."""
        if not isinstance(j, int):
            return [('range', (0, total), frozenset(), j)]
        r = len(R)
        T = (R * (maxlen // r + 2))[j:j + maxlen + 1]
        cut = bisect.bisect_left(W, T)
        pre = {}
        for m in range(0, maxlen + 1):
            got = rank.get(T[:m])
            if got is not None:
                pre[got] = (j + m) % r
        out = [('rank', p, frozenset(), ph) for p, ph in pre.items()]
        out.append(('range', (0, cut),
                    frozenset(p for p in pre if p < cut), '-'))
        out.append(('range', (cut, total),
                    frozenset(p for p in pre if p >= cut), '+'))
        return out

    def moves(self, Ro, Rn, jo, jn):
        """{(next old place or sign, next new): a key or None}."""
        co = self.cats(self.WO, self.ro, self.maxo, Ro, jo, len(self.WO))
        cn = self.cats(self.WN, self.rn, self.maxn, Rn, jn, len(self.WN))
        out = {}
        for ko, vo, xo, oo in co:
            for kn, vn, xn, on in cn:
                nxt = (oo, on)
                if nxt in out:
                    continue
                k = self._exists(ko, vo, xo, kn, vn, xn)
                if k is not False:
                    out[nxt] = k
        return out

    def _exists(self, ko, vo, xo, kn, vn, xn):
        """A key in the cell (False: none; None: some, not named)."""
        if ko == 'rank' and kn == 'rank':
            return self.pset.get((vo, vn), False)
        if ko == 'rank':
            lo_, hi_ = vn
            for b, k in self.by_o.get(vo, ()):
                if lo_ <= b < hi_ and b not in xn:
                    return k
            return False
        if kn == 'rank':
            lo_, hi_ = vo
            for a, k in self.by_n.get(vn, ()):
                if lo_ <= a < hi_ and a not in xo:
                    return k
            return False
        (a0, a1), (b0, b1) = vo, vn
        c = self.count(a0, a1, b0, b1)
        for p in xo:
            c -= sum(1 for b, _ in self.by_o.get(p, ()) if b0 <= b < b1)
        for q in xn:
            c -= sum(1 for a, _ in self.by_n.get(q, ()) if a0 <= a < a1)
        for p in xo:
            for q in xn:
                if (p, q) in self.pset:
                    c += 1
        return None if c > 0 else False


def exact_elem_bfs(g, Ro, Rn, L):
    """('proven' | 'witness' | 'too many states', states, keys of the
    witness): breadth-first over every sequence of keys after the pair,
    in any order, the moves of each state counted in ExactElemIndex."""
    idx = g._elemidx.get(L)
    if idx is None:
        idx = g._elemidx[L] = ExactElemIndex(g, L)
    start = (0, 0)
    parent = {start: None}
    q = collections.deque([start])
    while q:
        if len(parent) > EXACT_MAX_STATES:
            return 'too many states', len(parent), None
        st = q.popleft()
        jo, jn = st
        if exact_final(jo) != exact_final(jn):
            path = []
            cur = st
            while parent[cur] is not None:
                prev, k = parent[cur]
                if k is None:
                    k = _exact_key_for(g, L, Ro, Rn, prev, cur)
                path.append(k)
                cur = prev
            return 'witness', len(parent), list(reversed(path))
        if not isinstance(jo, int) and not isinstance(jn, int):
            continue
        for nst, k in idx.moves(Ro, Rn, jo, jn).items():
            if nst not in parent:
                parent[nst] = (st, k)
                q.append(nst)
    return 'proven', len(parent), None


def _exact_key_for(g, L, Ro, Rn, prev, cur):
    pho, phn = ExactPhases(Ro), ExactPhases(Rn)
    for (wo, wn), k in g.wpairs(L).items():
        if (ExactPhases.apply(pho.move(wo), prev[0]),
                ExactPhases.apply(phn.move(wn), prev[1])) == cur:
            return k
    raise AssertionError('no key for a move the index counted')


def exact_automaton(dec, g, x, y, Ro, Rn, L, first_excl):
    """Under exact_c1 and where L has no backward element in either table:
    breadth-first over texts after the pair, unit by unit, both machines:
    findidx's pending prefix and the place in R. Plain units merged by what
    they do read alone (elements' bit and move on R on each machine); a
    unit that begins a multi-unit key, or (while text is pending) that
    appears after the first place of some key, on its own. ('proven' |
    'witness' | 'too many states' | 'unsure', states, detail): 'unsure'
    where a text the search reaches cannot be read by a table, or a
    witness of the automaton does not hold as text."""
    o, n = g.o, g.n
    pho, phn = ExactPhases(Ro), ExactPhases(Rn)
    ro_, rn_ = ExactRun(o, L, pho), ExactRun(n, L, phn)
    plain = {}
    for (ro_raw, rn_raw), us in g.rawsig(L).items():
        sig = (tuple((b, pho.move(w)) for b, w in ro_raw),
               tuple((b, phn.move(w)) for b, w in rn_raw))
        plain.setdefault(sig, []).extend(us)
    if g.unread:
        return 'unsure', 0, {'unread units': len(g.unread)}
    start = ((b'', None, 0), (b'', None, 0))
    parent = {start: None}
    q = collections.deque([start])
    spurious = unread = 0
    while q:
        if len(parent) > EXACT_MAX_STATES:
            return 'too many states', len(parent), None
        st = q.popleft()
        so, sn = st
        first = parent[st] is None
        if not first:
            try:
                fo, fn = ro_.end(so), rn_.end(sn)
            except TableUnread:
                fo = fn = None
                unread += 1
            if fo is not None and fo != fn:
                path, cur = [], st
                while parent[cur] is not None:
                    cur, u = parent[cur]
                    path.append(u)
                s = b''.join(reversed(path))
                got = dec.pg2(o, n, x + s, y + s)
                if got and got[0] != got[1]:
                    return 'witness', len(parent), (b'', s, got)
                spurious += 1
        if (not isinstance(so[2], int) and not isinstance(sn[2], int)
                and so[1] is None and sn[1] is None):
            continue
        moves = []
        indiv = set(g.starters)
        indiv |= g.cont_next.get(so[0], set()) | g.cont_next.get(sn[0], set())
        if so[0] or sn[0]:
            # A unit may complete a key that begins inside what is pending,
            # not at its start (U+0F71 U+0F72 after U+0FB2 U+0F71).
            indiv |= g.later_any
        for u in sorted(indiv):
            if first and u in first_excl:
                continue
            try:
                moves.append((u, ro_.unit(so, u), rn_.unit(sn, u)))
            except TableUnread:
                unread += 1
        for (sigo, sign), members in plain.items():
            u = next((v for v in members if v not in indiv
                      and not (first and v in first_excl)), None)
            if u is None:
                continue
            try:
                a = exact_run_sig(ro_, ro_.elements((b'', so[1], so[2]),
                                                    o.flush(so[0])), sigo)
                b = exact_run_sig(rn_, rn_.elements((b'', sn[1], sn[2]),
                                                    n.flush(sn[0])), sign)
            except TableUnread:
                unread += 1
                continue
            moves.append((u, a, b))
        for u, a, b in moves:
            nst = (a, b)
            if nst not in parent:
                parent[nst] = (st, u)
                q.append(nst)
    if spurious or unread:
        return 'unsure', len(parent), {'spurious': spurious,
                                       'unread': unread}
    return 'proven', len(parent), 0


def exact_realise(dec, g, x, y, keys):
    for cand in (b''.join(keys), b''.join(reversed(keys))):
        got = dec.pg2(g.o, g.n, x + cand, y + cand)
        if got and got[0] != got[1]:
            return cand, got
    return None


class ExactDecision:
    """The decision for one group's pair of tables (one call of
    table_pair_changes): the groups of the two tables in each mode, built
    when first needed; the pairs derived from joins, kept per top-level
    pair; the count of readings after which the tables' caches are
    emptied (every EXACT_TICK); and the search's alphabet, built when
    first needed (table_search_alphabet), with CHANGED the sequences the
    tables mark as changed."""

    def __init__(self, old_tr, new_tr, codeset, changed=None):
        self.old_tr, self.new_tr, self.codeset = old_tr, new_tr, codeset
        self.changed = changed
        self.cheap = False
        self.mode = None
        self.g = self.gb = None
        self.memo = {}
        self.calls = 0
        self.search_units = self.search_stored = None

    def tick(self):
        self.calls += 1
        if self.calls % EXACT_TICK == 0:
            for tr in (self.old_tr, self.new_tr):
                tr.cache.clear()
                tr.layouts.clear()

    def pg2(self, o, n, a, b):
        """PostgreSQL's sign of a against b on both machines, None where a
        table cannot read a text."""
        try:
            return o.tr.pg_sign(a, b), n.tr.pg_sign(a, b)
        except TableUnread:
            return None
        finally:
            self.tick()

    def relation2(self, g, a, b):
        try:
            ro = (g.o.tr.relation(a, b) if not g.o.bytes_only
                  else _exact_brel(a, b))
            rn = (g.n.tr.relation(a, b) if not g.n.bytes_only
                  else _exact_brel(a, b))
        except TableUnread:
            return None
        finally:
            self.tick()
        return ro, rn

    def group(self, x, y):
        """The group the pair is read in: by bytes where the UTF-8 tables
        are read by characters and the pair holds a lone byte that text
        beside it can join; ExactCostly where that, or a UTF-8 table read
        by bytes, is needed while cheap."""
        utf8 = self.codeset == 'UTF-8'
        if self.mode is None:
            self.mode = ('char' if utf8 and all(
                tr.nrules == 0 or exact_whole_chars(tr)
                for tr in (self.old_tr, self.new_tr)) else 'byte')
        byte = self.mode == 'char' and (exact_joinable_lone(x)
                                        or exact_joinable_lone(y))
        if utf8 and (byte or self.mode == 'byte') and self.cheap:
            raise ExactCostly('a UTF-8 table read by bytes')
        if byte:
            if self.gb is None:
                self.gb = ExactGroup(self, self.old_tr, self.new_tr,
                                     self.codeset, force='byte')
            return self.gb
        if self.g is None:
            self.g = ExactGroup(self, self.old_tr, self.new_tr, self.codeset)
        return self.g

    def decide(self, x, y, cheap):
        """('unchanged' | 'changed' | 'undecided', detail) of the pair
        (x, y); ExactCostly while CHEAP where the decision would read the
        whole alphabet, or read a UTF-8 table by bytes. A 'changed' holds a
        witness p+x+s against p+y+s checked whole on both machines; one
        that does not hold, or that a table cannot read, is 'undecided'.
        An 'undecided' holds its 'reasons', a non-empty list of Reasons."""
        self.cheap = cheap
        try:
            g = self.group(x, y)
            self.memo.clear()
            try:
                v, d = self._decide(g, x, y, 0, False)
            except TableUnread:
                return 'undecided', {'reasons': [
                    Reason('none', 'unread', False)]}
        finally:
            self.cheap = False
        if v == 'changed':
            p, s = bytes.fromhex(d.get('p', '')), bytes.fromhex(d.get('s', ''))
            a, b = p + x + s, p + y + s
            try:
                so, sn = self.old_tr.pg_sign(a, b), self.new_tr.pg_sign(a, b)
            except TableUnread:
                return 'undecided', {'reasons': [
                    Reason('none', 'unread', False)]}
            if so == sn:
                return 'undecided', {'reasons': [
                    Reason('none', 'witness', False)]}
        elif v == 'undecided' and not d.get('reasons'):
            raise LookupError('a pair not decided with no reason')
        return v, d

    def _decide(self, g, x, y, depth, head_fixed):
        key = (x, y, head_fixed)
        if key in self.memo:
            return self.memo[key]
        if len(self.memo) > EXACT_MAX_SUB:
            # More than EXACT_MAX_SUB pairs derived from joins.
            return 'undecided', {'reasons': [Reason('none', 'limit', False)]}
        # Where a join leads back to this pair while it is decided.
        self.memo[key] = ('undecided', {'reasons': [
            Reason('none', 'cycle', False)]})
        self.memo[key] = got = self._decide_one(g, x, y, depth, head_fixed)
        return got

    @staticmethod
    def _joined(d):
        """The reasons of a pair a join leaves undecided because a pair
        derived from it (D, its detail) is: 'joins', and the derived
        pair's own, each as a reason beside the pair."""
        inner = d.get('reasons')
        if not inner:
            raise LookupError('a derived pair not decided with no reason')
        return [Reason('none', 'joins', False)] + [
            r._replace(beside=True) for r in inner]

    def _decide_one(self, g, x, y, depth, head_fixed):
        if depth > EXACT_MAX_DEPTH:
            # Joins deeper than EXACT_MAX_DEPTH.
            return 'undecided', {'reasons': [Reason('none', 'limit', False)]}
        rr = self.relation2(g, x, y)
        if rr is None:
            return 'undecided', {'reasons': [Reason('none', 'unread', False)]}
        ro, rn = rr
        got = self.pg2(g.o, g.n, x, y)
        if got and got[0] != got[1]:
            return 'changed', {'p': '', 's': '', 'port': list(got),
                               'model': 'derived pair alone'}
        if ro != rn:
            return 'undecided', {'reasons': [
                Reason('none', 'derived', False)], 'ro': ro, 'rn': rn}
        L = ro[0]
        nsub = 0
        if not head_fixed:
            for B in sorted(exact_heads(g, x, y)):
                # B is pending on the machine whose key joins it to the
                # pair; what precedes B may still join B on the other
                # machine, so the derived pair looks for joins before it in
                # turn. Its witness's text before goes before B.
                v, d = self._decide(g, B + x, B + y, depth + 1, False)
                nsub += 1
                if v == 'changed':
                    d = dict(d)
                    d['p'] = d.get('p', '') + B.hex()
                    return 'changed', d
                if v != 'unchanged':
                    return 'undecided', {'reasons': self._joined(d)}
        top = L if L is not None else max(g.o.nrules, g.n.nrules) - 1
        why = exact_pos_guard(g, top, tie=L is None)
        if why:
            return 'undecided', {'reasons': why}
        excl = exact_tails(g, x, y)
        for u in sorted(excl):
            v, d = self._decide(g, x + u, y + u, depth + 1, True)
            nsub += 1
            if v == 'changed':
                d = dict(d)
                d['s'] = u.hex() + d.get('s', '')
                return 'changed', d
            if v != 'unchanged':
                return 'undecided', {'reasons': self._joined(d)}
        why = exact_c1(g, x, y, top, tie=L is None)
        if L is None:
            if why:
                return 'undecided', {'reasons': why}
            return 'unchanged', {'model': 'tie', 'sub': nsub}
        if not ro[2]:
            if not why:
                return 'unchanged', {'model': 'B-c1', 'sub': nsub}
            pw = exact_pairwise(g, x, y, L)
            if not pw:
                return 'unchanged', {'model': 'B-pairwise', 'sub': nsub}
            return 'undecided', {'reasons': why + pw}
        if why:
            return 'undecided', {'reasons': why}
        R = exact_remainders(g, x, y, ro, L)
        if R is None:
            return 'undecided', {'reasons': [
                Reason('none', 'position', False)]}
        Ro, Rn = R
        res = None
        if g.elem_ok(L):
            res, states, extra = exact_elem_bfs(g, Ro, Rn, L)
            if res == 'proven':
                return 'unchanged', {'model': 'A-elem', 'states': states,
                                     'classes': extra, 'sub': nsub}
            if res == 'witness':
                r = exact_realise(self, g, x, y, extra)
                if r:
                    return 'changed', {'p': '', 's': r[0].hex(),
                                       'port': list(r[1]), 'model': 'A-elem',
                                       'states': states}
        if L in g.backlevels[0] or L in g.backlevels[1]:
            if res == 'too many states':
                # The element model reached EXACT_MAX_STATES states.
                return 'undecided', {'reasons': [
                    Reason('none', 'limit', False)]}
            # The deciding level has backward elements, and either the two
            # tables differ in keys, direction or what weighs nothing there,
            # or a witness of the element model could not be written as
            # text.
            return 'undecided', {'reasons': [
                Reason('none', 'element witness' if res == 'witness'
                       else 'table backward', False)]}
        elem = res
        res, states, extra = exact_automaton(self, g, x, y, Ro, Rn, L, excl)
        if res == 'proven':
            return 'unchanged', {'model': 'A-automaton', 'states': states,
                                 'spurious': extra, 'sub': nsub}
        if res == 'witness':
            p, s, got = extra
            return 'changed', {'p': p.hex(), 's': s.hex(), 'port': list(got),
                               'model': 'A-automaton', 'states': states}
        if res == 'too many states':
            code = 'limit'
        elif res == 'unsure' and 'unread units' in extra:
            code = 'unread'
        elif res == 'unsure':
            code = 'automaton'
        else:
            raise LookupError(f'exact_automaton gave {res!r}')
        why = [Reason('none', code, False)]
        if elem == 'too many states':
            why.insert(0, Reason('none', 'limit', False))
        return 'undecided', {'reasons': why, 'automaton': extra}


class TableUndecided:
    """What table_decided_witness and table_guarded_witness give for a
    pair they do not decide: the decision's reasons (Reasons), never
    none."""
    __slots__ = ('reasons',)

    def __init__(self, reasons):
        if not reasons or not all(isinstance(r, Reason) for r in reasons):
            raise ValueError(f'not decided with no reason: {reasons!r}')
        self.reasons = tuple(reasons)


def _undecided(dec, x, y, v, d):
    """The search's witness for a pair the decision left undecided (V,
    D), else TableUndecided with the decision's reasons."""
    if v != 'undecided':
        raise LookupError(f'a pair decided {v!r} sent to the search')
    w = table_search_witness(dec, x, y)
    return TableUndecided(d['reasons']) if w is None else w


def table_decided_witness(dec, x, y, suffix_pairs):
    """For a pair (x, y) whose relation is the same on both machines and
    that table_pair_changes does not take as unchanged by itself: a witness
    (a, b, old sign, new sign), TABLE_UNCHANGED, or TableUndecided (not
    decided, with the decision's reasons). The texts are tried in
    table_witness's order (x+y against y+x, then
    suffix_pairs[:TABLE_WITNESS_TRIES], the equal pairs first), less those
    a pair proven unchanged cannot change; the decision (DEC) runs first
    cheap, and where it would read the whole alphabet or read a UTF-8
    table by bytes, the equal pairs are tried first and it decides only
    where they find no witness. A pair proven unchanged with no witness of
    the list is unchanged; a pair decided 'changed' with no witness of the
    list takes the decision's own, checked whole on both machines
    (ExactDecision.decide); any other takes the search's
    (table_search_witness), or is not decided."""
    old_tr, new_tr = dec.old_tr, dec.new_tr
    first = suffix_pairs[:TABLE_WITNESS_TRIES]
    try:
        v, d = dec.decide(x, y, True)
    except ExactCostly:
        w = table_witness(old_tr, new_tr, x, y,
                          [st for st in first if st[0] == st[1]])
        if w is not None:
            return w
        v, d = dec.decide(x, y, False)
        w = table_witness(old_tr, new_tr, x, y,
                          [st for st in first if st[0] != st[1]])
    else:
        if v == 'unchanged':
            w = table_witness(old_tr, new_tr, x, y,
                              [st for st in first if st[0] != st[1]])
        else:
            w = table_witness(old_tr, new_tr, x, y, suffix_pairs)
    if w is not None:
        return w
    if v == 'unchanged':
        return TABLE_UNCHANGED
    if v == 'changed':
        p, s = bytes.fromhex(d.get('p', '')), bytes.fromhex(d.get('s', ''))
        a, b = p + x + s, p + y + s
        return a, b, old_tr.pg_sign(a, b), new_tr.pg_sign(a, b)
    return _undecided(dec, x, y, v, d)


def table_guarded_witness(dec, x, y):
    """For a pair a shortcut of table_pair_changes would take as unchanged
    and its guard sends on: the decision and the search, not
    table_witness's list. A witness, as table_decided_witness gives one,
    TABLE_UNCHANGED, or TableUndecided."""
    v, d = dec.decide(x, y, False)
    if v == 'unchanged':
        return TABLE_UNCHANGED
    if v == 'changed':
        p, s = bytes.fromhex(d.get('p', '')), bytes.fromhex(d.get('s', ''))
        a, b = p + x + s, p + y + s
        return a, b, dec.old_tr.pg_sign(a, b), dec.new_tr.pg_sign(a, b)
    return _undecided(dec, x, y, v, d)


# The search (table_search_witness): at most this many texts per pair, and
# at most this many units the tables mark as changed added to its alphabet.
TABLE_SEARCH_TEXTS = 256
TABLE_SEARCH_CHANGED = 24


def _search_unit(k, codeset):
    """None where key K is not one unit of a text; else whether a database
    of the encoding stores it alone. A unit is one byte other than NUL; in
    UTF-8, one character; in EUC-JP, EUC-KR, GB2312 and EUC-TW, a character
    a database stores (accepted_set). Stored is what stores() says, None
    (an encoding no database is made in) counted as stored. In UTF-8 one
    decode answers both: a lone byte is stored below 80, one character
    always (stores)."""
    if codeset == 'UTF-8':
        if len(k) == 1:
            return None if k == b'\x00' else k[0] < 0x80
        try:
            return True if len(k.decode('utf-8')) == 1 else None
        except UnicodeDecodeError:
            return None
    if len(k) == 1:
        if k == b'\x00':
            return None
    elif codeset not in EUC_CODESETS or k not in accepted_set(codeset):
        return None
    return stores(k, codeset) is not False


def table_search_alphabet(dec):
    """The units the search puts beside a pair, kept in DEC: one per class
    of how both machines read a key that is one unit in both tables (per
    level, the direction and position bits of its rule and whether it
    weighs there), the least of each class, those a database stores first;
    where one machine compares bytes, the classes of the other; where both
    do, the byte 01. Then up to TABLE_SEARCH_CHANGED of the sequences the
    tables mark as changed (DEC.changed) that are one unit in both tables,
    the shortest first. DEC.search_stored: the units a database stores."""
    if dec.search_units is not None:
        return dec.search_units
    o, n, cs = dec.old_tr, dec.new_tr, dec.codeset
    best, masks = {}, {}

    def cls(nr, e):
        rv, lv = e
        m = masks.get((rv, nr))
        if m is None:
            m = masks[(rv, nr)] = tuple(b & 6 for b in rv[:nr])
        return m, tuple(map(bool, lv[:nr]))

    def put(c, k, ok):
        key = (not ok, k)
        b = best.get(c)
        if b is None or key < b:
            best[c] = key

    if o.nrules and n.nrules:
        a, b = (o, n) if len(o.map) <= len(n.map) else (n, o)
        bm = b.map
        for k, e in a.map.items():
            f = bm.get(k)
            if f is None:
                continue
            ok = _search_unit(k, cs)
            if ok is not None:
                put((cls(a.nrules, e), cls(b.nrules, f)), k, ok)
    elif o.nrules or n.nrules:
        tr = o if o.nrules else n
        for k, e in tr.map.items():
            ok = _search_unit(k, cs)
            if ok is not None:
                put(cls(tr.nrules, e), k, ok)
    else:
        put('bytes', b'\x01', True)
    got = [k for _, k in sorted(best.values())]
    more = []
    for k in sorted(dec.changed or (), key=lambda b: (len(b), b)):
        if len(more) >= TABLE_SEARCH_CHANGED:
            break
        if k in got or k not in o.map or k not in n.map:
            continue
        if _search_unit(k, cs) is not None:
            more.append(k)
    got = got + more
    dec.search_stored = {k for k in got if _search_unit(k, cs)}
    dec.search_units = got
    return got


def table_search_witness(dec, x, y):
    """A witness (a, b, old sign, new sign) for a pair the decision leaves
    not decided, or None: p+x+s against p+y+s, the same p and s on both
    sides, each empty or one unit of table_search_alphabet, the texts of
    units a database stores first, at most TABLE_SEARCH_TEXTS texts; the
    first that PostgreSQL's order (pg_sign, the whole text) sorts otherwise
    on the two machines. A text a table cannot read is skipped and counts.
    None proves nothing: the pair stays not decided. No text tried is
    kept (pg_sign with keep False)."""
    e = [b''] + table_search_alphabet(dec)
    kept = dec.search_stored | {b''}
    texts = itertools.chain(
        ((p, s) for p in e for s in e if p in kept and s in kept),
        ((p, s) for p in e for s in e if not (p in kept and s in kept)))
    o, n = dec.old_tr, dec.new_tr
    for p, s in itertools.islice(texts, TABLE_SEARCH_TEXTS):
        a, b = p + x + s, p + y + s
        try:
            so, sn = o.pg_sign(a, b, False), n.pg_sign(a, b, False)
        except TableUnread:
            continue
        if so != sn:
            return a, b, so, sn
    return None


def table_pair_text(dec, x, y):
    """A witness (a, b, old sign, new sign) for a pair (x, y) whose
    relation differs and for which table_witness finds none: x+u against
    y, then x against y+u, u each unit of table_search_alphabet in its
    order, at most TABLE_SEARCH_TEXTS texts, each compared whole on both
    machines (pg_sign); a text a table cannot read is passed over. None
    when none sorts differently: the chain is still told apart
    differently, with no test text."""
    n = 0
    o, nw = dec.old_tr, dec.new_tr
    for u in table_search_alphabet(dec):
        for a, b in ((x + u, y), (x, y + u)):
            n += 1
            if n > TABLE_SEARCH_TEXTS:
                return None
            try:
                so, sn = o.pg_sign(a, b, False), nw.pg_sign(a, b, False)
            except TableUnread:
                continue
            if so != sn:
                return a, b, so, sn
    return None


def table_state(rel, by_bytes=False):
    """The RELATION_WORDS key of one machine's relation (by_bytes: a machine
    that compares bytes)."""
    lv, sign, start = rel
    if lv is None:
        return 'not at all'
    return ('bytes' if by_bytes else f'table {lv + 1}') + (
        ' start' if start else '')


def _tr_measured_ok(r, tie):
    """Whether relation R agrees with what the machine measured of a pair
    whose first string sorts first there: TIE True or False where the two
    are neighbours there (bit 0 of its record), None where they are not,
    or no record says."""
    if tie is None:
        return r[1] <= 0
    if tie:
        return r[0] is None
    return r[0] is not None and r[1] < 0


def table_pair_changes(old_seq, new_seq, moves, old_tr, new_tr, strings,
                       codeset, changed_seqs=None, old_told=None,
                       new_told=None):
    """(runs, undecided, proven): the one place a pair of neighbours (in
    either order) is decided from the two records. runs: [side, first,
    last, before, now, witness] of the pairs whose relation differs
    (witness, of a chain's first pair: table_witness's, else
    table_pair_text's, None for none), or whose relation is the same and
    a witness was found (the exact decision's or the search's);
    undecided: [(a, b, reasons, relations)] of the pairs whose relation
    is the same, one the beginning of the other on both machines, or
    neither and glibc does not read them alike on the two machines
    (table_read_alike), or they reach a level at which the two records
    may read text beside them in different directions (table_turned,
    table_turn_reaches), or the guard of the two shortcuts sends them on
    (unsure), that the exact decision does not prove unchanged and gives
    no witness for, nor the search (table_decided_witness,
    table_guarded_witness): reasons as reason_data gives them, relations
    each machine's table_state; proven: how many pairs the decision
    proved unchanged with no witness of table_witness's list. A pair
    whose relation is the same, neither the beginning of the other, read
    alike, reaching no such level and not sent on by the guard, is
    unchanged: said of the two strings whole, not of text beside them
    that glibc reads together with one of them as one sequence (a Thai
    leading vowel and the consonant after it), which compares that
    sequence and is not read here. So is a tie on both machines, read or
    measured (25.1 session 4: each of the 4.3 M tie pairs of the RHEL
    pairs is the same table entry for both strings on each machine, so
    no text tells them apart otherwise). A pair standing the other way
    round in the other order is left to moved and reversed.

    Every relation read is held to what that machine measured
    (_tr_measured_ok): a reading that contradicts it raises TableUnfit
    ('order' or 'tie'), and a string a record cannot read raises
    TableUnfit('unsegmented'), so that the group is compared as before and
    says why, never with a pair dropped. A tie the machine measured is its
    relation, with nothing read; two strings of the same sequences, none of
    them changed (stable), have the same relation on both machines and are
    read once, and skipped only where neither is the beginning of the
    other, they reach no such level and the guard does not send them on:
    glibc reads them alike, since a sequence whose rule vector changed
    is marked (table_marked)."""
    suffix_pairs = table_suffix_pairs(old_tr, new_tr, codeset, changed_seqs)
    dec = ExactDecision(old_tr, new_tr, codeset, changed_seqs)
    runs, undecided = [], []
    proven = [0]
    om, nm = old_tr.map, new_tr.map
    stable = (None if changed_seqs is None or old_tr.nrules == 0
              or new_tr.nrules == 0 else {})
    sides = ((old_tr, 'old'), (new_tr, 'new'))
    turned = table_turned(old_tr, new_tr)

    def reaches(a, b, level):
        return (level is not None and bool(turned) and table_turn_reaches(
            old_tr, new_tr, strings[a], strings[b], level, turned))

    # The guard of the two shortcuts below (exact_c1's second clause): the
    # first level either table reads backward or by position, once per
    # group; per deciding level, the (machine, level) pairs the clause
    # reads, from the group (its machines read their keys alike in either
    # mode); per string and such list, how each string ends there.
    firsts = [next((k for k in range(tr.nrules) if tr.read[k]), None)
              for tr in (old_tr, new_tr) if tr.nrules]
    firsts = [k for k in firsts if k is not None]
    first_read = min(firsts) if firsts else None
    clause, ends = {}, {}

    def clause_levels(a, b, level):
        got = clause.get(level)
        if got is None:
            g = dec.g or dec.gb or dec.group(strings[a], strings[b])
            ks = set()
            for i in (0, 1):
                ks |= {k for k in g.backlevels[i] if k <= level}
                ks |= {k for k in g.poslevels[i] if k < level}
            got = clause[level] = tuple(
                (m, k) for m in (g.o, g.n) if not m.bytes_only
                for k in sorted(ks) if k < m.nrules)
        return got

    def end_of(t, ls):
        got = ends.get((t, ls))
        if got is None:
            x = strings[t]
            got = ends[(t, ls)] = tuple(_exact_tail_zero(m, x, k)
                                        for m, k in ls)
        return got

    def unsure(a, b, level):
        """The guard, the one statement of its rule: whether a pair one of
        the two shortcuts would take as unchanged goes on instead to the
        decision and the search (table_guarded_witness). It does where, on
        a machine that reads by rules, at a level up to LEVEL with backward
        elements in either table, or before LEVEL read by position, the
        two strings end otherwise as _exact_tail_zero counts their ends
        (exact_c1's second clause; a string a table cannot read: yes):
        text after them is then not a common continuation (get_next_seq
        re-reads a backward run from where its call began)."""
        if level is None or first_read is None or level < first_read:
            return False
        ls = clause_levels(a, b, level)
        if not ls:
            return False
        try:
            return end_of(a, ls) != end_of(b, ls)
        except TableUnread:
            return True

    def is_stable(k):
        got = stable.get(k)
        if got is None:
            t = strings[k]
            if t in om and t in nm:
                got = t not in changed_seqs
            else:
                try:
                    po, pn = old_tr.segment(t), new_tr.segment(t)
                except TableUnread:
                    po, pn = None, ()
                got = po == pn and not any(x in changed_seqs for x in po)
            stable[k] = got
        return got

    def read(side, a, b):
        tr, name = sides[side]
        try:
            return tr.relation(strings[a], strings[b])
        except TableUnread as x:
            raise TableUnfit('unsegmented', name,
                             a if strings[a] == x.text else b)

    def held(side, r, a, b, tie):
        if not _tr_measured_ok(r, tie):
            raise TableUnfit('tie' if tie and r[0] is not None else 'order',
                             sides[side][1], a, b)
        return r

    TIE = (None, 0, False)
    if moves is None:
        positions = old_at = None
    else:
        positions, old_at = moves[0], moves[1]

    def visit(side, seq, i, old_tie, new_tie):
        a, b = seq[i], seq[i + 1]
        sent = False
        if stable is not None and is_stable(a) and is_stable(b):
            r = held(0, read(0, a, b), a, b, old_tie)
            held(1, r, a, b, new_tie)
            if not r[2] and not reaches(a, b, r[0]):
                if not unsure(a, b, r[0]):
                    return
                sent = True
            ro = rn = r
        else:
            ro = TIE if old_tie else held(0, read(0, a, b), a, b, old_tie)
            rn = TIE if new_tie else held(1, read(1, a, b), a, b, new_tie)
        if ro == rn:
            if not sent and not ro[2] and (ro[0] is None or (table_read_alike(
                    old_tr, new_tr, strings[a], strings[b], ro[0])
                    and not reaches(a, b, ro[0]))):
                if not unsure(a, b, ro[0]):
                    return
                sent = True
            if sent:
                w = table_guarded_witness(dec, strings[a], strings[b])
            else:
                w = table_decided_witness(dec, strings[a], strings[b],
                                          suffix_pairs)
            if w is TABLE_UNCHANGED:
                proven[0] += 1
                return
            if isinstance(w, TableUndecided):
                undecided.append((a, b, reason_data(w.reasons),
                                  [table_state(ro, old_tr.nrules == 0),
                                   table_state(rn, new_tr.nrules == 0)]))
                return
            if not (isinstance(w, tuple) and len(w) == 4):
                raise LookupError(f'not a witness: {w!r}')
        else:
            # Held to what each machine measured, neither sign is +1 here:
            # a pair the other way round was skipped before it was read.
            w = False
        before = table_state(ro, old_tr.nrules == 0)
        now = table_state(rn, new_tr.nrules == 0)
        last = runs[-1] if runs else None
        if (last and last[0] == side and last[2] == i - 1
                and last[3] == before and last[4] == now):
            last[2] = i
        else:
            if w is False:
                # One test per chain, of its first pair, as before.
                w = table_witness(old_tr, new_tr, strings[a], strings[b],
                                  suffix_pairs, ro, rn)
                if w is None:
                    w = table_pair_text(dec, strings[a], strings[b])
            runs.append([side, i, i, before, now, w])

    have = old_told is not None
    size = len(old_seq) - 1
    TIE1 = bytes(v & 1 for v in range(256))
    # The old order's pairs read: not those both machines measured as a tie
    # while neighbours in both orders, nor those standing the other way round
    # in the new order. skip has one bit per pair, bit 0 of a byte each.
    if positions is None:
        both_tie = (int.from_bytes(old_told.translate(TIE1), 'big')
                    & int.from_bytes(new_told.translate(TIE1), 'big')
                    if have and size > 0 else 0)
        skip = both_tie
        steps = None
    else:
        steps = list(map(operator.sub, positions[1:], positions))
        fwd1 = bytes(map((1).__eq__, steps))
        back = bytes(map((0).__gt__, steps))
        if have and size > 0:
            aligned = bytes(map((new_told + bytes(1)).__getitem__,
                                positions[:-1]))
            both_tie = (int.from_bytes(old_told[:size].translate(TIE1), 'big')
                        & int.from_bytes(aligned.translate(TIE1), 'big')
                        & int.from_bytes(fwd1, 'big'))
        else:
            both_tie = 0
        skip = both_tie | (int.from_bytes(back, 'big') if size > 0 else 0)
    ones = int.from_bytes(bytes([1]) * size, 'big') if size > 0 else 0
    mask = (~skip & ones).to_bytes(size, 'big') if size > 0 else b''
    try:
        i = mask.find(1)
        while i >= 0:
            ot = bool(old_told[i] & 1) if have else None
            if positions is None:
                side = 'both'
                nt = bool(new_told[i] & 1) if have else None
            else:
                side = 'both' if steps[i] == 1 else 'old'
                nt = (bool(new_told[positions[i]] & 1)
                      if have and steps[i] == 1 else None)
            visit(side, old_seq, i, ot, nt)
            i = mask.find(1, i + 1)
        if positions is not None:
            apart = bytes(map((1).__lt__,
                              map(operator.sub, old_at[1:], old_at)))
            j = apart.find(1)
            while j >= 0:
                visit('new', new_seq, j, None,
                      bool(new_told[j] & 1) if have else None)
                j = apart.find(1, j + 1)
    finally:
        for tr in (old_tr, new_tr):
            tr.cache.clear()
            tr.layouts.clear()
    return runs, undecided, proven[0]


def table_gate(old, new, names, naming, state):
    """('tables', old TableRelations, new TableRelations, changed sequences
    or None) where the pairs of the group NAMES are read from the sort
    tables, else TableUnfit: the one place that decides. STATE is
    table_verdicts' (routes, code); NAMING its TableNaming. Not read from
    the tables: every group while the two machines may compare with
    different code ('code'); a locale whose table was not compared, with
    its reason ('not compared'); locales that use more than one table on a
    machine ('tables'); a record that cannot be had ('not compared', with
    TableNaming.record's reason)."""
    routes, code = state
    if code:
        return TableUnfit('code', code)
    whys = []
    for name in names:
        route, why = routes.get(name, ('not compared', 'no sort table entry'))
        if route == 'not compared' and why not in whys:
            whys.append(why)
    if whys:
        return TableUnfit('not compared', '; '.join(whys))
    for side, d in enumerate((old, new)):
        tables = {(d['collate']['locales'][x]['state'],
                   d['collate']['locales'][x].get('table')) for x in names}
        if len(tables) != 1:
            return TableUnfit('tables', ('old', 'new')[side], len(tables))
    trs = []
    for side in (0, 1):
        try:
            trs.append(naming.relations(side, names[0]))
        except CollateUnread as x:
            return TableUnfit('not compared', str(x))
    return ('tables', trs[0], trs[1], naming.changed_sequences(names[0]))


def table_unfit_text(unfit, names):
    """The reason a group's line gives (after NOT_FROM_TABLES), of UNFIT, a
    TableUnfit, its strings named as NAMES names them. Kept: the side with
    how many sort tables or the strings; a reason that came as a text, that
    text."""
    k, v = unfit.key, unfit.values
    if k in ('code', 'not compared'):
        return v[0]
    values = {'side': v[0], **(
        {'tables': v[1]} if k == 'tables' else
        {'strings': [string_token(names, e) for e in v[1:]]})}
    return Said(table_unfit_said(k, values), values)


def table_unfit_said(k, d, encoding=None):
    """table_unfit_text's words of a reason of kind K, from the values D it
    keeps, each character shown where an output of ENCODING can print it
    (glyph)."""
    side = d['side']
    if k == 'tables':
        return (f'its locales use {d["tables"]} sort tables on the {side} '
                'machine')
    named = [named_short(t, encoding) for t in d['strings']]
    if k == 'unsegmented':
        return (f'{named[0]} is not made of sequences of the '
                f"{side} machine's sort table")
    a, b = named
    if k == 'tie':
        return (f"the {side} machine's sort table tells {a} and {b} apart, "
                'and that machine measured them as equal')
    return (f"the {side} machine's sort table orders {a} and {b} otherwise "
            'than that machine measured them')


# --- end of step 11's pairs read from the sort tables


def table_contraction_tests(o, n, seqs):
    """[(a, b, old sign, new sign)]: a test pair for each string of several
    characters that two parsed UTF-8 records name as changed (seqs:
    table_sequences), each sign as each machine's record orders a against
    b, the two never equal nor a tie.

    a is the string; b, the first single character, by this order, that
    the two records order the other way round against it: one of its own
    characters; one of the same block of 128 code points; for a string
    only one record holds, its first character followed by one of those;
    then any. Letters and marks come first, by code point; no character
    of category C. A b against which the string's first character alone
    flips as well is kept only when no other is found: the pair is to
    show the string's change, not its first letter's. A string named in
    both records looks only among its own characters and its block. One
    that gets no pair is not tested, and is counted where the caller
    counts what is not (group_tests). The rule of the prototype that
    measured these pairs on PostgreSQL 14 to 18 (871 for or_IN, 871 for
    th_TH.utf8, every one answering like its machine; backlog 16.54)."""
    marked, only_old, only_new, flips = seqs
    keys = (TableKeys(o), TableKeys(n))

    def text(s):
        try:
            return s.decode('utf-8')
        except UnicodeDecodeError:
            return None

    def several(xs):
        return sorted(s for s in xs if text(s) is not None
                      and len(text(s)) > 1)

    singles = sorted(
        {s for m_ in (o['map'], n['map']) for s in m_
         if text(s) is not None and len(text(s)) == 1
         and not unicodedata.category(text(s)).startswith('C')},
        key=lambda s: (unicodedata.category(text(s))[0] not in 'LM',
                       ord(text(s))))
    by_block = {}
    for x in singles:
        by_block.setdefault(ord(text(x)) >> 7, []).append(x)

    def flipped(a, b):
        try:
            so, sn = (k.sign(a, b) for k in keys)
        except ValueError:
            return None
        return (so, sn) if so and sn and so != sn else None

    def candidates(c, own_block):
        mine = []
        for ch in text(c):
            if ch.encode('utf-8') not in mine:
                mine.append(ch.encode('utf-8'))
        same = [x for x in by_block.get(ord(text(c)[0]) >> 7, ())
                if x not in mine]
        yield from mine
        yield from same
        if own_block:
            return
        for y in mine + same:
            if mine[0] + y != c:
                yield mine[0] + y
        yield from singles

    out = []
    for kind, strings in (('new', only_new), ('old', only_old),
                          ('both', sorted(set(marked) | set(flips)))):
        for c in several(strings):
            first = text(c)[0].encode('utf-8')
            fallback = None
            for x in candidates(c, kind == 'both'):
                signs = flipped(c, x)
                if signs is None:
                    continue
                if x == first or flipped(first, x) is None:
                    fallback = signs + (x,)
                    break
                if fallback is None:
                    fallback = signs + (x,)
            if fallback:
                so, sn, x = fallback
                out.append((c, x, '<' if so < 0 else '>',
                            '<' if sn < 0 else '>'))
    return out


def table_runs(xs, follows):
    """[(first, last)] of the runs of the sorted XS where follows(a, b)."""
    out = []
    for x in xs:
        if out and follows(out[-1][1], x):
            out[-1][1] = x
        else:
            out.append([x, x])
    return [tuple(r) for r in out]


def byte_runs(strings):
    """The sorted byte STRINGS as names, 'bytes 80' or a range 'bytes
    80..FF': strings of one length whose values follow one another are one
    range, every string of that length from the first to the last, as the
    outputs write them (run_named) and the note on names
    defines them (16.249)."""
    def follows(a, b):
        return (len(a) == len(b)
                and int.from_bytes(b, 'big') == int.from_bytes(a, 'big') + 1)
    return [f'bytes {spaced(first)}'
            + (f'..{spaced(last)}' if last != first else '')
            for first, last in table_runs(strings, follows)]


def sequence_points(s, names):
    """The code points of a sequence of several characters, as glibc reads
    it (Names.points); None where it does not, and it is named by its
    bytes."""
    p = names.points(s)
    return p if p is not None and len(p) > 1 else None


def listed_said(d):
    """A list of locales cut at LIST_LIMIT, printed from listed_data's D."""
    return (', '.join(map(shown, d['names']))
            + (f', and {d["more"]} more' if d['more'] else ''))


def listed_data(names):
    """The data of listed_said: the names it prints, and how many it
    leaves out."""
    return {'names': list(names[:LIST_LIMIT]),
            'more': max(len(names) - LIST_LIMIT, 0)}


def not_compared_data(groups):
    """The data of the `!!` on the locales not compared by their sort tables,
    from GROUPS (table_verdicts' findings), every locale of each reason."""
    return {'groups': [dict(listed_data(g['names']), why=g['why'])
                       for g in groups]}


def tables_not_compared_bangs(items, ctx):
    return [bang('tables_not_compared', not_compared_data(items))]


def tables_disagreeing(groups, not_compared):
    """The locales in which step 11 found a change that their sort tables do
    not, by name, from GROUPS (change_groups) and NOT_COMPARED (table_verdicts'
    findings), as table_verdicts finds them: a changed locale whose table
    printed no line, unless it was not compared by it, for its table is then
    the same, or compares bytes, on both machines; one whose changed table
    keeps every order (its record, or its numbering alone) and that step 11
    found changed; and one not compared for a check of a table that is the same
    on both machines."""
    apart = {x for g in not_compared for x in g['names']}
    same = {x for g in not_compared if g['same_items'] for x in g['names']}
    out = set()
    for g in groups:
        t = g['sort_table']
        if t['state'] == 'no line':
            out.update(x for x in g['locales'] if x not in apart or x in same)
        elif t['step11'] == 'changed' and t.get('naming', {}).get(
                'state') in ('record', 'numbering'):
            out.update(g['locales'])
    return sorted(out)


def tables_not_compared_rows(groups, otherwise):
    """The characters file's rows of the locales not compared by their sort
    tables, from GROUPS (not_compared): the unchanged ones alone, for a
    changed one has the rows of its change, and an unmeasured one those of
    'not measured' (OTHERWISE, those two)."""
    return [([name], [('unchanged only as far as measured', '-',
                       'not compared by its sort table: '
                       + g['why'].translate(TEXT_ESCAPES),
                       '-', '-', '-', '-')])
            for g in groups for name in g['names'] if name not in otherwise]


def tables_disagree_bangs(items, ctx):
    return [bang('tables_disagree', listed_data(
        [x for d in items for x in d['names']]))]


TABLES_NOT_USED = {
    'differs': ('the two machines may compare with different code (another '
                'warning says why)'),
    'open': ('the measurement found a change in a locale whose sort table '
             'could not '
             'be compared, so whether the two machines compare with the same '
             'code is not known')}


def tables_not_used_text(d):
    return ("Every locale's pairs were compared by the measured test "
            'pairs, not by the sort tables: '
            + TABLES_NOT_USED[d['code']])


def tables_not_used_bangs(items, ctx):
    return [bang('tables_not_used', {'code': d['code']}) for d in items]


# Printed instead of CLOSING when there is an unchanged locale and every one
# was compared by its sort table, which holds the contractions and what glibc
# ignores; C and POSIX, and a locale of no levels, compare bytes on both.
CLOSING_TABLES = ('!! Not measured: whether the two machines compare strings '
                  'with the same glibc code. Every locale found unchanged '
                  'either has the same sort table on both, which is what '
                  'glibc\'s comparison code reads, or compares bytes on both.')
# Printed instead of both when some unchanged locales were found so by an
# identical sort table and others were not compared by theirs. One of no
# levels, C and POSIX among them, compares bytes and reads no table.
CLOSING_MIXED = ('!! Not measured: whether the two machines compare strings '
                 'with the same glibc code. Each locale found unchanged by its '
                 'sort table is so only if they do, since that table is what '
                 'glibc\'s comparison code reads. Nor, in the locales not '
                 'compared by their sort tables, a rule that shows only in '
                 'strings of several letters, such as a contraction ("ch" '
                 'sorted as one letter), an expansion (U+00DF, sharp s, sorted '
                 'like "ss") or accents compared from the end of the word '
                 'backwards, so two machines that agree there '
                 'can still sort some longer strings apart; and where a '
                 'character counts for nothing at some level (glibc ignores it '
                 'there), how it is told apart from its neighbour is read less '
                 'reliably, so a change there may go unseen.')


# Each closing by its state, which its `!!` is written under (SAID).
CLOSINGS = {'plain': CLOSING, 'tables': CLOSING_TABLES,
            'mixed': CLOSING_MIXED}


def closing_state(same, firm, by_tables):
    """The closing of a run whose unchanged locales are SAME, FIRM those
    its table decided for any text, BY_TABLES whether one of them has an
    identical table: 'tables' (CLOSING_TABLES) only where there is an
    unchanged locale and every one is firm (an all() over none is true,
    and the sentence speaks of them, 16.203), else 'mixed'
    (CLOSING_MIXED) where one of them has an identical table (BY_TABLES),
    else 'plain' (CLOSING)."""
    if same and all(x in firm for x in same):
        return 'tables'
    return 'mixed' if by_tables else 'plain'


def run_findings(o, n, warnings, partly, unmeasured, only_old,
                 checks=(), refused=None, beside=(), closing='plain', *,
                 levels):
    """[(kind, data)]: what the run says beside the changed locales -- its
    warnings, the locales NOT known to be unchanged (glibc refused them, they
    could not be measured, or they are not on the new machine) and those
    unchanged only as far as measured, the checks of each machine beside the
    order (control, money, PostgreSQL processes, how PostgreSQL uses each
    locale), what the order does not place (beside), and what no comparison
    measures: the closing of CLOSINGS whose state is the argument
    closing (closing_state), any other an error."""
    found = [('warning', {'text': text}) for text in warnings]
    found += [(kind, {'text': text, 'warning': warning})
              for kind, texts in checks for text, warning in texts]
    found += [('partly', {'name': name,
                          'count': max(o[name]['partly'], n[name]['partly'])})
              for name in partly]
    found += [('refused', {'name': name, 'sides': sides})
              for name, sides in sorted((refused or {}).items())]
    # LEVELS: {locale: [(side, levels)]} of those not measured for the
    # levels of their table (table_levels_over).
    found += [('not measured', {'name': name, 'old': o[name], 'new': n[name],
                                'levels': levels.get(name, [])})
              for name in unmeasured]
    found += [('not on the new machine', {'name': name}) for name in only_old]
    found += list(beside)
    if closing not in CLOSINGS:
        raise ValueError(f'no closing {closing!r}')
    found.append(('closing', {'text': bang('closing', {'state': closing})}))
    return found


def wrapped(text, indent, more):
    """text cut at 78 columns, never inside a run of strings
    (named_whole)."""
    return [line.replace('\0', ' ') for line in wrap_columns(
        text, width=78, initial_indent=' ' * indent,
        subsequent_indent=' ' * more, break_on_hyphens=False)]


def filled(text, indent=0, more=3):
    return fill_columns(text, width=78, initial_indent=' ' * indent,
                        subsequent_indent=' ' * more, break_on_hyphens=False)


# --- the text of step 11's `!!`, printed from each one's kind and data -------
#
# One function writes the text of every `!!` block of the report, bang_block,
# from the block's kind, its data and what it is printed with (Printing), and
# nothing else: step 11 prints its report with it, and report_data draws with
# it each `!!` of the run's database (step11_warnings), which keeps no text.
# SAID gives each kind's sentence, which the summary and the characters file
# print too, wrapped their own way, but for the lists of locales they say in
# words of their own (the summary's, BRIEFS).

# What the text of a `!!` takes from where it is printed: the encoding of the
# output, which says which characters are shown beside their code points
# (glyph), and the path of the characters file, None where none is written.
Printing = collections.namedtuple('Printing', ['encoding', 'characters_to'])


def earlier_said(side):
    """'the OLD file was written by an earlier version ...; run it again on
    the OLD machine', of the file, or both (side_of's SIDE)."""
    sides, files = earlier_files(side)
    return f'{files} ' + EARLIER.format(which_machines(sides))


def machine_said(side):
    """'both machines', 'old machine' or 'new machine'."""
    return 'both machines' if side == 'both' else f'{side} machine'


def names_count(groups):
    """How many names by_codeset_data's GROUPS, or entries with their
    'names', list."""
    return sum(len(g['names']) for g in groups)


def same_build_said(d):
    return ('!! Both machines run the same glibc build. This '
            'compares two machines, not an upgrade.')


def machines_order_said(d):
    return (f'!! Both machines run {d["version"]} and the build of at least '
            'one is unknown or cannot be read, so which one is older cannot '
            'be told: check that the machine you upgrade FROM was given '
            'first. This may also compare two machines rather than an '
            'upgrade.')


def tag_names_no_release_said(d):
    side = d['side'].upper()
    return (f'!! The {side} tag, {d["tag"]}, names no glibc release, so '
            f'nothing checked that the {side} file was measured on that '
            'glibc.')


def version_names_no_release_said(d):
    side = d['side'].upper()
    return (f'!! The {side} file was measured on {d["version"]}, '
            'which names no glibc release, so nothing checked that it is '
            f'the glibc of the {side} tag, {d["tag"]}.')


def control_failed_said(d):
    return (f'!! Control FAILED on the {d["side"].upper()} machine: '
            f'{" and ".join(d["names"])} did not measure as byte order, '
            'which is how glibc sorts C and POSIX in every version. This '
            'script did not measure there what it means to, and nothing it '
            'measured on that machine can be trusted; measure it again with '
            'this checkout\'s scripts/locale_order.py.')


def control_not_checked_said(d):
    """Each machine's C, then its POSIX, the old machine first."""
    why = {(x['side'], x['name']): f'{x["name"]} is not in the '
           f'{x["side"].upper()} file' for x in d['absent']}
    why.update({(x['side'], x['name']): f'{x["name"]} could not be measured '
                f'on the {x["side"].upper()} machine ({x["error"]})'
                for x in d['unmeasured']})
    return '!! Control NOT checked: ' + '; '.join(
        why[k] for k in ((side, name) for side in ('old', 'new')
                         for name in ('C', 'POSIX')) if k in why) + '.'


def money_changed_said(d):
    return (f'!! Decimals of money CHANGE in {len(d["locales"])} locale(s): '
            'a money value stored with lc_monetary set to one of them reads '
            'with another number of decimals on the new machine, as a number '
            '10 or more times larger or smaller: '
            + ', '.join(f'{shown(x["name"])} ({x["old"]} -> {x["new"]})'
                        for x in d['locales']) + '.')


def money_not_checked_said(d):
    by = {}
    for x in d['locales']:
        by.setdefault(x['name'], []).append(x)
    return (f'!! Decimals of money NOT checked in {len(by)} locale(s): '
            + '; '.join('; '.join(f'{shown(name)} ({x["side"]} machine): '
                                  f'{x["why"]}' for x in xs)
                        for name, xs in by.items()) + '.')


def libc_earlier_said(d):
    return (f'!! PostgreSQL processes NOT checked on '
            f'{which_machines(earlier_files(d["side"])[0])}: '
            f'{earlier_said(d["side"])}.')


def glibc_replaced_said(d):
    return (f'!! The glibc of the {d["side"].upper()} machine was replaced '
            'on disk while it was measured, so what was measured may not be '
            'what that machine runs now; measure it again.')


def libc_stale_said(d):
    return (f'!! PostgreSQL on the {d["side"].upper()} machine: '
            f'{d["processes"]} process(es) still run the glibc that was '
            'replaced on disk, so they do not sort with the glibc measured '
            'there until PostgreSQL is restarted.')


def libc_other_said(d):
    return (f'!! PostgreSQL on the {d["side"].upper()} machine: '
            f'{d["processes"]} process(es) run another C library than the '
            'one measured there, as when PostgreSQL runs in a container, so '
            'they do not sort with the glibc measured there.')


def libc_not_checked_said(d):
    return (f'!! PostgreSQL processes NOT checked on the '
            f'{d["side"].upper()} machine: {libc_why_said(d)}. Run '
            f'locale_order.py there {ADVICE}.')


def libc_no_process_said(d):
    return (f'!! PostgreSQL on the {d["side"].upper()} machine: no process '
            f'named {" or ".join(d["looked_for"])} was found, so nothing '
            'checked which C library PostgreSQL runs there.')


def glibc_refused_said(d):
    return REFUSED.format(len({x['name'] for x in d['locales']}))


def not_measured_said(d):
    return ('!! Could not be measured, so NOT known to be unchanged: '
            f'{len({x["name"] for x in d["locales"]})} locale(s):')


def not_on_new_machine_said(d):
    return (f'!! Not on the new machine, so NOT known to be unchanged: '
            f'{len(d["locales"])} locale(s). Either the upgrade removes them '
            'or their language pack is not installed there; a database or '
            'collation that uses one cannot use it on the new machine. If a '
            'language pack is missing, install it and measure the new machine '
            'again.')


def tables_disagree_said(d):
    return ('!! The measurement found a change in '
            f'{len(d["names"]) + d["more"]} '
            'locale(s) whose sort tables find no change of order. With the '
            'same glibc code that cannot happen, so the two machines compare '
            'with different code, and no locale is taken as unchanged by its '
            'sort table alone; they are listed as changed:')


def tables_not_compared_said(d):
    total = sum(len(g['names']) + g['more'] for g in d['groups'])
    return (f'!! Not compared by their sort tables: {total} locale(s). Each '
            'keeps what the measurement says of it, and an unchanged one is '
            'unchanged only as far as it was measured:')


def tables_not_used_said(d):
    return '!! ' + tables_not_used_text(d)


def partly_measured_said(d):
    return (f'!! Unchanged only as far as measured: {len(d["locales"])} of '
            'them. In each, the pairs of neighbours counted in brackets were '
            'not measured at every level, so a change in how they are told '
            'apart would not show: they differ by less than a letter, and no '
            'pair could be found there to tell whether by an accent or by '
            'case:')


def measured_in_part_said(d):
    """Without the words on where every such sequence is
    (measured_in_part_block)."""
    names = {x for g in d['groups'] for x in g['names']}
    return (f'!! Measured in part: {len(names)} locale(s). The machine\'s '
            'character set gives a character to byte sequences that are not '
            'among the strings measured, so a change in where those sort '
            'would not show; an unchanged one among them is unchanged only as '
            'far as measured.')


def charmaps_not_checked_said(d):
    return ('!! NOT checked whether their character set gives a character to '
            'byte sequences that are not among the strings measured, for '
            f'{names_count(d["groups"])} locale(s) of the {d["side"]} machine'
            + (NAMED_BY_BYTES_LOCALES if d['named_by_bytes'] else '') + ':')


def charmaps_machine_said(d):
    machine = ('either machine' if d['side'] == 'either'
               else f'the {d["side"]} machine')
    return (f'!! NOT checked whether the character sets of {machine} give a '
            'character to byte sequences that are not among the strings '
            f'measured, because {d["why"]}. Where one does, a locale of that '
            'encoding is unchanged only as far as measured'
            + (UNLESS_BY_TABLE if d['tables_decide'] else '.')
            + (NAMED_BY_BYTES_MACHINE if d['named_by_bytes'] else ''))


def use_error_new_said(d):
    return (f'!! {FN} give an ERROR on the new machine in '
            f'{names_count(d["groups"])} locale(s) whose encoding the old '
            'machine\'s glibc can convert. In a database of the locale\'s own '
            'encoding, any text that is not ASCII stops them with "ERROR: '
            'invalid multibyte character for locale", and initcap() and '
            'full-text search too, because the new machine\'s glibc cannot '
            'convert that encoding. ' + GCONV + ' '
            + codeset_said(d['groups']) + '.')


def use_error_both_said(d):
    return (f'!! {FN} give an ERROR on both machines in '
            f'{names_count(d["groups"])} locale(s), as before the upgrade: in '
            'a database of the locale\'s own encoding, any text that is not '
            'ASCII stops them with "ERROR: invalid multibyte character for '
            'locale". ' + GCONV + ' ' + codeset_said(d['groups']) + '.')


def use_error_moved_said(d):
    x, y = d['from'], d['to']
    before = (f'; what they do on the old machine is not known ({d["why"][0]})'
              if d['why'] else '')
    return (f'!! {FN} give an ERROR {SIDE_WHERE[d["side"]]} in '
            f'{names_count(d["groups"])} locale(s) whose encoding changed '
            f'from {x} on the old machine to {y} on the new one: a database '
            f'of {x} made on the old machine opens there under {y}, and a '
            f'glibc that cannot convert {y} converts no text that is not '
            'ASCII ("ERROR: invalid multibyte character for locale")'
            f'{before}. ' + GCONV + ' ' + codeset_said(d['groups']) + '.')


def use_error_any_db_said(d):
    return (f'!! {FN} give an ERROR {SIDE_WHERE[d["side"]]} in '
            f'{names_count(d["groups"])} locale(s) that databases of an '
            f'encoding not known here may use ({d["why"]}): in such a '
            'database of more than one byte per character, a glibc that '
            'cannot convert the locale\'s own converts no text that is not '
            'ASCII ("ERROR: invalid multibyte character for locale"). '
            + GCONV + ' ' + codeset_said(d['groups']) + '.')


def use_error_one_side_said(d):
    side = d['side']
    other = 'old' if side == 'new' else 'new'
    if d['reason'] == 'refused':
        said = (f' that glibc refused on the {other} machine, where no '
                'database could use them')
    elif d['reason'] == 'absent':
        said = ' that the old machine does not have'
    else:
        said = (f', where it is not known what they do on the {other} '
                f'machine ({d["why"][0]})')
    return (f'!! {FN} give an ERROR on the {side} machine in '
            f'{names_count(d["groups"])} locale(s){said}. In a database of '
            'the locale\'s own encoding, any text that is not ASCII stops '
            'them there with "ERROR: invalid multibyte character for '
            'locale". ' + GCONV + ' ' + codeset_said(d['groups']) + '.')


def use_error_partial_said(d):
    return (f'!! {FN} give an ERROR on part of the text in '
            f'{names_count(d["entries"])} locale(s): in a database of the '
            'locale\'s own encoding, text holding a byte sequence that such a '
            'database accepts and glibc\'s converter of that encoding does '
            'not convert stops them with "ERROR: invalid multibyte character '
            'for locale". ' + entries_said(d['entries'], partial_said) + '.')


def use_wrong_result_said(d):
    return (f'!! {FN} give a wrong result on part of the text in '
            f'{names_count(d["entries"])} locale(s): in a database of more '
            'than one byte per character, glibc\'s converter of the locale\'s '
            'encoding does not turn back into the database\'s bytes the '
            'upper case glibc gives some characters, which upper() and '
            'initcap() read, or their lower case, which lower(), initcap(), '
            'ILIKE, full-text search and pg_trgm read. upper(), lower() and '
            'initcap() do not check that conversion: PostgreSQL 14 to 17 '
            'return empty text or other bytes, which ILIKE then compares, '
            'while full-text search and pg_trgm stop with "ERROR: conversion '
            'from wchar_t to server encoding failed"; on PostgreSQL 18 none '
            'checks it, and the result is not defined (measured: the server '
            'process crashed, "ERROR: pfree called with invalid pointer", or '
            'the text came back unchanged or as other bytes). '
            + entries_said(d['entries'], wrong_said) + '.')


def use_back_changed_said(d):
    return (f'!! {FN} CHANGE on part of the text in '
            f'{names_count(d["entries"])} locale(s): glibc\'s converter of '
            'the locale\'s encoding turns some characters their result can '
            'hold back into other bytes on the new machine than on the old '
            'one. ' + entries_said(d['entries'], changed_said) + '.')


def use_partial_unknown_said(d):
    count = sum(names_count(p['groups']) for p in d['places'])
    return (f'!! {FN}: whether they give an ERROR on part of the text is NOT '
            f'known in {count} locale(s): a file written by an earlier '
            'version of locale_order.py tried one character of their '
            'encoding, and glibc\'s converter can refuse others. '
            + ' '.join(f'{SIDE_WHERE[p["side"]][:1].upper()}'
                       f'{SIDE_WHERE[p["side"]][1:]}: '
                       f'{codeset_said(p["groups"])}.' for p in d['places']))


def use_back_not_checked_said(d):
    count = sum(x['count'] for x in d['encodings'])
    nor = (f', nor, in {d["utf8"]} of UTF-8, whether glibc reads all their '
           'text as it is' if d['utf8'] else '')
    return (f'!! {FN}: whether their result converts back to the '
            f'database\'s bytes is NOT checked in {count} locale(s){nor}: '
            f'{earlier_said(d["side"])}. '
            + '; '.join(f'{x["encoding"]}: {x["count"]} locale(s)'
                        for x in d['encodings']) + '.')


def use_not_checked_said(d):
    count = sum(names_count(x['groups']) for x in d['reasons'])
    return (f'!! {FN} NOT checked in {count} locale(s): '
            + ' '.join(f'{x["why"]}: {codeset_said(x["groups"])}.'
                       for x in d['reasons']))


def ctype_characters_said(d):
    known = d['classified']
    return (f'!! {CTYPE_LINE} CHANGE for {d["count"]} character(s) in '
            f'{d["who"]}: each gets another upper case, lower case or class. '
            'upper(), lower(), initcap(), ILIKE, regular expressions and '
            'full-text search read these rules in a UTF8 database, so they '
            'can give other results there for text that holds one. '
            f'{len(known)} of them the old machine already '
            f'classified{":" if known else "."}')


def ctype_bytes_said(d):
    return (f'!! {CTYPE_LINE} CHANGE for {len(d["bytes"])} byte(s) in '
            f'{d["who"]}. {BYTES_READ_BY}:')


def ctype_not_checked_said(d):
    return (f'!! {CTYPE_LINE} NOT checked in '
            f'{len({x["name"] for x in d["locales"]})} locale(s): '
            + '; '.join(f'{shown(x["name"])} ({machine_said(x["side"])}): '
                        f'{x["why"]}' for x in d['locales']) + '.')


def euc_sequences_said(d):
    return (f'!! {EUC_LINE}: CHANGE for {len(d["sequences"])} byte '
            f'sequence(s) in {d["who"]}: glibc converts each to another '
            'character on the new machine than on the old one, so upper(), '
            'lower(), initcap(), ILIKE and full-text search can give other '
            'results for text that holds one:')


def euc_characters_said(d):
    known = d['classified']
    return (f'!! {EUC_LINE}: CHANGE for {d["count"]} character(s) in '
            f'{d["who"]}: each gets another upper case, lower case or class, '
            'and glibc converts the text of such a database to it alike on '
            'both machines. upper(), lower(), initcap(), ILIKE and full-text '
            'search read these rules there, so they can give other results '
            f'for text that holds one. {len(known)} of them the old machine '
            f'already classified{":" if known else "."}')


def euc_same_said(d):
    return (f'!! {EUC_LINE}: the same in the '
            f'{"other " if d["other"] else ""}{names_count(d["groups"])} '
            'locale(s) compared on both machines: each byte sequence such a '
            'database accepts that glibc converts on both machines it '
            'converts to the same character on both, and none of those '
            "characters' rules change. " + codeset_said(d['groups']) + '.')


def euc_not_checked_said(d):
    names = {n for r in d['reasons'] for n in names_of(r['groups'])}
    return (f'!! {EUC_LINE}: NOT checked in {len(names)} locale(s). '
            + ' '.join(f'{r["why"]} ({SIDE_WHERE[r["side"]]}): '
                       f'{codeset_said(r["groups"])}.' for r in d['reasons']))


def utf8_changed_said(d):
    return (f'!! {UTF8_LINE}: CHANGE for {len(d["sequences"])} byte '
            f'sequence(s) in {d["who"]}: glibc converts each to another '
            'character on the new machine than on the old one, so upper(), '
            'lower(), initcap(), ILIKE and full-text search can give other '
            'results for text that holds one:')


def utf8_one_side_said(d):
    other = 'old' if d['side'] == 'new' else 'new'
    said = (f'the {other.upper()} file did not measure this' if not d['why']
            else f'the {other} machine could not measure this ({d["why"][0]})')
    return (f'!! {UTF8_LINE}: on the {d["side"]} machine glibc reads '
            f'{len(d["sequences"])} byte sequence(s) as another character '
            f'than the one they encode, in {d["who"]}, so upper(), lower(), '
            'initcap(), ILIKE and full-text search can give other results for '
            f'text that holds one; {said}, so whether it changed is not '
            'known:')


# Each kind of `!!` step 11 prints (report_data.KINDS holds what its data
# holds) and the function of its data that writes its sentence.
SAID = {
    'same_build': same_build_said,
    'machines_order_undetermined': machines_order_said,
    'tag_names_no_release': tag_names_no_release_said,
    'version_names_no_release': version_names_no_release_said,
    'tables_disagree': tables_disagree_said,
    'tables_not_compared': tables_not_compared_said,
    'tables_not_used': tables_not_used_said,
    'partly_measured': partly_measured_said,
    'measured_in_part': measured_in_part_said,
    'charmaps_not_checked': charmaps_not_checked_said,
    'charmaps_machine_not_checked': charmaps_machine_said,
    'glibc_refused': glibc_refused_said,
    'not_measured': not_measured_said,
    'not_on_new_machine': not_on_new_machine_said,
    'closing': lambda d: CLOSINGS[d['state']],
    'control_failed': control_failed_said,
    'control_not_checked': control_not_checked_said,
    'money_earlier_format': lambda d: (
        f'!! Decimals of money NOT checked: {earlier_said(d["side"])}.'),
    'money_changed': money_changed_said,
    'money_not_checked': money_not_checked_said,
    'libc_earlier_format': libc_earlier_said,
    'glibc_replaced': glibc_replaced_said,
    'libc_stale': libc_stale_said,
    'libc_other': libc_other_said,
    'libc_not_checked': libc_not_checked_said,
    'libc_no_process': libc_no_process_said,
    'use_earlier_format': lambda d: (
        f'!! {FN} NOT checked: {earlier_said(d["side"])}.'),
    'use_error_new': use_error_new_said,
    'use_error_both': use_error_both_said,
    'use_error_moved': use_error_moved_said,
    'use_error_any_db': use_error_any_db_said,
    'use_error_one_side': use_error_one_side_said,
    'use_error_partial': use_error_partial_said,
    'use_wrong_result': use_wrong_result_said,
    'use_back_changed': use_back_changed_said,
    'use_partial_unknown': use_partial_unknown_said,
    'use_back_not_checked': use_back_not_checked_said,
    'use_not_checked': use_not_checked_said,
    'ctype_earlier_format': lambda d: (
        f'!! {CTYPE_LINE} NOT checked: {earlier_said(d["side"])}.'),
    'ctype_characters_changed': ctype_characters_said,
    'ctype_bytes_changed': ctype_bytes_said,
    'ctype_not_checked': ctype_not_checked_said,
    'euc_sequences_changed': euc_sequences_said,
    'euc_characters_changed': euc_characters_said,
    'euc_same': euc_same_said,
    'euc_ascii_same': lambda d: euc_ascii_said(d, True),
    'euc_not_checked': euc_not_checked_said,
    'utf8_changed': utf8_changed_said,
    'utf8_one_side': utf8_one_side_said,
    'other_encoding': other_encoding_said,
}
# The rows of the characters file the text of a kind points at (rows_said).
USE_ROWS = {'use_error_partial': 'byte sequence',
            'use_wrong_result': 'character', 'use_back_changed': 'character',
            'use_back_not_checked': 'locale'}


class Bang(str):
    """A `!!` of the report with the kind and the data it is written under
    as data (verdicts_stored, report_warnings): its sentence (bang), or its
    whole block (bang_block). A str, so that it prints and joins as the text
    it is."""

    def __new__(cls, text, kind, data):
        s = str.__new__(cls, text)
        s.kind, s.data = kind, data
        return s


def bang(kind, data):
    """The sentence of the `!!` of KIND, printed from its DATA (SAID)."""
    return Bang(SAID[kind](data), kind, data)


class Said(str):
    """A sentence step 11 makes of values and gives among the data of its
    findings, a reason most often: a str, so that it prints and joins as
    the text it is, with VALUES, what the run's database keeps in its place
    (stored_values). report_data makes it again from them with the function
    that made it (encoding_changed, reasons_said, different_strings), or
    that gave table_unfit_text its words (table_unfit_said)."""

    def __new__(cls, text, values):
        s = str.__new__(cls, text)
        s.values = values
        return s


def stored_values(v):
    """V, data, a copy with each sentence made of values (Said) replaced by
    its values, as the run's database keeps it."""
    if isinstance(v, Said):
        return stored_values(v.values)
    if isinstance(v, dict):
        return {k: stored_values(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [stored_values(x) for x in v]
    return v


def encoding_changed(old, new):
    """Why nothing is known of a database made under a locale whose
    encoding is OLD on the old machine and NEW on the new one. Kept: the new
    one; the old one is the locale's (run_store.old_codesets)."""
    return Said(f'its encoding changed from {old} on the old machine to '
                f'{new} on the new one', {'encoding_now': new})


def reasons_said(whys):
    """WHYS, [(why, the machine it is about or None)], as one reason, each
    with its machine, opening with a capital where it opens with the
    locale's encoding. Kept: where one of them is made of values, each one
    in its place; else the text."""
    parts = [w if m is None else f'{w} (on the {m} machine)'
             for w, m in whys]
    text = ' and '.join(parts)
    if text.startswith('its encoding'):
        text = text[:1].upper() + text[1:]
    if not any(isinstance(x, Said) for x in parts):
        return text
    return Said(text, {'reasons': parts})


def different_strings(old, new):
    """Why the orders of a locale measured over different strings on the
    two machines are not compared: OLD and NEW, each (how many strings, its
    encoding). Kept: both counts and the new encoding."""
    return Said(f'measured over different strings on the two machines '
                f'({old[0]:,} as {old[1]}, then {new[0]:,} as {new[1]}), so '
                'the orders cannot be compared',
                {'strings': [old[0], new[0]], 'encoding_now': new[1]})


def ctype_items(kind, d, encoding=None):
    """([an item per line of a list], its tail) of a `!!` on the character
    rules that changed, printed from its data D: each character shown where
    ENCODING, or this process's output, can print it (glyph)."""
    if kind == 'ctype_bytes_changed':
        return [f'byte {x["byte"]}: {x["change"]}' for x in d['bytes']], ''
    if kind == 'euc_sequences_changed':
        return sequences_items(d['sequences'], character, encoding), ''
    if kind in ('utf8_changed', 'utf8_one_side'):
        return sequences_items(d['sequences'], wide, encoding), ''
    other = d['count'] - len(d['classified'])
    tail = {'ctype_characters_changed':
            f'The other {other} it did not classify; a UTF8 database can hold '
            'them too, and they change those results as well.',
            'euc_characters_changed':
            f'The other {other} it did not classify.'}[kind]
    return classified_items(d['classified'], encoding), tail if other else ''


def also_lines(names, postgres):
    """The line of the names PostgreSQL also knows NAMES by, from the
    POSTGRES of a `!!`'s data (postgres_data); none when there is none."""
    also = also_from(names, postgres_entries(postgres))
    return [filled(also, 4, 6)] if also else []


def refused_block(d, printing):
    out = [fill_columns(SAID['glibc_refused'](d), width=78,
                        subsequent_indent='   ', break_on_hyphens=False)]
    by = {}
    for x in d['locales']:
        by.setdefault(x['name'], []).append(x)
    for name, xs in by.items():
        out += [f'  {shown(name)} ({machine_said(x["side"])}): '
                f'{" and ".join(x["categories"])} refused' for x in xs]
        out += also_lines([name], d['postgres'])
    return out


def not_measured_block(d, printing):
    out = [SAID['not_measured'](d)]
    by = {}
    for x in d['locales']:
        by.setdefault(x['name'], []).append(x)
    for name, xs in by.items():
        for x in xs:
            at = ('' if x['reason'] == 'different strings'
                  else f' ({machine_said(x["side"])})')
            out.append(filled(f'{shown(name)}{at}: {x["why"]}', 2, 4))
        out += also_lines([name], d['postgres'])
    return out


def not_on_new_machine_block(d, printing):
    out = [hyphens_wrapped(SAID['not_on_new_machine'](d))]
    for name in d['locales']:
        out += [f'  {shown(name)}'] + also_lines([name], d['postgres'])
    return out


def tables_disagree_block(d, printing):
    return [hyphens_wrapped(SAID['tables_disagree'](d)),
            filled(listed_said(d), 2, 2)]


def tables_not_compared_block(d, printing):
    return [hyphens_wrapped(SAID['tables_not_compared'](d))] + [
        filled(f'{g["why"]}: {len(g["names"]) + g["more"]}: '
               f'{listed_said(g)}', 2, 4) for g in d['groups']]


def partly_measured_block(d, printing):
    return [hyphens_wrapped(SAID['partly_measured'](d)),
            filled(', '.join(f'{shown(x["name"])} ({x["count"]})'
                             for x in d['locales']), 2, 2)]


def measured_in_part_block(d, printing):
    where = printing.characters_to
    out = [hyphens_wrapped(SAID['measured_in_part'](d) + (
        ' Every such sequence is in:' if where else
        ' Pass --characters-to FILE for every such sequence.'))]
    if where:
        out.append(f'  {where}')
    return out + [
        filled(f'{", ".join(map(shown, g["names"]))} ({g["side"]} machine): '
               f'{g["charmap"]} gives a character to {g["count"]} '
               f'sequence(s) not measured{such_as(g["examples"], g["count"])}',
               2, 4) for g in d['groups']]


def charmaps_not_checked_block(d, printing):
    # A reason can name a node file or a charmaps folder: whole_words, so
    # that a path is not cut where it can no longer be copied.
    return whole_words(SAID['charmaps_not_checked'](d), 0, 3) + [
        line for g in d['groups'] for line in whole_words(
            f'{", ".join(map(shown, g["names"]))}: {g["why"]}', 2, 4)]


def ctype_changed_block(kind):
    def block(d, printing):
        items, tail = ctype_items(kind, d, printing.encoding)
        out = wrapped(SAID[kind](d), 0, 3)
        for i, item in enumerate(items):
            out += wrapped(item + (';' if i + 1 < len(items) else '.'), 5, 7)
        return out + (wrapped(tail, 3, 3) if tail else [])
    return block


def hyphens_wrapped(text):
    """The text of a `!!` at 78 columns, its lines breaking at a hyphen
    too."""
    return fill_columns(text, width=78, subsequent_indent='   ')


# The blocks that are more than their sentence, or whose sentence breaks
# otherwise than whole_words breaks it.
BLOCKS = {
    'glibc_refused': refused_block,
    'not_measured': not_measured_block,
    'not_on_new_machine': not_on_new_machine_block,
    'tables_disagree': tables_disagree_block,
    'tables_not_compared': tables_not_compared_block,
    'partly_measured': partly_measured_block,
    'measured_in_part': measured_in_part_block,
    'charmaps_not_checked': charmaps_not_checked_block,
    **{k: ctype_changed_block(k) for k in (
        'ctype_characters_changed', 'ctype_bytes_changed',
        'euc_sequences_changed', 'euc_characters_changed', 'utf8_changed',
        'utf8_one_side')},
    **{k: lambda d, printing, k=k: [hyphens_wrapped(SAID[k](d))] for k in (
        'same_build', 'machines_order_undetermined', 'tag_names_no_release',
        'version_names_no_release', 'tables_not_used', 'closing')},
    **{k: lambda d, printing, k=k: [filled(SAID[k](d))] for k in (
        'control_failed', 'control_not_checked', 'money_earlier_format',
        'money_changed', 'money_not_checked', 'libc_earlier_format',
        'glibc_replaced', 'libc_stale', 'libc_other', 'libc_not_checked',
        'libc_no_process')},
}


def bang_block(kind, data, printing):
    """The `!!` block of KIND as step 11 prints it in its report, whole,
    from its DATA and PRINTING (Printing) alone: the one place that writes
    it. A kind with no lines of its own (BLOCKS) is its sentence, with where
    its rows are where it has some (USE_ROWS), a path in it never cut."""
    if kind in BLOCKS:
        lines = BLOCKS[kind](data, printing)
    else:
        text = SAID[kind](data)
        if kind in USE_ROWS:
            text += ' ' + rows_said(USE_ROWS[kind], printing.characters_to)
        lines = whole_words(text, 0, 3)
    return Bang('\n'.join(lines), kind, data)


def report_blocks(report):
    """[(Bang, block)]: the `!!` blocks of the report's lines, each a
    `!!` line and every line after it that opens with a blank, up to one
    that does not or an empty one, with the Bang its first line was
    printed as. A Bang that does not open a block, or a block whose first
    line is no Bang, is an error: that block would be written under
    another kind, or not at all."""
    lines = []
    for el in report:
        parts = str(el).split('\n')
        if isinstance(el, Bang) and not parts[0].startswith('!!'):
            raise ValueError(f'a {el.kind} block that is not a !! line: '
                             f'{parts[0]!r}')
        lines += [(el if i == 0 and isinstance(el, Bang) else None, p)
                  for i, p in enumerate(parts)]
    out, cur = [], None
    for bang, line in lines:
        if line.startswith('!!'):
            if bang is None:
                raise ValueError(f'a !! block printed with no kind: {line!r}')
            if cur is not None:
                out.append(cur)
            cur = (bang, [line])
        elif cur is not None and line.startswith(' '):
            cur[1].append(line)
        else:
            if cur is not None:
                out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return [(bang, '\n'.join(block)) for bang, block in out]


def report_warnings(blocks, g):
    """Write each block of report_blocks as data (g.record_warning) to the
    file the caller names (glibc_locale_data.WARNINGS_ENV), once the
    report is printed, under its Bang's kind and data: a comparison run by
    hand, with no run's database. Under audit.sh that database gives them
    instead (verdicts_stored)."""
    for bang, text in blocks:
        g.record_warning(bang.kind, bang.data, text)


def text_bangs(items, ctx):
    """The `!!` of findings that hold theirs; a line without `!!` is
    none."""
    return [d['text'] for d in items if isinstance(d['text'], Bang)]


def always_bangs(items, ctx):
    """The `!!` of findings that are always one: a text with no kind
    raises (run_bangs)."""
    return [d['text'] for d in items]


def no_bangs(items, ctx):
    return []


def partly_bangs(items, ctx):
    return [bang('partly_measured', {
        'locales': [{'name': d['name'], 'count': d['count']}
                    for d in items]})]


def partly_rows(d):
    return [([x['name']], [('unchanged only as far as measured', '-',
                            f'{x["count"]} pair(s) of neighbours not '
                            'measured at every level', '-', '-', '-', '-')])
            for x in d['locales']]


def such_as(examples, count):
    """': A, B and C', or ', such as A, B and C', the EXAMPLES, where they
    are the first three of COUNT, more than three."""
    listed = (', '.join(examples[:-1]) + ' and ' + examples[-1]
              if len(examples) > 1 else examples[0])
    return (', such as ' if count > 3 else ': ') + listed


def in_part_groups(lacking):
    """[{'side', 'charmap', 'names', 'sequences'}] of LACKING
    (charmap_findings), the locales of one machine's charmap together, since
    every locale of an encoding reads the same file, with every sequence it
    gives a character that was not measured, as spaced writes it: by side and
    charmap."""
    together = {}
    for name in sorted(lacking):
        for side, charmap, seqs in lacking[name]:
            together.setdefault((side, charmap, tuple(seqs)), []).append(name)
    return [{'side': side, 'charmap': charmap, 'names': names,
             'sequences': [spaced(x) for x in seqs]}
            for (side, charmap, seqs), names in sorted(together.items())]


def in_part_data(groups):
    """The data of the `!!` on the locales measured in part, from GROUPS
    (in_part_groups): how many sequences each has, and its first three."""
    return {'groups': [{'names': g['names'], 'side': g['side'],
                        'charmap': g['charmap'],
                        'count': len(g['sequences']),
                        'examples': g['sequences'][:3]} for g in groups]}


def in_part_bangs(items, ctx):
    return [bang('measured_in_part', in_part_data(items))]


def in_part_rows(groups):
    """The characters file's rows of the locales measured in part, from
    GROUPS (in_part_groups), the old machine's first."""
    rows = {}
    for side in ('old', 'new'):
        for g in groups:
            if g['side'] == side:
                for name in g['names']:
                    rows.setdefault(name, []).append(
                        ('measured in part', '-', f'on the {side} machine '
                         f'{g["charmap"]} gives a character to '
                         f'{len(g["sequences"])} sequence(s) not measured: '
                         + ', '.join(g['sequences']), '-', '-', '-', '-'))
    return [([name], got) for name, got in rows.items()]


def unmeasured_data(d):
    """The lines the report prints of one locale not measured
    (not_measured_block), as data: its
    name, the kind of reason, the side the line
    names (both, old or new), or both for different strings, whose line
    names none, and why it was not measured, whole. An error on a side,
    or else different strings, comes first; then a table of more levels
    than step 11 names, both where both machines' have as many."""
    name, o_, n_ = d['name'], d['old'], d['new']
    before, now = o_.get('error'), n_.get('error')
    if before and before == now:
        out = [{'name': name, 'reason': 'error', 'side': 'both',
                'why': before}]
    elif before or now:
        out = [{'name': name, 'reason': 'error', 'side': side, 'why': error}
               for side, error in (('old', before), ('new', now)) if error]
    elif o_['corpus'] != n_['corpus']:
        out = [{'name': name, 'reason': 'different strings', 'side': 'both',
                'why': different_strings((o_['chars'], o_['codeset']),
                                         (n_['chars'], n_['codeset']))}]
    else:
        out = []
    over = d['levels']
    if len(over) == 2 and over[0][1] == over[1][1]:
        over = [('both', over[0][1])]
    out += [{'name': name, 'reason': 'levels', 'side': side,
             'why': levels_why(k)} for side, k in over]
    if not out:
        raise LookupError(f'{name} is not measured, and no reason says '
                          'why')
    return out


def unmeasured_bangs(items, ctx):
    return [bang('not_measured', {
        'locales': [x for d in items for x in unmeasured_data(d)],
        'postgres': postgres_data([d['name'] for d in items],
                                  ctx['pg_names'], ctx['o'])})]


def unmeasured_rows(d):
    """The characters file's row of each locale not measured, its reasons
    from the data of their `!!` (unmeasured_data)."""
    whys = {}
    for x in d['locales']:
        whys.setdefault(x['name'], []).append(
            'measured over different strings on the two machines'
            if x['reason'] == 'different strings' else
            f'both machines: {x["why"]}' if x['side'] == 'both' else
            f'{x["side"]} machine: {x["why"]}')
    return [([name], [('not measured', '-',
                       '; '.join(why).translate(TEXT_ESCAPES), '-', '-', '-',
                       '-')]) for name, why in whys.items()]


def only_old_bangs(items, ctx):
    # Not measured on the new machine is not measured: a machine missing
    # its language packs would otherwise look like a clean upgrade.
    names = [d['name'] for d in items]
    return [bang('not_on_new_machine', {
        'locales': names,
        'postgres': postgres_data(names, ctx['pg_names'], ctx['o'])})]


def only_old_rows(d):
    return [([name], [('not on the new machine', '-', '-', '-', '-', '-',
                       '-')]) for name in d['locales']]


# kind: the `!!` of the kind, each a Bang, from every finding of the kind at
# once, the kinds in the order the report prints their `!!` (run_bangs).
RUN_KINDS = {
    'warning': always_bangs,
    'tables disagree': tables_disagree_bangs,
    'tables not used': tables_not_used_bangs,
    'control': text_bangs,
    'postgres libc above': text_bangs,
    'tables only': no_bangs,
    'tables not compared': tables_not_compared_bangs,
    'partly': partly_bangs,
    'in part': in_part_bangs,
    'charmaps not checked': always_bangs,
    'refused': refused_bangs,
    'not measured': unmeasured_bangs,
    'not on the new machine': only_old_bangs,
    'money': text_bangs,
    'charmaps checked': text_bangs,
    'postgres libc': text_bangs,
    'postgres use': text_bangs,
    'ctype': text_bangs,
    'other encoding': always_bangs,
    'closing': always_bangs,
}


def run_bangs(found, ctx):
    """[(kind, data)]: every `!!` of the run, from its findings
    (run_findings), in the order the report prints them. A finding of a kind
    RUN_KINDS lacks raises."""
    by_kind = {}
    for kind, d in found:
        if kind not in RUN_KINDS:
            raise LookupError(f'no way to print a finding of kind {kind!r}')
        by_kind.setdefault(kind, []).append(d)
    return [(b.kind, b.data) for kind, bangs in RUN_KINDS.items()
            if kind in by_kind for b in bangs(by_kind[kind], ctx)]


def machine_label(version, build):
    """How a measurement names its machine, of the glibc VERSION and BUILD:
    the build, or the version where it knows no build."""
    return build or version + ' (build unknown)'


def machines_order(machines):
    """glibc_locale_data.order's word for two MACHINES, (version, build) of
    each, the build None where not known: which is the older, by the glibc
    version, and within one version by rpm's own rule for the build."""
    import glibc_locale_data as g
    return g.order(None, *(g.side(None, build=build, version=version)
                           for version, build in machines))[0]


def order_bangs(machines):
    """[`!!`]: the one that two MACHINES (machines_order) alone decide, the
    first step 11 prints: they are of one build, or their order cannot be told;
    none otherwise."""
    order = machines_order(machines)
    if order == 'same':
        return [bang('same_build', {})]
    if order == 'undetermined':
        return [bang('machines_order_undetermined',
                     {'version': machines[0][0]})]
    return []


def tag_version(tag):
    """(2, 28) from the tag 'glibc-2.28'; None when it names no release,
    such as a commit id, or glibc-2.34.9000, which opens 2.35's development
    and is not 2.34."""
    m = re.fullmatch(r'glibc-(\d+)\.(\d+)', tag)
    return (int(m[1]), int(m[2])) if m else None


ALSO = 'also, in PostgreSQL: '

# What the characters file's columns test, before and now hold, and its row
# "pairs changed" (told_apart_rows, moved_rows, probes_rows).
COLUMNS = ('Where the column test holds two strings, a / b, their order '
           'shows the change, and before and now say how a sorts against b '
           'on the old and the new machine (< before it, > after it). A '
           'string written in parts joined by + is those parts in that '
           'order: one of the strings measured and one string of the pair '
           'that measures the level at which the change shows, with the '
           'bytes 01 01 between them that keep them apart; the string of '
           'the pair comes first where that level is compared from the end. '
           'The row pairs changed gives those pairs on each machine, for '
           "letters, accents and case, where the two machines' pairs differ.")


# What before and now hold in the rows whose finding is not a pair of
# strings, each said only where the file has such a row.
COLUMN_WORDS = (
    ('LC_CTYPE changed', 'In a row LC_CTYPE changed, before says whether the '
     "old machine's tables gave the character a case or a class "
     '(classified) or neither (not classified), and is - in a row of a '
     'byte; how says what changes.'),
    ('upper/lower/ILIKE error', 'In a row upper/lower/ILIKE error, before '
     "and now say what glibc's converter does with those bytes on the old "
     'and the new machine: converts, error (it refuses them) or not '
     'measured.'),
    ('upper/lower back error', 'In a row upper/lower back error, before and '
     "now say what glibc's converter does on the old and the new machine "
     'with what how names: turned back into bytes, not turned back, not '
     "read (that machine's converter does not read the character out of "
     "such a database's bytes) or not measured."),
    ('not decided', 'In a row not decided, how says why step 11 could not '
     'decide the pair.'))


def also_rows(names, postgres):
    """The file's row of the other names PostgreSQL knows a group by, as
    the report prints them under a heading, there for every group that
    shares it, from POSTGRES, postgres_data of the old machine's locales;
    none when there is none, as for a label, or a locale only on the new
    machine."""
    also = also_from(names, postgres_entries({
        x: postgres.get(x, NO_POSTGRES) for x in names}))
    if not also:
        return []
    return [('also in PostgreSQL', '-', also[len(ALSO):].translate(TEXT_ESCAPES),
             '-', '-', '-', '-')]


def sql_data(files, not_checked, also):
    """What step 11 says of the SQL files it wrote, as data (sql_drawn),
    which sql_lines prints: FILES, confirm_groups' files, as
    each one's encoding and number of tests, in their order; and NOT_CHECKED,
    confirm_groups' not_checked, as each entry's names, reason and what it is
    about, in their order, and what else PostgreSQL calls those locales: the
    function ALSO, given the names as written there, gives the line the report
    prints, and its words after the constant ALSO go under 'also', left out
    where it gives none. Two entries can give the same reason, so the entries
    are a list. Only for a run given --sql-to: a run that is not writes
    {'state': 'not asked'} (compare)."""
    def entry(names, why, about):
        said = also(names)
        return {'names': list(names), 'why': why, 'about': about,
                **({'also': said[len(ALSO):]} if said else {})}
    return {'state': 'written',
            'files': [{'encoding': encoding, 'tests': tests}
                      for encoding, text, ident, tests in files],
            'not_checked': [entry(*x) for x in not_checked]}


def sql_lines(prefix, sql):
    """What the report says of the SQL files, from SQL (sql_data): each
    one, how to run and read it, and what no file tests, with what else
    PostgreSQL calls those locales; or why none was written."""
    out = []
    if sql['files']:
        out.append('To confirm these changes in PostgreSQL, run each SQL file '
                   'unchanged on both')
        out.append('servers, in a database of its encoding (psql -X -d '
                   'DATABASE -f FILE > old.out')
        out.append('2>&1, and new.out on the new server), and read the two '
                   'outputs with:')
        out.append('  python3 scripts/confirm_sql.py read FILE old.out new.out')
        for f in sql['files']:
            out.append(f'  {f["encoding"]} database, {f["tests"]:,} test(s):')
            out.append(f'    {sql_paths(prefix, f["encoding"])}')
    else:
        out.append('No SQL file written to confirm a change in PostgreSQL: no '
                   'change has a test')
        out.append('that a database can store and use.')
    for g in sql['not_checked']:
        out += wrapped(f'Not checked in PostgreSQL by these files: '
                       f'{", ".join(g["names"])}: {g["why"]}.', 0, 2)
        if 'also' in g:
            out.append(filled(ALSO + g['also'], 4, 6))
    return out


# What the report, the summary and the characters file are
# printed from, and nothing else but the paths the run was given (Printing's
# characters file, --sql-to's prefix): the counts (step11_counts); the locales
# only on the new machine; those whose sort table alone found them unchanged;
# the groups of what changed (named_groups); the checks beside the order
# (check_data) and what is said of the SQL files (sql_data); each `!!`, (kind,
# data), in the order the report prints them; the encoding of the output; and,
# whole, what a `!!` gives in part: every sequence not measured
# (in_part_groups), every locale not compared by its sort table, by its reason,
# and every one they contradict (table_verdicts); and the names PostgreSQL may
# know each locale of the old machine by (postgres_data). The SQL files are
# drawn from it too (sql_drawn), with three more: each machine's glibc version
# and build, old then new; the locales not known to be unchanged, by the
# verdict each has (run_store.UNKNOWN_VERDICTS); and what the files test that
# nothing else here tells (SqlFacts), None where --sql-to was not given. Under
# audit.sh it is read back from the run's database (answer_of); by hand,
# with no database, it is compare's own.
Answer = collections.namedtuple('Answer', [
    'counts', 'only_new', 'tables_only', 'groups', 'checks', 'sql', 'bangs',
    'encoding', 'in_part', 'not_compared', 'disagree', 'postgres',
    'machines', 'unknown', 'sql_facts'])

# Where the report, the summary and the characters file print each `!!`, by
# its kind, the lines without `!!` of a place standing among them (Places).
PLACES = {
    'warning': ('same_build', 'machines_order_undetermined',
                'tag_names_no_release', 'version_names_no_release'),
    'tables disagree': ('tables_disagree',),
    'tables not used': ('tables_not_used',),
    'control': ('control_failed', 'control_not_checked'),
    'tables not compared': ('tables_not_compared',),
    'partly': ('partly_measured',),
    'in part': ('measured_in_part',),
    'charmaps': ('charmaps_machine_not_checked', 'charmaps_not_checked'),
    'refused': ('glibc_refused',),
    'not measured': ('not_measured',),
    'not on the new machine': ('not_on_new_machine',),
    'money': ('money_earlier_format', 'money_changed', 'money_not_checked'),
    'postgres libc': ('libc_earlier_format', 'glibc_replaced', 'libc_stale',
                      'libc_other', 'libc_not_checked', 'libc_no_process'),
    'postgres use': ('use_earlier_format', 'use_error_new', 'use_error_both',
                     'use_error_moved', 'use_error_any_db',
                     'use_error_one_side', 'use_error_partial',
                     'use_wrong_result', 'use_back_changed',
                     'use_partial_unknown', 'use_not_checked',
                     'use_back_not_checked'),
    'ctype': ('ctype_earlier_format', 'ctype_characters_changed',
              'ctype_bytes_changed', 'euc_sequences_changed',
              'euc_characters_changed', 'utf8_changed', 'utf8_one_side',
              'ctype_not_checked', 'euc_same', 'euc_ascii_same',
              'euc_not_checked'),
    'other encoding': ('other_encoding',),
    'closing': ('closing',),
}


class Places:
    """What one output (report_text, summary_text, characters_text) prints of
    ANSWER's `!!` and of its checks, a place at a time (PLACES, 'postgres libc
    above' and 'charmaps checked'): each `!!` a Bang, each line without one a
    str, in their order; the names of 'tables only'; and, with ROWS, the rows
    of 'postgres use rows' and 'ctype rows', which the characters file alone
    holds. A `!!` of a kind with no place raises, and so does one of the
    control, the decimals of money or the PostgreSQL processes that the checks
    give otherwise than the run holds it, and done() where a place was never
    taken: none drops out of one output unseen."""

    def __init__(self, answer, rows=False):
        place_of = {kind: at for at, kinds in PLACES.items()
                    for kind in kinds}
        self.held = {at: [] for at in PLACES}
        for kind, data in answer.bangs:
            if kind not in place_of:
                raise LookupError(f'no way to print a finding of kind '
                                  f'{kind!r}')
            self.held[place_of[kind]].append(bang(kind, data))
        checks = answer.checks
        self.checked('control', control_texts(checks['control']))
        self.checked('money', money_texts(checks['money']))
        libc = libc_texts(checks['postgres_libc'])
        self.checked('postgres libc', [x for x in libc if x[2]]
                     + [x for x in libc if not x[2]])
        above = sum(1 for x in libc if x[2])
        both = self.held['postgres libc']
        self.held['postgres libc above'] = both[:above]
        self.held['postgres libc'] = both[above:]
        if checks['charmaps']['state'] != 'not checked':
            self.held['charmaps checked'] = [charmaps_text(checks['charmaps'])]
        self.held['tables only'] = answer.tables_only
        self.held['postgres use'] = use_said(self.held['postgres use'],
                                             checks['postgres_use'])
        self.held['ctype'] = ctype_said(self.held['ctype'], checks['ctype'])
        if rows:
            self.held['postgres use rows'] = use_rows_of(
                checks['postgres_use'])
            self.held['ctype rows'] = ctype_rows_of(
                [x for x in self.held['ctype'] if isinstance(x, Bang)],
                checks['ctype'])
        self.left = {at for at, said in self.held.items() if said}

    def checked(self, at, texts):
        """The lines of a check, from its data (TEXTS): their `!!` are the
        run's, one by one."""
        said = [x[0] for x in texts]
        got = [(b.kind, b.data) for b in said if isinstance(b, Bang)]
        want = [(b.kind, b.data) for b in self.held[at]]
        if got != want:
            raise LookupError(f'{at}: the checks print {got!r}, the run '
                              f'holds {want!r}')
        self.held[at] = said

    def __call__(self, at):
        self.left.discard(at)
        return self.held.get(at, [])

    def done(self):
        if self.left:
            raise LookupError(f'findings never printed: {sorted(self.left)}')


def use_said(bangs, d):
    """The lines on upper(), lower() and ILIKE in their order: BANGS, the
    run's `!!` on them, and the lines without one, from use_texts' data D:
    on the locales whose text only the new machine converts, after the `!!`
    on a file of an earlier format and on an error on the new machine alone
    (use_error_new) and before every other, and on what converts, the
    last."""
    first = [b for b in bangs if b.kind in ('use_earlier_format',
                                            'use_error_new')]
    return (first + use_back_said(d) + bangs[len(first):]
            + use_converts_said(d))


# The `!!` on what changed in the character rules, each kind with what its
# rows in the characters file are of.
CTYPE_ROWS = {'ctype_characters_changed': 'character',
              'euc_characters_changed': 'character',
              'ctype_bytes_changed': 'byte',
              'euc_sequences_changed': 'byte sequence',
              'utf8_changed': 'byte sequence',
              'utf8_one_side': 'byte sequence'}


def ctype_said(bangs, d):
    """The lines on the character rules in their order: BANGS, the run's
    `!!` on them, and the lines without one, from ctype_texts' data D: what
    changed; where its rows are (Rows); what was the same or not
    compared (ctype_sames); the locales not checked; and those of EUC. With
    a file of an earlier format, its `!!`, then the first two alone."""
    changed = [b for b in bangs if b.kind in CTYPE_ROWS]
    kinds = {CTYPE_ROWS[b.kind] for b in changed}
    where = [Rows(' and '.join(x for x in ('character', 'byte',
                                           'byte sequence') if x in kinds))
             ] if kinds else []

    def of(*names):
        return [b for b in bangs if b.kind in names]
    if d['state'] == 'earlier format':
        return of('ctype_earlier_format') + changed + where
    # A machine whose converter of EUC does not open: the locales the same
    # for ASCII, then those whose other text changes, machine by machine.
    ascii_said = [(b.data['side'], 0, b) for b in of('euc_ascii_same')] + [
        (x['side'], 1, euc_ascii_said(x, False))
        for x in d['euc']['ascii_alone']]
    return (changed + where + [x['text'] for x in ctype_sames(d)]
            + of('ctype_not_checked') + of('euc_same')
            + [text for side, k, text in sorted(ascii_said,
                                                key=lambda x: x[:2])]
            + of('euc_not_checked'))


class Rows(str):
    """What the characters file's rows of a place are of: its line says
    where they are (rows_said)."""


def named_groups(groups, postgres):
    """GROUPS (change_groups) with the names PostgreSQL may know each
    locale by, from POSTGRES, {name: postgres_data's entry}: what the
    report prints them from."""
    return [dict(g, locales={
        x: dict(e, postgres={k: postgres[x][k]
                             for k in ('alias', 'reach', 'spelling')})
        for x, e in g['locales'].items()}) for g in groups]


def change_also(locales):
    """also_from's line for the LOCALES of one change (named_groups)."""
    return also_from(locales, postgres_entries({
        x: dict(e['postgres'], codeset=e['codeset']['old'])
        for x, e in locales.items()}))


def groups_note(groups):
    """The note on how names read (names_note), from the groups: under the
    changes in the report and the summary, at the head of the characters
    file."""
    return names_note(any(
        names_bytes(g['findings']) or g['sort_table'].get('naming', {}).get(
            'others', False) for g in groups), several_named(groups))


def several_named(groups):
    """Whether GROUPS name a string of several code points: a sequence a
    changed sort table names, or a test text read from the sort tables."""
    def several(token):
        return token.startswith('U+') and ' ' in token
    return any(several(t) for g in groups for t in itertools.chain(
        (t for _, t in g['sort_table'].get('naming', {}).get('items', ())),
        (t for x in g['findings'] if x['kind'] == 'told apart'
         and x['compared'] == ['table'] for c in x['chains']
         for t in c['test'].get('text', ()))))


def report_text(answer, printing, sql_to=None):
    """The report, its lines, from ANSWER and PRINTING; SQL_TO, --sql-to's
    prefix, None where it was not given. A `!!` is a Bang, its whole
    block."""
    run, counts = Places(answer), answer.counts

    def said(at, line=filled):
        return [bang_block(x.kind, x.data, printing) if isinstance(x, Bang)
                else line(rows_said(x, printing.characters_to)
                          if isinstance(x, Rows) else x) for x in run(at)]

    def whole(text):
        return '\n'.join(whole_words(text, 0, 3))
    out = []
    for side in ('old', 'new'):
        m = counts['machines'][side]
        out.append(f'{side.capitalize()} machine: {m["label"]}, '
                   f'{m["locales"]} locale(s)')
    for at in ('warning', 'tables disagree', 'tables not used', 'control',
               'postgres libc above'):
        out += said(at)
    out += ['', f'Sort order CHANGED in {counts["changed"]} locale(s):']
    for locales, lines, _, _ in changes_printed(answer.groups, printing):
        out += ['', filled(heading(locales), 2, 2)]
        also = change_also(locales)
        if also:
            out.append(filled(also, 4, 6))
        out += [f'    {line}' for line in lines]
    if answer.groups:
        # The lists above stop at LIST_LIMIT; say where all of it is.
        out.append('')
        if printing.characters_to:
            out += ['Every character, other string and pair found, by '
                    'locale:', f'  {printing.characters_to}']
        else:
            out.append('Pass --characters-to FILE for every character, '
                       'other string and pair found.')
        note = groups_note(answer.groups)
        if note:
            out += wrapped(note, 0, 0)
    if answer.sql['state'] == 'written':
        out += [''] + sql_lines(sql_to, answer.sql)
    out += ['', f'Unchanged: {counts["unchanged"]} locale(s).']
    only = run('tables only')
    if only:
        out += [fill_columns(
            'Unchanged by their sort tables although step 11 could not '
            f'measure them: {len(only)} locale(s). Nothing in '
            'this run checks that the two machines compare them with the '
            'same glibc code:', width=78, subsequent_indent='   '),
            filled(listed_said(listed_data(only)), 2, 2)]
    for at in ('tables not compared', 'partly', 'in part', 'charmaps',
               'refused', 'not measured', 'not on the new machine'):
        out += said(at)
    out.append(f'Only on the new machine: {counts["only_new"]} locale(s).')
    out += [f'  {shown(name)}' for name in answer.only_new]
    out += ['', filled(totals_text(counts), 0, 3)]
    for at in ('money', 'charmaps checked', 'postgres libc'):
        out += said(at)
    out += said('postgres use', whole)
    out += said('ctype', whole)
    out += said('other encoding') + said('closing')
    run.done()
    return out


def summary_text(answer, printing):
    """The report in brief, for the summary audit.sh prints at the end, its
    lines, from ANSWER and PRINTING.

    Every locale is named, and so are the names PostgreSQL knows it by: a
    reader looks a locale up by the name the database uses, and "ko_KR" in a
    UTF-8 database is ko_KR.utf8. What moved is said in one phrase; the
    characters' names and how each pair is told apart are in the report,
    and every one of them in the characters file, named under the changes.
    Every `!!` of the report is here too, some in words of their own
    (BRIEFS), so the summary needs no other copy.
    A locale only on the new machine is named too, with why it changes
    nothing made on the old machine (16.143), on a line of its own: never
    under "NOT known to be unchanged" nor under "sort differently".
    """
    run, counts = Places(answer), answer.counts

    def said(*places):
        return [line for at in places for x in run(at) for line in
                (BRIEFS[x.kind](x.data, printing) if isinstance(x, Bang)
                 and x.kind in BRIEFS else
                 whole_words(rows_said(x, printing.characters_to), 5, 8)
                 if isinstance(x, Rows) else
                 whole_words(x, 5, 8) if at in SUMMARY_WHOLE else
                 wrapped(x, 5, 8))]
    m = counts['machines']
    out = [f'   ({m["old"]["label"]} -> {m["new"]["label"]})']
    out += said('warning', 'tables disagree', 'tables not used', 'control',
                'postgres libc above')
    if answer.groups:
        out.append(f'     {counts["changed"]} locale(s) sort differently:')
        for locales, _, phrase, _ in changes_printed(answer.groups, printing):
            # Wrapped at the same indent, as in the report, so that where the
            # names end and what moved begins is plain.
            out += wrapped(heading(locales), 7, 7)
            out += wrapped(phrase, 9, 11)
            also = change_also(locales)
            if also:
                out += wrapped(also, 9, 11)
        if printing.characters_to:
            # On a line of its own, whole, like every other list audit.sh names.
            out.append('       every character, other string and pair:')
            out.append('         ' + printing.characters_to)
        note = groups_note(answer.groups)
        if note:
            out += wrapped(note, 7, 7)
    else:
        out.append('     no locale measured on both machines sorts differently')
    unknown = counts['refused'] + counts['not_measured'] + counts['only_old']
    if unknown:
        out.append(f'     NOT known to be unchanged: {unknown} locale(s)')
    out += said('refused', 'not measured', 'not on the new machine')
    if answer.only_new:
        # No database or collation of the old machine has a locale it
        # lacks: createdb and initdb check it with setlocale
        # (dbcommands.c:397-405@REL_13_23), a database opens only where it
        # does (postinit.c:399-411), and CREATE COLLATION loads it
        # (collationcmds.c:256-261).
        out += wrapped(f'Only on the new machine: {counts["only_new"]} locale(s), '
                       'which nothing made on the old machine uses: '
                       + ', '.join(map(shown, answer.only_new)), 5, 7)
    out += said('tables not compared')
    only = run('tables only')
    if only:
        out += wrapped('unchanged by their sort tables, which step 11 could '
                       'not cross-check: '
                       + listed_said(listed_data(only)), 5, 8)
    out += said('partly', 'in part', 'charmaps')
    out += wrapped(totals_text(counts), 5, 7)
    out += said('money', 'charmaps checked', 'postgres libc', 'postgres use',
                'ctype', 'other encoding', 'closing')
    run.done()
    return out


def characters_notes(answer, run, printing):
    """The notes under the characters file's rows, from ANSWER and RUN, its
    Places: every `!!` but those of FILE_ROWS, each line of the checks and the
    locales their sort tables alone found unchanged, each whole on one line."""
    out = list(run('warning'))
    if run('tables disagree'):
        out.append('!! step 11 found a change where the sort tables find no '
                   'change of order: ' + ','.join(map(shown, answer.disagree)))
    out += ['!! ' + tables_not_used_text(b.data)
            for b in run('tables not used')]
    only = run('tables only')
    if only:
        out.append('unchanged by their sort tables, which step 11 could not '
                   'cross-check: ' + ','.join(map(shown, only)))
    out += run('control')
    out += [b + ''.join(f' {", ".join(map(shown, g["names"]))} ({g["why"]}).'
                        for g in b.data.get('groups', ()))
            for b in run('charmaps')]
    for at in ('postgres libc above', 'money', 'charmaps checked',
               'postgres libc'):
        out += run(at)
    for x in run('postgres use'):
        of = USE_ROWS.get(x.kind) if isinstance(x, Bang) else None
        out.append(x + (f' Every such {of} is a row of this file.' if of
                        else ''))
    out += [ctype_note(x, printing.encoding) for x in run('ctype')]
    return ['# ' + x.translate(TEXT_ESCAPES)
            for x in out + run('other encoding') + run('closing')]


# The rows the characters file holds of each place of its Places, in the
# order a locale of several holds them: from the `!!` of the place, or from
# what the ANSWER holds whole where that gives it in part.
FILE_ROWS = (
    ('partly', lambda b, answer: partly_rows(b.data)),
    ('in part', lambda b, answer: in_part_rows(answer.in_part)),
    ('tables not compared', lambda b, answer: tables_not_compared_rows(
        answer.not_compared, {
            x for g in answer.groups for x in g['locales']} | {
            x['name'] for kind, d in answer.bangs if kind == 'not_measured'
            for x in d['locales']})),
    ('refused', lambda b, answer: refused_rows(b.data)),
    ('not measured', lambda b, answer: unmeasured_rows(b.data)),
    ('not on the new machine', lambda b, answer: only_old_rows(b.data)))


def note_held(group, rows):
    """ROWS, the characters file's rows of a GROUP of what changed, held to
    the note on how names read that the group calls for (names_bytes,
    several_named): a string they name by its bytes that the note's rule does
    not see, or by several code points otherwise than it says, would leave the
    outputs without the line that explains such names, or with one that
    explains none. Read off the rows: the strings and the
    test of each, but the separator of a test pair, and the probe pairs that
    changed; not the reason the sort tables were not read, whose words can be
    another's; what its sort table names by its bytes, the data mark
    (naming.others)."""
    sep = 'bytes ' + spaced(SEPARATOR)
    in_bytes = several = False
    for kind, chars, how, test, *_ in rows:
        names = [x for half in test.split(' / ') for x in half.split(' + ')
                 if x != sep] + chars.split(', ')
        if kind == 'pairs changed':
            names += re.findall('bytes [0-9A-F]{2}', how)
        if kind != 'sort table changed':
            in_bytes = in_bytes or any(x.startswith('bytes ') for x in names)
        several = several or any(x.startswith('U+') and ' ' in x
                                 for x in names)
    if in_bytes and not names_bytes(group['findings']):
        raise LookupError('a change names a string by its bytes that '
                          'names_bytes does not count')
    if several != several_named([group]):
        raise LookupError('the rows of what changed name a string of several '
                          f'code points: {several}; the note says otherwise')


def characters_text(answer, printing):
    """The characters file, its lines, from ANSWER and PRINTING: every
    string and pair of what changed, nothing cut at LIST_LIMIT, in rows (a run
    of strings, or a chain of neighbours, is one) under its locales or the
    label of their group; the locales NOT known to be unchanged, and those
    unchanged only as far as measured, with rows of their own, so that the
    file does not read them as unchanged; and, as notes under the rows, what
    characters_notes gives. The last line counts what is above it, so that a
    file cut short says so by itself."""
    run = Places(answer, rows=True)
    rows = [(sorted(g['locales']), change_rows(g, printing))
            for g in answer.groups]
    for g, (_, found) in zip(answer.groups, rows):
        note_held(g, found)
    for at, of in FILE_ROWS:
        rows += [x for b in run(at) for x in of(b, answer)]
    rows += run('postgres use rows') + run('ctype rows')
    notes = characters_notes(answer, run, printing)
    run.done()
    # One group per set of names: a locale can have rows of several findings
    # (unchanged only as far as measured, and an error of upper() beside it),
    # and they are read as one group, which closes with the names PostgreSQL
    # gives it: a reader looks a locale up by the name the database uses.
    merged = {}
    for names, found in rows:
        merged.setdefault(tuple(names), []).extend(found)
    groups = sorted((list(names), found + also_rows(names, answer.postgres))
                    for names, found in merged.items())
    kinds = {row[0] for _, found in groups for row in found}
    old, new = (answer.counts['machines'][x]['label'] for x in ('old', 'new'))
    note = groups_note(answer.groups)
    out = ['# ' + ' '.join(
        [f'Step 11, {old} -> {new}: every character, other string and pair '
         'found, by locale.'] + ([note] if note else []) + [COLUMNS]
        + [words for kind, words in COLUMN_WORDS if kind in kinds]),
        'locales\tfinding\tcharacters\thow\ttest\tbefore\tnow\tmeasured']
    for names, found in groups:
        label = ','.join(shown(x).translate(TSV_ESCAPES) for x in names)
        out += [label + '\t' + '\t'.join(row) for row in found]
    count = len(out) - 2
    return out + notes + [f'# end: {len(groups)} locale group(s), {count} '
                          'row(s)']


# The places whose lines the summary never cuts inside a word, but for those
# BRIEFS cuts its own way: a path stays whole.
SUMMARY_WHOLE = ('postgres use', 'ctype', 'other encoding')


def disagree_brief(d, printing):
    return wrapped('!! Step 11 found a change where the sort tables find no '
                   'change of order, '
                   'so the two machines compare with different glibc code and '
                   'no locale is unchanged by its table alone: '
                   f'{listed_said(d)}', 5, 8)


def not_compared_brief(d, printing):
    counts = [len(g['names']) + g['more'] for g in d['groups']]
    out = wrapped(f'!! Not compared by their sort tables: {sum(counts)} '
                  'locale(s); '
                  'each keeps step 11\'s verdict, and an unchanged one is '
                  'unchanged only as far as step 11 measured:', 5, 8)
    for g, n in zip(d['groups'], counts):
        out += wrapped(f'{g["why"]}: {n}: {listed_said(g)}', 7, 9)
    return out


def partly_brief(d, printing):
    return wrapped('!! Unchanged only as far as measured, because how some '
                   'of their neighbours are told apart was not measured at '
                   'every level: '
                   + ', '.join(shown(x['name']) for x in d['locales']), 5, 8)


def in_part_brief(d, printing):
    names = sorted({x for g in d['groups'] for x in g['names']})
    return wrapped('!! Measured in part, because the machine\'s character set '
                   'gives a character to byte sequences not measured: '
                   + ', '.join(map(shown, names)), 5, 8)


def charmaps_brief(d, printing):
    return whole_words(SAID['charmaps_not_checked'](d) + ''.join(
        f' {", ".join(map(shown, g["names"]))} ({g["why"]}).'
        for g in d['groups']), 5, 8)


def charmaps_machine_brief(d, printing):
    # Of a whole machine: it names no locale.
    return whole_words(SAID['charmaps_machine_not_checked'](d), 5, 8)


def unknown_brief(text, names, postgres):
    """TEXT and the locales it is of, and what else PostgreSQL calls them,
    under "NOT known to be unchanged"."""
    also = also_from(names, postgres_entries(postgres))
    return (wrapped(text + ', '.join(map(shown, names)), 7, 9)
            + (wrapped(also, 9, 11) if also else []))


def refused_brief(d, printing):
    sides = {}
    for x in d['locales']:
        sides.setdefault(x['name'], set()).add(x['side'])
    out = []
    for where, of in (('both machines', ({'both'}, {'old', 'new'})),
                      ('the old machine', ({'old'},)),
                      ('the new machine', ({'new'},))):
        names = [name for name, got in sides.items() if got in of]
        if names:
            out += unknown_brief(f'refused by glibc on {where}, so a database '
                                 'that uses one does not open there: ',
                                 names, d['postgres'])
    return out


def not_measured_brief(d, printing):
    return unknown_brief('could not be measured: ', list(dict.fromkeys(
        x['name'] for x in d['locales'])), d['postgres'])


def not_on_new_brief(d, printing):
    return unknown_brief('not on the new machine, so a database or collation '
                         'that uses one cannot use it there: ', d['locales'],
                         d['postgres'])


def use_rows_brief(kind):
    def brief(d, printing):
        return whole_words(SAID[kind](d) + ' ' + rows_said(
            USE_ROWS[kind], printing.characters_to), 5, 8)
    return brief


def ctype_changed_brief(kind):
    def brief(d, printing):
        items, tail = ctype_items(kind, d, printing.encoding)
        out = wrapped(SAID[kind](d), 5, 8)
        for i, item in enumerate(items):
            out += wrapped(item + (';' if i + 1 < len(items) else '.'), 10, 12)
        return out + (wrapped(tail, 8, 8) if tail else [])
    return brief


# What the summary prints of the kinds of `!!` it words or cuts its own way,
# from their data; every other kind's is its sentence.
BRIEFS = {
    'tables_disagree': disagree_brief,
    'tables_not_compared': not_compared_brief,
    'partly_measured': partly_brief,
    'measured_in_part': in_part_brief,
    'charmaps_not_checked': charmaps_brief,
    'charmaps_machine_not_checked': charmaps_machine_brief,
    'glibc_refused': refused_brief,
    'not_measured': not_measured_brief,
    'not_on_new_machine': not_on_new_brief,
    **{kind: use_rows_brief(kind) for kind in USE_ROWS},
    **{kind: ctype_changed_brief(kind) for kind in CTYPE_ROWS},
}


# Why a machine's character sets are not checked against what it measured
# when --compare is given no charmaps for it (charmap_check).
ALONE = ("the measurement came without its machine's charmaps; only the file "
         "scripts/locale_order.py --extract writes holds them")
ALONE_BOTH = ("neither measurement came with its machine's charmaps; only the "
              "file scripts/locale_order.py --extract writes holds them")
# What a charmap the old machine lacks does to the names (Names): added to
# the old machine's line that gives the reason, for the whole machine or
# for its locales (charmap_findings).
NAMED_BY_BYTES_MACHINE = (" Without them, the strings of the old machine's "
                          "locales of an encoding other than UTF-8 are named "
                          "by their bytes.")
NAMED_BY_BYTES_LOCALES = ("; the strings of those of an encoding other than "
                          "UTF-8 are named by their bytes")
# The end of the machine's line where some locale other than C and POSIX
# is unchanged by its sort table, which needs no charmap (charmap_findings).
UNLESS_BY_TABLE = ', unless its sort table found it unchanged.'


class MachineCharmaps:
    """One machine's charmaps as step 11 reads them, for the check of what
    it measured (charmap_check), for the names of the strings it
    measured (Names) and for their bytes in the SQL files (SqlWork): ('dir',
    the folder --unpack laid them out in) or ('why', the reason the machine has
    none). Each charmap is read once.

    A locale's charmap is the file whose <code_set_name> is the codeset
    measured for it, by the rule step 2 traces a machine's builds with
    (node_charmaps.charmap_of): one file declares it, and no file read in
    part could, or no file is known. localedef stores that name as the
    locale's codeset (ld-ctype.c:445@2.28)."""

    def __init__(self, charmaps):
        import node_charmaps as nc
        kind, value = charmaps
        self.why, self.cms, self.certain, self.loose = None, None, {}, {}
        self.read, self.tables = {}, {}
        if kind == 'why':
            self.why = value
            return
        try:
            self.cms = nc.CharmapsDir(value)
            self.certain, self.loose = self.cms.codesets()
        except nc.Unusable as e:
            self.why = f'its charmaps cannot be read: {e}'

    def charmap(self, codeset):
        """(the charmap of a locale of CODESET, None), or (None, why not)."""
        import node_charmaps as nc
        charmap, files = nc.charmap_of(self.certain, self.loose, codeset)
        if charmap is not None:
            return charmap, None
        if files:
            sure = [f for f in files if f in self.certain.get(codeset, ())]
            maybe = [f for f in files if f not in sure]
            said = ([f'is declared by {", ".join(sure)}'] if sure else []) + (
                [f'could be declared by {", ".join(maybe)}, whose start this '
                 'does not read whole,'] if maybe else [])
            return None, (f'its encoding, {codeset}, {" and ".join(said)} '
                          'on the machine')
        return None, ('no charmap on the machine declares its encoding, '
                      f'{codeset}')

    def parsed(self, charmap):
        """collation_keys.read_charmap's Charmap, or why it was not read."""
        if charmap not in self.read:
            import collation_keys as ck
            import node_charmaps as nc
            try:
                self.read[charmap] = ck.read_charmap(self.cms.text(charmap),
                                                     charmap)
            except (ck.Unsettled, nc.Unusable) as e:
                self.read[charmap] = (f'its charmap on the machine, {charmap}, '
                                      f'cannot be read whole: {e}')
        return self.read[charmap]

    def table(self, codeset):
        """({bytes: code point}, None) of the charmap of a locale of
        CODESET, or (None, why there is none). Each single line's bytes and
        each member of each range; where a code point is defined twice the
        first line wins, as in glibc's name table ("All later definitions
        are simply discarded", charmap.c:983-986@2.39), and bytes that two
        code points claim name neither."""
        if self.why is not None:
            return None, self.why
        if codeset not in self.tables:
            charmap, why = self.charmap(codeset)
            cm = self.parsed(charmap) if why is None else None
            if isinstance(cm, str):
                why = cm
            if why is not None:
                self.tables[codeset] = None, why
            else:
                out, twice = {}, set()
                for cp, k in cm.singles.items():
                    b = bytes(int(h, 16) for h in k.split('/x')[1:])
                    if out.get(b, cp) != cp:
                        twice.add(b)
                    out[b] = cp
                for lo, hi, first, size in cm.ranges:
                    for k in range(hi - lo + 1):
                        b = (first + k).to_bytes(size, 'big')
                        if out.get(b, lo + k) != lo + k:
                            twice.add(b)
                        out[b] = lo + k
                for b in twice:
                    del out[b]
                self.tables[codeset] = out, None
        return self.tables[codeset]


def charmap_table(charmaps, codeset):
    """The table Names reads a locale of CODESET with: the MachineCharmaps
    CHARMAPS's for an encoding other than UTF-8, None for UTF-8, which
    glibc decodes by rule, and None where there is none (named by bytes,
    and the reason said by charmap_findings)."""
    if charmaps is None or codeset == 'UTF-8':
        return None
    return charmaps.table(codeset)[0]


def charmap_check(data, charmaps):
    """What a machine's charmaps give a character that its measurement does
    not hold: ({locale: [(charmap, [sequence])]}, {locale: why it was not
    checked}, why the machine was not checked at all, or None).

    charmaps is a MachineCharmaps, or what one is made of. A locale's
    charmap (MachineCharmaps.charmap) is read with
    collation_keys.read_charmap: one that gives a character to a sequence
    the locale's list of strings lacks makes it measured in part.
    stored_strings() builds the lists from the charmaps of glibc 2.28, 2.34
    and 2.39, and a distro patches the charmaps it ships (RHEL 8 and 9 carry
    the GB18030 of 2.39). A sequence holding NUL is left out: neither a C
    string nor a PostgreSQL text value holds it. C and POSIX are glibc's
    built-in locale, which no charmap builds (node_charmaps.BUILTIN).
    """
    import collation_keys as ck
    import node_charmaps as nc
    m = (charmaps if isinstance(charmaps, MachineCharmaps)
         else MachineCharmaps(charmaps))
    if m.why is not None:
        return {}, {}, m.why
    by_list = {}
    for name, r in sorted(data['locales'].items()):
        if name not in nc.BUILTIN and 'error' not in r:
            by_list.setdefault((r['codeset'], r['corpus']), []).append(name)
    lacking, unchecked, seqs = {}, {}, {}
    for (codeset, corpus), names in sorted(by_list.items()):
        charmap, why = m.charmap(codeset)
        cm = m.parsed(charmap) if why is None else None
        if isinstance(cm, str):
            why = cm
        if why is not None:
            unchecked.update((n, why) for n in names)
            continue
        if charmap not in seqs:
            seqs[charmap] = sorted(s for s in ck.sequences(cm)
                                   if b'\0' not in s)
        have = frozenset(strings_of(data, corpus)[0])
        missing = [s for s in seqs[charmap] if s not in have]
        if missing:
            for n in names:
                lacking.setdefault(n, []).append((charmap, missing))
    return lacking, unchecked, None


def charmap_findings(old, new, charmaps, compared, firm=(), named=()):
    """({locale: [(side, charmap, [sequence])]}, [(kind, data)]): what
    charmap_check finds on each machine for the locales compared, as the
    findings 'in part' and 'charmaps not checked'. A machine not checked at
    all is said first, once for both when neither measurement came with
    its charmaps. Where both machines were checked whole and neither gives a
    character to a sequence the strings lack, 'charmaps checked' says so,
    with how many locales it covers, as the money line does: a check that
    finds nothing is not a check that did not run. FIRM are the locales
    unchanged by their sort tables, which need no such check: the table
    decides for every string, and the 'charmaps checked' line, when there
    is one, says how many those are, C and POSIX aside (no charmap builds
    them). CHARMAPS: each machine's MachineCharmaps, or what one is made
    of.

    NAMED: the changed locales of an encoding other than UTF-8 the old
    machine's charmaps cannot name (charmap_table): their strings are named
    by their bytes, and the old machine's line that gives the reason, for
    the machine or for each locale, says so; every one of them is listed
    there, compared or not, since the reason no table names them is the
    reason the check did not run (MachineCharmaps)."""
    import node_charmaps as nc
    other = sum(1 for name in firm if name not in nc.BUILTIN)
    named = set(named)
    # C and POSIX are glibc's built-in locale: neither count holds them.
    builtin = [x for x in nc.BUILTIN if x in firm or x in compared]
    if not compared and other and not named:
        data = {'state': 'not needed', 'by_table': other, 'builtin': builtin}
        return {}, [('charmaps checked', {'text': charmaps_text(data),
                                          'warning': False, 'data': data})]
    lacking, found, whole = {}, [], []
    for side, data, how in (('old', old, charmaps[0]), ('new', new, charmaps[1])):
        if not isinstance(how, MachineCharmaps):
            how = MachineCharmaps(how)
        lacks, cannot, why = charmap_check(data, how)
        for name in compared:
            for charmap, seqs in lacks.get(name, ()):
                lacking.setdefault(name, []).append((side, charmap, seqs))
        if why is not None:
            whole.append((side, why))
        listed = set(compared) | (named if side == 'old' else set())
        by_why = {}
        for name in sorted(listed):
            if name in cannot:
                by_why.setdefault(cannot[name], []).append(name)
            elif name in named and side == 'old' and why is None:
                # Not measured, so charmap_check read no list for it: the
                # reason is the table's (the same rule).
                by_why.setdefault(
                    how.table(old['locales'][name].get('codeset'))[1],
                    []).append(name)
        if by_why:
            bytes_too = side == 'old' and any(
                name in named for names in by_why.values() for name in names)
            groups = sorted((names, why) for why, names in by_why.items())
            found.append(('charmaps not checked', {
                'text': bang('charmaps_not_checked', {
                    'side': side, 'named_by_bytes': bytes_too,
                    'groups': [{'names': names, 'why': why}
                               for names, why in groups]})}))
    if [why for side, why in whole] == [ALONE, ALONE]:
        whole = [('either', ALONE_BOTH)]
    # A reason given with --old-no-charmaps can end its own sentence.
    found[:0] = [('charmaps not checked', {
        'text': bang('charmaps_machine_not_checked', {
            'side': side, 'why': why.rstrip('.'),
            'named_by_bytes': bool(named) and side != 'new',
            'tables_decide': bool(other)})})
        for side, why in whole]
    found += [('in part', g) for g in in_part_groups(lacking)]
    if not found:
        data = {'state': 'checked',
                'checked': sum(1 for name in compared
                               if name not in nc.BUILTIN),
                'by_table': other, 'builtin': builtin}
        found.append(('charmaps checked', {'text': charmaps_text(data),
                                           'warning': False, 'data': data}))
    return lacking, found


def charmaps_text(d):
    """The line without `!!` on the character sets, from its data: how
    many locales were checked (where the check ran), how many the sort
    tables decided, and C and POSIX aside where they are among them."""
    if d['state'] not in ('checked', 'not needed') or \
            d['builtin'] not in ([], ['C'], ['POSIX'], ['C', 'POSIX']):
        raise ValueError(f'no line on the character sets for {d!r}')
    b = d['builtin']
    aside = (f' {" and ".join(b)} {"is" if len(b) == 1 else "are"} not '
             f'counted: {"it is" if len(b) == 1 else "they are"} built into '
             'glibc, from no charmap.' if b else '')
    if d['state'] == 'not needed':
        return ('Character sets: not checked, and not needed: the '
                f'{d["by_table"]} locale(s) found unchanged were found so by '
                'their sort tables, which decide for every string.' + aside)
    if d['by_table']:
        return ('Character sets: every byte sequence that each machine\'s '
                'charmaps give a character is among the strings measured, '
                f'in the {d["checked"]} locale(s) checked. The '
                f'{d["by_table"]} locale(s) unchanged by their sort tables '
                'need no such check: the table decides for every string.'
                + aside)
    return ('Character sets: every byte sequence that each machine\'s '
            'charmaps give a character, in the '
            f'{d["checked"]} locale(s) compared, is among the strings '
            'measured.' + aside)


def charmaps_data(found):
    """The data of the line without `!!` on the character sets, from
    charmap_findings' findings: its own, or 'not checked' where it is not
    printed, which a `!!` on the character sets says instead."""
    got = [d['data'] for kind, d in found if kind == 'charmaps checked']
    return got[0] if got else {'state': 'not checked'}


def stores(piece, codeset):
    """Whether a database of the encoding PostgreSQL gives a locale of
    codeset stores piece, a string step 11 measured, a probe's pair or
    SEPARATOR, as stored_strings() decides what a database holds: UTF-8,
    the UTF-8 of a scalar value (not the lone bytes 80 to FF nor
    CHARMAP_ONLY's sequences, which step 11 measures too); EUC-JP, EUC-KR,
    GB2312 and EUC-TW, accepted_sequences(); another encoding PostgreSQL
    imports a collation of is of one byte, every byte but NUL, which no
    measured string holds. None for an encoding it imports none of
    (postgres_reach), and for a spelling of a database encoding of more
    than one byte other than those five, which this does not read."""
    if codeset == 'UTF-8':
        try:
            piece.decode('utf-8')
        except UnicodeDecodeError:
            return False
        return b'\0' not in piece
    if postgres_reach(codeset) != 'imported':
        return None
    if codeset in EUC_CODESETS:
        return piece == SEPARATOR or piece in accepted_set(codeset)
    if codeset.upper() in postgres_codesets()[2]:
        return None
    return b'\0' not in piece


def ascii_name(name):
    """A locale name as ASCII, for a SQL file: as it is, or quoted with
    escapes."""
    return name if name.isascii() else json.dumps(shown(name))


def also_of_written(names, entries):
    """also_from of the locales an entry of confirm_groups' not_checked
    names, written as ascii_name writes them, from ENTRIES, postgres_of's of
    the old machine's locales; None where it names none of them (the character
    rules of every locale)."""
    written = {ascii_name(x): x for x in entries}
    known = [written[x] for x in names if x in written]
    return also_from(known, entries) if known else None


def token_bytes(token, raw=None):
    """The bytes of a string the data name by its code points or its bytes
    (string_token, text_token, probe_token), in UTF-8, or, where RAW is given,
    of its characters as RAW gives each: 'bytes 80' is 80."""
    if token.startswith('bytes '):
        return bytes.fromhex(token[len('bytes '):])
    if raw is None:
        return ''.join(chr(code_point(c))
                       for c in token.split(' ')).encode('utf-8')
    return b''.join(raw(c) for c in token.split(' '))


# What the SQL files test and nothing else of an Answer tells (SqlWork works
# it out, and the run's database keeps it): tests, {a group of what changed:
# the tests its sort table gives (TableNaming.tests), [(a, b, how a sorts
# against b on the old machine)]}, in the order of the file; raw, {(an encoding
# other than UTF-8, a character): its bytes there, on the old machine}; and
# initcap, {(a group of the character rules, a character): (old answer, new
# answer)}, where they differ, under the locale the UTF8 file asks them of
# (confirm_groups). Each group by its place in its list, each string named as
# the data name it.
SqlFacts = collections.namedtuple('SqlFacts', ['tests', 'raw', 'initcap'])


class SqlWork:
    """What a drawing of the SQL files (sql_drawn) asks beside the Answer,
    each answer kept (facts): the tests of
    a group's sort table, from NAMING (TableNaming); a character's bytes, from
    the old machine's CHARMAPS (MachineCharmaps); and initcap()'s answers, from
    the wide tables of the locale asked of, which MODEL (TextModel) gives."""

    def __init__(self, naming, charmaps, model):
        self.naming, self.charmaps, self.model = naming, charmaps, model
        self.facts, self.encoded = SqlFacts({}, {}, {}), {}

    def tests(self, k, names):
        got = []
        for *pair, before, now in self.naming.tests(names[0]):
            a, b = (' '.join(f'U+{ord(c):04X}' for c in x.decode('utf-8'))
                    for x in pair)
            if before == now:
                raise ValueError(f'a test pair the two machines do not '
                                 f'answer apart: {a}, {b}')
            got.append((a, b, before))
        self.facts.tests[k] = got
        return got

    def raw(self, codeset, char):
        """No two sequences of a table (MachineCharmaps.table) give one
        character: read_charmap keeps one sequence for each."""
        if codeset not in self.encoded:
            self.encoded[codeset] = {c: b for b, c in charmap_table(
                self.charmaps, codeset).items()}
        got = self.encoded[codeset][code_point(char)]
        self.facts.raw[codeset, char] = 'bytes ' + spaced(got)
        return got

    def initcap(self, k, name, changes):
        old, new = self.model.machines
        got = initcap_answers(old.data['ctype'], old.rule(name)[0][0],
                              new.data['ctype'], new.rule(name)[0][0],
                              [c for x in changes for c in x['chars']])
        self.facts.initcap.update({(k, c): v for c, v in got.items()})
        return got


class SqlKept:
    """SqlWork's answers again, from FACTS (SqlFacts). A character whose bytes
    they do not hold raises; a group with no test, or a character of one with
    no answer of initcap(), is one SqlWork found none for."""

    def __init__(self, facts):
        self.facts = facts

    def tests(self, k, names):
        return self.facts.tests.get(k, [])

    def raw(self, codeset, char):
        if (codeset, char) not in self.facts.raw:
            raise LookupError(f'the bytes of {char} in {codeset} are not '
                              'among those kept')
        return token_bytes(self.facts.raw[codeset, char])

    def initcap(self, k, name, changes):
        return {c: self.facts.initcap[k, c] for x in changes
                for c in x['chars'] if (k, c) in self.facts.initcap}


def group_tests(k, group, facts):
    """What one group of what changed, GROUP, the K-th (change_groups), gives
    the SQL files: what each of its findings gives (LOCALE_KINDS), then its
    sort table: a test for each string of several characters it names that
    FACTS (SqlWork, SqlKept) gives one for, how many of the other sequences it
    names, one by one (a run of the characters file is several), and, where
    step 11 did not find the change, what the table's line says."""
    items = [i for x in group['findings']
             for i in printer(LOCALE_KINDS, x['kind'], SQL)(x)]
    table = group['sort_table']
    if table['state'] != 'changed':
        return items
    naming = table.get('naming', {})
    if naming.get('state') == 'named':
        tests = facts.tests(k, sorted(group['locales']))
        items += [('test', (a,), (b,), sign, '>' if sign == '<' else '<',
                   'table') for a, b, sign in tests]
        untested = sum(naming['counts'].values()) - len(tests)
        if untested:
            items.append(('untested', untested, 'sequence(s) its '
                          'compiled sort table names as changed, which '
                          'no test here takes one by one'))
    if table['step11'] != 'changed':
        items.append(('untested', None, table_change_lines(table)[2]))
    return items


def ctype_not_tested(ctype, bangs):
    """Why no SQL file tests the character rules of any locale, from CTYPE
    (ctype_texts' data) and the run's BANGS; None where one can."""
    if ctype['state'] == 'earlier format':
        side, = [d['side'] for kind, d in bangs
                 if kind == 'ctype_earlier_format']
        return earlier_said(side)
    if 'utf8' not in ctype['lines'].values():
        return 'no locale a UTF8 database can use was compared'
    return None


def sql_drawn(answer, facts):
    """([(encoding, text, id, tests)], what the report says of them
    (sql_data)): the SQL files of --sql-to, drawn from ANSWER (Answer), but for
    its sql and sql_facts, and from FACTS, which gives what it does not tell:
    SqlWork, from which compare draws them first, or SqlKept of the Answer's
    sql_facts, from which report_data draws them of the run's database."""
    entries = postgres_entries(answer.postgres)
    ctype = answer.checks['ctype']
    codesets = [min(g['locales'].items())[1]['codeset']['old']
                for g in answer.groups]
    files, not_checked = confirm_groups(
        [(sorted(g['locales']), None if codeset == 'unknown' else codeset,
          group_tests(k, g, facts))
         for k, (g, codeset) in enumerate(zip(answer.groups, codesets))],
        {x: alias for x, (_, alias, _, _) in entries.items()},
        answer.machines, answer.unknown, ctype,
        ctype_not_tested(ctype, answer.bangs), facts)
    return files, sql_data(files, not_checked,
                           lambda names: also_of_written(names, entries))


def confirm_groups(groups, aliases, machines, unknown, ctype, why_none,
                   facts):
    """The SQL files of --sql-to: ([(encoding, text, id, tests)], not
    checked), from groups [(locales measured alike, their encoding,
    group_tests' items)], UNKNOWN (Answer's), ctype, ctype_texts' data,
    and WHY_NONE, ctype_not_tested's answer, with FACTS (SqlWork,
    SqlKept) for the bytes of a character and initcap()'s answers, and
    MACHINES, (version, build) of the old and the new one. Not checked is
    [(names, why, about)], about what the entry is: 'order', a group of GROUPS
    whose order no file tests, its names as ascii_name writes them;
    'ctype', the character rules (LC_CTYPE) of some locales or of every
    one; 'unknown', locales of UNKNOWN.

    A group goes to the file of the database encoding PostgreSQL gives its
    encoding, under every name a database of that encoding knows it by: the
    names `locale -a` gives (pg_import_system_collations imports those of
    ASCII) and their aliases (ALIASES, {locale: its alias or None}). Only the
    pairs both of whose strings that database stores are tested, and the others
    counted. A group in no file (in_a_file says why) is named by every file,
    and by the report. So is every locale of UNKNOWN, with its reason: those
    step 11 could not measure, glibc refuses, or the new machine lacks,
    which are not known to be unchanged and have no pair. An encoding with
    no test gets no file, so that no file reads as "0 of 0". Every locale
    given is in a file or among what none checks (all_said).

    The characters whose rules (LC_CTYPE) change go to the UTF8 file, one
    group of locales with the same changes at a time, under one of its
    locales that no group of sort tests of the file checks
    (ctype_collation): every answer of ctype_tests, initcap()'s from that
    locale's own tables. The other locales of the group are counted, not
    run one by one: step 11 found the same changes in each (Pablo,
    2026-11-06: 25,531 rows under each of 631 names would be 16 million).
    No other file tests character rules, and each says so."""
    import confirm_sql
    import collation_keys
    import run_store as rs
    heads = []
    for version, build in machines:
        m = re.fullmatch(r'glibc (\d+\.\d+(?:\.\d+)?)', version)
        heads.append({'label': machine_label(version, build),
                      'version': m.group(1) if m else None})
    by_encoding = {}
    not_checked = [([ascii_name(x) for x in unknown[verdict]], why, 'unknown')
                   for why, verdict in rs.UNKNOWN_VERDICTS.items()
                   if unknown[verdict]]
    def in_a_file(names, codeset, items):
        """(encoding, the group's entry of that file) where the group of
        locales NAMES is tested in a file; else (why not, None)."""
        shown_names = [ascii_name(x) for x in names]
        untested = [(count, why) for kind, count, why in
                    (x for x in items if x[0] == 'untested')]
        tests = [x[1:] for x in items if x[0] == 'test']
        reach = postgres_reach(codeset) if codeset else None
        if reach != 'imported':
            return {
                None: 'its encoding is not known',
                'anywhere': f'PostgreSQL imports no collation of its '
                            f'encoding, {codeset}',
                'superuser': f'PostgreSQL allows its encoding, {codeset}, '
                             'only on the client and imports no collation of '
                             'it'}[reach], None
        encoding = collation_keys.SERVER_ENCODINGS[codeset.upper()]
        collations = set()
        for name in names:
            for x in (name, aliases.get(name)):
                if x and x.isascii() and confirm_sql.SAFE_NAME.fullmatch(x):
                    collations.add(x)
        kept, unstorable, undecided = [], 0, False
        raw = (None if codeset == 'UTF-8' else
               lambda char: facts.raw(codeset, char))
        for a, b, so, sn, measured in tests:
            a, b = ([token_bytes(x, raw) for x in parts] for parts in (a, b))
            held = [stores(x, codeset) for x in a + b]
            if None in held:
                undecided = True
            elif all(held):
                kept.append((b''.join(a), b''.join(b), so, sn, measured))
            else:
                unstorable += 1
        if undecided:
            return ('which strings a database of its encoding, '
                    f'{encoding}, stores is not known here'), None
        if not collations:
            return 'no name of it can be written into a SQL file', None
        if not kept:
            why = (f'none of its {unstorable:,} test pair(s) can be stored in '
                   f'a {encoding} database' if unstorable else
                   'no test pair was found for its change')
            return why + ''.join(
                f'; {count:,} {what}' if count is not None else f'; {what}'
                for count, what in untested), None
        return encoding, {
            'locales': shown_names, 'collations': sorted(collations),
            'tests': kept, 'untested': untested, 'unstorable': unstorable}

    for names, codeset, items in sorted(groups):
        said, entry = in_a_file(names, codeset, items)
        if entry is None:
            # Every way a group's order is in no file: an entry about it.
            not_checked.append(([ascii_name(x) for x in names], said,
                                'order'))
        else:
            by_encoding.setdefault(said, []).append(entry)
    utf8_notes = []
    # Named among what no file checks, which the report prints whether or
    # not a file is written.
    if why_none:
        not_checked.append(([EVERY_CTYPE], why_none, 'ctype'))
    unread = sorted(x for x, line in ctype.get('lines', {}).items()
                    if line == 'not checked')
    if unread:
        not_checked.append(([ascii_name(x) for x in unread],
                            rs.CTYPE_UNKNOWN, 'ctype'))
    taken = {x for g in by_encoding.get('UTF8', ()) for x in g['collations']}
    for k, g in enumerate(ctype.get('character_groups', ())):
        members, changes = g['names'], g['changes']
        shown_members = [ascii_name(x) for x in members]
        # A name a group of sort tests checks would run these rows under
        # every name of that group, whose rules may be others.
        name = ctype_collation([x for x in members if x not in taken])
        if name is None:
            not_checked.append((shown_members,
                                'its character rules (LC_CTYPE): every name '
                                'of it is C.* or POSIX, which PostgreSQL may '
                                'answer itself, cannot be written into a SQL '
                                'file, or already runs sort tests in this '
                                'file', 'ctype'))
            continue
        rows, skipped = ctype_tests(changes, facts.initcap(k, name, changes))
        if not rows:
            not_checked.append((shown_members, 'its character rules '
                                '(LC_CTYPE): no change a UTF8 database can '
                                'hold', 'ctype'))
            continue
        taken.add(name)
        by_encoding.setdefault('UTF8', []).append({
            'locales': [name], 'collations': [name], 'tests': [],
            'ctype': rows, 'untested': [], 'unstorable': 0,
            'members': shown_members})
        if len(members) > 1:
            utf8_notes.append(
                f'character rules (LC_CTYPE) of {len(members) - 1:,} more '
                f'locale(s), not run one by one: step 11 found in each the '
                f'changes it found in {name}, which this file tests (the '
                'LC_CTYPE group of step 11\'s characters file names them)')
        if skipped:
            utf8_notes.append(f'character rules (LC_CTYPE) of {skipped:,} '
                              'code point(s) that no UTF8 text holds')
    all_said(groups, unknown, ctype, why_none, by_encoding, not_checked)
    files = []
    gone = sorted(x for x in unknown['only old'] if x.isascii()
                  and confirm_sql.SAFE_NAME.fullmatch(x))
    for encoding in sorted(by_encoding):
        notes = (utf8_notes if encoding == 'UTF8' else []) + [
            'character rules (LC_CTYPE) in a database of any encoding but '
            'UTF8: no file tests them; step 11\'s report says what it found']
        text, ident, tests = confirm_sql.sql_text(
            encoding, *heads, by_encoding[encoding], not_checked,
            [x for x in sorted(by_encoding) if x != encoding], gone, notes)
        files.append((encoding, text, ident, tests))
    return files, not_checked


# The name of the entry of what no file checks that is about no locale.
EVERY_CTYPE = 'the character rules (LC_CTYPE) of every locale'


def all_said(groups, unknown, ctype, why_none, by_encoding, not_checked):
    """A LookupError unless the files (BY_ENCODING) and the list of what none
    checks (NOT_CHECKED) say all that confirm_groups was given, each once, and
    nothing else: the locales of UNKNOWN, those of GROUPS, those of CTYPE's
    groups of characters, those whose character rules step 11 could not
    compare, and WHY_NONE where there is one. A locale left out would read as
    one with nothing to test."""
    given = [('unknown', x) for names in unknown.values() for x in names]
    given += [('order', x) for names, _, _ in groups for x in names]
    given += [('ctype', x) for g in ctype.get('character_groups', ())
              for x in g['names']]
    given += [('ctype', x) for x, line in ctype.get('lines', {}).items()
              if line == 'not checked']
    given = collections.Counter((about, ascii_name(x)) for about, x in given)
    if why_none:
        given['ctype', EVERY_CTYPE] += 1
    said = collections.Counter(
        (about, x) for names, _, about in not_checked for x in names)
    said.update(('ctype', x) if 'members' in g else ('order', x)
                for groups_ in by_encoding.values() for g in groups_
                for x in g.get('members', g['locales']))
    if given != said:
        raise LookupError(
            'the SQL files and what none of them checks leave out '
            f'{sorted((given - said).elements())[:5]} and hold beside what '
            f'they were given {sorted((said - given).elements())[:5]}')


def ctype_collation(members):
    """The locale of a group of the same character rules whose name a UTF8
    file runs its LC_CTYPE tests under: en_US.utf8 where the group holds
    it, else the first of the others that a SQL file can name, never C.*
    nor POSIX (which PostgreSQL may answer itself); None if none can be."""
    import confirm_sql
    names = [x for x in members if x.isascii()
             and confirm_sql.SAFE_NAME.fullmatch(x)
             and not x.startswith(('C.', 'POSIX'))]
    return 'en_US.utf8' if 'en_US.utf8' in names else (
        sorted(names)[0] if names else None)


def sql_paths(prefix, encoding):
    return f'{prefix}.{encoding}.sql'


def remove_sql(prefix):
    """Remove the files sql_paths names under prefix, for every encoding,
    and the .partial a run cut short leaves beside each: a file an earlier
    run wrote there, for an encoding this run writes none for, would read
    as this run's. One encoding name and nothing else between prefix and
    .sql: another pair of the same old side whose new side is this one's
    with ".N" after it (builds are named so) shares the prefix and a dot,
    and its files are not this run's to remove (16.109). Every encoding a
    file is written for, a value of collation_keys.SERVER_ENCODINGS, is of
    [A-Z0-9_]."""
    folder = os.path.dirname(prefix) or '.'
    base = os.path.basename(prefix)
    for entry in os.listdir(folder):
        if re.fullmatch(re.escape(base) + r'\.[A-Z0-9_]+\.sql(\.partial)?',
                        entry):
            os.remove(os.path.join(folder, entry))


# Step 11's verdict for each locale, as its report states it: 'changed',
# which its groups give (change_groups), the states verdicts_by_name
# gives, and the one that names no locale by name (a locale its table or
# its bytes leave unchanged for any text is counted).
VERDICTS = ('changed', 'firm', 'far', 'unmeasured', 'refused', 'only old',
            'only new')


# The words of each verdict, by the verdict and what decided it (the
# pairs verdicts_by_name gives, and the changed ones'): a firm locale is
# built into glibc (C and POSIX), has no levels on either machine, or has
# the same sort table on both, and step 11 measured it or could not
# ('tables only'); a refused one names the machines that refused it.
VERDICT_WORDS = {
    ('changed', '-'): 'the order changes',
    ('firm', 'built in'): 'built into glibc',
    ('firm', 'no levels'): 'unchanged, since it has no levels on either '
                           'machine and glibc compares bytes on both',
    ('firm', 'no levels, not measured'): 'unchanged, since it has no levels '
                                         'on either machine and glibc '
                                         'compares bytes on both; step 11 '
                                         'could not measure it',
    ('firm', 'sort table'): 'unchanged by its compiled sort table',
    ('firm', 'sort table, not measured'): 'unchanged by its compiled sort '
                                          'table, which step 11 could not '
                                          'measure',
    ('far', '-'): 'unchanged only as far as step 11 measured it',
    ('unmeasured', '-'): 'step 11 could not measure it',
    ('refused', 'both'): 'refused by glibc on both machines',
    ('refused', 'old'): 'refused by glibc on the old machine',
    ('refused', 'new'): 'refused by glibc on the new machine',
    ('only old', '-'): 'not on the new machine',
    ('only new', '-'): 'only on the new machine',
}


def verdicts_stored(old_raw, new_raw, verdicts, codesets, groups, answer,
                    files, characters_to):
    """Write what step 11 found into the run's database, under audit.sh
    (glibc_locale_data.RUN_DB_ENV): each machine (its glibc version and build,
    ANSWER's machines, and the measurement's sha256), VERDICTS
    (verdicts_by_name: every locale but the changed ones), CODESETS ({name: the
    old machine's encoding} of those it holds, 'unknown' where not read),
    GROUPS (change_groups, whose locales are the changed ones), ANSWER's
    checks, each value once (stored_checks), what its SQL files test that
    nothing else tells (SqlFacts), its `!!`, each one's kind and what of its
    data no other table holds (report_data.stored11), but those its machines
    alone decide (report_data.ORDER_KINDS), the encoding of the output, and
    what two `!!` give in part, whole: what rules_beside reads of step 11, and
    what step 2's names measured and the page's counts, findings, checks,
    SQL and `!!` are drawn from. Then read it back, as the Answer the report,
    the summary, the characters file and the SQL files are printed from, and
    hold ANSWER and FILES, the SQL files, what compare worked out, to it
    (verdicts_back), CHARACTERS_TO being the characters file's path. Returns
    (an error, or None; that Answer and the SQL files drawn from it, or None
    twice where there is an error, or by hand, where nothing is written or
    held)."""
    import glibc_locale_data as g
    db = os.environ.get(g.RUN_DB_ENV)
    if not db:
        return None, None, None
    import report_data as rd
    import run_store as rs
    try:
        rs.write_step11(db, [(*machine, hashlib.sha256(raw).hexdigest())
                             for machine, raw in zip(answer.machines,
                                                     (old_raw, new_raw))],
                        verdicts, codesets,
                        stored_groups(groups, answer.not_compared),
                        stored_checks(answer.checks),
                        [(kind, stored_values(rd.stored11(kind, data)))
                         for kind, data in answer.bangs
                         if kind not in rd.ORDER_KINDS], answer.encoding,
                        answer.in_part, answer.not_compared, answer.sql_facts)
    except rs.StoreError as e:
        return f'cannot record what step 11 found: {e}', None, None
    try:
        failed, back, files = verdicts_back(db, answer, files, characters_to)
    except BaseException:
        verdicts_removed(db)
        raise
    return (failed and failed + verdicts_removed(db)), back, files


def verdicts_back(db, answer, files, characters_to):
    """verdicts_stored's reading back of DB: (an error, or None; the
    Answer drawn from it and its SQL files, or None twice). ANSWER, what
    compare worked out, is held to it a value at a time: its counts
    (counts_held), its groups, its checks and SQL (drawn_apart), FILES, its SQL
    files, whole, the locales its sort table alone found unchanged, what two
    `!!` give in part, the locales the sort tables contradict, the names
    PostgreSQL gives the old machine's locales, and its `!!`, each one's kind,
    data and text, in their order."""
    import report_data as rd
    import run_store as rs
    try:
        sides, stored = rs.step11(db)
        encoding, _ = rs.step11_warnings(db)
    except rs.StoreError as e:
        return (f"cannot read back step 11's verdicts and groups: {e}", None,
                None)
    failed = counts_held(answer.counts, stored, [
        machine_label(m.version, m.build) for m in sides])
    if failed:
        return failed, None, None
    try:
        found = rd.step11_answer(db)
        drawn = rd.step11_stored(db)
    except rd.ReportError as e:
        return f"cannot read back step 11's checks: {e}", None, None
    for k, (x, y) in enumerate(itertools.zip_longest(
            json.loads(json.dumps(answer.groups)), found['groups'])):
        if json.dumps(x, sort_keys=True) != json.dumps(y, sort_keys=True):
            return (f'step 11 finds what changed in its group {k} otherwise '
                    "than the run's database gives it"), None, None
    apart = drawn_apart(drawn, json.loads(json.dumps(
        {'checks': answer.checks, 'sql': answer.sql})))
    if apart:
        return (f"step 11 prints {', '.join(apart)} otherwise than the "
                "run's database gives them"), None, None
    if files != drawn['files']:
        return ('step 11 works out its SQL files otherwise than the run\'s '
                'database gives them'), None, None
    if found['tables_only'] != sorted(answer.tables_only):
        return (f'step 11 says its sort table alone found '
                f"{sorted(answer.tables_only)} unchanged; the run's database "
                f'gives {found["tables_only"]}'), None, None
    for what, key in (('measured in part', 'in_part'),
                      ('not compared by their sort tables', 'not_compared'),
                      ('contradicted by their sort tables', 'disagree'),
                      ('named by PostgreSQL', 'postgres')):
        if getattr(answer, key) != found[key]:
            return (f'step 11 finds the locales {what} otherwise than the '
                    "run's database gives them"), None, None
    # Each `!!`, its data as JSON text with its keys in their order
    # (the page is drawn from it), and its text.
    try:
        bangs = [(w['kind'], w['data'], w['text'])
                 for w in rd.step11_warnings(db, characters_to)]
    except rd.ReportError as e:
        return f"cannot read back step 11's `!!`: {e}", None, None
    printing = Printing(answer.encoding, characters_to)
    for i, (x, y) in enumerate(itertools.zip_longest(bangs, (
            (kind, json.loads(json.dumps(data)),
             str(bang_block(kind, data, printing)))
            for kind, data in answer.bangs))):
        if json.dumps(x) != json.dumps(y):
            return (f"step 11 prints its `!!` {i} as {y!r}, the run's "
                    f'database gives {x!r}'), None, None
    return None, answer_of(sides, stored, encoding, found, drawn,
                           bangs), drawn['files']


def answer_of(sides, stored, encoding, found, drawn, bangs):
    """The Answer the run's database gives: SIDES and STORED, its machines
    and verdicts (run_store.step11), the ENCODING of its output, FOUND
    (report_data.step11_answer), DRAWN (report_data.step11_stored) and BANGS,
    its `!!`, each its kind, its data and its text."""
    import report_data as rd
    return Answer(
        rd.step11_counts(sides, stored),
        sorted(n for n, (v, _) in stored.items() if v == 'only new'),
        found['tables_only'], found['groups'], drawn['checks'],
        drawn['sql'], [(kind, data) for kind, data, _ in bangs], encoding,
        found['in_part'], found['not_compared'], found['disagree'],
        found['postgres'], found['machines'], found['unknown'],
        found['sql_facts'])


def stored_texts(db):
    """(step 11's report, its summary, each its lines, the encoding of its
    output), from the run's database DB alone, which compare wrote and held
    to what it worked out (verdicts_back). The characters file and the SQL
    files are named as audit.sh gave them to compare, by the run's folder and
    its pair. A run in which step 11 wrote nothing, or whose rows cannot be
    read back, is refused; a write a step after step 11 was killed in is
    undone first."""
    import glibc_locale_data as g
    import report_data as rd
    import run_store as rs
    try:
        rs.rolled_back(db)
        run = rs.read_run(db)
        s11 = rs.step11(db)
        if s11 is None:
            die(f'step 11 wrote nothing in {db}')
        start = f'{os.fsdecode(run.out_dir)}/measured_order'
        slug = g.pair_slug(run.old, run.new)
        characters_to = f'{start}_characters.{slug}.tsv'
        answer = answer_of(
            *s11, rs.step11_warnings(db)[0], rd.step11_answer(db),
            rd.step11_stored(db),
            [(w['kind'], w['data'], w['text'])
             for w in rd.step11_warnings(db, characters_to)])
    except (rs.StoreError, rd.ReportError) as e:
        die(f'cannot read back what step 11 wrote: {e}')
    printing = Printing(answer.encoding, characters_to)
    return (report_text(answer, printing, f'{start}_confirm.{slug}'),
            summary_text(answer, printing), answer.encoding)


def not_ended_lines(db):
    """The `!!` over a report printed by hand from the database of a run that
    did not get to its end, which report_html.py puts in a box, with why where
    it stopped; none under audit.sh, whose run is still going, nor where it
    ended."""
    import glibc_locale_data as g
    import run_store as rs
    if os.environ.get(g.RUN_DB_ENV):
        return []
    try:
        _, state, code, why = rs.outcome(db)
    except rs.StoreError as e:
        die(f'cannot read how the run ended: {e}')
    if state == 'ended':
        return []
    if state == 'stopped':
        said = ['!! The run this is from stopped before its end'
                + (f' (exit code {code}).' if code else '.')
                + ' Why:'] + ['   ' + x for x in why.split('\n')]
    else:
        said = ['!! The run this is from did not get to its end, or has not '
                'yet: it was cut', '   short with no reason written, or is '
                'still running.']
    return said + ['']


def print_stored(db, summary_to=None):
    """Print step 11's report (stored_texts), for audit.sh, and for the user
    when their run stopped before audit.sh printed it; and write its summary,
    which audit.sh prints at the end, to SUMMARY_TO: one reading of the
    database for the two. Each opens with a `!!` where that run did not end
    (not_ended_lines)."""
    *texts, encoding = stored_texts(db)
    ended = [x.encode(encoding, 'backslashreplace').decode(encoding)
             for x in not_ended_lines(db)]
    texts = [ended + x for x in texts]
    report, brief = (''.join(line + '\n' for line in x).encode(
        encoding, 'surrogateescape') for x in texts)
    if summary_to:
        try:
            with open(summary_to, 'wb') as f:
                f.write(brief)
        except OSError as e:
            die(f'cannot write {summary_to}: {e}')
    sys.stdout.buffer.write(report)
    sys.stdout.flush()
    return 0


def verdicts_removed(db):
    """Take step 11's rows out of the run's database DB
    (run_store.remove_step11), for a comparison that gives up once it wrote
    them. Returns what its message adds: nothing, or that they are still
    there."""
    import run_store as rs
    try:
        rs.remove_step11(db)
    except rs.StoreError as e:
        return f" (what it wrote into the run's database is still there: {e})"
    return ''


def verdict_of(verdict, basis='-'):
    """(verdict, what decided it), a pair of VERDICT_WORDS; a pair that
    has no words there is an error."""
    if (verdict, basis) not in VERDICT_WORDS:
        raise ValueError(f'no words for {verdict!r} by {basis!r}')
    return verdict, basis


def verdicts_by_name(same, firm, unmeasured, refused, only_old,
                     only_new, table_found, by_bytes):
    """{locale: (verdict, what decided it)}: compare()'s verdict for every
    locale of either machine but the changed ones, whose verdict is their
    group (change_groups) (a pair of VERDICT_WORDS, whose words its
    report says of the locale), taken from compare's lists, which it writes
    into the run's database (verdicts_stored) for the report, the summary, the
    characters file, the SQL files, the cross with step 2's rules
    (rules_beside) and the summary page, which read it and never work it out
    again. BY_BYTES: the firm locales other than C and POSIX that have no
    levels on either machine (table_route's 'bytes'), which read no table, so
    none of them is decided by one (16.189)."""
    only = {x for kind, d in table_found if kind == 'tables only'
            for x in d['names']}
    out = {}
    for name in same:
        unread = ', not measured' if name in only else ''
        if name in firm and name in ('C', 'POSIX'):
            out[name] = verdict_of('firm', 'built in')
        elif name in firm and name in by_bytes:
            out[name] = verdict_of('firm', 'no levels' + unread)
        elif name in firm:
            out[name] = verdict_of('firm', 'sort table' + unread)
        else:
            out[name] = verdict_of('far')
    for name in unmeasured:
        out[name] = verdict_of('unmeasured')
    for name, sides in refused.items():
        out[name] = verdict_of('refused', 'both' if len(sides) == 2
                                  else next(iter(sides)))
    for name in only_old:
        out[name] = verdict_of('only old')
    for name in only_new:
        out[name] = verdict_of('only new')
    return out


def step11_counts(old, new, changed, same, far, unmeasured, refused,
                  only_old, only_new):
    """How many locales each machine holds, and how many fall under each of
    compare()'s lists: the counts of the report's header, of its CHANGED,
    Unchanged and Only on the new machine lines and of its line of totals;
    of the summary's machines, sort differently, NOT known, Only on the new
    machine and totals lines (summary_text). Under audit.sh both outputs
    and the summary page draw the same counts from the verdicts
    (report_data.step11_counts). FAR is how many of SAME are unchanged only
    as far as step 11 measured them (their sort table did not decide)."""
    return {'machines': {side: {'label': machine_label(d['glibc_version'],
                                                       d['glibc_build']),
                                'locales': len(d['locales'])}
                         for side, d in (('old', old), ('new', new))},
            'changed': len(changed), 'unchanged': len(same),
            'unchanged_as_far_as_measured': far,
            'not_measured': len(unmeasured), 'refused': len(refused),
            'only_old': len(only_old), 'only_new': len(only_new)}


def totals_text(c):
    """The line of totals the report and the summary print, from the
    counts of step11_counts."""
    far = c['unchanged_as_far_as_measured']
    in_part = f' ({far} of them only as far as measured)' if far else ''
    in_refused = (f'{c["refused"]} refused by glibc, ' if c['refused']
                  else '')
    return (f'Of the {c["machines"]["old"]["locales"]} locale(s) on the old '
            f'machine: {c["changed"]} changed, {c["unchanged"]} '
            f'unchanged{in_part}, {c["not_measured"]} not measured, '
            f'{in_refused}{c["only_old"]} not on the new machine.')


def counts_held(counts, verdicts, labels):
    """COUNTS (step11_counts, what compare worked out) held to what step
    11 wrote into the run's database, read back (run_store.step11), from
    which report_data draws the counts the report, the summary and
    the page give: VERDICTS, {name: (verdict, what decided it)}, and LABELS,
    each machine's label, old then new. Each count as many locales as
    have its verdict (unchanged is firm and far alike), each machine's
    locales all but those only on the other machine, and each machine
    named as its label. An error naming both, or None: a count or a
    machine the database gives otherwise was lost on the way there."""
    printed = [counts['machines'][s]['label'] for s in ('old', 'new')]
    if printed != list(labels):
        return (f'step 11 names the machines {printed}, the run\'s '
                f'database {list(labels)}')
    tally = collections.Counter(v for v, _ in verdicts.values())
    want = {'changed': tally['changed'],
            'unchanged': tally['firm'] + tally['far'],
            'unchanged_as_far_as_measured': tally['far'],
            'not_measured': tally['unmeasured'], 'refused': tally['refused'],
            'only_old': tally['only old'], 'only_new': tally['only new'],
            'old': len(verdicts) - tally['only new'],
            'new': len(verdicts) - tally['only old']}
    got = {k: counts['machines'][k]['locales'] if k in ('old', 'new')
           else counts[k] for k in want}
    if got != want:
        return f'step 11 counts {got}, its verdicts count {want}'
    return None


def change_groups(measured, o, n):
    """step 11's groups of what changed, as data: a list of one group per set
    of locales measured alike, sorted by their names, each with its locales
    (their encodings on each machine, from O and N, its locales), whether step
    11 found it or its sort table alone, its findings (change_data), and its
    sort table (sort_table): table_data where its table changed, else
    {'state': 'no line'}, its table the same or not compared, as the tables'
    `!!` say; and how its pairs were compared (pairs_by: locale_findings'
    route, 'none' where its sort table alone found it). MEASURED is [(names,
    data or None for a change its sort table alone found, its sort_table,
    pairs_by)]."""
    out = []
    for names, data, table, pairs_by in sorted(measured, key=lambda m: m[0]):
        locales = {x: {'codeset': {'old': o[x].get('codeset') or 'unknown',
                                   'new': n[x].get('codeset') or 'unknown'}}
                   for x in names}
        out.append({'locales': locales,
                    'found_by': ('step 11' if data is not None
                                 else 'its sort table alone'),
                    'findings': data if data is not None else [],
                    'sort_table': table,
                    'pairs_by': pairs_by})
    return out


def stored_groups(groups, not_compared):
    """GROUPS (change_groups) in the form the run's database holds them
    (run_store.write_step11): what moved, the first finding of each group step
    11 found, as its runs alone, each with the string it is tested against
    (moved_data gives it back); each sentence made of values as those values
    (stored_values); without the finding that says why its pairs were not
    read from the sort tables where that is why its locales were not compared
    by them (reasons_joined, of NOT_COMPARED, table_verdicts' findings); and
    without what drawn_groups gives back of the rest."""
    out = []
    for g in groups:
        moved = [x for x in g['findings'] if x['kind'] == 'moved']
        said = reasons_joined(g['locales'], not_compared)
        out.append(stored_values({
            'locales': g['locales'],
            'sort_table': stored_table(g['sort_table']),
            'moved': [[*run, *x['against'][i]] for x in moved
                      for i, run in enumerate(x['runs'])],
            'findings': [
                stored_finding(x, g['pairs_by']) for x in g['findings']
                if x['kind'] not in ('moved', 'did not move', 'no test text')
                and not (x['kind'] == 'not from tables'
                         and x['text'] == said)]}))
    return out


def less(d, *keys):
    """D without KEYS, a copy."""
    return {k: v for k, v in d.items() if k not in keys}


def stored_finding(x, pairs_by):
    """X, a finding (change_data) of a group whose pairs were compared as
    PAIRS_BY says, as stored_groups keeps it."""
    if x['kind'] == 'reversed':
        return less(x, 'count', 'characters', 'other_strings')
    if x['kind'] == 'probes changed':
        return dict(x, **{side: [less(e, 'level') for e in x[side]]
                          for side in ('before', 'now')})
    if x['kind'] == 'undecided':
        x = less(x, 'count', 'why')
        if 'relations' in x:
            x['relations'] = [before for before, _ in x['relations']]
        return x
    if x['kind'] == 'told apart':
        by_tables = pairs_by == 'tables'
        return dict(
            less(x, 'count', 'listed', 'pairs', 'compared'),
            probes=[less(e, 'level') for e in x['probes']],
            chains=[dict(less(c, *['measured'] * by_tables), test=less(
                c['test'], 'state', 'now', *['level'] * by_tables))
                for c in x['chains']])
    return x


def stored_table(t):
    """T, a group's sort_table (change_groups), as stored_groups keeps it."""
    t = less(t, 'state', 'reason')
    if 'naming' in t:
        t['naming'] = less(t['naming'], 'counts', 'more', 'others')
    return t


# The counts, marks and findings stored_groups leaves out of a group, given
# back from what it keeps (run_store.step11_groups). Under audit.sh compare
# holds every group it worked out to the one drawn (verdicts_back), so nothing
# here takes a value from the function that made it there: each is worked out
# again from what is kept, and one that either side loses stops the run.


def with_drawn(d, **drawn):
    """D with the values DRAWN, its keys in the order of their names. One D
    has already was stored though it is drawn, and is refused."""
    twice = sorted(set(d) & set(drawn))
    if twice:
        raise ValueError(f'{twice} stored, though drawn')
    return dict(sorted({**d, **drawn}.items()))


def drawn_groups(groups, not_compared, not_used):
    """GROUPS, as stored_groups gives them, with what the rest of each gives
    (what moved stays its runs, and why its pairs were not read from the sort
    tables as it is kept, report_data.step11_answer): how each was found, from
    what step 11 said of a locale whose table changed; how its pairs were
    compared: not at all where its table alone found it, else from NOT_USED,
    whether the run says that none was read from the sort tables (its `!!`
    tables_not_used), its own finding that says why, and NOT_COMPARED, the
    locales their sort tables did not compare; its sort_table; and its
    findings."""
    out = []
    for g in groups:
        table = drawn_table(g['sort_table'])
        alone = table.get('step11', 'changed') != 'changed'
        own = any(x['kind'] == 'not from tables' for x in g['findings'])
        by = ('none' if alone else 'run' if not_used else
              'measured' if own or any(x in not_compared for x in g['locales'])
              else 'tables')
        out.append({'findings': drawn_findings(g['findings'], g['moved'], by,
                                               table),
                    'found_by': 'its sort table alone' if alone else 'step 11',
                    'locales': g['locales'], 'moved': g['moved'],
                    'pairs_by': by, 'sort_table': table})
    return out


def drawn_table(t):
    """The sort_table of a group (table_data), from T, what stored_table
    keeps of it: nothing where its table printed no line."""
    if not t:
        return {'state': 'no line'}
    if 'naming' not in t:
        return with_drawn(t, state='changed',
                          reason='no levels on one machine')
    naming = t['naming']
    if 'items' in naming:
        counts = dict.fromkeys(sorted(NAMED_HOW), 0)
        for kind, name in naming['items']:
            first, _, last = name.partition('..')
            counts[kind] += run_size(first, (
                '' if last.startswith('U+') else 'bytes ') + last) \
                if last else 1
        naming = with_drawn(
            naming, counts=counts,
            more=max(len(naming['items']) - LIST_LIMIT, 0),
            others=any(name.startswith('bytes ')
                       for _, name in naming['items']))
    return with_drawn(less(t, 'naming'), state='changed',
                      reason='items differ', naming=naming)


def drawn_findings(findings, moved, by, table):
    """The findings of a group, from FINDINGS, what is stored of them, MOVED,
    the runs that moved, how its pairs were compared (BY, pairs_by) and its
    sort TABLE (drawn_table)."""
    out = []
    left_out = [k for x in findings if x['kind'] == 'left out'
                for k in x['left_out']]
    for x in findings:
        if x['kind'] == 'reversed':
            x = with_drawn(x, **strings_in(x['runs']))
        elif x['kind'] == 'probes changed':
            x = with_drawn(less(x, 'before', 'now'),
                           before=drawn_probes(x['before']),
                           now=drawn_probes(x['now']))
        elif x['kind'] == 'undecided':
            x = with_drawn(x, count=len(x['pairs']), why=(
                'tables' if 'reasons' in x else 'measured'))
            if 'relations' in x:
                x['relations'] = [[k, relation_now(k, table)]
                                  for k in x['relations']]
        elif x['kind'] == 'told apart':
            x = drawn_told_apart(x, by == 'tables', left_out)
        out.append(dict(sorted(x.items())))
        if x['kind'] == 'told apart':
            still = strings_apart([r for c in x['chains'] for r in c['runs']],
                                  [run[:2] for run in moved]) if moved else []
            if still:
                out.append(with_drawn(
                    {'kind': 'did not move', 'runs': still},
                    listed='runs' if len(still) <= LIST_LIMIT else 'too many',
                    **strings_in(still)))
            bare = [[c['runs'][0][0], second_of(c['runs'])]
                    for c in x['chains'] if c['test']['state'] == 'none']
            if bare and by == 'tables':
                out.append({'count': len(bare), 'kind': 'no test text',
                            'pairs': bare})
    return out


def drawn_probes(probes):
    """One machine's probe pairs (probe_data), each with the level its place
    in PROBES says."""
    return [with_drawn(e, level=level)
            for level, e in zip(LEVEL_NAMES, probes)]


def drawn_told_apart(x, by_tables, left_out):
    """The pairs told apart differently (change_data), from X, what is
    stored of them: read from the sort tables (BY_TABLES), or by the levels
    a probe pair measured but LEFT_OUT."""
    chains, count = [], 0
    kept = {'before', 'now', 'runs', 'test'} | (
        set() if by_tables else {'measured'})
    for c in x['chains']:
        if set(c) != kept:
            raise ValueError(f'a chain stored with {sorted(c)}')
        count += sum(1 if a == b else run_size(a, b)
                     for a, b in c['runs']) - 1
        test = c['test']
        if test:
            test = with_drawn(test, state='pair',
                              now='>' if test['before'] == '<' else '<',
                              **({'level': 'table'} if by_tables else {}))
        else:
            test = {'state': 'none'}
        chains.append({
            'before': c['before'],
            'measured': 'table' if by_tables else c['measured'],
            'now': c['now'], 'runs': c['runs'], 'test': test})
    pairs = []
    if count <= LIST_LIMIT:
        for c in chains:
            names = [t for r in c['runs'] for t in run_strings(*r)]
            pairs += [{'before': c['before'], 'now': c['now'],
                       'strings': [a, b]} for a, b in zip(names, names[1:])]
    probes = drawn_probes(x['probes'])
    return with_drawn(
        less(x, 'chains', 'probes'), chains=chains, probes=probes,
        count=count, listed='each' if count <= LIST_LIMIT else 'too many',
        pairs=pairs, compared=['table'] if by_tables else [
            e['level'] for e in probes
            if e['state'] == 'pair' and e['level'] not in left_out])


def relation_now(before, table):
    """The relation on the new machine of a pair not decided from the sort
    tables, whose relation on the old one is BEFORE: the same one
    (table_pair_changes), which table_state names otherwise where one
    machine alone compares bytes, as TABLE, the group's sort_table, says."""
    if table.get('reason') == 'no levels on one machine':
        for names in BYTES_AS_LEVEL_1:
            if before in names:
                now, = names - {before}
                return now
    return before


def strings_in(runs):
    """How many strings RUNS hold, of them characters and other strings."""
    sizes = {True: 0, False: 0}
    for a, b in runs:
        sizes[a.startswith('U+')] += run_size(a, b)
    return {'count': sizes[True] + sizes[False], 'characters': sizes[True],
            'other_strings': sizes[False]}


def strings_apart(runs, others):
    """The strings of RUNS that OTHERS, runs too, do not hold, as the longest
    runs they make, in the order Naming.runs lists them: characters first, then
    the other strings, shorter first."""
    def spans(got):
        # (the length of its strings, 0 for characters; its first; its last)
        out = []
        for a, b in got:
            size = 0 if a.startswith('U+') else len(a.split()) - 1
            first, last = (int(x[2:] if not size else
                               x[len('bytes '):].replace(' ', ''), 16)
                           for x in ((a, b) if a != b else (a, a)))
            out.append((size, first, last))
        return sorted(out)

    def name(size, at):
        return (f'U+{at:04X}' if not size
                else 'bytes ' + spaced(at.to_bytes(size, 'big')))
    left, out, k = [], spans(others), 0
    for size, first, last in spans(runs):
        # Those others that end before this run end before every later one.
        while k < len(out) and out[k][::2] < (size, first):
            k += 1
        n = k
        while first <= last:
            stop = out[n] if n < len(out) else (size, last + 1, last + 1)
            end = last if stop[0] != size else min(last, stop[1] - 1)
            if first <= end:
                if left and left[-1][0] == size and first <= left[-1][2] + 1:
                    left[-1][2] = max(left[-1][2], end)
                else:
                    left.append([size, first, end])
            first = last + 1 if end == last else max(first, stop[2] + 1)
            n += 1
    return [[name(size, first), name(size, last)]
            for size, first, last in left]


def reasons_joined(names, not_compared):
    """The reasons the locales NAMES were not compared by their sort tables,
    each once, in the order of their names, by '; ' (table_gate's), from
    NOT_COMPARED (table_verdicts' findings); None where each one was."""
    why = {x: g['why'] for g in not_compared for x in g['names']}
    return '; '.join(dict.fromkeys(
        why[x] for x in sorted(names) if x in why)) or None


def stored_checks(checks):
    """CHECKS (compare's check_data) in the form the run's database holds them
    (run_store.write_step11), each value once: {'parts': each check part less
    what drawn_checks gives back of it and what report_data.step11_stored draws
    (the counts, a control's 'not in the file') and with each reason made of
    values as those values (stored_values), but the line on the character sets,
    drawn whole from them and from step 11's `!!`; 'lines': {each locale with a
    line: (its line of the character rules; its line of upper(), lower() and
    ILIKE), each None where there are none or drawn_lines gives it}}. A value
    the database cannot draw back as CHECKS hold it is refused when it is read
    back (verdicts_stored)."""
    import run_store as rs
    parts = json.loads(json.dumps(stored_values(checks)))
    del parts['charmaps']
    ctype = parts['ctype'].get('lines', {})
    use = parts['postgres_use'].get('lines', {})
    for part, keys in rs.CHECK_DRAWN.items():
        for key in keys:
            parts[part].pop(key, None)
    for side in parts['control'].values():
        for name in [n for n, x in side.items()
                     if x.get('state') == 'not in the file']:
            del side[name]
    libc, u = parts['postgres_libc'], parts['postgres_use']
    for side in ('old', 'new'):
        libc[side] = less(libc[side], 'state', 'result')
    for x in u.get('rows', ()):
        del x['kind']
    for x in u.get('groups', []) + u.get('back_groups', []):
        del x['label']
    for x in u.get('back_changed', ()):
        x['characters'] = [dict(c, old=less(c['old'], 'state'),
                                new=less(c['new'], 'state'))
                           for c in x['characters']]
    if 'added' in u:
        u['added'] = sorted(u['added'])
    parts['ctype'].get('euc', {}).pop('ascii_alone', None)
    # A locale left out, where upper(), lower() and ILIKE are checked
    # wholly, is a name of postgres_use.left_out, from which its line is
    # drawn.
    left = {n for g in u.get('left_out', []) for n in g['names']}
    return {'parts': parts, 'lines': {
        name: (None if ctype.get(name) in ('refused', 'built in',
                                           'not checked')
               else ctype.get(name),
               use.get(name) if use.get(name) in rs.USE_STORED
               and name not in left and name not in ('C', 'POSIX') else None)
        for name in sorted(set(ctype) | set(use))}}


# What the rest of step 11's rows gives of its checks, which stored_checks
# leaves out, given back from them and from what it keeps
# (run_store.step11_checks), as drawn_groups gives back a group's: nothing here
# takes a value from the function that made it in compare, which holds its own
# to these (verdicts_back).


def drawn_checks(parts, lines, bangs, verdicts):
    """{'parts', 'lines'}: PARTS and LINES, as stored_checks gives them, with
    what the rest of step 11's rows gives: BANGS, its `!!` as they are written,
    [(kind, data)], and VERDICTS, {name: (verdict, basis)}. Of the processes:
    what each machine's come to, and whether either was checked. Of money:
    whether it was compared, or which machine's file is too old to, the one
    whose processes were not checked, since one format brought the two parts
    (PARTS). Of upper(), lower() and ILIKE: whether both machines, one or
    neither were checked; what each row is; whether a machine gives bytes for a
    character that comes back otherwise; the name of each group, by its place;
    the names of the locales the new machine alone converts (error_sides), and
    of those a `!!` says are not known in part, each with its machine; and the
    line of each locale only on the new machine (use_lines_given, 'none' where
    only another line names it). Of the character rules: whether they were
    compared, and the names of the locales of EUC compared for ASCII alone in
    which something changes, by the machine whose converter does not open
    (error_sides). And the lines (drawn_lines)."""
    u, c = parts['postgres_use'], parts['ctype']
    given = use_lines_given(u, bangs, verdicts)
    sides = error_sides(u.get('rows', ()), bangs)
    if 'rows' not in u:
        u = with_drawn(u, state='not checked')
    else:
        u = with_drawn(
            less(u, 'rows', 'groups', 'back_groups', 'back_changed',
                 'added'),
            added={n: given.get(n, 'none') for n in u['added']},
            state='partly' if 'earlier' in u else 'checked',
            rows=[with_drawn(x, kind='error' if 'rows' in x else
                             'not checked') for x in u['rows']],
            groups=[with_drawn(g, label=f'upper_lower_ILIKE_group_{i}')
                    for i, g in enumerate(u['groups'], 1)],
            back_groups=[with_drawn(g, label=f'upper_lower_back_group_{i}')
                         for i, g in enumerate(u['back_groups'], 1)],
            back_changed=[dict(x, characters=[
                dict(y, **{side: with_drawn(y[side], state=(
                    'bytes' if 'bytes' in y[side] else 'no bytes'))
                           for side in ('old', 'new')})
                for y in x['characters']]) for x in u['back_changed']],
            back=sorted(n for n, side in sides.items() if side == 'old'),
            part_unknown=[{'name': n, 'side': x['side']}
                          for kind, d in bangs if kind == 'use_partial_unknown'
                          for x in d['places'] for n in sorted(
                              n for g in x['groups'] for n in g['names'])])
    if 'euc' in c:
        changed = {n for g in c['euc']['character_groups']
                   for n in g['names']} | {
            n for kind, d in bangs if kind == 'euc_sequences_changed'
            for n in d['names']}
        alone = {}
        for n in sorted(changed & set(sides)):
            alone.setdefault(sides[n], []).append(n)
        c = dict(c, euc=with_drawn(c['euc'], ascii_alone=[
            {'side': side, 'names': names}
            for side, names in sorted(alone.items())]))
    c = with_drawn(c, state=('compared' if 'character_groups' in c else
                             'earlier format'))
    return {'parts': dict(
        parts, ctype=c, postgres_use=u, postgres_libc=drawn_libc(
            parts['postgres_libc']), money=drawn_money(
                parts['money'], parts['postgres_libc'])),
            'lines': drawn_lines(parts, lines, bangs, verdicts)}


def drawn_libc(libc):
    """What is stored of the processes of the two machines (libc_data), LIBC,
    with each machine's state and what its processes come to, 'earlier format'
    alone where nothing is stored of it, and whether either was checked."""
    out = {}
    for side in ('old', 'new'):
        p = libc[side]
        if not p:
            out[side] = {'state': 'earlier format'}
            continue
        wrong = [p[k] for k in ('replaced', 'stale', 'other')]
        wrong += p['not_checked'].values()
        out[side] = with_drawn(p, state='checked', result=(
            'flagged' if any(wrong) else 'clean' if 'processes' in p
            else 'no process found'))
    return with_drawn(dict(libc, **out), note=any(
        libc[side] for side in ('old', 'new')))


def drawn_money(m, libc):
    """What is stored of money's decimals (money_data), M, with whether they
    were compared: they were not where nothing is stored; LIBC, what is stored
    of the processes, says which machine's file is too old."""
    earlier = [side for side in ('old', 'new') if not libc[side]]
    if bool(m) == bool(earlier):
        raise ValueError(f'money holds {sorted(m)} where the files too old '
                         f'to are {earlier}')
    if m:
        return with_drawn(m, state='compared')
    return {'side': 'both' if len(earlier) == 2 else earlier[0],
            'state': 'earlier format'}


def error_sides(rows, bangs):
    """{name: the machine whose glibc cannot convert the encoding of that
    locale, 'old', 'new' or 'both'}, of each locale with an error among ROWS
    (postgres_use's), from what its row says each machine does; but those a
    `!!` of BANGS says for another reason: its encoding changed, any database
    can use it, or one machine alone says."""
    said = {n for kind, d in bangs if kind == 'use_error_moved'
            for n in d['names']} | {
        n for kind, d in bangs
        if kind in ('use_error_any_db', 'use_error_one_side')
        for g in d['groups'] for n in g['names']}
    out = {}
    for x in rows:
        if 'rows' in x and x['name'] not in said:
            (r,) = x['rows']
            out[x['name']] = {
                ('error', 'converts'): 'old', ('converts', 'error'): 'new',
                ('error', 'error'): 'both'}[r['before'], r['now']]
    return out


def use_lines_given(u, bangs, verdicts):
    """{name: its line of upper(), lower() and ILIKE}, of each locale whose
    line the rest of step 11's rows gives but 'back unknown' (drawn_lines), U
    being what is stored of them: C and POSIX, which PostgreSQL reads itself;
    one of the list of those left out; one with a row of an error, or of what
    is not checked; else one glibc refuses; else one of an encoding PostgreSQL
    does not know, which the `!!` on those names."""
    if 'rows' not in u:
        return {}
    other = {n for kind, d in bangs if kind == 'other_encoding'
             for g in d['groups'] for n in g['names']}
    out = dict.fromkeys(other, 'elsewhere')
    out.update((n, 'none') for n, (v, _) in verdicts.items()
               if v == 'refused')
    for key, line in (('why', 'unknown'), ('rows', 'error')):
        out.update((x['name'], line) for x in u['rows'] if key in x)
    out.update((n, 'left out') for g in u.get('left_out', ())
               for n in g['names'])
    out.update((n, 'one byte') for n in ('C', 'POSIX'))
    return out


def drawn_lines(parts, lines, bangs, verdicts):
    """{name: (its line of the character rules, its line of upper(), lower()
    and ILIKE)}, of LINES, as stored_checks gives them, each line it leaves out
    drawn from the rest of step 11's rows (drawn_checks); None of a part with
    no lines. Of the character rules, those of a locale glibc refuses, of C and
    POSIX, and of one a `!!` says is not checked; of upper(), lower() and
    ILIKE, those use_lines_given gives, and that of a locale that converts and
    whose conversion back a file is too old to say
    (postgres_use.back_not_checked). A line stored though it is drawn, and one
    neither stored nor drawn, are refused."""
    u = parts['postgres_use']
    given = use_lines_given(u, bangs, verdicts)
    back = {x['name'] for x in u.get('back_not_checked', ())}
    unread = {x['name'] for kind, d in bangs if kind == 'ctype_not_checked'
              for x in d['locales']}
    out = {}
    for name, stored in lines.items():
        ctype, use = None, given.get(name)
        if 'character_groups' in parts['ctype']:
            ctype = ('refused' if verdicts[name][0] == 'refused' else
                     'built in' if name in ('C', 'POSIX') else
                     'not checked' if name in unread else None)
        if use is None and stored[1] in (None, 'converts') and name in back:
            use = 'back unknown'
        for what, kept, drawn, has in (
                ('the character rules', stored[0], ctype,
                 'character_groups' in parts['ctype']),
                ('upper(), lower() and ILIKE', stored[1], use, 'rows' in u)):
            if (kept is None) != (drawn is not None or not has):
                raise ValueError(
                    f'the line of {name!r} on {what} is '
                    + ('neither stored nor drawn' if kept is None else
                       f'{kept!r}, and ' + (f'{drawn!r} is drawn' if has else
                                            'there are no lines')))
        out[name] = (ctype or stored[0], use or stored[1])
    return out


def drawn_apart(drawn, want):
    """The places where DRAWN, what report_data draws back of step 11's
    checks and SQL, and WANT, what compare worked out, differ, as
    'checks.money' or 'sql.not_checked'; [] where none does. Each part is
    compared as its JSON text, so a count drawn as 2.0 or True differs from
    the 2 or 1 compare counted."""
    out = []
    for top in ('checks', 'sql'):
        a, b = drawn[top], want[top]
        out += [f'{top}.{k}' for k in sorted(set(a) | set(b))
                if json.dumps(a.get(k), sort_keys=True)
                != json.dumps(b.get(k), sort_keys=True)]
    return out


RULES_LEAD = ('Each locale of the old machine step 11 names, beside its '
              'rules (step 2):')
RULES_NONE = ('No locale of the old machine gets a line beside its rules '
              '(step 2): step 11 leaves each one unchanged for any text, '
              'and step 2 found none whose rules differ.')


def rules_beside(db_path):
    """Print rules_lines, for audit.sh."""
    sys.stdout.buffer.write(('\n'.join(rules_lines(db_path)) + '\n').encode(
        'utf-8'))
    sys.stdout.flush()
    return 0


def rules_lines(db_path):
    """The lines that set step 2's rules beside step 11's verdict,
    one per group of locales with the same line, which
    audit.sh prints under step 11 and in its summary. Reads step 11's
    verdicts (verdicts_stored) and step 2's rules by name, drawn from the
    run's database DB_PATH (run_store.step11, filter_lc_collate_changes.
    by_name_from_db), and works neither answer out again; step 2's
    rules are for the names step 11 measured, which it draws them for.

    Not compared is asked first: where step 2 compared nothing, or not the
    two machines' own sources (the tags, when a file holds no sources or
    its build is not of RHEL 8, 9 or 10; or no machine file at all), one
    line says what step 2 compared and no locale gets a line. Otherwise
    each locale step 11 names gets step 11's words first; 'the order
    changes' only where step 11 says so, and under any other verdict the
    rules are what is known beside it, which does not show the order. A
    locale step 11 leaves unchanged for any text (firm) is only counted
    there, and gets a line only when its rules differ; one only on the new
    machine gets none (no database made on the old machine uses it). No
    line names a cause: what no step compares is said elsewhere in the
    run, never on these lines."""
    # Drawn from the run's database by the function report_data draws
    # step2.rules_by_name with; imported here only, so that --extract, run
    # on a machine with this file alone, never needs it.
    import filter_lc_collate_changes as flc
    import run_store as rs
    try:
        s11 = rs.step11(db_path)
    except rs.StoreError as e:
        die(f'cannot read step 11\'s answers in {db_path}: {e}')
    if s11 is None:
        die(f'step 11 wrote no verdicts in {db_path}')
    try:
        rules = flc.by_name_from_db(db_path)
    except (rs.StoreError, ValueError) as e:
        die(f'cannot read step 2\'s answers in {db_path}: {e}')
    if rules is None:
        die(f'step 2 did not get to the end of its rules in {db_path}')
    cm = rules['charmaps']
    # Its own name: the loop over the verdicts below has a `state` of its
    # own, which once overwrote this one and lost the NOT RUN line. A
    # state of report_data.CHARMAPS_STATES that goes with the route, as
    # filter_lc_collate_changes.charmaps_drawn draws it.
    cm_state = cm['state']
    lines = []
    why = flc.not_beside(rules)
    if why:
        lines.append((5, 'Rules (step 2) are not set beside each locale: '
                      + why + '.'))
        if cm_state == 'not read':
            # One tree whose charmaps no file holds: never the same ones.
            lines.append((5, 'Character sets (step 2): not compared. '
                          + ' '.join(cm['why'])))
    else:
        said = {}
        for name, (state, basis) in sorted(s11[1].items()):
            key, rule, why, charmap, source = rules['locales'][name]
            line = rule_line(state, VERDICT_WORDS[state, basis], rule, why,
                             charmap)
            if line:
                said.setdefault(line, []).append(name)
        if said:
            lines.append((5, RULES_LEAD))
            for line, names in sorted(said.items(),
                                      key=lambda kv: sorted(kv[1])):
                lines.append((7, ', '.join(map(shown, names)) + ': ' + line))
        else:
            lines.append((5, RULES_NONE))
        if cm_state == 'not run':
            # step 2's reason is a sentence of its own (its NOT RUN).
            lines.append((5, 'Character sets (step 2): not compared. '
                          + cm['why'].rstrip('.') + '.'))
    text = []
    for indent, line in lines:
        text += wrapped(line, indent, indent + 2)
    return text


def rule_line(state, words, rule, why, charmap):
    """The line rules_beside gives one locale, or None: step 11's verdict
    STATE (its WORDS) and step 2's RULE (WHY, CHARMAP). Not compared is
    asked first; each state of either side is named, with no catch-all."""
    if rule == 'not compared':
        known = f'rules (step 2): not compared, {why}'
    elif rule == 'differs':
        known = 'rules (step 2): differ'
    elif rule == 'same':
        known = 'rules (step 2): the same'
    elif rule == 'built in':
        known = f'rules (step 2): none, {why}'
    else:
        die(f'step 2 gave the rules state {rule!r}, which is none of not '
            'compared, differs, same, built in')
    if charmap == 'changed':
        tail = ('; a character its file\'s rules name changed in a charmap '
                '(step 2)')
    elif charmap == 'not compared':
        tail = '; its character set (step 2): not compared'
    elif charmap == 'transliteration':
        tail = ('; a collating element it builds out of a transliteration '
                'is built differently (step 2)')
    elif charmap == 'transliteration not compared':
        tail = ('; the collating elements it builds out of transliterations '
                '(step 2): not compared')
    elif charmap == '-':
        tail = ''
    else:
        die(f'step 2 gave the charmap state {charmap!r}, which is none of '
            'changed, not compared, transliteration, transliteration not '
            'compared, -')
    if state == 'changed':
        if rule == 'differs':
            return 'the order changes, and so do its rules (step 2)' + tail
        if rule == 'same':
            return 'the order changes; its rules (step 2) do not' + tail
        return f'the order changes; {known}' + tail
    if state == 'firm':
        if rule == 'differs':
            return f'{words}; its rules (step 2) differ' + tail
        return None
    if state == 'only new':
        # No database made on the old machine can use it, and step 11
        # says nothing of its order.
        return None
    if state in ('far', 'unmeasured', 'refused', 'only old'):
        return f'{words}; {known}{tail}; this does not show the order'
    die(f'step 11 gave the verdict {state!r}, which is none of '
        f'{", ".join(VERDICTS)}')


def compare(old_path, new_path, tags=None, summary_to=None, characters_to=None,
            charmaps=(('why', ALONE), ('why', ALONE)), sql_to=None,
            files=(None, None)):
    if sql_to:
        try:
            remove_sql(sql_to)
        except OSError as e:
            die(f'cannot write {sql_to}.*.sql: {e}')
    if characters_to:
        # An earlier run's file under this name would read as this run's
        # answer if this one is refused or gives up: it goes first.
        try:
            os.remove(characters_to)
        except FileNotFoundError:
            pass
        except OSError as e:
            die(f'cannot write {characters_to}: {e}')
    digest = corpus_digest()
    old, old_raw = load(old_path, digest, files[0])
    new, new_raw = load(new_path, digest, files[1])
    if old_raw == new_raw:
        die('the two files hold the same measurement, so nothing would be '
            'compared')
    # Which machine is the older, asked of the one function that orders two
    # sides (glibc_locale_data.order): the glibc version, and within one
    # version the build by rpm's own rule -- a distro can change the order
    # inside a major release, as RHEL8 did at glibc-2.28-93, so two builds
    # of one version are a real pair to compare. rpm's rule itself stays in
    # this file (build_parts, rpm_vercmp), which runs alone on a machine.
    try:
        import glibc_locale_data as g
    except ImportError as e:
        die(f'cannot order the two machines ({e}); run the comparison from '
            'this checkout\'s scripts/')
    sides = tuple((d['glibc_version'], d['glibc_build']) for d in (old, new))
    direction = machines_order(sides)
    ov, nv = version_tuple(old['glibc_version']), version_tuple(new['glibc_version'])
    if direction == 'reversed':
        if ov != nv:
            die(f'the OLD file is from {old["glibc_version"]} and the NEW one '
                f'from {new["glibc_version"]}: pass the machine you upgrade '
                'FROM first')
        die(f'the OLD file is from {old["glibc_build"]} and the NEW one from '
            f'{new["glibc_build"]}, an older build of the same glibc: pass '
            'the machine you upgrade FROM first')
    # The tags audit.sh audits. A file measured on another glibc would put
    # another upgrade's changes in this one's report, so it is refused; a tag
    # that names no release, such as a commit id, cannot be checked, and the
    # report says so.
    unchecked = []
    for side, data, tag in zip(('OLD', 'NEW'), (old, new), tags or ()):
        wanted = tag_version(tag)
        if wanted is None:
            unchecked.append(bang('tag_names_no_release',
                                  {'side': side.lower(), 'tag': tag}))
        elif wanted != version_tuple(data['glibc_version']):
            die(f'the {side} file, {data["path"]}, was measured on '
                f'{data["glibc_version"]}, and the {side} tag is {tag}: pass '
                'the measurement of a machine that runs that glibc')
        elif not re.fullmatch(r'glibc \d+\.\d+', data['glibc_version']):
            # version_tuple reads 'glibc 2.34.9000', a development snapshot on
            # the way to 2.35, as 2.34: agreeing on those two numbers does not
            # make it the release the tag names.
            unchecked.append(bang('version_names_no_release', {
                'side': side.lower(), 'version': data['glibc_version'],
                'tag': tag}))

    o, n = old['locales'], new['locales']
    both = sorted(set(o) & set(n))
    only_new = sorted(set(n) - set(o))
    # What happens to a database's text under each locale on each machine,
    # worked out once; a locale glibc refuses on either side is named as
    # that, ahead of what its order says.
    model = TextModel(old, new, both, only_new)
    refused = model.refused
    changed, same, unmeasured = [], [], []
    for name in both:
        if name in refused:
            continue
        if 'error' in o[name] or 'error' in n[name]:
            unmeasured.append(name)
        elif o[name]['corpus'] != n[name]['corpus']:
            # Two orders of different sets of characters cannot be compared,
            # and treating them as changed would name characters that did
            # not move.
            unmeasured.append(name)
        elif (o[name]['order'], o[name]['pairs']) != (n[name]['order'], n[name]['pairs']):
            changed.append(name)
        else:
            same.append(name)
    only_old = sorted(set(o) - set(n))
    # Each locale's sort table decides where both machines' tables could be
    # compared (table_verdicts); step 11's verdict stays where they could
    # not.
    measured11 = set(changed) | set(same)
    # Each machine's charmaps, read once for the check of its strings and,
    # the old one's, for the names (Names, under the old encoding) and SqlWork.
    machines = tuple(MachineCharmaps(c) for c in charmaps)
    (changed, same, unmeasured, firm, by_table, table_found,
     table_names, table_state) = table_verdicts(
         old, new, both, refused, changed, same, unmeasured, machines[0])

    # Locales whose measurements are the same on both sides changed the same
    # way, so each change is worked out once, and every locale measured
    # alike gets the file's rows under one label; the report and the summary
    # print those whose change reads the same under one heading
    # (changes_printed). The changes are worked out before anything is
    # written, and the report, the characters file and, with --summary-to, the
    # summary before any file is, so a record that turns out damaged stops the
    # run before any part of a report is on the screen.
    measured_alike = {}
    for name in changed:
        # The encoding too: the same bytes in the same order are other
        # characters under another encoding, and are named under it. A
        # locale changed by its table alone has nothing of step 11 to read.
        table = by_table.get(name)
        if table and table[1] != 'changed':
            key = ('table', o[name].get('codeset'), table)
        else:
            key = (o[name]['order'], o[name]['pairs'], n[name]['order'],
                   n[name]['pairs'], o[name]['codeset'], table)
        measured_alike.setdefault(key, []).append(name)
    measured = []    # (names, step 11's data or None, its sort table's data,
    #                   how its pairs were compared)
    for names in measured_alike.values():
        table = by_table.get(names[0])
        route = []
        if table and table[1] != 'changed':
            data = None
            route.append('none')
        else:
            data = describe_change(
                old, new, o[names[0]], n[names[0]], machines[0],
                table_gate(old, new, names, table_names, table_state),
                route)
        pairs_by, = route
        measured.append((sorted(names), data, table_data(*table) if table
                         else {'state': 'no line'}, pairs_by))
    # The names PostgreSQL gives the locales, taken from the old machine: a
    # cluster being upgraded had its collations created there.
    pg_names = postgres_names(o)
    # What changed, a group of locales measured alike at a time.
    groups_found = change_groups(measured, o, n)
    # Unchanged only as far as it was measured: some neighbours were not
    # measured at every level (unclassified), so a change in how they are
    # told apart would not show.
    partly = [name for name in same if name not in firm
              and (o[name]['partly'] or n[name]['partly'])]
    # Measured in part: a machine's charmap gives a character to sequences
    # its list of strings lacks. An unchanged one is unchanged only as far
    # as measured too.
    # Named by their bytes: a changed locale of another encoding than UTF-8
    # that the old machine's charmaps give no table for.
    by_bytes = [name for name in changed
                if o[name].get('codeset') != 'UTF-8'
                and charmap_table(machines[0], o[name].get('codeset')) is None]
    lacking, beside = charmap_findings(
        old, new, machines,
        [x for x in changed + same if x in measured11 and x not in firm], firm,
        by_bytes)
    # Every unchanged locale its table did not decide: step 11 measured a
    # sample, and the partly and in-part ones are among these.
    far = len([name for name in same if name not in firm])
    # The route of each firm locale's table, asked once: the bytes ones
    # read no table (16.189), and an identical one picks the closing below.
    routes = {x: table_route(old, new, x)[0] for x in firm
              if x not in ('C', 'POSIX')}
    # Each locale's verdict and what decided it, the changed ones aside
    # (verdicts_by_name), which compare writes into the run's database
    # under audit.sh beside the groups of the changed ones
    # (verdicts_stored): from the lists above, nothing worked out again.
    verdicts = verdicts_by_name(same, firm, unmeasured, refused,
                                only_old, only_new, table_found,
                                {x for x, r in routes.items() if r == 'bytes'})
    # How many locales of each machine fall under each verdict: the report's
    # header, its CHANGED, Unchanged and Only on the new machine lines and
    # its line of totals, and the summary's machines, sort differently, NOT
    # known, Only on the new machine and totals lines, are printed from it
    # by hand; under audit.sh they, and the summary page, draw the same
    # counts from the verdicts and machines written into the run's database
    # (report_data.step11_counts), held to these (verdicts_stored).
    counts = step11_counts(old, new, changed, same, far, unmeasured, refused,
                           only_old, only_new)
    warnings = order_bangs(sides) + unchecked
    check_data = {'control': control_data(old, new),
                  'money': money_data(old, new, both),
                  'postgres_libc': libc_data(old, new),
                  'charmaps': charmaps_data(beside)}
    libc = libc_texts(check_data['postgres_libc'])
    checks = (('control', control_texts(check_data['control'])),
              ('postgres libc above',
               [(text, warning) for text, warning, above in libc if above]),
              ('money', money_texts(check_data['money'])),
              ('postgres libc',
               [(text, warning) for text, warning, above in libc if not above]))
    use, check_data['postgres_use'] = use_texts(model)
    checks += (('postgres use', [(x, isinstance(x, Bang)) for x in use]),)
    ctype, check_data['ctype'] = ctype_texts(old, new, both, refused, model)
    beside += [('ctype', {'text': x}) for x in ctype]
    beside += table_found
    # A side that glibc refuses has no encoding in the model's views, so it
    # never names a locale here: one refused on both sides is never named,
    # nor one only on the new machine that glibc refuses there. One only on
    # the new machine serves the databases made there.
    other = other_encoding_text(both + only_new, model, firm)
    if other:
        beside.append(('other encoding', {'text': other}))
    # closing_state picks 'tables', 'mixed' or 'plain', whose texts
    # (CLOSINGS) are CLOSING_TABLES, CLOSING_MIXED and CLOSING; the comments
    # over the three say when.
    by_tables = any(r == 'identical' for r in routes.values())
    found = run_findings(o, n, warnings, partly, unmeasured, only_old, checks,
                         refused, beside, closing_state(same, firm, by_tables),
                         levels={x: why for x, (r, why) in
                                 table_state[0].items()
                                 if r == 'not measured'})
    answer = Answer(
        counts, only_new,
        [x for kind, d in table_found if kind == 'tables only'
         for x in d['names']],
        named_groups(groups_found, postgres_data(changed, pg_names, o)),
        check_data, {'state': 'not asked'},
        run_bangs(found, {'pg_names': pg_names, 'o': o}),
        output_encoding(), in_part_groups(lacking),
        [d for kind, d in table_found if kind == 'tables not compared'],
        [x for kind, d in table_found if kind == 'tables disagree'
         for x in d['names']], postgres_data(o, pg_names, o), sides,
        {'refused': sorted(refused), 'unmeasured': sorted(unmeasured),
         'only old': only_old}, None)
    sql_files = []
    if sql_to:
        work = SqlWork(table_names, machines[0], model)
        sql_files, sql = sql_drawn(answer, work)
        answer = answer._replace(sql=sql, sql_facts=work.facts)
    partial = characters_to + '.partial' if characters_to else None
    written = []    # what this run wrote, removed again if it gives up
    sql_partials = []

    def give_up(msg):
        # A list half written, or whole beside a summary that is not, is not
        # this run's answer: nothing is left under either name, nor a summary
        # that names a list that is not there; nor a SQL file, nor step 11's
        # rows in the run's database.
        for path in [partial] + written + [x for part, final, t in sql_partials
                                           for x in (part, final)]:
            if path:
                try:
                    os.remove(path)
                except OSError:
                    pass
        die(msg + (verdicts_removed(os.environ[g.RUN_DB_ENV]) if stored
                   else ''))

    # What step 11 found, into the run's database (verdicts_stored), before any
    # file: the report, the summary, the characters file and the SQL files are
    # printed from what is read back of it. By hand, with no run's database,
    # from what is in memory.
    failed, stored, stored_files = verdicts_stored(
        old_raw, new_raw, verdicts,
        {x: o[x].get('codeset') or 'unknown' for x in verdicts if x in o},
        groups_found, answer, sql_files, characters_to)
    if failed:
        give_up(failed)
    if stored:
        answer, sql_files = stored, stored_files
    sql_partials += [(sql_paths(sql_to, enc) + '.partial',
                      sql_paths(sql_to, enc), text)
                     for enc, text, ident, tests in sql_files]
    printing = Printing(answer.encoding, characters_to)
    try:
        report = report_text(answer, printing, sql_to)
        # Its `!!` blocks, each with its kind (report_blocks): a block with
        # no kind, or that is not the run's in its place, stops the
        # comparison before a file is written.
        blocks = report_blocks(report)
        if [(b.kind, b.data, text) for b, text in blocks] != [
                (kind, data, str(bang_block(kind, data, printing)))
                for kind, data in answer.bangs]:
            raise LookupError('the report prints its `!!` otherwise than the '
                              'run holds them')
        brief = summary_text(answer, printing) if summary_to else None
        # Worked out where no file is asked for too: note_held holds the
        # report's note to its rows.
        every = characters_text(answer, printing)
    except BaseException:
        if stored:
            verdicts_removed(os.environ[g.RUN_DB_ENV])
        raise

    if characters_to:
        # The report and the summary say how many characters and pairs changed
        # and name this file. The first file written, so that a list that
        # cannot be written stops the run before anything points at it; written
        # under another name, and given its own only once the summary is
        # written too.
        try:
            with open(partial, 'w', encoding='utf-8') as f:
                f.writelines(line + '\n' for line in every)
        except OSError as e:
            give_up(f'cannot write {characters_to}: {e}')
    for part, final, text in sql_partials:
        try:
            with open(part, 'w', encoding='ascii') as f:
                f.write(text)
        except OSError as e:
            give_up(f'cannot write {final}: {e}')
    if summary_to:
        # Written before the report, so that a summary that cannot be written
        # stops the run with no report on the screen, like damage does.
        try:
            with open(summary_to, 'w', encoding='utf-8') as f:
                f.write('\n'.join(brief) + '\n')
        except OSError as e:
            give_up(f'cannot write {summary_to}: {e}')
        written.append(summary_to)
    if characters_to:
        try:
            os.replace(partial, characters_to)
        except OSError as e:
            give_up(f'cannot write {characters_to}: {e}')
        written.append(characters_to)
    for part, final, text in sql_partials:
        try:
            os.replace(part, final)
        except OSError as e:
            give_up(f'cannot write {final}: {e}')
    for line in report:
        print(line)
    # By hand, with no run's database, each `!!` block is written as data
    # to the file the caller names once it is printed, never before: a run
    # that stops before the report would have written a block it never
    # printed.
    if not os.environ.get(g.RUN_DB_ENV):
        report_warnings(blocks, g)
    return 0


def main():
    # The RHEL8 note is taken from the docstring, so that there is one copy.
    note = next((p for p in __doc__.split('\n\n') if p.startswith('On RHEL8')), None)
    ap = argparse.ArgumentParser(
        description='Measure how every locale on this machine sorts, or '
                    'compare two\nmachines\' measurements. --extract packs '
                    'the measurement with the\nmachine\'s locale sources and '
                    'charmaps, or the reason it could not,\nfor audit.sh.',
        epilog=note, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--compare', nargs=2, metavar=('OLD', 'NEW'),
                    help='compare the outputs of two machines, the one you '
                         'upgrade from first, decide each locale by its '
                         'compiled sort table where both files hold one, and '
                         'name the characters and other strings that moved '
                         'and those whose character rules (LC_CTYPE) change')
    ap.add_argument('--tags', nargs=2, metavar=('OLD_TAG', 'NEW_TAG'),
                    help='with --compare: the glibc tags of the pair audited, '
                         'as audit.sh passes them; a file measured on another '
                         'glibc than its tag is refused')
    ap.add_argument('--files', nargs=2, metavar=('OLD_FILE', 'NEW_FILE'),
                    help='with --compare: the machines\' files OLD and NEW '
                         'came in, as audit.sh was given them; what is wrong '
                         'in one is said of its file')
    ap.add_argument('--summary-to', metavar='FILE',
                    help='with --compare or --report: also write the report '
                         'in brief to FILE, as audit.sh\'s summary prints '
                         'it (with --report, after a `!!` if its run did '
                         'not end)')
    ap.add_argument('--characters-to', metavar='FILE',
                    help='with --compare: also write every character, other '
                         'string and pair found, by locale, to FILE '
                         '(tab-separated)')
    ap.add_argument('--report', metavar='RUN_DB',
                    help='print step 11\'s report from the run\'s database '
                         'audit.sh made (run.<pair>.sqlite), as audit.sh '
                         'prints it, after a `!!` if that run did not end')
    ap.add_argument('--rules-beside', metavar='RUN_DB',
                    help='print the lines that set step 2\'s rules '
                         'beside step 11\'s verdicts, both from the run\'s '
                         'database, as audit.sh prints them')
    ap.add_argument('--sql-to', metavar='PREFIX',
                    help='with --compare: also write PREFIX.<ENCODING>.sql, '
                         'one SQL file per database encoding with the tests '
                         'found, to run on both servers and read with '
                         'confirm_sql.py read')
    for side in ('old', 'new'):
        cm = ap.add_mutually_exclusive_group()
        cm.add_argument(f'--{side}-charmaps', metavar='DIR',
                        help=f'with --compare: the {side} machine\'s charmaps, '
                             'as --unpack lays them out, to check the strings '
                             'it measured against'
                             + ('; they also name the strings of a locale '
                                'not in UTF-8' if side == 'old' else ''))
        cm.add_argument(f'--{side}-no-charmaps', metavar='WHY',
                        help=f'with --compare: why the {side} machine\'s '
                             'charmaps are not given, for the report')
    ap.add_argument('--jobs', type=int,
                    help='processes to measure with (default: one per CPU, '
                         'fewer when half the free memory does not hold them)')
    ap.add_argument('--extract', action='store_true',
                    help='measure, and write one compressed file with the '
                         'measurement, this machine\'s locale sources and '
                         'charmaps, and its glibc build (> old.tar)')
    ap.add_argument('--unpack', nargs=2, metavar=('FILE', 'DIR'),
                    help='check a file --extract wrote and lay it out in DIR, '
                         'which must not exist, for audit.sh')
    ap.add_argument('--remove-sql', metavar='PREFIX',
                    help='remove the SQL files --sql-to PREFIX writes, and '
                         'nothing else, for audit.sh')
    args = ap.parse_args()
    charmaps, given = [], False
    for side in ('old', 'new'):
        folder = getattr(args, f'{side}_charmaps')
        why = getattr(args, f'{side}_no_charmaps')
        given = given or folder is not None or why is not None
        if why is not None and not why.strip():
            die(f'--{side}-no-charmaps needs a reason that prints')
        charmaps.append(('dir', folder) if folder is not None
                        else ('why', why if why is not None else ALONE))
    if (args.tags or args.files or args.characters_to or args.sql_to
            or given) and not args.compare:
        die('--tags, --files, --characters-to, --sql-to '
            'and the charmaps options go with --compare')
    if args.summary_to and not (args.compare or args.report):
        die('--summary-to goes with --compare or --report')
    if sum(map(bool, (args.extract, args.compare, args.unpack, args.report,
                      args.rules_beside, args.remove_sql))) > 1:
        die('--extract, --compare, --unpack, --report, --rules-beside and '
            '--remove-sql are six different runs; give one')
    if args.remove_sql:
        try:
            remove_sql(args.remove_sql)
        except OSError as e:
            die(f'cannot remove {args.remove_sql}.*.sql: {e}')
        return 0
    if args.report or args.rules_beside:
        # Ctrl-C ends these, which audit.sh calls to print, with no traceback,
        # as it ends audit.sh.
        import signal
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    if args.report:
        return print_stored(args.report, args.summary_to)
    if args.rules_beside:
        return rules_beside(args.rules_beside)
    if args.unpack:
        return unpack(*args.unpack)
    if args.compare:
        return compare(*args.compare, tags=args.tags,
                       summary_to=args.summary_to,
                       characters_to=args.characters_to,
                       charmaps=tuple(charmaps), sql_to=args.sql_to,
                       files=args.files or (None, None))
    if args.jobs is not None and args.jobs < 1:
        die('--jobs must be at least 1')
    jobs = args.jobs or default_jobs()
    if args.extract:
        return extract(jobs)
    text, out, seconds = measure(jobs)
    sys.stdout.write(text)
    return finished(out, seconds, len(text))


if __name__ == '__main__':
    # glibc_locale_data.order imports this module by name for rpm's rule;
    # run as a script it is __main__, and that import would load it a second
    # time.
    sys.modules.setdefault('locale_order', sys.modules[__name__])
    sys.exit(main())
