#!/bin/bash
# run.sh — the whole bench, as root in a Fedora container (engine-bench.yml).
#
# /repo is the checkout and /out takes the pictures and logs. CHECKS picks the
# checks; BENCH_ENVIRONMENT holds NAME=value settings for them. The published
# prefix is run for comparison only: the patched one decides.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=/work
for setting in ${BENCH_ENVIRONMENT:-}; do export "${setting?}"; done

echo "== Packages"
dnf -y -q --setopt=install_weak_deps=False install \
  git gcc make flex bison gettext perl-interpreter diffutils findutils file \
  mingw64-gcc freetype-devel fontconfig-devel gnutls-devel dbus-devel \
  libunwind-devel systemd-devel SDL2-devel vulkan-loader-devel vulkan-headers \
  libX11-devel libXcomposite-devel libXcursor-devel libXext-devel \
  libXfixes-devel libXi-devel libXinerama-devel libXrandr-devel \
  libXrender-devel libXxf86vm-devel mesa-libGL-devel mesa-libEGL-devel \
  gnome-shell mutter xorg-x11-server-Xwayland mesa-vulkan-drivers \
  mesa-dri-drivers dbus-daemon glib2 python3-pillow google-noto-sans-fonts \
  > /out/dnf.log 2>&1 || { tail -30 /out/dnf.log; exit 1; }
rpm -q gnome-shell mutter xorg-x11-server-Xwayland mesa-vulkan-drivers

bash "$HERE/build.sh" "$WORK" || exit 1
cd "$WORK" || exit 1

status=0
for check in ${CHECKS:-mapped gnome}; do
  for wine in wine-published wine-patched; do
    echo "== $check on $wine"
    case $check in
      mapped) timeout 600 python3 "$HERE/mapped.py" "$WORK/$wine" mapped.exe ;;
      gnome)
        export XDG_RUNTIME_DIR=/run/user/0
        mkdir -p -m 0700 "$XDG_RUNTIME_DIR" /run/dbus /tmp/.X11-unix
        chmod 1777 /tmp/.X11-unix
        [ -S /run/dbus/system_bus_socket ] || dbus-daemon --system --fork
        timeout 1200 dbus-run-session -- python3 "$HERE/gnome.py" \
          "$WORK/$wine" gamewin.exe "/out/$wine" ;;
      *) echo "no such check: $check"; false ;;
    esac
    result=$?
    echo "== $check on $wine: $result"
    [ "$wine" = wine-published ] || [ $result = 0 ] || status=1
  done
done
exit $status
