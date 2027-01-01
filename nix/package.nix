{
  lib,
  python3,
  pkgsCross,
  makeBinaryWrapper,
  qt6,
  gtk3,
  webkitgtk_4_1,
}:

python3.pkgs.buildPythonApplication (finalAttrs: {
  pname = "bedrock-on-linux";
  version = import ./version.nix;
  pyproject = true;

  build-system = [ python3.pkgs.setuptools ];

  # Minimal src to avoid unnecessary rebuilds
  src =
    with lib.fileset;
    toSource {
      root = ../.;
      fileset = difference (fromSource (lib.sources.cleanSource ../.)) (unions [
        # Paths to exclude from src
        ./.
        ../.github
        ../CHANGELOG.md
        ../CONTRIBUTING.md
        ../docs
        ../feed
        ../flake.lock
        ../flake.nix
        ../site
        ../third_party
        ../tools
      ]);
    };

  # The Windows programs the launcher runs inside the game's Wine prefix.
  # The repository carries them built, for installs with no compiler; here
  # they come from src/, with nixpkgs' own.
  windowsHelpers = pkgsCross.mingw-msvcrt-x86_64.stdenv.mkDerivation {
    pname = "bedrock-on-linux-windows-helpers";
    inherit (finalAttrs) version src;

    __structuredAttrs = true;
    strictDeps = true;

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

  nativeBuildInputs = [
    makeBinaryWrapper
  ];

  dependencies = with python3.pkgs; [
    pyside6
    cryptography
    python-xlib
    certifi
  ];

  postPatch = ''
    # Replace vendored bol binaries with nix-built
    rm -f bol/*.{exe,dll}
    cp "$windowsHelpers"/* bol
  '';

  makeWrapperArgs = [
    # Platform plugins use Qt's private ABI, which can differ even between
    # patch releases. Prefer PySide's Qt over plugins from the host profile.
    "--prefix"
    "QT_PLUGIN_PATH"
    ":"
    "${qt6.qtbase}/${qt6.qtbase.qtPluginPrefix}"

    "--prefix"
    "LD_LIBRARY_PATH"
    ":"
    (lib.makeLibraryPath [
      # Used for downloads and Xbox login
      webkitgtk_4_1
    ])

    # Qt shows GTK's file chooser on GTK desktops, and GTK aborts when
    # its org.gtk.Settings.FileChooser schema is nowhere on
    # XDG_DATA_DIRS -- which NixOS does not put there for us (#263).
    "--suffix"
    "XDG_DATA_DIRS"
    ":"
    "${gtk3}/share/gsettings-schemas/${gtk3.name}"
  ];

  pythonImportsCheck = [ "bol" ];

  nativeCheckInputs = [
    python3.pkgs.pytestCheckHook
  ];

  # Running the full test suite is an order of magnitude slower than building the package,
  # so we cherry-pick a few high-value tests to sanity check the package outputs against.
  enabledTestPaths = [
    "tests/test_pyproject.py"
    "tests/test_engine_arch.py"
    "tests/test_ziparchive.py"
    "tests/test_wim.py"
    "tests/test_ca_bundle.py"
  ];

  meta = {
    homepage = "https://github.com/Wyze3306/BedrockOnLinux";
    license = lib.licenses.mit;
    mainProgram = "bedrock-on-linux";
  };
})
