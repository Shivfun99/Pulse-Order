#pragma once

#include <array>
#include <fstream>
#include <memory>
#include <span>
#include <string>
#include <time.h>

#include "pulsebook/replay/itch_reader.hpp"
#include "pulsebook/replay/trading_pipeline.hpp"

namespace pulsebook::xdp {
inline std::uint64_t monotonic_ns() {
  timespec timestamp{};
  if (clock_gettime(CLOCK_MONOTONIC, &timestamp)) {
    throw std::runtime_error("CLOCK_MONOTONIC failed");
  }
  return static_cast<std::uint64_t>(timestamp.tv_sec) * 1000000000ULL +
         timestamp.tv_nsec;
}
struct PacketStageTrace {
  std::array<std::uint64_t, 5> *marks;
  void mark(replay::PipelineStage stage) const {
    (*marks)[static_cast<unsigned>(stage)] = monotonic_ns();
  }
};
struct EnginePacketResult {
  replay::PipelineResult decision;
  std::uint64_t decoded{}, book{}, strategy{}, ready{};
  bool duplicate{}, gap{};
};

// The source and receiver use the same historical prefix to bootstrap before
// attachment. Only subsequent sampled messages are processed through AF_XDP.
// Duplicate transport requests replay a cached response, never a second order.
class ItchPacketEngine {
public:
  ItchPacketEngine()
      : pipeline_(std::make_unique<replay::TradingPipeline>()) {}
  void bootstrap(const std::string &path, const std::string &symbol,
                 const std::uint64_t records) {
    std::ifstream stream(path, std::ios::binary);
    if (!stream)
      throw std::runtime_error("Cannot open bootstrap recording");
    replay::ItchReader reader(stream);
    std::span<const std::byte> raw;
    replay::ItchEvent event;
    while (reader.records() < records && reader.next(raw)) {
      if (!replay::decode_itch(raw, event))
        throw std::runtime_error("Unsupported bootstrap event");
      if (event.type == 'R' && replay::stock_name(event.stock) == symbol)
        locate_ = event.locate;
      if (event.type == 'S' || (locate_ && event.locate == locate_)) {
        const auto result = pipeline_->process(event);
        pipeline_->synthetic_fill(result);
      }
    }
    if (reader.records() != records || !locate_)
      throw std::runtime_error("Incomplete bootstrap state");
    pipeline_->book.verify_invariants();
  }
  // Unit tests can seed explicit directory/session/action events without I/O.
  void seed(const replay::ItchEvent &event) {
    if (event.type == 'R')
      locate_ = event.locate;
    const auto result = pipeline_->process(event);
    pipeline_->synthetic_fill(result);
  }
  EnginePacketResult process(const std::uint32_t sequence,
                             const std::span<const std::byte> raw,
                             const std::uint64_t start) {
    if (sequence >= 1000) {
      EnginePacketResult result;
      result.gap = true;
      return result;
    }
    if (sequence + 1 == expected_ && have_last_) {
      if (raw.size() != last_length_ ||
          !std::equal(raw.begin(), raw.end(), last_raw_.begin()))
        throw std::runtime_error("Duplicate sequence changed payload");
      auto result = last_;
      result.duplicate = true;
      return result;
    }
    if (sequence != expected_) {
      EnginePacketResult result;
      result.gap = true;
      return result;
    }
    replay::ItchEvent event;
    if (!replay::decode_itch(raw, event) ||
        (event.type != 'S' && event.locate != locate_))
      throw std::runtime_error("Invalid integrated ITCH payload");
    EnginePacketResult result;
    result.decoded = monotonic_ns() - start;
    std::array<std::uint64_t, 5> marks{};
    result.decision = pipeline_->process(event, PacketStageTrace{&marks});
    result.book = marks[0] - start;
    result.strategy = (marks[2] ? marks[2] : marks[0]) - start;
    result.ready = monotonic_ns() - start;
    std::copy(raw.begin(), raw.end(), last_raw_.begin());
    last_length_ = raw.size();
    last_ = result;
    have_last_ = true;
    ++expected_;
    ++processed_;
    orders_ += result.decision.order;
    return result;
  }
  void complete(const EnginePacketResult &result) {
    if (!result.duplicate && !result.gap)
      pipeline_->synthetic_fill(result.decision);
  }
  std::uint64_t processed() const noexcept { return processed_; }
  std::uint64_t orders() const noexcept { return orders_; }

private:
  std::unique_ptr<replay::TradingPipeline> pipeline_;
  EnginePacketResult last_{};
  std::uint32_t expected_{};
  std::uint16_t locate_{};
  bool have_last_{};
  std::uint64_t processed_{}, orders_{};
  std::array<std::byte, 50> last_raw_{};
  std::size_t last_length_{};
};
} // namespace pulsebook::xdp
