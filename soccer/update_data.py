import io
import json
import os
import requests
import pandas as pd

HUB_PATH = os.path.join(os.path.dirname(__file__), "hub_data.json")
SEASON_URL_CODE = "2627"
DIVS = {
    "E0": "EPL",
    "SP1": "LALIGA",
    "I1": "SERIEA",
    "D1": "BUNDES",
    "F1": "LIGUE1",
}
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Top5StatsUpdater/1.0)"}


def main():
    with open(HUB_PATH, "r", encoding="utf-8") as f:
        hub = json.load(f)

    updated = 0
    for div, code in DIVS.items():
        url = f"https://www.football-data.co.uk/mmz4281/{SEASON_URL_CODE}/{div}.csv"
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            r.raise_for_status()
            df = pd.read_csv(io.StringIO(r.text), on_bad_lines="skip")
            df = df.dropna(subset=["HomeTeam", "AwayTeam", "FTHG", "FTAG"])
            if df.empty:
                continue
        except Exception as e:
            print(f"[WARN] Skip {div}: {e}")
            continue

        df["dt"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")
        for c in ["FTHG", "FTAG", "HC", "AC", "HST", "AST"]:
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")

        lg = hub["leagues"][code]
        lg_g = lg["avg_tg"] / 2.0
        lg_c = lg["avg_tc"] / 2.0
        teams_set = sorted(set(df["HomeTeam"]).union(set(df["AwayTeam"])))
        rows = []
        for t in teams_set:
            h = df[df["HomeTeam"] == t]
            a = df[df["AwayTeam"] == t]
            mp = len(h) + len(a)
            if mp == 0:
                continue
            gf = int(h["FTHG"].sum() + a["FTAG"].sum())
            ga = int(h["FTAG"].sum() + a["FTHG"].sum())
            w = int((h["FTR"] == "H").sum() + (a["FTR"] == "A").sum())
            d = int((h["FTR"] == "D").sum() + (a["FTR"] == "D").sum())
            l = mp - w - d
            gfg = gf / mp
            gag = ga / mp
            cf_s = pd.concat([h["HC"].dropna(), a["AC"].dropna()])
            ca_s = pd.concat([h["AC"].dropna(), a["HC"].dropna()])
            prev = hub["teams"][code].get(t, {})
            cf = float(cf_s.mean()) if len(cf_s) else prev.get("cf", lg_c)
            ca = float(ca_s.mean()) if len(ca_s) else prev.get("ca", lg_c)
            h5_mp = prev.get("h5_mp", 0)
            wh = 0.35 if h5_mp >= 30 else (0.20 if h5_mp >= 15 else 0.0)
            wc = 1.0 - wh

            tm = df[(df["HomeTeam"] == t) | (df["AwayTeam"] == t)].sort_values("dt", ascending=False).head(5)
            form = "".join(reversed([
                ("W" if row["FTR"] == "H" else ("D" if row["FTR"] == "D" else "L"))
                if row["HomeTeam"] == t
                else ("W" if row["FTR"] == "A" else ("D" if row["FTR"] == "D" else "L"))
                for _, row in tm.iterrows()
            ]))

            item = dict(prev)
            item.update({
                "name": t, "mp": mp, "w": w, "d": d, "l": l, "pts": w * 3 + d,
                "gf": gf, "ga": ga,
                "gfg": round(gfg, 2), "gag": round(gag, 2),
                "cf": round(cf, 2), "ca": round(ca, 2),
                "gfg_b": round(gfg * wc + (prev.get("h5_gfg") or lg_g) * wh, 3),
                "gag_b": round(gag * wc + (prev.get("h5_gag") or lg_g) * wh, 3),
                "cf_b": round(cf * wc + (prev.get("h5_cf") or lg_c) * wh, 3),
                "ca_b": round(ca * wc + (prev.get("h5_ca") or lg_c) * wh, 3),
                "form": form,
            })
            rows.append(item)

        rows.sort(key=lambda x: (-x["pts"], -(x["gf"] - x["ga"]), -x["gf"]))
        for idx, it in enumerate(rows, 1):
            it["rank"] = idx
            hub["teams"][code][it["name"]] = it

        latest = df["dt"].max()
        if pd.notna(latest):
            lg["latest_date"] = latest.strftime("%Y-%m-%d")
        lg["cur_matches"] = len(df)
        updated += 1
        print(f"[OK] {div} -> {code}: {len(df)} matches, latest={lg['latest_date']}")

    if updated > 0:
        hub["meta"]["generated"] = max(lg["latest_date"] for lg in hub["leagues"].values())
        with open(HUB_PATH, "w", encoding="utf-8") as f:
            json.dump(hub, f, ensure_ascii=False, separators=(",", ":"))
        print(f"[DONE] Saved {HUB_PATH} ({updated}/5 leagues updated)")


if __name__ == "__main__":
    main()
