#!/usr/bin/env python3
"""services.py WINE EXE CERTS — the services Minecraft Dungeons II asks for.

Runs services.c in a fresh prefix that has an account signed in the way the
launcher signs one in (bol/xbl.py), except that the account is made up: with
WINEGDK_TITLE_SERVICES=1 as for that game, then without it as for Minecraft,
which must get the answers it has always got.

Its tokens come from Xbox Live, which this plays: run.sh has the name of the
real one lead here and Wine trust the certificate in CERTS. The last part is
WinHTTP, against a server that answers with what it was sent. Exit status: 0
when all is right.
"""
import base64
import json
import os
import ssl
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

XUID = "2533274790000001"
# The P-256 key of RFC 6979, A.2.5: an example, and nobody's device.
KEY = {
    "x": "60fed4ba255a9d31c961eb74c6356d68c049b8923b61fa6ce669622e60f29fb6",
    "y": "7903fe1008b8bc99a41ae9e95628bc64f2f1b20c2d7e9f5177a3c294d4462299",
    "d": "c9afa9d845ba75166b5c215767b1d6934e50c3db36e89b127b8a622b120f6721",
}
PLAYFAB = "https://12345.playfabapi.com/Client/LoginWithXbox?secret=1"
SERVICES = "https://vex.minecraftservices.com/login/playfab"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 20

    def log_message(self, *args):
        pass

    def body(self):
        """What was sent, and how its length was told."""
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            data = b""
            while size := int(self.rfile.readline().strip() or b"0", 16):
                data += self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
            return data.decode(), " chunked"
        length = self.headers.get("Content-Length")
        if length is None:
            return "", ""
        return self.rfile.read(int(length)).decode(), f" length={length}"

    def answer(self, status, text, **headers):
        data = text.encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)


class Echo(Handler):
    def handle_request_(self):
        body, length = self.body()
        if self.path == "/found":
            self.answer(302, "", Location="/echo")
        elif self.path == "/temporary":
            self.answer(307, "", Location="/echo")
        elif self.path == "/encoding":
            self.answer(200, self.headers.get("Accept-Encoding", "none"))
        else:
            self.answer(200, f"{self.command} {self.path}{length} [{body}]")

    do_GET = do_POST = handle_request_


class Xbox(Handler):
    """xsts.auth.xboxlive.com, as far as the runtime goes with it."""
    asked = []
    refuses_devices = False

    def do_POST(self):
        request = json.loads(self.body()[0])
        properties = request["Properties"]
        Xbox.asked.append((request["RelyingParty"], sorted(properties),
                           bool(self.headers.get("Signature"))))
        if "DeviceToken" in properties and Xbox.refuses_devices:
            self.answer(403, '{"XErr":2148916233}')
            return
        whose = "device" if "DeviceToken" in properties else "user"
        self.answer(200, json.dumps({
            "Token": f"for-the-{whose}",
            "DisplayClaims": {"xui": [{"uhs": "777"}]}}))


def serve(handler, port=0, certs=None):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    if certs:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certs / "cert.pem", certs / "key.pem")
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


def account(path):
    """The file bol/xbl.py prepares for the runtime."""
    private = (b"ECS2" + (32).to_bytes(4, "little")
               + b"".join(bytes.fromhex(KEY[part]) for part in "xyd"))
    path.write_text(json.dumps({
        "device_id": "{00000000-0000-0000-0000-000000000537}",
        "device_token": "a-device", "title_token": "a-title",
        "ecc_private_blob_b64": base64.b64encode(private).decode(),
        "user_token": "a-user", "xbl_token": "a-token",
        "xbl_xuid": XUID, "xbl_uhs": "555", "xbl_gamertag": "Bench",
        "xbl_age_group": "Adult"}))


def main():
    wine, program = Path(sys.argv[1]), Path(sys.argv[2]).resolve()
    work = Path.cwd() / f"services-{wine.name}"
    work.mkdir()
    account(work / "account.json")
    env = dict(os.environ, WINEPREFIX=str(work / "pfx"),
               WINEDEBUG=os.environ.get("BENCH_WINEDEBUG", "-all"),
               WINEGDK_PREAUTH_DEVICE="Z:" + str(work / "account.json").replace("/", "\\"),
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d;"
                                + os.environ.get("BENCH_OVERRIDES", ""))
    env.pop("DISPLAY", None)
    binary, server = (str(wine / "bin" / name) for name in ("wine", "wineserver"))
    quiet = {"env": env, "check": True, "timeout": 300,
             "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    subprocess.run([binary, "wineboot", "-i"], **quiet)
    subprocess.run([binary, "reg", "add", r"HKCU\Software\Wine\Drivers",
                    "/v", "Graphics", "/d", "null", "/f"], **quiet)
    subprocess.run([binary, "reg", "add", r"HKLM\Software\Wine\WineGDK",
                    "/v", "RefreshToken", "/d", "xodus-xbl", "/f"], **quiet)
    failed = 0

    def run(name, *arguments, **settings):
        nonlocal failed
        print(f"-- {name}", flush=True)
        try:
            done = subprocess.run([binary, str(program), *arguments],
                                  env=dict(env, **settings), text=True,
                                  capture_output=True, errors="replace",
                                  timeout=240)
        except subprocess.TimeoutExpired as late:
            print((late.stdout or b"").decode(errors="replace"), "  no end")
            failed += 1
            return ""
        print(done.stdout + done.stderr[-6000:], flush=True)
        if "result 0" not in done.stdout.splitlines():
            failed += 1
        return done.stdout

    def token(name, url, expected, asked, refuses=False, **settings):
        nonlocal failed
        Xbox.asked, Xbox.refuses_devices = [], refuses
        out = run(name, "token", url, **settings)
        right = (f"token XBL3.0 x=777;for-the-{expected}" in out.splitlines()
                 and Xbox.asked == asked)
        print("ok   " if right else "WRONG", "what Xbox Live was asked:", Xbox.asked,
              flush=True)
        failed += not right

    title = {"WINEGDK_TITLE_SERVICES": "1"}
    audiences = {"WINEGDK_PLAYFAB_RP": "http://playfab.xboxlive.com/",
                 "WINEGDK_MINECRAFT_SERVICES_RP": "rp://api.minecraftservices.com/"}
    user = ["SandboxId", "UserTokens"]
    device = ["DeviceToken", "ProofKey", "SandboxId", "TitleToken", "UserTokens"]
    try:
        run("Minecraft Dungeons II", "runtime", "new", **title)
        run("Minecraft Dungeons II, the next time", "runtime", "again", **title)
        run("any other title", "runtime", "new")
        serve(Xbox, 443, Path(sys.argv[3]))
        minecraft = "https://b980a380.minecraft.playfabapi.com/"
        token("any other title's token", PLAYFAB, "user", [(minecraft, user, False)])
        token("Minecraft Dungeons II's token", PLAYFAB, "device",
              [(audiences["WINEGDK_PLAYFAB_RP"], device, True)], **title, **audiences)
        token("its token for Minecraft's services", SERVICES, "device",
              [(audiences["WINEGDK_MINECRAFT_SERVICES_RP"], device, True)],
              **title, **audiences)
        token("its token when Xbox Live wants no device", PLAYFAB, "user",
              [(audiences["WINEGDK_PLAYFAB_RP"], device, True),
               (audiences["WINEGDK_PLAYFAB_RP"], user, False)],
              refuses=True, **title, **audiences)
        run("web requests", "http", str(serve(Echo)))
    finally:
        subprocess.run([server, "-k"], env=env)
    print(f"{wine.name}: {'ok' if not failed else f'{failed} parts failed'}")
    return min(failed, 63)


if __name__ == "__main__":
    sys.exit(main())
