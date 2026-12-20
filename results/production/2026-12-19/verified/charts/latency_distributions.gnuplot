set terminal svg size 1080,640 dynamic enhanced font "sans,12"
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/latency_distributions.svg"
set title "Full-market book ECDF from bounded uniform retained samples"
set xlabel "Book service time (ns)"
set ylabel "Empirical cumulative probability"
set grid
set key outside
set logscale x; set yrange [0:1]
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/verified/charts/latency_distributions.dat" using 1:2 with linespoints title "n=131072 retained"
