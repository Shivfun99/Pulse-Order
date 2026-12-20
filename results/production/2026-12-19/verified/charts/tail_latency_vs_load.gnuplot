set terminal svg size 1080,640 dynamic enhanced font "sans,12"
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/tail_latency_vs_load.svg"
set title "Native cached load: one final trial/rate; overloaded points retained"
set xlabel "Offered events/s (millions)"
set ylabel "Intended-arrival latency (us)"
set grid
set key outside
set logscale y
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/tail_latency_vs_load.dat" using 1:2 with linespoints title "p99", "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/tail_latency_vs_load.dat" using 1:3 with linespoints title "p99.9", "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/tail_latency_vs_load.dat" using 1:4 with linespoints title "p99.99"
