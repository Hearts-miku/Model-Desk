'use strict';
function launchFiles(m){return `<details class="launch-section"><summary>权重文件与校验</summary><pre class="file-list">${esc(m.files.map(f=>f.path+'  '+fileSize(f.bytes)+(m.sha256?.[f.path]?'\nSHA256 '+m.sha256[f.path]:'')).join('\n'))}</pre><button type="button" data-action="hash" data-model="${esc(m.id)}" ${m.missing?'disabled':''}>计算 SHA-256</button></details>`;}
function launchFieldText(value){return value===undefined?'':typeof value==='string'?value:JSON.stringify(value);}
function launchFieldInput(f,p){
 const value=launchFieldText(f.key==='gpu_idx'&&Array.isArray(p[f.key])?p[f.key][0]:(p[f.key]===undefined?f.default:p[f.key])), id='launch-'+f.key;
 let input;
 if(f.kind==='bool')input=`<select id="${id}" data-launch-field="${f.key}">${[['','后端默认（不传入）'],['true','启用'],['false','禁用']].map(([v,t])=>`<option value="${v}" ${value===v?'selected':''}>${t}</option>`).join('')}</select>`;
 else if(f.choices)input=`<select id="${id}" data-launch-field="${f.key}" ${f.required?'required':''}>${['',...f.choices].map(v=>`<option value="${esc(v)}" ${value===v?'selected':''}>${esc(v||'后端默认（不传入）')}</option>`).join('')}</select>`;
  else input=`<input id="${id}" data-launch-field="${f.key}" value="${esc(value)}" ${f.required?'required':''} ${f.choices?`list="${id}-options"`:''} placeholder="${f.required?'必填':'留空沿用后端默认'}">${f.choices?`<datalist id="${id}-options">${f.choices.map(v=>`<option value="${esc(v)}"></option>`).join('')}</datalist>`:''}`;
 return `<label class="field" data-launch-wrapper="${f.key}">${esc(f.label)}<small>${esc(f.key)}</small>${input}${f.hint?`<small>${esc(f.hint)}</small>`:''}</label>`;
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
  if(!raw){if(f.required)throw new Error('请填写 '+f.key);continue;}
  let value=raw;
  if(f.kind==='json'||f.kind==='bool')value=JSON.parse(raw);
  else if(f.kind==='gpu')value=raw==='auto'?'auto':JSON.parse(raw);
  else if(f.kind==='int'||f.kind==='number'){
   value=raw==='null'?null:Number(raw);
   if(value!==null&&(!Number.isFinite(value)||(f.kind==='int'&&!Number.isInteger(value))))throw new Error(f.key+' 必须是有效数值');
  }else if(f.kind==='size')value=raw==='null'?null:/^\d+(\.\d+)?$/.test(raw)?Number(raw):raw;
  parameters[f.key]=value;
 }
 return {model_id:selected,uid:$('#launch-uid').value.trim(),parameters};
}
function openLLMProfile(m){
 const saved=state.settings.profiles[m.id], fields=state.launch_schema.fields;
 const p=saved?.parameters||(m.format==='GGUF'?{model_type:'LLM',model_name:'qwen3.8',model_engine:'llama.cpp',model_format:'ggufv2',model_size_in_billions:27,quantization:'Q4_K_M',context_length:4096,request_limits:1,n_gpu_layers:48,n_threads:8,enable_thinking:false}:{model_type:'LLM',model_name:'',model_engine:'vLLM',context_length:4096,request_limits:2,kv_cache_gib:1,model_format:'pytorch',enable_virtual_env:false});
 $('#dialog-content').innerHTML=`<div class="dialog-head"><h2>${esc(m.name)} · LLM 启动配置</h2><button class="close" data-action="close" aria-label="关闭">×</button></div><form id="llm-profile-form"><div class="dialog-body"><button type="button" id="switch-engine">切换引擎（恢复已保存参数）</button><p class="path">${esc(state.root+'\\'+m.path)}</p>${launchFiles(m)}<p class="note">${esc(state.launch_schema.note)}</p><div class="form-grid"><label class="field">模型 UID<input id="launch-uid" value="${esc(saved?.uid||'local-'+m.id.slice(0,8))}" required></label><label class="field">自动内存预算<div id="launch-budget">${gib((m.memory_estimate?.gpu_gib||0)*1073741824)} GiB；修改参数后点击“计算预算”</div><small>按权重、上下文、并发与副本计算；包含经验余量，不保证推理峰值。</small></label></div>${[...new Set(fields.map(f=>f.group))].map(group=>`<details class="launch-section" ${group==='引擎参数'?'id="launch-engine-section"':''} open><summary>${esc(group)}</summary><div class="form-grid">${fields.filter(f=>f.group===group).map(f=>launchFieldInput(f,p)).join('')}</div></details>`).join('')}<details class="launch-section" id="launch-preview-section"><summary>最终启动请求预览</summary><pre id="launch-preview" class="file-list">点击“预览请求”验证并查看。</pre></details><p id="launch-feedback" role="status"></p></div><div class="launch-actions"><button type="button" id="launch-estimate-button">计算预算</button><button type="button" id="launch-preview-button">预览请求</button><button class="primary" type="submit">保存配置</button><button type="button" id="launch-save-start">保存并启动</button></div></form>`;
 $('#model-dialog').showModal();updateLaunchEngine();
 $('#switch-engine').disabled=!saved||m.format==='GGUF'; $('#switch-engine').onclick=async()=>{try{await api('/api/profile/engine',{model_id:m.id,engine:p.model_engine==='vLLM'?'Transformers':'vLLM'});await refresh();$('#model-dialog').close();openLLMProfile(state.models.find(x=>x.id===m.id));}catch(e){$('#launch-feedback').textContent=e.message;}};
 $('#launch-model_engine').addEventListener('input',updateLaunchEngine);
 $('#launch-model_name').addEventListener('input',updateLaunchEngine);
 const perform=async(mode)=>{const feedback=$('#launch-feedback');const buttons=$('#llm-profile-form').querySelectorAll('button');buttons.forEach(b=>b.disabled=true);try{
  const data=collectLaunchProfile();
  if(mode==='estimate'){const v=await api('/api/profile/estimate',data);$('#launch-budget').textContent=`GPU ${v.gpu_gib} GiB · 提交 ${v.commit_gib} GiB（均未加设置中的预留）`;feedback.textContent=`权重 ${v.weights_gib} + 缓存 ${v.cache_gib} + 运行余量 ${v.runtime_gib} GiB；加载临时余量 ${v.host_loading_gib} GiB。${v.warnings.join('；')}`;}else if(mode==='preview'){const payload=await api('/api/profile/preview',data);$('#launch-preview').textContent=JSON.stringify(payload,null,2);$('#launch-preview-section').open=true;feedback.textContent='参数校验通过；预览未保存、未启动模型。';}
  else {await api('/api/profile',data);feedback.textContent='配置已保存，下次启动生效。';if(mode==='start'){await api('/api/jobs',{kind:'model_start',payload:{model_id:selected}});feedback.textContent='配置已保存，启动任务已加入队列。';}await refresh();}
 }catch(e){feedback.textContent=e.message;}finally{buttons.forEach(b=>b.disabled=false);}};
 $('#launch-estimate-button').onclick=()=>perform('estimate');
 $('#launch-preview-button').onclick=()=>perform('preview');$('#launch-save-start').onclick=()=>perform('start');
 $('#llm-profile-form').onsubmit=e=>{e.preventDefault();perform('save');};
}
