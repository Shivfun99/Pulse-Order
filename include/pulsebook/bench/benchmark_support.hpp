#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>

#include "pulsebook/dpdk/dpdk_latency_recorder.hpp"
#include "pulsebook/engine/trading_engine.hpp"
#include "pulsebook/wire/ethernet_frame.hpp"

namespace pulsebook::bench {

inline constexpr std::size_t kTimerOverheadSamples = 100'000;
inline constexpr std::size_t kWarmupEvents = 100'000;
inline constexpr std::size_t kMeasuredEvents = 1'000'000;

// Synthetic packet microbenchmarks complete orders after their timed region.
// An acknowledgement alone never fills an order or releases its exposure.
template <std::size_t Capacity>
[[nodiscard]] bool fill_benchmark_order(TradingEngine<Capacity>& engine,
                                       const OrderRequest& order) noexcept {
    return engine.on_execution_report({order.client_order_id, 1, ReportType::accepted}) ==
               ReportStatus::applied &&
           engine.on_execution_report({order.client_order_id, 2, ReportType::fill,
                                       order.quantity, order.price_ticks}) == ReportStatus::applied;
}

// Shared synthetic workload; keep it identical across transports.
inline pulsebook::EngineConfig make_engine_config() noexcept {
    pulsebook::EngineConfig config{};

    config.instrument_id = 77;
    config.strategy.imbalance_threshold_bps = 6000;
    config.strategy.order_quantity = 10;

    config.risk.max_order_quantity = 100;
    config.risk.max_absolute_position = 100'000'000;
    config.risk.max_notional_ticks = 15'000'000'000'000ULL;
    config.risk.max_outstanding_orders = 64;

    return config;
}

inline pulsebook::wire::EthernetEnvelope make_market_envelope() noexcept {
    pulsebook::wire::EthernetEnvelope envelope{};

    envelope.destination = {
        std::byte{0x02},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x20},
    };

    envelope.source = {
        std::byte{0x02},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x10},
    };

    return envelope;
}

inline pulsebook::wire::EthernetEnvelope make_order_envelope() noexcept {
    pulsebook::wire::EthernetEnvelope envelope{};

    envelope.destination = {
        std::byte{0x02},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x10},
    };

    envelope.source = {
        std::byte{0x02},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x00},
        std::byte{0x20},
    };

    return envelope;
}

inline pulsebook::wire::MarketDataMessage make_message(
    const std::uint32_t sequence,
    const pulsebook::wire::Side side,
    const std::uint16_t level,
    const std::int64_t price_ticks,
    const std::uint32_t quantity) noexcept {
    pulsebook::wire::MarketDataMessage message{};

    message.sequence_number = sequence;
    message.wire_flags = 0;
    message.exchange_timestamp_ns =
        static_cast<std::uint64_t>(sequence) * 1000ULL;
    message.instrument_id = 77;
    message.price_ticks = price_ticks;
    message.quantity = quantity;
    message.side = side;
    message.action = pulsebook::wire::UpdateAction::modify;
    message.level = level;
    message.source_flags = 0;

    return message;
}

inline void print_summary(
    const char* label,
    const pulsebook::dpdk::LatencySummary& summary) {
    std::printf("%s\n", label);
    std::printf("  Samples:              %zu\n", summary.samples);
    std::printf("  Mean latency:         %.3f ns\n", summary.mean_ns);
    std::printf("  p50 latency:          %.3f ns\n", summary.p50_ns);
    std::printf("  p95 latency:          %.3f ns\n", summary.p95_ns);
    std::printf("  p99 latency:          %.3f ns\n", summary.p99_ns);
    std::printf("  p99.9 latency:        %.3f ns\n", summary.p999_ns);
    std::printf("  Maximum latency:      %.3f ns\n", summary.maximum_ns);
}

}  // namespace pulsebook::bench
