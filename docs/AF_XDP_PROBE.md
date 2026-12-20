> Current reference: [networking architecture and timing boundaries](architecture/NETWORKING.md). This operating guide retains its guarded commands and historical evidence.

# Selective AF_XDP generic/copy probe

This bounded diagnostic tests AF_XDP echo I/O on `enp2s0` while its Linux `r8169` driver stays attached. Wi-Fi `wlp3s0` acts as the peer through the same router. The NIC remains under Linux DMA/IOMMU ownership, so the firmware reservation that blocks VFIO does not require an override here.

The mode is explicitly `XDP_FLAGS_SKB_MODE` plus `XDP_COPY`. Generic XDP runs after the driver has created an SKB; AF_XDP copies selected packet data into userspace UMEM. Matching frames are redirected away from ordinary protocol processing. This is a way to test AF_XDP on a driver without native XDP support. It does not provide native XDP, zero-copy, direct userspace NIC DMA or a working DPDK physical PMD.

The app, BPF object and tests build on the current laptop. Tests cover payload integrity, traffic validation, timing, actual trading-engine decisions, duplicate requests and cleanup ownership. The shared packet predicate also passes AddressSanitizer/UndefinedBehaviorSanitizer. Two physical runs on 19 December 2026 verified generic/copy echo I/O: the initial synthetic run returned 97/100 probes without timing, and the later Nasdaq run returned 1,000/1,000 historical payloads and collected the software timing distributions below. The later engine extension is described separately; those echo results do not validate its hardware path.

## Verified physical run

Local evidence: `results/local/afxdp_20261219_082722_55639/summary.json`, `afxdp.json` and `afxdp.log`. These local logs are ignored by Git. The run started at 08:27:22 IST on 19 December 2026 and reported `AF_XDP_GENERIC_COPY_VERIFIED`.

| Check | Observed result |
|---|---|
| Wired NIC / Linux driver | `enp2s0` / `r8169`, driver unchanged |
| Actual attachment / socket mode | Generic `XDP_SKB` / copy verified, zero-copy false |
| Kernel filter self-tests | 13 passed |
| Tagged probes sent / unique echoes validated | 100 / 97 |
| AF_XDP RX / matching / TX submitted / TX completed | 97 / 97 / 97 / 97 |
| Filter matching / redirect actions | 97 / 97 |
| Wrong-token controls sent / wrong-token echoes observed | 5 / 0 |
| Unexpected AF_XDP frames / TX-ring-full events | 0 / 0 |
| Frames passed through the filter | 10 |
| Ordinary traffic | Wired gateway ping passed before, during and after |
| Cleanup | Filter removed; driver, interface identity and original IPv4 address retained |

Three probes did not produce validated echoes. The counters do not locate their loss or explain its cause. They also do not establish that all five negative controls reached the wired filter; the kernel self-tests separately verify rejection of incorrect identities. All 97 frames actually received by the AF_XDP app completed TX, and no wrong-token echoes were observed by the peer.

This verifies selective generic/copy AF_XDP I/O through the physical Ethernet interface. It does not verify native/zero-copy XDP or native DPDK ownership, run the trading strategy, or measure processing, physical wire or round-trip latency.

## Verified Nasdaq transfer and software timings

Local evidence: `results/local/afxdp_20261219_091127_62858/summary.json`, `afxdp.json` and `afxdp.log`. The run started at 09:11:27 IST on 19 December 2026 and reported `AF_XDP_GENERIC_COPY_VERIFIED` with `workload: nasdaq_itch_echo`, 128-byte frames, generic attachment verified and copy mode verified.

All **1,000 of 1,000 AAPL record payloads** returned byte for byte: one directory message and 999 book events, preserving **27,943 ITCH bytes**. Native RX, matches, TX submissions and TX completions were all 1,000. There were zero corrupted payload echoes, wrong-token echoes, unexpected AF_XDP frames or TX-ring-full events. All 13 kernel filter self-tests passed. The temporary program was removed; the original driver, interface identity and IPv4 address were retained, and ordinary wired traffic passed before, during and after the test.

Both distributions contain **900 observations after excluding sequence numbers 0–99 as warmup**. Values below are in microseconds and include timer overhead.

| Software interval | Mean | p50 | p95 | p99 | Maximum |
|---|---:|---:|---:|---:|---:|
| C++ echo RX-descriptor read → TX-ring submission | 0.703170 | 0.601 | 1.202 | 1.703 | 18.705 |
| Full Wi-Fi/router/Ethernet software round trip | 2331.435 | 2057.861 | 3496.370 | 4115.632 | 11917.761 |

The median C++ interval is **601 ns**. It covers the userspace echo routine, excluding kernel RX, polling/queue wait, TX kick/completion and physical networking. The full round-trip median is **2.058 ms**, with **4.116 ms p99**; it includes Python, scheduling, Wi-Fi, router bridging, Ethernet and the echo application. Neither interval measures trading-strategy processing or physical-wire latency. The different scopes explain why a sub-microsecond echo routine coexists with a millisecond round trip.

Separate 1,000-sample timer-read distributions had medians of 20 ns in C++ and 80 ns in Python. These were not subtracted. Raw-sample summaries, timing coverage, payload counters and network postchecks were revalidated from the saved JSON. This is one low-rate diagnostic run with 900 timed observations; it does not establish production tail latency or throughput.

## Build and run

Use Linux with a kernel supporting AF_XDP and generic-mode XDP BPF links, Clang with its BPF target, libbpf >= 1.0 and libxdp >= 1.2.2. The required libraries and Clang are already installed on this laptop. On another Ubuntu installation, the optional development packages are `clang libbpf-dev libxdp-dev`.

From the repository root:

```bash
cmake -S . -B build -DPULSEBOOK_ENABLE_AF_XDP=ON
cmake --build build --parallel --target pulsebook_afxdp_probe
python3 -B scripts/afxdp_probe.py
```

The last command reads interface/driver information and pings the wired gateway. It attaches no program and changes no network settings. Keep the Ethernet cable connected and Wi-Fi enabled on the same LAN. The diagnostic requires one wired RX queue and refuses an existing XDP configuration; it does not change queues or replace another filter.

Run the actual test in your terminal so sudo can authenticate:

```bash
sudo python3 -B scripts/afxdp_probe.py --run
```

For different interface names, pass `--wired IFACE --peer WIFI_IFACE` to either command. DPDK is not required by this app; a fresh build can also set `-DPULSEBOOK_ENABLE_DPDK=OFF`.

## Measure software latency

```bash
cmake --build build --parallel --target pulsebook_afxdp_probe
sudo python3 -B scripts/afxdp_probe.py --run --latency
```

Latency mode sends 1,000 tagged probes, spaced by approximately 10 ms, and excludes sequence numbers 0–99 from both timing distributions as warmup. The five wrong-token controls are sent during warmup. At most 900 unique round-trip samples remain; missing replies are counted as missing echoes rather than assigned invented timings. Delayed replies received in later receive windows remain eligible, and duplicates or replies for unsent sequence numbers cannot add samples. The test is a low-rate diagnostic, not a throughput or load benchmark.

| Distribution | Start → end | Included and excluded work |
|---|---|---|
| AF_XDP echo processing | C++ timestamp before reading the RX descriptor → timestamp immediately after submitting its TX-ring entry | Includes UMEM bounds/identity validation, sequence decoding, MAC swap and TX-ring reservation/publication. Excludes RX ring polling, time waiting in the ring, kernel/driver RX, TX kick/syscall, TX completion, NIC transmit and physical networking. It does not run Pulse Order's strategy. |
| Full software round trip | Python timestamp immediately before Wi-Fi `send()` → immediately after the matching `recv()` returns | Includes socket calls, Python/scheduling delays, Wi-Fi, router bridging, Ethernet, kernel processing and the AF_XDP echo app. Both timestamps come from the same process and clock. The paths are asymmetric; dividing by two does not establish one-way latency. |

C++ uses `std::chrono::steady_clock`; Python uses `time.perf_counter_ns()`. These software clocks avoid wall-clock adjustments. Each side separately records 1,000 back-to-back timer-read intervals. Timer overhead is retained in the measurements and reported separately, with no subtraction. Nanosecond storage units do not imply nanosecond clock accuracy or physical-wire timestamps.

After successful I/O and network postchecks, the console prints sample count, p50, p95, p99 and maximum for both paths in microseconds. JSON stores mean, nearest-rank percentiles and raw observations in nanoseconds:

- `afxdp.json`: `latency.echo_processing`, `latency.timer_overhead`, boundary, warmup received and any dropped timing samples.
- `summary.json`: the same native report under `application`; peer timings under `peer_results.latency.rtt`, timer overhead, sampled sequence numbers and validated warmup count.

Summary/raw-sample consistency and coverage are checked before reporting a verified timing run. Native sample count plus received warmup must equal native matching frames; peer RTT count plus validated warmup must equal unique validated echoes. No successful latency report is printed if the mode, samples, counters or cleanup checks fail. Around 900 observations give a small diagnostic distribution; collect multiple independent runs before making stable tail-latency claims. The measured echo interval cannot be substituted for strategy latency or network latency.

## Pass historical Nasdaq data through AF_XDP

```bash
cmake --build build --parallel --target pulsebook_itch_sample pulsebook_afxdp_probe
sudo python3 -B scripts/afxdp_probe.py --run \
  --nasdaq Data/nasdaq_full.bin --symbol AAPL
```

`--nasdaq` enables timing automatically and replaces the synthetic bodies with **1,000 actual selected-symbol ITCH records**: the stock-directory record followed by 999 book events. It does not send the entire 8.25 GB recording. The unprivileged extractor reads from the start, validates through the existing ITCH adapter, and scans at most ten million input records. Sampling finishes before an XDP filter is attached. An incomplete, malformed or inconsistent sample stops the run before attachment.

On the current local file, extraction succeeded after scanning **1,042,863 records**, selecting AAPL stock locate **13** and preserving **27,943 ITCH bytes**. The verified run documented above then transferred all 1,000 selected payloads successfully; this does not establish transfer of the entire recording.

The Wi-Fi peer sends one original ITCH record per 128-byte experimental-EtherType frame. The first 58 bytes retain the probe MACs, EtherType, marker, run token and transport sequence. Bytes 58–59 store the ITCH record length in big endian; byte 60 onward contains the original message, followed by zero padding. The fixed filter accepts exactly 128 bytes in this mode, with the same strict identity checks. Synthetic mode continues to require exactly 60 bytes.

The physical path is Wi-Fi → router → wired NIC → generic XDP → AF_XDP echo → wired NIC → router → Wi-Fi. For every unique eligible reply, the peer checks the original record length, all ITCH payload bytes and padding before counting it or recording its RTT. The summary records source metadata, `nasdaq_payload_echoes`, `corrupted_payload_echoes` and `itch_bytes_verified`. The native report must identify `workload: nasdaq_itch_echo` and `frame_bytes: 128` before a Nasdaq transfer is verified. A successful partial transfer still reports its returned count out of 1,000; missing records are not reconstructed or silently treated as received.

The receiver remains an **echo app**. It does not reconstruct the book from received packets, invoke the trading strategy or submit orders. The source-side adapter validates the sampled history before transmission. This is a transfer/latency diagnostic carrying historical Nasdaq data in a custom envelope, rather than a live Nasdaq multicast feed or an exchange connection. Full engine replay remains available separately via `pulsebook_itch_replay`.

## Actual trading-engine mode

`--engine` processes original ITCH payloads through the actual full-depth book,
top-five view, strategy, client risk manager and binary order encoder. It requires
`--nasdaq`. Build and run from an interactive terminal:

```bash
cmake -S . -B build-bench -DCMAKE_BUILD_TYPE=Release \
  -DPULSEBOOK_ENABLE_DPDK=OFF -DPULSEBOOK_ENABLE_AF_XDP=ON
cmake --build build-bench --parallel 2
sudo python3 -B scripts/afxdp_probe.py --run --engine \
  --nasdaq Data/nasdaq_full.bin --symbol AAPL \
  --build-dir build-bench --cpu 0 --peer-cpu 1

# Same real AF_XDP engine over an owned, temporary virtual Ethernet pair.
sudo python3 -B scripts/afxdp_veth_probe.py --run \
  --nasdaq Data/nasdaq_full.bin --symbol AAPL \
  --build-dir build-bench --cpu 0 --peer-cpu 1
```

The second command still uses AF_XDP/XDP_SKB/XDP_COPY, but its network path is
local veth rather than the router or physical Ethernet. It creates no IP address
or route and deletes only its owned pair after the test. Cleanup refuses an
interface whose index changed. Ordinary host wired connectivity is checked;
native driver, existing XDP programs and network settings are preserved. Normal
interrupts clean up the temporary pair; an uncatchable parent SIGKILL can leave
the no-IP pair behind, although closing the native child's unpinned BPF link
detaches its filter. The created interface names appear in the result state.

Preparation and bootstrap finish before filter attachment. On this recording,
the exporter scanned 7,748,336 global records to select 1,000 relevant AAPL
messages after regular-session open: **943 book events and 57 administrative or
trade-report messages**, containing 33,463 original ITCH bytes. The receiver
replays the first 6,700,504 global records locally to obtain exactly the preceding
book/session state. The first transmitted book event has selected book sequence
7092. Bootstrap is outside packet latency; the complete historical day is measured
separately by `benchmark_all.sh`, not transmitted by this diagnostic.

Requests use 192-byte tagged frames and explicit envelope sequence numbers. A
stop-and-wait sender retries a missing request up to four attempts and aborts
before advancing to another event. The receiver caches its most recent response;
an identical retry never mutates the book or creates a second order. Changed
duplicate payloads fail; gaps are reported and cannot certify a successful run.
Synthetic client ACK/full fills occur after TX submission, outside the timed
decision interval. Responses contain the actual 48-byte encoded order where one
was produced, status, stage timings and counters. The peer validates identities,
stock/sequence, prices, side, quantity and unique client-order IDs.

| Engine distribution | Exact boundary |
|---|---|
| `rx_to_decode` | Application starts handling a returned RX descriptor → decoded event |
| `rx_to_book` | Same start → historical mutations complete |
| `rx_to_strategy` | Same start → decision or session suppression; administrative messages stop at book processing |
| `rx_to_order_ready` | Same start → decision/encoding complete, mixed outcomes |
| `rx_to_tx_order` | Same start → TX-ring publication of a response containing an order |
| `rx_to_tx_no_order` | Same start → TX-ring publication of a no-order/reject/status response |
| `generic_xdp_to_userspace` | Software timestamp in the generic XDP filter → application descriptor handling |
| Peer RTT | First request send attempt → validated response, including retry delays |

`generic_xdp_to_userspace` includes remaining BPF work, redirect/copy, RX-ring
residence and process scheduling. It is a software handoff/queueing interval,
not pure queue residence or NIC ingress time. RX/TX ring occupancies are sampled
peaks; kernel AF_XDP drop/invalid-descriptor/ring-full counters are saved alongside
actual processed packet rate, CPU time and peak RSS. Stop-and-wait RTT throughput
is a low-rate diagnostic, not AF_XDP saturation capacity. TX publication excludes
TX kick, completion, physical transmission and external exchange acceptance.

The unprivileged real-record packet check processed **1,000 messages**, generated
**88 encoded orders** and validated **1,000 deduplicated retries**, with no
network involved. Initial privileged attempts from the coding session were
blocked by sudo authentication. The subsequent terminal run below successfully
verified the physical engine path. Local-veth AF_XDP engine timing remains
unmeasured. The earlier **601 ns** echo measurement remains separate.

## Verified physical trading-engine run

The run at **11:04:04 IST, 19 December 2026** reported
`AF_XDP_TRADING_ENGINE_VERIFIED`. Original evidence is under
`results/local/afxdp_20261219_110404_78285/`; a retained copy is available in
[physical_afxdp_engine](../results/2026-12-19/physical_afxdp_engine/).
The saved JSON was independently revalidated against its raw samples, engine
counters and cleanup results after the run.

| Check | Observed result |
|---|---|
| Interface / driver / mode | enp2s0 / r8169 / generic XDP, copy verified; zero-copy false |
| Unique historical messages processed | 1,000; 943 book events, 57 administrative/trade messages |
| Encoded order responses validated | 88 total; 84 after warmup |
| Retransmissions / deduplicated requests / sequence gaps | 4 / 4 / 0 |
| Native RX / TX submitted / TX completed | 1,004 / 1,004 / 1,004 |
| Kernel filter self-tests | 13 passed |
| Reported AF_XDP RX drops / ring-full / invalid RX/TX descriptors | 0 / 0 / 0 / 0 |
| Sampled RX / TX occupancy peaks | 4 / 4 |
| Cleanup and ordinary traffic | Filter removed, driver/IP unchanged; connectivity passed during and after |

All stage values below begin at userspace descriptor handling and are cumulative,
except the separately labelled handoff and full RTT. Do not add stage percentiles.
The first 100 sequence numbers are warmup; timer overhead is included.

| Interval | Samples | p50 µs | p95 µs | p99 µs | Maximum µs |
|---|---:|---:|---:|---:|---:|
| RX → decoded ITCH | 900 | 0.391 | 0.801 | 1.162 | 1.874 |
| RX → historical update complete | 900 | 1.844 | 4.107 | 6.563 | 12.394 |
| RX → strategy/admin completion | 900 | 2.414 | 5.340 | 8.206 | 12.885 |
| RX → decision/order ready, mixed outcomes | 900 | 2.465 | 5.471 | 8.466 | 12.915 |
| RX → order-response TX publication | 84 | **3.807** | 6.993 | **9.108** | 9.108 |
| RX → no-order-response TX publication | 816 | 2.625 | 5.510 | 9.648 | 21.721 |
| Generic XDP → userspace handoff | 900 | 301.536 | 500.119 | 893.468 | 985.361 |
| Full Wi-Fi/router/Ethernet RTT | 900 | **1991.309** | 2566.529 | 3502.817 | 51807.851 |

Only 84 order-producing observations remain after warmup, so their nearest-rank
p99 is the maximum; no p99.9/p99.99 or production-tail claim is justified.
Four retries did not generate extra orders. Zero reported kernel RX drops does
not locate the reason for delayed/missing replies or prove a lossless entire
network. RTT includes the first request through any retry; its 51.808 ms maximum
is retained rather than censored.

The native loop reported 298.124 packets/s over 3.36773 seconds, 0.020055 CPU
seconds and 24,940 KiB peak RSS. That packet rate reflects stop-and-wait traffic,
not NIC saturation. C++/Python timer medians were 20/60 ns without subtraction.
The original console's 2.805 µs mixed application-processing median uses the
legacy `latency.echo_processing` timer, whose end read is slightly later than
the immediate `engine.rx_to_tx_*` endpoint. The order/no-order values above use
the immediate TX-publication boundary.

This verifies **actual ITCH → book → strategy → risk → order encoding → AF_XDP
TX publication over the physical Ethernet interface in generic/copy mode**.
It still uses Linux driver/SKB processing and copies. Native/zero-copy, physical
wire latency and real external-exchange execution remain unmeasured.

## Packet path and checks

```text
Wi-Fi raw peer -> router bridge -> Ethernet/r8169 -> generic XDP
                                                      |
                  ordinary frames: XDP_PASS -> Linux   |
                  matching frames: XSKMAP -> AF_XDP UMEM
                                                      |
                                     validate and swap MACs
                                                      |
Wi-Fi raw peer <- router bridge <- Ethernet/r8169 <- AF_XDP TX
```

1. Check that both interfaces are connected, the wired gateway answers and no XDP program is installed. Record the driver, interface index and IPv4 addresses.
2. Load the custom BPF object. Before attaching anything, run the actual kernel filter against 13 positive/negative fixtures. An empty socket map must pass the valid fixture through rather than drop it. Incorrect MACs, EtherType, marker, token or length must also pass through without matching.
3. Allocate 1 MiB of UMEM and create queue-zero AF_XDP RX/TX rings. Force `XDP_COPY`; query `XDP_OPTIONS` and reject a zero-copy result.
4. Add the socket to the custom XSK map. Attach the filter using an **unpinned BPF link** in generic mode, then verify the installed program ID and attachment mode. There is no fallback that replaces another program or leaves a pinned filter behind.
5. Ping the wired gateway with the filter attached. By default send 100 60-byte test frames from Wi-Fi at about 20 per second, plus five wrong-token controls. `--latency` instead sends 1,000 probes with 100 sequence numbers reserved for warmup. `--nasdaq FILE` uses 1,000 128-byte frames carrying selected historical ITCH records and enables timing. The filter requires the exact wired destination MAC, Wi-Fi source MAC, experimental EtherType `0x88b6`, `PBNICv1:` marker, 32-character random token and the configured frame length. All other frames return `XDP_PASS`.
6. Echo matching frames by swapping MAC addresses and submitting them through AF_XDP TX. Validate returned MACs, token and sequence at the Wi-Fi peer. Count unique echoes and wrong-token responses separately.
7. Stop the child, detach its link, close the socket/UMEM, and compare RX/TX completion counters. Recheck the original Linux driver, interface identity, IPv4 addresses, absence of XDP and wired gateway reachability.

The application loop is capped at 20 seconds and drains TX completions for up to 500 ms. The parent also bounds startup and child termination. The only changed interface state is this temporary filter. It does not unbind PCI drivers, disconnect NetworkManager, alter routes/IP addresses, reserve hugepages, edit boot parameters or relax IOMMU protection. Ordinary traffic incurs the temporary filter's processing cost during the test.

## Cleanup and results

The BPF link belongs to the child process and is never pinned. The kernel detaches it when its last file descriptor closes, including after SIGKILL. Normal cleanup explicitly detaches the link before deleting the socket and UMEM. The parent handles Ctrl-C/SIGTERM, terminates or kills a stuck child and runs network postchecks. It never issues a blanket `ip link ... xdp off` that could remove another application's program.

Logs are written under `results/local/afxdp_<timestamp>_<pid>/` and returned to the invoking user's ownership:

| File | Evidence |
|---|---|
| `afxdp.log` | BPF loader messages, verified mode, program ID and startup/errors |
| `afxdp.json` | Kernel self-tests, actual mode checks, filter/RX/TX counters, cleanup, application error and optional C++ timings |
| `summary.json` | Original interface state, peer echo counts, ping/postchecks, final status and optional software RTT timings |

`AF_XDP_GENERIC_COPY_VERIFIED` requires a successful child exit, verified generic/copy mode, 13 kernel filter self-tests, reconciled RX/match/TX completion counters, no unexpected frames or TX-ring failures, at least one validated peer echo, no wrong-token echoes and successful network postchecks. Latency mode additionally requires valid timing distributions and coverage. Packet loss is possible; compare `validated_echoes` with `sent` rather than assuming all probes returned.

`INCOMPLETE` means the intended I/O path was not verified. Read the application error and counters. Router Wi-Fi isolation, VLAN separation or filtering of the experimental EtherType can block physical bridging. A BPF load/link failure is recorded before any success claim; an unsupported link API has no alternate persistent attachment path. `POSTCHECK_FAILED` means a driver/address/filter/connectivity postcheck did not pass, even if echo I/O succeeded. Inspect that error before rerunning.

A supported public description of the recorded I/O-only run is: “Demonstrated selective AF_XDP packet echo on a physical Ethernet NIC using generic XDP and copy mode, retaining the Linux driver; validated 97 of 100 probe echoes.” The optional timing mode measures the explicitly defined echo-processing and software RTT intervals above. The historical-payload mode carries a sampled Nasdaq file prefix. This probe does not execute Pulse Order's strategy, reproduce historical arrival timing, timestamp the wire or establish exchange round-trip latency.

For the later Nasdaq run: “Transferred and verified 1,000 historical AAPL ITCH payloads over physical Ethernet using AF_XDP generic/copy mode; measured 601 ns median userspace echo processing and 2.058 ms median software round trip through Wi-Fi/router/Ethernet, with 900 timed observations.” Keep both measurement boundaries when quoting those numbers.

Mode and API behavior follow the official [Linux AF_XDP documentation](https://www.kernel.org/doc/html/latest/networking/af_xdp.html), [libxdp socket implementation](https://github.com/xdp-project/xdp-tools/blob/v1.6.2/lib/libxdp/xsk.c) and [Linux XDP link lifecycle](https://github.com/torvalds/linux/blob/v7.0/net/core/dev.c).
