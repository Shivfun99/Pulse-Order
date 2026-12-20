#pragma once

// Local binary journal used by the native execution engine. The independent
// Python reference retains its SQLite ledger.
// One submitting thread, one writer; bounded queue and bounded file. A failed
// writer wakes every waiter and permanently gates further admission.
#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <fcntl.h>
#include <filesystem>
#include <functional>
#include <mutex>
#include <span>
#include <stdexcept>
#include <string>
#include <sys/file.h>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>

namespace pulsebook::production {
inline std::uint64_t monotonic_ns() {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}
inline std::uint32_t crc32(std::span<const std::byte> data) {
  std::uint32_t crc = ~0U;
  for (const auto byte : data) {
    crc ^= std::to_integer<std::uint8_t>(byte);
    for (int i = 0; i < 8; ++i)
      crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1)));
  }
  return ~crc;
}
inline void put(std::span<std::byte> out, std::size_t offset,
                std::uint64_t value, unsigned width) {
  for (unsigned i = 0; i < width; ++i) {
    out[offset + width - i - 1] = static_cast<std::byte>(value & 255);
    value >>= 8;
  }
}
inline std::uint64_t get(std::span<const std::byte> in, std::size_t offset,
                         unsigned width) {
  std::uint64_t value{};
  for (unsigned i = 0; i < width; ++i)
    value = value * 256 + std::to_integer<unsigned>(in[offset + i]);
  return value;
}
struct JournalEvent {
  std::uint32_t kind{};
  std::array<std::byte, 56> payload{};
  std::uint32_t size{};
};
using JournalRecord = std::array<std::byte, 96>;
inline JournalRecord encode_record(std::uint64_t sequence,
                                   const JournalEvent &event) {
  if (!sequence || !event.kind || event.size > event.payload.size())
    throw std::runtime_error("journal event bound");
  JournalRecord record{};
  std::memcpy(record.data(), "PULSWAL1", 8);
  put(record, 8, 1, 4);
  put(record, 12, record.size(), 4);
  put(record, 16, sequence, 8);
  put(record, 24, event.kind, 4);
  put(record, 28, event.size, 4);
  std::copy_n(event.payload.begin(), event.size, record.begin() + 32);
  put(record, 88, crc32(std::span(record).first(88)), 4);
  return record;
}
inline JournalEvent decode_record(const JournalRecord &record,
                                  std::uint64_t expected) {
  if (std::memcmp(record.data(), "PULSWAL1", 8) || get(record, 8, 4) != 1 ||
      get(record, 12, 4) != 96 || get(record, 16, 8) != expected ||
      !get(record, 24, 4) || get(record, 28, 4) > 56 ||
      get(record, 88, 4) != crc32(std::span(record).first(88)) ||
      get(record, 92, 4))
    throw std::runtime_error(
        "journal version/length/sequence/checksum corruption");
  JournalEvent event{};
  event.kind = static_cast<std::uint32_t>(get(record, 24, 4));
  event.size = static_cast<std::uint32_t>(get(record, 28, 4));
  std::copy_n(record.begin() + 32, event.size, event.payload.begin());
  for (std::size_t i = event.size; i < 56; ++i)
    if (record[32 + i] != std::byte{})
      throw std::runtime_error("journal noncanonical padding");
  return event;
}
enum class Durability { strict, group, asynchronous };
struct JournalOptions {
  Durability profile{Durability::strict};
  std::size_t batch_size{64};
  std::chrono::microseconds group_window{100};
  std::chrono::milliseconds async_interval{10};
  std::uint64_t max_records{1'000'000};
  // Native transactions contain several records before a durability barrier.
  // In strict mode, collect them until an explicit wait requests persistence;
  // acknowledgement still waits for fdatasync. Never sync partial transactions
  // merely because the writer happened to wake before the owner finished them.
  // False preserves the isolated per-record benchmark's original contract.
  bool coalesce_ready{};
  // Reserve bounded extents without changing logical EOF or replay framing.
  // Allocation failures gate admission; no fallback weakens flush guarantees.
  bool preallocate{};
};
struct JournalMetrics {
  std::uint64_t accepted{}, written{}, durable{}, rejected{}, high_water{},
      batches{}, synchronizations{}, write_ns{}, sync_ns{}, queue_wait_ns{},
      max_queue_wait_ns{};
  std::uint64_t wait_calls{}, blocking_waits{}, completion_wakeup_ns{},
      max_completion_wakeup_ns{};
  std::uint64_t preallocated_bytes{};
};
struct JournalSnapshotSource {
  int fd{-1};
  std::uint64_t sequence{};
  JournalSnapshotSource(int file, std::uint64_t seq)
      : fd(file), sequence(seq) {}
  JournalSnapshotSource(const JournalSnapshotSource &) = delete;
  JournalSnapshotSource &operator=(const JournalSnapshotSource &) = delete;
  JournalSnapshotSource(JournalSnapshotSource &&other) noexcept
      : fd(other.fd), sequence(other.sequence) {
    other.fd = -1;
  }
  ~JournalSnapshotSource() {
    if (fd >= 0)
      ::close(fd);
  }
};
class BinaryJournal {
public:
  using Replay = std::function<void(std::uint64_t, const JournalEvent &)>;
  // Optional hooks are fault-test instrumentation. Exceptions fail closed.
  using Hook = std::function<void(const char *, std::uint64_t)>;
  using Timing = std::function<void(const char *, std::uint64_t)>;
  BinaryJournal(const std::filesystem::path &file, JournalOptions options = {},
                Replay replay = {}, Hook hook = {}, Timing timing = {})
      : options_(options), hook_(std::move(hook)), timing_(std::move(timing)),
        producer_(std::this_thread::get_id()) {
    if (!options.batch_size || options.batch_size > 256 ||
        options.group_window.count() < 0 ||
        options.group_window.count() > 1000000 ||
        options.async_interval.count() <= 0 ||
        options.async_interval.count() > 1000 || !options.max_records ||
        options.max_records > 10'000'000)
      throw std::runtime_error("journal options bound");
    struct stat directory{};
    const auto parent = file.parent_path().empty() ? std::filesystem::path(".")
                                                   : file.parent_path();
    if (lstat(parent.c_str(), &directory) || !S_ISDIR(directory.st_mode) ||
        directory.st_uid != getuid() || (directory.st_mode & 077))
      throw std::runtime_error("journal requires private owned directory");
    fd_ = ::open(file.c_str(), O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd_ < 0)
      throw std::runtime_error("open journal");
    try {
      struct stat info{};
      if (fstat(fd_, &info) || !S_ISREG(info.st_mode) ||
          info.st_uid != getuid() || (info.st_mode & 077) ||
          info.st_nlink != 1 || flock(fd_, LOCK_EX | LOCK_NB))
        throw std::runtime_error("journal ownership/fence");
      if (info.st_size < 0 ||
          static_cast<std::uint64_t>(info.st_size) > options.max_records * 96 ||
          info.st_size % 96)
        throw std::runtime_error(
            "journal capacity or torn tail; explicit recovery required");
      JournalRecord record;
      for (std::uint64_t seq = 1;
           seq <= static_cast<std::uint64_t>(info.st_size) / 96; ++seq) {
        read_all(record, (seq - 1) * 96);
        const auto event = decode_record(record, seq);
        if (replay)
          replay(seq, event);
        accepted_ = seq;
      }
      reserve_extent(static_cast<std::uint64_t>(info.st_size) +
                     (accepted_ < options_.max_records ? 96 : 0));
      // An unacknowledged complete record may survive a crash. Recovered
      // state is conservative; only the local simulator may reconcile it.
      if (fdatasync(fd_))
        throw std::runtime_error("initial journal sync");
      const int dir =
          ::open(parent.c_str(), O_DIRECTORY | O_RDONLY | O_CLOEXEC);
      if (dir < 0)
        throw std::runtime_error("journal directory open");
      const int sync_error = fsync(dir);
      ::close(dir);
      if (sync_error)
        throw std::runtime_error("journal directory sync");
      if (lseek(fd_, info.st_size, SEEK_SET) < 0)
        throw std::runtime_error("journal seek");
      written_ = durable_ = accepted_;
      writer_ = std::thread([this] { writer(); });
    } catch (...) {
      ::close(fd_);
      fd_ = -1;
      throw;
    }
  }
  BinaryJournal(const BinaryJournal &) = delete;
  BinaryJournal &operator=(const BinaryJournal &) = delete;
  ~BinaryJournal() {
    try {
      close();
    } catch (...) {
    }
  }

  // Zero means explicit queue/capacity backpressure; no sequence is consumed.
  std::uint64_t try_append(const JournalEvent &event) {
    if (std::this_thread::get_id() != producer_)
      throw std::runtime_error("single journal producer required");
    std::lock_guard lock(mutex_);
    check();
    if (stopping_)
      throw std::runtime_error("closed journal");
    if (count_ == queue_.size() || accepted_ == options_.max_records) {
      ++rejected_;
      return 0;
    }
    const auto sequence = accepted_ + 1;
    queue_[(head_ + count_) % queue_.size()] = encode_record(sequence, event);
    queued_at_[(head_ + count_) % queue_.size()] = monotonic_ns();
    ++accepted_;
    ++count_;
    high_water_ = std::max(high_water_, count_);
    work_.notify_one();
    return sequence;
  }
  void wait_durable(std::uint64_t sequence) {
    std::unique_lock lock(mutex_);
    if (!sequence || sequence > accepted_)
      throw std::runtime_error("unknown journal ticket");
    ++wait_calls_;
    if (durable_ < sequence && !failed_) {
      ++blocking_waits_;
      sync_requested_ = std::max(sync_requested_, sequence);
      work_.notify_one();
      completed_.wait(lock, [&] { return failed_ || durable_ >= sequence; });
      if (!failed_) {
        const auto wakeup = monotonic_ns() - durable_updated_ns_;
        completion_wakeup_ns_ += wakeup;
        max_completion_wakeup_ns_ = std::max(max_completion_wakeup_ns_, wakeup);
      }
    }
    check();
  }
  JournalMetrics metrics() const {
    std::lock_guard lock(mutex_);
    return {accepted_,   written_,       durable_,          rejected_,
            high_water_, batches_,       synchronizations_, write_ns_,
            sync_ns_,    queue_wait_ns_, max_queue_wait_ns_, wait_calls_,
            blocking_waits_, completion_wakeup_ns_, max_completion_wakeup_ns_,
            preallocated_bytes_.load()};
  }
  // Duplicating the open descriptor pins the append-only inode and its flock.
  // Capture only the last successful fdatasync prefix. All copying and snapshot
  // synchronization happen after releasing this admission mutex.
  JournalSnapshotSource snapshot_source() const {
    std::lock_guard lock(mutex_);
    check();
    if (fd_ < 0 || stopping_)
      throw std::runtime_error("snapshot on closed journal");
    const int file = fcntl(fd_, F_DUPFD_CLOEXEC, 0);
    if (file < 0)
      throw std::runtime_error("snapshot descriptor duplication");
    return {file, durable_};
  }
  void close() {
    {
      std::lock_guard lock(mutex_);
      if (fd_ < 0)
        return;
      stopping_ = true;
      work_.notify_one();
    }
    if (writer_.joinable())
      writer_.join();
    std::lock_guard lock(mutex_);
    const int file = fd_;
    fd_ = -1;
    ::close(file);
    check();
  }

private:
  void reserve_extent(std::uint64_t required) {
    const auto allocated = preallocated_bytes_.load();
    if (!options_.preallocate || !required || required <= allocated)
      return;
    constexpr std::uint64_t extent = 4 * 1024 * 1024;
    const auto end = std::min(options_.max_records * 96,
                             ((required + extent - 1) / extent) * extent);
    if (::fallocate(fd_, FALLOC_FL_KEEP_SIZE, allocated, end - allocated))
      throw std::runtime_error("journal preallocation: " +
                               std::string(std::strerror(errno)));
    preallocated_bytes_.store(end);
  }
  void check() const {
    if (failed_)
      throw std::runtime_error("journal writer failed: " + error_);
  }
  void read_all(JournalRecord &record, std::uint64_t offset) {
    std::size_t done{};
    while (done < record.size()) {
      const auto n = pread(fd_, record.data() + done, record.size() - done,
                           static_cast<off_t>(offset + done));
      if (n < 0 && errno == EINTR)
        continue;
      if (n <= 0)
        throw std::runtime_error("journal short read");
      done += static_cast<std::size_t>(n);
    }
  }
  void writer() noexcept {
    try {
      std::array<JournalRecord, 256> batch{};
      std::array<std::uint64_t, 256> queue_wait{};
      auto deadline =
          std::chrono::steady_clock::now() + options_.async_interval;
      for (;;) {
        std::size_t size{};
        bool finish{};
        {
          std::unique_lock lock(mutex_);
          const auto requested = [&] { return sync_requested_ > durable_; };
          if (options_.profile == Durability::strict && options_.coalesce_ready)
            work_.wait(lock, [&] { return stopping_ || requested(); });
          else
            work_.wait_until(lock, deadline, [&] {
              return stopping_ || count_ || requested();
            });
          if (options_.profile == Durability::group && count_ && !stopping_) {
            // Deadline belongs to the oldest queued record, not this wake-up.
            // An explicit durability barrier may flush a partial batch early.
            const auto oldest = std::chrono::steady_clock::time_point(
                std::chrono::nanoseconds(queued_at_[head_]));
            work_.wait_until(lock, oldest + options_.group_window, [&] {
              return stopping_ || requested() || count_ >= options_.batch_size;
            });
          }
          const auto limit =
              options_.profile == Durability::strict && !options_.coalesce_ready
                  ? 1
                  : options_.batch_size;
          size = std::min(count_, limit);
          const auto dequeued = monotonic_ns();
          for (std::size_t i = 0; i < size; ++i) {
            batch[i] = queue_[(head_ + i) % queue_.size()];
            queue_wait[i] = dequeued - queued_at_[(head_ + i) % queue_.size()];
            queue_wait_ns_ += queue_wait[i];
            max_queue_wait_ns_ = std::max(max_queue_wait_ns_, queue_wait[i]);
          }
          head_ = (head_ + size) % queue_.size();
          count_ -= size;
          finish = stopping_ && !count_;
        }
        if (size) {
          if (timing_)
            for (std::size_t i = 0; i < size; ++i)
              timing_("queue_wait", queue_wait[i]);
          const auto sequence = get(batch[size - 1], 16, 8);
          if (hook_)
            hook_("before_write", sequence);
          const auto began = monotonic_ns();
          reserve_extent(sequence * 96);
          auto bytes = std::as_bytes(std::span(batch).first(size));
          while (!bytes.empty()) {
            const auto n = ::write(fd_, bytes.data(), bytes.size());
            if (n < 0 && errno == EINTR)
              continue;
            if (n <= 0)
              throw std::runtime_error("journal write: " +
                                       std::string(std::strerror(errno)));
            bytes = bytes.subspan(static_cast<std::size_t>(n));
          }
          const auto duration = monotonic_ns() - began;
          if (timing_)
            timing_("write", duration);
          {
            std::lock_guard lock(mutex_);
            written_ = sequence;
            ++batches_;
            write_ns_ += duration;
          }
          if (hook_)
            hook_("after_write", sequence);
        }
        const auto now = std::chrono::steady_clock::now();
        std::uint64_t written{}, durable{}, requested{};
        {
          std::lock_guard lock(mutex_);
          written = written_;
          durable = durable_;
          requested = sync_requested_;
        }
        if (written > durable &&
            (options_.profile != Durability::asynchronous || now >= deadline ||
             (requested > durable && written >= requested) || finish) &&
            (!(options_.profile == Durability::strict && options_.coalesce_ready) ||
             written >= requested || finish)) {
          if (hook_)
            hook_("before_sync", written);
          const auto began = monotonic_ns();
          if (fdatasync(fd_))
            throw std::runtime_error("journal fdatasync: " +
                                     std::string(std::strerror(errno)));
          if (timing_)
            timing_("sync", monotonic_ns() - began);
          if (hook_)
            hook_("after_sync", written);
          {
            std::lock_guard lock(mutex_);
            durable_ = written;
            durable_updated_ns_ = monotonic_ns();
            ++synchronizations_;
            sync_ns_ += monotonic_ns() - began;
            completed_.notify_all();
          }
        }
        if (now >= deadline)
          deadline = now + options_.async_interval;
        if (finish)
          break;
      }
    } catch (const std::exception &error) {
      std::lock_guard lock(mutex_);
      failed_ = true;
      error_ = error.what();
      completed_.notify_all();
    } catch (...) {
      std::lock_guard lock(mutex_);
      failed_ = true;
      error_ = "unknown exception";
      completed_.notify_all();
    }
  }
  JournalOptions options_;
  Hook hook_;
  Timing timing_;
  std::thread::id producer_;
  int fd_{-1};
  mutable std::mutex mutex_;
  std::condition_variable work_, completed_;
  std::thread writer_;
  std::array<JournalRecord, 1024> queue_{};
  std::array<std::uint64_t, 1024> queued_at_{};
  std::size_t head_{}, count_{}, high_water_{};
  std::uint64_t accepted_{}, written_{}, durable_{}, rejected_{}, batches_{},
      synchronizations_{}, write_ns_{}, sync_ns_{}, queue_wait_ns_{},
      max_queue_wait_ns_{};
  std::uint64_t sync_requested_{}, durable_updated_ns_{}, wait_calls_{},
      blocking_waits_{}, completion_wakeup_ns_{}, max_completion_wakeup_ns_{};
  std::atomic<std::uint64_t> preallocated_bytes_{};
  bool stopping_{}, failed_{};
  std::string error_;
};
} // namespace pulsebook::production
