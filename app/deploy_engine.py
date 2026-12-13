from __future__ import annotations

import base64
import gzip
import json
import shlex
import secrets
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from .colab_runner import ColabRunner
from .config import AppStore, EventBus, now_str, now_ts
from .session_manager import SessionManager
from .qwen4 import QWEN_DOWNLOAD, QWEN_TUNNEL, build_basalt_bash, strata_tiers

PRESET_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "qwen4_strata_dflash2",
        "category": "qwen",
        "l4_recommended": True,
        "name": "Qwen4-35B-A3B · SC117 无审查 · Strata",
        "badge": "单人编程 · 长对话",
        "description": "单路 DFlash2。80G / 96G 默认 Q6，40G 用 Q4，24G 用 IQ3_XXS。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen4_basalt",
        "category": "qwen",
        "l4_recommended": False,
        "name": "Qwen4-35B-A3B · SC117 无审查 · Basalt",
        "badge": "G4 Blackwell · NVFP4",
        "description": "独立 NVFP4 权重包，单路 DFlash2，需要 Blackwell sm_120 和 CUDA 13。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen4_pro",
        "category": "qwen",
        "l4_recommended": True,
        "name": "Qwen4-35B-A3B · llama.cpp",
        "badge": "多路并发 · GGUF",
        "description": "可选 SC117、AtomicChat 和官方权重。80G / 96G 默认 Q8 与多路共享上下文，多人同时请求时单路速度可能下降。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen35_35b_moe",
        "category": "qwen",
        "l4_recommended": True,
        "name": "Qwen3.5-35B-A3B 多模态极速版",
        "badge": "⭐ L4 24GB 纯显存免卸载 · 视觉+长文",
        "description": "35B MoE（3B 激活）+ 原生视觉读图。L4 24GB 直接纯显存跑 UD-IQ4_NL (16.6GB) + 131K 上下文，无需 CPU 卸载、速度飞快；大卡自动升 Q6_K/Q8_0。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen3_coder_30b",
        "category": "qwen",
        "l4_recommended": True,
        "name": "Qwen3-Coder-30B-A3B 代码 Agent 极速版",
        "badge": "💻 L4 24GB 写代码神器 · 80~110 tok/s",
        "description": "阿里代码专精 MoE（30B 总参 / 3B 激活），L4 24GB 纯显存跑 Q4_K_M (17.3GB) + 131K 上下文，直连 Cline / Roo Code / Cursor / Claude Code 飞起。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen35_27b_dense",
        "category": "qwen",
        "l4_recommended": True,
        "name": "Qwen3.5-27B 稠密精研版（逻辑 / 文案 / 读图）",
        "badge": "🧠 L4 24GB 稠密旗舰 · 强逻辑与长文案",
        "description": "27B 稠密全参 + 原生视觉。L4 24GB 纯显存跑 Q4_K_M (15.6GB) 或 Q5_K_M (18.3GB) + 视觉读图，文案润色、复杂指令遵循和逻辑稳如老狗。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen3_thinking_30b",
        "category": "qwen",
        "l4_recommended": True,
        "name": "Qwen3-30B-A3B-Thinking 深度推理版",
        "badge": "⚡ L4 24GB 深度思考 · 数学 / 逆向 / 策略分析",
        "description": "专为长思维链推理优化的 30B-A3B MoE，L4 24GB 纯显存跑 Q4_K_M (17.3GB) + 131K 上下文，适合深度分析、逆向推演与选题策划。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen3_14b_fast",
        "category": "qwen",
        "l4_recommended": True,
        "name": "Qwen3-14B 无损 Q8_0 高并发打工版",
        "badge": "🚀 L4 24GB 无损 Q8_0 · 4路并发 · 批量改写/翻译",
        "description": "14B Q8_0 几乎无损量化 (14.6GB) + 4 路高并发共享池，L4 低成本 (2.73 CU/h) 批量洗稿、字幕翻译、批处理总结的性价比天花板。",
        "service_type": "llama_server",
    },
    {
        "id": "qwen3_coder_next",
        "category": "qwen",
        "l4_recommended": False,
        "name": "Qwen3-Coder-Next (80B-A3B) 超大代码旗舰",
        "badge": "👑 A100 80G / H100 / G4 96G 专属大卡代码王",
        "description": "80B 总参 MoE 超大规模代码模型。80G/96G 跑 Q4_K_M (45.2GB) + 256K，40G 跑 UD-IQ3_S，L4 24G 仅做 UD-IQ1_M 尝鲜（强烈建议大卡使用）。",
        "service_type": "llama_server",
    },
    {
        "id": "generic_gguf",
        "category": "custom",
        "l4_recommended": True,
        "name": "通用 HuggingFace GGUF 自由部署",
        "badge": "🧩 任意 GGUF + 可选视觉 mmproj + 一键模板",
        "description": "填入任意 HuggingFace GGUF 仓库与文件名（支持多 shard 与视觉 mmproj），内置常用模型快捷填入，自动启动 llama-server 并接入本地固定网关。",
        "service_type": "llama_server",
    },
    {
        "id": "comfyui_studio",
        "category": "media",
        "l4_recommended": True,
        "name": "ComfyUI 生图 / 视频创作工作站",
        "badge": "🎨 自媒体生图/视频 · 适合 G4 96GB / L4 24GB",
        "description": "一键安装 ComfyUI + ComfyUI-Manager，已内置 CORS 与 HTTP/2 隧道修复，本地浏览器直连跑 Flux / Z-Image / Wan 视频工作流。",
        "service_type": "comfyui",
    },
    {
        "id": "media_worker",
        "category": "media",
        "l4_recommended": True,
        "name": "自媒体音视频工具箱 (Whisper + FFmpeg GPU)",
        "badge": "🎬 省钱 · 适合 L4 挂机提取字幕/剪辑转码",
        "description": "预装 faster-whisper、yt-dlp、FFmpeg GPU 与 JupyterLab + 公网隧道，适合批量提取字幕、音视频转码与语音处理。",
        "service_type": "jupyter",
    },
    {
        "id": "custom_script",
        "category": "custom",
        "l4_recommended": True,
        "name": "自定义 Bash 脚本一键部署",
        "badge": "🛠️ 自由扩展",
        "description": "输入任意 Bash 安装/启动脚本并推送到选中 Colab GPU 上流式执行。",
        "service_type": "custom",
    },
]

# Verified HuggingFace specs for the adaptive Qwen model family
ADAPTIVE_QWEN_SPECS: Dict[str, Dict[str, Any]] = {
    "qwen35_35b_moe": {
        "title": "Qwen3.5-35B-A3B 多模态 MoE",
        "repo": "unsloth/Qwen3.5-35B-A3B-GGUF",
        "alias": "Qwen3.5-35B-A3B",
        "mmproj": "mmproj-BF16.gguf",
        "has_vision": True,
        "sampling_profile": "qwen35",
        "tiers": {
            "80g": ("Q8_0 (80G/96G 满血)", "Qwen3.5-35B-A3B-Q8_0.gguf", 262144, 4),
            "40g": ("Q6_K (40G 高精度)", "Qwen3.5-35B-A3B-Q6_K.gguf", 131072, 2),
            "24g": ("UD-IQ4_NL (L4 24G 纯显存黄金版)", "Qwen3.5-35B-A3B-UD-IQ4_NL.gguf", 131072, 2),
        },
        "quants": {
            "UD-IQ4_XS": "Qwen3.5-35B-A3B-UD-IQ4_XS.gguf",
            "UD-IQ4_NL": "Qwen3.5-35B-A3B-UD-IQ4_NL.gguf",
            "Q4_K_M": "Qwen3.5-35B-A3B-Q4_K_M.gguf",
            "Q6_K": "Qwen3.5-35B-A3B-Q6_K.gguf",
            "Q8_0": "Qwen3.5-35B-A3B-Q8_0.gguf",
        },
    },
    "qwen3_coder_30b": {
        "title": "Qwen3-Coder-30B-A3B 代码专精 MoE",
        "repo": "unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF",
        "alias": "Qwen3-Coder-30B-A3B",
        "mmproj": "",
        "has_vision": False,
        "sampling_profile": "coder",
        "tiers": {
            "80g": ("Q8_0 (80G/96G 满血)", "Qwen3-Coder-30B-A3B-Instruct-Q8_0.gguf", 262144, 4),
            "40g": ("Q6_K (40G 高精度)", "Qwen3-Coder-30B-A3B-Instruct-Q6_K.gguf", 131072, 2),
            "24g": ("Q4_K_M (L4 24G 纯显存满速)", "Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf", 131072, 2),
        },
        "quants": {
            "Q4_K_M": "Qwen3-Coder-30B-A3B-Instruct-Q4_K_M.gguf",
            "Q5_K_M": "Qwen3-Coder-30B-A3B-Instruct-Q5_K_M.gguf",
            "Q6_K": "Qwen3-Coder-30B-A3B-Instruct-Q6_K.gguf",
            "Q8_0": "Qwen3-Coder-30B-A3B-Instruct-Q8_0.gguf",
        },
    },
    "qwen35_27b_dense": {
        "title": "Qwen3.5-27B 稠密旗舰 + 视觉",
        "repo": "unsloth/Qwen3.5-27B-GGUF",
        "alias": "Qwen3.5-27B",
        "mmproj": "mmproj-BF16.gguf",
        "has_vision": True,
        "sampling_profile": "qwen35",
        "tiers": {
            "80g": ("Q8_0 (80G/96G 满血)", "Qwen3.5-27B-Q8_0.gguf", 262144, 4),
            "40g": ("Q6_K (40G 高精度)", "Qwen3.5-27B-Q6_K.gguf", 131072, 2),
            "24g": ("Q4_K_M (L4 24G 纯显存)", "Qwen3.5-27B-Q4_K_M.gguf", 65536, 2),
        },
        "quants": {
            "Q4_K_M": "Qwen3.5-27B-Q4_K_M.gguf",
            "Q5_K_M": "Qwen3.5-27B-Q5_K_M.gguf",
            "Q6_K": "Qwen3.5-27B-Q6_K.gguf",
            "Q8_0": "Qwen3.5-27B-Q8_0.gguf",
        },
    },
    "qwen3_thinking_30b": {
        "title": "Qwen3-30B-A3B-Thinking 深度推理 MoE",
        "repo": "unsloth/Qwen3-30B-A3B-Thinking-2507-GGUF",
        "alias": "Qwen3-30B-A3B-Thinking",
        "mmproj": "",
        "has_vision": False,
        "sampling_profile": "thinking",
        "tiers": {
            "80g": ("Q8_0 (80G/96G 满血)", "Qwen3-30B-A3B-Thinking-2507-Q8_0.gguf", 262144, 4),
            "40g": ("Q6_K (40G 高精度)", "Qwen3-30B-A3B-Thinking-2507-Q6_K.gguf", 131072, 2),
            "24g": ("Q4_K_M (L4 24G 纯显存)", "Qwen3-30B-A3B-Thinking-2507-Q4_K_M.gguf", 131072, 2),
        },
        "quants": {
            "Q4_K_M": "Qwen3-30B-A3B-Thinking-2507-Q4_K_M.gguf",
            "Q5_K_M": "Qwen3-30B-A3B-Thinking-2507-Q5_K_M.gguf",
            "Q6_K": "Qwen3-30B-A3B-Thinking-2507-Q6_K.gguf",
            "Q8_0": "Qwen3-30B-A3B-Thinking-2507-Q8_0.gguf",
        },
    },
    "qwen3_14b_fast": {
        "title": "Qwen3-14B 无损 Q8_0 高并发版",
        "repo": "unsloth/Qwen3-14B-GGUF",
        "alias": "Qwen3-14B-Q8",
        "mmproj": "",
        "has_vision": False,
        "sampling_profile": "thinking",
        "tiers": {
            "80g": ("Q8_0 (80G/96G 8路并发)", "Qwen3-14B-Q8_0.gguf", 262144, 8),
            "40g": ("Q8_0 (40G 6路并发)", "Qwen3-14B-Q8_0.gguf", 196608, 6),
            "24g": ("Q8_0 (L4 24G 无损 4路高并发)", "Qwen3-14B-Q8_0.gguf", 131072, 4),
        },
        "quants": {
            "Q4_K_M": "Qwen3-14B-Q4_K_M.gguf",
            "Q6_K": "Qwen3-14B-Q6_K.gguf",
            "Q8_0": "Qwen3-14B-Q8_0.gguf",
        },
    },
    "qwen3_coder_next": {
        "title": "Qwen3-Coder-Next (80B-A3B) 超大代码模型",
        "repo": "unsloth/Qwen3-Coder-Next-GGUF",
        "alias": "Qwen3-Coder-Next-80B",
        "mmproj": "",
        "has_vision": False,
        "sampling_profile": "coder",
        "tiers": {
            "80g": ("Q4_K_M (80G/96G 黄金配置)", "Qwen3-Coder-Next-Q4_K_M.gguf", 262144, 2),
            "40g": ("UD-IQ3_S (40G 紧凑配置)", "Qwen3-Coder-Next-UD-IQ3_S.gguf", 131072, 2),
            "24g": ("UD-IQ1_M (L4 24G 极简尝鲜)", "Qwen3-Coder-Next-UD-IQ1_M.gguf", 65536, 1),
        },
        "quants": {
            "UD-IQ1_M": "Qwen3-Coder-Next-UD-IQ1_M.gguf",
            "UD-IQ3_S": "Qwen3-Coder-Next-UD-IQ3_S.gguf",
            "MXFP4_MOE": "Qwen3-Coder-Next-MXFP4_MOE.gguf",
            "Q4_K_M": "Qwen3-Coder-Next-Q4_K_M.gguf",
        },
    },
}


def _render_template(tpl: str, subs: Dict[str, Any]) -> str:
    out = tpl
    for k, v in subs.items():
        out = out.replace(f"__{k}__", str(v))
    return out


def build_qwen4_pro_bash(params: Dict[str, Any]) -> str:
    mode = params.get("mode", "balanced_antiloop")
    if mode not in ("balanced_antiloop", "max_speed"):
        raise ValueError("未知的采样模式")
    variant = params.get("variant", "sc117_abliterated")
    if variant not in ("uncensored", "sc117_abliterated", "official"):
        raise ValueError("未知的 Qwen4 权重来源")
    l4_quant = (params.get("l4_quant") or "auto").strip()
    api_key = (params.get("api_key") or "").strip() or f"sk-qwen4-{secrets.token_hex(16)}"
    ctx_80g = int(params.get("ctx_80g", 524288))
    ctx_96g = int(params.get("ctx_96g", 524288))
    slots_80g = int(params.get("slots_80g", 2))
    slots_96g = int(params.get("slots_96g", 4))
    ctx_24g = int(params.get("ctx_24g", 65536))
    enable_mtp = "1" if params.get("enable_mtp", True) else "0"
    enable_vision = "1" if params.get("enable_vision", True) else "0"

    if variant == "sc117_abliterated":
        hf_repo = "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF"
        mmproj_file = "mmproj-BF16.gguf"
        model_alias = "Qwen4-35B-A3B-Uncensored"
        shards_80 = '"UD-Q8_K_XL/Qwen4-35B-A3B-abliterated-UD-Q8_K_XL-00001-of-00002.gguf" "UD-Q8_K_XL/Qwen4-35B-A3B-abliterated-UD-Q8_K_XL-00002-of-00002.gguf"'
        shards_40 = '"UD-Q6_K_XL/Qwen4-35B-A3B-abliterated-UD-Q6_K_XL-00001-of-00002.gguf" "UD-Q6_K_XL/Qwen4-35B-A3B-abliterated-UD-Q6_K_XL-00002-of-00002.gguf"'
        label_40 = "UD-Q6_K_XL Abliterated (40GB GPU + CPU PLE)"
        if l4_quant == "UD-Q3_K_XL":
            shards_24 = '"UD-Q3_K_XL/Qwen4-35B-A3B-abliterated-UD-Q3_K_XL-00001-of-00002.gguf" "UD-Q3_K_XL/Qwen4-35B-A3B-abliterated-UD-Q3_K_XL-00002-of-00002.gguf"'
            label_24 = "UD-Q3_K_XL 无审查 (24GB L4 · 18.0G GPU + 10.7G PLE)"
        else:
            shards_24 = '"UD-IQ4_XS/Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00001-of-00002.gguf" "UD-IQ4_XS/Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00002-of-00002.gguf"'
            label_24 = "UD-IQ4_XS 4-bit 无审查 (24GB L4 · 19.1G GPU + 10.7G PLE)"
    elif variant == "official":
        hf_repo = "unsloth/Qwen4-35B-A3B-GGUF"
        mmproj_file = "mmproj-BF16.gguf"
        model_alias = "Qwen4-35B-A3B"
        shards_80 = '"Q8_0/Qwen4-35B-A3B-Q8_0-00001-of-00002.gguf" "Q8_0/Qwen4-35B-A3B-Q8_0-00002-of-00002.gguf"'
        shards_40 = '"UD-Q6_K/Qwen4-35B-A3B-UD-Q6_K-00001-of-00002.gguf" "UD-Q6_K/Qwen4-35B-A3B-UD-Q6_K-00002-of-00002.gguf"'
        label_40 = "UD-Q6_K (40GB GPU + CPU PLE)"
        if l4_quant == "UD-IQ3_S":
            shards_24 = '"UD-IQ3_S/Qwen4-35B-A3B-UD-IQ3_S-00001-of-00002.gguf" "UD-IQ3_S/Qwen4-35B-A3B-UD-IQ3_S-00002-of-00002.gguf"'
            label_24 = "UD-IQ3_S (24GB L4 · 17.0G GPU + 10.7G PLE)"
        else:
            shards_24 = '"UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf" "UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf"'
            label_24 = "UD-IQ4_XS 4-bit (24GB L4 · 19.1G GPU + 10.7G PLE)"
    else:
        hf_repo = "AtomicChat/Qwen4-35B-A3B-Uncensored-GGUF"
        mmproj_file = "mmproj-Qwen4-35B-A3B-BF16.gguf"
        model_alias = "Qwen4-35B-A3B-Uncensored"
        shards_80 = '"Qwen4-35B-A3B-Uncensored-Q8_0-00001-of-00002.gguf" "Qwen4-35B-A3B-Uncensored-Q8_0-00002-of-00002.gguf"'
        shards_40 = '"Qwen4-35B-A3B-Uncensored-AD-Q6_K-00001-of-00002.gguf" "Qwen4-35B-A3B-Uncensored-AD-Q6_K-00002-of-00002.gguf"'
        label_40 = "AD-Q6_K 无审查 (40GB GPU + CPU PLE)"
        if l4_quant == "AD-IQ4_XS":
            shards_24 = '"Qwen4-35B-A3B-Uncensored-AD-IQ4_XS-00001-of-00002.gguf" "Qwen4-35B-A3B-Uncensored-AD-IQ4_XS-00002-of-00002.gguf"'
            label_24 = "AD-IQ4_XS 4-bit 无审查 (24GB L4 · 21.1G GPU + 11.9G PLE)"
        elif l4_quant == "AD-IQ2_XS":
            shards_24 = '"Qwen4-35B-A3B-Uncensored-AD-IQ2_XS-00001-of-00002.gguf" "Qwen4-35B-A3B-Uncensored-AD-IQ2_XS-00002-of-00002.gguf"'
            label_24 = "AD-IQ2_XS 长文极速无审查 (24GB L4 · 11.8G GPU + 10.7G PLE)"
        else:
            shards_24 = '"Qwen4-35B-A3B-Uncensored-AD-IQ3_S-00001-of-00002.gguf" "Qwen4-35B-A3B-Uncensored-AD-IQ3_S-00002-of-00002.gguf"'
            label_24 = "AD-IQ3_S 无审查 (24GB L4 · 18.2G GPU + 10.7G PLE)"

    if mode == "max_speed":
        sampler_flags = "--samplers 'top_k;top_p;temperature' -bs --spec-draft-backend-sampling --reasoning-budget 16384 --no-reasoning-preserve"
    else:
        # Verified reordered near-zero-overhead anti-loop chain (~122 tok/s)
        sampler_flags = "--samplers 'top_k;top_p;penalties;dry;temperature' --presence-penalty 0.5 --dry-multiplier 0.8 --dry-base 1.75 --dry-allowed-length 2 --dry-penalty-last-n 512 --reasoning-budget 8192 --no-reasoning-preserve"

    tpl = r"""#!/usr/bin/env bash
set -euo pipefail

WORK_DIR="/content/qwen4_studio"
MODEL_DIR="$WORK_DIR/models/__VARIANT__"
BIN_DIR="$WORK_DIR/llama_bin"
LOG_DIR="$WORK_DIR/logs"
mkdir -p "$MODEL_DIR" "$BIN_DIR" "$LOG_DIR"

umask 077
export API_KEY=__API_KEY__
printf -v KEY_ESC '%q' "$API_KEY"
PORT="8000"
HF_REPO="__HF_REPO__"
HF_BASE="https://huggingface.co/${HF_REPO}/resolve/main"
MTP_URL="https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/MTP/mtp-Qwen4-35B-A3B-Q8_0.gguf"
MTP_FILE="mtp-Qwen4-35B-A3B-Q8_0.gguf"
MMPROJ_FILE="__MMPROJ_FILE__"
MODEL_ALIAS="__MODEL_ALIAS__"
ENABLE_MTP="__ENABLE_MTP__"
ENABLE_VISION="__ENABLE_VISION__"

echo "============================================================"
echo "  Colab GPU Studio · __MODEL_ALIAS__ 自动部署 (__MODE__)"
echo "============================================================"

GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1 | xargs)
VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n1 | xargs)
CUDA_VER=$(nvidia-smi | grep -oP 'CUDA Version:\s*\K[0-9]+\.[0-9]+' | head -n1 || echo "12.8")
RAM_GB=$(free -g | awk '/^Mem:/{print $2}')
DISK_FREE=$(df -BG /content | awk 'NR==2{print $4}')
echo "[INFO] GPU=$GPU_NAME | VRAM=${VRAM_MB} MiB | CUDA=$CUDA_VER | RAM=${RAM_GB} GB | DiskFree=$DISK_FREE"

CACHE_RAM_MB=0
if [ "$RAM_GB" -ge 120 ]; then
    CACHE_RAM_MB=65536
elif [ "$RAM_GB" -ge 70 ]; then
    CACHE_RAM_MB=32768
elif [ "$RAM_GB" -ge 40 ]; then
    CACHE_RAM_MB=12288
fi

if [ "$VRAM_MB" -ge 85000 ]; then
    QUANT_LABEL="__BIG_QUANT__"
    SHARDS=(__SHARDS_80__)
    CTX_SIZE=__CTX_96G__
    SLOTS=__SLOTS_96G__
    BATCH_B=2048
    BATCH_UB=2048
    USE_CPU_PLE=0
    USE_MTP=$ENABLE_MTP
elif [ "$VRAM_MB" -ge 70000 ]; then
    QUANT_LABEL="__BIG_QUANT__"
    SHARDS=(__SHARDS_80__)
    CTX_SIZE=__CTX_80G__
    SLOTS=__SLOTS_80G__
    BATCH_B=2048
    BATCH_UB=2048
    USE_CPU_PLE=0
    USE_MTP=$ENABLE_MTP
elif [ "$VRAM_MB" -ge 38000 ]; then
    QUANT_LABEL="__LABEL_40__"
    SHARDS=(__SHARDS_40__)
    CTX_SIZE=131072
    SLOTS=2
    BATCH_B=2048
    BATCH_UB=2048
    USE_CPU_PLE=1
    USE_MTP=0
else
    QUANT_LABEL="__LABEL_24__"
    SHARDS=(__SHARDS_24__)
    CTX_SIZE=__CTX_24G__
    SLOTS=1
    BATCH_B=1024
    BATCH_UB=512
    USE_CPU_PLE=1
    USE_MTP=0
fi
FIRST_SHARD="$MODEL_DIR/$(basename "${SHARDS[0]}")"
PLAN_CTX=$CTX_SIZE
PLAN_SLOTS=$SLOTS
PLAN_MTP=$USE_MTP
PLAN_VISION=$ENABLE_VISION
echo "[INFO] Profile: $QUANT_LABEL | CTX=$CTX_SIZE | SLOTS=$SLOTS | Vision=$ENABLE_VISION | RAM_L2=${CACHE_RAM_MB}MiB | MTP=$USE_MTP"

if ! command -v aria2c >/dev/null 2>&1; then
    echo "[STEP 1/5] 安装 aria2c / curl / jq..."
    apt-get update -qq && apt-get install -y -qq aria2 curl jq >/dev/null
fi

echo "[STEP 2/5] 获取最新 llama.cpp Ubuntu CUDA 预编译包..."
if [ ! -x "$BIN_DIR/llama-server" ]; then
python3 - "$CUDA_VER" "$BIN_DIR" <<'PYEOF'
import json, os, shutil, subprocess, sys, urllib.request
cuda_ver = float(sys.argv[1]) if sys.argv[1] else 12.8
bin_dir = sys.argv[2]
req = urllib.request.Request("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10", headers={"User-Agent": "colab-gpu-studio"})
rels = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
prefer = "cuda-13.5-x64" if cuda_ver >= 13.5 else "cuda-12.8-x64"
fallback = "cuda-12.8-x64"
llama_url = cudart_url = chosen_tag = None
for r in rels:
    assets = r.get("assets", [])
    lm = [a for a in assets if a["name"].startswith("llama-") and f"ubuntu-{prefer}.tar.gz" in a["name"]]
    cm = [a for a in assets if a["name"].startswith("cudart-llama-") and f"ubuntu-{prefer}.tar.gz" in a["name"]]
    if not lm:
        lm = [a for a in assets if a["name"].startswith("llama-") and f"ubuntu-{fallback}.tar.gz" in a["name"]]
        cm = [a for a in assets if a["name"].startswith("cudart-llama-") and f"ubuntu-{fallback}.tar.gz" in a["name"]]
    if lm:
        chosen_tag = r["tag_name"]
        llama_url = lm[0]["browser_download_url"]
        cudart_url = cm[0]["browser_download_url"] if cm else None
        break
if not llama_url:
    raise RuntimeError("No llama.cpp Ubuntu CUDA binary found")
print(f"[INFO] Downloading llama.cpp {chosen_tag}...")
for label, url in [("llama", llama_url), ("cudart", cudart_url)]:
    if not url:
        continue
    dst = os.path.join(bin_dir, f"{label}.tar.gz")
    urllib.request.urlretrieve(url, dst)
    tmp_ex = os.path.join(bin_dir, f"_tmp_{label}")
    os.makedirs(tmp_ex, exist_ok=True)
    subprocess.check_call(["tar", "-xzf", dst, "-C", tmp_ex])
    for root, _, files in os.walk(tmp_ex):
        for fn in files:
            src = os.path.join(root, fn)
            target = os.path.join(bin_dir, fn)
            if os.path.lexists(target):
                os.remove(target)
            if os.path.islink(src):
                os.symlink(os.path.basename(os.readlink(src)), target)
            else:
                shutil.move(src, target)
    shutil.rmtree(tmp_ex, ignore_errors=True)
    os.remove(dst)
print("[INFO] llama.cpp extracted & flattened to", bin_dir)
PYEOF
fi

export LD_LIBRARY_PATH="$BIN_DIR:${LD_LIBRARY_PATH:-}"
"$BIN_DIR/llama-server" --version | head -n 4

__QWEN_DOWNLOAD__
echo "[STEP 3/5] 下载并核对 Qwen4 文件..."
for f in "${SHARDS[@]}"; do
    out_name="$(basename "$f")"
    echo "  -> $out_name"
    dl_file "$HF_BASE/$f" "$MODEL_DIR" "$out_name"
done
if [ "$ENABLE_VISION" -eq 1 ] && [ -n "$MMPROJ_FILE" ]; then
    mm_out="$(basename "$MMPROJ_FILE")"
    echo "  -> $mm_out (视觉读图 mmproj)"
    dl_file "$HF_BASE/$MMPROJ_FILE" "$MODEL_DIR" "$mm_out"
fi
if [ "$USE_MTP" -eq 1 ]; then
    echo "  -> $MTP_FILE (Unsloth MTP Draft Head)"
    dl_file "$MTP_URL" "$MODEL_DIR" "$MTP_FILE"
fi

echo "[STEP 4/5] 准备 cloudflared..."
if [ ! -x "$WORK_DIR/cloudflared" ]; then
    curl -sL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64" -o "$WORK_DIR/cloudflared"
    chmod +x "$WORK_DIR/cloudflared"
fi

rm -f "$WORK_DIR/endpoint_info.json" /content/colab_studio/endpoint_info.json
pkill -f '[q]wen4_studio/basalt-0.7.3/server.key' || true
USE_VISION=$ENABLE_VISION
MMPROJ_LOCAL="$MODEL_DIR/$(basename "$MMPROJ_FILE")"

build_cmd_file() {
    local use_cpu_ple="$1"
    local use_mtp="$2"
    local ctx="$3"
    local slots="$4"
    local use_vis="$5"
    local cmd="$BIN_DIR/llama-server --model $FIRST_SHARD --alias $MODEL_ALIAS --host 127.0.0.1 --port $PORT --api-key $KEY_ESC -ngl 99 --ctx-size $ctx -np $slots -kvu -b $BATCH_B -ub $BATCH_UB -fa on --cache-type-k q8_0 --cache-type-v q8_0 --jinja --temp 0.6 --top-p 0.95 --top-k 20 --min-p 0.00 __SAMPLER_FLAGS__ --metrics"
    if [ "$use_vis" -eq 1 ] && [ -f "$MMPROJ_LOCAL" ]; then
        cmd="$cmd --mmproj $MMPROJ_LOCAL"
    fi
    if [ "$CACHE_RAM_MB" -gt 0 ]; then
        cmd="$cmd --cache-ram $CACHE_RAM_MB --ctx-checkpoints 16"
    fi
    if [ "$use_cpu_ple" -eq 1 ]; then
        cmd="$cmd --lazy-mode on -ot per_layer_token_embd=CPU"
    else
        cmd="$cmd --lazy-mode off -ot per_layer_token_embd=CUDA0"
    fi
    if [ "$use_mtp" -eq 1 ] && [ -f "$MODEL_DIR/$MTP_FILE" ]; then
        cmd="$cmd -md $MODEL_DIR/$MTP_FILE --spec-type draft-mtp --spec-draft-n-max 3 --spec-draft-n-min 1 -ngld 99 -ctkd q8_0 -ctvd q8_0"
    fi
    cat > "$WORK_DIR/start_llama.sh" <<SH
#!/usr/bin/env bash
pkill -x llama-server 2>/dev/null || true
[ -x /content/strata_studio/bin/strata ] && STRATA_DATA_DIR=/content/strata_studio/data /content/strata_studio/bin/strata launch --stop 2>/dev/null || true
pkill -f "serve/server.py" 2>/dev/null || true
sleep 1
export LD_LIBRARY_PATH="$BIN_DIR:\${LD_LIBRARY_PATH:-}"
nohup $cmd > "$LOG_DIR/llama_server.log" 2>&1 &
echo \$! > "$WORK_DIR/llama_server.pid"
SH
    chmod +x "$WORK_DIR/start_llama.sh"
}

try_launch() {
    build_cmd_file "$1" "$2" "$3" "$4" "$5"
    echo "[STEP 5/5] 启动 llama-server (CPU_PLE=$1, MTP=$2, CTX=$3, SLOTS=$4, VISION=$5)..."
    bash "$WORK_DIR/start_llama.sh"
    local pid=$(cat "$WORK_DIR/llama_server.pid")
    for i in $(seq 1 120); do
        if ! kill -0 "$pid" 2>/dev/null; then
            echo "[WARN] llama-server 提前退出，最后 25 行日志:"
            tail -n 25 "$LOG_DIR/llama_server.log"
            return 1
        fi
        code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${PORT}/health" || true)
        if [ "$code" = "200" ]; then
            echo "[OK] llama-server 已就绪！(耗时 ~$((i*2))s)"
            CTX_SIZE="$3"; SLOTS="$4"; USE_MTP="$2"; USE_CPU_PLE="$1"; USE_VISION="$5"
            return 0
        fi
        sleep 2
    done
    return 1
}

if ! try_launch "$USE_CPU_PLE" "$USE_MTP" "$CTX_SIZE" "$SLOTS" "$USE_VISION"; then
    echo "[INFO] 显存自适应回退: 尝试关闭 MTP / 降并发或关闭视觉..."
    try_launch "$USE_CPU_PLE" 0 "$CTX_SIZE" 1 "$USE_VISION" \
        || try_launch 1 0 65536 1 0 \
        || try_launch 1 0 32768 1 0 \
        || try_launch 1 0 16384 1 0 \
        || exit 1
fi

__QWEN_TUNNEL__

python3 - <<PYEOF
import json, os
def settings(ctx, slots, vision, mtp):
    return dict(context=str(int(ctx)//1024)+"k", slots=int(slots), vision="on" if int(vision) else "off",
                drafting="mtp" if int(mtp) else "off", kv="q8_0")
planned = settings("$PLAN_CTX", "$PLAN_SLOTS", "$PLAN_VISION", "$PLAN_MTP")
launched = settings("$CTX_SIZE", "$SLOTS", "$USE_VISION", "$USE_MTP")
info = {
    "service_type": "llama_server",
    "engine": "llama.cpp",
    "drafting": launched["drafting"],
    "deployment": {"source": "__VARIANT__", "pack": "$QUANT_LABEL", "planned": planned, "launched": launched},
    "port": 8000,
    "gpu": "${GPU_NAME}",
    "vram_mb": int("${VRAM_MB}"),
    "quant": "llama.cpp · __SOURCE__ · $QUANT_LABEL · " + launched["drafting"].upper(),
    "ctx_size": int("${CTX_SIZE}"),
    "slots": int("${SLOTS}"),
    "mtp": bool(int("${USE_MTP}")),
    "vision": bool(int("${USE_VISION}")),
    "model_alias": "${MODEL_ALIAS}",
    "tunnel_url": "${TUNNEL_URL}",
    "openai_base_url": "${TUNNEL_URL}/v1",
    "api_key": os.environ["API_KEY"],
    "restart_cmd": "bash /content/qwen4_studio/start_llama.sh",
    "cloudflared_bin": "/content/qwen4_studio/cloudflared",
    "cloudflared_log": "/content/qwen4_studio/logs/cloudflared.log",
}
with open("${WORK_DIR}/endpoint_info.json", "w") as f:
    json.dump(info, f, indent=2)
print("[OK] llama.cpp", info["quant"], launched)
PYEOF
"""
    return _render_template(
        tpl,
        {
            "QWEN_DOWNLOAD": QWEN_DOWNLOAD,
            "QWEN_TUNNEL": QWEN_TUNNEL,
            "VARIANT": variant,
            "SOURCE": hf_repo.split("/")[0],
            "BIG_QUANT": "UD-Q8_K_XL" if variant == "sc117_abliterated" else "Q8_0",
            "API_KEY": shlex.quote(api_key),
            "HF_REPO": hf_repo,
            "MMPROJ_FILE": mmproj_file,
            "MODEL_ALIAS": model_alias,
            "ENABLE_MTP": enable_mtp,
            "ENABLE_VISION": enable_vision,
            "MODE": mode,
            "CTX_96G": ctx_96g,
            "SLOTS_96G": slots_96g,
            "CTX_80G": ctx_80g,
            "SLOTS_80G": slots_80g,
            "CTX_24G": ctx_24g,
            "SHARDS_80": shards_80,
            "SHARDS_40": shards_40,
            "SHARDS_24": shards_24,
            "LABEL_40": label_40,
            "LABEL_24": label_24,
            "SAMPLER_FLAGS": sampler_flags,
        },
    )


# Verified HuggingFace specs for Strata + DFlash2 Qwen4-35B-A3B (NVIDIA CUDA builds)
STRATA_QWEN4_PACKS: Dict[str, Dict[str, Any]] = {
    "GSQ-RCO-IQ3_XXS": {
        "label": "SC117 GSQ-RCO IQ3_XXS (15.5G GPU · L4 24G 极速首选)",
        "abliterated_repo": "SC117/Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF",
        "abliterated_shard1": "Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-abliterated-00001-of-00002.gguf",
        "official_repo": "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF",
        "official_shard1": "Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf",
        "strata_shard1": "Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf",
        "strata_shard2": "Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00002-of-00002.gguf",
        "ple_repo": "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF",
        "ple_remote": "ngram/Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "ple_shared": "Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "l4_default_ctx": "128k",
        "l4_default_kv": "int8",
    },
    "GSQ-RCO-IQ2_S": {
        "label": "SC117 GSQ-RCO IQ2_S (13.4G GPU · 极限速度/超长上下文)",
        "abliterated_repo": "SC117/Qwen4-35B-A3B-abliterated-GSQ-RCO-GGUF",
        "abliterated_shard1": "Qwen4-35B-A3B-GSQ-RCO-IQ2_S-abliterated-00001-of-00002.gguf",
        "official_repo": "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF",
        "official_shard1": "Qwen4-35B-A3B-GSQ-RCO-IQ2_S-00001-of-00002.gguf",
        "strata_shard1": "Qwen4-35B-A3B-GSQ-RCO-IQ2_S-00001-of-00002.gguf",
        "strata_shard2": "Qwen4-35B-A3B-GSQ-RCO-IQ2_S-00002-of-00002.gguf",
        "ple_repo": "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF",
        "ple_remote": "ngram/Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "ple_shared": "Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "l4_default_ctx": "128k",
        "l4_default_kv": "int8",
    },
    "UD-IQ4_XS": {
        "label": "SC117 Unsloth UD-IQ4_XS (20.5G GPU · L4 4-bit 高智商全能)",
        "abliterated_repo": "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF",
        "abliterated_shard1": "UD-IQ4_XS/Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00001-of-00002.gguf",
        "official_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "official_shard1": "UD-IQ4_XS/Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf",
        "strata_shard1": "Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf",
        "strata_shard2": "Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf",
        "ple_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "ple_remote": "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf",
        "ple_shared": "Qwen4-35B-A3B-PLE-IQ4_NL.gguf",
        "l4_default_ctx": "64k",
        "l4_default_kv": "q4_0",
    },
    "UD-Q4_K_XL": {
        "label": "SC117 Unsloth UD-Q4_K_XL (24.7 GB 主分片)",
        "abliterated_repo": "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF",
        "abliterated_shard1": "UD-Q4_K_XL/Qwen4-35B-A3B-abliterated-UD-Q4_K_XL-00001-of-00002.gguf",
        "official_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "official_shard1": "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf",
        "strata_shard1": "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf",
        "strata_shard2": "Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf",
        "ple_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "ple_remote": "UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf",
        "ple_shared": "Qwen4-35B-A3B-PLE-IQ4_NL.gguf",
        "l4_default_ctx": "64k",
        "l4_default_kv": "q4_0",
    },
    "UD-Q5_K_XL": {
        "label": "SC117 Unsloth UD-Q5_K_XL (27.8G GPU · 40G/80G/96G 高精度)",
        "abliterated_repo": "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF",
        "abliterated_shard1": "UD-Q5_K_XL/Qwen4-35B-A3B-abliterated-UD-Q5_K_XL-00001-of-00002.gguf",
        "official_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "official_shard1": "UD-Q5_K_XL/Qwen4-35B-A3B-UD-Q5_K_XL-00001-of-00002.gguf",
        "strata_shard1": "Qwen4-35B-A3B-UD-Q5_K_XL-00001-of-00002.gguf",
        "strata_shard2": "Qwen4-35B-A3B-UD-Q5_K_XL-00002-of-00002.gguf",
        "ple_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "ple_remote": "UD-Q5_K_XL/Qwen4-35B-A3B-UD-Q5_K_XL-00002-of-00002.gguf",
        "ple_shared": "Qwen4-35B-A3B-PLE-Q5_1.gguf",
        "l4_default_ctx": "32k",
        "l4_default_kv": "q4_0",
    },
    "UD-Q6_K_XL": {
        "label": "SC117 Unsloth UD-Q6_K_XL (30.5G GPU · 40G/80G/96G 近无损)",
        "abliterated_repo": "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF",
        "abliterated_shard1": "UD-Q6_K_XL/Qwen4-35B-A3B-abliterated-UD-Q6_K_XL-00001-of-00002.gguf",
        "official_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "official_shard1": "UD-Q6_K_XL/Qwen4-35B-A3B-UD-Q6_K_XL-00001-of-00002.gguf",
        "strata_shard1": "Qwen4-35B-A3B-UD-Q6_K_XL-00001-of-00002.gguf",
        "strata_shard2": "Qwen4-35B-A3B-UD-Q6_K_XL-00002-of-00002.gguf",
        "ple_repo": "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF",
        "ple_remote": "ngram/Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "ple_shared": "Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "l4_default_ctx": "32k",
        "l4_default_kv": "q4_0",
    },
    "UD-Q8_K_XL": {
        "label": "SC117 Unsloth UD-Q8_K_XL (40.5 GB 主分片)",
        "abliterated_repo": "SC117/Qwen4-35B-A3B-abliterated-UD-GGUF",
        "abliterated_shard1": "UD-Q8_K_XL/Qwen4-35B-A3B-abliterated-UD-Q8_K_XL-00001-of-00002.gguf",
        "official_repo": "unsloth/Qwen4-35B-A3B-GGUF",
        "official_shard1": "UD-Q8_K_XL/Qwen4-35B-A3B-UD-Q8_K_XL-00001-of-00002.gguf",
        "strata_shard1": "Qwen4-35B-A3B-UD-Q8_K_XL-00001-of-00002.gguf",
        "strata_shard2": "Qwen4-35B-A3B-UD-Q8_K_XL-00002-of-00002.gguf",
        "ple_repo": "ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF",
        "ple_remote": "ngram/Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "ple_shared": "Qwen4-35B-A3B-ngram-Q8_0.gguf",
        "l4_default_ctx": "32k",
        "l4_default_kv": "q4_0",
    },
}


def build_qwen4_strata_dflash2_bash(params: Dict[str, Any]) -> str:
    """One-click Strata Engine + RadixArk DFlash2 + SC117 Abliterated Qwen4-35B-A3B deployment."""
    weight_source = (params.get("weight_source") or "sc117_abliterated").strip().lower()
    if weight_source not in ("sc117_abliterated", "official"):
        raise ValueError("未知的 Strata 权重来源")

    pack_choice = (params.get("pack") or "auto").strip()
    if pack_choice != "auto" and pack_choice not in STRATA_QWEN4_PACKS:
        raise ValueError("未知的 Strata 量化档位")

    drafting = (params.get("drafting") or "dflash2").strip().lower()
    if drafting not in ("dflash2", "mtp", "auto", "off"):
        drafting = "dflash2"

    context_choice = (params.get("context") or "auto").strip().lower()
    if context_choice not in ("auto", "32k", "64k", "128k", "256k", "512k", "1m"):
        context_choice = "auto"

    kv_choice = (params.get("kv") or "auto").strip().lower()
    if kv_choice not in ("auto", "int8", "q4_0", "k8v4", "fp8", "fp16"):
        kv_choice = "auto"

    vision_choice = (params.get("vision") or "auto").strip().lower()
    if vision_choice not in ("auto", "off", "on", "gpu", "cpu"):
        vision_choice = "auto"

    effort_choice = (params.get("effort") or "high").strip().lower()
    if effort_choice not in ("off", "low", "high", "xhigh"):
        effort_choice = "high"

    api_key = (params.get("api_key") or "").strip() or f"sk-strata-q4-{secrets.token_hex(16)}"

    # Build shell lookup table from STRATA_QWEN4_PACKS so Python is single source of truth
    pack_cases_lines: List[str] = []
    for key, spec in STRATA_QWEN4_PACKS.items():
        if weight_source == "official":
            s1_url = f"https://huggingface.co/{spec['official_repo']}/resolve/main/{spec['official_shard1']}"
            src_tag = "Official"
        else:
            s1_url = f"https://huggingface.co/{spec['abliterated_repo']}/resolve/main/{spec['abliterated_shard1']}"
            src_tag = "SC117-Uncensored"
        s2_url = f"https://huggingface.co/{spec['ple_repo']}/resolve/main/{spec['ple_remote']}"
        pack_cases_lines.append(
            f'    "{key}")\n'
            f'        SHARD1_URL="{s1_url}"\n'
            f'        SHARD1_NAME="{spec["strata_shard1"]}"\n'
            f'        SHARD2_URL="{s2_url}"\n'
            f'        SHARD2_NAME="{spec["strata_shard2"]}"\n'
            f'        PLE_SHARED="{spec["ple_shared"]}"\n'
            f'        QUANT_LABEL="Strata·{src_tag}·{key}"\n'
            f'        ;;'
        )
    pack_cases_sh = "\n".join(pack_cases_lines)
    mmproj_url = (
        "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/main/mmproj-BF16.gguf"
        if weight_source == "official"
        else "https://huggingface.co/SC117/Qwen4-35B-A3B-abliterated-UD-GGUF/resolve/main/mmproj-BF16.gguf"
    )

    tpl = r"""#!/usr/bin/env bash
set -euo pipefail

WORK_DIR="/content/qwen4_studio"
LOG_DIR="$WORK_DIR/logs"
STRATA_ROOT="/content/strata_studio"
STRATA_DATA_DIR="$STRATA_ROOT/data"
STRATA_BIN_DIR="$STRATA_ROOT/bin"
SHARED_DIR="$STRATA_ROOT/shared"
PORT=8000
umask 077
export API_KEY=__API_KEY__
printf -v KEY_ESC '%q' "$API_KEY"
WEIGHT_SOURCE="__WEIGHT_SOURCE__"
PACK_CHOICE="__PACK_CHOICE__"
DRAFTING_CHOICE="__DRAFTING__"
CTX_CHOICE="__CONTEXT__"
KV_CHOICE="__KV__"
VISION_CHOICE="__VISION__"
EFFORT_CHOICE="__EFFORT__"
MMPROJ_URL="__MMPROJ_URL__"

mkdir -p "$WORK_DIR" "$LOG_DIR" "$STRATA_DATA_DIR" "$STRATA_BIN_DIR" "$SHARED_DIR"
export STRATA_DATA_DIR="$STRATA_DATA_DIR"
export STRATA_BIN_DIR="$STRATA_BIN_DIR"
export PATH="$STRATA_BIN_DIR:$HOME/.local/bin:$PATH"

echo "================================================================"
echo "⚡ Colab GPU Studio — Qwen4-35B-A3B Strata + DFlash2 无审查极速部署"
echo "================================================================"

# Keep the existing service online until all model files are ready.

GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1 | xargs)
VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n1 | tr -dc '0-9')
RAM_GB=$(free -g | awk '/^Mem:/ {print $2}')
DISK_FREE=$(df -h /content | awk 'NR==2 {print $4}')
echo "[INFO] GPU: $GPU_NAME | VRAM: ${VRAM_MB} MiB | RAM: ${RAM_GB} GB | /content 可用磁盘: ${DISK_FREE}"

# Resolve the selected build using the same tier table as the UI.
read -r STRATA_BUILD CTX_ARG KV_MODE VISION_MODE KV_LOCATION < <(
python3 - "$VRAM_MB" "$PACK_CHOICE" "$CTX_CHOICE" "$KV_CHOICE" "$VISION_CHOICE" <<'PLAN'
import sys
mb, pack, ctx, kv, vision = sys.argv[1:]
tier = next(t for t in __TIERS__ if int(mb) >= t["min_mb"])
if pack == "auto":
    pack = tier["pack"]
config = tier["configs"][pack]
if ctx == "auto":
    ctx = config["context"]
if kv == "auto":
    kv = config["kv_1m" if ctx == "1m" else "kv"]
print(pack, ctx, kv, tier["vision"] if vision == "auto" else vision, tier["kv_location"])
PLAN
)
KV_ARGS=()
# Strata launch --set ...=off removes the generated --kv-resident RAM streaming limit.
if [[ "$KV_LOCATION" == gpu ]]; then
    KV_ARGS=(--set kv-resident=off)
    echo "[PLAN] KV 缓存常驻显存，关闭主机内存分层"
fi
case "$STRATA_BUILD" in
__PACK_CASES__
    *) echo "[ERROR] 未知 Strata 构建 $STRATA_BUILD"; exit 1 ;;
esac

echo "[PLAN] 权重源=$WEIGHT_SOURCE | 构建=$STRATA_BUILD ($QUANT_LABEL) | 投机=$DRAFTING_CHOICE | 上下文=$CTX_ARG | KV=$KV_MODE | 视觉=$VISION_MODE | 思考=$EFFORT_CHOICE"

# 3. Install fast download tools & cloudflared
echo "[STEP 1/5] 检查加速下载工具与 Cloudflare 隧道..."
if ! command -v aria2c >/dev/null 2>&1; then
    apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq aria2 >/dev/null 2>&1 || true
fi
if [ ! -x "$WORK_DIR/cloudflared" ]; then
    curl -fsSL -o "$WORK_DIR/cloudflared" "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
    chmod +x "$WORK_DIR/cloudflared"
fi

# 4. Install Strata Terminal CLI into /content/strata_studio
echo "[STEP 2/5] 安装 / 检查 Strata 引擎 CLI..."
if [ ! -x "$STRATA_BIN_DIR/strata" ]; then
    curl -fsSL --connect-timeout 15 --max-time 120 \
        https://github.com/Niko1221/Strata/releases/latest/download/install.sh \
        -o /tmp/strata_install.sh
    STRATA_DATA_DIR="$STRATA_DATA_DIR" STRATA_BIN_DIR="$STRATA_BIN_DIR" sh /tmp/strata_install.sh
fi
STRATA_BIN="$STRATA_BIN_DIR/strata"
[ -x "$STRATA_BIN" ] || STRATA_BIN=$(command -v strata)
echo "[OK] Strata CLI 就绪: $STRATA_BIN ($("$STRATA_BIN" --version 2>/dev/null || echo 'latest'))"

# 5. Download verified Uncensored GGUF shards + shared PLE table + mmproj
MODEL_DIR="$STRATA_ROOT/models/${WEIGHT_SOURCE}/${STRATA_BUILD}"
mkdir -p "$MODEL_DIR"

__QWEN_DOWNLOAD__
echo "[STEP 3/5] 下载 Qwen4-35B-A3B 权重与 PLE 表 ($QUANT_LABEL)..."
dl_file "$SHARD1_URL" "$MODEL_DIR" "$SHARD1_NAME"
dl_file "$SHARD2_URL" "$SHARED_DIR" "$PLE_SHARED"
ln -sf "$SHARED_DIR/$PLE_SHARED" "$MODEL_DIR/$SHARD2_NAME"
dl_file "$MMPROJ_URL" "$SHARED_DIR/$WEIGHT_SOURCE" "mmproj-BF16.gguf"
ln -sf "$SHARED_DIR/$WEIGHT_SOURCE/mmproj-BF16.gguf" "$MODEL_DIR/mmproj-BF16.gguf"

# Clean up any conflicting servers on port 8000 & remove old endpoint_info so Keepalive auto-heal never resurrects old llama-server mid-deploy
rm -f /content/qwen4_studio/endpoint_info.json /content/colab_studio/endpoint_info.json 2>/dev/null || true
pkill -f '[q]wen4_studio/basalt-0.7.3/server.key' || true
pkill -9 -x llama-server 2>/dev/null || true
if [ -x "$STRATA_BIN_DIR/strata" ]; then
    "$STRATA_BIN_DIR/strata" launch --stop 2>/dev/null || true
fi
pkill -f "serve/server.py" 2>/dev/null || true
sleep 1

# 6. Launch Strata with DFlash2 + graceful fallback ladder
write_start_script() {
    local d_mode="$1"
    local c_arg="$2"
    local k_mode="$3"
    local v_mode="$4"
    local extra_mtp=""
    if [ "$d_mode" = "dflash2" ]; then
        extra_mtp="--mtp off --parallel 1"
    elif [ "$d_mode" = "off" ]; then
        extra_mtp="--mtp off"
    elif [ "$d_mode" = "mtp" ]; then
        extra_mtp="--mtp on"
    fi
    cat > "$WORK_DIR/start_strata.sh" <<SH
#!/usr/bin/env bash
export STRATA_DATA_DIR="$STRATA_DATA_DIR"
export STRATA_BIN_DIR="$STRATA_BIN_DIR"
export PATH="$STRATA_BIN_DIR:\$HOME/.local/bin:\$PATH"
nohup "$STRATA_BIN" launch \\
    --family qwen4-35b-a3b \\
    --model "$STRATA_BUILD" \\
    --model-path "$MODEL_DIR" \\
    --data-dir "$STRATA_DATA_DIR" \\
    --drafting "$d_mode" $extra_mtp \\
    --context "$c_arg" \\
    --kv "$k_mode" ${KV_ARGS[*]} \\
    --vision "$v_mode" \\
    --effort "$EFFORT_CHOICE" \\
    --access local \\
    --port $PORT \\
    --api-key $KEY_ESC \\
    --yes --no-tui --restart > "$LOG_DIR/strata_launch.log" 2>&1 &
SH
    chmod +x "$WORK_DIR/start_strata.sh"
}

try_strata_launch() {
    local d_mode="$1"
    local c_arg="$2"
    local k_mode="$3"
    local v_mode="$4"
    local extra_mtp=""
    if [ "$d_mode" = "dflash2" ]; then
        extra_mtp="--mtp off --parallel 1"
    elif [ "$d_mode" = "off" ]; then
        extra_mtp="--mtp off"
    elif [ "$d_mode" = "mtp" ]; then
        extra_mtp="--mtp on"
    fi
    echo "[STEP 4/5] 启动 Strata 引擎 (BUILD=$STRATA_BUILD | DRAFTING=$d_mode | CTX=$c_arg | KV=$k_mode | VISION=$v_mode | EFFORT=$EFFORT_CHOICE)..."
    echo "[INFO] 首次运行将自动拉取 strata-q4-lite CUDA 引擎、切分 trunk40 并下载 RadixArk DFlash2 (0.79 GB)，请耐心等待 2~4 分钟..."
    rm -f "$WORK_DIR/endpoint_info.json" 2>/dev/null || true
    pkill -9 -x llama-server 2>/dev/null || true
    pkill -f "serve/server.py" 2>/dev/null || true
    sleep 1
    if "$STRATA_BIN" launch \
        --family qwen4-35b-a3b \
        --model "$STRATA_BUILD" \
        --model-path "$MODEL_DIR" \
        --data-dir "$STRATA_DATA_DIR" \
        --drafting "$d_mode" $extra_mtp \
        --context "$c_arg" \
        --kv "$k_mode" "${KV_ARGS[@]}" \
        --vision "$v_mode" \
        --effort "$EFFORT_CHOICE" \
        --access local \
        --port "$PORT" \
        --api-key "$API_KEY" \
        --yes --no-tui --restart; then
        for i in $(seq 1 45); do
            code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${PORT}/health" || true)
            if [ "$code" = "200" ]; then
                ACTIVE_DRAFTING="$d_mode"
                ACTIVE_CTX="$c_arg"
                ACTIVE_KV="$k_mode"
                ACTIVE_VISION="$v_mode"
                write_start_script "$d_mode" "$c_arg" "$k_mode" "$v_mode"
                echo "[OK] Strata 服务已通过 /health 检查！"
                return 0
            fi
            sleep 2
        done
    fi
    echo "[WARN] Strata 启动尝试失败 (DRAFTING=$d_mode, CTX=$c_arg, KV=$k_mode, VISION=$v_mode)，准备尝试下一级回退..."
    return 1
}

ACTIVE_DRAFTING="$DRAFTING_CHOICE"
ACTIVE_CTX="$CTX_ARG"
ACTIVE_KV="$KV_MODE"
ACTIVE_VISION="$VISION_MODE"

# Never increase context or turn on speculation after the user disabled it.
ctx_k() { if [[ "$1" == 1m ]]; then echo 1024; else echo "${1%k}"; fi; }
if ! try_strata_launch "$DRAFTING_CHOICE" "$CTX_ARG" "$KV_MODE" "$VISION_MODE"; then
    limit=$(ctx_k "$CTX_ARG")
    recovered=0
    for ctx in "$CTX_ARG" 512k 256k 128k 64k 32k; do
        (( $(ctx_k "$ctx") <= limit )) || continue
        [[ "$ctx" != "${last_ctx:-}" ]] || continue
        last_ctx="$ctx"
        if [[ "$ctx" == "$CTX_ARG" && "$KV_MODE" == q4_0 && "$VISION_MODE" == off ]]; then continue; fi
        if try_strata_launch "$DRAFTING_CHOICE" "$ctx" q4_0 off; then recovered=1; break; fi
    done
    if (( !recovered )) && [[ "$DRAFTING_CHOICE" == dflash2 || "$DRAFTING_CHOICE" == auto ]]; then
        if try_strata_launch mtp 32k q4_0 off; then recovered=1; fi
    fi
    if (( !recovered )) && [[ "$DRAFTING_CHOICE" != off ]]; then
        if try_strata_launch off 32k q4_0 off; then recovered=1; fi
    fi
    (( recovered )) || { echo "[ERROR] Strata 启动失败"; exit 1; }
fi

# Warm the host-side table after preparing the large shards. Keep at least
# another table's worth of memory available for the server and Colab.
PLE_FILE="$SHARED_DIR/$PLE_SHARED"
PLE_BYTES=$(stat -Lc %s "$PLE_FILE")
AVAILABLE_KB=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
if (( AVAILABLE_KB * 1024 >= 2 * PLE_BYTES )); then
    echo "[INFO] 后台预读共享 PLE 表，减少首次生成时的磁盘等待。"
    nohup cat "$PLE_FILE" </dev/null >/dev/null 2>>"$LOG_DIR/strata_launch.log" &
fi

echo "[STEP 5/5] 建立 Cloudflare 隧道，核对运行参数..."
__QWEN_TUNNEL__

# 8. Probe live /v1/models, /props, /v1/status and emit endpoint_info.json
python3 - <<PYEOF
import json, os, urllib.request

api_key = os.environ["API_KEY"]
headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

model_alias = "qwen4-35b-a3b-${STRATA_BUILD}".lower()
ctx_size = None
slots = None
vision = None
live_drafting = "${ACTIVE_DRAFTING}"

try:
    req = urllib.request.Request("http://127.0.0.1:${PORT}/v1/models", headers=headers)
    with urllib.request.urlopen(req, timeout=5) as r:
        data = json.loads(r.read().decode())
        items = data.get("data") or []
        if items and items[0].get("id"):
            model_alias = str(items[0]["id"])
except Exception as e:
    print(f"[WARN] /v1/models probe: {e}")

try:
    req = urllib.request.Request("http://127.0.0.1:${PORT}/props", headers=headers)
    with urllib.request.urlopen(req, timeout=5) as r:
        props = json.loads(r.read().decode())
        n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx")
        if n_ctx:
            ctx_size = int(n_ctx)
        if props.get("total_slots"):
            slots = int(props["total_slots"])
        if props.get("model_alias"):
            model_alias = str(props["model_alias"])
        mods = props.get("modalities") or {}
        if "vision" in mods:
            vision = bool(mods["vision"])
except Exception as e:
    print(f"[WARN] /props probe: {e}")

try:
    req = urllib.request.Request("http://127.0.0.1:${PORT}/v1/status", headers=headers)
    with urllib.request.urlopen(req, timeout=5) as r:
        st = json.loads(r.read().decode())
        dr = st.get("drafting")
        if not dr and isinstance(st.get("engine"), dict):
            dr = st["engine"].get("drafting")
        slots = (st.get("concurrency") or {}).get("serving") or slots
        ctx_size = (st.get("context") or {}).get("max_positions") or ctx_size
        vision = (st.get("vision") or {}).get("enabled", vision)
        if dr:
            live_drafting = str(dr)
except (OSError, ValueError) as exc:
    print(f"[WARN] /v1/status 未确认加速状态，保留启动参数: {exc}")

info = {
    "service_type": "llama_server",
    "engine": "strata",
    "drafting": live_drafting,
    "deployment": {
        "source": "${WEIGHT_SOURCE}", "pack": "${STRATA_BUILD}", "effort": "${EFFORT_CHOICE}",
        "planned": {"context": "${CTX_ARG}", "kv": "${KV_MODE}", "kv_location": "$KV_LOCATION", "vision": "${VISION_MODE}", "drafting": "${DRAFTING_CHOICE}"},
        "launched": {"context": "${ACTIVE_CTX}", "kv": "${ACTIVE_KV}", "kv_location": "$KV_LOCATION", "vision": "${ACTIVE_VISION}", "drafting": "${ACTIVE_DRAFTING}"},
    },
    "port": 8000,
    "gpu": "${GPU_NAME}",
    "vram_mb": int("${VRAM_MB}"),
    "quant": "${QUANT_LABEL} · " + live_drafting.upper(),
    "ctx_size": ctx_size,
    "slots": slots,
    "mtp": live_drafting in ("dflash2", "mtp"),
    "vision": vision,
    "model_alias": model_alias,
    "tunnel_url": "${TUNNEL_URL}",
    "openai_base_url": "${TUNNEL_URL}/v1",
    "anthropic_base_url": "${TUNNEL_URL}",
    "api_key": api_key,
    "restart_cmd": "bash /content/qwen4_studio/start_strata.sh",
    "cloudflared_bin": "/content/qwen4_studio/cloudflared",
    "cloudflared_log": "/content/qwen4_studio/logs/cloudflared.log",
}
with open("${WORK_DIR}/endpoint_info.json", "w") as f:
    json.dump(info, f, indent=2)
print(f"[INFO] 启动完成: model={model_alias} | ctx={ctx_size} | slots={slots} | vision={vision} | drafting={live_drafting}")
PYEOF
"""
    return _render_template(
        tpl,
        {
            "QWEN_DOWNLOAD": QWEN_DOWNLOAD,
            "QWEN_TUNNEL": QWEN_TUNNEL,
            "TIERS": json.dumps(strata_tiers(STRATA_QWEN4_PACKS)),
            "API_KEY": shlex.quote(api_key),
            "WEIGHT_SOURCE": weight_source,
            "PACK_CHOICE": pack_choice,
            "DRAFTING": drafting,
            "CONTEXT": context_choice,
            "KV": kv_choice,
            "VISION": vision_choice,
            "EFFORT": effort_choice,
            "MMPROJ_URL": mmproj_url,
            "PACK_CASES": pack_cases_sh,
        },
    )


def build_adaptive_qwen_bash(preset_id: str, params: Dict[str, Any]) -> str:
    """Unified verified GPU-adaptive llama.cpp deployment script for Qwen3.5 / Qwen3-Coder / Qwen3-Thinking / Qwen3-14B."""
    spec = ADAPTIVE_QWEN_SPECS[preset_id]
    api_key = (params.get("api_key") or "").strip() or f"sk-qwen-{secrets.token_hex(16)}"
    quant_choice = (params.get("quant") or "auto").strip()
    ctx_override = int(params.get("ctx_size") or 0)
    slots_override = int(params.get("slots") or 0)
    mode = (params.get("mode") or "balanced_antiloop").strip()
    enable_vision = "1" if (spec["has_vision"] and params.get("enable_vision", True)) else "0"
    model_alias = (params.get("model_alias") or spec["alias"]).strip() or spec["alias"]

    sp = spec["sampling_profile"]
    if sp == "coder":
        sampler_flags = "--temp 0.7 --top-p 0.8 --top-k 20 --min-p 0.00 --repeat-penalty 1.05"
    elif sp == "qwen35":
        if mode == "max_speed":
            sampler_flags = "--temp 0.6 --top-p 0.95 --top-k 20 --min-p 0.00 --samplers 'top_k;top_p;temperature' --reasoning-budget 16384 --no-reasoning-preserve"
        else:
            sampler_flags = "--temp 0.6 --top-p 0.95 --top-k 20 --min-p 0.00 --presence-penalty 0.5 --samplers 'top_k;top_p;penalties;dry;temperature' --dry-multiplier 0.8 --dry-base 1.75 --dry-allowed-length 2 --dry-penalty-last-n 512 --reasoning-budget 8192 --no-reasoning-preserve"
    else:
        sampler_flags = "--temp 0.6 --top-p 0.95 --top-k 20 --min-p 0.00 --presence-penalty 0.5"

    t80 = spec["tiers"]["80g"]
    t40 = spec["tiers"]["40g"]
    t24 = spec["tiers"]["24g"]
    manual_file = spec["quants"].get(quant_choice, "") if quant_choice != "auto" else ""

    tpl = r"""#!/usr/bin/env bash
set -euo pipefail

WORK_DIR="/content/qwen4_studio"
MODEL_DIR="$WORK_DIR/models"
BIN_DIR="$WORK_DIR/llama_bin"
LOG_DIR="$WORK_DIR/logs"
mkdir -p "$MODEL_DIR" "$BIN_DIR" "$LOG_DIR"

API_KEY="__API_KEY__"
PORT="8000"
HF_REPO="__HF_REPO__"
HF_BASE="https://huggingface.co/${HF_REPO}/resolve/main"
MMPROJ_FILE="__MMPROJ_FILE__"
MODEL_ALIAS="__MODEL_ALIAS__"
ENABLE_VISION="__ENABLE_VISION__"
MANUAL_FILE="__MANUAL_FILE__"
MANUAL_QUANT="__MANUAL_QUANT__"
CTX_OVERRIDE="__CTX_OVERRIDE__"
SLOTS_OVERRIDE="__SLOTS_OVERRIDE__"

echo "============================================================"
echo "  Colab GPU Studio · __TITLE__ 自动部署"
echo "============================================================"

GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1 | xargs)
VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n1 | xargs)
CUDA_VER=$(nvidia-smi | grep -oP 'CUDA Version:\s*\K[0-9]+\.[0-9]+' | head -n1 || echo "12.8")
RAM_GB=$(free -g | awk '/^Mem:/{print $2}')
DISK_FREE=$(df -BG /content | awk 'NR==2{print $4}')
echo "[INFO] GPU=$GPU_NAME | VRAM=${VRAM_MB} MiB | CUDA=$CUDA_VER | RAM=${RAM_GB} GB | DiskFree=$DISK_FREE"

CACHE_RAM_MB=0
if [ "$RAM_GB" -ge 120 ]; then
    CACHE_RAM_MB=65536
elif [ "$RAM_GB" -ge 70 ]; then
    CACHE_RAM_MB=32768
elif [ "$RAM_GB" -ge 40 ]; then
    CACHE_RAM_MB=16384
fi

if [ "$VRAM_MB" -ge 70000 ]; then
    QUANT_LABEL="__T80_LABEL__"
    MODEL_FILE="__T80_FILE__"
    CTX_SIZE=__T80_CTX__
    SLOTS=__T80_SLOTS__
elif [ "$VRAM_MB" -ge 38000 ]; then
    QUANT_LABEL="__T40_LABEL__"
    MODEL_FILE="__T40_FILE__"
    CTX_SIZE=__T40_CTX__
    SLOTS=__T40_SLOTS__
else
    QUANT_LABEL="__T24_LABEL__"
    MODEL_FILE="__T24_FILE__"
    CTX_SIZE=__T24_CTX__
    SLOTS=__T24_SLOTS__
fi

if [ -n "$MANUAL_FILE" ]; then
    MODEL_FILE="$MANUAL_FILE"
    QUANT_LABEL="$MANUAL_QUANT (手动指定)"
fi
if [ "$CTX_OVERRIDE" -gt 0 ]; then
    CTX_SIZE="$CTX_OVERRIDE"
fi
if [ "$SLOTS_OVERRIDE" -gt 0 ]; then
    SLOTS="$SLOTS_OVERRIDE"
fi

LOCAL_MODEL="$MODEL_DIR/$(basename "$MODEL_FILE")"
MMPROJ_LOCAL=""
if [ -n "$MMPROJ_FILE" ]; then
    MMPROJ_LOCAL="$MODEL_DIR/$(basename "$MMPROJ_FILE")"
fi
echo "[INFO] Profile: $QUANT_LABEL | File=$(basename "$MODEL_FILE") | CTX=$CTX_SIZE | SLOTS=$SLOTS | Vision=$ENABLE_VISION | RAM_L2=${CACHE_RAM_MB}MiB"

if ! command -v aria2c >/dev/null 2>&1; then
    echo "[STEP 1/5] 安装 aria2c / curl / jq..."
    apt-get update -qq && apt-get install -y -qq aria2 curl jq >/dev/null
fi

echo "[STEP 2/5] 获取最新 llama.cpp Ubuntu CUDA 预编译包..."
if [ ! -x "$BIN_DIR/llama-server" ]; then
python3 - "$CUDA_VER" "$BIN_DIR" <<'PYEOF'
import json, os, shutil, subprocess, sys, urllib.request
cuda_ver = float(sys.argv[1]) if sys.argv[1] else 12.8
bin_dir = sys.argv[2]
req = urllib.request.Request("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10", headers={"User-Agent": "colab-gpu-studio"})
rels = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
prefer = "cuda-13.5-x64" if cuda_ver >= 13.5 else "cuda-12.8-x64"
fallback = "cuda-12.8-x64"
llama_url = cudart_url = chosen_tag = None
for r in rels:
    assets = r.get("assets", [])
    lm = [a for a in assets if a["name"].startswith("llama-") and f"ubuntu-{prefer}.tar.gz" in a["name"]]
    cm = [a for a in assets if a["name"].startswith("cudart-llama-") and f"ubuntu-{prefer}.tar.gz" in a["name"]]
    if not lm:
        lm = [a for a in assets if a["name"].startswith("llama-") and f"ubuntu-{fallback}.tar.gz" in a["name"]]
        cm = [a for a in assets if a["name"].startswith("cudart-llama-") and f"ubuntu-{fallback}.tar.gz" in a["name"]]
    if lm:
        chosen_tag = r["tag_name"]
        llama_url = lm[0]["browser_download_url"]
        cudart_url = cm[0]["browser_download_url"] if cm else None
        break
if not llama_url:
    raise RuntimeError("No llama.cpp Ubuntu CUDA binary found")
print(f"[INFO] Downloading llama.cpp {chosen_tag}...")
for label, url in [("llama", llama_url), ("cudart", cudart_url)]:
    if not url:
        continue
    dst = os.path.join(bin_dir, f"{label}.tar.gz")
    urllib.request.urlretrieve(url, dst)
    tmp_ex = os.path.join(bin_dir, f"_tmp_{label}")
    os.makedirs(tmp_ex, exist_ok=True)
    subprocess.check_call(["tar", "-xzf", dst, "-C", tmp_ex])
    for root, _, files in os.walk(tmp_ex):
        for fn in files:
            src = os.path.join(root, fn)
            target = os.path.join(bin_dir, fn)
            if os.path.lexists(target):
                os.remove(target)
            if os.path.islink(src):
                os.symlink(os.path.basename(os.readlink(src)), target)
            else:
                shutil.move(src, target)
    shutil.rmtree(tmp_ex, ignore_errors=True)
    os.remove(dst)
print("[INFO] llama.cpp extracted & flattened to", bin_dir)
PYEOF
fi

export LD_LIBRARY_PATH="$BIN_DIR:${LD_LIBRARY_PATH:-}"
"$BIN_DIR/llama-server" --version | head -n 4

echo "[STEP 3/5] 16 线程并行下载模型权重..."
echo "  -> $(basename "$MODEL_FILE")"
aria2c -x 16 -s 16 -k 16M --continue=true --file-allocation=none --summary-interval=20 --console-log-level=notice -d "$MODEL_DIR" -o "$(basename "$MODEL_FILE")" "${HF_BASE}/${MODEL_FILE}"
if [ "$ENABLE_VISION" -eq 1 ] && [ -n "$MMPROJ_FILE" ]; then
    echo "  -> $(basename "$MMPROJ_FILE") (视觉读图 mmproj)"
    aria2c -x 16 -s 16 -k 16M --continue=true --file-allocation=none --summary-interval=20 --console-log-level=notice -d "$MODEL_DIR" -o "$(basename "$MMPROJ_FILE")" "${HF_BASE}/${MMPROJ_FILE}" || ENABLE_VISION=0
fi

echo "[STEP 4/5] 准备 cloudflared..."
if [ ! -x "$WORK_DIR/cloudflared" ]; then
    curl -sL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64" -o "$WORK_DIR/cloudflared"
    chmod +x "$WORK_DIR/cloudflared"
fi

pkill -x llama-server 2>/dev/null || true
sleep 1

USE_VISION=$ENABLE_VISION

build_cmd_file() {
    local ctx="$1"
    local slots="$2"
    local use_vis="$3"
    local cmd="$BIN_DIR/llama-server --model $LOCAL_MODEL --alias $MODEL_ALIAS --host 127.0.0.1 --port $PORT --api-key $API_KEY -ngl 99 --ctx-size $ctx -np $slots -kvu -b 2048 -ub 2048 -fa on --cache-type-k q8_0 --cache-type-v q8_0 --jinja __SAMPLER_FLAGS__ --metrics"
    if [ "$use_vis" -eq 1 ] && [ -n "$MMPROJ_LOCAL" ] && [ -f "$MMPROJ_LOCAL" ]; then
        cmd="$cmd --mmproj $MMPROJ_LOCAL"
    fi
    if [ "$CACHE_RAM_MB" -gt 0 ]; then
        cmd="$cmd --cache-ram $CACHE_RAM_MB --ctx-checkpoints 16"
    fi
    cat > "$WORK_DIR/start_llama.sh" <<SH
#!/usr/bin/env bash
pkill -x llama-server 2>/dev/null || true
[ -x /content/strata_studio/bin/strata ] && STRATA_DATA_DIR=/content/strata_studio/data /content/strata_studio/bin/strata launch --stop 2>/dev/null || true
pkill -f "serve/server.py" 2>/dev/null || true
sleep 1
export LD_LIBRARY_PATH="$BIN_DIR:\${LD_LIBRARY_PATH:-}"
nohup $cmd > "$LOG_DIR/llama_server.log" 2>&1 &
echo \$! > "$WORK_DIR/llama_server.pid"
SH
    chmod +x "$WORK_DIR/start_llama.sh"
}

try_launch() {
    build_cmd_file "$1" "$2" "$3"
    echo "[STEP 5/5] 启动 llama-server (CTX=$1, SLOTS=$2, VISION=$3)..."
    bash "$WORK_DIR/start_llama.sh"
    local pid=$(cat "$WORK_DIR/llama_server.pid")
    for i in $(seq 1 120); do
        if ! kill -0 "$pid" 2>/dev/null; then
            echo "[WARN] llama-server 提前退出，最后 25 行日志:"
            tail -n 25 "$LOG_DIR/llama_server.log"
            return 1
        fi
        code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${PORT}/health" || true)
        if [ "$code" = "200" ]; then
            echo "[OK] llama-server 已就绪！(耗时 ~$((i*2))s)"
            CTX_SIZE="$1"; SLOTS="$2"; USE_VISION="$3"
            return 0
        fi
        sleep 2
    done
    return 1
}

if ! try_launch "$CTX_SIZE" "$SLOTS" "$USE_VISION"; then
    echo "[INFO] 显存自适应回退: 尝试降并发 / 缩减上下文..."
    try_launch "$CTX_SIZE" 1 "$USE_VISION" \
        || try_launch 65536 1 "$USE_VISION" \
        || try_launch 65536 1 0 \
        || try_launch 32768 1 0 \
        || exit 1
fi

TUNNEL_URL=""
if pgrep -f "cloudflared" >/dev/null 2>&1 && [ -f "$LOG_DIR/cloudflared.log" ]; then
    TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" | head -n1 || true)
fi
if [ -z "$TUNNEL_URL" ]; then
    pkill -f "cloudflared" 2>/dev/null || true
    sleep 1
    nohup "$WORK_DIR/cloudflared" tunnel --protocol http2 --url "http://127.0.0.1:${PORT}" --no-autoupdate > "$LOG_DIR/cloudflared.log" 2>&1 &
    echo $! > "$WORK_DIR/cloudflared.pid"
    for i in $(seq 1 30); do
        TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" | head -n1 || true)
        [ -n "$TUNNEL_URL" ] && break
        sleep 1
    done
fi
[ -z "$TUNNEL_URL" ] && { echo "[ERROR] 获取 Cloudflare 隧道失败"; cat "$LOG_DIR/cloudflared.log"; exit 1; }

python3 - <<PYEOF
import json
info = {
    "service_type": "llama_server",
    "port": 8000,
    "gpu": "${GPU_NAME}",
    "vram_mb": int("${VRAM_MB}"),
    "quant": "${QUANT_LABEL}",
    "ctx_size": int("${CTX_SIZE}"),
    "slots": int("${SLOTS}"),
    "vision": bool(int("${USE_VISION}")),
    "model_alias": "${MODEL_ALIAS}",
    "tunnel_url": "${TUNNEL_URL}",
    "openai_base_url": "${TUNNEL_URL}/v1",
    "api_key": "${API_KEY}",
    "restart_cmd": "bash /content/qwen4_studio/start_llama.sh",
    "cloudflared_bin": "/content/qwen4_studio/cloudflared",
    "cloudflared_log": "/content/qwen4_studio/logs/cloudflared.log",
}
with open("${WORK_DIR}/endpoint_info.json", "w") as f:
    json.dump(info, f, indent=2)
print("=== ENDPOINT_JSON_START ===")
print(json.dumps(info, indent=2))
print("=== ENDPOINT_JSON_END ===")
PYEOF
"""
    return _render_template(
        tpl,
        {
            "API_KEY": api_key,
            "HF_REPO": spec["repo"],
            "MMPROJ_FILE": spec["mmproj"],
            "MODEL_ALIAS": model_alias,
            "ENABLE_VISION": enable_vision,
            "MANUAL_FILE": manual_file,
            "MANUAL_QUANT": quant_choice,
            "CTX_OVERRIDE": ctx_override,
            "SLOTS_OVERRIDE": slots_override,
            "TITLE": spec["title"],
            "T80_LABEL": t80[0],
            "T80_FILE": t80[1],
            "T80_CTX": t80[2],
            "T80_SLOTS": t80[3],
            "T40_LABEL": t40[0],
            "T40_FILE": t40[1],
            "T40_CTX": t40[2],
            "T40_SLOTS": t40[3],
            "T24_LABEL": t24[0],
            "T24_FILE": t24[1],
            "T24_CTX": t24[2],
            "T24_SLOTS": t24[3],
            "SAMPLER_FLAGS": sampler_flags,
        },
    )


def build_generic_gguf_bash(params: Dict[str, Any]) -> str:
    repo = (params.get("hf_repo") or "unsloth/Qwen3-32B-GGUF").strip()
    files_raw = (params.get("gguf_files") or "").strip()
    files = [f.strip() for f in files_raw.replace(",", "\n").splitlines() if f.strip()]
    if not files:
        files = ["Qwen3-32B-Q4_K_M.gguf"]
    mmproj_file = (params.get("mmproj_file") or "").strip()
    extra_flags = (params.get("extra_flags") or "").strip()
    alias = (params.get("model_alias") or repo.split("/")[-1]).strip()
    ctx_size = int(params.get("ctx_size", 65536))
    slots = int(params.get("slots", 2))
    api_key = (params.get("api_key") or "").strip() or f"sk-colab-{secrets.token_hex(16)}"
    files_bash = " ".join(f'"{x}"' for x in files)
    first_file = files[0].split("/")[-1]

    tpl = r"""#!/usr/bin/env bash
set -euo pipefail
WORK_DIR="/content/qwen4_studio"
MODEL_DIR="$WORK_DIR/models"
BIN_DIR="$WORK_DIR/llama_bin"
LOG_DIR="$WORK_DIR/logs"
mkdir -p "$MODEL_DIR" "$BIN_DIR" "$LOG_DIR"

API_KEY="__API_KEY__"
PORT="8000"
HF_BASE="https://huggingface.co/__REPO__/resolve/main"
MODEL_ALIAS="__ALIAS__"
FILES=(__FILES_BASH__)
MMPROJ_FILE="__MMPROJ_FILE__"
EXTRA_FLAGS="__EXTRA_FLAGS__"
FIRST_SHARD="$MODEL_DIR/__FIRST_FILE__"

GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1 | xargs)
VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n1 | xargs)
CUDA_VER=$(nvidia-smi | grep -oP 'CUDA Version:\s*\K[0-9]+\.[0-9]+' | head -n1 || echo "12.8")
RAM_GB=$(free -g | awk '/^Mem:/{print $2}')
echo "[INFO] GPU=$GPU_NAME | VRAM=${VRAM_MB}MiB | RAM=${RAM_GB}GB | Repo=__REPO__"

CACHE_RAM_MB=0
if [ "$RAM_GB" -ge 120 ]; then CACHE_RAM_MB=65536
elif [ "$RAM_GB" -ge 70 ]; then CACHE_RAM_MB=32768
elif [ "$RAM_GB" -ge 40 ]; then CACHE_RAM_MB=16384
fi

command -v aria2c >/dev/null 2>&1 || (apt-get update -qq && apt-get install -y -qq aria2 curl >/dev/null)

if [ ! -x "$BIN_DIR/llama-server" ]; then
python3 - "$CUDA_VER" "$BIN_DIR" <<'PYEOF'
import json, os, shutil, subprocess, sys, urllib.request
cuda_ver = float(sys.argv[1]) if sys.argv[1] else 12.8
bin_dir = sys.argv[2]
req = urllib.request.Request("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10", headers={"User-Agent": "colab-gpu-studio"})
rels = json.loads(urllib.request.urlopen(req, timeout=30).read().decode())
prefer = "cuda-13.5-x64" if cuda_ver >= 13.5 else "cuda-12.8-x64"
fallback = "cuda-12.8-x64"
llama_url = cudart_url = None
for r in rels:
    assets = r.get("assets", [])
    lm = [a for a in assets if a["name"].startswith("llama-") and f"ubuntu-{prefer}.tar.gz" in a["name"]]
    cm = [a for a in assets if a["name"].startswith("cudart-llama-") and f"ubuntu-{prefer}.tar.gz" in a["name"]]
    if not lm:
        lm = [a for a in assets if a["name"].startswith("llama-") and f"ubuntu-{fallback}.tar.gz" in a["name"]]
        cm = [a for a in assets if a["name"].startswith("cudart-llama-") and f"ubuntu-{fallback}.tar.gz" in a["name"]]
    if lm:
        llama_url = lm[0]["browser_download_url"]
        cudart_url = cm[0]["browser_download_url"] if cm else None
        break
for label, url in [("llama", llama_url), ("cudart", cudart_url)]:
    if not url: continue
    dst = os.path.join(bin_dir, f"{label}.tar.gz")
    urllib.request.urlretrieve(url, dst)
    tmp_ex = os.path.join(bin_dir, f"_tmp_{label}")
    os.makedirs(tmp_ex, exist_ok=True)
    subprocess.check_call(["tar", "-xzf", dst, "-C", tmp_ex])
    for root, _, files in os.walk(tmp_ex):
        for fn in files:
            src = os.path.join(root, fn)
            target = os.path.join(bin_dir, fn)
            if os.path.lexists(target): os.remove(target)
            if os.path.islink(src): os.symlink(os.path.basename(os.readlink(src)), target)
            else: shutil.move(src, target)
    shutil.rmtree(tmp_ex, ignore_errors=True)
    os.remove(dst)
PYEOF
fi

for f in "${FILES[@]}"; do
    out_name="$(basename "$f")"
    echo "[STEP] 下载 $out_name ..."
    aria2c -x 16 -s 16 -k 16M --continue=true --file-allocation=none --summary-interval=20 --console-log-level=notice -d "$MODEL_DIR" -o "$out_name" "${HF_BASE}/${f}"
done
MMPROJ_LOCAL=""
if [ -n "$MMPROJ_FILE" ]; then
    mm_name="$(basename "$MMPROJ_FILE")"
    echo "[STEP] 下载视觉 $mm_name ..."
    aria2c -x 16 -s 16 -k 16M --continue=true --file-allocation=none --summary-interval=20 --console-log-level=notice -d "$MODEL_DIR" -o "$mm_name" "${HF_BASE}/${MMPROJ_FILE}" && MMPROJ_LOCAL="$MODEL_DIR/$mm_name"
fi

if [ ! -x "$WORK_DIR/cloudflared" ]; then
    curl -sL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64" -o "$WORK_DIR/cloudflared"
    chmod +x "$WORK_DIR/cloudflared"
fi

CTX_SIZE=__CTX_SIZE__
SLOTS=__SLOTS__

launch_generic() {
    local ctx="$1"; local sl="$2"; local mm="$3"
    local cmd="$BIN_DIR/llama-server --model $FIRST_SHARD --alias $MODEL_ALIAS --host 127.0.0.1 --port $PORT --api-key $API_KEY -ngl 99 --ctx-size $ctx -np $sl -kvu -fa on --cache-type-k q8_0 --cache-type-v q8_0 --jinja --metrics"
    [ -n "$mm" ] && [ -f "$mm" ] && cmd="$cmd --mmproj $mm"
    [ "$CACHE_RAM_MB" -gt 0 ] && cmd="$cmd --cache-ram $CACHE_RAM_MB --ctx-checkpoints 16"
    [ -n "$EXTRA_FLAGS" ] && cmd="$cmd $EXTRA_FLAGS"
    cat > "$WORK_DIR/start_llama.sh" <<SH
#!/usr/bin/env bash
pkill -x llama-server 2>/dev/null || true
[ -x /content/strata_studio/bin/strata ] && STRATA_DATA_DIR=/content/strata_studio/data /content/strata_studio/bin/strata launch --stop 2>/dev/null || true
pkill -f "serve/server.py" 2>/dev/null || true
sleep 1
export LD_LIBRARY_PATH="$BIN_DIR:\${LD_LIBRARY_PATH:-}"
nohup $cmd > "$LOG_DIR/llama_server.log" 2>&1 &
echo \$! > "$WORK_DIR/llama_server.pid"
SH
    chmod +x "$WORK_DIR/start_llama.sh"
    bash "$WORK_DIR/start_llama.sh"
    local pid=$(cat "$WORK_DIR/llama_server.pid")
    for i in $(seq 1 120); do
        if ! kill -0 "$pid" 2>/dev/null; then
            tail -n 20 "$LOG_DIR/llama_server.log"
            return 1
        fi
        code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${PORT}/health" || true)
        if [ "$code" = "200" ]; then
            CTX_SIZE="$ctx"; SLOTS="$sl"
            return 0
        fi
        sleep 2
    done
    return 1
}

launch_generic "$CTX_SIZE" "$SLOTS" "$MMPROJ_LOCAL" || launch_generic 65536 1 "$MMPROJ_LOCAL" || launch_generic 32768 1 "" || exit 1

TUNNEL_URL=""
if pgrep -f "cloudflared" >/dev/null 2>&1 && [ -f "$LOG_DIR/cloudflared.log" ]; then
    TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" | head -n1 || true)
fi
if [ -z "$TUNNEL_URL" ]; then
    pkill -f "cloudflared" 2>/dev/null || true
    sleep 1
    nohup "$WORK_DIR/cloudflared" tunnel --protocol http2 --url "http://127.0.0.1:${PORT}" --no-autoupdate > "$LOG_DIR/cloudflared.log" 2>&1 &
    for i in $(seq 1 30); do
        TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" | head -n1 || true)
        [ -n "$TUNNEL_URL" ] && break
        sleep 1
    done
fi

python3 - <<PYEOF
import json
info = {
    "service_type": "llama_server",
    "port": 8000,
    "gpu": "${GPU_NAME}",
    "vram_mb": int("${VRAM_MB}"),
    "ctx_size": int("${CTX_SIZE}"),
    "slots": int("${SLOTS}"),
    "model_alias": "${MODEL_ALIAS}",
    "tunnel_url": "${TUNNEL_URL}",
    "openai_base_url": "${TUNNEL_URL}/v1",
    "api_key": "${API_KEY}",
    "restart_cmd": "bash /content/qwen4_studio/start_llama.sh",
    "cloudflared_bin": "/content/qwen4_studio/cloudflared",
    "cloudflared_log": "/content/qwen4_studio/logs/cloudflared.log",
}
json.dump(info, open("${WORK_DIR}/endpoint_info.json", "w"), indent=2)
print("=== ENDPOINT_JSON_START ===")
print(json.dumps(info, indent=2))
print("=== ENDPOINT_JSON_END ===")
PYEOF
"""
    return _render_template(
        tpl,
        {
            "API_KEY": api_key,
            "REPO": repo,
            "ALIAS": alias,
            "FILES_BASH": files_bash,
            "MMPROJ_FILE": mmproj_file,
            "EXTRA_FLAGS": extra_flags,
            "FIRST_FILE": first_file,
            "CTX_SIZE": ctx_size,
            "SLOTS": slots,
        },
    )


def build_comfyui_bash(params: Dict[str, Any]) -> str:
    return r"""#!/usr/bin/env bash
set -euo pipefail
WORK_DIR="/content/colab_studio"
LOG_DIR="$WORK_DIR/logs"
mkdir -p "$WORK_DIR" "$LOG_DIR"

GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1 | xargs)
VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n1 | xargs)
echo "[INFO] 正在部署 ComfyUI 工作站 on $GPU_NAME (${VRAM_MB} MiB)..."

if [ ! -d "/content/ComfyUI" ]; then
    echo "[STEP 1/4] 克隆 ComfyUI..."
    git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git /content/ComfyUI
fi
if [ ! -d "/content/ComfyUI/custom_nodes/ComfyUI-Manager" ]; then
    echo "[STEP 2/4] 安装 ComfyUI-Manager..."
    git clone --depth 1 https://github.com/ltdrdata/ComfyUI-Manager.git /content/ComfyUI/custom_nodes/ComfyUI-Manager
fi

echo "[STEP 3/4] 安装 Python 依赖..."
pip install -q -r /content/ComfyUI/requirements.txt

if [ ! -x "$WORK_DIR/cloudflared" ]; then
    curl -sL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64" -o "$WORK_DIR/cloudflared"
    chmod +x "$WORK_DIR/cloudflared"
fi

cat > "$WORK_DIR/start_comfyui.sh" <<'SH'
#!/usr/bin/env bash
pkill -f "ComfyUI/main.py" 2>/dev/null || true
sleep 1
nohup python3 /content/ComfyUI/main.py --listen 127.0.0.1 --port 8188 --highvram --enable-cors-header "*" > /content/colab_studio/logs/comfyui.log 2>&1 &
SH
chmod +x "$WORK_DIR/start_comfyui.sh"

echo "[STEP 4/4] 启动 ComfyUI 与 Cloudflare 公网隧道..."
bash "$WORK_DIR/start_comfyui.sh"
for i in $(seq 1 45); do
    code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:8188/" || true)
    [ "$code" = "200" ] && break
    sleep 2
done

pkill -f "cloudflared" 2>/dev/null || true
sleep 1
nohup "$WORK_DIR/cloudflared" tunnel --protocol http2 --url "http://127.0.0.1:8188" --no-autoupdate > "$LOG_DIR/cloudflared.log" 2>&1 &
TUNNEL_URL=""
for i in $(seq 1 30); do
    TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" | head -n1 || true)
    [ -n "$TUNNEL_URL" ] && break
    sleep 1
done

python3 - <<PYEOF
import json
info = {
    "service_type": "comfyui",
    "port": 8188,
    "gpu": "${GPU_NAME}",
    "vram_mb": int("${VRAM_MB}"),
    "model_alias": "ComfyUI Studio",
    "tunnel_url": "${TUNNEL_URL}",
    "restart_cmd": "bash /content/colab_studio/start_comfyui.sh",
    "cloudflared_bin": "/content/colab_studio/cloudflared",
    "cloudflared_log": "/content/colab_studio/logs/cloudflared.log",
}
json.dump(info, open("${WORK_DIR}/endpoint_info.json", "w"), indent=2)
print("=== ENDPOINT_JSON_START ===")
print(json.dumps(info, indent=2))
print("=== ENDPOINT_JSON_END ===")
PYEOF
"""


def build_media_worker_bash(params: Dict[str, Any]) -> str:
    token = secrets.token_hex(12)
    return f"""#!/usr/bin/env bash
set -euo pipefail
WORK_DIR="/content/colab_studio"
LOG_DIR="$WORK_DIR/logs"
mkdir -p "$WORK_DIR" "$LOG_DIR"

GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -n1 | xargs)
VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -n1 | xargs)
echo "[INFO] 正在部署自媒体音视频工具箱 on $GPU_NAME (${{VRAM_MB}} MiB)..."

apt-get update -qq && apt-get install -y -qq ffmpeg aria2 >/dev/null
pip install -q faster-whisper yt-dlp jupyterlab

if [ ! -x "$WORK_DIR/cloudflared" ]; then
    curl -sL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64" -o "$WORK_DIR/cloudflared"
    chmod +x "$WORK_DIR/cloudflared"
fi

cat > "$WORK_DIR/start_jupyter.sh" <<SH
#!/usr/bin/env bash
pkill -f "jupyter-lab" 2>/dev/null || true
sleep 1
nohup jupyter lab --ip=127.0.0.1 --port=8888 --no-browser --allow-root --ServerApp.token={token} --notebook-dir=/content > "$LOG_DIR/jupyter.log" 2>&1 &
SH
chmod +x "$WORK_DIR/start_jupyter.sh"
bash "$WORK_DIR/start_jupyter.sh"
sleep 4

pkill -f "cloudflared" 2>/dev/null || true
sleep 1
nohup "$WORK_DIR/cloudflared" tunnel --protocol http2 --url "http://127.0.0.1:8888" --no-autoupdate > "$LOG_DIR/cloudflared.log" 2>&1 &
TUNNEL_URL=""
for i in $(seq 1 30); do
    TUNNEL_URL=$(grep -oE 'https://[a-zA-Z0-9-]+\\.trycloudflare\\.com' "$LOG_DIR/cloudflared.log" | head -n1 || true)
    [ -n "$TUNNEL_URL" ] && break
    sleep 1
done

python3 - <<PYEOF
import json
info = {{
    "service_type": "jupyter",
    "port": 8888,
    "gpu": "${{GPU_NAME}}",
    "vram_mb": int("${{VRAM_MB}}"),
    "model_alias": "Media Worker (Whisper+FFmpeg+JupyterLab)",
    "tunnel_url": "${{TUNNEL_URL}}/?token={token}",
    "api_key": "{token}",
    "restart_cmd": "bash /content/colab_studio/start_jupyter.sh",
    "cloudflared_bin": "/content/colab_studio/cloudflared",
    "cloudflared_log": "/content/colab_studio/logs/cloudflared.log",
}}
json.dump(info, open("${{WORK_DIR}}/endpoint_info.json", "w"), indent=2)
print("=== ENDPOINT_JSON_START ===")
print(json.dumps(info, indent=2))
print("=== ENDPOINT_JSON_END ===")
PYEOF
"""


class DeployEngine:
    """Runs remote deployment presets on Colab VMs with streaming logs & automatic Gateway registration."""

    def __init__(
        self,
        store: AppStore,
        runner: ColabRunner,
        sessions: SessionManager,
        bus: EventBus,
        on_endpoint_ready: Optional[Callable[[str, str, Dict[str, Any]], None]] = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.sessions = sessions
        self.bus = bus
        self.on_endpoint_ready = on_endpoint_ready

        self._lock = threading.RLock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._cancel_events: Dict[str, threading.Event] = {}

    def presets(self) -> List[Dict[str, Any]]:
        return [
            {**p, "tiers": strata_tiers(STRATA_QWEN4_PACKS)} if p["id"] == "qwen4_strata_dflash2" else p
            for p in PRESET_CATALOG
        ]

    def list_jobs(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(v) for v in reversed(list(self._jobs.values()))][:20]

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            j = self._jobs.get(job_id)
            return dict(j) if j else None

    def cancel_job(self, job_id: str) -> bool:
        with self._lock:
            ev = self._cancel_events.get(job_id)
            if ev:
                ev.set()
                return True
        return False

    def start_deploy(
        self,
        session_name: str,
        preset_id: str,
        account_id: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        acc = self.store.get_account(account_id)
        aid = acc["id"]
        p = dict(params or {})

        qwen4_builders = {
            "qwen4_strata_dflash2": build_qwen4_strata_dflash2_bash,
            "qwen4_pro": build_qwen4_pro_bash,
            "qwen4_basalt": build_basalt_bash,
        }
        if preset_id in qwen4_builders:
            try:
                bash_script = qwen4_builders[preset_id](p)
            except (ValueError, TypeError) as exc:
                return {"ok": False, "message": str(exc)}
        elif preset_id in ADAPTIVE_QWEN_SPECS:
            bash_script = build_adaptive_qwen_bash(preset_id, p)
        elif preset_id == "generic_gguf":
            bash_script = build_generic_gguf_bash(p)
        elif preset_id == "comfyui_studio":
            bash_script = build_comfyui_bash(p)
        elif preset_id == "media_worker":
            bash_script = build_media_worker_bash(p)
        elif preset_id == "custom_script":
            bash_script = str(p.get("script") or "nvidia-smi\n")
        else:
            return {"ok": False, "message": f"未知部署预设: {preset_id}"}

        job_id = f"dep-{uuid.uuid4().hex[:8]}"
        cancel_ev = threading.Event()
        job = {
            "id": job_id,
            "account_id": aid,
            "session_name": session_name,
            "preset_id": preset_id,
            "machine_endpoint": self.store.get_session_meta(aid, session_name).get("endpoint"),
            "status": "running",
            "started_at": now_str(),
            "finished_at": "",
            "logs": [],
            "endpoint": None,
            "error": "",
        }
        with self._lock:
            if any(j["account_id"] == aid and j["session_name"] == session_name and j["status"] == "running"
                   for j in self._jobs.values()):
                return {"ok": False, "message": "这台机器已有部署任务，请等待完成或中止后再试"}
            self._jobs[job_id] = job
            self._cancel_events[job_id] = cancel_ev

        threading.Thread(
            target=self._run_job,
            args=(job_id, aid, session_name, preset_id, bash_script, cancel_ev),
            daemon=True,
            name=f"deploy-{job_id}",
        ).start()
        self.bus.emit("deploy", f"开始在 [{session_name}] 上部署预设 [{preset_id}] (任务 {job_id})...")
        self.bus.notify("deploy_update", dict(job))
        return {"ok": True, "job_id": job_id, "job": job}

    def _run_job(
        self,
        job_id: str,
        account_id: str,
        session_name: str,
        preset_id: str,
        bash_script: str,
        cancel_ev: threading.Event,
    ) -> None:
        def on_line(line: str) -> None:
            with self._lock:
                self._jobs[job_id]["logs"].append(line)
                if len(self._jobs[job_id]["logs"]) > 500:
                    self._jobs[job_id]["logs"] = self._jobs[job_id]["logs"][-500:]
            self.bus.emit("deploy", f"[{session_name}] {line}")
            self.bus.notify("deploy_log", {"job_id": job_id, "line": line})

        raw_bytes = bash_script.replace("\r\n", "\n").encode("utf-8")
        gz_b64 = base64.b64encode(gzip.compress(raw_bytes, compresslevel=9)).decode("ascii")
        remote_prefix = f"/tmp/colab_studio_{job_id}"
        launch_py = f"""
import base64, gzip, os, subprocess
script = gzip.decompress(base64.b64decode("{gz_b64}")).decode("utf-8")
sh_path = "{remote_prefix}.sh"
log_path = "{remote_prefix}.log"
rc_path = "{remote_prefix}.rc"
pid_path = "{remote_prefix}.pid"
import fcntl
with open(pid_path, "a+") as pid_file:
    fcntl.flock(pid_file, fcntl.LOCK_EX)
    pid_file.seek(0)
    pid = pid_file.read().strip()
    if not pid:
        with open(sh_path, "w", encoding="utf-8", newline="\\n") as f:
            f.write(script)
        os.chmod(sh_path, 0o700)
        runner = f'flock -n -o /tmp/colab_studio_deploy.lock bash {{sh_path}}; echo $? > {{rc_path}}'
        logf = open(log_path, "wb")
        proc = subprocess.Popen(
            ["bash", "-lc", runner],
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        pid = str(proc.pid)
        pid_file.write(pid)
        pid_file.flush()
print(f"DEPLOY_LAUNCHED_PID={{pid}}")
"""

        def _brief_cli_err(text: str, code: int) -> str:
            lines = [
                ln.strip()
                for ln in (text or "").splitlines()
                if ln.strip() and not ln.strip().startswith(("┌", "│", "└", "─"))
            ]
            if lines:
                return " | ".join(lines[-3:])[:320]
            tail = (text or "").strip()
            return (tail[-300:] if len(tail) > 300 else tail) or f"Exit {code}"

        on_line(f"正在上传并后台启动云端部署脚本 ({job_id} · 压缩后 {len(gz_b64)} B)...")
        launch_res = None
        last_err = ""
        for attempt in (1, 2, 3):
            if cancel_ev.is_set():
                break
            launch_res = self.runner.exec_python(
                session_name, launch_py, account_id=account_id, exec_timeout_sec=60, hard_timeout_sec=90
            )
            if launch_res.exit_code == 0 and "DEPLOY_LAUNCHED_PID=" in launch_res.stdout:
                break
            last_err = _brief_cli_err(launch_res.combined, launch_res.exit_code)
            if attempt < 3 and not cancel_ev.is_set():
                on_line(f"[WARN] 第 {attempt} 次推送握手失败（{last_err}），4 秒后自动切换出口重试...")
                cancel_ev.wait(timeout=4.0)

        if cancel_ev.is_set():
            with self._lock:
                job = self._jobs[job_id]
                job["finished_at"] = now_str()
                job["status"] = "cancelled"
                snapshot = dict(job)
            self.bus.emit("deploy", f"[{session_name}] 部署任务已中止。", level="warn")
            self.bus.notify("deploy_update", snapshot)
            return

        if not launch_res or launch_res.exit_code != 0 or "DEPLOY_LAUNCHED_PID=" not in launch_res.stdout:
            err_msg = last_err or (f"Exit {launch_res.exit_code}" if launch_res else "unknown")
            on_line(f"[ERROR] 连续 3 次推送云端脚本失败: {err_msg}")
            with self._lock:
                job = self._jobs[job_id]
                job["finished_at"] = now_str()
                job["status"] = "failed"
                job["error"] = err_msg
                snapshot = dict(job)
            self.bus.emit("deploy", f"❌ [{session_name}] 推送部署脚本失败: {err_msg}", level="error")
            self.bus.notify("deploy_update", snapshot)
            return

        remote_pid = 0
        for ln in launch_res.stdout.splitlines():
            if "DEPLOY_LAUNCHED_PID=" in ln:
                try:
                    remote_pid = int(ln.split("DEPLOY_LAUNCHED_PID=", 1)[1].strip())
                except Exception:
                    pass
        on_line(f"云端部署进程已独立启动 (PID={remote_pid})，开始实时拉取日志...")

        offset = 0
        full_output_parts: List[str] = []
        exit_code: Optional[int] = None
        endpoint_info: Optional[Dict[str, Any]] = None
        consec_poll_err = 0
        t_start = time.monotonic()

        while time.monotonic() - t_start < 1800:
            if cancel_ev.is_set():
                kill_py = f"""
import os, signal
try:
    os.killpg({remote_pid}, signal.SIGTERM)
except Exception:
    pass
"""
                if remote_pid > 0:
                    self.runner.exec_python(session_name, kill_py, account_id=account_id, exec_timeout_sec=15, hard_timeout_sec=25)
                on_line("[CANCELLED] 已向云端部署进程发送中止信号。")
                break

            poll_py = f"""
import json, os
log_path = "{remote_prefix}.log"
rc_path = "{remote_prefix}.rc"
offset = {offset}
chunk = ""
new_offset = offset
if os.path.exists(log_path):
    size = os.path.getsize(log_path)
    if size > offset:
        with open(log_path, "rb") as f:
            f.seek(offset)
            data = f.read(min(size - offset, 65536))
            new_offset = offset + len(data)
            chunk = data.decode("utf-8", errors="replace")
rc = None
if os.path.exists(rc_path):
    try:
        rc = int(open(rc_path).read().strip())
    except Exception:
        rc = 1
alive = False
if {remote_pid} > 0:
    try:
        os.kill({remote_pid}, 0)
        alive = True
    except Exception:
        alive = False
ep = None
if rc == 0:
    for p in ("/content/qwen4_studio/endpoint_info.json", "/content/colab_studio/endpoint_info.json"):
        if os.path.exists(p):
            try:
                ep = json.load(open(p))
                break
            except Exception:
                pass
print("DEPLOY_POLL_JSON:" + json.dumps({{"offset": new_offset, "chunk": chunk, "rc": rc, "alive": alive, "ep": ep}}))
"""
            poll_res = self.runner.exec_python(
                session_name, poll_py, account_id=account_id, exec_timeout_sec=25, hard_timeout_sec=35
            )
            if poll_res.exit_code == 0 and "DEPLOY_POLL_JSON:" in poll_res.stdout:
                consec_poll_err = 0
                payload: Dict[str, Any] = {}
                for ln in poll_res.stdout.splitlines():
                    if "DEPLOY_POLL_JSON:" in ln:
                        try:
                            payload = json.loads(ln.split("DEPLOY_POLL_JSON:", 1)[1].strip())
                        except Exception:
                            pass
                        break
                offset = int(payload.get("offset", offset))
                chunk = payload.get("chunk") or ""
                if chunk:
                    full_output_parts.append(chunk)
                    for raw_ln in chunk.splitlines():
                        clean_ln = raw_ln.rstrip("\r")
                        if clean_ln:
                            on_line(clean_ln)
                if payload.get("ep") and isinstance(payload["ep"], dict):
                    endpoint_info = payload["ep"]
                if payload.get("rc") is not None:
                    exit_code = int(payload["rc"])
                    break
                if not payload.get("alive") and (time.monotonic() - t_start > 15):
                    # Process finished without writing rc (e.g. killed)
                    exit_code = 1
                    break
            else:
                consec_poll_err += 1
                if consec_poll_err >= 8:
                    on_line("[WARN] 连续多次拉取云端日志超时，中止监控（云端任务可能仍在后台运行，请点击探测查看）。")
                    exit_code = 124
                    break

            cancel_ev.wait(timeout=4.0)

        full_text = "".join(full_output_parts)
        if not endpoint_info and "=== ENDPOINT_JSON_START ===" in full_text and "=== ENDPOINT_JSON_END ===" in full_text:
            chunk = full_text.split("=== ENDPOINT_JSON_START ===", 1)[1].split("=== ENDPOINT_JSON_END ===", 1)[0].strip()
            try:
                endpoint_info = json.loads(chunk)
            except Exception:
                pass

        with self._lock:
            job = self._jobs[job_id]
            job["finished_at"] = now_str()
            if cancel_ev.is_set():
                job["status"] = "cancelled"
            elif exit_code == 0:
                job["status"] = "succeeded"
                job["endpoint"] = endpoint_info
            else:
                job["status"] = "failed"
                job["error"] = f"退出码 {exit_code if exit_code is not None else 'timeout'}"
            snapshot = dict(job)

        if snapshot["machine_endpoint"] != self.store.get_session_meta(account_id, session_name).get("endpoint"):
            self.bus.emit("deploy", f"[{session_name}] 机器已变更，忽略旧任务的端点信息。", level="warn")
        elif endpoint_info and snapshot["status"] == "succeeded":
            patch = {
                "service_type": endpoint_info.get("service_type", ""),
                "tunnel_url": endpoint_info.get("tunnel_url", ""),
                "openai_base_url": endpoint_info.get("openai_base_url", ""),
                "api_key": endpoint_info.get("api_key", ""),
                "model_alias": endpoint_info.get("model_alias", ""),
                "ctx_size": endpoint_info.get("ctx_size"),
                "slots": endpoint_info.get("slots"),
                "vision": endpoint_info.get("vision"),
                "quant": endpoint_info.get("quant", ""),
                "deployment": endpoint_info.get("deployment"),
                "engine": endpoint_info.get("engine"),
                "drafting": endpoint_info.get("drafting"),
                "llama_ok": endpoint_info.get("service_type") == "llama_server",
                "cf_alive": bool(endpoint_info.get("tunnel_url")),
            }
            self.store.update_session_meta(account_id, session_name, patch)
            if self.on_endpoint_ready:
                self.on_endpoint_ready(account_id, session_name, endpoint_info)
            self.sessions.probe_session(session_name, account_id=account_id)
            self.bus.emit(
                "deploy",
                f"🎉 [{session_name}] 部署完成！地址: {endpoint_info.get('openai_base_url') or endpoint_info.get('tunnel_url')}",
                level="success",
            )
        elif exit_code == 0:
            self.bus.emit("deploy", f"✅ [{session_name}] 脚本执行完成。", level="success")
        else:
            self.bus.emit("deploy", f"❌ [{session_name}] 部署失败 (exit={exit_code})。", level="error")

        self.bus.notify("deploy_update", snapshot)
