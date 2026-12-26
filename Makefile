# ==============================================================================
# TensorLang v5.0 & LamaOS v5.0 Cross-Platform Build System
# Works out of the box on Windows & Linux using pure-Python FAT12 builder + NASM
# ==============================================================================

ASM = nasm
QEMU = qemu-system-x86_64

ifeq ($(OS),Windows_NT)
  PYTHON    = python
  AUDIO_DRV ?= dsound
else
  PYTHON    = python3
  AUDIO_DRV ?= pa
endif

BUILD_DIR   = build
BIN_DIR     = $(BUILD_DIR)/bin
ASM_OUT_DIR = $(BUILD_DIR)/asm
OS_IMAGE    = os-image.img
WORKERS    ?= 0
MAX_BUDGET ?= 40

DEBUG ?= 0
ifeq ($(DEBUG), 1)
  DEBUG_FLAG = --debug
else
  DEBUG_FLAG =
endif

FORCE ?= 0
ifeq ($(FORCE), 1)
  FORCE_FLAG = --force
else
  FORCE_FLAG =
endif

AUDIO ?= 1
ifeq ($(AUDIO), 1)
  AUDIO_FLAGS ?= -audiodev $(AUDIO_DRV),id=snd0 -machine pcspk-audiodev=snd0
else
  AUDIO_FLAGS =
endif

.PHONY: all image preserve-build clean run headless budget test test-qemu update docs-check

all: image

# Parallel full build of Bootloader + KERNEL.BIN + SYSUI.BIN + SYSNET.BIN + all Userland Apps
# Packs hierarchical 1.44 MB FAT12 os-image.img (/BIN, /SYS, /ETC, /DOC, /SRC, /HOME) + fsck + budget check
image:
	$(PYTHON) tools/build_lamaos_image.py --output $(OS_IMAGE) --build-dir $(BUILD_DIR) --workers $(WORKERS) --max-used-percent $(MAX_BUDGET) $(DEBUG_FLAG) $(FORCE_FLAG)

# Rebuild image while preserving user-created files inside /HOME and /SRC
preserve-build:
	$(PYTHON) tools/build_lamaos_image.py --output $(OS_IMAGE) --build-dir $(BUILD_DIR) --workers $(WORKERS) --max-used-percent $(MAX_BUDGET) --preserve-user $(DEBUG_FLAG) $(FORCE_FLAG)

# Incremental single-program recompile & injection into /BIN/<PROG>.BIN
ifeq (update,$(firstword $(MAKECMDGOALS)))
  RAW_PROG_NAME := $(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))
  .PHONY: $(RAW_PROG_NAME)
  $(eval $(RAW_PROG_NAME):;@:)
  PROG_NAME := $(basename $(notdir $(subst \,/,$(RAW_PROG_NAME))))
endif

update:
ifndef PROG_NAME
	@echo Error: Specify program name, e.g.: make update shell
	@exit 1
endif
	$(PYTHON) tools/build_lamaos_image.py --output $(OS_IMAGE) --build-dir $(BUILD_DIR) --update $(PROG_NAME) $(DEBUG_FLAG)

budget:
	$(PYTHON) tools/check_floppy_budget.py $(OS_IMAGE) --max-used-percent $(MAX_BUDGET)

docs-check:
	$(PYTHON) tools/verify_docs_snippets.py docs

test:
	$(PYTHON) -m pytest tests/unit -q

test-qemu:
	$(PYTHON) -m pytest tests/qemu -q

run: $(OS_IMAGE)
	$(QEMU) -drive file=$(OS_IMAGE),format=raw,if=floppy $(AUDIO_FLAGS) -netdev user,id=n0 -device ne2k_isa,netdev=n0,iobase=0x300,irq=9 -serial stdio

headless: $(OS_IMAGE)
	$(QEMU) -drive file=$(OS_IMAGE),format=raw,if=floppy -display none -serial stdio -no-reboot

$(OS_IMAGE):
	$(MAKE) image

clean:
	$(PYTHON) -c "import shutil, pathlib; shutil.rmtree('$(BUILD_DIR)', ignore_errors=True); p = pathlib.Path('$(OS_IMAGE)'); p.unlink(missing_ok=True)"
