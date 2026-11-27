"""SEN421 Topic 12 - Serverless vs. always-on cost model for a small web API.

All prices: AWS, US East (N. Virginia) us-east-1, on-demand, accessed 27 Nov 2026.
Free tiers are NOT included (they are temporary and only for new accounts).
Data transfer out and logging are excluded: they are the same for every option.

Run:  python3 cost_model.py   -> prints tables, writes figures and results.json
"""
import json
import math
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HOURS = 730            # hours per month (AWS convention)
SEC = HOURS * 3600     # seconds per month

# ---------------------------------------------------------------- prices
P = {
    "lambda_req": 0.20 / 1e6,            # USD per request              [Lambda pricing]
    "lambda_gbs_x86": 0.0000166667,      # USD per GB-second, x86       [Lambda pricing]
    "lambda_gbs_arm": 0.0000133334,      # USD per GB-second, Arm       [Lambda pricing]
    "apigw_http": 1.00 / 1e6,            # USD per request, first 300M  [API Gateway pricing]
    "ec2_t4g_small": 0.0168,             # USD per hour (2 vCPU, 2 GiB) [EC2 on-demand]
    "ebs_gp3": 0.08,                     # USD per GB-month             [EBS pricing]
    "fargate_vcpu_arm": 0.0000089944 * 3600,   # USD per vCPU-hour, Linux/Arm [Fargate pricing]
    "fargate_gb_arm": 0.0000009889 * 3600,     # USD per GB-hour,  Linux/Arm  [Fargate pricing]
    "alb_hour": 0.0225,                  # USD per ALB-hour             [ELB pricing]
    "alb_lcu": 0.008,                    # USD per LCU-hour             [ELB pricing]
    "ipv4": 0.005,                       # USD per public IPv4 per hour [VPC pricing]
}

# ---------------------------------------------------------------- workload assumptions
A = {
    "mem_mb": 512,          # Lambda memory size
    "dur_ms": 120,          # average billed Lambda duration
    "cpu_ms": 20,           # CPU time per request on an always-on server (rest is I/O wait)
    "peak_ratio": 3.0,      # peak hour rate / monthly average rate
    "t4g_baseline": 0.20,   # t4g.small baseline CPU per vCPU (no surplus credits)
    "fargate_util": 0.60,   # target CPU utilisation for Fargate tasks
    "fargate_vcpu": 0.5, "fargate_gb": 1.0,
    "ebs_gb": 8,
    "kb_per_req": 10,       # request + response size through the ALB
}


def per_instance_capacity_vm(a=A):
    """Sustained requests/s one t4g.small serves while staying at baseline CPU."""
    return 2 * a["t4g_baseline"] / (a["cpu_ms"] / 1000)


def per_task_capacity_fargate(a=A):
    return a["fargate_vcpu"] * a["fargate_util"] / (a["cpu_ms"] / 1000)


def alb_cost(avg_rps, a=A):
    """ALB hourly charge + LCUs (new connections: 25/s per LCU, bytes: 1 GB/h per LCU)."""
    lcu_conn = avg_rps / 25.0                       # worst case: one connection per request
    lcu_bytes = avg_rps * a["kb_per_req"] * 3600 / 1e6
    lcu = max(lcu_conn, lcu_bytes)
    return HOURS * (P["alb_hour"] + lcu * P["alb_lcu"] + 2 * P["ipv4"])  # ALB holds 2 public IPs


def cost_lambda(n, a=A, arch="x86"):
    gbs = P["lambda_gbs_x86"] if arch == "x86" else P["lambda_gbs_arm"]
    req = n * P["lambda_req"]
    comp = n * (a["dur_ms"] / 1000) * (a["mem_mb"] / 1024) * gbs
    api = n * P["apigw_http"]
    return {"compute": comp, "requests": req, "front": api, "total": comp + req + api}


def cost_vm_single(n, a=A):
    rps_peak = n / SEC * a["peak_ratio"]
    k = max(1, math.ceil(rps_peak / per_instance_capacity_vm(a)))
    comp = k * HOURS * P["ec2_t4g_small"]
    stor = k * a["ebs_gb"] * P["ebs_gp3"]
    net = k * HOURS * P["ipv4"]
    return {"compute": comp, "storage": stor, "front": net, "total": comp + stor + net, "n": k}


def cost_vm_ha(n, a=A):
    rps_avg = n / SEC
    k = max(2, math.ceil(rps_avg * a["peak_ratio"] / per_instance_capacity_vm(a)))
    comp = k * HOURS * P["ec2_t4g_small"]
    stor = k * a["ebs_gb"] * P["ebs_gp3"]
    front = alb_cost(rps_avg, a) + k * HOURS * P["ipv4"]
    return {"compute": comp, "storage": stor, "front": front, "total": comp + stor + front, "n": k}


def cost_fargate(n, a=A):
    rps_avg = n / SEC
    k = max(2, math.ceil(rps_avg * a["peak_ratio"] / per_task_capacity_fargate(a)))
    task_h = a["fargate_vcpu"] * P["fargate_vcpu_arm"] + a["fargate_gb"] * P["fargate_gb_arm"]
    comp = k * HOURS * task_h
    front = alb_cost(rps_avg, a) + k * HOURS * P["ipv4"]
    return {"compute": comp, "storage": 0.0, "front": front, "total": comp + front, "n": k}


OPTS = {
    "FaaS (Lambda + HTTP API)": cost_lambda,
    "IaaS-1 (one t4g.small)": cost_vm_single,
    "IaaS-HA (2+ t4g.small + ALB)": cost_vm_ha,
    "CaaS (Fargate 2+ tasks + ALB)": cost_fargate,
}


def break_even(f_always, a=A, lo=1e4, hi=2e9):
    """Smallest monthly request count where Lambda becomes more expensive (bisection on log scale)."""
    g = lambda n: cost_lambda(n, a)["total"] - f_always(n, a)["total"]
    if g(lo) > 0:
        return lo
    if g(hi) < 0:
        return float("inf")
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        if g(mid) < 0:
            lo = mid
        else:
            hi = mid
    return hi


def main(out="."):
    os.makedirs(out, exist_ok=True)
    res = {"prices": P, "assumptions": A,
           "cap_vm_rps": per_instance_capacity_vm(), "cap_fg_rps": per_task_capacity_fargate()}

    # ---- scenario table
    scen = [1e6, 5e6, 10e6, 30e6, 100e6]
    table = {}
    for name, f in OPTS.items():
        table[name] = [round(f(n)["total"], 2) for n in scen]
    res["scenarios"] = {"requests": scen, "cost": table}

    # breakdown at 10M/month
    res["breakdown_10M"] = {k: {kk: round(v, 2) for kk, v in f(10e6).items()} for k, f in OPTS.items()}

    # ---- break-even points
    be = {}
    for name in list(OPTS)[1:]:
        n = break_even(OPTS[name])
        be[name] = {"req_per_month": n, "avg_rps": n / SEC, "req_per_day": n / 30.42}
    res["break_even"] = be
    # Lambda on Arm vs single VM
    g = lambda n: cost_lambda(n, A, "arm")["total"] - cost_vm_single(n)["total"]
    lo, hi = 1e4, 2e9
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        lo, hi = (mid, hi) if g(mid) < 0 else (lo, mid)
    res["break_even_arm"] = {"req_per_month": hi, "avg_rps": hi / SEC}

    # ---- sensitivity: break-even (avg req/s) vs memory and duration, against IaaS-HA and IaaS-1
    mems = [128, 256, 512, 1024, 2048]
    durs = [50, 100, 200, 500, 1000]
    sens = {}
    for target in ["IaaS-1 (one t4g.small)", "IaaS-HA (2+ t4g.small + ALB)"]:
        grid = []
        for m in mems:
            row = []
            for d in durs:
                a2 = dict(A, mem_mb=m, dur_ms=d)
                row.append(round(break_even(OPTS[target], a2) / SEC, 2))
            grid.append(row)
        sens[target] = grid
    res["sensitivity"] = {"mem_mb": mems, "dur_ms": durs, "be_avg_rps": sens}

    # peak-ratio sensitivity (always-on must be sized for the peak)
    pr = {}
    for r in [1.5, 3, 6, 10]:
        a2 = dict(A, peak_ratio=r)
        pr[r] = round(break_even(cost_vm_ha, a2) / SEC, 2)
    res["peak_ratio_sens_HA"] = pr

    # ---- figure 1: monthly cost vs requests
    ns = np.logspace(5, 9, 400)
    plt.rcParams.update({"font.size": 8, "font.family": "serif"})
    fig, ax = plt.subplots(figsize=(3.5, 2.5))
    styles = ["-", "--", "-.", ":"]
    for (name, f), ls in zip(OPTS.items(), styles):
        ax.plot(ns / 1e6, [f(n)["total"] for n in ns], ls, lw=1.4, label=name)
    for name, v in be.items():
        if math.isfinite(v["req_per_month"]):
            ax.axvline(v["req_per_month"] / 1e6, color="0.7", lw=0.6)
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlabel("Requests per month (millions)")
    ax.set_ylabel("Monthly cost (USD)")
    ax.grid(True, which="major", lw=0.3)
    ax.legend(fontsize=6, loc="upper left", frameon=False)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig_cost_curves.pdf"))
    fig.savefig(os.path.join(out, "fig_cost_curves.png"), dpi=200)

    # ---- figure 2: sensitivity heatmap vs IaaS-HA
    grid = np.array(sens["IaaS-HA (2+ t4g.small + ALB)"])
    fig, ax = plt.subplots(figsize=(3.4, 2.4))
    im = ax.imshow(np.log10(grid), cmap="viridis_r", aspect="auto")
    ax.set_xticks(range(len(durs)), [str(d) for d in durs])
    ax.set_yticks(range(len(mems)), [str(m) for m in mems])
    ax.set_xlabel("Average function duration (ms)")
    ax.set_ylabel("Function memory (MB)")
    for i in range(len(mems)):
        for j in range(len(durs)):
            v = grid[i, j]
            ax.text(j, i, f"{v:.1f}" if v < 100 else f"{v:.0f}", ha="center", va="center",
                    fontsize=6.5, color="white" if np.log10(v) > np.log10(grid).mean() else "black")
    cb = fig.colorbar(im, ax=ax)
    cb.set_label("log10 break-even (req/s)", fontsize=7)
    fig.tight_layout()
    fig.savefig(os.path.join(out, "fig_sensitivity.pdf"))
    fig.savefig(os.path.join(out, "fig_sensitivity.png"), dpi=200)

    with open(os.path.join(out, "results.json"), "w") as fh:
        json.dump(res, fh, indent=2, default=str)
    return res


if __name__ == "__main__":
    import pprint
    r = main(os.path.join(os.path.dirname(os.path.abspath(__file__)), "out"))
    pprint.pprint({k: r[k] for k in ["cap_vm_rps", "cap_fg_rps", "scenarios", "breakdown_10M",
                                     "break_even", "break_even_arm", "sensitivity", "peak_ratio_sens_HA"]},
                  width=110)
