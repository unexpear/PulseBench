# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
mkdir -p "$1"
gcc -O2 -Wall -Wextra -fno-builtin-memcpy quick_probe.c -o "$1/quick-probe"
gcc -O2 -Wall -Wextra -DGRAPHICS quick_probe.c -pthread -l:libEGL.so.1 -l:libGL.so.1 -o "$1/graphics-probe"
