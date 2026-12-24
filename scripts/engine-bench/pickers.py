#!/usr/bin/env python3
"""pickers.py WINE EXE — does the file dialog of Minecraft 1.21.120 open?

Registers the classes in a fresh prefix the way the launcher does (bol/auth.py)
and runs pickers.c in it, on Wine's null display driver: nothing is drawn, and
the dialogs are real. Exit status: pickers.c's result, or 64.
"""
import os
import subprocess
import sys
from pathlib import Path

CLASSES = {
    "Windows.Storage.Pickers.FileOpenPicker": "windows.storage.dll",
    "Windows.Storage.StorageFile": "windows.storage.applicationdata.dll",
}


def main():
    wine, program = Path(sys.argv[1]), Path(sys.argv[2]).resolve()
    work = Path.cwd() / f"pickers-{wine.name}"
    folder = work / "Some Skins"
    folder.mkdir(parents=True)
    for name in ("one.png", "two.png"):
        (folder / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    env = dict(os.environ, WINEPREFIX=str(work / "pfx"),
               WINEDEBUG=os.environ.get("BENCH_WINEDEBUG", "-all"),
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d")
    env.pop("DISPLAY", None)
    binary, server = (str(wine / "bin" / name) for name in ("wine", "wineserver"))
    quiet = {"env": env, "check": True, "timeout": 300,
             "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    subprocess.run([binary, "wineboot", "-i"], **quiet)
    subprocess.run([binary, "reg", "add", r"HKCU\Software\Wine\Drivers",
                    "/v", "Graphics", "/d", "null", "/f"], **quiet)
    for name, library in CLASSES.items():
        key = ("HKLM\\Software\\Microsoft\\WindowsRuntime\\ActivatableClassId\\"
               + name)
        subprocess.run([binary, "reg", "add", key, "/v", "DllPath", "/d",
                        "C:\\windows\\system32\\" + library, "/f"], **quiet)
    # The desktop wineboot started has no driver yet: the next one reads it.
    subprocess.run([server, "-k"], env=env)
    subprocess.run([server, "-w"], env=env, timeout=60)
    status = 64
    try:
        done = subprocess.run(
            [binary, str(program), "Z:" + str(folder).replace("/", "\\")],
            env=env, capture_output=True, text=True, errors="replace",
            timeout=240)
        print(done.stdout + done.stderr[-3000:], flush=True)
        for line in done.stdout.splitlines():
            if line.startswith("result "):
                status = int(line.split()[1])
    except subprocess.TimeoutExpired as late:
        print((late.stdout or b"").decode(errors="replace"), "  no end")
    subprocess.run([server, "-k"], env=env)
    print(f"{wine.name}: {'ok' if not status else f'failed ({status})'}")
    return status


if __name__ == "__main__":
    sys.exit(main())
