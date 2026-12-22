"""bol.content — import of .mcpack/.mcworld/.mcaddon/.mcskin content."""
# SPDX-License-Identifier: MIT

import errno
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
import zlib
from pathlib import Path

from . import staging, ziparchive
from .archive import UnsafeMember, copy_picked_folder, safe_extract_tar
from .log import die, ok, warn
from .perfcheck import find_options_file
from .prefix import _mc_running, active_prefix

# Minecraft Bedrock normally imports these by "opening" the file, which has no
# handler under Wine — so worlds/packs can't be imported in-game. We unpack
# them straight into the game's com.mojang folders instead.
COM_MOJANG_REL = ("drive_c/users/steamuser/AppData/Roaming/Minecraft Bedrock/"
                  "Users/Shared/games/com.mojang")

# A prefix holds one com.mojang per account the player has signed in with,
# plus the Users/Shared one above for playing signed out. Packs are shared
# between accounts, but worlds, world templates and skins belong to whoever
# is signed in, and the game only ever reads those from that account's own
# folder. Unpacking them into Users/Shared therefore imports them somewhere a
# signed-in game never looks, which is why an imported .mctemplate never
# reached the template list (#188).
_PER_ACCOUNT_SUBS = frozenset({
    "custom_skins", "minecraftWorlds", "world_templates",
})


def _mojang_dir(prefix=None):
    """Users/Shared of the edition PLAY starts: Preview keeps its own."""
    from .perfcheck import game_data_folder
    rel = COM_MOJANG_REL.replace("/Minecraft Bedrock/",
                                 "/%s/" % game_data_folder(), 1)
    return (prefix or active_prefix()) / rel


def _active_mojang_dir(prefix=None):
    """The com.mojang folder the game itself used last, or None.

    Minecraft keeps its settings beside the content of the account it is
    signed in as, so the most recently written options.txt marks the profile
    whose worlds and templates the player is actually shown. None means the
    game has never run here, which is the normal state before the first
    launch and leaves nothing to prefer over the shared folder.
    """
    options = find_options_file(prefix or active_prefix())
    if options is None:
        return None
    base = options.parent.parent
    return base if base.name == "com.mojang" else None


def _content_dir(sub, prefix=None):
    """The com.mojang folder the game reads *sub* from."""
    if sub in _PER_ACCOUNT_SUBS:
        active = _active_mojang_dir(prefix)
        if active is not None:
            return active
    return _mojang_dir(prefix)


def game_content_dir(prefix=None):
    """The com.mojang folder to show the player.

    Their own account's folder, since that is where the worlds, templates and
    screenshots they are looking for live; the shared one only until the game
    has run once.
    """
    return _active_mojang_dir(prefix) or _mojang_dir(prefix)


def _report_shared_leftovers(sub, prefix=None):
    """Name what an earlier import left in the folder the game skips.

    Everything used to be unpacked into Users/Shared, so an install that
    imported worlds or templates before this fix still has them there,
    invisible to a signed-in game. Say where they are rather than moving
    them: the same folder holds the real saves of anyone who plays signed
    out, and those are not ours to relocate.
    """
    shared = _mojang_dir(prefix)
    if _content_dir(sub, prefix) == shared:
        return
    try:
        stale = sorted(p.name for p in (shared / sub).iterdir() if p.is_dir())
    except OSError:
        return
    if stale:
        warn(f"{shared / sub} also holds {', '.join(stale)}. The game only "
             "reads that folder when nobody is signed in — import those "
             "files again if they never showed up in-game.")


def _safe_component(name):
    """A filesystem-safe folder name derived from a pack/world name."""
    # Pack names often carry the game's colour codes (§c, §l): drop them
    # rather than turn each into an underscore.
    name = re.sub(r"§.?", "", name or "")
    name = re.sub(r"[^\w .()\-]+", "_", name.strip()) or "imported"
    return name[:96]


def _unique_path(p: Path):
    if not p.exists():
        return p
    for i in range(2, 1000):
        cand = p.with_name(f"{p.name} ({i})")
        if not cand.exists():
            return cand
    return p.with_name(f"{p.name} ({os.getpid()})")


# A string, kept as it is, or what the game skips between two of them.
_JSON_COMMENTS = re.compile(
    r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', re.S)
_JSON_LAST_COMMA = re.compile(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', re.S)


def read_manifest(path):
    """A pack's manifest.json as the object it is, or None.

    Read as leniently as the game reads it: a byte order mark, comments, a
    comma after the last item and a line break inside a text are all in packs
    players download, and Python's json refuses each of them. Such a
    behaviour pack was taken for a resource pack and put in the folder the
    game does not look for it in, and such a template for a world.
    """
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="ignore")
    except OSError:
        return None
    try:
        manifest = json.loads(text, strict=False)
    except ValueError:
        text = _JSON_COMMENTS.sub(lambda m: m.group(1) or " ", text)
        text = _JSON_LAST_COMMA.sub(lambda m: m.group(1) or "", text)
        try:
            manifest = json.loads(text, strict=False)
        except ValueError:
            return None
    return manifest if isinstance(manifest, dict) else None


def _pack_subfolder(manifest):
    """The com.mojang subfolder a pack belongs in, from its manifest modules."""
    types = set()
    try:
        for m in manifest.get("modules", []):
            t = (m.get("type") or "").lower()
            if t:
                types.add(t)
    except Exception:
        pass
    if types & {"skin_pack", "skins"}:
        return "skin_packs"
    if types & {"data", "script", "client_data"}:
        return "behavior_packs"
    if types & {"world_template"}:
        return "world_templates"
    return "resource_packs"


def _lang_value(pack_root: Path, key: str):
    """``key`` from the pack's own translations, English first.

    Many packs name themselves ``pack.name`` in their manifest and give the
    real name in texts/<language>.lang, the way the game expects.
    """
    texts = pack_root / "texts"
    candidates = [texts / "en_US.lang", texts / "en_GB.lang"]
    try:
        candidates += sorted(texts.glob("*.lang"))
    except OSError:
        pass
    for lang in candidates:
        try:
            lines = lang.read_text(encoding="utf-8-sig",
                                   errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            name, sep, value = line.partition("=")
            if sep and name.strip() == key:
                value = value.split("\t#", 1)[0].split("  #", 1)[0].strip()
                if value:
                    return value
    return None


def pack_text(pack_root: Path, value):
    """A manifest name or description, its translation key resolved."""
    value = str(value or "").strip()
    if re.fullmatch(r"[\w.]+\.(name|description)", value):
        return _lang_value(Path(pack_root), value) or ""
    return value


def _install_pack_tree(pack_root: Path, prefix, fallback_name: str):
    """Move one extracted pack (dir containing manifest.json) into com.mojang."""
    manifest = read_manifest(pack_root / "manifest.json") or {}
    sub = _pack_subfolder(manifest)
    try:
        nm = pack_text(pack_root, manifest.get("header", {}).get("name")) \
            or fallback_name
    except Exception:
        nm = fallback_name
    dest = _unique_path(_content_dir(sub, prefix) / sub
                        / _safe_component(str(nm)))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pack_root), str(dest))
    return sub, dest


def _extract(archive, dest: Path):
    """Unpack a zip into ``dest``, refusing entries that would leave it.

    Archives Python's zipfile refuses although nothing is missing from them
    (a file list away from where the end record says) are read by
    bol.ziparchive; one using a compression only 7-Zip knows goes to the
    system's tool. Anything else that cannot be unpacked stops the import
    with what is wrong with it.
    """
    try:
        note = ziparchive.unpack(archive, dest)
    except ziparchive.UnsafePath as problem:
        # Said, not a traceback from the import command.
        die(_points_outside(Path(archive).name, problem.name))
    except ziparchive.ZipProblem as problem:
        if problem.kind == "unsupported":
            shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True)
            if _extract_with_tool(Path(archive), "zip", dest):
                return
        die(str(problem))
    if note:
        warn(note)


def _points_outside(label, name):
    return (f"{label} was not imported: “{name}” in it points outside its "
            "folder, which Minecraft content never does. Get it again from "
            "where it is published.")


_TAR_KINDS = ("tar", "gzip", "xz", "bzip2")


def _extract_tar(src: Path, kind: str, dest: Path):
    """Unpack a tar archive, plain or compressed, with the launcher's own
    checks (bol.archive), as a zip is.

    The system's tar refused a member leading outside its folder, or written
    through a link, in its own words and the player's language, and the
    import showed only its last line: "Exiting with failure status due to
    previous errors". Links are removed afterwards, as the tools' are.
    """
    try:
        with tarfile.open(src) as archive:
            members = archive.getmembers()
            ziparchive.require_room(
                dest, sum(m.size for m in members if m.isfile()), src.name)
            safe_extract_tar(archive, dest)
    except UnsafeMember as problem:
        die(_points_outside(src.name, problem.name))
    except ziparchive.ZipProblem as problem:
        die(str(problem))
    except ValueError as problem:
        die(f"{src.name} was not imported: its list of files is not one "
            f"Minecraft content has ({problem}). Get it again from where "
            "it is published.")
    except (tarfile.TarError, EOFError, zlib.error,
            ziparchive.LZMAError) as problem:
        die(f"{src.name} could not be read as a {kind} archive: it is cut "
            "short or damaged, or it holds one file rather than files and "
            "folders. Download it again, or extract it with your archive "
            f"manager and import what it holds ({problem}).")
    except OSError as problem:
        if problem.errno is not None:
            raise   # the drive's: full, or read-only
        die(f"{src.name} could not be read as a {kind} archive: it is cut "
            f"short or damaged ({problem}). Download it again.")
    for path in sorted(dest.rglob("*"), reverse=True):
        if path.is_symlink():
            path.unlink()


def _hoist_single_folder(dest: Path, marker: str):
    """Lift a world zipped inside one folder of its own up into ``dest``.

    Many .mcworld files are zipped from the folder above the world, so the
    archive holds ``My World/level.dat`` and the game, which looks for
    ``level.dat`` at the top, never lists it.
    """
    if (dest / marker).exists():
        return
    entries = [e for e in dest.iterdir() if e.name != "__MACOSX"]
    if len(entries) != 1 or not entries[0].is_dir() or \
            not (entries[0] / marker).exists():
        return
    inner = entries[0]
    for child in list(inner.iterdir()):
        shutil.move(str(child), str(dest / child.name))
    inner.rmdir()
    shutil.rmtree(dest / "__MACOSX", ignore_errors=True)


_NESTED_PACKS = (".mcpack", ".mcaddon", ".zip")
_NESTED_WORLDS = (".mcworld", ".mctemplate")


def _expand_nested(root: Path, depth=3):
    """Unpack the archives an add-on carries inside itself, in place.

    A .mcaddon is normally a zip of .mcpack files (one behaviour pack, one
    resource pack), not of the packs' folders, so its manifests are only
    found once those are unpacked too. Worlds bundled with an add-on are
    returned to be imported as worlds.
    """
    for _ in range(depth):
        nested = [f for f in root.rglob("*") if f.is_file()
                  and f.suffix.lower() in _NESTED_PACKS
                  and ziparchive.looks_like_zip(f)]
        if not nested:
            break
        for archive in nested:
            folder = _unique_path(archive.with_name(archive.stem))
            folder.mkdir(parents=True)
            _extract(archive, folder)
            archive.unlink()
    worlds = sorted(f for f in root.rglob("*") if f.is_file()
                    and f.suffix.lower() in _NESTED_WORLDS
                    and ziparchive.looks_like_zip(f))
    return worlds


_ARCHIVE_KINDS = (
    (b"Rar!\x1a\x07", "RAR"),
    (b"7z\xbc\xaf\x27\x1c", "7-Zip"),
    (b"\x1f\x8b", "gzip"),
    (b"\xfd7zXZ\x00", "xz"),
    (b"BZh", "bzip2"),
)


def _sniff(src: Path):
    """(kind, what to tell the player) for a file that is not a zip."""
    try:
        size = src.stat().st_size
        with open(src, "rb") as stream:
            head = stream.read(512)
    except OSError as exc:
        return "unreadable", f"{src.name} cannot be read ({exc})."
    if size == 0:
        return "empty", (f"{src.name} is empty: its download did not "
                         "finish. Download it again.")
    for magic, kind in _ARCHIVE_KINDS:
        if head.startswith(magic):
            return kind, None
    if head[257:262] == b"ustar":
        return "tar", None
    if head.startswith(b"MZ"):
        return "windows", (
            f"{src.name} is a Windows program or DLL, not Minecraft content. "
            "LeviLamina mods go on the Mods page; other client DLLs in "
            "Settings ▸ Tools ▸ Inject.")
    text = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if text.startswith((b"<!doctype", b"<html", b"<head", b"<?xml",
                        b"<meta", b"<script")):
        return "web-page", (
            f"{src.name} is a web page, not the content: the site sent "
            "its download page instead of the file (a link shortener or an "
            "advert page in between). Open the page in your browser, use its "
            "real download button, and import the file that gives.")
    return "unknown", (
        f"{src.name} is not a Minecraft file: .mcpack, .mcaddon, .mcworld "
        "and .mctemplate files are zip archives, and this one is not. If it "
        "came in another archive, extract it first, then import what it "
        "holds (or its folder).")


def _extract_with_tool(src: Path, kind: str, dest: Path):
    """Unpack a RAR/7-Zip/tar archive with whatever the system has.

    Returns False when no tool for it is installed. Links are removed
    afterwards: no world or pack needs one, and one could point outside.
    """
    if kind in _TAR_KINDS:
        _extract_tar(src, kind, dest)
        return True
    tools = [("bsdtar", ["-xf", str(src), "-C", str(dest)])]
    if kind in ("RAR", "7-Zip", "zip"):
        # "-p" with no password: a locked archive fails on it rather than
        # asking for one on a terminal there is none of ("Break signaled").
        for name in ("7z", "7zz", "7za"):
            tools.append((name, ["x", "-y", "-p", f"-o{dest}", str(src)]))
    if kind == "RAR":
        tools.append(("unrar", ["x", "-o+", "-y", "-p-", str(src),
                                str(dest) + "/"]))
    for name, arguments in tools:
        exe = shutil.which(name)
        if not exe:
            continue
        result = subprocess.run([exe, *arguments], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=False)
        if result.returncode == 0:
            for path in sorted(dest.rglob("*"), reverse=True):
                if path.is_symlink():
                    path.unlink()
            return True
        die(_tool_failure(src, kind, name, result.stderr, result.stdout))
    return False


# What the unpacking tools say, in their own words, and what it means.
_TOOL_FAILURES = (
    (re.compile(r"wrong password|incorrect password|password is incorrect"
                r"|passphrase|encrypted (?:archive|file)|password required",
                re.I),
     "{name} is locked with a password: get it again from where it is "
     "published, as a file that opens without one."),
    (re.compile(r"no space left|not enough space|disk full", re.I),
     "{name} was not imported: the drive holding Minecraft's data is full. "
     "Free some space, then import it again."),
    (re.compile(r"unsupported method|unsupported compression", re.I),
     "{name} uses a compression {tool} cannot unpack on this computer: get "
     "it again as a .zip, .mcpack or .mcworld."),
    (re.compile(r"crc failed|bad crc|data error|checksum error|corrupt",
                re.I),
     "{name} is damaged: some of its files do not unpack as they were "
     "packed. Download it again."),
    (re.compile(r"unexpected end|can ?not open the file as|is not (?:a )?"
                r"(?:rar )?archive|headers error|unconfirmed start|truncated"
                r"|damaged archive|unrecognized archive", re.I),
     "{name} could not be read as a {kind} archive: it is cut short or "
     "damaged. Download it again."),
)


def _tool_failure(src, kind, tool, *outputs):
    """Why ``tool`` could not unpack ``src``, in a sentence.

    The last line the tool wrote was the message: "Unexpected end of
    archive", "ERROR: CRC Failed : pack/blob.bin", or "Break signaled" for
    a locked 7-Zip archive, which asked for a password nobody could type.
    The archive's own name is left out of what is matched, so that one
    called "encrypted.7z" is not taken for a locked one.
    """
    texts = [(output or b"").decode("utf-8", "replace")
             .replace(str(src), "").replace(src.name, "")
             for output in outputs]
    for text in texts:
        for pattern, said in _TOOL_FAILURES:
            if pattern.search(text):
                return said.format(name=src.name, kind=kind, tool=tool)
    last = next((lines[-1] for lines in (t.strip().splitlines()
                                         for t in texts) if lines),
                "unknown error")
    return f"{src.name} could not be unpacked ({kind}) by {tool}: {last}"


def _is_levilamina_mod(manifest_path: Path):
    """A LeviLamina mod's manifest: name, entry and type, no pack header."""
    manifest = read_manifest(manifest_path) or {}
    return "header" not in manifest and "entry" in manifest


def _shallowest(root: Path, name: str):
    found = [p for p in root.rglob(name) if p.is_file()
             and "__MACOSX" not in p.parts]
    return min(found, key=lambda p: len(p.parts)) if found else None


def _is_template(world: Path):
    manifest = read_manifest(world / "manifest.json")
    return manifest is not None and \
        _pack_subfolder(manifest) == "world_templates"


def _install_world(root: Path, name: str, template: bool, prefix,
                   destinations):
    sub = "world_templates" if template else "minecraftWorlds"
    dest = _unique_path(_content_dir(sub, prefix) / sub
                        / _safe_component(name))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(root), str(dest))
    shutil.rmtree(dest / "__MACOSX", ignore_errors=True)
    kind = "world template" if template else "world"
    if destinations is not None:
        destinations.append(dest)
    ok(f"Imported {kind} → {dest}")
    _report_shared_leftovers(sub, prefix)
    return f"{kind}: {dest.name}"


def _import_unpacked(tmp: Path, name: str, ext: str, prefix, destinations):
    """Import what was unpacked into ``tmp`` (ours to move things out of)."""
    level = (tmp / "level.dat") if (tmp / "level.dat").is_file() else None
    if level is None and ext in (".mcworld", ".mctemplate"):
        # Zipped from the folder above the world, or deeper still.
        level = _shallowest(tmp, "level.dat")
    if level is None:
        _hoist_single_folder(tmp, "level.dat")
        if (tmp / "level.dat").is_file():
            level = tmp / "level.dat"
    if level is not None:
        world = level.parent
        template = ext == ".mctemplate" or (ext != ".mcworld" and
                                            _is_template(world))
        return [_install_world(world, name, template, prefix, destinations)]
    if ext in (".mcworld", ".mctemplate"):
        die(f"{name}{ext} has no level.dat: it is not a world.")

    results = []
    worlds = _expand_nested(tmp)
    for world in worlds:
        results += import_content(world, prefix, destinations)
    # World folders packed as they are (a .zip of a map, a folder of maps).
    world_dirs = []
    for level in sorted(tmp.rglob("level.dat"), key=lambda p: len(p.parts)):
        folder = level.parent
        if "__MACOSX" in folder.parts or any(
                folder == d or d in folder.parents for d in world_dirs):
            continue
        world_dirs.append(folder)
    manifests = sorted(tmp.rglob("manifest.json"), key=lambda p: len(p.parts))
    claimed, roots, mods = [], [], []
    for mf in manifests:
        r = mf.parent
        if "__MACOSX" in r.parts:
            continue
        # A world's own packs travel with the world.
        if any(r == d or d in r.parents for d in world_dirs):
            continue
        if any(str(r).startswith(str(c) + os.sep) for c in claimed):
            continue
        claimed.append(r)
        if _is_levilamina_mod(mf):
            mods.append(r)
            continue
        roots.append(r)
    if not roots and not worlds and not world_dirs:
        if mods:
            die(f"{name}{ext} is a LeviLamina mod, not an add-on: install it "
                "on the Mods page (Installed ▸ Import mod…).")
        _nothing_to_import(f"{name}{ext}", any(tmp.rglob("*.jar")))
    for folder in world_dirs:
        label = folder.name if folder != tmp else name
        results.append(_install_world(folder, label, _is_template(folder),
                                      prefix, destinations))
    for r in roots:
        sub, dest = _install_pack_tree(r, prefix, name)
        if destinations is not None:
            destinations.append(dest)
        label = sub.rstrip("s").replace("_", " ")
        results.append(f"{label}: {dest.name}")
        ok(f"Imported {label} → {dest}")
    return results


def _nothing_to_import(label, java_mods):
    if java_mods:
        die(f"{label} holds Java Edition mods (.jar files). They only "
            "run on Minecraft: Java Edition, not on Bedrock.")
    die(f"{label} holds no Minecraft pack or world: no manifest.json "
        "and no level.dat. It may be a mod for another program (Java "
        "Edition, LeviLamina: see the Mods page) or need extracting "
        "first.")


def _archive_names(path):
    """The names of the files a zip holds, or None when this cannot list
    them (an odd zip, which the import reads its own way)."""
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.namelist()
    except Exception:  # noqa: BLE001 - any unreadable list
        return None


def _check_folder(folder: Path):
    """Refuse a folder that holds nothing the import takes, before it is
    copied: it was copied whole first, the player's Downloads say, and
    only then found to hold no pack or world.

    What the import takes, as _import_unpacked finds it: a world's
    level.dat, a pack's manifest.json, or an archive (a .mcpack, a .mcworld,
    a .zip of them) whose list of files names one. An archive whose list
    cannot be read here is left to the import.
    """
    java_mods = False
    nested = _NESTED_PACKS + _NESTED_WORLDS
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "__MACOSX"]
        for name in files:
            if name in ("level.dat", "manifest.json"):
                return
            java_mods = java_mods or name.endswith(".jar")
            path = os.path.join(root, name)
            if os.path.splitext(name)[1].lower() not in nested or \
                    not ziparchive.looks_like_zip(path):
                continue
            names = _archive_names(path)
            if names is None:
                return
            for inner in names:
                base = inner.rstrip("/").rsplit("/", 1)[-1]
                if base in ("level.dat", "manifest.json") or \
                        os.path.splitext(base)[1].lower() in nested:
                    return
                java_mods = java_mods or base.endswith(".jar")
    _nothing_to_import(folder.name, java_mods)


def import_content(src, prefix=None, destinations=None):
    """Import a .mcpack/.mcaddon/.mcworld/.mctemplate/.mcskin into the game.

    Also takes a .zip of any of those, an unpacked pack or world folder, and
    archives the system can unpack (RAR, 7-Zip, tar). Returns a list of
    human-readable result strings. A list passed as ``destinations``
    receives the folder each item was unpacked into, for a caller that wants
    to take them out again (bol.catalog).
    """
    if not str(src).strip():
        # Path("") is the current folder: an empty name, such as an empty
        # variable in a script, copied all of it into the game, from the
        # home folder the whole of it.
        die("No file to import was named: the name given is empty.")
    src = Path(src).expanduser()
    if not src.exists():
        die(f"File not found: {src}")
    from .uwp import is_package_file  # noqa: PLC0415 - rarely needed
    if src.is_file() and is_package_file(src):
        # A build of the game, not content for it: a UWP package the player
        # kept (#387), installed beside the builds downloaded here.
        from .gamesetup import import_uwp_package  # noqa: PLC0415 - cycle
        dest = import_uwp_package(src)
        return [f"Minecraft build: Minecraft for Windows (UWP) {dest.name}"]
    ext = "" if src.is_dir() else src.suffix.lower()
    name = src.name if src.is_dir() else src.stem
    if src.is_dir():
        _check_folder(src)
    base = _mojang_dir(prefix)
    base.mkdir(parents=True, exist_ok=True)
    # An import killed half-way (a world of gigabytes, say) left its copy
    # in com.mojang for good: each one holds its folder now.
    staging.sweep(base, ".bol-import-*")
    work = Path(tempfile.mkdtemp(prefix=".bol-import-", dir=base))
    held = staging.hold(work)
    try:
        tmp = work / "content"
        if src.is_dir():
            copy_picked_folder(src, tmp)
        elif ziparchive.looks_like_zip(src):
            tmp.mkdir()
            _extract(src, tmp)
        else:
            kind, problem = _sniff(src)
            if problem is None:
                tmp.mkdir()
                if not _extract_with_tool(src, kind, tmp):
                    die(f"{src.name} is a {kind} archive, not a Minecraft "
                        "file. Extract it with your archive manager, then "
                        "import what it holds (or its folder).")
            else:
                die(problem)
        return _import_unpacked(tmp, name, ext, prefix, destinations)
    except OSError as exc:
        # A drive that fills up on the way: said, and what was unpacked is
        # taken away below.
        if exc.errno not in (errno.ENOSPC, errno.EDQUOT):
            raise
        die(f"{src.name} was not imported: the drive holding Minecraft's "
            "data is full. Free some space, then import it again.")
    finally:
        shutil.rmtree(work, ignore_errors=True)
        staging.release(held)


def cmd_import(paths):
    if not paths:
        die("Usage: bedrock-on-linux import "
            "<file.mcpack|.mcworld|.mcaddon|.mctemplate|.mcskin|.zip|folder"
            "|.appx> …")
    if _mc_running():
        warn("Minecraft appears to be running — close it before importing so "
             "the game picks up new content on next launch.")
    total = []
    for p in paths:
        total += import_content(p)
    ok(f"Done — imported {len(total)} item(s)")
