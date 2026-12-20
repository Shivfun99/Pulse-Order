# Contributing

Use the README core build and CTest workflow first. Keep source changes focused; include a concrete trigger, resulting behavior and relevant validation in a pull request. Do not attach the multi-gigabyte market recording or local credentials. Keep compact benchmark CSV/JSON evidence when a claim depends on it.

The project uses C++20 and warning-clean GCC/Clang builds. Preserve single-owner financial state, SPSC acquire/release contracts, bounded failure behavior, fixed-point arithmetic and intent/publication durability barriers. Python reference models intentionally remain independent. Do not replace them with calls into the implementation they verify.

`.clang-format` defines a baseline for changed C++ code; avoid repository-wide formatting churn. `.clang-tidy` enables focused bug/performance checks. Existing CMake presets cover Release, Debug and sanitizer configurations. Applications explicitly use `-O3`; use Debug/sanitizer tests to check assertions and memory/concurrency behavior.

Before submitting:

1. Run affected tests and `ctest --test-dir build-release --output-on-failure`.
2. For financial/recovery changes, run `./scripts/production_validate.sh --profile native-execution --build-dir build-release --skip-build --cpu 4 --producer-cpu 5 --sanitizers all --integrated-samples 1000`. This profile runs no soak unless requested.
3. For documentation, run `python3 -B scripts/check_docs.py`; optional Mermaid parsing is described by that script's `--help`.
4. For performance claims, retain environment, source/executable hashes, mode, sample coverage, warmup, offered/completed/rejected counts and queue-inclusive timing. Do not add overlapping medians or compare different durability contracts as equivalent work.

Choose CPUs allowed by the host. Privileged network experiments require deliberate operator action and supported hardware; ordinary correctness tests do not require detaching a NIC. Do not disable IOMMU/DMA safeguards or weaken sync guarantees to improve numbers.

The existing MIT license is unchanged. [Security reporting](SECURITY.md) · [Documentation index](docs/README.md)

To repeat the diagram syntax check without adding Node dependencies to the project:

```bash
npm install --prefix /tmp/pulse-mermaid --no-audit --no-fund --ignore-scripts \
  --save-exact mermaid@11.12.0 jsdom@26.1.0
python3 -B scripts/check_docs.py \
  --mermaid-module /tmp/pulse-mermaid/node_modules/mermaid/dist/mermaid.core.mjs
```

The checker validates local link targets and the protocol fixture; it does not crawl external sites or render diagrams.
