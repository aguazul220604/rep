"""Lectura del pool de S3: qué bundles existen, de qué proyecto y de qué fecha.

Formatos soportados (con o sin prefijo "dataiku/", según la ruta de la carpeta):
  LEGACY : {PKEY}/project_bundles/{bundle}/...            (bundle = carpeta)
  NEW    : dataiku/{ENV}/{NICK}/{PKEY}/{YYYY-MM-DD_HHMMSS}.zip
"""
import hashlib
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from .config import NEW_FLOW_EXTENSIONS, PROJECT_BUNDLES_SEGMENT, STATE_ROOT

KNOWN_ENVS = ("UAT", "PROD-1", "PROD", "LAB", "DEV", "QA", "DESIGN")

# 2024-07-30-22-40-55 | 2026-10-21_202617 | 2026-10-21
DATE_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})(?:[-_](\d{2})-?(\d{2})-?(\d{2}))?"
)


def norm(path):
    return "/" + str(path or "").strip().lstrip("/").rstrip("/")


def bundle_id(path):
    return hashlib.md5(norm(path).encode("utf-8")).hexdigest()


def date_from_name(name):
    matches = list(DATE_RE.finditer(str(name or "")))
    if not matches:
        return None
    g = matches[-1].groups()
    try:
        return datetime(int(g[0]), int(g[1]), int(g[2]),
                        int(g[3] or 0), int(g[4] or 0), int(g[5] or 0))
    except ValueError:
        return None


def parse_path(path):
    """Devuelve metadatos del bundle al que pertenece `path`, o None."""
    clean = str(path or "").strip().lstrip("/").rstrip("/")
    if not clean:
        return None
    parts = clean.split("/")
    if parts[0] == STATE_ROOT:
        return None
    offset = 1 if parts[0].lower() == "dataiku" else 0
    rest = parts[offset:]
    if not rest or rest[0] == STATE_ROOT:
        return None

    if len(rest) >= 3 and rest[1] == PROJECT_BUNDLES_SEGMENT:
        name = rest[2]
        is_folder = len(rest) > 3 or not name.lower().endswith(NEW_FLOW_EXTENSIONS)
        return {
            "flow": "LEGACY",
            "scope": "LEGACY",
            "proyecto": rest[0],
            "bundle_name": name,
            "bundle_path": "/" + "/".join(parts[: offset + 3]),
            "is_folder": is_folder,
        }

    if (len(rest) >= 4 and rest[0].upper() in KNOWN_ENVS
            and rest[-1].lower().endswith(NEW_FLOW_EXTENSIONS)):
        return {
            "flow": "NEW",
            "scope": "%s/%s" % (rest[0], rest[1]),
            "proyecto": rest[2],
            "bundle_name": rest[-1],
            "bundle_path": "/" + clean,
            "is_folder": False,
        }
    return None


def _details(folder, path):
    try:
        d = folder.get_path_details(path) or {}
    except Exception:
        return 0, 0
    return (d.get("lastModified") or 0), (d.get("size") or 0)


def scan(folder, scope, with_sizes=False):
    """Bundles del scope indicado, uno por bundle (las carpetas se agrupan)."""
    bundles = {}
    for path in folder.list_paths_in_partition() or []:
        meta = parse_path(path)
        if not meta or meta["scope"] != scope:
            continue
        key = norm(meta["bundle_path"])
        rec = bundles.get(key)
        if rec is None:
            rec = dict(meta)
            rec.update({
                "id": bundle_id(key),
                "s3_path": key,
                "files": [],
                "fecha": date_from_name(meta["bundle_name"]),
                "size_mb": 0.0,
            })
            bundles[key] = rec
        rec["files"].append(path)

    for rec in bundles.values():
        if rec["fecha"] is None or with_sizes:
            sample = rec["files"] if with_sizes else rec["files"][:1]
            total = 0
            last = 0
            for p in sample:
                lm, size = _details(folder, p)
                total += size
                last = max(last, lm)
            if with_sizes:
                rec["size_mb"] = round(total / (1024.0 * 1024.0), 2)
            if rec["fecha"] is None and last:
                rec["fecha"] = datetime.fromtimestamp(last / 1000.0)
    return [r for r in bundles.values() if r["fecha"] is not None]


def apply_sizes(records, cache):
    """Copia a `records` los tamaños ya conocidos. Devuelve los que faltan."""
    missing = []
    for rec in records:
        known = cache.get(rec["id"])
        if known and known[0] == len(rec["files"]):
            rec.update({"size_mb": known[1], "size_approx": known[2], "size_checked": True})
        elif not rec.get("size_checked"):
            missing.append(rec)
    return missing


def fill_sizes(folder, records, cache, budget_s, sample=5, workers=8):
    """Tamaños para la webapp. Exacto hasta `sample` archivos por bundle (NEW es
    un solo .zip); con más, promedio de la muestra por número de archivos.
    Se detiene al agotar `budget_s`. Devuelve True si quedaron pendientes."""
    deadline = time.monotonic() + budget_s

    def measure(rec):
        if time.monotonic() > deadline:
            return
        files = rec["files"]
        n = len(files)
        picked = files if n <= sample else [files[i * (n - 1) // (sample - 1)] for i in range(sample)]
        sizes = []
        for path in picked:
            try:
                sizes.append((folder.get_path_details(path) or {}).get("size") or 0)
            except Exception:
                pass
        if sizes and sum(sizes):
            mb = max(0.01, round(sum(sizes) / float(len(sizes)) * n / (1024.0 * 1024.0), 2))
            cache[rec["id"]] = (n, mb, len(sizes) < n)
        # Si no se pudo leer, no se reintenta hasta el siguiente escaneo.
        rec["size_checked"] = True

    missing = apply_sizes(records, cache)
    if missing:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(measure, missing))
        missing = apply_sizes(records, cache)
    return bool(missing)


def public(rec):
    """Versión serializable (sin la lista de archivos)."""
    return {
        "id": rec["id"],
        "s3_path": rec["s3_path"],
        "scope": rec["scope"],
        "proyecto": rec["proyecto"],
        "bundle_name": rec["bundle_name"],
        "fecha": rec["fecha"].strftime("%Y-%m-%d %H:%M:%S") if rec.get("fecha") else "",
        "size_mb": rec.get("size_mb", 0.0),
        "is_folder": bool(rec.get("is_folder")),
    }
