/* SPDX-License-Identifier: GPL-2.0-or-later
 * One read-only measurement on the detached, synthetic READ269 fixture.
 * Deliberately no command, table name, include file or output flags as input.
 */
#include <net/if.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <nftables/libnftables.h>

int render276_ids;

static int detached(const char *original)
{
    char current[96];
    ssize_t n = readlink("/proc/self/ns/net", current, sizeof(current) - 1);
    if (n <= 0 || n >= (ssize_t)sizeof(current) - 1)
        return 0;
    current[n] = 0;
    if (strncmp(original, "net:[", 5) || !strcmp(current, original))
        return 0;
    struct if_nameindex *ifs = if_nameindex();
    if (!ifs)
        return 0;
    int ok = ifs[0].if_index && !strcmp(ifs[0].if_name, "lo") && !ifs[1].if_index;
    if_freenameindex(ifs);
    return ok;
}

int main(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[1], "plain") && strcmp(argv[1], "ids")))
        return 2;
    if (!detached(argv[2]))
        return 3;
    render276_ids = !strcmp(argv[1], "ids");
    struct nft_ctx *ctx = nft_ctx_new(0);
    if (!ctx)
        return 4;
    int rc = nft_run_cmd_from_buffer(ctx, "list table ip neuroprobe269\n");
    nft_ctx_free(ctx);
    return rc || fflush(stdout) || ferror(stdout) ? 5 : 0;
}
