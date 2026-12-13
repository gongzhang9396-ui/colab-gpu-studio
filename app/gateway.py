from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Dict, List, Optional

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from .config import AppStore, EventBus, now_str, now_ts


class GatewayServer:
    """Fixed Local OpenAI-Compatible API Gateway (default http://127.0.0.1:8888/v1).
    Features:
    - Fixed local Base URL & API key so IDE/Agent config never breaks on Colab rotation
    - Full SSE streaming proxy (zero buffering)
    - Multi-node sticky-session / least-busy / round-robin routing + automatic failover
    - Live request & latency telemetry
    """

    def __init__(self, store: AppStore, bus: EventBus) -> None:
        self.store = store
        self.bus = bus
        self._lock = threading.RLock()
        self._rr_index = 0
        self._stats: Dict[str, Any] = {
            "total_requests": 0,
            "active_streams": 0,
            "failed_requests": 0,
            "per_upstream": {},
        }
        self._server: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None
        self._running_port: Optional[int] = None
        self._running_host: Optional[str] = None
        self.app = self._build_fastapi()

    def _build_fastapi(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            # Keep connections on this server's event loop, never share upstream cookies.
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(connect=20.0, read=3600.0, write=120.0, pool=20.0),
                limits=httpx.Limits(max_connections=100, max_keepalive_connections=20, keepalive_expiry=30.0),
                cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
                follow_redirects=True,
            ) as client:
                yield {"upstream_client": client}

        app = FastAPI(title="Colab GPU Studio Local OpenAI Gateway", version="1.0.0", lifespan=lifespan)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )

        @app.get("/health")
        async def health():
            ups = self._enabled_upstreams()
            return {
                "status": "ok",
                "active_upstreams": len(ups),
                "total_requests": self._stats["total_requests"],
                "active_streams": self._stats["active_streams"],
            }

        @app.get("/v1/models")
        async def list_models(request: Request):
            self._verify_auth(request)
            ups = self._enabled_upstreams()
            models: Dict[str, Dict[str, Any]] = {}
            client = request.state.upstream_client
            for u in ups:
                base = u["base_url"].rstrip("/")
                headers = {}
                if u.get("api_key"):
                    headers["Authorization"] = f"Bearer {u['api_key']}"
                try:
                    r = await client.get(f"{base}/models", headers=headers, timeout=10.0)
                    if r.status_code == 200:
                        payload = r.json()
                        for item in payload.get("data", []):
                            mid = item.get("id")
                            if mid:
                                models[mid] = item
                except (httpx.HTTPError, ValueError, AttributeError, TypeError):
                    continue
            if not models:
                gw_cfg = self.store.get_config().get("gateway", {})
                fallback_id = gw_cfg.get("default_model", "Qwen4-35B-A3B-Uncensored")
                for u in ups:
                    if u.get("model_alias"):
                        models[u["model_alias"]] = {"id": u["model_alias"], "object": "model", "owned_by": "colab-gpu-studio"}
                if not models:
                    models[fallback_id] = {"id": fallback_id, "object": "model", "owned_by": "colab-gpu-studio"}
            return {"object": "list", "data": list(models.values())}

        @app.api_route("/v1/{subpath:path}", methods=["POST", "GET"])
        async def proxy_openai(subpath: str, request: Request):
            self._verify_auth(request)
            client = request.state.upstream_client
            method = request.method
            # The dashboard must never measure a different machine on failover.
            target = request.headers.get("x-studio-upstream")
            node = None
            if target:
                node = next((u for u in self._enabled_upstreams() if u["id"] == target), None)
                if not node or self._is_upstream_stale(node):
                    raise HTTPException(404, "上游已变更或停用")
            if method == "GET" and subpath == "status" and node:
                headers = {"Authorization": f"Bearer {node['api_key']}"} if node.get("api_key") else {}
                try:
                    result = await client.get(
                        node["base_url"].rstrip("/") + "/status", headers=headers, timeout=6, follow_redirects=False
                    )
                except httpx.HTTPError as exc:
                    raise HTTPException(502, "无法读取上游运行状态") from exc
                return Response(result.content, status_code=result.status_code, media_type="application/json")
            body = await request.body()
            candidates = [node] if node else self._ordered_candidates(body)
            if not candidates:
                raise HTTPException(
                    status_code=503,
                    detail="本地网关暂无可用的 Colab 上游节点。请先在 Colab GPU Studio 部署模型或添加上游地址。",
                )

            is_stream = False
            parsed_body = None
            requested_model = ""
            try:
                if body:
                    parsed_body = json.loads(body)
                    if isinstance(parsed_body, dict):
                        is_stream = bool(parsed_body.get("stream", False))
                        requested_model = str(parsed_body.get("model") or "").strip()
            except Exception:
                parsed_body = None

            with self._lock:
                self._stats["total_requests"] += 1

            last_error = "No upstream responded"
            for u in candidates:
                uid = u["id"]
                target_url = f"{u['base_url'].rstrip('/')}/{subpath.lstrip('/')}"
                if request.url.query:
                    target_url += f"?{request.url.query}"
                headers = {
                    "Content-Type": request.headers.get("content-type", "application/json"),
                    "Accept": request.headers.get("accept", "*/*"),
                }
                for passthrough_hdr in ("anthropic-version", "anthropic-beta"):
                    val = request.headers.get(passthrough_hdr)
                    if val:
                        headers[passthrough_hdr] = val
                if u.get("api_key"):
                    headers["Authorization"] = f"Bearer {u['api_key']}"
                    headers["x-api-key"] = u["api_key"]

                # Rewrite model ID to the selected upstream's live alias so switching between
                # llama.cpp and Strata (or using Claude Code / Anthropic clients) never 404s.
                send_body = body
                up_alias = str(u.get("model_alias") or "").strip()
                if (
                    method == "POST"
                    and isinstance(parsed_body, dict)
                    and up_alias
                    and requested_model
                    and requested_model.lower() != up_alias.lower()
                ):
                    rewritten = dict(parsed_body)
                    rewritten["model"] = up_alias
                    send_body = json.dumps(rewritten, ensure_ascii=False).encode("utf-8")

                t0 = time.monotonic()
                if is_stream:
                    try:
                        req = client.build_request(method, target_url, content=send_body, headers=headers)
                        resp = await client.send(req, stream=True)
                        if resp.status_code >= 502 and len(candidates) > 1:
                            await resp.aclose()
                            last_error = f"{u.get('name')} returned HTTP {resp.status_code}"
                            continue

                        self._bump_upstream(uid, inflight_delta=1)
                        with self._lock:
                            self._stats["active_streams"] += 1

                        async def stream_gen():
                            try:
                                async for chunk in resp.aiter_bytes():
                                    yield chunk
                            finally:
                                dt_ms = int((time.monotonic() - t0) * 1000)
                                self._bump_upstream(uid, inflight_delta=-1, latency_ms=dt_ms, status_code=resp.status_code)
                                with self._lock:
                                    self._stats["active_streams"] = max(0, self._stats["active_streams"] - 1)
                                await resp.aclose()

                        resp_headers = {}
                        ct = resp.headers.get("content-type")
                        if ct:
                            resp_headers["content-type"] = ct
                        resp_headers["X-Colab-Studio-Upstream"] = u.get("name", uid)
                        return StreamingResponse(stream_gen(), status_code=resp.status_code, headers=resp_headers)
                    except Exception as exc:
                        last_error = f"{u.get('name', uid)}: {exc}"
                        self._bump_upstream(uid, status_code=0, error=str(exc))
                        continue
                else:
                    try:
                        self._bump_upstream(uid, inflight_delta=1)
                        resp = await client.request(method, target_url, content=send_body, headers=headers)
                        dt_ms = int((time.monotonic() - t0) * 1000)
                        self._bump_upstream(uid, inflight_delta=-1, latency_ms=dt_ms, status_code=resp.status_code)
                        if resp.status_code >= 502 and len(candidates) > 1:
                            last_error = f"{u.get('name')} returned HTTP {resp.status_code}"
                            continue
                        return Response(
                            content=resp.content,
                            status_code=resp.status_code,
                            media_type=resp.headers.get("content-type", "application/json"),
                            headers={"X-Colab-Studio-Upstream": u.get("name", uid)},
                        )
                    except Exception as exc:
                        self._bump_upstream(uid, inflight_delta=-1, status_code=0, error=str(exc))
                        last_error = f"{u.get('name', uid)}: {exc}"
                        continue

            with self._lock:
                self._stats["failed_requests"] += 1
            return JSONResponse(
                status_code=502,
                content={"error": {"message": f"所有上游节点不可用: {last_error}", "type": "gateway_upstream_error"}},
            )

        return app

    def _verify_auth(self, request: Request) -> None:
        expected = (self.store.get_config().get("gateway", {}).get("api_key") or "").strip()
        if not expected:
            return
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not token:
            token = (request.headers.get("x-api-key") or "").strip()
        if token != expected:
            raise HTTPException(status_code=401, detail="Invalid Gateway API Key")

    def _enabled_upstreams(self) -> List[Dict[str, Any]]:
        return [u for u in self.store.get_upstreams() if u.get("enabled", True) and u.get("base_url")]

    def _bump_upstream(
        self,
        uid: str,
        inflight_delta: int = 0,
        latency_ms: Optional[int] = None,
        status_code: Optional[int] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._lock:
            st = self._stats["per_upstream"].setdefault(
                uid, {"requests": 0, "inflight": 0, "last_latency_ms": None, "last_status": None, "last_error": "", "last_used_at": ""}
            )
            if inflight_delta > 0:
                st["requests"] += 1
            st["inflight"] = max(0, st["inflight"] + inflight_delta)
            if latency_ms is not None:
                st["last_latency_ms"] = latency_ms
            if status_code is not None:
                st["last_status"] = status_code
                if 200 <= status_code < 400:
                    st["last_error"] = ""
            if error:
                st["last_error"] = error[:180]
            st["last_used_at"] = now_str()

    def _ordered_candidates(self, body: bytes) -> List[Dict[str, Any]]:
        ups = [u for u in self._enabled_upstreams() if not self._is_upstream_stale(u)]
        if len(ups) <= 1:
            return ups
        # Prefer upstreams whose model_alias explicitly matches the requested model
        req_model = ""
        try:
            if body:
                data_m = json.loads(body)
                if isinstance(data_m, dict):
                    req_model = str(data_m.get("model") or "").strip().lower()
        except Exception:
            pass
        fallback = []
        if req_model:
            exact = [u for u in ups if str(u.get("model_alias") or "").strip().lower() == req_model]
            if not exact and req_model.startswith("qwen4-"):
                exact = [u for u in ups if str(u.get("model_alias") or "").lower().startswith("qwen4-")]
            if exact:
                fallback = [u for u in ups if u not in exact]
                ups = exact
        strategy = self.store.get_config().get("gateway", {}).get("strategy", "sticky_least_busy")
        with self._lock:
            if strategy == "round_robin":
                idx = self._rr_index % len(ups)
                self._rr_index += 1
                return ups[idx:] + ups[:idx] + fallback

            # Sticky session affinity by first system/user message hash so KV cache hits!
            sticky_key = ""
            try:
                if body:
                    data = json.loads(body)
                    msgs = data.get("messages") or []
                    if msgs:
                        first_txt = str(msgs[0].get("content", ""))[:256]
                        sticky_key = hashlib.sha1(first_txt.encode("utf-8", errors="ignore")).hexdigest()
            except Exception:
                pass

            if sticky_key:
                primary_idx = int(sticky_key[:8], 16) % len(ups)
                primary = ups[primary_idx]
                others = [u for i, u in enumerate(ups) if i != primary_idx]
                others.sort(key=lambda u: self._stats["per_upstream"].get(u["id"], {}).get("inflight", 0))
                return [primary] + others + fallback

            return sorted(ups, key=lambda u: self._stats["per_upstream"].get(u["id"], {}).get("inflight", 0)) + fallback

    def register_session_endpoint(
        self,
        account_id: str,
        session_name: str,
        tunnel_url: str,
        api_key: str = "",
        model_alias: str = "",
        ctx_size: Optional[int] = None,
        slots: Optional[int] = None,
        vision: Optional[bool] = None,
        quant: str = "",
    ) -> Dict[str, Any]:
        clean = tunnel_url.rstrip("/")
        base_url = clean if clean.endswith("/v1") else f"{clean}/v1"
        uid = f"sess-{account_id}-{session_name}"
        item: Dict[str, Any] = {
            "id": uid,
            "name": f"{session_name} ({account_id})",
            "account_id": account_id,
            "session_name": session_name,
            "base_url": base_url,
            "api_key": api_key,
            "model_alias": model_alias or "Qwen4-35B-A3B-Uncensored",
            "enabled": True,
            "updated_at": now_str(),
        }
        if ctx_size:
            item["ctx_size"] = int(ctx_size)
        if slots:
            item["slots"] = int(slots)
        if vision is not None:
            item["vision"] = bool(vision)
        if quant:
            item["quant"] = quant
        self.store.upsert_upstream(item)
        self.bus.emit("gateway", f"已自动注册/更新网关上游: [{session_name}] -> {base_url}", level="success")
        self.bus.notify("gateway_updated", self.status())
        return item

    def unregister_session_endpoint(self, account_id: str, session_name: str) -> None:
        ups = self.store.get_upstreams()
        new_ups = [u for u in ups if not (u.get("account_id") == account_id and u.get("session_name") == session_name)]
        if len(new_ups) != len(ups):
            self.store.set_upstreams(new_ups)
            self.bus.emit("gateway", f"已自动清理非大模型会话的旧网关上游: [{session_name}] ({account_id})")
            self.bus.notify("gateway_updated", self.status())

    def add_manual_upstream(self, name: str, base_url: str, api_key: str = "", model_alias: str = "") -> Dict[str, Any]:
        clean = base_url.strip().rstrip("/")
        if not clean.endswith("/v1"):
            clean = clean + "/v1"
        item = {
            "id": f"manual-{uuid.uuid4().hex[:8]}",
            "name": name.strip() or clean,
            "account_id": "",
            "session_name": "",
            "base_url": clean,
            "api_key": api_key.strip(),
            "model_alias": model_alias.strip() or "default",
            "enabled": True,
            "updated_at": now_str(),
        }
        self.store.upsert_upstream(item)
        self.bus.emit("gateway", f"已手动添加上游节点: {item['name']} -> {clean}")
        self.bus.notify("gateway_updated", self.status())
        return item

    def test_upstream(self, upstream_id: str) -> Dict[str, Any]:
        ups = [u for u in self.store.get_upstreams() if u.get("id") == upstream_id]
        if not ups:
            return {"ok": False, "error": "上游不存在"}
        u = ups[0]
        base = u["base_url"].rstrip("/")
        root_health = base[:-3] + "/health" if base.endswith("/v1") else base + "/health"
        headers = {"Authorization": f"Bearer {u['api_key']}"} if u.get("api_key") else {}
        t0 = time.monotonic()
        try:
            with httpx.Client(timeout=10.0, follow_redirects=True) as client:
                r = client.get(f"{base}/models", headers=headers)
                dt = int((time.monotonic() - t0) * 1000)
                if r.status_code == 200:
                    self._bump_upstream(upstream_id, latency_ms=dt, status_code=200)
                    models = [m.get("id") for m in r.json().get("data", []) if isinstance(m, dict)]
                    props_info: Dict[str, Any] = {}
                    try:
                        root_props = base[:-3] + "/props" if base.endswith("/v1") else base + "/props"
                        rp = client.get(root_props, headers=headers)
                        if rp.status_code == 200:
                            pd = rp.json()
                            n_ctx = (pd.get("default_generation_settings") or {}).get("n_ctx")
                            if n_ctx:
                                props_info["ctx_size"] = int(n_ctx)
                            if pd.get("total_slots"):
                                props_info["slots"] = int(pd["total_slots"])
                            props_info["vision"] = bool((pd.get("modalities") or {}).get("vision", False))
                            if pd.get("model_alias"):
                                props_info["model_alias"] = str(pd["model_alias"])
                    except Exception:
                        pass
                    if models and "model_alias" not in props_info:
                        props_info["model_alias"] = models[0]
                    if props_info:
                        all_ups = self.store.get_upstreams()
                        for item in all_ups:
                            if item.get("id") == upstream_id:
                                item.update(props_info)
                                break
                        self.store.set_upstreams(all_ups)
                        if u.get("account_id") and u.get("session_name"):
                            self.store.update_session_meta(u["account_id"], u["session_name"], props_info)
                        self.bus.notify("gateway_updated", self.status())
                    return {"ok": True, "status_code": 200, "latency_ms": dt, "models": models, **props_info}
                r2 = client.get(root_health, headers=headers)
                dt = int((time.monotonic() - t0) * 1000)
                self._bump_upstream(upstream_id, latency_ms=dt, status_code=r2.status_code)
                return {"ok": r2.status_code == 200, "status_code": r2.status_code, "latency_ms": dt}
        except Exception as exc:
            self._bump_upstream(upstream_id, status_code=0, error=str(exc))
            return {"ok": False, "error": str(exc)}

    def start(self) -> None:
        gw = self.store.get_config().get("gateway", {})
        if not gw.get("enabled", True):
            return
        host = gw.get("host", "127.0.0.1")
        port = int(gw.get("port", 8888))
        if self._server and self._thread and self._thread.is_alive():
            if self._running_host == host and self._running_port == port:
                return
            self.stop()

        config = uvicorn.Config(self.app, host=host, port=port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        self._running_host = host
        self._running_port = port

        def _serve() -> None:
            try:
                assert self._server is not None
                self._server.run()
            except Exception as exc:
                self.bus.emit("gateway", f"本地 API 网关监听 {host}:{port} 异常: {exc}", level="error")

        self._thread = threading.Thread(target=_serve, daemon=True, name="local-gateway")
        self._thread.start()
        self.bus.emit("gateway", f"本地固定 OpenAI 网关已启动: http://{host}:{port}/v1", level="success")

    def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        self._server = None
        self._thread = None

    def restart(self) -> None:
        self.stop()
        time.sleep(0.3)
        self.start()

    def prune_stale_upstreams(self) -> Dict[str, Any]:
        """Remove dead/stale session upstreams (non-LLM sessions or unreachable tunnels)."""
        ups = self.store.get_upstreams()
        kept: List[Dict[str, Any]] = []
        removed: List[str] = []
        for u in ups:
            aid = u.get("account_id", "")
            sname = u.get("session_name", "")
            # Check session_meta mismatch first
            if aid and sname:
                meta = self.store.get_session_meta(aid, sname)
                if not meta or (meta.get("service_type") and meta.get("service_type") != "llama_server"):
                    removed.append(u.get("name", u["id"]))
                    continue
                cur_url = (meta.get("openai_base_url") or "").rstrip("/")
                if cur_url and cur_url != (u.get("base_url") or "").rstrip("/"):
                    removed.append(u.get("name", u["id"]))
                    continue
            res = self.test_upstream(u["id"])
            if res.get("ok"):
                # Re-fetch updated item after test_upstream enriched props
                fresh = next((x for x in self.store.get_upstreams() if x.get("id") == u["id"]), u)
                kept.append(fresh)
            else:
                removed.append(u.get("name", u["id"]))
        self.store.set_upstreams(kept)
        if removed:
            self.bus.emit("gateway", f"已清理 {len(removed)} 个失效上游: {', '.join(removed)}", level="success")
        self.bus.notify("gateway_updated", self.status())
        return {"ok": True, "removed": removed, "kept_count": len(kept), "gateway": self.status()}

    def _is_upstream_stale(self, u: Dict[str, Any]) -> str:
        aid = u.get("account_id", "")
        sname = u.get("session_name", "")
        if aid and sname:
            meta = self.store.get_session_meta(aid, sname)
            if not meta:
                return "绑定会话已释放"
            stype = meta.get("service_type", "")
            if stype and stype != "llama_server":
                return f"该机器当前运行 {stype}，不是大模型"
            cur_url = (meta.get("openai_base_url") or "").rstrip("/")
            if cur_url and cur_url != (u.get("base_url") or "").rstrip("/"):
                return "隧道地址已过期"
        return ""

    def status(self) -> Dict[str, Any]:
        gw = self.store.get_config().get("gateway", {})
        ups = self.store.get_upstreams()
        local_base = f"http://{gw.get('host', '127.0.0.1')}:{int(gw.get('port', 8888))}/v1"
        gw_key = gw.get("api_key", "")
        with self._lock:
            per = json.loads(json.dumps(self._stats["per_upstream"]))
            enriched = []
            stale_count = 0
            for u in ups:
                stale_reason = self._is_upstream_stale(u)
                if stale_reason and u.get("enabled", True):
                    stale_count += 1
                # Backfill ctx/vision from session_meta if missing on upstream record
                ctx_val = u.get("ctx_size")
                slots_val = u.get("slots")
                vis_val = u.get("vision")
                quant_val = u.get("quant", "")
                if u.get("account_id") and u.get("session_name") and not stale_reason:
                    meta = self.store.get_session_meta(u["account_id"], u["session_name"])
                    if not ctx_val and meta.get("ctx_size"):
                        ctx_val = meta["ctx_size"]
                    if not slots_val and meta.get("slots"):
                        slots_val = meta["slots"]
                    if vis_val is None and meta.get("vision") is not None:
                        vis_val = meta["vision"]
                    if not quant_val and meta.get("quant"):
                        quant_val = meta["quant"]
                enriched.append({
                    **u,
                    "ctx_size": ctx_val,
                    "slots": slots_val,
                    "vision": vis_val,
                    "quant": quant_val,
                    "stale_reason": stale_reason,
                    "stats": per.get(u["id"], {}),
                })

            # Build client configuration cheat-sheet from primary healthy/active upstream
            active_non_stale = [u for u in enriched if u.get("enabled", True) and not u.get("stale_reason")]
            primary = active_non_stale[0] if active_non_stale else None
            ctx_total = int(primary["ctx_size"]) if (primary and primary.get("ctx_size")) else None
            if ctx_total:
                # Share the window with the input. This is a budget, not a generation limit.
                rec_out = min(ctx_total // 2, 524288)
                rec_in = ctx_total - rec_out
            else:
                rec_out = None
                rec_in = None

            client_guide = {
                "provider": "OpenAI Compatible",
                "base_url": local_base,
                "api_key": gw_key,
                "model_id": (primary.get("model_alias") if primary else None) or gw.get("default_model", "Qwen4-35B-A3B-Uncensored"),
                "ctx_size": ctx_total,
                "recommended_max_input": rec_in,
                "recommended_max_output": rec_out,
                "slots": primary.get("slots") if primary else None,
                "vision": primary.get("vision") if primary else None,
                "quant": primary.get("quant", "") if primary else "",
                "tools": primary.get("tools") if primary else None,
                "streaming": primary.get("streaming") if primary else None,
                "has_active_upstream": bool(active_non_stale),
                "stale_warning_count": stale_count,
            }
            return {
                "running": bool(self._thread and self._thread.is_alive()),
                "enabled": bool(gw.get("enabled", True)),
                "host": gw.get("host", "127.0.0.1"),
                "port": int(gw.get("port", 8888)),
                "local_base_url": local_base,
                "api_key": gw_key,
                "strategy": gw.get("strategy", "sticky_least_busy"),
                "targeted_status": True,
                "default_model": gw.get("default_model", "Qwen4-35B-A3B-Uncensored"),
                "total_requests": self._stats["total_requests"],
                "active_streams": self._stats["active_streams"],
                "failed_requests": self._stats["failed_requests"],
                "upstreams": enriched,
                "client_guide": client_guide,
            }
