// app.js – LoRA Studio front‑end logic (plain JavaScript)
function initToken() { /* placeholder for token init */ }
// All UI interactions are asynchronous and errors are displayed in the #message element.

(async function() {
    const API_BASE = '';
    const token = await fetchToken();
    const defaults = await fetchJSON('/defaults');
    // ---------- DOM refs ----------
    const messageEl = document.getElementById('message');
    const previewEl = document.getElementById('preview-output');
    const startBtn = document.getElementById('start-training');
    const summaryEl = document.getElementById('result-summary');
    const badgeEl = document.getElementById('env-status');
    const accelerationEl = document.getElementById('acceleration');
    const accelerationStatus = document.getElementById('acceleration-status');
    const accelerationDescription = document.getElementById('acceleration-description');
    let acceleratorProfiles = [];
    let lastPreviewReady = false;
    let previewSnapshot = null;
    let previewSeq = 0;
    // ---------- Helpers ----------
    function generateOutputPath() {
        const ts = Date.now();
        const rand = Math.random().toString(36).substring(2, 6);
        return defaults.model_output_dir + '/adapter-' + ts + '-' + rand;
    }
    function invalidatePreview() {
        lastPreviewReady = false;
        previewSnapshot = null;
        previewSeq += 1;
        accelerationStatus.textContent = '待检测；检测不启动模型训练。';
        startBtn.disabled = true;
        clearMessage();
        previewEl.textContent = '';
        if (summaryEl) summaryEl.textContent = '';
    }
    // ---------- Init defaults ----------
    const inputDirEl = document.getElementById('input-models-dir');
    const outputDirEl = document.getElementById('output-models-dir');
    if (inputDirEl) inputDirEl.value = defaults.model_input_dir;
    if (outputDirEl) outputDirEl.value = defaults.model_output_dir;
    document.getElementById('data-input-dir').value = defaults.data_input_dir;
    const trainField = document.getElementById('train-file');
    trainField.placeholder = defaults.data_input_dir + '/your-data.jsonl';
    if (!trainField.value.trim()) trainField.value = defaults.default_train_file || '';
    const sampleBtn = document.getElementById('use-default-data');
    sampleBtn.disabled = !defaults.default_train_file;
    sampleBtn.addEventListener('click', () => {
        trainField.value = defaults.default_train_file;
        invalidatePreview();
    });
    const pyInput = document.getElementById('python-exe');
    if (pyInput) pyInput.placeholder = defaults.default_python_exe;
    // Python field change: reset env badge to "待检测"
    if (pyInput) {
        pyInput.addEventListener('change', () => {
            if (badgeEl) { badgeEl.textContent = '待检测'; badgeEl.style.background = '#f0ad4e'; }
        });
    }
    // Button to use default output
    const useDefaultBtn = document.getElementById('use-default-output');
    if (useDefaultBtn) {
        useDefaultBtn.addEventListener('click', () => {
            document.getElementById('output-dir').value = generateOutputPath();
            invalidatePreview();
        });
    }
    // If output-dir empty, prefill with generated path (but not create)
    const outField = document.getElementById('output-dir');
    if (outField && !outField.value.trim()) {
        outField.value = generateOutputPath();
    }
    // Invalidate on any input change
    const formEl = document.getElementById('config-form');
    formEl.addEventListener('input', invalidatePreview);
    formEl.addEventListener('change', invalidatePreview);
    // ---------- Helper utilities ----------
    function setMessage(text, type='info') {
        messageEl.textContent = text;
        messageEl.className = 'message ' + type;
    }
    function clearMessage() {
        messageEl.textContent = '';
        messageEl.className = 'message';
    }
    function describeAcceleration() {
        const profile = acceleratorProfiles.find(p => p.id === accelerationEl.value);
        accelerationDescription.textContent = profile ? [profile.description, profile.source].filter(Boolean).join(' ') : '该加速方案当前不可用，请重新选择。';
    }
    accelerationEl.addEventListener('change', () => { invalidatePreview(); describeAcceleration(); });
    document.getElementById('check-acceleration').addEventListener('click', async () => {
        invalidatePreview();
        const snapshot = JSON.stringify(getFormData());
        const seq = previewSeq;
        accelerationStatus.textContent = '正在检查 CUDA 算子（首次可能需要编译）…';
        try {
            const result = await fetchJSON('/acceleration/check', {method:'POST', body:snapshot});
            if (seq !== previewSeq || snapshot !== JSON.stringify(getFormData())) return;
            accelerationStatus.textContent = result.ready
                ? (result.mode === 'none' ? '已关闭额外算子。' : '算子检查通过；卷积仍使用 PyTorch，未验证完整训练。')
                : '算子不可用：' + (result.error || '检查失败');
            previewEl.textContent = JSON.stringify(result, null, 2);
        } catch (e) {
            if (seq === previewSeq) accelerationStatus.textContent = '检测失败：' + e.message;
        }
    });
    async function fetchJSON(url, options={}) {
        const resp = await fetch(url, {headers: {'Authorization': 'Bearer ' + token}, ...options});
        const ct = resp.headers.get('Content-Type') || '';
        if (!resp.ok) {
            const errText = await resp.text();
            throw new Error(`HTTP ${resp.status}: ${errText}`);
        }
        if (ct.includes('application/json')) {
            return await resp.json();
        }
        // Non‑JSON response (e.g., plain text log)
        return await resp.text();
    }
    async function fetchToken() {
        const resp = await fetch('/token');
        const data = await resp.json();
        return data.token;
    }
    // ---------- Populate model dropdown ----------
    let scanSeq = 0;
    const modelSelect = document.getElementById('model-select');
    const scanStatus = document.getElementById('model-scan-status');
    const scanErrors = document.getElementById('model-scan-errors');
    const selectedModelPath = document.getElementById('selected-model-path');
    const normalizedPath = path => (path || '').replace(/\\/g, '/').replace(/\/$/, '').toLowerCase();
    function clearModels() {
        modelSelect.replaceChildren(new Option('请先扫描并选择模型', ''));
        modelSelect.disabled = true;
        selectedModelPath.textContent = '未选择模型';
        scanErrors.replaceChildren();
        invalidatePreview();
    }
    async function loadModels(preferred = modelSelect.value) {
        const seq = ++scanSeq;
        const root = inputDirEl.value.trim();
        clearModels();
        scanStatus.textContent = '正在扫描…';
        try {
            if (!root) throw new Error('请填写模型目录');
            const models = await fetchJSON('/models?model_input_dir=' + encodeURIComponent(root));
            if (seq !== scanSeq || root !== inputDirEl.value.trim()) return false;
            modelSelect.replaceChildren(new Option('请选择模型', ''));
            models.forEach(m => {
                const opt = new Option(m.name + (m.supported ? '' : '（不可用）'), m.path);
                opt.disabled = !m.supported;
                opt.title = m.reason || m.path;
                modelSelect.appendChild(opt);
                if (!m.supported) {
                    const li = document.createElement('li');
                    li.textContent = m.name + '：' + m.reason;
                    scanErrors.appendChild(li);
                }
            });
            const usable = models.filter(m => m.supported);
            const match = usable.find(m => normalizedPath(m.path) === normalizedPath(preferred));
            modelSelect.disabled = usable.length === 0;
            if (match) modelSelect.value = match.path;
            else if (!preferred && usable.length === 1) modelSelect.value = usable[0].path;
            selectedModelPath.textContent = modelSelect.value || '未选择模型';
            scanStatus.textContent = models.length ? `扫描完成：${models.length} 个模型，${usable.length} 个可用。` : '目录下未发现模型。请放入完整模型文件后重新扫描。';
            if (preferred && !match) scanStatus.textContent += ' 原选择不在当前目录中或已不可用，请重新选择。';
            return true;
        } catch (e) {
            if (seq !== scanSeq || root !== inputDirEl.value.trim()) return false;
            scanStatus.textContent = '扫描失败：' + e.message;
            return false;
        }
    }
    document.getElementById('scan-models').addEventListener('click', () => loadModels());
    inputDirEl.addEventListener('input', () => {
        scanSeq++;
        clearModels();
        scanStatus.textContent = '目录已修改，完成输入后自动扫描，或点击“扫描模型”。';
    });
    inputDirEl.addEventListener('change', () => loadModels());
    modelSelect.addEventListener('change', () => { selectedModelPath.textContent = modelSelect.value || '未选择模型'; });
    // ---------- Adapter list ----------
    async function loadAdapters() {
        try {
            const adapters = await fetchJSON('/adapters');
            const ul = document.getElementById('adapter-list');
            ul.innerHTML = '';
            if (adapters.length === 0) {
                const li = document.createElement('li');
                li.textContent = '暂无适配器';
                ul.appendChild(li);
            } else {
                adapters.forEach(p => {
                    const li = document.createElement('li');
                    li.textContent = p;
                    ul.appendChild(li);
                });
            }
        } catch (e) { setMessage('加载适配器失败: ' + e.message, 'error'); }
    }
    // ---------- Jobs table ----------
    async function loadJobs() {
        try {
            const jobs = await fetchJSON('/jobs');
            const tbody = document.querySelector('#jobs-table tbody');
            tbody.innerHTML = '';
            if (jobs.length === 0) {
                const tr = document.createElement('tr');
                const td = document.createElement('td');
                td.colSpan = 3;
                td.textContent = '暂无任务';
                tr.appendChild(td);
                tbody.appendChild(tr);
            } else {
                jobs.forEach(job => {
                    const tr = document.createElement('tr');
                    const idTd = document.createElement('td');
                    idTd.textContent = job.id;
                    const statusTd = document.createElement('td');
                    statusTd.textContent = job.status;
                    const actionTd = document.createElement('td');
                // View log button
                const logBtn = document.createElement('button');
                logBtn.textContent = '日志';
                logBtn.onclick = async () => {
                    try {
                        const txt = await fetchJSON(`/jobs/${job.id}/log`);
                        alert('日志:\n' + txt);
                    } catch (e) { setMessage('获取日志失败: ' + e.message, 'error'); }
                };
                actionTd.appendChild(logBtn);
                // Cancel button if running
                if (job.status === 'running') {
                    const cancelBtn = document.createElement('button');
                    cancelBtn.textContent = '取消';
                    cancelBtn.onclick = async () => {
                        if (!confirm('确定要取消此任务吗？')) return;
                        try {
                            await fetchJSON(`/jobs/${job.id}/cancel`, {method: 'POST'});
                            loadJobs();
                        } catch (e) { setMessage('取消任务失败: ' + e.message, 'error'); }
                    };
                    actionTd.appendChild(cancelBtn);
                }
                tr.appendChild(idTd);
                tr.appendChild(statusTd);
                tr.appendChild(actionTd);
                tbody.appendChild(tr);
                });
            }
        } catch (e) { setMessage('加载任务列表失败: ' + e.message, 'error'); }
    }
    // ---------- Form handling ----------
    function getFormData() {
        const cfg = {};
        const modelSelect = document.getElementById('model-select');
        cfg.model_input_dir = inputDirEl.value.trim();
        cfg.model_path = modelSelect.value;
        cfg.acceleration = accelerationEl.value || 'none';
        cfg.train_file = document.getElementById('train-file').value.trim();
        const pyExe = document.getElementById('python-exe').value.trim();
        if (pyExe) cfg.python_exe = pyExe;
        cfg.output_dir = document.getElementById('output-dir').value.trim();
        cfg.lora_r = parseInt(document.getElementById('lora-r').value, 10);
        cfg.lora_alpha = parseInt(document.getElementById('lora-alpha').value, 10);
        const dropoutVal = document.getElementById('lora-dropout').value;
        if (dropoutVal !== '') cfg.lora_dropout = parseFloat(dropoutVal);
        const tm = document.getElementById('target-modules').value.trim();
        if (tm) cfg.target_modules = tm.split(',').map(s=>s.trim()).filter(Boolean);
        cfg.learning_rate = parseFloat(document.getElementById('learning-rate').value);
        cfg.epochs = parseFloat(document.getElementById('epochs').value);
        cfg.batch_size = parseInt(document.getElementById('batch-size').value, 10);
        cfg.gradient_accumulation = parseInt(document.getElementById('grad-accum').value, 10);
        cfg.max_length = parseInt(document.getElementById('max-length').value, 10);
        cfg.precision = document.getElementById('precision').value;
        const saveSteps = document.getElementById('save-steps').value;
        if (saveSteps) cfg.save_steps = parseInt(saveSteps, 10);
        return cfg;
    }
    // ---------- Button actions ----------
    document.getElementById('save-config').addEventListener('click', async () => {
        const cfg = getFormData();
        try {
            await fetchJSON('/config', {method: 'POST', body: JSON.stringify(cfg)});
            setMessage('配置已保存', 'success');
        } catch (e) { setMessage('保存配置失败: ' + e.message, 'error'); }
    });
    document.getElementById('load-config').addEventListener('click', async () => {
        try {
            const cfg = await fetchJSON('/config');
            // Fully overwrite fields with saved values
            inputDirEl.value = cfg.model_input_dir || defaults.model_input_dir;
            document.getElementById('train-file').value = cfg.train_file || '';
            document.getElementById('python-exe').value = cfg.python_exe || '';
            document.getElementById('output-dir').value = cfg.output_dir || '';
            document.getElementById('lora-r').value = cfg.lora_r || '';
            document.getElementById('lora-alpha').value = cfg.lora_alpha || '';
            document.getElementById('lora-dropout').value = cfg.lora_dropout !== undefined ? cfg.lora_dropout : '';
            document.getElementById('target-modules').value = Array.isArray(cfg.target_modules) ? cfg.target_modules.join(', ') : (cfg.target_modules || '');
            document.getElementById('learning-rate').value = cfg.learning_rate || '';
            document.getElementById('epochs').value = cfg.epochs || '';
            document.getElementById('batch-size').value = cfg.batch_size || '';
            document.getElementById('grad-accum').value = cfg.gradient_accumulation || '';
            document.getElementById('max-length').value = cfg.max_length || '';
            document.getElementById('precision').value = cfg.precision || 'fp16';
            if (cfg.acceleration && !acceleratorProfiles.some(p => p.id === cfg.acceleration)) {
                accelerationEl.appendChild(new Option('未知方案：' + cfg.acceleration, cfg.acceleration));
            }
            accelerationEl.value = cfg.acceleration || 'none';
            describeAcceleration();
            document.getElementById('save-steps').value = cfg.save_steps || '';
            // Clear old state first, then show success
            invalidatePreview();
            if (await loadModels(cfg.model_path || '')) setMessage('配置已加载；模型选择已按当前目录重新核对', 'success');
        } catch (e) { setMessage('加载配置失败: ' + e.message, 'error'); }
    });
    document.getElementById('validate-data').addEventListener('click', async () => {
        const cfg = getFormData();
        try {
            const result = await fetchJSON('/validate', {method: 'POST', body: JSON.stringify({train_file: cfg.train_file})});
            previewEl.textContent = JSON.stringify(result, null, 2);
            if (result.valid) {
                if (summaryEl) summaryEl.textContent = '数据校验通过。';
                setMessage('数据校验完成', 'success');
            } else {
                if (summaryEl) summaryEl.textContent = '数据校验失败: ' + (result.errors || []).join('; ');
                setMessage('数据校验发现错误', 'error');
            }
        } catch (e) {
            if (summaryEl) summaryEl.textContent = '';
            setMessage('数据校验失败: ' + e.message, 'error');
        }
    });
    document.getElementById('check-env').addEventListener('click', async () => {
        const cfg = getFormData();
        const exe = cfg.python_exe || '';
        try {
            const envInfo = await fetchJSON(`/env${exe ? '?python_exe=' + encodeURIComponent(exe) : ''}`);
            previewEl.textContent = JSON.stringify(envInfo, null, 2);
            if (envInfo.ready) {
                if (badgeEl) { badgeEl.textContent = '环境就绪'; badgeEl.style.background = '#5cb85c'; }
                if (summaryEl) summaryEl.textContent = 'Python 环境正常，可继续预览。';
                setMessage('环境检测完成', 'success');
            } else {
                const details = [];
                if (envInfo.error) details.push(envInfo.error);
                if (envInfo.missing && envInfo.missing.length) details.push('缺失: ' + envInfo.missing.join(', '));
                if (envInfo.errors && envInfo.errors.length) details.push(envInfo.errors.join('; '));
                const reason = details.length ? details.join('; ') : '未知问题';
                if (badgeEl) { badgeEl.textContent = '环境未就绪'; badgeEl.style.background = '#d9534f'; }
                if (summaryEl) summaryEl.textContent = '环境检测发现问题: ' + reason;
                setMessage('环境检测发现问题', 'error');
            }
        } catch (e) {
            if (badgeEl) { badgeEl.textContent = '检测失败'; badgeEl.style.background = '#f0ad4e'; }
            if (summaryEl) summaryEl.textContent = '';
            setMessage('环境检测失败: ' + e.message, 'error');
        }
    });
    document.getElementById('preview-plan').addEventListener('click', async () => {
        invalidatePreview();
        const cfg = getFormData();
        const localSnapshot = JSON.stringify(cfg);
        const localSeq = ++previewSeq;
        try {
            const resp = await fetchJSON('/preview', {method: 'POST', body: JSON.stringify(cfg)});
            // Check staleness BEFORE any DOM write
            if (localSeq !== previewSeq) return;
            previewEl.textContent = JSON.stringify(resp, null, 2);
            const operators = resp.plan && resp.plan.acceleration;
            if (operators) accelerationStatus.textContent = operators.ready
                ? (operators.mode === 'none' ? '已关闭额外算子。' : '算子检查通过；卷积仍使用 PyTorch，未验证完整训练。')
                : '算子不可用：' + (operators.error || '检查失败');
            if (resp.ready) {
                if (summaryEl) summaryEl.textContent = '预览通过，可启动训练。';
                // Only enable start if form still matches the snapshot for this request
                const current = JSON.stringify(getFormData());
                if (current === localSnapshot) {
                    lastPreviewReady = true;
                    startBtn.disabled = false;
                    setMessage('预览成功，可启动训练', 'success');
                } else {
                    setMessage('表单已更改，请重新预览', 'info');
                }
            } else {
                if (summaryEl) summaryEl.textContent = '预览发现问题: ' + (resp.blockers || []).join('; ');
                setMessage('预览发现问题：' + (resp.blockers || []).join('; '), 'error');
            }
        } catch (e) {
            if (localSeq !== previewSeq) return;
            if (summaryEl) summaryEl.textContent = '预览失败: ' + e.message;
            setMessage('预览失败: ' + e.message, 'error');
        }
    });
    startBtn.addEventListener('click', async () => {
        if (!lastPreviewReady) return;
        if (!confirm('确认启动真实训练？此操作不可撤销。')) return;
        const cfg = getFormData();
        try {
            const result = await fetchJSON('/jobs/start', {method: 'POST', body: JSON.stringify({confirm: true, config: cfg})});
            setMessage('任务已创建，ID: ' + result.job_id, 'success');
            loadJobs();
        } catch (e) { setMessage('启动训练失败: ' + e.message, 'error'); }
    });
    // ---------- Periodic refresh ----------
    setInterval(() => { loadJobs(); }, 5000);
    // ---------- Initial load ----------
    try {
        acceleratorProfiles = await fetchJSON('/accelerators');
        accelerationEl.replaceChildren(...acceleratorProfiles.map(p => new Option(p.name, p.id)));
        accelerationEl.value = 'none';
        describeAcceleration();
    } catch (e) {
        accelerationDescription.textContent = '加速方案列表加载失败：' + e.message;
    }
    await loadModels();
    await loadAdapters();
    await loadJobs();
})();
