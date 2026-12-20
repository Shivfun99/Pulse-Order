set terminal svg size 1040,590 dynamic enhanced font 'sans-serif,13'
set output 'throughput_latency.svg'
set encoding utf8
set title "Paced achieved rate versus queue-inclusive p99\n{/=11 {/:Italic Two confirmations/mode · finite operating points, not maximum capacities · ≥1,000 samples each}}" font ',17'
set border 3 lc rgb '#8896a7'
set tics nomirror
set grid ytics lc rgb '#e2e8f0'
set key outside top center horizontal
set lmargin 12
set rmargin 5
set bmargin 8
set style line 1 lc rgb '#2563eb' lw 2.5 pt 7 ps 0.8
set style line 2 lc rgb '#d97706' lw 2.5 pt 5 ps 0.8
set style line 3 lc rgb '#0f766e' lw 2.5 pt 9 ps 0.8
set style line 4 lc rgb '#7c3aed' lw 2.5 pt 11 ps 0.8
set style fill solid 0.85 border -1
set boxwidth 0.32
set datafile separator '\t'
set logscale xy
set xrange [10:2000]
set yrange [0.07:50]
set xlabel 'Achieved hedged ticks/s (log scale)'
set ylabel 'Scheduled arrival to fill p99 (ms, log scale)'
plot 'throughput_latency.tsv' using 1:(strcol(3) eq 'memory' ? $2 : 1/0) with points ls 1 title 'memory', 'throughput_latency.tsv' using 1:(strcol(3) eq 'strict' ? $2 : 1/0) with points ls 2 title 'strict', 'throughput_latency.tsv' using 1:(strcol(3) eq 'group' ? $2 : 1/0) with points ls 3 title 'group', 'throughput_latency.tsv' using 1:(strcol(3) eq 'async' ? $2 : 1/0) with points ls 4 title 'async'
