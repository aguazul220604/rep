# Scenario RESPALDO  ·  paso "Execute Python code"
# Trigger: lunes 10:00 (America/Mexico_City). No a las 09:00: a esa hora corre
# AVISO_DEPURACION y uno de los dos fallaría por el candado.
# Respalda siempre todos los proyectos, hayan cambiado o no: por horario, a mano
# en DSS o con el botón "Ejecutar respaldo" de la webapp, que manda por
# parámetros del trigger: origen y usuario.
import dataiku
from dataiku.scenario import Scenario
from datetime import datetime

from bundle_lifecycle import backup
from bundle_lifecycle.config import Settings, detect_server
from bundle_lifecycle.state import open_state

FMT = "%Y-%m-%d %H:%M:%S"

settings = Settings()
server = detect_server(settings)
print("Servidor: %s | %s" % (server["hostname"], server))

try:
    params = Scenario().get_trigger_params() or {}
except Exception as e:
    print("Sin parámetros de trigger: %s" % e)
    params = {}
try:
    trigger_type = str(Scenario().get_trigger_type() or "")
except Exception as e:
    print("Sin tipo de trigger: %s" % e)
    trigger_type = ""
# "temporal" es el tipo de los triggers por horario. Solo sirve para el historial.
scheduled = trigger_type == "temporal"
print("Trigger: %s | se respaldan todos los proyectos" % (trigger_type or "desconocido"))

if not server["known"]:
    print("Host fuera del mapa de servidores: no se respalda nada.")
else:
    folder = dataiku.Folder(settings.folder)
    state = open_state(settings, server, folder)
    started = datetime.now()
    run = {"id": "%s_%s" % (started.strftime("%Y%m%d_%H%M%S"), server["nickname"]),
           "servidor": server["nickname"], "origen": params.get("origen") or ("programado" if scheduled else "manual"),
           "usuario": params.get("usuario") or "",
           "inicio": started.strftime(FMT)}

    def on_progress(done, total, project, stats):
        try:
            state.save_progress({"id": run["id"], "inicio": run["inicio"], "hechos": done,
                                 "total": total, "proyecto": project, "stats": dict(stats)})
        except Exception as e:
            print("AVISO: no se pudo guardar el avance: %s" % e)

    owner = "RESPALDO@" + server["nickname"]
    locked, fatal = False, None
    stats, errors = {"subidos": 0, "errores": 0}, []
    try:
        locked, holder = state.acquire_lock(owner, settings.lock_ttl_horas)
        if not locked:
            raise Exception("Otra ejecución tiene el candado: %s" % holder)
        if server["flow"] == "LEGACY":
            stats, errors = backup.run_legacy(folder, state, settings)
        else:
            stats, errors = backup.run_new(folder, state, settings, server,
                                           force=True, on_progress=on_progress)
    except Exception as e:
        # También queda en el historial una corrida que falló completa.
        fatal = e
        run["fallo"] = ("%s: %s" % (type(e).__name__, e))[:300]
    finally:
        if locked:
            state.release_lock(owner)

    run.update({"fin": datetime.now().strftime(FMT), "stats": stats, "errores": errors[:50]})
    print(run)
    state.save_run(run)
    state.save_last_backup(run)
    Scenario().set_scenario_variables(
        lc_respaldo_subidos=str(stats.get("subidos", 0)),
        lc_respaldo_errores=str(stats.get("errores", 0)),
    )
    if fatal:
        raise fatal
    if stats.get("errores"):
        # El scenario queda en WARNING/FAILED para que se note; lo subido se conserva.
        raise Exception("Respaldo con %d errores (ver log y last_backup.json)" % stats["errores"])
