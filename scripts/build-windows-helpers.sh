#!/usr/bin/env bash
# Build the small Windows programs the launcher ships in bol/, from src/.
#
#   desktop-bridge.exe     tells the launcher when the game is minimized inside
#                          Wine's virtual desktop
#   fullscreen-nudge.exe   makes the game redraw at the size of the screen
#   injector.exe           loads a client .dll into the running game
#   levi-loader.dll        starts LeviLamina's mod loader with the game
#
# They are committed built because the launcher also runs straight from a
# checkout and from pip, where there is no Windows compiler to build them with.
# --check is what stands behind the committed copies: it builds the four again
# and fails unless every one is the same file, byte for byte. CI runs it on
# each push and before each package, in the container docs/BUILD.md names.
#
# Usage: build-windows-helpers.sh            rebuild them in bol/
#        build-windows-helpers.sh DIR        build them into DIR instead
#        build-windows-helpers.sh --check [DIR]
#                                            compare a fresh build with bol/;
#                                            the build is left in DIR if given
#
# Another compiler (CC=...) gives programs that work the same but are not the
# same bytes, so --check only means something with the pinned one.
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CC="${CC:-x86_64-w64-mingw32-gcc}"
export LC_ALL=C

usage() { echo "usage: ${0##*/} [--check] [DIR]" >&2; exit 2; }

check=0
if [ "${1:-}" = "--check" ]; then check=1; shift; fi
[ "$#" -le 1 ] || usage
case "${1:-}" in -*) usage ;; esac

command -v "$CC" >/dev/null 2>&1 \
  || { echo "!! missing required tool: $CC (Debian: gcc-mingw-w64-x86-64)" >&2; exit 2; }

if [ -n "${1:-}" ]; then
  mkdir -p "$1"
  OUT="$(cd "$1" && pwd)"
elif [ "$check" -eq 1 ]; then
  OUT="$(mktemp -d)"
  trap 'rm -rf "$OUT"' EXIT
else
  OUT="$ROOT/bol"
fi
if [ "$check" -eq 1 ] && [ "$OUT" = "$ROOT/bol" ]; then
  echo "!! --check would overwrite the files it compares with" >&2
  exit 2
fi

echo "== $("$CC" --version | head -n1)"
cd "$ROOT/src"

# No timestamp: ld would write the build time into the header.
program() {
  "$CC" -O2 -municode -s -Wl,--no-insert-timestamp "$1.c" -o "$OUT/$1.exe"
}
program desktop-bridge
program fullscreen-nudge
program injector

# ld picks a DLL's base address from the path it writes to, so the address is
# spelled out: the same file comes out wherever it is built.
"$CC" -O2 -shared -s -nostartfiles \
  -Wl,--no-insert-timestamp -Wl,--image-base=0x3b5350000 -Wl,-e,DllMain \
  levi-loader.c -o "$OUT/levi-loader.dll" -lkernel32 -luser32

drift=0
for name in desktop-bridge.exe fullscreen-nudge.exe injector.exe levi-loader.dll; do
  echo "$(sha256sum "$OUT/$name" | cut -d' ' -f1)  $name"
  [ "$check" -eq 1 ] || continue
  if ! cmp "$ROOT/bol/$name" "$OUT/$name"; then
    drift=1
    echo "!! bol/$name is not what src/${name%.*}.c builds" >&2
  fi
done

if [ "$drift" -ne 0 ]; then
  echo "!! run scripts/build-windows-helpers.sh in the container of docs/BUILD.md and commit bol/" >&2
  exit 1
fi
if [ "$check" -eq 1 ]; then echo "== bol/ holds exactly what src/ builds"; fi
