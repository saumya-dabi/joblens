#!/usr/bin/env bash
# JobLens EC2 bootstrap (Plan B, task B2). Idempotent: safe to re-run; prints what it changes.
# Run from the Oracle VM:  ssh joblens-prod 'sudo bash -s' < deploy/aws/bootstrap.sh
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
changed=()

# 1. Packages (Ubuntu 24.04 ships Python 3.12, matching DR-007)
pkgs=(python3.12-venv python3-pip python3-dev build-essential sqlite3 rsync jq chrony unattended-upgrades curl ca-certificates)
missing=()
for p in "${pkgs[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
if ((${#missing[@]})); then
  apt-get update -qq
  apt-get install -y -qq "${missing[@]}" >/dev/null
  changed+=("apt: ${missing[*]}")
fi

# 2. Service user and directory layout
if ! id joblens >/dev/null 2>&1; then
  useradd --system --create-home --home-dir /srv/joblens --shell /usr/sbin/nologin joblens
  changed+=("user joblens")
fi
for d in /srv/joblens/releases /srv/joblens/venvs /srv/joblens/shared/data /srv/joblens/shared/models \
         /srv/joblens/shared/logs /srv/joblens/shared/.cache /srv/joblens/shared/backups; do
  if [ ! -d "$d" ]; then mkdir -p "$d"; changed+=("mkdir $d"); fi
done
chown -R joblens:joblens /srv/joblens
chmod 750 /srv/joblens /srv/joblens/shared
# the deploy user (ubuntu) writes releases over ssh/rsync: give it the joblens group
if ! id -nG ubuntu | grep -qw joblens; then usermod -aG joblens ubuntu; changed+=("ubuntu in group joblens"); fi
chmod -R g+rwX /srv/joblens
find /srv/joblens -type d -exec chmod g+s {} +

# 3. Swap (4 GiB) and memory tuning
if ! swapon --show=NAME --noheadings | grep -q '^/swapfile$'; then
  if [ ! -f /swapfile ]; then fallocate -l 4G /swapfile; chmod 600 /swapfile; mkswap /swapfile >/dev/null; fi
  swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  changed+=("swap 4G")
fi
cat > /etc/sysctl.d/90-joblens.conf.new <<'EOF'
vm.swappiness = 10
vm.vfs_cache_pressure = 50
EOF
if ! cmp -s /etc/sysctl.d/90-joblens.conf.new /etc/sysctl.d/90-joblens.conf 2>/dev/null; then
  mv /etc/sysctl.d/90-joblens.conf.new /etc/sysctl.d/90-joblens.conf; sysctl -q --system; changed+=("sysctl")
else rm -f /etc/sysctl.d/90-joblens.conf.new; fi

# 4. journald size cap
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/90-joblens.conf.new <<'EOF'
[Journal]
SystemMaxUse=500M
EOF
if ! cmp -s /etc/systemd/journald.conf.d/90-joblens.conf.new /etc/systemd/journald.conf.d/90-joblens.conf 2>/dev/null; then
  mv /etc/systemd/journald.conf.d/90-joblens.conf.new /etc/systemd/journald.conf.d/90-joblens.conf
  systemctl restart systemd-journald; changed+=("journald 500M")
else rm -f /etc/systemd/journald.conf.d/90-joblens.conf.new; fi

# 5. Unattended security upgrades, no automatic reboot
cat > /etc/apt/apt.conf.d/52joblens-unattended.new <<'EOF'
Unattended-Upgrade::Automatic-Reboot "false";
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
if ! cmp -s /etc/apt/apt.conf.d/52joblens-unattended.new /etc/apt/apt.conf.d/52joblens-unattended 2>/dev/null; then
  mv /etc/apt/apt.conf.d/52joblens-unattended.new /etc/apt/apt.conf.d/52joblens-unattended; changed+=("unattended-upgrades")
else rm -f /etc/apt/apt.conf.d/52joblens-unattended.new; fi

# 6. Time: UTC + chrony (Amazon Time Sync is chrony's default source on Ubuntu EC2 images)
if [ "$(timedatectl show -p Timezone --value)" != "UTC" ]; then timedatectl set-timezone UTC; changed+=("tz UTC"); fi
systemctl is-active --quiet chrony || { systemctl enable --now chrony; changed+=("chrony"); }

# 7. Let the deploy user restart only the JobLens units without a password, and the app user (joblens-uptime.service,
#    User=joblens) restart exactly the API after 3 failed local health checks: nothing else for joblens.
cat > /etc/sudoers.d/90-joblens.new <<'EOF'
ubuntu ALL=(root) NOPASSWD: /usr/bin/systemctl restart joblens-*, /usr/bin/systemctl start joblens-*, /usr/bin/systemctl stop joblens-*, /usr/bin/systemctl daemon-reload, /usr/bin/systemctl enable joblens-*, /usr/bin/systemctl disable joblens-*
joblens ALL=(root) NOPASSWD: /usr/bin/systemctl restart joblens-api, /usr/bin/systemctl restart joblens-api.service
EOF
chmod 440 /etc/sudoers.d/90-joblens.new
if visudo -cqf /etc/sudoers.d/90-joblens.new; then
  if ! cmp -s /etc/sudoers.d/90-joblens.new /etc/sudoers.d/90-joblens 2>/dev/null; then
    mv /etc/sudoers.d/90-joblens.new /etc/sudoers.d/90-joblens; changed+=("sudoers"); else rm -f /etc/sudoers.d/90-joblens.new; fi
else rm -f /etc/sudoers.d/90-joblens.new; echo "sudoers file invalid" >&2; exit 1; fi

if ((${#changed[@]})); then printf 'changed: %s\n' "${changed[@]}"; else echo "no changes"; fi
