# Security scope and threat model

Default mode is simulation. There is no live exchange transport implementation
or configured live endpoint. The engine runs unprivileged. Native probe setup
and driver changes are separate explicit tools; this validation never changes
IOMMU, DMA, BIOS, IRQ, CPU governor or host routes.

The control plane binds only an owner-only Unix socket in the private state
directory. SO_PEERCRED authenticates the peer UID, and filesystem permissions
restrict access. The trusted boundary is the account owning the engine; code
running as that UID can control it. There is no Internet HTTP listener.
Administrative operations are allowlisted, size/time bounded and structured;
request bodies, positions and credentials are omitted from access logs.
Export metrics through an explicitly secured local collector if required.

Malformed packet lengths/types, inconsistent sessions, quantity/price overflow,
conflicting feed copies and unknown financial identities reject or halt. Queues,
reorder windows, native command lines, protocol batches, retained orders,
instruments, strategies, execution identities, event counts and database pages
have explicit ceilings. File symlinks and nonprivate state directories are refused.
Persistence/resource failure gates admission. Snapshot trust is filesystem-owner
trust; checksums do not authenticate hostile storage content.

Production CMake hardening enables stack protection, Release FORTIFY=3, RELRO,
eager binding and nonexecutable stack on Linux GCC/Clang. Benchmark presets keep
the earlier instrumentation configuration distinct. No compiler/sanitizer failures
are to be suppressed to inflate readiness. Python control logic is not covered by
C++ sanitizers; its concurrency/fault tests are separate.

Native and financial snapshots are tested; remaining risks include prototype
protocol coverage, shared-storage failover, OS dependencies, filesystem/device fsync
honesty and owner-level compromise. Dependency inventory/SBOM is not a vulnerability
scan. No independent penetration test, exchange certification or compliance review
has occurred. See the final audit for actual scanner results and blockers.

Evidence includes readelf checks for PIE, RELRO, BIND_NOW, stack protection and
nonexecutable stack, an installed-package CycloneDX inventory, and Clang static
analysis of the native bridge with no diagnostics. These do not establish complete
static coverage or a clean CVE/security review. SQLite defensive settings, schema
allowlisting and input/page quotas reduce untrusted-storage exposure; private
snapshots still assume a trusted owner.
