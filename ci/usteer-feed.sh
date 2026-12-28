#!/bin/bash
# Called by package/install after merge-index, before the shared root is copied.
set -euo pipefail
cd "$1"
packages=$2
apk=$3
key=$4
repo="$PWD/files/usr/share/tyf-usteer"
etc="$PWD/files/etc"
mkdir -p "$repo" "$etc/apk/repositories.d" "$etc/uci-defaults" files/lib/upgrade/keep.d
names=(usteer luci-app-usteer luci-i18n-usteer-zh-cn)
shopt -s nullglob
for name in "${names[@]}"; do
    files=("$packages/$name"-[0-9]*.apk)
    [[ ${#files[@]} == 1 ]] || { echo "Expected one APK for $name" >&2; exit 1; }
    cp -L "${files[0]}" "$repo/"
done
(
    cd "$repo"
    "$apk" --keys-dir "$1" verify ./*.apk
    "$apk" mkndx --keys-dir "$1" --sign "$key" --output packages.adb ./*.apk
)
echo 'file:///usr/share/tyf-usteer/packages.adb' > "$etc/apk/repositories.d/tyf-usteer.list"
echo '/etc/rc.d/S50usteer' > files/lib/upgrade/keep.d/tyf-usteer
# A preserved init link means the service was enabled before sysupgrade. A clean
# flash or a previous uninstall must leave all three optional packages absent.
cat > "$etc/uci-defaults/09-tyf-usteer" <<'EOF'
#!/bin/sh
[ -L /etc/rc.d/S50usteer ] && [ -s /etc/config/usteer ] || exit 0
[ ! -x /sbin/usteerd ] || exit 0
apk --no-network --repositories-file /etc/apk/repositories.d/tyf-usteer.list add usteer luci-app-usteer luci-i18n-usteer-zh-cn
EOF
chmod 755 "$etc/uci-defaults/09-tyf-usteer"
