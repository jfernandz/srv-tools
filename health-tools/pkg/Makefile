SCRIPT_NAME := rpi-temp-monitor.sh
SERVICE_NAME := rpi-temp-monitor.service
TIMER_NAME := rpi-temp-monitor.timer
ENV_NAME := rpi-temp-monitor.env

DESTDIR ?=
BINDIR ?= /usr/local/bin
SYSTEMD_UNIT_DIR ?= /etc/systemd/system
ENV_DIR ?= /etc/default

SRC_DIR := ../src

ENV_DEST := $(DESTDIR)$(ENV_DIR)/$(ENV_NAME)

.PHONY: install uninstall reload enable disable run

install:
	install -d "$(DESTDIR)$(BINDIR)" "$(DESTDIR)$(SYSTEMD_UNIT_DIR)" "$(DESTDIR)$(ENV_DIR)"
	install -m 0755 "$(SRC_DIR)/$(SCRIPT_NAME)" "$(DESTDIR)$(BINDIR)/$(SCRIPT_NAME)"
	install -m 0644 "$(SRC_DIR)/$(SERVICE_NAME)" "$(DESTDIR)$(SYSTEMD_UNIT_DIR)/$(SERVICE_NAME)"
	install -m 0644 "$(SRC_DIR)/$(TIMER_NAME)" "$(DESTDIR)$(SYSTEMD_UNIT_DIR)/$(TIMER_NAME)"
	# The env file holds the Telegram token: 0600, and never overwrite an existing one.
	test -e "$(ENV_DEST)" || install -m 0600 "$(SRC_DIR)/$(ENV_NAME).example" "$(ENV_DEST)"

uninstall:
	rm -f "$(DESTDIR)$(BINDIR)/$(SCRIPT_NAME)"
	rm -f "$(DESTDIR)$(SYSTEMD_UNIT_DIR)/$(SERVICE_NAME)"
	rm -f "$(DESTDIR)$(SYSTEMD_UNIT_DIR)/$(TIMER_NAME)"
	@echo "Kept $(ENV_DEST) (contains the Telegram token); remove it by hand if no longer needed."

reload:
	systemctl daemon-reload

enable: reload
	systemctl enable --now "$(TIMER_NAME)"

disable:
	systemctl disable --now "$(TIMER_NAME)"

# Run one check now and show its output.
run:
	systemctl start "$(SERVICE_NAME)"
	journalctl -u "$(SERVICE_NAME)" -n 5 --no-pager
