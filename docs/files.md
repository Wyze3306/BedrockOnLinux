# Where the launcher keeps its files

Everything BedrockOnLinux keeps is in one folder, the data folder: its
settings, its logs, the engine, the Minecraft versions it downloaded, and the
game's own data with your worlds. Two things are outside it: a download cache
of the old UWP versions (see [Uninstall](#uninstall)), and what Java Edition
keeps, its worlds included, which is Mojang's launcher's own folder,
`~/.minecraft` (in the Flatpak,
`~/.var/app/io.github.wyze3306.BedrockOnLinux/.minecraft`). Every profile of
this launcher opens the same one.

| Installed as | Data folder |
|---|---|
| AppImage, `.deb`, `.rpm`, `.pyz`, Nix, git | `~/.local/share/bedrock-on-linux` (`$XDG_DATA_HOME/bedrock-on-linux` when `XDG_DATA_HOME` is set) |
| Flatpak | `~/.var/app/io.github.wyze3306.BedrockOnLinux/data/bedrock-on-linux` |

**Settings ▸ Advanced ▸ Storage** shows where it is now, with buttons to copy
the path, open the folder, move it somewhere else (**Browse…**) and put it back
(**Reset**). **Settings ▸ Tools ▸ Open logs folder** opens its `logs` folder.
`bedrock-on-linux doctor` prints it too, on its first line, `data folder`.

## No folder in `~/.config`

The launcher writes nothing in `~/.config` until the data folder is moved.
Moving it in Settings ▸ Advanced ▸ Storage writes where it went to
`~/.config/bedrock-on-linux/install_location` (`$XDG_CONFIG_HOME` when it is
set; in the Flatpak,
`~/.var/app/io.github.wyze3306.BedrockOnLinux/config/bedrock-on-linux/install_location`),
so that the next start finds it. **Reset** deletes that file again.

`BOL_HOME=<folder>` in the environment overrides both for one run: the
launcher then uses that folder, and Storage cannot move it.

## What is in the data folder

| Path | What it is |
|---|---|
| `settings.json` | The launcher's settings |
| `logs/` | `minecraft.log`, `proton.log` and the other logs a report attaches |
| `compatdata/pfx/` | The game's Windows environment. Your worlds are in `drive_c/users/steamuser/AppData/Roaming/Minecraft Bedrock/Users/*/games/com.mojang/minecraftWorlds` |
| `backups/` | Copies of your worlds and game settings, made before the launcher changes them (a restore, the first copy into Preview) |
| `games/` | The Minecraft versions it downloaded |
| `proton/` | The engine that runs the game |
| `java-launcher/` | Mojang's launcher for Java Edition, where the computer has none of its own |
| `profiles/` | The isolated profiles, each a data folder of its own |
| `wine-uwp-prefix/` | The Windows environment of the old UWP versions |
| `msa/`, `xodus-home/`, `xbl-xodus-home/`, `winegdk-preauth/` | Your Microsoft and Xbox sign-ins. Never share these folders |
| `run/store-*/` | While Minecraft Dungeons or Dungeons II runs, its questions to the Store and the answers, licence tokens among them: never share it. Removed when the game closes |
| `cache/`, `umu/`, `xodus/`, and the rest | Downloads and caches the launcher fetches again when they are missing |

## Uninstall

Copy your worlds first if you want to keep them (the `minecraftWorlds` folder
above), and remove the shortcuts you made on the Shortcuts page. Then delete the
data folder, and `~/.config/bedrock-on-linux` if you had moved it. Shortcuts
left behind are `bedrock-on-linux-shortcut-*.desktop`, in
`~/.local/share/applications` and on your desktop. If you played the old UWP
versions, `~/.cache/wine-uwp` holds the Windows symbol files their setup
downloaded (`$XDG_CACHE_HOME/wine-uwp` when it is set): delete it too.
`~/.minecraft` holds your Java Edition worlds, and any other launcher of Java
Edition uses it as well: leave it if you still play.

For the Flatpak, `flatpak uninstall --delete-data
io.github.wyze3306.BedrockOnLinux` removes the app with its data folder, and
the Java Edition worlds played in it.
