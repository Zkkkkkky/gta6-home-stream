// VideoStream.c owns all mutable counters. Only the packed snapshot crosses
// threads. Initialize before spawning the receiver, invalidate after it joins.
#include <stdatomic.h>
#include <stdint.h>

#define RTP_STATS_WINDOW 128
static struct {
    uint32_t expected, lost;
    uint16_t next;
    uint8_t started, seen[RTP_STATS_WINDOW];
} videoRtp;
static _Atomic(uint64_t) videoSnapshot = UINT64_MAX;

static void videoStatsStart(void) {
    videoRtp.expected = videoRtp.lost = videoRtp.started = 0;
    for (int i = 0; i < RTP_STATS_WINDOW; i++) videoRtp.seen[i] = 0;
    atomic_store_explicit(&videoSnapshot, 0, memory_order_relaxed);
}

static void videoStatsStop(void) {
    atomic_store_explicit(&videoSnapshot, UINT64_MAX, memory_order_relaxed);
}

static uint64_t videoStatsRead(void) {
    return atomic_load_explicit(&videoSnapshot, memory_order_relaxed);
}

// Count original RTP datagrams (data and parity), never reconstructed packets.
// Begin at the first observed sequence. A gap becomes loss only once it trails
// by 128 sequence numbers. Until then neither half includes the unsettled tail.
// As in RTP serial arithmetic, jumps of half the 16-bit space or more are old.
static void videoStatsObserve(uint16_t sequence) {
    if (!videoRtp.started) {
        videoRtp.next = sequence;
        videoRtp.started = 1;
    }
    uint16_t distance = (uint16_t)(sequence - videoRtp.next);
    if (distance >= 0x8000) return;  // late or duplicate of a settled packet
    if (distance >= RTP_STATS_WINDOW) {
        unsigned settle = distance - RTP_STATS_WINDOW + 1;
        videoRtp.expected += settle;
        videoRtp.lost += settle;
        // Bound work even when a long outage creates a large jump.
        for (unsigned i = 0; i < settle && i < RTP_STATS_WINDOW; ++i) {
            unsigned slot = (videoRtp.next + i) % RTP_STATS_WINDOW;
            videoRtp.lost -= videoRtp.seen[slot];
            videoRtp.seen[slot] = 0;
        }
        videoRtp.next += settle;
    }
    videoRtp.seen[sequence % RTP_STATS_WINDOW] = 1;
    while (videoRtp.seen[videoRtp.next % RTP_STATS_WINDOW]) {
        videoRtp.seen[videoRtp.next % RTP_STATS_WINDOW] = 0;
        videoRtp.next++;
        videoRtp.expected++;
    }
    uint64_t pair = ((uint64_t)videoRtp.expected << 32) | videoRtp.lost;
    atomic_store_explicit(&videoSnapshot, pair, memory_order_relaxed);
}
