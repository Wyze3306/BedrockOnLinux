{
  lib,
  bedrock-on-linux-unwrapped,
  steam-run,
  symlinkJoin,
  makeBinaryWrapper,
}:

symlinkJoin (finalAttrs: {
  __structuredAttrs = true;
  strictDeps = true;

  pname = bedrock-on-linux-unwrapped.pname + "-wrapped";
  inherit (bedrock-on-linux-unwrapped) version meta;

  paths = [ bedrock-on-linux-unwrapped ];

  nativeBuildInputs = [ makeBinaryWrapper ];

  steam-run = steam-run.override (prev: {
    targetPkgs =
      pkgs:
      prev.targetPkgs pkgs
      ++ [
        pkgs.libxcomposite
      ];
  });

  # The unwrapped launcher is first on its own PATH. BOL_LAUNCHER tells it to
  # write this program in menu entries and Steam commands, not itself.
  postBuild = ''
    makeWrapper ${lib.getExe finalAttrs.steam-run} $out/bin/${finalAttrs.meta.mainProgram} \
        --set BOL_LAUNCHER $out/bin/${finalAttrs.meta.mainProgram} \
        --add-flag ${lib.getExe bedrock-on-linux-unwrapped}
  '';
})
