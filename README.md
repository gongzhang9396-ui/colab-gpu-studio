# Colab GPU Studio

**简体中文** · [繁體中文](docs/README.zh-TW.md) · [English](docs/README.en.md) · [日本語](docs/README.ja.md) · [한국어](docs/README.ko.md)

[![AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-2563eb)](LICENSE)

一个管理 Google Colab GPU 会话的 Windows 桌面工具。选好想用的显卡，按优先级尝试申请，分配后用 `nvidia-smi` 核对型号和显存。部署完成后，编程客户端可以一直使用同一个本地 API 地址。

**抽到的是哪张卡？每小时消耗多少 CU？现在跑的到底是哪个模型？** 总览把这三个答案放在同一屏。上方是所有账号的合计，下方按机器显示模型、量化、上下文和生成速度。

![总览仪表盘显示一台 G4、当前模型的 1M 上下文和显存占用](docs/dashboard.png)

*界面使用简体中文。截图中的账号、余额、费率和运行数据均为模拟值。部署页另有历史测速，仅供参考。*

## 按优先级申请 GPU

在左侧勾选可以接受的卡型，把最想要的排在第一位。右侧可以选择只试一轮，或设置再次尝试的间隔和无人确认时的释放时间。

![Colab GPU Studio 的抽卡界面，左侧选择显卡和优先级，右侧设置轮询间隔与无人确认释放时间](docs/gacha.png)

实际可用的卡型、价格和运行时长由 Colab 决定。

## 第一次运行

适用于 Windows 10 / 11。准备好 [Git](https://git-scm.com/downloads/win)、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和 [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。如果使用 GitHub 的 **Download ZIP**，解压后在项目目录打开 PowerShell，跳过前两行。

```powershell
git clone https://github.com/gongzhang9396-ui/colab-gpu-studio.git
Set-Location -LiteralPath .\colab-gpu-studio
uv tool install google-colab-cli==0.8.1
uv sync --locked --python 3.13
.\启动_桌面应用.bat
```

- 已安装 [google-colab-cli](https://pypi.org/project/google-colab-cli/0.8.1/) 的用户可以跳过工具安装。若找不到 `colab.exe`，运行 `uv tool update-shell` 后重新打开终端，或在「多账号与设置」指定路径。
- 日常双击 `启动_桌面应用.bat` 或 `启动_Colab_GPU_Studio.vbs`。也可用 `启动_纯网页模式.bat` 打开本机浏览器界面。
- 可选的代理池功能依赖 [Resin v1.4.1](https://github.com/Resinat/Resin/releases/tag/v1.4.1)。如需使用，下载 `resin-windows-amd64.zip`，将解压出的程序放到项目的 `bin\resin.exe`。默认系统网络模式无需这个文件。

## 从申请到释放

1. **登录并看余额**。在「多账号与设置」完成授权。总览显示所有账号的 CU 合计，每个账号的余额和计费速率在下方单独列出。网络异常时留意最后更新时间。
2. **先单抽一轮**。在「智能抽卡 / 蹲卡」勾选目标、调整顺序，第一次建议选择「不自动部署」，点「立即单抽一轮」。也可按间隔尝试，分配后通过声音、托盘或可选 Webhook 提醒。
3. **核对实卡**。在「会话与保活」查看型号、显存、GPU 占用和服务状态。比如同样叫 A100，分到的可能是 40 GB，也可能是 80 GB。探测失败时先刷新会话，避免重复申请。
4. **部署模型**。在「一键云端部署」选择目标机器，核对预览再启动。部署会替换这台机器上的推理服务。等到部署成功，再核对实际模型、上下文和并发数，并用一条短请求验证。
5. **用完释放**。先保存云端文件，再释放对应会话。刷新账号确认活动实例数及扣费速率。关闭窗口默认最小化到托盘，彻底退出本地程序也不会自动释放云端 GPU。

> **计费提醒**　选择抽中自动部署后，无人确认自动释放倒计时会关闭。即使部署失败、GPU 利用率为零，已分配的机器仍可能扣费。保活和倒计时依赖本机程序运行，不能保证会话持续在线。

## 接入编程客户端

在「本地固定网关」复制 Base URL、API Key 和当前模型 ID。可用于 zcode、Cline、Cursor、OpenCode 等支持自定义接口的客户端。网关支持 SSE 流式输出、多上游路由和隧道地址更新。

| 用途 | 默认本地地址 |
| --- | --- |
| Studio 管理界面 | `http://127.0.0.1:18765` |
| OpenAI 兼容 Base URL | `http://127.0.0.1:8888/v1` |
| Anthropic Messages 完整请求路径 | `http://127.0.0.1:8888/v1/messages` |

如客户端会自动拼接 `/v1/messages`，只填 `http://127.0.0.1:8888`。首次启动会生成本机网关密钥，请从界面复制。网关在线只代表本地进程在运行，模型和隧道还需分别检查。

## Qwen4 部署选择

左侧是机器上次探测到的配置，右侧是准备部署的方案。选择预设只会更新预览，点击「一键开始部署」才会替换服务。

![部署页左侧对比 Strata、Basalt 和 llama.cpp，右侧预览量化、上下文及 KV 缓存](docs/deploy.png)

| 场景 | 引擎与预设 | 默认参数 |
| --- | --- | --- |
| G4 单人编程 | [Basalt](https://github.com/jesdga95/basalt/releases/tag/v0.7.3) · [SC117 NVFP4](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt) | DFlash2、256K、单路，独立权重包约 34.4 GB |
| 长上下文 | [Strata](https://github.com/Niko1221/Strata) · [SC117 GGUF](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF) | 80 / 96 GB 默认 Q6，40 GB 默认 Q4，均预设 1M。24 GB 默认 IQ3_XXS、128K、关闭视觉 |
| 多路并发 | [llama.cpp](https://github.com/ggml-org/llama.cpp) · SC117 GGUF | 80 / 96 GB 默认 Q8、512K 共享上下文，分别为 2 / 4 路 |

默认 Qwen4 预设使用 SC117 社区修改版。可按需改选官方权重。Strata 在 96 GB 档默认将 KV 缓存放在显存中。部署出现显存不足等情况时，部分预设会降档，实际参数以启动记录为准。网关测速包含等待和思考 token，与引擎解码速度的统计口径不同。

另有通用 GGUF、ComfyUI、Whisper + FFmpeg + JupyterLab 和自定义 Bash 脚本入口。仓库不包含模型权重。部署前请检查下载来源、磁盘需求和相应许可。

## 数据和使用边界

- 这是个人开发的第三方项目。请遵守 [Google Colab 使用规则](https://research.google.com/colaboratory/faq.html)，只管理自己有权限的账号和资源，勿通过多账号规避配额或访问限制。不同套餐对远程访问、Web UI 和后台运行有不同限制。
- 管理界面可以执行云端命令，默认仅供本机使用。不要将管理端口、网关或代理管理页面直接暴露到公网。部署预设可能创建临时公网隧道，请妥善保管地址和密钥。
- OAuth 凭据使用系统凭据管理器。项目下的 `data/` 还会保存账号配置、会话、密钥、订阅和日志。分享截图或提交 Issue 前，请遮住邮箱、密钥、隧道地址、订阅链接与 Webhook。
- Studio 运行期间请避免在外部终端同时切换 Colab CLI 登录账号，以免干扰凭据管理。

## 参与贡献

欢迎在 [Issues](https://github.com/gongzhang9396-ui/colab-gpu-studio/issues) 反馈问题，或提交 Pull Request。请附复现步骤、预期和实际结果。部署问题请注明 GPU、显存、引擎和预设。只贴脱敏后的相关日志。

在项目目录运行 `uv run --locked python -m unittest discover -s tests -v`。部分测试需要 Node.js 和 Bash。修改界面时，请附使用示例数据的截图。

## 许可证与免责声明

Copyright © 2026 gongzhang9396-ui

本项目按 [GNU AGPL 第 3 版](LICENSE)（`AGPL-3.0-only`）授权。允许商用。分发修改版时须遵守同一许可证的源码提供要求。如果修改后的程序支持用户通过网络远程交互，还须显著提供免费获取该版本对应源码的入口。第三方工具和模型各自适用其原有许可。

本项目与 Google 无隶属关系，按现状提供，不作任何保证。请自行确认账号权限、用量和费用，重要数据请另行保存。

## 致谢

特别感谢 [LINUX DO](https://linux.do/) 和社区里乐于分享的佬友们。很多时候，看到别人晒出一次实测、讲清一个踩过的坑，就能少折腾一个晚上。把这个小工具分享出来，也希望能帮下一位佬友省点时间。

感谢 Google Colab、google-colab-cli、Qwen、SC117、Strata、Basalt、llama.cpp、Resin 以及其他上游项目的开发者。
