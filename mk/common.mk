# Shared rules for the srv-tools Makefiles (<tool>/pkg/Makefile).
#
# A tool's Makefile lists its files (all under <tool>/src) and includes this
# file:
#
#   TOOL        := health-tools                     # the tool's directory name
#   SCRIPTS     := rpi-temp-monitor.sh              # -> $(BINDIR), 0755, @BINDIR@ and
#                                                   #    @PKGDATADIR@ filled in; a script in a
#                                                   #    subdirectory (bin/foo) installs as foo
#   UNITS       := rpi-temp-monitor.service ...     # -> $(UNITDIR), the same filled in
#   PKGDATA     := mylib/__init__.py ...            # -> $(PKGDATADIR)/<same path>, 0644
#                                                   #    (code and assets the scripts load)
#   MAIN_UNIT   := rpi-temp-monitor.timer           # for enable/disable/start/stop/restart
#   EXAMPLES    := rpi-temp-monitor.env.example     # -> $(DOCDIR)/examples
#   MANPAGES    := <name>.<section>.adoc            # built with asciidoctor
#   COMPLETIONS := <cmd>.bash-completion            # -> $(COMPLETIONDIR)/<cmd>
#   SYSUSERS    := <name>.sysusers                  # -> $(SYSUSERSDIR)/<name>.conf
#   TMPFILES    := <name>.tmpfiles                  # -> $(TMPFILESDIR)/<name>.conf
#   CONFIGS     := <name>.env.example:$(ENV_DIR)/<name>.env:0600
#                  # settings created from an example: <example>:<path>:<mode>
#   include ../../mk/common.mk
#
# then adds its own `setup` recipe for anything else local to the machine
# (drop-ins, dependencies) and any other tool-specific targets.
#
# CONFIGS are the settings files (env files, configs) a tool needs. By hand,
# `make setup` creates the missing ones and never touches an existing one. A
# package installs them with `make install-configs` and lists them in its
# backup=() with `make print-backup`, so pacman keeps them once edited and
# nothing is left for `make setup` on Arch.
#
# `make install` only copies files and honours DESTDIR and PREFIX, so the Arch
# PKGBUILDs use it too (make DESTDIR="$pkgdir" PREFIX=/usr install). The
# default PREFIX=/usr/local is for installing by hand (Debian, the Pi).

SRC_DIR  := ../src
ROOT_DIR := ../..

PREFIX        ?= /usr/local
BINDIR        ?= $(PREFIX)/bin
DATADIR       ?= $(PREFIX)/share
MANDIR        ?= $(DATADIR)/man
DOCDIR        ?= $(DATADIR)/doc/$(TOOL)
PKGDATADIR    ?= $(DATADIR)/$(TOOL)
COMPLETIONDIR ?= $(DATADIR)/bash-completion/completions
SYSCONFDIR    ?= /etc
ENV_DIR       ?= $(SYSCONFDIR)/default
# systemd only reads vendor units, sysusers.d and tmpfiles.d from /usr/lib,
# never from /usr/local/lib: a /usr/local install puts them under /etc
ifeq ($(PREFIX),/usr)
SYSTEMD_BASE  ?= /usr/lib
else
SYSTEMD_BASE  ?= $(SYSCONFDIR)
endif
UNITDIR       ?= $(SYSTEMD_BASE)/systemd/system
SYSUSERSDIR   ?= $(SYSTEMD_BASE)/sysusers.d
TMPFILESDIR   ?= $(SYSTEMD_BASE)/tmpfiles.d

BUILDDIR ?= build
VERSION  ?= $(shell $(ROOT_DIR)/mk/git-version.sh .. 2>/dev/null || echo unknown)

# man pages need asciidoctor; without it they are skipped, not fatal (the
# PKGBUILDs list it in makedepends)
HAVE_ASCIIDOCTOR := $(shell command -v asciidoctor 2>/dev/null)
ifneq ($(HAVE_ASCIIDOCTOR),)
MAN_GZ := $(patsubst %.adoc,$(BUILDDIR)/%.gz,$(MANPAGES))
endif
BUILT_UNITS   := $(addprefix $(BUILDDIR)/units/,$(UNITS))
BUILT_SCRIPTS := $(addprefix $(BUILDDIR)/bin/,$(SCRIPTS))

.PHONY: all build install uninstall reload setup setup-configs install-configs print-backup
.DEFAULT_GOAL := all

all: build
build: $(BUILT_UNITS) $(BUILT_SCRIPTS) $(MAN_GZ)

SUBST = sed -e 's|@BINDIR@|$(BINDIR)|g' -e 's|@PKGDATADIR@|$(PKGDATADIR)|g' -e 's|@VERSION@|$(VERSION)|g'

# Rewritten only when VERSION changes, so scripts that say @VERSION@ are
# built again for a new version even when their source did not change.
VERSION_STAMP := $(BUILDDIR)/.version
$(VERSION_STAMP): FORCE
	@mkdir -p $(@D); echo '$(VERSION)' | cmp -s - $@ || echo '$(VERSION)' > $@
.PHONY: FORCE
FORCE:

$(BUILDDIR)/units/%: $(SRC_DIR)/%
	@mkdir -p $(@D)
	$(SUBST) $< > $@

$(BUILDDIR)/bin/%: $(SRC_DIR)/% $(VERSION_STAMP)
	@mkdir -p $(@D)
	$(SUBST) $< > $@

$(BUILDDIR)/%.gz: $(SRC_DIR)/%.adoc
	@mkdir -p $(@D)
	asciidoctor -b manpage -a "mansource=$(TOOL) $(VERSION)" -o $(BUILDDIR)/$* $<
	gzip -nf -9 $(BUILDDIR)/$*

# Installed paths, for install and uninstall alike.
inst_scripts     = $(addprefix $(DESTDIR)$(BINDIR)/,$(notdir $(SCRIPTS)))
inst_units       = $(addprefix $(DESTDIR)$(UNITDIR)/,$(UNITS))
inst_examples    = $(addprefix $(DESTDIR)$(DOCDIR)/examples/,$(EXAMPLES))
inst_man         = $(foreach m,$(MANPAGES:.adoc=),$(DESTDIR)$(MANDIR)/man$(subst .,,$(suffix $(m)))/$(m).gz)
inst_completions = $(addprefix $(DESTDIR)$(COMPLETIONDIR)/,$(COMPLETIONS:.bash-completion=))
inst_sysusers    = $(addprefix $(DESTDIR)$(SYSUSERSDIR)/,$(SYSUSERS:.sysusers=.conf))
inst_tmpfiles    = $(addprefix $(DESTDIR)$(TMPFILESDIR)/,$(TMPFILES:.tmpfiles=.conf))

install: build
	@set -e; \
	for f in $(SCRIPTS); do install -Dvm 0755 "$(BUILDDIR)/bin/$$f" "$(DESTDIR)$(BINDIR)/$${f##*/}"; done; \
	for f in $(PKGDATA); do install -Dvm 0644 "$(SRC_DIR)/$$f" "$(DESTDIR)$(PKGDATADIR)/$$f"; done; \
	for f in $(UNITS); do install -Dvm 0644 "$(BUILDDIR)/units/$$f" "$(DESTDIR)$(UNITDIR)/$$f"; done; \
	for f in $(EXAMPLES); do install -Dvm 0644 "$(SRC_DIR)/$$f" "$(DESTDIR)$(DOCDIR)/examples/$$f"; done; \
	for f in $(COMPLETIONS); do install -Dvm 0644 "$(SRC_DIR)/$$f" "$(DESTDIR)$(COMPLETIONDIR)/$${f%.bash-completion}"; done; \
	for f in $(SYSUSERS); do install -Dvm 0644 "$(SRC_DIR)/$$f" "$(DESTDIR)$(SYSUSERSDIR)/$${f%.sysusers}.conf"; done; \
	for f in $(TMPFILES); do install -Dvm 0644 "$(SRC_DIR)/$$f" "$(DESTDIR)$(TMPFILESDIR)/$${f%.tmpfiles}.conf"; done
ifneq ($(MANPAGES),)
ifneq ($(HAVE_ASCIIDOCTOR),)
	@set -e; \
	for f in $(MANPAGES:.adoc=); do \
		install -Dvm 0644 "$(BUILDDIR)/$$f.gz" "$(DESTDIR)$(MANDIR)/man$${f##*.}/$$f.gz"; \
	done
else
	@echo "asciidoctor not found: man pages not installed ($(MANPAGES))" >&2
endif
endif

# Removes what install copied. Local configuration (env files, drop-ins written
# by setup, the config under /etc) is left alone unless the tool says otherwise.
uninstall:
	rm -f $(inst_scripts) $(inst_units) $(inst_examples) $(inst_man) \
		$(inst_completions) $(inst_sysusers) $(inst_tmpfiles)
	-rmdir "$(DESTDIR)$(DOCDIR)/examples" "$(DESTDIR)$(DOCDIR)" 2>/dev/null
ifneq ($(PKGDATA),)
	rm -rf "$(DESTDIR)$(PKGDATADIR)"
endif

reload:
	systemctl daemon-reload

# enable, start and restart reload first, so a freshly installed unit is used
ifneq ($(MAIN_UNIT),)
.PHONY: enable disable start stop restart
enable: reload
	systemctl enable --now $(MAIN_UNIT)
disable:
	systemctl disable --now $(MAIN_UNIT)
start: reload
	systemctl start $(MAIN_UNIT)
stop:
	systemctl stop $(MAIN_UNIT)
restart: reload
	systemctl restart $(MAIN_UNIT)
endif

# setup steps write to the live system; under DESTDIR (testing) they skip
# systemctl
define daemon_reload
	@if [ -z "$(DESTDIR)" ]; then echo "systemctl daemon-reload"; systemctl daemon-reload; fi
endef

# Settings files (CONFIGS, <example>:<path>:<mode>). setup creates them first,
# before the tool's own setup recipe (which may read them), and only when
# missing: local settings and secrets are never overwritten.
# $(1): what to do with an existing file (skip or overwrite)
define configs_loop
	@set -e; for c in $(CONFIGS); do \
		src=$${c%%:*}; rest=$${c#*:}; dest=$${rest%:*}; mode=$${rest##*:}; \
		if [ "$(1)" = skip ] && [ -e "$(DESTDIR)$$dest" ]; then echo "kept existing $(DESTDIR)$$dest"; \
		else install -Dvm "$$mode" "$(SRC_DIR)/$$src" "$(DESTDIR)$$dest"; fi; \
	done
endef

setup: setup-configs
setup-configs:
	$(call configs_loop,skip)

# for packages: always into DESTDIR (the package manager protects edited ones)
install-configs:
	$(call configs_loop,overwrite)

# the CONFIGS paths without the leading slash, for a PKGBUILD's backup=()
print-backup:
	@for c in $(CONFIGS); do rest=$${c#*:}; dest=$${rest%:*}; echo "$${dest#/}"; done

clean:
	rm -rf $(BUILDDIR)
.PHONY: clean
