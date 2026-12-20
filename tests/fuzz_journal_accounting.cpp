#include "pulsebook/production/binary_journal.hpp"
#include "pulsebook/production/financial_account.hpp"
#include "pulsebook/production/journal_snapshot.hpp"
#include <cstdlib>
#include <cstring>

extern "C" int LLVMFuzzerTestOneInput(const std::uint8_t *data,
                                      std::size_t size) {
  using namespace pulsebook::production;
  if (size > 4096)
    return 0;
  if (size >= 32) {
    std::array<std::byte, 32> header;
    std::memcpy(header.data(), data, 32);
    try {
      (void)snapshot_sequence(header, size);
    } catch (const std::runtime_error &) {
    }
  }
  if (size >= 96) {
    JournalRecord record;
    std::memcpy(record.data(), data, 96);
    try {
      const auto sequence = get(record, 16, 8);
      const auto event = decode_record(record, sequence);
      if (encode_record(sequence, event) != record)
        std::abort();
    } catch (const std::runtime_error &) {
    }
    // Valid framing and fresh CRC lead mutations into canonical padding and
    // event-bound checks, rather than only magic/checksum rejection.
    std::memcpy(record.data(), "PULSWAL1", 8);
    put(record, 8, 1, 4);
    put(record, 12, 96, 4);
    put(record, 16, 1, 8);
    put(record, 88, crc32(std::span(record).first(88)), 4);
    try {
      (void)decode_record(record, 1);
    } catch (const std::runtime_error &) {
    }
  }
  FinancialAccount account;
  for (std::size_t i = 0; i + 13 <= size; i += 13) {
    const auto bytes = std::as_bytes(std::span(data + i, 13));
    const auto quantity = static_cast<std::uint32_t>(get(bytes, 1, 4));
    const auto price =
        static_cast<std::int64_t>(get(bytes, 5, 8) & 0x7fffffffffffffffULL);
    auto before = account;
    try {
      account.fill(data[i] & 1, quantity, price);
      if (account.position !=
          before.position +
              ((data[i] & 1) ? quantity : -static_cast<std::int64_t>(quantity)))
        std::abort();
    } catch (const std::runtime_error &) {
      if (account.position != before.position || account.cash != before.cash ||
          account.cost != before.cost || account.realized != before.realized)
        std::abort();
    }
  }
  return 0;
}
