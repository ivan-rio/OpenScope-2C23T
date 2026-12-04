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

// --- SCPI subset -------------------------------------------------------------
// Lines that start with ':' or '*', or with a SCPI root below (MEAS, WAV, CHAN1,
// SOUR, OUTP, ...). Commands without '?' send nothing back, as SCPI requires;
// :SYST:ERR? reads the last error. Volts in V, frequency in Hz, time in s.

static int16_t scpi_error;       // 0 or the last SCPI error code
static uint8_t scpi_wave_source; // 0 = CHAN1, 1 = CHAN2

// One SCPI word: the short form is the capitals of the pattern, the long form all of it.
static uint8_t scpi_word(const char **p, const char *pattern) {
    const char *s = *p;
    uint8_t len = 0;
    uint8_t short_len = 0;
    uint8_t long_len = 0;

    while (s[len] && s[len] != ':' && s[len] != ' ' && s[len] != '?') {
        ++len;
    }
    while (pattern[long_len]) {
        if (pattern[long_len] >= 'A' && pattern[long_len] <= 'Z') {
            short_len = (uint8_t)(long_len + 1u);
        }
        ++long_len;
    }
    if (len != short_len && len != long_len) {
        return 0;
    }
    for (uint8_t i = 0; i < len; ++i) {
        char c = pattern[i];
        if (c >= 'a' && c <= 'z') {
            c = (char)(c - 'a' + 'A');
        }
        if (s[i] != c) {
            return 0;
        }
    }
    *p = s + len;
    return 1;
}

// As scpi_word, with a channel number 1 or 2 at the end (CHAN1, CHANNEL2).
static uint8_t scpi_word_ch(const char **p, const char *pattern, uint8_t *ch) {
    char word[16];
    const char *s = *p;
    const char *w = word;
    uint8_t n = 0;

    while (s[n] && s[n] != ':' && s[n] != ' ' && s[n] != '?' && n < sizeof(word) - 1u) {
        word[n] = s[n];
        ++n;
    }
    if (n < 2u || (word[n - 1u] != '1' && word[n - 1u] != '2')) {
        return 0;
    }
    *ch = (uint8_t)(word[n - 1u] - '1');
    word[n - 1u] = 0;
    if (!scpi_word(&w, pattern) || *w) {
        return 0;
    }
    *p = s + n;
    return 1;
}

static uint8_t scpi_sep(const char **p) {
    if (**p == ':') {
        ++*p;
        return 1;
    }
    return 0;
}

static void scpi_fail(int16_t code) {
    scpi_error = code;
}

// A number with decimal point and exponent (1.5, 2E3, 0.25E-1) -> value x 10^scale, integer.
static uint8_t scpi_number(const char *s, int8_t scale, int32_t *out) {
    int32_t mant = 0;
    int8_t exp10 = 0;
    uint8_t neg = 0;
    uint8_t digits = 0;
    uint8_t frac = 0;

    while (*s == ' ') {
        ++s;
    }
    if (*s == '-' || *s == '+') {
        neg = (uint8_t)(*s == '-');
        ++s;
    }
    while ((*s >= '0' && *s <= '9') || (*s == '.' && !frac)) {
        if (*s == '.') {
            frac = 1;
        } else if (mant < 100000000) {
            mant = mant * 10 + (*s - '0');
            exp10 = (int8_t)(exp10 - (frac ? 1 : 0));
            digits = 1;
        } else if (!frac) {
            ++exp10; // integer digits past the precision
        }
        ++s;
    }
    if (!digits) {
        return 0;
    }
    if (*s == 'E') {
        int8_t e = 0;
        uint8_t eneg = 0;

        ++s;
        if (*s == '-' || *s == '+') {
            eneg = (uint8_t)(*s == '-');
            ++s;
        }
        if (*s < '0' || *s > '9') {
            return 0;
        }
        while (*s >= '0' && *s <= '9' && e < 30) {
            e = (int8_t)(e * 10 + (*s++ - '0'));
        }
        exp10 = (int8_t)(exp10 + (eneg ? -e : e));
    }
    while (*s == ' ') {
        ++s;
    }
    if (*s) {
        return 0;
    }
    exp10 = (int8_t)(exp10 + scale);
    while (exp10 > 0) {
        if (mant > 214748364) {
            return 0;
        }
        mant *= 10;
        --exp10;
    }
    while (exp10 < 0) {
        mant /= 10;
        ++exp10;
    }
    *out = neg ? -mant : mant;
    return 1;
}

// value x 10^exp written as "<integer>E<exponent>" (Python float() and pyvisa read it).
static char *put_sci(char *p, int32_t value, int8_t exp) {
    p = put_i32(p, value);
    p = put_str(p, "E");
    return put_i32(p, exp);
}

static void reply_sci(int32_t value, int8_t exp) {
    char line[32];
    char *p = put_sci(line, value, exp);

    send_line(line, p);
}

static const char *scpi_arg(const char *p) {
    while (*p == ' ') {
        ++p;
    }
    return p;
}

static void scpi_waveform(const char *p) {
    uint16_t count, view_start, view_count, trig;
    uint32_t period_ns;
    const uint8_t *raw;
    uint8_t ch = 0;

    if (scpi_word(&p, "SOURce")) {
        if (*p == '?') {
            reply_text(scpi_wave_source ? "CHAN2" : "CHAN1");
        } else if (*p == ' ' && (p = scpi_arg(p), scpi_word_ch(&p, "CHANnel", &ch)) && !*p) {
            scpi_wave_source = ch;
        } else {
            scpi_fail(-224);
        }
        return;
    }
    if (scpi_word(&p, "DATA") && *p == '?') {
        char hdr[8];
        char *h = hdr;

        raw = ui_remote_scope_raw(&count, &view_start, &view_count, &trig, &period_ns);
        if (!raw) {
            count = 0;
        }
        // IEEE 488.2 definite length block: #4NNNN, the bytes, newline.
        h = put_str(h, "#4");
        *h++ = (char)('0' + count / 1000u % 10u);
        *h++ = (char)('0' + count / 100u % 10u);
        *h++ = (char)('0' + count / 10u % 10u);
        *h++ = (char)('0' + count % 10u);
        if (!send_bytes(hdr, (uint32_t)(h - hdr)) || (raw && !send_channel(raw, count, scpi_wave_source))) {
            return;
        }
        (void)send_bytes("\n", 1);
        return;
    }
    if (scpi_word(&p, "PREamble") && *p == '?') {
        char line[160];
        char *q;

        raw = ui_remote_scope_raw(&count, &view_start, &view_count, &trig, &period_ns);
        if (!raw) {
            count = 0;
        }
        // Rigol order: format (0 = BYTE), type (0), points, 1, x increment, x origin, 0,
        // y increment (V per count), y origin 0, y reference 128.
        q = put_str(line, "0,0,");
        q = put_u32(q, count);
        q = put_str(q, ",1,");
        q = put_sci(q, (int32_t)period_ns, -9);
        q = put_str(q, ",");
        q = put_sci(q, -(int32_t)((uint32_t)trig * period_ns), -9);
        q = put_str(q, ",0,");
        q = put_sci(q, (int32_t)ui_remote_uv_per_count(scpi_wave_source), -6);
        q = put_str(q, ",0,128");
        send_line(line, q);
        return;
    }
    scpi_fail(-113);
}

static void scpi_measure(const char *p) {
    static const char *const names[] = {"VPP", "VMAX", "VMIN", "VAVerage", "VRMS", "FREQuency"};
    uint8_t what = 0xFFu;
    uint8_t ch = 0;
    uint8_t ok;
    int32_t v;

    for (uint8_t i = 0; i < 6u; ++i) {
        if (scpi_word(&p, names[i])) {
            what = i;
            break;
        }
    }
    if (what == 0xFFu && scpi_word(&p, "VAVG")) {
        what = UI_REMOTE_MEAS_VAVG; // Rigol spelling
    }
    if (what == 0xFFu || *p != '?') {
        scpi_fail(-113);
        return;
    }
    ++p;
    p = scpi_arg(p);
    if (*p && (!scpi_word_ch(&p, "CHANnel", &ch) || *p)) {
        scpi_fail(-224);
        return;
    }
    v = ui_remote_measure(ch, what, &ok);
    if (!ok) {
        reply_text("9.9E37"); // SCPI "no value"
    } else if (what == UI_REMOTE_MEAS_FREQ) {
        reply_sci(v, 0);
    } else {
        reply_sci(v, -3);
    }
}

static void scpi_channel(uint8_t ch, const char *p) {
    ui_remote_cfg_t cfg;
    const int16_t *c;

    ui_remote_scope_cfg_get(&cfg);
    c = &cfg.v[6 + ch * 5]; // enabled, x10 probe, V/div index, DC, position
    if (scpi_word(&p, "SCALe") && *p == '?') {
        ui_remote_scope_snapshot(&scope_snapshot);
        reply_sci((int32_t)scope_snapshot.vdiv_mv[ch], -3);
    } else if (scpi_word(&p, "COUPling") && *p == '?') {
        reply_text(c[3] ? "DC" : "AC");
    } else if (scpi_word(&p, "DISPlay") && *p == '?') {
        reply_text(c[0] ? "1" : "0");
    } else if (scpi_word(&p, "PROBe") && *p == '?') {
        reply_text(c[1] ? "10" : "1");
    } else {
        scpi_fail(-113);
    }
}

static void scpi_gen_apply(const ui_remote_gen_t *g) {
    uint8_t r = ui_remote_gen_set(g);

    if (r != UI_REMOTE_OK) {
        scpi_fail(r == UI_REMOTE_WRONG_MODE ? -221 : -222); // settings conflict / out of range
    }
}

static void scpi_source(const char *p) {
    ui_remote_gen_t g;
    int32_t v;

    ui_remote_gen_get(&g);
    if (scpi_word(&p, "FUNCtion")) {
        uint8_t r = 0xFFu;

        if (*p == '?') {
            reply_text(g.wave < SIGGEN_WAVE_COUNT ? wave_names[g.wave] : "");
            return;
        }
        p = scpi_arg(p);
        for (uint8_t w = 0; w < SIGGEN_WAVE_COUNT; ++w) {
            if (equals(p, wave_names[w]) && ui_remote_gen_wave_valid(w)) {
                r = w;
            }
        }
        if (r == 0xFFu && scpi_number(p, 0, &v) && v >= 0 && v < SIGGEN_WAVE_COUNT) {
            r = (uint8_t)v;
        }
        if (r == 0xFFu) {
            scpi_fail(-224);
            return;
        }
        g.wave = r;
    } else if (scpi_word(&p, "FREQuency")) {
        if (*p == '?') {
            reply_sci((int32_t)g.freq_hz, 0);
            return;
        }
        if (!scpi_number(p, 0, &v) || v < 0) {
            scpi_fail(-224);
            return;
        }
        g.freq_hz = (uint32_t)v;
    } else if (scpi_word(&p, "VOLTage")) {
        if (*p == '?') {
            reply_sci(g.amp_tenths_v, -1);
            return;
        }
        if (!scpi_number(p, 1, &v) || v < 0 || v > 255) {
            scpi_fail(-224);
            return;
        }
        g.amp_tenths_v = (uint8_t)v;
    } else if (scpi_word(&p, "DCYCle")) {
        if (*p == '?') {
            reply_sci(g.duty_percent, 0);
            return;
        }
        if (!scpi_number(p, 0, &v) || v < 0 || v > 255) {
            scpi_fail(-224);
            return;
        }
        g.duty_percent = (uint8_t)v;
    } else {
        scpi_fail(-113);
        return;
    }
    scpi_gen_apply(&g);
}

static void scpi_output(const char *p) {
    ui_remote_gen_t g;

    ui_remote_gen_get(&g);
    if (*p == '?') {
        reply_text(g.running ? "1" : "0");
        return;
    }
    p = scpi_arg(p);
    if (equals(p, "ON") || equals(p, "1")) {
        g.running = 1;
    } else if (equals(p, "OFF") || equals(p, "0")) {
        g.running = 0;
    } else {
        scpi_fail(-224);
        return;
    }
    scpi_gen_apply(&g);
}

static void scpi_run(uint8_t run, uint8_t single) {
    if (ui_remote_set_running(run, single) != UI_REMOTE_OK) {
        scpi_fail(-221);
    }
}

static void scpi_execute(const char *p) {
    uint8_t ch;

    scpi_sep(&p);
    if (equals(p, "*OPC?")) {
        reply_text("1");
    } else if (equals(p, "*CLS")) {
        scpi_error = 0;
    } else if (scpi_word(&p, "RUN") && !*p) {
        scpi_run(1, 0);
    } else if (scpi_word(&p, "STOP") && !*p) {
        scpi_run(0, 0);
    } else if (scpi_word(&p, "SINGle") && !*p) {
        scpi_run(1, 1);
    } else if (scpi_word(&p, "WAVeform") && scpi_sep(&p)) {
        scpi_waveform(p);
    } else if (scpi_word(&p, "MEASure") && scpi_sep(&p)) {
        scpi_measure(p);
    } else if (scpi_word_ch(&p, "CHANnel", &ch) && scpi_sep(&p)) {
        scpi_channel(ch, p);
    } else if (scpi_word(&p, "TIMebase") && scpi_sep(&p) && scpi_word(&p, "SCALe") && *p == '?') {
        reply_sci((int32_t)ui_remote_timebase_ns_per_div(), -9);
    } else if (scpi_word(&p, "SOURce") && scpi_sep(&p)) {
        scpi_source(p);
    } else if (scpi_word(&p, "OUTPut")) {
        scpi_output(p);
    } else if (scpi_word(&p, "DMM") && scpi_sep(&p)) {
        if (scpi_word(&p, "READ") && *p == '?') {
            reply_text(dmm_value_text());
        } else if (scpi_word(&p, "UNIT") && *p == '?') {
            reply_text(dmm_unit_text());
        } else {
            scpi_fail(-113);
        }
    } else if (scpi_word(&p, "SYSTem") && scpi_sep(&p) && scpi_word(&p, "ERRor") && *p == '?') {
        static const struct {
            int16_t code;
            const char *text;
        } texts[] = {
            {0, "0,\"No error\""},
            {-113, "-113,\"Undefined header\""},
            {-221, "-221,\"Settings conflict\""},
            {-222, "-222,\"Data out of range\""},
            {-224, "-224,\"Illegal parameter value\""},
        };
        const char *text = texts[0].text;

        for (uint8_t i = 0; i < sizeof(texts) / sizeof(texts[0]); ++i) {
            if (texts[i].code == scpi_error) {
                text = texts[i].text;
            }
        }
        reply_text(text);
        scpi_error = 0;
    } else {
        scpi_fail(-113);
    }
}

// SCPI without the leading colon is taken only for roots the $-protocol does not
// use (its MODE:, KEY:, GEN:, SCOPE: stay with the CDC handler).
static uint8_t scpi_line(const char *cmd) {
    static const char *const roots[] = {
        "RUN", "STOP", "SINGle", "WAVeform", "MEASure", "TIMebase", "SOURce", "OUTPut", "SYSTem", "DMM",
    };
    const char *p;
    uint8_t ch;

    if (cmd[0] == ':' || cmd[0] == '*') {
        return 1;
    }
    for (uint8_t i = 0; i < sizeof(roots) / sizeof(roots[0]); ++i) {
        p = cmd;
        if (scpi_word(&p, roots[i]) && (*p == ':' || *p == '?' || *p == ' ' || !*p)) {
            // DMM only with a SCPI word after it (DMM? and DMM:MODE are ours).
            return i + 1u < sizeof(roots) / sizeof(roots[0]) || *p == ':';
        }
    }
    p = cmd;
    return scpi_word_ch(&p, "CHANnel", &ch) && *p == ':';
}

// --- dispatcher -------------------------------------------------------------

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
    } else if (scpi_line(cmd)) {
        scpi_execute(cmd); // ":MEAS:VPP? CHAN1", "MEAS:VPP?", "*OPC?"
    } else {
        return 0;
    }
    ui_remote_keepalive(); // a host at work counts as activity (no auto power-off)
    return 1;
}

void remote_line_too_long(void) {
    reply_err("LINE_TOO_LONG");
}
