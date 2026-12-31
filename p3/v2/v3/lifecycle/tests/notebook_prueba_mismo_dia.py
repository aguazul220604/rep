# SOLO PARA PRUEBAS EN TUZR (SEGU). Va en un notebook de Python del proyecto,
# no en la webapp ni en los scenarios. No se instala en otros servidores.
#
#   "ver"        muestra en qué punto va el ciclo; no cambia nada
#   "reenviar"   el correo no llegó: el siguiente Run lo envía otra vez y no borra
#   "adelantar"  pone la fecha límite en hoy (entre el primer y el segundo Run)
#   "reiniciar"  permite repetir el aviso este mes (después del borrado)
ACCION = "ver"

import dataiku
from bundle_lifecycle import calendar_rules
from bundle_lifecycle.config import Settings, detect_server
from bundle_lifecycle.state import State

settings = Settings()
server = detect_server(settings)
assert server.get("nickname") == "SEGU", "Solo para TUZR (SEGU); este servidor es %s" % server["hostname"]

estado = State(dataiku.Folder(settings.state_folder), server["scope"])
ciclo = estado.cycle()

if ACCION == "reenviar":
    assert ciclo.get("status") == "pending", "No hay un ciclo en curso"
    ciclo["notice_sent_at"] = ""
    estado.save_cycle(ciclo)
elif ACCION == "adelantar":
    assert ciclo.get("status") == "pending", "No hay un ciclo en curso: falta el primer Run"
    assert ciclo.get("notice_sent_at"), "El aviso no está confirmado: revise los pasos 2 y 3 del scenario"
    ciclo["deadline"] = calendar_rules.now_local(settings.tz).strftime("%Y-%m-%d")
    estado.save_cycle(ciclo)
elif ACCION == "reiniciar":
    assert ciclo.get("status") != "pending", "Hay un ciclo en curso: falta el segundo Run"
    ciclo["last_cycle_id"] = None
    estado.save_cycle(ciclo)
elif ACCION != "ver":
    raise ValueError("ACCION debe ser ver, reenviar, adelantar o reiniciar")

print("Acción:", ACCION)
print("Estado:", "en curso" if ciclo.get("status") == "pending" else "sin ciclo en curso")
print("Aviso confirmado:", ciclo.get("notice_sent_at") or "no")
print("Fecha límite:", ciclo.get("deadline") or "-")
print("Bundles en la lista:", len(ciclo.get("items") or []))
print("Último ciclo terminado:", ciclo.get("last_cycle_id") or "-")
