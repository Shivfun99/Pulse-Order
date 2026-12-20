set terminal svg size 1040,590 dynamic enhanced font 'sans-serif,13'
set output 'soak_stability.svg'
set encoding utf8
set title "Final strict soak delivery and sampled backlog\n{/=11 {/:Italic 900.230 s · 4 ticks/s · 3,601 completed, 0 rejected, peak queue 1 · 786 queue windows}}" font ',17'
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
set xlabel 'Elapsed seconds'
set ylabel 'Cumulative hedged ticks'
set y2label 'Queued ticks'
set y2range [0:2]
set y2tics 1
set yrange [0:*]
plot 'soak_stability.tsv' using 1:2 with lines ls 2 title 'Offered', '' using 1:3 with lines ls 1 title 'Completed', '' using 1:4 axes x1y2 with lines ls 3 title 'Sampled queue'
