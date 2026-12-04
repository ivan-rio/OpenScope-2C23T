#!/bin/bash
# Build a firmware image with zig cc instead of clang + rust-lld.
#   pip install ziglang==0.13.0
# Usage: [HW_TARGET=hw4.0|lt-hw4] tools/build_hw4.sh [output.bin]
#   hw4.0  (default) HW4.0, app at 0x08007000, same as `make release-hw4`
#   lt-hw4 hardware older than HW4.0, app at 0x08008000, same as `make release-lt-hw4`
# The source list is read from the Makefile. The bootloader is not part of the image.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for c in python3 python; do
    if "$c" -c "import ziglang" >/dev/null 2>&1; then PY="$c"; break; fi
  done
fi
[ -n "$PY" ] || { echo "python with the ziglang package not found (pip install ziglang==0.13.0)" >&2; exit 1; }

VER="${VERSION:-$(sed -n 's/^VERSION ?= *//p' "$REPO/Makefile")}"
case "${HW_TARGET:-hw4.0}" in
  hw4.0)
    BUILD="$REPO/build-zig-hw4"
    OUT="${1:-$BUILD/F2C23T-$VER-HW4.0-08007000.bin}"
    BASE=0x08007000; SIZE=0x00079000; STAGE=0x08080000
    HW_DEFS="-DHW_TARGET_HW40=1" ;;
  lt-hw4)
    BUILD="$REPO/build-zig-lt-hw4"
    OUT="${1:-$BUILD/F2C23T-$VER-08008000.bin}"
    BASE=0x08008000; SIZE=0x00038000; STAGE=0x08040000
    HW_DEFS="-DHW_TARGET_HW40=0 -DLEGACY_RING_TRIGGER=1" ;;
  *) echo "HW_TARGET must be hw4.0 or lt-hw4" >&2; exit 1 ;;
esac

SRCS="$(sed -n 's/^SRCS :\?= *//p; s/^SRCS += *//p' "$REPO/Makefile" | tr '\n' ' ')"
[ -n "$SRCS" ] || { echo "SRCS not found in Makefile" >&2; exit 1; }

rm -rf "$BUILD"; mkdir -p "$BUILD" "$(dirname "$OUT")"
ZCC="$PY -m ziglang cc"
ARCH="-target thumb-freestanding-eabihf -mcpu=cortex_m4+vfp4d16sp"
CFLAGS="$ARCH -ffreestanding -fno-builtin -fdata-sections -ffunction-sections -fno-unwind-tables \
 -fno-asynchronous-unwind-tables -Os -Wall -Wextra ${EXTRA_CFLAGS:-} -I $REPO/src \
 -DAPP_BASE_ADDR=${BASE}u -DAPP_FLASH_SIZE_BYTES=${SIZE}u -DFW_STAGE_BASE_ADDR=${STAGE}u \
 $HW_DEFS -DDMM_UART_BAUD=9600 -DFPGA_SPI_BR=2 -DSCOPE_HW_CAPTURE=1 \
 -DSCOPE_UI_SAFE_STUB=0 -DSCOPE_ANALOG_CONFIG=1 -DSCOPE_ATTENUATOR_CONFIG=1"

"$PY" "$REPO/tools/check_layout.py" --layout-only $BASE $SIZE $STAGE
sed -e "s/ORIGIN = 0x08008000/ORIGIN = $BASE/" -e "s/LENGTH = 224K/LENGTH = $SIZE/" \
  "$REPO/linker.ld" > "$BUILD/linker.ld"
if [ "${HW_TARGET:-hw4.0}" = hw4.0 ]; then
  FPGA_IMAGE="$REPO/src/fpga_bitstream_hw4.c"
else
  # The old FPGA image patched for the hardware trigger, as the Makefile does.
  FPGA_IMAGE="$BUILD/ring-bitstream.c"
  (cd "$REPO" && "$PY" tools/fpga/legacy_trigger.py "$FPGA_IMAGE")
fi
"$PY" "$REPO/tools/fpga/pack.py" "$FPGA_IMAGE" "$BUILD/fpga_packed.c"

OBJS=""
for s in $SRCS fpga_packed.c; do
  case "$s" in fpga_packed.c) src="$BUILD/fpga_packed.c" ;; *) src="$REPO/$s" ;; esac
  obj="$BUILD/$(basename "${s%.c}").o"
  $ZCC $CFLAGS "-DFIRMWARE_VERSION_TEXT=\"$VER\"" -c "$src" -o "$obj"
  OBJS="$OBJS $obj"
done
# "cannot find entry symbol _start" is expected: the entry point is the vector table.
$ZCC $ARCH -nostdlib -Wl,-T,"$BUILD/linker.ld" -Wl,--gc-sections $OBJS -o "$BUILD/out.elf"
"$PY" "$REPO/tools/elf2bin.py" "$BUILD/out.elf" "$OUT" $BASE
"$PY" "$REPO/tools/check_layout.py" "$OUT" $BASE $SIZE $STAGE
echo "Version: $VER"
ls -l "$OUT"
sha256sum "$OUT"
