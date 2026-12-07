"""Summarize paired engineering workflow observations without imputing failures."""

import csv
from collections import defaultdict
from pathlib import Path
from statistics import median

from .models import Port


FIELDS = ("operator", "task", "order", "workflow", "active_seconds", "wall_seconds", "passed", "assisted")
WORKFLOWS = {"reference", "workspace"}


def trial(file: Path):
    pairs = defaultdict(dict)
    with file.open(newline="", encoding="utf-8-sig") as source:
        rows = csv.DictReader(source)
        if tuple(rows.fieldnames or ()) != FIELDS:
            raise ValueError(f"Trial columns must be {', '.join(FIELDS)}")
        for line, row in enumerate(rows, start=2):
            key = row["operator"], row["task"]
            workflow = row["workflow"]
            order = row["order"]
            if (None in row or not all(value and value.strip() for value in key)
                    or order not in ("1", "2") or workflow not in WORKFLOWS or workflow in pairs[key]
                    or row["passed"] not in ("0", "1") or row["assisted"] not in ("0", "1")):
                raise ValueError(f"Trial row {line}: invalid or duplicate observation")
            active = Port("s", 1e-9).check(float(row["active_seconds"]), "active_seconds")
            wall = Port("s", active).check(float(row["wall_seconds"]), "wall_seconds")
            pairs[key][workflow] = {
                "order": int(order), "active_seconds": active, "wall_seconds": wall,
                "passed": row["passed"] == "1", "assisted": row["assisted"] == "1",
            }
    if not pairs or any(pair.keys() != WORKFLOWS or {row["order"] for row in pair.values()} != {1, 2}
                        for pair in pairs.values()):
        raise ValueError("Provide two observations in distinct orders for every operator and task.")
    operators = {operator for operator, _ in pairs}
    tasks = {}
    for task in sorted({task for _, task in pairs}):
        matched = [pair for (_, name), pair in pairs.items() if name == task]
        total = len(matched)
        unaided = {key: sum(pair[key]["passed"] and not pair[key]["assisted"] for pair in matched)
                   for key in ("reference", "workspace")}
        timings = [pair for pair in matched if all(row["passed"] and not row["assisted"] for row in pair.values())]
        orders = {pair["workspace"]["order"] for pair in timings}
        differences = ({clock: median(pair["reference"][clock] - pair["workspace"][clock] for pair in timings)
                        for clock in ("active_seconds", "wall_seconds")} if orders == {1, 2} else None)
        tasks[task] = {"pairs": total, "unaided_correct": unaided, "timed_pairs": len(timings),
                       "workspace_positions_in_timed_pairs": sorted(orders), "median_seconds_saved": differences}
    return {"operators": len(operators), "tasks": tasks}
