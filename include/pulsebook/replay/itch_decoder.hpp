#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <span>
#include <stdexcept>
#include <string>

#include "pulsebook/replay/itch_adapter.hpp"

namespace pulsebook::replay {

// Stock locate identifies the instrument; the tracking number is NOT a feed
// sequence.
struct ItchEvent {
  char type{}, side{}, state{};
  std::uint16_t locate{};
  std::uint64_t timestamp{}, reference{}, replacement{}, quantity{};
  std::uint32_t price{};
  std::array<char, 8> stock{};
  [[nodiscard]] bool book_event() const noexcept {
    return is_book_message(type);
  }
};

inline bool decode_itch(const std::span<const std::byte> bytes,
                        ItchEvent &event) {
  event = {};
  if (bytes.empty()) {
    throw std::runtime_error("Empty ITCH record");
  }
  event.type = static_cast<char>(bytes[0]);
  const auto expected = itch_message_size(event.type);
  if (!expected) {
    return false;
  }
  if (bytes.size() != expected) {
    throw std::runtime_error("Invalid ITCH message length");
  }
  event.locate = wire::load_be16(bytes, 1);
  event.timestamp = itch_timestamp(bytes);
  if (event.timestamp >= 86'400'000'000'000ULL) {
    throw std::runtime_error("ITCH time exceeds one day");
  }
  const auto stock = [&](const unsigned offset) {
    for (unsigned i = 0; i < 8; ++i) {
      const auto ch = static_cast<char>(bytes[offset + i]);
      if (ch < ' ' || ch > '~') {
        throw std::runtime_error("Non-ASCII stock symbol");
      }
      event.stock[i] = ch;
    }
  };
  switch (event.type) {
  case 'R':
    stock(11);
    break;
  case 'H':
    stock(11);
    event.state = static_cast<char>(bytes[19]);
    if (std::string("HPQT").find(event.state) == std::string::npos) {
      throw std::runtime_error("Invalid trading state");
    }
    break;
  case 'S':
    event.state = static_cast<char>(bytes[11]);
    if (std::string("OSQMEC").find(event.state) == std::string::npos) {
      throw std::runtime_error("Invalid session marker");
    }
    break;
  case 'A':
  case 'F':
    event.reference = wire::load_be64(bytes, 11);
    event.side = static_cast<char>(bytes[19]);
    event.quantity = wire::load_be32(bytes, 20);
    stock(24);
    event.price = wire::load_be32(bytes, 32);
    if (event.side != 'B' && event.side != 'S') {
      throw std::runtime_error("Invalid book side");
    }
    break;
  case 'U':
    event.reference = wire::load_be64(bytes, 11);
    event.replacement = wire::load_be64(bytes, 19);
    event.quantity = wire::load_be32(bytes, 27);
    event.price = wire::load_be32(bytes, 31);
    if (!event.replacement || event.replacement == event.reference) {
      throw std::runtime_error("Invalid replacement reference");
    }
    break;
  case 'E':
  case 'C':
  case 'X':
    event.reference = wire::load_be64(bytes, 11);
    event.quantity = wire::load_be32(bytes, 19);
    break;
  case 'D':
    event.reference = wire::load_be64(bytes, 11);
    break;
  case 'P':
    stock(24);
    event.quantity = wire::load_be32(bytes, 20);
    event.price = wire::load_be32(bytes, 32);
    break;
  case 'Q':
    stock(19);
    event.quantity = wire::load_be64(bytes, 11);
    event.price = wire::load_be32(bytes, 27);
    break;
  default:
    break; // Valid administrative/trade reports do not mutate displayed
           // liquidity.
  }
  if (event.book_event() &&
      (!event.locate || !event.reference ||
       (event.type != 'D' && !event.quantity) ||
       ((event.type == 'A' || event.type == 'F' || event.type == 'U') &&
        !event.price))) {
    throw std::runtime_error("Zero field in displayed-book event");
  }
  if (event.type == 'R' && !event.locate) {
    throw std::runtime_error("Zero directory locate");
  }
  return true;
}

inline std::string stock_name(const std::array<char, 8> &stock) {
  std::string result(stock.begin(), stock.end());
  while (!result.empty() && result.back() == ' ') {
    result.pop_back();
  }
  return result;
}
} // namespace pulsebook::replay
