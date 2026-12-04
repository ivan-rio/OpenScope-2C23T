#pragma once

#include <stdint.h>

#include "dmm.h"
#include "settings.h"

void ui_init(void);
void ui_handle_keys(uint32_t events);
void ui_tick(uint32_t elapsed_ms);
void ui_scope_frequency_text(char out[12], uint8_t idx);
void ui_set_load_sample(uint32_t active_ticks, uint32_t idle_ticks);
void ui_dmm_measurement_updated(uint8_t changed);
void ui_note_runtime_settings(void);
uint8_t ui_consume_beep_preview(void);
uint8_t ui_auto_sleep_due(void);
uint8_t ui_diode_beep_enabled(void);
uint8_t ui_live_beep_enabled(void);
void ui_set_live_wire_detected(uint8_t detected);
void ui_set_dmm_mode(uint8_t mode);
void ui_dmm_send_usb_telemetry(void);
void ui_set_main_mode(uint8_t mode);
void ui_scope_set_running(uint8_t run);
void ui_scope_trigger_auto(void);
void ui_scope_step_timebase(int8_t dir);
void ui_scope_step_vdiv(uint8_t ch, int8_t dir);
void ui_request_screenshot(void);
void ui_inject_keys(uint32_t events);
void ui_gen_set_output(uint8_t run);
void ui_gen_set_frequency(uint32_t hz);
void ui_gen_set_wave(uint8_t wave);
void ui_gen_set_amplitude(uint8_t tenths_v);
void ui_gen_set_duty(uint8_t duty_percent);
uint8_t ui_gen_is_running(void);
uint32_t ui_gen_frequency(void);
uint8_t ui_gen_wave(void);
uint8_t ui_gen_amplitude(void);
uint8_t ui_gen_duty(void);
const char *ui_firmware_version(void);

// --- Line protocol for pc-client (see remote.c and docs/PROTOCOL.md) ---
#define UI_REMOTE_SCOPE_POINTS 300

typedef struct {
    uint8_t mode;          // 0 = multimeter, 1 = oscilloscope, 2 = generator
    uint8_t overlay;       // 0 = none, 1 = mode menu, 2 = settings
    uint8_t dmm_mode;      // DMM_MODE_* (dmm.h)
    uint8_t scope_display; // 0 Y-T, 1 ROLL, 2 X-Y
} ui_remote_state_t;

typedef struct {
    uint8_t valid;            // 1 if samples[] hold a Y-T capture
    uint8_t display;
    uint8_t enabled[2];
    uint8_t dc[2];            // 1 = DC coupling, 0 = AC
    uint32_t vdiv_mv[2];      // volts/div in mV, probe attenuation included
    uint32_t sample_period_ns;
    uint16_t frame_id;
    uint16_t count;           // samples per channel
    uint8_t min_raw[2];       // the instrument's own min/max used for VPP
    uint8_t max_raw[2];
    uint8_t samples[2][UI_REMOTE_SCOPE_POINTS]; // raw 0..255, 128 = centre
} ui_remote_scope_t;

// Oscilloscope settings as a flat list:
//  0 timebase index, 1 trigger mode (0 AUTO 1 NORMAL 2 SINGLE), 2 trigger source (1|2),
//  3 trigger edge (0 rise, 1 fall), 4 trigger level (12..243 raw), 5 horizontal position,
//  then per channel (CH1 at 6, CH2 at 11): enabled, probe x10, volts/div index, DC coupling,
//  vertical position.
#define UI_REMOTE_CFG_FIELDS 16

typedef struct {
    int16_t v[UI_REMOTE_CFG_FIELDS];
    uint8_t running;
    uint8_t timebase_count;
    uint8_t vdiv_count;
} ui_remote_cfg_t;

typedef struct {
    uint8_t running;      // output on
    uint8_t wave;         // SIGGEN_WAVE_*
    uint8_t wave_count;
    uint8_t duty_percent; // 1..100
    uint8_t amp_tenths_v; // 1..33
    uint32_t freq_hz;
} ui_remote_gen_t;

enum {
    UI_REMOTE_OK = 0,
    UI_REMOTE_WRONG_MODE = 1,
    UI_REMOTE_OUT_OF_RANGE = 2,
    UI_REMOTE_BUSY = 3,
};

void ui_remote_keepalive(void);
void ui_remote_get_state(ui_remote_state_t *out);
uint8_t ui_remote_set_dmm_mode(uint8_t mode); // 1 = applied
void ui_remote_scope_snapshot(ui_remote_scope_t *out);
void ui_remote_scope_cfg_get(ui_remote_cfg_t *out);
uint8_t ui_remote_scope_cfg_set(const int16_t v[UI_REMOTE_CFG_FIELDS]);
// Whole capture (count samples per channel, CH1/CH2 interleaved) or 0 when no frame.
const uint8_t *ui_remote_scope_raw(uint16_t *count, uint16_t *view_start, uint16_t *view_count,
                                   uint16_t *trig_index, uint32_t *sample_period_ns);
void ui_remote_gen_get(ui_remote_gen_t *out);
uint8_t ui_remote_gen_set(const ui_remote_gen_t *in);
uint8_t ui_remote_gen_wave_valid(uint8_t wave);

// Settings page values: beep, display, start, sleep, USB, language, averaging.
// This firmware has no language or scope-averaging setting: both read 0.
#define UI_REMOTE_SETTINGS_FIELDS 7
void ui_remote_settings(uint8_t out[UI_REMOTE_SETTINGS_FIELDS]);

// SCPI helpers. Scope measurements as on screen: volts in mV, frequency in Hz;
// *ok = 0 when there is no value (not the scope, channel off, no frame).
enum {
    UI_REMOTE_MEAS_VPP,
    UI_REMOTE_MEAS_VMAX,
    UI_REMOTE_MEAS_VMIN,
    UI_REMOTE_MEAS_VAVG,
    UI_REMOTE_MEAS_VRMS,
    UI_REMOTE_MEAS_FREQ,
};
int32_t ui_remote_measure(uint8_t ch, uint8_t what, uint8_t *ok);
// Microvolts per ADC count at the probe tip, for :WAV:PRE?.
uint32_t ui_remote_uv_per_count(uint8_t ch);
// Scope run/stop; single = one triggered capture. UI_REMOTE_OK or UI_REMOTE_WRONG_MODE.
uint8_t ui_remote_set_running(uint8_t run, uint8_t single);
uint32_t ui_remote_timebase_ns_per_div(void);

// Scope zero calibration: the offset DAC code (bias) and the DAC codes per
// division (rate) for each channel and range, as saved in settings.
void ui_remote_cal_get(uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT], uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT]);
// UI_REMOTE_OK, UI_REMOTE_OUT_OF_RANGE (bias > 4095, rate 0 or > 4095) or UI_REMOTE_BUSY.
uint8_t ui_remote_cal_set(const uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT],
                          const uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT]);
// Starts the scope's auto-zero of every range on both channels (inputs grounded).
// UI_REMOTE_OK, UI_REMOTE_WRONG_MODE (not the plain scope screen) or UI_REMOTE_BUSY.
uint8_t ui_remote_cal_zero_start(void);

enum {
    UI_CAL_ZERO_NONE = 0,
    UI_CAL_ZERO_RUNNING = 1,
    UI_CAL_ZERO_DONE = 2,      // saved
    UI_CAL_ZERO_FAILED = 3,    // noisy or unreachable zero; nothing saved
    UI_CAL_ZERO_CANCELLED = 4, // MENU, a mode change or a manual zero shift
};
typedef struct {
    uint8_t state;      // UI_CAL_ZERO_*
    uint8_t range;      // range being (or last) calibrated
    uint8_t error_mask; // bit 0 CH1, bit 1 CH2: channels that failed
    // Mean of a flat capture minus mid-scale (128), in 0.1 ADC counts:
    // at the stored code before the search, and at the code chosen.
    int16_t before_x10[2][SETTINGS_SCOPE_RANGE_COUNT];
    int16_t after_x10[2][SETTINGS_SCOPE_RANGE_COUNT];
} ui_remote_cal_status_t;
void ui_remote_cal_zero_status(ui_remote_cal_status_t *out);
