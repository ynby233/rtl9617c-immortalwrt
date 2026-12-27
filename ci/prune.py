"""Bound completed builds' caches on the ci branch only."""
import json
import os
import subprocess


KEEP = {'tyf-tc-v1-': 2, 'tyf-host-v1-': 3, 'tyf-dl-v1-': 1,
        'tyf-cc-v1-': 2, 'tyf-rs-v1-': 2}


def outdated(entries):
    groups = {prefix: [] for prefix in KEEP}
    legacy = []
    for row in entries:
        if row['ref'] != 'refs/heads/ci':
            continue
        if row['key'].startswith(('tc24-', 'dl-v1-')):
            legacy.append(row)
        for prefix, rows in groups.items():
            if row['key'].startswith(prefix):
                rows.append(row)
                break
    for rows in groups.values():
        rows.sort(key=lambda x: x['created_at'], reverse=True)
    if groups['tyf-tc-v1-'] and groups['tyf-dl-v1-']:
        yield from legacy
    spare = []
    used = 0
    for prefix, rows in groups.items():
        keep = rows[:KEEP[prefix]]
        yield from rows[KEEP[prefix]:]
        used += sum(row['size_in_bytes'] for row in keep)
        spare.extend(keep[1:])
    # Keep at least one of each kind, even if the estimated total exceeds 8 GiB.
    for row in sorted(spare, key=lambda x: x['last_accessed_at']):
        if used <= 8 * 1024**3:
            break
        yield row
        used -= row['size_in_bytes']


if __name__ == '__main__':
    endpoint = 'repos/' + os.environ['GITHUB_REPOSITORY'] + '/actions/caches'
    pages = json.loads(subprocess.check_output(['gh', 'api', '--paginate', '--slurp',
                                              endpoint + '?ref=refs/heads/ci&per_page=100']))
    for entry in outdated(row for page in pages for row in page['actions_caches']):
        print('Expiring', entry['key'])
        subprocess.run(['gh', 'api', '--method', 'DELETE', f"{endpoint}/{entry['id']}"], check=True)
