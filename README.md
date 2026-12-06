# Hoymiles Reader

## Einrichtung

Voraussetzungen: Python ab 3.12 mit `venv` und `pip`. Im Projektverzeichnis:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
```

## Konfiguration und Start

Die Datei `hoymiles-reader.example.ini` als `hoymiles-reader.ini` kopieren
und mindestens `[dtu] host` anpassen. Gesucht wird die erste vorhandene Datei:
`/etc/hoymiles-reader.ini`, `~/hoymiles-reader.ini`, dann
`hoymiles-reader.ini` im Projektverzeichnis.

```sh
.venv/bin/python src/hoymiles-reader.py
.venv/bin/python src/hoymiles-reader.py power
.venv/bin/python src/hoymiles-reader.py energy_daily
.venv/bin/python src/hoymiles-reader.py energy_total
```

Ohne Argument startet der HTTP-Server; die drei Argumente lesen Einzelwerte.
Die Server- und Fallback-Einstellungen stehen in der Beispielkonfiguration.
Der DTU-Lese-Timeout wird unter `[dtu] timeout` in Sekunden festgelegt und
beträgt standardmäßig 5 Sekunden.
Die Logstufe lässt sich unter `[logging] level` konfigurieren (`DEBUG`, `INFO`,
`WARNING`, `ERROR` oder `CRITICAL`); standardmäßig wird `DEBUG` verwendet.
Tests ausführen:

```sh
.venv/bin/python -m unittest discover -s tests -v
```
