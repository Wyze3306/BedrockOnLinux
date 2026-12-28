"""Validate and activate the universal EXT+NV DGC vkd3d build."""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import json
import os
import shutil
import stat
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .config import (
    WINEGDK_ARM64_SOURCE_MANIFEST_SHA256,
    WINEGDK_SOURCE_COMMIT,
    WINEGDK_SOURCE_MANIFEST_SHA256,
)
from .engine_lock import managed_engine_lock
from .log import BolError
from .util import sha256_file

EXT_DGC = "ext-dgc"
NV_DGC = "nv-dgc"
VARIANTS = (EXT_DGC, NV_DGC)
ARCHES = ("x86_64-windows", "i386-windows")
DLL_NAMES = ("d3d12.dll", "d3d12core.dll")

DXVK_COMPONENT_VERSION = "3.0.1"
VKD3D_COMPAT_COMPONENT_VERSION = "3.0.1-bol-dgc"
VKD3D_EXT_DGC_COMPONENT_VERSION = VKD3D_COMPAT_COMPONENT_VERSION
VKD3D_NV_DGC_COMPONENT_VERSION = VKD3D_COMPAT_COMPONENT_VERSION
REQUIRED_COMPONENTS = {
    "dxvk": DXVK_COMPONENT_VERSION,
    "vkd3d_ext_dgc": VKD3D_EXT_DGC_COMPONENT_VERSION,
    "vkd3d_nv_dgc": VKD3D_NV_DGC_COMPONENT_VERSION,
}

# native5 through native13 kept the reviewed r11/r12 universal graphics
# payload; native14 rebuilds it with the occluded frame-latency fix, which
# changes d3d12core.dll on both architectures and leaves d3d12.dll untouched.
# Hashing whatever an archive declares would only prove internal consistency,
# so pin the known DLL bytes as an independent trust anchor. Future engine
# revisions must update the revision pin deliberately.
# native15 and native16 differ from native14 only in Wine's ntdll (the
# mapped-fd main-image loader, then path support for it), native17 differs
# from native16 only in Wine's Wayland driver, native18 from native17 only in
# xgameruntime's XSystem interface revisions, native19 from native18 only in
# windows.storage's file save picker, native20 from native19 only in the
# Wayland driver's seat version, native21 from native20 only in
# xgameruntime's Gaming Services version check, and native22 from native21
# only in kernelbase's GetProcessMemoryInfo, so the vkd3d payload — and
# therefore every variant hash below — was unchanged; only the revision this
# launcher accepts moved. native23 rebuilds the payload with the
# frame-limiter busy-wait fix (#202): d3d12core.dll changes on both
# architectures again and d3d12.dll stays byte for byte the same. native24
# strips Wine's own modules and leaves the payload, already built stripped,
# as it was. native25 only adds jscript's Intl object, native26 a jscript
# call fix, native27 an ieframe fix, native28 an XUser fix, native29
# fixes in xgameruntime, ntdll, winex11 and winevulkan, native30 a
# windows.storage save picker, native31 an xgameruntime config fix,
# native32 an ntdll export for FEX-Emu, native33 fixes in xgameruntime,
# ntdll and wininet, native34 an xgameruntime class and COM fix, and native35
# fixes in ntdll, winex11, winewayland, windows.storage and wined3d; native35
# also rebuilds the payload with the head start for late frames (#494):
# d3d12core.dll changes on both architectures.
REQUIRED_VARIANT_HASHES_BUILD_REV = "wow64-archs-native35"
REQUIRED_ENGINE_GLIBC_MAX = "2.31"
REQUIRED_VKD3D_BASE_COMMIT = "3b10bd7a7ec6a7347e616cf8bea59333afec2255"
REQUIRED_VKD3D_REVERT = "76c11d2e2b90b0a46dc894508e67e2aaacc2c04d"
REQUIRED_GDK_PROTON_BASE_REPOSITORY = "Weather-OS/GDK-Proton"
REQUIRED_GDK_PROTON_BASE_RELEASE = "release10-32"
REQUIRED_GDK_PROTON_BASE_ARCHIVE = "GDK-Proton10-32.tar.gz"
REQUIRED_GDK_PROTON_BASE_ARCHIVE_SHA256 = (
    "1e80f4e714f877f42101d5775bd38ca0a15a38d304e24af1f15c6deec4ebac2d"
)
REQUIRED_WINEGDK_SOURCE_MANIFEST_PATH = (
    "files/share/bedrock-on-linux/licenses-and-provenance/winegdk/"
    "native5/SOURCE-SHA256SUMS"
)
XGAMERUNTIME_THREADING_PATH = (
    "files/lib/wine/x86_64-windows/xgameruntime.dll.threading"
)
XGAMERUNTIME_THREADING_SHA256 = (
    "4c3e3faf5bcd86779e4a69677902dd8b36a16e1136a5901e616c36d8a02b68f6"
)
REQUIRED_PINNED_CRITICAL_HASHES = {
    XGAMERUNTIME_THREADING_PATH: XGAMERUNTIME_THREADING_SHA256,
}
REQUIRED_CRITICAL_FILE_PATHS = (
    "proton",
    "files/bin/wine",
    "files/bin/wine-preloader",
    "files/bin/wine64",
    "files/bin/wine64-preloader",
    "files/bin/wineserver",
    "files/bin-wow64/wine",
    "files/bin-wow64/wine-preloader",
    "files/bin-wow64/wineserver",
    "files/bin-wow64/msidb",
    "files/share/wine/wine.inf",
    "files/lib/x86_64-linux-gnu/libunwind.so.8",
    "files/lib/wine/x86_64-windows/ntdll.dll",
    "files/lib/wine/x86_64-windows/combase.dll",
    "files/lib/wine/x86_64-windows/user32.dll",
    "files/lib/wine/x86_64-windows/xgameruntime.dll",
    "files/lib/wine/x86_64-windows/windows.storage.dll",
    "files/lib/wine/x86_64-windows/windows.storage.applicationdata.dll",
    XGAMERUNTIME_THREADING_PATH,
    "files/lib/wine/i386-windows/ntdll.dll",
    "files/lib/wine/i386-windows/combase.dll",
    "files/lib/wine/i386-windows/xgameruntime.dll",
    "files/lib/wine/i386-windows/windows.storage.dll",
    "files/lib/wine/i386-windows/windows.storage.applicationdata.dll",
    "files/lib/wine/x86_64-unix/ntdll.so",
)
REQUIRED_EXECUTABLE_FILE_PATHS = (
    "proton",
    "files/bin/wine",
    "files/bin/wine-preloader",
    "files/bin/wine64",
    "files/bin/wine64-preloader",
    "files/bin/wineserver",
    "files/bin-wow64/wine",
    "files/bin-wow64/wine-preloader",
    "files/bin-wow64/wineserver",
    "files/bin-wow64/msidb",
)
REQUIRED_RUNTIME_LINK_TARGETS = {
    "files/bin/wine-preloader": "wine",
    "files/bin/wine64": "wine",
    "files/bin/wine64-preloader": "wine",
    "files/bin-wow64/wine-preloader": "wine",
    "files/bin-wow64/msidb": "wine",
    "files/lib/x86_64-linux-gnu/libunwind.so.8": "libunwind.so.8.0.1",
}
REQUIRED_VARIANT_HASHES = {
    EXT_DGC: {
        ("files/lib/wine/vkd3d-proton/x86_64-windows/"
         "d3d12.dll.bol-ext-dgc"):
            "d6f4e30131e5f05f9167f93c2277652b7d2299ef43a4f623990ee4fd8a34cc4c",
        ("files/lib/wine/vkd3d-proton/x86_64-windows/"
         "d3d12core.dll.bol-ext-dgc"):
            "1a02f2c197dd9c8953a08e7bc709ab235f7c76f8777021b8f1c2a431a9c92ba9",
        ("files/lib/wine/vkd3d-proton/i386-windows/"
         "d3d12.dll.bol-ext-dgc"):
            "aac73e3555cb3ca893b3ef11ab033e42a0ffa3139e3ac4ae8ded1667cd321190",
        ("files/lib/wine/vkd3d-proton/i386-windows/"
         "d3d12core.dll.bol-ext-dgc"):
            "b28dc1823eeba7e7d7a12e5da15b337d1669a56a774ea1f4cf7acd7a14537b04",
    },
    NV_DGC: {
        ("files/lib/wine/vkd3d-proton/x86_64-windows/"
         "d3d12.dll.bol-nv-dgc"):
            "d6f4e30131e5f05f9167f93c2277652b7d2299ef43a4f623990ee4fd8a34cc4c",
        ("files/lib/wine/vkd3d-proton/x86_64-windows/"
         "d3d12core.dll.bol-nv-dgc"):
            "1a02f2c197dd9c8953a08e7bc709ab235f7c76f8777021b8f1c2a431a9c92ba9",
        ("files/lib/wine/vkd3d-proton/i386-windows/"
         "d3d12.dll.bol-nv-dgc"):
            "aac73e3555cb3ca893b3ef11ab033e42a0ffa3139e3ac4ae8ded1667cd321190",
        ("files/lib/wine/vkd3d-proton/i386-windows/"
         "d3d12core.dll.bol-nv-dgc"):
            "b28dc1823eeba7e7d7a12e5da15b337d1669a56a774ea1f4cf7acd7a14537b04",
    },
}

# The experimental ARM64EC engine (bol.engine_arch, docs/ARM64EC.md) is an
# engine of its own: GE-Proton11-14-aarch64 as its base, our WineGDK built for
# arm64ec/aarch64/i386/x86_64, our vkd3d-proton built ARM64X for
# aarch64-windows beside the x86 payload, FEX-Emu's DLLs from the base, and
# Microsoft's x64 xgameruntime threading sidecar, which FEX runs. Its
# engine-manifest.json has the x86-64 schema plus "arch": "aarch64".
#
# Everything that names bytes starts empty and is filled with the revision
# once the build is published, never before: one revision, one set of bytes.
# An empty expectation makes validation refuse the engine (see
# _incomplete_expectations), so a revision pinned without them cannot be
# accepted by accident.
ARM64_ARCHES = ("aarch64-windows", "x86_64-windows", "i386-windows")
REQUIRED_VARIANT_HASHES_ARM64_BUILD_REV = "arm64ec-native5"
REQUIRED_ARM64_ENGINE_GLIBC_MAX = "2.41"
# The DXVK of the base (GE's aarch64 build) and our two vkd3d slot pairs.
REQUIRED_ARM64_COMPONENTS = {
    "dxvk": "GE-Proton11-14-aarch64",
    "vkd3d_ext_dgc": VKD3D_COMPAT_COMPONENT_VERSION,
    "vkd3d_nv_dgc": VKD3D_COMPAT_COMPONENT_VERSION,
}
# The ARM64X payload is built from the same reviewed source and revert as the
# x86 one (scripts/build-vkd3d-arm64x.sh).
REQUIRED_ARM64_VKD3D_BASE_COMMIT = REQUIRED_VKD3D_BASE_COMMIT
REQUIRED_ARM64_VKD3D_REVERT = REQUIRED_VKD3D_REVERT
REQUIRED_ARM64_PROTON_BASE_REPOSITORY = "GloriousEggroll/proton-ge-custom"
REQUIRED_ARM64_PROTON_BASE_RELEASE = "GE-Proton11-14"
REQUIRED_ARM64_PROTON_BASE_ARCHIVE = "GE-Proton11-14-aarch64.tar.gz"
REQUIRED_ARM64_PROTON_BASE_ARCHIVE_SHA256 = (
    "f6353f4417bd8c1148d7db18bc383d8e2c59c403e367425fd8b9daaaecc2fad8"
)
ARM64_FEX_DLL_PATHS = (
    "files/lib/wine/aarch64-windows/libarm64ecfex.dll",
    "files/lib/wine/aarch64-windows/libwow64fex.dll",
)
REQUIRED_ARM64_CRITICAL_FILE_PATHS = (
    "proton",
    "toolmanifest.vdf",
    "files/bin-arm64/wine",
    "files/bin-arm64/wineserver",
    "files/share/wine/wine.inf",
    "files/lib/wine/aarch64-windows/ntdll.dll",
    "files/lib/wine/aarch64-windows/combase.dll",
    "files/lib/wine/aarch64-windows/user32.dll",
    "files/lib/wine/aarch64-windows/xgameruntime.dll",
    "files/lib/wine/aarch64-windows/windows.storage.dll",
    "files/lib/wine/aarch64-windows/windows.storage.applicationdata.dll",
    "files/lib/wine/aarch64-unix/ntdll.so",
) + ARM64_FEX_DLL_PATHS + (
    XGAMERUNTIME_THREADING_PATH,
    "files/lib/wine/i386-windows/ntdll.dll",
)
REQUIRED_ARM64_EXECUTABLE_FILE_PATHS = (
    "proton",
    "files/bin-arm64/wine",
    "files/bin-arm64/wineserver",
)
REQUIRED_ARM64_RUNTIME_LINK_TARGETS: Dict[str, str] = {}
# aarch64-windows holds the ARM64X build
# (third_party/vkd3d-proton-arm64x/OUTPUT-SHA256SUMS), the other two slots the
# same x86 payload as the x86-64 engine.
ARM64X_VKD3D_HASHES = {
    "d3d12.dll":
        "b0869a4115ff4bce669338f366a9706a984be4ae5b1b0e08e14598470f720cd7",
    "d3d12core.dll":
        "df05dbd0c0b3a3af432276cf0aed242fdc30f79856238f20e6f644fd9d0377f3",
}
REQUIRED_VARIANT_HASHES_ARM64: Dict[str, Dict[str, str]] = {
    variant: {
        **{"files/lib/wine/vkd3d-proton/aarch64-windows/%s.bol-%s"
           % (dll, variant): digest
           for dll, digest in ARM64X_VKD3D_HASHES.items()},
        **REQUIRED_VARIANT_HASHES[variant],
    }
    for variant in (EXT_DGC, NV_DGC)
}


@dataclass(frozen=True)
class EngineExpectations:
    """What one architecture's managed engine must contain to be accepted."""

    arch: str
    vkd3d_arches: Tuple[str, ...]
    variant_hashes_build_rev: str
    variant_hashes: Mapping[str, Mapping[str, str]]
    components: Mapping[str, str]
    vkd3d_base_commit: str
    vkd3d_revert: str
    base_fields: Mapping[str, str]
    base_label: str
    glibc_max: str
    source_manifest: str
    critical_file_paths: Tuple[str, ...]
    executable_file_paths: Tuple[str, ...]
    runtime_link_targets: Mapping[str, str]
    pinned_critical_hashes: Mapping[str, str]


def engine_expectations(arch: str = "x86_64") -> EngineExpectations:
    """The expectations for ``arch`` ("x86_64" or "aarch64").

    Built from the module's names on each call, so a test or a packaging
    script that adjusts one of them is what validation then checks.
    """

    if arch == "aarch64":
        return EngineExpectations(
            arch="aarch64",
            vkd3d_arches=ARM64_ARCHES,
            variant_hashes_build_rev=REQUIRED_VARIANT_HASHES_ARM64_BUILD_REV,
            variant_hashes=REQUIRED_VARIANT_HASHES_ARM64,
            components=REQUIRED_ARM64_COMPONENTS,
            vkd3d_base_commit=REQUIRED_ARM64_VKD3D_BASE_COMMIT,
            vkd3d_revert=REQUIRED_ARM64_VKD3D_REVERT,
            base_fields={
                "repository": REQUIRED_ARM64_PROTON_BASE_REPOSITORY,
                "release": REQUIRED_ARM64_PROTON_BASE_RELEASE,
                "archive": REQUIRED_ARM64_PROTON_BASE_ARCHIVE,
                "archive_sha256": REQUIRED_ARM64_PROTON_BASE_ARCHIVE_SHA256,
                "threading_dll_sha256": XGAMERUNTIME_THREADING_SHA256,
            },
            base_label=REQUIRED_ARM64_PROTON_BASE_ARCHIVE,
            glibc_max=REQUIRED_ARM64_ENGINE_GLIBC_MAX,
            source_manifest=WINEGDK_ARM64_SOURCE_MANIFEST_SHA256,
            critical_file_paths=REQUIRED_ARM64_CRITICAL_FILE_PATHS,
            executable_file_paths=REQUIRED_ARM64_EXECUTABLE_FILE_PATHS,
            runtime_link_targets=REQUIRED_ARM64_RUNTIME_LINK_TARGETS,
            pinned_critical_hashes=REQUIRED_PINNED_CRITICAL_HASHES,
        )
    if arch != "x86_64":
        raise BolError("Unknown game engine architecture %r." % (arch,))
    return EngineExpectations(
        arch="x86_64",
        vkd3d_arches=ARCHES,
        variant_hashes_build_rev=REQUIRED_VARIANT_HASHES_BUILD_REV,
        variant_hashes=REQUIRED_VARIANT_HASHES,
        components=REQUIRED_COMPONENTS,
        vkd3d_base_commit=REQUIRED_VKD3D_BASE_COMMIT,
        vkd3d_revert=REQUIRED_VKD3D_REVERT,
        base_fields={
            "repository": REQUIRED_GDK_PROTON_BASE_REPOSITORY,
            "release": REQUIRED_GDK_PROTON_BASE_RELEASE,
            "archive": REQUIRED_GDK_PROTON_BASE_ARCHIVE,
            "archive_sha256": REQUIRED_GDK_PROTON_BASE_ARCHIVE_SHA256,
            "threading_dll_sha256": XGAMERUNTIME_THREADING_SHA256,
        },
        base_label="release10-32",
        glibc_max=REQUIRED_ENGINE_GLIBC_MAX,
        source_manifest=WINEGDK_SOURCE_MANIFEST_SHA256,
        critical_file_paths=REQUIRED_CRITICAL_FILE_PATHS,
        executable_file_paths=REQUIRED_EXECUTABLE_FILE_PATHS,
        runtime_link_targets=REQUIRED_RUNTIME_LINK_TARGETS,
        pinned_critical_hashes=REQUIRED_PINNED_CRITICAL_HASHES,
    )


def _incomplete_expectations(expect: EngineExpectations) -> Optional[str]:
    """The first reviewed value this launcher lacks for ``expect``, or None.

    The x86-64 set is always complete; the ARM64EC one is until its first
    build is pinned.
    """

    if not expect.variant_hashes_build_rev:
        return "the engine revision"
    for name, value in expect.components.items():
        if not value:
            return "component %s" % name
    if not expect.vkd3d_base_commit:
        return "the vkd3d-proton base commit"
    for name, value in expect.base_fields.items():
        if not value:
            return "base %s" % name
    for variant in VARIANTS:
        if not expect.variant_hashes.get(variant):
            return "the %s DLL hashes" % variant
    return None


@dataclass(frozen=True)
class ValidatedEngineManifest:
    """A schema-checked manifest whose file hashes have all been verified."""

    path: Path
    build_rev: str
    components: Mapping[str, str]
    critical_files: Mapping[str, str]
    variants: Mapping[str, Mapping[str, str]]


def _normalise_variant(value: str, source: str = "variant") -> str:
    variant = (value or "").strip().lower()
    if variant not in VARIANTS:
        raise BolError("Invalid %s '%s'; expected '%s' or '%s'." %
                       (source, value, EXT_DGC, NV_DGC))
    return variant


def _variant_relative_paths(variant: str,
                            arches: Optional[Sequence[str]] = None
                            ) -> Tuple[str, ...]:
    variant = _normalise_variant(variant)
    return tuple(
        "files/lib/wine/vkd3d-proton/%s/%s.bol-%s" %
        (arch, dll, variant)
        for arch in (ARCHES if arches is None else arches)
        for dll in DLL_NAMES
    )


def _nv_variant_missing(detail: str) -> BolError:
    return BolError(
        "This GPU requires the 'nv-dgc' vkd3d variant because it exposes "
        "VK_NV_device_generated_commands without "
        "VK_EXT_device_generated_commands, but the installed engine has no "
        "complete, verified nv-dgc variant (%s). Reinstall or update the game "
        "engine." % detail)


def _safe_manifest_file(root: Path, relative: str, variant: str,
                        required_variant: Optional[str]) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise BolError("Invalid path in engine manifest for %s: %r" %
                       (variant, relative))
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or pure.as_posix() != relative:
        raise BolError("Unsafe path in engine manifest for %s: %s" %
                       (variant, relative))
    candidate = root.joinpath(*pure.parts)
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(root.resolve())
    except (OSError, ValueError) as exc:
        if variant == NV_DGC and required_variant == NV_DGC:
            raise _nv_variant_missing("missing file %s" % relative) from exc
        raise BolError("Engine manifest file is missing or escapes the engine: "
                       "%s" % relative) from exc
    if not resolved.is_file():
        if variant == NV_DGC and required_variant == NV_DGC:
            raise _nv_variant_missing("missing file %s" % relative)
        raise BolError("Engine manifest entry is not a file: %s" % relative)
    return resolved


def _valid_sha256(value) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        int(value, 16)
    except ValueError:
        return False
    return True


def _validated_distribution_files(
        root: Path, section: Mapping[str, object],
        label: str) -> Dict[str, str]:
    """Validate one provenance distribution-file map.

    Content hashing is performed through the mandatory ``critical_files``
    entry below, after both declarations have been checked for agreement.
    """

    raw_files = section.get("distribution_files")
    if not isinstance(raw_files, dict) or not raw_files:
        raise BolError(
            "Invalid engine manifest: %s.distribution_files must be a "
            "non-empty object." % label)

    validated: Dict[str, str] = {}
    for relative, expected_hash in raw_files.items():
        if not _valid_sha256(expected_hash):
            raise BolError(
                "Invalid SHA-256 in engine manifest for %s: %s" %
                (label, relative))
        expected_hash = expected_hash.lower()
        _safe_manifest_file(root, relative,
                            label + ".distribution_files", None)
        validated[relative] = expected_hash
    return validated


# What one process has already validated: the arguments of the call, to the
# result and to what every file it vouched for looked like on disk.
_VALIDATED: Dict[tuple, Tuple[ValidatedEngineManifest, tuple]] = {}


def _manifest_signature(root: Path, manifest: ValidatedEngineManifest,
                        expect: Optional[EngineExpectations] = None):
    """What the files a validation read look like on disk, without reading.

    Size, modification time, inode and mode of the manifest, of every file
    it lists and of the runtime links: a file replaced, edited in place,
    retargeted or made non-executable changes at least one of them.
    """
    relatives = set(manifest.critical_files)
    for files in manifest.variants.values():
        relatives.update(files)
    expect = expect or engine_expectations()
    relatives.update(expect.executable_file_paths)
    relatives.update(expect.runtime_link_targets)
    signature = []
    for path in [manifest.path] + [
            root.joinpath(*PurePosixPath(relative).parts)
            for relative in sorted(relatives)]:
        for status in (os.lstat, os.stat):
            found = status(path)
            signature.append((str(path), found.st_size, found.st_mtime_ns,
                              found.st_ino, found.st_mode))
    return tuple(signature)


def validate_engine_manifest(
        engine_root: Path, build_rev: str,
        required_variant: Optional[str] = None,
        enforce_pins: bool = False,
        arch: str = "x86_64",
        reviewed: bool = True) -> ValidatedEngineManifest:
    """Validate the engine manifest, once per process for unchanged files.

    One PLAY asks three times: setup, the launch that follows it, and the
    activation of the vkd3d payload. Each used to hash the Wine runtime and
    all eight vkd3d DLLs again. An answer already given stands for as long
    as every file it covered still has the size, time, inode and mode it had
    then; anything else, a failure included, is validated in full.

    ``reviewed`` False is an engine revision the player chose instead of
    the pinned one (bol.engine_arch.chosen_rev): its own manifest must hold
    for every file it lists, and it must have what this launcher runs
    (critical files, executables, runtime links, the vkd3d slots), but the
    components and sources it was built from are its own.
    """
    root = Path(engine_root)
    expect = engine_expectations(arch)
    if not reviewed:
        enforce_pins = False
    key = (str(root), build_rev,
           None if required_variant is None
           else _normalise_variant(required_variant), bool(enforce_pins),
           arch, bool(reviewed))
    known = _VALIDATED.get(key)
    if known is not None:
        try:
            if _manifest_signature(root, known[0], expect) == known[1]:
                return known[0]
        except OSError:
            pass
        del _VALIDATED[key]
    manifest = _validate_engine_manifest(
        root, build_rev, required_variant, enforce_pins, expect, reviewed)
    try:
        _VALIDATED[key] = (manifest,
                           _manifest_signature(root, manifest, expect))
    except OSError:
        pass
    return manifest


def _validate_engine_manifest(
        engine_root: Path, build_rev: str,
        required_variant: Optional[str] = None,
        enforce_pins: bool = False,
        expect: Optional[EngineExpectations] = None,
        reviewed: bool = True
        ) -> ValidatedEngineManifest:
    """Validate schema 1 and every variant payload hash.

    Manifest file keys are safe POSIX paths relative to ``engine_root`` and
    values are hexadecimal SHA-256 digests. ``critical_files`` authenticates
    the launcher, Wine runtime, patched DLLs and embedded provenance, while
    both variants describe the four universal vkd3d DLL slots used by Proton.
    """

    root = Path(engine_root)
    expect = expect or engine_expectations()
    pinned_rev = expect.variant_hashes_build_rev
    if not reviewed:
        enforce_pins = False
    # The pinned revision is checked against its pins however it is asked
    # for: a chosen revision can never be the pinned one under another flag.
    pins_apply = enforce_pins or build_rev == pinned_rev
    if enforce_pins or (expect.arch != "x86_64" and pinned_rev
                        and build_rev == pinned_rev):
        missing_pin = _incomplete_expectations(expect)
        if missing_pin:
            raise BolError(
                "This launcher has no reviewed %s for the %s game engine "
                "yet, so it accepts none." % (missing_pin, expect.arch))
    if enforce_pins and build_rev != pinned_rev:
        raise BolError(
            "No compiled engine hash allow-list exists for build revision "
            "'%s'; this launcher only accepts '%s'." %
            (build_rev, pinned_rev))
    if required_variant is not None:
        required_variant = _normalise_variant(required_variant)
    path = root / "engine-manifest.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        if required_variant == NV_DGC:
            raise _nv_variant_missing("engine-manifest.json is missing") from exc
        raise BolError("Game engine manifest is missing: %s" % path) from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BolError("Game engine manifest is unreadable: %s" % exc) from exc

    if not isinstance(payload, dict):
        raise BolError("Invalid engine manifest: root must be an object.")
    schema = payload.get("schema")
    if isinstance(schema, bool) or schema != 1:
        raise BolError("Unsupported engine manifest schema %r; expected 1." %
                       schema)
    manifest_rev = payload.get("build_rev")
    if not isinstance(manifest_rev, str) or not manifest_rev:
        raise BolError("Invalid engine manifest: build_rev is missing.")
    if manifest_rev != build_rev:
        raise BolError("Game engine revision mismatch: manifest has '%s', "
                       "launcher expects '%s'." % (manifest_rev, build_rev))
    # The x86-64 manifests predate the field; an ARM64EC one must say so, and
    # neither engine may stand in for the other.
    manifest_arch = payload.get("arch", "x86_64")
    if manifest_arch != expect.arch:
        raise BolError("Game engine architecture mismatch: manifest has %r, "
                       "launcher expects '%s'." % (manifest_arch, expect.arch))
    raw_variants = payload.get("variants")
    if not isinstance(raw_variants, dict):
        raise BolError("Invalid engine manifest: variants must be an object.")
    components = payload.get("components")
    if not isinstance(components, dict):
        raise BolError("Invalid engine manifest: components must be an object.")
    provenance = payload.get("provenance")
    if not isinstance(provenance, dict):
        raise BolError("Invalid engine manifest: provenance must be an object.")
    winegdk = provenance.get("winegdk")
    universal = provenance.get("vkd3d_universal")
    gdk_proton_base = provenance.get("gdk_proton_base")
    if reviewed or pins_apply:
        _check_reviewed_provenance(expect, components, winegdk, universal,
                                   gdk_proton_base, provenance.get("build"))
    for section, label in ((winegdk, "provenance.winegdk"),
                           (universal, "provenance.vkd3d_universal"),
                           (gdk_proton_base, "provenance.gdk_proton_base")):
        if not isinstance(section, dict):
            raise BolError("Invalid engine manifest: %s must be an object."
                           % label)

    winegdk_distribution = _validated_distribution_files(
        root, winegdk, "provenance.winegdk")
    if reviewed or pins_apply:
        actual_source_manifest = winegdk_distribution.get(
            REQUIRED_WINEGDK_SOURCE_MANIFEST_PATH)
        if actual_source_manifest != expect.source_manifest:
            raise BolError(
                "Game engine WineGDK source-manifest mismatch: manifest has "
                "%r, expected '%s'." %
                (actual_source_manifest, expect.source_manifest))
    vkd3d_distribution = _validated_distribution_files(
        root, universal, "provenance.vkd3d_universal")
    gdk_proton_distribution = _validated_distribution_files(
        root, gdk_proton_base, "provenance.gdk_proton_base")
    return _validate_engine_files(
        root, payload, manifest_rev, raw_variants, components, expect,
        required_variant, pins_apply, winegdk_distribution,
        vkd3d_distribution, gdk_proton_distribution)


def _check_reviewed_provenance(expect, components, winegdk, universal,
                               gdk_proton_base, build):
    """What the pinned revision was reviewed as being built from."""
    for component, expected_version in expect.components.items():
        actual_version = components.get(component)
        if actual_version != expected_version:
            raise BolError(
                "Game engine component mismatch for %s: manifest has %r, "
                "expected '%s'." %
                (component, actual_version, expected_version))
    if not isinstance(winegdk, dict) \
            or winegdk.get("commit") != WINEGDK_SOURCE_COMMIT:
        actual = winegdk.get("commit") if isinstance(winegdk, dict) else None
        raise BolError(
            "Game engine WineGDK source mismatch: manifest has %r, expected "
            "'%s'." % (actual, WINEGDK_SOURCE_COMMIT))
    if not isinstance(universal, dict) \
            or universal.get("base_commit") != expect.vkd3d_base_commit \
            or universal.get("restored_by_reverting") != expect.vkd3d_revert:
        raise BolError("Game engine vkd3d source provenance does not match the "
                       "reviewed universal DGC build.")
    if not isinstance(gdk_proton_base, dict) or any(
            gdk_proton_base.get(key) != expected
            for key, expected in expect.base_fields.items()):
        raise BolError(
            "Game engine GDK-Proton base provenance does not match the "
            "reviewed %s archive." % expect.base_label)
    if not isinstance(build, dict) \
            or build.get("glibc_max") != expect.glibc_max:
        actual = build.get("glibc_max") if isinstance(build, dict) else None
        raise BolError(
            "Game engine ABI mismatch: manifest glibc_max is %r, expected "
            "'%s'." % (actual, expect.glibc_max))


def _validate_engine_files(root, payload, manifest_rev, raw_variants,
                           components, expect, required_variant, pins_apply,
                           winegdk_distribution, vkd3d_distribution,
                           gdk_proton_distribution):
    """Every file the manifest lists, and what this launcher runs."""
    raw_critical_files = payload.get("critical_files")
    if not isinstance(raw_critical_files, dict) or not raw_critical_files:
        raise BolError(
            "Invalid engine manifest: critical_files must be a non-empty "
            "object.")
    required_critical_files = set(expect.critical_file_paths)
    required_critical_files.update(winegdk_distribution)
    required_critical_files.update(vkd3d_distribution)
    required_critical_files.update(gdk_proton_distribution)
    missing_critical_files = required_critical_files.difference(
        raw_critical_files)
    if missing_critical_files:
        raise BolError(
            "Invalid engine manifest: critical_files does not list required "
            "file %s." % sorted(missing_critical_files)[0])

    critical_files: Dict[str, str] = {}
    for relative, expected_hash in raw_critical_files.items():
        if not _valid_sha256(expected_hash):
            raise BolError(
                "Invalid SHA-256 in engine manifest for critical_files: %s" %
                relative)
        expected_hash = expected_hash.lower()
        source = _safe_manifest_file(root, relative, "critical_files", None)
        actual_hash = sha256_file(source)
        if actual_hash != expected_hash:
            raise BolError(
                "Engine manifest validation failed: SHA-256 mismatch for "
                "critical file %s (expected %s, got %s)." %
                (relative, expected_hash, actual_hash))
        critical_files[relative] = expected_hash

    if pins_apply:
        for relative, pinned_hash in expect.pinned_critical_hashes.items():
            declared_hash = critical_files.get(relative)
            if declared_hash != pinned_hash:
                raise BolError(
                    "Pinned engine critical-file SHA-256 mismatch for %s: "
                    "manifest has %r, expected %s." %
                    (relative, declared_hash, pinned_hash))

    for relative in expect.executable_file_paths:
        candidate = root.joinpath(*PurePosixPath(relative).parts)
        try:
            mode = candidate.stat().st_mode
        except OSError as exc:
            raise BolError(
                "Required engine executable is unavailable: %s" % relative) \
                from exc
        if not (mode & stat.S_IXUSR):
            raise BolError(
                "Required engine file is not executable: %s" % relative)

    for relative, expected_target in expect.runtime_link_targets.items():
        candidate = root.joinpath(*PurePosixPath(relative).parts)
        if not candidate.is_symlink():
            raise BolError(
                "Required engine runtime link is missing: %s" % relative)
        try:
            actual_target = os.readlink(candidate)
        except OSError as exc:
            raise BolError(
                "Required engine runtime link is unreadable: %s" % relative) \
                from exc
        if actual_target != expected_target:
            raise BolError(
                "Required engine runtime link %s targets %r, expected %r." %
                (relative, actual_target, expected_target))

    for provenance_files in (winegdk_distribution, vkd3d_distribution,
                             gdk_proton_distribution):
        for relative, provenance_hash in provenance_files.items():
            if critical_files[relative] != provenance_hash:
                raise BolError(
                    "Game engine provenance SHA-256 mismatch for %s: "
                    "critical_files and distribution_files disagree." %
                    relative)

    validated: Dict[str, Dict[str, str]] = {}
    for variant in VARIANTS:
        raw_variant = raw_variants.get(variant)
        if not isinstance(raw_variant, dict):
            if variant == NV_DGC and required_variant == NV_DGC:
                raise _nv_variant_missing("manifest entry variants.nv-dgc "
                                          "is missing")
            raise BolError("Invalid engine manifest: variants.%s is missing." %
                           variant)
        raw_files = raw_variant.get("files")
        if not isinstance(raw_files, dict) or not raw_files:
            if variant == NV_DGC and required_variant == NV_DGC:
                raise _nv_variant_missing("variants.nv-dgc.files is empty")
            raise BolError("Invalid engine manifest: variants.%s.files must be "
                           "a non-empty object." % variant)
        expected = set(_variant_relative_paths(variant,
                                               expect.vkd3d_arches))
        missing = expected.difference(raw_files)
        if missing:
            detail = "manifest does not list %s" % sorted(missing)[0]
            if variant == NV_DGC and required_variant == NV_DGC:
                raise _nv_variant_missing(detail)
            raise BolError("Invalid engine manifest for %s: %s." %
                           (variant, detail))

        if pins_apply:
            pinned_files = expect.variant_hashes[variant]
            # Equality on the four required paths prevents a repackaged or
            # locally substituted DLL set from authenticating itself merely by
            # updating the hashes stored inside the same archive.
            if set(raw_files) != set(pinned_files):
                raise BolError(
                    "Pinned engine file list mismatch for %s: manifest paths do "
                    "not equal the reviewed payload." % variant)
            for relative, pinned_hash in pinned_files.items():
                declared_hash = raw_files.get(relative)
                if not isinstance(declared_hash, str) \
                        or declared_hash.lower() != pinned_hash:
                    raise BolError(
                        "Pinned engine SHA-256 mismatch for %s: manifest has %r, "
                        "expected %s." %
                        (relative, declared_hash, pinned_hash))

        files: Dict[str, str] = {}
        for relative, expected_hash in raw_files.items():
            if not _valid_sha256(expected_hash):
                raise BolError("Invalid SHA-256 in engine manifest for %s: %s" %
                               (variant, relative))
            expected_hash = expected_hash.lower()
            source = _safe_manifest_file(root, relative, variant,
                                         required_variant)
            actual_hash = sha256_file(source)
            if actual_hash != expected_hash:
                detail = "SHA-256 mismatch for %s" % relative
                if variant == NV_DGC and required_variant == NV_DGC:
                    raise _nv_variant_missing(detail)
                raise BolError("Engine manifest validation failed: %s "
                               "(expected %s, got %s)." %
                               (detail, expected_hash, actual_hash))
            files[relative] = expected_hash
        validated[variant] = files

    return ValidatedEngineManifest(path=root / "engine-manifest.json",
                                   build_rev=manifest_rev,
                                   components=dict(components),
                                   critical_files=critical_files,
                                   variants=validated)


@contextmanager
def _engine_lock(root: Path):
    try:
        # The engine root is renamed during updates; its parent is stable.
        with managed_engine_lock(Path(root).parent):
            yield
    except OSError as exc:
        raise BolError("Could not lock the managed game engine: %s" % exc) \
            from exc


def _copy_file_synced(source: Path, destination: Path):
    mode = stat.S_IMODE(source.stat().st_mode)
    with source.open("rb") as src, destination.open("xb") as dst:
        shutil.copyfileobj(src, dst, length=1 << 20)
        dst.flush()
        os.fsync(dst.fileno())
    os.chmod(destination, mode)


def _fsync_directories(paths: Iterable[Path]):
    for directory in set(paths):
        fd = None
        try:
            flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
            fd = os.open(str(directory), flags)
            os.fsync(fd)
        except OSError:
            # Some network/FUSE filesystems do not support directory fsync.
            pass
        finally:
            if fd is not None:
                os.close(fd)


def _target_for_variant_source(relative: str, variant: str) -> str:
    suffix = ".bol-" + variant
    if not relative.endswith(suffix):
        raise BolError("Invalid %s variant path: %s" % (variant, relative))
    return relative[:-len(suffix)]


def _transactional_activate(
        operations: Sequence[Tuple[Path, Path, str]],
        all_targets: Sequence[Tuple[Path, str]], variant: str):
    transaction = "%d-%s" % (os.getpid(), uuid.uuid4().hex)
    stages: Dict[Path, Path] = {}
    backups: Dict[Path, Optional[Path]] = {}
    replaced: List[Path] = []
    preserve_backups = set()
    directories = [target.parent for _, target, _ in operations]
    try:
        # Prepare and verify every byte before changing the first live DLL.
        for source, target, expected_hash in operations:
            stage_path = target.with_name(
                target.name + ".bol-stage-" + transaction)
            _copy_file_synced(source, stage_path)
            if sha256_file(stage_path) != expected_hash:
                raise OSError("staged SHA-256 mismatch for %s" % target)
            stages[target] = stage_path

            if target.exists() or target.is_symlink():
                backup_path = target.with_name(
                    target.name + ".bol-rollback-" + transaction)
                _copy_file_synced(target, backup_path)
                backups[target] = backup_path
            else:
                backups[target] = None

        for _, target, _ in operations:
            os.replace(stages[target], target)
            replaced.append(target)
        _fsync_directories(directories)

        for target, expected_hash in all_targets:
            if not target.is_file() or sha256_file(target) != expected_hash:
                raise OSError("post-activation SHA-256 mismatch for %s" % target)
    except Exception as exc:
        rollback_errors = []
        for target in reversed(replaced):
            backup = backups.get(target)
            try:
                if backup is None:
                    target.unlink(missing_ok=True)
                elif backup.exists():
                    os.replace(backup, target)
            except OSError as rollback_exc:
                rollback_errors.append("%s: %s" % (target, rollback_exc))
                if backup is not None and backup.exists():
                    preserve_backups.add(backup)
        _fsync_directories(directories)
        detail = "vkd3d %s activation failed: %s" % (variant, exc)
        if rollback_errors:
            detail += "; rollback errors: " + "; ".join(rollback_errors)
        raise BolError(detail) from exc
    finally:
        for temporary in list(stages.values()) + [
                value for value in backups.values() if value is not None]:
            if temporary in preserve_backups:
                continue
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def activate_vkd3d_variant(
        engine_root: Path, build_rev: str, variant: str,
        enforce_pins: bool = True, arch: str = "x86_64",
        reviewed: bool = True) -> bool:
    """Transactionally activate a verified variant; return whether it changed.

    Each live DLL is replaced with ``os.replace`` from the same directory, and
    any mid-transaction failure restores every DLL already changed.  Calls are
    serialized with an engine-local lock and matching targets make this a no-op.
    """

    root = Path(engine_root)
    variant = _normalise_variant(variant)
    with _engine_lock(root):
        manifest = validate_engine_manifest(
            root, build_rev, required_variant=variant,
            enforce_pins=enforce_pins, arch=arch, reviewed=reviewed)
        variant_files = manifest.variants[variant]
        operations = []
        all_targets = []
        for relative in _variant_relative_paths(
                variant, engine_expectations(arch).vkd3d_arches):
            expected_hash = variant_files[relative]
            source = root.joinpath(*PurePosixPath(relative).parts)
            target_relative = _target_for_variant_source(relative, variant)
            target = root.joinpath(*PurePosixPath(target_relative).parts)
            all_targets.append((target, expected_hash))
            try:
                current_hash = sha256_file(target) if target.is_file() else None
            except OSError:
                current_hash = None
            if current_hash != expected_hash:
                operations.append((source, target, expected_hash))

        if not operations:
            return False
        _transactional_activate(operations, all_targets, variant)
        return True


def prepare_universal_vkd3d(
        engine_root: Path, build_rev: str,
        environ: Optional[Mapping[str, str]] = None,
        enforce_pins: bool = True,
        arch: str = "x86_64",
        reviewed: bool = True) -> Tuple[str, bool]:
    """Validate/activate the universal payload without opening Vulkan.

    The reviewed r12 EXT and NV slots are byte-identical: the DLL contains both
    implementations and vkd3d-proton selects the usable backend after the game
    opens its real device.  A launcher-side Vulkan probe is therefore not only
    redundant, it is unsafe on a broken kernel driver because the diagnostic
    process becomes an additional GPU client before Minecraft.

    ``BOL_VKD3D_VARIANT`` remains useful as an activation/manifest diagnostic,
    but it selects identical bytes and never triggers hardware enumeration.
    """

    env = os.environ if environ is None else environ
    override = env.get("BOL_VKD3D_VARIANT", "")
    variant = (_normalise_variant(override, "BOL_VKD3D_VARIANT")
               if override.strip() else EXT_DGC)
    changed = activate_vkd3d_variant(
        engine_root, build_rev, variant, enforce_pins=enforce_pins,
        arch=arch, reviewed=reviewed)
    return variant, changed
