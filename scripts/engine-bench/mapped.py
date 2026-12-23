#!/usr/bin/env python3
"""mapped.py WINE EXE — can a title start its own encrypted executables?

Lays out a title the way the launcher hands one to the engine: its executables
scrambled on disk, the plaintext of each in /dev/shm, and WINE_DLL_FILE_MAP
naming both (bol/xodus.py). Exit status: mapped.c's result, or 64 and up for
what it cannot see itself.
"""
import os
import subprocess
import sys
from pathlib import Path


def main():
    wine, program = Path(sys.argv[1]), Path(sys.argv[2]).read_bytes()
    work = Path.cwd() / f"mapped-{wine.name}"
    title = work / "Title With Space" / "Binaries"
    title.mkdir(parents=True)
    entries = []
    for name in ("parent.exe", "helper.exe"):
        (title / name).write_bytes(bytes(b ^ 0x5A for b in program))
        staged = Path("/dev/shm") / f"bol-{os.getpid()}-{name}"
        staged.write_bytes(program)
        staged.chmod(0o600)
        target = title / name
        entries.append((staged, "\\??\\Z:" + str(target).replace("/", "\\")))
    env = dict(os.environ, WINEPREFIX=str(work / "pfx"), WINEDEBUG="-all",
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d")
    env.pop("DISPLAY", None)
    binary = str(wine / "bin" / "wine")
    subprocess.run([binary, "wineboot", "-i"], env=env, timeout=300,
                   check=True, stdout=subprocess.DEVNULL)
    env["WINE_DLL_FILE_MAP"] = "|".join(f"{s}:{n}" for s, n in entries)
    done = subprocess.run([binary, str(title / "parent.exe")], env=env,
                          capture_output=True, text=True, timeout=300)
    print(done.stdout + done.stderr[-2000:])
    status = 0
    result = [line for line in done.stdout.splitlines()
              if line.startswith("result ")]
    status = int(result[0].split()[1]) if result else 64
    left = [str(s) for s, _ in entries if s.exists()]
    if left:
        print("still staged:", left)
        status |= 128
        for path in left:
            os.unlink(path)
    subprocess.run([str(wine / "bin" / "wineserver"), "-k"], env=env)
    print(f"{wine.name}: {'ok' if not status else f'failed ({status})'}")
    return status


if __name__ == "__main__":
    sys.exit(main())
