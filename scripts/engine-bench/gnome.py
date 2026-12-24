#!/usr/bin/env python3
"""gnome.py WINE EXE OUT — does the game's window survive GNOME's fullscreen?

Runs gamewin.exe, which goes fullscreen and back the way Minecraft does, under
a real GNOME Shell on a virtual monitor, through Xwayland, and looks at
screenshots: in fullscreen the four coloured corners of the picture must be in
the corners of the screen, and windowed they must be where Wine says the
client area is. Pictures of the failures, and gamewin's own log, go to OUT.
Run it under dbus-run-session. Exit status: the number of failed checks.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import Image

# "3840x2160@2" is a 4K monitor at 200 %: BENCH_MONITOR takes several.
MONITORS = os.environ.get("BENCH_MONITOR", "1600x900,3840x2160@2").split(",")
ROUNDS = int(os.environ.get("BENCH_ROUNDS", "6"))
STARTS = int(os.environ.get("BENCH_STARTS", "10"))
ANIMATIONS = os.environ.get("BENCH_ANIMATIONS", "1") != "0"
# Milliseconds between two looks at its messages, longer than the 250 ms of
# GNOME's animation: Minecraft's window is that slow while it starts.
BUSY = 400
PREFIX = Path("/work/pfx")
CORNERS = {"top left": (255, 0, 0), "top right": (0, 255, 0),
           "bottom left": (0, 0, 255), "bottom right": (255, 255, 0)}
BODY = (32, 112, 64)


def call(dest, path, method, *args):
    done = subprocess.run(
        ["gdbus", "call", "--session", "--dest", dest, "--object-path", path,
         "--method", method, *args], capture_output=True, text=True)
    return done.stdout.strip() if not done.returncode else None


def shell(script):
    """What a line of JavaScript says inside GNOME Shell."""
    answer = call("org.gnome.Shell", "/org/gnome/Shell",
                  "org.gnome.Shell.Eval", script)
    if not answer or not answer.startswith("(true, "):
        return None
    text = answer[len("(true, "):-1]
    text = text[1:-1].replace("\\\\", "\\").replace("\\'", "'")
    try:
        return json.loads(text)
    except ValueError:
        return text


def screenshot(path):
    call("org.gnome.Shell.Screenshot", "/org/gnome/Shell/Screenshot",
         "org.gnome.Shell.Screenshot.Screenshot", "false", "false", str(path))
    return Image.open(path).convert("RGB")


WINDOWS = """
global.get_window_actors().map(a => {
  const w = a.meta_window, r = w.get_frame_rect(), b = w.get_buffer_rect();
  return {title: w.title, fullscreen: w.fullscreen,
          maximized: w.maximized_vertically ?? w.is_maximized(),
          frame: [r.x, r.y, r.width, r.height],
          buffer: [b.x, b.y, b.width, b.height],
          minimized: w.minimized, focus: w.has_focus(),
          held: a.__animationInfo?.frozen ?? false};
})"""


# GNOME Shell's own account of its animations: it holds a window's picture back
# in the first of these functions, and lets it go in one of the others.
TRACE = """
(() => {
  const wm = Main.wm, lines = global.benchTrace = [], since = Date.now();
  const say = (what, a) => lines.push([Date.now() - since, what,
    ...['_mapping', '_resizing', '_resizePending'].filter(s => wm[s].has(a)),
    a.__animationInfo ? (a.__animationInfo.frozen ? 'held' : 'shown') : '-',
    a.mapped ? 'mapped' : 'unmapped',
    ...['opacity', 'scale-x', 'scale-y', 'translation-y'].filter(
      p => a.get_transition(p))].join(' '));
  for (const name of ['_prepareAnimationInfo', '_clearAnimationInfo',
                      '_sizeChangeWindowDone', '_mapWindowDone']) {
    const real = wm[name];
    wm[name] = function (...args) {
      const actor = args.find(a => a?.meta_window);
      if (actor) say('> ' + name, actor);
      const answer = real.apply(this, args);
      if (actor) say('< ' + name, actor);
      return answer;
    };
  }
  for (const name of ['map', 'size-change', 'size-changed'])
    wm._shellwm.connect(name, (_, actor) => say('= ' + name, actor));
  return lines.length;
})()"""


# GNOME Shell leaves them out when it draws in software, as it does here.
ANIMATE = """
(() => {
  const settings = imports.gi.St.Settings.get();
  for (let n = 0; n < 9 && !settings.enable_animations; n++)
    settings.uninhibit_animations();
  return settings.enable_animations;
})()"""


def x_state(env):
    """What the X server knows of the window and of the frame GNOME drew."""
    def run(*command):
        return subprocess.run(command, env=env, capture_output=True,
                              text=True).stdout
    tree = run("xwininfo", "-root", "-tree").splitlines()
    for line in tree:
        print("         x    :", line)
    for line in tree:
        if '"Minecraft"' not in line and "mutter-x11-frames" not in line:
            continue
        window = line.split()[0]
        for prop in run("xprop", "-id", window).splitlines():
            if re.match(r"_XWAYLAND|_NET_WM_(STATE|SYNC|FRAME|OPAQUE)|"
                        r"_NET_FRAME|_MOTIF|WM_STATE|\s+window state", prop):
                print(f"         {window}:", prop[:200])


def near(a, b):
    return all(abs(x - y) <= 12 for x, y in zip(a, b))


def check(image, rect, scale):
    """What is wrong with the picture that should fill rect, or None.

    rect is in the X server's pixels, of which each is scale on the screen."""
    x, y, w, h = (int(n * scale) for n in rect)
    d = int(12 * scale)
    points = {"top left": (x + d, y + d), "top right": (x + w - 1 - d, y + d),
              "bottom left": (x + d, y + h - 1 - d),
              "bottom right": (x + w - 1 - d, y + h - 1 - d)}
    wrong = []
    for name, point in points.items():
        inside = 0 <= point[0] < image.width and 0 <= point[1] < image.height
        seen = image.getpixel(point) if inside else None
        if seen is None or not near(seen, CORNERS[name]):
            wrong.append(f"{name} is {seen}")
    middle = image.getpixel((x + w // 4, y + h // 4))
    if not near(middle, BODY):
        wrong.append(f"the picture is {middle}")
    return "; ".join(wrong) or None


class Game:
    def __init__(self, wine, program, env, start, log, rounds, busy=0):
        self.rounds = rounds
        self.log = open(log, "w")
        self.states, self.lines = [], []
        self.process = subprocess.Popen(
            [str(wine / "bin" / "wine"), str(program)],
            env=dict(env, GAMEWIN_START=start, GAMEWIN_BUSY=str(busy)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
            text=True, bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            self.log.write(f"{time.monotonic():.3f} {line}")
            self.log.flush()
            self.lines.append(line)
            if line.startswith("state "):
                self.states.append(line.split())

    def ask(self, command):
        seen = len(self.states)
        self.process.stdin.write(command + "\n")
        for _ in range(100):
            if len(self.states) > seen:
                break
            time.sleep(0.1)
        return self.states[-1] if len(self.states) > seen else None

    def drawing(self):
        for _ in range(300):
            if any(line.startswith("swapchain") for line in self.lines):
                return True
            time.sleep(0.1)
        return False

    def __enter__(self):
        if self.drawing():
            return self
        print("  FAILED it never drew")
        self.rounds.failures += 1
        return None

    def __exit__(self, *_):
        try:
            self.process.stdin.write("quit\n")
            self.process.wait(20)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
        self.log.close()


class Bench:
    def __init__(self, out, env):
        self.out, self.env = out, env
        self.failures, self.checks = 0, 0

    def look(self, game, label, fullscreen):
        """Compare the screen with what the window should show, 2 s after."""
        time.sleep(2.0)
        self.checks += 1
        state = game.ask("state")
        name = label.replace(" ", "-")
        path = self.out / f"{name}.png"
        image = screenshot(path)
        windows = [w for w in shell(WINDOWS) or []
                   if w["title"] == "Minecraft"]
        window = windows[0] if windows else {}
        wrong = None
        if state is None:
            wrong = "the window no longer answers"
        else:
            at = state.index("client")
            x, y = (int(n) for n in state[at + 1].split(","))
            w, h = (int(n) for n in state[at + 2].split("x"))
            screen = [int(n) for n in
                      state[state.index("screen") + 1].split("x")]
            if fullscreen and [x, y, w, h] != [0, 0, *screen]:
                wrong = f"client area {x},{y} {w}x{h}"
            elif fullscreen and not window.get("fullscreen"):
                wrong = "GNOME does not have it fullscreen"
            elif not fullscreen and window.get("fullscreen"):
                wrong = "GNOME still has it fullscreen"
            else:
                wrong = check(image, (x, y, w, h), image.width / screen[0])
        print(f"  {'FAILED' if wrong else 'ok':6} {label}"
              + (f": {wrong}" if wrong else ""), flush=True)
        if wrong:
            self.failures += 1
            print("         wine :", " ".join(state or []))
            print("         gnome:", json.dumps(window))
            for line in shell("global.benchTrace") or []:
                print("         shell:", line)
            x_state(self.env)
            time.sleep(3.0)
            screenshot(self.out / f"{name}-later.png")
        elif label != "start 1 fullscreen":
            # That one stays, for a failure to be compared with.
            path.unlink()


def bench(monitor, wine, program, out):
    """Every round on one monitor; the Bench, or None without a desktop."""
    size, _, scale = monitor.partition("@")
    out.mkdir(parents=True, exist_ok=True)
    log = open(out / "gnome-shell.log", "w")
    desktop = subprocess.Popen(
        ["gnome-shell", "--headless", "--unsafe-mode", "--virtual-monitor",
         size], stdout=log, stderr=log)
    try:
        for _ in range(120):
            if shell("1 + 1") == 2:
                break
            time.sleep(0.5)
        else:
            print("GNOME Shell did not start")
            return None
        if scale:
            subprocess.run(["gdctl", "set", "--logical-monitor", "--primary",
                            "--scale", scale, "--monitor", "Meta-0"],
                           check=True)
            time.sleep(2)
        shell("Main.messageTray.bannerBlocked = true;"
              "Main.welcomeDialog?.close(); 0")
        for _ in range(60):
            if shell("!Main.layoutManager._startingUp &&"
                     "!Main.overview.visible") is True:
                break
            shell("Main.overview.hide(); 0")
            time.sleep(0.5)
        print("animations:", shell(ANIMATE) if ANIMATIONS else "as they are")
        shell(TRACE)
        env = dict(os.environ, WINEPREFIX=str(PREFIX / wine.name),
                   WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d",
                   WINEDEBUG=os.environ.get("BENCH_WINEDEBUG", "-all"))
        for name in ("DISPLAY", "XAUTHORITY"):
            env[name] = str(shell(f"imports.gi.GLib.getenv('{name}')"))
        env.pop("WAYLAND_DISPLAY", None)
        print(f"{wine.name} on a {monitor} monitor", flush=True)
        if not Path(env["WINEPREFIX"]).is_dir():
            subprocess.run([str(wine / "bin" / "wine"), "wineboot", "-i"],
                           env=env, timeout=300, check=True,
                           stdout=subprocess.DEVNULL)
        rounds = Bench(out, env)
        for start, busy in (("windowed", 0), ("maximized", 0),
                            ("maximized", BUSY)) if ROUNDS else ():
            slow = " and busy" if busy else ""
            print(f"started {start}{slow}, then {ROUNDS} times fullscreen "
                  "and back")
            with Game(wine, program, env, start,
                      out / f"{start}{slow}.log".replace(" ", "-"), rounds,
                      busy) as game:
                if not game:
                    continue
                rounds.look(game, f"{start}{slow} 0 start", False)
                for n in range(1, ROUNDS + 1):
                    game.ask("fs")
                    rounds.look(game, f"{start}{slow} {n} fullscreen", True)
                    game.ask("win")
                    rounds.look(game, f"{start}{slow} {n} back", False)
        print(f"started in fullscreen, {STARTS} times, half of them busy")
        for n in range(1, STARTS + 1):
            busy = 0 if n % 2 else BUSY
            shell("global.benchTrace.length = 0")
            name = f"start {n}{' busy' if busy else ''}"
            with Game(wine, program, env, "fullscreen",
                      out / f"{name}.log".replace(" ", "-"), rounds,
                      busy) as game:
                if not game:
                    continue
                rounds.look(game, f"{name} fullscreen", True)
                if n == 1:
                    # What a failure is to be compared with.
                    for line in shell("global.benchTrace") or []:
                        print("         shell:", line)
                if n > 4:
                    continue
                game.ask("win")
                rounds.look(game, f"{name} back", False)
                game.ask("fs")
                rounds.look(game, f"{name} again", True)
        subprocess.run([str(wine / "bin" / "wineserver"), "-k"], env=env)
        return rounds
    finally:
        desktop.terminate()
        try:
            desktop.wait(10)
        except subprocess.TimeoutExpired:
            desktop.kill()


def main():
    wine, program, out = (Path(a).resolve() for a in sys.argv[1:4])
    failures, summary = 0, []
    for monitor in MONITORS:
        rounds = bench(monitor, wine, program, out / monitor)
        if rounds is None:
            return 250
        failures += rounds.failures
        summary.append(f"{wine.name} on {monitor}: {rounds.failures} of "
                       f"{rounds.checks} checks failed")
    print("\n".join(summary))
    return min(failures, 249)


if __name__ == "__main__":
    sys.exit(main())
