{
  description = "Run Minecraft Bedrock for Windows (GDK) on Linux with native Xbox identity";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      pkgs = import nixpkgs {
        system = "x86_64-linux";
        config.allowUnfree = true;
      };
    in
    {
      packages.x86_64-linux.default = self.packages.x86_64-linux.bedrock-on-linux;
      packages.x86_64-linux.windows-helpers =
        self.packages.x86_64-linux.bedrock-on-linux-unwrapped.windowsHelpers;
      packages.x86_64-linux.bedrock-on-linux-unwrapped = pkgs.callPackage ./nix/package.nix { };
      packages.x86_64-linux.bedrock-on-linux = pkgs.callPackage ./nix/wrapper.nix {
        inherit (self.packages.x86_64-linux) bedrock-on-linux-unwrapped;
      };
    };
}
