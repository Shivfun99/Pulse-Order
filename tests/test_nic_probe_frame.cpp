#include <array>
#include <cassert>
#include <string_view>

#include "pulsebook/dpdk/nic_probe_frame.hpp"

int main() {
    using namespace pulsebook;
    constexpr std::string_view token = "0123456789abcdef0123456789abcdef";
    const wire::MacAddress own{std::byte{0x02}, {}, {}, {}, {}, std::byte{0x01}};
    const wire::MacAddress peer{std::byte{0x02}, {}, {}, {}, {}, std::byte{0x02}};
    std::array<std::byte, 60> packet{};
    wire::write_mac_address(packet, 0, own);
    wire::write_mac_address(packet, 6, peer);
    wire::store_be16(packet, 12, 0x88B6);
    const std::string_view payload = "PBNICv1:0123456789abcdef0123456789abcdef";
    for (std::size_t i = 0; i < payload.size(); ++i) { packet[14 + i] = static_cast<std::byte>(payload[i]); }
    wire::store_be32(packet, 54, 42);
    const auto original = packet;
    assert(dpdk::echo_probe_frame(packet, token, own, peer));
    assert(wire::read_mac_address(packet, 0) == peer);
    assert(wire::read_mac_address(packet, 6) == own);
    assert(std::equal(packet.begin() + 12, packet.end(), original.begin() + 12));

    // Ordinary LAN traffic and other runs' probes must be left untouched.
    for (const auto offset : {0, 6, 12, 14, 22}) {
        auto invalid = original;
        invalid[offset] ^= std::byte{0x01};
        const auto before = invalid;
        assert(!dpdk::echo_probe_frame(invalid, token, own, peer));
        assert(invalid == before);
    }
    packet = original;
    assert(!dpdk::echo_probe_frame(std::span(packet).first(59), token, own, peer));
    assert(!dpdk::echo_probe_frame(packet, token.substr(1), own, peer));
    assert(packet == original);
}
