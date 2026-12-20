# NASDAQ ITCH, historical data and verified fixture

NASDAQ TotalView-ITCH 5.0 is an outbound market-data protocol. It reports displayed orders and market events, not private acknowledgements to a client or the latency of submitting a real order. [Official ITCH 5.0 specification](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification_5.0.pdf)

## Market depth and encoding

L1 is best bid/ask; L2 aggregates quantities by price; L3 (market by order) retains displayed individual order references and lifecycle changes. Hidden/reserve liquidity and all private exchange state are not reconstructed from this file.

BinaryFile recordings prepend a **two-byte big-endian message length** to each ITCH message. Numeric message fields are big-endian. A six-byte timestamp is nanoseconds since midnight; it is not Unix time and does not identify a calendar date. Prices here use unsigned integer ticks of $0.0001. ASCII stock fields are eight bytes with space padding. Stock locate is a daily uint16 mapping to an instrument; a uint64 order reference identifies lifecycle state. The uint16 tracking number is not a transport sequence.

See [message lifecycle and actual book structures](../architecture/ORDER_BOOK.md). R defines a symbol; A/F add; E/C execute; X cancels quantity; D deletes; U replaces. S/H carry session/trading controls. Trade reports must not be mistaken for arbitrary displayed-order removals. MoldUDP64 sequence/session recovery is a separate transport layer; the preserved [protocol support matrix](../PROTOCOL_SUPPORT.md) documents partial OUCH/Soup/Mold reference adapters and certification gaps.

## Verified synthetic Add Order

This example is **synthetic**, matching field values from `tests/test_itch_decoder.cpp`; it is not advertised as an extracted historical record. The demo fixture feeds the actual historical executable and independent reference checker. The 36-byte message (without the two-byte file prefix) is:

```text
41 00 0d 00 00 01 00 00 00 00 09 01 02 03 04 05 06 07 08
53 00 00 10 e1 41 41 50 4c 20 20 20 20 00 2d 96 86
```

| Byte offset | Length | Field | Decoded value |
|---|---:|---|---|
| 0 | 1 | Type | A: Add Order |
| 1 | 2 | Stock locate | 13 |
| 3 | 2 | Tracking number | 0 |
| 5 | 6 | Timestamp | 1,099,511,627,785 ns since midnight |
| 11 | 8 | Order reference | `0x0102030405060708` = 72,623,859,790,382,856 |
| 19 | 1 | Buy/sell | S |
| 20 | 4 | Shares | 4,321 |
| 24 | 8 | Stock | `AAPL    ` |
| 32 | 4 | Price | 2,987,654 ticks = $298.7654 |

The BinaryFile prefix is `00 24` (36). The fixture supplies directory/session/trading records and a bid at 2,987,600 ticks before this ask. Result: one 100-share bid at $298.7600 and one 4,321-share ask at $298.7654, two active displayed orders. Its directory's unused fields are zero-filled for this decoder fixture; it is not a complete exchange qualification corpus.

```bash
xxd -r -p tests/fixtures/itch_demo.hex > /tmp/pulse-itch-demo.bin
./build-release/pulsebook_historical_benchmark --dataset /tmp/pulse-itch-demo.bin \
  --output results/local/demo-book --full-market --verify --warmup 0
cat results/local/demo-book/counts.json
```

Expected decoded fields are in [itch_demo_expected.json](../../tests/fixtures/itch_demo_expected.json). [Fixture bytes](../../tests/fixtures/itch_demo.hex) · [Actual decoder test](../../tests/test_itch_decoder.cpp)

## Dataset identity

| Property | Evidence |
|---|---|
| Trading date | **30 December 2019**, supported by official-object consistency checks |
| Local decompressed file | `Data/nasdaq_full.bin` |
| Decompressed bytes | **8,251,407,909** |
| Official compressed object bytes | **3,524,013,057**, observed upstream; compressed archive is not currently local |
| Records to EOF | **268,744,780** |
| Symbols | **8,906** |
| Local uncompressed SHA256 | `5d81c2e14a0f748b29c674b6a342796932702034b4dd341e39e9a9ec5bac610f` |
| Official object | [12302019.NASDAQ_ITCH50.gz](https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/12302019.NASDAQ_ITCH50.gz) |

[Stored provenance check](../../results/2026-12-19/local_checksum.json) records a matching 65,536-byte decompressed prefix, gzip CRC and decompressed length modulo 2³² against the official object. No trusted upstream full uncompressed SHA256 was available. These checks strongly support the date; the local SHA identifies our bytes, not an independently signed vendor attestation. Earlier October naming was incorrect. ITCH's intraday timestamps alone cannot settle the date.

## Obtain and validate a new copy

Review Nasdaq's applicable data terms before downloading or redistributing. The project does not grant rights to the dataset. The following commands download a new archive only if the named local files do not already exist. They require roughly 12 GB for compressed plus decompressed data, beyond build/results storage. These commands were reviewed against the actual paths; no 3.5 GB download was repeated during release cleanup.

```bash
mkdir -p Data
test ! -e Data/12302019.NASDAQ_ITCH50.gz && test ! -e Data/nasdaq_full.bin && \
  curl --fail --location --output Data/12302019.NASDAQ_ITCH50.gz \
  'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/12302019.NASDAQ_ITCH50.gz'
gzip --test Data/12302019.NASDAQ_ITCH50.gz
# noclobber prevents replacing an existing decompressed dataset.
(set -o noclobber; gzip -dc Data/12302019.NASDAQ_ITCH50.gz > Data/nasdaq_full.bin)
printf '%s  %s\n' \
  5d81c2e14a0f748b29c674b6a342796932702034b4dd341e39e9a9ec5bac610f \
  Data/nasdaq_full.bin | sha256sum --check
wc -c Data/12302019.NASDAQ_ITCH50.gz Data/nasdaq_full.bin
```

`curl`, `gzip` and `sha256sum` are needed in addition to the core build tools. A failed partial download should be inspected before retrying; do not decompress it. Both `.gz` and `.bin` data are ignored by Git. Full-file verification and throughput are intentionally separate benchmark modes. [Methodology](../PERFORMANCE_METHODOLOGY.md)
