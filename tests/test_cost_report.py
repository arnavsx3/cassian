import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cost_report

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)


def attempt(generation, placement, status, started, ended):
    return {"generation": generation, "placement": placement, "status": status,
            "started_at": started, "ended_at": ended}


def job(job_id, policy, interruptions, attempts):
    return {"job_id": job_id, "status": "COMPLETED", "execution_policy": policy,
            "spot_interruption_count": interruptions, "attempts": attempts}


ON_DEMAND = job("JOB-OD", "on_demand_only", 0, [
    attempt(1, "on_demand", "succeeded", "2026-12-12T10:00:00+00:00", "2026-12-12T11:00:00+00:00"),
])
SPOT = job("JOB-SPOT", "spot_preferred", 1, [
    attempt(1, "spot", "interrupted", "2026-12-12T10:00:00+00:00", "2026-12-12T10:45:00+00:00"),
    attempt(2, "on_demand", "succeeded", "2026-12-12T10:45:00+00:00", "2026-12-12T11:00:00+00:00"),
])


def test_each_attempt_is_priced_at_its_placement_rate() -> None:
    priced = cost_report.price_job(SPOT, 0.10, lambda _: 0.04, NOW)

    assert [a["cost"] for a in priced["attempts"]] == [0.03, 0.025]
    assert priced["cost"] == 0.055
    assert priced["hours"] == 1.0


def test_saving_includes_the_interruption_and_fallback() -> None:
    on_demand = cost_report.price_job(ON_DEMAND, 0.10, lambda _: 0.04, NOW)
    spot = cost_report.price_job(SPOT, 0.10, lambda _: 0.04, NOW)

    assert cost_report.saving_percent(on_demand["cost"], spot["cost"]) == 45.0


def test_spot_rate_is_the_mean_of_the_window() -> None:
    history = [{"SpotPrice": "0.0300"}, {"SpotPrice": "0.0500"}]

    assert cost_report.mean_spot_price(history) == 0.04


def test_on_demand_rate_is_read_from_the_price_list() -> None:
    product = {"terms": {"OnDemand": {"t": {"priceDimensions": {
        "d": {"pricePerUnit": {"USD": "0.0958"}}}}}}}

    class Pricing:
        def get_products(self, **_):
            return {"PriceList": [json.dumps(product)]}

    assert cost_report.on_demand_price(Pricing(), "us-east-1") == 0.0958


def test_report_states_the_saving_and_method() -> None:
    on_demand = cost_report.price_job(ON_DEMAND, 0.10, lambda _: 0.04, NOW)
    spot = cost_report.price_job(SPOT, 0.10, lambda _: 0.04, NOW)
    text = cost_report.render_markdown({
        "generated_at": NOW.isoformat(), "region": "us-east-1",
        "instance_type": "m7i-flex.large", "on_demand_rate": 0.10,
        "on_demand_job": on_demand, "spot_job": spot, "saving_percent": 45.0,
    })

    assert "**Saving: 45.0%**" in text
    assert "Spot price history" in text
