set terminal svg size 1100,550 noenhanced
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/native_versus_durable.svg"
set datafile separator '\t'
set title "Different scopes: isolated native kernels vs complete Python FULL durable simulation"
set ylabel "Nanoseconds (timer overhead included)"
set grid ytics
set key off
set logscale y 10
set style fill solid 0.75
set boxwidth 0.65
set xtics rotate by -30
set bmargin 10
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/native_versus_durable.tsv" using 0:2:xticlabels(1) with boxes
