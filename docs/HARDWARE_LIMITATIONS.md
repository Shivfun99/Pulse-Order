# Hardware and infrastructure limitations

The baseline machine is an ASUS TUF Gaming A15 FA506NCG, Ryzen 7 7445HS (six
cores/twelve threads), about 14 GiB RAM and Realtek RTL8168H/r8169 Ethernet.
The existing reports contain exact kernel/compiler/BIOS details and source data.

The current workspace/state directories reside on ext4 `/dev/sda2`, on the
USB-connected ZEB-SD13 device. The internal WD NVMe is a different device and was
not used for the reported persistence trials. Device transport/ROTA flags do not
prove its physical medium or power-loss protection. `/tmp` is tmpfs, so native
unit-test flushes there do not benchmark the USB device. No mount, partition or
storage-cache setting was changed.

The new read-only kernel `netdev DEV_GET` query reports **XDP feature mask 0**
for the current `r8169` driver: no advertised native XDP basic/redirect or AF_XDP
zero-copy. `ethtool -T` reports software timestamps and no PTP hardware clock;
sysfs exposes one RX and one TX queue. Channel queries are unsupported.
These are driver-advertised capabilities, not a new bound-socket I/O test.
`python3 -B scripts/network_capabilities.py --interface enp2s0` reproduces the
inventory without attaching XDP, changing a link or rebinding a driver. A denied
query is reported UNKNOWN. The [kernel AF_XDP documentation](https://docs.kernel.org/networking/af_xdp.html)
describes feature advertisement and bound-socket `XDP_OPTIONS` verification.

A firmware-required nonrelaxable direct IOMMU mapping blocks protected VFIO
attachment. The verified fallback is generic XDP / AF_XDP COPY, not native XDP,
zero-copy or direct NIC DMA. No IOMMU/firmware/DMA protections are disabled.
Hardware wire latency, one-way synchronized NIC timestamps and external exchange
execution remain unmeasured. The Wi-Fi/router/Ethernet RTT must not be halved.

The roughly 301 µs BPF-to-userspace handoff includes redirect/copy, queueing and
scheduling, not just kernel execution. Without trace/hardware evidence its
subcomponents cannot be separated by subtracting published percentiles.
Capabilities and supported fallback must be reported explicitly. Higher CPU
polling and timer relocation require fresh privileged measurements; no host
network change is part of the production validation runner.

Source inspection found a `poll(fd, 1, 10)` empty-ring wait (10 ms timeout) and
32-descriptor receive batches. Wakeup/scheduling, copying and batching are possible
contributors, not measured explanations of the 301 us handoff. This work did not
rerun the privileged AF_XDP path or establish native XDP, zero-copy, hardware
timestamps or additional-queue support. Generic/copy is still reported explicitly.

One laptop cannot establish independent multi-host or geographic fault tolerance.
Power-loss/storage durability, external clock synchronization and official
exchange certification require additional evidence/infrastructure. perf counter
restrictions and absent scanners are reported rather than bypassed.
