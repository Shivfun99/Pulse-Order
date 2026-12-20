set terminal svg size 1100,550 noenhanced
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/latency_contribution.svg"
set datafile separator '\t'
set title "cProfile exclusive-time categories over the entire instrumented run (includes waits)"
set ylabel "Instrumented exclusive seconds"
set grid ytics
set key off
set style fill solid 0.75
set boxwidth 0.65
set xtics rotate by -30
set bmargin 10
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/latency_contribution.tsv" using 0:2:xticlabels(1) with boxes
