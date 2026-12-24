#!/usr/bin/env python3
"""syscalls.py WINE EXE — does a program that skips ntdll.dll reach Wine?

Runs syscalls.c with WINEGDK_DIRECT_SYSCALLS=1, as the launcher starts a title
that needs it, and once without: the engine leaves every other title alone.
Exit status: 0 when the first run passes every step and the second one shows
the calls still go to Linux by default.
"""
import os
import subprocess
import sys
from pathlib import Path


def main():
    wine, program = Path(sys.argv[1]), Path(sys.argv[2]).resolve()
    work = Path.cwd() / f"syscalls-{wine.name}"
    work.mkdir()
    env = dict(os.environ, WINEPREFIX=str(work / "pfx"),
               WINEDEBUG=os.environ.get("BENCH_WINEDEBUG", "-all"),
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d")
    env.pop("DISPLAY", None)
    env.pop("WINEGDK_DIRECT_SYSCALLS", None)
    binary, server = (str(wine / "bin" / name) for name in ("wine", "wineserver"))
    subprocess.run([binary, "wineboot", "-i"], env=env, timeout=300,
                   check=True, stdout=subprocess.DEVNULL)
    subprocess.run([server, "-w"], env=env, timeout=60)

    def run(title, setting, *arguments):
        print(title, flush=True)
        try:
            done = subprocess.run(
                [binary, str(program), *arguments], env={**env, **setting},
                capture_output=True, text=True, errors="replace", timeout=240)
        except subprocess.TimeoutExpired as late:
            print((late.stdout or b"").decode(errors="replace"), "  no end")
            return 64
        print(done.stdout + done.stderr[-3000:], flush=True)
        lines = [line for line in done.stdout.splitlines()
                 if line.startswith("result ")]
        return int(lines[0].split()[1]) if lines else 64

    asked = run("asked for", {"WINEGDK_DIRECT_SYSCALLS": "1"})
    default = run("not asked for", {}, "first")
    subprocess.run([server, "-k"], env=env)
    status = asked | (0 if default else 128)
    print(f"{wine.name}: {'ok' if not status else f'failed ({status})'}")
    return status


if __name__ == "__main__":
    sys.exit(main())
