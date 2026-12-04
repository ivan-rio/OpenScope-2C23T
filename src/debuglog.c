#include "debuglog.h"

#include "board.h"

static dlog_entry_t dlog_ring[DLOG_CAPACITY];
static uint16_t dlog_head; // next slot to write
static uint16_t dlog_used;
static uint16_t dlog_dropped;

void dlog(uint8_t type, uint32_t data) {
    dlog_entry_t *e = &dlog_ring[dlog_head];

    if (dlog_used == DLOG_CAPACITY) {
        if (dlog_dropped < 0xFFFFu) {
            ++dlog_dropped; // the oldest entry is overwritten
        }
    } else {
        ++dlog_used;
    }
    e->ms = board_millis();
    e->word = ((uint32_t)type << 24) | (data & 0x00FFFFFFu);
    dlog_head = (uint16_t)((dlog_head + 1u) % DLOG_CAPACITY);
}

uint16_t dlog_take(dlog_entry_t *out, uint16_t max) {
    uint16_t n = 0;
    uint16_t tail = (uint16_t)((dlog_head + DLOG_CAPACITY - dlog_used) % DLOG_CAPACITY);

    while (n < max && dlog_used) {
        out[n++] = dlog_ring[tail];
        tail = (uint16_t)((tail + 1u) % DLOG_CAPACITY);
        --dlog_used;
    }
    return n;
}

uint16_t dlog_count(void) {
    return dlog_used;
}

uint16_t dlog_take_dropped(void) {
    uint16_t d = dlog_dropped;

    dlog_dropped = 0;
    return d;
}
