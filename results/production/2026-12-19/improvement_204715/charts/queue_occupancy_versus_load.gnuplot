set terminal svg size 1100,550 noenhanced
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/queue_occupancy_versus_load.svg"
set datafile separator '\t'
set title "Preserved native SPSC benchmark: NOT a new durable-load sweep"
set ylabel "Peak queue events"
set grid ytics
set key off
set xlabel "Offered native events per second"
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/queue_occupancy_versus_load.tsv" using 1:2 with linespoints
