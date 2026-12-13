# Colab GPU Studio

[简体中文](../README.md) · [繁體中文](README.zh-TW.md) · **English** · [日本語](README.ja.md) · [한국어](README.ko.md)

[![AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-2563eb)](../LICENSE)

A Windows desktop app for managing Google Colab GPU sessions. Rank the GPUs you want, check the assigned card and VRAM with `nvidia-smi`, then connect your coding tools through a stable local API address.

**Which GPU did I get, how many compute units (CU) am I using per hour, and which model is running?** The dashboard shows totals across accounts at the top and a separate model panel for each machine.

![Dashboard with one G4 session, model ID, context size, VRAM and decode speed](dashboard.png)

*The app UI is in Simplified Chinese. Screenshots use sample accounts, balances, rates and runtime data. The deployment screen also shows historical speed measurements for reference.*

## Request a GPU

Choose acceptable GPUs on the left and rank your first choice highest. Use the right panel to configure retries and the time limit for releasing an unconfirmed allocation. Colab determines availability, prices and session duration.

![GPU preferences on the left and retry and release controls on the right](gacha.png)

## Install on Windows 10 or 11

Prerequisites — [Git](https://git-scm.com/downloads/win) · [uv](https://docs.astral.sh/uv/getting-started/installation/) · [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)

Run in PowerShell. If you used **Download ZIP**, extract the archive, open PowerShell in the project folder and skip the first two lines.

```powershell
git clone https://github.com/gongzhang9396-ui/colab-gpu-studio.git
Set-Location -LiteralPath .\colab-gpu-studio
uv tool install google-colab-cli==0.8.1
uv sync --locked --python 3.13
.\启动_桌面应用.bat
```

- Skip the tool installation if you already have [google-colab-cli](https://pypi.org/project/google-colab-cli/0.8.1/). If Windows cannot find `colab.exe`, run `uv tool update-shell` and reopen PowerShell, or set the path in **多账号与设置**.
- Double-click `启动_桌面应用.bat` or `启动_Colab_GPU_Studio.vbs` for desktop mode. Use `启动_纯网页模式.bat` for a local browser window.
- Only the optional proxy pool needs [Resin v1.4.1](https://github.com/Resinat/Resin/releases/tag/v1.4.1). Extract `resin-windows-amd64.zip` and place the executable at `bin\resin.exe`. The default system network mode works without it.

## Your first session

1. **Sign in** under **多账号与设置**. Check each account's CU balance, rate and last update time. The top row combines all accounts.
2. Open **智能抽卡 / 蹲卡**, choose **不自动部署** to disable automatic deployment and click **立即单抽一轮** for one round. Scheduled attempts can notify you by sound, tray notification or webhook.
3. **Verify the allocation** in **会话与保活**. Check VRAM even when the card name looks right. An A100 may have 40 or 80 GB. Refresh a failed probe before requesting another machine.
4. In **一键云端部署**, select the session and review the plan. Starting deployment replaces the running inference service. Verify the model ID, context and concurrency afterwards, then send a short test request.
5. **Save remote files and click 释放 to release the session.** Refresh the account to check active machines and CU usage. Closing the window normally minimizes to the tray. Even quitting the app leaves cloud sessions running.

> **Billing** — Automatic deployment disables the release timer for unconfirmed allocations. An idle GPU or failed deployment can still cost CU. Timers and keepalive depend on Studio running locally. Sessions can still end unexpectedly.

## Connect a client

Copy the base URL, generated API key and model ID from **本地固定网关** into a compatible client such as zcode, Cline, Cursor or OpenCode. The gateway supports SSE streaming, multiple upstreams and tunnel URL updates.

| Endpoint | Default |
| --- | --- |
| Studio control panel | `http://127.0.0.1:18765` |
| OpenAI-compatible base URL | `http://127.0.0.1:8888/v1` |
| Full Anthropic Messages endpoint | `http://127.0.0.1:8888/v1/messages` |

If your client appends `/v1/messages`, use `http://127.0.0.1:8888`. Check the model and tunnel separately when the local gateway is online but requests fail.

## Choose a Qwen4 preset

The left panel shows the last machine probe. The right panel previews a proposed deployment. Selecting a preset updates the preview. **一键开始部署** replaces the service.

![Deployment screen comparing three engines and previewing quantization, context and KV cache](deploy.png)

| Workload | Engine and weights | Defaults |
| --- | --- | --- |
| Solo coding on G4 | [Basalt](https://github.com/jesdga95/basalt/releases/tag/v0.7.3) · [SC117 NVFP4](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt) | DFlash2, 256K, one slot, separate 34.4 GB download |
| Long context | [Strata](https://github.com/Niko1221/Strata) · [SC117 GGUF](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF) | Q6 on 80/96 GB, Q4 on 40 GB, both at 1M. On 24 GB, IQ3_XXS at 128K with vision off |
| Concurrent tasks | [llama.cpp](https://github.com/ggml-org/llama.cpp) · SC117 GGUF | Q8 with 512K shared across 2 slots on 80 GB or 4 on 96 GB |

The default Qwen4 weights are community modifications by SC117. Official weights are available in supported presets. Strata keeps the KV cache in VRAM by default on the 96 GB tier. Check the launch log for any fallback. Gateway throughput includes waiting and reasoning tokens, so it can differ from engine decode speed.

Other options include custom GGUF models, ComfyUI, Whisper + FFmpeg + JupyterLab and custom Bash scripts. Weights are downloaded separately. Review sources, storage needs and licenses first.

## Privacy and responsible use

- Follow the [Colab rules](https://research.google.com/colaboratory/faq.html). Only use authorized accounts and resources. Do not use multiple accounts to bypass limits. Check your plan's restrictions on remote access, web UIs and background jobs.
- The control panel can execute remote commands. Keep management ports, gateway and proxy controls private. Some presets create temporary public tunnels. Protect their URLs and keys.
- OAuth credentials use the system credential manager. Local `data/` can contain account settings, sessions, keys, subscriptions and logs. Redact these, email addresses and webhooks before sharing anything. Avoid switching CLI accounts outside Studio while it is running.

## Contribute

Open an issue in [Issues](https://github.com/gongzhang9396-ui/colab-gpu-studio/issues) or submit a pull request. Include reproduction steps, expected and actual results, and only sanitized logs. For deployment issues, mention the GPU, VRAM, engine and preset. Use sample data for UI screenshots.

Run `uv run --locked python -m unittest discover -s tests -v` from the project folder. Some tests require Node.js and Bash.

## License and disclaimer

Copyright © 2026 gongzhang9396-ui

[GNU AGPL version 3 only](../LICENSE) (`AGPL-3.0-only`). Commercial use is allowed. When distributing modified versions, comply with the license's source requirements. If your modified version supports remote network interaction, prominently offer those users free access to its corresponding source. Third-party software and models retain their own licenses.

Independent of Google. Provided as is, without warranty. Check your permissions, usage and charges, and back up important files.

## Acknowledgments

Special thanks to the [LINUX DO](https://linux.do/) community for sharing hands-on tests and troubleshooting notes. We hope this tool saves the next person a few hours, too.

Thanks to the teams behind Google Colab, google-colab-cli, Qwen, SC117, Strata, Basalt, llama.cpp, Resin and the other projects Studio relies on.
