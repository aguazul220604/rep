"""Regla de retención.

Un bundle es candidato a borrarse si se cumplen TODAS:
  1. tiene más de RETENCION_DIAS de antigüedad;
  2. no es el bundle más reciente de su proyecto (la última versión se
     conserva siempre, sin importar su antigüedad);
  3. no está marcado como "Conservar";
  4. (flujo NEW) el último respaldo de su proyecto no falló.
"""
from collections import defaultdict
from datetime import timedelta


def last_backup_failed(info):
    """`info`: entrada del proyecto en backups.json. Con "aviso" solo se subió la
    exportación del proyecto, sin los datos ni modelos que sí puede traer un
    bundle: los anteriores se protegen igual."""
    info = info or {}
    return info.get("last_status") == "error" or bool(info.get("aviso"))


def classify(records, now, settings, conserved, backups=None):
    """Devuelve (candidatos, protegidos) con el motivo de cada protección."""
    cutoff = now - timedelta(days=settings.retencion_dias)
    backups = backups or {}
    by_project = defaultdict(list)
    for rec in records:
        by_project[rec["proyecto"]].append(rec)

    candidates, protected = [], []
    for proyecto, items in by_project.items():
        items.sort(key=lambda r: (r["fecha"], r["bundle_name"]), reverse=True)
        failed = last_backup_failed(backups.get(proyecto))
        for idx, rec in enumerate(items):
            if idx == 0:
                protected.append((rec, "ultima_version"))
            elif rec["id"] in conserved:
                protected.append((rec, "conservado"))
            elif rec["fecha"] >= cutoff:
                protected.append((rec, "reciente"))
            elif failed:
                protected.append((rec, "ultimo_respaldo_fallido"))
            else:
                candidates.append(rec)
    candidates.sort(key=lambda r: (r["proyecto"], r["fecha"]))
    return candidates, protected
