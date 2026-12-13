#!/bin/bash
# cage-run.sh NAME MODE SECS [VAR=VAL ...]
#
# One row of the #494 bench (docs/INPUT-LATENCY.md): latd3d under an engine's
# Wine, DXVK dxgi and vkd3d-proton, windowed in a headless cage on the GPU,
# through XWayland (MODE x11) or winewayland (MODE wayland). Motions go
# through cage's virtual pointer (wlinj), the shown frame comes from cage's
# screencopy (wlcap), and analyze.py pairs them. VAR=VAL reach the
# application: LAT_VSYNC=1, LAT_GPU_MS=18, VKD3D_FRAME_RATE=59.88,
# VKD3D_SWAPCHAIN_PRESENT_MODE=MAILBOX...
#
# BENCH   work folder: app/ holds latd3d.exe beside vkd3d-proton's d3d12.dll
#         and d3d12core.dll and DXVK's dxgi.dll; bin/ holds wlinj, wlcap,
#         libVkLayer_inputlat.so and VkLayer_inputlat.json; pfx/ is a
#         throwaway Wine prefix, created on first use. Results: logs/NAME.
# ENGINE  engine folder; its files/bin/wine runs the application.
# DRM     render node cage draws with (default /dev/dri/renderD128).
# TRAIN   motions per row (default 40). NICE=1 runs at nice 19, for a
#         functional check only: the numbers then mean nothing.
#
# Run it under the bench lock, never while a game is being played, and
# never with a prefix that anything else uses: it stops its own wineserver.
set -u
: "${BENCH:?set BENCH to the work folder}" "${ENGINE:?set ENGINE to the engine folder}"
TOOLS=$(cd "$(dirname "$0")" && pwd)
NAME=$1 MODE=$2 SECS=$3
shift 3
L=$BENCH/logs/$NAME
RUN=$BENCH/run/$NAME
rm -rf "$L" "$RUN"
mkdir -p "$L" "$RUN"
chmod 700 "$RUN"
PRE=()
[ "${NICE:-0}" = 1 ] && PRE=(nice -n 19 ionice -c3)
{
  echo '#!/bin/bash'
  printf 'cd %q\n' "$BENCH/app"
  printf 'export WINEPREFIX=%q WINEDEBUG=-all\n' "$BENCH/pfx"
  echo "export WINEDLLOVERRIDES='d3d12,d3d12core,dxgi=n;winemenubuilder.exe=d'"
  # shellcheck disable=SC2016  # expanded by the child, not here
  echo 'export VKD3D_DEBUG=${VKD3D_DEBUG:-info}'
  printf 'export VK_ADD_LAYER_PATH=%q VK_INSTANCE_LAYERS=VK_LAYER_BOL_inputlat INPUTLAT_LOG=%q\n' \
    "$BENCH/bin" "$L/layer.log"
  if [ "$MODE" = wayland ]; then echo 'unset DISPLAY'; else echo 'unset WAYLAND_DISPLAY'; fi
  for kv in "$@"; do printf 'export %q\n' "$kv"; done
  printf 'exec %s %q latd3d.exe\n' "${PRE[*]}" "$ENGINE/files/bin/wine"
} > "$L/child.sh"
chmod +x "$L/child.sh"
printf '%s\n' "$@" > "$L/env.txt"

XDG_RUNTIME_DIR=$RUN WLR_BACKENDS=headless WLR_HEADLESS_OUTPUTS=1 \
  WLR_RENDER_DRM_DEVICE=${DRM:-/dev/dri/renderD128} WLR_LIBINPUT_NO_DEVICES=1 \
  setsid "${PRE[@]}" cage -- "$L/child.sh" > "$L/app.log" 2>&1 9>&- &
CAGE=$!
cleanup() {
  kill -TERM -- -"$CAGE" 2>/dev/null
  WINEPREFIX=$BENCH/pfx "$ENGINE/files/bin/wineserver" -k 2>/dev/null
  sleep 1
  kill -KILL -- -"$CAGE" 2>/dev/null
}
trap cleanup EXIT
for _ in $(seq 100); do [ -S "$RUN/wayland-0" ] && break; sleep 0.1; done
ok=0
for _ in $(seq 600); do
  grep -q "^frame 360" "$L/app.log" && { ok=1; break; }
  sleep 0.1
done
if [ $ok = 0 ]; then
  echo "$NAME: the application never reached frame 360"
  tail -20 "$L/app.log"
  exit 1
fi
export XDG_RUNTIME_DIR=$RUN WAYLAND_DISPLAY=wayland-0
"$BENCH/bin/wlcap" "$L/cap.log" "$SECS" > "$L/wlcap.err" 2>&1 9>&- &
CAP=$!
sleep 1
printf 'a 640 360\ns 300\nt %s 450 200\n' "${TRAIN:-40}" \
  | "$BENCH/bin/wlinj" > "$L/inj.log" 2> "$L/wlinj.err" 9>&-
wait "$CAP"
cleanup
trap - EXIT
LAYER=$(grep -l "^F " "$L"/layer.log.* 2>/dev/null | head -1)
if [ -z "$LAYER" ]; then
  echo "$NAME: the layer logged no frames"
  exit 1
fi
python3 "$TOOLS/analyze.py" "$L/inj.log" "$LAYER" - --pw "$L/cap.log" \
  --label "$NAME" --json "$L/result.json" > "$L/summary.json"
python3 - "$L/result.json" "$LAYER" <<'EOF'
import json
import sys

s = json.load(open(sys.argv[1]))["summary"]
lines = open(sys.argv[2]).read().splitlines()


def f(k):
    v = s.get(k)
    return "%5.1f [%5.1f-%5.1f]" % (v["mean"], v["p10"], v["p90"]) if v else "      -      "


modes = sorted({line.split()[4] for line in lines if line.startswith("S ")})
print("%-28s used %2d/%2d  qp %s  shown %s  frame %.2f ms  %s" % (
    s["label"], s["used"], s["injections"], f("qp"), f("comp"),
    s["frame_ms_median"] or 0, " ".join(modes)))
EOF
