#include "pulsebook/bench/statistics.hpp"
#include <cassert>
#include <cmath>
#include <sstream>
#include <string>
#include <vector>
std::vector<std::string> fields(std::string text) {
  std::istringstream in(text);
  std::vector<std::string> out;
  std::string value;
  while (std::getline(in, value, ','))
    out.push_back(value);
  return out;
}
int main() {
  pulsebook::bench::Statistics exact(1000);
  for (unsigned i = 1000; i > 0; --i)
    exact.record(i);
  std::ostringstream stream;
  exact.csv(stream, "test");
  auto values = fields(stream.str());
  assert(std::stoull(values[2]) == 1000 && std::stoull(values[3]) == 1000);
  assert(std::stod(values[4]) == 1 && std::stod(values[5]) == 500.5);
  assert(std::stod(values[6]) == 500 && std::stod(values[9]) == 990);
  assert(std::abs(std::stod(values[13]) - std::sqrt((1000.0 * 1000 - 1) / 12)) <
         1e-6);
  pulsebook::bench::Statistics reservoir(8);
  for (unsigned i = 1; i <= 1000; ++i)
    reservoir.record(i);
  std::ostringstream bounded;
  reservoir.csv(bounded, "test");
  values = fields(bounded.str());
  assert(std::stoull(values[2]) == 1000 && std::stoull(values[3]) == 8);
  assert(std::stod(values[5]) == 500.5 && values[9].empty() &&
         values[10].empty() && values[11].empty());
}
