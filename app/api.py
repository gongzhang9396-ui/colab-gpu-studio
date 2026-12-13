from __future__ import annotations

import asyncio
import json
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .colab_runner import ColabRunner
from .config import AppStore, EventBus, PROFILES_DIR
from .deploy_engine import DeployEngine
from .gacha_engine import GachaEngine
from .gateway import GatewayServer
from .keepalive_engine import KeepaliveEngine
from .resin_manager import ResinManager
from .session_manager import SessionManager

STATIC_DIR = Path(__file__).resolve().parent / "static"


class StudioCore:
    """Wires all backend engines together cleanly."""

    def __init__(self, on_desktop_notify=None) -> None:
        self.store = AppStore()
        self.bus = EventBus()
        self.runner = ColabRunner(self.store, self.bus)
        self.resin = ResinManager(self.store, self.bus)
        self.runner.set_default_proxy_resolver(self._resolve_default_proxy)
        self.sessions = SessionManager(self.store, self.runner, self.bus)
        self.gateway = GatewayServer(self.store, self.bus)
        self.on_desktop_notify = on_desktop_notify

        self.sessions.set_gateway_sync_callback(lambda: self.bus.notify("gateway_updated", self.gateway.status()))

        self.keepalive = KeepaliveEngine(
            store=self.store,
            runner=self.runner,
            sessions=self.sessions,
            bus=self.bus,
            on_tunnel_changed=self._on_tunnel_changed,
            on_alert=self._notify,
        )
        self.deploy = DeployEngine(
            store=self.store,
            runner=self.runner,
            sessions=self.sessions,
            bus=self.bus,
            on_endpoint_ready=self._on_endpoint_ready,
        )
        self.gacha = GachaEngine(
            store=self.store,
            runner=self.runner,
            sessions=self.sessions,
            bus=self.bus,
            resin=self.resin,
            on_win_notify=self._notify,
            on_auto_deploy=self._on_auto_deploy,
            on_auto_keepalive=lambda aid, sname, mins: self.keepalive.configure(aid, sname, True, mins, True),
        )

    def _resolve_default_proxy(self, account_id: str) -> Optional[str]:
        pcfg = self.store.get_config().get("proxy", {})
        if pcfg.get("mode") == "resin" and pcfg.get("apply_to_all_traffic") and self.resin.is_running():
            # Strictly use THIS account's bound pool (or selected_regions), NEVER leaking to Default (HK)!
            return self.resin.resolve_account_proxy_url(account_id)
        return None

    def _notify(self, title: str, body: str) -> None:
        if self.on_desktop_notify:
            try:
                self.on_desktop_notify(title, body)
            except Exception:
                pass

    def _on_tunnel_changed(self, account_id: str, session_name: str, tunnel_url: str, api_key: str, model_alias: str) -> None:
        self.gateway.register_session_endpoint(account_id, session_name, tunnel_url, api_key, model_alias)

    def _on_endpoint_ready(self, account_id: str, session_name: str, endpoint: Dict[str, Any]) -> None:
        if endpoint.get("service_type") == "llama_server" and endpoint.get("tunnel_url"):
            self.gateway.register_session_endpoint(
                account_id,
                session_name,
                endpoint["tunnel_url"],
                endpoint.get("api_key", ""),
                endpoint.get("model_alias", ""),
                ctx_size=endpoint.get("ctx_size"),
                slots=endpoint.get("slots"),
                vision=endpoint.get("vision"),
                quant=endpoint.get("quant", ""),
            )
        else:
            self.gateway.unregister_session_endpoint(account_id, session_name)

    def _on_auto_deploy(self, account_id: str, session_name: str, preset_id: str) -> None:
        defs = self.store.get_config().get("deploy_defaults", {})
        if preset_id == "qwen4_basalt":
            meta = self.store.get_session_meta(account_id, session_name)
            if (meta.get("vram_total_mb") or 0) < 85000 or "Blackwell" not in (meta.get("gpu_name") or ""):
                self.bus.emit("deploy", "未确认 G4 Blackwell 96GB，按自动部署设置使用 SC117 Strata。")
                preset_id = "qwen4_strata_dflash2"
        params = {
            "mode": defs.get("qwen4_mode", "balanced_antiloop"),
            "variant": "sc117_abliterated",
            "ctx_80g": defs.get("qwen4_ctx_80g", 524288),
            "ctx_96g": defs.get("qwen4_ctx_96g", 524288),
            "slots_80g": defs.get("qwen4_slots_80g", 2),
            "slots_96g": defs.get("qwen4_slots_96g", 4),
            "api_key": defs.get("qwen4_api_key", ""),
        }
        result = self.deploy.start_deploy(session_name, preset_id, account_id=account_id, params=params)
        if not result["ok"]:
            self.bus.emit("deploy", result["message"], level="error")

    def start_background_services(self) -> None:
        self.keepalive.start()
        self.gateway.start()
        pcfg = self.store.get_config().get("proxy", {})
        if pcfg.get("auto_start_resin", True) and self.resin.is_binary_ready():
            threading.Thread(target=self.resin.start, daemon=True, name="resin-autostart").start()
        self.bus.emit("system", "Colab GPU Studio 核心引擎初始化完成！", level="success")

    def shutdown(self) -> None:
        self.gacha.stop()
        self.keepalive.stop()
        self.gateway.stop()
        self.resin.stop()


class ConfigPatch(BaseModel):
    patch: Dict[str, Any]


class KeepaliveReq(BaseModel):
    account_id: Optional[str] = None
    session_name: str
    enabled: bool
    interval_minutes: int = 12
    auto_heal: bool = True


class DeployReq(BaseModel):
    account_id: Optional[str] = None
    session_name: str
    preset_id: str
    params: Dict[str, Any] = {}


class QuickCmdReq(BaseModel):
    account_id: Optional[str] = None
    session_name: str
    mode: str = "bash"
    code: str


class UpstreamReq(BaseModel):
    name: str
    base_url: str
    api_key: str = ""
    model_alias: str = ""


class AccountReq(BaseModel):
    id: Optional[str] = None
    name: str
    email: str = ""
    tier_tag: str = "Pro"
    auth_mode: str = "oauth2"
    adc_credentials_path: str = ""
    use_public_api: bool = False
    notes: str = ""


class ResinSubReq(BaseModel):
    name: str = "我的机场订阅"
    source_type: str = "remote"
    url: str = ""
    content: str = ""
    update_interval: str = "1h"
    filter_info_nodes: bool = True


class ResinFileItem(BaseModel):
    filename: str
    name: str = ""
    content: str


class ResinUploadReq(BaseModel):
    files: List[ResinFileItem]
    filter_info_nodes: bool = True


class CustomProxyReq(BaseModel):
    name: str
    url: str
    enabled: bool = True


class ProbeEgressReq(BaseModel):
    target: str = "system"  # "system" | "resin:<Platform>" | "account:<account_id>" | "custom:<url>"
    account_id: str = "default"


class AccountBindingReq(BaseModel):
    account_id: str
    mode: str = "global"  # "nodes" | "regions" | "global" | "system"
    node_tags: List[str] = []
    regions: List[str] = []


class NodeScanReq(BaseModel):
    force: bool = False


def create_control_app(core: StudioCore) -> FastAPI:
    app = FastAPI(title="Colab GPU Studio Control API", version="1.0.0")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def local_control(request, call_next):
        # Desktop and web UI share this origin. Local CLI callbacks omit Origin.
        origin = request.headers.get("origin")
        if origin is not None and origin != f"http://{request.headers.get('host')}":
            return Response(status_code=403)
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, must-revalidate"
        return response

    @app.get("/")
    async def index():
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/api/overview")
    async def overview(refresh: bool = False, refresh_all: bool = False):
        cfg = core.store.get_config()
        aid = cfg.get("active_account_id", "default")
        if refresh_all:
            fleet = await asyncio.to_thread(core.sessions.refresh_all_accounts)
        else:
            if refresh:
                await asyncio.to_thread(core.sessions.list_sessions, aid, True)
                await asyncio.to_thread(core.sessions.get_usage, aid, True)
            fleet = core.sessions.build_fleet_summary()
        usage = core.store.get_usage_cache(aid)
        return {
            "config": cfg,
            "accounts": fleet["accounts"],
            "fleet": fleet,
            "usage": usage,
            "sessions": fleet["all_sessions"],
            "login_status": core.runner.login_status(),
            "gacha": core.gacha.status(),
            "gateway": core.gateway.status(),
            "proxy": core.resin.status(),
            "presets": core.deploy.presets(),
            "deploy_jobs": core.deploy.list_jobs(),
            "logs": core.bus.recent_logs(150),
        }

    @app.post("/api/config")
    async def update_config(req: ConfigPatch):
        old_gw = core.store.get_config().get("gateway", {})
        new_cfg = core.store.update_config(req.patch)
        new_gw = new_cfg.get("gateway", {})
        if (
            old_gw.get("port") != new_gw.get("port")
            or old_gw.get("host") != new_gw.get("host")
            or old_gw.get("enabled") != new_gw.get("enabled")
        ):
            if new_gw.get("enabled", True):
                await asyncio.to_thread(core.gateway.restart)
            else:
                await asyncio.to_thread(core.gateway.stop)
        core.bus.notify("config_updated", new_cfg)
        return {"ok": True, "config": new_cfg, "gateway": core.gateway.status()}

    # ---- Accounts ----
    @app.get("/api/accounts")
    async def list_accounts():
        return {
            "active_account_id": core.store.get_config().get("active_account_id", "default"),
            "accounts": [{**a, "has_token": core.runner.has_saved_token(a["id"])} for a in core.store.list_accounts()],
        }

    @app.post("/api/accounts")
    async def upsert_account(req: AccountReq):
        aid = (req.id or f"acc-{uuid.uuid4().hex[:6]}").strip()
        cfg_path = "" if aid == "default" else str(PROFILES_DIR / aid / "sessions.json")
        acc = core.store.upsert_account(
            {
                "id": aid,
                "name": req.name.strip() or aid,
                "email": req.email.strip(),
                "tier_tag": (req.tier_tag or "Pro").strip(),
                "auth_mode": req.auth_mode if req.auth_mode in ("oauth2", "adc") else "oauth2",
                "config_path": cfg_path,
                "adc_credentials_path": req.adc_credentials_path.strip(),
                "use_public_api": req.use_public_api,
                "notes": req.notes.strip(),
            }
        )
        core.bus.emit("account", f"已保存账号配置: {acc['name']} [{acc['tier_tag']}] ({acc['auth_mode']})")
        fleet = core.sessions.build_fleet_summary()
        core.bus.notify("fleet_updated", fleet)
        return {"ok": True, "account": {**acc, "has_token": core.runner.has_saved_token(aid)}, "fleet": fleet}

    @app.post("/api/accounts/refresh-all")
    async def refresh_all_accounts():
        fleet = await asyncio.to_thread(core.sessions.refresh_all_accounts)
        return {"ok": True, "fleet": fleet}

    @app.post("/api/accounts/{account_id}/refresh")
    async def refresh_one_account(account_id: str):
        sessions = await asyncio.to_thread(core.sessions.list_sessions, account_id, True)
        usage = await asyncio.to_thread(core.sessions.get_usage, account_id, True)
        fleet = core.sessions.build_fleet_summary()
        core.bus.notify("fleet_updated", fleet)
        return {"ok": True, "sessions": sessions, "usage": usage, "fleet": fleet}

    @app.post("/api/accounts/{account_id}/login-complete")
    async def login_complete(account_id: str, success: bool = True):
        res = await asyncio.to_thread(core.runner.finish_interactive_login, account_id, success)
        if res.get("captured"):
            await asyncio.to_thread(core.sessions.list_sessions, account_id, True)
            await asyncio.to_thread(core.sessions.get_usage, account_id, True)
        fleet = core.sessions.build_fleet_summary()
        core.bus.notify("fleet_updated", fleet)
        return {**res, "fleet": fleet}

    @app.delete("/api/accounts/{account_id}")
    async def delete_account(account_id: str):
        if not core.store.delete_account(account_id):
            raise HTTPException(status_code=400, detail="无法删除默认主账号或账号不存在")
        return {"ok": True}

    @app.post("/api/accounts/{account_id}/activate")
    async def activate_account(account_id: str):
        core.store.update_config({"active_account_id": account_id})
        usage = await asyncio.to_thread(core.sessions.get_usage, account_id, True)
        sessions = await asyncio.to_thread(core.sessions.list_sessions, account_id, True)
        return {"ok": True, "active_account_id": account_id, "usage": usage, "sessions": sessions}

    @app.post("/api/accounts/{account_id}/login")
    async def login_account(account_id: str):
        return await asyncio.to_thread(core.runner.launch_interactive_login_terminal, account_id)

    @app.post("/api/accounts/{account_id}/capture-token")
    async def capture_account_token(account_id: str):
        res = await asyncio.to_thread(core.runner.capture_current_keyring_to_profile, account_id)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "捕获凭证失败"))
        core.bus.emit("account", f"已将真实账号 ({res.get('real_email') or account_id}) 绑定到槽位 [{account_id}]！", level="success")
        await asyncio.to_thread(core.sessions.list_sessions, account_id, True)
        await asyncio.to_thread(core.sessions.get_usage, account_id, True)
        fleet = core.sessions.build_fleet_summary()
        core.bus.notify("fleet_updated", fleet)
        return {"ok": True, "real_email": res.get("real_email", ""), "fleet": fleet}

    # ---- Usage & Sessions ----
    @app.get("/api/usage")
    async def get_usage(account_id: Optional[str] = None, force: bool = True):
        return await asyncio.to_thread(core.sessions.get_usage, account_id, force)

    @app.get("/api/sessions")
    async def get_sessions(account_id: Optional[str] = None, force: bool = True):
        sessions = await asyncio.to_thread(core.sessions.list_sessions, account_id, force)
        return {"sessions": sessions}

    @app.post("/api/sessions/{session_name}/probe")
    async def probe_session(session_name: str, account_id: Optional[str] = None):
        return await asyncio.to_thread(core.sessions.probe_session, session_name, account_id)

    @app.post("/api/sessions/{session_name}/browser-url")
    async def session_url(session_name: str, account_id: Optional[str] = None, open_browser: bool = True):
        return await asyncio.to_thread(core.sessions.get_browser_url, session_name, account_id, open_browser)

    @app.post("/api/sessions/{session_name}/stop")
    async def stop_session(session_name: str, account_id: Optional[str] = None):
        return await asyncio.to_thread(core.sessions.stop_session, session_name, account_id)

    @app.post("/api/sessions/stop-all")
    async def stop_all(account_id: Optional[str] = None, all_accounts: bool = False):
        return await asyncio.to_thread(core.sessions.stop_all_sessions, account_id, all_accounts)

    @app.post("/api/sessions/exec")
    async def quick_exec(req: QuickCmdReq):
        return await asyncio.to_thread(core.sessions.run_quick_command, req.session_name, req.code, req.mode, req.account_id)

    # ---- Gacha ----
    @app.get("/api/gacha/status")
    async def gacha_status():
        return core.gacha.status()

    @app.post("/api/gacha/start")
    async def gacha_start():
        return core.gacha.start()

    @app.post("/api/gacha/stop")
    async def gacha_stop():
        return core.gacha.stop()

    @app.post("/api/gacha/once")
    async def gacha_once():
        return core.gacha.probe_once_async()

    @app.post("/api/gacha/confirm")
    async def gacha_confirm(keep: bool = True):
        return await asyncio.to_thread(core.gacha.confirm_win, keep)

    # ---- Keepalive ----
    @app.post("/api/keepalive/configure")
    async def keepalive_configure(req: KeepaliveReq):
        aid = req.account_id or core.store.get_config().get("active_account_id", "default")
        cfg = core.keepalive.configure(aid, req.session_name, req.enabled, req.interval_minutes, req.auto_heal)
        return {"ok": True, "keepalive": cfg}

    @app.post("/api/keepalive/trigger")
    async def keepalive_trigger(session_name: str, account_id: Optional[str] = None):
        aid = account_id or core.store.get_config().get("active_account_id", "default")
        return await asyncio.to_thread(core.keepalive.trigger_now, aid, session_name)

    # ---- Deploy ----
    @app.get("/api/deploy/presets")
    async def deploy_presets():
        return {"presets": core.deploy.presets(), "jobs": core.deploy.list_jobs()}

    @app.post("/api/deploy/start")
    async def deploy_start(req: DeployReq):
        return core.deploy.start_deploy(req.session_name, req.preset_id, account_id=req.account_id, params=req.params)

    @app.get("/api/deploy/jobs/{job_id}")
    async def deploy_job(job_id: str):
        j = core.deploy.get_job(job_id)
        if not j:
            raise HTTPException(status_code=404, detail="Job not found")
        return j

    @app.post("/api/deploy/jobs/{job_id}/cancel")
    async def deploy_cancel(job_id: str):
        return {"ok": core.deploy.cancel_job(job_id)}

    # ---- Local API Gateway ----
    @app.get("/api/gateway/status")
    async def gateway_status():
        return core.gateway.status()

    @app.post("/api/gateway/upstreams")
    async def gateway_add_upstream(req: UpstreamReq):
        item = core.gateway.add_manual_upstream(req.name, req.base_url, req.api_key, req.model_alias)
        return {"ok": True, "upstream": item, "gateway": core.gateway.status()}

    @app.post("/api/gateway/upstreams/{upstream_id}/toggle")
    async def gateway_toggle_upstream(upstream_id: str, enabled: bool = True):
        ups = core.store.get_upstreams()
        for u in ups:
            if u.get("id") == upstream_id:
                u["enabled"] = enabled
        core.store.set_upstreams(ups)
        return {"ok": True, "gateway": core.gateway.status()}

    @app.delete("/api/gateway/upstreams/{upstream_id}")
    async def gateway_delete_upstream(upstream_id: str):
        core.store.remove_upstream(upstream_id)
        return {"ok": True, "gateway": core.gateway.status()}

    @app.post("/api/gateway/upstreams/{upstream_id}/test")
    async def gateway_test_upstream(upstream_id: str):
        return await asyncio.to_thread(core.gateway.test_upstream, upstream_id)

    @app.post("/api/gateway/upstreams/prune")
    async def gateway_prune_upstreams():
        return await asyncio.to_thread(core.gateway.prune_stale_upstreams)

    # ---- Embedded Resin Proxy Pool & Region Routing ----
    @app.get("/api/proxy/status")
    async def proxy_status():
        return await asyncio.to_thread(core.resin.status)

    @app.post("/api/proxy/resin/start")
    async def proxy_resin_start():
        res = await asyncio.to_thread(core.resin.start)
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st}

    @app.post("/api/proxy/resin/stop")
    async def proxy_resin_stop():
        res = await asyncio.to_thread(core.resin.stop)
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st}

    @app.post("/api/proxy/resin/init-regions")
    async def proxy_resin_init_regions():
        res = await asyncio.to_thread(core.resin.ensure_preset_platforms)
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st}

    @app.post("/api/proxy/subscriptions")
    async def proxy_add_subscription(req: ResinSubReq):
        res = await asyncio.to_thread(
            core.resin.add_subscription,
            req.name,
            req.source_type,
            req.url,
            req.content,
            req.update_interval,
            req.filter_info_nodes,
        )
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st}

    @app.post("/api/proxy/subscriptions/upload")
    async def proxy_upload_subscriptions(req: ResinUploadReq):
        if not req.files:
            return {"ok": False, "message": "未选择任何配置文件"}

        def _do_batch():
            results = []
            ok_count = 0
            total_kept = 0
            for idx, item in enumerate(req.files):
                raw_fn = (item.filename or f"config_{idx + 1}").strip()
                base = Path(raw_fn).name
                sub_name = (item.name or "").strip() or (Path(base).stem if "." in base else base) or f"本地节点_{idx + 1}"
                r = core.resin.add_subscription(
                    name=sub_name,
                    source_type="local",
                    content=item.content,
                    update_interval="24h",
                    filter_info_nodes=req.filter_info_nodes,
                )
                sub = r.get("subscription") or {}
                if isinstance(sub, dict) and "content" in sub:
                    sub = {k: v for k, v in sub.items() if k != "content"}
                rep = r.get("import_report") or {}
                if r.get("ok"):
                    ok_count += 1
                    total_kept += int(rep.get("kept", 0) or sub.get("node_count", 0) or 0)
                results.append({
                    "filename": raw_fn,
                    "name": sub_name,
                    "ok": bool(r.get("ok")),
                    "message": r.get("message", ""),
                    "node_count": int(sub.get("node_count", 0) or 0),
                    "import_report": rep,
                })
            return results, ok_count, total_kept

        results, ok_count, total_kept = await asyncio.to_thread(_do_batch)
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {
            "ok": ok_count > 0,
            "imported_count": ok_count,
            "total_files": len(req.files),
            "total_kept": total_kept,
            "results": results,
            "message": f"成功导入 {ok_count}/{len(req.files)} 个配置文件（共提取 {total_kept} 个可用节点）" if ok_count > 0 else (results[0].get("message") if results else "导入失败"),
            "proxy": st,
        }

    @app.delete("/api/proxy/subscriptions/{sub_id}")
    async def proxy_delete_subscription(sub_id: str):
        res = await asyncio.to_thread(core.resin.delete_subscription, sub_id)
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st}

    @app.post("/api/proxy/subscriptions/{sub_id}/refresh")
    async def proxy_refresh_subscription(sub_id: str):
        res = await asyncio.to_thread(core.resin.refresh_subscription, sub_id)
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st}

    @app.post("/api/proxy/custom")
    async def proxy_add_custom(req: CustomProxyReq):
        cfg = core.store.get_config()
        plist = list(cfg.get("proxy", {}).get("custom_proxies", []))
        item = {"id": f"px-{uuid.uuid4().hex[:6]}", "name": req.name.strip() or req.url, "url": req.url.strip(), "enabled": req.enabled}
        plist.append(item)
        core.store.update_config({"proxy": {"custom_proxies": plist}})
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {"ok": True, "item": item, "proxy": st}

    @app.delete("/api/proxy/custom/{pid}")
    async def proxy_delete_custom(pid: str):
        cfg = core.store.get_config()
        plist = [x for x in cfg.get("proxy", {}).get("custom_proxies", []) if x.get("id") != pid]
        core.store.update_config({"proxy": {"custom_proxies": plist}})
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {"ok": True, "proxy": st}

    @app.get("/api/proxy/nodes")
    async def proxy_list_nodes(scan_missing: bool = False):
        return await asyncio.to_thread(core.resin.list_enriched_nodes, scan_missing, False)

    @app.post("/api/proxy/nodes/scan")
    async def proxy_scan_nodes(req: NodeScanReq):
        res = await asyncio.to_thread(core.resin.list_enriched_nodes, True, req.force)
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st}

    @app.post("/api/proxy/account-binding")
    async def proxy_set_account_binding(req: AccountBindingReq):
        res = await asyncio.to_thread(
            core.resin.set_account_binding,
            req.account_id,
            req.mode,
            req.node_tags,
            req.regions,
        )
        st = await asyncio.to_thread(core.resin.status)
        core.bus.notify("proxy_updated", st)
        return {**res, "proxy": st, "config": core.store.get_config()}

    @app.post("/api/proxy/probe-egress")
    async def proxy_probe_egress(req: ProbeEgressReq):
        t = (req.target or "system").strip()
        if t.startswith("account:"):
            aid = t.split(":", 1)[1] or req.account_id
            purl = core.resin.resolve_account_proxy_url(aid)
            if not purl:
                return await asyncio.to_thread(core.resin.probe_egress_ip, None)
            return await asyncio.to_thread(core.resin.probe_egress_ip, purl)
        if t.startswith("resin:"):
            plat = t.split(":", 1)[1] or "Default"
            if not core.resin.is_running():
                return {"ok": False, "error": "内置 Resin 尚未启动"}
            purl = core.resin.build_proxy_url(plat, req.account_id)
            return await asyncio.to_thread(core.resin.probe_egress_ip, purl)
        if t.startswith("custom:"):
            purl = t.split(":", 1)[1]
            return await asyncio.to_thread(core.resin.probe_egress_ip, purl)
        return await asyncio.to_thread(core.resin.probe_egress_ip, None)

    # ---- Logs & Real-time SSE ----
    @app.get("/api/logs")
    async def get_logs(limit: int = 200, category: str = "all"):
        return {"logs": core.bus.recent_logs(limit, category)}

    @app.get("/api/events")
    async def event_stream():
        loop = asyncio.get_running_loop()
        q = core.bus.subscribe(loop)

        async def gen():
            try:
                yield f"data: {json.dumps({'type': 'connected'}, ensure_ascii=False)}\n\n"
                while True:
                    try:
                        item = await asyncio.wait_for(q.get(), timeout=20.0)
                        yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                core.bus.unsubscribe(q)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "Connection": "keep-alive"})

    return app
