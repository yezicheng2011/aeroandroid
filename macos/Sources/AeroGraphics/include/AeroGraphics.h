#ifndef AERO_GRAPHICS_H
#define AERO_GRAPHICS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AERO_PACKET_HEADER_SIZE 5
#define AERO_FRAME_HEADER_SIZE 20

typedef struct {
    uint8_t type;
    uint32_t length;
} AeroPacketHeader;

typedef struct {
    uint32_t width;
    uint32_t height;
    uint32_t row_bytes;
    uint64_t timestamp;
} AeroFrameHeader;

bool aero_parse_packet_header(const uint8_t *bytes, size_t size, AeroPacketHeader *header);
bool aero_parse_frame(const uint8_t *bytes, size_t size, AeroFrameHeader *header);

#ifdef __cplusplus
}
#endif

#endif
