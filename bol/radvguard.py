"""bol.radvguard — RADV's full synchronisation after it lost the GPU (#464, #484).

Every GPUVM fault in the reports so far is the same: Mesa 26.3.1, an AMD
card of the RDNA 1, 3 or 4 generation, Minecraft 1.26.70.3, and after
minutes or hours of play a shader load (the TCP client) from a page with no
mapping, then "The CS has been cancelled because the context is lost". No
report shows one on another Mesa version.

Mesa 26.3 changed how RADV holds the command processor's prefetcher back
until the work it depends on is done (mesa!44196: PFP_SYNC_ME only where a
barrier needs it, ACQUIRE_MEM in the ME, the PWS acquire point taken from
the barrier's destination stage). Since 26.3.0, other Direct3D 12 games
under vkd3d-proton have hung or drawn garbage on RDNA 2 to 4 cards
(mesa#16951, #17100, #17162), and 26.2.8 does not. Mesa's fixes landed on
its main branch in December 2026 (cc2b3016 among them), after 26.3.2.
That is where these faults point, not a proof: the launcher's own machine
has no AMD card to reproduce them on.

The launcher cannot change the driver. What it can do is run RADV the way
mesa#17162 found clean: RADV_DEBUG=syncshaders, which makes the GPU finish
every draw and dispatch before the next one starts, so nothing can be read
before the work that writes it is done. With it goes
radv_wait_for_vm_map_updates, the driver's own workaround for a Direct3D 12
game reading memory before its mapping is in place (Forza Horizon 5 and 6,
mesa#13321), the other way a load finds a page with no mapping. The first
costs frame rate, so neither is on by default: once a session has lost the
GPU, the launches after it on the same Mesa version run with them, the
player is told so, and they go away by themselves once Mesa changes.

A loss counts only when it is the game's: RADV saw a GPUVM fault in the
game's own address space, or the driver found the game's context guilty of
the hang. An innocent context with no fault of its own was reset for
another program's hang, and synchronising the game would not change that.
"""
# SPDX-License-Identifier: MIT

import json
import os
import re
import time
from pathlib import Path
from typing import Mapping, Optional

RADV_DEBUG = "RADV_DEBUG"
SYNC_SHADERS = "syncshaders"
# A driconf option: Mesa reads any of them from the environment by name.
VM_MAP_WAIT = "radv_wait_for_vm_map_updates"
# BOL_RADV_GUARD=0, in the custom environment or the launcher's own, keeps
# both off whatever the record says.
SWITCH = "BOL_RADV_GUARD"
STATE_NAME = "radv-guard.json"

# RADV writes these to the game's stderr when the device is lost
# (radv_amdgpu_cs.c, radv_debug.c):
#   radv/amdgpu: The CS has been cancelled because the context is lost.
#   This context is innocent.
#   radv: GPUVM fault detected at address 0x8002027ed000.
#   GCVM_L2_PROTECTION_FAULT_STATUS: 0x701031
_FAULT = re.compile(rb"radv: GPUVM fault detected at address (0x[0-9a-f]+)",
                    re.I)
_GUILTY = re.compile(
    rb"radv/amdgpu: The CS has been cancelled because the context is lost\. "
    rb"This context is guilty", re.I)
_STATUS = re.compile(rb"GCVM_L2_PROTECTION_FAULT_STATUS: (0x[0-9a-f]+)", re.I)
# The game's own loss, for diagnose(): the same two signs.
LOSS_PATTERN = (r"radv: GPUVM fault detected at address|"
                r"radv/amdgpu: The CS has been cancelled because the context "
                r"is lost\. This context is guilty")

# The engine's winevulkan names every device the game creates (bol.gpus):
#   trace:vkdevice:vkCreateDevice "AMD Radeon RX 7600 XT", vendor 0x1002,
#   device 0x7480, driver 0x6803001.
# RADV's driverVersion is VK_MAKE_VERSION(major, minor, patch) of Mesa's.
_DEVICE = re.compile(
    rb'trace:vkdevice:[^ ]* "((?:[^"\\]|\\.)*)", vendor (0x[0-9a-f]+|0), '
    rb'device (0x[0-9a-f]+|0), driver (0x[0-9a-f]+|\d+)', re.I)
_AMD = 0x1002
# Device creation happens in a launch's first seconds; the loss, any time.
_HEAD = 1 << 20
_CHUNK = 8 << 20
_OVERLAP = 512

# The Mesa releases with mesa!44196 and none of its fixes.
_REWORKED = ((26, 3, 0), (26, 3, 2))


def driver_version(value) -> Optional[str]:
    """``"26.3.1"`` from a Vulkan driverVersion such as ``0x6803001``."""
    try:
        number = int(value, 0) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return "%d.%d.%d" % (number >> 22, (number >> 12) & 0x3FF,
                         number & 0xFFF)


def mesa_release(version) -> Optional[str]:
    """``"26.3.1"`` from what a package or a library calls Mesa's version:
    ``26.3.1-arch3.5``, ``26.3.1-1``, ``26.3``."""
    match = re.match(r"\s*(\d+)\.(\d+)(?:\.(\d+))?", str(version or ""))
    if not match:
        return None
    return "%s.%s.%s" % (match.group(1), match.group(2),
                         match.group(3) or "0")


def _reworked(release) -> bool:
    try:
        key = tuple(int(part) for part in str(release).split("."))
    except ValueError:
        return False
    return _REWORKED[0] <= key <= _REWORKED[1]


def _scan(path: Path) -> dict:
    """What one log says: the AMD device, and the loss if there was one."""
    found = {}
    try:
        with open(path, "rb") as stream:
            head = stream.read(_HEAD)
            for match in _DEVICE.finditer(head):
                if int(match.group(2), 16) != _AMD:
                    continue
                found["gpu"] = match.group(1).decode(
                    "utf-8", "replace").replace('\\"', '"')
                found["device"] = "%04x:%04x" % (
                    _AMD, int(match.group(3), 16))
                found["driver"] = driver_version(
                    match.group(4).decode("ascii"))
            stream.seek(0)
            tail = b""
            while True:
                chunk = stream.read(_CHUNK)
                if not chunk:
                    break
                window = tail + chunk
                fault = _FAULT.search(window)
                if fault and "address" not in found:
                    found["address"] = fault.group(1).decode("ascii").lower()
                    status = _STATUS.search(window, fault.end())
                    if status:
                        found["status"] = status.group(1).decode(
                            "ascii").lower()
                if _GUILTY.search(window):
                    found["guilty"] = True
                tail = window[-_OVERLAP:]
    except OSError:
        return {}
    return found


def read_session(paths) -> dict:
    """What the session's logs say about its AMD device and its loss.

    ``paths`` are the session's logs (minecraft.log, proton.log): RADV's
    lines go to the game's stderr, which is minecraft.log unless Proton's
    log is on. ``driver`` is the Mesa version the game ran on, when a log
    names its device; ``address``, ``status`` and ``guilty`` are what RADV
    said when it lost the GPU.
    """
    seen = {}
    for path in paths:
        for key, value in _scan(Path(path)).items():
            seen.setdefault(key, value)
    return seen


def is_loss(seen: Mapping) -> bool:
    """The game's own loss: a fault in its address space, or its guilt."""
    return bool(seen.get("address") or seen.get("guilty"))


def load(path: Path) -> Optional[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("driver"):
        return None
    return data


def _save(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=1, sort_keys=True),
                         encoding="utf-8")
    os.replace(temporary, path)


def forget(path: Path) -> None:
    try:
        Path(path).unlink()
    except OSError:
        pass


def _why(release) -> str:
    if not _reworked(release):
        return ""
    return ("Mesa 26.3 changed how RADV orders the GPU's work, and other "
            "Direct3D 12 games have hung or faulted on AMD cards with it "
            "since; Mesa 26.2.8 does not have that change. ")


# Every notice after a lost GPU starts with it, for the window's title.
NOTICE_LEAD = "Minecraft lost the graphics card"


def _what(seen: Mapping, release) -> str:
    driver = f"the AMD driver (RADV, Mesa {release})" if release else \
        "the AMD driver (RADV)"
    if seen.get("address"):
        return (f"{NOTICE_LEAD}: {driver} found the game reading GPU "
                "memory that was not mapped, and the GPU was reset. ")
    return (f"{NOTICE_LEAD}: {driver} found the game's GPU work hung, "
            "and the GPU was reset. ")


def loss_notice(seen: Mapping, release, again: bool) -> str:
    """What the player reads once the session that lost the GPU is over."""
    if again:
        other = (" (Mesa 26.2.8 does not have the change behind it)"
                 if _reworked(release) else "")
        return (f"{NOTICE_LEAD} again, although the AMD "
                f"driver (RADV, Mesa {release}) ran with full "
                "synchronisation. The launcher keeps it on, but it did not "
                "prevent this fault: install another Mesa version"
                f"{other}, and send a report with 'Report a problem' so "
                "the game log comes with it.")
    if not release:
        # No version to tie the guard to, and a guard with no end would
        # slow the game down for good.
        return (_what(seen, None) + "If it happens again, update Mesa, and "
                "send a report with 'Report a problem' so the game log "
                "comes with it.")
    return (_what(seen, release) + _why(release)
            + "From the next launch, for as long as this Mesa is installed, "
            "the launcher runs RADV with full synchronisation "
            "(RADV_DEBUG=syncshaders): the GPU finishes each draw before "
            "the next one starts, which avoids this fault at some cost in "
            "frame rate. It turns itself off once Mesa is updated.")


# diagnose()'s cause for a log that shows the game's own GPU loss.
LOSS_CAUSE = (
    "The AMD driver (RADV) lost the GPU to a fault in the game's own GPU "
    "work, and the GPU was reset. The launches after it on the same Mesa "
    "version run RADV with full synchronisation; a Mesa update turns it "
    "off again.")


def after_session(paths, state_path: Path, guarded: bool,
                  mesa=None) -> Optional[str]:
    """Remember the GPU this session lost, or forget a record Mesa outgrew.

    ``guarded`` says the session ran with RADV fully synchronised (see
    guarded(), on the environment the game got). ``mesa`` is the
    installed Mesa version, or a function that reads it, for a loss whose
    logs do not name the driver. Returns the notice for the player, or None.
    """
    seen = read_session(paths)
    record = load(state_path)
    if not is_loss(seen):
        driver = seen.get("driver")
        if record and driver and driver != record["driver"]:
            # The game ran on another Mesa without losing the GPU: whatever
            # the record was about is not this driver's.
            forget(state_path)
        return None
    release = seen.get("driver") or mesa_release(
        mesa() if callable(mesa) else mesa)
    if not release:
        return loss_notice(seen, None, again=False)
    now = int(time.time())
    same = bool(record and record.get("driver") == release)
    data = dict(record) if same else {"first": now, "losses": 0,
                                      "guarded_losses": 0}
    data.update({key: seen[key] for key in ("gpu", "device", "address",
                                            "status") if key in seen})
    data["driver"] = release
    data["losses"] = int(data.get("losses") or 0) + 1
    if guarded:
        data["guarded_losses"] = int(data.get("guarded_losses") or 0) + 1
    data["last"] = now
    _save(state_path, data)
    return loss_notice(seen, release, again=guarded)


def guarded(env: Mapping[str, str]) -> bool:
    """The game's environment runs RADV with full synchronisation: the
    guard's, or the player's own RADV_DEBUG."""
    return SYNC_SHADERS in re.split(r"[,\s]+", env.get(RADV_DEBUG) or "")


def configure(env: dict, state_path: Path,
              environ: Optional[Mapping[str, str]] = None,
              mesa=None) -> tuple:
    """Turn the guard on in the game's environment when the record says so.

    ``environ`` is the launcher's environment with the custom-environment
    field over it, where the switch is. ``mesa`` is the installed Mesa
    version, or a function that reads it; it is only read when there is a
    record. Returns ``(on, message)``: whether the guard is on, and the
    line to tell the player, or None.
    """
    record = load(state_path)
    if record is None:
        return False, None
    source = os.environ if environ is None else environ
    if str(source.get(SWITCH, "")).strip().lower() in ("0", "no", "off",
                                                       "false"):
        return False, None
    installed = mesa_release(mesa() if callable(mesa) else mesa)
    if installed and installed != record["driver"]:
        forget(state_path)
        return False, (
            f"Mesa changed from {record['driver']} to {installed}: the "
            "RADV full synchronisation the launcher used after a GPU fault "
            f"on Mesa {record['driver']} is off again.")
    flags = [flag for flag in re.split(r"[,\s]+", env.get(RADV_DEBUG) or "")
             if flag]
    if SYNC_SHADERS not in flags:
        flags.append(SYNC_SHADERS)
    env[RADV_DEBUG] = ",".join(flags)
    env.setdefault(VM_MAP_WAIT, "true")
    return True, (
        f"The AMD driver (Mesa {record['driver']}) lost the GPU in an "
        "earlier session, so RADV runs with full synchronisation "
        f"(RADV_DEBUG=syncshaders, {VM_MAP_WAIT}) to avoid that fault: "
        "the game may run at a lower frame rate. It turns itself off once "
        f"Mesa is updated; {SWITCH}=0 in the custom environment turns it "
        "off now.")
