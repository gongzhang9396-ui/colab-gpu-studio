"""Deployment settings and shared Colab helpers for Qwen4."""
import secrets
import shlex


def strata_tiers(packs):
    """Same defaults for the Studio preview and the remote nvidia-smi decision."""
    tiers = []
    for minimum, default, vision in (
        (85000, "UD-Q6_K_XL", "on"),
        (70000, "UD-Q6_K_XL", "on"),
        (36000, "UD-Q4_K_XL", "cpu"),
        (0, "GSQ-RCO-IQ3_XXS", "off"),
    ):
        configs = {}
        for key, spec in packs.items():
            if not minimum:
                ctx, kv = spec["l4_default_ctx"], spec["l4_default_kv"]
            elif minimum == 36000 and key in ("UD-Q5_K_XL", "UD-Q6_K_XL", "UD-Q8_K_XL"):
                ctx, kv = "512k", "int8"
            else:
                ctx, kv = "1m", "int8"
            configs[key] = dict(context=ctx, kv=kv, kv_1m="q4_0" if ctx == "512k" else kv)
        tiers.append(dict(min_mb=minimum, pack=default, vision=vision, configs=configs,
                          kv_location="gpu" if minimum >= 85000 else "auto"))
    return tiers


QWEN_DOWNLOAD = r"""
# Publish only complete files. Never resume a sparse aria2 download with curl.
dl_file() {
    local url="$1" dir="$2" name="$3" sha="${4:-}" size="${5:-}"
    local dst="$dir/$name" tmp="$dir/$name.part"
    mkdir -p "$dir"
    if [[ -z "$size" ]]; then
        size=$(curl -fsSI --connect-timeout 15 --max-time 45 "$url" |
            awk 'tolower($1)=="x-linked-size:" {gsub(/\r/,"",$2); print $2}')
    fi
    [[ "$size" =~ ^[1-9][0-9]*$ ]] || { echo "[ERROR] 未取得文件长度 $name"; return 1; }
    if [[ -s "$dst" && ! -e "$dst.aria2" && $(stat -Lc %s "$dst") == "$size" ]]; then
        if [[ -z "$sha" ]] || echo "$sha  $dst" | sha256sum -c -; then
            echo "[CACHE] $name ($size bytes)"
            return 0
        fi
    fi
    echo "[DL] $name ($size bytes)"
    if command -v aria2c >/dev/null; then
        aria2c -x 12 -s 12 -k 1M --file-allocation=none --continue=true --auto-file-renaming=false \
            --allow-overwrite=true --summary-interval=15 --console-log-level=warn \
            -d "$dir" -o "$name.part" "$url" || return 1
    else
        tmp="$dst.curl"
        curl -fSL -C - -o "$tmp" "$url" || return 1
    fi
    [[ $(stat -Lc %s "$tmp") == "$size" && ! -e "$tmp.aria2" ]] || { echo "[ERROR] 文件不完整 $name"; return 1; }
    if [[ -n "$sha" ]]; then
        echo "$sha  $tmp" | sha256sum -c - || { rm -f "$tmp"; return 1; }
    fi
    mv -f "$tmp" "$dst"
    rm -f "$dst.aria2"
}
"""

QWEN_TUNNEL = r"""
TUNNEL_URL=""
if pgrep -af '^/content/qwen4_studio/cloudflared tunnel .*--url http://127\.0\.0\.1:8000( |$)' >/dev/null && [[ -f "$LOG_DIR/cloudflared.log" ]]; then
    TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" | tail -1 || true)
fi
if [[ -z "$TUNNEL_URL" ]]; then
    nohup "$WORK_DIR/cloudflared" tunnel --protocol http2 --url "http://127.0.0.1:$PORT" --no-autoupdate > "$LOG_DIR/cloudflared.log" 2>&1 &
    echo $! > "$WORK_DIR/cloudflared.pid"
    for i in $(seq 1 30); do
        TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" | tail -1 || true)
        [[ -n "$TUNNEL_URL" ]] && break
        sleep 1
    done
fi
[[ -n "$TUNNEL_URL" ]] || { echo "[ERROR] 未取得端口 8000 的隧道地址"; exit 1; }
"""


def build_basalt_bash(params):
    """SC117 Blackwell release, isolated from the Strata GGUF cache."""
    key = (params.get("api_key") or "").strip() or f"sk-basalt-{secrets.token_hex(16)}"
    return r"""#!/usr/bin/env bash
set -euo pipefail
umask 077
WORK_DIR=/content/qwen4_studio
LOG_DIR="$WORK_DIR/logs"
PORT=8000
ROOT="$WORK_DIR/basalt-0.7.3"
BIN="$ROOT/basalt-v0.7.3-linux-x64/bin/basalt"
FILE="Qwen4-35B-A3B-abliterated-NVFP4.basalt"
export API_KEY=__API_KEY__
export GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)
export VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1)
CC=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -1)
if [[ "$CC" != 12.0 || "$VRAM_MB" -lt 85000 ]]; then
    echo "[ERROR] 此预设只面向 96GB Blackwell sm_120，其他显卡请选择 Strata"
    exit 1
fi
mkdir -p "$ROOT" "$LOG_DIR"
cd "$ROOT"
__QWEN_DOWNLOAD__
echo "[1/4] 核对 Basalt 0.7.3 Linux x64 发行包"
dl_file "https://github.com/jesdga95/basalt/releases/download/v0.7.3/basalt-v0.7.3-linux-x64.tar.gz" "$ROOT" release.tar.gz 800395a6520157e02096d9397548e8da0f492077e13b4c8fbc409659132852a3 84640150
tar -xzf release.tar.gz
"$BIN" --version
if [[ ! -x "$WORK_DIR/cloudflared" ]]; then
    curl -fsSL -o "$WORK_DIR/cloudflared" https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
    chmod +x "$WORK_DIR/cloudflared"
fi
echo "[2/4] 下载并校验 SC117 NVFP4 权重，约 34.4 GB"
dl_file "https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-Basalt/resolve/main/Qwen4-35B-A3B-abliterated-NVFP4.basalt" "$ROOT" "$FILE" 75c5399dafda59944137ffc470882b0e9fb006957697ee32deadefb84ed36edf 34384266513
echo "[3/4] 切换到 Basalt，等待权重加载完成"
rm -f "$WORK_DIR/endpoint_info.json" /content/colab_studio/endpoint_info.json
pkill -f '[q]wen4_studio/basalt-0.7.3/server.key' || true
pkill -x llama-server 2>/dev/null || true
if [[ -x /content/strata_studio/bin/strata ]]; then
    STRATA_DATA_DIR=/content/strata_studio/data /content/strata_studio/bin/strata launch --stop || true
fi
pkill -f "serve/server.py" || true
sleep 2
__QWEN_TUNNEL__
printf '%s\n' "$API_KEY" > "$ROOT/server.key"
cat > "$WORK_DIR/start_basalt.sh" <<SH
#!/usr/bin/env bash
cd "$ROOT"
nohup "$BIN" serve --model "$ROOT/$FILE" --host 127.0.0.1 --port $PORT \\
    --allowed-host "${TUNNEL_URL#https://}" --api-key-file "$ROOT/server.key" --alias qwen4-sc117-nvfp4 \\
    --max-context 262144 --kv int8 --max-running 1 --vision dynamic --reasoning-effort high \\
    </dev/null > "$LOG_DIR/basalt.log" 2>&1 &
echo \$! > "$ROOT/server.pid"
SH
chmod 700 "$WORK_DIR/start_basalt.sh"
bash "$WORK_DIR/start_basalt.sh"
export TUNNEL_URL
python3 - <<'PY'
import json, os, time, urllib.request
base = "http://127.0.0.1:8000"
key = os.environ["API_KEY"]
headers = {"Authorization": "Bearer " + key}
for _ in range(120):
    try:
        with urllib.request.urlopen(base + "/health", timeout=3) as r:
            health = json.load(r)
    except OSError:
        health = {}
    if health.get("service") == "basalt" and health.get("loaded"):
        break
    time.sleep(2)
else:
    raise SystemExit("Basalt 未加载成功，请查 logs/basalt.log")
req = urllib.request.Request(base + "/v1/models", headers=headers)
with urllib.request.urlopen(req, timeout=5) as r:
    alias = json.load(r)["data"][0]["id"]
if alias != "qwen4-sc117-nvfp4" or not health.get("api_key") or not health.get("max_context"):
    raise SystemExit("模型、上下文或鉴权与部署不符")
url = os.environ["TUNNEL_URL"]
settings = dict(context="256k", kv="int8", vision="dynamic", drafting="dflash2", slots=1)
info = dict(
    service_type="llama_server", engine="basalt", port=8000, gpu=os.environ["GPU_NAME"],
    vram_mb=int(os.environ["VRAM_MB"]), model_alias=alias, api_key=key,
    ctx_size=int(health["max_context"]), slots=1, vision=health.get("images"), drafting="dflash2",
    quant="Basalt 0.7.3 · SC117 无审查 · NVFP4 · DFlash2",
    deployment=dict(source="sc117_abliterated", pack="NVFP4", effort="high", planned=settings, launched=settings),
    tunnel_url=url, openai_base_url=url+"/v1", anthropic_base_url=url,
    restart_cmd="bash /content/qwen4_studio/start_basalt.sh",
    cloudflared_bin="/content/qwen4_studio/cloudflared", cloudflared_log="/content/qwen4_studio/logs/cloudflared.log",
)
with open("/content/qwen4_studio/endpoint_info.json","w") as f:
    json.dump(info, f)
print("[4/4] 已核验 Basalt 加载、鉴权和模型", alias, info["ctx_size"])
PY
""".replace("__QWEN_DOWNLOAD__", QWEN_DOWNLOAD).replace("__QWEN_TUNNEL__", QWEN_TUNNEL).replace("__API_KEY__", shlex.quote(key))
