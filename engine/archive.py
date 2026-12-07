"""Persistent, seekable interval records and bounded report previews."""

import json
from array import array
from collections.abc import Sequence
from pathlib import Path


def materialize(original, values):
    """Replace each external series with the exact samples used for execution."""
    if isinstance(original, dict):
        if set(original) == {"file", "column"}:
            return values
        if isinstance(values, dict):
            return {key: materialize(item, values.get(key)) for key, item in original.items()}
    return original


def portable_configuration(config, resolved):
    values = {key: resolved.get(key) for key in ("inputs", "gateway", "command_delay", "gateways",
                                                "channels", "settlement", "tests")}
    experiment = materialize(config["experiment"], values)
    return config | {"experiment": experiment}


class RowJournal(Sequence):
    def __init__(self, path):
        self.file = path.open("x+b")
        self.offsets = array("Q")
        self.end = 0

    def append(self, row):
        data = (json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n").encode()
        self.file.seek(self.end)
        self.file.write(data)
        self.offsets.append(self.end)
        self.end += len(data)

    def __len__(self):
        return len(self.offsets)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        self.file.seek(self.offsets[index])
        return json.loads(self.file.readline())

    def close(self):
        self.file.close()


class RunArchive:
    def __init__(self, directory, run_id):
        self.path = Path(directory) / run_id
        self.path.mkdir(mode=0o700, parents=True, exist_ok=False)
        self.rows = RowJournal(self.path / "intervals.jsonl")
        self.ledger = (self.path / "settlement.jsonl").open("xb")
        self.settlement_offsets = array("Q")
        self.flexibility_offsets = {}

    def settlement(self, kind, value):
        position = self.ledger.tell()
        if kind == "interval":
            self.settlement_offsets.append(position)
        else:
            self.flexibility_offsets[value["start"]] = position
        data = json.dumps({"kind": kind, "record": value}, separators=(",", ":"), allow_nan=False)
        self.ledger.write((data + "\n").encode())

    def publish(self, record, resolved, config, metadata):
        intervals = len(self.rows)
        width = max(1, len(resolved["manifest"]["outputs"]))
        count = min(intervals, 900, max(2, 45_000 // width))
        indices = ([round(i * (intervals - 1) / (count - 1)) for i in range(count)]
                   if count >= 2 else list(range(count)))
        tests = {name: (test | {"expected": [test["expected"][i] for i in indices]}
                        if "expected" in test else test)
                 for name, test in resolved["tests"].items()}
        preview = record | {
            "interval_count": intervals, "rows": [self.rows[i] for i in indices],
            "archive": record["run"], "workspace": metadata or {},
            "interval_indices": indices,
            "resolved": {"manifest": resolved["manifest"], "tests": tests,
                         "recovery": resolved["recovery"]},
        }
        with (self.path / "experiment.json").open("x", encoding="utf-8") as file:
            json.dump(resolved, file, allow_nan=False, separators=(",", ":"))
        with (self.path / "offsets.bin").open("xb") as file:
            self.rows.offsets.tofile(file)
        with (self.path / "settlement-offsets.bin").open("xb") as file:
            self.settlement_offsets.tofile(file)
        portable = portable_configuration(config, resolved)
        documents = {
            "configuration.json": config,
            "archive.json": {
                "run": record["run"], "workspace": metadata or {}, "status": record["status"],
                "interval_count": intervals, "start": resolved["times"][0], "controller": record["controller"].get("id")
                or record["controller"].get("version") or record["controller"].get("type", "schedule"),
                "settlement_span": resolved["settlement"]["interval_steps"] if resolved["settlement"] else None,
                "warmup": resolved["warmup"], "configuration_sha256": record["configuration_sha256"],
            },
            "flexibility-offsets.json": self.flexibility_offsets,
        }
        if portable != config:
            documents["replay.json"] = portable
        for name, value in documents.items():
            with (self.path / name).open("x", encoding="utf-8") as file:
                json.dump(value, file, allow_nan=False, separators=(",", ":"))
        self.rows.file.flush()
        self.ledger.flush()
        temporary = self.path / "report.pending"
        with temporary.open("x", encoding="utf-8") as file:
            json.dump(preview, file, allow_nan=False, separators=(",", ":"))
        temporary.replace(self.path / "report.json")
        return preview

    def close(self):
        self.rows.close()
        self.ledger.close()


def read_window(directory, start, count):
    from itertools import islice
    from struct import unpack

    file = directory / "report.json"
    if not file.is_file():
        raise ValueError("Archived run is unavailable.")
    summary = json.loads(file.read_text())
    width = max(1, len(summary["resolved"]["manifest"]["outputs"]))
    total = summary["interval_count"]
    if not 0 <= start < total or not 1 <= count <= 900:
        raise ValueError("Select an interval range within the archived run.")
    count = min(count, total - start, max(2, 45_000 // width))
    with (directory / "intervals.jsonl").open("rb") as traces:
        offsets = directory / "offsets.bin"
        if offsets.is_file():
            with offsets.open("rb") as index:
                index.seek(start * 8)
                positions = unpack(f"={count}Q", index.read(count * 8))
            rows = []
            for position in positions:
                traces.seek(position)
                rows.append(json.loads(traces.readline()))
        else:
            rows = list(map(json.loads, islice(traces, start, start + count)))
    resolved = summary["resolved"]
    if any("expected" in test for test in resolved["tests"].values()):
        original = json.loads((directory / "experiment.json").read_text())["tests"]
        resolved["tests"] = {name: (test | {"expected": test["expected"][start:start + count]}
                                   if "expected" in test else test)
                             for name, test in original.items()}
    return summary | {"rows": rows, "interval_range": [start, start + count],
                      "interval_indices": list(range(start, start + count))}


def settlement_at(directory, index, start):
    """Select the actual billing period and optional flexibility event for an interval."""
    from struct import unpack

    description = directory / "archive.json"
    offsets = directory / "settlement-offsets.bin"
    if not description.is_file() or not offsets.is_file():
        return {}
    meta = json.loads(description.read_text())
    span, warmup = meta["settlement_span"], meta["warmup"]
    if not span or index < warmup:
        return {}
    output = {}
    with (directory / "settlement.jsonl").open("rb") as file:
        with offsets.open("rb") as positions:
            positions.seek((index - warmup) // span * 8)
            data = positions.read(8)
        if data:
            file.seek(unpack("=Q", data)[0])
            output["period"] = json.loads(file.readline())["record"]
        positions = json.loads((directory / "flexibility-offsets.json").read_text())
        if start in positions:
            file.seek(positions[start])
            output["flexibility"] = json.loads(file.readline())["record"]
    return output
