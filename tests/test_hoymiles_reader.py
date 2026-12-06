import asyncio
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
import hoymiles_reader_config

spec = importlib.util.spec_from_file_location("hoymiles_reader", SOURCE)
if spec is None or spec.loader is None:
    raise ImportError(f"Unable to load {SOURCE}")
hoymiles_reader = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = hoymiles_reader
spec.loader.exec_module(hoymiles_reader)


class HoymilesReaderServerTest(unittest.TestCase):
    def write_config(self, path, max_power_age=90):
        path.write_text(
            "[dtu]\n"
            "host = dtu.local\n"
            "timeout = 3.5\n"
            "\n"
            "[server]\n"
            "host = 127.0.0.1\n"
            "port = 8123\n"
            "save_interval = 60\n"
            "\n"
            "[power]\n"
            f"max_age = {max_power_age}\n"
            "\n"
            "[logging]\n"
            "level = WARNING\n",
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

    def test_reading_lookup_rejects_non_reading_attributes(self):
        readings = self.make_readings()

        with self.assertRaises(AttributeError):
            readings.get_value_by_attr("lock")

        self.assertEqual(readings.get_value_by_attr("power"), 123.4)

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
            readings.update_values_from_dtu_in_memory(
                "dtu.local", dtu_timeout=2.5)

        get_readings.assert_awaited_once_with("dtu.local", timeout=2.5)
        self.assertEqual(readings.power, 100)
        self.assertEqual(readings.energy_daily, 2)
        self.assertEqual(readings.energy_total, 3)
        save.assert_not_called()

    def test_dtu_timeout_returns_unavailable_reading(self):
        async def never_returns():
            await asyncio.Event().wait()

        with (
            patch.object(
                hoymiles_reader,
                "DTU",
                return_value=SimpleNamespace(
                    async_get_real_data_new=never_returns),
            ),
            patch.object(hoymiles_reader.logger, "warning") as warning,
        ):
            result = asyncio.run(
                hoymiles_reader.get_hoymiles_readings(
                    "dtu.local", timeout=0.01))

        self.assertIsNone(result)
        warning.assert_called_once_with(
            "DTU request timed out after %s seconds", 0.01)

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

                    get_readings.assert_awaited_once_with(
                        "dtu.local", timeout=5.0)
                    self.assertEqual(readings.power, expected_power)
                    self.assertEqual(readings.energy_daily, 3.4)
                    self.assertEqual(readings.energy_total, 56.78)
                    self.assertEqual(
                        save.called, update_method == "update_values_from_dtu")

    def test_expired_cached_power_is_retried_even_within_minimum_interval(self):
        readings = self.make_readings()
        readings.power = 200
        readings.timestamp = datetime.now() - timedelta(seconds=20)

        with patch.object(
            hoymiles_reader,
            "get_hoymiles_readings",
            new=AsyncMock(return_value=None),
        ) as get_readings:
            readings.update_values_from_dtu_in_memory(
                "dtu.local", max_power_age=10)

        get_readings.assert_awaited_once_with("dtu.local", timeout=5.0)
        self.assertEqual(readings.power, 0)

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
            paths = hoymiles_reader_config.config_search_paths(
                system_dir, home_dir, project_dir)

            expected = (
                system_dir / hoymiles_reader_config.CONFIG_FILENAME,
                home_dir / hoymiles_reader_config.CONFIG_FILENAME,
                project_dir / hoymiles_reader_config.CONFIG_FILENAME,
            )
            self.assertEqual(paths, expected)

            for path in paths:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("[dtu]\nhost = dtu.local\n", encoding="utf-8")

            self.assertEqual(
                hoymiles_reader_config.find_config_file(paths), paths[0])
            paths[0].unlink()
            self.assertEqual(
                hoymiles_reader_config.find_config_file(paths), paths[1])
            paths[1].unlink()
            self.assertEqual(
                hoymiles_reader_config.find_config_file(paths), paths[2])

    def test_setup_logger_creates_directory_and_is_idempotent(self):
        logger = hoymiles_reader.logger
        original_handlers = list(logger.handlers)
        original_level = logger.level
        original_propagate = logger.propagate
        for handler in original_handlers:
            logger.removeHandler(handler)

        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                data_dir = Path(temp_dir) / "data"
                log_file = data_dir / "reader.log"
                with (
                    patch.object(hoymiles_reader, "DATA_DIR", data_dir),
                    patch.object(hoymiles_reader, "LOG_FILE", log_file),
                ):
                    hoymiles_reader.setup_logger()
                    hoymiles_reader.setup_logger()

                    file_handlers = [
                        handler for handler in logger.handlers
                        if isinstance(
                            handler, hoymiles_reader.logging.handlers.RotatingFileHandler)
                    ]
                    stream_handlers = [
                        handler for handler in logger.handlers
                        if type(handler) is hoymiles_reader.logging.StreamHandler
                    ]
                    self.assertTrue(data_dir.is_dir())
                    self.assertTrue(
                        logger.isEnabledFor(hoymiles_reader.logging.WARNING))
                    self.assertEqual(len(file_handlers), 1)
                    self.assertEqual(len(stream_handlers), 0)

                    hoymiles_reader.setup_logger(hoymiles_reader.logging.DEBUG)

                    self.assertEqual(logger.level, hoymiles_reader.logging.DEBUG)
                    self.assertEqual(file_handlers[0].level, hoymiles_reader.logging.DEBUG)
                    self.assertEqual(
                        sum(
                            type(handler) is hoymiles_reader.logging.StreamHandler
                            for handler in logger.handlers
                        ),
                        1,
                    )

                    hoymiles_reader.setup_logger(hoymiles_reader.logging.WARNING)

                    self.assertEqual(logger.level, hoymiles_reader.logging.WARNING)
                    self.assertEqual(file_handlers[0].level, hoymiles_reader.logging.WARNING)
                    self.assertFalse(any(
                        type(handler) is hoymiles_reader.logging.StreamHandler
                        for handler in logger.handlers
                    ))
        finally:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()
            for handler in original_handlers:
                logger.addHandler(handler)
            logger.setLevel(original_level)
            logger.propagate = original_propagate

    def test_load_config_reads_configured_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = self.write_config(
                Path(temp_dir) / hoymiles_reader_config.CONFIG_FILENAME)

            config = hoymiles_reader_config.load_config(config_path)

        self.assertEqual(config.dtu_host, "dtu.local")
        self.assertEqual(config.dtu_timeout, 3.5)
        self.assertEqual(config.server_host, "127.0.0.1")
        self.assertEqual(config.server_port, 8123)
        self.assertEqual(config.save_interval, 60)
        self.assertEqual(config.max_power_age, 90)
        self.assertEqual(config.log_level, hoymiles_reader.logging.WARNING)

    def test_load_config_uses_defaults_for_optional_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = (
                Path(temp_dir) / hoymiles_reader_config.CONFIG_FILENAME)
            config_path.write_text(
                "[dtu]\nhost = dtu.local\n",
                encoding="utf-8",
            )

            config = hoymiles_reader_config.load_config(config_path)

        self.assertEqual(config.server_host, "0.0.0.0")
        self.assertEqual(config.dtu_timeout, 5)
        self.assertEqual(config.server_port, 80)
        self.assertEqual(config.save_interval, 3600)
        self.assertEqual(config.max_power_age, 120)
        self.assertEqual(config.log_level, hoymiles_reader.logging.WARNING)

    def test_load_config_rejects_invalid_port_and_nonfinite_limits(self):
        invalid_settings = (
            ("port = 8123", "port = 0"),
            ("save_interval = 60", "save_interval = nan"),
            ("max_age = 90", "max_age = inf"),
            ("timeout = 3.5", "timeout = 0"),
            ("level = WARNING", "level = verbose"),
        )
        for original, invalid in invalid_settings:
            with self.subTest(setting=invalid):
                with tempfile.TemporaryDirectory() as temp_dir:
                    config_path = self.write_config(
                        Path(temp_dir) / hoymiles_reader_config.CONFIG_FILENAME)
                    contents = config_path.read_text(encoding="utf-8")
                    config_path.write_text(
                        contents.replace(original, invalid),
                        encoding="utf-8",
                    )

                    with self.assertRaises(ValueError):
                        hoymiles_reader_config.load_config(config_path)

    def test_main_without_arguments_starts_server_from_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = self.write_config(
                Path(temp_dir) / hoymiles_reader_config.CONFIG_FILENAME)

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
            log_level=hoymiles_reader.logging.WARNING,
            dtu_timeout=3.5,
        )

    def test_main_preserves_legacy_attributes_using_config(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = self.write_config(
                Path(temp_dir) / hoymiles_reader_config.CONFIG_FILENAME)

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
                        log_level=hoymiles_reader.logging.WARNING,
                        dtu_timeout=3.5,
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
                self.update_arguments = []

            def update_values_from_dtu_in_memory(
                self, dtu_host, max_power_age, dtu_timeout
            ):
                self.update_arguments.append(
                    (dtu_host, max_power_age, dtu_timeout))

            lock = threading.RLock()
            power = 0
            timestamp = datetime.fromtimestamp(0)

            def save_data_to_file(self):
                self.save_count += 1

        class FakeServer:
            def __init__(self, address, readings):
                server_arguments["address"] = address
                server_arguments["readings"] = readings

            def serve_forever(self):
                threading.Event().wait(0.05)

            def server_close(self):
                pass

        readings = FakeReadings()
        server_arguments = {}
        with (
            patch.object(hoymiles_reader, "setup_logger"),
            patch.object(hoymiles_reader, "HoymilesReadings", return_value=readings),
            patch.object(hoymiles_reader, "HoymilesHTTPServer", FakeServer),
            patch.object(hoymiles_reader.signal, "signal"),
        ):
            hoymiles_reader.run_server(
                "127.0.0.1", 0, save_interval=0.01, dtu_host="dtu.local")

        self.assertGreaterEqual(readings.save_count, 2)
        self.assertEqual(
            readings.update_arguments[0], ("dtu.local", 120.0, 5.0))
        self.assertEqual(server_arguments["address"], ("127.0.0.1", 0))
        self.assertIs(server_arguments["readings"], readings)

    def test_server_applies_power_policy_when_refresh_raises(self):
        readings = self.make_readings()
        readings.power = 150
        readings.timestamp = datetime.now() - timedelta(seconds=121)

        class FakeServer:
            def __init__(self, address, readings):
                self.address = address
                self.readings = readings

            def serve_forever(self):
                threading.Event().wait(0.05)

            def server_close(self):
                pass

        with (
            patch.object(hoymiles_reader, "setup_logger"),
            patch.object(hoymiles_reader, "HoymilesReadings", return_value=readings),
            patch.object(hoymiles_reader, "HoymilesHTTPServer", FakeServer),
            patch.object(
                readings,
                "update_values_from_dtu_in_memory",
                side_effect=RuntimeError("refresh failed"),
            ),
            patch.object(readings, "save_data_to_file"),
            patch.object(hoymiles_reader.logger, "exception"),
            patch.object(hoymiles_reader.signal, "signal"),
        ):
            hoymiles_reader.run_server(
                "127.0.0.1", 0, save_interval=0, dtu_host="dtu.local")

        self.assertEqual(readings.power, 0)


if __name__ == "__main__":
    unittest.main()
