# Exchange certification readiness package

This repository is not exchange certified or approved for live use.

The local package consists of the protocol support matrix, specification links,
local golden fixtures, binary framing/session tests, order/cancel/fill fixtures,
duplicate/cursor tests, randomized accounting, crash/snapshot corruption tests,
local fencing evidence, risk tests and operating runbooks.

Before official certification: complete all required OUCH attributes and lifecycle
messages, authorized transport/session
integration, sequence/retransmission/snapshot infrastructure, external reconciliation,
and the relevant exchange's exact test cases. Local shape checks are not evidence
that all semantic combinations conform.

Durable local venue replay and missing-response recovery are implemented and
tested. They do not provide a remote exchange's authoritative reconciliation
service or official recovery certification.

Actual certification requires exchange-provided test connectivity/credentials,
exchange approval and execution of official certification scenarios. Real deployment
also requires independent security review, compliance review, operational ownership,
network/clock/failover validation and production approval. These are externally
blocked acceptance gates and are retained in the score denominator. Specialized
NICs/timestamp equipment are required for currently blocked hardware objectives.
