#!/usr/bin/env python3
"""Diagnóstico de lectura de Conectate.com.do; no publica ni inventa resultados."""
import json, re, sys
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse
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
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LotoMathRD/1.0; results-reader diagnostic)"}
report = {"checked_at": datetime.now(timezone.utc).isoformat(), "pages": []}
for url in PAGES:
    item = {"url": url}
    try:
        req = Request(url, headers=HEADERS)
        with urlopen(req, timeout=25) as response:
            raw = response.read()
            html = raw.decode("utf-8", "replace")
            item.update(status=response.status, final_url=response.geturl(), bytes=len(raw))
        item["title"] = (re.search(r"<title[^>]*>(.*?)</title>", html, re.I|re.S) or [None, ""])[1].strip()
        item["scripts"] = list(dict.fromkeys(urljoin(url, x) for x in re.findall(r'<script[^>]+src=["\']([^"\']+)', html, re.I)))[:80]
        item["iframes"] = list(dict.fromkeys(urljoin(url, x) for x in re.findall(r'<iframe[^>]+src=["\']([^"\']+)', html, re.I)))[:30]
        item["api_hints"] = sorted(set(re.findall(r"""(?i)(?:https?://[^"'\s<>]+|/[^"'\s<>]+)(?:wp-json|admin-ajax|api/)[^"'\s<>]*""", html)))[:80]
        item["result_markers"] = sorted(set(x.lower() for x in re.findall(r"(?i).{0,70}(?:resultado|n[uú]meros ganadores|quiniela|sorteo|ajax|wp-json).{0,100}", html)))[:40]
        item["html"] = html
    except Exception as exc:
        item["error"] = str(exc)
    report["pages"].append(item)

# Guarda HTML para inspección posterior como artefacto de GitHub Actions.
import os
os.makedirs("diagnostico", exist_ok=True)
for i, page in enumerate(report["pages"]):
    if "html" in page:
        with open(f"diagnostico/pagina_{i}.html", "w", encoding="utf-8") as f:
            f.write(page.pop("html"))
with open("diagnostico/informe.json", "w", encoding="utf-8") as f:
    json.dump(report, f, ensure_ascii=False, indent=2)
print(json.dumps(report, ensure_ascii=False, indent=2))
if not any("status" in p for p in report["pages"]):
    sys.exit("No fue posible leer ninguna página de Conectate.")
