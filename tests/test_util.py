"""Tests for bol.util's screen-geometry helper."""
# SPDX-License-Identifier: MIT

import contextlib
import http.server
import io
import json
import ssl
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

from bol import util
from bol.log import BolError, is_fixable


class HttpJsonNoCredentialTests(unittest.TestCase):
    """http_json fetches public endpoints (GitHub releases, Minecraft feedback)
    from more than one host, so it must never attach a credential, even when
    GITHUB_TOKEN is present in the environment."""

    def _captured_headers(self, url):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured.update({k.lower(): v for k, v in req.header_items()})
            return io.BytesIO(json.dumps({"ok": True}).encode())

        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "SENTINEL_SECRET"}), \
                mock.patch("urllib.request.urlopen", fake_urlopen):
            util.http_json(url)
        return captured

    def test_no_authorization_for_github(self):
        headers = self._captured_headers("https://api.github.com/repos/x/y/releases")
        self.assertNotIn("authorization", headers)

    def test_no_authorization_for_non_github(self):
        headers = self._captured_headers(
            "https://feedback.minecraft.net/api/v2/help_center/en-us/sections/1/articles.json")
        self.assertNotIn("authorization", headers)


class ScreenWHTests(unittest.TestCase):
    def test_delegates_to_x11_primary_output_size(self):
        with mock.patch("bol.x11.primary_output_size",
                         return_value=("1920", "1080")) as mocked:
            self.assertEqual(util._screen_wh(), ("1920", "1080"))
        mocked.assert_called_once_with(None)

    def test_passes_runner_through(self):
        runner = object()
        with mock.patch("bol.x11.primary_output_size",
                         return_value=None) as mocked:
            self.assertIsNone(util._screen_wh(runner=runner))
        mocked.assert_called_once_with(runner)


class SteamAppIdTests(unittest.TestCase):
    """The identity Steam hands a launch, as gamescope and the overlay
    key it."""

    def test_a_numeric_application_id_is_returned(self):
        self.assertEqual(
            util.steam_app_id({"SteamAppId": "2716672805"}), "2716672805")

    def test_surrounding_whitespace_is_ignored(self):
        self.assertEqual(util.steam_app_id({"SteamAppId": " 480 "}), "480")

    def test_no_steam_launch_has_no_application_id(self):
        for environ in ({}, {"SteamAppId": ""}, {"SteamAppId": "   "}):
            with self.subTest(environ=environ):
                self.assertIsNone(util.steam_app_id(environ))

    def test_a_zero_or_non_numeric_value_is_not_an_application_id(self):
        # "default" is what UMU writes when it is given no GAMEID (#199), and
        # a zero is the placeholder Steam and UMU both use for "none".
        for value in ("default", "0", "00", "umu-480", "12.5", "-3", "٣"):
            with self.subTest(value=value):
                self.assertIsNone(util.steam_app_id({"SteamAppId": value}))

    def test_the_64_bit_game_id_is_never_used_as_the_application_id(self):
        # A non-Steam shortcut carries a different, 64-bit identifier there.
        self.assertIsNone(
            util.steam_app_id({"SteamGameId": "11668020851441139712"}))


class SudoTests(unittest.TestCase):
    """Elevated from an account, the launcher would use root's data (#299)."""

    def test_the_account_behind_sudo_or_doas_is_named(self):
        self.assertEqual(util.sudo_invoker({"SUDO_USER": "bilal"}, euid=0),
                         "bilal")
        self.assertEqual(util.sudo_invoker({"DOAS_USER": "maxim"}, euid=0),
                         "maxim")

    def test_root_on_its_own_is_not_elevation(self):
        # A container that runs everything as root has no one else to be.
        self.assertIsNone(util.sudo_invoker({}, euid=0))
        self.assertIsNone(util.sudo_invoker({"SUDO_USER": "root"}, euid=0))

    def test_an_ordinary_account_is_not_elevated(self):
        self.assertIsNone(util.sudo_invoker({"SUDO_USER": "bilal"}, euid=1000))

    def test_sudo_is_refused_with_the_account_to_use(self):
        with self.assertRaises(BolError) as raised, \
                contextlib.redirect_stdout(io.StringIO()):
            util.refuse_sudo({"SUDO_USER": "bilal"}, euid=0)
        message = str(raised.exception)
        self.assertIn("as bilal, without sudo", message)
        self.assertIn("BOL_ALLOW_ROOT=1", message)

    def test_the_refusal_can_be_overridden(self):
        util.refuse_sudo({"SUDO_USER": "bilal", "BOL_ALLOW_ROOT": "1"},
                         euid=0)
        util.refuse_sudo({"SUDO_USER": "bilal"}, euid=1000)


class LauncherCommandTests(unittest.TestCase):
    """Every packaging must print an invocation the user can actually run."""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.missing_flatpak_info = self.root / "no-flatpak-info"

    def command(self, *arguments, **kwargs):
        kwargs.setdefault("info_path", self.missing_flatpak_info)
        kwargs.setdefault("which", lambda _name: None)
        kwargs.setdefault("argv", [""])
        return util.launcher_command(*arguments, **kwargs)

    def test_flatpak_uses_flatpak_run_with_the_sandbox_identity(self):
        self.assertEqual(
            self.command(
                "doctor", "--acknowledge-gpu-crash",
                environ={"FLATPAK_ID": "io.github.wyze3306.BedrockOnLinux"},
            ),
            "flatpak run io.github.wyze3306.BedrockOnLinux doctor "
            "--acknowledge-gpu-crash",
        )

    def test_flatpak_info_file_alone_selects_the_published_app_id(self):
        info = self.root / "flatpak-info"
        info.write_text("[Application]\n", encoding="utf-8")
        self.assertEqual(
            self.command("doctor", environ={}, info_path=info),
            "flatpak run io.github.wyze3306.BedrockOnLinux doctor",
        )

    def test_appimage_uses_its_persistent_file_not_the_temporary_mount(self):
        appimage = self.root / "BedrockOnLinux-2.1.1-x86_64.AppImage"
        appimage.write_text("ELF", encoding="utf-8")
        self.assertEqual(
            self.command(
                "doctor", "--acknowledge-gpu-crash",
                environ={"APPIMAGE": str(appimage)},
                argv=["/tmp/.mount_Bedroc123/AppRun"],
            ),
            f"{appimage} doctor --acknowledge-gpu-crash",
        )

    def test_installed_package_uses_the_program_name_on_path(self):
        self.assertEqual(
            self.command(
                "doctor", environ={},
                which=lambda name: f"/usr/bin/{name}",
            ),
            "bedrock-on-linux doctor",
        )

    def test_portable_zipapp_uses_its_own_path(self):
        zipapp = self.root / "bedrock-on-linux-2.1.1.pyz"
        zipapp.write_text("PK", encoding="utf-8")
        self.assertEqual(
            self.command("doctor", environ={}, argv=[str(zipapp)]),
            f"{zipapp} doctor",
        )

    def test_source_checkout_falls_back_to_the_program_name(self):
        module = self.root / "__main__.py"
        module.write_text("", encoding="utf-8")
        self.assertEqual(
            self.command("doctor", environ={}, argv=[str(module)]),
            "bedrock-on-linux doctor",
        )

    def test_paths_with_spaces_stay_a_single_argument(self):
        appimage = self.root / "My Games" / "BedrockOnLinux.AppImage"
        appimage.parent.mkdir()
        appimage.write_text("ELF", encoding="utf-8")
        self.assertEqual(
            self.command("doctor", environ={"APPIMAGE": str(appimage)}),
            f"'{appimage}' doctor",
        )


class _Network:
    """A network where ``blocked`` hosts are answered by something else than
    themselves, as github.com was in #525."""

    API = ("https://api.github.com/repos/Wyze3306/BedrockOnLinux/releases/"
           "assets/42")
    LISTING = ("https://api.github.com/repos/Wyze3306/BedrockOnLinux/"
               "releases/tags/files")

    def __init__(self, body, blocked=("github.com",), assets=None,
                 error=None):
        self.body, self.blocked = body, blocked
        self.error = error or ssl.SSLError(
            1, "[SSL: WRONG_VERSION_NUMBER] wrong version number")
        self.assets = [{"name": "other.tar.gz", "url": self.API + "0"},
                       {"name": "engine.tar.gz", "url": self.API}] \
            if assets is None else assets
        self.asked = []

    def urlopen(self, req, timeout=None):
        self.asked.append(req.full_url)
        if req.host in self.blocked:
            if isinstance(self.error, urllib.error.HTTPError):
                raise self.error
            raise urllib.error.URLError(self.error)
        if req.full_url == self.LISTING:
            return io.BytesIO(json.dumps({"assets": self.assets}).encode())
        if req.host == "api.github.com":
            # Without it the API describes the file instead of sending it.
            if req.get_header("Accept") != "application/octet-stream":
                return io.BytesIO(b"{}")
        start = int((req.get_header("Range") or "bytes=0-")[6:-1])
        answer = _Answer(self.body[start:], {
            "Content-Length": str(len(self.body) - start),
            "Content-Range": f"bytes {start}-{len(self.body) - 1}/"
                             f"{len(self.body)}"})
        answer.status = 206 if start else 200
        return answer


class DownloadOtherWaysTests(unittest.TestCase):
    """github.com was answered by something else than itself, five times in a
    row, on a network where the Microsoft sign-in and Minecraft's own
    download went through (#525): the engine never came."""

    BODY = bytes(range(256)) * 8
    URL = ("https://github.com/Wyze3306/BedrockOnLinux/releases/download/"
           "files/engine.tar.gz")

    def _download(self, network, url=URL, held=b"", guessed=False, **kw):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        dest = Path(td.name) / "engine.tar.gz"
        if held:
            dest.with_suffix(".gz.part").write_bytes(held)
        with mock.patch.object(util.urllib.request, "urlopen",
                               network.urlopen), \
                mock.patch.object(util.time, "sleep"), \
                mock.patch.object(util.proxy, "guessed",
                                  return_value=guessed), \
                mock.patch.object(util, "warn") as warn, \
                mock.patch("bol.log.err"):
            try:
                util.download(url, dest, "Game engine", **kw)
            finally:
                self.warned = [call.args[0] for call in warn.call_args_list]
        return dest

    def test_a_blocked_github_com_is_passed_by_through_its_api(self):
        network = _Network(self.BODY)
        dest = self._download(network)
        self.assertEqual(dest.read_bytes(), self.BODY)
        self.assertEqual(network.asked, [self.URL, self.URL, network.LISTING,
                                         network.API])
        self.assertIn("trying GitHub's other address, api.github.com",
                      self.warned[-1])

    def test_it_goes_on_from_what_was_already_there(self):
        network = _Network(self.BODY)
        dest = self._download(network, held=self.BODY[:700])
        self.assertEqual(dest.read_bytes(), self.BODY)

    def test_a_download_of_two_attempts_tries_it_too(self):
        dest = self._download(_Network(self.BODY), attempts=2)
        self.assertEqual(dest.read_bytes(), self.BODY)

    def test_the_first_failure_is_the_one_that_is_told(self):
        for network in (
                _Network(self.BODY, blocked=("github.com", "api.github.com")),
                _Network(self.BODY, assets=[]),
                _Network(self.BODY, assets=[
                    {"name": "engine.tar.gz",
                     "url": "https://elsewhere.invalid/engine.tar.gz"}])):
            with self.assertRaises(util.DownloadFailed) as failed:
                self._download(network)
            self.assertIn("Download failed after 5 attempts: " + self.URL,
                          str(failed.exception))
            self.assertIn("WRONG_VERSION_NUMBER", failed.exception.answer)
            self.assertTrue(failed.exception.dropped)
            self.assertEqual(network.asked.count(self.URL), 3)
            self.assertNotIn("https://elsewhere.invalid/engine.tar.gz",
                             network.asked)

    def test_a_refusal_by_the_api_does_not_end_the_download(self):
        class _Limited(_Network):
            def urlopen(self, req, timeout=None):
                if req.host == "api.github.com":
                    raise urllib.error.HTTPError(
                        req.full_url, 403, "rate limit exceeded", {}, None)
                if len(self.asked) == 2:
                    self.blocked = ()
                return super().urlopen(req, timeout)

        network = _Limited(self.BODY)
        dest = self._download(network, missing_ok=True)
        self.assertEqual(dest.read_bytes(), self.BODY)
        self.assertEqual(network.asked, [self.URL] * 3)

    def test_a_busy_server_is_not_asked_another_way(self):
        network = _Network(self.BODY, error=urllib.error.HTTPError(
            self.URL, 503, "Service Unavailable", {}, None))
        with self.assertRaises(util.DownloadFailed):
            self._download(network)
        self.assertEqual(network.asked, [self.URL] * 5)

    def test_only_a_release_file_has_another_address(self):
        for url in ("https://example.invalid/engine.tar.gz",
                    "https://github.com/a/b/archive/refs/tags/v1.tar.gz"):
            network = _Network(self.BODY,
                               blocked=("example.invalid", "github.com"))
            with self.assertRaises(util.DownloadFailed):
                self._download(network, url)
            self.assertEqual(network.asked, [url] * 5)

    def _mirrors(self, *hosts):
        """An ``others`` naming ``hosts``, and the addresses it gave."""
        given = []

        def at(host):
            given.append(f"http://{host}/f?new={len(given)}")
            return given[-1]

        return given, lambda: [
            (f"another server, {host}", host, lambda host=host: at(host))
            for host in hosts]

    def test_a_refused_address_is_left_for_the_others_given(self):
        # A signed address that ran out, or one server that answers "400 Bad
        # Request" to what the others serve (#562): it was the end of it.
        url = "http://one.invalid/f"
        network = _Network(self.BODY, blocked=("one.invalid", "two.invalid"),
                           error=urllib.error.HTTPError(
                               url, 400, "Bad Request", {}, None))
        given, others = self._mirrors("two.invalid", "three.invalid")
        dest = self._download(network, url, held=self.BODY[:700],
                              others=others)
        self.assertEqual(dest.read_bytes(), self.BODY)
        self.assertEqual(network.asked, [url, *given])
        self.assertEqual(len(given), 2)
        self.assertIn("refused (HTTP Error 400: Bad Request); trying another "
                      "server, two.invalid in 2s", self.warned[0])

    def test_a_file_every_server_refuses_is_a_refusal(self):
        url = "http://one.invalid/f"
        network = _Network(self.BODY, blocked=("one.invalid", "two.invalid"),
                           error=urllib.error.HTTPError(
                               url, 400, "Bad Request", {}, None))
        with self.assertRaises(util.DownloadFailed) as failed:
            self._download(network, url, others=self._mirrors("two.invalid")[1])
        self.assertFalse(failed.exception.dropped)
        self.assertEqual(failed.exception.answer,
                         "HTTP Error 400: Bad Request")
        self.assertEqual(len(network.asked), 5)

    def test_another_address_that_cannot_be_had_is_one_more_failure(self):
        def nowhere():
            raise BolError("Windows Update could not be reached")

        url = "http://one.invalid/f"
        network = _Network(self.BODY, blocked=("one.invalid",))
        with self.assertRaises(util.DownloadFailed) as failed:
            self._download(network, url, others=lambda: [
                ("a new address", "one.invalid", nowhere)])
        self.assertTrue(failed.exception.dropped)
        self.assertIn("WRONG_VERSION_NUMBER", failed.exception.answer)

    def _served(self):
        body = self.BODY

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.05,),
                         daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}/engine.tar.gz"

    def test_a_proxy_the_launcher_guessed_is_left_out(self):
        url = self._served()
        dead = {"http_proxy": "http://127.0.0.1:9", "no_proxy": ""}
        network = _Network(self.BODY, blocked=(url.split("/")[2],),
                           error=OSError("Tunnel connection failed: 502"))
        with mock.patch.dict("os.environ", dead):
            dest = self._download(network, url, guessed=True)
        self.assertEqual(dest.read_bytes(), self.BODY)
        self.assertEqual(network.asked, [url, url])
        self.assertIn("without the proxy found on this computer",
                      self.warned[-1])

    def test_a_proxy_the_player_set_is_never_left_out(self):
        url = self._served()
        network = _Network(self.BODY, blocked=(url.split("/")[2],),
                           error=OSError("Tunnel connection failed: 502"))
        with self.assertRaises(util.DownloadFailed):
            self._download(network, url, guessed=False)
        self.assertEqual(network.asked, [url] * 5)


if __name__ == "__main__":
    unittest.main()


class SaidPlainlyTests(unittest.TestCase):
    """What PLAY fetches first said "Download failed after 5 attempts:
    https://...tar <urlopen error [Errno -3] ...>" to a player whose
    connection was gone for half a minute, and offered to report it (#549)."""

    OFFLINE = urllib.error.URLError(
        OSError("[Errno -3] Temporary failure in name resolution"))

    def _failure(self, answer, fetch):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for patch in (mock.patch("urllib.request.urlopen",
                                 side_effect=answer),
                      mock.patch.object(util, "_pause"),
                      mock.patch.object(util, "https_proxy_in_use",
                                        return_value=False),
                      mock.patch.object(util.proxy, "guessed",
                                        return_value=False)):
            stack.enter_context(patch)
        with self.assertRaises(BolError) as raised:
            fetch(base)
        return raised.exception

    @staticmethod
    def _umu(base):
        from bol import prefix
        with mock.patch.object(prefix, "CACHE", base), \
                mock.patch.object(prefix, "UMU_DIR", base / "umu"), \
                mock.patch.object(prefix, "_server_found",
                                  return_value=True):
            prefix.ensure_umu()

    def test_a_player_who_is_offline_is_told_so(self):
        failure = self._failure(self.OFFLINE, self._umu)
        self.assertEqual(str(failure), (
            "umu-launcher, which starts the game, could not be downloaded: "
            "github.com could not be found, so this computer looks offline. "
            "Check the internet connection, then try again."))
        self.assertTrue(is_fixable(failure))

    def _umu_without_a_name_server(self, back_after, known=()):
        """ensure_umu() on a connection with no name server for the first
        ``back_after`` lookups, but for the ``known`` names. The seconds PLAY
        waited, and what it got."""
        from bol import prefix
        now, asked = [0.0], []

        def look_up(host, *_args, **_kwargs):
            asked.append(host)
            if len(asked) <= back_after and host not in known:
                raise OSError(-3, "Temporary failure in name resolution")
            return []

        def answer(request, timeout=None):
            to = urllib.parse.urlsplit(getattr(request, "full_url", request))
            if len(asked) <= back_after and to.hostname not in known:
                raise self.OFFLINE
            return _Answer(b"not umu-launcher", {"Content-Length": "16"})

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(prefix, "CACHE", Path(td)), \
                mock.patch.object(prefix, "UMU_DIR", Path(td) / "umu"), \
                mock.patch.object(prefix, "https_proxy_in_use",
                                  return_value=False), \
                mock.patch.object(util, "https_proxy_in_use",
                                  return_value=False), \
                mock.patch.object(util.proxy, "guessed",
                                  return_value=False), \
                mock.patch.object(prefix.socket, "getaddrinfo", look_up), \
                mock.patch.object(prefix.time, "monotonic",
                                  lambda: now[0]), \
                mock.patch.object(prefix, "_pause",
                                  lambda s: now.__setitem__(0, now[0] + s)), \
                mock.patch.object(util, "_pause",
                                  lambda s: now.__setitem__(0, now[0] + s)), \
                mock.patch("urllib.request.urlopen", side_effect=answer):
            with self.assertRaises(BolError) as raised:
                prefix.ensure_umu()
        return now[0], set(asked), str(raised.exception)

    def test_play_waits_for_a_connection_that_comes_back(self):
        """The five tries were over in half a minute without a name server,
        and PLAY with them."""
        waited, asked, said = self._umu_without_a_name_server(back_after=40)
        self.assertEqual(waited, 100)
        self.assertEqual(asked, {"github.com", "api.github.com"})
        # The download went through: what came was looked at.
        self.assertIn("is not the file it should be", said)

    def test_a_network_that_refuses_one_name_is_not_waited_for(self):
        """The file has another way, through api.github.com (#525)."""
        waited, _asked, _said = self._umu_without_a_name_server(
            back_after=10 ** 6, known=("api.github.com",))
        self.assertLess(waited, 60)

    def test_a_connection_that_stays_away_ends_it(self):
        from bol import prefix
        waited, _asked, said = self._umu_without_a_name_server(
            back_after=10 ** 6)
        self.assertLess(waited, prefix.NETWORK_WAIT + 60)
        self.assertIn("this computer looks offline", said)

    def test_a_file_the_server_refuses_is_still_reported(self):
        failure = self._failure(
            lambda request, timeout=None: (_ for _ in ()).throw(
                urllib.error.HTTPError(request.full_url, 404, "Not Found",
                                       {}, None)), self._umu)
        self.assertIn("404", str(failure))
        self.assertFalse(is_fixable(failure))

    def test_a_cause_unknown_here_is_not_guessed(self):
        failure = self._failure(urllib.error.URLError("something else"),
                                self._umu)
        self.assertIn("something else", str(failure))
        self.assertFalse(is_fixable(failure))

    def test_the_game_folders_dlls_say_it_too(self):
        from bol import fixups

        def fetch(base):
            with mock.patch.object(fixups, "CACHE", base):
                fixups.install_gdk_xbox_dlls(base / "game")
        self.assertIn("this computer looks offline",
                      str(self._failure(self.OFFLINE, fetch)))


class _Answer(io.BytesIO):
    status = 200

    def __init__(self, data, headers):
        super().__init__(data)
        self.headers = headers

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class EmptyDownloadTests(unittest.TestCase):
    """A server answering "200 OK" with "Content-Length: 0" gave an empty
    file, kept as the file asked for: a caller with no checksum to hold it
    to handed a DLL of 0 bytes to the game."""

    def _fetch(self, **kwargs):
        def urlopen(req, timeout=None):
            return _Answer(b"", {"Content-Length": "0"})

        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        dest = Path(td.name) / "client.dll"
        with mock.patch.object(util.urllib.request, "urlopen", urlopen):
            util.download("https://example.invalid/client.dll", dest,
                          label="Auto-inject DLL", **kwargs)
        return dest

    def test_an_empty_answer_is_refused_when_asked(self):
        with self.assertRaises(util.EmptyDownload) as refused:
            self._fetch(refuse_empty=True)
        self.assertEqual(str(refused.exception),
                         "The server at example.invalid sent an empty file "
                         "for Auto-inject DLL.")

    def test_an_empty_answer_leaves_no_file_behind(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        dest = Path(td.name) / "client.dll"
        with mock.patch.object(
                util.urllib.request, "urlopen",
                lambda req, timeout=None: _Answer(b"",
                                                  {"Content-Length": "0"})), \
                self.assertRaises(util.EmptyDownload):
            util.download("https://example.invalid/client.dll", dest,
                          refuse_empty=True)
        self.assertEqual(list(Path(td.name).iterdir()), [])

    def test_a_caller_with_a_checksum_still_gets_the_empty_file(self):
        self.assertEqual(self._fetch().read_bytes(), b"")


class DownloadResumeTests(unittest.TestCase):
    """A TLS connection that drops in the middle of a body raises
    ssl.SSLError from the read, not URLError: it is a dropped connection
    like any other, retried from where it stopped (#422)."""

    def test_a_tls_read_that_fails_is_resumed_not_fatal(self):
        body = b"0123456789" * 100
        ranges = []

        class Response(io.BytesIO):
            def __init__(self, data, status, headers):
                super().__init__(data)
                self.status = status
                self.headers = headers
                self.fail = status == 200

            def read(self, size=-1):
                if self.fail and self.tell() >= 400:
                    raise ssl.SSLError("The read operation timed out")
                return super().read(min(size, 100) if size > 0 else size)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        def urlopen(req, timeout=None):
            wanted = req.get_header("Range")
            ranges.append(wanted)
            if wanted:
                start = int(wanted.split("=")[1].rstrip("-"))
                return Response(body[start:], 206, {
                    "Content-Range": f"bytes {start}-{len(body) - 1}/"
                                     f"{len(body)}"})
            return Response(body, 200, {"Content-Length": str(len(body))})

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(util.urllib.request, "urlopen", urlopen), \
                mock.patch.object(util.time, "sleep"), \
                mock.patch.object(util, "warn"):
            dest = Path(td) / "twinapi.appcore.pdb"
            util.download("https://example.invalid/pdb", dest, attempts=3)
            self.assertEqual(dest.read_bytes(), body)
        self.assertEqual(ranges, [None, "bytes=400-"])


class _CutServer:
    """A server whose every connection ends ``per_answer`` bytes in, the
    connection closed before the end it promised: a proxy that cuts every
    download a few megabytes in (#519). ``ranges`` is False for one that
    ignores Range and starts over; ``misplace`` makes the first resume
    answer with bytes from the start of the file."""

    def __init__(self, body, per_answer, ranges=True, misplace=False):
        self.body, self.per_answer = body, per_answer
        self.ranges, self.misplace = ranges, misplace
        self.asked = []

    def urlopen(self, req, timeout=None):
        wanted = req.get_header("Range")
        self.asked.append(wanted)
        start = int(wanted.split("=")[1].rstrip("-")) \
            if wanted and self.ranges else 0
        if wanted and self.ranges:
            served = 0 if self.misplace else start
            self.misplace = False
            answer = _Answer(self.body[served:served + self.per_answer], {
                "Content-Range": f"bytes {served}-{len(self.body) - 1}/"
                                 f"{len(self.body)}"})
            answer.status = 206
            return answer
        return _Answer(self.body[:self.per_answer],
                       {"Content-Length": str(len(self.body))})


class DownloadProgressRetryTests(unittest.TestCase):
    """Each resume of an engine download through a proxy that cut it every
    6 to 8 MB went on from the byte it had reached, and the download still
    ended after five of them, with 336 MB to go (#519). Only attempts that
    bring nothing new count against ``attempts`` now."""

    BODY = bytes(range(256)) * 40          # 10240 bytes

    def _download(self, server, attempts=3):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        dest = Path(td.name) / "engine.tar.gz"
        with mock.patch.object(util.urllib.request, "urlopen",
                               server.urlopen), \
                mock.patch.object(util.time, "sleep"), \
                mock.patch.object(util, "warn") as warn, \
                mock.patch("bol.log.err"):
            try:
                util.download("https://example.invalid/engine.tar.gz", dest,
                              "Game engine", attempts=attempts)
            finally:
                self.warned = [call.args[0] for call in warn.call_args_list]
        return dest

    def test_a_connection_cut_every_few_bytes_still_brings_the_file(self):
        server = _CutServer(self.BODY, 1024)
        dest = self._download(server, attempts=3)
        self.assertEqual(dest.read_bytes(), self.BODY)
        self.assertEqual(server.asked, [None] + [
            f"bytes={n}-" for n in range(1024, len(self.BODY), 1024)])
        self.assertEqual(len(self.warned), 9)
        self.assertRegex(self.warned[0],
                         r"^Game engine: connection dropped at [\d.]+ of "
                         r"[\d.]+ MiB \(IncompleteRead\(0 bytes read, 9216 "
                         r"more expected\)\); resuming from there in 2s …$")

    def test_attempts_that_bring_nothing_still_end_the_download(self):
        server = _CutServer(self.BODY, 0)
        with self.assertRaises(util.DownloadFailed) as failed:
            self._download(server, attempts=3)
        self.assertEqual(len(server.asked), 3)
        self.assertTrue(failed.exception.dropped)
        self.assertIn("Download failed after 3 attempts", str(failed.exception))
        self.assertEqual([line.rsplit("[", 1)[-1] for line in self.warned],
                         ["1/2] …", "2/2] …"])

    def test_a_server_that_starts_over_is_not_further(self):
        """One that ignores the range sends the same first bytes each time:
        never further than the file already was, so it ends."""
        server = _CutServer(self.BODY, 1024, ranges=False)
        with self.assertRaises(util.DownloadFailed) as failed:
            self._download(server, attempts=3)
        self.assertEqual(len(server.asked), 4)
        self.assertIn("Download failed after 4 attempts", str(failed.exception))

    def test_a_resume_answered_from_another_place_starts_over(self):
        """Appending a resume that starts elsewhere left a file of the right
        size with the wrong bytes."""
        server = _CutServer(self.BODY, 4096, misplace=True)
        dest = self._download(server, attempts=3)
        self.assertEqual(dest.read_bytes(), self.BODY)
        self.assertEqual(server.asked[:3], [None, "bytes=4096-", None])
