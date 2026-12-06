#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Mon Dec  3 15:49:39 2018

@Author: Markus Kaindl
"""

import asyncio
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import logging.handlers
import os
from pathlib import Path
import signal
import threading
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from hoymiles_wifi.dtu import DTU

DTU_MIN_READ_INTERVAL = 35  # in seconds
DTU_MAX_POWER_AGE = 120  # in seconds
MIN_VALID_POWER = 100  # in watts
SERVER_API_PATH = "/api/data.json"
SERVER_REQUEST_TIMEOUT = 0.5

LOG_LEVEL = logging.DEBUG

DATA_DIR = Path(__file__).parent.parent/'data'
DTU_LAST_READING_FILE = DATA_DIR/"dtu-last-reading"
LOG_FILE = DATA_DIR/"hoymiles-reader.log"

logger = logging.getLogger('hoymiles-reader')


class HoymilesReadings:
    def __init__(self, update_from_dtu=False, dtu_host=None):
        """
        Initializes an empty HoymilesReadings-object holding the relevant values for a DTU.

        This object will have power, energy_daily, and energy_total attributes that are initialized to 0.0.
        """
        self.power = 0.0  # [W]
        self.energy_daily = 0.0  # [kWh]
        self.energy_total = 0.0  # [kWh]
        self.timestamp = datetime.fromtimestamp(0)
        self.lock = threading.RLock()

        self.get_values_from_file()
        if update_from_dtu:
            if dtu_host is None:
                raise ValueError("dtu_host is required to retrieve a DTU reading")
            self.update_values_from_dtu(dtu_host)

    def get_values_from_file(self):
        if DTU_LAST_READING_FILE.exists():
            with DTU_LAST_READING_FILE.open("r") as f:
                my_dict = json.load(f)
            with self.lock:
                self.power = my_dict["power"]
                self.energy_daily = my_dict["energy_daily"]
                self.energy_total = my_dict["energy_total"]
                self.timestamp = datetime.fromtimestamp(my_dict["timestamp"])

    def update_values_from_dtu(
        self, dtu_host, max_power_age=DTU_MAX_POWER_AGE
    ):
        self._update_values_from_dtu(dtu_host, max_power_age, persist=True)

    def update_values_from_dtu_in_memory(
        self, dtu_host, max_power_age=DTU_MAX_POWER_AGE
    ):
        self._update_values_from_dtu(dtu_host, max_power_age, persist=False)

    def _update_values_from_dtu(self, dtu_host, max_power_age, persist):
        now = datetime.now()
        with self.lock:
            timedelta = (now - self.timestamp).total_seconds()
            if timedelta < DTU_MIN_READ_INTERVAL:
                logger.info(
                    f"Last reading was {int(timedelta)}s ago, using cached values")
                return

        readings = asyncio.run(get_hoymiles_readings(dtu_host))
        if not readings:
            with self.lock:
                reading_age = (datetime.now() - self.timestamp).total_seconds()
                if self.power < MIN_VALID_POWER or reading_age > max_power_age:
                    self.power = 0.0
                logger.info(
                    "DTU unavailable; using power value %s W", self.power)
            if persist:
                self.save_data_to_file()
            return

        with self.lock:
            self.power = 0.0
            self.energy_daily = 0.0
            self.energy_total = 0.0
            for pv_data in readings.pv_data:
                self.add_pv_data(pv_data)
            self.timestamp = datetime.now()

        if persist:
            self.save_data_to_file()

    def save_data_to_file(self):
        with self.lock:
            json_dict = {
                "power": self.power,
                "energy_daily": self.energy_daily,
                "energy_total": self.energy_total,
                "timestamp": self.timestamp.timestamp(),
            }

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp_file = DTU_LAST_READING_FILE.with_suffix(
            DTU_LAST_READING_FILE.suffix + ".tmp")
        with tmp_file.open("w") as f:
            json.dump(json_dict, f)
        os.replace(tmp_file, DTU_LAST_READING_FILE)

    def add_pv_data(self, pv_data):
        """
        Adds data for single module to the current readings by summing up the power, daily energy, 
        and total energy values from the provided pv_data.

        Parameters:
        pv_data: An pv_data-object containing power, energy_daily, and energy_total attributes.
        """

        self.power += float(pv_data.power)/10
        self.energy_daily += float(pv_data.energy_daily)/1000
        self.energy_total += float(pv_data.energy_total)/1000

    def to_dtu_gateway_json(self):
        with self.lock:
            return {
                "grid": {
                    "p": self.power,
                    "dE": self.energy_daily,
                    "tE": self.energy_total,
                    "timestamp": self.timestamp.isoformat(),
                }
            }

    def get_value_by_attr(self, attr):
        """
        Returns the value of an attribute from the current readings.

        Parameters:
        attr (str): The name of the attribute to retrieve.

        Returns:
        The value of the attribute if it exists, or raises an AttributeError if the attribute does not exist.

        """
        if not attr.startswith("_") and hasattr(self, attr):
            with self.lock:
                return getattr(self, attr)
        raise AttributeError(f"HoymilesReadings has no attribute: {attr}")


def setup_logger():
    """
    Configures the global logger for the application.

    Sets up a rotating file handler that writes log messages to a specified file
    with a maximum size of 5MB and retains two backup files. If the log level is set
    to DEBUG, also adds a stream handler to output log messages to the console.

    The logger is configured with a standard format that includes the timestamp, log level,
    and message, and propagation is disabled to prevent double logging.
    """

    global logger

    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')

    fh = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=5*1024*1024, backupCount=2)
    fh.setLevel(LOG_LEVEL)
    fh.setFormatter(formatter)
    logger.addHandler(fh)

    if LOG_LEVEL == logging.DEBUG:
        ch = logging.StreamHandler()
        ch.setLevel(LOG_LEVEL)
        ch.setFormatter(formatter)
        logger.addHandler(ch)

    logger.propagate = False


async def get_hoymiles_readings(dtu_host):
    """
    Retrieves HoymilesReadings from the DTU.

    This function retrieves the current readings from the DTU.

    """
    dtu = DTU(dtu_host)
    response = await dtu.async_get_real_data_new()
    if response:
        logger.info(f"DTU Response: {response}")
        return response
    else:
        logger.warning("Unable to get response!")
        return None


class HoymilesRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if urlsplit(self.path).path != SERVER_API_PATH:
            self.send_error(404)
            return

        http_server = self.server
        if not isinstance(http_server, HoymilesHTTPServer):
            self.send_error(500)
            return

        response = json.dumps(
            http_server.readings.to_dtu_gateway_json()).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format, *args):
        logger.debug("HTTP " + format, *args)


class HoymilesHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, readings):
        self.readings = readings
        super().__init__(address, HoymilesRequestHandler)


def get_server_readings(port):
    url = f"http://127.0.0.1:{port}{SERVER_API_PATH}"
    try:
        with urlopen(url, timeout=SERVER_REQUEST_TIMEOUT) as response:
            payload = json.load(response)
    except (URLError, TimeoutError):
        return None

    return payload["grid"]


def value_from_server_readings(attr, readings):
    if attr == "power":
        return readings["p"]
    if attr == "energy_daily":
        return readings["dE"]
    if attr == "energy_total":
        return readings["tE"]
    if attr == "timestamp":
        return datetime.fromisoformat(readings["timestamp"])
    raise AttributeError(f"HoymilesReadings has no attribute: {attr}")


def run_server(
    host, port, save_interval, dtu_host, max_power_age=DTU_MAX_POWER_AGE
):
    if save_interval < 0:
        raise ValueError("save interval must not be negative")
    if max_power_age < 0:
        raise ValueError("maximum power age must not be negative")

    setup_logger()
    readings = HoymilesReadings()
    server = HoymilesHTTPServer((host, port), readings)
    stop_event = threading.Event()

    def refresh_loop():
        while not stop_event.is_set():
            try:
                readings.update_values_from_dtu_in_memory(
                    dtu_host, max_power_age=max_power_age)
            except Exception:
                logger.exception("Could not update DTU readings; serving cached values")
            stop_event.wait(DTU_MIN_READ_INTERVAL)

    def save_loop():
        while save_interval and not stop_event.wait(save_interval):
            try:
                readings.save_data_to_file()
            except OSError:
                logger.exception("Could not persist cached DTU readings")

    refresh_thread = threading.Thread(
        target=refresh_loop, name="hoymiles-dtu-reader", daemon=True)
    refresh_thread.start()

    save_thread = None
    if save_interval:
        save_thread = threading.Thread(
            target=save_loop, name="hoymiles-cache-writer", daemon=True)
        save_thread.start()

    def request_shutdown(signum, _frame):
        logger.info("Received signal %s, shutting down", signum)
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)

    logger.info("Serving %s on http://%s:%s", SERVER_API_PATH, host, port)
    try:
        server.serve_forever()
    finally:
        stop_event.set()
        refresh_thread.join()
        if save_thread is not None:
            save_thread.join()
        try:
            readings.save_data_to_file()
        finally:
            server.server_close()


def get_dtu_reading(
    attr: str, server_port=80, dtu_host=None,
    max_power_age=DTU_MAX_POWER_AGE
):
    """
    Retrieves the specified attribute from the DTU reading. 

    Parameters:
    attr (str): The attribute name to retrieve from the DTU reading.
    """
    if max_power_age < 0:
        raise ValueError("maximum power age must not be negative")

    setup_logger()

    server_readings = get_server_readings(server_port)
    if server_readings is not None:
        print(value_from_server_readings(attr, server_readings))
        logger.info(f"Power: {server_readings['p']} Watt")
        logger.info(f"Energy Total: {server_readings['tE']} kWh")
        logger.info(f"Energy Today: {server_readings['dE']} kWh")
        return

    # Only update for one call to avoid race conditions when updating from DTU.
    hoymiles_readings = HoymilesReadings()
    if attr == "power":
        if dtu_host is None:
            raise ValueError("dtu_host is required to retrieve a DTU reading")
        hoymiles_readings.update_values_from_dtu(
            dtu_host, max_power_age=max_power_age)
    print(hoymiles_readings.get_value_by_attr(attr))
    logger.info(f"Power: {hoymiles_readings.power} Watt")
    logger.info(f"Energy Total: {hoymiles_readings.energy_total} kWh")
    logger.info(f"Energy Today: {hoymiles_readings.energy_daily} kWh")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dtu-host", required=True, help="DTU hostname or IP address.")
    parser.add_argument(
        "--max-power-age",
        type=float,
        default=DTU_MAX_POWER_AGE,
        help="Maximum age in seconds for retaining power after a failed DTU read.",
    )
    parser.add_argument(
        "attr", nargs="?", help="The attribute to retrieve from the DTU reading.")
    parser.add_argument(
        "--server", action="store_true", help="Run the dtuGateway-compatible HTTP server.")
    parser.add_argument("--host", default="0.0.0.0", help="HTTP server bind address.")
    parser.add_argument("--port", type=int, default=80, help="HTTP port and local proxy port.")
    parser.add_argument(
        "--save-interval",
        type=float,
        default=3600,
        help="Seconds between cache-file writes in server mode; use 0 to disable periodic writes.",
    )
    args = parser.parse_args()

    if args.max_power_age < 0:
        parser.error("--max-power-age must not be negative")

    if args.server:
        if args.attr is not None:
            parser.error("attr cannot be used with --server")
        if args.save_interval < 0:
            parser.error("--save-interval must not be negative")
        run_server(
            args.host, args.port, args.save_interval, args.dtu_host,
            max_power_age=args.max_power_age)
    else:
        if args.attr is None:
            parser.error("attr is required unless --server is used")
        get_dtu_reading(
            args.attr, server_port=args.port, dtu_host=args.dtu_host,
            max_power_age=args.max_power_age)
