#pragma once
#include <array>
#include <atomic>
#include <cstddef>

namespace pulsebook::bench {
template <class T, std::size_t Capacity> class SpscQueue {
public:
  static_assert(Capacity && (Capacity & (Capacity - 1)) == 0);
  bool push(const T &value) noexcept {
    const auto head = head_.load(std::memory_order_relaxed);
    if (head - tail_.load(std::memory_order_acquire) == Capacity)
      return false;
    storage_[head & (Capacity - 1)] = value;
    head_.store(head + 1, std::memory_order_release);
    return true;
  }
  bool pop(T &value) noexcept {
    const auto tail = tail_.load(std::memory_order_relaxed);
    if (tail == head_.load(std::memory_order_acquire))
      return false;
    value = storage_[tail & (Capacity - 1)];
    tail_.store(tail + 1, std::memory_order_release);
    return true;
  }
  // Consumer-only inspection; the producer cannot overwrite this slot until
  // the consumer advances tail. Used to measure the oldest waiting arrival.
  bool peek(T &value) const noexcept {
    const auto tail = tail_.load(std::memory_order_relaxed);
    if (tail == head_.load(std::memory_order_acquire))
      return false;
    value = storage_[tail & (Capacity - 1)];
    return true;
  }
  std::size_t occupancy() const noexcept {
    const auto tail = tail_.load(std::memory_order_acquire);
    return head_.load(std::memory_order_acquire) - tail;
  }

private:
  std::array<T, Capacity> storage_{};
  alignas(64) std::atomic<std::size_t> head_{};
  alignas(64) std::atomic<std::size_t> tail_{};
};
} // namespace pulsebook::bench
