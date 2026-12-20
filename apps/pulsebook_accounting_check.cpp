#include "pulsebook/production/financial_account.hpp"
#include <iostream>
#include <sstream>
#include <string>
int main() {
  pulsebook::production::FinancialAccount account;
  std::string line;
  while (std::getline(std::cin, line)) {
    if (line.size() > 128)
      return 2;
    std::istringstream input(line);
    char side{};
    std::uint64_t quantity{};
    std::int64_t price{};
    input >> side >> quantity >> price;
    input >> std::ws;
    if (!input.eof() || (side != 'B' && side != 'S') || !quantity ||
        quantity > 1000000 || price <= 0)
      return 2;
    try {
      account.fill(side == 'B', static_cast<std::uint32_t>(quantity), price);
      std::cout << account.position << ' ' << account.cash << ' '
                << account.cost << ' ' << account.realized << '\n';
    } catch (const std::exception &error) {
      std::cerr << error.what() << '\n';
      return 1;
    }
  }
}
