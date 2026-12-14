# Hoymiles Reader

Bietet die für evcc (https://github.com/evcc-io/evcc) relevanten Infos aus einem Hoymiles-Wechselrichter mit integriertem WLAN in der Struktur von dtuGateway (https://github.com/ohAnd/dtuGateway) an, ohne dass dafür eine zusätzliche Hardware benötigt wird. hoymiles-reader ist darauf ausgelegt auf dem gleichen Rechner zu laufen, wie evcc selbst. Zur Einrichtung kann dann die bereits in evcc enthaltene Integration für das DTU Gateway genutzt werden (https://docs.evcc.io/de/meters/hoymiles-hms-series-with-integrated-wifi-via-dtu-gateway/)

Zum Lesen der Werte wird die Library hoymiles-wifi (https://github.com/suaveolent/hoymiles-wifi) genutzt. Die Liste der getesteten Wechselrichter kann im dortigen Readme eingesehen werden.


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

## Debian-Paket erstellen

Mit `make deb` wird ein architektur- und Python-minorversionsspezifisches
`.deb` unter `build/deb/` erstellt. Die Python-Abhängigkeiten werden beim
Paketbau gebündelt und bei der Installation ohne Netzwerkzugriff in einer
privaten venv installiert. Dafür benötigt der Build-Rechner `dpkg-deb`,
`python3`, `pip` und Netzwerkzugriff auf den Python-Paketindex. Das Zielsystem
benötigt dieselbe Python-Minorversion wie der Build-Rechner.

```sh
make deb MAINTAINER="Name <adresse@example.org>"
sudo dpkg -i build/deb/hoymiles-reader_*.deb
sudo cp /usr/share/doc/hoymiles-reader/hoymiles-reader.example.ini \
    /etc/hoymiles-reader.ini
```

Die Beispielkonfiguration muss vor dem Start angepasst werden.
Das installierte Paket enthält einen systemd-Service. Nach dem Anpassen der
Konfiguration kann der Server aktiviert und gestartet werden:

```sh
sudo systemctl enable --now hoymiles-reader.service
sudo systemctl status hoymiles-reader.service
```

To install directly from the source tree without building a Debian package:

```sh
make install-systemd
```

The target preserves an existing `/etc/hoymiles-reader.ini` and
`/opt/hoymiles-reader/venv`. If the checkout is already at
`/opt/hoymiles-reader`, it installs the checkout as an editable package and
does not overwrite the source files.

## Lizenz

Dieses Projekt steht unter der MIT-Lizenz. Siehe [LICENSE](./LICENSE).
