#!/bin/sh
# Installs the per-port "USB 2 only" helper used by the GUI's USB-C port map (root-owned, run via pkexec
# without a password prompt for the active desktop session only).
set -e
here=$(dirname "$(readlink -f "$0")")
sudo install -o root -g root -m 755 "$here/opendisplay-usb2-only" /usr/local/bin/opendisplay-usb2-only
sudo install -o root -g root -m 644 "$here/org.omarchy.opendisplay.usb2only.policy" \
    /usr/share/polkit-1/actions/org.omarchy.opendisplay.usb2only.policy
echo "Installed. Remove with: sudo rm /usr/local/bin/opendisplay-usb2-only /usr/share/polkit-1/actions/org.omarchy.opendisplay.usb2only.policy /etc/udev/rules.d/91-opendisplay-usb2-only.rules"
