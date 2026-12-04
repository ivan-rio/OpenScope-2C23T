#pragma once

#include <stdint.h>

typedef enum {
    BOOT_EXPORT_OK,
    BOOT_EXPORT_BUSY,
    BOOT_EXPORT_PROTECTED,
    BOOT_EXPORT_INVALID,
    BOOT_EXPORT_STORAGE_ERROR,
    BOOT_EXPORT_NO_SPACE,
    BOOT_EXPORT_VERIFY_ERROR,
} boot_export_result_t;

typedef void (*boot_export_progress_fn_t)(uint8_t percent);

void usb_msc_init(void);
void usb_msc_set_enabled(uint8_t enabled);

enum {
    USB_MODE_COMBO = 0, // drive + COM port
    USB_MODE_COM = 1,   // COM port only
    USB_MODE_DISK = 2,  // drive only
    USB_MODE_COUNT = 3,
};
// Before usb_msc_init(): the interface set to enumerate with.
void usb_msc_set_mode(uint8_t mode);
uint8_t usb_msc_mode(void);
// At run time: re-enumerate; 0 = drive busy, try again later.
uint8_t usb_msc_apply_mode(uint8_t mode);
void usb_msc_poll(void);
uint8_t usb_msc_storage_begin(void);
void usb_msc_storage_end(void);
// Why a capture could not be saved. The screen used to show a bare error
// for every one of these, which left "the drive is full" -- the one the
// user can actually act on -- indistinguishable from a write failure.
typedef enum {
    SCREENSHOT_SAVE_OK,
    SCREENSHOT_SAVE_BUSY,        // the host is in the middle of a transfer
    SCREENSHOT_SAVE_NO_VOLUME,   // the FAT would not mount
    SCREENSHOT_SAVE_NO_SLOT,     // the root directory has no free entry
    SCREENSHOT_SAVE_FULL,        // no free cluster left on the drive
    SCREENSHOT_SAVE_ERROR,       // the write itself failed
} screenshot_save_t;

uint8_t usb_msc_store_screenshot(void);
screenshot_save_t usb_msc_save_screenshot(void);
uint8_t usb_msc_storage_free_kb(uint32_t *free_kb, uint32_t *total_kb);
boot_export_result_t usb_msc_export_bootloader(const char *version,
                                               boot_export_progress_fn_t progress);
void USB_LP_CAN1_RX0_IRQHandler(void);

// USB CDC Virtual COM Port additions
void usb_cdc_send_bytes(const uint8_t *data, uint16_t len);
void usb_cdc_send_dmm(const char *mode, const char *val, const char *unit, uint8_t valid);
uint8_t usb_cdc_is_configured(void);
// Blocking write for replies larger than the TX ring; 0 if the host stopped reading.
uint8_t usb_cdc_write(const uint8_t *data, uint32_t len, uint16_t timeout_ms);
// Periodic telemetry ($DMM, $SCOPE, $WAVE) on/off; back on when the port closes.
void usb_cdc_set_stream(uint8_t on);
uint8_t usb_cdc_stream_enabled(void);
