set terminal svg size 1100,550 noenhanced
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/memory_over_time.svg"
set datafile separator '\t'
set title "Controlled synthetic soak: parent + native child RSS (not leak certification)"
set ylabel "Process tree RSS MiB"
set grid ytics
set key off
set xlabel "Elapsed seconds"
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/memory_over_time.tsv" using 1:2 with linespoints
