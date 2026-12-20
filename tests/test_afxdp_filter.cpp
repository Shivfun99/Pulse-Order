#include <algorithm>
#include <array>
#include <cassert>
#include <string_view>

#include "pulsebook/xdp/probe_filter.h"

int main() {
  pb_probe_config config{};
  config.own[0] = config.peer[0] = 2;
  config.own[5] = 1;
  config.peer[5] = 2;
  constexpr std::string_view token = "0123456789abcdef0123456789abcdef";
  std::copy(token.begin(), token.end(), config.token);
  std::array<unsigned char, 64> packet{};
  std::copy_n(config.own, 6, packet.begin());
  std::copy_n(config.peer, 6, packet.begin() + 6);
  packet[12] = 0x88;
  packet[13] = 0xb6;
  constexpr std::string_view payload =
      "PBNICv1:0123456789abcdef0123456789abcdef";
  std::copy(payload.begin(), payload.end(), packet.begin() + 14);
  const auto matches = [&](const std::size_t length) {
    return pb_probe_matches(packet.data(), packet.data() + length, &config);
  };
  assert(matches(60));
  for (std::size_t i = 0; i < 54; ++i) {
    packet[i] ^= 1;
    assert(!matches(60));
    packet[i] ^= 1;
  }
  // Sequence and Ethernet padding belong to this probe, not its identity.
  for (std::size_t i = 54; i < 60; ++i) {
    packet[i] ^= 1;
    assert(matches(60));
    packet[i] ^= 1;
  }
  for (std::size_t length = 0; length < 60; ++length) {
    assert(!matches(length));
  }
  for (std::size_t length = 61; length <= 64; ++length) {
    assert(!matches(length));
  }
  for (const unsigned type : {0x0800U, 0x0806U, 0x86ddU, 0x8100U, 0x88ccU}) {
    packet[12] = type >> 8;
    packet[13] = type & 255;
    assert(!matches(60)); // IPv4, ARP, IPv6, VLAN and LLDP pass normally.
  }
  packet[12] = 0x88;
  packet[13] = 0xb6;
  std::array<unsigned char, 132> nasdaq{};
  std::copy_n(packet.begin(), 60, nasdaq.begin());
  config.frame_bytes = 128;
  assert(pb_probe_matches(nasdaq.data(), nasdaq.data() + 128, &config));
  for (const unsigned length : {60U, 127U, 129U, 132U}) {
    assert(!pb_probe_matches(nasdaq.data(), nasdaq.data() + length, &config));
  }
  config.frame_bytes = 60;
  assert(!pb_probe_matches(nasdaq.data(), nasdaq.data() + 128, &config));
  config.frame_bytes = 129;
  assert(!pb_probe_matches(nasdaq.data(), nasdaq.data() + 129, &config));
  std::array<unsigned char, 196> engine{};
  std::copy_n(packet.begin(), 60, engine.begin());
  config.frame_bytes = 192;
  assert(pb_probe_matches(engine.data(), engine.data() + 192, &config));
  for (const unsigned length : {60U, 128U, 191U, 193U, 196U})
    assert(!pb_probe_matches(engine.data(), engine.data() + length, &config));
}
