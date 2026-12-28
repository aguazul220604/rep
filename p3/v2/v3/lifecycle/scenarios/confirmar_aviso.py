# Scenario AVISO_DEPURACION  ·  paso 3 "Execute Python code"
# Va justo después del "Send message" del aviso y registra que el correo salió.
#   Run condition: la misma del paso 2 (variable lc_enviar_aviso == "true"),
#   y solo si ningún paso anterior falló.
# Si no corre, el siguiente día hábil se reenvía el aviso con un plazo nuevo.
import dataiku

from bundle_lifecycle import calendar_rules, cycle
from bundle_lifecycle.config import Settings, detect_server
from bundle_lifecycle.state import State

settings = Settings()
server = detect_server(settings)
if server["known"] and server.get("cleanup"):
    state = State(dataiku.Folder(settings.folder), server["scope"],
                  dry_run=settings.dry_run, servers=settings.servers)
    cycle.confirm_notice(state, now=calendar_rules.now_local(settings.tz))
else:
    print("Este servidor no depura: no hay aviso que confirmar.")
