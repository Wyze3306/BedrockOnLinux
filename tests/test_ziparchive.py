"""Zip archives Python's zipfile refuses although nothing is missing.

The shapes below are what pack tools and phone apps write: an end record
whose size, offset or disk fields are wrong, a record between the file list
and the end record, a file list that is gone. The game and 7-Zip open them;
the launcher called them "cut short". A file that really stops early must
still be refused, and say where it stops.
"""
# SPDX-License-Identifier: MIT

import errno
import io
import json
import re
import shutil
import struct
import zipfile

import pytest

from bol import content, ziparchive
from bol.log import BolError

WORLD = "LE FISH ON CRACK MAY RETURN (24).mcworld"
PACK = "Minko`s Custom Red Diamonds And Stuff Pack V3.8.6.mcpack"

_END = struct.Struct("<4s4H2LH")


def _world_bytes(compression=zipfile.ZIP_DEFLATED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as package:
        package.writestr("level.dat", b"\x0a\x00\x00\x00" + bytes(300))
        package.writestr("levelname.txt", "Le Fish ☃")
        package.writestr("db/CURRENT", "MANIFEST-000001\n")
        package.writestr("db/000005.ldb", bytes(range(256)) * 400)
    return buffer.getvalue()


def _pack_bytes():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("manifest.json", json.dumps({
            "format_version": 2,
            "header": {"name": "Minko`s Red Diamonds", "description": "x",
                       "uuid": "11111111-2222-3333-4444-555555555555",
                       "version": [3, 8, 6], "min_engine_version": [1, 21, 0]},
            "modules": [{"type": "resources",
                         "uuid": "66666666-7777-8888-9999-000000000000",
                         "version": [3, 8, 6]}],
        }))
        package.writestr("textures/items/diamond.png", b"\x89PNG" + bytes(64))
        package.writestr("textures/items/diamond_sword.png",
                         b"\x89PNG" + bytes(96))
    return buffer.getvalue()


def _streamed_bytes():
    """A zip written to a pipe: sizes follow each member's data."""
    class Pipe(io.RawIOBase):
        def __init__(self):
            self.data = bytearray()

        def writable(self):
            return True

        def write(self, chunk):
            self.data += chunk
            return len(chunk)

    pipe = Pipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in (("level.dat", bytes(300)),
                           ("levelname.txt", b"Streamed"),
                           ("db/CURRENT", b"MANIFEST-000001\n")):
            with package.open(name, "w") as member:
                member.write(data)
    return bytes(pipe.data)


def _end_at(data):
    return data.rindex(b"PK\x05\x06")


def _edit_end(data, **fields):
    """Rewrite fields of the end record: disk, disk_cd, size, offset."""
    at = _end_at(data)
    (sig, disk, disk_cd, here, total, size, offset,
     comment) = _END.unpack_from(data, at)
    values = dict(disk=disk, disk_cd=disk_cd, size=size, offset=offset)
    values.update(fields)
    record = _END.pack(sig, values["disk"], values["disk_cd"], here, total,
                       values["size"], values["offset"], comment)
    return data[:at] + record + data[at + _END.size:]


def _python_misreads(path, members=4):
    """zipfile refuses the archive, or lists fewer members than it holds
    (a list size and offset of zero read as an empty archive)."""
    try:
        with zipfile.ZipFile(path) as archive:
            archive.testzip()
            return len(archive.infolist()) != members
    except (zipfile.BadZipFile, OSError):
        return True


def _odd_shapes():
    world = _world_bytes()
    at = _end_at(world)
    directory = world.index(b"PK\x01\x02")
    return {
        # A record between the file list and the end record (a signature
        # block, a tool's own data): the list is no longer straight before
        # the end record, where zipfile looks for it.
        "record before the end": world[:at] + b"PK\x05\x05\x08\x00"
        + b"SIGNED!!" + world[at:],
        # The size of the file list is counted wrong.
        "wrong list size": _edit_end(world, size=at - directory + 40),
        # Its offset is counted too far: zipfile then looks for every
        # member before the start of the file, and the seek fails with
        # an OSError rather than BadZipFile.
        "list offset too far": _edit_end(world, offset=directory + 7),
        # Size and offset both left at zero by the writer.
        "no list position": _edit_end(world, size=0, offset=0),
        # The end record is gone: the download lost its last 22 bytes,
        # which hold nothing but where the file list is.
        "no end record": world[:at],
    }


# -------------------------------------------------------- the reader itself

@pytest.mark.parametrize("shape", sorted(_odd_shapes()))
def test_an_archive_zipfile_refuses_is_read_whole(tmp_path, shape):
    archive = tmp_path / WORLD
    archive.write_bytes(_odd_shapes()[shape])
    assert _python_misreads(archive)
    dest = tmp_path / "out"
    dest.mkdir()

    note = ziparchive.unpack(archive, dest)

    assert note and "all 4 files in it were read and checked" in note
    assert (dest / "levelname.txt").read_text() == "Le Fish ☃"
    assert (dest / "db" / "000005.ldb").read_bytes() == \
        bytes(range(256)) * 400


def test_a_streamed_archive_without_its_file_list_is_read(tmp_path):
    """Sizes after each member's data, and the list itself cut off: every
    file is still there, as the list only ever follows the last one."""
    streamed = _streamed_bytes()
    archive = tmp_path / "s.mcworld"
    archive.write_bytes(streamed[:streamed.index(b"PK\x01\x02") + 30])
    dest = tmp_path / "out"
    dest.mkdir()

    assert ziparchive.unpack(archive, dest)
    assert (dest / "levelname.txt").read_bytes() == b"Streamed"
    assert (dest / "db" / "CURRENT").read_bytes() == b"MANIFEST-000001\n"


def test_stored_and_zip64_members_are_read(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as package:
        package.writestr("level.dat", bytes(50))
        with package.open("db/CURRENT", "w", force_zip64=True) as member:
            member.write(b"MANIFEST-000002\n")
    data = buffer.getvalue()
    # Cut inside the file list, so the members are found by their headers,
    # where the zip64 sizes are.
    archive = tmp_path / "w.mcworld"
    archive.write_bytes(data[:data.index(b"PK\x01\x02") + 10])
    dest = tmp_path / "out"
    dest.mkdir()

    assert ziparchive.unpack(archive, dest)
    assert (dest / "level.dat").read_bytes() == bytes(50)
    assert (dest / "db" / "CURRENT").read_bytes() == b"MANIFEST-000002\n"


@pytest.mark.parametrize("keep", [0.3, 0.6, 0.85])
def test_a_file_that_stops_early_is_refused_with_where(tmp_path, keep):
    world = _world_bytes(zipfile.ZIP_STORED)
    archive = tmp_path / WORLD
    archive.write_bytes(world[:int(len(world) * keep)])
    dest = tmp_path / "out"
    dest.mkdir()

    with pytest.raises(ziparchive.ZipProblem) as caught:
        ziparchive.unpack(archive, dest)

    assert caught.value.kind == "truncated"
    assert f"{WORLD} is cut short: it ends partway through “db/000005.ldb”" \
        in str(caught.value)


def test_a_file_cut_between_two_members_is_refused(tmp_path):
    world = _world_bytes()
    second = world.index(b"PK\x03\x04", 1)
    archive = tmp_path / "w.mcworld"
    archive.write_bytes(world[:second])
    dest = tmp_path / "out"
    dest.mkdir()

    with pytest.raises(ziparchive.ZipProblem, match="cut short: it ends "
                       "after file 1 in it, before the list of its files"):
        ziparchive.unpack(archive, dest)


def test_a_damaged_member_is_named_not_called_cut_short(tmp_path):
    world = bytearray(_world_bytes(zipfile.ZIP_STORED))
    at = world.index(b"MANIFEST-000001")
    world[at] ^= 0xFF
    archive = tmp_path / "w.mcworld"
    archive.write_bytes(bytes(world))
    dest = tmp_path / "out"
    dest.mkdir()

    with pytest.raises(ziparchive.ZipProblem) as caught:
        ziparchive.unpack(archive, dest)

    assert caught.value.kind == "damaged"
    assert "“db/CURRENT” (file 3 in it) does not match its checksum" in \
        str(caught.value)


def test_a_locked_archive_says_so(tmp_path):
    world = bytearray(_edit_end(_world_bytes(), size=0, offset=0))
    for at in range(len(world) - 4):
        if world[at:at + 4] in (b"PK\x03\x04", b"PK\x01\x02"):
            flags = 6 if world[at + 2] == 3 else 8
            world[at + flags] |= 1
    archive = tmp_path / "w.mcworld"
    archive.write_bytes(bytes(world))
    dest = tmp_path / "out"
    dest.mkdir()

    with pytest.raises(ziparchive.ZipProblem, match="password"):
        ziparchive.unpack(archive, dest)


def test_an_entry_leaving_the_folder_is_refused_on_both_paths(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("../evil.txt", "x")
    good = tmp_path / "good.zip"
    good.write_bytes(buffer.getvalue())
    odd = tmp_path / "odd.zip"
    odd.write_bytes(_edit_end(buffer.getvalue(), size=0, offset=0))
    dest = tmp_path / "out"
    dest.mkdir()

    for archive in (good, odd):
        with pytest.raises(ValueError, match="unsafe path"):
            ziparchive.unpack(archive, dest)
    assert not (tmp_path / "evil.txt").exists()


def test_a_full_disk_is_not_called_a_damaged_archive(tmp_path, monkeypatch):
    """zipfile's OSError sends the archive to the reader below, which lets
    the disk's own error through."""
    import builtins
    import errno
    archive = tmp_path / WORLD
    archive.write_bytes(_world_bytes())
    dest = tmp_path / "out"
    dest.mkdir()
    real_open = builtins.open

    def full_disk(file, mode="r", *args, **kwargs):
        if "w" in mode and str(file).startswith(str(dest)):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", full_disk)
    with pytest.raises(OSError) as raised:
        ziparchive.unpack(archive, dest)
    assert raised.value.errno == errno.ENOSPC


def _named(*names):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("manifest.json", "{}")
        for name in names:
            package.writestr(name, b"x")
    return buffer.getvalue()


@pytest.mark.parametrize("names, why", [
    (["textures/" + "n" * 300 + ".png"], "has a name too long for this drive"),
    (["/".join(["d"] * 2100) + "/f"], "has a name too long for this drive"),
    (["textures", "textures/a.png"], "“textures/a.png” (file 3 in it) and "
                                     "another of its files take the same "
                                     "place"),
    (["textures/a.png/", "textures/a.png"], "“textures/a.png” (file 3 in "
                                            "it) and another of its files "
                                            "take the same place"),
], ids=["long-name", "deep-path", "file-then-folder", "folder-then-file"])
def test_a_name_that_cannot_be_written_is_said_in_a_sentence(
        tmp_path, names, why):
    """The import ended on OSError ("[Errno 36] File name too long",
    "[Errno 17] File exists") with the whole path in it."""
    archive = tmp_path / "odd.mcpack"
    archive.write_bytes(_named(*names))
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(ziparchive.ZipProblem) as raised:
        ziparchive.unpack(archive, dest)
    message = str(raised.value)
    assert message.startswith("odd.mcpack cannot be unpacked: ")
    assert why in message
    assert message.endswith("Get it again from where it is published.")
    assert len(message) < 300


def test_an_import_with_such_a_name_stops_in_a_sentence(tmp_path):
    archive = tmp_path / "odd.mcpack"
    archive.write_bytes(_named("textures", "textures/a.png"))
    prefix = tmp_path / "prefix"
    with pytest.raises(BolError, match="odd.mcpack cannot be unpacked: "
                                       "“textures/a.png” .* take the same "
                                       "place"):
        content.import_content(archive, prefix=prefix)
    left = [p.name for p in content._mojang_dir(prefix).iterdir()]
    assert left == []


def _bomb(megabytes=64):
    """A pack that says it holds ``megabytes`` of zeros, in a few KB."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=9) as package:
        package.writestr("manifest.json", "{}")
        with package.open("textures/zeros.bin", "w") as member:
            for _ in range(megabytes):
                member.write(bytes(1 << 20))
    return buffer.getvalue()


def test_an_archive_bigger_than_the_free_room_is_refused_first(
        tmp_path, monkeypatch):
    """A "zip bomb" filled the drive to its last byte before the import
    stopped on "[Errno 28] No space left on device"."""
    archive = tmp_path / "bomb.mcpack"
    archive.write_bytes(_bomb())
    dest = tmp_path / "out"
    dest.mkdir()
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(ziparchive.shutil, "disk_usage",
                        lambda _path: usage._replace(free=80 << 20))
    with pytest.raises(ziparchive.ZipProblem) as raised:
        ziparchive.unpack(archive, dest)
    assert raised.value.kind == "no-room"
    assert str(raised.value) == (
        "bomb.mcpack takes 64 MB once unpacked, and the drive it goes to "
        "has 80 MB free. Free some space, then import it again.")
    assert list(dest.iterdir()) == []


def test_a_drive_that_fills_up_on_the_way_stops_the_import_in_a_sentence(
        tmp_path, monkeypatch):
    archive = tmp_path / "pack.mcpack"
    archive.write_bytes(_pack_bytes())
    prefix = tmp_path / "prefix"
    real_move = shutil.move

    def full(source, target, *args, **kwargs):
        if "resource_packs" in str(target):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_move(source, target, *args, **kwargs)

    monkeypatch.setattr(content.shutil, "move", full)
    with pytest.raises(BolError) as raised:
        content.import_content(archive, prefix=prefix)
    assert str(raised.value) == (
        "pack.mcpack was not imported: the drive holding Minecraft's data "
        "is full. Free some space, then import it again.")
    # Nothing unpacked is left, and no pack half in place.
    left = sorted(str(p.relative_to(content._mojang_dir(prefix)))
                  for p in content._mojang_dir(prefix).rglob("*"))
    assert left == ["resource_packs"]


# ------------------------------------------------------- through the import

def test_the_reported_world_and_pack_import_without_is_zipfile(
        tmp_path, monkeypatch):
    """Python 3.14 made is_zipfile refuse an end record whose disk fields
    disagree: what the screenshots show. The import no longer asks it."""
    prefix = tmp_path / "prefix"
    world = tmp_path / WORLD
    world.write_bytes(_edit_end(_world_bytes(), disk=0, disk_cd=1))
    pack = tmp_path / PACK
    pack.write_bytes(_pack_bytes())
    monkeypatch.setattr(zipfile, "is_zipfile", lambda _path: False)

    assert content.import_content(world, prefix=prefix) == \
        ["world: LE FISH ON CRACK MAY RETURN (24)"]
    assert content.import_content(pack, prefix=prefix) == \
        ["resource pack: Minko_s Red Diamonds"]


@pytest.mark.parametrize("shape", sorted(_odd_shapes()))
def test_an_odd_world_imports(tmp_path, shape):
    prefix = tmp_path / "prefix"
    world = tmp_path / WORLD
    world.write_bytes(_odd_shapes()[shape])

    assert content.import_content(world, prefix=prefix) == \
        ["world: LE FISH ON CRACK MAY RETURN (24)"]


def test_an_entry_leaving_the_folder_stops_the_import_with_a_sentence(
        tmp_path):
    """The import command printed UnsafePath's traceback."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr("manifest.json", "{}")
        package.writestr("../../evil.txt", "x")
    prefix = tmp_path / "prefix"
    for archive, data in (("evil.mcpack", buffer.getvalue()),
                          ("odd.mcpack", _edit_end(buffer.getvalue(),
                                                   size=0, offset=0))):
        (tmp_path / archive).write_bytes(data)
        with pytest.raises(BolError, match=re.escape(
                f"{archive} was not imported: “../../evil.txt” in it points "
                "outside its folder")):
            content.import_content(tmp_path / archive, prefix=prefix)
    assert not (tmp_path / "evil.txt").exists()


def test_an_odd_pack_inside_an_addon_imports(tmp_path):
    prefix = tmp_path / "prefix"
    addon = tmp_path / "Minko.mcaddon"
    with zipfile.ZipFile(addon, "w") as package:
        package.writestr(PACK, _edit_end(_pack_bytes(), size=0, offset=0))

    assert content.import_content(addon, prefix=prefix) == \
        ["resource pack: Minko_s Red Diamonds"]


def test_a_truncated_world_is_still_refused_with_the_reason(tmp_path):
    prefix = tmp_path / "prefix"
    whole = _world_bytes(zipfile.ZIP_STORED)
    cut = tmp_path / WORLD
    cut.write_bytes(whole[:len(whole) // 2])

    with pytest.raises(BolError, match="cut short: it ends partway through "
                       "“db/000005.ldb”, file 4 in it"):
        content.import_content(cut, prefix=prefix)
