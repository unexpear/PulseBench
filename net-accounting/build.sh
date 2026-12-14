#!/usr/bin/env bash
# Compile local files only. Building never installs or starts the service.
set -euo pipefail
cd "$(dirname "$0")"
compiler=()
case "${BPF_CC:-auto}" in
  auto)
    if command -v clang >/dev/null && clang -print-targets | grep -q 'bpfel'; then
        BPF_CC=clang
    else
        BPF_CC=zig
    fi ;;
  clang|zig) ;;
  *) echo 'Set BPF_CC to clang or zig.' >&2; exit 2 ;;
esac
if [[ "$BPF_CC" == clang ]]; then
    compiler=(clang -target bpfel)
elif command -v zig >/dev/null; then
    compiler=(zig cc -target bpfel-freestanding)
elif [[ -x ../.venv/bin/python ]] && ../.venv/bin/python -c 'import ziglang' 2>/dev/null; then
    compiler=(../.venv/bin/python -m ziglang cc -target bpfel-freestanding)
else
    echo 'Use Clang with the BPF target, Zig, or the optional ziglang wheel (see BUILD.md).' >&2
    exit 1
fi
includes=(-isystem /usr/include)
multiarch=$(gcc -print-multiarch 2>/dev/null || true)
if [[ -n "$multiarch" && -d "/usr/include/$multiarch/asm" ]]; then
    includes+=(-isystem "/usr/include/$multiarch")
fi
"${compiler[@]}" -O2 -g -fdebug-compilation-dir=/usr/src/pulsebench/net-accounting \
    -ffile-prefix-map="$PWD"=/usr/src/pulsebench/net-accounting "${includes[@]}" \
    -c traffic.bpf.c -o traffic.bpf.o
gcc -Wall -Wextra -Werror -O2 -fPIE -pie -Wl,-z,relro,-z,now -o traffic traffic.c -l:libbpf.so.1
sha256sum traffic traffic.bpf.o pulsebench-traffic@.service pulsebench-traffic@.socket
