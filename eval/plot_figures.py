import json
from pathlib import Path

import matplotlib
import matplotlib.pyplot as plt
from matplotlib.axes import Axes

matplotlib.use("Agg")

# Needs matplotlib, which is not in the project venv. Run from the repo
# root with another Python that has it: python eval/plot_figures.py
ROOT = Path(__file__).resolve().parent
SCORES = ROOT / "results" / "scores.json"
FIGURES = ROOT / "figures"
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"
BLUE, ORANGE, AQUA, GRAY = "#257de0", "#f47230", "#00b894", "#9a9a9a"
CUTOFFS = (1, 3, 5, 10, 16)
CONFIGS = (
    ("F", "F  + Cohere rerank (production)"),
    ("E", "E  + knowledge graph"),
    ("D", "D  + query variants"),
    ("C", "C  dense + BM25, fused"),
    ("B", "B  BM25 only"),
    ("A", "A  dense only"),
)
CURVES = (
    ("F", "F  production", BLUE),
    ("C", "C  fused", ORANGE),
    ("A", "A  dense only", AQUA),
)
STAGES = (
    ("reached_grader", "Reached the grader"),
    ("fusion_document_cap", "Lost: cap of 6 per document"),
    ("not_retrieved", "Lost: not retrieved"),
    ("final_document_cap", "Lost: final cap of 3 per document"),
    ("outranked_in_fusion", "Lost: outranked in fusion"),
    ("outranked_by_reranker", "Lost: outranked by the reranker"),
)


def clean(axes: Axes) -> None:
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(GRID)
    axes.tick_params(length=0, colors=MUTED, labelsize=10)
    axes.set_axisbelow(True)


def titled(axes: Axes, title: str, subtitle: str) -> None:
    axes.set_title(f"{title}\n", loc="left", color=INK, fontsize=13,
                   fontweight="bold")
    axes.text(0, 1.03, subtitle, transform=axes.transAxes, color=MUTED,
              fontsize=10)


def save(figure: plt.Figure, name: str) -> None:
    figure.savefig(FIGURES / name, dpi=170, bbox_inches="tight",
                   facecolor="white")
    plt.close(figure)


def plot_mrr(levels: dict) -> None:
    figure, axes = plt.subplots(figsize=(8.4, 3.9))
    for row, (config, _) in enumerate(CONFIGS):
        score = levels[config]["mrr@10"]
        color = BLUE if config == "F" else GRAY
        axes.plot([score["low"], score["high"]], [row, row], color=color,
                  linewidth=2, solid_capstyle="round")
        axes.plot(score["mean"], row, "o", color=color, markersize=10,
                  markeredgecolor="white", markeredgewidth=2)
        axes.text(1.02, row, f"{score['mean']:.3f}", va="center", color=INK,
                  fontsize=11, fontweight="bold" if config == "F" else None)

    axes.set_yticks(range(len(CONFIGS)), [name for _, name in CONFIGS])
    axes.tick_params(axis="y", labelcolor=INK)
    axes.invert_yaxis()
    axes.set_xlim(0, 1)
    axes.grid(axis="x", color=GRID, linewidth=0.8)
    clean(axes)
    titled(axes, "Reranking puts the right passage near the top",
           "MRR@10 with 95 % bootstrap interval, 60 questions")
    save(figure, "mrr_by_config.png")


def plot_hits(levels: dict) -> None:
    figure, axes = plt.subplots(figsize=(8.4, 4.2))
    places = range(len(CUTOFFS))
    for config, name, color in CURVES:
        values = [levels[config][f"hit@{k}"]["mean"] * 100 for k in CUTOFFS]
        axes.plot(places, values, color=color, linewidth=2, marker="o",
                  markersize=8, markeredgecolor="white", markeredgewidth=1.5,
                  label=name)
        axes.annotate(f"{values[0]:.0f} %", (0, values[0]), (-8, 0),
                      textcoords="offset points", ha="right", va="center",
                      color=INK, fontsize=10)

    axes.set_xticks(places, [f"top {k}" for k in CUTOFFS])
    axes.set_xlim(-0.45, len(CUTOFFS) - 0.8)
    axes.set_ylim(0, 100)
    axes.set_yticks(range(0, 101, 25), [f"{v} %" for v in range(0, 101, 25)])
    axes.grid(axis="y", color=GRID, linewidth=0.8)
    clean(axes)
    axes.legend(frameon=False, loc="lower right", labelcolor=INK, fontsize=10)
    titled(axes, "Production finds a correct passage first for 80 % "
           "of questions",
           "Questions with at least one correct passage in the top K")
    save(figure, "hit_rate_by_k.png")


def plot_funnel(funnel: dict) -> None:
    figure, axes = plt.subplots(figsize=(8.4, 3.6))
    counts = [funnel[key] for key, _ in STAGES]
    colors = [BLUE] + [GRAY] * (len(STAGES) - 1)
    axes.barh(range(len(STAGES)), counts, height=0.55, color=colors)
    for row, count in enumerate(counts):
        axes.text(count + 1, row, str(count), va="center", color=INK,
                  fontsize=11)

    axes.set_yticks(range(len(STAGES)), [name for _, name in STAGES])
    axes.tick_params(axis="y", labelcolor=INK)
    axes.invert_yaxis()
    axes.set_xticks([])
    clean(axes)
    axes.spines["bottom"].set_visible(False)
    titled(axes, f"{counts[0]} of {sum(counts)} correct passages reach "
           "the grader", "Where each labelled passage ended, config F")
    save(figure, "funnel.png")


def main() -> None:
    report = json.loads(SCORES.read_text(encoding="utf-8"))
    FIGURES.mkdir(exist_ok=True)
    plot_mrr(report["chunk_level"])
    plot_hits(report["chunk_level"])
    plot_funnel(report["funnel"])


if __name__ == "__main__":
    main()
