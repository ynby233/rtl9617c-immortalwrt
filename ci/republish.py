"""Resume publication without rebuilding or changing the OTA build ID."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import index
from index import require


def source_run(run_id):
    path = f'actions/runs/{run_id}'
    run = index.api(path)
    require(run['head_repository']['full_name'] == index.REPO and run['head_branch'] == 'ci'
            and run['path'] == '.github/workflows/build.yml'
            and run['event'] in ('schedule', 'workflow_dispatch')
            and run['status'] == 'completed' and run['conclusion'] == 'failure',
            'Expected a failed release batch from this repository')
    jobs = index.api(path + '/jobs?per_page=100')['jobs']
    results = {job['name']: job['conclusion'] for job in jobs}
    batches = [('all',), index.BOARDS]
    complete = any(all(results.get(f'{channel} · {board}') == 'success'
                       for channel in index.CHANNELS for board in boards) for boards in batches)
    require(results.get('release') == 'failure' and results.get('plan') == 'success' and complete,
            'All three boards on both channels must have built before publication failed')
    return run


def release(run):
    created = datetime.fromisoformat(run['created_at'].replace('Z', '+00:00'))
    tag = created.astimezone(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M')
    plans = {}
    for channel in index.CHANNELS:
        lock = Path('artifacts') / f'result-{channel}-asic' / 'lock.json'
        plans[channel] = json.loads(lock.read_text())
        require(plans[channel]['ci'] == run['head_sha'], 'Wrong workflow revision')
    # publish() checks the same lock and timestamp on all three boards per channel.
    index.publish(tag, plans, run['id'], run['run_attempt'])


if __name__ == '__main__':
    source = source_run(int(os.environ['BUILD_ID']))
    if sys.argv[1] == 'check':
        Path('source.json').write_text(json.dumps(source))
    elif sys.argv[1] == 'publish':
        require(source['run_attempt'] == json.loads(Path('source.json').read_text())['run_attempt'],
                'Source was rerun during download')
        release(source)
    else:
        raise SystemExit('Expected check or publish')
