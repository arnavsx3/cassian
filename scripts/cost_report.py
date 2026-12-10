"""Price two runs of the same job and report the Spot saving.

Reads the job records from DynamoDB, takes each attempt's measured runtime and
placement, and prices it with the real hourly rate for the node type:
On-Demand from the AWS Price List API, Spot from the Spot price history over
the attempt's own time window (averaged across the region's zones). Each
worker runs on its own node, so an attempt costs its runtime times one node's
hourly price.

  uv run python scripts/cost_report.py --on-demand JOB-AAAA --spot JOB-BBBB

Writes reports/cost/<date>.md and .json.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
INSTANCE_TYPE = "m7i-flex.large"
LOCATIONS = {"us-east-1": "US East (N. Virginia)"}


def parse_time(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def runtime_hours(attempt: dict, now: datetime) -> float:
    started = parse_time(attempt.get("started_at"))
    if started is None:
        return 0.0
    ended = parse_time(attempt.get("ended_at")) or now
    return max(0.0, (ended - started).total_seconds()) / 3600


def mean_spot_price(history: list[dict]) -> float:
    """Average the Spot price points returned for the attempt's window."""
    prices = [float(point["SpotPrice"]) for point in history]
    if not prices:
        raise ValueError("No Spot price history for the attempt window")
    return sum(prices) / len(prices)


def price_job(job: dict, on_demand_rate: float, spot_rate_for, now: datetime) -> dict:
    """Return the job's cost by attempt, using the rate for each placement."""
    attempts = []
    for attempt in job["attempts"]:
        hours = runtime_hours(attempt, now)
        rate = spot_rate_for(attempt) if attempt["placement"] == "spot" else on_demand_rate
        attempts.append({
            "generation": attempt["generation"],
            "placement": attempt["placement"],
            "status": attempt["status"],
            "hours": round(hours, 5),
            "hourly_rate": round(rate, 5),
            "cost": round(hours * rate, 6),
        })
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "execution_policy": job["execution_policy"],
        "spot_interruptions": job["spot_interruption_count"],
        "attempts": attempts,
        "hours": round(sum(a["hours"] for a in attempts), 5),
        "cost": round(sum(a["cost"] for a in attempts), 6),
    }


def saving_percent(on_demand_cost: float, spot_cost: float) -> float:
    return round((1 - spot_cost / on_demand_cost) * 100, 1)


def render_markdown(report: dict) -> str:
    def job_rows(job: dict) -> list[str]:
        return [
            (
                f"| {a['generation']} | {a['placement']} | {a['status']} | "
                f"{a['hours'] * 60:.1f} min | ${a['hourly_rate']:.4f}/h | ${a['cost']:.5f} |"
            )
            for a in job["attempts"]
        ]

    on_demand, spot = report["on_demand_job"], report["spot_job"]
    method = (
        f"Node type `{report['instance_type']}` in `{report['region']}`. On-Demand "
        f"rate ${report['on_demand_rate']:.4f}/h from the AWS Price List API; Spot "
        "rates are the mean Spot price history over each attempt's window."
    )
    run_rows = [
        (
            f"| `{run['job_id']}` | {run['execution_policy']} | "
            f"{run['spot_interruptions']} | {run['hours'] * 60:.1f} min | "
            f"${run['cost']:.5f} |"
        )
        for run in (on_demand, spot)
    ]
    saving = (
        f"**Saving: {report['saving_percent']}%** of worker compute cost for the "
        "Spot-preferred run, including its interruption and the On-Demand fallback."
    )
    scope = (
        "Costs cover worker node time only. The EKS control plane, the On-Demand "
        "system nodes and storage cost the same for both runs and are excluded."
    )
    return "\n".join([
        f"# Cost comparison: {report['generated_at'][:10]}",
        "",
        method,
        "",
        "| Run | Policy | Spot interruptions | Worker time | Cost |",
        "| --- | --- | --- | --- | --- |",
        *run_rows,
        "",
        saving,
        "",
        "## Attempts",
        "",
        "| Generation | Placement | Status | Runtime | Rate | Cost |",
        "| --- | --- | --- | --- | --- | --- |",
        *job_rows(on_demand),
        *job_rows(spot),
        "",
        scope,
        "",
    ])


def on_demand_price(pricing: Any, region: str) -> float:
    response = pricing.get_products(
        ServiceCode="AmazonEC2",
        Filters=[
            {"Type": "TERM_MATCH", "Field": field, "Value": value}
            for field, value in {
                "instanceType": INSTANCE_TYPE,
                "location": LOCATIONS[region],
                "operatingSystem": "Linux",
                "tenancy": "Shared",
                "preInstalledSw": "NA",
                "capacitystatus": "Used",
            }.items()
        ],
    )
    product = json.loads(response["PriceList"][0])
    term = next(iter(product["terms"]["OnDemand"].values()))
    dimension = next(iter(term["priceDimensions"].values()))
    return float(dimension["pricePerUnit"]["USD"])


def main() -> None:
    import boto3

    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--on-demand", required=True, help="Job ID of the on_demand_only run.")
    parser.add_argument("--spot", required=True, help="Job ID of the spot_preferred run.")
    parser.add_argument("--environment", type=Path,
                        default=ROOT / ".cassian-local" / "environment.json")
    parser.add_argument("--report-dir", type=Path, default=ROOT / "reports" / "cost")
    args = parser.parse_args()

    environment = json.loads(args.environment.read_text())
    region = environment["region"]
    dynamodb = boto3.client("dynamodb", region_name=region)
    ec2 = boto3.client("ec2", region_name=region)
    # The Price List API is served from us-east-1.
    rate = on_demand_price(boto3.client("pricing", region_name="us-east-1"), region)

    def load(job_id: str) -> dict:
        item = dynamodb.get_item(
            TableName=environment["dynamodb_table"],
            Key={"job_id": {"S": job_id}},
            ConsistentRead=True,
        )["Item"]
        return json.loads(item["payload"]["S"])

    def spot_rate(attempt: dict) -> float:
        start = parse_time(attempt["started_at"])
        end = parse_time(attempt.get("ended_at")) or datetime.now(UTC)
        history = ec2.describe_spot_price_history(
            InstanceTypes=[INSTANCE_TYPE],
            ProductDescriptions=["Linux/UNIX"],
            # Include the price already in effect when the attempt started.
            StartTime=start - timedelta(hours=1),
            EndTime=end,
        )["SpotPriceHistory"]
        return mean_spot_price(history)

    now = datetime.now(UTC)
    on_demand_job = price_job(load(args.on_demand), rate, spot_rate, now)
    spot_job = price_job(load(args.spot), rate, spot_rate, now)
    report = {
        "generated_at": now.isoformat(),
        "region": region,
        "instance_type": INSTANCE_TYPE,
        "on_demand_rate": rate,
        "on_demand_job": on_demand_job,
        "spot_job": spot_job,
        "saving_percent": saving_percent(on_demand_job["cost"], spot_job["cost"]),
    }
    args.report_dir.mkdir(parents=True, exist_ok=True)
    stem = args.report_dir / f"{now:%Y-%m-%d-%H%M}"
    stem.with_suffix(".json").write_text(json.dumps(report, indent=2) + "\n")
    stem.with_suffix(".md").write_text(render_markdown(report))
    print(f"Saving {report['saving_percent']}%; report written to {stem}.md")


if __name__ == "__main__":
    main()
