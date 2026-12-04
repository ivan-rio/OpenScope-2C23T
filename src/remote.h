#pragma once

#include <stdint.h>

// Line protocol of the pc-client desktop program (docs/PROTOCOL.md), served on
// the same CDC port as the $-telemetry. `line` is one received command, upper
// case, without its line ending. Returns 1 when the command belonged to this
// protocol (a reply has been queued), 0 to leave it to the CDC command handler.
uint8_t remote_execute(const char *line);

// Reply for a received line that did not fit the line buffer.
void remote_line_too_long(void);
