#include <linux/bpf.h>
#include <bpf/bpf_helpers.h>
#include "pulsebook/xdp/probe_filter.h"

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 1);
    __type(key, __u32);
    __type(value, struct pb_probe_config);
} probe_config SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_XSKMAP);
    __uint(max_entries, 1);
    __type(key, __u32);
    __type(value, __u32);
} probe_sockets SEC(".maps");

/* 0: passed, 1: matching frames, 2: redirect actions returned. */
struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 3);
    __type(key, __u32);
    __type(value, __u64);
} probe_stats SEC(".maps");

static __always_inline void count(__u32 key)
{
    __u64 *value = bpf_map_lookup_elem(&probe_stats, &key);
    if (value)
        __sync_fetch_and_add(value, 1);
}

SEC("xdp")
int pulsebook_probe(struct xdp_md *ctx)
{
    __u32 zero = 0;
    const struct pb_probe_config *config = bpf_map_lookup_elem(&probe_config, &zero);
    const unsigned char *data = (void *)(long)ctx->data;
    const unsigned char *end = (void *)(long)ctx->data_end;
    if (!config || !pb_probe_matches(data, end, config)) {
        count(0);
        return XDP_PASS;
    }
    count(1);
    if (config->frame_bytes == 192) {
        unsigned char *writable = (void *)(long)ctx->data;
        if (writable + 184 > end)
            return XDP_PASS;
        __u64 timestamp = bpf_ktime_get_ns();
#pragma unroll
        for (unsigned int i = 0; i < 8; ++i)
            writable[176 + i] = timestamp >> (8 * (7 - i));
    }
    /* An empty map or other queue also passes instead of dropping traffic. */
    int action = bpf_redirect_map(&probe_sockets, ctx->rx_queue_index, XDP_PASS);
    count(action == XDP_REDIRECT ? 2 : 0);
    return action;
}

char LICENSE[] SEC("license") = "GPL";
