# USB COM protocol

By default the firmware is a composite device: a USB drive and a CDC virtual COM port. Settings → USB
picks what the host sees:

| Setting | USB ID | Interfaces |
|---|---|---|
| DISK+COM (default) | `2E3C:5720` | drive + COM port (unchanged upstream device) |
| COM | `2E3C:5722` | COM port only (as the fork's COM mode) |
| DISK | `2E3C:5723` | drive only; no protocol |

A change takes effect 1.2 s after the value stops changing: the device drops off the bus and comes back
with the new interfaces. While the drive is busy (a transfer or a firmware update) the switch waits.
The mode is saved with the other settings (record type `0xEB`; older builds ignore it).

The COM port carries two protocols side by side:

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
| USB ID | `5720` for DISK+COM (fork: `5721`); COM `5722` and DISK `5723` as in the fork |
| `*IDN?` | `F2C23T,OpenScope-USB-3,HW4.0` |
| `VER?` | answered by the `$`-protocol: `$VER,<version>,<hardware>` |
| `KEY UP` / `KEY DOWN` | logical directions (up on the screen), as `KEY:UP` / `KEY:DOWN` |
| `SCOPE?` | the 300 points the screen draws (the same as `$WAVE`) |
| `SETTINGS?` | language and averaging always 0 (this firmware has neither setting) |
| `LOG?` | only the event types listed below are recorded |
| `CAL:ZERO` | runs the firmware's own auto-zero (the one on a long AUTO press); state 3 means it failed and nothing was saved |
| SCPI | only with a leading `:` / `*`, or for roots the `$`-protocol does not use; `:WAV:PRE?` gives the calibrated volts per count |

Builds from stage 1 of this port answer `ERR,UNSUPPORTED` to `SETTINGS?`, `DIAG?`, `LOG?`, the `CAL`
commands and SCPI; `pc-client` treats that like the fork's `ERR,UNKNOWN_COMMAND`.

## Device and state

| Command | Reply |
|---|---|
| `*IDN?` | `F2C23T,OpenScope-USB-3,HW4.0` |
| `STATE?` | `STATE,<mode 0 DMM/1 scope/2 generator>,<overlay 0/1 menu/2 settings>,<dmm mode>,<scope display>` |
| `STREAM 0` / `STREAM 1` | `OK`. Mutes or resumes the `$DMM`, `$SCOPE` and `$WAVE` telemetry |
| `STREAM?` | `STREAM,<0/1>` |
| `KEY <NAME>` | `OK` or `ERR,UNKNOWN_KEY`. Names: `MOVE F2 F3 F4 AUTO MENU LEFT RIGHT UP DOWN OK CH1 CH2 SAVE`; `_LONG` suffix for `MOVE F2 F3 F4 AUTO SAVE CH1` |
| `SCREEN?` | `BIN,SCREEN,153600,320,240,RGB565LE\n` + 153 600 bytes + `\n` |
| `SETTINGS?` | `SETTINGS,<beep 0..4>,<display>,<start>,<sleep>,<usb 0 DISK+COM/1 COM/2 DISK>,<language 0>,<averaging 0>` |
| `DIAG?` | `DIAG,` nine USB counters, then timing (below). Takes about 15 ms |
| `LOG?` | `BIN,LOG,<bytes>,<entries>,<now ms>,<dropped>,<capacity 128>\n` + entries + `\n`. Entries read are removed |

`DIAG?` counters (16-bit, wrapping): bus resets, DTR dropped, DTR raised, suspends, wakeups, write
timeouts, lines dropped on a full transmit ring, command lines over 255 characters, USB error flags
(ERR/PMAOVR). Timing, against the host's 1 ms SOF frames: core clock in kHz (0 without SOF), what
`delay_ms(1)` really takes in µs, the average main loop pass in 0.1 ms, the longest pass in ms, and the
number of passes; the loop figures restart with each `DIAG?`.

`LOG?` entries are 8 bytes, little-endian: `ms` (u32, `board_millis()`), then `type << 24 | data`.

| Type | Event | Data |
|---|---|---|
| 1 | firmware start | 0 |
| 4 | panel keys handed to the UI | `KEY_*` bits |
| 5 | keys from the PC (`KEY`, `KEY:`) | `KEY_*` bits |
| 6 | main loop pass over 150 ms (at most one a second) | ms `\| skipped << 12` |
| 7 | screen or overlay changed | `overlay << 8 \| mode` |
| 9 | a `DIAG?` counter changed | `index << 16 \| value` |
| 11 | generator output set | `running << 16 \| wave` |
| 13 | auto-zero | `event << 16 \| range << 8 \| failed channels`; event 1 start, 2 range done, 0x12 saved, 0x13 failed, 0x14 cancelled |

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

## Zero calibration

| Command | Reply |
|---|---|
| `CAL?` | `CAL,<offset CH1 ×9>,<offset CH2 ×9>,<codes per division CH1 ×9>,<CH2 ×9>` (DAC codes, ranges 0..8) |
| `CAL:SET <36 numbers>` | `OK`, `ERR,OUT_OF_RANGE` (offset > 4095, rate 0 or > 4095), `ERR,BUSY` or `ERR,BAD_ARG`. Saved at once; channels whose values changed count as calibrated |
| `CAL:ZERO` | `OK`, `ERR,NOT_IN_SCOPE` (scope screen without menus only) or `ERR,BUSY`. Inputs must be grounded |
| `CAL:ZERO?` | `CALZERO,<state>,<range>,<failed channels>,<before CH1 ×9>,<before CH2 ×9>,<after CH1 ×9>,<after CH2 ×9>` |

`CAL:ZERO` runs the same auto-zero as a long AUTO press on the scope, for every range of both channels,
and saves the result only if all ranges settle. States: 0 never run, 1 running, 2 saved, 3 failed
(noisy or unreachable zero; nothing saved), 4 cancelled (MENU, a mode change or a manual zero shift).
Before/after are the mean of a flat capture minus 128 in 0.1 ADC counts, at the stored code and at the
code chosen.

## SCPI

A subset in the Rigol style, for pyvisa and similar tools. Commands without `?` reply nothing;
`:SYST:ERR?` returns and clears the last error (`-113` undefined header, `-221` settings conflict,
`-222` data out of range, `-224` illegal parameter value). Numbers come back as `<integer>E<exponent>`.

| Command | Reply |
|---|---|
| `*OPC?`, `*CLS` | `1`; clears the error |
| `:RUN`, `:STOP`, `:SING` | scope run, stop, one triggered capture (`-221` outside the scope screen) |
| `:MEAS:VPP? / VMAX? / VMIN? / VAV? / VRMS? / FREQ? [CHAN1/CHAN2]` | volts or Hz as on screen; `9.9E37` when there is no value |
| `:WAV:SOUR CHAN1/CHAN2`, `:WAV:SOUR?` | channel for `:WAV:DATA?` and `:WAV:PRE?` |
| `:WAV:DATA?` | `#4NNNN` + all samples of the channel (8-bit, 128 = 0 V) + `\n`; `#40000` without a frame |
| `:WAV:PRE?` | `0,0,<points>,1,<x increment s>,<x origin s>,0,<y increment V>,0,128` |
| `:CHAN1:SCAL? / COUP? / DISP? / PROB?` | V/div, `DC`/`AC`, `1`/`0`, `10`/`1` |
| `:TIM:SCAL?` | s/div |
| `:SOUR:FUNC <name or number>`, `:SOUR:FREQ <Hz>`, `:SOUR:VOLT <V>`, `:SOUR:DCYC <%>` (and `?` forms) | generator; names as in `GEN:WAVES?` |
| `:OUTP ON/OFF`, `:OUTP?` | generator output |
| `:DMM:READ?`, `:DMM:UNIT?` | meter value and unit text |

Long and short forms both work (`:MEASURE:FREQUENCY? CHANNEL1`). Without the leading colon a line is
taken as SCPI only if it starts with `RUN`, `STOP`, `SING`, `WAV`, `MEAS`, `TIM`, `SOUR`, `OUTP`,
`SYST`, `CHANn:` or `DMM:` — `MODE:`, `KEY:`, `GEN:` and `SCOPE:` stay with the `$`-protocol.

## Building

`tools/build_hw4.sh` builds the HW4.0 image (app at `0x08007000`) with zig
(`pip install ziglang==0.13.0`); `make release-hw4` does the same with clang and rust-lld.
`HW_TARGET=lt-hw4 tools/build_hw4.sh` builds the image for hardware older than HW4.0
(app at `0x08008000`), like `make release-lt-hw4`.
`tests/remote.c` covers the line protocol (`make test`), `pc-client/test_upstream_link.py` the client side.
