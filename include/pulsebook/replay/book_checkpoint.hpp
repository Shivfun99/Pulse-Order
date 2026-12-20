#pragma once
#include "pulsebook/replay/historical_book.hpp"
#include <array>
#include <cerrno>
#include <fcntl.h>
#include <filesystem>
#include <fstream>
#include <span>
#include <stdexcept>
#include <string>
#include <unistd.h>
#include <vector>
namespace pulsebook::replay {
struct BookCheckpoint {
  HistoricalCheckpoint book;
  std::array<char, 10> session{};
  std::uint64_t next_sequence{};
};
inline std::uint32_t checkpoint_crc(std::span<const std::byte> bytes) {
  std::uint32_t crc = ~0U;
  for (const auto byte : bytes) {
    crc ^= std::to_integer<unsigned>(byte);
    for (unsigned i = 0; i < 8; ++i)
      crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
  }
  return ~crc;
}
inline void checkpoint_put(std::vector<std::byte> &bytes, std::uint64_t value,
                           unsigned length) {
  for (unsigned i = length; i > 0; --i)
    bytes.push_back(static_cast<std::byte>((value >> ((i - 1) * 8)) & 255));
}
inline std::vector<std::byte> encode_checkpoint(const BookCheckpoint &data) {
  if (!data.next_sequence || data.book.symbols.size() > 65535 ||
      data.book.orders.size() > 4000000)
    throw std::runtime_error("Checkpoint capacity");
  std::vector<std::byte> bytes;
  for (char c : std::string("PULSBK01"))
    bytes.push_back(static_cast<std::byte>(c));
  checkpoint_put(bytes, 1, 4);
  checkpoint_put(bytes, data.next_sequence, 8);
  for (char c : data.session)
    bytes.push_back(static_cast<std::byte>(c));
  checkpoint_put(bytes, static_cast<unsigned char>(data.book.session), 1);
  checkpoint_put(bytes, data.book.priority, 8);
  checkpoint_put(bytes, data.book.symbols.size(), 4);
  checkpoint_put(bytes, data.book.orders.size(), 8);
  for (const auto &symbol : data.book.symbols) {
    checkpoint_put(bytes, symbol.locate, 2);
    for (char c : symbol.stock)
      bytes.push_back(static_cast<std::byte>(c));
    checkpoint_put(bytes, static_cast<unsigned char>(symbol.state), 1);
    checkpoint_put(bytes, symbol.events, 8);
  }
  for (const auto &item : data.book.orders) {
    checkpoint_put(bytes, item.reference, 8);
    checkpoint_put(bytes, item.value.locate, 2);
    checkpoint_put(bytes, static_cast<unsigned char>(item.value.side), 1);
    checkpoint_put(bytes, item.value.price, 4);
    checkpoint_put(bytes, item.value.quantity, 4);
    checkpoint_put(bytes, item.value.priority, 8);
  }
  checkpoint_put(bytes, checkpoint_crc(bytes), 4);
  return bytes;
}
inline BookCheckpoint decode_checkpoint(std::span<const std::byte> bytes) {
  if (bytes.size() < 55 || bytes.size() > 128ULL * 1024 * 1024)
    throw std::runtime_error("Checkpoint length");
  if (checkpoint_crc(bytes.first(bytes.size() - 4)) !=
      wire::load_be32(bytes, bytes.size() - 4))
    throw std::runtime_error("Checkpoint checksum");
  std::size_t offset{};
  const auto take = [&](unsigned length) {
    if (offset + length > bytes.size() - 4)
      throw std::runtime_error("Checkpoint truncation");
    std::uint64_t value{};
    for (unsigned i = 0; i < length; ++i)
      value = (value << 8) | std::to_integer<unsigned>(bytes[offset++]);
    return value;
  };
  std::string magic;
  for (unsigned i = 0; i < 8; ++i)
    magic += static_cast<char>(take(1));
  if (magic != "PULSBK01" || take(4) != 1)
    throw std::runtime_error("Checkpoint version");
  BookCheckpoint result;
  result.next_sequence = take(8);
  if (!result.next_sequence)
    throw std::runtime_error("Checkpoint sequence");
  for (char &c : result.session) {
    c = static_cast<char>(take(1));
    if (c < ' ' || c > '~')
      throw std::runtime_error("Checkpoint transport session");
  }
  result.book.session = static_cast<char>(take(1));
  result.book.priority = take(8);
  const auto symbols = take(4), orders = take(8);
  if (symbols > 65535 || orders > 4000000 ||
      bytes.size() != 55 + symbols * 19 + orders * 27)
    throw std::runtime_error("Checkpoint dimensions");
  result.book.symbols.reserve(symbols);
  result.book.orders.reserve(orders);
  for (std::uint64_t i = 0; i < symbols; ++i) {
    HistoricalCheckpoint::Symbol symbol{};
    symbol.locate = take(2);
    for (char &c : symbol.stock) {
      c = static_cast<char>(take(1));
      if (c < ' ' || c > '~')
        throw std::runtime_error("Checkpoint stock");
    }
    symbol.state = static_cast<char>(take(1));
    symbol.events = take(8);
    result.book.symbols.push_back(symbol);
  }
  for (std::uint64_t i = 0; i < orders; ++i) {
    HistoricalCheckpoint::Order order{};
    order.reference = take(8);
    order.value.locate = take(2);
    order.value.side = static_cast<char>(take(1));
    order.value.price = take(4);
    order.value.quantity = take(4);
    order.value.priority = take(8);
    result.book.orders.push_back(order);
  }
  return result;
}
inline void write_checkpoint(const std::filesystem::path &path,
                             const BookCheckpoint &data) {
  const auto bytes = encode_checkpoint(data);
  const auto temp = path.string() + ".tmp." + std::to_string(getpid());
  const int fd =
      ::open(temp.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
  if (fd < 0)
    throw std::runtime_error("Checkpoint temp open");
  bool open = true;
  try {
    std::size_t offset{};
    while (offset < bytes.size()) {
      const auto written =
          ::write(fd, bytes.data() + offset, bytes.size() - offset);
      if (written < 0 && errno == EINTR)
        continue;
      if (written <= 0)
        throw std::runtime_error("Checkpoint write");
      offset += static_cast<std::size_t>(written);
    }
    if (fsync(fd))
      throw std::runtime_error("Checkpoint fsync");
    if (close(fd)) {
      open = false;
      throw std::runtime_error("Checkpoint close");
    }
    open = false;
    if (::rename(temp.c_str(), path.c_str()))
      throw std::runtime_error("Checkpoint rename");
    const int directory =
        ::open(path.parent_path().c_str(), O_RDONLY | O_DIRECTORY);
    if (directory < 0)
      throw std::runtime_error("Checkpoint directory open");
    const int status = fsync(directory);
    close(directory);
    if (status)
      throw std::runtime_error("Checkpoint directory fsync");
  } catch (...) {
    if (open)
      close(fd);
    ::unlink(temp.c_str());
    throw;
  }
}
inline BookCheckpoint read_checkpoint(const std::filesystem::path &path) {
  const auto length = std::filesystem::file_size(path);
  if (length > 128ULL * 1024 * 1024)
    throw std::runtime_error("Checkpoint file ceiling");
  std::ifstream input(path, std::ios::binary);
  std::vector<std::byte> bytes(length);
  if (!input.read(reinterpret_cast<char *>(bytes.data()), bytes.size()))
    throw std::runtime_error("Checkpoint file read");
  return decode_checkpoint(bytes);
}
} // namespace pulsebook::replay
