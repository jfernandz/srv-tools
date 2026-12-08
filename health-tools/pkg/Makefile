# health-tools: sudo make install setup enable (from this directory)
TOOL      := health-tools
SCRIPTS   := rpi-temp-monitor.sh
UNITS     := rpi-temp-monitor.service rpi-temp-monitor.timer
MAIN_UNIT := rpi-temp-monitor.timer
EXAMPLES  := rpi-temp-monitor.env.example

include ../../mk/common.mk

ENV_DEST := $(ENV_DIR)/rpi-temp-monitor.env

# The env file holds the Telegram token: 0600, and never overwritten.
setup:
	$(call env_file,rpi-temp-monitor.env.example,$(ENV_DEST),0600)
	$(daemon_reload)

uninstall: uninstall-note
uninstall-note:
	@echo "Kept $(ENV_DEST) (contains the Telegram token); remove it by hand if no longer needed."

# Run one check now and show its output.
run:
	systemctl start rpi-temp-monitor.service
	journalctl -u rpi-temp-monitor.service -n 5 --no-pager

.PHONY: uninstall-note run
