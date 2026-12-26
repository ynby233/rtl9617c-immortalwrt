#!/bin/bash
set -euo pipefail
trap 'echo "::error::build.sh failed at line $LINENO for $DEVICE ($1)"' ERR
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
target=taurus
if [[ ! -f target/linux/taurus/Makefile && -f target/linux/rtl9617c/Makefile ]]; then
  target=rtl9617c
fi
platform="target/linux/$target"
[[ -f $platform/Makefile ]]
required=(kmod-rtl9617c-wfo rtl9617c-wfo-firmware wpad-mbedtls luci)
if [[ $CHANNEL == Personal ]]; then
  required+=(luci-app-tyf-update luci-theme-argon iperf3 htop tcpdump-mini)
  if [[ $family == tyfza1 ]]; then required+=(openwrt-fttr kmod-tyfza1-cane-fpga); fi
fi
if [[ $1 == config ]]; then
  [[ $(git rev-parse HEAD) == $(jq -r .source <<<"$PLAN") ]]
  echo "$PLAN" | jq . > "$out/lock.json"
  jq -r '.feeds|to_entries[]|"src-git \(.key) \(.value[0])^\(.value[1])"' <<<"$PLAN" > feeds.conf
  git config --global submodule.fetchJobs 4
  for pass in 1 2 3; do ./scripts/feeds update -a && break; [[ $pass != 3 ]] || exit 1; done
  while read -r method name url; do
    [[ $(git -C "feeds/$name" rev-parse HEAD) == "${url##*^}" ]]
  done < feeds.conf
  while IFS=$'\t' read -r path url baseline want; do
    module="feeds/rtl9617c/$path"
    [[ -e "$module/.git" && $(git -C "$module" rev-parse HEAD) == "$baseline" ]]
    if [[ $baseline != "$want" ]]; then
      git -C "$module" fetch --depth=1 --no-tags "$url" "$want"
      git -C "$module" checkout --detach "$want"
    fi
    [[ $(git -C "$module" rev-parse HEAD) == "$want" ]]
    echo "Locked $path at $want"
  done < <(jq -r '.components|to_entries[]|[.key,.value.url,.value.baseline,.value.sha]|@tsv' <<<"$PLAN")
  pe=feeds/rtl9617c/rtl9617c-wfo
  if [[ $CHANNEL == Personal ]]; then
    bash "$root/ci/apply-wfo.sh" "$pe" "$out"
  fi
  git -C feeds/rtl9617c submodule status --recursive > "$out/submodules.txt"
  [[ $(wc -l < "$out/submodules.txt") -ge $(jq '.components|length' <<<"$PLAN") ]]
  ./scripts/feeds update -i rtl9617c
  # Use the matching rustup toolchain for this feed revision, without
  # depending on expired LLVM artifacts or rebuilding LLVM for each board.
  rust=feeds/packages/lang/rust/Makefile
  if grep -q '^PKG_VERSION:=1[.]96[.]1$' "$rust" && grep -q '^define Host/Compile$' "$rust"; then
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
  ./scripts/feeds install -a
  sed "s/^CONFIG_TARGET_taurus/CONFIG_TARGET_$target/" "$root/ci/common.config" > .config
  if [[ $family == pt1570 ]]; then
    sed -i '/^CONFIG_PACKAGE_luci-app-fttr=/d' .config
    printf '# CONFIG_PACKAGE_%s is not set\n' luci-app-fttr openwrt-fttr kmod-tyfza1-cane-fpga >> .config
  fi
  profile="CONFIG_TARGET_${target}_generic_DEVICE_${board}=y"
  echo "$profile" >> .config
  if [[ $(jq -r .config <<<"$PLAN") == personal ]]; then
    bash tyfza1/install.sh "$DEVICE" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT"
  fi
  make defconfig
  cp .config "$out/full.config"
  grep -qx "$profile" .config
  if [[ $family == pt1570 ]]; then
    if grep -Eq '^CONFIG_PACKAGE_(luci-app-fttr|openwrt-fttr|kmod-tyfza1-cane-fpga)=y' .config; then
      echo '::error::Unexpected TYFZA1 FTTR on Youhua'; exit 1
    fi
  elif [[ $CHANNEL == Personal ]]; then
    grep -qx 'CONFIG_FTTR_PLATFORM_TIANYI_TYFZA1=y' .config
    for patch in "$out"/patches/*umm1001m-*.patch; do
      [[ -f $patch ]] || continue
      git -C feeds/rtl9617c/openwrt-fttr apply --reverse --check "$patch"
    done
  fi
  for p in "${required[@]}"; do
    grep -qx "CONFIG_PACKAGE_${p}=y" .config || { echo "::error::Missing config for $p"; exit 1; }
  done
  cp feeds.conf "$out/feeds.lock"
  ./scripts/diffconfig.sh > "$out/seed.config"
  exit 0
fi
if [[ $1 == download ]]; then
  for pass in 1 2 3; do make -j8 download && break; [[ $pass != 3 ]] || exit 1; done
  exit 0
fi
[[ $1 == compile ]]
jobs=$(nproc)
if [[ $MODE == image ]]; then
  if ! make -j"$jobs"; then
    echo '::warning::Parallel build failed. Retrying serially with verbose logs.'
    make -j1 V=s
  fi
  folder=bin/targets/$target/generic
  shopt -s nullglob
  upgrade=("$folder"/*-"$board"-squashfs-sysupgrade.itb)
  recovery=("$folder"/*-"$board"-initramfs-recovery.itb)
  [[ ${#upgrade[@]} == 1 && ${#recovery[@]} == 1 ]] || { ls -l "$folder"; exit 1; }
  name="TYFZA1-4GE-$TYF_STAMP-$CHANNEL-${DEVICE^^}"
  if [[ $family == pt1570 ]]; then name="PT1570-H10-CT-2.5G-$TYF_STAMP-$CHANNEL"; fi
  cp "${upgrade[0]}" "$out/$name.itb"
  cp "${recovery[0]}" "$out/$name-Recovery.itb"
  for p in "${required[@]}"; do
    grep -q "^$p " "$folder"/*.manifest || { echo "::error::Missing package $p"; exit 1; }
  done
  cp "$folder"/*.manifest "$folder"/*.buildinfo "$out/"
  for f in "$folder"/profiles.json "$folder"/*.bom.cdx.json; do [[ ! -f $f ]] || cp "$f" "$out/"; done
else
  if [[ $MODE == pe ]]; then
    kernel=$(sed -n 's/^KERNEL_PATCHVER:=[[:space:]]*//p' "$platform/Makefile")
    [[ -d $platform/files-$kernel/include ]]
    radio=feeds/rtl9617c/rtl9617c-wfo/firmware
    make -C "$radio" LINUX_DIR="$PWD/$platform/files-$kernel" clean all
  else
    make -j"$jobs" tools/install
    make -j"$jobs" toolchain/install
    make -j"$jobs" target/compile
    make -j"$jobs" package/feeds/rtl9617c/rtl9617c-wfo/compile V=s
    mapfile -t dirs < <(find build_dir -type d -path '*/rtl9617c-wfo-*/firmware')
    [[ ${#dirs[@]} == 1 ]]
    radio=${dirs[0]}
    find bin -name '*rtl9617c-wfo*.apk' -exec cp '{}' "$out/" \;
    ls "$out"/*wfo*.apk
  fi
  for side in rx tx; do
    file="pe-radio-$side.bin"
    [[ -s $radio/$file ]]
    cp "$radio/$file" "$out/"
  done
fi
cd "$out"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
