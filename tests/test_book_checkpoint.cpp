#include "pulsebook/replay/book_checkpoint.hpp"
#include "pulsebook/replay/reference_book.hpp"
#include <cassert>
#include <filesystem>
#include <unistd.h>
using namespace pulsebook::replay;
int main() {
  auto book = std::make_unique<HistoricalBook>();
  ItchEvent directory{};
  directory.type = 'R';
  directory.locate = 13;
  directory.stock = {'A', 'A', 'P', 'L', ' ', ' ', ' ', ' '};
  book->apply(directory);
  auto add = directory;
  add.type = 'A';
  add.side = 'B';
  add.quantity = 10;
  add.price = 100;
  for (unsigned i = 1; i <= 20; ++i) {
    add.reference = i;
    book->apply(add);
  }
  auto remove = add;
  remove.type = 'D';
  remove.reference = 3;
  book->apply(remove);
  add.reference = 21;
  book->apply(add);
  BookCheckpoint data{book->checkpoint(),
                      {'L', 'O', 'C', 'A', 'L', '0', '0', '0', '0', '1'},
                      24};
  auto bytes = encode_checkpoint(data);
  const auto decoded = decode_checkpoint(bytes);
  auto restored = HistoricalBook::restore(decoded.book);
  auto shadow = ReferenceBook::restore(decoded.book);
  shadow.compare(*restored);
  assert(restored->active_orders() == book->active_orders());
  for (const auto &[id, order] : book->orders()) {
    const auto *copy = restored->find(id);
    assert(copy && copy->quantity == order.quantity &&
           copy->priority == order.priority &&
           copy->previous == order.previous && copy->next == order.next);
  }
  remove.reference = 1;
  restored->apply(remove);
  shadow.apply(remove);
  shadow.compare(*restored);
  auto malformed = bytes;
  malformed[20] ^= std::byte{1};
  bool failed{};
  try {
    decode_checkpoint(malformed);
  } catch (const std::runtime_error &) {
    failed = true;
  }
  assert(failed);
  for (unsigned length = 0; length < 55; ++length) {
    failed = false;
    try {
      decode_checkpoint(std::span(bytes).first(length));
    } catch (const std::runtime_error &) {
      failed = true;
    }
    assert(failed);
  }
  const auto path = std::filesystem::temp_directory_path() /
                    ("pulse_book_" + std::to_string(getpid()) + ".snapshot");
  write_checkpoint(path, data);
  assert(read_checkpoint(path).next_sequence == 24);
  std::filesystem::remove(path);
}
