# Changelog

## Unreleased

### Fixed

- **`update` no longer says "up to date" when GitHub refused to answer.**
  GitHub allows each address a number of questions an hour, and past it the
  command took an old answer, or none, for good news. The launcher now asks
  GitHub's releases page instead, and says so when that fails too.
- **Mojang's Java launcher no longer draws its windows with the graphics card
  (#601).** On some computers its sign-in window opened empty and went away.
  Its Flathub package starts it this way for that reason, and ours now does
  too, whatever the package. The game itself keeps the graphics card.
- **The log of a Microsoft sign-in keeps what the window did (#603).** On a
  distribution whose font files are newer than the window's own fontconfig,
  dozens of warnings about fonts pushed everything else out of a report.

## 3.0.5 — 2026-12-29

The engine is rebuilt (native35, arm64ec-native5) with fixes for games that
closed, keys that did nothing, a black window and yellow lines, and with more
frames where the GPU cannot keep up. Minecraft Dungeons and Dungeons II get
through their sign-in. The Servers page reads like Minecraft's own, with
players and pictures, and Microsoft's events are back on it. The mouse is
quicker with vsync off, the settings are shorter to read, and a first start
or a download gets through a connection that drops.

### Added

- **You choose the yellow text next to the Minecraft logo (#559).** Settings ▸
  General ▸ In the game offers the Linux jokes, Minecraft's own lines, or
  none. The launcher follows at once, and the game's title screen at the next
  PLAY. Minecraft Preview writes its own there and keeps it.

### Changed

- **The pages of the other games go straight to the point (#559).** The card
  under PLAY that joked about each game is gone from Java Edition, Dungeons,
  Dungeons II, Legends, Education and Bedrock UWP: its buttons were the tabs at
  the top of the page over again.
- **Steam or the Microsoft Store is picked beside PLAY (#576).** For Dungeons,
  Dungeons II and Legends, the list beside PLAY offers both copies. It replaces
  the "Launch through Steam" switch, and a choice already made is kept.
- **KILL says that it is stopping the game (#578).** The button reads
  "STOPPING…" and the window no longer freezes while Wine ends, nor with
  "Force stop Minecraft" in Settings ▸ Tools. KILL can be pressed again after
  ten seconds, or at once when nothing was running yet.
- **Small things in the window.** The lists beside PLAY fade in (#575), the
  titles of the other games lost a colon that did not belong there (#571), and
  Education's picture no longer shows a second logo (#577).
- **Settings are shorter to read (#559).** The long explanations of the engine,
  the controller, the accounts, the storage, BetterRTX, the updates and the
  proxy are behind a "?" beside each title. It opens with the pointer resting
  on it, a click or a tap, and with the keyboard or a controller too, which
  could not reach the ones there were.
- **Bedrock Editor opens from the Bedrock Edition page (#559).** Its button is
  beside the version it starts, and no longer in Settings ▸ Tools.
- **The packages say what the launcher is not (#559).** Their descriptions
  state that it is not an official Minecraft product, nor approved by or
  associated with Mojang or Microsoft.
- **The package that signs in to Xbox Live is up to date.** cryptography goes
  from 43.0.3 to 51.0.1 in the AppImage and in what the portable launcher
  fetches, and from 49.0.0 in the Flatpak, with the security fixes made since.
  The AppImage's list of trusted certificates is the current one too. The
  same old distributions are supported, and the sign-in made before the
  update is kept.
- **The Windows programs the launcher carries can be checked (#560).** Four
  small ones are in the repository already built, and nothing said where they
  came from. GitHub now builds them again from their sources on every change
  and before every package, and stops if one byte differs. docs/BUILD.md says
  what each is for and how to do the same check at home. The Nix flake builds
  its own from the sources.
- **The Servers page reads like Minecraft's own.** BedrockOnLinux's partner is
  in the game's big banner, over a landscape of its own that fills the page
  behind it. Your servers follow, then Microsoft's page as it is, then the most
  played servers in your language and one list of all the others. The rows by
  category are gone: the "Game mode" list above does the same. A server's page
  shows its whole description, where Minecraft 1.26.71 cut it after a line.
- **Far more servers show their players.** Since Minecraft 1.26.60 a server may
  no longer answer the ping the launcher counted with. It is now asked the way
  the game asks: 468 servers out of 660 gave their players on the day of the
  change, where the ping alone found about a hundred. The count is on the
  server's own page too, at the place where Microsoft's servers have it, with
  its icon.
- **Every server has a picture, and none is cut.** A square logo lost its top
  and bottom in the wide cards: it is whole now, over its own colours. A server
  without any picture has its name in Minecraft's letters over one of the
  game's landscapes. They are fetched while the launcher is open, so the first
  PLAY has them.
- **Linesia's page is that of today.** KitMap, the Warzone, The Frost Keep and
  KitFFA, with its current logo and pictures. Its text is in English in every
  language, like the other servers'.
- **Less mouse delay with vsync off (#150, #202).** A game with vsync off and
  *Max Framerate* on Unlimited was held at the display's rate, so that its
  menu does not take the whole graphics card. It cost what those two settings
  are chosen for: on a 60 Hz display, 113 ms from the mouse to the screen
  against 42 with no cap at all. The cap is 240 FPS now, or just above to fit
  the display; a test loop as light as a menu shows its input after 12 ms
  instead of 37. A machine that cannot reach the display's rate sees no
  difference, and vsync on, Minecraft's default, is as it was.
  `BOL_FRAME_RATE` still sets any other rate.
- **Linesia is on Minecraft's own Servers page too.** With the BedrockOnLinux
  server browser switched off, a player whose game has the newer Servers page
  saw no partner at all: only the older list had it. Its banner now stands
  above Microsoft's page, where nothing is moved, changed or left out.

### Fixed

- **Microsoft's events are back on the Servers page (#581).** The page
  the launcher fills left out everything Microsoft puts there, the banner of
  Snowball Showdown included, and with it the way into the event. The banner
  and Microsoft's own lists of servers are kept now, and the search finds what
  they hold.
- **PLAY no longer stops a game that is being played with "Keep the mouse inside
  the window".** That option puts the game in a window of Wine's, which the
  launcher did not take for the game's. PLAY in a launcher opened again, or a
  shortcut that opens the launcher, found no window after two minutes of play
  and ended the game to start it again. It brings the window to the front now.
  On the Profiles page, Hide and Show work with that option, and Close asks the
  game before it is ended, as without it.
- **A game hidden in fullscreen comes back in fullscreen.** Show on the Profiles
  page left it to the desktop, which gives such a window back in a frame or
  under its panels.
- **The Servers tab opens on the server it lists first.** Linesia is at the top
  of the list, but the pane beside it showed one of Microsoft's partners, and
  PLAY joined that one. A server of the player's own with "Linesia" in its name
  could take its place too. "My servers" no longer goes back to the first
  server of the list after another was picked.
- **A server joined from the Servers page is the one that was pressed.** With
  the game's safety warning turned off, the join left before the game had that
  server's details.
- **The first start gets through an unsteady connection (#586).** What was
  already downloaded of the container Wine runs in could be lost when the
  connection dropped, or when it took more than half an hour. The launcher now
  goes on from it, waits up to three minutes for the network to come back, and
  says what stopped the download instead of blaming the Wine prefix.
- **PLAY waits for a connection that drops before umu-launcher is there
  (#549).** This small program starts the game, and its download gave up after
  half a minute without a network. It is waited for up to three minutes, like
  the container above.
- **The first-start question stays over the launcher (#590).** With several
  screens it could open on another one than the launcher, which then took no
  click with nothing in sight to say why. It now follows the launcher's window,
  and so do the launcher's message boxes.
- **The launcher no longer closes by itself after a few of its boxes.** Each
  box asks Qt which screen it is on, and with the version of Qt in the
  packages, two of them cleaned up at the same moment could take that screen
  away: the launcher crashed as it opened its next window.
- **The Microsoft sign-in no longer waits behind a proxy that leads nowhere
  (#584).** One the launcher found by itself on this computer is left out when
  it does not reach Microsoft and the direct connection does. PLAY leaves it
  out as well, where the game could only start offline.
- **The launcher's own requests to Xbox Live take the proxy it found (#584).**
  They could go on without it, or through one already left out or turned off,
  until the launcher was started again.
- **A proxy the launcher found is not taken for yours after a restart (#584).**
  After an update, or a change of language or profile, it stayed in use even
  when it led nowhere, and turning the setting off did not remove it.
- **A connection that drops for a second or two as you press PLAY no longer
  means playing offline (#516).** The first request to Microsoft was sent only
  once. It is sent again two seconds later when it did not get through. Whether
  that is what happened in #516 is not known.
- **Achievements of a session are kept when the next one starts at once
  (#225).** Pressing PLAY again while the last reports were still on their way
  to Xbox Live erased them if they then failed. So did a session played with
  another account. They wait for up to a week now.
- **The log no longer says that nothing was unlocked without having looked
  (#225).** "No new achievement" was also written when Xbox Live could not be
  asked.
- **A sign-in window that stays blank is opened again (#585).** On X11, when
  its page has loaded and nothing of it shows, the window comes back with
  WebKitGTK's own renderer. The sign-in logs say which renderer was used.
- **A Wayland desktop without XWayland gets a Wayland game window by itself
  (#592).** Wine already drew the game through Wayland there, but the launcher
  set it up for XWayland and asked to install it at every launch.
- **A, S and D walk without holding Ctrl on Wayland (#591, #592).** Plasma 6.7
  and newer took those keys to offer accented letters, as in a text field. Not
  tried on such a desktop yet.
- **Left Ctrl works while the desktop uses it to show the pointer (#504).**
  With *Show position of pointer when the Control key is pressed* on in
  Cinnamon, or *Locate Pointer* in GNOME, on X11, the game never saw Left Ctrl
  pressed: Ctrl+C, Ctrl+V and Ctrl+A did nothing in the chat. It is told of
  the key now, and PLAY warns of the option only with an engine that still
  loses it. Tried with a test program under Cinnamon's window manager, not in
  the game itself.
- **A report from the Flatpak no longer says OK about what it cannot read
  (#497, #504).** The desktop's settings are out of its reach, so `doctor` and
  problem reports now say that KDE's option that keeps the middle button, and
  Cinnamon's or GNOME's that keeps Left Ctrl, were not checked.
- **Minecraft Dungeons shows its Microsoft sign-in page.** The game started,
  then stopped at a black window: the page is drawn by a second program of the
  game's, which is encrypted on disk like the first, and Wine could not start
  it. It takes the copy the launcher already prepares for it now. Tried with
  test programs, not in the game itself.
- **Minecraft Dungeons no longer stops on "Unable to verify game ownership"
  (#599, thanks Iceman253).** After the sign-in the game asks Microsoft for a
  signed statement that the account owns it, and Wine had no answer. The
  launcher now asks Microsoft with the player's own Store account and hands
  the game what it gets. An account that does not own the game is refused as
  it is on Windows. Iceman253 got into the game with it, on an NVIDIA laptop.
- **Minecraft Dungeons II gets past the crash that closed it while it loads
  (#537, #555, #588, #589).** The game talks to the Windows kernel directly
  for some things, and Linux took those requests for its own: one that asks
  for memory came back empty, and the game read address 0. They are answered
  now, for this game only. Needs Linux 5.11.
- **Minecraft Dungeons II goes on to its sign-in and its online mode (#537,
  #555, thanks Asumji).** After that crash the game stopped five more times: on
  a file of its own that Wine did not find under another name Windows gives it,
  on "Settings file damaged", on requests to Microsoft that never left, on a
  sign-in that did not say it came from a PC, and on the proof that the account
  owns the game. Each has its answer now, and the proof is Microsoft's own, as
  for Dungeons. Asumji reached the main menu with the account's online hero,
  with the Store version on an NVIDIA PC. The engine was reworked after that,
  and tried since with test programs only. The game's saves stay on this
  computer, one set for each account, and Repair keeps them. The ARM64 engine
  does not have this yet.
- **A game gets back what it left in the processor when it calls Windows.**
  When its sixteen vector registers were all zero, Wine could return ten of
  them with older values. This is Wine's own fix of December 2026; no report
  is known to come from it.
- **Importing a skin or a world no longer closes Minecraft 1.21.120 (#556).**
  Builds of that time open the file dialog through an older part of Windows
  than today's do, and it was missing. Tried with a test program, not in the
  game itself.
- **A Vulkan driver that no longer loads does not keep Minecraft from starting
  (#526).** A system update that takes a library away from that driver left the
  game without a graphics card, and it closed before its window at every PLAY.
  The launcher now sees it in the game's log and starts the game once more, on
  the Legacy renderer, which can draw through OpenGL. Every PLAY tries the
  usual renderer first, so the game is back on it once the driver works again.
  A renderer chosen by hand is kept. Tried with a test program on the real
  engine, not in the game itself.
- **No more yellow lines between blocks with the Legacy compatibility renderer
  (#534).** With anti-aliasing above 1, the edges of blocks took a pixel of
  the texture next to theirs. Tried with a test program, not in the game
  itself, and #534 does not say which renderer it is about.
- **On Guix, the game finds the graphics driver when the system's WebKitGTK
  is used (#249).** The wrapper Guix puts around GTK programs names the
  folders to look in and leaves the system's own out, so Minecraft started
  without any Vulkan driver and closed. The launcher puts them back for the
  game.
- **Minecraft started in fullscreen on GNOME no longer stays black until F11
  (#324).** Nor does it show a title bar over a picture that ends above the
  bottom of the screen. Wine asked GNOME to make the window fullscreen, then
  no longer maximized, and GNOME stops showing a window at each request until
  its size changes. The second one did not always change it. The window stays
  maximized behind the fullscreen now, so there is one request each way. Tried
  with a test program under GNOME 49, not in the game itself.
- **A GPU that cannot keep up gives more frames, and shows the mouse sooner
  (#494).** With 6 ms of processor and 14 ms of GPU work a frame, a test
  program went from 48 to 60 FPS on a 60 Hz display and showed its input 6 ms
  sooner; with vsync on, from 26 to 39 FPS and 24 ms sooner. The processor and
  the GPU took turns, because the game asks for the lowest latency. It may
  start one frame early now while frames miss the display's rate, and no
  longer once they fit. Not measured on an Intel GPU or in the game itself.
- **PLAY no longer refuses until a reboot because a video part of the graphics
  chip did not stop (#564).** On Ryzen AI laptops the kernel can write "VPE
  queue reset failed", most likely when the computer goes to sleep, and the
  launcher took it for a crashed graphics driver. That line is passed over,
  with four others about parts that draw nothing. A graphics, video or copy
  engine the driver could not get back still stops PLAY.
- **A Store game starts when GDK-Proton-CachyOS is the chosen engine (#565).**
  Dungeons and the other games the Microsoft Store keeps encrypted ended on
  "File not found" at each PLAY: that engine cannot read them. They start on
  the recommended one, which the log says, and the choice stays for the games
  it can start.
- **Minecraft starts on systems with a C library for newer processors
  (#561).** On Solus, an older processor stopped at "CPU ISA level is lower
  than required". The game gets the ordinary library there. Not tried on
  Solus itself.
- **In the Flatpak, a game left behind by a launcher that closed no longer
  blocks PLAY (#580).** The new window could not see it, and "Force stop
  Minecraft" had nothing to stop. It now brings that game's window forward,
  ends what is left of it, or stops it when asked to. A game started by 3.0.4
  or older cannot be reached this way: the message gives the command that ends
  it.
- **PLAY goes along with a start that is already under way (#597).** "Play
  without the launcher" and the shortcuts that start the game directly show
  nothing while they get it ready. PLAY pressed in the launcher meanwhile was
  refused, with a command to type in a terminal. The launcher now shows what
  that start does until the game opens, and starts the game itself if it gives
  up or hangs. KILL stops it.
- **Opening the launcher again finds the window of a profile with a long
  name (#580).** It opened a second one that refused PLAY.
- **A full drive is named (#557).** Setting up Wine on a drive with no room
  left ended on "the prefix is still incomplete". The launcher says how much is
  free and how much it needs, and removes what an interrupted setup had left
  there, up to 1 GiB each time.
- **A container the system's Flatpak cannot start is explained (#567).** PLAY
  ended on "Game closed (exit 1)". The message says where that comes from and
  what to try.
- **A download short of its last piece gets it (#569).** One connection asked
  for the same megabyte over and over, then everything started again from the
  first byte. The piece is asked for in smaller parts, over several
  connections and servers, and nothing already here is downloaded twice. When
  it still does not come, the message says how much is missing and names the
  network proxy in use.
- **An older build refused by Microsoft's server is asked for elsewhere
  (#562).** After "400 Bad Request" the launcher gets a new link, then tries
  Microsoft's other servers. A download that was cut goes on where it stopped.
- **A launcher update that fails says why (#566).** In full, in a box, with the
  update offered again; the activity log keeps the attempt.
- **The Flatpak installed from a release's file says how to update it (#568).**
  "flatpak update" never finds anything for that copy. The launcher gives the
  command that works, and names FlatPark for updates that come by themselves.
- **A new profile no longer takes one more of the account's ten Microsoft Store
  devices (#553).** Its first sign-in uses the one this PC already is. The
  message about the limit says that those ten have a list of their own.
- **The "?" no longer flickers under the pointer (#572)**, a switch that is
  turned back is drawn as it is (#573), and Settings ▸ Tools has no empty gap
  at the bottom (#574).

## 3.0.4 — 2026-12-23

Minecraft: Java Edition joins the list of games, and GDK-Proton-CachyOS can
be chosen as the game engine. The rest is fixes for reports on 3.0.3: the
Microsoft sign-in window no longer stays white in the Flatpak, an account
Microsoft accepts at once stays signed in, and an Xbox Live outage is named
as one. A download goes on by itself on a network that stalls it, a profile
made while a game is open starts one too, DLL injection finds a game behind
a linked folder, and the server you picked is the one you join.
Achievements go back to the ticket they were seen unlocking with. The
engine is rebuilt (native34, arm64ec-native4) for Minecraft Dungeons.

### Added

- **Minecraft: Java Edition is in the list of games (#460).** PLAY opens
  Mojang's own Linux launcher: the one installed on the computer (its .deb,
  a distribution's package, the com.mojang.Minecraft Flatpak), or else the
  one it fetches from Mojang, 1 MB, checks and keeps in the launcher's data
  folder. The account, versions, skins and mods are Mojang's launcher's, and
  nothing goes through Wine. A copy that is damaged or dies as it starts is
  fetched again by the same PLAY, KILL closes it with its game, and
  shortcuts, `setup --mc java` and `play` work as for the other games. In
  the Flatpak it runs in the sandbox, with worlds and settings in
  ~/.var/app/io.github.wyze3306.BedrockOnLinux/.minecraft. Mojang makes it
  for x86-64 only: on ARM the page says so.
- **GDK-Proton-CachyOS can be chosen as the game engine (#532).** Settings ▸
  Advanced ▸ Game engine lists AsakiYuki's community build beside this
  project's engines, and `engine use cachyos` chooses it from a terminal;
  Automatic stays the default. It is Proton-CachyOS with this project's GDK
  runtime, without its patches to Wine itself. The launcher finds the newest
  stable release, takes the x86-64-v3 build only on a processor that runs
  it, checks the archive against the SHA-256 published for it, and follows
  updates as your network choice allows. Its first PLAY also downloads the
  Steam Linux Runtime 4 it runs in. It has a folder and a shader cache of
  its own; when it cannot be had, or cannot prepare Wine, PLAY goes on with
  the recommended engine and says why. `doctor`, problem reports and the
  game log name the release in use.

### Fixed

- **A page fault an AMD card's driver logged no longer blocks PLAY until a
  reboot (#533).** On Polaris and the other GCN 1 to 3 cards, a shader that
  reads memory it has no mapping for is logged as "GPU fault detected": the
  read gets a dummy page and the GPU goes on, yet PLAY refused until the
  next reboot. Only a ring that then timed out and never came back still
  stops it, as on newer cards, which log the same read as a page fault.
- **A profile made while a game is open can start one too (#551).** PLAY
  answered "GDK-Proton missing" in a profile that had never been set up when
  another profile was already playing, with the engine installed. It now uses
  that engine, and one that is not installed yet is installed by the same
  PLAY, from a shortcut as well.
- **The Microsoft sign-in window no longer stays white in the Flatpak, or on
  an RDNA4 card (#550).** A Flatpak reads the font caches of the computer's
  other programs, and Chrome 154, Brave and others write them in a newer
  format that keeps WebKitGTK busy for ever before it loads the page. The
  sign-in now has a font cache of its own. Its page is also drawn by the
  processor: on Radeon RX 9060 and 9070 cards what the card draws there never
  shows up.
- **The launcher no longer takes a keyboard or a lighting controller for a
  game controller it may not open (#552).** It then told players to join the
  input group for nothing. `doctor` and problem reports list the controllers
  that can be read, and say when a wireless receiver has no controller linked
  to it. A session on a graphics card named by Mesa is no longer said to have
  been drawn in software.
- **An account Microsoft accepts at once is signed in for good (#554).** The
  sign-in normally ends on a second Microsoft page, and only after it did the
  launcher ask for the account's session. Without that page the window closed
  on "Signed in, but Xbox Live did not hand out its tickets", and downloads
  had no account either, however often one signed in. The session is now asked
  for in both cases (xodus 64d39eb87a56-p17), and the log says what a sign-in
  left out.
- **The issue form leaves room for the files you attach.** The summary's code
  block started right under "drag the report here", so files dropped there
  went into it, and GitHub did not keep them.
- **The Store copy of Minecraft Dungeons is no longer refused Xbox game
  invites as it starts (#541).** It registers for them before its menu, the
  engine did not know that class, and the game closed. The registration is
  now accepted. Unreal Engine games also keep their main thread's COM
  apartment, which text input and Dungeons II's window need. Both engines are
  new: wow64-archs-native34, and arm64ec-native4 on ARM.
- **Lists open beside the field they belong to on Wayland, and follow it
  (#544, thanks xiaoyueyoqwq).** The launcher's drop-down lists could open
  away from their field, and stayed where they were when the window moved
  or changed size.
- **Worlds can no longer go back to an older copy by themselves.** When a
  world folder was read-only, the copy a restore had replaced could not be
  deleted. The next restore failed on it, and the PLAY after that put those
  remains back over the worlds made since, which were then only in a
  backup. Old backups with such a world are deleted again too, moving the
  launcher's data to another drive no longer stops half-way on one, and
  Repair no longer reads as failed for one.
- **Behaviour packs and world templates are told apart however their
  manifest is written.** One with a byte order mark, comments or a comma
  after its last item is read by the game, but was imported as a resource
  pack, or a world, that the game never listed.
- **DLL injection finds the game behind a linked folder again (#540).**
  Since 3.0.3, where a symbolic link leads to the launcher's data -- /home
  on Fedora Atomic and Bazzite, a folder linked to another drive -- a
  running Minecraft was not seen, so injection answered "Start Minecraft
  first". Automatic injection also gave up on a start longer than 30
  seconds; it now waits as long as the launch runs. injector.log says which
  step failed.
- **Injection from an AppImage no longer needs its mount to stay**, and a DLL
  the game already has loaded is said to be, instead of "injected" again.
- **An Xbox Live outage is no longer blamed on your connection (#543,
  #545).** When a sign-in step fails, the launcher asks Microsoft's public
  Xbox status page. If it reports an outage, the launcher says so, says that
  your account stays linked, and signs nothing out. An Xbox Live that answers
  "busy" is asked again instead of losing the session's Realms and servers,
  and the log says why a connection failed.
- **A Minecraft download on a network that stalls its connections goes on by
  itself (#542).** One connection that kept timing out ended the fast
  download, and the one that took over started from zero and waited ten
  minutes on each server. The download now keeps every byte it receives, uses
  fewer connections, other addresses and two more Microsoft servers when
  nothing arrives, and returns to what it had when the other way brings
  nothing.
- **Downloads from GitHub get through some networks that block github.com
  (#525).** When something else answers in its place, the game engine and the
  launcher's other files are fetched through GitHub's API. A proxy the
  launcher found by itself is left out when it leads nowhere; one you set is
  always used.
- **PLAY says when KDE keeps the middle mouse button from the game (#497).**
  Plasma's *Scroll when moving the pointer* (*Hold down middle button and
  move mouse to scroll* before 6.8) passes a middle click on only once the
  button is let go, too late for Minecraft to see it, so Pick Block does
  nothing. PLAY, `doctor` and problem reports now name the option and say to
  turn it off or give Pick Block another key; BOL_SKIP_MIDDLE_BUTTON_CHECK=1
  silences the notice.
- **A crash or a refusal at start says more (#537, #541).** crash.txt has the
  registers, the code around the crash and the names of the engine functions
  involved, and minecraft.log names what Minecraft Dungeons or Legends asked
  of the Gaming Runtime and did not get, without diagnostics on.
- **Achievements (#225).** Xbox Live unlocks them from the events the game
  writes, which the launcher sends. Since 3.0.0's new sign-in those events
  went out under another kind of ticket than the one achievements were seen
  unlocking with: that one is back. Events that could not be sent, because
  the network or Xbox Live failed or the launcher was closed with the game,
  were lost with the session; they now go out at the next one. The launcher
  also asks Xbox Live what was unlocked, and a desktop notification says so:
  nothing did, as on Windows that is the Game Bar's work. The log tells a
  session Xbox Live unlocked nothing for.
- **Servers: the server you picked stays the one you join.** The Servers page
  went on reading the featured servers' details behind the game's "My
  servers" page, and the game keeps one server's details at a time: a
  featured server took the place of yours, and Play joined it. The page now
  stops while it is not the one on screen, and once you join. Games already
  patched get the new page at the next PLAY.
- **Intel Gen9 to Gen11 graphics are back on Direct3D 11 (#548).** 3.0.3
  kept Minecraft on Direct3D 12 there, which the game itself does not do on
  Windows for these chips, and a player's picture went black in Settings
  and stayed black. fake_sparse=true in the custom environment still asks
  for Direct3D 12.
- **PLAY says that the connection is gone in plain words.** For umu-launcher,
  libcurl and the other files it fetches before the game, it showed a web
  address and "[Errno -3] Temporary failure in name resolution", with a
  button to report it (#549).
- **A mod that is switched off stays off, and one replaced by hand keeps its
  settings.** Updating mods turned back on those switched off, and removing
  one left it in the list as an imported mod. Importing a newer version of a
  mod over the old one deleted its config and data folders. A mod PLAY
  switched off because it could not load is tried again once it is updated,
  and a mod folder that is read-only can be imported and removed. An update
  the drive has no room for leaves the installed version whole.
- **A connection lost while Add-ons & Maps downloads a file is said in
  plain words**, and the part that had come is no longer imported.

## 3.0.3 — 2026-12-21

Fixes for reports on 3.0.2. Minecraft can start without Xbox Live while
the account stays linked, Installations downloads a build while the game
runs, and the game's own window can use Wayland. Minecraft Education signs
in and Minecraft Dungeons II starts. The UWP builds up to 1.21.114
install, show their window on GNOME and keep the mouse in the game. Older
NVIDIA and Intel graphics start on Legacy instead of closing, Intel Gen9
to Gen11 graphics stay on Direct3D 12, and a crash leaves crash.txt in the
logs folder. A Store download asks every server the Store lists. The
engine is rebuilt (native33, arm64ec-native3) with a fix for a rare crash
after hours of play.

### Added

- **Minecraft can start without Xbox Live while the account stays linked
  (#531).** Settings ▸ Accounts has *Sign in to Xbox Live in Minecraft*,
  on by default. Off, PLAY starts Bedrock the way it starts with no account
  linked: no Xbox Live token in the Wine prefix (one an earlier launch wrote
  is taken out), no presence, no offline warning before PLAY. The account
  still downloads, updates and licenses the game. Minecraft then opens its
  signed-out profile, without the account's worlds, Realms, servers,
  Marketplace or Xbox friends, as the switch's help says. Dungeons and
  Legends still sign in.
- **Installations can download a build while Minecraft is running (#520,
  thanks xiaoyueyoqwq).** The new build goes into its own version folder
  without touching the running game, the engine or the Wine prefix; those
  are set up when the build is first played. One build downloads at a time,
  a build that is running cannot be reinstalled, and the licence check's
  messages are now translated.
- **The game's window shows its edition in the dock (#511, thanks
  xiaoyueyoqwq).** GNOME and other docks showed a gear named
  minecraft.windows.exe, or explorer.exe for the virtual desktop. The
  window now carries the edition's icon and app identity, the virtual
  desktop its name too, and a hidden desktop entry gives GNOME the icon and
  opens the launcher when the game is pinned. WM_CLASS stays as Wine sets
  it, so window rules, OBS and xdotool still find the game; the Flatpak
  writes no desktop entry. The launcher's own window lookups now also find
  windows that GNOME 44 and later decorates with mutter-x11-frames.
- **PLAY says when the desktop keeps Left Ctrl from the game (#504).**
  Cinnamon's *Show position of pointer when the Control key is pressed* and
  GNOME's *Locate Pointer* take Left Ctrl on X11, so Ctrl+C, Ctrl+V and
  Ctrl+A do nothing in the game's text fields while Right Ctrl works. PLAY,
  `doctor` and problem reports now name the option and say to use Right
  Ctrl or turn it off; BOL_SKIP_CTRL_CHECK=1 silences the notice.
- **"Only 30 FPS" gets an answer before PLAY (#493).** The launcher now
  says when Minecraft's last session drew on the slower of two graphics
  cards, or in software; when something holds the game at 30 FPS or less
  (BOL_FRAME_RATE or VKD3D_FRAME_RATE, the game's own Max Framerate,
  MangoHud's fps_limit, or vsync on a display driven under 50 Hz); when
  the Legacy renderer is on, from its switch or from PROTON_USE_WINED3D in
  the custom environment; and when the computer saves power at the game's
  expense: a power-saver profile, a powersave governor that pins the clock,
  turbo turned off, or graphics held to their lowest clocks. Doctor and
  problem reports show the same notices.
- **Minecraft's own window can use Wayland from Settings (#494).**
  Settings ▸ Advanced ▸ Graphics now has *Game window*: XWayland, the
  default, or Wayland (experimental), which draws through winewayland
  without XWayland in between. Until now only BOL_INPUT=wayland reached it,
  and the *Launcher display backend* switch just below, which changes the
  launcher's window and nothing else, read as the game's. Its Russian label
  now says so too, and the launch log names the game's window: XWayland,
  Wayland or gamescope.
- **A crash leaves crash.txt in the logs folder (#444, #449, #462, #483,
  #485).** Wine's debugger used to print where Minecraft stopped into a
  console no log kept. It now writes a small crash dump, which the launcher
  reads once the game has closed: crash.txt names the exception, the module
  and offset the game stopped in and what that module is (the game, Wine,
  DXVK, vkd3d-proton…), what the faulting thread's stack points into, and
  the modules loaded. The dump itself is deleted, and Report a problem
  attaches crash.txt. The crash diagnosis no longer clears the GPU driver
  without evidence, and the launch after a crash no longer records the
  engine log, which never held that information.
- **The version list beside PLAY always offers the newest Minecraft
  (#474).** It is listed as the latest release, marked "Not installed"
  until it is, and PLAY downloads it. A player who had not turned on "Keep
  Minecraft up to date" never saw a new release there, and a Realm already
  on it refused the older build with "Terracotta".
- **The not-owned dialog says who plays (#463).** When the Xbox Live
  account does not own Minecraft, the dialog names its gamertag and offers
  to switch both sign-ins to the account that owns it, or to use that
  account for the download only. The account menu, minecraft.log and
  problem reports say when the download uses another Microsoft account.
- **Dungeons, Dungeons II and Legends can start through Steam (#467).** A
  player who owns a game's Steam copy turns on *Launch through Steam* on
  its page: PLAY, `bedrock-on-linux play` and the game's shortcuts then
  hand Steam its steam://rungameid link, through the desktop's portal in
  the Flatpak, instead of downloading the Store package and asking
  Microsoft for a licence. Steam installs, updates and runs the game with
  its own Proton, so the launcher does not follow that session: no KILL,
  no Discord or Xbox presence, and none of its engine or graphics settings
  apply. Without Steam, PLAY says so.
- **Problem reports carry the game's content log (#476).** The newest one,
  dated and scrubbed like every log: what Minecraft made of the packs a
  world or a server sent. The game writes it only with *Enable Content Log
  File* on in its Creator settings, and the report says whether it is.
- **Where the launcher keeps its files (#458).** docs/files.md lists the
  data folder of each kind of install, what is in it, and how to remove
  all of it. The Storage card says that the settings and logs are in that
  folder too, and `doctor` prints it on its first line.
  `~/.config/bedrock-on-linux` exists only when the folder was moved, and
  holds only the pointer to it.

### Fixed

- **Minecraft Education signs in (#505, thanks bit0rbit).** After the
  password, every sign-in stopped on "Something went wrong [53u4r]", error
  code 12009. Microsoft had accepted the account; the game's sign-in
  library then set a timeout option Wine did not know, and Wine refused
  it. Windows accepts that option and ignores it, and the engine now does
  the same (WineGDK patch 0031).
- **A build whose download stopped halfway is downloaded again by itself
  (#524).** A download stopped after it wrote the executable and the
  manifest left a folder that counted as installed: PLAY said "already
  installed", and the game closed at once without v8_libbase.dll and
  Microsoft.Xbox.Services.C.Thunks.dll. A build's folder is now marked
  from the start of its download to its end, and PLAY, or `play` on the
  command line, installs a marked build again in the same folder: mods and
  whatever else was added stay. The Installations page marks it
  incomplete, and a download cancelled in the launcher removes the folder
  it made. A launch that finds DLLs of the game's own missing marks its
  build the same way; when the new download does not bring them back, the
  launcher asks for a report instead of downloading it again.
- **"Not owned" says which copies count (#529).** A copy for a console, a
  phone or Java Edition read as owning Minecraft, and the dialog after PLAY
  only said "not owned": it now says that such a copy does not include the
  Windows one, and when Java Edition counts. The Installations page shows
  the same dialog; its *Use another account* signs the refused account out
  first and then installs the build, where the page offered a sign-in over
  that account. The Download Minecraft row says *Not owned on this account*
  with Xbox Live signed out too, where it said *Owned*, and the message no
  longer sends players to a sign-out the account menu does not have.
- **minecraft.log says why the Xbox Live token refresh failed (#516).** It
  said only "Xbox Live could not be reached"; the error went to the
  activity log, which a problem report may not carry. It is now on the same
  line, scrubbed like the rest of the report.
- **The mouse works with "Keep the mouse inside the window" again (#509,
  #518, thanks xiaoyueyoqwq).** The launcher took a process whose command
  line names Minecraft.Windows.exe, such as umu-run, for the game, so the
  virtual desktop's bridge started Wine's server before Proton did, outside
  the Steam runtime and without Proton's settings, and the game got no
  mouse input. Only a process whose own executable is the game counts now.
- **Friends keep seeing you in Minecraft through a long session (#530,
  thanks ihsanharh).** Xbox Live turned the account Offline about six
  minutes into a world: on Windows a system service keeps the game's
  presence alive, and under Wine nothing did. The launcher now tells Xbox
  Live every few minutes that the session is still active, as often as the
  service asks, without replacing what the game shows ("Playing in
  Survival"), and an Xbox Live token from the fallback sign-in keeps
  Minecraft's title. The *Appear online to your Xbox friends* help says so.
- **A Microsoft Store sign-in that Microsoft refuses is signed out and
  offered again (#512).** The launcher said to sign out of Download
  Minecraft from an account menu that had no such button. It now signs
  that session out itself, at the download and at PLAY; the account card
  and the Download Minecraft row say *Microsoft refused the saved sign-in*
  with a *Sign in again* button, and PLAY carries on after the new sign-in.
  The Installations page offers that sign-in again too.
- **A licence check answered with an error page says so (#514).** An HTML
  page from the licensing service or a gateway on the way read "did not
  confirm that this account owns Minecraft (`</html>`)", as if it were
  about the account. The message now gives the HTTP status and the page's title
  and says it is not about the account; 429 and 5xx answers are asked
  again after 5 and 15 seconds.
- **Downloads keep resuming as long as they get further (#519, #510,
  #527).** Every dropped connection used up one of five attempts, so a
  network that cuts each connection a few megabytes in ended a 350 MB
  engine download. A drop after new bytes no longer counts: only five tries
  in a row that bring nothing end a download, and a resume answered from
  the wrong place in the file starts over. The Steam Linux Runtime download
  counts its tries the same way, and umu-launcher now waits a minute for a
  slow read (UMU_HTTP_TIMEOUT) instead of 5 seconds.
- **A damaged menu file no longer stops PLAY (#517).** A byte that is not
  text in one of the game's HBUI bundles ended the setup with "'utf-8'
  codec can't decode byte 0xf5", and `doctor` failed the same way. The copy
  of that file kept before the launcher's first patch is put back and
  patched again; when there is none, the file is left as it is and the
  launcher says to download that version again. The bundles are now written
  as UTF-8 whatever the locale.
- **The ARM engine makes its Wine prefix where the launcher looks (#515,
  #455).** Started without umu, Proton made a second prefix in
  compatdata/pfx/pfx/, and setup stopped on "no valid system.reg, user.reg
  and system32". The ARM engine's runner now prepares the prefix as umu
  does, and the nested prefix 3.0.1 and 3.0.2 left is removed, or moved
  beside compatdata/ when it holds Minecraft folders. The prefix gets the
  engine's ARM64 cryptbase.dll instead of the x86-64 one Wine's own ARM64
  programs could not load, and on 64-bit ARM the launcher fetches the
  aarch64 PySide6 wheels instead of x86-64 ones that never loaded there.
- **The crash reading names what it finds (#524, #526, #528).** A build
  missing DLLs of its own (status c0000135, what a download stopped short
  leaves) is named; Wine's loader errors are now in every
  minecraft.log, not only with diagnostics on. A
  Vulkan driver the Steam runtime left out for a missing library, as RADV
  was when Arch moved to libdisplay-info.so.4, is named with what to do,
  instead of a GPU refusal. The launcher's own engine is no longer said to
  lack WineGDK XUser and to need reinstalling.
- **An NVIDIA chip older than Maxwell on nouveau starts on Legacy (#524).**
  No driver gives a Kepler the Vulkan 1.3 DXVK needs, nouveau included, as
  with NVIDIA's 470 driver (#496).
- **Download failures say what happened (#525, #513).** An engine download
  that something on the network answers instead of GitHub (SSL "wrong
  version number", or a reset in the system's language) is said as a
  proxy, VPN, filter or captive portal in the way; the message names the
  proxy in use and gives the link to download the engine in a browser and
  the folder to save it in. A download server that refuses the package, as
  assets1.xboxlive.cn did with HTTP 403, is said in plain words instead of
  reqwest's error dump.
- **A Store download asks every server the Store lists (#513).**
  xodus-cli took the package from the first of them only, and stopped
  when that one refused it: for Minecraft Dungeons II, assets1.xboxlive.cn,
  on Microsoft's China CDN, answered 403 Forbidden. Each one is now asked
  in turn, and when none serves the package the message names every
  server that refused (xodus 64d39eb87a56-p16).
- **The keyboard focus ring no longer appears after a mouse click (#521,
  thanks xiaoyueyoqwq).** A button clicked and then hidden, such as Cancel
  on the Installations progress banner, moved the ring to the next control:
  it now follows Tab and Shift+Tab only, and scroll areas never take focus.
- **Opening the activity log rescales the home artwork once (#522, thanks
  xiaoyueyoqwq).** It was visibly resized twice.
- **Xbox Live signs in again from the .pyz after a system update (#507).**
  The .pyz could get the package Xbox Live signs with (cryptography) only
  through pip, which SteamOS and most desktops do not have, and a copy pip
  once installed belongs to one Python: after SteamOS moved to Python 3.14,
  every start check said "a required Python dependency is missing". The
  launcher now downloads it itself, pinned by SHA-256 like its Qt toolkit,
  for CPython 3.10 to 3.15 on x86-64, and the start check and the sign-in
  do so too, not only PLAY. When it still cannot, it names the package to
  install rather than "Run Repair".
- **A saved sign-in Microsoft refuses asks to sign in again (#506).** It
  was shown as "Cannot reach Xbox Live"; the account card and PLAY now say
  what happened and offer *Sign in again*, and PLAY carries on after it.
  The start check writes its result to the activity log, the sign-in log
  says that an unanswered page telemetry call was harmless when the
  sign-in finished, and problem reports name the network proxy the
  launcher found and uses.
- **PLAY no longer stops at "[Errno 38] Function not implemented" (#502).**
  A folder the Flatpak reaches through the file chooser's document portal
  cannot be locked, and PLAY's first step locks the profile. Locks for
  such a folder are now kept in the runtime folder every sandbox of the
  app shares, so two launchers still keep out of each other's way. A
  system error is no longer shown bare, in the window or the terminal (a
  traceback there): it says what was being done and what the error means.
- **A busy Microsoft download server is waited out (#499).** When the
  servers answer 429, 500, 502, 503 or 504, the install asks all the
  mirrors again after 15, 45 and 90 s; if they are still busy it says so
  and to try again later, without offering to report a problem. A 403 or
  404 is not asked again.
- **PLAY no longer refuses after an AMD driver soft-recovered a ring that
  a page fault held up (#508)** ("GPU fault detected" then "ring gfx
  timeout, but soft recovered", on Polaris cards such as the RX 580).
- **A Minecraft session still open when the computer shut down no longer
  blocks the next PLAY (#500).** The launcher notes when the system asks it
  to stop while the game runs, and reads that boot's journal: when it ends
  in a normal shutdown with no graphics-driver fault, the record is
  cleared and PLAY says so in one line. A computer that stopped without
  shutting down, or a driver fault, still asks for the acknowledgement,
  and the message now says which it was.
- **A GeForce on NVIDIA's 470 driver starts on Legacy (#496).** NVIDIA's
  driver gives Vulkan 1.3 from 510.47.03 on, and never to the GTX 600 and
  700 (Kepler) cards, whose last driver is the 470 series: DXVK found no
  usable card and Minecraft closed at start. Automatic now starts it on the
  Legacy compatibility renderer and says why.
- **"Keep the mouse inside the window" plays on the primary monitor
  (#503).** Wine's virtual desktop went fullscreen on the monitor at the
  screen's top-left corner, at that monitor's size. The launcher now asks
  the window manager for the primary monitor, and moves the desktop there
  itself if the window manager does not.
- **Minecraft Dungeons II starts (#501).** Its package names Unreal's
  bootstrap, whose own start of the game read the game's encrypted bytes
  from disk ("CreateProcess() returned c1", exit 45). PLAY now starts the
  game behind it directly, as the bootstrap would. Minecraft Dungeons' two
  Dungeons.exe are told apart by their path: the right one won only by
  chance (#420).
- **Closing the window as a play session ends keeps its last news.** The
  Xbox presence is taken down and the last achievements are sent before
  the launcher leaves, each for no longer than its own deadline, and so
  they are when the computer shuts down: a stop signal waits for them,
  10 s at most, where a session stopped that way cut them off.
- **A .pyz update waits until no launcher runs from the file.** Renamed
  over it at once, it broke the launchers still running from it at their
  next page ("bad local file header"), the window that had just installed
  it included when "Restart now?" was answered No. The checked update now
  waits beside the .pyz, and the last launcher to close, or the next one
  to start, puts it in place; restarting from the prompt does it at once.
- **A mirror that answers a byte range with the whole file (200) or 416 is
  left at once**, where the download retried it for about 40 s.
- **Only a letter from A to Z before ":" is a drive** in a path from an
  archive: "é:notes.txt" is a file name.
- **The pages that stayed in English follow the chosen language.** Mods
  and a mod's page, Add-ons & Maps, Installations, Profiles, Shortcuts,
  the four Settings tabs, the Report a problem window, the update banners,
  the Microsoft sign-in boxes and what PLAY says on its way: 495 texts in
  the 27 languages. A text that counts things takes its language's plural
  ("il y a 1 mois", not "1 months ago"), and so does Settings ▸
  Network's list of what the launcher connects to.
- **The keyboard reaches everything, and shows where it is.** Tab draws the
  controller's outline around what it lands on. Add-on and mod cards open
  with Enter or Space (none opened without a mouse), and a list of cards is
  one Tab stop, with the arrow keys inside it. A dialog opens on its
  default button rather than on its ✕, and Tab on the header lands on the
  tab of the page shown.
- **Screen readers name every control.** Switches are named after their
  row, buttons that show only a symbol (↻, ⋯, ↗, the accent colours, the
  account tile) have a name and a tooltip, and each dropdown is tied to
  the label that says what it is for.
- **Text reads at 4.5:1 in both themes.** In the light theme 46 texts were
  below WCAG's contrast for ordinary text: grey, gold, green and red text,
  and light accents. In the dark one the grey hints were. Each colour is
  darkened or lightened just enough.
- **A launcher killed half-way leaves nothing behind.** A game engine or
  GDK-Proton half unpacked, a catalogue download, an import into the
  game's folders, and the unfinished download of a build nobody went back
  to (the size of a whole package) are removed later; another launcher's
  work in progress is never touched. Two launchers changing one game's
  mods at once no longer lose one of the two.
- **Launcher updates say what stops them.** The launcher says before
  downloading that its folder cannot be written, and in a sentence why a
  download failed. A .deb or .rpm is not installed while Minecraft or
  another launcher runs, a read-only .pyz is updated as a .pyz, `update`
  without a terminal installs nothing unless given `--yes`, and an update
  made from a profile's window is rolled back from any profile if it does
  not start.
- **The end of a play session no longer waits on Xbox Live.** The presence
  and the last achievements go out in the background (a slow service held
  the window for 5 s each), Discord's presence stops as soon as the game
  closes, and something on Discord's socket that never says READY is let
  go. `doctor --network` waits 8 s at most for the Xbox social lines.
- **More errors are said in a sentence**: a damaged or cut-short .rtpack,
  7-Zip or RAR archive (a locked 7-Zip archive no longer waits for a
  password nobody can type), a umu-launcher download changed on the way, a
  full drive while GDK-Proton unpacks, an engine folder that cannot be
  written (it was called a network problem), an empty file where no
  checksum would catch it, a Steam command with a line break, and a
  profile.json that is not an object.
- **Mods, content, the game's archives, the sign-in dependencies and Store
  packages share one rule** for a path that leaves its folder: "C:/x"
  leaves it, "notes:v2.txt" does not. A catalogue package's files are
  written a piece at a time (a huge one no longer fills the memory), and
  ".gitignore" keeps its dot.
- **A fast download stops at once on a full disk**, where it retried for
  40 s as if the network had failed; reads what a slow mirror has sent
  instead of waiting for a whole chunk, so a cancel no longer waits a
  minute; and keeps what it downloaded for the next attempt when the
  network drops.
- **An imported folder is copied without what its links reach.** A link
  in it to the home folder copied all of it into the game, a link to its
  own folder went round until the path was too long, and a link to
  /dev/zero filled the drive. This holds for content, mods and OptiScaler.
- **An archive that takes more room than the drive has is refused before
  anything is written.** One that said it held gigabytes of zeros filled
  the drive to its last byte. A drive that fills up on the way, an archive
  locked with a password, damaged or cut short, or a file whose name the
  drive cannot store is now said in a sentence instead of Python's own
  error, and tar archives are unpacked with the launcher's own checks.
- **Shortcuts write the launcher's path as desktop entries require.** A
  line break in it ended the Exec line, and what followed was read as a
  key of its own; in a profile's shortcut, a '$' or a '"' left an entry
  the desktop could not start.
- **A shortcut with a long name in Arabic or emoji is created.** Eighty
  such letters were more than a file name takes ("[Errno 36] File name
  too long"). The file's name is cut with "…"; the name shown stays whole.
- **Deleting a profile removes all of it, or keeps it listed.** A
  read-only folder in it, such as a world copied from a read-only drive,
  stopped the deletion half-way: the profile left the list while its
  worlds stayed on the drive. A profile folder linked from another drive
  is deleted too.
- **A refused profile name says which rule it breaks**, such as
  ".minecraft" or "a..b", where every refusal gave the general rule, which
  such names seemed to follow.
- **A Wi-Fi sign-in page saved as the certificate bundle no longer breaks
  the game's connections for good.** It was kept and given to the game,
  and nothing over TLS worked again, even once the network was back. A
  GDK-Proton download that cannot be read is deleted, so PLAY downloads it
  again instead of failing the same way every time.
- **A download that cannot be saved names the full drive or the folder
  the account may not write in**, instead of "[Errno 28] No space left on
  device", and it is no longer reported as a network failure.
- **Reports mask Microsoft's sign-in cookies** (MSPAuth, MSPProf, WLSSC,
  ESTSAUTH…) wherever a file writes them, not only in Cookie: headers:
  each one alone signs the account in.
- **The Network tab shows "Not chosen yet"** when nothing was chosen,
  where its box stood empty.
- **The gamescope warning names where its options came from**: the field
  in Settings ▸ Advanced, or BOL_GAMESCOPE.
- **An old settings file of another shape no longer stops the launcher
  from starting** when it moves to the XDG folders: the file is kept as it
  is, with a warning.
- **CLI:** `doctor --host` refuses at once an address that is not an IP,
  `report --comment-file` says in a sentence why a file cannot be read,
  and `betterrtx list` lists the presets without an installed build.
- **The launcher fits a 1920 × 1080 screen at 200 % and half of a
  screen.** Its least size was 1000 × 640, 1132 px wide in French: at
  200 % PLAY was below the bottom of the screen, and a window snapped to
  half of a 1920 px screen was cut off. It now goes down to 960 × 460 in
  all 28 languages. The Play bar's boxes narrow and shorten their text with
  "…", the key art makes room for PLAY, the editions in the rail scroll,
  page subtitles and the Mods page's buttons wrap, and a screen too small
  for the opening size opens the window maximized. Nothing changes where
  the window has room.
- **A settings file edited by hand no longer stops the launcher.** A value
  of the wrong kind (a number for the accent colour, a list for the game's
  folder, `true` for Gamescope's options) kept the window or the Settings
  page from opening, stopped `versions --installed` and `doctor` on a
  traceback, or made PLAY fail. Such a value is now ignored, with one line
  in the log, and its default applies; a switch written `1`, `"off"` or
  `"yes"` keeps its meaning.
- **The injection delay stays within what Settings shows.** A delay of an
  hour written in settings.json showed as 60 s in Settings while the
  launch waited the hour. It is now held to 0–60 s.
- **Reports name no private folder in Wine's paths.** Folders under the
  Wine profile (`C:\users\<name>\Documents\…`) and under
  `\\?\unix\home\<name>\…` kept their names, and a gamertag shorter than
  six characters was not recognised, so a comment such as "I play as
  Zed42" went out with it.
- **Tab goes through the Play page in reading order**: account, rail,
  What's New, Settings, Report, GitHub, the page tabs (one stop, the arrow
  keys between them), the version, PLAY, the profile, the activity log. PLAY came after
  the log, and Settings was never reached. The log button is named in the
  player's language, for screen readers and in its tooltip, and a second
  click on the open page's tile in the rail no longer puts it out.
- **The first-run question scrolls in one area.** With its list of what is
  contacted open, the list scrolled in a 200 px box of its own inside the
  dialog, which scrolled too. It now scrolls with the rest, its first
  lines in sight.
- **Badges draw their text inside their padding.** The Profiles page's
  "RUNNING NOW" badge showed "[0    ]": its count touched the left border,
  with empty room on the right.
- **The CLI's network checks say FAIL**, in English like the rest of the
  CLI, where they said "ÉCHEC" in every language, and `engine list`
  offline says the computer looks offline instead of printing
  `<urlopen error [Errno -3] …>`.
- **Installations offers no Remove on a folder of the player's own.** The
  launcher refuses to delete such a folder, yet its row offered Remove,
  and the confirmation said the folder would be deleted. Each row says
  again what is true of its build: in use, incomplete (PLAY downloads it
  again), installed before the move to the Microsoft Store, or the
  player's own folder.
- **The first-run question about going online fits a small screen.** With
  its list of what is contacted open, it was 832 px tall, 912 in Greek or
  Indonesian: on a 768 px laptop or an 800 px Steam Deck, Continue was
  below the bottom of the screen. What does not fit now scrolls, and
  Continue stays in sight.
- **Profiles name a build as the version list beside PLAY does**: "26.60",
  "1.21.51 · UWP" or "Dungeons · 1.17.0.0", where they showed the folder
  names, "Release 1.26.60.5", "Uwp 1.21.51.2" or "Dungeons current".
- **A report sent on a network that wants its sign-in page seen first
  says so.** Behind hotel or school Wi-Fi or a proxy, the window showed
  "(Expecting value: line 1 column 1 (char 0))" or "[SSL:
  CERTIFICATE_VERIFY_FAILED]"; it now says, in the player's language,
  what is likely in the way.
- **Restoring worlds checks the free space first, and a failed copy
  leaves nothing behind.** A restore could fill the drive, and a copy that
  failed halfway stayed beside the worlds, for good when the backup held a
  read-only world, so the next restore failed with "File exists". The
  launcher now says how much room it needs before copying anything, and
  deletes its own staged copy when a copy fails.
- **The detail line under a Library entry ends with "…" too**, rather than
  being cut at the row's edge.
- **The report window opens as wide as its buttons need.** At 740 px, the
  row of buttons was cut at both ends in German, Greek, Dutch and
  Ukrainian.
- **A build added by its link can be taken off the list from New
  installation.** `versions --forget` was the only way; *Take off the
  list* now does it, and an installed build stays installed.
- **The keyboard reaches the account, the version and the profile.** Tab
  never stopped on them, so without a mouse there was no way to choose a
  version, a profile or an account. Tab now stops on each, outlined, and
  Space or Enter opens its menu; Enter on the window still presses PLAY.
- **New installation opens wide enough for its filters.** At 540 px,
  "↻ Refresh index" and the edition buttons beside it were cut in 23 of
  the 28 languages.
- **In Arabic, the edition tiles and the splash keep their punctuation at
  the end.** Drawn right to left, they read ":MINECRAFT" and "!Open source
  vibes".
- **Play on a row of the Installations page starts that row's build.**
  An Education, UWP, Dungeons or Legends row was looked up as a Bedrock
  build, found nothing, and PLAY started whatever was picked beside it,
  another game. A build the list beside PLAY does not hold yet starts
  nothing, and says so.
- **Importing a folder that holds no pack or world is refused before
  anything is copied.** Dropping the Downloads folder copied all of it
  into the game's folder, then said it held nothing to import.
- **The trash empties read-only items after their thirty days.** An item
  copied from a read-only folder stayed in the launcher's trash for good.
- **The first-run question about going online, PLAY's "Preparing…" and
  the report's Send button are in the player's language.** The Send
  button was translated, then set back to English at its first update.
- **Add version says why it added nothing.** Offline, or with an expired
  link, the reason was written and at once replaced by the links' own
  green verdict. It now stays, in red, in plain words.
- **More connection failures are said in plain words**, naming the host:
  sending a report, installing or removing a mod, and the community
  server list in the log at each PLAY.
- **`versions --mc` with a name that is no edition is refused**, as
  `setup --mc` does, and `--remove` now accepts the edition in any case.
- **A long world or pack name in the Library ends with "…"** rather than
  being cut at the row's edge.
- **`import ""` no longer copies the current folder into the game.** An
  empty name, such as an empty variable in a script, named the current
  folder: all of it was copied into the game's folder, from the home
  folder the whole home folder, and any pack found inside was imported.
  An empty name is now refused before anything is read.
- **Removing a world or pack the player cannot write to leaves it as it
  was.** On the Add-ons & Maps page, a read-only world (or one copied
  with sudo) was copied whole into the launcher's trash, then stayed in
  the game; each try added another full copy, and the answer was a raw
  "[Errno 13]". It is now moved whole, or not at all with a sentence
  saying why.
- **The first-run question about going online is drawn as intended.**
  Its three answers had no card around them, the picked one was not lit
  and picking another changed nothing on screen.
- **`engine use` refuses an engine that was never published**, rather
  than saving a typo that every PLAY then failed to download. Offline,
  the choice is kept with a warning that it could not be checked.
- **The import summary names a refused file once**, not
  "x.mcpack: x.mcpack was not imported…".
- **Offline, with builds installed, the list of builds says why in a
  sentence** rather than "(Could not read the list of Minecraft builds
  (<urlopen error …>).)".
- **Moving the launcher's data no longer leaves an empty `compatdata`
  folder behind.** Only an empty folder is removed.
- **Preparing a UWP build says which step it is on.** PLAY's bar read
  "Downloading Minecraft…" for wine-uwp, the Windows files, the DirectX
  runtimes, the debug symbols and the Microsoft Store framework, as if
  the game came down again, and stayed for minutes on "Downloading
  Minecraft… 100%" while the Wine prefix was built. Each step now names
  itself, on PLAY's bar and on the Installations page alike; the prefix
  shows a sweeping bar, having nothing to count. The DirectX runtimes a
  UWP build downloads again as it starts are shown too, where the bar
  stayed on "Preparing…".
- **Find engines in Settings ▸ Advanced says what it found in its own
  card.** The answer went to the line under PLAY, which is not on that
  page, so offline nothing showed; the button also came back in English.
  The card's texts are now in the player's language.
- **Minecraft Education says in plain words when Windows Update is out of
  reach**, naming the host, in PLAY's notice and in `versions`.
- **`versions` exits with status 1 when no list of builds could be
  read**, and still 0 when at least one was.
- **Profile names can be written in any language.** "Élodie 1", "Игрок"
  and "テスト" were refused, although the message asked for letters. The
  folder stays ASCII: accents are dropped (`elodie-1`), and a name with
  no Latin spelling gets a short code (`profile-a513fd45`). Existing
  profiles keep their folders. A refused name is now said under the
  field, and the Create, Shortcut and Rename dialogs stay open with what
  was typed.
- **A connection that failed is said in plain words**, naming the host
  ("levimc.org could not be found, so this computer looks offline.")
  on the Mods page, in What's new, on the engine list in Settings and in
  PLAY's notice, rather than "<urlopen error [Errno -3] …>". The raw
  error goes to the log.
- **"Ready to play." only shows with a build beside PLAY to start.**
  Offline at start, with no build listed, it showed all the same.
- **PLAY's notice about an unread build list says to click the version
  beside PLAY**, which reads the list again, instead of a ↻ button that
  no longer exists. The notice is now translated.
- **Offline, `changelog` fails with exit status 1** rather than printing
  an error and exiting 0, and `versions` says why a list could not be
  read without nested parentheses.
- **PLAY's bar names the game engine and the launcher's update while they
  download (#481).** On a first PLAY, the engine's download read
  "Downloading Minecraft…", as if the game's download had started over
  from 0%; it now reads "Downloading the game engine…". "Update now"
  reads "Downloading the launcher update…".
- **A Minecraft download the network cut off says so plainly (#443).**
  When the download still fails after the extra rounds through
  Microsoft's mirrors, the message says which servers timed out or
  dropped the connection and what to do, instead of reqwest's raw error.
  A refused connection names who refused it: the network proxy, a DNS
  blocker that answered 0.0.0.0, or a firewall. The raw error stays in
  the download log.
- **PLAY no longer starts another game.** With the build lists out of
  reach (the launcher started offline), a visit to Dungeons left
  "Dungeons · latest" beside PLAY on the Bedrock, Preview, Education and
  UWP pages, and PLAY started Dungeons. Turning on "Keep Minecraft up to
  date" did the same: it picked the first build listed, whatever the game
  (#429).
- **Started offline, the version picker reads the list again.** PLAY's
  notice sends the player there, but the click did nothing and no build
  showed until a restart.
- **A world or pack whose zip places its file list too far still
  imports.** It failed with "Invalid argument", because the fallback
  reader was never tried.
- **A pack with an entry that leaves its folder is refused in a
  sentence** naming that entry, rather than with a Python traceback.
- **The Mods page says why the catalogue could not load** when offline,
  rather than that no cached copy exists, and its "Loading the
  catalogue…" line no longer stays on screen.
- **Message boxes show the last lines of a long text**, such as the
  import summary. They measured their height at a width they then lost.
- **`engine list` says when the engines could not be listed**, offline,
  rather than printing a traceback.
- **A folder or a link that nothing can open is named instead of
  failing in silence.** Thirteen buttons (Open in Settings ▸ Storage, the
  build and mod folders, Open folder on Profiles and Shortcuts, Show the
  file after a report, the notices' Open…) ran `xdg-open` themselves: on a
  computer without it the click did nothing, and Profiles and Shortcuts
  showed a raw error. They now ask the desktop to open it (the portal
  inside Flatpak) and fall back on `xdg-open`; when nothing takes it, a
  line under the title bar gives the folder or the link, with Copy.
- **The Profiles and Shortcuts pages work on Python 3.15.** In a narrow
  window their cards line up in a column, and built the empty alignment
  for it by calling Qt's enum without a value, which Python 3.15 refuses:
  the page stopped half-built. The launcher runs on the system's Python for
  the .deb, .rpm, Nix and zipapp installs, and one report already came
  from 3.15.
- **A Wayland game window keeps its frame rate with vsync on (#494).**
  Through winewayland, vkd3d-proton waits for each vsync'd frame to be
  shown before the game may start the next one, so a game that could not
  hold the display's refresh rate fell to half of it: 30 FPS at 60 Hz for
  frames of 18 ms. With *Game window* on Wayland and vsync on, the launcher
  now presents in mailbox, which does not tear either, paced just under
  the display's rate, or under Minecraft's own Max Framerate when that is
  lower. In a test application whose frames take 18 ms, that kept 54 FPS
  instead of 30, and the moved picture showed in 40 ms instead of 47
  (docs/INPUT-LATENCY.md). *Limit frame rate to the display* in Settings ▸
  Advanced turns it off.
- **A fast download no longer trusts a wrong or short answer (#487, thanks
  MyKineID).** A mirror that answers for another range than the one asked
  for, or closes before the end of it, is dropped for another one instead
  of being retried for ever. Progress is recorded only once the bytes it
  marks as done are on the disk, so a resume after a crash or a power cut
  no longer trusts blocks of zeros, and a part file that cannot be written
  falls back to the normal download.
- **A downloaded package that cannot be unpacked is downloaded again
  (#468).** It is deleted and the game is streamed straight from
  Microsoft's servers, instead of the install stopping on
  "InvalidFileSignature".
- **An offline download says so (#475).** When this computer has no route
  to Microsoft's servers, the download tries the mirrors twice more, 15
  seconds apart, then says the computer was offline instead of showing a
  Rust error.
- **A failed Steam Linux Runtime download is resumed (#492).** umu-launcher
  downloads the runtime (close to 900 MB) when the prefix is created, and
  exits as if nothing were wrong when it cannot. The launcher now resumes
  it up to four times, then names the network problem instead of
  "wineboot finished, but the prefix has no valid system.reg…".
- **A damaged registry file in the prefix is rebuilt (#470).** Wine refuses
  an empty or damaged user.reg or system.reg and never writes it again, so
  every PLAY stopped on an unfinished prefix. The launcher moves the file
  aside, as `<file>.bol-invalid-<date>`, and Wine builds a new one.
- **An AMD GPU ring the driver soft-recovered no longer blocks PLAY until
  a reboot (#484).**
- **After RADV lost the GPU, the next launches run it fully synchronised
  (#484, #464).** Every GPUVM fault reported so far came from Mesa 26.3.1,
  whose RADV changed how it orders the GPU's work, and other Direct3D 12
  games have faulted on it too. When a session ends on RADV's "GPUVM fault
  detected" or a context found guilty, the launcher says so, and the
  launches after it on the same Mesa version run with
  RADV_DEBUG=syncshaders and radv_wait_for_vm_map_updates, at some cost in
  frame rate. A Mesa update turns that off by itself; BOL_RADV_GUARD=0 in
  the custom environment turns it off at once.
- **A licence request that lost the network is made again (#491).** When
  the licence could not be fetched for want of a network and the launcher
  reaches Microsoft right after, the game is started once more. If that
  fails too while the launcher still gets through, the message names
  xodus-cli and the per-program firewalls, VPNs and DNS filters to check.
- **When another BedrockOnLinux holds the locks, the error names it
  (#478).** It says what it was started from, since when, and how to end
  it when none of its windows is open.
- **A first sign-in says what it downloads, and can be stopped (#481).**
  Before its window opens, a first Microsoft sign-in downloads xodus-cli
  and, where the system has no WebKitGTK, its runtime. The Play online row
  and the status line now say where it connects before the first byte
  ("Connecting to github.com…"), how far it is ("Downloading what the
  sign-in needs… 1.2 of 7.3 MB") and each new try, and the button is a
  Cancel that works at once, even on a dead network, where it used to be a
  "Loading…" that ignored clicks for minutes. A Store sign-in cancelled
  before its window no longer opens it a minute later, and KILL stops these
  downloads too. When PLAY itself downloads xodus-cli, its bar says so
  ("Downloading the sign-in helper (xodus-cli)…").
- **A sign-in and PLAY started together on a first run no longer fail
  (#481).** Both downloaded xodus-cli into the same file, and PLAY stopped
  on "No such file or directory". The second one now waits for the first
  one's download; the WebKitGTK runtime had the same race.
- **A sign-in whose window never opened says why (#481).** When xodus-cli
  or the WebKitGTK runtime could not be downloaded, the player reads what
  failed, the cause (offline, DNS, timeout, a proxy that refused, an HTTP
  error) and what to do, instead of urllib's error, and the proxy is named
  when the session uses one. The reason is kept in the sign-in's own log,
  and a problem report also says when a first download of xodus-cli
  stopped part-way.
- **On Intel graphics whose Vulkan driver DXVK cannot use, Minecraft
  starts on the Legacy renderer instead of closing (#444, #449, #462).**
  DXVK 3.0 needs Vulkan 1.3 and 256 bytes of push data, which Intel's
  driver has from Mesa 25.0 on, and never for Gen7 and Gen8 graphics.
  There it found no GPU, and the game's second try crashed in dxgi.dll
  (+0x1584c2). On Automatic the launcher now starts Legacy there and says
  why; PROTON_USE_WINED3D=0 in the custom environment still tries the
  default renderer. The diagnosis names that crash, and DXVK's own reasons
  now reach minecraft.log.
- **Intel Gen9 to Gen11 graphics keep Minecraft on Direct3D 12 (#482).**
  vkd3d-proton grants feature level 12_0 only with sparse resources, which
  Mesa's Intel driver has from Gen12 on, and Minecraft leaves Direct3D 12
  below 12_0: it created six devices, then fell back to Direct3D 11. The
  launcher sets the driver's fake_sparse=true there, as Mesa itself does
  for Elden Ring; fake_sparse=false in the custom environment turns it off.
- **A rare crash after hours of play is fixed in the engine (#483).** A
  race in Wine 11.1's wait-on-address code (RtlWakeAddressSingle, a read
  of 0x112 at ntdll.dll+0x3a2d5) could stop Minecraft after hours of play.
  The engine, now native33, has upstream Wine's fix (WineGDK patch 0030);
  on an older engine the diagnosis names that crash and says that
  starting the game again is all it needs.
- **The engine answers a game's question about an http:// address without
  a request.** Asked how an http:// or ws:// address is secured, the engine
  sent a request to read a certificate such an address does not have, then
  read the empty answer: the first such address a game opened took it
  down. It now answers without a request, as Windows does, and https://
  addresses are checked as before (WineGDK patch 0029). It was found by
  reading the code, not from a report. The ARM64EC engine, now
  arm64ec-native3, is built from the same source as native33.
- **The DLL injection warning names what turned Legacy on (#465):**
  PROTON_USE_WINED3D in the custom environment, the Renderer setting, or
  both.
- **The UWP builds show their window on GNOME (#423, #424).** Windows.UI
  made Minecraft's window a popup and gave it a frame only afterwards,
  which the frame client of GNOME 48 never saw: GNOME held the window back,
  under X11 as under Wayland, and Wine took that for a minimize. The window
  now has its frame from the start, and a window GNOME holds back while
  its frame is made is no longer taken for a minimized one (wine-uwp
  v2026.11.17-p10).
- **The UWP builds keep the mouse in the game (#473).** The pointer
  Minecraft hides in game was never held in its window, so it wandered
  off: under XWayland the camera stopped and the desktop's pointer showed
  over the game. While the game is in front with its pointer hidden, the
  pointer now stays in the window; WINE_UWP_NO_POINTER_CLIP turns this
  off.
- **Minecraft for Windows 1.21.114 starts, and the version list goes up to
  it (#472).** The build asks Windows for a hardware token at start, which
  Wine did not have, and stopped right after; it now gets one that stays
  the same for a package in a prefix. The UWP builds above 1.21.51 are
  listed from ddf8196's fork of MCMrARM's mc-w10-versiondb.
- **Windows 10 Edition 0.14 and 1.1 get Microsoft's shader compiler
  (#441).** They compile their shaders at start, as the builds from 1.2 on
  do, and Wine's compiler refused some of 0.14's and compiled others to
  nothing the game could draw: the launcher now gives them the compiler
  from the Windows image too.
- **The notice after a UWP build crashed at start has its own title
  (#441).** It was shown under "Your worlds are safe"; it now reads
  "Minecraft crashed while starting".
- **Windows 10 Edition Beta builds are named by their version (#441).**
  Reports, start messages and imports called 0.14.2.1 "0.142.1".
- **Problem reports keep the Minecraft build in their title (#441, #444).**
  The privacy pass read a build such as 0.14.2.1 or 1.26.70.3 as an IP
  address unless a word like "version" stood right before it, so issues
  were filed as "`<ip>` Doesn't launch". A build the report names (its
  summary lists the build in use and those on disk) now stays wherever it
  appears, as do "(UWP) 1.21.114.1" and the 0.x builds. An address behind
  "server", "Minecraft" or "game" is now masked; it used to go through.
- **"Game closed" gives the game's own exit status (#486, #447).** Proton
  started the game through Wine's start.exe, which returns as soon as the
  game has started, so every session ended on "exit 0", a game that died
  before its window included. start.exe now waits for the game and leaves
  with its status, which minecraft.log also ends on. A game that stops
  itself with a fast-fail (Windows status 0xC0000409, how a failed check
  inside a program ends it on the spot) wrote nothing in any log: Wine's
  line for an exception nothing handled is now kept, and the reading of
  the last launch and Report a problem name it.

### Changed

- **One MINECRAFT: BEDROCK EDITION tile for Release, Preview and UWP
  (#495).** The list beside PLAY shows the three, each row naming its own
  (Latest release, Stable, Latest preview, Preview, UWP), and the tile
  comes back to the one chosen last; the side bar goes from 7 tiles to 5.
  UWP builds are listed once installed or chosen, and all of them stay
  under *New installation… ▸ UWP*. Each keeps its own worlds, theme and
  pages.
- **On ARM computers, Automatic picks the ARM engine for a new setup
  (#455).** Where the ARM engine can run (aarch64 with 4 KiB pages, as
  inside muvm), a profile with no Wine prefix yet, or one the x86-64 engine
  never brought up, now gets it: Wine runs natively, and only the game goes
  through FEX-Emu. A Wine prefix the x86-64 engine made keeps that engine,
  repairs included. When the ARM engine cannot create the prefix, the
  launcher goes on with the x86-64 engine by itself. Settings ▸ Advanced ▸
  ARM engine offers Automatic, ARM or x86-64, and can try the ARM engine
  again.
- **Less work on the disk (#488, #489, #490, thanks MyKineID).** The
  Store build list no longer walks the whole game folder when the manifest
  is at its top, the Gamescope check reads only the start of
  minecraft.log, and the resource pack cache measures stale packs with the
  launcher's existing folder walk.

## 3.0.2 — 2026-12-10

Fixes for reports on 3.0.1. Game downloads are faster, go through the
network's proxy when there is one, and survive a dropped connection. An AMD
GPU reset that succeeded and the lsfg-vk frame generation layer no longer
stop the game, and opening the launcher twice no longer blocks PLAY.
Minecraft Dungeons II has its own logo and icon. The ARM64EC engine
(arm64ec-native2) no longer aborts when a program ends, which kept it from
making its prefix; the x86-64 engine is rebuilt from the same source
(native32).

### Added

- **Faster game downloads, through the network's proxy when there is one
  (#448).** The game is fetched in parallel segments first, then installed;
  the progress bar says which of the two it is doing. A proxy set in the
  environment, in GNOME's or KDE's settings, or running on this computer is
  used and named in the log; Settings ▸ Network turns that off. A download
  that falls back to the old path leaves no part file behind.
- **Minecraft Dungeons II has its own logo and icon (#446).**

### Fixed

- **A dropped connection no longer ends a game download (#443).** When
  every Microsoft mirror fails on a timeout or a reset connection, the
  launcher waits 15 seconds and goes through them once more, and says so.
- **An AMD GPU reset that succeeded no longer blocks PLAY until a reboot
  (#456).** The kernel log is read in order: a hang the driver recovered
  from is a note, a failed reset still stops PLAY, and the refusal quotes
  the kernel line it is about.
- **The lsfg-vk frame generation layer no longer crashes the game at start
  (#461).** Its implicit Vulkan layer breaks Vulkan under Wine, so the
  launcher turns it off for the game, and says so. Setting any LSFG
  variable in Settings ▸ Custom environment keeps it on.
- **Minecraft Dungeons II no longer asks for the Visual C++ redistributable
  (#454).** The engine ships that runtime, but nothing in the prefix said
  so: the game offered its own installer, which fails under Wine with
  "Invalid handle". The prefix now registers the runtime the engine ships.
- **A crash that left no engine log gets one next time (#444, #449,
  #462).** After an unhandled page fault on a launch without diagnostics,
  the next launch records proton.log once, so the report shows where the
  game crashed.
- **The relay tests skip only where the openssl command is missing
  (#457).**
- **ARM machines: the report names the GPU and the engine stops warning for
  nothing (#442, #455).** A GPU on no PCI bus (Apple silicon, Raspberry Pi)
  was reported as "none found"; the ARM64EC engine no longer tries the x86-64
  DLL patches it does not use. The ARM64EC engine, now arm64ec-native2,
  exports RtlWow64SuspendThread, which FEX-Emu calls when a process ends:
  without it wineboot aborted and no prefix was made (engine patch `0028`).
  The x86-64 engine is rebuilt from the same source as native32, which
  changes nothing else for it.
- **Opening the launcher twice no longer blocks PLAY (#440, #453).** A
  second start of the launcher for the same profile now brings the window
  already open to the front instead of opening another one, which then
  refused PLAY while the first one was installing or playing. In a Flatpak
  the two could not even see each other, so the refusal named nobody. A
  window that closed when the game started ("Close the launcher when
  Minecraft starts") comes back the same way, with its KILL button.
- **PLAY with Minecraft already running for the profile (#453).** PLAY
  brings the game's window to the front, even minimized or on another
  workspace, instead of refusing with a launcher's PID. A game that still
  has no window two minutes after it started, stuck while starting or with
  its window lost, is stopped and started again, with a line in the log
  saying so. A game drawn through Wine's Wayland driver or inside
  gamescope, whose window no other program can see, is left alone.
- **A busy launcher window is shown, not just named.** When another
  launcher window of the same profile is installing, updating or repairing,
  PLAY brings that window to the front and says so.
- **Minecraft 1.1.5 (UWP) reaches its title screen instead of a blue window
  (#445).** The XAML builds draw into a SwapChainPanel, which needs a
  composition swap chain that DXVK does not have. Before each start, the
  launcher now finds that panel's class in the build's executable and runs
  such a build on Wine's own Direct3D 11, which has one, through the build's
  `local.env`; the log says when it does.
- **A UWP build that crashes as it starts says so (#441).** 0.14, 0.16, 1.0
  and 1.2.3 still fault in their own code a few seconds in, on either
  Direct3D. The launcher now tells the player that this build does not run
  on wine-uwp yet and to choose another version, instead of only
  "Game closed (exit 5)".
- **The account card shows the gamertag Minecraft shows (#463).** It showed
  the classic gamertag, the 15-character form kept for old titles, which
  for an account that chose a modern gamertag ("Name#1234") is one Xbox
  generated: the launcher looked signed in to someone else. The account
  card, the account menu and the profiles list now show the modern
  gamertag, and the classic one only for an account that has no other.

- **A Microsoft sign-in that ends without an account says why (#459).**
  xodus-cli exits as if it had succeeded when the window is closed or
  Microsoft refuses the sign-in, and the Xbox Live sign-in then blamed
  Xbox Live ("did not hand out its tickets (invalid_grant)"). It now says
  the window was closed, or that Microsoft took the password but did not let
  the sign-in finish. A sign-in that Microsoft's account site
  (account.live.com) sends back to its first page, which only loops, is
  closed there, for Xbox Live and for the download alike, with a message
  to settle the account in a web browser first. Tickets missing right
  after a sign-in are asked for once more before giving up.
- **The log of a launch that failed is still there to report (#447).**
  Each launch wrote `minecraft.log` again from the start, so a player who
  switched to another engine or build after a launch that failed, and then
  reported from the one that worked, sent the log of the wrong launch. The
  launch before is now kept as `minecraft.log.prev`, the top of each game log
  names the engine it ran on (`Engine: wow64-archs-native31`, with "chosen in
  Settings" for one picked there), and a problem report attaches the previous
  game log without being asked when it ran on another engine.
- **An engine older than native28 says the game stays signed out (#447).**
  Since 3.0.0 the Xbox Live session is the one Xodus prepares, and only
  native28 and later sign Minecraft in with it. Choosing an older engine in
  Settings ▸ Advanced ▸ Game engine started the game, signed out, with
  nothing to say why; PLAY now says so and points back to Automatic.

## 3.0.1 — 2026-12-08

Fixes for the first reports on 3.0.0. PLAY no longer refuses to start
because of a session, download or install that is not running, and the
engine installs on Ubuntu 22.04 and Linux Mint 21. A new Minecraft build is
listed as soon as the Microsoft Store serves it, without waiting a day for
the version list, and a build can be added by its download link. The
launcher speaks 24 more languages. The engine (native31) starts Minecraft
Dungeons from the Store, and the UWP builds run on the launcher's own
wine-uwp build, where typing and the pointer work. "Report a problem" says
when a problem was already reported instead of filing it again.

### Added

- **24 more launcher languages.** Settings › Language now also offers
  Arabic, Czech, Danish, Dutch, Finnish, French, German, Greek, Hungarian,
  Indonesian, Italian, Korean, Norwegian Bokmål, Polish, Portuguese (Brazil
  and Portugal), Romanian, Spanish, Swedish, Thai, Turkish, Ukrainian and
  Vietnamese, using the game's own words for packs, worlds and buttons. The
  first launch picks the system language; Arabic lays the window out right
  to left. Japanese, Russian and Chinese gain the strings they were missing,
  and a test now fails when a catalog misses a string, keeps a stale one or
  drops a placeholder.
- **A new Minecraft build no longer waits a day for the version list
  (#427).** The list comes from the GdkLinks index, which catches up with
  the Microsoft Store about a day after a release. The launcher now asks the
  Store itself, every few hours, which build of Minecraft for Windows and of
  Minecraft Preview it serves (the same `GetBasePackage` request the index
  is filled from, with the Xbox Live sign-in of the player), and lists a
  build the index does not have yet as "From the Microsoft Store, not in the
  list yet". **Installations ▸ New installation ▸ Add a version** asks the
  Store again on the spot, or takes the build's download link from
  Microsoft's servers (`http://assets1.xboxlive.com/….msixvc`, what the
  index itself stores); `versions --add LINK` does the same from the command
  line and `versions --forget BUILD` takes it off again. Only links to
  `*.xboxlive.com` that name a Minecraft for Windows or Preview package are
  accepted, the server has to answer with the package before it is added,
  and the download still asks Microsoft for the licence of the account, as
  for every build. Such a build stays listed until the index has it; from
  then on the index's entry is used. `versions --refresh` asks the Store
  too.

- **Minecraft Dungeons II (#415).** It sits in the games list beside
  Dungeons and Legends, and installs the same way: with the Microsoft account
  that owns it, from the Microsoft Store (product `9P5786PJB9RP`, an 11 GB
  package), into `games/dungeons2/current/`. `setup --mc dungeons2` does the
  same from the command line.

- **Minecraft can keep itself up to date, as the official launcher does.**
  **Settings ▸ General ▸ Keep Minecraft up to date** (formerly "Update
  Minecraft when started from a shortcut") now also applies to the launcher:
  it picks the newest build of Release or Preview, PLAY downloads it, and once
  that build is set up the one it replaced is deleted. Worlds, settings,
  skins and packs live in the prefix, not in a build, so they are kept. A
  build is kept when another profile plays it, a shortcut starts it or it
  has mods installed. Dungeons, Dungeons II, Legends, Education and the UWP
  builds are left as they are. Off by default.

- **A problem already reported is not filed again.** Pressing "Report a
  problem…" on an error the launcher showed, and sending it as the launcher
  wrote it, used to file a new issue each time: #412, #421, #428, #432 and
  #435 are one error. The report relay now recognises an open issue for
  exactly the same error (same launcher version, same error once paths,
  versions, counts and edition names are set aside; a different engine rev,
  HTTP status, exit status or traceback is a different error), files
  nothing, adds the reporter's system summary to that issue as one folded
  comment, a few a day at most, and the window says **Already reported**
  with a button to open the issue. A report with any words of the player's
  own is always filed. Needs the relay redeployed with `bol/reportsig.py`
  beside it (docs/report-relay.md, "Duplicates"); a 3.0.0 launcher is then
  pointed at the open issue too.

### Fixed

- **The UWP builds take typed text, and keep their pointer after the Import
  dialog (#417).** They now run on wine-uwp v2026.11.17 with the launcher's
  own patches, built and attested by CI: chat, signs and every text box
  receive what is typed, and the pointer no longer stays hidden once a
  file dialog closes.

- **Going to another game and back keeps the Minecraft build you chose
  (#434).** Picking Dungeons, Legends, Preview or any other game and then
  coming back selected the newest build of that game, even one never
  downloaded, so PLAY downloaded it. Each game now remembers its own build
  (`edition_versions` in the settings) and comes back to it; a game with
  nothing chosen yet still opens on its newest, and "Keep Minecraft up to
  date" still moves Release and Preview to theirs.

- **The UWP prefix no longer fails on one slow read from Microsoft's symbol
  server (#422).** Building the prefix for the UWP builds fetches the debug
  symbols of two Windows DLLs, one of them 354 MB, and wine-uwp's script
  fetched each in one go with no second try: a read that timed out on a slow
  connection failed the whole setup. The launcher now fetches them first,
  resuming each try where the last one stopped, into the cache the script
  reads, so it finds them there. A connection that cannot be had says so
  before the prefix is started, and the next try goes on from what was
  already fetched. Every download also retries a TLS connection dropped in
  the middle of a file, which it used to give up on.

- **A UWP build whose package names another executable is no longer
  refused once installed (#419).** wineuwp-install installed Minecraft:
  Windows 10 Edition Beta 0.14.x and the launcher said it had not: it looked
  for `Minecraft.Windows.exe`, and 0.14's package starts
  `Minecraft.Win10.DX11.exe`. A UWP build's executable is now the one its
  package declares, which is also the one wine-uwp starts.

- **A problem report after a UWP build's launch no longer carries another
  launch's engine log (#423, #424).** A UWP build runs on wine-uwp and writes
  no `proton.log`, so the one a report attached, and the launcher read for a
  likely cause, was an earlier launch's through GDK-Proton. The game log now
  says when it was wine-uwp's; that `proton.log` is then left unticked and
  out of the diagnosis, and the UWP prefix and install logs go in instead.

- **Minecraft Dungeons from the Store starts the game, not its bootstrap
  (#420).** The package holds two `Dungeons.exe`: Unreal's small bootstrap at
  its root and the game under `Dungeons/Binaries/Win64`, the one
  `MicrosoftGame.config` names. The launcher picked the decrypted executable
  by its name alone and started the bootstrap, which looked for a
  `Dungeons-Win64-Shipping.exe` the Store build does not have and quit with
  exit 45. It now picks it by its path in the package.
- **Minecraft Dungeons no longer quits at start over its MicrosoftGame.config
  (#420, #425).** Dungeons' `MicrosoftGame.config` has a `TitleId` but no
  `MSAAppId`, and the engine took that for a malformed file: the Gaming
  Runtime refused to start (`0x8924010b`) and the game closed at once.
  Microsoft's schema makes `MSAAppId` optional for such configs, and the
  same package runs on Windows. Engine patch `0027` accepts a config without
  one, and leaves out one written as a GUID instead of refusing the file (engine native31).
  Checked by compiling the engine's own parser and running it on configs
  like Dungeons', not yet with the game itself.
- **No more "reinstall the engine" when a game's MicrosoftGame.config is
  refused (#420, #425).** When the engine refuses a game's
  `MicrosoftGame.config`, every Gaming Runtime call after it fails, and one
  of those failures read as an engine without WineGDK XUser: the launcher
  told the player to reinstall the engine they already had. It now says that
  the engine refused the game's config, and that reinstalling does not help.
- **The game engine installs on Ubuntu 22.04, Linux Mint 21 and their
  relatives again (#426).** Their Python 3.10.12 carries a bug in the
  safety check of archive extraction (CPython gh-107845, fixed in 3.10.13)
  that reads a relative link from the top of the archive instead of from
  its own folder, so the engine's correct `msado15.dll` links looked like
  they pointed out of it and every download was refused. The launcher now
  uses a corrected copy of that check on the Pythons that have the bug. The
  message that followed no longer says "Connect to the network and retry"
  whatever happened: it says whether the download failed, the disk is
  full, the file was not the one expected, or the archive could not be
  unpacked; and an archive refused after its checksum matched is kept, not
  downloaded again (420 MB) at every PLAY.

- **PLAY no longer installs Minecraft Dungeons when Minecraft's list of
  builds cannot be read (#429).** Dungeons, Dungeons II and Legends are
  listed without the network, Minecraft's builds are not: with that list out
  of reach (raw.githubusercontent.com blocked or resetting), the background
  load of the other titles selected Dungeons, and PLAY asked a Minecraft
  owner for "an account that owns" it. The selection now stays on the game
  chosen, and PLAY says the list could not be read and why. The "not owned"
  window of Dungeons, Dungeons II and Legends also says that owning
  Minecraft does not include them, for a player who already landed there.
- **A problem report sent while the game is open carries the engine log
  (#418).** Proton writes its log as `steam-<appid>.log` until the game
  closes, and only then does the launcher rename it `proton.log`. A report
  sent from the launcher with the game still running therefore left out the
  one log that says what the graphics card did, and its Graphics section read
  "rendered on: not in the last launch log" and "no graphics log yet". The
  report, Doctor's "rendered on" and ray tracing lines and the launcher's
  reading of the last launch now take Proton's log under whichever name it
  has; attached while the game runs, it is titled "Engine log (game still
  running)".

- **PLAY during an installation no longer says other games are running
  (#412).** A build downloading from the Installations page holds this
  profile's files until it is done, and a PLAY in the meantime answered that
  "the games already running" were using them, then tried to start an
  installed build "beside them" and failed on the launcher's own lock. PLAY
  now waits for that download, and a launch refused for it says so, as does
  one refused for another profile's installation or update.

- **"Another BedrockOnLinux setup, repair, or game session is already in
  progress" with nothing running (#412, #421, #428).** The launcher now looks
  up what really holds this profile's session, by the files each process has
  open, and says it: this launcher's own installation (Cancel on the
  Installations page), another BedrockOnLinux window or command with its
  PID, or a Minecraft that is still running. A session nothing is left of
  but what the game left in Wine is ended by itself: when the launcher
  crashed or was closed while Minecraft ran, Proton's wrapper kept the
  session held, waiting on the WebView2 updater only the launcher closes,
  and every PLAY was refused until a reboot or 'Force stop Minecraft'. A
  game that is still running is never stopped.
- **The shared game files are no longer held by another profile's
  leftovers (#430, #432, #435).** Every profile's session holds them, so a
  session whose launcher had gone kept them held for all profiles: an
  installation was refused because "the games already running" used them.
  Such a session is ended the same way, whichever profile it was, unless
  its launcher is still running or a game is still up in it. A refusal on
  the shared files, including one after the 90-second wait for another
  profile to prepare them, names who holds them (#431). A UWP build
  hands its session to wine-uwp's Wine itself, whose wineserver and services
  keep it after the game has gone; they are ended likewise, and Wine's own
  programs are never taken for a game.
- **Cancel on the Installations page stops every download (#421).** It used
  to reach the Store download alone: the engine, wine-uwp, the Windows files
  read from Microsoft's ISO and Windows Update packages went on, holding the
  profile, while the page said "Cancelling download…" and PLAY was refused.
- **A session's record no longer outlives it in the same launcher.** A GPU
  safety record left "running" by a session whose teardown never cleared it
  is cleared at the next PLAY of the same launcher, which holds the
  profile's lock, instead of saying "still marked active in this launcher"
  until the launcher was restarted. A problem report sent while Minecraft
  runs says so, rather than calling the game's own record a session to
  force-stop (#418).

- **A Microsoft refusal of the download's sign-in no longer loops (#412).**
  When Microsoft refused the saved session at the download's token exchange,
  the launcher said the session had expired and asked for a sign-in, which
  kept the refused device session, so the download failed the same way
  after it. The refused sessions are now cleared first (the device itself
  is kept, so it does not use up one of the account's ten), and the sign-in
  starts new ones.

- **A problem report no longer reads an old game log as today's (#412).**
  A setup that fails never reaches the game, so `minecraft.log` stays the
  one an older launcher wrote, and the report's reading of it told the
  player to sign in again over an error that version no longer makes. The
  reading now says which launcher wrote the log when it is not this one.

- **The sign-in window no longer opens behind the launcher (#413).** KDE
  and GNOME keep a new window from another program under the one that was
  clicked last. Once the sign-in window has loaded its page, the launcher
  steps aside while it is active (minimized, not closed) and comes back
  when the sign-in is over.

- **"Not owned" belongs to the game that was refused (#416).** Starting
  Minecraft Dungeons on an account that owns only Bedrock said the account
  did not own "Minecraft for Windows", and "not owned" then stayed under
  every game's PLAY button and in the account menu. The message names the
  game, and the mark stays on that game's page.

## 3.0.0 — 2026-12-05

The next major version. Add-ons, maps and texture packs
install in one click from MCPEDL and CurseForge, LeviLamina mods have their
own page, and the launcher has a new layout. One Microsoft sign-in covers
the download and Xbox Live, with a Rich Presence friends can join from, and
the UWP releases of Minecraft for Windows and an experimental ARM engine
join the games it runs. Minecraft runs on Debian 12, Ubuntu 22.04 and
Fedora 39 and on Apple silicon under Asahi Linux, starts sooner after PLAY,
and unlocks achievements. The engine (native30) spends less CPU between
frames and keeps its speed on kernels without ntsync, and the camera follows
the mouse sooner on Wayland desktops. Several profiles can play at once, a
game can run hidden for tools that drive it, and "Report a problem" files a
GitHub issue with the logs, with nothing personal in it.

### Added

- **Discord shows "Playing BedrockOnLinux", with a button to GitHub.**
  The Rich Presence never sent anything: no Discord application was
  configured, so the "Playing Minecraft" friends saw was Discord recognising
  `Minecraft.Windows.exe` on its own. The project now has its own
  application, and the presence names the edition (Bedrock, Preview, UWP,
  Education, Dungeons, Legends) and the version as Mojang numbers it, links
  the version line and a "Get it on GitHub" button to the repository beside
  "Join the Discord", and belongs to the game's own process. A Discord client
  that refuses a newer field gets the plain activity instead of nothing,
  Discord started after the game is picked up within five seconds, and
  Settings has a switch for it again.

- **One Microsoft sign-in, Xbox Rich Presence and joinable worlds (#386).**
  The Xbox Live account now signs in the way Minecraft for Windows does,
  through the same Microsoft window as the download, and the first sign-in
  links both. Each game's own MSA application ID comes from its
  `MicrosoftGame.Config`, so the pre-auth carries a SISU title token, and
  with it the game publishes its own presence: friends see "In the menus"
  or "Playing in Survival" and can join the world. Where an account signs
  in without a title token, the launcher keeps telling Xbox Live you are
  playing, as before. An account linked by an earlier version is signed
  out once and has to sign in again. Engine native28 (XUser signs in from
  the pre-auth alone) and xodus-cli p15 (`xbl-ticket`). Contributed by
  @ihsanharh.
- **Inject during the loading screen (#390).** A new switch under Settings ▸
  Tools ▸ Injector Settings injects the DLL as soon as the injection delay
  has run out, without waiting for the game's window and main menu. Some
  DLLs, such as ForceCloseOreUI, change what the game builds while it loads
  and do nothing once the menu is up. Off by default: clients such as
  Flarial expect the menu.
- **Where an injected DLL keeps its settings (#399).** Client DLLs such as
  ForceCloseOreUI keep their settings in `%APPDATA%\Minecraft Bedrock\mods`,
  which is in the game's Wine prefix
  (`drive_c/users/steamuser/AppData/Roaming/Minecraft Bedrock/mods`), not in
  the folder the Mods page opens. **Open the DLL's settings folder** under
  Settings ▸ Tools ▸ Injector Settings, and **DLL settings** on the Mods
  page, open it, made if needed, or the DLL's own folder in it once there is
  one. ForceCloseOreUI writes `ForceCloseOreUI\config.json` there when it
  runs, with every OreUI screen it knows set to `false` (the old screen);
  `true` brings a screen's new look back at the next start.
- **The UWP releases of Minecraft for Windows, on wine-uwp (#387).** A new
  edition, "Minecraft for Windows (UWP)", lists every release Windows Update
  still serves from before the move to the GDK, 0.13 to 1.21.51, and
  installs and starts them on designgears'
  [wine-uwp](https://github.com/designgears/wine-uwp). The launcher brings
  wine-uwp itself, the Windows 11 system files it runs on (about 420 MB
  read straight out of Microsoft's evaluation ISO, never the whole 7 GB
  image), DXVK, vkd3d-proton and the Store Engagement framework, each
  checked against a pin, and builds a Wine prefix of the profile's own.
  wine-uwp tells every app it holds a full licence, so the launcher asks
  the Store instead: the signed-in Microsoft account must own Minecraft for
  Windows, before a build is installed and again at each start, asked while
  the prefix is checked (the Store's licence lapses within a minute, so
  there is nothing to keep from one start to the next). Needs
  glibc 2.38 or newer (Ubuntu 24.04, Debian 13, Fedora 39); the Flatpak
  brings its own. 1.21.51 plays; the older builds tried (1.16.221, 1.18.12,
  1.19.83, 1.20.81) close while they load or soon after their title screen,
  on Windows pieces wine-uwp does not have yet: the narrator's audio
  (Media Foundation's MFCreateTelemetrySession, and AudioEncodingProperties
  in 1.20) and two Store calls (GetCustomerPurchaseIdAsync and
  GetCustomerCollectionsIdAsync). A build that draws with Direct3D 11 only
  (every one before 1.21) gets DXVK linked beside it before each start:
  wine-uwp's profile asks for DXVK for every build but its installer links
  it only beside a Direct3D 12 one, so the others stopped at once
  ("dxgi.dll not found", exit 53). The builds before RenderDragon (1.16.100
  and older) compile their shaders when they start, which Wine's
  D3DCompiler_47 turns into a black screen: the launcher reads Microsoft's
  out of the same Windows image (about 15 MB, once) and uses it for them.
  A package of a UWP build you kept yourself (.appx, .msix or a bundle of
  them, patched or not) installs with Import, or by dropping it on the
  window, beside the builds downloaded here: it must be Minecraft for
  Windows for x64 (wine-uwp runs no 32-bit build), and the same Store check
  applies.

- **ARM engine, experimental (#250).** On an ARM computer with 4 KiB pages
  (Apple silicon counts, inside muvm), Settings ▸ Advanced ▸ ARM engine can switch
  to an ARM64EC build of the game engine: Wine, vkd3d-proton, DXVK and the GPU
  driver run natively, and FEX-Emu, loaded into the Wine process, translates
  only the x86-64 game. The launcher downloads, verifies and activates it
  beside the x86-64 engine, which stays the default and the fallback whenever
  the ARM one cannot be installed or run. It runs the engine's proton script
  directly, because umu-launcher cannot set up Steam Linux Runtime 4 arm64
  yet (umu#716), so it needs glibc 2.41 or newer; `BOL_ARM64_RUNNER=umu`
  tries the container instead. It registers FEX-Emu in the shared prefix, so
  worlds and the sign-in carry over between engines. `BOL_ENGINE_ARCH`
  overrides the choice for one run, and `doctor` reports the engine on its
  own line. The switch stays hidden until a build of the ARM engine is
  published.
- **Native sign-in and downloader on ARM (#250).** On an aarch64 computer the
  launcher now downloads the aarch64 builds of xodus-cli and of its WebKitGTK
  runtime, released under `xodus-<rev>-aarch64`, and replaces the x86-64 ones
  an earlier version installed. With the ARM engine as well, nothing the
  launcher starts needs an x86-64 emulator registered with the kernel any
  more.
- **A Servers tab of our own, drawn by the game.** Minecraft's newer Servers
  page, the one of banners and grids of server cards some accounts get, now
  shows for everyone, filled by the launcher instead of by Microsoft: a
  search bar (name, address, category or any word of a description) with a
  language and a game mode choice, BedrockOnLinux's partner (Linesia) in the
  game's big banner, your servers, the servers the game features (The Hive,
  CubeCraft and the others, with their banner and player count), the most
  played ones (in your language first), one row per category, then every
  server of the community list
  [Wyze3306/bedrock-servers-list](https://github.com/Wyze3306/bedrock-servers-list),
  with the cover, screenshot or logo it stores for each and a "Show more"
  button under every grid. A card opens the game's own server page: its
  banner, logo, description in paragraphs, message of the day and Play,
  which adds the server to your list and joins it through the game's usual
  warning screen. Everything on the page is the game's own (cards, pages,
  scrolling, mouse and controller), so it clicks, scrolls and fits the
  window like the rest of the game, in a window or fullscreen, on the
  release and on Preview 1.26.70. The player counts come from a status ping
  at each launch, so the most played servers come first. The page speaks
  the game's language (English, French, German, Spanish, Italian,
  Portuguese, Dutch, Polish, Russian, Ukrainian, Turkish, Japanese, Korean,
  Chinese, Indonesian, Vietnamese, Czech and Swedish; English for the
  others). Settings ▸ General ▸ In the game turns it off to get the game's
  own tab back. A game folder patched by an earlier 3.0.0 build is patched
  afresh from the game's own copy at the next launch.
- **Shortcuts to a game, a version and a profile (#392).** A new Shortcuts
  page makes as many app menu and desktop shortcuts as you like, one per
  thing you play: Minecraft Bedrock (Latest), Preview 1.26.70.24, Education,
  the Windows 10 edition, Dungeons, Legends, in any profile. Each has its
  own name and icon (the game's picture with the version on it, the
  launcher's, or a picture of your own), and its own options: Bedrock
  Editor, hidden window, install the newest build first, extra environment
  variables. A shortcut opens the launcher, which starts its game by itself
  and shows the progress, or starts the game alone; either way it plays the
  build it names and never downloads one unasked, and the game-only kind
  puts back the build that was selected. The page offers a shortcut for
  each build already installed, in one click. The files follow the launcher
  when it moves (an AppImage put somewhere else, a new .pyz), go when the
  shortcut is removed, and follow a profile that is renamed. The Flatpak
  adds them through the desktop's own dialog (the DynamicLauncher portal),
  to the app menu only. From the command line: `bedrock-on-linux shortcuts
  list|create|edit|remove|run|command|refresh`; `shortcuts command` prints
  the line to give Steam.

- **Several games at once, one per profile.** Profiles no longer take turns:
  each can run its own Minecraft while the others play. The Profiles page
  lists every running game, whichever window, shortcut or terminal started
  it, with Hide, Show and Close, and `bedrock-on-linux instances` does the
  same from a terminal. See [docs/INSTANCES.md](docs/INSTANCES.md).
- **Hidden games.** "Play hidden" on a profile, or `play --hidden`, starts
  Minecraft with its window kept off the screen, for a tool that drives the
  game rather than a player. It can be shown at any time.
- **Fixes without a new release.** The launcher can fetch a small signed
  data file with what used to need a release: anchors for a Minecraft build
  that rearranged its menus, a rebuilt downloader or sign-in runtime, and
  notices when Microsoft's services are down. It is accepted only when its
  signature matches a key built into the launcher, a downgraded file is
  refused, every download it names is checked against a signed SHA-256, and
  without it the launcher runs on what it shipped with. PLAY never waits on
  it.
- **You are told what the launcher connects to, and you choose.** Before the
  first connection a notice lists every host, what is sent there and why,
  and asks how updates are checked: automatically, only when you ask, or
  never. Settings has a Network tab with the same list, `bedrock-on-linux
  network` prints it, and the README has it too. No telemetry or identifier
  is sent, to anyone.
- **A release channel setting**: stable, or pre-releases as well.
- **The version list shows what is already installed**
  ([#376](https://github.com/Wyze3306/BedrockOnLinux/issues/376)). A build
  on disk carries an *Installed* mark in the picker next to PLAY, read from
  the game folders each time the list opens, so you can tell which versions
  start at once and which would be downloaded.
- **Report a problem.** A button at the foot of the menu, in Settings ▸
  Tools and on the error shown when a launch fails, and `bedrock-on-linux
  report` in a terminal. You write a title and a comment; the launcher adds
  its version and install type, the pinned and installed components, your
  Minecraft build, distribution, kernel, session, GPU and drivers, the
  settings that change behaviour and the end of the logs. Every part goes
  through one privacy pass that removes your user name and home folder,
  host name, gamertag, XUID, e-mail, IP and MAC addresses, serial numbers,
  tokens, and the names of your worlds, servers and profiles; a line that
  might still name you is dropped. The window shows exactly what will be
  sent, with a box to leave each part out, and names where it goes. Nothing
  is sent before you press Send. Send files the issue in one click through
  the project's report relay, `reports.linesia.net`, which keeps no copy and
  does not log your address; GitHub's own issue form in your browser stays
  available, and is the fallback when the relay cannot be reached. See
  [docs/report-relay.md](docs/report-relay.md).
- `bedrock-on-linux --version`.
- **Add-ons, maps, texture packs and skins from MCPEDL and CurseForge.** A
  new Add-ons & Maps page searches both (they are one catalogue now: every
  CurseForge Bedrock project is mirrored on MCPEDL under the same name),
  sorts by this week's or this month's popularity, downloads, updates or
  date, and installs a project's file in one click, straight into the
  folders the game reads. A pasted MCPEDL or CurseForge link opens that
  project. Files come over HTTPS from MCPEDL's and CurseForge's servers
  only; projects whose author hosts files elsewhere get a button to open
  that link in the browser instead. The Library tab lists every pack and
  world the game will find, whoever put it there, and removes them into a
  trash kept for 30 days rather than deleting them.
- **A new layout.** Every page is now one click away in a menu on the left
  (Play, Add-ons & Maps, Mods, Profiles, Settings, What's New), with the
  page shown lit up and named above it; the profile and the accounts sit at
  its foot. It folds down to its icons, and folds by itself in a narrow
  window. Pages sit flat on the window with one level of cards, and every
  button looks like one. The game or edition is one pill next to PLAY,
  with a badge per edition, opening a menu of them all. The home page has shortcuts to content, mods, importing a file
  and the game folder, and shows this week's popular add-ons, maps and
  texture packs (Settings > General turns that off).
- **LeviLamina mods.** A Mods page browses the levimc.org catalogue and
  installs, updates, imports and turns off mods per Minecraft build.
- **`bedrock-on-linux inject` loads more DLLs into a running game.** Settings
  injects one DLL automatically; `inject DLL…` adds others (a second tool, a
  test harness such as [BedrockMCP](https://github.com/alvin0319/BedrockMCP))
  without touching that setting. With `--wait` it follows a `play` started in
  the background and injects once the main menu is up, the moment a player
  injects by hand. See [docs/BEDROCKMCP.md](docs/BEDROCKMCP.md).

- **Apple silicon under Asahi Linux.** Asahi's kernel uses 16 KiB memory
  pages, and Wine and FEX-Emu need 4 KiB ones. With muvm installed, the
  launcher now starts itself inside a muvm microVM, where muvm registers
  FEX-Emu, and everything it runs from there gets 4 KiB pages, the host's
  GPU, controllers and display, as Steam does on Asahi. Before, setup looked
  for FEX-Emu on the host, found none (muvm registers it only inside the
  microVM) and told the player to install what they already had. Inside
  muvm the graphics check no longer counts RandR providers: the display it
  reaches there is the host's, whose providers say nothing about the
  microVM's GPU, and a count of zero refuses PLAY. Without muvm,
  setup now says to install it. `BOL_NO_MUVM=1` keeps the launcher on the
  host (#250).

- **Settings ▸ Advanced ▸ Game engine chooses the engine.** It stays on
  Automatic, the engine this version was made with (native29), which moves
  with each launcher update. Find engines lists every other engine published
  here, newest first: a newer one can be tried before a launcher makes it the
  default, and an older one played again when a newer one broke something.
  A chosen engine is downloaded at the next PLAY and checked against the
  SHA-256 published beside it and against its own manifest, which must still
  list everything the launcher runs; the prefix is then refreshed for it. If
  it cannot be had, the usual engine plays and the launcher says why.
  `bedrock-on-linux engine list`, `engine use <revision>` and `engine use
  auto` do the same from a terminal, and `BOL_ENGINE_REV` picks one for a
  single run. On ARM computers the ARM engine switch is now its own card,
  Settings ▸ Advanced ▸ ARM engine.

### Changed

- **The Releases page lists the launcher's versions again.** Every file the
  launcher downloads by itself (the game engines, xodus-cli and its
  WebKitGTK runtime, the online sign-in set, and the WineGDK prefixes and
  vkd3d-proton payloads the engines are built from) is now published to one
  release, "Launcher files (not a launcher version)", which GitHub lists
  last, instead of a pre-release of its own each. The launcher downloads
  from it first and from the old releases after, so earlier versions and
  other projects that download from those keep working. The launcher's
  release notes list its own versions only, and the daily test build is
  named "Daily test build, not for playing". How it works:
  `docs/release-files.md`.

- **The game engine is less than half its size** (engine native24, not
  published yet). Wine's modules are installed without their debugging
  sections, which were two thirds of them, and Wine Mono, which nothing the
  launcher runs uses, is left out with the import libraries. The code is
  native23's.
- **Minecraft gets back the memory of a second copy of itself.** A Store
  build is decrypted into memory at every start and handed to Wine as a
  staged copy; the first copy stayed open in the launch wrapper for the whole
  session: 324 MB with 1.26.60, 423 MB with Preview 1.26.70, which could not
  even be swapped out where the game is kept out of swap. It is closed once
  the staged copy exists.
- **The launcher no longer reads every process on the machine every two
  seconds while the game runs.** It did so to find what the game's WebView2
  leaves behind once Minecraft closes, and that reading includes the game's
  own process. While the game is up, only the game is looked at.
- **PLAY checks the game engine once instead of three times.** Setup, the
  launch after it and the graphics payload each hashed the Wine runtime and
  the vkd3d DLLs again; a check already made in the same run stands for as
  long as none of those files has changed on disk.
- **The six Xbox Live tokens of a sign-in are requested together.** On a
  start with no session left from earlier, they were asked for one after the
  other. `BOL_PREAUTH_SERIAL=1` goes back to one request at a time.
- **A .deb, .rpm or Flatpak install keeps its compiled Python.** Those
  installs are read-only and ship no bytecode, so each start compiled the
  whole launcher again; it is now kept in the user's cache directory
  (0.32 s down to 0.16 s to load the window's code on the development
  machine).
- **The previous boot's kernel log is read once per boot** by the graphics
  safety check, not at every PLAY, once it has been found clean. The current
  boot's is still read every time.
- The offline registry updates of a launch only look for running Wine
  processes when they have something to write.
- **The Profiles page was rebuilt.** One card per profile with its Xbox
  account, build and folder, Play and Play hidden in view, and Folder,
  Rename and Delete in a menu.
- **Launcher updates are checked, tried and reversible.** Every install kind
  now goes through the same steps: the download must match its SHA-256 (a
  release that states none is refused), the new launcher is started once
  before it replaces anything, and an AppImage or .pyz keeps the previous
  file and returns to it if the new one does not start. An AppImage uses a
  delta download when `appimageupdatetool` is installed. A Nix install is
  pointed at its flake instead of at a download.

### Fixed

- **Exporting works again on Minecraft 1.26.65 (#410, #401).** Since
  1.26.65, structure blocks, *Export World* and the album ask for the save
  dialog of the Windows App SDK,
  `Microsoft.Windows.Storage.Pickers.FileSavePicker`, instead of the one the
  engine has implemented since #167: a structure block's Export button did
  nothing, and *Export World* showed "Something went wrong. Please try again
  later." Engine patch `0026` (native30) implements it, with the interface
  IDs and method order of Microsoft's own description of the class, and
  shows the same dialog: where the game suggests, with the file name and
  type it asks for. The launcher registers the class in the prefix before
  every launch. Checked with a program that calls the dialog the way the
  game does, in 32 and 64 bits, not yet in the game itself.
- **Minecraft Dungeons: "File corrupted!" at start (#383).** Dungeons checks
  its own executable, and two things made it look tampered with. The
  launcher gave it Minecraft's larger stack (#27), which edits the
  executable's header; that is now for Minecraft alone. And a game the Store
  keeps encrypted on disk read its own file back still encrypted, where
  Windows decrypts it on every read; engine patch `0023` (native29) gives
  the game the decrypted bytes it runs from, and its own name and size.
  Checked with a test program protected the same way, not yet with Dungeons
  itself.
- **F11 and the fullscreen setting now switch cleanly on GNOME (#324).**
  Under GNOME on Wayland, going fullscreen and back went wrong about every
  other time: the game stayed maximized under the top bar, flashed
  minimized, came back a title bar lower and smaller each time, or lost the
  keyboard, so the next F11 did nothing until the window was clicked. The
  engine's X11 driver now keeps the window's frame while it is fullscreen
  and lets the desktop put the window back where it was (engine patch
  `0024`, native29).
- **An account's age group is read right when the engine signs in by
  itself.** Without the launcher's pre-auth, the engine compared the Xbox
  Live age group as though a match were a difference, so an adult was
  reported as a child, a child as a teen and a teen as unknown (engine patch
  `0022`, native29).

- **A launcher whose game engine is gone says to update it (#400).** When
  neither the file store nor the engine's own release has the engine a
  launcher pins (HTTP 404), retrying never helps, yet the error said to
  check the network. It now says that this version's engine is not
  published any more and links the newest version, which keeps worlds,
  accounts and settings.

- **The launcher is BedrockOnLinux in taskbars, not python3 (#405).** The
  window now gives Wayland compositors the `.desktop` file's name, so GNOME
  groups it under the launcher's icon, its X11 class matches the desktop
  entries' `StartupWMClass`, and system monitors list the process as
  BedrockOnLinux. Contributed by @xiaoyueyoqwq.

- **Turning off "Keep the mouse inside the window" always removes its
  virtual desktop.** The launcher remembered that it had set Wine's virtual
  desktop in settings.json, and any stale write of the settings could reset
  that, so the game kept running in a fixed-size desktop window for good.
  The launcher now marks the desktop it sets in the prefix's registry, next
  to it, and removes only a marked one; a virtual desktop set up by hand in
  winecfg is left alone. Saving the settings also writes back only the
  values that changed, so a copy kept during a download or by the window no
  longer undoes what another part of the launcher saved meanwhile (#324).
- **Minecraft Education keeps signing in after its next update.** The
  switch that keeps a school account out of Windows' account broker was
  only found in the one build the launcher had been measured on
  (1.26.33.0); any other build would stop again on "Something went wrong
  [4nsvw]" after the e-mail address. For a build it does not know, the
  launcher now reads where that switch lives out of the game's executable,
  next to two messages Microsoft's sign-in library logs from the same code,
  and still checks the running game before it changes anything. The answer
  is kept per build in `cache/msal-flights.json` (#351).
- **Minecraft Education no longer warns that the mouse will not work.** A
  first install said GameInputRedist.msi was missing and that the in-game
  mouse and controller would not work. Education does not use GameInput
  and ships none, so there is nothing to install for it; its mouse works
  without it (#351).
- **Skin packs missing from the Dressing Room now point at the sign-in
  (#396).** The free packs players look for, such as 1st Birthday and
  Timeless Toys, are no longer part of the game: they come from the
  Marketplace, belong to the Xbox account, and show under Classic Skins ▸
  Owned only while the game is signed in to Xbox Live (they download into
  `premium_cache/skin_packs`, not into the `skin_packs` folder). The
  offline warnings now say the account's skin packs are among what offline
  mode leaves out. An account linked by an earlier version, which this one
  signs out once (#386), is now told so in those words, that nothing it
  owns is lost, and how to sign in again, once even when the offline
  warning was turned off.
- **"Error Code: Drowned" now comes with its cause (#375).** Minecraft shows
  "Failed to login … Error Code: Drowned" for any Xbox Live sign-in that
  did not happen: Drowned is its name for the generic failure code, and the
  engine answers with it when the launcher could not prepare an Xbox Live
  session, whatever the reason. The reason was only in the launcher's own
  output, which no log kept, so a report showed the screenshot and nothing
  else. The launcher now writes its version and the outcome of the Xbox
  Live sign-in at the top of `minecraft.log`, with the stage, the HTTP
  status, the Xbox error code and what to do about it, and once the game
  has closed the window says why it could not sign in, under an "Xbox
  Live sign-in failed" title, instead of suggesting an older version of
  Minecraft. Not reaching Xbox Live at all
  stays a log line unless the session also hid your worlds. Since #386 the
  engine no longer renews a Microsoft token of its own, which is how a
  launcher that had prepared everything could still end at Drowned.
- **MangoHud no longer shows an absurd GPU power on cards without a power
  reading (#395).** The NVIDIA driver of some cards has no power reading
  (`nvidia-smi` shows N/A), and MangoHud 0.8.4 and older then display
  leftover memory as watts: 2278630 W with the Flatpak's MangoHud
  extension, 0.0 W with other builds that happen to leave a zero there.
  When MangoHud is on for the game (`MANGOHUD=1`, or gamescope's
  `--mangoapp`) and the driver says it has no reading for the game's card,
  the launcher now turns MangoHud's GPU power field off for that game,
  adding `gpu_power=0` after the player's own MangoHud options; the rest of
  their MangoHud setup is unchanged. A `MANGOHUD_CONFIG` that sets
  `gpu_power` itself is left as it is. MangoHud's own fix (upstream
  698bea3, in 0.8.5-rc1) shows 0 W instead.
- **Max Framerate shows what you chose, and Unlimited sticks (#202).** Since
  2.2.8 the launcher switched Minecraft's own Max Framerate off in
  `options.txt` for each session, since under Wine its wait spins a whole
  CPU core (#173), and put the value back once the game had closed. In game
  the setting meanwhile read *Unlimited*, and choosing Unlimited there could
  never stick: it looked exactly like the launcher's own change, so the old
  limit came back after the game. A player who had once set 60 stayed at
  60 FPS whatever the menu said. The launcher now leaves the setting alone
  and paces the game just under it with vkd3d-proton's limiter, which
  sleeps (60 → 59.88 FPS), so that the game's own limiter, the one that
  spins, should have nothing left to wait for. A value an interrupted
  session of an earlier version left aside goes back at the next launch.
- **Laptops with two graphics cards: doctor says which card the game used
  (#333).** On Automatic the game already renders on the discrete card: DXVK
  and vkd3d-proton rank it before the integrated one. Both cards look busy
  while it plays because the integrated card shows on the laptop screen what
  the other one draws. The launcher's warning and the Graphics card tooltip
  said the opposite; the warning now only comes with the Legacy renderer,
  which does start on the card the screen runs on. `doctor` and the problem
  report gain a "rendered on" line, read from the last launch log, once the
  engine names the device it creates (patch `0025`, native29). A `VK_DRIVER_FILES`,
  `VK_ICD_FILENAMES` or `VK_ADD_DRIVER_FILES` in the custom environment that
  names a file which does not exist, such as `/usr/share/vulkan/icd.d/
  nvidia_icd.json` inside the Flatpak, left the game with no Vulkan driver
  and it closed; such entries are now left out with a warning that points
  to Settings ▸ Advanced ▸ Graphics card.
- **"Report a problem" is offered only for what the launcher may have got
  wrong.** When PLAY stops on something the player fixes from the message
  itself (a Microsoft account that does not own the game, the ten-device
  limit, a refused Store session, a full disk, the AppArmor or SELinux
  setting that keeps Wine from starting), the error now says what to do
  and has no report button. The "does not own" error now names the usual
  causes: the copy is on another Microsoft account, or was bought for a
  console, a phone or Java only (#381, #382).
- **Three hardening gaps around the Store sign-in and the changelog.** A
  link in either changelog tab now opens only if it is http or https: the
  text comes off the network, and a `file:`, `smb:`, `ssh:` or `steam:` link
  used to go straight to the desktop's handler for it. The Store keyring,
  which holds the device credentials and the account's Passport session, is
  now 0600: Xodus writes it 0644, so the sign-in runs under a 0077 umask and
  an existing keyring is tightened the next time the launcher runs Xodus.
  A `XODUS_LOG` set in the shell no longer reaches xodus-cli, which at trace
  level logs decrypted token exchanges into `logs/store-*.log`;
  `BOL_XODUS_LOG` turns its logging on, capped at debug (#379).
- **openSUSE: "wineboot exited with status 1" now says why (#380).** A stock
  Tumbleweed runs SELinux with `selinuxuser_execmod` off, which stops Wine
  before it writes a word, and the Flatpak cannot install the
  `selinux-policy-targeted-gaming` package that Steam's and Lutris's RPMs
  pull in to turn it on. The launcher now detects this before it makes the
  Wine prefix, names it when the prefix or the game fails, lists it in
  `doctor`, and gives the command that fixes it. Wine's own errors are no
  longer silenced in the prefix log.
- **openSUSE: a game that asks to install a component it has is put down
  to SELinux (#388).** With `selinuxuser_execmod` off, Wine cannot make
  GameInput's library executable again after relocating it, so Minecraft
  reports GameInput missing even though it is installed. The Flatpak cannot
  read the setting, but the log names the refusal ("noexec filesystem?"),
  and the launcher now reads it there and names SELinux first. Where SELinux
  is not in use, the same line names a data folder on a noexec mount.
- **Ubuntu 24.04 and its derivatives: "bwrap: setting up uid map:
  Permission denied" now says why (#384).** AppArmor's
  `kernel.apparmor_restrict_unprivileged_userns` keeps bubblewrap from
  building the Steam Linux Runtime container that Proton runs in, and Steam
  only installs an exception for its own copy of that runtime. The launcher
  names the setting and the command that allows it when the Wine prefix
  cannot be made.
- **Guix and NixOS: xodus-cli no longer stops on the bundled WebKitGTK
  (#249).** When the system's WebKitGTK loads but a probe sends the sign-in
  to the bundled runtime, a bundle that cannot load or be downloaded used to
  stop every Store command; the system's library is now kept instead.
- **Guix: the Microsoft sign-in window opens instead of "WebKit encountered
  an internal error" (#249).** On Guix, glib-networking's GNOME proxy
  resolver needs the `org.gnome.system.proxy` settings of
  gsettings-desktop-schemas, and without them it stopped WebKitGTK's
  network process as soon as the page loaded. The launcher now notices and
  has WebKitGTK use the libproxy resolver for the sign-in; the game gets
  its environment back untouched. The launcher's own HTTPS requests also
  use the system's certificates when the OpenSSL Python was built against
  finds none of its own (Guix or Nix without `SSL_CERT_FILE`, or a sandbox
  that hides `~/.guix-profile`), and the doctor no longer reports "cannot
  draw" for a WebKitGTK whose libEGL is only reachable through libepoxy.
- **"Report a problem" describes the game when none is selected yet.** The
  Minecraft section of such a report read "unavailable: AttributeError"
  instead of the builds on disk.
- **Steam Game Mode: the launcher fills the screen, and the Flatpak's text
  fits in it.** Gamescope shows one window at a time and scales it to the
  screen, and nothing there resizes it: on a Steam Deck the 1120×700 window
  was stretched to 1280×800 and its text came out soft. It now opens at the
  screen's own size. The Flatpak also drew the launcher in DejaVu Sans, its
  runtime's default and a wider face than the system fonts the other builds
  get, so the launcher's name and the home tiles ran past their frames. Noto
  Sans, which the Flatpak finds among the system's fonts, now comes before
  that default.
- **A controller Steam Input has taken over is no longer handed to the game
  beside Steam's virtual pad (#389).** Steam names the controllers it drives
  in `SDL_GAMECONTROLLER_IGNORE_DEVICES`, so that games keep its virtual pad
  alone. The launcher only counted `SteamVirtualGamepadInfo` as a sign of
  Steam Input; without it, it set `PROTON_PREFER_SDL`, and the engine's
  Proton script then deleted Steam's list. The game got the physical
  controller as well, on which nothing remapped in Steam Input exists and a
  Steam Deck's back buttons mean nothing to it. Steam's list now counts too.

- **Minecraft Education's sign-in window shows the form.** It stayed an empty
  card. Education signs in through Wine's Internet Explorer, and two bugs in
  its JavaScript engine left the pages blank. The first `createElement` call
  on a page returned the function instead of an element, so the Office
  sign-in page Education opens first lost its form; engine native26 fixes the
  call (WineGDK patch 0019). The Microsoft account page also needs an `Intl`
  object, which native25 added (patch 0018), with `String.localeCompare`
  (#351).

- **Minecraft Education no longer sends a school account to Windows' account
  broker.** Right after the e-mail address, sign-in stopped on "Something
  went wrong [4nsvw]". The sign-in library in Education sends school accounts
  to the Web Account Manager, which Wine does not have, and offers no setting
  to turn that off. While Education runs, the launcher now turns the switch
  off in the game's memory, so the account signs in through the game's own
  window. It only does so after checking the bytes of a build it knows
  (1.26.33.0), and it cannot reach the game inside the Flatpak (#351).
  Engine native27 fixes what came next: the sign-in window asked Wine's
  Internet Explorer for its own window, got nothing, and stopped on
  "Something went wrong [9zj22]" (WineGDK patch 0020).

- **"Could not initialise the Wine prefix" says why.** The dialog only
  pointed at a log file. It now gives what wineboot did (timed out, exited
  with a status, left no registry) and the last lines of the log, and asks
  for a report, which carries the whole log.

- **PLAY in the window starts beside games already running.** With two
  profiles playing, PLAY refused a third game: "shared Minecraft files are
  in use by another BedrockOnLinux profile". It ran the full setup, which
  needs those files alone, even for a build already on disk. A build that is
  installed now starts beside the others, as a profile started from the
  Profiles page does; one that still has to be downloaded says that the
  other games must be closed first.

- **The first-run network question is a real dialog.** It opened as a
  column wedged between the navigation rail and the page, with the text
  squeezed into it; update and notice banners landed in the same place. The
  question is now a dialog over the window with one card per choice and the
  list of hosts inside it, and banners sit under the page title.

- **A certificate download that fails no longer stops the launch**
  ([#374](https://github.com/Wyze3306/BedrockOnLinux/issues/374)). On
  networks where `curl.se` is out of reach, setup ended at "Download failed
  after 5 attempts: https://curl.se/ca/cacert.pem". The launcher now gives
  the game this system's own certificate bundle, which holds the same roots,
  and tries the download again on a later launch.
- Buttons on the Profiles page and in the profile menu were cut off ("ew
  Window", "ename") wherever the desktop's font was wider than the fixed
  widths they were given. Nothing there has a fixed width any more.
- **Importing a .mcaddon installs its packs.** Most add-ons are a zip of
  .mcpack files rather than of the packs' folders, and the import stopped
  at "No manifest.json". Packs inside an add-on are unpacked too, a world
  bundled with one is imported as a world, a world zipped inside a folder
  of its own is lifted out so the game lists it, packs named through their
  translations (`pack.name`) get their real name, and colour codes no
  longer end up in folder names.

- **The game starts close to two seconds sooner after PLAY.** Before Wine
  starts, xodus-cli finds the game's files in the downloaded package, fetches
  the licence and decrypts the executable, and two of those steps spent most
  of their time on 4 KiB reads and writes, each handed to another thread.
  They now go through a block cache and 4 MiB buffers. From xodus-cli's
  start to the hand-over to Wine, in real launches of 1.26.52: 4.3 s down
  to 2.4 s (medians), with CPU time down from 2.5 s to 0.6 s. The decrypted
  executable is byte for byte the same.
- **Minecraft downloads and starts on Debian 12, Ubuntu 22.04 and the
  distributions built on it (Linux Mint 21, Pop!_OS 22.04, Zorin OS 17) and
  Fedora 39.** xodus-cli, which downloads the game and decrypts it at every
  launch, was linked against glibc 2.39 and stopped there on "version
  `GLIBC_2.39' not found", so only the Flatpak worked. It is now linked
  against glibc 2.31, the same floor as the game engine. It still needs
  WebKitGTK 4.1, from the system's package manager on these releases
  (`libwebkit2gtk-4.1-0` on Debian and Ubuntu): the bundled replacement is
  built on Debian 13 and needs its glibc, and the launcher now says to
  install the package instead of saying nothing helps, and keeps a system
  WebKitGTK it would otherwise have swapped for the bundle (#264).
- **Less CPU spent waiting between frames with vsync on.** With a Max
  Framerate set in Minecraft, the launcher swaps the game's own limiter,
  which holds a whole CPU core under Wine, for vkd3d-proton's. That one
  still ends every wait spinning, about a fifth of a core at 60 FPS: more
  than the game's own main thread uses in the menu. When vsync is on and the
  Max Framerate is at least the display's refresh rate, vsync already keeps
  the game at that rate, so the launcher now only turns the game's limiter
  off and adds none of its own. Measured on a 60 Hz display: the same
  60 FPS, and the game's CPU use in the menu down from 40% to 22% of a core
  (#202). On a Wayland desktop and in gamescope the launcher now paces
  vsync itself, for the reason under *The camera follows the mouse sooner*.
- **Fullscreen fills the screen with *Keep the mouse inside the window*
  on.** That setting runs the game in a Wine virtual desktop, where the
  game's title bar is one Wine draws. Switching to fullscreen took the bar
  away, but the picture stayed where it was: a white band along the top, and
  the bottom of the picture, the hotbar with it, below the screen. The game
  draws into an X window of its own, which Wine creates below the title bar
  and afterwards only resizes; the engine's fix for #78 keeps it from moving
  it. The helper the launcher runs inside Wine for that setting
  (`src/desktop-bridge.c`) now reports where the game's client area starts,
  and the launcher moves the picture there, in both directions. Measured in
  a virtual 1600×900 screen: after F11 the picture moved from 4,30 to 3,3 in
  the game's window and the white band is gone (#202).
- **Engine native23 (pre-release).** vkd3d-proton's frame limiter, which
  the launcher uses for a cap below the display's refresh rate and for
  BOL_FRAME_RATE, ended every wait with a 1 ms spin plus a sixth of the
  frame; under Wine a 0.5 ms tail is enough. Its thread drops from about a
  fifth of a core to a twentieth at 60 FPS, and from 30% to 16-21% at
  141 FPS, with steadier frame times (#202). The engine also falls back to
  fsync on kernels without ntsync, takes two Wine calls the game makes on
  every frame off its main thread (#202), and serves the XGameEvent class
  that Xbox Live grades achievements from (#152).
- **The camera follows the mouse sooner on Wayland desktops and in
  gamescope.** There Minecraft draws through Xwayland, which reports each
  frame as presented as soon as it passes it on, so with vsync on frames
  queued up unseen and each one reached the screen about four refreshes
  after the game drew it: 139 ms from moving the mouse to seeing the
  picture move at 60 Hz. The launcher now paces the game just under the
  display's refresh rate (59.88 FPS at 60 Hz), which keeps that queue
  empty: 75 ms. It costs vkd3d-proton's limiter, a twentieth of a CPU core
  at 60 FPS with engine native23, and one repeated frame every 8 seconds.
  **Settings ▸ Advanced ▸ Limit frame rate to the display** turns it off.
  A `VKD3D_FRAME_RATE` with decimals, which Proton used to turn into no limit
  at all, now reaches vkd3d-proton too. Measurements in
  `docs/INPUT-LATENCY.md` (#202).

- **The ntsync warning knows about the engine's fsync fallback.** The check
  before PLAY now counts an engine built with WineGDK patch `0014` (engine
  native23 and later) as fast on a kernel without `/dev/ntsync`, as long as
  the kernel has `futex_waitv` (Linux 5.16), and names `PROTON_NO_FSYNC` when
  that is what turns the fallback off. Measured with ntsync hidden from the
  game: the wineserver used 5% of a core in a world instead of 1.5%, and
  with `0014` it went back to the ntsync level while the game ran at 250 to
  255 FPS.

## 2.3.1 — 2026-11-11

Other players keep their own skins on servers, the Realms button of the title
screen works again, and closing Minecraft ends the session. A shortcut can now
update Minecraft before starting it, and Linesia is listed under Featured
Servers.

### Added

- **A shortcut can keep Minecraft up to date.** With **Settings ▸ General ▸
  Update Minecraft when started from a shortcut** on, a direct launch
  shortcut (or `bedrock-on-linux play`) installs the newest build of the
  edition you play before starting it, instead of staying on the build picked
  in the launcher. `bedrock-on-linux play --update` does it once. It is off
  by default, because a server that has not updated yet refuses a newer game,
  and if the update cannot be made the installed build starts as usual (#328).

### Fixed

- **Other players keep their own skins.** On servers, players and NPCs that
  joined after you sometimes showed up with a random default skin and kept
  it. The game asks Windows how much memory it is using to decide whether it
  can afford more skins, and Wine left that answer unwritten, so now and then
  the game believed it was almost out of memory. The engine (`native22`) now
  gives the real figure. Found and fixed by @ItsClairton (#292).

- **The Realms button of the title screen opens the Realms page again.** It
  answered "An error has occurred. Going back to the previous screen...". The
  launcher's own patch of the game's interface, the one that takes the "You
  need a Microsoft account" notice off the Servers and Realms tabs, handed the
  Realms pages a value of the wrong kind, and they stopped on it. The patch
  is rewritten, and a game patched by an earlier launcher is fixed at the next
  PLAY (#337).

- **Closing Minecraft ends the session again.** A couple of minutes into a
  game, its WebView2 starts `MicrosoftEdgeUpdate.exe`, which never exits under
  Wine, and Proton waits for every Wine process before it returns. So after
  the game window closed, the launcher still considered Minecraft running and
  PLAY refused to start it again. Once the game has been closed for a few
  seconds, the launcher now closes that updater (and any WebView2 process
  left behind) itself.

### Changed

- **Linesia SkyFaction is listed under Featured Servers, like a real partner
  server.** It used to sit among your own servers as a bare address. It now
  has a tile with its icon in the Featured Servers section, and its page shows
  a banner, a description, the server's address and Activities cards for what
  there is to discover there (SkyFaction, Warzone, Industry, The Great Sea),
  with the same Play button as before. The game gets its featured servers from Microsoft, so there is no
  list on disk to add to: the Servers-tab entry the launcher already writes is
  still what you join through, and the Servers tab is patched to show it as a
  featured server. If a Minecraft update changes the Servers tab too much for
  the patch, the launcher says so and Linesia goes back under your own servers.

- **The yellow text under the Minecraft logo is about Linux now.** The title
  screen picks one of the launcher's own splash lines ("I use Arch, btw!",
  "Wine not?", "sudo make me a sandwich!", …) instead of Mojang's. The
  original list is kept next to it as `splashes.json.bol-orig`.

## 2.3.0 — 2026-11-08

Signing in works again on the current Minecraft, and the downloader keeps its
Microsoft sessions alive instead of stopping two months after the Store
sign-in. The in-game sign-in patches apply to Minecraft 1.26.60 and later, a
rotated online-play token is no longer thrown away, and scrolling Settings no
longer moves the game to another graphics card. Python 3.15 is supported.

### Fixed

- **The Microsoft Store sign-in no longer hangs silently after the
  password** (#366). When Microsoft's page handed back its tokens without
  a field xodus-cli never uses, the reply was dropped and the window sat on
  *Please wait* for ever. Those fields are optional now, and
  `logs/store-login.log` records each sign-in page that loads and any reply
  it could not use, so a sign-in that still stops says where.

- **Minecraft starts and downloads again after about two months of use**
  ([#367](https://github.com/Wyze3306/BedrockOnLinux/issues/367)). PLAY and
  downloads stopped on `not implemented: Exchange token supports only singular
  token right now Fault(Fault)`. The downloader keeps two Microsoft sign-ins
  from the Store sign-in, one for this computer that Microsoft issues for 60
  days and one for the account, for 90, and it renewed neither: once the
  computer's ran out, Microsoft refused every request it signed and the
  downloader crashed on the refusal. The computer's is now signed in again
  when it has expired, or when Microsoft refuses it anyway, and the request
  tried once more; the account's is renewed in its last week without a new
  sign-in. Neither registers another device. If Microsoft still refuses, or
  the account's sign-in ran out unused, the launcher says so and asks you to
  sign in to the Microsoft Store account again, instead of "No known cause"
  or a Rust panic. Without a connection, PLAY still says that a connection
  is what is missing.

- **Scrolling Settings no longer changes the graphics card on the way past**
  ([#363](https://github.com/Wyze3306/BedrockOnLinux/issues/363)). A wheel
  turn over the *Graphics card* list while scrolling the Advanced tab picked
  the next card and saved it, so a desktop with an NVIDIA card could start
  Minecraft on the processor's integrated GPU, at single-digit frame rates,
  with nothing to say why. The lists and number fields in Settings now take
  the wheel only once clicked; otherwise it scrolls the page.

- **A revoked online-play sign-in is no longer shown as signed in** (#331,
  #360). The
  background Xbox warm-up refreshed Microsoft's token but discarded its
  rotated replacement, leaving a revoked token on disk while the account row
  stayed green. Minecraft then opened without an Xbox user and its broken
  in-game sign-in ended at an error such as *Drowned*. The replacement token
  is now saved atomically, and an explicit `invalid_grant` response marks the
  account as needing attention and offers **Sign in again**. Network and
  transient service failures do not sign the player out. Relinking retires
  only the refused online-play session; the Store/download account is kept.

- **Minecraft Preview reads its own settings, not the stable game's.** Both
  editions share one Wine prefix, but the launcher only ever looked in the
  stable game's folder. Launching Preview capped it at the stable game's Max
  Framerate, set that file's limit aside instead of Preview's (leaving
  Preview's own limiter to hold a CPU core), decided the display cap and
  fullscreen fix from the stable game's vsync and fullscreen settings, and
  never added the default servers to Preview's list. Each folder is also seen
  once now, not twice through Proton's `users/<login>` link.

- **The online-multiplayer safety warning stays off for signed-in players.**
  The launcher only switched it off in the signed-out profile's settings,
  while a signed-in game reads its account's own file, so the warning kept
  coming back. Every profile's file is patched now, Preview's included.
  Worlds, packs and skins imported from the launcher while Preview is
  selected also go to Preview's folder rather than the stable game's.

- **PLAY from the launcher works on Python 3.15** (#356). Python 3.15 imports
  parts of its standard library lazily, and once PySide6 had replaced the
  import function those names never resolved: PLAY stopped on
  `'lazy_import' object is not callable`. The launcher now turns lazy
  imports off before it imports anything, as Python 3.14 behaved.
- **The in-game sign-in patches apply to Minecraft 1.26.60 and Preview
  1.26.70 again.** Their UI bundle calls its hooks directly, which moved it
  past both anchors: the Servers tab went back to "You need a Microsoft
  account", the in-game Sign-in link to "Failed to log in", and `doctor`
  said `sign-in ui: NOT PATCHED`.

## 2.2.10 — 2026-10-27

Minecraft starts and downloads again after Microsoft changed its sign-in
token, and Minecraft Preview 1.26.70 starts on the new engine, native21.
PLAY reaches the game sooner and says why when Microsoft refuses the
licence, PlayStation controllers work in the game, and old server resource
packs no longer fill the disk.

### Fixed

- **PLAY reaches the game about a second sooner.** Every launch rewrote a
  handful of values in the Wine registry and rescanned the whole of
  `system.reg` for each one, about 100,000 lines in a played-in prefix: over
  a second on its own. The file is now read into its sections once. The
  Microsoft token refresh, a round trip that nothing needs until the Xbox
  sign-in, also runs while the prefix is prepared instead of before it.
  Measured from PLAY to the game process: about 2.4 s before, 1 s after.

- **A missing system locale that costs seconds at every start is named.**
  The Steam Linux Runtime always needs `en_US.UTF-8` beside the player's own
  locale, and when the system lacks one it rebuilds them all at each launch:
  3 to 6 seconds more before the game window on a French desktop with only
  `fr_FR.UTF-8` installed. PLAY now says which locale is missing and how to
  add it once.

- **Minecraft Preview 1.26.70 starts**
  ([#274](https://github.com/Wyze3306/BedrockOnLinux/issues/274)). It asks
  for a newer Gaming Services than the engine reports and quit at once,
  without a window or a message, on some launches and not others: the switch
  that skips that check was read through uninitialised variables. Engine
  native21 reads it correctly and no longer refuses such a build at all; it
  notes the difference in the log and lets the game start. Measured: the
  Preview's window opened on 7 launches out of 7, against 0 out of 5
  before.

- **A licence Microsoft refuses is reported instead of PLAY doing nothing**
  ([#345](https://github.com/Wyze3306/BedrockOnLinux/issues/345)). When the
  licensing service answered with something other than a licence, the game
  never started and the launcher came back without a word. PLAY now ends
  with the refusal, Microsoft's reason when the downloader gives one, and
  what to do about it.

- **The launcher no longer hides while the game runs on an ordinary
  desktop** ([#293](https://github.com/Wyze3306/BedrockOnLinux/issues/293)).
  It took any `GAMESCOPE*` property on the display's root window for Steam
  Game Mode and stepped aside, but the Steam client leaves its own
  `GAMESCOPECTRL_*` properties there on a normal desktop too. Only the
  properties Gamescope itself writes count now.

- **Injected clients on the Legacy renderer**
  ([#291](https://github.com/Wyze3306/BedrockOnLinux/issues/291)). Flarial
  and similar clients draw through Direct3D 12, which the Legacy
  compatibility renderer does not use, so their menu never appeared. PLAY now
  says so when automatic injection is on with Legacy.

- **Minecraft starts and downloads again**
  ([#322](https://github.com/Wyze3306/BedrockOnLinux/issues/322)). Since
  2026-10-12 every PLAY ended at once with `request error: error decoding
  response body for url (https://licensing.mp.microsoft.com/v7.0/licenses/content)`.
  Microsoft changed the format of the sign-in token the licence request
  carries, and the licensing service refused the old way of sending it
  (`401 InvalidMsaTicketFormat`), so the content key that decrypts the game
  never arrived. The downloader now sends the token in the form the service
  accepts. A refused licence request also says why now, with the HTTP status
  and Microsoft's reason, instead of "error decoding response body".

- **DualSense and DualShock 4 controllers work in the game**
  ([#57](https://github.com/Wyze3306/BedrockOnLinux/issues/57)). In the
  game, a PlayStation controller only moved the mouse with its touchpad,
  with or without Steam Input: Wine handed Minecraft the controller's raw
  Sony input, which the game does not read as a gamepad. The settings the
  launcher used to turn that off only work with Proton's own Wine, not with
  the engine the launcher installs. PLAY now sets the option this engine
  reads, so the controller goes through SDL and reaches the game as an
  Xbox-style gamepad (or, with Steam Input on, only Steam's virtual pad
  does). `BOL_HIDRAW=all` turns it off.

- **The fullscreen fix, the virtual-desktop bridge and DLL injection run
  on systems without libunwind**
  ([#324](https://github.com/Wyze3306/BedrockOnLinux/issues/324)). These
  small Windows programs run with the engine's Wine beside the game, but
  without the engine's own libraries, so on a system that has no
  `libunwind.so.8` of its own, such as Guix, each one stopped at once with
  "could not load ntdll.so". A fullscreen start then stayed stretched or
  framed. They now get the same libraries as the game.

- **A refused Microsoft sign-in is no longer blamed on the Xbox profile**
  ([#331](https://github.com/Wyze3306/BedrockOnLinux/issues/331)). When
  Microsoft refuses the sign-in saved on the computer, PLAY said "Xbox Live
  rejected this Microsoft account" and sent people to xbox.com to fix a
  profile Xbox Live had never been asked about. It now says the saved
  sign-in was refused and to sign out and sign in again.

- **Drop-down lists are readable in the light theme**
  ([#332](https://github.com/Wyze3306/BedrockOnLinux/issues/332)). On a
  dark desktop, the list a drop-down opens, such as **Graphics card**, kept
  the desktop's dark background under the light theme's dark text. Those
  lists, right-click menus and tooltips now take the launcher's own colours,
  in either theme and on any desktop.

- **Old versions of server resource packs no longer pile up.** Every pack
  version a server sends stays unpacked in the prefix's
  `Temp/Minecraft Bedrock/minecraftpe/packcache`. On Windows the system's
  cleanup of temporary files keeps that in check; under Wine nothing does.
  After a week of play, one prefix held 4.8 GB in 300,000 files, 28 versions
  of a single server's UI pack among them. Before each launch, the launcher
  now removes a pack version when a newer version of the same pack is cached
  and the old one has not been written to for 7 days, the age Windows gives
  temporary files. The newest version of every pack stays, so nothing a
  server sends today is lost. On that prefix this frees 4.2 GB once the
  week has passed.

### Packaging

- **Engine native21.** It differs from native20 only in xgameruntime's
  Gaming Services version check (WineGDK patch `0012`). Built and attested
  by the release workflow: archive
  `e98512e74b1c3f930fdd213b24ac4a01abfa3a6336276076a509530c540b2b13`.
- The Minecraft downloader is the reviewed `64d39eb87a56-p7`, and the
  release workflow checks that it is published before it releases the
  launcher. Downloader updates are built for review first, then published
  together with the launcher once they are merged.

## 2.2.9 — 2026-10-09

Your worlds are now backed up before another Minecraft version opens
them, the graphics card the game runs on can be chosen, and the `.deb` and
`.rpm` update themselves. Fullscreen starts are no longer stretched, the
Microsoft sign-in draws on systems without a usable EGL, and a new install
finds its online-login components again.

### Added

- **The `.deb` and `.rpm` update themselves**
  ([#294](https://github.com/Wyze3306/BedrockOnLinux/issues/294)). **Update
  now**, and `bedrock-on-linux update`, used to send a package install to the
  releases page to download the new file by hand. When the release's own
  package installed the launcher, which the package database says, the
  launcher now downloads the new `.deb` or `.rpm` and checks it against the
  release's SHA-256 list. It then installs it with `apt-get` or `dnf` (zypper
  and plain `rpm` too) behind the system's password prompt, and offers to
  restart. A cancelled prompt leaves the package downloaded and says how to
  install it by hand. A package someone else built, such as a distribution's,
  is still left to its package manager.

- **A BetterRTX preset manager**
  ([#166](https://github.com/Wyze3306/BedrockOnLinux/issues/166)).
  **Settings ▸ Tools ▸ BetterRTX** and `bedrock-on-linux betterrtx` list the
  presets published on bedrock.graphics, install one or a `.rtpack` into the
  selected Minecraft version, and restore the game's own ray tracing
  shaders. A preset replaces three compiled materials, and the game loads
  only materials of its own format. The launcher reads that format from the
  game's files and from the preset's before writing anything, and refuses a
  preset made for another version: today's presets are format 25, made for
  1.26.40, and 1.26.52 loads format 26. The originals are kept beside the
  build, and nothing is written while the game runs.

- **Settings ▸ Advanced ▸ Graphics card picks the GPU Minecraft renders on**
  ([#275](https://github.com/Wyze3306/BedrockOnLinux/issues/275)). A laptop
  starts every program on its integrated GPU unless told otherwise, so the
  game could run on an Intel iGPU beside an idle GeForce. The setting lists
  the computer's cards, read from sysfs without loading a graphics driver. A
  chosen card is asked for with the variables GNOME and KDE set for *Launch
  using Discrete Graphics Card*: Mesa's device selection, which then shows
  the game that card alone, `DRI_PRIME`, and NVIDIA's offload layer for a
  GeForce. Left on *Automatic* on a laptop whose display runs on its
  integrated GPU beside a discrete one, PLAY says where the choice is.

- **Bedrock Editor opens from the launcher**
  ([#286](https://github.com/Wyze3306/BedrockOnLinux/issues/286)). Mojang's
  world-building tool is part of the game, started with the protocol URI a
  Windows shortcut to `minecraft:?Editor=true` hands it. **Settings ▸ Tools ▸
  Open Bedrock Editor**, the *Open Bedrock Editor* action of the app menu entry
  and `bedrock-on-linux play --editor` now start the selected version that way,
  Store builds included: the URI follows the decrypted executable.

- **Your worlds, settings and servers follow you from one Minecraft version
  to the next, and can be restored.** Every Minecraft build already opened the
  same data, but nothing showed it, and a version change could leave it looking
  lost. Three things are fixed:
  - **Automatic backups.** Before a version other than the last one opens your
    data, PLAY copies everything you made in that edition (worlds, settings,
    the Servers tab, skins and packs) into a backup. The copy matters: a world
    a newer version has opened is upgraded for good, and one an older version
    opens may not load. The last five are kept, and **Settings ▸ Versions ▸
    Backups of your worlds** restores any of them. A restore first backs up
    what it replaces, so it can be undone.
  - **Preview starts from your worlds.** Minecraft Preview keeps a data folder
    of its own: Mojang separates it on purpose, so that a world it upgrades
    never reaches the stable game. It used to open empty. The first Preview
    launch now offers to copy your Minecraft worlds, settings and servers into
    it. It is a copy, and the originals stay with Minecraft. The same section
    can make the copy later.
  - **A session played signed out is explained.** A Minecraft version that
    does not sign in opens the signed-out profile, which has none of your
    worlds, settings or servers, and that reads as "everything stayed on the
    old version". When the game ran that way while your account's data was
    there to be missed, the launcher says so once the game closes: nothing was
    lost, and it all comes back once the game signs in.

### Fixed

- **A new install finds its online-login components again.** The OpenSSL
  XCurl set, which carries Minecraft's PlayFab traffic and the RNG DLL the
  Wine prefix starts with, is downloaded from the release it was uploaded
  to. The launcher looked for it among the 30 newest releases only, and
  after 30 more were published it ended with "asset
  'openssl-xcurl-set-504bb166e4e7.tar.gz' not published yet" on every
  computer that had not downloaded it before. It now searches every
  release, and so do the Microsoft Store downloader and its WebKitGTK
  runtime, which were next in line.

- **A game set to fullscreen that comes up windowed is switched to
  fullscreen** ([#316](https://github.com/Wyze3306/BedrockOnLinux/issues/316)).
  Sometimes Minecraft reached its menu in its windowed mode although its
  settings asked for fullscreen, its framed window as large as the screen. The
  window manager's title bar and border then showed as a strip along the top
  and the left, the rest of the picture ran off the screen, and the game
  behaved as a window. Once the menu is up, the helper that already resizes a
  fullscreen start (#283) now recognises that frame and presses F11 for the
  player. The game's own switch then resizes its picture. Checked on a
  virtual display: a windowed game sized to the screen went fullscreen and
  reallocated its picture at 1600×900. A window that the window manager keeps
  below its own title bar, as a normal maximized window is, is left alone.

- **The AppImage starts Store builds without a Python on the system.** Every
  Minecraft from the Store starts through a small script between xodus-cli
  and Wine. It began with `#!/usr/bin/env python3`, which looks for the
  system's Python. The AppImage carries its own and puts nothing on `PATH`,
  so on a system without Python the game could not start. The script now
  names the launcher's own interpreter. It falls back to `env python3` only
  when that path cannot be written in a `#!` line.

- **The Xbox Live DLLs from a third party are checked before they go into
  the game.** `libHttpClient.GDK.dll` and `XCurl.dll` come from a release
  tagged `v0.0.0` in another project's repository. Files can be uploaded to
  that tag again, and the launcher copied whatever it served into the game,
  where it runs. They are now pinned to the SHA-256 of the files every
  install has used since June, as is the MinGW libcurl package of the
  GE-Proton path. A changed file is refused instead of installed, and copies
  already in the cache that match keep being used.

- **A build on disk starts whatever the build index says.** The list of
  Minecraft builds comes from a third party's index (GdkLinks), and PLAY read
  it even for a build already installed. A build the index stopped listing
  was swapped for the newest one, with a download nobody asked for. With the
  index out of reach and no copy of it cached, PLAY failed outright. An
  installed build now starts without the index, and the version picker lists
  the builds on disk whether the index names them or not.

- **An interrupted restore can no longer cost a world.** Restoring a backup
  copies it in beside the current data, then swaps the two folders with two
  renames. A launcher stopped between the renames left the player's data
  under a temporary name. If the game then started, it made a fresh, empty
  Users folder in its place, and the next restore deleted the player's data
  as a leftover. PLAY now finishes or undoes an interrupted swap before the
  game opens the folder. The player's data goes back, and anything the game
  saved in the fresh folder is kept as a backup that says so. On the
  previous code, the test that reproduces this loses the world.

- **A program that crashed no longer reads as a GPU fault.** The kernel
  reports a crashed program as "traps: wineserver[4242] general protection
  fault …", in the same words as one of its own faults. Within 40 lines of
  ordinary amdgpu or i915 messages, one of those blocked PLAY as a GPU
  failure until a reboot. Only the kernel's own faults count now.

- **Moving the data folder to another drive fails cleanly.** A copy cut short
  between two filesystems, by a full drive for instance, had its partial
  copy moved back *into* the original folder (`games/games`). A deletion cut
  short after a complete copy lost the files it had already deleted. Each
  move now knows whether its copy completed, and undoes itself accordingly.
  The world backups also move with the rest of the data now.

- **Launcher updates are checked against the release before they are
  installed.** The AppImage and the `.pyz` resumed an interrupted download
  under a name that did not carry the version. An update to another release
  could therefore finish with half of each, and nothing checked the result
  before it replaced the running launcher. Each download is now named for
  its release and checked against the release's SHA-256 list.

- **Versions with a three-digit minor are named right.** The game's
  manifest writes 1.21.120.4 as `1.21.12004.0`, and the launcher read
  1.21.12.4 out of it. The patch number is its last two digits.

- **`BOL_FRAME_RATE=inf` means no cap** instead of failing the launch with
  an OverflowError.

- **On an ARM computer, the launcher says what x86-64 programs need**
  ([#250](https://github.com/Wyze3306/BedrockOnLinux/issues/250)). The
  launcher is Python and starts anywhere, but the game, the Wine engine,
  xodus-cli and the WebKitGTK runtime are x86-64. On ARM they run only through
  an x86-64 emulator the kernel hands them to (FEX-Emu, Box64 or qemu-user,
  registered with binfmt_misc). Without one, the first of them failed with
  "Exec format error", which reached the player as a missing WebKitGTK or an
  engine that would not start. Setup now stops first and says to install
  FEX-Emu or Box64. `doctor` has a `cpu` line, which names the emulator when
  there is one. Running through an emulator remains untested.

- **Minimizing Minecraft with *Keep the mouse inside the window* on clears
  the screen** ([#189](https://github.com/Wyze3306/BedrockOnLinux/issues/189)).
  That setting runs the game in a Wine virtual desktop as large as the
  screen, and the game's title bar is one Wine draws inside it. Its minimize
  button shrank the game to a small bar in the desktop's corner, and the
  desktop stayed over everything with the game's last frame on it. A small
  helper run inside Wine (`src/desktop-bridge.c`) now tells the launcher when
  the game is minimized. The launcher then minimizes the desktop's window,
  as the window manager's own button would. When that window is back on
  screen, from the taskbar like any other, the game is restored in it.
  Checked with the game on a virtual display: the screen is clear while the
  game is minimized, and the game comes back maximized and drawing.

- **The Microsoft sign-in draws on systems whose EGL cannot open a display**
  ([#273](https://github.com/Wyze3306/BedrockOnLinux/issues/273)). The
  bundled WebKitGTK runtime was 2.52, which draws every page through EGL, even
  without a GPU. Its page process aborted when the system's EGL could not open
  a display (libglvnd with no EGL vendor installed, or a Mesa built without
  EGL), and the window stayed open and blank. The runtime is now built from
  WebKitGTK 2.54, which Debian published in trixie-security on 2 October. It
  draws the page with no EGL display at all, and brings the security fixes of
  the 2.54 series. A system WebKitGTK older than 2.54 is asked the same two
  questions WebKitGTK asks its EGL; when there is no display, the sign-in uses
  the bundled runtime instead, and `doctor` says so. Should a WebKitGTK still
  give up, the line its page process prints closes the window and says what
  to install. Reproduced on a virtual display with the EGL vendors hidden:
  2.52 left a grey window, 2.54 drew Microsoft's page.

- **The bundled WebKitGTK runtime follows a session to another runtime
  directory.** The launcher points the runtime's helper processes at a
  directory under `XDG_RUNTIME_DIR`, or under `/tmp` when that variable is
  unset, by rewriting a path inside the library. The rewrite stayed in the
  library, and the next launch looked only for the original path. A session
  with another runtime directory, or none, then failed with "the bundled
  WebKitGTK does not carry the expected helper path". The launcher now
  recognises its own earlier rewrite and moves it again.

- **The XCurl request log lands in the logs folder.** With *Advanced
  diagnostics* on, the XCurl shim records one line per HTTP request the game
  makes: curl's result, the HTTP status and the URL, plus the answers of the
  social and Realms services. It wrote them into the game's folder, where
  nobody looks for a log and where the file grew with every session. Each
  session's `xcurl.log` now moves to the logs folder when the game closes, next
  to `minecraft.log`. It is the file that tells a Realms Hub upload failing
  with "check your internet connection"
  ([#163](https://github.com/Wyze3306/BedrockOnLinux/issues/163)), or Realms
  greyed out ([#313](https://github.com/Wyze3306/BedrockOnLinux/issues/313)),
  apart from a request the service refused.

- **Started in fullscreen, Minecraft is no longer stretched and the mouse
  lines up** ([#283](https://github.com/Wyze3306/BedrockOnLinux/issues/283)).
  The game shows its window maximized, creates its frame at that window's
  size, 848 rows on a 900-row screen once the window manager has drawn its
  title bar, and only then makes the window fullscreen. It records the new
  size but never resizes its frame, so the picture was stretched over the
  screen and every click landed where the unstretched picture had the button.
  Toggling fullscreen in game fixed it until the next start. The game does
  resize for any later change of size, so once its menu is up the launcher
  now sends its window one, a row shorter and then the real size, through a
  small helper run inside Wine (`src/fullscreen-nudge.c`). The helper is aimed
  at the game's window, never at whatever has the keyboard, and only at a
  window that covers its screen. Measured: the game then reallocated to
  1600×899 and 1600×900, and its buttons are drawn at their native size again.
  `BOL_FULLSCREEN_NUDGE=0` turns it off.

- **Automatic DLL injection waits for the main menu**
  ([#281](https://github.com/Wyze3306/BedrockOnLinux/issues/281)). It waited
  for the game's window and the configured delay, but the window opens on the
  loading screen, 13 seconds before the menu on a warm start and over a minute
  before it on a cold one. A client was loaded mid-startup, which a manual
  injection never does, and that is where Flarial's automatic injection lost
  the mouse while its manual one did not. The game writes the feature flags
  it fetches right after drawing its menu, and the injection now waits for
  that too. Measured with a DLL that records when it is loaded: the window
  appeared at 21:18:15, the injection used to come at about 21:18:21, and it
  now came at 21:18:28, with the menu on screen at 21:18:29. A game that never
  writes them is injected anyway, 150 seconds after its window.

- **Starting Minecraft without a network says why it cannot**
  ([#308](https://github.com/Wyze3306/BedrockOnLinux/issues/308)). A game
  downloaded from the Microsoft Store stays encrypted on disk, and xodus-cli
  fetches the key that decrypts it from Microsoft at every launch. With no
  connection that ended in a Rust panic in the log and a game that closed at
  once. The launch now ends as *Minecraft could not start*, saying that the
  game needs an internet connection to start, single-player included. The
  README no longer says single-player works offline.

- **The Microsoft Store sign-in works where the system's WebKitGTK has no
  TLS support** ([#249](https://github.com/Wyze3306/BedrockOnLinux/issues/249)).
  WebKitGTK speaks TLS through a GIO module, glib-networking's, that GIO looks
  for at run time. A Nix or Guix WebKitGTK reached outside the wrapper that
  points GIO at it loads fine, and then the sign-in window shows only "TLS
  support is not available". Before using the system's WebKitGTK, the
  launcher now asks the GIO that library loads, in the environment xodus-cli
  gets, whether it has a TLS backend. When it does not, it uses its bundled
  WebKitGTK runtime, which carries its own, and `doctor` says so.

- **`bedrock-on-linux optiscaler` works from the portable .pyz.** The .pyz
  started the launcher's command line itself, which has no `optiscaler`
  command, so `optiscaler install` answered "invalid choice", and an
  OptiScaler installed some other way was not applied when the launcher
  started. Every way of starting the launcher now goes through the same
  entry point.

- **The portable .pyz comes back after updating itself.** *Restart now*
  took the .pyz for a launcher started with `python3 -m bol`, restarted it
  that way, and Python could not find the launcher outside the archive: the
  window closed and nothing came back.

- **Switching profile under Nix or Guix no longer stops at a Python error.**
  The new window was started by handing the `bedrock-on-linux` found on
  `PATH` to Python, and the wrapper both install under that name is a shell
  script. It is now run directly.

- **The Legacy compatibility renderer keeps Minecraft's own Max Framerate**
  ([#314](https://github.com/Wyze3306/BedrockOnLinux/issues/314)). Since
  2.2.8 the launcher holds the player's limit through vkd3d-proton and sets
  the game's own limiter aside for the session. Proton leaves vkd3d-proton
  out altogether for the legacy renderer, so on the older GPUs that need it
  nothing held the limit any more, and the game ran unpaced from its splash
  screen on. There, the game now keeps pacing itself, as it did before 2.2.8.
  A limit that a session cut short left set aside, by a hard reset or a
  killed launcher, now goes back before the next game starts. Going back to
  an older launcher did not restore it: those do not know where it was kept.

- **The game may use swap again on machines with less than 6 GiB of RAM**
  ([#314](https://github.com/Wyze3306/BedrockOnLinux/issues/314)). 2.2.8
  keeps Minecraft's memory out of swap while it runs. Where the game and the
  desktop do not fit in RAM together, that left the kernel nothing to reclaim
  but program code and the page cache, the game's and the desktop's, and the
  whole machine could freeze where the game used to slow down. The guard now
  applies from 6 GiB of RAM, twice what Minecraft settles at with a world
  loaded; below that, the game swaps as it did before 2.2.8.

- **The update notice gives a Flatpak install the command that updates it**
  ([#315](https://github.com/Wyze3306/BedrockOnLinux/issues/315)). The
  README installs the Flatpak with `--user`. A new bundle installed without
  it became a second, system-wide copy, and the menu kept starting the
  per-user one, still at the old version. *Update now* now names the bundle
  and the exact command, `flatpak install --user` or `--system` according to
  where the running copy is installed. The README says how to remove a copy
  installed the other way.

- **Shutting down with Minecraft open no longer blocks the next PLAY.**
  Every first launch after such a reboot was refused as an "Unsafe graphics
  session" until the GPU incident was acknowledged. The launcher records each
  game session so that a hard lock leaves a trace, and clears the record once
  the game has closed. At poweroff, systemd stopped the launcher a moment
  before the game, and the record outlived a game that had closed normally
  two seconds later. A SIGTERM or SIGHUP received while Minecraft runs now
  waits up to 20 seconds for the game to close, so the record is cleared,
  and the launcher then stops with the signal it was sent. A session that
  does not close within that time keeps its record, as before. Steam's
  *Exit game* sends SIGINT and then SIGKILL four seconds later, and that is
  unchanged: a record left that way is still cleared by the next PLAY in the
  same boot. On a Wayland session the launcher window can still be closed
  with its compositor before the game has closed.

- **`BOL_ALLOW_UNSAFE_GPU=1` gets past an interrupted launch.** The override
  let the safety check through, and then the launch stopped at the old
  record anyway with "still marked interrupted", so the documented way
  around the block never worked for it. The record is now replaced with a
  warning that the start is at the player's own risk. The warning also names
  any driver fault the record was hiding from the check. When Steam starts
  the launcher, the refusal says where the variable goes in a shortcut:
  `BOL_ALLOW_UNSAFE_GPU=1 %command%` at the start of its launch options. In
  the Target field, Steam takes `env BOL_ALLOW_UNSAFE_GPU=1 …` as the name of
  a program that does not exist, and the shortcut starts nothing.

- **Answering Yes to "Minecraft could not start" starts Minecraft.** After
  the acknowledgement, PLAY carries on by itself and runs every safety check
  again. Before, the player had to press PLAY a second time. The refusal for
  an interrupted launch no longer tells the player to reboot when they
  already have, or to repair a driver nothing says is broken.

- **Restarting into an update no longer blocks PLAY.** When an update
  finished while Minecraft was running, *Restart now* replaced the launcher
  on the spot. The game session it was watching never reached the step that
  clears its GPU safety record, and the restarted launcher, which keeps the
  same process ID, took that record for a session of its own still running:
  every PLAY was refused as "still marked active in this launcher" until the
  launcher was quit and started again. The restart is now offered once the
  game has closed.

### Packaging

- **A `pyproject.toml`, for distributions to build the launcher with their
  own Python tooling**
  ([#306](https://github.com/Wyze3306/BedrockOnLinux/pull/306)). The wheel
  installs the `bedrock-on-linux` command, the desktop entry and the icon,
  which is now `data/bedrock-on-linux.png`, the name the icon theme uses;
  `data/icon.png` stays as a link to it. Contributed by
  [@apteryks](https://github.com/apteryks), who packages BedrockOnLinux for
  Guix. On top of it, the wheel carries the DLL injector, declares the
  modules the launcher would otherwise pip-install on first start, finds its
  icon under the prefix it was installed to, and leaves updates to pip or to
  the package manager instead of writing a .pyz over pip's script.

- **The Nix flake gets PySide6 from the binary cache again**
  ([#309](https://github.com/Wyze3306/BedrockOnLinux/pull/309)). It asked
  for Python 3.12, and cache.nixos.org no longer carries PySide6 for it on
  current nixos-unstable, so every update of nixpkgs meant building PySide6
  from source. The flake now uses nixpkgs' default Python, 3.14, with
  PySide6 6.11; the test suite passes on Python 3.14. Contributed by
  [@silverhadch](https://github.com/silverhadch).

- **`packaging` is no longer a dependency.** The CustomTkinter window
  needed it, and nothing has imported it since the move to PySide6 in
  2.2.2. It was still on the list of modules the launcher checks on
  start, so on a host without it the launcher pip-installed its pinned
  GUI toolkit on top of the one already installed. The AppImage, .deb,
  .rpm and Flatpak no longer bundle it, and the flake and
  `pyproject.toml` no longer ask for it.

## 2.2.8 — 2026-10-04

### Added

- **Experimental OptiScaler integration for Minecraft RTX**
  ([#276](https://github.com/Wyze3306/BedrockOnLinux/pull/276)).
  `bedrock-on-linux optiscaler install` downloads a pinned, checksummed
  OptiScaler v10 build — nothing is bundled — and attaches it to the active
  Minecraft build, so the game's own DLSS input can feed XeSS or FSR, and
  OptiFG frame generation, on GPUs that are not NVIDIA's. It copies the
  game's own `nvngx_dlss.dll` to `nvngx.dll`, which is what makes Minecraft
  offer its Upscaling switch under Wine. Off unless installed; `optiscaler
  disable` and `uninstall` take it back out. See
  [docs/OPTISCALER.md](docs/OPTISCALER.md). Contributed by
  [@darrenintr](https://github.com/darrenintr).

### Fixed

- **Minecraft's own Max Framerate no longer holds a whole CPU core**
  ([#173](https://github.com/Wyze3306/BedrockOnLinux/issues/173)). The
  game waits for each frame's deadline by polling for window messages, and
  under Wine every empty poll is a `sched_yield` between two `getrusage`
  calls. Measured in a loaded world at 60 FPS, vsync on, on a 144 Hz display:
  the main thread, the one that builds every frame, sat at 99% of a core,
  about 70 points of it in the kernel. The launcher used to warn about this
  only with vsync off, on the assumption that vsync makes the game wait in
  its present call instead. It does not while the cap is below the display's
  refresh rate. The launcher now holds the player's own limit through
  vkd3d-proton, whose limiter sleeps. For the
  length of a session the setting reads *Unlimited* in game, and the
  player's value goes back into `options.txt` once the game has exited. A
  value chosen in game during the session is kept instead. The frame rate
  is the player's, only the wait is cheaper. `BOL_FRAME_RATE=0` leaves the
  game to pace itself.

- **The game's memory stays in RAM while it runs.** A desktop that runs short
  of memory pages out what was touched least recently. In a game, that is
  the world behind the player, and the whole game while its window is in the
  background. Every page then comes back through a major fault on the thread
  that needs it. Measured on a 16 GiB desktop with 13 GiB already in swap,
  with the GPU at 7-20% throughout:
  - 27,203 major faults in three seconds after coming back to the game;
  - frames of up to 983 ms;
  - one stretch of about 30 seconds without a single presented frame.

  Where the user's systemd can enforce it, the launcher now starts the game
  in a scope that may not use swap at all (`MemorySwapMax=0`, no privilege
  needed), so reclaim falls on the page cache and on other programs. Whether
  that works is probed at every launch through the game's own environment.
  A Flatpak, a host without systemd, or a memory controller that is not
  delegated starts the game exactly as before. `BOL_ALLOW_GAME_SWAP=1` turns
  it off.

- **A controller that Steam Input drives moves the launcher's highlight once
  per press** ([#288](https://github.com/Wyze3306/BedrockOnLinux/issues/288)).
  With Steam Input on — Game Mode on a Steam Deck, Big Picture anywhere — a
  PlayStation controller reached the launcher twice: as itself, *Wireless
  Controller*, and as the virtual *Microsoft X-Box 360 pad* Steam feeds on its
  behalf. Every press counted twice, and turning Steam Input off fixed the
  launcher only to lose the controller in the game. Steam names the
  controllers it has taken over in the environment of everything it starts,
  `SDL_GAMECONTROLLER_IGNORE_DEVICES`, so that programs keep its virtual pad
  alone; the launcher now reads that list the way SDL does. Started outside
  Steam, nothing changes.

- **A licence Microsoft refuses at PLAY is shown in a dialog**
  ([#280](https://github.com/Wyze3306/BedrockOnLinux/issues/280)). When the
  account had reached its limit of ten Microsoft Store devices, the game did
  not start and the launcher said why only in its activity log, so PLAY
  looked as if it had done nothing. The launch now ends as *Minecraft could
  not start*, with the reason and the page where devices are removed,
  https://account.microsoft.com/devices/content; a shortcut that starts the
  game without the window shows it as a desktop notification.

- **Exporting works: structure blocks, worlds, the album**
  ([#167](https://github.com/Wyze3306/BedrockOnLinux/issues/167)). Every
  export Minecraft offers asks Windows for its save dialog,
  `Windows.Storage.Pickers.FileSavePicker`, and the engine had none: the
  request failed as a class that is not registered, and a structure block's
  export — like *Export World* — stayed on its loading screen for ever, with
  no file written. The engine (native19) now implements it: the dialog opens
  where the game suggests, with the file name and the file type it asks for,
  asks before replacing a file, and hands the chosen file back to the game.
  The launcher registers the class in the Wine prefix before every launch,
  since Wine would not add it to an existing one. Checked with a program that
  asks for the dialog exactly the way Minecraft does: the file is created and
  its path handed back, an existing file is left intact, and a dismissed
  dialog returns nothing.

- **A Microsoft Store sign-in that was only half kept is asked for again,
  instead of ending the download on `NotFound`**
  ([#260](https://github.com/Wyze3306/BedrockOnLinux/issues/260)). The
  downloader keeps the Store session in a keyring, and a license request
  reads the account from it as well as its tokens. The launcher counted the
  tokens alone as a sign-in, so a keyring holding them without the account
  started the download anyway, which died at 0 % on *called
  `Result::unwrap()` on an `Err` value: NotFound*, on every mirror in turn.
  Reproduced by deleting that one entry from a copy of a working keyring. The
  launcher now requires both, and offers the Store sign-in when either is
  missing.

- **The Minecraft downloader follows Xodus upstream again.** It moves to
  xodus-gaming/xodus@64d39eb, 24 commits past the one it was pinned to:
  malformed and oversized licensing replies are handled instead of taking
  the download down, a length underflow in the licence parser is guarded,
  DisplayCatalog replies it could not parse are read, and the MSIXVC reader
  behind every download and launch was reworked. The launcher's patches are
  carried on top, and a fifth joins them for
  [#260](https://github.com/Wyze3306/BedrockOnLinux/issues/260): a keyring
  missing any part of the Store session — the device's or the account's —
  now ends the download on *not logged in: … sign in again*, which the
  launcher answers with the Store sign-in, instead of a panic. Checked here
  end to end: licensing, a full download of 1.26.52.3, and the decryption
  every launch goes through, which gives the same executable, byte for
  byte, as the previous build. Xodus now needs Rust 1.98 to build.

- **The launcher gives back disk space it never used again**
  ([#289](https://github.com/Wyze3306/BedrockOnLinux/issues/289),
  [#295](https://github.com/Wyze3306/BedrockOnLinux/issues/295)). Two kinds
  of leftovers went unnoticed. Launchers before 2.1 downloaded every
  Minecraft version as a zip of about 1.3 GB and kept it in their cache once
  it was extracted; nothing has read one since Minecraft comes from Microsoft
  through Xodus. And the first engine update set aside a copy of every
  system DLL of the Wine prefix it refreshed — some 1,100 of Wine's own
  files, 1.1 GB on the machine this was measured on — which nothing ever put
  back. Both go at the next PLAY. Copies of DLLs that did not come from the
  engine, such as DXVK's and vkd3d-proton's, are kept, and no world, pack or
  setting is touched.

- **The password prompt of the first Store sign-in is explained before it
  appears** ([#297](https://github.com/Wyze3306/BedrockOnLinux/issues/297)).
  Xodus registers the PC as a Microsoft Store device the first time, as
  Windows does, and reads the firmware's system information for it
  (manufacturer, model, serial number and UUID). Only root can read that
  record, so it asks through pkexec, and the desktop showed a password
  prompt for `cat /sys/firmware/dmi/entries/1-0/raw` that nothing explained.
  The launcher now says what the prompt is and that cancelling it is fine:
  the PC is then registered without that record, as it always is in the
  Flatpak.

- **The graphics-safety block says how to apply its override**
  ([#301](https://github.com/Wyze3306/BedrockOnLinux/issues/301)). It ended
  on a bare `BOL_ALLOW_UNSAFE_GPU=1`, which only works in the launcher's own
  environment: `flatpak run` passes nothing from the calling shell into the
  sandbox, and the custom environment variables in Settings only reach the
  game. Typed into either, it changed nothing. The message now gives the
  command line for the installation it runs from, such as
  `flatpak run --env=BOL_ALLOW_UNSAFE_GPU=1 io.github.wyze3306.BedrockOnLinux`.

- **GameInput follows the Minecraft build it serves**
  ([#300](https://github.com/Wyze3306/BedrockOnLinux/issues/300)). The
  camera's mouse movement and every controller reach Minecraft through
  Microsoft's GameInput, which the launcher installs into the Wine prefix
  from the game's own package. It did that once: a prefix kept the GameInput
  of the build it was made for, through every Minecraft update after it,
  where Windows brings GameInput up to the version each build ships. At PLAY
  the launcher now compares the two and installs the game's when it is the
  newer one. A newer GameInput than the game's is kept.

- **A launch whose launcher was killed with its Flatpak or container is no
  longer reported as still running**
  ([#299](https://github.com/Wyze3306/BedrockOnLinux/issues/299)). The
  graphics-safety record of a launch names the launcher by its process ID,
  and a Flatpak or a container gives every session a namespace of its own, so
  the next session's launcher usually has the very ID the last one recorded.
  The launcher then took itself for the session it was blocked by, and asked
  for it to be closed or force-stopped when nothing was left to stop. The
  record now carries the process's start time as well, so that session reads
  as what it is: interrupted during this boot.

- **The launcher refuses to run through sudo**
  ([#299](https://github.com/Wyze3306/BedrockOnLinux/issues/299)). As root
  it read root's copy of the game, the sign-ins and the safety records:
  `sudo bedrock-on-linux doctor --acknowledge-gpu-crash` found no incident to
  acknowledge, because the incident was recorded in the user's data. Where
  sudo keeps `HOME`, it left files that only root can change in the user's
  data instead. Nothing in the launcher needs root, so it now says to run it
  without sudo. `BOL_ALLOW_ROOT=1` overrides this.

- **A Minecraft download that stops moving says so, and is retried**
  ([#304](https://github.com/Wyze3306/BedrockOnLinux/issues/304)). A stalled
  download looked like one about to finish: the bar sat on its last value
  while xodus-cli asked Microsoft for the same data again without a word, or
  waited on a disk it could not write to. A write error is now shown the moment
  it happens, with what to do about a full disk; after 90 seconds without any
  data the launcher says the download is waiting; after 10 minutes it stops that
  attempt and starts again from Microsoft's other mirror.

- **ChromeOS: the launcher window opens, and a crash on a virtual GPU points
  at the setting that fixes it**
  ([#302](https://github.com/Wyze3306/BedrockOnLinux/issues/302)). In
  ChromeOS's Linux container, Qt's Wayland backend crashed the window on
  ChromeOS's compositor; the launcher now draws it through XWayland there,
  unless `QT_QPA_PLATFORM` says otherwise. And a game that dies of an access
  violation on a virtio-gpu device, as Minecraft did on a Chromebook's Venus
  driver ("Game closed (exit 84)"), is now diagnosed with the fix that worked
  there: Settings ▸ Advanced ▸ Legacy compatibility renderer.

- **An Intel GPU that recovered from a hang no longer blocks every launch
  until a reboot** ([#301](https://github.com/Wyze3306/BedrockOnLinux/issues/301)).
  The graphics-safety check read any "GPU HANG" from Intel's driver in the
  kernel log as a fatal fault. The driver logs one for every hang it then
  resets its way out of, and a laptop with a UHD 610 was refused with every
  setting until it rebooted. A hang the driver recovered from is now a warning
  at PLAY and in Doctor. A GPU the driver gave up on ("wedged", a failed
  reset) still blocks, as do NVIDIA and AMD faults.

- **The README says how to remove everything**
  ([#295](https://github.com/Wyze3306/BedrockOnLinux/issues/295)). Removing
  the app left the game, the Wine prefix, the engine and its runtime behind,
  more than 8 GB for one reporter, and nothing said where they were. The new
  *Uninstalling* section lists each location, what to save first (the worlds)
  and the one Flatpak command that does it all.

- **The mouse wheel no longer closes the game under the Wayland driver**
  ([#296](https://github.com/Wyze3306/BedrockOnLinux/issues/296)). With
  `BOL_INPUT=wayland` or `PROTON_ENABLE_WAYLAND=1`, the first turn of the
  wheel ended the game with "listener function for opcode 9 of wl_pointer is
  NULL". Wine's Wayland driver asked the compositor for the newest seat
  version, whose wheel event its pointer handler has no place for when it is
  built against the libwayland the engine is built with. The engine (native20)
  now asks for the version before it, which delivers the wheel the way the
  driver already handles.

- **A launch interrupted by its launcher no longer blocks PLAY until a
  reboot** ([#299](https://github.com/Wyze3306/BedrockOnLinux/issues/299)).
  When the launcher was closed with its terminal, its Flatpak or its
  container while the game ran, its safety record stayed "running", and every
  launch was refused until the machine restarted; one Guix user deleted the
  file by hand. PLAY now clears that record itself when its launcher is gone,
  nothing of the session is left running and the boot is the same one, then
  runs the kernel and display checks as before. A session whose launcher is
  still alive, and one interrupted by a reboot, are handled as they were.

- **The test suite passes in a packaging sandbox**
  ([#303](https://github.com/Wyze3306/BedrockOnLinux/issues/303)). Guix
  builds without `/bin/sh`, `/usr/bin/env` or a network, and with a long
  temporary directory. Stand-in programs written by the tests relied on the
  first two, so some tests reached out to GitHub and one waited forever; the
  suite now runs to the end there.

## 2.2.7 — 2026-09-17

### Fixed

- **Installing Steam after BedrockOnLinux works again**
  ([#265](https://github.com/Wyze3306/BedrockOnLinux/issues/265)). On a
  computer without Steam, the launcher created `~/.steam/steam` as an ordinary
  folder, just to have somewhere to point Proton. Steam's installer needs that
  exact path to be a link to its own data folder and cannot replace a folder,
  so every Steam installed afterwards stopped at *Couldn't set up Steam data -
  please contact technical support*, with nothing to say what was in the way.
  Proton only reads the Steam client from that folder, so the launcher now
  keeps its own in its data folder whenever no real Steam installation is
  there, and removes the empty `~/.steam/steam` an earlier version left
  behind. A folder with anything in it is never touched, and an installed
  Steam is used exactly as before.

- **The launcher opens again after its files were moved to another drive**
  ([#255](https://github.com/Wyze3306/BedrockOnLinux/issues/255)). Moving the
  data folder in Settings takes the worlds, settings and sign-in along and
  leaves the engine, caches and logs in the old folder. At the next start the
  launcher took those leftovers for data from before its switch to the
  standard XDG folders and set out to migrate them into the new location —
  creating a lock file next to the chosen folder first. For a drive mounted
  under `/media/<user>/`, that is a folder only the system can write to, so
  every start ended in *Could not migrate the legacy data safely … Permission
  denied*, with the AppImage and the .deb alike; elsewhere it only printed a
  misleading warning about two data folders. A location chosen in Settings is
  no longer treated as a migration target.

- **PLAY works when the launcher was opened from the application menu on
  Cinnamon** ([#261](https://github.com/Wyze3306/BedrockOnLinux/issues/261)).
  Started through `gtk-launch`, as Cinnamon's menu does, the launcher's
  console output goes to a pipe that nothing reads any more once `gtk-launch`
  has exited. Every log line is also written to that console, so the first
  one after that failed with *Broken pipe* and stopped PLAY before it reached
  the Microsoft sign-in. A console that has gone away is now let go of: its
  output goes to `/dev/null`, the lines still appear in the launcher's
  activity log, and the programs the launcher starts no longer inherit the
  dead pipe either — writing to it would have killed them. Started from a
  terminal, nothing changes. Diagnosed by
  [@DevTheFool](https://github.com/DevTheFool).

- **A system whose glibc is too old is told so, instead of being sent to
  install WebKitGTK it already has**
  ([#264](https://github.com/Wyze3306/BedrockOnLinux/issues/264)). The
  Minecraft downloader, `xodus-cli`, needs glibc 2.39 or newer, which Ubuntu
  22.04 and the distributions built on it — Pop!_OS, Zorin OS 17, Linux Mint
  21 — do not have. The launcher only checked whether the program started,
  and reported every failure as a missing WebKitGTK: players installed
  `libwebkit2gtk-4.1-0`, sat through an 80 MB download of the bundled copy,
  and got the same message again. The loader's own words now decide: an old
  glibc is named with the version needed and the version installed, the
  bundled copy — built against the same glibc — is no longer downloaded for
  nothing, and the Flatpak, which brings its own runtime, is pointed to. Any
  other failure of the bundled copy now quotes what the loader said.
  Diagnosed by [@duzos](https://github.com/duzos).

- **Repair no longer deletes your worlds**
  ([#253](https://github.com/Wyze3306/BedrockOnLinux/issues/253)).
  *Settings › Tools › Repair (reset Wine prefix)* promised that worlds and
  settings are kept, then deleted the whole Wine prefix — and Minecraft keeps
  every world, pack, skin, screenshot and its own settings inside it, under
  `AppData/Roaming/Minecraft Bedrock`. Players who repaired lost their worlds
  with no warning. Repair now keeps that folder, and the Preview's, and resets
  only what Wine rebuilds on the next launch. Everything that decides whether
  a world survives is a rename done before anything is deleted: the old prefix
  is set aside, Minecraft's folders move into the new one, and only then is
  the rest removed — so closing the launcher in the middle of a repair costs
  no world either, and if a folder cannot be moved, the repair stops with the
  prefix exactly as it was. Checked end to end on a real prefix: repaired,
  rebuilt by Wine around the kept folder, world intact.

- **The Flatpak starts Minecraft on X11 sessions again, Steam Deck Game Mode
  included** ([#259](https://github.com/Wyze3306/BedrockOnLinux/issues/259)).
  Before starting the game, the launcher asks the X server whether a real GPU
  drives the display, and it asked through the `xrandr` program — which the
  Flatpak's runtime does not include. Unable to ask, it refused PLAY with
  *Unsafe graphics session: the launcher could not verify any X11 hardware
  provider* on every X11 session: a healthy desktop (#245) as much as Game
  Mode, where the allowance made for Gamescope was never reached because it
  only applies once the providers have been counted. That is also why
  launching with `DESKTOP_SESSION=gamescope` did not help. The launcher now
  asks the X server directly through its RandR library when the program is
  missing — the same question, still without opening the GPU. Checked in the
  Flatpak runtime on an X11 desktop: refused before, one provider found and
  PLAY allowed after.

- **NixOS: importing content no longer crashes the launcher**
  ([#263](https://github.com/Wyze3306/BedrockOnLinux/issues/263)). On GTK
  desktops the file picker is GTK's own, and GTK aborts the whole program when
  its file-chooser settings schema cannot be found — which, run from the
  flake, it never could: *Settings schema 'org.gtk.Settings.FileChooser' is
  not installed*. The flake's wrapper now adds GTK's schemas to
  `XDG_DATA_DIRS`, as the workaround
  [@tuxmanxd](https://github.com/tuxmanxd) found did by hand.

- **A download blocked at the DNS level says so**
  ([#252](https://github.com/Wyze3306/BedrockOnLinux/issues/252)). When this
  computer cannot look up the Microsoft server the game comes from —
  `assets1.xboxlive.com`, `assets2.xboxlive.com` — the download used to end on
  the downloader's raw error, `ok: Custom { kind: Other, error: reqwest::Error
  { … ConnectError("dns error" … } }`, with nothing to say that the sign-in
  was fine and only that name failed. It now names the servers that could not
  be looked up and why, and where to look: the connection itself, then
  whatever filters `xboxlive.com` — a DNS ad blocker such as Pi-hole, AdGuard
  Home or NextDNS, a router's parental controls, or a VPN. Every mirror is
  still tried first, since each one is a different name.

### Packaging

- **The Flatpak moves to the GNOME 51 runtime and gives up its access to the
  Flatpak service.** GNOME 49 is at the end of its life now that GNOME 51 is
  out. The manifest granted `--talk-name=org.freedesktop.Flatpak`, on the
  belief that pressure-vessel needs it to start the game's container
  ([#157](https://github.com/Wyze3306/BedrockOnLinux/issues/157)). It does
  not: inside Flatpak, pressure-vessel asks the
  `org.freedesktop.portal.Flatpak` portal for a sub-sandbox, which every app
  may do. That name was a way out of the sandbox that nothing used, and it is
  gone; `--allow=per-app-dev-shm` takes its place, so the container shares
  `/dev/shm` with the launcher, as it does in Heroic and Bottles. Checked in
  the GNOME 51 build without the permission: the Steam Runtime container
  starts through the portal, GDK-Proton runs a command in a fresh prefix,
  Vulkan sees the NVIDIA GPU, and `xodus-cli` loads the runtime's WebKitGTK.
  The bundled Python moves to 3.12.14 — the runtime's own is 3.14, which
  PySide6 6.9 does not support — and its packages are now installed by pip
  from the same pinned files, with cffi built from source. The `zstd` module
  is dropped, since the runtime ships `zstd` and `unzstd`, and the store
  listing gets the current screenshot and declares keyboard, mouse and
  controller support.

## 2.2.6 — 2026-09-16

### Fixed

- **Minecraft 1.26.50 and newer start again instead of crashing at 78–82 %**
  ([#266](https://github.com/Wyze3306/BedrockOnLinux/issues/266),
  [#269](https://github.com/Wyze3306/BedrockOnLinux/pull/269)). Every
  1.26.50.4 and 1.26.51.1 launch died on the loading screen with an unhandled
  page fault reading `0x68`, on Intel, AMD and NVIDIA alike, and so did the
  1.26.50 Minecraft Previews (#154, #267, #270, #271, #272). The launcher
  caused it, not the game or the engine: to hide the in-game Sign-in button it
  moved the compiled UI archive, `ui.brarchive`, aside so that the loose
  JSON-UI files next to it would load instead — and 1.26.50 no longer ships
  those files. The game was left with no user interface at all and crashed
  while building its first screen. The archive now stays where the game
  expects it, and the button is hidden by editing the start screen inside the
  archive itself; an untouched copy is kept beside it as
  `ui.brarchive.bol-orig`, and is put back on its own if the edited archive
  ever fails to read back. PLAY also repairs an install an earlier launcher
  already broke — including one whose `__brarchive` folder was made read-only
  to work around the crash — so nothing has to be moved back by hand. Builds
  up to 1.26.45 keep the old behaviour. Contributed by
  [@jtdubs](https://github.com/jtdubs).

- **Friends, Realms and featured servers work again on Minecraft 1.26.50 and
  newer** ([#266](https://github.com/Wyze3306/BedrockOnLinux/issues/266),
  [#269](https://github.com/Wyze3306/BedrockOnLinux/pull/269)). With the crash
  out of the way, 1.26.50 still came up half offline for a signed-in player:
  Social showed no friends, the Realms tab spun forever with its buttons
  disabled, and featured servers kept a greyed-out Play button. 1.26.50 moves
  the game's Xbox Live services into a new library built against a newer
  Microsoft GDK, and that library asks the Xbox runtime for its system
  interface under an ID the engine did not recognise — refused, the services
  never started. The engine now answers every revision of that interface the
  game's libraries ask for; all of them only use the sandbox query it already
  implemented. Checked on 1.26.51.1: Social counts the friends online, Realms
  offers its invitations, and featured servers can be joined. This needs the
  new engine, `wow64-archs-native18`, which the launcher downloads on its own.
  Contributed by [@jtdubs](https://github.com/jtdubs).

- **The in-game mouse no longer goes dead on machines with an AIO cooler, a
  fan or RGB controller, or a similar USB gadget**
  ([#262](https://github.com/Wyze3306/BedrockOnLinux/pull/262)). The cursor
  moved, but Minecraft saw no hover and no clicks, while the keyboard kept
  working.
  Wine's HID bus opens every `/dev/hidraw` node the user can open, and the
  devices that ship `uaccess` udev rules for their Linux tools can be.
  Some of them send input reports longer than their own descriptor declares
  (an NZXT 1e71:1714 declares 21 bytes and sends 64), and Wine copies the
  whole report into a buffer sized from the descriptor, in winebus's
  `deliver_next_report` and again in hidclass's `hid_device_queue_input`.
  The heap corruption crashed `winedevice.exe` at every start, and that
  process hosts the whole HID stack, Wine's virtual mouse included, so
  GameInput had no mouse left to read. PLAY now writes winebus's per-device
  `Hidraw` = 0 option for every hidraw device Wine could open that is not a
  game controller: Minecraft gets its mouse and keyboard from Wine's virtual
  devices, and controllers keep hidraw exactly as before. `doctor` lists the
  devices it covers, and `BOL_HIDRAW=all` gives them back to Wine.
  Contributed by [@Leif-Yggdrasil](https://github.com/Leif-Yggdrasil).

- **The version picker can be told to check for a new build right now**
  ([#268](https://github.com/Wyze3306/BedrockOnLinux/pull/268)).
  The list of installable Minecraft builds is fetched once per launch and
  then cached for up to 12 hours, so a build that Mojang shipped after that
  fetch stayed invisible until the cache aged out on its own — restarting
  the launcher changed nothing, because the ordinary path only refetches
  once per launch too. The version picker now has a ↻ button that bypasses
  the cache and re-checks the build index on the spot; `bedrock-on-linux
  versions --refresh` does the same on the command line — the wall players
  looking for 1.26.50.4 on the day it came out ran into (#266).
  Contributed by [@Queuereel](https://github.com/Queuereel).

- **Updating the game engine no longer needs room for every engine you ever
  had.** Each engine revision is an ~860 MB download the launcher keeps in its
  cache, and nothing ever removed one once a newer revision was pinned — a
  machine that followed every update carried gigabytes of archives no launcher
  would open again. An update has to fit the new archive and its 2.5 GB
  unpacked engine before the old one goes, so on a nearly full disk those
  leftovers turned this release's engine update into a launcher refusing its
  own engine. The archives of other engine revisions are now removed before
  the new one is downloaded; the archive of the engine in use stays.

- **PLAY no longer redoes an Xbox Live sign-in it already just finished.**
  Every launch minted a fresh device, user, XBL, XSTS and SISU token chain —
  eight sequential requests to Microsoft/Xbox — even when the previous launch
  had done exactly that a minute earlier and the tokens were still good for
  hours. The background warm-up that runs while you're still looking at the
  account row (`_warm_xbox_preauth`) already does this work; PLAY was simply
  throwing it away and starting over, worth roughly ten seconds of the wait
  before Minecraft's window appears. PLAY now reuses a cached token chain
  when it still has a comfortable margin left, and only re-runs the chain
  when that margin has run out or the tokens are missing outright.

## 2.2.5 — 2026-08-31

### Added

- **Settings ▸ Versions: see every Minecraft build you have downloaded, and
  remove the ones you are done with**
  ([#214](https://github.com/Wyze3306/BedrockOnLinux/issues/214)). Each build
  is downloaded into a folder of its own, which is what makes going back to
  one instant — and what made them pile up, because nothing ever removed one
  and nothing ever said they were still there. Three versions tried out is
  three copies of a 2.5 GB game, and the only way back was `rm -rf` on a path
  the launcher never showed. The new tab lists every build on disk with what
  it weighs, marks the one in use, the one that lost its package and the one
  installed before the move to the Microsoft Store, and removes any of them on
  request. Nothing you made is in those folders: worlds, settings,
  screenshots, skins and packs belong to the profile, so a build can be
  removed and downloaded again without touching a single world — which the tab
  says in as many words, because "delete this version" reads like something
  else entirely. A finished download now also names what the builds beside it
  are taking up, instead of leaving the total to be discovered on a full disk.
  On the command line: `bedrock-on-linux versions --installed` lists them and
  `bedrock-on-linux versions --remove <build>` removes one.

- **PLAY says so when nothing is signed in for online play** (#240). The
  launcher asks for two Microsoft sign-ins, and only one of them ever asks for
  itself: the account that downloads Minecraft is offered at PLAY, the moment
  it is needed. The account that plays online never was, so its absence
  surfaced only inside the game, as Realms, servers and friends quietly
  missing — with nothing in the launcher having mentioned a sign-in. Pressing
  PLAY without it now warns first, says what offline mode costs, and offers
  the sign-in on the spot; taking it resumes the launch on its own rather than
  asking you to press PLAY again. Offline is still a legitimate way to play,
  so it is a warning and not a refusal: *Play offline* carries straight on,
  the warning can be turned off from itself, and Settings ▸ Accounts puts it
  back. `bedrock-on-linux play` prints the same warning rather than launching
  in silence.

### Fixed

- **Your Xbox friends can see you again while you play**
  ([#238](https://github.com/Wyze3306/BedrockOnLinux/issues/238),
  [#243](https://github.com/Wyze3306/BedrockOnLinux/issues/243),
  [#244](https://github.com/Wyze3306/BedrockOnLinux/issues/244)). The
  dressing room said "Offline" under your own gamertag, the social tab said
  it too, and no friend could invite you or be joined. It was not the game
  misreading anything: asked straight out, Xbox Live agreed. Minutes after a
  full launch the presence service still answered `state: Offline`, last seen
  twelve days earlier — nothing had ever told it Minecraft was running. That
  write belongs to the Xbox services layer the engine cannot bring up under
  Wine, so it never happened, and every reader downstream of it was correctly
  reporting an account that really was offline. The launcher now sends the
  heartbeat itself, for exactly as long as the game runs, using the Xbox Live
  token it already holds for Friends and Social; Xbox names the title, so it
  can say only that Minecraft is being played, and by whom. Stopping the game
  takes it down again, and Xbox drops it by itself a few minutes later if the
  launcher is killed, so nothing can be left permanently in-game. It is on by
  default and Settings ▸ Accounts turns it off.

- **`bedrock-on-linux doctor --network` now answers "why can't I join my
  friend's world?"** (#243, #244). The reports were unanswerable: the account
  being invisible, the friends list not loading, and the friend simply not
  being in a joinable world all look identical from the outside, and every
  host in the report resolved and handshook perfectly through all three. The
  report now asks Xbox Live directly and prints what it says — how this
  account looks to other people, whether its friends list reads at all, and
  how many of those friends are in a multiplayer session at this moment. None
  of the three fail the report: an account nobody can see is a real problem
  but not a broken host, and an evening with nobody in a world is not a fault
  at all. `doctor` also gained an offline `xbox presence` line saying whether
  the next launch will publish anything.

- **Downloading Minecraft no longer fails on the downloader's own package
  cache** ([#241](https://github.com/Wyze3306/BedrockOnLinux/issues/241),
  [#242](https://github.com/Wyze3306/BedrockOnLinux/issues/242)). The
  download read back shorter than what had been written to it, gave up, and
  the attempt after it installed nothing at all without saying why — on a disk
  with 75 GiB free in one report and 700 GiB in the other, so the room the
  message ruled out was never the problem. The downloader streams the package
  through a cache file beside the game and reads that cache back through a
  second handle to work out the package layout, and it counted the bytes the
  runtime had *accepted* rather than the bytes that had reached the file. A
  write is accepted the moment it is queued on a background thread, so a read
  sent to the same pool could overtake it, find the file short and call the
  package corrupt. Retrying could not order those two operations — it only
  bought another go at the same coin toss, and the go that lost it while
  listing the package files rather than while reading its header exited
  reporting success with no game installed. The fix has been carried in this
  repository since [#217](https://github.com/Wyze3306/BedrockOnLinux/issues/217)
  and reached nobody: a patched downloader is published under a revision of
  its own, and the launcher still asked for the unpatched one. It now asks for
  the fixed build, and continuous integration refuses a patch that is not
  named by the pin, so this cannot happen again quietly.

- **The launcher no longer forgets which build you play, and downloads
  another one**
  ([#214](https://github.com/Wyze3306/BedrockOnLinux/issues/214),
  [#220](https://github.com/Wyze3306/BedrockOnLinux/issues/220),
  [#247](https://github.com/Wyze3306/BedrockOnLinux/issues/247),
  [#248](https://github.com/Wyze3306/BedrockOnLinux/issues/248)).
  The version picker shows a shortened label — `26.44` for build 1.26.44.3 —
  and that label was what got saved as the selection. Nothing could read it
  back: it names no build the installer can find, so setup reported the choice
  as no longer listed and installed the newest build instead. Picking 26.45
  and landing in 26.44 is the same fault seen from the front, and so is a
  launcher that starts every session by downloading something. Playing an
  older version, closing the launcher and opening it again therefore landed
  on the newest one with nothing having said so, and the next PLAY downloaded
  2.5 GB of a game that was never asked for. The selection is now the build itself,
  labels written by earlier releases are still understood, and the picker
  comes back to what you last played.

- **A Microsoft sign-in stuck on "Please wait" no longer takes the launcher
  with it**
  ([#214](https://github.com/Wyze3306/BedrockOnLinux/issues/214)). The account
  that downloads Minecraft is linked through Microsoft's own page, in a
  webview `xodus-cli` owns. When that page stops making progress it prints
  nothing and the process never exits — and the launcher waited on it for
  ever, with `capture_output` holding every line it might have printed until
  an exit that was not coming. What the player saw was worse than the stall:
  PLAY still ran the whole setup, got as far as the download, found no account
  and stopped — three times over in the report — and every later *Sign in* was
  a button that did nothing at all, because the flag saying a sign-in was in
  flight had no way left to be cleared. The page is not stuck by accident. A
  token exchange that faults hands back a second address to open, and the
  downloader opened it with no headers at all — none of the nine telling
  `login.live.com` it is talking to Windows' own token broker rather than to
  a browser. Without them Microsoft serves the ordinary consumer interrupt,
  which is the "Please wait" and the greyed *OK*: a page that never reaches
  the one address the sign-in is waiting to see, so it waits for ever. The
  second leg of the sign-in is opened like the first now
  (`third_party/xodus/patches/`, on its way upstream), and the launcher ships
  the downloader built with it. The rest of this stands whatever the page
  does: the sign-in is something the launcher holds rather than waits on. Its window can be closed from the
  account menu or from Settings, which signals the whole webview process
  group; PLAY says the window is open instead of starting a download that
  cannot work; a sign-in that has been up a long time says so; and a second
  one is never silently swallowed. Whatever the sign-in prints is streamed as
  it arrives and kept in `logs/store-login.log`, so a stall that reaches
  nobody's terminal still leaves something to read. The page's own cache and
  storage — never the tokens, which live in the keyring — are cleared before
  each sign-in and pinned inside the launcher's Xodus home, so a flow
  abandoned half-way is not resumed into by the next one, and nothing of it
  lands in `~/.local/share` again. Closing the window is reported as the
  ordinary change of mind it is, rather than as a failure of the launcher.

- **A download that fails now leaves something to read**
  ([#242](https://github.com/Wyze3306/BedrockOnLinux/issues/242)). The same
  install was reported three times over and every line anyone had was the
  launcher's own: *the Minecraft download installed no game and printed no
  reason for it*. Nothing was ever written down — the launcher kept the last
  forty lines the downloader printed for the error message and dropped the
  rest — and what it kept was mostly not output at all. The downloader draws
  its progress bars by redrawing one line, padded to the width the terminal
  reports, which for the launcher's terminal was none: a single redraw of
  three bars arrived here as 16 MiB of padding around 438 characters of bar.
  The sentence saying what actually went wrong could arrive in the middle of
  one of those frames, written from another thread. Every attempt now goes to
  `logs/store-download.log` the way a sign-in already goes to
  `store-login.log`, the frames are recognised and taken out so what is left
  is the message, and a downloader that has already exited is read to the end
  — a panic is written exactly there.

- **Closing the launcher while it was busy in the background could end the
  process on a crash instead of an exit.** Settings ▸ Versions adds up what
  each installed build weighs, and both changelogs are fetched over the
  network; all three run on threads that belong to the window. Closing it
  while one was still going destroyed that thread mid-run, which Qt answers
  by aborting the process — no data lost, the launcher was on its way out,
  but it left a crash where a clean exit belonged. The work is now let go of
  rather than killed or waited for: the window closes at once, and the thread
  finishes on its own. Waiting would have been the other answer and the wrong
  one, since two of the three are network reads.

- **The Microsoft sign-in window no longer dies where the desktop has
  accessibility running**
  ([#236](https://github.com/Wyze3306/BedrockOnLinux/issues/236)). Signing in
  to download Minecraft went blank part-way through — reported on Ubuntu with
  KDE, and recognised straight away as something other WebKitGTK windows do on
  Arch and NixOS too — leaving nothing to go on but a `WebKitWebProcess`
  coredump in the system journal, and a launcher that could only say the
  sign-in had not completed. That page is drawn by a process of its own, and
  WebKitGTK publishes it on the accessibility bus; its AT-SPI text interface
  then maps an attribute run back onto UTF-8 offsets by indexing a table with
  the end of that run, which the code above it allows to point past the end of
  the text it belongs to. A single `GetAttributeRun` landing on such a run
  reads off the end of the array and aborts the process on the spot, taking
  the sign-in with it. Nobody asks for that: the caller is whichever
  accessibility client happens to walk the window, and the fault is still
  present in WebKit's own tree, so there is no version to update to. The
  launcher now keeps that window off the accessibility bus, the same way it
  already keeps it off the DMABUF renderer, and for every `xodus-cli` call
  rather than the sign-in alone. Nothing else about the window changes — it is
  simply no longer readable by assistive technology, which is a real loss
  where it is needed: `BOL_WEBVIEW_A11Y=1` asks for the bridge back, a
  `WEBKIT_A11Y_BUS_ADDRESS` you set yourself still wins, and the game is never
  started with either.

## 2.2.4 — 2026-08-25

### Fixed

- **The in-game sign-in was back, and it has never worked** (#227, #228,
  #229). Two patches keep Minecraft's Play screen usable under Wine. One takes
  down the *You need a Microsoft account* notice that blocks the Servers and
  Realms tabs — it is there because the Xbox social layer never finishes
  starting under Wine, not because the account is missing. The other removes
  the sign-in link inside that notice, which reaches an interactive sign-in
  the engine does not implement and can only ever answer *Failed to log in.
  Error Code: Llama*; the account is linked from the launcher instead. Both
  were anchored on names Minecraft's interface invents afresh every time it is
  built. It was rebuilt, the names changed, and both patches quietly stopped
  matching anything — so setup kept reporting success on an installation where
  the Play screen still said the account was missing and offered a button that
  could only fail. They are anchored on the account fields and on the sign-in
  address now, neither of which a rebuild renames, and a build that moves past
  even those is reported rather than passed over: setup says so, and `doctor`
  gained a `sign-in ui` line telling you whether the installed build still
  carries both.

- **The Minecraft download died on the licence Microsoft issued for it.**
  *The Minecraft download failed: called `Result::unwrap()` on an `Err` value:
  Custom("unknown variant `Trial`, expected one of `Device`, `User`, `Full`,
  `KeyHolder`")* is the downloader refusing the answer to its own licence
  request. Microsoft describes the kind of entitlement a licence was granted
  for — owned outright, tied to a device, time limited — and the downloader
  knew four of those words, so the fifth one ended a download that had already
  fetched the package and asked for the key to open it. Nothing anywhere reads
  that word: the content key travels beside it, in the block the download
  actually needs. It is a licence the account holds, refused over the label on
  the envelope. The downloader now keeps a description it does not recognise
  instead of throwing the licence away, and a licence it genuinely cannot read
  ends the download with a sentence rather than a panic
  (`third_party/xodus/patches/`, on its way upstream). Until that build is
  published the launcher recognises the panic, says what happened in words
  about a licence, and stops asking other mirrors for a package whose licence
  was never theirs to give.

- **The Minecraft download was losing a race against its own cache** (#217,
  #200, #215). *The Minecraft download failed: ok: Header(Io(Custom { kind:
  UnexpectedEof, error: "cache ended before cached_len" }))* reads like a
  corrupt package, and it is nothing of the kind. The downloader streams the
  package through a cache file in the game folder and reads that cache back to
  find out what the package holds — writing through one handle, reading
  through a second — but it counts the bytes it *handed to* the write, not the
  bytes the write put there. Both run on the same pool of threads, so the read
  can overtake the write, find the file short of what the counter claims, and
  take that for a broken download. Measured against the shipped downloader,
  the cache claimed as much as 17 KiB more than the file held, on an idle disk
  with room to spare: nothing to do with the disk, the network or the account,
  which is why it stops some machines every time and others never. The race is
  fixed in the downloader itself now — `third_party/xodus/patches/`, on its
  way upstream — and until that build is published the launcher runs the
  download again when it sees the short read, which is what a race responds
  to. A destination that really has run out of room is told apart by the
  arithmetic and still refused outright.

- **The Minecraft download counted past a hundred percent and kept going**
  (#216). "Downloading Minecraft…  24346886100%" is one number short of a
  whole story: the byte counts crossed into Qt through a signal that carries
  a C++ `int`, and the package is 2.3 GiB. The total wrapped negative, the
  guard meant to keep it positive turned it into 1, and the status line read
  the download out as its own byte count times a hundred — above a bar that
  stayed empty the whole way down, since a progress bar ignores a value
  outside its range rather than clamping it. Both the signal and the bar now
  hold the figures they are given, so the percentage is the download's and
  the bar fills once across it.

- **A build that lost its encrypted package had no way back.** The game
  executable Microsoft ships is ciphertext, decrypted at every launch out of
  the package file beside it, and a folder without that file still holds an
  executable and a manifest — so it counted as installed. The download was
  skipped as unnecessary, every launch died on the missing package, and the
  message about it pointed at "Install / Update", which is a command-line
  verb the launcher window has no tab for. A build that cannot be decrypted
  is now no longer a build that is installed: PLAY downloads it again, and
  the message says so.

- **A Minecraft download that had nowhere to go said so in Rust** (#200).
  Everything the download needs lands in the same folder — the 2.3 GiB package
  it streams through, and the build decrypted out of it — so a disk with a few
  hundred MiB left could not finish it, and neither of the two ways it failed
  named the disk. Refused mid-package, it came back as *The Minecraft download
  failed: ok: Header(Io(Custom { kind: UnexpectedEof, error: "cache ended
  before cached_len" }))*; refused a moment later, as *The Minecraft download
  reported success but installed no game*, which is the downloader printing
  what it measured and exiting successfully anyway. The room is now checked
  before the download starts — the package's own size, asked of the same
  mirror it comes from — and a first install that cannot fit is refused with
  both figures and the folder it needs them in. An update is left alone,
  because only part of a build is fetched and that part cannot be predicted.

- **Failures the downloader printed were replaced with a sentence that said
  nothing.** It exits successfully on most of the paths that end a download
  early, and only its non-zero exits were being read — so an account that does
  not own Minecraft, a Store session that had expired, and a disk with no room
  left all arrived as *reported success but installed no game*, with the
  reason it had just printed thrown away. All of them are now named, whatever
  it exited with, and anything else keeps the line it printed.

- **A package cache left by an attempt that never finished quietly installed
  nothing.** The downloader resumes from it and can conclude there is nothing
  to fetch, leaving a folder with no game in it — and nothing can be resumed
  from that file anyway, because it starts a fresh one every run. It is now
  dropped before the download rather than only after a failure.

- **The AppImage never opened on a system without a zstd runtime** (#205).
  Qt links libzstd.so.1 from libQt6Core — plain compression, none of the
  graphics stack an AppImage genuinely has to borrow from the host — and the
  bundle was still asking for it, so a NixOS session running it through
  appimage-run got a traceback where the launcher should have been:
  *ImportError: libzstd.so.1: cannot open shared object file*. It now ships
  inside the AppImage, beside Qt's own libraries, taken from the same pinned
  Debian 11 package the rest of the build already trusts. The build also
  walks everything the launcher's window loads and refuses to package an
  AppImage that asks the host for anything but the documented X11/OpenGL
  libraries, so the next Qt update cannot reintroduce this quietly.

- **A missing system library now has a name instead of a traceback.** The
  launcher imported the whole Qt stack before it had even read its arguments,
  so one library the host was missing took every command down with it —
  including `doctor`, which exists to explain exactly this, and which called
  the toolkit *OK (GUI)* because the files were all there. Qt is now imported
  when the window is asked for: the failure names the library to install,
  `bedrock-on-linux play` and `bedrock-on-linux doctor` keep working without
  it, and `doctor` reports a toolkit that is installed but cannot load. On a
  portable .pyz or a bare checkout this also restores the first-launch
  install of the GUI toolkit, which the old import order made unreachable.

## 2.2.3 — 2026-08-23

### Added

- **The controller can drive the launcher again**. Navigating the window with
  a gamepad was lost in the PySide6 rewrite: the ring it moved was built on Tk
  internals and was removed with the toolkit, leaving Steam Game Mode and every
  other couch setup back at a window that needs a mouse to get past. It is
  back, written against Qt. A highlight follows the d-pad or the left stick, A
  activates, B goes back, the shoulder buttons change tab, Start plays and the
  right stick scrolls — across the dock, the version picker, the profile and
  account menus, every Settings tab and any dialog that opens over the window.
  Opening Settings or What's New takes the highlight with it, and a list, a tab
  bar or a text field is handed the key press so it navigates the way Qt
  already knows how to. Reading controllers never changed: the same
  `/dev/input` reader that survived the rewrite feeds it, so there is still no
  new dependency and hot-plug still needs no restart. Off with *Settings ▸
  General ▸ Controller*, or `BOL_CONTROLLER=0` for one session.

- **Discord now shows what you are playing.** Start Minecraft and your friends
  see *Playing BedrockOnLinux* on Discord, with the build you are on, how long
  you have been playing, and buttons that lead to the project and to its
  Discord server. That is how a launcher like this one is found in the first
  place — somebody notices a friend playing Bedrock on Linux and asks how — and
  until now a play session said nothing about where the game had come from.
  Nothing has to be installed for it: Discord's local socket is spoken to
  directly, with no library, no account and no network call of the launcher's
  own, and the only things it is ever told are the edition and the version —
  never the account, the worlds, or the server being played on. It ends with
  the game, and **Settings ▸ General ▸ Discord** turns it off. Inside the
  Flatpak, Discord has to be running before the launcher is, because the
  sandbox binds its socket at startup.

### Fixed

- **A fresh install could not fetch the game engine**, on 2.2.0, 2.2.1 and
  2.2.2 alike. The engine archive those releases are pinned against was rebuilt
  in place — same revision name, same file name, same URL — to carry a Wayland
  driver of our own build. Different bytes at an address three published
  releases had already shipped trusting: the launcher checks what it downloads
  against a SHA-256 it carries, found bytes it had never been told about, and
  refused the engine with *Prebuilt engine rejected (engine archive SHA-256
  mismatch)* — on a first install, with nothing there to fall back on. The
  engine now lives under a revision of its own, `wow64-archs-native17`, at its
  own URL, and the archives the older releases point at are back to being left
  alone. A revision names one set of bytes; a rebuild gets a new one rather
  than overwriting a published archive.

- **The version picker now takes the version you highlighted.** Arrowing down
  the list and pressing Enter picked the first row that had survived the filter
  instead of the highlighted one, so keyboard and controller users could ask
  for one build and install another.

## 2.2.2 — 2026-08-22

### Added

- **Both Microsoft sign-ins now live in one menu, top right.** The launcher
  needs two, and until now it never said so: the one for playing online sat at
  the top of the window, the one that downloads and updates Minecraft was
  buried in *Settings ▸ Accounts*, and nothing anywhere explained that they
  were different sessions at all. So a player who had signed in once — and
  been told "Signed in" — could reach ▶ PLAY and be handed "you have to sign
  in", about an account they had never been offered, with nothing in the
  window to click. The pill in the corner now opens a small menu holding both,
  each with what it is for, where it stands, and the one thing you can do
  about it; the dot on the pill only goes green when both are in, and its
  tooltip names them separately. The menu also says once why there are two.
  *Settings ▸ Accounts* still works and stays in step.

- **PLAY offers the download sign-in instead of failing.** Reaching the
  download with no account for it was reported as "Minecraft could not
  start" — true, and useless: nothing was broken and nothing had been
  downloaded, the game simply had no account to be fetched with. It now asks
  for that account, and resumes the launch on its own once it is there rather
  than making you press PLAY again. Signing in to play online also offers the
  download's sign-in straight afterwards, while you are still in the middle of
  signing in, instead of letting you find out at PLAY.

- **A server you can actually join, in the Servers tab.** Bedrock opens that
  tab on the featured servers it sells, and a fresh install has nothing of its
  own underneath, so joining anything meant finding an address elsewhere and
  typing it in by hand — the game offers no way to import one. Linesia
  SkyFaction (`play.linesia.net`, port 19132) is now written into the list the
  game reads at startup, for every signed-in account. The list belongs to you:
  seeding only ever adds, never reorders or removes, and deleting the entry in
  game keeps it deleted.

### Changed

- **The launcher window is now built on Qt instead of Tk**. Everything is
  where it was — the hero screen, the dock with the version picker, the
  Stable/Preview toggle and ▶ PLAY, the sliding Settings and What's New
  panes, the collapsible activity log — but none of it is drawn by
  CustomTkinter any more. What that buys is mostly invisible and mostly
  overdue: dialogs that centre themselves on the right monitor without the
  launcher doing the arithmetic, DPI scaling handled by the toolkit rather
  than by a manual 100/150/200% picker (which is why that setting is gone),
  real toggle switches instead of checkboxes with rounded borders, and a
  window that draws natively under Wayland instead of always going through
  XWayland. Background work — setup, launching, sign-in, imports, DLL
  injection, relocation, self-update — moved onto Qt threads reporting back
  through signals, replacing the hand-rolled polling the Tk build needed to
  avoid drawing from the wrong thread.

- **The launcher now needs Qt's runtime libraries.** The `.deb`, `.rpm`,
  AppImage and Flatpak all bundle the toolkit itself, so there is nothing new
  to install by hand; the distribution packages simply depend on the X and
  OpenGL libraries Qt loads at startup, in place of `python3-tk`. A portable
  `.pyz` or a git checkout downloads it on first launch as it did for
  CustomTkinter. `doctor` reports the toolkit under its new name.

### Removed

- **Controller navigation of the launcher window is gone for now**, the one
  thing from 2.2.1 that did not survive the move to Qt. It was written
  directly against Tk's widget tree — walking children, drawing the highlight
  on a Canvas, binding through `tkinter.Misc.bind` — and none of that has an
  equivalent to port to. Reading the pad itself is untouched and `doctor`
  still reports which controllers it can see, so nothing about playing with a
  controller changes; it is only the launcher window that needs a mouse again,
  until a Qt-native replacement lands. Steam Game Mode is unaffected in the
  usual case, since the window steps aside on its own there.

- The **UI scale** setting (100/150/200%). Qt scales for the display's DPI on
  its own, and a second scale factor on top of that fought it.

- The **QR code** on the Xbox sign-in dialog. The code and the button that
  opens the sign-in page are unchanged.

### Fixed

- **Closing the launcher window left it running.** The process stayed resident
  with no window, every time, and a second launch added another one. The Qt
  rewrite needs the event loop to outlive the window so that "close the
  launcher when Minecraft starts" can hand the game off — but that makes
  quitting an explicit act, and nothing was doing it.

- **The `.deb` and `.rpm` could install and then not start at all.** Qt's xcb
  plugin loads thirteen X libraries the packages never declared, plus libEGL,
  and a missing one is not a Python error you can read: Qt aborts from C++
  before the launcher's own reporting runs, so it vanished with nothing in the
  terminal and nothing in the logs. Both packages now declare the whole set.

- **Switching between Stable and Preview only worked if you restarted first**
  (#201). The catalogue was fetched for whichever edition was selected at
  startup, so the other one came back empty: the version stayed on the build
  from the wrong edition, the picker refused to open, and ▶ PLAY quietly
  launched what was already selected. The full catalogue is fetched every
  session now.

- **Minecraft was audible but invisible in Steam Deck Game Mode** (#199).
  Gamescope only presents a window it can attribute to the application Steam
  launched, and from the Flatpak neither route to that attribution reaches the
  game — it starts through the portal, outside the process tree Steam
  launched, and the property gamescope reads is set by Proton's fork of Wine
  rather than the one this engine is built from. The launcher stamps it
  itself now.

- **The Microsoft Store sign-in did not survive closing the Flatpak** (#198),
  and losing it was worse than a sign-out: with no device credentials on file
  every command provisioned a *new* Store device, an account may hold ten, and
  once they were gone the licensing service refused the game outright with
  "Device group is full" — after which Minecraft could be neither downloaded
  nor started until devices were removed by hand on account.microsoft.com. The
  keyring now lives in the launcher's own storage, which persists in every
  packaging; one left behind by an earlier release is taken along.

- **A game directory missing its Store package took the launcher down with a
  Rust panic** quoting a file and line number, and nothing about which file was
  missing or that re-downloading is what brings it back. The directory looks
  complete — every DLL, the manifest, a full-size executable — because on a
  Store build the executable is ciphertext. It is named and explained now.

- **Injecting a client DLL always reported "process not found".** The game is
  started through the GDK loader, and Wine leaves the process name empty for
  it, so the snapshot never matched. A nameless process is now identified
  through the image path in its own PEB.

- **The Flatpak had no icon** — not in the window, not in the title bar, not on
  the hero screen. Its icon is installed under `/app` and the candidate list no
  longer looked there.

- **`doctor` offered to install a package that does not exist.** On Debian and
  Ubuntu there is no `python3-pyside6` — it is split per Qt module — and it did
  not need naming at all: the launcher installs the toolkit itself on first
  run, exactly as it did for the previous one. It also stopped reporting a
  perfectly working portable install as an unready system.

- **The activity log mangled its own text.** Every download line arrived as
  `-&gt; downloading …`, and any line holding a path with `&` or an error in
  angle brackets came out the same way — on exactly the text people are asked
  to paste into bug reports. The view also stopped following the newest line,
  and the status line above it, once painted red by a failure, stayed red for
  the rest of the session.

- **Two sign-ins could be started at once.** Clicking *Sign in* twice handed
  out two device codes for one sign-in, with the launcher waiting on the one
  you were not shown. "Sign out?" could also be left armed on screen
  indefinitely, where the next click answered it. Signing in also warms the
  Xbox token chain again, so the first launch afterwards no longer pays for the
  whole round trip.

- **One unreachable edition emptied the whole version picker** — a Preview
  outage took Stable down with it. And triggering the same background job twice
  (two clicks on *Import content*, a quick Stable/Preview toggle) destroyed the
  running thread underneath itself, which Qt turns into an abort.

- Smaller things in the window: the log's **Clear** and **Copy** buttons were
  clipped, three *Settings ▸ Tools* rows had lost their tooltips, and the
  version picker's filter field did not take focus, so typing into a freshly
  opened picker did nothing.


## 2.2.1 — 2026-08-21

### Added

- **The launcher can be driven with a controller**. On a Steam Deck, in Game
  Mode, or on any couch setup, the launcher window was the one screen with no
  way past it: it deliberately still opens before the game, and reaching ▶ PLAY
  needed a mouse. A highlight now follows the d-pad or the left stick, A
  activates, B goes back, the shoulder buttons change tab, Start plays and the
  right stick scrolls — through the version picker, the profile menu, sign-in,
  every Settings tab and any dialog that opens over the window. Buttons are
  read by position rather than by letter, so an Xbox pad and a PlayStation one
  behave the same. The highlight appears only once a controller is used and
  goes away again as soon as the mouse moves, so nothing changes for anyone who
  never picks one up, and a short reminder of the main buttons sits above the
  dock while a pad is connected. Controllers are read straight from
  `/dev/input` — no new dependency, hot-plug included, and nothing to install,
  since udev already grants the logged-in user access to joysticks. Input is
  ignored while Minecraft is running, so a pad in hand during the game never
  reaches the launcher behind it. Off with *Settings ▸ General ▸ Controller*,
  or `BOL_CONTROLLER=0` for one session; `doctor` reports which controllers it
  can see, and distinguishes "none connected" from one that is connected but
  not readable.

- **The launcher can close itself when the game starts**. *Settings ▸ General
  ▸ Startup ▸ Close the launcher when Minecraft starts*, off by default. With
  it on, the window goes as soon as Minecraft is running instead of waiting
  around behind it — no second entry in the taskbar, nothing to alt-tab past.
  Only the window closes: the process behind it stays, invisibly, until the
  game exits, because what it does afterwards is not optional. It arms a GPU
  safety marker before starting the game and clears it by watching the wrapper
  return — a marker nobody watches back blocks the next launch until a reboot
  — and it repairs and patches Minecraft's settings file once the game has
  stopped writing to it. When that is done it exits on its own, with nothing
  left behind. Leaving the switch off keeps what the window is worth during a
  session: KILL, the activity log, and the launcher reporting how the game
  ended. In Steam Game Mode the window still steps aside on its own, switch or
  no switch, and comes back when the game closes.

- **The AppImage updates itself in place, one changed block at a time**
  ([#191](https://github.com/Wyze3306/BedrockOnLinux/issues/191)). It now
  carries standard AppImage update information, and every release publishes the
  matching `BedrockOnLinux-*-x86_64.AppImage.zsync` beside it, so
  AppImageUpdate, AppImageLauncher, AM/AppMan and anything else that reads the
  standard can upgrade an existing file by fetching only the blocks that
  actually differ instead of the whole bundle. A stable AppImage follows the
  newest release, a nightly one the rolling `nightly` prerelease it came from,
  and the repository is read from the same place the launcher's own updater
  reads it, so a fork updates from its own releases. The sidecar describes one
  exact AppImage, so it is cleared, built, checksummed, attested and uploaded
  with it — and the build now fails outright if the update information is
  embedded without it, which `appimagetool` otherwise reduces to a warning.

- **`bedrock-on-linux doctor` now reports what the graphics stack granted the
  game** ([#153](https://github.com/Wyze3306/BedrockOnLinux/issues/153)).
  "Minecraft does not detect my ray tracing hardware" had no answer anywhere:
  the tier is decided inside the game process by vkd3d-proton, from the Vulkan
  features the driver exposes, and that decision was thrown away. Every launch
  now runs the graphics payload at its info level — a couple of dozen lines at
  device creation, nothing per frame — and doctor reads the outcome back out
  of the launch log: the DXR tier Minecraft's *Ray Traced* mode is gated on,
  whether the device also reached DirectX 12 Ultimate, and which half of the
  universal device-generated-commands payload the driver took. Nothing opens a
  GPU device to answer it, which keeps the check on the right side of the same
  rule the rest of the GPU reporting follows. It separates the cases that look
  identical from a screenshot and are not: a driver that exposed no ray
  tracing at all, a device that only reached tier 1.0 — which *Ray Traced*
  does not accept — the *Ray tracing* switch being off, and vkd3d-proton's own
  quirk dropping the tier on a Steam Deck. A launch that died before it ever
  created a device is reported as no answer rather than as a missing feature.
  For the complete feature set the same stack hands Minecraft, including the
  adapter it picked and whether an acceleration structure can actually be
  sized, `tools/dxr-probe.c` prints it from inside the prefix with the game
  not involved.

- **The version picker asks for the edition first**
  ([#190](https://github.com/Wyze3306/BedrockOnLinux/pull/190)). Minecraft and
  Minecraft Preview are two buttons above the list rather than a choice buried
  in it, the builds below follow whichever is selected, and the list is filled
  through the same beta setting the rest of the launcher honours, so a picker
  opened on Preview cannot offer a build it would refuse to install.
  Contributed by [@Hultwl](https://github.com/Hultwl).

### Fixed

- **The Microsoft sign-in window no longer dies on Wayland**
  ([#186](https://github.com/Wyze3306/BedrockOnLinux/issues/186)). Signing in to
  download Minecraft failed the moment the window should have appeared, with
  nothing to go on but `Gdk-Message: Error 71 (Protocol error) dispatching to
  Wayland display` — reported on Bazzite, Fedora and KDE Plasma, and fatal in
  the plainest sense: the download comes from your own Microsoft account, so a
  sign-in that cannot open is a game that cannot be installed. The window is
  WebKitGTK's, and by default WebKitGTK composites the page into a DMABUF
  buffer and hands that to the compositor. Where the handoff is refused, the
  connection is not degraded but torn down, taking the window with it. The
  launcher now runs the downloader with WebKitGTK's DMABUF renderer switched
  off, so the page is drawn through shared memory instead — the same
  `WEBKIT_DISABLE_DMABUF_RENDERER=1` that people were setting by hand, applied
  to every `xodus-cli` call rather than the sign-in alone, since the download
  and an encrypted game's launch load the same library. For one login page the
  accelerated path is worth nothing measurable, so this is not conditional on
  guessing at a compositor or a driver; a value you set yourself still wins,
  and the game is never started with it.

- **An encrypted game launch prepares the environment it runs in again**.
  `xodus-cli run` — the outermost process of a Store-installed Minecraft, since
  its executable stays encrypted on disk — was no longer being shown the
  environment the launch had assembled: the call that hands it over lost its
  `env=` to an unrelated indentation fix. The game itself was started with it
  regardless, so nothing changed on an ordinary desktop, but on a host with no
  WebKitGTK of its own the bundled runtime never reached the process that
  cannot start without it — SteamOS above all — and, until now, neither did the
  renderer setting above.

- **What the Achievements support covers, said plainly**
  ([#152](https://github.com/Wyze3306/BedrockOnLinux/issues/152)). The
  Achievements section promised a catalog and added that the launcher "does not
  unlock, emulate or force anything" — which reads as a policy rather than as a
  limit, and left a Flatpak player looking for what was broken on their side.
  Nothing was: new achievements never unlock, in any layout, and the Flatpak
  behaves exactly like the AppImage here. Minecraft does not write its own
  achievements. It reports what you did to Xbox as in-game events and the
  achievement engine awards them from those — asked directly instead, the
  achievements service refuses every id with *"None of the submitted
  achievements may be updated in this fashion"*, whichever token it is
  presented with, and the event path that would feed it is not implemented in
  the engine. The catalog is unaffected and still loads through its dedicated
  user-only token. `tools/achievements-probe.py` now shows the whole picture
  for your own account in one run, without launching the game: the full list
  through the Achievements token, the same list empty through the profile token
  every other Xbox Live call uses, and the refusal — reading the tokens the
  launcher already holds, printing none of them, and attempting its unlock on
  an achievement id that does not exist, so it cannot change anything.

- **A first run no longer fails with "wineboot timed out"**
  ([#144](https://github.com/Wyze3306/BedrockOnLinux/issues/144)). "Could not
  initialise the Wine prefix ... wineboot timed out after 300 seconds" was
  reported from CachyOS, Artix and Kubuntu alike, on the Flatpak, the AppImage
  and the packages, and it sent everyone hunting for missing Wine packages that
  were never the cause. The first launch has to fetch the Steam Linux Runtime,
  close to 900 MB unpacked and verified, and it does that inside the very call
  the launcher was timing: the budget meant for booting a prefix was being spent
  downloading a runtime, so only the first run failed and pressing Install again
  looked like a fix. That bootstrap now gets its own allowance, decided in
  advance from whether the runtime is already unpacked rather than measured
  afterwards, and the timeout message names the budget that actually ran out.

- **A failed Minecraft download can be retried**. Three attempts at the same
  build could all fail with `cache ended before cached_len`, or install nothing
  at all, alternating between the two forever: the downloader caches the
  encrypted package beside the game and re-opens it next time, and once that
  file was left short it stayed short, every later run either reading past its
  end or concluding there was nothing left to fetch. Deleting the version
  directory by hand was the only way out. A failed download now drops that
  cache, so the next attempt starts from a clean state, while a cache belonging
  to a playable install is kept, because an encrypted game reads from it at
  every launch.

- **The launcher scrolls under the mouse wheel everywhere**
  ([#187](https://github.com/Wyze3306/BedrockOnLinux/pull/187)). Wheel and
  touchpad events are normalised in one place and bound on the widgets that
  scroll, so the version list, the settings pages and the activity log all
  answer the wheel the same way instead of only some of them doing it.
  Contributed by [@Hultwl](https://github.com/Hultwl).

- **A Store-downloaded Minecraft starts on the Flatpak**
  ([#193](https://github.com/Wyze3306/BedrockOnLinux/issues/193)). PLAY went to
  a black screen and came straight back with `ShellExecuteEx failed: File not
  found`, on a Steam Deck where the game was installed, the account signed in
  and the executable sitting right there on disk. The Microsoft Store keeps
  that executable encrypted at rest, so the launcher decrypts it at launch and
  stages the plaintext on `/dev/shm` for Wine to map — but pressure-vessel
  builds the Steam Linux Runtime container as a *new* Flatpak app instance, and
  says so in the log itself: *"/dev/shm not shared between app instances"*.
  Wine was looking into a different `/dev/shm`, found nothing there, fell back
  to the ciphertext on disk and reported the game as missing. The decrypted
  image is now staged in the application's `$XDG_RUNTIME_DIR`, the tmpfs
  Flatpak binds into every instance of the same application: still RAM, still
  created 0600, still unlinked by the loader the instant it is opened — and now
  reachable from inside the container. Nothing changes outside the Flatpak, and
  images left behind by a launch that died are swept from both locations.

- **Imported worlds and templates land where a signed-in game reads them**
  ([#188](https://github.com/Wyze3306/BedrockOnLinux/issues/188)). A
  `.mctemplate` imported without a single error, and then the world creation
  screen went on offering nothing but Marketplace purchases. The import was
  real and the folder was right there — in the wrong `com.mojang`. A prefix
  holds one per account the player has signed in with, plus `Users/Shared`
  for playing signed out, and Minecraft splits its content between them:
  packs are shared across accounts, but worlds, world templates and skins
  belong to whoever is signed in and are only ever read from that account's
  own folder. Everything was being unpacked into `Users/Shared`, so packs
  arrived and worlds and templates quietly went nowhere. They now go to the
  folder of the account that played last — the one whose settings the game
  wrote most recently — while packs stay shared, and before the first launch,
  with no account folder to prefer, they still go to `Users/Shared`. Each
  import names the folder it wrote to, an import that finds earlier copies
  stranded in the shared folder says where they are instead of moving save
  data around, and *Open Minecraft folder* now opens the player's own content
  rather than the shared one.

- **Xbox Live sign-in survives a SISU refusal**
  ([#149](https://github.com/Wyze3306/BedrockOnLinux/issues/149)). The
  Microsoft login completed, and then every `sisu.xboxlive.com` call came back
  HTTP 403 — profile, PlayFab, multiplayer, Realms and licensing alike — on
  several accounts that Xbox and Minecraft were perfectly happy with
  everywhere else. Nothing was wrong with those accounts: the same audiences
  were still being issued by `xsts.auth.xboxlive.com` in the same run, with
  the same user token, which is why the Achievements token kept arriving while
  the rest of the chain came back empty. Each audience now falls back to XSTS
  when SISU refuses it, so the sign-in completes instead of stopping at a
  partial payload; the fallback costs nothing when SISU works, and it is not
  attempted when XSTS has already failed. The advice was misleading on top of
  it — an Xbox Live account rejection always names an `XErr`, so a bare 403 no
  longer reads as *"Xbox Live rejected this Microsoft account"* and no longer
  sends people to xbox.com to repair a profile that was never broken.

- **`BOL_INPUT=wayland` gets a Wayland driver that can load**
  ([#180](https://github.com/Wyze3306/BedrockOnLinux/issues/180)). Asking for
  a native Wayland window never started the game on any host: Wine loaded
  `winewayland.drv`, its Unix half failed on `undefined symbol:
  win32u_set_window_pixel_format`, and no window was created. The driver was
  not ours. Debian 11 ships the xkbregistry development files in their own
  package, the build container installed only `libxkbcommon-dev`, and Wine's
  configure dropped `winewayland.drv` without failing the build — and because
  the engine is a Proton base with our WineGDK build overlaid on top, that did
  not leave a gap in the result: the base's own Wine 10 driver stayed, next to
  our Wine 11 `win32u.so`, which no longer exports the entry points it
  imports. The build now installs `libxkbregistry-dev` and refuses to finish
  without a Wayland driver, and the packager refuses a candidate whose driver
  belongs to a different Wine build than the engine around it. Until an engine
  built that way is installed, asking for Wayland says so and plays on
  XWayland instead of failing to start; Doctor reports the driver's state on
  its own line.

- **A launcher that steps aside for the game says so**. In a session that
  shows one application window at a time — Steam Game Mode — the launcher
  unmaps its window while the game runs, or the game stays audible and never
  appears ([#130](https://github.com/Wyze3306/BedrockOnLinux/issues/130)); it
  comes back the moment the game closes. On screen that is indistinguishable
  from a launcher that crashed, and it gets reported as one. The activity log
  now records the step-aside and the reason for it, which is what separates
  that case from an actual failure in the next report. Starting the launcher
  has opened the launcher in every session since 2.2.0
  ([#179](https://github.com/Wyze3306/BedrockOnLinux/issues/179)); the version
  that started the game without its own window was 2.1.4.

- **The Minecraft download reports how far along it is**. Installing an
  edition left a working bar labelled *Installing Minecraft…* sweeping for the
  whole package — over two gigabytes with nothing to say whether any of it was
  moving. Xodus draws the progress it streams with indicatif, which stays
  silent unless `TERM` names a terminal it is willing to draw on, and a
  launcher started from a desktop entry, from Steam or in Game Mode inherits
  no `TERM` at all: the pty the launcher opens precisely to catch those bars
  carried, measured here, exactly zero lines while 334 MB arrived. The
  download now names a terminal for its own child when the session named
  none — a `TERM` the session did set is left alone — so the real byte counts
  come back, 25 updates in the first twelve seconds of a fresh install, and
  the status line spends them: *Downloading Minecraft… 37% (0.9 GiB of 2.3
  GiB)*. The size is there beside the percentage because on a download this
  large it is what tells you whether to wait for it.

- **SteamOS can install and start the game again**
  ([#184](https://github.com/Wyze3306/BedrockOnLinux/issues/184)). On a Steam
  Deck, linking the Microsoft account failed with `No such file or directory`.
  Behind it: `xodus-cli: error while loading shared libraries:
  libwebkit2gtk-4.1.so.0`. Xodus links its login webview into every subcommand,
  so that library has to load before the program starts — which makes it a
  requirement not only of the sign-in window, but of the download *and* of
  every launch, since a Store-installed executable stays encrypted on disk and
  `xodus-cli run` is what decrypts it. SteamOS ships no WebKitGTK, and its
  rootfs is read-only, so installing one means disabling that and losing it
  again at the next update: the AppImage was simply unusable there for anyone
  who did not already have the game. The launcher now carries that stack
  itself. When the host has WebKitGTK — every ordinary distribution, the
  `.deb`, the `.rpm`, the Flatpak's runtime — nothing changes and nothing is
  downloaded. When it does not, one ~80 MB archive is fetched, verified
  against a pinned SHA-256, and used for xodus-cli alone; the game is handed
  back its own environment one exec before it starts, so Wine and the Steam
  Linux Runtime keep their own libraries. Where even that is unavailable, the
  failure now names the missing library and the package that provides it on
  *this* distribution, instead of the loader's `No such file or directory`.

- **The main menu no longer runs the GPU at full load**
  ([#150](https://github.com/Wyze3306/BedrockOnLinux/issues/150)). A still
  image over a panorama was pinning cards at 87-90%, hot and loud, before the
  player had even chosen a world. Nothing in the stack paces Minecraft's
  render loop when the game itself does not: with vsync off and *Max
  Framerate* on Unlimited it simply draws as fast as the machine can, and the
  menu — the cheapest frame the game ever produces — is where that goes
  furthest. Measured here in that exact configuration: **~1800 FPS and 58-77%
  of an RTX 4060** to display a menu. The launcher now hands vkd3d-proton a
  frame rate limit at the refresh rate of the fastest display attached
  whenever the game has no limit of its own, which brought the same menu to
  **144 FPS and 3-16% of the card**. Only that unpaced case is capped: vsync,
  or any *Max Framerate* the player chose, is left exactly as it was, and
  nobody loses a frame their display could have shown. *Settings ▸ Advanced ▸
  Limit the frame rate to the display* turns it off, and `BOL_FRAME_RATE` in
  the custom-environment field names a rate instead: `0` never caps, a number
  always caps at it.

- **Naming what actually holds the frame rate down**
  ([#173](https://github.com/Wyze3306/BedrockOnLinux/issues/173)). Reports of
  the game refusing to reach 60 FPS while barely touching the GPU kept
  arriving with no log to explain them, on hardware from an RTX 3050 to a
  5090. The measurement finds Minecraft's own *Max Framerate* limiter: it
  waits for each frame's deadline by polling for window messages, and under
  Wine every one of those polls on an empty queue costs two user-mode
  callbacks and a `NtYieldExecution` — three system calls, roughly a hundred
  and fifty times per frame. In the main menu, same scene and same 60 FPS, the
  main thread costs **99% of a CPU core with 56 points of it in the kernel**
  when Minecraft holds the limit, against **10%** when the launcher's limiter
  holds it instead; whole-process CPU falls from 127% of a core to 50%. That
  thread is what builds every frame in Bedrock, so the wait comes straight out
  of the frame rate. The launcher cannot change the setting on the player's
  behalf — that file is theirs, and rewriting it is how #175 happened — so it
  now says so before each launch, with the exact replacement to use. With
  vsync on the game waits inside its present call instead and the main thread
  stays near 20%, so the notice is limited to the configuration that was
  measured.

- **Settings no longer reset themselves after a crash** (#175). Players lost
  their keyboard mappings, the tutorial flags and the whole *Video ▸ Mode*
  block at random, with nothing in any log to explain it. The settings that
  went were never random: Minecraft saves `options.txt` by truncating it and
  streaming the entire file back, so when the game dies part-way through that
  write — and on Wine it does, with the unhandled page fault the same sessions
  report — the file is left cut off, and every key past the cut reads as its
  default next time. Those four are simply what lives in the tail. The
  launcher now keeps a copy of the settings file before the game starts and
  puts it back when the game leaves a torn one behind, so an interrupted save
  costs that session's changes rather than a rebuilt control scheme. Only a
  file that cannot be a finished save is ever replaced, and only from a copy
  the launcher took itself: a settings file Minecraft wrote to the end is left
  alone however much it changed.

- **The launcher no longer rewrites Minecraft's settings file wholesale.**
  Disabling the repeated online-multiplayer warning reparsed `options.txt` and
  regenerated it from scratch — 14,728 of 15,458 bytes rewritten for a
  one-character change, every CRLF terminator converted to LF, and any line
  the launcher could not parse dropped on the floor. It also ran the instant
  the umu wrapper returned, which is not the instant Minecraft exits: the
  launcher could be rewriting the file while the game was still saving to it.
  It now edits the single line it owns, writes through a rename so the file is
  never observed half-written, and waits for the prefix to be idle first.

## 2.2.0 — 2026-08-19

### Added

- **A ray tracing switch, in Settings ▸ Advanced.** It is on by default and
  matches what already happened: the bundled vkd3d-proton reports the ray
  tracing tier on its own wherever the driver exposes the Vulkan ray tracing
  extensions, so Minecraft is offered DXR 1.1 and full DirectX 12 Ultimate
  without anyone asking for it. The switch makes that explicit in two
  directions — it drops a `VKD3D_CONFIG=nodxr` inherited from the session,
  which would otherwise remove the game's *Ray Traced* graphics mode with no
  trace anywhere, and it sets `nodxr` when you would rather keep the video
  memory. Minecraft's own conditions are unchanged: *Ray Traced* stays
  uneditable outside a ray-tracing-capable world, and *Vibrant Visuals*, being
  deferred rendering, is unaffected either way.

- **The launcher now names why the game is slow, before it starts.** "It lags"
  has always arrived as an engine or GPU report, because the ordinary causes
  leave nothing in any Wine, Proton or vkd3d log: a host with no memory left,
  where the kernel pages the game out and every chunk the player walks into
  comes back through a disk fault; a data directory too full for vkd3d to keep
  its shader cache, so pipelines are recompiled every session instead of
  reused; a render distance set past what Bedrock's main thread can feed, which
  leaves even a fast GPU idle, since that ring is built on one thread and the
  work grows with the square of the distance; and vsync left on while the game
  runs in a window on a desktop that composites every window, which stacks a
  second frame queue on the game's own. Each is now reported before launch and
  summarised by `doctor`, together with what to change. They are advisories —
  nothing is blocked and no setting of yours is touched — and
  `BOL_SKIP_PERF_CHECK=1` silences them. Detection costs two `/proc/meminfo`
  fields, one `statvfs` and a read of Minecraft's own options.txt: no Wine
  process is started and no GPU is opened, so it can run on every launch.

### Changed

- **A GPU safety block can be acknowledged from the dialog that reports it.**
  PLAY refuses the launch, and the failure dialog then told you to open
  Settings ▸ Tools and find the acknowledgement there. That is a long way
  round for the most common case by far: rebooting the machine while
  Minecraft is still open leaves an interrupted-launch marker behind, because
  the launcher is killed before it can clear its own marker, and nothing can
  tell that apart from a graphics driver that locked the machine up. The
  confirmation is now offered where the block is met. Nothing about the
  safety decision changes — the same eligibility is still re-evaluated under
  the launch lock before anything is written, a marker from the running boot
  is still refused, and every current graphics check still runs on the next
  PLAY.

- **Minecraft is now downloaded from the Microsoft Store with your own
  account.** Until now the launcher fetched a repackaged, DRM-stripped copy of
  the game from a third-party GitHub repository. That redistributed Minecraft,
  and it let anyone install it without owning it. The launcher now uses
  [Xodus](https://github.com/xodus-gaming/xodus), which signs in to your
  Microsoft account, asks Microsoft's licensing service for the title licence
  and streams the package straight from the Xbox CDN, decrypting it as it goes
  — the same path Windows takes.

  What this changes for you:

  - **You must own Minecraft on the account you link.** This is now true for
    installing, not only for playing online.
  - **There is a second sign-in.** The Store account authorises the download;
    the existing in-game account is unchanged. They can be the same account,
    but they are separate links, because the Store needs a device-bound
    session that the in-game sign-in cannot provide.
  - **The picker gained an edition, and kept its builds.** You choose
    *Minecraft* or *Minecraft Preview*, then a build. Microsoft's own service
    only ever offers the current build, so the list of older ones comes from
    [GdkLinks](https://github.com/MinecraftBedrockArchiver/GdkLinks), an index
    of where each build sits on Microsoft's CDN — it holds no game data, and
    the licence still comes from Microsoft for your account. Each build lives
    in its own folder, so going back to one you already have costs nothing.
  - **WebKitGTK is a new dependency** (`libwebkit2gtk-4.1-0`), for the Store
    sign-in window. The `.deb` and `.rpm` pull it in and `doctor` reports it.
    The Flatpak moved to the GNOME runtime to get it: `org.freedesktop.Platform`
    ships no WebKitGTK and no Flathub extension provides one, so the sign-in —
    and with it installing the game at all — could not run in the sandbox. Both
    runtimes share the same freedesktop base and the same GL extension point,
    and this manifest already built its own Tcl, Tk and Python, so nothing else
    about the Flatpak changes.

  A copy of the game you already have keeps working: point the launcher at it
  as before.

- Load the game executable from memory when the Store package keeps it
  encrypted. Store packages leave the segments they flag
  `KEEP_ENCRYPTED_ON_DISK` — the game executable on GDK titles — encrypted at
  rest, exactly as on Windows, so there is no executable on disk for Wine to
  open. The engine gained a loader that can map the main image from a
  descriptor or a path, and the launcher decrypts it into `/dev/shm`, which is
  RAM: the copy is private, the loader unlinks it the instant it opens it, and
  nothing reaches durable storage. It goes through a file rather than anonymous
  memory for one reason — the game runs inside the Steam Linux Runtime
  container, where a descriptor number from outside means nothing. The
  settings/pause stack-reserve fix now lands on that copy instead of the file
  on disk. Packages that ship a plaintext executable are detected and take the
  previous path unchanged.

  One consequence worth knowing: an encrypted package needs the licence at
  every launch, so starting the game requires the network and a valid Store
  session even for single-player. Nothing else about offline play changes.

### Fixed

- Stop the crash that hit the main menu as soon as an account was signed in.
  Offline play was fine, but signing in brought the game to the menu, let it
  start loading the account and then killed it with a page fault
  ([#171](https://github.com/Wyze3306/BedrockOnLinux/issues/171)). The engine's
  Xbox store component answered two of the queries the signed-in menu makes —
  the game licence and the list of associated products — as if a Microsoft
  Store were really behind it, handing back a hard-coded licence and an empty
  product catalogue. The game took those for real answers, marked its store
  data loaded and then read through catalogue entries that were never filled
  in. Both queries now report that no store service is available, which is a
  state the game already knows how to handle: it retries a few times and
  carries on with the store disabled, and the menu stays up. Signing out and
  back in, resetting the Wine prefix or reinstalling Minecraft were never real
  cures — the crash depended on timing, which is why it came and went.

- Open the launcher again. 2.1.4 made starting the launcher in a Gamescope
  session start Minecraft directly instead of showing its window, to get past
  Steam Deck Game Mode showing one window at a time. That took the launcher
  away from the people who wanted it: in Game Mode nothing appeared at all,
  and the session probe matched on the reporter's desktop session too, where
  the game started the moment the launcher was opened
  ([#127](https://github.com/Wyze3306/BedrockOnLinux/issues/127),
  [#130](https://github.com/Wyze3306/BedrockOnLinux/issues/130)). Starting the
  launcher now opens the launcher, in every session. The launcher-free launch
  stays available where it is asked for explicitly: `bedrock-on-linux play`,
  the **Play without the launcher** app-menu action, and the *Minecraft
  Bedrock* shortcut that `shortcut` writes. `BOL_FORCE_GUI` no longer has
  anything to override and can be dropped from Steam launch options.

- Reach the game from the launcher in Game Mode. Gamescope presents a single
  application window, so the launcher's own kept Minecraft's off screen — the
  game was audible but never appeared
  ([#130](https://github.com/Wyze3306/BedrockOnLinux/issues/130)). **▶ PLAY**
  now unmaps the launcher window as soon as the game process exists and maps
  it back when the game closes, so the launcher is usable there rather than
  bypassed. A failure
  brings the window back first, so its error dialog has a window to appear in.
  Desktop sessions show both windows and are unchanged.

## 2.1.4 — 2026-08-11

### Fixed

- Reach the game from Steam Deck Game Mode. Adding the launcher to Steam and
  starting it there left an interface whose buttons did nothing — no hover, no
  click — and when a launch did happen the game stayed audible but invisible,
  both only with the Flatpak
  ([#127](https://github.com/Wyze3306/BedrockOnLinux/issues/127),
  [#130](https://github.com/Wyze3306/BedrockOnLinux/issues/130)). Two causes,
  both specific to that session:
  - Gamescope's Xwayland legitimately reports zero RandR GPU providers, which
    the launcher already tolerates — but only once it recognises the session,
    and it recognised it from environment variables that a Flatpak sandbox
    does not forward. Game Mode therefore looked like an ordinary X11 session
    running on a software renderer, and the launcher refused to start with
    *could not verify any X11 hardware provider*. That is why the AppImage was
    unaffected and why connecting an external monitor, which makes a provider
    appear, was the only known way out. The session is now identified by
    Gamescope's own `GAMESCOPE_*` properties on the X root window, which no
    sandbox hides.
  - Game Mode shows one application window at a time, so the launcher's own
    window stands between Steam and the game. Starting the launcher there now
    starts the game directly instead, the same launcher-free path a *Minecraft
    Bedrock* shortcut uses. A first run still opens the window, since
    installing a version and signing in cannot be done without it, and
    `BOL_FORCE_GUI=1` in the shortcut's launch options opens it on demand.

- Keep playing after minimizing the game or leaving it on another virtual
  desktop. The window came back black and never repainted, the desktop
  eventually offered to force quit it, and it happened every single time;
  turning on the Legacy compatibility renderer was the only way out, at the
  cost of the anti-aliasing. An occluded `Present` returns before it queues
  anything, so the callback that releases the frame latency object Minecraft
  waits on never runs — and under Wine that is permanent rather than a paused
  frame, because the blocked render loop stops pumping messages, so the window
  manager can no longer deliver the restore that would clear the occlusion.
  The managed engine, now `wow64-archs-native14`, rebuilds vkd3d-proton with
  that object released on the occluded path, so the render loop survives being
  hidden and picks the window back up. Only `d3d12core.dll` changes; the
  Legacy compatibility renderer is no longer needed for this. The game now
  keeps rendering while minimized, which is what it already did under that
  renderer ([#50](https://github.com/Wyze3306/BedrockOnLinux/issues/50)).

### Build

- Make the reviewed vkd3d-proton payload reproducible again. `git diff
  --check` counted the blank line ending the restored upstream shader source
  as an error and aborted the build, and the generated revert patch is
  compared byte for byte against the vendored one while its `index` lines
  abbreviate blob hashes with `core.abbrev=auto`, whose length grows with the
  repository — upstream had since crossed that threshold, so the check failed
  on a correct revert. Repackaging a published engine to change only its vkd3d
  payload also now finds the WineGDK build records where such an engine keeps
  them, beside its embedded provenance.

### Internal

- Share the helpers six modules had each reimplemented: hashing a file,
  removing a path without following a directory symlink, testing existence
  including a dangling symlink, and reading an opt-in environment string. Two
  of the copies were byte-identical. Only one behaviour changed, and only for
  the better: removing a game directory now survives a concurrent delete, as
  the other two copies of that helper always did.

## 2.1.3 — 2026-08-09

### Added

- Start Minecraft without the launcher window. **Tools ▸ Create direct launch
  shortcut** and `bedrock-on-linux shortcut` write a *Minecraft Bedrock*
  desktop entry that runs the game directly, and print the equivalent command;
  `--profile NAME` scopes one to an isolated profile. Steam adds that entry as
  a non-Steam game, so it plays from the library and from Steam Deck Game Mode
  without the GUI in between. The launcher's own app-menu entry also gained a
  **Play without the launcher** action, which is how the Flatpak — where
  host-visible shortcuts cannot be written from the sandbox — offers the same
  thing, alongside `flatpak run io.github.wyze3306.BedrockOnLinux play`
  ([#158](https://github.com/Wyze3306/BedrockOnLinux/issues/158)).
- Say why a launcher-free launch stopped. A desktop or Steam shortcut discards
  the launcher's output, so a refused launch — no version installed, a busy
  prefix, a blocked graphics session — looked exactly like the shortcut doing
  nothing. Those failures are now raised as a desktop notification. Creating a
  shortcut also names the first-run steps it cannot perform itself, since it
  has nowhere to display the Microsoft device code or a version picker.

### Performance

- Build the engine with Wine's in-process synchronization (ntsync) backend,
  which had been silently compiled out. Wine 11 has no esync/fsync any more,
  so `/dev/ntsync` is its only fast synchronization path — but the engine is
  built in Debian 11 to hold the `GLIBC_2.31` ABI ceiling, and Bullseye's
  `linux-libc-dev` is kernel 5.10 and ships no `linux/ntsync.h`. `configure`
  therefore left `HAVE_LINUX_NTSYNC_H` undefined and reduced the whole backend
  to stubs, so every Win32 wait, `SetEvent`, mutex and semaphore became a
  wineserver round-trip. Because the wineserver serialises those requests,
  Minecraft's worker threads queued behind one another and the game behaved as
  if it were single-threaded: chunk generation stalled, the GPU was left idle
  while one core saturated, and server TPS collapsed. The reviewed upstream
  UAPI header is now vendored in `third_party/linux-uapi/` and installed into
  the build container, and both build scripts fail closed if the resulting
  `wineserver` does not carry the ntsync code path. Checking for the header is
  not enough: kernels 6.10 to 6.13 shipped a two-ioctl preview that satisfies
  `HAVE_LINUX_NTSYNC_H` while Wine's `NTSYNC_IOC_EVENT_READ` gate still
  compiles the backend out, which is why building the engine yourself on, say,
  Debian 13 produced a stubbed engine too
  ([#63](https://github.com/Wyze3306/BedrockOnLinux/issues/63),
  [#139](https://github.com/Wyze3306/BedrockOnLinux/issues/139),
  [#143](https://github.com/Wyze3306/BedrockOnLinux/issues/143),
  [#148](https://github.com/Wyze3306/BedrockOnLinux/issues/148),
  [#150](https://github.com/Wyze3306/BedrockOnLinux/issues/150)).
- Say so before the game starts when that fast path is still unusable, instead
  of leaving the stutter unexplained. PLAY and Doctor now report whether the
  installed engine carries the backend and whether the running kernel exposes
  `/dev/ntsync` (mainline Linux 6.14 and later, module `ntsync`), with the
  matching remedy. Silence the notice with `BOL_SKIP_NTSYNC_CHECK=1`.
- Describe the Legacy compatibility renderer accurately. Settings, the
  diagnostic hint and the README all implied it merely "bypasses DXVK", but
  `PROTON_USE_WINED3D=1` swaps the entire Direct3D stack — D3D9 through
  **D3D12** — to WineD3D, dropping DXVK *and* vkd3d-proton. Minecraft renders
  exclusively through D3D12, so the option replaces the renderer the game
  actually uses, which is why following that advice produced artifacts and
  "weird blocks" rather than a speed-up
  ([#63](https://github.com/Wyze3306/BedrockOnLinux/issues/63)).
- Ignore an inherited `PROTON_NO_NTSYNC`, so a stale global export can no
  longer serialise every worker thread behind the wineserver. The Advanced
  custom-environment field remains the supported way to turn the fast path off.

### Fixed

- Play without a working Xbox Live session. PLAY refused to start the game at
  all when no Microsoft account was linked (`No Microsoft account linked —
  click 'Sign in' first.`) or when the Xbox Live chain could not be completed,
  so a machine with no Internet connection could not reach even a single-player
  world: the offline token refresh failed, the pre-auth was reported as
  `Xbox Live rejected this Microsoft account`, and signing out replaced that
  error with the other one. Minecraft now starts in offline mode instead —
  single-player worlds and LAN play work, while Realms, servers, the
  Marketplace and Xbox friends stay unavailable until sign-in succeeds, which
  the launcher says before the game window appears. An unreachable Microsoft
  token endpoint is also reported as a connection failure rather than as a
  rejected account, and credentials the launcher could not validate are no
  longer handed to the engine, so it settles into offline mode instead of
  chasing a sign-in that cannot complete
  ([#160](https://github.com/Wyze3306/BedrockOnLinux/issues/160)).

### Packaging

- Ship an `.rpm`, so the Fedora-based gaming distributions install the launcher
  like any other application instead of falling back to the AppImage
  ([#156](https://github.com/Wyze3306/BedrockOnLinux/issues/156)). It carries
  the same hash-pinned GUI stack as the `.deb`, declares its dependencies with
  Fedora's package names, is built reproducibly from `SOURCE_DATE_EPOCH`, and
  goes through the same payload verification and build attestation as every
  other artifact. `scripts/build-release.sh` builds it beside the others, and
  `sudo dnf install ./bedrock-on-linux-*.x86_64.rpm` installs it.
- Publish nightly builds again. Every nightly since 2.1.2 failed: the candidate
  build always asked for the Flatpak's *released* manifest, so the bundle came
  from the pinned tag while the payload audit compared it against the branch
  being built. The first commit merged after a release therefore broke the
  build for good, and with the Flatpak a required format, no nightly release
  was cut at all. A nightly now builds its Flatpak from the checkout like every
  other artifact, keeping the AppStream metadata, and a stale pin during a real
  release build says so instead of only listing the files that differ.
- Document which component needs the Flatpak
  `--talk-name=org.freedesktop.Flatpak` permission and how to verify it. No
  launcher code calls the portal, so the permission read as unused; the caller
  is the bundled Steam Linux Runtime, whose `pressure-vessel` switches to a
  Flatpak sub-sandbox when it sees `/.flatpak-info` and requests it through
  `org.freedesktop.Flatpak.Development.Spawn`. Revoking the name leaves the
  GUI, downloads and sign-in working and breaks only the game launch, which is
  what made it look removable
  ([#157](https://github.com/Wyze3306/BedrockOnLinux/issues/157)).

## 2.1.2 — 2026-08-03

### Friends, Realms and Xbox Live

- Stop exporting `GNUTLS_SYSTEM_PRIORITY_FILE`, which restores Friends worlds
  over the internet. The variable was meant to force TLS 1.2 for Azure-fronted
  hosts, but inside the Flatpak it did the opposite: its mere presence made
  Wine's `secur32` abandon its own version-capped priority and negotiate
  TLS 1.3, which Wine 11.1 schannel does not support, so every in-game WinHTTP
  TLS connection died just after the handshake. The XSAPI realtime-activity
  WebSocket could then never connect, the session write went out without a
  connection id, and Minecraft reported the misleading `world is full` — or
  published a hosted world as LAN-only. Wine's own schannel priority already
  caps at TLS 1.2, so removing the workaround achieves what it intended
  ([#48](https://github.com/Wyze3306/BedrockOnLinux/issues/48),
  [#145](https://github.com/Wyze3306/BedrockOnLinux/issues/145),
  [#125](https://github.com/Wyze3306/BedrockOnLinux/issues/125),
  [#133](https://github.com/Wyze3306/BedrockOnLinux/issues/133)).
- Name an unsynchronized system clock when Xbox Live rejects the account. A
  drifted clock puts the signed XSTS request outside its validity window and is
  refused exactly like an unusable profile, so the generic advice sent people
  to xbox.com to fix an account that was fine
  ([#119](https://github.com/Wyze3306/BedrockOnLinux/issues/119)).
- Remove WineGDK's durable refresh token from the Wine prefix on sign-out, so
  no reusable credential survives in the prefix registry
  ([#120](https://github.com/Wyze3306/BedrockOnLinux/pull/120)).
- Restore the Microsoft sign-out button, which failed with a misleading
  "another setup, repair, or game session is already in progress" on every
  attempt: a re-introduced lock wrapper deadlocked against the one that now
  lives inside the sign-out itself.

### Fixed

- Recover automatically from an interrupted first-run data migration instead
  of refusing to start forever with `stale migration staging path exists`,
  which kept the Flatpak from opening at all on affected systems
  ([#124](https://github.com/Wyze3306/BedrockOnLinux/issues/124)).
- Retry the Wine prefix once with a reinstalled RNG component when `wineboot`
  aborts on the unresolved `advapi32.SystemFunction036` forward, instead of
  waiting out the 300-second timeout and reporting a broken prefix
  ([#138](https://github.com/Wyze3306/BedrockOnLinux/issues/138)).
- Print an acknowledgement command the running installation can actually run
  (`flatpak run …`, the AppImage or zipapp path) rather than a program name
  that only exists for the distribution packages
  ([#136](https://github.com/Wyze3306/BedrockOnLinux/issues/136)).
- Stop offering the GPU acknowledgement for an interrupted launch from the
  running boot, which is always refused until the machine is rebooted.
- Report a fatal in-game page fault as the game process crashing instead of
  answering `No known cause`
  ([#132](https://github.com/Wyze3306/BedrockOnLinux/issues/132)).
- Scroll the version picker with a mouse wheel or touchpad, including while
  the pointer is over a version row
  ([#112](https://github.com/Wyze3306/BedrockOnLinux/issues/112)).
- Place the version picker correctly at 150% and 200% UI scaling
  ([#117](https://github.com/Wyze3306/BedrockOnLinux/pull/117)).
- Stop re-downloading the changelog every time the Game/Launcher tabs are
  switched ([#131](https://github.com/Wyze3306/BedrockOnLinux/pull/131)).
- Seed the `cryptbase` RNG component before the managed `wineboot` rather than
  after it, so the first prefix creation cannot race the missing forward.
- Refresh managed-engine release metadata instead of reusing a stale cached
  response, which could pin setup to an engine asset that no longer matches
  ([#110](https://github.com/Wyze3306/BedrockOnLinux/pull/110)).
- Survive a malformed or truncated PE header when raising the game's stack
  reserve, instead of failing the launch with an unhandled `struct` error
  ([#140](https://github.com/Wyze3306/BedrockOnLinux/pull/140)).
- Build the QR code image on the main thread, removing a CustomTkinter
  threading hazard during device-code sign-in
  ([#140](https://github.com/Wyze3306/BedrockOnLinux/pull/140)).

### Security

- Reject archive members whose path escapes the destination directory when
  importing `.mcpack`/`.mcaddon`/`.mcworld`/`.mctemplate` content, closing a
  Zip Slip path-traversal write outside the content directory
  ([#140](https://github.com/Wyze3306/BedrockOnLinux/pull/140)).

### Packaging

- Build the Flatpak with `--release` so bundles keep their AppStream metadata
  ([#141](https://github.com/Wyze3306/BedrockOnLinux/pull/141)).
- Pin the Flatpak manifest to the released tag
  ([#142](https://github.com/Wyze3306/BedrockOnLinux/pull/142)).

## 2.1.1 — 2026-07-26

### Fixed

- Complete the in-game single-file picker on Minecraft's calling apartment,
  preventing the cross-apartment `RoFailFastWithErrorContext` crash triggered
  after choosing a custom skin.
- Keep the native picker owned by the game window so it remains visible in
  fullscreen and Gamescope sessions.
- Keep the WineX11 rendering surface at the client origin, removing the thin
  top and left borders that could appear when Minecraft entered fullscreen.
- Make the General, Advanced and Tools settings tabs scroll with an X11
  touchpad or mouse wheel even while the pointer is over a child control.
- Create and list isolated profiles at the shared installation root when the
  launcher is opened from a managed profile, while preserving direct
  `BOL_HOME` data-root overrides.
- Keep Flatpak's private XDG data directory writable while exposing only the
  pre-XDG data root read-only for automatic migration, fixing the
  `.shared-assets.lock` startup failure reported on Bazzite and CachyOS.
- Load Minecraft's Windows Achievements catalog with a dedicated user-only
  XSTS token while preserving the packaged Windows title, SCID and platform.
- Repair an invalid managed-prefix `user32.dll` atomically from the verified
  engine before Wine starts, and diagnose its `c0000020` load failure instead
  of incorrectly reporting a missing `ntdll` patch.
- Remove the inherited Wine 10 i386 Unix runtime and force the managed engine's
  pure-WoW64 path, avoiding host i386 dependencies on minimal distributions.
- Keep graphics caches across Minecraft version changes and prevent Advanced
  diagnostics from tracing hot GDK polling channels that can starve the game.
- Ship the fixes in the reproducible, attested `wow64-archs-native12` managed
  engine.

## 2.1.0 — 2026-07-25

### Startup, engine, and compatibility

- Repair or reject partial Wine prefixes instead of reporting an incomplete
  installation as successful, including timed-out `wineboot`, incomplete
  registry hives, missing WineGDK activation, and residual Wine processes.
- Provide the missing native `cryptbase.SystemFunction036` implementation,
  removing the RNG recursion that prevented Wine services and the game window
  from starting.
- Upgrade the managed engine to `wow64-archs-native6` and UMU to 1.4.3.
- Disable incompatible global Proton options such as
  `PROTON_ENABLE_WAYLAND=1` automatically while preserving overrides explicitly
  configured in Advanced Settings.
- Recover stale XWayland `DISPLAY` values from session sockets owned by the
  current user, including on Hyprland, and improve image restoration after
  switching virtual desktops.
- Use the primary RandR monitor rather than the combined virtual-desktop size
  and tolerate non-UTF-8 system output.
- Recognize nested Gamescope sessions, remove Wine decorations on Steam Deck,
  and improve fullscreen behavior in Steam Game Mode.
- Configure DualSense and DualSense Edge through Steam Input when a virtual
  controller is present, and SDL otherwise.
- Add an explicit opt-in WineD3D compatibility renderer for systems limited to
  Vulkan 1.2.
- Repair WinRT activation and open the native file chooser for world imports
  and skin-file selection. Applying a custom skin remained a known issue in
  2.1.0 and is fixed in 2.1.1.
- Add direct `.mcskin` package import while Minecraft is stopped.
- Detect Minecraft archives replaced under the same tag, verify their identity
  and digest, and activate or restore them transactionally.
- Harden 64-bit DLL injection with a timeout, process validation,
  immediate-crash detection, and accurate failure messages.

### Xbox accounts, profiles, and multiplayer

- Add isolated local Xbox profiles. Each profile keeps its own account, prefix,
  settings, and worlds while large game, engine, and runtime downloads are
  shared under a lock.
- Serialize preparation, repair, launch, and shared-resource access to prevent
  inconsistent concurrent installations or sessions.
- Make Xbox pre-authentication errors more precise and actionable without
  retaining or printing response secrets.
- Add `doctor --network` and `doctor --host <IP>` for read-only checks of DNS,
  TLS 1.2+, clock/RTC, routes, VPN/container interfaces, and
  Xbox/PlayFab/Minecraft endpoints.
- Recognize `InitialConnection-13`, `InitialConnection-25`, client/host build
  mismatches, and the misleading “world full” message, with guidance that does
  not require users to configure environment variables manually.

### Interface, storage, and recovery

- Redesign the interface with tabbed settings, version search/filtering,
  persistent version selection, Copy/Clear log actions, and consistent
  PLAY/STOP states.
- Integrate application and Minecraft changelogs into the GUI and add the
  `changelog` CLI command, with disk caching, Markdown rendering, links,
  filtering, and controlled refresh.
- Rework Microsoft sign-in with a locally generated QR code, synchronized
  theme, gamertag retrieval, and two-step sign-out.
- Replace generic Tk dialogs with themed, centered, resizable, scrollable
  dialogs suitable for high scaling and multi-monitor desktops.
- Add 100/150/200% UI scaling, fix application restart outside a zipapp, and
  preserve theme choices.
- Add persistent Gamescope arguments and custom environment-variable fields
  with safe parsing of quoted values.
- Add GUI-driven data relocation with free-space checks, locking, internal-link
  repair, rollback, and safe restart.
- Honor `XDG_DATA_HOME`. Flatpak now writes to its private storage and migrates
  the previous directory transactionally without merging two populated trees;
  the old tree remains available as a recovery backup.
- Expose acknowledgement of an earlier GPU incident in the GUI only when
  eligible, revalidate it under lock, and remove orphaned markers after a clean
  exit.

### Security, integrity, and publication

- Stop forwarding an ambient `GITHUB_TOKEN` to non-GitHub hosts.
- Harden downloads and extraction against path traversal, unsafe links,
  partial archives, and unverified replacements.
- Add a public, reproducible, attested pipeline for OpenSSL-XCurl,
  vkd3d-proton, WineGDK, the managed engine, and all four application formats.
- Pin source trees, containers, APT snapshots, Python dependencies,
  intermediate digests, and final artifacts; mismatches now fail closed.
- Separate read-only build jobs from attestation/publication jobs, add a
  rolling nightly release, and include a bill of materials in releases.
- Add CI checks for tests, Python compilation, ShellCheck, actionlint, Ruff,
  Zizmor, CodeQL, published-pin validation, and a native Wine RNG test.
- Separate `SHA256SUMS` for application artifacts from `inputs.sha256` for
  separately published engine and XCurl inputs.

### Validation

- Pass 441 automated tests and 29 subtests.
- Pass Ruff, high-confidence Vulture, actionlint, Zizmor, and AppStream
  validation.
- Rebuild the WineGDK prefix and native6 engine reproducibly.
- Load `wine-11.1` successfully inside the pinned Steam sniper runtime.
- Build `.deb`, `.pyz`, AppImage, and Flatpak artifacts with the expected
  version and metadata.

Known limitations:

- #48/#61: the launcher diagnoses known “world full” causes but cannot alter a
  remote Windows host.
- #15: Xodus is not included in this release.
- #55: Xbox achievement submission has not been validated end to end.
- #63: launcher-induced repeated shader compilation and debug-I/O stutter are
  fixed, but initial RX 9060 XT chunk generation still needs reporter
  validation.
- #90: Borion and other version-specific third-party DLLs are not guaranteed
  and may crash Minecraft.
- WineD3D is a degraded compatibility mode; performance and rendering are not
  guaranteed.
- Published builds target x86-64 glibc Linux. The graphical launcher requires
  X11/XWayland; ARM and musl-only systems are not supported.
