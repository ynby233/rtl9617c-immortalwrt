from pathlib import Path
import os,json,sys,zipfile,hashlib
import index
run=json.loads(Path('run.json').read_text())
plans={}
for c in index.CHANNELS:
 for d in index.BOARDS:
  sub=Path('artifacts')/f'result-{c}-{d}';p=json.loads((sub/'lock.json').read_text());tag=p['tag'];plans[c]=p
  assert p['ci']==run['head_sha']
  assert p['components'] and all(v['sha'] in (sub/'submodules.txt').read_text() for v in p['components'].values())
  config=(sub/'full.config').read_text();manifest=next(sub.glob('*.manifest')).read_text()
  assert ('CONFIG_PACKAGE_luci-app-tyf-update=y' in config)==(c=='Personal')
  if d=='pt1570-h10-ct':
   assert 'CONFIG_TARGET_rtl9617c_generic_DEVICE_youhua_pt1570_h10_ct_2p5g=y' in config and 'kmod-tyfza1-cane-fpga ' not in manifest and 'openwrt-fttr ' not in manifest
  if c=='Personal' and d=='asic':print((sub/'patches/status.txt').read_text())
  print(c,d,index.filename(tag,c,d),(sub/index.filename(tag,c,d)).stat().st_size)
files=index.prepare(Path('public'),tag,plans);assert len(files)==9
assets={f.name:dict(digest='sha256:'+index.sha(f),id=i,size=f.stat().st_size) for i,f in enumerate(files)}
for d in index.BOARDS:
 doc=index.entry(tag,d,assets,Path('public'),run['id'],run['run_attempt']);assert doc['board']==index.board_name(d);print(d,doc['sha256'][:12])
assert len(zipfile.ZipFile(next(Path('public').glob('*Recovery.zip'))).namelist())==6
print('Verified 6 upgrades, 6 recoveries, 3 update indices, source locks and manifests')
