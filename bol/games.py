"""bol.games — Minecraft edition listing, installation and selection."""
# SPDX-License-Identifier: MIT

import filecmp
import json
import os
import re
import shutil
import time
from pathlib import Path

from . import javaedition, uwp, wustore, xodus
from .config import CACHE, CONTENT, GAMES
from .log import BolError, Cancelled, die, info, ok, warn
from .neterrors import unreachable
from .util import format_display_version, load_settings, save_settings

_INSTALL_METADATA = ".bedrock-on-linux-install.json"
# Beside it from the moment an install of the build starts until its record
# is written: a folder that carries it is not a complete build, whatever it
# holds by then (#524). See unfinished_install().
_UNFINISHED_INSTALL = ".bedrock-on-linux-unfinished.json"


def prune_legacy_game_archives(cache=None):
    """Delete the Minecraft archives launchers before 2.1 kept in the cache.

    Until Minecraft came from Microsoft through Xodus, every version was
    downloaded as a zip of well over a gigabyte -- "Microsoft.MinecraftUWP_
    1.26.4403.0_x64__8wekyb3d8bbwe.zip" -- and kept in the cache once it was
    extracted. Nothing has read one since, and nothing removed them either,
    so an install that followed a few versions carried gigabytes of them
    (#289). Returns the bytes freed.
    """
    folder = Path(cache or CACHE)
    try:
        candidates = sorted(folder.iterdir())
    except OSError:
        return 0
    removed = freed = 0
    for path in candidates:
        name = path.name.lower()
        if "minecraft" not in name or not name.endswith((".zip", ".zip.part")):
            continue
        try:
            if path.is_symlink() or not path.is_file():
                continue
            size = path.stat().st_size
            path.unlink()
        except OSError as exc:
            warn(f"Could not remove {path.name}, a Minecraft archive an "
                 f"earlier version of the launcher downloaded: {exc}")
            continue
        removed += 1
        freed += size
    if removed:
        info(f"Removed {removed} Minecraft archive(s) an earlier version of "
             f"the launcher downloaded ({freed / 1024 ** 3:.1f} GiB).")
    return freed


# What a download leaves in a build's folder until it ends: the fast
# download's part file and checkpoint, the package it unpacks, xodus-cli's
# work cache. A download nobody went back to for this long is nobody's.
_UNFINISHED = (xodus._DOWNLOAD_STAGE, xodus._DOWNLOAD_STAGE + ".part",
               xodus._DOWNLOAD_STAGE + ".part.meta")
UNFINISHED_DOWNLOAD_AGE = 7 * 24 * 3600


def prune_unfinished_downloads(keep=None, max_age=None, now=None):
    """Remove what unfinished downloads of builds left; the bytes freed.

    A download that did not finish keeps its part file, the size of the
    whole package, for the next attempt at that build to resume. One the
    player never went back to stayed for good, in a folder the list of
    builds does not show and Remove refuses as holding no build. Only one
    build downloads at a time -- setup holds the shared files' lock -- so
    what is in any folder but ``keep`` is an attempt that ended. With
    ``max_age`` (seconds), one written to more recently than that stays,
    for its build to resume. A build folder left empty goes too.
    """
    now = time.time() if now is None else now
    try:
        keep = Path(keep).resolve() if keep is not None else None
        # Editions only: games/<version>/ is a build from before the Store,
        # and the folders in it are the game's own.
        editions = [path for path in GAMES.iterdir()
                    if xodus.edition(path.name) and path.is_dir()
                    and not path.is_symlink()]
    except OSError:
        return 0
    freed = 0
    names = []
    for edition_dir in sorted(editions):
        try:
            folders = sorted(edition_dir.iterdir())
        except OSError:
            continue
        for folder in folders:
            try:
                if (folder.name.startswith(".") or folder.is_symlink()
                        or not folder.is_dir() or folder.resolve() == keep):
                    continue
                found = [folder / name for name in _UNFINISHED]
                found += folder.glob(xodus._PACKAGE_CACHE_TMP)
                found = [(path, path.lstat()) for path in found
                         if path.is_file() and not path.is_symlink()]
                # The note an install puts on its folder (#524) goes too
                # when nothing else is left in there: an install that wrote
                # nothing of the build, or nothing but what goes above.
                mark = folder / _UNFINISHED_INSTALL
                rest = ({path.name for path in folder.iterdir()}
                        - {path.name for path, _st in found})
                if (rest == {mark.name} and mark.is_file()
                        and not mark.is_symlink()):
                    found.append((mark, mark.lstat()))
            except OSError:
                continue
            if max_age is not None and any(
                    now - st.st_mtime < max_age for _path, st in found):
                continue
            gone = 0
            for path, st in found:
                try:
                    path.unlink()
                except OSError:
                    continue
                if path.name != _UNFINISHED_INSTALL:
                    gone += st.st_size
            if gone:
                freed += gone
                names.append(_build_name(xodus.edition(edition_dir.name),
                                         folder.name))
            try:
                folder.rmdir()      # Only when nothing else is left.
            except OSError:
                pass
    if names:
        noun = ("an unfinished download" if len(names) == 1
                else "unfinished downloads")
        info(f"Removed what {noun} of {_joined(names)} left behind "
             f"({_human_size(freed)}).")
    return freed


def _joined(names):
    """"a", "a and b", "a, b and c"."""
    names = list(names)
    return (names[0] if len(names) == 1
            else ", ".join(names[:-1]) + " and " + names[-1])


def list_editions(include_beta=True):
    """The Minecraft editions the launcher offers: Bedrock's first, then Java
    Edition, which is Mojang's own launcher (bol.javaedition) and has no
    build folder under games/, then the other titles."""
    entries = xodus.list_editions()
    after = next((index + 1 for index, entry in enumerate(entries)
                  if entry["id"] == "preview"), len(entries))
    entries.insert(after, dict(javaedition.EDITION))
    return [entry for entry in entries
            if include_beta or not entry["beta"]]


def edition(edition_id):
    """The entry of an edition the launcher offers, by its id, or None."""
    return next((entry for entry in list_editions()
                 if entry["id"] == edition_id), None)


def edition_title(edition_entry):
    """The game an edition installs: "bedrock", "dungeons", "dungeons2", "legends", ...

    None -- a build imported from elsewhere, or one from before the move to
    the Store -- is Bedrock, as is an entry that predates the key: those were
    the only kind there was.
    """
    if not edition_entry:
        return "bedrock"
    return str(edition_entry.get("title") or "bedrock")


def bedrock_numbering(edition_entry):
    """Whether a build's package version is Bedrock's packed numbering
    (1.21.5101.0 for 1.21.51.1): Bedrock's GDK builds and its UWP ones."""
    return is_bedrock(edition_entry) or uwp.is_uwp(edition_entry)


def is_bedrock(edition_entry):
    """Whether everything the launcher does to Minecraft itself applies."""
    return edition_title(edition_entry) == "bedrock"


def edition_exe(edition_entry):
    """The executable that marks a build of this edition (see xodus.game_root).

    None means the package's own MicrosoftGame.config names it.
    """
    if not edition_entry or "exe" not in edition_entry:
        return xodus.BEDROCK_EXE
    return edition_entry["exe"]


def selected_edition(settings=None):
    """The edition of the build the launcher would start next, or None."""
    settings = load_settings() if settings is None else settings
    return edition_for_dir((settings.get("game_dir") or "").strip() or None)


def game_executable(game_dir, edition_entry=None):
    """The executable to start in ``game_dir``, or None when none is known."""
    return xodus.game_executable(game_dir, edition_exe(edition_entry))


# Where Unreal's packaging puts the bootstrap's target, by platform: the GDK
# build of a Store title first.
_UNREAL_PLATFORMS = ("wingdk", "win64")


def unreal_game(game_dir, exe):
    """The game an Unreal bootstrap would start, when it cannot start it.

    Unreal packages a game behind a small bootstrap at the package root,
    <Target>.exe, which checks the Visual C++ runtime and then starts
    <Project>/Binaries/<Platform>/<Target>-<Platform>-Shipping.exe with the
    project's name for its first argument, and waits for it. Minecraft
    Dungeons II's MicrosoftGame.config names that bootstrap. A Store package
    keeps both executables encrypted on disk, and the engine maps only the
    main image from the plaintext Xodus decrypts: the bootstrap's own
    CreateProcess reads the game's ciphertext, Wine answers
    ERROR_BAD_EXE_FORMAT, the bootstrap says "CreateProcess() returned c1"
    and quits with 9005, which reaches Linux as 45 (#501).

    Returns (executable, arguments) to start in the bootstrap's place, or
    None: ``exe`` is not at the root of ``game_dir``, no shipping executable
    of its name is there, or that one is plaintext, which the bootstrap
    starts on its own.
    """
    if exe is None:
        return None
    game_dir, exe = Path(game_dir), Path(exe)
    if exe.parent != game_dir or exe.suffix.lower() != ".exe":
        return None
    stem = exe.stem.lower()
    found = []
    try:
        projects = sorted(p for p in game_dir.iterdir()
                          if p.is_dir() and not p.is_symlink())
    except OSError:
        return None
    for project in projects:
        try:
            platforms = sorted(platform for binaries in project.iterdir()
                               if binaries.name.lower() == "binaries"
                               and binaries.is_dir()
                               for platform in binaries.iterdir()
                               if platform.is_dir())
        except OSError:
            continue
        for platform in platforms:
            want = f"{stem}-{platform.name.lower()}-shipping.exe"
            try:
                names = sorted(platform.iterdir())
            except OSError:
                continue
            found += [(platform.name.lower(), project, path) for path in names
                      if path.name.lower() == want and path.is_file()]
    if not found:
        return None
    rank = {name: index for index, name in enumerate(_UNREAL_PLATFORMS)}
    _platform, project, target = min(
        found, key=lambda hit: rank.get(hit[0], len(rank)))
    if not xodus.exe_is_encrypted(target):
        return None
    return target, [project.name]


def is_unreal_game(game_dir, exe):
    """Whether ``exe`` is the game of an Unreal Engine package.

    Unreal's packaging puts it in <Project>/Binaries/<Platform>/: both
    Minecraft Dungeons (Dungeons/Binaries/Win64/Dungeons.exe) and Minecraft
    Dungeons II (see unreal_game) are laid out so, Minecraft and Legends are
    not.
    """
    try:
        folders = Path(exe).relative_to(game_dir).parts[:-1]
    except (TypeError, ValueError):
        return False
    return len(folders) == 3 and folders[1].lower() == "binaries"


def version_dir(edition_id, version):
    return GAMES / edition_id / version


def list_versions(edition_id, ignore_cache=False, offline_ok=True):
    """Installable builds for an edition, newest first.

    Each entry gains ``installed``: whether that exact build is already on
    disk, which is what lets switching back to a build you already have cost
    nothing. ``ignore_cache`` bypasses the 12-hour cache on the build index,
    for when a build known to be out is not showing up yet.

    The builds on disk are listed whether or not the index names them: it is
    a third party's, it stops listing builds, and it can be out of reach. A
    build installed here starts either way, so it stays one to pick. With
    ``offline_ok`` an index out of reach leaves just those; without, it is an
    error, for a caller that is about to download.
    """
    if javaedition.is_java(edition_id):
        return [javaedition.version_entry()]
    on_disk = _installed_versions(edition_id)
    store = (xodus.edition(edition_id) or {}).get("catalogue") == "store"
    try:
        catalogue = _catalogue(edition_id, ignore_cache)
    except Exception as exc:
        if not (offline_ok and on_disk):
            raise
        # Why, as a sentence of its own: which host, and why. It was put in
        # parentheses here, around the error's own: "could not be read
        # (Could not read the list of Minecraft builds (<urlopen error
        # …>).); showing…".
        why = unreachable(exc) or str(exc) or type(exc).__name__
        warn("The list of Minecraft builds could not be read, so only the "
             f"builds already installed are listed. {why}")
        catalogue = []
    out = []
    for entry in catalogue:
        entry = dict(entry)
        entry["installed"] = entry["version"] in on_disk
        if store and entry["installed"]:
            # "current" is a folder name; what it holds has a real number.
            entry["build"] = build_version(
                version_dir(edition_id, entry["version"]))
        out.append(entry)
    listed = {entry["version"] for entry in out}
    out.extend({"version": version, "urls": [], "installed": True}
               for version in on_disk - listed)
    out.sort(key=lambda entry: xodus.version_key(entry["version"]),
             reverse=True)
    return out


def from_windows_update(edition):
    """Whether an edition comes from Windows Update rather than Xodus."""
    return (edition or {}).get("source") == "windows-update"


def _catalogue(edition_id, ignore_cache=False):
    """The builds the edition's own source lists, newest first."""
    edition = xodus.edition(edition_id)
    if from_windows_update(edition):
        return wustore.version_catalogue(edition, ignore_cache=ignore_cache)
    if uwp.is_uwp(edition):
        return uwp.version_catalogue(edition, ignore_cache=ignore_cache)
    return xodus.version_catalogue(edition_id, ignore_cache=ignore_cache)


def edition_for_dir(game_dir):
    """The edition a game folder holds, or None when it cannot be told.

    A build the launcher installed is named by its folder,
    games/<edition>/<version>/; any other copy by the package identity in its
    manifest -- an Education build dropped in by hand is still Education.
    """
    if not game_dir:
        return None
    folder = Path(game_dir).expanduser()
    parts = _managed_parts(folder) or ()
    if len(parts) >= 2 and xodus.edition(parts[0]):
        return xodus.edition(parts[0])
    for name in ("AppxManifest.xml", "appxmanifest.xml"):
        try:
            text = (folder / name).read_text(errors="ignore")
        except OSError:
            continue
        match = re.search(r'<Identity[^>]*\bName="([^"]+)"', text)
        if not match:
            return None
        return next((entry for entry in xodus.list_editions()
                     if entry.get("family", "").split("_")[0]
                     == match.group(1)), None)
    return None


def uses_xbox_live(game_dir):
    """Whether the game in ``game_dir`` signs in through Xbox Live.

    Every Bedrock build does, and it is the one this launcher's account,
    pre-auth and UI patches are for; Minecraft Education signs in with a
    school or work account of its own and must be left alone by all three.
    """
    edition = edition_for_dir(game_dir)
    return edition is None or edition.get("xbox_live", True)


def uses_gameinput(game_dir):
    """Whether the game in ``game_dir`` reads its input through GameInput.

    Every GDK build of Bedrock does, from the redist it ships in Installers/;
    Minecraft Education neither uses GameInput nor ships it, so there is
    nothing to install for it and no mouse that goes missing without it.
    """
    edition = edition_for_dir(game_dir)
    return edition is None or edition.get("gameinput", True)


def _installed_versions(edition_id):
    """The builds of an edition that are complete on disk, by version."""
    try:
        folders = list((GAMES / edition_id).iterdir())
    except OSError:
        return set()
    exe = edition_exe(xodus.edition(edition_id))
    # A dot folder is the installer's own (games/uwp/.wine-uwp holds the
    # build wineuwp-install is still writing), never a build.
    return {folder.name for folder in folders
            if folder.is_dir() and not folder.is_symlink()
            and not folder.name.startswith(".")
            and _game_root(folder, exe) is not None}


def installed_versions(edition_id):
    """The builds of an edition that are on disk now, by version.

    For a caller that marks them in a list: read from the folders each time,
    so a build downloaded or removed since the catalogue was loaded shows.
    """
    return _installed_versions(edition_id)


def _game_root(dest, exe=xodus.BEDROCK_EXE):
    """Folder of a complete installed build (exe + appxmanifest), else None
    (a bare exe with no manifest means a truncated install → reinstall).

    The shape is decided in bol.xodus, which is what writes the directory and
    has to tell a finished download from one that installed nothing. What is
    added here is the other way a folder can look complete and not be one: a
    Store build whose encrypted package went missing cannot be decrypted, so
    it is not something to launch — it is something to download again, and
    saying so is what gives PLAY a way to repair it (issue #216).

    And a folder an install of the build started in and did not finish
    (#524). xodus-cli writes the build one file at a time, so a download
    stopped halfway leaves the executable and the manifest beside a part of
    the rest. While the executable was ciphertext, the package missing
    beside it gave that away; recent builds carry it in plain (1.26.70.3,
    1.26.71.1), and such a folder counted as installed and started without
    the DLLs it needs. The note install_game() leaves on the folder until
    the end says so instead."""
    root = _complete_root(dest, exe)
    if root is None or unfinished_install(dest) is not None:
        return None
    return root


def _complete_root(dest, exe=xodus.BEDROCK_EXE):
    """_game_root() without the note of an unfinished install: what a
    folder holds, for install_game() to check once the install is done."""
    root = xodus.game_root(dest, exe)
    if root is None or xodus.lost_package_cache(root, exe):
        return None
    return root


def _build_folder(path):
    """The games/<edition>/<version>/ folder ``path`` is, or is inside;
    None for a folder anywhere else."""
    parts = _managed_parts(path)
    if not parts or len(parts) < 2 or not xodus.edition(parts[0]):
        return None
    return GAMES / parts[0] / parts[1]


def unfinished_install(folder):
    """What install_game() noted on the build in ``folder`` (the build's
    folder, or the game's own folder inside it) when it started to install
    it, as a dict -- empty for no detail -- or None for a build it finished
    installing, or never installed (#524).

    The note goes on before the download and comes off once the build is
    complete and its record written, so a download that stopped on the way,
    whether the launcher was closed, the computer turned off or the network
    dropped, leaves it on. So does a launch that found the game's own files
    missing (repair_missing_files). PLAY then installs the build again, in
    the same folder.
    """
    seen = set()
    for candidate in (Path(folder), _build_folder(folder)):
        if candidate is None or candidate in seen:
            continue
        seen.add(candidate)
        try:
            raw = (candidate / _UNFINISHED_INSTALL).read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            # There, and unreadable: still not a finished install.
            if (candidate / _UNFINISHED_INSTALL).exists():
                return {}
            continue
        try:
            note = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError):
            return {}
        return note if isinstance(note, dict) else {}
    return None


def _mark_unfinished(dest, note=None):
    """Put the note of an unfinished install on ``dest``, keeping what an
    earlier one said (``note``)."""
    note = dict(note or {})
    note.setdefault("since", int(time.time()))
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / _UNFINISHED_INSTALL
    staged = target.with_name(target.name + ".tmp")
    try:
        staged.write_text(json.dumps(note, sort_keys=True) + "\n",
                          encoding="utf-8")
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def _forget_unstarted(dest):
    """Take ``dest`` away when the install that put its note on it wrote
    nothing else there: no folder is left that holds only the note."""
    dest = Path(dest)
    try:
        if [path.name for path in dest.iterdir()] != [_UNFINISHED_INSTALL]:
            return
        (dest / _UNFINISHED_INSTALL).unlink()
        dest.rmdir()
    except OSError:
        pass


_BACKUP_SUFFIX = ".bol-orig"


def _forget_redundant_backups(folder):
    """After a build was installed again over itself (#524): drop the copies
    the launcher kept of game files it then changed (``*.bol-orig``) that
    are now the very file beside them.

    The new download put the package's own file back in place of each one
    the launcher had changed, so each such copy is the file itself again,
    and nothing is lost with it. Left, it told the setup that comes next
    that its own file was already in place: install_gdk_xbox_dlls() skips a
    DLL whose copy exists, and the build kept the package's
    libHttpClient.GDK.dll instead of the launcher's. Without them the build
    is set up as a new one is.
    """
    try:
        backups = sorted(Path(folder).rglob("*" + _BACKUP_SUFFIX))
    except OSError:
        return
    for backup in backups:
        original = backup.with_name(backup.name[:-len(_BACKUP_SUFFIX)])
        try:
            if (backup.is_file() and not backup.is_symlink()
                    and original.is_file()
                    and filecmp.cmp(original, backup, shallow=False)):
                backup.unlink()
        except OSError:
            pass


# What repair_missing_files() says the next PLAY does with a build.
REPAIR_PENDING = "pending"
REPAIR_REPEATED = "repeated"


def repair_missing_files(folder, names, mark=False):
    """What the next PLAY does with the build in ``folder``, whose launch
    found ``names`` -- DLLs of the game's own -- missing from it (#524).

    REPAIR_PENDING: it installs the build again, in the same folder, as a
    download that stopped before its end is (unfinished_install); with
    ``mark``, the note that makes it do so is put on now. REPAIR_REPEATED: the
    launcher already downloaded this build again for these very files and
    they were missing after it too, so they do not come with it and another
    download would only fetch it once more. None: the launcher does not
    install this build again by itself -- a folder of the player's own, a
    build from before the move to the Store, one that Windows Update or
    wine-uwp installs whole -- or one of those files is in the folder after
    all, so the log was not about it.
    """
    build = _build_folder(folder)
    wanted = {str(name).lower() for name in names if str(name)}
    if build is None or not wanted or not build.is_dir():
        return None
    edition = xodus.edition(build.parent.name)
    if edition is None or from_windows_update(edition) or uwp.is_uwp(edition):
        return None
    if unfinished_install(build) is not None:
        return REPAIR_PENDING
    try:
        for _top, _dirs, files in os.walk(build):
            if wanted & {name.lower() for name in files}:
                return None
    except OSError:
        return None
    record = _install_record(build)
    listed = (record.get("repaired_missing") if isinstance(record, dict)
              else None)
    repaired = ({str(name).lower() for name in listed}
                if isinstance(listed, list) else set())
    if wanted <= repaired:
        return REPAIR_REPEATED
    if not mark:
        return None
    _mark_unfinished(build, {"missing": sorted(
        {str(name) for name in names if str(name)}, key=str.lower)})
    return REPAIR_PENDING


def selected_build_unfinished(settings=None):
    """Whether the build the launcher would start next did not finish
    installing (unfinished_install)."""
    settings = load_settings() if settings is None else settings
    configured = (settings.get("game_dir") or "").strip()
    return bool(configured) and unfinished_install(
        Path(configured).expanduser()) is not None


def _install_record(dest):
    try:
        return json.loads(
            (Path(dest) / _INSTALL_METADATA).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}


def _write_install_record(dest, edition, version, url, repaired_missing=None):
    record = {
        "schema": 2,
        "edition": edition["id"],
        "product": edition["product"],
        "version": version,
        "source_url": url,
        "xodus_rev": xodus.effective_rev(),
        "installed": int(time.time()),
    }
    if repaired_missing:
        # The files a launch found missing that this download was for: if
        # it did not bring them, another one would not either (#524).
        record["repaired_missing"] = sorted(repaired_missing, key=str.lower)
    target = Path(dest) / _INSTALL_METADATA
    staged = target.with_name("." + target.name + ".tmp")
    try:
        staged.write_text(
            json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n",
            encoding="utf-8")
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)


def _configured_legacy_root():
    """A complete install configured before the move to the Store, or None.

    Anything under GAMES/<edition>/ belongs to the new layout and is handled
    by the ordinary path; this is only about the copy an upgrade inherits.
    """
    configured = (load_settings().get("game_dir") or "").strip()
    if not configured:
        return None
    path = Path(configured)
    try:
        # Legacy installs also live under GAMES, as GAMES/<version-tag>/, so
        # what marks the new layout is the edition id, not the parent.
        owner = path.resolve().relative_to(GAMES.resolve()).parts[0]
    except (ValueError, IndexError, OSError):
        owner = None
    if owner and xodus.edition(owner):
        return None
    return _game_root(path)


def _build_name(edition, version):
    """"Minecraft for Windows 1.26.63.1"; a Store-only title by name alone."""
    if not version or version == xodus.STORE_BUILD:
        return edition["name"]
    return f"{edition['name']} {version}"


def install_game(edition, version=None, progress=None, force=False):
    """Install one build of one edition through Xodus.

    Each build lives in its own folder, so going back to a build already on
    disk costs nothing and the delta cache Xodus keeps beside it stays valid.
    ``xodus-cli streaming`` is itself incremental and atomic -- it compares
    local segment hashes against the package, fetches only what changed and
    commits with a rename -- so there is deliberately no staging dance here.
    """
    wanted = str(version or "").strip()
    exe = edition_exe(edition)
    if wanted and not force:
        # A build already on disk needs nothing from the index of builds: it
        # starts with the index out of reach, and stays the build the player
        # picked once the index stops listing it, instead of being swapped
        # for the newest one with a download nobody asked for.
        root = _game_root(version_dir(edition["id"], wanted), exe)
        if root:
            info(f"{_build_name(edition, wanted)} already installed")
            return root
    catalogue = list_versions(edition["id"], offline_ok=False)
    if not catalogue:
        raise BolError(
            f"No {edition['name']} build is listed. Check the network "
            "connection and try again.")
    entry = next((c for c in catalogue if c["version"] == wanted), None)
    if entry is None:
        if wanted:
            warn(f"{edition['name']} {wanted} is no longer listed; using "
                 f"{catalogue[0]['version']} instead.")
        entry = catalogue[0]

    dest = version_dir(edition["id"], entry["version"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    root = _game_root(dest, exe)
    if root and not force:
        info(f"{_build_name(edition, entry['version'])} already installed")
        return root
    # An install of this build that started and did not finish, or a build
    # its launch found the game's own files missing from (#524): installed
    # again, over itself, so what else is in the folder -- LeviLamina's
    # mods, what the launcher added -- stays.
    unfinished = unfinished_install(dest)
    listed = (unfinished or {}).get("missing")
    missing = ([str(name) for name in listed if str(name)]
               if isinstance(listed, list) else [])
    if unfinished is not None:
        why = (f"its last launch found {_joined(missing)} missing from it"
               if missing else "its download stopped before the end")
        info(f"{_build_name(edition, entry['version'])} is not complete "
             f"({why}): it is installed again, in its own folder.")
    again = bool(root) or unfinished is not None

    # Before this download measures the room it needs: what another
    # build's unfinished download left is the size of a whole package.
    prune_unfinished_downloads(keep=dest)

    # A build installed before the move to the Store lives outside
    # GAMES/<edition>/<version>/ and cannot be reached by this path. It is
    # still a complete, working game and it is the one the player has, so keep
    # it as the fallback rather than stranding them with nothing to launch.
    fallback = (None if root or not is_bedrock(edition)
                else _configured_legacy_root())

    if from_windows_update(edition):
        info(f"{'Reinstalling' if again else 'Installing'} {edition['name']} "
             f"{entry['version']} — this downloads it from Microsoft's "
             "Windows Update servers …")
        url = (entry.get("package") or {}).get("moniker") or edition["product"]
    elif uwp.is_uwp(edition):
        info(f"{'Reinstalling' if again else 'Installing'} {edition['name']} "
             f"{entry['version']} — it comes from Microsoft's Windows Update "
             "servers, for the copy of Minecraft your account owns …")
        url = entry.get("update_id") or edition["product"]
    else:
        info(f"{'Reinstalling' if again else 'Installing'} "
             f"{_build_name(edition, entry['version'])} — this downloads it "
             "from Microsoft with your own account …")
        # Every mirror the index lists, not just the first: they carry the
        # same package, so a truncated body from one is retryable on the next.
        url = entry["urls"][0] if entry["urls"] else edition["product"]
    # xodus-cli writes the build into its folder one file at a time, so the
    # note goes on before its first byte and comes off once the record is
    # written: whatever stops the install in between leaves the folder
    # marked. Windows Update's and wine-uwp's installs unpack beside the
    # folder and swap it in whole, so a stop leaves the folder as it was,
    # and a note on a build they left untouched would only download it
    # again.
    created = not dest.exists()
    if not (from_windows_update(edition) or uwp.is_uwp(edition)):
        try:
            _mark_unfinished(dest, unfinished)
        except OSError:
            # A disk too full for a few bytes, or a folder that cannot be
            # written to: the download stops on the same thing, and its own
            # room check says so in words, where this would only raise.
            pass
    try:
        if from_windows_update(edition):
            wustore.install(edition, entry, dest, progress)
        elif uwp.is_uwp(edition):
            uwp.install(edition, entry, dest, progress)
        else:
            # xodus.install's defaults are Bedrock's; another title names the
            # executable that marks its build, and itself in what goes wrong.
            extra = ({} if is_bedrock(edition)
                     else {"exe": exe, "title": edition["name"]})
            if unfinished is not None:
                extra["repair"] = True
            xodus.install(entry["urls"], dest, progress, **extra)
    except xodus.NotSignedIn:
        # Actionable, and only the caller can act: never fold this into the
        # fallback below, or the launcher quietly keeps starting the old build
        # instead of offering the sign-in that would install this one.
        _forget_unstarted(dest)
        raise
    except BolError as exc:
        _forget_unstarted(dest)
        if fallback is None:
            raise
        warn(f"Could not download {_build_name(edition, entry['version'])} "
             f"({exc}) — starting the copy already installed. It predates the "
             "switch to the Microsoft Store, so it stays on its own build "
             "until the download works.")
        return fallback
    except Cancelled:
        # What a download stopped from the launcher leaves cannot be resumed
        # (bol.xodus drops it), and a build that was not here before it
        # started is not here now: the folder this install made goes, with
        # whatever part of the build it got. A build it was installing
        # again stays, marked, for the next PLAY to finish.
        if created:
            shutil.rmtree(dest, ignore_errors=True)
        raise
    root = _complete_root(dest, exe)
    if not root:
        die(f"{exe or 'The game executable'} missing after installing "
            f"{_build_name(edition, entry['version'])}.")
    if unfinished is not None:
        _forget_redundant_backups(dest)
    _write_install_record(dest, edition, entry["version"], url,
                          repaired_missing=missing)
    (dest / _UNFINISHED_INSTALL).unlink(missing_ok=True)
    shown = entry["version"]
    if not bedrock_numbering(edition):
        # Bedrock packs its own numbering into the package version, so only
        # another title's package says its build outright.
        shown = build_version(root) or shown
    ok(f"{_build_name(edition, shown)} installed")
    _mention_other_builds(edition["id"], entry["version"])
    return root


def import_uwp_build(path, progress=None, replace=False):
    """Install a UWP package file of the player's own (#387) as the build it
    is, in games/uwp/<version>/ beside the ones downloaded here.

    A build already installed at that version is replaced only when asked:
    a patched package and Microsoft's own carry the same number.
    """
    edition = xodus.edition("uwp")
    package = uwp.read_package(path)
    version = package["build"]
    dest = version_dir(edition["id"], version)
    if _game_root(dest, edition_exe(edition)) and not replace:
        raise BolError(
            f"{_build_name(edition, version)} is already installed. Remove it "
            "first (Settings ▸ Versions, or 'versions --remove "
            f"{version} --mc {edition['id']}'), then import "
            f"{package['path'].name} again.")
    info(f"Installing {_build_name(edition, version)} from "
         f"{package['path'].name} …")
    uwp.import_package(edition, package, dest, progress)
    _write_install_record(dest, edition, version,
                          "file:" + package["path"].name)
    if not package["signed"]:
        info(f"{package['path'].name} carries no signature: it is played as "
             "it is.")
    ok(f"{_build_name(edition, version)} installed")
    return dest


def _human_size(size):
    value = float(size or 0)
    for unit in ("B", "KiB", "MiB"):
        if value < 1024:
            return f"{value:.0f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"


def _mention_other_builds(edition_id, version):
    """Say what the builds this download did not replace are taking up.

    Each build has a folder of its own, so a download never removes the one
    it follows. That is deliberate -- it is what makes going back instant --
    and it was completely invisible: nothing said the old build was still
    there, so a few version changes quietly became 10 GiB and the launcher
    read as "it keeps downloading Minecraft over and over" (issue #214).
    Saying it here turns that into a number and a place to act on it.
    """
    try:
        others = [build for build in installed_builds()
                  if build["managed"] and not (build["edition"] == edition_id
                                               and build["version"] == version)]
    except OSError:
        return
    if not others:
        return
    total = sum(build["size"] or 0 for build in others)
    info(f"{len(others)} other Minecraft build"
         f"{'s are' if len(others) != 1 else ' is'} still installed, taking "
         f"{_human_size(total)}. Remove the ones you are finished with in "
         "Settings ▸ Versions — worlds and settings are kept.")


def use_game_dir(folder):
    folder = Path(folder).expanduser().resolve()
    owner = edition_for_dir(folder)
    if not is_bedrock(owner):
        # Another title of the family, in the folder install_game() wrote:
        # what marks it is the executable its own package declares.
        root = xodus.game_root(folder, edition_exe(owner))
        if root is None:
            die(f"{owner['name']} is not installed in {folder}.")
        folder = root
    elif not (folder / "Minecraft.Windows.exe").exists():
        cands = list(folder.rglob("Minecraft.Windows.exe"))
        if not cands:
            die(f"Minecraft.Windows.exe not found in {folder} (nor in "
                f"its subfolders). Choose an installed edition folder, "
                f"or use '① Minecraft edition'.")
        best = max(cands, key=lambda e: _vt(mc_version_str(e.parent) or "0"))
        folder = best.parent
        info(f"Minecraft found: {folder} "
             f"(version {mc_version_str(folder) or '?'})")
    if CONTENT.is_symlink() or CONTENT.exists():
        CONTENT.unlink() if CONTENT.is_symlink() else shutil.rmtree(CONTENT)
    CONTENT.symlink_to(folder)
    s = load_settings()
    s["game_dir"] = str(folder)
    # Remember what was selected so the picker and auto-select default to what
    # you last played. games/<edition>/<version>/ names both outright; a folder
    # from outside the managed tree names neither, and keeping the previous
    # choice there would silently reinstall over an imported copy.
    try:
        parts = folder.relative_to(GAMES.resolve()).parts
    except ValueError:
        parts = ()
    if len(parts) >= 2 and xodus.edition(parts[0]):
        s["mc_edition"] = parts[0]
        s["mc_version"] = parts[1]
        # The launcher comes back to this build when this edition is picked
        # again after another game (#434).
        picks = s.get("edition_versions")
        picks = dict(picks) if isinstance(picks, dict) else {}
        picks[parts[0]] = parts[1]
        s["edition_versions"] = picks
    else:
        if javaedition.chosen(s):
            # Said of the game played last, which this copy now is.
            s.pop("mc_edition", None)
        # An imported copy still reports its build, for display and bug reports.
        version = mc_version_str(folder)
        if version:
            s["mc_version"] = version
    save_settings(s)
    return folder


# ------------------------------------------------------------ installed builds

# Every build is downloaded into its own folder, which is what makes going
# back to one already on disk instant -- and what makes them pile up: three
# builds tried out is three copies of a 2.5 GiB game, and until this section
# existed nothing but `rm -rf` ever removed one (issue #214).
#
# Nothing the player made is in there. Worlds, settings, screenshots, skins
# and packs live in the Wine prefix, under the account that made them (see
# bol.content), and the prefix belongs to the profile rather than to any one
# build -- so removing a build removes the game and none of what was played
# with it. That sentence belongs wherever the launcher offers the removal:
# "delete this version" reads like "delete my worlds" to anyone who has not
# been told otherwise.


def _dir_size(path):
    """Bytes the tree under ``path`` holds, unreadable parts skipped."""
    total = 0
    stack = [str(path)]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total


def _managed_parts(path):
    """``path`` as its parts under GAMES, or None when it is outside it.

    Resolved on both sides, so a symlinked data directory -- which is what
    "Storage ▸ Browse…" leaves behind -- is still recognised as the managed
    tree rather than treated as somewhere the launcher must not touch.
    """
    try:
        return Path(path).resolve().relative_to(GAMES.resolve()).parts
    except (OSError, ValueError):
        return None


def _selected_root():
    """The build folder the launcher would start next, or None."""
    configured = (load_settings().get("game_dir") or "").strip()
    if not configured:
        return None
    try:
        return Path(configured).expanduser().resolve()
    except OSError:
        return None


def _holds(folder, path):
    """Whether ``path`` is ``folder`` or something inside it."""
    if path is None:
        return False
    try:
        path.relative_to(Path(folder).resolve())
    except (OSError, ValueError):
        return False
    return True


def _build_entry(folder, edition_entry, version, selected, with_size=True):
    exe = edition_exe(edition_entry)
    root = xodus.game_root(folder, exe)
    if root is None:
        return None
    record = _install_record(folder)
    managed = _managed_parts(folder) is not None
    if not bedrock_numbering(edition_entry) or version == xodus.STORE_BUILD:
        # The folder of a Store-only title is named "current"; the build in
        # it has a number of its own, and that is the one worth showing.
        version = build_version(root) or version
    return {
        "edition": edition_entry["id"] if edition_entry else None,
        "title": edition_title(edition_entry),
        "name": edition_entry["name"] if edition_entry else "Minecraft",
        "version": version or mc_version_str(root) or "unknown",
        "path": Path(folder),
        "size": _dir_size(folder) if with_size else None,
        # Complete *and* decryptable: a Store build whose package went missing
        # still has an exe and a manifest and cannot be started (#216), and
        # the only thing to do with it is download it again. So is one whose
        # install did not finish (#524), which PLAY does.
        "playable": (not xodus.lost_package_cache(root, exe)
                     and unfinished_install(folder) is None),
        "in_use": _holds(folder, selected),
        "installed_at": record.get("installed"),
        # Only what the launcher itself downloaded is the launcher's to
        # delete; a folder the player imported stays theirs.
        "managed": managed,
        # In the tree the launcher owns, but not under an edition: an install
        # from before the move to the Store. It is a real build and the one
        # some players still have, so it is listed and removable like the
        # rest -- it just cannot be downloaded again from here.
        "legacy": managed and edition_entry is None,
    }


def installed_builds(with_size=True):
    """Every Minecraft build on disk, newest first.

    Covers the three shapes a build can have here: the managed layout
    (``games/<edition>/<version>/``), the one an install from before the move
    to the Store left behind (``games/<version>/``), and a copy the player
    pointed the launcher at from somewhere else -- listed so the one in use is
    always shown, and marked unmanaged so nothing offers to delete it.

    ``with_size=False`` skips walking each build, for callers that only need
    to know what is there.
    """
    selected = _selected_root()
    editions = {entry["id"]: entry for entry in list_editions(True)}
    out = []
    try:
        top = sorted(GAMES.iterdir())
    except OSError:
        top = []
    for entry in top:
        if not entry.is_dir() or entry.is_symlink():
            continue
        edition_entry = editions.get(entry.name)
        if edition_entry is not None:
            try:
                builds = sorted(entry.iterdir())
            except OSError:
                continue
            for build in builds:
                if not build.is_dir() or build.name.startswith("."):
                    continue
                item = _build_entry(build, edition_entry, build.name,
                                    selected, with_size)
                if item is not None:
                    out.append(item)
            continue
        # The pre-Store layout: games/<version>/, with no edition above it.
        item = _build_entry(entry, None, entry.name, selected, with_size)
        if item is not None:
            out.append(item)
    if selected is not None and not any(build["in_use"] for build in out):
        item = _build_entry(selected, None, None, selected, with_size)
        if item is not None and item["playable"]:
            out.append(item)
    out.sort(key=lambda build: xodus.version_key(build["version"]),
             reverse=True)
    return out


def remove_build(path):
    """Delete one downloaded build and return the bytes that frees.

    Worlds, settings and screenshots are not in there -- see the note at the
    top of this section -- so this takes the download and nothing else. What
    it does have to take with it is the *selection*: the launcher starts
    whatever ``game_dir`` names, and a setting left pointing at a folder that
    is gone turns the next PLAY into a launch failure instead of the download
    it should be.
    """
    from .prefix import _mc_running

    folder = Path(path).expanduser()
    try:
        folder = folder.resolve()
    except OSError as exc:
        raise BolError(f"Could not remove {path}: {exc}") from exc
    parts = _managed_parts(folder)
    # One or two components: games/<version>/ or games/<edition>/<version>/.
    # Anything else is GAMES itself, a folder deeper inside a build, or --
    # the one that would really hurt -- games/<edition>/, which holds every
    # build of that edition and has exactly the depth of the pre-Store
    # layout. A delete aimed at any of those is a bug, not a request.
    if (not parts or len(parts) > 2
            or (len(parts) == 1 and xodus.edition(parts[0]))):
        raise BolError(
            f"{folder} is not a Minecraft build this launcher downloaded, so "
            "it will not be removed. Delete it yourself if you are sure.")
    if not folder.is_dir():
        raise BolError(f"There is no build in {folder} to remove.")
    # And it has to look like a build: a game inside it, the record the
    # installer wrote, or the encrypted package a download leaves. Whatever
    # else has found its way in there is not this function's to delete.
    if not (xodus.game_root(folder) or xodus.game_root(folder, None)
            or xodus.has_package_cache(folder)
            or (folder / _INSTALL_METADATA).exists()):
        raise BolError(
            f"{folder} holds no Minecraft build, so it will not be removed.")
    if _mc_running():
        raise BolError(
            "Minecraft is running. Close the game, then remove the build.")

    selected = _selected_root()
    freed = _dir_size(folder)
    shutil.rmtree(folder)
    if _holds(folder, selected):
        # The launcher runs the game through this symlink, so it goes with
        # the folder it points into.
        try:
            if CONTENT.is_symlink():
                CONTENT.unlink()
        except OSError:
            pass
        settings = load_settings()
        settings.pop("game_dir", None)
        save_settings(settings)
    return freed


def keeps_up_to_date(edition_id, settings=None):
    """Whether "Keep Minecraft up to date" moves this edition to its newest.

    Bedrock only, Release and Preview: the Store titles have one build to
    begin with, and a UWP build is an old one picked on purpose (#387).
    """
    settings = load_settings() if settings is None else settings
    entry = xodus.edition(edition_id)
    return (bool(settings.get("auto_update_game", False))
            and entry is not None and is_bedrock(entry))


# The one exception to "nothing the player made is in a build": mods. The mod
# loader keeps them in the build's own folder (bol.mods), so a build that has
# any is not deleted behind the player's back.
_MOD_STATE = ".bol-mods.json"


def _holds_mods(folder):
    roots = {Path(folder)}
    root = xodus.game_root(folder)
    if root is not None:
        roots.add(Path(root))
    for root in roots:
        if (root / _MOD_STATE).exists():
            return True
        try:
            if any((root / "mods").iterdir()):
                return True
        except OSError:
            pass
    return False


def _builds_kept_elsewhere():
    """Build folders a profile has selected, and (edition, version) pairs a
    shortcut starts.

    Builds are shared between profiles and the selection is not: a profile
    kept on an older build for a server that has not updated still starts
    that build, and so does a shortcut made for one (#392). Neither is this
    profile's to delete.
    """
    from . import shortcuts  # noqa: PLC0415
    from .profiles import list_profiles, profiles_root  # noqa: PLC0415

    files = [profiles_root().parent / "settings.json"]
    files += [Path(p["path"]) / "settings.json" for p in list_profiles()]
    folders = []
    for path in files:
        try:
            game_dir = (json.loads(path.read_text(encoding="utf-8"))
                        .get("game_dir") or "").strip()
            if game_dir:
                folders.append(Path(game_dir).expanduser().resolve())
        except (OSError, ValueError, AttributeError):
            continue
    try:
        named = {(item["edition"], item["version"])
                 for item in shortcuts.load()
                 if item["version"] != shortcuts.LATEST}
    except Exception:
        named = set()
    return folders, named


def remove_replaced_builds(game_dir):
    """Delete the builds of ``game_dir``'s edition older than it.

    What "Keep Minecraft up to date" does once the new build is in place, as
    the official launcher does: the build it replaced goes, and with it the
    2.5 GiB that piled up a build at a time (#214). Worlds, settings, skins
    and packs are in the prefix, not in a build, so they stay. Kept: a build
    another profile has selected or a shortcut starts, one holding mods, a
    copy imported from elsewhere, and every build newer than ``game_dir``.
    Bedrock only (keeps_up_to_date). Never raises: a build that could not be
    removed is only left where it was. Returns the versions removed.
    """
    parts = _managed_parts(game_dir)
    if (not parts or len(parts) < 2 or not xodus.edition(parts[0])
            or not is_bedrock(xodus.edition(parts[0]))):
        return []
    edition_id, current = parts[0], parts[1]
    try:
        folders, named = _builds_kept_elsewhere()
        builds = installed_builds(with_size=False)
    except Exception as exc:
        warn(f"Could not look for replaced Minecraft builds ({exc}).")
        return []
    removed, freed = [], 0
    for build in builds:
        if (build["edition"] != edition_id or not build["managed"]
                or build["in_use"]
                or xodus.version_key(build["version"])
                >= xodus.version_key(current)):
            continue
        path = build["path"]
        if any(_holds(path, selected) for selected in folders):
            info(f"Keeping Minecraft {build['version']}: another profile "
                 "plays it.")
            continue
        if (edition_id, path.name) in named:
            info(f"Keeping Minecraft {build['version']}: a shortcut starts "
                 "it.")
            continue
        if _holds_mods(path):
            info(f"Keeping Minecraft {build['version']}: it has mods "
                 "installed. Remove it in Settings ▸ Versions once they are "
                 "moved.")
            continue
        try:
            freed += remove_build(path)
        except Exception as exc:
            warn(f"Could not remove Minecraft {build['version']} ({exc}).")
            continue
        removed.append(build["version"])
    if removed:
        ok(f"Removed the replaced Minecraft build"
           f"{'s' if len(removed) != 1 else ''} {', '.join(removed)} "
           f"({_human_size(freed)} freed). Worlds, settings, skins and packs "
           "are kept.")
    return removed


_IDENTITY_VERSION = re.compile(
    r'<Identity\b[^>]*?\bVersion\s*=\s*"(\d+(?:\.\d+){1,3})"', re.I | re.S)


def build_version(game_dir):
    """The package version a build declares, as written ("1.17.0.0").

    Bedrock packs its own numbering into that field (see mc_version_str);
    every other title means it as it stands.
    """
    for name in ("appxmanifest.xml", "AppxManifest.xml",
                 "MicrosoftGame.config"):
        try:
            text = (Path(game_dir) / name).read_text(errors="ignore")
        except OSError:
            continue
        match = _IDENTITY_VERSION.search(text)
        if match:
            return match.group(1)
    return None


def version_label(edition_entry, tag, beta=False, build=None):
    """What the version list beside PLAY shows for one build.

    A Bedrock build by its shortened number, tagged when it is not a
    release. Another title has one entry, the build the Store serves: its
    name, and that build's number once it is installed.
    """
    entry = edition_entry if isinstance(edition_entry, dict) else {}
    if entry.get("catalogue") == "store":
        name = entry.get("short") or entry.get("name") or "Minecraft"
        return f"{name}  ·  {build or 'latest'}"
    if javaedition.is_java(entry):
        return entry["short"]       # the version is picked in its launcher
    # Education follows Bedrock's build numbers, and the label is how a pick
    # is found again: never the same for two editions.
    label = format_display_version(tag, beta)
    if beta:
        label += "  ·  BETA"
    elif entry.get("id") == "education":
        label += "  ·  EDU"
    elif entry.get("id") == "uwp":
        label += "  ·  UWP"
    return label


def build_label(folder):
    """How the version list beside PLAY names the build in ``folder``.

    The folder of a games/<edition>/<build>/ layout, this launcher's or
    another profile's, or any other copy of the game.
    """
    folder = Path(folder)
    entry = edition_for_dir(folder) or xodus.edition(folder.parent.name)
    root = xodus.game_root(folder, edition_exe(entry))
    if entry is not None and entry.get("catalogue") == "store":
        return version_label(entry, "", build=root and build_version(root))
    tag = folder.name
    if entry is None or folder.parent.name != entry["id"]:
        # Named by the player, or from before the move to the Store: the
        # version is the game's own.
        tag = (root and mc_version_str(root)) or tag
    return version_label(entry, tag,
                         beta=bool(entry) and entry["id"] == "preview")


def mc_version_str(game_dir: Path):
    for nm in ("appxmanifest.xml", "AppxManifest.xml"):
        man = game_dir / nm
        if man.exists():
            m = re.search(r'Identity[^>]*Version="(\d+)\.(\d+)\.(\d+)\.\d+"',
                          man.read_text(errors="ignore"))
            if m:
                if m.group(1) == "0" and len(m.group(2)) > 2:
                    # Windows 10 Edition Beta (0.13 to 0.16) packed its minor
                    # and patch into the second field and left the build in
                    # the third: 0.142.1.0 is 0.14.2.1, not 0.142.1 (#441).
                    minor = m.group(2)
                    return (f"0.{int(minor[:2])}.{int(minor[2:])}."
                            f"{int(m.group(3))}")
                p = m.group(3)
                # Bedrock packs "<minor><patch>" into the Appx 3rd field, the
                # patch always on the last two digits: 2004 -> "20.4", 0301 ->
                # "3.1", 12004 -> "120.4" -- split it back so the result
                # matches Mojang's version numbers (1.26.20.4, 1.21.120.4).
                if len(p) >= 3:
                    return f"{m.group(1)}.{m.group(2)}.{int(p[:-2])}.{int(p[-2:])}"
                return f"{m.group(1)}.{m.group(2)}.{int(p)}"
    return None


def _vt(v):
    try:
        return tuple(int(x) for x in v.split("."))
    except Exception:
        return (0,)


def _auto_selection(s):
    """The (edition, version) to install when the caller named neither.

    An unset or no-longer-listed version falls through to the newest build,
    which is what install_game() does with it.
    """
    want = (s.get("mc_edition") or "").strip()
    chosen = xodus.edition(want) if want else None
    if chosen is None:
        editions = list_editions(include_beta=False) or list_editions(True)
        if not editions:
            die("No Minecraft edition is available.")
        chosen = editions[0]
    return chosen, (s.get("mc_version") or "").strip() or None
