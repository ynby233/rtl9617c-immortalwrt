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
if old != up:
    status = api(root + '/compare/master...crysister:' + up)['status']
    if status != 'ahead':
        raise SystemExit('Mirror diverged. No rewrite performed.')
    if not preview:
        api(root + '/merge-upstream', '-X', 'POST', '-f', 'branch=master')
        up = api(root + '/git/ref/heads/master')['object']['sha']
report(f'master `{old[:10]}` → `{up[:10]}`' + (' (preview)' if preview else ''))
frozen = set(Path('ci/frozen').read_text().splitlines())
errors = []
for page in api(root + '/branches?per_page=100', '--paginate', '--slurp'):
    for branch in page:
        name, head = branch['name'], branch['commit']['sha']
        if name != 'personal' and not name.startswith('experimental/'):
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
