#!/usr/bin/env python3
"""Inspecciona recursos y prueba consultas públicas de resultados de Conectate."""
import json, re, sys, os
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, urlencode
from urllib.request import Request, urlopen
import time
import websocket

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
# Estos son los _id de siteGames, no los game_id internos.
GAMES = {
    "LEIDSA - Quiniela": "69fd98465e76585b6026956d",
    "LOTEKA - Quiniela Día": "6abd504facdb2c1c557c87b4",
    "LA PRIMERA - Día": "69fd98475e76585b60269614",
    "LA SUERTE - Día": "69fd98475e76585b6026962c",
    "LOTEDOM - Día": "69fd98475e76585b60269638",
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

# La página obtiene una clave efímera por WebSocket y la envía en Accept-Language.
local_now = datetime.now(timezone(timedelta(hours=-4)))
date_value = local_now.isoformat(timespec="seconds")
ws_endpoint = next((p.get("websocket_endpoint") for p in report["pages"] if p.get("websocket_endpoint")), None)
report["api_tests"] = []
try:
    if not ws_endpoint:
        raise RuntimeError("No se encontró wsEndpoint en el HTML")
    ws = websocket.create_connection(
        ws_endpoint.rstrip("/") + "/?site=conectate",
        timeout=15,
        origin="https://www.conectate.com.do",
        header=["User-Agent: " + HEADERS["User-Agent"]],
    )
    try:
        ws.send(json.dumps({"subject": "ws.session"}))
        deadline = time.time() + 15
        api_key = None
        while time.time() < deadline:
            message = json.loads(ws.recv())
            if message.get("subject") == "ws.session":
                api_key = (message.get("data") or {}).get("id")
                if api_key:
                    break
        if not api_key:
            raise RuntimeError("El WebSocket no entregó la clave ws.session")
    finally:
        ws.close()

    grouped_key = "-".join(api_key[i:i+8] for i in range(0, len(api_key), 8))
    auth_headers = {**HEADERS, "Accept-Language": f"es, x-{grouped_key};q=0.1"}
    report["websocket"] = {"connected": True, "session_key_received": True}
    tests = [("sessions", API + "/sessions?" + urlencode({"date": date_value, "limit": 15}))]
    for label, site_game_id in GAMES.items():
        tests.append((label, API + "/site-games/" + site_game_id + "?" + urlencode({"date": date_value})))
    for label, url in tests:
        result = {"label": label, "url": url}
        try:
            req = Request(url, headers=auth_headers)
            with urlopen(req, timeout=25) as response:
                raw = response.read()
                parsed = json.loads(raw.decode("utf-8", "replace"))
                result.update(status=response.status, bytes=len(raw), json_type=type(parsed).__name__)
                if isinstance(parsed, dict):
                    result["keys"] = list(parsed.keys())[:40]
                    result["sample"] = parsed
                elif isinstance(parsed, list):
                    result["count"] = len(parsed)
                    result["sample"] = parsed[:3]
                else:
                    result["sample"] = parsed
        except Exception as exc:
            result["error"] = str(exc)
        report["api_tests"].append(result)
except Exception as exc:
    report["websocket"] = {"connected": False, "error": str(exc)}

report["endpoint_candidates"] = interesting
os.makedirs("diagnostico", exist_ok=True)
with open("diagnostico/informe.json", "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
print(json.dumps(report, ensure_ascii=False, indent=2))
if not any("status" in p for p in report["pages"]):
    sys.exit("No fue posible leer ninguna página de Conectate.")
