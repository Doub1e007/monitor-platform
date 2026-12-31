'use strict';
const byId = id => document.getElementById(id);
const pages = {events:'值班总览', trading:'交易演练', assets:'资产与依赖', reports:'巡检报告', audit:'操作审计'};
const states = {open:'待接手', assigned:'处理中', resolved:'已恢复', pending:'待投递'};
const actions = {firing:'触发告警', resolved:'告警恢复', acknowledged:'接手事件', demo_acknowledged:'演示接手', note:'处理记录', delivered:'投递成功', failed:'投递失败', repeat:'重复提醒', retry:'安排重试', silence:'维护静默', draft:'导出清单变更'};
const periods = {daily:'日报', weekly:'周报', monthly:'月报'};
const roles = {Admin:'管理员', Editor:'值班员', Viewer:'只读'};
const escapeText = value => String(value ?? '—').replace(/[&<>"']/g, char => `&#${char.charCodeAt(0)};`);
const formatTime = stamp => stamp ? new Date(stamp * 1000).toLocaleString('zh-CN', {hour12:false}) : '暂无记录';
const empty = text => `<p class="empty">${escapeText(text)}</p>`;
const badge = (text, status='') => `<span class="tag ${status}">${escapeText(text)}</span>`;
const activity = item => `<div class="line"><div><strong>${escapeText(actions[item.action] || item.action)} · ${escapeText(item.actor)}</strong><p>${escapeText(item.detail)}</p></div><time>${formatTime(item.at)}</time></div>`;
let auth = '', user, active = 'events', filter = 'all', page = 0, search = '', generation = 0, noticeTimer;
let scenario = 'healthy', demoMode = false;

function notice(message) {
  const box = byId('notice');
  (byId('drawer').open ? byId('drawer') : document.body).append(box);
  box.textContent = message;
  box.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, 5000);
}

function logout() {
  generation++;
  auth = '';
  user = null;
  byId('drawer').close();
  byId('desk').hidden = true;
  byId('signIn').hidden = false;
  for (const id of ['queue','health','tiles','shifts','account','trading','assets','reports','audit','details']) byId(id).replaceChildren();
  scenario = 'healthy';
  active = 'events'; filter = 'all'; page = 0; search = '';
  byId('filter').reset();
  byId('login').reset();
}

async function request(path, body) {
  const current = auth;
  const response = await fetch('/api/' + path, {
    method:body ? 'POST' : 'GET', cache:'no-store', credentials:'omit', redirect:'error',
    headers:{Authorization:current, 'Content-Type':'application/json', 'X-Ops-Request':'desk'},
    body:body ? JSON.stringify(body) : undefined
  });
  const result = await response.json();
  if (auth !== current) throw new Error('登录状态已变化');
  if (response.status === 401) logout();
  if (!response.ok) throw new Error(result.error || '请求失败');
  return result;
}

function drawer(title, content) {
  byId('drawerTitle').textContent = title;
  byId('details').innerHTML = content;
  if (!byId('drawer').open) byId('drawer').showModal();
  byId('drawer').scrollTop = 0;
}

function showEvents(data) {
  const metrics = data.metrics;
  demoMode = data.demo;
  byId('tiles').innerHTML = Object.entries(states).map(([code, label]) =>
    `<button data-state="${code}" aria-pressed="${filter===code}" class="${code}">${label}${code==='pending'?'任务':'事件'}<b>${data.counts[code] || 0}</b></button>`).join('');
  byId('queue').innerHTML = data.incidents.map(item => {
    const labels = item.labels;
    const target = labels.hostname || labels.instance || labels.address || labels.service || '平台';
    const info = [labels.severity==='critical' ? '严重' : labels.severity, target, labels.team, item.owner].filter(Boolean).join(' · ');
    return `<button class="entry" data-id="${item.id}"><span><strong>${escapeText(labels.alertname)}</strong><small>${escapeText(info)}</small></span>
      <span>${badge(states[item.state],item.state)}${item.pending ? `<small>待投递 ${item.pending}</small>` : ''}${item.escalated ? '<small>已升级</small>' : ''}</span>
      <time>${formatTime(item.updated)}</time><span>›</span></button>`;
  }).join('') || empty('当前筛选下没有告警事件');
  byId('previous').disabled = !page;
  byId('next').disabled = !data.more;
  byId('page').textContent = `第 ${page+1} 页`;
  byId('shifts').innerHTML = data.shifts.map(shift => `<div class="line"><div><strong>${escapeText(shift.name)} · ${escapeText(shift.team)}</strong>
    <small>${formatTime(shift.start)} 至 ${formatTime(shift.end)}</small></div>${shift.start*1000 <= Date.now() ? badge('在班','good') : badge('待接班')}</div>`).join('') || empty('未排班，按团队或默认渠道通知');
  byId('health').innerHTML = [['每日巡检','inspection_last_success_timestamp_seconds','inspection_execution_success'],
    ['本地配置备份','monitoring_backup_local_last_success_seconds','monitoring_backup_local_success'],
    ['异地配置备份','monitoring_backup_remote_last_success_seconds','monitoring_backup_remote_success']].map(([name, key, success]) => {
    const age = Date.now()/1000 - metrics[key];
    let status = metrics[success] == null ? badge('未知','warn') : metrics[success]===0 ? badge('失败','bad') :
      age>=0 && age<=93600 ? badge('成功','good') : badge('需核查','warn');
    if (key.startsWith('inspection')) {
      if (metrics.inspection_running) status=badge('执行中');
      else if (metrics.inspection_execution_success && (metrics.inspection_unknown_items || metrics.inspection_anomalies)) status=badge('有异常项','warn');
    }
    if (name.startsWith('异地') && metrics.monitoring_backup_remote_enabled===0) status=badge('未启用','warn');
    return `<div class="line"><div><strong>${name}</strong><small>${formatTime(metrics[key])}</small></div>${status}</div>`;
  }).join('');
}

async function incident(id, data) {
  const info = data || await request('incidents/'+id);
  const firing = info.event.status === 'firing';
  const canSilence = firing && info.owner && !info.pending.length && user.role==='Admin';
  const buttons = `${firing && !info.owner ? '<button class="primary" value="ack">确认接手</button>' : ''}
    <button value="note">添加记录</button>${info.pending.length && user.role==='Admin' ? '<button value="retry">提前重试</button>' : ''}`;
  drawer(info.event.labels.alertname, `${badge(!firing?'已恢复':info.owner?'处理中':'待接手',firing?'warn':'good')}
    <p class="muted">#${id} · 接手人 ${escapeText(info.owner || '暂无')}${info.due?' · 升级时间 '+formatTime(info.due):''}</p>
    <pre>${escapeText(info.event.text.trim())}</pre>${info.pending.map(job=>`<p>待投递：${escapeText(job.channel)} · 已失败 ${job.attempts} 次</p>`).join('')}
    ${user.role==='Viewer'?'':`<form id="operation"><label>处理说明<textarea name="message" maxlength="1000" placeholder="记录判断依据、处理进度或交接事项"></textarea></label><div class="actions">${buttons}</div>
    ${canSilence?'<details><summary>维护窗口</summary><p class="muted">只静默此事件的精确标签，维护结束后自动恢复通知。</p><select name="minutes" aria-label="静默时长"><option value="15">15 分钟</option><option value="30">30 分钟</option><option value="60">1 小时</option><option value="120">2 小时</option></select><div class="actions"><button class="danger" value="silence">确认静默</button></div></details>':''}</form>`}
    <h3>事件时间线</h3>${info.timeline.map(activity).join('')}`);
  if (byId('operation')) byId('operation').onsubmit = async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const action = event.submitter.value;
    if (action === 'silence' && !confirm('确认设置维护窗口？维护期间该组标签将暂停新通知。')) return;
    const body = {action, message:form.elements.message.value, minutes:Number(form.elements.minutes?.value)};
    form.querySelectorAll('button').forEach(button=>button.disabled=true);
    try {
      const updated = await request('incidents/'+id, body);
      if (byId('drawer').open) await incident(id,updated);
      await refresh();
      notice('操作已记录');
    } catch (error) { notice(error.message); }
    finally { form.querySelectorAll('button').forEach(button=>button.disabled=false); }
  };
}

function table(headers, rows) {
  return `<div class="scroll"><table><thead><tr>${headers.map(title=>`<th>${title}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(value=>`<td>${value}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
}

function showTrading(data) {
  const grades = {ok:['通过','good'],p0:['P0 紧急','bad'],p1:['P1 异常','warn'],unknown:['未知','warn'],skip:['不适用',''],closed:['休市','']};
  const events = {sent:'发出委托',accepted:'委托确认',cancel_requested:'申请撤单',fill:'成交回报',canceled:'撤单确认',rejected:'委托拒绝',cancel_rejected:'撤单拒绝'};
  const states = {sent:'等待确认',accepted:'已接受',partial:'部分成交',cancel_pending:'撤单待确认',filled:'全部成交',canceled:'剩余已撤',rejected:'已拒绝'};
  const issues = data.checks.filter(row=>row.action);
  const options = Object.entries(data.scenarios).map(([key,label])=>`<option value="${escapeText(key)}" ${data.scenario===key?'selected':''}>${escapeText(label)}</option>`).join('');
  const checks = rows => rows.map(row=>`<div class="line"><div><strong>${escapeText(row.title)}</strong><small>${escapeText(row.detail)}</small>${row.action?`<p>${escapeText(row.action)}</p>`:''}</div>${badge(...grades[row.status])}</div>`).join('');
  const timeline = data.timeline.map(item=>`<li><time>${escapeText(item.at.slice(11,23))}</time><strong>${escapeText(events[item.kind])}</strong><small>${escapeText(item.order)}${item.qty?' · '+escapeText(item.qty)+' 单位':''}${item.execution?' · '+escapeText(item.execution):''}</small></li>`).join('');
  byId('trading').innerHTML = `<article class="replay-head">
    <div class="sectionTitle"><h2>只读模拟回放</h2>${badge(...grades[data.status])}</div>
    <p class="muted">虚拟时间与账户，不连接实盘，不下单，不通知真实值班人。</p>
    <div class="actions"><select id="scenario" aria-label="演练场景">${options}</select><button id="replayDay">标准日巡检</button><button id="exportReplay">导出报告</button></div>
    <div class="replay-meta"><span>交易日 <strong>${escapeText(data.day || '—')}</strong></span><span>${escapeText(data.phase)}</span><time>回放时刻 ${escapeText(data.as_of.replace('T',' '))}</time></div>
  </article>
  <div class="grid"><article class="replay-checks">
    <div class="sectionTitle"><h2>巡检结果</h2><small>${data.counts.ok} 项通过 · ${issues.length} 项待核查</small></div>
    ${issues.length?`<div class="replay-issues">${checks(issues)}</div>`:''}
    ${checks(data.checks.filter(row=>row.status==='ok'))}
    <details><summary>当前时段不适用 · ${data.counts.skip} 项</summary>${checks(data.checks.filter(row=>row.status==='skip'))}</details>
  </article><article><h2>订单时间线</h2>
    ${data.orders.map(order=>`<div class="line"><strong>${escapeText(order.order)} · ${escapeText(states[order.state])}</strong><small>累计成交 ${order.filled} / ${order.qty}</small></div>`).join('')}
    ${data.checks.some(row=>row.key==='journal' && row.action)?'<p class="muted">事件流核验失败，仅展示原始回报，不推断最终状态。</p>':''}
    ${timeline?`<ol class="replay-flow">${timeline}</ol>`:empty('本场景无可展示的订单事件')}
  </article></div>`;
  byId('scenario').onchange = event=>{scenario=event.target.value; refresh();};
  byId('replayDay').onclick = async ()=>{
    const version = generation;
    try {
      const day = await request('trading/day');
      if (version!==generation) return;
      drawer('标准日巡检',`<p>独立模拟样例 · ${escapeText(day.day)} · 时段覆盖 ${day.covered} / ${day.expected}</p>
        <p class="muted">不计入当前选择的故障场景。选择时段查看对应的模拟快照。</p>
        ${day.periods.map(period=>`<button class="listButton" data-replay="${escapeText(period.scenario)}"><span>${escapeText(period.phase)} · ${escapeText(period.start.slice(5,16).replace('T',' '))}</span>${badge(...grades[period.status])}</button>`).join('')}`);
      byId('details').querySelectorAll('[data-replay]').forEach(button=>button.onclick=()=>{
        scenario=button.dataset.replay;
        byId('drawer').close();
        refresh();
      });
    } catch (error) { notice(error.message); }
  };
  byId('exportReplay').onclick = ()=>{
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
    link.download = `simulation-${data.scenario}.json`;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),3000);
  };
}

function showAssets(data) {
  const status = endpoint => data.status[endpoint]==='1'?badge('正常','good'):data.status[endpoint]==='0'?badge('异常','bad'):badge('缺采','warn');
  const admin = user.role==='Admin';
  const control = (type,index,label) => admin ? `<button data-type="${type}" data-index="${index}">${label}</button>` : '';
  const hosts = data.hosts.map((host,index)=>[`${escapeText(host.hostname)}<small>${escapeText(host.region)} · ${escapeText(host.role)}</small>`,
    `${escapeText(host.team)}<small>${escapeText(host.env)} / ${escapeText(host.project)}</small>`,`${escapeText(host.node)} ${status(host.node)}`,
    `${escapeText((host.services || []).join(' · ') || '—')}<small>${host.logs?'已要求日志心跳':'未要求远端日志'}</small>`,control('hosts',index,'变更')]);
  const services = [...data.business,...data.middleware].flatMap((group,index)=>group.targets.map(target=>[
    escapeText(group.labels.service || group.labels.engine),escapeText(target),escapeText(group.labels.team),status(target),
    index<data.business.length ? control('business',index,'变更'):'']));
  const edges = data.edges.map(edge=>[escapeText(`${edge.env} / ${edge.project}`),escapeText(edge.source),
    '→ '+escapeText(edge.target),escapeText(edge.hosts.join(' · ') || '外部采集目标')]);
  byId('assets').innerHTML = `<article><div class="sectionTitle"><h2>主机 → 预期服务</h2>${control('hosts',-1,'新增主机')}</div>
    ${table(['主机','归属','主机采集','服务与日志',''],hosts)}</article><article><div class="sectionTitle"><h2>业务与中间件</h2>${control('business',-1,'新增入口')}</div>
    ${table(['服务','目标','团队','探测 / 抓取',''],services)}</article>
    <article><h2>依赖关系与影响范围</h2>${edges.length ? table(['环境 / 项目','受影响服务','直接依赖','依赖所在主机'],edges) : empty('尚未声明服务依赖')}</article>`;
  byId('assets').querySelectorAll('button').forEach(button=>button.onclick=()=>editAsset(data,button.dataset.type,Number(button.dataset.index)));
}

function editAsset(data,type,index) {
  const host = type==='hosts';
  const original = data[type][index];
  const values = host ? original || {} : {...original?.labels,targets:original?.targets};
  const fields = host ? {hostname:'主机名',node:'Node 地址',cadvisor:'cAdvisor 地址（可选）',region:'区域',role:'主机角色',services:'预期服务（逗号分隔）'} :
    {service:'业务名',targets:'HTTP(S) 地址（每行一个）',module:'探测模块（可选）',depends_on:'直接依赖（逗号分隔）'};
  Object.assign(fields,{env:'环境',team:'团队',project:'项目'});
  const inputs = Object.entries(fields).map(([key,label])=>`<label>${label}${key==='targets'?`<textarea name="targets">${escapeText((values.targets||[]).join('\n'))}</textarea>`:
    `<input name="${key}" value="${escapeText(values[key] || '')}">`}</label>`).join('');
  drawer('申请资产变更',`<p class="muted">导出前会校验清单。由部署人员审核后再生效，不直接改动在线采集。</p><form id="change"><div id="fields">${inputs}</div>
    ${host?`<label>远端日志<select name="logs"><option value="no">不要求</option><option value="yes" ${values.logs?'selected':''}>要求日志心跳</option></select></label>`:''}
    <label>变更原因<input required name="reason" maxlength="240"></label><div class="actions"><button class="primary" value="save">校验并导出</button>${original?'<button value="retire" class="danger">申请下线本组</button>':''}</div></form>`);
  byId('change').onsubmit = async event => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget));
    const plan = structuredClone({hosts:data.hosts,business:data.business,base:data.base,reason:form.reason});
    delete form.reason;
    if (event.submitter.value==='retire') {
      if (!confirm('确认导出该组全部目标的下线申请？')) return;
      plan[type].splice(index,1);
    } else {
      let entry;
      if (host) {
        entry = {...form,logs:form.logs==='yes',services:form.services.split(',').map(value=>value.trim()).filter(Boolean)};
        if (!entry.cadvisor) delete entry.cadvisor;
      } else {
        const {targets,...labels} = form;
        entry = {targets:targets.split('\n').map(value=>value.trim()).filter(Boolean),labels:{...original?.labels,...labels}};
        if (!entry.labels.module) delete entry.labels.module;
        if (!entry.labels.depends_on) delete entry.labels.depends_on;
      }
      plan[type][index<0?plan[type].length:index] = entry;
    }
    try {
      const result = await request('changes',plan);
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([JSON.stringify(result,null,2)], {type:'application/json'}));
      link.download = 'inventory-change.json'; link.click();
      setTimeout(()=>URL.revokeObjectURL(link.href),3000);
      byId('drawer').close(); notice('已生成变更申请，尚未生效');
    } catch (error) { notice(error.message); }
  };
}

async function refresh() {
  const version = ++generation;
  let path = active==='events' ? 'overview?'+new URLSearchParams({state:filter,q:search,page}) : active;
  if (active==='trading') {
    path += '?'+new URLSearchParams({scenario});
    byId('trading').innerHTML = empty('正在核对模拟快照…');
  }
  try {
    const data = await request(path);
    if (version!==generation) return;
    if (active==='events') {
      user = data.user;
      byId('account').textContent = `${user.name} · ${roles[user.role]}`;
      byId('auditTab').hidden = user.role!=='Admin';
      showEvents(data);
    } else if (active==='trading') showTrading(data);
    else if (active==='assets') showAssets(data);
    else if (active==='reports') byId('reports').innerHTML = `<article><h2>报告归档</h2>${data.map(name=>`<button class="listButton" data-file="${name}"><span>${periods[name.split('-')[0]]} · ${name.slice(-15,-5)}</span><span>查看 ›</span></button>`).join('') || empty('暂无报告，请检查定时巡检任务')}</article>`;
    else byId('audit').innerHTML = `<article><h2>最近的人工操作</h2>${data.map(item=>`<div>${activity(item)}<small>${escapeText(item.id)}</small></div>`).join('') || empty('暂无操作记录')}</article>`;
    byId('demo').hidden = active==='trading' || !demoMode;
    byId('updated').textContent = new Date().toLocaleTimeString('zh-CN')+' 更新';
    byId('title').textContent = pages[active];
    for (const id of Object.keys(pages)) byId(id).hidden = id!==active;
    document.querySelectorAll('[data-page]').forEach(button=>button.setAttribute('aria-current',button.dataset.page===active));
    byId('signIn').hidden = true; byId('desk').hidden = false;
  } catch (error) {
    if (active==='trading' && version===generation) byId('trading').innerHTML=empty('演练未完成，请刷新重试');
    byId('updated').textContent='刷新失败'; notice(error.message);
  }
}

byId('login').onsubmit = async event => {
  event.preventDefault();
  if (!isSecureContext) return notice('请使用 HTTPS 或本机回环地址登录');
  const form = event.currentTarget;
  const values = new FormData(form);
  const encoded = new TextEncoder().encode(values.get('username')+':'+values.get('password'));
  auth = 'Basic '+btoa(String.fromCharCode(...encoded));
  form.reset();
  const submit = form.querySelector('button');
  submit.disabled=true;
  await refresh();
  if (!user) auth='';
  submit.disabled=false;
};
byId('logout').onclick = logout;
byId('refresh').onclick = refresh;
byId('close').onclick = ()=>byId('drawer').close();
byId('filter').onsubmit = event => { event.preventDefault(); search=event.currentTarget.querySelector('input').value; page=0; refresh(); };
byId('clear').onclick = ()=>{ filter='all'; search=''; page=0; byId('filter').reset(); refresh(); };
byId('previous').onclick = ()=>{page--; refresh();};
byId('next').onclick = ()=>{page++; refresh();};
byId('desk').addEventListener('click',async event=>{
  const target = event.target.closest('button')?.dataset;
  if (!target) return;
  try {
    if (target.page) { active=target.page; await refresh(); }
    if (target.state) { filter=target.state; page=0; await refresh(); }
    if (target.id) await incident(target.id);
    if (target.file) {
      const report = await request('reports/'+target.file);
      drawer(periods[target.file.split('-')[0]]+' · '+target.file.slice(-15,-5),
        `<p class="muted">${escapeText(report.time)}</p>${Object.entries(report.summary).map(([key,value])=>`<div class="line">${escapeText(key)}<strong>${escapeText(value)}</strong></div>`).join('')}
        <h3>统计与检查项</h3>${report.rows.map(row=>`<div class="line"><div><strong>${escapeText(row.section)} · ${escapeText(row.status)}</strong><p>${escapeText(row.detail)}</p></div></div>`).join('')}`);
    }
  } catch (error) { notice(error.message); }
});
setInterval(()=>{if (user && active==='events' && !document.hidden && !byId('drawer').open) refresh();},60000);
