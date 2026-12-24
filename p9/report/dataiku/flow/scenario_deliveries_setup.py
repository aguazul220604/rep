# -*- coding: utf-8 -*-
"""Crea o actualiza los scenarios de envio por cadencia en DSS.

Uso desde terminal / receta:

    python scenario_deliveries_setup.py --project PROJECT_KEY

Uso desde un notebook de DSS (recomendado, sin argparse):

    main(["--project", "PROJECT_KEY", "--dry-run"])   # solo muestra
    main(["--project", "PROJECT_KEY"])                # crea/actualiza

Cada scenario es un "Custom Python script" que lee `correos.json` en runtime
y despacha la version autorizada del PPT o el Excel vigente. Los triggers son
temporales y se recrean en cada ejecucion del script de setup.
"""

from __future__ import annotations

import argparse
import os

try:
    from reports_platform.webapp.deliveries import (
        SCENARIOS as DELIVERY_SCENARIOS,
        resolve_project_scenario,
    )
except Exception:  # pragma: no cover - setup puede correr sin la libreria
    DELIVERY_SCENARIOS = []

    def resolve_project_scenario(project, scenario_id):
        for candidate in (scenario_id, str(scenario_id).upper()):
            try:
                return candidate, project.get_scenario(candidate)
            except Exception:
                continue
        return "", None

SCENARIOS = [
    {
        "id": "sc_excel",
        "nombre": "Excel (lun/jue)",
        "hour": 8,
        "minute": 0,
        "days": ["Monday", "Thursday"],
        "repeat_every": 1,
    },
    {
        "id": "sc_ppt_banamex",
        "nombre": "PPT Banamex (3x semana)",
        "hour": 9,
        "minute": 0,
        "days": ["Monday", "Wednesday", "Friday"],
        "repeat_every": 1,
    },
    {
        "id": "sc_ppt_citi_info",
        "nombre": "PPT Citi Info (semanal)",
        "hour": 10,
        "minute": 0,
        "days": ["Wednesday"],
        "repeat_every": 1,
    },
    {
        "id": "sc_ppt_citi_directores",
        "nombre": "PPT Citi Directores (quincenal)",
        "hour": 11,
        "minute": 0,
        "days": ["Monday"],
        "repeat_every": 2,
    },
]

SCENARIO_CODE = '''# -*- coding: utf-8 -*-
"""Envio automatico del panel de reportes."""

from reports_platform.webapp import deliveries

SCENARIO_ID = "{scenario_id}"

result = deliveries.send(
    scenario=SCENARIO_ID,
    user="scenario",
    automatic=True,
)
errors = [
    item
    for item in result.get("results") or []
    if item.get("status") in (
        "error",
        "excede_tamano",
        "sin_adjuntos",
        "sin_destinatarios",
    )
]
if errors:
    raise RuntimeError("Errores de envio: {{}}".format(errors))
if not result.get("results") and result.get("message") == "sin_destinatarios":
    raise RuntimeError("Sin grupos activos con destinatarios para el scenario")
print(result)
'''


def _scenarios_catalog():
    delivered = {
        str(item.get("id")): item
        for item in DELIVERY_SCENARIOS
        if isinstance(item, dict) and item.get("id")
    }
    merged = []
    known = set()
    for spec in SCENARIOS:
        item = dict(spec)
        known.add(item["id"])
        extra = delivered.get(item["id"])
        if extra and extra.get("nombre"):
            item["nombre"] = extra["nombre"]
        merged.append(item)
    for scenario_id, extra in delivered.items():
        if scenario_id in known:
            continue
        merged.append(
            {
                "id": scenario_id,
                "nombre": extra.get("nombre") or scenario_id,
                "hour": 8,
                "minute": 0,
                "days": ["Monday"],
                "repeat_every": 1,
            }
        )
    return merged


def scenario_code(scenario_id: str) -> str:
    return SCENARIO_CODE.format(scenario_id=scenario_id)


def upsert_scenario(project, spec, run_as=None):
    actual_id, scenario = resolve_project_scenario(project, spec["id"])
    if scenario is None:
        scenario = project.create_scenario(spec["id"], "custom_python")
        actual_id = str(getattr(scenario, "id", "") or spec["id"])
    settings = scenario.get_settings()
    settings.code = scenario_code(actual_id or spec["id"])
    settings.active = True
    if run_as:
        settings.run_as = run_as
    settings.raw_triggers[:] = []
    settings.add_daily_trigger(
        hour=spec["hour"],
        minute=spec["minute"],
        days=spec["days"],
        repeat_every=spec.get("repeat_every", 1),
    )
    settings.save()
    return scenario


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Crea/actualiza los scenarios de envio en DSS."
    )
    parser.add_argument(
        "--project",
        default=os.environ.get("PROJECT_KEY", ""),
        help="Project key de DSS (por defecto PROJECT_KEY o el default).",
    )
    parser.add_argument(
        "--run-as",
        default=None,
        help="Login con el que correran los scenarios (opcional).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo muestra los scenarios que se crearian.",
    )
    # parse_known_args ignora argumentos ajenos (p. ej. "-f kernel-xxx.json"
    # que Jupyter inyecta en sys.argv) en lugar de abortar con SystemExit(2).
    args, _ = parser.parse_known_args(argv)

    scenarios = _scenarios_catalog()
    if args.dry_run:
        for spec in scenarios:
            print(
                "{} -> {} cada {} sem. {}:{:02d}".format(
                    spec["id"],
                    spec["days"],
                    spec.get("repeat_every", 1),
                    spec["hour"],
                    spec["minute"],
                )
            )
        return 0

    import dataiku  # type: ignore

    client = dataiku.api_client()
    project = (
        client.get_project(args.project)
        if args.project
        else client.get_default_project()
    )

    for spec in scenarios:
        scenario = upsert_scenario(project, spec, run_as=args.run_as)
        print("OK {} ({})".format(spec["id"], scenario.id))

    return 0


if __name__ == "__main__":
    # Solo sale con error si algo fallo; con codigo 0 no lanza SystemExit,
    # asi el notebook no muestra "An exception has occurred".
    rc = main()
    if rc:
        raise SystemExit(rc)
