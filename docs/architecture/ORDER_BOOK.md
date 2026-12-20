# Displayed market-by-order reconstruction

This is the historical public-data book. The separate local matching engine handles simulated private orders. Reconstructing displayed orders does not disclose hidden priority or establish how a hypothetical order would have filled.

## Market-data path

```mermaid
flowchart LR
  BIN[NASDAQ BinaryFile] --> FR[Read two-byte big-endian length]
  FR --> DE[Validate type, length and numeric fields]
  DE --> LOC[Resolve daily stock locate]
  LOC --> REF[Find order reference for lifecycle event]
  REF --> MUT[Mutate order and price-level aggregates]
  MUT --> BBO[Read best bid and ask from tree ends]
  BBO --> TOP[Publish aggregate top-five view]
  TOP --> STR[Historical imbalance strategy]
```

`ItchReader` bounds framing; `decode_itch` validates the native event; `HistoricalBook` owns displayed state; `TradingPipeline` constructs the strategy view and traces stages. A tracking number is not a transport sequence. A/B sequencing belongs to `NativeFeed`, not the two-byte BinaryFile format.

## Actual storage

```mermaid
flowchart TB
  LOC[Stock locate: uint16] --> ARR[65536-entry unique_ptr symbol array]
  ARR --> SYM[Lazy HistoricalSymbol]
  SYM --> BID[std::map price to bid level]
  SYM --> ASK[std::map price to ask level]
  ID[64-bit order reference] --> HASH[pmr::unordered_map reference to HistoricalOrder]
  HASH --> ORDER[Locate, side, price, quantity, previous, next, priority]
  BID --> LEVEL[Aggregate quantity, head, tail and order count]
  ASK --> LEVEL
  LEVEL --> HEAD[Head reference]
  HEAD --> ORDER
  ORDER --> NEXT[Next order reference at same price]
  BID --> BB[Best bid: reverse iterator]
  ASK --> BA[Best ask: forward iterator]
```

The fixed locate directory avoids a symbol-string lookup on every lifecycle event. Order entries live in one reference index; FIFO links are references, not a second order allocation per queue node. Bid and ask price trees aggregate level quantity and preserve head/tail references. Adds append at the tail; removes unlink; replacements receive new priority. Existing-reference changes check quantity and level consistency.

The default hash index reserves 65,536 references; full-market replay explicitly requests a larger reserve. Default upstream allocation is counted. The optional `--pooled` unsynchronized pool experiment is retained, but is not the default or an established improvement. Price trees and new orders still allocate. Tree/hash access and worst-case allocator/scheduling effects are visible in tails; 160 ns AAPL and 360 ns full-market medians are workload observations, not guaranteed update bounds.

| ITCH types | State effect |
|---|---|
| R | Daily stock directory/locate mapping |
| S / H | Session and instrument trading-state gates |
| A / F | Add displayed order; F includes attribution |
| E / C | Reduce referenced displayed quantity by execution; C includes execution price |
| X | Partial cancellation |
| D | Remove remaining displayed order |
| U | Replace reference/quantity/price; lose FIFO priority |
| P / Q / B | Trade/cross/broken-trade reports; do not blindly remove a displayed order |

Best quotes come from price-tree ends. The five-level strategy view is aggregate depth; it does not replace full-depth order storage. Sequence-correct reconstruction and simulator price-time matching are tested independently.

The full reference run reached EOF at 268,744,780 records and 8,906 instruments, comparing independent reference state at 264 checkpoints. Its event digest and source hashes are preserved in [historical reference evidence](../../results/production/2026-12-20/optimization/historical_reference.json). The parser/book sources were unchanged during final cleanup, so the expensive replay was not repeated.

Sources: [historical_book.hpp](../../include/pulsebook/replay/historical_book.hpp), [itch_decoder.hpp](../../include/pulsebook/replay/itch_decoder.hpp), [reference_book.hpp](../../include/pulsebook/replay/reference_book.hpp), [price-time simulator](../../include/pulsebook/sim/price_time_exchange.hpp). [ITCH fields and fixture](../protocols/ITCH.md)
