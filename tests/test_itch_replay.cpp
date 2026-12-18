#include <cassert>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "pulsebook/replay/itch_adapter.hpp"
#include "pulsebook/replay/itch_reader.hpp"

namespace {

using Bytes = std::vector<std::byte>;
using pulsebook::BookSnapshot;
using pulsebook::replay::ItchAdapter;
using namespace pulsebook::wire;

Bytes message(const char type, const std::uint16_t locate = 13) {
    Bytes bytes(pulsebook::replay::itch_message_size(type));
    assert(bytes.size() >= 11);
    bytes[0] = static_cast<std::byte>(type);
    store_be16(bytes, 1, locate);
    // 09:30:00, encoded in the six-byte timestamp field.
    const std::uint64_t timestamp = 34'200'000'000'000;
    for (std::size_t i = 0; i < 6; ++i) {
        bytes[5 + i] = static_cast<std::byte>((timestamp >> (8 * (5 - i))) & 0xff);
    }
    return bytes;
}

void symbol_at(Bytes& bytes, const std::size_t offset, const std::string& symbol) {
    for (std::size_t i = 0; i < 8; ++i) {
        bytes[offset + i] = static_cast<std::byte>(i < symbol.size() ? symbol[i] : ' ');
    }
}

Bytes directory(const std::string& symbol = "AAPL", const std::uint16_t locate = 13) {
    auto bytes = message('R', locate);
    symbol_at(bytes, 11, symbol);
    return bytes;
}

Bytes add(const std::uint64_t id, const char side, const std::uint32_t price,
          const std::uint32_t quantity, const char type = 'A',
          const std::uint16_t locate = 13, const std::string& symbol = "AAPL") {
    auto bytes = message(type, locate);
    store_be64(bytes, 11, id);
    bytes[19] = static_cast<std::byte>(side);
    store_be32(bytes, 20, quantity);
    symbol_at(bytes, 24, symbol);
    store_be32(bytes, 32, price);
    return bytes;
}

Bytes reduce(const char type, const std::uint64_t id, const std::uint32_t quantity = 0) {
    auto bytes = message(type);
    store_be64(bytes, 11, id);
    if (type != 'D') {
        store_be32(bytes, 19, quantity);
    }
    return bytes;
}

Bytes replace(const std::uint64_t old_id, const std::uint64_t new_id,
              const std::uint32_t price, const std::uint32_t quantity) {
    auto bytes = message('U');
    store_be64(bytes, 11, old_id);
    store_be64(bytes, 19, new_id);
    store_be32(bytes, 27, quantity);
    store_be32(bytes, 31, price);
    return bytes;
}

template <class Function>
void throws(Function function) {
    bool failed = false;
    try {
        function();
    } catch (const std::exception&) {
        failed = true;
    }
    assert(failed);
}

void seed(ItchAdapter& adapter) {
    BookSnapshot snapshot{};
    assert(!adapter.apply(directory(), snapshot));
    assert(adapter.found_symbol());
    assert(adapter.stock_locate() == 13);
}

std::string framed(const Bytes& bytes) {
    Bytes prefix(2);
    store_be16(prefix, 0, static_cast<std::uint16_t>(bytes.size()));
    return std::string(reinterpret_cast<const char*>(prefix.data()), prefix.size()) +
           std::string(reinterpret_cast<const char*>(bytes.data()), bytes.size());
}

void test_order_lifecycle() {
    ItchAdapter adapter("aapl");
    seed(adapter);
    BookSnapshot snapshot{};
    // A non-selected instrument never changes this book.
    assert(!adapter.apply(add(99, 'B', 99, 999, 'A', 7, "MSFT"), snapshot));
    assert(adapter.book_events() == 0);
    assert(adapter.apply(add(1, 'B', 100, 100), snapshot));
    assert(adapter.apply(add(2, 'B', 100, 50, 'F'), snapshot));
    assert(snapshot.bids[0].quantity == 150);
    assert(snapshot.bids[0].price_ticks == 100);
    assert(snapshot.exchange_timestamp_ns == 34'200'000'000'000);
    assert(snapshot.instrument_id == 77);
    assert(adapter.active_orders() == 2);
    assert(adapter.apply(reduce('E', 1, 40), snapshot));
    assert(snapshot.bids[0].quantity == 110);
    assert(adapter.apply(reduce('X', 1, 10), snapshot));
    assert(snapshot.bids[0].quantity == 100);
    auto execution = reduce('C', 1, 50);
    store_be32(execution, 32, 999); // Executed at a different price.
    assert(adapter.apply(execution, snapshot));
    assert(snapshot.bids[0].price_ticks == 100);
    assert(snapshot.bids[0].quantity == 50);
    assert(adapter.active_orders() == 1);
    assert(adapter.apply(replace(2, 3, 101, 70), snapshot));
    assert(snapshot.bids[0].price_ticks == 101);
    assert(snapshot.bids[0].quantity == 70);
    assert(!snapshot.bids[1].active);
    throws([&] { (void)adapter.apply(reduce('D', 2), snapshot); });
    assert(adapter.apply(reduce('D', 3), snapshot));
    assert(!snapshot.bids[0].active);
    assert(adapter.active_orders() == 0);
    assert(adapter.book_events() == 7);
    assert(adapter.snapshots() == 7);
    for (const auto type : {'P', 'Q', 'B', 'I', 'H', 'Y', 'L', 'S', 'N'}) {
        assert(!adapter.apply(message(type), snapshot));
    }
    assert(adapter.book_events() == 7);
}

void test_depth_and_level_shifts() {
    ItchAdapter adapter("AAPL");
    seed(adapter);
    BookSnapshot snapshot{};
    for (std::uint32_t i = 0; i < 5; ++i) {
        assert(adapter.apply(add(i + 1, 'B', 100 - i, 10), snapshot));
        assert(adapter.apply(add(i + 11, 'S', 101 + i, 20), snapshot));
    }
    // Track liquidity below the visible five so it can move into view later.
    assert(!adapter.apply(add(6, 'B', 95, 30), snapshot));
    assert(!adapter.apply(add(16, 'S', 106, 40), snapshot));
    assert(adapter.book_events() == 12);
    assert(adapter.snapshots() == 10);
    assert(adapter.apply(reduce('D', 1), snapshot));
    assert(snapshot.bids[0].price_ticks == 99);
    assert(snapshot.bids[4].price_ticks == 95);
    assert(snapshot.bids[4].quantity == 30);
    assert(adapter.apply(replace(11, 21, 107, 50), snapshot));
    assert(snapshot.asks[0].price_ticks == 102);
    assert(snapshot.asks[4].price_ticks == 106);
    // Replacement keeps the resting side even though U contains no side field.
    assert(adapter.apply(reduce('X', 12, 20), snapshot));
    assert(snapshot.asks[4].price_ticks == 107);
    assert(snapshot.asks[4].quantity == 50);
}

void test_bad_input() {
    BookSnapshot snapshot{};
    ItchAdapter adapter("AAPL");
    seed(adapter);
    assert(adapter.apply(add(1, 'B', 100, 10), snapshot));
    throws([&] { (void)adapter.apply(add(1, 'S', 101, 10), snapshot); });
    throws([&] { (void)adapter.apply(reduce('X', 1, 11), snapshot); });
    throws([&] { (void)adapter.apply(reduce('E', 1, 0), snapshot); });
    throws([&] { (void)adapter.apply(reduce('D', 999), snapshot); });
    throws([&] { (void)adapter.apply(replace(1, 1, 101, 10), snapshot); });
    throws([&] { (void)adapter.apply(replace(1, 2, 0, 10), snapshot); });
    throws([&] { (void)adapter.apply(add(2, '?', 101, 10), snapshot); });
    throws([&] { (void)adapter.apply(add(0, 'B', 101, 10), snapshot); });
    throws([&] { (void)adapter.apply(add(2, 'B', 101, 0), snapshot); });
    throws([&] { (void)adapter.apply(add(2, 'B', 101, 10, 'A', 13, "MSFT"), snapshot); });
    throws([&] { (void)adapter.apply(directory("AAPL", 99), snapshot); });
    throws([&] { (void)adapter.apply(directory("MSFT", 13), snapshot); });
    assert(adapter.active_orders() == 1);
    auto truncated = add(2, 'B', 100, 20);
    truncated.pop_back();
    throws([&] { (void)adapter.apply(truncated, snapshot); });
    auto bad_time = message('S');
    for (std::size_t i = 5; i < 11; ++i) {
        bad_time[i] = std::byte{0xff};
    }
    throws([&] { (void)adapter.apply(bad_time, snapshot); });
    throws([&] { (void)adapter.apply(Bytes{std::byte{'Z'}}, snapshot); });
    throws([&] { (void)adapter.apply(Bytes{}, snapshot); });
    for (const auto type : std::string("SRHYL VWKJhAFECXDUPQBIN")) {
        if (pulsebook::replay::itch_message_size(type) == 0) {
            continue;
        }
        const auto valid = message(type);
        for (std::size_t size = 0; size < valid.size(); ++size) {
            throws([&] {
                (void)adapter.apply(std::span<const std::byte>(valid).first(size), snapshot);
            });
        }
    }
    throws([] { ItchAdapter invalid(""); });
    throws([] { ItchAdapter invalid("ABCDEFGHI"); });
    throws([] { ItchAdapter invalid("A A"); });

    ItchAdapter large("AAPL");
    seed(large);
    assert(large.apply(add(1, 'B', 100, std::numeric_limits<std::uint32_t>::max()), snapshot));
    throws([&] { (void)large.apply(add(2, 'B', 100, 1), snapshot); });
}

void test_reader() {
    using pulsebook::replay::ItchReader;
    std::string data = framed(directory());
    for (std::uint64_t i = 1; i <= 5000; ++i) {
        data += framed(add(i, 'B', 100, 10));
        data += framed(reduce('D', i));
    }
    std::istringstream input(data);
    ItchReader reader(input, 65537);
    ItchAdapter adapter("AAPL");
    BookSnapshot snapshot{};
    std::span<const std::byte> bytes;
    while (reader.next(bytes)) {
        (void)adapter.apply(bytes, snapshot);
    }
    assert(reader.records() == 10001);
    assert(reader.bytes_consumed() == data.size());
    assert(adapter.book_events() == 10000);
    assert(adapter.active_orders() == 0);
    assert(!reader.next(bytes));

    for (const auto& malformed : {std::string(1, '\0'), std::string(2, '\0'),
            framed(add(1, 'B', 100, 1)).substr(0, 10)}) {
        std::istringstream bad(malformed);
        ItchReader broken(bad);
        throws([&] { (void)broken.next(bytes); });
    }
    std::istringstream empty("");
    ItchReader empty_reader(empty);
    assert(!empty_reader.next(bytes));

    std::istringstream failed("");
    failed.setstate(std::ios::badbit);
    ItchReader failed_reader(failed);
    throws([&] { (void)failed_reader.next(bytes); });
}

}  // namespace

int main() {
    test_order_lifecycle();
    test_depth_and_level_shifts();
    test_bad_input();
    test_reader();
}
