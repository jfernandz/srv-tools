# p2p-tools: sudo make install setup enable (from this directory)
TOOL      := p2p-tools
SCRIPTS   := proton-p2p-port-sync.sh
UNITS     := proton-p2p-port-sync.service
MAIN_UNIT := proton-p2p-port-sync.service
EXAMPLES  := proton-p2p-port-sync.env.example
CONFIGS    = proton-p2p-port-sync.env.example:$(ENV_DIR)/proton-p2p-port-sync.env:0644

include ../../mk/common.mk

SERVICE_NAME := proton-p2p-port-sync.service
ENV_DEST     := $(ENV_DIR)/proton-p2p-port-sync.env
# drop-ins are local configuration: always under /etc, whatever PREFIX is
DROPIN_BASE              := $(DESTDIR)$(SYSCONFDIR)/systemd/system
SYNC_OVERRIDE_DIR        := $(DROPIN_BASE)/$(SERVICE_NAME).d
AMULE_OVERRIDE_DIR       := $(DROPIN_BASE)/amule-daemon.service.d
TRANSMISSION_OVERRIDE_DIR := $(DROPIN_BASE)/transmission-daemon.service.d

# commands the script needs; on Debian the package has the same name
DEPS := jq natpmpc

LEGACY_SCRIPT_NAME  := proton-amule-port-sync.sh
LEGACY_SERVICE_NAME := proton-amule-port-sync.service
LEGACY_ENV_NAME     := proton-amule-port-sync.env

.PHONY: deps uninstall-dropins uninstall-legacy

deps:
	@missing=; for c in $(DEPS); do command -v $$c >/dev/null 2>&1 || missing="$$missing $$c"; done; \
	if [ -n "$$missing" ]; then \
		if command -v apt-get >/dev/null 2>&1; then echo "apt-get install -y$$missing"; apt-get install -y $$missing; \
		else echo "missing commands:$$missing (install them first)" >&2; exit 1; fi; \
	fi

# The env file holds the local settings: it is created from the example on
# first setup and never overwritten. AMULE_USER and TRANSMISSION_USER are read
# from it and checked before anything is written, then used for the systemd
# drop-ins (config dirs the service may write, user that transmission-daemon
# runs as). Run setup again after changing them.
setup: deps
	@set -e; . "$(DESTDIR)$(ENV_DEST)"; \
	for var in AMULE_USER TRANSMISSION_USER; do \
		eval "user=\$${$$var:-}"; \
		if [ -z "$$user" ]; then \
			echo "Set $$var in $(DESTDIR)$(ENV_DEST), then run make setup again" >&2; exit 1; \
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
	$(daemon_reload)

# make uninstall also removes the drop-ins written by setup; the env file stays.
uninstall: uninstall-dropins
uninstall-dropins:
	rm -f "$(SYNC_OVERRIDE_DIR)/paths.conf" "$(AMULE_OVERRIDE_DIR)/override.conf" \
		"$(TRANSMISSION_OVERRIDE_DIR)/override.conf"
	-rmdir "$(SYNC_OVERRIDE_DIR)" "$(AMULE_OVERRIDE_DIR)" "$(TRANSMISSION_OVERRIDE_DIR)" 2>/dev/null

# Run uninstall-legacy before setup when migrating from amule-tools. It
# removes the old amule-daemon override so setup can recreate it pointing to
# the new service name.
uninstall-legacy:
	-systemctl disable --now $(LEGACY_SERVICE_NAME) 2>/dev/null
	rm -f "$(DESTDIR)/usr/local/bin/$(LEGACY_SCRIPT_NAME)"
	rm -f "$(DROPIN_BASE)/$(LEGACY_SERVICE_NAME)"
	rm -f "$(DESTDIR)$(ENV_DIR)/$(LEGACY_ENV_NAME)"
	rm -f "$(AMULE_OVERRIDE_DIR)/override.conf"
	-rmdir "$(AMULE_OVERRIDE_DIR)" 2>/dev/null
	systemctl daemon-reload
