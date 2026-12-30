#!/usr/bin/env python3
"""
K-Sucess v5 Automated Data Updater
Downloads latest 2026-27 Top 5 league CSVs from football-data.co.uk and recalculates
ALL v4/v5 team & league parameters (Home/Away raw + EB splits, k=9 for promoted teams,
gentle recency decay, O2.5%, BTTS%, O9.5 Corners%, shots, yellows, dc_rho, nb_ratio, nb_alpha).
Compatible with both repo root and `soccer/` subdirectory layouts.
"""
import io
import json
import math
import os
from datetime import datetime, timezone

import pandas as pd
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HUB_CANDIDATES = [
    os.path.join(BASE_DIR, "hub_data.json"),
    os.path.join(BASE_DIR, "soccer", "hub_data.json"),
]
HUB_PATH = os.environ.get("HUB_PATH") or next(
    (p for p in DEFAULT_HUB_CANDIDATES if os.path.exists(p)),
    DEFAULT_HUB_CANDIDATES[0],
)

SEASON_CODE = os.environ.get("SEASON_CODE", "2627")
SEASON_LABEL = os.environ.get("SEASON_LABEL", "2026-27")

LEAGUE_FILES = {
    "EPL": "E0.csv",
    "LALIGA": "SP1.csv",
    "SERIEA": "I1.csv",
    "BUNDES": "D1.csv",
    "LIGUE1": "F1.csv",
}

UA = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"


def eb_shrink(mean_val: float, n: int, prior: float, k: float = 6.0) -> float:
    return (mean_val * n + prior * k) / (n + k) if n > 0 else prior


def weighted_mean(vals: pd.Series, weights: pd.Series, fallback: float) -> float:
    mask = vals.notna() & weights.notna() & (weights > 0)
    if not mask.any():
        return fallback
    v = vals[mask].astype(float)
    w = weights[mask].astype(float)
    ws = float(w.sum())
    return float((v * w).sum() / ws) if ws > 0 else fallback


def estimate_nb_ratio(series: pd.Series, fallback: float) -> float:
    s = series.dropna()
    if len(s) < 30 or s.mean() <= 0:
        return fallback
    ratio = float(s.var(ddof=1) / s.mean())
    return round(max(1.0, min(1.8, ratio)), 3)


def estimate_dc_rho(df: pd.DataFrame, lh: float, la: float, fallback: float) -> float:
    if len(df) < 40 or lh <= 0 or la <= 0:
        return fallback
    p00_exp = math.exp(-(lh + la))
    p00_obs = float(((df["FTHG"] == 0) & (df["FTAG"] == 0)).mean())
    rho = (1.0 - (p00_obs / max(p00_exp, 1e-6))) / (lh * la)
    return round(max(-0.15, min(0.05, rho)), 3)


def main():
    with open(HUB_PATH, "r", encoding="utf-8") as f:
        hub = json.load(f)

    updated = 0
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for code, fname in LEAGUE_FILES.items():
        url = f"https://www.football-data.co.uk/mmz4281/{SEASON_CODE}/{fname}"
        try:
            resp = requests.get(url, timeout=25, headers={"User-Agent": UA})
            resp.raise_for_status()
            df = pd.read_csv(io.StringIO(resp.content.decode("latin1", errors="ignore")))
        except Exception as e:
            print(f"[WARN] Skip {code}: {e}")
            continue

        if "FTHG" not in df.columns or "HomeTeam" not in df.columns:
            print(f"[WARN] Unexpected CSV format for {code}")
            continue

        df = df.dropna(subset=["HomeTeam", "AwayTeam", "FTHG", "FTAG"]).copy()
        df["dt"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        df = df.dropna(subset=["dt"]).sort_values("dt")
        for c in ["FTHG", "FTAG", "HC", "AC", "HS", "AS", "HST", "AST", "HY", "AY"]:
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")

        if df.empty:
            continue

        max_dt = df["dt"].max()
        # Gentle 75-day recency decay (xi=0.008 -> weight ~0.50 at 87 days)
        days_ago = (max_dt - df["dt"]).dt.days.clip(lower=0)
        df["w"] = (-0.008 * days_ago).apply(math.exp)

        lg = hub["leagues"][code]
        lg_hg = float(lg.get("avg_hg") or df["FTHG"].mean())
        lg_ag = float(lg.get("avg_ag") or df["FTAG"].mean())
        lg_g = (lg_hg + lg_ag) / 2.0
        lg_hc = float(lg.get("avg_hc") or 5.5)
        lg_ac = float(lg.get("avg_ac") or 4.5)
        lg_c = (lg_hc + lg_ac) / 2.0

        teams_set = sorted(set(df["HomeTeam"]).union(set(df["AwayTeam"])))
        old_teams = hub["teams"].get(code, {})
        new_teams = {}

        for t in teams_set:
            prev = old_teams.get(t, {})
            h = df[df["HomeTeam"] == t]
            a = df[df["AwayTeam"] == t]
            tm_all = df[(df["HomeTeam"] == t) | (df["AwayTeam"] == t)]

            nh, na = len(h), len(a)
            mp = nh + na
            if mp == 0:
                continue

            w = int((h["FTHG"] > h["FTAG"]).sum() + (a["FTAG"] > a["FTHG"]).sum())
            d = int((h["FTHG"] == h["FTAG"]).sum() + (a["FTAG"] == a["FTHG"]).sum())
            l = mp - w - d
            pts = w * 3 + d

            gf = int(h["FTHG"].sum() + a["FTAG"].sum())
            ga = int(h["FTAG"].sum() + a["FTHG"].sum())

            # Use gentle recency weighting once team has >= 8 matches
            use_w = mp >= 8
            h_gfg = weighted_mean(h["FTHG"], h["w"], lg_hg) if (use_w and nh) else (float(h["FTHG"].mean()) if nh else lg_hg)
            h_gag = weighted_mean(h["FTAG"], h["w"], lg_ag) if (use_w and nh) else (float(h["FTAG"].mean()) if nh else lg_ag)
            a_gfg = weighted_mean(a["FTAG"], a["w"], lg_ag) if (use_w and na) else (float(a["FTAG"].mean()) if na else lg_ag)
            a_gag = weighted_mean(a["FTHG"], a["w"], lg_hg) if (use_w and na) else (float(a["FTHG"].mean()) if na else lg_hg)

            h_cf_s = h["HC"].dropna() if "HC" in h.columns else pd.Series(dtype=float)
            h_ca_s = h["AC"].dropna() if "AC" in h.columns else pd.Series(dtype=float)
            a_cf_s = a["AC"].dropna() if "AC" in a.columns else pd.Series(dtype=float)
            a_ca_s = a["HC"].dropna() if "HC" in a.columns else pd.Series(dtype=float)

            h_cf = float(h_cf_s.mean()) if len(h_cf_s) else prev.get("h_cf", lg_hc)
            h_ca = float(h_ca_s.mean()) if len(h_ca_s) else prev.get("h_ca", lg_ac)
            a_cf = float(a_cf_s.mean()) if len(a_cf_s) else prev.get("a_cf", lg_ac)
            a_ca = float(a_ca_s.mean()) if len(a_ca_s) else prev.get("a_ca", lg_hc)

            cf_vals = pd.concat([h_cf_s, a_cf_s])
            ca_vals = pd.concat([h_ca_s, a_ca_s])
            cf_avg = float(cf_vals.mean()) if len(cf_vals) else prev.get("cf", lg_c)
            ca_avg = float(ca_vals.mean()) if len(ca_vals) else prev.get("ca", lg_c)

            tot_g = tm_all["FTHG"] + tm_all["FTAG"]
            o25 = round(float((tot_g > 2.5).mean() * 100), 1)
            btts = round(float(((tm_all["FTHG"] > 0) & (tm_all["FTAG"] > 0)).mean() * 100), 1)
            if {"HC", "AC"}.issubset(tm_all.columns):
                tc_valid = (tm_all["HC"] + tm_all["AC"]).dropna()
                o95c = round(float((tc_valid > 9.5).mean() * 100), 1) if len(tc_valid) else prev.get("o95c", 50.0)
            else:
                o95c = prev.get("o95c", 50.0)

            sf_s = pd.concat([h["HS"].dropna(), a["AS"].dropna()]) if {"HS", "AS"}.issubset(df.columns) else pd.Series(dtype=float)
            sotf_s = pd.concat([h["HST"].dropna(), a["AST"].dropna()]) if {"HST", "AST"}.issubset(df.columns) else pd.Series(dtype=float)
            yf_s = pd.concat([h["HY"].dropna(), a["AY"].dropna()]) if {"HY", "AY"}.issubset(df.columns) else pd.Series(dtype=float)

            # History 5-season fields & blended averages
            h5_mp = int(prev.get("h5_mp", 0) or 0)
            h5_gfg = prev.get("h5_gfg") if prev.get("h5_gfg") is not None else lg_g
            h5_gag = prev.get("h5_gag") if prev.get("h5_gag") is not None else lg_g
            h5_cf = prev.get("h5_cf") if prev.get("h5_cf") is not None else lg_c
            h5_ca = prev.get("h5_ca") if prev.get("h5_ca") is not None else lg_c

            hw = 0.35 if h5_mp >= 30 else (0.20 if h5_mp >= 15 else 0.0)
            # Promoted teams (h5_mp == 0) get stronger EB shrinkage k=9.0
            k_eb = 9.0 if h5_mp == 0 else 6.0

            # Recent 5 form string
            rec = tm_all.sort_values("dt").tail(5)
            form = ""
            for _, row in rec.iterrows():
                if row["HomeTeam"] == t:
                    form += "W" if row["FTHG"] > row["FTAG"] else ("D" if row["FTHG"] == row["FTAG"] else "L")
                else:
                    form += "W" if row["FTAG"] > row["FTHG"] else ("D" if row["FTAG"] == row["FTHG"] else "L")

            item = dict(prev)
            item.update({
                "name": t,
                "mp": mp, "w": w, "d": d, "l": l, "pts": pts,
                "gf": gf, "ga": ga,
                "gfg": round(gf / mp, 2), "gag": round(ga / mp, 2),
                "h_gfg": round(float(h["FTHG"].mean()) if nh else lg_hg, 2),
                "h_gag": round(float(h["FTAG"].mean()) if nh else lg_ag, 2),
                "a_gfg": round(float(a["FTAG"].mean()) if na else lg_ag, 2),
                "a_gag": round(float(a["FTHG"].mean()) if na else lg_hg, 2),
                "cf": round(cf_avg, 2), "ca": round(ca_avg, 2),
                "h_cf": round(h_cf, 2), "h_ca": round(h_ca, 2),
                "a_cf": round(a_cf, 2), "a_ca": round(a_ca, 2),
                "gfg_b": round((1 - hw) * (gf / mp) + hw * h5_gfg, 3),
                "gag_b": round((1 - hw) * (ga / mp) + hw * h5_gag, 3),
                "cf_b": round((1 - hw) * cf_avg + hw * h5_cf, 3),
                "ca_b": round((1 - hw) * ca_avg + hw * h5_ca, 3),
                "h_gfg_eb": round(eb_shrink(h_gfg, nh, lg_hg, k=k_eb), 3),
                "h_gag_eb": round(eb_shrink(h_gag, nh, lg_ag, k=k_eb), 3),
                "a_gfg_eb": round(eb_shrink(a_gfg, na, lg_ag, k=k_eb), 3),
                "a_gag_eb": round(eb_shrink(a_gag, na, lg_hg, k=k_eb), 3),
                "h_cf_eb": round(eb_shrink(h_cf, len(h_cf_s), lg_hc, k=k_eb), 3),
                "h_ca_eb": round(eb_shrink(h_ca, len(h_ca_s), lg_ac, k=k_eb), 3),
                "a_cf_eb": round(eb_shrink(a_cf, len(a_cf_s), lg_ac, k=k_eb), 3),
                "a_ca_eb": round(eb_shrink(a_ca, len(a_ca_s), lg_hc, k=k_eb), 3),
                "o25": o25,
                "btts": btts,
                "o95c": o95c,
                "sf": round(float(sf_s.mean()), 1) if len(sf_s) else prev.get("sf"),
                "sotf": round(float(sotf_s.mean()), 1) if len(sotf_s) else prev.get("sotf"),
                "yf": round(float(yf_s.mean()), 2) if len(yf_s) else prev.get("yf"),
                "h5_mp": h5_mp,
                "h5_gfg": prev.get("h5_gfg"),
                "h5_gag": prev.get("h5_gag"),
                "h5_cf": prev.get("h5_cf"),
                "h5_ca": prev.get("h5_ca"),
                "form": form,
            })
            new_teams[t] = item

        # Assign rank
        ranked = sorted(new_teams.values(), key=lambda x: (-x["pts"], -(x["gf"] - x["ga"]), -x["gf"]))
        for idx, tm in enumerate(ranked, 1):
            tm["rank"] = idx

        # Update league-level current season metrics
        old_cur = int(lg.get("cur_matches", 0) or 0)
        new_cur = int(len(df))
        lg["cur_matches"] = new_cur
        lg["matches_21y"] = int(lg.get("matches_21y", 0) or 0) + (new_cur - old_cur)
        lg["latest_date"] = max_dt.strftime("%Y-%m-%d")

        alpha_blend = min(0.35, new_cur / 380.0 * 0.35)
        if {"HC", "AC"}.issubset(df.columns):
            tc_all = (df["HC"] + df["AC"]).dropna()
            nb_cur = estimate_nb_ratio(tc_all, float(lg.get("nb_ratio", 1.15)))
            nb_new = round(float(lg.get("nb_ratio", 1.15)) * (1 - alpha_blend) + nb_cur * alpha_blend, 3)
            lg["nb_ratio"] = nb_new
            if float(lg.get("avg_tc", 0) or 0) > 0:
                lg["nb_alpha"] = round(max(0.0, (nb_new - 1.0) / float(lg["avg_tc"])), 4)

        rho_cur = estimate_dc_rho(df, float(df["FTHG"].mean()), float(df["FTAG"].mean()), float(lg.get("dc_rho", -0.04)))
        lg["dc_rho"] = round(float(lg.get("dc_rho", -0.04)) * (1 - alpha_blend) + rho_cur * alpha_blend, 3)

        # Update current season row in seasons[]
        seasons = lg.get("seasons", [])
        tg_s = df["FTHG"] + df["FTAG"]
        cur_row = {
            "season": SEASON_LABEL,
            "m": new_cur,
            "tg": round(float(tg_s.mean()), 2),
            "o25": round(float((tg_s > 2.5).mean() * 100), 1),
            "btts": round(float(((df["FTHG"] > 0) & (df["FTAG"] > 0)).mean() * 100), 1),
            "tc": round(float((df["HC"] + df["AC"]).dropna().mean()), 2) if {"HC", "AC"}.issubset(df.columns) else None,
            "hy": round(float((df["HY"] + df["AY"]).dropna().mean()), 2) if {"HY", "AY"}.issubset(df.columns) else None,
        }
        if seasons and seasons[0].get("season") == SEASON_LABEL:
            seasons[0] = cur_row
        else:
            seasons.insert(0, cur_row)
        lg["seasons"] = seasons

        hub["teams"][code] = new_teams
        updated += 1
        print(f"[OK] {code}: {new_cur} matches, latest={lg['latest_date']}, dc_rho={lg['dc_rho']}, nb_ratio={lg.get('nb_ratio')}")

    if updated > 0:
        hub["meta"]["generated"] = today_utc
        hub["meta"]["model_version"] = "v5 (Dixon-Coles + Home/Away EB k=6/9 + Recency Decay + NB2 HT Corners)"
        hub["meta"]["total_matches"] = sum(int(v.get("matches_21y", 0) or 0) for v in hub["leagues"].values())
        with open(HUB_PATH, "w", encoding="utf-8") as f:
            json.dump(hub, f, ensure_ascii=False)
        print(f"Saved updated {HUB_PATH} ({updated}/5 leagues updated, total_matches={hub['meta']['total_matches']}).")


if __name__ == "__main__":
    main()