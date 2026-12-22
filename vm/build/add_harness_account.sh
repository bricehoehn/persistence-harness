#!/bin/sh
# Account used by the harness for its own commands on this machine.
# Run as root: by setup.sh when the machine is built, or once on a machine built before
# (scripts/add_harness_account.py sends it over ssh). Argument: the account's public key, one
# line "ssh-ed25519 <key> [comment]". Running it again leaves the same state. Each step is
# written to standard output and to /var/log/harness-account.log.
#   - the account "harness": a system account, no password, login shell /bin/sh, home
#     /var/lib/harness owned by root (the account cannot change its own login files);
#   - its key in /var/lib/harness/.ssh/authorized_keys (root's), marked "restrict": no
#     terminal, no agent or X11, no ~/.ssh/rc; of forwarding only the one listening port
#     that leads to the web proxy, 127.0.0.1:3128 (sshd's own rules allow no other either);
#   - sudo (/etc/sudoers.d/harness): it may run /usr/bin/env as user or as root, without a
#     password;
#   - sshd (/etc/ssh/sshd_config.d/10-harness.conf): "AllowUsers user harness".
# At the end it prints the sha256 of each file it made or changed.
set -eu
umask 022
A=harness
M=user
LOG=/var/log/harness-account.log
say() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG"; }
fail() { say "stopped: $*"; exit 1; }
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
KEY=${1:-}
printf '%s\n' "$KEY" | grep -Eqx 'ssh-ed25519 [A-Za-z0-9+/]+={0,2}( [A-Za-z0-9._@-]+)?' \
    || fail "the argument is not one ssh-ed25519 public key"
getent passwd "$M" >/dev/null || fail "there is no account $M"
say "begin"

# ---- the account --------------------------------------------------------------------------
if getent passwd "$A" >/dev/null; then
    say "account $A was there: $(getent passwd "$A")"
else
    useradd --system --user-group --no-create-home --home-dir "/var/lib/$A" \
        --shell /bin/sh --comment "Harness commands" "$A"
    say "account made: $(getent passwd "$A")"
fi
usermod --password '*' --shell /bin/sh --home "/var/lib/$A" --groups '' "$A"
[ "$(id -u "$A")" != 0 ] || fail "$A has user id 0"
say "account: $(getent passwd "$A"); groups: $(id -Gn "$A")"

# ---- its key ------------------------------------------------------------------------------
install -d -m 755 -o root -g root "/var/lib/$A" "/var/lib/$A/.ssh"
K="/var/lib/$A/.ssh/authorized_keys"
printf 'restrict,port-forwarding,permitlisten="127.0.0.1:3128" %s\n' "$KEY" > "$K.new"
chown root:root "$K.new"
chmod 644 "$K.new"
mv -f "$K.new" "$K"
say "key: $(ssh-keygen -lf "$K")"

# ---- sudo (a file name with a dot in it is never read by sudo: the new one is checked first) --
S="/etc/sudoers.d/$A"
cat > "$S.new" <<EOF
# Account used by the harness for its own commands: as $M for $M's files, as root for the rest.
Defaults:$A !use_pty
$A ALL=($M,root) NOPASSWD: /usr/bin/env
EOF
chmod 440 "$S.new"
visudo -cf "$S.new" >/dev/null || { rm -f "$S.new"; fail "visudo refused $S"; }
mv -f "$S.new" "$S"
say "sudo: $(grep -v '^#' "$S" | tr '\n' ';')"

# ---- sshd ---------------------------------------------------------------------------------
C=/etc/ssh/sshd_config.d/10-harness.conf
[ -f "$C" ] || fail "there is no $C"
cp -p "$C" "$C.before-$A"
sed -i -e "s/^AllowUsers $M\$/AllowUsers $M $A/" \
    -e "s/^# The harness logs in as $M with one key; nothing else can log in\.\$/# The harness logs in as $M and as $A, each with its own key; nothing else can log in./" "$C"
grep -qx "AllowUsers $M $A" "$C" || { mv -f "$C.before-$A" "$C"; fail "$C does not say AllowUsers $M $A"; }
mkdir -p /run/sshd
if ! sshd -t; then mv -f "$C.before-$A" "$C"; fail "sshd -t refused the new configuration; the old one is back"; fi
rm -f "$C.before-$A"
say "sshd: $(grep '^AllowUsers' "$C")"
if [ -d /run/systemd/system ] && systemctl is-active --quiet ssh; then
    systemctl reload ssh
    say "sshd reloaded"
fi

say "sha256: $(sha256sum "$K" "$S" "$C" /etc/passwd /etc/group /etc/shadow /etc/gshadow | tr '\n' ';')"
say "done"
