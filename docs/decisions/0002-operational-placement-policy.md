# ADR 0002: Use deterministic operational placement

- Status: Accepted
- Date: 2026-10-09

## Context

The prototype chooses an instance using a curated interruption-probability and
pricing catalogue. That data is not an AWS guarantee and makes the platform look
predictive without a trustworthy live model.

## Decision

Cassian exposes two policies: `spot_preferred` and `on_demand_only`. Spot-preferred
jobs start on the Spot node group and move to On-Demand after a configured number
of confirmed Spot interruptions. Scheduling within a node group is delegated to
Kubernetes and AWS capacity configuration.

## Consequences

- Placement is explainable, deterministic, and testable.
- Cost claims are based on observed runtime and documented estimates.
- The placement catalogue, risk strategy, and simulator can be retired after
  observability covers the same learning goals with real execution data.
