"""Build several Taurus images in one tree, preserving one artifact per board."""
import json
import os
from pathlib import Path
import shutil
import sys

from index import BOARDS, OLT_BOARDS, board_name, filename, require, sha

FTTR = {'openwrt-fttr', 'kmod-tyfza1-cane-fpga', 'luci-app-fttr', 'luci-i18n-fttr-zh-cn'}
FXS = {'luci-app-rtl9617c-fxs', 'luci-i18n-rtl9617c-fxs-zh-cn'}
CONFIG = Path('.config')
IMAGES = Path('bin/targets/taurus/generic')


def profile(device):
    return board_name(device).replace(',', '_').replace('-', '_')


def settings(devices):
    yield 'CONFIG_TARGET_MULTI_PROFILE=y'
    yield 'CONFIG_TARGET_PER_DEVICE_ROOTFS=y'
    yield '# CONFIG_TARGET_ALL_PROFILES is not set'
    for device in devices:
        key = 'taurus_generic_DEVICE_' + profile(device)
        # @ tags are part of the rootfs ID but are filtered out before apk add.
        packages = ['@tyf-' + device]
        if device in OLT_BOARDS:
            packages.extend(sorted(FTTR))
        if device != 'tyfca1':
            packages.extend(sorted(FXS))
        yield f'CONFIG_TARGET_DEVICE_{key}=y'
        yield f'CONFIG_TARGET_DEVICE_PACKAGES_{key}="{" ".join(packages)}"'
    for package in sorted(FTTR | FXS):
        yield f'CONFIG_PACKAGE_{package}=m'


def configure(devices, personal):
    lines = [line for line in CONFIG.read_text().splitlines()
             if line.split('=')[0].removeprefix('CONFIG_PACKAGE_') not in FTTR | FXS]
    CONFIG.write_text('\n'.join([*lines, *settings(devices)]) + '\n')
    mk = Path('include/image.mk')
    text = mk.read_text()
    anchor = '\t$(call prepare_rootfs,$(mkfs_cur_target_dir),$(TOPDIR)/files)'
    require(text.count(anchor) == 1 and 'mkfs_packages = $(filter-out @%' in text,
            'Review upstream per-device rootfs preparation')
    # Apply the ID to the common input of both initramfs and squashfs. Do not
    # use the top-level manifest: that one describes TARGET_DIR_ORIG only.
    hook = ['tyf_device = $(patsubst @tyf-%,%,$(filter @tyf-%,$(PACKAGES_$*)))', '',
            'target-dir-%: FORCE']
    require(text.count('target-dir-%: FORCE') == 1, 'Missing target-dir rule')
    text = text.replace('target-dir-%: FORCE', '\n'.join(hook))
    commands = ['\tmkdir -p $(BIN_DIR)', '\ttest "$(words $(tyf_device))" = 1']
    if personal:
        run = int(os.environ['GITHUB_RUN_ID'])
        attempt = int(os.environ['GITHUB_RUN_ATTEMPT'])
        commands.extend([f'\techo "$(tyf_device) {run} {attempt}" > $(mkfs_cur_target_dir)/etc/tyf-build',
                         '\tcp $(mkfs_cur_target_dir)/etc/tyf-build $(BIN_DIR)/$(tyf_device).tyf-build'])
    commands.append(anchor)
    if personal:
        commands.append('\tcmp $(mkfs_cur_target_dir)/etc/tyf-build $(BIN_DIR)/$(tyf_device).tyf-build')
    commands.extend([
                     '\t$(call apk,$(mkfs_cur_target_dir)) list --quiet --manifest --no-network --repositories-file /dev/null > $(KDIR)/tyf-$*.list',
                     "\tsort $(KDIR)/tyf-$*.list | sed 's/ / - /' > $(BIN_DIR)/$(tyf_device).manifest"])
    mk.write_text(text.replace(anchor, '\n'.join(commands)))


def check(devices, required):
    config = set(CONFIG.read_text().splitlines())
    missing = set(settings(devices)) - config
    require(not missing, 'Invalid multi-device config: ' + str(sorted(missing)))
    require('CONFIG_USE_APK=y' in config, 'Requires APK rootfs')
    for pkg in required:
        require(any(f'CONFIG_PACKAGE_{pkg}={level}' in config for level in ('m', 'y')),
                'Missing package: ' + pkg)


def collect(devices, personal, required):
    out = Path(os.environ['GITHUB_WORKSPACE']) / 'out'
    common = out / os.environ['DEVICE']
    channel = os.environ['CHANNEL']
    tag = os.environ['TYF_STAMP']
    info = json.loads((IMAGES / 'profiles.json').read_text())
    profiles = info.pop('profiles')
    require(set(profiles) == {profile(d) for d in devices}, 'Wrong profile set')
    for device in devices:
        key = profile(device)
        item = profiles[key]
        require(item['supported_devices'] == [board_name(device)], 'Wrong board: ' + key)
        olt = device in OLT_BOARDS
        manifest = IMAGES / (device + '.manifest')
        installed = {line.split()[0] for line in manifest.read_text().splitlines() if line.strip()}
        expected = (set(required) - FTTR) | (FTTR if olt else set())
        if device == 'tyfca1':
            expected.update({'rtl9617c-pon-control', 'rtl9617c-pe-offload', 'kmod-rtw89-8852ce', 'kmod-rtw89-8192xbe'})
            require(not (installed & (FXS | {'kmod-rtl9617c-fxs', 'rtl9617c-fxs-tools'})), 'Unexpected FXS on TYFCA1')
        else:
            expected.update(FXS)
        require(expected <= installed, f'{device} missing {expected - installed}')
        require(olt or not (installed & FTTR), 'Unexpected OLT on ' + device)
        require(('luci-app-tyf-update' in installed) == personal, 'Wrong OTA package')
        if device == 'fpga':
            require('squashfs-tools-unsquashfs' in installed, 'Missing FPGA extraction tool')
        dest = out / device
        shutil.copytree(common, dest, dirs_exist_ok=True, ignore=None if olt else shutil.ignore_patterns('patches'))
        if personal:
            marker = IMAGES / (device + '.tyf-build')
            require(marker.read_text().split() == [device, os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']], 'Incorrect OTA identity')
            shutil.copyfile(marker, dest / 'tyf-build')
        name = filename(tag, channel, device)
        for suffix, final in [('squashfs-sysupgrade.itb', name),
                              ('initramfs-recovery.itb', name[:-4] + '-Recovery.itb')]:
            src = IMAGES / (item['image_prefix'] + '-' + suffix)
            require(item['image_prefix'].endswith('-' + key), 'Invalid profile prefix')
            matches = [img for img in item['images'] if img['name'] == src.name]
            require(len(matches) == 1 and sha(src) == matches[0]['sha256'], 'Bad image: ' + src.name)
            shutil.copyfile(src, dest / final)
        shutil.copyfile(manifest, dest / (item['image_prefix'] + '.manifest'))
        for path in IMAGES.glob('*.buildinfo'):
            shutil.copy(path, dest)
        (dest / 'profiles.json').write_text(json.dumps(dict(info, profiles={key: item}), indent=2) + '\n')


if __name__ == '__main__':
    devices = BOARDS if os.environ['DEVICE'] == 'all' else OLT_BOARDS
    personal = os.environ['CHANNEL'] == 'Personal'
    if sys.argv[1] == 'configure':
        configure(devices, personal)
    elif sys.argv[1] == 'check':
        check(devices, sys.argv[2:])
    elif sys.argv[1] == 'collect':
        collect(devices, personal, sys.argv[2:])
    else:
        raise SystemExit('Unknown profile operation')
