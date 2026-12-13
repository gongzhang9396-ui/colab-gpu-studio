from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Callable, Dict, Optional

from .colab_runner import ColabRunner
from .config import AppStore, EventBus, now_str, now_ts
from .gacha_engine import play_alert_sound, send_webhook
from .session_manager import SessionManager

KEEPALIVE_REMOTE_PY = r"""
import json, os, re, subprocess, time, urllib.request

ep_path = None
for p in ("/content/qwen4_studio/endpoint_info.json", "/content/colab_studio/endpoint_info.json"):
    if os.path.exists(p):
        ep_path = p
        break

ep = json.load(open(ep_path)) if ep_path else {}
auto_heal = __AUTO_HEAL__
service_port = int(ep.get("port", 8000))
service_type = ep.get("service_type", "llama_server" if ep_path and "qwen4" in ep_path else "generic")
tunnel_url = ep.get("tunnel_url", "")
tunnel_changed = False
service_ok = False
cf_alive = False

if ep_path:
    # 1. Check service port health
    health_path = "/health" if service_type == "llama_server" else "/"
    service_ok = False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{service_port}{health_path}", timeout=5) as r:
            service_ok = (200 <= r.status < 500)
    except Exception:
        service_ok = False

    if not service_ok and auto_heal and ep.get("restart_cmd"):
        print("[KEEPALIVE_WARN] service unhealthy, running auto-heal restart_cmd...")
        subprocess.run(["bash", "-lc", ep["restart_cmd"]], check=False)
        for _ in range(30):
            time.sleep(2)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{service_port}{health_path}", timeout=3) as r:
                    if 200 <= r.status < 500:
                        service_ok = True
                        break
            except Exception:
                pass

    # 2. Check cloudflared tunnel
    cf_bin = ep.get("cloudflared_bin", "/content/qwen4_studio/cloudflared")
    cf_log = ep.get("cloudflared_log", "/content/qwen4_studio/logs/cloudflared.log")
    cf_alive = (subprocess.run(["pgrep", "-f", "cloudflared"], capture_output=True).returncode == 0)
    if not cf_alive and auto_heal and os.path.exists(cf_bin):
        print("[KEEPALIVE_WARN] cloudflared exited, restarting quick tunnel...")
        os.makedirs(os.path.dirname(cf_log), exist_ok=True)
        logf = open(cf_log, "w")
        cmd = [cf_bin, "tunnel", "--protocol", "http2", "--url", f"http://127.0.0.1:{service_port}", "--no-autoupdate"]
        if ep.get("engine") == "basalt":
            cmd.extend(["--http-host-header", "127.0.0.1"])
        subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(25):
            time.sleep(1)
            txt = open(cf_log, errors="replace").read()
            m = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", txt)
            if m:
                new_url = m.group(0)
                if new_url != tunnel_url:
                    tunnel_url = new_url
                    tunnel_changed = True
                    ep["tunnel_url"] = tunnel_url
                    if service_type == "llama_server":
                        ep["openai_base_url"] = tunnel_url + "/v1"
                    json.dump(ep, open(ep_path, "w"), indent=2)
                cf_alive = True
                break

# 3. Real GPU/VM telemetry touch (keeps Jupyter kernel alive)
res = {
    "service_ok": service_ok,
    "cf_alive": cf_alive,
    "tunnel_url": tunnel_url,
    "tunnel_changed": tunnel_changed,
    "api_key": ep.get("api_key", ""),
    "model_alias": ep.get("model_alias", ""),
    "service_type": service_type,
}
try:
    gpu_raw = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits"],
        text=True, timeout=10
    ).strip().splitlines()[0]
    parts = [p.strip() for p in gpu_raw.split(",")]
    res["gpu_name"] = parts[0]
    res["vram_used_mb"] = int(float(parts[1]))
    res["vram_total_mb"] = int(float(parts[2]))
    res["gpu_util_pct"] = int(float(parts[3]))
    res["gpu_temp_c"] = int(float(parts[4])) if len(parts) > 4 and parts[4].isdigit() else None
except Exception as e:
    res["gpu_error"] = str(e)

try:
    with open("/proc/uptime") as f:
        res["vm_uptime_sec"] = float(f.read().split()[0])
except Exception:
    pass

print("KEEPALIVE_JSON:" + json.dumps(res))
"""


class KeepaliveEngine:
    """Background per-session keepalive scheduler with 2-attempt retry, tunnel auto-sync & death detection."""

    def __init__(
        self,
        store: AppStore,
        runner: ColabRunner,
        sessions: SessionManager,
        bus: EventBus,
        on_tunnel_changed: Optional[Callable[[str, str, str, str, str], None]] = None,
        on_alert: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.sessions = sessions
        self.bus = bus
        self.on_tunnel_changed = on_tunnel_changed
        self.on_alert = on_alert

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._in_flight: set[str] = set()
        self._lock = threading.RLock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._scheduler_loop, daemon=True, name="keepalive-scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def configure(
        self,
        account_id: str,
        session_name: str,
        enabled: bool,
        interval_minutes: int = 12,
        auto_heal: bool = True,
    ) -> Dict[str, Any]:
        interval = max(3, min(45, int(interval_minutes)))
        cfg = self.store.set_keepalive(
            account_id,
            session_name,
            {
                "enabled": enabled,
                "interval_minutes": interval,
                "auto_heal": auto_heal,
                "next_run_epoch": now_ts() + interval * 60 if enabled else 0,
            },
        )
        state_word = f"已开启（每 {interval} 分钟）" if enabled else "已关闭"
        self.bus.emit("keepalive", f"会话 [{session_name}] 自动保活{state_word}。")
        self.sessions.list_sessions(account_id, force=False)
        return cfg

    def trigger_now(self, account_id: str, session_name: str) -> Dict[str, Any]:
        return self._run_heartbeat(account_id, session_name)

    def _scheduler_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if self.runner.is_login_in_progress():
                    self._stop_event.wait(timeout=3)
                    continue
                now = now_ts()
                ka_map = self.store.get_keepalive_map()
                for key, cfg in ka_map.items():
                    if not cfg.get("enabled"):
                        continue
                    next_epoch = float(cfg.get("next_run_epoch", 0))
                    if now >= next_epoch:
                        with self._lock:
                            if key in self._in_flight:
                                continue
                            self._in_flight.add(key)
                        threading.Thread(
                            target=self._run_heartbeat_guarded,
                            args=(key, cfg["account_id"], cfg["session_name"]),
                            daemon=True,
                        ).start()
            except Exception as exc:
                self.bus.emit("keepalive", f"保活调度器异常: {exc}", level="error")
            self._stop_event.wait(timeout=10)

    def _run_heartbeat_guarded(self, key: str, account_id: str, session_name: str) -> None:
        try:
            self._run_heartbeat(account_id, session_name)
        finally:
            with self._lock:
                self._in_flight.discard(key)

    def _run_heartbeat(self, account_id: str, session_name: str) -> Dict[str, Any]:
        machine = self.store.get_session_meta(account_id, session_name).get("endpoint")
        ka_map = self.store.get_keepalive_map()
        key = self.store.session_key(account_id, session_name)
        cfg = ka_map.get(key, {"interval_minutes": 12, "auto_heal": True, "count": 0})
        interval = max(3, int(cfg.get("interval_minutes", 12)))
        auto_heal = bool(cfg.get("auto_heal", True))
        script = KEEPALIVE_REMOTE_PY.replace("__AUTO_HEAL__", "True" if auto_heal else "False")

        last_err = ""
        for attempt in (1, 2):
            res = self.runner.exec_python(session_name, script, account_id=account_id, exec_timeout_sec=45, hard_timeout_sec=60)
            if res.exit_code == 0 and "KEEPALIVE_JSON:" in res.stdout:
                data: Dict[str, Any] = {}
                for line in res.stdout.splitlines():
                    if "KEEPALIVE_JSON:" in line:
                        try:
                            data = json.loads(line.split("KEEPALIVE_JSON:", 1)[1].strip())
                        except Exception:
                            pass
                        break

                if machine != self.store.get_session_meta(account_id, session_name).get("endpoint"):
                    return {"ok": False, "error": "会话对应的机器已变化，忽略旧心跳"}
                count = int(cfg.get("count", 0)) + 1
                self.store.set_keepalive(
                    account_id,
                    session_name,
                    {
                        "count": count,
                        "fail_streak": 0,
                        "last_ok_at": now_str(),
                        "last_status": "OK",
                        "next_run_epoch": now_ts() + interval * 60,
                    },
                )
                patch: Dict[str, Any] = {
                    "last_probe_at": now_str(),
                    "last_probe_epoch": now_ts(),
                    "llama_ok": data.get("service_ok", False),
                    "cf_alive": data.get("cf_alive", False),
                }
                for k in ("gpu_name", "vram_used_mb", "vram_total_mb", "gpu_util_pct", "gpu_temp_c", "vm_uptime_sec", "tunnel_url", "api_key", "model_alias", "service_type"):
                    if data.get(k) is not None and data.get(k) != "":
                        patch[k] = data[k]
                if data.get("tunnel_url") and data.get("service_type") == "llama_server":
                    patch["openai_base_url"] = data["tunnel_url"] + "/v1"

                self.store.update_session_meta(account_id, session_name, patch)

                if data.get("tunnel_changed") and data.get("tunnel_url"):
                    self.bus.emit(
                        "keepalive",
                        f"🔄 [{session_name}] Cloudflare 隧道已自愈并更新地址: {data['tunnel_url']}（已同步至本地网关）",
                        level="warn",
                    )
                    if self.on_tunnel_changed:
                        self.on_tunnel_changed(
                            account_id,
                            session_name,
                            data["tunnel_url"],
                            data.get("api_key", ""),
                            data.get("model_alias", ""),
                        )

                self.bus.emit(
                    "keepalive",
                    f"[KEEPALIVE_OK #{count}] {session_name} | 显存 {data.get('vram_used_mb', '?')}/{data.get('vram_total_mb', '?')} MiB | GPU {data.get('gpu_util_pct', '?')}% | 服务={data.get('service_ok')} | 隧道={data.get('cf_alive')}",
                )
                self.sessions.publish_sessions(account_id)
                return {"ok": True, "count": count, "data": data}

            lines = [ln.strip() for ln in res.combined.splitlines() if ln.strip() and not ln.strip().startswith(("┌", "│", "└"))]
            last_err = (lines[-1] if lines else res.combined.replace("\n", " | "))[:180]
            if attempt == 1:
                self.bus.emit("keepalive", f"[{session_name}] 第 1 次心跳握手抖动，5 秒后自动重试 ({last_err})", level="warn")
                time.sleep(5)

        # Both attempts failed: check if session actually died (e.g. 24h Colab hard cap)
        active = self.sessions.list_sessions(account_id, force=True)
        still_alive = any(s["name"] == session_name for s in active)
        if not still_alive:
            usage = self.sessions.get_usage(account_id, force=True)
            self.store.set_keepalive(
                account_id,
                session_name,
                {"enabled": False, "last_status": "SESSION_GONE", "next_run_epoch": 0},
            )
            title = f"⚠️ Colab 会话 [{session_name}] 已断开/被回收"
            body = f"已自动关闭保活。当前计费速率: {usage.get('usage_rate', '?')} CU/hr，剩余余额: {usage.get('balance', '?')} CU。"
            self.bus.emit("keepalive", f"{title} — {body}", level="error")
            threading.Thread(target=play_alert_sound, daemon=True).start()
            if self.on_alert:
                self.on_alert(title, body)
            hook = self.store.get_config().get("gacha", {}).get("webhook_url", "")
            if hook:
                threading.Thread(target=send_webhook, args=(hook, title, body, self.bus), daemon=True).start()
            return {"ok": False, "gone": True, "error": last_err}

        fail_streak = int(cfg.get("fail_streak", 0)) + 1
        self.store.set_keepalive(
            account_id,
            session_name,
            {
                "fail_streak": fail_streak,
                "last_status": f"WARN (连续失败 {fail_streak} 次)",
                "next_run_epoch": now_ts() + min(interval, 5) * 60,
            },
        )
        self.bus.emit("keepalive", f"[{session_name}] 心跳异常（会话仍存在，连续失败 {fail_streak} 次）: {last_err}", level="error")
        return {"ok": False, "gone": False, "error": last_err}
