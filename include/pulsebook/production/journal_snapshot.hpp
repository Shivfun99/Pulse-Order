#pragma once
#include "pulsebook/production/binary_journal.hpp"

namespace pulsebook::production {
struct SnapshotMetrics {
  std::uint64_t sequence{}, bytes{}, capture_ns{}, completion_ns{};
};
inline void snapshot_write(int fd, std::span<const std::byte> bytes) {
  while (!bytes.empty()) {
    const auto count = ::write(fd, bytes.data(), bytes.size());
    if (count < 0 && errno == EINTR)
      continue;
    if (count <= 0)
      throw std::runtime_error("snapshot write");
    bytes = bytes.subspan(static_cast<std::size_t>(count));
  }
}
inline void snapshot_read(int fd, std::span<std::byte> bytes,
                          std::uint64_t offset) {
  while (!bytes.empty()) {
    const auto count =
        pread(fd, bytes.data(), bytes.size(), static_cast<off_t>(offset));
    if (count < 0 && errno == EINTR)
      continue;
    if (count <= 0)
      throw std::runtime_error("snapshot short read");
    bytes = bytes.subspan(static_cast<std::size_t>(count));
    offset += static_cast<std::size_t>(count);
  }
}
// Unique publication: an existing target is never replaced. The destination
// must be a new name in a private owned directory. link() provides atomic
// NOREPLACE publication on this local filesystem, then the temp name is
// removed.
template <class Writer>
void snapshot_publish(const std::filesystem::path &target, Writer writer,
                      BinaryJournal::Hook hook = {}) {
  const auto parent = target.parent_path();
  struct stat info{};
  if (parent.empty() || lstat(parent.c_str(), &info) ||
      !S_ISDIR(info.st_mode) || info.st_uid != getuid() || (info.st_mode & 077))
    throw std::runtime_error("snapshot private directory required");
  auto temp = (parent / ".journal-snapshot-XXXXXX").string();
  const int fd = mkstemp(temp.data());
  if (fd < 0)
    throw std::runtime_error("snapshot temporary file");
  try {
    if (fcntl(fd, F_SETFD, FD_CLOEXEC))
      throw std::runtime_error("snapshot close-on-exec");
    writer(fd);
    if (hook)
      hook("before_snapshot_sync", 0);
    if (fdatasync(fd))
      throw std::runtime_error("snapshot sync");
    if (hook)
      hook("before_snapshot_publish", 0);
    if (::link(temp.c_str(), target.c_str()))
      throw std::runtime_error("snapshot publication refused");
    if (hook)
      hook("after_snapshot_publish", 0);
    if (unlink(temp.c_str()))
      throw std::runtime_error("snapshot temporary cleanup");
    const int dir = ::open(parent.c_str(), O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0)
      throw std::runtime_error("snapshot directory open");
    const auto error = fsync(dir);
    ::close(dir);
    if (error)
      throw std::runtime_error("snapshot directory sync");
  } catch (...) {
    ::close(fd);
    unlink(temp.c_str());
    throw;
  }
  ::close(fd);
}
inline std::uint64_t snapshot_sequence(std::array<std::byte, 32> header,
                                       std::uint64_t total_bytes,
                                       std::uint64_t max_records = 1000000) {
  const auto checksum = get(header, 12, 4);
  put(header, 12, 0, 4);
  const auto sequence = get(header, 16, 8), bytes = get(header, 24, 8);
  if (std::memcmp(header.data(), "PULJSNP1", 8) || get(header, 8, 4) != 1 ||
      checksum != crc32(header) || sequence > max_records ||
      sequence > 10000000 || bytes != sequence * 96 ||
      total_bytes != 32 + bytes)
    throw std::runtime_error("snapshot identity/length/checksum/capacity");
  return sequence;
}
inline SnapshotMetrics journal_snapshot(const BinaryJournal &journal,
                                        const std::filesystem::path &target,
                                        BinaryJournal::Hook hook = {}) {
  const auto began = monotonic_ns();
  auto source = journal.snapshot_source();
  const auto captured = monotonic_ns();
  std::array<std::byte, 32> header{};
  std::memcpy(header.data(), "PULJSNP1", 8);
  put(header, 8, 1, 4);
  put(header, 16, source.sequence, 8);
  put(header, 24, source.sequence * 96, 8);
  put(header, 12, crc32(header), 4);
  snapshot_publish(
      target,
      [&](int output) {
        snapshot_write(output, header);
        JournalRecord record;
        for (std::uint64_t seq = 1; seq <= source.sequence; ++seq) {
          snapshot_read(source.fd, record, (seq - 1) * 96);
          (void)decode_record(record, seq);
          snapshot_write(output, record);
        }
      },
      std::move(hook));
  return {source.sequence, 32 + source.sequence * 96, captured - began,
          monotonic_ns() - began};
}
inline SnapshotMetrics
restore_journal_snapshot(const std::filesystem::path &source,
                         const std::filesystem::path &target,
                         std::uint64_t max_records = 1000000) {
  const auto began = monotonic_ns();
  const int fd = ::open(source.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
  if (fd < 0)
    throw std::runtime_error("snapshot source open");
  std::uint64_t sequence{};
  try {
    std::array<std::byte, 32> header{};
    snapshot_read(fd, header, 0);
    struct stat info{};
    if (fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != getuid() ||
        (info.st_mode & 077) || info.st_size < 0)
      throw std::runtime_error("snapshot source ownership/type");
    sequence = snapshot_sequence(
        header, static_cast<std::uint64_t>(info.st_size), max_records);
    snapshot_publish(target, [&](int output) {
      JournalRecord record;
      for (std::uint64_t seq = 1; seq <= sequence; ++seq) {
        snapshot_read(fd, record, 32 + (seq - 1) * 96);
        (void)decode_record(record, seq);
        snapshot_write(output, record);
      }
    });
  } catch (...) {
    ::close(fd);
    throw;
  }
  ::close(fd);
  return {sequence, sequence * 96, 0, monotonic_ns() - began};
}
} // namespace pulsebook::production
