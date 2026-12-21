import json
import os
import subprocess
from pathlib import Path

repo = os.environ['GITHUB_REPOSITORY']
preview = os.getenv('PREVIEW') == 'true'


def api(path, *args):
    out = subprocess.check_output(['gh', 'api', path, *args], text=True)
    return json.loads(out) if out else {}


def report(msg):
    print(msg)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
        print('- ' + msg, file=f)


up = api('repos/crysister/rtl9617c-immortalwrt/commits/master')['sha']
root = 'repos/' + repo
old = api(root + '/git/ref/heads/master')['object']['sha']

def source_tree(sha):
    # The fork owns its automation. Never import upstream push/release workflows.
    tree_id = api(root + '/git/commits/' + sha)['tree']['sha']
    tree = api(root + '/git/trees/' + tree_id)
    gh = next((e for e in tree['tree'] if e['path'] == '.github'), None)
    if not gh:
        return tree['sha']
    entries = api(root + '/git/trees/' + gh['sha'])['tree']
    workflows = next((e for e in entries if e['path'] == 'workflows'), None)
    if not workflows:
        return tree['sha']
    github_tree = create('trees', {'tree': [
        {k: e[k] for k in ('path', 'mode', 'type', 'sha')}
        for e in entries if e['path'] != 'workflows'
    ]})['sha']
    return create('trees', {'base_tree': tree_id, 'tree': [
        {'path': '.github', 'mode': '040000', 'type': 'tree', 'sha': github_tree}
    ]})['sha']


def create(kind, payload):
    out = subprocess.check_output(['gh', 'api', root + '/git/' + kind, '--input', '-'],
                                  input=json.dumps(payload), text=True)
    return json.loads(out)


if old != up:
    delta = api(root + '/compare/' + up + '...' + old)
    if not preview and delta['behind_by']:
        base = delta['merge_base_commit']['sha']
        if api(root + '/git/commits/' + old)['tree']['sha'] != source_tree(base):
            raise SystemExit('Unexpected mirror changes, refusing to merge')
        tree = source_tree(up)
        merged = create('commits', {'tree': tree, 'parents': [old, up],
                          'message': 'Sync upstream ' + up[:10] + ' without upstream workflows'})
        api(root + '/git/refs/heads/master', '-X', 'PATCH', '-f', 'sha=' + merged['sha'])
    if not preview:
        mirror = api(root + '/git/ref/heads/master')['object']['sha']
        if mirror != (merged['sha'] if delta['behind_by'] else old):
            raise SystemExit('Mirror moved during sync')
        up = mirror
report(f'master `{old[:10]}` → `{up[:10]}`' + (' (preview)' if preview else ''))
frozen = set(Path('ci/frozen').read_text().splitlines())
errors = []
for page in api(root + '/branches?per_page=100', '--paginate', '--slurp'):
    for branch in page:
        name, head = branch['name'], branch['commit']['sha']
        if name != 'personal' and (os.getenv('BUILD_SYNC') == 'true' or not name.startswith('experimental/')):
            continue
        if name in frozen:
            report(f'`{name}` frozen at `{head[:10]}`')
            continue
        try:
            if head == up or api(root + '/compare/' + head + '...' + up)['ahead_by'] == 0:
                report(f'`{name}` current')
            elif preview:
                report(f'`{name}` has new upstream commits')
            else:
                result = api(root + '/merges', '-X', 'POST', '-f', 'base=' + name,
                             '-f', 'head=' + up, '-f', 'commit_message=Merge master ' + up[:10])
                report(f'`{name}` merged `{result.get("sha", up)[:10]}`')
        except subprocess.CalledProcessError:
            errors.append(name)
            report(f'`{name}` blocked. Preserved local changes. See step log.')
            # Show the actual conflicted paths, without pushing any local merge.
            if not preview:
                subprocess.run(['bash', 'ci/conflicts.sh', head, up], check=False)
if errors:
    raise SystemExit('Not merged: ' + ', '.join(errors))
