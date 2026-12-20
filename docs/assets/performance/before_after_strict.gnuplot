set terminal svg size 1040,590 dynamic enhanced font 'sans-serif,13'
set output 'before_after_strict.svg'
set encoding utf8
set title "Before / after strict persistence\n{/=11 {/:Italic Same mode/batch/window/follower · 1,000 ticks each · sequential runs, storage variation remains}}" font ',17'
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
set ylabel 'Service latency (ms)'
set yrange [0:*]
plot 'before_after_strict.tsv' using ($1-0.17):3:xticlabels(2) with boxes ls 1 title 'p50', '' using ($1+0.17):4 with boxes ls 2 title 'p99'
