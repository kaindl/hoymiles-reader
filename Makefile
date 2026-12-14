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

.PHONY: deb clean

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
		"$(PACKAGE_ROOT)/usr/share/doc/$(PACKAGE)"
	$(PYTHON) -m pip wheel --wheel-dir "$(WHEEL_DIR)" .
	chmod 0644 "$(WHEEL_DIR)"/*.whl
	install -m 0644 src/hoymiles-reader.py \
		src/hoymiles_reader_config.py "$(PACKAGE_ROOT)/opt/$(PACKAGE)/src/"
	install -m 0755 debian/hoymiles-reader "$(PACKAGE_ROOT)/usr/bin/$(PACKAGE)"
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

clean:
	rm -rf "$(BUILD_DIR)"
