import csv
import json
import os
from datetime import datetime
from io import StringIO
from typing import Any

import streamlit as st

from cassian.dashboard.client import CassianApiError, fetch_json


def format_currency(value: float | None) -> str:
    if value is None:
        return "Unavailable"
    return f"${value:,.4f}"


def format_timestamp(value: str | None) -> str:
    if not value:
        return "Not recorded"

    try:
        return datetime.fromisoformat(value).strftime(
            "%d %b %Y, %H:%M:%S UTC"
        )
    except ValueError:
        return value


def job_rows(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "Job ID": job["job_id"],
            "Status": job["status"],
            "Progress": f"{job['progress_percent']:.2f}%",
            "Processed": f"{job['processed_records']:,} / {job['total_records']:,}",
            "Checkpoints": job["checkpoint_count"],
            "Recoveries": job["recovery_count"],
            "Worker Type": job["worker_instance_type"] or "Not launched",
            "Placement": job["placement_strategy"] or "Not selected",
        }
        for job in jobs
    ]


def parse_simulation_file(file_name: str, content: bytes) -> list[dict[str, Any]]:
    decoded_content = content.decode("utf-8")

    if file_name.lower().endswith(".json"):
        payload = json.loads(decoded_content)
        if not isinstance(payload, list):
            raise ValueError("Simulation JSON must contain a list of result rows.")
        return [dict(row) for row in payload]

    if file_name.lower().endswith(".csv"):
        return list(csv.DictReader(StringIO(decoded_content)))

    raise ValueError("Upload a CSV or JSON simulation export.")


def render_styles() -> None:
    st.markdown(
        """
        <style>
        :root {
            --cassian-ink: #12212d;
            --cassian-blue: #005f73;
            --cassian-teal: #0a9396;
            --cassian-sand: #e9d8a6;
            --cassian-paper: #f7f4ed;
            --cassian-alert: #ae2012;
        }

        .stApp {
            background:
                radial-gradient(circle at 8% 3%, #e1f3ee 0, transparent 28rem),
                radial-gradient(circle at 93% 7%, #f7e6bc 0, transparent 24rem),
                var(--cassian-paper);
            color: var(--cassian-ink);
        }

        [data-testid="stMetric"] {
            background: rgba(255, 255, 255, 0.72);
            border: 1px solid rgba(18, 33, 45, 0.12);
            border-radius: 0.85rem;
            padding: 1rem;
        }

        .cassian-kicker {
            color: var(--cassian-teal);
            font-family: "IBM Plex Mono", monospace;
            font-size: 0.78rem;
            font-weight: 700;
            letter-spacing: 0.12em;
            text-transform: uppercase;
        }

        .cassian-title {
            color: var(--cassian-ink);
            font-family: Georgia, "Times New Roman", serif;
            font-size: 3rem;
            font-weight: 700;
            line-height: 1;
            margin: 0.25rem 0 0.6rem;
        }

        .cassian-subtitle {
            color: #48616f;
            font-size: 1.05rem;
            max-width: 46rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_job_details(job: dict[str, Any]) -> None:
    st.subheader(f"Job {job['job_id']}")

    progress = float(job["progress_percent"]) / 100
    st.progress(min(max(progress, 0.0), 1.0))
    st.caption(
        f"{job['processed_records']:,} of {job['total_records']:,} records processed"
    )

    status_col, checkpoint_col, recovery_col, worker_col = st.columns(4)
    status_col.metric("Status", job["status"])
    checkpoint_col.metric("Checkpoints", job["checkpoint_count"])
    recovery_col.metric("Recoveries", job["recovery_count"])
    worker_col.metric("Worker generation", job["worker_generation"])

    placement_col, cost_col = st.columns(2)
    with placement_col:
        st.markdown("**Placement Decision**")
        st.write(f"Strategy: `{job['placement_strategy'] or 'Not selected'}`")
        st.write(f"Instance type: `{job['placement_instance_type'] or 'Not selected'}`")
        st.write(f"Market: `{job['placement_market_type'] or 'Not selected'}`")
        st.write(f"Source: `{job['placement_source'] or 'Not recorded'}`")

    with cost_col:
        st.markdown("**Recovery and Cost**")
        st.write(
            f"Expected cost: `{format_currency(job['placement_expected_total_cost'])}`"
        )
        interruption_probability = job["placement_interruption_probability"]
        if interruption_probability is None:
            st.write("Interruption probability: `Unavailable`")
        else:
            st.write(
                "Interruption probability: "
                f"`{interruption_probability * 100:.4f}% per hour`"
            )
        st.write(f"Last heartbeat: `{format_timestamp(job['worker_heartbeat_at'])}`")

    if job["failure_reason"]:
        st.error(f"Failure reason: {job['failure_reason']}")

    if job["last_spot_interruption_at"]:
        st.warning(
            "Latest Spot interruption: "
            f"{job['last_spot_interruption_action'] or 'unknown action'} "
            f"at {format_timestamp(job['last_spot_interruption_at'])}"
        )


def main() -> None:
    st.set_page_config(
        page_title="Cassian Fleet Operations",
        page_icon="C",
        layout="wide",
    )
    render_styles()

    default_api_url = os.getenv("CASSIAN_API_URL", "http://127.0.0.1:8000")

    with st.sidebar:
        st.header("Control Plane")
        api_url = st.text_input("Cassian API URL", value=default_api_url)
        st.caption("The dashboard is read-only. It does not call AWS directly.")

        if st.button("Refresh data", use_container_width=True):
            st.rerun()

        st.divider()
        st.markdown("**Run locally**")
        st.code("uv run streamlit run dashboard/app.py", language="powershell")

    try:
        overview = fetch_json(base_url=api_url, path="/system/overview")
        jobs = fetch_json(base_url=api_url, path="/jobs")
    except CassianApiError as exc:
        st.error(str(exc))
        st.info("Start the API first with `uv run cassian`.")
        st.stop()

    st.markdown(
        '<div class="cassian-kicker">Spot Fleet Control Plane</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="cassian-title">Cassian Operations</div>', unsafe_allow_html=True
    )
    st.markdown(
        '<div class="cassian-subtitle">'
        "Live job state, resilient-worker health, and risk-aware placement decisions."
        "</div>",
        unsafe_allow_html=True,
    )
    st.caption(f"Overview generated: {format_timestamp(overview['generated_at'])}")

    primary_metrics = st.columns(5)
    primary_metrics[0].metric("Total jobs", overview["total_jobs"])
    primary_metrics[1].metric("Active jobs", overview["active_jobs"])
    primary_metrics[2].metric("Completed", overview["completed_jobs"])
    primary_metrics[3].metric("Active workers", overview["active_worker_count"])
    primary_metrics[4].metric(
        "Estimated placement cost",
        format_currency(overview["estimated_placement_cost"]),
    )

    resilience_metrics = st.columns(4)
    resilience_metrics[0].metric(
        "Fleet progress",
        f"{overview['processed_records_percent']:.2f}%",
    )
    resilience_metrics[1].metric("Checkpoints written", overview["total_checkpoints"])
    resilience_metrics[2].metric("Recoveries", overview["total_recoveries"])
    resilience_metrics[3].metric(
        "Spot interruptions",
        overview["total_spot_interruptions"],
    )

    st.divider()
    st.subheader("Fleet Jobs")

    all_statuses = sorted(overview["jobs_by_status"])
    selected_statuses = st.multiselect(
        "Filter by status",
        options=all_statuses,
        default=all_statuses,
    )
    filtered_jobs = [job for job in jobs if job["status"] in selected_statuses]

    st.dataframe(
        job_rows(filtered_jobs),
        hide_index=True,
        use_container_width=True,
    )

    if filtered_jobs:
        selected_job_id = st.selectbox(
            "Inspect a job",
            options=[job["job_id"] for job in filtered_jobs],
        )
        selected_job = next(
            job for job in filtered_jobs if job["job_id"] == selected_job_id
        )

        st.divider()
        render_job_details(selected_job)

    st.divider()
    st.subheader("Simulator Comparison")
    st.caption(
        "Upload a CSV or JSON exported by `cassian-simulate` to compare strategies."
    )

    uploaded_file = st.file_uploader(
        "Simulation result export",
        type=["csv", "json"],
        label_visibility="collapsed",
    )

    if uploaded_file is not None:
        try:
            simulation_rows = parse_simulation_file(
                uploaded_file.name,
                uploaded_file.getvalue(),
            )
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
            st.error(str(exc))
        else:
            st.dataframe(
                simulation_rows,
                hide_index=True,
                use_container_width=True,
            )


if __name__ == "__main__":
    main()
