# USB COM protocol

The firmware is always a composite device: a USB drive and a CDC virtual COM port (USB ID `2E3C:5720`).
The port carries two protocols side by side:

- **`$`-telemetry and commands** (upstream, used by FNIRSI 2C23T Studio): `$DMM`, `$MODE`, `$SCOPE`/`$WAVE`
  lines sent on their own, and commands such as `MODE:DCV`, `KEY:MENU`, `GEN:FREQ:1000`, `SCOPE:RUN`,
  `VER?`, `UPD?`, `SHOT`. See the README.
- **Line protocol** (this document, used by `pc-client/`), ported from the hw-v0.4 fork: one command
  per line, one reply line or binary block per command. Replies never start with `$`.

Lines end with `\n` (or `\r`); case does not matter. A line may span several USB packets (up to
255 characters). A packet shorter than 64 bytes also ends a line, so a bare `$`-protocol command
written in one go still works. Errors are `ERR,<reason>`.

A client that polls should send `STREAM 0` after connecting, or skip every line that starts with `$`
(`pc-client` does both). Closing the port (DTR low) or a USB reset turns the telemetry back on.

Differences from the fork's firmware (u17):

| | |
|---|---|
| USB ID | `2E3C:5720` (fork: `5722`); no Settings → USB mode, always drive + COM port |
| `*IDN?` | `F2C23T,OpenScope-USB-3,HW4.0` |
| `VER?` | answered by the `$`-protocol: `$VER,<version>,<hardware>` |
| `KEY UP` / `KEY DOWN` | logical directions (up on the screen), as `KEY:UP` / `KEY:DOWN` |
| `SCOPE?` | the 300 points the screen draws (the same as `$WAVE`) |
| Not yet ported | `SETTINGS?`, `DIAG?`, `LOG?`, `CAL?`, `CAL:SET`, `CAL:ZERO`, `CAL:ZERO?`, SCPI: reply `ERR,UNSUPPORTED` |

## Device and state

| Command | Reply |
|---|---|
| `*IDN?` | `F2C23T,OpenScope-USB-3,HW4.0` |
| `STATE?` | `STATE,<mode 0 DMM/1 scope/2 generator>,<overlay 0/1 menu/2 settings>,<dmm mode>,<scope display>` |
| `STREAM 0` / `STREAM 1` | `OK`. Mutes or resumes the `$DMM`, `$SCOPE` and `$WAVE` telemetry |
| `STREAM?` | `STREAM,<0/1>` |
| `KEY <NAME>` | `OK` or `ERR,UNKNOWN_KEY`. Names: `MOVE F2 F3 F4 AUTO MENU LEFT RIGHT UP DOWN OK CH1 CH2 SAVE`; `_LONG` suffix for `MOVE F2 F3 F4 AUTO SAVE CH1` |
| `SCREEN?` | `BIN,SCREEN,153600,320,240,RGB565LE\n` + 153 600 bytes + `\n` |

## Multimeter

| Command | Reply |
|---|---|
| `DMM?` | `DMM,<mode>,<value>,<unit>,<real 0/1>` |
| `DMM:MODE <n>` | `OK`, `ERR,NOT_IN_DMM` or `ERR,BAD_ARG`. 0 AUTO, 1 DCV, 2 ACV, 3 RES, 4 DIODE, 5 CAP, 6 LIVE, 7 CONT, 8 TEMP, 9 AC A, 10 DC A, 11 AC mA, 12 DC mA (a mode the meter lacks is replaced as for `MODE:`; read the result with `STATE?`) |

## Oscilloscope

| Command | Reply |
|---|---|
| `SCOPECFG?` | `SCOPECFG,<16 numbers>,<running>,<timebase count>,<V/div count>` |
| `SCOPECFG a,b,...` | `OK`, `ERR,NOT_IN_SCOPE`, `ERR,OUT_OF_RANGE` or `ERR,BAD_ARG`. Order: timebase, trigger mode (0 AUTO 1 NORMAL 2 SINGLE), source (1/2), edge (0 rise 1 fall), level (12..243), horizontal position (−120..120), then per channel CH1 and CH2: enabled, x10 probe, V/div index, DC, vertical position |
| `SCOPE?` | `BIN,SCOPE,<len>,<valid>,<display>,<count>,<period ns>,<frame>,<en1>,<mV/div1>,<dc1>,<en2>,<mV/div2>,<dc2>,<min1>,<max1>,<min2>,<max2>\n` + CH1 + CH2 + `\n` (300 points, 8-bit, 128 = 0 V) |
| `SCOPE:ALL?` | like `SCOPE?` (name `SCOPEALL`) with all 2048 samples per channel plus `<view start>,<view length>,<trigger sample>`; the period is that of one sample |

`valid` is 1 only for a Y-T capture outside slow roll. Volts = (byte − 128) × mV/div ÷ (20000/754) ÷ 1000
(26.5 counts per division). `min`/`max` are the raw bytes the instrument uses for its own Vpp.

## Generator

| Command | Reply |
|---|---|
| `GEN?` | `GEN,<output 0/1>,<wave>,<freq Hz>,<duty %>,<amplitude in 0.1 V>,<wave count>` |
| `GEN a,b,c,d,e` | `OK`, `ERR,IN_DMM`, `ERR,OUT_OF_RANGE`, `ERR,BAD_ARG` (same order; 1..2 000 000 Hz, 1..100 %, 1..33) |
| `GEN:WAVES?` | `WAVES,0=SINE,1=RECT,...` (only waves the generator accepts) |

## Building

`tools/build_hw4.sh` builds the HW4.0 image (app at `0x08007000`) with zig
(`pip install ziglang==0.13.0`); `make release-hw4` does the same with clang and rust-lld.
`tests/remote.c` covers the line protocol (`make test`), `pc-client/test_upstream_link.py` the client side.
