from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .config import DATA_DIR, now_str, now_ts

IP_QUALITY_CACHE_FILE = DATA_DIR / "ip_quality_cache.json"
CACHE_TTL_SECONDS = 24 * 3600

# Flag emojis & Chinese keywords -> ISO-2 country code
FLAG_TO_CC: Dict[str, str] = {
    "🇺🇸": "US", "🇸🇬": "SG", "🇯🇵": "JP", "🇹🇼": "TW", "🇭🇰": "HK", "🇰🇷": "KR",
    "🇬🇧": "GB", "🇩🇪": "DE", "🇳🇱": "NL", "🇫🇷": "FR", "🇨🇦": "CA", "🇦🇺": "AU",
    "🇮🇳": "IN", "🇦🇷": "AR", "🇮🇹": "IT", "🇳🇴": "NO", "🇨🇭": "CH", "🇵🇱": "PL",
    "🇮🇪": "IE", "🇫🇮": "FI", "🇧🇪": "BE", "🇧🇷": "BR", "🇲🇾": "MY", "🇵🇭": "PH",
    "🇹🇷": "TR", "🇻🇳": "VN", "🇹🇭": "TH", "🇷🇺": "RU", "🇲🇴": "MO", "🇮🇩": "ID",
    "🇪🇸": "ES", "🇸🇪": "SE", "🇦🇹": "AT", "🇺🇦": "UA", "🇿🇦": "ZA", "🇲🇽": "MX",
    "🇼🇸": "TW",  # Some airports use 🇼🇸 for Taiwan
}

KEYWORD_TO_CC: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"(美国|美西|美东|洛杉矶|圣何塞|西雅图|芝加哥|纽约|达拉斯|硅谷|\bUS\b|\bUSA\b)", re.I), "US"),
    (re.compile(r"(新加坡|狮城|\bSG\b|\bSGP\b)", re.I), "SG"),
    (re.compile(r"(日本|东京|大阪|\bJP\b|\bJPN\b)", re.I), "JP"),
    (re.compile(r"(台湾|台灣|台北|彰化|\bTW\b|\bTWN\b)", re.I), "TW"),
    (re.compile(r"(香港|\bHK\b|\bHKG\b)", re.I), "HK"),
    (re.compile(r"(韩国|韓國|首尔|\bKR\b|\bKOR\b)", re.I), "KR"),
    (re.compile(r"(英国|英國|伦敦|\bUK\b|\bGB\b)", re.I), "GB"),
    (re.compile(r"(德国|德國|法兰克福|\bDE\b)", re.I), "DE"),
    (re.compile(r"(荷兰|荷蘭|阿姆斯特丹|\bNL\b)", re.I), "NL"),
    (re.compile(r"(法国|法國|巴黎|\bFR\b)", re.I), "FR"),
    (re.compile(r"(加拿大|多伦多|温哥华|\bCA\b)", re.I), "CA"),
    (re.compile(r"(澳洲|澳大利亚|悉尼|\bAU\b)", re.I), "AU"),
    (re.compile(r"(印度|孟买|\bIN\b)", re.I), "IN"),
    (re.compile(r"(阿根廷|\bAR\b)", re.I), "AR"),
    (re.compile(r"(意大利|米兰|\bIT\b)", re.I), "IT"),
    (re.compile(r"(挪威|\bNO\b)", re.I), "NO"),
    (re.compile(r"(瑞士|苏黎世|\bCH\b)", re.I), "CH"),
    (re.compile(r"(马来西亚|馬來西亞|\bMY\b)", re.I), "MY"),
    (re.compile(r"(土耳其|\bTR\b)", re.I), "TR"),
    (re.compile(r"(巴西|\bBR\b)", re.I), "BR"),
]

IDC_ORG_RE = re.compile(
    r"(amazon|aws|google\s*cloud|google\s*llc|microsoft|azure|digitalocean|vultr|choopa|linode|akamai|"
    r"hetzner|ovh|cloudflare|oracle|alibaba|aliyun|tencent|huawei|ucloud|racknerd|colocrossing|"
    r"multacom|psychz|sharktech|leaseweb|contabo|scaleway|upcloud|kamatera|dedipath|bandwagon|it7|"
    r"dmit|datacamp|m247|zenlayer|xtom|misaka|akari|eons|cogent|hurricane|clouvider|cdn77|hytron|"
    r"nearoute|bage|scloud|cera|cloudie|nube|host|hosting|datacenter|data\s*center|server|cloud\s*ltd|"
    r"vps|colo|cdn|network\s*solutions|telecom\s*cloud)",
    re.I,
)

BROADCAST_ASN_RE = re.compile(
    r"(cogent|hurricane|he\.net|zenlayer|akari|eons|misaka|xtom|m247|datacamp|cdn77|clouvider|"
    r"hytron|nearoute|bage|scloud|cera|cloudie|nube|kakacloud|layer7|bgp|anycast|packet\s*exchange|"
    r"leaseweb|choopa|vultr|digitalocean|linode|akamai|oracle|amazon|aws|google\s*cloud|"
    r"alibaba|tencent|cloudflare|psychz|multacom|it7|dmit|colocrossing|racknerd|sharktech)",
    re.I,
)

RESIDENTIAL_NODE_HINT_RE = re.compile(r"(家宽|家寬|住宅|双ISP|雙ISP|ISP|Residential|Home|原生家宽)", re.I)
NATIVE_NODE_HINT_RE = re.compile(r"(原生|Native|本土)", re.I)


def extract_declared_country(display_tag: str) -> str:
    txt = display_tag or ""
    for flag, cc in FLAG_TO_CC.items():
        if flag in txt:
            return cc
    for pat, cc in KEYWORD_TO_CC:
        if pat.search(txt):
            return cc
    return ""


def classify_ip_record(raw: Dict[str, Any], display_tag: str = "", latency_ms: Optional[float] = None) -> Dict[str, Any]:
    """Compute human-friendly IP type (residential / mobile / datacenter / proxy) & native vs broadcast status."""
    ip = str(raw.get("ip") or raw.get("query") or "").strip()
    cc = str(raw.get("country_code") or raw.get("countryCode") or "").upper()
    country = str(raw.get("country") or "")
    city = str(raw.get("city") or raw.get("regionName") or "")
    isp = str(raw.get("isp") or "")
    org = str(raw.get("org") or "")
    asn = str(raw.get("as") or raw.get("asn") or "")
    asname = str(raw.get("asname") or "")
    hosting = bool(raw.get("hosting", False))
    proxy = bool(raw.get("proxy", False))
    mobile = bool(raw.get("mobile", False))

    combined_org = f"{isp} {org} {asn} {asname}".strip()
    looks_idc = hosting or bool(IDC_ORG_RE.search(combined_org))
    looks_broadcast_asn = bool(BROADCAST_ASN_RE.search(combined_org))
    declared_cc = extract_declared_country(display_tag)
    claims_home = bool(RESIDENTIAL_NODE_HINT_RE.search(display_tag or ""))
    claims_native = bool(NATIVE_NODE_HINT_RE.search(display_tag or ""))

    # 1. IP Type classification
    if mobile:
        ip_type = "mobile"
        ip_type_label = "📱 移动蜂窝"
    elif not looks_idc and not proxy:
        ip_type = "residential"
        ip_type_label = "🏠 住宅家宽" if claims_home else "🏠 住宅/宽带"
    elif proxy and not looks_idc:
        ip_type = "proxy_vpn"
        ip_type_label = "🛡️ 代理/VPN"
    else:
        ip_type = "datacenter"
        ip_type_label = "🏢 机房(标称家宽)" if claims_home else "🏢 机房 IDC"

    # 2. Native vs Broadcast classification
    country_mismatch = bool(declared_cc and cc and declared_cc != cc)
    if country_mismatch:
        native_status = "broadcast_mismatch"
        native_label = f"📡 异地广播(标{declared_cc}实{cc})"
    elif ip_type in ("residential", "mobile") and not proxy:
        native_status = "native"
        native_label = "✨ 原生 IP"
    elif looks_broadcast_asn or proxy:
        native_status = "broadcast"
        native_label = "📡 疑似广播/云机房"
    elif claims_native and not looks_broadcast_asn:
        native_status = "native"
        native_label = "✨ 本土原生"
    else:
        native_status = "local_idc"
        native_label = "⚡ 本土机房"

    # 3. Quality score (0-100) for sorting
    base_score = 70
    if ip_type == "residential":
        base_score = 94
    elif ip_type == "mobile":
        base_score = 90
    elif ip_type == "datacenter":
        base_score = 72
    elif ip_type == "proxy_vpn":
        base_score = 55

    if native_status == "native":
        base_score += 4
    elif native_status == "broadcast":
        base_score -= 16
    elif native_status == "broadcast_mismatch":
        base_score -= 32

    if latency_ms is not None and latency_ms > 0:
        if latency_ms < 250:
            base_score += 2
        elif latency_ms > 1500:
            base_score -= 10
        elif latency_ms > 800:
            base_score -= 4

    score = max(10, min(99, int(base_score)))

    reason_parts = []
    if isp:
        reason_parts.append(f"ISP: {isp}")
    if org and org != isp:
        reason_parts.append(f"Org: {org}")
    if asn:
        reason_parts.append(f"ASN: {asn}")
    reason_parts.append(f"hosting={hosting}, proxy={proxy}, mobile={mobile}")
    if country_mismatch:
        reason_parts.append(f"节点名标注 {declared_cc} 但实际出口在 {cc}")

    return {
        "ip": ip,
        "country_code": cc,
        "country": country,
        "city": city,
        "isp": isp or org,
        "org": org,
        "asn": asn,
        "hosting": hosting,
        "proxy": proxy,
        "mobile": mobile,
        "declared_country": declared_cc,
        "claims_residential": claims_home,
        "ip_type": ip_type,
        "ip_type_label": ip_type_label,
        "native_status": native_status,
        "native_label": native_label,
        "is_residential": ip_type in ("residential", "mobile"),
        "is_native": native_status == "native",
        "is_broadcast": native_status in ("broadcast", "broadcast_mismatch"),
        "quality_score": score,
        "detail_note": " | ".join(reason_parts),
        "checked_at": raw.get("checked_at") or now_str(),
    }


class IPQualityInspector:
    """Fast batch IP intelligence inspector (residential/IDC/mobile/native/broadcast) with local disk cache."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cache: Dict[str, Dict[str, Any]] = {}
        self._load_cache()

    def _load_cache(self) -> None:
        if IP_QUALITY_CACHE_FILE.is_file():
            try:
                raw = json.loads(IP_QUALITY_CACHE_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._cache = raw
            except Exception:
                self._cache = {}

    def _save_cache(self) -> None:
        try:
            IP_QUALITY_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = IP_QUALITY_CACHE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._cache, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(IP_QUALITY_CACHE_FILE)
        except Exception:
            pass

    def get_cached_raw(self, ip: str) -> Optional[Dict[str, Any]]:
        if not ip:
            return None
        with self._lock:
            entry = self._cache.get(ip)
            if not entry:
                return None
            if now_ts() - float(entry.get("checked_epoch", 0)) > CACHE_TTL_SECONDS:
                return None
            return dict(entry)

    def inspect_ips(self, ips: List[str], force: bool = False) -> Dict[str, Dict[str, Any]]:
        """Batch-query IP attributes for a list of unique IPs using ip-api.com batch + ipwho.is fallback."""
        unique = []
        seen = set()
        for ip in ips:
            clean = (ip or "").strip()
            if clean and clean not in seen:
                seen.add(clean)
                unique.append(clean)

        results: Dict[str, Dict[str, Any]] = {}
        to_query: List[str] = []
        for ip in unique:
            cached = None if force else self.get_cached_raw(ip)
            if cached:
                results[ip] = cached
            else:
                to_query.append(ip)

        if not to_query:
            return results

        fields = "status,message,query,country,countryCode,regionName,city,isp,org,as,asname,mobile,proxy,hosting"
        missed: List[str] = []

        # Batch query ip-api.com (up to 100 IPs per single POST!)
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            for i in range(0, len(to_query), 90):
                chunk = to_query[i : i + 90]
                payload = [{"query": ip, "fields": fields} for ip in chunk]
                try:
                    r = client.post("http://ip-api.com/batch", json=payload)
                    if r.status_code == 200:
                        arr = r.json()
                        if isinstance(arr, list):
                            for item in arr:
                                if not isinstance(item, dict):
                                    continue
                                qip = str(item.get("query") or "").strip()
                                if item.get("status") == "success" and qip:
                                    rec = {
                                        "ip": qip,
                                        "country": item.get("country", ""),
                                        "country_code": str(item.get("countryCode", "")).upper(),
                                        "regionName": item.get("regionName", ""),
                                        "city": item.get("city", ""),
                                        "isp": item.get("isp", ""),
                                        "org": item.get("org", ""),
                                        "as": item.get("as", ""),
                                        "asname": item.get("asname", ""),
                                        "mobile": bool(item.get("mobile", False)),
                                        "proxy": bool(item.get("proxy", False)),
                                        "hosting": bool(item.get("hosting", False)),
                                        "source": "ip-api",
                                        "checked_at": now_str(),
                                        "checked_epoch": now_ts(),
                                    }
                                    results[qip] = rec
                                elif qip:
                                    missed.append(qip)
                        else:
                            missed.extend(chunk)
                    else:
                        missed.extend(chunk)
                except Exception:
                    missed.extend(chunk)

            # Fallback via ipwho.is for any missed IPs (limit to 20 per call to keep fast)
            for ip in missed[:20]:
                if ip in results:
                    continue
                try:
                    r2 = client.get(f"https://ipwho.is/{ip}", timeout=6.0)
                    if r2.status_code == 200:
                        d = r2.json()
                        if d.get("success"):
                            conn = d.get("connection") or {}
                            isp = conn.get("isp") or ""
                            org = conn.get("org") or ""
                            asn_num = conn.get("asn")
                            rec = {
                                "ip": ip,
                                "country": d.get("country", ""),
                                "country_code": str(d.get("country_code", "")).upper(),
                                "regionName": d.get("region", ""),
                                "city": d.get("city", ""),
                                "isp": isp,
                                "org": org,
                                "as": f"AS{asn_num} {org}".strip() if asn_num else org,
                                "asname": org,
                                "mobile": False,
                                "proxy": False,
                                "hosting": bool(IDC_ORG_RE.search(f"{isp} {org}")),
                                "source": "ipwho.is",
                                "checked_at": now_str(),
                                "checked_epoch": now_ts(),
                            }
                            results[ip] = rec
                except Exception:
                    continue

        with self._lock:
            for ip, rec in results.items():
                self._cache[ip] = rec
            self._save_cache()

        return results
