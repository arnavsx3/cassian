import csv
import html
import json
import os
from datetime import datetime
from io import StringIO
from typing import Any

import streamlit as st

from cassian.dashboard.client import CassianApiError, fetch_json

STATUS_COLORS = {
    "SUBMITTING": "#94a3b8",
    "SUBMISSION_FAILED": "#fb7185",
    "QUEUED": "#60a5fa",
    "RUNNING": "#22d3ee",
    "INTERRUPTING": "#f59e0b",
    "RECOVERING": "#c084fc",
    "COMPLETED": "#34d399",
    "FAILED": "#fb7185",
    "ABANDONED": "#64748b",
}


def format_currency(value: float | None) -> str:
    if value is None:
        return "Unavailable"
    if abs(value) < 0.01:
        return f"${value:,.6f}"
    return f"${value:,.4f}"


def format_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} sec"
    return f"{seconds / 60:.1f} min"


def format_timestamp(value: str | None) -> str:
    if not value:
        return "Not recorded"

    try:
        return datetime.fromisoformat(value).strftime("%d %b %Y, %H:%M:%S UTC")
    except ValueError:
        return value


def format_status(status: str) -> str:
    return status.replace("_", " ").title()


def job_rows(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "Job ID": job["job_id"],
            "Status": format_status(job["status"]),
            "Progress": f"{job['progress_percent']:.2f}%",
            "Processed": f"{job['processed_records']:,} / {job['total_records']:,}",
            "Checkpoints": job["checkpoint_count"],
            "Recoveries": job["recovery_count"],
            "Worker Type": job["worker_instance_type"] or "Not launched",
            "Placement": job["placement_strategy"] or "Not selected",
            "Observed Runtime": format_duration(job["worker_runtime_seconds"]),
            "Observed Cost": format_currency(job["estimated_worker_compute_cost"]),
        }
        for job in jobs
    ]


def parse_simulation_file(file_name: str, content: bytes) -> list[dict[str, Any]]:
    decoded_content = content.decode("utf-8")

    if file_name.lower().endswith(".json"):
        payload = json.loads(decoded_content)

        if not isinstance(payload, list) or not all(
            isinstance(row, dict) for row in payload
        ):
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
            --canvas: #07111f;
            --panel: #0d1b2d;
            --panel-raised: #11253b;
            --line: #24425c;
            --text: #edf6ff;
            --muted: #92a8bd;
            --cyan: #22d3ee;
            --green: #34d399;
            --amber: #f59e0b;
            --red: #fb7185;
        }

        .stApp {
            background:
                radial-gradient(circle at 82% -5%, #103f54 0, transparent 28rem),
                radial-gradient(circle at 0% 0%, #1e2f55 0, transparent 30rem),
                var(--canvas);
            color: var(--text);
        }

        [data-testid="stHeader"] {
            background: rgba(7, 17, 31, 0.82);
        }

        .block-container {
            max-width: 1450px;
            padding-top: 4.5rem;
            padding-bottom: 3rem;
        }

        [data-testid="stSidebar"] {
            background: #091524;
            border-right: 1px solid var(--line);
        }

        [data-testid="stSidebar"] * {
            color: var(--text);
        }

        [data-testid="stMetric"] {
            background: linear-gradient(145deg, #10253b, #0b1a2b);
            border: 1px solid var(--line);
            border-radius: 0.9rem;
            min-height: 7.2rem;
            padding: 1.1rem 1.15rem;
        }

        [data-testid="stMetricLabel"] p {
            color: var(--muted);
            font-size: 0.78rem;
            font-weight: 700;
            letter-spacing: 0.08em;
            text-transform: uppercase;
        }

        [data-testid="stMetricValue"] {
            color: var(--text);
            font-size: 2rem;
        }

        [data-testid="stTextInput"] input,
        [data-testid="stMultiSelect"] input {
            background: #07111f;
            color: var(--text);
            border-color: var(--line);
        }

        [data-testid="stMultiSelect"] span {
            color: var(--text);
        }

        .stButton > button {
            background: #0f766e;
            border: 1px solid #2dd4bf;
            color: #ecfeff;
            font-weight: 700;
        }

        .stButton > button:hover {
            background: #115e59;
            border-color: #5eead4;
            color: #ffffff;
        }

        .cassian-kicker {
            color: var(--cyan);
            font-family: "Courier New", monospace;
            font-size: 0.78rem;
            font-weight: 700;
            letter-spacing: 0.16em;
            text-transform: uppercase;
        }

        .cassian-title {
            color: var(--text);
            font-family: Georgia, "Times New Roman", serif;
            font-size: clamp(2.5rem, 5vw, 4.6rem);
            font-weight: 700;
            letter-spacing: -0.05em;
            line-height: 0.95;
            margin: 0.3rem 0 0.75rem;
        }

        .cassian-subtitle {
            color: var(--muted);
            font-size: 1.05rem;
            max-width: 48rem;
        }

        .health-strip {
            background: rgba(13, 27, 45, 0.82);
            border: 1px solid var(--line);
            border-radius: 0.85rem;
            color: var(--muted);
            margin: 1.75rem 0;
            padding: 0.85rem 1rem;
        }

        .health-strip strong {
            color: var(--green);
        }

        .status-grid {
            display: grid;
            gap: 0.75rem;
            grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
            margin: 1rem 0 1.5rem;
        }

        .status-card {
            background: rgba(13, 27, 45, 0.84);
            border: 1px solid var(--line);
            border-left: 4px solid var(--status-color);
            border-radius: 0.7rem;
            padding: 0.8rem;
        }

        .status-card-label {
            color: var(--muted);
            font-size: 0.72rem;
            font-weight: 700;
            letter-spacing: 0.06em;
            text-transform: uppercase;
        }

        .status-card-value {
            color: var(--text);
            font-size: 1.65rem;
            font-weight: 700;
            margin-top: 0.2rem;
        }

        .section-label {
            color: var(--text);
            font-family: Georgia, "Times New Roman", serif;
            font-size: 1.85rem;
            margin-bottom: 0.15rem;
        }

        .empty-state {
            background: linear-gradient(145deg, #0d1b2d, #0a1726);
            border: 1px dashed #35607d;
            border-radius: 0.9rem;
            color: var(--muted);
            margin: 1rem 0;
            padding: 2rem;
        }

        .empty-state h3 {
            color: var(--text);
            margin-top: 0;
        }

        [data-testid="stDataFrame"] {
            border: 1px solid var(--line);
            border-radius: 0.75rem;
            overflow: hidden;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_status_breakdown(status_counts: dict[str, int]) -> None:
    cards: list[str] = []

    for status, count in status_counts.items():
        color = STATUS_COLORS.get(status, "#94a3b8")
        cards.append(
            f'<div class="status-card" style="--status-color: {color};">'
            f'<div class="status-card-label">{html.escape(format_status(status))}'
            "</div>"
            f'<div class="status-card-value">{count}</div>'
            "</div>"
        )

    st.markdown(
        f'<div class="status-grid">{"".join(cards)}</div>',
        unsafe_allow_html=True,
    )


def render_job_details(job: dict[str, Any]) -> None:
    st.markdown('<div class="section-label">Selected Job</div>', unsafe_allow_html=True)
    st.caption(job["job_id"])

    progress = min(max(float(job["progress_percent"]) / 100, 0.0), 1.0)
    st.progress(progress)
    st.caption(
        f"{job['processed_records']:,} of {job['total_records']:,} records processed"
    )

    status_col, checkpoint_col, recovery_col, worker_col = st.columns(4)
    status_col.metric("Status", format_status(job["status"]))
    checkpoint_col.metric("Checkpoints", job["checkpoint_count"])
    recovery_col.metric("Recoveries", job["recovery_count"])
    worker_col.metric("Worker generation", job["worker_generation"])

    placement_col, resilience_col = st.columns(2)

    with placement_col:
        st.markdown("#### Placement Decision")
        st.write(f"Strategy: `{job['placement_strategy'] or 'Not selected'}`")
        st.write(f"Instance type: `{job['placement_instance_type'] or 'Not selected'}`")
        st.write(f"Market: `{job['placement_market_type'] or 'Not selected'}`")
        st.write(f"Source: `{job['placement_source'] or 'Not recorded'}`")

    with resilience_col:
        st.markdown("#### Resilience and Cost")
        st.write(
            f"Expected cost: `{format_currency(job['placement_expected_total_cost'])}`"
        )
        st.write(
            f"Observed runtime: `{format_duration(job['worker_runtime_seconds'])}`"
        )
        st.write(
            "Observed worker cost: "
            f"`{format_currency(job['estimated_worker_compute_cost'])}`"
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
        st.caption(
            f"Pricing source: {job['pricing_source'] or 'Not recorded'} "
            "(estimate, not AWS billed cost)."
        )

    if job["failure_reason"]:
        st.error(f"Failure reason: {job['failure_reason']}")

    if job["last_spot_interruption_at"]:
        st.warning(
            "Latest Spot interruption: "
            f"{job['last_spot_interruption_action'] or 'unknown action'} at "
            f"{format_timestamp(job['last_spot_interruption_at'])}"
        )


def render_empty_state(runtime: dict[str, Any]) -> None:
    st.markdown(
        """
        <div class="empty-state">
          <h3>The API connection works, but it returned zero persisted jobs.</h3>
          <p>This is usually a data-source issue, not a dashboard issue.</p>
          <p>Check that the running API loaded the same S3 checkpoint settings used
          for your EC2 tests, then restart <code>uv run cassian</code>.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    runtime_col, checkpoint_col, execution_col = st.columns(3)
    runtime_col.metric("Queue backend", runtime["queue_backend"])
    checkpoint_col.metric("Checkpoint backend", runtime["checkpoint_backend"])
    execution_col.metric("Execution mode", runtime["worker_execution_mode"])


def main() -> None:
    st.set_page_config(
        page_title="Cassian Fleet Operations",
        page_icon="C",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    render_styles()

    default_api_url = os.getenv("CASSIAN_API_URL", "http://127.0.0.1:8000")

    with st.sidebar:
        st.header("Control Plane")
        api_url = st.text_input("Cassian API URL", value=default_api_url)
        st.caption("Read-only dashboard. AWS is accessed only by the API and workers.")

        if st.button("Refresh data", use_container_width=True):
            st.rerun()

        st.divider()
        st.markdown("**Start locally**")
        st.code(
            "uv run streamlit run src/cassian/dashboard/app.py",
            language="powershell",
        )

    try:
        runtime = fetch_json(base_url=api_url, path="/system/runtime")
        overview = fetch_json(base_url=api_url, path="/system/overview")
        jobs = fetch_json(base_url=api_url, path="/jobs")
    except CassianApiError as exc:
        st.error(str(exc))
        st.info("Start the FastAPI service with `uv run cassian`.")
        st.stop()

    st.markdown(
        '<div class="cassian-kicker">Risk-Aware Spot Fleet Control Plane</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="cassian-title">Cassian Operations</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        (
            '<div class="cassian-subtitle">'
            "Live job state, checkpoint recovery, and placement decisions from "
            "the Cassian control plane."
            "</div>"
        ),
        unsafe_allow_html=True,
    )
    st.markdown(
        (
            '<div class="health-strip">'
            "<strong>API connected</strong>"
            f" &nbsp; Queue: {html.escape(runtime['queue_backend'])}"
            f" &nbsp; Checkpoints: {html.escape(runtime['checkpoint_backend'])}"
            f" &nbsp; Worker mode: {html.escape(runtime['worker_execution_mode'])}"
            f" &nbsp; Updated: {html.escape(format_timestamp(overview['generated_at']))}"
            "</div>"
        ),
        unsafe_allow_html=True,
    )

    primary_metrics = st.columns(5)
    primary_metrics[0].metric("Total jobs", overview["total_jobs"])
    primary_metrics[1].metric("Active jobs", overview["active_jobs"])
    primary_metrics[2].metric("Completed", overview["completed_jobs"])
    primary_metrics[3].metric("Active workers", overview["active_worker_count"])
    primary_metrics[4].metric(
        "Observed worker cost",
        format_currency(overview["estimated_observed_worker_cost"]),
    )
    st.caption(
        "Observed worker cost is calculated from recorded worker time and the "
        "curated placement catalog rate. It is not an AWS billing statement."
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
    st.markdown(
        '<div class="section-label">Fleet Status</div>',
        unsafe_allow_html=True,
    )
    render_status_breakdown(overview["jobs_by_status"])

    st.divider()
    st.markdown(
        '<div class="section-label">Fleet Jobs</div>',
        unsafe_allow_html=True,
    )

    if not jobs:
        render_empty_state(runtime)
    else:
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
    st.markdown(
        '<div class="section-label">Simulator Comparison</div>',
        unsafe_allow_html=True,
    )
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
