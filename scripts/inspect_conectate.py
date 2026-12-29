#!/usr/bin/env python3
"""Inspecciona recursos y prueba consultas públicas de resultados de Conectate."""
import json, re, sys, os
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, urlencode
from urllib.request import Request, urlopen

PAGES = [
    "https://www.conectate.com.do/loterias/",
    "https://www.conectate.com.do/loterias/nacional/",
    "https://www.conectate.com.do/loterias/leidsa/quiniela-pale/",
    "https://www.conectate.com.do/loterias/loteka/quiniela-dia/",
    "https://www.conectate.com.do/loterias/la-primera/quiniela-medio-dia/",
    "https://www.conectate.com.do/loterias/la-suerte-dominicana/quiniela/",
    "https://www.conectate.com.do/loterias/lotedom/quiniela/",
]
API = "https://api.conectate.com.do/conectate"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LotoMathRD/1.0; public diagnostic)", "Accept": "application/json", "Accept-Language": "es"}

# Identificadores leídos del catálogo público embebido por Conectate.
GAMES = {
    "Nacional - Quiniela": "6966a6d1ea7015c3b8a3d47c",
    "Nacional - Gana Más": "6966a6d1ea7015c3b8a3d482",
    "Leidsa - Quiniela": "6966a6d1ea7015c3b8a3d453",
    "Real - Quiniela": "6966a6d2ea7015c3b8a3d4ae",
    "Loteka - Quiniela Día": "6abd4faeacdb2c1c557c84c2",
    "Loteka - Quiniela Noche": "6966a6d2ea7015c3b8a3d4d7",
    "La Primera - Día": "6966a6d2ea7015c3b8a3d5c0",
    "La Primera - Noche": "6966a6d2ea7015c3b8a3d5c6",
    "La Suerte - Día": "6966a6d3ea7015c3b8a3d5e3",
    "La Suerte - Tarde": "6966a6d3ea7015c3b8a3d5e9",
    "LoteDom - Día": "6966a6d3ea7015c3b8a3d5f4",
    "LoteDom - Noche": "6accecb804c5226f7acd186b",
}

def get(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=25) as response:
        return response.status, response.geturl(), response.read()

report = {"checked_at": datetime.now(timezone.utc).isoformat(), "pages": [], "resources": [], "api_tests": []}
resource_urls = set()
for url in PAGES:
    item = {"url": url}
    try:
        status, final_url, raw = get(url)
        html = raw.decode("utf-8", "replace")
        item.update(status=status, final_url=final_url, bytes=len(raw))
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I|re.S)
        item["title"] = m.group(1).strip() if m else ""
        scripts = re.findall(r'<script[^>]+src=["\']([^"\']+)', html, re.I)
        preloads = re.findall(r'<link[^>]+rel=["\']modulepreload["\'][^>]+href=["\']([^"\']+)', html, re.I)
        payloads = re.findall(r'<link[^>]+rel=["\']preload["\'][^>]+as=["\']fetch["\'][^>]+href=["\']([^"\']+)', html, re.I)
        urls = [urljoin(url, x) for x in scripts + preloads + payloads]
        item["script_count"] = len(scripts)
        item["modulepreload_count"] = len(preloads)
        item["payload_urls"] = [x for x in urls if "_payload" in x][:10]
        resource_urls.update(urls)
        item["api_base"] = API
        item["websocket_endpoint"] = (re.search(r'wsEndpoint:"([^"]+)', html) or [None, None])[1]
        item["iframes"] = [urljoin(url, x) for x in re.findall(r'<iframe[^>]+src=["\']([^"\']+)', html, re.I)][:20]
        item["html_saved"] = f"diagnostico/pagina_{len(report['pages'])}.html"
        os.makedirs("diagnostico", exist_ok=True)
        with open(item["html_saved"], "w", encoding="utf-8") as f:
            f.write(html)
    except Exception as exc:
        item["error"] = str(exc)
    report["pages"].append(item)

interesting = []
for url in sorted(resource_urls):
    if not (".js" in url or "_payload" in url):
        continue
    try:
        status, final_url, raw = get(url)
        body = raw.decode("utf-8", "replace")
        name = re.sub(r"[^A-Za-z0-9_.-]", "_", url.split("/")[-1].split("?")[0])[:120] or "resource"
        path = f"diagnostico/recursos/{name}"
        os.makedirs("diagnostico/recursos", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        strings = re.findall(r'["\']([^"\']{1,220})["\']', body)
        hits = sorted(set(s for s in strings if re.search(r'(?i)(/api/|/v[0-9]+/|/results?|/draw|/lotter|/company|/game|socket|subscribe|result.updated|draw.updated)', s)))
        if hits:
            interesting.append({"resource": url, "matches": hits[:120]})
        report["resources"].append({"url": url, "status": status, "bytes": len(raw), "saved": path})
    except Exception as exc:
        report["resources"].append({"url": url, "error": str(exc)})

# Consulta el API desde el runner de GitHub, usando fecha local de República Dominicana.
local_now = datetime.now(timezone(timedelta(hours=-4)))
date_value = local_now.isoformat(timespec="seconds")
tests = [("sessions", API + "/sessions?" + urlencode({"date": date_value, "limit": 15}))]
for label, game_id in GAMES.items():
    tests.append((label, API + "/site-games/" + game_id + "?" + urlencode({"date": date_value})))
for label, url in tests:
    result = {"label": label, "url": url}
    try:
        status, final_url, raw = get(url)
        parsed = None
        try:
            parsed = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            pass
        result.update(status=status, bytes=len(raw), json_type=type(parsed).__name__ if parsed is not None else None)
        if isinstance(parsed, dict):
            result["keys"] = list(parsed.keys())[:40]
            result["sample"] = parsed
        elif isinstance(parsed, list):
            result["count"] = len(parsed)
            result["sample"] = parsed[:3]
        else:
            result["body_preview"] = raw[:1200].decode("utf-8", "replace")
    except Exception as exc:
        result["error"] = str(exc)
    report["api_tests"].append(result)

report["endpoint_candidates"] = interesting
os.makedirs("diagnostico", exist_ok=True)
with open("diagnostico/informe.json", "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
print(json.dumps(report, ensure_ascii=False, indent=2))
if not any("status" in p for p in report["pages"]):
    sys.exit("No fue posible leer ninguna página de Conectate.")
