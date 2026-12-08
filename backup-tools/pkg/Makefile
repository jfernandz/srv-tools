# backup-tools: sudo make install setup (from this directory)
TOOL     := backup-tools
SCRIPTS  := backup.sh backup-units-generator.sh backup-fetcher.sh
UNITS    := backup@.service
EXAMPLES := backup-config.example.yaml
MANPAGES := backup-tools.7.adoc
# edit it, then run backup-units-generator.sh to create the timers
CONFIGS   = backup-config.example.yaml:$(CONFIG_DIR)/config.yaml:0644

include ../../mk/common.mk

CONFIG_DIR := $(SYSCONFDIR)/backup-tools

# CONFIGS (/etc/backup-tools/config.yaml) are created by common.mk's setup
setup:
	$(daemon_reload)
