#include <arpa/inet.h>
#include <array>
#include <atomic>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <poll.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <thread>
#include <unistd.h>

#include "pulsebook/bench/statistics.hpp"
#include "pulsebook/wire/endian.hpp"

int main(int argc, char **argv) {
  using Clock = std::chrono::steady_clock;
  int server = -1, client = -1;
  try {
    if (argc != 3 || std::string_view(argv[1]) != "--output")
      throw std::invalid_argument("Required --output DIR");
    std::filesystem::create_directories(argv[2]);
    server = socket(AF_INET, SOCK_DGRAM, 0);
    client = socket(AF_INET, SOCK_DGRAM, 0);
    if (server < 0 || client < 0)
      throw std::runtime_error("Cannot create localhost UDP sockets");
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (bind(server, reinterpret_cast<sockaddr *>(&address), sizeof(address)))
      throw std::runtime_error("Cannot bind loopback socket");
    socklen_t length = sizeof(address);
    if (getsockname(server, reinterpret_cast<sockaddr *>(&address), &length))
      throw std::runtime_error("Cannot inspect socket");
    if (connect(client, reinterpret_cast<sockaddr *>(&address), length))
      throw std::runtime_error("Cannot connect loopback socket");
    std::atomic<unsigned> failures{};
    std::jthread peer([&](std::stop_token stop) {
      std::array<std::byte, 16> data;
      while (!stop.stop_requested()) {
        pollfd fd{server, POLLIN, 0};
        if (poll(&fd, 1, 20) <= 0)
          continue;
        sockaddr_in source{};
        socklen_t size = sizeof(source);
        const auto n = recvfrom(server, data.data(), data.size(), 0,
                                reinterpret_cast<sockaddr *>(&source), &size);
        if (n != 16 ||
            sendto(server, data.data(), data.size(), 0,
                   reinterpret_cast<sockaddr *>(&source), size) != 16)
          ++failures;
      }
    });
    pulsebook::bench::Statistics rtt, overhead;
    for (unsigned i = 0; i < 10000; ++i) {
      const auto a = Clock::now();
      const auto b = Clock::now();
      overhead.record(
          std::chrono::duration_cast<std::chrono::nanoseconds>(b - a).count());
    }
    std::array<std::byte, 16> frame{}, reply{};
    pulsebook::wire::store_be64(
        frame, 0,
        static_cast<std::uint64_t>(Clock::now().time_since_epoch().count()) ^
            getpid());
    const auto wall_begin = Clock::now();
    for (unsigned i = 0; i < 11000; ++i) {
      pulsebook::wire::store_be64(frame, 8, i);
      const auto start = Clock::now();
      if (send(client, frame.data(), frame.size(), 0) != 16)
        throw std::runtime_error("UDP send failed");
      pollfd fd{client, POLLIN, 0};
      if (poll(&fd, 1, 1000) != 1)
        throw std::runtime_error("UDP round-trip timeout");
      const auto n = recv(client, reply.data(), reply.size(), 0);
      const auto end = Clock::now();
      if (n != 16 || reply != frame)
        throw std::runtime_error("Invalid loopback reply");
      if (i >= 1000)
        rtt.record(
            std::chrono::duration_cast<std::chrono::nanoseconds>(end - start)
                .count());
    }
    peer.request_stop();
    peer.join();
    close(server);
    close(client);
    server = client = -1;
    const std::string output = argv[2];
    std::ofstream csv(output + "/latency.csv");
    pulsebook::bench::Statistics::header(csv);
    rtt.csv(csv, "udp_loopback_rtt");
    overhead.csv(csv, "loopback_timer_overhead");
    rtt.raw(output + "/udp_loopback_rtt.u64");
    overhead.raw(output + "/loopback_timer_overhead.u64");
    std::ofstream counts(output + "/counts.json");
    rusage usage{};
    getrusage(RUSAGE_SELF, &usage);
    counts << "{\"samples\":10000,\"warmup\":1000,\"failures\":"
           << failures.load() << ",\"peak_rss_kib\":" << usage.ru_maxrss
           << ",\"wall_seconds\":"
           << std::chrono::duration<double>(Clock::now() - wall_begin).count()
           << "}\n";
    std::cout << "Validated localhost UDP round trips: 11000, timed: 10000, "
                 "failures: "
              << failures.load() << '\n';
    return failures.load() ? 1 : 0;
  } catch (const std::exception &error) {
    if (server >= 0)
      close(server);
    if (client >= 0)
      close(client);
    std::cerr << error.what() << '\n';
    return 1;
  }
}
