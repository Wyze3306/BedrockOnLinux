#!/usr/bin/env python3
"""syscalls.py WINE EXE — does a program that skips ntdll.dll reach Wine?

Runs syscalls.c with WINEGDK_DIRECT_SYSCALLS=1, as the launcher starts a title
that needs it, and once without: the engine leaves every other title alone, and
its calls still go to Linux. Then the program crashes, with and without the
setting, under the debugger the launcher names: a player's report depends on
the dump it leaves (#537).

Exit status: 0 when all of that went well.
"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from bol import crashdump  # noqa: E402

AEDEBUG = "HKLM\\" + crashdump.AEDEBUG_KEY
# Linux keeps the low byte of it. 84 would be that of
# STATUS_DEBUGGER_INACTIVE: the debugger went before it was done. It ends the
# program itself, now and then with 0 (12 of 160 crashes with native34, 9 with
# native35, and a good dump each time).
ILLEGAL_INSTRUCTION = 0xC000001D
UD2 = b"\x0f\x0b"
# No result at all, above the bits the program has for its steps.
NONE = 1 << 24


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
            return NONE
        print(done.stdout + done.stderr[-3000:], flush=True)
        lines = [line for line in done.stdout.splitlines()
                 if line.startswith("result ")]
        if not lines:
            return NONE
        result = int(lines[0].split()[1])
        # Wine makes 1 of a status whose low byte says nothing went wrong.
        expected = result & 0xFF or int(result != 0)
        if done.returncode != expected:
            print(f"  exit status {done.returncode} for {expected}")
            return result | NONE
        return result

    def crash(title, setting):
        dump = crashdump.dump_path(work / "pfx")
        dump.unlink(missing_ok=True)
        dump.parent.mkdir(parents=True, exist_ok=True)
        try:
            done = subprocess.run(
                [binary, str(program), "crash"], env={**env, **setting},
                capture_output=True, text=True, errors="replace", timeout=120)
        except subprocess.TimeoutExpired:
            print(f"{title}: no end")
            return False
        found = crashdump.read(dump) if dump.exists() else None
        what = "no dump"
        ok = False
        if found:
            start, code = found.code_bytes
            code = code[found.address - start:][:2] if code else b""
            what = f"{found.code:#x} at {found.address:#x} on {code.hex(' ')}"
            ok = (found.code == ILLEGAL_INSTRUCTION and code == UD2
                  and done.returncode in (ILLEGAL_INSTRUCTION & 0xFF, 0))
        print(f"{title}: exit status {done.returncode}, {what}: "
              f"{'ok' if ok else 'FAILED'}", flush=True)
        if not ok:
            print(done.stdout + done.stderr[-3000:], flush=True)
        return ok

    asked = run("asked for", {"WINEGDK_DIRECT_SYSCALLS": "1"})
    default = run("not asked for", {}, "first")
    failed = [name for name, bad in {
        f"direct calls ({asked})": asked,
        "the calls left to Linux": not default & 1,
        f"ntdll's own calls ({default & ~1})": default & ~1}.items() if bad]

    for name, value in (
            ("Debugger", crashdump.DEBUGGER), ("Auto", "1")):
        subprocess.run([binary, "reg", "add", AEDEBUG, "/v", name, "/t",
                        "REG_SZ", "/d", value, "/f"], env=env, timeout=60,
                       check=True, stdout=subprocess.DEVNULL)
    if not crash("a crash, not asked for", {}):
        failed.append("a crash")
    # Without the patch, the calls before the crash would go to Linux.
    if not asked & 1 and not crash("a crash after direct calls",
                                   {"WINEGDK_DIRECT_SYSCALLS": "1"}):
        failed.append("a crash after direct calls")
    subprocess.run([server, "-k"], env=env)
    print(f"{wine.name}: {'failed: ' + ', '.join(failed) if failed else 'ok'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
