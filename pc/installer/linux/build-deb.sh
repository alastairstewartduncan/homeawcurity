#!/bin/sh
# Makes HomeSecurity-Linux.deb from dist/camhub (pyinstaller installer/camhub.spec).
# Run from the pc folder:  installer/linux/build-deb.sh <version> [output file]
set -eu
version=$1
out=${2:-HomeSecurity-Linux.deb}
here=$(dirname "$0")
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"

install -d "$root/opt" "$root/DEBIAN"
cp -a dist/camhub "$root/opt/asd-home-security"
install -m 755 "$here/update-helper" "$root/opt/asd-home-security/update-helper"
install -D -m 755 "$here/asd-home-security" "$root/usr/bin/asd-home-security"
install -d "$root/usr/lib/systemd/system" "$root/usr/lib/udev/rules.d" "$root/usr/share/applications"
install -m 644 "$here"/*.service "$here"/*.path "$root/usr/lib/systemd/system/"
install -m 644 "$here"/*.rules "$root/usr/lib/udev/rules.d/"
install -m 644 "$here"/*.desktop "$root/usr/share/applications/"
icons="$root/usr/share/icons/hicolor/scalable/apps"
install -d "$icons"
install -m 644 camhub/static/favicon.svg "$icons/asd-home-security.svg"
install -m 644 camhub/static/fridge-icon.svg "$icons/asd-beer-fridge.svg"
install -m 644 camhub/static/climate-icon.svg "$icons/asd-room-climate.svg"
for s in preinst postinst prerm postrm; do install -m 755 "$here/$s" "$root/DEBIAN/$s"; done
chmod -R u+rwX,go+rX,go-w "$root/opt"

cat > "$root/DEBIAN/control" <<EOF
Package: asd-home-security
Version: $version
Architecture: $(dpkg --print-architecture)
Maintainer: A.S.D Home Security <noreply@github.com>
Installed-Size: $(du -sk "$root/opt" "$root/usr" | awk '{s += $1} END {print s}')
Depends: ffmpeg (>= 7:5.1), adduser, python3, systemd, udev, util-linux, xdg-utils, libc6 (>= 2.39)
Section: video
Priority: optional
Homepage: https://github.com/alastairstewartduncan/homeawcurity
Description: Home camera recorder and viewer
 Records your cameras when something happens, and shows them live on this
 computer, your phone and your TV. Runs in the background and starts with
 the computer.
EOF
# The models barely shrink, so a light squeeze is nearly as small and much quicker.
dpkg-deb --root-owner-group -Zxz -z1 -b "$root" "$out"
