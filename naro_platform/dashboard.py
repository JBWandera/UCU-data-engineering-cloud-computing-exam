"""Charts and a self contained HTML dashboard built from the indicator tables.

The production system would use Power BI (or Superset) on top of the
warehouse. This module produces the same views as static charts so the design
can be tested without a BI licence.
"""
import base64
import html
import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm

from . import config, warehouse

# Validated categorical order (blue, orange, aqua, yellow, magenta, ...)
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
DISTRICTS = ["Masaka", "Mbarara", "Mbale", "Gulu", "Wakiso"]
DCOLOR = dict(zip(DISTRICTS, SERIES[:5]))
DIVERGE = LinearSegmentedColormap.from_list("bluered", ["#ec4647", "#efefef", "#257de0"])
SEQ = LinearSegmentedColormap.from_list("blue", ["#cce3fd", "#6aabf1", "#2370cd", "#0e3d7e"])

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": TEXT2,
    "xtick.color": TEXT2, "ytick.color": TEXT2, "axes.titlesize": 10.5, "axes.titleweight": "bold",
    "axes.titlecolor": TEXT, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
    "legend.frameon": False, "figure.dpi": 110, "savefig.dpi": 160,
})


def _save(fig, name):
    path = config.FIGURE_DIR / f"{name}.png"
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def _note(fig, text):
    fig.text(0.01, -0.02, text, fontsize=7.5, color=TEXT2, ha="left", va="top")


# ------------------------------------------------------------------ figures
def _national_yield(i1):
    """Area weighted national yield per crop from the district rows."""
    g = i1.assign(kg=i1.weighted_yield_kg_ha * i1.area_ha).groupby("crop_name")
    return g["kg"].sum() / g["area_ha"].sum()


def fig_yield_index(i1):
    nat = _national_yield(i1)
    t = i1.pivot(index="crop_name", columns="district_name", values="weighted_yield_kg_ha")[DISTRICTS]
    idx = (t.div(nat, axis=0) * 100).round(0)
    fig, ax = plt.subplots(figsize=(7.2, 4.2))
    ax.grid(False)
    im = ax.imshow(idx.values, cmap=DIVERGE, norm=TwoSlopeNorm(vcenter=100, vmin=80, vmax=120), aspect="auto")
    ax.set_xticks(range(len(DISTRICTS)), DISTRICTS)
    ax.set_yticks(range(len(idx.index)), idx.index)
    for (r, c), v in np.ndenumerate(idx.values):
        ax.text(c, r, f"{v:.0f}\n{t.values[r, c]:,.0f}", ha="center", va="center", fontsize=7.5, color=TEXT)
    for s in ax.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(im, ax=ax, shrink=0.8)
    cb.set_label("Yield index (national crop average = 100)")
    ax.set_title("Indicator 1: crop yield by district (index, with kg/ha below)")
    _note(fig, "Area weighted yield = total kg / total planted ha. Blue: above the national average for that crop; red: below.")
    return _save(fig, "fig01_yield_index_heatmap")


def fig_production(i2):
    t = i2.groupby(["district_name", "season_code"])["production_t"].sum().unstack()[sorted(i2.season_code.unique())]
    t = t.reindex(DISTRICTS)
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    w = 0.19
    for k, s in enumerate(t.columns):
        x = np.arange(len(t)) + (k - 1.5) * w
        ax.bar(x, t[s].values, w - 0.02, color=SERIES[k], label=s)
    ax.set_xticks(range(len(t)), t.index)
    ax.set_ylabel("Production (tonnes)")
    ax.set_title("Indicator 2: total production by district and season")
    ax.legend(ncol=4, loc="upper center", bbox_to_anchor=(0.5, -0.1))
    tot = t.sum(axis=1)
    for i, v in enumerate(tot):
        ax.text(i, t.values[i].max() * 1.04, f"{v:,.0f} t total", ha="center", fontsize=7.5, color=TEXT2)
    ax.set_ylim(0, t.values.max() * 1.15)
    return _save(fig, "fig02_production_by_district_season")


def fig_price_trends(i3):
    crops = sorted(i3.crop_name.unique())
    fig, axes = plt.subplots(2, 4, figsize=(11, 5.2), sharex=True)
    for ax, crop in zip(axes.flat, crops):
        sub = i3[i3.crop_name == crop]
        for dname in DISTRICTS:
            s = sub[sub.district_name == dname]
            ax.plot(pd.to_datetime(s.year_month), s.avg_price_ugx_kg, color=DCOLOR[dname], lw=1.6, label=dname)
        ax.set_title(crop, fontsize=9.5)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.tick_params(axis="x", labelrotation=0, labelsize=7)
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b"))
        ax.xaxis.set_major_locator(matplotlib.dates.MonthLocator(bymonth=[1, 4, 7, 10]))
    fig.supylabel("Average price (UGX/kg)", color=TEXT2, fontsize=9)
    fig.suptitle("Indicator 3: monthly average market price by crop and district, 2025", fontweight="bold", color=TEXT)
    h, l = axes.flat[0].get_legend_handles_labels()
    fig.legend(h, l, ncol=5, loc="lower center", bbox_to_anchor=(0.5, -0.04))
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    return _save(fig, "fig03_price_trends")


def fig_price_change(i3):
    nat = i3.groupby(["crop_name", "year_month"])["avg_price_ugx_kg"].mean().unstack()
    mom = (nat.pct_change(axis=1) * 100).iloc[:, 1:]
    fig, ax = plt.subplots(figsize=(9, 3.6))
    ax.grid(False)
    lim = max(5, np.nanpercentile(np.abs(mom.values), 98))
    im = ax.imshow(mom.values, cmap=DIVERGE.reversed(), norm=TwoSlopeNorm(vcenter=0, vmin=-lim, vmax=lim), aspect="auto")
    ax.set_xticks(range(mom.shape[1]), [pd.to_datetime(c).strftime("%b") for c in mom.columns])
    ax.set_yticks(range(mom.shape[0]), mom.index)
    for (r, c), v in np.ndenumerate(mom.values):
        ax.text(c, r, f"{v:+.0f}", ha="center", va="center", fontsize=7, color=TEXT)
    for s in ax.spines.values():
        s.set_visible(False)
    cb = fig.colorbar(im, ax=ax, shrink=0.85)
    cb.set_label("Month on month change (%)")
    ax.set_title("Indicator 3b: month on month change in the five district average price, 2025")
    _note(fig, "Red cells: prices rising (consumers and buyers pay more). Blue cells: prices falling (farm gate income at risk).")
    return _save(fig, "fig04_price_mom_change")


def fig_volatility(i4):
    t = i4.groupby("crop_name").agg(cv=("cv_pct", "mean"), price=("mean_price", "mean")).sort_values("cv")
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    ax.barh(t.index, t.cv, color=SERIES[0], height=0.6)
    for i, (v, p) in enumerate(zip(t.cv, t.price)):
        ax.text(v + 0.2, i, f"{v:.1f}%   (mean {p:,.0f} UGX/kg)", va="center", fontsize=7.5, color=TEXT)
    ax.set_xlabel("Average coefficient of variation of weekly prices across districts (%)")
    ax.set_xlim(0, t.cv.max() * 1.7)
    ax.set_title("Indicator 4: price volatility by crop")
    ax.grid(axis="y", visible=False)
    return _save(fig, "fig05_price_volatility")


def fig_weather(i5):
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.6))
    for dname in DISTRICTS:
        s = i5[i5.district_name == dname]
        x = pd.to_datetime(s.year_month)
        axes[0].plot(x, s.rainfall_mm, color=DCOLOR[dname], lw=1.8, marker="o", ms=3, label=dname)
        axes[1].plot(x, s.mean_temp_c, color=DCOLOR[dname], lw=1.8, marker="o", ms=3, label=dname)
    axes[0].set_title("Indicator 5a: monthly rainfall total (mm)")
    axes[1].set_title("Indicator 5b: monthly mean temperature (C)")
    for ax in axes:
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b"))
    axes[0].legend(ncol=5, loc="upper center", bbox_to_anchor=(1.1, -0.1))
    fig.text(0.01, -0.1, "Two outlier readings (85 C in Masaka, -12 mm in Masaka) were set to NULL by the pipeline, so those months use the remaining readings.",
             fontsize=7.5, color=TEXT2, ha="left", va="top")
    return _save(fig, "fig06_weather_monthly")


def fig_rain_yield(i6, i1):
    nat = _national_yield(i1)
    d = i6.copy()
    d["yield_index"] = d.weighted_yield_kg_ha / d.crop_name.map(nat) * 100
    r = np.corrcoef(d.season_rain_mm, d.yield_index)[0, 1]
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    for k, s in enumerate(sorted(d.season_code.unique())):
        sub = d[d.season_code == s]
        ax.scatter(sub.season_rain_mm, sub.yield_index, s=34, color=SERIES[k], edgecolor="white", lw=1, label=s)
    m, b = np.polyfit(d.season_rain_mm, d.yield_index, 1)
    xs = np.linspace(d.season_rain_mm.min(), d.season_rain_mm.max(), 10)
    ax.plot(xs, m * xs + b, color=TEXT2, lw=1, ls="--")
    ax.set_xlabel("Season rainfall total (mm, from API observations)")
    ax.set_ylabel("Yield index (crop average = 100)")
    ax.set_title(f"Indicator 6: season rainfall and yield, 2025 (r = {r:.2f}, n = {len(d)})")
    ax.legend(title="Season")
    _note(fig, "Each point is one district, crop and season. Exploratory only: synthetic data, few seasons, no control for other factors.")
    return _save(fig, "fig07_rain_vs_yield"), float(r), len(d)


def fig_profile(i7):
    t = i7.set_index("district_name").reindex(DISTRICTS)
    cols = [("pct_women", "Women farmers (%)"), ("pct_youth_under35", "Farmers under 35 (%)"),
            ("pct_irrigated", "Irrigated farms (%)")]
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    w = 0.26
    for k, (c, lab) in enumerate(cols):
        x = np.arange(len(t)) + (k - 1) * w
        bars = ax.bar(x, t[c], w - 0.03, color=SERIES[k], label=lab)
        ax.bar_label(bars, fmt="%.0f", fontsize=7, color=TEXT, padding=1)
    ax.set_xticks(range(len(t)), t.index)
    ax.set_ylabel("Percent")
    ax.set_ylim(0, 75)
    ax.legend(ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.1))
    ax.set_title("Indicator 7: farmer and farm profile by district")
    return _save(fig, "fig08_farmer_profile")


def fig_dq(summary):
    t = summary.copy()
    t["label"] = t.rule_id + "  " + t.entity + " (" + t.action + ")"
    t = t.sort_values("rows_affected")
    fig, ax = plt.subplots(figsize=(7.2, 3.8))
    ax.barh(t.label, t.rows_affected, color=SERIES[1], height=0.6)
    ax.set_xscale("log")
    for i, v in enumerate(t.rows_affected):
        ax.text(v * 1.1, i, str(v), va="center", fontsize=7.5, color=TEXT)
    ax.set_xlabel("Rows affected (log scale)")
    ax.set_title("Data quality issues found by the pipeline, by rule")
    ax.grid(axis="y", visible=False)
    return _save(fig, "fig09_data_quality_rules")


def fig_sync(sync):
    d = pd.read_csv(config.REFERENCE_DIR / "districts.csv").set_index("district_id")["district_name"]
    t = sync.copy()
    t["name"] = t.district_id.map(d)
    t["ok"] = t.attempts - t.failed_no_signal - t.lost_acks
    t = t.set_index("name").reindex(DISTRICTS[::-1])
    fig, ax = plt.subplots(figsize=(7.2, 3.0))
    left = np.zeros(len(t))
    for k, (c, lab) in enumerate([("ok", "Uploaded and acknowledged"), ("lost_acks", "Uploaded, acknowledgement lost (resent)"),
                                  ("failed_no_signal", "No connection")]):
        ax.barh(t.index, t[c], left=left, color=SERIES[k], height=0.6, label=lab, edgecolor="white", lw=1)
        left += t[c].values
    for i, (a, p) in enumerate(zip(t.attempts, t.p_connect)):
        ax.text(a + 0.5, i, f"{a} attempts (p={p:.2f})", va="center", fontsize=7.5, color=TEXT)
    ax.set_xlim(0, t.attempts.max() * 1.35)
    ax.set_xlabel("Sync attempts needed to empty the device outbox")
    ax.set_title("Offline synchronisation: attempts per district")
    ax.legend(ncol=3, loc="upper center", bbox_to_anchor=(0.45, -0.22), fontsize=7.5)
    ax.grid(axis="y", visible=False)
    return _save(fig, "fig10_offline_sync")


def fig_district_panel(did, dname, i1, i5):
    nat = _national_yield(i1)
    s = i1[i1.district_name == dname].set_index("crop_name")
    idx = (s.weighted_yield_kg_ha / nat.reindex(s.index) * 100 - 100).sort_values()
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.3))
    axes[0].barh(idx.index, idx.values, color=[SERIES[0] if v >= 0 else SERIES[7] for v in idx.values], height=0.6)
    axes[0].axvline(0, color=TEXT2, lw=0.8)
    for i, v in enumerate(idx.values):
        axes[0].text(v + (0.5 if v >= 0 else -0.5), i, f"{v:+.0f}%", va="center",
                     ha="left" if v >= 0 else "right", fontsize=7.5, color=TEXT)
    lim = max(10, np.abs(idx.values).max() * 1.4)
    axes[0].set_xlim(-lim, lim)
    axes[0].set_title(f"{dname}: yield vs national average by crop")
    axes[0].grid(axis="y", visible=False)
    w = i5.copy()
    w["x"] = pd.to_datetime(w.year_month)
    avg = w.groupby("x").rainfall_mm.mean()
    me = w[w.district_name == dname]
    axes[1].bar(me.x, me.rainfall_mm, width=20, color=DCOLOR[dname], label=dname)
    axes[1].plot(avg.index, avg.values, color=TEXT2, lw=1.4, ls="--", label="Five district average")
    axes[1].xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b"))
    axes[1].set_title(f"{dname}: monthly rainfall (mm), 2025")
    axes[1].legend(fontsize=7.5, ncol=2, loc="upper center", bbox_to_anchor=(0.5, -0.1))
    fig.tight_layout()
    return _save(fig, f"district_{did}_{dname}")


# ------------------------------------------------------------------ HTML
def _img(path):
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def _table(df, cls="t"):
    head = "".join(f"<th>{html.escape(str(c))}</th>" for c in df.columns)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(v))}</td>" for v in r) + "</tr>"
                   for r in df.itertuples(index=False))
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def price_alerts(i3):
    last = i3.year_month.max()
    cur = i3[i3.year_month == last]
    nat = cur.groupby("crop_name").avg_price_ugx_kg.mean()
    out = cur.assign(national_avg=cur.crop_name.map(nat).round(0))
    out["vs_national_pct"] = ((out.avg_price_ugx_kg / out.national_avg - 1) * 100).round(1)

    def flag(r):
        if pd.notna(r.mom_change_pct) and r.mom_change_pct >= 10:
            return "ALERT price up"
        if pd.notna(r.mom_change_pct) and r.mom_change_pct <= -10:
            return "ALERT price down"
        return "normal"
    out["status"] = out.apply(flag, axis=1)
    return out, last


def build(ind: dict) -> dict:
    i1, i2, i3, i4, i5, i6, i7 = (ind[k] for k in ["i1_yield_by_district_crop", "i2_production_by_district_season",
                                                  "i3_price_monthly_change", "i4_price_volatility", "i5_weather_monthly",
                                                  "i6_season_rain_vs_yield", "i7_farmer_profile"])
    summary = pd.read_csv(config.QUALITY_DIR / "dq_summary.csv")
    from .edge_sync import device_history
    sync = device_history()
    sync.to_csv(config.QUALITY_DIR / "offline_sync_history.csv", index=False)
    figs = {
        "yield": fig_yield_index(i1), "production": fig_production(i2), "prices": fig_price_trends(i3),
        "mom": fig_price_change(i3), "vol": fig_volatility(i4), "weather": fig_weather(i5),
        "profile": fig_profile(i7), "dq": fig_dq(summary), "sync": fig_sync(sync),
    }
    figs["rain_yield"], r, n = fig_rain_yield(i6, i1)
    pd.DataFrame([{"pearson_r_rain_vs_yield_index": round(r, 3), "n_points": n}]).to_csv(
        config.INDICATOR_DIR / "i6b_rain_yield_correlation.csv", index=False)

    dist = pd.read_csv(config.REFERENCE_DIR / "districts.csv")
    alerts, last_month = price_alerts(i3)
    alerts.to_csv(config.INDICATOR_DIR / "i10_price_alerts_latest_month.csv", index=False)
    conn = warehouse.connect()
    kpi_d = pd.read_sql_query("""
        SELECT d.district_name, COUNT(DISTINCT p.farm_key) farms_reporting,
               ROUND(SUM(p.production_kg)/1000.0,0) production_t, ROUND(SUM(p.area_planted_ha),0) area_ha
        FROM fact_production p JOIN dim_district d USING(district_key) GROUP BY d.district_name""", conn)
    totals = pd.read_sql_query("""SELECT (SELECT COUNT(*) FROM dim_farmer) farmers, (SELECT COUNT(*) FROM dim_farm) farms,
        (SELECT ROUND(SUM(production_kg)/1000.0,0) FROM fact_production) production_t,
        (SELECT COUNT(*) FROM fact_market_price) price_obs, (SELECT COUNT(*) FROM dq_issue) dq_issues""", conn).iloc[0]
    conn.close()

    panels = []
    options = []
    for did, dname in zip(dist.district_id, dist.district_name):
        p = fig_district_panel(did, dname, i1, i5)
        figs[f"district_{did}"] = p
        k = kpi_d[kpi_d.district_name == dname].iloc[0]
        prof = i7[i7.district_name == dname].iloc[0]
        a = alerts[alerts.district_name == dname][["crop_name", "avg_price_ugx_kg", "mom_change_pct",
                                                   "national_avg", "vs_national_pct", "status"]]
        a = a.assign(avg_price_ugx_kg=a.avg_price_ugx_kg.map("{:,.0f}".format),
                     national_avg=a.national_avg.map("{:,.0f}".format),
                     mom_change_pct=a.mom_change_pct.map("{:+.1f}".format),
                     vs_national_pct=a.vs_national_pct.map("{:+.1f}".format))
        a.columns = ["Crop", f"Price {last_month} (UGX/kg)", "Change vs last month (%)", "Five district avg",
                     "Vs average (%)", "Status"]
        tiles = "".join(f'<div class="tile"><div class="v">{v}</div><div class="l">{lab}</div></div>' for v, lab in [
            (f"{int(prof.farmers):,}", "registered farmers"), (f"{int(k.farms_reporting):,}", "farms reporting"),
            (f"{k.production_t:,.0f} t", "production, 4 seasons"), (f"{prof.pct_women:.0f}%", "women farmers"),
            (f"{prof.mean_farm_ha:.1f} ha", "average farm size")])
        panels.append(f'<section class="district" id="{did}" style="display:none"><div class="tiles">{tiles}</div>'
                      f'<img src="{_img(p)}" alt="{dname} yield and rainfall"><h3>Market prices this month</h3>'
                      f'{_table(a)}</section>')
        options.append(f'<option value="{did}">{dname}</option>')

    nat_tiles = "".join(f'<div class="tile"><div class="v">{v}</div><div class="l">{lab}</div></div>' for v, lab in [
        (f"{int(totals.farmers):,}", "farmers"), (f"{int(totals.farms):,}", "farms"),
        (f"{totals.production_t:,.0f} t", "production recorded"), (f"{int(totals.price_obs):,}", "weekly price records"),
        (f"{int(totals.dq_issues):,}", "data quality issues logged")])
    policy = "".join(f'<figure><img src="{_img(figs[k])}" alt="{k}"></figure>' for k in
                     ["yield", "production", "prices", "mom", "vol", "weather", "rain_yield", "profile"])
    ops = "".join(f'<figure><img src="{_img(figs[k])}" alt="{k}"></figure>' for k in ["dq", "sync"])

    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>NARO Agricultural Data Dashboard</title>
<style>
body{{font-family:'Trebuchet MS',Arial,sans-serif;margin:0;background:#f6f7f9;color:#191919}}
header{{background:#0B3D91;color:#fff;padding:14px 24px}} header h1{{margin:0;font-size:20px}} header p{{margin:4px 0 0;font-size:13px;opacity:.85}}
nav{{display:flex;gap:6px;padding:10px 24px;background:#fff;border-bottom:1px solid #e6e6e6;align-items:center;flex-wrap:wrap}}
nav button{{border:1px solid #c9ced6;background:#fff;padding:7px 14px;border-radius:6px;cursor:pointer;font:inherit}}
nav button.on{{background:#0B3D91;color:#fff;border-color:#0B3D91}} nav select{{padding:6px;font:inherit;margin-left:8px}}
main{{padding:16px 24px;max-width:1200px}} .tiles{{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}}
.tile{{background:#fff;border:1px solid #e6e6e6;border-radius:8px;padding:10px 14px;min-width:150px}}
.tile .v{{font-size:22px;font-weight:bold}} .tile .l{{font-size:12px;color:#666}}
img{{max-width:100%;background:#fff;border:1px solid #e6e6e6;border-radius:8px}} figure{{margin:0 0 14px}}
table.t{{border-collapse:collapse;background:#fff;font-size:13px}} .t th,.t td{{border:1px solid #e6e6e6;padding:5px 9px;text-align:right}}
.t th{{background:#eef2f8}} .t td:first-child,.t th:first-child{{text-align:left}}
.note{{font-size:12px;color:#666}} .grid2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(520px,1fr));gap:12px}}
</style></head><body>
<header><h1>NARO Agricultural Data Platform: decision dashboard</h1>
<p>Masaka, Mbarara, Mbale, Gulu and Wakiso. Synthetic exam data. Prices for 2025; production seasons 2025A to 2026B.</p></header>
<nav><button id="b1" class="on" onclick="tab(1)">District officer view</button><button id="b2" onclick="tab(2)">Policy maker view</button>
<button id="b3" onclick="tab(3)">Data operations</button><span id="pick">District:<select id="sel" onchange="show(this.value)">{''.join(options)}</select></span></nav>
<main><div id="v1">{''.join(panels)}<p class="note">Status rule: ALERT when the district price moved 10% or more against the previous month.</p></div>
<div id="v2" style="display:none"><div class="tiles">{nat_tiles}</div><div class="grid2">{policy}</div></div>
<div id="v3" style="display:none"><div class="grid2">{ops}</div>{_table(summary[['entity','rule_id','action','rows_affected','rule']])}</div></main>
<script>
function show(id){{document.querySelectorAll('.district').forEach(e=>e.style.display=e.id===id?'block':'none');}}
function tab(n){{[1,2,3].forEach(i=>{{document.getElementById('v'+i).style.display=i===n?'block':'none';
document.getElementById('b'+i).className=i===n?'on':'';}});document.getElementById('pick').style.visibility=n===1?'visible':'hidden';}}
show('{dist.district_id.iloc[0]}');
var h=location.hash.slice(1); if(h==='policy')tab(2); else if(h==='ops')tab(3); else if(h){{show(h);document.getElementById('sel').value=h;}}
</script></body></html>"""
    out = config.DASHBOARD_DIR / "naro_dashboard.html"
    out.write_text(page, encoding="utf-8")
    return {"html": str(out.relative_to(config.PROJECT_ROOT)), "figures": [p.name for p in figs.values()],
            "rain_yield_r": round(r, 3), "latest_price_month": last_month}
