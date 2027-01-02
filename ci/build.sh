#!/bin/bash
set -euo pipefail
trap 'echo "::error::build.sh failed at line $LINENO for $DEVICE ($1)"' ERR
root=$GITHUB_WORKSPACE
cd "$root/src"
export TZ=UTC LC_ALL=C CCACHE_DIR="$PWD/.ccache" CCACHE_MAXSIZE=1G
export CCACHE_COMPRESS=1 CCACHE_COMPRESSLEVEL=6 CCACHE_COMPILERCHECK=content
export SCCACHE_DIR="$PWD/.sccache" SCCACHE_CACHE_SIZE=400M SCCACHE_SERVER_UDS="$PWD/tmp/sccache.sock"
case "$DEVICE" in
  fpga) board=tianyi_tyfza1_4ge; family=tyfza1 ;;
  asic|both|all) board=tianyi_tyfza1_4ge_asic; family=tyfza1 ;;
  pt1570-h10-ct) board=youhua_pt1570_h10_ct_2p5g; family=pt1570 ;;
  tyfca1) board=tianyi_tyfca1_2p5g; family=tyfca1 ;;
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
pe=feeds/rtl9617c/rtl9617c-wfo
fttr=feeds/rtl9617c/openwrt-fttr
required=(kmod-rtl9617c-wfo rtl9617c-wfo-firmware wpad-mbedtls luci)
if [[ $family == tyfca1 ]]; then
  required+=(rtl9617c-pon-control rtl9617c-pe-offload kmod-rtw89-8852ce kmod-rtw89-8192xbe)
fi
if [[ $CHANNEL == Personal ]]; then
  required+=(luci-app-tyf-update luci-theme-argon iperf3 htop tcpdump-mini)
  if [[ $family == tyfza1 ]]; then required+=(openwrt-fttr kmod-tyfza1-cane-fpga); fi
fi
if [[ $1 == config ]]; then
  [[ $(git rev-parse HEAD) == $(jq -r .source <<<"$PLAN") ]]
  echo "$PLAN" | jq . > "$out/lock.json"
  jq -r '.feeds|to_entries[]|"src-git \(.key) \(.value[0])^\(.value[1])"' <<<"$PLAN" > feeds.conf
  if [[ $MODE == pe ]]; then
    # Only the locked PE tree and the matching kernel layout headers are used.
    git init -q "$pe"
    git -C "$pe" fetch --depth=1 --no-tags "$(jq -r '.components["rtl9617c-wfo"].url' <<<"$PLAN")" "$(jq -r .wfo <<<"$PLAN")"
    git -C "$pe" checkout -q --detach FETCH_HEAD
    [[ $(git -C "$pe" rev-parse HEAD) == $(jq -r .wfo <<<"$PLAN") ]]
    if [[ $CHANNEL == Personal ]]; then bash "$root/ci/apply-wfo.sh" "$pe" "$out"; fi
    exit 0
  fi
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
  if [[ $CHANNEL == Personal ]]; then
    bash "$root/ci/apply-wfo.sh" "$pe" "$out"
  fi
  git -C feeds/rtl9617c submodule status --recursive > "$out/submodules.txt"
  [[ $(wc -l < "$out/submodules.txt") -ge $(jq '.components|length' <<<"$PLAN") ]]
  # Older FTTR feeds unconditionally pull rust/host. Use the tree's Rust
  # package helpers and a self-contained libstd for the standalone binaries.
  rust=feeds/packages/lang/rust/Makefile
  if [[ -f include/rust-package.mk && -f tools/rust/Makefile ]]; then
    if ! grep -Fq 'include $(INCLUDE_DIR)/rust-package.mk' "$fttr/fttr/Makefile"; then
      grep -Fxq 'include $(TOPDIR)/feeds/packages/lang/rust/rust-package.mk' "$fttr/fttr/Makefile"
      sed -i -e '/^PKG_BUILD_DEPENDS:=rust\/host$/d' \
        -e 's|^include $(TOPDIR)/feeds/packages/lang/rust/rust-package.mk$|RUST_PREFER_DYNAMIC:=0\ninclude $(INCLUDE_DIR)/rust-package.mk|' \
        -e 's/$(RUST_ARCH_DEPENDS)/$(RUST_PKG_DEPENDS)/g' \
        -e 's/$(CARGO_PKG_VARS) cargo fetch/$(CARGO_PKG_VARS) $(CARGO) fetch/' "$fttr/fttr/Makefile"
      git -C "$fttr" diff -- fttr/Makefile > "$out/rust-host.patch"
    fi
  elif grep -q '^PKG_VERSION:=1[.]96[.]1$' "$rust" && grep -q '^define Host/Compile$' "$rust"; then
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
  ./scripts/feeds update -i rtl9617c
  sed -i '/^[[:space:]]*export CCACHE_NOCOMPRESS[[:space:]]*:=/d' rules.mk
  ./scripts/feeds install -a
  sed "s/^CONFIG_TARGET_taurus/CONFIG_TARGET_$target/" "$root/ci/common.config" > .config
  if [[ $family == tyfca1 ]]; then
    sed -i '/^CONFIG_PACKAGE_luci-app-rtl9617c-fxs=/d' .config
  fi
  if [[ $family != tyfza1 ]]; then
    sed -i '/^CONFIG_PACKAGE_luci-app-fttr=/d' .config
    printf '# CONFIG_PACKAGE_%s is not set\n' luci-app-fttr openwrt-fttr kmod-tyfza1-cane-fpga >> .config
  fi
  profile="CONFIG_TARGET_${target}_generic_DEVICE_${board}=y"
  if [[ $DEVICE == all || $DEVICE == both ]]; then
    [[ $MODE == image && $target == taurus ]]
    if [[ $CHANNEL == Personal ]]; then
      bash tyfza1/install.sh asic "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT"
      mv "$root/out/asic/patches" "$out/"
      rm files/etc/tyf-build
    fi
    python3 "$root/ci/profiles.py" configure
    profile=CONFIG_TARGET_PER_DEVICE_ROOTFS=y
  else
    echo "$profile" >> .config
    if [[ $CHANNEL == Personal ]]; then
      bash tyfza1/install.sh "$DEVICE" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT"
    fi
  fi
  printf '\nCONFIG_DEVEL=y\n' >> .config
  if [[ $CHANNEL == Personal && $MODE == image ]]; then
    cat >> .config <<'USTEER'
CONFIG_SIGNED_PACKAGES=y
CONFIG_SIGN_EACH_PACKAGE=y
CONFIG_PACKAGE_usteer=m
CONFIG_PACKAGE_luci-app-usteer=m
CONFIG_PACKAGE_luci-i18n-usteer-zh-cn=m
USTEER
    # Build the offline feed once, before the board-specific rootfs copies.
    cp "$root/ci/usteer-feed.sh" scripts/tyf-usteer-feed.sh
    python3 - <<'PY'
from pathlib import Path
p = Path('package/Makefile')
s = p.read_text()
anchor = '$(curdir)/install: $(TMP_DIR)/.build $(curdir)/merge $(curdir)/merge-index\n'
if s.count(anchor) != 1:
    raise SystemExit('Review package/install prerequisites for the offline feed')
p.write_text(s.replace(anchor, anchor + '\tbash $(TOPDIR)/scripts/tyf-usteer-feed.sh $(TOPDIR) $(PACKAGE_DIR_ALL) $(STAGING_DIR_HOST)/bin/apk $(BUILD_KEY_APK_SEC)\n'))
PY
    # These platform feeds do not exist on the official snapshot mirror.
    sed -i -e 's|echo '\''%U/targets/%S/packages/packages.adb|echo '\''# %U/targets/%S/packages/packages.adb|' \
      -e '/%U\/packages\/%A\/$(feed)\/packages.adb/s/filter m,/filter m rtl9617c_toys,$(feed) /' include/feeds.mk
  fi
  if [[ -f include/rust-package.mk && -f tools/rust/Makefile ]]; then
    cat >> .config <<'RUST'
CONFIG_RUST_TOOLCHAINOPTS=y
# CONFIG_RUST_TOOLCHAIN_NONE is not set
# CONFIG_RUST_TOOLCHAIN_BUILD is not set
CONFIG_RUST_TOOLCHAIN_PREBUILT=y
# CONFIG_RUST_TOOLCHAIN_HOST is not set
CONFIG_USE_RUST_PREBUILT=y
CONFIG_USE_RUST_TOOLCHAIN=y
CONFIG_RUST_SCCACHE=y
# CONFIG_KERNEL_RUST is not set
# CONFIG_BUILD_BINDGEN is not set
# CONFIG_USE_CBINDGEN is not set
# CONFIG_USE_CORROSION is not set
RUST
  fi
  make defconfig
  cp .config "$out/full.config"
  grep -qx 'CONFIG_CCACHE=y' .config
  if [[ $CHANNEL == Personal && $MODE == image ]]; then
    for opt in SIGNED_PACKAGES SIGN_EACH_PACKAGE; do grep -qx "CONFIG_$opt=y" .config; done
    for p in usteer luci-app-usteer luci-i18n-usteer-zh-cn; do
      grep -qx "CONFIG_PACKAGE_$p=m" .config || { echo "::error::Expected optional $p"; exit 1; }
    done
  fi
  if [[ -f include/rust-package.mk && -f tools/rust/Makefile ]]; then
    for opt in USE_RUST_PREBUILT USE_RUST_TOOLCHAIN RUST_SCCACHE; do
      grep -qx "CONFIG_$opt=y" .config || { echo "::error::Missing $opt"; exit 1; }
    done
  fi
  if grep -Eq '^CONFIG_USE_(LLVM|RUST)_BUILD=y$' .config; then
    echo '::error::Unexpected source build of LLVM or Rust'; exit 1
  fi
  grep -qx "$profile" .config
  if [[ $family != tyfza1 ]]; then
    if grep -Eq '^CONFIG_PACKAGE_(luci-app-fttr|openwrt-fttr|kmod-tyfza1-cane-fpga)=y' .config; then
      echo "::error::Unexpected TYFZA1 FTTR on $DEVICE"; exit 1
    fi
  elif [[ $CHANNEL == Personal ]]; then
    grep -qx 'CONFIG_FTTR_PLATFORM_TIANYI_TYFZA1=y' .config
    for patch in "$out"/patches/*umm1001m-*.patch; do
      [[ -f $patch ]] || continue
      git -C feeds/rtl9617c/openwrt-fttr apply --reverse --check "$patch"
    done
  fi
  if [[ $DEVICE == all || $DEVICE == both ]]; then
    python3 "$root/ci/profiles.py" check "${required[@]}"
  else
    for p in "${required[@]}"; do
      grep -qx "CONFIG_PACKAGE_${p}=y" .config || { echo "::error::Missing config for $p"; exit 1; }
    done
  fi
  cp feeds.conf "$out/feeds.lock"
  ./scripts/diffconfig.sh > "$out/seed.config"
  exit 0
fi
if [[ $MODE != pe && -f tools/rust/Makefile ]]; then
  RTL9617C_CARGO=$(command -v cargo)
  export RTL9617C_CARGO RTL9617C_USE_HOST_RUST=0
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
  if [[ $CHANNEL == Personal ]]; then
    cp -r files/usr/share/tyf-usteer "$out/usteer"
    test -s "$out/usteer/packages.adb"
    # Test the package solver on the actual shared root using its own trust store.
    for rootfs in "$PWD"/build_dir/target-*/root-taurus; do
      test -s "$rootfs/usr/share/tyf-usteer/packages.adb"
      test ! -e "$rootfs/sbin/usteerd"
      sh -n "$rootfs/etc/uci-defaults/09-tyf-usteer"
      staging_dir/host/bin/apk --root "$rootfs" --keys-dir "$rootfs/etc/apk/keys" \
        --arch "$(cat "$rootfs/etc/apk/arch")" --no-network --repositories-file /dev/null \
        --repository "file://$PWD/files/usr/share/tyf-usteer/packages.adb" add --simulate usteer luci-app-usteer luci-i18n-usteer-zh-cn
    done
  fi
  if [[ $DEVICE == all || $DEVICE == both ]]; then
    python3 "$root/ci/profiles.py" collect "${required[@]}"
    for dir in "$root"/out/{asic,fpga,pt1570-h10-ct,tyfca1}; do
      [[ -d $dir ]] || continue
      (cd "$dir"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
    done
    exit 0
  fi
  folder=bin/targets/$target/generic
  shopt -s nullglob
  upgrade=("$folder"/*-"$board"-squashfs-sysupgrade.itb)
  recovery=("$folder"/*-"$board"-initramfs-recovery.itb)
  [[ ${#upgrade[@]} == 1 && ${#recovery[@]} == 1 ]] || { ls -l "$folder"; exit 1; }
  name="TYFZA1-4GE-$TYF_STAMP-$CHANNEL-${DEVICE^^}"
  if [[ $family == pt1570 ]]; then name="PT1570-H10-CT-2.5G-$TYF_STAMP-$CHANNEL"; fi
  if [[ $family == tyfca1 ]]; then
    name="TYFCA1-2.5G-$TYF_STAMP-$CHANNEL"
    jq -e '.profiles.tianyi_tyfca1_2p5g.supported_devices == ["tianyi,tyfca1-2p5g"]' "$folder/profiles.json"
    if grep -Eq '^(kmod-rtl9617c-fxs|rtl9617c-fxs-tools|luci-app-rtl9617c-fxs|openwrt-fttr|kmod-tyfza1-cane-fpga) ' "$folder"/*.manifest; then
      echo '::error::Unexpected OLT or FXS package on TYFCA1'; exit 1
    fi
  fi
  cp "${upgrade[0]}" "$out/$name.itb"
  cp "${recovery[0]}" "$out/$name-Recovery.itb"
  for p in "${required[@]}"; do
    grep -q "^$p " "$folder"/*.manifest || { echo "::error::Missing package $p"; exit 1; }
  done
  cp "$folder"/*.manifest "$folder"/*.buildinfo "$out/"
  for f in "$folder"/profiles.json "$folder"/*.bom.cdx.json; do [[ ! -f $f ]] || cp "$f" "$out/"; done
elif [[ $MODE == pe ]]; then
  kernel=$(sed -n 's/^KERNEL_PATCHVER:=[[:space:]]*//p' "$platform/Makefile")
  [[ -d $platform/files-$kernel/include ]]
  radio=$pe/firmware
  make -C "$radio" -j2 LINUX_DIR="$PWD/$platform/files-$kernel" all
else
  make -j"$jobs" tools/install
  make -j"$jobs" toolchain/install
  make -j"$jobs" target/compile
  shopt -s nullglob
  copy_apk() {
    local -a apks
    # The core name is also a prefix of kmod-rtw89-8192xbe and other chip packages.
    mapfile -t apks < <(find bin -regextype posix-extended -type f -regex ".*/$1-[0-9]+[.][^/]+[.]apk")
    [[ ${#apks[@]} == 1 ]] || { echo "::error::Expected one $1 APK, found ${#apks[@]}"; exit 1; }
    cp "${apks[0]}" "$out/"
  }
  case "$MODE" in
    wifi|wfo)
      make -j"$jobs" package/kernel/mac80211/compile
      make -j"$jobs" package/feeds/rtl9617c/rtl9617c-wfo/compile
      copy_apk kmod-rtl9617c-wfo
      copy_apk rtl9617c-wfo-firmware
      if [[ $MODE == wifi ]]; then
        for pkg in kmod-cfg80211 kmod-mac80211 kmod-rtw89; do copy_apk "$pkg"; done
        while read -r pkg; do copy_apk "$pkg"; done < <(sed -n 's/^CONFIG_PACKAGE_\(kmod-rtw89-[0-9a-z-]*\)=y$/\1/p' .config)
      fi
      mapfile -t dirs < <(find build_dir -type d -path '*/rtl9617c-wfo-*/firmware')
      [[ ${#dirs[@]} == 1 ]]
      radio=${dirs[0]}
      ;;
    fttr)
      [[ $family == tyfza1 && package/feeds/rtl9617c/fttr -ef $fttr/fttr ]]
      make -j"$jobs" package/feeds/rtl9617c/tyfza1-cane-fpga/compile
      make -j"$jobs" package/feeds/rtl9617c/fttr/compile
      copy_apk openwrt-fttr
      copy_apk kmod-tyfza1-cane-fpga
      bins=(build_dir/target-*/openwrt-fttr-*/ipkg-install/bin/fttrd)
      [[ ${#bins[@]} == 1 ]]
      for bin in fttrd fttrctl; do
        exe=${bins[0]%/*}/$bin
        readelf -h "$exe" | grep -q 'AArch64'
        install -m755 "$exe" "$out/$bin"
      done
      ;;
    *) exit 2 ;;
  esac
  kernels=(build_dir/target-*/linux-*/linux-*/.vermagic)
  [[ ${#kernels[@]} == 1 && -s ${kernels[0]} ]]
  cp "${kernels[0]}" "$out/kernel.vermagic"
  echo 'Check kernel ABI and matching source lock before installing modules. Built-in drivers are not included.' >> "$GITHUB_STEP_SUMMARY"
fi
if [[ $MODE == pe || $MODE == wfo || $MODE == wifi ]]; then
  for side in rx tx; do
    file="pe-radio-$side.bin"
    [[ -s $radio/$file ]]
    cp "$radio/$file" "$out/"
  done
fi
cd "$out"; find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
