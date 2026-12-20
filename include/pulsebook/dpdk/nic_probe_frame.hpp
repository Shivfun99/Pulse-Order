#pragma once

#include <algorithm>
#include <span>
#include <string_view>

#include "pulsebook/wire/ethernet_frame.hpp"

namespace pulsebook::dpdk {

inline constexpr std::uint16_t kProbeEtherType = 0x88B6;
inline constexpr std::string_view kProbeMarker = "PBNICv1:";
inline constexpr std::size_t kProbeTokenBytes = 32;
inline constexpr std::size_t kProbeFrameBytes = 60;

// Echo only this run's probe from the nominated peer. Other LAN traffic must
// never be forwarded or rewritten by the hardware diagnostic.
inline bool echo_probe_frame(const std::span<std::byte> frame, const std::string_view token,
                             const wire::MacAddress& own, const wire::MacAddress& peer) noexcept {
    if (frame.size() != kProbeFrameBytes || token.size() != kProbeTokenBytes ||
        wire::load_be16(frame, 12) != kProbeEtherType ||
        wire::read_mac_address(frame, 0) != own || wire::read_mac_address(frame, 6) != peer) {
        return false;
    }
    for (std::size_t i = 0; i < kProbeMarker.size(); ++i) {
        if (frame[14 + i] != static_cast<std::byte>(kProbeMarker[i])) { return false; }
    }
    for (std::size_t i = 0; i < token.size(); ++i) {
        if (frame[22 + i] != static_cast<std::byte>(token[i])) { return false; }
    }
    wire::write_mac_address(frame, 0, peer);
    wire::write_mac_address(frame, 6, own);
    return true;
}

}  // namespace pulsebook::dpdk
