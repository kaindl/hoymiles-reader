import configparser
from dataclasses import dataclass
import logging
import math
from pathlib import Path


CONFIG_FILENAME = "hoymiles-reader.ini"
DEFAULT_DTU_TIMEOUT = 5.0
DEFAULT_MAX_POWER_AGE = 120.0
DEFAULT_LOG_LEVEL = logging.WARNING
LOG_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


@dataclass(frozen=True)
class ReaderConfig:
    dtu_host: str
    dtu_timeout: float
    server_host: str
    server_port: int
    save_interval: float
    max_power_age: float
    log_level: int


def config_search_paths(system_dir=None, home_dir=None, project_dir=None):
    if system_dir is None:
        system_dir = Path("/etc")
    if home_dir is None:
        home_dir = Path.home()
    if project_dir is None:
        project_dir = Path(__file__).resolve().parent.parent

    return (
        Path(system_dir) / CONFIG_FILENAME,
        Path(home_dir) / CONFIG_FILENAME,
        Path(project_dir) / CONFIG_FILENAME,
    )


def find_config_file(search_paths=None):
    if search_paths is None:
        search_paths = config_search_paths()

    for path in search_paths:
        if path.is_file():
            return path

    searched_paths = ", ".join(str(path) for path in search_paths)
    raise FileNotFoundError(
        f"No {CONFIG_FILENAME} found. Searched: {searched_paths}")


def load_config(path):
    parser = configparser.ConfigParser()
    with path.open(encoding="utf-8") as config_file:
        parser.read_file(config_file)

    dtu_host = parser.get("dtu", "host").strip()
    if not dtu_host:
        raise ValueError("[dtu] host must not be empty")

    log_level_name = parser.get(
        "logging", "level", fallback="WARNING").strip().upper()
    if log_level_name not in LOG_LEVELS:
        choices = ", ".join(LOG_LEVELS)
        raise ValueError(f"[logging] level must be one of: {choices}")

    dtu_timeout = parser.getfloat(
        "dtu", "timeout", fallback=DEFAULT_DTU_TIMEOUT)
    config = ReaderConfig(
        dtu_host=dtu_host,
        dtu_timeout=dtu_timeout,
        server_host=parser.get("server", "host", fallback="0.0.0.0"),
        server_port=parser.getint("server", "port", fallback=80),
        save_interval=parser.getfloat(
            "server", "save_interval", fallback=3600),
        max_power_age=parser.getfloat(
            "power", "max_age", fallback=DEFAULT_MAX_POWER_AGE),
        log_level=LOG_LEVELS[log_level_name],
    )
    if not 1 <= config.server_port <= 65535:
        raise ValueError("[server] port must be between 1 and 65535")
    if not math.isfinite(config.dtu_timeout) or config.dtu_timeout <= 0:
        raise ValueError("[dtu] timeout must be finite and greater than zero")
    if not math.isfinite(config.save_interval) or config.save_interval < 0:
        raise ValueError("[server] save_interval must be finite and non-negative")
    if not math.isfinite(config.max_power_age) or config.max_power_age < 0:
        raise ValueError("[power] max_age must be finite and non-negative")
    return config
