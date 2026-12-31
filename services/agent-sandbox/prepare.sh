#!/bin/sh
set -eu
cd "$(dirname "$0")"
test -c /dev/kvm || { echo "Host needs Linux KVM" >&2; exit 1; }
home=${SANDBOX_HOME:-"$HOME/.config/agent-sandbox"}
mkdir -p -m 700 "$home/auth"
kernel=${1:-/boot/vmlinuz-$(uname -r)}
if test -r "$kernel"; then
    install -m 644 "$kernel" "$home/vmlinuz"
else
    sudo install -m 644 "$kernel" "$home/vmlinuz"
fi
if ! test -e .env; then
    printf 'KVM_GID=%s\nSANDBOX_UID=%s\nSANDBOX_GID=%s\n' "$(stat -c %g /dev/kvm)" "$(id -u)" "$(id -g)" > .env
fi
