#!/usr/bin/env bash
# Render prototype screenshots with headless Chromium. Usage: bash docs/design/prototype/shoot.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SHOTS="$HERE/../shots"
CHROME="${CHROME:-$HOME/.cache/ms-playwright/chromium-1243/chrome-linux-arm64/chrome}"
mkdir -p "$SHOTS"
shot() { # name page width height
  "$CHROME" --headless=new --no-sandbox --hide-scrollbars --force-device-scale-factor=1 \
    --virtual-time-budget=4000 --window-size="$3,$4" --screenshot="$SHOTS/$1.png" "file://$HERE/$2" 2>/dev/null
  echo "$SHOTS/$1.png"
}
shot landing-desktop index.html 1440 900
shot landing-desktop-full index.html 1440 4300
shot landing-mobile index.html 375 812
shot landing-mobile-full index.html 375 5600
shot feed-desktop feed.html 1440 900
shot feed-desktop-full feed.html 1440 1900
shot feed-mobile feed.html 375 812
shot feed-mobile-full feed.html 375 3400
shot report-desktop report.html 1440 900
shot report-desktop-full report.html 1440 3000
shot report-mobile report.html 375 812
shot report-mobile-full report.html 375 5200
shot states-desktop states.html 1440 1300
shot check-desktop check.html 1440 900
mkdir -p "$SHOTS/brand"
shot brand/logo-400 brand/logo-400.html 400 400
shot brand/ph-thumb-240 brand/ph-thumb-240.html 240 240
shot brand/og-1200x630 brand/og-1200x630.html 1200 630
shot brand/linkedin-banner-1128x191 brand/linkedin-banner-1128x191.html 1128 191
