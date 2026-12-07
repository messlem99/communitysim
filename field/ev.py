"""Replay published CCS requests and station limits against measured AC charging."""

import argparse
import json
from collections import defaultdict
from datetime import datetime
from io import BytesIO
from math import fsum, hypot
from pathlib import Path

from engine.workflow import run

from .cases import source


URL = "https://raw.githubusercontent.com/DESL-EPFL/Level-3-EV-charging-dataset/680bc3bb751f86a47db32a5641f09dcfa079caae/Measurement_data.xlsx"
HASH = "a0a489e2897ec79235ed914376ab7751ab21c68418543234a60042eaee73a89c"
START, STOP = datetime(2022, 4, 12), datetime(2022, 4, 26)
AC_LIMIT_KW = 172.5
RMSE_LIMIT_KW = 10


def assess(cache):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise ValueError("Install the validation extra for XLSX support.") from exc

    payload = source(cache, "Measurement_data.xlsx", {"Measurement_data.xlsx": (URL, HASH)})
    book = load_workbook(BytesIO(payload), read_only=True, data_only=True)
    sessions = defaultdict(list)
    try:
        for sheet in book:
            rows = sheet.values
            header = next(rows)
            columns = [header.index(name) for name in ("Date and time", "CCS", "Session", "P (W)", "Pset (W)", "Preq (W)")]
            for raw in rows:
                when, plug, session, measured, limit, requested = (raw[index] for index in columns)
                if when is None or when < START:
                    continue
                if when >= STOP:
                    break
                if session is not None and all(type(value) in (int, float) and value >= 0
                                               for value in (measured, limit, requested)):
                    sessions[(plug, session)].append((when, measured / 1000, limit / 1000, requested / 1000))
    finally:
        book.close()

    errors = []
    summaries = []
    for (plug, identifier), rows in sorted(sessions.items()):
        if len(rows) < 5 or any((b[0] - a[0]).total_seconds() != 60 for a, b in zip(rows, rows[1:])):
            continue
        _, measured, limit, requested = zip(*rows, strict=True)
        config = {
            "installation": {
                "meters": {"station": "operator"},
                "components": {"vehicle": {"type": "charger", "meter": "station",
                                           "parameters": {"capacity": 2000, "power": AC_LIMIT_KW}}},
            },
            "experiment": {
                "start": "2001-01-01T00:00:00Z", "steps": len(rows), "seconds": 60,
                "inputs": {"vehicle.connected": 1, "vehicle.arrival": 0,
                           "vehicle.request": list(requested), "vehicle.station_limit": list(limit)},
            },
        }
        report = run(config, cache)
        if report["status"] != "completed":
            raise ValueError(report["errors"][0]["error"])
        predicted = [row["signals"]["meter/station.power"] for row in report["rows"]]
        residuals = [simulated - actual for simulated, actual in zip(predicted, measured, strict=True)]
        errors.extend(residuals)
        summaries.append({
            "plug": plug, "session": identifier, "samples": len(rows), "start_source_time": rows[0][0].isoformat(),
            "rmse_kw": hypot(*residuals) / len(rows)**.5,
            "measured_ac_kwh": fsum(measured) / 60, "simulated_ac_kwh": fsum(predicted) / 60,
            "limited_samples": sum(cap < request for cap, request in zip(limit, requested, strict=True)),
        })
    if not summaries:
        raise ValueError("No complete sessions matched the declared window.")
    rmse = hypot(*errors) / len(errors)**.5
    return {
        "source": {"url": URL, "sha256": HASH}, "window": [START.isoformat(), STOP.isoformat()],
        "samples": len(errors), "sessions": len(summaries),
        "limited_samples": sum(item["limited_samples"] for item in summaries),
        "rmse_kw": rmse, "rmse_limit_kw": RMSE_LIMIT_KW, "passed": rmse <= RMSE_LIMIT_KW,
        "mae_kw": fsum(map(abs, errors)) / len(errors),
        "maximum_error_kw": max(map(abs, errors)), "bias_kw": fsum(errors) / len(errors),
        "session_results": summaries,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("out/ev-study/sources"))
    args = parser.parse_args()
    result = assess(args.cache)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result["passed"] else 1)
