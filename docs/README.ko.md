# Colab GPU Studio

[简体中文](../README.md) · [繁體中文](README.zh-TW.md) · [English](README.en.md) · [日本語](README.ja.md) · **한국어**

[![AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-2563eb)](../LICENSE)

Windows에서 Google Colab GPU 세션을 관리하는 데스크톱 앱입니다. 원하는 GPU를 우선순위에 따라 요청하고 `nvidia-smi`로 실제 모델과 VRAM을 확인하세요. 머신이 바뀌어도 개발 도구에서는 같은 로컬 API 주소를 쓸 수 있습니다.

**어떤 GPU를 받았는지, 시간당 컴퓨팅 단위(CU)를 얼마나 쓰는지, 지금 어떤 모델이 실행 중인지** 한 화면에서 확인할 수 있습니다. 대시보드 위쪽에는 모든 계정의 합계가, 아래쪽에는 머신별 모델 정보가 표시됩니다.

![G4 세션에서 모델 ID, 컨텍스트 길이, VRAM 사용량과 생성 속도를 보여 주는 대시보드](dashboard.png)

*앱 화면은 중국어 간체로 표시됩니다. 아래 설명에는 화면에 나오는 버튼 이름을 그대로 적었습니다. 스크린샷의 계정, 잔액, 요율과 실행 데이터는 예시입니다. 배포 화면에는 참고용으로 과거 속도 측정값도 표시됩니다.*

## 우선순위에 따라 GPU 요청하기

왼쪽에서 사용할 수 있는 GPU를 선택하고 가장 원하는 기종을 맨 위로 옮기세요. 오른쪽에서 재시도 간격과 미확인 할당을 자동으로 해제할 시간을 설정할 수 있습니다. 사용 가능한 기종, 요금, 세션 시간은 Colab에서 결정합니다.

![왼쪽의 GPU 우선순위 목록과 오른쪽의 재시도 및 자동 해제 설정](gacha.png)

## 설치하기

Windows 10 / 11에서 다음 도구를 먼저 설치하세요.

[Git](https://git-scm.com/downloads/win) · [uv](https://docs.astral.sh/uv/getting-started/installation/) · [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)

PowerShell에서 아래 명령을 실행하세요. **Download ZIP**을 이용했다면 압축을 푼 폴더에서 PowerShell을 열고 처음 두 줄은 건너뛰세요.

```powershell
git clone https://github.com/gongzhang9396-ui/colab-gpu-studio.git
Set-Location -LiteralPath .\colab-gpu-studio
uv tool install google-colab-cli==0.8.1
uv sync --locked --python 3.13
.\启动_桌面应用.bat
```

- [google-colab-cli](https://pypi.org/project/google-colab-cli/0.8.1/) 설치를 마쳤다면 해당 줄도 생략하세요. `colab.exe`를 찾지 못하면 `uv tool update-shell`을 실행하고 터미널을 다시 열거나 **多账号与设置**에서 경로를 지정하세요.
- 데스크톱 앱은 `启动_桌面应用.bat` 또는 `启动_Colab_GPU_Studio.vbs`를 더블 클릭하세요. 로컬 브라우저에서 열려면 `启动_纯网页模式.bat`를 사용하세요.
- 프록시 풀을 사용할 때만 [Resin v1.4.1](https://github.com/Resinat/Resin/releases/tag/v1.4.1)이 필요합니다. `resin-windows-amd64.zip`의 압축을 풀고 실행 파일을 `bin\resin.exe`에 두세요. 기본 시스템 네트워크 모드에서는 필요하지 않습니다.

## 첫 세션 요청부터 해제까지

1. **多账号与设置**에서 로그인하고 권한을 부여하세요. 계정별 CU 잔액, 시간당 사용량과 마지막 갱신 시간을 확인하세요.
2. **智能抽卡 / 蹲卡**에서 자동 배포를 끄는 **不自动部署**를 선택한 뒤 **立即单抽一轮**을 눌러 한 번만 시도하세요. 주기적으로 요청할 때는 소리, 시스템 트레이 또는 웹훅으로 알림을 받을 수 있습니다.
3. **会话与保活**에서 GPU, VRAM과 서비스 상태를 확인하세요. A100도 40 GB와 80 GB가 있습니다. 조회에 실패했다면 새로 요청하기 전에 목록을 새로 고치세요.
4. **一键云端部署**에서 대상 머신을 선택하고 미리보기를 확인하세요. 배포를 시작하면 기존 추론 서비스가 교체됩니다. 완료 후 모델 ID, 컨텍스트 길이, 동시 처리 수를 확인한 뒤 짧은 요청을 보내 보세요.
5. **클라우드 파일을 저장하고 释放 버튼으로 세션을 해제하세요.** 계정을 새로 고쳐 실행 중인 머신 수와 CU 사용량을 확인하세요. 창을 닫으면 기본적으로 트레이로 최소화됩니다. 앱을 완전히 종료해도 클라우드 GPU는 해제되지 않습니다.

> **과금 주의**　자동 배포를 켜면 미확인 할당의 자동 해제 타이머가 꺼집니다. 배포에 실패하거나 GPU가 유휴 상태여도 CU가 차감될 수 있습니다. 타이머와 연결 유지 기능은 로컬 앱이 실행 중일 때만 작동하며 세션은 중간에 종료될 수 있습니다.

## 개발 도구 연결하기

**本地固定网关**에서 Base URL, 첫 실행 시 생성된 API 키, 모델 ID를 복사해 zcode, Cline, Cursor, OpenCode 등 호환 도구에 입력하세요. 게이트웨이는 SSE 스트리밍, 여러 업스트림 서버와 터널 주소 갱신을 지원합니다.

| 용도 | 기본 주소 |
| --- | --- |
| Studio 관리 화면 | `http://127.0.0.1:18765` |
| OpenAI 호환 Base URL | `http://127.0.0.1:8888/v1` |
| Anthropic Messages 전체 경로 | `http://127.0.0.1:8888/v1/messages` |

클라이언트가 `/v1/messages`를 자동으로 붙이면 `http://127.0.0.1:8888`만 입력하세요. 게이트웨이가 실행 중인데도 요청이 실패하면 모델과 터널을 따로 확인하세요.

## Qwen4 프리셋 고르기

왼쪽은 마지막으로 확인한 머신 설정이고 오른쪽은 적용할 설정의 미리보기입니다. 프리셋을 선택하면 미리보기가 바뀌고 **一键开始部署**를 누르면 기존 서비스가 교체됩니다.

![추론 엔진 세 가지와 양자화, 컨텍스트, KV 캐시 설정 미리보기](deploy.png)

| 작업 | 엔진과 가중치 | 기본값 |
| --- | --- | --- |
| G4에서 혼자 코딩 | [Basalt](https://github.com/jesdga95/basalt/releases/tag/v0.7.3) · [SC117 NVFP4](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt) | DFlash2, 256K, 슬롯 1개. 약 34.4 GB 별도 다운로드 |
| 긴 컨텍스트 | [Strata](https://github.com/Niko1221/Strata) · [SC117 GGUF](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF) | 80 / 96 GB는 Q6, 40 GB는 Q4로 모두 1M. 24 GB는 IQ3_XXS, 128K, 이미지 입력 끔 |
| 동시 작업 | [llama.cpp](https://github.com/ggml-org/llama.cpp) · SC117 GGUF | Q8, 512K 공유. 80 GB는 슬롯 2개, 96 GB는 4개 |

Qwen4는 기본적으로 SC117 커뮤니티 수정판을 사용합니다. 일부 프리셋에서는 공식 가중치도 선택할 수 있습니다. 96 GB 구성의 Strata는 기본적으로 KV 캐시를 VRAM에 유지합니다. 메모리 부족 등으로 설정이 낮아졌는지 시작 로그에서 확인하세요. 게이트웨이 측정에는 대기 시간과 추론 토큰이 포함되어 엔진의 디코딩 속도와 다를 수 있습니다.

사용자 지정 GGUF, ComfyUI, Whisper + FFmpeg + JupyterLab, Bash 스크립트도 지원합니다. 저장소에는 모델 가중치가 포함되지 않습니다. 배포 전 다운로드 출처, 디스크 공간과 라이선스를 확인하세요.

## 데이터 및 사용 시 주의 사항

- [Colab 이용 규칙](https://research.google.com/colaboratory/faq.html)을 준수하고 권한이 있는 계정과 리소스만 사용하세요. 여러 계정으로 한도를 우회하지 마세요. 요금제에서 원격 접속, 웹 UI와 백그라운드 실행을 허용하는지 확인하세요.
- 관리 화면에서 클라우드 명령을 실행할 수 있습니다. 관리 포트, 게이트웨이 및 프록시 관리 화면을 외부에 공개하지 마세요. 일부 프리셋이 만드는 임시 공개 터널의 주소와 키를 안전하게 보관하세요.
- OAuth 자격 증명은 운영체제의 자격 증명 관리자에 저장됩니다. `data/`에는 계정 설정, 세션 정보, 키, 구독 정보와 로그가 포함될 수 있습니다. 공유 전 민감한 정보, 이메일과 웹훅을 가리세요. 실행 중에는 외부 터미널에서 Colab CLI 계정을 전환하지 마세요.

## 기여하기

[Issues](https://github.com/gongzhang9396-ui/colab-gpu-studio/issues)에 문제를 제보하거나 풀 리퀘스트를 보내 주세요. 재현 단계, 예상 결과, 실제 결과와 민감한 정보를 제거한 로그를 첨부하세요. 배포 문제는 GPU, VRAM, 엔진과 프리셋도 알려 주세요. 화면을 공유할 때는 예시 데이터를 사용하세요.

프로젝트 폴더에서 `uv run --locked python -m unittest discover -s tests -v` 명령을 실행하세요. 일부 테스트에는 Node.js와 Bash가 필요합니다.

## 라이선스 및 면책 조항

Copyright © 2026 gongzhang9396-ui

[GNU AGPL 버전 3](../LICENSE)만 적용됩니다(`AGPL-3.0-only`). 상업적 이용이 가능합니다. 수정판을 배포할 때는 같은 라이선스의 소스 코드 제공 조건을 따라야 합니다. 수정판이 네트워크를 통한 원격 상호작용을 지원하면 원격 사용자가 해당 버전의 대응 소스 코드를 무료로 받을 수 있는 방법을 눈에 띄게 안내해야 합니다. 외부 도구와 모델에는 각자의 라이선스가 적용됩니다.

Google과 독립된 프로젝트이며 보증 없이 있는 그대로 제공됩니다. 계정 권한, 사용량과 요금을 확인하고 중요한 파일은 백업하세요.

## 감사의 글

실제 측정 결과와 문제 해결 경험을 나눠 주신 [LINUX DO](https://linux.do/) 커뮤니티 여러분께 감사드립니다. 이 도구가 다음 사용자의 시행착오도 조금이나마 줄여 주기를 바랍니다.

다음 프로젝트를 비롯한 여러 오픈 소스 프로젝트의 개발자분들께도 감사드립니다.

Google Colab · google-colab-cli · Qwen · SC117 · Strata · Basalt · llama.cpp · Resin
