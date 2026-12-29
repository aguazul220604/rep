"""Estado compartido del ciclo, en su propia carpeta administrada (LC_STATE_FOLDER).

La carpeta de los respaldos (LC_FOLDER) solo guarda respaldos. En PROD y COB,
que comparten el pool LEGACY, la carpeta de estado debe apuntar a la misma ruta
(HDFS): así ven las mismas marcas. AVISO_DEPURACION lo comprueba antes de actuar.

  _lifecycle/{scope}/server_{NICK}.json  ese servidor ya usa esta carpeta
  _lifecycle/{scope}/cycle.json       lista congelada y resultado del último ciclo
  _lifecycle/{scope}/conserved.json   conservados migrados de la webapp anterior; lo
                                      escribe una sola vez la migración
  _lifecycle/{scope}/marks_{NICK}.json  "Conservar" y "Liberar" hechos desde la webapp
                                      de cada servidor (gana la marca más reciente)
  _lifecycle/{scope}/deleted.json     registro de borrados (evita re-subidas)
  _lifecycle/{scope}/backups.json     último respaldo por proyecto (flujo NEW)
  _lifecycle/{scope}/last_backup.json resumen de la última corrida de RESPALDO
  _lifecycle/{scope}/progress.json    avance de la corrida de RESPALDO en curso
  _lifecycle/{scope}/runs/*.json      historial: un archivo por corrida de RESPALDO
  _lifecycle/{scope}/lock_*.json      candado entre RESPALDO y DEPURACION, uno por dueño
  _lifecycle/{scope}/reports/*.csv    reportes de cada depuración

En modo simulación (LC_DRY_RUN) se escribe en archivos *.dryrun.json para no
contaminar el estado real.
"""
import csv
import io
import json
import threading
import time
from datetime import datetime, timedelta

from .config import STATE_ROOT, nicknames_of_scope

_MARKS_LOCK = threading.Lock()
_COPY_LOCK = threading.Lock()
READ_RETRIES = 4
READ_WAIT_S = 0.5


class StateReadError(Exception):
    """Un archivo de estado existe (o no se sabe si existe) y no se pudo leer."""


def open_state(settings, server, backups_folder, dry_run=False, log=print):
    """Abre la carpeta de estado. La primera vez que la usa un servidor, copia
    ahí lo que tenía en la carpeta de respaldos (sin borrar el original)."""
    if not settings.state_folder or settings.state_folder == settings.folder:
        raise StateReadError("LC_STATE_FOLDER debe ser una carpeta distinta de %s" % settings.folder)
    try:
        import dataiku
        folder = dataiku.Folder(settings.state_folder)
        state = State(folder, server["scope"], dry_run=dry_run, servers=settings.servers)
        paths = state.paths()
    except Exception as e:
        raise StateReadError("No se pudo abrir la carpeta de estado %s; verifique que exista en el "
                             "proyecto (%s: %s)" % (settings.state_folder, type(e).__name__, e))
    if state.server_path(server["nickname"]) not in paths:
        # La webapp abre el estado desde varias consultas a la vez: copia solo la
        # primera; las demás esperan y vuelven a revisar.
        with _COPY_LOCK:
            try:
                paths = state.paths()
            except Exception as e:
                raise StateReadError("No se pudo leer la carpeta de estado %s (%s: %s)"
                                     % (settings.state_folder, type(e).__name__, e))
            if state.server_path(server["nickname"]) not in paths:
                _copy_previous(state, server["nickname"], backups_folder, set(paths), log)
    return state


def _copy_previous(state, nick, source, present, log):
    prefix = state.base + "/"
    own = "marks_%s.json" % nick
    copied = 0
    try:
        found = []
        for path in source.list_paths_in_partition() or []:
            name = "/" + path.lstrip("/")
            if not name.startswith(prefix):
                continue
            rel = name[len(prefix):]
            # Las marcas de otro servidor las copia él mismo: hasta que se
            # actualice puede seguir escribiéndolas en la carpeta anterior.
            if rel.startswith(("lock_", "progress")) or (rel.startswith("marks_") and rel != own):
                continue
            if name not in present:
                found.append((rel != own, name, path))
        for _order, name, path in sorted(found):
            with source.get_download_stream(path) as s:
                state.folder.upload_data(name, s.read())
            copied += 1
    except Exception as e:
        raise StateReadError("No se pudo copiar el estado anterior; se reintenta en la siguiente "
                             "apertura (%s: %s)" % (type(e).__name__, e))
    # Al final: si la copia se interrumpe, se retoma.
    state.register_server(nick, copied)
    log("Estado de %s en la carpeta nueva: %d archivos copiados." % (nick, copied))


class State(object):
    def __init__(self, folder, scope, dry_run=False, servers=None):
        self.folder = folder
        self.scope = scope
        self.dry_run = dry_run
        self.base = "/%s/%s" % (STATE_ROOT, scope)
        self.nicks = nicknames_of_scope(scope, servers)

    def paths(self):
        return ["/" + p.lstrip("/") for p in self.folder.list_paths_in_partition() or []]

    def server_path(self, nick):
        return "%s/server_%s.json" % (self.base, nick)

    def register_server(self, nick, copied=0):
        data = {"at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "copiados": copied}
        self.folder.upload_data(self.server_path(nick), json.dumps(data).encode("utf-8"))

    def require_all_servers(self):
        """Se detiene si algún servidor del scope no usa esta misma carpeta: sus
        "Conservar" no se verían aquí y se borrarían."""
        paths = set(self.paths())
        missing = [n for n in self.nicks if self.server_path(n) not in paths]
        if missing:
            raise StateReadError(
                "No se depura: %s aún no usa esta carpeta de estado. Actualice ese servidor, apunte su "
                "carpeta a la misma ruta y abra ahí la webapp una vez." % ", ".join(missing))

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
        return self._read_many_strict([name], shared).get(name, default)

    def _read_many_strict(self, names, shared=False):
        """Lee varios archivos; omite solo los que se confirma que no existen.
        Lista la carpeta una vez como máximo."""
        out, failed = {}, {}
        for name in names:
            path = self._path(name, shared)
            try:
                with self.folder.get_download_stream(path) as s:
                    out[name] = json.loads(s.read().decode("utf-8"))
            except Exception as e:
                failed[path] = "%s: %s" % (type(e).__name__, e)
        if failed:
            try:
                paths = ["/" + p.lstrip("/") for p in self.folder.list_paths_in_partition() or []]
            except Exception as e:
                raise StateReadError("No se pudo leer %s ni confirmar si existe (%s)"
                                     % (", ".join(sorted(failed)), e))
            for name in names:
                path = self._path(name, shared)
                if path in failed and any(p.endswith(path) for p in paths):
                    out[name] = self._reread(path, failed[path])
        return out

    def _reread(self, path, cause):
        """El archivo existe pero falló la lectura: en HDFS pasa si se lee
        mientras se reescribe. Se reintenta antes de darlo por ilegible."""
        for _ in range(READ_RETRIES):
            time.sleep(READ_WAIT_S)
            try:
                with self.folder.get_download_stream(path) as s:
                    return json.loads(s.read().decode("utf-8"))
            except Exception as e:
                cause = "%s: %s" % (type(e).__name__, e)
        raise StateReadError("No se pudo leer %s (%s)" % (path, cause))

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

    # Cada servidor escribe solo su archivo de marcas: así PROD y COB no se pisan
    # aunque guarden a la vez. Dentro del servidor, _MARKS_LOCK ordena a los
    # usuarios simultáneos (la webapp debe correr en un solo proceso).
    def _marks(self):
        names = ["marks_%s" % n for n in self.nicks]
        docs = self._read_many_strict(["conserved"] + names, shared=True)
        merged = {bid: dict(info, ts=0) for bid, info in (docs.get("conserved") or {}).items()}
        for name in names:
            for bid, mark in (docs.get(name) or {}).items():
                if bid not in merged or mark["ts"] > merged[bid]["ts"]:
                    merged[bid] = mark
        return merged

    def conserved(self):
        return {bid: m for bid, m in self._marks().items() if not m.get("liberado")}

    def released_in(self, cycle_id):
        """Bundles de la lista congelada que se liberaron durante ese ciclo: no
        se eliminan en él, sino en el siguiente aviso."""
        return {bid for bid, m in self._marks().items()
                if m.get("liberado") and cycle_id and m.get("ciclo") == cycle_id}

    def _save_marks(self, nick, changes):
        name = "marks_%s" % nick
        if nick not in self.nicks:
            raise ValueError("El servidor %s no pertenece al scope %s" % (nick, self.scope))
        merged = self._marks()
        own = self.read_strict(name, {}, shared=True)
        for bid, mark in changes.items():
            # Siempre posterior a la marca vigente, aunque los relojes difieran.
            ts = max(time.time(), (merged.get(bid) or {}).get("ts", 0) + 0.001)
            own[bid] = dict(mark, ts=ts)
        self.write(name, own, shared=True)

    def conserve(self, nick, items):
        """items: {id: datos del bundle y de quién lo marcó}."""
        with _MARKS_LOCK:
            self._save_marks(nick, items)

    def release(self, nick, ids, por="", cycle=None):
        """Libera los que estén conservados y devuelve sus ids."""
        cycle = cycle or {}
        frozen = {i["id"] for i in cycle.get("items", [])} if cycle.get("status") == "pending" else set()
        with _MARKS_LOCK:
            conserved = self.conserved()
            released = [i for i in dict.fromkeys(ids) if i in conserved]
            if released:
                self._save_marks(nick, {
                    i: {"liberado": True, "por": por, "ciclo": cycle.get("cycle_id") if i in frozen else ""}
                    for i in released})
        return released

    def migrated(self):
        """conserved.json solo lo escribe la migración: si existe, ya se hizo."""
        return self.read_strict("conserved", None, shared=True) is not None

    def save_migrated(self, value):
        self.write("conserved", value, shared=True)

    # Bundles que el usuario confirmó con "Eliminar ahora"; los lee el scenario.
    def purge_request(self):
        return self.read_strict("purge_request", {})

    def save_purge_request(self, value):
        self.write("purge_request", value)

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

    def current_lock(self, owner, ttl_horas):
        """Candado vigente de ese dueño, o None si no hay o ya venció."""
        lock = self.read(self._lock_name(owner), None, shared=True)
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
    @staticmethod
    def _lock_name(owner):
        return "lock_" + owner.replace("@", "_")

    def purge_lock(self, ttl_horas):
        """Candado vigente de una depuración de este scope, o None."""
        for nick in self.nicks:
            lock = self.current_lock("DEPURACION@" + nick, ttl_horas)
            if lock:
                return lock
        return None

    def acquire_lock(self, owner, ttl_horas):
        """Candado de mejor esfuerzo (S3 no tiene escritura atómica condicional).
        RESPALDO y DEPURACION se excluyen entre sí. Dos RESPALDO del mismo scope
        (PROD y COB) sí pueden coincidir: suben los mismos archivos."""
        if self.dry_run:
            return True, None
        # Primero se anuncia y luego se revisa: si dos arrancan a la vez, al
        # menos uno ve al otro.
        self.write(self._lock_name(owner),
                   {"owner": owner, "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}, shared=True)
        kinds = ["DEPURACION"] if owner.startswith("RESPALDO@") else ["DEPURACION", "RESPALDO"]
        for kind in kinds:
            for nick in self.nicks:
                other = "%s@%s" % (kind, nick)
                current = self.current_lock(other, ttl_horas) if other != owner else None
                if current:
                    self.release_lock(owner)
                    return False, current
        return True, None

    def release_lock(self, owner):
        if self.dry_run:
            return
        try:
            self.folder.delete_path(self._path(self._lock_name(owner), shared=True))
        except Exception:
            pass
