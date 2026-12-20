#include "pulsebook/replay/book_checkpoint.hpp"
#include "pulsebook/replay/itch_decoder.hpp"
#include "pulsebook/replay/reference_book.hpp"
#include <cstddef>
#include <cstdint>
#include <span>
extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t *data,
                                      std::size_t size) {
  if (size > 2048)
    return 0;
  pulsebook::replay::ItchEvent event;
  try {
    pulsebook::replay::decode_itch(
        {reinterpret_cast<const std::byte *>(data), size}, event);
  } catch (const std::runtime_error &) {
  }
  if (size >= 55) {
    std::vector<std::byte> copy(reinterpret_cast<const std::byte *>(data),
                                reinterpret_cast<const std::byte *>(data) +
                                    size);
    pulsebook::wire::store_be32(
        copy, size - 4,
        pulsebook::replay::checkpoint_crc(std::span(copy).first(size - 4)));
    try {
      const auto checkpoint = pulsebook::replay::decode_checkpoint(copy);
      auto book = pulsebook::replay::HistoricalBook::restore(checkpoint.book);
      auto reference =
          pulsebook::replay::ReferenceBook::restore(checkpoint.book);
      reference.compare(*book);
    } catch (const std::runtime_error &) {
    }
  }
  return 0;
}
