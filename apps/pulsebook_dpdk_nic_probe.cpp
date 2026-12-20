#include <array>
#include <charconv>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <stdexcept>
#include <string>
#include <string_view>

#include <rte_cycles.h>
#include <rte_dev.h>
#include <rte_eal.h>
#include <rte_errno.h>
#include <rte_ethdev.h>
#include <rte_mbuf.h>

#include "pulsebook/dpdk/nic_probe_frame.hpp"

namespace {
volatile std::sig_atomic_t interrupted{};
void stop(int) { interrupted = 1; }

pulsebook::wire::MacAddress parse_mac(const std::string_view text) {
    pulsebook::wire::MacAddress result{};
    if (text.size() != 17) { throw std::invalid_argument("Expected peer MAC xx:xx:xx:xx:xx:xx"); }
    for (std::size_t i = 0; i < result.size(); ++i) {
        unsigned value{};
        const auto* start = text.data() + i * 3;
        const auto [end, error] = std::from_chars(start, start + 2, value, 16);
        if (error != std::errc{} || end != start + 2 || (i != 5 && start[2] != ':')) {
            throw std::invalid_argument("Invalid peer MAC");
        }
        result[i] = static_cast<std::byte>(value);
    }
    return result;
}

void check(const int status, const char* operation) {
    if (status < 0) { throw std::runtime_error(std::string(operation) + ": " + rte_strerror(-status)); }
}
} // namespace

int main(int argc, char** argv) {
    const int consumed = rte_eal_init(argc, argv);
    if (consumed < 0) { std::fprintf(stderr, "EAL initialization failed\n"); return 1; }
    argc -= consumed;
    argv += consumed;
    rte_mempool* pool{};
    std::uint16_t port{};
    bool configured{}, started{};
    int status = 1;
    try {
        std::string_view token, peer_text;
        for (int i = 1; i < argc; ++i) {
            const std::string_view flag(argv[i]);
            if ((flag != "--token" && flag != "--peer") || ++i == argc) {
                throw std::invalid_argument("Usage: EAL options -- --token 32_HEX_CHARS --peer MAC");
            }
            (flag == "--token" ? token : peer_text) = argv[i];
        }
        if (token.size() != 32 || token.find_first_not_of("0123456789abcdef") != std::string_view::npos) {
            throw std::invalid_argument("Probe token must be 32 lowercase hex characters");
        }
        const auto peer = parse_mac(peer_text);
        if (rte_eth_dev_count_avail() != 1) { throw std::runtime_error("Allow exactly one physical NIC"); }
        std::uint16_t candidate;
        RTE_ETH_FOREACH_DEV(candidate) { port = candidate; }
        rte_eth_dev_info info{};
        check(rte_eth_dev_info_get(port, &info), "device info");
        if (std::string_view(info.driver_name) != "net_r8169") {
            throw std::runtime_error("This hardware probe requires the native net_r8169 PMD");
        }
        pool = rte_pktmbuf_pool_create("pb_hw_probe", 4095, 128, 0,
                                      RTE_MBUF_DEFAULT_BUF_SIZE, rte_socket_id());
        if (pool == nullptr) { throw std::runtime_error(rte_strerror(rte_errno)); }
        rte_eth_conf configuration{};
        check(rte_eth_dev_configure(port, 1, 1, &configuration), "configure port");
        configured = true;
        std::uint16_t rx = 256, tx = 256;
        check(rte_eth_dev_adjust_nb_rx_tx_desc(port, &rx, &tx), "adjust descriptors");
        check(rte_eth_rx_queue_setup(port, 0, rx, rte_socket_id(), nullptr, pool), "RX queue");
        check(rte_eth_tx_queue_setup(port, 0, tx, rte_socket_id(), nullptr), "TX queue");
        check(rte_eth_dev_start(port), "start port");
        started = true;
        rte_ether_addr address{};
        check(rte_eth_macaddr_get(port, &address), "MAC address");
        pulsebook::wire::MacAddress own{};
        for (std::size_t i = 0; i < own.size(); ++i) { own[i] = static_cast<std::byte>(address.addr_bytes[i]); }
        rte_eth_link link{};
        check(rte_eth_link_get(port, &link), "link status");
        for (unsigned attempt = 0; !link.link_status && attempt < 50; ++attempt) {
            rte_delay_us_sleep(100'000);
            check(rte_eth_link_get_nowait(port, &link), "link status");
        }
        if (!link.link_status) { throw std::runtime_error("Physical link is down after port start"); }
        std::printf("Driver: %s\nDevice: %s\nLink: %u Mbps\n"
                    "Probe echoes only matching nonce/peer frames; no latency measurement.\nREADY\n",
                    info.driver_name, rte_dev_name(info.device), link.link_speed);
        std::fflush(stdout);
        std::signal(SIGINT, stop);
        std::signal(SIGTERM, stop);
        const auto deadline = rte_get_timer_cycles() + 20 * rte_get_timer_hz();
        std::uint64_t received{}, matched{}, transmitted{}, tx_failed{};
        std::array<rte_mbuf*, 32> packets{};
        while (!interrupted && rte_get_timer_cycles() < deadline) {
            const auto count = rte_eth_rx_burst(port, 0, packets.data(), packets.size());
            received += count;
            for (std::uint16_t i = 0; i < count; ++i) {
                auto* packet = packets[i];
                if (rte_pktmbuf_pkt_len(packet) == pulsebook::dpdk::kProbeFrameBytes &&
                    rte_pktmbuf_data_len(packet) == pulsebook::dpdk::kProbeFrameBytes &&
                    pulsebook::dpdk::echo_probe_frame(
                        {rte_pktmbuf_mtod(packet, std::byte*), pulsebook::dpdk::kProbeFrameBytes}, token, own, peer)) {
                    ++matched;
                    if (rte_eth_tx_burst(port, 0, &packet, 1) == 1) { ++transmitted; continue; }
                    ++tx_failed;
                }
                rte_pktmbuf_free(packet);
            }
        }
        rte_eth_stats statistics{};
        check(rte_eth_stats_get(port, &statistics), "port statistics");
        std::printf("Application RX packets: %llu\nMatched probes: %llu\nTX accepted: %llu\n"
                    "TX enqueue failures: %llu\nPMD RX / TX packets: %llu / %llu\n"
                    "PMD RX errors / missed / TX errors: %llu / %llu / %llu\n",
                    static_cast<unsigned long long>(received), static_cast<unsigned long long>(matched),
                    static_cast<unsigned long long>(transmitted), static_cast<unsigned long long>(tx_failed),
                    static_cast<unsigned long long>(statistics.ipackets), static_cast<unsigned long long>(statistics.opackets),
                    static_cast<unsigned long long>(statistics.ierrors), static_cast<unsigned long long>(statistics.imissed),
                    static_cast<unsigned long long>(statistics.oerrors));
        status = matched != 0 && matched == transmitted && tx_failed == 0 ? 0 : 1;
    } catch (const std::exception& error) {
        std::fprintf(stderr, "Hardware probe: %s\n", error.what());
    }
    if (started && rte_eth_dev_stop(port) < 0) { status = 1; }
    if (configured && rte_eth_dev_close(port) < 0) { status = 1; }
    if (pool != nullptr) { rte_mempool_free(pool); }
    if (rte_eal_cleanup() < 0) { status = 1; }
    return status;
}
