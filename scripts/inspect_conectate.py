#!/usr/bin/env python3
"""Inspecciona páginas y recursos públicos de Conectate; no publica resultados."""
import json, re, sys, os
from datetime import datetime, timezone
from urllib.parse import urljoin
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
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LotoMathRD/1.0; public diagnostic)"}

def get(url):
    req = Request(url, headers=HEADERS)
    with urlopen(req, timeout=25) as response:
        return response.status, response.geturl(), response.read()

report = {"checked_at": datetime.now(timezone.utc).isoformat(), "pages": [], "resources": []}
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
        item["api_base"] = (re.search(r'apiBase:"([^"]+)', html) or [None, None])[1]
        item["websocket_endpoint"] = (re.search(r'wsEndpoint:"([^"]+)', html) or [None, None])[1]
        item["iframes"] = [urljoin(url, x) for x in re.findall(r'<iframe[^>]+src=["\']([^"\']+)', html, re.I)][:20]
        item["html_saved"] = f"diagnostico/pagina_{len(report['pages'])}.html"
        os.makedirs("diagnostico", exist_ok=True)
        with open(item["html_saved"], "w", encoding="utf-8") as f:
            f.write(html)
    except Exception as exc:
        item["error"] = str(exc)
    report["pages"].append(item)

# Inspecciona recursos Nuxt (JS y payload JSON) para encontrar rutas API y eventos.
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
        # Solo registrar rutas que parezcan endpoints y cadenas de WebSocket/eventos.
        strings = re.findall(r'["\']([^"\']{1,220})["\']', body)
        hits = sorted(set(s for s in strings if re.search(r'(?i)(/api/|/v[0-9]+/|/results?|/draw|/lotter|/company|/game|socket|subscribe|subscribe|result.updated|draw.updated)', s)))
        if hits:
            interesting.append({"resource": url, "matches": hits[:120]})
        report["resources"].append({"url": url, "status": status, "bytes": len(raw), "saved": path})
    except Exception as exc:
        report["resources"].append({"url": url, "error": str(exc)})

report["endpoint_candidates"] = interesting
with open("diagnostico/informe.json", "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
print(json.dumps(report, ensure_ascii=False, indent=2))
if not any("status" in p for p in report["pages"]):
    sys.exit("No fue posible leer ninguna página de Conectate.")
