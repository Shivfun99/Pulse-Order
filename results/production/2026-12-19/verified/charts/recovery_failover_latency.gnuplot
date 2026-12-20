set terminal svg size 1080,640 dynamic enhanced font "sans,12"
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/recovery_failover_latency.svg"
set title "Measured process recovery and gated local takeover; separate scenarios"
set xlabel "Scenario index (1-7 crash; 8-10 takeover)"
set ylabel "Elapsed milliseconds"
set grid
set key outside

plot "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/recovery_failover_latency.dat" using 1:2 with linespoints title "recovery/takeover"
