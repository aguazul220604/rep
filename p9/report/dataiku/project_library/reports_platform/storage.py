# -*- coding: utf-8 -*-
"""Almacenamiento del panel: folder, JSON atomico, lock y auditoria."""

from __future__ import annotations

import io
import json
import os
import re
import threading
from datetime import datetime
from typing import Any, Dict, Optional

from . import config

LOCK = threading.RLock()


class _LocalFolder:
    def __init__(self, base: str) -> None:
        self.base = base
        os.makedirs(base, exist_ok=True)

    def _path(self, name: str) -> str:
        name = str(name).lstrip("/").replace("\\", "/")
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise ValueError("Ruta no permitida: {}".format(name))
        return os.path.join(self.base, *parts)

    def get_download_stream(self, name: str):
        path = self._path(name)
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        with open(path, "rb") as stream:
            return io.BytesIO(stream.read())

    def upload_stream(self, name: str, stream) -> None:
        path = self._path(name)
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        data = stream.read()
        tmp = path + ".tmp"
        with open(tmp, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)

    def list_paths(self):
        found = []
        for root, _dirs, files in os.walk(self.base):
            for filename in files:
                path = os.path.join(root, filename)
                relative = os.path.relpath(path, self.base).replace("\\", "/")
                found.append("/" + relative)
        return found

    def delete_path(self, name: str) -> None:
        path = self._path(name)
        if os.path.isdir(path):
            for root, dirs, files in os.walk(path, topdown=False):
                for item in files:
                    os.remove(os.path.join(root, item))
                for item in dirs:
                    os.rmdir(os.path.join(root, item))
            os.rmdir(path)
        elif os.path.exists(path):
            os.remove(path)


def get_folder(folder_id: Optional[str] = None, folder=None):
    if folder is not None:
        return folder
    folder_id = folder_id or config.PANEL_FOLDER_ID
    try:
        import dataiku  # type: ignore

        if hasattr(dataiku, "Folder"):
            return dataiku.Folder(folder_id)
    except ImportError:
        pass
    base = os.environ.get("PANEL_LOCAL_DIR")
    if not base:
        raise RuntimeError(
            "Dataiku no esta disponible. Define PANEL_LOCAL_DIR para "
            "trabajar con una carpeta local de pruebas."
        )
    return _LocalFolder(os.path.join(base, folder_id))


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def section_paths(rid: str) -> Dict[str, str]:
    base = "/" + str(rid).strip("/")
    return {
        "latest": "{}/latest.json".format(base),
        "gate_selection": "{}/gate_selection.json".format(base),
        "estado": "{}/estado.json".format(base),
        "audit": "{}/audit.jsonl".format(base),
        "uploads": "{}/uploads".format(base),
        "dashboards": "{}/dashboards".format(base),
        "exports": "{}/exports".format(base),
    }


def read_bytes(folder, path: str) -> bytes:
    with folder.get_download_stream(path) as stream:
        return stream.read()


def write_bytes(folder, path: str, data: bytes) -> None:
    with LOCK:
        folder.upload_stream(path, io.BytesIO(data))


def read_json(folder, path: str) -> Optional[Any]:
    try:
        with folder.get_download_stream(path) as stream:
            return json.loads(stream.read().decode("utf-8"))
    except Exception:
        return None


def write_json(folder, path: str, payload: Any) -> None:
    data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    write_bytes(folder, path, data)


def exists(folder, path: str) -> bool:
    try:
        with folder.get_download_stream(path) as stream:
            stream.read(1)
        return True
    except Exception:
        return False


def delete_path(folder, path: str) -> None:
    try:
        folder.delete_path(path)
    except Exception:
        pass


def append_audit(folder, path: str, event: str, **fields) -> None:
    record = {"ts": now(), "event": event}
    record.update(fields)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with LOCK:
        try:
            with folder.get_download_stream(path) as stream:
                previous = stream.read().decode("utf-8")
        except Exception:
            previous = ""
        write_bytes(folder, path, (previous + line).encode("utf-8"))


def safe_filename(filename: str) -> str:
    name = os.path.basename(str(filename or "reporte.csv"))
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return name[:120] or "reporte.csv"
