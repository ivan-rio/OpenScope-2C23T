// Host test for the pc-client line protocol: reply formats, argument parsing
// and which commands are left to the $-protocol CDC handler.
#include "../src/remote.c"
#include "../src/debuglog.c"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static char out[200000];
static size_t out_len;
static uint8_t stream_on = 1;
static uint32_t injected;
static int16_t cfg_seen[UI_REMOTE_CFG_FIELDS];
static ui_remote_gen_t gen_seen;
static uint8_t dmm_mode_seen = 0xFF;
static uint8_t mode_is_dmm = 1;
static uint16_t framebuffer[LCD_WIDTH * LCD_HEIGHT];
static uint8_t capture[2 * 2048];
static uint32_t now_ms = 5000;

uint32_t board_millis(void) { return now_ms; }

uint8_t usb_cdc_write(const uint8_t *data, uint32_t len, uint16_t timeout_ms) {
    (void)timeout_ms;
    assert(out_len + len <= sizeof(out));
    memcpy(out + out_len, data, len);
    out_len += len;
    return 1;
}
void usb_cdc_set_stream(uint8_t on) { stream_on = on; }
void usb_diag_counters(uint16_t out[USB_DIAG_COUNT]) {
    for (unsigned i = 0; i < USB_DIAG_COUNT; ++i) out[i] = (uint16_t)i;
}
void usb_diag_timing(usb_timing_t *t) {
    t->cpu_khz = 240000;
    t->delay1_us = 1000;
    t->loop_avg_x10 = 113;
    t->loop_max_ms = 20;
    t->loops = 470;
}
uint8_t usb_cdc_stream_enabled(void) { return stream_on; }
const uint16_t *lcd_framebuffer(void) { return framebuffer; }
const char *dmm_value_text(void) { return "1.234"; }
const char *dmm_unit_text(void) { return "V"; }
uint8_t dmm_reading_is_real(void) { return 1; }
void ui_inject_keys(uint32_t events) { injected |= events; }
void ui_remote_keepalive(void) {}
void ui_remote_get_state(ui_remote_state_t *st) {
    st->mode = mode_is_dmm ? 0 : 1;
    st->overlay = 0;
    st->dmm_mode = 1;
    st->scope_display = 0;
}
uint8_t ui_remote_set_dmm_mode(uint8_t mode) {
    dmm_mode_seen = mode;
    return mode_is_dmm;
}
void ui_remote_scope_snapshot(ui_remote_scope_t *s) {
    memset(s, 0, sizeof(*s));
    s->valid = 1;
    s->count = UI_REMOTE_SCOPE_POINTS;
    s->enabled[0] = 1;
    s->vdiv_mv[0] = 1000;
    s->sample_period_ns = 400;
    s->frame_id = 7;
    for (unsigned i = 0; i < UI_REMOTE_SCOPE_POINTS; ++i) {
        s->samples[0][i] = (uint8_t)i;
        s->samples[1][i] = 128;
    }
}
const uint8_t *ui_remote_scope_raw(uint16_t *count, uint16_t *view_start, uint16_t *view_count,
                                   uint16_t *trig_index, uint32_t *period_ns) {
    for (unsigned i = 0; i < 2048; ++i) {
        capture[2 * i] = (uint8_t)i;
        capture[2 * i + 1] = (uint8_t)(255 - (i & 0xFF));
    }
    *count = 2048;
    *view_start = 100;
    *view_count = 600;
    *trig_index = 400;
    *period_ns = 200;
    return capture;
}
void ui_remote_scope_cfg_get(ui_remote_cfg_t *c) {
    for (int i = 0; i < UI_REMOTE_CFG_FIELDS; ++i) c->v[i] = (int16_t)(i - 5);
    c->running = 1;
    c->timebase_count = 26;
    c->vdiv_count = 9;
}
uint8_t ui_remote_scope_cfg_set(const int16_t v[UI_REMOTE_CFG_FIELDS]) {
    memcpy(cfg_seen, v, sizeof(cfg_seen));
    return mode_is_dmm ? UI_REMOTE_WRONG_MODE : UI_REMOTE_OK;
}
void ui_remote_gen_get(ui_remote_gen_t *g) {
    g->running = 1;
    g->wave = 0;
    g->wave_count = 3;
    g->freq_hz = 1000;
    g->duty_percent = 50;
    g->amp_tenths_v = 33;
}
uint8_t ui_remote_gen_set(const ui_remote_gen_t *g) {
    gen_seen = *g;
    return g->amp_tenths_v > 33u ? UI_REMOTE_OUT_OF_RANGE : UI_REMOTE_OK;
}
uint8_t ui_remote_gen_wave_valid(uint8_t wave) { return wave != 1u; }
static uint8_t run_seen = 0xFF, single_seen = 0xFF;
int32_t ui_remote_measure(uint8_t ch, uint8_t what, uint8_t *ok) {
    *ok = ch == 0;
    return what == UI_REMOTE_MEAS_FREQ ? 1000 : (what == UI_REMOTE_MEAS_VMIN ? -250 : 3300);
}
uint32_t ui_remote_uv_per_count(uint8_t ch) { return ch ? 0 : 37736; }
uint8_t ui_remote_set_running(uint8_t run, uint8_t single) {
    run_seen = run;
    single_seen = single;
    return mode_is_dmm ? UI_REMOTE_WRONG_MODE : UI_REMOTE_OK;
}
uint32_t ui_remote_timebase_ns_per_div(void) { return 50000; }
static uint16_t cal_bias[2][SETTINGS_SCOPE_RANGE_COUNT];
static uint16_t cal_rate[2][SETTINGS_SCOPE_RANGE_COUNT];
static uint8_t cal_busy;
void ui_remote_cal_get(uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT], uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT]) {
    memcpy(bias, cal_bias, sizeof(cal_bias));
    memcpy(rate, cal_rate, sizeof(cal_rate));
}
uint8_t ui_remote_cal_set(const uint16_t bias[2][SETTINGS_SCOPE_RANGE_COUNT],
                          const uint16_t rate[2][SETTINGS_SCOPE_RANGE_COUNT]) {
    if (cal_busy) return UI_REMOTE_BUSY;
    for (unsigned ch = 0; ch < 2; ++ch)
        for (unsigned r = 0; r < SETTINGS_SCOPE_RANGE_COUNT; ++r)
            if (bias[ch][r] > 4095u || !rate[ch][r] || rate[ch][r] > 4095u) return UI_REMOTE_OUT_OF_RANGE;
    memcpy(cal_bias, bias, sizeof(cal_bias));
    memcpy(cal_rate, rate, sizeof(cal_rate));
    return UI_REMOTE_OK;
}
uint8_t ui_remote_cal_zero_start(void) {
    if (cal_busy) return UI_REMOTE_BUSY;
    if (mode_is_dmm) return UI_REMOTE_WRONG_MODE;
    cal_busy = 1;
    return UI_REMOTE_OK;
}
void ui_remote_cal_zero_status(ui_remote_cal_status_t *st) {
    memset(st, 0, sizeof(*st));
    st->state = cal_busy ? UI_CAL_ZERO_RUNNING : UI_CAL_ZERO_DONE;
    st->range = 4;
    st->error_mask = 2;
    st->before_x10[0][0] = -123;
    st->after_x10[1][8] = 7;
}
void ui_remote_settings(uint8_t out[UI_REMOTE_SETTINGS_FIELDS]) {
    static const uint8_t v[UI_REMOTE_SETTINGS_FIELDS] = {3, 4, 1, 2, 1, 0, 0};
    memcpy(out, v, sizeof(v));
}

// Runs a command; returns the reply text (binary bodies included).
static const char *run(const char *cmd, uint8_t expect_handled) {
    out_len = 0;
    uint8_t handled = remote_execute(cmd);
    if (handled != expect_handled) {
        fprintf(stderr, "%s: handled=%u\n", cmd, handled);
        assert(0);
    }
    out[out_len] = 0;
    return out;
}

int main(void) {
    const char *hdr;
    assert(!strcmp(run("*IDN?", 1), "F2C23T,OpenScope-USB-3," HW_TARGET_NAME "\n"));
    assert(!strcmp(run("STATE?", 1), "STATE,0,0,1,0\n"));
    assert(!strcmp(run("SETTINGS?", 1), "SETTINGS,3,4,1,2,1,0,0\n"));
    assert(!strcmp(run("DIAG?", 1), "DIAG,0,1,2,3,4,5,6,7,8,240000,1000,113,20,470\n"));
    assert(!strcmp(run("DMM?", 1), "DMM,1,1.234,V,1\n"));
    assert(!strcmp(run("DMM:MODE 3", 1), "OK\n") && dmm_mode_seen == 3);
    assert(!strcmp(run("DMM:MODE 99", 1), "ERR,BAD_ARG\n"));
    assert(!strcmp(run("DMM:MODE X", 1), "ERR,BAD_ARG\n"));

    assert(!strcmp(run("KEY MENU", 1), "OK\n") && injected == KEY_MENU);
    assert(!strcmp(run("KEY MOVE_LONG", 1), "OK\n") && (injected & KEY_MOVE_LONG));
    assert(!strcmp(run("KEY POWER", 1), "ERR,UNKNOWN_KEY\n"));

    assert(!strcmp(run("STREAM 0", 1), "OK\n") && !stream_on);
    assert(!strcmp(run("STREAM?", 1), "STREAM,0\n"));
    assert(!strcmp(run("STREAM 1", 1), "OK\n") && stream_on);
    assert(!strcmp(run("STREAM 2", 1), "ERR,BAD_ARG\n"));

    // LOG?: an empty log, then two entries in order, then a full ring.
    assert(!strcmp(run("LOG?", 1), "BIN,LOG,0,0,5000,0,128\n\n"));
    now_ms = 100;
    dlog(DLOG_BOOT, 0);
    now_ms = 0x01020304;
    dlog(DLOG_MODE, 0x0201);
    now_ms = 6000;
    run("LOG?", 1);
    hdr = "BIN,LOG,16,2,6000,0,128\n";
    assert(!strncmp(out, hdr, strlen(hdr)) && out_len == strlen(hdr) + 16u + 1u);
    {
        static const uint8_t want[16] = {100, 0, 0, 0, 0, 0, 0, 1, 4, 3, 2, 1, 1, 2, 0, 7};
        assert(!memcmp(out + strlen(hdr), want, sizeof(want)) && out[out_len - 1] == '\n');
    }
    for (unsigned i = 0; i < DLOG_CAPACITY + 5u; ++i) dlog(DLOG_USB, i);
    run("LOG?", 1);
    hdr = "BIN,LOG,1024,128,6000,5,128\n";
    assert(!strncmp(out, hdr, strlen(hdr)) && out_len == strlen(hdr) + 1024u + 1u);
    assert((uint8_t)out[strlen(hdr) + 4] == 5u); // the oldest kept entry is number 5
    assert(dlog_count() == 0);

    // SCREEN?: header, 153600 bytes, newline.
    run("SCREEN?", 1);
    hdr = "BIN,SCREEN,153600,320,240,RGB565LE\n";
    assert(!strncmp(out, hdr, strlen(hdr)));
    assert(out_len == strlen(hdr) + 153600u + 1u && out[out_len - 1] == '\n');

    // SCOPE?: 300 points per channel, CH1 then CH2.
    run("SCOPE?", 1);
    hdr = "BIN,SCOPE,600,1,0,300,400,7,1,1000,0,0,0,0,0,0,0,0\n";
    assert(!strncmp(out, hdr, strlen(hdr)));
    assert(out_len == strlen(hdr) + 600u + 1u);
    assert((uint8_t)out[strlen(hdr) + 5] == 5 && (uint8_t)out[strlen(hdr) + 300] == 128);

    // SCOPE:ALL?: de-interleaved channels and the window fields.
    run("SCOPE:ALL?", 1);
    hdr = "BIN,SCOPEALL,4096,1,0,2048,200,7,1,1000,0,0,0,0,0,0,0,0,100,600,400\n";
    assert(!strncmp(out, hdr, strlen(hdr)));
    assert(out_len == strlen(hdr) + 4096u + 1u);
    assert((uint8_t)out[strlen(hdr) + 3] == 3 && (uint8_t)out[strlen(hdr) + 2048 + 3] == 252);

    assert(!strcmp(run("SCOPECFG?", 1),
                   "SCOPECFG,-5,-4,-3,-2,-1,0,1,2,3,4,5,6,7,8,9,10,1,26,9\n"));
    mode_is_dmm = 0;
    assert(!strcmp(run("SCOPECFG 4,0,1,0,128,-12,1,0,3,1,0,1,1,5,0,-7", 1), "OK\n"));
    assert(cfg_seen[0] == 4 && cfg_seen[5] == -12 && cfg_seen[15] == -7);
    assert(!strcmp(run("SCOPECFG 4,0,1", 1), "ERR,BAD_ARG\n"));
    assert(!strcmp(run("SCOPECFG 4,0,1,0,128,0,1,0,3,1,0,1,1,5,0,0,9", 1), "ERR,BAD_ARG\n"));
    assert(!strcmp(run("SCOPECFG 4,0,1,0,99999,0,1,0,3,1,0,1,1,5,0,0", 1), "ERR,OUT_OF_RANGE\n"));
    mode_is_dmm = 1;
    assert(!strcmp(run("SCOPECFG 4,0,1,0,128,0,1,0,3,1,0,1,1,5,0,0", 1), "ERR,NOT_IN_SCOPE\n"));

    assert(!strcmp(run("GEN?", 1), "GEN,1,0,1000,50,33,3\n"));
    assert(!strcmp(run("GEN:WAVES?", 1), "WAVES,0=SINE,2=SAW\n"));
    assert(!strcmp(run("GEN 1,2,5000,25,20", 1), "OK\n"));
    assert(gen_seen.running == 1 && gen_seen.wave == 2 && gen_seen.freq_hz == 5000 &&
           gen_seen.duty_percent == 25 && gen_seen.amp_tenths_v == 20);
    assert(!strcmp(run("GEN 1,2,5000,25,40", 1), "ERR,OUT_OF_RANGE\n"));
    assert(!strcmp(run("GEN 1,2,-5,25,20", 1), "ERR,BAD_ARG\n"));

    // Fork commands not in this firmware fail fast.
    // CAL?, CAL:SET, CAL:ZERO, CAL:ZERO?
    {
        char set[400] = "CAL:SET ";
        char want[400] = "CAL";
        for (unsigned i = 0; i < 36; ++i) {
            char num[16];
            snprintf(num, sizeof(num), "%s%u", i ? "," : "", i < 18 ? 2000u + i : 100u + i);
            strcat(set, num);
            snprintf(num, sizeof(num), ",%u", i < 18 ? 2000u + i : 100u + i);
            strcat(want, num);
        }
        strcat(want, "\n");
        assert(!strcmp(run(set, 1), "OK\n"));
        assert(cal_bias[0][0] == 2000 && cal_bias[1][8] == 2017 && cal_rate[0][0] == 118 && cal_rate[1][8] == 135);
        assert(!strcmp(run("CAL?", 1), want));
        assert(!strcmp(run("CAL:SET 1,2,3", 1), "ERR,BAD_ARG\n"));
        set[8] = '9'; set[9] = '0'; set[10] = '0'; set[11] = '0'; // first bias 9000
        assert(!strcmp(run(set, 1), "ERR,OUT_OF_RANGE\n"));
        mode_is_dmm = 1;
        assert(!strcmp(run("CAL:ZERO", 1), "ERR,NOT_IN_SCOPE\n"));
        mode_is_dmm = 0;
        assert(!strcmp(run("CAL:ZERO", 1), "OK\n"));
        assert(!strcmp(run("CAL:ZERO", 1), "ERR,BUSY\n"));
        assert(!strcmp(run("CAL:SET 1,2,3", 1), "ERR,BAD_ARG\n"));
        assert(!strncmp(run("CAL:ZERO?", 1), "CALZERO,1,4,2,-123,0,", 21));
        cal_busy = 0;
        const char *z = run("CAL:ZERO?", 1);
        assert(!strncmp(z, "CALZERO,2,4,2,-123,", 19) && !strcmp(z + strlen(z) - 3, ",7\n"));
        unsigned commas = 0;
        for (const char *c = z; *c; ++c) commas += *c == ',';
        assert(commas == 39);
        mode_is_dmm = 1;
    }
    // SCPI subset.
    assert(!strcmp(run(":MEAS:VPP? CHAN1", 1), "3300E-3\n"));
    assert(!strcmp(run("MEAS:VMIN?", 1), "-250E-3\n"));
    assert(!strcmp(run(":MEASURE:FREQUENCY? CHANNEL1", 1), "1000E0\n"));
    assert(!strcmp(run(":MEAS:VAVG? CHAN2", 1), "9.9E37\n"));
    assert(!strcmp(run("*OPC?", 1), "1\n"));
    assert(!strcmp(run(":TIM:SCAL?", 1), "50000E-9\n"));
    assert(!strcmp(run(":CHAN1:SCAL?", 1), "1000E-3\n"));
    assert(!strcmp(run("CHAN2:COUP?", 1), "DC\n")); // cfg v[14] = 9
    assert(!strcmp(run(":WAV:SOUR?", 1), "CHAN1\n"));
    assert(!strcmp(run(":WAV:PRE?", 1), "0,0,2048,1,200E-9,-80000E-9,0,37736E-6,0,128\n"));
    run(":WAV:DATA?", 1);
    assert(out_len == 6u + 2048u + 1u && !strncmp(out, "#42048", 6) && (uint8_t)out[6 + 5] == 5u);
    assert(!strcmp(run(":WAV:SOUR CHAN2", 1), ""));
    run(":WAV:DATA?", 1);
    assert((uint8_t)out[6] == 255u);
    run(":WAV:SOUR CHAN1", 1);
    mode_is_dmm = 0;
    assert(!strcmp(run(":SING", 1), "") && run_seen == 1 && single_seen == 1);
    assert(!strcmp(run("STOP", 1), "") && run_seen == 0 && single_seen == 0);
    assert(!strcmp(run(":SOUR:FREQ 2.5E3", 1), "") && gen_seen.freq_hz == 2500);
    assert(!strcmp(run(":SOUR:VOLT 1.5", 1), "") && gen_seen.amp_tenths_v == 15);
    assert(!strcmp(run(":SOUR:FUNC SAW", 1), "") && gen_seen.wave == 2);
    assert(!strcmp(run(":SOUR:FUNC P STEP", 1), "") && gen_seen.wave == 5);
    assert(!strcmp(run(":SOUR:FUNC?", 1), "SINE\n"));
    assert(!strcmp(run(":OUTP OFF", 1), "") && gen_seen.running == 0);
    assert(!strcmp(run("OUTP?", 1), "1\n"));
    assert(!strcmp(run(":SYST:ERR?", 1), "0,\"No error\"\n"));
    run(":SOUR:VOLT 9", 1);
    assert(!strcmp(run(":SYST:ERR?", 1), "-222,\"Data out of range\"\n"));
    run(":SOUR:FUNC RECT", 1); // not offered by the generator
    assert(!strcmp(run(":SYST:ERR?", 1), "-224,\"Illegal parameter value\"\n"));
    run(":BOGUS", 1);
    assert(!strcmp(run(":SYST:ERR?", 1), "-113,\"Undefined header\"\n"));
    mode_is_dmm = 1;
    run(":RUN", 1);
    assert(!strcmp(run(":SYST:ERR?", 1), "-221,\"Settings conflict\"\n"));
    assert(!strcmp(run(":DMM:READ?", 1), "1.234\n"));
    assert(!strcmp(run("DMM:UNIT?", 1), "V\n"));

    // Upstream $-protocol commands go to the CDC handler untouched.
    static const char *const upstream[] = {
        "MODE:DCV", "MODE:SCOPE", "KEY:MENU", "GEN:?", "GEN:RUN", "GEN:FREQ:1000",
        "GEN:DUTY:?", "SCOPE:RUN", "SCOPE:TB:+", "SCOPE:FREQ?", "VER?", "UPD?", "SHOT",
        "STREAMX", "", "UNKNOWN", "RUNNING", "CHAN3:SCAL?",
    };
    for (unsigned i = 0; i < sizeof(upstream) / sizeof(upstream[0]); ++i) {
        run(upstream[i], 0);
        assert(out_len == 0);
    }

    out_len = 0;
    remote_line_too_long();
    out[out_len] = 0;
    assert(!strcmp(out, "ERR,LINE_TOO_LONG\n"));

    puts("remote: ok");
    return 0;
}
