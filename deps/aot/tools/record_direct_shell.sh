#!/bin/bash
# CI-only host recorder. No old release archive, patch, or target device input.
# Produce a bounded two-module candidate, not the entire AOJIT catalogue.
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ "$(uname -s)" = Darwin && "$(uname -m)" = arm64 ]] || { echo 'Needs an Apple silicon macOS host'; exit 2; }
[[ "$(git -C deps/ish rev-parse HEAD)" = 8a61cd5d3a6e226d6a56cfd556123b8658225f69 ]] || exit 3
[[ -s deps/resources/alpine-rootfs.zip ]] || exit 4
shopt -s nullglob
initial=(deps/aot/aot_*.S)
if (( ${#initial[@]} != 0 )); then echo 'Use a fresh checkout without cached images'; exit 5; fi
work=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/direct-aot.XXXXXX")
meson setup "$work/host" deps/ish -Dguest_arch=arm64 -Dengine=asbestos -Dkernel=ish -Djit=true -Djit_emit=true -Db_ndebug=true --buildtype=release
ninja -C "$work/host" ish
unzip -q deps/resources/alpine-rootfs.zip -d "$work"
ish="$work/host/ish"
root="$work/alpine-rootfs"
# Use the host recorder only against a disposable copy. No package upgrades.
ISH_JIT_PIC=1 "$ish" -f "$root" /bin/sh -c 'cat /proc/ish/jit' > "$work/abi.txt"
for module in musl busybox; do
    case "$module" in
        musl) name=musl_1.2.5-r8; match=ld-musl ;;
        busybox) name=busybox_1.37.0-r8; match=busybox ;;
    esac
    rec="$work/$module.jsonl"
    ISH_JIT_PIC=1 ISH_JIT_RECORD="$rec" ISH_JIT_RECORD_MOD="$match" \
        "$ish" -f "$root" /bin/sh -ec '
            cd /tmp
            i=0; while [ "$i" -lt 256 ]; do echo "row $i"; i=$((i+1)); done > rows
            test "$(wc -l < rows)" -eq 256
            /bin/busybox sort rows > sorted
            /bin/busybox tar czf rows.tgz sorted
            /bin/busybox tar tzf rows.tgz
            /bin/busybox cat sorted > copy
            /bin/busybox cmp copy sorted
            echo minis-training-ok
        ' > "$work/$module.log" 2>&1
    python3 -c 'import sys;sys.exit(0 if "minis-training-ok" in open(sys.argv[1]).read().splitlines() else 1)' "$work/$module.log"
    test -s "$rec"
    symbol=$(printf '%s' "$name" | tr '.-' '__')
    python3 deps/ish/tools/jit_aot/gen.py "$rec" "$ish" "$root/data" "$work/aot_$name.S" --name "$symbol"
done
python3 deps/aot/tools/image_info.py --json "$work" > "$work/images.json"
python3 - "$work" <<'PY'
import json,sys,pathlib,re
w=pathlib.Path(sys.argv[1])
abi=re.search(r'\babi\s+([a-fA-F0-9]{8})\b',(w/'abi.txt').read_text())
if not abi: raise SystemExit('missing host ABI')
items=json.loads((w/'images.json').read_text())
expected={'aot_busybox_1.37.0-r8.S':('2f8b429ec88eacccb94c8bb23ec060ab4a028ee8','/bin/busybox'),
          'aot_musl_1.2.5-r8.S':('384940f9110e809da953d6fbabcb31d297c217b5','/lib/ld-musl-aarch64.so.1')}
if {x['file'] for x in items}!=set(expected): raise SystemExit('wrong image set')
for x in items:
    if (x['build_id'],x['module'])!=expected[x['file']] or x['abi']!=abi[1].lower() or not x['symbol'] or not x['translations']:
        raise SystemExit('image header mismatch: '+x['file'])
print('verified two host-recorded image headers, not an iOS ABI or runtime proof')
PY
cp "$work"/aot_*.S deps/aot/
cp "$work/images.json" deps/aot/direct-images.json
