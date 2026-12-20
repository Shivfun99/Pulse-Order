set terminal svg size 1080,640 dynamic enhanced font "sans,12"
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/integrated_memory_over_time.svg"
set title "Full local tick-to-fill soak; process RSS high-water"
set xlabel "Elapsed seconds"
set ylabel "Peak RSS MiB"
set grid
set key outside

plot "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/integrated_memory_over_time.dat" using 1:2 with linespoints title "integrated Python process (native child separate)"
