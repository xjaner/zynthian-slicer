# Zynthian Slicer LV2 plugin
#
#   make                 Build slicer.lv2/slicer.so
#   make test            Build and run the tests (needs Python 3 with numpy + soundfile)
#   make install         Copy the complete bundle (plugin, widget, help) to $(LV2DIR)
#   make dist            Package the bundle as dist/slicer-lv2-$(ARCH).tar.gz
#
# Dependencies: lv2, libsndfile, libsamplerate (development packages).
# Without pkg-config, pass DEPS_CFLAGS / DEPS_LIBS by hand.

CC ?= cc
PKG_CONFIG ?= pkg-config
OPT ?= -O2
# Pass WERROR=-Werror to treat warnings as errors (used for development)
WERROR ?=

PKGS = lv2 sndfile samplerate
DEPS_CFLAGS ?= $(shell $(PKG_CONFIG) --cflags $(PKGS) 2>/dev/null)
DEPS_LIBS ?= $(shell $(PKG_CONFIG) --libs sndfile samplerate 2>/dev/null || echo -lsndfile -lsamplerate)

# No FP contraction: the transient detector must match the Python reference
# bit-for-bit (tests/compare.py), and fused multiply-adds change the rounding
# of the smoothed flux enough to flip borderline onsets at threshold 0.
CFLAGS += $(OPT) -std=gnu11 -fPIC -fvisibility=hidden -ffp-contract=off -Wall -Wextra $(WERROR) -Wno-unused-parameter $(DEPS_CFLAGS)
LDLIBS += $(DEPS_LIBS) -lm

BUNDLE = slicer.lv2
SOURCES = src/plugin.c src/dsp.c src/model.c src/sample.c src/export.c
HEADERS = $(wildcard src/*.h)
# The bundle's data files: the widget and its help page travel inside it
BUNDLE_DATA = $(BUNDLE)/manifest.ttl $(BUNDLE)/slicer.ttl \
              $(BUNDLE)/zynthian_widget_slicer.py $(BUNDLE)/zynthian_widget_slicer.html

LV2DIR ?= $(HOME)/.lv2
# Architecture name used in the release assets of zynthian plugin packages
ARCH ?= $(shell uname -m | sed 's/aarch64/arm64/')

ifeq ($(shell uname -s),Darwin)
SHARED = -dynamiclib -undefined dynamic_lookup
else
SHARED = -shared -Wl,--no-undefined
endif

all: $(BUNDLE)/slicer.so

$(BUNDLE)/slicer.so: $(SOURCES) $(HEADERS)
	$(CC) $(CFLAGS) $(SHARED) -o $@ $(SOURCES) $(LDFLAGS) $(LDLIBS)

build/test_model: tests/test_model.c src/model.c src/sample.c src/export.c src/dsp.c $(HEADERS)
	@mkdir -p build
	$(CC) $(CFLAGS) -Isrc -o $@ tests/test_model.c src/model.c src/sample.c src/export.c src/dsp.c $(LDFLAGS) $(LDLIBS)

build/test_host: tests/test_host.c
	@mkdir -p build
	$(CC) $(CFLAGS) -Isrc -o $@ tests/test_host.c $(LDFLAGS) -ldl -lpthread -lm

test: all build/test_model build/test_host
	tests/run_tests.sh

install: all
	install -d $(DESTDIR)$(LV2DIR)/$(BUNDLE)
	install -m 644 $(BUNDLE_DATA) $(DESTDIR)$(LV2DIR)/$(BUNDLE)/
	install -m 755 $(BUNDLE)/slicer.so $(DESTDIR)$(LV2DIR)/$(BUNDLE)/

dist: all
	rm -rf dist
	install -d dist/$(BUNDLE)
	install -m 644 $(BUNDLE_DATA) dist/$(BUNDLE)/
	install -m 755 $(BUNDLE)/slicer.so dist/$(BUNDLE)/
	tar -czf dist/slicer-lv2-$(ARCH).tar.gz -C dist $(BUNDLE)

check: dist
	tests/check_bundle.sh dist/slicer-lv2-$(ARCH).tar.gz

clean:
	rm -rf build dist $(BUNDLE)/slicer.so

.PHONY: all test install dist check clean
