# Playing on ARM computers (Apple silicon, Snapdragon, Raspberry Pi 5)

Minecraft for Windows only exists for x86-64, so on ARM the game and Wine run
through an x86-64 emulator. The launcher itself runs natively: start it from a
checkout with `git clone https://github.com/Wyze3306/BedrockOnLinux` and
`./BedrockOnLinux/bedrock-on-linux`.

- **Apple silicon with Fedora Asahi Remix:** install muvm and FEX-Emu
  (`sudo dnf install muvm fex-emu`). Asahi's kernel uses 16 KiB memory pages,
  which Wine cannot run on, so the launcher starts itself inside a muvm
  microVM with 4 KiB pages, the way Steam does there. Nothing else to set up.
- **Other ARM systems:** install [FEX-Emu](https://fex-emu.com) with its
  x86-64 RootFS, or Box64, registered with the kernel (binfmt_misc).

`bedrock-on-linux doctor` shows on its `cpu` line which emulator is used.

**ARM engine (experimental).** Once a build of it is published, Settings ▸
Advanced ▸ ARM engine offers a second game engine on ARM computers with 4 KiB
pages (Apple silicon counts, inside muvm). Wine, the graphics and the GPU
driver then run as native ARM code, and FEX-Emu, carried inside the engine,
translates only the game. It is off by default and needs glibc 2.41 or newer
(Debian 13, Ubuntu 25.04, Fedora 42). If it cannot start, the usual engine is
used instead. `BOL_ENGINE_ARCH=arm64ec` or `x86_64` picks one for a single run,
and the `engine` line of `doctor` says which one runs. The Microsoft sign-in
and the game download run as native ARM programs whichever engine is chosen,
so with the ARM engine no x86-64 emulator has to be registered with the
kernel.
