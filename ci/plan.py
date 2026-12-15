import base64
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path


def api(path):
    return json.loads(subprocess.check_output(['gh', 'api', 'repos/' + path]))


def plan():
    env = os.environ
    lab = env['SOURCE']
    dev = env['DEVICE']
    repo = env['GITHUB_REPOSITORY']
    if not re.fullmatch(r'(master|personal|experimental/[A-Za-z0-9_-]+|fix/[A-Za-z0-9_/-]+)', lab):
        raise ValueError('Invalid source branch')
    if dev not in ('asic', 'fpga', 'both') or env['MODE'] not in ('image', 'wfo', 'pe'):
        raise ValueError('Invalid target')
    commit = env.get('REV') or lab
    if commit != lab and not re.fullmatch('[a-f0-9]{40}', commit):
        raise ValueError('Specify a full SHA')
    sha = api(f'{repo}/commits/{commit}')['sha']
    tree = api(f'{repo}/contents/feeds.conf.default?ref={sha}')
    raw = base64.b64decode(tree['content']).decode()
    lock = {}
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        method, name, spec = line.split()
        match = re.fullmatch(r'(https://github.com/([\w.-]+/[\w.-]+)\.git)([;^])([\w.-]+)', spec)
        if method != 'src-git' or not match:
            raise ValueError('Review new feed format: ' + name)
        url, project, op, ref = match.groups()
        pin = ref if op == '^' else api(f'{project}/commits/{ref}')['sha']
        if not re.fullmatch('[a-f0-9]{40}', pin):
            raise ValueError('Invalid feed revision')
        lock[name] = [url, pin]
    key = lab.replace('/', '-')
    file = Path('ci/pins') / (key + '.json')
    if file.exists():
        pins = json.loads(file.read_text())
        if pins['source'] != sha:
            raise ValueError('Frozen source has moved. Rebase explicitly and refresh pins.')
        for name, pin in pins['feeds'].items():
            lock[name][1] = pin
    sub = api('crysister/rtl9617c-packages/contents/rtl9617c-wfo?ref=' + lock['rtl9617c'][1])
    wfo = sub['sha']
    if file.exists():
        wfo = pins.get('wfo', wfo)
    cfg = 'personal' if lab == 'personal' else 'upstream'
    spec = dict(source=sha, feeds=lock, wfo=wfo, baseline_wfo=sub['sha'], config=cfg)
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode())
    for path in ['ci/common.config', 'ci/build.sh']:
        digest.update(Path(path).read_bytes())
    ident = digest.hexdigest()[:16]
    kind = env['MODE']
    tag = f'tyf-{key}-{dev}-{kind}-{ident}'
    weekly = env['GITHUB_EVENT_NAME'] == 'schedule'
    skip = False
    if weekly:
        tags = api(f'{repo}/git/matching-refs/tags/{tag}')
        # A manual publication of the same content also satisfies a scheduled run.
        # Require published artifacts, not just a tag left by an interrupted release.
        for t in tags:
            candidate = t['ref'].removeprefix('refs/tags/')
            if not (candidate == tag or candidate.startswith(tag + '-')):
                continue
            try:
                release = api(f'{repo}/releases/tags/{candidate}')
            except subprocess.CalledProcessError:
                continue
            images = {a['name'] for a in release['assets'] if a['state'] == 'uploaded'}
            if not release['draft'] and all(f'tyfza1-4ge-{b}-sysupgrade.itb' in images for b in ('asic', 'fpga')):
                skip = True
                break
    if not weekly or not skip:
        tag += '-' + env['GITHUB_RUN_ID'] + '-' + env['GITHUB_RUN_ATTEMPT']
    targets = ['asic', 'fpga'] if dev == 'both' else [dev]
    plan = dict(spec, branch=lab, tag=tag, ci=env['GITHUB_SHA'], fingerprint=ident)
    with open(env['GITHUB_OUTPUT'], 'a') as stream:
        for name, value in dict(plan=plan, matrix=targets, skip=skip, tag=tag, sha=sha, key=key).items():
            text = value if isinstance(value, str) else json.dumps(value, separators=(',', ':'))
            print(name + '=' + text, file=stream)
    print(json.dumps(plan, indent=2))


if __name__ == '__main__':
    plan()
