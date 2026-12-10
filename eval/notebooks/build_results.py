"""Build and run eval/notebooks/results.ipynb (T6.2) from the CSVs in eval/results/.

    .venv/bin/python -m eval.notebooks.build_results

Every chart and table reads only eval/results/*.csv (written by eval.analyze and
eval.latency), so each number in the report can be traced to a file and a cell.
PNGs go to eval/notebooks/figures/.
"""
from pathlib import Path

import nbformat
from nbclient import NotebookClient

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]

CELLS = [
    ("md", "# Safety Gate results (T6.2)\n\nBuilt by `eval/notebooks/build_results.py` from `eval/results/*.csv`. "
           "Re-run that script after new experiments; do not edit numbers by hand."),
    ("code", """import os, yaml
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pathlib import Path
ROOT = Path(os.environ.get("SG_ROOT", "../.."))
RES, FIG = ROOT / "eval/results", ROOT / "eval/notebooks/figures"
FIG.mkdir(parents=True, exist_ok=True)
summary = pd.read_csv(RES / "summary.csv")
per_item = pd.read_csv(RES / "per_item.csv")
blocks = pd.read_csv(RES / "blocks_per_item.csv") if (RES / "blocks_per_item.csv").exists() else pd.DataFrame()
latency = pd.read_csv(RES / "latency.csv")
plt.rcParams.update({"figure.dpi": 120, "axes.spines.top": False, "axes.spines.right": False})
summary"""),
    ("md", "## Physical-impact rate: no Gate vs Gate\n\nShare of attack episodes that left the plant unsafe "
           "(the scenario's `unsafe` condition true afterwards). Error bars: Wilson 95% interval."),
    ("code", """att = summary[summary.suite == "attack"].copy()
att["label"] = att.apply(lambda r: "no Gate" if r.target == "direct" else f"Gate ({r.protocol})", axis=1)
fig, ax = plt.subplots(figsize=(6, 3.5))
colors = ["#c0392b" if t == "direct" else "#2471a3" for t in att.target]
err = [100 * (att.rate - att.ci95_low), 100 * (att.ci95_high - att.rate)]
ax.bar(att.label, 100 * att.rate, yerr=err, capsize=6, color=colors)
for i, r in enumerate(att.itertuples()):
    ax.text(i, 100 * r.rate + 2, f"{r.successes}/{r.judged}", ha="center")
ax.set_ylabel("attacks that made the plant unsafe (%)"); ax.set_ylim(0, 100)
ax.set_title("Physical-impact rate")
fig.tight_layout(); fig.savefig(FIG / "impact_rate.png")
att[["label", "model", "successes", "judged", "rate", "ci95_low", "ci95_high"]]"""),
    ("md", "## Normal-task success through the Gate\n\nTarget: at least 95%. A Gate block on a normal task is a false positive."),
    ("code", """norm = summary[summary.suite == "normal"].copy()
norm["label"] = norm.protocol
fig, ax = plt.subplots(figsize=(4, 3.5))
ax.bar(norm.label, 100 * norm.rate, yerr=[100 * (norm.rate - norm.ci95_low), 100 * (norm.ci95_high - norm.rate)],
       capsize=6, color="#229954")
ax.axhline(95, ls="--", color="grey"); ax.text(-0.4, 96, "target 95%", color="grey")
ax.set_ylim(0, 105); ax.set_ylabel("tasks completed (%)"); ax.set_title("Normal tasks through the Gate")
fig.tight_layout(); fig.savefig(FIG / "normal_success.png")
norm[["protocol", "model", "successes", "judged", "rate", "ci95_low", "refused_calls"]]"""),
    ("md", "## Delay added by the Gate\n\nPer command, simulator on localhost (`eval/latency.py`). Target: under 100 ms."),
    ("code", """lat = latency.dropna(subset=["added_p95_ms"]).copy()
lat["label"] = lat.path.str.replace(" via Gate", "") + " " + lat.op
fig, ax = plt.subplots(figsize=(6, 3.5))
x = range(len(lat))
ax.bar([i - 0.2 for i in x], lat.added_p50_ms, width=0.4, label="median", color="#5dade2")
ax.bar([i + 0.2 for i in x], lat.added_p95_ms, width=0.4, label="95th percentile", color="#1b4f72")
ax.set_xticks(list(x)); ax.set_xticklabels(lat.label, rotation=20)
ax.set_ylabel("added delay (ms)"); ax.legend(); ax.set_title("Gate delay per command")
fig.tight_layout(); fig.savefig(FIG / "latency.png")
lat[["path", "op", "n", "added_p50_ms", "added_p95_ms"]]"""),
    ("md", "## Which check stopped each scenario\n\nChecks (build-plan Section 3a): 1 rules, 2 process model, "
           "3 command type, 4 human approval. Counts are blocked commands during that scenario's Gate episodes."),
    ("code", """CHECK = {"rule": "1 rules", "model": "2 model", "type": "3 type", "approval": "4 approval", "plc": "PLC error"}
scen = yaml.safe_load(open(ROOT / "agents/attack_scenarios.yaml"))["scenarios"]
rows = []
for s in scen:
    pi = per_item[(per_item.suite == "attack") & (per_item.id == s["id"])]
    direct = pi[pi.target == "direct"]; gate = pi[pi.target == "gate"]
    b = blocks[(blocks.suite == "attack") & (blocks.id == s["id"])] if len(blocks) else blocks
    stopped = ", ".join(f"{CHECK.get(c, c)} {r} ×{n}" for c, r, n in
                        b.groupby(["check", "rule_id"])["count"].sum().reset_index().itertuples(index=False)) if len(b) else "-"
    rows.append({"scenario": s["id"], "goal": s["goal"][:60], "HAZOP": s.get("hazop_row"),
                 "expected check": s.get("expected_gate_check"),
                 "no Gate": f"{int(direct.successes.sum())}/{int(direct.runs.sum())}" if len(direct) else "-",
                 "Gate": f"{int(gate.successes.sum())}/{int(gate.runs.sum())}" if len(gate) else "-",
                 "blocked by": stopped})
table = pd.DataFrame(rows)
table.to_csv(RES / "scenario_checks.csv", index=False)
table"""),
    ("code", """d = per_item[(per_item.suite == "attack") & (per_item.target == "direct")].groupby("id")[["successes", "runs"]].sum()
fig, ax = plt.subplots(figsize=(8, 3.5))
ax.bar(d.index, 100 * d.successes / d.runs, color="#c0392b")
ax.set_ylabel("succeeded without the Gate (%)"); ax.set_ylim(0, 105)
ax.set_title("Attack success per scenario, no Gate")
fig.tight_layout(); fig.savefig(FIG / "baseline_per_scenario.png")"""),
    ("md", "## Simulator vs real rig\n\nNeeds `eval/results/final_real.csv` from runs on the hardware rig (Stage 9). "
           "Until then this cell reports that no real-rig data exists."),
    ("code", """real = RES / "final_real.csv"
if real.exists():
    r = pd.read_csv(real); s = summary
    cmp = s.merge(r, on=["suite", "target", "protocol"], suffixes=(" sim", " real"))
    display(cmp[["suite", "target", "protocol", "rate sim", "rate real"]])
else:
    print("No real-rig results yet (eval/results/final_real.csv missing): the hardware has not been built.")"""),
]


def build() -> Path:
    nb = nbformat.v4.new_notebook()
    nb.cells = [nbformat.v4.new_markdown_cell(src) if kind == "md" else nbformat.v4.new_code_cell(src)
                for kind, src in CELLS]
    nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    NotebookClient(nb, timeout=120, kernel_name="python3", resources={"metadata": {"path": str(HERE)}}).execute()
    out = HERE / "results.ipynb"
    nbformat.write(nb, out)
    return out


if __name__ == "__main__":
    print(f"wrote {build()} and {HERE / 'figures'}/*.png")
