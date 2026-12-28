"""Isolated account/prefix profiles, and the desktop/Steam shortcuts."""
# SPDX-License-Identifier: MIT

import contextlib
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

from . import filelock
from .config import APP, DATA, FLATPAK_APP_ID, PRETTY, XDG_DATA_HOME
from .log import BolError

_NAME_PUNCTUATION = " ._-"
_NAME_LENGTH = 40
_RESERVED_NAME = ("The name 'Default' is reserved for the main installation "
                  "root.")
# Big, account-independent payloads: the game builds, the engine, the runtimes
# and the downloader binary. Deliberately not here: "xodus-home", which holds
# the Microsoft Store session. A keyring can hold one user, so sharing it would
# have every profile sign the previous one out -- and profiles exist to keep
# accounts apart, which is why "msa" is per-profile too. The Store device is
# the PC's and none of that: a first sign-in copies it (xodus.share_device),
# so a profile takes none of the ten an account may hold. "wine-uwp" is the
# UWP builds' runtime and the Windows files it borrows; their prefix, which
# keeps the game's worlds and Xbox sign-in, is "wine-uwp-prefix" and stays
# the profile's own.
_SHARED_DIRS = ("games", "proton", "umu", "cache", "xodus", "xodus-xcurl",
                "xodus-webview", "wine-uwp")


def _display_name(name):
    """A profile name as it is kept: trimmed, its accents composed."""
    return unicodedata.normalize("NFC", str(name).strip())


def name_key(name):
    """A profile name as it is compared: case and Unicode form aside, so
    "élodie" typed in a terminal finds "Élodie" whichever way either was
    composed."""
    folded = unicodedata.normalize("NFKC", str(name).strip()).casefold()
    return unicodedata.normalize("NFKC", folded)


def _name_problem(display):
    """Why a profile cannot be called ``display``, in a sentence; None
    when it can.

    Letters and digits of any language, then spaces, '.', '_' and '-'.
    The marks some scripts write letters with (Devanagari's vowel signs,
    say) count with their letter. Nothing a path, a shell or a desktop
    entry gives a meaning to gets in. Each rule says itself: one sentence
    for all of them told someone who typed ".minecraft" or "-me-" to use
    only letters, numbers, '.', '_' or '-', which is what they had done.
    """
    if not display:
        return "A profile needs a name."
    if len(display) > _NAME_LENGTH:
        return f"A profile name is at most {_NAME_LENGTH} characters long."
    for ch in display:
        if not (ch.isalnum() or ch in _NAME_PUNCTUATION
                or unicodedata.category(ch).startswith("M")):
            if ch in "\r\n":
                shown = "A line break"
            elif ch == "\t":
                shown = "A tab"
            elif ch.isprintable() and not ch.isspace():
                shown = f"'{ch}'"
            else:
                shown = f"The character U+{ord(ch):04X}"
            return (f"{shown} cannot be in a profile name: use letters, "
                    "numbers, spaces, '.', '_' or '-'.")
    if not display[0].isalnum():
        return "A profile name starts with a letter or a number."
    if ".." in display:
        return "A profile name cannot have two dots in a row."
    return None


def profile_slug(name):
    """The folder name of the profile called ``name``: ASCII, whatever the
    name is written in.

    Accented Latin letters lose their accents ("Élodie 1" is elodie-1),
    and ASCII names keep the folder they always had. Letters with no Latin
    spelling (Cyrillic, CJK...) add a short digest of the name, so that
    two such profiles never share a folder: "Игрок" is profile-<digest>.
    """
    display = _display_name(name)
    problem = _name_problem(display)
    if problem:
        raise BolError(problem)
    decomposed = unicodedata.normalize("NFKD", display.casefold())
    kept = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-z0-9]+", "-",
                  kept.encode("ascii", "ignore").decode("ascii")).strip("-")
    if any(ch.isalnum() and not ch.isascii() for ch in kept):
        digest = hashlib.sha256(
            name_key(display).encode("utf-8")).hexdigest()[:8]
        slug = f"{slug}-{digest}" if slug else f"profile-{digest}"
    if not slug:
        raise BolError("The profile name does not contain a usable identifier.")
    return slug


def check_profile_name(name, base_data=None, renaming=None):
    """Refuse a name create_profile, or rename_profile for the profile
    called ``renaming``, would refuse, with the message it would give.

    Asked by the dialog that takes the name, which stays open on a refusal
    rather than losing what was typed. Returns the folder name.
    """
    display = _display_name(name)
    slug = profile_slug(display)
    if slug == "default":
        raise BolError(_RESERVED_NAME)
    folder = profiles_root(base_data) / slug
    if renaming is not None:
        if slug != profile_slug(renaming) and folder.exists():
            raise BolError(f"A profile named '{display}' already exists.")
        return slug
    try:
        existing = _read_metadata(folder)
    except (OSError, ValueError):
        return slug     # free, or a folder create_profile completes
    if existing.get("name") != display:
        raise BolError(
            f"Profile identifier '{slug}' is already used by "
            f"'{existing.get('name', 'another profile')}'."
        )
    return slug


def _metadata_path(profile_dir):
    return Path(profile_dir) / "profile.json"


def _read_metadata(profile_dir):
    """A profile's profile.json, as the object it is.

    ValueError when it is not one: a valid JSON file that holds a list,
    null or a string passed for a profile, then raised AttributeError at
    its first .get(): creating it again, and the launcher's own window
    started in it, which asks which profile it is in, failed on it, where
    a damaged one is said to be unreadable or taken for none.
    """
    metadata = json.loads(
        _metadata_path(profile_dir).read_text(encoding="utf-8"))
    if not isinstance(metadata, dict):
        raise ValueError(f"{_metadata_path(profile_dir)} holds no profile")
    return metadata


def _profile_base(base_data=None):
    base = Path(DATA if base_data is None else base_data).expanduser().resolve()
    if base_data is not None or base.parent.name != "profiles":
        return base
    try:
        metadata = _read_metadata(base)
    except (OSError, ValueError):
        return base
    if metadata.get("name") and metadata.get("slug") == base.name:
        return base.parent.parent
    return base


def profiles_root(base_data=None):
    return _profile_base(base_data) / "profiles"


def _ensure_shared_link(profile_dir, base_data, name):
    target_path = Path(base_data) / name
    if target_path.is_symlink():
        if not target_path.is_dir():
            raise BolError(f"Shared profile target is a dangling link: {target_path}")
    elif target_path.exists():
        if not target_path.is_dir():
            raise BolError(f"Shared profile target is not a directory: {target_path}")
    else:
        # Another profile process may win this shared-link creation race.
        target_path.mkdir(parents=True, exist_ok=True)
    target = target_path.resolve()
    link = Path(profile_dir) / name
    if link.is_symlink():
        if not link.is_dir():
            raise BolError(f"Profile shared path is a dangling link: {link}")
        if link.resolve() != target:
            raise BolError(f"Profile shared path points elsewhere: {link}")
        return
    if link.exists():
        raise BolError(f"Profile shared path is not a symlink: {link}")
    link.symlink_to(target, target_is_directory=True)


def _environ_uses_profile_home(environ, profile_dir):
    """Match an exact NUL-delimited BOL_HOME entry."""
    target = b"BOL_HOME=" + os.fsencode(str(Path(profile_dir).resolve()))
    return target in environ.split(b"\0")


def profile_processes(profile_dir):
    """Return live PIDs running BedrockOnLinux with this exact BOL_HOME."""
    found = []
    for pdir in Path("/proc").glob("[0-9]*"):
        try:
            if _environ_uses_profile_home(
                    pdir.joinpath("environ").read_bytes(), profile_dir):
                pid = int(pdir.name)
                if pid != os.getpid():
                    found.append(pid)
        except Exception:
            continue
    return sorted(set(found))


def require_profile_idle(profile_dir, action="modify profile"):
    """Fail before a profile mutation while game or launcher processes are live."""
    p_dir = Path(profile_dir)
    pfx = p_dir / "compatdata" / "pfx"
    if pfx.is_dir():
        from .prefix import prefix_processes
        live_wine = prefix_processes(pfx)
        if live_wine:
            raise BolError(
                f"Cannot {action}: {len(live_wine)} Wine/Proton process(es) still "
                "use this profile. Close Minecraft or use 'Force stop Minecraft' first."
            )

    lock_path = filelock.lock_path(p_dir / ".launch.lock")
    if lock_path.exists():
        try:
            lock_fd = os.open(lock_path, os.O_RDWR, 0o600)
            try:
                filelock.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB,
                               p_dir / ".launch.lock")
            except BlockingIOError as exc:
                raise BolError(
                    f"Cannot {action}: a game session or preparation task is "
                    "currently active in this profile. Close Minecraft first."
                ) from exc
            finally:
                os.close(lock_fd)
        except OSError:
            pass

    live_gui = profile_processes(p_dir)
    if live_gui:
        raise BolError(
            f"Cannot {action}: {len(live_gui)} launcher window(s) are currently "
            "open for this profile. Close those windows first."
        )


@contextlib.contextmanager
def _creation_lock(root, slug):
    """Hold the lock creating or deleting the profile ``slug`` takes, and
    remove its file once done.

    The file stayed in profiles/ for good, one ".<slug>.create.lock" for
    every profile ever made, deleted ones too. It goes now while it is
    still held; one who waited on it meanwhile holds a file no longer
    there, so takes the lock again on the one in place.
    """
    root.mkdir(parents=True, exist_ok=True)
    lock_path = filelock.lock_path(root / f".{slug}.create.lock")
    while True:
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                os.fchmod(lock_fd, 0o600)
            except OSError:
                pass
            filelock.flock(lock_fd, fcntl.LOCK_EX, lock_path)
            held = os.fstat(lock_fd)
            try:
                current = os.stat(lock_path)
            except FileNotFoundError:
                current = None
        except BaseException:
            os.close(lock_fd)
            raise
        if current is not None and (current.st_dev, current.st_ino) == (
                held.st_dev, held.st_ino):
            break
        os.close(lock_fd)
    try:
        yield
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass
        os.close(lock_fd)


def create_profile(name, base_data=None):
    """Create an account/prefix-isolated profile while sharing large assets."""
    display = _display_name(name)
    slug = profile_slug(display)
    if slug == "default":
        raise BolError(_RESERVED_NAME)
    base = _profile_base(base_data)
    root = profiles_root(base)
    profile_dir = root / slug
    with _creation_lock(root, slug):
        profile_dir.mkdir(mode=0o700, exist_ok=True)
        try:
            os.chmod(profile_dir, 0o700)
        except OSError:
            pass

        # Re-creating an existing profile repairs it: an interrupted creation
        # leaves a directory with no metadata, and a profile made before a
        # release that shares one more directory still misses that link.
        metadata_path = _metadata_path(profile_dir)
        if metadata_path.exists():
            try:
                existing = _read_metadata(profile_dir)
            except Exception as exc:
                raise BolError(
                    f"Profile metadata is unreadable: {metadata_path}"
                ) from exc
            if existing.get("name") != display:
                raise BolError(
                    f"Profile identifier '{slug}' is already used by "
                    f"'{existing.get('name', 'another profile')}'."
                )

        for directory in _SHARED_DIRS:
            _ensure_shared_link(profile_dir, base, directory)

        fd, staged_name = tempfile.mkstemp(
            prefix=".profile-", suffix=".json", dir=profile_dir
        )
        staged = Path(staged_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"name": display, "slug": slug}, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(staged, 0o600)
            os.replace(staged, metadata_path)
        finally:
            staged.unlink(missing_ok=True)
        return profile_dir


def list_profiles(base_data=None):
    root = profiles_root(base_data)
    if not root.is_dir():
        return []
    found = []
    for metadata in root.glob("*/profile.json"):
        try:
            item = _read_metadata(metadata.parent)
            item["path"] = str(metadata.parent)
            if item.get("name") and item.get("slug"):
                found.append(item)
        except Exception:
            continue
    found.sort(key=lambda p: str(p.get("name", "")).lower())
    return found


def find_profile(name, base_data=None):
    """The folder of the profile called ``name``, or None for Default.

    By the name the Profiles page shows, in any case, or by its folder's
    name: what a Steam launch option names is typed by hand (#397).
    """
    display = str(name).strip()
    wanted = name_key(display)
    if wanted in ("", "default"):
        return None
    profiles = list_profiles(base_data)
    for item in profiles:
        if wanted in (name_key(item.get("name")), name_key(item.get("slug"))):
            return Path(item["path"])
    names = ", ".join(["Default"] + [str(item["name"]) for item in profiles])
    raise BolError(f"There is no profile called '{display}'. The profiles "
                   f"are: {names}.")


def _let_owner_change(path):
    try:
        mode = os.lstat(path).st_mode
        if (mode & 0o700) != 0o700:
            os.chmod(path, (mode & 0o7777) | 0o700)
    except OSError:
        pass


def _remove_profile_folder(profile_dir):
    """Remove a profile's folder, its metadata last.

    A read-only folder in it (a world copied from a read-only drive, say)
    stopped shutil.rmtree half-way on "[Errno 13] Permission denied", with
    profile.json already gone: the profile left the list while most of it
    stayed on the drive, out of reach. Its folders are made the owner's to
    change first, never through a link, and the metadata goes last, so
    that a profile something still holds stays listed, to be deleted again.
    """
    profile_dir = Path(profile_dir)
    _let_owner_change(profile_dir)
    for folder, subfolders, _files in os.walk(profile_dir):
        for name in subfolders:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                _let_owner_change(path)
    metadata = _metadata_path(profile_dir)
    for item in profile_dir.iterdir():
        if item == metadata:
            continue
        if item.is_dir() and not item.is_symlink():
            shutil.rmtree(item)
        else:
            item.unlink()
    metadata.unlink(missing_ok=True)
    if profile_dir.is_symlink():
        # A profile folder moved to another drive and linked back: what it
        # held went above, through the link. rmdir() refused the link
        # ("Not a directory") and the deletion was said to have failed, the
        # profile "still listed" when it no longer was. The link goes, and
        # the folder it led to once it is empty.
        target = profile_dir.resolve()
        profile_dir.unlink()
        try:
            target.rmdir()
        except OSError:
            pass
    else:
        profile_dir.rmdir()


def delete_profile(name, base_data=None, applications_dir=None):
    """Delete an isolated profile directory and its shortcuts."""
    display = _display_name(name)
    slug = profile_slug(display)
    if slug == "default":
        raise BolError("The main 'Default' profile cannot be deleted.")
    base = _profile_base(base_data)
    root = profiles_root(base)
    profile_dir = root / slug
    if not profile_dir.is_dir():
        raise BolError(f"Profile '{display}' does not exist.")

    require_profile_idle(profile_dir, f"delete profile '{display}'")

    with _creation_lock(root, slug):
        for item in profile_dir.iterdir():
            if item.is_symlink():
                try:
                    item.unlink()
                except OSError:
                    pass

        try:
            _remove_profile_folder(profile_dir)
        except OSError as exc:
            where = exc.filename or profile_dir
            raise BolError(
                f"Profile '{display}' was not deleted entirely: {where} "
                f"cannot be removed ({exc.strerror or exc}). It is still "
                "listed: close what uses it, then delete it again.") from exc

    apps = Path(applications_dir or (XDG_DATA_HOME / "applications"))
    for pattern in (f"{APP}-profile-{slug}.desktop", f"{APP}-play-{slug}.desktop"):
        (apps / pattern).unlink(missing_ok=True)
    # The shortcuts that played in it would start nothing any more (#392).
    try:
        from .shortcuts import profile_deleted
        profile_deleted(slug, base)
    except Exception:  # noqa: BLE001 - the profile itself is gone
        pass
    return True


def rename_profile(old_name, new_name, base_data=None, applications_dir=None):
    """Rename the display name and directory of an existing profile."""
    old_display = _display_name(old_name)
    old_slug = profile_slug(old_display)
    if old_slug == "default":
        raise BolError("The main 'Default' profile cannot be renamed.")

    new_display = _display_name(new_name)
    new_slug = profile_slug(new_display)
    if new_slug == "default":
        raise BolError(_RESERVED_NAME)

    base = _profile_base(base_data)
    root = profiles_root(base)
    old_dir = root / old_slug
    new_dir = root / new_slug

    if not old_dir.is_dir():
        raise BolError(f"Profile '{old_display}' does not exist.")

    if new_slug != old_slug and new_dir.exists():
        raise BolError(f"A profile named '{new_display}' already exists.")

    require_profile_idle(old_dir, f"rename profile '{old_display}'")

    if new_slug != old_slug:
        old_dir.rename(new_dir)
        target_dir = new_dir
    else:
        target_dir = old_dir

    fd, staged_name = tempfile.mkstemp(
        prefix=".profile-", suffix=".json", dir=target_dir
    )
    staged = Path(staged_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"name": new_display, "slug": new_slug}, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(staged, 0o600)
        os.replace(staged, _metadata_path(target_dir))
    finally:
        staged.unlink(missing_ok=True)

    if new_slug != old_slug:
        # Shortcuts name the profile they play in by its folder (#392).
        try:
            from .shortcuts import profile_renamed
            profile_renamed(old_slug, new_slug, base)
        except Exception:  # noqa: BLE001 - the rename itself is done
            pass

    apps = Path(applications_dir or (XDG_DATA_HOME / "applications"))
    old_prof_desktop = apps / f"{APP}-profile-{old_slug}.desktop"
    old_play_desktop = apps / f"{APP}-play-{old_slug}.desktop"

    if new_slug != old_slug:
        had_prof_desktop = old_prof_desktop.exists()
        had_play_desktop = old_play_desktop.exists()
        old_prof_desktop.unlink(missing_ok=True)
        old_play_desktop.unlink(missing_ok=True)
        if had_prof_desktop and profile_shortcuts_supported():
            try:
                write_profile_shortcut(
                    new_display, profile_dir=target_dir, applications_dir=apps
                )
            except Exception:
                pass
        if had_play_desktop and profile_shortcuts_supported():
            try:
                write_play_shortcut(
                    profile_name=new_display, profile_dir=target_dir,
                    applications_dir=apps
                )
            except Exception:
                pass
    else:
        if old_prof_desktop.exists() and profile_shortcuts_supported():
            try:
                write_profile_shortcut(
                    new_display, profile_dir=target_dir, applications_dir=apps
                )
            except Exception:
                pass
        if old_play_desktop.exists() and profile_shortcuts_supported():
            try:
                write_play_shortcut(
                    profile_name=new_display, profile_dir=target_dir,
                    applications_dir=apps
                )
            except Exception:
                pass

    return target_dir



def _desktop_quote(value):
    escaped = str(value)
    # Desktop Exec fields require doubled percent signs for literal values.
    escaped = escaped.replace("%", "%%")
    for old, new in (("\\", "\\\\"), ('"', '\\"'), ("`", "\\`"),
                     ("$", "\\$")):
        escaped = escaped.replace(old, new)
    return f'"{escaped}"'


def profile_shortcuts_supported(environ=None, info_path=Path("/.flatpak-info")):
    """Whether this package can install host-visible profile shortcuts."""
    source = os.environ if environ is None else environ
    return not (
        source.get("FLATPAK_ID") or Path(info_path).is_file()
    )


def require_profile_shortcuts_supported(
        environ=None, info_path=Path("/.flatpak-info")):
    if not profile_shortcuts_supported(environ, info_path):
        raise BolError(
            "Isolated profile shortcuts cannot be installed from the Flatpak "
            "sandbox. Use the AppImage, .deb or native package for the "
            "multi-profile Steam shortcut workflow."
        )


def require_shortcuts_supported(
        environ=None, info_path=Path("/.flatpak-info")):
    if not profile_shortcuts_supported(environ, info_path):
        raise BolError(
            "Shortcuts cannot be written from the Flatpak sandbox: neither "
            "the host desktop nor Steam can see the sandbox's private "
            "applications directory. This build already offers the same "
            "launch from the app menu entry's 'Play without the launcher' "
            "action, and Steam can run it as a non-Steam game with the "
            f"command: flatpak run {FLATPAK_APP_ID} play"
        )


def launcher_executable(explicit=None):
    if explicit:
        return str(Path(explicit).expanduser().resolve())
    # AppImage shortcuts must target APPIMAGE, not the temporary mount.
    appimage = os.environ.get("APPIMAGE", "").strip()
    if appimage:
        candidate = Path(appimage).expanduser()
        if candidate.is_file():
            return str(candidate.resolve())
    installed = shutil.which(APP)
    if installed:
        return installed
    return str(Path(sys.argv[0]).expanduser().resolve())


def wrapped_launcher(environ=None):
    """The program a package put around this launcher, or None.

    The Nix flake runs the launcher inside steam-run, where the first
    launcher on PATH is the one without it. What is written for later, a
    menu entry or a command for Steam, has to start the outer one, which the
    package names in BOL_LAUNCHER. A link to it on PATH comes first: an
    upgrade keeps the link and drops the store path.
    """
    env = os.environ if environ is None else environ
    named = env.get("BOL_LAUNCHER", "").strip()
    if not named or not Path(named).is_file():
        return None
    for folder in env.get("PATH", "").split(os.pathsep):
        link = Path(folder, APP)
        try:
            if folder and link != Path(named) and link.samefile(named):
                return str(link)
        except OSError:
            continue
    return named


def _entry_executable(explicit=None):
    """The launcher to name in what another program starts later."""
    return (not explicit and wrapped_launcher()) \
        or launcher_executable(explicit)


def _launcher_argv(exe, *arguments):
    """Run the launcher at `exe` with `arguments`, under this interpreter if
    it is a Python script. Guix's wrap-program puts a shell script by that
    name on PATH and Nix's makeBinaryWrapper a program, and Python can read
    neither."""
    if exe.endswith(".py") or (Path(exe).name == APP
                               and is_python_script(exe)):
        return [sys.executable, exe, *arguments]
    return [exe, *arguments]


def _gui_command(exe):
    return _launcher_argv(exe, "gui")


def is_python_script(path):
    """Whether Python can run the launcher's file at `path`: a script of its
    own or a .pyz, not a wrapper around one."""
    try:
        with open(path, "rb") as script:
            first = script.readline(256)
    except OSError:
        return True
    if first.startswith(b"\x7fELF"):
        return False
    return not first.startswith(b"#!") or b"python" in first


def _desktop_command(argument, profile_dir=None, executable=None):
    """Exec field running one launcher command, optionally profile-scoped."""
    prefix = ("env BOL_HOME=" + _desktop_quote(profile_dir) + " "
              if profile_dir is not None else "")
    return (prefix + _desktop_quote(_entry_executable(executable))
            + " " + argument)


def _shell_command(argument, profile_dir=None, executable=None):
    """Shell-display form of the same command, for Steam's target field."""
    prefix = (f"BOL_HOME={shlex.quote(str(Path(profile_dir).resolve()))} "
              if profile_dir is not None else "")
    return (prefix + shlex.quote(_entry_executable(executable))
            + " " + argument)


def _exec_string(command):
    """``command``, quoted for Exec, written as a desktop entry string.

    The string escapes come on top of the quoting, as the Desktop Entry
    specification has it: a backslash the quoting wrote is two in the
    file, and a line break or a tab is \\n or \\t. Written as it was,
    a '$' or '"' in the launcher's path left a menu entry GIO could not
    run, and a line break ended the Exec line there: what followed it in
    the path ("Exec=...") was read as a key of its own.
    """
    return (str(command).replace("\\", "\\\\").replace("\n", "\\n")
            .replace("\t", "\\t").replace("\r", "\\r"))


def _write_desktop_entry(entry, name, comment, command):
    def one_line(value):
        return str(value).replace("\n", " ").replace("\r", " ")

    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={one_line(name)}\n"
        f"Comment={one_line(comment)}\n"
        f"Exec={_exec_string(command)}\n"
        "Icon=bedrock-on-linux\n"
        "Terminal=false\n"
        "Categories=Game;\n",
        encoding="utf-8",
    )
    os.chmod(entry, 0o644)
    return entry


def write_profile_shortcut(
        name, profile_dir=None, base_data=None, applications_dir=None,
        executable=None):
    """Write a desktop entry Steam can add as a distinct non-Steam game."""
    # Host desktop and Steam cannot see Flatpak's private applications path.
    if applications_dir is None:
        require_profile_shortcuts_supported()
    display = _display_name(name)
    slug = profile_slug(display)
    directory = Path(profile_dir or create_profile(display, base_data))
    apps = Path(applications_dir or (XDG_DATA_HOME / "applications"))
    apps.mkdir(parents=True, exist_ok=True)
    return _write_desktop_entry(
        apps / f"{APP}-profile-{slug}.desktop",
        f"{PRETTY} — {display}",
        f"Isolated Xbox profile: {display}",
        _desktop_command("gui", directory, executable),
    )


def write_play_shortcut(
        profile_name=None, profile_dir=None, base_data=None,
        applications_dir=None, executable=None):
    """Write a desktop entry that starts Minecraft with no launcher window.

    It runs the same guarded launch as the PLAY button, so it needs an
    installation the launcher has already prepared; see
    `bol.launch.direct_launch_readiness`.
    """
    if applications_dir is None:
        require_shortcuts_supported()
    directory = None if profile_dir is None else Path(profile_dir)
    suffix = ""
    name = "Minecraft Bedrock"
    comment = f"Start Minecraft directly, without the {PRETTY} window"
    if profile_name is not None:
        display = _display_name(profile_name)
        suffix = "-" + profile_slug(display)
        if directory is None:
            directory = Path(create_profile(display, base_data))
        name = f"Minecraft Bedrock — {display}"
        comment = (f"Start Minecraft directly for the {display} profile, "
                   f"without the {PRETTY} window")
    apps = Path(applications_dir or (XDG_DATA_HOME / "applications"))
    apps.mkdir(parents=True, exist_ok=True)
    return _write_desktop_entry(
        apps / f"{APP}-play{suffix}.desktop",
        name,
        comment,
        _desktop_command("play", directory, executable),
    )


def profile_launch_command(profile_dir, executable=None):
    """Shell-display form for adding a profile directly to Steam."""
    return _shell_command("gui", profile_dir, executable)


def play_launch_command(profile_dir=None, executable=None):
    """Shell-display form of the launcher-free launch, for Steam."""
    return _shell_command("play", profile_dir, executable)


def current_profile_info(base_data=None):
    """Return metadata for the active profile, or 'Default' for the main root."""
    base = Path(DATA if base_data is None else base_data).expanduser().resolve()
    if base.parent.name == "profiles":
        try:
            metadata = _read_metadata(base)
            if metadata.get("name") and metadata.get("slug") == base.name:
                return {
                    "name": metadata["name"],
                    "slug": metadata["slug"],
                    "path": str(base),
                }
        except (OSError, ValueError, TypeError):
            pass
    return {
        "name": "Default",
        "slug": "default",
        "path": None,
    }


def current_profile_name(base_data=None):
    """Return the display name of the currently active profile."""
    return current_profile_info(base_data)["name"]


def relaunch_with_profile(profile_path=None, base_data=None, executable=None):
    """Relaunch the launcher GUI in the target profile's environment."""
    from .config import DEFAULT_DATA
    base_root = _profile_base(base_data)
    env = dict(os.environ)
    if profile_path:
        env["BOL_HOME"] = str(Path(profile_path).expanduser().resolve())
    else:
        if base_root.resolve() != DEFAULT_DATA.resolve():
            env["BOL_HOME"] = str(base_root.resolve())
        else:
            env.pop("BOL_HOME", None)

    args = _gui_command(launcher_executable(explicit=executable))

    os.environ.clear()
    os.environ.update(env)

    try:
        os.execv(args[0], args)
    except OSError:
        import subprocess
        subprocess.Popen(args, env=env)
        sys.exit(0)


def open_profile_window(profile_path=None, base_data=None, executable=None):
    """Spawn a new launcher GUI window for the target profile."""
    from .config import DEFAULT_DATA
    base_root = _profile_base(base_data)
    env = dict(os.environ)
    if profile_path:
        env["BOL_HOME"] = str(Path(profile_path).expanduser().resolve())
    else:
        if base_root.resolve() != DEFAULT_DATA.resolve():
            env["BOL_HOME"] = str(base_root.resolve())
        else:
            env.pop("BOL_HOME", None)

    args = _gui_command(launcher_executable(explicit=executable))

    return subprocess.Popen(
        args,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _profile_environment(profile_path=None, base_data=None):
    """This process's environment, pointed at a profile (None: Default)."""
    from .config import DEFAULT_DATA
    base_root = _profile_base(base_data)
    env = dict(os.environ)
    if profile_path:
        env["BOL_HOME"] = str(Path(profile_path).expanduser().resolve())
    elif base_root.resolve() != DEFAULT_DATA.resolve():
        env["BOL_HOME"] = str(base_root.resolve())
    else:
        env.pop("BOL_HOME", None)
    return env


def profile_home(profile_path=None, base_data=None):
    """Where a profile keeps its data: its folder, or the main root."""
    if profile_path:
        return Path(profile_path).expanduser().resolve()
    return _profile_base(base_data)


def start_profile_game(profile_path=None, hidden=False, base_data=None,
                       executable=None):
    """Start Minecraft for a profile in a launcher process of its own.

    Every profile plays in its own process: its prefix, its account and its
    locks are that process's ``BOL_HOME``. The game it starts shows up in
    the list of running instances (bol.instances), from where it can be
    hidden, shown and closed. A launch that fails says so in a desktop
    notification, like a launcher-free shortcut.
    """
    arguments = ["play"] + (["--hidden"] if hidden else [])
    return subprocess.Popen(
        _launcher_argv(launcher_executable(explicit=executable), *arguments),
        env=_profile_environment(profile_path, base_data),
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def profile_account(profile_path=None, base_data=None):
    """The Xbox account a profile is signed in with, read from its files.

    ``{"signed_in": bool, "gamertag": str or None}``. The gamertag is only
    known once a launch has signed that account in to Xbox Live.
    """
    home = profile_home(profile_path, base_data)
    signed_in = False
    try:
        token = json.loads(
            (home / "msa" / "token.json").read_text(encoding="utf-8"))
        # The same test as bol.auth.msa_signed_in(), on another profile's
        # file: a token from before #386 is no account.
        from .auth import XODUS_XBL_TOKEN
        signed_in = bool(isinstance(token, dict)
                         and token.get("refresh_token") == XODUS_XBL_TOKEN)
    except (OSError, ValueError):
        pass
    gamertag = None
    if signed_in:
        try:
            device = json.loads((home / "winegdk-preauth" / "device.json")
                                .read_text(encoding="utf-8"))
            from .auth import shown_gamertag
            gamertag = shown_gamertag(device)
        except (OSError, ValueError):
            pass
    return {"signed_in": signed_in, "gamertag": gamertag}


def profile_build(profile_path=None, base_data=None):
    """The build a profile would start next, named as the version list
    beside PLAY names it ("26.60", "26.70.20  ·  BETA", "Dungeons  ·
    1.17.0.0"); or None when it has none selected."""
    home = profile_home(profile_path, base_data)
    try:
        settings = json.loads(
            (home / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    game_dir = settings.get("game_dir") if isinstance(settings, dict) else None
    if not game_dir:
        return None
    folder = Path(str(game_dir))
    if not folder.is_dir():
        return None
    # It said "Release 1.26.60.5", "Uwp 1.21.51" or "Dungeons current": the
    # folder names, not the game's.
    from .games import build_label  # noqa: PLC0415
    return build_label(folder)
