"""LeviLamina mods: versions, package files, installs, imports, the loader."""
# SPDX-License-Identifier: MIT

import io
import json
import os
import shutil
import struct
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

import pytest

from bol import mods, ziparchive

ROOT = Path(__file__).resolve().parents[1]
LL = mods.LEVILAMINA


# ---------------------------------------------------------------- versions

@pytest.mark.parametrize("version,version_range,expected", [
    ("1.4.0", "1.4.*", True),
    ("1.5.0", "1.4.*", False),
    ("26.60.6", "26.60.*", True),
    ("26.51.9", "26.60.*", False),
    ("26.60.5-client.13", "26.60.5-client.13", True),
    ("26.60.6-rc.1", "26.60.*", False),
    ("1.16.8", "1.16.8", True),
    ("1.16.9", "1.16.8", False),
    ("1.9.0", ">=1.0.0 <2.0.0", True),
    ("2.0.0", ">=1.0.0 <2.0.0", False),
    ("26.51.3", ">=26.51.0 <26.52.0", True),
    ("1.2.3", "^1.0", True),
    ("2.0.0", "^1.0", False),
    ("0.23.1", "0.23.*", True),
    ("3.0.0", "1.x || 3.x", True),
    ("1.0.0", "*", True),
])
def test_ranges(version, version_range, expected):
    assert mods.satisfies(version, version_range) is expected


def test_versions_sort_newest_first_and_releases_after_their_candidates():
    assert mods.sort_versions(["1.0.0", "1.0.0-rc.1", "1.10.0", "1.9.0"]) \
        == ["1.10.0", "1.9.0", "1.0.0", "1.0.0-rc.1"]


def test_a_build_with_a_padded_fourth_number_is_the_same_build():
    assert mods.same_build("1.26.60.05", "1.26.60.5")
    assert not mods.same_build("1.26.60.05", "1.26.63.1")


# ---------------------------------------------------------------- TOML

LIP_TOML = '''
format = 4
id = "github.com/Example/Mod"
version = "0.2.0-beta.1"

[info]
name = "Mod"   # a comment
tags = ["utility", 'visual']

[[variants.""]]
side = "client"
platform = "win-x64"
preserve = ["mods/Mod/config/"]

[variants."".deps]
"github.com/LiteLDev/LeviLamina#client" = "26.60.*"

[[variants."".assets]]
type = "mcmod"
urls = [
  "https://{{id}}/releases/download/v{{version}}/mod.zip",
]

[[variants."26_51"]]
side = "client"
platform = "win-x64"
deps = { "github.com/LiteLDev/LeviLamina#client" = "26.51.*" }
'''


def test_the_fallback_toml_reader_reads_what_tomllib_reads():
    expected = {
        "format": 4, "id": "github.com/Example/Mod",
        "version": "0.2.0-beta.1",
        "info": {"name": "Mod", "tags": ["utility", "visual"]},
        "variants": {
            "": [{"side": "client", "platform": "win-x64",
                  "preserve": ["mods/Mod/config/"],
                  "deps": {"github.com/LiteLDev/LeviLamina#client":
                           "26.60.*"},
                  "assets": [{"type": "mcmod", "urls": [
                      "https://{{id}}/releases/download/v{{version}}/"
                      "mod.zip"]}]}],
            "26_51": [{"side": "client", "platform": "win-x64",
                       "deps": {"github.com/LiteLDev/LeviLamina#client":
                                "26.51.*"}}],
        },
    }
    assert mods._MiniToml(LIP_TOML).parse() == expected
    assert mods.parse_toml(LIP_TOML) == expected


def test_a_lip_toml_is_read_into_client_entries():
    document = mods._from_lip_toml(mods.parse_toml(LIP_TOML))
    entry = mods.client_entry(document, "")
    assert entry["assets"][0]["type"] == "mcmod"
    assert entry["preserve"] == ["mods/Mod/config/"]
    assert mods.pick_variant(document) == ""
    assert mods.pick_variant(document, "26_51") == "26_51"


def test_a_tooth_json_merges_each_label_for_the_platform():
    tooth = {
        "tooth": "github.com/LiteLDev/LeviLamina", "version": "26.60.6",
        "variants": [
            {"platform": "win-x64",
             "dependencies": {"github.com/LiteLDev/bds": "1.26.60"},
             "assets": [{"type": "zip", "urls": ["https://x/server.zip"],
                         "placements": [{"type": "dir", "src": "LeviLamina/",
                                         "dest": "mods/LeviLamina"}]}]},
            {"label": "client", "platform": "win-x64",
             "dependencies": {"github.com/LiteLDev/PreLoader": "1.16.8"},
             "assets": [{"type": "zip", "urls": ["https://x/client.zip"],
                         "placements": [{"type": "dir", "src": "LeviLamina",
                                         "dest": "mods/LeviLamina"}]}],
             "scripts": {"post_install": [".\\PeEditor.exe -mb"]}},
            {"label": "client", "platform": "linux-*",
             "assets": [{"type": "zip", "urls": ["https://x/linux.zip"]}]},
        ],
    }
    document = mods._from_tooth(tooth)
    entry = mods.client_entry(document, "client")
    assert list(entry["deps"]) == ["github.com/LiteLDev/PreLoader"]
    assert [a["urls"] for a in entry["assets"]] == [["https://x/client.zip"]]
    # A format 3 dir placement is a directory whether or not it ends in /.
    assert entry["assets"][0]["place"] == [
        {"src": "LeviLamina/", "dest": "mods/LeviLamina/"}]
    assert entry["scripts"] is True
    assert mods.pick_variant(document) == "client"


# ---------------------------------------------------------------- install

def _zip(files, compression=zipfile.ZIP_STORED):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", compression) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


def _package(package_id, version, variants):
    return {"id": package_id, "version": version, "info": {},
            "variants": variants, "format": 4}


def _entry(deps=None, assets=None, preserve=None):
    return {"side": "client", "platform": "win-x64", "deps": deps or {},
            "assets": assets or [], "preserve": preserve or [], "purge": [],
            "scripts": False}


class Registry:
    """A fake levimc.org + GitHub for the resolver and the installer."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.files = {}      # (id, version) -> package document
        self.assets = {}     # url -> bytes
        self.versions = {}   # id -> [versions]

    def add(self, package_id, version, variants, assets=None):
        self.files[(package_id, version)] = _package(package_id, version,
                                                     variants)
        self.versions.setdefault(package_id, []).append(version)
        self.assets.update(assets or {})

    def download(self, urls, label, progress=None):
        url = urls[0]
        path = self.tmp / "dl" / mods._slug(url)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(self.assets[url])
        return path, url

    def patches(self):
        return [
            mock.patch.object(mods, "package_file",
                              lambda pid, v: self.files[(pid, v)]),
            mock.patch.object(mods, "detail", lambda pid, refresh=False: None),
            mock.patch.object(mods, "package_tags",
                              lambda pid, refresh=False:
                              mods.sort_versions(self.versions[pid])),
            mock.patch.object(mods, "levilamina_versions",
                              lambda game, refresh=False:
                              ["26.60.6", "26.60.5"]
                              if mods.same_build(game, "1.26.60.5") else []),
            mock.patch.object(mods, "supported_builds",
                              lambda refresh=False: ["1.26.60.05"]),
            mock.patch.object(mods, "_download_asset", self.download),
            mock.patch.object(mods, "_refuse_while_running",
                              lambda game_dir: None),
        ]


def _game(tmp_path, version="1.26.6005"):
    game = tmp_path / "game"
    game.mkdir()
    (game / "Minecraft.Windows.exe").write_bytes(b"\xfb o encrypted")
    (game / "appxmanifest.xml").write_text(
        f'<Identity Name="Microsoft.MinecraftUWP" Version="1.26.{version.split(".")[-1]}.0"/>')
    return game


@pytest.fixture
def registry(tmp_path):
    reg = Registry(tmp_path)
    reg.add("github.com/LiteLDev/PreLoader", "1.16.8",
            {"": [_entry(assets=[{"type": "zip", "urls": ["https://pl"],
                                  "place": [{"src": "bin/PreLoader.dll",
                                             "dest": "PreLoader.dll"}]}])]},
            {"https://pl": _zip({"bin/PreLoader.dll": b"MZpreloader"})})
    for version in ("26.60.5", "26.60.6", "26.51.0"):
        reg.add(LL, version, {"client": [_entry(
            deps={"github.com/LiteLDev/PreLoader": "1.16.8",
                  "github.com/LiteLDev/PeEditor": "3.9.*"},
            assets=[{"type": "zip", "urls": [f"https://ll/{version}"],
                     "place": [{"src": "LeviLamina/",
                                "dest": "mods/LeviLamina/"}]}])]},
            {f"https://ll/{version}": _zip({
                "LeviLamina/manifest.json": json.dumps(
                    {"name": "LeviLamina", "entry": "LeviLamina.dll",
                     "type": "preload-native"}),
                "LeviLamina/LeviLamina.dll": version.encode()})})
    reg.add("github.com/Example/Old", "1.0.0", {"client": [_entry(
        deps={LL + "#client": "26.51.*"})]})
    reg.add("github.com/Example/Mod", "0.2.0", {
        "client": [_entry(deps={LL + "#client": "26.60.*"},
                          preserve=["mods/Mod/config/"],
                          assets=[{"type": "mcmod", "urls": ["https://mod"],
                                   "place": []}])]},
        {"https://mod": _zip({"manifest.json": json.dumps(
            {"name": "Mod", "entry": "Mod.dll", "type": "native"}),
            "Mod.dll": b"MZmod", "config/config.json": b"{}"})})
    reg.add("github.com/Example/Engine", "1.0.0", {
        "client": [_entry(deps={"github.com/Example/Engine#client_lua":
                                "{{version}}"})],
        "client_lua": [_entry(deps={LL: "26.60.*"}, assets=[
            {"type": "zip", "urls": ["https://lua"],
             "place": [{"src": "*.dll", "dest": "mods/Lua/"}]}])]},
        {"https://lua": _zip({"a.dll": b"a", "b.dll": b"b", "x.txt": b"x"})})
    patches = reg.patches()
    for patch in patches:
        patch.start()
    yield reg
    for patch in patches:
        patch.stop()


def test_installing_a_mod_brings_levilamina_its_preloader_and_the_loader(
        tmp_path, registry):
    game = _game(tmp_path)
    changed = mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)

    assert changed == ["github.com/LiteLDev/PreLoader", LL + "#client",
                       "github.com/Example/Mod#client"]
    assert (game / "PreLoader.dll").read_bytes() == b"MZpreloader"
    assert (game / "mods/LeviLamina/LeviLamina.dll").read_bytes() == \
        b"26.60.6"
    assert (game / "mods/Mod/Mod.dll").read_bytes() == b"MZmod"
    # PeEditor edits the executable's import table: never installed.
    assert not (game / "PeEditor.exe").exists()
    assert (game / mods.LOADER_NAME).read_bytes() == mods.loader_bytes()
    assert mods.has_levilamina(game)
    names = {i["folder"]: i for i in mods.installed(game)}
    assert names["LeviLamina"]["core"] and names["Mod"]["source"] == \
        "catalogue"


def _add_big_mod(registry, size):
    registry.add("github.com/Example/Big", "1.0.0", {
        "client": [_entry(deps={LL + "#client": "26.60.*"},
                          assets=[{"type": "mcmod", "urls": ["https://big"],
                                   "place": []}])]},
        {"https://big": _zip({"manifest.json": json.dumps(
            {"name": "Big", "entry": "Big.dll", "type": "native"}),
            "Big.dll": b"MZ", "data/zeros.bin": bytes(size)},
            zipfile.ZIP_DEFLATED)})


def test_a_catalogue_file_is_written_without_being_held_whole(
        tmp_path, registry):
    """Each file was read whole into memory before it was written: a
    registry's archive holding gigabytes of zeros, a few kilobytes once
    compressed, took that much memory first."""
    import tracemalloc
    size = 48 << 20
    _add_big_mod(registry, size)
    game = _game(tmp_path)
    tracemalloc.start()
    try:
        mods.install(game, ["github.com/Example/Big"], log=lambda m: 0)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert (game / "mods/Big/data/zeros.bin").stat().st_size == size
    assert peak < 16 << 20


def test_a_catalogue_package_bigger_than_the_free_room_is_refused_first(
        tmp_path, registry):
    _add_big_mod(registry, 8 << 20)
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    usage = shutil.disk_usage(tmp_path)._replace(free=4 << 20)
    with mock.patch("bol.ziparchive.shutil.disk_usage", return_value=usage):
        with pytest.raises(mods.ModError) as refusal:
            mods.install(game, ["github.com/Example/Big"], log=lambda m: 0)
    assert "once unpacked, and the drive it goes to has" in \
        str(refusal.value)
    assert str(refusal.value).startswith("github.com/Example/Big")
    assert "install it again" in str(refusal.value)
    assert not (game / "mods/Big").exists()


def _tgz(files):
    import tarfile
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return data.getvalue()


def test_a_tar_packages_dotted_names_keep_their_dots(tmp_path, registry):
    """The leading "./" of a tar member was stripped as characters: every
    dot at the start went with it, ".gitignore" landing as "gitignore"."""
    registry.add("github.com/Example/Dots", "1.0.0", {
        "client": [_entry(deps={LL + "#client": "26.60.*"},
                          assets=[{"type": "tgz", "urls": ["https://dots"],
                                   "place": [{"src": "",
                                              "dest": "mods/Dots/"}]}])]},
        {"https://dots": _tgz({"./.gitignore": b"*.log",
                               "./.config/settings.json": b"{}",
                               "./Dots.dll": b"MZ",
                               "/absolute.txt": b"a"})})
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Dots"], log=lambda m: 0)
    folder = game / "mods" / "Dots"
    assert sorted(p.relative_to(folder).as_posix()
                  for p in folder.rglob("*") if p.is_file()) == [
        ".config/settings.json", ".gitignore", "Dots.dll", "absolute.txt"]


def test_a_mirror_that_sends_an_empty_file_is_passed_over(tmp_path):
    """A registry mirror answering "200 OK" with nothing was kept as the
    asset: a 0-byte DLL installed as the mod."""
    from bol import util
    answers = {"https://first.invalid/Mod.dll": b"",
               "https://second.invalid/Mod.dll": b"MZmod"}

    class Answer(io.BytesIO):
        status = 200

        def __init__(self, data):
            super().__init__(data)
            self.headers = {"Content-Length": str(len(data))}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    with mock.patch.object(mods, "MOD_CACHE", tmp_path), \
            mock.patch.object(util.urllib.request, "urlopen",
                              lambda req, timeout=None:
                              Answer(answers[req.full_url])):
        path, url = mods._download_asset(list(answers), "Mod")
        assert (url, path.read_bytes()) == ("https://second.invalid/Mod.dll",
                                            b"MZmod")
        with pytest.raises(mods.ModError) as refusal:
            mods._download_asset(["https://first.invalid/Mod.dll"], "Mod")
    assert "sent an empty file" in str(refusal.value)


def test_two_launchers_installing_mods_at_once_both_keep_theirs(
        tmp_path, registry):
    """Each install read the state file, worked, and wrote it back: two
    launchers at once both read it before either wrote, and the second
    write dropped the first's mod. It stayed in mods/, unknown to the
    launcher, which could neither update nor remove it."""
    import subprocess
    import sys
    import threading
    (tmp_path / "elsewhere").mkdir()
    elsewhere = _game(tmp_path / "elsewhere")
    mods.install(elsewhere, ["github.com/Example/Engine"], log=lambda m: 0)
    theirs = mods.load_state(elsewhere)["packages"]
    game = _game(tmp_path)
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, os, sys\n"
         f"fd = os.open({str(game / '.bol-mods.lock')!r}, "
         "os.O_RDWR | os.O_CREAT)\n"
         "fcntl.flock(fd, fcntl.LOCK_EX)\n"
         "print('held', flush=True)\n"
         "sys.stdin.readline()\n"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "held"
    done = []
    worker = threading.Thread(target=lambda: done.append(mods.install(
        game, ["github.com/Example/Mod"], log=lambda m: 0)))
    try:
        worker.start()
        worker.join(0.5)
        # Another launcher is changing this game's mods: this one waits.
        assert worker.is_alive() and not done
        # Meanwhile that one installed a mod of its own.
        state = mods.load_state(game)
        state["packages"].update(theirs)
        mods.save_state(game, state)
    finally:
        holder.stdin.write("\n")
        holder.stdin.flush()
        holder.wait()
    worker.join(10)
    assert done
    assert {"github.com/Example/Engine#client",
            "github.com/Example/Mod#client"} <= set(
        mods.load_state(game)["packages"])


def _add_levilamina_by_side(registry, version):
    """LeviLamina as 26.60.9 lays it out: no "client" label, both builds in
    the default variant, told apart by side."""
    server = dict(_entry(deps={"github.com/LiteLDev/bds": "1.26.60"}),
                  side="server")
    client = _entry(
        deps={"github.com/LiteLDev/PreLoader": "1.16.8",
              "github.com/LiteLDev/PeEditor": "3.9.*"},
        assets=[{"type": "zip", "urls": [f"https://ll/{version}"],
                 "place": [{"src": "LeviLamina/",
                            "dest": "mods/LeviLamina/"}]}])
    registry.add(LL, version, {"": [server, client]}, {
        f"https://ll/{version}": _zip({
            "LeviLamina/manifest.json": json.dumps(
                {"name": "LeviLamina", "entry": "LeviLamina.dll",
                 "type": "preload-native"}),
            "LeviLamina/LeviLamina.dll": version.encode()})})


def test_a_levilamina_without_a_client_label_installs_by_side(
        tmp_path, registry):
    _add_levilamina_by_side(registry, "26.60.9")
    game = _game(tmp_path)
    with mock.patch.object(mods, "levilamina_versions",
                           lambda game, refresh=False: ["26.60.9"]):
        changed = mods.install(game, ["github.com/Example/Mod"],
                               log=lambda m: 0)

    # The mod's "LeviLamina#client" is met by the default variant, and
    # LeviLamina still comes before the mod that needs it.
    assert changed == ["github.com/LiteLDev/PreLoader", LL,
                       "github.com/Example/Mod#client"]
    assert (game / "mods/LeviLamina/LeviLamina.dll").read_bytes() == \
        b"26.60.9"
    assert mods.has_levilamina(game)
    # The server build's dependencies are not the client's.
    assert "github.com/LiteLDev/bds" not in str(mods.packages(game))


def test_levilamina_moving_from_client_label_to_default_is_an_upgrade(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    assert LL + "#client" in mods.packages(game)

    _add_levilamina_by_side(registry, "26.60.9")
    with mock.patch.object(mods, "levilamina_versions",
                           lambda game, refresh=False:
                           ["26.60.9", "26.60.6", "26.60.5"]):
        mods.update_all(game, log=lambda m: 0)

    state = mods.packages(game)
    assert LL in state and LL + "#client" not in state
    assert state[LL]["version"] == "26.60.9"
    assert state[LL]["explicit"]
    assert (game / "mods/LeviLamina/LeviLamina.dll").read_bytes() == \
        b"26.60.9"
    # The mod still counts LeviLamina as what it needs.
    mods.uninstall(game, "github.com/Example/Mod")
    assert mods.has_levilamina(game)


def test_a_levilamina_release_zip_installs_levilamina_not_a_bare_mod(
        tmp_path, registry, monkeypatch):
    monkeypatch.setattr(mods, "MOD_CACHE", tmp_path / "cache")
    # Nothing would download: the file given is what gets installed.
    del registry.assets["https://ll/26.60.6"]
    real = registry.download

    def download(urls, label, progress=None):
        cached = mods._asset_cache_path(urls[0])
        if cached.is_file():
            return cached, urls[0]
        return real(urls, label, progress)

    monkeypatch.setattr(mods, "_download_asset", download)
    release = tmp_path / "levilamina-v26.60.6-client-release-windows-x64.zip"
    release.write_bytes(_zip({
        "LeviLamina/manifest.json": json.dumps(
            {"name": "LeviLamina", "entry": "LeviLamina.dll",
             "version": "26.60.6", "type": "preload-native"}),
        "LeviLamina/LeviLamina.dll": b"by hand"}))
    game = _game(tmp_path)

    assert mods.levilamina_release(release) == "26.60.6"
    mods.import_levilamina(game, release, log=lambda m: 0)

    assert (game / "mods/LeviLamina/LeviLamina.dll").read_bytes() == \
        b"by hand"
    assert (game / "PreLoader.dll").is_file()
    assert mods.has_levilamina(game)
    # As a plain mod it would sit there without PreLoader: refused.
    with pytest.raises(mods.ModError, match="not imported as a mod"):
        mods.import_mod(game, release)


def test_a_levilamina_release_for_another_build_is_refused(
        tmp_path, registry):
    release = tmp_path / "levilamina-v26.51.0-client-release-windows-x64.zip"
    release.write_bytes(_zip({"LeviLamina/manifest.json": json.dumps(
        {"name": "LeviLamina", "entry": "LeviLamina.dll",
         "version": "26.51.0"})}))
    game = _game(tmp_path)
    with pytest.raises(mods.ModError, match="not made for Minecraft"):
        mods.import_levilamina(game, release, log=lambda m: 0)
    server = tmp_path / "levilamina-v26.60.6-server-release-windows-x64.zip"
    server.write_bytes(release.read_bytes())
    with pytest.raises(mods.ModError, match="Dedicated Server"):
        mods.import_levilamina(game, server)
    assert mods.levilamina_release(tmp_path) is None


def test_a_mod_for_another_minecraft_is_refused_with_the_reason(
        tmp_path, registry):
    game = _game(tmp_path)
    with pytest.raises(mods.ModError, match="26.51"):
        mods.install(game, ["github.com/Example/Old"], log=lambda m: 0)


def test_a_build_levilamina_does_not_support_is_refused(tmp_path, registry):
    game = _game(tmp_path, version="1.26.6301")
    with pytest.raises(mods.ModError, match="does not support"):
        mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)


def test_variants_of_one_package_install_side_by_side(tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Engine"], log=lambda m: 0)
    state = mods.packages(game)
    assert "github.com/Example/Engine#client" in state
    assert "github.com/Example/Engine#client_lua" in state
    assert sorted(p.name for p in (game / "mods/Lua").iterdir()) == \
        ["a.dll", "b.dll"]


def test_removing_a_mod_takes_its_files_and_keeps_its_settings(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod",
                        "github.com/Example/Engine"], log=lambda m: 0)
    (game / "mods/Mod/config/config.json").write_text('{"mine": 1}')

    mods.uninstall(game, "github.com/Example/Engine")
    assert not (game / "mods/Lua").exists()
    assert "github.com/Example/Engine#client_lua" not in mods.packages(game)

    mods.uninstall(game, "github.com/Example/Mod")
    assert not (game / "mods/Mod/Mod.dll").exists()
    assert (game / "mods/Mod/config/config.json").read_text() == \
        '{"mine": 1}'
    # LeviLamina was asked for with the first mod: it stays.
    assert mods.has_levilamina(game)


def _next_mod_version(registry, dll=b"MZnew"):
    """Publish Example/Mod 0.3.0."""
    registry.add("github.com/Example/Mod", "0.3.0", {
        "client": [_entry(deps={LL + "#client": "26.60.*"},
                          preserve=["mods/Mod/config/"],
                          assets=[{"type": "mcmod", "urls": ["https://mod3"],
                                   "place": []}])]},
        {"https://mod3": _zip({"manifest.json": json.dumps(
            {"name": "Mod", "entry": "Mod.dll", "type": "native",
             "version": "0.3.0"}), "Mod.dll": dll})})


def test_a_mod_switched_off_stays_off_through_an_update(tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    mods.set_enabled(game, "Mod", False)
    _next_mod_version(registry)
    mods.update_all(game, log=lambda m: 0)
    folder = game / "mods/Mod"
    assert (folder / "Mod.dll").read_bytes() == b"MZnew"
    assert not (folder / "manifest.json").exists()
    assert json.loads((folder / "manifest.json.close").read_text())[
        "version"] == "0.3.0"
    item = {i["folder"]: i for i in mods.installed(game)}["Mod"]
    assert item["enabled"] is False and item["source"] == "catalogue"


def test_an_update_the_drive_has_no_room_for_leaves_the_old_version_whole(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    # A file 0.3.0 no longer comes with.
    state = mods.load_state(game)
    key = next(k for k in state["packages"] if "Example/Mod" in k)
    state["packages"][key]["files"].append("mods/Mod/helper.dll")
    mods.save_state(game, state)
    helper = game / "mods/Mod/helper.dll"
    helper.write_bytes(b"MZ")
    _next_mod_version(registry)
    usage = shutil.disk_usage(tmp_path)
    with mock.patch.object(ziparchive.shutil, "disk_usage",
                           lambda _p: usage._replace(free=0)), \
            pytest.raises(mods.ModError, match="Free some space"):
        mods.update_all(game, log=lambda m: 0)
    assert helper.exists()
    assert mods.packages(game)[key]["version"] == "0.2.0"

    mods.update_all(game, log=lambda m: 0)
    assert not helper.exists()
    assert mods.packages(game)[key]["version"] == "0.3.0"


def test_a_mod_play_switched_off_is_tried_again_once_updated(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    (game / "mods/LeviLamina/LeviLamina.dll").write_bytes(_pe(["ll::new"]))
    (game / "mods/Mod/Mod.dll").write_bytes(
        _pe([], {"LeviLamina.dll": ["ll::gone"]}))
    assert mods.prepare_launch(game, {}) is True
    item = {i["folder"]: i for i in mods.installed(game)}["Mod"]
    assert item["blocked"] and not item["enabled"]

    _next_mod_version(registry, _pe([], {"LeviLamina.dll": ["ll::new"]}))
    mods.update_all(game, log=lambda m: 0)
    item = {i["folder"]: i for i in mods.installed(game)}["Mod"]
    assert item["enabled"] and item["blocked"] is None
    assert not (game / "mods/Mod/manifest.json.close").exists()


def test_removing_a_mod_that_is_switched_off_leaves_no_ghost(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    mods.set_enabled(game, "Mod", False)
    mods.uninstall(game, "github.com/Example/Mod")
    assert [i["folder"] for i in mods.installed(game)] == ["LeviLamina"]
    # Its settings stay, as for a mod that is on.
    assert [p.name for p in (game / "mods/Mod").iterdir()] == ["config"]

    # Installed again, it is on.
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    assert {i["folder"]: i for i in mods.installed(game)}["Mod"]["enabled"]


def test_uninstalling_levilamina_takes_every_package_and_the_loader(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    mods.uninstall(game, LL)
    assert mods.packages(game) == {}
    assert not (game / "PreLoader.dll").exists()
    assert not (game / mods.LOADER_NAME).exists()


def test_a_package_cannot_write_outside_the_build_or_over_the_game(tmp_path):
    game = _game(tmp_path)
    for bad in ("../evil.dll", "/etc/passwd", "C:/x", ".lip/state.json",
                "Minecraft.Windows.exe", "vcruntime140_1.dll"):
        with pytest.raises(mods.ModError):
            mods._safe_target(game, bad)
    assert mods._safe_target(game, "mods/A/a.dll")[1] == "mods/A/a.dll"


# ---------------------------------------------------------------- imports

def test_importing_a_zip_with_its_mod_one_folder_down(tmp_path):
    game = _game(tmp_path)
    source = tmp_path / "cool.zip"
    source.write_bytes(_zip({
        "Cool/manifest.json": json.dumps({"name": "Cool", "entry": "c.dll",
                                          "type": "native"}),
        "Cool/c.dll": b"MZ"}))
    with mock.patch.object(mods, "_refuse_while_running", lambda d: None):
        assert mods.import_mod(game, source) == "Cool"
        with pytest.raises(mods.ModError, match="already installed"):
            mods.import_mod(game, source)
        assert mods.import_mod(game, source, overwrite=True) == "Cool"
    assert (game / "mods/Cool/c.dll").read_bytes() == b"MZ"
    assert [i["source"] for i in mods.installed(game)] == ["imported"]


def test_replacing_an_imported_mod_keeps_its_settings_and_data(tmp_path):
    game = _game(tmp_path)
    source = tmp_path / "cool.zip"

    def release(dll):
        source.write_bytes(_zip({
            "manifest.json": json.dumps({"name": "Cool", "entry": "c.dll"}),
            "c.dll": dll, "config/config.json": b"{}",
            "config/new.json": b"{}"}))

    with mock.patch.object(mods, "_refuse_while_running", lambda d: None):
        release(b"MZ1")
        mods.import_mod(game, source)
        folder = game / "mods/Cool"
        (folder / "config/config.json").write_text('{"mine": 1}')
        (folder / "data/homes").mkdir(parents=True)
        (folder / "data/homes/1.json").write_text("home")
        (folder / "old.dll").write_bytes(b"MZ")
        state = mods.load_state(game)
        state["blocked"] = {"Cool": "it was built for another version"}
        mods.save_state(game, state)
        release(b"MZ2")
        assert mods.import_mod(game, source, overwrite=True) == "Cool"
    assert (folder / "c.dll").read_bytes() == b"MZ2"
    assert (folder / "config/config.json").read_text() == '{"mine": 1}'
    assert (folder / "config/new.json").read_text() == "{}"
    assert (folder / "data/homes/1.json").read_text() == "home"
    # The rest of the old version goes, with what PLAY had against it.
    assert not (folder / "old.dll").exists()
    assert mods.installed(game)[0]["blocked"] is None


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0,
                    reason="needs folder modes that are enforced")
def test_a_mod_folder_that_is_read_only_is_imported_and_removed(tmp_path):
    game = _game(tmp_path)
    source = tmp_path / "Cool"
    (source / "lang").mkdir(parents=True)
    (source / "lang/en.json").write_text("{}")
    (source / "c.dll").write_bytes(b"MZ")
    (source / "manifest.json").write_text(
        json.dumps({"name": "Cool", "entry": "c.dll"}))
    (source / "lang").chmod(0o555)
    source.chmod(0o555)
    try:
        with mock.patch.object(mods, "_refuse_while_running",
                               lambda d: None):
            assert mods.import_mod(game, source) == "Cool"
            assert mods.import_mod(game, source, overwrite=True) == "Cool"
        assert (game / "mods/Cool/lang/en.json").is_file()
        mods.remove_folder(game, "Cool")
        assert [p.name for p in (game / "mods").iterdir()] == []
    finally:
        source.chmod(0o755)
        (source / "lang").chmod(0o755)


def test_a_colon_in_a_mods_file_name_follows_the_content_rule(tmp_path):
    """A ":" anywhere in a name refused the mod as an "unsafe path", where
    the content importer took the same name: only a drive ("C:/x"), which
    starts an absolute path as "/" does, leaves the folder."""
    game = _game(tmp_path)
    source = tmp_path / "cool.zip"
    source.write_bytes(_zip({
        "Cool/manifest.json": json.dumps({"name": "Cool", "entry": "c.dll",
                                          "type": "native"}),
        "Cool/c.dll": b"MZ", "Cool/notes:v2.txt": b"kept"}))
    with mock.patch.object(mods, "_refuse_while_running", lambda d: None):
        assert mods.import_mod(game, source) == "Cool"
    assert (game / "mods/Cool/notes:v2.txt").read_bytes() == b"kept"
    for unsafe in ("/etc/x", "C:/Windows/x.dll", "c:x.dll", "a/../../x"):
        with pytest.raises(mods.ModError):
            mods._safe_target(game, unsafe)
    assert mods._safe_target(game, "mods/Cool/a:b.json")[1] == \
        "mods/Cool/a:b.json"


def test_a_mod_import_a_killed_launcher_left_goes(tmp_path):
    """An import killed half-way left its ".bol-import-*" in mods/."""
    from tests.test_content import _leftovers
    game = _game(tmp_path)
    (game / "mods").mkdir()
    dead, live, holder = _leftovers(game / "mods")
    source = tmp_path / "cool.zip"
    source.write_bytes(_zip({
        "Cool/manifest.json": json.dumps({"name": "Cool", "entry": "c.dll",
                                          "type": "native"}),
        "Cool/c.dll": b"MZ"}))
    try:
        with mock.patch.object(mods, "_refuse_while_running",
                               lambda d: None):
            assert mods.import_mod(game, source) == "Cool"
    finally:
        holder.kill()
        holder.wait()
    assert not dead.exists()
    assert live.is_dir()


def test_importing_a_folder_leaves_out_what_its_links_reach(tmp_path):
    """A link in the mod's folder to the home folder copied all of it into
    mods/; a link to the folder itself ended on shutil.Error with every
    path it had gone round. A link to its DLL, as a build folder has, is
    still copied as the file."""
    game = _game(tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    (build / "c.dll").write_bytes(b"MZ")
    source = tmp_path / "Cool"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps(
        {"name": "Cool", "entry": "c.dll", "type": "native"}))
    (source / "c.dll").symlink_to(build / "c.dll")
    (source / "home").symlink_to(tmp_path)
    (source / "loop").symlink_to(".")
    with mock.patch.object(mods, "_refuse_while_running", lambda d: None):
        assert mods.import_mod(game, source) == "Cool"
    folder = game / "mods" / "Cool"
    assert sorted(p.name for p in folder.iterdir()) == ["c.dll",
                                                        "manifest.json"]
    assert (folder / "c.dll").read_bytes() == b"MZ"
    assert not (folder / "c.dll").is_symlink()


def test_importing_a_dll_writes_a_manifest_for_it(tmp_path):
    game = _game(tmp_path)
    dll = tmp_path / "Solo.dll"
    dll.write_bytes(b"MZ")
    with mock.patch.object(mods, "_refuse_while_running", lambda d: None):
        assert mods.import_mod(game, dll) == "Solo"
    manifest = json.loads((game / "mods/Solo/manifest.json").read_text())
    assert manifest == {"name": "Solo", "entry": "Solo.dll",
                        "version": "0.0.0", "type": "preload-native"}


@pytest.mark.parametrize("files,reason", [
    ({"readme.txt": b"x"}, "no manifest.json"),
    ({"manifest.json": b"{"}, "not valid JSON"),
    ({"manifest.json": json.dumps({"name": "A"})}, "needs"),
    ({"manifest.json": json.dumps({"name": "A", "entry": "a.dll"})},
     "does not contain"),
    ({"manifest.json": json.dumps({"name": "A", "entry": "a.dll"}),
      "a.dll": b"", "../escape": b""}, "unsafe"),
])
def test_imports_that_are_not_a_mod_are_refused(tmp_path, files, reason):
    game = _game(tmp_path)
    source = tmp_path / "bad.zip"
    source.write_bytes(_zip(files))
    with mock.patch.object(mods, "_refuse_while_running", lambda d: None), \
            pytest.raises(mods.ModError, match=reason):
        mods.import_mod(game, source)
    assert [p.name for p in (game / "mods").iterdir()] == []


def _locked_zip(path):
    """A zip whose members need a password, as `zip -P` writes one."""
    import subprocess  # noqa: PLC0415
    folder = path.parent / "locked"
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps(
        {"name": "A", "entry": "a.dll"}))
    (folder / "a.dll").write_bytes(b"MZ")
    subprocess.run(["zip", "-q", "-P", "secret", str(path), "manifest.json",
                    "a.dll"], cwd=folder, check=True)
    return path


def _bad_crc_zip(path):
    data = bytearray(_zip({
        "manifest.json": json.dumps({"name": "A", "entry": "a.dll"}),
        "a.dll": b"MZ" + b"A" * 1000}, compression=zipfile.ZIP_STORED))
    data[data.find(b"AAAA")] = ord("B")
    path.write_bytes(bytes(data))
    return path


def _misplaced_zip(path):
    """Its file list says the members start further on than they do."""
    data = bytearray(_zip({
        "manifest.json": json.dumps({"name": "A", "entry": "a.dll"}),
        "a.dll": b"MZ"}))
    end = data.rfind(b"PK\x05\x06")
    offset = struct.unpack_from("<L", data, end + 16)[0]
    struct.pack_into("<L", data, end + 16, offset + 4096)
    path.write_bytes(bytes(data))
    return path


@pytest.mark.parametrize("make, said", [
    (_locked_zip, "bad.zip is locked with a password: get the mod again "
                  "from where it is published."),
    (_bad_crc_zip, "bad.zip is damaged or cut short: download it again."),
    (_misplaced_zip, "bad.zip is damaged or cut short: download it again."),
    (lambda path: path.write_bytes(_zip({
        "manifest.json": json.dumps({"name": "A", "entry": "a.dll"}),
        "a.dll": b"MZ", "data": b"file", "data/x.json": b"{}"})),
     "bad.zip cannot be unpacked: “data/x.json” (file 4 in it) and another "
     "of its files take the same place. Get it again from where it is "
     "published."),
    (lambda path: path.write_bytes(_zip({
        "manifest.json": json.dumps({"name": "A", "entry": "a.dll"}),
        "a.dll": b"MZ", "data/" + "n" * 300: b"x"})),
     "has a name too long for this drive"),
    (lambda path: path.write_bytes(_zip({
        "manifest.json": json.dumps({"name": "A", "entry": "a.dll"}),
        "a.dll": b"MZ"})[:40]),
     "bad.zip cannot be read as a zip: it is cut short or damaged. "
     "Download it again."),
], ids=["locked", "bad-crc", "misplaced", "file-and-folder", "long-name",
        "cut-short"])
def test_a_zip_that_cannot_be_unpacked_is_said_in_a_sentence(
        tmp_path, make, said):
    """Python's own errors were the message: "File <ZipInfo ...> is
    encrypted, password required for extraction", "Bad CRC-32 for file",
    "[Errno 22] Invalid argument", "[Errno 17] File exists"."""
    game = _game(tmp_path)
    source = tmp_path / "bad.zip"
    make(source)
    with mock.patch.object(mods, "_refuse_while_running", lambda d: None), \
            pytest.raises(mods.ModError) as raised:
        mods.import_mod(game, source)
    assert said in str(raised.value)
    assert [p.name for p in (game / "mods").iterdir()] == []


def test_a_mod_bigger_than_the_free_room_is_refused_first(tmp_path):
    game = _game(tmp_path)
    source = tmp_path / "big.zip"
    source.write_bytes(_zip({
        "manifest.json": json.dumps({"name": "A", "entry": "a.dll"}),
        "a.dll": b"MZ" + bytes(4 << 20)}))
    usage = shutil.disk_usage(tmp_path)
    with mock.patch.object(mods, "_refuse_while_running", lambda d: None), \
            mock.patch.object(ziparchive.shutil, "disk_usage",
                              lambda _p: usage._replace(free=66 << 20)), \
            pytest.raises(mods.ModError) as raised:
        mods.import_mod(game, source)
    assert str(raised.value) == (
        "big.zip takes 4 MB once unpacked, and the drive it goes to has 66 "
        "MB free. Free some space, then import it again.")
    assert [p.name for p in (game / "mods").iterdir()] == []


def test_a_mod_is_turned_off_by_renaming_its_manifest(tmp_path):
    game = _game(tmp_path)
    folder = game / "mods" / "A"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text('{"name": "A"}')
    mods.set_enabled(game, "A", False)
    assert (folder / "manifest.json.close").exists()
    assert mods.installed(game)[0]["enabled"] is False
    mods.set_enabled(game, "A", True)
    assert (folder / "manifest.json").exists()


# ---------------------------------------------------------------- launch

def test_launch_puts_the_loader_in_front_only_with_levilamina_and_mods_on(
        tmp_path, registry):
    game = _game(tmp_path)
    env = {"WINEDLLOVERRIDES": "cryptbase=n,b"}
    assert mods.prepare_launch(game, env) is False
    assert env == {"WINEDLLOVERRIDES": "cryptbase=n,b"}

    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    (game / mods.LOADER_NAME).unlink()
    assert mods.prepare_launch(game, env) is True
    assert env["WINEDLLOVERRIDES"] == "cryptbase=n,b;vcruntime140_1=n,b"
    assert (game / mods.LOADER_NAME).exists()

    mods.set_mods_enabled(game, False)
    env = {}
    assert mods.prepare_launch(game, env) is False
    assert not (game / mods.LOADER_NAME).exists()
    assert "WINEDLLOVERRIDES" not in env


def test_a_levilamina_left_from_another_minecraft_does_not_load(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, [LL + "#client"], log=lambda m: 0)
    state = mods.load_state(game)
    state["packages"][LL + "#client"]["version"] = "26.51.0"
    mods.save_state(game, state)
    assert mods.prepare_launch(game, {}) is False
    assert not (game / mods.LOADER_NAME).exists()


_RUNTIME_EXPORTS = ("__CxxFrameHandler4", "__NLG_Dispatch2", "__NLG_Return2")


def _microsoft_runtime():
    """vcruntime140_1.dll as Microsoft builds it: the runtime's exports and
    a version resource naming the company and the file."""
    return (_pe(_RUNTIME_EXPORTS)
            + "CompanyName\0Microsoft Corporation\0".encode("utf-16le")
            + "OriginalFilename\0vcruntime140_1.dll\0".encode("utf-16le"))


def _wine_runtime():
    image = bytearray(_pe(_RUNTIME_EXPORTS))
    image[0x40:0x50] = b"Wine builtin DLL"
    return bytes(image)


def test_a_vcruntime140_1_nobody_knows_is_never_replaced(tmp_path):
    game = _game(tmp_path)
    foreign = _pe(["SomethingElse"])
    (game / mods.LOADER_NAME).write_bytes(foreign)
    with pytest.raises(mods.ModError, match="Move it out of that folder"):
        mods.install_loader(game)
    mods.remove_loader(game)
    assert (game / mods.LOADER_NAME).read_bytes() == foreign
    assert not (game / (mods.LOADER_NAME + mods.BACKUP_SUFFIX)).exists()
    # Not a DLL at all, or one that claims to be the runtime without its
    # exports, is unknown too.
    for blob in (b"not a dll", _pe(["f"]) + "Microsoft Corporation"
                 "vcruntime140_1.dll".encode("utf-16le")):
        (game / mods.LOADER_NAME).write_bytes(blob)
        assert mods._loader_slot(game / mods.LOADER_NAME) == "unknown"


def test_an_unknown_vcruntime140_1_stops_the_install_before_any_download(
        tmp_path, registry):
    game = _game(tmp_path)
    (game / mods.LOADER_NAME).write_bytes(_pe(["SomethingElse"]))
    with pytest.raises(mods.ModError, match="Another vcruntime140_1.dll"):
        mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    assert mods.packages(game) == {}
    assert not (game / "PreLoader.dll").exists()


@pytest.mark.parametrize("runtime", [_microsoft_runtime, _wine_runtime])
def test_a_cxx_runtime_in_the_game_folder_is_kept_aside_and_put_back(
        tmp_path, registry, runtime):
    game = _game(tmp_path)
    original = runtime()
    target = game / mods.LOADER_NAME
    aside = game / (mods.LOADER_NAME + mods.BACKUP_SUFFIX)
    target.write_bytes(original)
    assert mods._loader_slot(target) == "runtime"

    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    assert mods._is_our_loader(target)
    assert aside.read_bytes() == original
    assert mods.prepare_launch(game, {}) is True
    assert aside.read_bytes() == original

    # Mods off: the runtime is back where it was; on again: aside again.
    mods.set_mods_enabled(game, False)
    assert target.read_bytes() == original and not aside.exists()
    mods.set_mods_enabled(game, True)
    assert mods._is_our_loader(target) and aside.read_bytes() == original

    mods.uninstall(game, LL)
    assert target.read_bytes() == original
    assert not aside.exists()


def test_an_earlier_launchers_loader_is_replaced_in_place(tmp_path):
    game = _game(tmp_path)
    target = game / mods.LOADER_NAME
    target.write_bytes(b"MZ older bol levi-loader build")
    mods.install_loader(game)
    assert target.read_bytes() == mods.loader_bytes()
    assert not (game / (mods.LOADER_NAME + mods.BACKUP_SUFFIX)).exists()


def test_another_launchers_levilamina_proxy_is_set_aside_for_good(
        tmp_path, registry):
    game = _game(tmp_path)
    target = game / mods.LOADER_NAME
    aside = game / (mods.LOADER_NAME + mods.BACKUP_SUFFIX)
    # LeviLauncher's old GDK proxy: the runtime's exports, then PreLoader.
    proxy = _pe(_RUNTIME_EXPORTS) + "PreLoader.dll\0".encode("utf-16le")
    target.write_bytes(proxy)
    assert mods._loader_slot(target) == "loader"
    mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
    assert mods._is_our_loader(target)
    assert aside.read_bytes() == proxy
    # It would start LeviLamina too: it does not come back with mods off,
    # nor after LeviLamina is removed. The player's copy is still there.
    mods.set_mods_enabled(game, False)
    assert not target.exists()
    mods.uninstall(game, LL)
    assert not target.exists()
    assert aside.read_bytes() == proxy


def test_two_different_runtimes_are_never_merged(tmp_path):
    game = _game(tmp_path)
    target = game / mods.LOADER_NAME
    aside = game / (mods.LOADER_NAME + mods.BACKUP_SUFFIX)
    aside.write_bytes(_wine_runtime())
    target.write_bytes(_microsoft_runtime())
    with pytest.raises(mods.ModError, match="two different copies"):
        mods.install_loader(game)
    assert target.read_bytes() == _microsoft_runtime()
    assert aside.read_bytes() == _wine_runtime()
    # The same runtime twice: one copy is enough.
    target.write_bytes(_wine_runtime())
    mods.install_loader(game)
    assert mods._is_our_loader(target)
    assert aside.read_bytes() == _wine_runtime()


def test_the_bundled_loader_matches_its_source():
    source = (ROOT / "src" / "levi-loader.c").read_text()
    blob = (ROOT / "bol" / "levi-loader.dll").read_bytes()
    assert blob[:2] == b"MZ"
    for export in (b"__CxxFrameHandler4", b"__NLG_Dispatch2",
                   b"__NLG_Return2"):
        assert export.decode() in source
        assert export in blob
    # The markers install_loader() and the launcher's log rely on.
    assert b"bol levi-loader" in blob
    assert "PreLoader.dll" in source
    assert "PreLoader.dll".encode("utf-16le") in blob
    assert "mods\\\\bol-loader.log" in source
    # The CreateSwapChainForComposition stand-in (Playback's DXGI probe).
    assert "FACTORY_CREATE_FOR_COMPOSITION 24" in source
    assert "FACTORY_CREATE_FOR_HWND 15" in source
    assert b"composition swap chains stand in" in blob


# ---------------------------------------------------------------- try anyway

def test_try_anyway_borrows_the_nearest_supported_build(tmp_path, registry):
    game = _game(tmp_path, version="1.26.6301")
    with mock.patch.object(mods, "supported_builds",
                           lambda refresh=False: ["1.26.60.05",
                                                  "1.26.51.01"]):
        assert mods.nearest_supported("1.26.63.1") == "1.26.60.05"
        assert mods.nearest_supported("1.26.52.3") == "1.26.51.01"
        assert mods.nearest_supported("1.21.50") is None
        assert mods.effective_build(game) == ("1.26.63.1", False)
        with pytest.raises(mods.ModError, match="does not support"):
            mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)

        mods.set_force_unsupported(game, True)
        assert mods.effective_build(game) == ("1.26.60.05", True)
        mods.install(game, ["github.com/Example/Mod"], log=lambda m: 0)
        assert (game / "mods/LeviLamina/LeviLamina.dll").read_bytes() == \
            b"26.60.6"
        env = {}
        assert mods.prepare_launch(game, env) is True
        assert describe_forced(game)

        mods.set_force_unsupported(game, False)
        assert not (game / mods.LOADER_NAME).exists()
        assert mods.prepare_launch(game, {}) is False


def describe_forced(game):
    state = mods.describe(game)
    return state["forced"] and state["target_version"] == "1.26.60.05"


def test_a_windows_made_archive_with_backslashes_and_folder_entries(
        tmp_path, registry):
    """MelonRind's zip lists "MelonRind\\resource_packs\\" as an entry: it is
    a folder, not an empty file to write over the folder's place."""
    registry.add("github.com/Example/Win", "1.0.0", {"client": [_entry(
        deps={LL + "#client": "26.60.*"},
        assets=[{"type": "zip", "urls": ["https://win"],
                 "place": [{"src": "Win/", "dest": "mods/Win/"}]}])]},
        {"https://win": _zip({
            "Win\\resource_packs\\": b"",
            "Win\\manifest.json": json.dumps({"name": "Win",
                                              "entry": "Win.dll"}),
            "Win\\Win.dll": b"MZ",
            "Win\\resource_packs\\pack\\textures\\": b"",
            "Win\\resource_packs\\pack\\manifest.json": b"{}"})})
    game = _game(tmp_path)
    mods.install(game, ["github.com/Example/Win"], log=lambda m: 0)
    assert (game / "mods/Win/resource_packs").is_dir()
    assert (game / "mods/Win/resource_packs/pack/manifest.json").is_file()
    assert not (game / "mods/Win/resource_packs/pack/textures").exists()
    mode = (game / "mods/Win/Win.dll").stat().st_mode & 0o777
    assert mode & 0o044 == 0o044, oct(mode)


def test_a_failed_install_leaves_no_files_behind(tmp_path, registry):
    registry.add("github.com/Example/Bad", "1.0.0", {"client": [_entry(
        deps={LL + "#client": "26.60.*"},
        assets=[{"type": "zip", "urls": ["https://bad"],
                 "place": [{"src": "", "dest": "mods/Bad/"}]}])]},
        {"https://bad": _zip({"a.dll": b"a", "b.dll": b"b"})})
    game = _game(tmp_path)
    mods.install(game, [LL + "#client"], log=lambda m: 0)
    real_replace = mods.os.replace
    calls = []

    def failing_replace(src, dst):
        calls.append(dst)
        if str(dst).endswith("b.dll"):
            raise OSError("disk full")
        return real_replace(src, dst)

    with mock.patch.object(mods.os, "replace", failing_replace), \
            pytest.raises(OSError, match="disk full"):
        mods.install(game, ["github.com/Example/Bad"], log=lambda m: 0)
    assert not (game / "mods/Bad").exists()
    assert "github.com/Example/Bad#client" not in mods.packages(game)


# ---------------------------------------------------------------- load check

def _pe(exports=(), imports=None):
    """A minimal PE32+ image with an export and an import table."""
    imports = imports or {}
    sect_rva, sect_raw = 0x1000, 0x400
    body = bytearray(0x3000)

    def put(off, data):
        body[off:off + len(data)] = data
        return off

    cursor = 0x10

    def alloc(data):
        nonlocal cursor
        at = cursor
        put(at, data)
        cursor += len(data) + (-len(data)) % 8
        return at
    export_rva = 0
    if exports:
        names = [alloc(n.encode() + b"\0") for n in exports]
        name_table = alloc(b"".join(struct.pack("<I", sect_rva + n)
                                    for n in names))
        ords = alloc(b"".join(struct.pack("<H", i)
                              for i in range(len(names))))
        funcs = alloc(b"\0" * 4 * len(names))
        directory = alloc(struct.pack(
            "<IIHHIIIIIII", 0, 0, 0, 0, 0, 0, len(names), len(names),
            sect_rva + funcs, sect_rva + name_table, sect_rva + ords))
        export_rva = sect_rva + directory
    import_rva = 0
    if imports:
        descriptors = []
        for dll, names in imports.items():
            hints = [alloc(b"\0\0" + n.encode() + b"\0") for n in names]
            thunks = alloc(b"".join(struct.pack("<Q", sect_rva + h)
                                    for h in hints) + b"\0" * 8)
            dll_name = alloc(dll.encode() + b"\0")
            descriptors.append(struct.pack("<IIIII", sect_rva + thunks, 0, 0,
                                           sect_rva + dll_name,
                                           sect_rva + thunks))
        table = alloc(b"".join(descriptors) + b"\0" * 20)
        import_rva = sect_rva + table
    head = bytearray(sect_raw)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    coff = 0x84
    struct.pack_into("<HHIIIHH", head, coff, 0x8664, 1, 0, 0, 0, 240, 0)
    opt = coff + 20
    struct.pack_into("<H", head, opt, 0x20B)
    struct.pack_into("<II", head, opt + 112, export_rva, 40)
    struct.pack_into("<II", head, opt + 120, import_rva, 40)
    sect = opt + 240
    struct.pack_into("<8sIIII", head, sect, b".data", len(body), sect_rva,
                     len(body), sect_raw)
    return bytes(head) + bytes(body)


def test_pe_reads_exports_and_imports(tmp_path):
    from bol.pe import PE
    path = tmp_path / "a.dll"
    path.write_bytes(_pe(["f", "g"], {"LeviLamina.dll": ["f", "h"]}))
    image = PE(path)
    assert image.export_names() == {"f", "g"}
    assert image.imports() == {"levilamina.dll": {"f", "h"}}


def _mod(game, folder, dll, enabled=True):
    path = game / "mods" / folder
    path.mkdir(parents=True)
    (path / f"{folder}.dll").write_bytes(dll)
    name = "manifest.json" if enabled else "manifest.json.close"
    (path / name).write_text(json.dumps({"name": folder,
                                         "entry": f"{folder}.dll"}))


def test_a_mod_missing_levilamina_functions_is_switched_off_at_launch(
        tmp_path, registry):
    game = _game(tmp_path)
    mods.install(game, [LL + "#client"], log=lambda m: 0)
    (game / "mods/LeviLamina/LeviLamina.dll").write_bytes(
        _pe(["ll::new", "ll::common"]))
    _mod(game, "Good", _pe(["good::api"], {"LeviLamina.dll":
                                            ["ll::common"]}))
    _mod(game, "Old", _pe([], {"LeviLamina.dll": ["ll::common",
                                                   "ll::gone"]}))
    _mod(game, "Needy", _pe([], {"Old.dll": ["x"], "kernel32.dll": ["y"]}))
    _mod(game, "Off", _pe([], {"LeviLamina.dll": ["ll::gone"]}),
         enabled=False)

    problems = mods.load_problems(game)
    assert set(problems) == {"Old", "Needy"}
    assert "another version of LeviLamina" in problems["Old"]
    assert "Old" in problems["Needy"]

    assert mods.prepare_launch(game, {}) is True
    states = {i["folder"]: i for i in mods.installed(game)}
    assert states["Good"]["enabled"] and not states["Old"]["enabled"]
    assert "another version" in states["Old"]["blocked"]
    # Switched back on by hand, it is no longer marked.
    mods.set_enabled(game, "Old", True)
    assert {i["folder"]: i for i in mods.installed(game)}["Old"][
        "blocked"] is None


def test_a_failed_fetch_says_why_or_falls_back_on_the_cache(tmp_path,
                                                           monkeypatch):
    """Offline with nothing cached, the Mods page said "[Errno 2] No such
    file or directory: …/catalogue.json": the missing copy's error, raised
    in place of the network's."""
    monkeypatch.setattr(mods, "MOD_CACHE", tmp_path / "cache")
    unreachable = urllib.error.URLError(OSError(101, "Network is unreachable"))

    def offline():
        raise unreachable

    with pytest.raises(urllib.error.URLError) as raised:
        mods._cached("catalogue.json", 3600, offline)
    assert raised.value is unreachable

    # Fetched once: a later failure gets that copy, however old.
    assert mods._cached("catalogue.json", 0, lambda: {"mods": [1]}) == \
        {"mods": [1]}
    assert mods._cached("catalogue.json", 0, offline) == {"mods": [1]}
