import contextlib
from datetime import datetime, timedelta
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from urllib.request import urlopen
from unittest.mock import AsyncMock, patch


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "hoymiles-reader.py"
sys.path.insert(0, str(SOURCE.parent))
spec = importlib.util.spec_from_file_location("hoymiles_reader", SOURCE)
hoymiles_reader = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = hoymiles_reader
spec.loader.exec_module(hoymiles_reader)


class HoymilesReaderServerTest(unittest.TestCase):
    def write_config(self, path, max_power_age=90):
        path.write_text(
            "[dtu]\n"
            "host = dtu.local\n"
            "\n"
            "[server]\n"
            "host = 127.0.0.1\n"
            "port = 8123\n"
            "save_interval = 60\n"
            "\n"
            "[power]\n"
            f"max_age = {max_power_age}\n",
            encoding="utf-8",
        )
        return path

    def make_readings(self):
        readings = hoymiles_reader.HoymilesReadings()
        readings.power = 123.4
        readings.energy_daily = 3.4
        readings.energy_total = 56.78
        return readings

    def test_gateway_json_shape(self):
        readings = self.make_readings()

        payload = readings.to_dtu_gateway_json()

        self.assertEqual(payload["grid"]["p"], 123.4)
        self.assertEqual(payload["grid"]["dE"], 3.4)
        self.assertEqual(payload["grid"]["tE"], 56.78)

    def test_http_endpoint_returns_gateway_json(self):
        readings = self.make_readings()
        server = hoymiles_reader.HoymilesHTTPServer(
            ("127.0.0.1", 0), readings)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()

        try:
            host, port = server.server_address
            with urlopen(
                f"http://{host}:{port}/api/data.json", timeout=2
            ) as response:
                payload = response.read().decode("utf-8")

            self.assertIn('"p": 123.4', payload)
            self.assertIn('"dE": 3.4', payload)
            self.assertIn('"tE": 56.78', payload)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_server_refresh_keeps_values_in_memory(self):
        readings = self.make_readings()
        response = SimpleNamespace(
            pv_data=[
                SimpleNamespace(power=1000, energy_daily=2000, energy_total=3000)
            ]
        )

        with (
            patch.object(
                hoymiles_reader,
                "get_hoymiles_readings",
                new=AsyncMock(return_value=response),
            ) as get_readings,
            patch.object(readings, "save_data_to_file") as save,
        ):
            readings.update_values_from_dtu_in_memory("dtu.local")

        get_readings.assert_awaited_once_with("dtu.local")
        self.assertEqual(readings.power, 100)
        self.assertEqual(readings.energy_daily, 2)
        self.assertEqual(readings.energy_total, 3)
        save.assert_not_called()

    def test_unavailable_dtu_applies_power_policy_in_both_modes(self):
        cases = (
            (99.9, 60, 120, 0),
            (100, 119, 120, 100),
            (150, 121, 120, 0),
            (200, 150, 180, 200),
        )
        update_methods = (
            "update_values_from_dtu",
            "update_values_from_dtu_in_memory",
        )

        for update_method in update_methods:
            for power, age, max_power_age, expected_power in cases:
                with self.subTest(
                    update_method=update_method,
                    power=power,
                    age=age,
                    max_power_age=max_power_age,
                ):
                    readings = self.make_readings()
                    readings.power = power
                    readings.timestamp = datetime.now() - timedelta(seconds=age)

                    with (
                        patch.object(
                            hoymiles_reader,
                            "get_hoymiles_readings",
                            new=AsyncMock(return_value=None),
                        ) as get_readings,
                        patch.object(readings, "save_data_to_file") as save,
                    ):
                        getattr(readings, update_method)(
                            "dtu.local", max_power_age=max_power_age)

                    get_readings.assert_awaited_once_with("dtu.local")
                    self.assertEqual(readings.power, expected_power)
                    self.assertEqual(readings.energy_daily, 3.4)
                    self.assertEqual(readings.energy_total, 56.78)
                    self.assertEqual(
                        save.called, update_method == "update_values_from_dtu")

    def test_cli_reads_from_running_server(self):
        with (
            patch.object(hoymiles_reader, "setup_logger"),
            patch.object(
                hoymiles_reader,
                "get_server_readings",
                return_value={
                    "p": 123.4,
                    "dE": 3.4,
                    "tE": 56.78,
                    "timestamp": "2026-01-02T03:04:05",
                },
            ),
            patch.object(
                hoymiles_reader,
                "HoymilesReadings",
                side_effect=AssertionError("legacy cache path should not be used"),
            ),
        ):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                hoymiles_reader.get_dtu_reading("energy_daily")

        self.assertEqual(output.getvalue().strip(), "3.4")

    def test_config_search_uses_system_home_project_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            system_dir = root / "etc"
            home_dir = root / "home"
            project_dir = root / "project"
            paths = hoymiles_reader.config_search_paths(
                system_dir, home_dir, project_dir)

            expected = (
                system_dir / hoymiles_reader.CONFIG_FILENAME,
                home_dir / hoymiles_reader.CONFIG_FILENAME,
                project_dir / hoymiles_reader.CONFIG_FILENAME,
            )
            self.assertEqual(paths, expected)

            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("[dtu]\nhost = dtu.local\n", encoding="utf-8")

            self.assertEqual(hoymiles_reader.find_config_file(paths), paths[0])
            paths[0].unlink()
            self.assertEqual(hoymiles_reader.find_config_file(paths), paths[1])
            paths[1].unlink()
            self.assertEqual(hoymiles_reader.find_config_file(paths), paths[2])

    def test_load_config_reads_configured_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = self.write_config(
                Path(temp_dir) / hoymiles_reader.CONFIG_FILENAME)

            config = hoymiles_reader.load_config(config_path)

        self.assertEqual(config.dtu_host, "dtu.local")
        self.assertEqual(config.server_host, "127.0.0.1")
        self.assertEqual(config.server_port, 8123)
        self.assertEqual(config.save_interval, 60)
        self.assertEqual(config.max_power_age, 90)

    def test_load_config_uses_defaults_for_optional_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / hoymiles_reader.CONFIG_FILENAME
            config_path.write_text(
                "[dtu]\nhost = dtu.local\n",
                encoding="utf-8",
            )

            config = hoymiles_reader.load_config(config_path)

        self.assertEqual(config.server_host, "0.0.0.0")
        self.assertEqual(config.server_port, 80)
        self.assertEqual(config.save_interval, 3600)
        self.assertEqual(config.max_power_age, 120)

    def test_main_without_arguments_starts_server_from_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = self.write_config(
                Path(temp_dir) / hoymiles_reader.CONFIG_FILENAME)

            with (
                patch.object(
                    hoymiles_reader, "find_config_file", return_value=config_path),
                patch.object(hoymiles_reader, "run_server") as run_server,
            ):
                hoymiles_reader.main([])

        run_server.assert_called_once_with(
            "127.0.0.1",
            8123,
            60,
            "dtu.local",
            max_power_age=90,
        )

    def test_main_preserves_legacy_attributes_using_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = self.write_config(
                Path(temp_dir) / hoymiles_reader.CONFIG_FILENAME)

            with (
                patch.object(
                    hoymiles_reader, "find_config_file", return_value=config_path),
                patch.object(hoymiles_reader, "get_dtu_reading") as get_reading,
            ):
                for attr in ("power", "energy_total", "energy_daily"):
                    hoymiles_reader.main([attr])
                    get_reading.assert_called_with(
                        attr,
                        server_port=8123,
                        dtu_host="dtu.local",
                        max_power_age=90,
                    )

        self.assertEqual(get_reading.call_count, 3)

    def test_main_reports_missing_config(self):
        error = io.StringIO()
        with (
            patch.object(
                hoymiles_reader,
                "find_config_file",
                side_effect=FileNotFoundError("searched config paths"),
            ),
            contextlib.redirect_stderr(error),
            self.assertRaises(SystemExit) as raised,
        ):
            hoymiles_reader.main([])

        self.assertEqual(raised.exception.code, 2)
        self.assertIn("searched config paths", error.getvalue())

    def test_cli_falls_back_to_existing_cache_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            cache_file = data_dir / "dtu-last-reading"
            cache_file.write_text(
                json.dumps(
                    {
                        "power": 123.4,
                        "energy_daily": 3.4,
                        "energy_total": 56.78,
                        "timestamp": 1767323045,
                    }
                )
            )

            with (
                patch.object(hoymiles_reader, "DATA_DIR", data_dir),
                patch.object(hoymiles_reader, "DTU_LAST_READING_FILE", cache_file),
                patch.object(hoymiles_reader, "setup_logger"),
                patch.object(hoymiles_reader, "get_server_readings", return_value=None),
            ):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    hoymiles_reader.get_dtu_reading("energy_total")

        self.assertEqual(output.getvalue().strip(), "56.78")

    def test_cache_file_is_written_in_existing_format(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            cache_file = data_dir / "dtu-last-reading"
            readings = self.make_readings()

            with (
                patch.object(hoymiles_reader, "DATA_DIR", data_dir),
                patch.object(hoymiles_reader, "DTU_LAST_READING_FILE", cache_file),
            ):
                readings.save_data_to_file()

            saved = json.loads(cache_file.read_text())
            self.assertEqual(saved["power"], 123.4)
            self.assertEqual(saved["energy_daily"], 3.4)
            self.assertEqual(saved["energy_total"], 56.78)
            self.assertIn("timestamp", saved)

    def test_server_persists_periodically_and_on_shutdown(self):
        class FakeReadings:
            def __init__(self):
                self.save_count = 0

            def update_values_from_dtu_in_memory(
                self, _dtu_host, max_power_age
            ):
                pass

            def save_data_to_file(self):
                self.save_count += 1

        class FakeServer:
            def __init__(self, _address, _readings):
                pass

            def serve_forever(self):
                threading.Event().wait(0.05)

            def server_close(self):
                pass

        readings = FakeReadings()
        with (
            patch.object(hoymiles_reader, "setup_logger"),
            patch.object(hoymiles_reader, "HoymilesReadings", return_value=readings),
            patch.object(hoymiles_reader, "HoymilesHTTPServer", FakeServer),
            patch.object(hoymiles_reader.signal, "signal"),
        ):
            hoymiles_reader.run_server(
                "127.0.0.1", 0, save_interval=0.01, dtu_host="dtu.local")

        self.assertGreaterEqual(readings.save_count, 2)


if __name__ == "__main__":
    unittest.main()
