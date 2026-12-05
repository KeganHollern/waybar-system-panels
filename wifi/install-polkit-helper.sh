#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

install -Dm755 -o root -g root \
  "$SCRIPT_DIR/waybar-iwd-qr-payload" \
  /usr/local/libexec/waybar-iwd-qr-payload

install -Dm644 -o root -g root \
  "$SCRIPT_DIR/org.waybar.WifiPanel.policy" \
  /usr/share/polkit-1/actions/org.waybar.WifiPanel.policy
