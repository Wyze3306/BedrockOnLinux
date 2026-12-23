"""Install and validate the reviewed prebuilt WineGDK engine."""
# SPDX-License-Identifier: MIT

import dataclasses
import errno
import os
import posixpath
import re
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from . import engine_arch
from .config import (
    CACHE,
    FILES_TAG,
    PROTON_DIR,
    WINEGDK_ARCHIVE_SHA256,
    WINEGDK_ARM64_ARCHIVE_SHA256,
    WINEGDK_ARM64_BUILD_REV,
    WINEGDK_ARM64_OUT,
    WINEGDK_BUILD_REV,
    WINEGDK_OUT,
    WINEGDK_PREBUILT_REPO,
)
from .engine_arch import Engine
from .engine_lock import managed_engine_lock
from .log import die, info, ok, warn
from .proton import patch_proton
from .util import (
    AssetMissing,
    download,
    download_failure_reason,
    download_first,
    files_url,
    gh_releases,
    https_proxy_in_use,
    load_settings,
    release_asset_url,
    remove_path,
    save_settings,
    sha256_file,
)

# What the engine archive's download is called: the name PLAY's bar knows it
# by, to read "Downloading the game engine…" rather than the game's (#481).
ENGINE_LABEL = "Game engine"


def _data_filter_misreads_links():
    """Whether this Python's tarfile ``data`` filter checks a symlink's
    target from the extraction root instead of from the link's directory.

    That is CPython gh-107845: the filter as first released (3.8.17, 3.9.17,
    3.10.12, 3.11.4) joined ``linkname`` to the destination itself, so a
    correct relative link deep in the tree -- the engine's
    ``default_pfx/drive_c/.../ADO/msado15.dll -> ../../../../../../../lib/wine/...``
    -- looked like it climbed out of it. 3.10.13, 3.11.5 and 3.12 fixed it,
    but Ubuntu 22.04 (Linux Mint 21, Pop!_OS 22.04, Zorin 17) still ships
    3.10.12, where every engine archive was refused (#426).
    """
    probe = tarfile.TarInfo("bol-probe/link")
    probe.type = tarfile.SYMTYPE
    probe.linkname = "../target"
    try:
        tarfile.data_filter(probe, os.path.join(os.sep, "bol-tar-probe", "dest"))
    except Exception:
        return True
    return False


def _engine_data_filter(member, dest_path):
    """tarfile's ``data`` filter with gh-107845 fixed, for the Pythons whose
    own filter has it (_data_filter_misreads_links): the ``tar`` filter's
    checks (no absolute or escaping member name, no setuid/setgid or
    group/other write bits), then the ``data`` filter's own ones, a symlink's
    target resolved from the link's own directory as fixed Pythons do."""
    member = tarfile.tar_filter(member, dest_path)
    if member is None:
        return None
    dest = os.path.realpath(os.fspath(dest_path))
    if member.issym():
        if os.path.isabs(member.linkname):
            raise tarfile.AbsoluteLinkError(member)
        target = os.path.realpath(os.path.join(
            dest, os.path.dirname(member.name), member.linkname))
        if os.path.commonpath([target, dest]) != dest:
            raise tarfile.LinkOutsideDestinationError(member, target)
    elif not (member.isreg() or member.isdir()):
        raise tarfile.SpecialFileError(member)
    attrs = {"uid": None, "gid": None, "uname": None, "gname": None}
    if member.mode is not None:
        if member.isreg():
            mode = member.mode
            if not mode & 0o100:
                mode &= ~0o111
            attrs["mode"] = mode | 0o600
        else:
            attrs["mode"] = None
    return member.replace(**attrs, deep=False)


def _extract_archive(archive, destination: Path):
    """Extract a trusted engine archive without permitting path escapes.

    The data filter also validates links and special files.  Keep a lexical
    traversal check for supported older Python versions where that filter is
    unavailable, and use a corrected copy of it where it misreads relative
    symlinks (_data_filter_misreads_links).
    """
    members = archive.getmembers()
    symlinks = set()
    names = set()
    for member in members:
        raw_name = member.name
        name = posixpath.normpath(raw_name)
        pure = PurePosixPath(name)
        if (not raw_name or name in ("", ".") or pure.is_absolute()
                or name == ".." or name.startswith("../")):
            raise ValueError(f"unsafe path in engine archive: {raw_name}")
        if name in names:
            raise ValueError(f"duplicate path in engine archive: {raw_name}")
        names.add(name)
        if not (member.isfile() or member.isdir() or member.issym()):
            # Managed engines are packed with --hard-dereference. Rejecting
            # hard links and special/PAX-only members keeps extraction safe
            # on Python < 3.12.
            raise ValueError(f"unsupported entry in engine archive: {raw_name}")
        if member.issym():
            target = member.linkname
            if not target or PurePosixPath(target).is_absolute():
                raise ValueError(
                    f"unsafe symlink in engine archive: {raw_name} -> {target}")
            resolved = posixpath.normpath(
                posixpath.join(posixpath.dirname(name), target))
            if resolved == ".." or resolved.startswith("../"):
                raise ValueError(
                    f"unsafe symlink in engine archive: {raw_name} -> {target}")
            symlinks.add(name)

    # A regular member below a path that the archive itself makes a symlink can
    # otherwise make old tarfile versions write through that link.
    for name in names:
        parts = PurePosixPath(name).parts
        for end in range(1, len(parts)):
            if PurePosixPath(*parts[:end]).as_posix() in symlinks:
                raise ValueError(
                    f"archive member is nested below a symlink: {name}")

    if hasattr(tarfile, "data_filter"):
        archive.extractall(
            destination, members=members,
            filter=(_engine_data_filter if _data_filter_misreads_links()
                    else "data"))
    else:
        archive.extractall(destination, members=members)


def engine_for(arch, chosen=True, settings=None):
    """The managed engine of ``arch``, from the pins of this module.

    Both engines share PROTON_DIR, the cache and the one engine lock; each
    has its own directory, archive name and rollback, so installing one
    never touches the other's tree. The x86-64 one is the revision the
    player chose in Settings when there is one (bol.engine_arch.chosen_rev),
    unless ``chosen`` is False.
    """
    if arch == engine_arch.ARM64EC:
        return Engine(engine_arch.ARM64EC, WINEGDK_ARM64_BUILD_REV,
                      WINEGDK_ARM64_ARCHIVE_SHA256, WINEGDK_ARM64_OUT)
    if chosen:
        return engine_arch.x86_engine(
            WINEGDK_BUILD_REV, WINEGDK_ARCHIVE_SHA256, WINEGDK_OUT,
            settings=load_settings() if settings is None else settings)
    return Engine(engine_arch.X86_64, WINEGDK_BUILD_REV,
                  WINEGDK_ARCHIVE_SHA256, WINEGDK_OUT)


def active_engine(settings=None):
    """The managed engine this computer runs now (bol.engine_arch)."""
    settings = load_settings() if settings is None else settings
    return engine_for(engine_arch.active(settings), settings=settings)


_ENGINE_ASSET_RE = re.compile(r"GDK-Proton-xuser-(.+)\.tar\.gz")


def _rev_order(rev):
    """Sorts ``wow64-archs-native9`` before ``wow64-archs-native28``."""
    return [int(part) if part.isdigit() else part
            for part in re.split(r"(\d+)", rev)]


def published_engines(ignore_cache=False):
    """The x86-64 engine revisions this repository published, newest first.

    Each is ``{"rev", "date", "pinned", "newer"}``: ``pinned`` is the one
    this launcher was made with, ``newer`` one published after it that a
    later launcher may pin. Only engines with their SHA-256 published beside
    them are listed: a chosen revision is checked against it. Read from the
    launcher's file store and from the engine-<rev> releases made before it.
    """
    found = {}
    for release in gh_releases(WINEGDK_PREBUILT_REPO, fetch_all=True,
                               ignore_cache=ignore_cache):
        tag = release.get("tag_name") or ""
        if release.get("draft") or not (tag == FILES_TAG
                                        or tag.startswith("engine-")):
            continue
        assets = {a.get("name"): a for a in release.get("assets") or ()
                  if isinstance(a, dict)}
        for name, asset in assets.items():
            match = _ENGINE_ASSET_RE.fullmatch(name or "")
            if not match or name + ".sha256" not in assets:
                continue
            rev = engine_arch.valid_rev(match.group(1))
            if (not rev or rev.startswith("arm64ec")
                    or rev == WINEGDK_ARM64_BUILD_REV):
                continue
            if tag != FILES_TAG and tag != "engine-" + rev:
                continue
            date = (asset.get("created_at") or release.get("published_at")
                    or "")[:10]
            if rev not in found or date > found[rev]:
                found[rev] = date
    pinned = _rev_order(WINEGDK_BUILD_REV)
    return [{"rev": rev, "date": found[rev],
             "pinned": rev == WINEGDK_BUILD_REV,
             "newer": _rev_order(rev) > pinned}
            for rev in sorted(found, key=_rev_order, reverse=True)]


def _verify_engine_archive(path: Path, eng=None):
    eng = eng or engine_for(engine_arch.X86_64)
    expected = eng.archive_sha256.strip().lower()
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise ValueError(
            "launcher has no valid SHA-256 pin for engine revision %s" %
            (eng.build_rev or "(none)"))
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError(
            "engine archive SHA-256 mismatch (expected %s, got %s)" %
            (expected, actual))


def _select_winegdk(eng):
    """Make ``eng`` this profile's engine. Writes the settings only."""
    s = load_settings()
    s["proton"] = str(eng.out)
    s["proton_tag"] = "winegdk"
    s["proton_source"] = "winegdk"
    # These fields mean "user-supplied engine" everywhere else.  Releases up
    # to 1.2.9 also used proton_dir for the managed canonical path, which made
    # custom_proton() suppress managed updates.  Wiring is the migration point:
    # once this function selects WineGDK, stale custom markers must disappear.
    s.pop("proton_dir", None)
    s.pop("proton_url", None)
    save_settings(s)


def _wire_winegdk(eng=None):
    """Select the managed WineGDK engine and apply its runtime patches."""
    eng = eng or engine_for(engine_arch.X86_64)
    _select_winegdk(eng)
    # combase/ntdll patching mutates the managed tree. Serialize it with engine
    # replacement and vkd3d activation so two launchers cannot patch a tree
    # while another process renames it.
    # The ARM64EC engine has no x86-64 code to patch: patch_proton checks
    # each DLL's machine and leaves ARM64/ARM64EC/ARM64X ones alone.
    with managed_engine_lock(PROTON_DIR):
        patch_proton(eng.out, strict=False)
    return eng.out


def use_engine_on_disk():
    """Select an engine that is already installed, without touching it.

    For a profile whose settings name no engine while another profile's game
    runs. Setup, which names it, needs the shared files to itself, so a
    profile made while a game was open could not start one: PLAY said
    "GDK-Proton missing" with the engine right there (#551). A game may be
    running on that engine, so nothing in it is checked or patched.

    The one this profile's settings ask for comes first. Returns its folder,
    or None when no engine is installed at all.
    """
    from . import cachyos
    settings = load_settings()
    engines = [active_engine(settings), engine_for(engine_arch.X86_64)]
    if engine_arch.chosen_rev(settings) == engine_arch.COMMUNITY:
        engines.insert(0, cachyos.engine_at(cachyos.OUT))
    for eng in engines:
        if (eng is not None and (eng.out / "proton").is_file()
                and (eng.out / "files").is_dir()):
            _select_winegdk(eng)
            return eng.out
    return None


def _validate_engine_candidate(root: Path, eng=None):
    """Reject an incomplete or mislabeled engine before touching the active one."""
    if not (root / "proton").is_file() or not (root / "files").is_dir():
        raise ValueError("archive has no complete Proton tree")
    if eng is not None and eng.community:
        # Another project's: no engine-manifest.json to read, and a stamp of
        # its own to hold it to.
        from . import cachyos
        cachyos.validate(root)
        return
    # Imported lazily so source-only development remains usable while the
    # validator is built alongside this installer.  Managed archives carry a
    # hash-pinned content manifest; it rejects revision, component or DLL-byte
    # mismatches before the active engine is touched.
    from .vkd3d import validate_engine_manifest
    eng = eng or engine_for(engine_arch.X86_64)
    validate_engine_manifest(
        root, eng.build_rev, enforce_pins=eng.reviewed,
        arch=eng.manifest_arch, reviewed=eng.reviewed)


def _recover_interrupted_engine_swap_locked(eng=None):
    """Recover a validated rollback left by a crash during atomic activation.

    The caller owns ``managed_engine_lock(PROTON_DIR)``.  A valid active engine
    tree is authoritative and makes an old rollback disposable.  If the active
    tree is absent or invalid but the rollback validates as the current pinned
    revision, restore it transactionally before any network lookup.  When
    neither validates, preserve both until a new candidate has itself been
    downloaded and validated; diagnostic leftovers are preferable to deleting
    the only recoverable bytes while offline.
    """
    eng = eng or engine_for(engine_arch.X86_64)
    out = eng.out
    backup = out.with_name("." + out.name + ".rollback")
    if not (backup.exists() or backup.is_symlink()):
        return

    active_exists = out.exists() or out.is_symlink()
    active_valid = False
    backup_valid = False
    active_error = backup_error = None
    if active_exists:
        try:
            _validate_engine_candidate(out, eng)
            active_valid = True
        except Exception as exc:
            active_error = exc
    try:
        _validate_engine_candidate(backup, eng)
        backup_valid = True
    except Exception as exc:
        backup_error = exc

    if active_valid:
        try:
            remove_path(backup)
        except OSError as exc:
            warn("Could not remove stale game-engine rollback: %s" % exc)
        return
    if not backup_valid:
        warn("Interrupted game-engine swap could not be auto-recovered "
             "(active: %s; rollback: %s); preserving both for replacement." %
             (active_error or "missing", backup_error))
        return

    displaced = out.with_name(
        "." + out.name + ".interrupted-invalid")
    if displaced.exists() or displaced.is_symlink():
        remove_path(displaced)
    if active_exists:
        out.replace(displaced)
    try:
        backup.replace(out)
    except Exception:
        if active_exists and (displaced.exists() or displaced.is_symlink()) \
                and not (out.exists() or out.is_symlink()):
            displaced.replace(out)
        raise
    else:
        if displaced.exists() or displaced.is_symlink():
            try:
                remove_path(displaced)
            except OSError as exc:
                warn("Recovered the game engine but could not remove the "
                     "invalid interrupted tree: %s" % exc)
        warn("Recovered the verified game engine after an interrupted update.")

def _activate_engine_locked(candidate: Path, eng=None):
    """Atomically activate a validated candidate while the stable lock is held."""
    out = (eng or engine_for(engine_arch.X86_64)).out
    out.parent.mkdir(parents=True, exist_ok=True)
    backup = out.with_name("." + out.name + ".rollback")

    # Recover a previous interrupted swap before attempting another one.
    if backup.exists() or backup.is_symlink():
        if not out.exists():
            backup.replace(out)
        else:
            remove_path(backup)

    had_current = out.exists() or out.is_symlink()
    if had_current:
        out.replace(backup)
    try:
        candidate.replace(out)
    except Exception:
        # rename(2) is atomic on this filesystem.  Nevertheless remove a path
        # left by an exotic filesystem before putting the known-good tree back.
        if out.exists() or out.is_symlink():
            remove_path(out)
        if had_current and (backup.exists() or backup.is_symlink()):
            backup.replace(out)
        raise
    else:
        if backup.exists() or backup.is_symlink():
            try:
                remove_path(backup)
            except OSError as exc:
                # The candidate is already atomically active. Cleanup failure
                # must not be reported as a rejected install (or make setup
                # die); recovery will validate the active tree and retry this
                # harmless stale rollback on the next invocation.
                warn("Could not remove old game-engine rollback: %s" % exc)


def _prune_stale_engine_archives(keep):
    """Drop the cached archives of every engine revision but ``keep``.

    ``keep`` is one archive name or several: the current revision of each
    engine (x86-64 and ARM64EC) stays, so switching between them on an ARM
    computer does not throw away the other's download.

    Each revision is an ~860 MB download kept in the cache, and nothing ever
    removed one once the launcher pinned the next: a machine that followed
    native13 through native17 carried 3.4 GiB of archives no launcher would
    open again. An update needs room for the new archive *and* its 2.5 GiB
    unpacked tree before the old tree is let go, so on a nearly full disk
    those leftovers were the difference between updating and a launcher that
    refuses its own engine. Only engine archives named for another revision
    go, partial downloads included.
    """
    names = {keep} if isinstance(keep, str) else set(keep)
    kept = names | {name + ".part" for name in names}
    removed = freed = 0
    for stale in CACHE.glob("GDK-Proton-xuser-*.tar.gz*"):
        if stale.name in kept:
            continue
        if not stale.name.endswith((".tar.gz", ".tar.gz.part")):
            continue
        try:
            size = stale.stat().st_size
            remove_path(stale)
        except OSError as exc:
            warn(f"Could not remove the cached archive of an older game "
                 f"engine ({stale.name}): {exc}")
            continue
        removed += 1
        freed += size
    if removed:
        info(f"Removed {removed} cached archive(s) of older game engines "
             f"({freed / 1024 ** 3:.1f} GiB).")


# Engine revisions this process found missing from every address it is
# published at (HTTP 404), as opposed to unreachable.
_UNPUBLISHED_REVS = set()

# Why the last install of each engine revision failed: (kind, detail), kind
# one of "network", "disk", "checksum", "rejected" or "local-missing", so the
# message that ends the launch names what happened instead of always blaming
# the network (#426).
_INSTALL_FAILURES = {}


def _failure_kind(exc, default):
    """"disk" for a full disk or quota, "unwritable" for a folder this
    account may not write in or a read-only drive, else ``default``.

    A cache folder the engine could not be saved in was "network": the
    player was told to check the connection, and that a download that
    stopped part way resumes, for a folder no retry could write in.
    """
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC,
                                                      errno.EDQUOT):
            return "disk"
        if isinstance(exc, OSError) and exc.errno in (errno.EACCES,
                                                      errno.EPERM,
                                                      errno.EROFS):
            return "unwritable"
        exc = exc.__cause__ or exc.__context__
    return default


def _engine_failure_message(eng):
    """The end-of-launch message for ``eng`` when it could not be
    installed and nothing usable is on disk, or None when no reason was
    recorded (the generic offline advice then applies)."""
    kind, detail = _INSTALL_FAILURES.get(eng.build_rev, (None, ""))
    rev, asset = eng.build_rev, eng.asset
    if kind == "network":
        # download()'s own words, "<urlopen error [SSL:
        # WRONG_VERSION_NUMBER] wrong version number (_ssl.c:1001)>", stay
        # in the activity log; the player reads what they mean (#525).
        reason = download_failure_reason(detail, "github.com")
        said = f": {reason}" if reason else f" ({detail})"
        proxy = (" This session sends its connections through a proxy "
                 "(https_proxy): check that it is running and lets "
                 "github.com through." if https_proxy_in_use() else "")
        # The archive in the cache is used, and checked, like a downloaded
        # one: a browser that gets through can fetch it for any install,
        # where "beside the launcher" was only for an AppImage or a .pyz.
        return ("The game engine %s could not be downloaded%s.%s Check the "
                "network connection and retry; a download that stopped part "
                "way resumes where it stopped. A web browser can download it "
                "too: save %s in %s, then try again. AppImage/zipapp users "
                "can also place %s beside the launcher." %
                (rev, said, proxy, files_url(asset), CACHE, asset))
    if kind == "disk":
        return ("There is not enough free disk space to install the game "
                "engine %s (%s). It needs about 3 GiB free in %s while it "
                "unpacks. Free some space and retry." %
                (rev, detail, PROTON_DIR.parent))
    if kind == "unwritable":
        return ("The game engine %s could not be saved: this account may not "
                "write where it goes, or its drive is read-only (%s). This is "
                "not a network problem: make that folder writable, or move "
                "the launcher's data to a drive that is, then retry." %
                (rev, detail))
    if kind == "checksum":
        return ("The downloaded game engine %s was not the file this "
                "launcher expects (%s), so it was deleted. Retry to download "
                "it again; if this keeps happening, something between this "
                "computer and GitHub (a proxy, a filtering antivirus or a "
                "captive portal) is changing the download." % (rev, detail))
    if kind == "rejected":
        return ("The game engine %s was downloaded and its checksum is "
                "right, but the launcher could not unpack it (%s). This is "
                "not a network problem and retrying will not change it: "
                "please send it with Report a problem." %
                (rev, detail))
    if kind == "local-missing":
        return ("BOL_ENGINE_ARCHIVE names %s, which does not exist. Point it "
                "at a GDK-Proton-xuser archive or unset it." % detail)
    return None


def _install_prebuilt_winegdk(progress=None, force=False, eng=None):
    """Install while holding the stable engine lock for the whole transaction.

    The download cache uses one ``.part`` filename per asset.  Keeping lookup,
    download, extraction and activation under the same inter-process lock
    prevents two launcher instances from deleting or renaming each other's
    partial archive during an engine update.
    """
    eng = eng or engine_for(engine_arch.X86_64)
    with managed_engine_lock(PROTON_DIR):
        _recover_interrupted_engine_swap_locked(eng)
        _drop_abandoned_unpacking_locked()
        return _install_prebuilt_winegdk_locked(progress, force, eng)


def _drop_abandoned_unpacking_locked():
    """Remove the engines a launcher was unpacking when it was killed.

    Each is unpacked into a ".xuser-dl-*" folder of PROTON_DIR, a few
    gigabytes, which the unpacking removes when it ends; a launcher killed
    meanwhile (kill -9, a crash, a power cut) never got there, and nothing
    removed it later: every interrupted install kept its own. The caller
    owns ``managed_engine_lock(PROTON_DIR)``, which every unpacking holds
    from start to end, so none found then is still being written.
    """
    try:
        found = list(PROTON_DIR.glob(".xuser-dl-*"))
    except OSError:
        return
    for stale in found:
        if stale.is_dir() and not stale.is_symlink():
            info("Removing a game engine left half-unpacked: %s" % stale)
            shutil.rmtree(stale, ignore_errors=True)


def _current_archive_names():
    """The archive of each engine revision this launcher pins, and of the
    one chosen in Settings: going back to Automatic needs no download."""
    return {eng.asset for eng in (engine_for(engine_arch.X86_64, False),
                                  engine_for(engine_arch.X86_64),
                                  engine_for(engine_arch.ARM64EC))
            if eng.build_rev}


def _published_sha256(sidecar: Path):
    """The SHA-256 a ``.sha256`` sidecar gives (``sha256sum`` format)."""
    try:
        text = sidecar.read_text(encoding="ascii", errors="replace")
    except OSError as exc:
        raise ValueError(f"unreadable checksum file ({exc})") from exc
    word = (text.split() or [""])[0].lower()
    if len(word) != 64 or any(c not in "0123456789abcdef" for c in word):
        raise ValueError("the published checksum file holds no SHA-256")
    return word


def _install_prebuilt_winegdk_locked(progress=None, force=False, eng=None):
    """Fetch + unpack a prebuilt GDK-Proton-xuser engine so end users never
    compile a full Wine. Downloads the asset from the deterministic release tag
    used by the engine publication workflow, or uses BOL_ENGINE_ARCHIVE for an
    explicit local archive.  The candidate is validated and transactionally
    activated.  False means no safe replacement was installed; callers may keep
    the current one."""
    eng = eng or engine_for(engine_arch.X86_64)
    asset = eng.asset
    _INSTALL_FAILURES.pop(eng.build_rev, None)

    def failed(kind, detail):
        _INSTALL_FAILURES[eng.build_rev] = (kind, str(detail))
        return False

    override = os.environ.get("BOL_ENGINE_ARCHIVE", "").strip()
    if not override:
        # Portable candidates are shipped beside their exact engine archive.
        # AppImage exposes its original path through APPIMAGE; zipapps use
        # argv[0]. The normal hash-pinned manifest validation still applies.
        anchors = []
        appimage = os.environ.get("APPIMAGE", "").strip()
        if appimage:
            anchors.append(Path(appimage).expanduser().resolve().parent)
        try:
            anchors.append(Path(sys.argv[0]).expanduser().resolve().parent)
        except (OSError, RuntimeError):
            pass
        for anchor in anchors:
            sibling = anchor / asset
            if sibling.is_file():
                override = str(sibling)
                break
    local_archive = bool(override)
    if local_archive:
        archive = Path(override).expanduser()
        if not archive.is_file():
            warn(f"BOL_ENGINE_ARCHIVE does not exist: {archive}")
            return failed("local-missing", archive)
        info(f"Using local game engine archive: {archive}")
    else:
        # An engine is addressed by its file name, in the launcher's file
        # store and else in the release of its own it was published under
        # before the store (engine-<rev>): no release list to page through,
        # and none whose cache could hide an engine published since.
        urls = (files_url(asset),
                release_asset_url(f"engine-{eng.build_rev}", asset))
        archive = CACHE / asset
        if force:
            # A release asset may have been corrected under the same filename;
            # --force must not silently reinstall the stale cached bytes.
            remove_path(archive)
            remove_path(archive.with_suffix(archive.suffix + ".part"))
        _prune_stale_engine_archives(_current_archive_names() | {asset})
        if not eng.reviewed:
            # A revision chosen in Settings has no pin here: its archive is
            # checked against the SHA-256 published beside it, fetched anew
            # each time from where the archive comes from.
            sidecar = CACHE / (asset + ".sha256")
            remove_path(sidecar)
            try:
                download_first([u + ".sha256" for u in urls], sidecar,
                               "Game engine checksum", fetch=download)
                eng = dataclasses.replace(
                    eng, archive_sha256=_published_sha256(sidecar))
            except AssetMissing as e:
                warn(f"Game engine {eng.build_rev} is not published ({e}).")
                _UNPUBLISHED_REVS.add(eng.build_rev)
                return False
            except Exception as e:
                warn(f"Game engine checksum download failed ({e}).")
                return failed(_failure_kind(e, "network"), e)
            finally:
                remove_path(sidecar)
        if not archive.exists():
            info("Downloading the %s (prebuilt, one-time) …" %
                 ("ARM game engine" if eng.arch == engine_arch.ARM64EC
                  else "game engine %s" % eng.build_rev if not eng.reviewed
                  else "game engine"))
            try:
                download_first(urls, archive, ENGINE_LABEL,
                               progress=progress, fetch=download)
            except AssetMissing as e:
                # Neither the store nor the engine's own release has it: it
                # is not coming back by retrying, only with a launcher that
                # pins an engine that is published (#400).
                warn(f"Game engine download failed ({e}).")
                _UNPUBLISHED_REVS.add(eng.build_rev)
                return False
            except Exception as e:
                warn(f"Game engine download failed ({e}).")
                return failed(_failure_kind(e, "network"), e)

    info("Unpacking and validating the game engine …")
    # An archive the player supplied for a revision they chose has no
    # SHA-256 to be held to: its manifest is still checked below.
    if eng.reviewed or not local_archive:
        try:
            _verify_engine_archive(archive, eng)
        except Exception as e:
            warn(f"Prebuilt engine rejected ({e}).")
            if not local_archive:
                remove_path(archive)        # retry corrected bytes next time
            return failed(_failure_kind(e, "checksum"), e)
    try:
        PROTON_DIR.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=".xuser-dl-", dir=PROTON_DIR))
    except OSError as e:
        warn(f"Could not prepare the game engine directory ({e}).")
        return failed(_failure_kind(e, "rejected"), e)
    try:
        with tarfile.open(archive) as t:
            _extract_archive(t, tmp)
        root = tmp if (tmp / "proton").is_file() else next(
            (p for p in tmp.iterdir() if p.is_dir()
             and (p / "proton").is_file()), None)
        if root is None:
            raise ValueError("archive has no Proton tree")
        _validate_engine_candidate(root, eng)
        # The installer already owns the stable lock.
        _activate_engine_locked(root, eng)
    except Exception as e:
        # The archive matched its SHA-256 above: downloading it again would
        # bring the same bytes back, so it stays in the cache.
        warn(f"Prebuilt engine rejected ({e}).")
        return failed(_failure_kind(e, "rejected"), e)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    ok("Game engine ready (prebuilt — no compiler needed).")
    return True


def ensure_winegdk(force=False, progress=None):
    """Provide the WineGDK engine (XUser + request signing) and wire it in:
    install the reviewed, manifest-pinned compatibility archive, or the
    published revision the player chose in Settings instead.

    Which engine follows bol.engine_arch: the x86-64 one everywhere, or the
    experimental ARM64EC one on an ARM computer whose player chose it. When
    that one cannot be had -- not published yet, refused, offline on first
    use -- the x86-64 engine is installed or kept instead, never nothing.
    A chosen x86-64 revision that cannot be had gives way to the pinned one
    the same way, and says so; so does GDK-Proton-CachyOS (bol.cachyos), the
    community engine that can be chosen beside them.
    """
    settings = load_settings()
    notice = engine_arch.fallback_notice(settings)
    if notice:
        warn(notice)
    eng = active_engine(settings)
    if eng.arch == engine_arch.ARM64EC:
        wired = _ensure_engine(eng, force, progress, required=False)
        if wired is not None:
            return wired
        warn("The ARM game engine could not be installed; using the x86-64 "
             "engine this time.")
        eng = engine_for(engine_arch.X86_64, settings=settings)
    from . import cachyos
    if engine_arch.chosen_rev(settings) == engine_arch.COMMUNITY:
        wired, why = cachyos.ensure(settings, force, progress)
        if wired is not None:
            return wired
        warn(f"{cachyos.NAME}, the game engine chosen in Settings, is not "
             f"used: {why} Playing with the recommended one "
             f"({WINEGDK_BUILD_REV}) this time; choose Automatic in Settings "
             "▸ Advanced ▸ Game engine to stop this message.")
    else:
        cachyos.drop_old_downloads()
    if not eng.reviewed:
        info(f"Game engine chosen in Settings: {eng.build_rev} (instead of "
             f"{WINEGDK_BUILD_REV}).")
        if engine_arch.predates_xbox_signin(eng.build_rev):
            warn(f"{eng.build_rev} is older than "
                 f"{engine_arch.XBOX_SIGNIN_REV}, the first engine that "
                 "signs Minecraft in with the Xbox Live session this "
                 "launcher prepares: the game starts signed out, without "
                 "Realms, friends or online servers. Choose Automatic in "
                 "Settings ▸ Advanced ▸ Game engine to play signed in.")
        wired = _ensure_engine(eng, force, progress, required=False)
        if wired is not None:
            return wired
        why = ("it is not published"
               if eng.build_rev in _UNPUBLISHED_REVS
               else "it could not be installed")
        warn(f"The game engine chosen in Settings ({eng.build_rev}) is not "
             f"used: {why}. Playing with the recommended one "
             f"({WINEGDK_BUILD_REV}) this time; choose Automatic in Settings "
             "▸ Advanced ▸ Game engine to stop this message.")
        eng = engine_for(engine_arch.X86_64, chosen=False)
    return _ensure_engine(eng, force, progress)


def _ensure_engine(eng, force=False, progress=None, required=True):
    """Install or keep ``eng`` and wire it in; its directory, or None when
    ``required`` is False and it could not be installed."""
    s = load_settings()
    installed_current = False
    replaced = None
    out = eng.out
    rev = eng.build_rev
    stamp_key = ("winegdk_arm64_built" if eng.arch == engine_arch.ARM64EC
                 else "winegdk_built")
    # Inspect and recover the on-disk state under the same stable lock used by
    # activation.  Without this, a power loss after active→rollback but before
    # candidate→active made an offline launch report "no engine" even though a
    # complete, verified rollback was still present.
    with managed_engine_lock(PROTON_DIR):
        _recover_interrupted_engine_swap_locked(eng)
        installed = (out / "proton").is_file()
        if installed:
            try:
                # Settings are only a cache. Releases up to 1.2.9 could leave
                # the setting and extracted tree on different revisions. The
                # hash-pinned on-disk manifest is authoritative.
                _validate_engine_candidate(out, eng)
                installed_current = True
            except Exception as exc:  # invalid candidates auto-heal
                had = engine_arch.installed_rev(out)
                if had and had != rev:
                    # Another revision, not a damaged one: a launcher
                    # update, or a switch to or from one chosen in Settings.
                    replaced = had
                else:
                    warn("Installed game engine needs replacement (%s)." %
                         exc)
    if not force and installed_current:
        expected_stamp = "prebuilt:" + rev
        if s.get(stamp_key) != expected_stamp:
            s[stamp_key] = expected_stamp
            save_settings(s)
        info(f"WineGDK engine ready ({rev}).")
        return _wire_winegdk(eng)
    if installed:
        info(f"Updating the game engine {replaced} → {rev} …" if replaced
             else f"Updating the game engine → {rev} …")
    if _install_prebuilt_winegdk(progress, force=force, eng=eng):
        s = load_settings()
        s[stamp_key] = "prebuilt:" + rev
        save_settings(s)
        return _wire_winegdk(eng)
    # An unavailable/invalid update must never destroy a working engine or fall
    # into the source builder, which historically removed the active tree before
    # compilation had succeeded.  Keep the old revision and retry next launch.
    if installed_current:
        warn(f"Game engine {rev} is unavailable — keeping the "
             "installed engine.")
        return _wire_winegdk(eng)
    if not required:
        return None
    if rev in _UNPUBLISHED_REVS:
        die("The game engine this version of BedrockOnLinux needs (%s) is "
            "not published any more, so retrying will not download it. "
            "Update BedrockOnLinux: install the newest version from "
            "https://github.com/%s/releases over this one. Your worlds, "
            "accounts and settings are kept." % (rev, WINEGDK_PREBUILT_REPO))
    reason = _engine_failure_message(eng)
    if reason:
        kind = _INSTALL_FAILURES[rev][0]
        if installed:
            reason += (" The engine already installed was kept, but this "
                       "version of the launcher cannot use it.")
        die(reason, fixable=kind in ("disk", "unwritable", "local-missing"))
    if installed:
        die("Required game engine %s could not be installed. The previous "
            "engine was preserved but is incompatible with this launcher. "
            "Check network access and retry. AppImage/zipapp users can also "
            "keep %s beside the launcher; Flatpak and packaged-app users "
            "should retry Install / Update after connectivity is restored." %
            (rev, eng.asset))
    die("No verified game-engine archive is available for %s. Connect to the "
        "network and retry. AppImage/zipapp users can also place %s beside "
        "the launcher; Flatpak and packaged-app users should retry Install / "
        "Update after connectivity is restored." % (rev, eng.asset))
