# Colab GPU Studio

[简体中文](../README.md) · [繁體中文](README.zh-TW.md) · [English](README.en.md) · **日本語** · [한국어](README.ko.md)

[![AGPL-3.0-only](https://img.shields.io/badge/license-AGPL--3.0--only-2563eb)](../LICENSE)

Google Colab の GPU セッションを Windows から管理するデスクトップアプリです。希望する GPU を優先順にリクエストし、割り当てられた機種と VRAM を `nvidia-smi` で確認できます。マシンを切り替えても、開発ツールからは同じローカル API アドレスを使えます。

**どの GPU が割り当てられたか、1 時間に何 CU 消費するか、今どのモデルが動いているか**をダッシュボードで確認できます。上段は全アカウントの合計、下段はマシンごとのモデル情報です。

![G4 のモデル名、コンテキスト長、VRAM 使用量、生成速度を表示したダッシュボード](dashboard.png)

*アプリの表示言語は簡体字中国語です。以下のボタン名は画面の表記に合わせています。画像内のアカウント、残高、消費率、稼働データはサンプルです。デプロイ画面には過去の速度測定値も参考として表示されます。*

## GPU を優先順にリクエストする

左側で候補を選び、第一希望を先頭に移動します。右側で再試行の間隔と、割り当てを確認しなかった場合の自動解放までの時間を設定できます。機種の空き状況、料金、利用可能時間は Colab 側で決まります。

![左側に GPU の優先順位、右側に再試行と自動解放の設定](gacha.png)

## インストール

Windows 10 / 11 用です。事前に次のツールを用意してください。

[Git](https://git-scm.com/downloads/win) · [uv](https://docs.astral.sh/uv/getting-started/installation/) · [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)

PowerShell で実行します。**Download ZIP** を使う場合は、展開したフォルダーで PowerShell を開き、最初の 2 行を飛ばしてください。

```powershell
git clone https://github.com/gongzhang9396-ui/colab-gpu-studio.git
Set-Location -LiteralPath .\colab-gpu-studio
uv tool install google-colab-cli==0.8.1
uv sync --locked --python 3.13
.\启动_桌面应用.bat
```

- [google-colab-cli](https://pypi.org/project/google-colab-cli/0.8.1/) がインストール済みなら、その行も省略できます。`colab.exe` が見つからない場合は `uv tool update-shell` を実行し、ターミナルを開き直すか、「多账号与设置」でパスを指定します。
- デスクトップ版は `启动_桌面应用.bat` または `启动_Colab_GPU_Studio.vbs`、ブラウザー版は `启动_纯网页模式.bat` をダブルクリックします。
- プロキシプールを使う場合のみ、[Resin v1.4.1](https://github.com/Resinat/Resin/releases/tag/v1.4.1) の `resin-windows-amd64.zip` を展開し、実行ファイルを `bin\resin.exe` に配置します。標準のネットワーク設定では不要です。

## 申請から解放まで

1. 「多账号与设置」でログインし、アクセスを許可します。アカウント別のコンピューティングユニット（CU）残高、消費率、最終更新時刻を確認します。
2. 「智能抽卡 / 蹲卡」で自動デプロイを無効にする「不自动部署」を選び、「立即单抽一轮」で 1 回試します。定期的に試す場合は、音、システムトレイ、Webhook で通知を受け取れます。
3. 「会话与保活」で GPU、VRAM、サービスの状態を確認します。A100 には 40 GB と 80 GB の機種があります。検出に失敗したら、再申請の前に一覧を更新してください。
4. 「一键云端部署」で対象を選び、プレビューを確認します。デプロイを開始すると既存の推論サービスが置き換わります。完了後、モデル名、コンテキスト長、同時実行数を確認し、短いリクエストで動作を試します。
5. **クラウド上のファイルを保存し、「释放」でセッションを解放します。** アカウントを更新して稼働台数と消費率を確認します。ウィンドウを閉じると既定ではトレイに格納されます。アプリを終了しても GPU は解放されません。

> **課金に注意**　自動デプロイを有効にすると、未確認時の自動解放タイマーは無効になります。デプロイに失敗した場合や GPU がアイドル状態でも CU を消費することがあります。タイマーと接続維持にはローカルアプリの起動が必要です。セッションが途中で終了する場合もあります。

## 開発ツールから接続する

「本地固定网关」から Base URL、初回起動時に生成された API キー、モデル ID をコピーして、zcode、Cline、Cursor、OpenCode などに設定します。SSE ストリーミング、複数の接続先、トンネル URL の更新に対応しています。

| 用途 | 既定のアドレス |
| --- | --- |
| Studio 管理画面 | `http://127.0.0.1:18765` |
| OpenAI 互換 Base URL | `http://127.0.0.1:8888/v1` |
| Anthropic Messages の完全な URL | `http://127.0.0.1:8888/v1/messages` |

クライアントが `/v1/messages` を自動付加する場合は `http://127.0.0.1:8888` を使います。ゲートウェイの起動後も接続できない場合、モデルとトンネルを個別に確認します。

## Qwen4 のプリセットを選ぶ

左側は前回検出した設定、右側は次に適用する設定です。プリセットを選ぶとプレビューが更新され、「一键开始部署」を押すとサービスの置き換えが始まります。

![3 種類のエンジンと量子化、コンテキスト、KV キャッシュの設定](deploy.png)

| 用途 | エンジンと重み | 既定値 |
| --- | --- | --- |
| G4 での個人開発 | [Basalt](https://github.com/jesdga95/basalt/releases/tag/v0.7.3) · [SC117 NVFP4](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt) | DFlash2、256K、1 スロット。別途約 34.4 GB のダウンロードが必要 |
| 長いコンテキスト | [Strata](https://github.com/Niko1221/Strata) · [SC117 GGUF](https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF) | 80 / 96 GB は Q6、40 GB は Q4 でいずれも 1M。24 GB は IQ3_XXS、128K、画像入力なし |
| 並列処理 | [llama.cpp](https://github.com/ggml-org/llama.cpp) · SC117 GGUF | Q8、512K を共有。80 GB は 2 スロット、96 GB は 4 スロット |

Qwen4 の既定は SC117 のコミュニティ改変版です。一部のプリセットでは公式の重みも選べます。96 GB 構成の Strata は既定で KV キャッシュを VRAM に保持します。メモリ不足などで設定が下がる場合があるため、起動ログを確認してください。ゲートウェイ側の測定は待ち時間や推論トークンを含み、エンジンのデコード速度とは異なる場合があります。

任意の GGUF、ComfyUI、Whisper + FFmpeg + JupyterLab、Bash スクリプトにも対応します。モデルの重みは同梱されません。ダウンロード元、空き容量、ライセンスを事前に確認してください。

## 利用上の注意

- [Colab の利用ルール](https://research.google.com/colaboratory/faq.html) に従い、権限のあるアカウントとリソースのみ使用してください。複数アカウントで制限を回避せず、リモート接続、Web UI、バックグラウンド処理に関するプランの条件を確認してください。
- 管理画面からクラウド上でコマンドを実行できます。管理ポート、ゲートウェイ、プロキシ管理画面を外部に公開しないでください。一部のプリセットが作成する一時公開トンネルの URL とキーは厳重に管理してください。
- OAuth 認証情報は OS の資格情報マネージャーに保存されます。`data/` にはアカウント設定、セッション、キー、購読情報、ログが含まれる場合があります。共有前に機密情報、メールアドレス、Webhook を伏せてください。起動中は別のターミナルから Colab CLI のアカウントを切り替えないでください。

## 開発に参加する

[Issues](https://github.com/gongzhang9396-ui/colab-gpu-studio/issues) への報告やプルリクエストを歓迎します。再現手順、期待する結果、実際の結果を記し、機密情報を除いたログを添えてください。デプロイの問題は GPU、VRAM、エンジン、プリセットも記載してください。画面例にはサンプルデータを使ってください。

プロジェクトフォルダーで `uv run --locked python -m unittest discover -s tests -v` を実行します。一部のテストには Node.js と Bash が必要です。

## ライセンスと免責事項

Copyright © 2026 gongzhang9396-ui

[GNU AGPL 第 3 版のみ](../LICENSE)（`AGPL-3.0-only`）で提供します。商用利用は可能です。改変版を配布する際は、同ライセンスのソース提供条件に従ってください。改変版がネットワーク経由の操作に対応する場合、リモート利用者が対応するソースを無償で取得できる方法を目立つ場所に示す必要があります。外部ツールとモデルにはそれぞれのライセンスが適用されます。

Google とは独立したプロジェクトです。現状のまま無保証で提供します。権限、使用量、料金をご自身で確認し、重要なファイルをバックアップしてください。

## 謝辞

実測結果やトラブルの解決方法を共有してくださった [LINUX DO](https://linux.do/) の皆さんに感謝します。このツールが次の方の試行錯誤を少しでも減らせれば幸いです。

以下をはじめとする各プロジェクトの開発者の皆さんにも感謝します。

Google Colab · google-colab-cli · Qwen · SC117 · Strata · Basalt · llama.cpp · Resin
