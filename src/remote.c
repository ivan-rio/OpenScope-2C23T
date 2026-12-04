#include "remote.h"

#include "app_config.h"
#include "board.h"
#include "display.h"
#include "debuglog.h"
#include "dmm.h"
#include "siggen.h"
#include "ui.h"
#include "usb_msc.h"

#include <stdint.h>

// Request/response protocol for pc-client, ported from the hw-v0.4 fork.
// Each command gets one ASCII line, or a binary block:
//
//   BIN,<name>,<payload bytes>,<fields...>\n  <payload>  \n
//
// Replies never start with '$'; the $-lines are the CDC telemetry, which a
// client can mute with STREAM 0. Everything runs in the main loop, so a reply
// is never split by telemetry.

#define REMOTE_FW_TAG "OpenScope-USB-3"
#define REMOTE_WRITE_TIMEOUT_MS 1000u

static ui_remote_scope_t scope_snapshot;

// --- formatting (no libc in this firmware) ----------------------------------

static char *put_str(char *p, const char *s) {
    while (*s) {
        *p++ = *s++;
    }
    return p;
}

static char *put_u32(char *p, uint32_t v) {
    char tmp[10];
    uint8_t n = 0;

    do {
        tmp[n++] = (char)('0' + v % 10u);
        v /= 10u;
    } while (v);
    while (n) {
        *p++ = tmp[--n];
    }
    return p;
}

static char *put_i32(char *p, int32_t v) {
    if (v < 0) {
        *p++ = '-';
        return put_u32(p, (uint32_t)0 - (uint32_t)v);
    }
    return put_u32(p, (uint32_t)v);
}

static char *put_field(char *p, uint32_t v) {
    *p++ = ',';
    return put_u32(p, v);
}

static uint8_t send_bytes(const void *data, uint32_t len) {
    return usb_cdc_write((const uint8_t *)data, len, REMOTE_WRITE_TIMEOUT_MS);
}

static void send_line(char *start, char *end) {
    *end++ = '\n';
    (void)send_bytes(start, (uint32_t)(end - start));
}

static void reply_text(const char *text) {
    char line[96];
    char *p = put_str(line, text);

    send_line(line, p);
}

static void reply_err(const char *why) {
    char line[48];
    char *p = put_str(line, "ERR,");

    p = put_str(p, why);
    send_line(line, p);
}

// --- parsing ----------------------------------------------------------------

static uint8_t equals(const char *a, const char *b) {
    while (*a && *a == *b) {
        ++a;
        ++b;
    }
    return (!*a && !*b) ? 1u : 0u;
}

// Text after `prefix`, or 0.
static const char *after(const char *s, const char *prefix) {
    while (*prefix) {
        if (*s++ != *prefix++) {
            return 0;
        }
    }
    return s;
}

// Comma-separated decimals, exactly `want` of them. Negative only if allowed.
static uint8_t parse_list(const char *arg, int32_t *v, uint8_t want, uint8_t allow_negative) {
    uint8_t n = 0;

    while (*arg && n < want) {
        int32_t value = 0;
        uint8_t neg = 0;
        uint8_t digits = 0;

        if (*arg == '-' && allow_negative) {
            neg = 1;
            ++arg;
        }
        while (*arg >= '0' && *arg <= '9' && value < 100000000) {
            value = value * 10 + (*arg++ - '0');
            digits = 1;
        }
        if (!digits || (*arg && *arg != ',')) {
            return 0;
        }
        v[n++] = neg ? -value : value;
        if (*arg == ',') {
            ++arg;
        }
    }
    return (n == want && !*arg) ? 1u : 0u;
}

// --- device and state -------------------------------------------------------

static void cmd_idn(void) {
    char line[64];
    char *p = put_str(line, "F2C23T," REMOTE_FW_TAG "," HW_TARGET_NAME);

    send_line(line, p);
}

static void cmd_state(void) {
    ui_remote_state_t st;
    char line[48];
    char *p = put_str(line, "STATE");

    ui_remote_get_state(&st);
    p = put_field(p, st.mode);
    p = put_field(p, st.overlay);
    p = put_field(p, st.dmm_mode);
    p = put_field(p, st.scope_display);
    send_line(line, p);
}

static void cmd_stream(const char *arg) {
    if (equals(arg, "?")) {
        char line[16];
        char *p = put_str(line, "STREAM");

        p = put_field(p, usb_cdc_stream_enabled());
        send_line(line, p);
    } else if (equals(arg, " 0") || equals(arg, " 1")) {
        usb_cdc_set_stream(arg[1] == '1');
        reply_text("OK");
    } else {
        reply_err("BAD_ARG");
    }
}

static const struct {
    const char *name;
    uint32_t key;
} remote_keys[] = {
    {"MOVE", KEY_MOVE},   {"F2", KEY_F2},       {"F3", KEY_F3},     {"F4", KEY_F4},
    {"AUTO", KEY_AUTO},   {"MENU", KEY_MENU},   {"LEFT", KEY_LEFT}, {"RIGHT", KEY_RIGHT},
    // Logical directions, as KEY:UP/KEY:DOWN: UP moves up on the screen.
    {"UP", KEY_UP},       {"DOWN", KEY_DOWN},   {"OK", KEY_OK},     {"CH1", KEY_CH1},
    {"CH2", KEY_CH2},     {"SAVE", KEY_SAVE},
    {"MOVE_LONG", KEY_MOVE_LONG}, {"F2_LONG", KEY_F2_LONG}, {"F3_LONG", KEY_F3_LONG},
    {"F4_LONG", KEY_F4_LONG},     {"AUTO_LONG", KEY_AUTO_LONG},
    {"SAVE_LONG", KEY_SAVE_LONG}, {"CH1_LONG", KEY_CH1_LONG},
};

static void cmd_key(const char *arg) {
    for (uint32_t i = 0; i < sizeof(remote_keys) / sizeof(remote_keys[0]); ++i) {
        if (equals(arg, remote_keys[i].name)) {
            ui_inject_keys(remote_keys[i].key);
            reply_text("OK");
            return;
        }
    }
    reply_err("UNKNOWN_KEY");
}

static void cmd_screen(void) {
    const uint8_t *src = (const uint8_t *)lcd_framebuffer();
    uint32_t total = (uint32_t)LCD_WIDTH * LCD_HEIGHT * 2u;
    char line[64];
    char *p;

    if (!src) {
        reply_err("NO_FRAMEBUFFER");
        return;
    }
    p = put_str(line, "BIN,SCREEN");
    p = put_field(p, total);
    p = put_field(p, LCD_WIDTH);
    p = put_field(p, LCD_HEIGHT);
    p = put_str(p, ",RGB565LE");
    send_line(line, p);
    if (send_bytes(src, total)) {
        (void)send_bytes("\n", 1);
    }
}

// --- multimeter -------------------------------------------------------------

static void cmd_dmm(void) {
    ui_remote_state_t st;
    char line[64];
    char *p;

    ui_remote_get_state(&st);
    p = put_str(line, "DMM");
    p = put_field(p, st.dmm_mode);
    p = put_str(p, ",");
    p = put_str(p, dmm_value_text());
    p = put_str(p, ",");
    p = put_str(p, dmm_unit_text());
    p = put_field(p, dmm_reading_is_real() ? 1u : 0u);
    send_line(line, p);
}

static void cmd_dmm_mode(const char *arg) {
    int32_t mode;

    if (!parse_list(arg, &mode, 1, 0) || mode >= DMM_MODE_COUNT) {
        reply_err("BAD_ARG");
    } else if (ui_remote_set_dmm_mode((uint8_t)mode)) {
        reply_text("OK");
    } else {
        reply_err("NOT_IN_DMM");
    }
}

// --- oscilloscope -----------------------------------------------------------

static char *put_scope_header(char *p, const char *name, uint32_t payload, uint8_t valid,
                              uint16_t count, uint32_t period_ns) {
    p = put_str(p, "BIN,");
    p = put_str(p, name);
    p = put_field(p, payload);
    p = put_field(p, valid);
    p = put_field(p, scope_snapshot.display);
    p = put_field(p, count);
    p = put_field(p, period_ns);
    p = put_field(p, scope_snapshot.frame_id);
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        p = put_field(p, scope_snapshot.enabled[ch]);
        p = put_field(p, scope_snapshot.vdiv_mv[ch]);
        p = put_field(p, scope_snapshot.dc[ch]);
    }
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        p = put_field(p, scope_snapshot.min_raw[ch]);
        p = put_field(p, scope_snapshot.max_raw[ch]);
    }
    return p;
}

static void cmd_scope(void) {
    char line[128];
    char *p;
    uint16_t count;

    ui_remote_scope_snapshot(&scope_snapshot);
    count = scope_snapshot.count;
    p = put_scope_header(line, "SCOPE", scope_snapshot.valid ? (uint32_t)count * 2u : 0u,
                         scope_snapshot.valid, count, scope_snapshot.sample_period_ns);
    send_line(line, p);
    if (scope_snapshot.valid &&
        (!send_bytes(scope_snapshot.samples[0], count) ||
         !send_bytes(scope_snapshot.samples[1], count))) {
        return;
    }
    (void)send_bytes("\n", 1);
}

// One channel out of the interleaved capture, without copying the whole buffer.
static uint8_t send_channel(const uint8_t *interleaved, uint16_t count, uint8_t ch) {
    uint8_t chunk[64];

    for (uint16_t i = 0; i < count;) {
        uint8_t n = 0;

        while (n < sizeof(chunk) && i < count) {
            chunk[n++] = interleaved[(uint32_t)i * 2u + ch];
            ++i;
        }
        if (!send_bytes(chunk, n)) {
            return 0;
        }
    }
    return 1;
}

static void cmd_scope_all(void) {
    char line[160];
    char *p;
    uint16_t count, view_start, view_count, trig;
    uint32_t period_ns;
    const uint8_t *raw;

    ui_remote_scope_snapshot(&scope_snapshot);
    raw = ui_remote_scope_raw(&count, &view_start, &view_count, &trig, &period_ns);
    if (!raw) {
        count = 0;
        period_ns = scope_snapshot.sample_period_ns;
    }
    p = put_scope_header(line, "SCOPEALL", (uint32_t)count * 2u, raw ? 1u : 0u, count, period_ns);
    p = put_field(p, view_start);
    p = put_field(p, view_count);
    p = put_field(p, trig);
    send_line(line, p);
    if (raw && (!send_channel(raw, count, 0) || !send_channel(raw, count, 1))) {
        return;
    }
    (void)send_bytes("\n", 1);
}

static void cmd_cfg_get(void) {
    ui_remote_cfg_t cfg;
    char line[128];
    char *p = put_str(line, "SCOPECFG");

    ui_remote_scope_cfg_get(&cfg);
    for (uint8_t i = 0; i < UI_REMOTE_CFG_FIELDS; ++i) {
        p = put_str(p, ",");
        p = put_i32(p, cfg.v[i]);
    }
    p = put_field(p, cfg.running);
    p = put_field(p, cfg.timebase_count);
    p = put_field(p, cfg.vdiv_count);
    send_line(line, p);
}

static void cmd_cfg_set(const char *arg) {
    int32_t raw[UI_REMOTE_CFG_FIELDS];
    int16_t v[UI_REMOTE_CFG_FIELDS];
    uint8_t r;

    if (!parse_list(arg, raw, UI_REMOTE_CFG_FIELDS, 1)) {
        reply_err("BAD_ARG");
        return;
    }
    for (uint8_t i = 0; i < UI_REMOTE_CFG_FIELDS; ++i) {
        if (raw[i] < -1000 || raw[i] > 1000) {
            reply_err("OUT_OF_RANGE");
            return;
        }
        v[i] = (int16_t)raw[i];
    }
    r = ui_remote_scope_cfg_set(v);
    if (r == UI_REMOTE_OK) {
        reply_text("OK");
    } else {
        reply_err(r == UI_REMOTE_WRONG_MODE ? "NOT_IN_SCOPE" : "OUT_OF_RANGE");
    }
}

// --- generator --------------------------------------------------------------

static void cmd_gen_get(void) {
    ui_remote_gen_t g;
    char line[80];
    char *p = put_str(line, "GEN");

    ui_remote_gen_get(&g);
    p = put_field(p, g.running);
    p = put_field(p, g.wave);
    p = put_field(p, g.freq_hz);
    p = put_field(p, g.duty_percent);
    p = put_field(p, g.amp_tenths_v);
    p = put_field(p, g.wave_count);
    send_line(line, p);
}

// Protocol names, indexed by SIGGEN_WAVE_*; pc-client keys its previews on them.
static const char *const wave_names[] = {
    "SINE", "RECT", "SAW", "HALF", "FULL",
    "P STEP", "R STEP", "EXP UP", "EXP DN", "DC",
    "MULTI AUD", "SINK PLS", "LORENTZ", "TRIANGLE", "NOISE", "ARBITRARY",
};
_Static_assert(sizeof(wave_names) / sizeof(wave_names[0]) == SIGGEN_WAVE_COUNT, "wave names");

static void cmd_gen_waves(void) {
    char line[320];
    char *p = put_str(line, "WAVES");
    ui_remote_gen_t g;

    ui_remote_gen_get(&g);
    for (uint8_t w = 0; w < g.wave_count && w < SIGGEN_WAVE_COUNT; ++w) {
        if (!ui_remote_gen_wave_valid(w)) {
            continue;
        }
        p = put_field(p, w);
        p = put_str(p, "=");
        p = put_str(p, wave_names[w]);
    }
    send_line(line, p);
}

// GEN <output 0|1>,<wave>,<freq Hz>,<duty %>,<amplitude 0.1 V>
static void cmd_gen_set(const char *arg) {
    int32_t v[5];
    ui_remote_gen_t g;
    uint8_t r;

    if (!parse_list(arg, v, 5, 0) || v[1] > 255 || v[3] > 255 || v[4] > 255) {
        reply_err("BAD_ARG");
        return;
    }
    g.running = (uint8_t)v[0];
    g.wave = (uint8_t)v[1];
    g.freq_hz = (uint32_t)v[2];
    g.duty_percent = (uint8_t)v[3];
    g.amp_tenths_v = (uint8_t)v[4];
    g.wave_count = 0;
    r = ui_remote_gen_set(&g);
    if (r == UI_REMOTE_OK) {
        reply_text("OK");
    } else {
        reply_err(r == UI_REMOTE_WRONG_MODE ? "IN_DMM" : "OUT_OF_RANGE");
    }
}

// LOG? -> BIN,LOG,<bytes>,<entries>,<now ms>,<dropped>,<capacity>\n, the entries, \n.
// An entry is 8 bytes little-endian: ms (u32), type << 24 | data (u32). Read entries are gone.
static void cmd_log(void) {
    char line[96];
    char *p;
    uint16_t count = dlog_count();
    uint16_t dropped = dlog_take_dropped();
    dlog_entry_t chunk[16];

    p = put_str(line, "BIN,LOG,");
    p = put_u32(p, (uint32_t)count * 8u);
    p = put_field(p, count);
    p = put_field(p, board_millis());
    p = put_field(p, dropped);
    p = put_field(p, DLOG_CAPACITY);
    send_line(line, p);
    while (count) {
        uint8_t bytes[16 * 8];
        uint16_t n = dlog_take(chunk, count > 16u ? 16u : count);

        if (!n) {
            break;
        }
        for (uint16_t i = 0; i < n; ++i) {
            for (uint8_t b = 0; b < 4u; ++b) {
                bytes[i * 8u + b] = (uint8_t)(chunk[i].ms >> (8u * b));
                bytes[i * 8u + 4u + b] = (uint8_t)(chunk[i].word >> (8u * b));
            }
        }
        if (!usb_cdc_write(bytes, (uint16_t)(n * 8u), REMOTE_WRITE_TIMEOUT_MS)) {
            return;
        }
        count = (uint16_t)(count - n);
    }
    send_bytes("\n", 1);
}

// DIAG,<9 USB counters>,<CPU kHz>,<delay_ms(1) us>,<loop avg 0.1 ms>,<loop max ms>,<passes>
static void cmd_diag(void) {
    uint16_t d[USB_DIAG_COUNT];
    usb_timing_t t;
    char line[128];
    char *p = put_str(line, "DIAG");

    usb_diag_counters(d);
    for (uint8_t i = 0; i < USB_DIAG_COUNT; ++i) {
        p = put_field(p, d[i]);
    }
    usb_diag_timing(&t);
    p = put_field(p, t.cpu_khz);
    p = put_field(p, t.delay1_us);
    p = put_field(p, t.loop_avg_x10);
    p = put_field(p, t.loop_max_ms);
    p = put_field(p, t.loops);
    send_line(line, p);
}

// SETTINGS,<beep>,<display>,<start>,<sleep>,<usb>,<language>,<averaging>
static void cmd_settings(void) {
    uint8_t v[UI_REMOTE_SETTINGS_FIELDS];
    char line[64];
    char *p = put_str(line, "SETTINGS");

    ui_remote_settings(v);
    for (uint8_t i = 0; i < UI_REMOTE_SETTINGS_FIELDS; ++i) {
        p = put_field(p, v[i]);
    }
    send_line(line, p);
}

// --- scope zero calibration ---------------------------------------------------

// CAL,<bias CH1 x9>,<bias CH2 x9>,<rate CH1 x9>,<rate CH2 x9> (DAC codes 0..4095)
static void cmd_cal_get(void) {
    uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT];
    uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT];
    char line[200];
    char *p = put_str(line, "CAL");

    ui_remote_cal_get(bias, rate);
    for (uint8_t t = 0; t < 2u; ++t) {
        for (uint8_t ch = 0; ch < 2u; ++ch) {
            for (uint8_t r = 0; r < SETTINGS_SCOPE_RANGE_COUNT; ++r) {
                p = put_field(p, t ? rate[ch][r] : bias[ch][r]);
            }
        }
    }
    send_line(line, p);
}

// CAL:SET <36 numbers in the order of CAL?>
static void cmd_cal_set(const char *arg) {
    int32_t v[4u * SETTINGS_SCOPE_RANGE_COUNT];
    uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT];
    uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT];
    uint8_t r;

    if (!parse_list(arg, v, (uint8_t)(4u * SETTINGS_SCOPE_RANGE_COUNT), 0)) {
        reply_err("BAD_ARG");
        return;
    }
    for (uint8_t ch = 0; ch < 2u; ++ch) {
        for (uint8_t i = 0; i < SETTINGS_SCOPE_RANGE_COUNT; ++i) {
            int32_t b = v[ch * SETTINGS_SCOPE_RANGE_COUNT + i];
            int32_t k = v[(2u + ch) * SETTINGS_SCOPE_RANGE_COUNT + i];
            bias[ch][i] = (uint16_t)(b > 65535 ? 65535 : b);
            rate[ch][i] = (uint16_t)(k > 65535 ? 65535 : k);
        }
    }
    r = ui_remote_cal_set(bias, rate);
    if (r == UI_REMOTE_OK) {
        reply_text("OK");
    } else {
        reply_err(r == UI_REMOTE_BUSY ? "BUSY" : "OUT_OF_RANGE");
    }
}

static void cmd_cal_zero(void) {
    uint8_t r = ui_remote_cal_zero_start();

    if (r == UI_REMOTE_OK) {
        reply_text("OK");
    } else {
        reply_err(r == UI_REMOTE_BUSY ? "BUSY" : "NOT_IN_SCOPE");
    }
}

// CALZERO,<state>,<range>,<failed channels>,<before CH1 x9>,<before CH2 x9>,<after CH1 x9>,<after CH2 x9>
static void cmd_cal_zero_status(void) {
    ui_remote_cal_status_t st;
    char line[320]; // 36 values of up to 7 characters
    char *p = put_str(line, "CALZERO");

    ui_remote_cal_zero_status(&st);
    p = put_field(p, st.state);
    p = put_field(p, st.range);
    p = put_field(p, st.error_mask);
    for (uint8_t t = 0; t < 2u; ++t) {
        for (uint8_t ch = 0; ch < 2u; ++ch) {
            for (uint8_t r = 0; r < SETTINGS_SCOPE_RANGE_COUNT; ++r) {
                p = put_str(p, ",");
                p = put_i32(p, t ? st.after_x10[ch][r] : st.before_x10[ch][r]);
            }
        }
    }
    send_line(line, p);
}

// --- dispatcher -------------------------------------------------------------

// Fork commands that this firmware does not have (yet). They get an error
// instead of silence so the client does not wait for a timeout.
static uint8_t unsupported(const char *cmd) {
    // SCPI (":MEAS:VPP?", "*OPC?", ...).
    return cmd[0] == ':' || cmd[0] == '*';
}

uint8_t remote_execute(const char *cmd) {
    const char *arg;

    if (equals(cmd, "*IDN?")) {
        cmd_idn();
    } else if (equals(cmd, "STATE?")) {
        cmd_state();
    } else if (equals(cmd, "SETTINGS?")) {
        cmd_settings();
    } else if (equals(cmd, "DIAG?")) {
        cmd_diag();
    } else if (equals(cmd, "LOG?")) {
        cmd_log();
    } else if (equals(cmd, "CAL?")) {
        cmd_cal_get();
    } else if ((arg = after(cmd, "CAL:SET ")) != 0) {
        cmd_cal_set(arg);
    } else if (equals(cmd, "CAL:ZERO")) {
        cmd_cal_zero();
    } else if (equals(cmd, "CAL:ZERO?")) {
        cmd_cal_zero_status();
    } else if ((arg = after(cmd, "STREAM")) != 0 && (*arg == ' ' || *arg == '?')) {
        cmd_stream(arg);
    } else if (equals(cmd, "DMM?")) {
        cmd_dmm();
    } else if ((arg = after(cmd, "DMM:MODE ")) != 0) {
        cmd_dmm_mode(arg);
    } else if ((arg = after(cmd, "KEY ")) != 0) {
        cmd_key(arg);
    } else if (equals(cmd, "SCREEN?")) {
        cmd_screen();
    } else if (equals(cmd, "SCOPE?")) {
        cmd_scope();
    } else if (equals(cmd, "SCOPE:ALL?")) {
        cmd_scope_all();
    } else if (equals(cmd, "SCOPECFG?")) {
        cmd_cfg_get();
    } else if ((arg = after(cmd, "SCOPECFG ")) != 0) {
        cmd_cfg_set(arg);
    } else if (equals(cmd, "GEN?")) {
        cmd_gen_get();
    } else if (equals(cmd, "GEN:WAVES?")) {
        cmd_gen_waves();
    } else if ((arg = after(cmd, "GEN ")) != 0) {
        cmd_gen_set(arg);
    } else if (unsupported(cmd)) {
        reply_err("UNSUPPORTED");
    } else {
        return 0;
    }
    ui_remote_keepalive(); // a host at work counts as activity (no auto power-off)
    return 1;
}

void remote_line_too_long(void) {
    reply_err("LINE_TOO_LONG");
}
