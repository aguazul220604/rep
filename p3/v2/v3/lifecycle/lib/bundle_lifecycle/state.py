"""Estado compartido del ciclo, guardado en el propio bucket.

Vive en S3 (no en datasets de cada instancia) para que PROD y COB, que
comparten el pool LEGACY, vean exactamente lo mismo.

  _lifecycle/{scope}/cycle.json       lista congelada y resultado del último ciclo
  _lifecycle/{scope}/conserved.json   bundles marcados "Conservar" (permanente)
  _lifecycle/{scope}/deleted.json     registro de borrados (evita re-subidas)
  _lifecycle/{scope}/backups.json     último respaldo por proyecto (flujo NEW)
  _lifecycle/{scope}/last_backup.json resumen de la última corrida de RESPALDO
  _lifecycle/{scope}/progress.json    avance de la corrida de RESPALDO en curso
  _lifecycle/{scope}/runs/*.json      historial: un archivo por corrida de RESPALDO
  _lifecycle/{scope}/lock.json        candado entre RESPALDO y DEPURACION
  _lifecycle/{scope}/reports/*.csv    reportes de cada depuración

En modo simulación (LC_DRY_RUN) se escribe en archivos *.dryrun.json para no
contaminar el estado real.
"""
import csv
import io
import json
from datetime import datetime, timedelta

from .config import STATE_ROOT


class StateReadError(Exception):
    """Un archivo de estado existe (o no se sabe si existe) y no se pudo leer."""


class State(object):
    def __init__(self, folder, scope, dry_run=False):
        self.folder = folder
        self.scope = scope
        self.dry_run = dry_run
        self.base = "/%s/%s" % (STATE_ROOT, scope)

    def _path(self, name, shared=False):
        # conserved y deleted se leen siempre del archivo real: son decisiones
        # de usuarios y deben respetarse también en una simulación.
        suffix = ".dryrun.json" if (self.dry_run and not shared) else ".json"
        return "%s/%s%s" % (self.base, name, suffix)

    def read(self, name, default, shared=False):
        try:
            with self.folder.get_download_stream(self._path(name, shared)) as s:
                return json.loads(s.read().decode("utf-8"))
        except Exception:
            return default

    def read_strict(self, name, default, shared=False):
        """Como read(), pero solo devuelve `default` si se confirma que el
        archivo no existe. Ante cualquier otra falla se detiene: tomar por vacía
        la lista de conservados haría que la depuración los borrara."""
        path = self._path(name, shared)
        try:
            with self.folder.get_download_stream(path) as s:
                return json.loads(s.read().decode("utf-8"))
        except Exception as e:
            cause = "%s: %s" % (type(e).__name__, e)
        try:
            exists = any(("/" + p.lstrip("/")).endswith(path)
                         for p in self.folder.list_paths_in_partition() or [])
        except Exception as e:
            raise StateReadError("No se pudo leer %s ni confirmar si existe (%s)" % (path, e))
        if exists:
            raise StateReadError("No se pudo leer %s (%s)" % (path, cause))
        return default

    def write(self, name, value, shared=False):
        if shared and self.dry_run:
            return
        data = json.dumps(value, ensure_ascii=False, indent=1, default=str)
        self.folder.upload_data(self._path(name, shared), data.encode("utf-8"))

    # ---- datos con significado ------------------------------------------
    def cycle(self):
        return self.read_strict("cycle", {"status": "idle", "last_cycle_id": None})

    def save_cycle(self, value):
        self.write("cycle", value)

    def conserved(self):
        return self.read_strict("conserved", {}, shared=True)

    def save_conserved(self, value):
        self.write("conserved", value, shared=True)

    def deleted(self):
        return self.read_strict("deleted", {}, shared=True)

    def save_deleted(self, value):
        self.write("deleted", value, shared=True)

    def backups(self):
        return self.read_strict("backups", {})

    def save_backups(self, value):
        self.write("backups", value)

    def save_last_backup(self, value):
        self.write("last_backup", value)

    def last_backup(self):
        return self.read("last_backup", {})

    # ---- historial y avance de RESPALDO -----------------------------------
    # Un archivo por corrida: PROD y COB comparten scope y no deben pisarse.
    def _runs_dir(self):
        return "%s/%s/" % (self.base, "runs_dryrun" if self.dry_run else "runs")

    def save_run(self, summary):
        data = json.dumps(summary, ensure_ascii=False, indent=1, default=str)
        self.folder.upload_data("%s%s.json" % (self._runs_dir(), summary["id"]), data.encode("utf-8"))

    def runs(self, limit=30):
        """Últimas corridas, de la más reciente a la más antigua."""
        prefix = self._runs_dir()
        paths = ["/" + p.lstrip("/") for p in self.folder.list_paths_in_partition() or []]
        paths = sorted((p for p in paths if p.startswith(prefix) and p.endswith(".json")), reverse=True)
        out = []
        for path in paths[:limit]:
            try:
                with self.folder.get_download_stream(path) as s:
                    out.append(json.loads(s.read().decode("utf-8")))
            except Exception:
                continue
        return out

    def progress(self):
        return self.read("progress", {})

    def save_progress(self, value):
        self.write("progress", value)

    def current_lock(self, ttl_horas):
        """Candado vigente, o None si no hay o ya venció."""
        lock = self.read("lock", None, shared=True)
        try:
            since = datetime.strptime(lock["at"], "%Y-%m-%d %H:%M:%S")
        except Exception:
            return None
        return lock if datetime.now() - since < timedelta(hours=ttl_horas) else None

    def save_report(self, filename, rows, columns):
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        sub = "reports_dryrun" if self.dry_run else "reports"
        path = "%s/%s/%s" % (self.base, sub, filename)
        self.folder.upload_data(path, out.getvalue().encode("utf-8"))
        return path

    # ---- candado ----------------------------------------------------------
    def acquire_lock(self, owner, ttl_horas):
        """Candado de mejor esfuerzo (S3 no tiene escritura atómica condicional).
        Los horarios de RESPALDO y DEPURACION no se traslapan; esto cubre
        ejecuciones manuales o corridas que se alargan."""
        current = self.read("lock", None, shared=True) if not self.dry_run else None
        now = datetime.now()
        if current:
            try:
                since = datetime.strptime(current["at"], "%Y-%m-%d %H:%M:%S")
                if now - since < timedelta(hours=ttl_horas) and current.get("owner") != owner:
                    return False, current
            except Exception:
                pass
        self.write("lock", {"owner": owner, "at": now.strftime("%Y-%m-%d %H:%M:%S")}, shared=True)
        return True, None

    def release_lock(self):
        if self.dry_run:
            return
        try:
            self.folder.delete_path(self._path("lock", shared=True))
        except Exception:
            pass
