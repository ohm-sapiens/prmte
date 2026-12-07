#!/usr/bin/env python3
"""Download 15-minute energy measurements from medidas2.coordinador.cl.

Makes one request per meter and month and writes every result of a run to a
single ';'-separated CSV file. Uses only the Python standard library.

Usage:
  python prmte.py [settings.json] [--output DIR] [--workers N]

Settings file (default: settings.json next to this script):
  {
    "start_month": "2026-01",
    "end_month": "2026-10",
    "meters": ["CHIMBOZO_220_J1_ESC", "OTHER_METER_ID"]
  }
"""
import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

API_BASE = "https://medidas2.coordinador.cl/api/medidas-external"
CHANNELS = "1,2,3,4"
DEFAULT_SETTINGS = Path(__file__).with_name("settings.json")
MONTH_PATTERN = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
STATUS_LABELS = {"ok": "OK", "empty": "NO DATA", "error": "ERROR"}

# CSV headers and values are kept in Spanish to match the website's own export format.
BASE_HEADER = [
    "Año", "Mes", "Día", "Hora UTC", "Hora Local", "Inicio Intervalo", "Fin Intervalo",
    "Punto de Medida", "Coordinado", "Serie Medidor", "Subestacion", "Fecha Ultima Lectura", "Principal",
]
DEFAULT_CHANNEL_LABELS = [
    "Retiro_Energia_Activa (kWhD)", "Retiro_Energia_Reactiva (kVarhD)",
    "Inyección_Energia_Activa (kWhR)", "Inyección_Energia_Reactiva (kVarhR)",
]


# --------------------------------------------------------------------------- settings

def parse_month(value, field):
    """Validate a 'YYYY-MM' string and return it as a (year, month) tuple."""
    match = MONTH_PATTERN.match(str(value).strip())
    if not match:
        raise ValueError(f"'{field}' must use the YYYY-MM format (e.g. 2026-01), got '{value}'")
    return int(match.group(1)), int(match.group(2))


def load_settings(path):
    """Read and validate the settings file. Returns (start, end, meters)."""
    path = Path(path)
    if not path.exists():
        hint = " (copy settings.example.json to settings.json and edit it)" if path == DEFAULT_SETTINGS else ""
        raise ValueError(f"settings file not found: {path}{hint}")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")

    missing = [key for key in ("start_month", "end_month", "meters") if key not in data]
    if missing:
        raise ValueError(f"{path} is missing required keys: {', '.join(missing)}")

    start = parse_month(data["start_month"], "start_month")
    end = parse_month(data["end_month"], "end_month")
    if end < start:
        raise ValueError("'end_month' is earlier than 'start_month'")

    meters = data["meters"]
    if not isinstance(meters, list) or not all(isinstance(m, str) for m in meters):
        raise ValueError("'meters' must be a list of strings")
    meters = [m.strip() for m in meters if m.strip()]
    if not meters:
        raise ValueError("'meters' must contain at least one meter id")
    return start, end, list(dict.fromkeys(meters))  # de-duplicate, keep order


def month_range(start, end):
    """Yield (year, month) tuples from start to end, inclusive."""
    year, month = start
    while (year, month) <= end:
        yield year, month
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


# --------------------------------------------------------------------------- API client

def get_json(url, attempts=4, timeout=120):
    """GET a URL and parse JSON, retrying on server errors, timeouts and rate limiting."""
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "prmte/1.0"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:  # client error: retrying is pointless
                raise
            error = e
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            error = e
        if attempt == attempts:
            raise error
        time.sleep(2 ** attempt)


def fetch_catalog():
    """Return {measurePointId: {subStation, tension, coordinatorId, ...}} for all measurement points."""
    points, page, total_pages = {}, 0, 1
    while page < total_pages:
        data = get_json(f"{API_BASE}/measurement-point/all?page={page}&limit=1000")
        total_pages = data["totalPages"]
        for point in data["content"]:
            points[point["measurePointId"]] = point
        page += 1
    return points


# --------------------------------------------------------------------------- download

def parse_datetime(value):
    return datetime.fromisoformat(value) if value else None


def build_rows(response):
    """Convert a /measurement response into 15-minute CSV rows. Returns (rows, channel_labels)."""
    if isinstance(response, dict):
        response = [response]
    rows, labels = [], list(DEFAULT_CHANNEL_LABELS)
    for point in response or []:
        channels = {c["channelId"]: c["description"] for c in point.get("channel") or []}
        labels = [channels.get(i, labels[i - 1]) for i in (1, 2, 3, 4)]
        meter = (point.get("measurer") or [{}])[0]
        last_reading = parse_datetime(point.get("lastReadingDate"))
        last_reading_text = last_reading.strftime("%d-%m-%Y %H:%M") if last_reading else ""
        for item in point.get("measurement") or []:
            local, utc = parse_datetime(item.get("dateRange")), parse_datetime(item.get("utcRange"))
            if not local:
                continue
            rows.append([
                local.year, local.month, local.day, utc.hour if utc else "", local.hour,
                local.minute, (local.minute + 15) % 60,
                point.get("measurePointId"), point.get("coordinatorId"), meter.get("name", ""),
                point.get("subStation"), last_reading_text, "Sí" if meter.get("principal") else "No",
                item.get("channel1") or 0, item.get("channel2") or 0,
                item.get("channel3") or 0, item.get("channel4") or 0,
            ])
    rows.sort(key=lambda r: (r[0], r[1], r[2], r[4], r[5]))
    return rows, labels


def download(meter, info, year, month):
    """Run one request (one meter, one month). Returns (status, (rows, labels) or message)."""
    query = urllib.parse.urlencode({
        "measurePointId": meter, "period": f"{year}{month:02d}01000000", "channelId": CHANNELS,
        "tension": info["tension"], "subStation": info["subStation"],
    }, safe=",")
    try:
        response = get_json(f"{API_BASE}/measurement?{query}")
    except Exception as e:  # noqa: BLE001 - report any failure as an error status
        return "error", f"{type(e).__name__}: {e}"
    rows, labels = build_rows(response)
    if not rows:
        return "empty", "no data"
    return "ok", (rows, labels)


def write_csv(path, tasks, results):
    """Write all successful results to one CSV, in meter order from the settings, then chronologically."""
    labels = next(results[t][1] for t in tasks if t in results)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(BASE_HEADER + labels)
        for task in tasks:
            if task in results:
                writer.writerows(results[task][0])


# --------------------------------------------------------------------------- CLI

def parse_args():
    parser = argparse.ArgumentParser(
        description="Download 15-minute measurements from medidas2.coordinador.cl.")
    parser.add_argument("settings", nargs="?", default=str(DEFAULT_SETTINGS),
                        help="settings file (default: settings.json next to this script)")
    parser.add_argument("--output", default="output", help="output directory (default: ./output)")
    parser.add_argument("--workers", type=int, default=3, help="concurrent requests (default: 3)")
    args = parser.parse_args()
    try:
        args.start, args.end, args.meters = load_settings(args.settings)
    except (OSError, ValueError) as e:
        parser.error(str(e))
    return args


def main():
    args = parse_args()
    months = list(month_range(args.start, args.end))

    print("Loading measurement point catalog...")
    catalog = fetch_catalog()
    for meter in (m for m in args.meters if m not in catalog):
        print(f"  ! meter not found in catalog: {meter}", file=sys.stderr)
    meters = [m for m in args.meters if m in catalog]

    started = datetime.now()
    tasks = [(meter, year, month) for meter in meters for year, month in months]
    print(f"{len(tasks)} requests ({len(meters)} meters x {len(months)} months)")

    summary = {"ok": 0, "empty": 0, "error": 0}
    results = {}
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(download, m, catalog[m], y, mo): (m, y, mo) for m, y, mo in tasks}
        for future in as_completed(futures):
            meter, year, month = futures[future]
            status, detail = future.result()
            summary[status] += 1
            if status == "ok":
                results[(meter, year, month)] = detail
            message = f"  {detail}" if status != "ok" else ""
            print(f"[{STATUS_LABELS[status]:7}] {meter} {year}-{month:02d}{message}")

    if results:
        path = Path(args.output) / f"PRMTE_{started:%Y_%m_%d_%H_%M_%S}.csv"
        write_csv(path, tasks, results)
        print(f"Output file: {path}")
    else:
        print("No file written: no data was returned.")
    print(f"Summary: {summary['ok']} downloaded, {summary['empty']} without data, {summary['error']} failed")
    return 1 if summary["error"] else 0


def wait_for_enter():
    """Keep the console window open until Enter is pressed (skipped when there is no console input)."""
    try:
        input("\nPress Enter to exit...")
    except EOFError:
        pass


if __name__ == "__main__":
    exit_code = 1
    try:
        exit_code = main()
    finally:  # also pause after errors so the message stays visible
        wait_for_enter()
    sys.exit(exit_code)
