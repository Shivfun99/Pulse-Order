#pragma once

#include <initializer_list>
#include <span>

#include "pulsebook/bench/benchmark_support.hpp"
#include "pulsebook/dpdk/engine_wire_adapter.hpp"
#include "pulsebook/dpdk/virtual_link.hpp"

namespace pulsebook::dpdk {

using bench::make_market_envelope;
using bench::make_message;

// Seed through the same RX/decode path used by the measured workload.
inline bool seed_balanced_book(
    pulsebook::dpdk::VirtualLink& link,
    pulsebook::TradingEngine<64>& engine,
    std::uint32_t& sequence) noexcept {
    const auto envelope = make_market_envelope();

    for (const auto side : {wire::Side::sell, wire::Side::buy}) {
        for (std::uint16_t level = 0; level < 5; ++level) {
            const auto wire_message = make_message(
                sequence++,
                side,
                level,
                side == wire::Side::sell ? 100100 + level : 100000 - level,
                10);

            pulsebook::wire::EthernetFrame frame{};

            if (!pulsebook::wire::encode_market_data_frame(
                    envelope,
                    wire_message,
                    frame) ||
                !link.inject_market_frame(frame)) {
                return false;
            }

            rte_mbuf* packet{};

            if (!link.receive_engine_packet(packet)) {
                return false;
            }

            const auto* data =
                rte_pktmbuf_mtod(packet, const std::byte*);

            const auto bytes = std::span<const std::byte>(
                data,
                static_cast<std::size_t>(rte_pktmbuf_data_len(packet)));

            pulsebook::wire::EthernetEnvelope decoded_envelope{};
            pulsebook::wire::MarketDataMessage decoded_message{};

            const auto decode_result =
                pulsebook::wire::decode_market_data_frame(
                    bytes,
                    decoded_envelope,
                    decoded_message);

            rte_pktmbuf_free(packet);

            if (decode_result != pulsebook::wire::FrameDecodeError::none) {
                return false;
            }

            pulsebook::MarketUpdate update{};

            if (!pulsebook::dpdk::EngineWireAdapter::to_market_update(
                    decoded_message,
                    update)) {
                return false;
            }

            if (engine.on_market_update(update).status !=
                pulsebook::EngineStatus::no_order) {
                return false;
            }
        }
    }

    return true;
}

}  // namespace pulsebook::dpdk
