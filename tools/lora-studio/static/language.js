'use strict';

// Keep rendered labels separate from field values, preview snapshots and logs.
const studioLanguage = (() => {
    const english = {
        "LoRA SFT 工具": "LoRA SFT tool",
        "配置和预览本地 LoRA 训练": "Set up and preview local LoRA training",
        "使用手册": "User guide",
        "默认输入输出目录": "Default input and output folders",
        "数据目录（只读）": "Dataset folder (read-only)",
        "使用默认测试数据目录": "Use sample dataset",
        "模型目录": "Model folder",
        "扫描模型": "Scan models",
        "填写 input-models 或工作空间 shared 下的完整目录路径。打开页面或改路径后自动扫描，也可手动扫描。": "Enter a full path under input-models or shared. Scans run on open, on path changes or manually.",
        "等待扫描": "Waiting to scan",
        "适配器根目录（只读）": "Adapter root (read-only)",
        "使用默认输出目录": "Use default output folder",
        "数据用 JSONL，基础模型分目录存放。每次训练新建适配器目录。": "Use JSONL data and one folder per base model. Each run creates an adapter folder.",
        "训练配置": "Training settings",
        "01 模型与数据": "01 Model and data",
        "模型": "Model",
        "扫描目录后选择模型。": "Scan and select a model.",
        "数据 JSONL 路径": "JSONL dataset path",
        "填写 JSONL 文件完整路径。示例仅供测试，加载配置会恢复已存路径。": "Enter the full JSONL path. Samples are for testing. Loading settings restores the saved path.",
        "Python 可执行文件": "Python executable",
        "如 C:/.../python.exe": "e.g. C:/.../python.exe",
        "输出适配器目录（新建子目录）": "Adapter output folder (new subfolder)",
        "02 训练参数": "02 Training parameters",
        "训练加速算子": "Training kernels",
        "不启用额外算子（默认）": "No extra kernels (default)",
        "按模型选择兼容的加速方案。": "Choose kernels compatible with your model.",
        "检测加速算子": "Check kernels",
        "待检测；检测不启动模型训练。": "Unchecked. This test does not start training.",
        "target_modules (逗号分隔)": "target_modules (comma-separated)",
        "保存配置": "Save configuration",
        "加载配置": "Load configuration",
        "检查 & 任务": "Checks & jobs",
        "待检测": "Unchecked",
        "校验数据": "Validate data",
        "环境检测": "Check environment",
        "预览计划": "Preview plan",
        "启动真实训练": "Start training",
        "适配器列表": "Adapters",
        "任务列表": "Jobs",
        "检查详情": "Check details",
        "此加速方案不可用，请重选。": "Acceleration unavailable. Choose another option.",
        "检查 CUDA 算子中，首次可能需编译…": "Checking CUDA operators. First use may require compilation…",
        "已关闭额外算子。": "Extra kernels disabled.",
        "算子检查通过。卷积用 PyTorch，完整训练未验证。": "Operators passed. Convolution uses PyTorch. Full training untested.",
        "算子不可用：": "Kernels unavailable: ",
        "检查失败": "Check failed",
        "检测失败：": "Check failed: ",
        "请先扫描并选择模型": "Scan and select a model",
        "未选择模型": "No model selected",
        "正在扫描…": "Scanning…",
        "请填写模型目录": "Enter a model folder",
        "请选择模型": "Choose a model",
        "（不可用）": " (unavailable)",
        "未发现模型。放入完整模型后重扫。": "No models found. Add a complete model and rescan.",
        " 原选择不在当前目录或不可用，请重选。": " Previous model unavailable or moved. Select another.",
        "扫描失败：": "Scan failed: ",
        "输入完成后自动扫描，也可手动扫描。": "Scans after editing. You can also scan manually.",
        "暂无适配器": "No adapters yet",
        "加载适配器失败: ": "Could not load adapters: ",
        "暂无任务": "No jobs yet",
        "日志": "Log",
        "日志:\n": "Log:\n",
        "获取日志失败: ": "Could not load log: ",
        "取消": "Cancel",
        "确定要取消此任务吗？": "Cancel this job?",
        "取消任务失败: ": "Could not cancel job: ",
        "加载任务列表失败: ": "Could not load jobs: ",
        "配置已保存": "Configuration saved",
        "保存配置失败: ": "Could not save configuration: ",
        "未知方案：": "Unknown option: ",
        "已加载配置并核对当前目录中的模型": "Settings loaded. Model checked against the current folder.",
        "加载配置失败: ": "Could not load configuration: ",
        "数据校验通过。": "Data validation passed.",
        "数据校验完成": "Validation complete",
        "数据校验失败: ": "Validation failed: ",
        "数据校验发现错误": "Data errors found",
        "环境就绪": "Ready",
        "Python 正常，可预览。": "Python ready for preview.",
        "环境检测完成": "Environment check complete",
        "缺失: ": "Missing: ",
        "未知问题": "Unknown problem",
        "环境未就绪": "Not ready",
        "环境检测发现问题: ": "Environment issues: ",
        "环境检测发现问题": "Environment issues found",
        "检测失败": "Check failed",
        "环境检测失败: ": "Environment check failed: ",
        "预览通过，可启动训练。": "Preview passed. You can start training.",
        "预览成功，可启动训练": "Plan ready for training",
        "表单已更改，请重新预览": "Settings changed. Preview again.",
        "预览发现问题: ": "Preview issues: ",
        "预览发现问题：": "Preview issues: ",
        "预览失败: ": "Preview failed: ",
        "确认启动真实训练？此操作不可撤销。": "Start a real training run? This action cannot be undone.",
        "任务已创建，ID: ": "Job created. ID: ",
        "启动训练失败: ": "Training failed to start: ",
        "加速方案列表加载失败：": "Could not load kernel options: ",
        "Qwen3.5 使用 PyTorch 参考实现，关闭 FLA。": "Qwen3.5 uses reference PyTorch with FLA off.",
        "Qwen3.5 文本训练需 NVIDIA CUDA 和 FP16 或 BF16。加速 DeltaNet 和门控归一化，卷积仍用 PyTorch。": "Qwen3.5 text training requires NVIDIA CUDA and FP16 or BF16. Accelerates DeltaNet and gated normalization. Convolution stays on PyTorch.",
        "Qwen 的 Transformers 实现集成了 fla-org 和 Triton 社区维护的开源算子。": "Qwen in Transformers uses open-source operators maintained by fla-org and the Triton community.",
        "：": ": ",
        "扫描完成：{0} 个模型，{1} 个可用。": "Scan complete. Models found: {0}. Available: {1}."
    };
    const preference = 'loraStudio.language';
    const picker = document.getElementById('language');
    let lang = 'zh-CN';
    try { if (localStorage.getItem(preference) === 'en') lang = 'en'; } catch {}
    const bindings = new WeakMap();

    function tr(source, ...args) {
        const text = lang === 'en' && Object.hasOwn(english, source) ? english[source] : source;
        return args.length ? text.replace(/\{(\d+)\}/g, (_, i) => args[i]) : text;
    }
    function label(node, render) {
        bindings.set(node, render);
        node.textContent = render();
        return node;
    }
    function apply() {
        document.documentElement.lang = picker.value = lang;
        for (const article of document.querySelectorAll('.manual')) article.hidden = article.lang !== lang;
        for (const node of document.querySelectorAll('*')) {
            const render = bindings.get(node);
            if (render) node.textContent = render();
        }
    }
    for (const node of document.querySelectorAll('title, header p, summary, h2, h3, label, button, .note, .badge, option')) {
        if (node.closest('.manual') || node.children.length) continue;
        const original = node.textContent;
        if (Object.hasOwn(english, original)) label(node, () => tr(original));
    }
    picker.addEventListener('change', () => {
        lang = picker.value === 'en' ? 'en' : 'zh-CN';
        try { localStorage.setItem(preference, lang); } catch {}
        apply();
    });
    apply();
    return {tr, label};
})();
