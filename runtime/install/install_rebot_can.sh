#!/bin/bash -p
# Optional Linux host permission. No invocation from AX4LAB or core setup.
set -euo pipefail
export LC_ALL=C
umask 022
unset operator left right action

fail() { printf '%s\n' "$1" >&2; exit 1; }
usage="Usage: $0 --user USER --left SERIAL --right SERIAL (--dry-run | --install)"
while (( $# )); do
    case "$1" in
        --user)  [[ $# -ge 2 && ! -v operator ]] || fail "$usage"; operator=$2; shift ;;
        --left)  [[ $# -ge 2 && ! -v left ]] || fail "$usage"; left=$2; shift ;;
        --right) [[ $# -ge 2 && ! -v right ]] || fail "$usage"; right=$2; shift ;;
        --dry-run|--install) [[ ! -v action ]] || fail "$usage"; action=$1 ;;
        -h|--help) printf '%s\n' "$usage"; exit 0 ;;
        *) fail "$usage" ;;
    esac
    shift
done
[[ -v action && -v operator && -v left && -v right ]] || fail "$usage"
[[ $operator =~ ^[a-zA-Z_][a-zA-Z0-9_.-]{0,31}$ && $operator != root ]] || fail "Invalid operator"
serial='^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$'
[[ $left =~ $serial && $right =~ $serial && $left != "$right" ]] || fail "Expected distinct USB serials"

socket=/run/ax4lab-rs-can.sock
socket_unit=/etc/systemd/system/ax4lab-rs-can.socket
service_unit=/etc/systemd/system/ax4lab-rs-can@.service
helper=/usr/local/libexec/ax4lab-rs-can.py
allowlist=/etc/ax4lab/rs-can.json
printf -v pair '{"left":"%s","right":"%s"}' "$left" "$right"
listener="[Unit]
Description=AX4LAB RS CAN operator socket

[Socket]
ListenStream=$socket
SocketUser=$operator
SocketMode=0600
Accept=yes
MaxConnections=1
RemoveOnStop=yes

[Install]
WantedBy=sockets.target"
handler="[Unit]
Description=AX4LAB RS CAN single activation
PartOf=ax4lab-rs-can.socket

[Service]
ExecStart=/usr/bin/python3 -I -S $helper $operator
StandardInput=socket
StandardOutput=socket
StandardError=journal
RuntimeMaxSec=10
TimeoutStopSec=1
DynamicUser=yes
AmbientCapabilities=CAP_NET_ADMIN
CapabilityBoundingSet=CAP_NET_ADMIN
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
PrivateDevices=yes
PrivateTmp=yes
RestrictAddressFamilies=AF_NETLINK AF_UNIX
RestrictNamespaces=yes
RestrictSUIDSGID=yes
LockPersonality=yes"

if [[ $action == --dry-run ]]; then
    printf 'Dry run: root-owned files (0644), enable ax4lab-rs-can.socket\n%s\n' "$helper"
    printf '\n# %s\n%s\n' "$allowlist" "$pair" "$socket_unit" "$listener" "$service_unit" "$handler"
    exit 0
fi

[[ $EUID == 0 ]] || fail "--install requires a system administrator"
uid=$(/usr/bin/id -u -- "$operator") || fail "Unknown operator"
[[ $uid != 0 ]] || fail "A non-root operator is required"
[[ -d /run/systemd/system && -x /usr/bin/systemctl && -x /usr/sbin/ip && -x /usr/bin/python3 ]] ||
    fail "Linux systemd, iproute2 and system Python 3 are required"
source_file=$(/usr/bin/dirname -- "$0")/rebot_can_service.py
[[ -f $source_file && ! -L $source_file ]] || fail "Missing or linked service source"

# Never install privileged code/configuration in a user-controlled directory.
for dir in /usr /usr/local /usr/local/libexec /etc /etc/ax4lab /etc/systemd /etc/systemd/system; do
    [[ ! -L $dir ]] || fail "Symlink directory: $dir"
    [[ -d $dir ]] || /usr/bin/install -d -o root -g root -m 0755 "$dir"
    [[ $(/usr/bin/stat -c %u "$dir") == 0 ]] || fail "Untrusted owner: $dir"
    permissions=$(/usr/bin/stat -c %a "$dir")
    (( (8#$permissions & 022) == 0 )) || fail "Writable by non-root: $dir"
done
for dest in "$socket_unit" "$service_unit" "$helper" "$allowlist"; do
    [[ ! -L $dest && ( ! -e $dest || -f $dest ) ]] || fail "Unexpected target: $dest"
done

# Stop the dedicated listener before replacing a previous operator or pair.
if [[ -f $socket_unit ]]; then /usr/bin/systemctl stop ax4lab-rs-can.socket; fi
put() { /usr/bin/install -T -o root -g root -m 0644 "$1" "$2"; }
put "$source_file" "$helper"
printf '%s\n' "$pair" | put /dev/stdin "$allowlist"
printf '%s\n' "$listener" | put /dev/stdin "$socket_unit"
printf '%s\n' "$handler" | put /dev/stdin "$service_unit"
/usr/bin/systemctl daemon-reload
/usr/bin/systemctl enable --now ax4lab-rs-can.socket
if [[ ! -S $socket || $(/usr/bin/stat -c '%u:%a' "$socket") != "$uid:600" ]]; then
    /usr/bin/systemctl disable --now ax4lab-rs-can.socket
    fail "Socket verification failed; review the removal instructions"
fi
printf 'Run ax4lab doctor --integration rebot_can as %s. No CAN links requested.\n' "$operator"
