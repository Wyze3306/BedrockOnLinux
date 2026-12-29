"""bol.update — self-update of the launcher.

One path for every way the launcher is installed. update_kind() names the
install; PLANS says what an update is for it:

  kind      asset      how
  appimage  .AppImage  swap the file (delta through appimageupdatetool)
  file      .pyz       swap the file once no launcher runs from it
  deb       .deb       hand the checked package to apt/dpkg through pkexec
  rpm       .rpm       hand the checked package to dnf/zypper/rpm
  flatpak, nix, git, system    not ours to replace: say who updates it

Whatever the kind, the same three things hold:

* the release comes from the signed data feed when it names one (bol.feed),
  else from GitHub's API, or its releases page when the API refuses, and
  bol.netpolicy decides whether anything is asked at all;
* nothing is installed unless its SHA-256 matches -- the feed's signed
  digest, else the release's own checksum list -- and a release with
  neither is refused;
* the new launcher is run once (``--version``) before it replaces anything,
  and a swapped file keeps its predecessor so bol.rollback can put it back
  if the new one never comes up.
"""
# SPDX-License-Identifier: MIT

import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from collections import namedtuple
from pathlib import Path

from . import rollback
from .config import APP, CACHE, FLATPAK_APP_ID, PRETTY, SELF_REPO, VERSION
from .i18n import tr
from .log import BolError, info
from .neterrors import note_host
from .util import DownloadFailed, asset_url, download, gh_latest, gh_releases
from .xdg_migration import is_flatpak

# The name the release's .deb and .rpm install the launcher under.
PACKAGE = "bedrock-on-linux"

# How each install kind updates. `how` is "swap" (replace the running file),
# "package" (the system's package manager installs it) or "handoff" (someone
# else owns the install).
Plan = namedtuple("Plan", "how suffix")
PLANS = {
    "appimage": Plan("swap", ".appimage"),
    "file": Plan("swap", ".pyz"),
    "deb": Plan("package", ".deb"),
    "rpm": Plan("package", ".rpm"),
    "flatpak": Plan("handoff", ".flatpak"),
    "nix": Plan("handoff", None),
    "git": Plan("handoff", None),
    "system": Plan("handoff", None),
}


def _ver_tuple(s):
    """Parse 'v1.2.3' / '1.2.3' into a comparable tuple; non-numeric parts → 0."""
    out = []
    for part in (s or "").lstrip("vV").strip().split("."):
        m = re.match(r"\d+", part)
        out.append(int(m.group()) if m else 0)
    return tuple(out) or (0,)


def _from_github(rel):
    tag = rel.get("tag_name") or ""
    return {"version": tag.lstrip("vV"), "tag": tag,
            "url": rel.get("html_url", ""),
            "notes": (rel.get("body") or "").strip(),
            "source": "github",
            "assets": rel.get("assets", [])}


def _get(url):
    """(the address ``url`` led to, the first 64 KiB of the answer)."""
    request = urllib.request.Request(url, headers={"User-Agent": APP})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.geturl(), answer.read(1 << 16)
    except OSError as exc:
        note_host(exc, url)
        raise


def _from_releases_page():
    """The newest stable release, without GitHub's API.

    The API answers sixty anonymous requests an hour for one address, and a
    school, a VPN or a mobile operator puts many players behind the same
    one. The releases page has no such limit and leads to the newest
    release, whose checksum list names its files.
    """
    base = f"https://github.com/{SELF_REPO}/releases"
    page, _ = _get(f"{base}/latest")
    tag = urllib.parse.urlsplit(page).path.rpartition("/releases/tag/")[2]
    if not re.fullmatch(r"v\d+(\.\d+)+", tag):
        raise BolError(f"{base}/latest does not lead to a release.")
    version = tag.lstrip("v")
    _, listing = _get(f"{base}/download/{tag}/{PRETTY}-{version}-SHA256SUMS")
    assets = []
    for line in listing.decode(errors="replace").splitlines():
        found = re.fullmatch(r"([0-9a-f]{64}) [ *]([\w.+-]+)", line.strip())
        if found:
            digest, name = found.groups()
            assets.append({"name": name, "size": 0, "sha256": digest,
                           "browser_download_url":
                               f"{base}/download/{tag}/{name}"})
    return {"version": version, "tag": tag, "url": f"{base}/tag/{tag}",
            "notes": "", "source": "github", "assets": assets}


def _github_release(channel):
    """The newest release GitHub lists for `channel`, or None. An answer kept
    from another day is no answer: it would pass for "up to date"."""
    if channel == "prerelease":
        # Versioned pre-releases only: the rolling "nightly" tag is not one,
        # nor are the releases that hold the launcher's files, which once
        # made up most of the newest thirty (docs/release-files.md).
        releases = [r for r in gh_releases(SELF_REPO, 100, stale=False) or []
                    if not r.get("draft")
                    and re.fullmatch(r"v\d+(\.\d+)+", r.get("tag_name") or "")]
        if not releases:
            return None
        return _from_github(max(
            releases, key=lambda r: _ver_tuple(r["tag_name"])))
    try:
        rel = gh_latest(SELF_REPO, stale=False)
    except Exception as refused:
        try:
            return _from_releases_page()
        except Exception:
            raise refused from None
    return _from_github(rel) if rel and rel.get("tag_name") else None


def check_for_update(channel=None, *, raise_errors=False):
    """Return a dict describing a NEWER release of the launcher itself, or
    None (already current, or any network/parse error — a background update
    check must never get in the way of using the app).

    When ``raise_errors`` is True (manual "Check now"), network or API errors
    from GitHub are raised so the UI can report why the check failed instead
    of claiming the launcher is up to date.

    The signed data feed answers when it names a newer release, with a
    digest for every asset. Otherwise GitHub is asked, and its answer still
    takes the feed's digests when the feed knows that version.
    """
    from . import feed, netpolicy
    try:
        channel = channel or netpolicy.channel()
    except Exception:
        channel = "stable"
    signed = None
    try:
        signed = feed.launcher_release(channel)
    except Exception:
        signed = None
    if signed and _ver_tuple(signed["version"]) > _ver_tuple(VERSION):
        return signed
    try:
        rel = _github_release(channel)
    except Exception:
        if raise_errors:
            raise
        return None
    if not rel or not rel["tag"] \
            or _ver_tuple(rel["tag"]) <= _ver_tuple(VERSION):
        return None
    return rel


def _package_dir():
    """Where the running bol package is (a path inside the .pyz for one)."""
    return Path(__file__).resolve().parent


def _self_path():
    """Real path of the running launcher file (resolves the ~/.local/bin
    symlink that install.sh creates)."""
    return Path(os.path.realpath(sys.argv[0] or __file__))


def flatpak_installation(info_path=Path("/.flatpak-info")):
    """'user' or 'system': the Flatpak installation this sandbox runs from.

    None outside Flatpak, and for a custom installation, whose name cannot be
    told from inside. Read from the app-path Flatpak records for the running
    instance, which is where it deployed the app.
    """
    try:
        text = Path(info_path).read_text(errors="replace")
    except OSError:
        return None
    match = re.search(r"^app-path=(.+)$", text, re.MULTILINE)
    if not match:
        return None
    path = match.group(1).strip()
    if path.startswith("/var/lib/flatpak/"):
        return "system"
    if "/.local/share/flatpak/" in path:
        return "user"
    return None


def flatpak_branch(info_path=Path("/.flatpak-info")):
    """The branch of the Flatpak this sandbox runs, or None outside one.

    The release's .flatpak bundle is on "master". A repository that builds
    the app (FlatPark, Flathub) ships "stable", and updates it there.
    """
    try:
        text = Path(info_path).read_text(errors="replace")
    except OSError:
        return None
    match = re.search(r"^branch=(.+)$", text, re.MULTILINE)
    return match.group(1).strip() if match else None


FLATPARK_PAGE = f"https://flatpark.org/apps/{FLATPAK_APP_ID}"


def _flatpak_update_message(rel, installation, branch=None):
    """How to install release `rel` over the Flatpak that is running.

    A copy installed from a repository is updated from it: installing the
    bundle over it would add a "master" branch beside it, make that one
    current, and leave the repository's updates on the branch no longer
    launched.

    A bundle is installed with the same flag as the copy it replaces. Without
    --user, flatpak installs a second, system-wide copy beside a per-user
    one, and every launch keeps starting the per-user one: it comes first
    (#315).

    A bundle has no repository behind it, and Flatpak does not say so:
    `flatpak update` answers "Nothing to do", release after release (#568).
    """
    flag = {"user": "--user ", "system": "--system "}.get(installation, "")
    if branch and branch != "master":
        return tr("This copy comes from a Flatpak repository, where "
                  "v{version} arrives some time after its release. Update it "
                  "in your software center, or in a terminal with:\n\n"
                  "{command}", version=rel["version"],
                  command=f"flatpak update {flag}{FLATPAK_APP_ID}")
    _url, name, _size = asset_url(rel,
                                  lambda n: n.lower().endswith(".flatpak"))
    bundle = name or f"BedrockOnLinux-{rel['version']}-x86_64.flatpak"
    parts = [tr("This copy was installed from the .flatpak file of a "
                "release, so “flatpak update” finds nothing for it. Download "
                "{file} from {url}, then open a terminal in the folder it is "
                "in and run:\n\n{command}", file=bundle, url=rel["url"],
                command=f"flatpak install {flag}./{bundle}")]
    if installation == "user":
        parts.append(tr("Keep --user: without it Flatpak adds a second, "
                        "system-wide copy, and this one keeps starting "
                        "instead."))
    parts.append(tr("For a copy that “flatpak update” keeps current, remove "
                    "this one and install the launcher from FlatPark. Your "
                    "worlds and settings stay. {url}", url=FLATPARK_PAGE))
    return "\n\n".join(parts)


def update_kind():
    """How the launcher is installed — decides how (and whether) it can
    replace itself: one of the keys of PLANS."""
    if os.environ.get("APPIMAGE"):
        return "appimage"
    if is_flatpak():
        return "flatpak"
    p = _self_path()
    package = _package_dir()
    if str(package).startswith("/nix/store/") \
            or str(p).startswith("/nix/store/"):
        return "nix"
    # A dev checkout — leave updates to git. `python3 -m bol` runs
    # bol/__main__.py, so argv[0] is inside the package, not beside .git.
    if (p.parent / ".git").exists() or (package.parent / ".git").exists():
        return "git"
    # pip, or a distribution's build of the wheel (#306): argv[0] is the
    # console script, writable in a venv or ~/.local/bin, and swapping a .pyz
    # in for it would leave the installed package behind, still the old one.
    # Under `python3 -m bol` it is the package's own __main__.py.
    if (package.parent.name in ("site-packages", "dist-packages")
            or p.parent == package):
        return package_format() or "system"
    if str(p).startswith(("/usr/", "/app/", "/bin/")):
        # Packaged. The release's own .deb and .rpm can be updated from
        # here, through the package manager that installed them (#294);
        # anything else is left to whoever packaged it.
        return package_format() or "system"
    if package.parent == p:
        # A .pyz: the package is inside the file argv[0] names. Whether the
        # file itself may be written is beside the point -- the update is
        # renamed over it -- and a folder that may not be written is said
        # as such by _swap_update. It was "Installed from a package —
        # update with your package manager", of a file no package manager
        # ever installed.
        return "file"
    if not os.access(p, os.W_OK):
        return package_format() or "system"   # read-only: not ours
    return "file"                          # a plain user-writable script


def package_format(runner=None):
    """'deb' or 'rpm' when the release's package installed this launcher.

    Asked of the package database rather than guessed from the path: a
    distribution's own build lives under /usr too, and is not ours to
    replace. Never inside a Flatpak, whose /usr is the runtime's.
    """
    if is_flatpak():
        return None
    runner = runner or subprocess.run
    target = str(_package_dir() / "__init__.py")
    for kind, argv in (("deb", ["dpkg-query", "-S", target]),
                       ("rpm", ["rpm", "-qf", "--qf", "%{NAME}\\n", target])):
        if runner is subprocess.run and not shutil.which(argv[0]):
            continue
        try:
            result = runner(argv, capture_output=True, text=True,
                            errors="replace", timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode:
            continue
        owner = (result.stdout or "").strip().splitlines()
        owner = owner[0].split(":", 1)[0].strip() if owner else ""
        if owner == PACKAGE:
            return kind
    return None


def _asset(rel, suffix):
    """(url, name, signed sha256 or None) of the asset ending in `suffix`."""
    for asset in rel.get("assets", []):
        if asset["name"].lower().endswith(suffix):
            return (asset["browser_download_url"], asset["name"],
                    asset.get("sha256"))
    return None, None, None


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _expected_sha256(rel, name, progress=None):
    """The SHA-256 `name` must have, or None when nothing states one.

    The signed data feed's digest when the release came from it; else the
    one in the release's checksum list, which every release since 2.2.8 has.
    """
    for asset in rel.get("assets", []):
        if asset["name"] == name and re.fullmatch(
                r"[0-9a-f]{64}", str(asset.get("sha256") or "")):
            return asset["sha256"]
    url, sums_name, _ = asset_url(rel, lambda n: n.endswith("-SHA256SUMS"))
    if not url:
        return None
    sums = CACHE / "updates" / sums_name
    sums.unlink(missing_ok=True)
    download(url, sums, label=sums_name, progress=progress)
    try:
        listing = sums.read_text(errors="replace")
    finally:
        sums.unlink(missing_ok=True)
    for line in listing.splitlines():
        digest, _, listed = line.strip().partition("  ")
        if listed.lstrip("*") == name and re.fullmatch(r"[0-9a-f]{64}",
                                                        digest.lower()):
            return digest.lower()
    return None


def _not_downloaded(rel, exc):
    """Why release `rel` could not be downloaded, for the player.

    It was download()'s own message on the status line: "Download failed
    after 5 attempts: <url>", then on a line of its own "IncompleteRead(0
    bytes read, 133360 more expected)".
    """
    if exc.dropped:
        return (f"v{rel['version']} could not be downloaded: the connection "
                f"kept dropping. v{VERSION} is kept; update again later, and "
                "the download goes on from where it stopped.")
    return (f"v{rel['version']} could not be downloaded: the server answered "
            f"“{exc.answer}”. v{VERSION} is kept; update again later, or "
            f"download it from {rel['url']}.")


def _fetch_checked(rel, url, name, target, progress=None, delta=None):
    """Download release asset `name` to `target`; an error message, or None.

    Nothing unchecked is ever left at `target`: a release that states no
    SHA-256 for the asset is refused, and so are bytes that do not match.
    The file is downloaded under a name carrying the version, so an
    interrupted download is only ever resumed with the bytes of the same
    release. `delta` may produce `target` from the installed file instead of
    downloading it whole; what it produces is checked like a download, and
    discarded for a full one when it does not match.
    """
    try:
        expected = _expected_sha256(rel, name, progress)
    except DownloadFailed as exc:
        return _not_downloaded(rel, exc)
    if not expected:
        return (f"Release v{rel['version']} lists no checksum for {name}, so "
                f"it was not installed — download it from {rel['url']}")
    target.unlink(missing_ok=True)
    if delta is not None:
        try:
            if delta(target) and _sha256(target) == expected:
                return None
        except Exception:
            pass
        target.unlink(missing_ok=True)
    try:
        download(url, target, label=name, progress=progress)
    except DownloadFailed as exc:
        return _not_downloaded(rel, exc)
    if _sha256(target) != expected:
        target.unlink(missing_ok=True)
        return (f"The downloaded {name} does not match the release's "
                "checksum, so it was not installed.")
    return None


def _staging(dest, rel):
    """Where the update to `dest` is downloaded: hidden, and per version.

    What earlier updates of `dest` left half-downloaded goes: a later
    release replaces them, and the unversioned name of older launchers is
    the one a resume could have mixed.
    """
    staged = dest.with_name(f".{dest.name}.{rel['version']}.new")
    leftovers = [dest.with_name(f"{dest.name}.new"),
                 dest.with_name(f"{dest.name}.new.part")]
    leftovers += dest.parent.glob(f".{glob.escape(dest.name)}.*.new.part")
    # An update install_waiting took and never put in place: it stopped
    # between the two renames.
    leftovers += dest.parent.glob(
        f"{glob.escape(rollback.next_path(dest).name)}.*.claimed")
    for leftover in leftovers:
        if leftover != staged.with_name(staged.name + ".part"):
            leftover.unlink(missing_ok=True)
    return staged


def _appimage_delta(dest, name):
    """A delta download of AppImage `name` from the installed `dest`.

    appimageupdatetool reads the update information the AppImage carries
    and fetches only the blocks that changed (the .zsync beside every
    release, #191). It is used when the host has it; the result is one more
    candidate for the SHA-256 check, never trusted for having come from it.
    Returns a callable for _fetch_checked, or None without the tool.
    """
    tool = shutil.which("appimageupdatetool")
    if not tool:
        return None

    def run(target):
        with tempfile.TemporaryDirectory(
                prefix=".bol-delta-", dir=str(dest.parent)) as work:
            result = subprocess.run(
                [tool, str(dest)], cwd=work, capture_output=True, text=True,
                errors="replace", timeout=900)
            produced = Path(work) / name
            if result.returncode or not produced.is_file():
                return False
            os.replace(produced, target)
            return True
    return run


def _probe(kind, path, version, runner=None):
    """Start the staged launcher once; an error message, or None.

    `--version` imports the launcher and prints what it is, without a
    window, a prompt or a connection. A file that cannot do that here -- a
    truncated image, an interpreter it does not support, a FUSE it cannot
    mount -- is not swapped in.
    """
    runner = runner or subprocess.run
    argv = [str(path), "--version"] if kind == "appimage" \
        else [sys.executable, str(path), "--version"]
    env = dict(os.environ, **{rollback.PROBE_ENV: "1"})
    try:
        result = runner(argv, capture_output=True, text=True,
                        errors="replace", timeout=120, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"it could not be started ({exc})"
    said = ((result.stdout or "") + (result.stderr or "")).strip()
    if result.returncode:
        last = said.splitlines()[-1].strip() if said else "no output"
        return f"it exited with {result.returncode} ({last})"
    if version not in said:
        return f"it does not report version {version}"
    return None


def _keep_previous(dest):
    """Keep the file about to be replaced, for bol.rollback."""
    backup = rollback.backup_path(dest)
    backup.unlink(missing_ok=True)
    try:
        os.link(dest, backup)           # no copy: the swap leaves it behind
    except OSError:
        shutil.copy2(dest, backup)
    return backup


def _waiting_note(dest):
    """The record of which update waits beside the .pyz `dest`."""
    waiting = rollback.next_path(dest)
    return waiting.with_name(waiting.name + ".json")


def _identity(path):
    """What tells the file at `path` from one put there later."""
    info = os.stat(path)
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _waiting_record(dest):
    """What the update waiting beside `dest` is, while it is still the
    update of the file there now: {'version', 'from', 'file'}, else None."""
    if not os.path.lexists(rollback.next_path(dest)):
        return None
    try:
        record = json.loads(_waiting_note(dest).read_text(encoding="utf-8"))
        if (isinstance(record, dict) and record.get("from") == VERSION
                and isinstance(record.get("version"), str)
                and record.get("file") == _identity(dest)):
            return record
    except (OSError, ValueError):
        pass
    return None


def _leave_waiting(dest, staged, rel):
    """Leave the checked update `staged` beside the .pyz `dest`.

    A launcher started from a .pyz reads each module out of the file the
    first time it needs it, by the file's path and at the offsets it read
    when it started. Renamed over the file at once, the update broke the
    window that had just installed it: told "Restart now?" No, it kept
    running, and its next page or the end of its next game read the new
    file's bytes at the old offsets ("bad local file header", "SyntaxError:
    invalid non-printable character U+0003"). So the file stays as it is
    while this window runs, and install_waiting puts the update in its
    place once no launcher runs from it.
    """
    note = _waiting_note(dest)
    record = {"version": rel["version"], "from": VERSION,
              "file": _identity(dest)}
    try:
        partial = note.with_name(note.name + ".tmp")
        partial.write_text(json.dumps(record), encoding="utf-8")
        os.replace(partial, note)
        os.replace(staged, rollback.next_path(dest))
    except OSError as exc:
        staged.unlink(missing_ok=True)
        note.unlink(missing_ok=True)
        return ("error", f"v{rel['version']} was downloaded and checked, but "
                         f"could not be kept beside {dest} "
                         f"({exc.strerror or exc}) — kept v{VERSION}.")
    return ("ok", f"Updated to v{rel['version']} — restart to use it.")


def install_waiting(dest=None, launchers=None):
    """Put the update waiting beside the .pyz `dest` in its place.

    The last launcher to leave the file does it, at its exit, or else the
    next one to start, before it reads anything more out of the old file
    (bol.__main__). Returns the version put in place, or None: nothing
    waits, a launcher still runs from the file, or what waits is not the
    update of the file there any more -- that is then thrown away, never
    put in place. Imports nothing once the file is replaced, and never
    raises.
    """
    try:
        dest = Path(dest) if dest is not None else _self_path()
        waiting = rollback.next_path(dest)
        if not os.path.lexists(waiting):
            return None
        record = _waiting_record(dest)
        if record is None:
            # The file was replaced since, or the record is unreadable: what
            # waits was checked against another file.
            waiting.unlink(missing_ok=True)
            _waiting_note(dest).unlink(missing_ok=True)
            return None
        if (launchers or _other_launchers)(dest):
            return None
        # Taken by one launcher only, should two leave at once: the other
        # would keep the new file as the previous one.
        taken = waiting.with_name(f"{waiting.name}.{os.getpid()}.claimed")
        try:
            os.rename(waiting, taken)
        except OSError:
            return None
        try:
            _keep_previous(dest)
        except OSError:
            pass            # no predecessor kept: still a checked update
        try:
            os.replace(taken, dest)
        except OSError:
            try:
                os.rename(taken, waiting)
            except OSError:
                pass
            return None
        rollback.arm(dest, record["from"], record["version"])
        _waiting_note(dest).unlink(missing_ok=True)
        return record["version"]
    except Exception:  # noqa: BLE001 - at exit or at start: never in the way
        return None


def _swap_update(rel, kind, progress=None):
    """Replace the running AppImage or .pyz with the release's.

    An AppImage is replaced at once: a running one reads from its own
    mount, which keeps the old file open. A .pyz is read from by path, and
    its update waits beside it until no launcher runs from it
    (_leave_waiting).
    """
    plan = PLANS[kind]
    dest = Path(os.environ["APPIMAGE"]) if kind == "appimage" \
        else _self_path()
    url, name, _ = _asset(rel, plan.suffix)
    if not url:
        return ("error", f"No {plan.suffix.lstrip('.')} in release "
                         f"v{rel['version']} to update from — download it "
                         f"from {rel['url']}")
    if not os.access(dest.parent, os.W_OK | os.X_OK):
        # The new file is downloaded beside the old one and renamed over
        # it. In a folder this account may not write in, the download
        # started, then failed on "could not be saved: this account may not
        # write in <folder>/.<name>.<version>.new.part", a hidden file the
        # player never asked about.
        what = "AppImage" if kind == "appimage" else "launcher"
        return ("error", f"The update cannot replace {dest}: this account "
                         f"may not write in {dest.parent}. Move the {what} "
                         "to a folder of yours, your home folder say, then "
                         f"update again; or download v{rel['version']} from "
                         f"{rel['url']}.")
    busy = _pyz_in_use(rel, dest) if kind == "file" else None
    if busy:
        return ("error", busy)
    record = _waiting_record(dest) if kind == "file" else None
    if record and record["version"] == rel["version"]:
        # Downloaded, checked and run once already: it waits for this
        # window to close.
        return ("ok", f"Updated to v{rel['version']} — restart to use it.")
    staged = _staging(dest, rel)
    delta = _appimage_delta(dest, name) if kind == "appimage" else None
    problem = _fetch_checked(rel, url, name, staged, progress, delta)
    if problem:
        return ("error", problem)
    if kind == "file" and not zipfile.is_zipfile(staged):
        staged.unlink(missing_ok=True)      # a .pyz is a shebang + zip
        return ("error", "The downloaded update looked wrong — kept the "
                         "current version.")
    os.chmod(staged, 0o755 if kind == "appimage" else dest.stat().st_mode)
    problem = _probe(kind, staged, rel["version"])
    if problem:
        staged.unlink(missing_ok=True)
        return ("error", f"v{rel['version']} was downloaded and checked, but "
                         f"{problem} on this system — kept v{VERSION}.")
    # Asked again: a launcher may have started from it during the download.
    busy = _pyz_in_use(rel, dest) if kind == "file" else None
    if busy:
        staged.unlink(missing_ok=True)
        return ("error", busy)
    if kind == "file":
        return _leave_waiting(dest, staged, rel)
    try:
        _keep_previous(dest)
    except OSError:
        pass                # no predecessor kept: still a checked update
    staged.replace(dest)
    rollback.arm(dest, VERSION, rel["version"])
    return ("ok", f"Updated to v{rel['version']} — restart to use it.")


def _installer(kind, package):
    """The command that installs `package` as root, or None."""
    if not shutil.which("pkexec"):
        return None
    if kind == "deb":
        if shutil.which("apt-get"):
            return ["pkexec", "apt-get", "install", "-y", str(package)]
        return ["pkexec", "dpkg", "-i", str(package)]
    if shutil.which("dnf"):
        return ["pkexec", "dnf", "install", "-y", str(package)]
    if shutil.which("zypper"):
        # The release's .rpm is not signed; zypper refuses that unless told.
        return ["pkexec", "zypper", "--non-interactive", "install",
                "--allow-unsigned-rpm", str(package)]
    return ["pkexec", "rpm", "-U", str(package)]


def _manual_command(kind, package):
    if kind == "deb":
        return f"sudo apt install {package}"
    return f"sudo dnf install {package}"


def _installed_starts(version):
    """Whether the launcher the package manager just installed starts.

    None when it does, else what went wrong. The package manager keeps no
    previous version to swap back, so this cannot undo the install; it can
    say so at once, with the way back, instead of at the next start.
    """
    command = shutil.which(PACKAGE)
    if not command:
        return None                     # nothing to ask: do not guess
    env = dict(os.environ, **{rollback.PROBE_ENV: "1"})
    try:
        result = subprocess.run([command, "--version"], capture_output=True,
                                text=True, errors="replace", timeout=120,
                                env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"it could not be started ({exc})"
    said = ((result.stdout or "") + (result.stderr or "")).strip()
    if result.returncode or version not in said:
        last = said.splitlines()[-1].strip() if said else "no output"
        return f"it does not start (exit {result.returncode}: {last})"
    return None


def _other_launchers(script=None, proc=Path("/proc")):
    """The other processes running this launcher, by PID.

    Told by the script a Python interpreter was started with, as /proc
    shows it: the package's /usr/bin link, the file it points to, or the
    path a restart (execv) names. Every user's processes are looked at --
    another account's launcher runs the same files -- though a relative
    path is only followed where the process's folder can be read.
    """
    script = os.path.realpath(script or _self_path())
    names = {os.path.basename(script), PACKAGE}
    found = []
    try:
        entries = [entry for entry in os.listdir(proc) if entry.isdigit()]
    except OSError:
        return []
    for entry in entries:
        if int(entry) == os.getpid():
            continue
        base = Path(proc) / entry
        try:
            argv = (base / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if not os.path.basename(os.fsdecode(argv[0])).startswith("python"):
            continue
        # python3 [-X dev] <script> ...: the script is among the first few.
        for arg in argv[1:4]:
            path = os.fsdecode(arg)
            if os.path.basename(path) not in names:
                continue
            if not os.path.isabs(path):
                try:
                    path = os.path.join(os.readlink(base / "cwd"), path)
                except OSError:
                    continue
            if os.path.realpath(path) == script:
                found.append(int(entry))
                break
    return sorted(found)


def _running_games():
    """The games running from any profile, as their sessions recorded
    them: this window's own included."""
    from . import instances
    try:
        return instances.list_instances(prune=False)
    except Exception:  # noqa: BLE001 - nothing could be read: none known
        return []


def _busy_here():
    """Whether this process is installing, repairing or playing Minecraft:
    it holds its profile's lock, or the shared game files'."""
    from . import prefix
    try:
        return prefix.held_here() or prefix.held_here(
            prefix.shared_lock_path())
    except Exception:  # noqa: BLE001 - nothing could be read: not busy
        return False


def _package_in_use(rel, games=None, here=None, launchers=None):
    """Why the package cannot be installed now, or None when it can.

    The package manager replaces the launcher's files where they are, and a
    launcher that is running reads some of them only when it first needs
    them: the window watching a game, once the game closes, or another
    launcher at its next page or command. It would then run the new
    version's code inside the old one, and fail in ways no release was
    ever tried in. So nothing is installed while one runs.
    """
    version = rel["version"]
    if (games or _running_games)():
        return (f"v{version} was not installed: Minecraft is running, and "
                "the update would replace the launcher under it. Close "
                "Minecraft, then update again.")
    if (here or _busy_here)():
        return (f"v{version} was not installed: Minecraft is being "
                "installed or repaired, and the update would replace the "
                "launcher doing it. Let it finish, then update again.")
    others = (launchers or _other_launchers)()
    if others:
        return _launchers_in_the_way(rel, others)
    return None


def _launchers_in_the_way(rel, others):
    """Why the update waits for the other launchers ``others`` (PIDs)."""
    from .prefix import _end_it_advice, _launcher_label
    return (f"v{rel['version']} was not installed: another {PRETTY} is "
            f"running ({_launcher_label(others)}), and the update would "
            "replace the launcher under it. Close it, then update "
            f"again. {_end_it_advice(others)}")


def _pyz_in_use(rel, dest, launchers=None):
    """Why the .pyz ``dest`` cannot be replaced now, or None when it can.

    A launcher started from a .pyz reads each module out of the file the
    first time it needs it, by the file's path and at the offsets it read
    when it started. The new file renamed over it gave such a launcher the
    new file's bytes at the old offsets, and its next import failed
    ("SyntaxError: invalid non-printable character U+0003"): the window
    watching a game when the game closed, or the next page opened. No
    rename keeps those offsets right, so the file is not replaced while
    another launcher runs from it.
    """
    others = (launchers or _other_launchers)(dest)
    return _launchers_in_the_way(rel, others) if others else None


def _package_update(rel, kind, progress=None):
    """Download the release's `kind` package, check it, and install it.

    The password prompt is the system's (pkexec), as for any package; the
    file it installs is the one whose SHA-256 the release states. apt and
    dnf install what they are given, as root: never an unchecked file.
    Never while a game or another launcher runs (_package_in_use): asked
    before the download, and again once it is done.
    """
    suffix = PLANS[kind].suffix
    url, name, _ = _asset(rel, suffix)
    if not url:
        return ("error", f"No {suffix} in release v{rel['version']} to update "
                         f"from — download it from {rel['url']}")
    busy = _package_in_use(rel)
    if busy:
        return ("error", busy)
    package = CACHE / "updates" / name
    package.parent.mkdir(parents=True, exist_ok=True)
    problem = _fetch_checked(rel, url, name, package, progress)
    if problem:
        return ("error", problem)
    argv = _installer(kind, package)
    if argv is None:
        return ("system", f"Downloaded v{rel['version']} to {package}. "
                          f"Install it with: {_manual_command(kind, package)}")
    busy = _package_in_use(rel)
    if busy:
        package.unlink(missing_ok=True)
        return ("error", busy)
    try:
        result = subprocess.run(argv, capture_output=True, text=True,
                                errors="replace", timeout=1800)
    except (OSError, subprocess.SubprocessError) as exc:
        return ("error", f"Could not start the package manager ({exc}). "
                         f"Install {package} with: "
                         f"{_manual_command(kind, package)}")
    if result.returncode in (126, 127) and argv[0] == "pkexec":
        # pkexec: the prompt was dismissed, or no agent could show one.
        return ("error", "The update was downloaded but not installed: the "
                         "password prompt was cancelled. Install it with: "
                         f"{_manual_command(kind, package)}")
    if result.returncode:
        said = [line for line in (result.stderr or result.stdout or "")
                .splitlines() if line.strip()]
        return ("error", f"The package manager could not install v"
                         f"{rel['version']} (exit {result.returncode}"
                         + (f": {said[-1].strip()}" if said else "")
                         + f"). The package is in {package}.")
    package.unlink(missing_ok=True)
    broken = _installed_starts(rel["version"])
    if broken:
        previous = (f"https://github.com/{SELF_REPO}/releases/tag/"
                    f"v{VERSION}")
        return ("error", f"v{rel['version']} was installed, but {broken}. "
                         f"This window still runs v{VERSION}: reinstall its "
                         f"{suffix} from {previous} to go back, and please "
                         "report it.")
    return ("ok", f"Updated to v{rel['version']} — restart to use it.")


def _handoff(rel, kind):
    """Who updates an install that is not the launcher's to replace."""
    if kind == "git":
        return ("git", "This is a git checkout — run `git pull` to update.")
    if kind == "flatpak" or (kind == "system" and is_flatpak()):
        return ("system", _flatpak_update_message(
            rel, flatpak_installation(), flatpak_branch()))
    if kind == "nix":
        return ("system",
                f"Installed with Nix — v{rel['version']} arrives through "
                "your flake or channel: `nix flake update` where the input "
                "is declared, then rebuild.")
    return ("system",
            f"Installed from a package — update with your package "
            f"manager, or download v{rel['version']} from {rel['url']}")


def self_update(rel, progress=None):
    """Replace the running launcher with release `rel`. Returns (state, msg);
    state is 'ok' | 'git' | 'system' | 'error'. Never raises — callers just
    show the message."""
    kind = update_kind()
    plan = PLANS.get(kind, PLANS["system"])
    # In the activity log a report carries: one of an update that failed held
    # no trace of the attempt (#566).
    info(f"Updating the launcher from v{VERSION} to v{rel['version']} "
         f"({kind}) …")
    try:
        if plan.how == "swap":
            return _swap_update(rel, kind, progress)
        if plan.how == "package":
            return _package_update(rel, kind, progress)
        return _handoff(rel, kind)
    except BolError as e:
        return ("error", str(e))
    except Exception as e:
        return ("error", f"Update failed: {e}")


def describe_install():
    """One line for Settings and `network`: how this install updates."""
    kind = update_kind()
    return {
        "appimage": "AppImage — replaces itself, keeps the previous one",
        "file": "Portable .pyz — replaces itself, keeps the previous one",
        "deb": ".deb — installed through apt, with your password",
        "rpm": ".rpm — installed through your package manager, with your "
               "password",
        "flatpak": "Flatpak — updated with flatpak",
        "nix": "Nix — updated through your flake or channel",
        "git": "git checkout — updated with git pull",
        "system": "distribution package — updated by your package manager",
    }.get(kind, kind) + f" ({PRETTY} {VERSION})"
