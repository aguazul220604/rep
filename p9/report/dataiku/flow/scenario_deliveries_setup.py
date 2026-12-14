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

result = deliveries.send(scenario=SCENARIO_ID, user="scenario")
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
    # parse_known_args ignora argumentos ajenos (p. ej. "-f kernel-xxx.json"
    # que Jupyter inyecta en sys.argv) en lugar de abortar con SystemExit(2).
    args, _ = parser.parse_known_args(argv)

    if args.dry_run:
        for spec in SCENARIOS:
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

    for spec in SCENARIOS:
        scenario = upsert_scenario(project, spec, run_as=args.run_as)
        print("OK {} ({})".format(spec["id"], scenario.id))

    return 0


if __name__ == "__main__":
    # Solo sale con error si algo fallo; con codigo 0 no lanza SystemExit,
    # asi el notebook no muestra "An exception has occurred".
    rc = main()
    if rc:
        raise SystemExit(rc)
