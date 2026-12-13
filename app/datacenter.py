from __future__ import annotations

import re
from typing import Any, Dict, Optional

# GCP Zone / Region -> (Chinese Label, Continent Group, Flag)
GCP_REGIONS: Dict[str, tuple[str, str, str]] = {
    "asia-southeast1": ("新加坡", "ASIA", "🇸🇬"),
    "asia-southeast2": ("雅加达", "ASIA", "🇮🇩"),
    "asia-east1": ("台湾彰化", "ASIA", "🇹🇼"),
    "asia-east2": ("香港", "ASIA", "🇭🇰"),
    "asia-northeast1": ("日本东京", "ASIA", "🇯🇵"),
    "asia-northeast2": ("日本大阪", "ASIA", "🇯🇵"),
    "asia-northeast3": ("韩国首尔", "ASIA", "🇰🇷"),
    "asia-south1": ("印度孟买", "ASIA", "🇮🇳"),
    "asia-south2": ("印度德里", "ASIA", "🇮🇳"),
    "us-central1": ("美国爱荷华", "US", "🇺🇸"),
    "us-east1": ("美国南卡", "US", "🇺🇸"),
    "us-east4": ("美国弗吉尼亚", "US", "🇺🇸"),
    "us-east5": ("美国俄亥俄", "US", "🇺🇸"),
    "us-west1": ("美国俄勒冈", "US", "🇺🇸"),
    "us-west2": ("美国洛杉矶", "US", "🇺🇸"),
    "us-west3": ("美国盐湖城", "US", "🇺🇸"),
    "us-west4": ("美国拉斯维加斯", "US", "🇺🇸"),
    "us-south1": ("美国达拉斯", "US", "🇺🇸"),
    "northamerica-northeast1": ("加拿大蒙特利尔", "US", "🇨🇦"),
    "northamerica-northeast2": ("加拿大多伦多", "US", "🇨🇦"),
    "europe-west1": ("比利时", "EU", "🇧🇪"),
    "europe-west2": ("英国伦敦", "EU", "🇬🇧"),
    "europe-west3": ("德国法兰克福", "EU", "🇩🇪"),
    "europe-west4": ("荷兰", "EU", "🇳🇱"),
    "europe-west6": ("瑞士苏黎世", "EU", "🇨🇭"),
    "europe-west8": ("意大利米兰", "EU", "🇮🇹"),
    "europe-west9": ("法国巴黎", "EU", "🇫🇷"),
    "europe-north1": ("芬兰", "EU", "🇫🇮"),
    "europe-central2": ("波兰华沙", "EU", "🇵🇱"),
    "southamerica-east1": ("巴西圣保罗", "SA", "🇧🇷"),
    "australia-southeast1": ("澳大利亚悉尼", "OC", "🇦🇺"),
}

# Colab endpoint short-code -> GCP Region
# Examples seen on real Colab endpoints:
#   gpu-a100-hm-ass1c0-xxx -> ass1 -> asia-southeast1 (zone c)
#   gpu-l4-s-ase1b0-xxx    -> ase1 -> asia-southeast1 (zone b) or asia-east1
#   gpu-a100-hm-uc1a0-xxx  -> uc1  -> us-central1
#   gpu-g4-s-uw4b0-xxx     -> uw4  -> us-west4
ENDPOINT_CODE_MAP: Dict[str, str] = {
    "ass1": "asia-southeast1",
    "ase1": "asia-southeast1",
    "ass2": "asia-southeast2",
    "ase2": "asia-southeast2",
    "ae1": "asia-east1",
    "ae2": "asia-east2",
    "ane1": "asia-northeast1",
    "ane2": "asia-northeast2",
    "ane3": "asia-northeast3",
    "as1": "asia-south1",
    "as2": "asia-south2",
    "uc1": "us-central1",
    "usc1": "us-central1",
    "ue1": "us-east1",
    "use1": "us-east1",
    "ue4": "us-east4",
    "use4": "us-east4",
    "ue5": "us-east5",
    "uw1": "us-west1",
    "usw1": "us-west1",
    "uw2": "us-west2",
    "uw3": "us-west3",
    "uw4": "us-west4",
    "usw4": "us-west4",
    "us1": "us-south1",
    "ew1": "europe-west1",
    "ew2": "europe-west2",
    "ew3": "europe-west3",
    "ew4": "europe-west4",
    "ew6": "europe-west6",
    "ew8": "europe-west8",
    "ew9": "europe-west9",
    "en1": "europe-north1",
    "ec2": "europe-central2",
    "sae1": "southamerica-east1",
    "ause1": "australia-southeast1",
}

ENDPOINT_REGION_RE = re.compile(r"-([a-z]{2,4}\d)([a-z])\d?-[a-z0-9]+$", re.I)

COUNTRY_TO_CONTINENT: Dict[str, str] = {
    "SG": "ASIA", "TW": "ASIA", "JP": "ASIA", "HK": "ASIA", "KR": "ASIA", "IN": "ASIA", "ID": "ASIA", "MY": "ASIA",
    "US": "US", "CA": "US",
    "NL": "EU", "BE": "EU", "DE": "EU", "GB": "EU", "UK": "EU", "FR": "EU", "CH": "EU", "FI": "EU", "PL": "EU", "IE": "EU", "IT": "EU",
}


def decode_datacenter(
    endpoint: str = "",
    gcp_zone: str = "",
    ip_country: str = "",
    ip_city: str = "",
    ip_addr: str = "",
) -> Dict[str, Any]:
    """Decode human-readable datacenter info from GCP zone (most accurate), IP geo, or Colab endpoint code."""
    region = ""
    zone = (gcp_zone or "").strip()
    if zone:
        # e.g. projects/123/zones/asia-southeast1-b -> asia-southeast1-b
        zone = zone.split("/")[-1]
        parts = zone.split("-")
        if len(parts) >= 3:
            region = "-".join(parts[:-1])
        else:
            region = zone

    ep_code = ""
    if not region and endpoint:
        m = ENDPOINT_REGION_RE.search(endpoint.strip())
        if m:
            code = m.group(1).lower()
            z_letter = m.group(2).lower()
            ep_code = code
            mapped = ENDPOINT_CODE_MAP.get(code)
            if mapped:
                region = mapped
                zone = f"{mapped}-{z_letter}"

    if region in GCP_REGIONS:
        cn_name, continent, flag = GCP_REGIONS[region]
        display = f"{flag} {cn_name} ({zone or region})"
        return {
            "dc_region": region,
            "dc_zone": zone or region,
            "dc_name": cn_name,
            "dc_flag": flag,
            "dc_continent": continent,
            "dc_display": display,
            "dc_ip": ip_addr,
            "dc_city": ip_city,
            "dc_country": ip_country,
            "dc_source": "gcp_metadata" if gcp_zone else "endpoint_code",
        }

    if ip_country:
        cc = ip_country.upper()
        continent = COUNTRY_TO_CONTINENT.get(cc, "OTHER")
        loc = f"{ip_city}, {cc}" if ip_city else cc
        return {
            "dc_region": region or cc.lower(),
            "dc_zone": zone or loc,
            "dc_name": loc,
            "dc_flag": "🌐",
            "dc_continent": continent,
            "dc_display": f"🌐 {loc}",
            "dc_ip": ip_addr,
            "dc_city": ip_city,
            "dc_country": cc,
            "dc_source": "ip_geo",
        }

    return {
        "dc_region": ep_code or "",
        "dc_zone": "",
        "dc_name": ep_code or "未知机房",
        "dc_flag": "📍",
        "dc_continent": "OTHER",
        "dc_display": f"📍 {ep_code}" if ep_code else "📍 待探测",
        "dc_ip": ip_addr,
        "dc_city": ip_city,
        "dc_country": ip_country,
        "dc_source": "unknown",
    }


def matches_continent_filter(dc_continent: str, wanted_filter: str) -> bool:
    wf = (wanted_filter or "ANY").upper().strip()
    if wf in ("", "ANY", "ALL"):
        return True
    actual = (dc_continent or "").upper().strip()
    # CRITICAL SAFETY: If datacenter detection failed due to transient network/SSL blip,
    # NEVER throw away a legitimately allocated GPU! Keep it by default.
    if actual in ("", "OTHER", "UNKNOWN"):
        return True
    return actual == wf
