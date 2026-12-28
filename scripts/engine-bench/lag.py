"""lag.py WINE PACE_EXE OUT — how old the picture on the screen is.

The frame loop of pace.c with vsync off, under the limits the launcher may
set, on a plain X server that shows a frame as soon as it has it (Xvfb).
shown.c reads the screen. The driver is pace.py's. With vsync on it would
wait for ever: it cannot tell when such a server has shown a frame.

Printed per phase: the frame rate, the time from an input to the frame that
shows it (mean, 10th and 90th percentile), and the age of the picture on the
screen averaged over time, which counts how long each frame stays.
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

# SIM:CPU:GPU:SECONDS, in milliseconds: next to nothing to draw, a game that
# runs at 130 FPS here, and one that cannot reach 60.
LOAD = ["1:1:1:5", "2:3:4:5", "4:6:14:5"]
# A 60 Hz display's rate, the launcher's cap for it, no cap.
LIMITS = ["60", "240", None]


def ages(trace, log):
    """Per phase: (frame rate, delays, age averaged over time)."""
    frames = [line.split() for line in trace.read_text().splitlines()]
    frames = [(int(p), int(n), float(i), float(d)) for p, n, i, d in frames]
    seen = [line.split() for line in log.read_text().splitlines()]
    seen = [(float(t), int(red)) for t, red in seen]
    out, at, shown = [], 0, []
    # A frame is on the screen after the GPU is done with it: the newest one
    # of that colour that was.
    for when, red in seen:
        while at < len(frames) and 0 < frames[at][3] <= when:
            at += 1
        for phase, number, entry, _ in reversed(frames[max(0, at - 200):at]):
            if number & 255 == red:
                shown.append((when, phase, entry))
                break
    for phase in range(len(LOAD)):
        mine = [f for f in frames if f[0] == phase and f[3]]
        start, end = mine[0][3] + 1000, mine[-1][3] - 100
        rate = sum(start < f[3] < end for f in mine) * 1000 / (end - start)
        here = [(w, e) for w, p, e in shown if p == phase and start < w < end]
        delays = sorted(w - e for w, e in here)
        area = sum(((w - e) + (after - e)) / 2 * (after - w)
                   for (w, e), (after, _) in zip(here, here[1:]))
        out.append((rate, delays, area / (here[-1][0] - here[0][0])))
    return out


def main():
    wine, program, out = (Path(a).resolve() for a in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    server = subprocess.Popen(["Xvfb", ":7", "-screen", "0", "1280x720x24"],
                              stderr=subprocess.DEVNULL)
    env = dict(os.environ, DISPLAY=":7", WINEPREFIX="/work/pfx/lag",
               WINEDEBUG="-all", VKD3D_DEBUG="fixme",
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d;"
                                "d3d12,d3d12core,dxgi=n",
               VK_DRIVER_FILES=str(program.parent / "lavapipe.json"))
    env.pop("WAYLAND_DISPLAY", None)
    means = {}
    try:
        time.sleep(1)
        subprocess.run([str(wine / "bin" / "wine"), "wineboot", "-i"],
                       env=env, timeout=300, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for limit in LIMITS:
            trace, log = out / f"lag-{limit}.trace", out / f"lag-{limit}.shown"
            run = dict(env, PACE_TRACE="Z:" + str(trace))
            if limit:
                run["VKD3D_FRAME_RATE"] = limit
            with open(log, "w") as pixels:
                eyes = subprocess.Popen(
                    [str(program.parent / "shown"), "300", "250", "100"],
                    env=env, stdout=pixels)
                done = subprocess.run(
                    [str(wine / "bin" / "wine"), str(program), "0", "1",
                     *LOAD], env=run, timeout=90, text=True, check=True,
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                eyes.terminate()
                eyes.wait()
            # Every run gives the GPU the same work.
            measured = re.search(r"([\d.]+) ms per copy", done.stdout)
            env.setdefault("PACE_COPY_MS", measured[1])
            print(f"vsync off, limited to {limit} FPS" if limit
                  else "vsync off, no limit", flush=True)
            means[limit] = []
            for load, (rate, delays, age) in zip(LOAD, ages(trace, log)):
                n = len(delays)
                means[limit].append(sum(delays) / n)
                print("  %-9s %6.1f FPS, shown %5.1f ms [%.1f-%.1f], on "
                      "screen %5.1f ms old" % (
                          load.rsplit(":", 1)[0], rate, means[limit][-1],
                          delays[n // 10], delays[n * 9 // 10], age),
                      flush=True)
        subprocess.run([str(wine / "bin" / "wineserver"), "-k"], env=env)
    finally:
        server.terminate()
        server.wait(10)
    before, now = means["60"], means["240"]
    # Sooner where the game can go faster, and no later where it cannot.
    ok = (now[0] < before[0] * 0.75 and now[1] < before[1] * 0.75
          and now[2] < before[2] + 6)
    print("  ok" if ok else "  FAILED: the higher cap does not show the "
          "input sooner", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
