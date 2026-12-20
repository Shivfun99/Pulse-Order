#pragma once
#include "pulsebook/replay/itch_decoder.hpp"
#include <algorithm>
#include <cstring>

namespace pulsebook::production {
// Bounded MoldUDP64 A/B arbiter. A gap or a stale/missing channel closes
// admission. Callback delivery is strictly sequenced and never skips a hole.
class NativeFeed {
  struct Slot {
    std::uint64_t sequence{};
    std::array<std::byte, 56> bytes{};
    std::uint8_t size{};
    bool tombstone{};
  };

public:
  enum class State { initializing, live, degraded, recovering, stale, halted };
  explicit NativeFeed(std::array<char, 10> session = {'L', 'O', 'C', 'A', 'L',
                                                      '0', '0', '0', '0', '1'})
      : session_(session) {}
  std::uint64_t next() const { return next_; }
  State state() const { return state_; }
  bool live() const { return state_ == State::live; }
  std::uint64_t gaps() const { return gaps_; }
  void restart() {
    pending_ = {};
    pending_count_ = 0;
    last_ = {};
    seen_ = {};
    highest_ = next_;
    end_ = 0;
    state_ = State::initializing;
  }
  // Called by WAL replay as well as ordinary sequenced delivery. Recent byte
  // identities survive restart through replay, so changed duplicates still
  // halt.
  void replay_record(std::span<const std::byte> raw) {
    if (next_ == UINT64_MAX || raw.size() > 56)
      throw std::runtime_error("native feed cursor bound");
    auto &slot = recent_[next_ % recent_.size()];
    slot = {};
    slot.sequence = next_;
    slot.size = raw.size();
    std::copy(raw.begin(), raw.end(), slot.bytes.begin());
    ++next_;
  }
  State tick(std::uint64_t now) {
    if (state_ == State::halted)
      return state_;
    unsigned fresh{};
    for (unsigned i = 0; i < 2; ++i)
      if (seen_[i] && now >= last_[i] && now - last_[i] <= 1'000'000'000)
        ++fresh;
    if (!fresh)
      state_ = State::stale;
    else if (pending_count_ || next_ < highest_)
      state_ = State::recovering;
    else
      state_ = fresh == 2 ? State::live : State::degraded;
    return state_;
  }
  template <class Apply>
  State receive(unsigned channel, std::span<const std::byte> packet,
                std::uint64_t now, Apply apply) {
    try {
      if (channel > 1 || state_ == State::halted || packet.size() < 20 ||
          packet.size() > 65535 ||
          std::memcmp(packet.data(), session_.data(), 10))
        throw std::runtime_error("native feed session/framing");
      if (seen_[channel] && now < last_[channel])
        throw std::runtime_error("native feed clock regression");
      const auto sequence = wire::load_be64(packet, 10);
      const auto count = wire::load_be16(packet, 18);
      if (!sequence || (count > 64 && count != 65535) ||
          sequence > UINT64_MAX - (count == 65535 ? 0 : count))
        throw std::runtime_error(
            "native feed packet count/sequence bound (64 records)");
      const unsigned messages = count == 65535 ? 0 : count;
      const bool had_pending = pending_count_ != 0;
      std::array<std::span<const std::byte>, 64> parsed{};
      std::size_t offset = 20, additions{};
      for (unsigned i = 0; i < messages; ++i) {
        if (offset + 2 > packet.size())
          throw std::runtime_error("native feed record length");
        const auto length = wire::load_be16(packet, offset);
        offset += 2;
        if (!length || length > 56 || length > packet.size() - offset)
          throw std::runtime_error("native feed record bound");
        parsed[i] = packet.subspan(offset, length);
        offset += length;
        replay::ItchEvent event;
        if (!replay::decode_itch(parsed[i], event))
          throw std::runtime_error("native feed unsupported ITCH");
        const auto seq = sequence + i;
        const Slot *prior = find(seq);
        if (!prior && seq < next_ &&
            recent_[seq % recent_.size()].sequence == seq)
          prior = &recent_[seq % recent_.size()];
        if (prior && (prior->size != length ||
                      !std::equal(parsed[i].begin(), parsed[i].end(),
                                  prior->bytes.begin())))
          throw std::runtime_error("native feed conflicting copies");
        if (seq >= next_ && !prior)
          ++additions;
      }
      if (offset != packet.size())
        throw std::runtime_error("native feed trailing bytes");
      const auto end = count == 65535 ? sequence : end_;
      if (end && sequence + messages > end)
        throw std::runtime_error("native feed data past end");
      // Count what remains AFTER draining a contiguous repair. This permits a
      // full 1024-slot reorder window to accept its missing leading message.
      auto contiguous = next_;
      while (find(contiguous) ||
             (contiguous >= sequence && contiguous - sequence < messages))
        ++contiguous;
      const auto drained = contiguous - next_;
      if (pending_count_ + additions < drained ||
          pending_count_ + additions - drained > pending_.size())
        throw std::runtime_error("native feed reorder capacity");
      end_ = end;
      seen_[channel] = true;
      last_[channel] = now;
      highest_ = std::max(highest_, sequence + messages);
      if (sequence > next_)
        ++gaps_;
      while (next_ < contiguous) {
        const auto current = next_;
        const auto *slot = find(current);
        const auto raw =
            slot ? std::span<const std::byte>(slot->bytes).first(slot->size)
                 : parsed[current - sequence];
        apply(current, raw);
        if (next_ != current + 1)
          throw std::runtime_error(
              "native feed callback did not commit cursor");
        if (slot) {
          auto *value = const_cast<Slot *>(slot);
          value->sequence = 0;
          value->tombstone = true;
          --pending_count_;
        }
      }
      for (unsigned i = 0; i < messages; ++i)
        if (sequence + i >= next_ && !find(sequence + i))
          insert(sequence + i, parsed[i]);
      if (!pending_count_ && had_pending)
        pending_ = {};
      if (end_ && next_ >= end_)
        state_ = State::halted;
      else
        tick(now);
      return state_;
    } catch (...) {
      state_ = State::halted;
      throw;
    }
  }

private:
  const Slot *find(std::uint64_t sequence) const {
    if (!pending_count_)
      return nullptr;
    for (std::size_t j = 0; j < pending_.size(); ++j) {
      const auto &slot = pending_[(sequence + j) % pending_.size()];
      if (slot.sequence == sequence)
        return &slot;
      if (!slot.sequence && !slot.tombstone)
        return nullptr;
    }
    return nullptr;
  }
  void insert(std::uint64_t sequence, std::span<const std::byte> raw) {
    for (std::size_t j = 0; j < pending_.size(); ++j) {
      auto &slot = pending_[(sequence + j) % pending_.size()];
      if (!slot.sequence) {
        slot = {};
        slot.sequence = sequence;
        slot.size = raw.size();
        std::copy(raw.begin(), raw.end(), slot.bytes.begin());
        ++pending_count_;
        return;
      }
    }
    throw std::runtime_error("native feed pending overflow");
  }
  std::array<char, 10> session_;
  std::array<Slot, 1024> pending_{}, recent_{};
  std::array<std::uint64_t, 2> last_{};
  std::array<bool, 2> seen_{};
  std::uint64_t next_{1}, highest_{1}, end_{}, gaps_{};
  std::size_t pending_count_{};
  State state_{State::initializing};
};
} // namespace pulsebook::production
