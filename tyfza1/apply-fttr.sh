#!/bin/bash
set -euo pipefail
[[ $1 == asic ]] || exit 0
feed=feeds/rtl9617c/openwrt-fttr
out=$2
mkdir -p "$out/patches"
[[ -f $feed/fttr/Makefile && -f $feed/tyfza1-cane-fpga/Makefile ]]
for patch in "$PWD"/tyfza1/fttr/*.patch; do
  name=$(basename "$patch")
  [[ -s $patch ]] || { echo '::error::Missing personal FTTR patches'; exit 1; }
  if git -C "$feed" apply --reverse --check "$patch" 2>/dev/null; then
    echo "upstream $name" | tee -a "$out/patches/status.txt"
  elif git -C "$feed" apply --check "$patch"; then
    git -C "$feed" apply "$patch"
    cp "$patch" "$out/patches/"
    echo "personal $name" | tee -a "$out/patches/status.txt"
  else
    echo "::error::Review $name against the pinned openwrt-fttr before building"
    exit 1
  fi
done
