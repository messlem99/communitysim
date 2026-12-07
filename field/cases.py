"""Reproduce the published field-case inputs from pinned source files."""

import csv
import gzip
import json
from hashlib import sha256
from io import BytesIO, StringIO
from math import fsum, hypot, isfinite
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree
from zipfile import ZipFile

from engine.workflow import run


HERE = Path(__file__).resolve().parent
EIGG = "https://raw.githubusercontent.com/TahaAhmedSiddiqui/Energy-Modelling---Isle-of-Eigg/86a3469f1191de291043b62e3cb0fee3746cff2d/1.%20Current%20Scenario/"
QILING = "https://raw.githubusercontent.com/tycmj-seu/Measured-power-data-in-Qiling-line/e18bc5d9ae529d209619cc29fa87b77400f35e9b/Original%20Data%20and%20Simulation%20Results.xlsx"
SOURCES = {
    "demand.csv": (EIGG + "1.%20Input/demand.csv",
                   "6cc41c1aa48d3b8f2463cf449e4de783ed4ef0170b373e519af2c9d22044a38b"),
    "profile.csv": (EIGG + "1.%20Input/demand_timeseries.csv",
                    "6fe78795a169042936e0dce68cd8ee5a938e6d3e5bef5929ddd7f0c7fc59cfb1"),
    "balance.csv": (EIGG + "3.%20Output/EnergyBalance.csv",
                    "a5dbeb32e11058c63f6bc3719ad78cd2ff4197a7bfc98c511b3fb17c4f213169"),
    "leaf.csv": (
        "https://raw.githubusercontent.com/batterysim/nissan-leaf-data/b2222ed14a678424c1ba4cd07b4adea38b9d08b0/data/NissanLeaf-cell-Low-Current-HPPC-25C-2.csv",
        "8b4135978f150d465dbd5b83f55f7235b8fbd0c39a91fa9033a65c11622f6bf1",
    ),
    "qiling.xlsx": (QILING, "fc8f78ea9efec797c6ca24609556f3fa02db8235d4a4b37d8841413dc868e01e"),
}


def source(cache, name, sources=SOURCES):
    url, expected = sources[name]
    location = cache / name
    if location.exists():
        data = location.read_bytes()
    else:
        with urlopen(url, timeout=30) as response:
            data = response.read(50_000_001)
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"{name}: source checksum differs from the pinned revision")
    if not location.exists():
        cache.mkdir(parents=True, exist_ok=True)
        location.write_bytes(data)
    return data


def table(cache, name):
    return csv.DictReader(StringIO(source(cache, name).decode("utf-8-sig"), newline=""))


def config(seconds, channels, tests):
    return {
        "installation": {
            "components": {name: {"type": "gain"} for name in channels},
            "expose": {name: {"access": "read", "source": name + ".power"} for name in channels},
        },
        "experiment": {
            "start": "2001-01-01T00:00:00Z",
            "seconds": seconds,
            "steps": len(next(iter(channels.values()))),
            "inputs": {name + ".power": values for name, values in channels.items()},
            "tests": tests,
        },
    }


def eigg(cache):
    hours = tuple(range(1, 8761))
    annual, = [float(row["value"]) for row in table(cache, "demand.csv") if row["fuel"] == "Power"]
    profile = {int(row["hour"]): float(row["value"]) for row in table(cache, "profile.csv")
               if row["fuel"] == "Power"}
    external = {hour: [] for hour in hours}
    reported = {}
    for row in table(cache, "balance.csv"):
        if row["Fuel"] != "Power":
            continue
        hour, value = int(row["Hour"]), float(row["Value"])
        if row["Technology"] == "Demand":
            if hour in reported:
                raise ValueError("duplicate reported electricity demand hour")
            reported[hour] = -value
        else:
            external[hour].append(value)
    if set(hours) != profile.keys() or set(hours) != reported.keys() or not all(external.values()):
        raise ValueError("Eigg study must contain all 8,760 electricity intervals")
    planned = [annual * profile[hour] for hour in hours]
    reconstructed = [fsum(external[hour]) for hour in hours]
    reference = [reported[hour] for hour in hours]
    benchmark = config(3600, {"supply": reconstructed, "planning": planned, "reported": reference}, {
        "published_balance": {"metric": "trace", "signal": "supply.power",
                              "expected": reference, "max": 1e-6},
        "planning_input_match": {"metric": "trace", "signal": "planning.power",
                                 "expected": reference, "max": .01},
    })
    totals = {
        "published_demand_kwh": fsum(reference),
        "reconstructed_supply_kwh": fsum(reconstructed),
        "stated_annual_input_kwh": annual,
        "profile_weighted_input_kwh": fsum(planned),
        "published_minus_profile_weighted_kwh": fsum(reference) - fsum(planned),
    }
    return benchmark, totals


def read_qiling(cache):
    # This pinned workbook has one sheet, numeric data rows, and shared-string column headers.
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with ZipFile(BytesIO(source(cache, "qiling.xlsx"))) as workbook:
        strings = [node.text for node in ElementTree.fromstring(workbook.read("xl/sharedStrings.xml"))
                   .iter(ns + "t")]
        sheet = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
    rows = iter(sheet.iter(ns + "row"))
    headers = [strings[int(item.findtext(ns + "v"))] for item in next(rows)]
    if headers[:4] != ["Time(h)", "Original Power(kW)", "Ideal LP(kW)", "Moving Average(kW)"]:
        raise ValueError("unexpected Qiling workbook columns")
    actual, published = [], []
    for index, row in enumerate(rows):
        values = {item.attrib["r"].rstrip("0123456789"): item.findtext(ns + "v") for item in row}
        hour, power, average = (float(values[col]) for col in ("A", "B", "D"))
        if not all(map(isfinite, (hour, power, average))) or abs(hour * 60 - index) > .0031:
            raise ValueError("Qiling workbook timestamps are not one-minute samples")
        actual.append(power)
        published.append(average)
    if len(actual) != 1440:
        raise ValueError("Qiling workbook must contain 1,440 one-minute samples")
    return actual, published


def qiling(cache):
    actual, published = read_qiling(cache)
    train = range(60, 660)
    holdout = range(780, 1380)

    def smooth(center, width):
        radius = width // 2
        return fsum(actual[center - radius:center + radius + 1]) / width

    def residuals(width, indices):
        return [published[i] - smooth(i, width) for i in indices]

    _, width = min((hypot(*residuals(width, train)), width) for width in range(1, 122, 2))
    bias = fsum(residuals(width, train)) / len(train)
    indices = range(60, 1380)
    validation_window = [holdout.start - indices.start, holdout.stop - indices.start]
    raw = [smooth(i, width) for i in indices]
    corrected = [value + bias for value in raw]
    expected = [published[i] for i in indices]
    benchmark = config(60, {
        "measured": [actual[i] for i in indices], "uncorrected": raw,
        "reconstructed": corrected, "published": expected,
    }, {
        "moving_average_holdout": {
            "metric": "trace", "signal": "reconstructed.power", "expected": expected,
            "statistic": "rmse", "window": validation_window, "max": .001,
        },
    })
    # The workbook gives elapsed hour, so the calendar date is a plotting anchor.
    benchmark["experiment"]["start"] = "2001-01-01T01:00:00Z"
    metrics = {
        "window_minutes": width, "calibration_offset_kw": bias,
        "validation_samples": len(holdout),
        "uncorrected_holdout_rmse_kw": hypot(*residuals(width, holdout)) / len(holdout) ** .5,
    }
    return benchmark, metrics


def packaged(name):
    if name not in ("eigg", "leaf"):
        raise ValueError("unknown packaged field case")
    with gzip.open(HERE / f"{name}.json.gz", "rt", encoding="utf-8") as file:
        return json.load(file)


def packaged_eigg():
    return packaged("eigg")


def execute(name, output, rebuild=False):
    if name in ("eigg", "leaf") and not rebuild:
        item = packaged(name)
        benchmark, metrics = item["config"], item["metrics"]
    else:
        from .epfl import epfl
        from .leaf import leaf

        prepare = {"eigg": eigg, "qiling": qiling, "leaf": leaf, "epfl": epfl}[name]
        benchmark, metrics = prepare(output / "sources")
    output.mkdir(parents=True, exist_ok=True)
    configuration = output / f"{name}.json"
    report_path = output / f"{name}-run.json"
    configuration.write_text(json.dumps(benchmark, allow_nan=False, separators=(",", ":")) + "\n")
    report = run(benchmark, output)
    report_path.write_text(json.dumps(report, allow_nan=False, separators=(",", ":")) + "\n")
    if name == "epfl":
        from .epfl import SOURCES as provenance
        source_names = provenance.keys()
    else:
        provenance = SOURCES
        source_names = {
            "eigg": ("demand.csv", "profile.csv", "balance.csv"),
            "qiling": ("qiling.xlsx",), "leaf": ("leaf.csv",),
        }[name]
    return {
        "case": name, "metrics": metrics, "tests": report["tests"], "status": report["status"],
        "sources": [{"url": provenance[key][0], "sha256": provenance[key][1]} for key in source_names],
        "configuration": str(configuration), "report": str(report_path),
    }
