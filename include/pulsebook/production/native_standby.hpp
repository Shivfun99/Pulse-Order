#pragma once
#include "pulsebook/production/execution_engine.hpp"

namespace pulsebook::production {
struct ReplicaProgress {
  std::uint64_t mirrored{}, observed_tip{};
  bool caught_up{}, failure_suspected{};
};
// Shared-storage LOCAL failover only. The mirror contains observed complete
// records, which may precede source fdatasync. It is never a durability quorum
// or an alternative promotion authority. Promotion reopens the ORIGINAL WAL,
// validates/syncs it, increments its epoch and remains gated under its flock.
class NativeStandby {
public:
  NativeStandby(const std::filesystem::path &source,
                const std::filesystem::path &replica,
                std::uint64_t timeout_ns = 15'000'000'000ULL,
                std::uint64_t max_records = 1'000'000)
      : source_(source), replica_(replica), timeout_(timeout_ns),
        max_records_(max_records), last_progress_(monotonic_ns()) {
    if (!timeout_ || timeout_ > 3'600'000'000'000ULL || !max_records_ ||
        max_records_ > 10'000'000 ||
        std::filesystem::equivalent(source, replica))
      throw std::runtime_error("native standby configuration");
    try {
      source_dir_ = private_dir(source);
      replica_dir_ = private_dir(replica);
      if (fstat(source_dir_, &directory_identity_))
        throw std::runtime_error("native source directory stat");
      source_fd_ = openat(source_dir_, "execution.wal",
                          O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
      if (source_fd_ < 0 || fstat(source_fd_, &file_identity_))
        throw std::runtime_error("native standby source open");
      validate(file_identity_);
      mirror_fd_ = openat(replica_dir_, "mirror.wal",
                          O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
      struct stat info{};
      if (mirror_fd_ < 0 || fstat(mirror_fd_, &info) ||
          flock(mirror_fd_, LOCK_EX | LOCK_NB))
        throw std::runtime_error("native standby mirror ownership");
      validate(info);
      if (info.st_size % 96)
        throw std::runtime_error("native standby torn mirror");
      JournalRecord record;
      for (std::uint64_t seq = 1;
           seq <= static_cast<std::uint64_t>(info.st_size) / 96; ++seq) {
        snapshot_read(mirror_fd_, record, (seq - 1) * 96);
        (void)decode_record(record, seq);
        cursor_ = seq;
      }
      if (lseek(mirror_fd_, info.st_size, SEEK_SET) < 0)
        throw std::runtime_error("native standby mirror seek");
      if (fdatasync(mirror_fd_) || fsync(replica_dir_))
        throw std::runtime_error("native standby initial sync");
    } catch (...) {
      release();
      throw;
    }
  }
  ~NativeStandby() { release(); }
  NativeStandby(const NativeStandby &) = delete;
  NativeStandby &operator=(const NativeStandby &) = delete;
  ReplicaProgress poll(std::uint64_t now = monotonic_ns()) {
    if (halted_)
      throw std::runtime_error("native standby halted");
    try {
      struct stat dir{}, file{};
      if (lstat(source_.c_str(), &dir) ||
          dir.st_dev != directory_identity_.st_dev ||
          dir.st_ino != directory_identity_.st_ino ||
          fstatat(source_dir_, "execution.wal", &file, AT_SYMLINK_NOFOLLOW) ||
          file.st_dev != file_identity_.st_dev ||
          file.st_ino != file_identity_.st_ino)
        throw std::runtime_error("native standby authority identity changed");
      validate(file);
      const auto tip = static_cast<std::uint64_t>(file.st_size) / 96;
      if (tip < cursor_ || now < last_progress_)
        throw std::runtime_error("native standby tip/clock regression");
      if (tip != last_tip_) {
        last_tip_ = tip;
        last_progress_ = now;
      }
      // Verify an already mirrored boundary against the authoritative prefix.
      JournalRecord record, mirror;
      if (cursor_) {
        snapshot_read(source_fd_, record, (cursor_ - 1) * 96);
        snapshot_read(mirror_fd_, mirror, (cursor_ - 1) * 96);
        if (record != mirror)
          throw std::runtime_error("native standby changed prefix");
      }
      const auto before = cursor_;
      const auto until = std::min(tip, cursor_ + 64);
      for (auto seq = cursor_ + 1; seq <= until; ++seq) {
        snapshot_read(source_fd_, record, (seq - 1) * 96);
        (void)decode_record(record, seq);
        snapshot_write(mirror_fd_, record);
        cursor_ = seq;
      }
      if (cursor_ > before && fdatasync(mirror_fd_))
        throw std::runtime_error("native standby mirror sync");
      return {cursor_, tip, cursor_ == tip, now - last_progress_ >= timeout_};
    } catch (...) {
      halted_ = true;
      throw;
    }
  }
  std::unique_ptr<ExecutionEngine> promote(ExecutionLimits limits = {},
                                           JournalOptions options = {},
                                           std::uint64_t now = monotonic_ns()) {
    const auto progress = poll(now);
    if (!progress.caught_up || !progress.failure_suspected)
      throw std::runtime_error("native standby promotion gate");
    // A quiet/delayed live primary still owns this inode's flock. A copied
    // mirror is never opened as a second writable authority.
    auto engine = std::make_unique<ExecutionEngine>(source_, limits, options);
    if (engine->armed())
      throw std::runtime_error("unsafe native automatic rearm");
    return engine;
  }

private:
  static int private_dir(const std::filesystem::path &path) {
    const int fd =
        open(path.c_str(), O_DIRECTORY | O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    struct stat info{};
    if (fd < 0)
      throw std::runtime_error("native standby directory open");
    if (fstat(fd, &info) || !S_ISDIR(info.st_mode) || info.st_uid != getuid() ||
        (info.st_mode & 077)) {
      ::close(fd);
      throw std::runtime_error("native standby private directory required");
    }
    return fd;
  }
  void validate(const struct stat &info) const {
    if (!S_ISREG(info.st_mode) || info.st_uid != getuid() ||
        (info.st_mode & 077) || info.st_nlink != 1 || info.st_size < 0 ||
        static_cast<std::uint64_t>(info.st_size) > max_records_ * 96)
      throw std::runtime_error("native standby file type/owner/quota");
  }
  void release() noexcept {
    for (auto *fd : {&source_fd_, &mirror_fd_, &source_dir_, &replica_dir_})
      if (*fd >= 0) {
        ::close(*fd);
        *fd = -1;
      }
  }
  std::filesystem::path source_, replica_;
  std::uint64_t timeout_, max_records_, last_progress_{}, last_tip_{},
      cursor_{};
  struct stat directory_identity_{}, file_identity_{};
  int source_dir_{-1}, replica_dir_{-1}, source_fd_{-1}, mirror_fd_{-1};
  bool halted_{};
};
} // namespace pulsebook::production
