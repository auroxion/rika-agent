#!/usr/bin/env bash
# Prepare a verified, disposable Debian cloud guest for MachineBox protocol-v3 use.
set -Eeuo pipefail
IFS=$'\n\t'

IMAGE_URL='https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2'
SUMS_URL='https://cloud.debian.org/images/cloud/trixie/latest/SHA512SUMS'
IMAGE_NAME='debian-13-genericcloud-amd64.qcow2'

usage() {
  cat <<'EOF'
Usage: prepare-debian-cloud-guest.sh --output-dir DIR --guest-utils-source FILE --unit-template FILE

Downloads Debian's official generic-cloud AMD64 QCOW2 only when no verified base
exists, checks its SHA-512 digest against Debian's manifest, creates a disposable
overlay and NoCloud seed, installs mbox-guest-execd protocol v3, and writes a
MachineBox TOML configuration suitable for a no-KVM host.

The generated base QCOW2 is immutable; launch the generated overlay/configuration
for testing. The guest service is reachable only via MachineBox's private virtio
socket and starts as root while executing guest actions as the local `agent` user.
EOF
}

OUTPUT_DIR=''
GUEST_UTILS_SOURCE=''
UNIT_TEMPLATE=''
while [[ $# -gt 0 ]]; do
  case "$1" in
    --output-dir) OUTPUT_DIR="${2:-}"; shift 2 ;;
    --guest-utils-source) GUEST_UTILS_SOURCE="${2:-}"; shift 2 ;;
    --unit-template) UNIT_TEMPLATE="${2:-}"; shift 2 ;;
    --help) usage; exit 0 ;;
    *) printf 'unknown argument: %s\n' "$1" >&2; usage >&2; exit 64 ;;
  esac
done

[[ -n "$OUTPUT_DIR" && -f "$GUEST_UTILS_SOURCE" && -f "$UNIT_TEMPLATE" ]] || { usage >&2; exit 64; }
for command in curl sha512sum qemu-img cloud-localds base64; do command -v "$command" >/dev/null || { printf 'missing required command: %s\n' "$command" >&2; exit 69; }; done

mkdir -p "$OUTPUT_DIR"
BASE="$OUTPUT_DIR/$IMAGE_NAME"
SUMS="$OUTPUT_DIR/SHA512SUMS"
OVERLAY="$OUTPUT_DIR/machinebox-debian13-overlay.qcow2"
SEED="$OUTPUT_DIR/machinebox-debian13-nocloud.iso"
CONFIG="$OUTPUT_DIR/machinebox-debian13-cloud.toml"

curl --fail --location --retry 3 --retry-delay 2 --output "$SUMS" "$SUMS_URL"
if [[ ! -f "$BASE" ]]; then
  curl --fail --location --retry 3 --retry-delay 2 --output "$BASE" "$IMAGE_URL"
fi
(
  cd "$OUTPUT_DIR"
  grep " $IMAGE_NAME$" "$(basename "$SUMS")" | sha512sum -c -
)

rm -f "$OVERLAY" "$SEED" "$OUTPUT_DIR/user-data" "$OUTPUT_DIR/meta-data" "$OUTPUT_DIR/mbox-guest-execd"
{
  printf '%s\n' '#!/usr/bin/env python3'
  cat "$GUEST_UTILS_SOURCE"
} >"$OUTPUT_DIR/mbox-guest-execd"

cat >"$OUTPUT_DIR/meta-data" <<'EOF'
instance-id: machinebox-debian-cloud-v1
local-hostname: machinebox-debian-cloud
EOF
cat >"$OUTPUT_DIR/user-data" <<EOF
#cloud-config
users:
  - default
  - name: agent
    groups: [sudo]
    shell: /bin/bash
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    lock_passwd: true
write_files:
  - path: /usr/local/bin/mbox-guest-execd
    permissions: '0755'
    encoding: b64
    content: $(base64 -w 0 "$OUTPUT_DIR/mbox-guest-execd")
  - path: /etc/systemd/system/mbox-guest-execd@.service
    permissions: '0644'
    encoding: b64
    content: $(base64 -w 0 "$UNIT_TEMPLATE")
runcmd:
  - [systemctl, daemon-reload]
  - [systemctl, enable, --now, mbox-guest-execd@agent.service]
EOF
qemu-img create -f qcow2 -F qcow2 -b "$BASE" "$OVERLAY" >/dev/null
cloud-localds "$SEED" "$OUTPUT_DIR/user-data" "$OUTPUT_DIR/meta-data"
cat >"$CONFIG" <<EOF
[machine]
name = "machinebox-debian-cloud"
disk_image = "$OVERLAY"
work_dir = "$OUTPUT_DIR/runtime"
disk_mode = "ghost"
memory_mb = 1024
cpus = 1
acceleration = "disabled"
network = "user"
boot_iso = "$SEED"
command_transport = "guest-utils"

[machine.guest_utils]
protocol_version = 3

[machine.guest_policy]
allowed_paths = ["/home/agent", "/tmp"]
allowed_working_directories = ["/home/agent", "/tmp"]
EOF
printf 'Prepared verified base: %s\n' "$BASE"
printf 'Prepared disposable overlay: %s\n' "$OVERLAY"
printf 'Prepared NoCloud seed: %s\n' "$SEED"
printf 'Prepared MachineBox config: %s\n' "$CONFIG"
