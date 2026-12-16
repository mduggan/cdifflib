cdifflib
========
  [<img src="https://travis-ci.org/mduggan/cdifflib.svg?branch=master">](https://travis-ci.org/mduggan/cdifflib/)

Python [difflib](https://docs.python.org/3/library/difflib.html) sequence
matcher reimplemented in C.

Actually only contains reimplemented parts.  Creates a `CSequenceMatcher` type
which inherets most functions from `difflib.SequenceMatcher`.

`cdifflib` is between 4x and 90x the speed of the pure python `difflib`,
with the biggest gains on large inputs with many repeated lines (like source
code).  See [Performance](#performance).

Performance
-----------
![Time to diff two similar streams for difflib, cydifflib, cdifflib 1.2.9 and cdifflib 2.0.0 at 1k, 10k and 100k lines; cdifflib 2.0.0 is fastest in every case](docs/benchmark.svg)

Time to construct a matcher and get its matching blocks for two similar
streams of lines (lower is better).  Each figure is the best of enough runs to
take at least 3 seconds (minimum 3), on an Apple M2 Pro with Python 3.15.2.
All four implementations find the same differences.

| Streams | Lines | difflib | cydifflib 1.2.0 | cdifflib 1.2.9 | **cdifflib 2.0.0** | 2.0.0 vs difflib |
|---|--:|--:|--:|--:|--:|--:|
| Uniform | 1,000 | 0.40 ms | 0.19 ms | 0.23 ms | **0.10 ms** | 4x |
| Uniform | 10,000 | 9.4 ms | 14 ms | 4.7 ms | **1.3 ms** | 7x |
| Uniform | 100,000 | 170 ms | 1.56 s | 76 ms | **16 ms** | 11x |
| Realistic | 1,000 | 2.6 ms | 0.28 ms | 1.3 ms | **0.13 ms** | 20x |
| Realistic | 10,000 | 464 ms | 54 ms | 259 ms | **6.2 ms** | 75x |
| Realistic | 100,000 | 60.47 s | 6.04 s | 34.47 s | **662 ms** | 91x |
| Realistic, autojunk | 1,000 | 0.58 ms | 0.27 ms | 0.30 ms | **0.10 ms** | 6x |
| Realistic, autojunk | 10,000 | 21 ms | 35 ms | 11 ms | **1.8 ms** | 12x |
| Realistic, autojunk | 100,000 | 1.55 s | 2.01 s | 842 ms | **41 ms** | 37x |

* **Uniform** streams are unique random 60-character lines, with 1% of lines
  replaced.
* **Realistic** streams look more like source code: repeated blank lines,
  braces, returns and so on, varied line lengths, and changes made as hunks
  that insert, delete, replace or move lines (one hunk per 100 lines).
* **autojunk** is `difflib`'s heuristic that ignores very common lines.  It is
  on by default in `SequenceMatcher`; the other rows turn it off, which is
  where repeated lines are most expensive.

To reproduce a row (`-c` adds `difflib`, `-o` adds another implementation):
```
python tests/cdifflib_tests.py -m realistic -l 10000 -d 100 -n 50 -c -o cydifflib.SequenceMatcher
```
Run `python tests/cdifflib_tests.py --help` for all the options.

To regenerate the whole table and chart, run `tools/benchmark_sweep.py`
(writes `docs/benchmark.json`; see its `--help` for comparing against an older
build), then `tools/plot_benchmark.py` (writes `docs/benchmark.svg` and prints
the table; needs `matplotlib`).

Limitations
-----------
Works with Python 3.11+.

* The C code works on lists, so `CSequenceMatcher` converts any other
  sequence or iterable to a `list` when it is set (in the constructor,
  `set_seqs`, `set_seq1` and `set_seq2`).  Results are the same as `difflib`,
  but `.a` and `.b` are lists: for string inputs, `s.a[0:2]` is `['a', 'b']`
  rather than `'ab'`.  Unlike `difflib`, generators are accepted.
* Elements must be hashable, and unhashable ones raise `TypeError` when the
  sequences are set rather than when matching starts.
* `get_matching_blocks()` runs entirely in C, so overriding
  `find_longest_match()` in a subclass does not change it (or `get_opcodes()`,
  `ratio()`, etc.) as it would with `difflib`.
* On free-threaded Python builds, importing the module re-enables the GIL.

Usage
-----
Can be used just like the `difflib.SequenceMatcher` as long as you pass lists.  These examples are right out of the [difflib docs](https://docs.python.org/3/library/difflib.html):
```Python
>>> from cdifflib import CSequenceMatcher
>>> s = CSequenceMatcher(None, ' abcd', 'abcd abcd')
>>> s.find_longest_match(0, 5, 0, 9)
Match(a=1, b=0, size=4)
>>> s = CSequenceMatcher(lambda x: x == " ",
...                      "private Thread currentThread;",
...                      "private volatile Thread currentThread;")
>>> print(round(s.ratio(), 3))
0.866
```

It's completely compatible, so you can replace the difflib version on startup
and then other libraries will use CSequenceMatcher too, eg:
```Python
from cdifflib import CSequenceMatcher
import difflib
difflib.SequenceMatcher = CSequenceMatcher
import library_that_uses_difflib

# Now the library will transparantely be using the C SequenceMatcher - other
# things remain the same
library_that_uses_difflib.do_some_diffing()
```


Making
------
Set up dev environment:
```
make venv
source .venv/bin/activate
```

To build/install into the venv:
```
make build
make install
```

To test:
```
make test
```

License etc
-----------
This code lives at https://github.com/mduggan.  See LICENSE for the license.


Changelog
---------
* 2.0.0 - Major update - drop Py2, make API match py3 difflib, more tests, significant speedups
* 1.2.9 - Repackage again, no code change (#13)
* 1.2.8 - Bump to fix version number in py file, no code change
* 1.2.7 - Update for newer pythons (#12)
* 1.2.6 - Clear state correctly when replacing seq1 (#10)
* 1.2.5 - Fix some memory leaks (#7)
* 1.2.4 - Repackage yet again using twine for pypi upload (no binary changes)
* 1.2.3 - Repackage again with changelog update and corrected src package (no binary changes)
* 1.2.2 - Repackage to add README.md in a way pypi supports (no binary changes)
* 1.2.1 - Fix bug for longer sequences with "autojunk"
* 1.2.0 - Python 3 support for other versions
* 1.1.0 - Added Python 3.6 support (thanks Bclavie)
* 1.0.4 - Changes to make it compile on MSVC++ compiler, no change for other platforms
* 1.0.2 - Bugfix - also replace set_seq1 implementation so `difflib.compare` works with a `CSequenceMatcher`
* 1.0.1 - Implement more bits in c to squeeze a bit more speed out
* 1.0.0 - First release
