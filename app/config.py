from __future__ import annotations

import asyncio
import json
import os
import secrets
import shutil
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = APP_ROOT / "data"
LOGS_DIR = DATA_DIR / "logs"
PROFILES_DIR = DATA_DIR / "profiles"
CONFIG_PATH = DATA_DIR / "config.json"
STATE_PATH = DATA_DIR / "state.json"

for _d in (DATA_DIR, LOGS_DIR, PROFILES_DIR):
    _d.mkdir(parents=True, exist_ok=True)


def now_ts() -> float:
    return time.time()


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def default_colab_exe() -> str:
    candidates = [
        shutil.which("colab"),
        str(Path.home() / ".local" / "bin" / "colab.exe"),
        str(Path.home() / ".local" / "bin" / "colab"),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return str(Path.home() / ".local" / "bin" / "colab.exe")


def default_gacha_targets() -> List[Dict[str, Any]]:
    return [
        {"id": "G4", "tier": "G4", "label": "G4 (RTX PRO 6000 96GB)", "high_mem": False, "enabled": True},
        {"id": "H100", "tier": "H100", "label": "H100 (80GB HBM3)", "high_mem": False, "enabled": True},
        {"id": "A100-HM", "tier": "A100", "label": "A100 High-RAM (80GB/40GB)", "high_mem": True, "enabled": True},
        {"id": "A100", "tier": "A100", "label": "A100 标准内存", "high_mem": False, "enabled": False},
        {"id": "L4", "tier": "L4", "label": "L4 (24GB 省钱打工卡)", "high_mem": False, "enabled": False},
        {"id": "T4", "tier": "T4", "label": "T4 (16GB 基础卡)", "high_mem": False, "enabled": False},
    ]


def default_config_dict() -> Dict[str, Any]:
    return {
        "ui_port": 18765,
        "colab_exe": default_colab_exe(),
        "active_account_id": "default",
        "minimize_to_tray": True,
        "usage_poll_seconds": 90,
        "accounts": [
            {
                "id": "default",
                "name": "默认主账号",
                "email": "",
                "tier_tag": "Ultra 20x",
                "auth_mode": "oauth2",
                "config_path": "",
                "adc_credentials_path": "",
                "use_public_api": False,
                "notes": "复用本机现有 colab CLI 登录凭证",
            }
        ],
        "gacha": {
            "account_id": "default",
            "account_ids": ["default"],
            "session_name": "gpu-studio",
            "targets": default_gacha_targets(),
            "interval_minutes": 8,
            "req_timeout_seconds": 60,
            "auto_stop_unconfirmed_minutes": 15,
            "auto_open_browser": False,
            "auto_enable_keepalive": True,
            "keepalive_interval_minutes": 12,
            "auto_deploy_preset": "",
            "dc_continent_filter": "ANY",
            "webhook_url": "",
            "sound_alert": True,
        },
        "proxy": {
            "mode": "system",
            "auto_start_resin": True,
            "resin_host": "127.0.0.1",
            "resin_port": 2260,
            "resin_admin_token": secrets.token_hex(24),
            "resin_proxy_token": secrets.token_hex(24),
            "selected_regions": ["US"],
            "apply_to_all_traffic": False,
            "custom_proxies": [],
            "account_bindings": {},
        },
        "gateway": {
            "enabled": True,
            "host": "127.0.0.1",
            "port": 8888,
            "api_key": f"sk-local-{secrets.token_hex(24)}",
            "strategy": "sticky_least_busy",
            "default_model": "Qwen4-35B-A3B-Uncensored",
        },
        "deploy_defaults": {
            "qwen4_mode": "balanced_antiloop",
            "qwen4_ctx_80g": 524288,
            "qwen4_ctx_96g": 524288,
            "qwen4_slots_80g": 2,
            "qwen4_slots_96g": 4,
            "qwen4_api_key": "",
            "custom_script": "#!/usr/bin/env bash\nset -e\nnvidia-smi\necho 'Custom script finished!'\n",
        },
    }


def default_state_dict() -> Dict[str, Any]:
    return {
        "sessions_meta": {},  # key: f"{account_id}:{session_name}" -> dict
        "keepalive_map": {},  # key: f"{account_id}:{session_name}" -> dict
        "upstreams": [],      # list of gateway upstream dicts
        "usage_cache": {},    # account_id -> usage dict
    }


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class EventBus:
    """Thread-safe ring buffer + asyncio SSE broadcaster for logs and state changes."""

    def __init__(self, maxlen: int = 800) -> None:
        self._lock = threading.Lock()
        self._logs: Deque[Dict[str, Any]] = deque(maxlen=maxlen)
        self._seq = 0
        self._subscribers: List[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []
        self._log_file = LOGS_DIR / "studio.log"

    def emit(self, category: str, message: str, level: str = "info", extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            entry = {
                "id": self._seq,
                "ts": now_str(),
                "epoch": now_ts(),
                "category": category,
                "level": level,
                "message": message,
                "extra": extra or {},
            }
            self._logs.append(entry)
            subs = list(self._subscribers)
        try:
            with open(self._log_file, "a", encoding="utf-8") as f:
                f.write(f"[{entry['ts']}] [{level.upper()}] [{category}] {message}\n")
        except Exception:
            pass
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(self._safe_put, q, {"type": "log", "data": entry})
            except Exception:
                pass
        return entry

    def notify(self, event_type: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers)
        msg = {"type": event_type, "data": payload, "ts": now_str()}
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(self._safe_put, q, msg)
            except Exception:
                pass

    @staticmethod
    def _safe_put(q: asyncio.Queue, item: Any) -> None:
        try:
            if q.full():
                try:
                    q.get_nowait()
                except Exception:
                    pass
            q.put_nowait(item)
        except Exception:
            pass

    def recent_logs(self, limit: int = 200, category: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._logs)
        if category and category != "all":
            items = [x for x in items if x["category"] == category]
        return items[-limit:]

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=300)
        with self._lock:
            self._subscribers.append((loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers = [(lp, qq) for lp, qq in self._subscribers if qq is not q]


class AppStore:
    """Thread-safe persistent storage for config and runtime state."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.config: Dict[str, Any] = self._load_json(CONFIG_PATH, default_config_dict())
        self.state: Dict[str, Any] = self._load_json(STATE_PATH, default_state_dict())
        self.save_config()
        self.save_state()

    @staticmethod
    def _load_json(path: Path, defaults: Dict[str, Any]) -> Dict[str, Any]:
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return _deep_merge(defaults, raw)
            except Exception:
                pass
        return json.loads(json.dumps(defaults))

    @staticmethod
    def _atomic_write(path: Path, data: Dict[str, Any]) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)

    def save_config(self) -> None:
        with self._lock:
            self._atomic_write(CONFIG_PATH, self.config)

    def save_state(self) -> None:
        with self._lock:
            self._atomic_write(STATE_PATH, self.state)

    def get_config(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self.config))

    def update_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.config = _deep_merge(self.config, patch)
            self.save_config()
            return json.loads(json.dumps(self.config))

    def get_account(self, account_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            aid = account_id or self.config.get("active_account_id", "default")
            for acc in self.config.get("accounts", []):
                if acc["id"] == aid:
                    return dict(acc)
            return dict(self.config["accounts"][0])

    def list_accounts(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(a) for a in self.config.get("accounts", [])]

    def upsert_account(self, acc: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            accounts = self.config.setdefault("accounts", [])
            for idx, existing in enumerate(accounts):
                if existing["id"] == acc["id"]:
                    accounts[idx] = {**existing, **acc}
                    self.save_config()
                    return dict(accounts[idx])
            accounts.append(acc)
            self.save_config()
            return dict(acc)

    def delete_account(self, account_id: str) -> bool:
        if account_id == "default":
            return False
        with self._lock:
            accounts = self.config.get("accounts", [])
            new_accounts = [a for a in accounts if a["id"] != account_id]
            if len(new_accounts) == len(accounts):
                return False
            self.config["accounts"] = new_accounts
            if self.config.get("active_account_id") == account_id:
                self.config["active_account_id"] = "default"
            self.save_config()
            return True

    # ---- Runtime state helpers ----
    def session_key(self, account_id: str, session_name: str) -> str:
        return f"{account_id}:{session_name}"

    def get_session_meta(self, account_id: str, session_name: str) -> Dict[str, Any]:
        with self._lock:
            return dict(self.state.setdefault("sessions_meta", {}).get(self.session_key(account_id, session_name), {}))

    def update_session_meta(self, account_id: str, session_name: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            k = self.session_key(account_id, session_name)
            cur = self.state.setdefault("sessions_meta", {}).get(k, {})
            if patch.get("endpoint") and cur.get("endpoint") and patch["endpoint"] != cur["endpoint"]:
                # A reused session name doesn't identify the VM or its tunnel.
                cur = {"previous_gpu": cur.get("hardware") or cur.get("gpu_name")}
                uid = f"sess-{account_id}-{session_name}"
                self.state["upstreams"] = [u for u in self.state.get("upstreams", []) if u.get("id") != uid]
            cur.update(patch)
            self.state["sessions_meta"][k] = cur
            self.save_state()
            return dict(cur)

    def delete_session_meta(self, account_id: str, session_name: str) -> None:
        with self._lock:
            k = self.session_key(account_id, session_name)
            self.state.setdefault("sessions_meta", {}).pop(k, None)
            self.state.setdefault("keepalive_map", {}).pop(k, None)
            self.save_state()

    def get_keepalive_map(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return json.loads(json.dumps(self.state.setdefault("keepalive_map", {})))

    def set_keepalive(self, account_id: str, session_name: str, cfg: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            k = self.session_key(account_id, session_name)
            cur = self.state.setdefault("keepalive_map", {}).get(k, {})
            cur.update(cfg)
            cur["account_id"] = account_id
            cur["session_name"] = session_name
            self.state["keepalive_map"][k] = cur
            self.save_state()
            return dict(cur)

    def get_upstreams(self) -> List[Dict[str, Any]]:
        with self._lock:
            return json.loads(json.dumps(self.state.setdefault("upstreams", [])))

    def set_upstreams(self, upstreams: List[Dict[str, Any]]) -> None:
        with self._lock:
            self.state["upstreams"] = upstreams
            self.save_state()

    def upsert_upstream(self, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        with self._lock:
            ups = self.state.setdefault("upstreams", [])
            for idx, u in enumerate(ups):
                if u.get("id") == item.get("id"):
                    ups[idx] = {**u, **item}
                    self.save_state()
                    return json.loads(json.dumps(ups))
            ups.append(item)
            self.save_state()
            return json.loads(json.dumps(ups))

    def remove_upstream(self, upstream_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            ups = [u for u in self.state.setdefault("upstreams", []) if u.get("id") != upstream_id]
            self.state["upstreams"] = ups
            self.save_state()
            return json.loads(json.dumps(ups))

    def set_usage_cache(self, account_id: str, data: Dict[str, Any]) -> None:
        with self._lock:
            self.state.setdefault("usage_cache", {})[account_id] = data
            self.save_state()

    def get_usage_cache(self, account_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            if account_id:
                return dict(self.state.setdefault("usage_cache", {}).get(account_id, {}))
            return json.loads(json.dumps(self.state.setdefault("usage_cache", {})))
