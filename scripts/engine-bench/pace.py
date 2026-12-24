"""pace.py WINE PACE_EXE OUT — the frame loop of pace.c on a virtual desktop.

Each row runs the same game with and without the engine's adaptive latency
(VKD3D_SWAPCHAIN_ADAPTIVE_LATENCY_RATE, #494) and prints what pace.exe says.
The GPU is lavapipe (lavapipe.sh): Mesa's software Vulkan stands in for a
slow card, on a thread of its own. What a real card's driver adds is not in
these numbers.
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

# SIM:CPU:GPU:SECONDS, in milliseconds: a card that cannot keep up while the
# processor has work too, then a light scene, then the first one again.
LOAD = ["4:6:14:5", "2:3:4:5", "4:6:14:5"]
PACE = {"VKD3D_FRAME_RATE": "59.88"}
# What, window system, vsync, environment, rate frames are wanted at.
ROWS = [
    ("vsync off, paced", "x11", "0", PACE, "59.88"),
    ("vsync off, paced", "wayland", "0", PACE, "59.88"),
    ("vsync on", "wayland", "1", {}, "60.00"),
    ("vsync on, on a display slower than thought", "slow wayland", "1", {},
     "60.00"),
    # Without present wait vkd3d-proton cannot see that the display is what
    # holds the frames back: the extra one gains nothing and has to go.
    ("vsync on, on that display and without present wait", "slow wayland",
     "1", {"VK_DRIVER_FILES": "/usr/share/vulkan/icd.d/lvp_icd.x86_64.json"},
     "60.00"),
]
PHASE = re.compile(r"phase \d .*: ([\d.]+) FPS, .* input ([\d.]+) ms old")


def verdict(off, on, faster):
    """What the setting did to each phase that it should not have.

    off and on are (frame rate, age of the input) for each phase."""
    wrong = []
    for n, (before, after) in enumerate(zip(off, on)):
        heavy = LOAD[n] == LOAD[0]
        if heavy and faster and after[0] < before[0] * 1.15:
            wrong.append(f"phase {n} is no faster")
        # Half a refresh is what the higher frame rate may cost at most.
        if after[1] > before[1] + (8.3 if heavy and faster else 6):
            wrong.append(f"phase {n} shows older input")
        if after[0] < before[0] * 0.95:
            wrong.append(f"phase {n} is slower")
    return wrong


def main():
    wine, program, out = (Path(a).resolve() for a in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    log = open(out / "weston.log", "w")
    # The headless output counts a whole refresh from the end of a repaint,
    # which starts 7 ms before the next one is due: 38 Hz in all. The usual
    # desktop repaints as soon as the last frame is out instead, at 60 Hz.
    desktops = []
    for name, window, options in (("bench", 16, ["--xwayland"]),
                                  ("slow", 7, [])):
        config = out / f"{name}.ini"
        config.write_text(f"[core]\nrepaint-window={window}\n")
        desktops.append(subprocess.Popen(
            ["weston", "--backend=headless", "--renderer=pixman",
             "--width=1280", "--height=720", f"--socket={name}",
             "--idle-time=0", f"--config={config}", *options],
            stdout=log, stderr=log))
    env = dict(os.environ, WINEPREFIX="/work/pfx/pace", WINEDEBUG="-all",
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d;"
                                "d3d12,d3d12core,dxgi=n",
               VKD3D_DEBUG="fixme", VKD3D_LOG_FILE="",
               VK_DRIVER_FILES=str(program.parent / "lavapipe.json"))
    env.pop("DISPLAY", None)
    status, per_copy = 0, None
    try:
        for _ in range(100):
            if (runtime / "bench").exists() and (runtime / "slow").exists():
                break
            time.sleep(0.1)
        time.sleep(1)
        x11 = dict(env, DISPLAY=":0")
        x11.pop("WAYLAND_DISPLAY", None)
        displays = {"x11": x11,
                    "wayland": dict(env, WAYLAND_DISPLAY="bench"),
                    "slow wayland": dict(env, WAYLAND_DISPLAY="slow")}
        subprocess.run([str(wine / "bin" / "wine"), "wineboot", "-i"],
                       env=x11, timeout=300, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for number, (name, window, sync, settings, rate) in enumerate(ROWS):
            seen = {}
            for adapt in ("off", "on"):
                print(f"{name}, {window}, adaptive latency {adapt}",
                      flush=True)
                run = dict(displays[window], **settings)
                if adapt == "on":
                    run["VKD3D_SWAPCHAIN_ADAPTIVE_LATENCY_RATE"] = rate
                if per_copy:
                    run["PACE_COPY_MS"] = per_copy
                # The desktop keeps the driver it began with.
                for option in ("-k", "-w"):
                    subprocess.run([str(wine / "bin" / "wineserver"), option],
                                   env=run)
                path = out / f"{number}-{window.replace(' ', '-')}-{adapt}.log"
                with open(path, "w") as errors:
                    done = subprocess.run(
                        [str(wine / "bin" / "wine"), str(program), sync, "1",
                         *LOAD], env=run, stderr=errors, timeout=120,
                        stdout=subprocess.PIPE, text=True)
                print("  " + done.stdout.strip().replace("\n", "\n  "),
                      flush=True)
                for line in path.read_text(errors="replace").splitlines():
                    if "one frame early" in line or "taking the extra" in line:
                        print("  vkd3d: " + line.split(": ", 1)[-1])
                measured = re.search(r"([\d.]+) ms per copy", done.stdout)
                per_copy = per_copy or (measured and measured[1])
                seen[adapt] = [tuple(map(float, phase)) for phase in
                               PHASE.findall(done.stdout)]
                if done.returncode or len(seen[adapt]) != len(LOAD):
                    status = 1
            wrong = verdict(seen["off"], seen["on"], "slow" not in window)
            print("  FAILED: " + "; ".join(wrong) if wrong else "  ok",
                  flush=True)
            if wrong:
                status = 1
        subprocess.run([str(wine / "bin" / "wineserver"), "-k"], env=x11)
    finally:
        for desktop in desktops:
            desktop.terminate()
            desktop.wait(10)
    return status


if __name__ == "__main__":
    sys.exit(main())
