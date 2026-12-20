#include <charconv>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "pulsebook/replay/itch_adapter.hpp"
#include "pulsebook/replay/itch_reader.hpp"

// Extract a validated bounded prefix before any network filter is attached.
int main(int argc, char **argv) {
  try {
    std::string file, symbol{"AAPL"};
    std::uint32_t count{1000};
    bool engine{}, market_open{};
    std::uint64_t bootstrap_records{}, first_book_sequence{};
    for (int i = 1; i < argc; ++i) {
      const std::string_view flag(argv[i]);
      if (flag == "--engine") {
        engine = true;
        continue;
      }
      if (++i == argc) {
        throw std::invalid_argument("Missing option value");
      }
      if (flag == "--file") {
        file = argv[i];
      } else if (flag == "--symbol") {
        symbol = argv[i];
      } else if (flag == "--count") {
        const std::string_view text(argv[i]);
        const auto [end, error] =
            std::from_chars(text.data(), text.data() + text.size(), count);
        if (error != std::errc{} || end != text.data() + text.size() ||
            count < 2 || count > 1000) {
          throw std::invalid_argument("--count must be between 2 and 1000");
        }
      } else {
        throw std::invalid_argument("Unknown option: " + std::string(flag));
      }
    }
    if (file.empty()) {
      throw std::invalid_argument(
          "Required: --file PATH [--symbol AAPL] [--count 1000]");
    }
    std::ifstream input(file, std::ios::binary);
    if (!input) {
      throw std::runtime_error("Cannot open ITCH file");
    }
    pulsebook::replay::ItchReader reader(input);
    pulsebook::replay::ItchAdapter adapter(symbol);
    pulsebook::BookSnapshot snapshot{};
    std::vector<std::string> records;
    std::span<const std::byte> message;
    constexpr char hex[] = "0123456789abcdef";
    while (records.size() < count &&
           reader.records() < (engine ? 100'000'000ULL : 10'000'000ULL) &&
           reader.next(message)) {
      if (pulsebook::replay::message_type(message) == 'S' &&
          message.size() == 12 && static_cast<char>(message[11]) == 'Q') {
        market_open = true;
      }
      const bool selected = adapter.selected_book_message(message);
      const bool found_before = adapter.found_symbol();
      (void)adapter.apply(message, snapshot);
      if (engine) {
        const bool relevant =
            selected ||
            (adapter.found_symbol() && pulsebook::wire::load_be16(message, 1) ==
                                           adapter.stock_locate()) ||
            pulsebook::replay::message_type(message) == 'S';
        if (!market_open || (records.empty() ? !selected : !relevant)) {
          continue;
        }
        if (records.empty()) {
          bootstrap_records = reader.records() - 1;
          first_book_sequence = adapter.book_events();
        }
      } else if (!selected && (found_before || !adapter.found_symbol())) {
        continue;
      }
      if (message.size() > 50) {
        throw std::runtime_error("ITCH message exceeds transport limit");
      }
      std::string encoded;
      for (const auto byte : message) {
        const auto value = std::to_integer<unsigned>(byte);
        encoded += hex[value >> 4];
        encoded += hex[value & 15];
      }
      records.push_back(std::move(encoded));
    }
    if (records.size() != count) {
      throw std::runtime_error(
          "Not enough selected records in the first 10000000 input records");
    }
    std::cout << "{\"records_scanned\":" << reader.records()
              << ",\"book_events\":" << adapter.book_events()
              << ",\"stock_locate\":" << adapter.stock_locate()
              << ",\"bootstrap_records\":" << bootstrap_records
              << ",\"first_book_sequence\":" << first_book_sequence
              << ",\"messages\":[";
    for (std::size_t i = 0; i < records.size(); ++i) {
      if (i) {
        std::cout << ',';
      }
      std::cout << '"' << records[i] << '"';
    }
    std::cout << "]}\n";
  } catch (const std::exception &error) {
    std::cerr << "ITCH sample: " << error.what() << '\n';
    return 1;
  }
}
