/* SPDX-License-Identifier: GPL-2.0-or-later
 * Fixed readback of the single maintenance table owned by the experiment.
 * No table, command, file or other arguments. Never installs any rule.
 */
#include <stdio.h>
#include <nftables/libnftables.h>

int render276_ids = 1;

int main(int argc, char **argv)
{
    (void)argv;
    if (argc != 1)
        return 2;
    struct nft_ctx *ctx = nft_ctx_new(0);
    if (!ctx)
        return 3;
    int rc = nft_run_cmd_from_buffer(ctx, "list table ip solmaintbase19\n");
    nft_ctx_free(ctx);
    return rc || fflush(stdout) || ferror(stdout) ? 4 : 0;
}
