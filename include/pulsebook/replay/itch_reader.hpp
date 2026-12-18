#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <istream>
#include <span>
#include <stdexcept>
#include <vector>

#include "pulsebook/wire/endian.hpp"

namespace pulsebook::replay {

// Historical BinaryFile records: a big-endian uint16 length followed by ITCH.
// Returned spans remain valid until the next call to next().
class ItchReader {
public:
    explicit ItchReader(std::istream& input,
                        const std::size_t buffer_bytes = 4 * 1024 * 1024)
        : input_(input), buffer_(buffer_bytes < 65537 ? 65537 : buffer_bytes) {
    }

    [[nodiscard]] bool next(std::span<const std::byte>& message) {
        message = {};
        record_offset_ = consumed_;
        if (!ensure(2)) {
            if (end_ != position_) {
                throw std::runtime_error("Truncated ITCH length prefix");
            }
            return false;
        }
        const auto length = wire::load_be16(
            std::span<const std::byte>(buffer_).subspan(position_), 0);
        if (length < 11) {
            throw std::runtime_error("ITCH record is shorter than its common header");
        }
        if (!ensure(static_cast<std::size_t>(length) + 2)) {
            throw std::runtime_error("Truncated ITCH message body");
        }
        message = std::span<const std::byte>(buffer_).subspan(position_ + 2, length);
        position_ += length + 2;
        consumed_ += length + 2;
        ++records_;
        return true;
    }

    [[nodiscard]] std::uint64_t records() const noexcept { return records_; }
    [[nodiscard]] std::uint64_t bytes_consumed() const noexcept { return consumed_; }
    [[nodiscard]] std::uint64_t record_offset() const noexcept { return record_offset_; }

private:
    bool ensure(const std::size_t needed) {
        if (end_ - position_ >= needed) {
            return true;
        }
        if (eof_) {
            return false;
        }
        const auto remaining = end_ - position_;
        std::memmove(buffer_.data(), buffer_.data() + position_, remaining);
        position_ = 0;
        end_ = remaining;
        input_.read(reinterpret_cast<char*>(buffer_.data() + end_),
                    static_cast<std::streamsize>(buffer_.size() - end_));
        end_ += static_cast<std::size_t>(input_.gcount());
        if (input_.bad() || (input_.fail() && !input_.eof())) {
            throw std::runtime_error("Failed to read ITCH input");
        }
        eof_ = input_.eof();
        return end_ >= needed;
    }

    std::istream& input_;
    std::vector<std::byte> buffer_;
    std::size_t position_{};
    std::size_t end_{};
    std::uint64_t consumed_{};
    std::uint64_t record_offset_{};
    std::uint64_t records_{};
    bool eof_{};
};

}  // namespace pulsebook::replay
