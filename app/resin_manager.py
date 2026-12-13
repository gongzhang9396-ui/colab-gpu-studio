from __future__ import annotations

import base64
import json
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

import httpx
import yaml

from .config import APP_ROOT, DATA_DIR, AppStore, EventBus, now_str
from .ip_quality import IPQualityInspector, classify_ip_record, extract_declared_country

RESIN_BIN_PATH = APP_ROOT / "bin" / "resin.exe"
RESIN_DATA_DIR = DATA_DIR / "resin"

SUPPORTED_CLASH_TYPES = {
    "ss",
    "shadowsocks",
    "socks",
    "socks4",
    "socks4a",
    "socks5",
    "http",
    "https",
    "vmess",
    "vless",
    "trojan",
    "wireguard",
    "wg",
    "hysteria",
    "hysteria2",
    "hy2",
    "tuic",
    "anytls",
    "ssh",
}

SINGBOX_NON_PROXY_TYPES = {"direct", "block", "dns", "selector", "urltest"}

INFO_NODE_PATTERN = re.compile(
    r"(剩余流量|套餐到期|过期时间|到期时间|下次重置|流量重置|距离下次|最新官网|防止失联|订阅更新|过期提醒|续费通知|Traffic\s*:|Expire\s*:)",
    re.IGNORECASE,
)

URI_SCHEME_RE = re.compile(
    r"^(vless|vmess|trojan|ss|ssr|hysteria|hysteria2|hy2|tuic|socks|socks5|http|https|anytls|wg|wireguard)://",
    re.IGNORECASE,
)


def _extract_clash_proxies_fallback(raw_text: str) -> Optional[List[Dict[str, Any]]]:
    """Fallback extractor if a Clash YAML contains non-standard anchors in rules/proxy-groups."""
    lines = raw_text.splitlines()
    start_idx = None
    for i, ln in enumerate(lines):
        if re.match(r"^\s*proxies\s*:\s*(#.*)?$", ln):
            start_idx = i
            break
    if start_idx is None:
        return None
    block = [lines[start_idx]]
    for ln in lines[start_idx + 1 :]:
        # Stop at next top-level YAML key (column 0, not comment/blank/list item)
        if ln and not ln[0].isspace() and not ln.lstrip().startswith("#") and not ln.lstrip().startswith("-"):
            break
        block.append(ln)
    try:
        parsed = yaml.safe_load("\n".join(block))
        if isinstance(parsed, dict) and isinstance(parsed.get("proxies"), list):
            return parsed["proxies"]
    except Exception:
        return None
    return None


def sanitize_subscription_content(
    raw_text: str,
    filter_info_nodes: bool = True,
) -> Tuple[str, Dict[str, Any]]:
    """
    Smart preprocessor for imported proxy files (Clash YAML with or without extension,
    sing-box JSON, URI list, or Base64 subscription):
      - Strips bloated Clash client sections (`dns`, `tun`, `proxy-groups`, `rules`, etc.)
        so large configs stay tiny and well below Resin's 1 MiB API limit.
      - Drops unsupported proprietary protocols (e.g. `macc`, `ssr`) cleanly and reports them.
      - Optionally filters dummy traffic/expiry info rows (`剩余流量`, `套餐到期`, etc.).
    """
    text = (raw_text or "").lstrip("\ufeff").strip()
    raw_bytes = len(text.encode("utf-8", errors="replace"))
    stats: Dict[str, Any] = {
        "format": "raw",
        "raw_bytes": raw_bytes,
        "clean_bytes": raw_bytes,
        "total_found": 0,
        "kept": 0,
        "skipped_info": 0,
        "skipped_unsupported": 0,
        "unsupported_types": {},
        "protocol_counts": {},
    }
    if not text:
        return "", stats

    # 1. Try sing-box JSON (`{"outbounds": [...]}`)
    if text.startswith("{"):
        try:
            jdoc = json.loads(text)
            if isinstance(jdoc, dict) and isinstance(jdoc.get("outbounds"), list):
                kept_ob: List[Dict[str, Any]] = []
                proto_counts: Dict[str, int] = {}
                unsup: Dict[str, int] = {}
                total = 0
                skipped_info = 0
                skipped_unsup = 0
                for ob in jdoc["outbounds"]:
                    if not isinstance(ob, dict):
                        continue
                    otype = str(ob.get("type", "")).strip().lower()
                    if otype in SINGBOX_NON_PROXY_TYPES:
                        continue
                    total += 1
                    tag = str(ob.get("tag", ""))
                    if filter_info_nodes and INFO_NODE_PATTERN.search(tag):
                        skipped_info += 1
                        continue
                    if otype and otype not in SUPPORTED_CLASH_TYPES:
                        skipped_unsup += 1
                        unsup[otype] = unsup.get(otype, 0) + 1
                        continue
                    kept_ob.append(ob)
                    proto_counts[otype or "unknown"] = proto_counts.get(otype or "unknown", 0) + 1
                if kept_ob:
                    cleaned = json.dumps({"outbounds": kept_ob}, ensure_ascii=False)
                    stats.update({
                        "format": "singbox_json",
                        "clean_bytes": len(cleaned.encode("utf-8")),
                        "total_found": total,
                        "kept": len(kept_ob),
                        "skipped_info": skipped_info,
                        "skipped_unsupported": skipped_unsup,
                        "unsupported_types": unsup,
                        "protocol_counts": proto_counts,
                    })
                    return cleaned, stats
        except Exception:
            pass

    # 2. Try Clash / Mihomo YAML (contains `proxies:`)
    if re.search(r"(?m)^\s*proxies\s*:", text):
        proxies_list: Optional[List[Any]] = None
        try:
            doc = yaml.safe_load(text)
            if isinstance(doc, dict) and isinstance(doc.get("proxies"), list):
                proxies_list = doc["proxies"]
        except Exception:
            proxies_list = _extract_clash_proxies_fallback(text)

        if proxies_list is not None:
            kept: List[Dict[str, Any]] = []
            proto_counts: Dict[str, int] = {}
            unsup: Dict[str, int] = {}
            total = 0
            skipped_info = 0
            skipped_unsup = 0
            for p in proxies_list:
                if not isinstance(p, dict):
                    continue
                total += 1
                name = str(p.get("name", ""))
                ptype = str(p.get("type", "")).strip().lower()
                if filter_info_nodes and INFO_NODE_PATTERN.search(name):
                    skipped_info += 1
                    continue
                if ptype not in SUPPORTED_CLASH_TYPES:
                    skipped_unsup += 1
                    key = ptype or "unknown"
                    unsup[key] = unsup.get(key, 0) + 1
                    continue
                kept.append(p)
                proto_counts[ptype] = proto_counts.get(ptype, 0) + 1

            cleaned = yaml.safe_dump({"proxies": kept}, allow_unicode=True, sort_keys=False) if kept else ""
            stats.update({
                "format": "clash_yaml",
                "clean_bytes": len(cleaned.encode("utf-8")),
                "total_found": total,
                "kept": len(kept),
                "skipped_info": skipped_info,
                "skipped_unsupported": skipped_unsup,
                "unsupported_types": unsup,
                "protocol_counts": proto_counts,
            })
            return cleaned, stats

    # 3. Try plain URI lines (or Base64-encoded URI lines)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    is_uri_list = any(URI_SCHEME_RE.match(ln) for ln in lines[:10])
    decoded_from_b64 = False
    if not is_uri_list and len(lines) <= 4:
        compact = "".join(lines)
        try:
            pad = "=" * ((4 - len(compact) % 4) % 4)
            decoded = base64.b64decode(compact + pad).decode("utf-8", errors="ignore").strip()
            dlines = [ln.strip() for ln in decoded.splitlines() if ln.strip()]
            if dlines and any(URI_SCHEME_RE.match(ln) for ln in dlines[:10]):
                lines = dlines
                is_uri_list = True
                decoded_from_b64 = True
        except Exception:
            pass

    if is_uri_list:
        kept_lines: List[str] = []
        proto_counts: Dict[str, int] = {}
        unsup: Dict[str, int] = {}
        total = 0
        skipped_info = 0
        skipped_unsup = 0
        for ln in lines:
            m = URI_SCHEME_RE.match(ln)
            if not m:
                continue
            total += 1
            scheme = m.group(1).lower()
            if scheme == "ssr":
                skipped_unsup += 1
                unsup["ssr"] = unsup.get("ssr", 0) + 1
                continue
            frag = unquote(ln.split("#", 1)[1]) if "#" in ln else ""
            if filter_info_nodes and frag and INFO_NODE_PATTERN.search(frag):
                skipped_info += 1
                continue
            kept_lines.append(ln)
            proto_counts[scheme] = proto_counts.get(scheme, 0) + 1
        cleaned = "\n".join(kept_lines)
        stats.update({
            "format": "base64_uris" if decoded_from_b64 else "uri_list",
            "clean_bytes": len(cleaned.encode("utf-8")),
            "total_found": total,
            "kept": len(kept_lines),
            "skipped_info": skipped_info,
            "skipped_unsupported": skipped_unsup,
            "unsupported_types": unsup,
            "protocol_counts": proto_counts,
        })
        return cleaned, stats

    return text, stats

# Default built-in Region Platforms auto-created inside embedded Resin
PRESET_REGION_PLATFORMS: List[Dict[str, Any]] = [
    {"name": "US", "label": "🇺🇸 美国大区 (G4/H100/A100 货最足)", "regions": ["us"]},
    {"name": "SG", "label": "🇸🇬 新加坡 (亚洲低延迟首选)", "regions": ["sg"]},
    {"name": "JP", "label": "🇯🇵 日本 (亚洲低延迟)", "regions": ["jp"]},
    {"name": "TW", "label": "🇹🇼 台湾 (亚洲低延迟)", "regions": ["tw"]},
    {"name": "HK", "label": "🇭🇰 香港出口", "regions": ["hk"]},
    {"name": "EU", "label": "🇪🇺 欧洲大区 (德/荷/英/法/比)", "regions": ["de", "nl", "gb", "fr", "be", "ch", "fi", "pl", "ie", "it"]},
    {"name": "ASIA", "label": "🌏 亚洲全区混合 (新/日/台/港/韩)", "regions": ["sg", "jp", "tw", "hk", "kr"]},
]


class ResinManager:
    """Manages the embedded `bin/resin.exe` proxy-pool daemon & wraps Resin v1.4.1 Control Plane API."""

    def __init__(self, store: AppStore, bus: EventBus) -> None:
        self.store = store
        self.bus = bus
        self.inspector = IPQualityInspector()
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._started_at: str = ""
        self._last_error: str = ""

    def _cfg(self) -> Dict[str, Any]:
        return self.store.get_config().get("proxy", {})

    def base_url(self) -> str:
        c = self._cfg()
        host = c.get("resin_host", "127.0.0.1")
        port = int(c.get("resin_port", 2260))
        return f"http://{host}:{port}"

    def _headers(self) -> Dict[str, str]:
        tok = self._cfg()["resin_admin_token"].strip()
        return {"Authorization": f"Bearer {tok}"} if tok else {}

    def _client(self, timeout: float = 10.0) -> httpx.Client:
        # Always bypass system proxy when talking to local Resin on 127.0.0.1!
        return httpx.Client(base_url=self.base_url(), headers=self._headers(), timeout=timeout, trust_env=False)

    def is_binary_ready(self) -> bool:
        return RESIN_BIN_PATH.is_file()

    def is_running(self) -> bool:
        try:
            with self._client(timeout=1.5) as c:
                r = c.get("/healthz")
                if r.status_code == 200:
                    return True
                # Fallback check if /api/v1/platforms answers
                r2 = c.get("/api/v1/platforms")
                return r2.status_code in (200, 401)
        except Exception:
            return False

    def start(self) -> Dict[str, Any]:
        with self._lock:
            if self.is_running():
                return {"ok": True, "message": "内置 Resin 代理池引擎已在运行"}
            if not self.is_binary_ready():
                self._last_error = f"未找到内置内核 {RESIN_BIN_PATH}"
                return {"ok": False, "message": self._last_error}

            c = self._cfg()
            host = c.get("resin_host", "127.0.0.1")
            port = int(c.get("resin_port", 2260))
            admin_tok = c["resin_admin_token"].strip()
            proxy_tok = c["resin_proxy_token"].strip()

            cache_dir = RESIN_DATA_DIR / "cache"
            state_dir = RESIN_DATA_DIR / "state"
            log_dir = RESIN_DATA_DIR / "log"
            for d in (cache_dir, state_dir, log_dir):
                d.mkdir(parents=True, exist_ok=True)

            env = dict(os.environ)
            env["RESIN_LISTEN_ADDRESS"] = host
            env["RESIN_PORT"] = str(port)
            env["RESIN_CACHE_DIR"] = str(cache_dir)
            env["RESIN_STATE_DIR"] = str(state_dir)
            env["RESIN_LOG_DIR"] = str(log_dir)
            env["RESIN_ADMIN_TOKEN"] = admin_tok
            env["RESIN_PROXY_TOKEN"] = proxy_tok
            env["RESIN_DEFAULT_PLATFORM_STICKY_TTL"] = "168h"
            env["RESIN_PROBE_CONCURRENCY"] = "128"

            stdout_log = open(log_dir / "resin_stdout.log", "ab")
            try:
                self._proc = subprocess.Popen(
                    [str(RESIN_BIN_PATH)],
                    cwd=str(RESIN_DATA_DIR),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=stdout_log,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except Exception as exc:
                self._last_error = str(exc)
                self.bus.emit("proxy", f"启动内置 Resin 内核失败: {exc}", level="error")
                return {"ok": False, "message": str(exc)}

            # Wait up to 8s for HTTP readiness
            ready = False
            for _ in range(32):
                time.sleep(0.25)
                if self._proc.poll() is not None:
                    self._last_error = f"Resin 进程提前退出 (code={self._proc.returncode})"
                    break
                if self.is_running():
                    ready = True
                    break

            if ready:
                self._started_at = now_str()
                self._last_error = ""
                self.bus.emit("proxy", f"内置 Resin 代理池引擎已就绪: {self.base_url()}", level="success")
                def _post_init() -> None:
                    self.ensure_preset_platforms()
                    self.sync_all_account_platforms()
                threading.Thread(target=_post_init, daemon=True).start()
                return {"ok": True, "url": self.base_url()}
            else:
                self.bus.emit("proxy", f"内置 Resin 启动未就绪: {self._last_error}", level="error")
                return {"ok": False, "message": self._last_error or "启动超时"}

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                    self._proc.wait(timeout=4)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
            self._proc = None
            self.bus.emit("proxy", "内置 Resin 代理池引擎已停止。")
            return {"ok": True}

    def build_proxy_url(self, platform_name: str = "Default", account_id: str = "default") -> str:
        """Build standard Resin sticky HTTP proxy URL: http://Platform.Account:Token@127.0.0.1:2260"""
        c = self._cfg()
        host = c.get("resin_host", "127.0.0.1")
        port = int(c.get("resin_port", 2260))
        tok = c["resin_proxy_token"].strip()
        plat = (platform_name or "Default").strip()
        acc = (account_id or "default").strip().replace(".", "_")
        user = f"{plat}.{acc}" if acc else plat
        if tok:
            return f"http://{user}:{tok}@{host}:{port}"
        return f"http://{user}@{host}:{port}"

    # ---- Resin REST API wrappers ----
    def list_subscriptions(self) -> List[Dict[str, Any]]:
        if not self.is_running():
            return []
        try:
            with self._client() as c:
                r = c.get("/api/v1/subscriptions", params={"limit": 200, "offset": 0})
                if r.status_code == 200:
                    data = r.json()
                    items = data.get("items", data) if isinstance(data, dict) else data
                    if isinstance(items, list):
                        # Strip bulky/sensitive raw content before sending to UI
                        return [{k: v for k, v in s.items() if k != "content"} if isinstance(s, dict) else s for s in items]
        except Exception:
            pass
        return []

    def add_subscription(
        self,
        name: str,
        source_type: str = "remote",
        url: str = "",
        content: str = "",
        update_interval: str = "1h",
        filter_info_nodes: bool = True,
    ) -> Dict[str, Any]:
        if not self.is_running():
            st = self.start()
            if not st.get("ok"):
                return st

        import_report: Optional[Dict[str, Any]] = None
        clean_content = content
        if source_type == "local":
            clean_content, import_report = sanitize_subscription_content(content, filter_info_nodes=filter_info_nodes)
            if not clean_content.strip():
                if import_report and import_report.get("total_found", 0) > 0:
                    unsup = import_report.get("unsupported_types") or {}
                    return {
                        "ok": False,
                        "message": f"解析到 {import_report['total_found']} 条节点，但全部被过滤或属于不支持的协议 ({unsup})",
                        "import_report": import_report,
                    }
                return {"ok": False, "message": "文件内容为空或未能识别出有效代理节点", "import_report": import_report}
            if update_interval == "1h":
                update_interval = "24h"

        payload: Dict[str, Any] = {
            "name": name.strip() or "机场订阅",
            "source_type": source_type,
            "enabled": True,
            "update_interval": update_interval,
        }
        if source_type == "local":
            payload["content"] = clean_content
        else:
            payload["url"] = url.strip()

        try:
            with self._client(timeout=25.0) as c:
                r = c.post("/api/v1/subscriptions", json=payload)
                if r.status_code in (200, 201):
                    sub = r.json()
                    sid = sub.get("id", "")
                    # CRITICAL: Resin v1.4.1 does NOT immediately refresh newly created subscriptions!
                    # Trigger immediate refresh so local & remote nodes parse and start probing right away.
                    if sid:
                        try:
                            c.post(f"/api/v1/subscriptions/{sid}/actions/refresh")
                        except Exception:
                            pass
                        # Brief wait for instant local parse count to appear
                        time.sleep(0.35 if source_type == "local" else 0.8)
                        try:
                            g = c.get("/api/v1/subscriptions", params={"page_size": 100})
                            if g.status_code == 200:
                                items = g.json().get("items", [])
                                updated = next((x for x in items if x.get("id") == sid), None)
                                if updated:
                                    sub = updated
                        except Exception:
                            pass

                    self.ensure_preset_platforms()
                    msg = f"已导入订阅 [{sub.get('name', name)}]"
                    if import_report and import_report.get("format") != "raw":
                        parts = [f"提取 {import_report.get('kept', 0)} 个节点"]
                        if import_report.get("skipped_info"):
                            parts.append(f"过滤 {import_report['skipped_info']} 条流量/到期提示")
                        if import_report.get("skipped_unsupported"):
                            ut = ", ".join(f"{k}×{v}" for k, v in (import_report.get("unsupported_types") or {}).items())
                            parts.append(f"跳过不支持协议 {import_report['skipped_unsupported']} 个 ({ut})")
                        if sub.get("node_count"):
                            parts.append(f"Resin 去重入库 {sub['node_count']} 个")
                        msg += f"（{' · '.join(parts)}），正在后台并发测速分大区..."
                    else:
                        msg += "，Resin 正在后台拉取并测速筛选节点..."
                    self.bus.emit("proxy", msg, level="success")
                    return {"ok": True, "subscription": sub, "import_report": import_report, "message": msg}
                return {"ok": False, "message": f"Resin 返回 HTTP {r.status_code}: {r.text[:240]}", "import_report": import_report}
        except Exception as exc:
            return {"ok": False, "message": str(exc), "import_report": import_report}

    def delete_subscription(self, sub_id: str) -> Dict[str, Any]:
        try:
            with self._client() as c:
                r = c.delete(f"/api/v1/subscriptions/{sub_id}")
                return {"ok": r.status_code in (200, 204), "status": r.status_code}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def refresh_subscription(self, sub_id: str) -> Dict[str, Any]:
        try:
            with self._client(timeout=30.0) as c:
                for path in (f"/api/v1/subscriptions/{sub_id}/actions/refresh", f"/api/v1/subscriptions/{sub_id}/refresh"):
                    r = c.post(path)
                    if r.status_code in (200, 202, 204):
                        self.bus.emit("proxy", f"已触发订阅 {sub_id[:8]} 节点刷新与健康检测。")
                        return {"ok": True}
                return {"ok": False, "message": f"刷新失败 (HTTP {r.status_code})"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def list_platforms(self) -> List[Dict[str, Any]]:
        if not self.is_running():
            return []
        try:
            with self._client() as c:
                r = c.get("/api/v1/platforms", params={"limit": 200, "offset": 0})
                if r.status_code == 200:
                    data = r.json()
                    return data.get("items", data) if isinstance(data, dict) else data
        except Exception:
            pass
        return []

    def ensure_preset_platforms(self) -> Dict[str, Any]:
        """Auto-create US / SG / JP / TW / HK / EU / ASIA region platforms in Resin if missing."""
        if not self.is_running():
            return {"ok": False, "message": "Resin 未运行"}
        existing = {p.get("name", "").upper(): p for p in self.list_platforms()}
        created: List[str] = []
        with self._client() as c:
            for item in PRESET_REGION_PLATFORMS:
                if item["name"].upper() in existing:
                    continue
                payload = {
                    "name": item["name"],
                    "region_filters": item["regions"],
                    "sticky_ttl": "168h",
                    "allocation_policy": "BALANCED",
                }
                try:
                    r = c.post("/api/v1/platforms", json=payload)
                    if r.status_code in (200, 201):
                        created.append(item["name"])
                except Exception:
                    pass
        if created:
            self.bus.emit("proxy", f"已在内置 Resin 自动初始化地区大区池: {', '.join(created)}", level="success")
        return {"ok": True, "created": created, "platforms": self.list_platforms()}

    @staticmethod
    def account_platform_name(account_id: str) -> str:
        safe = re.sub(r"[^a-zA-Z0-9_]", "_", (account_id or "default").strip())
        return f"ACC_{safe}"

    def list_nodes(self, healthy_only: bool = False) -> List[Dict[str, Any]]:
        if not self.is_running():
            return []
        all_items: List[Dict[str, Any]] = []
        try:
            with self._client(timeout=15.0) as c:
                offset = 0
                limit = 200
                for _ in range(30):
                    r = c.get("/api/v1/nodes", params={"limit": limit, "offset": offset})
                    if r.status_code != 200:
                        break
                    data = r.json()
                    items = data.get("items", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
                    if not items:
                        break
                    all_items.extend(items)
                    offset += len(items)
                    total = int(data.get("total", len(all_items)) or 0) if isinstance(data, dict) else len(all_items)
                    if len(all_items) >= total:
                        break
        except Exception:
            pass
        if healthy_only:
            all_items = [n for n in all_items if n.get("egress_ip") and not n.get("circuit_open_since") and n.get("enabled", True)]
        return all_items

    def list_enriched_nodes(self, scan_missing: bool = False, force_scan: bool = False) -> Dict[str, Any]:
        """Return all Resin nodes enriched with IP quality attributes (residential/IDC/native/broadcast) & account bindings."""
        raw_nodes = self.list_nodes(healthy_only=False)
        healthy_ips = [str(n.get("egress_ip") or "").strip() for n in raw_nodes if n.get("egress_ip")]

        raw_ip_map: Dict[str, Dict[str, Any]] = {}
        if (scan_missing or force_scan) and healthy_ips:
            raw_ip_map = self.inspector.inspect_ips(healthy_ips, force=force_scan)
        else:
            for ip in healthy_ips:
                cached = self.inspector.get_cached_raw(ip)
                if cached:
                    raw_ip_map[ip] = cached

        bindings = self._cfg().get("account_bindings") or {}
        acc_names = {a["id"]: a.get("name", a["id"]) for a in self.store.list_accounts()}
        tag_to_accs: Dict[str, List[Dict[str, str]]] = {}
        for aid, b in bindings.items():
            if isinstance(b, dict) and b.get("mode") == "nodes":
                for tag in (b.get("node_tags") or []):
                    tag_to_accs.setdefault(tag, []).append({"id": aid, "name": acc_names.get(aid, aid)})

        enriched: List[Dict[str, Any]] = []
        stats = {
            "total": len(raw_nodes),
            "healthy": 0,
            "scanned": 0,
            "residential": 0,
            "mobile": 0,
            "datacenter": 0,
            "proxy_vpn": 0,
            "native": 0,
            "broadcast": 0,
            "countries": {},
        }

        for n in raw_nodes:
            tag = str(n.get("display_tag") or "")
            ip = str(n.get("egress_ip") or "").strip()
            healthy = bool(ip and not n.get("circuit_open_since") and n.get("enabled", True))
            lat = n.get("reference_latency_ms")
            lat_ms = int(round(float(lat))) if isinstance(lat, (int, float)) and lat > 0 else None
            region_cc = str(n.get("region") or "").upper()

            qual: Optional[Dict[str, Any]] = None
            if ip and ip in raw_ip_map:
                qual = classify_ip_record(raw_ip_map[ip], display_tag=tag, latency_ms=lat_ms)
                if not region_cc and qual.get("country_code"):
                    region_cc = qual["country_code"]

            if healthy:
                stats["healthy"] += 1
                if region_cc:
                    stats["countries"][region_cc] = stats["countries"].get(region_cc, 0) + 1
                if qual:
                    stats["scanned"] += 1
                    it = qual["ip_type"]
                    if it in stats:
                        stats[it] += 1
                    if qual["is_native"]:
                        stats["native"] += 1
                    if qual["is_broadcast"]:
                        stats["broadcast"] += 1

            sub_name = tag.split("/", 1)[0] if "/" in tag else ""
            node_name = tag.split("/", 1)[1] if "/" in tag else tag
            enriched.append({
                "node_hash": n.get("node_hash", ""),
                "display_tag": tag,
                "subscription_name": sub_name,
                "node_name": node_name,
                "healthy": healthy,
                "egress_ip": ip,
                "region": region_cc or extract_declared_country(tag),
                "latency_ms": lat_ms,
                "failure_count": int(n.get("failure_count", 0) or 0),
                "quality": qual,
                "assigned_accounts": tag_to_accs.get(tag, []),
            })

        enriched.sort(
            key=lambda x: (
                0 if x["healthy"] else 1,
                -(x["quality"]["quality_score"] if x.get("quality") else 0),
                x["latency_ms"] if x["latency_ms"] is not None else 99999,
                x["display_tag"],
            )
        )
        return {"ok": True, "nodes": enriched, "stats": stats}

    def sync_account_platform(self, account_id: str, binding: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Create, update, or remove a dedicated Resin Platform (ACC_<id>) matching an account's exact chosen nodes."""
        if not self.is_running():
            return {"ok": False, "message": "Resin 未运行", "routable_node_count": 0}
        b = binding if binding is not None else (self._cfg().get("account_bindings") or {}).get(account_id, {})
        pname = self.account_platform_name(account_id)
        plats = {p.get("name", "").upper(): p for p in self.list_platforms()}
        existing = plats.get(pname.upper())

        if (b.get("mode") or "global") == "nodes" and b.get("node_tags"):
            tags = [str(t).strip() for t in b.get("node_tags", []) if str(t).strip()]
            pat = "^(?:" + "|".join(re.escape(t) for t in tags) + ")$"
            payload = {
                "name": pname,
                "regex_filters": [pat],
                "region_filters": [],
                "sticky_ttl": "168h",
                "allocation_policy": "BALANCED",
            }
            try:
                with self._client() as c:
                    if existing and existing.get("id"):
                        r = c.patch(f"/api/v1/platforms/{existing['id']}", json=payload)
                    else:
                        r = c.post("/api/v1/platforms", json=payload)
                    if r.status_code in (200, 201):
                        pdata = r.json()
                        cnt = int(pdata.get("routable_node_count", 0) or 0)
                        return {"ok": True, "platform_name": pname, "routable_node_count": cnt, "platform": pdata}
                    return {"ok": False, "message": f"Resin HTTP {r.status_code}: {r.text[:180]}", "routable_node_count": 0}
            except Exception as exc:
                return {"ok": False, "message": str(exc), "routable_node_count": 0}
        else:
            if existing and existing.get("id"):
                try:
                    with self._client() as c:
                        c.delete(f"/api/v1/platforms/{existing['id']}")
                except Exception:
                    pass
            return {"ok": True, "platform_name": pname, "routable_node_count": 0}

    def sync_all_account_platforms(self) -> None:
        bindings = self._cfg().get("account_bindings") or {}
        for aid, b in bindings.items():
            if isinstance(b, dict) and b.get("mode") == "nodes" and b.get("node_tags"):
                self.sync_account_platform(aid, b)

    def set_account_binding(
        self,
        account_id: str,
        mode: str = "global",
        node_tags: Optional[List[str]] = None,
        regions: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Persist per-account IP pool binding and immediately sync dedicated Resin Platform."""
        clean_mode = (mode or "global").strip().lower()
        if clean_mode not in ("global", "regions", "nodes", "system"):
            clean_mode = "global"
        clean_tags = [str(t).strip() for t in (node_tags or []) if str(t).strip()]
        clean_regs = [str(r).strip().upper() for r in (regions or []) if str(r).strip()]
        if clean_mode == "nodes" and not clean_tags:
            return {"ok": False, "message": "请至少勾选 1 个节点再绑定给该账号"}
        if clean_mode == "regions" and not clean_regs:
            return {"ok": False, "message": "请至少选择 1 个专属大区"}

        binding = {
            "mode": clean_mode,
            "node_tags": clean_tags if clean_mode == "nodes" else [],
            "regions": clean_regs if clean_mode == "regions" else [],
            "platform_name": self.account_platform_name(account_id) if clean_mode == "nodes" else "",
            "updated_at": now_str(),
        }
        cur_bindings = dict(self._cfg().get("account_bindings") or {})
        cur_bindings[account_id] = binding
        self.store.update_config({"proxy": {"account_bindings": cur_bindings}})

        sync_res = self.sync_account_platform(account_id, binding) if self.is_running() else {"ok": True, "routable_node_count": 0}
        acc_name = self.store.get_account(account_id).get("name", account_id)
        if clean_mode == "nodes":
            self.bus.emit(
                "proxy",
                f"🎯 已为账号 [{acc_name}] 绑定专属自选节点池（勾选 {len(clean_tags)} 个，当前健康可用 {sync_res.get('routable_node_count', 0)} 个）！",
                level="success",
            )
        elif clean_mode == "regions":
            self.bus.emit("proxy", f"🎯 已为账号 [{acc_name}] 绑定专属大区出口: {', '.join(clean_regs)}", level="success")
        elif clean_mode == "system":
            self.bus.emit("proxy", f"账号 [{acc_name}] 已设为直连本机系统网络（不走 Resin）。")
        else:
            self.bus.emit("proxy", f"账号 [{acc_name}] 已恢复跟随全局大区池。")
        return {"ok": True, "binding": binding, "sync": sync_res}

    def resolve_account_proxy_url(self, account_id: str) -> Optional[str]:
        """
        Single source of truth for an account's sticky Resin proxy URL (used by daily traffic & account IP probe).
        STRICTLY respects per-account binding or selected_regions — NEVER silently leaks to 'Default' (HK)!
        """
        c = self._cfg()
        if (c.get("mode") or "system").lower() != "resin" or not self.is_running():
            return None
        binding = (c.get("account_bindings") or {}).get(account_id) or {}
        b_mode = (binding.get("mode") or "global").lower()
        if b_mode == "system":
            return None

        plat_counts = {p.get("name", "").upper(): int(p.get("routable_node_count", 0) or 0) for p in self.list_platforms()}
        if b_mode == "nodes" and binding.get("node_tags"):
            pname = self.account_platform_name(account_id)
            if plat_counts.get(pname.upper(), 0) == 0:
                self.sync_account_platform(account_id, binding)
                plat_counts = {p.get("name", "").upper(): int(p.get("routable_node_count", 0) or 0) for p in self.list_platforms()}
            if plat_counts.get(pname.upper(), 0) > 0:
                return self.build_proxy_url(pname, account_id)

        regs = binding.get("regions") if (b_mode == "regions" and binding.get("regions")) else (c.get("selected_regions") or ["US"])
        for reg in regs:
            rname = str(reg).strip()
            if rname and plat_counts.get(rname.upper(), 0) > 0:
                return self.build_proxy_url(rname, account_id)
        return None

    def probe_egress_ip(self, proxy_url: Optional[str] = None, bypass_system: bool = False) -> Dict[str, Any]:
        """Detect real outbound IP, country, city, IP quality type & latency through a specific proxy."""
        t0 = time.monotonic()
        try:
            kwargs: Dict[str, Any] = {"timeout": 10.0, "follow_redirects": True}
            if proxy_url:
                kwargs["proxy"] = proxy_url
                kwargs["trust_env"] = False
            elif bypass_system:
                kwargs["trust_env"] = False
            else:
                kwargs["trust_env"] = True

            with httpx.Client(**kwargs) as c:
                for url in (
                    "http://ip-api.com/json/?fields=status,country,countryCode,regionName,city,query,isp,org,as,asname,mobile,proxy,hosting",
                    "https://ipinfo.io/json",
                ):
                    try:
                        r = c.get(url)
                        if r.status_code == 200:
                            d = r.json()
                            if d.get("status") == "fail":
                                continue
                            dt_ms = int((time.monotonic() - t0) * 1000)
                            ip = d.get("ip") or d.get("query") or ""
                            cc = (d.get("country") if len(str(d.get("country", ""))) == 2 else d.get("countryCode")) or ""
                            city = d.get("city") or d.get("regionName") or ""
                            org = d.get("org") or d.get("isp") or ""
                            qual = classify_ip_record(d, latency_ms=dt_ms) if ip else None
                            return {
                                "ok": True,
                                "ip": ip,
                                "country": cc.upper(),
                                "city": city,
                                "org": org,
                                "ip_type_label": qual["ip_type_label"] if qual else "",
                                "native_label": qual["native_label"] if qual else "",
                                "latency_ms": dt_ms,
                                "checked_at": now_str(),
                            }
                    except Exception:
                        continue
            return {"ok": False, "error": "出口 IP 探测服务不可达"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:180]}

    def status(self) -> Dict[str, Any]:
        c = self._cfg()
        running = self.is_running()
        subs = self.list_subscriptions() if running else []
        plats = self.list_platforms() if running else []
        total_nodes = sum(int(s.get("node_count", 0) or 0) for s in subs)
        healthy_nodes = sum(int(s.get("healthy_node_count", 0) or 0) for s in subs)
        plat_map = {p.get("name", "").upper(): p for p in plats}
        region_presets = []
        for item in PRESET_REGION_PLATFORMS:
            p = plat_map.get(item["name"].upper(), {})
            region_presets.append({
                "name": item["name"],
                "label": item["label"],
                "regions": item["regions"],
                "routable_nodes": int(p.get("routable_node_count", 0) or 0),
                "exists": bool(p),
            })

        bindings = c.get("account_bindings") or {}
        selected_global = c.get("selected_regions", ["US"])
        account_pool_summary = []
        for acc in self.store.list_accounts():
            aid = acc["id"]
            b = bindings.get(aid) or {}
            b_mode = (b.get("mode") or "global").lower()
            pname = self.account_platform_name(aid)
            if b_mode == "nodes" and b.get("node_tags"):
                p_obj = plat_map.get(pname.upper(), {})
                cnt = int(p_obj.get("routable_node_count", 0) or 0)
                lbl = f"🎯 专属节点池 ({cnt}/{len(b['node_tags'])} 可用)"
            elif b_mode == "regions" and b.get("regions"):
                regs = b["regions"]
                cnt = sum(int(plat_map.get(r.upper(), {}).get("routable_node_count", 0) or 0) for r in regs)
                lbl = f"🧭 专属大区 [{','.join(regs)}] ({cnt} 可用)"
            elif b_mode == "system":
                cnt = 0
                lbl = "💻 独立直连本机网络"
            else:
                cnt = sum(int(plat_map.get(r.upper(), {}).get("routable_node_count", 0) or 0) for r in selected_global)
                lbl = f"🌍 跟随全局 [{','.join(selected_global)}]"
            account_pool_summary.append({
                "account_id": aid,
                "account_name": acc.get("name", aid),
                "tier_tag": acc.get("tier_tag", ""),
                "mode": b_mode,
                "regions": b.get("regions") or [],
                "node_tags": b.get("node_tags") or [],
                "platform_name": pname if b_mode == "nodes" else "",
                "routable_nodes": cnt,
                "summary_label": lbl,
            })

        return {
            "binary_ready": self.is_binary_ready(),
            "running": running,
            "mode": c.get("mode", "system"),
            "resin_url": self.base_url(),
            "resin_port": int(c.get("resin_port", 2260)),
            "resin_admin_token": c["resin_admin_token"],
            "resin_proxy_token": c["resin_proxy_token"],
            "auto_start_resin": bool(c.get("auto_start_resin", True)),
            "apply_to_all_traffic": bool(c.get("apply_to_all_traffic", False)),
            "selected_regions": selected_global,
            "custom_proxies": c.get("custom_proxies", []),
            "account_bindings": bindings,
            "account_pool_summary": account_pool_summary,
            "total_nodes": total_nodes,
            "healthy_nodes": healthy_nodes,
            "subscriptions": subs,
            "platforms": plats,
            "region_presets": region_presets,
            "last_error": self._last_error,
            "started_at": self._started_at,
        }
