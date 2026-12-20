# Protocol support and local conformance

The latest audit rechecked the official October 2025 OUCH 4.2 document. The
[machine-readable conformance matrix](../results/production/2026-12-19/improvement_204715/protocol_conformance.json)
separates fixed-length recognition from routed semantics. In particular, OUCH
replacement shares apply cumulatively to a replacement chain; the internal
client's remaining-quantity replacement API does not establish that wire behavior.
Wire U/M and correction/broken-trade processing remain incomplete. No new
certification or full OUCH support claim is made.

| Protocol | Version/source | Current scope |
|---|---|---|
| Nasdaq ITCH | [TotalView-ITCH 5.0](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/NQTVITCHSpecification_5.0.pdf) | Existing native decoder and full-day reconstruction/reference evidence |
| MoldUDP64 | [Official V1.00 document](https://www.nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/moldudp64.pdf) | Datagram framing, heartbeat/end, implicit message sequences and retransmission request encoding |
| SoupBinTCP | [3.00](https://nasdaqtrader.com/content/technicalsupport/specifications/dataproducts/soupbintcp.pdf) | Incremental framing, login/reject/accept, heartbeat, logout/end and client reconnect cursor |
| OUCH | [4.2, October 2025](https://www.nasdaqtrader.com/content/technicalsupport/specifications/TradingProducts/OUCH4.2.pdf) | Base message shapes; local routing supports displayed B/S continuous market-hours limit entry and full cancellation; execution/ACK/cancel/reject adaptation |

OUCH 5.0 is explicitly rejected, not autodetected. Wire protocols do not carry a
negotiated version field here; configuration selects the decoder. Full OUCH
replace/modify, short-sale handling, crosses, pegging, IOC/market-price special
values, broken trades and all optional/venue-specific behavior are **PARTIAL or
MISSING**, not certified. Internal simulated market orders and replacements are
supported by the native venue and client state machine but do not establish full
OUCH routing conformance. Unsupported attributes/messages fail closed.

Golden specification-derived local binary fixtures and tests cover field offsets,
fragmented/concatenated frames, bounds, session transitions and reconnects. They
are not exchange-provided certification vectors. `tests/test_production.py`
exercises the local native venue through actual Soup/OUCH bytes over pipes;
this is local protocol conformance, not a live TCP/exchange certification run.

A/B arbitration buffers at most 1024 messages (2048 bytes each), deduplicates a
bounded recent window, detects sequence gaps and conflicts, and emits actual
Mold retransmission requests. Tests inject recovery packets from B. Automatic
multicast socket subscriptions and external retransmission/snapshot servers are
not configured. Native checkpoint installation reconstructs book and reference,
but an external exchange snapshot-service adapter is absent. Default trading
requires both A and B fresh; one surviving feed is DEGRADED and gates admission.
Session reset is explicit; unexpected sessions halt instead of resetting state.
