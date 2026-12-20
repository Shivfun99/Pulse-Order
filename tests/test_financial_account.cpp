#include "pulsebook/production/financial_account.hpp"
#include <cassert>
using namespace pulsebook::production;
int main() {
  FinancialAccount account;
  account.fill(true, 3, 100);
  account.fill(false, 1, 110);
  assert(account.position == 2 && account.cost == 200 &&
         account.realized == 10 && account.cash == -190);
  account.fill(false, 4, 90);
  assert(account.position == -2 && account.cost == -180 &&
         account.realized == -10 && account.cash == 170);
  account.fill(true, 2, 80);
  assert(account.position == 0 && account.cost == 0 && account.realized == 10 &&
         account.cash == 10);
  assert(account.unrealized(100) == 0);
  FinancialAccount fractional;
  fractional.fill(true, 1, 99);
  fractional.fill(true, 2, 100);
  fractional.fill(false, 1, 101);
  assert(fractional.cost == 200 && fractional.realized == 2);
  auto previous = fractional;
  bool rejected{};
  try {
    fractional.fill(true, 100, std::numeric_limits<std::int64_t>::max());
  } catch (const std::runtime_error &) {
    rejected = true;
  }
  assert(rejected && fractional.position == previous.position &&
         fractional.cash == previous.cash && fractional.cost == previous.cost);
}
