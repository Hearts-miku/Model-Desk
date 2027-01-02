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
const clock = t => t ? new Date(t*1000).toLocaleString(document.documentElement.lang,{hour12:false}) : '—';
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
async function api(path,body){const opts=body?{method:'POST',headers:{'Content-Type':'application/json','X-Desk-Token':state?.token||''},body:JSON.stringify(body)}:{};const r=await fetch(path,opts);const data=await r.json();if(!r.ok)throw new Error(uiMessage(data.error)||tr('请求失败'));return data;}
async function submitJob(kind,payload={}){await api('/api/jobs',{kind,payload});toast(tr('任务已加入队列'));await refresh();}
function heading(title,sub,actions=''){return `<div class="page-heading"><div><div class="eyebrow">YOUR LOCAL AI WORKSPACE</div><h1>${title}</h1><p class="subtitle">${sub}</p></div><div class="actions">${actions}</div></div>`;}
function badge(text,cls=''){return `<span class="pill ${cls}">${esc(text)}</span>`;}
function meter(name,used,total){let value=Number.isFinite(used)&&total>0?Math.min(100,used/total*100):0;return `<div class="meter"><div class="meter-label"><span>${name}</span><span>${gib(used)} / ${gib(total)} GiB</span></div><progress max="100" value="${value}" aria-label="${name}"></progress></div>`;}
function backendLine(k,b){return `<div class="backend-line"><div class="backend-name"><span class="backend-icon">${k==='vllm'?'V':k==='xinference'?'X':'C'}</span><div><strong>${k==='vllm'?tr('vLLM · 默认 LLM'):k==='xinference'?tr('Xinference · 统一管理'):'ComfyUI'}</strong><small>${k==='vllm'?tr('Xinference Worker · Transformers 备用'):k==='xinference'?tr('多类型模型服务'):tr('图像 · 视频 · 音频工作流')}</small></div></div>${badge(b.online?tr('已连接'):tr('未连接'),b.online?'ok':'warn')}</div>`;}
function emptyModels(){return `<div class="empty"><div class="empty-icon">▦</div><h3>${tr('模型库已准备好')}</h3><p>${tr('将模型放入分类目录后扫描，文件保留原位。')}</p><span class="path">${esc(state.root)}\\shared</span><p><button data-action="scan" class="primary small-button">${tr('扫描本地模型')}</button></p></div>`;}
function jobProgress(job){
  const {state,percent}=job;
  if(state==='running' && Number.isInteger(percent))return `<progress aria-label="${tr('任务执行进度')}" max="100" value="${percent}"></progress>`;
  if(state==='running'||state==='waiting')return `<progress class="job-active" aria-label="${tr('任务执行进度')}"></progress>`;
  if(state==='queued'||state==='succeeded')return `<progress aria-label="${tr('任务执行进度')}" max="100" value="${state==='succeeded'?100:0}"></progress>`;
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
  const previous=j.result?.verified_in_model_list?tr('任务结果：已核对后端模型列表'):j.result?.load_seconds!=null?`${tr('任务结果：加载 ')}${j.result.load_seconds}${tr(' 秒 · Worker ')}${j.result.worker}`:'';
  const entries=steps.map(s=>`<li><time>${esc(clock(s.ts))}</time> ${esc(uiMessage(s.label))}</li>`).join('');
  return `<details class="job-history" ${expandedJobs.has(j.id)?'open':''}><summary data-history="${esc(j.id)}">${tr('阶段与校验（')}${steps.length}${tr('）')}</summary><ol><li><time>${esc(clock(j.created))}</time>${tr(' 已加入队列')}</li>${entries}</ol>${steps.length?'':`<p>${tr('此记录暂无阶段时间')}</p><p>${esc(previous)}</p>`}<p>${esc(tr(states[j.state]?.[0]||j.state))} · ${esc(uiMessage(j.message))}</p></details>`;
}
function recentJobs(limit=5){const jobs=state.jobs.slice(0,limit);if(!jobs.length)return `<div class="empty"><p>${tr('暂时没有任务记录')}</p></div>`;return `<div class="table-scroll"><table><thead><tr><th>${tr('任务')}</th><th>${tr('状态')}</th><th>${tr('时间')}</th><th>${tr('结果 / 进度')}</th><th></th></tr></thead><tbody>${jobs.map(j=>{const s=states[j.state]||[j.state,''];return `<tr><td><strong>${esc(tr(jobNames[j.kind]||j.kind))}</strong><small>${esc(j.payload.model_id||j.payload.uid||j.id.slice(0,10))}</small></td><td>${badge(tr(s[0]),s[1])}</td><td>${esc(clock(j.updated))}</td><td class="job-message">${esc(uiMessage(j.message)||tr('等待执行'))}${jobProgress(j)}${jobHistory(j)}${j.kind==='scan'&&j.result?`<small>${tr('找到 ')}${j.result.found}${tr(' 套模型')}${j.result.warnings?.length?tr(' · 有扫描警告'):''}</small>`:''}</td><td><div class="row-actions"><button class="link-button" data-job="${j.id}" data-action="job-detail">${tr('详情')}</button>${['queued','waiting'].includes(j.state)?`<button class="link-button" data-job="${j.id}" data-action="cancel">${tr('取消')}</button>`:''}</div></td></tr>`;}).join('')}</tbody></table></div>`;}
function overview(){const t=state.telemetry,g=t.gpus?.[0]||{},mem=t.system_memory||{},disk=t.disk||{};const models=state.models.filter(m=>!m.missing);const online=Object.values(state.backends).filter(b=>b.online).length;const total=state.inventory?.bytes??models.reduce((a,m)=>a+m.bytes,0);return `${heading(tr('每个模型，各就其位。'),tr('管理模型，查看资源和任务。'),`<button data-action="refresh">${tr('刷新状态')}</button><button class="primary" data-action="scan">${tr('＋ 扫描模型库')}</button><button class="primary" data-action="open-lora">${tr('LoRA 后训练')}</button>`)}<details class="panel" id="token-stats" ${tokensCollapsed?"":"open"} ${llamaHTML?"":"hidden"}><summary style="cursor:pointer;padding:12px 16px;font-weight:600">${tr("Token 统计")} · <span id="token-count">${tokenCount}</span></summary><div id="llama-speed">${llamaHTML}</div></details><div class="cards"><div class="card"><div class="card-label"><span>${tr('本地模型')}</span><span>▦</span></div><div class="value">${models.length}<small>${tr('套模型')}</small></div><div class="caption">${tr('权重合计 ')}${fileSize(total)}</div></div><div class="card"><div class="card-label"><span>${tr('专用显存使用')}</span><span>◈</span></div><div class="value">${gib(g.used_bytes)}<small>/ ${gib(g.total_bytes)} GiB</small></div><div class="caption">${tr('GPU 专用内存（已用 / 总量）')}</div></div><div class="card"><div class="card-label"><span>${tr('模型盘剩余空间')}</span><span>◴</span></div><div class="value">${gib(disk.free_bytes)}<small>GiB</small></div><div class="caption">${tr('容量 ')}${gib(disk.total_bytes)} GiB</div></div><div class="card"><div class="card-label"><span>${tr('已连接后端')}</span><span>⌘</span></div><div class="value">${online}<small>/ ${Object.keys(state.backends).length}</small></div><div class="caption">${state.jobs.filter(j=>['queued','running','waiting'].includes(j.state)).length}${tr(' 个活动任务')}</div></div></div><div class="grid-two"><section class="panel"><div class="panel-head"><h2>${tr('资源概览')}</h2>${badge(tr('物理内存 ')+gib(state.hardware.physical_total_bytes)+' GiB')}</div><div class="panel-body"><div class="device-name">${esc(g.name||state.hardware.cpu||tr('正在识别硬件'))}</div>${meter(tr('专用显存'),g.used_bytes,g.total_bytes)}${meter(tr('系统可见内存'),mem.used_bytes,mem.total_bytes)}<p>${tr('提交内存余量 ')}${gib(mem.commit_available_bytes)}${tr(' GiB / 上限 ')}${gib(mem.commit_limit_bytes)} GiB</p><div class="legend"><span><i></i>${tr('专用显存占用率')}</span><span><i class="blue"></i>${tr('GPU 利用率')}</span><span>CPU ${pct(t.cpu_percent)}</span><span>${tr('GPU 核心频率 ')}${Number.isFinite(g.clock_graphics_mhz)?g.clock_graphics_mhz+' MHz':'—'}</span><span>${tr('GPU 功耗 ')}${Number.isFinite(g.power_w)?g.power_w+' W':'—'}</span><span>${Number.isFinite(g.temperature)?g.temperature+' °C':tr('温度 —')}</span></div><div class="chart-wrap"><canvas id="resource-chart" aria-label="${tr('专用显存占用率和 GPU 利用率历史，单位百分比')}" role="img"></canvas></div><div class="history-metric"><div class="meter-label"><span class="power-color">${tr('GPU 功耗')}</span><span id="power-history-scale">W</span></div><div class="chart-wrap metric-chart"><canvas id="power-history-chart" aria-label="${tr('GPU 功耗历史，单位 W')}" role="img"></canvas></div></div><div class="caption">${tr('每 30 秒存档，保留最近 240 次。空白表示缺少数据，悬停查看详情。')}</div>${t.errors?.length?`<div class="note warn section-space">${t.errors.map(uiMessage).map(esc).join('<br>')}</div>`:''}</div></section><section class="panel"><div class="panel-head"><h2>${tr('运行后端')}</h2><button class="link-button" data-page="backends">${tr('管理 →')}</button></div><div class="panel-body">${Object.entries(state.backends).map(([k,b])=>backendLine(k,b)).join('')}<div class="note section-space">${tr('后端离线时仍可管理文件、查看硬件状态。')}</div><h3 class="section-space">${tr('开始使用')}</h3><p class="subtitle">${tr('1. 手动下载模型到分类目录')}</p><p class="subtitle">${tr('2. 扫描并核对文件与分片')}</p><p class="subtitle">${tr('3. 连接后端，配置并加载模型')}</p><button class="small-button section-space" data-page="models">${tr('打开模型库 →')}</button></div></section></div><section class="panel"><div class="panel-head"><h2>${tr('最近任务')}</h2><button class="link-button" data-page="jobs">${tr('查看全部 →')}</button></div>${recentJobs()}</section>`;}
function categoryNav(){return `<div class="category-nav" aria-label="${tr('模型目录分类')}"><button data-category="" class="${!typeFilter?'selected':''}" aria-pressed="${!typeFilter}">${tr('全部 ')}<span>${state.models.length}</span></button>${state.model_categories.filter(c=>c.id!=='unknown'||c.count).map(c=>`<button data-category="${c.id}" class="${typeFilter===c.id?'selected':''}" aria-pressed="${typeFilter===c.id}" title="${esc(c.path)}">${esc(tr(c.name))} <span>${c.count}</span></button>`).join('')}</div>`;}
function modelsPage(){return `${heading(tr('模型库'),tr('按目录查看模型状态。'),`<a class="small-button" href="/api/export" download>${tr('导出清单')}</a><button class="primary" data-action="scan">${tr('扫描模型库')}</button>`)}<div class="toolbar"><input class="search" id="model-search" aria-label="${tr('搜索模型')}" placeholder="${tr('搜索名称、路径或格式…')}" value="${esc(search)}"></div><div id="category-nav">${categoryNav()}</div><section class="panel" id="model-list">${modelRows()}</section><div class="note">${tr('按一级目录分类，可在设置中添加目录。')}</div>`;}
const expandedModels = new Set();
function modelLocation(m,path){return m.model_root?path:state.root+'\\'+path;}
function componentRows(m){return `<div class="component-list">${(m.components||[]).map(c=>`<div class="component-item"><strong>${esc(tr(c.role))}</strong><span>${c.missing||m.missing?badge(tr('文件缺失'),'fail'):fileSize(c.bytes)}</span><div>${esc(c.name)}</div><small>${esc(modelLocation(m,c.path))}</small></div>`).join('')}</div>`;}
function modelUidRow(m){
 if(!['native','xinference','vllm'].includes(m.runtime?.backend||m.backend||'xinference'))return '';
 const uid=state.settings.profiles[m.id]?.uid||'';
 return `<div class="caption">${tr('API：')}${esc(m.native_endpoint||state.settings.backends[m.runtime?.backend||"xinference"].endpoint)}/v1</div><div class="model-uid"><span>${tr('模型 UID：')}<code>${esc(uid||tr('未配置'))}</code></span><button class="small-button" data-action="copy-uid" data-model="${esc(m.id)}" ${uid?'':'disabled'} title="${tr('复制 API 请求的 model 值')}">${tr('复制 UID')}</button></div>`;
}
function modelRows(){
 const rows=state.models.filter(m=>(!typeFilter||m.directory_category===typeFilter)&&`${m.name} ${m.path} ${m.format} ${JSON.stringify(m.components||[])}`.toLowerCase().includes(search.toLowerCase()));
 if(!rows.length){const c=state.model_categories.find(c=>c.id===typeFilter);return `<div class="empty"><h3>${!search&&c?tr('此分类暂无模型'):tr('没有匹配的模型')}</h3><p>${c?.path?tr('安装目录：')+esc(state.root+'/'+c.path):tr('模型放入 shared 分类目录后，点击扫描。')}</p></div>`;}
 const live=state.models.filter(m=>!m.missing),count=live.reduce((n,m)=>n+(m.components?.length||0),0);
 return `<div class="panel-head"><strong>${live.length}${tr(' 套模型 · 包含 ')}${count}${tr(' 个组件')}</strong></div><div class="suite-grid">${state.model_categories.map(c=>{const group=rows.filter(m=>m.directory_category===c.id);if(!group.length)return '';return `<section class="model-category-group" data-category-group="${c.id}"><div class="category-heading"><h2>${esc(tr(c.name))} <small>${group.length}${tr(' 套模型')}</small></h2><span>${esc(c.path)}</span></div>${group.map(m=>`<article class="suite-card" data-model-card="${esc(m.id)}"><h3>${esc(m.name)}</h3><div class="pills">${badge(tr(kinds[m.directory_category]||m.directory_category))}${badge(m.format)}${badge(tr(m.quantization))}${badge(fileSize(m.bytes))}</div><p>${badge(m.missing?tr('文件缺失'):m.complete?(m.components?tr('组件齐全 · 已索引'):tr('已索引')):(m.components?tr('组件缺失'):tr('分片缺失')),m.missing?'fail':m.complete?'ok':'warn')}</p>${modelControls(m)}${modelUidRow(m)}${m.components?`<details data-components="${esc(m.id)}" ${expandedModels.has(m.id)?'open':''}><summary>${tr('包含 ')}${m.components.length}${tr(' 个组件 · 展开查看')}</summary>${componentRows(m)}</details>${m.model_root?'<small>'+esc(m.path)+'</small>':''}`:`<small>${esc(m.path)}</small>`}<div class="actions section-space"><button class="link-button" data-action="model-detail" data-model="${esc(m.id)}">${m.components?tr('套件详情'):['llm','vision'].includes(m.type)?tr('启动参数'):tr('管理模型')} →</button></div></article>`).join('')}</section>`;}).join('')}</div>`;
}
document.addEventListener('toggle',e=>{const id=e.target.dataset?.components;if(id){if(e.target.open)expandedModels.add(id);else expandedModels.delete(id);}},true);
function backendsPage(){const x=state.backends.xinference;return `${heading(tr('运行后端'),tr('查看本机后端和已加载模型。'),`<button data-action="probe" class="primary">${tr('检查连接')}</button>`)}<div class="backend-cards">${Object.entries(state.backends).map(([k,b])=>`<section class="panel"><div class="panel-head"><div class="backend-name"><span class="backend-icon">${k==='vllm'?'V':k==='xinference'?'X':'C'}</span><div><h2>${k==='vllm'?tr('vLLM · 默认 LLM'):k==='xinference'?tr('Xinference · 统一管理'):'ComfyUI'}</h2><small>${k==='vllm'?tr('WSL2 Worker · 通过 Xinference 服务'):k==='xinference'?tr('模型生命周期与统一接口'):tr('工作流服务与任务队列')}</small></div></div>${badge(b.online?tr('已连接'):tr('未连接'),b.online?'ok':'warn')}</div><div class="panel-body"><div class="endpoint">${esc(state.settings.backends[k].endpoint)}</div><div class="backend-detail">${esc(uiMessage(b.message))}${b.online?`<p>${k!=='comfyui'?tr('后端模型列表：')+(b.models?.length||0)+tr(' 个'):tr('运行任务：')+b.running+tr(' · 排队任务：')+b.pending}</p>`:''}</div><div class="caption">${tr('检查时间 ')}${clock(b.checked_at)}</div><div class="actions section-space">${b.service?.installed?`<span class="caption">${tr('版本 ')}${esc(b.service.version)}</span>${!b.online&&k!=='vllm'?`<button data-action="backend_start" data-backend="${k}">${tr('启动')}</button>`:''}${b.service.managed&&k!=='vllm'?`<button data-action="backend_stop" data-backend="${k}">${tr('停止')}</button>`:''}`:''}${b.online?`<a class="small-button" href="${esc(state.settings.backends[k].endpoint)}" target="_blank" rel="noopener">${tr('打开界面')}</a>`:''}<button class="small-button" data-page="settings">${tr('连接设置')}</button></div></div></section>`).join('')}</div><section class="panel"><div class="panel-head"><h2>${tr('Xinference 模型列表')}</h2><small>${tr('由后端实时报告')}</small></div>${x.models?.length?`<div class="table-scroll"><table><thead><tr><th>${tr('模型 UID')}</th><th>${tr('名称')}</th><th>${tr('类型')}</th><th></th></tr></thead><tbody>${x.models.map(m=>`<tr><td>${esc(m.id)}</td><td>${esc(m.model_name||m.id)}</td><td>${esc(m.model_type||'—')}</td><td><button class="link-button" data-action="unload" data-uid="${esc(m.id)}">${tr('卸载')}</button></td></tr>`).join('')}</tbody></table></div>`:`<div class="empty"><div class="empty-icon">⌘</div><h3>${tr('暂无运行模型')}</h3><p>${tr('启动 Xinference，在模型库配置已下载的模型。')}</p></div>`}</section><div class="note">${tr('在此启停已安装的后端。手动下载模型，在模型页启停，在 ComfyUI 工作流中生成。')}</div>`;}
function jobsPage(){return `${heading(tr('任务与记录'),tr('查看扫描、校验、加载和卸载结果。'),`<button data-action="clear-jobs">${tr('清空记录')}</button><a href="/api/export" download>${tr('导出记录')}</a>`)}<section class="panel">${recentJobs(100)}</section><div class="note">${tr('仅清空已结束的记录。任务逐个执行，优先卸载。等待内存时可取消加载。服务重启后，未完成的任务标为中断，需手动重试。')}</div>`;}
function modelRootRow(path=''){
 return `<div class="model-root-row"><input name="extra-model-root" aria-label="${tr('额外模型根目录')}" placeholder="E:\\Models" spellcheck="false" value="${esc(path)}" required><button type="button" data-action="remove-root">${tr('移除')}</button></div>`;
}
let savedModelRoots=[];
function modelRootsPanel(s){
 savedModelRoots=s.extra_model_roots||[];
 return `<section class="panel">
  <div class="panel-head"><h2>${tr('模型根目录')}</h2><button type="button" data-action="add-root">${tr('添加目录')}</button></div>
  <div class="panel-body">
   <label class="field">${tr('默认模型目录')}<input value="${esc(state.root)}\\shared" readonly></label>
   <div class="field">${tr('额外模型根目录')}<div id="extra-model-roots">${(s.extra_model_roots||[]).map(modelRootRow).join('')}</div>
    <small>${tr('选择含 llm、image 等子目录的本机目录。保存后自动扫描，重启 ComfyUI 后生效。移除目录会保留文件。')}</small>
   </div>
  </div>
 </section>`;
}
function settingsPage(){const s=state.settings;return `${heading(tr('工作空间设置'),tr('模型目录、后端与内存预留'))}<form id="settings-form" class="settings-width">${modelRootsPanel(s)}<section class="panel"><div class="panel-head"><h2>${tr('存储与资源')}</h2></div><div class="panel-body"><label class="field">${tr('刷新频率')}<select name="refresh-seconds">${refreshOptions.map(([seconds,label])=>`<option value="${seconds}" ${seconds===(s.refresh_seconds??1)?'selected':''}>${tr(label)}${tr('（')}${seconds}${tr(' 秒）')}</option>`).join('')}</select></label><label class="field">${tr('GPU 预留空间（GiB）')}<input name="reserve" type="number" min="2" max="64" step="1" value="${s.reserve_gpu_gib}" required><small>${tr('预算需另计权重、上下文缓存和运行开销。')}</small></label><label class="field">${tr('系统保留可用内存（GiB）')}<input name="system-reserve" type="number" min="4" max="64" step="1" value="${s.reserve_system_gib}" required><small>${tr('默认预留 16 GiB，供系统、CPU 加载模型和其他程序使用。')}</small></label><div class="note">${tr('仅检查工作台发起的加载。其他程序和推理峰值仍可能导致显存不足。')}</div></div></section><section class="panel"><div class="panel-head"><h2>${tr('后端连接')}</h2></div><div class="panel-body">${Object.entries(s.backends).map(([k,b])=>`<label class="field">${k==='vllm'?tr('vLLM · 默认 LLM'):k==='xinference'?tr('Xinference · 统一管理'):'ComfyUI'}${tr(' 地址')}<input name="${k}-endpoint" value="${esc(b.endpoint)}" required></label><label class="check"><input name="${k}-enabled" type="checkbox" ${b.enabled?'checked':''}>${tr('启用连接检查')}</label><br>`).join('')}<p class="subtitle">${tr('仅支持本机 HTTP（localhost、127.0.0.1、::1）。此页隐藏 Xinference 本机密钥。')}</p></div></section><button class="primary" type="submit">${tr('保存设置')}</button><span class="dot-divider">·</span><span class="caption">${tr('历史保留 7 天')}</span></form>`;}
let renderedJobsKey=null;
function render(){if(!state)return;const jobsKey=page==='jobs'?JSON.stringify(state.jobs):null;if(page==='jobs'&&renderedJobsKey===jobsKey)return;renderedJobsKey=jobsKey;$('#breadcrumb').textContent=tr(labels[page]);document.querySelectorAll('nav .nav').forEach(n=>{n.classList.toggle('active',n.dataset.page===page);n.setAttribute('aria-current',n.dataset.page===page?'page':'false');});$('#nav-count').textContent=state.models.filter(m=>!m.missing).length;$('#root-label').textContent=state.root;$('#page').innerHTML=({overview,models:modelsPage,backends:backendsPage,jobs:jobsPage,settings:settingsPage}[page])();if(page==='overview')drawChart();}
function drawChart(){
 const rows=history.length?history:[state?.telemetry].filter(Boolean);
 drawHistoryChart('#resource-chart',rows,[
  {color:'#0b8577',label:tr('专用显存占用率'),unit:'%',value:r=>{const g=r.gpus?.[0];return g?.total_bytes&&Number.isFinite(g.used_bytes)?g.used_bytes/g.total_bytes*100:null;}},
  {color:'#6b8dc5',label:tr('GPU 利用率'),unit:'%',value:r=>r.gpus?.[0]?.utilization}
 ],100);
 for(const metric of [
  {key:'power',field:'power_w',label:tr('GPU 功耗'),unit:'W',step:10,color:'#be832c'}
 ]){
  const value=r=>r.gpus?.[0]?.[metric.field];
  const values=rows.map(value).filter(Number.isFinite);
  const top=metric.max??Math.max(metric.step,Math.ceil(Math.max(0,...values)/metric.step)*metric.step);
  const label=$('#'+metric.key+'-history-scale');
  if(label)label.textContent=values.length?'0–'+top+' '+metric.unit:tr('暂无读数');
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
 if(!rows.some(r=>series.some(s=>Number.isFinite(s.value(r))))){ctx.fillText(tr('暂无有效历史读数'),pad+10,h/2);}
 if(rows.length){
  const label=t=>new Date(t*1000).toLocaleTimeString(document.documentElement.lang,{hour12:false});
  ctx.fillText(label(start),pad,h-3);ctx.textAlign='right';ctx.fillText(label(end),w-3,h-3);
 }
 canvas.onmousemove=e=>{
  if(!rows.length)return;
  const bounds=canvas.getBoundingClientRect(),fraction=Math.max(0,Math.min(1,(e.clientX-bounds.left-pad)/(w-pad-5)));
  const ts=start+fraction*(end-start),r=rows.reduce((a,b)=>Math.abs(a.ts-ts)<Math.abs(b.ts-ts)?a:b);
  canvas.title=clock(r.ts)+'\n'+series.map(s=>{const v=s.value(r);return s.label+' '+(Number.isFinite(v)?v.toFixed(s.unit==='W'?2:0)+' '+s.unit:'—');}).join('\n');
 };
}
function openModel(id){selected=id;const m=state.models.find(m=>m.id===id);if(!m)return;if(m.components){openSuite(m);return;}if((!state.settings.profiles[id]&&['llm','vision'].includes(m.type))||state.settings.profiles[id]?.parameters?.model_type==='LLM'){openLLMProfile(m);return;}const p=state.settings.profiles[id]||{uid:'local-'+id.slice(0,8),estimated_gpu_gib:Math.ceil(m.bytes/1073741824*1.2+4),parameters:{model_name:'',model_type:'LLM',model_engine:'llama.cpp',model_format:'ggufv2'}};$('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(m.name)}</h2><button class="close" data-action="close" aria-label="${tr('关闭')}">×</button></div><div class="dialog-body"><div class="pills">${badge(tr(kinds[m.type]||m.type))}${badge(m.format)}${badge(fileSize(m.bytes))}</div><dl class="detail-list"><dt>${tr('位置')}</dt><dd>${esc(modelLocation(m,m.path))}</dd><dt>${tr('来源')}</dt><dd>${esc(m.source||tr('未标注'))}</dd><dt>${tr('版本')}</dt><dd>${esc(m.version||tr('未标注'))}</dd><dt>${tr('文件状态')}</dt><dd>${m.missing?tr('缺失'):m.complete?tr('已索引；未验证模型语义与推理能力'):tr('缺少分片')}</dd></dl><h3>${tr('权重文件')}</h3><pre class="file-list">${esc(m.files.map(f=>f.path+'  '+fileSize(f.bytes)+(m.sha256?.[f.path]?'\nSHA256 '+m.sha256[f.path]:'')).join('\n'))}</pre><button class="small-button" data-action="hash" data-model="${m.id}" ${m.missing?'disabled':''}>${tr('计算 SHA-256')}</button><h3 class="section-space">${tr('Xinference 本地启动配置')}</h3><p class="subtitle">${tr('填写后端支持的模型名和参数，路径自动填入。')}</p><form id="profile-form"><div class="form-grid"><label class="field">${tr('模型 UID')}<input name="uid" value="${esc(p.uid)}" required pattern="[a-zA-Z0-9_.-]+"></label><label class="field">${tr('GPU 预算（GiB，只读，保存时重算）')}<input name="budget" readonly type="number" min="0.1" max="512" step="0.1" value="${p.estimated_gpu_gib}" required></label></div><label class="field">${tr('启动参数 JSON')}<textarea name="parameters" rows="8" required>${esc(JSON.stringify(p.parameters,null,2))}</textarea><small>${tr('参数须匹配本机 Xinference 版本。初始预算仅按权重估算。')}</small></label><div class="actions"><button class="primary" type="submit">${tr('保存配置')}</button><button type="button" data-action="load" data-model="${m.id}" ${m.missing||!m.complete?'disabled':''}>${tr('加载已保存配置')}</button></div></form></div>`;$('#model-dialog').showModal();}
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
  $('#connection').textContent=tr('本地服务已连接');
  $('#connection-dot').classList.remove('off');
  $('#last-updated').textContent=new Date().toLocaleTimeString(document.documentElement.lang,{hour12:false});
  if(!$('#model-dialog').open&&(page!=='settings'||!previous)&&document.activeElement?.id!=='model-search')render();
 }catch(e){
  $('#connection').textContent=tr('服务未连接');
  $('#connection-dot').classList.add('off');
  if(!state)$('#page').innerHTML=`<div class="empty"><h3>${tr('无法连接本地管理服务')}</h3><p>${tr('运行工作空间的 start.ps1 后刷新。')}</p></div>`;
 }finally{inflight=false;}
}
document.addEventListener('click',async e=>{const el=e.target.closest('[data-page],[data-action]');if(!el)return;try{if(el.dataset.page){page=el.dataset.page;location.hash=page;render();return;}const action=el.dataset.action;
 if(action==='add-root'){
  const rows=$('#extra-model-roots');
  rows.insertAdjacentHTML('beforeend',modelRootRow());
  rows.lastElementChild.querySelector('input').focus();
  return;
 }
 if(action==='remove-root'){el.closest('.model-root-row').remove();return;}
 if(action==='open-voice'){await api('/api/voice-design/open',{model_id:el.dataset.model});toast(tr('已打开语音界面'));return;}
                if(action==='open-lora'){
    const win = window.open('', '_blank');
    try{
        const resp = await api('/api/tools/lora/open',{});
        win.location = resp.url;
    }catch(e){
        win.close();
        toast(tr('打开 LoRA Studio 失败'));
    }
    return;
}if(action==='copy-uid'){const uid=state.settings.profiles[el.dataset.model]?.uid;if(uid){await navigator.clipboard.writeText(uid);toast(tr('模型 UID 已复制'));}return;}if(action==='close')$('#model-dialog').close();if(action==='scan')await submitJob('scan');if(action==='probe')await submitJob('probe');if(action==='backend_start'||action==='backend_stop')await submitJob(action,{backend:el.dataset.backend});if(action==='refresh'){await refresh();toast(tr('已刷新'));}if(action==='model-delete'){await openDeleteModel(el.dataset.model);return;}if(action==='model-detail')openModel(el.dataset.model);if(action==='model_start'||action==='model_stop'){const m=state.models.find(m=>m.id===el.dataset.model);if(action==='model_start'&&m.runtime?.needs_profile)openModel(m.id);else await submitJob(action,{model_id:m.id});}if(action==='hash'){await submitJob('hash',{model_id:el.dataset.model});$('#model-dialog').close();}if(action==='load'){await submitJob('load',{model_id:el.dataset.model});$('#model-dialog').close();}if(action==='unload'){await submitJob('unload',{uid:el.dataset.uid});}if(action==='clear-jobs'){if(!confirm(tr('清空已结束任务及其阶段记录？未结束的任务将保留。')))return;const result=await api('/api/jobs/clear',{});await refresh();toast(tr('已清理 ')+result.deleted+tr(' 条任务记录'));return;}if(action==='cancel'){await api('/api/jobs/cancel',{id:el.dataset.job});await refresh();}if(action==='job-detail'){const j=state.jobs.find(j=>j.id===el.dataset.job);$('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(tr(jobNames[j.kind]))}</h2><button class="close" data-action="close" aria-label="${tr('关闭')}">×</button></div><div class="dialog-body"><p>${esc(uiMessage(j.message))}</p><pre class="file-list">${esc(JSON.stringify(j,null,2))}</pre></div>`;$('#model-dialog').showModal();}}catch(err){toast(err.message);}});
document.addEventListener('input',e=>{if(e.target.id==='model-search'){search=e.target.value;$('#model-list').innerHTML=modelRows();}});
document.addEventListener('click',e=>{const button=e.target.closest('[data-category]');if(button){typeFilter=button.dataset.category;$('#category-nav').innerHTML=categoryNav();$('#model-list').innerHTML=modelRows();}});
document.addEventListener('submit',async e=>{e.preventDefault();try{const f=new FormData(e.target);if(e.target.id==='settings-form'){
 const backends={};
 for(const k of ['xinference','comfyui','vllm'])backends[k]={endpoint:f.get(k+'-endpoint'),enabled:f.has(k+'-enabled')};
 const roots=f.getAll('extra-model-root').map(path=>path.trim());
 const result=await api('/api/settings',{extra_model_roots:roots,previous_model_roots:savedModelRoots,
  refresh_seconds:Number(f.get('refresh-seconds')),reserve_gpu_gib:Number(f.get('reserve')),
  reserve_system_gib:Number(f.get('system-reserve')),backends});
 savedModelRoots=result.extra_model_roots||roots;
 toast(tr('设置已保存'));await refresh();
}if(e.target.id==='profile-form'){await api('/api/profile',{model_id:selected,uid:f.get('uid'),estimated_gpu_gib:Number(f.get('budget')),parameters:JSON.parse(f.get('parameters'))});toast(tr('启动配置已保存'));await refresh();}}catch(err){toast(err.message);}});
window.addEventListener('resize',drawChart);
window.addEventListener('hashchange',()=>{const next=location.hash.slice(1);if(labels[next]&&next!==page){page=next;render();}});
async function refreshHistory(){try{history=await api('/api/history');if(page==='overview')drawChart();}catch{}}
(async()=>{await initializeLanguage();page=labels[location.hash.slice(1)]?location.hash.slice(1):'overview';scheduleRefresh(5);await refresh();render();await refreshHistory();setInterval(refreshHistory,30000);})();

function openSuite(m){selected=m.id;$('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(m.name)}</h2><button class="close" data-action="close" aria-label="${tr('关闭')}">×</button></div><div class="dialog-body"><p>${esc(m.format)} · ${esc(tr(m.quantization))} · ${fileSize(m.bytes)}</p>${componentRows(m)}${m.backend==='qwen_tts_gui'?voiceButton(m):`<p class="subtitle">${tr('在 ComfyUI 工作流中选择组件。已索引仅表示文件存在，推理未验证。')}</p>`}<div class="actions"><button class="small-button" data-action="hash" data-model="${esc(m.id)}" ${m.missing||!m.complete?'disabled':''}>${tr('计算 SHA-256')}</button></div></div>`;$('#model-dialog').showModal();}

function voiceButton(m){return `<button class="primary" data-action="open-voice" data-model="${esc(m.id)}" ${m.complete&&!m.missing?'':'disabled'}>${tr('打开语音界面')}</button>`;}
function modelControls(m){if(m.model_root)return modelRuntimeControls(m);return modelRuntimeControls(m)+`<div class="actions"><button data-action="model-delete" data-model="${esc(m.id)}">${tr('删除模型')}</button></div>`;}
function modelRuntimeControls(m){if(m.backend==='qwen_tts_gui')return voiceButton(m);const r=m.runtime||{};const status=`<p class="model-runtime" data-runtime="${esc(m.id)}">${badge(uiMessage(r.label)||tr('等待状态'),r.state==='running'?'ok':'')}${r.error?`<small>${esc(uiMessage(r.error))}</small>`:''}</p>`;
 if(m.backend==='comfyui')return status+(r.show_release?`<div class="actions"><button data-action="model_stop" data-model="${esc(m.id)}" ${r.can_stop?'':'disabled'}>${tr('释放')}</button></div>`:'');
 return status+`<div class="actions"><button class="primary" data-action="model_start" data-model="${esc(m.id)}" ${r.can_start?'':'disabled'}>${r.needs_profile?tr('配置启动'):tr('启动模型')}</button><button data-action="model_stop" data-model="${esc(m.id)}" ${r.can_stop?'':'disabled'}>${tr('停止模型')}</button></div>`;}

async function openDeleteModel(id){
 const modal=$('#model-dialog');
 const model=state.models.find(m=>m.id===id);
 $('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${tr('确认删除模型')}</h2><button data-action="close" aria-label="${tr('关闭')}">×</button></div><div class="dialog-body"><h3>${esc(model?.name||'')}</h3><p id="delete-preview-status" role="status">${tr('正在检查后端和模型文件…')}</p><button data-action="close">${tr('取消')}</button></div>`;
 const pending=$('#delete-preview-status');
 modal.showModal();
 let plan;
 try{plan=await api('/api/models/delete-preview',{model_id:id});}
 catch(e){if(modal.open&&pending.isConnected){pending.setAttribute('role','alert');pending.textContent=tr('暂时无法删除：')+e.message;}return;}
 if(!modal.open||!pending.isConnected)return;
 $('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${tr('确认删除模型')}</h2><button data-action="close" aria-label="${tr('关闭')}">×</button></div><div class="dialog-body"><h3>${esc(plan.name)}</h3><p>${tr('将永久删除 ')}${plan.files.length}${tr(' 个文件，约 ')}${fileSize(plan.bytes)}${tr('，并移除启动配置。文件不进入回收站。')}</p><p>${esc(plan.path)}</p><pre class="file-list">${esc(plan.files.map(f=>f.path).join('\n'))}</pre>${plan.retained.length?`<p>${tr('以下共用组件将保留：')}</p><pre class="file-list">${esc(plan.retained.join('\n'))}</pre>`:''}<label class="field">${tr('请输入完整模型名称以确认')}<input id="delete-model-name" autocomplete="off" spellcheck="false"></label><p id="delete-model-error" role="alert"></p><div class="actions"><button data-action="close">${tr('取消')}</button><button id="delete-model-confirm" type="button" disabled>${tr('永久删除')}</button></div></div>`;
 const input=$('#delete-model-name'),button=$('#delete-model-confirm');let busy=false;
 input.addEventListener('input',()=>button.disabled=busy||input.value!==plan.name);
 button.addEventListener('click',async()=>{if(busy)return;busy=true;button.disabled=true;input.disabled=true;try{await api('/api/models/delete',{model_id:id,confirmation_name:input.value,confirmation_token:plan.confirmation_token});$('#model-dialog').close();await refresh();toast(tr('模型已删除'));}catch(e){$('#delete-model-error').textContent=e.message;}finally{busy=false;input.disabled=false;button.disabled=input.value!==plan.name;}});
 input.focus();
}

let llamaHTML='', readingLlama=false, tokensCollapsed=false, tokenCount=0;
try{tokensCollapsed=localStorage.getItem('tokensCollapsed')==='1';}catch{}
document.addEventListener('toggle',e=>{
 if(e.target.id!=='token-stats'||!e.target.isConnected)return;
 tokensCollapsed=!e.target.open;
 try{localStorage.setItem('tokensCollapsed',tokensCollapsed?'1':'0');}catch{}
},true);
setInterval(async()=>{
 if(readingLlama || document.hidden || !document.getElementById('token-stats'))return;
 readingLlama=true;
 try{
  const {rows}=await api('/api/llm/metrics');
  tokenCount=new Set(rows.map(r=>r.model)).size;
  llamaHTML=rows.sort((a,b)=>a.model.localeCompare(b.model)).map(r=>{
   const label=rows.filter(x=>x.label===r.label).length>1?r.label+' · '+r.model:r.label;
   const head=`<div class="panel-body" title="${esc(r.model+' · '+r.engine)}"><strong>${esc(label)}</strong>`;
   if(r.engine!=='llama.cpp')return head+'</div>';
   const series=[[tr('生成'),r.speed,r.curve,'#46b69a'],['Prefill',r.prefill,r.prefill_curve,'#e49a52']];
   const legend=series.map(([name,rate,,color])=>`<b style="color:${color}">${name} ${rate==null?'—':rate.toFixed(1)} tok/s</b>`).join('　');
   const peaks=series.map(([name,,values])=>name+' '+Math.max(0,...values).toFixed(1)+' tok/s');
   const lines=series.map(([,,values,color])=>{
    const peak=Math.max(1,...values);
    const points=values.map((v,j)=>[(60-values.length+j)*10,58-v*55/peak].join(',')).join(' ');
    return `<polyline points="${points}" fill="none" stroke="${color}" stroke-width="2" vector-effect="non-scaling-stroke"/>`;
   }).join('');
   return `${head}　${legend}<svg viewBox="0 0 600 60" width="100%" height="60" preserveAspectRatio="none"><title>${tr('独立缩放 · 60 秒峰值')} · ${peaks.join(' · ')}</title>${lines}</svg></div>`;
  }).join('');
 }catch{llamaHTML='';}
 finally{readingLlama=false;}
 const el=document.getElementById('token-stats');
 if(el){
  el.hidden=!llamaHTML;
  el.querySelector('#token-count').textContent=tokenCount;
  el.querySelector('#llama-speed').innerHTML=llamaHTML;
 }
},1000);
