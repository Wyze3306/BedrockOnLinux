#!/usr/bin/env python3
"""edges.py WINE EXE — anti-aliased block edges under the Legacy renderer.

Runs edges.c with Wine's own Direct3D 11, which draws through OpenGL: what the
launcher's Legacy compatibility renderer turns on. Once with the OpenGL Mesa
offers and once with 3.3, for the two versions of GLSL Wine writes. Needs an X
server with GLX.
Exit status: 0 when no edge shows the tile next to its own.
"""
import os
import subprocess
import sys
from pathlib import Path


def main():
    wine, program = Path(sys.argv[1]), Path(sys.argv[2]).resolve()
    work = Path.cwd() / f"edges-{wine.name}"
    work.mkdir()
    env = dict(os.environ, WINEPREFIX=str(work / "pfx"),
               WINEDEBUG=os.environ.get("BENCH_WINEDEBUG", "-all"),
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d;"
                                "d3d11,dxgi,wined3d,d3dcompiler_47=b")
    binary, server = (str(wine / "bin" / name) for name in ("wine", "wineserver"))
    subprocess.run([binary, "wineboot", "-i"], env=env, timeout=300,
                   check=True, stdout=subprocess.DEVNULL)
    status = 0
    try:
        for version, glsl in (("", ""), ("3.3", "330")):
            done = subprocess.run(
                [binary, str(program)], timeout=240, capture_output=True,
                text=True, errors="replace",
                env={**env, "MESA_GL_VERSION_OVERRIDE": version,
                     "MESA_GLSL_VERSION_OVERRIDE": glsl} if version else env)
            print(f"OpenGL {version or 'as it comes'}: exit "
                  f"{done.returncode}\n{done.stdout}{done.stderr[-3000:]}",
                  flush=True)
            status |= done.returncode
    finally:
        subprocess.run([server, "-k"], env=env)
    print(f"{wine.name}: {'ok' if not status else f'failed ({status})'}")
    return status


if __name__ == "__main__":
    sys.exit(main())
