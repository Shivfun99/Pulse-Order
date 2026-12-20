set terminal svg size 1100,550 noenhanced
set output "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/recovery_failover.svg"
set datafile separator '\t'
set title "Local shared-storage gated takeover after prior failure timeout (no multihost claim)"
set ylabel "Takeover milliseconds"
set grid ytics
set key off
set style fill solid 0.75
set boxwidth 0.65
set xtics rotate by -30
set bmargin 10
plot "/home/shiv/Pulse-Order/results/production/2026-12-19/improvement_204715/charts/recovery_failover.tsv" using 0:2:xticlabels(1) with boxes
