#!/usr/bin/env bash
# JobLens EC2 bootstrap (Plan B, task B2). Idempotent and safe to re-run on the live host; prints what it changes.
# Run from the Oracle VM:  ssh joblens-prod 'sudo bash -s' < deploy/aws/bootstrap.sh            (every section)
#                          ssh joblens-prod 'sudo bash -s -- sudoers' < deploy/aws/bootstrap.sh (named sections only)
# Sections: packages layout swap sysctl journald unattended time sudoers.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
SECTIONS=(packages layout swap sysctl journald unattended time sudoers)
changed=()

# 1. Packages (Ubuntu 24.04 ships Python 3.12, matching DR-007)
packages() {
  local pkgs=(python3.12-venv python3-pip python3-dev build-essential sqlite3 rsync jq chrony unattended-upgrades curl
              ca-certificates)
  local missing=() p
  for p in "${pkgs[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
  if ((${#missing[@]})); then
    apt-get update -qq
    apt-get install -y -qq "${missing[@]}" >/dev/null
    changed+=("apt: ${missing[*]}")
  fi
}

# 2. Service user and directory layout. Re-run safe: owner and mode are set on exactly these directories, never
#    recursively and never on a file, so shared/.env (0600, written by the env push), releases/*, venvs/*, the DB and
#    the backup files keep their owner and mode. setgid keeps new entries in group joblens; the deploy user (ubuntu,
#    in group joblens) writes releases/, venvs/ and the `current` link.
layout() {
  local root=/srv/joblens
  local dirs=("$root" "$root/releases" "$root/venvs" "$root/shared" "$root/shared/data" "$root/shared/models"
              "$root/shared/logs" "$root/shared/.cache" "$root/shared/backups")
  local d
  if ! id joblens >/dev/null 2>&1; then
    useradd --system --create-home --home-dir "$root" --shell /usr/sbin/nologin joblens
    changed+=("user joblens")
  fi
  for d in "${dirs[@]}"; do  # parents come first, so each one is checked before anything is made inside it
    if [ -L "$d" ]; then echo "refusing: $d is a symlink (expected a directory); fix it by hand" >&2; exit 1; fi
    if [ ! -d "$d" ]; then mkdir "$d"; changed+=("mkdir $d"); fi
  done
  chown -h joblens:joblens "${dirs[@]}"  # -h: a link swapped in after the check changes the link, not its target
  chmod 2770 "${dirs[@]}"
  if ! id -nG ubuntu | grep -qw joblens; then usermod -aG joblens ubuntu; changed+=("ubuntu in group joblens"); fi
}

# 3. Swap (4 GiB)
swap() {
  if ! swapon --show=NAME --noheadings | grep -q '^/swapfile$'; then
    if [ ! -f /swapfile ]; then fallocate -l 4G /swapfile; chmod 600 /swapfile; mkswap /swapfile >/dev/null; fi
    swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
    changed+=("swap 4G")
  fi
}

# 4. Memory tuning
sysctl_conf() {
  cat > /etc/sysctl.d/90-joblens.conf.new <<'EOF'
vm.swappiness = 10
vm.vfs_cache_pressure = 50
EOF
  if ! cmp -s /etc/sysctl.d/90-joblens.conf.new /etc/sysctl.d/90-joblens.conf 2>/dev/null; then
    mv /etc/sysctl.d/90-joblens.conf.new /etc/sysctl.d/90-joblens.conf; sysctl -q --system; changed+=("sysctl")
  else rm -f /etc/sysctl.d/90-joblens.conf.new; fi
}

# 5. journald size cap
journald() {
  mkdir -p /etc/systemd/journald.conf.d
  cat > /etc/systemd/journald.conf.d/90-joblens.conf.new <<'EOF'
[Journal]
SystemMaxUse=500M
EOF
  if ! cmp -s /etc/systemd/journald.conf.d/90-joblens.conf.new /etc/systemd/journald.conf.d/90-joblens.conf 2>/dev/null; then
    mv /etc/systemd/journald.conf.d/90-joblens.conf.new /etc/systemd/journald.conf.d/90-joblens.conf
    systemctl restart systemd-journald; changed+=("journald 500M")
  else rm -f /etc/systemd/journald.conf.d/90-joblens.conf.new; fi
}

# 6. Unattended security upgrades, no automatic reboot
unattended() {
  cat > /etc/apt/apt.conf.d/52joblens-unattended.new <<'EOF'
Unattended-Upgrade::Automatic-Reboot "false";
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
EOF
  if ! cmp -s /etc/apt/apt.conf.d/52joblens-unattended.new /etc/apt/apt.conf.d/52joblens-unattended 2>/dev/null; then
    mv /etc/apt/apt.conf.d/52joblens-unattended.new /etc/apt/apt.conf.d/52joblens-unattended
    changed+=("unattended-upgrades")
  else rm -f /etc/apt/apt.conf.d/52joblens-unattended.new; fi
}

# 7. Time: UTC + chrony (Amazon Time Sync is chrony's default source on Ubuntu EC2 images)
time_sync() {
  if [ "$(timedatectl show -p Timezone --value)" != "UTC" ]; then timedatectl set-timezone UTC; changed+=("tz UTC"); fi
  systemctl is-active --quiet chrony || { systemctl enable --now chrony; changed+=("chrony"); }
}

# 8. Let the deploy user restart only the JobLens units without a password, and the app user (joblens-uptime.service,
#    User=joblens) restart exactly the API after 3 failed local health checks: nothing else for joblens.
sudoers() {
  cat > /etc/sudoers.d/90-joblens.new <<'EOF'
ubuntu ALL=(root) NOPASSWD: /usr/bin/systemctl restart joblens-*, /usr/bin/systemctl start joblens-*, /usr/bin/systemctl stop joblens-*, /usr/bin/systemctl daemon-reload, /usr/bin/systemctl enable joblens-*, /usr/bin/systemctl disable joblens-*
joblens ALL=(root) NOPASSWD: /usr/bin/systemctl restart joblens-api, /usr/bin/systemctl restart joblens-api.service
EOF
  chmod 440 /etc/sudoers.d/90-joblens.new
  if visudo -cqf /etc/sudoers.d/90-joblens.new; then
    if ! cmp -s /etc/sudoers.d/90-joblens.new /etc/sudoers.d/90-joblens 2>/dev/null; then
      mv /etc/sudoers.d/90-joblens.new /etc/sudoers.d/90-joblens; changed+=("sudoers")
    else rm -f /etc/sudoers.d/90-joblens.new; fi
  else rm -f /etc/sudoers.d/90-joblens.new; echo "sudoers file invalid" >&2; exit 1; fi
}

run_section() {
  case $1 in
    packages) packages;; layout) layout;; swap) swap;; sysctl) sysctl_conf;; journald) journald;;
    unattended) unattended;; time) time_sync;; sudoers) sudoers;;
  esac
}

main() {
  exec </dev/null  # the script arrives on stdin: no child (apt-get, visudo, ...) may read the rest of it
  local s todo=("$@")
  ((${#todo[@]})) || todo=("${SECTIONS[@]}")
  for s in "${todo[@]}"; do  # validate every name before running anything
    case " ${SECTIONS[*]} " in
      *" $s "*) ;;
      *) echo "usage: bootstrap.sh [section ...]; sections: ${SECTIONS[*]} (unknown: $s)" >&2; exit 2;;
    esac
  done
  for s in "${todo[@]}"; do run_section "$s"; done
  if ((${#changed[@]})); then printf 'changed: %s\n' "${changed[@]}"; else echo "no changes"; fi
}

main "$@"
