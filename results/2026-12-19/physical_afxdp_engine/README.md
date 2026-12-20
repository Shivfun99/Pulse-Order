# Verified physical AF_XDP engine trial

Saved user-executed run from 19 December 2026, 11:04 IST. The offline frame,
order, retry and timing validators pass against the saved native and peer samples.
See validation.json and network_latency.csv; original summary/native/log files
are preserved without editing. No additional privileged run was performed while
curating this evidence.

1,000 unique ITCH events, 88 orders, 900 timed outcomes including 84 orders;
four retransmissions were deduplicated, with 1,004 RX/TX frames and zero sequence
gaps. Driver/IP/filter cleanup and normal traffic passed. Software RX descriptor
to order TX publication: 3.807 us p50, 9.108 us p99. With only 84 order samples,
nearest-rank p99 is the maximum, not evidence of stable production tails.
The mixed order/no-order interval is a different distribution.

Generic XDP and AF_XDP copy mode retain Linux processing and packet copies.
The software handoff includes scheduling; TX publication excludes kick/completion
and physical transmission. Wi-Fi/router/Ethernet RTT is asymmetric and includes
retries/processes/kernel work: 1.991309 ms median, 51.807851 ms maximum.
No physical wire latency, zero-copy throughput or real exchange execution was
measured. Stop-and-wait traffic is not a saturation benchmark.
