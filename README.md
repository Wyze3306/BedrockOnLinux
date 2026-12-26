<div align="center">

# 🟩 BedrockOnLinux

**Minecraft Bedrock for Windows, running on Linux, with real Xbox sign-in,
Friends, servers and Realms.**

[![Download](https://img.shields.io/github/v/release/Wyze3306/BedrockOnLinux?style=for-the-badge&logo=github&logoColor=white&label=Download&color=2ea043)](https://github.com/Wyze3306/BedrockOnLinux/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Wyze3306/BedrockOnLinux/total?style=for-the-badge&logo=github&logoColor=white&label=Downloads&color=444d56)](https://github.com/Wyze3306/BedrockOnLinux/releases)
[![Website](https://img.shields.io/badge/Website-0b7285?style=for-the-badge&logo=googlechrome&logoColor=white)](https://wyze3306.github.io/BedrockOnLinux/)
[![Discord](https://img.shields.io/badge/Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/5YJq54Yhbu)
[![License](https://img.shields.io/badge/License-MIT-6e7781?style=for-the-badge&logo=opensourceinitiative&logoColor=white)](LICENSE)

![Ubuntu](https://img.shields.io/badge/Ubuntu-E95420?style=flat-square&logo=ubuntu&logoColor=white)
![Debian](https://img.shields.io/badge/Debian-A81D33?style=flat-square&logo=debian&logoColor=white)
![Linux Mint](https://img.shields.io/badge/Mint%20%2F%20LMDE-87CF3E?style=flat-square&logo=linuxmint&logoColor=white)
![Fedora](https://img.shields.io/badge/Fedora-51A2DA?style=flat-square&logo=fedora&logoColor=white)
![Arch](https://img.shields.io/badge/Arch-1793D1?style=flat-square&logo=archlinux&logoColor=white)
![openSUSE](https://img.shields.io/badge/openSUSE-73BA25?style=flat-square&logo=opensuse&logoColor=white)
![Steam Deck](https://img.shields.io/badge/Steam%20Deck-1A9FFF?style=flat-square&logo=steamdeck&logoColor=white)
![NixOS](https://img.shields.io/badge/NixOS-5277C3?style=flat-square&logo=nixos&logoColor=white)

[![Get it on FlatPark](https://flatpark.org/badges/get-it-on-flatpark.svg)](https://flatpark.org/apps/io.github.wyze3306.BedrockOnLinux)

![BedrockOnLinux launcher](screenshot.png)

</div>

## What it is

BedrockOnLinux plays Minecraft Bedrock (the Windows version) on Linux. You sign
in with the Microsoft account that owns the game, press **PLAY**, and the
launcher downloads Minecraft from Microsoft and sets everything up. No Windows,
nothing to compile.

- **Online like on Windows:** Xbox sign-in, friends, servers, Realms,
  Marketplace and achievements.
- **Any version** of Minecraft and Minecraft Preview, plus Education, Dungeons,
  Dungeons II, Legends and the old UWP versions.
- **Add-ons, maps and texture packs** from MCPEDL and CurseForge in one click,
  and LeviLamina mods.
- **Mouse, keyboard and controller**, so it works on a Steam Deck.

## Install

Download the file for your system from the
[latest release](https://github.com/Wyze3306/BedrockOnLinux/releases/latest).

| Format | For | Install |
|---|---|---|
| AppImage | Any distribution, Steam Deck | `chmod +x BedrockOnLinux-*-x86_64.AppImage`, then run it |
| `.deb` | Debian, Ubuntu, Mint | `sudo apt install ./bedrock-on-linux_*_amd64.deb` |
| `.rpm` | Fedora, Nobara | `sudo dnf install ./bedrock-on-linux-*.x86_64.rpm` |
| Flatpak | Bazzite and other atomic systems | `flatpak install --user ./BedrockOnLinux-*-x86_64.flatpak` |
| Nix | NixOS | `nix run github:Wyze3306/BedrockOnLinux` |

On a system with Flatpak, you can also install it from
[FlatPark](https://flatpark.org/apps/io.github.wyze3306.BedrockOnLinux) and
update it with `flatpak update`, like your other apps:

```bash
flatpak remote-add --user --if-not-exists flatpark https://dl.flatpark.org/flatpark.flatpakrepo
flatpak install --user flatpark io.github.wyze3306.BedrockOnLinux
```

If you installed the `.flatpak` file before, remove it first with
`flatpak uninstall --user io.github.wyze3306.BedrockOnLinux`: your worlds and
settings stay.

The launcher tells you when a new version is out. The AppImage, `.deb` and
`.rpm` update in one click; for the `.flatpak` file, install the new file the
same way.

## Play

1. Open **BedrockOnLinux** and sign in with the Microsoft account that owns
   Minecraft.
2. Pick a version and press **PLAY**. The first start downloads the game, so it
   takes a few minutes.

Tips:

- The **Shortcuts** tab adds Minecraft to your app menu or to Steam (the way to
  go on a Steam Deck).
- The game needs internet to start, even alone: Microsoft hands out its key at
  each start.

## What you need

- A 64-bit Linux PC with a graphics card that supports Vulkan.
- A Microsoft account that owns Minecraft.
- About 8 GB of free disk space.

ARM computers (Apple silicon, Snapdragon, Raspberry Pi 5) work through an
x86-64 emulator: see [`docs/ARM.md`](docs/ARM.md).

## If something goes wrong

- `bedrock-on-linux doctor` checks your system and says what is wrong.
- `bedrock-on-linux repair` rebuilds the game's Windows environment without
  touching your worlds.
- **Report** (at the bottom of the menu) sends the logs to us, with your
  personal details removed. It shows you everything before sending.

Or ask on [Discord](https://discord.gg/5YJq54Yhbu).

## Privacy

No telemetry, ever. The launcher asks before it checks for updates. The full
list of what it connects to is in [`docs/network.md`](docs/network.md).

## Uninstall

Copy your worlds first if you want to keep them:
`~/.local/share/bedrock-on-linux/compatdata/pfx/drive_c/users/steamuser/AppData/Roaming/Minecraft Bedrock`.
Then delete `~/.local/share/bedrock-on-linux`, or the folder you moved it to
in Settings ▸ Advanced ▸ Storage. `~/.config/bedrock-on-linux` exists only
when you moved it: delete it too. For the Flatpak:
`flatpak uninstall --delete-data io.github.wyze3306.BedrockOnLinux`. Every
file the launcher keeps is listed in [`docs/files.md`](docs/files.md).

## Sponsors

BedrockOnLinux is free and stays free. If it saved you a reboot into Windows,
you can [sponsor it](https://github.com/sponsors/Wyze3306), from $1. Every
sponsor shows up here and on the [website](https://wyze3306.github.io/BedrockOnLinux/#sponsors).

<!-- sponsors:start -->
*No sponsors yet. [Be the first!](https://github.com/sponsors/Wyze3306) 💚*
<!-- sponsors:end -->

## Legal

BedrockOnLinux ships no Minecraft files: the game comes from Microsoft, under
your own licence, so you need to own Minecraft. MIT licensed
([`LICENSE`](LICENSE)). Not affiliated with Mojang or Microsoft. How it is
built: [`docs/BUILD.md`](docs/BUILD.md).

Thanks to the projects BedrockOnLinux is built on:

- [Xodus](https://github.com/xodus-gaming/xodus), which downloads Minecraft
  from Microsoft with your account.
- [WineGDK](https://github.com/Weather-OS/WineGDK) and
  [GDK-Proton](https://github.com/Weather-OS/GDK-Proton) by Weather-OS, the
  Wine that runs the game, on top of [Wine](https://www.winehq.org),
  [Proton](https://github.com/ValveSoftware/Proton) and
  [umu-launcher](https://github.com/Open-Wine-Components/umu-launcher).
- [vkd3d-proton](https://github.com/HansKristian-Work/vkd3d-proton) and
  [DXVK](https://github.com/doitsujin/dxvk) for the graphics.
- [wine-uwp](https://github.com/designgears/wine-uwp) for the old UWP
  versions, [LeviLamina](https://github.com/LiteLDev/LeviLamina) for mods, and
  [FEX-Emu](https://github.com/FEX-Emu/FEX) and
  [muvm](https://github.com/AsahiLinux/muvm) for ARM computers.
- [GdkLinks](https://github.com/MinecraftBedrockArchiver/GdkLinks),
  [mc-w10-versiondb](https://github.com/MCMrARM/mc-w10-versiondb) and
  ddf8196's [fork of it](https://github.com/ddf8196/mc-w10-versiondb-auto-update)
  for the lists of Minecraft versions.
- [GaGaDown](https://github.com/shuakami/gagadown) for inspiring the
  multi-segment work-stealing downloader and local network proxy detection.
- [Pixel Icon Library](https://github.com/hackernoon/pixel-icon-library) by
  HackerNoon for the pixel Steam icon.
