#include "pulsebook/xdp/itch_packet_engine.hpp"
#include <fstream>
#include <iostream>

// Exercise the exact AF_XDP engine payload processor on real historical input
// without attaching a program or opening any network socket.
int main(int argc, char **argv) {
  try {
    std::string dataset, records, symbol{"AAPL"};
    std::uint64_t bootstrap{};
    for (int i = 1; i < argc; ++i) {
      const std::string flag = argv[i];
      if (++i == argc)
        throw std::invalid_argument("Missing value");
      if (flag == "--dataset")
        dataset = argv[i];
      else if (flag == "--records")
        records = argv[i];
      else if (flag == "--symbol")
        symbol = argv[i];
      else if (flag == "--bootstrap-records")
        bootstrap = std::stoull(argv[i]);
      else
        throw std::invalid_argument("Unknown option");
    }
    if (dataset.empty() || records.empty() || !bootstrap)
      throw std::invalid_argument("Required --dataset FILE --records "
                                  "FRAMED_SAMPLE --bootstrap-records N");
    pulsebook::xdp::ItchPacketEngine engine;
    engine.bootstrap(dataset, symbol, bootstrap);
    std::ifstream source(records, std::ios::binary);
    pulsebook::replay::ItchReader reader(source);
    std::span<const std::byte> raw;
    std::uint32_t sequence{};
    std::uint64_t last_id{}, orders{}, duplicates{};
    while (reader.next(raw)) {
      const auto result =
          engine.process(sequence, raw, pulsebook::xdp::monotonic_ns());
      if (result.gap || result.duplicate)
        throw std::runtime_error("Unexpected sequence result");
      if (result.decision.order) {
        pulsebook::wire::OutboundOrderMessage order;
        if (pulsebook::wire::decode_order(result.decision.encoded, order) !=
                pulsebook::wire::DecodeError::none ||
            order.client_order_id <= last_id || order.quantity != 10 ||
            order.price_ticks <= 0)
          throw std::runtime_error("Invalid order output");
        last_id = order.client_order_id;
        ++orders;
      }
      engine.complete(result);
      const auto retry =
          engine.process(sequence, raw, pulsebook::xdp::monotonic_ns());
      if (!retry.duplicate || retry.gap ||
          retry.decision.encoded != result.decision.encoded)
        throw std::runtime_error("Retry changed business result");
      engine.complete(retry);
      ++duplicates;
      ++sequence;
    }
    if (sequence != 1000 || engine.processed() != 1000 ||
        engine.orders() != orders)
      throw std::runtime_error("Incomplete packet-engine check");
    std::cout << "{\"processed\":" << sequence << ",\"orders\":" << orders
              << ",\"deduplicated_retries\":" << duplicates
              << ",\"status\":\"PASS\",\"network\":\"NOT_MEASURED\"}\n";
  } catch (const std::exception &error) {
    std::cerr << error.what() << '\n';
    return 1;
  }
}
