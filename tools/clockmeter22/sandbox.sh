#!/bin/bash
set -euo pipefail
test "$(id -u)" -ne 0
exec timeout -k 2 350 bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL \
    --ro-bind /usr /usr --ro-bind /lib /lib --ro-bind /lib64 /lib64 \
    --ro-bind /bin /bin --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --dev /dev --proc /proc --tmpfs /tmp --chdir /tmp --clearenv \
    --setenv PATH /usr/bin:/bin --setenv LC_ALL C --setenv HOME /tmp "$@"
