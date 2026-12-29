# Model Desk

[简体中文](README.md) · English &nbsp; | &nbsp; [Download for Windows ARM64](https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip) · [Releases](https://github.com/Hearts-miku/Model-Desk/releases) · [MIT](LICENSE)

**A local AI model manager for Windows 11 on Arm.** Organize model files, check shards and configure inference backends in a browser. Keep the desktop card nearby to watch GPU and memory use while your jobs run.

![Web overview with model count, resource usage and backend status](docs/screenshots/overview.png)

Captured on an RTX Spark N1X with sample files and live hardware readings. This screenshot shows the Chinese interface.

Click **English** on the desktop card or choose a language in Settings. In the web dashboard and LoRA Studio, use the language menu at the top right. Each interface remembers its own choice and defaults to Simplified Chinese.

## Quick start

![Download the package, call AI, switch to a local model](docs/quick-install/en.png)

**AI-assisted setup** · Open the extracted folder in Codex and ask it to read `skills/model-desk/SKILL.md`, check this computer offline and recommend a local model and backend. [Copy the English prompt](skills/model-desk/SKILL.md#ai-快速安装) · [Optional installation commands](skills/model-desk/references/quick-install.md)

To browse existing models, follow the steps below. No AI assistant is required.

1. Download the [v0.10.1 ZIP](https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip) (about 38 MiB). Extract the entire archive into a new writable directory such as `D:\ModelDesk`. GitHub's “Source code” archives require a separate build.
2. Open **Model Desk.exe**. It unpacks its runtime under `data/` on first launch. Once connected, open the [local web UI](http://127.0.0.1:8765) from the card menu.
3. Place a model in a category folder, for example `shared/llm/MyModel/model.gguf`. Click **扫描模型库** (Scan library). Search, file checks and hardware monitoring work even with all backends offline.

The ZIP includes ARM64 Python, the desktop and web interfaces, LoRA Studio UI and the Codex skill. Requires .NET Framework 4.8.1. The executable is unsigned. This build targets Windows ARM64. Windows x64 is untested.

> Supply your own weights, inference engines, GPU drivers and training dependencies. Indexing checks files. Loading also depends on the engine, model format and available memory.

<details>
<summary>Verify the download · SHA-256</summary>

```powershell
Get-FileHash .\Model-Desk-0.10.1-windows-arm64.zip -Algorithm SHA256
```

`7cae0fb54a4ff7e026b88d68debf238caaef3a9b735e786207a818829068d7d0`

</details>

## Model library

Search by name, path or format. Model Desk groups GGUF shards, indexes Safetensors directories and associates supported ComfyUI models with their encoders and VAEs. Shared files count only once toward total disk usage.

![Library search, categories and launch settings](docs/screenshots/models.png)

| Category | Workspace folder |
| --- | --- |
| Language, vision | `shared/llm/` · `shared/vision/` |
| Image, video, audio | `shared/image/` · `shared/video/` · `shared/audio/` |
| Embeddings, reranking | `shared/embedding/` · `shared/rerank/` |

Open **Settings → Additional model folders → Add folder**, select or enter a local absolute path, then save to start a scan. Adding `E:\Models` covers both `E:\Models\llm\MyModel\model.gguf` and existing `shared\llm\…` layouts. You can add multiple folders. Keep them separate from each other and the workspace.

Model Desk stores the list in `extra_model_roots` in `configs/manager.json`. Removing a folder clears its index entries and keeps the files and launch profiles. Rescan after reconnecting a drive. ComfyUI uses the existing YAML mappings. Restart it when idle to apply folder changes. Keep each suite's components under one root.

Preserve upstream filenames and directory structure. Scans skip symbolic links and junctions. Review the file list before confirming permanent deletion.

## Desktop card and jobs

<img align="right" width="235" src="docs/screenshots/desktop.png" alt="Model Desk desktop card">

**总览 · Overview** shows GPU temperature, power, dedicated memory, CPU and RAM. Available metrics depend on the hardware and drivers. Adjust opacity, always-on-top mode and refresh rate in 设置 (Settings).

**运行后端 · Backends** shows Xinference, ComfyUI and vLLM connectivity. Configure each backend separately to preview supported launch parameters and memory estimates. Engines such as llama.cpp need a compatible runtime.

**任务与记录 · Jobs** tracks scans, hashing and model operations. Closing the card minimizes it to the tray. Choose 退出 (Exit) or run `Stop Model Desk.cmd` to quit. Independent inference servers can remain running.

**LoRA 后训练 · LoRA Studio** opens from Overview. Validate data and check the environment before previewing a training plan. See the [training guide](tools/lora-studio/README.md) (Chinese).

<br clear="right">

## Workspace and troubleshooting

- **Port conflict** Run the command below in the extracted folder and visit `http://127.0.0.1:8875`. To quit that instance, append `--exit` to the same command.
- **Disconnected** Check `data/desktop.log` and `data/manager.log`. The management server listens on loopback only.
- **Moving your workspace** Keep `shared/`, `configs/` and `data/`. Redact tokens and personal paths before filing issues. Keep `configs/private/` and full API state responses private.

```powershell
& ".\Model Desk.exe" --workspace "$PWD" --port 8875
```

## Codex and development

Copy the entire [skills/model-desk](skills/model-desk/SKILL.md) directory, including `references/`, into `~/.codex/skills/`. Ask Codex to inspect the workspace, troubleshoot backends or check model components.

To build from source, copy `tools/python/` from the portable package into the same path in your checkout. Exit any running instance in that folder. Run these commands from the repository root on Windows 11 ARM64 to test and build `Model Desk.exe`.

```powershell
.\tools\python\python.exe -B -m unittest discover -s manager/tests
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\manager\desktop\build.ps1
```

[Model setup (中文)](MODEL_INSTALLATION.md) · [Workspace guide (中文)](docs/workspace.md) · [Testing (中文)](tests/README.md) · [Report an issue](https://github.com/Hearts-miku/Model-Desk/issues)
