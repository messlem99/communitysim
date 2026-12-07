"""Generate the controller comparison figures from the recorded results."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

from matplotlib import pyplot as plt
from matplotlib.ticker import PercentFormatter


COLORS = ("#4e7191", "#127563", "#b65143", "#835799")


def save(fig, target):
    fig.savefig(target, metadata={"Date": None})
    if Path(target).suffix == ".svg":
        text = Path(target).read_text(encoding="utf-8")
        Path(target).write_text("\n".join(line.rstrip() for line in text.splitlines()) + "\n", encoding="utf-8")
    plt.close(fig)


def figure(campaign, target):
    """Show count-based detection and false-alarm rates at each threshold."""
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.hashsalt": "controller-verification", "svg.fonttype": "none"})
    fig, axes = plt.subplots(1, 2, figsize=(9.2, 4), layout="constrained")
    variants = [
        ("Aggregate 1%", campaign["aggregate_sensitivity"]["0.01"]),
        ("Aggregate 2%", campaign["aggregate"]),
        ("Aggregate 5%", campaign["aggregate_sensitivity"]["0.05"]),
        ("Detailed", campaign["detailed"]),
    ]
    for ax, title, rate, count, total in zip(axes, ("Fault detection", "False positives"),
        ("detection_rate", "false_positive_rate"), ("detected", "false_positives"),
        (campaign["operational_failures"], campaign["valid_runs"]), strict=True):
        values = [entry[rate] for _, entry in variants]
        bars = ax.barh([name for name, _ in variants], values, color=[COLORS[0]] * 3 + [COLORS[1]], height=.55)
        ax.invert_yaxis()
        ax.bar_label(bars, labels=[f"{entry[count]}/{total}" for _, entry in variants], padding=5, fontsize=9)
        ax.set_title(title, loc="left", fontsize=13, fontweight="bold")
        ax.set_xlim(0, 1.15)
        ax.set_xticks([0, .25, .5, .75, 1])
        ax.xaxis.set_major_formatter(PercentFormatter(1))
        ax.grid(axis="x", linestyle=":", alpha=.5)
        ax.set_axisbelow(True)
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
    save(fig, target)


def trajectories(methods, target):
    """Compare four controllers over one shared-trunk trace."""
    plt.rcParams.update({"font.family": "DejaVu Sans", "svg.hashsalt": "controller-trajectories", "svg.fonttype": "none"})
    selected = methods["groups"]["shared_trunk/winter"]["controllers"]
    signals = ("applied_kw", "west_voltage_pu")
    identical = all(all(abs(a - b) < 1e-8 for a, b in zip(selected["mpc"][key], selected["emhass"][key], strict=True))
                    for key in signals)
    labels = {"rules": "Rules", "mpc": "MPC and EMHASS" if identical else "MPC", "rl_11": "Q-learning"}
    if not identical:
        labels["emhass"] = "EMHASS"
    fig, axes = plt.subplots(2, 1, figsize=(9.2, 5), sharex=True, layout="constrained")
    for color, (key, label) in zip(COLORS, labels.items()):
        trace = selected[key]
        steps = range(len(trace["applied_kw"]))
        axes[0].step(steps, trace["applied_kw"], label=label, where="post", color=color, linewidth=1.6)
        axes[1].plot(steps, trace["west_voltage_pu"], color=color, linewidth=1.6, marker="o", markersize=3)
    axes[0].legend(loc="upper center", bbox_to_anchor=(.5, 1.20), ncol=len(labels), frameon=False)
    axes[0].set_ylabel("Battery power (kW)")
    axes[1].set_ylabel("West voltage (pu)")
    axes[1].set_xlabel("Interval index")
    axes[1].axhline(.95, color="#666", linestyle="--", linewidth=1)
    for ax in axes:
        ax.grid(linestyle=":", alpha=.44)
        ax.spines[["top", "right"]].set_visible(False)
    save(fig, target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("methods", type=Path)
    parser.add_argument("--output", type=Path, default=Path("field"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    figure(json.loads(args.campaign.read_text()), args.output / "controller-detection.svg")
    trajectories(json.loads(args.methods.read_text()), args.output / "controller-trajectories.svg")
