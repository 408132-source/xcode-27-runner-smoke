#!/bin/bash
# ============================================================================
# [T-ios-aojit] Assemble the AOJIT images into deps/libs/libish_aot.a
# ============================================================================
# An AOT image (aot_<name>.S, from deps/ish/tools/jit_aot/gen.py) is the ARM64
# JIT's translations of one guest module, recorded ahead of time. It carries a
# constructor that calls ish_aot_register(), so the app links the archive with
# -force_load. The images are too large for git (hundreds of MB of assembly):
# they live in deps/aot/ (gitignored) — see deps/aot/README.md.
#
# Each image must come from the same ish as libish (same "abi" in
# /proc/ish/jit) and match the guest file by build-id; a mismatch is not an
# error, the runtime just rejects or never hits that image.
#
# Usage: deps/build_aot.sh        (called by build_ish.sh)
#   PLATFORM=iphoneos (default)     -> deps/libs/libish_aot.a
#   PLATFORM=iphonesimulator        -> deps/libs/iphonesimulator/libish_aot.a
#   PLATFORM=macosx                 -> deps/libs/macosx/libish_aot.a
#                                      (called by build_ish_macos.sh)
# The images are plain arm64 code, so the same .S files serve both; only the
# Mach-O platform (and so the SDK / min-version flag) differs. Each platform
# keeps its own object cache so neither one invalidates the other's.
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AOT_DIR="$SCRIPT_DIR/aot"
MIN_IOS="${IOS_DEPLOYMENT_TARGET:-14.0}"
PLATFORM="${PLATFORM:-iphoneos}"
case "$PLATFORM" in
    iphoneos)
        OBJ_DIR="$AOT_DIR/.build"
        OUT_DIR="$SCRIPT_DIR/libs"
        MIN_FLAG="-miphoneos-version-min=$MIN_IOS"
        ;;
    iphonesimulator)
        OBJ_DIR="$AOT_DIR/.build-iphonesimulator"
        OUT_DIR="$SCRIPT_DIR/libs/iphonesimulator"
        MIN_FLAG="-mios-simulator-version-min=$MIN_IOS"
        ;;
    macosx)
        OBJ_DIR="$AOT_DIR/.build-macosx"
        OUT_DIR="$SCRIPT_DIR/libs/macosx"
        MIN_FLAG="-mmacosx-version-min=${MACOS_DEPLOYMENT_TARGET:-14.0}"
        ;;
    *) echo "❌ unknown PLATFORM=$PLATFORM (iphoneos|iphonesimulator|macosx)" >&2; exit 1 ;;
esac
OUT="$OUT_DIR/libish_aot.a"
# Only the bootstrap build may need a placeholder. The recorded build must
# not fall back to it, or trust a timestamp from a previous SDK/recording.
strict="${MINIS_REQUIRE_AOT_IMAGES-false}"
case "$strict" in
    true|false) ;;
    *) echo 'MINIS_REQUIRE_AOT_IMAGES must be true or false' >&2; exit 2 ;;
esac
shopt -s nullglob
images=("$AOT_DIR"/aot_*.S)
if [ "$strict" = true ] && [ "${#images[@]}" -eq 0 ]; then
    echo 'Recorded AOT images required; refusing stub archive' >&2
    exit 1
fi
for src in "${images[@]+"${images[@]}"}"; do
    if [ ! -f "$src" ] || [ ! -s "$src" ] || [ -L "$src" ] || [ "${src##*/}" = aot_none.S ]; then
        echo "Invalid AOT image: $src" >&2
        exit 1
    fi
done

SDK="$(xcrun --sdk "$PLATFORM" --show-sdk-path)"
mkdir -p "$OBJ_DIR" "$OUT_DIR"
# Stage under the destination so publishing the archive is one rename. Wait
# for every assembler even on failure before removing this run's own files.
work=$(mktemp -d "$OUT_DIR/.build-aot.XXXXXXXX")
trap 'wait || :; rm -rf -- "$work"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

objs=()
pids=()
for src in "${images[@]+"${images[@]}"}"; do
    obj="$OBJ_DIR/$(basename "${src%.S}").o"
    if [ "$strict" = false ] && [ -f "$obj" ] && [ ! -L "$obj" ] && [ -s "$obj" ] && [ "$obj" -nt "$src" ]; then
        echo "⏭️  $(basename "$src") unchanged"
        objs+=("$obj")
        continue
    fi
    echo "🔧 assembling $(basename "$src") ($(du -h "$src" | cut -f1)) for $PLATFORM"
    obj="$work/${obj##*/}"
    objs+=("$obj")
    xcrun --sdk "$PLATFORM" clang -c -arch arm64 -isysroot "$SDK" \
        "$MIN_FLAG" -o "$obj" "$src" &
    pids+=("$!")
done
failed=0
for pid in "${pids[@]+"${pids[@]}"}"; do
    wait "$pid" || failed=1
done
if [ "$failed" -ne 0 ]; then
    echo 'AOT assembly failed; archive not updated' >&2
    exit 1
fi

if [ ${#objs[@]} -eq 0 ]; then
    # No images: a stub member so -force_load still has an archive to load.
    echo "ℹ️  no AOT images in $AOT_DIR, building an empty libish_aot.a"
    stub="$work/aot_none.o"
    echo 'void ish_aot_none(void) {}' | xcrun --sdk "$PLATFORM" clang -x c -c -arch arm64 \
        -isysroot "$SDK" "$MIN_FLAG" -o "$stub" -
    objs=("$stub")
fi

# Keep the last usable archive in place until every object and the new
# archive have succeeded. Only staged objects need to enter the cache;
# verify_direct.py reads these exact files back after the recorded build.
for obj in "${objs[@]}"; do
    if [ ! -f "$obj" ] || [ ! -s "$obj" ] || [ -L "$obj" ]; then
        echo "Missing or invalid AOT object: $obj" >&2
        exit 1
    fi
done
candidate="$work/libish_aot.a"
xcrun libtool -static -o "$candidate" "${objs[@]}" || {
    rc=$?
    echo "AOT archiver failed (exit $rc); archive not updated" >&2
    exit "$rc"
}
if [ ! -f "$candidate" ] || [ ! -s "$candidate" ] || [ -L "$candidate" ]; then
    echo 'AOT archiver produced no usable output' >&2
    exit 1
fi

# An archiver can return success for a truncated or stale archive. Check the
# exact member list (including multiplicity) and stream the objects back before
# touching the cache or replacing the previous archive. Darwin ar can list
# one leading table of contents; llvm-ar normally hides it.
if ! xcrun ar -t "$candidate" > "$work/list"; then
    echo 'Cannot read AOT archive; archive not updated' >&2
    exit 1
fi
{
    first=true
    while IFS= read -r member; do
        if [ "$first" = true ]; then
            first=false
            case "$member" in
                __.SYMDEF|"__.SYMDEF SORTED"|__.SYMDEF_64|"__.SYMDEF_64 SORTED") continue ;;
            esac
        fi
        printf '%s\n' "$member"
    done < "$work/list"
} | LC_ALL=C sort > "$work/actual"
printf '%s\n' "${objs[@]##*/}" | LC_ALL=C sort > "$work/expected"
if ! cmp -s "$work/expected" "$work/actual"; then
    echo 'AOT archive member mismatch; archive not updated' >&2
    exit 1
fi
for obj in "${objs[@]}"; do
    if ! xcrun ar -p "$candidate" "${obj##*/}" | cmp -s "$obj" -; then
        echo "AOT member readback failed: ${obj##*/}; archive not updated" >&2
        exit 1
    fi
done
for obj in "${objs[@]}"; do
    if [ "${obj%/*}" = "$work" ] && [ "${obj##*/}" != aot_none.o ]; then
        mv -f "$obj" "$OBJ_DIR/${obj##*/}"
    fi
done
mv -f "$candidate" "$OUT"
echo "✅ $OUT ($(du -h "$OUT" | cut -f1), ${#images[@]} image(s))"
