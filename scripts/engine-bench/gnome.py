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
import subprocess
import sys
import threading
import time
from pathlib import Path

from PIL import Image

WIDTH, HEIGHT = (int(n) for n in
                 os.environ.get("BENCH_MONITOR", "1600x900").split("x"))
ROUNDS = int(os.environ.get("BENCH_ROUNDS", "6"))
STARTS = int(os.environ.get("BENCH_STARTS", "5"))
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
JSON.stringify(global.get_window_actors().map(a => {
  const w = a.meta_window, r = w.get_frame_rect(), b = w.get_buffer_rect();
  return {title: w.title, fullscreen: w.fullscreen,
          maximized: w.is_maximized ? w.is_maximized() : w.maximized_vertically,
          frame: [r.x, r.y, r.width, r.height],
          buffer: [b.x, b.y, b.width, b.height],
          minimized: w.minimized, focus: w.has_focus()};
}))"""


def near(a, b):
    return all(abs(x - y) <= 12 for x, y in zip(a, b))


def check(image, rect):
    """What is wrong with the picture that should fill rect, or None."""
    x, y, w, h = rect
    points = {"top left": (x + 12, y + 12), "top right": (x + w - 13, y + 12),
              "bottom left": (x + 12, y + h - 13),
              "bottom right": (x + w - 13, y + h - 13)}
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
    def __init__(self, wine, program, env, start, log):
        self.log = open(log, "w")
        self.states, self.lines = [], []
        self.process = subprocess.Popen(
            [str(wine / "bin" / "wine"), str(program)],
            env=dict(env, GAMEWIN_START=start), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self.log, text=True, bufsize=1)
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

    def quit(self):
        try:
            self.process.stdin.write("quit\n")
            self.process.wait(20)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
        self.log.close()


class Bench:
    def __init__(self, out):
        self.out, self.failures, self.checks = out, 0, 0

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
            if fullscreen and (x, y, w, h) != (0, 0, WIDTH, HEIGHT):
                wrong = f"client area {x},{y} {w}x{h}"
            elif fullscreen and not window.get("fullscreen"):
                wrong = "GNOME does not have it fullscreen"
            elif not fullscreen and window.get("fullscreen"):
                wrong = "GNOME still has it fullscreen"
            else:
                wrong = check(image, (x, y, w, h))
        print(f"  {'FAILED' if wrong else 'ok':6} {label}"
              + (f": {wrong}" if wrong else ""), flush=True)
        if wrong:
            self.failures += 1
            print("         wine :", " ".join(state or []))
            print("         gnome:", json.dumps(window), flush=True)
        else:
            path.unlink()


def main():
    wine, program, out = (Path(a).resolve() for a in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    log = open(out / "gnome-shell.log", "w")
    desktop = subprocess.Popen(
        ["gnome-shell", "--headless", "--unsafe-mode", "--virtual-monitor",
         f"{WIDTH}x{HEIGHT}"], stdout=log, stderr=log)
    try:
        for _ in range(120):
            if shell("1 + 1") == 2:
                break
            time.sleep(0.5)
        else:
            print("GNOME Shell did not start")
            return 250
        shell("Main.overview.hide(); Main.welcomeDialog?.close(); 0")
        env = dict(os.environ, WINEPREFIX=str(out.parent / f"pfx-{wine.name}"),
                   WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d",
                   WINEDEBUG=os.environ.get("BENCH_WINEDEBUG", "-all"))
        for name in ("DISPLAY", "XAUTHORITY"):
            env[name] = str(shell(f"imports.gi.GLib.getenv('{name}')"))
        env.pop("WAYLAND_DISPLAY", None)
        print(f"{wine.name} on", call("org.gnome.Shell", "/org/gnome/Shell",
              "org.freedesktop.DBus.Properties.Get", "org.gnome.Shell",
              "ShellVersion"), env["DISPLAY"], env["XAUTHORITY"], flush=True)
        subprocess.run([str(wine / "bin" / "wine"), "wineboot", "-i"], env=env,
                       timeout=300, check=True, stdout=subprocess.DEVNULL)
        bench = Bench(out)
        for start in ("windowed", "maximized"):
            print(f"started {start}, then {ROUNDS} times fullscreen and back")
            game = Game(wine, program, env, start, out / f"{start}.log")
            if not game.drawing():
                print("  FAILED it never drew")
                bench.failures += 1
                game.quit()
                continue
            bench.look(game, f"{start} 0 start", False)
            for n in range(1, ROUNDS + 1):
                game.ask("fs")
                bench.look(game, f"{start} {n} fullscreen", True)
                game.ask("win")
                bench.look(game, f"{start} {n} back", False)
            game.quit()
        print(f"started in fullscreen, {STARTS} times")
        for n in range(1, STARTS + 1):
            game = Game(wine, program, env, "fullscreen",
                        out / f"fullscreen-{n}.log")
            if not game.drawing():
                print("  FAILED it never drew")
                bench.failures += 1
                game.quit()
                continue
            bench.look(game, f"start {n} fullscreen", True)
            game.ask("win")
            bench.look(game, f"start {n} back", False)
            game.ask("fs")
            bench.look(game, f"start {n} again", True)
            game.quit()
        subprocess.run([str(wine / "bin" / "wineserver"), "-k"], env=env)
        print(f"{wine.name}: {bench.failures} of {bench.checks} checks failed")
        return min(bench.failures, 249)
    finally:
        desktop.terminate()
        try:
            desktop.wait(10)
        except subprocess.TimeoutExpired:
            desktop.kill()


if __name__ == "__main__":
    sys.exit(main())
