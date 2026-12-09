# sec-tools: sudo make install setup (from this directory)
TOOL      := sec-tools
SCRIPTS   := bin/sshledger
PKGDATA    = $(patsubst $(SRC_DIR)/%,%,$(wildcard $(SRC_DIR)/sshledger/*.py $(SRC_DIR)/sshledger/assets/*))
UNITS     := sshledger-import.service sshledger-import.timer \
             sshledger-geoip.service sshledger-geoip.timer \
             sshledger-abuseipdb.service sshledger-abuseipdb.timer \
             sshledger-digest.service sshledger-digest.timer \
             sshledger-web.socket sshledger-web.service
# the history and the web pages; reporting to AbuseIPDB
# (sshledger-abuseipdb.timer) and the Telegram digest (sshledger-digest.timer)
# are enabled apart, once their env files have the keys
MAIN_UNIT := sshledger-import.timer sshledger-geoip.timer sshledger-web.socket
EXAMPLES  := sshledger-abuseipdb.env.example sshledger-digest.env.example sshledger-keys.example
# the AbuseIPDB key goes in it: 0600; starts as a dry run (ABUSEIPDB_SEND=no).
# digest: the Telegram bot token, 0600.
# keys: names for the SSH keys on the Logins page (no secrets: 0644)
CONFIGS    = sshledger-abuseipdb.env.example:$(ENV_DIR)/sshledger-abuseipdb.env:0600 \
             sshledger-digest.env.example:$(ENV_DIR)/sshledger-digest.env:0600 \
             sshledger-keys.example:$(SYSCONFDIR)/sshledger/keys:0644
SYSUSERS  := sshledger.sysusers

include ../../mk/common.mk

ENV_DEST := $(ENV_DIR)/sshledger-abuseipdb.env

.PHONY: deps uninstall-note run run-digest

# python3 (with sqlite3), journalctl and the maxminddb module (geolocation)
deps:
	@command -v python3 >/dev/null 2>&1 || { echo "python3 is missing" >&2; exit 1; }
	@python3 -c 'import sqlite3' || { echo "python3 has no sqlite3 module" >&2; exit 1; }
	@if ! python3 -c 'import maxminddb' 2>/dev/null; then \
		if command -v apt-get >/dev/null 2>&1; then echo "apt-get install -y python3-maxminddb"; apt-get install -y python3-maxminddb; \
		else echo "python module maxminddb missing: IPs will not be located" >&2; fi; \
	fi

# The sshledger user (pacman's hook already creates it on Arch); the env file
# comes from CONFIGS. No timer is enabled here.
setup: deps
ifeq ($(DESTDIR),)
	systemd-sysusers sshledger.conf
endif
	$(daemon_reload)

uninstall: uninstall-note
uninstall-note:
	@echo "Kept $(ENV_DEST) (contains the AbuseIPDB key), $(ENV_DIR)/sshledger-digest.env"
	@echo "(the Telegram token), the database in /var/lib/sshledger,"
	@echo "/var/cache/sshledger and the sshledger user; remove them by hand if no longer needed."

# Run the report once now and show its output.
run: reload
	systemctl start sshledger-abuseipdb.service
	journalctl -u sshledger-abuseipdb.service -n 20 --no-pager -o cat

# Send the digest of yesterday now and show its output.
run-digest: reload
	systemctl start sshledger-digest.service
	journalctl -u sshledger-digest.service -n 20 --no-pager -o cat
