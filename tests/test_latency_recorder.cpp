#include <cassert>
#include <cmath>
#include <cstdint>

#include "pulsebook/dpdk/dpdk_latency_recorder.hpp"

int main() {
    using pulsebook::dpdk::DpdkLatencyRecorder;

    DpdkLatencyRecorder recorder(1000, 2'000'000'000);
    assert(recorder.summarize().samples == 0);

    // Descending input checks sorting and nearest-rank percentiles.
    for (std::uint64_t cycles = 1000; cycles > 0; --cycles) {
        assert(recorder.record_cycles(cycles));
    }
    assert(!recorder.record_cycles(1001));
    assert(recorder.size() == 1000);

    const auto summary = recorder.summarize();
    assert(summary.samples == 1000);
    assert(std::abs(summary.mean_ns - 250.25) < 0.0001);
    assert(summary.p50_ns == 250.0);
    assert(summary.p95_ns == 475.0);
    assert(summary.p99_ns == 495.0);
    assert(summary.p999_ns == 499.5);
    assert(summary.maximum_ns == 500.0);
    assert(recorder.summarize().p50_ns == summary.p50_ns);

    DpdkLatencyRecorder single(1, 1'000'000'000);
    assert(single.record_cycles(42));
    assert(single.summarize().p999_ns == 42.0);

    DpdkLatencyRecorder zero_capacity(0, 1'000'000'000);
    assert(!zero_capacity.record_cycles(1));
    assert(zero_capacity.summarize().samples == 0);

    DpdkLatencyRecorder no_clock(1, 0);
    assert(no_clock.record_cycles(42));
    assert(no_clock.summarize().mean_ns == 0.0);
}
