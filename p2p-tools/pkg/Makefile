SCRIPT_NAME := proton-p2p-port-sync.sh
SERVICE_NAME := proton-p2p-port-sync.service
ENV_NAME := proton-p2p-port-sync.env

LEGACY_SCRIPT_NAME := proton-amule-port-sync.sh
LEGACY_SERVICE_NAME := proton-amule-port-sync.service
LEGACY_ENV_NAME := proton-amule-port-sync.env

DESTDIR ?=
BINDIR ?= /usr/local/bin
SYSTEMD_UNIT_DIR ?= /etc/systemd/system
ENV_DIR ?= /etc/default

AMULE_OVERRIDE_DIR := $(DESTDIR)$(SYSTEMD_UNIT_DIR)/amule-daemon.service.d
TRANSMISSION_OVERRIDE_DIR := $(DESTDIR)$(SYSTEMD_UNIT_DIR)/transmission-daemon.service.d
SYNC_OVERRIDE_DIR := $(DESTDIR)$(SYSTEMD_UNIT_DIR)/$(SERVICE_NAME).d

SRC_DIR := ../src

SCRIPT_SRC := $(SRC_DIR)/$(SCRIPT_NAME)
SERVICE_SRC := $(SRC_DIR)/$(SERVICE_NAME)
ENV_SRC := $(SRC_DIR)/proton-p2p-port-sync.env.example

SCRIPT_DEST := $(DESTDIR)$(BINDIR)/$(SCRIPT_NAME)
SERVICE_DEST := $(DESTDIR)$(SYSTEMD_UNIT_DIR)/$(SERVICE_NAME)
ENV_DEST := $(DESTDIR)$(ENV_DIR)/$(ENV_NAME)

.PHONY: install uninstall uninstall-legacy reload enable disable start stop restart

# The env file holds the local settings: it is created from the example on
# first install and never overwritten. AMULE_USER and TRANSMISSION_USER are
# read from it and checked before anything else is installed, then used to
# write the systemd drop-ins (config dirs the service may write, user that
# transmission-daemon runs as).
install:
	command -v jq >/dev/null 2>&1 || apt-get install -y jq
	install -d "$(DESTDIR)$(BINDIR)" "$(DESTDIR)$(SYSTEMD_UNIT_DIR)" "$(DESTDIR)$(ENV_DIR)"
	test -e "$(ENV_DEST)" || install -m 0644 "$(ENV_SRC)" "$(ENV_DEST)"
	@set -e; . "$(ENV_DEST)"; \
	for var in AMULE_USER TRANSMISSION_USER; do \
		eval "user=\$${$$var:-}"; \
		if [ -z "$$user" ]; then \
			echo "Set $$var in $(ENV_DEST), then run make install again" >&2; exit 1; \
		fi; \
		getent passwd "$$user" >/dev/null || { echo "$$var=$$user: no such user" >&2; exit 1; }; \
	done; \
	amule_home=$$(getent passwd "$$AMULE_USER" | cut -d: -f6); \
	tr_home=$$(getent passwd "$$TRANSMISSION_USER" | cut -d: -f6); \
	amule_conf=$${AMULE_CONF:-$$amule_home/.aMule/amule.conf}; \
	tr_conf=$${TRANSMISSION_CONF:-$$tr_home/.config/transmission-daemon/settings.json}; \
	install -d "$(SYNC_OVERRIDE_DIR)" "$(AMULE_OVERRIDE_DIR)" "$(TRANSMISSION_OVERRIDE_DIR)"; \
	printf '[Service]\nReadWritePaths=-%s -%s\n' "$${amule_conf%/*}" "$${tr_conf%/*}" \
		> "$(SYNC_OVERRIDE_DIR)/paths.conf"; \
	printf '[Unit]\nAfter=$(SERVICE_NAME)\nWants=$(SERVICE_NAME)\n' \
		> "$(AMULE_OVERRIDE_DIR)/override.conf"; \
	printf '[Unit]\nAfter=$(SERVICE_NAME)\nWants=$(SERVICE_NAME)\n\n[Service]\nUser=%s\nGroup=%s\n' \
		"$$TRANSMISSION_USER" "$$(id -gn "$$TRANSMISSION_USER")" \
		> "$(TRANSMISSION_OVERRIDE_DIR)/override.conf"; \
	echo "Wrote drop-ins for AMULE_USER=$$AMULE_USER TRANSMISSION_USER=$$TRANSMISSION_USER"
	install -m 0755 "$(SCRIPT_SRC)" "$(SCRIPT_DEST)"
	install -m 0644 "$(SERVICE_SRC)" "$(SERVICE_DEST)"

uninstall:
	rm -f "$(SCRIPT_DEST)"
	rm -f "$(SERVICE_DEST)"
	rm -f "$(ENV_DEST)"
	rm -f "$(SYNC_OVERRIDE_DIR)/paths.conf"
	-rmdir "$(SYNC_OVERRIDE_DIR)" 2>/dev/null
	rm -f "$(AMULE_OVERRIDE_DIR)/override.conf"
	-rmdir "$(AMULE_OVERRIDE_DIR)" 2>/dev/null
	rm -f "$(TRANSMISSION_OVERRIDE_DIR)/override.conf"
	-rmdir "$(TRANSMISSION_OVERRIDE_DIR)" 2>/dev/null

# Run uninstall-legacy before install when migrating from amule-tools.
# It removes the old amule-daemon override so install can recreate it
# pointing to the new service name.
uninstall-legacy:
	-systemctl disable --now proton-amule-port-sync.service 2>/dev/null
	rm -f "$(DESTDIR)$(BINDIR)/$(LEGACY_SCRIPT_NAME)"
	rm -f "$(DESTDIR)$(SYSTEMD_UNIT_DIR)/$(LEGACY_SERVICE_NAME)"
	rm -f "$(DESTDIR)$(ENV_DIR)/$(LEGACY_ENV_NAME)"
	rm -f "$(AMULE_OVERRIDE_DIR)/override.conf"
	-rmdir "$(AMULE_OVERRIDE_DIR)" 2>/dev/null
	systemctl daemon-reload

reload:
	systemctl daemon-reload

enable: reload
	systemctl enable --now "$(SERVICE_NAME)"

disable:
	systemctl disable --now "$(SERVICE_NAME)"

start:
	systemctl start "$(SERVICE_NAME)"

stop:
	systemctl stop "$(SERVICE_NAME)"

restart:
	systemctl restart "$(SERVICE_NAME)"
