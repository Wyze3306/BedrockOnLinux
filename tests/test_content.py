"""Launcher-side Minecraft content import regressions."""
# SPDX-License-Identifier: MIT

import json
import os
import zipfile
from unittest import mock

import pytest

from bol import content
from bol.log import BolError

_USERS_RELATIVE = (
    "drive_c/users/steamuser/AppData/Roaming/Minecraft Bedrock/Users"
)


def _signed_in(prefix, account="15576315838024289709", played=None):
    """A prefix in which the game has run once signed in as *account*.

    Returns that account's com.mojang folder — the one the game reads its
    own worlds, templates and skins from.
    """
    base = prefix / _USERS_RELATIVE / account / "games" / "com.mojang"
    options = base / "minecraftpe" / "options.txt"
    options.parent.mkdir(parents=True, exist_ok=True)
    options.write_text("gfx_viewdistance:96\n")
    if played is not None:
        os.utime(options, (played, played))
    return base


def _archive(path, manifest, *members):
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest))
        for member in members:
            package.writestr(member, "")
    return path


def _template(path, name="Aether Legends"):
    """A .mctemplate archive, laid out the way the game exports one."""
    return _archive(path, {
        "format_version": 2,
        "header": {
            "name": name,
            "description": "test",
            "uuid": "0f2f1cbe-2b06-4f5a-9d33-6cf1cd1b21c0",
            "version": [1, 0, 0],
            "base_game_version": [1, 21, 0],
        },
        "modules": [{
            "type": "world_template",
            "uuid": "5d5f4e33-9f0f-4c6b-8e39-1f1f8f2c5c88",
            "version": [1, 0, 0],
        }],
    }, "level.dat", "levelname.txt", "db/CURRENT")


def test_mcskin_archive_is_installed_as_a_skin_pack(tmp_path):
    archive = tmp_path / "example.mcskin"
    manifest = {
        "format_version": 2,
        "header": {
            "name": "Example Skin",
            "description": "test",
            "uuid": "a598d32f-af25-4baa-8e03-b0115d761709",
            "version": [1, 0, 0],
            "min_engine_version": [1, 20, 0],
        },
        "modules": [{
            "type": "skin_pack",
            "uuid": "db908a93-7055-46a6-b716-7d4b6f6fa334",
            "version": [1, 0, 0],
        }],
    }
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps(manifest))
        package.writestr("skins.json", "{}")

    prefix = tmp_path / "prefix"
    result = content.import_content(archive, prefix=prefix)

    destination = (
        content._mojang_dir(prefix) / "skin_packs" / "Example Skin"
    )
    assert result == ["skin pack: Example Skin"]
    assert json.loads((destination / "manifest.json").read_text()) == manifest


def test_world_template_is_imported_for_the_signed_in_account(tmp_path):
    """#188: a template under Users/Shared is invisible to a signed-in game.

    The game reads templates only from the folder of the account it is
    signed in as, so importing into the shared folder left the player with a
    template list holding nothing but their Marketplace purchases.
    """
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    archive = _template(tmp_path / "Aether Legends.mctemplate")

    result = content.import_content(archive, prefix=prefix)

    assert result == ["world template: Aether Legends"]
    assert (account / "world_templates" / "Aether Legends"
            / "manifest.json").is_file()
    assert not (content._mojang_dir(prefix) / "world_templates").exists()


def test_world_is_imported_for_the_signed_in_account(tmp_path):
    """Worlds are per-account for the same reason templates are."""
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    archive = _template(tmp_path / "One Block.mcworld", name="One Block")

    result = content.import_content(archive, prefix=prefix)

    assert result == ["world: One Block"]
    assert (account / "minecraftWorlds" / "One Block" / "level.dat").is_file()
    assert not (content._mojang_dir(prefix) / "minecraftWorlds").exists()


def test_packs_stay_in_the_folder_shared_between_accounts(tmp_path):
    """Packs are not per-account: the game reads them from Users/Shared."""
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    archive = _archive(tmp_path / "example.mcpack", {
        "format_version": 2,
        "header": {
            "name": "Example Pack",
            "description": "test",
            "uuid": "0cbbb1a2-27fd-45f4-a1de-2a1f43dcb6f2",
            "version": [1, 0, 0],
        },
        "modules": [{
            "type": "resources",
            "uuid": "9a4b4a41-1f8f-4a1e-9e30-8f26a3b19d21",
            "version": [1, 0, 0],
        }],
    }, "pack_icon.png")

    result = content.import_content(archive, prefix=prefix)

    assert result == ["resource pack: Example Pack"]
    assert (content._mojang_dir(prefix) / "resource_packs" / "Example Pack"
            / "manifest.json").is_file()
    assert not (account / "resource_packs").exists()


def test_import_falls_back_to_shared_before_the_first_launch(tmp_path):
    """With no account folder yet there is nothing to prefer over Shared."""
    prefix = tmp_path / "prefix"
    archive = _template(tmp_path / "Aether Legends.mctemplate")

    content.import_content(archive, prefix=prefix)

    assert (content._mojang_dir(prefix) / "world_templates" / "Aether Legends"
            / "manifest.json").is_file()


def test_content_left_in_the_shared_folder_is_reported(tmp_path, capsys):
    """An install that imported before this fix still has the old copies."""
    prefix = tmp_path / "prefix"
    _signed_in(prefix)
    stranded = content._mojang_dir(prefix) / "world_templates" / "Old Import"
    stranded.mkdir(parents=True)
    archive = _template(tmp_path / "Aether Legends.mctemplate")

    content.import_content(archive, prefix=prefix)

    assert "Old Import" in capsys.readouterr().out
    assert stranded.is_dir()


def test_the_account_that_played_last_gets_the_import(tmp_path):
    """Several accounts can share a prefix; only one of them is playing."""
    prefix = tmp_path / "prefix"
    stale = _signed_in(prefix, "11111111111111111111", played=1_000_000)
    current = _signed_in(prefix, "22222222222222222222", played=2_000_000)
    archive = _template(tmp_path / "Aether Legends.mctemplate")

    content.import_content(archive, prefix=prefix)

    assert (current / "world_templates" / "Aether Legends"
            / "manifest.json").is_file()
    assert not (stale / "world_templates").exists()


def test_preview_imports_into_its_own_shared_folder(tmp_path):

    from bol import perfcheck
    with mock.patch.object(perfcheck, "_launched_edition",
                           return_value="preview"):
        folder = content._mojang_dir(tmp_path)
    assert "/Minecraft Bedrock Preview/Users/Shared/" in str(folder)
    with mock.patch.object(perfcheck, "_launched_edition", return_value=None):
        assert "/Minecraft Bedrock/Users/Shared/" in str(
            content._mojang_dir(tmp_path))


def test_an_empty_name_imports_nothing_from_the_current_folder(
        tmp_path, monkeypatch):
    """Path("") is the current folder: `import ""` (an empty variable in a
    script) copied all of it into the game, from the home folder the whole
    of it, and imported whatever pack it held."""
    here = tmp_path / "home"
    (here / "Documents" / "Some Pack").mkdir(parents=True)
    (here / "Documents" / "Some Pack" / "manifest.json").write_text(
        json.dumps(_pack_manifest("Some Pack", "resources")))
    monkeypatch.chdir(here)
    prefix = tmp_path / "prefix"

    for name in ("", "  "):
        with pytest.raises(BolError, match="empty"):
            content.import_content(name, prefix=prefix)

    assert not (content._mojang_dir(prefix) / "resource_packs").exists()


def _pack_manifest(name, module_type):
    return {
        "format_version": 2,
        "header": {"name": name, "description": "test",
                   "uuid": "11111111-2222-3333-4444-%012d" % len(name),
                   "version": [1, 0, 0]},
        "modules": [{"type": module_type,
                     "uuid": "55555555-6666-7777-8888-%012d" % len(name),
                     "version": [1, 0, 0]}],
    }


_WRITTEN_AS = ("byte order mark", "comments", "last comma",
               "line break in a text")


def _as_authors_write_them(manifest):
    """The same manifest in the forms the game reads and json refuses."""
    text = json.dumps(manifest, indent=1)
    first, rest = text.split("\n", 1)
    return {
        "byte order mark": b"\xef\xbb\xbf" + text.encode(),
        "comments": (first + "\n// see https://example.com/ // twice\n"
                     + rest.replace('"modules"', '/* what it\nis */ "modules"')
                     ).encode(),
        "last comma": (text[:-1].rstrip() + ",\n}").encode(),
        "line break in a text": text.replace(
            '"test"', '"two\nlines, }"').encode(),
    }


@pytest.mark.parametrize("form", _WRITTEN_AS)
def test_a_behaviour_pack_is_told_however_its_manifest_is_written(
        form, tmp_path):
    """It was installed as a resource pack, under the archive's name: Python
    refuses what the game reads, and a pack nothing is known of went there."""
    prefix = tmp_path / "pfx"
    source = tmp_path / "download.mcpack"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("manifest.json", _as_authors_write_them(
            _pack_manifest("http://pack", "data"))[form])
    with mock.patch.object(content, "_mc_running", return_value=False):
        assert content.import_content(source, prefix) == [
            "behavior pack: http_pack"]
    assert (prefix / content.COM_MOJANG_REL / "behavior_packs" / "http_pack"
            / "manifest.json").is_file()


@pytest.mark.parametrize("form", _WRITTEN_AS)
def test_a_template_is_told_however_its_manifest_is_written(form, tmp_path):
    prefix = tmp_path / "pfx"
    source = tmp_path / "Map.zip"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("level.dat", b"world")
        archive.writestr("manifest.json", _as_authors_write_them(
            _pack_manifest("Map", "world_template"))[form])
    destinations = []
    with mock.patch.object(content, "_mc_running", return_value=False):
        content.import_content(source, prefix, destinations)
    assert [d.parent.name for d in destinations] == ["world_templates"]


@pytest.mark.parametrize("text", ["", "[]", "null", "{", '{"a": }'])
def test_a_manifest_that_is_none_is_none(text, tmp_path):
    (tmp_path / "manifest.json").write_text(text)
    assert content.read_manifest(tmp_path / "manifest.json") is None
    assert content.read_manifest(tmp_path / "absent.json") is None


def test_an_addon_made_of_mcpack_files_installs_each_pack(tmp_path):
    """A .mcaddon is a zip of .mcpack files, not of the packs' folders."""
    prefix = tmp_path / "prefix"
    bp = _archive(tmp_path / "Thing_BP.mcpack",
                  _pack_manifest("Thing BP", "data"))
    rp = _archive(tmp_path / "Thing_RP.mcpack",
                  _pack_manifest("Thing RP", "resources"))
    addon = tmp_path / "Thing.mcaddon"
    with zipfile.ZipFile(addon, "w") as package:
        package.write(bp, "Thing_BP.mcpack")
        package.write(rp, "Thing_RP.mcpack")
    destinations = []

    result = content.import_content(addon, prefix=prefix,
                                    destinations=destinations)

    shared = content._mojang_dir(prefix)
    assert sorted(result) == ["behavior pack: Thing BP",
                              "resource pack: Thing RP"]
    assert (shared / "behavior_packs" / "Thing BP" / "manifest.json").is_file()
    assert (shared / "resource_packs" / "Thing RP" / "manifest.json").is_file()
    assert sorted(p.name for p in destinations) == ["Thing BP", "Thing RP"]


def test_a_world_bundled_in_an_addon_is_imported_as_a_world(tmp_path):
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    world = _template(tmp_path / "Arena.mcworld", name="Arena")
    pack = _archive(tmp_path / "Arena_BP.mcpack",
                    _pack_manifest("Arena BP", "data"))
    addon = tmp_path / "Arena.mcaddon"
    with zipfile.ZipFile(addon, "w") as package:
        package.write(world, "Arena.mcworld")
        package.write(pack, "Arena_BP.mcpack")

    result = content.import_content(addon, prefix=prefix)

    assert "world: Arena" in result
    assert "behavior pack: Arena BP" in result
    assert (account / "minecraftWorlds" / "Arena" / "level.dat").is_file()


def test_a_world_zipped_inside_its_own_folder_is_lifted_out(tmp_path):
    """The game only lists a world whose level.dat is at the top."""
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    archive = tmp_path / "Castle.mcworld"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("Castle Map/level.dat", "")
        package.writestr("Castle Map/levelname.txt", "Castle")
        package.writestr("Castle Map/db/CURRENT", "")

    content.import_content(archive, prefix=prefix)

    world = account / "minecraftWorlds" / "Castle"
    assert (world / "level.dat").is_file()
    assert (world / "db" / "CURRENT").is_file()
    assert not (world / "Castle Map").exists()


def test_colour_codes_do_not_end_up_in_folder_names(tmp_path):
    prefix = tmp_path / "prefix"
    archive = _archive(tmp_path / "x.mcpack",
                       _pack_manifest("§cPart §bII §lTools", "data"))

    result = content.import_content(archive, prefix=prefix)

    assert result == ["behavior pack: Part II Tools"]


def test_a_pack_named_through_its_translations_gets_its_real_name(tmp_path):
    prefix = tmp_path / "prefix"
    archive = tmp_path / "t.mcpack"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("manifest.json", json.dumps(
            _pack_manifest("pack.name", "resources")))
        package.writestr("texts/en_US.lang",
                         "pack.name=Primal Tamers\t#\npack.description=x\n")

    result = content.import_content(archive, prefix=prefix)

    assert result == ["resource pack: Primal Tamers"]


def _world_zip(path, folder="", extra=()):
    with zipfile.ZipFile(path, "w") as package:
        package.writestr(folder + "level.dat", "")
        package.writestr(folder + "levelname.txt", "Fish")
        package.writestr(folder + "db/CURRENT", "")
        for member in extra:
            package.writestr(folder + member, "{}")
    return path


def test_a_web_page_saved_as_mcworld_is_named_for_what_it_is(tmp_path):
    prefix = tmp_path / "prefix"
    page = tmp_path / "LE FISH (24).mcworld"
    page.write_text("<!DOCTYPE html><html><head><title>Download</title>")

    with pytest.raises(BolError, match="web page"):
        content.import_content(page, prefix=prefix)


def test_a_download_cut_short_is_named_for_what_it_is(tmp_path):
    prefix = tmp_path / "prefix"
    whole = _world_zip(tmp_path / "whole.mcworld").read_bytes()
    cut = tmp_path / "cut.mcworld"
    # Inside the last file: cut inside the list that follows the files, a
    # world would still be whole, and is imported (tests/test_ziparchive.py).
    cut.write_bytes(whole[:whole.index(b"PK\x01\x02") - 3])
    empty = tmp_path / "empty.mcpack"
    empty.write_bytes(b"")

    with pytest.raises(BolError, match="cut short"):
        content.import_content(cut, prefix=prefix)
    with pytest.raises(BolError, match="empty"):
        content.import_content(empty, prefix=prefix)


def test_a_zip_with_data_after_its_end_is_still_imported(tmp_path):
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    padded = tmp_path / "Padded.mcworld"
    padded.write_bytes(_world_zip(tmp_path / "w.zip").read_bytes()
                       + b"\0" * 200_000)
    assert not zipfile.is_zipfile(padded)

    assert content.import_content(padded, prefix=prefix) == ["world: Padded"]
    assert (account / "minecraftWorlds" / "Padded" / "level.dat").is_file()


def test_a_world_in_a_plain_zip_is_imported_as_a_world(tmp_path):
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    archive = _world_zip(tmp_path / "Lava Fishing.zip", folder="Lava/",
                         extra=["behavior_packs/bp/manifest.json"])

    result = content.import_content(archive, prefix=prefix)

    # The world's own packs stay inside it: no separate behaviour pack.
    assert result == ["world: Lava Fishing"]
    world = account / "minecraftWorlds" / "Lava Fishing"
    assert (world / "behavior_packs" / "bp" / "manifest.json").is_file()


def test_an_unpacked_folder_is_imported(tmp_path):
    prefix = tmp_path / "prefix"
    account = _signed_in(prefix)
    world = tmp_path / "My Map"
    (world / "db").mkdir(parents=True)
    (world / "level.dat").write_bytes(b"")
    pack = tmp_path / "Cool Pack"
    pack.mkdir()
    (pack / "manifest.json").write_text(json.dumps(
        _pack_manifest("Cool Pack", "resources")))

    assert content.import_content(world, prefix=prefix) == ["world: My Map"]
    assert content.import_content(pack, prefix=prefix) == \
        ["resource pack: Cool Pack"]
    assert (account / "minecraftWorlds" / "My Map" / "level.dat").is_file()
    # The original folders are copied, not moved.
    assert (world / "level.dat").is_file() and (pack / "manifest.json").is_file()


def test_a_folder_with_no_pack_or_world_is_refused_before_it_is_copied(
        tmp_path):
    """A folder was copied whole before it was looked at: dropping the
    Downloads folder copied all of it into the game's folder, only to say
    it held no pack or world."""
    prefix = tmp_path / "prefix"
    downloads = tmp_path / "Downloads"
    (downloads / "Photos").mkdir(parents=True)
    (downloads / "Photos" / "beach.jpg").write_bytes(b"\xff\xd8" * 1000)
    (downloads / "film.mkv").write_bytes(b"\x1a\x45" * 1000)
    with zipfile.ZipFile(downloads / "invoices.zip", "w") as package:
        package.writestr("2026/march.pdf", b"%PDF")

    with mock.patch.object(content.shutil, "copytree") as copied, \
            pytest.raises(BolError, match="holds no Minecraft pack or world"):
        content.import_content(downloads, prefix=prefix)
    copied.assert_not_called()

    (downloads / "mods").mkdir()
    (downloads / "mods" / "sodium.jar").write_bytes(b"PK")
    with mock.patch.object(content.shutil, "copytree") as copied, \
            pytest.raises(BolError, match="Java Edition mods"):
        content.import_content(downloads, prefix=prefix)
    copied.assert_not_called()


def test_a_folder_holding_a_pack_archive_is_still_imported(tmp_path):
    prefix = tmp_path / "prefix"
    _signed_in(prefix)
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    (downloads / "notes.txt").write_text("hello")
    with zipfile.ZipFile(downloads / "Cool Pack.mcpack", "w") as package:
        package.writestr("manifest.json", json.dumps(
            _pack_manifest("Cool Pack", "resources")))

    assert content.import_content(downloads, prefix=prefix) == \
        ["resource pack: Cool Pack"]


def test_something_that_is_no_minecraft_content_says_where_to_look(tmp_path):
    prefix = tmp_path / "prefix"
    archive = tmp_path / "sodium.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("fabric.mod.json", "{}")

    with pytest.raises(BolError, match="no manifest.json"):
        content.import_content(archive, prefix=prefix)


def test_java_edition_mods_are_named_as_such(tmp_path):
    archive = tmp_path / "Lava Fishing-EXTRACT_ME.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("lavafishing-1.21.1-all.jar", "PK")

    with pytest.raises(BolError, match="Java Edition"):
        content.import_content(archive, prefix=tmp_path / "prefix")


def test_a_levilamina_mod_or_a_dll_is_sent_to_the_mods_page(tmp_path):
    prefix = tmp_path / "prefix"
    archive = tmp_path / "LeviOptimize.zip"
    with zipfile.ZipFile(archive, "w") as package:
        package.writestr("LeviOptimize/manifest.json", json.dumps(
            {"name": "LeviOptimize", "entry": "LeviOptimize.dll",
             "type": "native"}))
        package.writestr("LeviOptimize/LeviOptimize.dll", "MZ")
    dll = tmp_path / "client.mcpack"
    dll.write_bytes(b"MZ\x90\x00" + b"\0" * 100)

    with pytest.raises(BolError, match="LeviLamina mod"):
        content.import_content(archive, prefix=prefix)
    with pytest.raises(BolError, match="Windows program"):
        content.import_content(dll, prefix=prefix)
    # Nothing landed among the packs.
    assert not (content._mojang_dir(prefix) / "resource_packs").exists()


# ------------------------------------------------------------ tar archives

_PACK_MANIFEST = json.dumps({
    "format_version": 2,
    "header": {"name": "Tarred", "uuid": "11111111-2222-3333-4444-555555555555",
               "version": [1, 0, 0]},
    "modules": [{"type": "resources",
                 "uuid": "11111111-2222-3333-4444-666666666666",
                 "version": [1, 0, 0]}],
}).encode()


def _tar(path, members, mode="w"):
    """A tar of (name, data or (type, link)) members."""
    import io  # noqa: PLC0415
    import tarfile  # noqa: PLC0415
    with tarfile.open(path, mode) as archive:
        for name, data in members:
            member = tarfile.TarInfo(name)
            member.mode = 0o644
            if isinstance(data, tuple):
                member.type, member.linkname = data
                archive.addfile(member)
            else:
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
    return path


def test_a_tar_pack_imports(tmp_path):
    import tarfile  # noqa: PLC0415
    archive = _tar(tmp_path / "pack.tar.gz", [
        ("Tarred/manifest.json", _PACK_MANIFEST),
        ("Tarred/textures/a.png", b"png"),
        ("Tarred/textures/same.png", (tarfile.LNKTYPE,
                                      "Tarred/textures/a.png")),
    ], mode="w:gz")
    prefix = tmp_path / "prefix"
    assert content.import_content(archive, prefix=prefix) == \
        ["resource pack: Tarred"]


@pytest.mark.parametrize("member", [
    "../../outside/pwned",
    "/tmp/outside/pwned",
    ("symlink", "pack/ln"),
    ("hardlink", "pack/stolen"),
], ids=["dotdot", "absolute", "symlink", "hardlink"])
def test_a_tar_member_leading_outside_is_refused_in_a_sentence(
        tmp_path, member):
    """The system's tar refused them, and the import said only its last
    line, in the player's language: "Exiting with failure status due to
    previous errors"."""
    import tarfile  # noqa: PLC0415
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("kept")
    members = [("pack/manifest.json", _PACK_MANIFEST)]
    if member == ("symlink", "pack/ln"):
        members += [("pack/ln", (tarfile.SYMTYPE, str(outside))),
                    ("pack/ln/pwned", b"x")]
        name = "pack/ln"
    elif member == ("hardlink", "pack/stolen"):
        members += [("pack/stolen", (tarfile.LNKTYPE, str(secret)))]
        name = "pack/stolen"
    else:
        members += [(member, b"x")]
        name = member
    archive = _tar(tmp_path / "evil.tar", members)
    prefix = tmp_path / "prefix"
    with pytest.raises(BolError) as raised:
        content.import_content(archive, prefix=prefix)
    assert str(raised.value) == (
        f"evil.tar was not imported: “{name}” in it points outside its "
        "folder, which Minecraft content never does. Get it again from "
        "where it is published.")
    assert list(outside.iterdir()) == []
    assert not list(content._mojang_dir(prefix).iterdir())


def test_a_tar_cut_short_is_said_in_a_sentence(tmp_path):
    whole = _tar(tmp_path / "whole.tar", [
        ("pack/manifest.json", _PACK_MANIFEST),
        ("pack/big.bin", os.urandom(40_000)),
    ]).read_bytes()
    archive = tmp_path / "cut.tar"
    archive.write_bytes(whole[:20_000])
    with pytest.raises(BolError, match=r"^cut\.tar could not be read as a "
                                       r"tar archive: it is cut short"):
        content.import_content(archive, prefix=tmp_path / "prefix")


def test_a_folder_import_leaves_out_what_its_links_reach(tmp_path):
    """A link in a picked folder to the home folder copied all of it into
    the game; one to its own folder never ended."""
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "Other").mkdir(parents=True)
    (elsewhere / "Other" / "manifest.json").write_bytes(_PACK_MANIFEST)
    picked = tmp_path / "Tarred"
    picked.mkdir()
    (picked / "manifest.json").write_bytes(_PACK_MANIFEST)
    (picked / "home").symlink_to(elsewhere)
    (picked / "loop").symlink_to(".")
    prefix = tmp_path / "prefix"
    assert content.import_content(picked, prefix=prefix) == \
        ["resource pack: Tarred"]
    imported = content._content_dir("resource_packs", prefix) / \
        "resource_packs" / "Tarred"
    assert sorted(p.name for p in imported.iterdir()) == ["manifest.json"]


@pytest.mark.parametrize("stderr, said", [
    (b"\n\nBreak signaled\n",
     None),
    (b"ERROR: Data Error in encrypted file. Wrong password? : pack/blob.bin\n",
     "pack.7z is locked with a password: get it again from where it is "
     "published, as a file that opens without one."),
    (b"ERROR: pack.7z\nCannot open encrypted archive. Wrong password?\n\n",
     "pack.7z is locked with a password"),
    (b"ERROR: pack.7z\npack.7z\nOpen ERROR: Cannot open the file as [7z] "
     b"archive\n\n\nERRORS:\nUnexpected end of archive\n",
     "pack.7z could not be read as a 7-Zip archive: it is cut short or "
     "damaged. Download it again."),
    (b"ERROR: CRC Failed : pack/blob.bin\n",
     "pack.7z is damaged: some of its files do not unpack as they were "
     "packed. Download it again."),
    (b"ERROR: No space left on device : pack/blob.bin\n",
     "pack.7z was not imported: the drive holding Minecraft's data is full."),
    (b"ERROR: Unsupported Method : pack/blob.bin\n",
     "pack.7z uses a compression 7z cannot unpack on this computer"),
])
def test_a_7z_that_cannot_be_unpacked_is_said_in_a_sentence(tmp_path, stderr,
                                                             said):
    """The last line 7-Zip wrote was the message: "Unexpected end of
    archive", "ERROR: CRC Failed : pack/blob.bin", and "Break signaled" for
    a locked archive, which asked for a password nobody could type."""
    import subprocess
    src = tmp_path / "pack.7z"
    src.write_bytes(b"7z\xbc\xaf\x27\x1c")
    dest = tmp_path / "out"
    dest.mkdir()
    calls = []

    def run(argv, **_kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 2, b"", stderr)

    def which(name):
        return "/usr/bin/7z" if name == "7z" else None

    with mock.patch.object(content.shutil, "which", which), \
            mock.patch.object(content.subprocess, "run", run), \
            pytest.raises(BolError) as raised:
        content._extract_with_tool(src, "7-Zip", dest)
    # Never asked for a password on a terminal there is none of.
    assert "-p" in calls[0]
    if said is not None:
        assert str(raised.value).startswith(said)
    assert "Break signaled" not in str(raised.value) or said is None


def test_a_colon_in_a_name_follows_the_mods_rule(tmp_path):
    """The content importer took "C:/Users/x/pack/..." and wrote it under a
    "C:" folder, where mods refused the same name; and mods refused a ":"
    inside a name that the content importer took. One rule for both: a
    drive starts an absolute path, as "/" does; any other ":" is a
    character."""
    manifest = _PACK_MANIFEST
    drive = tmp_path / "drive.zip"
    with zipfile.ZipFile(drive, "w") as archive:
        archive.writestr("C:/Users/x/pack/manifest.json", manifest)
    prefix = tmp_path / "prefix"
    with pytest.raises(BolError) as raised:
        content.import_content(drive, prefix=prefix)
    assert str(raised.value) == (
        "drive.zip was not imported: “C:/Users/x/pack/manifest.json” in it "
        "points outside its folder, which Minecraft content never does. Get "
        "it again from where it is published.")
    inside = tmp_path / "inside.mcpack"
    with zipfile.ZipFile(inside, "w") as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr("notes:v2.txt", "kept")
    content.import_content(inside, prefix=prefix)
    assert [p.name for p in content._mojang_dir(prefix).rglob("notes*")] \
        == ["notes:v2.txt"]


def _leftovers(folder):
    """A working folder of a launcher killed half-way (unlocked, old), and
    one another launcher is still filling (locked by a live process)."""
    import os
    import subprocess
    import sys
    import time
    dead = folder / ".bol-import-k1ll3d"
    (dead / "content" / "db").mkdir(parents=True)
    (dead / "content" / "db" / "000001.ldb").write_bytes(b"x" * 4096)
    (dead / ".in-use").write_bytes(b"")
    live = folder / ".bol-import-l1ve"
    (live / "content").mkdir(parents=True)
    (live / ".in-use").write_bytes(b"")
    old = time.time() - 600
    for path in (dead, live):
        os.utime(path, (old, old))
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import fcntl, os, time\n"
         f"fd = os.open({str(live / '.in-use')!r}, os.O_RDWR)\n"
         "fcntl.flock(fd, fcntl.LOCK_EX)\n"
         "print('held', flush=True)\n"
         "time.sleep(60)\n"],
        stdout=subprocess.PIPE, text=True)
    assert holder.stdout.readline().strip() == "held"
    return dead, live, holder


def test_an_import_a_killed_launcher_left_goes_and_a_live_one_stays(
        tmp_path):
    """An import killed half-way left its copy, a world of gigabytes say,
    in a hidden folder of com.mojang for good."""
    prefix = tmp_path / "prefix"
    base = content._mojang_dir(prefix)
    base.mkdir(parents=True)
    dead, live, holder = _leftovers(base)
    pack = tmp_path / "pack.mcpack"
    with zipfile.ZipFile(pack, "w") as archive:
        archive.writestr("manifest.json", _PACK_MANIFEST)
    try:
        content.import_content(pack, prefix=prefix)
    finally:
        holder.kill()
        holder.wait()
    assert not dead.exists()
    assert live.is_dir()
    assert not [p for p in base.iterdir() if p.name.startswith(".bol-import")
                and p != live]
