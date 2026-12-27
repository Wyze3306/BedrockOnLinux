{
  description = "Run Minecraft Bedrock for Windows (GDK) on Linux with native Xbox identity";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      version = import ./nix/version.nix;
      pkgs = import nixpkgs {
        system = "x86_64-linux";
        config.allowUnfree = true;
      };
      bolPython = pkgs.python3.withPackages (ps: with ps; [
        pyside6
        cryptography
        python-xlib
        certifi
      ]);
      steam-run = pkgs.steam-run.override (prev: {
        targetPkgs = pkgs: prev.targetPkgs pkgs ++ [ pkgs.libxcomposite ];
      });
      # The Windows programs the launcher runs inside the game's Wine prefix.
      # The repository carries them built, for installs with no compiler; here
      # they come from src/, with nixpkgs' own.
      windowsHelpers = pkgs.pkgsCross.mingw-msvcrt-x86_64.stdenv.mkDerivation {
        pname = "bedrock-on-linux-windows-helpers";
        inherit version;

        src = ./.;

        # The flags the script passes are the ones they are tested with.
        hardeningDisable = [ "all" ];
        dontConfigure = true;
        dontFixup = true;

        buildPhase = ''
          runHook preBuild
          bash scripts/build-windows-helpers.sh built
          runHook postBuild
        '';

        installPhase = ''
          runHook preInstall
          mkdir -p $out
          cp built/* $out/
          runHook postInstall
        '';
      };
    in
    {
      packages.x86_64-linux.windows-helpers = windowsHelpers;

      packages.x86_64-linux.default = pkgs.stdenv.mkDerivation {
        pname = "bedrock-on-linux";
        inherit version;

        src = ./.;

        nativeBuildInputs = [ pkgs.makeWrapper ];

        installPhase = ''
          mkdir -p $out/lib/bedrock-on-linux $out/bin $out/share/applications $out/share/icons/hicolor/256x256/apps

          cp -r bol $out/lib/bedrock-on-linux/
          rm -f $out/lib/bedrock-on-linux/bol/*.exe $out/lib/bedrock-on-linux/bol/*.dll
          cp ${windowsHelpers}/* $out/lib/bedrock-on-linux/bol/
          cp bedrock-on-linux $out/lib/bedrock-on-linux/

          cp data/bedrock-on-linux.desktop $out/share/applications/
          cp data/icon.png $out/share/icons/hicolor/256x256/apps/bedrock-on-linux.png

          # Qt shows GTK's file chooser on GTK desktops, and GTK aborts when
          # its org.gtk.Settings.FileChooser schema is nowhere on
          # XDG_DATA_DIRS -- which NixOS does not put there for us (#263).
          makeWrapper ${steam-run}/bin/steam-run $out/bin/bedrock-on-linux \
            --add-flags "${bolPython}/bin/python3" \
            --add-flags "$out/lib/bedrock-on-linux/bedrock-on-linux" \
            --prefix PYTHONPATH : "$out/lib/bedrock-on-linux" \
            --suffix XDG_DATA_DIRS : "${pkgs.gtk3}/share/gsettings-schemas/${pkgs.gtk3.name}"
        '';

        meta = {
          homepage = "https://github.com/Wyze3306/BedrockOnLinux";
          license = pkgs.lib.licenses.mit;
          mainProgram = "bedrock-on-linux";
        };
      };
    };
}
