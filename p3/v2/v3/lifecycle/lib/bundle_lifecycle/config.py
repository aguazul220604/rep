"""Configuración del ciclo de vida de bundles.

Todo lo que se puede ajustar sin tocar código vive en variables del proyecto
(prefijo LC_). Los valores por defecto de abajo aplican si la variable no existe.
"""
import json
import os
import socket

# --------------------------------------------------------------------------
# Servidores vigentes (dic-2026). Un host que no esté aquí NO respalda ni
# depura. Se puede sobrescribir completo con la variable LC_SERVERS (JSON).
#   scope    : prefijo lógico en S3 que el servidor administra
#   flow     : LEGACY (lee respaldos de activación del disco) | NEW (exporta por API)
#   cleanup  : si este servidor ejecuta AVISO_DEPURACION para su scope
# --------------------------------------------------------------------------
DEFAULT_SERVERS = {
    "sd-90d4-afu8": {"flow": "LEGACY", "env": "PROD", "nickname": "PROD", "cleanup": True},
    "sd-xt24-jvpi": {"flow": "LEGACY", "env": "PROD", "nickname": "COB", "cleanup": False},
    "sd-7u15-eilw": {"flow": "NEW", "env": "PROD-1", "nickname": "DKUF", "cleanup": True},
    "sd-fkub-coxa": {"flow": "NEW", "env": "UAT", "nickname": "DKUU", "cleanup": True},
    "sd-2edj-g004": {"flow": "NEW", "env": "UAT", "nickname": "RISU", "cleanup": True},
    "sd-4c64-tuzr": {"flow": "NEW", "env": "UAT", "nickname": "SEGU", "cleanup": True},
}

LEGACY_BASE_DIR = "/dataiku/dss_data/bundle_activation_backups/"
PROJECT_BUNDLES_SEGMENT = "project_bundles"
NEW_FLOW_EXTENSIONS = (".zip", ".gz", ".tar.gz", ".tgz")
STATE_ROOT = "_lifecycle"  # ubicación anterior, en la carpeta de respaldos
# En LC_STATE_FOLDER, sin guion bajo: HDFS trata como ocultas las rutas que
# empiezan con "_" y DSS no las lista.
STATE_DIR = "lifecycle"

DEFAULTS = {
    "LC_FOLDER": "S3_Bundle_Backup_Path",
    "LC_STATE_FOLDER": "Backup_Lifecycle_State",  # JSON y reportes, separados de los respaldos
    "LC_RETENCION_DIAS": 180,
    "LC_CICLO_MESES": 3,
    "LC_CICLO_MES_INICIO": 1,            # 1 = ene/abr/jul/oct con ciclo de 3 meses
    "LC_AVISO_REGLA": "primer_martes",   # primer_dia_habil | primer_lunes ... primer_viernes
    "LC_VENTANA_DIAS_HABILES": 1,
    "LC_FESTIVOS": "",                   # "2027-01-01,2027-02-01,..."
    "LC_TZ": "America/Mexico_City",
    "LC_LOCK_TTL_HORAS": 6,
    "LC_WEBAPP_URL": "",
    "LC_MIGRAR_HISTORICAL": "true",              # false: no hay nada que migrar de la webapp anterior
    "LC_SCENARIO_RESPALDO": "RESPALDO",          # id del scenario que lanza el botón
    "LC_GRUPOS_RESPALDO": "administrators",      # grupos DSS que pueden usarlo, separados por coma
    "LC_SCENARIO_DEPURACION": "AVISO_DEPURACION",  # id del scenario que lanza "Eliminar ahora"
    "LC_GRUPOS_DEPURACION": "administrators",      # grupos DSS que pueden usarlo, separados por coma
}


def _project_variables():
    try:
        import dataiku
        return dataiku.get_custom_variables() or {}
    except Exception:
        return {}


class Settings(object):
    def __init__(self, overrides=None):
        raw = dict(DEFAULTS)
        raw.update({k: v for k, v in _project_variables().items() if k.startswith("LC_")})
        raw.update(overrides or {})
        self.raw = raw
        self.folder = str(raw["LC_FOLDER"])
        self.state_folder = str(raw["LC_STATE_FOLDER"]).strip()
        self.retencion_dias = max(1, int(raw["LC_RETENCION_DIAS"]))
        self.ciclo_meses = max(1, int(raw["LC_CICLO_MESES"]))
        self.ciclo_mes_inicio = min(12, max(1, int(raw["LC_CICLO_MES_INICIO"])))
        self.aviso_regla = str(raw["LC_AVISO_REGLA"]).strip().lower()
        self.ventana_dias_habiles = max(1, int(raw["LC_VENTANA_DIAS_HABILES"]))
        self.festivos = _parse_dates(raw["LC_FESTIVOS"])
        self.tz = str(raw["LC_TZ"])
        self.lock_ttl_horas = float(raw["LC_LOCK_TTL_HORAS"])
        self.webapp_url = str(raw["LC_WEBAPP_URL"])
        self.migrar_historical = str(raw["LC_MIGRAR_HISTORICAL"]).strip().lower() not in ("0", "false", "no")
        self.scenario_respaldo = str(raw["LC_SCENARIO_RESPALDO"]).strip()
        self.grupos_respaldo = {g.strip() for g in str(raw["LC_GRUPOS_RESPALDO"]).split(",") if g.strip()}
        self.scenario_depuracion = str(raw["LC_SCENARIO_DEPURACION"]).strip()
        self.grupos_depuracion = {g.strip() for g in str(raw["LC_GRUPOS_DEPURACION"]).split(",") if g.strip()}
        servers = raw.get("LC_SERVERS")
        if isinstance(servers, str) and servers.strip():
            servers = json.loads(servers)
        self.servers = servers if isinstance(servers, dict) and servers else DEFAULT_SERVERS


def _parse_dates(value):
    from datetime import date
    if isinstance(value, (list, tuple)):
        items = value
    else:
        items = [x for x in str(value or "").replace(";", ",").split(",")]
    out = set()
    for item in items:
        item = str(item).strip()
        if not item:
            continue
        try:
            y, m, d = (int(p) for p in item[:10].split("-"))
            out.add(date(y, m, d))
        except ValueError:
            continue
    return out


def current_hostname():
    for candidate in (socket.gethostname(), os.environ.get("HOSTNAME", "")):
        value = str(candidate or "").strip().lower()
        if value:
            return value
    return "unknown"


def detect_server(settings, hostname=None):
    """Devuelve el servidor actual o uno con known=False (que no hace nada)."""
    host = (hostname or current_hostname()).lower()
    for ident, info in settings.servers.items():
        if ident.lower() in host:
            server = dict(info)
            server.update({"hostname": host, "ident": ident, "known": True})
            server["scope"] = scope_of(server)
            return server
    return {"hostname": host, "known": False, "flow": None, "cleanup": False, "scope": None}


def nicknames_of_scope(scope, servers=None):
    """Servidores que comparten un scope. Siempre incluye los de DEFAULT_SERVERS:
    si LC_SERVERS omite uno, sus marcas "Conservar" se siguen respetando. Por lo
    mismo, no quite PROD ni COB de DEFAULT_SERVERS sin mover antes sus marcas."""
    infos = list(DEFAULT_SERVERS.values()) + list((servers or {}).values())
    return sorted({i["nickname"] for i in infos if scope_of(i) == scope})


def scope_of(server):
    """Pool de S3 que administra el servidor. PROD y COB comparten LEGACY."""
    if server.get("flow") == "LEGACY":
        return "LEGACY"
    return "%s/%s" % (server["env"], server["nickname"])
