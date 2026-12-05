#!/usr/bin/env bash
# Build the wine-uwp runtime the UWP releases of Minecraft run on (bol.uwp),
# from the pinned wine-uwp commit plus third_party/wine-uwp/patches, as
# wine-uwp's own release workflow builds it: the Wine release its
# .github/workflows/release.yml names, wine-uwp's wine/ files copied over it,
# autoreconf, a WoW64 build, then packaging/build-dist.sh.
#
#   scripts/build-wine-uwp.sh WORKDIR
#
# Leaves in dist/:
#   wine-uwp-<rev>-<sha12>-x86_64.tar.xz       the runtime, as the launcher unpacks it
#   wine-uwp-src-<rev>-<sha12>.tar.xz          the Wine source it was built from, patched
# each with a .sha256 sidecar. <rev> is WINE_UWP_UPSTREAM_TAG plus -p<n> for the
# n patches; <sha12> is the first 12 characters of the runtime's SHA-256, so a
# name in the launcher's file store always names one set of bytes even though
# a Wine build is not reproducible from run to run. Prints the values to pin
# back into bol/config.py.
set -Eeuo pipefail

WORK="$(realpath -m "${1:?usage: build-wine-uwp.sh WORKDIR}")"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REMOTE="${WINE_UWP_REMOTE:-https://github.com/designgears/wine-uwp}"

for t in git curl tar xz sha256sum autoreconf make gcc x86_64-w64-mingw32-gcc \
         i686-w64-mingw32-gcc objdump; do
  command -v "$t" >/dev/null || { echo "!! need $t" >&2; exit 1; }
done

pin() { grep -m1 "^$1 = " "$SRC/bol/config.py" | cut -d'"' -f2; }
COMMIT="$(pin WINE_UWP_SOURCE_COMMIT)"
UPSTREAM_TAG="$(pin WINE_UWP_UPSTREAM_TAG)"
[ -n "$COMMIT" ] && [ -n "$UPSTREAM_TAG" ] || {
  echo "!! WINE_UWP_SOURCE_COMMIT / WINE_UWP_UPSTREAM_TAG missing from bol/config.py" >&2
  exit 1
}
PATCHES="$SRC/third_party/wine-uwp/patches"
PATCH_LEVEL="$(find "$PATCHES" -maxdepth 1 -name '*.patch' 2>/dev/null | wc -l)"
REV="$UPSTREAM_TAG"
[ "$PATCH_LEVEL" -eq 0 ] || REV="$REV-p$PATCH_LEVEL"

rm -rf "$WORK"
mkdir -p "$WORK"
TREE="$WORK/wine-uwp"
echo "== Fetching wine-uwp $COMMIT"
git init -q "$TREE"
git -C "$TREE" remote add origin "$REMOTE"
git -C "$TREE" fetch -q --depth 1 origin "$COMMIT"
git -C "$TREE" checkout -q FETCH_HEAD

# The Wine release is the one wine-uwp's release workflow names at that commit.
recipe="$TREE/.github/workflows/release.yml"
WINE_VERSION="$(sed -n "s/^ *WINE_VERSION: *'\([0-9.]*\)'.*/\1/p" "$recipe" | head -1)"
WINE_SHA256="$(sed -n 's/^ *WINE_SHA256: *\([0-9a-f]\{64\}\).*/\1/p' "$recipe" | head -1)"
[ -n "$WINE_VERSION" ] && [ -n "$WINE_SHA256" ] || {
  echo "!! no WINE_VERSION / WINE_SHA256 in wine-uwp's release.yml" >&2
  exit 1
}
echo "== Wine $WINE_VERSION"
curl -fsSL --retry 5 -o "$WORK/wine.tar.xz" \
  "https://dl.winehq.org/wine/source/${WINE_VERSION%%.*}.x/wine-${WINE_VERSION}.tar.xz"
echo "$WINE_SHA256  $WORK/wine.tar.xz" | sha256sum -c -
WSRC="$WORK/wine-src"
mkdir -p "$WSRC"
tar -xf "$WORK/wine.tar.xz" -C "$WSRC" --strip-components=1
rm "$WORK/wine.tar.xz"
# exactly the files wine/FILES lists, as wine-uwp's workflow copies them
grep -v '^\s*#' "$TREE/wine/FILES" | grep -v '^\s*$' | while read -r f; do
  mkdir -p "$WSRC/$(dirname "$f")"
  cp -f "$TREE/wine/$f" "$WSRC/$f"
done
for p in "$PATCHES"/*.patch; do
  [ -e "$p" ] || continue
  echo "== Applying $(basename "$p")"
  git -C "$WSRC" apply -p1 --whitespace=nowarn "$p"
done
(cd "$WSRC" && autoreconf -f)

echo "== Building Wine"
BUILD="$WORK/wine-build"
mkdir -p "$BUILD"
# i386_CFLAGS: the flags that keep mingw GCC 13 clear of an internal compiler
# error on i386 (GCC PR109276, in mfplat), as wine-uwp's workflow passes them.
(cd "$BUILD" && "$WSRC/configure" --enable-archs=i386,x86_64 \
  i386_CFLAGS="-g -O2 -mpreferred-stack-boundary=4 -mincoming-stack-boundary=2" \
  > configure.out)
tail -n 30 "$BUILD/configure.out"
make -C "$BUILD" -j"$(nproc)" > "$BUILD/make.out" 2>&1 || { tail -n 80 "$BUILD/make.out"; exit 1; }

echo "== Packaging"
DIST="$WORK/dist"
WINE_BUILD="$BUILD" "$TREE/packaging/build-dist.sh" "$DIST/wine-uwp"
for a in x86_64 i386; do
  [ -f "$DIST/wine-uwp/lib/wine/$a-windows/kernel32.dll" ] || {
    echo "!! no $a-windows modules in the tree" >&2
    exit 1
  }
done
# What the patches are for, checked in the result rather than trusted.
objdump -p "$DIST/wine-uwp/lib/wine/x86_64-windows/kernel32.dll" | grep -q 'ResolveDelayLoadsFromDll' || {
  echo "!! kernel32 does not export ResolveDelayLoadsFromDll" >&2
  exit 1
}
objdump -p "$DIST/wine-uwp/lib/wine/x86_64-windows/mfplat.dll" | grep -q 'MFCreateTelemetrySession' || {
  echo "!! mfplat does not export MFCreateTelemetrySession" >&2
  exit 1
}
glibc="$(objdump -T "$DIST/wine-uwp/bin/wine" "$DIST"/wine-uwp/lib/wine/x86_64-unix/*.so \
  | grep -o 'GLIBC_[0-9.]*' | sort -Vu | tail -1)"
echo "glibc needed: $glibc"

mkdir -p "$SRC/dist"
stamp="$(git -C "$TREE" log -1 --format=%ct)"
tmp="$SRC/dist/wine-uwp-$REV-x86_64.tar.xz.part"
tar -C "$DIST" --sort=name --mtime="@$stamp" --owner=0 --group=0 --numeric-owner -cf - wine-uwp \
  | xz -T0 -9 > "$tmp"
sha="$(sha256sum "$tmp" | cut -d' ' -f1)"
name="wine-uwp-$REV-${sha:0:12}-x86_64.tar.xz"
mv "$tmp" "$SRC/dist/$name"
(cd "$SRC/dist" && sha256sum "$name" > "$name.sha256")

# LGPL-2.1: the complete source of what was built, the patches applied, beside it.
srcname="wine-uwp-src-$REV-${sha:0:12}.tar.xz"
rm -rf "$WSRC/autom4te.cache"
tar -C "$WORK" --sort=name --mtime="@$stamp" --owner=0 --group=0 --numeric-owner \
  --transform "s,^wine-src,wine-uwp-src-$REV," -cf - wine-src | xz -T0 -9 > "$SRC/dist/$srcname"
(cd "$SRC/dist" && sha256sum "$srcname" > "$srcname.sha256")

echo
echo "WINE_UWP_TAG = \"$REV\""
echo "WINE_UWP_ASSET = \"$name\""
echo "WINE_UWP_SHA256 = \"$sha\""
