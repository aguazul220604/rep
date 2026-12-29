# Scenario AVISO_DEPURACION  ·  paso 3 "Execute Python code"
# Va justo después del "Send message" del aviso y registra que el correo salió.
#   Run this step: "If no prior step failed". El paso 2 debe tener marcado
#   "Fail on send failure"; si no, un correo fallido se tomaría como enviado.
#   No necesita condición: aquí se revisa si esta ejecución envió un aviso.
# Si no corre, el siguiente día hábil se reenvía el aviso con un plazo nuevo.
import dataiku
from dataiku.scenario import Scenario

from bundle_lifecycle import calendar_rules, cycle
from bundle_lifecycle.config import Settings, detect_server
from bundle_lifecycle.state import open_state

settings = Settings()
server = detect_server(settings)
# DSS puede entregar los valores entre comillas.
sent = str(Scenario().get_all_variables().get("lc_enviar_aviso", "")).strip('"').lower() == "true"
if not sent:
    print("Esta ejecución no envió un aviso: no hay nada que confirmar.")
elif server["known"] and server.get("cleanup"):
    state = open_state(settings, server, dataiku.Folder(settings.folder))
    cycle.confirm_notice(state, now=calendar_rules.now_local(settings.tz))
else:
    print("Este servidor no depura: no hay aviso que confirmar.")
