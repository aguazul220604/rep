"""RESPALDO: sube bundles a S3. Sustituye a s3.py.

Cambios respecto a s3.py:
  - LEGACY no vuelve a subir un bundle que la depuración ya borró
    (consulta lifecycle/LEGACY/deleted.json, compartido por PROD y COB).
  - NEW solo respalda proyectos que cambiaron desde su último respaldo o cuyo
    último respaldo ya no está en S3 (se eliminó desde la webapp), salvo con
    force=True, que los respalda todos. El scenario RESPALDO siempre usa force=True.
  - NEW: si el bundle de un proyecto no se puede generar (p. ej. incluye un
    modelo guardado que ya se borró), se sube la exportación del proyecto con
    el mismo nombre {fecha}.zip, sin modificar el proyecto. Queda como aviso, no error.
  - Sin API key en el código. NEW lista y exporta los proyectos con la API key
    del secreto indicado en LC_API_KEY_SECRET; si esa variable está vacía, con
    la de la variable de entorno DSS_API_KEY; y si tampoco existe, con los
    permisos del usuario de Run as.
  - Un host fuera del mapa de servidores no hace nada.
"""
import os
from datetime import datetime

from . import inventory
from .config import LEGACY_BASE_DIR, PROJECT_BUNDLES_SEGMENT

MAX_ERR = 200


def _err(e):
    return ("%s: %s" % (type(e).__name__, e))[:MAX_ERR]


# --------------------------------------------------------------------------
# LEGACY (AFU8 / JVPI): respaldos de activación del disco -> pool compartido
# --------------------------------------------------------------------------
def run_legacy(folder, state, settings, log=print):
    base_dir = LEGACY_BASE_DIR
    if not os.path.isdir(base_dir) or not os.access(base_dir, os.R_OK):
        raise RuntimeError("No se puede leer %s" % base_dir)

    existing = {inventory.norm(p) for p in folder.list_paths_in_partition() or []}
    deleted = state.deleted()
    deleted_paths = {inventory.norm(v.get("s3_path")) for v in deleted.values()}

    stats = {"subidos": 0, "omitidos_existentes": 0, "omitidos_borrados": 0, "errores": 0}
    errors = []
    for root, _dirs, files in os.walk(base_dir):
        for name in files:
            local = os.path.join(root, name)
            rel = os.path.relpath(local, base_dir).split(os.sep)
            if len(rel) < 2:
                continue
            project, bundle_dir = rel[0], rel[1]
            # Mismo formato que s3.py, para convivir con lo que ya existe en S3.
            s3_path = "%s/%s/%s" % (project, PROJECT_BUNDLES_SEGMENT, "/".join(rel[1:]))
            bundle_path = inventory.norm("%s/%s/%s" % (project, PROJECT_BUNDLES_SEGMENT, bundle_dir))
            if _matches_deleted(bundle_path, deleted_paths):
                stats["omitidos_borrados"] += 1
                continue
            if inventory.norm(s3_path) in existing or _exists_with_prefix(s3_path, existing):
                stats["omitidos_existentes"] += 1
                continue
            try:
                with open(local, "rb") as fh:
                    folder.upload_stream(s3_path, fh)
                stats["subidos"] += 1
            except Exception as e:
                stats["errores"] += 1
                errors.append({"archivo": s3_path, "error": _err(e)})
                log("ERROR %s -> %s" % (s3_path, _err(e)))
    return stats, errors


def _strip_dataiku(path):
    p = inventory.norm(path)
    return p[len("/dataiku"):] if p.lower().startswith("/dataiku/") else p


def _matches_deleted(bundle_path, deleted_paths):
    target = _strip_dataiku(bundle_path)
    return any(_strip_dataiku(d) == target for d in deleted_paths)


def _exists_with_prefix(s3_path, existing):
    # La carpeta puede listar las rutas con prefijo "dataiku/" según su configuración.
    return inventory.norm("dataiku/" + s3_path) in existing


# --------------------------------------------------------------------------
# NEW (EILW / COXA / G004 / TUZR): exporta por API -> dataiku/{ENV}/{NICK}/
# --------------------------------------------------------------------------
def _secret(name):
    """Secreto del usuario con el que corre el scenario (Run as)."""
    import dataiku
    info = dataiku.api_client().get_auth_info(with_secrets=True) or {}
    for secret in info.get("secrets") or []:
        if secret.get("key") == name:
            return str(secret.get("value") or "").strip()
    return ""


def _env_api_key():
    return os.environ.get("DSS_API_KEY", "").strip()


def _uses_api_key(settings):
    return bool(settings.api_key_secret or _env_api_key())


def _auth_source(settings):
    if settings.api_key_secret:
        return "API key"
    return "API key de DSS_API_KEY" if _env_api_key() else "permisos del usuario de Run as"


def _client(settings, server):
    default_host = settings.dss_url or "http://%s:11000" % server["hostname"]
    if settings.api_key_secret:
        host = default_host
        key = _secret(settings.api_key_secret)
        if not key:
            # Seguir con los permisos del usuario respaldaría solo los proyectos
            # que él ve, sin marcar error.
            raise RuntimeError("El usuario de Run as no tiene el secreto '%s' (LC_API_KEY_SECRET); "
                               "no se respalda nada." % settings.api_key_secret)
    else:
        host = os.environ.get("DSS_HOST", "").strip() or default_host
        key = _env_api_key()
    if key:
        import dataikuapi
        client = dataikuapi.DSSClient(host, key)
        try:
            client._session.verify = False
        except Exception:
            pass
        return client
    import dataiku
    return dataiku.api_client()


def listed_projects(settings, server):
    """Claves de los proyectos que existen ahora en DSS. Exige una API key: los
    permisos de Run as solo muestran una parte y los demás parecerían no existir."""
    if not _uses_api_key(settings):
        raise RuntimeError("Se requiere la API key (LC_API_KEY_SECRET) para comprobar qué proyectos "
                           "existen en Dataiku.")
    keys = set(_client(settings, server).list_project_keys() or [])
    if not keys:
        raise RuntimeError("DSS no devolvió ningún proyecto; no se puede comprobar cuáles existen.")
    return keys


def _save_projects(state, settings, keys):
    """Lista con la que la webapp distingue los proyectos no vigentes. Sin API key
    no se ven todos: solo se agregan los nuevos a una lista ya confiable."""
    if not keys:
        return
    if _uses_api_key(settings):
        state.save_projects(keys)
        return
    known = state.projects()
    if known is not None and keys - known:
        state.save_projects(keys | known)


def _last_modified(project_info):
    tag = project_info.get("versionTag") or {}
    return tag.get("lastModifiedOn") or 0


def _close(stream):
    try:
        stream.close()
    except Exception:
        pass


def _upload(folder, s3_path, stream):
    try:
        raw = getattr(stream, "raw", stream)
        if hasattr(raw, "decode_content"):
            raw.decode_content = True
        folder.upload_stream(s3_path, raw)
    finally:
        # Sin cerrar el stream, el cliente de DSS queda inutilizable.
        _close(stream)


def _project_export(project, cause):
    """Exportación del proyecto, que no usa la configuración de bundles. Con las
    opciones por defecto no incluye datos ni modelos guardados."""
    try:
        return project.get_export_stream()
    except Exception as e:
        raise RuntimeError("%s | Exportación de proyecto: %s" % (_err(cause)[:120], _err(e)[:70]))


def run_new(folder, state, settings, server, log=print, force=False, on_progress=None):
    client = _client(settings, server)
    backups = state.backups()
    stats = {"subidos": 0, "sin_cambios": 0, "alternos": 0, "errores": 0}
    errors = []

    try:
        projects = client.list_projects()
    except Exception:
        projects = [{"projectKey": k} for k in client.list_project_keys()]

    existing = {_strip_dataiku(p) for p in folder.list_paths_in_partition() or []}
    projects = sorted((p for p in projects if p.get("projectKey")), key=lambda p: p["projectKey"])
    log("Proyectos visibles: %d (%s)" % (
        len(projects), _auth_source(settings)))
    _save_projects(state, settings, {p["projectKey"] for p in projects})
    for idx, info in enumerate(projects):
        pkey = info["projectKey"]
        if on_progress:
            on_progress(idx, len(projects), pkey, stats)
        modified = _last_modified(info)
        prev = backups.get(pkey) or {}
        last_path = prev.get("last_s3_path")
        in_s3 = not last_path or _strip_dataiku(last_path) in existing
        if (not force and in_s3 and modified and prev.get("last_status") == "ok"
                and prev.get("last_modified_on") == modified):
            stats["sin_cambios"] += 1
            continue

        bundle = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        s3_path = "dataiku/%s/%s/%s/%s.zip" % (server["env"], server["nickname"], pkey, bundle)
        project = client.get_project(pkey)
        created = False
        notice = ""
        try:
            try:
                project.export_bundle(bundle)
                created = True
                stream = project.get_exported_bundle_archive_stream(bundle)
            except Exception as e:
                stream = _project_export(project, e)
                notice = _err(e)
                log("AVISO %s: sin bundle, se sube la exportación del proyecto -> %s" % (pkey, notice))
            _upload(folder, s3_path, stream)
            backups[pkey] = {"last_status": "ok", "last_modified_on": modified,
                             "last_s3_path": s3_path, "at": _now()}
            if notice:
                backups[pkey]["aviso"] = notice
                stats["alternos"] += 1
            stats["subidos"] += 1
        except Exception as e:
            backups[pkey] = dict(prev, last_status="error", last_error=_err(e), at=_now())
            stats["errores"] += 1
            errors.append({"proyecto": pkey, "error": _err(e)})
            log("ERROR %s -> %s" % (pkey, _err(e)))
        finally:
            if created:
                try:
                    project.delete_exported_bundle(bundle)
                except Exception as e:
                    log("AVISO: no se pudo borrar el bundle %s de %s: %s" % (bundle, pkey, e))
        # Se guarda por proyecto: si la corrida se interrumpe, no se pierde lo hecho.
        state.save_backups(backups)

    return stats, errors


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
