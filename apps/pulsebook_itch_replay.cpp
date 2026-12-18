#include <array>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <limits>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>

#include "pulsebook/bench/benchmark_support.hpp"
#include "pulsebook/bench/latency_recorder.hpp"
#include "pulsebook/replay/itch_adapter.hpp"
#include "pulsebook/replay/itch_reader.hpp"
#include "pulsebook/sim/exchange_session.hpp"

namespace {

using Clock = std::chrono::steady_clock;

struct Options {
    std::string file;
    std::string symbol{"AAPL"};
    std::uint64_t max_events{};
    std::uint64_t warmup{10'000};
    std::size_t samples{2'000'000};
    bool simulate{};
    pulsebook::sim::ExchangeConfig exchange{};
    std::uint64_t cancel_after_ns{1'000'000};
};

void usage() {
    std::cout << "Usage: pulsebook_itch_replay --file PATH [--symbol AAPL]\n"
                 "       [--max-events N] [--warmup N] [--samples N]\n"
                 "       [--simulate] [--cancel-after-us N] [--ack-delay-us N]\n"
                 "       [--fill-delay-us N] [--reject-every N]\n"
                 "Replay uncompressed, length-prefixed Nasdaq ITCH 5.0 data.\n"
                 "--max-events limits selected-symbol book events (0 = full file).\n"
                 "--warmup excludes the first N selected book events from timing.\n"
                 "--samples caps each distribution; only its first N samples are kept.\n";
}

std::uint64_t parse_number(const std::string_view text) {
    std::uint64_t value{};
    const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), value);
    if (error != std::errc{} || end != text.data() + text.size() || text.empty()) {
        throw std::invalid_argument("Expected a nonnegative integer");
    }
    return value;
}

Options parse_options(const int argc, char** argv) {
    Options options;
    bool exchange_options{};
    for (int i = 1; i < argc; ++i) {
        const std::string_view flag(argv[i]);
        if (flag == "--simulate") { options.simulate = true; continue; }
        if (flag != "--file" && flag != "--symbol" && flag != "--max-events" &&
            flag != "--warmup" && flag != "--samples" &&
            flag != "--cancel-after-us" && flag != "--ack-delay-us" &&
            flag != "--fill-delay-us" && flag != "--reject-every") {
            throw std::invalid_argument("Unknown option: " + std::string(flag));
        }
        if (++i == argc) {
            throw std::invalid_argument("Missing value for " + std::string(flag));
        }
        const std::string_view value(argv[i]);
        if (flag == "--file") {
            options.file = value;
        } else if (flag == "--symbol") {
            options.symbol = value;
        } else if (flag == "--max-events") {
            options.max_events = parse_number(value);
        } else if (flag == "--warmup") {
            options.warmup = parse_number(value);
        } else if (flag == "--reject-every") {
            exchange_options = true;
            const auto number = parse_number(value);
            if (number > std::numeric_limits<std::uint32_t>::max()) {
                throw std::invalid_argument("--reject-every exceeds uint32 range");
            }
            options.exchange.reject_every = static_cast<std::uint32_t>(number);
        } else if (flag == "--cancel-after-us" || flag == "--ack-delay-us" || flag == "--fill-delay-us") {
            exchange_options = true;
            const auto number = parse_number(value);
            if (number > 60'000'000 || (flag == "--cancel-after-us" && number == 0)) {
                throw std::invalid_argument("Simulator delays must be at most 60000000 us; lifetime must be positive");
            }
            if (flag == "--cancel-after-us") { options.cancel_after_ns = number * 1000; }
            else if (flag == "--ack-delay-us") { options.exchange.ack_delay_ns = number * 1000; }
            else { options.exchange.fill_delay_ns = number * 1000; }
        } else {
            const auto samples = parse_number(value);
            if (samples == 0 || samples > 50'000'000) {
                throw std::invalid_argument("--samples must be between 1 and 50000000");
            }
            options.samples = static_cast<std::size_t>(samples);
        }
    }
    if (options.file.empty()) {
        throw std::invalid_argument("--file is required");
    }
    if (exchange_options && !options.simulate) {
        throw std::invalid_argument("Exchange options require --simulate");
    }
    return options;
}

std::uint64_t elapsed_ns(const Clock::time_point start, const Clock::time_point end) {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count());
}

int run(const Options& options) {
    std::ifstream input(options.file, std::ios::binary);
    if (!input) {
        throw std::runtime_error("Cannot open " + options.file);
    }
    pulsebook::replay::ItchReader reader(input);
    pulsebook::replay::ItchAdapter adapter(options.symbol);
    auto config = pulsebook::bench::make_engine_config();
    // Generous limits keep this a lifecycle/performance workload, not a backtest.
    config.risk.max_absolute_position = 1'000'000'000;
    config.risk.max_notional_ticks = std::numeric_limits<std::uint64_t>::max();
    pulsebook::TradingEngine<64> engine(config);
    pulsebook::sim::ExchangeSession<64> session(engine, options.exchange, options.cancel_after_ns);

    // steady_clock durations are nanosecond ticks, so the recorder uses 1 GHz.
    constexpr std::uint64_t nanosecond_hz = 1'000'000'000;
    pulsebook::bench::LatencyRecorder reconstruction(options.samples, nanosecond_hz);
    pulsebook::bench::LatencyRecorder processing(options.samples, nanosecond_hz);
    pulsebook::bench::LatencyRecorder overhead(10'000, nanosecond_hz);
    for (std::size_t i = 0; i < 10'000; ++i) {
        const auto start = Clock::now();
        const auto end = Clock::now();
        if (!overhead.record_ticks(elapsed_ns(start, end))) {
            throw std::runtime_error("Timer recorder capacity exceeded");
        }
    }

    std::array<std::uint64_t, 5> outcomes{};
    std::uint64_t buys{}, sells{}, reconstruction_candidates{}, engine_candidates{};
    bool limited = false;
    const auto replay_start = Clock::now();
    std::span<const std::byte> message;
    pulsebook::BookSnapshot snapshot{};
    std::cerr << "Replaying " << adapter.symbol() << " from " << options.file << '\n';
    try {
        while (reader.next(message)) {
            const bool selected = adapter.selected_book_message(message);
            const auto decode_start = selected ? Clock::now() : Clock::time_point{};
            const bool changed = adapter.apply(message, snapshot);
            const auto decode_end = selected ? Clock::now() : Clock::time_point{};
            const bool measured = selected && adapter.book_events() > options.warmup;
            if (measured) {
                ++reconstruction_candidates;
                // A full recorder keeps its initial prefix; report coverage below.
                (void)reconstruction.record_ticks(elapsed_ns(decode_start, decode_end));
            }
            if (options.simulate && selected) {
                if (changed) { session.on_market(snapshot); }
                else { session.advance(pulsebook::replay::itch_timestamp(message)); }
            }
            if (changed) {
                const auto engine_start = Clock::now();
                const auto result = engine.on_book_snapshot(snapshot);
                const auto engine_end = Clock::now();
                if (measured) {
                    ++engine_candidates;
                    (void)processing.record_ticks(elapsed_ns(engine_start, engine_end));
                }
                ++outcomes[static_cast<std::size_t>(result.status)];
                if (result.status == pulsebook::EngineStatus::invalid_update ||
                    result.status == pulsebook::EngineStatus::outbox_full) {
                    throw std::runtime_error("Engine rejected a reconstructed snapshot or its outbox filled");
                }
                pulsebook::OrderRequest order{};
                const bool emitted = engine.pop_order(order);
                if (emitted != (result.status == pulsebook::EngineStatus::order_emitted)) {
                    throw std::runtime_error("Engine result and outbox disagree");
                }
                if (emitted) {
                    const auto expected_price = order.side == pulsebook::Side::buy
                        ? engine.book().best_ask() : engine.book().best_bid();
                    if (!expected_price || order.price_ticks != *expected_price ||
                        order.instrument_id != config.instrument_id ||
                        order.source_sequence != snapshot.sequence_number ||
                        order.quantity != config.strategy.order_quantity) {
                        throw std::runtime_error("Generated order does not match reconstructed book");
                    }
                    if (order.side == pulsebook::Side::buy) {
                        ++buys;
                    } else {
                        ++sells;
                    }
                    if (options.simulate) { session.submit(order); }
                    else if (!pulsebook::bench::fill_benchmark_order(engine, order)) {
                        throw std::runtime_error("Synthetic benchmark fill failed");
                    }
                }
            }
            if (reader.records() % 50'000'000 == 0) {
                std::cerr << "Scanned " << reader.records() << " records; selected book events: "
                          << adapter.book_events() << '\n';
            }
            if (options.max_events != 0 && adapter.book_events() >= options.max_events) {
                limited = true;
                break;
            }
        }
    } catch (const std::exception& error) {
        throw std::runtime_error("Record near " + std::to_string(reader.records()) +
            ", byte offset " + std::to_string(reader.record_offset()) + ": " + error.what());
    }
    if (options.simulate) { session.finish(); }
    const auto replay_end = Clock::now();
    if (!adapter.found_symbol()) {
        throw std::runtime_error("Symbol not found in the stock directory: " + adapter.symbol());
    }
    if (processing.size() == 0) {
        throw std::runtime_error("No measured snapshots; check the symbol, --warmup and --max-events");
    }

    std::cout << "\nPulseBook Nasdaq ITCH replay\n"
              << "Order handling:                 " << (options.simulate ? "local exchange simulation" : "immediate synthetic fills") << '\n'
              << "Symbol:                         " << adapter.symbol() << '\n'
              << "Stock locate:                   " << adapter.stock_locate() << '\n'
              << "Price units:                    0.0001 USD per tick\n"
              << "Coverage:                       " << (limited ? "event-limited prefix" : "full file to EOF") << '\n'
              << "Records scanned:                " << reader.records() << '\n'
              << "Bytes consumed:                 " << reader.bytes_consumed() << '\n'
              << "Selected book events:           " << adapter.book_events() << '\n'
              << "Changed top-five snapshots:     " << adapter.snapshots() << '\n'
              << "Active historical book orders:  " << adapter.active_orders() << '\n'
              << "Warmup book events requested:   " << options.warmup << '\n'
              << "No-order decisions:             " << outcomes[0] << '\n'
              << "BUY orders:                     " << buys << '\n'
              << "SELL orders:                    " << sells << '\n'
              << "Risk / order capacity rejects:  " << outcomes[3] << '\n'
              << "Invalid snapshots / outbox full:" << outcomes[2] + outcomes[4] << '\n'
              << "Reconstruction timing coverage: " << reconstruction.size() << " / " << reconstruction_candidates << '\n'
              << "Engine timing coverage:         " << processing.size() << " / " << engine_candidates << '\n'
              << "Final best bid (ticks):         " << engine.book().best_bid().value_or(0) << '\n'
              << "Final best ask (ticks):         " << engine.book().best_ask().value_or(0) << '\n'
              << "Replay wall time (seconds):     " << elapsed_ns(replay_start, replay_end) / 1e9 << "\n\n";
    if (options.simulate) {
        const auto& stats = session.stats();
        std::cout << "\nLocal exchange (virtual time, configured delays):\n"
                  << "ACK / fill / cancel delay (us): " << options.exchange.ack_delay_ns / 1000 << " / "
                  << options.exchange.fill_delay_ns / 1000 << " / " << options.exchange.cancel_delay_ns / 1000 << '\n'
                  << "Cancel order age (us):          " << options.cancel_after_ns / 1000 << '\n'
                  << "Accepted / rejected orders:     " << stats.accepted << " / " << stats.rejected << '\n'
                  << "Fill reports:                   " << stats.fill_reports << '\n'
                  << "BUY / SELL shares filled:       " << stats.buy_shares << " / " << stats.sell_shares << '\n'
                  << "Cancel requests / confirmed:    " << stats.cancel_requests << " / " << stats.canceled << '\n'
                  << "Cancel rejections (too late):    " << stats.cancel_rejected << '\n'
                  << "Timestamp regressions clamped:  " << stats.timestamp_regressions << '\n';
    }
    std::cout << "Filled position (shares):       " << engine.risk().position() << '\n'
              << "Pending BUY / SELL shares:      " << engine.risk().pending_buy() << " / " << engine.risk().pending_sell() << '\n'
              << "Pending notional (tick-shares): " << engine.risk().pending_notional() << '\n'
              << "Outstanding orders at shutdown: " << engine.risk().outstanding_orders() << "\n\n";
    pulsebook::bench::print_summary("Timer read overhead:", overhead.summarize());
    pulsebook::bench::print_summary("ITCH reconstruction to top-five snapshot:", reconstruction.summarize());
    pulsebook::bench::print_summary("Engine snapshot to decision (mixed outcomes):", processing.summarize());
    std::cout << "\nOffline replay runs as fast as possible; file I/O, reconstruction,\n"
                 "exchange simulation and execution reports are outside engine timing.\n"
                 "Simulator delays are virtual settings, not measured network latency.\n"
                 "Timing includes timer overhead; capped distributions retain the first samples.\n"
                 "This run does not measure DPDK RX/TX, queueing or physical wire latency.\n"
                 "Status: OK\n";
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    if (argc == 2 && (std::string_view(argv[1]) == "--help" || std::string_view(argv[1]) == "-h")) {
        usage();
        return 0;
    }
    try {
        return run(parse_options(argc, argv));
    } catch (const std::exception& error) {
        std::cerr << "ITCH replay error: " << error.what() << '\n';
        return 1;
    }
}
