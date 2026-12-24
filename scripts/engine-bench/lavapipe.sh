#!/bin/bash
# lavapipe.sh WORK — Mesa's software Vulkan with VK_KHR_present_wait.
#
# vkd3d-proton only paces frames, and only waits for the screen with vsync on,
# where the driver has that extension. Every real driver does and Mesa's window
# system code implements it for all of them, but lavapipe does not announce it.
# Built for pace.py, which would otherwise measure a path no player takes.
set -euo pipefail
WORK=$1
mkdir -p "$WORK/pace"
readonly TAG=mesa-25.3.6 COMMIT=06f9e28304d5d3f109c33535c1c25b9df5769af2
cd "$WORK"

echo "== $TAG: lavapipe with present wait"
git init -q mesa
git -C mesa fetch -q --depth 1 https://gitlab.freedesktop.org/mesa/mesa.git "$COMMIT"
git -C mesa -c advice.detachedHead=false checkout -q "$COMMIT"
driver=mesa/src/gallium/frontends/lavapipe/lvp_device.c
sed -i -e 's/^   \.KHR_swapchain  *= true,$/&\n   .KHR_present_id = true,\n   .KHR_present_wait = true,/' \
  -e 's/^      \.swapchainMaintenance1 = true,$/&\n      .presentId = true,\n      .presentWait = true,/' "$driver"
grep -c 'KHR_present_wait = true\|presentWait = true' "$driver" | grep -qx 2 \
  || { echo "lavapipe's lists look different"; exit 1; }
{ meson setup mesa-build mesa --buildtype release -Dvulkan-drivers=swrast -Dgallium-drivers=llvmpipe \
    -Dplatforms=x11,wayland -Dllvm=enabled -Dshared-llvm=enabled -Dopengl=false -Dglx=disabled \
    -Degl=disabled -Dgbm=disabled -Dgles1=disabled -Dgles2=disabled -Dglvnd=disabled -Dvideo-codecs= \
    -Dvulkan-layers= -Dtools= && ninja -C mesa-build src/gallium/targets/lavapipe/libvulkan_lvp.so; } \
  > lavapipe.log 2>&1 || { grep -in "error" lavapipe.log | head -20 || true; tail -30 lavapipe.log; exit 1; }
printf '{"file_format_version": "1.0.0", "ICD": {"library_path": "%s", "api_version": "1.4.0"}}\n' \
  "$WORK/mesa-build/src/gallium/targets/lavapipe/libvulkan_lvp.so" > pace/lavapipe.json
