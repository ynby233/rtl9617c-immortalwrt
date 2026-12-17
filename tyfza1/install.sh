#!/bin/bash
set -euo pipefail
case "$1" in asic|fpga|pt1570-h10-ct) ;; *) exit 1;; esac
[[ $2 =~ ^[0-9]+$ && $3 =~ ^[0-9]+$ ]]
if [[ $1 == asic || $1 == fpga ]]; then bash tyfza1/apply-fttr.sh "$1" "${GITHUB_WORKSPACE:-$PWD/..}/out/$1"; fi
cp -r tyfza1/luci-app-tyf-update package/
if [[ $1 == pt1570-h10-ct ]]; then cat pt1570/personal.config >> .config; else cat tyfza1/personal.config >> .config; fi
mkdir -p files/etc
printf '%s %s %s\n' "$1" "$2" "$3" > files/etc/tyf-build
printf '%s\n' "${TYF_STAMP:-local}" > files/etc/tyf-date
python3 tyfza1/integrate.py feeds/luci/modules/luci-mod-system/htdocs/luci-static/resources/view/system/flash.js
