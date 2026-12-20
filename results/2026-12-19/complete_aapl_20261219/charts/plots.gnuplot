set terminal svg size 1100,650 dynamic
set datafile separator ','
set key outside
set grid
set output '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/latency_distributions.svg'
set title 'Retained uniform-reservoir empirical latency CDFs'
set xlabel 'Microseconds (includes instrumentation)'
set ylabel 'Cumulative probability'
set logscale x
plot '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/itch_parse_cdf.csv' using 1:2 with lines title 'itch_parse', '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/book_combined_cdf.csv' using 1:2 with lines title 'book_combined', '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/tick_to_trade_order_ready_cdf.csv' using 1:2 with lines title 'tick_to_trade_order_ready'
unset logscale x
set output '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/throughput_vs_load.svg'
set title 'Cached historical prefix: observed versus intended rate'
set xlabel 'Intended messages/second'
set ylabel 'Processed messages/second'
plot '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/load.csv' using 1:2 with points title 'Independent cached trials', x with lines title 'Offered rate'
set output '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/latency_vs_load.svg'
set title 'Cached prefix: queue-inclusive p99 versus offered rate'
set ylabel 'p99 microseconds'
plot '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/load.csv' using 1:3 with points title 'Intended arrival to encoded order/no-order completion'
set output '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/book_events.svg'
set title 'Historical order book mutation by event'
set xlabel 'Event type'
set ylabel 'Nanoseconds'
set style data histograms
set style histogram clustered gap 1
set style fill solid 0.8
plot '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/book_events.csv' using 2:xtic(1) title 'p50', '' using 3 title 'p99'
set style data lines
set output '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/optimization.svg'
set title 'Median of per-run p50 values, same full-file workload'
set xlabel 'Component'
set ylabel 'Nanoseconds'
set style data histograms
plot '/home/shiv/Pulse-Order/results/local/complete_aapl_20261219/charts/optimization.csv' using 2:xtic(1) title 'Default order allocator', '' using 3 title 'Pooled order allocator'
