#include <Python.h>

//
// Is b[j] junk?  junk is the SequenceMatcher's bjunk set, or NULL if it is
// empty.  Returns -1 with an exception set on error.
//
static inline int
is_bjunk(PyObject *junk, PyObject *b, int j)
{
    if (junk == NULL)
        return 0;
    return PySet_Contains(junk, PyList_GET_ITEM(b, j));
}

//
// Is a[i] == b[j]?  Returns -1 with an exception set on error.
//
static inline int
items_eq(PyObject *a, int i, PyObject *b, int j)
{
    return PyObject_RichCompareBool(PyList_GET_ITEM(a, i), PyList_GET_ITEM(b, j), Py_EQ);
}

//
// Scratch space replacing the j2len / newj2len dicts of the Python version.
//
// A single array is used for both: the worker walks each row's j values in
// descending order, so j2len[j-1] still holds the previous row's value when
// it is read.  An entry is only meaningful if it was written while
// processing the previous row of a.  Rather than clearing the array for
// every row, each entry carries the "generation" (a counter bumped once per
// row) in which it was written, and is only trusted if its generation is the
// previous row's.  The array is indexed by j - jbase, where jbase is chosen
// so that j - 1 >= blo - 1 maps to a valid slot.
//
typedef struct {
    int len;
    unsigned int gen;
} j2len_entry;

//
// For each row i of a, the indexes in b at which a[i] appears (b2j[a[i]]),
// as a slice of a flat C int array.  Built once per top-level call so the
// inner loop never touches a Python dict or int object.
//
typedef struct {
    int off;
    int len;
} row_slice;

typedef struct {
    j2len_entry *j2len;
    Py_ssize_t size;
    Py_ssize_t jbase;
    unsigned int gen;

    int *jidx;          // concatenated b2j index lists
    row_slice *rows;    // rows[i - rowbase] for i in [alo, ahi)
    Py_ssize_t rowbase;
} match_ctx;

static void
ctx_free(match_ctx *c)
{
    PyMem_Free(c->j2len);
    PyMem_Free(c->jidx);
    PyMem_Free(c->rows);
}

//
// Set up scratch arrays covering j in [jbase, jbase+size) and the row index
// for a[alo:ahi].  Returns -1 with an exception set on failure, in which case
// nothing needs freeing.
//
//
// A minimal open-addressing hash set keyed on object identity, used by
// ctx_init to notice b2j lists it has already copied (lines repeated in a).
//
typedef struct {
    PyObject *key;
    int off;
} ptr_slot;

static Py_ssize_t
ptr_slot_find(ptr_slot *table, size_t mask, PyObject *key)
{
    size_t h = ((size_t)key >> 4) * (size_t)0x9E3779B97F4A7C15ULL;
    h ^= h >> 29;
    for (;; h++) {
        ptr_slot *slot = &table[h & mask];
        if (slot->key == key || slot->key == NULL)
            return (Py_ssize_t)(h & mask);
    }
}

//
// Set up scratch arrays covering j in [jbase, jbase+size) and the row index
// for a[alo:ahi].  Returns -1 with an exception set on failure, in which case
// nothing needs freeing.
//
static int
ctx_init(match_ctx *c, PyObject *b2j, PyObject *a, Py_ssize_t alo, Py_ssize_t ahi,
         Py_ssize_t size, Py_ssize_t jbase)
{
    Py_ssize_t i, nrows = ahi > alo ? ahi - alo : 0;
    Py_ssize_t jcap = 0, jlen = 0, nkeys = PyDict_GET_SIZE(b2j);
    ptr_slot *seen = NULL;
    size_t mask = 1;

    memset(c, 0, sizeof(*c));
    c->size = size;
    c->jbase = jbase;
    c->gen = 1;
    c->rowbase = alo;

    // At most min(nrows, nkeys) distinct lists get inserted; keep the table
    // under half full.
    while (mask < 2 * (size_t)(nrows < nkeys ? nrows : nkeys))
        mask <<= 1;
    seen = PyMem_Calloc(mask, sizeof(ptr_slot));
    mask -= 1;

    c->j2len = PyMem_Calloc(size, sizeof(j2len_entry));
    c->rows = PyMem_Calloc(nrows ? nrows : 1, sizeof(row_slice));
    if (!c->j2len || !c->rows || !seen) {
        PyErr_NoMemory();
        goto error;
    }

    for (i = 0; i < nrows; i++)
    {
        PyObject *oj;
        ptr_slot *slot;
        Py_ssize_t n, k;

        oj = PyDict_GetItemWithError(b2j, PyList_GET_ITEM(a, alo + i));
        if (oj == NULL) {
            if (PyErr_Occurred())
                goto error;
            continue;   // len 0
        }
        if (!PyList_Check(oj)) {
            PyErr_SetString(PyExc_TypeError, "b2j values must be lists");
            goto error;
        }
        n = PyList_GET_SIZE(oj);
        c->rows[i].len = (int)n;

        // Lines repeated in a map to the same list in b2j: share one copy.
        slot = &seen[ptr_slot_find(seen, mask, oj)];
        if (slot->key != NULL) {
            c->rows[i].off = slot->off;
            continue;
        }
        slot->key = oj;
        slot->off = (int)jlen;
        c->rows[i].off = (int)jlen;

        if (jlen + n > jcap) {
            Py_ssize_t newcap = (jcap * 2 > jlen + n) ? jcap * 2 : jlen + n + 64;
            int *newj = PyMem_Realloc(c->jidx, newcap * sizeof(int));
            if (!newj) {
                PyErr_NoMemory();
                goto error;
            }
            c->jidx = newj;
            jcap = newcap;
        }
        for (k = 0; k < n; k++) {
            long j = PyLong_AsLong(PyList_GET_ITEM(oj, k));
            if (j == -1 && PyErr_Occurred())
                goto error;
            c->jidx[jlen + k] = (int)j;
        }
        jlen += n;
    }
    PyMem_Free(seen);
    return 0;

error:
    PyMem_Free(seen);
    ctx_free(c);
    memset(c, 0, sizeof(*c));
    return -1;
}

//
// Grow the match a[besti:besti+bestsize] == b[bestj:bestj+bestsize] in both
// directions over elements whose junkness is want_junk, as difflib does after
// its main loop.  Returns -1 with an exception set on error.
//
static int
extend_match(PyObject *a, PyObject *b, PyObject *junk, int want_junk,
             int alo, int ahi, int blo, int bhi,
             int *besti, int *bestj, int *bestsize)
{
    int r;
    while (*besti > alo && *bestj > blo) {
        if ((r = is_bjunk(junk, b, *bestj - 1)) < 0)
            return -1;
        if (r != want_junk)
            break;
        if ((r = items_eq(a, *besti - 1, b, *bestj - 1)) < 0)
            return -1;
        if (!r)
            break;
        (*besti)--;
        (*bestj)--;
        (*bestsize)++;
    }
    while (*besti + *bestsize < ahi && *bestj + *bestsize < bhi) {
        if ((r = is_bjunk(junk, b, *bestj + *bestsize)) < 0)
            return -1;
        if (r != want_junk)
            break;
        if ((r = items_eq(a, *besti + *bestsize, b, *bestj + *bestsize)) < 0)
            return -1;
        if (!r)
            break;
        (*bestsize)++;
    }
    return 0;
}

//
// The body of find_longest_match.  junk is the bjunk set, or NULL if empty.
// Returns -1 with an exception set on error.
//
static int
_find_longest_match_worker(
    PyObject *a,
    PyObject *b,
    PyObject *junk,
    match_ctx *scratch,
    const int alo,
    const int ahi,
    const int blo,
    const int bhi,
    int *_besti,
    int *_bestj,
    int *_bestsize
)
{
    int besti = alo;
    int bestj = blo;
    int bestsize = 0;
    int i;

    assert(a && b);

    // Degenerate case: evaluate an empty range: there is no match.
    if (alo == ahi || blo == bhi) {
        *_besti = alo;
        *_bestj = blo;
        *_bestsize = 0;
        return 0;
    }

    {
        j2len_entry *const j2len = scratch->j2len;
        const Py_ssize_t jbase = scratch->jbase;
        const row_slice *const rows = scratch->rows;
        const Py_ssize_t rowbase = scratch->rowbase;
        const int *const jidx = scratch->jidx;
        int bestrow = -1;
        unsigned int gen;

        // Generation numbers must be unique per row (across calls too, as
        // the recursion revisits rows).  Reset if we would wrap.
        if (scratch->gen >= UINT_MAX - (unsigned int)(ahi - alo) - 4) {
            memset(scratch->j2len, 0, scratch->size * sizeof(j2len_entry));
            scratch->gen = 1;
        }
        // Skip a generation so nothing from a previous call looks like it
        // came from "the previous row".
        gen = scratch->gen + 1;

        for (i = alo; i < ahi; i++, gen++)
        {
            const row_slice row = rows[i - rowbase];
            const int *js = jidx + row.off;
            int lo, hi, n;

            /* js[0:row.len] are the (sorted) indexes in b at which the line
               a[i] appears; empty if it does not appear.  Narrow that to the
               slice js[lo:hi] with blo <= j < bhi by binary search rather
               than stepping over out-of-range indexes. */
            if (row.len == 0)
                continue;
            lo = 0;
            if (js[0] < blo) {
                hi = row.len;
                while (lo < hi) {
                    int mid = lo + (hi - lo) / 2;
                    if (js[mid] < blo)
                        lo = mid + 1;
                    else
                        hi = mid;
                }
            }
            hi = row.len;
            if (js[hi - 1] >= bhi) {
                n = lo;
                while (n < hi) {
                    int mid = n + (hi - n) / 2;
                    if (js[mid] < bhi)
                        n = mid + 1;
                    else
                        hi = mid;
                }
            }

            // Walk j downwards so the j2len array can be updated in place:
            // j2len[j-1] is still the previous row's value when we read it,
            // because this row only writes it after j.  Within a row the
            // smallest j wins a tie, matching difflib's ascending loop.
            while (hi-- > lo)
            {
                const int j = js[hi];
                j2len_entry *const e = &j2len[j - jbase];
                const j2len_entry *const prev = e - 1;
                const int k = (prev->gen == gen - 1) ? prev->len + 1 : 1;

                e->len = k;
                e->gen = gen;

                if (k > bestsize || (k == bestsize && bestrow == i)) {
                    besti = i-k;
                    bestj = j-k;
                    bestsize = k;
                    bestrow = i;
                }
            }
        }
        scratch->gen = gen;

        /* besti and bestj are offset by 1 if set in the loop above */
        if (bestsize)
        {
            besti++;
            bestj++;
        }
    }

    // Extend the match over neighbouring non-junk elements, then over junk.
    // See difflib.SequenceMatcher.find_longest_match for why.
    if (extend_match(a, b, junk, 0, alo, ahi, blo, bhi, &besti, &bestj, &bestsize) < 0)
        return -1;
    if (junk != NULL &&
        extend_match(a, b, junk, 1, alo, ahi, blo, bhi, &besti, &bestj, &bestsize) < 0)
        return -1;

    *_besti = besti;
    *_bestj = bestj;
    *_bestsize = bestsize;
    return 0;
}

//
// The attributes of a SequenceMatcher that the matching functions need, with
// new references.  junk is NULL if the bjunk set is empty.
//
typedef struct {
    PyObject *a;
    PyObject *b;
    PyObject *b2j;
    PyObject *junk;
} matcher_attrs;

static void
attrs_release(matcher_attrs *m)
{
    Py_CLEAR(m->a);
    Py_CLEAR(m->b);
    Py_CLEAR(m->b2j);
    Py_CLEAR(m->junk);
}

static int
attrs_get(PyObject *self, matcher_attrs *m)
{
    memset(m, 0, sizeof(*m));
    m->a = PyObject_GetAttrString(self, "a");
    if (m->a == NULL)
        goto error;
    m->b = PyObject_GetAttrString(self, "b");
    if (m->b == NULL)
        goto error;
    // FIXME: Really should support non-list sequences for a and b
    if (!PyList_Check(m->a) || !PyList_Check(m->b)) {
        PyErr_SetString(PyExc_TypeError, "cdifflib only supports lists for both sequences");
        goto error;
    }
    // The worker indexes with int.
    if (PyList_GET_SIZE(m->a) >= INT_MAX || PyList_GET_SIZE(m->b) >= INT_MAX) {
        PyErr_SetString(PyExc_OverflowError, "sequences too long for cdifflib");
        goto error;
    }
    m->b2j = PyObject_GetAttrString(self, "b2j");
    if (m->b2j == NULL)
        goto error;
    if (!PyDict_Check(m->b2j)) {
        PyErr_SetString(PyExc_TypeError, "b2j must be a dict");
        goto error;
    }
    m->junk = PyObject_GetAttrString(self, "bjunk");
    if (m->junk == NULL)
        goto error;
    if (!PyAnySet_Check(m->junk)) {
        PyErr_SetString(PyExc_TypeError, "bjunk must be a set");
        goto error;
    }
    // No junk (the usual case): skip the junk checks entirely.
    if (PySet_GET_SIZE(m->junk) == 0)
        Py_CLEAR(m->junk);
    return 0;

error:
    attrs_release(m);
    return -1;
}

//
// find_longest_match(self, alo, ahi, blo, bhi) -> (i, j, k)
//
// A C reimplementation of difflib.SequenceMatcher.find_longest_match().
// The algorithm and its results (including tie-breaking) are identical, but
// the working state is kept in C arrays rather than Python dicts.
//
static PyObject *
find_longest_match(PyObject *module, PyObject *const *args, Py_ssize_t nargs)
{
    Py_ssize_t bounds[4];
    int besti, bestj, bestsize, rc, k;
    matcher_attrs m;
    match_ctx scratch;

    if (nargs != 5) {
        PyErr_Format(PyExc_TypeError,
                     "find_longest_match expected 5 arguments, got %zd", nargs);
        return NULL;
    }
    for (k = 0; k < 4; k++) {
        bounds[k] = PyLong_AsSsize_t(args[k + 1]);
        if (bounds[k] == -1 && PyErr_Occurred())
            return NULL;
    }
    if (attrs_get(args[0], &m) < 0)
        return NULL;

    // alo, ahi, blo, bhi
    if (bounds[0] < 0 || bounds[1] > PyList_GET_SIZE(m.a) ||
        bounds[2] < 0 || bounds[3] > PyList_GET_SIZE(m.b)) {
        PyErr_SetString(PyExc_IndexError, "find_longest_match range out of bounds");
        attrs_release(&m);
        return NULL;
    }
    if (bounds[1] < bounds[0])
        bounds[1] = bounds[0];
    if (bounds[3] < bounds[2])
        bounds[3] = bounds[2];

    // Slots for j-1 in [blo-1, bhi-1]
    if (ctx_init(&scratch, m.b2j, m.a, bounds[0], bounds[1],
                 bounds[3] - bounds[2] + 1, bounds[2] - 1) < 0) {
        attrs_release(&m);
        return NULL;
    }
    rc = _find_longest_match_worker(m.a, m.b, m.junk, &scratch,
                                    (int)bounds[0], (int)bounds[1],
                                    (int)bounds[2], (int)bounds[3],
                                    &besti, &bestj, &bestsize);
    ctx_free(&scratch);
    attrs_release(&m);
    if (rc < 0)
        return NULL;
    return Py_BuildValue("(iii)", besti, bestj, bestsize);
}

//
// matching_blocks(self) -> list of (i, j, k)
//
// The core of difflib.SequenceMatcher.get_matching_blocks: repeatedly find
// the longest match and recurse on the pieces either side of it.  Like
// difflib, this uses an explicit stack (so deep recursion can't overflow the
// C stack), then sorts the blocks and merges adjacent ones.
//

typedef struct {
    int alo, ahi, blo, bhi;
} block_range;

typedef struct {
    int i, j, k;
} block;

static int
block_cmp(const void *x, const void *y)
{
    // Blocks never overlap, so ordering by i alone matches difflib's sort.
    int xi = ((const block *)x)->i, yi = ((const block *)y)->i;
    return (xi > yi) - (xi < yi);
}

// Grow a PyMem array to hold at least need items.  -1 on failure.
static int
grow(void **arr, Py_ssize_t *cap, Py_ssize_t need, size_t itemsize)
{
    Py_ssize_t newcap;
    void *p;
    if (need <= *cap)
        return 0;
    newcap = *cap ? *cap * 2 : 64;
    while (newcap < need)
        newcap *= 2;
    p = PyMem_Realloc(*arr, newcap * itemsize);
    if (p == NULL) {
        PyErr_NoMemory();
        return -1;
    }
    *arr = p;
    *cap = newcap;
    return 0;
}

static PyObject *
matching_blocks(PyObject *module, PyObject *self)
{
    matcher_attrs m;
    match_ctx scratch;
    block_range *stack = NULL;
    block *blocks = NULL;
    Py_ssize_t nstack = 0, stackcap = 0, nblocks = 0, blockcap = 0, n;
    PyObject *result = NULL;
    int la, lb;

    if (attrs_get(self, &m) < 0)
        return NULL;
    la = (int)PyList_GET_SIZE(m.a);
    lb = (int)PyList_GET_SIZE(m.b);

    // Slots for j-1 in [-1, lb-1]
    if (ctx_init(&scratch, m.b2j, m.a, 0, la, lb + 1, -1) < 0) {
        attrs_release(&m);
        return NULL;
    }

    if (grow((void **)&stack, &stackcap, 1, sizeof(block_range)) < 0)
        goto done;
    stack[nstack++] = (block_range){0, la, 0, lb};

    while (nstack > 0) {
        block_range r = stack[--nstack];
        int i, j, k;
        if (_find_longest_match_worker(m.a, m.b, m.junk, &scratch,
                                       r.alo, r.ahi, r.blo, r.bhi, &i, &j, &k) < 0)
            goto done;
        if (k == 0)
            continue;
        // a[alo:i] vs b[blo:j] unknown
        // a[i:i+k] same as b[j:j+k]
        // a[i+k:ahi] vs b[j+k:bhi] unknown
        if (grow((void **)&blocks, &blockcap, nblocks + 1, sizeof(block)) < 0 ||
            grow((void **)&stack, &stackcap, nstack + 2, sizeof(block_range)) < 0)
            goto done;
        blocks[nblocks++] = (block){i, j, k};
        // Push the right piece first so the left is handled next, in the
        // same order as the recursive version (slightly better locality).
        if (i + k < r.ahi && j + k < r.bhi)
            stack[nstack++] = (block_range){i + k, r.ahi, j + k, r.bhi};
        if (r.alo < i && r.blo < j)
            stack[nstack++] = (block_range){r.alo, i, r.blo, j};
    }

    if (nblocks > 1) {
        Py_ssize_t out = 0;
        qsort(blocks, nblocks, sizeof(block), block_cmp);
        // Merge adjacent blocks, as difflib does (junk handling can split
        // what is really one long match into several).
        for (n = 1; n < nblocks; n++) {
            block *last = &blocks[out];
            if (last->i + last->k == blocks[n].i && last->j + last->k == blocks[n].j)
                last->k += blocks[n].k;
            else
                blocks[++out] = blocks[n];
        }
        nblocks = out + 1;
    }

    result = PyList_New(nblocks);
    if (result == NULL)
        goto done;
    for (n = 0; n < nblocks; n++) {
        PyObject *t = Py_BuildValue("(iii)", blocks[n].i, blocks[n].j, blocks[n].k);
        if (t == NULL) {
            Py_CLEAR(result);
            goto done;
        }
        PyList_SET_ITEM(result, n, t);
    }

done:
    PyMem_Free(stack);
    PyMem_Free(blocks);
    ctx_free(&scratch);
    attrs_release(&m);
    return result;
}

//
// chain_b(self) -> (junk, popular)
//
// The C version of difflib.SequenceMatcher.__chain_b: builds self.b2j, which
// maps each element of b to the sorted list of indexes at which it appears,
// then removes junk and (if autojunk is set) popular elements from it.
//
static PyObject *
chain_b(PyObject *module, PyObject *self)
{
    Py_ssize_t i, n;
    PyObject *b = NULL, *fast_b = NULL, *isjunk = NULL, *autojunk = NULL;
    PyObject *b2j = NULL, *junk = NULL, *popular = NULL, *retval = NULL;
    PyObject *purge = NULL;     // keys to delete from b2j afterwards
    int truth;

    b = PyObject_GetAttrString(self, "b");
    if (b == NULL)
        goto error;
    fast_b = PySequence_Fast(b, "b must be a sequence");
    if (fast_b == NULL)
        goto error;
    b2j = PyDict_New();
    if (b2j == NULL || PyObject_SetAttrString(self, "b2j", b2j) < 0)
        goto error;

    n = PySequence_Fast_GET_SIZE(fast_b);
    for (i = 0; i < n; i++)
    {
        PyObject *elt = PySequence_Fast_GET_ITEM(fast_b, i);
        PyObject *iint, *indices;
        int rc;
        // Raises TypeError for an unhashable element, so the Python side
        // doesn't need to pre-check b.
        indices = PyDict_GetItemWithError(b2j, elt);    // borrowed
        if (indices == NULL)
        {
            if (PyErr_Occurred())
                goto error;
            indices = PyList_New(0);
            if (indices == NULL)
                goto error;
            rc = PyDict_SetItem(b2j, elt, indices);
            Py_DECREF(indices);  // b2j holds a reference
            if (rc < 0)
                goto error;
        }
        iint = PyLong_FromSsize_t(i);
        if (iint == NULL)
            goto error;
        rc = PyList_Append(indices, iint);
        Py_DECREF(iint);
        if (rc < 0)
            goto error;
    }

    // Purge junk elements.  b2j can't change size during PyDict_Next, so
    // collect the keys to delete and remove them at the end.
    purge = PyList_New(0);
    junk = PySet_New(NULL);
    if (purge == NULL || junk == NULL)
        goto error;
    isjunk = PyObject_GetAttrString(self, "isjunk");
    if (isjunk == NULL || (truth = PyObject_IsTrue(isjunk)) < 0)
        goto error;
    if (truth)
    {
        Py_ssize_t pos = 0;
        PyObject *elt, *value;
        while (PyDict_Next(b2j, &pos, &elt, &value))
        {
            PyObject *res = PyObject_CallOneArg(isjunk, elt);
            if (res == NULL)
                goto error;
            truth = PyObject_IsTrue(res);
            Py_DECREF(res);
            if (truth < 0 ||
                (truth && (PySet_Add(junk, elt) < 0 || PyList_Append(purge, elt) < 0)))
                goto error;
        }
    }

    // Purge popular elements that are not junk
    popular = PySet_New(NULL);
    if (popular == NULL)
        goto error;
    autojunk = PyObject_GetAttrString(self, "autojunk");
    if (autojunk == NULL || (truth = PyObject_IsTrue(autojunk)) < 0)
        goto error;
    if (truth && n >= 200)
    {
        Py_ssize_t ntest = n / 100 + 1, pos = 0;
        PyObject *elt, *idxs;
        while (PyDict_Next(b2j, &pos, &elt, &idxs))
        {
            if (PyList_Check(idxs) && PyList_GET_SIZE(idxs) > ntest)
            {
                int isjunk_elt = PySet_Contains(junk, elt);
                if (isjunk_elt < 0)
                    goto error;
                if (!isjunk_elt &&
                    (PySet_Add(popular, elt) < 0 || PyList_Append(purge, elt) < 0))
                    goto error;
            }
        }
    }

    for (i = 0; i < PyList_GET_SIZE(purge); i++)
        if (PyDict_DelItem(b2j, PyList_GET_ITEM(purge, i)) < 0)
            goto error;

    retval = PyTuple_Pack(2, junk, popular);

error:
    Py_XDECREF(b);
    Py_XDECREF(fast_b);
    Py_XDECREF(isjunk);
    Py_XDECREF(autojunk);
    Py_XDECREF(b2j);
    Py_XDECREF(junk);
    Py_XDECREF(popular);
    Py_XDECREF(purge);
    return retval;
}

//
// Module definition
//

static PyMethodDef cdifflib_methods[] = {
    {"find_longest_match", (PyCFunction)(void (*)(void))find_longest_match, METH_FASTCALL,
        "c implementation of difflib.SequenceMatcher.find_longest_match"},
    {"chain_b", chain_b, METH_O,
        "c implementation of most of difflib.SequenceMatcher.__chain_b"},
    {"matching_blocks", matching_blocks, METH_O,
        "c implementation of part of difflib.SequenceMatcher.get_matching_blocks"},
    {NULL, NULL, 0, NULL}        /* Sentinel */
};

static PyModuleDef_Slot cdifflib_slots[] = {
#ifdef Py_mod_multiple_interpreters
    // The module has no state, so it is safe in subinterpreters (3.12+).
    {Py_mod_multiple_interpreters, Py_MOD_PER_INTERPRETER_GIL_SUPPORTED},
#endif
    {0, NULL}
};

static struct PyModuleDef cdifflib_module = {
    PyModuleDef_HEAD_INIT,
    .m_name = "_cdifflib",
    .m_doc = "C implementation of parts of difflib",
    .m_size = 0,
    .m_methods = cdifflib_methods,
    .m_slots = cdifflib_slots,
};

PyMODINIT_FUNC
PyInit__cdifflib(void)
{
    return PyModuleDef_Init(&cdifflib_module);
}
