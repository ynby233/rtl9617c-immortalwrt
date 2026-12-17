#!/bin/bash
set -euo pipefail
root=$GITHUB_WORKSPACE
cd "$root/src"
export TZ=UTC LC_ALL=C CCACHE_DIR="$PWD/.ccache" CCACHE_MAXSIZE=1G
case "$DEVICE" in
  fpga) board=tianyi_tyfza1_4ge; family=tyfza1 ;;
  asic) board=tianyi_tyfza1_4ge_asic; family=tyfza1 ;;
  pt1570-h10-ct) board=youhua_pt1570_h10_ct_2p5g; family=pt1570 ;;
  *) echo "unsupported device $DEVICE" >&2; exit 2 ;;
esac
out="$root/out/$DEVICE"
mkdir -p "$out" "$CCACHE_DIR" dl
if [[ $1 == config ]]; then
  [[ $(git rev-parse HEAD) == $(jq -r .source <<<"$PLAN") ]]
  echo "$PLAN" | jq . > "$out/lock.json"
  jq -r '.feeds|to_entries[]|"src-git \(.key) \(.value[0])^\(.value[1])"' <<<"$PLAN" > feeds.conf
  git config --global submodule.fetchJobs 4
  for pass in 1 2 3; do ./scripts/feeds update -a && break; [[ $pass != 3 ]] || exit 1; done
  while read -r method name url; do
    [[ $(git -C "feeds/$name" rev-parse HEAD) == "${url##*^}" ]]
  done < feeds.conf
  fttr=feeds/rtl9617c/openwrt-fttr
  fttr_want=$(jq -r .fttr <<<"$PLAN")
  if [[ -n "$fttr_want" ]] && git -C "$fttr" rev-parse --git-dir >/dev/null 2>&1; then
    git -C "$fttr" fetch --depth 1 https://github.com/LazuliKao/openwrt-fttr.git "$fttr_want"
    git -C "$fttr" checkout --detach "$fttr_want"
  fi
  pe=feeds/rtl9617c/rtl9617c-wfo
  want=$(jq -r .wfo <<<"$PLAN")
  [[ $(git -C "$pe" rev-parse HEAD) == $(jq -r .baseline_wfo <<<"$PLAN") ]]
  if [[ $(git -C "$pe" rev-parse HEAD) != "$want" ]]; then
    git -C "$pe" fetch --depth 1 https://github.com/ynby233/rtl9617c-wfo.git "$want"
    git -C "$pe" checkout --detach "$want"
    git -C "$pe" diff "$(jq -r .baseline_wfo <<<"$PLAN")" HEAD > "$out/wfo.patch"
    ./scripts/feeds update -i rtl9617c
  fi
  [[ $(git -C "$pe" rev-parse HEAD) == "$want" ]]
  if [[ $CHANNEL == Personal ]]; then
    bash "$root/ci/apply-wfo.sh" "$pe" "$out"
  fi
  git -C feeds/rtl9617c submodule status --recursive > "$out/submodules.txt"
  # The pinned Rust CI LLVM object was retired. Supply its exact rustup
  # compiler and musl target instead, leaving package Cargo.lock files intact.
  rust=feeds/packages/lang/rust/Makefile
  if grep -q '^PKG_VERSION:=1[.]96[.]1$' "$rust" && grep -q 'llvm.download-ci-llvm=true' "$rust"; then
    rustup toolchain install 1.96.1 --profile minimal --target aarch64-unknown-linux-musl
    rustup default 1.96.1
    rustc -Vv > "$out/rust-version.txt"
    grep -q '^release: 1.96.1$' "$out/rust-version.txt"
    hostbin=$(dirname "$(rustup which cargo)")
    test -d "$(rustc --print sysroot)/lib/rustlib/aarch64-unknown-linux-musl/lib"
    sed -i '/^define Host\/Compile/,$d' "$rust"
    cat >> "$rust" <<'RUST'
define Host/Configure
	@true
endef

define Host/Compile
	@true
endef

define Host/Install
	$(INSTALL_DIR) $(STAGING_DIR_HOSTPKG)/bin
	ln -sf @RUSTBIN@/cargo $(STAGING_DIR_HOSTPKG)/bin/cargo
	ln -sf @RUSTBIN@/rustc $(STAGING_DIR_HOSTPKG)/bin/rustc
	ln -sf @RUSTBIN@/rustdoc $(STAGING_DIR_HOSTPKG)/bin/rustdoc
endef

$(eval $(call HostBuild))
$(eval $(call BuildPackage,rust))
RUST
    sed -i "s|@RUSTBIN@|$hostbin|g" "$rust"
    git -C feeds/packages diff -- lang/rust/Makefile > "$out/rust-host.patch"
  fi
  # Some current feeds contain optional metadata entries that make
  # scripts/feeds return non-zero after creating all usable links. Keep the
  # diagnostic, then let make defconfig and the required-package assertions
  # decide whether this target is actually buildable.
  if ! ./scripts/feeds install -a; then
    echo 'feeds install reported optional package metadata failures; continuing to defconfig' >&2
  fi
  cp "$root/ci/common.config" .config
  printf 'CONFIG_TARGET_rtl9617c_generic_DEVICE_%s=y\n' "$board" >> .config
  if [[ $(jq -r .config <<<"$PLAN") == personal ]]; then
    bash tyfza1/install.sh "$DEVICE" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT"
  fi
  make defconfig
  grep -qx "CONFIG_TARGET_rtl9617c_generic_DEVICE_${board}=y" .config
  for p in kmod-rtl9617c-wfo wpad-mbedtls luci; do grep -qx "CONFIG_PACKAGE_${p}=y" .config; done
  if [[ $(jq -r .config <<<"$PLAN") == personal ]]; then
    for p in luci-app-tyf-update luci-theme-argon openwrt-fttr kmod-tyfza1-cane-fpga; do
      grep -qx "CONFIG_PACKAGE_${p}=y" .config
    done
    grep -qx 'CONFIG_FTTR_PLATFORM_TIANYI_TYFZA1=y' .config
    if [[ $DEVICE == asic ]]; then
      for patch in tyfza1/fttr/*.patch; do
        [[ -s $patch ]]
        git -C feeds/rtl9617c/openwrt-fttr apply --reverse --check "$PWD/$patch"
      done
    fi
  fi
  cp .config "$out/full.config"
  cp feeds.conf "$out/feeds.lock"
  ./scripts/diffconfig.sh > "$out/seed.config"
  exit 0
fi
jobs=$(nproc)
if [[ $MODE == image ]]; then
  for pass in 1 2 3; do make -j8 download && break; [[ $pass != 3 ]] || exit 1; done
  make -j"$jobs" || make -j1 V=s
  folder=bin/targets/rtl9617c/generic
  shopt -s nullglob
  upgrade=("$folder"/*-"$board"-squashfs-sysupgrade.itb)
  recovery=("$folder"/*-"$board"-initramfs-recovery.itb)
  [[ ${#upgrade[@]} == 1 && ${#recovery[@]} == 1 ]] || { ls -l "$folder"; exit 1; }
  name="TYFZA1-4GE-$TYF_STAMP-$CHANNEL-${DEVICE^^}"
  cp "${upgrade[0]}" "$out/$name.itb"
  cp "${recovery[0]}" "$out/$name-Recovery.itb"
  if [[ $(jq -r .config <<<"$PLAN") == personal ]]; then
    for p in luci-app-tyf-update luci-theme-argon openwrt-fttr kmod-tyfza1-cane-fpga kmod-rtl9617c-wfo iperf3 htop tcpdump-mini; do
      grep -q "^$p " "$folder"/*.manifest
    done
  fi
  cp "$folder"/*.manifest "$folder"/*.buildinfo "$out/"
  for f in "$folder"/profiles.json "$folder"/*.bom.cdx.json; do [[ ! -f $f ]] || cp "$f" "$out/"; done
else
  if [[ $MODE == pe ]]; then
    make -C feeds/rtl9617c/rtl9617c-wfo/firmware LINUX_DIR="$PWD/target/linux/rtl9617c/files-6.18" clean all
    cp feeds/rtl9617c/rtl9617c-wfo/firmware/pe-radio.bin "$out/"
    cd "$out"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
    exit 0
  fi
  make -j"$jobs" tools/install
  make -j"$jobs" toolchain/install
  make -j"$jobs" target/compile
  make -j"$jobs" package/feeds/rtl9617c/rtl9617c-wfo/compile V=s
  find build_dir -path '*/rtl9617c-wfo-*/firmware/pe-radio.bin' -exec cp '{}' "$out/" \;
  [[ -s $out/pe-radio.bin ]]
  if [[ $MODE == wfo ]]; then
    find bin -name '*rtl9617c-wfo*.apk' -exec cp '{}' "$out/" \;
    ls "$out"/*wfo*.apk
  fi
fi
cd "$out"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
