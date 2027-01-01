"""Backend de la webapp "Backup S3 Management" (v2: ciclo automático).

La webapp no borra: el borrado lo hace el scenario AVISO_DEPURACION, por
calendario o cuando se lanza aquí con "Eliminación inmediata".
Aquí el usuario consulta el ciclo y marca "Conservar" o "Liberar" bundles.
Toda la lógica vive en la librería del proyecto `bundle_lifecycle`, la misma
que usan los scenarios, y el estado vive en la carpeta LC_STATE_FOLDER (lifecycle/{scope}/).
"""
import csv
import hashlib
import io
import json
import math
import threading
import time
from datetime import datetime, timedelta

import dataiku
from flask import jsonify, request, send_file

from bundle_lifecycle import calendar_rules as cal
from bundle_lifecycle import inventory, report, retention
from bundle_lifecycle.config import Settings, detect_server
from bundle_lifecycle.cycle import deletable_ids, failed_backup_ids
from bundle_lifecycle.state import StateReadError, open_state

SCAN_TTL_S = 300
_CACHE = {"key": None, "ts": 0.0, "records": None, "scan_ts": "", "revision": None}

# Tamaños ya consultados: {id: (archivos, MB, aproximado)}. Un bundle subido no
# cambia, así que solo se consultan los nuevos.
_SIZES = {}
_SIZES_LOCK = threading.Lock()
SIZES_BUDGET_S = 5        # al abrir la página
SIZES_BUDGET_FULL_S = 40  # al completar los que falten

REASON_LABELS = {
    "ultima_version": "Última versión",
    "conservado": "Conservado",
    "reciente": "Reciente",
    "ultimo_respaldo_fallido": "Protegido (respaldo fallido)",
}


# --------------------------------------------------------------------------
# Contexto
# --------------------------------------------------------------------------
def _context():
    settings = Settings()
    server = detect_server(settings)
    if not server["known"]:
        return settings, server, None, None
    folder = dataiku.Folder(settings.folder)
    state = open_state(settings, server, folder)
    return settings, server, folder, state


def _auth():
    try:
        return dataiku.api_client().get_auth_info_from_browser_headers(dict(request.headers)) or {}
    except Exception:
        return {}


def _revision(state):
    """Cambia cuando termina un respaldo, se envía un aviso o se depura. Los
    scenarios corren en otro proceso: así la webapp se entera."""
    cycle = state.cycle()
    parts = [state.last_backup().get("id")] + [cycle.get(k) for k in (
        "status", "cycle_id", "notice_at", "notice_sent_at", "deadline", "last_result")]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _records(folder, scope, force=False, revision=None):
    """`revision`: ver _revision(). Si cambió desde el escaneo guardado, puede
    haber versiones nuevas o eliminadas en S3 y se vuelve a escanear."""
    key = scope
    if revision is not None and _CACHE["revision"] != revision:
        force = True
    if (not force and _CACHE["key"] == key and _CACHE["records"] is not None
            and time.monotonic() - _CACHE["ts"] < SCAN_TTL_S):
        return _CACHE["records"], _CACHE["scan_ts"], True
    records = inventory.scan(folder, scope)
    _CACHE.update({"key": key, "ts": time.monotonic(), "records": records,
                   "scan_ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "revision": revision})
    return records, _CACHE["scan_ts"], False


def _fill_sizes(folder, records, budget_s):
    """Devuelve True si faltan tamaños (o si otra petición los está consultando)."""
    if not _SIZES_LOCK.acquire(blocking=False):
        return bool(inventory.apply_sizes(records, _SIZES))
    try:
        return inventory.fill_sizes(folder, records, _SIZES, budget_s)
    finally:
        _SIZES_LOCK.release()


def _invalidate():
    _CACHE.update({"key": None, "records": None})


def _edit_block_reason(settings, server, auth):
    """Motivo por el que no se puede conservar ni liberar, o "" si se puede."""
    if not server.get("known"):
        return "Servidor fuera del mapa de servidores vigentes: solo consulta."
    if not auth.get("authIdentifier"):
        return "No fue posible identificar al usuario: solo consulta."
    if not (settings.grupos_respaldo | settings.grupos_depuracion) & set(auth.get("groups") or []):
        return "El usuario no pertenece a los grupos autorizados para conservar o liberar bundles: solo consulta."
    return ""


def _server_payload(settings, server):
    reason = _edit_block_reason(settings, server, _auth())
    out = {
        "hostname": server.get("hostname"),
        "known": server.get("known"),
        "flow": server.get("flow"),
        "environment": server.get("env", "—"),
        "nickname": server.get("nickname", server.get("hostname")),
        "scope": server.get("scope"),
        "cleanup": bool(server.get("cleanup")),
        "shared_pool": server.get("scope") == "LEGACY",
        "folder": settings.folder,
        "can_edit": not reason,
        "block_reason": reason,
    }
    return out


def _settings_payload(settings, today, cycle=None):
    nxt = cal.next_notice(today, settings, (cycle or {}).get("last_cycle_id"))
    return {
        "retencion_dias": settings.retencion_dias,
        "ciclo_meses": settings.ciclo_meses,
        "aviso_regla": settings.aviso_regla,
        "ventana_dias_habiles": settings.ventana_dias_habiles,
        "proximo_aviso": nxt.strftime("%Y-%m-%d") if nxt else "",
    }


def _err(message, code=400, **extra):
    body = {"status": "error", "message": message}
    body.update(extra)
    return jsonify(body), code


@app.errorhandler(StateReadError)
def _state_read_error(e):
    return _err("No fue posible leer el estado; no se guardó ningún cambio. %s" % e, 503)


# --------------------------------------------------------------------------
# Lectura
# --------------------------------------------------------------------------
def _existing_projects(server, state):
    """Proyectos que existen en DSS, según el último RESPALDO con API key, o None
    si no se sabe. No se usan los permisos del backend: pueden ser parciales.
    El pool de PROD y COB mezcla proyectos de dos servidores: no se evalúa."""
    return None if server["scope"] == "LEGACY" else state.projects()


def _project_info(records, conserved, protected, existing):
    """Versiones en S3 de cada proyecto, para el detalle de cada bundle.
    `existe` es False en los proyectos no vigentes: la webapp los separa."""
    reasons = {rec["id"]: REASON_LABELS.get(reason, reason) for rec, reason in protected}
    out = {}
    for rec in sorted(records, key=lambda r: (r["fecha"], r["bundle_name"]), reverse=True):
        pkey = rec["proyecto"]
        info = out.setdefault(pkey, {"existe": None if existing is None else pkey in existing,
                                     "versiones": []})
        info["versiones"].append({
            "id": rec["id"], "bundle_name": rec["bundle_name"],
            "fecha": rec["fecha"].strftime("%Y-%m-%d %H:%M:%S"),
            "motivo": "Conservado" if rec["id"] in conserved else reasons.get(rec["id"], ""),
        })
    return out


@app.route("/status", methods=["GET"])
def api_status():
    settings, server, folder, state = _context()
    today = cal.now_local(settings.tz).date()
    payload = {"status": "success", "server": _server_payload(settings, server),
               "settings": _settings_payload(settings, today)}
    if state is None:
        return jsonify(payload)
    cycle = state.cycle()
    payload["settings"] = _settings_payload(settings, today, cycle)
    payload["cycle"] = {k: cycle.get(k) for k in
                        ("status", "cycle_id", "notice_at", "notice_sent_at", "deadline", "last_cycle_id", "last_result")}
    payload["last_backup"] = state.last_backup()
    payload["conserved_count"] = len(state.conserved())
    return jsonify(payload)


@app.route("/bundles", methods=["GET"])
def api_bundles():
    """Lista a gestionar: la congelada si hay ciclo en curso; si no, la vista
    previa de lo que entraría en el próximo aviso. Más los recientes."""
    settings, server, folder, state = _context()
    if state is None:
        return jsonify({"status": "success", "mode": "none", "bundles": [], "recent": [],
                        "server": _server_payload(settings, server)})

    force = str(request.args.get("refresh", "")).lower() in ("1", "true", "yes")
    now = cal.now_local(settings.tz)
    revision = _revision(state)
    try:
        records, scan_ts, cache_hit = _records(folder, server["scope"], force, revision)
    except Exception as e:
        return _err("No fue posible leer la carpeta %s: %s" % (settings.folder, e), 500)
    full = request.args.get("sizes") == "full"
    sizes_pending = _fill_sizes(folder, records, SIZES_BUDGET_FULL_S if full else SIZES_BUDGET_S)

    conserved = state.conserved()
    backups = state.backups()
    candidates, protected = retention.classify(records, now, settings, conserved, backups)
    cycle = state.cycle()

    if cycle.get("status") == "pending":
        mode = "pending"
        # Liberados, o de un proyecto cuyo respaldo falló después del aviso.
        postponed = state.released_in(cycle.get("cycle_id")) | failed_backup_ids(state, cycle.get("items", []))
        items = []
        for it in cycle.get("items", []):
            row = dict(it)
            row["conservado"] = it["id"] in conserved
            row["pospuesto"] = it["id"] in postponed
            items.append(row)
    else:
        mode = "preview"
        items = []
        for rec in candidates:
            row = inventory.public(rec)
            row["conservado"] = False
            items.append(row)

    recent = []
    for rec, reason in protected:
        row = inventory.public(rec)
        row["motivo"] = REASON_LABELS.get(reason, reason)
        row["razon"] = reason
        row["conservado"] = rec["id"] in conserved
        if reason == "reciente":
            days = math.ceil(((rec["fecha"] + timedelta(days=settings.retencion_dias)) - now)
                             .total_seconds() / 86400.0)
            row["dias_para_limpieza"] = max(0, days)
        recent.append(row)
    recent.sort(key=lambda r: (r["proyecto"], r["fecha"]))

    return jsonify({
        "status": "success", "mode": mode, "bundles": items, "recent": recent,
        "projects": _project_info(records, conserved, protected, _existing_projects(server, state)),
        "purge_block_reason": _purge_block_reason(settings, server, _auth(), cycle),
        "deadline": cycle.get("deadline") if mode == "pending" else "",
        "scan_ts": scan_ts, "cache_hit": cache_hit, "revision": revision,
        "sizes_pending": sizes_pending,
        "sizes_approx": any(r.get("size_approx") for r in records),
        "server": _server_payload(settings, server),
        "settings": _settings_payload(settings, now.date(), cycle),
    })


@app.route("/conserved", methods=["GET"])
def api_conserved():
    settings, server, folder, state = _context()
    if state is None:
        return jsonify({"status": "success", "bundles": []})
    rows = []
    for bid, info in state.conserved().items():
        row = dict(info)
        row["id"] = bid
        rows.append(row)
    rows.sort(key=lambda r: (r.get("proyecto", ""), r.get("bundle_name", "")))
    return jsonify({"status": "success", "bundles": rows,
                    "server": _server_payload(settings, server)})


# --------------------------------------------------------------------------
# Conservar / Liberar
# --------------------------------------------------------------------------
def _ids_from_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, None
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        return None, None
    return ids, str(data.get("motivo") or "").strip()[:300]


@app.route("/conserve", methods=["POST"])
def api_conserve():
    settings, server, folder, state = _context()
    if state is None:
        return _err("Servidor no identificado: solo consulta.", 409)
    auth = _auth()
    reason = _edit_block_reason(settings, server, auth)
    if reason:
        return _err(reason, 403)
    ids, motivo = _ids_from_body()
    if ids is None:
        return _err("Se requiere una lista 'ids'.")

    records, _, _ = _records(folder, server["scope"])
    known = {r["id"]: r for r in records}
    cycle = state.cycle()
    for it in cycle.get("items", []):
        known.setdefault(it["id"], it)
    missing = [i for i in ids if i not in known]
    if missing:
        return _err("Hay bundles que no existen en el pool de este servidor. Se requiere actualizar la vista.",
                    409, ids=missing[:20])

    marks = {}
    user = auth["authIdentifier"]
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for bid in ids:
        rec = known[bid]
        marks[bid] = {
            "s3_path": rec["s3_path"], "proyecto": rec["proyecto"],
            "bundle_name": rec["bundle_name"],
            "fecha": rec["fecha"] if isinstance(rec["fecha"], str)
            else rec["fecha"].strftime("%Y-%m-%d %H:%M:%S"),
            "por": user, "fecha_marca": stamp, "motivo": motivo,
        }
    state.conserve(server["nickname"], marks)
    return jsonify({"status": "success", "conservados": len(marks)})


@app.route("/release", methods=["POST"])
def api_release():
    settings, server, folder, state = _context()
    if state is None:
        return _err("Servidor no identificado: solo consulta.", 409)
    auth = _auth()
    reason = _edit_block_reason(settings, server, auth)
    if reason:
        return _err(reason, 403)
    ids, _motivo = _ids_from_body()
    if ids is None:
        return _err("Se requiere una lista 'ids'.")
    released = state.release(server["nickname"], ids, auth["authIdentifier"], state.cycle())
    return jsonify({"status": "success", "liberados": len(released)})


# --------------------------------------------------------------------------
# Respaldos: historial, lista por proyecto y "Ejecutar respaldo"
# --------------------------------------------------------------------------
def _backup_block_reason(settings, server, auth):
    """Motivo por el que no se puede usar el botón, o "" si se puede."""
    if not server.get("known"):
        return "Servidor fuera del mapa de servidores vigentes."
    if server.get("flow") != "NEW":
        return ("No disponible en PROD/COB: en ese ambiente solo se copian los respaldos que DSS genera antes "
                "de cada deploy, no la versión activa.")
    if not auth.get("authIdentifier"):
        return "No fue posible identificar al usuario."
    if not settings.grupos_respaldo & set(auth.get("groups") or []):
        return "El usuario no pertenece a los grupos autorizados para ejecutar respaldos."
    return ""


def _backup_scenario(settings):
    return dataiku.api_client().get_default_project().get_scenario(settings.scenario_respaldo)


def _month_counts(records, today, deleted, months=12):
    """Vigentes (`total`) y eliminados por mes de respaldo, y cuántos eliminados
    no se pueden ubicar por no llevar fecha en el nombre."""
    keys = []
    y, m = today.year, today.month
    for _ in range(months):
        keys.append("%04d-%02d" % (y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    counts = dict.fromkeys(reversed(keys), 0)
    for rec in records:
        key = rec["fecha"].strftime("%Y-%m")
        if key in counts:
            counts[key] += 1
    gone = dict.fromkeys(counts, 0)
    undated = 0
    current = {rec["id"] for rec in records}
    for bid, info in deleted.items():
        if bid in current:  # sigue en S3: borrado interrumpido o respaldado de nuevo
            continue
        fecha = inventory.date_from_name(inventory.norm(info.get("s3_path")).rsplit("/", 1)[-1])
        if fecha is None:
            undated += 1
        elif fecha.strftime("%Y-%m") in gone:
            gone[fecha.strftime("%Y-%m")] += 1
    return [{"mes": k, "total": v, "eliminados": gone[k]} for k, v in counts.items()], undated


@app.route("/backups", methods=["GET"])
def api_backups():
    settings, server, folder, state = _context()
    if state is None:
        return jsonify({"status": "success", "projects": [], "months": [], "runs": [],
                        "block_reason": _backup_block_reason(settings, server, {})})
    force = str(request.args.get("refresh", "")).lower() in ("1", "true", "yes")
    now = cal.now_local(settings.tz)
    revision = _revision(state)
    try:
        records, scan_ts, _ = _records(folder, server["scope"], force, revision)
        # El registro guarda el nickname; en pantalla se muestra el nombre del servidor.
        names = {i["nickname"]: ident for ident, i in settings.servers.items()}
        runs = [dict(r, servidor=names.get(r.get("servidor"), r.get("servidor"))) for r in state.runs()]
    except Exception as e:
        return _err("No fue posible leer la carpeta %s: %s" % (settings.folder, e), 500)

    try:
        deleted = state.deleted()
    except Exception:
        app.logger.exception("No se pudo leer el registro de eliminados")
        deleted = None  # la gráfica se muestra solo con los vigentes
    months, undated = _month_counts(records, now.date(), deleted or {})

    backups = state.backups()
    projects = {}
    for rec in records:
        row = projects.setdefault(rec["proyecto"], {"versiones": 0, "fecha": None})
        row["versiones"] += 1
        if row["fecha"] is None or rec["fecha"] > row["fecha"]:
            row.update({"fecha": rec["fecha"], "bundle_name": rec["bundle_name"], "s3_path": rec["s3_path"]})
    # Un proyecto cuyo respaldo siempre ha fallado no tiene archivos, pero debe verse.
    for pkey, info in backups.items():
        if info.get("last_status") == "error":
            projects.setdefault(pkey, {"versiones": 0, "fecha": None})["error"] = info.get("last_error") or "Error"
        elif info.get("aviso") and pkey in projects:
            projects[pkey]["aviso"] = info["aviso"]

    existing = _existing_projects(server, state)
    rows = []
    for pkey, row in projects.items():
        fecha = row["fecha"]
        vigente = None if existing is None else pkey in existing
        if vigente is False and not row["versiones"]:
            continue  # ya no existe ni en DSS ni en S3
        rows.append(dict(row, proyecto=pkey, vigente=vigente,
                         fecha=fecha.strftime("%Y-%m-%d %H:%M:%S") if fecha else "",
                         dias=max(0, (now.date() - fecha.date()).days) if fecha else None))
    rows.sort(key=lambda r: r["proyecto"])
    return jsonify({"status": "success", "projects": rows, "runs": runs, "scan_ts": scan_ts,
                    "months": months, "deleted_undated": None if deleted is None else undated,
                    "block_reason": _backup_block_reason(settings, server, _auth())})


@app.route("/backup/status", methods=["GET"])
def api_backup_status():
    """Consulta ligera para el avance (no lista la carpeta)."""
    settings, server, folder, state = _context()
    if state is None:
        return jsonify({"status": "success", "running": False, "progress": {}, "last_run": {}})
    try:
        running = _backup_scenario(settings).get_current_run() is not None
    except Exception as e:
        return _err("No fue posible consultar el scenario %s: %s" % (settings.scenario_respaldo, e), 500)
    last = state.last_backup()
    progress = state.progress() if running else {}
    # El avance de una corrida ya terminada no corresponde a la que apenas inicia.
    if progress.get("id") == last.get("id"):
        progress = {}
    return jsonify({"status": "success", "running": running, "progress": progress, "last_run": last,
                    "revision": _revision(state)})


@app.route("/backup/run", methods=["POST"])
def api_backup_run():
    settings, server, folder, state = _context()
    auth = _auth()
    reason = _backup_block_reason(settings, server, auth)
    if reason:
        return _err(reason, 403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirm") is not True:
        return _err("Se requiere confirmar el respaldo.")
    try:
        scenario = _backup_scenario(settings)
        if scenario.get_current_run() is not None:
            return _err("Existe un respaldo en curso.", 409)
        if state.purge_lock(settings.lock_ttl_horas):
            return _err("La depuración está en curso. Se debe reintentar cuando finalice.", 409)
        previous = state.last_backup().get("id") or ""
        scenario.run({"origen": "webapp", "usuario": auth["authIdentifier"], "forzar": "true"})
    except Exception as e:
        app.logger.exception("No fue posible lanzar el respaldo")
        return _err("No fue posible ejecutar el scenario %s: %s" % (settings.scenario_respaldo, e), 500)
    return jsonify({"status": "success", "previous_run": previous}), 202


# --------------------------------------------------------------------------
# "Eliminación inmediata": lanza AVISO_DEPURACION sin esperar al aviso o, con
# un ciclo en curso, sin esperar a que venza el plazo
# --------------------------------------------------------------------------
def _purge_block_reason(settings, server, auth, cycle):
    """Motivo por el que no se puede usar el botón, o "" si se puede."""
    if not server.get("known"):
        return "Servidor fuera del mapa de servidores vigentes."
    if not server.get("cleanup"):
        return "Este servidor no depura su pool; la depuración la ejecuta PROD."
    if cycle.get("status") == "pending" and not cycle.get("notice_sent_at"):
        return "El aviso del ciclo en curso no se ha confirmado: aún no se puede eliminar."
    if not auth.get("authIdentifier"):
        return "No fue posible identificar al usuario."
    if not settings.grupos_depuracion & set(auth.get("groups") or []):
        return "El usuario no pertenece a los grupos autorizados para eliminar bundles."
    return ""


def _purge_scenario(settings):
    return dataiku.api_client().get_default_project().get_scenario(settings.scenario_depuracion)


@app.route("/purge/status", methods=["GET"])
def api_purge_status():
    settings, server, folder, state = _context()
    if state is None:
        return jsonify({"status": "success", "running": False, "last_result": {}})
    try:
        running = _purge_scenario(settings).get_current_run() is not None
    except Exception as e:
        return _err("No fue posible consultar el scenario %s: %s" % (settings.scenario_depuracion, e), 500)
    result = state.cycle().get("last_result") or {}
    req = state.purge_request()
    return jsonify({"status": "success", "running": running, "last_result": result,
                    "failed": {"solicitud": req.get("id"), "motivo": req["fallo"]} if req.get("fallo") else {}})


@app.route("/purge/run", methods=["POST"])
def api_purge_run():
    settings, server, folder, state = _context()
    auth = _auth()
    cycle = state.cycle() if state else {}
    reason = _purge_block_reason(settings, server, auth, cycle)
    if reason:
        return _err(reason, 403)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("confirm") is not True:
        return _err("Se requiere confirmar la eliminación.")
    # `ultimas`: últimas versiones que el usuario eligió eliminar de forma expresa.
    ids, latest = data.get("ids") or [], data.get("ultimas") or []
    # `no_vigente`: un solo bundle de un proyecto que ya no existe en Dataiku.
    inactive = data.get("no_vigente") or ""
    if inactive:
        if not isinstance(inactive, str) or ids or latest:
            return _err("'no_vigente' debe ser un solo id, sin 'ids' ni 'ultimas'.")
        if cycle.get("status") == "pending":
            return _err("Con un ciclo en curso no se eliminan bundles de proyectos no vigentes.", 409)
        return _launch_inactive(settings, server, folder, state, auth, inactive)
    if not all(isinstance(x, list) and all(isinstance(i, str) for i in x) for x in (ids, latest)) \
            or not ids + latest:
        return _err("Se requiere una lista 'ids' o 'ultimas'.")

    now = cal.now_local(settings.tz)
    if cycle.get("status") == "pending":
        # Se cierra el ciclo completo: el usuario debe haber visto la lista vigente.
        changed = bool(latest) or set(ids) != deletable_ids(state, cycle)
    else:
        try:
            records, _, _ = _records(folder, server["scope"], force=True)
        except Exception as e:
            return _err("No fue posible leer la carpeta %s: %s" % (settings.folder, e), 500)
        conserved = state.conserved()
        candidates, protected = retention.classify(records, now, settings, conserved, state.backups())
        allowed_latest = {r["id"] for r, why in protected if why == "ultima_version" and r["id"] not in conserved}
        changed = bool(set(ids) - {r["id"] for r in candidates} or set(latest) - allowed_latest)
    if changed:
        return _err("La lista cambió desde que se cargó la página. Se requiere actualizarla y revisarla nuevamente.", 409)
    return _launch_purge(settings, state, now, {"ids": ids, "ultimas": latest, "usuario": auth["authIdentifier"]})


def _launch_inactive(settings, server, folder, state, auth, bundle):
    """El scenario vuelve a comprobar en DSS que el proyecto no existe."""
    try:
        records, _, _ = _records(folder, server["scope"], force=True)
    except Exception as e:
        return _err("No fue posible leer la carpeta %s: %s" % (settings.folder, e), 500)
    rec = next((r for r in records if r["id"] == bundle), None)
    existing = _existing_projects(server, state)
    if rec is None or existing is None or rec["proyecto"] in existing or bundle in state.conserved():
        return _err("El bundle ya no existe, está conservado o su proyecto está vigente. Se requiere actualizar la página.", 409)
    return _launch_purge(settings, state, cal.now_local(settings.tz),
                         {"ids": [], "ultimas": [], "no_vigente": bundle, "usuario": auth["authIdentifier"]})


def _launch_purge(settings, state, now, body):
    try:
        scenario = _purge_scenario(settings)
        if scenario.get_current_run() is not None:
            return _err("El scenario de depuración ya está en curso.", 409)
        if any(state.current_lock("RESPALDO@" + n, settings.lock_ttl_horas) for n in state.nicks):
            return _err("Existe un respaldo en curso. Se debe reintentar cuando finalice.", 409)
        request_id = now.strftime("%Y-%m-%d_%H%M%S")
        state.save_purge_request(dict(body, id=request_id))
        scenario.run({"accion": "depurar_ahora", "solicitud": request_id})
    except Exception as e:
        app.logger.exception("No fue posible lanzar la depuración")
        return _err("No fue posible ejecutar el scenario %s: %s" % (settings.scenario_depuracion, e), 500)
    return jsonify({"status": "success", "solicitud": request_id}), 202


# --------------------------------------------------------------------------
# Reportes
# --------------------------------------------------------------------------
REPORT_COLUMNS = ["id", "s3_path", "proyecto", "bundle_name", "fecha", "size_mb", "estado"]


def _report_format():
    return "xlsx" if (request.args.get("format") or "csv").lower() in ("xlsx", "excel") else "csv"


def _report_response(rows, columns, base_name, fmt, sheet_name="Reporte"):
    if fmt == "xlsx":
        try:
            buffer = io.BytesIO(report.excel_bytes(rows, columns, sheet_name))
            return send_file(
                buffer, as_attachment=True, download_name="%s.xlsx" % base_name,
                mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        except Exception:
            app.logger.exception("No fue posible generar el Excel; se entrega CSV.")
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return send_file(io.BytesIO(out.getvalue().encode("utf-8")), mimetype="text/csv",
                     as_attachment=True, download_name="%s.csv" % base_name)


@app.route("/global-report", methods=["GET"])
def api_global_report():
    settings, server, folder, state = _context()
    if state is None:
        return _err("Servidor no identificado.", 409)
    fmt = _report_format()
    now = cal.now_local(settings.tz)
    records, _, _ = _records(folder, server["scope"], revision=_revision(state))
    _fill_sizes(folder, records, SIZES_BUDGET_FULL_S)
    conserved = state.conserved()
    backups = state.backups()
    candidates, protected = retention.classify(records, now, settings, conserved, backups)
    rows = []
    for rec in candidates:
        row = inventory.public(rec)
        row["estado"] = "Candidato a eliminar"
        rows.append(row)
    for rec, reason in protected:
        row = inventory.public(rec)
        row["estado"] = REASON_LABELS.get(reason, reason)
        rows.append(row)
    for row in rows:
        row["size_mb"] = row["size_mb"] or ""  # desconocido, no cero
    rows.sort(key=lambda r: (r["proyecto"], r["fecha"]))
    if not rows:
        return _err("No hay bundles en el pool de este servidor.", 404)
    return _report_response(rows, REPORT_COLUMNS,
                            "Consulta_Global_S3_%s" % now.strftime("%Y%m%d"), fmt, "Consulta global")


@app.route("/last-report", methods=["GET"])
def api_last_report():
    """Descarga el reporte de la última depuración. El scenario lo guarda en CSV;
    si se pide Excel, se convierte al descargar."""
    settings, server, folder, state = _context()
    if state is None:
        return _err("Servidor no identificado.", 409)
    cycle = state.cycle()
    path = (cycle.get("last_result") or {}).get("reporte")
    allowed = state.base + "/"
    if not path or not path.startswith(allowed):
        return _err("No existen reportes de depuración.", 404)
    try:
        with state.folder.get_download_stream(path) as stream:
            data = stream.read()
    except Exception:
        return _err("No se encontró el reporte %s." % path, 404)
    filename = path.rsplit("/", 1)[-1]
    if _report_format() == "xlsx":
        reader = csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""))
        rows = list(reader)
        for row in rows:
            try:
                row["size_mb"] = float(row["size_mb"])
            except (KeyError, TypeError, ValueError):
                pass  # tamaño desconocido: se deja como viene
        return _report_response(rows, reader.fieldnames or [], filename.rsplit(".", 1)[0],
                                "xlsx", "Última depuración")
    return send_file(io.BytesIO(data), mimetype="text/csv", as_attachment=True,
                     download_name=filename)
