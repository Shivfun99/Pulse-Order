#include <cassert>
#include <vector>

#include "pulsebook/replay/itch_decoder.hpp"

using namespace pulsebook;
using namespace pulsebook::replay;

template <class F> void rejects(F f) {
  bool caught{};
  try {
    f();
  } catch (const std::exception &) {
    caught = true;
  }
  assert(caught);
}
std::vector<std::byte> fixture(char type, unsigned size) {
  std::vector<std::byte> raw(size);
  raw[0] = static_cast<std::byte>(type);
  wire::store_be16(raw, 1, 13);
  raw[5] = std::byte{1};
  raw[10] = std::byte{9};
  return raw;
}
void stock(std::vector<std::byte> &raw, unsigned offset) {
  for (unsigned i = 0; i < 8; ++i)
    raw[offset + i] = static_cast<std::byte>(i < 4 ? "AAPL"[i] : ' ');
}
int main() {
  // Sizes and field offsets are independent fixtures from the ITCH 5.0 spec.
  const std::pair<char, unsigned> types[] = {
      {'S', 12}, {'R', 39}, {'H', 25}, {'Y', 20}, {'L', 26}, {'V', 35},
      {'W', 12}, {'K', 28}, {'J', 35}, {'h', 21}, {'A', 36}, {'F', 40},
      {'E', 31}, {'C', 36}, {'X', 23}, {'D', 19}, {'U', 35}, {'P', 44},
      {'Q', 40}, {'B', 19}, {'I', 50}, {'N', 20}};
  ItchEvent out;
  for (auto [type, size] : types) {
    auto raw = fixture(type, size);
    if (type == 'S')
      raw[11] = std::byte{'Q'};
    if (type == 'R' || type == 'H')
      stock(raw, 11);
    if (type == 'H')
      raw[19] = std::byte{'T'};
    if (is_book_message(type)) {
      wire::store_be64(raw, 11, 0x0102030405060708ULL);
      if (type == 'A' || type == 'F') {
        raw[19] = std::byte{'S'};
        wire::store_be32(raw, 20, 4321);
        stock(raw, 24);
        wire::store_be32(raw, 32, 2987654);
      } else if (type == 'U') {
        wire::store_be64(raw, 19, 0x0807060504030201ULL);
        wire::store_be32(raw, 27, 4321);
        wire::store_be32(raw, 31, 2987654);
      } else if (type != 'D')
        wire::store_be32(raw, 19, 4321);
    }
    if (type == 'P') {
      stock(raw, 24);
      wire::store_be32(raw, 20, 4321);
      wire::store_be32(raw, 32, 2987654);
    }
    if (type == 'Q') {
      stock(raw, 19);
      wire::store_be64(raw, 11, 123456789012ULL);
      wire::store_be32(raw, 27, 2987654);
    }
    assert(decode_itch(raw, out));
    assert(out.type == type && out.locate == 13 &&
           out.timestamp == ((1ULL << 40) + 9));
    if (is_book_message(type))
      assert(out.reference == 0x0102030405060708ULL);
    if (type == 'U')
      assert(out.replacement == 0x0807060504030201ULL);
    if (type == 'A' || type == 'F')
      assert(out.side == 'S');
    if (type == 'A' || type == 'F' || type == 'U' || type == 'P')
      assert(out.quantity == 4321 && out.price == 2987654);
    if (type == 'E' || type == 'C' || type == 'X')
      assert(out.quantity == 4321);
    if (type == 'P' || type == 'Q')
      assert(!out.book_event());
    if (type == 'Q')
      assert(out.quantity == 123456789012ULL && out.price == 2987654);
    for (unsigned n = 0; n < size; ++n)
      rejects([&] {
        (void)decode_itch(std::span<const std::byte>(raw).first(n), out);
      });
    raw.push_back(std::byte{});
    rejects([&] { (void)decode_itch(raw, out); });
  }
  auto raw = fixture('S', 12);
  raw[11] = std::byte{'?'};
  rejects([&] { (void)decode_itch(raw, out); });
  raw = fixture('H', 25);
  stock(raw, 11);
  raw[19] = std::byte{'?'};
  rejects([&] { (void)decode_itch(raw, out); });
  raw = fixture('R', 39);
  stock(raw, 11);
  raw[12] = std::byte{0x80};
  rejects([&] { (void)decode_itch(raw, out); });
  raw = fixture('?', 11);
  assert(!decode_itch(raw, out));
}
