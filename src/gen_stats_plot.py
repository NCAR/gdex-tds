"""
This script is designed to generate the interactive statistics plot of 
the TDS usage. 

Steps:
1. Load the TDS usage data from the txt file from the Boreas backuop
    - the python script generating the statistics and backed up 
      are located inside the rda-tds-helm/scripts/log_stats.py file.
2. Plot the data using plotly and save it as an interactive HTML file.

Scheduling:
- Run daily at 7:00 AM from a crontab entry on Casper (not a k8s CronJob).
  Casper provides the /gdex mount and the "tdsbackup" S3 profile used below.
- The 7 AM run reads the stats files uploaded to Boreas by the nightly 12:30 AM
  pv-s3-backup, so the plot lags the 4 AM log_stats.py k8s CronJob by about a day.
- The HTML is copied (via ``sudo -u gdexdata``) to
  /gdex/data/special_projects/tds/ for public serving.
"""
import os
import sys
import fsspec
import subprocess
import numpy as np
import pandas as pd
from plotly.subplots import make_subplots
import plotly.graph_objects as go


S3_STATS_PREFIX = "s3://gdex/tds-tomcat-logs"
S3_CLIENT_KWARGS = {
    "profile": "tdsbackup",
    "client_kwargs": {"endpoint_url": "https://boreas.hpc.ucar.edu:6443"},
}


def load_tds_usage_data(s3_path: str) -> pd.DataFrame:
    """
    Load TDS usage data from a stats txt file stored in the Boreas backup.
    The data is in the CSV format.

    Column names:
    date,total_requests,failed_requests,bytes_sent,bytes_success,
    subset_requests,opendap_requests,fileserver_requests,other_requests,
    catalog_requests,wms_requests,wcs_requests,iso_requests,ncml_requests,
    uddc_requests,cdmremote_requests,dap4_requests,httpserver_requests,
    notebook_requests,cdmrfeature_requests,godiva_requests,static_requests

    Parameters
    ----------
    s3_path : str
        Full s3:// path to the stats txt file to load.

    Returns
    -------
        pd.DataFrame: The TDS usage data.
    """
    # aws cli access:
    # aws s3 ls s3://gdex/tds-tomcat-logs/ --endpoint-url https://boreas.hpc.ucar.edu:6443/ --profile tdsbackup
    with fsspec.open(s3_path, mode="rb", **S3_CLIENT_KWARGS) as f:
        df = pd.read_csv(f, header=0)
    return df


def discover_dataset_ids() -> list[str]:
    """
    Discover which per-dataset stats files currently exist alongside the
    overall access_log_stats.txt, by listing access_log_stats_<dsid>.txt
    files in the Boreas backup.

    Returns
    -------
    list of str
        Dataset ids found, e.g. ["d633000"].
    """
    fs = fsspec.filesystem("s3", **S3_CLIENT_KWARGS)
    paths = fs.glob(f"{S3_STATS_PREFIX}/access_log_stats_*.txt")
    return [os.path.basename(p).removeprefix("access_log_stats_").removesuffix(".txt") for p in paths]


def load_all_datasets() -> dict[str, pd.DataFrame]:
    """
    Load the overall TDS usage data plus the usage data for every
    discovered per-dataset stats file.

    Returns
    -------
    dict of str -> pd.DataFrame
        Ordered mapping of label ("All Datasets", or a dataset id) to its
        usage data.
    """
    datasets = {"All Datasets": load_tds_usage_data(f"{S3_STATS_PREFIX}/access_log_stats.txt")}
    for dsid in discover_dataset_ids():
        datasets[dsid] = load_tds_usage_data(f"{S3_STATS_PREFIX}/access_log_stats_{dsid}.txt")
    return datasets


# (column, legend name, color) for each service in the request-type breakdown.
# "other_requests" is only the residual matching no known service (and, for old
# rows written before the full breakdown existed, all non-OPeNDAP/File/NCSS traffic).
SERVICE_BARS = [
    ("opendap_requests", "OPeNDAP", "#000000"),
    ("fileserver_requests", "File Server", "#233D4D"),
    ("subset_requests", "Subset (NCSS)", "#60605E"),
    ("catalog_requests", "Catalog", "#215E61"),
    ("wms_requests", "WMS", "#FF9E20"),
    ("wcs_requests", "WCS", "#BE1A1A"),
    ("iso_requests", "ISO", "#8C6BB1"),
    ("ncml_requests", "NcML", "#2E86AB"),
    ("uddc_requests", "UDDC", "#7FB069"),
    ("cdmremote_requests", "CdmRemote", "#A0522D"),
    ("dap4_requests", "DAP4", "#D4A5A5"),
    ("httpserver_requests", "HTTPServer", "#6C757D"),
    ("notebook_requests", "Notebook", "#4C956C"),
    ("cdmrfeature_requests", "CdmrFeature", "#F4A261"),
    ("godiva_requests", "Godiva viewer", "#B5838D"),
    ("static_requests", "Static resources", "#ADB5BD"),
    ("other_requests", "Other / unclassified", "#FE7F2D"),
]
TRACES_PER_DATASET = 4 + len(SERVICE_BARS)  # 2 request lines + 2 byte lines + request-type bars


def add_dataset_traces(fig, df: pd.DataFrame, visible: bool):
    """
    Add one dataset's full set of traces (requests, bytes, request types) to
    an existing 3-row subplot figure.

    Parameters
    ----------
    fig : plotly.graph_objects.Figure
        Figure to add traces to, with 3 rows already set up via make_subplots.
    df : pd.DataFrame
        TDS usage data with columns: date, total_requests, failed_requests,
        bytes_sent, bytes_success, opendap_requests, fileserver_requests,
        other_requests, subset_requests.
    visible : bool
        Whether this dataset's traces should be shown initially.
    """
    LINE_WIDTH = 4
    MARKER_SIZE = 10

    # number of requests
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["total_requests"],
            name="Total Requests",
            mode="lines+markers",
            line=dict(color="#FF9E20", width=LINE_WIDTH),
            marker=dict(size=MARKER_SIZE),
            legendgroup="requests",
            legendgrouptitle_text="Requests",
            visible=visible,
        ),
        row=1, col=1
    )
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["failed_requests"],
            name="Failed Requests",
            mode="lines+markers",
            line=dict(color="#BE1A1A", width=LINE_WIDTH),
            marker=dict(size=MARKER_SIZE),
            legendgroup="requests",
            visible=visible,
        ),
        row=1, col=1
    )

    # Bytes request
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["bytes_sent"],
            name="Bytes Sent",
            mode="lines+markers",
            line=dict(color="#FF9E20", width=LINE_WIDTH),
            marker=dict(size=MARKER_SIZE),
            legendgroup="bytes",
            legendgrouptitle_text="Bytes",
            visible=visible,
        ),
        row=2, col=1
    )
    fig.add_trace(
        go.Scatter(
            x=df["date"],
            y=df["bytes_success"],
            name="Bytes Success",
            mode="lines+markers",
            line=dict(color="#215E61", width=LINE_WIDTH),
            marker=dict(size=MARKER_SIZE),
            legendgroup="bytes",
            visible=visible,
        ),
        row=2, col=1
    )

    # service usage breakdown: add bars in reverse so the first service
    # (OPeNDAP) is stacked on top, and use legendrank to keep the legend in
    # SERVICE_BARS order. Ranks start above the default (1000) so the Request
    # Types group stays below the Requests and Bytes groups in the legend.
    for i, (col, name, color) in reversed(list(enumerate(SERVICE_BARS))):
        if col not in df.columns:
            df = df.assign(**{col: 0})
        fig.add_trace(
            go.Bar(
                x=df["date"],
                y=df[col],
                name=name,
                marker_color=color,
                legendgroup="request_types",
                legendgrouptitle_text="Request Types" if i == 0 else None,
                legendrank=1001 + i,
                visible=visible,
            ),
            row=3, col=1
        )


PIE_DAYS = 3  # pies for the most recent N days (yesterday, day before, two days before)
PIE_TITLES = ["Yesterday", "Day Before", "Two Days Before"]


def create_pie_figure(datasets: dict[str, pd.DataFrame]):
    """
    Create a figure of side-by-side pie charts showing the share of requests
    by service for each of the last PIE_DAYS days, newest first. Each dataset
    contributes PIE_DAYS pie traces; only the first dataset is visible.

    Parameters
    ----------
    datasets : dict of str -> pd.DataFrame
        Ordered mapping of label to usage data, sorted by date ascending,
        with "date" already parsed as datetime.

    Returns
    -------
    plotly.graph_objects.Figure
    """
    # all datasets share the same dates, so titles come from the first one
    first_df = next(iter(datasets.values()))
    recent_dates = list(first_df["date"].tail(PIE_DAYS))[::-1]
    titles = []
    for i, date in enumerate(recent_dates):
        prefix = PIE_TITLES[i] if i < len(PIE_TITLES) else f"{i} Days Before"
        titles.append(f"{prefix} ({date:%Y-%m-%d})")

    fig = make_subplots(
        rows=1, cols=PIE_DAYS,
        specs=[[{"type": "domain"}] * PIE_DAYS],
        subplot_titles=titles,
    )

    labels = [name for _, name, _ in SERVICE_BARS]
    colors = [color for _, _, color in SERVICE_BARS]
    for d_idx, df in enumerate(datasets.values()):
        rows = df.tail(PIE_DAYS).iloc[::-1]
        for col_idx in range(PIE_DAYS):
            if col_idx < len(rows):
                row = rows.iloc[col_idx]
                values = [int(row[c]) if c in row.index and pd.notna(row[c]) else 0 for c, _, _ in SERVICE_BARS]
            else:
                values = [0] * len(SERVICE_BARS)
            fig.add_trace(
                go.Pie(
                    labels=labels,
                    values=values,
                    marker=dict(colors=colors),
                    sort=False,
                    hole=0.35,
                    textinfo="percent",
                    textposition="inside",
                    hovertemplate="%{label}<br>%{value:,} requests<br>%{percent}<extra></extra>",
                    visible=(d_idx == 0),
                    showlegend=(col_idx == 0),
                ),
                row=1, col=col_idx + 1,
            )

    fig.update_layout(plot_bgcolor="white", paper_bgcolor="white", height=500)
    return fig


# Viridis: the standard perceptually uniform, colorblind-safe heatmap scale
# (dark purple = few requests, yellow = many)
HEATMAP_COLORSCALE = "Viridis"


def create_heatmap_figure(datasets: dict[str, pd.DataFrame]):
    """
    Create a heatmap of daily requests per service (rows, in SERVICE_BARS
    order with OPeNDAP on top) over the full history (columns). Color is
    log10(requests) so small services stay visible next to large ones;
    days with zero requests are left blank. Each dataset contributes one
    heatmap trace; only the first dataset is visible.

    Parameters
    ----------
    datasets : dict of str -> pd.DataFrame
        Ordered mapping of label to usage data, sorted by date ascending,
        with "date" already parsed as datetime.

    Returns
    -------
    plotly.graph_objects.Figure
    """
    names = [name for _, name, _ in SERVICE_BARS]
    all_logs = []
    traces = []
    for d_idx, df in enumerate(datasets.values()):
        counts = pd.DataFrame(
            {name: (df[col] if col in df.columns else 0) for col, name, _ in SERVICE_BARS}
        ).fillna(0).astype("int64")
        counts.index = df["date"]
        raw = counts.T  # rows = services, columns = dates
        log = np.log10(raw.where(raw > 0))  # zero -> NaN (blank cell)
        all_logs.append(log.max().max())
        traces.append(
            go.Heatmap(
                x=raw.columns,
                y=names,
                z=log.values,
                customdata=raw.values,
                colorscale=HEATMAP_COLORSCALE,
                xgap=1, ygap=1,
                hovertemplate="%{y}<br>%{x|%Y-%m-%d}<br>%{customdata:,} requests<extra></extra>",
                visible=(d_idx == 0),
            )
        )

    # shared color range and log-labelled ticks: 1, 10, 100, 1k, ...
    zmax = max(1.0, float(np.nanmax(all_logs))) if all_logs else 1.0
    tickvals = list(range(0, int(np.floor(zmax)) + 1))
    ticktext = [f"{10**v:,.0f}" if v < 3 else f"{10**(v - 3 * (v // 3)):.0f}{['', 'k', 'M', 'B'][v // 3]}"
                for v in tickvals]
    fig = go.Figure()
    for t in traces:
        t.update(zmin=0, zmax=zmax,
                 colorbar=dict(title="Requests", tickvals=tickvals, ticktext=ticktext))
        fig.add_trace(t)

    fig.update_yaxes(autorange="reversed", title_text="Service")
    fig.update_xaxes(title_text="Date", showgrid=False)
    fig.update_layout(
        plot_bgcolor="white", paper_bgcolor="white",
        height=150 + 30 * len(names),
    )
    return fig


def create_stats_figure(datasets: dict[str, pd.DataFrame]):
    """
    Create a single interactive Plotly figure holding every dataset's traces,
    with only the first dataset visible by default. Switching which group is
    visible is handled externally (see build_combined_html's dropdown/JS).

    Parameters
    ----------
    datasets : dict of str -> pd.DataFrame
        Ordered mapping of label (e.g. "All Datasets", or a dataset id) to
        its usage data.

    Returns
    -------
    plotly.graph_objects.Figure
    """
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, subplot_titles=("Requests", "Bytes", "Request Types"))

    for i, df in enumerate(datasets.values()):
        add_dataset_traces(fig, df, visible=(i == 0))

    fig.update_yaxes(title_text="Number of Requests", row=1, col=1)
    fig.update_yaxes(title_text="Bytes", row=2, col=1)
    fig.update_xaxes(title_text="Date", row=3, col=1)
    fig.update_yaxes(title_text="Number of Requests", row=3, col=1)

    # general layout settings
    # stacked bars default to a reversed legend; force the normal order so
    # legendrank puts OPeNDAP first in Request Types, matching the pie charts
    fig.update_layout(
        plot_bgcolor="white", paper_bgcolor="white", barmode="stack",
        legend=dict(traceorder="grouped"),
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(showgrid=True, gridcolor="lightgrey", griddash="dot")
    return fig


def build_combined_html(datasets: dict[str, pd.DataFrame], recent_days: int = 10) -> str:
    """
    Build a single HTML page with three sections: pie charts of requests by
    service for yesterday and the day before, the most recent `recent_days`
    of usage, and the full history below it (the last two as the same
    3-subplot figure). A shared dropdown above all sections switches which
    dataset ("All Datasets", or a specific dataset id) they display at once.

    Parameters
    ----------
    datasets : dict of str -> pd.DataFrame
        Ordered mapping of label (e.g. "All Datasets", or a dataset id) to
        its usage data, one row per day.
    recent_days : int
        Number of most recent days to show in the top section.

    Returns
    -------
    str
    """
    labels = list(datasets.keys())

    recent_datasets = {}
    history_datasets = {}
    for label, df in datasets.items():
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date")
        history_datasets[label] = df
        recent_datasets[label] = df.tail(recent_days)

    pie_fig = create_pie_figure(history_datasets)
    recent_fig = create_stats_figure(recent_datasets)
    history_fig = create_stats_figure(history_datasets)

    pie_div = pie_fig.to_html(full_html=False, include_plotlyjs="cdn", div_id="pie-chart")
    recent_div = recent_fig.to_html(full_html=False, include_plotlyjs=False, div_id="recent-chart")
    history_div = history_fig.to_html(full_html=False, include_plotlyjs=False, div_id="history-chart")
    heatmap_fig = create_heatmap_figure(history_datasets)
    heatmap_div = heatmap_fig.to_html(full_html=False, include_plotlyjs=False, div_id="heatmap-chart")

    options_html = "\n".join(f'<option value="{i}">{label}</option>' for i, label in enumerate(labels))

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<title>TDS Usage Statistics</title>
<style>
  body {{ font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif; margin: 0; padding: 16px; }}
  h2 {{ margin: 8px 0; }}
  hr {{ border: none; border-top: 2px solid #dde3ea; margin: 32px 0; }}
  #dataset-select {{ font-size: 1rem; padding: 4px 8px; margin-bottom: 16px; }}
</style>
</head>
<body>
  <label for="dataset-select"><strong>Dataset:</strong></label>
  <select id="dataset-select" onchange="onDatasetChange()">
    {options_html}
  </select>

  <h2>Request Types by Service: Last {PIE_DAYS} Days</h2>
  {pie_div}
  <hr>
  <h2>Last {recent_days} Days</h2>
  {recent_div}
  <hr>
  <h2>Full History</h2>
  {history_div}
  <h2>Full History: Requests by Service (heatmap, log color scale)</h2>
  {heatmap_div}

  <script>
    const DATASET_COUNT = {len(labels)};
    // chart div id -> number of traces each dataset contributes to it
    const CHARTS = [
      {{ id: "pie-chart", perDataset: {PIE_DAYS} }},
      {{ id: "recent-chart", perDataset: {TRACES_PER_DATASET} }},
      {{ id: "history-chart", perDataset: {TRACES_PER_DATASET} }},
      {{ id: "heatmap-chart", perDataset: 1 }},
    ];

    function onDatasetChange() {{
      const selected = parseInt(document.getElementById("dataset-select").value, 10);
      CHARTS.forEach(({{ id, perDataset }}) => {{
        const visible = [];
        for (let i = 0; i < DATASET_COUNT; i++) {{
          for (let j = 0; j < perDataset; j++) {{
            visible.push(i === selected);
          }}
        }}
        Plotly.restyle(id, {{ visible: visible }});
      }});
    }}

    // When embedded in the dashboard iframe, report this page's height so the
    // parent can size the iframe to fit (works cross-origin via postMessage).
    function postHeight() {{
      if (window.parent === window) return;
      const height = Math.ceil(document.body.getBoundingClientRect().height);
      window.parent.postMessage({{ type: "tds-stats-height", height: height }}, "*");
    }}
    window.addEventListener("load", () => {{ postHeight(); setTimeout(postHeight, 500); }});
    window.addEventListener("resize", postHeight);
  </script>
</body>
</html>
"""


if __name__ == "__main__":
    # get the directory path of the current script
    dir_path = os.path.dirname(os.path.realpath(__file__))

    # extract the TDS usage data (overall + per-dataset) from the Boreas backup
    datasets = load_all_datasets()

    # build the combined (recent + full history, switchable by dataset) HTML page
    html = build_combined_html(datasets, recent_days=10)

    # save the interactive Plotly figure as an HTML file
    with open(f"{dir_path}/../templates/tds_usage_stats.html", "w") as f:
        f.write(html)

    # use cp to copy html to special_projects/tds/tds_usage_stats.html
    result = subprocess.run(
        ["sudo", "-u", "gdexdata",
        "cp", f"{dir_path}/../templates/tds_usage_stats.html",
        "/gdex/data/special_projects/tds/tds_usage_stats.html"],
        check=True
    )
    if result.returncode != 0:
        print(f"Error: cp command failed with exit code {result.returncode}")
        sys.exit(result.returncode)

    # use cp to copy html to special_projects/tds/tds_usage_dashboard.html 
    #  in case the dashboard HTML needs to be updated
    result = subprocess.run(
        ["sudo", "-u", "gdexdata",
        "cp", f"{dir_path}/../templates/tds_usage_dashboard.html",
        "/gdex/data/special_projects/tds/tds_usage_dashboard.html"],
        check=True
    )
    if result.returncode != 0:
        print(f"Error: cp command failed with exit code {result.returncode}")
        sys.exit(result.returncode)