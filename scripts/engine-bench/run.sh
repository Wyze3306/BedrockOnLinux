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
  gnome-shell mutter python3-gobject xprop xwininfo \
  xorg-x11-server-Xwayland xorg-x11-server-Xvfb mesa-vulkan-drivers \
  mesa-dri-drivers dbus-daemon glib2 python3-pillow google-noto-sans-fonts \
  python3 \
  > /out/dnf.log 2>&1 || { tail -30 /out/dnf.log; exit 1; }
rpm -q gnome-shell mutter xorg-x11-server-Xwayland mesa-vulkan-drivers

case " ${CHECKS:-} " in
  *" pace "*)
    dnf -y -q --setopt=install_weak_deps=False install \
      weston gcc-c++ mingw64-gcc-c++ mingw64-winpthreads-static mingw-w64-tools \
      meson ninja-build glslang python3-mako python3-pyyaml python3-packaging \
      llvm-devel libdrm-devel wayland-devel wayland-protocols-devel \
      libxcb-devel libX11-devel libxshmfence-devel xcb-util-keysyms-devel \
      libXrandr-devel libdisplay-info-devel libzstd-devel zlib-ng-compat-devel \
      expat-devel elfutils-libelf-devel xorg-x11-server-Xvfb \
      >> /out/dnf.log 2>&1 || { tail -30 /out/dnf.log; exit 1; }
    bash "$HERE/lavapipe.sh" "$WORK" || exit 1
    bash "$HERE/vkd3d.sh" "$WORK" || exit 1 ;;
esac
case " ${CHECKS:-} " in
  *" keys "*)
    dnf -y -q --setopt=install_weak_deps=False install \
      muffin muffin-devel cinnamon-settings-daemon xdotool \
      xorg-x11-server-Xvfb \
      >> /out/dnf.log 2>&1 || { tail -30 /out/dnf.log; exit 1; }
    rpm -q muffin
    # shellcheck disable=SC2046
    gcc -O2 -o /usr/local/bin/muffin "$HERE/muffin.c" \
      $(pkg-config --cflags --libs libmuffin-0) \
      -Wl,-rpath,"$(pkg-config --variable=typelibdir libmuffin-0)" || exit 1
    ldd /usr/local/bin/muffin | grep "not found" && exit 1 ;;
esac
case " ${CHECKS:-} " in
  *" services "*)
    # services.py plays Xbox Live: its name leads here, with a certificate the
    # container trusts.
    dnf -y -q --setopt=install_weak_deps=False install openssl ca-certificates \
      >> /out/dnf.log 2>&1 || { tail -30 /out/dnf.log; exit 1; }
    mkdir -p "$WORK/certs"
    openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=bench \
      -addext subjectAltName=DNS:xsts.auth.xboxlive.com \
      -keyout "$WORK/certs/key.pem" -out "$WORK/certs/cert.pem" 2> /dev/null \
      && cp "$WORK/certs/cert.pem" /etc/pki/ca-trust/source/anchors/bench.pem \
      && update-ca-trust || exit 1
    echo "127.0.0.1 xsts.auth.xboxlive.com" >> /etc/hosts ;;
esac

bash "$HERE/build.sh" "$WORK" || exit 1
cd "$WORK" || exit 1
mkdir -p pfx

status=0
for check in ${CHECKS:-mapped syscalls pickers gnome edges services}; do
  for wine in wine-published wine-patched; do
    # pace compares a setting, not two Wines.
    [ "$check $wine" = "pace wine-published" ] && continue
    echo "== $check on $wine"
    case $check in
      mapped) timeout 600 python3 "$HERE/mapped.py" "$WORK/$wine" mapped.exe ;;
      syscalls) timeout 1200 python3 "$HERE/syscalls.py" "$WORK/$wine" syscalls.exe ;;
      pickers) timeout 900 python3 "$HERE/pickers.py" "$WORK/$wine" pickers.exe ;;
      keys)
        export XDG_RUNTIME_DIR=/run/user/0
        mkdir -p -m 0700 "$XDG_RUNTIME_DIR" /tmp/.X11-unix
        chmod 1777 /tmp/.X11-unix
        timeout 600 dbus-run-session -- python3 "$HERE/keys.py" \
          "$WORK/$wine" keys.exe ;;
      edges)
        timeout 900 xvfb-run -a -s "-screen 0 1280x800x24 +extension GLX" \
          python3 "$HERE/edges.py" "$WORK/$wine" edges.exe ;;
      services)
        timeout 900 python3 "$HERE/services.py" "$WORK/$wine" services.exe \
          "$WORK/certs" ;;
      gnome)
        export XDG_RUNTIME_DIR=/run/user/0
        mkdir -p -m 0700 "$XDG_RUNTIME_DIR" /run/dbus /tmp/.X11-unix
        chmod 1777 /tmp/.X11-unix
        # No logind runs here; without this folder GNOME Shell does not ask.
        rm -rf /run/systemd/seats
        # Nothing here needs a portal, and its start waits for 25 seconds.
        rm -f /usr/share/dbus-1/services/org.freedesktop.portal.*
        [ -S /run/dbus/system_bus_socket ] || dbus-daemon --system --fork
        timeout 1200 dbus-run-session -- python3 "$HERE/gnome.py" \
          "$WORK/$wine" gamewin.exe "/out/$wine" 2> "/out/$wine.log" ;;
      pace)
        export XDG_RUNTIME_DIR=/run/user/0
        mkdir -p -m 0700 "$XDG_RUNTIME_DIR" /tmp/.X11-unix
        chmod 1777 /tmp/.X11-unix
        gcc -O2 -Wall "$HERE/shown.c" -o pace/shown -lX11 \
          && timeout 1200 python3 "$HERE/pace.py" "$WORK/$wine" pace/pace.exe \
            "/out/pace" \
          && timeout 600 python3 "$HERE/lag.py" "$WORK/$wine" pace/pace.exe \
            "/out/pace" ;;
      *) echo "no such check: $check"; false ;;
    esac
    result=$?
    echo "== $check on $wine: $result"
    [ "$wine" = wine-published ] || [ $result = 0 ] || status=1
  done
done
exit $status
