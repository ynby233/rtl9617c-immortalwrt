const tyfGet = rpc.declare({object: 'uci', method: 'get', params: ['config', 'section', 'option'], expect: {value: ''}});
const tyfSet = rpc.declare({object: 'uci', method: 'set', params: ['config', 'section', 'values'], reject: true});
const tyfCommit = rpc.declare({object: 'uci', method: 'commit', params: ['config'], reject: true});

function tyfError(e) {
    ui.hideModal();
    ui.addNotification(null, E('p', [String(e.message || e)]), 'error');
}

function tyfRun(op) {
    return fs.exec('/usr/libexec/tyf-update', [op]).then(r => {
        if (r.code !== 0) throw new Error(({2:'无法读取更新清单，请检查网络、仓库或发布状态。',3:'正在下载，请稍后再试。',4:'更新清单与当前设备或渠道不匹配。',5:'文件校验失败。'})[r.code] || '更新组件不可用，请检查配置和权限。');
        return (r.stdout || '').trim();
    });
}

function tyfSource() {
    return tyfGet('tyfupdate', 'main', 'repo').then(repo => {
        const input = E('input', {type:'text', value:repo, class:'cbi-input-text'});
        ui.showModal('自用版发布仓库', [
            E('p', '仅填写可信的 GitHub 所有者/仓库名。该仓库需要提供兼容的 updates 分支和 Releases。'), input,
            E('div', {class:'right'}, [
                E('button', {class:'btn', click:ui.hideModal}, '取消'), ' ',
                E('button', {class:'btn cbi-button-action', click:ui.createHandlerFn(null, function() {
                    const name = input.value.trim();
                    if (!/^[A-Za-z0-9-]+\/[A-Za-z0-9_.-]+$/.test(name) || name.includes('..')) {
                        ui.addNotification(null, E('p','请输入有效仓库名。')); return;
                    }
                    return tyfSet('tyfupdate', 'main', {repo:name}).then(() => tyfCommit('tyfupdate')).then(ui.hideModal).catch(tyfError);
                })}, '保存')
            ])
        ]);
    }).catch(tyfError);
}

async function tyfDownload(size, sha256sum) {
    ui.showModal('正在下载自用固件', [E('p', {class:'spinning'}, '下载完成后将校验镜像。请勿同时上传其他固件。')]);
    try {
        await tyfRun('fetch');
        for (let i = 0; i < 130; i++) {
            await new Promise(resolve => setTimeout(resolve, 2000));
            const state = await tyfRun('status');
            if (state === 'pending') continue;
            if (state === 'ready' && await tyfRun('verify') === sha256sum) return {size, sha256sum};
            throw new Error('下载或校验失败，未写入设备。');
        }
        throw new Error('下载超时，未写入设备。');
    } catch (e) { ui.hideModal(); throw e; }
}

async function tyfCheck(view, capacity, overlay, ev) {
    try {
        const repo = await tyfGet('tyfupdate', 'main', 'repo');
        const [state, board, current, oldAttempt, next, attempt, size, hash, previousDate, newDate] = (await tyfRun('check')).split(' ');
        if (state === 'current') return ui.addNotification(null, E('p', '当前已是最新自用版。'), 'info');
        if (state !== 'available' || !/^[a-f0-9]{64}$/.test(hash)) throw new Error('更新清单格式无效。');
        const display = (value, fallback) => /^\d{8}-\d{4}$/.test(value) ?
            value.replace(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})$/, '$1-$2-$3 $4:$5') : fallback;
        ui.showModal('发现新的自用固件', [
            E('p', [repo + ' · ' + (board === 'tyfca1' ? 'TYFCA1 2.5G' :
                board === 'pt1570-h10-ct' ? 'PT1570-H10-CT 2.5G' : 'TYFZA1 4GE ' + board.toUpperCase())]),
            E('p', [display(previousDate, '已安装版') + ' → ' + display(newDate, '旧格式版本') + '（北京时间）' + ' · ' + (+size/1048576).toFixed(1) + ' MiB']),
            E('p', [E('a', {href:'https://github.com/' + repo + '/actions/runs/' + next, target:'_blank', rel:'noopener'}, '查看构建记录')]),
            E('p', '建议先备份。下载校验后仍需在系统升级页确认才会写入。'),
            E('div', {class:'right'}, [E('button', {class:'btn', click:ui.hideModal}, '取消'), ' ',
                E('button', {class:'btn cbi-button-action', click:ui.createHandlerFn(view, function() {
                    return view.handleSysupgrade(capacity, overlay, ev, () => tyfDownload(+size, hash));
                })}, '下载并校验')])
        ]);
    } catch(e) { tyfError(e); }
}
