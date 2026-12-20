set terminal svg size 1080,640 dynamic enhanced font "sans,12"
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/throughput_vs_load.svg"
set title "Native cached load: offered and achieved"
set xlabel "Offered events/s (millions)"
set ylabel "Achieved events/s (millions)"
set grid
set key outside

plot "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/throughput_vs_load.dat" using 1:5 with linespoints title "achieved"
