#!/bin/bash
set -euo pipefail
case "$1" in asic|fpga) ;; *) exit 1;; esac
[[ $2 =~ ^[0-9]+$ && $3 =~ ^[0-9]+$ ]]
bash tyfza1/apply-fttr.sh "$1" "${GITHUB_WORKSPACE:-$PWD/..}/out/$1"
cp -r tyfza1/luci-app-tyf-update package/
cat tyfza1/personal.config >> .config
mkdir -p files/etc
printf '%s %s %s\n' "$1" "$2" "$3" > files/etc/tyf-build
printf '%s\n' "${TYF_STAMP:-local}" > files/etc/tyf-date
python3 tyfza1/integrate.py feeds/luci/modules/luci-mod-system/htdocs/luci-static/resources/view/system/flash.js
