#!/bin/bash
set -euo pipefail
cd "$GITHUB_WORKSPACE/src"
export LC_ALL=C

digest() { sha256sum | cut -c1-24; }
case "$1" in
  keys)
    # Share native tools across boards, not across incompatible compiler inputs.
    for name in ARCH TARGET_SUFFIX GCC_VERSION BINUTILS_VERSION LIBC; do
      grep -Eq "^CONFIG_$name=\"[^\"]+\"" .config
    done
    tc=$({
      echo "$RUNNER_OS $RUNNER_ARCH ubuntu-24.04 $PWD"
      if [[ $CHANNEL == Experiment || -n ${REVISION:-} ]]; then echo "isolated $(git rev-parse HEAD)"; fi
      gcc -dumpfullversion
      git ls-tree HEAD -- tools toolchain include config scripts
      grep -E '^CONFIG_(ARCH|CPU_|TARGET_(BOARD|SUBTARGET|ARCH|SUFFIX|OPTIMIZATION)|GCC_|BINUTILS_|LIBC|MUSL_|TOOLCHAIN|USE_|RUST_|CCACHE|BUILD_(ALL_HOST_TOOLS|BINDGEN)|SOFT_FLOAT|LINUX_[0-9])' .config
      sha256sum rules.mk
    } | digest)
    packages=$(grep -E '^CONFIG_PACKAGE_.*=[ym]$' .config | sort | digest)
    # Never advance host package stamps across changes to the feeds or recipes.
    host=$({
      git ls-tree HEAD:package | grep -v $'\tkernel$'
      git ls-tree HEAD:package/kernel | grep -v $'\tmac80211$'
      sha256sum feeds.conf "$GITHUB_WORKSPACE/ci/build.sh"
      jq -cS '.components | del(."rtl9617c-wfo")' <<<"$PLAN"
      grep '^CONFIG_' .config | grep -v '^CONFIG_TARGET_.*_DEVICE_' | sort
    } | digest)
    echo "tc=tyf-tc-v1-$tc" >> "$GITHUB_OUTPUT"
    echo "host=tyf-host-v1-$tc-$host" >> "$GITHUB_OUTPUT"
    echo "dl=tyf-dl-v1-$tc-$packages-$(digest < feeds.conf)" >> "$GITHUB_OUTPUT"
    echo "cc=tyf-cc-v1-$tc" >> "$GITHUB_OUTPUT"
    echo "rust=tyf-rs-v1-$tc" >> "$GITHUB_OUTPUT"
    if grep -qx CONFIG_RUST_SCCACHE=y .config; then echo 'sccache=true' >> "$GITHUB_OUTPUT"; fi
    ;;
  restore)
    dirs=()
    if [[ -n $TC_HIT ]]; then
      dirs+=(staging_dir/host build_dir/host staging_dir/toolchain-* build_dir/toolchain-*)
    fi
    if [[ -n $HOST_HIT ]]; then dirs+=(staging_dir/hostpkg build_dir/hostpkg); fi
    if ((${#dirs[@]})); then
      # The checkout and tmp/.build are newer than the previous runner's stamps.
      # Use one instant for all verified native build stamps. Never touch target objects.
      stamp=$(( $(date +%s) + 21600 ))
      find "${dirs[@]}" -type f \( -path '*/stamp/*' -o -name '.built*' -o -name '.configured*' -o -name '.prepared*' -o -name '.installed*' \) \
        -exec touch -h -d "@$stamp" {} + -o -type f -exec touch -h {} +
    fi
    mkdir -p .ccache .sccache
    CCACHE_DIR="$PWD/.ccache" ccache -z
    for part in TC HOST DL CC RS; do
      var=${part}_HIT
      echo "- $part cache: ${!var:-miss}"
    done >> "$GITHUB_STEP_SUMMARY"
    ;;
  stats)
    export CCACHE_DIR="$PWD/.ccache" SCCACHE_DIR="$PWD/.sccache" SCCACHE_SERVER_UDS="$PWD/tmp/sccache.sock"
    {
      echo '```'
      if [[ -x staging_dir/host/bin/ccache ]]; then staging_dir/host/bin/ccache -s; else ccache -s; fi
      if [[ -S $SCCACHE_SERVER_UDS && -x staging_dir/host/bin/sccache ]]; then
        staging_dir/host/bin/sccache --show-stats
        staging_dir/host/bin/sccache --stop-server
      fi
      du -sh .ccache .sccache dl
      echo '```'
    } | tee -a "$GITHUB_STEP_SUMMARY"
    ;;
  *) exit 2 ;;
esac
