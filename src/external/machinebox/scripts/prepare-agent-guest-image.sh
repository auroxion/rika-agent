#!/usr/bin/env bash
# Prepare an agent-ready Debian 13 guest image for Aira Desktop / MachineBox.
#
# Downloads the official Debian 13 cloud image (or uses --base), provisions it
# completely unattended, and writes a ready-to-use qcow2:
#   - "agent" user (passwordless sudo, your SSH key authorized)
#   - current mbox-guest-execd installed and enabled at boot
#   - corrected service sandbox (writes to /home and shared /tmp allowed)
#
# Usage:
#   src/external/machinebox/scripts/prepare-agent-guest-image.sh --ssh-key ~/.ssh/id_ed25519.pub
#
# Useful flags:
#   --out NAME          output image path   (default: aira-agent-debian13.qcow2)
#   --base PATH         skip the download and provision this local image instead
#   --url URL           override the cloud image URL
#   --checksum SHA256   verify the downloaded image against this digest
#   --mem MB / --cpus N guest memory and vCPUs for provisioning
#
# Download uses aria2 when available, then wget, then curl — all with
# automatic retry and resume.
set -Eeuo pipefail
IFS=$'\n\t'

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEFAULT_URL="https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2"

BASE="" ; URL="$DEFAULT_URL" ; OUT="$ROOT/aira-agent-debian13.qcow2"
PUBKEY="" ; CHECKSUM="" ; MEM=2048 ; CPUS=2
WORK="$(mktemp -d "${TMPDIR:-/tmp}/aira-guest-prepare.XXXXXX")"
cleanup(){ rm -rf "$WORK"; }
trap cleanup EXIT

fail(){ printf 'ERROR: %s\n' "$*" >&2; exit 1; }
info(){ printf '==> %s\n' "$*"; }
need(){ command -v "$1" >/dev/null 2>&1 || fail "missing prerequisite: $1"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --base)     BASE="$2";      shift 2 ;;
    --url)      URL="$2";       shift 2 ;;
    --out)      OUT="$2";       shift 2 ;;
    --ssh-key)  PUBKEY="$2";    shift 2 ;;
    --checksum) CHECKSUM="$2";  shift 2 ;;
    --mem)      MEM="$2";       shift 2 ;;
    --cpus)     CPUS="$2";      shift 2 ;;
    *) fail "unknown argument: $1 (see header of this script)" ;;
  esac
done

need qemu-img; need qemu-system-x86_64; need genisoimage; need python3
command -v aria2c >/dev/null 2>&1 || command -v wget >/dev/null 2>&1 || command -v curl >/dev/null 2>&1 \
  || fail "need one of: aria2c, wget, curl"

# ---- SSH key: reuse or generate ------------------------------------------------
if [[ -z "$PUBKEY" ]]; then
  for candidate in "$HOME"/.ssh/id_ed25519.pub "$HOME"/.ssh/id_rsa.pub; do
    [[ -f "$candidate" ]] && { PUBKEY="$candidate"; break; }
  done
fi
if [[ -z "$PUBKEY" ]]; then
  PUBKEY="$HOME/.ssh/id_ed25519.pub"
  info "no SSH key found; generating $PUBKEY"
  ssh-keygen -t ed25519 -N "" -f "${PUBKEY%.pub}" -C "aira-agent" -q
fi
[[ -f "$PUBKEY" ]] || fail "ssh public key not found: $PUBKEY"

# ---- acquire the base image ----------------------------------------------------
if [[ -n "$BASE" ]]; then
  [[ -f "$BASE" ]] || fail "base image not found: $BASE"
  info "using provided base image: $BASE"
else
  FILE="$WORK/$(basename "$URL")"
  info "downloading $URL"
  if command -v aria2c >/dev/null 2>&1; then
    aria2c -c -x 4 -s 4 --retry-wait=5 --max-tries=8 \
      -d "$WORK" -o "$(basename "$URL")" "$URL" || fail "aria2 download failed"
  elif command -v wget >/dev/null 2>&1; then
    wget -c --tries=8 --timeout=30 -O "$FILE" "$URL" || fail "wget download failed"
  else
    curl -L -C - --retry 8 --retry-delay 5 --connect-timeout 30 -o "$FILE" "$URL" \
      || fail "curl download failed"
  fi
  if [[ -n "$CHECKSUM" ]]; then
    echo "$CHECKSUM  $FILE" | sha256sum -c - || fail "checksum mismatch"
    info "checksum verified"
  fi
  BASE="$FILE"
fi

# ---- RPC shared secret (guest command-service authentication, audit C1) -------
# The token is generated once next to the output image and provisioned into the
# guest. The host reads the same file at VM start, so host and guest agree
# without any per-boot coordination. Keep the .token file with the image.
TOKEN_FILE="${OUT}.token"
if [[ -f "$TOKEN_FILE" ]]; then
  info "reusing existing RPC auth token: $TOKEN_FILE"
else
  umask 077
  python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
  info "generated RPC auth token: $TOKEN_FILE"
fi

# ---- provisioning payload ------------------------------------------------------
EXECD_SOURCE="${EXECD_SOURCE:-$ROOT/src/external/machinebox/guest/src/mbox_guest_utils/execd.py}"
UNIT_SOURCE="${UNIT_SOURCE:-$ROOT/src/external/machinebox/guest/systemd/mbox-guest-execd@.service}"
[[ -f "$EXECD_SOURCE" ]] || EXECD_SOURCE="$ROOT/src/external/machinebox/guest/src/mbox_guest_utils/execd.py"
[[ -f "$UNIT_SOURCE" ]] || UNIT_SOURCE="$ROOT/src/external/machinebox/guest/systemd/mbox-guest-execd@.service"
[[ -f "$EXECD_SOURCE" ]] || fail "execd.py source not found (set EXECD_SOURCE)"
[[ -f "$UNIT_SOURCE" ]] || fail "systemd unit source not found (set UNIT_SOURCE)"

{
  printf '%s\n' '#!/usr/bin/env python3'
  cat "$EXECD_SOURCE"
} > "$WORK/execd-with-shebang.py"

b64(){ python3 -c "import base64,sys; sys.stdout.write(base64.b64encode(open('$1','rb').read()).decode())"; }

mkdir -p "$WORK/seed"
PUBKEY_CONTENT="$(cat "$PUBKEY")"
cat > "$WORK/seed/user-data" <<EOF
#cloud-config
users:
  - name: agent
    groups: [sudo]
    shell: /bin/bash
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    lock_passwd: true
    ssh_authorized_keys:
      - $PUBKEY_CONTENT
write_files:
  - path: /etc/mbox-guest-utils/auth-token
    permissions: '0600'
    encoding: b64
    content: $(b64 "$TOKEN_FILE")
  - path: /provision/execd-with-shebang.py
    permissions: '0755'
    encoding: b64
    content: $(b64 "$WORK/execd-with-shebang.py")
  - path: /provision/mbox-guest-execd@.service
    permissions: '0644'
    encoding: b64
    content: $(b64 "$UNIT_SOURCE")
runcmd:
  - install -m 0755 /provision/execd-with-shebang.py /usr/local/bin/mbox-guest-execd
  - install -m 0644 /provision/mbox-guest-execd@.service /etc/systemd/system/mbox-guest-execd@.service
  - systemctl daemon-reload
  - systemctl enable --now mbox-guest-execd@agent.service
  - cloud-init status --wait || true
  - poweroff
EOF
cat > "$WORK/seed/meta-data" <<EOF
instance-id: aira-agent-guest-$(date +%s)
local-hostname: aira-agent
EOF
genisoimage -quiet -V cidata -o "$WORK/provision-seed.iso" -r -J \
  "$WORK/seed/user-data" "$WORK/seed/meta-data"

# ---- provision boot ------------------------------------------------------------
OVERLAY="$WORK/provision-overlay.qcow2"
qemu-img create -f qcow2 -F qcow2 -b "$BASE" "$OVERLAY" >/dev/null
info "provisioning boot (unattended; typically 2-6 minutes on first boot)…"
qemu-system-x86_64 \
  -name aira-guest-provision \
  -machine accel=kvm:tcg \
  -cpu host -m "$MEM" -smp "$CPUS" \
  -drive "file=$OVERLAY,if=virtio,format=qcow2" \
  -drive "file=$WORK/provision-seed.iso,media=cdrom,readonly=on,format=raw" \
  -netdev "user,id=n0" -device virtio-net-pci,netdev=n0 \
  -device virtio-serial \
  -chardev "socket,id=mboxutils0,path=$WORK/guest-utils.sock,server=on,wait=off" \
  -device "virtserialport,chardev=mboxutils0,name=org.machinebox.guest-utils.exec.0" \
  -display none -no-reboot \
  || fail "provision boot failed"

[[ -s "$OVERLAY" ]] || fail "provisioning produced no data"

# ---- flatten into the output image ---------------------------------------------
qemu-img convert -O qcow2 "$OVERLAY" "$OUT"
qemu-img check "$OUT" >/dev/null
info "agent-ready image written: $OUT"
info "  login user : agent (SSH key auth, passwordless sudo inside the guest)"
info "  daemon     : mbox-guest-execd@agent (token-authenticated RPC)"
info "  auth token : $TOKEN_FILE (required by the host at VM start; keep it safe)"
info "Use it in Aira: Settings ▸ Agent Computer ▸ select this image as base."
