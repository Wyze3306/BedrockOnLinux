"""bol.cachyos — GDK-Proton-CachyOS, a community engine to play with (#532).

https://github.com/AsakiYuki/GDK-Proton-CachyOS is stock Proton-CachyOS with
the GDK runtime this project builds (WineGDK's DLLs) and Xodus' XThreading
added. The player chooses it in Settings ▸ Advanced ▸ Game engine, beside the
published revisions of this project's own engine; nothing changes for anyone
who does not. None of this project's patches to Wine itself are in it.

It differs from the engines of bol.winegdk in what the launcher can hold it
to. There is no pinned revision: each stable release is one, and the newest
is followed. There is no ``engine-manifest.json``: the archive is held to the
SHA-256 published with its release, and the tree to the list of files the
launcher wrote down when it unpacked that archive (``STAMP_NAME``). That
stamp also names the release, which the tree itself does not: two releases
made from one Proton-CachyOS version carry the same file names and the same
``version`` file over different bytes.

It lives in a folder of its own, so the two engines never replace each other
and going back to Automatic downloads nothing. When it cannot be had, cannot
make the Wine prefix or cannot start a game the Store keeps encrypted, the
launch goes on with this launcher's own engine, which says so
(bol.winegdk.ensure_winegdk).
"""
# SPDX-License-Identifier: MIT

import json
import os
import re
import shutil
import tarfile
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import engine_arch, hostarch
from .config import CACHE, PROTON_DIR, VERSION
from .engine_lock import managed_engine_lock
from .log import BolError, info, ok, warn
from .neterrors import busy, unreachable
from .proton import _extract_proton_archive, _find_proton_root
from .util import (
    cached_releases,
    download,
    download_said_plainly,
    gh_releases,
    load_settings,
    remove_path,
    sha256_file,
)

NAME = "GDK-Proton-CachyOS"
REPO = "AsakiYuki/" + NAME
OUT = PROTON_DIR / "GDK-Proton-cachyos"
# The launcher's own note in the installed tree.
STAMP_NAME = "bol-engine.json"
# How many releases are asked for: far more than are skipped for being
# pre-releases, or for having no archive this launcher can check.
_PER_PAGE = 30
# How long a download that stopped part way is kept once another engine is
# chosen: until then, coming back to this one resumes it.
KEEP_DOWNLOADS = 7 * 24 * 3600

BASELINE = "x86_64"
V3 = "x86_64_v3"
# Both end up in a URL and a file name: nothing that could leave either.
_TAG_RE = re.compile(r"GDK-Proton-cachyos-[A-Za-z0-9][A-Za-z0-9._-]{0,59}")
_ASSET_RE = re.compile(
    r"GDK-Proton-cachyos-[A-Za-z0-9][A-Za-z0-9._-]{0,59}?-"
    r"(x86_64_v3|x86_64)\.tar\.gz")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")

# What /proc/cpuinfo calls the instructions of the x86-64-v3 level (psABI):
# v2's, then v3's. LZCNT is "abm" there.
_V3_FLAGS = frozenset((
    "cx16", "lahf_lm", "popcnt", "pni", "sse4_1", "sse4_2", "ssse3",
    "abm", "avx", "avx2", "bmi1", "bmi2", "f16c", "fma", "movbe", "xsave"))

# What the launcher itself starts or replaces: a tree without one of these is
# not an engine it can play with, whatever its archive's checksum says.
_NEEDED = (
    "proton",
    "toolmanifest.vdf",
    "files/bin/wine",
    "files/bin/wineserver",
    "files/lib/wine/x86_64-unix/ntdll.so",
    "files/lib/wine/x86_64-windows/ntdll.dll",
    "files/lib/wine/x86_64-windows/user32.dll",
    "files/lib/wine/x86_64-windows/xgameruntime.dll",
)
# The parts of the tree the stamp lists, with the size of each file. Proton
# may add files beside these; it changes none, and neither does the launcher,
# whose patch of combase.dll and ntdll.dll keeps their size.
_LISTED = ("files/bin", "files/lib/wine")
# What the launcher runs on this system, outside the runtime container.
_RUN_HERE = ("files/bin/wine", "files/bin/wineserver",
             "files/lib/wine/x86_64-unix/ntdll.so")
# Its Wine loader, and what one that starts an encrypted game has in it.
_LOADER = "files/lib/wine/x86_64-unix/ntdll.so"
_FILE_MAP = b"WINE_DLL_FILE_MAP"
_GLIBC_RE = re.compile(rb"GLIBC_2\.(\d{1,3})(?!\d)")

# Why the next ensure() steps aside, once: see pass_over().
_passed_over = None


class NotUsable(ValueError):
    """An archive that is the published one and still no engine this launcher
    can play with: downloading it again would bring the same bytes back."""


@dataclass(frozen=True)
class Release:
    """One archive of one release: what is downloaded and checked."""

    tag: str
    arch: str
    asset: str
    date: str = ""
    # The SHA-256 GitHub gives for the asset, "" for none.
    digest: str = ""
    # Whether the release has a <asset>.sha256 beside it.
    sidecar: bool = False

    @property
    def rev(self):
        return f"{self.tag}-{self.arch}"

    @property
    def archive(self):
        """Its name in the cache. Releases reuse their assets' names for
        other bytes, so it carries the release's own."""
        return self.rev + ".tar.gz"

    @property
    def url(self):
        return (f"https://github.com/{REPO}/releases/download/{self.tag}/"
                f"{self.asset}")


@dataclass(frozen=True)
class Installed:
    """What the stamp of an installed tree says of it."""

    release: str
    arch: str
    sha256: str = ""
    glibc: tuple = ()
    files: dict = field(default_factory=dict, repr=False)

    @property
    def rev(self):
        return f"{self.release}-{self.arch}"


def problem():
    """Why this computer cannot play with it, in a sentence, or None."""
    if hostarch.native():
        return None
    return (f"{NAME} is built for x86-64 computers, and this one is "
            f"{hostarch.machine() or 'not one'}.")


def cpu_is_v3(cpuinfo="/proc/cpuinfo"):
    """Whether every processor here runs x86-64-v3 code. False when the
    system does not say: the other archive runs on all of them."""
    try:
        text = Path(cpuinfo).read_text(encoding="ascii", errors="replace")
    except OSError:
        return False
    flags = [set(line.partition(":")[2].split())
             for line in text.splitlines()
             if line.partition(":")[0].strip() == "flags"]
    return bool(flags) and all(_V3_FLAGS <= found for found in flags)


# ------------------------------------------------------------- releases
def _archives(release):
    """``{arch: Release}``: the archives of one GitHub release that can be
    checked. One with no SHA-256 published for it is not among them."""
    tag = release.get("tag_name")
    if not isinstance(tag, str) or not _TAG_RE.fullmatch(tag):
        return {}
    assets = {a.get("name"): a for a in release.get("assets") or ()
              if isinstance(a, dict)
              and a.get("state") in (None, "uploaded")}
    found = {}
    for name, asset in assets.items():
        match = _ASSET_RE.fullmatch(name or "")
        if not match:
            continue
        kind, _, digest = str(asset.get("digest") or "").lower().partition(":")
        if kind != "sha256" or not _SHA256_RE.fullmatch(digest):
            digest = ""
        sidecar = name + ".sha256" in assets
        if not digest and not sidecar:
            continue
        found[match.group(1)] = Release(
            tag, match.group(1), name,
            str(release.get("published_at") or "")[:10], digest, sidecar)
    return found


def newest(releases, v3=None):
    """The newest stable release of ``releases`` this processor can run and
    the launcher can check, as a Release, or None."""
    v3 = cpu_is_v3() if v3 is None else v3
    best = when = None
    for release in releases or ():
        if (not isinstance(release, dict) or release.get("draft")
                or release.get("prerelease")):
            continue
        archives = _archives(release)
        pick = (archives.get(V3) if v3 else None) or archives.get(BASELINE)
        published = str(release.get("published_at") or "")
        if pick and (best is None or published > when):
            best, when = pick, published
    return best


def is_name(value):
    """Whether ``value``, typed by hand, names this engine."""
    return str(value or "").strip().lower() in (engine_arch.COMMUNITY,
                                                NAME.lower())


def lookup(check=True, ignore_cache=False):
    """The release to play with, or None when none is known.

    With ``check`` GitHub is asked, at most twice a day unless
    ``ignore_cache``; without it, only what an earlier answer left in the
    cache is read. Raises what the request failed on when there is no
    earlier answer to go by either.
    """
    if not check:
        return newest(cached_releases(REPO, _PER_PAGE))
    return newest(gh_releases(REPO, _PER_PAGE, ignore_cache=ignore_cache))


# ------------------------------------------------------- the installed tree
def installed(root=None):
    """What is installed at ``root``, as its stamp says, or None."""
    try:
        data = json.loads((Path(root or OUT) / STAMP_NAME)
                          .read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    release, arch, files = (data.get("release"), data.get("arch"),
                            data.get("files"))
    if (not isinstance(release, str) or not _TAG_RE.fullmatch(release)
            or arch not in (BASELINE, V3) or not isinstance(files, dict)):
        return None
    glibc = data.get("glibc")
    return Installed(
        release, arch, str(data.get("sha256") or ""),
        tuple(glibc) if isinstance(glibc, list)
        and all(isinstance(part, int) for part in glibc) else (), files)


def validate(root):
    """Raise ValueError unless the tree at ``root`` is whole: every file the
    stamp lists is there, at its size."""
    have = installed(root)
    if have is None:
        raise ValueError(f"it has no readable {STAMP_NAME}")
    for name in _NEEDED:
        if name not in have.files:
            raise ValueError(f"its {STAMP_NAME} does not list {name}")
    for name, size in have.files.items():
        try:
            found = os.stat(Path(root) / name).st_size
        except OSError:
            raise ValueError(f"{name} is missing") from None
        if found != size:
            raise ValueError(f"{name} is damaged ({found} bytes, not {size})")
    return have


def engine(have=None):
    """The engine as the rest of the launcher knows it, named after the
    release installed."""
    have = have or installed()
    return engine_arch.Engine(
        engine_arch.X86_64, have.rev if have else NAME, "", OUT,
        reviewed=False, community=True)


def engine_at(path):
    """engine(), when ``path`` is where it lives; None for any other."""
    return engine() if path and engine_arch._same_path(path, OUT) else None


def in_use(settings=None):
    """Whether the engine in place, the one PLAY last prepared, is this."""
    settings = load_settings() if settings is None else settings
    return engine_at(settings.get("proton")) is not None


def components(root=None):
    """``{name: version}`` of the graphics libraries in the tree, from the
    ``version`` file of each: "<commit> dxvk (v3.2.1-9-g882df46)"."""
    found = {}
    for name in ("dxvk", "vkd3d-proton"):
        try:
            text = (Path(root or OUT) / "files/lib/wine" / name / "version"
                    ).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r"\(([^()\s]{1,60})\)", text)
        if match:
            found[name] = match.group(1)
    return found


def _glibc_needed(root):
    """The glibc its Wine needs outside the runtime container, read from the
    symbol versions it links to."""
    newest_minor = 0
    for name in _RUN_HERE:
        for match in _GLIBC_RE.finditer((Path(root) / name).read_bytes()):
            newest_minor = max(newest_minor, int(match.group(1)))
    return (2, newest_minor) if newest_minor else ()


def host_problem(root=None):
    """Why this system cannot run its Wine beside the game, or None.

    The game runs in the Steam Linux Runtime, which has the glibc the engine
    was built for. The launcher's small Windows helpers (bol.winehelper) and
    DLL injection run the same Wine on this system, which may be older.
    """
    have = installed(root)
    here = engine_arch.host_glibc()
    if have is None or not have.glibc or here is None or here >= have.glibc:
        return None
    need, found = (".".join(map(str, version))
                   for version in (have.glibc, here))
    return (f"{NAME} runs programs beside the game only on a system with "
            f"glibc {need} or newer, and this one has {found}: Minecraft "
            "itself is not concerned, but DLL injection and the virtual "
            "desktop's and full screen's helpers need the recommended "
            "engine here (Settings ▸ Advanced ▸ Game engine ▸ Automatic).")


# ------------------------------------------------------------- installing
def _expected_sha256(release):
    """The SHA-256 published for the archive of ``release``: its .sha256
    file where the release has one, and GitHub's own digest of the asset.
    Two that disagree, or neither, are refused."""
    from .winegdk import _published_sha256

    said = release.digest
    if release.sidecar:
        sidecar = CACHE / (release.archive + ".sha256")
        remove_path(sidecar)
        try:
            download(release.url + ".sha256", sidecar,
                     "Game engine checksum")
            listed = _published_sha256(sidecar)
        except (OSError, BolError, ValueError):
            # GitHub's digest is of the same file, and in hand.
            if not said:
                raise
        else:
            if said and listed != said:
                raise ValueError(
                    f"The checksum file of {release.tag} and GitHub do not "
                    "agree on its archive, so it was not downloaded.")
            said = listed
        finally:
            remove_path(sidecar)
    if not said:
        raise ValueError(
            f"{release.tag} was published without a SHA-256, so its archive "
            "cannot be checked.")
    return said


def _refusal_path():
    return CACHE / "gdk-proton-cachyos-refused.json"


def _refused(release, sha256):
    """Why this launcher already found this very archive unusable, or None.
    Another launcher version tries it again."""
    try:
        data = json.loads(_refusal_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or data.get("rev") != release.rev
            or data.get("sha256") != sha256
            or data.get("launcher") != VERSION):
        return None
    return str(data.get("why") or "it is not an engine this launcher knows")


def _remember_refusal(release, sha256, why):
    try:
        _refusal_path().write_text(json.dumps({
            "rev": release.rev, "sha256": sha256, "launcher": VERSION,
            "why": why}), encoding="utf-8")
    except OSError:
        pass


def _drop_archives(keep=None, older_than=None):
    """Delete its archives from the cache, whole or part way, but ``keep``."""
    for path in CACHE.glob("GDK-Proton-cachyos-*.tar.gz*"):
        if keep and path.name in (keep, keep + ".part"):
            continue
        try:
            if older_than is None or path.stat().st_mtime < older_than:
                remove_path(path)
        except OSError as exc:
            warn(f"Could not remove {path.name} from the cache: {exc}")


def _write_stamp(root, release, sha256):
    """List the tree in its stamp, before anything patches or starts it."""
    names = ["proton", "toolmanifest.vdf"]
    for part in _LISTED:
        for folder, _dirs, files in os.walk(root / part):
            names += [(Path(folder) / name).relative_to(root).as_posix()
                      for name in files]
    listed = {name: (root / name).stat().st_size for name in sorted(names)
              if not (root / name).is_symlink()}
    absent = [name for name in _NEEDED if not listed.get(name)]
    if absent:
        raise NotUsable(f"it has no {absent[0]}")
    runtime = engine_arch.steam_runtime(root)
    if runtime not in engine_arch.X86_RUNTIMES:
        # A runtime umu-launcher does not know ends on a game that never
        # starts; the release before this one still does.
        raise NotUsable(
            f"it asks for the Steam runtime {runtime or '(none named)'}, "
            "which this version of the launcher cannot set up")
    (root / STAMP_NAME).write_text(json.dumps({
        "release": release.tag, "arch": release.arch, "asset": release.asset,
        "sha256": sha256, "glibc": list(_glibc_needed(root)),
        "files": listed}), encoding="utf-8")


def _unpack_locked(archive, release, sha256):
    """Unpack the checked ``archive`` and put it in place, whole or not at
    all. The caller owns managed_engine_lock(PROTON_DIR)."""
    from . import winegdk

    info(f"Extracting and validating {NAME} …")
    staging = Path(tempfile.mkdtemp(prefix=".xuser-dl-", dir=PROTON_DIR))
    try:
        try:
            with tarfile.open(archive) as stream:
                _extract_proton_archive(stream, staging)
            root = _find_proton_root(staging)
            _write_stamp(root, release, sha256)
        except (ValueError, tarfile.TarError, EOFError) as exc:
            raise NotUsable(str(exc)) from exc
        winegdk._activate_engine_locked(root, engine())
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _install_locked(release, force=False, progress=None):
    """Download, check and put in place ``release``. Raises on whatever kept
    it from being installed; the copy in place is then untouched."""
    from .winegdk import ENGINE_LABEL, _drop_abandoned_unpacking_locked

    _drop_abandoned_unpacking_locked()
    CACHE.mkdir(parents=True, exist_ok=True)
    sha256 = _expected_sha256(release)
    if not force:
        why = _refused(release, sha256)
        if why:
            raise NotUsable(why)
    archive = CACHE / release.archive
    _drop_archives(keep=None if force else archive.name)
    if archive.is_file() and sha256_file(archive) != sha256:
        remove_path(archive)
    if not archive.is_file():
        info(f"Downloading the game engine {release.rev} …")
        with download_said_plainly(NAME, release.url):
            download(release.url, archive, ENGINE_LABEL, progress)
        actual = sha256_file(archive)
        if actual != sha256:
            remove_path(archive)
            warn(f"{release.archive}: SHA-256 mismatch (expected {sha256}, "
                 f"got {actual})")
            raise ValueError(
                f"The download of {release.rev} is not the file that was "
                "published, so it was deleted: something between this "
                "computer and GitHub (a proxy, a filtering antivirus or a "
                "Wi-Fi sign-in page) changed it on the way.")
    try:
        _unpack_locked(archive, release, sha256)
    except NotUsable as exc:
        _remember_refusal(release, sha256, str(exc))
        remove_path(archive)
        raise
    # What is in place is unpacked: the archive would only take room.
    remove_path(archive)
    ok(f"{NAME} ready ({release.rev}).")


def _why(exc):
    """What kept it from being installed, as a sentence."""
    from .winegdk import _failure_kind

    kind = _failure_kind(exc, "")
    if kind == "disk":
        return (f"There is not enough free disk space in {PROTON_DIR.parent}: "
                "it needs about 3 GB while it unpacks.")
    if kind == "unwritable":
        return f"This account may not write where it goes ({exc})."
    if isinstance(exc, NotUsable):
        return f"This launcher cannot play with that release: {exc}."
    said = unreachable(exc) or busy(exc) or str(exc).strip() \
        or type(exc).__name__
    return said if said.endswith(".") else said + "."


def pass_over(reason):
    """Have the next ensure() step aside, for ``reason``: it is installed
    but could not make the Wine prefix, and this launch goes on without it
    (bol.gamesetup.boot_prefix_or_x86). The launch after tries it again.
    None takes that back."""
    global _passed_over
    _passed_over = reason


def _cannot_start(settings):
    """Why the game about to be played cannot start on the copy in place, in
    a sentence, or None.

    A Microsoft Store package keeps the game's executable encrypted on disk.
    Xodus decrypts it into memory and names that copy to Wine's loader in
    WINE_DLL_FILE_MAP (bol.xodus.wrap_encrypted_launch), which only a patched
    Wine reads: any other opens the ciphertext and says "ShellExecuteEx
    failed: File not found" (#565). The loader is asked, not the release's
    name, so a release that learns to read it is played with.
    """
    from .games import game_executable, selected_edition
    from .xodus import exe_is_encrypted

    game_dir = settings.get("game_dir")
    edition = selected_edition(settings) if game_dir else None
    exe = game_executable(game_dir, edition) if game_dir else None
    if exe is None or not exe_is_encrypted(exe):
        return None
    try:
        if _FILE_MAP in (OUT / _LOADER).read_bytes():
            return None
    except OSError:
        return None
    name = (edition or {}).get("name") or "this Minecraft build"
    return (f"it cannot start {name}, whose executable the Microsoft Store "
            "keeps encrypted.")


def _may_check(settings):
    """Whether PLAY may ask GitHub for a newer release by itself: it is an
    update check, which the player allowed or not (bol.netpolicy)."""
    from . import netpolicy
    return netpolicy.background_allowed(settings)


def ensure(settings=None, force=False, progress=None):
    """Install, update or keep it, and wire it in as the engine to play with.

    Returns ``(directory, None)``, or ``(None, why)`` when it cannot be
    played with this time. The copy in place is played with whenever a newer
    release cannot be had: offline, a download cut short, a full disk.
    """
    from . import winegdk

    global _passed_over
    reason, _passed_over = _passed_over, None
    reason = reason or problem()
    if reason:
        return None, reason
    settings = load_settings() if settings is None else settings
    with managed_engine_lock(PROTON_DIR):
        winegdk._recover_interrupted_engine_swap_locked(engine())
        have = None
        if OUT.exists():
            try:
                have = validate(OUT)
            except ValueError as exc:
                warn(f"The installed {NAME} needs replacement ({exc}).")
        if have is not None and have.arch == V3 and not cpu_is_v3():
            # The launcher's folder came from another computer.
            info(f"The installed {NAME} is the x86-64-v3 one, which this "
                 "processor cannot run.")
            have = None
        want = None
        try:
            # With nothing to play with, the release list is part of getting
            # the engine the player asked for.
            want = lookup(check=have is None or force or _may_check(settings),
                          ignore_cache=force)
        except (OSError, ValueError) as exc:
            reason = _why(exc)
        if want is not None and (force or have is None
                                 or have.rev != want.rev):
            if have is not None and have.rev != want.rev:
                info(f"Updating the game engine {have.rev} → {want.rev} …")
            try:
                _install_locked(want, force, progress)
                have = installed()
            except (OSError, BolError, ValueError) as exc:
                reason = _why(exc)
                if have is not None:
                    warn(f"{want.rev} could not be installed. {reason} "
                         f"Playing with {have.rev}, which is.")
        if have is None:
            return None, reason or (
                f"No release of {REPO} that this launcher can check was "
                "found.")
    reason = _cannot_start(settings)
    if reason:
        return None, reason
    info(f"Game engine chosen in Settings: {have.rev}, a community build "
         "without this launcher's own Wine patches.")
    return winegdk._wire_winegdk(engine(have)), None


def drop_old_downloads(now=None):
    """Delete what an interrupted download of it left in the cache a week
    ago or more, for a player who went back to another engine.

    The installed copy stays: Proton fills a Wine prefix with links into the
    folder of the engine that made it, so deleting that folder could take
    files away from a prefix another engine plays in now.
    """
    _drop_archives(older_than=(time.time() if now is None else now)
                   - KEEP_DOWNLOADS)


def summary(settings=None):
    """For `doctor` and problem reports, once it is chosen: which release is
    installed, and what runs instead when it is not this."""
    from .config import WINEGDK_BUILD_REV

    settings = load_settings() if settings is None else settings
    have = installed()
    text = f"x86-64 {have.rev if have else NAME}, a community build " \
           f"({REPO}) chosen in Settings instead of {WINEGDK_BUILD_REV}"
    if have is None:
        text += "; not installed yet"
    if settings.get("proton") and not in_use(settings):
        text += f"; the last PLAY ran on {Path(settings['proton']).name}"
    return text
