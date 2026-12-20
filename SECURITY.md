# Security reporting and scope

For a suspected vulnerability, use GitHub's private vulnerability reporting for this repository if enabled. If it is unavailable, ask the maintainer for a private reporting channel without posting exploit details, credentials or private trading data in a public issue. No dedicated email or response-time guarantee is claimed.

Include the affected revision, supported local configuration, minimal reproducer and impact. Redact secrets and customer/market-data credentials. Keep reports about implementation defects separate from the documented absence of exchange certification, multi-host consensus and physical power-loss validation.

Pulse-Order is a local simulation and systems engineering project. It is not approved for live order routing. The native WAL uses private-file checks, sequences, CRC corruption detection and local writer fencing; CRC is not authentication. Network probe tags are test selectors, not cryptographic peer authentication.

Do not bind an active NIC, weaken DMA protection or run privileged probes merely to reproduce a normal software bug. Core builds and tests are unprivileged. Reference-service systemd/monitoring files are examples, not evidence of a secured installation. Dependency inventory is not a vulnerability scan or independent security assessment.

See [implementation safeguards and remaining review gaps](docs/SECURITY.md), [native durability/recovery](docs/NATIVE_EXECUTION.md) and [readiness criteria](docs/PRODUCTION_READINESS_AUDIT.md).
