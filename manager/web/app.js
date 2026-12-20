'use strict';
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const gib = n => Number.isFinite(n) ? (n/1073741824).toFixed(1) : '—';
function fileSize(bytes){
 if(!Number.isFinite(bytes)||bytes<0)return '—';
 if(bytes>=1073741824)return gib(bytes)+' GiB';
 if(bytes>=1048576)return (bytes/1048576).toFixed(1)+' MiB';
 if(bytes>=1024)return (bytes/1024).toFixed(1)+' KiB';
 return bytes.toFixed(0)+' B';
}
const pct = n => Number.isFinite(n) ? n.toFixed(0)+'%' : '—';
const clock = t => t ? new Date(t*1000).toLocaleString('zh-CN',{hour12:false}) : '—';
const kinds = {llm:'语言模型',vision:'视觉理解',image:'图像生成',video:'视频',audio:'语音 / 音频',embedding:'向量',rerank:'重排',unknown:'待分类'};
const labels = {overview:'总览',models:'模型库',backends:'运行后端',jobs:'任务与记录',settings:'设置'};
const states = {queued:['排队中',''],running:['执行中','running'],waiting:['等待资源','warn'],succeeded:['已完成','ok'],failed:['失败','fail'],cancelled:['已取消',''],interrupted:['已中断','warn']};
const jobNames = {model_delete:'删除模型',scan:'扫描模型库',hash:'计算 SHA-256',load:'加载模型',unload:'卸载模型',probe:'检查后端',backend_start:'启动后端',backend_stop:'停止后端',model_start:'启动模型',model_stop:'停止模型'};
let state=null, page='overview', history=[], search='', typeFilter='', toastTimer, selected=null, inflight=false;
const refreshOptions=[[1,'快'],[3,'中'],[5,'慢']];
let refreshTimer, refreshSeconds;
function scheduleRefresh(seconds){
 if(seconds===refreshSeconds)return;
 clearInterval(refreshTimer);
 refreshSeconds=seconds;
 refreshTimer=setInterval(refresh,seconds*1000);
}
function toast(text){$('#toast').textContent=text;$('#toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').hidden=true,4500);}
async function api(path,body){const opts=body?{method:'POST',headers:{'Content-Type':'application/json','X-Desk-Token':state?.token||''},body:JSON.stringify(body)}:{};const r=await fetch(path,opts);const data=await r.json();if(!r.ok)throw new Error(data.error||'请求失败');return data;}
async function submitJob(kind,payload={}){await api('/api/jobs',{kind,payload});toast('任务已加入队列');await refresh();}
function heading(title,sub,actions=''){return `<div class="page-heading"><div><div class="eyebrow">YOUR LOCAL AI WORKSPACE</div><h1>${title}</h1><p class="subtitle">${sub}</p></div><div class="actions">${actions}</div></div>`;}
function badge(text,cls=''){return `<span class="pill ${cls}">${esc(text)}</span>`;}
function meter(name,used,total){let value=Number.isFinite(used)&&total>0?Math.min(100,used/total*100):0;return `<div class="meter"><div class="meter-label"><span>${name}</span><span>${gib(used)} / ${gib(total)} GiB</span></div><progress max="100" value="${value}" aria-label="${name}"></progress></div>`;}
function backendLine(k,b){return `<div class="backend-line"><div class="backend-name"><span class="backend-icon">${k==='vllm'?'V':k==='xinference'?'X':'C'}</span><div><strong>${k==='vllm'?'vLLM · 默认 LLM':k==='xinference'?'Xinference · 统一管理':'ComfyUI'}</strong><small>${k==='vllm'?'Xinference Worker · Transformers 备用':k==='xinference'?'多类型模型服务':'图像 · 视频 · 音频工作流'}</small></div></div>${badge(b.online?'已连接':'未连接',b.online?'ok':'warn')}</div>`;}
function emptyModels(){return `<div class="empty"><div class="empty-icon">▦</div><h3>模型库已准备好</h3><p>将下载好的模型放入分类目录，再扫描模型库。模型文件保留在原位置。</p><span class="path">${esc(state.root)}\\shared</span><p><button data-action="scan" class="primary small-button">扫描本地模型</button></p></div>`;}
function jobProgress(job){
  const {state,percent}=job;
  if(state==='running' && Number.isInteger(percent))return `<progress aria-label="任务执行进度" max="100" value="${percent}"></progress>`;
  if(state==='running'||state==='waiting')return '<progress class="job-active" aria-label="任务执行进度"></progress>';
  if(state==='queued'||state==='succeeded')return `<progress aria-label="任务执行进度" max="100" value="${state==='succeeded'?100:0}"></progress>`;
  return '';
}
const expandedJobs = new Set();
document.addEventListener('click', e => {
  const summary=e.target.closest('summary[data-history]');
  if(!summary)return;
  const id=summary.dataset.history;
  if(summary.parentElement.open)expandedJobs.delete(id);else expandedJobs.add(id);
});
function jobHistory(j){
  if(!['model_start','load','model_stop'].includes(j.kind))return '';
  const steps=j.steps||[];
  const previous=j.result?.verified_in_model_list?'任务结果：已核对后端模型列表':j.result?.load_seconds!=null?`任务结果：加载 ${j.result.load_seconds} 秒 · Worker ${j.result.worker}`:'';
  const entries=steps.map(s=>`<li><time>${esc(clock(s.ts))}</time> ${esc(s.label)}</li>`).join('');
  return `<details class="job-history" ${expandedJobs.has(j.id)?'open':''}><summary data-history="${esc(j.id)}">阶段与校验（${steps.length}）</summary><ol><li><time>${esc(clock(j.created))}</time> 已加入队列</li>${entries}</ol>${steps.length?'':`<p>此记录暂无阶段时间</p><p>${esc(previous)}</p>`}<p>${esc(states[j.state]?.[0]||j.state)} · ${esc(j.message)}</p></details>`;
}
function recentJobs(limit=5){const jobs=state.jobs.slice(0,limit);if(!jobs.length)return '<div class="empty"><p>暂时没有任务记录</p></div>';return `<div class="table-scroll"><table><thead><tr><th>任务</th><th>状态</th><th>时间</th><th>结果 / 进度</th><th></th></tr></thead><tbody>${jobs.map(j=>{const s=states[j.state]||[j.state,''];return `<tr><td><strong>${esc(jobNames[j.kind]||j.kind)}</strong><small>${esc(j.payload.model_id||j.payload.uid||j.id.slice(0,10))}</small></td><td>${badge(s[0],s[1])}</td><td>${esc(clock(j.updated))}</td><td class="job-message">${esc(j.message||'等待执行')}${jobProgress(j)}${jobHistory(j)}${j.kind==='scan'&&j.result?`<small>找到 ${j.result.found} 套模型${j.result.warnings?.length?' · 有扫描警告':''}</small>`:''}</td><td><div class="row-actions"><button class="link-button" data-job="${j.id}" data-action="job-detail">详情</button>${['queued','waiting'].includes(j.state)?`<button class="link-button" data-job="${j.id}" data-action="cancel">取消</button>`:''}</div></td></tr>`;}).join('')}</tbody></table></div>`;}
function overview(){const t=state.telemetry,g=t.gpus?.[0]||{},mem=t.system_memory||{},disk=t.disk||{};const models=state.models.filter(m=>!m.missing);const online=Object.values(state.backends).filter(b=>b.online).length;const total=state.inventory?.bytes??models.reduce((a,m)=>a+m.bytes,0);return `${heading('每个模型，各就其位。','管理本地模型、观察资源，并掌握每一次运行。','<button data-action="refresh">刷新状态</button><button class="primary" data-action="scan">＋ 扫描模型库</button><button class="primary" data-action="open-lora">LoRA 后训练</button>')}<div class="cards"><div class="card"><div class="card-label"><span>本地模型</span><span>▦</span></div><div class="value">${models.length}<small>套模型</small></div><div class="caption">权重合计 ${fileSize(total)}</div></div><div class="card"><div class="card-label"><span>专用显存使用</span><span>◈</span></div><div class="value">${gib(g.used_bytes)}<small>/ ${gib(g.total_bytes)} GiB</small></div><div class="caption">GPU 专用内存（已用 / 总量）</div></div><div class="card"><div class="card-label"><span>模型盘剩余空间</span><span>◴</span></div><div class="value">${gib(disk.free_bytes)}<small>GiB</small></div><div class="caption">容量 ${gib(disk.total_bytes)} GiB</div></div><div class="card"><div class="card-label"><span>已连接后端</span><span>⌘</span></div><div class="value">${online}<small>/ ${Object.keys(state.backends).length}</small></div><div class="caption">${state.jobs.filter(j=>['queued','running','waiting'].includes(j.state)).length} 个活动任务</div></div></div><div class="grid-two"><section class="panel"><div class="panel-head"><h2>资源概览</h2>${badge('物理内存 '+gib(state.hardware.physical_total_bytes)+' GiB')}</div><div class="panel-body"><div class="device-name">${esc(g.name||state.hardware.cpu||'正在识别硬件')}</div>${meter('专用显存',g.used_bytes,g.total_bytes)}${meter('系统可见内存',mem.used_bytes,mem.total_bytes)}<p>提交内存余量 ${gib(mem.commit_available_bytes)} GiB / 上限 ${gib(mem.commit_limit_bytes)} GiB</p><div class="legend"><span><i></i>专用显存占用率</span><span><i class="blue"></i>GPU 利用率</span><span>CPU ${pct(t.cpu_percent)}</span><span>GPU 核心频率 ${Number.isFinite(g.clock_graphics_mhz)?g.clock_graphics_mhz+' MHz':'—'}</span><span>GPU 功耗 ${Number.isFinite(g.power_w)?g.power_w+' W':'—'}</span><span>${Number.isFinite(g.temperature)?g.temperature+' °C':'温度 —'}</span></div><div class="chart-wrap"><canvas id="resource-chart" aria-label="专用显存占用率和 GPU 利用率历史，单位百分比" role="img"></canvas></div><div class="history-metric"><div class="meter-label"><span class="power-color">GPU 功耗</span><span id="power-history-scale">W</span></div><div class="chart-wrap metric-chart"><canvas id="power-history-chart" aria-label="GPU 功耗历史，单位 W" role="img"></canvas></div></div><div class="caption">每 30 秒存档 · 最近 240 个采样 · 缺失读数留空 · 悬停查看时间和数值</div>${t.errors?.length?`<div class="note warn section-space">${t.errors.map(esc).join('<br>')}</div>`:''}</div></section><section class="panel"><div class="panel-head"><h2>运行后端</h2><button class="link-button" data-page="backends">管理 →</button></div><div class="panel-body">${Object.entries(state.backends).map(([k,b])=>backendLine(k,b)).join('')}<div class="note section-space">后端与管理界面独立运行。未连接时，你仍可管理模型文件并查看硬件状态。</div><h3 class="section-space">开始使用</h3><p class="subtitle">1. 手动下载模型到分类目录</p><p class="subtitle">2. 扫描并核对文件与分片</p><p class="subtitle">3. 连接后端，配置并加载模型</p><button class="small-button section-space" data-page="models">打开模型库 →</button></div></section></div><section class="panel"><div class="panel-head"><h2>最近任务</h2><button class="link-button" data-page="jobs">查看全部 →</button></div>${recentJobs()}</section>`;}
function categoryNav(){return `<div class="category-nav" aria-label="模型目录分类"><button data-category="" class="${!typeFilter?'selected':''}" aria-pressed="${!typeFilter}">全部 <span>${state.models.length}</span></button>${state.model_categories.filter(c=>c.id!=='unknown'||c.count).map(c=>`<button data-category="${c.id}" class="${typeFilter===c.id?'selected':''}" aria-pressed="${typeFilter===c.id}" title="${esc(c.path)}">${esc(c.name)} <span>${c.count}</span></button>`).join('')}</div>`;}
function modelsPage(){return `${heading('模型库','按 shared 目录分类，查看各类模型与运行状态。','<a class="small-button" href="/api/export" download>导出清单</a><button class="primary" data-action="scan">扫描模型库</button>')}<div class="toolbar"><input class="search" id="model-search" aria-label="搜索模型" placeholder="搜索名称、路径或格式…" value="${esc(search)}"></div><div id="category-nav">${categoryNav()}</div><section class="panel" id="model-list">${modelRows()}</section><div class="note">分类依据 shared 下的一级目录。模型放入对应目录后扫描即可归类；其他位置的模型列入“待分类”。</div>`;}
const expandedModels = new Set();
function componentRows(m){return `<div class="component-list">${(m.components||[]).map(c=>`<div class="component-item"><strong>${esc(c.role)}</strong><span>${c.missing||m.missing?badge('文件缺失','fail'):fileSize(c.bytes)}</span><div>${esc(c.name)}</div><small>${esc(state.root+'\\'+c.path)}</small></div>`).join('')}</div>`;}
function modelUidRow(m){
 if(!['xinference','vllm'].includes(m.runtime?.backend||m.backend||'xinference'))return '';
 const uid=state.settings.profiles[m.id]?.uid||'';
 return `<div class="caption">API：${esc(state.settings.backends[m.runtime?.backend||"xinference"].endpoint)}/v1</div><div class="model-uid"><span>模型 UID：<code>${esc(uid||'未配置')}</code></span><button class="small-button" data-action="copy-uid" data-model="${esc(m.id)}" ${uid?'':'disabled'} title="复制 API 请求的 model 值">复制 UID</button></div>`;
}
function modelRows(){
 const rows=state.models.filter(m=>(!typeFilter||m.directory_category===typeFilter)&&`${m.name} ${m.path} ${m.format} ${JSON.stringify(m.components||[])}`.toLowerCase().includes(search.toLowerCase()));
 if(!rows.length){const c=state.model_categories.find(c=>c.id===typeFilter);return `<div class="empty"><h3>${!search&&c?'此分类暂无模型':'没有匹配的模型'}</h3><p>${c?.path?'安装目录：'+esc(state.root+'/'+c.path):'将模型放入 shared 对应分类目录后扫描。'}</p></div>`;}
 const live=state.models.filter(m=>!m.missing),count=live.reduce((n,m)=>n+(m.components?.length||0),0);
 return `<div class="panel-head"><strong>${live.length} 套模型 · 包含 ${count} 个组件</strong></div><div class="suite-grid">${state.model_categories.map(c=>{const group=rows.filter(m=>m.directory_category===c.id);if(!group.length)return '';return `<section class="model-category-group" data-category-group="${c.id}"><div class="category-heading"><h2>${esc(c.name)} <small>${group.length} 套模型</small></h2><span>${esc(c.path)}</span></div>${group.map(m=>`<article class="suite-card" data-model-card="${esc(m.id)}"><h3>${esc(m.name)}</h3><div class="pills">${badge(kinds[m.directory_category]||m.directory_category)}${badge(m.format)}${badge(m.quantization)}${badge(fileSize(m.bytes))}</div><p>${badge(m.missing?'文件缺失':m.complete?(m.components?'组件齐全 · 已索引':'已索引'):(m.components?'组件缺失':'分片缺失'),m.missing?'fail':m.complete?'ok':'warn')}</p>${modelControls(m)}${modelUidRow(m)}${m.components?`<details data-components="${esc(m.id)}" ${expandedModels.has(m.id)?'open':''}><summary>包含 ${m.components.length} 个组件 · 展开查看</summary>${componentRows(m)}</details>`:`<small>${esc(m.path)}</small>`}<div class="actions section-space">${m.backend==='comfyui'?`<a class="small-button" href="${esc(state.settings.backends.comfyui.endpoint)}" target="_blank" rel="noopener">打开 ComfyUI</a>`:''}<button class="link-button" data-action="model-detail" data-model="${esc(m.id)}">${m.components?'套件详情':['llm','vision'].includes(m.type)?'启动参数':'管理模型'} →</button></div></article>`).join('')}</section>`;}).join('')}</div>`;
}
document.addEventListener('toggle',e=>{const id=e.target.dataset?.components;if(id){if(e.target.open)expandedModels.add(id);else expandedModels.delete(id);}},true);
function backendsPage(){const x=state.backends.xinference;return `${heading('运行后端','连接本机推理服务，统一查看状态与已加载模型。','<button data-action="probe" class="primary">检查连接</button>')}<div class="backend-cards">${Object.entries(state.backends).map(([k,b])=>`<section class="panel"><div class="panel-head"><div class="backend-name"><span class="backend-icon">${k==='vllm'?'V':k==='xinference'?'X':'C'}</span><div><h2>${k==='vllm'?'vLLM · 默认 LLM':k==='xinference'?'Xinference · 统一管理':'ComfyUI'}</h2><small>${k==='vllm'?'WSL2 Worker · 通过 Xinference 服务':k==='xinference'?'模型生命周期与统一接口':'工作流服务与任务队列'}</small></div></div>${badge(b.online?'已连接':'未连接',b.online?'ok':'warn')}</div><div class="panel-body"><div class="endpoint">${esc(state.settings.backends[k].endpoint)}</div><div class="backend-detail">${esc(b.message)}${b.online?`<p>${k!=='comfyui'?'后端模型列表：'+(b.models?.length||0)+' 个':'运行任务：'+b.running+' · 排队任务：'+b.pending}</p>`:''}</div><div class="caption">检查时间 ${clock(b.checked_at)}</div><div class="actions section-space">${b.service?.installed?`<span class="caption">版本 ${esc(b.service.version)}</span>${!b.online&&k!=='vllm'?`<button data-action="backend_start" data-backend="${k}">启动</button>`:''}${b.service.managed&&k!=='vllm'?`<button data-action="backend_stop" data-backend="${k}">停止</button>`:''}`:''}${b.online?`<a class="small-button" href="${esc(state.settings.backends[k].endpoint)}" target="_blank" rel="noopener">打开界面</a>`:''}<button class="small-button" data-page="settings">连接设置</button></div></div></section>`).join('')}</div><section class="panel"><div class="panel-head"><h2>Xinference 模型列表</h2><small>由后端实时报告</small></div>${x.models?.length?`<div class="table-scroll"><table><thead><tr><th>模型 UID</th><th>名称</th><th>类型</th><th></th></tr></thead><tbody>${x.models.map(m=>`<tr><td>${esc(m.id)}</td><td>${esc(m.model_name||m.id)}</td><td>${esc(m.model_type||'—')}</td><td><button class="link-button" data-action="unload" data-uid="${esc(m.id)}">卸载</button></td></tr>`).join('')}</tbody></table></div>`:'<div class="empty"><div class="empty-icon">⌘</div><h3>暂无运行模型</h3><p>启动本机 Xinference 服务后，在模型库中为已下载的模型填写启动配置。</p></div>'}</section><div class="note">ComfyUI 模型可从模型页启停；生成任务继续在 ComfyUI 工作流中执行。已安装的后端可在此启动、停止；模型由你手动下载。</div>`;}
function jobsPage(){return `${heading('任务与记录','扫描、完整性校验、加载与卸载均保留执行结果。','<button data-action="clear-jobs">清空记录</button><a href="/api/export" download>导出记录</a>')}<section class="panel">${recentJobs(100)}</section><div class="note">清空记录会清理全部已结束任务，保留排队、等待和运行中的任务。运行操作串行执行；等待内存的加载任务可取消，卸载任务优先。服务重启后未完成任务标记为中断，不自动重试。</div>`;}
function settingsPage(){const s=state.settings;return `${heading('工作空间设置','配置本机后端与内存预留。模型与历史数据统一保存在工作空间。')}<form id="settings-form" class="settings-width"><section class="panel"><div class="panel-head"><h2>存储与资源</h2></div><div class="panel-body"><label class="field">模型根目录<input value="${esc(state.root)}" readonly><small>目录随管理程序位置解析；启动参数 --root 可指定其他工作空间。</small></label><label class="field">刷新频率<select name="refresh-seconds">${refreshOptions.map(([seconds,label])=>`<option value="${seconds}" ${seconds===(s.refresh_seconds??1)?'selected':''}>${label}（${seconds} 秒）</option>`).join('')}</select></label><label class="field">GPU 预留空间（GiB）<input name="reserve" type="number" min="2" max="64" step="1" value="${s.reserve_gpu_gib}" required><small>加载预算另需包含模型权重、上下文缓存和运行时开销。</small></label><label class="field">系统保留可用内存（GiB）<input name="system-reserve" type="number" min="4" max="64" step="1" value="${s.reserve_system_gib}" required><small>默认 16 GiB，给 Windows、CPU 侧模型加载和其他程序留出余量。</small></label><div class="note">仅控制从本管理器提交的加载操作。外部程序仍可能占用 GPU，预算检查不能保证推理过程中不会超出内存。</div></div></section><section class="panel"><div class="panel-head"><h2>后端连接</h2></div><div class="panel-body">${Object.entries(s.backends).map(([k,b])=>`<label class="field">${k==='vllm'?'vLLM · 默认 LLM':k==='xinference'?'Xinference · 统一管理':'ComfyUI'} 地址<input name="${k}-endpoint" value="${esc(b.endpoint)}" required></label><label class="check"><input name="${k}-enabled" type="checkbox" ${b.enabled?'checked':''}>启用连接检查</label><br>`).join('')}<p class="subtitle">仅接受 localhost / 127.0.0.1 / ::1 的 HTTP 地址。已配置的 Xinference 使用本机专用密钥，密钥不在页面中展示。</p></div></section><button class="primary" type="submit">保存设置</button><span class="dot-divider">·</span><span class="caption">历史保留 7 天</span></form>`;}
let renderedJobsKey=null;
function render(){if(!state)return;const jobsKey=page==='jobs'?JSON.stringify(state.jobs):null;if(page==='jobs'&&renderedJobsKey===jobsKey)return;renderedJobsKey=jobsKey;$('#breadcrumb').textContent=labels[page];document.querySelectorAll('nav .nav').forEach(n=>{n.classList.toggle('active',n.dataset.page===page);n.setAttribute('aria-current',n.dataset.page===page?'page':'false');});$('#nav-count').textContent=state.models.filter(m=>!m.missing).length;$('#root-label').textContent=state.root;$('#page').innerHTML=({overview,models:modelsPage,backends:backendsPage,jobs:jobsPage,settings:settingsPage}[page])();if(page==='overview')drawChart();}
function drawChart(){
 const rows=history.length?history:[state?.telemetry].filter(Boolean);
 drawHistoryChart('#resource-chart',rows,[
  {color:'#0b8577',label:'专用显存占用率',unit:'%',value:r=>{const g=r.gpus?.[0];return g?.total_bytes&&Number.isFinite(g.used_bytes)?g.used_bytes/g.total_bytes*100:null;}},
  {color:'#6b8dc5',label:'GPU 利用率',unit:'%',value:r=>r.gpus?.[0]?.utilization}
 ],100);
 for(const metric of [
  {key:'power',field:'power_w',label:'GPU 功耗',unit:'W',step:10,color:'#be832c'}
 ]){
  const value=r=>r.gpus?.[0]?.[metric.field];
  const values=rows.map(value).filter(Number.isFinite);
  const top=metric.max??Math.max(metric.step,Math.ceil(Math.max(0,...values)/metric.step)*metric.step);
  const label=$('#'+metric.key+'-history-scale');
  if(label)label.textContent=values.length?'0–'+top+' '+metric.unit:'暂无读数';
  drawHistoryChart('#'+metric.key+'-history-chart',rows,[{...metric,value}],top);
 }
}
function drawHistoryChart(selector,rows,series,top){
 const canvas=$(selector);if(!canvas)return;
 const rect=canvas.getBoundingClientRect(),dpr=devicePixelRatio||1;
 if(rect.width<=0||rect.height<=0)return;
 canvas.width=rect.width*dpr;canvas.height=rect.height*dpr;
 const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
 const w=rect.width,h=rect.height,pad=43,bottom=h-24,plotHeight=h-34;
 ctx.font='10px Segoe UI';ctx.lineWidth=1;
 for(const v of [0,top/4,top/2,top*3/4,top]){
  const y=bottom-plotHeight*v/top;
  ctx.strokeStyle='#dce6e3';ctx.beginPath();ctx.moveTo(pad,y);ctx.lineTo(w-5,y);ctx.stroke();
  ctx.fillStyle='#8c9ba5';ctx.textAlign='right';ctx.fillText(String(v),pad-7,y+3);
 }
 for(let i=0;i<=10;i++){
  const x=pad+(w-pad-5)*i/10;
  ctx.strokeStyle='#dce6e3';ctx.beginPath();ctx.moveTo(x,bottom-plotHeight);ctx.lineTo(x,bottom);ctx.stroke();
 }
 ctx.textAlign='left';
 const start=rows[0]?.ts,end=rows.at(-1)?.ts;
 const xAt=ts=>pad+(w-pad-5)*(ts-start)/(end-start||1);
 for(const item of series){
  ctx.strokeStyle=item.color;ctx.lineWidth=2;ctx.beginPath();let prev=null;
  for(const r of rows){
   const v=item.value(r);if(!Number.isFinite(v)){prev=null;continue;}
   const x=xAt(r.ts),y=bottom-plotHeight*Math.max(0,Math.min(top,v))/top;
   if(prev===null||r.ts-prev>70)ctx.moveTo(x,y);else ctx.lineTo(x,y);
   prev=r.ts;
  }
  ctx.stroke();
  // Dots keep isolated readings visible without joining across missing data.
  ctx.fillStyle=item.color;
  for(const r of rows){const v=item.value(r);if(Number.isFinite(v)){ctx.beginPath();ctx.arc(xAt(r.ts),bottom-plotHeight*Math.max(0,Math.min(top,v))/top,1.5,0,Math.PI*2);ctx.fill();}}
 }
 ctx.fillStyle='#8c9ba5';
 if(!rows.some(r=>series.some(s=>Number.isFinite(s.value(r))))){ctx.fillText('暂无有效历史读数',pad+10,h/2);}
 if(rows.length){
  const label=t=>new Date(t*1000).toLocaleTimeString('zh-CN',{hour12:false});
  ctx.fillText(label(start),pad,h-3);ctx.textAlign='right';ctx.fillText(label(end),w-3,h-3);
 }
 canvas.onmousemove=e=>{
  if(!rows.length)return;
  const bounds=canvas.getBoundingClientRect(),fraction=Math.max(0,Math.min(1,(e.clientX-bounds.left-pad)/(w-pad-5)));
  const ts=start+fraction*(end-start),r=rows.reduce((a,b)=>Math.abs(a.ts-ts)<Math.abs(b.ts-ts)?a:b);
  canvas.title=clock(r.ts)+'\n'+series.map(s=>{const v=s.value(r);return s.label+' '+(Number.isFinite(v)?v.toFixed(s.unit==='W'?2:0)+' '+s.unit:'—');}).join('\n');
 };
}
function openModel(id){selected=id;const m=state.models.find(m=>m.id===id);if(!m)return;if(m.components){openSuite(m);return;}if((!state.settings.profiles[id]&&['llm','vision'].includes(m.type))||state.settings.profiles[id]?.parameters?.model_type==='LLM'){openLLMProfile(m);return;}const p=state.settings.profiles[id]||{uid:'local-'+id.slice(0,8),estimated_gpu_gib:Math.ceil(m.bytes/1073741824*1.2+4),parameters:{model_name:'',model_type:'LLM',model_engine:'llama.cpp',model_format:'ggufv2'}};$('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(m.name)}</h2><button class="close" data-action="close" aria-label="关闭">×</button></div><div class="dialog-body"><div class="pills">${badge(kinds[m.type]||m.type)}${badge(m.format)}${badge(fileSize(m.bytes))}</div><dl class="detail-list"><dt>位置</dt><dd>${esc(state.root+'\\'+m.path)}</dd><dt>来源</dt><dd>${esc(m.source||'未标注')}</dd><dt>版本</dt><dd>${esc(m.version||'未标注')}</dd><dt>文件状态</dt><dd>${m.missing?'缺失':m.complete?'已索引；未验证模型语义与推理能力':'缺少分片'}</dd></dl><h3>权重文件</h3><pre class="file-list">${esc(m.files.map(f=>f.path+'  '+fileSize(f.bytes)+(m.sha256?.[f.path]?'\nSHA256 '+m.sha256[f.path]:'')).join('\n'))}</pre><button class="small-button" data-action="hash" data-model="${m.id}" ${m.missing?'disabled':''}>计算 SHA-256</button><h3 class="section-space">Xinference 本地启动配置</h3><p class="subtitle">填写后端已支持的模型名称及参数。模型路径由索引自动传入。</p><form id="profile-form"><div class="form-grid"><label class="field">模型 UID<input name="uid" value="${esc(p.uid)}" required pattern="[a-zA-Z0-9_.-]+"></label><label class="field">自动 GPU 预算（GiB，保存时重新计算）<input name="budget" readonly type="number" min="0.1" max="512" step="0.1" value="${p.estimated_gpu_gib}" required></label></div><label class="field">启动参数 JSON<textarea name="parameters" rows="8" required>${esc(JSON.stringify(p.parameters,null,2))}</textarea><small>请按已安装 Xinference 版本填写；预算初值仅为权重大小估算。</small></label><div class="actions"><button class="primary" type="submit">保存配置</button><button type="button" data-action="load" data-model="${m.id}" ${m.missing||!m.complete?'disabled':''}>加载已保存配置</button></div></form></div>`;$('#model-dialog').showModal();}
async function refresh(){
 if(inflight)return;
 inflight=true;
 try{
  const previous=state;
  state=await api('/api/state');
  const seconds=state.settings.refresh_seconds??1;
  scheduleRefresh(seconds);
  const select=$('[name="refresh-seconds"]');
  if(select&&Number(select.value)===(previous?.settings.refresh_seconds??1))select.value=String(seconds);
  $('#connection').textContent='本地服务已连接';
  $('#connection-dot').classList.remove('off');
  $('#last-updated').textContent=new Date().toLocaleTimeString('zh-CN',{hour12:false});
  if(!$('#model-dialog').open&&(page!=='settings'||!previous)&&document.activeElement?.id!=='model-search')render();
 }catch(e){
  $('#connection').textContent='服务未连接';
  $('#connection-dot').classList.add('off');
  if(!state)$('#page').innerHTML='<div class="empty"><h3>无法连接本地管理服务</h3><p>请运行工作空间内的 start.ps1，然后刷新此页面。</p></div>';
 }finally{inflight=false;}
}
document.addEventListener('click',async e=>{const el=e.target.closest('[data-page],[data-action]');if(!el)return;try{if(el.dataset.page){page=el.dataset.page;location.hash=page;render();return;}const action=el.dataset.action;if(action==='open-voice'){await api('/api/voice-design/open',{model_id:el.dataset.model});toast('已打开语音界面');return;}
                if(action==='open-lora'){
    const win = window.open('', '_blank');
    try{
        const resp = await api('/api/tools/lora/open',{});
        win.location = resp.url;
    }catch(e){
        win.close();
        toast('打开 LoRA Studio 失败');
    }
    return;
}if(action==='copy-uid'){const uid=state.settings.profiles[el.dataset.model]?.uid;if(uid){await navigator.clipboard.writeText(uid);toast('模型 UID 已复制');}return;}if(action==='close')$('#model-dialog').close();if(action==='scan')await submitJob('scan');if(action==='probe')await submitJob('probe');if(action==='backend_start'||action==='backend_stop')await submitJob(action,{backend:el.dataset.backend});if(action==='refresh'){await refresh();toast('已刷新');}if(action==='model-delete'){await openDeleteModel(el.dataset.model);return;}if(action==='model-detail')openModel(el.dataset.model);if(action==='model_start'||action==='model_stop'){const m=state.models.find(m=>m.id===el.dataset.model);if(action==='model_start'&&m.runtime?.needs_profile)openModel(m.id);else await submitJob(action,{model_id:m.id});}if(action==='hash'){await submitJob('hash',{model_id:el.dataset.model});$('#model-dialog').close();}if(action==='load'){await submitJob('load',{model_id:el.dataset.model});$('#model-dialog').close();}if(action==='unload'){await submitJob('unload',{uid:el.dataset.uid});}if(action==='clear-jobs'){if(!confirm('清空全部已结束任务及其阶段记录？排队、等待和运行中的任务会保留。'))return;const result=await api('/api/jobs/clear',{});await refresh();toast('已清理 '+result.deleted+' 条任务记录');return;}if(action==='cancel'){await api('/api/jobs/cancel',{id:el.dataset.job});await refresh();}if(action==='job-detail'){const j=state.jobs.find(j=>j.id===el.dataset.job);$('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(jobNames[j.kind])}</h2><button class="close" data-action="close" aria-label="关闭">×</button></div><div class="dialog-body"><p>${esc(j.message)}</p><pre class="file-list">${esc(JSON.stringify(j,null,2))}</pre></div>`;$('#model-dialog').showModal();}}catch(err){toast(err.message);}});
document.addEventListener('input',e=>{if(e.target.id==='model-search'){search=e.target.value;$('#model-list').innerHTML=modelRows();}});
document.addEventListener('click',e=>{const button=e.target.closest('[data-category]');if(button){typeFilter=button.dataset.category;$('#category-nav').innerHTML=categoryNav();$('#model-list').innerHTML=modelRows();}});
document.addEventListener('submit',async e=>{e.preventDefault();try{const f=new FormData(e.target);if(e.target.id==='settings-form'){const backends={};for(const k of ['xinference','comfyui','vllm'])backends[k]={endpoint:f.get(k+'-endpoint'),enabled:f.has(k+'-enabled')};await api('/api/settings',{refresh_seconds:Number(f.get('refresh-seconds')),reserve_gpu_gib:Number(f.get('reserve')),reserve_system_gib:Number(f.get('system-reserve')),backends});toast('设置已保存');await refresh();}if(e.target.id==='profile-form'){await api('/api/profile',{model_id:selected,uid:f.get('uid'),estimated_gpu_gib:Number(f.get('budget')),parameters:JSON.parse(f.get('parameters'))});toast('启动配置已保存');await refresh();}}catch(err){toast(err.message);}});
window.addEventListener('resize',drawChart);
window.addEventListener('hashchange',()=>{const next=location.hash.slice(1);if(labels[next]&&next!==page){page=next;render();}});
async function refreshHistory(){try{history=await api('/api/history');if(page==='overview')drawChart();}catch{}}
(async()=>{page=labels[location.hash.slice(1)]?location.hash.slice(1):'overview';scheduleRefresh(5);await refresh();render();await refreshHistory();setInterval(refreshHistory,30000);})();

function openSuite(m){selected=m.id;$('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(m.name)}</h2><button class="close" data-action="close" aria-label="关闭">×</button></div><div class="dialog-body"><p>${esc(m.format)} · ${esc(m.quantization)} · ${fileSize(m.bytes)}</p>${componentRows(m)}${m.backend==='qwen_tts_gui'?voiceButton(m):`<p class="subtitle">在 ComfyUI 工作流中选择对应组件。已索引表示文件存在，尚未验证推理。</p><div class="actions"><a class="small-button" href="${esc(state.settings.backends.comfyui.endpoint)}" target="_blank" rel="noopener">打开 ComfyUI</a></div>`}<div class="actions"><button class="small-button" data-action="hash" data-model="${esc(m.id)}" ${m.missing||!m.complete?'disabled':''}>计算 SHA-256</button></div></div>`;$('#model-dialog').showModal();}

function voiceButton(m){return `<button class="primary" data-action="open-voice" data-model="${esc(m.id)}" ${m.complete&&!m.missing?'':'disabled'}>打开语音界面</button>`;}
function modelControls(m){return modelRuntimeControls(m)+`<div class="actions"><button data-action="model-delete" data-model="${esc(m.id)}">删除模型</button></div>`;}
function modelRuntimeControls(m){if(m.backend==='qwen_tts_gui')return voiceButton(m);const r=m.runtime||{};return `<p class="model-runtime" data-runtime="${esc(m.id)}">${badge(r.label||'等待状态',r.state==='running'?'ok':'')}${r.error?`<small>${esc(r.error)}</small>`:''}</p><div class="actions"><button class="primary" data-action="model_start" data-model="${esc(m.id)}" ${r.can_start?'':'disabled'}>${r.needs_profile?'配置启动':'启动模型'}</button><button data-action="model_stop" data-model="${esc(m.id)}" ${r.can_stop?'':'disabled'}>停止模型</button></div>`;}

async function openDeleteModel(id){
 const modal=$('#model-dialog');
 const model=state.models.find(m=>m.id===id);
 $('#dialog-content').innerHTML=`<div class="dialog-head"><h2>确认删除模型</h2><button data-action="close" aria-label="关闭">×</button></div><div class="dialog-body"><h3>${esc(model?.name||'')}</h3><p id="delete-preview-status" role="status">正在检查后端状态和模型文件，请稍候…</p><button data-action="close">取消</button></div>`;
 const pending=$('#delete-preview-status');
 modal.showModal();
 let plan;
 try{plan=await api('/api/models/delete-preview',{model_id:id});}
 catch(e){if(modal.open&&pending.isConnected){pending.setAttribute('role','alert');pending.textContent='暂时无法删除：'+e.message;}return;}
 if(!modal.open||!pending.isConnected)return;
 $('#dialog-content').innerHTML=`<div class="dialog-head"><h2>确认删除模型</h2><button data-action="close" aria-label="关闭">×</button></div><div class="dialog-body"><h3>${esc(plan.name)}</h3><p>将永久删除 ${plan.files.length} 个文件，约 ${fileSize(plan.bytes)}，并移除启动配置。文件不进入回收站。</p><p>${esc(plan.path)}</p><pre class="file-list">${esc(plan.files.map(f=>f.path).join('\n'))}</pre>${plan.retained.length?`<p>以下共用组件将保留：</p><pre class="file-list">${esc(plan.retained.join('\n'))}</pre>`:''}<label class="field">请输入完整模型名称以确认<input id="delete-model-name" autocomplete="off" spellcheck="false"></label><p id="delete-model-error" role="alert"></p><div class="actions"><button data-action="close">取消</button><button id="delete-model-confirm" type="button" disabled>永久删除</button></div></div>`;
 const input=$('#delete-model-name'),button=$('#delete-model-confirm');let busy=false;
 input.addEventListener('input',()=>button.disabled=busy||input.value!==plan.name);
 button.addEventListener('click',async()=>{if(busy)return;busy=true;button.disabled=true;input.disabled=true;try{await api('/api/models/delete',{model_id:id,confirmation_name:input.value,confirmation_token:plan.confirmation_token});$('#model-dialog').close();await refresh();toast('模型已删除');}catch(e){$('#delete-model-error').textContent=e.message;}finally{busy=false;input.disabled=false;button.disabled=input.value!==plan.name;}});
 input.focus();
}
