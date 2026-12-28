#!/usr/bin/env python3
"""keys.py WINE EXE — does the game see Ctrl pressed when the desktop wants it?

Runs keys.exe on an X server of its own under Muffin, Cinnamon's window
manager, with "Show position of pointer when the Control key is pressed" on.
Cinnamon then has Muffin take Left Ctrl, and the window is handed only the key
that follows it (#504). Keys are pressed with XTEST, and what keys.exe was told
is read the way a game does that keeps its own list of the keys that are down.
Last, the window that confined the pointer has to confine it still once Left
Ctrl is up: the window manager is given the pointer only while it has the key.
Run it under dbus-run-session. Exit status: the number of failed checks.
"""
import ctypes
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

DISPLAY = ":77"
# A key of Windows, and whether it is the extended one of the two.
LEFT, RIGHT, SHIFT = (0x11, 0), (0x11, 1), (0x10, 0)
C, W = (0x43, 0), (0x57, 0)
# Pressed between two cases, to tell them apart in the log.
MARK = (0x31, 0)
# What is pressed, the letter among it, and the modifiers it has to come with.
# From TAKEN on, Muffin takes Right Ctrl as well.
CASES = [
    ("Right Ctrl + C", "+Control_R +c -c -Control_R", C, {RIGHT}),
    ("Left Ctrl + C", "+Control_L +c -c -Control_L", C, {LEFT}),
    ("Left Ctrl + C, twice", "+Control_L +c -c +c -c -Control_L", C, {LEFT}),
    ("Left Ctrl + Shift + C", "+Control_L +Shift_L +c -c -Shift_L -Control_L",
     C, {LEFT, SHIFT}),
    ("Left Ctrl while W is held", "+w . . +Control_L . . . -Control_L -w",
     W, {LEFT}),
    ("Left Ctrl alone", "+Control_L -Control_L", None, {LEFT}),
    ("C alone", "+c -c", C, set()),
    ("Right Ctrl + C, taken too", "+Control_R +c -c -Control_R", C, {RIGHT}),
    ("Right Ctrl alone, taken too", "+Control_R -Control_R", None, {RIGHT}),
]
TAKEN = 7
EVENT = re.compile(r"(msg|raw) (down|up) (\w\w) ext (\d)(?: repeat (\d+) ctrl (\d))?")


class Keyboard:
    """A keyboard on the X server; xdotool adds Left Ctrl to Right Ctrl."""

    def __init__(self):
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.xtst = ctypes.CDLL("libXtst.so.6")
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XStringToKeysym.restype = ctypes.c_ulong
        self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        self.x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.xtst.XTestFakeKeyEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.display = self.x11.XOpenDisplay(DISPLAY.encode())

    def press(self, steps):
        """+key presses, -key releases, and a dot only waits."""
        for step in steps.split():
            if step != ".":
                symbol = self.x11.XStringToKeysym(step[1:].encode())
                self.xtst.XTestFakeKeyEvent(
                    self.display,
                    self.x11.XKeysymToKeycode(self.display, symbol),
                    step[0] == "+", 0)
                self.x11.XSync(self.display, False)
            time.sleep(0.12)


def cases(log):
    """The events of each case, without the marks around them."""
    found = [[]]
    for line in log.splitlines():
        match = EVENT.match(line)
        if not match:
            continue
        kind, way, key, extended, repeat, ctrl = match.groups()
        event = (kind, way, (int(key, 16), int(extended)),
                 repeat not in (None, "0"), ctrl == "1")
        if event[2] != MARK:
            found[-1].append(event)
        elif event[:2] == ("msg", "up"):
            found.append([])
    return found[1:]


def judge(events, letter, wanted):
    """What a game that follows the presses and releases got wrong."""
    wrong = []
    for kind in ("msg", "raw"):
        down, letters, together = set(), 0, False
        for event_kind, way, key, repeat, ctrl in events:
            if event_kind != kind:
                continue
            if way == "up":
                if key not in down:
                    wrong.append(f"{kind}: {key} released, never pressed")
                down.discard(key)
                continue
            down.add(key)
            modifiers = down & {LEFT, RIGHT, SHIFT}
            together |= modifiers == wanted and (letter in down or not letter)
            if key != C:
                continue
            letters += 1
            if modifiers != wanted:
                wrong.append(f"{kind}: C came with {sorted(modifiers)}")
            if kind == "msg" and ctrl != bool(wanted & {LEFT, RIGHT}):
                wrong.append(f"msg: C came, GetKeyState says Ctrl {ctrl}")
            if repeat:
                wrong.append("msg: a new press of C is called a repeat")
        if letter == C and not letters:
            wrong.append(f"{kind}: C never came")
        elif letter != C and not together:
            wrong.append(f"{kind}: Ctrl never came")
        if down:
            wrong.append(f"{kind}: {sorted(down)} left down")
    return wrong


def pointer_kept(keyboard, env):
    """Whether the pointer is confined again once Left Ctrl was held."""
    def at():
        found = subprocess.run(["xdotool", "getmouselocation", "--shell"],
                               env=env, capture_output=True, text=True).stdout
        return int(re.search(r"X=(\d+)", found).group(1))

    def push(steps):
        keyboard.press(steps)
        subprocess.run(["xdotool", "mousemove_relative", "--", "1000", "0"],
                       env=env, check=True)
        time.sleep(0.3)
        return at()

    subprocess.run(["xdotool", "mousemove", "400", "300"], env=env, check=True)
    edge = push("+2 -2 . .")
    held = push("+Control_L . .")
    keyboard.press("-Control_L . .")
    after = push(".")
    print(f"pointer pushed right: {edge}, {held} with Left Ctrl held, "
          f"{after} once it is up")
    return edge == after and edge < 1000


def main():
    wine, program = Path(sys.argv[1]), Path(sys.argv[2]).resolve()
    work = Path.cwd() / f"keys-{wine.name}"
    work.mkdir()
    env = dict(os.environ, DISPLAY=DISPLAY, WINEPREFIX=str(work / "pfx"),
               WINEDEBUG=os.environ.get("BENCH_WINEDEBUG", "-all"),
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d",
               GSETTINGS_BACKEND="keyfile", XDG_CONFIG_HOME=str(work / "config"),
               LIBGL_ALWAYS_SOFTWARE="1", XDG_SESSION_TYPE="x11")
    env.pop("WAYLAND_DISPLAY", None)
    server = str(wine / "bin/wineserver")
    log = work / "keys.log"
    running = []
    failed = 0
    try:
        running.append(subprocess.Popen(
            ["Xvfb", DISPLAY, "-screen", "0", "1280x800x24", "+extension", "GLX"],
            stderr=subprocess.DEVNULL))
        time.sleep(2)
        subprocess.run(["gsettings", "set",
                        "org.cinnamon.desktop.peripherals.mouse",
                        "locate-pointer", "true"], env=env, check=True)
        running.append(subprocess.Popen(
            ["muffin", "--x11"], env=env, stdout=subprocess.DEVNULL,
            stderr=(work / "muffin.log").open("w")))
        subprocess.run([str(wine / "bin/wine"), "wineboot", "-i"], env=env,
                       check=True, timeout=300, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        running.append(subprocess.Popen(
            [str(wine / "bin/wine"), str(program)], env=env,
            stdout=log.open("w"), stderr=(work / "wine.log").open("w")))
        for _ in range(60):
            time.sleep(0.5)
            if "focus" in log.read_text():
                break
        time.sleep(2)
        name = subprocess.run(["xdotool", "getactivewindow", "getwindowname"],
                              env=env, capture_output=True, text=True)
        print("active window:", name.stdout.strip() or name.stderr.strip())
        if running[1].poll() is not None or name.stdout.strip() != "Keys":
            print((work / "muffin.log").read_text()[-3000:])
            return 64
        keyboard = Keyboard()
        keyboard.press("+1 -1")
        for number, (_name, steps, _letter, _wanted) in enumerate(CASES):
            if number == TAKEN:
                running[1].send_signal(signal.SIGUSR1)
                time.sleep(1)
            keyboard.press(f"{steps} . +1 -1")
        time.sleep(1)
        found = cases(log.read_text())
        kept = pointer_kept(keyboard, env)
        failed += not kept
        print("ok    " if kept else "FAILED",
              "the pointer is confined again after Left Ctrl")
        for (name, _steps, letter, wanted), events in zip(
                CASES, found + [[]] * len(CASES)):
            wrong = judge(events, letter, wanted)
            failed += bool(wrong)
            print(f"{'FAILED' if wrong else 'ok    '} {name}"
                  + "".join(f"\n         {what}" for what in wrong))
            if wrong or os.environ.get("BENCH_VERBOSE"):
                for event in events[:24]:
                    print("        ", *event)
    finally:
        subprocess.run([server, "-k"], env=env)
        for process in reversed(running):
            process.terminate()
        for process in running:
            process.wait(timeout=20)
    located = (work / "muffin.log").read_text().count("pointer located")
    print(f"Muffin located the pointer {located} times")
    if not located:
        print("Muffin did not take the key: nothing was tried")
        return 64
    print(f"{wine.name}: {failed} of {len(CASES) + 1} failed")
    return failed


if __name__ == "__main__":
    sys.exit(main())
