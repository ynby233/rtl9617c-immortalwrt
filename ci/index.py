"""Publish exactly one complete batch. Advance all update files in one commit."""
import base64
import hashlib
import json
import os
import re
import subprocess
import shutil
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

OLT_BOARDS = ('asic', 'fpga')
BOARDS = (*OLT_BOARDS, 'pt1570-h10-ct', 'tyfca1')
CHANNELS = {'Upstream': 'master', 'Personal': 'personal'}
REPO = os.getenv('GITHUB_REPOSITORY', '')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def api(path, data=None, method='POST'):
    args = ['gh','api','repos/'+REPO+'/'+path]
    if data is not None:
        args += ['-X',method,'--input','-']
    out = subprocess.check_output(args, input=json.dumps(data),text=True)
    return json.loads(out) if out else None


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def board_name(device):
    if device == 'tyfca1':
        return 'tianyi,tyfca1-2p5g'
    if device == 'pt1570-h10-ct':
        return 'youhua,pt1570-h10-ct-2p5g'
    require(device in OLT_BOARDS, 'Unknown board: ' + device)
    return 'tianyi,tyfza1-4ge' + ('-asic' if device == 'asic' else '')


def filename(tag, channel, device):
    if device == 'tyfca1':
        return f'TYFCA1-2.5G-{tag}-{channel}.itb'
    if device == 'pt1570-h10-ct':
        return f'PT1570-H10-CT-2.5G-{tag}-{channel}.itb'
    return f'TYFZA1-4GE-{tag}-{channel}-{device.upper()}.itb'


def prepare(folder, tag, plans):
    require(set(plans)==set(CHANNELS), 'Both channels required')
    for key in ('feeds','components','baseline_wfo','wfo','fttr','packages','fingerprint','ci'):
        require(plans['Upstream'][key]==plans['Personal'][key], 'Mismatched '+key)
    for key,path in [('wfo','rtl9617c-wfo'),('fttr','openwrt-fttr')]:
        require(plans['Upstream'][key]==plans['Upstream']['components'][path]['sha'],'Wrong '+key+' revision')
    require(re.fullmatch('[0-9]{8}-[0-9]{4}', tag),'Bad release timestamp')
    folder.mkdir(exist_ok=True)
    prefix='RTL9617C-'+tag
    # Artifact downloads get fresh mtimes. Keep SHA256SUMS reproducible on retries.
    timestamp = datetime.strptime(tag, '%Y%m%d-%H%M').timetuple()[:6]
    def pack(archive, path, name):
        member = ZipInfo(name, timestamp)
        member.compress_type = ZIP_DEFLATED
        member.external_attr = 0o100644 << 16
        with path.open('rb') as src, archive.open(member, 'w') as dst:
            shutil.copyfileobj(src, dst)
    with ZipFile(folder/(prefix+'-Recovery.zip'),'w',ZIP_DEFLATED) as recovery, ZipFile(folder/(prefix+'-Buildinfo.zip'),'w',ZIP_DEFLATED) as info:
        for channel,branch in CHANNELS.items():
            for device in BOARDS:
                src=Path('artifacts')/f'result-{channel}-{device}'
                lock=json.loads((src/'lock.json').read_text())
                require(lock==plans[channel] and lock['tag']==tag and lock['branch']==branch and lock['config']==channel.lower(),'Wrong build lock')
                subprocess.run(['sha256sum','--quiet','-c','SHA256SUMS'],cwd=src,check=True)
                name=filename(tag,channel,device)
                image=src/name
                raw=image.read_bytes()
                require(raw[:4]==bytes.fromhex('d00dfeed') and board_name(device).encode() in raw[-4096:],'Missing FIT board metadata')
                require(1048576 < len(raw) <= 134217728,'Invalid size')
                manifest=next(src.glob('*.manifest')).read_text()
                config=(src/'full.config').read_text().splitlines()
                profile=board_name(device).replace(',','_').replace('-','_')
                if 'CONFIG_TARGET_MULTI_PROFILE=y' in config:
                    require('CONFIG_TARGET_PER_DEVICE_ROOTFS=y' in config and
                            f'CONFIG_TARGET_DEVICE_taurus_generic_DEVICE_{profile}=y' in config,
                            'Missing isolated Taurus profile: '+device)
                    profiles = json.loads((src/'profiles.json').read_text())['profiles']
                    require(set(profiles)=={profile} and profiles[profile]['supported_devices']==[board_name(device)],
                            'Wrong image metadata: '+device)
                    if channel=='Personal':
                        require((src/'tyf-build').read_text().split()[0]==device,'Wrong OTA board')
                else:
                    require(f'CONFIG_TARGET_taurus_generic_DEVICE_{profile}=y' in config,'Wrong Taurus profile: '+device)
                modules=(src/'submodules.txt').read_text()
                for path,part in lock['components'].items():
                    require(f"{part['sha']} {path} " in modules, 'Incorrect submodule '+part['url'])
                if device not in OLT_BOARDS:
                    require('kmod-tyfza1-cane-fpga ' not in manifest and 'openwrt-fttr ' not in manifest,'Unexpected OLT on '+device)
                    if device=='tyfca1':
                        require('rtl9617c-pon-control ' in manifest and 'kmod-rtl9617c-fxs ' not in manifest,'Invalid TYFCA1 packages')
                elif channel=='Personal':
                    require('openwrt-fttr ' in manifest and 'kmod-tyfza1-cane-fpga ' in manifest,'Missing FTTR')
                    status=(src/'patches/status.txt').read_text()
                    require(re.search(r'^(personal|upstream) 021-umm1001m-dba\.patch$',status,re.M),'Missing DBA patch status')
                require(('luci-app-tyf-update ' in manifest)==(channel=='Personal'),'OTA selection mismatch')
                if channel=='Personal':
                    require('luci-theme-argon ' in manifest,'Missing Argon')
                    if 'CONFIG_PACKAGE_usteer=m' in config:
                        feed = src / 'usteer'
                        require((feed / 'packages.adb').stat().st_size > 0, 'Missing local APK index')
                        for package in ('usteer', 'luci-app-usteer', 'luci-i18n-usteer-zh-cn'):
                            require(len(list(feed.glob(package + '-[0-9]*.apk'))) == 1 and
                                    not re.search('^' + package + ' ', manifest, re.M), 'Expected optional ' + package)
                rescue=src/(image.stem+'-Recovery.itb')
                require(rescue.read_bytes()[:4]==bytes.fromhex('d00dfeed'),'Invalid recovery')
                (folder/name).write_bytes(raw)
                pack(recovery,rescue,rescue.name)
                for p in sorted(src.rglob('*')):
                    if p.is_file() and p.suffix!='.itb':
                        pack(info,p,f'{channel}/{device}/'+p.relative_to(src).as_posix())
    assets=sorted(folder.glob('*.itb'))+sorted(folder.glob('*.zip'))
    require(len(assets)==len(BOARDS)*len(CHANNELS)+2,'Unexpected asset set')
    (folder/'SHA256SUMS').write_text(''.join(f'{sha(p)}  {p.name}\n' for p in assets))
    return assets+[folder/'SHA256SUMS']


def entry(tag, device, assets, path, run, attempt):
    name=filename(tag,'Personal',device)
    f=path/name
    item=assets[name]
    require(item['digest']=='sha256:'+sha(f) and item['size']==f.stat().st_size,'Personal digest mismatch')
    # The old client validates tag and downloads via asset. New clients use
    # release_tag + filename and can fall back to the actual download URL.
    return dict(repo=REPO,channel='personal',device=device,board=board_name(device),
                tag='tyf-personal-both-image-'+tag if device in OLT_BOARDS else tag,release_tag=tag,filename=name,
                asset=item['id'],sha256=sha(f),size=item['size'],run=run,attempt=attempt)


def release_target(plans):
    # master mirrors the compiled source without the upstream release workflow.
    upstream=plans['Upstream']['source']
    target=plans['Upstream'].get('mirror') or api('git/ref/heads/master')['object']['sha']
    require(re.fullmatch('[0-9a-f]{40}',target) and re.fullmatch('[0-9a-f]{40}',upstream),'Invalid release source')
    delta=api(f'compare/{upstream}...{target}')
    require(not delta['behind_by'] and len(delta['files']) < 300 and all(
        f['status']=='removed' and f['filename'].startswith('.github/workflows/')
        for f in delta['files']), 'Mirror differs from compiled source outside upstream workflows')
    return target


def publish(tag, plans, run, attempt):
    folder=Path('public')
    files=prepare(folder,tag,plans)
    target=release_target(plans)
    stamp=datetime.strptime(tag,'%Y%m%d-%H%M')
    title='TYFZA1 4GE + PT1570-H10-CT 2.5G + TYFCA1 2.5G · '+stamp.strftime('%Y-%m-%d')
    parent=api('git/ref/heads/updates')['object']['sha']
    tree=api('git/commits/'+parent)['tree']['sha']
    entries={x['path'] for x in api('git/trees/'+tree)['tree']}
    def read(name):
        return json.loads(base64.b64decode(api(f'contents/{name}?ref={parent}')['content']))
    previous=read('batch.json') if 'batch.json' in entries else {}
    if previous.get('tag')==tag and previous.get('run')==run:
        print('Already published');return
    require(previous.get('tag','')<tag,'Refusing timestamp collision or rollback')
    for d in BOARDS:
        if d+'.json' in entries:
            require(read(d+'.json')['run']<run,'Refusing OTA rollback')
    assets_url=f'https://github.com/{REPO}/releases/download/{tag}/'
    notes=['本批固件面向 Taurus 平台。升级前请核对板型并备份配置。友华仅限电信 CT 2.5G 版。本批镜像未经实机验证。',
           'TYFCA1 2.5G 保留 GPON ONU 功能，默认光口为 WAN。用作 FTTR 从机需另配桥接。原厂系统勿直接写入升级镜像。',
           '','| 版本 | TYFZA1 ASIC | TYFZA1 FPGA | PT1570-H10-CT | TYFCA1 2.5G |','|---|---|---|---|---|']
    for channel in CHANNELS:
        links=[f'[下载]({assets_url}{filename(tag,channel,d)})' for d in BOARDS]
        notes.append('| '+' | '.join(['上游原版' if channel=='Upstream' else '个人自用版']+links)+' |')
    notes+=['','自用版包含 Argon、手动确认的在线更新和诊断工具。恢复镜像单独存于 Recovery.zip，勿作为常规升级文件写入。','']
    if Path('artifacts/result-Personal-asic/usteer/packages.adb').is_file():
        notes+=['自用版提供同批签名的 Usteer 离线软件源。可在系统 → 软件包中搜索 usteer，按需安装或移除服务、界面和中文包。保留配置升级时，原已启用的服务会随配置恢复。','']
    status=Path('artifacts/result-Personal-asic/patches/status.txt')
    if status.exists():
        for line in status.read_text().splitlines():
            kind,name=line.split()
            text='已由上游包含' if kind=='upstream' else '自用版追加'
            number=int(name.split('-')[0])
            if '-umm1001m-' in name:
                link=f'[FTTR #{number}](https://github.com/LazuliKao/openwrt-fttr/pull/{number})（TYFZA1 自用 ASIC 和 FPGA）'
            else:
                link=f'[WFO #{number}](https://github.com/crysister/rtl9617c-wfo/pull/{number})'
            notes.append(f'- {text} {link} · {name}')
    if previous.get('upstream') and previous['upstream']!=plans['Upstream']['source']:
        changes=api('compare/'+previous['upstream']+'...'+plans['Upstream']['source'])
        notes+=['','本期上游变更','']+['- '+c['commit']['message'].splitlines()[0] for c in changes['commits'][-12:]]
    notes+=['','<details><summary>构建记录</summary>','']
    notes+=[f"- {k} `{v['source']}`" for k,v in plans.items()]
    notes.append(f'- 发布标签对应的源码镜像 `{target}`')
    for path in ('rtl9617c-wfo','openwrt-fttr'):
        component=plans['Upstream']['components'][path]
        notes.append(f"- [{path}]("+component['url'].removesuffix('.git')+'/commit/'+component['sha']+')')
    notes+=[f'- [构建任务](https://github.com/{REPO}/actions/runs/{run})','','</details>']
    Path('notes.md').write_text('\n'.join(notes))
    releases=api('releases?per_page=50')
    old=next((r for r in releases if r['tag_name']==tag),None)
    if old is None:
        require(not api('git/matching-refs/tags/'+tag), 'Existing tag without a matching release')
        subprocess.run(['gh','release','create',tag,*map(str,files),'-R',REPO,'--draft','--target',target,'--title',title,'--notes-file','notes.md'],check=True)
        old=next(r for r in api('releases?per_page=50') if r['tag_name']==tag)
    else:
        require(f'/actions/runs/{run})' in old['body'] and old['target_commitish']==target,'Tag owned by another run or source')
        if old['draft']:
            subprocess.run(['gh','release','upload',tag,*map(str,files),'-R',REPO,'--clobber'],check=True)
    release=api('releases/'+str(old['id']))
    assets={a['name']:a for a in release['assets']}
    require(set(assets)=={p.name for p in files},'Unexpected asset set on GitHub')
    for p in files:
        a=assets[p.name]
        require(a['state']=='uploaded' and a['digest']=='sha256:'+sha(p),'Upload failed: '+p.name)
    if release['draft']:
        release=api('releases/'+str(old['id']),dict(draft=False,make_latest='true'),'PATCH')
    require(not release['draft'] and not release['prerelease'],'Not a stable release')
    docs={d+'.json':entry(tag,d,assets,folder,run,attempt) for d in BOARDS}
    docs['batch.json']=dict(tag=tag,run=run,upstream=plans['Upstream']['source'],fingerprint=plans['Personal']['fingerprint'])
    changed=[dict(path=f,mode='100644',type='blob',content=json.dumps(doc,indent=2)+'\n') for f,doc in docs.items()]
    out=api('git/trees',dict(base_tree=tree,tree=changed))
    commit=api('git/commits',dict(tree=out['sha'],parents=[parent],message='OTA '+tag))
    api('git/refs/heads/updates',dict(sha=commit['sha'],force=False),'PATCH')
    print(release['html_url'])
    # Only prune batches from this workflow; leave manual and foreign tags alone.
    regular=[r for r in api('releases?per_page=60') if re.fullmatch('[0-9]{8}-[0-9]{4}',r['tag_name']) and not r['draft'] and not r['prerelease'] and r['name'].startswith(('TYFZA1 4GE · ','TYFZA1 4GE + PT1570-H10-CT 2.5G · ','TYFZA1 4GE + PT1570-H10-CT 2.5G + TYFCA1 2.5G · ')) and f'github.com/{REPO}/actions/runs/' in r['body']]
    for r in sorted(regular,key=lambda i:i['tag_name'],reverse=True)[12:]:
        subprocess.run(['gh','release','delete',r['tag_name'],'-R',REPO,'--cleanup-tag','--yes'],check=True)


if __name__=='__main__':
    publish(os.environ['TAG'], json.loads(os.environ['PLANS']),
            int(os.environ['GITHUB_RUN_ID']), int(os.environ['GITHUB_RUN_ATTEMPT']))
