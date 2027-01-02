"""Resolve the matrix once, including all floating feed refs."""
import base64
import configparser
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from index import BOARDS, CHANNELS, OLT_BOARDS


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', 'repos/' + path]))


def plan(env):
    src, dev, kind = env['SOURCE'], env['DEVICE'], env['MODE']
    repo = env['GITHUB_REPOSITORY']
    revision = env.get('REV', '')
    batch = src == 'release'
    if not re.fullmatch(r'release|master|personal|(?:experimental|fix)/[A-Za-z0-9_-]+|wfo/experimental/[A-Za-z0-9_-]+', src):
        raise ValueError('Invalid source')
    if dev not in (*BOARDS,'both','all') or kind not in ('image','wifi','wfo','pe','fttr'):
        raise ValueError('Invalid target')
    if dev == 'all' and (src not in ('personal','master') or kind != 'image' or revision):
        raise ValueError('all requires a current personal or master image build')
    if kind == 'fttr' and (dev not in (*OLT_BOARDS,'both') or src.startswith('wfo/')):
        raise ValueError('FTTR requires a TYFZA1 firmware source')
    if batch and (dev != 'both' or kind != 'image' or revision):
        raise ValueError('A release requires all boards, mode=image and no revision override')
    if revision and not re.fullmatch('[a-f0-9]{40}', revision):
        raise ValueError('Use a full revision hash')
    run = api(f"{repo}/actions/runs/{env['GITHUB_RUN_ID']}")
    created = datetime.fromisoformat(run['created_at'].replace('Z','+00:00')).astimezone(timezone(timedelta(hours=8)))
    stamp = created.strftime('%Y%m%d-%H%M')
    tag = stamp
    targets = BOARDS if batch or dev == 'all' else OLT_BOARDS if dev == 'both' else [dev]
    wfo_only = src.startswith('wfo/')
    channels = ['master','personal'] if batch else ['master' if wfo_only else src]
    refs = {k:api(f'{repo}/commits/{revision or k}')['sha'] for k in channels}
    if not revision and (batch or src in ('master','personal')):
        upstream = api('crysister/rtl9617c-immortalwrt/git/ref/heads/master')['object']['sha']
        if 'master' in refs:
            refs['master'] = upstream
        if 'personal' in refs and api(f"{repo}/compare/{upstream}...{refs['personal']}")['behind_by']:
            raise ValueError('Upstream moved or personal merge incomplete, retry with fresh sources')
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
        lock[name]=[url,ref if op=='^' else api(f'{project}/commits/{ref}')['sha']]
    key=src.replace('/','-')
    file=Path('ci/pins')/(key+'.json')
    pins={}
    if not batch and file.exists():
        pins=json.loads(file.read_text())
        if pins['source']!=refs[src]:
            raise ValueError('Frozen experiment moved')
        for name,pin in pins['feeds'].items():lock[name][1]=pin
    packages_repo='crysister/rtl9617c-packages'
    package_rev=lock['rtl9617c'][1]
    tree=api(f'{packages_repo}/git/trees/{package_rev}')['tree']
    links={i['path']:i['sha'] for i in tree if i['type']=='commit'}
    modules=configparser.ConfigParser(interpolation=None)
    modules.read_string(base64.b64decode(api(f'{packages_repo}/contents/.gitmodules?ref={package_rev}')['content']).decode())
    components={}
    for section in modules.sections():
        item=modules[section]
        path,url,branch=item['path'],item['url'],item['branch']
        project=re.fullmatch(r'https://github.com/([\w.-]+/[\w.-]+)\.git',url)
        if not project or not re.fullmatch(r'[A-Za-z0-9_-]+',path) or not re.fullmatch(r'[\w./-]+',branch):
            raise ValueError('Review component '+path)
        sha=links[path] if pins else api(project[1]+'/git/ref/heads/'+branch)['object']['sha']
        components[path]=dict(url=url,baseline=links[path],sha=sha)
    if set(links)!=set(components):
        raise ValueError('Untracked submodule')
    radio=components['rtl9617c-wfo']
    if wfo_only:
        radio['url']='https://github.com/ynby233/rtl9617c-wfo.git'
        radio['sha']=api('ynby233/rtl9617c-wfo/git/ref/heads/'+src[4:])['object']['sha']
    elif 'wfo' in pins:
        radio['sha']=pins['wfo']
    fttr=components['openwrt-fttr']['sha']
    spec=dict(feeds=lock,components=components,wfo=radio['sha'],baseline_wfo=radio['baseline'],fttr=fttr,packages=packages_repo)
    if batch:
        spec['mirror'] = api(f'{repo}/git/ref/heads/master')['object']['sha']
    hashes=[*refs.values(),*[v[1] for v in lock.values()],*[v['sha'] for v in components.values()]]
    if not all(re.fullmatch('[a-f0-9]{40}',s) for s in hashes):
        raise ValueError('Invalid lock')
    digest=hashlib.sha256(json.dumps([refs,spec],sort_keys=True).encode())
    for file in ['ci/common.config','ci/build.sh','ci/usteer-feed.sh','ci/profiles.py','ci/cache.sh','ci/apply-wfo.sh','ci/plan.py','ci/index.py']:
        digest.update(Path(file).read_bytes())
    ident=digest.hexdigest()
    skip=False
    if batch:
        existing=api(f'{repo}/git/trees/updates')['tree']
        if any(i['path']=='batch.json' for i in existing):
            previous=json.loads(base64.b64decode(api(f'{repo}/contents/batch.json?ref=updates')['content']))
            if previous['fingerprint']==ident and env['GITHUB_EVENT_NAME']=='schedule':
                releases=api(f'{repo}/releases?per_page=30')
                skip=any(r['tag_name']==previous['tag'] and not r['draft'] and not r['prerelease'] and len([a for a in r['assets'] if a['state']=='uploaded' and a['name'].endswith('.itb')])==len(BOARDS)*len(CHANNELS) for r in releases)
    plans={}; matrix=[]
    for branch,sha in refs.items():
        channel='Experiment' if wfo_only else 'Personal' if branch=='personal' else 'Upstream' if branch=='master' else 'Experiment'
        plans[channel]=dict(spec,source=sha,branch=src if wfo_only else branch,config=channel.lower(),tag=tag,ci=env['GITHUB_SHA'],fingerprint=ident)
        if kind == 'image' and len(targets) > 1 and channel in ('Personal', 'Upstream') and not revision:
            matrix.append(dict(device='all' if batch else dev,channel=channel,sha=sha))
        else:
            for b in targets:matrix.append(dict(device=b,channel=channel,sha=sha))
    return dict(plans=plans,matrix=matrix,tag=tag,skip=skip,key=key)


if __name__=='__main__':
    result=plan(os.environ)
    with open(os.environ['GITHUB_OUTPUT'],'a') as stream:
        for k,v in result.items():
            print(k+'='+(v if isinstance(v,str) else json.dumps(v,separators=(',',':'))),file=stream)
    print(json.dumps(result,indent=2))
