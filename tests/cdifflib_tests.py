#!/usr/bin/env python
import random
import pytest

import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))

from cdifflib import CSequenceMatcher
from difflib import SequenceMatcher


##
# A function to count lines of difference using a provided SequenceMatcher
# class.
#
def linecount(smclass, s1, s2, autojunk=False):
    linecount = 0
    sm = smclass(None, s1, s2, autojunk=autojunk)
    i = 0
    j = 0
    for ai, bj, n in sm.get_matching_blocks():
        linecount += max(ai - i, bj - j)
        i, j = ai + n, bj + n
    return linecount


def profile_sequence_matcher(smclass, a, b, n, autojunk=False):
    import time

    times = []
    for i in range(0, n):
        t0 = time.perf_counter()
        out = linecount(smclass, a, b, autojunk)
        times.append(time.perf_counter() - t0)
    times.sort()
    print(
        "Diff from %s.%s is %d  (best %.3fms, median %.3fms over %d runs)"
        % (
            smclass.__module__,
            smclass.__name__,
            out,
            times[0] * 1000,
            times[len(times) // 2] * 1000,
            n,
        )
    )
    return out


def print_stats(prof):
    print("Top 10 by cumtime:")
    prof.sort_stats("cumulative")
    prof.print_stats(10)
    print("Top 10 by selftime:")
    prof.sort_stats("time")
    prof.print_stats(10)


def generate_similar_streams(nlines, ndiffs):
    lines = [None] * nlines
    chars = [chr(x) for x in range(32, 126)]
    for l in range(len(lines)):
        lines[l] = "".join([random.choice(chars) for x in range(60)])
    orig = list(lines)
    for r in range(ndiffs):
        row = random.randint(0, len(lines) - 1)
        lines[row] = "".join([random.choice(chars) for x in range(60)])
    return orig, lines


# Lines that appear over and over in real source files.  Weighted roughly by
# how common they are: blank lines dominate, closing braces etc. follow.
_BOILERPLATE = [
    ("", 60),
    ("}", 12),
    ("    }", 10),
    ("        }", 8),
    ("            }", 4),
    ("{", 4),
    ("    {", 3),
    ("    return 0;", 3),
    ("        return;", 2),
    ("    else", 2),
    ("        break;", 2),
    ("#endif", 2),
    (" */", 3),
    ("/*", 2),
    ("    pass", 2),
    ("        return None", 2),
    ("    try:", 1),
    ("    except Exception:", 1),
    ("        continue", 1),
    ("#", 2),
]

_WORDS = (
    "self value result index count buffer node item key data len size "
    "error status config path name obj list dict ret tmp ctx req resp "
    "handle parse update init get set add remove check build write read "
    "if for while return elif else not and or in is None True False"
).split()

_OPS = [" = ", " == ", " += ", "(", ")", ", ", ".", "[", "]", ": ", " + ", " - "]


def _random_code_line(rnd):
    """A plausible-looking line of code: indentation plus words/operators,
    with a length distribution that skews short like real source."""
    indent = "    " * min(int(rnd.expovariate(0.7)), 6)
    ntok = max(1, int(rnd.gauss(7, 4)))
    toks = []
    for _ in range(ntok):
        if toks and rnd.random() < 0.4:
            toks.append(rnd.choice(_OPS))
        elif rnd.random() < 0.1:
            toks.append(str(rnd.randint(0, 1000)))
        else:
            toks.append(rnd.choice(_WORDS))
    return indent + "".join(toks)


def _random_hunk_size(rnd):
    """Most hunks are a line or two; occasionally much larger."""
    return min(1 + int(rnd.expovariate(0.35)), 60)


def generate_realistic_streams(nlines, ndiffs, seed=None):
    """Generate two similar line streams that look more like real files.

    Compared with generate_similar_streams this:
      * repeats lines (blank lines, braces, returns and a pool of recurring
        statements), so b2j has long index lists like real input does;
      * varies line length and content (code-ish tokens, not uniform
        random characters);
      * applies changes as hunks of varying size that insert, delete or
        replace lines (and occasionally move a block), so the two streams
        drift out of alignment.

    ndiffs is the number of hunks.
    """
    rnd = random.Random(seed) if seed is not None else random
    boiler, weights = zip(*_BOILERPLATE)
    # Statements that recur a handful of times through a file (imports,
    # logging calls, common idioms).
    recurring = [_random_code_line(rnd) for _ in range(max(10, nlines // 50))]

    def new_line():
        r = rnd.random()
        if r < 0.30:
            return rnd.choices(boiler, weights)[0]
        if r < 0.40:
            return rnd.choice(recurring)
        return _random_code_line(rnd)

    orig = [new_line() for _ in range(nlines)]
    lines = list(orig)
    for _ in range(ndiffs):
        if not lines:
            break
        size = _random_hunk_size(rnd)
        pos = rnd.randint(0, len(lines) - 1)
        kind = rnd.random()
        if kind < 0.35:  # replace
            lines[pos : pos + size] = [new_line() for _ in range(size)]
        elif kind < 0.65:  # insert
            lines[pos:pos] = [new_line() for _ in range(size)]
        elif kind < 0.95:  # delete
            del lines[pos : pos + size]
        else:  # move a block elsewhere
            block = lines[pos : pos + size]
            del lines[pos : pos + size]
            dest = rnd.randint(0, len(lines))
            lines[dest:dest] = block
    return orig, lines


def assertNearlyEqual(x, y):
    """Simple test to make sure floats are close"""
    assert abs(x - y) < 1e-5


@pytest.fixture()
def test_streams():
    random.seed(1234)
    streama, streamb = generate_similar_streams(2000, 200)
    yield streama, streamb


def testCDifflibVsDifflibRandom(test_streams):
    """Test cdifflib gets same answer as difflib on semi-random sequence of lines"""
    cdiff = linecount(CSequenceMatcher, test_streams[0], test_streams[1])
    diff = linecount(SequenceMatcher, test_streams[0], test_streams[1])
    assert cdiff != 0
    assert cdiff == diff


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
@pytest.mark.parametrize("autojunk", [False, True])
def testCDifflibVsDifflibRealistic(seed, autojunk):
    """Matching blocks agree with difflib on realistic streams, which have
    many repeated lines and insert/delete hunks."""
    a, b = generate_realistic_streams(3000, 60, seed)
    cm = CSequenceMatcher(None, a, b, autojunk=autojunk)
    pm = SequenceMatcher(None, a, b, autojunk=autojunk)
    assert list(cm.get_matching_blocks()) == list(pm.get_matching_blocks())
    for alo, ahi, blo, bhi in [(0, len(a), 0, len(b)), (100, 900, 50, 1200)]:
        assert cm.find_longest_match(alo, ahi, blo, bhi) == pm.find_longest_match(
            alo, ahi, blo, bhi
        )


def testCDifflibVsDifflibFuzzTies():
    """Tiny alphabets make for lots of equal-length matches, checking that
    ties are broken exactly as difflib does."""
    rnd = random.Random(42)
    for _ in range(300):
        alpha = rnd.randint(1, 4)
        a = [rnd.randrange(alpha) for _ in range(rnd.randint(0, 120))]
        b = [rnd.randrange(alpha) for _ in range(rnd.randint(0, 120))]
        autojunk = rnd.random() < 0.5
        cm = CSequenceMatcher(None, a, b, autojunk=autojunk)
        pm = SequenceMatcher(None, a, b, autojunk=autojunk)
        assert list(cm.get_matching_blocks()) == list(pm.get_matching_blocks())
        for _ in range(5):
            alo = rnd.randint(0, len(a))
            ahi = rnd.randint(alo, len(a))
            blo = rnd.randint(0, len(b))
            bhi = rnd.randint(blo, len(b))
            assert cm.find_longest_match(alo, ahi, blo, bhi) == pm.find_longest_match(
                alo, ahi, blo, bhi
            )


@pytest.mark.parametrize("seed", [1, 2, 3])
def testCDifflibVsDifflibWithJunk(seed):
    """With an isjunk function, matches extend over junk just like difflib."""
    a, b = generate_realistic_streams(2000, 40, seed)

    def isjunk(line):
        return line.strip() in ("", "}", "{")

    for autojunk in (False, True):
        cm = CSequenceMatcher(isjunk, a, b, autojunk=autojunk)
        pm = SequenceMatcher(isjunk, a, b, autojunk=autojunk)
        assert cm.bjunk == pm.bjunk
        assert cm.bpopular == pm.bpopular
        assert cm.b2j == pm.b2j
        assert cm.get_matching_blocks() == pm.get_matching_blocks()
        # A second call returns the same (cached) list of Match objects
        assert cm.get_matching_blocks() == pm.get_matching_blocks()
        assert cm.get_opcodes() == pm.get_opcodes()
        assert cm.find_longest_match(0, 500, 0, 700) == pm.find_longest_match(
            0, 500, 0, 700
        )
    # The README example
    s = CSequenceMatcher(
        lambda x: x == " ",
        "private Thread currentThread;",
        "private volatile Thread currentThread;",
    )
    assertNearlyEqual(s.ratio(), 0.8656716417910447)


def testFindLongestMatchBounds():
    """Out-of-range bounds raise instead of reading past the lists."""
    s = CSequenceMatcher(None, list("abcd"), list("bcde"))
    assert s.find_longest_match(0, 4, 0, 4) == (1, 0, 3)
    assert s.find_longest_match(2, 1, 0, 4) == (2, 0, 0)
    for bounds in [(0, 5, 0, 4), (-1, 4, 0, 4), (0, 4, 0, 99), (0, 4, -3, 4)]:
        with pytest.raises(IndexError):
            s.find_longest_match(*bounds)


def testFindLongestMatchDefaults():
    """Default arguments behave like difflib's (Python 3.9+)."""
    a, b = generate_realistic_streams(1000, 30, 5)
    cm = CSequenceMatcher(None, a, b)
    pm = SequenceMatcher(None, a, b)
    calls = [
        {},
        {"alo": 100},
        {"ahi": 400},
        {"blo": 50, "bhi": 600},
        {"alo": 10, "ahi": None, "blo": 20, "bhi": None},
    ]
    for kwargs in calls:
        assert cm.find_longest_match(**kwargs) == pm.find_longest_match(**kwargs)
    assert cm.find_longest_match() == cm.find_longest_match(0, len(a), 0, len(b))
    assert cm.find_longest_match(5, None, 7) == pm.find_longest_match(5, None, 7)


def testErrorsPropagate():
    """Exceptions from __eq__ and isjunk reach the caller."""

    class Boom(Exception):
        pass

    class BadEq:
        def __init__(self, v):
            self.v = v

        def __hash__(self):
            return hash(self.v)

        def __eq__(self, other):
            raise Boom()

    # Equal hashes but distinct objects, so matching has to call __eq__.
    with pytest.raises(Boom):
        list(CSequenceMatcher(None, [BadEq(1)], [BadEq(1)]).get_matching_blocks())

    def isjunk(x):
        raise Boom()

    with pytest.raises(Boom):
        CSequenceMatcher(isjunk, ["a"], ["b"])


def testCDifflibVsDifflibIdentical(test_streams):
    """Test cdifflib gets 0 difference on the same sequence of lines"""
    cdiff = linecount(CSequenceMatcher, test_streams[0], test_streams[0])
    assert cdiff == 0
    cdiff = linecount(CSequenceMatcher, test_streams[1], test_streams[1])
    assert cdiff == 0


def testCDifflibWithEmptyInput(test_streams):
    """Test cdifflib gets correct difference vs empty stream"""
    cdiff = linecount(CSequenceMatcher, [], [])
    assert cdiff == 0
    cdiff = linecount(CSequenceMatcher, test_streams[0], [])
    assert cdiff == len(test_streams[0])
    cdiff = linecount(CSequenceMatcher, [], test_streams[1])
    assert cdiff == len(test_streams[1])


def testCDifflibWithBadTypes(test_streams):
    """Check cdifflib raises the same type complaints as difflib"""
    with pytest.raises(TypeError):
        linecount(CSequenceMatcher, None, test_streams[1])
    with pytest.raises(TypeError):
        linecount(SequenceMatcher, None, test_streams[1])
    with pytest.raises(TypeError):
        linecount(CSequenceMatcher, test_streams[0], 1)
    with pytest.raises(TypeError):
        linecount(SequenceMatcher, test_streams[0], 1)
    with pytest.raises(TypeError):
        linecount(SequenceMatcher, test_streams[0], [{}, {}])
    with pytest.raises(TypeError):
        linecount(SequenceMatcher, [set([])], [1])


def testCDifflibWithNonLists(test_streams):
    """Check cdifflib handles non-list types the same as difflib"""
    cdiff = linecount(CSequenceMatcher, "not a list", "also not a list")
    diff = linecount(SequenceMatcher, "not a list", "also not a list")
    assert diff == cdiff
    assert cdiff == 5

    def gena():
        for x in test_streams[0]:
            yield x

    def genb():
        for x in test_streams[1]:
            yield x

    cdiff = linecount(CSequenceMatcher, gena(), genb())
    # actually difflib doesn't handle generators, just check cdiff result.
    assert cdiff > 0


def testCDifflibWithBug5Data():
    """Check cdifflib returns the same result for bug #5
    (autojunk handling issues)"""
    import testdata

    # note: convert both to lists for Python 3.3
    sm = SequenceMatcher(None, testdata.a5, testdata.b5)
    difflib_matches = list(sm.get_matching_blocks())

    sm = CSequenceMatcher(None, testdata.a5, testdata.b5)
    cdifflib_matches = list(sm.get_matching_blocks())

    assert difflib_matches == cdifflib_matches


def testSeq1ResetsCorrectly():
    s = CSequenceMatcher(None, "abcd", "bcde")
    assertNearlyEqual(s.ratio(), 0.75)
    s.set_seq1("bcde")
    assertNearlyEqual(s.ratio(), 1.0)


def main():
    from optparse import OptionParser
    import time

    parser = OptionParser(
        description="Test the C version of difflib. Either "
        "specify files, or leave empty for auto-generated "
        "random lines",
        usage="Usage: %prog [options] [file1 file2]",
    )
    parser.add_option(
        "-n",
        "--niter",
        dest="niter",
        type="int",
        help="num of iterations (default=%default)",
        default=1,
    )
    parser.add_option(
        "-l",
        "--lines",
        dest="lines",
        type="int",
        help="num of lines to generate if no files specified (default=%default)",
        default=20000,
    )
    parser.add_option(
        "-d",
        "--diffs",
        dest="diffs",
        type="int",
        help="num of random lines to change if no files specified (default=%default)",
        default=200,
    )
    parser.add_option(
        "-m",
        "--mode",
        dest="mode",
        choices=["realistic", "uniform"],
        default="realistic",
        help="stream generator: 'realistic' (repeated lines, varied "
        "lengths, insert/delete/replace hunks) or 'uniform' (unique random "
        "60-char lines, replacements only) (default=%default)",
    )
    parser.add_option(
        "-s",
        "--seed",
        dest="seed",
        type="int",
        default=1234,
        help="random seed for generated streams (default=%default)",
    )
    parser.add_option(
        "-j",
        "--autojunk",
        dest="autojunk",
        default=False,
        action="store_true",
        help="enable autojunk heuristic (difflib's default; off by default here)",
    )
    parser.add_option(
        "-p",
        "--profile",
        dest="profile",
        default=False,
        action="store_true",
        help="run in the python profiler and print results",
    )
    parser.add_option(
        "-c",
        "--compare",
        dest="compare",
        default=False,
        action="store_true",
        help="also run the non-c difflib to compare outputs",
    )
    parser.add_option(
        "-o",
        "--other",
        dest="other",
        action="append",
        default=[],
        metavar="MODULE.CLASS",
        help="also time another difflib-compatible SequenceMatcher class, "
        "e.g. cydifflib.SequenceMatcher (can be repeated)",
    )
    parser.add_option(
        "-y",
        "--yep",
        dest="yep",
        default=False,
        action="store_true",
        help="use yep to profile the c code",
    )

    (opts, args) = parser.parse_args()

    start = int(time.time())

    if opts.niter < 1:
        parser.error("Need to do at least 1 iteration..")

    if args:
        if len(args) != 2:
            parser.error("Need exactly 2 files to compare.")
        try:
            print("Reading input files...")
            s1 = open(args[0]).readlines()
            s2 = open(args[1]).readlines()
        except (IOError, OSError):
            parser.error("Couldn't load input files %s and %s" % (args[0], args[1]))
    else:
        print("Generating %s random similar streams..." % opts.mode)
        if opts.mode == "uniform":
            random.seed(opts.seed)
            s1, s2 = generate_similar_streams(opts.lines, opts.diffs)
        else:
            s1, s2 = generate_realistic_streams(opts.lines, opts.diffs, opts.seed)
        print(
            "  %d vs %d lines, %d / %d distinct"
            % (len(s1), len(s2), len(set(s1)), len(set(s2)))
        )

    # shonky, but saves time..
    sys.path.append("build/lib.macosx-15.0-arm64-cpython-315/")

    if opts.yep:
        import yep

        yep.start("cdifflib.prof")

    if opts.profile:
        import cProfile
        import pstats

        fn = "cdifflib_%d.prof" % start
        print("Profiling cdifflib.CSequenceMatcher...")
        cProfile.runctx(
            "p(sm,a,b,n)",
            dict(p=profile_sequence_matcher),
            dict(a=s1, b=s2, n=opts.niter, sm=CSequenceMatcher),
            fn,
        )
        print_stats(pstats.Stats(fn))

        if opts.compare:
            fn = "difflib_%d.prof" % start
            print("Profiling difflib.SequenceMatcher...")
            cProfile.runctx(
                "p(sm,a,b,n)",
                dict(p=profile_sequence_matcher),
                dict(a=s1, b=s2, n=opts.niter, sm=SequenceMatcher),
                fn,
            )
            print_stats(pstats.Stats(fn))

    else:
        print("Running cdifflib.CSequenceMatcher %d times..." % opts.niter)
        cout = profile_sequence_matcher(
            CSequenceMatcher, s1, s2, opts.niter, opts.autojunk
        )
        if opts.compare:
            print("Running difflib.SequenceMatcher %d times..." % opts.niter)
            pout = profile_sequence_matcher(
                SequenceMatcher, s1, s2, opts.niter, opts.autojunk
            )
            if cout != pout:
                print("MISMATCH between cdifflib and difflib!")
                sys.exit(1)
        for name in opts.other:
            import importlib

            modname, _, clsname = name.rpartition(".")
            smclass = getattr(importlib.import_module(modname), clsname)
            print("Running %s %d times..." % (name, opts.niter))
            oout = profile_sequence_matcher(smclass, s1, s2, opts.niter, opts.autojunk)
            if cout != oout:
                print("MISMATCH between cdifflib and %s!" % name)
                sys.exit(1)

    if opts.yep:
        yep.stop()


if __name__ == "__main__":
    main()
