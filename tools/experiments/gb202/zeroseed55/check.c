// SPDX-License-Identifier: MIT
// Include the same translation unit as the probe to exercise the exact donor layout.
#include "export.c"
#include <assert.h>
#include <stdio.h>

enum { raw = 1536 * 4096, bytes = 393344 };
static int8_t signal[raw];
static uint8_t tree[bytes], old[bytes], key[32], out[32], root[32];
static unsigned rejected, calls;
static int during;
void* __real_malloc(size_t);
void* __real_calloc(size_t, size_t);
void* __real_realloc(void*, size_t);
void* __wrap_malloc(size_t n) {
    if (during) ++calls;
    return __real_malloc(n);
}
void* __wrap_calloc(size_t count, size_t n) {
    if (during) ++calls;
    return __real_calloc(count, n);
}
void* __wrap_realloc(void* ptr, size_t n) {
    if (during) ++calls;
    return __real_realloc(ptr, n);
}

static void reject(const PearlMatrixHash* h, const int8_t* data, const uint8_t* k,
                   uint8_t* t, size_t n, uint8_t* result) {
    assert(neuro_zero_seed55(h, data, k, t, n, result) == -1);
    ++rejected;
    for (size_t j = 0; j < bytes; ++j) assert(tree[j] == 0x55);
    for (size_t j = 0; j < 32; ++j) assert(out[j] == 0xaa);
}

int main(void) {
    PearlMatrixHash* h = pearl_matrix_hash_create();
    uint8_t other[32] = {2}, expected[32];
    const uint64_t dirty[] = {0, 4096, raw - 1};
    size_t touched;
    key[0] = 27;
    assert(h && !pearl_matrix_hash_digest(h, signal, raw, key, NULL, 0, root, &touched));
    assert(!pearl_matrix_hash_digest(h, signal, raw, key, dirty, 3, root, &touched));
    assert(h->idx && h->idx_cap && touched == 3 && h->num_levels == 13);
    assert(!neuro_zero_copy54(key, old, bytes, expected));
    assert(!memcmp(root, expected, 32));
    memset(tree, 0x55, bytes);
    memset(out, 0xaa, 32);
    PearlMatrixHash before;
    memcpy(&before, h, sizeof before);
    during = 1;
    reject(NULL, signal, key, tree, bytes, out);
    reject(h, NULL, key, tree, bytes, out);
    reject(h, signal + 1, key, tree, bytes, out);
    reject(h, signal, NULL, tree, bytes, out);
    reject(h, signal, other, tree, bytes, out);
    reject(h, signal, key, NULL, bytes, out);
    reject(h, signal, key, tree, bytes, NULL);
    reject(h, signal, key, tree, bytes - 1, out);
    reject(h, signal, key, tree, bytes + 1, out);
    reject(h, signal, key, tree, bytes, tree + bytes - 32);
    reject(h, signal, key, (uint8_t*)signal, bytes, out);
    reject(h, signal, key, tree, bytes, (uint8_t*)signal + raw - 32);
    reject(h, signal, key, tree, bytes, key);
    reject(h, signal, key, tree, bytes, (uint8_t*)h);
    reject(h, signal, key, tree, bytes, (uint8_t*)h->idx);
    for (int j = 0; j < h->num_levels; ++j) {
        reject(h, signal, key, tree, bytes, h->level[j]);
        PearlMatrixHash missing = *h;
        missing.level[j] = NULL;
        reject(&missing, signal, key, tree, bytes, out);
    }
    PearlMatrixHash bad = *h;
    bad.valid = 0;
    reject(&bad, signal, key, tree, bytes, out);
    bad = *h;
    --bad.raw_len;
    reject(&bad, signal, key, tree, bytes, out);
    bad = *h;
    --bad.num_chunks;
    reject(&bad, signal, key, tree, bytes, out);
    bad = *h;
    --bad.num_levels;
    reject(&bad, signal, key, tree, bytes, out);
    assert(!neuro_zero_seed55(h, signal, key, tree, bytes, out));
    during = 0;
    assert(!calls && !memcmp(h, &before, sizeof before));
    assert(!memcmp(tree, old, bytes) && !memcmp(out, expected, 32));
    pearl_matrix_hash_free(h);
    printf("rejected=%u allocations=%u matched_bytes=%d\n", rejected, calls, bytes);
}
