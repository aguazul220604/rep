"""AVISO_DEPURACION: corre de lunes a viernes a las 09:00 y decide qué hacer.

  1. ¿Hay lista congelada cuyo aviso no se confirmó? -> congela de nuevo y reenvía
  2. ¿Hay lista congelada con plazo vencido?   -> depura y deja el reporte
  3. ¿Toca aviso (primer martes del ciclo)?    -> congela la lista y avisa
  4. Ninguna                                   -> termina sin hacer nada

El envío lo confirma el paso confirmar_aviso.py, que corre después del correo.

Devuelve un dict `outcome` con las variables que el scenario publica para
los pasos "Send message" (aviso y resultado).
"""
from datetime import datetime

from . import calendar_rules as cal
from . import backup, inventory, retention
from .state import StateReadError

# fecha_creacion: la del bundle. fecha_depuracion: cuándo corrió la depuración.
# ejecutado_por: usuario de DSS que oprimió "Eliminar", o AUTOMATIC.
REPORT_COLUMNS = ["id", "s3_path", "proyecto", "bundle_name", "fecha_creacion", "fecha_depuracion",
                  "size_mb", "ejecutado_por", "resultado"]
AUTOMATIC = "Automática"


WEBAPP_NAME = "Backup S3 Management"


def webapp_url(settings, server, log=print):
    """Liga para los correos: LC_WEBAPP_URL si está definida; si no, la de la
    webapp de este proyecto. Si no se encuentra, el correo sale sin liga."""
    if settings.webapp_url.strip():
        return settings.webapp_url.strip()
    try:
        import dataiku
        project = dataiku.api_client().get_default_project()
        apps = [(a.name, a.id) for a in project.list_webapps()]
        named = [a for a in apps if a[0] == WEBAPP_NAME]
        apps = named or apps
        if len(apps) != 1:
            raise ValueError("hay %d webapps posibles" % len(apps))
        url = "https://%s/webapps/%s/%s" % (server["hostname"], project.project_key, apps[0][1])
        log("Liga de la webapp: %s" % url)
        return url
    except Exception as e:
        log("AVISO: no se pudo obtener la liga de la webapp; defina LC_WEBAPP_URL (%s: %s)"
            % (type(e).__name__, e))
        return ""


def _fmt(d):
    return d.strftime("%Y-%m-%d") if d else ""


def _historical_exists():
    import dataiku
    project = dataiku.api_client().get_default_project()
    return any(d["name"] == "historical" for d in project.list_datasets())


def seed_conserved_from_historical(state, settings, log=print):
    """Primera ejecución: respeta lo que ya se conservó con la webapp
    anterior (dataset `historical` de la instancia). Se hace una sola vez, haya
    o no marcas nuevas; después todo vive en JSON y el dataset ya no se lee. Si el dataset existe y no se puede leer, se detiene:
    seguir borraría lo que ahí se conservó."""
    if state.migrated():
        return
    rows = []
    if settings.migrar_historical:
        try:
            import dataiku
            rows = dataiku.Dataset("historical").get_dataframe().to_dict(orient="records")
        except Exception as e:
            try:
                exists = _historical_exists()
            except Exception:
                exists = True
            if exists:
                raise StateReadError(
                    "No se pudo leer el dataset historical (%s: %s). Si está vacío o no hay nada "
                    "que migrar, defina LC_MIGRAR_HISTORICAL=false." % (type(e).__name__, e))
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
    state.save_migrated(seeded)
    log("Migrados %d conservados desde el dataset historical" % len(seeded))


def server_name(server):
    """Nombre del servidor sin dominio, igual que en la webapp (sd-4c64-tuzr)."""
    return str(server.get("hostname") or "").split(".")[0]


def run(folder, state, settings, server, log=print, now=None):
    now = now or cal.now_local(settings.tz)
    today = now.date()
    outcome = {"lc_accion": "ninguna", "lc_enviar_aviso": "false", "lc_enviar_resultado": "false",
               "lc_servidor": server_name(server), "lc_scope": state.scope,
               "lc_webapp_url": "", "webapp_url": ""}

    outcome["lc_webapp_url"] = outcome["webapp_url"] = webapp_url(settings, server, log)
    seed_conserved_from_historical(state, settings, log)
    cycle = state.cycle()

    # 1) Depuración de una lista congelada con plazo vencido
    if cycle.get("status") == "pending":
        if not cycle.get("notice_sent_at"):
            log("El aviso del ciclo %s no se confirmó; se envía de nuevo con otro plazo."
                % cycle.get("cycle_id"))
            return _notice(folder, state, settings, cycle, now, outcome, log, cid=cycle.get("cycle_id"))
        deadline = datetime.strptime(cycle["deadline"], "%Y-%m-%d").date()
        if today < deadline:
            log("Ventana abierta hasta %s; nada que hacer hoy." % cycle["deadline"])
            outcome.update({"lc_accion": "ventana_abierta", "lc_plazo": cycle["deadline"]})
            return outcome
        return _purge(folder, state, settings, cycle, now, outcome, log)

    # 2) Aviso
    if cal.notice_due(today, settings, cycle.get("last_cycle_id")):
        return _notice(folder, state, settings, cycle, now, outcome, log)

    nxt = cal.next_notice(today, settings, cycle.get("last_cycle_id"))
    if not cal.is_cycle_month(today, settings):
        reason = "este mes no es de ciclo (LC_CICLO_MESES=%d)" % settings.ciclo_meses
    elif cal.cycle_id(today) == cycle.get("last_cycle_id"):
        reason = "el ciclo %s ya se hizo" % cycle["last_cycle_id"]
    else:
        reason = "aún no llega el día del aviso"
    log("Sin acciones: %s. Próximo aviso: %s" % (reason, _fmt(nxt)))
    outcome["lc_proximo_aviso"] = _fmt(nxt)
    return outcome


def confirm_notice(state, log=print, now=None):
    """Registra que el correo del aviso salió. Sin esto, la lista no se depura."""
    cycle = state.cycle()
    if cycle.get("status") != "pending":
        raise RuntimeError("No hay un ciclo en curso que confirmar.")
    cycle["notice_sent_at"] = (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    state.save_cycle(cycle)
    log("Aviso del ciclo %s confirmado; se depura el %s." % (cycle.get("cycle_id"), cycle.get("deadline")))


def _notice(folder, state, settings, cycle, now, outcome, log, cid=None):
    records = inventory.scan(folder, state.scope)
    candidates, _protected = retention.classify(
        records, now, settings, state.conserved(), state.backups())
    cid = cid or cal.cycle_id(now.date())

    if not candidates:
        cycle.update({"status": "idle", "last_cycle_id": cid, "items": [],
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

    deadline = cal.add_business_days(now.date(), settings.ventana_dias_habiles)
    items = [inventory.public(r) for r in candidates]
    cycle.update({
        "status": "pending", "cycle_id": cid,
        "notice_sent_at": "",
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


def _delete_items(folder, state, settings, items, cid, now, user="", failed=()):
    """Borra de S3 los bundles de `items` que nadie conservó ni liberó y que no
    están en `failed` (su último respaldo falló)."""
    conserved = state.conserved()
    released = state.released_in(cid)
    deleted = state.deleted()
    current = {r["id"]: r for r in inventory.scan(folder, state.scope)}
    rows = []
    stats = {"eliminados": 0, "conservados": 0, "pospuestos": 0, "no_encontrados": 0, "errores": 0}

    # Se registran antes de borrar: si la corrida se interrumpe, RESPALDO no
    # vuelve a subir lo que ya se borró. Al final se retiran los que siguen en S3.
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    for item in items:
        if item["id"] in current and item["id"] not in conserved \
                and item["id"] not in released and item["id"] not in failed:
            deleted[item["id"]] = {"s3_path": item["s3_path"], "proyecto": item["proyecto"],
                                   "ciclo": cid, "fecha": stamp}
    state.save_deleted(deleted)

    for item in items:
        row = dict(item, fecha_creacion=item["fecha"], fecha_depuracion=stamp,
                   ejecutado_por=user or AUTOMATIC)
        rec = current.get(item["id"])
        if item["id"] in conserved:
            row["resultado"] = "Conservado"
            stats["conservados"] += 1
            if rec is not None:
                deleted.pop(item["id"], None)
        elif rec is None and (deleted.get(item["id"]) or {}).get("ciclo") == cid:
            row["resultado"] = "Eliminado"  # en una corrida anterior que se interrumpió
            row["fecha_depuracion"] = deleted[item["id"]].get("fecha") or stamp
            stats["eliminados"] += 1
        elif item["id"] in released or (rec is not None and item["id"] in failed):
            row["resultado"] = ("Liberado" if item["id"] in released else "Último respaldo fallido") \
                + ": pasa al siguiente aviso"
            stats["pospuestos"] += 1
            if rec is not None:
                deleted.pop(item["id"], None)
        elif rec is None:
            row["resultado"] = "Ya no existe"
            stats["no_encontrados"] += 1
        else:
            try:
                for path in rec["files"]:
                    folder.delete_path(path)
                row["resultado"] = "Eliminado"
                stats["eliminados"] += 1
            except Exception as e:
                deleted.pop(item["id"], None)
                row["resultado"] = "Error: %s" % str(e)[:150]
                stats["errores"] += 1
        rows.append(row)

    state.save_deleted(deleted)
    return rows, stats


def _save_excel(state, rows, log):
    """Los bundles ya se borraron y el estado ya se guardó: un fallo aquí no debe
    detener el scenario. El reporte CSV sigue disponible en la webapp."""
    try:
        log("Reporte para el correo: %s" % state.save_last_report_excel(rows, REPORT_COLUMNS))
    except Exception as e:
        log("AVISO: no se pudo generar el Excel; el correo de resultado fallará por falta del "
            "adjunto (%s: %s)" % (type(e).__name__, e))


def run_now(folder, state, settings, server, request, log=print, now=None):
    """"Eliminar ahora" de la webapp. Con un ciclo en curso, adelanta su
    depuración y lo cierra. Sin ciclo, depura sin aviso previo: solo borra lo que
    el usuario confirmó y que en este momento sigue cumpliendo la regla. La
    última versión de un proyecto solo se borra si la eligió (`ultimas`)."""
    now = now or cal.now_local(settings.tz)
    seed_conserved_from_historical(state, settings, log)
    cycle = state.cycle()
    if request.get("no_vigente"):
        try:
            return _delete_inactive(folder, state, settings, server, cycle, request, now, log)
        except Exception as e:
            # La webapp muestra el motivo; el scenario también queda en error.
            state.save_purge_request(dict(request, fallo=str(e)[:300]))
            raise
    if cycle.get("status") == "pending":
        return _purge_early(folder, state, settings, server, cycle, request, now, log)
    candidates, protected = retention.classify(
        inventory.scan(folder, state.scope), now, settings, state.conserved(), state.backups())
    latest = set(request.get("ultimas") or [])
    wanted = set(request["ids"]) | latest
    chosen = [r for r in candidates if r["id"] in wanted]
    chosen += [r for r, reason in protected if reason == "ultima_version" and r["id"] in latest]
    items = [inventory.public(r) for r in chosen]
    cid = "manual_%s" % request["id"]
    rows, stats = _delete_items(folder, state, settings, items, cid, now, request.get("usuario"))
    stats["omitidos"] = len(wanted) - len(items)  # ya no existen o ya no cumplen la regla
    report = state.save_report("Reporte_Limpieza_%s_manual.csv" % request["id"], rows, REPORT_COLUMNS)
    # No toca last_cycle_id: el aviso trimestral sigue su calendario.
    cycle["last_result"] = dict(stats, ciclo="Manual", fecha=_fmt(now), reporte=report,
                                solicitud=request["id"], usuario=request.get("usuario", ""))
    state.save_cycle(cycle)
    log("Depuración manual de %s: %s" % (request.get("usuario"), stats))
    _save_excel(state, rows, log)
    return {
        "lc_accion": "depuracion", "lc_enviar_aviso": "false",
        "lc_enviar_resultado": "true" if items else "false",
        "lc_servidor": server_name(server), "lc_scope": state.scope,
        "lc_ciclo": "Manual",
        "lc_usuario": request.get("usuario", ""), "lc_reporte": report,
        "lc_eliminados": str(stats["eliminados"]), "lc_conservados": str(stats["conservados"]),
        "lc_errores": str(stats["errores"]),
    }


def _delete_inactive(folder, state, settings, server, cycle, request, now, log):
    """Elimina un solo bundle de un proyecto que ya no existe en Dataiku, aunque sea
    reciente o el último. Antes lo comprueba otra vez en DSS. No envía correo."""
    if server.get("flow") != "NEW":
        raise RuntimeError("En este servidor no se evalúa qué proyectos existen; no se borra nada.")
    if cycle.get("status") == "pending":
        raise RuntimeError("Existe un ciclo en curso; no se borra nada.")
    rec = next((r for r in inventory.scan(folder, state.scope) if r["id"] == request["no_vigente"]), None)
    if rec is None:
        raise RuntimeError("El bundle ya no existe en S3; no se borra nada.")
    if rec["id"] in state.conserved():
        raise RuntimeError("El bundle está conservado; no se borra nada.")
    if rec["proyecto"] in backup.listed_projects(settings, server):
        raise RuntimeError("El proyecto %s existe en Dataiku; no se borra nada." % rec["proyecto"])
    cid = "manual_%s" % request["id"]
    rows, stats = _delete_items(folder, state, settings, [inventory.public(rec)], cid, now,
                                request.get("usuario"))
    report = state.save_report("Reporte_Limpieza_%s_manual.csv" % request["id"], rows, REPORT_COLUMNS)
    cycle["last_result"] = dict(stats, ciclo="Manual", fecha=_fmt(now), reporte=report,
                                solicitud=request["id"], usuario=request.get("usuario", ""))
    state.save_cycle(cycle)
    log("Proyecto no vigente %s: %s de %s -> %s"
        % (rec["proyecto"], rec["bundle_name"], request.get("usuario"), stats))
    return {"lc_accion": "depuracion", "lc_enviar_aviso": "false", "lc_enviar_resultado": "false",
            "lc_servidor": server_name(server), "lc_scope": state.scope, "lc_ciclo": "Manual",
            "lc_usuario": request.get("usuario", ""), "lc_reporte": report,
            "lc_eliminados": str(stats["eliminados"]), "lc_conservados": str(stats["conservados"]),
            "lc_errores": str(stats["errores"])}


def _purge_early(folder, state, settings, server, cycle, request, now, log):
    """Depura la lista avisada antes de que venza el plazo, a petición del usuario."""
    if not cycle.get("notice_sent_at"):
        raise RuntimeError("El aviso del ciclo no se ha confirmado; no se borra nada.")
    if request.get("ultimas"):
        raise RuntimeError("Con un ciclo en curso no se eliminan últimas versiones; no se borra nada.")
    if deletable_ids(state, cycle) - set(request["ids"]):
        raise RuntimeError("La lista del ciclo cambió después de confirmarla; no se borra nada.")
    outcome = {"lc_enviar_aviso": "false", "lc_servidor": server_name(server), "lc_scope": state.scope}
    return _purge(folder, state, settings, cycle, now, outcome, log, request)


def failed_backup_ids(state, items):
    """Bundles avisados cuyo proyecto ya no tiene un último respaldo correcto:
    falló después del aviso. No se eliminan en este ciclo."""
    backups = state.backups()
    return {i["id"] for i in items if retention.last_backup_failed(backups.get(i["proyecto"]))}


def deletable_ids(state, cycle):
    """Bundles de la lista congelada que se eliminarían en este momento."""
    keep = (set(state.conserved()) | state.released_in(cycle.get("cycle_id"))
            | failed_backup_ids(state, cycle.get("items", [])))
    return {i["id"] for i in cycle.get("items", [])} - keep


def _purge(folder, state, settings, cycle, now, outcome, log, request=None):
    """`request`: solicitud de la webapp, si un usuario adelantó la depuración."""
    items = cycle.get("items", [])
    rows, stats = _delete_items(folder, state, settings, items, cycle.get("cycle_id"), now,
                                (request or {}).get("usuario"), failed_backup_ids(state, items))
    report = state.save_report("Reporte_Limpieza_%s.csv" % now.strftime("%Y-%m-%d_%H%M%S"),
                               rows, REPORT_COLUMNS)
    cycle.update({
        "status": "idle", "last_cycle_id": cycle.get("cycle_id"),
        "last_result": dict(stats, ciclo=cycle.get("cycle_id"), fecha=_fmt(now), reporte=report),
        "items": [],
    })
    if request:
        cycle["last_result"].update(solicitud=request["id"], usuario=request.get("usuario", ""))
        outcome["lc_usuario"] = request.get("usuario", "")
    state.save_cycle(cycle)
    log("Depuración %s: %s" % (cycle.get("cycle_id"), stats))
    _save_excel(state, rows, log)
    outcome.update({
        "lc_accion": "depuracion", "lc_enviar_resultado": "true",
        "lc_ciclo": str(cycle.get("cycle_id")), "lc_reporte": report,
        "lc_eliminados": str(stats["eliminados"]), "lc_conservados": str(stats["conservados"]),
        "lc_errores": str(stats["errores"]),
    })
    return outcome
