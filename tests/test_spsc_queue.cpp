#include "pulsebook/bench/spsc_queue.hpp"
#include <cassert>
#include <thread>
int main() {
  pulsebook::bench::SpscQueue<unsigned, 8> small;
  for (unsigned i = 0; i < 8; ++i) {
    assert(small.push(i));
  }
  assert(!small.push(9));
  unsigned value{};
  for (unsigned i = 0; i < 8; ++i) {
    assert(small.pop(value));
    assert(value == i);
  }
  assert(!small.pop(value));
  pulsebook::bench::SpscQueue<unsigned, 1024> queue;
  std::thread producer([&] {
    for (unsigned i = 0; i < 100000; ++i)
      while (!queue.push(i))
        std::this_thread::yield();
  });
  for (unsigned i = 0; i < 100000; ++i) {
    while (!queue.pop(value))
      std::this_thread::yield();
    assert(value == i);
  }
  producer.join();
  assert(queue.occupancy() == 0);
}
