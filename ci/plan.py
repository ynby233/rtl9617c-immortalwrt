"""Resolve the matrix once, including all floating feed refs."""
import base64
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', 'repos/' + path]))


def plan(env):
    src, dev, kind = env['SOURCE'], env['DEVICE'], env['MODE']
    repo = env['GITHUB_REPOSITORY']
    revision = env.get('REV', '')
    batch = src == 'release'
    if not re.fullmatch(r'release|master|personal|(?:experimental|fix)/[A-Za-z0-9_-]+|wfo/experimental/[A-Za-z0-9_-]+', src):
        raise ValueError('Invalid source')
    if dev not in ('asic','fpga','pt1570-h10-ct','both') or kind not in ('image','wfo','pe'):
        raise ValueError('Invalid target')
    if batch and (dev != 'both' or kind != 'image' or revision):
        raise ValueError('A release requires both boards, mode=image and no revision override')
    if revision and not re.fullmatch('[a-f0-9]{40}', revision):
        raise ValueError('Use a full revision hash')
    run = api(f"{repo}/actions/runs/{env['GITHUB_RUN_ID']}")
    created = datetime.fromisoformat(run['created_at'].replace('Z','+00:00')).astimezone(timezone(timedelta(hours=8)))
    stamp = created.strftime('%Y%m%d-%H%M')
    tag = stamp
    targets = ['asic','fpga'] if dev == 'both' else [dev]
    if dev == 'pt1570-h10-ct' and (batch or kind != 'image' or src not in ('master','personal')):
        raise ValueError('PT1570 is artifact-only until first hardware validation')
    wfo_only = src.startswith('wfo/')
    channels = ['master','personal'] if batch else ['master' if wfo_only else src]
    refs = {k:api(f'{repo}/commits/{revision or k}')['sha'] for k in channels}
    if batch and api(f"{repo}/compare/{refs['master']}...{refs['personal']}")['behind_by']:
        raise ValueError('Sync personal with master first')
    lock = {}
    raw = None
    for sha in refs.values():
        content = base64.b64decode(api(f'{repo}/contents/feeds.conf.default?ref={sha}')['content']).decode()
        if raw is not None and raw != content:
            raise ValueError('Source branches disagree on feeds')
        raw = content
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        method,name,spec=line.split()
        match=re.fullmatch(r'(https://github.com/([\w.-]+/[\w.-]+)\.git)([;^])([\w.-]+)',spec)
        if method!='src-git' or not match:
            raise ValueError('Review new feed format: '+name)
        url,project,op,ref=match.groups()
        # Use maintained component forks so scheduled component syncs feed the
        # same reproducible lock as the firmware source.
        fork = {'rtl9617c': 'ynby233/rtl9617c-packages',
                'rtl9617c_toys': 'ynby233/rtl9617c-toys'}.get(name)
        if fork:
            project = fork
            url = 'https://github.com/' + project + '.git'
        lock[name]=[url,ref if op=='^' else api(f'{project}/commits/{ref}')['sha']]
    key=src.replace('/','-')
    file=Path('ci/pins')/(key+'.json')
    pins={}
    if not batch and file.exists():
        pins=json.loads(file.read_text())
        if pins['source']!=refs[src]:
            raise ValueError('Frozen experiment moved')
        for name,pin in pins['feeds'].items():lock[name][1]=pin
    packages_repo='ynby233/rtl9617c-packages'
    sub=api(packages_repo+'/contents/rtl9617c-wfo?ref='+lock['rtl9617c'][1])['sha']
    wfo_latest=api('crysister/rtl9617c-wfo/git/ref/heads/main')['object']['sha']
    fttr_latest=api('LazuliKao/openwrt-fttr/git/ref/heads/main')['object']['sha']
    if wfo_only:
        # A WFO fork experiment can use the mirrored firmware without a dummy source branch.
        pins['wfo'] = api('ynby233/rtl9617c-wfo/git/ref/heads/' + src[4:])['object']['sha']
    spec=dict(feeds=lock,wfo=pins.get('wfo',wfo_latest),baseline_wfo=sub,fttr=fttr_latest,packages=packages_repo)
    if not all(re.fullmatch('[a-f0-9]{40}',s) for s in [*refs.values(),*[v[1] for v in lock.values()],sub,spec['wfo']]):
        raise ValueError('Invalid lock')
    digest=hashlib.sha256(json.dumps([refs,spec],sort_keys=True).encode())
    for file in ['ci/common.config','ci/build.sh','ci/apply-wfo.sh']:
        digest.update(Path(file).read_bytes())
    ident=digest.hexdigest()
    skip=False
    if batch:
        existing=api(f'{repo}/git/trees/updates')['tree']
        if any(i['path']=='batch.json' for i in existing):
            previous=json.loads(base64.b64decode(api(f'{repo}/contents/batch.json?ref=updates')['content']))
            if previous['fingerprint']==ident and env['GITHUB_EVENT_NAME']=='schedule':
                releases=api(f'{repo}/releases?per_page=30')
                skip=any(r['tag_name']==previous['tag'] and not r['draft'] and not r['prerelease'] and len([a for a in r['assets'] if a['state']=='uploaded' and a['name'].endswith('.itb')])==4 for r in releases)
    plans={}; matrix=[]
    for branch,sha in refs.items():
        channel='Experiment' if wfo_only else 'Personal' if branch=='personal' else 'Upstream' if branch=='master' else 'Experiment'
        plans[channel]=dict(spec,source=sha,branch=src if wfo_only else branch,config=channel.lower(),tag=tag,ci=env['GITHUB_SHA'],fingerprint=ident)
        for b in targets:matrix.append(dict(device=b,channel=channel,sha=sha))
    return dict(plans=plans,matrix=matrix,tag=tag,skip=skip,key=key)


if __name__=='__main__':
    result=plan(os.environ)
    with open(os.environ['GITHUB_OUTPUT'],'a') as stream:
        for k,v in result.items():
            print(k+'='+(v if isinstance(v,str) else json.dumps(v,separators=(',',':'))),file=stream)
    print(json.dumps(result,indent=2))
