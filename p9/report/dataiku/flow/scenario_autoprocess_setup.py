# -*- coding: utf-8 -*-
"""Crea o actualiza el scenario de auto-proceso de reportes en DSS.

El scenario revisa cada minuto los datasets `dg_*` aprobados por Data Gate y
lanza el procesamiento de las secciones con un candidato nuevo. Dentro de su
ventana de ejecucion hace polling cada pocos segundos para lograr latencia
cercana a tiempo real sin modificar Data Gate.

Uso desde terminal / receta:

    python scenario_autoprocess_setup.py --project PROJECT_KEY

Uso desde un notebook de DSS (recomendado, sin argparse):

    main(["--project", "PROJECT_KEY", "--dry-run"])   # solo muestra
    main(["--project", "PROJECT_KEY"])                # crea/actualiza
"""

from __future__ import annotations

import argparse
import os

SCENARIO_ID = "sc_autoprocess"
SCENARIO_NOMBRE = "Auto-proceso de reportes"
POLL_SECONDS = 5
WINDOW_SECONDS = 50
EVERY_MINUTES = 1

SCENARIO_CODE = '''# -*- coding: utf-8 -*-
"""Auto-proceso de reportes aprobados por Data Gate."""

import time

from reports_platform.webapp import panel

POLL_SECONDS = {poll_seconds}
WINDOW_SECONDS = {window_seconds}

deadline = time.monotonic() + WINDOW_SECONDS
while True:
    actions = panel.auto_process_pending(user="scenario_auto")
    if actions:
        print(actions)
    if time.monotonic() >= deadline:
        break
    time.sleep(POLL_SECONDS)
'''


def scenario_code() -> str:
    return SCENARIO_CODE.format(
        poll_seconds=POLL_SECONDS,
        window_seconds=WINDOW_SECONDS,
    )


def upsert_scenario(project, run_as=None):
    try:
        scenario = project.get_scenario(SCENARIO_ID)
    except Exception:
        scenario = project.create_scenario(SCENARIO_ID, "custom_python")
    settings = scenario.get_settings()
    settings.code = scenario_code()
    settings.active = True
    if run_as:
        settings.run_as = run_as
    settings.raw_triggers[:] = []
    if hasattr(settings, "add_periodic_trigger"):
        settings.add_periodic_trigger(every_minutes=EVERY_MINUTES)
    else:
        settings.raw_triggers.append(
            {
                "active": True,
                "type": "temporal",
                "params": {
                    "frequency": "Minutely",
                    "repeatFrequency": EVERY_MINUTES,
                },
            }
        )
    settings.save()
    return scenario


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Crea/actualiza el scenario de auto-proceso de reportes."
    )
    parser.add_argument(
        "--project",
        default=os.environ.get("PROJECT_KEY", ""),
        help="Project key de DSS (por defecto PROJECT_KEY o el default).",
    )
    parser.add_argument(
        "--run-as",
        default=None,
        help="Login con el que correra el scenario (opcional).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo muestra el scenario que se crearia.",
    )
    args, _ = parser.parse_known_args(argv)

    if args.dry_run:
        print(
            "{} ({}) -> cada {} min, polling {} s durante {} s".format(
                SCENARIO_ID,
                SCENARIO_NOMBRE,
                EVERY_MINUTES,
                POLL_SECONDS,
                WINDOW_SECONDS,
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

    scenario = upsert_scenario(project, run_as=args.run_as)
    print("OK {} ({})".format(SCENARIO_ID, scenario.id))
    return 0


if __name__ == "__main__":
    rc = main()
    if rc:
        raise SystemExit(rc)
