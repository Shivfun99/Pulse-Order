set terminal svg size 1080,640 dynamic enhanced font "sans,12"
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/performance_scope_comparison.svg"
set title "Different timing boundaries: no causal overhead or live latency claim"
set xlabel "1 native baseline order-ready; 2 durable admission; 3 durable tick-to-fill"
set ylabel "Median latency (ns)"
set grid
set key outside
set logscale y; set xtics 1
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/performance_scope_comparison.dat" using 1:2 with linespoints title "scope median"
