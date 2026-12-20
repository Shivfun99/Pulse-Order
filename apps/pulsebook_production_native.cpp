#include "pulsebook/replay/book_checkpoint.hpp"
#include "pulsebook/replay/historical_book.hpp"
#include "pulsebook/replay/reference_book.hpp"
#include "pulsebook/sim/price_time_exchange.hpp"
#include "pulsebook/strategy/imbalance_strategy.hpp"
#include "pulsebook/wire/order_packet.hpp"
#include "production_execution.hpp"
#include <array>
#include <charconv>
#include <filesystem>
#include <iostream>
#include <memory>
#include <sstream>
#include <string>
#include <sys/file.h>
#include <sys/stat.h>
#include <vector>
using namespace pulsebook;
int main(int argc, char **argv) {
  if(argc>1 && std::string_view(argv[1])=="--pipeline")
    return production::production_execution_main(argc,argv);
  std::filesystem::path state_directory;
  if (argc != 1) {
    if (argc != 3 || std::string(argv[1]) != "--state-dir")
      return 2;
    state_directory = argv[2];
    struct stat info{};
    if (lstat(state_directory.c_str(), &info) || !S_ISDIR(info.st_mode) ||
        info.st_uid != getuid() || (info.st_mode & 077))
      return 2;
  }
  int owner = -1;
  if (!state_directory.empty()) {
    owner = ::open((state_directory / "owner.lock").c_str(),
                   O_CREAT | O_RDWR | O_NOFOLLOW, 0600);
    if (owner < 0 || flock(owner, LOCK_EX | LOCK_NB))
      return 2;
    for (const auto &entry :
         std::filesystem::directory_iterator(state_directory)) {
      const auto name = entry.path().filename().string();
      if (name.rfind("book.snapshot.tmp.", 0) != 0)
        continue;
      struct stat info{};
      if (!lstat(entry.path().c_str(), &info) && S_ISREG(info.st_mode) &&
          info.st_uid == getuid())
        std::filesystem::remove(entry.path());
    }
  }
  auto book = std::make_unique<replay::HistoricalBook>();
  replay::ReferenceBook reference;
  sim::PriceTimeExchange<256> venue;
  char session{};
  std::uint64_t events{};
  std::array<char, 4096> line{};
  while (std::cin.getline(line.data(), line.size())) {
    try {
      std::istringstream input(line.data());
      char op{};
      input >> op;
      if (op == 'S' || op == 'L') {
        if (state_directory.empty())
          throw std::runtime_error(
              "Native checkpoint directory not configured");
        replay::BookCheckpoint checkpoint;
        if (op == 'S') {
          std::string transport;
          input >> checkpoint.next_sequence >> transport;
          if (!input || transport.size() != 20)
            throw std::runtime_error("Checkpoint sequence/session input");
          for (unsigned i = 0; i < 10; ++i) {
            unsigned value{};
            const auto parsed =
                std::from_chars(transport.data() + i * 2,
                                transport.data() + i * 2 + 2, value, 16);
            if (parsed.ec != std::errc{} ||
                parsed.ptr != transport.data() + i * 2 + 2)
              throw std::runtime_error("Checkpoint session hex");
            checkpoint.session[i] = static_cast<char>(value);
          }
          checkpoint.book = book->checkpoint();
          replay::write_checkpoint(state_directory / "book.snapshot",
                                   checkpoint);
        } else {
          checkpoint =
              replay::read_checkpoint(state_directory / "book.snapshot");
          auto restored = replay::HistoricalBook::restore(checkpoint.book);
          auto shadow = replay::ReferenceBook::restore(checkpoint.book);
          shadow.compare(*restored);
          book = std::move(restored);
          reference = std::move(shadow);
          session = checkpoint.book.session;
          events = 0;
          for (const auto &symbol : checkpoint.book.symbols)
            events += symbol.events;
        }
        std::cout << "{\"next_sequence\":" << checkpoint.next_sequence
                  << ",\"events\":" << events << ",\"reference\":true}\n";
      } else if (op == 'B') {
        std::string hex;
        input >> hex;
        if (hex.size() % 2 || hex.size() > 2048)
          throw std::runtime_error("hex length");
        std::vector<std::byte> bytes;
        for (std::size_t i = 0; i < hex.size(); i += 2) {
          unsigned value{};
          auto parsed =
              std::from_chars(hex.data() + i, hex.data() + i + 2, value, 16);
          if (parsed.ec != std::errc{} || parsed.ptr != hex.data() + i + 2)
            throw std::runtime_error("hex field");
          bytes.push_back(static_cast<std::byte>(value));
        }
        replay::ItchEvent event;
        if (!replay::decode_itch(bytes, event))
          throw std::runtime_error("unsupported ITCH");
        if ((event.type == 'A' || event.type == 'F') &&
            book->active_orders() >= 4000000)
          throw std::runtime_error("Native book order capacity");
        book->apply(event);
        reference.apply(event);
        if (event.type == 'S')
          session = event.state;
        if (event.book_event())
          ++events;
        if (events % 1000 == 0)
          reference.compare(*book);
        const auto bid = book->best_bid(event.locate),
                   ask = book->best_ask(event.locate);
        int signal{};
        PriceTicks price{};
        Quantity quantity{};
        const auto *symbol = book->symbol(event.locate);
        if (event.book_event() && session == 'Q' && symbol &&
            symbol->trading_state == 'T') {
          FixedL2Book view;
          if (!view.replace(
                  book->snapshot(event.locate, event.timestamp, event.locate)))
            throw std::runtime_error("view");
          const auto decision = ImbalanceStrategy{}.evaluate(view);
          signal = decision.signal == Signal::buy    ? 1
                   : decision.signal == Signal::sell ? -1
                                                     : 0;
          price = decision.limit_price_ticks;
          quantity = decision.quantity;
        }
        std::cout << "{\"bid\":" << bid.value_or(0)
                  << ",\"ask\":" << ask.value_or(0)
                  << ",\"active\":" << book->active_orders()
                  << ",\"events\":" << events << ",\"signal\":" << signal
                  << ",\"price\":" << price << ",\"quantity\":" << quantity
                  << "}\n";
      } else if (op == 'V') {
        reference.compare(*book);
        book->verify_invariants();
        std::cout << "{\"reference\":true,\"events\":" << events << "}\n";
      } else {
        if (std::string_view(line.data()).find('-') != std::string_view::npos)
          throw std::runtime_error("negative native field");
        std::uint64_t id{};
        input >> id;
        bool accepted{};
        if (op == 'C')
          accepted = venue.cancel(id);
        else if (op == 'N' || op == 'R') {
          std::uint64_t replacement = id;
          char side{}, kind{};
          PriceTicks price{};
          Quantity quantity{};
          InstrumentId instrument{};
          if (op == 'R')
            input >> replacement;
          input >> side >> kind >> price >> quantity >> instrument;
          if (!input || !id || !replacement || (side != 'B' && side != 'S') ||
              (kind != 'L' && kind != 'M'))
            throw std::runtime_error("venue fields");
          const sim::VenueOrder request{replacement,
                                        instrument,
                                        side == 'B' ? Side::buy : Side::sell,
                                        kind == 'L' ? sim::VenueKind::limit
                                                    : sim::VenueKind::market,
                                        price,
                                        quantity};
          accepted =
              op == 'R' ? venue.replace(id, request) : venue.submit(request);
        } else
          throw std::runtime_error("unknown native operation");
        if (!input)
          throw std::runtime_error("native input");
        input >> std::ws;
        if (!input.eof())
          throw std::runtime_error("trailing native input");
        std::cout << "{\"accepted\":" << (accepted ? "true" : "false")
                  << ",\"active\":" << venue.active() << ",\"reports\":[";
        sim::VenueReport report;
        bool comma{};
        while (venue.pop(report)) {
          if (comma)
            std::cout << ',';
          comma = true;
          std::cout << "{\"kind\":" << static_cast<int>(report.kind)
                    << ",\"id\":" << report.id
                    << ",\"contra\":" << report.contra
                    << ",\"quantity\":" << report.quantity
                    << ",\"price\":" << report.price << '}';
        }
        std::cout << "]}\n";
      }
      std::cout.flush();
    } catch (const std::exception &error) {
      std::cerr << "Native simulation halted: " << error.what() << '\n';
      return 1;
    }
  }
  if (!std::cin.eof()) {
    std::cerr << "Native command capacity exceeded\n";
    return 1;
  }
}
