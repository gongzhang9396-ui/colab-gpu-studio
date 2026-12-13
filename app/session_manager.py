from __future__ import annotations

import json
import re
import threading
import time
import webbrowser
from typing import Any, Dict, List, Optional

from .colab_runner import ColabRunner
from .config import AppStore, EventBus, now_str, now_ts
from .datacenter import decode_datacenter

SESSION_LINE_RE = re.compile(
    r"^\[(?P<name>[^\]]+)\]\s+(?P<endpoint>\S+)\s*\|\s*Hardware:\s*(?P<hardware>[^|]+?)\s*\|\s*Shape:\s*(?P<shape>[^|]+?)\s*\|\s*Variant:\s*(?P<variant>[^|]+?)(?:\s*\|\s*Status:\s*(?P<status>.+))?$"
)
BALANCE_RE = re.compile(r"Current balance:\s*([0-9]+(?:\.[0-9]+)?)\s*compute units", re.I)
RATE_RE = re.compile(r"Usage rate:\s*([0-9]+(?:\.[0-9]+)?)\s*/hr", re.I)
ACTIVE_RE = re.compile(r"Active assignments:\s*(\d+)", re.I)

COLAB_HARD_LIMIT_SECONDS = 24 * 3600

PROBE_PY = r"""
import json, os, subprocess, time, urllib.request

out = {}
try:
    gpu_raw = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
        text=True, timeout=10
    ).strip().splitlines()[0]
    parts = [p.strip() for p in gpu_raw.split(",")]
    out["gpu_name"] = parts[0]
    out["vram_used_mb"] = int(float(parts[1]))
    out["vram_total_mb"] = int(float(parts[2]))
    out["gpu_util_pct"] = int(float(parts[3]))
    out["gpu_temp_c"] = int(float(parts[4])) if len(parts) > 4 and parts[4].isdigit() else None
except Exception as e:
    out["gpu_error"] = str(e)

try:
    with open("/proc/uptime") as f:
        out["vm_uptime_sec"] = float(f.read().split()[0])
except Exception:
    pass

try:
    meminfo = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            meminfo[k.strip()] = int(v.strip().split()[0])
    total_gb = round(meminfo.get("MemTotal", 0) / 1024 / 1024, 1)
    avail_gb = round(meminfo.get("MemAvailable", 0) / 1024 / 1024, 1)
    out["ram_total_gb"] = total_gb
    out["ram_used_gb"] = round(max(0.0, total_gb - avail_gb), 1)
except Exception:
    pass

try:
    st = os.statvfs("/content")
    out["disk_total_gb"] = round(st.f_blocks * st.f_frsize / (1024**3), 1)
    out["disk_free_gb"] = round(st.f_bavail * st.f_frsize / (1024**3), 1)
except Exception:
    pass

for ep_path in ("/content/qwen4_studio/endpoint_info.json", "/content/colab_studio/endpoint_info.json"):
    if os.path.exists(ep_path):
        try:
            out["endpoint_info"] = json.load(open(ep_path))
            break
        except Exception:
            pass

try:
    with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=3) as r:
        out["llama_ok"] = (r.status == 200)
except Exception:
    out["llama_ok"] = False

if out.get("llama_ok"):
    try:
        ep_key = (out.get("endpoint_info") or {}).get("api_key", "")
        preq = urllib.request.Request(
            "http://127.0.0.1:8000/props",
            headers={"Authorization": f"Bearer {ep_key}"} if ep_key else {},
        )
        with urllib.request.urlopen(preq, timeout=3) as pr:
            if pr.status == 200:
                props = json.loads(pr.read().decode())
                n_ctx = (props.get("default_generation_settings") or {}).get("n_ctx")
                if n_ctx:
                    out["ctx_size"] = int(n_ctx)
                if props.get("total_slots"):
                    out["slots"] = int(props["total_slots"])
                mods = props.get("modalities") or {}
                if "vision" in mods:
                    out["vision"] = bool(mods["vision"])
                if props.get("model_alias"):
                    out["live_model_alias"] = str(props["model_alias"])
    except Exception:
        pass

try:
    out["cf_alive"] = (subprocess.run(["pgrep", "-f", "cloudflared"], capture_output=True).returncode == 0)
except Exception:
    out["cf_alive"] = False

# Detect exact GCP Zone & VM egress geo
try:
    req = urllib.request.Request(
        "http://metadata.google.internal/computeMetadata/v1/instance/zone",
        headers={"Metadata-Flavor": "Google"},
    )
    with urllib.request.urlopen(req, timeout=2) as r:
        out["gcp_zone"] = r.read().decode().strip().split("/")[-1]
except Exception:
    pass

try:
    with urllib.request.urlopen("https://ipinfo.io/json", timeout=4) as r:
        geo = json.loads(r.read().decode())
        out["dc_ip"] = geo.get("ip", "")
        out["dc_country"] = geo.get("country", "")
        out["dc_city"] = geo.get("city", "")
except Exception:
    pass

print("STUDIO_PROBE_JSON:" + json.dumps(out))
"""


def test_real_gpu_matches(expected_tier: str, real_gpu: str) -> bool:
    u = (real_gpu or "").upper()
    tier = (expected_tier or "").upper()
    if tier == "G4":
        return any(k in u for k in ("RTX PRO 6000", "BLACKWELL", "G4")) or bool(re.search(r"9[5-9]\d{3}", u))
    if tier == "H100":
        return "H100" in u
    if tier == "A100":
        return "A100" in u
    if tier == "L4":
        return "L4" in u
    if tier == "T4":
        return "T4" in u
    return True


class SessionManager:
    """Manages active Colab sessions, CU billing/usage, GPU telemetry, and lifecycle timers."""

    def __init__(self, store: AppStore, runner: ColabRunner, bus: EventBus) -> None:
        self.store = store
        self.runner = runner
        self.bus = bus
        self._lock = threading.RLock()
        self._sessions_cache: Dict[str, List[Dict[str, Any]]] = {}  # account_id -> sessions list
        self._last_refresh: Dict[str, float] = {}
        self._gateway_sync_cb = None

    def set_gateway_sync_callback(self, cb) -> None:
        self._gateway_sync_cb = cb

    def get_usage(self, account_id: Optional[str] = None, force: bool = True) -> Dict[str, Any]:
        acc = self.store.get_account(account_id)
        aid = acc["id"]
        cached = self.store.get_usage_cache(aid)
        if not force and cached:
            return cached

        res = self.runner.run(["usage"], account_id=aid, hard_timeout_sec=25, req_timeout_sec=20)
        text = res.combined
        if res.exit_code != 0:
            err_data = {
                **cached,
                "account_id": aid,
                "ok": False,
                "error": text[:300] or f"Exit {res.exit_code}",
                "updated_at": now_str(),
                "updated_epoch": now_ts(),
            }
            return err_data

        bal_m = BALANCE_RE.search(text)
        rate_m = RATE_RE.search(text)
        act_m = ACTIVE_RE.search(text)
        balance = float(bal_m.group(1)) if bal_m else cached.get("balance", 0.0)
        rate = float(rate_m.group(1)) if rate_m else 0.0
        active_count = int(act_m.group(1)) if act_m else 0
        est_hours = round(balance / rate, 1) if rate > 0.01 else None

        data = {
            "account_id": aid,
            "ok": True,
            "balance": balance,
            "usage_rate": rate,
            "active_assignments": active_count,
            "estimated_hours_left": est_hours,
            "raw": text,
            "updated_at": now_str(),
            "updated_epoch": now_ts(),
        }
        self.store.set_usage_cache(aid, data)
        self.bus.notify("usage_updated", data)
        return data

    def list_sessions(self, account_id: Optional[str] = None, force: bool = True) -> List[Dict[str, Any]]:
        acc = self.store.get_account(account_id)
        aid = acc["id"]
        if not force:
            with self._lock:
                return self._enrich_sessions(aid, self._sessions_cache.get(aid, []))

        res = self.runner.run(["sessions"], account_id=aid, hard_timeout_sec=25, req_timeout_sec=20)
        parsed: List[Dict[str, Any]] = []
        if res.exit_code == 0:
            for line in res.combined.splitlines():
                line = line.strip()
                m = SESSION_LINE_RE.match(line)
                if m:
                    name = m.group("name").strip()
                    endpoint = m.group("endpoint").strip()
                    hardware = m.group("hardware").strip()
                    shape = m.group("shape").strip()
                    variant = m.group("variant").strip()
                    status = (m.group("status") or "ACTIVE").strip()

                    meta = self.store.get_session_meta(aid, name)
                    if not meta.get("created_epoch") or meta.get("endpoint") != endpoint:
                        changed_vm = bool(meta.get("endpoint") and meta["endpoint"] != endpoint)
                        self.store.update_session_meta(
                            aid,
                            name,
                            {
                                "endpoint": endpoint,
                                "hardware": hardware,
                                "shape": shape,
                                "variant": variant,
                                "created_epoch": now_ts(),
                                "created_at": now_str(),
                            },
                        )
                        if changed_vm and self._gateway_sync_cb:
                            self._gateway_sync_cb()
                    parsed.append(
                        {
                            "account_id": aid,
                            "account_name": acc.get("name", aid),
                            "name": name,
                            "endpoint": endpoint,
                            "hardware": hardware,
                            "shape": shape,
                            "variant": variant,
                            "status": status,
                            "is_orphan": (name == "?"),
                        }
                    )
            with self._lock:
                self._sessions_cache[aid] = parsed
                self._last_refresh[aid] = now_ts()
        else:
            self.bus.emit("session", f"[{acc.get('name', aid)}] 刷新会话列表失败: {res.combined[:200]}", level="warn")
            with self._lock:
                parsed = list(self._sessions_cache.get(aid, []))

        enriched = self._enrich_sessions(aid, parsed)
        self.bus.notify("sessions_updated", {"account_id": aid, "sessions": enriched})
        return enriched

    def list_all_accounts_sessions(self, force: bool = False) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for acc in self.store.list_accounts():
            aid = acc["id"]
            if force and not self.runner.has_saved_token(aid):
                continue
            result.extend(self.list_sessions(aid, force=force))
        return result

    def refresh_all_accounts(self) -> Dict[str, Any]:
        """Sequentially refresh sessions and CU usage across all authenticated accounts."""
        all_sessions: List[Dict[str, Any]] = []
        usage_map: Dict[str, Any] = {}
        for acc in self.store.list_accounts():
            aid = acc["id"]
            if not self.runner.has_saved_token(aid):
                continue
            if self.runner.is_login_in_progress():
                break
            sess = self.list_sessions(aid, force=True)
            usage = self.get_usage(aid, force=True)
            all_sessions.extend(sess)
            usage_map[aid] = usage
        summary = self.build_fleet_summary()
        self.bus.notify("fleet_updated", summary)
        return summary

    def build_fleet_summary(self) -> Dict[str, Any]:
        """Aggregate balances, burn rates, and active sessions across ALL configured accounts."""
        accounts = self.store.list_accounts()
        usage_cache = self.store.get_usage_cache()
        all_sessions = self.list_all_accounts_sessions(force=False)

        total_balance = 0.0
        total_rate = 0.0
        total_active = 0
        accounts_detail: List[Dict[str, Any]] = []

        for acc in accounts:
            aid = acc["id"]
            has_tok = self.runner.has_saved_token(aid)
            u = usage_cache.get(aid, {})
            acc_sessions = [s for s in all_sessions if s["account_id"] == aid]
            bal = float(u.get("balance", 0.0) or 0.0) if u.get("ok") else None
            rate = float(u.get("usage_rate", 0.0) or 0.0) if u.get("ok") else 0.0
            act = int(u.get("active_assignments", len(acc_sessions)) or 0) if u.get("ok") else len(acc_sessions)
            if bal is not None:
                total_balance += bal
            total_rate += rate
            total_active += max(act, len(acc_sessions))
            accounts_detail.append({
                **acc,
                "has_token": has_tok,
                "balance": bal,
                "usage_rate": rate,
                "active_assignments": max(act, len(acc_sessions)),
                "session_count": len(acc_sessions),
                "estimated_hours_left": u.get("estimated_hours_left"),
                "updated_at": u.get("updated_at", ""),
                "usage_ok": bool(u.get("ok", False)),
                "usage_error": u.get("error", "") if not u.get("ok", True) else "",
            })

        return {
            "total_balance": round(total_balance, 2),
            "total_usage_rate": round(total_rate, 2),
            "total_sessions": len(all_sessions),
            "total_active_assignments": total_active,
            "accounts_count": len(accounts_detail),
            "ready_accounts_count": sum(1 for a in accounts_detail if a["has_token"]),
            "accounts": accounts_detail,
            "all_sessions": all_sessions,
        }

    def _enrich_sessions(self, account_id: str, raw_sessions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        ka_map = self.store.get_keepalive_map()
        out: List[Dict[str, Any]] = []
        now = now_ts()
        for s in raw_sessions:
            name = s["name"]
            meta = self.store.get_session_meta(account_id, name)
            ka = ka_map.get(self.store.session_key(account_id, name), {})

            # Compute uptime & 24h hard-cap estimate
            vm_uptime = meta.get("vm_uptime_sec")
            probe_epoch = meta.get("last_probe_epoch", 0)
            if isinstance(vm_uptime, (int, float)) and probe_epoch > 0:
                uptime_sec = max(0.0, vm_uptime + (now - probe_epoch))
            elif meta.get("created_epoch"):
                uptime_sec = max(0.0, now - float(meta["created_epoch"]))
            else:
                uptime_sec = 0.0
            remaining_sec = max(0.0, COLAB_HARD_LIMIT_SECONDS - uptime_sec)

            dc = decode_datacenter(
                endpoint=s.get("endpoint", ""),
                gcp_zone=meta.get("gcp_zone", ""),
                ip_country=meta.get("dc_country", ""),
                ip_city=meta.get("dc_city", ""),
                ip_addr=meta.get("dc_ip", ""),
            )

            item = {
                **s,
                **dc,
                "gpu_name": meta.get("gpu_name") or s["hardware"],
                "vram_used_mb": meta.get("vram_used_mb"),
                "vram_total_mb": meta.get("vram_total_mb"),
                "gpu_util_pct": meta.get("gpu_util_pct"),
                "gpu_temp_c": meta.get("gpu_temp_c"),
                "ram_used_gb": meta.get("ram_used_gb"),
                "ram_total_gb": meta.get("ram_total_gb"),
                "disk_free_gb": meta.get("disk_free_gb"),
                "disk_total_gb": meta.get("disk_total_gb"),
                "llama_ok": meta.get("llama_ok", False),
                "cf_alive": meta.get("cf_alive", False),
                "tunnel_url": meta.get("tunnel_url", ""),
                "openai_base_url": meta.get("openai_base_url", ""),
                "api_key": meta.get("api_key", ""),
                "model_alias": meta.get("model_alias", ""),
                "ctx_size": meta.get("ctx_size"),
                "slots": meta.get("slots"),
                "vision": meta.get("vision"),
                "quant": meta.get("quant", ""),
                "engine": meta.get("engine"),
                "drafting": meta.get("drafting"),
                "deployment": meta.get("deployment"),
                "previous_gpu": meta.get("previous_gpu"),
                "service_type": meta.get("service_type", ""),
                "browser_url": meta.get("browser_url", ""),
                "last_probe_at": meta.get("last_probe_at", ""),
                "uptime_sec": int(uptime_sec),
                "remaining_24h_sec": int(remaining_sec),
                "uptime_pct_24h": round(min(100.0, uptime_sec / COLAB_HARD_LIMIT_SECONDS * 100.0), 1),
                "keepalive": {
                    "enabled": bool(ka.get("enabled", False)),
                    "interval_minutes": int(ka.get("interval_minutes", 12)),
                    "auto_heal": bool(ka.get("auto_heal", True)),
                    "count": int(ka.get("count", 0)),
                    "last_ok_at": ka.get("last_ok_at", ""),
                    "last_status": ka.get("last_status", ""),
                },
            }
            out.append(item)
        return out

    def probe_session(self, session_name: str, account_id: Optional[str] = None) -> Dict[str, Any]:
        acc = self.store.get_account(account_id)
        aid = acc["id"]
        machine = self.store.get_session_meta(aid, session_name).get("endpoint")
        res = self.runner.exec_python(session_name, PROBE_PY, account_id=aid, exec_timeout_sec=35, hard_timeout_sec=45)
        if res.exit_code != 0:
            self.bus.emit("session", f"探测 [{session_name}] 失败: {res.combined[:200]}", level="warn")
            return {"ok": False, "error": res.combined[:300]}

        data: Dict[str, Any] = {}
        for line in res.stdout.splitlines():
            if "STUDIO_PROBE_JSON:" in line:
                raw_json = line.split("STUDIO_PROBE_JSON:", 1)[1].strip()
                try:
                    data = json.loads(raw_json)
                except Exception:
                    pass
                break

        patch: Dict[str, Any] = {
            "last_probe_at": now_str(),
            "last_probe_epoch": now_ts(),
        }
        for k in (
            "gpu_name", "vram_used_mb", "vram_total_mb", "gpu_util_pct", "gpu_temp_c",
            "vm_uptime_sec", "ram_total_gb", "ram_used_gb", "disk_total_gb", "disk_free_gb",
            "llama_ok", "cf_alive", "gcp_zone", "dc_ip", "dc_country", "dc_city",
            "ctx_size", "slots", "vision",
        ):
            if k in data and data[k] is not None:
                patch[k] = data[k]

        ep = data.get("endpoint_info")
        if isinstance(ep, dict):
            for key in ("deployment", "engine", "drafting"):
                patch[key] = ep.get(key)
            if ep.get("tunnel_url"):
                patch["tunnel_url"] = ep["tunnel_url"]
            if ep.get("openai_base_url"):
                patch["openai_base_url"] = ep["openai_base_url"]
            if ep.get("api_key"):
                patch["api_key"] = ep["api_key"]
            if ep.get("model_alias"):
                patch["model_alias"] = ep["model_alias"]
            if ep.get("service_type"):
                patch["service_type"] = ep["service_type"]
            if ep.get("ctx_size") and "ctx_size" not in patch:
                patch["ctx_size"] = int(ep["ctx_size"])
            if ep.get("slots") and "slots" not in patch:
                patch["slots"] = int(ep["slots"])
            if ep.get("vision") is not None and "vision" not in patch:
                patch["vision"] = bool(ep["vision"])
            if ep.get("quant"):
                patch["quant"] = ep["quant"]
        if data.get("live_model_alias"):
            patch["model_alias"] = data["live_model_alias"]

        if machine != self.store.get_session_meta(aid, session_name).get("endpoint"):
            return {"ok": False, "error": "会话对应的机器已变化，请重新探测"}
        self.store.update_session_meta(aid, session_name, patch)
        # Sync updated ctx_size / vision / alias to matching gateway upstream if present
        if patch.get("service_type") == "llama_server" or patch.get("llama_ok"):
            ups = self.store.get_upstreams()
            changed = False
            for u in ups:
                if u.get("account_id") == aid and u.get("session_name") == session_name:
                    for fk in ("ctx_size", "slots", "vision", "quant", "model_alias"):
                        if fk in patch and patch[fk] is not None and u.get(fk) != patch[fk]:
                            u[fk] = patch[fk]
                            changed = True
            if changed:
                self.store.set_upstreams(ups)
                if self._gateway_sync_cb:
                    self._gateway_sync_cb()
        self.bus.emit(
            "session",
            f"探测 [{session_name}] 完成: {patch.get('gpu_name', '?')} | 显存 {patch.get('vram_used_mb', '?')}/{patch.get('vram_total_mb', '?')} MiB | GPU {patch.get('gpu_util_pct', '?')}%",
        )
        self.publish_sessions(aid)
        return {"ok": True, "data": patch}

    def publish_sessions(self, account_id: str) -> None:
        sessions = self.list_sessions(account_id, force=False)
        self.bus.notify("sessions_updated", {"account_id": account_id, "sessions": sessions})

    def get_browser_url(self, session_name: str, account_id: Optional[str] = None, open_browser: bool = False) -> Dict[str, Any]:
        acc = self.store.get_account(account_id)
        aid = acc["id"]
        res = self.runner.run(["url", "-s", session_name], account_id=aid, hard_timeout_sec=20, req_timeout_sec=15)
        if res.exit_code != 0:
            return {"ok": False, "error": res.combined[:200]}
        url = ""
        for line in res.stdout.splitlines():
            if line.strip().startswith("https://"):
                url = line.strip()
                break
        if url:
            self.store.update_session_meta(aid, session_name, {"browser_url": url})
            if open_browser:
                webbrowser.open(url)
        return {"ok": bool(url), "url": url, "raw": res.combined}

    def stop_session(self, session_name: str, account_id: Optional[str] = None) -> Dict[str, Any]:
        acc = self.store.get_account(account_id)
        aid = acc["id"]
        self.bus.emit("session", f"正在停止会话 [{session_name}] (账号: {acc.get('name', aid)})...")
        args = ["stop", "--all"] if session_name == "?" else ["stop", "-s", session_name]
        res = self.runner.run(args, account_id=aid, hard_timeout_sec=35, req_timeout_sec=30)
        self.store.delete_session_meta(aid, session_name)

        # Also remove any gateway upstream bound to this session
        ups = [u for u in self.store.get_upstreams() if not (u.get("account_id") == aid and u.get("session_name") == session_name)]
        self.store.set_upstreams(ups)
        if self._gateway_sync_cb:
            self._gateway_sync_cb()

        time.sleep(1.5)
        sessions = self.list_sessions(aid, force=True)
        usage = self.get_usage(aid, force=True)
        self.bus.emit(
            "session",
            f"已释放 [{session_name}] | 当前活跃会话: {len(sessions)} | 扣费速率: {usage.get('usage_rate', '?')} CU/hr",
            level="success",
        )
        self.bus.notify("fleet_updated", self.build_fleet_summary())
        return {"ok": res.exit_code == 0, "output": res.combined, "sessions": sessions, "usage": usage}

    def stop_all_sessions(self, account_id: Optional[str] = None, all_accounts: bool = False) -> Dict[str, Any]:
        accounts = self.store.list_accounts() if all_accounts else [self.store.get_account(account_id)]
        reports: List[Dict[str, Any]] = []
        for acc in accounts:
            aid = acc["id"]
            if all_accounts and not self.runner.has_saved_token(aid):
                continue
            self.bus.emit("session", f"执行紧急全部释放 (账号: {acc.get('name', aid)})...", level="warn")
            res = self.runner.run(["stop", "--all"], account_id=aid, hard_timeout_sec=40, req_timeout_sec=30)
            # Clear keepalive + metadata for this account
            for k in list(self.store.get_keepalive_map().keys()):
                if k.startswith(f"{aid}:"):
                    sess = k.split(":", 1)[1]
                    self.store.delete_session_meta(aid, sess)
            ups = [u for u in self.store.get_upstreams() if u.get("account_id") != aid]
            self.store.set_upstreams(ups)
            time.sleep(1.5)
            sessions = self.list_sessions(aid, force=True)
            usage = self.get_usage(aid, force=True)
            reports.append({"account_id": aid, "ok": res.exit_code == 0, "sessions": len(sessions), "usage": usage})
            self.bus.emit(
                "session",
                f"[{acc.get('name', aid)}] 全部释放完成！活跃数: {usage.get('active_assignments', 0)} | 费率: {usage.get('usage_rate', 0)} CU/hr | 余额: {usage.get('balance', '?')} CU",
                level="success",
            )
        if self._gateway_sync_cb:
            self._gateway_sync_cb()
        self.bus.notify("fleet_updated", self.build_fleet_summary())
        return {"ok": True, "reports": reports}

    def run_quick_command(self, session_name: str, code: str, mode: str = "bash", account_id: Optional[str] = None) -> Dict[str, Any]:
        acc = self.store.get_account(account_id)
        aid = acc["id"]
        if mode == "bash":
            py_code = (
                "import subprocess\n"
                f"r = subprocess.run({code!r}, shell=True, executable='/bin/bash', capture_output=True, text=True)\n"
                "if r.stdout: print(r.stdout, end='')\n"
                "if r.stderr: print(r.stderr, end='')\n"
                "print(f'\\n[EXIT={r.returncode}]')\n"
            )
        else:
            py_code = code
        res = self.runner.exec_python(session_name, py_code, account_id=aid, exec_timeout_sec=90, hard_timeout_sec=110)
        return {
            "ok": res.exit_code == 0,
            "exit_code": res.exit_code,
            "output": res.combined,
            "duration_sec": round(res.duration_sec, 2),
        }
