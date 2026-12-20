cmake_minimum_required(VERSION 3.22)

project(PulseBook
    VERSION 1.0.0
    LANGUAGES CXX
)

option(PULSEBOOK_ENABLE_DPDK "Build DPDK applications and benchmarks" ON)
option(PULSEBOOK_BUILD_BENCHMARKS "Build latency benchmark executables" ON)
option(PULSEBOOK_ENABLE_AF_XDP "Build the selective AF_XDP generic/copy probe" OFF)
option(PULSEBOOK_HARDENING "Enable production Linux compiler/linker hardening" OFF)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(CTest)

add_library(pulsebook_headers INTERFACE)

target_include_directories(pulsebook_headers INTERFACE
    ${PROJECT_SOURCE_DIR}/include
)

target_compile_features(pulsebook_headers INTERFACE
    cxx_std_20
)

if(PULSEBOOK_HARDENING AND CMAKE_SYSTEM_NAME STREQUAL "Linux" AND
   CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(pulsebook_headers INTERFACE -fstack-protector-strong)
    target_compile_definitions(pulsebook_headers INTERFACE
        $<$<CONFIG:Release>:_FORTIFY_SOURCE=3>
        $<$<CONFIG:RelWithDebInfo>:_FORTIFY_SOURCE=3>)
    target_link_options(pulsebook_headers INTERFACE
        -Wl,-z,relro,-z,now -Wl,-z,noexecstack)
endif()


function(pulsebook_enable_warnings target_name)
    target_compile_options(${target_name} PRIVATE
        -Wall
        -Wextra
        -Wpedantic
        -Werror
    )
endfunction()

function(pulsebook_add_test target_name source_file)
    if(BUILD_TESTING)
        add_executable(${target_name}
            ${PROJECT_SOURCE_DIR}/${source_file}
        )

        target_link_libraries(${target_name} PRIVATE
            pulsebook_headers
        )

        pulsebook_enable_warnings(${target_name})

        # Tests currently use assert(...); keep assertions enabled in Release builds.
        target_compile_options(${target_name} PRIVATE
            -UNDEBUG
        )

        add_test(
            NAME ${target_name}
            COMMAND ${target_name}
        )
    endif()
endfunction()

foreach(test_name IN ITEMS
    wire_market_data
    wire_order
    wire_invalid_packet
    ethernet_market_frame
    ethernet_order_frame
    engine_wire_adapter
    engine_scenarios
    latency_recorder
    engine_snapshot
    itch_replay
    order_manager
    local_exchange
    nic_probe_frame
    afxdp_filter
    historical_pipeline
    book_checkpoint
    binary_journal
    financial_account
    native_execution
    native_feed
    native_standby
    journal_snapshot
    price_time_exchange
    spsc_queue
    benchmark_statistics
    itch_packet_engine
    itch_decoder
)
    pulsebook_add_test(pulsebook_test_${test_name} tests/test_${test_name}.cpp)
endforeach()

if(BUILD_TESTING)
    find_package(Python3 COMPONENTS Interpreter QUIET)
    if(Python3_Interpreter_FOUND)
        add_test(NAME pulsebook_test_hardware_probe_guard
            COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_hardware_probe_guard.py)
        add_test(NAME pulsebook_test_afxdp_probe_guard
            COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_afxdp_probe_guard.py)
        add_test(NAME pulsebook_test_afxdp_veth_guard
            COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_afxdp_veth_guard.py)
    endif()
endif()

function(pulsebook_add_app target_name source_file)
    add_executable(${target_name} ${PROJECT_SOURCE_DIR}/${source_file})
    target_link_libraries(${target_name} PRIVATE pulsebook_headers ${ARGN})
    pulsebook_enable_warnings(${target_name})
    target_compile_options(${target_name} PRIVATE -O3)
endfunction()

pulsebook_add_app(pulsebook_itch_replay apps/pulsebook_itch_replay.cpp)
pulsebook_add_app(pulsebook_itch_sample apps/pulsebook_itch_sample.cpp)
pulsebook_add_app(pulsebook_historical_benchmark apps/pulsebook_historical_benchmark.cpp)
pulsebook_add_app(pulsebook_production_native apps/pulsebook_production_native.cpp)
pulsebook_add_app(pulsebook_journal_benchmark apps/pulsebook_journal_benchmark.cpp)
pulsebook_add_app(pulsebook_accounting_check apps/pulsebook_accounting_check.cpp)
pulsebook_add_app(pulsebook_snapshot_benchmark apps/pulsebook_snapshot_benchmark.cpp)
pulsebook_add_app(pulsebook_component_benchmark apps/pulsebook_component_benchmark.cpp)
pulsebook_add_app(pulsebook_itch_packet_check apps/pulsebook_itch_packet_check.cpp)
pulsebook_add_app(pulsebook_loopback_latency apps/pulsebook_loopback_latency.cpp)
pulsebook_add_app(pulsebook_load_benchmark apps/pulsebook_load_benchmark.cpp)
if(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|AMD64")
    pulsebook_add_app(pulsebook_cache_benchmark apps/pulsebook_cache_benchmark.cpp)
endif()
if(BUILD_TESTING AND Python3_Interpreter_FOUND)
    add_test(NAME pulsebook_test_accounting_reference
        COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_accounting_reference.py
            $<TARGET_FILE:pulsebook_accounting_check>)
    add_test(NAME pulsebook_test_native_differential
        COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_native_differential.py
            $<TARGET_FILE:pulsebook_production_native>)
    add_test(NAME pulsebook_test_native_recovery
        COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_native_recovery.py
            $<TARGET_FILE:pulsebook_production_native>)
    add_test(NAME pulsebook_test_itch_sample_export
        COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_itch_sample_export.py
            $<TARGET_FILE:pulsebook_itch_sample>)
    add_test(NAME pulsebook_test_benchmark_integration
        COMMAND ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_benchmark_integration.py
            $<TARGET_FILE:pulsebook_historical_benchmark> $<TARGET_FILE:pulsebook_load_benchmark>)
endif()
pulsebook_add_app(pulsebook_exchange_scenarios apps/pulsebook_exchange_scenarios.cpp)

if(BUILD_TESTING AND Python3_Interpreter_FOUND)
    add_test(NAME pulsebook_test_production_controls
        COMMAND ${CMAKE_COMMAND} -E env
            PULSE_PRODUCTION_NATIVE=$<TARGET_FILE:pulsebook_production_native>
            ${Python3_EXECUTABLE} -B ${PROJECT_SOURCE_DIR}/tests/test_production.py)
endif()

if(PULSEBOOK_ENABLE_AF_XDP)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(LIBXDP REQUIRED IMPORTED_TARGET libxdp>=1.2.2 libbpf>=1.0)
    find_program(PULSEBOOK_BPF_CLANG NAMES clang REQUIRED)
    add_custom_command(
        OUTPUT ${PROJECT_BINARY_DIR}/pulsebook_probe.bpf.o
        COMMAND ${PULSEBOOK_BPF_CLANG} -target bpf -O2 -g -D__BPF__ -Wall -Werror
            -I${PROJECT_SOURCE_DIR}/include -I/usr/include/${CMAKE_LIBRARY_ARCHITECTURE}
            -c ${PROJECT_SOURCE_DIR}/bpf/pulsebook_probe.bpf.c
            -o ${PROJECT_BINARY_DIR}/pulsebook_probe.bpf.o
        DEPENDS bpf/pulsebook_probe.bpf.c include/pulsebook/xdp/probe_filter.h
        VERBATIM)
    add_custom_target(pulsebook_afxdp_filter DEPENDS ${PROJECT_BINARY_DIR}/pulsebook_probe.bpf.o)
    pulsebook_add_app(pulsebook_afxdp_probe apps/pulsebook_afxdp_probe.cpp PkgConfig::LIBXDP)
    add_dependencies(pulsebook_afxdp_probe pulsebook_afxdp_filter)
endif()
if(BUILD_TESTING)
    add_test(NAME pulsebook_test_exchange_scenarios COMMAND pulsebook_exchange_scenarios)
endif()

# Raw-packet peers use Linux sockets and can build without DPDK.
pulsebook_add_app(pulsebook_afpacket_generator apps/pulsebook_afpacket_generator.cpp)
if(PULSEBOOK_BUILD_BENCHMARKS)
    pulsebook_add_app(pulsebook_afpacket_benchmark_generator
        apps/pulsebook_afpacket_benchmark_generator.cpp)
endif()

if(PULSEBOOK_ENABLE_DPDK)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(DPDK REQUIRED IMPORTED_TARGET libdpdk)

    pkg_get_variable(DPDK_LIBDIR libdpdk libdir)

    # Packaged PMDs may live in a versioned subdirectory of DPDK's libdir.
    file(GLOB DPDK_PMD_DIRECTORIES LIST_DIRECTORIES true
        "${DPDK_LIBDIR}/dpdk/pmds-*"
    )

    find_library(DPDK_NET_RING_LIBRARY
        NAMES rte_net_ring
        HINTS
            "${DPDK_LIBDIR}"
            ${DPDK_PMD_DIRECTORIES}
    )

    if(NOT DPDK_NET_RING_LIBRARY)
        message(FATAL_ERROR
            "Could not find librte_net_ring required for virtual Ring PMD executables.")
    endif()

    message(STATUS "DPDK Ring PMD library: ${DPDK_NET_RING_LIBRARY}")

    get_filename_component(DPDK_NET_RING_DIRECTORY
        "${DPDK_NET_RING_LIBRARY}"
        DIRECTORY
    )

    function(pulsebook_link_ring_pmd target_name)
        target_link_libraries(${target_name} PRIVATE
            "${DPDK_NET_RING_LIBRARY}"
        )

        set_property(
            TARGET ${target_name}
            APPEND PROPERTY BUILD_RPATH "${DPDK_NET_RING_DIRECTORY}"
        )
    endfunction()

    # Virtual Ring PMD correctness validation.
    pulsebook_add_app(pulsebook_dpdk_nic_probe apps/pulsebook_dpdk_nic_probe.cpp PkgConfig::DPDK)

    pulsebook_add_app(
        pulsebook_dpdk_scenarios
        apps/pulsebook_dpdk_scenarios.cpp
        PkgConfig::DPDK
    )

    pulsebook_link_ring_pmd(pulsebook_dpdk_scenarios)

    set(PULSEBOOK_TEST_CPU "0" CACHE STRING "CPU used by the virtual DPDK correctness test")

    if(BUILD_TESTING)
        add_test(
            NAME pulsebook_test_dpdk_scenarios_virtual
            COMMAND pulsebook_dpdk_scenarios
                -l ${PULSEBOOK_TEST_CPU}
                --no-pci
                --no-huge
                --in-memory
                --mbuf-pool-ops-name=ring_mp_mc
                --file-prefix=pb_ctest_scenarios
        )
        set_tests_properties(pulsebook_test_dpdk_scenarios_virtual PROPERTIES
            TIMEOUT 30
        )
    endif()

    # Kernel-backed AF_PACKET functional engine.
    pulsebook_add_app(
        pulsebook_dpdk_afpacket_engine
        apps/pulsebook_dpdk_afpacket_engine.cpp
        PkgConfig::DPDK
    )

    if(PULSEBOOK_BUILD_BENCHMARKS)
        # Ring PMD latency baseline used for the published virtual result.
        pulsebook_add_app(
            pulsebook_dpdk_latency_benchmark
            apps/pulsebook_dpdk_latency_benchmark.cpp
            PkgConfig::DPDK
        )

        pulsebook_link_ring_pmd(pulsebook_dpdk_latency_benchmark)

        # Regime-specific Ring PMD benchmark.
        pulsebook_add_app(
            pulsebook_dpdk_regime_benchmark
            apps/pulsebook_dpdk_regime_benchmark.cpp
            PkgConfig::DPDK
        )

        pulsebook_link_ring_pmd(pulsebook_dpdk_regime_benchmark)

        # AF_PACKET / veth application-side latency benchmark.
        pulsebook_add_app(
            pulsebook_dpdk_afpacket_latency
            apps/pulsebook_dpdk_afpacket_latency.cpp
            PkgConfig::DPDK
        )
    endif()
endif()
