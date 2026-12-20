#ifndef PULSEBOOK_XDP_PROBE_FILTER_H
#define PULSEBOOK_XDP_PROBE_FILTER_H

/* Shared by the BPF filter, userspace receiver and non-privileged tests. */
struct pb_probe_config {
    unsigned char own[6];
    unsigned char peer[6];
    unsigned char token[32];
    unsigned int frame_bytes; /* Zero/60: synthetic echo; 128: padded ITCH record. */
};

#ifdef __BPF__
#define PB_UNROLL _Pragma("unroll")
#else
#define PB_UNROLL
#endif

static __inline __attribute__((always_inline)) int
pb_probe_matches(const unsigned char *data, const unsigned char *end,
                 const struct pb_probe_config *config)
{
    const unsigned char marker[8] = {'P', 'B', 'N', 'I', 'C', 'v', '1', ':'};
    if (data + 60 > end)
        return 0;
    unsigned long length = (unsigned long)(end - data);
#ifdef __BPF__
    /* Keep the verifier's pointer bounds check separate from scalar length.
     * Clang otherwise folds both into a prohibited packet-pointer equality. */
    __asm__ __volatile__("" : "+r"(length));
#endif
    const unsigned int expected = config->frame_bytes ? config->frame_bytes : 60;
    if ((expected != 60 && expected != 128 && expected != 192) || length != expected)
        return 0;
    if (data[12] != 0x88 || data[13] != 0xb6)
        return 0;
    PB_UNROLL
    for (unsigned int i = 0; i < 6; ++i) {
        if (data[i] != config->own[i] || data[6 + i] != config->peer[i])
            return 0;
    }
    PB_UNROLL
    for (unsigned int i = 0; i < 8; ++i) {
        if (data[14 + i] != marker[i])
            return 0;
    }
    PB_UNROLL
    for (unsigned int i = 0; i < 32; ++i) {
        if (data[22 + i] != config->token[i])
            return 0;
    }
    return 1;
}

#undef PB_UNROLL
#endif
