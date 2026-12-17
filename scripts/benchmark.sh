#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./scripts/benchmark.sh [--all | --afpacket] [--cpus 0,2]
                              [--build-dir PATH] [--output-dir PATH]

Build Release binaries, run correctness tests, then measure latency.
Default: Ring PMD baseline and NO_SIGNAL / BUY / SELL regimes.
  --all          Also run AF_PACKET over a temporary pb_peer <-> pb_eng pair.
  --afpacket     Run only AF_PACKET latency after correctness tests.
  --cpus LIST    Comma-separated engine CPUs (default: first allowed CPU).
  --build-dir    Build directory (default: build).
  --output-dir   Log directory (default: results/local/<timestamp>).

AF_PACKET requires sudo, iproute2 and the DPDK AF_PACKET PMD. Existing
pb_peer / pb_eng interfaces must be removed before running this script.
EOF
}

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

project_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$project_dir"
allowed_cpus=$(awk '/Cpus_allowed_list/ {print $2}' /proc/self/status)
cpu_list=${allowed_cpus%%[-,]*}
build_dir="$project_dir/build"
output_dir="$project_dir/results/local/$(date +%Y%m%d_%H%M%S)_$$"
run_ring=true
run_afpacket=false

while (($#)); do
    case "$1" in
        --all) run_ring=true; run_afpacket=true; shift ;;
        --afpacket) run_ring=false; run_afpacket=true; shift ;;
        --cpus|--build-dir|--output-dir)
            (($# >= 2)) || fail "$1 requires a value"
            case "$1" in
                --cpus) cpu_list=$2 ;;
                --build-dir) build_dir=$2 ;;
                --output-dir) output_dir=$2 ;;
            esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "Unknown option: $1" ;;
    esac
done

[[ "$cpu_list" =~ ^[0-9]+(,[0-9]+)*$ ]] || fail 'Use CPU numbers such as --cpus 0,2'
IFS=, read -r -a cpus <<< "$cpu_list"
for cpu in "${cpus[@]}"; do
    taskset -c "$cpu" true || fail "CPU $cpu is unavailable; allowed CPUs: $allowed_cpus"
done

mkdir -p -- "$output_dir"
output_dir=$(cd -- "$output_dir" && pwd)

cmake -S "$project_dir" -B "$build_dir" \
    -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON \
    -DPULSEBOOK_ENABLE_DPDK=ON -DPULSEBOOK_BUILD_BENCHMARKS=ON \
    -DPULSEBOOK_TEST_CPU="${cpus[0]}"
cmake --build "$build_dir" --parallel
build_dir=$(cd -- "$build_dir" && pwd)
ctest --test-dir "$build_dir" --output-on-failure | tee "$output_dir/tests.txt"

{
    date -Is
    uname -a
    c++ --version
    pkg-config --modversion libdpdk
    lscpu
    printf '\nEngine CPUs: %s\nAllowed CPUs: %s\n' "$cpu_list" "$allowed_cpus"
} > "$output_dir/environment.txt"

eal_args=(--no-pci --no-huge --in-memory --no-telemetry --mbuf-pool-ops-name=ring_mp_mc)
if "$run_ring"; then
    for cpu in "${cpus[@]}"; do
        for benchmark in latency regime; do
            printf '\nRunning Ring PMD %s benchmark on CPU %s\n' "$benchmark" "$cpu"
            timeout --kill-after=5s 120s \
                "$build_dir/pulsebook_dpdk_${benchmark}_benchmark" \
                -l "$cpu" "${eal_args[@]}" --file-prefix="pb_${benchmark}_${cpu}_$$" \
                2>&1 | tee "$output_dir/ring_${benchmark}_cpu${cpu}.txt"
        done
    done
fi

if "$run_afpacket"; then
    command -v ip >/dev/null || fail 'AF_PACKET needs iproute2'
    for interface in pb_peer pb_eng; do
        if ip link show dev "$interface" >/dev/null 2>&1; then
            fail "$interface already exists. Remove the old test pair with ./scripts/level3/remove_veth_afpacket.sh"
        fi
    done

    dpdk_libdir=$(pkg-config --variable=libdir libdpdk)
    afpacket_lib=$(find "$dpdk_libdir" -name librte_net_af_packet.so -print -quit)
    [[ -n "$afpacket_lib" ]] || fail "AF_PACKET PMD not found under $dpdk_libdir"

    privileged=()
    if ((EUID != 0)); then
        sudo -v || fail 'AF_PACKET needs sudo authentication. Run sudo -v in a terminal, then retry.'
        privileged=(sudo -n)
    fi

    pair_created=false
    engine_pid=''
    cleanup() {
        local status=$?
        trap - EXIT
        if [[ -n "$engine_pid" ]]; then
            "${privileged[@]}" kill -TERM "$engine_pid" 2>/dev/null || true
            wait "$engine_pid" 2>/dev/null || true
        fi
        if "$pair_created"; then
            "${privileged[@]}" ip link delete dev pb_peer || true
        fi
        exit "$status"
    }
    trap cleanup EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM

    # Own only this test pair; never replace an existing interface.
    "${privileged[@]}" ip link add name pb_peer type veth peer name pb_eng
    pair_created=true
    "${privileged[@]}" ip link set dev pb_peer address 02:00:00:00:00:10
    "${privileged[@]}" ip link set dev pb_eng address 02:00:00:00:00:20
    "${privileged[@]}" ip link set dev pb_peer up
    "${privileged[@]}" ip link set dev pb_eng up

    for cpu in "${cpus[@]}"; do
        engine_log="$output_dir/afpacket_latency_cpu${cpu}.txt"
        printf '\nRunning AF_PACKET benchmark on CPU %s\n' "$cpu"
        "${privileged[@]}" timeout --kill-after=5s 620s \
            "$build_dir/pulsebook_dpdk_afpacket_latency" \
            -l "$cpu" "${eal_args[@]}" \
            -d "$afpacket_lib" \
            --vdev='eth_af_packet0,iface=pb_eng,qpairs=1,qdisc_bypass=1' \
            --file-prefix="pb_af_${cpu}_$$" > "$engine_log" 2>&1 &
        engine_pid=$!

        # The engine flushes this line only after configuring its port and pool.
        ready=false
        for ((attempt = 0; attempt < 150; ++attempt)); do
            if grep -q 'Waiting for benchmark generator' "$engine_log"; then
                ready=true
                break
            fi
            if ! kill -0 "$engine_pid" 2>/dev/null; then
                cat "$engine_log" >&2
                fail 'AF_PACKET engine exited before it was ready'
            fi
            sleep 0.1
        done
        "$ready" || fail "AF_PACKET engine startup timed out; see $engine_log"

        "${privileged[@]}" timeout --kill-after=5s 610s \
            "$build_dir/pulsebook_afpacket_benchmark_generator" pb_peer \
            2>&1 | tee "$output_dir/afpacket_generator_cpu${cpu}.txt"
        wait "$engine_pid" || { cat "$engine_log" >&2; fail 'AF_PACKET engine failed'; }
        engine_pid=''
        cat "$engine_log"
    done
fi

printf '\nAll requested benchmarks passed. Logs: %s\n' "$output_dir"
