"""
This is the script will
1. summarized the daily TDS usage statistics from the Tomcat access logs.
2. check the existing CSV file and only process the missing, completed dates
   (the current date is skipped because its log is still being written).
3. append the new statistics to the existing CSV file.
4. The script will read the Tomcat access logs from the /usr/local/tomcat/logs.
5. The script will be run as a cron job to update the statistics daily.
6. In addition to the overall stats, it also generates the same stats scoped to
   each dataset id listed in DATASET_IDS, one output file per dataset id.

Cronjob:
- Use the configmap ``rda-tds-helm/log_stats_cronjob.yaml`` to store the python script as data and run it as a cronjob.
- Use the log-stats-cronjob.yaml to create the cronjob in the rda-tds namespace.
- the python script generating the statistics are located inside the rda-tds-helm/scripts/log_stats.py file.

It will generate a CSV file with the following columns:

date,total_requests,failed_requests,bytes_sent,bytes_success,subset_requests,opendap_requests,fileserver_requests,other_requests,catalog_requests,wms_requests,wcs_requests,iso_requests,ncml_requests,uddc_requests,cdmremote_requests,dap4_requests,httpserver_requests,notebook_requests,cdmrfeature_requests,godiva_requests,static_requests

other_requests is only the residual that matches no known service (should be ~0).
Rows written by the older 9-column format are rebuilt from the logs that are still
on disk; rows whose logs are already gone are kept, with the new columns set to 0
(their old "other" count still includes catalog/WMS/etc. traffic and can't be split).

The same columns are written per dataset id to access_log_stats_<dsid>.txt, scoped
to only the requests whose path contains that dataset id as a path segment
(e.g. .../d633000/...).

"""

import re, os, glob, sys, datetime




# define global constants
LOG_DIR = "/usr/local/tomcat/logs"
OUTPUT_FILE = os.path.join(LOG_DIR, "access_log_stats.txt")
COLUMNS = [
    "date", "total_requests", "failed_requests", "bytes_sent", "bytes_success",
    "subset_requests", "opendap_requests", "fileserver_requests", "other_requests",
    "catalog_requests", "wms_requests", "wcs_requests", "iso_requests", "ncml_requests",
    "uddc_requests", "cdmremote_requests", "dap4_requests", "httpserver_requests",
    "notebook_requests", "cdmrfeature_requests", "godiva_requests", "static_requests",
]
HEADER = ",".join(COLUMNS) + "\n"
# stats-dict key for each count column (everything after date/total/failed/bytes)
COUNT_KEYS = [c.removesuffix("_requests") for c in COLUMNS[5:]]
# service name -> stats key, checked in order against the URL path (first match wins)
SERVICE_PATTERNS = [
    ("/notebook/", "notebook"),
    ("/cdmrfeature/", "cdmrfeature"), ("/cdmrFeature/", "cdmrfeature"),
    ("/Godiva.html", "godiva"), ("/godiva3/", "godiva"),
    ("/ncss/", "subset"), ("ncss", "subset"),
    ("/dodsC/", "opendap"), ("dodsC", "opendap"),
    ("/dap4/", "dap4"),
    ("/fileServer/", "fileserver"), ("fileServer", "fileserver"),
    ("/wms/", "wms"), ("/wcs/", "wcs"), ("/iso/", "iso"), ("/ncml/", "ncml"),
    ("/uddc/", "uddc"), ("/cdmremote/", "cdmremote"), ("/httpserver/", "httpserver"),
    ("/catalog", "catalog"), ("catalog.html", "catalog"), ("catalog.xml", "catalog"),
]

# dataset ids to additionally generate per-dataset stats for
DATASET_IDS = ["d633000", "d559000", "d084001"]

# regex pattern to extract date, path, status code, and bytes sent from log lines
log_pattern = re.compile(
    r'\[(\d{2}/\w{3}/\d{4}):\d{2}:\d{2}:\d{2}[^\]]*\] "\w+ ([^ ]+) [^"]*" (\d{3}) (\d+|-)'
)
date_from_filename = re.compile(
    r'localhost_access_log\.(\d{4}-\d{2}-\d{2})'
)


# static page resources (catalog page images, css, js, icons), matched by extension
STATIC_EXTENSIONS = (".png", ".gif", ".jpg", ".jpeg", ".svg", ".ico", ".css", ".js")


def new_stats():
    return dict(total=0, failed=0, bytes_sent=0, bytes_success=0, **{k: 0 for k in COUNT_KEYS})


def classify(path):
    """Return the stats key of the TDS service a request path belongs to."""
    path = path.split("?", 1)[0]
    for pattern, key in SERVICE_PATTERNS:
        if pattern in path:
            return key
    if path.lower().endswith(STATIC_EXTENSIONS):
        return "static"
    return "other"


def process_log_file(log_file, dsid=None):
    """Process a single log file and return statistics as a dictionary.

    Parameters
    ----------
    log_file : str
        Path to the log file to process.
    dsid : str, optional
        If given, only count requests whose path contains this dataset id
        as a path segment (e.g. .../d633000/...). If None, count all requests.

    Returns
    -------
    dict
        A dictionary containing statistics about the log file, including total requests,
        failed requests, bytes sent, bytes successfully sent, and counts of different request types.
    """
    # initialize total stats for the date (same structure as the total dict in the main loop, but scoped to this log file)
    stats = new_stats()
    dsid_segment = f"/{dsid}/" if dsid else None
    with open(log_file, "r", errors="replace", encoding="utf-8") as f:
        for line in f:
            m = log_pattern.search(line)
            if not m:
                continue
            _, path, status, bytes_raw = m.group(1), m.group(2), m.group(3), m.group(4)
            if dsid_segment and dsid_segment not in path:
                continue
            bval = int(bytes_raw) if bytes_raw != "-" else 0
            stats['total'] += 1
            stats['bytes_sent'] += bval
            if status != "200":
                stats['failed'] += 1
            else:
                stats['bytes_success'] += bval
            stats[classify(path)] += 1
    return stats


def get_existing_dates(output_file):
    """Read the existing date in the stats file

    Parameters
    ----------
    output_file : str
        Path to the stats file to read.

    Returns
    -------
    set
        A set of date strings (YYYY-MM-DD) that are already present in the output file.
    """
    if not os.path.exists(output_file):
        return set()
    dates = set()
    with open(output_file, "r", encoding="utf-8") as f:
        for line in f:
            parts = line.strip().split(',')
            if len(parts) == len(COLUMNS) and re.match(r'\d{4}-\d{2}-\d{2}', parts[0]):
                dates.add(parts[0])
    return dates


def format_row(date, s):
    return f"{date},{s['total']},{s['failed']},{s['bytes_sent']},{s['bytes_success']}," + ",".join(str(s[k]) for k in COUNT_KEYS) + "\n"


def write_stats(output_file, rows):
    """Merge stat rows into a stats file and rewrite it in the current format.

    Rows already in the file are kept unless a new row exists for the same date.
    Legacy rows (older, shorter format) are padded with 0 for the new columns.

    Parameters
    ----------
    output_file : str
        Path to the stats file to write to.
    rows : list of (str, dict)
        List of (date, stats) tuples to add.
    """
    merged = {}
    if os.path.exists(output_file):
        with open(output_file, "r", encoding="utf-8") as f:
            for line in f:
                parts = line.strip().split(",")
                if not parts or not re.match(r"\d{4}-\d{2}-\d{2}", parts[0]):
                    continue
                parts += ["0"] * (len(COLUMNS) - len(parts))
                merged[parts[0]] = ",".join(parts[:len(COLUMNS)]) + "\n"
    for date, s in rows:
        merged[date] = format_row(date, s)
    tmp = output_file + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(HEADER)
        for date in sorted(merged):
            f.write(merged[date])
    os.replace(tmp, output_file)
    print(f"Wrote {len(rows)} new/updated row(s) ({len(merged)} total) to {output_file}")

if __name__ == "__main__":

    # Collect log files grouped by date
    log_files = sorted(glob.glob(os.path.join(LOG_DIR, "localhost_access_log.*")))
    print(f"Found {len(log_files)} log files")

    # track all available log files by date
    logs_by_date = {}
    for log_file in log_files:
        m = date_from_filename.search(os.path.basename(log_file))
        if m:
            logs_by_date.setdefault(m.group(1), []).append(log_file)

    # skip the current date: its log is still being written, so a row now would be
    # a partial day that never gets corrected (the date would count as done)
    today = datetime.date.today().isoformat()
    if today in logs_by_date:
        print(f"Skipping {today}: log is still in progress")
        del logs_by_date[today]

    # output file to generate -> dataset id to filter by (None means overall, no filter)
    outputs = {OUTPUT_FILE: None}
    for dsid in DATASET_IDS:
        outputs[os.path.join(LOG_DIR, f"access_log_stats_{dsid}.txt")] = dsid

    # find missing dates per output file (a dsid added later may need to backfill
    # dates that already exist in the overall OUTPUT_FILE)
    missing_dates_by_output = {
        output_file: sorted(set(logs_by_date.keys()) - get_existing_dates(output_file))
        for output_file in outputs
    }
    dates_to_process = sorted(set().union(*missing_dates_by_output.values()))

    if not dates_to_process:
        print("No missing dates to process.")
        sys.exit(0)

    print(f"Processing {len(dates_to_process)} date(s): {dates_to_process}")

    # create rows of stats for each output file, for its own missing dates
    rows_by_output = {output_file: [] for output_file in outputs}
    for date in dates_to_process:
        print(f"Processing logs for date {date}...")
        for output_file, dsid in outputs.items():
            if date not in missing_dates_by_output[output_file]:
                continue

            # initialize total stats for the date
            # same structure as the stats dict in process_log_file, but scoped to the entire date
            # (accumulating across all log files for that date)
            total = new_stats()

            # process each log file for the date and accumulate stats
            # (theoretically there should only be one log file per date, but we handle multiple just in case)
            for log_file in logs_by_date[date]:
                s = process_log_file(log_file, dsid=dsid)
                for k in total:
                    total[k] += s[k]
            rows_by_output[output_file].append((date, total))

    for output_file, rows in rows_by_output.items():
        if rows:
            write_stats(output_file, rows)
