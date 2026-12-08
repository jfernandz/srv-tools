# sec-tools: sudo make install setup (from this directory)
TOOL      := sec-tools
SCRIPTS   := locate-attackers.py
UNITS     := abuseipdb-report.service abuseipdb-report.timer
MAIN_UNIT := abuseipdb-report.timer
EXAMPLES  := abuseipdb-report.env.example

include ../../mk/common.mk

ENV_DEST := $(ENV_DIR)/abuseipdb-report.env

.PHONY: deps uninstall-note run

# python3 and journalctl are needed; maxminddb only for the geolocated report
deps:
	@command -v python3 >/dev/null 2>&1 || { echo "python3 is missing" >&2; exit 1; }
	@if ! python3 -c 'import maxminddb' 2>/dev/null; then \
		if command -v apt-get >/dev/null 2>&1; then echo "apt-get install -y python3-maxminddb"; apt-get install -y python3-maxminddb; \
		else echo "python module maxminddb missing (only needed for the geolocated report)" >&2; fi; \
	fi

# The env file holds the AbuseIPDB key: 0600, and never overwritten. It starts
# as a dry run (ABUSEIPDB_SEND=no); the timer is not enabled here.
setup: deps
	$(call env_file,abuseipdb-report.env.example,$(ENV_DEST),0600)
	$(daemon_reload)

uninstall: uninstall-note
uninstall-note:
	@echo "Kept $(ENV_DEST) (contains the AbuseIPDB key) and /var/lib/sec-tools; remove them by hand if no longer needed."

# Run the report once now and show its output.
run: reload
	systemctl start abuseipdb-report.service
	journalctl -u abuseipdb-report.service -n 20 --no-pager -o cat
