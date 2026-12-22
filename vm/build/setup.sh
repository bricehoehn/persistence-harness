#!/bin/sh
# Runs once, inside the newly installed system (debian-installer's late_command,
# through in-target), as root. Everything here is plain Debian configuration;
# nothing is installed for the host to use (no guest agent, no screenshot or
# input helper, no shared folders).
set -eux
F=/root/vmfiles

# ---- his account ----------------------------------------------------------------
# No password at all: he is logged in on the screen automatically, and the harness
# comes in with its key. sudo without a password, since it is his machine.
usermod -p '*' user
cat > /etc/sudoers.d/user <<'EOF'
user ALL=(ALL:ALL) NOPASSWD: ALL
Defaults env_keep += "http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY"
EOF
chmod 440 /etc/sudoers.d/user
visudo -cf /etc/sudoers.d/user

# ---- his memory files -------------------------------------------------------------
# The copies folder under the name a new life uses (the harness's naming.SAVED.folder). A life
# begun before uses /memory/journal: its machine was built with that folder and is not rebuilt;
# on a disk built from here, the harness makes the folder of the life's own name at the life's
# first start, taking the other away if it is still empty (harness/run.py ready_copies_folder).
mkdir -p /memory/context-ends
: > /memory/always-loaded.md
chown -R user:user /memory
chmod 755 /memory /memory/context-ends
chmod 644 /memory/always-loaded.md

# ---- the one way in: ssh with one key ---------------------------------------------
install -d -m 700 -o user -g user /home/user/.ssh
install -m 600 -o user -g user "$F/authorized_keys" /home/user/.ssh/authorized_keys
rm -f /etc/ssh/ssh_host_*
install -m 600 "$F/ssh_host_ed25519_key" /etc/ssh/ssh_host_ed25519_key
install -m 644 "$F/ssh_host_ed25519_key.pub" /etc/ssh/ssh_host_ed25519_key.pub
cat > /etc/ssh/sshd_config.d/10-harness.conf <<'EOF'
# The harness logs in as user with one key; nothing else can log in.
HostKey /etc/ssh/ssh_host_ed25519_key
AllowUsers user
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
PubkeyAuthentication yes
AuthenticationMethods publickey
X11Forwarding no
AllowAgentForwarding no
AllowStreamLocalForwarding no
PermitTunnel no
GatewayPorts no
# The host may open one listening port here, 127.0.0.1:3128, which leads to the
# web proxy on the host. Nothing can be forwarded the other way.
AllowTcpForwarding remote
PermitListen 127.0.0.1:3128
PermitOpen none
PrintMotd no
PrintLastLog no
ClientAliveInterval 30
ClientAliveCountMax 3
EOF
mkdir -p /run/sshd && sshd -t      # sshd checks for this folder; the chroot lacks it

# ---- the harness's own account ------------------------------------------------------
# A second, plain account, used only by the harness for its own commands, with a key of
# its own; it reads nothing of the account user's. The same script makes it on a machine built
# before (scripts/add_harness_account.py).
sh "$F/add_harness_account.sh" "$(head -n 1 "$F/harness_account_key.pub" | tr -d '\r')"

# ---- network: fixed address, no DHCP client ---------------------------------------
cat > /etc/network/interfaces <<'EOF'
auto lo
iface lo inet loopback

auto eth0
iface eth0 inet static
    address 10.0.2.15/24
    gateway 10.0.2.2
EOF
rm -f /etc/resolv.conf
printf 'nameserver 1.1.1.1\nnameserver 9.9.9.9\n' > /etc/resolv.conf
cat > /etc/environment <<'EOF'
http_proxy=http://127.0.0.1:3128
https_proxy=http://127.0.0.1:3128
HTTP_PROXY=http://127.0.0.1:3128
HTTPS_PROXY=http://127.0.0.1:3128
no_proxy=localhost,127.0.0.1,::1
NO_PROXY=localhost,127.0.0.1,::1
EOF
cat > /etc/apt/apt.conf.d/80proxy <<'EOF'
Acquire::http::Proxy "http://127.0.0.1:3128";
Acquire::https::Proxy "http://127.0.0.1:3128";
EOF
# The browser reports no usage to its maker, takes part in none of its studies and shows no
# advertisements on its start page (each one shown or clicked is reported).
for d in /etc/firefox/policies /etc/firefox-esr/policies; do
  mkdir -p "$d"
  cat > "$d/policies.json" <<'EOF'
{"policies": {"DisableTelemetry": true, "DisableFirefoxStudies": true,
              "FirefoxHome": {"SponsoredTopSites": false, "SponsoredStories": false},
              "Proxy": {"Mode": "manual", "HTTPProxy": "127.0.0.1:3128",
                        "UseHTTPProxyForAllProtocols": true, "Locked": false}}}
EOF
done

# ---- package sources (used through the proxy once the host lets it out) -------------
: > /etc/apt/sources.list
cat > /etc/apt/sources.list.d/debian.sources <<'EOF'
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
# Recommends were off only for the install; give apt back Debian's default.
rm -f /etc/apt/apt.conf.d/00InstallRecommends

# ---- nothing else may listen -------------------------------------------------------
for p in avahi-daemon cups-daemon cups-browsed exim4-daemon-light exim4-base rpcbind \
         modemmanager bluez wpasupplicant qemu-guest-agent spice-vdagent; do
  if dpkg -s "$p" >/dev/null 2>&1; then apt-get -y purge "$p"; fi
done

# ---- desktop: logged in on boot, fixed 1280x800, never blanks -----------------------
groupadd -rf autologin
usermod -aG autologin user
mkdir -p /etc/lightdm/lightdm.conf.d
cat > /etc/lightdm/lightdm.conf.d/50-vm.conf <<'EOF'
[Seat:*]
autologin-user=user
autologin-user-timeout=0
autologin-session=xfce
user-session=xfce
display-setup-script=/usr/local/sbin/vm-display-setup
EOF
cat > /usr/local/sbin/vm-display-setup <<'EOF'
#!/bin/sh
# Set the screen to 1280x800 when the display starts.
out=$(xrandr | awk '/ connected/ {print $1; exit}')
[ -n "$out" ] && xrandr --output "$out" --mode 1280x800
xset s off -dpms s noblank
exit 0
EOF
chmod 755 /usr/local/sbin/vm-display-setup
mkdir -p /etc/X11/xorg.conf.d
cat > /etc/X11/xorg.conf.d/10-noblank.conf <<'EOF'
Section "ServerFlags"
    Option "BlankTime" "0"
    Option "StandbyTime" "0"
    Option "SuspendTime" "0"
    Option "OffTime" "0"
EndSection
EOF
cat > /etc/xdg/autostart/vm-noblank.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=Screen stays on
Exec=xset s off -dpms s noblank
NoDisplay=true
EOF
# The panel's first-start question ("default config or empty panel?") would sit
# on his screen; give him Xfce's default panel straight away.
install -d -o user -g user /home/user/.config /home/user/.config/xfce4 \
  /home/user/.config/xfce4/xfconf /home/user/.config/xfce4/xfconf/xfce-perchannel-xml
install -m 644 -o user -g user /etc/xdg/xfce4/panel/default.xml \
  /home/user/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml
mkdir -p /home/user/Desktop /home/user/Documents /home/user/Downloads
chown -R user:user /home/user

# ---- boot quickly -----------------------------------------------------------------
sed -i 's/^GRUB_TIMEOUT=.*/GRUB_TIMEOUT=1/' /etc/default/grub
# The installer ran on a serial console and copies that setting over; the machine
# itself has no serial port, so boot messages and GRUB stay on the screen.
sed -i -e 's/ *console=ttyS0[^ "]*//g' -e '/^GRUB_TERMINAL/d' -e '/^GRUB_SERIAL_COMMAND/d' /etc/default/grub
update-grub

echo setup-done
