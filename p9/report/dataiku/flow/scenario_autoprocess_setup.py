# -*- coding: utf-8 -*-
"""Crea o actualiza el scenario de auto-proceso de reportes en DSS.

El scenario detecta datasets `dg_*` aprobados por Data Gate y lanza el
procesamiento de las secciones con un candidato nuevo. Un trigger custom de
Python evalua cada minuto si hay trabajo pendiente (candidato nuevo o una
seccion procesando) y solo entonces dispara el scenario. El scenario corre
one-shot y solo hace polling corto mientras hay jobs en curso.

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
TRIGGER_INTERVAL_SECONDS = 60
TRIGGER_NAME = "Auto-proceso: dg_* nuevo o job en proceso"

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
    if not panel.has_processing():
        break
    if time.monotonic() >= deadline:
        break
    time.sleep(POLL_SECONDS)
'''

TRIGGER_CODE = '''from dataiku.scenario import Trigger
from reports_platform.webapp import panel

if panel.requires_auto_process():
    Trigger().fire()
'''


def scenario_code() -> str:
    return SCENARIO_CODE.format(
        poll_seconds=POLL_SECONDS,
        window_seconds=WINDOW_SECONDS,
    )


def trigger_spec(existing=None) -> dict:
    spec = {
        "active": True,
        "type": "custom_python",
        "name": TRIGGER_NAME,
        "delay": TRIGGER_INTERVAL_SECONDS,
        "graceDelaySettings": {
            "delay": 0,
            "checkAgainAfterGraceDelay": False,
        },
        "params": {
            "code": TRIGGER_CODE,
            "envSelection": {"envMode": "INHERIT"},
        },
    }
    if isinstance(existing, dict) and existing.get("id"):
        spec["id"] = existing["id"]
    return spec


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
    existing = None
    for trigger in settings.raw_triggers:
        if isinstance(trigger, dict) and trigger.get("type") == "custom_python":
            existing = trigger
            break
    settings.raw_triggers[:] = [trigger_spec(existing)]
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
            "{} ({}) -> trigger custom cada {} s, polling {} s durante {} s".format(
                SCENARIO_ID,
                SCENARIO_NOMBRE,
                TRIGGER_INTERVAL_SECONDS,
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
