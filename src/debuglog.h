#pragma once

#include <stdint.h>

// Device event log for LOG?: a RAM ring the PC program drains and saves to a
// file. Main loop only (not from interrupts). Type numbers match the hw-v0.4
// fork so its log viewer reads both; types that firmware had and this one
// does not record (2, 3, 8, 10, 12, 14) are left unused.

enum {
    DLOG_BOOT = 1,       // firmware start; data = 0
    DLOG_KEY_EVENT = 4,  // panel key events handed to the UI; data = KEY_* bits
    DLOG_KEY_REMOTE = 5, // keys from the PC (KEY / KEY:); data = KEY_* bits
    DLOG_LOOP_LONG = 6,  // main loop pass over 150 ms (at most 1/s); data = ms | skipped such passes << 12
    DLOG_MODE = 7,       // mode or overlay changed; data = overlay << 8 | mode
    DLOG_USB = 9,        // a DIAG? counter changed; data = index << 16 | new value
    DLOG_GEN = 11,       // generator output set; data = running << 16 | wave
    DLOG_CAL = 13,       // auto-zero; data = event << 16 | range << 8 | failed channel mask
                         //   event: 1 start, 2 range done, 0x12 done ok, 0x13 done with errors, 0x14 cancelled
};

#define DLOG_CAPACITY 128u

typedef struct {
    uint32_t ms;   // board_millis() at the event
    uint32_t word; // type << 24 | data (24 bits)
} dlog_entry_t;

void dlog(uint8_t type, uint32_t data);

// Removes up to max of the oldest entries into out; returns how many.
uint16_t dlog_take(dlog_entry_t *out, uint16_t max);
uint16_t dlog_count(void);
// Entries overwritten since the last call (the count restarts).
uint16_t dlog_take_dropped(void);
