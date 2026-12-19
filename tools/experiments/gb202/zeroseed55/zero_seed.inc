// SPDX-License-Identifier: MIT
/*
 * Capture an already-built 1536x4096 zero-matrix tree in from_tree format.
 *
 * Contract: the caller holds the lock and guarantees that signal is exactly
 * 1536*4096 zero bytes and that h is valid and current for this exact signal
 * address, key and raw length (for example after the standard digest_signal on
 * the first boundary). A matching data pointer, key and size cannot prove the
 * matrix contents: a stale h yields a stale tree and root.
 */
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define NEURO_ZS55_ROWS 1536u
#define NEURO_ZS55_INNER 4096u
#define NEURO_ZS55_RAW_BYTES ((size_t)NEURO_ZS55_ROWS * (size_t)NEURO_ZS55_INNER)

static int neuro_zero_seed55_overlap(const void* a, size_t a_bytes,
                                     const void* b, size_t b_bytes){
    const uintptr_t ap = (uintptr_t)a;
    const uintptr_t bp = (uintptr_t)b;
    if(ap <= bp) return (bp - ap) < a_bytes;
    return (ap - bp) < b_bytes;
}

int neuro_zero_seed55(const PearlMatrixHash* h, const int8_t* signal,
                      const uint8_t key[32], uint8_t* tree,
                      size_t tree_bytes, uint8_t out[32]){
    const size_t raw_len = NEURO_ZS55_RAW_BYTES;
    const size_t node_bytes = (size_t)B3_DIGEST;
    size_t n = 0;
    size_t expected_nodes = 0;
    size_t expected_bytes = 0;
    int levels = 0;
    uint8_t root[B3_DIGEST];

    if(!h || !signal || !key || !tree || !out) return -1;
    if(raw_len % (size_t)B3_CHUNK != 0) return -1;
    n = raw_len / (size_t)B3_CHUNK;
    if(n <= 1) return -1;
    levels = pearl_mh_top_level(n) + 1;
    if(levels < 1 || levels > PEARL_MH_MAX_LEVELS) return -1;
    expected_nodes = pearl_matrix_tree_nodes(n);
    if(expected_nodes > (size_t)-1 / node_bytes) return -1;
    expected_bytes = expected_nodes * node_bytes;
    if(tree_bytes != expected_bytes) return -1;
    if(!h->valid || h->data != (const void*)signal || h->raw_len != raw_len ||
       h->num_chunks != n || h->num_levels != levels)
        return -1;
    if(memcmp(h->key, key, node_bytes) != 0) return -1;

    /* Outputs may not overwrite the source matrix, key, h storage or each
     * other. Keep the source level buffers disjoint from both outputs. */
    if(neuro_zero_seed55_overlap(tree, tree_bytes, out, node_bytes) ||
       neuro_zero_seed55_overlap(tree, tree_bytes, key, node_bytes) ||
       neuro_zero_seed55_overlap(out, node_bytes, key, node_bytes) ||
       neuro_zero_seed55_overlap(tree, tree_bytes, signal, raw_len) ||
       neuro_zero_seed55_overlap(out, node_bytes, signal, raw_len) ||
       neuro_zero_seed55_overlap(key, node_bytes, signal, raw_len))
        return -1;
    if(neuro_zero_seed55_overlap(tree, tree_bytes, h, sizeof(*h)) ||
       neuro_zero_seed55_overlap(out, node_bytes, h, sizeof(*h)))
        return -1;
    if(h->idx){
        if(h->idx_cap > (size_t)-1 / sizeof(uint32_t)) return -1;
        const size_t idx_bytes = h->idx_cap * sizeof(uint32_t);
        if(neuro_zero_seed55_overlap(tree, tree_bytes, h->idx, idx_bytes) ||
           neuro_zero_seed55_overlap(out, node_bytes, h->idx, idx_bytes))
            return -1;
    }
    for(int j = 0; j < levels; j++){
        const size_t off = pearl_matrix_tree_level_offset(n, j);
        const size_t count = n >> j;
        const size_t bytes = count * node_bytes;
        if(!h->level[j] || off > expected_nodes || count > expected_nodes - off)
            return -1;
        if(neuro_zero_seed55_overlap(tree, tree_bytes, h->level[j], bytes) ||
           neuro_zero_seed55_overlap(out, node_bytes, h->level[j], bytes))
            return -1;
    }

    /* All validation is complete. After this point only the checked copies and
     * the standard root computation run; from_tree with a NULL h cannot fail
     * for n > 1 and a non-NULL tree. */
    memset(tree, 0, tree_bytes);
    for(int j = 0; j < levels; j++){
        const size_t off = pearl_matrix_tree_level_offset(n, j) * node_bytes;
        const size_t count = (n >> j) * node_bytes;
        memcpy(tree + off, h->level[j], count);
    }
    if(pearl_matrix_hash_from_tree(NULL, signal, raw_len, key, tree, root) != 0)
        return -1;
    memcpy(out, root, node_bytes);
    return 0;
}
