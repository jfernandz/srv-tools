# backup-tools: sudo make install setup (from this directory)
TOOL     := backup-tools
SCRIPTS  := backup.sh backup-units-generator.sh backup-fetcher.sh
UNITS    := backup@.service
EXAMPLES := backup-config.example.yaml
MANPAGES := backup-tools.7.adoc

include ../../mk/common.mk

CONFIG_DIR := $(SYSCONFDIR)/backup-tools

# Creates /etc/backup-tools/config.yaml from the example (never overwritten);
# edit it, then run backup-units-generator.sh to create the timers.
setup:
	install -d "$(DESTDIR)$(CONFIG_DIR)"
	$(call env_file,backup-config.example.yaml,$(CONFIG_DIR)/config.yaml,0644)
	$(daemon_reload)
