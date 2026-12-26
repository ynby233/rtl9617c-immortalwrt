"""Publish exactly one complete batch. Advance all update files in one commit."""
import base64
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

BOARDS = ('asic', 'fpga', 'pt1570-h10-ct')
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
    if device == 'pt1570-h10-ct':
        return 'youhua,pt1570-h10-ct-2p5g'
    return 'tianyi,tyfza1-4ge' + ('-asic' if device == 'asic' else '')


def filename(tag, channel, device):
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
                require(f'CONFIG_TARGET_taurus_generic_DEVICE_{profile}=y' in config,'Wrong Taurus profile: '+device)
                modules=(src/'submodules.txt').read_text()
                for path,part in lock['components'].items():
                    require(f"{part['sha']} {path} " in modules, 'Incorrect submodule '+part['url'])
                if device=='pt1570-h10-ct':
                    require('kmod-tyfza1-cane-fpga ' not in manifest and 'openwrt-fttr ' not in manifest,'Unexpected FTTR on Youhua')
                elif channel=='Personal':
                    require('openwrt-fttr ' in manifest and 'kmod-tyfza1-cane-fpga ' in manifest,'Missing FTTR')
                    status=(src/'patches/status.txt').read_text()
                    require(re.search(r'^(personal|upstream) 021-umm1001m-dba\.patch$',status,re.M),'Missing DBA patch status')
                require(('luci-app-tyf-update ' in manifest)==(channel=='Personal'),'OTA selection mismatch')
                if channel=='Personal':
                    require('luci-theme-argon ' in manifest,'Missing Argon')
                rescue=src/(image.stem+'-Recovery.itb')
                require(rescue.read_bytes()[:4]==bytes.fromhex('d00dfeed'),'Invalid recovery')
                (folder/name).write_bytes(raw)
                recovery.write(rescue,rescue.name)
                for p in sorted(src.rglob('*')):
                    if p.is_file() and p.suffix!='.itb':
                        info.write(p,f'{channel}/{device}/'+p.relative_to(src).as_posix())
    assets=sorted(folder.glob('*.itb'))+sorted(folder.glob('*.zip'))
    require(len(assets)==8,'Unexpected asset set')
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
                tag=tag if device=='pt1570-h10-ct' else 'tyf-personal-both-image-'+tag,release_tag=tag,filename=name,
                asset=item['id'],sha256=sha(f),size=item['size'],run=run,attempt=attempt)


def publish():
    tag=os.environ['TAG']
    plans=json.loads(os.environ['PLANS'])
    folder=Path('public')
    files=prepare(folder,tag,plans)
    run=int(os.environ['GITHUB_RUN_ID'])
    attempt=int(os.environ['GITHUB_RUN_ATTEMPT'])
    stamp=datetime.strptime(tag,'%Y%m%d-%H%M')
    title='TYFZA1 4GE + PT1570-H10-CT 2.5G · '+stamp.strftime('%Y-%m-%d')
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
    notes=['本批固件面向 Taurus 平台。升级前请核对板型并备份配置。友华仅限电信 CT 2.5G 版。本批镜像未经实机验证。','','| 版本 | TYFZA1 ASIC | TYFZA1 FPGA | PT1570-H10-CT |','|---|---|---|---|']
    for channel in CHANNELS:
        links=[f'[下载]({assets_url}{filename(tag,channel,d)})' for d in BOARDS]
        notes.append('| '+' | '.join(['上游原版' if channel=='Upstream' else '个人自用版']+links)+' |')
    notes+=['','自用版包含 Argon、手动确认的在线更新和诊断工具。恢复镜像单独存于 Recovery.zip，勿作为常规升级文件写入。','']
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
    for path in ('rtl9617c-wfo','openwrt-fttr'):
        component=plans['Upstream']['components'][path]
        notes.append(f"- [{path}]("+component['url'].removesuffix('.git')+'/commit/'+component['sha']+')')
    notes+=[f'- [构建任务](https://github.com/{REPO}/actions/runs/{run})','','</details>']
    Path('notes.md').write_text('\n'.join(notes))
    releases=api('releases?per_page=50')
    old=next((r for r in releases if r['tag_name']==tag),None)
    if old is None:
        subprocess.run(['gh','release','create',tag,*map(str,files),'-R',REPO,'--draft','--target',plans['Upstream']['source'],'--title',title,'--notes-file','notes.md'],check=True)
        old=next(r for r in api('releases?per_page=50') if r['tag_name']==tag)
    else:
        require('/actions/runs/'+str(run) in old['body'],'Tag owned by another run')
        if old['draft']:
            subprocess.run(['gh','release','upload',tag,*map(str,files),'-R',REPO,'--clobber'],check=True)
    release=api('releases/'+str(old['id']))
    assets={a['name']:a for a in release['assets']}
    require(set(assets)=={p.name for p in files},'Unexpected asset set on GitHub')
    for p in files:
        a=assets[p.name]
        if p.suffix=='.zip' and not release['draft']:
            continue # regenerated ZIP timestamps can differ on an index-only retry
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
    regular=[r for r in api('releases?per_page=60') if re.fullmatch('[0-9]{8}-[0-9]{4}',r['tag_name']) and not r['draft'] and not r['prerelease'] and r['name'].startswith(('TYFZA1 4GE · ','TYFZA1 4GE + PT1570-H10-CT 2.5G · ')) and f'github.com/{REPO}/actions/runs/' in r['body']]
    for r in sorted(regular,key=lambda i:i['tag_name'],reverse=True)[12:]:
        subprocess.run(['gh','release','delete',r['tag_name'],'-R',REPO,'--cleanup-tag','--yes'],check=True)


if __name__=='__main__':
    publish()
