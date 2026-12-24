"""AVISO_DEPURACION: corre de lunes a viernes a las 09:00 y decide qué hacer.

  1. ¿Hay lista congelada con plazo vencido?   -> depura y deja el reporte
  2. ¿Toca aviso (primer martes del ciclo)?    -> congela la lista y avisa
  3. Ninguna                                   -> termina sin hacer nada

Devuelve un dict `outcome` con las variables que el scenario publica para
los pasos "Send message" (aviso y resultado).
"""
from datetime import datetime

from . import calendar_rules as cal
from . import inventory, retention

REPORT_COLUMNS = ["id", "s3_path", "proyecto", "bundle_name", "fecha", "size_mb", "resultado"]


def _fmt(d):
    return d.strftime("%Y-%m-%d") if d else ""


def seed_conserved_from_historical(state, log=print):
    """Primera ejecución: respeta lo que ya se conservó con la webapp anterior
    (dataset `historical` de la instancia)."""
    if state.conserved() or state.dry_run:
        return
    try:
        import dataiku
        rows = dataiku.Dataset("historical").get_dataframe().to_dict(orient="records")
    except Exception:
        return
    seeded = {}
    for row in rows:
        path = row.get("s3_path")
        meta = inventory.parse_path(path) if path else None
        if not meta or meta["scope"] != state.scope:
            continue
        key = inventory.norm(meta["bundle_path"])
        seeded[inventory.bundle_id(key)] = {
            "s3_path": key, "proyecto": meta["proyecto"], "bundle_name": meta["bundle_name"],
            "por": "migracion_historical", "fecha_marca": str(row.get("fecha_periodo_limpieza", "")),
            "motivo": "Conservado en la versión anterior de la webapp",
        }
    if seeded:
        state.save_conserved(seeded)
        log("Migrados %d conservados desde el dataset historical" % len(seeded))


def run(folder, state, settings, server, log=print, now=None):
    now = now or cal.now_local(settings.tz)
    today = now.date()
    outcome = {"lc_accion": "ninguna", "lc_enviar_aviso": "false", "lc_enviar_resultado": "false",
               "lc_servidor": server.get("nickname", ""), "lc_scope": state.scope,
               "lc_dry_run": str(settings.dry_run).lower(), "lc_webapp_url": settings.webapp_url,
               "webapp_url": settings.webapp_url}

    seed_conserved_from_historical(state, log)
    cycle = state.cycle()

    # 1) Depuración de una lista congelada con plazo vencido
    if cycle.get("status") == "pending":
        deadline = datetime.strptime(cycle["deadline"], "%Y-%m-%d").date()
        if today < deadline:
            log("Ventana abierta hasta %s; nada que hacer hoy." % cycle["deadline"])
            outcome.update({"lc_accion": "ventana_abierta", "lc_plazo": cycle["deadline"]})
            return outcome
        return _purge(folder, state, settings, cycle, now, outcome, log)

    # 2) Aviso
    if cal.notice_due(today, settings, cycle.get("last_cycle_id")):
        return _notice(folder, state, settings, cycle, now, outcome, log)

    nxt = cal.next_notice(today, settings)
    log("Sin acciones. Próximo aviso: %s" % _fmt(nxt))
    outcome["lc_proximo_aviso"] = _fmt(nxt)
    return outcome


def _notice(folder, state, settings, cycle, now, outcome, log):
    records = inventory.scan(folder, state.scope)
    candidates, _protected = retention.classify(
        records, now, settings, state.conserved(), state.backups())
    cid = cal.cycle_id(now.date())

    if not candidates:
        cycle.update({"status": "idle", "last_cycle_id": cid,
                      "last_result": {"ciclo": cid, "candidatos": 0, "fecha": _fmt(now)}})
        state.save_cycle(cycle)
        log("Ciclo %s: no hay bundles candidatos; no se envía aviso." % cid)
        outcome.update({"lc_accion": "sin_candidatos", "lc_ciclo": cid})
        return outcome

    # Tamaños solo de los candidatos (una consulta por archivo).
    for rec in candidates:
        total = 0
        for p in rec["files"]:
            try:
                total += (folder.get_path_details(p) or {}).get("size") or 0
            except Exception:
                pass
        rec["size_mb"] = round(total / (1024.0 * 1024.0), 2)

    deadline = cal.add_business_days(now.date(), settings.ventana_dias_habiles, settings.festivos)
    items = [inventory.public(r) for r in candidates]
    cycle.update({
        "status": "pending", "cycle_id": cid,
        "notice_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "deadline": _fmt(deadline),
        "items": items,
    })
    state.save_cycle(cycle)
    total_mb = round(sum(i["size_mb"] for i in items), 2)
    proyectos = len({i["proyecto"] for i in items})
    log("Ciclo %s: %d bundles de %d proyectos congelados; se depuran el %s."
        % (cid, len(items), proyectos, _fmt(deadline)))
    outcome.update({
        "lc_accion": "aviso", "lc_enviar_aviso": "true", "lc_ciclo": cid,
        "lc_plazo": _fmt(deadline), "lc_total_bundles": str(len(items)),
        "lc_total_proyectos": str(proyectos), "lc_total_mb": str(total_mb),
    })
    return outcome


def _purge(folder, state, settings, cycle, now, outcome, log):
    conserved = state.conserved()
    deleted = state.deleted()
    current = {r["id"]: r for r in inventory.scan(folder, state.scope)}
    rows = []
    stats = {"eliminados": 0, "conservados": 0, "no_encontrados": 0, "errores": 0}

    for item in cycle.get("items", []):
        row = dict(item)
        rec = current.get(item["id"])
        if item["id"] in conserved:
            row["resultado"] = "Conservado"
            stats["conservados"] += 1
        elif rec is None:
            row["resultado"] = "Ya no existe"
            stats["no_encontrados"] += 1
        elif settings.dry_run:
            row["resultado"] = "Eliminado (simulación)"
            stats["eliminados"] += 1
        else:
            try:
                for path in rec["files"]:
                    folder.delete_path(path)
                row["resultado"] = "Eliminado"
                stats["eliminados"] += 1
                deleted[item["id"]] = {"s3_path": item["s3_path"], "proyecto": item["proyecto"],
                                       "ciclo": cycle.get("cycle_id"),
                                       "fecha": now.strftime("%Y-%m-%d %H:%M:%S")}
            except Exception as e:
                row["resultado"] = "Error: %s" % str(e)[:150]
                stats["errores"] += 1
        rows.append(row)

    state.save_deleted(deleted)
    report = state.save_report("Reporte_Limpieza_%s.csv" % now.strftime("%Y-%m-%d"),
                               rows, REPORT_COLUMNS)
    cycle.update({
        "status": "idle", "last_cycle_id": cycle.get("cycle_id"),
        "last_result": dict(stats, ciclo=cycle.get("cycle_id"), fecha=_fmt(now), reporte=report),
        "items": [],
    })
    state.save_cycle(cycle)
    log("Depuración %s: %s" % (cycle.get("cycle_id"), stats))
    outcome.update({
        "lc_accion": "depuracion", "lc_enviar_resultado": "true",
        "lc_ciclo": str(cycle.get("cycle_id")), "lc_reporte": report,
        "lc_eliminados": str(stats["eliminados"]), "lc_conservados": str(stats["conservados"]),
        "lc_errores": str(stats["errores"]),
    })
    return outcome
