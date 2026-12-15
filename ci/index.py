"""Update the personal channel only after GitHub has stored both release assets."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path


def request(path, payload=None):
    args = ['gh', 'api', 'repos/' + os.environ['GITHUB_REPOSITORY'] + '/' + path]
    if payload is not None:
        args += ['-X', 'PATCH' if path == 'git/refs/heads/updates' else 'POST', '--input', '-']
    return json.loads(subprocess.check_output(args, input=json.dumps(payload), text=True))


def entry(path, device, tag, assets):
    image = path / f'tyfza1-4ge-{device}-sysupgrade.itb'
    size = image.stat().st_size
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    asset = assets[image.name]
    if not 1048576 < size <= 134217728 or asset['size'] != size or asset['digest'] != 'sha256:' + digest:
        raise ValueError('Image size or remote hash mismatch')
    return dict(channel='personal', repo=os.environ['GITHUB_REPOSITORY'], tag=tag,
                board='tianyi,tyfza1-4ge' + ('-asic' if device == 'asic' else ''),
                device=device, asset=asset['id'], run=int(os.environ['GITHUB_RUN_ID']),
                attempt=int(os.environ['GITHUB_RUN_ATTEMPT']), size=size, sha256=digest)


def publish():
    tag = os.environ['TAG']
    if not re.fullmatch(r'tyf-personal-(both|asic|fpga)-image-[0-9a-f-]+', tag):
        raise ValueError('Personal system images only')
    release = request('releases/tags/' + tag)
    if release['draft'] or release['prerelease']:
        raise ValueError('Not a published stable release')
    assets = {f['name']: f for f in release['assets']}
    targets = ['asic', 'fpga'] if '-both-' in tag else [tag.split('-')[2]]
    changes = []
    parent = request('git/ref/heads/updates')['object']['sha']
    existing = request('git/trees/' + parent)['tree']
    for board in targets:
        doc = entry(Path('public'), board, tag, assets)
        file = board + '.json'
        if any(i['path'] == file for i in existing):
            previous = json.loads(subprocess.check_output(['gh', 'api',
                'repos/' + doc['repo'] + '/contents/' + file + '?ref=' + parent,
                '-H', 'Accept: application/vnd.github.raw+json'], text=True))
            if (previous['run'], previous['attempt']) >= (doc['run'], doc['attempt']):
                continue
        changes.append(dict(path=file, mode='100644', type='blob', content=json.dumps(doc, indent=2) + '\n'))
    if changes:
        tree = request('git/trees', {'base_tree': request('git/commits/' + parent)['tree']['sha'], 'tree': changes})
        commit = request('git/commits', {'tree': tree['sha'], 'parents': [parent], 'message': 'personal: ' + tag})
        request('git/refs/heads/updates', {'sha': commit['sha'], 'force': False})


if __name__ == '__main__':
    publish()
