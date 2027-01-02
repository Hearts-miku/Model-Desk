'use strict';
function launchFiles(m){return `<details class="launch-section"><summary>${tr('权重文件与校验')}</summary><pre class="file-list">${esc(m.files.map(f=>f.path+'  '+fileSize(f.bytes)+(m.sha256?.[f.path]?'\nSHA256 '+m.sha256[f.path]:'')).join('\n'))}</pre><button type="button" data-action="hash" data-model="${esc(m.id)}" ${m.missing?'disabled':''}>${tr('计算 SHA-256')}</button></details>`;}
function launchFieldText(value){return value===undefined?'':typeof value==='string'?value:JSON.stringify(value);}
function launchFieldInput(f,p){
 const value=launchFieldText(f.key==='gpu_idx'&&Array.isArray(p[f.key])?p[f.key][0]:(p[f.key]===undefined?f.default:p[f.key])), id='launch-'+f.key;
 let input;
 if(f.kind==='bool')input=`<select id="${id}" data-launch-field="${f.key}">${[['',tr('后端默认（不传入）')],['true',tr('启用')],['false',tr('禁用')]].map(([v,t])=>`<option value="${v}" ${value===v?'selected':''}>${t}</option>`).join('')}</select>`;
 else if(f.choices)input=`<select id="${id}" data-launch-field="${f.key}" ${f.required?'required':''}>${(f.choice_labels?f.choices:['',...f.choices]).map(v=>`<option value="${esc(v)}" ${value===v?'selected':''}>${esc(tr(f.choice_labels?.[v]||v||'后端默认（不传入）'))}</option>`).join('')}</select>`;
  else input=`<input id="${id}" data-launch-field="${f.key}" value="${esc(value)}" ${f.required?'required':''} ${f.choices?`list="${id}-options"`:''} placeholder="${f.required?tr('必填'):tr('留空沿用后端默认')}">${f.choices?`<datalist id="${id}-options">${f.choices.map(v=>`<option value="${esc(v)}"></option>`).join('')}</datalist>`:''}`;
 const warning=f.key==='ngram_table_placement'?'<small id="launch-ngram-warning" class="note warn" role="status" hidden></small>':'';
 return `<label class="field" data-launch-wrapper="${f.key}">${esc(tr(f.label))}<small>${esc(f.key)}</small>${input}${f.hint?`<small>${esc(tr(f.hint))}</small>`:''}${warning}</label>`;
}
function updateLaunchEngine(){
 const engine=$('#launch-model_engine').value.trim().toLowerCase(), name=$('#launch-model_name').value.trim();
 for(const f of state.launch_schema.fields){const wrapper=document.querySelector(`[data-launch-wrapper="${f.key}"]`);wrapper.hidden=!!((f.engines.length&&!f.engines.some(e=>e.toLowerCase()===engine))||(f.models&&!f.models.includes(name)));}
 const section=$('#launch-engine-section');section.hidden=!state.launch_schema.fields.some(f=>f.engines.some(e=>e.toLowerCase()===engine));
}
function collectLaunchProfile(){
 const fields=state.launch_schema.fields;
 const parameters={...state.launch_schema.fixed_parameters,model_type:'LLM'};
 for(const f of fields){
  if(document.querySelector(`[data-launch-wrapper="${f.key}"]`).hidden)continue;
  const raw=document.querySelector(`[data-launch-field="${f.key}"]`).value.trim();
  if(!raw){if(f.required)throw new Error(tr('请填写 ')+f.key);continue;}
  let value=raw;
  if(f.kind==='json'||f.kind==='bool')value=JSON.parse(raw);
  else if(f.kind==='gpu')value=raw==='auto'?'auto':JSON.parse(raw);
  else if(f.kind==='int'||f.kind==='number'){
   value=raw==='null'?null:Number(raw);
   if(value!==null&&(!Number.isFinite(value)||(f.kind==='int'&&!Number.isInteger(value))))throw new Error(f.key+tr(' 必须是有效数值'));
  }else if(f.kind==='size')value=raw==='null'?null:/^\d+(\.\d+)?$/.test(raw)?Number(raw):raw;
  parameters[f.key]=value;
 }
 return {model_id:selected,uid:$('#launch-uid').value.trim(),parameters};
}
function openLLMProfile(m){
 const saved=state.settings.profiles[m.id], fields=state.launch_schema.fields;
 const p=saved?.parameters||(m.format==='GGUF'?{model_type:'LLM',model_name:'qwen3.8',model_engine:'llama.cpp',model_format:'ggufv2',model_size_in_billions:27,quantization:'Q4_K_M',context_length:4096,request_limits:1,n_gpu_layers:48,n_threads:8,enable_thinking:false}:{model_type:'LLM',model_name:'',model_engine:'vLLM',context_length:4096,request_limits:2,kv_cache_gib:1,model_format:'pytorch',enable_virtual_env:false});
 $('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(m.name)}${tr(' · LLM 启动配置')}</h2><button class="close" data-action="close" aria-label="${tr('关闭')}">×</button></div><form id="llm-profile-form"><div class="dialog-body"><button type="button" id="switch-engine">${tr('切换引擎（恢复已保存参数）')}</button><p class="path">${esc(modelLocation(m,m.path))}</p>${launchFiles(m)}<section class="launch-section" style="padding:12px"><strong>${tr('API 连接信息')}</strong><div class="form-grid"><div class="field"><label for="api-base-url">${tr('API 地址（只读）')}</label><div style="display:flex;gap:8px"><input style="min-width:0;flex:1" readonly id="api-base-url" value="${esc((m.native_endpoint||state.settings.backends.xinference.endpoint).replace(/\/+$/, '')+'/v1')}"><button type="button" id="copy-api-base-url">${tr('复制 URL')}</button></div></div><div class="field"><label for="launch-uid">${tr('模型 UID（保存并重新加载后生效）')}</label><div style="display:flex;gap:8px"><input style="min-width:0;flex:1" id="launch-uid" value="${esc(saved?.uid||'local-'+m.id.slice(0,8))}" required><button type="button" id="copy-launch-uid">${tr('复制模型 ID')}</button></div></div></div><p>${tr('Xinference 共享密钥（含模型读写权限）')} <button type="button" id="show-key">${tr('查看 API Key')}</button> <button type="button" id="copy-key">${tr('复制 API Key')}</button></p><pre id="service-key" hidden style="white-space:pre-wrap;overflow-wrap:anywhere"></pre></section><p class="note">${esc(tr(state.launch_schema.note))}</p><div class="form-grid"><label class="field">${tr('自动内存预算')}<div id="launch-budget">${gib((m.memory_estimate?.gpu_gib||0)*1073741824)}${tr(' GiB；修改参数后点击“计算预算”')}</div><small>${tr('按权重、上下文、并发和副本估算。已留余量，峰值可能更高。')}</small></label></div>${[...new Set(fields.map(f=>f.group))].map(group=>`<details class="launch-section" ${group==='引擎参数'?'id="launch-engine-section"':''} open><summary>${esc(tr(group))}</summary><div class="form-grid">${fields.filter(f=>f.group===group).map(f=>launchFieldInput(f,p)).join('')}</div></details>`).join('')}<details class="launch-section" id="launch-preview-section"><summary>${tr('最终启动请求预览')}</summary><pre id="launch-preview" class="file-list">${tr('点击“预览请求”验证并查看。')}</pre></details><p id="launch-feedback" role="status"></p></div><div class="launch-actions"><button type="button" id="launch-estimate-button">${tr('计算预算')}</button><button type="button" id="launch-preview-button">${tr('预览请求')}</button><button class="primary" type="submit">${tr('保存配置')}</button><button type="button" id="launch-save-start">${tr('保存并启动')}</button></div></form>`;
 $('#model-dialog').showModal();updateLaunchEngine();
 const toggleKey=$('#show-key'), keyBox=$('#service-key'), dialog=$('#model-dialog');
 async function readKey(){
   const result=await api('/api/profile/api-key',{model_id:m.id});
   if(!dialog.open||!keyBox.isConnected)return "";
   $('#api-base-url').value=result.endpoint.replace(/\/+$/, '')+'/v1';
   return result.api_key;
 }
 function bindCopy(selector,read){
  const button=$(selector),label=button.textContent;
  button.onclick=async()=>{
   button.disabled=true;
   try{
    const raw=read();
    const value=typeof raw==='string'?raw:await raw;
    if(!dialog.open||!button.isConnected)return;
    if(!value)button.textContent=tr('无可复制内容');
    else{await navigator.clipboard.writeText(value);button.textContent=tr('已复制');}
   }catch{button.textContent=tr('复制失败');}
   finally{setTimeout(()=>{button.textContent=label;button.disabled=false;},1600);}
  };
 }
 bindCopy('#copy-api-base-url',()=>$('#api-base-url').value);
 bindCopy('#copy-launch-uid',()=>$('#launch-uid').value.trim());
 bindCopy('#copy-key',readKey);
 function hideKey(){keyBox.textContent='';keyBox.hidden=true;toggleKey.textContent=tr('查看 API Key');}
 dialog.addEventListener('close',hideKey,{once:true});
 toggleKey.onclick=async()=>{
  if(!keyBox.hidden)return hideKey();
  toggleKey.disabled=true;
  let value;
  try{
   value=(await readKey())||tr('当前地址未配置密钥');
  }catch(error){value=error.message;}
  finally{toggleKey.disabled=false;}
  if(!dialog.open||!keyBox.isConnected)return;
  keyBox.textContent=value;
  keyBox.hidden=false;
  toggleKey.textContent=tr('隐藏 API Key');
 };
 $('#switch-engine').disabled=!saved||m.format==='GGUF'; $('#switch-engine').onclick=async()=>{try{await api('/api/profile/engine',{model_id:m.id,engine:p.model_engine==='vLLM'?'Transformers':'vLLM'});await refresh();$('#model-dialog').close();openLLMProfile(state.models.find(x=>x.id===m.id));}catch(e){$('#launch-feedback').textContent=e.message;}};
 const placement=$('#launch-ngram_table_placement'), warning=$('#launch-ngram-warning');
 let ngramCheck=0;
 async function updateNgramWarning(){
  const check=++ngramCheck;
  if(!placement||!warning)return;
  warning.hidden=true;
  warning.textContent='';
  if(placement.value!=='gpu'||placement.closest('[data-launch-wrapper]').hidden)return;
  try{
   const result=await api('/api/profile/ngram-check',{model_id:m.id});
   if(check!==ngramCheck||!dialog.open||!warning.isConnected||!result.warning)return;
   warning.textContent=tr(result.warning);
   warning.hidden=false;
  }catch{/* The advisory does not block the editor if the check is unavailable. */}
 }
 const updateEngineAndWarning=()=>{updateLaunchEngine();updateNgramWarning();};
 $('#launch-model_engine').addEventListener('input',updateEngineAndWarning);
 $('#launch-model_name').addEventListener('input',updateEngineAndWarning);
 if(placement&&warning){
  placement.setAttribute('aria-describedby',warning.id);
  placement.addEventListener('change',updateNgramWarning);
 }
 updateNgramWarning();
 const perform=async(mode)=>{const feedback=$('#launch-feedback');const buttons=$('#llm-profile-form').querySelectorAll('button');buttons.forEach(b=>b.disabled=true);try{
  const data=collectLaunchProfile();
  if(mode==='estimate'){const v=await api('/api/profile/estimate',data);$('#launch-budget').textContent=`GPU ${v.gpu_gib}${tr(' GiB · 提交 ')}${v.commit_gib}${tr(' GiB（均未加设置中的预留）')}`;feedback.textContent=`${tr('权重 ')}${v.weights_gib}${tr(' + 缓存 ')}${v.cache_gib}${tr(' + 运行余量 ')}${v.runtime_gib}${tr(' GiB；加载临时余量 ')}${v.host_loading_gib}${tr(' GiB。')}${v.warnings.map(uiMessage).join(tr('；'))}`;}else if(mode==='preview'){const payload=await api('/api/profile/preview',data);$('#launch-preview').textContent=JSON.stringify(payload,null,2);$('#launch-preview-section').open=true;feedback.textContent=tr('参数校验通过，未保存或启动。');}
  else {await api('/api/profile',data);feedback.textContent=tr('配置已保存，下次启动生效。');if(mode==='start'){await api('/api/jobs',{kind:'model_start',payload:{model_id:selected}});feedback.textContent=tr('已保存，启动已排队。');}await refresh();}
 }catch(e){feedback.textContent=e.message;}finally{buttons.forEach(b=>b.disabled=false);}};
 $('#launch-estimate-button').onclick=()=>perform('estimate');
 $('#launch-preview-button').onclick=()=>perform('preview');$('#launch-save-start').onclick=()=>perform('start');
 $('#llm-profile-form').onsubmit=e=>{e.preventDefault();perform('save');};
}
