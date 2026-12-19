// SPDX-License-Identifier: MIT
/*
 * Build the complete keyed tree of the private 1536x4096 zero matrix with the
 * standard digest and export it exactly in pearl_matrix_hash_from_tree format.
 */
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define NEURO_ZC54_ROWS 1536u
#define NEURO_ZC54_INNER 4096u
#define NEURO_ZC54_RAW_BYTES ((size_t)NEURO_ZC54_ROWS * (size_t)NEURO_ZC54_INNER)

static int neuro_zero_copy54_overlap(const void* a, size_t a_bytes,
                                     const void* b, size_t b_bytes){
    const uintptr_t ap = (uintptr_t)a;
    const uintptr_t bp = (uintptr_t)b;
    if(ap <= bp) return (bp - ap) < a_bytes;
    return (ap - bp) < b_bytes;
}

int neuro_zero_copy54(const uint8_t key[32], uint8_t* tree,
                      size_t tree_bytes, uint8_t out[32]){
    const size_t raw_len = NEURO_ZC54_RAW_BYTES;
    const size_t node_bytes = (size_t)B3_DIGEST;
    size_t n = 0;
    size_t expected_nodes = 0;
    size_t expected_bytes = 0;
    int levels = 0;
    int rc = -1;
    int8_t* zero = NULL;
    PearlMatrixHash* h = NULL;
    uint8_t root[B3_DIGEST];
    size_t rehashed = 0;

    if(!key || !tree || !out) return -1;
    if(raw_len % (size_t)B3_CHUNK != 0) return -1;
    n = raw_len / (size_t)B3_CHUNK;
    if(n <= 1) return -1;
    levels = pearl_mh_top_level(n) + 1;
    if(levels < 1 || levels > PEARL_MH_MAX_LEVELS) return -1;
    expected_nodes = pearl_matrix_tree_nodes(n);
    if(expected_nodes > (size_t)-1 / node_bytes) return -1;
    expected_bytes = expected_nodes * node_bytes;
    if(tree_bytes != expected_bytes) return -1;
    if(neuro_zero_copy54_overlap(key, node_bytes, tree, tree_bytes) ||
       neuro_zero_copy54_overlap(key, node_bytes, out, node_bytes) ||
       neuro_zero_copy54_overlap(tree, tree_bytes, out, node_bytes))
        return -1;

    zero = (int8_t*)calloc(1, raw_len);
    if(!zero) return -1;
    h = pearl_matrix_hash_create();
    if(!h) goto done;
    if(pearl_matrix_hash_digest(h, zero, raw_len, key, NULL, 0,
                                root, &rehashed) != 0)
        goto done;
    if(!h->valid || h->num_chunks != n || h->raw_len != raw_len ||
       h->num_levels != levels || rehashed != n ||
       memcmp(h->key, key, node_bytes) != 0)
        goto done;
    for(int j = 0; j < levels; j++){
        const size_t off = pearl_matrix_tree_level_offset(n, j);
        const size_t count = n >> j;
        if(!h->level[j] || off > expected_nodes || count > expected_nodes - off)
            goto done;
    }

    /* All checks and hashing are done. No failing step remains after this point. */
    memset(tree, 0, tree_bytes);
    for(int j = 0; j < levels; j++){
        const size_t off = pearl_matrix_tree_level_offset(n, j) * node_bytes;
        const size_t count = (n >> j) * node_bytes;
        memcpy(tree + off, h->level[j], count);
    }
    memcpy(out, root, node_bytes);
    rc = 0;

done:
    pearl_matrix_hash_free(h);
    free(zero);
    return rc;
}
