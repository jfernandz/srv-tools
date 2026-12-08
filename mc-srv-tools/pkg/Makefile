# mc-srv-tools: sudo make install setup (from this directory)
TOOL        := mc-srv-tools
SCRIPTS     := mc-tmux-start.sh mc-tmux-stop.sh mcctl
UNITS       := mc@.service
EXAMPLES    := mc-common.env.example mc-instance.env.example mc-stop-warn.commands.example
MANPAGES    := mc-srv-tools.7.adoc
COMPLETIONS := mcctl.bash-completion
SYSUSERS    := mc-srv-tools.sysusers
TMPFILES    := mc-srv-tools.tmpfiles

include ../../mk/common.mk

# Creates the mc user and /var/lib/mc (pacman's hooks already do it on Arch)
# and the directory for the instance env files (mcctl create writes them).
# Given a bare file name, systemd looks for it in /etc and /usr/lib alike.
setup:
ifeq ($(DESTDIR),)
	systemd-sysusers mc-srv-tools.conf
	systemd-tmpfiles --create mc-srv-tools.conf
endif
	install -d "$(DESTDIR)$(ENV_DIR)/mc"
	$(daemon_reload)
