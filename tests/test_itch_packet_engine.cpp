#include "pulsebook/xdp/itch_packet_engine.hpp"
#include <cassert>
using namespace pulsebook;
using namespace pulsebook::replay;
int main() {
  xdp::ItchPacketEngine engine;
  ItchEvent event{};
  event.type = 'R';
  event.locate = 13;
  event.stock.fill(' ');
  event.stock[0] = 'A';
  event.stock[1] = 'A';
  event.stock[2] = 'P';
  event.stock[3] = 'L';
  engine.seed(event);
  auto action = event;
  action.type = 'H';
  action.state = 'T';
  engine.seed(action);
  ItchEvent session{};
  session.type = 'S';
  session.state = 'Q';
  engine.seed(session);
  for (unsigned i = 0; i < 5; ++i) {
    auto add = event;
    add.type = 'A';
    add.reference = i + 1;
    add.side = 'B';
    add.price = 100 - i;
    add.quantity = 1000;
    engine.seed(add);
    add.reference = i + 11;
    add.side = 'S';
    add.price = 101 + i;
    add.quantity = 10;
    engine.seed(add);
  }
  std::array<std::byte, 36> raw{};
  raw[0] = std::byte{'A'};
  wire::store_be16(raw, 1, 13);
  wire::store_be64(raw, 11, 99);
  raw[19] = std::byte{'B'};
  wire::store_be32(raw, 20, 1000);
  wire::store_be32(raw, 32, 100);
  for (unsigned i = 0; i < 8; ++i)
    raw[24 + i] = static_cast<std::byte>(event.stock[i]);
  const auto result = engine.process(0, raw, xdp::monotonic_ns());
  assert(result.decision.order && !result.gap && !result.duplicate);
  assert(result.decoded <= result.book && result.book <= result.strategy &&
         result.strategy <= result.ready);
  engine.complete(result);
  const auto duplicate = engine.process(0, raw, xdp::monotonic_ns());
  assert(duplicate.duplicate && engine.processed() == 1 &&
         engine.orders() == 1);
  engine.complete(duplicate);
  assert(engine.process(2, raw, xdp::monotonic_ns()).gap);
  raw[35] ^= std::byte{1};
  bool rejected = false;
  try {
    (void)engine.process(0, raw, xdp::monotonic_ns());
  } catch (const std::exception &) {
    rejected = true;
  }
  assert(rejected);
  assert(engine.process(1000, raw, xdp::monotonic_ns()).gap);
}
