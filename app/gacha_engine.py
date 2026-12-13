from __future__ import annotations

import json
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from .colab_runner import ColabRunner
from .config import AppStore, EventBus, now_str, now_ts
from .datacenter import decode_datacenter, matches_continent_filter
from .resin_manager import ResinManager
from .session_manager import SessionManager, test_real_gpu_matches

CHECK_GPU_PY = r"""
import json, subprocess, urllib.request
gpu = subprocess.check_output(['nvidia-smi','--query-gpu=name,memory.total','--format=csv,noheader']).decode().strip()
zone = ""
try:
    req = urllib.request.Request("http://metadata.google.internal/computeMetadata/v1/instance/zone", headers={"Metadata-Flavor": "Google"})
    with urllib.request.urlopen(req, timeout=2) as r:
        zone = r.read().decode().strip().split("/")[-1]
except Exception:
    pass
print("CHK_JSON:" + json.dumps({"gpu": gpu, "zone": zone}))
"""


def play_alert_sound() -> None:
    try:
        import winsound

        for freq, dur in ((880, 180), (1175, 180), (1568, 360)):
            winsound.Beep(freq, dur)
    except Exception:
        pass


def send_webhook(webhook_url: str, title: str, body: str, bus: EventBus) -> None:
    url = (webhook_url or "").strip()
    if not url:
        return
    try:
        payload = {
            "title": title,
            "body": body,
            "text": f"{title}\n{body}",
            "msg_type": "text",
            "content": {"text": f"{title}\n{body}"},
            "markdown": {"title": title, "text": f"### {title}\n{body}"},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            bus.emit("gacha", f"Webhook 推送成功 (HTTP {r.status})")
    except Exception as exc:
        bus.emit("gacha", f"Webhook 推送失败: {exc}", level="warn")


class GachaEngine:
    """Gentle Colab GPU sniper/gacha engine with anti-downgrade check & auto-release safety net."""

    def __init__(
        self,
        store: AppStore,
        runner: ColabRunner,
        sessions: SessionManager,
        bus: EventBus,
        resin: Optional[ResinManager] = None,
        on_win_notify: Optional[Callable[[str, str], None]] = None,
        on_auto_deploy: Optional[Callable[[str, str, str], None]] = None,
        on_auto_keepalive: Optional[Callable[[str, str, int], None]] = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.sessions = sessions
        self.bus = bus
        self.resin = resin
        self.on_win_notify = on_win_notify
        self.on_auto_deploy = on_auto_deploy
        self.on_auto_keepalive = on_auto_keepalive

        self._lock = threading.RLock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._round = 0
        self._current_action = "空闲"
        self._next_run_epoch: Optional[float] = None
        self._last_attempt_at: str = ""
        self._last_result: str = ""
        self._history: List[Dict[str, Any]] = []

        # Pending confirmation after winning a GPU (prevents overnight accidental burn!)
        self._pending_win: Optional[Dict[str, Any]] = None
        self._confirm_timer_thread: Optional[threading.Thread] = None

    def status(self) -> Dict[str, Any]:
        with self._lock:
            now = now_ts()
            next_in = max(0, int(self._next_run_epoch - now)) if (self._running and self._next_run_epoch) else None
            pending = None
            if self._pending_win:
                pw = dict(self._pending_win)
                if pw.get("deadline_epoch"):
                    pw["remaining_sec"] = max(0, int(pw["deadline_epoch"] - now))
                pending = pw
            return {
                "running": self._running,
                "round": self._round,
                "current_action": self._current_action,
                "next_run_in_sec": next_in,
                "last_attempt_at": self._last_attempt_at,
                "last_result": self._last_result,
                "pending_win": pending,
                "history": list(self._history[-20:]),
            }

    def _broadcast(self) -> None:
        self.bus.notify("gacha_status", self.status())

    def start(self) -> Dict[str, Any]:
        with self._lock:
            if self._running:
                return {"ok": True, "message": "已在温和蹲卡中", "status": self.status()}
            cfg = self.store.get_config().get("gacha", {})
            enabled = [t for t in cfg.get("targets", []) if t.get("enabled")]
            if not enabled:
                return {"ok": False, "message": "请至少勾选一个目标显卡（如 G4 / H100 / A100 / L4）"}
            self._running = True
            self._stop_event.clear()
            self._round = 0
            self._current_action = "准备启动巡检..."
            self._thread = threading.Thread(target=self._loop, daemon=True, name="gacha-loop")
            self._thread.start()
        self.bus.emit("gacha", "已启动温和抽卡/蹲卡巡检引擎！", level="success")
        self._broadcast()
        return {"ok": True, "message": "已启动温和蹲卡", "status": self.status()}

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            self._running = False
            self._stop_event.set()
            self._next_run_epoch = None
            self._current_action = "已手动停止"
        self.bus.emit("gacha", "已停止抽卡巡检。", level="warn")
        self._broadcast()
        return {"ok": True, "status": self.status()}

    def probe_once_async(self) -> Dict[str, Any]:
        with self._lock:
            if self._running:
                return {"ok": False, "message": "定时蹲卡正在运行中，请先停止再手动单抽"}
            cfg = self.store.get_config().get("gacha", {})
            enabled = [t for t in cfg.get("targets", []) if t.get("enabled")]
            if not enabled:
                return {"ok": False, "message": "请至少勾选一个目标显卡"}
            self._running = True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_single_shot, daemon=True, name="gacha-once")
            self._thread.start()
        self._broadcast()
        return {"ok": True, "message": "已开始单次抽卡巡检"}

    def _run_single_shot(self) -> None:
        try:
            self._execute_one_round()
        finally:
            with self._lock:
                self._running = False
                self._next_run_epoch = None
                if not self._pending_win:
                    self._current_action = "单次抽卡完成"
            self._broadcast()

    def _loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                won = self._execute_one_round()
                if won or self._stop_event.is_set():
                    break
                cfg = self.store.get_config().get("gacha", {})
                interval_min = max(3, int(cfg.get("interval_minutes", 8)))
                wait_sec = interval_min * 60
                with self._lock:
                    self._next_run_epoch = now_ts() + wait_sec
                    self._current_action = f"休眠等待下一轮（每 {interval_min} 分钟温和巡检一次）"
                self._broadcast()
                self._stop_event.wait(timeout=wait_sec)
        finally:
            with self._lock:
                self._running = False
                self._next_run_epoch = None
                if self._current_action.startswith("休眠"):
                    self._current_action = "已停止"
            self._broadcast()

    def _resolve_proxy_exits(self, account_id: str) -> List[Dict[str, Optional[str]]]:
        """Return list of {label, proxy_url} exits strictly scoped to this account's binding (or global fallback)."""
        pcfg = self.store.get_config().get("proxy", {})
        mode = (pcfg.get("mode") or "system").lower()
        bindings = pcfg.get("account_bindings") or {}
        binding = bindings.get(account_id) or {}
        b_mode = (binding.get("mode") or "global").lower()

        if b_mode == "system":
            return [{"label": "系统默认(账号独立)", "proxy_url": None}]

        if mode == "resin" and self.resin and self.resin.is_running():
            plat_counts = {p.get("name", "").upper(): int(p.get("routable_node_count", 0) or 0) for p in self.resin.list_platforms()}

            # 1) Account pinned to exact curated nodes (dedicated Resin Platform ACC_<id>)
            if b_mode == "nodes" and binding.get("node_tags"):
                pname = self.resin.account_platform_name(account_id)
                cnt = plat_counts.get(pname.upper(), 0)
                if cnt == 0:
                    # Try re-syncing platform in case Resin just restarted
                    self.resin.sync_account_platform(account_id, binding)
                    plat_counts = {p.get("name", "").upper(): int(p.get("routable_node_count", 0) or 0) for p in self.resin.list_platforms()}
                    cnt = plat_counts.get(pname.upper(), 0)
                if cnt > 0:
                    return [{
                        "label": f"专属节点池({cnt}节点)",
                        "proxy_url": self.resin.build_proxy_url(pname, account_id),
                    }]
                self.bus.emit("gacha", f"账号 [{account_id}] 专属节点池当前 0 个健康节点，回退至该号备用地区或全局池。", level="warn")

            # 2) Account pinned to specific region(s) ONLY (never leaks to unselected global regions!)
            if b_mode == "regions" and binding.get("regions"):
                selected = binding.get("regions") or []
            else:
                selected = pcfg.get("selected_regions") or ["US"]

            exits: List[Dict[str, Optional[str]]] = []
            for reg in selected:
                rname = str(reg).strip()
                if not rname:
                    continue
                cnt = plat_counts.get(rname.upper(), 0)
                if plat_counts and cnt == 0:
                    continue
                exits.append({
                    "label": f"Resin·{rname}",
                    "proxy_url": self.resin.build_proxy_url(rname, account_id),
                })
            if exits:
                return exits
            self.bus.emit("gacha", f"Resin 选中大区 {selected} 暂无健康节点，本轮回退至系统默认出口（不会私自切到未选大区）。", level="warn")
            return [{"label": "系统默认", "proxy_url": None}]

        if mode == "custom":
            exits = []
            for item in pcfg.get("custom_proxies", []):
                if item.get("enabled", True) and item.get("url"):
                    exits.append({"label": item.get("name") or item["url"], "proxy_url": item["url"].strip()})
            if exits:
                return exits

        return [{"label": "系统默认", "proxy_url": None}]

    def _safe_stop_session(self, account_id: str, session_name: str) -> bool:
        """Stop a session with retry + direct-network fallback and verify exit code so ghost billing never happens."""
        for attempt in range(2):
            # On retry, bypass proxy in case proxy SSL blip caused the first stop failure
            proxy_override = "" if attempt == 1 else None
            res = self.runner.run(
                ["stop", "-s", session_name],
                account_id=account_id,
                hard_timeout_sec=35,
                req_timeout_sec=25,
                proxy_url=proxy_override,
            )
            if res.exit_code == 0:
                return True
            time.sleep(2.0)
        # Verify whether session is still listed
        active = self.sessions.list_sessions(account_id, force=True)
        still_alive = any(s.get("name") == session_name for s in active)
        if still_alive:
            self.bus.emit(
                "gacha",
                f"❌ 警告：自动释放 [{session_name}] 失败，该机器仍在运行计费！请立刻前往「会话与保活」核查或手动释放。",
                level="error",
            )
            return False
        return True

    def _pick_non_colliding_session_name(self, account_id: str, base_name: str) -> str:
        """Avoid overwriting or colliding with an already running session of the same name."""
        existing = {s.get("name") for s in self.sessions.list_sessions(account_id, force=False)}
        if base_name not in existing:
            return base_name
        for idx in range(2, 10):
            cand = f"{base_name}-{idx}"
            if cand not in existing:
                return cand
        return f"{base_name}-{int(now_ts()) % 1000}"

    def _execute_one_round(self) -> bool:
        if self.runner.is_login_in_progress():
            self.bus.emit("gacha", "检测到正在进行多账号 OAuth 登录，本轮抽卡顺延 5 秒...", level="warn")
            self._stop_event.wait(timeout=5)
            return False

        cfg = self.store.get_config().get("gacha", {})
        pool_ids = cfg.get("account_ids") or []
        if not isinstance(pool_ids, list) or not pool_ids:
            pool_ids = [cfg.get("account_id") or self.store.get_config().get("active_account_id", "default")]

        valid_accounts: List[Dict[str, Any]] = []
        all_accs = {a["id"]: a for a in self.store.list_accounts()}
        for aid in pool_ids:
            if aid in all_accs and self.runner.has_saved_token(aid):
                valid_accounts.append(all_accs[aid])
        if not valid_accounts:
            fallback_acc = self.store.get_account(cfg.get("account_id"))
            valid_accounts = [fallback_acc]

        session_name = (cfg.get("session_name") or "gpu-studio").strip()
        req_timeout = max(25, int(cfg.get("req_timeout_seconds", 60)))
        dc_filter = (cfg.get("dc_continent_filter") or "ANY").upper()
        targets = [t for t in cfg.get("targets", []) if t.get("enabled")]

        with self._lock:
            self._round += 1
            round_no = self._round
            self._last_attempt_at = now_str()
            self._next_run_epoch = None

        labels = " → ".join(t.get("label", t["tier"]) for t in targets)
        acc_names = ", ".join(a.get("name", a["id"]) for a in valid_accounts)
        sample_exits = ", ".join(e["label"] for e in self._resolve_proxy_exits(valid_accounts[0]["id"]))
        self.bus.emit(
            "gacha",
            f"第 #{round_no} 轮抽卡开始 | 账号池=[{acc_names}] | 出口=[{sample_exits}] | 机房筛选={dc_filter} | 目标: {labels}",
        )

        for acc in valid_accounts:
            account_id = acc["id"]
            account_name = acc.get("name", account_id)
            exits = self._resolve_proxy_exits(account_id)
            target_session_name = self._pick_non_colliding_session_name(account_id, session_name)
            if target_session_name != session_name:
                self.bus.emit("gacha", f"[{account_name}] 会话名 '{session_name}' 已在运行中，自动改用 '{target_session_name}' 防止冲突覆盖。", level="warn")

            for ex in exits:
                exit_label = ex["label"] or "系统默认"
                proxy_url = ex["proxy_url"]

                for t in targets:
                    if self._stop_event.is_set():
                        return False
                    if self.runner.is_login_in_progress():
                        self.bus.emit("gacha", "登录授权进行中，暂停本轮抽卡等待登录结束...", level="warn")
                        return False

                    tier = t["tier"]
                    label = t.get("label", tier)
                    high_mem = bool(t.get("high_mem", False))
                    cli = ["new", "--gpu", tier, "-s", target_session_name]
                    if high_mem and tier.upper() in ("A100", "T4"):
                        cli.append("--high-mem")

                    tag_prefix = f"[{account_name} · {exit_label}]"
                    with self._lock:
                        self._current_action = f"第 #{round_no} 轮：{tag_prefix} 申请 {label}..."
                    self._broadcast()
                    self.bus.emit("gacha", f"{tag_prefix} 尝试申请 {label} (`colab {' '.join(cli)}`)...")

                    res = self.runner.run(
                        cli,
                        account_id=account_id,
                        hard_timeout_sec=req_timeout + 25,
                        req_timeout_sec=req_timeout,
                        proxy_url=proxy_url,
                    )

                    if res.exit_code == 0:
                        self.bus.emit("gacha", f"{tag_prefix} {label} 分配成功！正在验卡 & 检测真实机房...", level="success")
                        with self._lock:
                            self._current_action = f"{tag_prefix} {label} 已分配，核验显卡与机房..."
                        self._broadcast()

                        chk = self.runner.exec_python(target_session_name, CHECK_GPU_PY, account_id=account_id, exec_timeout_sec=40, hard_timeout_sec=55)
                        real_gpu = ""
                        gcp_zone = ""
                        for ln in chk.stdout.splitlines():
                            if "CHK_JSON:" in ln:
                                try:
                                    cd = json.loads(ln.split("CHK_JSON:", 1)[1].strip())
                                    real_gpu = cd.get("gpu", "")
                                    gcp_zone = cd.get("zone", "")
                                except Exception:
                                    pass
                                break
                        if not real_gpu:
                            real_gpu = chk.stdout.strip().splitlines()[-1] if chk.stdout.strip() else chk.combined[:160]

                        if chk.exit_code != 0:
                            self.bus.emit("gacha", f"{tag_prefix} 验卡命令返回异常但已保留该机器待核验: {real_gpu}", level="warn")
                            self._handle_win(account_id, target_session_name, tier, label, real_gpu or label, cfg, exit_label=exit_label)
                            return True

                        if not test_real_gpu_matches(tier, real_gpu):
                            self.bus.emit("gacha", f"⚠️ {tag_prefix} 检测到静默降级！申请 {label} 实分 [{real_gpu}]，正在释放...", level="warn")
                            stopped = self._safe_stop_session(account_id, target_session_name)
                            self._record_history(round_no, f"{tag_prefix} {label}", "downgraded", f"静默降级为 {real_gpu}，{'已确认释放' if stopped else '释放失败请手动检查'}")
                        else:
                            # Check datacenter region filter if configured (unknown DC ALWAYS kept safely!)
                            sess_list = self.sessions.list_sessions(account_id, force=True)
                            ep_str = next((s["endpoint"] for s in sess_list if s["name"] == target_session_name), "")
                            dc_info = decode_datacenter(endpoint=ep_str, gcp_zone=gcp_zone)
                            if gcp_zone:
                                self.store.update_session_meta(account_id, target_session_name, {"gcp_zone": gcp_zone})
                            if not matches_continent_filter(dc_info["dc_continent"], dc_filter):
                                self.bus.emit(
                                    "gacha",
                                    f"⚠️ {tag_prefix} 抽到 {real_gpu} 但机房为 [{dc_info['dc_display']}]，不符合严格筛选 [{dc_filter}]，正在释放...",
                                    level="warn",
                                )
                                stopped = self._safe_stop_session(account_id, target_session_name)
                                self._record_history(round_no, f"{tag_prefix} {label}", "downgraded", f"机房 {dc_info['dc_display']} 不符筛选 {dc_filter} ({'已释放' if stopped else '释放失败!'})")
                            else:
                                self.bus.emit("gacha", f"🎉 {tag_prefix} 抽卡中奖！{real_gpu} | 机房: {dc_info['dc_display']}", level="success")
                                self._handle_win(account_id, target_session_name, tier, label, real_gpu, cfg, exit_label=exit_label, dc_display=dc_info["dc_display"])
                                return True
                    else:
                        short_err = res.combined.replace("\n", " | ")[:200]
                        self.bus.emit("gacha", f"{tag_prefix} {label} 暂未放货 (exit={res.exit_code}): {short_err}")
                        self._record_history(round_no, f"{tag_prefix} {label}", "miss", short_err)

                        if res.timed_out or "timed out" in short_err.lower():
                            active = self.sessions.list_sessions(account_id, force=True)
                            matched = [s for s in active if s["name"] == target_session_name or s["hardware"].upper() == tier.upper()]
                            if matched:
                                s0 = matched[0]
                                self.bus.emit("gacha", f"🎉 {tag_prefix} 超时边缘补救：服务端已实际分配 [{s0['name']}] ({s0['hardware']})！", level="success")
                                self._handle_win(account_id, s0["name"], tier, label, s0["hardware"], cfg, exit_label=exit_label, dc_display=s0.get("dc_display", ""))
                                return True

                    if not self._stop_event.is_set():
                        self._stop_event.wait(timeout=3.5)

        with self._lock:
            self._last_result = f"第 #{round_no} 轮 ({len(valid_accounts)}账号) 均暂无放货"
        self.bus.emit("gacha", f"第 #{round_no} 轮全部账号/出口均暂无放货。")
        return False

    def _record_history(self, round_no: int, label: str, outcome: str, detail: str) -> None:
        with self._lock:
            self._history.append({
                "ts": now_str(),
                "round": round_no,
                "label": label,
                "outcome": outcome,
                "detail": detail,
            })
            if len(self._history) > 100:
                self._history = self._history[-100:]

    def _handle_win(
        self,
        account_id: str,
        session_name: str,
        tier: str,
        label: str,
        real_gpu: str,
        cfg: Dict[str, Any],
        exit_label: str = "",
        dc_display: str = "",
    ) -> None:
        acc_name = self.store.get_account(account_id).get("name", account_id)
        hist_label = f"[{acc_name}{(' · ' + exit_label) if exit_label else ''}] {label}"
        self._record_history(self._round, hist_label, "won", f"{real_gpu} {dc_display}".strip())
        self.sessions.list_sessions(account_id, force=True)
        self.sessions.probe_session(session_name, account_id=account_id)
        usage = self.sessions.get_usage(account_id, force=True)
        fleet = self.sessions.build_fleet_summary()
        self.bus.notify("fleet_updated", fleet)
        if not dc_display:
            s_obj = next((s for s in fleet["all_sessions"] if s["account_id"] == account_id and s["name"] == session_name), None)
            if s_obj:
                dc_display = s_obj.get("dc_display", "")
        url_res = self.sessions.get_browser_url(session_name, account_id=account_id, open_browser=bool(cfg.get("auto_open_browser")))

        auto_stop_min = int(cfg.get("auto_stop_unconfirmed_minutes", 15))
        auto_deploy_preset = (cfg.get("auto_deploy_preset") or "").strip()

        if auto_deploy_preset:
            auto_stop_min = 0

        deadline = (now_ts() + auto_stop_min * 60) if auto_stop_min > 0 else None
        win_info = {
            "account_id": account_id,
            "account_name": acc_name,
            "session_name": session_name,
            "tier": tier,
            "label": label,
            "real_gpu": real_gpu,
            "dc_display": dc_display,
            "exit_label": exit_label,
            "browser_url": url_res.get("url", ""),
            "usage_rate": usage.get("usage_rate"),
            "balance": usage.get("balance"),
            "won_at": now_str(),
            "auto_stop_minutes": auto_stop_min,
            "deadline_epoch": deadline,
            "confirmed": (auto_stop_min <= 0),
        }

        with self._lock:
            self._running = False
            self._last_result = f"🎉 抢到 {real_gpu} ({session_name})"
            self._current_action = f"🎉 已抢到 {real_gpu}！"
            self._pending_win = None if auto_stop_min <= 0 else win_info

        # Alerts
        if cfg.get("sound_alert", True):
            threading.Thread(target=play_alert_sound, daemon=True).start()
        title = f"🎉 抽中 Colab GPU: {real_gpu}"
        body = f"会话: {session_name} | 实时费率: {usage.get('usage_rate', '?')} CU/hr | 余额: {usage.get('balance', '?')} CU"
        if auto_stop_min > 0:
            body += f"\n请在 {auto_stop_min} 分钟内确认保留，否则自动释放防空烧！"
        if self.on_win_notify:
            try:
                self.on_win_notify(title, body)
            except Exception:
                pass
        if cfg.get("webhook_url"):
            threading.Thread(target=send_webhook, args=(cfg["webhook_url"], title, body, self.bus), daemon=True).start()

        # Auto-enable keepalive
        if cfg.get("auto_enable_keepalive", True) and self.on_auto_keepalive:
            ka_min = max(5, int(cfg.get("keepalive_interval_minutes", 12)))
            self.on_auto_keepalive(account_id, session_name, ka_min)

        # Auto-deploy if configured
        if auto_deploy_preset and self.on_auto_deploy:
            self.bus.emit("gacha", f"已配置抽中自动部署，正在启动预设 [{auto_deploy_preset}]...", level="success")
            self.on_auto_deploy(account_id, session_name, auto_deploy_preset)

        self.bus.notify("gacha_won", win_info)
        self._broadcast()

        # Start unconfirmed auto-release watchdog if needed
        if auto_stop_min > 0:
            self._confirm_timer_thread = threading.Thread(
                target=self._unconfirmed_watchdog,
                args=(win_info["won_at"], account_id, session_name, deadline),
                daemon=True,
                name="gacha-watchdog",
            )
            self._confirm_timer_thread.start()

    def _unconfirmed_watchdog(self, token_ts: str, account_id: str, session_name: str, deadline: float) -> None:
        while now_ts() < deadline:
            with self._lock:
                if not self._pending_win or self._pending_win.get("won_at") != token_ts:
                    return
            time.sleep(2)

        with self._lock:
            if not self._pending_win or self._pending_win.get("won_at") != token_ts:
                return
            self._pending_win = None
            self._current_action = "超时无人确认，已自动释放防空烧"

        self.bus.emit("gacha", f"⏰ 抽中的 [{session_name}] 超过无人确认时限，自动释放以防空烧 CU！", level="warn")
        self.sessions.stop_session(session_name, account_id=account_id)
        self._broadcast()

    def confirm_win(self, keep: bool = True) -> Dict[str, Any]:
        with self._lock:
            pw = self._pending_win
            if not pw:
                return {"ok": False, "message": "当前没有待确认的中奖会话"}
            self._pending_win = None
            account_id = pw["account_id"]
            session_name = pw["session_name"]
            self._current_action = f"已确认保留 [{session_name}]" if keep else f"已放弃并释放 [{session_name}]"

        if keep:
            self.bus.emit("gacha", f"✅ 用户已确认保留 [{session_name}] ({pw['real_gpu']})，取消自动释放倒计时。", level="success")
            self._broadcast()
            return {"ok": True, "kept": True, "session_name": session_name}
        else:
            self.bus.emit("gacha", f"用户选择放弃 [{session_name}]，立即释放...", level="warn")
            res = self.sessions.stop_session(session_name, account_id=account_id)
            self._broadcast()
            return {"ok": True, "kept": False, "stop_result": res}
