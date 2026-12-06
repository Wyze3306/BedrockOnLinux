# FlatPark package

`io.github.wyze3306.BedrockOnLinux/` is the package for
[FlatPark](https://github.com/flatpark/flatpark), laid out the way its
`registry/` folder expects. It is not used by this repository's own builds.

It installs the released AppImage as Flatpak extra-data: `apply_extra.sh`
unpacks it at install time with FlatPark's appimage-tools (no FUSE), on the
GNOME runtime for WebKitGTK. The permissions are the ones in
`flatpak/io.github.wyze3306.BedrockOnLinux.yml`, which FlatPark compares
against this file on every update sweep (`upstream:` in `flatpark.yml`).

Submitted to FlatPark in
[flatpark/flatpark#1867](https://github.com/flatpark/flatpark/pull/1867), for
3.0.0. Built with FlatPark's `scripts/build-app.sh` and installed apart from
any other copy, it signed in to Microsoft, downloaded Minecraft 1.26.65.1,
started it with PLAY and signed in to Xbox Live in the game.

## Updating it

FlatPark's update sweep follows new releases through `resolve-update.sh`,
which skips pre-releases. When this folder changes, make the same change in
`registry/io.github.wyze3306.BedrockOnLinux/` with a pull request to
flatpark/flatpark. `catalog.upstream_approved: true` stays: the "Approved by
construction" row in FlatPark's `docs/reference/upstream-approvals.md` cites
#1867.
