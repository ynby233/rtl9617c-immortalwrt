from pathlib import Path
import sys

# Fail on upstream changes instead of partially installing the update workflow.
path = Path(sys.argv[1])
src = path.read_text(encoding='utf-8')


def replace(old, new):
    global src
    if src.count(old) != 1:
        raise SystemExit('Review upstream LuCI flash view: ' + old[:64])
    src = src.replace(old, new)


add = Path(__file__).with_name('update.js').read_text(encoding='utf-8')
replace('const isReadonlyView', add + '\nconst isReadonlyView')
replace('handleSysupgrade(storage_size, has_rootfs_data, ev) {',
        'handleSysupgrade(storage_size, has_rootfs_data, ev, download) {')
replace("return ui.uploadFile('/tmp/firmware.bin', ev.target.firstChild)",
        "return (download ? download() : ui.uploadFile('/tmp/firmware.bin', ev.target.firstChild))")
replace('if (!is_valid || is_too_big)\n', '''if (download && (!is_valid || is_too_big || res[2].code !== 0)) {
                    ui.hideModal();
                    throw new Error('固件未通过板型、大小或 sysupgrade 校验，已禁止刷写。');
                }
                if (!is_valid || is_too_big)\n''')
replace("'click': ui.createHandlerFn(this, 'handleSysupgradeConfirm', btn, opts),", """'click': download ? ui.createHandlerFn(this, function(event) {
                        return tyfRun('verify').then(hash => {
                            if (hash !== res[0].sha256sum) throw new Error('待刷文件已改变，请重新检查。');
                            return this.handleSysupgradeConfirm(btn, opts, event);
                        }).catch(tyfError);
                    }) : ui.createHandlerFn(this, 'handleSysupgradeConfirm', btn, opts),""")
replace("btn.firstChild.data = _('Flash image...');", "btn.firstChild.data = download ? '检查自用版更新' : _('Flash image...');")
anchor = "o.onclick = L.bind(this.handleSysupgrade, this, storage_size, has_rootfs_data);"
replace(anchor, anchor + """
            o = ss.option(form.Button, 'tyfcheck', 'TYFZA1 4GE 自用版');
            o.inputstyle = 'action';
            o.inputtitle = '检查自用版更新';
            o.description = '只接收已发布的自用镜像。下载前和写入前均需确认。';
            o.onclick = ev => tyfCheck(this, storage_size, has_rootfs_data, ev);
            o = ss.option(form.Button, 'tyfsource', 'GitHub 发布源');
            o.inputtitle = '查看或更改仓库';
            o.onclick = tyfSource;""")
path.write_text(src, encoding='utf-8')
