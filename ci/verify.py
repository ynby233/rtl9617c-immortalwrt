from pathlib import Path
import json,zipfile
import index
run=json.loads(Path('run.json').read_text())
plans={}
for c in index.CHANNELS:
 for d in index.BOARDS:
  sub=Path('artifacts')/f'result-{c}-{d}';p=json.loads((sub/'lock.json').read_text());tag=p['tag'];plans[c]=p
  assert p['ci']==run['head_sha']
  assert ('CONFIG_PACKAGE_luci-app-tyf-update=y' in (sub/'full.config').read_text())==(c=='Personal')
  if c=='Personal' and d=='asic':print((sub/'patches/status.txt').read_text())
  print(c,d,index.filename(tag,c,d),(sub/index.filename(tag,c,d)).stat().st_size)
files=index.prepare(Path('public'),tag,plans);assert len(files)==9
assets={f.name:dict(digest='sha256:'+index.sha(f),id=i,size=f.stat().st_size) for i,f in enumerate(files)}
for d in index.BOARDS:
 doc=index.entry(tag,d,assets,Path('public'),run['id'],run['run_attempt']);assert doc['board']==index.board_name(d);print(d,doc['sha256'][:12])
assert len(zipfile.ZipFile(next(Path('public').glob('*Recovery.zip'))).namelist())==6
print('Verified 6 upgrades, 6 recoveries, 3 update indices, source locks and manifests')
