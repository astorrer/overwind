#!/bin/sh
# Run every check of the patch, many at once. Needs uv, clang and the official files.
# Set PS135_FIRMWARE to the folder with V1.2.1D.stock, V1.2.4.stock and V1.2.5.stock.
set -eu
cd "$(dirname "$0")"
python3 image.py
jobs=$(nproc)
[ "$jobs" -gt 2 ] && jobs=$((jobs - 2))
{
    echo screens.py
    uv run -q --script image_test.py --list | sort -r | sed 's/^/image_test.py /'  # Slow ones first
    grep -o '^class [A-Za-z]*Tests' firmware_emulator.py | sed 's/class /firmware_emulator.py /'
} | xargs -P "$jobs" -L1 sh -c '
    if out=$(uv run -q --offline --script "$@" 2>&1); then echo "ok   $*"; else echo "FAIL $*"; echo "$out"; exit 1; fi' _
