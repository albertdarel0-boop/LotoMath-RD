#!/usr/bin/env python3
"""Obtiene resultados quinielas desde Conectate y conserva el último dato válido."""
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import websocket

API = "https://api.conectate.com.do/conectate"
HOME = "https://www.conectate.com.do/loterias/"
RD = ZoneInfo("America/Santo_Domingo")
OUT = Path("public/results.json")
USER_AGENT = "Mozilla/5.0 (compatible; LotoMathRD/1.0; results-fetcher)"
GAMES = {
    "leidsa": {"name": "LEIDSA", "site_game_id": "69fd98465e76585b6026956d", "expected": "leidsa"},
    "loteka": {"name": "LOTEKA", "site_game_id": "6abd504facdb2c1c557c87b4", "expected": "loteka"},
    "la_primera": {"name": "LA PRIMERA", "site_game_id": "69fd98475e76585b60269614", "expected": "primera"},
    "la_suerte": {"name": "LA SUERTE", "site_game_id": "69fd98475e76585b6026962c", "expected": "suerte"},
    "lotedom": {"name": "LOTEDOM", "site_game_id": "69fd98475e76585b60269638", "expected": "lotedom"},
}

def get_json(url, headers):
    req = Request(url, headers=headers)
    with urlopen(req, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}: {url}")
        return json.loads(response.read().decode("utf-8"))

def get_session_key():
    html_req = Request(HOME, headers={"User-Agent": USER_AGENT})
    with urlopen(html_req, timeout=30) as response:
        html = response.read().decode("utf-8", "replace")
    match = re.search(r'wsEndpoint:"([^"]+)', html)
    if not match:
        raise RuntimeError("No se encontró el endpoint WebSocket de Conectate")
    ws = websocket.create_connection(
        match.group(1).rstrip("/") + "/?site=conectate",
        timeout=20, origin="https://www.conectate.com.do",
        header=["User-Agent: " + USER_AGENT],
    )
    try:
        ws.send(json.dumps({"subject": "ws.session"}))
        deadline = time.time() + 20
        while time.time() < deadline:
            message = json.loads(ws.recv())
            if message.get("subject") == "ws.session":
                key = (message.get("data") or {}).get("id")
                if key:
                    return "-".join(key[i:i+8] for i in range(0, len(key), 8))
        raise RuntimeError("Conectate no entregó la clave temporal")
    finally:
        ws.close()

def valid_session(site_data, cfg, now_rd):
    if not isinstance(site_data, dict) or not isinstance(site_data.get("game"), dict):
        raise ValueError("Respuesta sin objeto game")
    game = site_data["game"]
    title = str(game.get("title", "")).lower()
    expected = cfg["expected"]
    if expected not in title.replace(" ", "").replace("_", ""):
        # Algunos títulos usan nombres cortos; validar también el título de la página.
        page_title = str(site_data.get("title", "")).lower().replace(" ", "")
        if expected not in page_title.replace("_", ""):
            raise ValueError(f"Modalidad/lotería inesperada: {game.get('title')}")
    sessions = game.get("sessions")
    if not isinstance(sessions, list) or not sessions:
        raise ValueError("La API no devolvió sesiones")
    candidates = []
    for session in sessions:
        try:
            draw_date = datetime.fromisoformat(session["date"].replace("Z", "+00:00"))
            if draw_date.astimezone(RD).date() <= now_rd.date():
                candidates.append((draw_date, session))
        except (KeyError, TypeError, ValueError):
            continue
    if not candidates:
        raise ValueError("No hay sesiones con fecha válida")
    draw_date, session = max(candidates, key=lambda item: item[0])
    score = session.get("score")
    if not isinstance(score, list) or not score or not isinstance(score[0], list):
        raise ValueError("Formato de premios no reconocido")
    balls = score[0]
    if len(balls) != 3 or any(not isinstance(v, str) or not re.fullmatch(r"\d{2}", v) for v in balls):
        raise ValueError(f"Premios incompletos o inválidos: {balls!r}")
    return {
        "name": cfg["name"],
        "game_name": game.get("title", cfg["name"]),
        "site_game_id": cfg["site_game_id"],
        "game_id": game.get("_id"),
        "session_id": session.get("_id"),
        "draw_date": draw_date.astimezone(RD).date().isoformat(),
        "numbers": balls,
        "source": "Conectate",
        "source_url": HOME,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "status": "ok",
    }

def extract_history_sessions(site_data, cfg, now_rd):
    """Extrae sesiones históricas verificables para alimentar el backtest."""
    game = site_data.get("game") if isinstance(site_data, dict) else None
    if not isinstance(game, dict):
        return []
    sessions = game.get("sessions")
    if not isinstance(sessions, list):
        return []
    rows = []
    for session in sessions:
        if not isinstance(session, dict):
            continue
        try:
            draw_date = datetime.fromisoformat(session["date"].replace("Z", "+00:00"))
            if draw_date.astimezone(RD).date() > now_rd.date():
                continue
            score = session.get("score")
            if not isinstance(score, list) or not score or not isinstance(score[0], list):
                continue
            balls = score[0]
            if len(balls) != 3 or any(not isinstance(v, str) or not re.fullmatch(r"\d{2}", v) for v in balls):
                continue
            session_id = session.get("_id")
            if not session_id:
                continue
            rows.append({
                "session_id": str(session_id),
                "draw_date": draw_date.astimezone(RD).date().isoformat(),
                "numbers": list(balls),
                "game_name": game.get("title", cfg["name"]),
                "source": "Conectate",
            })
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    try:
        previous = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    except Exception:
        previous = {}
    old_results = previous.get("results", {}) if isinstance(previous, dict) else {}
    now_rd = datetime.now(RD)
    errors = {}
    fresh = {}
    history_updates = {}
    try:
        token = get_session_key()
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": f"es, x-{token};q=0.1",
        }
        query = urlencode({"date": now_rd.isoformat(timespec="seconds")})
        for key, cfg in GAMES.items():
            try:
                data = get_json(f"{API}/site-games/{cfg['site_game_id']}?{query}", headers)
                history_updates[key] = extract_history_sessions(data, cfg, now_rd)
                fresh[key] = valid_session(data, cfg, now_rd)
            except Exception as exc:
                errors[key] = str(exc)
    except Exception as exc:
        errors["connection"] = str(exc)

    results = {}
    for key, cfg in GAMES.items():
        if key in fresh:
            current = fresh[key]
            previous_item = old_results.get(key, {})
            # Evita commits cada cinco minutos cuando la sesión y los números no cambiaron.
            if (isinstance(previous_item, dict)
                    and previous_item.get("session_id") == current.get("session_id")
                    and previous_item.get("numbers") == current.get("numbers")
                    and previous_item.get("draw_date") == current.get("draw_date")
                    and previous_item.get("fetched_at")):
                current["fetched_at"] = previous_item["fetched_at"]
            results[key] = current
        elif key in old_results and isinstance(old_results[key], dict) and old_results[key].get("numbers"):
            retained = dict(old_results[key])
            retained["status"] = "stale"
            retained["last_error"] = errors.get(key, errors.get("connection", "Consulta no disponible"))
            results[key] = retained
        else:
            results[key] = {
                "name": cfg["name"], "status": "unavailable",
                "numbers": None, "last_error": errors.get(key, errors.get("connection", "Sin datos válidos")),
            }


    # Acumula sesiones por ID para crear un histórico propio y reproducible.
    history_path = Path("public/history.json")
    try:
        history_doc = json.loads(history_path.read_text(encoding="utf-8")) if history_path.exists() else {}
    except Exception:
        history_doc = {}
    all_draws = history_doc.get("draws", {}) if isinstance(history_doc, dict) else {}
    if not isinstance(all_draws, dict):
        all_draws = {}
    old_draws_json = json.dumps(all_draws, sort_keys=True, ensure_ascii=False)
    for key, rows in history_updates.items():
        existing = all_draws.get(key, [])
        if not isinstance(existing, list):
            existing = []
        by_id = {str(row.get("session_id")): row for row in existing
                 if isinstance(row, dict) and row.get("session_id")}
        for row in rows:
            by_id[row["session_id"]] = row
        all_draws[key] = sorted(by_id.values(), key=lambda row: (row.get("draw_date", ""), row.get("session_id", "")))[-365:]
    new_draws_json = json.dumps(all_draws, sort_keys=True, ensure_ascii=False)
    if new_draws_json != old_draws_json or not history_path.exists():
        history_path.parent.mkdir(parents=True, exist_ok=True)
        history_doc = {
            "schema_version": 1,
            "source": "Conectate",
            "timezone": "America/Santo_Domingo",
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "draws": all_draws,
        }
        history_path.write_text(json.dumps(history_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    checked_at = datetime.now(timezone.utc).isoformat()
    previous_document = previous if isinstance(previous, dict) else {}
    if (previous_document.get("results") == results
            and previous_document.get("errors", {}) == errors
            and previous_document.get("fetched_at")):
        checked_at = previous_document["fetched_at"]
    document = {
        "schema_version": 1,
        "source": "Conectate",
        "fetched_at": checked_at,
        "timezone": "America/Santo_Domingo",
        "results": results,
        "errors": errors,
    }
    OUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"fresh": sorted(fresh), "stale_or_unavailable": sorted(errors), "errors": errors}, ensure_ascii=False, indent=2))
    # Publicar también estados stale/unavailable: así la web puede avisar
    # que la fuente falló en vez de seguir mostrando un dato como si fuera reciente.
    if not fresh:
        print("ADVERTENCIA: ninguna lotería produjo un resultado nuevo; se publicarán estados stale/unavailable.")

if __name__ == "__main__":
    main()
