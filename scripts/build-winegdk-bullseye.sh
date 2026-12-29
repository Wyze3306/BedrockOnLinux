#!/usr/bin/env bash
# Build the pinned WineGDK source in an unprivileged Debian 11 (Bullseye)
# chroot.  The resulting Unix ELF files must not require glibc newer than 2.31.
#
# Usage:
#   scripts/build-winegdk-bullseye.sh WORK_ROOT WINEGDK_SOURCE_REPO
#
# WORK_ROOT must be an empty directory outside both repositories.  Every file
# created by this script (rootfs, source snapshot, build tree, install prefix,
# logs and reports) stays below WORK_ROOT.  The source repository is read only.
# This script never packages, publishes, pushes or installs an engine.
set -Eeuo pipefail

umask 022
export LC_ALL=C
export LANG=C
export TZ=UTC

SCRIPT_PATH="$(readlink -f -- "${BASH_SOURCE[0]}")"; readonly SCRIPT_PATH
PROJECT_ROOT="$(cd -- "$(dirname -- "$SCRIPT_PATH")/.." && pwd -P)"; readonly PROJECT_ROOT
readonly EXPECTED_COMMIT="75637b674e1f191e65753663c4c0c32bea05ba6e"
readonly PUBLIC_BASE_COMMIT="e75ddb5f5d8874eecf8e8c1742e6aaa4db9cd4a3"
readonly EXPECTED_SOURCE_DATE_EPOCH="1784308597"
readonly VENDORED_BASE_PATCH="$PROJECT_ROOT/third_party/winegdk-r12/online-patches-after-user-ready.patch"
readonly VENDORED_BASE_PATCH_SHA256="ee0543f11737a11f5edec389967bb41482c7f5eda3807c24d171dd6bf6301274"
readonly VENDORED_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0001-winegdk-native5-Xbox-and-file-picker-runtime.patch"
readonly VENDORED_PATCH_SHA256="d5630af845064b50780665e8ba335d4484a4c0b68eb396f195f840f0d2689a8b"
readonly VENDORED_FOLLOWUP_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0002-windows.storage-use-legacy-single-file-dialog.patch"
readonly VENDORED_FOLLOWUP_PATCH_SHA256="68b20aa95afbef46ad9a50d24cadfdd89267e1f4ad341bb25320443b8cac1cae"
readonly VENDORED_ACHIEVEMENTS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0003-xgameruntime-use-windows-achievements-token.patch"
readonly VENDORED_ACHIEVEMENTS_PATCH_SHA256="244101f82f58328b94fce93d02ace47e1c0148cf67b7a32e4b9dd44225e81e00"
readonly VENDORED_CONTEXT_CALLBACK_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0004-combase-implement-context-callback.patch"
readonly VENDORED_CONTEXT_CALLBACK_PATCH_SHA256="33afb0b3bcd7678e828a955d639d3384b8b5c656219b05e9c53bb45dd7c34919"
readonly VENDORED_CLIENT_SURFACE_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0005-winex11-use-client-surface-origin.patch"
readonly VENDORED_CLIENT_SURFACE_PATCH_SHA256="464da914667bd9c683fb79bc7c2a4477546a73060c66f29809cfa93783cbc1c8"
readonly VENDORED_XSTORE_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0006-xgameruntime-stop-faking-xstore-answers.patch"
readonly VENDORED_XSTORE_PATCH_SHA256="0ae38358531a81af9b20a997d73f07b383db68afcd14cf89107dd9442f101fd1"
readonly VENDORED_MAPPED_FD_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0007-ntdll-load-main-image-from-a-mapped-fd.patch"
readonly VENDORED_MAPPED_FD_PATCH_SHA256="0ebb25f67183b0bb052b9cbb76f6a0aca02be89fc7be448ff94702b178e9ffc6"
readonly VENDORED_PATH_MAP_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0008-ntdll-accept-a-path-in-the-image-map.patch"
readonly VENDORED_PATH_MAP_PATCH_SHA256="7510e707abf9869d40b855754d58c025e1bd98cec455bef3dbec79e9d14461a3"
readonly VENDORED_XSYSTEM_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0009-xgameruntime-support-IXSystemImpl2-5-and-stub-XSystemHandleTrack.patch"
readonly VENDORED_XSYSTEM_PATCH_SHA256="c0a8e35717368fdc31f5ba6374ecb64aacb84cbd1dc22958077cff9ab5e2c301"
readonly VENDORED_SAVE_PICKER_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0010-windows.storage-implement-the-file-save-picker.patch"
readonly VENDORED_SAVE_PICKER_PATCH_SHA256="6ec2431cd854c2ae9f47ca6936dff19b0309c82ad3f3bc3fdcd0a9361ecd511c"
readonly VENDORED_WAYLAND_SEAT_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0011-winewayland-bind-wl_seat-no-newer-than-the-pointer-listener.patch"
readonly VENDORED_WAYLAND_SEAT_PATCH_SHA256="ed550ec1c78d581fbd21d25da429b9b37fb137e19df7128056cb2ec5340a5c59"
readonly VENDORED_GAMING_SERVICES_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0012-xgameruntime-run-titles-that-target-a-newer-gaming-services.patch"
readonly VENDORED_GAMING_SERVICES_PATCH_SHA256="d43c0f2cf32b624bb12d6db890d6f9a3a45e72523837310d868bec78318f59ce"
readonly VENDORED_PRIVATE_USAGE_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0013-kernelbase-report-PrivateUsage-from-GetProcessMemoryInfo.patch"
readonly VENDORED_PRIVATE_USAGE_PATCH_SHA256="850b8f80a23e1b9a5b25ab2b647125c7affe6650fe8f9c632678bba9dacae35e"
readonly VENDORED_FSYNC_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0014-ntdll-server-fall-back-to-fsync-without-ntsync.patch"
readonly VENDORED_FSYNC_PATCH_SHA256="57a7cf41297df589e369f9e059a3e3d8925de785ed588a24134ffa26b5f7f81a"
readonly VENDORED_VM_COUNTERS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0015-ntdll-reread-proc-self-status-through-a-kept-descriptor.patch"
readonly VENDORED_VM_COUNTERS_PATCH_SHA256="9fa03ed50b2a5bfb68a60f55aa4b1ce4b7d842010c6b3f2c176177528a722db6"
readonly VENDORED_TIME_ZONE_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0016-ntdll-check-the-time-zone-at-most-once-a-second.patch"
readonly VENDORED_TIME_ZONE_PATCH_SHA256="6054f33a5a95c5beaf12039dca8b303fdfa66c4e01fb95b75479659f0aebc2d9"
readonly VENDORED_GAME_EVENT_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0017-xgameruntime-record-the-title-s-XGameEventWrite-calls.patch"
readonly VENDORED_GAME_EVENT_PATCH_SHA256="c791f7bcab535204649c27ade0d328f669134f6044a1130362aeb5df964b28ad"
readonly VENDORED_INTL_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0018-jscript-add-the-Intl-object-Internet-Explorer-11-has.patch"
readonly VENDORED_INTL_PATCH_SHA256="154f48790e2a8eecd970438cda3caf3bfea5e0b72f5012f2dd0379d3e49de61a"
readonly VENDORED_CALL_FLAGS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0019-jscript-call-not-get-when-METHOD-PROPERTYGET-carries-arguments.patch"
readonly VENDORED_CALL_FLAGS_PATCH_SHA256="8e5c60b1eb3e9494abab7ff61f3e4cc8eed1f1d73a31623d76d07f24a35086fb"
readonly VENDORED_SHELL_BROWSER_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0020-ieframe-serve-SID_SShellBrowser-from-the-WebBrowser-control.patch"
readonly VENDORED_SHELL_BROWSER_PATCH_SHA256="b53e95a2d11125744c5abd25ad60c53d32b35adae0c451b4ff85b47b94e4c215"
readonly VENDORED_PREAUTH_BYPASS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0021-xgameruntime-use-preauth-without-oauth-refresh.patch"
readonly VENDORED_PREAUTH_BYPASS_PATCH_SHA256="8150133ce0f6bb7ac6d4c8076730539ee8a66d4e764a0990ae194f46731e9fe4"
readonly VENDORED_AGE_GROUP_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0022-xgameruntime-read-the-age-group-claim-it-matches.patch"
readonly VENDORED_AGE_GROUP_PATCH_SHA256="fa82b95bae0bd67c7a8d991d87a534ad1011fdcede02f015c8f10ef9e0433d77"
readonly VENDORED_MAPPED_IMAGE_READ_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0023-ntdll-read-the-main-image-back-as-it-was-mapped.patch"
readonly VENDORED_MAPPED_IMAGE_READ_PATCH_SHA256="d7e6b25a3a24b7dff612cdc2010497c8de012d9cd5e8e07dec5a5ac88e072f40"
readonly VENDORED_FULLSCREEN_FRAME_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0024-winex11-keep-a-window-s-frame-and-place-across-fullscreen-changes.patch"
readonly VENDORED_FULLSCREEN_FRAME_PATCH_SHA256="ef66075aeb8eddde47fdd4d2a41f307bb6c10b7aae22816d114aa96c778b5fd7"
readonly VENDORED_DEVICE_NAME_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0025-winevulkan-name-the-device-a-program-creates.patch"
readonly VENDORED_DEVICE_NAME_PATCH_SHA256="3284faaedda7948233837d0ebb27cf40dac909691e93167eb4e5f5cccfdc5028"
readonly VENDORED_APP_SAVE_PICKER_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0026-windows.storage-implement-the-Windows-App-SDK-file-save-picker.patch"
readonly VENDORED_APP_SAVE_PICKER_PATCH_SHA256="8a1963e28361edb0e1366e8f1a37391f9cc034dfa54921afabc8e57f7d882410"
readonly VENDORED_GAME_CONFIG_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0027-xgameruntime-accept-a-MicrosoftGame.config-without-an-MSAAppId.patch"
readonly VENDORED_GAME_CONFIG_PATCH_SHA256="1b2e0bd173232d108f1e688de6eb76b05cb29f464097b5ca1f9917e274ee48dd"
readonly VENDORED_WOW64_SUSPEND_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0028-ntdll-add-RtlWow64SuspendThread-semi-stub-implementation.patch"
readonly VENDORED_WOW64_SUSPEND_PATCH_SHA256="bc0601f7e8d838d4ebf7ea4b389d8d33339d55f525e6732a2b62547d99d24111"
readonly VENDORED_PLAIN_HTTP_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0029-xgameruntime-answer-an-http-URL-s-security-query-without-a-request.patch"
readonly VENDORED_PLAIN_HTTP_PATCH_SHA256="a772f86f0fd4a8d8ca5f3a087bd3806fc4d0e113577bd2af98f847181d129053"
readonly VENDORED_WAKE_ADDRESS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0030-ntdll-unlink-a-woken-wait-on-address-entry-before-releasing-it.patch"
readonly VENDORED_WAKE_ADDRESS_PATCH_SHA256="9b1b08da4c70ef6caeb7880a38332ec02269b4ca63dfa5929e9507efadc889a7"
readonly VENDORED_LISTEN_TIMEOUT_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0031-wininet-accept-INTERNET_OPTION_LISTEN_TIMEOUT-on-a-handle.patch"
readonly VENDORED_LISTEN_TIMEOUT_PATCH_SHA256="9db0b39a81db0befcd2520371a330374d3f4649ccdac64160921146eebd6d221"
readonly VENDORED_GAME_INVITE_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0032-xgameruntime-serve-the-XGameInvite-class.patch"
readonly VENDORED_GAME_INVITE_PATCH_SHA256="594bfc41f33ae54e65ddee685a8c1db4c3a69fff47da262360626df74c9c13d9"
readonly VENDORED_TITLE_APARTMENT_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0033-xgameruntime-leave-the-title-s-thread-its-COM-apartment-when-asked.patch"
readonly VENDORED_TITLE_APARTMENT_PATCH_SHA256="c9feaf96398b9f59c4763404b32f8bd368465fa82ad8c9641a1b26bca08ea43c"
readonly VENDORED_TITLE_PROGRAMS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0034-ntdll-start-a-title-s-other-executables-from-the-image-map.patch"
readonly VENDORED_TITLE_PROGRAMS_PATCH_SHA256="e99ab6904f3b2218ad582961ce3f3643957a9141647a085953b4667771b9353c"
readonly VENDORED_KEEP_MAXIMIZED_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0035-winex11-keep-a-maximized-window-maximized-while-it-is-fullscreen.patch"
readonly VENDORED_KEEP_MAXIMIZED_PATCH_SHA256="6abc2f6ccce93c334c5b3d5765b99c9c55d701a77c50bc5f07cf609241be4513"
readonly VENDORED_DIRECT_SYSCALLS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0036-ntdll-serve-direct-system-calls-when-asked.patch"
readonly VENDORED_DIRECT_SYSCALLS_PATCH_SHA256="e813b56a67bb9f5623bcffe258f112f50a7d31269659d45f9f2ce2cd9c7a0ddd"
readonly VENDORED_UWP_OPEN_PICKER_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0037-windows.storage-implement-the-file-open-picker.patch"
readonly VENDORED_UWP_OPEN_PICKER_PATCH_SHA256="8ac03fc3b60244bfa924bbdb1741d175ceea88283a70bff8a5907bda744dd78a"
readonly VENDORED_WAYLAND_KEYS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0038-winewayland-leave-the-keys-to-the-focused-window.patch"
readonly VENDORED_WAYLAND_KEYS_PATCH_SHA256="fc46e54a218f5fa31a7346e06ff3bb0b6e29380931295c466b9ec402d27e6259"
readonly VENDORED_GRABBED_CTRL_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0039-winex11-send-the-modifiers-a-keyboard-grab-kept-from-the-window.patch"
readonly VENDORED_GRABBED_CTRL_PATCH_SHA256="af3444aa7f3127f7ad0d822143ef7f134e846863f8535d7f23ff293107678cf3"
readonly VENDORED_VECTOR_REGISTERS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0040-ntdll-save-the-vector-registers-xsavec-leaves-out.patch"
readonly VENDORED_VECTOR_REGISTERS_PATCH_SHA256="1171fb5e5cefb5795f684a257d7d61fd49cbcc606784eca77970d7d1b4d409f2"
readonly VENDORED_CENTROID_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0041-wined3d-interpolate-at-the-centroid-when-a-shader-asks.patch"
readonly VENDORED_CENTROID_PATCH_SHA256="da21f4c85be5994335e20c5c0e217cf8d8261e55c1833ad4887d32476eb2e7c5"
readonly VENDORED_LICENSE_TOKEN_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0042-xgameruntime-ask-the-launcher-for-the-title-s-license-token.patch"
readonly VENDORED_LICENSE_TOKEN_PATCH_SHA256="df10e294727a791032f74cfc60b35ddababf7c9aa4b6d656384f326076d036d0"
readonly VENDORED_GLOBALROOT_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0043-ntdll-open-DOS-files-through-GLOBALROOT.patch"
readonly VENDORED_GLOBALROOT_PATCH_SHA256="dd2468e54d64df28c083543058d6931b0f00f6a55a92a16a9f82f75214914ece"
readonly VENDORED_TITLE_CLASSES_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0044-xgameruntime-serve-XError-XGameProtocol-and-XPersistentLocalStorage.patch"
readonly VENDORED_TITLE_CLASSES_PATCH_SHA256="5732d370cd61f2b465a933882c687c0ded5afe1b9abc7890767263640c45338c"
readonly VENDORED_GAME_SAVE_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0045-xgameruntime-serve-XGameSave-from-the-prefix.patch"
readonly VENDORED_GAME_SAVE_PATCH_SHA256="72f8f4285461df6b8e4688cdf7a80a66c5b1727a79a1184d98ccfe9818e7c3f5"
readonly VENDORED_XCURL_REQUESTS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0046-winhttp-send-the-requests-Microsoft-s-XCurl-makes.patch"
readonly VENDORED_XCURL_REQUESTS_PATCH_SHA256="3a84ca8b7247ad542422e3a1a993d54e3e3a74b04c74c4282f899e4fd9d8ad39"
readonly VENDORED_DEVICE_TOKEN_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0047-xgameruntime-name-the-device-in-a-title-s-token.patch"
readonly VENDORED_DEVICE_TOKEN_PATCH_SHA256="0b4a2c59a76983cfbf54d78d8cf848db11af26687aea4bf92f8c4c87d5206ebd"
readonly VENDORED_TITLE_EVENTS_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0048-xgameruntime-tell-a-title-its-user-its-services-and-its-port.patch"
readonly VENDORED_TITLE_EVENTS_PATCH_SHA256="716293bfc855d5ddf8ae08ac34efb43ba54778611a4f26b2d7d4eb68e56b4bf2"
readonly VENDORED_ADD_ON_LICENCES_PATCH="$PROJECT_ROOT/third_party/winegdk-native5/0049-xgameruntime-answer-for-the-Store-s-add-on-licences.patch"
readonly VENDORED_ADD_ON_LICENCES_PATCH_SHA256="124351c996a7034e8937ac97374fb6629ab758416aafcea3910592a3e54c9f85"
readonly SOURCE_SHA256SUMS="$PROJECT_ROOT/third_party/winegdk-native5/SOURCE-SHA256SUMS"
readonly SOURCE_SHA256SUMS_SHA256="fa0732f15ea9880d34178edf12b59ab93ab86874f47aa457cd9f82a48110f207"
readonly NTSYNC_UAPI_HEADER="$PROJECT_ROOT/third_party/linux-uapi/ntsync.h"
readonly NTSYNC_UAPI_HEADER_SHA256="006437ee52a3e04f921df77081eb5c21c44c71f598b10ac534c6ef9e78296262"
readonly GLIBC_CEILING="2.31"
readonly DEBIAN_SUITE="bullseye"
readonly DEBIAN_MIRROR="https://deb.debian.org/debian"
readonly DEBIAN_SECURITY_MIRROR="https://security.debian.org/debian-security"

readonly -a BUILD_PACKAGES=(
  build-essential
  ca-certificates
  bison
  flex
  gettext
  pkg-config
  python3-minimal
  gcc-mingw-w64-i686
  gcc-mingw-w64-x86-64
  libasound2-dev
  libdbus-1-dev
  libegl1-mesa-dev
  libfontconfig1-dev
  libfreetype6-dev
  libgl1-mesa-dev
  libgnutls28-dev
  libgstreamer1.0-dev
  libgstreamer-plugins-base1.0-dev
  libkrb5-dev
  libpcap-dev
  libpulse-dev
  libsdl2-dev
  libudev-dev
  libunwind-dev
  libusb-1.0-0-dev
  libvulkan-dev
  libwayland-dev
  libx11-dev
  libxcomposite-dev
  libxcursor-dev
  libxext-dev
  libxfixes-dev
  libxft-dev
  libxi-dev
  libxinerama-dev
  libxkbcommon-dev
  libxkbregistry-dev
  libxrandr-dev
  libxrender-dev
  libxxf86vm-dev
  wayland-protocols
)

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

usage() {
  cat >&2 <<EOF
Usage: $(basename -- "$0") WORK_ROOT WINEGDK_SOURCE_REPO

Builds commit $EXPECTED_COMMIT in a Bullseye user-namespace chroot and writes
only below WORK_ROOT. WORK_ROOT must be empty and must not be inside either
the BedrockOnLinux or WineGDK repository.
EOF
  exit "${1:-2}"
}

require_command() {
  command -v -- "$1" >/dev/null 2>&1 || die "required command not found: $1"
}

path_is_within() {
  local child="$1" parent="$2"
  [[ "$child" == "$parent" || "$child" == "$parent/"* ]]
}

find_subid_start() {
  local database="$1" name="$2" numeric_id="$3"
  awk -F: -v name="$name" -v numeric_id="$numeric_id" '
    ($1 == name || $1 == numeric_id) && $3 >= 65535 { print $2; exit }
  ' "$database"
}

assert_internal_namespace() {
  [[ "${BOL_WINEGDK_INTERNAL:-}" == 1 ]] || die "internal mode is private"
  [[ "$(id -u)" == 0 && "$(id -g)" == 0 ]] ||
    die "internal stage is not root inside its user namespace"
}

declare -a ACTIVE_MOUNTS=()

cleanup_mounts() {
  local index
  set +e
  for ((index=${#ACTIVE_MOUNTS[@]} - 1; index >= 0; index--)); do
    umount -R -l -- "${ACTIVE_MOUNTS[$index]}" 2>/dev/null || true
  done
}

bind_tree() {
  local source="$1" target="$2"
  mount --rbind -- "$source" "$target"
  mount --make-rslave -- "$target"
  ACTIVE_MOUNTS+=("$target")
}

bind_directory() {
  local source="$1" target="$2" mode="${3:-rw}"
  mount --bind -- "$source" "$target"
  ACTIVE_MOUNTS+=("$target")
  if [[ "$mode" == ro ]]; then
    mount -o remount,bind,ro -- "$target"
  fi
}

mount_chroot_runtime() {
  local rootfs="$1"
  mkdir -p -- "$rootfs/dev" "$rootfs/proc"
  bind_tree /dev "$rootfs/dev"
  bind_tree /proc "$rootfs/proc"
}

internal_foreign_stage() {
  local work_root="$1"
  local rootfs="$work_root/rootfs"

  assert_internal_namespace
  mkdir -p -- "$rootfs" "$work_root/cache/debootstrap" \
    "$work_root/tmp" "$work_root/home"
  export HOME="$work_root/home"
  export TMPDIR="$work_root/tmp"
  export XDG_CACHE_HOME="$work_root/cache"

  debootstrap \
    --arch=amd64 \
    --variant=minbase \
    --foreign \
    --components=main,contrib,non-free \
    --include=ca-certificates \
    --cache-dir="$work_root/cache/debootstrap" \
    "$DEBIAN_SUITE" "$rootfs" "$DEBIAN_MIRROR"
}

internal_prepare_stage() {
  local work_root="$1"
  local rootfs="$work_root/rootfs"

  assert_internal_namespace
  trap cleanup_mounts EXIT INT TERM
  mount_chroot_runtime "$rootfs"

  # Avoid a host-specific /run symlink and keep DNS configuration in rootfs.
  rm -f -- "$rootfs/etc/resolv.conf"
  cp -L -- /etc/resolv.conf "$rootfs/etc/resolv.conf"

  chroot "$rootfs" /usr/bin/env -i \
    HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LC_ALL=C LANG=C TZ=UTC \
    /debootstrap/debootstrap --second-stage

  cat >"$rootfs/etc/apt/sources.list" <<EOF
deb $DEBIAN_MIRROR $DEBIAN_SUITE main contrib non-free
deb $DEBIAN_MIRROR ${DEBIAN_SUITE}-updates main contrib non-free
deb $DEBIAN_SECURITY_MIRROR ${DEBIAN_SUITE}-security main contrib non-free
EOF

  # No daemon from a build dependency may start in the chroot.
  cat >"$rootfs/usr/sbin/policy-rc.d" <<'EOF'
#!/bin/sh
exit 101
EOF
  chmod 0755 "$rootfs/usr/sbin/policy-rc.d"

  chroot "$rootfs" /usr/bin/env -i \
    HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LC_ALL=C LANG=C TZ=UTC DEBIAN_FRONTEND=noninteractive \
    apt-get update
  chroot "$rootfs" /usr/bin/env -i \
    HOME=/root PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LC_ALL=C LANG=C TZ=UTC DEBIAN_FRONTEND=noninteractive \
    apt-get install -y --no-install-recommends "${BUILD_PACKAGES[@]}"
  chroot "$rootfs" apt-get clean
  chroot "$rootfs" dpkg-query -W -f='${binary:Package}\t${Version}\n' \
    >"$work_root/package-versions.tsv"
  install_ntsync_header "$rootfs"
}

install_ntsync_header() {
  # Bullseye's linux-libc-dev is kernel 5.10 and predates ntsync, so configure
  # would leave HAVE_LINUX_NTSYNC_H undefined and compile Wine's whole
  # in-process synchronization backend out to stubs. Every Win32 wait would
  # then be a wineserver round-trip, which serialises Minecraft's worker
  # threads and makes the game behave as if it were single-threaded (issues
  # #63/#139/#143/#148/#150). The header is a frozen ioctl ABI; see
  # third_party/linux-uapi/README.md. Installed after apt so no package
  # can overwrite it.
  local rootfs="$1" target="$1/usr/include/linux/ntsync.h"
  [[ -f "$NTSYNC_UAPI_HEADER" ]] || die "vendored linux/ntsync.h is missing"
  [[ "$(sha256sum "$NTSYNC_UAPI_HEADER" | cut -d' ' -f1)" == \
      "$NTSYNC_UAPI_HEADER_SHA256" ]] ||
    die "vendored linux/ntsync.h SHA-256 mismatch"
  if [[ -e "$target" ]]; then
    if cmp -s "$NTSYNC_UAPI_HEADER" "$target"; then
      return
    fi
    # Kernels 6.10 to 6.13 shipped a preview UAPI with only two ioctls. It
    # defines HAVE_LINUX_NTSYNC_H, so configure looks satisfied, yet Wine
    # gates the backend on NTSYNC_IOC_EVENT_READ and still compiles it out.
    # Debian 13's linux-libc-dev 6.12 is exactly this case, so replace an
    # incomplete header rather than dead-ending the build on it.
    if grep -q "NTSYNC_IOC_EVENT_READ" "$target"; then
      die "chroot linux/ntsync.h differs from the vendored copy"
    fi
    printf 'note: replacing an incomplete linux/ntsync.h (no %s)\n' \
      "NTSYNC_IOC_EVENT_READ"
  fi
  install -D -m 0644 "$NTSYNC_UAPI_HEADER" "$target"
}

assert_inproc_sync_enabled() {
  # The "/dev/ntsync" literal only survives when NTSYNC_IOC_EVENT_READ was
  # defined, so this is a direct check that the in-process synchronization
  # path is really in the artifact rather than silently stubbed out.
  local prefix="$1" server found=0
  while IFS= read -r -d '' server; do
    found=1
    grep -qa "/dev/ntsync" "$server" ||
      die "${server#"$prefix"/} has no ntsync path — in-process sync compiled out"
    # 0014: kernels without ntsync fall back to futex_waitv. The server only
    # reads WINEFSYNC when that backend is compiled in.
    grep -qa "WINEFSYNC" "$server" ||
      die "${server#"$prefix"/} has no fsync fallback — 0014 not built"
  done < <(find "$prefix" -type f -name wineserver -print0)
  ((found > 0)) || die "no wineserver found below $prefix"
}

assert_wayland_driver_built() {
  # configure drops winewayland.drv without stopping the build when any of
  # wayland-client, wayland-scanner, xkbcommon, xkbregistry or <linux/input.h>
  # is missing. The packager overlays this prefix onto the GE-Proton base, so
  # a module we did not build does not leave a hole: Proton's Wine 10 one
  # survives beside our Wine 11 win32u.so, fails to load on its win32u imports
  # and makes BOL_INPUT=wayland unable to start the game (issue #180).
  local prefix="$1" module
  for module in lib/wine/x86_64-unix/winewayland.so \
                lib/wine/x86_64-windows/winewayland.drv; do
    [[ -f "$prefix/$module" ]] ||
      die "$module was not built — Wayland driver configured out"
  done
}

internal_build_stage() {
  local work_root="$1" source_date_epoch="$2" make_jobs="$3"
  local rootfs="$work_root/rootfs"

  assert_internal_namespace
  trap cleanup_mounts EXIT INT TERM
  mount_chroot_runtime "$rootfs"
  mkdir -p -- "$rootfs/work/source" "$rootfs/work/build" \
    "$rootfs/work/prefix" "$rootfs/work/tmp" "$rootfs/work/home"
  bind_directory "$work_root/source" "$rootfs/work/source" ro
  bind_directory "$work_root/build" "$rootfs/work/build"
  bind_directory "$work_root/prefix" "$rootfs/work/prefix"
  bind_directory "$work_root/tmp" "$rootfs/work/tmp"
  bind_directory "$work_root/home" "$rootfs/work/home"

  cp -- "$PROJECT_ROOT/scripts/pe-stamp.py" "$work_root/tmp/pe-stamp.py"

  chroot "$rootfs" /usr/bin/env -i \
    HOME=/work/home TMPDIR=/work/tmp \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    LC_ALL=C LANG=C TZ=UTC \
    SOURCE_DATE_EPOCH="$source_date_epoch" MAKE_JOBS="$make_jobs" \
    /bin/bash -Eeuo pipefail -c '
      cd /work/build
      /work/source/configure \
        --enable-archs=i386,x86_64 \
        --disable-tests \
        --prefix=/work/prefix
      make -j"$MAKE_JOBS"
      # Stripped, the way Wine itself installs a release: its install rule
      # strips each module and writes the builtin mark back onto the PE ones.
      # The debugging sections were two thirds of the engine: 2.5 GB
      # installed, 863 MB to download, and again in every prefix.
      make install INSTALL_PROGRAM_FLAGS=-s
      # strip rewrites each PE file with the time of the run (binutils 2.35
      # does not read SOURCE_DATE_EPOCH there); put the link time back.
      python3 /work/tmp/pe-stamp.py "$SOURCE_DATE_EPOCH" /work/prefix/lib/wine
      # ntdll links libunwind but the sniper runtime ships none; bundle the
      # bullseye libunwind so the engine is self-contained (matches the
      # container build and the upstream engine layout).
      luw="$(readlink -f /usr/lib/x86_64-linux-gnu/libunwind.so.8)"
      mkdir -p /work/prefix/lib/x86_64-linux-gnu
      cp -a "$luw" "/work/prefix/lib/x86_64-linux-gnu/$(basename "$luw")"
      ln -sf "$(basename "$luw")" /work/prefix/lib/x86_64-linux-gnu/libunwind.so.8
    '
}

version_is_greater() {
  local candidate="$1" ceiling="$2" greatest
  greatest="$(printf '%s\n%s\n' "$candidate" "$ceiling" | sort -V | tail -n1)"
  [[ "$candidate" != "$ceiling" && "$greatest" == "$candidate" ]]
}

scan_glibc_requirements() {
  local work_root="$1"
  local prefix="$work_root/prefix"
  local report="$work_root/glibc-requirements.tsv"
  local file versions maximum relative
  local elf_count=0 failures=0

  : >"$report"
  printf 'max_glibc\tpath\n' >>"$report"

  while IFS= read -r -d '' file; do
    if ! readelf -h -- "$file" >/dev/null 2>&1; then
      continue
    fi
    ((elf_count += 1))
    versions="$(
      readelf --version-info -- "$file" 2>/dev/null |
        grep -oE 'GLIBC_[0-9]+([.][0-9]+)*' || true
    )"
    maximum="$(printf '%s\n' "$versions" | sed -n 's/^GLIBC_//p' | sort -Vu | tail -n1)"
    relative="${file#"$prefix"/}"
    printf '%s\t%s\n' "${maximum:--}" "$relative" >>"$report"
    if [[ -n "$maximum" ]] && version_is_greater "$maximum" "$GLIBC_CEILING"; then
      printf 'ABI violation: %s requires GLIBC_%s (> GLIBC_%s)\n' \
        "$relative" "$maximum" "$GLIBC_CEILING" >&2
      ((failures += 1))
    fi
  done < <(find "$prefix" -type f -print0)

  ((elf_count > 0)) || die "no ELF file found below $prefix"
  [[ -n "$(find "$prefix" -type f -name wineserver -print -quit)" ]] ||
    die "installed prefix does not contain wineserver"
  [[ -n "$(find "$prefix" -type f -path '*/x86_64-unix/ntdll.so' -print -quit)" ]] ||
    die "installed prefix does not contain x86_64-unix/ntdll.so"
  [[ ! -e "$prefix/lib/wine/i386-unix" &&
      ! -L "$prefix/lib/wine/i386-unix" ]] ||
    die "installed prefix unexpectedly contains an i386 Unix runtime"
  ((failures == 0)) ||
    die "$failures ELF file(s) exceed the GLIBC_$GLIBC_CEILING ceiling"
}

finalize_build() {
  local work_root="$1"
  local package_versions_sha256

  [[ "${BOL_WINEGDK_INTERNAL:-}" == 1 ]] || die "internal mode is private"
  [[ -f "$work_root/package-versions.tsv" ]] ||
    die "package version record is missing below $work_root"

  printf '==> Enforcing GLIBC_%s ABI ceiling\n' "$GLIBC_CEILING"
  scan_glibc_requirements "$work_root"

  printf '==> Verifying in-process synchronization (ntsync) is compiled in\n'
  assert_inproc_sync_enabled "$work_root/prefix"

  printf '==> Verifying the Wayland driver was built\n'
  assert_wayland_driver_built "$work_root/prefix"

  # Bind the installed bytes to the reviewed source/build inputs.  The engine
  # packager requires this machine-readable record; a caller-supplied commit
  # string alone is not accepted as provenance.
  package_versions_sha256="$(sha256sum "$work_root/package-versions.tsv" | cut -d' ' -f1)"
  install -m 0644 "$work_root/package-versions.tsv" \
    "$work_root/prefix/.bol-winegdk-package-versions.tsv"
  cat >"$work_root/prefix/.bol-winegdk-build.env" <<EOF
schema=1
winegdk_commit=$EXPECTED_COMMIT
source_manifest_sha256=$SOURCE_SHA256SUMS_SHA256
source_date_epoch=$EXPECTED_SOURCE_DATE_EPOCH
debian_suite=$DEBIAN_SUITE
glibc_ceiling=$GLIBC_CEILING
package_versions_sha256=$package_versions_sha256
EOF
}

case "${1:-}" in
  --internal-foreign)
    [[ $# == 2 ]] || die "invalid internal foreign-stage arguments"
    internal_foreign_stage "$2"
    exit 0
    ;;
  --internal-prepare)
    [[ $# == 2 ]] || die "invalid internal prepare-stage arguments"
    internal_prepare_stage "$2"
    exit 0
    ;;
  --internal-build)
    [[ $# == 4 ]] || die "invalid internal build-stage arguments"
    internal_build_stage "$2" "$3" "$4"
    exit 0
    ;;
  --internal-finalize)
    [[ $# == 2 ]] || die "invalid internal finalize-stage arguments"
    finalize_build "$2"
    exit 0
    ;;
  -h|--help)
    usage 0
    ;;
esac

[[ $# == 2 ]] || usage 2

for command_name in awk chroot cp debootstrap find flock git grep id mount \
  newgidmap newuidmap readelf realpath sed sha256sum sort tail tar umount unshare; do
  require_command "$command_name"
done

CONFIG_COMMIT="$(
  awk -F'"' '/^WINEGDK_SOURCE_COMMIT = "/ { print $2; exit }' \
    "$PROJECT_ROOT/bol/config.py"
)"; readonly CONFIG_COMMIT
[[ "$CONFIG_COMMIT" == "$EXPECTED_COMMIT" ]] ||
  die "bol/config.py pins '$CONFIG_COMMIT', expected '$EXPECTED_COMMIT'"
CONFIG_SOURCE_MANIFEST_SHA256="$(
  awk -F'"' '/^WINEGDK_SOURCE_MANIFEST_SHA256 = "/ { print $2; exit }' \
    "$PROJECT_ROOT/bol/config.py"
)"
readonly CONFIG_SOURCE_MANIFEST_SHA256
[[ "$CONFIG_SOURCE_MANIFEST_SHA256" == "$SOURCE_SHA256SUMS_SHA256" ]] ||
  die "bol/config.py source-manifest pin does not match the reviewed manifest"

SOURCE_REPO="$(realpath -- "$2")"
[[ -d "$SOURCE_REPO/.git" || -f "$SOURCE_REPO/.git" ]] ||
  die "not a Git repository: $SOURCE_REPO"

if [[ -L "$1" ]]; then
  die "WORK_ROOT must not be a symbolic link: $1"
fi
if [[ -e "$1" ]]; then
  [[ -d "$1" ]] || die "WORK_ROOT exists but is not a directory: $1"
  [[ -z "$(find "$1" -mindepth 1 -print -quit)" ]] ||
    die "WORK_ROOT must be empty: $1"
else
  mkdir -p -- "$1"
fi
WORK_ROOT="$(realpath -- "$1")"

[[ "$WORK_ROOT" != / ]] || die "refusing WORK_ROOT=/"
path_is_within "$WORK_ROOT" "$PROJECT_ROOT" &&
  die "WORK_ROOT must be outside the BedrockOnLinux repository"
path_is_within "$WORK_ROOT" "$SOURCE_REPO" &&
  die "WORK_ROOT must be outside the WineGDK source repository"

exec 9>"$WORK_ROOT/.build.lock"
flock -n 9 || die "another build owns $WORK_ROOT"

SOURCE_MODE=""
SOURCE_EXPORT_COMMIT=""
if GIT_OPTIONAL_LOCKS=0 git -C "$SOURCE_REPO" cat-file -e \
     "$EXPECTED_COMMIT^{commit}" 2>/dev/null; then
  ACTUAL_COMMIT="$(GIT_OPTIONAL_LOCKS=0 git -C "$SOURCE_REPO" rev-parse \
    "$EXPECTED_COMMIT^{commit}")"
  [[ "$ACTUAL_COMMIT" == "$EXPECTED_COMMIT" ]] ||
    die "commit resolution changed unexpectedly: $ACTUAL_COMMIT"
  SOURCE_MODE="target-commit"
  SOURCE_EXPORT_COMMIT="$EXPECTED_COMMIT"
  SOURCE_DATE_EPOCH="$(GIT_OPTIONAL_LOCKS=0 git -C "$SOURCE_REPO" show \
    -s --format=%ct "$EXPECTED_COMMIT")"
else
  # The local native-auth commit may not be available from every public clone.
  # Reproduce the exact target tree from its reviewed public parent plus the
  # hash-pinned r12 and native deltas without mutating the caller's repository.
  GIT_OPTIONAL_LOCKS=0 git -C "$SOURCE_REPO" cat-file -e \
    "$PUBLIC_BASE_COMMIT^{commit}" ||
    die "source repository contains neither target $EXPECTED_COMMIT nor "\
        "public base $PUBLIC_BASE_COMMIT"
  ACTUAL_BASE="$(GIT_OPTIONAL_LOCKS=0 git -C "$SOURCE_REPO" rev-parse \
    "$PUBLIC_BASE_COMMIT^{commit}")"
  [[ "$ACTUAL_BASE" == "$PUBLIC_BASE_COMMIT" ]] ||
    die "base commit resolution changed unexpectedly: $ACTUAL_BASE"
  [[ -f "$VENDORED_BASE_PATCH" ]] ||
    die "vendored WineGDK r12 base patch is missing"
  [[ "$(sha256sum "$VENDORED_BASE_PATCH" | cut -d' ' -f1)" == \
      "$VENDORED_BASE_PATCH_SHA256" ]] ||
    die "vendored WineGDK r12 base patch SHA-256 mismatch"
  [[ -f "$VENDORED_PATCH" ]] || die "vendored WineGDK native patch is missing"
  [[ "$(sha256sum "$VENDORED_PATCH" | cut -d' ' -f1)" == \
      "$VENDORED_PATCH_SHA256" ]] ||
    die "vendored WineGDK native patch SHA-256 mismatch"
  SOURCE_MODE="public-base+vendored-patches"
  SOURCE_EXPORT_COMMIT="$PUBLIC_BASE_COMMIT"
  SOURCE_DATE_EPOCH="$EXPECTED_SOURCE_DATE_EPOCH"
fi
[[ -f "$VENDORED_FOLLOWUP_PATCH" ]] ||
  die "vendored WineGDK file-picker follow-up patch is missing"
[[ "$(sha256sum "$VENDORED_FOLLOWUP_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_FOLLOWUP_PATCH_SHA256" ]] ||
  die "vendored WineGDK file-picker follow-up patch SHA-256 mismatch"
[[ -f "$VENDORED_ACHIEVEMENTS_PATCH" ]] ||
  die "vendored WineGDK Achievements patch is missing"
[[ "$(sha256sum "$VENDORED_ACHIEVEMENTS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_ACHIEVEMENTS_PATCH_SHA256" ]] ||
  die "vendored WineGDK Achievements patch SHA-256 mismatch"
[[ -f "$VENDORED_CONTEXT_CALLBACK_PATCH" ]] ||
  die "vendored WineGDK context-callback patch is missing"
[[ "$(sha256sum "$VENDORED_CONTEXT_CALLBACK_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_CONTEXT_CALLBACK_PATCH_SHA256" ]] ||
  die "vendored WineGDK context-callback patch SHA-256 mismatch"
[[ -f "$VENDORED_CLIENT_SURFACE_PATCH" ]] ||
  die "vendored X11 client-surface patch is missing"
[[ "$(sha256sum "$VENDORED_CLIENT_SURFACE_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_CLIENT_SURFACE_PATCH_SHA256" ]] ||
  die "vendored X11 client-surface patch SHA-256 mismatch"
[[ -f "$VENDORED_XSTORE_PATCH" ]] ||
  die "vendored XStore patch is missing"
[[ "$(sha256sum "$VENDORED_XSTORE_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_XSTORE_PATCH_SHA256" ]] ||
  die "vendored XStore patch SHA-256 mismatch"
[[ -f "$VENDORED_MAPPED_FD_PATCH" ]] ||
  die "vendored ntdll mapped-fd patch is missing"
[[ "$(sha256sum "$VENDORED_MAPPED_FD_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_MAPPED_FD_PATCH_SHA256" ]] ||
  die "vendored ntdll mapped-fd patch SHA-256 mismatch"
[[ -f "$VENDORED_PATH_MAP_PATCH" ]] ||
  die "vendored ntdll image-map path patch is missing"
[[ "$(sha256sum "$VENDORED_PATH_MAP_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_PATH_MAP_PATCH_SHA256" ]] ||
  die "vendored ntdll image-map path patch SHA-256 mismatch"
[[ -f "$VENDORED_XSYSTEM_PATCH" ]] ||
  die "vendored XSystem interface patch is missing"
[[ "$(sha256sum "$VENDORED_XSYSTEM_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_XSYSTEM_PATCH_SHA256" ]] ||
  die "vendored XSystem interface patch SHA-256 mismatch"
[[ -f "$VENDORED_SAVE_PICKER_PATCH" ]] ||
  die "vendored file save picker patch is missing"
[[ "$(sha256sum "$VENDORED_SAVE_PICKER_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_SAVE_PICKER_PATCH_SHA256" ]] ||
  die "vendored file save picker patch SHA-256 mismatch"
[[ -f "$VENDORED_WAYLAND_SEAT_PATCH" ]] ||
  die "vendored Wayland seat version patch is missing"
[[ "$(sha256sum "$VENDORED_WAYLAND_SEAT_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_WAYLAND_SEAT_PATCH_SHA256" ]] ||
  die "vendored Wayland seat version patch SHA-256 mismatch"
[[ -f "$VENDORED_GAMING_SERVICES_PATCH" ]] ||
  die "vendored Gaming Services version patch is missing"
[[ "$(sha256sum "$VENDORED_GAMING_SERVICES_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_GAMING_SERVICES_PATCH_SHA256" ]] ||
  die "vendored Gaming Services version patch SHA-256 mismatch"
[[ -f "$VENDORED_PRIVATE_USAGE_PATCH" ]] ||
  die "vendored PrivateUsage patch is missing"
[[ "$(sha256sum "$VENDORED_PRIVATE_USAGE_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_PRIVATE_USAGE_PATCH_SHA256" ]] ||
  die "vendored PrivateUsage patch SHA-256 mismatch"
[[ -f "$VENDORED_FSYNC_PATCH" ]] ||
  die "vendored fsync fallback patch is missing"
[[ "$(sha256sum "$VENDORED_FSYNC_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_FSYNC_PATCH_SHA256" ]] ||
  die "vendored fsync fallback patch SHA-256 mismatch"
[[ -f "$VENDORED_VM_COUNTERS_PATCH" ]] ||
  die "vendored process memory counters patch is missing"
[[ "$(sha256sum "$VENDORED_VM_COUNTERS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_VM_COUNTERS_PATCH_SHA256" ]] ||
  die "vendored process memory counters patch SHA-256 mismatch"
[[ -f "$VENDORED_TIME_ZONE_PATCH" ]] ||
  die "vendored time zone check patch is missing"
[[ "$(sha256sum "$VENDORED_TIME_ZONE_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_TIME_ZONE_PATCH_SHA256" ]] ||
  die "vendored time zone check patch SHA-256 mismatch"
[[ -f "$VENDORED_GAME_EVENT_PATCH" ]] ||
  die "vendored XGameEvent patch is missing"
[[ "$(sha256sum "$VENDORED_GAME_EVENT_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_GAME_EVENT_PATCH_SHA256" ]] ||
  die "vendored XGameEvent patch SHA-256 mismatch"
[[ -f "$VENDORED_INTL_PATCH" ]] ||
  die "vendored jscript Intl patch is missing"
[[ "$(sha256sum "$VENDORED_INTL_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_INTL_PATCH_SHA256" ]] ||
  die "vendored jscript Intl patch SHA-256 mismatch"
[[ -f "$VENDORED_CALL_FLAGS_PATCH" ]] ||
  die "vendored jscript call flags patch is missing"
[[ "$(sha256sum "$VENDORED_CALL_FLAGS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_CALL_FLAGS_PATCH_SHA256" ]] ||
  die "vendored jscript call flags patch SHA-256 mismatch"
[[ -f "$VENDORED_SHELL_BROWSER_PATCH" ]] ||
  die "vendored ieframe shell browser patch is missing"
[[ "$(sha256sum "$VENDORED_SHELL_BROWSER_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_SHELL_BROWSER_PATCH_SHA256" ]] ||
  die "vendored ieframe shell browser patch SHA-256 mismatch"
[[ -f "$VENDORED_PREAUTH_BYPASS_PATCH" ]] ||
  die "vendored xgameruntime preauth bypass patch is missing"
[[ "$(sha256sum "$VENDORED_PREAUTH_BYPASS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_PREAUTH_BYPASS_PATCH_SHA256" ]] ||
  die "vendored xgameruntime preauth bypass patch SHA-256 mismatch"
[[ -f "$VENDORED_AGE_GROUP_PATCH" ]] ||
  die "vendored xgameruntime age group patch is missing"
[[ "$(sha256sum "$VENDORED_AGE_GROUP_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_AGE_GROUP_PATCH_SHA256" ]] ||
  die "vendored xgameruntime age group patch SHA-256 mismatch"
[[ -f "$VENDORED_MAPPED_IMAGE_READ_PATCH" ]] ||
  die "vendored ntdll mapped image read patch is missing"
[[ "$(sha256sum "$VENDORED_MAPPED_IMAGE_READ_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_MAPPED_IMAGE_READ_PATCH_SHA256" ]] ||
  die "vendored ntdll mapped image read patch SHA-256 mismatch"
[[ -f "$VENDORED_FULLSCREEN_FRAME_PATCH" ]] ||
  die "vendored winex11 fullscreen frame patch is missing"
[[ "$(sha256sum "$VENDORED_FULLSCREEN_FRAME_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_FULLSCREEN_FRAME_PATCH_SHA256" ]] ||
  die "vendored winex11 fullscreen frame patch SHA-256 mismatch"
[[ -f "$VENDORED_DEVICE_NAME_PATCH" ]] ||
  die "vendored winevulkan device name patch is missing"
[[ "$(sha256sum "$VENDORED_DEVICE_NAME_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_DEVICE_NAME_PATCH_SHA256" ]] ||
  die "vendored winevulkan device name patch SHA-256 mismatch"
[[ -f "$VENDORED_APP_SAVE_PICKER_PATCH" ]] ||
  die "vendored Windows App SDK save picker patch is missing"
[[ "$(sha256sum "$VENDORED_APP_SAVE_PICKER_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_APP_SAVE_PICKER_PATCH_SHA256" ]] ||
  die "vendored Windows App SDK save picker patch SHA-256 mismatch"
[[ -f "$VENDORED_GAME_CONFIG_PATCH" ]] ||
  die "vendored MicrosoftGame.config MSAAppId patch is missing"
[[ "$(sha256sum "$VENDORED_GAME_CONFIG_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_GAME_CONFIG_PATCH_SHA256" ]] ||
  die "vendored MicrosoftGame.config MSAAppId patch SHA-256 mismatch"
[[ -f "$VENDORED_WOW64_SUSPEND_PATCH" ]] ||
  die "vendored RtlWow64SuspendThread patch is missing"
[[ "$(sha256sum "$VENDORED_WOW64_SUSPEND_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_WOW64_SUSPEND_PATCH_SHA256" ]] ||
  die "vendored RtlWow64SuspendThread patch SHA-256 mismatch"
[[ -f "$VENDORED_PLAIN_HTTP_PATCH" ]] ||
  die "vendored http:// security query patch is missing"
[[ "$(sha256sum "$VENDORED_PLAIN_HTTP_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_PLAIN_HTTP_PATCH_SHA256" ]] ||
  die "vendored http:// security query patch SHA-256 mismatch"
[[ -f "$VENDORED_WAKE_ADDRESS_PATCH" ]] ||
  die "vendored wait-on-address unlink patch is missing"
[[ "$(sha256sum "$VENDORED_WAKE_ADDRESS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_WAKE_ADDRESS_PATCH_SHA256" ]] ||
  die "vendored wait-on-address unlink patch SHA-256 mismatch"
[[ -f "$VENDORED_LISTEN_TIMEOUT_PATCH" ]] ||
  die "vendored wininet LISTEN_TIMEOUT patch is missing"
[[ "$(sha256sum "$VENDORED_LISTEN_TIMEOUT_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_LISTEN_TIMEOUT_PATCH_SHA256" ]] ||
  die "vendored wininet LISTEN_TIMEOUT patch SHA-256 mismatch"
[[ -f "$VENDORED_GAME_INVITE_PATCH" ]] ||
  die "vendored XGameInvite class patch is missing"
[[ "$(sha256sum "$VENDORED_GAME_INVITE_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_GAME_INVITE_PATCH_SHA256" ]] ||
  die "vendored XGameInvite class patch SHA-256 mismatch"
[[ -f "$VENDORED_TITLE_APARTMENT_PATCH" ]] ||
  die "vendored title apartment patch is missing"
[[ "$(sha256sum "$VENDORED_TITLE_APARTMENT_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_TITLE_APARTMENT_PATCH_SHA256" ]] ||
  die "vendored title apartment patch SHA-256 mismatch"
[[ -f "$VENDORED_TITLE_PROGRAMS_PATCH" ]] ||
  die "vendored title programs from the image map patch is missing"
[[ "$(sha256sum "$VENDORED_TITLE_PROGRAMS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_TITLE_PROGRAMS_PATCH_SHA256" ]] ||
  die "vendored title programs from the image map patch SHA-256 mismatch"
[[ -f "$VENDORED_KEEP_MAXIMIZED_PATCH" ]] ||
  die "vendored winex11 maximized while fullscreen patch is missing"
[[ "$(sha256sum "$VENDORED_KEEP_MAXIMIZED_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_KEEP_MAXIMIZED_PATCH_SHA256" ]] ||
  die "vendored winex11 maximized while fullscreen patch SHA-256 mismatch"
[[ -f "$VENDORED_DIRECT_SYSCALLS_PATCH" ]] ||
  die "vendored direct system call patch is missing"
[[ "$(sha256sum "$VENDORED_DIRECT_SYSCALLS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_DIRECT_SYSCALLS_PATCH_SHA256" ]] ||
  die "vendored direct system call patch SHA-256 mismatch"
[[ -f "$VENDORED_UWP_OPEN_PICKER_PATCH" ]] ||
  die "vendored UWP FileOpenPicker patch is missing"
[[ "$(sha256sum "$VENDORED_UWP_OPEN_PICKER_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_UWP_OPEN_PICKER_PATCH_SHA256" ]] ||
  die "vendored UWP FileOpenPicker patch SHA-256 mismatch"
[[ -f "$VENDORED_WAYLAND_KEYS_PATCH" ]] ||
  die "vendored winewayland held keys patch is missing"
[[ "$(sha256sum "$VENDORED_WAYLAND_KEYS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_WAYLAND_KEYS_PATCH_SHA256" ]] ||
  die "vendored winewayland held keys patch SHA-256 mismatch"
[[ -f "$VENDORED_GRABBED_CTRL_PATCH" ]] ||
  die "vendored winex11 grabbed modifiers patch is missing"
[[ "$(sha256sum "$VENDORED_GRABBED_CTRL_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_GRABBED_CTRL_PATCH_SHA256" ]] ||
  die "vendored winex11 grabbed modifiers patch SHA-256 mismatch"
[[ -f "$VENDORED_VECTOR_REGISTERS_PATCH" ]] ||
  die "vendored vector register patch is missing"
[[ "$(sha256sum "$VENDORED_VECTOR_REGISTERS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_VECTOR_REGISTERS_PATCH_SHA256" ]] ||
  die "vendored vector register patch SHA-256 mismatch"
[[ -f "$VENDORED_CENTROID_PATCH" ]] ||
  die "vendored wined3d centroid patch is missing"
[[ "$(sha256sum "$VENDORED_CENTROID_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_CENTROID_PATCH_SHA256" ]] ||
  die "vendored wined3d centroid patch SHA-256 mismatch"
[[ -f "$VENDORED_LICENSE_TOKEN_PATCH" ]] ||
  die "vendored store license token patch is missing"
[[ "$(sha256sum "$VENDORED_LICENSE_TOKEN_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_LICENSE_TOKEN_PATCH_SHA256" ]] ||
  die "vendored store license token patch SHA-256 mismatch"
[[ -f "$VENDORED_GLOBALROOT_PATCH" ]] ||
  die "vendored files through GLOBALROOT patch is missing"
[[ "$(sha256sum "$VENDORED_GLOBALROOT_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_GLOBALROOT_PATCH_SHA256" ]] ||
  die "vendored files through GLOBALROOT patch SHA-256 mismatch"
[[ -f "$VENDORED_TITLE_CLASSES_PATCH" ]] ||
  die "vendored title runtime classes patch is missing"
[[ "$(sha256sum "$VENDORED_TITLE_CLASSES_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_TITLE_CLASSES_PATCH_SHA256" ]] ||
  die "vendored title runtime classes patch SHA-256 mismatch"
[[ -f "$VENDORED_GAME_SAVE_PATCH" ]] ||
  die "vendored XGameSave patch is missing"
[[ "$(sha256sum "$VENDORED_GAME_SAVE_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_GAME_SAVE_PATCH_SHA256" ]] ||
  die "vendored XGameSave patch SHA-256 mismatch"
[[ -f "$VENDORED_XCURL_REQUESTS_PATCH" ]] ||
  die "vendored winhttp XCurl requests patch is missing"
[[ "$(sha256sum "$VENDORED_XCURL_REQUESTS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_XCURL_REQUESTS_PATCH_SHA256" ]] ||
  die "vendored winhttp XCurl requests patch SHA-256 mismatch"
[[ -f "$VENDORED_DEVICE_TOKEN_PATCH" ]] ||
  die "vendored title device token patch is missing"
[[ "$(sha256sum "$VENDORED_DEVICE_TOKEN_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_DEVICE_TOKEN_PATCH_SHA256" ]] ||
  die "vendored title device token patch SHA-256 mismatch"
[[ -f "$VENDORED_TITLE_EVENTS_PATCH" ]] ||
  die "vendored title user, services and port patch is missing"
[[ "$(sha256sum "$VENDORED_TITLE_EVENTS_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_TITLE_EVENTS_PATCH_SHA256" ]] ||
  die "vendored title user, services and port patch SHA-256 mismatch"
[[ -f "$VENDORED_ADD_ON_LICENCES_PATCH" ]] ||
  die "vendored store add-on licences patch is missing"
[[ "$(sha256sum "$VENDORED_ADD_ON_LICENCES_PATCH" | cut -d' ' -f1)" == \
    "$VENDORED_ADD_ON_LICENCES_PATCH_SHA256" ]] ||
  die "vendored store add-on licences patch SHA-256 mismatch"
[[ "$SOURCE_DATE_EPOCH" == "$EXPECTED_SOURCE_DATE_EPOCH" ]] ||
  die "WineGDK source timestamp changed: $SOURCE_DATE_EPOCH"

HOST_UID="$(id -u)"
HOST_GID="$(id -g)"
HOST_USER="$(id -un)"
SUBUID_START="$(find_subid_start /etc/subuid "$HOST_USER" "$HOST_UID")"
SUBGID_START="$(find_subid_start /etc/subgid "$HOST_USER" "$HOST_GID")"
[[ "$SUBUID_START" =~ ^[0-9]+$ ]] ||
  die "need a /etc/subuid range of at least 65535 IDs for $HOST_USER"
[[ "$SUBGID_START" =~ ^[0-9]+$ ]] ||
  die "need a /etc/subgid range of at least 65535 IDs for $HOST_USER"

MAKE_JOBS="${MAKE_JOBS:-$(nproc)}"
[[ "$MAKE_JOBS" =~ ^[1-9][0-9]*$ ]] || die "invalid MAKE_JOBS: $MAKE_JOBS"

readonly -a USER_NAMESPACE_ARGS=(
  --user
  --map-users "0:${HOST_UID}:1"
  --map-users "1:${SUBUID_START}:65535"
  --map-groups "0:${HOST_GID}:1"
  --map-groups "1:${SUBGID_START}:65535"
  --setgid 0
  --setuid 0
)

# Fail before downloading anything if newuidmap/newgidmap or kernel policy do
# not permit the exact two-range mapping required by the build.
unshare "${USER_NAMESPACE_ARGS[@]}" -- /usr/bin/true ||
  die "the required user/subuid namespace mapping is unavailable"

mkdir -p -- "$WORK_ROOT/cache" "$WORK_ROOT/home" "$WORK_ROOT/tmp" \
  "$WORK_ROOT/source" "$WORK_ROOT/build" "$WORK_ROOT/prefix"

cat >"$WORK_ROOT/build-inputs.txt" <<EOF
winegdk_commit=$EXPECTED_COMMIT
source_mode=$SOURCE_MODE
source_export_commit=$SOURCE_EXPORT_COMMIT
public_base_commit=$PUBLIC_BASE_COMMIT
vendored_base_patch_sha256=$VENDORED_BASE_PATCH_SHA256
vendored_patch_sha256=$VENDORED_PATCH_SHA256
vendored_followup_patch_sha256=$VENDORED_FOLLOWUP_PATCH_SHA256
vendored_achievements_patch_sha256=$VENDORED_ACHIEVEMENTS_PATCH_SHA256
vendored_context_callback_patch_sha256=$VENDORED_CONTEXT_CALLBACK_PATCH_SHA256
vendored_client_surface_patch_sha256=$VENDORED_CLIENT_SURFACE_PATCH_SHA256
vendored_xstore_patch_sha256=$VENDORED_XSTORE_PATCH_SHA256
vendored_mapped_fd_patch_sha256=$VENDORED_MAPPED_FD_PATCH_SHA256
vendored_path_map_patch_sha256=$VENDORED_PATH_MAP_PATCH_SHA256
vendored_xsystem_patch_sha256=$VENDORED_XSYSTEM_PATCH_SHA256
vendored_save_picker_patch_sha256=$VENDORED_SAVE_PICKER_PATCH_SHA256
vendored_wayland_seat_patch_sha256=$VENDORED_WAYLAND_SEAT_PATCH_SHA256
vendored_gaming_services_patch_sha256=$VENDORED_GAMING_SERVICES_PATCH_SHA256
vendored_private_usage_patch_sha256=$VENDORED_PRIVATE_USAGE_PATCH_SHA256
vendored_fsync_patch_sha256=$VENDORED_FSYNC_PATCH_SHA256
vendored_vm_counters_patch_sha256=$VENDORED_VM_COUNTERS_PATCH_SHA256
vendored_time_zone_patch_sha256=$VENDORED_TIME_ZONE_PATCH_SHA256
vendored_game_event_patch_sha256=$VENDORED_GAME_EVENT_PATCH_SHA256
vendored_intl_patch_sha256=$VENDORED_INTL_PATCH_SHA256
vendored_call_flags_patch_sha256=$VENDORED_CALL_FLAGS_PATCH_SHA256
vendored_shell_browser_patch_sha256=$VENDORED_SHELL_BROWSER_PATCH_SHA256
vendored_preauth_bypass_patch_sha256=$VENDORED_PREAUTH_BYPASS_PATCH_SHA256
vendored_age_group_patch_sha256=$VENDORED_AGE_GROUP_PATCH_SHA256
vendored_mapped_image_read_patch_sha256=$VENDORED_MAPPED_IMAGE_READ_PATCH_SHA256
vendored_fullscreen_frame_patch_sha256=$VENDORED_FULLSCREEN_FRAME_PATCH_SHA256
vendored_device_name_patch_sha256=$VENDORED_DEVICE_NAME_PATCH_SHA256
vendored_app_save_picker_patch_sha256=$VENDORED_APP_SAVE_PICKER_PATCH_SHA256
vendored_game_config_patch_sha256=$VENDORED_GAME_CONFIG_PATCH_SHA256
vendored_wow64_suspend_patch_sha256=$VENDORED_WOW64_SUSPEND_PATCH_SHA256
vendored_plain_http_patch_sha256=$VENDORED_PLAIN_HTTP_PATCH_SHA256
vendored_wake_address_patch_sha256=$VENDORED_WAKE_ADDRESS_PATCH_SHA256
vendored_listen_timeout_patch_sha256=$VENDORED_LISTEN_TIMEOUT_PATCH_SHA256
vendored_game_invite_patch_sha256=$VENDORED_GAME_INVITE_PATCH_SHA256
vendored_title_apartment_patch_sha256=$VENDORED_TITLE_APARTMENT_PATCH_SHA256
vendored_title_programs_patch_sha256=$VENDORED_TITLE_PROGRAMS_PATCH_SHA256
vendored_keep_maximized_patch_sha256=$VENDORED_KEEP_MAXIMIZED_PATCH_SHA256
vendored_direct_syscalls_patch_sha256=$VENDORED_DIRECT_SYSCALLS_PATCH_SHA256
vendored_uwp_open_picker_patch_sha256=$VENDORED_UWP_OPEN_PICKER_PATCH_SHA256
vendored_wayland_keys_patch_sha256=$VENDORED_WAYLAND_KEYS_PATCH_SHA256
vendored_grabbed_ctrl_patch_sha256=$VENDORED_GRABBED_CTRL_PATCH_SHA256
vendored_vector_registers_patch_sha256=$VENDORED_VECTOR_REGISTERS_PATCH_SHA256
vendored_centroid_patch_sha256=$VENDORED_CENTROID_PATCH_SHA256
vendored_license_token_patch_sha256=$VENDORED_LICENSE_TOKEN_PATCH_SHA256
vendored_globalroot_patch_sha256=$VENDORED_GLOBALROOT_PATCH_SHA256
vendored_title_classes_patch_sha256=$VENDORED_TITLE_CLASSES_PATCH_SHA256
vendored_game_save_patch_sha256=$VENDORED_GAME_SAVE_PATCH_SHA256
vendored_xcurl_requests_patch_sha256=$VENDORED_XCURL_REQUESTS_PATCH_SHA256
vendored_device_token_patch_sha256=$VENDORED_DEVICE_TOKEN_PATCH_SHA256
vendored_title_events_patch_sha256=$VENDORED_TITLE_EVENTS_PATCH_SHA256
vendored_add_on_licences_patch_sha256=$VENDORED_ADD_ON_LICENCES_PATCH_SHA256
source_sha256sums_sha256=$SOURCE_SHA256SUMS_SHA256
source_date_epoch=$SOURCE_DATE_EPOCH
debian_suite=$DEBIAN_SUITE
debian_mirror=$DEBIAN_MIRROR
glibc_ceiling=$GLIBC_CEILING
host_uid=$HOST_UID
host_gid=$HOST_GID
subuid_start=$SUBUID_START
subgid_start=$SUBGID_START
make_jobs=$MAKE_JOBS
EOF

printf '==> Bullseye foreign bootstrap\n'
BOL_WINEGDK_INTERNAL=1 unshare "${USER_NAMESPACE_ARGS[@]}" \
  --mount --propagation private -- \
  "$SCRIPT_PATH" --internal-foreign "$WORK_ROOT"

printf '==> Bullseye second stage and build dependencies\n'
BOL_WINEGDK_INTERNAL=1 unshare "${USER_NAMESPACE_ARGS[@]}" \
  --mount --propagation private -- \
  "$SCRIPT_PATH" --internal-prepare "$WORK_ROOT"

printf '==> Exporting pinned WineGDK source without modifying its repository\n'
GIT_OPTIONAL_LOCKS=0 git -C "$SOURCE_REPO" archive --format=tar \
  "$SOURCE_EXPORT_COMMIT" | tar -xf - -C "$WORK_ROOT/source"
if [[ "$SOURCE_MODE" == "public-base+vendored-patches" ]]; then
  git -C "$WORK_ROOT/source" apply --check "$VENDORED_BASE_PATCH" ||
    die "vendored WineGDK r12 patch does not apply to the public base"
  git -C "$WORK_ROOT/source" apply "$VENDORED_BASE_PATCH" ||
    die "could not apply vendored WineGDK r12 patch"
  git -C "$WORK_ROOT/source" apply --check "$VENDORED_PATCH" ||
    die "vendored WineGDK native patch does not apply after the r12 delta"
  git -C "$WORK_ROOT/source" apply "$VENDORED_PATCH" ||
    die "could not apply vendored WineGDK native patch"
fi
git -C "$WORK_ROOT/source" apply --check "$VENDORED_FOLLOWUP_PATCH" ||
  die "vendored WineGDK file-picker follow-up patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_FOLLOWUP_PATCH" ||
  die "could not apply vendored WineGDK file-picker follow-up patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_ACHIEVEMENTS_PATCH" ||
  die "vendored WineGDK Achievements patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_ACHIEVEMENTS_PATCH" ||
  die "could not apply vendored WineGDK Achievements patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_CONTEXT_CALLBACK_PATCH" ||
  die "vendored WineGDK context-callback patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_CONTEXT_CALLBACK_PATCH" ||
  die "could not apply vendored WineGDK context-callback patch"
printf '==> Applying X11 client-surface geometry backport\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_CLIENT_SURFACE_PATCH" ||
  die "vendored X11 client-surface patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_CLIENT_SURFACE_PATCH" ||
  die "could not apply vendored X11 client-surface patch"
printf '==> Applying the XStore honest-failure fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_XSTORE_PATCH" ||
  die "vendored XStore patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_XSTORE_PATCH" ||
  die "could not apply vendored XStore patch"
printf '==> Applying the ntdll mapped-fd main-image loader\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_MAPPED_FD_PATCH" ||
  die "vendored ntdll mapped-fd patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_MAPPED_FD_PATCH" ||
  die "could not apply vendored ntdll mapped-fd patch"
printf '==> Applying the ntdll image-map path support\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_PATH_MAP_PATCH" ||
  die "vendored ntdll image-map path patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_PATH_MAP_PATCH" ||
  die "could not apply vendored ntdll image-map path patch"
printf '==> Applying the XSystem interface revisions\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_XSYSTEM_PATCH" ||
  die "vendored XSystem interface patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_XSYSTEM_PATCH" ||
  die "could not apply vendored XSystem interface patch"
printf '==> Applying the Windows.Storage file save picker\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_SAVE_PICKER_PATCH" ||
  die "vendored file save picker patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_SAVE_PICKER_PATCH" ||
  die "could not apply vendored file save picker patch"
printf '==> Applying the Wayland seat version fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_WAYLAND_SEAT_PATCH" ||
  die "vendored Wayland seat version patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_WAYLAND_SEAT_PATCH" ||
  die "could not apply vendored Wayland seat version patch"
printf '==> Applying the Gaming Services version fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_GAMING_SERVICES_PATCH" ||
  die "vendored Gaming Services version patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_GAMING_SERVICES_PATCH" ||
  die "could not apply vendored Gaming Services version patch"
printf '==> Applying the GetProcessMemoryInfo PrivateUsage fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_PRIVATE_USAGE_PATCH" ||
  die "vendored PrivateUsage patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_PRIVATE_USAGE_PATCH" ||
  die "could not apply vendored PrivateUsage patch"
printf '==> Applying the fsync fallback for kernels without ntsync\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_FSYNC_PATCH" ||
  die "vendored fsync fallback patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_FSYNC_PATCH" ||
  die "could not apply vendored fsync fallback patch"
printf '==> Applying the per-frame process memory counters fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_VM_COUNTERS_PATCH" ||
  die "vendored process memory counters patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_VM_COUNTERS_PATCH" ||
  die "could not apply vendored process memory counters patch"
printf '==> Applying the per-frame time zone check fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_TIME_ZONE_PATCH" ||
  die "vendored time zone check patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_TIME_ZONE_PATCH" ||
  die "could not apply vendored time zone check patch"
printf '==> Applying the XGameEvent runtime class\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_GAME_EVENT_PATCH" ||
  die "vendored XGameEvent patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_GAME_EVENT_PATCH" ||
  die "could not apply vendored XGameEvent patch"
printf '==> Applying the jscript Intl object\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_INTL_PATCH" ||
  die "vendored jscript Intl patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_INTL_PATCH" ||
  die "could not apply vendored jscript Intl patch"
printf '==> Applying the jscript call flags fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_CALL_FLAGS_PATCH" ||
  die "vendored jscript call flags patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_CALL_FLAGS_PATCH" ||
  die "could not apply vendored jscript call flags patch"
printf '==> Applying the ieframe shell browser window fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_SHELL_BROWSER_PATCH" ||
  die "vendored ieframe shell browser patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_SHELL_BROWSER_PATCH" ||
  die "could not apply vendored ieframe shell browser patch"
printf '==> Applying the xgameruntime preauth bypass fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_PREAUTH_BYPASS_PATCH" ||
  die "vendored xgameruntime preauth bypass patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_PREAUTH_BYPASS_PATCH" ||
  die "could not apply vendored xgameruntime preauth bypass patch"
printf '==> Applying the xgameruntime age group fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_AGE_GROUP_PATCH" ||
  die "vendored xgameruntime age group patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_AGE_GROUP_PATCH" ||
  die "could not apply vendored xgameruntime age group patch"
printf '==> Applying the ntdll mapped main image read-back fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_MAPPED_IMAGE_READ_PATCH" ||
  die "vendored ntdll mapped image read patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_MAPPED_IMAGE_READ_PATCH" ||
  die "could not apply vendored ntdll mapped image read patch"
printf '==> Applying the winex11 fullscreen frame fix\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_FULLSCREEN_FRAME_PATCH" ||
  die "vendored winex11 fullscreen frame patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_FULLSCREEN_FRAME_PATCH" ||
  die "could not apply vendored winex11 fullscreen frame patch"
printf '==> Applying the winevulkan device name line\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_DEVICE_NAME_PATCH" ||
  die "vendored winevulkan device name patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_DEVICE_NAME_PATCH" ||
  die "could not apply vendored winevulkan device name patch"
printf '==> Applying the Windows App SDK save picker\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_APP_SAVE_PICKER_PATCH" ||
  die "vendored Windows App SDK save picker patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_APP_SAVE_PICKER_PATCH" ||
  die "could not apply vendored Windows App SDK save picker patch"
printf '==> Applying the MicrosoftGame.config without an MSAAppId\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_GAME_CONFIG_PATCH" ||
  die "vendored MicrosoftGame.config MSAAppId patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_GAME_CONFIG_PATCH" ||
  die "could not apply vendored MicrosoftGame.config MSAAppId patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_WOW64_SUSPEND_PATCH" ||
  die "vendored RtlWow64SuspendThread patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_WOW64_SUSPEND_PATCH" ||
  die "could not apply vendored RtlWow64SuspendThread patch"
printf '==> Applying the http:// security query without a request\n'
git -C "$WORK_ROOT/source" apply --check "$VENDORED_PLAIN_HTTP_PATCH" ||
  die "vendored http:// security query patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_PLAIN_HTTP_PATCH" ||
  die "could not apply vendored http:// security query patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_WAKE_ADDRESS_PATCH" ||
  die "vendored wait-on-address unlink patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_WAKE_ADDRESS_PATCH" ||
  die "could not apply vendored wait-on-address unlink patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_LISTEN_TIMEOUT_PATCH" ||
  die "vendored wininet LISTEN_TIMEOUT patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_LISTEN_TIMEOUT_PATCH" ||
  die "could not apply vendored wininet LISTEN_TIMEOUT patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_GAME_INVITE_PATCH" ||
  die "vendored XGameInvite class patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_GAME_INVITE_PATCH" ||
  die "could not apply vendored XGameInvite class patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_TITLE_APARTMENT_PATCH" ||
  die "vendored title apartment patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_TITLE_APARTMENT_PATCH" ||
  die "could not apply vendored title apartment patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_TITLE_PROGRAMS_PATCH" ||
  die "vendored title programs from the image map patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_TITLE_PROGRAMS_PATCH" ||
  die "could not apply vendored title programs from the image map patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_KEEP_MAXIMIZED_PATCH" ||
  die "vendored winex11 maximized while fullscreen patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_KEEP_MAXIMIZED_PATCH" ||
  die "could not apply vendored winex11 maximized while fullscreen patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_DIRECT_SYSCALLS_PATCH" ||
  die "vendored direct system call patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_DIRECT_SYSCALLS_PATCH" ||
  die "could not apply vendored direct system call patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_UWP_OPEN_PICKER_PATCH" ||
  die "vendored UWP FileOpenPicker patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_UWP_OPEN_PICKER_PATCH" ||
  die "could not apply vendored UWP FileOpenPicker patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_WAYLAND_KEYS_PATCH" ||
  die "vendored winewayland held keys patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_WAYLAND_KEYS_PATCH" ||
  die "could not apply vendored winewayland held keys patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_GRABBED_CTRL_PATCH" ||
  die "vendored winex11 grabbed modifiers patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_GRABBED_CTRL_PATCH" ||
  die "could not apply vendored winex11 grabbed modifiers patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_VECTOR_REGISTERS_PATCH" ||
  die "vendored vector register patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_VECTOR_REGISTERS_PATCH" ||
  die "could not apply vendored vector register patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_CENTROID_PATCH" ||
  die "vendored wined3d centroid patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_CENTROID_PATCH" ||
  die "could not apply vendored wined3d centroid patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_LICENSE_TOKEN_PATCH" ||
  die "vendored store license token patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_LICENSE_TOKEN_PATCH" ||
  die "could not apply vendored store license token patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_GLOBALROOT_PATCH" ||
  die "vendored files through GLOBALROOT patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_GLOBALROOT_PATCH" ||
  die "could not apply vendored files through GLOBALROOT patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_TITLE_CLASSES_PATCH" ||
  die "vendored title runtime classes patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_TITLE_CLASSES_PATCH" ||
  die "could not apply vendored title runtime classes patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_GAME_SAVE_PATCH" ||
  die "vendored XGameSave patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_GAME_SAVE_PATCH" ||
  die "could not apply vendored XGameSave patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_XCURL_REQUESTS_PATCH" ||
  die "vendored winhttp XCurl requests patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_XCURL_REQUESTS_PATCH" ||
  die "could not apply vendored winhttp XCurl requests patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_DEVICE_TOKEN_PATCH" ||
  die "vendored title device token patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_DEVICE_TOKEN_PATCH" ||
  die "could not apply vendored title device token patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_TITLE_EVENTS_PATCH" ||
  die "vendored title user, services and port patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_TITLE_EVENTS_PATCH" ||
  die "could not apply vendored title user, services and port patch"
git -C "$WORK_ROOT/source" apply --check "$VENDORED_ADD_ON_LICENCES_PATCH" ||
  die "vendored store add-on licences patch does not apply"
git -C "$WORK_ROOT/source" apply "$VENDORED_ADD_ON_LICENCES_PATCH" ||
  die "could not apply vendored store add-on licences patch"
[[ -f "$SOURCE_SHA256SUMS" ]] || die "WineGDK source hash manifest is missing"
[[ "$(sha256sum "$SOURCE_SHA256SUMS" | cut -d' ' -f1)" == \
    "$SOURCE_SHA256SUMS_SHA256" ]] ||
  die "WineGDK source hash manifest SHA-256 mismatch"
(
  cd "$WORK_ROOT/source"
  sha256sum --strict -c "$SOURCE_SHA256SUMS" >/dev/null
) || die "exported WineGDK source does not match the reviewed native delta"

printf '==> Building WineGDK in Bullseye\n'
BOL_WINEGDK_INTERNAL=1 unshare "${USER_NAMESPACE_ARGS[@]}" \
  --mount --propagation private -- \
  "$SCRIPT_PATH" --internal-build "$WORK_ROOT" \
  "$SOURCE_DATE_EPOCH" "$MAKE_JOBS"

BOL_WINEGDK_INTERNAL=1 "$SCRIPT_PATH" --internal-finalize "$WORK_ROOT"

printf '\nBuild complete (not packaged or published).\n'
printf 'Install prefix: %s\n' "$WORK_ROOT/prefix"
printf 'ABI report:     %s\n' "$WORK_ROOT/glibc-requirements.tsv"
