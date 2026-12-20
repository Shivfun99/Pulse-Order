set terminal svg size 1080,640 dynamic enhanced font "sans,12"
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/queue_occupancy.svg"
set title "Native 8192-entry queue: high-water mark per trial"
set xlabel "Offered events/s (millions)"
set ylabel "Peak queue entries"
set grid
set key outside
set yrange [0:9000]
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/queue_occupancy.dat" using 1:6 with linespoints title "peak entries"
