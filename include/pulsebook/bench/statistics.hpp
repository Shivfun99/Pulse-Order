#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <limits>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace pulsebook::bench {

// Exact streaming moments/extrema; deterministic uniform reservoir quantiles.
// Recording happens after each timed interval. Reservoir replacement avoids
// pretending that an initial capped prefix describes an entire trading day.
class Statistics {
public:
  explicit Statistics(const std::size_t capacity = 131072)
      : reservoir_(capacity) {}
  void record(const std::uint64_t ns) noexcept {
    ++count_;
    minimum_ = std::min(minimum_, ns);
    maximum_ = std::max(maximum_, ns);
    const double delta = static_cast<double>(ns) - mean_;
    mean_ += delta / static_cast<double>(count_);
    m2_ += delta * (static_cast<double>(ns) - mean_);
    if (count_ <= reservoir_.size()) {
      reservoir_[count_ - 1] = ns;
    } else if (!reservoir_.empty()) {
      rng_ ^= rng_ >> 12;
      rng_ ^= rng_ << 25;
      rng_ ^= rng_ >> 27;
      const auto selected = (rng_ * 2685821657736338717ULL) % count_;
      if (selected < reservoir_.size()) {
        reservoir_[selected] = ns;
      }
    }
  }
  [[nodiscard]] std::uint64_t count() const noexcept { return count_; }
  void csv(std::ostream &output, const std::string_view name,
           const unsigned run = 0) const {
    auto sorted = samples();
    std::sort(sorted.begin(), sorted.end());
    output << std::setprecision(12) << run << ',' << name << ',' << count_
           << ',' << sorted.size() << ',' << (count_ ? minimum_ : 0) << ','
           << mean_ << ',';
    for (const double q : {0.5, 0.9, 0.95, 0.99, 0.999, 0.9999}) {
      const auto required = q > 0.999  ? 100000U
                            : q > 0.99 ? 10000U
                            : q > 0.95 ? 1000U
                                       : 1U;
      if (sorted.size() >= required) {
        output
            << sorted[std::max<std::size_t>(1, std::ceil(q * sorted.size())) -
                      1];
      }
      output << ',';
    }
    output << maximum_ << ',' << (count_ ? std::sqrt(m2_ / count_) : 0) << '\n';
  }
  void raw(const std::string &file) const {
    std::ofstream output(file, std::ios::binary);
    const auto retained = samples();
    output.write(reinterpret_cast<const char *>(retained.data()),
                 retained.size() * sizeof(std::uint64_t));
    if (!output) {
      throw std::runtime_error("Cannot write raw statistics");
    }
  }
  static void header(std::ostream &output) {
    output << "run,component,samples,retained,minimum_ns,mean_ns,p50_ns,p90_ns,"
              "p95_ns,p99_ns,p999_ns,p9999_ns,maximum_ns,stddev_ns\n";
  }

private:
  std::vector<std::uint64_t> samples() const {
    return {reservoir_.begin(),
            reservoir_.begin() +
                std::min<std::uint64_t>(count_, reservoir_.size())};
  }
  std::vector<std::uint64_t> reservoir_;
  std::uint64_t count_{}, minimum_{std::numeric_limits<std::uint64_t>::max()},
      maximum_{};
  std::uint64_t rng_{0x12345678abcdefULL};
  double mean_{}, m2_{};
};
} // namespace pulsebook::bench
