set terminal svg size 1040,590 dynamic enhanced font 'sans-serif,13'
set output 'historical_throughput.svg'
set encoding utf8
set title "Full-market historical replay throughput\n{/=11 {/:Italic 268,744,780 records/run · uninstrumented · file/book/strategy path, not durable trading throughput}}" font ',17'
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
set ylabel 'Million records/s'
set yrange [0:1.7]
plot 'historical_throughput.tsv' using 1:3:xticlabels(2) with boxes ls 1 title 'Records per second'
