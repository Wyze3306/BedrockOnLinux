"""Unpacking the zip archives Minecraft content comes in, odd ones included.

Python's ``zipfile`` only reads an archive whose file list (the central
directory) sits exactly where the end record says, straight before it. Many
.mcworld and .mcpack files are written by phone apps and pack tools that get
a field of that end record wrong, or put something between the list and the
end record, and the game, 7-Zip and every file manager open them anyway.
From Python 3.14 ``zipfile.is_zipfile`` checks that too, so such a file was
called "cut short" although every byte of it was there.

``unpack`` tries ``zipfile`` first, then reads the archive itself: it finds
the file list wherever it really is, and without one walks the files' own
headers from the start of the archive. Only an archive that ends before its
last file does is called cut short; any other refusal names what is wrong.
"""
# SPDX-License-Identifier: MIT

import errno
import mmap
import shutil
import struct
import zipfile
import zlib
from pathlib import Path, PurePosixPath

try:
    from lzma import LZMAError
except ImportError:  # a Python built without lzma cannot meet one either
    LZMAError = zlib.error

LOCAL = b"PK\x03\x04"
CENTRAL = b"PK\x01\x02"
END = b"PK\x05\x06"
END64 = b"PK\x06\x06"
LOCATOR64 = b"PK\x06\x07"
DESCRIPTOR = b"PK\x07\x08"

_LOCAL_HEADER = struct.Struct("<4s5H3L2H")      # 30 bytes
_CENTRAL_HEADER = struct.Struct("<4s6H3L5H2L")  # 46 bytes
_END_RECORD = struct.Struct("<4s4H2LH")         # 22 bytes
_END64_RECORD = struct.Struct("<4sQ2H2L4Q")     # 56 bytes
_LOCATOR = struct.Struct("<4sLQL")              # 20 bytes

# Input read at a time: Deflate expands at most ~1000 times, so unpacking a
# chunk never needs more than some 64 MiB however a member was crafted.
_CHUNK = 1 << 16
_METHODS = {
    0: "stored", 8: "Deflate", 9: "Deflate64", 12: "bzip2", 14: "LZMA",
    93: "Zstandard", 95: "XZ", 98: "PPMd", 99: "AES-encrypted",
}


class ZipProblem(Exception):
    """Why an archive cannot be unpacked, in words for the player.

    ``kind`` is "truncated", "damaged", "encrypted", "unsupported" or
    "no-room": the caller may hand an unsupported compression to a system
    tool instead.
    """

    def __init__(self, kind, message):
        super().__init__(message)
        self.kind = kind


# Kept free on the drive besides what an archive takes once unpacked: one
# filled to its last byte breaks the game's saves and the launcher's files.
_HEADROOM = 64 << 20


def _size(count):
    if count >= 1 << 30:
        return f"{count / (1 << 30):.1f} GB"
    return f"{max(1, round(count / (1 << 20)))} MB"


def require_room(dest, size, label, again="import it again"):
    """Refuse, before anything is written, an archive that takes more room
    once unpacked than the drive holding ``dest`` has: one that said it
    held gigabytes of zeros (a "zip bomb") filled the drive to its last
    byte before the unpacking failed."""
    try:
        free = shutil.disk_usage(dest).free
    except OSError:
        return
    if size + _HEADROOM > free:
        raise ZipProblem("no-room", (
            f"{label} takes {_size(size)} once unpacked, and the drive it "
            f"goes to has {_size(free)} free. Free some space, then {again}."))


class UnsafePath(ValueError):
    """An entry that would be written outside the destination."""

    def __init__(self, name):
        super().__init__(f"unsafe path in zip archive: {name}")
        self.name = name


class _Entry:
    __slots__ = ("name", "flags", "method", "crc", "csize", "start")

    def __init__(self, name, flags, method, crc, csize, start):
        self.name, self.flags, self.method = name, flags, method
        self.crc, self.csize, self.start = crc, csize, start


def looks_like_zip(path):
    """True for a file that starts as a zip or that Python reads as one."""
    try:
        with open(path, "rb") as stream:
            head = stream.read(4)
    except OSError:
        return False
    return head in (LOCAL, END, DESCRIPTOR) or zipfile.is_zipfile(path)


def check_names(names):
    """Refuse a member that would land outside the folder it is unpacked in."""
    for name in names:
        p = PurePosixPath(name.replace("\\", "/"))
        if p.is_absolute() or ".." in p.parts:
            raise UnsafePath(name)


def _clear(dest: Path):
    for child in list(dest.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def unpack(src, dest, label=None):
    """Unpack the zip ``src`` into the existing folder ``dest``.

    Returns None when Python read it as it is, or a sentence saying how an
    odd archive was read. Raises ZipProblem when it cannot be unpacked, and
    UnsafePath for a member that would leave ``dest``.
    """
    src, dest = Path(src), Path(dest)
    label = label or src.name
    try:
        archive = zipfile.ZipFile(src)
    except (zipfile.BadZipFile, OSError, ValueError, EOFError,
            struct.error, OverflowError):
        archive = None
    if archive is not None:
        with archive:
            members = archive.infolist()
            check_names(i.filename for i in members)
            # zipfile writes no more of a member than its size says.
            require_room(dest, sum(i.file_size for i in members), label)
            try:
                if _lists_everything(src, len(members)):
                    archive.extractall(dest)
                    return None
            # OSError too: with the list's offset counted too far, zipfile
            # seeks before the start of the file for every member (EINVAL).
            # A disk that is full or read-only fails the reader below the
            # same way, and that one lets it through.
            except (zipfile.BadZipFile, EOFError, zlib.error,
                    NotImplementedError, RuntimeError, struct.error,
                    OverflowError, OSError):
                pass
        _clear(dest)
    with open(src, "rb") as stream:
        size = stream.seek(0, 2)
        if size == 0:
            raise ZipProblem("truncated", f"{label} is empty: its download "
                                          "did not finish. Download it again.")
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            entries, how = _read_entries(data, label)
            check_names(e.name for e in entries)
            for number, entry in enumerate(entries, 1):
                _write_entry(data, entry, dest, label, number)
    return f"{label} {how}; all {len(entries)} files in it were read and " \
        "checked."


def _lists_everything(src, count):
    """Whether zipfile found as many members as the end record counts.

    An end record whose list size and offset are zero reads, in zipfile,
    as an empty archive rather than an error: the world then "has no
    level.dat". A wrong size can likewise hide the first members.
    """
    try:
        with open(src, "rb") as stream:
            end = zipfile._EndRecData(stream)  # noqa: SLF001
    except (OSError, zipfile.BadZipFile, struct.error):
        return False
    if not end:
        return False
    total = end[zipfile._ECD_ENTRIES_TOTAL]  # noqa: SLF001
    return count % 65536 == total % 65536


# --------------------------------------------------------------- reading

def _name(raw, flags):
    return raw.decode("utf-8" if flags & 0x800 else "cp437",
                      errors="replace")


def _zip64(extra, wanted):
    """Values of the zip64 extra field for the fields set to 0xFFFFFFFF."""
    pos = 0
    while pos + 4 <= len(extra):
        tag, length = struct.unpack_from("<2H", extra, pos)
        if tag == 1:
            body = extra[pos + 4:pos + 4 + length]
            values = []
            for offset in range(0, min(len(body), 8 * wanted), 8):
                if offset + 8 <= len(body):
                    values.append(struct.unpack_from("<Q", body, offset)[0])
            return values
        pos += 4 + length
    return []


def _central_entry(data, pos, limit):
    """(fields, length) of the directory entry at ``pos``, or None."""
    if pos < 0 or pos + _CENTRAL_HEADER.size > limit or \
            data[pos:pos + 4] != CENTRAL:
        return None
    (_, _, _, flags, method, _, _, crc, csize, usize, nlen, xlen, clen,
     _, _, _, rel) = _CENTRAL_HEADER.unpack_from(data, pos)
    length = _CENTRAL_HEADER.size + nlen + xlen + clen
    if pos + length > limit:
        return None
    body = pos + _CENTRAL_HEADER.size
    raw = bytes(data[body:body + nlen])
    extra = bytes(data[body + nlen:body + nlen + xlen])
    wide = [usize == 0xFFFFFFFF, csize == 0xFFFFFFFF, rel == 0xFFFFFFFF]
    if any(wide):
        values = iter(_zip64(extra, sum(wide)))
        usize = next(values, usize) if wide[0] else usize
        csize = next(values, csize) if wide[1] else csize
        rel = next(values, rel) if wide[2] else rel
    return (_name(raw, flags), flags, method, crc, csize, rel), length


def _directory_run(data, start, limit):
    """Consecutive directory entries from ``start``, as a list."""
    found, pos = [], start
    while True:
        item = _central_entry(data, pos, limit)
        if item is None:
            return found
        found.append(item[0])
        pos += item[1]


def _end_records(data):
    """(directory start candidates, entry count, where the list must end)
    for each end record in the archive, the last one first."""
    pos = len(data)
    for _ in range(64):
        end = data.rfind(END, 0, pos)
        if end < 0:
            return
        pos = end
        if end + _END_RECORD.size > len(data):
            continue
        (_, _, _, _, total, cd_size, cd_offset,
         _) = _END_RECORD.unpack_from(data, end)
        record = end
        locator = end - _LOCATOR.size
        if locator >= 0 and data[locator:locator + 4] == LOCATOR64:
            rel = _LOCATOR.unpack_from(data, locator)[2]
            for at in (rel, data.rfind(END64, 0, locator)):
                if 0 <= at and at + _END64_RECORD.size <= locator and \
                        data[at:at + 4] == END64:
                    fields = _END64_RECORD.unpack_from(data, at)
                    total, cd_size, cd_offset = fields[7], fields[8], \
                        fields[9]
                    record = at
                    break
        starts = [record - cd_size, cd_offset]
        yield starts, total, record


def _from_directory(data):
    """Entries listed by the archive's own file list, or None."""
    for starts, total, record in _end_records(data):
        runs = []
        for start in dict.fromkeys(s for s in starts if 0 <= s < record):
            run = _directory_run(data, start, record)
            if run:
                runs.append((start, run))
        if not any(len(run) % 65536 == total % 65536 for _, run in runs):
            # The end record's size or offset is wrong: the list is the run
            # of directory entries that ends closest before the end record.
            hit = data.rfind(CENTRAL, 0, record)
            first = None
            while hit >= 0:
                item = _central_entry(data, hit, record)
                if item is not None and (first is None or
                                         hit + item[1] == first):
                    first = hit
                elif first is not None and hit < first - 0x10000:
                    break
                hit = data.rfind(CENTRAL, 0, hit)
            if first is not None:
                runs.append((first, _directory_run(data, first, record)))
        if not runs:
            continue
        start, run = max(runs, key=lambda r: (
            len(r[1]) % 65536 == total % 65536, len(r[1])))
        entries = _locate(data, run)
        if entries is not None:
            return entries
    return None


def _locate(data, run):
    """Resolve each listed entry to where its data starts, or None."""
    first_local = data.find(LOCAL)
    lowest = min(rel for *_, rel in run)
    for shift in dict.fromkeys((0, first_local - lowest)):
        entries = []
        for name, flags, method, crc, csize, rel in run:
            at = rel + shift
            if at < 0 or at + _LOCAL_HEADER.size > len(data) or \
                    data[at:at + 4] != LOCAL:
                break
            nlen, xlen = _LOCAL_HEADER.unpack_from(data, at)[9:]
            start = at + _LOCAL_HEADER.size + nlen + xlen
            if start + csize > len(data):
                break
            entries.append(_Entry(name, flags, method, crc, csize, start))
        else:
            return entries
    return None


def _streamed_end(data, start, method):
    """End of a member whose size only follows its data, or None."""
    if method == 8:
        # A Deflate stream marks its own end.
        inflate = zlib.decompressobj(-15)
        pos = start
        try:
            while pos < len(data) and not inflate.eof:
                chunk = data[pos:pos + _CHUNK]
                pos += len(chunk)
                inflate.decompress(chunk)
        except zlib.error:
            return None
        return pos - len(inflate.unused_data) if inflate.eof else None
    hit = data.find(DESCRIPTOR, start)
    while hit >= 0:
        if hit + 12 <= len(data) and \
                struct.unpack_from("<L", data, hit + 8)[0] == hit - start:
            return hit
        hit = data.find(DESCRIPTOR, hit + 1)
    return None


def _cut_short(label, number, name):
    where = f"partway through “{name}”, file {number} in it" if name \
        else f"after file {number - 1} in it, before the list of its files " \
             "that a complete archive ends with"
    return ZipProblem(
        "truncated",
        f"{label} is cut short: it ends {where}. Its download stopped "
        "before the end, or the file was damaged on the way. Download it "
        "again.")


def _from_headers(data, label):
    """Entries found by walking the files' own headers from the start."""
    size = len(data)
    pos = data.find(LOCAL)
    entries = []
    while pos >= 0:
        number = len(entries) + 1
        if pos >= size:
            if not entries:
                break
            raise _cut_short(label, number, None)
        signature = data[pos:pos + 4]
        if signature in (CENTRAL, END, END64):
            return entries
        if signature != LOCAL or pos + _LOCAL_HEADER.size > size:
            if size - pos < _LOCAL_HEADER.size and \
                    LOCAL.startswith(bytes(signature[:size - pos])):
                raise _cut_short(label, number, None)
            break
        (_, _, flags, method, _, _, crc, csize, usize, nlen,
         xlen) = _LOCAL_HEADER.unpack_from(data, pos)
        body = pos + _LOCAL_HEADER.size
        if body + nlen + xlen > size:
            raise _cut_short(label, number, None)
        name = _name(bytes(data[body:body + nlen]), flags)
        extra = bytes(data[body + nlen:body + nlen + xlen])
        start = body + nlen + xlen
        wide = csize == 0xFFFFFFFF or usize == 0xFFFFFFFF
        if wide:
            values = _zip64(extra, 2)
            if len(values) == 2:
                csize = values[1]
        if flags & 8:
            end = _streamed_end(data, start, method)
            if end is None:
                if data.find(LOCAL, start) < 0 and \
                        data.find(CENTRAL, start) < 0:
                    raise _cut_short(label, number, name)
                raise ZipProblem("damaged", (
                    f"{label} is damaged: where “{name}” ends inside it "
                    "cannot be found. Download it again."))
            csize = end - start
            descriptor = end + (4 if data[end:end + 4] == DESCRIPTOR else 0)
            if descriptor + 12 > size:
                raise _cut_short(label, number + 1, None)
            crc = struct.unpack_from("<L", data, descriptor)[0]
            after = descriptor + (20 if wide else 12)
            if data[after:after + 4] not in (LOCAL, CENTRAL, END, END64) and \
                    data[descriptor + 20:descriptor + 24] in (
                        LOCAL, CENTRAL, END, END64):
                after = descriptor + 20
        else:
            if start + csize > size:
                raise _cut_short(label, number, name)
            after = start + csize
        entries.append(_Entry(name, flags, method, crc, csize, start))
        pos = after
    raise ZipProblem("damaged", (
        f"{label} is damaged: past its first {len(entries)} files it holds "
        "no readable zip data. Download it again."))


def _read_entries(data, label):
    """(entries, how they were found) for an archive zipfile refused."""
    entries = _from_directory(data)
    if entries is not None:
        return entries, "has its file list away from where the zip format " \
                        "puts it"
    if data.find(LOCAL) < 0:
        raise ZipProblem("damaged", (
            f"{label} is damaged: it starts like a zip archive but holds no "
            "file. Download it again."))
    return _from_headers(data, label), "has no readable list of its files"


def _short(name, room=80):
    """``name`` cut in its middle when it is too long to be read."""
    if len(name) <= room:
        return name
    half = (room - 1) // 2
    return f"{name[:half]}…{name[-half:]}"


def unwritable(exc, name, label, number):
    """The ZipProblem for a member whose own name cannot be written here, or
    None when ``exc`` is the disk's (full, read-only): those go on as they
    are. Such names raised OSError with the whole path in it."""
    where = f"“{_short(name)}” (file {number} in it)"
    if exc.errno == errno.ENAMETOOLONG:
        why = f"{where} has a name too long for this drive"
    elif exc.errno in (errno.EEXIST, errno.ENOTDIR, errno.EISDIR):
        # A file and a folder of the same name: "textures", then
        # "textures/a.png", or the other way round.
        why = f"{where} and another of its files take the same place"
    elif exc.errno in (errno.EILSEQ, errno.EINVAL):
        why = f"{where} has a name this drive cannot store"
    else:
        return None
    return ZipProblem("damaged", f"{label} cannot be unpacked: {why}. Get it "
                                 "again from where it is published.")


def _write_entry(data, entry, dest, label, number):
    try:
        _write_entry_to(data, entry, dest, label, number)
    except OSError as exc:
        problem = unwritable(exc, entry.name, label, number)
        if problem is None:
            raise
        raise problem from None


def _write_entry_to(data, entry, dest, label, number):
    name = entry.name.replace("\\", "/")
    target = dest.joinpath(*[p for p in PurePosixPath(name).parts
                             if p not in ("", ".")])
    if name.endswith("/"):
        target.mkdir(parents=True, exist_ok=True)
        return
    if entry.flags & 1 or entry.method == 99:
        raise ZipProblem("encrypted", (
            f"{label} is locked with a password. Minecraft content never "
            "is: get it again from where it is published."))
    try:
        decompressor = zipfile._get_decompressor(entry.method)  # noqa: SLF001
    except (NotImplementedError, RuntimeError):
        method = _METHODS.get(entry.method, f"method {entry.method}")
        raise ZipProblem("unsupported", (
            f"{label} uses {method} compression, which cannot be unpacked "
            "here. Install 7-Zip (the 7zip or p7zip package) and import it "
            "again.")) from None
    target.parent.mkdir(parents=True, exist_ok=True)
    crc = 0
    try:
        with open(target, "wb") as out:
            pos, end = entry.start, entry.start + entry.csize
            while pos < end:
                chunk = data[pos:min(end, pos + _CHUNK)]
                pos += len(chunk)
                if decompressor is not None:
                    chunk = decompressor.decompress(chunk)
                crc = zlib.crc32(chunk, crc)
                out.write(chunk)
            if decompressor is not None and hasattr(decompressor, "flush"):
                tail = decompressor.flush()
                crc = zlib.crc32(tail, crc)
                out.write(tail)
    except (zlib.error, LZMAError, EOFError, OSError, ValueError) as exc:
        if isinstance(exc, OSError) and exc.errno is not None:
            raise  # the disk, not the archive: full, or read-only
        raise ZipProblem("damaged", (
            f"{label} is damaged: “{entry.name}” (file {number} in it) "
            "cannot be unpacked. Download it again.")) from None
    if crc != entry.crc:
        raise ZipProblem("damaged", (
            f"{label} is damaged: “{entry.name}” (file {number} in it) does "
            "not match its checksum. Download it again."))
