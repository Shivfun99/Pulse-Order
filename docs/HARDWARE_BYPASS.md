> Current reference: [DPDK implementation status](architecture/DPDK.md). This operating guide retains its guarded commands and historical evidence.

# Realtek hardware bypass probe

This diagnostic tests the wired NIC's native DPDK RX/TX path. It uses the laptop's Wi-Fi interface as a peer through the router, so a second computer is not required. The Wi-Fi side uses Linux networking; only the wired NIC is bound to VFIO and driven by DPDK.

The current target is the Realtek RTL8168 at `0000:02:00.0` (`enp2s0`), with Wi-Fi peer `wlp3s0`. The native `net_r8169` PMD must be installed. Readiness checks require the wired NIC to have carrier, its own IOMMU group, no mandatory direct-mapping reservation, an active NetworkManager connection and a separate working Wi-Fi default route.

## Observed firmware blocker on this laptop

The first physical attempt on 18 December 2026 bound the device to `vfio-pci`, but DPDK failed at `VFIO_GROUP_SET_CONTAINER` with error 22. The kernel log identified the reason: firmware requires a mandatory 1:1 IOMMU mapping for the NIC. Group 15 contains a non-relaxable `direct` region at `0x95d33000–0x95d34fff`. Linux rejects VFIO DMA ownership for such a device, even when its IOMMU group contains no other devices. PMD family support and an isolated group alone are insufficient.

The current script checks `reserved_regions` before changing drivers or networking and stops on a `direct` reservation. `direct-relaxable`, MSI and other reserved regions are distinguished from that restriction. With the observed firmware requirement, another run will stop at preflight. This path needs a firmware/platform resolution or a different compatible device before hardware testing can continue. It does not enable unsafe no-IOMMU mode or ignore firmware mapping requirements.

A separate [AF_XDP generic/copy diagnostic](AF_XDP_PROBE.md) retains the Linux driver and IOMMU ownership. It tests selective packet redirection without VFIO, while still using kernel SKBs and copies. Its 19 December 2026 physical run verified 97 of 100 echo probes with reconciled AF_XDP RX/TX and successful network postchecks. That result does not resolve the native DPDK blocker or measure latency.

The original run also reported `RESTORATION_FAILED`: the script tried to reactivate the saved NetworkManager UUID immediately after PCI rebinding, before the profile reappeared. Subsequent inspection confirmed the original `r8169` driver, connection UUID, link and IP address were restored. Recovery now waits/retries for up to 30 seconds, recognizes an already reconnected profile and records driver/network restoration separately. It preserves the original probe failure if recovery also fails. The source of the kernel restriction is the [Linux IOMMU direct-mapping check](https://github.com/torvalds/linux/blob/master/drivers/iommu/iommu.c).

## Build and check

```bash
cmake --build build --parallel --target pulsebook_dpdk_nic_probe
python3 -B scripts/hardware_bypass_probe.py
```

Without `--run`, this only reads readiness information and pings the Wi-Fi gateway. It does not change drivers or network settings. Keep the Ethernet cable connected and Wi-Fi enabled.

Run the hardware test from your normal terminal, where sudo can ask for authentication:

```bash
sudo python3 -B scripts/hardware_bypass_probe.py --run
```

The script temporarily disconnects the wired NetworkManager profile and binds that NIC to `vfio-pci`. Existing connections using the wired interface may break during the test; Wi-Fi stays connected. It does not enable unsafe no-IOMMU mode, alter boot configuration or reserve system hugepages. The bounded DPDK process uses 64 MiB with ordinary pages and IOVA VA mapping.

## How the proof works

1. Start `pulsebook_dpdk_nic_probe` with only the target PCI device allowed. The binary requires the native `net_r8169` driver and a physical link.
2. Send 100 small, unicast, experimental-EtherType frames from Wi-Fi to the wired NIC through the router. Each has a per-run random token and a sequence number.
3. On the wired NIC, DPDK echoes only frames with the expected destination/source MAC, EtherType, marker and token. Other LAN traffic is discarded rather than reflected.
4. Validate the returned token, sequence and MAC addresses at the Wi-Fi peer. Report unique validated echoes alongside DPDK RX/TX counters and the driver binding.
5. Stop DPDK and restore the original `r8169` driver and saved NetworkManager profile. The script attempts restoration on normal exit, failures, Ctrl-C and SIGTERM.

Logs go to `results/local/hardware_<timestamp>_<pid>/`. `dpdk.log` contains the PMD/device/link information and counters; `summary.json` records the binding, peer results, error details and separate driver/network restoration status. Failures also attempt to capture device-specific kernel messages in `kernel.log`. Output is returned to the invoking user's ownership. A preflight rejection creates no run directory and changes no network settings.

`HARDWARE_RX_TX_VERIFIED` requires the native application to succeed and at least one matching returned frame to be validated by the peer. It establishes that tagged packets crossed the wired NIC's DPDK RX/TX path. It does not promise all 100 probes will return; inspect the validated count. If there are no matching returns, the result remains `INCOMPLETE`. Wi-Fi client isolation, VLAN separation or a router that filters the experimental EtherType can prevent this topology from working even when the NIC's PMD can initialize. Inspect the logs before drawing a conclusion.

This is an I/O diagnostic. It does not execute the trading strategy, reconstruct ITCH, measure processing/wire/round-trip latency or connect to Nasdaq. A verified probe is the first hardware milestone; a separately instrumented trading workload is needed for a hardware packet-to-order latency claim. The earlier Ring PMD and AF_PACKET latency results retain their original measurement boundaries.

## Recovery

The script cannot restore after a power loss or SIGKILL. If it reports `RESTORATION_FAILED`, stop any remaining probe process, then restore the device from your terminal:

```bash
sudo dpdk-devbind.py --bind=r8169 0000:02:00.0
sudo nmcli device connect enp2s0
```

The exact original connection UUID is also recorded in `summary.json`. No persistent VFIO binding is installed.

Driver and binding behavior follow the official [R8169 PMD documentation](https://doc.dpdk.org/guides-25.11/nics/r8169.html) and [DPDK Linux/VFIO guide](https://doc.dpdk.org/guides-25.11/linux_gsg/linux_drivers.html).
