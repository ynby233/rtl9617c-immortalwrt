#!/bin/bash
set -euo pipefail
[[ $1 == asic ]] || exit 0
feed=feeds/rtl9617c/openwrt-fttr
out=$2
mkdir -p "$out/patches"
[[ -f $feed/fttr/Makefile && -f $feed/tyfza1-cane-fpga/Makefile ]]
if [[ -n ${PLAN:-} ]] && jq -e '.fttr_fix.merged == true' <<<"$PLAN" >/dev/null; then
  echo 'upstream 016-umm1001m-fttr.patch' | tee -a "$out/patches/status.txt"
  exit 0
fi
patchdir="$PWD/tyfza1/fttr"
if [[ -n ${PLAN:-} ]] && jq -e '.fttr_fix.base' <<<"$PLAN" >/dev/null; then
  base=$(jq -er .fttr_fix.base <<<"$PLAN")
  head=$(jq -er .fttr_fix.head <<<"$PLAN")
  [[ $base =~ ^[0-9a-f]{40}$ && $head =~ ^[0-9a-f]{40}$ ]]
  git -C "$feed" fetch --no-tags --depth=1 origin "$base" "$head"
  patchdir=$(mktemp -d)
  trap 'rm -rf -- "$patchdir"' EXIT
  git -C "$feed" diff --binary "$base" "$head" > "$patchdir/016-umm1001m-fttr.patch"
fi
for patch in "$patchdir"/*.patch; do
  name=$(basename "$patch")
  [[ -s $patch ]] || { echo '::error::Missing personal FTTR patches'; exit 1; }
  if git -C "$feed" apply --reverse --check "$patch" 2>/dev/null; then
    echo "upstream $name" | tee -a "$out/patches/status.txt"
  elif git -C "$feed" apply --check "$patch"; then
    git -C "$feed" apply "$patch"
    cp "$patch" "$out/patches/"
    echo "personal $name" | tee -a "$out/patches/status.txt"
  elif [[ -n ${base:-} ]] && git -C "$feed" diff --quiet HEAD &&
       git -C "$feed" apply --3way --check "$patch"; then
    # Upstream can already contain part of the PR, e.g. the same release bump.
    git -C "$feed" apply --3way "$patch"
    if git -C "$feed" diff --quiet HEAD; then
      echo "upstream $name" | tee -a "$out/patches/status.txt"
    else
      git -C "$feed" diff --binary HEAD > "$out/patches/$name"
      git -C "$feed" apply --reverse --check "$out/patches/$name"
      echo "personal $name" | tee -a "$out/patches/status.txt"
    fi
  else
    echo "::error::Review $name against the pinned openwrt-fttr before building"
    exit 1
  fi
done
