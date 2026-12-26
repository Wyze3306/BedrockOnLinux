# Playing on ARM computers (Apple silicon, Snapdragon, Raspberry Pi 5)

Minecraft for Windows only exists for x86-64, so on ARM the game always runs
through an x86-64 emulator, and so does Wine without the ARM engine below. The
launcher itself runs natively: start it from a checkout with
`git clone https://github.com/Wyze3306/BedrockOnLinux` and
`./BedrockOnLinux/bedrock-on-linux`. The game is not confirmed on a Raspberry
Pi 5: on one with Debian 13, Box64 could not start Wine.

- **Apple silicon with Fedora Asahi Remix:** install muvm and FEX-Emu
  (`sudo dnf install muvm fex-emu`). Asahi's kernel uses 16 KiB memory pages,
  which Wine cannot run on, so the launcher starts itself inside a muvm
  microVM with 4 KiB pages, the way Steam does there. Nothing else to set up.
- **Other ARM systems:** the ARM engine needs no emulator installed. The x86-64
  engine, used where the ARM one cannot run, needs
  [FEX-Emu](https://fex-emu.com) with its x86-64 RootFS, or Box64, registered
  with the kernel (binfmt_misc).

`bedrock-on-linux doctor` shows on its `cpu` line which emulator is used.

**ARM engine (experimental).** ARM computers with 4 KiB pages (Apple silicon
counts, inside muvm) have a second game engine: Wine, the graphics and the GPU
driver run as native ARM code, and FEX-Emu, carried inside the engine,
translates only the game. It needs glibc 2.41 or newer (Debian 13, Ubuntu
25.04, Fedora 42). Settings ▸ Advanced ▸ ARM engine is on Automatic, which
takes the ARM engine for a new setup and keeps the x86-64 engine for a setup
that engine already made; either one can be chosen there instead. If the ARM
engine cannot be installed or cannot create the Wine prefix, the x86-64 engine
is used instead. `BOL_ENGINE_ARCH=arm64ec` or `x86_64` picks one for a single
run, and the `engine` line of `doctor` says which one runs. The Microsoft
sign-in and the game download run as native ARM programs whichever engine is
chosen.
