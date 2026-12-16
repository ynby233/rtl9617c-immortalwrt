#!/bin/bash
set -euo pipefail
pe=$1
out=$2
mkdir -p "$out/patches"
for patch in "$PWD"/tyfza1/wfo/*.patch; do
  [[ -e "$patch" ]] || continue
  name=$(basename "$patch")
  if git -C "$pe" apply --reverse --check "$patch" 2>/dev/null; then
    echo "upstream $name" >> "$out/patches/status.txt"
  elif git -C "$pe" apply --check "$patch"; then
    git -C "$pe" apply "$patch"
    cp "$patch" "$out/patches/"
    echo "personal $name" >> "$out/patches/status.txt"
  else
    echo "::error::Review $name against the pinned upstream WFO before publishing"
    exit 1
  fi
done
git -C "$pe" diff > "$out/wfo.patch"
