<h1 align="center">Model Desk</h1>

<p align="center"><strong>Manage local models on Windows and connect your AI assistant to a model running on your PC.</strong></p>

<p align="center">
  <a href="https://github.com/Hearts-miku/Model-Desk/releases/tag/v0.10.1"><img alt="Release v0.10.1" src="https://img.shields.io/badge/Release-v0.10.1-167864"></a>
  <img alt="Windows 11 ARM64" src="https://img.shields.io/badge/Windows_11-ARM64-1769aa">
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-455468"></a>
</p>

<p align="center">
  <a href="https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.2-preview.1/Model-Desk-Standard-preview-arm64.zip"><strong>Download Standard Preview · llama.cpp · 515 MiB</strong></a> &nbsp; · &nbsp;
  <a href="https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip"><strong>Lite · stable · 38 MiB</strong></a> &nbsp; · &nbsp;
  <a href="#setup">AI-assisted setup</a> &nbsp; · &nbsp;
  <a href="#custom">Customize</a> &nbsp; · &nbsp;
  <a href="https://github.com/Hearts-miku/Model-Desk/releases">Releases</a> &nbsp; · &nbsp;
  <a href="README.md">简体中文</a>
</p>

**A local AI model manager for Windows 11 on Arm.** Organize model files, check shards and configure inference backends in a browser. Keep the desktop card nearby to watch GPU and memory use while your jobs run.

![Web overview with model count, resource usage and backend status](docs/screenshots/overview-en.png)

_Captured on an RTX Spark N1X with sample files and live hardware readings._

**Standard Preview** includes llama.cpp for one local GGUF text model at a time. Extract to a new folder. Skip Xinference installation for GGUF. Use `http://127.0.0.1:18083/v1` and copy the key from launch settings after startup. [Guide](docs/native-preview.md)

`SHA-256 796b2aa0952164d8503daeded5b140313c1d43dce5ba95364fae7ca92c3de48b`

<a name="setup"></a>

## AI-assisted setup

![Download the package, call AI, switch to a local model](docs/quick-install/en.png)

### 1. Download and extract Model Desk

Open **Settings → System → About** and check **System type** for an ARM-based processor. This build targets Windows 11 ARM64. It has not been tested on x64.

Choose **Download Standard Preview** above. Right-click the ZIP, choose **Extract All**, and use a new folder such as `D:\ModelDesk`. Find the folder containing both `Model Desk.exe` and `skills`. Keep everything together.

### 2. Ask your assistant to install and start a model

Use any AI harness that can read and write local files and run commands, such as Codex, Claude Code or OpenCode. Choose **Open Folder** in your app, or right-click inside the extracted folder, select **Open in Terminal** and start your command-line assistant there. Keep your cloud model active for setup.

Paste the following message into the chat. No separate Skill installation is needed. A browser-only chatbot can guide you through manual steps.

```text
I'm new to Model Desk. Read skills/model-desk/SKILL.md and
skills/model-desk/references/quick-install.md in this folder.
Check my OS, GPU, drivers, memory, free space and existing models. Ask what I want to do.
Recommend one language model and a compatible backend (the program that runs it).
Show sources, download sizes and destinations. Wait for approval and reuse existing files.
Start Model Desk, install or connect the backend, add the model and scan the library.
Configure launch settings, load the model and send it "Hello".
Show the actual reply, endpoint URL and model ID. If a step fails, explain where it stopped.
Leave my assistant's settings unchanged for now.
```

**Check the result.** A library entry confirms that Model Desk found the files. A reply from the local backend confirms inference works. Model weights and full inference environments are separate downloads.

### 3. Switch your assistant from cloud to local

Keep the model running and paste this into the same chat. The endpoint is where your assistant sends requests. The model ID tells the backend which model to use. The dashboard at `http://127.0.0.1:8765` is for management only.

```text
Check whether this harness supports the local API, model and tool calls.
If incompatible, explain why and leave settings alone. Otherwise, back up the configuration
and keep the cloud profile available. Create a local profile with the verified URL and model ID.
Never send cloud credentials to the local server. Explain how to restore my settings.
Wait for my approval before switching the default model to local.
If a restart is needed, explain how to select and test the model afterwards.
```

Start a new chat, ask “Reply only with OK” and look for a matching request in the local server log. Then ask the assistant to read the first heading of the local `README.md` and check that it actually used a file tool. Switch back to the saved cloud profile if necessary. For offline use, check for automatic cloud fallback too.

<a name="custom"></a>

## Customize Model Desk with the bundled Skill

The [Skill](skills/model-desk/SKILL.md) explains the workspace, settings and verification steps. Ask your assistant to adjust local settings or develop a feature in a separate [source checkout](https://github.com/Hearts-miku/Model-Desk/tree/main). Rebuild and restart after changing embedded UI code. Edits under `data/desktop-runtime/` can be overwritten.

```text
Read skills/model-desk/SKILL.md. I want the desktop card to show only GPU temperature
and memory usage. Check existing settings first. If code changes are needed, list the files
and rollback steps. After approval, edit, test and rebuild in a separate copy.
Keep my original app, models and configuration intact.
```

## Manual startup and download verification

Skip AI setup if you only want to browse files and monitor hardware.

1. Download the [v0.10.1 ZIP](https://github.com/Hearts-miku/Model-Desk/releases/download/v0.10.1/Model-Desk-0.10.1-windows-arm64.zip) (about 38 MiB). Extract the entire archive into a new writable directory such as `D:\ModelDesk`. GitHub's “Source code” archives require a separate build.
2. Open **Model Desk.exe**. It unpacks its runtime under `data/` on first launch. Once connected, open the [local web UI](http://127.0.0.1:8765) from the card menu.
3. Place a model in a category folder, for example `shared/llm/MyModel/model.gguf`. Click **扫描模型库** (Scan library). Search, file checks and hardware monitoring work even with all backends offline.

The ZIP includes ARM64 Python, the desktop and web interfaces, LoRA Studio UI and the Codex skill. Requires .NET Framework 4.8.1. The executable is unsigned. This build targets Windows ARM64. Windows x64 is untested.

> Supply your own weights, inference engines, GPU drivers and training dependencies. Indexing checks files. Loading also depends on the engine, model format and available memory.

<details>
<summary>Verify Lite · SHA-256</summary>

```powershell
Get-FileHash .\Model-Desk-0.10.1-windows-arm64.zip -Algorithm SHA256
```

`7cae0fb54a4ff7e026b88d68debf238caaef3a9b735e786207a818829068d7d0`

</details>

## Model library

Click **English** on the desktop card or choose a language in Settings. In the web dashboard and LoRA Studio, use the language menu at the top right. Each interface remembers its own choice and defaults to Simplified Chinese.

Search by name, path or format. Model Desk groups GGUF shards, indexes Safetensors directories and associates supported ComfyUI models with their encoders and VAEs. Shared files count only once toward total disk usage.

![Library search, categories and launch settings](docs/screenshots/models-en.png)

| Category | Workspace folder |
| --- | --- |
| Language, vision | `shared/llm/` · `shared/vision/` |
| Image, video, audio | `shared/image/` · `shared/video/` · `shared/audio/` |
| Embeddings, reranking | `shared/embedding/` · `shared/rerank/` |

Open **Settings → Additional model folders → Add folder**, select or enter a local absolute path, then save to start a scan. Adding `E:\Models` covers both `E:\Models\llm\MyModel\model.gguf` and existing `shared\llm\…` layouts. You can add multiple folders. Keep them separate from each other and the workspace.

Model Desk stores the list in `extra_model_roots` in `configs/manager.json`. Removing a folder clears its index entries and keeps the files and launch profiles. Rescan after reconnecting a drive. ComfyUI uses the existing YAML mappings. Restart it when idle to apply folder changes. Keep each suite's components under one root.

Preserve upstream filenames and directory structure. Scans skip symbolic links and junctions. Review the file list before confirming permanent deletion.

## Desktop card and jobs

<img align="right" width="235" src="docs/screenshots/desktop-en.png" alt="Model Desk desktop card">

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
