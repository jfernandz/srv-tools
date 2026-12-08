# sec-tools: sudo make install setup (from this directory)
TOOL      := sec-tools
SCRIPTS   := bin/sshledger
PKGDATA    = $(patsubst $(SRC_DIR)/%,%,$(wildcard $(SRC_DIR)/sshledger/*.py))
UNITS     := sshledger-import.service sshledger-import.timer \
             sshledger-geoip.service sshledger-geoip.timer \
             sshledger-abuseipdb.service sshledger-abuseipdb.timer
# the history; reporting to AbuseIPDB (sshledger-abuseipdb.timer) is enabled apart
MAIN_UNIT := sshledger-import.timer sshledger-geoip.timer
EXAMPLES  := sshledger-abuseipdb.env.example
SYSUSERS  := sshledger.sysusers

include ../../mk/common.mk

ENV_DEST := $(ENV_DIR)/sshledger-abuseipdb.env

.PHONY: deps uninstall-note run

# python3 (with sqlite3), journalctl and the maxminddb module (geolocation)
deps:
	@command -v python3 >/dev/null 2>&1 || { echo "python3 is missing" >&2; exit 1; }
	@python3 -c 'import sqlite3' || { echo "python3 has no sqlite3 module" >&2; exit 1; }
	@if ! python3 -c 'import maxminddb' 2>/dev/null; then \
		if command -v apt-get >/dev/null 2>&1; then echo "apt-get install -y python3-maxminddb"; apt-get install -y python3-maxminddb; \
		else echo "python module maxminddb missing: IPs will not be located" >&2; fi; \
	fi

# The sshledger user (pacman's hook already creates it on Arch) and the env
# file with the AbuseIPDB key: 0600, never overwritten, starts as a dry run
# (ABUSEIPDB_SEND=no). No timer is enabled here.
setup: deps
ifeq ($(DESTDIR),)
	systemd-sysusers sshledger.conf
endif
	$(call env_file,sshledger-abuseipdb.env.example,$(ENV_DEST),0600)
	$(daemon_reload)

uninstall: uninstall-note
uninstall-note:
	@echo "Kept $(ENV_DEST) (contains the AbuseIPDB key), the database in /var/lib/sshledger,"
	@echo "/var/cache/sshledger and the sshledger user; remove them by hand if no longer needed."

# Run the report once now and show its output.
run: reload
	systemctl start sshledger-abuseipdb.service
	journalctl -u sshledger-abuseipdb.service -n 20 --no-pager -o cat
