"""Fault injector registry: fault type -> module."""

from benchmark.faults import (
    config_error,
    duplicate_delivery,
    join_fanout,
    late_partition,
    null_rate_spike,
    schema_drift,
)

INJECTORS = {
    m.FAULT_TYPE: m
    for m in (schema_drift, null_rate_spike, duplicate_delivery, late_partition, join_fanout, config_error)
}
