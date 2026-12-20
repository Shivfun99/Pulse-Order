#include <algorithm>
#include <array>
#include <cerrno>
#include <charconv>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include <bpf/bpf.h>
#include <bpf/libbpf.h>
#include <linux/if_link.h>
#include <linux/if_xdp.h>
#include <net/if.h>
#include <poll.h>
#include <sched.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <unistd.h>
#include <xdp/xsk.h>

#include "pulsebook/bench/latency_recorder.hpp"
#include "pulsebook/xdp/itch_packet_engine.hpp"
#include "pulsebook/xdp/probe_filter.h"

namespace {
using Clock = std::chrono::steady_clock;
volatile std::sig_atomic_t interrupted{};
void stop(int) { interrupted = 1; }

void check(const int status, const char *operation) {
  if (status < 0) {
    throw std::runtime_error(std::string(operation) + ": " +
                             std::strerror(-status));
  }
}

void mac(const std::string_view text, unsigned char *output) {
  if (text.size() != 17) {
    throw std::invalid_argument("Invalid MAC address");
  }
  for (std::size_t i = 0; i < 6; ++i) {
    unsigned value{};
    const auto *first = text.data() + 3 * i;
    const auto [end, error] = std::from_chars(first, first + 2, value, 16);
    if (error != std::errc{} || end != first + 2 ||
        (i < 5 && first[2] != ':')) {
      throw std::invalid_argument("Invalid MAC address");
    }
    output[i] = static_cast<unsigned char>(value);
  }
}

struct Options {
  std::string iface, peer, token, object, report;
  bool latency{};
  bool nasdaq{};
  bool engine{};
  std::string dataset, symbol{"AAPL"};
  std::uint64_t bootstrap_records{};
  int cpu{-1};
};

Options parse(const int argc, char **argv) {
  Options options;
  for (int i = 1; i < argc; ++i) {
    const std::string_view flag(argv[i]);
    if (flag == "--latency") {
      options.latency = true;
      continue;
    }
    if (flag == "--nasdaq") {
      options.nasdaq = true;
      continue;
    }
    if (flag == "--engine") {
      options.engine = options.nasdaq = options.latency = true;
      continue;
    }
    if (++i == argc) {
      throw std::invalid_argument("Missing argument value");
    }
    if (flag == "--iface") {
      options.iface = argv[i];
    } else if (flag == "--peer") {
      options.peer = argv[i];
    } else if (flag == "--token") {
      options.token = argv[i];
    } else if (flag == "--bpf") {
      options.object = argv[i];
    } else if (flag == "--report") {
      options.report = argv[i];
    } else if (flag == "--dataset") {
      options.dataset = argv[i];
    } else if (flag == "--symbol") {
      options.symbol = argv[i];
    } else if (flag == "--bootstrap-records") {
      options.bootstrap_records = std::stoull(argv[i]);
    } else if (flag == "--cpu") {
      options.cpu = std::stoi(argv[i]);
    } else {
      throw std::invalid_argument("Unknown argument: " + std::string(flag));
    }
  }
  if (options.engine && (options.dataset.empty() || !options.bootstrap_records))
    throw std::invalid_argument(
        "Engine mode requires --dataset and --bootstrap-records");
  if (options.iface.empty() || options.iface.size() >= IFNAMSIZ ||
      options.iface.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMN"
                                      "OPQRSTUVWXYZ0123456789_.-") !=
          std::string::npos ||
      options.token.size() != 32 ||
      options.token.find_first_not_of("0123456789abcdef") !=
          std::string::npos ||
      options.peer.empty() || options.object.empty() ||
      options.report.empty()) {
    throw std::invalid_argument("Required: --iface IFACE --peer MAC --token "
                                "32_HEX --bpf FILE --report FILE");
  }
  return options;
}

std::string json_string(const std::string_view text) {
  std::string output = "\"";
  for (const auto ch : text) {
    switch (ch) {
    case '\\':
      output += "\\\\";
      break;
    case '"':
      output += "\\\"";
      break;
    case '\n':
      output += "\\n";
      break;
    case '\r':
      output += "\\r";
      break;
    case '\t':
      output += "\\t";
      break;
    default:
      output += static_cast<unsigned char>(ch) < 32 ? '?' : ch;
    }
  }
  return output + '"';
}

void write_latency(std::ostream &output,
                   const std::vector<std::uint64_t> &samples) {
  pulsebook::bench::LatencyRecorder recorder(samples.size(), 1'000'000'000);
  for (const auto value : samples) {
    (void)recorder.record_ticks(value);
  }
  const auto summary = recorder.summarize();
  auto sorted = samples;
  std::sort(sorted.begin(), sorted.end());
  double variance{};
  for (const auto value : samples) {
    const double delta = value - summary.mean_ns;
    variance += delta * delta;
  }
  output << "{\"samples\": " << summary.samples
         << ", \"minimum_ns\": " << (sorted.empty() ? 0 : sorted.front())
         << ", \"mean_ns\": " << summary.mean_ns
         << ", \"p50_ns\": " << summary.p50_ns << ", \"p90_ns\": "
         << (sorted.empty() ? 0
                            : sorted[static_cast<std::size_t>(
                                         std::ceil(0.9 * sorted.size())) -
                                     1])
         << ", \"p95_ns\": " << summary.p95_ns
         << ", \"p99_ns\": " << summary.p99_ns
         << ", \"p999_ns\": null, \"p9999_ns\": null, \"stddev_ns\": "
         << (samples.empty() ? 0 : std::sqrt(variance / samples.size()))
         << ", \"maximum_ns\": " << summary.maximum_ns << ", \"raw_ns\": [";
  for (std::size_t i = 0; i < samples.size(); ++i) {
    if (i) {
      output << ", ";
    }
    output << samples[i];
  }
  output << "]}";
}

class Probe {
public:
  ~Probe() { (void)cleanup(); }
  Probe() = default;
  Probe(const Probe &) = delete;
  Probe &operator=(const Probe &) = delete;

  void initialize(const Options &options) {
    if (geteuid() != 0) {
      throw std::runtime_error(
          "Run this bounded probe with sudo in your terminal");
    }
    if (options.cpu >= 0) {
      if (options.cpu >= CPU_SETSIZE)
        throw std::invalid_argument("CPU out of range");
      cpu_set_t mask;
      CPU_ZERO(&mask);
      CPU_SET(options.cpu, &mask);
      if (sched_setaffinity(0, sizeof(mask), &mask))
        check(-errno, "pin AF_XDP engine CPU");
    }
    latency_ = options.latency;
    if (options.engine) {
      engine_ = std::make_unique<pulsebook::xdp::ItchPacketEngine>();
      engine_->bootstrap(options.dataset, options.symbol,
                         options.bootstrap_records);
      for (auto *samples :
           {&engine_decode_ns, &engine_book_ns, &engine_strategy_ns,
            &engine_ready_ns, &engine_order_tx_ns, &engine_no_order_tx_ns,
            &engine_handoff_ns})
        samples->reserve(1000);
      engine_timer_ns.reserve(1000);
      for (unsigned i = 0; i < 1000; ++i) {
        const auto start = pulsebook::xdp::monotonic_ns();
        const auto end = pulsebook::xdp::monotonic_ns();
        engine_timer_ns.push_back(end - start);
      }
    }
    if (latency_) {
      echo_ns.reserve(1000);
      overhead_ns.reserve(1000);
      for (unsigned i = 0; i < 1000; ++i) {
        const auto start = Clock::now();
        const auto end = Clock::now();
        overhead_ns.push_back(
            std::chrono::duration_cast<std::chrono::nanoseconds>(end - start)
                .count());
      }
    }
    ifindex_ = if_nametoindex(options.iface.c_str());
    if (ifindex_ == 0) {
      throw std::runtime_error("Interface not found");
    }
    bpf_xdp_query_opts before{};
    before.sz = sizeof(before);
    check(bpf_xdp_query(ifindex_, 0, &before), "query existing XDP programs");
    if (before.prog_id || before.skb_prog_id || before.drv_prog_id ||
        before.hw_prog_id) {
      throw std::runtime_error(
          "Existing XDP program found; refusing to replace it");
    }
    rlimit limits{};
    if (getrlimit(RLIMIT_MEMLOCK, &limits) != 0) {
      check(-errno, "read memlock limit");
    }
    constexpr rlim_t locked = 16 * 1024 * 1024;
    limits.rlim_cur = std::max(limits.rlim_cur, locked);
    limits.rlim_max = std::max(limits.rlim_max, limits.rlim_cur);
    if (setrlimit(RLIMIT_MEMLOCK, &limits) != 0) {
      check(-errno, "set process memlock limit");
    }

    std::ifstream address("/sys/class/net/" + options.iface + "/address");
    std::string own;
    if (!(address >> own)) {
      throw std::runtime_error("Cannot read interface MAC");
    }
    mac(own, config_.own);
    mac(options.peer, config_.peer);
    std::copy(options.token.begin(), options.token.end(), config_.token);
    config_.frame_bytes = options.engine ? 192 : options.nasdaq ? 128 : 60;

    object_ = bpf_object__open_file(options.object.c_str(), nullptr);
    const auto open_error = libbpf_get_error(object_);
    if (open_error) {
      object_ = nullptr;
      check(static_cast<int>(open_error), "open BPF object");
    }
    check(bpf_object__load(object_), "load BPF filter");
    auto *program =
        bpf_object__find_program_by_name(object_, "pulsebook_probe");
    if (program == nullptr) {
      throw std::runtime_error("Filter program missing");
    }
    program_fd_ = bpf_program__fd(program);
    const int config_fd =
        bpf_object__find_map_fd_by_name(object_, "probe_config");
    sockets_fd_ = bpf_object__find_map_fd_by_name(object_, "probe_sockets");
    stats_fd_ = bpf_object__find_map_fd_by_name(object_, "probe_stats");
    if (config_fd < 0 || sockets_fd_ < 0 || stats_fd_ < 0) {
      throw std::runtime_error("Filter maps missing");
    }
    const std::uint32_t zero{};
    check(bpf_map_update_elem(config_fd, &zero, &config_, BPF_ANY),
          "configure selective filter");
    selftest(); // Kernel executes the real filter before anything is attached.

    memory_ = mmap(nullptr, memory_bytes, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (memory_ == MAP_FAILED) {
      check(-errno, "allocate UMEM");
    }
    const xsk_umem_config umem_config{frame_count, frame_count, frame_size, 0,
                                      0};
    check(xsk_umem__create(&umem_, memory_, memory_bytes, &fill_, &completion_,
                           &umem_config),
          "create UMEM");
    xsk_socket_config socket_config{};
    socket_config.rx_size = socket_config.tx_size = frame_count;
    socket_config.libxdp_flags = XSK_LIBXDP_FLAGS__INHIBIT_PROG_LOAD;
    socket_config.xdp_flags = XDP_FLAGS_SKB_MODE;
    socket_config.bind_flags = XDP_COPY;
    check(xsk_socket__create(&socket_, options.iface.c_str(), 0, umem_, &rx_,
                             &tx_, &socket_config),
          "create copy-mode AF_XDP socket");
    xdp_options actual{};
    socklen_t length = sizeof(actual);
    if (getsockopt(xsk_socket__fd(socket_), SOL_XDP, XDP_OPTIONS, &actual,
                   &length) != 0) {
      check(-errno, "query actual AF_XDP mode");
    }
    if (actual.flags & XDP_OPTIONS_ZEROCOPY) {
      throw std::runtime_error("Expected forced copy mode");
    }
    copy_verified = true;
    std::uint32_t index{};
    if (xsk_ring_prod__reserve(&fill_, frame_count, &index) != frame_count) {
      throw std::runtime_error("Fill ring initialization failed");
    }
    for (std::uint32_t i = 0; i < frame_count; ++i) {
      *xsk_ring_prod__fill_addr(&fill_, index + i) = i * frame_size;
    }
    xsk_ring_prod__submit(&fill_, frame_count);
    const std::uint32_t fd = xsk_socket__fd(socket_);
    check(bpf_map_update_elem(sockets_fd_, &zero, &fd, BPF_ANY),
          "populate XSK map");

    bpf_link_create_opts attachment{};
    attachment.sz = sizeof(attachment);
    attachment.flags = XDP_FLAGS_SKB_MODE;
    link_ = bpf_link_create(program_fd_, ifindex_, BPF_XDP, &attachment);
    check(link_, "attach generic XDP through an unpinned BPF link");
    bpf_prog_info info{};
    std::uint32_t info_size = sizeof(info);
    check(bpf_prog_get_info_by_fd(program_fd_, &info, &info_size),
          "program identity");
    program_id = info.id;
    bpf_xdp_query_opts after{};
    after.sz = sizeof(after);
    check(bpf_xdp_query(ifindex_, 0, &after), "verify attachment mode");
    if (after.skb_prog_id != program_id || after.drv_prog_id ||
        after.hw_prog_id) {
      throw std::runtime_error("Generic attachment mode could not be verified");
    }
    generic_verified = true;
    std::printf("Mode: XDP_SKB + XDP_COPY; zero-copy=false\nProgram ID: %u\n"
                "Kernel filter self-tests passed; normal traffic uses "
                "XDP_PASS.\nREADY\n",
                program_id);
    std::fflush(stdout);
  }

  void loop() {
    const auto loop_begin = Clock::now();
    rusage cpu_begin{};
    getrusage(RUSAGE_SELF, &cpu_begin);
    const auto deadline =
        Clock::now() + std::chrono::seconds(engine_ ? 60 : 20);
    while (!interrupted && Clock::now() < deadline) {
      completions();
      refill();
      kick();
      std::uint32_t index{};
      const auto count = xsk_ring_cons__peek(&rx_, 32, &index);
      peak_rx_occupancy =
          std::max(peak_rx_occupancy,
                   static_cast<std::uint32_t>(
                       __atomic_load_n(rx_.producer, __ATOMIC_ACQUIRE) -
                       __atomic_load_n(rx_.consumer, __ATOMIC_ACQUIRE)));
      if (count == 0) {
        pollfd descriptor{xsk_socket__fd(socket_), POLLIN, 0};
        if (poll(&descriptor, 1, 10) < 0 && errno != EINTR) {
          check(-errno, "poll AF_XDP");
        }
        continue;
      }
      for (std::uint32_t i = 0; i < count; ++i) {
        const auto start = latency_ ? Clock::now() : Clock::time_point{};
        const auto engine_start = engine_ ? pulsebook::xdp::monotonic_ns() : 0;
        const auto descriptor = *xsk_ring_cons__rx_desc(&rx_, index + i);
        ++received;
        if (descriptor.addr >= memory_bytes || descriptor.len > frame_size ||
            descriptor.addr + descriptor.len > memory_bytes ||
            descriptor.addr % frame_size + descriptor.len > frame_size) {
          throw std::runtime_error("Invalid UMEM RX address/length");
        }
        auto *data = static_cast<unsigned char *>(memory_) + descriptor.addr;
        if (descriptor.len == config_.frame_bytes &&
            pb_probe_matches(data, data + descriptor.len, &config_)) {
          ++matched;
          const auto sequence = (static_cast<std::uint32_t>(data[54]) << 24) |
                                (static_cast<std::uint32_t>(data[55]) << 16) |
                                (static_cast<std::uint32_t>(data[56]) << 8) |
                                data[57];
          pulsebook::xdp::EnginePacketResult engine_result;
          bool unique = true;
          std::uint64_t handoff{};
          if (engine_) {
            auto frame = std::span<std::byte>(
                reinterpret_cast<std::byte *>(data), descriptor.len);
            const auto size = pulsebook::wire::load_be16(frame, 58);
            const auto kernel_stamp = pulsebook::wire::load_be64(frame, 176);
            if (size < 11 || size > 50 || !kernel_stamp ||
                kernel_stamp > engine_start)
              throw std::runtime_error(
                  "Invalid ITCH payload or kernel clock stamp");
            engine_result = engine_->process(
                sequence, std::span<const std::byte>(frame).subspan(60, size),
                engine_start);
            handoff = engine_start - kernel_stamp;
            unique = !engine_result.duplicate;
            engine_duplicates += engine_result.duplicate;
            engine_gaps += engine_result.gap;
            std::fill(frame.begin() + 58, frame.end(), std::byte{});
            pulsebook::wire::store_be16(frame, 58, 132);
            frame[60] = std::byte{'P'};
            frame[61] = std::byte{'B'};
            frame[62] = std::byte{'T'};
            frame[63] = std::byte{'E'};
            frame[64] =
                static_cast<std::byte>(engine_result.gap                   ? 4
                                       : engine_result.decision.order      ? 1
                                       : engine_result.decision.rejected   ? 2
                                       : engine_result.decision.suppressed ? 3
                                                                           : 0);
            pulsebook::wire::store_be16(frame, 66,
                                        engine_result.decision.order ? 48 : 0);
            pulsebook::wire::store_be64(frame, 68, engine_result.decoded);
            pulsebook::wire::store_be64(frame, 76, engine_result.book);
            pulsebook::wire::store_be64(frame, 84, engine_result.strategy);
            pulsebook::wire::store_be64(frame, 92, engine_result.ready);
            pulsebook::wire::store_be64(frame, 100, peak_rx_occupancy);
            if (engine_result.decision.order)
              std::copy(engine_result.decision.encoded.begin(),
                        engine_result.decision.encoded.end(),
                        frame.begin() + 108);
            pulsebook::wire::store_be64(frame, 156, engine_gaps);
            pulsebook::wire::store_be64(frame, 176, kernel_stamp);
          }
          std::swap_ranges(data, data + 6, data + 6);
          std::uint32_t slot{};
          if (xsk_ring_prod__reserve(&tx_, 1, &slot) == 1) {
            auto *output = xsk_ring_prod__tx_desc(&tx_, slot);
            output->addr = descriptor.addr;
            output->len = descriptor.len;
            output->options = 0;
            xsk_ring_prod__submit(&tx_, 1);
            const auto engine_tx_end =
                engine_ ? pulsebook::xdp::monotonic_ns() : 0;
            const auto end = latency_ ? Clock::now() : Clock::time_point{};
            peak_tx_occupancy =
                std::max(peak_tx_occupancy,
                         static_cast<std::uint32_t>(
                             __atomic_load_n(tx_.producer, __ATOMIC_ACQUIRE) -
                             __atomic_load_n(tx_.consumer, __ATOMIC_ACQUIRE)));
            if (engine_ && unique && !engine_result.gap && sequence >= 100) {
              engine_decode_ns.push_back(engine_result.decoded);
              engine_book_ns.push_back(engine_result.book);
              engine_strategy_ns.push_back(engine_result.strategy);
              engine_ready_ns.push_back(engine_result.ready);
              engine_handoff_ns.push_back(handoff);
              const auto elapsed = engine_tx_end - engine_start;
              (engine_result.decision.order ? engine_order_tx_ns
                                            : engine_no_order_tx_ns)
                  .push_back(elapsed);
            }
            if (engine_)
              engine_->complete(engine_result);
            if (latency_ && unique) {
              if (sequence < 100) {
                ++warmup_received;
              } else if (echo_ns.size() < 1000) {
                echo_ns.push_back(
                    std::chrono::duration_cast<std::chrono::nanoseconds>(end -
                                                                         start)
                        .count());
              } else {
                ++timing_dropped;
              }
            }
            ++submitted;
            continue;
          }
          ++tx_full;
        } else {
          ++unexpected;
        }
        recycle(descriptor.addr);
      }
      xsk_ring_cons__release(&rx_, count);
    }
    const auto drain_until = Clock::now() + std::chrono::milliseconds(500);
    while (completed < submitted && Clock::now() < drain_until) {
      kick();
      completions();
    }
    for (std::uint32_t key = 0; key < stats.size(); ++key) {
      check(bpf_map_lookup_elem(stats_fd_, &key, &stats[key]),
            "read filter statistics");
    }
    socklen_t stats_size = sizeof(socket_statistics);
    if (getsockopt(xsk_socket__fd(socket_), SOL_XDP, XDP_STATISTICS,
                   &socket_statistics, &stats_size))
      check(-errno, "read AF_XDP socket drop counters");
    if (engine_) {
      engine_processed = engine_->processed();
      engine_orders = engine_->orders();
    }
    loop_wall_seconds =
        std::chrono::duration<double>(Clock::now() - loop_begin).count();
    rusage cpu_end{};
    getrusage(RUSAGE_SELF, &cpu_end);
    peak_rss_kib = cpu_end.ru_maxrss;
    loop_cpu_seconds =
        cpu_end.ru_utime.tv_sec - cpu_begin.ru_utime.tv_sec +
        (cpu_end.ru_utime.tv_usec - cpu_begin.ru_utime.tv_usec) / 1e6 +
        cpu_end.ru_stime.tv_sec - cpu_begin.ru_stime.tv_sec +
        (cpu_end.ru_stime.tv_usec - cpu_begin.ru_stime.tv_usec) / 1e6;
  }

  bool cleanup() noexcept {
    bool success = true;
    if (link_ >= 0) {
      if (bpf_link_detach(link_) < 0) {
        success = false;
      }
      close(link_); // The kernel also detaches on last-FD close, including
                    // SIGKILL.
      link_ = -1;
    }
    if (sockets_fd_ >= 0 && socket_ != nullptr) {
      const std::uint32_t zero{};
      (void)bpf_map_delete_elem(sockets_fd_, &zero);
    }
    if (socket_ != nullptr) {
      xsk_socket__delete(socket_);
      socket_ = nullptr;
    }
    if (umem_ != nullptr) {
      if (xsk_umem__delete(umem_) != 0) {
        success = false;
      }
      umem_ = nullptr;
    }
    if (object_ != nullptr) {
      bpf_object__close(object_);
      object_ = nullptr;
    }
    sockets_fd_ = -1;
    if (memory_ != MAP_FAILED) {
      munmap(memory_, memory_bytes);
      memory_ = MAP_FAILED;
    }
    return success;
  }

  std::uint64_t received{}, matched{}, submitted{}, completed{}, unexpected{},
      tx_full{};
  std::uint32_t program_id{}, selftests{};
  bool copy_verified{}, generic_verified{};
  std::array<std::uint64_t, 3> stats{};
  std::vector<std::uint64_t> echo_ns, overhead_ns;
  std::uint64_t warmup_received{}, timing_dropped{};
  std::vector<std::uint64_t> engine_decode_ns, engine_book_ns,
      engine_strategy_ns, engine_ready_ns, engine_order_tx_ns,
      engine_no_order_tx_ns, engine_handoff_ns;
  std::vector<std::uint64_t> engine_timer_ns;
  std::uint64_t engine_duplicates{}, engine_gaps{}, engine_processed{},
      engine_orders{};
  std::uint32_t peak_rx_occupancy{}, peak_tx_occupancy{};
  xdp_statistics socket_statistics{};
  double loop_wall_seconds{}, loop_cpu_seconds{};
  long peak_rss_kib{};

private:
  void selftest() {
    std::array<unsigned char, 196> packet{};
    std::copy_n(config_.own, 6, packet.begin());
    std::copy_n(config_.peer, 6, packet.begin() + 6);
    packet[12] = 0x88;
    packet[13] = 0xb6;
    constexpr std::string_view marker = "PBNICv1:";
    std::copy(marker.begin(), marker.end(), packet.begin() + 14);
    std::copy_n(config_.token, 32, packet.begin() + 22);
    const auto exercise = [&](const std::uint32_t size, const bool match) {
      const std::uint32_t key = 1;
      std::uint64_t before{}, after{};
      check(bpf_map_lookup_elem(stats_fd_, &key, &before),
            "read self-test counter");
      bpf_test_run_opts test{};
      test.sz = sizeof(test);
      test.data_in = packet.data();
      test.data_size_in = size;
      check(bpf_prog_test_run_opts(program_fd_, &test),
            "execute filter self-test");
      check(bpf_map_lookup_elem(stats_fd_, &key, &after),
            "read self-test result");
      if (test.retval != XDP_PASS ||
          after - before != static_cast<unsigned>(match)) {
        throw std::runtime_error("Filter self-test failed before attachment");
      }
      ++selftests;
    };
    exercise(config_.frame_bytes,
             true); // Empty socket map must fall back to PASS.
    for (const auto offset : {0, 6, 12, 14, 22, 53}) {
      packet[offset] ^= 1;
      exercise(config_.frame_bytes, false);
      packet[offset] ^= 1;
    }
    for (const auto size : {14U, 22U, 54U, config_.frame_bytes - 1,
                            config_.frame_bytes + 1, config_.frame_bytes + 4}) {
      exercise(size, false);
    }
    const std::uint64_t zero{};
    for (std::uint32_t key = 0; key < 3; ++key) {
      check(bpf_map_update_elem(stats_fd_, &key, &zero, BPF_ANY),
            "reset filter statistics");
    }
  }

  void recycle(const std::uint64_t address) {
    if (free_count_ == free_.size()) {
      throw std::runtime_error("UMEM free queue overflow");
    }
    free_[free_count_++] =
        address & ~(static_cast<std::uint64_t>(frame_size) - 1);
  }
  void refill() {
    std::uint32_t index{};
    if (free_count_ &&
        xsk_ring_prod__reserve(&fill_, free_count_, &index) == free_count_) {
      for (std::uint32_t i = 0; i < free_count_; ++i) {
        *xsk_ring_prod__fill_addr(&fill_, index + i) = free_[i];
      }
      xsk_ring_prod__submit(&fill_, free_count_);
      free_count_ = 0;
    }
  }
  void completions() {
    std::uint32_t index{};
    const auto count = xsk_ring_cons__peek(&completion_, frame_count, &index);
    for (std::uint32_t i = 0; i < count; ++i) {
      recycle(*xsk_ring_cons__comp_addr(&completion_, index + i));
    }
    xsk_ring_cons__release(&completion_, count);
    completed += count;
  }
  void kick() {
    if (completed < submitted &&
        sendto(xsk_socket__fd(socket_), nullptr, 0, MSG_DONTWAIT, nullptr, 0) <
            0 &&
        errno != EAGAIN && errno != EBUSY && errno != ENOBUFS &&
        errno != EINTR) {
      check(-errno, "wake TX");
    }
  }

  static constexpr std::uint32_t frame_count = 256, frame_size = 4096;
  static constexpr std::size_t memory_bytes = frame_count * frame_size;
  pb_probe_config config_{};
  bpf_object *object_{};
  xsk_umem *umem_{};
  xsk_socket *socket_{};
  xsk_ring_prod fill_{}, tx_{};
  xsk_ring_cons completion_{}, rx_{};
  void *memory_{MAP_FAILED};
  int link_{-1}, sockets_fd_{-1}, stats_fd_{-1}, program_fd_{-1};
  unsigned ifindex_{};
  bool latency_{};
  std::unique_ptr<pulsebook::xdp::ItchPacketEngine> engine_;
  std::array<std::uint64_t, frame_count> free_{};
  std::uint32_t free_count_{};
};
} // namespace

int main(int argc, char **argv) {
  if (argc == 2 && std::string_view(argv[1]) == "--help") {
    std::cout
        << "Usage: pulsebook_afxdp_probe --iface IFACE --peer MAC --token "
           "32_HEX --bpf FILE --report FILE\n"
           "Optional: --latency (software RX descriptor to TX submission "
           "timing).\n"
           "Optional: --nasdaq (128-byte frames carrying historical ITCH "
           "records).\n"
           "Bounded 20-second selective echo probe in XDP_SKB/XDP_COPY mode.\n";
    return 0;
  }
  Probe probe;
  Options options;
  std::string error;
  try {
    options = parse(argc, argv);
    std::signal(SIGINT, stop);
    std::signal(SIGTERM, stop);
    probe.initialize(options);
    probe.loop();
    if (options.engine && (probe.engine_gaps || probe.engine_processed != 1000))
      throw std::runtime_error("Integrated engine sequence coverage failed");
    if (!probe.matched || probe.submitted != probe.matched ||
        probe.completed != probe.submitted || probe.unexpected ||
        probe.tx_full) {
      throw std::runtime_error(
          "Probe I/O did not reconcile; inspect counters and router bridging");
    }
  } catch (const std::exception &caught) {
    error = caught.what();
  }
  const bool cleaned = probe.cleanup();
  if (!cleaned) {
    error += "; BPF link/socket cleanup reported an error";
  }
  if (!options.report.empty()) {
    std::ofstream report(options.report);
    if (!report) {
      std::cerr << "Cannot write report\n";
      return 1;
    }
    report << "{\n  \"mode\": \"XDP_SKB\",\n  \"copy_mode\": true,\n  "
              "\"zero_copy\": false,\n"
           << "  \"frame_bytes\": "
           << (options.engine   ? 192
               : options.nasdaq ? 128
                                : 60)
           << ",\n"
           << "  \"workload\": "
           << json_string(options.engine   ? "nasdaq_itch_engine"
                          : options.nasdaq ? "nasdaq_itch_echo"
                                           : "synthetic_echo")
           << ",\n"
           << "  \"copy_mode_verified\": "
           << (probe.copy_verified ? "true" : "false") << ",\n"
           << "  \"generic_mode_verified\": "
           << (probe.generic_verified ? "true" : "false") << ",\n"
           << "  \"program_id\": " << probe.program_id
           << ",\n  \"kernel_filter_selftests\": " << probe.selftests << ",\n"
           << "  \"rx_frames\": " << probe.received
           << ",\n  \"matched_frames\": " << probe.matched << ",\n"
           << "  \"tx_submitted\": " << probe.submitted
           << ",\n  \"tx_completed\": " << probe.completed << ",\n"
           << "  \"unexpected_frames\": " << probe.unexpected
           << ",\n  \"tx_ring_full\": " << probe.tx_full << ",\n"
           << "  \"filter_passed\": " << probe.stats[0]
           << ",\n  \"filter_matched\": " << probe.stats[1] << ",\n"
           << "  \"filter_redirected\": " << probe.stats[2]
           << ",\n  \"cleanup_ok\": " << (cleaned ? "true" : "false")
           << ",\n  \"error\": " << json_string(error) << ",\n  \"latency\": ";
    if (options.latency) {
      report << "{\"clock\": \"std::chrono::steady_clock\", \"unit\": \"ns\", "
             << "\"boundary\": \"before RX descriptor read to after TX ring "
                "submission; excludes kernel RX, polling, queue wait, TX "
                "kick/completion and wire\", "
             << "\"warmup_sequence_limit\": 100, \"warmup_received\": "
             << probe.warmup_received
             << ", \"samples_dropped\": " << probe.timing_dropped
             << ", \"echo_processing\": ";
      write_latency(report, probe.echo_ns);
      report << ", \"timer_overhead\": ";
      write_latency(report, probe.overhead_ns);
      report << '}';
    } else {
      report << "null";
    }
    report << ",\n  \"af_xdp_counters\": {\"rx_dropped\":"
           << probe.socket_statistics.rx_dropped
           << ",\"rx_ring_full\":" << probe.socket_statistics.rx_ring_full
           << ",\"rx_invalid_descs\":"
           << probe.socket_statistics.rx_invalid_descs
           << ",\"tx_invalid_descs\":"
           << probe.socket_statistics.tx_invalid_descs
           << ",\"peak_rx_occupancy\":" << probe.peak_rx_occupancy
           << ",\"peak_tx_occupancy\":" << probe.peak_tx_occupancy
           << ",\"loop_wall_seconds\":" << probe.loop_wall_seconds
           << ",\"cpu_seconds\":" << probe.loop_cpu_seconds
           << ",\"peak_rss_kib\":" << probe.peak_rss_kib
           << ",\"packets_per_second\":"
           << (probe.loop_wall_seconds
                   ? probe.received / probe.loop_wall_seconds
                   : 0)
           << "},\n  \"engine\": ";
    if (options.engine) {
      report << "{\"processed\":" << probe.engine_processed
             << ",\"orders\":" << probe.engine_orders
             << ",\"duplicates\":" << probe.engine_duplicates
             << ",\"gaps\":" << probe.engine_gaps
             << ",\"bootstrap_records\":" << options.bootstrap_records
             << ",\"boundary\":\"RX descriptor observed by userspace, not "
                "hardware arrival; generic-XDP handoff includes "
                "redirect/copy/queue/scheduling\"";
      for (const auto &[name, samples] : std::initializer_list<
               std::pair<const char *, const std::vector<std::uint64_t> *>>{
               {"rx_to_decode", &probe.engine_decode_ns},
               {"rx_to_book", &probe.engine_book_ns},
               {"rx_to_strategy", &probe.engine_strategy_ns},
               {"rx_to_order_ready", &probe.engine_ready_ns},
               {"rx_to_tx_order", &probe.engine_order_tx_ns},
               {"rx_to_tx_no_order", &probe.engine_no_order_tx_ns},
               {"generic_xdp_to_userspace", &probe.engine_handoff_ns},
               {"timer_overhead", &probe.engine_timer_ns}}) {
        report << ",\"" << name << "\":";
        write_latency(report, *samples);
      }
      report << '}';
    } else
      report << "null";
    report << "\n}\n";
  }
  if (!error.empty()) {
    std::cerr << "AF_XDP probe: " << error << '\n';
    return 1;
  }
  std::cout << "AF_XDP echo I/O reconciled. BPF link removed. No trading-path "
               "or wire latency measured.\n";
  return 0;
}
