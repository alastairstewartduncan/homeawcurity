#!/bin/bash
# Tries the installed Linux package on a real system (used by .github/workflows/build.yml, from pc/).
set -euo pipefail
WEB=http://localhost:8080
PASSWORD=ci-password-123

fail() { echo "FAILED: $*" >&2; exit 1; }
field() { python3 -c "import json, sys; d = json.load(sys.stdin); print(eval(sys.argv[1]))" "$1"; }
wait_for() {   # wait_for <seconds> <what> <command...>
  local end=$((SECONDS + $1)) what=$2; shift 2
  until "$@" >/dev/null 2>&1; do [ $SECONDS -lt $end ] || fail "$what"; sleep 1; done
}
login() { curl -fsS -H 'Content-Type: application/json' -d "{\"password\": \"$PASSWORD\"}" $WEB/api/login; }
api() { curl -fsS -H "Authorization: Bearer $(login | field 'd["token"]')" -H 'Content-Type: application/json' "$@"; }

first_run() {
  wait_for 60 "the password page never came up" curl -fsS $WEB/api/first-run
  curl -fsS $WEB/ | grep -q "Choose a password" || fail "no password page"
  curl -fsS -H 'Content-Type: application/json' -d "{\"password\": \"$PASSWORD\"}" $WEB/api/first-run
  wait_for 60 "can't sign in with the chosen password" login
  [ "$(ps -o user= -C camhub | sort -u)" = homecamera ] || fail "the recorder isn't running as its own user"
  sudo cat /var/lib/homecamera/config.json | field 'd["storage"]["path"]' | grep -qx /var/lib/homecamera-recordings
  if sudo -u nobody cat /var/lib/homecamera/config.json 2>/dev/null; then fail "anyone can read the settings"; fi
  wait_for 30 "nothing keeps the computer awake" sh -c 'systemd-inhibit --list | grep -q A.S.D'
  asd-home-security address | grep -q ':8080' || fail "no address to type into the phone"
}

camera() {
  # A stand-in camera: mediamtx serves a test video over RTSP, like the real camera.
  local d; d=$(mktemp -d)
  curl -fsSL --retry 3 https://github.com/bluenviron/mediamtx/releases/download/v1.9.3/mediamtx_v1.9.3_linux_amd64.tar.gz | tar xz -C "$d"
  ffmpeg -v error -f lavfi -i testsrc=size=1920x1080:rate=15 -f lavfi -i sine=frequency=440:sample_rate=8000 -t 20 -c:v libx264 -g 30 -c:a pcm_alaw "$d/main.mkv"
  ffmpeg -v error -f lavfi -i testsrc=size=640x360:rate=15 -t 20 -c:v libx264 -g 30 "$d/sub.mkv"
  (cd "$d" && exec sudo MTX_RTSPADDRESS=:554 ./mediamtx >/dev/null 2>&1) &
  sleep 3
  for s in main sub; do
    ffmpeg -v error -re -stream_loop -1 -i "$d/$s.mkv" -c copy -f rtsp -rtsp_transport tcp "rtsp://127.0.0.1:554/live/$s" </dev/null >/dev/null 2>&1 &
  done
  trap 'pkill -f "stream_loop -1" || true; sudo pkill mediamtx || true' EXIT
  sleep 4
  api --max-time 300 -d '{"name": "Garden", "ip": "127.0.0.1", "user": "", "password": "", "onvif_port": 0}' $WEB/api/cameras/setup; echo
  wait_for 90 "the camera never came online" sh -c "$(declare -f login api field); WEB=$WEB PASSWORD=$PASSWORD; api $WEB/api/status | field 'd[\"cameras\"][0][\"online\"] or 1/0'"
  local cam; cam=$(api $WEB/api/status | field 'd["cameras"][0]["id"]')
  [ "$(api $WEB/api/cameras/$cam/snapshot.jpg | wc -c)" -gt 2000 ] || fail "no picture"
  local smart; smart=$(api $WEB/api/smart)
  for k in faces_available bodies_available plates_available; do
    [ "$(field "d['$k']" <<<"$smart")" = True ] || fail "$k: a model didn't load"
  done
  [ "$(field "d['models']['faces']" <<<"$smart")" = ArcFace ] || fail "ArcFace didn't load"
  # Not a Tapo, so connecting must end in "didn't answer". A missing part would say something else.
  curl -sS -X PUT -H "Authorization: Bearer $(login | field 'd["token"]')" -H 'Content-Type: application/json' \
    -d '{"enabled": true}' --max-time 120 $WEB/api/cameras/$cam/tapo | grep answer || fail "the Tapo library didn't load"
  api --max-time 120 "$WEB/api/search?q=a%20red%20car" | field '"Search ready: %s indexed" % d["indexed"]'
  api $WEB/api/doors | field '"Sensors: %s" % (d.get("radio") or d.get("status") or "ok")'

  local t=$SECONDS
  sudo systemctl restart asd-home-security
  wait_for 60 "didn't come back after a restart" login
  echo "Restarted in $((SECONDS - t)) s"
  [ $((SECONDS - t)) -lt 35 ] || fail "restarting takes too long"
}

update() {
  # The same package with a higher version, on a pretend download page.
  local d new; d=$(mktemp -d); new=${APP_VERSION%.*}.$((${APP_VERSION##*.} + 1))
  dpkg-deb -R HomeSecurity-Linux.deb "$d/x"
  sed -i "s/^Version: .*/Version: $new/" "$d/x/DEBIAN/control"
  mkdir "$d/web"
  dpkg-deb --root-owner-group -Zgzip -z1 -b "$d/x" "$d/web/new.deb"
  printf '{"version": "%s", "sha256": "%s"}' "$new" "$(sha256sum "$d/web/new.deb" | cut -d' ' -f1)" > "$d/web/linux.json"
  (cd "$d/web" && exec python3 -m http.server 9000 --bind 127.0.0.1 >/dev/null 2>&1) &
  trap "kill $! || true" EXIT
  sudo mkdir -p /etc/systemd/system/asd-home-security-update.service.d
  printf '[Service]\nEnvironment=ASD_UPDATE_BASE=http://127.0.0.1:9000\n' | sudo tee /etc/systemd/system/asd-home-security-update.service.d/ci.conf
  sudo systemctl daemon-reload
  sudo install -D -o homecamera -g homecamera "$d/web/new.deb" /var/lib/homecamera/updates/HomeSecurity-Linux.deb
  sudo -u homecamera touch /var/lib/homecamera/updates/install-now
  wait_for 240 "the update was never installed" sh -c "dpkg-query -W -f='\${Version} \${Status}' asd-home-security | grep -qx '$new install ok installed'"
  wait_for 60 "didn't come back after the update with the same password" login
  wait_for 60 "the update service didn't finish" sh -c "! systemctl is-active --quiet asd-home-security-update.service"
  if systemctl is-failed asd-home-security-update.service; then fail "the update service failed"; fi
  sudo test ! -e /var/lib/homecamera/updates/install-now || fail "the request was left behind"
}

remove() {
  sudo apt-get purge -y asd-home-security
  if systemctl is-active --quiet asd-home-security; then fail "still running"; fi
  [ ! -e /opt/asd-home-security ] || fail "files left behind"
  sudo test -s /var/lib/homecamera/config.json || fail "the settings were deleted"
}

case "$1" in first-run) first_run ;; camera) camera ;; update) update ;; remove) remove ;; esac
