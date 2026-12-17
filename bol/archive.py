"""Safe extraction helpers for untrusted TAR archives, and for copying a
folder the player picked."""
# SPDX-License-Identifier: MIT

import os
import posixpath
import shutil
import stat
import tarfile
from pathlib import Path, PurePosixPath


def _not_plain(folder, names):
    """copytree's ``ignore`` for a picked folder: what is neither a file nor
    a folder, and links to anything but a plain file."""
    left_out = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                if not stat.S_ISREG(os.stat(path).st_mode):
                    left_out.append(name)
            elif not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                left_out.append(name)
        except OSError:
            left_out.append(name)  # a link to nothing
    return left_out


def copy_picked_folder(source, destination, **kwargs):
    """Copy a folder the player picked to import it: its files and folders,
    and the plain files its links point to.

    Its other links are left out, as are pipes and devices: copytree
    followed them all, so a link to the home folder copied all of it into
    the game, a link to its own folder went round until the path was too
    long, and a link to /dev/zero filled the drive.
    """
    return shutil.copytree(source, destination, symlinks=False,
                           ignore=_not_plain, **kwargs)


def leaves_folder(name):
    """True for an archive member's (or a package's) path that leads out of
    the folder it is unpacked in: an absolute one, as "/x" or "C:/x", or one
    that goes up with "..".

    The game and its content are made on Windows, where a drive starts an
    absolute path, so "C:/Users/x/pack" is one too, as "/home/x/pack" is. A
    ":" anywhere else is a character like any other here: the mods refused
    it and the content importer took it, for the same file. A drive is a
    letter from A to Z: "é:notes.txt" or "Ω:x" is a name, which isalpha()
    alone took for a drive.
    """
    name = str(name).replace("\\", "/")
    drive = name[:1]
    return (name.startswith("/")
            or name[1:2] == ":" and drive.isascii() and drive.isalpha()
            or ".." in PurePosixPath(name).parts)


class UnsafeMember(ValueError):
    """A member whose path, or the link it is, leads outside the
    destination: ``name`` is the member's, for a caller that says so in its
    own words."""

    def __init__(self, message, name):
        super().__init__(message)
        self.name = name


def _normalise_member_name(member):
    raw_name = member.name
    if not raw_name or leaves_folder(raw_name):
        raise UnsafeMember(f"unsafe path in TAR archive: {raw_name}",
                           raw_name)
    name = posixpath.normpath(raw_name)
    if name in ("", "."):
        if member.isdir():
            return None
        raise ValueError(f"unsafe path in TAR archive: {raw_name}")
    return name


def _normalise_link_target(name, target, *, symlink):
    if not target or PurePosixPath(target).is_absolute():
        raise UnsafeMember(
            f"unsafe link in TAR archive: {name} -> {target}", name)
    base = posixpath.dirname(name) if symlink else ""
    resolved = posixpath.normpath(posixpath.join(base, target))
    if resolved in ("", ".", "..") or resolved.startswith("../"):
        raise UnsafeMember(
            f"unsafe link in TAR archive: {name} -> {target}", name)
    return resolved


def _remove_extraction_tree(path):
    """Remove a failed staging tree without following its symlinks."""
    try:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)
    except FileNotFoundError:
        pass


def safe_extract_tar(archive, destination):
    """Extract an untrusted :class:`tarfile.TarFile` into an empty directory.

    Every member is validated before extraction.  Absolute paths, ``..`` path
    components, duplicate/conflicting entries, links that resolve outside the
    destination and special files are rejected.  Relative symlinks and hard
    links are supported when their targets remain wholly inside the archive.

    Extraction is manual rather than delegated to ``TarFile.extractall`` so
    the policy is identical on every supported Python version.  The staging
    directory is removed if an error occurs after extraction has started.
    """
    destination = Path(destination)
    members = archive.getmembers()
    entries = {}
    directories = []

    # Validate the complete archive before creating or changing destination.
    for member in members:
        name = _normalise_member_name(member)
        if name is None:
            continue
        if name in entries:
            raise ValueError(f"duplicate path in TAR archive: {member.name}")

        target = None
        if member.isdir():
            kind = "directory"
            directories.append((name, member.mode))
        elif member.isfile():
            kind = "file"
        elif member.issym():
            kind = "symlink"
            target = _normalise_link_target(
                name, member.linkname, symlink=True)
        elif member.islnk():
            kind = "hardlink"
            target = _normalise_link_target(
                name, member.linkname, symlink=False)
        else:
            # Devices, FIFOs, sockets and implementation-specific entries do
            # not belong in either of the application archives using this
            # helper and can have dangerous extraction semantics.
            raise ValueError(
                f"unsupported entry in TAR archive: {member.name}")
        entries[name] = (member, kind, target)

    # No archive member may be nested below another member that is not a real
    # directory.  In particular, this prevents writes through a symlink even
    # when the link itself has a destination-internal target.
    for name in entries:
        parts = PurePosixPath(name).parts
        for end in range(1, len(parts)):
            parent = PurePosixPath(*parts[:end]).as_posix()
            parent_entry = entries.get(parent)
            if parent_entry and parent_entry[1] != "directory":
                raise ValueError(
                    f"archive member is nested below a {parent_entry[1]}: "
                    f"{name}")

    # Hard links must ultimately name a regular file supplied by this same
    # archive.  Resolving the graph up front also rejects cycles and links to
    # directories/symlinks before any filesystem changes occur.
    hardlink_targets = {}

    def regular_target(name, trail=()):
        if name in trail:
            raise ValueError(f"hard-link cycle in TAR archive: {name}")
        entry = entries.get(name)
        if entry is None:
            raise ValueError(
                f"hard-link target missing from TAR archive: {name}")
        _member, kind, target = entry
        if kind == "file":
            return name
        if kind != "hardlink":
            raise ValueError(
                f"hard-link target is not a regular file: {name}")
        return regular_target(target, trail + (name,))

    for name, (_member, kind, target) in entries.items():
        if kind == "hardlink":
            hardlink_targets[name] = regular_target(target, (name,))

    if destination.is_symlink():
        raise ValueError("TAR extraction destination must not be a symlink")
    if destination.exists():
        if not destination.is_dir():
            raise ValueError("TAR extraction destination is not a directory")
        if any(destination.iterdir()):
            raise ValueError("TAR extraction destination is not empty")

    extraction_started = False
    try:
        destination.mkdir(parents=True, exist_ok=True, mode=0o700)
        extraction_started = True

        # Use writable temporary directory modes; archive modes are restored
        # only after every child has been created.
        for name, (_member, kind, _target) in entries.items():
            if kind == "directory":
                (destination / name).mkdir(
                    parents=True, exist_ok=True, mode=0o700)

        # Extract only real files first.  Links are deliberately created later
        # so no regular-file write can ever traverse an archive-created link.
        for name, (member, kind, _target) in entries.items():
            if kind != "file":
                continue
            output = destination / name
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if output.exists() or output.is_symlink():
                raise ValueError(f"conflicting path in TAR archive: {name}")
            source = archive.extractfile(member)
            if source is None:
                raise tarfile.ExtractError(
                    f"could not read TAR archive member: {name}")
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(output, flags, 0o600)
            try:
                with source, os.fdopen(fd, "wb") as stream:
                    fd = -1
                    shutil.copyfileobj(source, stream)
            finally:
                if fd >= 0:
                    os.close(fd)
            output.chmod((member.mode & 0o777) | 0o600)

        for name, target in hardlink_targets.items():
            output = destination / name
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if output.exists() or output.is_symlink():
                raise ValueError(f"conflicting path in TAR archive: {name}")
            os.link(destination / target, output, follow_symlinks=False)

        for name, (member, kind, _target) in entries.items():
            if kind != "symlink":
                continue
            output = destination / name
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if output.exists() or output.is_symlink():
                raise ValueError(f"conflicting path in TAR archive: {name}")
            output.symlink_to(member.linkname)

        for name, mode in sorted(
                directories,
                key=lambda item: len(PurePosixPath(item[0]).parts),
                reverse=True):
            (destination / name).chmod((mode & 0o777) | 0o700)
    except Exception:
        if extraction_started:
            _remove_extraction_tree(destination)
        raise
