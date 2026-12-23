"""bol.gpus — which graphics card Minecraft renders on.

A laptop with an integrated GPU and a discrete one runs its desktop on the
integrated one: that is what keeps the battery alive. Windows asks the player
once per game which card to use; Linux leaves it to whoever starts the
program, through environment variables that differ by driver.

What Minecraft gets on *Automatic* depends on the renderer. Its default path,
D3D12 through vkd3d-proton behind DXVK's DXGI, renders on DXGI's first
adapter, and DXVK ranks a discrete card ahead of an integrated one: on a
laptop the game is on the GeForce or the Radeon as long as that card's Vulkan
driver is there (measured with tools/dxr-probe.c, and in DXVK's
``DxvkInstance::enumAdapters``). The legacy WineD3D renderer draws through
OpenGL instead, which starts on the card the display runs on, so there the
integrated GPU is what *Automatic* means. Seeing both cards busy while the
game runs is normal either way on a laptop whose screen is wired to the
integrated chip: it copies every frame the discrete card draws to the
screen (#333).

The inventory comes from sysfs, like bol.dgc: no Vulkan or OpenGL call is
made to find out which cards exist, so reading it can never be what hangs a
broken driver. Picking one is three independent mechanisms, because which of
them a host has is a property of the host:

* Mesa's device-select layer (most distributions install it with their
  Vulkan drivers) honours ``MESA_VK_DEVICE_SELECT`` — the trailing ``!`` makes
  it expose that card alone, so neither DXVK nor vkd3d-proton can sort another
  one ahead of it — and ``DRI_PRIME`` for OpenGL;
* NVIDIA's own VK_LAYER_NV_optimus ships with the proprietary driver and is
  enabled by ``__NV_PRIME_RENDER_OFFLOAD=1``; ``__VK_LAYER_NV_optimus`` then
  keeps only the NVIDIA card. Its ``non_NVIDIA_only`` is not used: on a
  desktop whose display is on the NVIDIA card it left that card listed,
  where Mesa's filter does hide it;
* GLVND picks NVIDIA's GLX for ``__GLX_VENDOR_LIBRARY_NAME=nvidia``.

These are the variables GNOME and KDE set for "Launch using Discrete
Graphics Card", so a card chosen here behaves the way the desktop's own
choice does. All of them reach the game: pressure-vessel keeps them, and
imports the host's Mesa and NVIDIA layers with its drivers.

What it does not keep is a driver list naming files it cannot see.
``VK_DRIVER_FILES`` (or ``VK_ICD_FILENAMES``) restricts the Vulkan loader to
the files listed, and pressure-vessel imports exactly those; one that is not
there — ``/usr/share/vulkan/icd.d/nvidia_icd.json`` inside the Flatpak,
whose drivers live in its GL extensions — leaves the game with no Vulkan
driver at all, and it closes at start (#333). ``drop_missing_driver_files``
takes such entries out.

Which card the game really rendered on is written down by the engine
itself: its winevulkan names the device of every ``vkCreateDevice`` on a
debug channel of its own, ``vkdevice``, which the launcher turns on at every
launch, and ``rendered_on`` reads that line back for Doctor.
"""
# SPDX-License-Identifier: MIT

import os
import re
from dataclasses import dataclass
from pathlib import Path

DRM = Path("/sys/class/drm")
PCI_IDS = (Path("/usr/share/hwdata/pci.ids"), Path("/usr/share/misc/pci.ids"),
           Path("/usr/share/pci.ids"))

# The setting holding the chosen card's PCI address; absent or "auto" leaves
# the choice to the system.
SETTING = "gpu"
AUTO = "auto"

_VENDORS = {"10de": "NVIDIA", "8086": "Intel", "1002": "AMD", "1af4": "Virtio"}

# Integrated by construction: Intel's iGPUs, except the Arc discrete cards
# (DG2 and Battlemage, device IDs 0x56xx and 0xe2xx).
_INTEL_DISCRETE = re.compile(r"^(56|e2)", re.I)


@dataclass(frozen=True)
class Gpu:
    slot: str          # PCI address, "0000:01:00.0"
    vendor: str        # "10de"
    device: str        # "25a2"
    driver: str        # kernel driver: "nvidia", "i915", "xe", "amdgpu", …
    boot_vga: bool     # the card the firmware brought the display up on
    name: str          # what to call it in a window

    @property
    def nvidia(self):
        return self.driver == "nvidia"

    @property
    def integrated(self):
        """Intel's iGPUs; an AMD APU cannot be told apart from sysfs alone."""
        return (self.vendor == "8086"
                and not _INTEL_DISCRETE.match(self.device))


def _read(path):
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return ""


def _pci_names(vendor, device, pci_ids=None):
    """Vendor and device names from pci.ids, or ("", "")."""
    for candidate in ([Path(pci_ids)] if pci_ids else PCI_IDS):
        try:
            handle = open(candidate, encoding="utf-8", errors="replace")
        except OSError:
            continue
        vendor_name = ""
        with handle:
            for line in handle:
                if not line.strip() or line.startswith("#"):
                    continue
                if not line.startswith("\t"):
                    if vendor_name:
                        # Past our vendor's block: its device is not listed.
                        return vendor_name, ""
                    if line[:4].lower() == vendor:
                        vendor_name = line[4:].strip()
                    continue
                if vendor_name and not line.startswith("\t\t") \
                        and line[1:5].lower() == device:
                    return vendor_name, line[5:].strip()
        if vendor_name:
            return vendor_name, ""
    return "", ""


def _display_name(vendor, device, pci_ids=None):
    short = _VENDORS.get(vendor, "")
    vendor_name, device_name = _pci_names(vendor, device, pci_ids)
    # "GA107M [GeForce RTX 3050 Mobile]": the bracket is the marketing name.
    bracket = re.search(r"\[([^\]]+)\]", device_name)
    model = bracket.group(1) if bracket else device_name
    if model:
        return f"{short or vendor_name.split()[0]} {model}".strip()
    return f"{short or 'GPU'} graphics ({vendor}:{device})"


def list_gpus(drm_root=None, pci_ids=None):
    """Every PCI graphics card the kernel drives, boot display first."""
    root = Path(drm_root) if drm_root is not None else DRM
    found = {}
    try:
        cards = sorted(root.glob("card[0-9]*"))
    except OSError:
        return []
    for card in cards:
        if "-" in card.name:
            continue                     # a connector, card0-DP-1
        device = card / "device"
        vendor = _read(device / "vendor").lower().removeprefix("0x")
        model = _read(device / "device").lower().removeprefix("0x")
        if not vendor or not model:
            continue                     # simpledrm and other non-PCI nodes
        try:
            slot = os.path.basename(os.path.realpath(device))
            driver = os.path.basename(os.path.realpath(device / "driver"))
        except OSError:
            continue
        if slot in found or not re.match(r"^[0-9a-f]{4}:", slot, re.I):
            continue
        found[slot] = Gpu(
            slot=slot, vendor=vendor, device=model,
            driver=driver if (device / "driver").exists() else "",
            boot_vga=_read(device / "boot_vga") == "1",
            name=_display_name(vendor, model, pci_ids))
    return sorted(found.values(), key=lambda g: (not g.boot_vga, g.slot))


# Display-only drivers and boot framebuffers: a card node, but nothing the
# game could render on.
_NOT_RENDERERS = {"simpledrm", "simple-framebuffer", "efifb", "vc4-drm",
                  "apple-drm", "apple_dcp"}


def platform_gpus(drm_root=None):
    """The GPUs on no PCI bus (Apple silicon, a Raspberry Pi), for reports.

    list_gpus() leaves them out because a card is chosen by PCI address,
    but a report that says "none found" on such a machine is wrong: each
    one is named by the device tree's compatible string and its driver,
    e.g. "apple,agx-g15c (kernel driver asahi)".
    """
    root = Path(drm_root) if drm_root is not None else DRM
    try:
        cards = sorted(root.glob("card[0-9]*"))
    except OSError:
        return []
    found = []
    for card in cards:
        device = card / "device"
        if "-" in card.name or _read(device / "vendor"):
            continue                     # a connector, or a PCI card
        try:
            driver = os.path.basename(os.path.realpath(device / "driver"))
        except OSError:
            continue
        if not (device / "driver").exists() or driver in _NOT_RENDERERS:
            continue
        compatible = _read(device / "of_node" / "compatible").split("\0")[0]
        entry = (f"{compatible} (kernel driver {driver})" if compatible
                 else f"kernel driver {driver}")
        if entry not in found:
            found.append(entry)
    return found


def chosen_gpu(settings, gpus):
    """The card the settings pick, or None for the system's own choice."""
    slot = str((settings or {}).get(SETTING) or AUTO).strip()
    if slot == AUTO:
        return None
    return next((g for g in gpus if g.slot == slot), None)


def gpu_env(gpu):
    """The environment that puts Vulkan and OpenGL on ``gpu``."""
    env = {
        "MESA_VK_DEVICE_SELECT": f"{gpu.vendor}:{gpu.device}!",
        "DRI_PRIME": "pci-" + re.sub(r"[:.]", "_", gpu.slot),
    }
    if gpu.nvidia:
        env.update({
            "__NV_PRIME_RENDER_OFFLOAD": "1",
            "__VK_LAYER_NV_optimus": "NVIDIA_only",
            "__GLX_VENDOR_LIBRARY_NAME": "nvidia",
        })
    return env


# Set by a desktop's "Launch using Discrete Graphics Card" or by hand; a card
# chosen here replaces whatever they said.
GPU_ENV_KEYS = ("MESA_VK_DEVICE_SELECT", "DRI_PRIME", "__NV_PRIME_RENDER_OFFLOAD",
                "__VK_LAYER_NV_optimus", "__GLX_VENDOR_LIBRARY_NAME")


def apply_gpu_choice(env, settings, gpus=None):
    """Put the game on the card chosen in Settings; return that card.

    None, and ``env`` untouched, when the choice is the system's. A card that
    is no longer there (an eGPU unplugged) is the same as no choice, said
    once so a slow game is not a mystery.
    """
    gpus = list_gpus() if gpus is None else gpus
    slot = str((settings or {}).get(SETTING) or AUTO).strip()
    gpu = chosen_gpu(settings, gpus)
    if gpu is None:
        if slot != AUTO:
            from .log import warn
            warn(f"The graphics card chosen in Settings ({slot}) is not in "
                 "this computer any more; Minecraft starts on the system's "
                 "default one.")
        return None
    for key in GPU_ENV_KEYS:
        env.pop(key, None)
    env.update(gpu_env(gpu))
    return gpu


def hybrid_gpu_problem(settings, environ=None, gpus=None, renderer=None):
    """Advice for a laptop about to start the game on its integrated GPU.

    Only where that is what happens: on the legacy WineD3D renderer
    (``renderer`` "wined3d"), which draws through OpenGL on the card the
    display runs on. The default D3D12 path already takes a discrete card
    over an integrated one, so there is nothing to say there. Then only for
    the unambiguous cases, with nothing chosen in Settings and nothing asked
    for by the desktop either: the display runs on a card that is not
    NVIDIA's and an NVIDIA card with its own driver sits beside it (Intel or
    AMD laptops with a GeForce), or the display runs on an Intel iGPU beside
    an AMD or Intel Arc card.
    """
    if renderer != "wined3d":
        return None
    source = os.environ if environ is None else environ
    gpus = list_gpus() if gpus is None else gpus
    if chosen_gpu(settings, gpus) is not None or len(gpus) < 2:
        return None
    if any(str(source.get(key, "")).strip() for key in GPU_ENV_KEYS):
        return None
    boot, discrete = display_and_discrete(gpus)
    if discrete is None:
        return None
    return (f"This computer has two graphics cards, and the Legacy renderer "
            f"starts Minecraft on the one your desktop runs on: the "
            f"{boot.name}. Settings ▸ Advanced ▸ Graphics card puts it on the "
            f"{discrete.name} instead.")


def display_and_discrete(gpus):
    """The card the display runs on, and the faster one beside it, or None.

    Only the unambiguous pairs: a display on a card that is not NVIDIA's
    with an NVIDIA card beside it (Intel or AMD laptops with a GeForce), or
    a display on an Intel iGPU beside an AMD or Intel Arc card. An AMD APU
    cannot be told from a Radeon card in sysfs, so two AMD GPUs say nothing.
    """
    boot = next((g for g in gpus if g.boot_vga), None)
    if boot is None:
        return None, None
    others = [g for g in gpus if not g.boot_vga]
    discrete = None
    if not boot.nvidia:
        discrete = next((g for g in others if g.nvidia), None)
    if discrete is None and boot.integrated:
        discrete = next((g for g in others if not g.integrated
                         and g.driver in ("amdgpu", "xe", "i915")), None)
    return boot, discrete


# The Vulkan drivers that draw on the processor, by the name they give their
# device. Mesa's vendor id (0x10005) is not asked: a device named after the
# graphics card came with it, and its player was told that every frame had
# been drawn in software (#552).
_SOFTWARE_NAMES = ("llvmpipe", "lavapipe", "swiftshader")


def _software(name):
    lowered = name.lower()
    return any(word in lowered for word in _SOFTWARE_NAMES)


def last_render_problem(settings, logs_dir=None, gpus=None, rendered=None,
                        include_choice=True):
    """Advice when the last session drew on the slower card, or the CPU.

    Read from the engine's own record of the devices the game created
    (``rendered_on``), so it says what happened rather than what was meant
    to: "30 FPS where Windows makes far more" is often a game that never
    reached the graphics card it was bought for (#493). Three cases are
    worth a word. A session with no hardware device at all drew in software.
    A card chosen in Settings that the game did not use has no working
    Vulkan driver. And with the system's choice, a session that drew on the
    card the display runs on while a faster one sits beside it ran on the
    slower card. ``include_choice=False`` leaves the second case out, for
    a launch: the choice may have changed since the session the log tells.
    """
    devices = rendered_on(logs_dir) if rendered is None else rendered
    if not devices:
        return None
    gpus = list_gpus() if gpus is None else gpus
    hardware = [(name, ids) for name, ids in devices
                if not _software(name)]
    if not hardware:
        cards = ", ".join(g.name for g in gpus) or "this computer's card"
        return (f"Minecraft's last session drew every frame in software "
                f"({devices[0][0]}): no graphics card's Vulkan driver "
                f"reached the game, so the processor did the graphics card's "
                f"work, a few frames per second at best. Install the Vulkan "
                f"driver for {cards} (Mesa's Vulkan drivers, or the Vulkan "
                f"part of NVIDIA's driver), then play again.")
    used = {ids for _, ids in hardware}
    chosen = chosen_gpu(settings, gpus)
    if chosen is not None:
        if not include_choice or f"{chosen.vendor}:{chosen.device}" in used:
            return None
        driver = ("NVIDIA's driver with its Vulkan part (in the Flatpak, "
                  "the GL extension of the same version as the system's "
                  "driver)" if chosen.nvidia else "Mesa's Vulkan driver")
        return (f"Settings ▸ Advanced ▸ Graphics card names the "
                f"{chosen.name}, but Minecraft's last session rendered on "
                f"the {hardware[0][0]}: the game could not reach the chosen "
                f"card's Vulkan driver. Check that {driver} is installed, "
                f"then play again.")
    boot, discrete = display_and_discrete(gpus)
    if discrete is None:
        return None
    if (f"{discrete.vendor}:{discrete.device}" in used
            or f"{boot.vendor}:{boot.device}" not in used):
        return None
    return (f"Minecraft's last session rendered on the {boot.name}, the card "
            f"the display runs on, and not on the {discrete.name} beside it, "
            f"which is usually several times faster. Choose it in Settings ▸ "
            f"Advanced ▸ Graphics card.")


# The Vulkan loader's driver lists: VK_DRIVER_FILES and its older name
# replace the drivers it would find, VK_ADD_DRIVER_FILES adds to them. Each
# is a list of JSON manifests or folders of them, ":"-separated.
DRIVER_FILE_KEYS = ("VK_DRIVER_FILES", "VK_ICD_FILENAMES",
                    "VK_ADD_DRIVER_FILES")


def drop_missing_driver_files(env, exists=os.path.exists):
    """Take the Vulkan driver files that are not there out of ``env``.

    pressure-vessel imports the drivers these variables name, from where
    the launcher runs, and nothing else: an entry it cannot open is a
    driver the game does not get, and a list with none left gives it no
    Vulkan at all. Returns the entries taken out, by variable; a variable
    left with nothing is removed.
    """
    dropped = {}
    for key in DRIVER_FILE_KEYS:
        value = env.get(key)
        if value is None:
            continue
        entries = [entry for entry in str(value).split(":") if entry.strip()]
        missing = [entry for entry in entries if not exists(entry)]
        if not missing:
            continue
        dropped[key] = missing
        kept = [entry for entry in entries if entry not in missing]
        if kept:
            env[key] = ":".join(kept)
        else:
            env.pop(key, None)
    return dropped


def missing_driver_files_problem(dropped, flatpak=False):
    """What to tell the player about ``drop_missing_driver_files``."""
    if not dropped:
        return None
    names = "; ".join(f"{key}: {', '.join(entries)}"
                      for key, entries in dropped.items())
    where = (" Inside the Flatpak the system's graphics drivers are not at "
             "their usual place: they come from its GL extensions."
             if flatpak else "")
    return (f"Left out Vulkan driver files that do not exist here ({names})."
            f"{where} With them, Minecraft would start with no graphics "
            "driver and close. To choose the graphics card, use Settings ▸ "
            "Advanced ▸ Graphics card.")


# ---------------------------------------------------------------- after a launch

# The engine's winevulkan, at every vkCreateDevice, on its own debug channel:
#   0118:011c:trace:vkdevice:vkCreateDevice "NVIDIA GeForce RTX 4060",
#   vendor 0x10de, device 0x2882, driver 0x89b28100.
_RENDERED_ON = re.compile(
    rb'trace:vkdevice:[^ ]* "((?:[^"\\]|\\.)*)", vendor (0x[0-9a-f]+|0), '
    rb'device (0x[0-9a-f]+|0)', re.I)
# Device creation happens in a launch's first seconds.
_MAX_READ = 1 << 20


def rendered_on(logs_dir=None):
    """The graphics cards the last logged launch created a device on.

    A list of ``(name, "vendor:device")`` in order of first use, empty when
    no launch log says: none yet, or an engine that does not log it.
    """
    from .raytracing import launch_logs
    candidates = []
    for path in launch_logs(logs_dir):
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue
    for _, path in sorted(candidates, reverse=True):
        try:
            with path.open("rb") as handle:
                head = handle.read(_MAX_READ)
        except OSError:
            continue
        found = []
        for match in _RENDERED_ON.finditer(head):
            name = match.group(1).decode("utf-8", "replace")
            name = name.replace('\\"', '"').replace("\\\\", "\\")
            ids = "%04x:%04x" % (int(match.group(2), 16),
                                 int(match.group(3), 16))
            if (name, ids) not in found:
                found.append((name, ids))
        if found:
            return found
    return []


def rendered_on_summary(logs_dir=None, gpus=None):
    """Doctor's "rendered on" line: the card the game last drew with."""
    devices = rendered_on(logs_dir)
    if not devices:
        return ("unknown (play once with an engine that reports it, then "
                "run this again)")
    gpus = list_gpus() if gpus is None else gpus
    names = []
    for name, ids in devices:
        card = next((g for g in gpus if f"{g.vendor}:{g.device}" == ids),
                    None)
        role = ""
        if card is not None and len(gpus) > 1:
            role = (" — the integrated GPU" if card.integrated
                    else " — the card the display runs on" if card.boot_vga
                    else " — the discrete GPU")
        names.append(f"{name} [{ids}]{role}")
    return "; ".join(names)


# What the default renderer can draw on. Minecraft's Direct3D 12 goes to
# vkd3d-proton through DXVK's dxgi.dll, and DXVK 3.0 takes a Vulkan device
# only with Vulkan 1.3 and 256 bytes of push data
# (DxvkDeviceInfo::checkDeviceCompatibility). Mesa's Intel driver offered
# 128 bytes until Mesa 25.0 (MAX_PUSH_CONSTANTS_SIZE in
# src/intel/vulkan/anv_private.h), and the driver of Intel's Gen7 and Gen8
# chips still does, with no Vulkan 1.3 either. On a computer with nothing
# else, DXVK finds no adapter: the game's first CreateDXGIFactory fails and
# the next one crashes inside dxgi.dll, because DXVK's Singleton keeps a
# null instance after the first attempt threw and the factory reads its
# options through it -- a read of 0x20 at dxgi.dll+0x1584c2 in DXVK 3.0.1
# (#444, #449, #462).
INTEL_FULL_PUSH_DATA_MESA = (25, 0)

# Gen7, Gen7.5 and Gen8 by PCI ID, from Mesa's include/pci_ids: ivb, byt and
# hsw in crocus_pci_ids.h, bdw and chv in iris_pci_ids.h. Their Vulkan
# driver is hasvk (ANV before Mesa 22.3), which never got either.
INTEL_GEN7_GEN8 = frozenset((
    # Ivy Bridge
    "0152 0156 015a 0162 0166 016a "
    # Bay Trail
    "0155 0157 0f31 0f32 0f33 "
    # Haswell
    "0402 0406 040a 040b 040e 0412 0416 041a 041b 041e 0422 0426 042a 042b "
    "042e 0a02 0a06 0a0a 0a0b 0a0e 0a12 0a16 0a1a 0a1b 0a1e 0a22 0a26 0a2a "
    "0a2b 0a2e 0c02 0c06 0c0a 0c0b 0c0e 0c12 0c16 0c1a 0c1b 0c1e 0c22 0c26 "
    "0c2a 0c2b 0c2e 0d02 0d06 0d0a 0d0b 0d0e 0d12 0d16 0d1a 0d1b 0d1e 0d22 "
    "0d26 0d2a 0d2b 0d2e "
    # Broadwell
    "1602 1606 160a 160b 160d 160e 1612 1616 161a 161b 161d 161e 1622 1626 "
    "162a 162b 162d 162e "
    # Cherry View and Braswell
    "22b0 22b1 22b2 22b3").split())


# NVIDIA's own driver has Vulkan 1.3 from 510.47.03 on ("Added support for
# Vulkan 1.3" in its release notes). Kepler cards -- the GeForce 600 and 700
# series but the 750s, and the GT 710 to 740 -- never got that series: the
# 470 legacy series is their last, and its Vulkan stops at 1.2. DXVK 3.0
# then finds no adapter, and the game crashes in dxgi.dll exactly as on the
# old Intel chips above (#496: a GTX 760 on 470.256.02, in the Flatpak).
NVIDIA_VULKAN_13 = (510, 47)

# On nouveau, no version settles it, the chip does: no driver gives a
# Kepler Vulkan 1.3, which takes a memory model (vulkanMemoryModel) its
# hardware cannot provide, so Mesa's NVK stops at 1.2 there, and it drives
# no chip older than Kepler at all. NVIDIA numbers its PCI device IDs by
# generation: every display chip below 0x1340, the GM108 that opens
# Maxwell, is a Kepler or an older one (pci.ids, December 2026), and only
# the HD Audio functions of later cards share that range, which are no DRM
# cards (#524: a GeForce GT 645M, 10de:0fd9, on nouveau).
NVIDIA_FIRST_MAXWELL = 0x1340


def nvidia_before_maxwell(card):
    """Whether ``card`` is an NVIDIA chip older than Maxwell."""
    try:
        return (card.vendor == "10de"
                and int(card.device, 16) < NVIDIA_FIRST_MAXWELL)
    except ValueError:
        return False


def nvidia_release(version):
    """(major, minor) of an NVIDIA driver version such as "470.256.02"."""
    match = re.match(r"\s*(\d+)\.(\d+)", str(version or ""))
    return (int(match.group(1)), int(match.group(2))) if match else None


def nvidia_driver_version():
    """The version of NVIDIA's kernel module, which its Vulkan driver matches.

    Read from sysfs, never by loading the driver. Inside the Flatpak this is
    still the host's: the GL extension the sandbox gets has to match it.
    """
    from .report import nvidia_driver_version as version
    return version()


def mesa_release(version):
    """(major, minor) of a Mesa version such as "23.2.1-1ubuntu3", or None."""
    match = re.match(r"\s*(\d+)\.(\d+)", str(version or ""))
    return (int(match.group(1)), int(match.group(2))) if match else None


def game_mesa_version():
    """The version of the Mesa whose Vulkan drivers the game gets.

    Read from files and the package manager, never by loading Mesa (see
    bol.report.mesa_version). Inside the Flatpak that is the runtime's GL
    extension, whatever the host has: pressure-vessel imports the drivers of
    the system it runs on.
    """
    from .report import mesa_version
    if os.path.exists("/.flatpak-info"):
        return mesa_version(lib_dirs=(
            "/usr/lib/x86_64-linux-gnu/GL/default/lib",
            "/usr/lib/aarch64-linux-gnu/GL/default/lib"))
    return mesa_version()


def dxvk_refusal(settings=None, gpus=None, mesa=None, nvidia=None):
    """Why DXVK can use none of the cards the game would see, or None.

    Judged only where sysfs and the driver's version settle it: every card
    the game sees is either Intel's, a Gen7 or Gen8 chip or one on a Mesa
    older than 25.0, NVIDIA's on its own driver older than 510.47.03, or an
    NVIDIA chip older than Maxwell on nouveau. A card of any other kind, or
    a version that cannot be read, answers None, and the default renderer
    is tried as before. A card chosen in Settings is the only one the game
    sees. ``mesa`` and ``nvidia`` return the drivers' versions, for tests.
    """
    cards = list_gpus() if gpus is None else list(gpus)
    chosen = chosen_gpu(settings, cards)
    if chosen is not None:
        cards = [chosen]
    if not cards:
        return None
    intel = [card for card in cards if card.vendor == "8086"]
    old_nvidia = [card for card in cards if card.nvidia]
    old_chips = [card for card in cards if card.driver == "nouveau"
                 and nvidia_before_maxwell(card)]
    if len(intel) + len(old_nvidia) + len(old_chips) != len(cards):
        return None
    reasons = []
    if old_chips:
        names = " and ".join(dict.fromkeys(card.name for card in old_chips))
        reasons.append(
            f"the {names} is an NVIDIA chip older than Maxwell, and no "
            "driver gives such a chip the Vulkan 1.3 DXVK needs (nouveau's "
            "Vulkan stops at 1.2 on a Kepler, such as most GeForce 600 and "
            "700 cards, and does not drive older chips at all)")
    if old_nvidia:
        version = (nvidia or nvidia_driver_version)()
        release = nvidia_release(version)
        if release is None or release >= NVIDIA_VULKAN_13:
            return None
        names = " and ".join(dict.fromkeys(card.name for card in old_nvidia))
        shown = re.match(r"\s*(\d+(?:\.\d+)*)", str(version)).group(1)
        reasons.append(
            f"NVIDIA's driver {shown} gives the {names} no Vulkan 1.3, which "
            "DXVK needs: NVIDIA's driver has it from 510.47.03 on, and the "
            "470 series is the last one for Kepler cards such as the GeForce "
            "GTX 600 and 700")
    if intel:
        reason = _intel_dxvk_refusal(intel, mesa)
        if reason is None:
            return None
        reasons.append(reason)
    return "; ".join(reasons)


def _intel_dxvk_refusal(cards, mesa=None):
    """Why DXVK can use none of these Intel cards, or None."""
    newer = [card for card in cards if card.device not in INTEL_GEN7_GEN8]
    names = " and ".join(dict.fromkeys(card.name for card in cards))
    if not newer:
        return (f"the {names} has no Vulkan driver with Vulkan 1.3 and 256 "
                "bytes of push data, which DXVK needs: Intel's Vulkan driver "
                "for its Gen7 and Gen8 graphics never had either")
    version = (mesa or game_mesa_version)()
    release = mesa_release(version)
    if release is None or release >= INTEL_FULL_PUSH_DATA_MESA:
        return None
    # "23.2.1", not the package's "23.2.1-1ubuntu3.1~22.04.2".
    shown = re.match(r"\s*(\d+\.\d+(?:\.\d+)?)", str(version)).group(1)
    return (f"Mesa {shown} gives the {names} 128 bytes of push data, and "
            "DXVK needs 256, which Intel's Vulkan driver has from Mesa 25.0 "
            "on")


# Where Minecraft draws with Direct3D 11. Its BgfxContext asks
# D3D12CreateDevice for feature levels 12_1, 12_0, 11_1 and 11_0 in turn,
# reads D3D12_FEATURE_FEATURE_LEVELS back, and below 12_0 drops Direct3D 12
# for Direct3D 11 (1.26.70.3). vkd3d-proton offers 12_0 only with tiled
# resources tier 2, which takes sparse residency, and Mesa's Intel Vulkan
# driver has no sparse before Gen12 (no TR-TT on i915). There every refused
# level costs a whole Vulkan device: six of them, then Direct3D 11 (#482).
#
# That is also what these chips get on Windows: the game wants Intel's
# driver 31.0.101.3430 for Direct3D 12 (MCPE-166351), and the last one for
# them is 31.0.101.2145. 3.0.3 kept them on Direct3D 12 with the driver's
# fake_sparse option, which the game never gets on Windows, and a picture
# that went black and stayed black was reported the next day (#548; the link
# is not proven). The launcher no longer sets it; a player still can, in the
# custom environment.

# Gen9, Gen9.5 and Gen11 by PCI ID, from Mesa's include/pci_ids/
# iris_pci_ids.h: skl, bxt, kbl, glk, cfl, icl and ehl.
INTEL_GEN9_GEN11 = frozenset((
    # Skylake
    "1902 1906 190a 190b 190e 1912 1913 1915 1916 1917 191a 191b 191d 191e "
    "1921 1923 1926 1927 192a 192b 192d 1932 193a 193b 193d "
    # Apollo Lake and Broxton
    "0a84 1a84 1a85 5a84 5a85 "
    # Kaby Lake and Amber Lake
    "5902 5906 5908 590a 590b 590e 5912 5913 5915 5916 5917 591a 591b 591c "
    "591d 591e 5921 5923 5926 5927 593b 87c0 "
    # Gemini Lake
    "3184 3185 "
    # Coffee Lake, Whiskey Lake, Comet Lake and Amber Lake
    "3e90 3e91 3e92 3e93 3e94 3e96 3e98 3e99 3e9a 3e9b 3e9c 3ea0 3ea1 3ea2 "
    "3ea3 3ea4 3ea5 3ea6 3ea7 3ea8 3ea9 87ca 9b21 9b41 9ba0 9ba2 9ba4 9ba5 "
    "9ba8 9baa 9bab 9bac 9bc0 9bc2 9bc4 9bc5 9bc6 9bc8 9bca 9bcb 9bcc 9be6 "
    "9bf6 "
    # Ice Lake
    "8a50 8a51 8a52 8a53 8a54 8a56 8a57 8a58 8a59 8a5a 8a5b 8a5c 8a5d 8a71 "
    # Elkhart Lake and Jasper Lake
    "4541 4551 4555 4557 4570 4571 4e51 4e55 4e57 4e61 4e71").split())


def intel_without_sparse(settings=None, gpus=None):
    """The Intel cards without sparse that Minecraft would draw on, or None.

    Only when every card the game sees is a Gen9 to Gen11 chip: beside any
    other card, the game's Direct3D 12 goes to that one. A card chosen in
    Settings is the only one the game sees.
    """
    cards = list_gpus() if gpus is None else list(gpus)
    chosen = chosen_gpu(settings, cards)
    if chosen is not None:
        cards = [chosen]
    if not cards or any(card.vendor != "8086"
                        or card.device not in INTEL_GEN9_GEN11
                        for card in cards):
        return None
    return " and ".join(dict.fromkeys(card.name for card in cards))
