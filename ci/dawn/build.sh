#!/bin/bash
set -euo pipefail
case "$REASON" in 2|8) ;; *) exit 2 ;; esac
root="$GITHUB_WORKSPACE"
cd "$root/src"
export LC_ALL=C CCACHE_DIR="$PWD/.ccache"
pkg=feeds/packages/net/dawn
sed -i -e 's/^PKG_SOURCE_DATE:=.*/PKG_SOURCE_DATE:=2026-12-23/' \
       -e 's/^PKG_SOURCE_VERSION:=.*/PKG_SOURCE_VERSION:=76346e5f6f3216fc96764e63d7b87e366158ed53/' \
       -e 's/^PKG_MIRROR_HASH:=.*/PKG_MIRROR_HASH:=6af68193d3596435c48b54cde0b9129a7303b693ebb70000012e37759f0d7150/' \
       -e "s/^PKG_RELEASE:=.*/PKG_RELEASE:=$REASON/" "$pkg/Makefile"
mkdir -p "$pkg/patches"
sed "s/@REASON@/$REASON/g" "$root/ci/dawn/direct.patch.in" > "$pkg/patches/901-direct-disassoc.patch"
echo 'CONFIG_PACKAGE_dawn=m' >> .config
make defconfig
grep -qx 'CONFIG_PACKAGE_dawn=m' .config
grep -qx 'CONFIG_SIGN_EACH_PACKAGE=y' .config
jobs=$(nproc)
compile() {
    local log="$root/build.log"
    echo "Building $*"
    if ! make -j"$jobs" "$@" V=s > "$log" 2>&1; then
        grep -m 12 -B 10 -A 4 -Ei '(^FAILED:|: (fatal )?error:|^ERROR:|^make(\[[0-9]+\])?: \*\*\*|hash mismatch|hunk .*failed|undefined reference|cannot find|no such file)' "$log" || true
        tail -30 "$log"
        return 1
    fi
}
compile tools/install
# A tools stamp can survive in the firmware cache without libtool's aclocal macros.
libtool_ready() {
    local macro
    for macro in libtool ltoptions ltsugar ltversion 'lt~obsolete'; do
        test -s "staging_dir/host/share/aclocal/$macro.m4" || { echo "Missing $macro.m4"; return 1; }
    done
}
if ! libtool_ready; then
    compile tools/libtool/clean
    compile tools/libtool/compile
    libtool_ready
fi
compile toolchain/install
compile package/system/apk/host/compile
# Some targets sign dependency packages before the package index target runs.
(umask 077; staging_dir/host/bin/openssl ecparam -name prime256v1 -genkey -noout -out private-key.pem)
staging_dir/host/bin/openssl ec -in private-key.pem -pubout > public-key.pem
libtool_ready
compile package/feeds/packages/dawn/prepare
compile package/feeds/packages/dawn/compile
out="$root/intermediate"
mkdir -p "$out"
mapfile -t files < <(find bin/packages -name "dawn-2026.12.23~76346e5f-r${REASON}.apk" -type f)
[[ ${#files[@]} == 1 ]] || { find bin -name 'dawn*.apk'; exit 1; }
cp "${files[0]}" "$out/"
apk=staging_dir/host/bin/apk
mkdir -p tmp/dawn-keys tmp/dawn-test
cp public-key.pem tmp/dawn-keys/
cp public-key.pem "$out/builder-$REASON.pem"
"$apk" --keys-dir "$PWD/tmp/dawn-keys" verify "$out/"*.apk
"$apk" --keys-dir "$PWD/tmp/dawn-keys" extract --destination tmp/dawn-test "$out/"*.apk
binary=tmp/dawn-test/usr/sbin/dawn
strings "$binary" | grep -F "DAWN direct disassoc reason=$REASON ban_ms=0" > /dev/null
readelf -h "$binary" | grep -F AArch64
readelf -d "$binary" | awk '/NEEDED/{print $NF}' | sort > "$out/deps-$REASON"
cat "$out/deps-$REASON"
if [[ $REASON == 8 ]]; then cp -L "$apk" "$out/apk"; fi
