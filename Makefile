PACKAGE := hoymiles-reader
PYTHON ?= python3
MAINTAINER ?=
ARCH ?= $(shell dpkg --print-architecture)
VERSION := $(shell $(PYTHON) -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
PYTHON_MINOR := $(shell $(PYTHON) -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')

BUILD_DIR := build/deb
PACKAGE_ROOT := $(BUILD_DIR)/root
WHEEL_DIR := $(PACKAGE_ROOT)/usr/share/$(PACKAGE)/wheelhouse
OUTPUT := $(BUILD_DIR)/$(PACKAGE)_$(VERSION)_$(ARCH).deb
INSTALL_ROOT := /opt/$(PACKAGE)
ifeq ($(shell id -u),0)
SUDO :=
else
SUDO ?= sudo
endif

.PHONY: deb clean install-systemd

deb:
	@command -v dpkg-deb >/dev/null || { echo "dpkg-deb is required" >&2; exit 1; }
	@test -n "$(VERSION)" || { echo "Could not read project version" >&2; exit 1; }
	@test -n "$(PYTHON_MINOR)" || { echo "Could not determine Python version" >&2; exit 1; }
	@test -n "$(MAINTAINER)" || { echo 'Set MAINTAINER, e.g. make deb MAINTAINER="Name <email>"' >&2; exit 1; }
	rm -rf "$(BUILD_DIR)"
	install -d -m 0755 "$(WHEEL_DIR)" "$(PACKAGE_ROOT)/DEBIAN" \
		"$(PACKAGE_ROOT)/opt/$(PACKAGE)/src" \
		"$(PACKAGE_ROOT)/opt/$(PACKAGE)/data" \
		"$(PACKAGE_ROOT)/usr/bin" \
		"$(PACKAGE_ROOT)/lib/systemd/system" \
		"$(PACKAGE_ROOT)/usr/share/doc/$(PACKAGE)"
	$(PYTHON) -m pip wheel --wheel-dir "$(WHEEL_DIR)" .
	chmod 0644 "$(WHEEL_DIR)"/*.whl
	install -m 0644 src/hoymiles-reader.py \
		src/hoymiles_reader_config.py "$(PACKAGE_ROOT)/opt/$(PACKAGE)/src/"
	install -m 0755 debian/hoymiles-reader "$(PACKAGE_ROOT)/usr/bin/$(PACKAGE)"
	install -m 0644 debian/hoymiles-reader.service \
		"$(PACKAGE_ROOT)/lib/systemd/system/"
	install -m 0644 hoymiles-reader.example.ini \
		"$(PACKAGE_ROOT)/usr/share/doc/$(PACKAGE)/"
	printf '%s\n' \
		"Package: $(PACKAGE)" \
		"Version: $(VERSION)" \
		"Section: utils" \
		"Priority: optional" \
		"Architecture: $(ARCH)" \
		"Maintainer: $(MAINTAINER)" \
		"Depends: python$(PYTHON_MINOR), python$(PYTHON_MINOR)-venv" \
		"Description: Hoymiles DTU reader and dtuGateway-compatible HTTP server" \
		> "$(PACKAGE_ROOT)/DEBIAN/control"
	sed 's/@PYTHON_MINOR@/$(PYTHON_MINOR)/g' debian/postinst \
		> "$(PACKAGE_ROOT)/DEBIAN/postinst"
	install -m 0755 debian/postrm "$(PACKAGE_ROOT)/DEBIAN/postrm"
	chmod 0755 "$(PACKAGE_ROOT)/DEBIAN/postinst"
	find "$(PACKAGE_ROOT)" -type d -exec chmod 0755 {} +
	dpkg-deb --build --root-owner-group "$(PACKAGE_ROOT)" "$(OUTPUT)"

install-systemd:
	@if [ "$$(id -u)" -ne 0 ] && ! command -v "$(SUDO)" >/dev/null 2>&1; then \
		echo "sudo is required when running as a non-root user" >&2; \
		exit 1; \
	fi
	@command -v systemctl >/dev/null || { echo "systemd is required" >&2; exit 1; }
	$(SUDO) install -d -m 0755 "$(INSTALL_ROOT)/src" "$(INSTALL_ROOT)/data"
	@if [ "$(CURDIR)" != "$(INSTALL_ROOT)" ]; then \
		$(SUDO) install -m 0644 src/hoymiles-reader.py \
			src/hoymiles_reader_config.py "$(INSTALL_ROOT)/src/"; \
	fi
	@if [ ! -x "$(INSTALL_ROOT)/venv/bin/python" ]; then \
		$(SUDO) "$(PYTHON)" -m venv "$(INSTALL_ROOT)/venv"; \
	fi
	$(SUDO) "$(INSTALL_ROOT)/venv/bin/python" -m pip install \
		--disable-pip-version-check --upgrade --editable "$(CURDIR)"
	@if [ ! -e /etc/$(PACKAGE).ini ]; then \
		$(SUDO) install -m 0644 hoymiles-reader.example.ini /etc/$(PACKAGE).ini; \
	fi
	$(SUDO) install -m 0644 debian/$(PACKAGE).service \
		/lib/systemd/system/$(PACKAGE).service
	$(SUDO) systemctl daemon-reload

clean:
	rm -rf "$(BUILD_DIR)"
