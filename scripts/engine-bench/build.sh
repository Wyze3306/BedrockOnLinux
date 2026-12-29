#!/bin/bash
# build.sh WORK — a Wine to try the engine's patches with, in minutes.
#
# Takes the published WineGDK prefix the current pins name and puts on it the
# Unix halves of ntdll and winex11, windows.storage.dll, wined3d.dll,
# winhttp.dll and xgameruntime.dll,
# compiled from the same source with every patch of third_party/winegdk-native5,
# the ones in pending/ included. That is not an engine and never becomes one:
# engines come from build-winegdk.yml.
#
# Leaves WORK/wine-published, WORK/wine-patched, WORK/gamewin.exe,
# WORK/mapped.exe, WORK/syscalls.exe, WORK/pickers.exe, WORK/keys.exe,
# WORK/edges.exe and WORK/services.exe. Runs as root in a Fedora container (engine-bench.yml).
set -euo pipefail
WORK=$1
BENCH=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$BENCH/../.." && pwd)
DELTA=$ROOT/third_party/winegdk-native5
pin() { grep -m1 "^$1 = " "$ROOT/bol/config.py" | cut -d'"' -f2; }
mkdir -p "$WORK"
cd "$WORK"

echo "== Published prefix"
tag=$("$ROOT/scripts/winegdk-release-tag.sh")
curl -fsSL --retry 5 -o prefix.tar.gz \
  "https://github.com/Wyze3306/BedrockOnLinux/releases/download/files/winegdk-prefix-${tag#winegdk-}.tar.gz"
echo "$(pin WINEGDK_PREFIX_SHA256)  prefix.tar.gz" | sha256sum -c -
tar -xzf prefix.tar.gz
rm prefix.tar.gz
mv prefix wine-published
cp -a wine-published wine-patched

echo "== Source with every patch"
git config --global --add safe.directory '*'
git init -q source
git -C source remote add origin https://github.com/Weather-OS/WineGDK
git -C source fetch -q --depth 1 origin "$(pin WINEGDK_SOURCE_COMMIT)"
git -C source checkout -q FETCH_HEAD
shopt -s nullglob
# The pinned commit is the r12 delta and 0001 already.
for patch in "$DELTA"/0*.patch "$DELTA"/pending/0*.patch; do
  case $patch in */0001-*) continue ;; esac
  echo "   $(basename "$patch")"
  git -C source apply "$patch"
done
install -D -m 0644 "$ROOT/third_party/linux-uapi/ntsync.h" /usr/include/linux/ntsync.h

echo "== Unix halves of ntdll and winex11, windows.storage, wined3d, winhttp, xgameruntime"
mkdir -p build
cd build
../source/configure --enable-archs=x86_64 --disable-tests --without-gstreamer --without-pulse \
  --without-alsa --without-cups --without-sane --without-krb5 --without-pcap --without-usb \
  --without-opencl --without-wayland --without-v4l2 --without-gphoto --without-pcsclite \
  > configure.log 2>&1 || { tail -40 configure.log; exit 1; }
make -j"$(nproc)" dlls/ntdll/ntdll.so dlls/winex11.drv/winex11.so \
  dlls/windows.storage/x86_64-windows/windows.storage.dll \
  dlls/wined3d/x86_64-windows/wined3d.dll dlls/winhttp/x86_64-windows/winhttp.dll \
  dlls/xgameruntime/x86_64-windows/xgameruntime.dll > make.log 2>&1 \
  || { grep -n "error" make.log | head -40; tail -30 make.log; exit 1; }
grep -n "warning:.*" make.log | grep "dlls/\(ntdll\|winex11\|windows\|wined3d\|winhttp\)" | head -20 || true
install -m 0755 dlls/ntdll/ntdll.so dlls/winex11.drv/winex11.so \
  "$WORK/wine-patched/lib/wine/x86_64-unix/"
install -m 0755 dlls/windows.storage/x86_64-windows/windows.storage.dll \
  dlls/wined3d/x86_64-windows/wined3d.dll dlls/winhttp/x86_64-windows/winhttp.dll \
  dlls/xgameruntime/x86_64-windows/xgameruntime.dll \
  "$WORK/wine-patched/lib/wine/x86_64-windows/"
cd ..

echo "== Test programs"
mkdir -p include
cp -r /usr/include/vulkan /usr/include/vk_video include/
x86_64-w64-mingw32-gcc -O2 -Wall -I include "$BENCH/gamewin.c" -o gamewin.exe -lgdi32
x86_64-w64-mingw32-gcc -O2 -Wall -municode "$BENCH/mapped.c" -o mapped.exe
x86_64-w64-mingw32-gcc -O2 -Wall "$BENCH/syscalls.c" -o syscalls.exe
x86_64-w64-mingw32-gcc -O2 -Wall -municode "$BENCH/pickers.c" -o pickers.exe -lruntimeobject -luser32
x86_64-w64-mingw32-gcc -O2 -Wall "$BENCH/keys.c" -o keys.exe
x86_64-w64-mingw32-gcc -O2 -Wall "$BENCH/edges.c" -o edges.exe -ld3d11 -ld3dcompiler -ldxguid
x86_64-w64-mingw32-gcc -O2 -Wall "$BENCH/services.c" -o services.exe -lwinhttp
