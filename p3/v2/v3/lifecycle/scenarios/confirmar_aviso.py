# Scenario AVISO_DEPURACION  ·  paso 3 "Execute Python code"
# Va justo después del "Send message" del aviso y registra que el correo salió.
#   Run this step: "If no prior step failed", sin condición.
#   El paso 2 debe llamarse ENVIAR_AVISO: aquí se revisa su resultado, y solo
#   con SUCCESS se confirma. Si se omitió o falló, este paso falla y no se borra.
# Si no corre, el siguiente día hábil se reenvía el aviso con un plazo nuevo.
import dataiku
from dataiku.scenario import Scenario

from bundle_lifecycle import calendar_rules, cycle
from bundle_lifecycle.config import Settings, detect_server
from bundle_lifecycle.state import open_state

settings = Settings()
server = detect_server(settings)
variables = Scenario().get_all_variables()


def value(name):
    return str(variables.get(name) or "").strip('"')  # DSS puede entregarlos entre comillas


if value("lc_enviar_aviso").lower() != "true":
    print("Esta ejecución no envió un aviso: no hay nada que confirmar.")
elif server["known"] and server.get("cleanup"):
    result = value("stepOutcome_ENVIAR_AVISO")
    if result != "SUCCESS":
        raise Exception("El aviso no se confirma y no se borrará nada: el paso ENVIAR_AVISO terminó en '%s'. "
                        "Pasos registrados: %s" % (result or "sin resultado", sorted(
                            k for k in variables if k.startswith("stepOutcome_"))))
    state = open_state(settings, server, dataiku.Folder(settings.folder))
    cycle.confirm_notice(state, now=calendar_rules.now_local(settings.tz))
else:
    print("Este servidor no depura: no hay aviso que confirmar.")
