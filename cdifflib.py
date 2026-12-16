"""
Module cdifflib -- c implementation of difflib.

Class CSequenceMatcher:
    A faster version of difflib.SequenceMatcher.  Reimplements a single
    bottleneck function - find_longest_match - in native C.  The rest of the
    implementation is inherited.
"""

__all__ = ["CSequenceMatcher", "__version__"]

__version__ = "2.0.0"

from collections import deque as _deque
from difflib import SequenceMatcher as _SequenceMatcher
from difflib import Match as _Match
import _cdifflib


class CSequenceMatcher(_SequenceMatcher):
    def __init__(self, isjunk=None, a="", b="", autojunk=True):
        """Construct a CSequenceMatcher.

        Simply wraps the difflib.SequenceMatcher.
        """
        _SequenceMatcher.__init__(self, isjunk, a, b, autojunk)

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        """Find longest matching block in a[alo:ahi] and b[blo:bhi].

        By default it will find the longest match in the entirety of a and b,
        as with difflib.SequenceMatcher.find_longest_match.

        Wrapper for the C implementation of this function.
        """
        if ahi is None:
            ahi = len(self.a)
        if bhi is None:
            bhi = len(self.b)
        besti, bestj, bestsize = _cdifflib.find_longest_match(self, alo, ahi, blo, bhi)
        return _Match(besti, bestj, bestsize)

    def set_seq1(self, a):
        """Same as SequenceMatcher.set_seq1, but check for non-list inputs
        implementation."""
        if a is self.a:
            return
        self.a = a
        if not isinstance(self.a, list):
            self.a = list(self.a)
        # Types must be hashable to work in the c layer.  This will raise if
        # list items are *not* hashable.  (deque with maxlen=0 just consumes
        # the iterator at C speed.)
        _deque(map(hash, self.a), maxlen=0)
        self.matching_blocks = self.opcodes = None

    def set_seq2(self, b):
        """Same as SequenceMatcher.set_seq2, but uses the c chainb
        implementation.
        """
        if b is self.b and hasattr(self, "isbjunk"):
            return
        self.b = b
        if not isinstance(self.a, list):
            self.a = list(self.a)
        if not isinstance(self.b, list):
            self.b = list(self.b)

        # Types must be hashable to work in the c layer.  a was checked by
        # set_seq1, and chain_b raises TypeError for unhashable items of b.

        self.matching_blocks = self.opcodes = None
        self.fullbcount = None
        junk, popular = _cdifflib.chain_b(self)
        # Same attributes as difflib.SequenceMatcher; the C code reads bjunk.
        self.bjunk = junk
        self.bpopular = popular
        # Kept for backward compatibility (difflib dropped these in 3.x).
        self.isbjunk = junk.__contains__
        self.isbpopular = popular.__contains__

    def get_matching_blocks(self):
        """Same as SequenceMatcher.get_matching_blocks, but calls through to a
        faster loop for find_longest_match.  The rest is the same.
        """
        if self.matching_blocks is not None:
            return self.matching_blocks

        matching_blocks = list(map(_Match._make, _cdifflib.matching_blocks(self)))
        matching_blocks.append(_Match(len(self.a), len(self.b), 0))
        self.matching_blocks = matching_blocks
        return matching_blocks
