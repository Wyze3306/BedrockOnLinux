"""Multiple-account profile and shortcut regressions."""
# SPDX-License-Identifier: MIT

import json
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import pytest

from bol.log import BolError
from bol.profiles import (
    create_profile,
    current_profile_info,
    current_profile_name,
    delete_profile,
    launcher_executable,
    list_profiles,
    open_profile_window,
    play_launch_command,
    profile_launch_command,
    profile_slug,
    relaunch_with_profile,
    rename_profile,
    require_profile_shortcuts_supported,
    require_shortcuts_supported,
    write_play_shortcut,
    write_profile_shortcut,
)

ROOT = Path(__file__).resolve().parents[1]


def test_profile_shares_large_assets_but_not_account_or_prefix(tmp_path):
    base = tmp_path / "main data"
    profile = create_profile("Player One", base)

    for name in ("games", "proton", "umu", "cache", "xodus-xcurl"):
        link = profile / name
        assert link.is_symlink()
        assert link.resolve(strict=False) == (base / name).resolve()
        assert (base / name).is_dir()
    assert not (profile / "msa").exists()
    assert not (profile / "winegdk-preauth").exists()
    assert not (profile / "compatdata").exists()
    assert not (profile / "settings.json").exists()
    assert profile.stat().st_mode & 0o777 == 0o700


def test_two_profiles_have_distinct_private_roots(tmp_path):
    base = tmp_path / "data"
    one = create_profile("Alice", base)
    two = create_profile("Bob", base)
    assert one != two
    assert one.parent == two.parent
    assert one / "compatdata" != two / "compatdata"
    assert one / "msa" != two / "msa"


def test_profile_creation_is_idempotent(tmp_path):
    first = create_profile("Deck User", tmp_path)
    second = create_profile("Deck User", tmp_path)
    assert first == second
    assert json.loads((first / "profile.json").read_text())["name"] == "Deck User"


def test_profile_creation_restores_a_missing_shared_link(tmp_path):
    # A profile made before a release that shares one more directory only gets
    # that link back because re-creating an existing profile repairs it.
    profile = create_profile("Deck User", tmp_path)
    (profile / "games").unlink()
    create_profile("Deck User", tmp_path)
    assert (profile / "games").is_symlink()
    assert (profile / "games").resolve() == (tmp_path / "games").resolve()


def test_profile_creation_completes_an_interrupted_creation(tmp_path):
    # Metadata is written last, so a crash mid-creation leaves a directory the
    # listing cannot see. Re-creating it must finish the job, not claim the
    # name is taken and strand the user with an invisible profile.
    profile = create_profile("Deck User", tmp_path)
    (profile / "profile.json").unlink()
    assert list_profiles(tmp_path) == []

    assert create_profile("Deck User", tmp_path) == profile
    assert [item["name"] for item in list_profiles(tmp_path)] == ["Deck User"]


def test_distinct_profiles_can_create_shared_targets_concurrently(
        tmp_path, monkeypatch):
    base = tmp_path / "data"
    original_mkdir = Path.mkdir
    games_barrier = threading.Barrier(2)

    def synchronized_mkdir(path, *args, **kwargs):
        if path == base / "games":
            games_barrier.wait(timeout=5)
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", synchronized_mkdir)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(create_profile, name, base)
            for name in ("Alice", "Bob")
        ]
        profiles = [future.result(timeout=5) for future in futures]

    assert {profile.name for profile in profiles} == {"alice", "bob"}
    assert (base / "games").is_dir()
    assert all((profile / "games").resolve() == (base / "games").resolve()
               for profile in profiles)


def test_concurrent_names_with_same_slug_cannot_overwrite_profile(tmp_path):
    base = tmp_path / "data"
    names = ("Foo Bar", "Foo-Bar")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            pool.submit(create_profile, name, base): name
            for name in names
        }

    successes = []
    failures = []
    for future, name in futures.items():
        try:
            successes.append((name, future.result()))
        except BolError as exc:
            failures.append((name, str(exc)))

    assert len(successes) == 1
    assert len(failures) == 1
    winner, profile = successes[0]
    assert profile.name == "foo-bar"
    assert json.loads((profile / "profile.json").read_text())["name"] == winner
    assert "already used" in failures[0][1]


@pytest.mark.parametrize("name", ["", "../escape", "bad/name", "a" * 41])
def test_invalid_profile_name_is_rejected(name):
    with pytest.raises(BolError):
        profile_slug(name)


@pytest.mark.parametrize("folder", [
    "My Games", "a$b", 'say "hi"', "back\\slash", "Games\nExec=touch x",
])
def test_a_profile_shortcut_runs_the_launcher_wherever_it_is(tmp_path,
                                                              folder):
    """The Exec line was quoted but not written as a desktop entry string:
    a '$' or '"' in the launcher's path left an entry nothing could run,
    a backslash an unclosed quote, and a line break a second Exec key."""
    from bol.profiles import _desktop_command, _write_desktop_entry
    launcher = f"/opt/{folder}/bedrock-on-linux"
    profile = "/home/me/.local/share/bedrock-on-linux/profiles/alice"
    entry = _write_desktop_entry(
        tmp_path / "entry.desktop", "Alice", "Play",
        _desktop_command("play", profile_dir=profile, executable=launcher))
    lines = entry.read_text(encoding="utf-8").split("\n")
    execs = [line for line in lines if line.startswith("Exec=")]
    assert len(execs) == 1 and not any(
        line.startswith(("Exec=touch", "x/")) for line in lines)
    assert _desktop_exec_argv(execs[0][len("Exec="):]) == [
        "env", f"BOL_HOME={profile}", launcher, "play"]


def _desktop_exec_argv(value):
    """Exec read back as the Desktop Entry specification reads it: string
    escapes first, then quoted arguments with their own escapes."""
    unescaped, chars = [], iter(value)
    for ch in chars:
        if ch == "\\":
            nxt = next(chars)
            unescaped.append({"s": " ", "n": "\n", "t": "\t", "r": "\r",
                              "\\": "\\"}[nxt])
        else:
            unescaped.append(ch)
    text, argv, current, quoted, i = "".join(unescaped), [], [], False, 0
    while i < len(text):
        ch = text[i]
        if quoted and ch == "\\" and text[i + 1] in '"`$\\':
            current.append(text[i + 1])
            i += 2
            continue
        if ch == '"':
            quoted = not quoted
        elif ch == " " and not quoted:
            if current:
                argv.append("".join(current))
                current = []
        else:
            current.append(ch)
        i += 1
    assert not quoted, "a quote is not closed"
    argv.append("".join(current))
    return [arg.replace("%%", "%") for arg in argv]


def test_profiles_are_listed_from_metadata(tmp_path):
    create_profile("Zeta", tmp_path)
    create_profile("alpha", tmp_path)
    create_profile("Beta", tmp_path)
    items = list_profiles(tmp_path)
    assert [item["name"] for item in items] == ["alpha", "Beta", "Zeta"]
    assert all(Path(item["path"]).is_dir() for item in items)


def test_profile_commands_from_managed_profile_use_sibling_root(tmp_path):
    base = tmp_path / "data"
    alice = create_profile("Alice", base)

    with mock.patch("bol.profiles.DATA", alice):
        bob = create_profile("Bob")
        items = list_profiles()

    assert bob == base / "profiles" / "bob"
    assert not (alice / "profiles").exists()
    assert {item["name"] for item in items} == {"Alice", "Bob"}


def test_bol_home_data_root_remains_profile_base(tmp_path):
    data_root = tmp_path / "direct BOL_HOME"

    with mock.patch("bol.profiles.DATA", data_root):
        profile = create_profile("Alice")
        items = list_profiles()

    assert profile == data_root / "profiles" / "alice"
    assert [item["name"] for item in items] == ["Alice"]


def test_explicit_profile_base_overrides_managed_profile_data(tmp_path):
    current = create_profile("Current", tmp_path / "current")
    explicit = tmp_path / "explicit"

    with mock.patch("bol.profiles.DATA", current):
        profile = create_profile("Other", explicit)

    assert profile == explicit / "profiles" / "other"


def test_shortcut_uses_isolated_bol_home_and_handles_spaces(tmp_path):
    base = tmp_path / "shared data"
    profile = create_profile("Family Two", base)
    apps = tmp_path / "desktop entries"
    launcher = tmp_path / "Bedrock Launcher"
    launcher.write_text("#!/bin/sh\n")

    entry = write_profile_shortcut(
        "Family Two", profile_dir=profile, applications_dir=apps,
        executable=launcher,
    )
    text = entry.read_text()
    assert "Name=BedrockOnLinux — Family Two" in text
    assert f'BOL_HOME="{profile}"' in text
    assert f'"{launcher.resolve()}" gui' in text
    assert "Icon=bedrock-on-linux" in text
    assert entry.stat().st_mode & 0o777 == 0o644


def test_profile_launch_command_is_copyable_for_steam(tmp_path):
    profile = tmp_path / "profile with spaces"
    launcher = tmp_path / "launcher with spaces"
    command = profile_launch_command(profile, launcher)
    assert "BOL_HOME='" in command
    assert "' gui" in command


def test_shortcut_created_inside_appimage_uses_persistent_appimage(tmp_path):
    appimage = tmp_path / "Bedrock On Linux.AppImage"
    appimage.write_bytes(b"AppImage")
    mounted_launcher = tmp_path / ".mount_bol/usr/bin/bedrock-on-linux"
    mounted_launcher.parent.mkdir(parents=True)
    mounted_launcher.write_text("#!/bin/sh\n")

    with mock.patch.dict(
            os.environ, {"APPIMAGE": str(appimage)}, clear=True), \
            mock.patch("bol.profiles.shutil.which",
                       return_value=str(mounted_launcher)):
        assert launcher_executable() == str(appimage.resolve())


def test_fresh_profile_can_run_real_mkdirs_without_dangling_links(tmp_path):
    base = tmp_path / "fresh base"
    profile = create_profile("Fresh", base)
    env = dict(os.environ)
    env.update({
        "BOL_HOME": str(profile),
        "PYTHONPATH": str(ROOT),
    })

    subprocess.run(
        [
            sys.executable,
            "-c",
            "from bol.util import mkdirs; mkdirs()",
        ],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )

    for name in ("games", "proton", "umu", "cache"):
        assert (profile / name).is_dir()


def test_desktop_exec_escapes_literal_percent_field_codes(tmp_path):
    base = tmp_path / "base"
    profile = create_profile("Percent", base)
    launcher = tmp_path / "Bedrock%20Linux.AppImage"
    launcher.write_bytes(b"AppImage")

    entry = write_profile_shortcut(
        "Percent",
        profile_dir=profile,
        applications_dir=tmp_path / "applications",
        executable=launcher,
    )

    assert "Bedrock%%20Linux.AppImage" in entry.read_text()


def test_flatpak_profile_shortcut_is_rejected_before_private_desktop_write(
        tmp_path):
    with pytest.raises(BolError, match="cannot be installed from the Flatpak"):
        require_profile_shortcuts_supported(
            {"FLATPAK_ID": "io.github.wyze3306.BedrockOnLinux"},
            tmp_path / "not-flatpak-info",
        )


def test_play_shortcut_launches_the_game_without_the_launcher_window(
        tmp_path):
    apps = tmp_path / "desktop entries"
    launcher = tmp_path / "Bedrock Launcher"
    launcher.write_text("#!/bin/sh\n")

    entry = write_play_shortcut(
        applications_dir=apps, executable=launcher,
    )

    text = entry.read_text()
    assert entry.name == "bedrock-on-linux-play.desktop"
    assert "Name=Minecraft Bedrock\n" in text
    assert f'Exec="{launcher.resolve()}" play\n' in text
    # The default installation is not profile-scoped.
    assert "BOL_HOME" not in text
    assert "Terminal=false" in text
    assert entry.stat().st_mode & 0o777 == 0o644


def test_play_shortcut_for_a_profile_keeps_its_isolated_home(tmp_path):
    base = tmp_path / "shared data"
    profile = create_profile("Family Two", base)
    apps = tmp_path / "desktop entries"
    launcher = tmp_path / "Bedrock Launcher"
    launcher.write_text("#!/bin/sh\n")

    entry = write_play_shortcut(
        profile_name="Family Two", profile_dir=profile,
        applications_dir=apps, executable=launcher,
    )

    text = entry.read_text()
    assert entry.name == "bedrock-on-linux-play-family-two.desktop"
    assert "Name=Minecraft Bedrock — Family Two\n" in text
    assert f'Exec=env BOL_HOME="{profile}" "{launcher.resolve()}" play\n' \
        in text


def test_play_shortcut_does_not_collide_with_the_launcher_shortcut(tmp_path):
    base = tmp_path / "shared data"
    profile = create_profile("Family Two", base)
    apps = tmp_path / "desktop entries"
    launcher = tmp_path / "launcher"
    launcher.write_text("#!/bin/sh\n")

    windowed = write_profile_shortcut(
        "Family Two", profile_dir=profile, applications_dir=apps,
        executable=launcher,
    )
    direct = write_play_shortcut(
        profile_name="Family Two", profile_dir=profile,
        applications_dir=apps, executable=launcher,
    )

    assert windowed != direct
    assert windowed.read_text().endswith("Categories=Game;\n")
    assert " gui\n" in windowed.read_text()
    assert " play\n" in direct.read_text()


def test_play_launch_command_is_copyable_for_steam(tmp_path):
    launcher = tmp_path / "launcher with spaces"

    assert play_launch_command(executable=launcher).endswith("' play")
    assert play_launch_command(
        tmp_path / "profile with spaces", launcher).startswith("BOL_HOME='")


def test_flatpak_play_shortcut_is_refused_with_a_runnable_alternative(
        tmp_path):
    with pytest.raises(BolError) as refusal:
        require_shortcuts_supported(
            {"FLATPAK_ID": "io.github.wyze3306.BedrockOnLinux"},
            tmp_path / "not-flatpak-info",
        )

    message = str(refusal.value)
    assert "cannot be written from the Flatpak sandbox" in message
    # A refusal with no way forward is what sends users to the issue tracker.
    assert "flatpak run io.github.wyze3306.BedrockOnLinux play" in message


def test_delete_profile_removes_folder_and_shortcuts(tmp_path):
    base = tmp_path / "data"
    profile = create_profile("To Delete", base)
    assert profile.is_dir()
    assert (profile / "games").is_symlink()

    delete_profile("To Delete", base)
    assert not profile.exists()
    assert (base / "games").is_dir()  # Shared assets must remain intact


@pytest.mark.parametrize("held", ["[]", "null", '"alice"', "3"])
def test_a_profile_json_that_is_not_an_object_is_a_damaged_one(tmp_path,
                                                                held):
    """A valid JSON file that is not an object raised AttributeError at its
    first .get(), where a damaged one is said to be unreadable or taken for
    no profile."""
    from bol import profiles
    base = tmp_path / "data"
    folder = base / "profiles" / "alice"
    folder.mkdir(parents=True)
    (folder / "profile.json").write_text(held)
    with pytest.raises(BolError, match="Profile metadata is unreadable"):
        create_profile("Alice", base)
    assert profiles.check_profile_name("Alice", base) == "alice"
    assert list_profiles(base) == []
    with mock.patch.object(profiles, "DATA", folder):
        assert current_profile_info()["slug"] == "default"
        assert profiles.profiles_root() == folder / "profiles"


def test_no_creation_lock_is_left_in_profiles(tmp_path):
    """Every profile ever made left a ".<slug>.create.lock" in profiles/,
    deleted ones too; one left by an older version stays after deletion."""
    base = tmp_path / "data"
    root = create_profile("Alice", base).parent
    create_profile("Bob", base)
    assert sorted(p.name for p in root.iterdir()) == ["alice", "bob"]
    (root / ".bob.create.lock").write_text("")
    delete_profile("Bob", base)
    delete_profile("Alice", base)
    assert list(root.iterdir()) == []


def test_a_creation_waiting_on_the_lock_takes_the_one_in_place(tmp_path):
    """The lock file goes while it is held: one who waited on it holds a
    file no longer there, and must not create alongside the next one."""
    from bol import profiles
    base = tmp_path / "data"
    root = base / "profiles"
    inside = threading.Event()
    release = threading.Event()

    def hold():
        with profiles._creation_lock(root, "alice"):
            inside.set()
            release.wait(timeout=5)

    holder = threading.Thread(target=hold)
    holder.start()
    assert inside.wait(timeout=5)
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(create_profile, "Alice", base)
        threading.Event().wait(0.2)
        assert not waiting.done()
        release.set()
        holder.join(timeout=5)
        assert waiting.result(timeout=5) == root / "alice"
    assert sorted(p.name for p in root.iterdir()) == ["alice"]


def _read_only_world(profile):
    world = (profile / "compatdata" / "pfx" / "drive_c" / "users"
             / "steamuser" / "minecraftWorlds" / "copied")
    (world / "db").mkdir(parents=True)
    (world / "level.dat").write_bytes(b"level")
    (world / "db" / "000001.ldb").write_bytes(b"chunks")
    for folder in (world / "db", world):
        folder.chmod(0o555)
    return world


def test_a_profile_with_a_read_only_folder_is_deleted_whole(tmp_path):
    """A read-only folder in it stopped the deletion half-way on a raw
    "[Errno 13] Permission denied", profile.json already gone: the profile
    left the list while its worlds stayed on the drive."""
    base = tmp_path / "data"
    (base / "games").mkdir(parents=True)
    (base / "games" / "kept").write_text("shared")
    profile = create_profile("Copied World", base)
    _read_only_world(profile)

    assert delete_profile("Copied World", base) is True
    assert not profile.exists()
    assert list_profiles(base) == []
    assert (base / "games" / "kept").read_text() == "shared"


def test_a_profile_folder_linked_from_another_drive_is_deleted(tmp_path):
    """A profile folder moved elsewhere and linked back lost what it held,
    then rmdir() refused the link: the deletion was said to have failed,
    the profile "still listed", when it was gone from the list."""
    base = tmp_path / "data"
    profile = create_profile("Moved", base)
    elsewhere = tmp_path / "other-drive"
    elsewhere.mkdir()
    (elsewhere / "kept").write_text("not the profile's")
    moved = elsewhere / profile.name
    profile.rename(moved)
    profile.symlink_to(moved, target_is_directory=True)
    _read_only_world(profile)

    assert delete_profile("Moved", base) is True
    assert not profile.is_symlink() and not profile.exists()
    assert not moved.exists()
    assert list_profiles(base) == []
    assert (elsewhere / "kept").read_text() == "not the profile's"


def test_a_profile_something_still_holds_stays_listed_to_delete_again(
        tmp_path):
    base = tmp_path / "data"
    profile = create_profile("Held", base)
    (profile / "compatdata").mkdir()
    busy = OSError(16, "Device or resource busy", str(profile / "compatdata"))
    with mock.patch("bol.profiles.shutil.rmtree", side_effect=busy):
        with pytest.raises(BolError) as refusal:
            delete_profile("Held", base)
    message = str(refusal.value)
    assert "was not deleted entirely" in message
    assert "Device or resource busy" in message
    assert "delete it again" in message
    assert [item["name"] for item in list_profiles(base)] == ["Held"]

    assert delete_profile("Held", base) is True
    assert not profile.exists()


def test_rename_profile_renames_folder_and_shortcuts(tmp_path):
    base = tmp_path / "data"
    apps = tmp_path / "applications"
    profile = create_profile("Old Name", base)
    write_profile_shortcut("Old Name", profile_dir=profile, applications_dir=apps)
    write_play_shortcut("Old Name", profile_dir=profile, applications_dir=apps)

    new_profile = rename_profile("Old Name", "New Name", base, applications_dir=apps)
    assert not profile.exists()
    assert new_profile.exists()
    assert new_profile.name == "new-name"

    meta = json.loads((new_profile / "profile.json").read_text(encoding="utf-8"))
    assert meta["name"] == "New Name"
    assert meta["slug"] == "new-name"

    assert not (apps / "bedrock-on-linux-profile-old-name.desktop").exists()
    assert not (apps / "bedrock-on-linux-play-old-name.desktop").exists()
    assert (apps / "bedrock-on-linux-profile-new-name.desktop").exists()
    assert (apps / "bedrock-on-linux-play-new-name.desktop").exists()


def test_create_profile_reserved_default_rejected(tmp_path):
    with pytest.raises(BolError) as err:
        create_profile("Default", tmp_path)
    assert "reserved" in str(err.value)


def test_rename_profile_reserved_default_rejected(tmp_path):
    base = tmp_path / "data"
    create_profile("Player", base)
    with pytest.raises(BolError) as err:
        rename_profile("Player", "Default", base)
    assert "reserved" in str(err.value)


def test_rename_profile_duplicate_name_rejected(tmp_path):
    base = tmp_path / "data"
    create_profile("Alice", base)
    create_profile("Bob", base)
    with pytest.raises(BolError) as err:
        rename_profile("Alice", "Bob", base)
    assert "already exists" in str(err.value)


def test_delete_profile_reserved_default_rejected(tmp_path):
    with pytest.raises(BolError) as err:
        delete_profile("Default", tmp_path)
    assert "cannot be deleted" in str(err.value)


def test_delete_profile_blocked_when_active_processes(tmp_path):
    base = tmp_path / "data"
    profile = create_profile("Active Player", base)
    with mock.patch("bol.profiles.profile_processes", return_value=[12345]):
        with pytest.raises(BolError) as err:
            delete_profile("Active Player", base)
        assert "launcher window(s) are currently open" in str(err.value)
    assert profile.exists()


def test_rename_profile_blocked_when_active_processes(tmp_path):
    base = tmp_path / "data"
    profile = create_profile("Active Player", base)
    with mock.patch("bol.profiles.profile_processes", return_value=[12345]):
        with pytest.raises(BolError) as err:
            rename_profile("Active Player", "New Player", base)
        assert "launcher window(s) are currently open" in str(err.value)
    assert profile.exists()



def test_current_profile_info_on_default_data(tmp_path):
    with mock.patch("bol.profiles.DATA", tmp_path / "default_data"):
        info = current_profile_info()
        assert info["name"] == "Default"
        assert info["slug"] == "default"
        assert info["path"] is None
        assert current_profile_name() == "Default"


def test_current_profile_info_in_managed_profile(tmp_path):
    base = tmp_path / "data"
    alice = create_profile("Alice", base)
    with mock.patch("bol.profiles.DATA", alice):
        info = current_profile_info()
        assert info["name"] == "Alice"
        assert info["slug"] == "alice"
        assert info["path"] == str(alice)
        assert current_profile_name() == "Alice"


def test_relaunch_with_profile_sets_bol_home_and_execs(tmp_path):
    profile = tmp_path / "custom_profile"
    with mock.patch.dict(os.environ, {}, clear=True):
        with mock.patch("os.execv") as mock_execv, \
             mock.patch("bol.profiles.launcher_executable", return_value="/bin/bol"):
            relaunch_with_profile(profile)
            mock_execv.assert_called_once()
            args = mock_execv.call_args[0]
            assert os.environ["BOL_HOME"] == str(profile.resolve())
            assert args[1] == ["/bin/bol", "gui"]

    # When switching to Default with a custom base root (e.g. dev sandbox)
    custom_root = tmp_path / "sandbox"
    with mock.patch.dict(os.environ, {}, clear=True):
        with mock.patch("os.execv") as mock_execv, \
             mock.patch("bol.profiles.launcher_executable", return_value="/bin/bol"):
            relaunch_with_profile(None, base_data=custom_root)
            mock_execv.assert_called_once()
            assert os.environ["BOL_HOME"] == str(custom_root.resolve())


def test_open_profile_window_spawns_process(tmp_path):
    profile = tmp_path / "custom_profile"
    with mock.patch("subprocess.Popen") as mock_popen, \
         mock.patch("bol.profiles.launcher_executable", return_value="/bin/bol"):
        open_profile_window(profile)
        mock_popen.assert_called_once()
        args, kwargs = mock_popen.call_args
        assert args[0] == ["/bin/bol", "gui"]
        assert kwargs["env"]["BOL_HOME"] == str(profile.resolve())
        assert kwargs.get("start_new_session") is True
        assert kwargs.get("stdout") == subprocess.DEVNULL
        assert kwargs.get("stderr") == subprocess.DEVNULL
        assert kwargs.get("stdin") == subprocess.DEVNULL


def test_open_profile_window_with_default_profile(tmp_path):
    custom_root = tmp_path / "sandbox"
    with mock.patch("subprocess.Popen") as mock_popen, \
         mock.patch("bol.profiles.launcher_executable", return_value="/bin/bol"):
        open_profile_window(None, base_data=custom_root)
        mock_popen.assert_called_once()
        args, kwargs = mock_popen.call_args
        assert args[0] == ["/bin/bol", "gui"]
        assert kwargs["env"]["BOL_HOME"] == str(custom_root.resolve())
        assert kwargs.get("start_new_session") is True
        assert kwargs.get("stdout") == subprocess.DEVNULL
        assert kwargs.get("stderr") == subprocess.DEVNULL
        assert kwargs.get("stdin") == subprocess.DEVNULL



def _script(path, first_line):
    path.write_text(first_line + "\nexec true\n")
    path.chmod(0o755)
    return str(path)


def test_a_shell_wrapper_named_like_the_launcher_runs_itself(tmp_path):
    # Guix's wrap-program puts one on PATH; given to Python, it stopped at a
    # SyntaxError and no window opened.
    wrapper = _script(tmp_path / "bedrock-on-linux",
                      "#! /nix/store/abc-bash-5.3/bin/bash -e")
    with mock.patch("subprocess.Popen") as popen, \
            mock.patch("bol.profiles.launcher_executable",
                       return_value=wrapper):
        open_profile_window(tmp_path / "profile")
    assert popen.call_args[0][0] == [wrapper, "gui"]


def test_a_program_named_like_the_launcher_runs_itself(tmp_path):
    # Nix's makeBinaryWrapper; Python reads "source code cannot contain null
    # bytes" out of one.
    wrapper = tmp_path / "bedrock-on-linux"
    wrapper.write_bytes(b"\x7fELF\x02\x01\x01" + bytes(57))
    with mock.patch("subprocess.Popen") as popen, \
            mock.patch("bol.profiles.launcher_executable",
                       return_value=str(wrapper)):
        open_profile_window(tmp_path / "profile")
    assert popen.call_args[0][0] == [str(wrapper), "gui"]


def test_the_python_launcher_script_runs_under_this_interpreter(tmp_path):
    for shebang in ("#!/usr/bin/env python3", "#!/opt/venv/bin/python3.14"):
        script = _script(tmp_path / "bedrock-on-linux", shebang)
        with mock.patch("subprocess.Popen") as popen, \
                mock.patch("bol.profiles.launcher_executable",
                           return_value=script):
            open_profile_window(tmp_path / "profile")
        assert popen.call_args[0][0] == [sys.executable, script, "gui"]


# --profile NAME before the command (#397): a Steam launch option per Steam
# user, each starting its own profile.

def test_a_profile_is_found_by_its_name_in_any_case_or_by_its_folder(tmp_path):
    from bol.profiles import find_profile
    folder = create_profile("Kid One", tmp_path)
    assert find_profile("Kid One", tmp_path) == folder
    assert find_profile("kid one", tmp_path) == folder
    assert find_profile("kid-one", tmp_path) == folder
    assert find_profile("Default", tmp_path) is None
    with pytest.raises(BolError, match="Default, Kid One"):
        find_profile("Kid Two", tmp_path)


def _relaunch(argv, base, orig_argv=None):
    import bol.__main__ as entry
    calls = []
    with mock.patch.object(sys, "orig_argv",
                           orig_argv if orig_argv is not None
                           else [sys.executable, "-m", "bol", *argv[1:]],
                           create=True):
        entry.relaunch_in_profile(
            argv, execve=lambda path, cmd, env: calls.append((path, cmd, env)),
            base_data=base)
    return calls


def test_profile_option_starts_the_command_again_inside_the_profile(tmp_path):
    folder = create_profile("Kid One", tmp_path)
    calls = _relaunch(["bedrock-on-linux", "--profile", "Kid One", "play"],
                      tmp_path)
    assert len(calls) == 1
    path, cmd, env = calls[0]
    assert path == sys.executable
    assert cmd == [sys.executable, "-m", "bol", "play"]
    assert env["BOL_HOME"] == str(folder.resolve())


def test_profile_option_with_an_equals_sign_and_no_command(tmp_path):
    folder = create_profile("Kid One", tmp_path)
    calls = _relaunch(["/apps/bol.AppImage", "--profile=kid-one"], tmp_path,
                      orig_argv=[sys.executable, "-I", "/mnt/app/bol",
                                 "--profile=kid-one"])
    path, cmd, env = calls[0]
    assert cmd == [sys.executable, "-I", "/mnt/app/bol"]
    assert env["BOL_HOME"] == str(folder.resolve())


def test_a_profile_option_after_the_command_is_that_commands_own(tmp_path):
    assert _relaunch(["bedrock-on-linux", "shortcut", "--profile", "X"],
                     tmp_path) == []
    assert _relaunch(["bedrock-on-linux", "play"], tmp_path) == []


def test_an_unknown_profile_is_refused_before_anything_starts(tmp_path, capsys):
    create_profile("Kid One", tmp_path)
    with pytest.raises(SystemExit) as stopped:
        _relaunch(["bedrock-on-linux", "--profile", "Nobody", "play"],
                  tmp_path)
    assert stopped.value.code == 2
    assert "no profile called 'Nobody'" in capsys.readouterr().err


# Names in any language (the rule said "letters" and meant ASCII ones:
# "Élodie 1", "Игрок" and "テスト" were refused). Folders stay ASCII.

@pytest.mark.parametrize("name, folder", [
    ("Élodie 1", "elodie-1"),
    ("Zoë_2", "zoe-2"),
    ("Straße", "strasse"),
    ("Kid One", "kid-one"),         # an ASCII name keeps its folder
    ("Foo.Bar-1", "foo-bar-1"),
])
def test_a_latin_name_with_accents_makes_its_folder_without_them(
        tmp_path, name, folder):
    made = create_profile(name, tmp_path)
    assert made.name == folder
    assert json.loads((made / "profile.json").read_text())["name"] == name
    assert [item["name"] for item in list_profiles(tmp_path)] == [name]


@pytest.mark.parametrize("name", ["Игрок", "テスト", "हिन्दी", "玩家 2"])
def test_a_name_with_no_latin_spelling_gets_a_folder_of_its_own(tmp_path,
                                                               name):
    from bol.profiles import find_profile
    made = create_profile(name, tmp_path)
    assert re.fullmatch(r"([a-z0-9]+-)*[0-9a-f]{8}", made.name), made.name
    assert json.loads((made / "profile.json").read_text())["name"] == name
    assert find_profile(name, tmp_path) == made
    assert profile_slug(name) == made.name


def test_names_with_no_latin_spelling_never_share_a_folder(tmp_path):
    folders = {create_profile(name, tmp_path).name
               for name in ("Игрок", "Враг", "テスト", "Игрок 2", "Враг 2")}
    assert len(folders) == 5
    # Case aside it is the same name, as "bob" is "Bob"'s.
    with pytest.raises(BolError, match="already used by 'Игрок'"):
        create_profile("игрок", tmp_path)


def test_a_name_is_found_whatever_its_case_or_unicode_form(tmp_path):
    from bol.profiles import find_profile
    elodie = create_profile("Élodie 1", tmp_path)
    player = create_profile("Игрок", tmp_path)
    assert find_profile("élodie 1", tmp_path) == elodie
    assert find_profile("Élodie 1", tmp_path) == elodie   # decomposed
    assert find_profile("elodie-1", tmp_path) == elodie
    assert find_profile("ИГРОК", tmp_path) == player
    calls = _relaunch(["bedrock-on-linux", "--profile", "игрок", "play"],
                      tmp_path)
    assert calls and calls[0][2]["BOL_HOME"] == str(player)


def test_a_decomposed_name_is_kept_composed(tmp_path):
    made = create_profile("Élodie", tmp_path)
    assert json.loads((made / "profile.json").read_text())["name"] == \
        "Élodie"
    assert made.name == "elodie"


def test_profiles_in_any_language_are_renamed_and_deleted(tmp_path):
    from bol.profiles import find_profile
    apps = tmp_path / "apps"
    create_profile("Игрок", tmp_path)
    moved = rename_profile("Игрок", "テスト", tmp_path, applications_dir=apps)
    assert find_profile("テスト", tmp_path) == moved
    assert not (tmp_path / "profiles" / profile_slug("Игрок")).exists()
    assert delete_profile("テスト", tmp_path, applications_dir=apps)
    assert list_profiles(tmp_path) == []


def test_a_shortcut_names_the_profile_but_runs_its_ascii_folder(tmp_path):
    apps = tmp_path / "apps"
    folder = create_profile("Игрок", tmp_path)
    entry = write_profile_shortcut("Игрок", profile_dir=folder,
                                   applications_dir=apps,
                                   executable="/usr/bin/bedrock-on-linux")
    assert entry.name.isascii()
    text = entry.read_text(encoding="utf-8")
    from bol.config import PRETTY
    assert f"Name={PRETTY} — Игрок\n" in text
    exec_line = next(line for line in text.splitlines()
                     if line.startswith("Exec="))
    assert str(folder) in exec_line and "Игрок" not in exec_line
    play = write_play_shortcut(profile_name="Игрок", profile_dir=folder,
                               applications_dir=apps,
                               executable="/usr/bin/bedrock-on-linux")
    assert play.name.isascii() and folder.name in play.name


@pytest.mark.parametrize("name", [
    "a..b", "-dash", "_under", "😀 smile", "tab\tname", 'quote"name',
    "$HOME", "100%", "semi;colon", "new\nline", "é" * 41,
])
def test_what_is_not_a_letter_digit_or_the_four_marks_is_refused(name):
    with pytest.raises(BolError):
        profile_slug(name)


@pytest.mark.parametrize("name, reason", [
    (".minecraft", "starts with a letter or a number"),
    ("-me-", "starts with a letter or a number"),
    ("_under", "starts with a letter or a number"),
    ("a..b", "two dots in a row"),
    ("bad/name", "'/' cannot be in a profile name"),
    ("😀 smile", "'😀' cannot be in a profile name"),
    ("new\nline", "A line break cannot be"),
    ("tab\tname", "A tab cannot be"),
    ("no\u200bspace", "U+200B cannot be"),
    ("a" * 41, "at most 40 characters"),
])
def test_a_refused_name_says_which_rule_it_breaks(name, reason):
    """One sentence for every rule told someone who typed ".minecraft" to
    use only letters, numbers, '.', '_' or '-', which they had done."""
    with pytest.raises(BolError) as caught:
        profile_slug(name)
    assert reason in str(caught.value)


def test_the_dialog_check_refuses_what_create_and_rename_refuse(tmp_path):
    from bol.profiles import check_profile_name
    create_profile("Élodie", tmp_path)
    create_profile("Bob", tmp_path)
    with pytest.raises(BolError, match="letters"):
        check_profile_name("bad/name", tmp_path)
    with pytest.raises(BolError, match="reserved"):
        check_profile_name("default", tmp_path)
    with pytest.raises(BolError, match="already used by 'Élodie'"):
        check_profile_name("Elodie", tmp_path)
    assert check_profile_name("Élodie", tmp_path) == "elodie"   # repairs
    assert check_profile_name("Игрок", tmp_path)
    with pytest.raises(BolError, match="already exists"):
        check_profile_name("bob", tmp_path, renaming="Élodie")
    assert check_profile_name("ÉLODIE", tmp_path, renaming="Élodie")
