# -*- coding: utf-8 -*-
"""Crea o actualiza los scenarios de envio por cadencia en DSS.

Uso (dentro de un notebook/receta con acceso al API de DSS):

    python scenario_envios_setup.py --project PROJECT_KEY

Cada scenario es un "Custom Python script" que lee `correos.json` en runtime
y despacha la version autorizada del PPT o el Excel vigente. Los triggers son
temporales y se recrean en cada ejecucion del script de setup.
"""

from __future__ import annotations

import argparse
import os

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

from reportes_lib import deliveries

SCENARIO_ID = "{scenario_id}"

result = deliveries.send(scenario=SCENARIO_ID, user="scenario")
errors = [
    item
    for item in result.get("results") or []
    if item.get("status") == "error"
]
if errors:
    raise RuntimeError("Errores de envio: {{}}".format(errors))
print(result)
'''


def scenario_code(scenario_id: str) -> str:
    return SCENARIO_CODE.format(scenario_id=scenario_id)


def upsert_scenario(project, spec, run_as=None):
    try:
        scenario = project.get_scenario(spec["id"])
    except Exception:
        scenario = project.create_scenario(spec["id"], "custom_python")
    settings = scenario.get_settings()
    settings.code = scenario_code(spec["id"])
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
    args = parser.parse_args(argv)

    for spec in SCENARIOS:
        if args.dry_run:
            print(
                "{} -> {} {}x/semana {}:{:02d}".format(
                    spec["id"],
                    spec["days"],
                    spec.get("repeat_every", 1),
                    spec["hour"],
                    spec["minute"],
                )
            )
            continue

        import dataiku  # type: ignore

        client = dataiku.api_client()
        project = (
            client.get_project(args.project)
            if args.project
            else client.get_default_project()
        )
        scenario = upsert_scenario(project, spec, run_as=args.run_as)
        print("OK {} ({})".format(spec["id"], scenario.id))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
