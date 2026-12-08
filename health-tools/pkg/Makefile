# health-tools: sudo make install setup enable (from this directory)
TOOL      := health-tools
SCRIPTS   := rpi-temp-monitor.sh
UNITS     := rpi-temp-monitor.service rpi-temp-monitor.timer
MAIN_UNIT := rpi-temp-monitor.timer
EXAMPLES  := rpi-temp-monitor.env.example
# the Telegram token goes in it: 0600
CONFIGS    = rpi-temp-monitor.env.example:$(ENV_DIR)/rpi-temp-monitor.env:0600

include ../../mk/common.mk

ENV_DEST := $(ENV_DIR)/rpi-temp-monitor.env

# CONFIGS (the env file) are created by common.mk's setup
setup:
	$(daemon_reload)

uninstall: uninstall-note
uninstall-note:
	@echo "Kept $(ENV_DEST) (contains the Telegram token); remove it by hand if no longer needed."

# Run one check now and show its output.
run:
	systemctl start rpi-temp-monitor.service
	journalctl -u rpi-temp-monitor.service -n 5 --no-pager

.PHONY: uninstall-note run
