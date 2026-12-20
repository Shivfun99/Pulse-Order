set terminal svg size 1100,650 dynamic
set datafile separator ','
set key outside
set grid
set output '/home/shiv/Pulse-Order/results/local/complete_supplement_20261219/charts/throughput_vs_load.svg'
set title 'Cached historical prefix: observed versus intended rate'
set xlabel 'Intended messages/second'
set ylabel 'Processed messages/second'
plot '/home/shiv/Pulse-Order/results/local/complete_supplement_20261219/charts/load.csv' using 1:2 with points title 'Independent cached trials', x with lines title 'Offered rate'
set output '/home/shiv/Pulse-Order/results/local/complete_supplement_20261219/charts/latency_vs_load.svg'
set title 'Cached prefix: queue-inclusive p99 versus offered rate'
set ylabel 'p99 microseconds'
plot '/home/shiv/Pulse-Order/results/local/complete_supplement_20261219/charts/load.csv' using 1:3 with points title 'Intended arrival to encoded order/no-order completion'
