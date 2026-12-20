#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[[ $(id -u) != 0 ]]
compile_private_guest() { gcc -O2 -Wall -Wextra -Werror -static "$@"; }
compile_private_guest controller.c -o controller
compile_private_guest supervisor.c fence.c -o supervisor
compile_private_guest writer.c fence.c -o writer
