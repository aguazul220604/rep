"""Pruebas locales con una carpeta S3 simulada. No requieren DSS.

    python -m unittest discover -s lifecycle/tests
"""
import csv
import io
import os
import runpy
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime
from unittest import mock

import openpyxl

HERE = os.path.dirname(os.path.abspath(__file__))
LIFECYCLE = os.path.dirname(HERE)
ROOT = os.path.dirname(LIFECYCLE)
sys.path.insert(0, os.path.join(LIFECYCLE, "lib"))


class FakeFolder(object):
    def __init__(self):
        self.data = {}
        self.unreadable = set()
        self.abort_after = None
        self.fail_delete = set()
        self.write_delay = 0

    @staticmethod
    def _n(path):
        return "/" + path.lstrip("/")

    def list_paths_in_partition(self):
        return list(self.data)

    def get_download_stream(self, path):
        if self._n(path) in self.unreadable:
            raise IOError("S3 no responde")
        return io.BytesIO(self.data[self._n(path)])

    def upload_data(self, path, data):
        time.sleep(self.write_delay)
        self.data[self._n(path)] = data

    def upload_stream(self, path, stream):
        self.data[self._n(path)] = stream.read()

    def delete_path(self, path):
        if self._n(path) in self.fail_delete:
            raise IOError("sin permiso")
        if self.abort_after is not None and "/_lifecycle/" not in self._n(path):
            if self.abort_after == 0:
                raise KeyboardInterrupt()
            self.abort_after -= 1
        del self.data[self._n(path)]

    def get_path_details(self, path):
        return {"size": 1048576, "lastModified": 0}


class HdfsFolder(FakeFolder):
    """Como HDFS en DSS: no lista las rutas con un tramo que empieza con "_"."""

    def list_paths_in_partition(self):
        return [p for p in self.data if not any(x.startswith("_") for x in p.split("/"))]


class CachedFolder(object):
    """Cada dataiku.Folder recuerda el primer listado que hizo."""

    def __init__(self, real):
        self.real, self.listing = real, None

    def list_paths_in_partition(self):
        if self.listing is None:
            self.listing = self.real.list_paths_in_partition()
        return self.listing

    def __getattr__(self, name):
        return getattr(self.real, name)


class FakeDataiku(types.ModuleType):
    """`historical`: lista de filas, None (no existe) o una excepción al leer."""

    def __init__(self):
        super().__init__("dataiku")
        self.historical = None
        self.folder = None
        self.state_folder = None
        self.variables = {}

    def get_custom_variables(self):
        return self.variables

    def Folder(self, name):
        return CachedFolder(self.state_folder) if name == "Backup_Lifecycle_State" else self.folder

    def Dataset(self, _name):
        rows = self.historical

        def get_dataframe():
            if rows is None or isinstance(rows, Exception):
                raise rows or IOError("no existe")
            return types.SimpleNamespace(to_dict=lambda orient: rows)
        return types.SimpleNamespace(get_dataframe=get_dataframe)

    def api_client(self):
        names = [] if self.historical is None else [{"name": "historical"}]
        project = types.SimpleNamespace(list_datasets=lambda: names)
        return types.SimpleNamespace(
            get_default_project=lambda: project,
            get_auth_info_from_browser_headers=lambda h: {"authIdentifier": "ana", "groups": ["administrators"]})


DATAIKU = FakeDataiku()
SCENARIO_VARS = {}
TRIGGER_PARAMS = {}
TRIGGER_TYPE = {}


class FakeScenario(object):
    def set_scenario_variables(self, **kw):
        SCENARIO_VARS.update(kw)

    def get_all_variables(self):
        return {k: '"%s"' % v for k, v in SCENARIO_VARS.items()}  # DSS puede ponerles comillas

    def get_trigger_params(self):
        return dict(TRIGGER_PARAMS)

    def get_trigger_type(self):
        return TRIGGER_TYPE["type"]  # KeyError: DSS no lo informa


SCENARIO_MODULE = types.ModuleType("dataiku.scenario")
SCENARIO_MODULE.Scenario = FakeScenario
sys.modules["dataiku"] = DATAIKU
sys.modules["dataiku.scenario"] = SCENARIO_MODULE

from bundle_lifecycle import backup, calendar_rules, cycle, inventory, retention  # noqa: E402
from bundle_lifecycle import state as state_module  # noqa: E402
from bundle_lifecycle.config import Settings, detect_server  # noqa: E402
from bundle_lifecycle.state import State, StateReadError, open_state  # noqa: E402

TUE, WED, THU, FRI = (datetime(2027, 1, d, 9) for d in (5, 6, 7, 8))
APR = datetime(2027, 4, 6, 9)
B1, B2, B3 = ("/P/project_bundles/P-2025-0%d-01-01-01-01" % i for i in (1, 2, 3))
ID1, ID2, ID3 = (inventory.bundle_id(b) for b in (B1, B2, B3))


def quiet(*_a):
    pass


state_module.READ_WAIT_S = 0  # sin esperas reales en las pruebas


class Base(unittest.TestCase):
    def setUp(self):
        DATAIKU.historical = None
        DATAIKU.variables = {}
        SCENARIO_VARS.clear()
        TRIGGER_PARAMS.clear()
        TRIGGER_TYPE.clear()
        self.folder = DATAIKU.folder = FakeFolder()
        self.meta = DATAIKU.state_folder = HdfsFolder()
        for b in (B1, B2, B3):
            self.folder.data[b + "/a.json"] = b"x"
        self.settings = Settings()
        self.server = detect_server(self.settings, "sd-90d4-afu8")
        self.state = State(self.meta, "LEGACY")
        for nick in ("PROD", "COB"):
            self.state.register_server(nick)

    def run_cycle(self, now, state=None, settings=None):
        return cycle.run(self.folder, state or self.state, settings or self.settings,
                         self.server, quiet, now)

    def notice(self, now=TUE):
        out = self.run_cycle(now)
        cycle.confirm_notice(self.state, quiet, now)
        return out

    def in_s3(self, bundle):
        return bundle + "/a.json" in self.folder.data


class CalendarTest(Base):
    def test_plazo_de_dos_dias_habiles(self):
        add = lambda d: calendar_rules.add_business_days(d.date(), self.settings.ventana_dias_habiles)
        self.assertEqual(add(TUE), THU.date())
        self.assertEqual(add(FRI), datetime(2027, 1, 12).date())  # viernes -> martes

    def test_dia_del_aviso(self):
        self.assertEqual(calendar_rules.notice_date(2027, 1, self.settings), TUE.date())
        # El 1 de agosto de 2027 es domingo.
        rule = Settings({"LC_AVISO_REGLA": "primer_dia_habil", "LC_FESTIVOS": "2027-08-02"})
        self.assertEqual(calendar_rules.notice_date(2027, 8, rule), datetime(2027, 8, 2).date())


class CycleTest(Base):
    def test_ciclo_completo(self):
        self.assertEqual(self.notice()["lc_total_bundles"], "2")
        self.state.conserve("PROD", {ID1: {}})
        self.assertEqual(self.run_cycle(THU)["lc_eliminados"], "1")
        self.assertEqual([self.in_s3(b) for b in (B1, B2, B3)], [True, False, True])

    # 3 · el borrado exige que el aviso se haya enviado
    def test_sin_confirmacion_reenvia_y_no_borra(self):
        self.run_cycle(TUE)
        out = self.run_cycle(WED)
        self.assertEqual((out["lc_accion"], out["lc_plazo"]), ("aviso", "2027-01-08"))
        self.assertTrue(self.in_s3(B1))
        cycle.confirm_notice(self.state, quiet, WED)
        self.assertEqual(self.run_cycle(THU)["lc_accion"], "ventana_abierta")
        self.assertEqual(self.run_cycle(FRI)["lc_accion"], "depuracion")

    def test_reenvio_conserva_el_ciclo_al_cambiar_de_mes(self):
        self.run_cycle(datetime(2027, 1, 29, 9))
        self.assertEqual(self.run_cycle(datetime(2027, 2, 1, 9))["lc_ciclo"], "2027-01")

    # 4 · liberar dentro de la ventana
    def test_liberado_en_la_ventana_pasa_al_siguiente_aviso(self):
        self.notice()
        self.state.conserve("PROD", {ID1: {}})
        self.state.release("COB", [ID1], cycle=self.state.cycle())
        self.run_cycle(THU)
        self.assertTrue(self.in_s3(B1))
        self.assertEqual(self.state.cycle()["last_result"]["pospuestos"], 1)
        self.notice(APR)
        self.run_cycle(datetime(2027, 4, 8, 9))
        self.assertFalse(self.in_s3(B1))

    # respaldo que falla después del aviso
    def test_respaldo_fallido_en_la_ventana_no_se_borra(self):
        self.notice()
        self.state.save_backups({"P": {"last_status": "error"}})
        self.assertEqual(cycle.deletable_ids(self.state, self.state.cycle()), set())
        self.assertEqual(self.run_cycle(THU)["lc_eliminados"], "0")
        self.assertTrue(self.in_s3(B1) and self.in_s3(B2))
        self.assertEqual(self.state.deleted(), {})
        self.assertEqual(self.state.cycle()["last_result"]["pospuestos"], 2)

    def test_respaldo_corregido_en_la_ventana_se_borra(self):
        self.notice()
        self.state.save_backups({"P": {"last_status": "error"}})
        self.state.save_backups({"P": {"last_status": "ok"}})
        self.assertEqual(self.run_cycle(THU)["lc_eliminados"], "2")

    # casos sin borrado y caídas del servidor
    def test_sin_candidatos_no_hay_correo(self):
        for b in (B1, B2):
            del self.folder.data[b + "/a.json"]
        out = self.run_cycle(TUE)
        self.assertEqual((out["lc_accion"], out["lc_enviar_aviso"]), ("sin_candidatos", "false"))
        self.assertEqual(self.run_cycle(THU)["lc_accion"], "ninguna")

    def test_todo_conservado_cierra_el_ciclo(self):
        self.notice()
        self.state.conserve("PROD", {ID1: {}, ID2: {}})
        out = self.run_cycle(THU)
        self.assertEqual((out["lc_eliminados"], out["lc_conservados"]), ("0", "2"))
        self.assertEqual(self.state.cycle()["status"], "idle")

    def test_caida_el_dia_del_aviso_o_del_borrado(self):
        self.assertEqual(self.notice(WED)["lc_plazo"], "2027-01-08")
        self.assertEqual(self.run_cycle(datetime(2027, 1, 11, 9))["lc_accion"], "depuracion")

    # 7 · depuración interrumpida
    def test_interrumpida_no_se_vuelve_a_subir(self):
        self.notice()
        self.folder.abort_after = 1
        with self.assertRaises(KeyboardInterrupt):
            self.run_cycle(THU)
        self.folder.abort_after = None
        self.assertEqual(self.run_cycle(FRI)["lc_eliminados"], "2")
        self.assertEqual(set(self.state.deleted()), {ID1, ID2})
        with tempfile.TemporaryDirectory() as base:
            for b in (B1, B2):
                os.makedirs(os.path.join(base, "P", b.rsplit("/", 1)[1]))
                open(os.path.join(base, "P", b.rsplit("/", 1)[1], "a.json"), "w").close()
            with mock.patch.object(backup, "LEGACY_BASE_DIR", base):
                stats, _ = backup.run_legacy(self.folder, self.state, self.settings, quiet)
        self.assertEqual((stats["subidos"], stats["omitidos_borrados"]), (0, 2))

    def test_interrumpida_y_luego_conservado(self):
        self.notice()
        self.folder.abort_after = 0
        with self.assertRaises(KeyboardInterrupt):
            self.run_cycle(THU)
        self.folder.abort_after = None
        self.state.conserve("PROD", {ID2: {}})
        self.run_cycle(FRI)
        self.assertTrue(self.in_s3(B2))
        self.assertEqual(set(self.state.deleted()), {ID1})

    def test_error_al_borrar_no_queda_como_borrado(self):
        self.notice()
        self.folder.fail_delete = {B1 + "/a.json"}
        self.assertEqual(self.run_cycle(THU)["lc_errores"], "1")
        self.assertEqual(set(self.state.deleted()), {ID2})


class MigrationTest(Base):
    # 1 · una marca previa no impide migrar
    def test_migra_aunque_ya_haya_marcas(self):
        DATAIKU.historical = [{"s3_path": B1}]
        self.state.conserve("PROD", {ID2: {}})
        self.run_cycle(TUE)
        self.assertEqual(set(self.state.conserved()), {ID1, ID2})

    # 6 · lo liberado no reaparece
    def test_no_vuelve_a_migrar(self):
        DATAIKU.historical = [{"s3_path": B1}]
        self.run_cycle(datetime(2026, 12, 1, 9))
        self.assertEqual(self.state.release("PROD", [ID1]), [ID1])
        self.run_cycle(datetime(2026, 12, 2, 9))
        self.assertEqual(self.state.conserved(), {})

    def test_historical_ilegible_detiene(self):
        DATAIKU.historical = IOError("sin conexión")
        with self.assertRaises(StateReadError):
            self.run_cycle(TUE)
        self.run_cycle(TUE, settings=Settings({"LC_MIGRAR_HISTORICAL": "false"}))

    def test_sin_historical_continua(self):
        self.assertEqual(self.run_cycle(TUE)["lc_accion"], "aviso")


class StateFolderTest(Base):
    OLD = "/_lifecycle/LEGACY/"

    def setUp(self):
        super().setUp()
        self.meta.data.clear()
        self.cob = detect_server(self.settings, "sd-xt24-jvpi")
        old = State(self.folder, "LEGACY", root="_lifecycle")  # como lo dejó la versión anterior
        old.conserve("PROD", {ID1: {}})
        old.conserve("COB", {ID2: {}})
        old.save_deleted({"x": {}})
        old.save_run({"id": "r1"})
        old.acquire_lock("RESPALDO@COB", 6)

    def open(self, server=None):
        return open_state(self.settings, server or self.server, self.folder, log=quiet)

    def test_lectura_a_media_escritura_se_reintenta(self):
        state = self.open()
        read = self.meta.get_download_stream
        calls = []

        def flaky(path):
            if path.endswith("marks_PROD.json"):
                calls.append(path)
                if len(calls) < 3:
                    return io.BytesIO(b"")  # HDFS: archivo aún vacío
            return read(path)

        with mock.patch.object(self.meta, "get_download_stream", flaky):
            self.assertIn(ID1, state.conserved())
        self.assertEqual(len(calls), 3)

    def test_aperturas_simultaneas_copian_una_sola_vez(self):
        # La webapp pide /status y /bundles a la vez; en HDFS, dos escrituras
        # simultáneas del mismo archivo fallan.
        self.meta.write_delay = 0.01
        writes, errors = [], []
        upload = self.meta.upload_data

        def spy(path, data):
            writes.append(path)
            upload(path, data)

        def run():
            try:
                self.open()
            except Exception as e:
                errors.append(e)

        with mock.patch.object(self.meta, "upload_data", spy):
            threads = [threading.Thread(target=run) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(errors, [])
        self.assertTrue(writes)
        self.assertEqual(len(writes), len(set(writes)))

    def test_copia_una_vez_y_no_borra_el_original(self):
        before = dict(self.folder.data)
        state = self.open()
        self.assertEqual(set(state.conserved()), {ID1})
        self.assertEqual((state.deleted(), state.runs()), ({"x": {}}, [{"id": "r1"}]))
        self.assertFalse([p for p in self.meta.data if "lock_" in p])
        self.assertEqual(self.folder.data, before)
        state.release("PROD", [ID1])
        self.assertEqual(self.open().conserved(), {})  # no se vuelve a copiar
        self.assertFalse([p for p in self.meta.data if "/_" in p])

    def test_no_depura_hasta_que_cob_use_la_misma_carpeta(self):
        state = self.open()
        with self.assertRaises(StateReadError):
            state.require_all_servers()
        # COB marcó algo en la carpeta anterior después de que PROD se actualizó.
        State(self.folder, "LEGACY", root="_lifecycle").conserve("COB", {ID3: {}})
        self.open(self.cob)
        state.require_all_servers()
        self.assertEqual(set(state.conserved()), {ID1, ID2, ID3})

    def test_se_detiene_si_la_carpeta_no_lista_el_estado(self):
        # Sin listado no se distingue "no existe" de "no se pudo leer".
        with mock.patch.object(self.meta, "list_paths_in_partition", lambda: []):
            for _ in range(2):
                with self.assertRaises(StateReadError):
                    self.open()

    def test_copia_fallida_se_retoma(self):
        self.folder.unreadable.add(self.OLD + "deleted.json")
        with self.assertRaises(StateReadError):
            self.open()
        self.assertNotIn("/lifecycle/LEGACY/server_PROD.json", self.meta.data)
        self.folder.unreadable.clear()
        self.assertEqual(self.open().deleted(), {"x": {}})

    def test_carpeta_inexistente_o_repetida(self):
        with mock.patch.object(DATAIKU, "Folder", side_effect=Exception("no existe")):
            with self.assertRaises(StateReadError):
                self.open()
        self.settings.state_folder = self.settings.folder
        with self.assertRaises(StateReadError):
            self.open()


class MarksTest(Base):
    # 2 · marcas simultáneas
    def test_usuarios_simultaneos(self):
        self.meta.write_delay = 0.005
        threads = [threading.Thread(target=State(self.meta, "LEGACY").conserve,
                                    args=(("PROD", "COB")[i % 2], {"u%d" % i: {}})) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(self.state.conserved()), 12)

    def test_prod_y_cob_escriben_archivos_distintos(self):
        self.state.conserve("PROD", {"a": {}})
        self.state.conserve("COB", {"b": {}})
        self.assertIn("/lifecycle/LEGACY/marks_PROD.json", self.meta.data)
        self.assertIn("/lifecycle/LEGACY/marks_COB.json", self.meta.data)

    def test_gana_la_marca_mas_reciente_aunque_el_reloj_atrase(self):
        self.state.conserve("PROD", {"a": {}})
        with mock.patch("bundle_lifecycle.state.time.time", return_value=1.0):
            self.state.release("COB", ["a"])
        self.assertEqual(self.state.conserved(), {})

    def test_marcas_ilegibles_detienen(self):
        self.notice()
        self.state.conserve("COB", {ID1: {}})
        self.meta.unreadable.add("/lifecycle/LEGACY/marks_COB.json")
        with self.assertRaises(StateReadError):
            self.run_cycle(THU)
        self.assertTrue(self.in_s3(B1) and self.in_s3(B2))

    def test_lc_servers_sin_cob_respeta_sus_marcas(self):
        self.state.conserve("COB", {"a": {}})
        servers = {"sd-90d4-afu8": self.settings.servers["sd-90d4-afu8"]}
        self.assertIn("a", State(self.meta, "LEGACY", servers=servers).conserved())


class LockTest(Base):
    # 5 · PROD y COB respaldan a la vez; depurar y respaldar se excluyen
    def test_respaldos_simultaneos(self):
        self.assertTrue(self.state.acquire_lock("RESPALDO@PROD", 6)[0])
        self.assertTrue(self.state.acquire_lock("RESPALDO@COB", 6)[0])
        self.state.release_lock("RESPALDO@PROD")
        self.assertFalse(self.state.acquire_lock("DEPURACION@PROD", 6)[0])
        self.assertIsNone(self.state.purge_lock(6))
        self.state.release_lock("RESPALDO@COB")
        self.assertTrue(self.state.acquire_lock("DEPURACION@PROD", 6)[0])
        self.assertFalse(self.state.acquire_lock("RESPALDO@COB", 6)[0])
        self.assertIsNotNone(self.state.purge_lock(6))


class ScenarioTest(Base):
    def run_script(self, name, host="sd-90d4-afu8"):
        with mock.patch("bundle_lifecycle.config.current_hostname", return_value=host), \
                mock.patch("builtins.print"):
            runpy.run_path(os.path.join(LIFECYCLE, "scenarios", name))

    def test_aviso_y_confirmacion(self):
        with mock.patch("bundle_lifecycle.calendar_rules.now_local", return_value=TUE):
            self.run_script("aviso_depuracion.py")
            self.assertEqual(SCENARIO_VARS["lc_enviar_aviso"], "true")
            SCENARIO_VARS["stepOutcome_ENVIAR_AVISO"] = "SUCCESS"  # el correo salió
            self.run_script("confirmar_aviso.py")
        self.assertTrue(self.state.cycle()["notice_sent_at"])
        self.assertFalse([p for p in self.meta.data if "/lock_" in p])

    def test_respaldo_en_cob(self):
        with tempfile.TemporaryDirectory() as base:
            os.makedirs(os.path.join(base, "Q", "Q-2026-01-01"))
            open(os.path.join(base, "Q", "Q-2026-01-01", "a.json"), "w").close()
            with mock.patch.object(backup, "LEGACY_BASE_DIR", base):
                self.run_script("respaldo.py", "sd-xt24-jvpi")
        self.assertIn("/Q/project_bundles/Q-2026-01-01/a.json", self.folder.data)
        self.assertFalse([p for p in self.meta.data if "/lock_" in p])


    def test_eliminar_ahora(self):
        self.state.save_purge_request({"id": "r1", "ids": [ID1, ID2, ID3], "usuario": "ana"})
        self.state.conserve("PROD", {ID2: {"s3_path": B2}})  # la conservan después de confirmar
        TRIGGER_PARAMS.update({"accion": "depurar_ahora", "solicitud": "r1"})
        self.run_script("aviso_depuracion.py")
        self.assertEqual([self.in_s3(b) for b in (B1, B2, B3)], [False, True, True])
        result = self.state.cycle()["last_result"]
        self.assertEqual((result["eliminados"], result["omitidos"], result["solicitud"]), (1, 2, "r1"))
        self.assertIsNone(self.state.cycle()["last_cycle_id"])  # el aviso trimestral sigue igual
        self.assertIn(ID1, self.state.deleted())  # RESPALDO no lo vuelve a subir
        self.assertEqual(SCENARIO_VARS["lc_enviar_aviso"], "false")
        self.assertFalse([p for p in self.meta.data if "/lock_" in p])

    def test_eliminar_ahora_incluye_la_ultima_si_se_elige(self):
        self.state.save_purge_request({"id": "r1", "ids": [ID1, ID2], "ultimas": [ID3], "usuario": "ana"})
        TRIGGER_PARAMS.update({"accion": "depurar_ahora", "solicitud": "r1"})
        self.run_script("aviso_depuracion.py")
        self.assertFalse(any(self.in_s3(b) for b in (B1, B2, B3)))
        self.assertEqual((SCENARIO_VARS["lc_enviar_resultado"], SCENARIO_VARS["lc_usuario"]), ("true", "ana"))

    def purge_inactive(self, existing=("R",), variables=None, prepare=None):
        """Q tiene dos versiones recientes y ya no existe en DSS. Pide eliminar la última."""
        paths = ["/dataiku/UAT/SEGU/Q/2026-12-%d_010101.zip" % d for d in (27, 28)]
        for p in paths + ["/dataiku/UAT/SEGU/R/2026-12-28_010101.zip"]:
            self.folder.data[p] = b"x"
        DATAIKU.variables = {"LC_API_KEY_SECRET": "respaldo"} if variables is None else variables
        state = State(self.meta, "UAT/SEGU")
        state.register_server("SEGU")
        target = next(r for r in inventory.scan(self.folder, "UAT/SEGU") if "12-28" in r["bundle_name"]
                      and r["proyecto"] == "Q")
        state.save_purge_request({"id": "r1", "ids": [], "no_vigente": target["id"], "usuario": "ana"})
        if prepare:
            prepare(state, target["id"])
        TRIGGER_PARAMS.update({"accion": "depurar_ahora", "solicitud": "r1"})
        client = types.SimpleNamespace(list_project_keys=lambda: list(existing))
        env = {k: v for k, v in os.environ.items() if k != "DSS_API_KEY"}
        error = ""
        with mock.patch.object(backup, "_client", return_value=client), mock.patch.dict(os.environ, env, clear=True):
            try:
                self.run_script("aviso_depuracion.py", "sd-4c64-tuzr")
            except RuntimeError as e:
                error = str(e)
        self.assertFalse([p for p in self.meta.data if "/lock_" in p])
        return state, [p in self.folder.data for p in paths], error

    def test_eliminar_no_vigente_borra_solo_ese_y_sin_correo(self):
        state, left, error = self.purge_inactive()
        self.assertEqual((left, error), ([True, False], ""))
        self.assertIn("/dataiku/UAT/SEGU/R/2026-12-28_010101.zip", self.folder.data)
        result = state.cycle()["last_result"]
        self.assertEqual((result["eliminados"], result["solicitud"], result["usuario"]), (1, "r1", "ana"))
        self.assertEqual(len(state.deleted()), 1)
        self.assertEqual((SCENARIO_VARS["lc_enviar_aviso"], SCENARIO_VARS["lc_enviar_resultado"]), ("false", "false"))
        self.assertTrue([p for p in self.meta.data if "Reporte_Limpieza_r1_manual.csv" in p])

    def test_eliminar_no_vigente_se_detiene(self):
        pending = lambda s, _id: s.save_cycle({"status": "pending", "notice_sent_at": "x", "items": []})
        cases = [({"existing": ("Q", "R")}, "existe en Dataiku"), ({"existing": ()}, "ningún proyecto"),
                 ({"variables": {}}, "API key"), ({"prepare": pending}, "ciclo en curso"),
                 ({"prepare": lambda s, i: s.conserve("SEGU", {i: {}})}, "conservado")]
        for kwargs, reason in cases:
            with self.subTest(reason):
                self.setUp()
                state, left, error = self.purge_inactive(**kwargs)
                self.assertEqual(left, [True, True])
                self.assertIn(reason, error)
                self.assertEqual((state.purge_request()["fallo"], state.deleted()), (error, {}))

    def test_lista_de_proyectos_solo_con_api_key(self):
        secrets = [{"key": "respaldo", "value": "k"}]
        _, _, state = self.backup_with_secret({}, [])  # sin key solo ve A
        self.assertIsNone(state.projects())
        _, _, state = self.backup_with_secret({"LC_API_KEY_SECRET": "respaldo"}, secrets)
        self.assertEqual(state.projects(), {"A", "B", "C"})
        _, _, state = self.backup_with_secret({}, [])  # una corrida parcial no la reduce
        self.assertEqual(state.projects(), {"A", "B", "C"})
        state.save_projects(["B"])
        _, _, state = self.backup_with_secret({}, [])  # pero sí agrega los nuevos
        self.assertEqual(state.projects(), {"A", "B"})

    def last_excel(self, meta=None):
        data = (meta or self.meta).data["/lifecycle/LEGACY/reports/" + state_module.LAST_REPORT_XLSX]
        return list(openpyxl.load_workbook(io.BytesIO(data)).active.values)

    def test_excel_para_el_correo_de_resultado(self):
        before = inventory.scan(self.folder, "LEGACY")
        self.notice()
        self.run_cycle(THU)
        auto = self.last_excel()
        self.assertEqual(list(auto[0]), cycle.REPORT_COLUMNS)
        self.assertEqual({r[0] for r in auto[1:]}, {ID1, ID2})
        self.assertEqual({r[-1] for r in auto[1:]}, {"Eliminado"})
        by = auto[0].index("ejecutado_por")
        self.assertEqual({r[by] for r in auto[1:]}, {"Automática"})
        created, purged = auto[0].index("fecha_creacion"), auto[0].index("fecha_depuracion")
        records = {r["id"]: inventory.public(r)["fecha"] for r in before}
        self.assertEqual({r[0]: r[created] for r in auto[1:]}, {i: records[i] for i in (ID1, ID2)})
        self.assertEqual({r[purged] for r in auto[1:]}, {THU.strftime("%Y-%m-%d %H:%M:%S")})
        self.state.save_purge_request({"id": "r1", "ids": [], "ultimas": [ID3], "usuario": "ana"})
        TRIGGER_PARAMS.update({"accion": "depurar_ahora", "solicitud": "r1"})
        self.run_script("aviso_depuracion.py")
        self.assertEqual([r[by] for r in self.last_excel()[1:]], ["ana"])
        self.assertEqual([r[0] for r in self.last_excel()[1:]], [ID3])  # reemplaza al anterior

    def test_si_falla_el_excel_la_depuracion_queda_guardada(self):
        old = "/lifecycle/LEGACY/reports/" + state_module.LAST_REPORT_XLSX
        self.meta.data[old] = b"de otra depuracion"
        self.notice()
        with mock.patch.object(state_module.report, "excel_bytes", side_effect=ImportError("openpyxl")):
            out = self.run_cycle(THU)
        self.assertEqual((out["lc_enviar_resultado"], out["lc_eliminados"]), ("true", "2"))
        self.assertEqual(self.state.cycle()["status"], "idle")
        self.assertIn(self.state.cycle()["last_result"]["reporte"], self.meta.data)
        self.assertNotIn(old, self.meta.data)

    def test_excel_admite_errores_con_caracteres_de_control(self):
        data = state_module.report.excel_bytes([{"id": "a\x00b"}], ["id"])
        self.assertEqual(openpyxl.load_workbook(io.BytesIO(data)).active["A2"].value, "ab")

    def test_correo_de_resultado_sin_liga(self):
        with open(os.path.join(LIFECYCLE, "emails", "resultado.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertNotIn("webapp_url", html)
        self.assertNotIn("webappUrl", html)
        self.assertIn("Se adjunta el reporte en formato Excel.", html)

    def test_correos_usan_el_nombre_del_servidor(self):
        server = detect_server(self.settings, "sd-4c64-tuzr.lac.nsroot.net")
        state = State(self.meta, server["scope"])
        with mock.patch.object(cycle, "webapp_url", return_value=""), \
                mock.patch.object(cycle, "seed_conserved_from_historical"):
            auto = cycle.run(self.folder, state, self.settings, server, quiet, now=TUE)
            manual = cycle.run_now(self.folder, state, self.settings, server,
                                   {"id": "x", "ids": ["no-existe"]}, quiet, now=TUE)
        self.assertEqual(auto["lc_servidor"], "sd-4c64-tuzr")
        self.assertEqual(manual["lc_servidor"], "sd-4c64-tuzr")

    def test_respaldo_repone_la_ultima_eliminada(self):
        project = types.SimpleNamespace(
            export_bundle=lambda b: None, delete_exported_bundle=lambda b: None,
            get_exported_bundle_archive_stream=lambda b: io.BytesIO(b"zip"))
        client = types.SimpleNamespace(
            list_projects=lambda: [{"projectKey": "Q", "versionTag": {"lastModifiedOn": 5}}],
            get_project=lambda k: project)
        server = detect_server(self.settings, "sd-4c64-tuzr")
        state = State(self.meta, server["scope"])
        with mock.patch.object(backup, "_client", return_value=client):
            run = lambda: backup.run_new(self.folder, state, self.settings, server, quiet)[0]
            self.assertEqual(run()["subidos"], 1)
            self.assertEqual(run()["sin_cambios"], 1)
            self.folder.delete_path(state.backups()["Q"]["last_s3_path"])
            self.assertEqual(run()["subidos"], 1)

    def backup_with_secret(self, variables, secrets, environ=None):
        """Corre run_new con un DSS simulado: (log, llamadas a DSSClient, estado)."""
        project = types.SimpleNamespace(
            export_bundle=lambda b: None, delete_exported_bundle=lambda b: None,
            get_exported_bundle_archive_stream=lambda b: io.BytesIO(b"zip"))

        def client(*keys):
            return types.SimpleNamespace(
                list_projects=lambda: [{"projectKey": k} for k in keys], get_project=lambda k: project,
                get_auth_info=lambda with_secrets=False: {"secrets": secrets if with_secrets else []},
                _session=types.SimpleNamespace(verify=True))
        api = types.ModuleType("dataikuapi")
        api.DSSClient = mock.Mock(return_value=client("A", "B", "C"))  # la key ve todos
        settings = Settings(variables)
        server = detect_server(settings, "sd-4c64-tuzr.lac.nsroot.net")
        state, log = State(self.meta, server["scope"]), []
        env = {k: v for k, v in os.environ.items() if k not in ("DSS_HOST", "DSS_API_KEY")}
        env.update(environ or {})
        with mock.patch.dict(sys.modules, {"dataikuapi": api}), mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(DATAIKU, "api_client", return_value=client("A")):
            try:
                backup.run_new(self.folder, state, settings, server, log.append, force=True)
            except RuntimeError as e:
                log.append("FALLO %s" % e)
        return "\n".join(log), api.DSSClient.call_args_list, state

    def test_respaldo_con_api_key_en_secreto(self):
        secrets = [{"key": "otro", "value": "x"}, {"key": "respaldo", "value": " k3y-privada\n"}]
        log, calls, state = self.backup_with_secret({"LC_API_KEY_SECRET": "respaldo"}, secrets)
        self.assertEqual(calls, [mock.call("http://sd-4c64-tuzr.lac.nsroot.net:11000", "k3y-privada")])
        self.assertEqual(set(state.backups()), {"A", "B", "C"})
        self.assertIn("Proyectos visibles: 3 (API key)", log)
        self.assertNotIn("k3y-privada", log)
        _, calls, _ = self.backup_with_secret(
            {"LC_API_KEY_SECRET": "respaldo", "LC_DSS_URL": "https://dss"}, secrets)
        self.assertEqual(calls[0][0][0], "https://dss")

    def test_respaldo_sin_el_secreto_falla_y_no_respalda(self):
        before = dict(self.folder.data)
        for secrets in ([], [{"key": "otro", "value": "k3y-privada"}], [{"key": "respaldo", "value": ""}]):
            log, calls, state = self.backup_with_secret({"LC_API_KEY_SECRET": "respaldo"}, secrets)
            self.assertIn("FALLO El usuario de Run as no tiene el secreto 'respaldo'", log)
            self.assertNotIn("k3y-privada", log)
            self.assertEqual((calls, state.backups(), self.folder.data), ([], {}, before))

    def test_respaldo_sin_variable_usa_los_permisos_del_usuario(self):
        log, calls, state = self.backup_with_secret({}, [])
        self.assertEqual((calls, set(state.backups())), ([], {"A"}))
        self.assertIn("Proyectos visibles: 1 (permisos", log)

    def test_respaldo_con_dss_api_key_del_entorno(self):
        env = {"DSS_API_KEY": "k3y-entorno\n"}
        log, calls, state = self.backup_with_secret({}, [], env)  # sin DSS_HOST
        self.assertEqual(calls, [mock.call("http://sd-4c64-tuzr.lac.nsroot.net:11000", "k3y-entorno")])
        self.assertEqual(set(state.backups()), {"A", "B", "C"})
        self.assertIn("Proyectos visibles: 3 (API key de DSS_API_KEY)", log)
        self.assertNotIn("k3y-entorno", log)
        _, calls, _ = self.backup_with_secret({}, [], dict(env, DSS_HOST="https://otro"))
        self.assertEqual(calls, [mock.call("https://otro", "k3y-entorno")])

    def test_respaldo_el_secreto_tiene_prioridad_sobre_el_entorno(self):
        env = {"DSS_API_KEY": "k3y-entorno"}
        variables = {"LC_API_KEY_SECRET": "respaldo"}
        _, calls, _ = self.backup_with_secret(variables, [{"key": "respaldo", "value": "k3y-secreto"}], env)
        self.assertEqual(calls[0][0][1], "k3y-secreto")
        log, calls, _ = self.backup_with_secret(variables, [], env)
        self.assertIn("FALLO", log)
        self.assertEqual(calls, [])

    def test_respaldo_sin_bundle_exporta_el_proyecto(self):
        def broken(_bundle):
            raise Exception("Cannot export saved model, it has been deleted from the project.")

        def no_export():
            raise Exception("sin permiso")
        stream = io.BytesIO(b"proyecto")
        projects = {
            "A": types.SimpleNamespace(export_bundle=broken, get_export_stream=lambda: stream),
            "B": types.SimpleNamespace(export_bundle=broken, get_export_stream=no_export),
            "C": types.SimpleNamespace(
                export_bundle=lambda b: None, delete_exported_bundle=lambda b: None,
                get_exported_bundle_archive_stream=lambda b: io.BytesIO(b"bundle"))}
        client = types.SimpleNamespace(
            list_projects=lambda: [{"projectKey": k, "versionTag": {"lastModifiedOn": 5}} for k in projects],
            get_project=projects.get)
        server = detect_server(self.settings, "sd-4c64-tuzr")
        state = State(self.meta, server["scope"])
        with mock.patch.object(backup, "_client", return_value=client):
            stats, errors = backup.run_new(self.folder, state, self.settings, server, quiet)
        self.assertEqual(stats, {"subidos": 2, "sin_cambios": 0, "alternos": 1, "errores": 1})
        saved = state.backups()
        path = saved["A"]["last_s3_path"]
        self.assertRegex(path, r"/A/\d{4}-\d{2}-\d{2}_\d{6}\.zip$")  # mismo nombre que un bundle
        self.assertEqual(self.folder.data["/" + path], b"proyecto")
        self.assertTrue(stream.closed)
        self.assertIn("saved model", saved["A"]["aviso"])
        self.assertNotIn("aviso", saved["C"])
        # Los bundles anteriores de A no se depuran; los de C sí.
        old = [dict(id=p + str(i), proyecto=p, bundle_name=str(i), fecha=datetime(2020, 1, i))
               for p in "AC" for i in (1, 2)]
        candidates, _ = retention.classify(old, TUE, self.settings, {}, saved)
        self.assertEqual([r["id"] for r in candidates], ["C1"])
        # Si fallan ambas vías, el error dice las dos causas.
        self.assertEqual([e["proyecto"] for e in errors], ["B"])
        self.assertIn("saved model", errors[0]["error"])
        self.assertIn("sin permiso", errors[0]["error"])
        found = {r["proyecto"]: r for r in inventory.scan(self.folder, server["scope"])}
        self.assertEqual(set(found), {"A", "C"})
        self.assertIsNotNone(found["A"]["fecha"])

    def test_confirmar_sin_aviso_en_la_ejecucion_no_hace_nada(self):
        SCENARIO_VARS.update(lc_enviar_aviso="true")
        self.run_cycle(TUE)
        for outcome in (None, "WARNING", "FAILED"):  # omitido, o el correo falló
            SCENARIO_VARS["stepOutcome_ENVIAR_AVISO"] = outcome or ""
            with self.assertRaises(Exception):
                self.run_script("confirmar_aviso.py")
            self.assertFalse(self.state.cycle()["notice_sent_at"])
        SCENARIO_VARS["stepOutcome_ENVIAR_AVISO"] = "SUCCESS"
        self.run_script("confirmar_aviso.py")
        sent = self.state.cycle()["notice_sent_at"]
        self.assertTrue(sent)
        self.run_cycle(FRI)  # depura; en esa ejecución no se envía aviso
        SCENARIO_VARS.update(lc_enviar_aviso="false")
        self.run_script("confirmar_aviso.py")
        self.assertEqual(self.state.cycle()["status"], "idle")

    def test_plantillas_sin_directivas_en_comentarios_html(self):
        # FreeMarker también procesa lo que está dentro de <!-- -->.
        import re
        for name in ("aviso.html", "resultado.html"):
            with open(os.path.join(LIFECYCLE, "emails", name), encoding="utf-8") as f:
                self.assertFalse(re.findall(r"<#(?:assign|global|local)\s+\w+\s*>", f.read()), name)

    def test_liga_de_la_webapp(self):
        server = {"hostname": "sd-4c64-tuzr.lac.nsroot.net"}
        item = lambda n, i: types.SimpleNamespace(name=n, id=i)  # noqa: E731

        def url(apps, **conf):
            project = types.SimpleNamespace(project_key="PROY", list_webapps=lambda: apps)
            client = types.SimpleNamespace(get_default_project=lambda: project)
            with mock.patch.object(DATAIKU, "api_client", lambda: client):
                return cycle.webapp_url(Settings(conf), server, quiet)
        ok = "https://sd-4c64-tuzr.lac.nsroot.net/webapps/PROY/a1"
        self.assertEqual(url([item("Otra", "b"), item("Backup S3 Management", "a1")]), ok)
        self.assertEqual(url([item("Renombrada", "a1")]), ok)
        self.assertEqual(url([item("x", "1"), item("y", "2")]), "")  # ambiguo: sin liga
        self.assertEqual(url([], LC_WEBAPP_URL="https://otra"), "https://otra")

    def test_eliminar_ahora_se_detiene(self):
        self.state.save_purge_request({"id": "r1", "ids": [ID1], "usuario": "ana"})
        TRIGGER_PARAMS.update({"accion": "depurar_ahora", "solicitud": "otra"})
        with self.assertRaises(Exception):
            self.run_script("aviso_depuracion.py")
        TRIGGER_PARAMS["solicitud"] = "r1"
        self.notice()
        with self.assertRaises(RuntimeError):  # la lista avisada también trae ID2
            self.run_script("aviso_depuracion.py")
        self.state.save_purge_request({"id": "r1", "ids": [ID1, ID2], "ultimas": [ID3], "usuario": "ana"})
        with self.assertRaises(RuntimeError):  # la última versión no venía en el aviso
            self.run_script("aviso_depuracion.py")
        self.assertTrue(all(self.in_s3(b) for b in (B1, B2, B3)))

    def test_eliminar_ahora_sin_aviso_confirmado(self):
        self.run_cycle(TUE)
        self.state.save_purge_request({"id": "r1", "ids": [ID1, ID2], "usuario": "ana"})
        TRIGGER_PARAMS.update({"accion": "depurar_ahora", "solicitud": "r1"})
        with self.assertRaises(RuntimeError):
            self.run_script("aviso_depuracion.py")
        self.assertTrue(self.in_s3(B1) and self.in_s3(B2))

    def test_eliminar_ahora_cierra_el_ciclo(self):
        self.folder.data["/P/project_bundles/P-2025-01-15-01-01-01/a.json"] = b"x"
        extra = inventory.bundle_id("/P/project_bundles/P-2025-01-15-01-01-01")
        self.notice()
        self.state.conserve("PROD", {ID1: {}, extra: {}})
        self.state.release("PROD", [extra], cycle=self.state.cycle())
        self.state.save_purge_request({"id": "r1", "ids": [ID2], "usuario": "ana"})
        TRIGGER_PARAMS.update({"accion": "depurar_ahora", "solicitud": "r1"})
        self.run_script("aviso_depuracion.py")
        self.assertEqual([self.in_s3(b) for b in (B1, B2, B3)], [True, False, True])
        self.assertIn("/P/project_bundles/P-2025-01-15-01-01-01/a.json", self.folder.data)
        saved = self.state.cycle()
        self.assertEqual((saved["status"], saved["last_cycle_id"]), ("idle", "2027-01"))
        result = saved["last_result"]
        self.assertEqual((result["solicitud"], result["usuario"], result["eliminados"], result["conservados"],
                          result["pospuestos"]), ("r1", "ana", 1, 1, 1))
        rows = list(csv.DictReader(io.StringIO(self.meta.data[result["reporte"]].decode("utf-8-sig"))))
        self.assertEqual({r["ejecutado_por"] for r in rows}, {"ana"})
        self.assertEqual((SCENARIO_VARS["lc_enviar_aviso"], SCENARIO_VARS["lc_enviar_resultado"],
                          SCENARIO_VARS["lc_usuario"]), ("false", "true", "ana"))
        self.assertEqual(calendar_rules.next_notice(TUE.date(), self.settings, "2027-01"), APR.date())
        # El jueves la corrida automática ya no tiene nada que hacer.
        before = dict(self.folder.data)
        self.assertEqual(self.run_cycle(THU)["lc_accion"], "ninguna")
        self.assertEqual(self.folder.data, before)


try:
    import flask
except ImportError:
    flask = None


@unittest.skipIf(flask is None, "requiere flask y pandas")
class WebappTest(Base):
    def setUp(self):
        super().setUp()
        app = flask.Flask("webapp")
        with open(os.path.join(ROOT, "backend.py"), encoding="utf-8") as fh:
            exec(compile(fh.read(), "backend.py", "exec"), {"app": app, "__name__": "backend"})
        self.http = app.test_client()
        patcher = mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-90d4-afu8")
        patcher.start()
        self.addCleanup(patcher.stop)

    def row(self, bid):
        data = self.http.get("/bundles").get_json()
        return next(b for b in data["bundles"] if b["id"] == bid)

    def test_conservar_y_liberar_en_la_ventana(self):
        self.notice()
        self.assertTrue(self.http.get("/status").get_json()["cycle"]["notice_sent_at"])
        self.assertEqual(self.http.post("/conserve", json={"ids": [ID1]}).status_code, 200)
        self.assertTrue(self.row(ID1)["conservado"])
        self.assertEqual(self.http.get("/conserved").get_json()["bundles"][0]["por"], "ana")
        self.assertEqual(self.http.post("/release", json={"ids": [ID1]}).get_json()["liberados"], 1)
        row = self.row(ID1)
        self.assertEqual((row["conservado"], row["pospuesto"]), (False, True))

    def client(self, auth, running=False):
        launched = []
        scenario = types.SimpleNamespace(get_current_run=lambda: 1 if running else None, run=launched.append)
        project = types.SimpleNamespace(get_scenario=lambda _id: scenario, list_datasets=lambda: [])
        client = types.SimpleNamespace(get_default_project=lambda: project, list_project_keys=lambda: ["P"],
                                       get_auth_info_from_browser_headers=lambda h: auth)
        patcher = mock.patch.object(DATAIKU, "api_client", return_value=client)
        patcher.start()
        self.addCleanup(patcher.stop)
        return launched

    def test_permisos_por_grupo(self):
        DATAIKU.variables = {"LC_GRUPOS_RESPALDO": "administrators,l2,l3", "LC_GRUPOS_DEPURACION": "administrators,l3,dep"}
        code = lambda url, body: self.http.post(url, json=body).status_code
        uat = lambda: mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-4c64-tuzr")
        expected = {"l3": (202, 202, 200), "l2": (202, 403, 200), "dep": (403, 202, 200), "otro": (403, 403, 403)}
        for group, codes in expected.items():
            self.client({"authIdentifier": "ana", "groups": [group]})
            with uat():  # en PROD y COB no hay respaldo bajo demanda
                backup_code = code("/backup/run", {"confirm": True})
            self.assertEqual((backup_code, code("/purge/run", {"confirm": True, "ids": [ID1]}),
                              code("/conserve", {"ids": [ID3]})), codes, group)
            self.assertEqual(code("/release", {"ids": [ID3]}), codes[2], group)
            server = self.http.get("/bundles").get_json()["server"]
            self.assertEqual((server["can_edit"], bool(server["block_reason"])), (codes[2] == 200, codes[2] != 200))

    def test_usuario_no_identificado_solo_consulta(self):
        self.state.conserve("PROD", {ID1: {}})
        self.client({})
        self.assertEqual(self.http.get("/bundles").status_code, 200)
        self.assertEqual(self.http.post("/release", json={"ids": [ID1]}).status_code, 403)
        self.assertEqual(self.http.post("/conserve", json={"ids": [ID2]}).status_code, 403)
        self.assertEqual(set(self.state.conserved()), {ID1})

    def test_no_se_lanza_dos_veces_ni_durante_un_respaldo(self):
        auth = {"authIdentifier": "ana", "groups": ["administrators"]}
        launched = self.client(auth, running=True)
        purge = lambda: self.http.post("/purge/run", json={"confirm": True, "ids": [ID1]}).status_code
        self.assertEqual(purge(), 409)
        with mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-4c64-tuzr"):
            self.assertEqual(self.http.post("/backup/run", json={"confirm": True}).status_code, 409)
        self.assertEqual(launched, [])
        launched = self.client(auth)
        self.state.acquire_lock("RESPALDO@PROD", 6)
        self.assertEqual(purge(), 409)
        self.assertEqual(launched, [])

    def test_respaldo_fallido_en_la_ventana_coincide_con_el_boton(self):
        self.client({"authIdentifier": "ana", "groups": ["administrators"]})
        self.notice()
        self.state.save_backups({"P": {"last_status": "error"}})
        self.assertTrue(self.row(ID1)["pospuesto"])
        self.assertEqual(self.http.post("/purge/run", json={"confirm": True, "ids": [ID1, ID2]}).status_code, 409)

    def test_descarga_el_ultimo_reporte(self):
        self.notice()
        self.run_cycle(THU)
        response = self.http.get("/last-report")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Eliminado", response.data)
        self.assertIn(".csv", response.headers["Content-Disposition"])
        expected = list(csv.reader(io.StringIO(response.data.decode("utf-8"))))
        excel = self.http.get("/last-report?format=xlsx")
        self.assertEqual(excel.status_code, 200)
        self.assertIn(".xlsx", excel.headers["Content-Disposition"])
        sheet = list(openpyxl.load_workbook(io.BytesIO(excel.data)).active.values)
        self.assertEqual(list(sheet[0]), expected[0])
        self.assertEqual([r[0] for r in sheet[1:]], [r[0] for r in expected[1:]])
        size = expected[0].index("size_mb")
        self.assertEqual([r[size] for r in sheet[1:]],
                         [float(r[size]) if r[size] else None for r in expected[1:]])
        self.assertFalse([p for p in self.folder.data if "/_lifecycle/" in p])

    def test_un_ciclo_del_scenario_se_refleja_sin_reiniciar(self):
        # El scenario borra en otro proceso: la webapp no debe seguir mostrando
        # lo que tenía guardado del último escaneo.
        def ids():
            data = self.http.get("/bundles").get_json()
            return {v["id"] for p in data["projects"].values() for v in p["versiones"]}, data["revision"]

        def watched():
            project = types.SimpleNamespace(get_scenario=lambda _i: types.SimpleNamespace(
                get_current_run=lambda: None))
            client = types.SimpleNamespace(get_default_project=lambda: project)
            with mock.patch.object(DATAIKU, "api_client", lambda: client):
                return self.http.get("/backup/status").get_json()["revision"]
        before, seen = ids()
        self.assertEqual(before, {ID1, ID2, ID3})
        self.assertEqual(watched(), seen)  # sin cambios, la página no recarga
        self.notice()
        self.assertNotEqual(watched(), seen)
        _, seen = ids()
        self.run_cycle(THU)
        self.assertNotEqual(watched(), seen)
        self.assertEqual(ids()[0], {ID3})

    def test_detalle_trae_todas_las_versiones(self):
        data = self.http.get("/bundles").get_json()
        info = data["projects"]["P"]
        self.assertEqual([v["id"] for v in info["versiones"]], [ID3, ID2, ID1])
        self.assertEqual(info["versiones"][0]["motivo"], "Última versión")
        self.assertIsNone(info["existe"])  # pool compartido: no se evalúa

    def test_detalle_proyecto_no_vigente_segun_el_ultimo_respaldo(self):
        for i in (1, 2):
            self.folder.data["/dataiku/UAT/SEGU/Q/2025-0%d-01_010101.zip" % i] = b"x"
        state = State(self.meta, "UAT/SEGU")
        self.client({"authIdentifier": "ana", "groups": []})  # el backend solo ve P: no se usa
        with mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-4c64-tuzr"):
            existe = lambda: self.http.get("/bundles").get_json()["projects"]["Q"]["existe"]
            vigente = lambda: self.http.get("/backups").get_json()["projects"][0]["vigente"]
            self.assertEqual((existe(), vigente()), (None, None))  # sin lista no se afirma nada
            state.save_projects(["OTRO"])
            self.assertEqual((existe(), vigente()), (False, False))
            state.save_projects(["Q"])
            self.assertEqual((existe(), vigente()), (True, True))

    def test_respaldos_separa_los_no_vigentes(self):
        state = State(self.meta, "UAT/SEGU")
        keys = ["K%02d" % i for i in range(17)]
        for k in keys + ["VIEJO1", "VIEJO2"]:
            self.folder.data["/dataiku/UAT/SEGU/%s/2026-12-31_010101.zip" % k] = b"x"
        state.save_projects(keys)
        state.save_backups({"VIEJO3": {"last_status": "error"}})  # sin archivos ni proyecto
        with mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-4c64-tuzr"):
            rows = self.http.get("/backups").get_json()["projects"]
        self.assertEqual(sum(r["vigente"] for r in rows), 17)
        self.assertEqual([r["proyecto"] for r in rows if not r["vigente"]], ["VIEJO1", "VIEJO2"])

    def test_legacy_no_evalua_vigencia(self):
        self.state.save_projects(["OTRO"])
        self.assertIsNone(self.http.get("/bundles").get_json()["projects"]["P"]["existe"])
        self.assertIsNone(self.http.get("/backups").get_json()["projects"][0]["vigente"])
        self.client({"authIdentifier": "ana", "groups": ["administrators"]})
        response = self.http.post("/purge/run", json={"confirm": True, "no_vigente": ID1})
        self.assertEqual(response.status_code, 409)

    def test_boton_eliminar_no_vigente(self):
        for k in "QR":
            self.folder.data["/dataiku/UAT/SEGU/%s/2026-12-28_192425.zip" % k] = b"x"
        ids = {r["proyecto"]: r["id"] for r in inventory.scan(self.folder, "UAT/SEGU")}
        state = State(self.meta, "UAT/SEGU")
        auth = {"authIdentifier": "ana", "groups": ["lectores"]}
        launched = self.client(auth)
        post = lambda bid, **kw: self.http.post(
            "/purge/run", json=dict({"no_vigente": bid, "confirm": True}, **kw)).status_code
        with mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-4c64-tuzr"):
            self.assertEqual(post(ids["Q"]), 403)
            auth["groups"] = ["administrators"]
            self.assertEqual(post(ids["Q"]), 409)  # sin lista confiable
            state.save_projects(["R"])
            self.assertEqual(post(ids["R"]), 409)  # vigente
            self.assertEqual(post("nope"), 409)
            self.assertEqual(post([ids["Q"]]), 400)
            self.assertEqual(post(ids["Q"], ids=[ids["R"]]), 400)
            state.conserve("SEGU", {ids["Q"]: {}})
            self.assertEqual(post(ids["Q"]), 409)
            state.release("SEGU", [ids["Q"]])
            state.save_cycle({"status": "pending", "notice_sent_at": "x", "items": []})
            self.assertEqual(post(ids["Q"]), 409)
            state.save_cycle({"status": "idle"})
            self.assertEqual(launched, [])
            self.assertEqual(post(ids["Q"]), 202)
            request = state.purge_request()
            self.assertEqual((request["no_vigente"], request["ids"], request["usuario"]), (ids["Q"], [], "ana"))
            self.assertEqual(self.http.get("/purge/status").get_json()["failed"], {})
            state.save_purge_request(dict(request, fallo="sin key"))
            self.assertEqual(self.http.get("/purge/status").get_json()["failed"],
                             {"solicitud": request["id"], "motivo": "sin key"})

    def test_boton_eliminar_ahora(self):
        launched = []
        scenario = types.SimpleNamespace(get_current_run=lambda: None, run=launched.append)
        project = types.SimpleNamespace(get_scenario=lambda _id: scenario, list_datasets=lambda: [])
        auth = {"authIdentifier": "ana", "groups": ["lectores"]}
        client = types.SimpleNamespace(get_default_project=lambda: project,
                                       get_auth_info_from_browser_headers=lambda h: auth)
        post = lambda ids, **kw: self.http.post("/purge/run", json=dict({"ids": ids, "confirm": True}, **kw)).status_code
        with mock.patch.object(DATAIKU, "api_client", return_value=client):
            self.assertEqual(post([ID1]), 403)  # grupo no autorizado
            auth["groups"] = ["administrators"]
            self.assertEqual(post([ID1], confirm=False), 400)
            self.assertEqual(post([ID1, ID3]), 409)  # ID3 es la última versión
            self.assertEqual(post([], ultimas=[ID1]), 409)  # ID1 no es la última
            self.assertEqual(post([]), 400)
            self.assertEqual(launched, [])
            self.assertEqual(post([], ultimas=[ID3]), 202)
            self.assertEqual(self.state.purge_request()["ultimas"], [ID3])
            launched.clear()
            self.assertEqual(post([ID1]), 202)
            self.assertEqual(self.state.purge_request()["ids"], [ID1])
            self.assertEqual(launched[0]["solicitud"], self.state.purge_request()["id"])
            self.assertEqual(self.http.get("/purge/status").status_code, 200)
            launched.clear()
            self.run_cycle(TUE)
            self.assertEqual(post([ID1, ID2]), 403)  # aviso sin confirmar
            cycle.confirm_notice(self.state, quiet, TUE)
            self.assertEqual(post([ID1]), 409)  # la lista avisada también trae ID2
            self.assertEqual(post([ID1, ID2], ultimas=[ID3]), 409)
            self.assertEqual(launched, [])
            self.assertEqual(self.http.get("/bundles").get_json()["purge_block_reason"], "")
            self.assertEqual(post([ID1, ID2]), 202)
            self.state.conserve("PROD", {ID1: {}})
            self.assertEqual(post([ID1, ID2]), 409)  # alguien conservó ID1
            self.assertEqual(post([ID2]), 202)
        self.assertTrue(self.in_s3(B1))  # la webapp solo lanza el scenario

    def test_tamanos_exactos_y_estimados(self):
        base = "/P2/project_bundles/2020-01-01-01-01-01/"
        for i in range(12):
            self.folder.data[base + "f%02d" % i] = b"x"
        get = lambda q="": self.http.get("/bundles" + q).get_json()
        with mock.patch.object(self.folder, "get_path_details", wraps=self.folder.get_path_details) as details:
            data = get()
            row = next(b for b in data["recent"] if b["proyecto"] == "P2")
            self.assertEqual(row["size_mb"], 12.0)  # 5 consultados de 1 MB x 12 archivos
            self.assertTrue(data["sizes_approx"])
            self.assertFalse(data["sizes_pending"])
            self.assertTrue(all(b["size_mb"] > 0 for b in data["bundles"] + data["recent"]))
            calls = details.call_count
            get("?refresh=1")
            self.assertEqual(details.call_count, calls)  # no se vuelven a consultar

    def test_tamanos_ilegibles_no_quedan_pendientes(self):
        with mock.patch.object(self.folder, "get_path_details", side_effect=IOError("x")):
            data = self.http.get("/bundles").get_json()
        self.assertFalse(data["sizes_pending"])
        self.assertEqual({b["size_mb"] for b in data["bundles"]}, {0.0})

    def test_tamanos_se_completan_despues_del_limite(self):
        records, cache = inventory.scan(self.folder, "LEGACY"), {}
        self.assertTrue(inventory.fill_sizes(self.folder, records, cache, -1))
        self.assertFalse(inventory.fill_sizes(self.folder, records, cache, 10))
        self.assertTrue(all(r["size_mb"] > 0 for r in records))

    def test_tamanos_uat_exactos(self):
        self.folder.data["/dataiku/UAT/SEGU/Q/2025-01-01_010101.zip"] = b"x"
        with mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-4c64-tuzr"):
            data = self.http.get("/bundles").get_json()
        self.assertEqual((data["recent"][0]["size_mb"], data["sizes_approx"]), (1.0, False))

    def test_id_inexistente_se_rechaza(self):
        self.assertEqual(self.http.post("/conserve", json={"ids": ["nope"]}).status_code, 409)

    def test_reporte_y_respaldos(self):
        self.assertEqual(self.http.get("/global-report").status_code, 200)
        self.assertEqual(self.http.get("/backups").status_code, 200)


class RespaldoTrigger(Base):
    def run_with(self, trigger_type, params=None):
        TRIGGER_TYPE.clear()
        TRIGGER_PARAMS.clear()
        if trigger_type is not None:
            TRIGGER_TYPE["type"] = trigger_type
        TRIGGER_PARAMS.update(params or {})
        script = os.path.join(LIFECYCLE, "scenarios", "respaldo.py")
        with mock.patch("bundle_lifecycle.config.current_hostname", return_value="sd-4c64-tuzr"), \
                mock.patch.object(backup, "run_new", return_value=({"subidos": 0, "errores": 0}, [])) as run_new:
            result = runpy.run_path(script)
        return run_new.call_args[1]["force"], result["run"]["origen"]

    def test_siempre_respalda_todos(self):
        self.assertEqual(self.run_with("temporal"), (True, "programado"))
        self.assertEqual(self.run_with("manual"), (True, "manual"))
        self.assertEqual(self.run_with(None), (True, "manual"))
        self.assertEqual(self.run_with("manual", {"origen": "webapp", "forzar": "true"}), (True, "webapp"))


if __name__ == "__main__":
    unittest.main()
