#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <limits>
#include <map>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>

#include "pulsebook/book/fixed_l2_book.hpp"
#include "pulsebook/wire/endian.hpp"

namespace pulsebook::replay {

inline char message_type(const std::span<const std::byte> message) noexcept {
    return message.empty() ? '\0' : static_cast<char>(message[0]);
}

inline bool is_book_message(const char type) noexcept {
    return type == 'A' || type == 'F' || type == 'E' || type == 'C' ||
           type == 'X' || type == 'D' || type == 'U';
}

// Fixed message sizes for the ITCH 5.0 historical feed used by this replay.
inline std::size_t itch_message_size(const char type) noexcept {
    switch (type) {
        case 'S': case 'W': return 12;
        case 'R': return 39;
        case 'H': return 25;
        case 'Y': case 'N': return 20;
        case 'L': return 26;
        case 'V': case 'J': case 'U': return 35;
        case 'K': return 28;
        case 'h': return 21;
        case 'A': case 'C': return 36;
        case 'F': case 'Q': return 40;
        case 'E': return 31;
        case 'X': return 23;
        case 'D': case 'B': return 19;
        case 'P': return 44;
        case 'I': return 50;
        default: return 0;
    }
}

inline std::uint64_t itch_timestamp(const std::span<const std::byte> message) noexcept {
    std::uint64_t timestamp{};
    for (std::size_t i = 5; i < 11; ++i) {
        timestamp = (timestamp << 8U) | std::to_integer<std::uint8_t>(message[i]);
    }
    return timestamp;
}

class ItchAdapter {
public:
    explicit ItchAdapter(std::string symbol, const InstrumentId instrument_id = 77)
        : symbol_(std::move(symbol)), instrument_id_(instrument_id) {
        if (symbol_.empty() || symbol_.size() > 8) {
            throw std::invalid_argument("Symbol must contain 1 to 8 characters");
        }
        for (auto& ch : symbol_) {
            if (ch < '!' || ch > '~') {
                throw std::invalid_argument("Symbol must contain printable ASCII without spaces");
            }
            if (ch >= 'a' && ch <= 'z') {
                ch = static_cast<char>(ch - 'a' + 'A');
            }
        }
        orders_.reserve(65536);
    }

    // Safe on malformed/short input; apply() performs complete validation.
    [[nodiscard]] bool selected_book_message(
        const std::span<const std::byte> message) const noexcept {
        return found_ && message.size() >= 3 && is_book_message(message_type(message)) &&
               wire::load_be16(message, 1) == locate_;
    }

    // Reconstruct all price levels, then emit only changes to the visible five.
    // This is an offline feed adapter: maps and allocation belong outside the
    // engine latency measurement.
    [[nodiscard]] bool apply(const std::span<const std::byte> message,
                             BookSnapshot& output) {
        const char type = message_type(message);
        const auto size = itch_message_size(type);
        if (size == 0) {
            throw std::runtime_error("Unsupported ITCH message type");
        }
        if (message.size() != size) {
            throw std::runtime_error("Unexpected ITCH message length");
        }
        const auto timestamp = itch_timestamp(message);
        if (timestamp >= 86'400'000'000'000ULL) {
            throw std::runtime_error("ITCH timestamp exceeds one day");
        }
        if (type == 'R') {
            auto symbol = std::string_view(reinterpret_cast<const char*>(message.data() + 11), 8);
            while (!symbol.empty() && symbol.back() == ' ') {
                symbol.remove_suffix(1);
            }
            if (symbol == symbol_) {
                const auto locate = wire::load_be16(message, 1);
                if (locate == 0 || (found_ && locate != locate_)) {
                    throw std::runtime_error("Conflicting or zero stock locate for selected symbol");
                }
                locate_ = locate;
                found_ = true;
            } else if (found_ && wire::load_be16(message, 1) == locate_) {
                throw std::runtime_error("Selected stock locate was reassigned");
            }
            return false;
        }
        if (!selected_book_message(message)) {
            return false;
        }
        if (book_events_ == std::numeric_limits<SequenceNumber>::max()) {
            throw std::runtime_error("Replay event sequence exceeds engine sequence capacity");
        }

        const auto reference = wire::load_be64(message, 11);
        if (type == 'A' || type == 'F') {
            const auto side = static_cast<char>(message[19]);
            if (side != 'B' && side != 'S') {
                throw std::runtime_error("Invalid ITCH order side");
            }
            const auto stock = std::string_view(
                reinterpret_cast<const char*>(message.data() + 24), 8);
            auto trimmed = stock;
            while (!trimmed.empty() && trimmed.back() == ' ') {
                trimmed.remove_suffix(1);
            }
            if (trimmed != symbol_) {
                throw std::runtime_error("Add-order symbol does not match its stock locate");
            }
            add(reference, {side == 'B' ? Side::buy : Side::sell,
                            wire::load_be32(message, 32), wire::load_be32(message, 20)});
        } else {
            const auto existing = orders_.find(reference);
            if (existing == orders_.end()) {
                throw std::runtime_error("Unknown order reference; replay must start before the order was added");
            }
            const Order old = existing->second;
            if (type == 'U') {
                const auto new_reference = wire::load_be64(message, 19);
                const Order replacement{old.side, wire::load_be32(message, 31),
                                         wire::load_be32(message, 27)};
                validate_order(new_reference, replacement);
                if (new_reference == reference || orders_.contains(new_reference)) {
                    throw std::runtime_error("Duplicate replacement order reference");
                }
                remove_liquidity(old, old.quantity);
                orders_.erase(existing);
                add(new_reference, replacement);
            } else {
                // C reports an execution price, but removes shares at the
                // resting order's original display price, just like E.
                const auto removed = type == 'D' ? old.quantity : wire::load_be32(message, 19);
                if (removed == 0 || removed > old.quantity) {
                    throw std::runtime_error("Execution/cancellation exceeds remaining order quantity");
                }
                remove_liquidity(old, removed);
                if (removed == old.quantity) {
                    orders_.erase(existing);
                } else {
                    existing->second.quantity -= removed;
                }
            }
        }
        ++book_events_;

        BookSnapshot snapshot{};
        snapshot.instrument_id = instrument_id_;
        snapshot.sequence_number = static_cast<SequenceNumber>(book_events_);
        snapshot.exchange_timestamp_ns = timestamp;
        copy_levels(bids_, snapshot.bids);
        copy_levels(asks_, snapshot.asks);
        if (snapshot.bids == last_snapshot_.bids && snapshot.asks == last_snapshot_.asks) {
            return false;
        }
        last_snapshot_ = snapshot;
        output = snapshot;
        ++snapshots_;
        return true;
    }

    [[nodiscard]] bool found_symbol() const noexcept { return found_; }
    [[nodiscard]] const std::string& symbol() const noexcept { return symbol_; }
    [[nodiscard]] std::uint16_t stock_locate() const noexcept { return locate_; }
    [[nodiscard]] std::uint64_t book_events() const noexcept { return book_events_; }
    [[nodiscard]] std::uint64_t snapshots() const noexcept { return snapshots_; }
    [[nodiscard]] std::size_t active_orders() const noexcept { return orders_.size(); }

private:
    struct Order {
        Side side;
        PriceTicks price;
        Quantity quantity;
    };

    static void validate_order(const std::uint64_t reference, const Order& order) {
        if (reference == 0 || order.price <= 0 || order.quantity == 0) {
            throw std::runtime_error("Invalid order reference, price or quantity");
        }
    }

    void add(const std::uint64_t reference, const Order& order) {
        validate_order(reference, order);
        if (orders_.contains(reference)) {
            throw std::runtime_error("Duplicate order reference");
        }
        orders_.emplace(reference, order);
        if (order.side == Side::buy) {
            bids_[order.price] += order.quantity;
        } else {
            asks_[order.price] += order.quantity;
        }
    }

    template <class Levels>
    static void subtract(Levels& levels, const Order& order, const Quantity quantity) {
        const auto level = levels.find(order.price);
        if (level == levels.end() || level->second < quantity) {
            throw std::runtime_error("Inconsistent aggregated book quantity");
        }
        level->second -= quantity;
        if (level->second == 0) {
            levels.erase(level);
        }
    }

    void remove_liquidity(const Order& order, const Quantity quantity) {
        if (order.side == Side::buy) {
            subtract(bids_, order, quantity);
        } else {
            subtract(asks_, order, quantity);
        }
    }

    template <class Levels>
    static void copy_levels(const Levels& source,
                            std::array<BookLevel, kVisibleDepth>& target) {
        std::size_t index{};
        for (const auto& [price, quantity] : source) {
            if (index == kVisibleDepth) {
                break;
            }
            if (quantity > std::numeric_limits<Quantity>::max()) {
                throw std::runtime_error("Aggregated level exceeds engine quantity capacity");
            }
            target[index++] = {price, static_cast<Quantity>(quantity), true};
        }
    }

    std::string symbol_;
    InstrumentId instrument_id_;
    bool found_{};
    std::uint16_t locate_{};
    std::uint64_t book_events_{};
    std::uint64_t snapshots_{};
    std::unordered_map<std::uint64_t, Order> orders_;
    std::map<PriceTicks, std::uint64_t, std::greater<PriceTicks>> bids_;
    std::map<PriceTicks, std::uint64_t> asks_;
    BookSnapshot last_snapshot_{};
};

}  // namespace pulsebook::replay
