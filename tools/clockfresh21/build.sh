#!/bin/bash
set -euo pipefail
cd /src
./configure --disable-readline --disable-nts --without-libcap --without-seccomp --disable-asyncdns --disable-pps --disable-phc --disable-ntp --with-user=_chrony --with-ntp-era=0
make -j3 chronyd
