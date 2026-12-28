#!/bin/bash
# vkd3d.sh WORK — vkd3d-proton with this project's patches, x86_64 only.
#
# The source and patches of third_party/vkd3d-proton-universal, the ones in
# pending/ included, built with Fedora's mingw, and DXVK's dxgi.dll from its
# release, beside pace.exe in WORK/pace. For the bench only: the payload that
# ships comes from build-vkd3d.yml.
set -euo pipefail
WORK=$1
BENCH=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$BENCH/../.." && pwd)
BUNDLE=$ROOT/third_party/vkd3d-proton-universal
# shellcheck source=/dev/null
. "$BUNDLE/provenance.env"
mkdir -p "$WORK/pace"
cd "$WORK"

echo "== vkd3d-proton $VKD3D_TAG with every patch"
git -c advice.detachedHead=false clone -q --depth 1 --branch "$VKD3D_TAG" --recurse-submodules --shallow-submodules -j4 \
  "$VKD3D_UPSTREAM_URL" vkd3d
[ "$(git -C vkd3d rev-parse HEAD)" = "$VKD3D_BASE_COMMIT" ]
shopt -s nullglob
for patch in "$BUNDLE"/restore-nv-dgc.patch "$BUNDLE"/fix-*.patch \
    "$BUNDLE"/start-*.patch "$BUNDLE"/pending/*.patch; do
  echo "   $(basename "$patch")"
  git -C vkd3d apply --whitespace=nowarn "$patch"
done
cd vkd3d
{ meson setup --cross-file build-win64.txt --buildtype release -Denable_tests=false \
    -Denable_extras=false "$WORK/vkd3d-build" && ninja -C "$WORK/vkd3d-build"; } > "$WORK/vkd3d.log" 2>&1 \
  || { grep -n "error" "$WORK/vkd3d.log" | head -30 || true; tail -30 "$WORK/vkd3d.log"; exit 1; }
grep -n "swapchain.c.*warning" "$WORK/vkd3d.log" | head || true
find "$WORK/vkd3d-build" -name 'd3d12*.dll' -exec cp {} "$WORK/pace/" \;

echo "== DXVK's dxgi and the test program"
cd "$WORK"
curl -fsSL --retry 5 "https://github.com/doitsujin/dxvk/releases/download/v3.0.1/dxvk-3.0.1.tar.gz" \
  | tar -xz -C pace --strip-components=2 dxvk-3.0.1/x64/dxgi.dll
x86_64-w64-mingw32-gcc -O2 -Wall "$BENCH/pace.c" -o pace/pace.exe -ld3d12 -ldxgi -ldxguid -lgdi32
ls -l pace
