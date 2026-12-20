set terminal svg size 1100,550 noenhanced
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/durability_throughput.svg"
set datafile separator '\t'
set title "Standalone journal: flush-paced windows; not integrated orders/s"
set ylabel "Journal records per second"
set grid ytics
set key off
set logscale y 10
set style fill solid 0.75
set boxwidth 0.65
set xtics rotate by -30
set bmargin 10
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/durability_throughput.tsv" using 0:2:xticlabels(1) with boxes
