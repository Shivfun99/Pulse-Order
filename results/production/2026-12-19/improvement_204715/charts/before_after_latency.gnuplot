set terminal svg size 1100,550 noenhanced
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/before_after_latency.svg"
set datafile separator '\t'
set title "FULL durable tick-to-fill: repeated shared-laptop trials"
set ylabel "Nanoseconds (timer overhead included)"
set grid ytics
set key off
set style fill solid 0.75
set boxwidth 0.65
set xtics rotate by -30
set bmargin 10
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/before_after_latency.tsv" using 0:2:xticlabels(1) with boxes
