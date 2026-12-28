# Scenario AVISO_DEPURACION  ·  paso 1 "Execute Python code"
# Trigger: lunes a viernes 09:00 (America/Mexico_City). Solo en servidores con
# cleanup=True (AFU8 para el pool LEGACY; EILW, COXA, G004 y TUZR para el suyo).
#
# Pasos siguientes del scenario (configurados en la UI):
#   2. "Send message" (aviso, plantilla e.html)
#        Run condition: variable lc_enviar_aviso == "true"
#   3. "Execute Python code" con confirmar_aviso.py
#        MISMA condición que el paso 2, y solo si ningún paso anterior falló.
#        Sin esta confirmación no se borra nada: el aviso se reenvía.
#   4. "Send message" (resultado de la depuración)
#        Run condition: variable lc_enviar_resultado == "true"
import dataiku
from dataiku.scenario import Scenario

from bundle_lifecycle import cycle
from bundle_lifecycle.config import Settings, detect_server
from bundle_lifecycle.state import State

settings = Settings()
server = detect_server(settings)
print("Servidor: %s | %s" % (server["hostname"], server))

outcome = {"lc_accion": "ninguna", "lc_enviar_aviso": "false", "lc_enviar_resultado": "false"}
if not server["known"]:
    print("Host fuera del mapa de servidores: no se hace nada.")
elif not server.get("cleanup"):
    print("Este servidor no depura su pool (lo hace otro servidor del mismo scope).")
else:
    folder = dataiku.Folder(settings.folder)
    state = State(folder, server["scope"], dry_run=settings.dry_run, servers=settings.servers)
    owner = "DEPURACION@" + server["nickname"]
    ok, holder = state.acquire_lock(owner, settings.lock_ttl_horas)
    if not ok:
        raise Exception("Otra ejecución tiene el candado: %s" % holder)
    try:
        outcome = cycle.run(folder, state, settings, server)
    finally:
        state.release_lock(owner)

print(outcome)
Scenario().set_scenario_variables(**outcome)
