// SPDX-License-Identifier: MIT
// Link-time allocation failures apply only while the export is running.
#include "cp_noise.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int neuro_zero_copy54(const uint8_t*, uint8_t*, size_t, uint8_t*);
void* __real_malloc(size_t);
void* __real_calloc(size_t, size_t);
void __real_free(void*);

static int active, calls, fail, live;
void* __wrap_malloc(size_t n) {
    if (active && ++calls == fail) return NULL;
    void* p = __real_malloc(n);
    if (active && p) ++live;
    return p;
}
void* __wrap_calloc(size_t count, size_t size) {
    if (active && ++calls == fail) return NULL;
    void* p = __real_calloc(count, size);
    if (active && p) ++live;
    return p;
}
void __wrap_free(void* p) {
    if (active && p) --live;
    __real_free(p);
}

enum { bytes = 1536 * 4096, chunks = bytes / 1024, tree_bytes = 393344 };
static int8_t signal[bytes];
static uint8_t tree[tree_bytes], key[32], out[32];

static void intact(void) {
    for (size_t j = 0; j < sizeof tree; ++j) assert(tree[j] == 0xa5);
    for (size_t j = 0; j < sizeof out; ++j) assert(out[j] == 0x5a);
}

int main(void) {
    assert(pearl_matrix_tree_nodes(chunks) * 32 == sizeof tree);
    memset(tree, 0xa5, sizeof tree);
    memset(out, 0x5a, sizeof out);
    assert(neuro_zero_copy54(NULL, tree, sizeof tree, out) == -1);
    assert(neuro_zero_copy54(key, NULL, sizeof tree, out) == -1);
    assert(neuro_zero_copy54(key, tree, sizeof tree, NULL) == -1);
    assert(neuro_zero_copy54(key, tree, sizeof tree - 1, out) == -1);
    assert(neuro_zero_copy54(key, tree, sizeof tree + 1, out) == -1);
    assert(neuro_zero_copy54(tree + 7, tree, sizeof tree, out) == -1);
    assert(neuro_zero_copy54(key, tree, sizeof tree, tree + sizeof tree - 32) == -1);
    assert(neuro_zero_copy54(out, tree, sizeof tree, out) == -1);
    intact();
    // Two objects and one allocation per level. Stop at the first successful export.
    for (fail = 1; fail <= 16; ++fail) {
        calls = 0;
        active = 1;
        const int rc = neuro_zero_copy54(key, tree, sizeof tree, out);
        active = 0;
        assert(live == 0);
        if (!rc) break;
        assert(rc == -1 && calls == fail);
        intact();
    }
    assert(fail == 16 && calls == 15);
    size_t nodes = 0, pad = 0;
    for (int j = 0; j <= 12; ++j) {
        const size_t start = pearl_matrix_tree_level_offset(chunks, j);
        const size_t end = pearl_matrix_tree_level_offset(chunks, j + 1);
        nodes += chunks >> j;
        for (size_t k = (start + (chunks >> j)) * 32; k < end * 32; ++k) {
            assert(tree[k] == 0);
            ++pad;
        }
    }
    assert(nodes == 12286 && pad == 192);
    uint8_t full[32], root[32];
    pearl_keyed_digest_int8(signal, sizeof signal, key, full);
    assert(!memcmp(out, full, 32));
    assert(!pearl_matrix_hash_from_tree(NULL, NULL, sizeof signal, key, tree, root));
    assert(!memcmp(root, full, 32));
    PearlMatrixHash* h = pearl_matrix_hash_create();
    assert(h && !pearl_matrix_hash_from_tree(h, signal, sizeof signal, key, tree, root));
    assert(!memcmp(root, full, 32));
    // Updates in both complete subtrees, on both sides of their boundary.
    const uint64_t indices[] = {0, 4095 * 1024 + 1023, 4096 * 1024, bytes - 1, 0};
    for (size_t j = 0; j < sizeof indices / sizeof *indices; ++j) {
        size_t touched = 0;
        signal[indices[j]] = (int8_t)(j + 1);
        assert(!pearl_matrix_hash_digest(h, signal, sizeof signal, key, indices + j,
                                         1, root, &touched));
        pearl_keyed_digest_int8(signal, sizeof signal, key, full);
        assert(touched == 1 && !memcmp(root, full, 32));
    }
    pearl_matrix_hash_free(h);
    printf("levels=13 nodes=%zu padding_bytes=%zu failed_allocations=%d updates=5\n",
           nodes, pad, fail - 1);
}
