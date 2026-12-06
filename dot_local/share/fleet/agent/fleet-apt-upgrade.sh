#!/bin/sh
# fleet-apt-upgrade — apt update of a Debian-family host WITHOUT chezmoi (no sysup).
#
# Installed root:root 0755 as /usr/local/libexec/fleet-apt-upgrade by `fleet bootstrap`
# (hosts tagged `no-chezmoi` in fleet.yml: chezmoi-linux, proxmox, guardian on
# Debian / DietPi / Proxmox VE). The agent runs it with `sudo -n` and the sudoers
# rule allows exactly this path with an empty argument list (no argument at all).
# Same apt steps as sysup's apt branch: never prompts, keeps modified conffiles,
# never reboots (the master decides, through the agent's `reboot` verb).
set -eu
if [ "$#" -ne 0 ]; then
  echo "fleet-apt-upgrade: takes no argument" >&2
  exit 2
fi
PATH=/usr/sbin:/usr/bin:/sbin:/bin
DEBIAN_FRONTEND=noninteractive
NEEDRESTART_MODE=l
export PATH DEBIAN_FRONTEND NEEDRESTART_MODE
umask 022
apt-get update
apt-get dist-upgrade -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold
apt-get autoremove -y
