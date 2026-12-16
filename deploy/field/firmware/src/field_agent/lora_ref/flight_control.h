#ifndef FLIGHT_CONTROL_H
#define FLIGHT_CONTROL_H
#include <stddef.h>
#include <stdint.h>

#define FC_FRAME 48u
#define FC_REPORTS 4u
#define FC_SEEN 16u
#define FC_SEND_FRAME 48u
#define FC_SEND_MAX 4u
#define FC_SEND_PAYLOAD 124u
#define FC_SEND_REQUEST (44u + FC_SEND_PAYLOAD + 4u)

typedef struct { uint32_t seq; uint64_t sent_ms; uint8_t used; } fc_report;
typedef struct { uint8_t used, request[44], response[48]; uint64_t expires_ms; } fc_entry;
/* The handler runs in the LoRa worker task. It must only enqueue work for the
 * main task and return 1; it must not touch the router from this task. */
typedef int (*fc_send_fn)(const uint8_t dst[6], const uint8_t *payload, size_t len, uint32_t *packet_seq);
typedef struct {
    uint8_t used, request[FC_SEND_REQUEST], response[FC_SEND_FRAME];
    uint16_t request_len;
    uint64_t expires_ms;
} fc_send_entry;
typedef struct {
    uint8_t mac[6]; uint32_t boot;
    fc_report reports[FC_REPORTS]; unsigned report_next;
    fc_entry entries[FC_SEEN];
    fc_send_entry sends[FC_SEND_MAX];
    fc_send_fn send_fn;
    uint32_t executed, duplicates, rejected, full;
    uint32_t send_queued, send_rejected, send_duplicates, send_full;
} fc_state;

void fc_init(fc_state *, const uint8_t mac[6], uint32_t boot);
void fc_set_send_handler(fc_state *, fc_send_fn);
void fc_report_sent(fc_state *, uint32_t seq, uint64_t sent_ms);
/* 1=execute new, 2=duplicate (no re-execution), 0=ignore/reject.
 * On 1 or 2 response contains 48 bytes ready for LoRa transmission. */
int fc_receive(fc_state *, const uint8_t *, size_t, uint64_t now_ms,
               uint32_t status_bits, uint8_t response[FC_FRAME]);
/* LRC3: 1=accepted/queued, 2=duplicate, 0=rejected. Response is 48-byte LRA3. */
int fc_receive_send(fc_state *, const uint8_t *, size_t, uint64_t now_ms,
                    uint8_t response[FC_SEND_FRAME]);
/* Why the last LRC3 was refused: 0 none, 1 header/crc, 3 boot/ttl, 4 anchor, 5 dup, 6 full, 7 handler. */
int fc_last_reason(void);
int fc_last_accepted(void);
uint32_t fc_crc32(const uint8_t *, size_t);
#endif
