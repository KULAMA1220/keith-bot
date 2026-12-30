import json
import math
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

import requests
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import PlainTextResponse, JSONResponse

app = FastAPI(title="K-Sucess 五大聯賽數據分析 Bot v5")

DATA_PATH = os.path.join(os.path.dirname(__file__), "hub_data.json")
FIXTURES_PATH = os.path.join(os.path.dirname(__file__), "fixtures.json")
HK_TZ = timezone(timedelta(hours=8))

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL", "https://keith-bot.onrender.com").rstrip("/")

LEAGUE_ALIAS = {
    "英超": "EPL", "epl": "EPL", "premier": "EPL",
    "西甲": "LALIGA", "laliga": "LALIGA", "la liga": "LALIGA",
    "意甲": "SERIEA", "seriea": "SERIEA", "serie a": "SERIEA",
    "德甲": "BUNDES", "bundes": "BUNDES", "bundesliga": "BUNDES",
    "法甲": "LIGUE1", "ligue1": "LIGUE1", "ligue 1": "LIGUE1",
}

TEAM_ALIAS = {
    "Nottingham Forest": "Nott'm Forest",
    "Manchester United": "Man United",
    "Manchester City": "Man City",
    "Atletico Madrid": "Ath Madrid",
    "Athletic Bilbao": "Ath Bilbao",
    "Athletic Club": "Ath Bilbao",
    "Deportivo La Coruna": "La Coruna",
    "Racing Santander": "Santander",
    "Real Sociedad": "Sociedad",
    "Real Betis": "Betis",
    "Rayo Vallecano": "Vallecano",
    "Espanyol": "Espanol",
    "Celta Vigo": "Celta",
    "PSG": "Paris SG",
    "Paris Saint-Germain": "Paris SG",
}

BACKTEST_OU25 = {"EPL": (58.7, 57.7), "LALIGA": (57.6, 59.4), "SERIEA": (54.7, 57.4), "BUNDES": (61.6, 61.5), "LIGUE1": (55.3, 57.2)}


def load_data():
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        hub = json.load(f)
    with open(FIXTURES_PATH, "r", encoding="utf-8") as f:
        fx = json.load(f)
    return hub, fx.get("fixtures", {}), fx.get("notes", {})


def _safe_team(hub: dict, code: str, key: str) -> tuple[dict, bool]:
    lg = hub.get("leagues", {}).get(code, {})
    teams = hub.get("teams", {}).get(code, {})
    resolved = TEAM_ALIAS.get(key, key)
    if resolved in teams:
        return teams[resolved], False
    norm = key.strip().lower()
    for tname, tdata in teams.items():
        if tname.lower() == norm:
            return tdata, False
    avg_hg = float(lg.get("avg_hg") or 1.45)
    avg_ag = float(lg.get("avg_ag") or 1.15)
    avg_hc = float(lg.get("avg_hc") or 5.5)
    avg_ac = float(lg.get("avg_ac") or 4.5)
    return {
        "name": key, "rank": "?", "mp": 0, "h5_mp": 0,
        "gfg_b": (avg_hg + avg_ag) / 2.0, "gag_b": (avg_hg + avg_ag) / 2.0,
        "cf_b": (avg_hc + avg_ac) / 2.0, "ca_b": (avg_hc + avg_ac) / 2.0,
        "h_gfg_eb": avg_hg, "h_gag_eb": avg_ag, "a_gfg_eb": avg_ag, "a_gag_eb": avg_hg,
        "h_cf_eb": avg_hc, "h_ca_eb": avg_ac, "a_cf_eb": avg_ac, "a_ca_eb": avg_hc,
    }, True


def poisson_p(k: int, lam: float) -> float:
    return (1.0 if k == 0 else 0.0) if lam <= 0 else math.exp(-lam) * (lam ** k) / math.factorial(k)


def poisson_over(line: float, lam: float) -> float:
    cdf = sum(poisson_p(k, lam) for k in range(int(math.floor(line)) + 1))
    return max(0.0, min(1.0, 1.0 - cdf))


def dc_tau(i: int, j: int, lh: float, la: float, rho: float) -> float:
    if i == 0 and j == 0:
        return max(0.05, 1.0 - lh * la * rho)
    if i == 0 and j == 1:
        return max(0.05, 1.0 + lh * rho)
    if i == 1 and j == 0:
        return max(0.05, 1.0 + la * rho)
    if i == 1 and j == 1:
        return max(0.05, 1.0 - rho)
    return 1.0


def neg_bin_over(line: float, mu: float, nb_ratio: float) -> float:
    if mu <= 0:
        return 0.0
    if not nb_ratio or nb_ratio <= 1.01:
        return poisson_over(line, mu)
    r = mu / (nb_ratio - 1.0)
    p = 1.0 / nb_ratio
    pmf = p ** r
    cdf = pmf
    for k in range(1, int(math.floor(line)) + 1):
        pmf = pmf * ((k + r - 1.0) / k) * (1.0 - p)
        cdf += pmf
    return max(0.0, min(1.0, 1.0 - cdf))


def analyze_match(hub: dict, notes: dict, code: str, fix: list, use_jan: bool = True) -> dict:
    rnd, date_str, time_str, home_key, away_key, home_zh, away_zh = fix
    lg = hub["leagues"][code]
    h, h_fb = _safe_team(hub, code, home_key)
    a, a_fb = _safe_team(hub, code, away_key)
    is_jan = date_str.startswith("2027-01")
    gf = lg["jan_factor"] if (use_jan and is_jan) else 1.0
    cf = lg["jan_c_factor"] if (use_jan and is_jan) else 1.0

    avg_hg = max(0.5, float(lg.get("avg_hg") or 1.45))
    avg_ag = max(0.5, float(lg.get("avg_ag") or 1.15))
    avg_hc = max(1.0, float(lg.get("avg_hc") or 5.5))
    avg_ac = max(1.0, float(lg.get("avg_ac") or 4.5))

    # Home/Away independent Empirical Bayes splits (k=6 established, k=9 promoted)
    h_atk = h.get("h_gfg_eb", h.get("gfg_b", avg_hg)) / avg_hg
    a_def = a.get("a_gag_eb", a.get("gag_b", avg_hg)) / avg_hg
    a_atk = a.get("a_gfg_eb", a.get("gfg_b", avg_ag)) / avg_ag
    h_def = h.get("h_gag_eb", h.get("gag_b", avg_ag)) / avg_ag

    lam_h = max(0.25, min(4.2, avg_hg * h_atk * a_def * gf))
    lam_a = max(0.20, min(3.8, avg_ag * a_atk * h_def * gf))
    lam_g = lam_h + lam_a
    rho = float(lg.get("dc_rho", -0.04))

    # Expanded 12x12 matrix (eliminates tail truncation on extreme xG mismatches)
    p_h = p_d = p_a = p_btts = p_sum = 0.0
    le1 = le2 = le3 = 0.0
    matrix = []
    for i in range(12):
        pi = poisson_p(i, lam_h)
        for j in range(12):
            p = pi * poisson_p(j, lam_a) * dc_tau(i, j, lam_h, lam_a, rho)
            p_sum += p
            matrix.append((i, j, p))
    for i, j, p in matrix:
        p /= p_sum
        if i > j: p_h += p
        elif i == j: p_d += p
        else: p_a += p
        if i > 0 and j > 0: p_btts += p
        if i + j <= 1: le1 += p
        if i + j <= 2: le2 += p
        if i + j <= 3: le3 += p

    # Corners with Home/Away EB + Negative Binomial (NB2 scaling for half-time)
    hc_atk = h.get("h_cf_eb", h.get("cf_b", avg_hc)) / avg_hc
    ac_def = a.get("a_ca_eb", a.get("ca_b", avg_hc)) / avg_hc
    ac_atk = a.get("a_cf_eb", a.get("cf_b", avg_ac)) / avg_ac
    hc_def = h.get("h_ca_eb", h.get("ca_b", avg_ac)) / avg_ac
    lam_c = max(3.5, min(20.0, avg_hc * hc_atk * ac_def * cf + avg_ac * ac_atk * hc_def * cf))

    nb_ratio = float(lg.get("nb_ratio", 1.15))
    avg_tc = float(lg.get("avg_tc") or 10.0)
    nb_alpha = float(lg.get("nb_alpha") if lg.get("nb_alpha") is not None else max(0.0, (nb_ratio - 1.0) / max(avg_tc, 1.0)))

    lam_g_ht = lam_g * float(lg.get("h1_share", 0.44))
    lam_c_ht = lam_c * 0.46
    nb_ratio_ht = 1.0 + nb_alpha * lam_c_ht

    return {
        "code": code, "lg_short": lg["short"], "round": rnd, "date": date_str, "time": time_str,
        "home": home_zh, "away": away_zh, "h_rank": h.get("rank", "?"), "a_rank": a.get("rank", "?"),
        "lam_h": lam_h, "lam_a": lam_a, "lam_g": lam_g, "lam_c": lam_c,
        "lam_g_ht": lam_g_ht, "lam_c_ht": lam_c_ht,
        "o15": (1 - le1) * 100, "o25": (1 - le2) * 100, "u35": le3 * 100,
        "btts": p_btts * 100,
        "c95": neg_bin_over(9.5, lam_c, nb_ratio) * 100,
        "ht_o05": poisson_over(0.5, lam_g_ht) * 100,
        "ht_u15": (1 - poisson_over(1.5, lam_g_ht)) * 100,
        "ht_c35": neg_bin_over(3.5, lam_c_ht, nb_ratio_ht) * 100,
        "ht_cu45": (1 - neg_bin_over(4.5, lam_c_ht, nb_ratio_ht)) * 100,
        "p_h": p_h * 100, "p_d": p_d * 100, "p_a": p_a * 100,
        "note_h": notes.get(home_key, ""), "note_a": notes.get(away_key, ""),
        "fallback": h_fb or a_fb,
    }


def format_match_detail(m: dict) -> str:
    bt_m, bt_b = BACKTEST_OU25.get(m["code"], (0, 0))
    lines = [
        f"⚽ *{m['lg_short']} {m['round']}｜{m['date'][5:]} {m['time']}* (v5模型)",
        f"*{m['home']} (#{m['h_rank']}) vs {m['away']} (#{m['a_rank']})*",
        f"• 預計入球 λ：{m['lam_g']:.2f}（主 {m['lam_h']:.2f} / 客 {m['lam_a']:.2f}）",
        f"• 主/和/客(DC修正)：{m['p_h']:.1f}% / {m['p_d']:.1f}% / {m['p_a']:.1f}%",
        f"• 全場入球：大1.5 *{m['o15']:.1f}%*｜大2.5 *{m['o25']:.1f}%*｜細3.5 *{m['u35']:.1f}%*",
        f"• 雙方入球 BTTS：{m['btts']:.1f}%",
        f"• 半場入球：大0.5 *{m['ht_o05']:.1f}%*｜細1.5 *{m['ht_u15']:.1f}%*（λ {m['lam_g_ht']:.2f}）",
        f"• 全場角球(NB)：預計 *{m['lam_c']:.1f}*｜大9.5 *{m['c95']:.1f}%*",
        f"• 半場角球(NB2/46%估)：大3.5 *{m['ht_c35']:.1f}%*｜細4.5 *{m['ht_cu45']:.1f}%*",
        f"• 回測參考：本聯賽 O/U2.5 模型 {bt_m}% vs B365 {bt_b}%",
    ]
    if m["note_h"]: lines.append(f"• {m['home']}備註：{m['note_h']}")
    if m["note_a"]: lines.append(f"• {m['away']}備註：{m['note_a']}")
    if m.get("fallback"): lines.append("• ⚠️ 資料提示：部分球隊暫缺今季主客樣本，已回退聯賽均值估算。")
    return "\n".join(lines)


def handle_query(raw_text: str) -> str:
    text = (raw_text or "").strip()
    low = text.lower()
    hub, fixtures, notes = load_data()

    if not text or low in ("help", "指令", "menu", "選單", "hi", "你好", "/start"):
        return (
            "📊 *K-Sucess 五大聯賽統計分析 Bot (v5)*\n"
            "已啟用：Dixon-Coles 12×12＋主客EB(升班隊k=9)＋近期衰減＋NB2半場角球。\n\n"
            "• `英超` / `西甲` / `意甲` / `德甲` / `法甲` → 聯賽未來賽程\n"
            "• `高概率` / `高概率 7日` → 跨聯賽 ≥62% 單項統計指標\n"
            "• 直接打隊名（如 `阿仙奴`、`皇馬`、`拜仁`）→ 詳細全/半場分析"
        )

    if "高概率" in text or "62" in low:
        days = 7 if ("7" in text or "七" in text) else 3
        now_hk = datetime.now(HK_TZ)
        today_str = now_hk.strftime("%Y-%m-%d")
        cutoff = (now_hk + timedelta(days=days)).strftime("%Y-%m-%d")
        hits = []
        for code, flist in fixtures.items():
            for f in flist:
                if f[1] < today_str or f[1] > cutoff:
                    continue
                m = analyze_match(hub, notes, code, f)
                tags = []
                if m["o25"] >= 62: tags.append(f"大2.5({m['o25']:.0f}%)")
                if 100 - m["o25"] >= 62: tags.append(f"細2.5({100-m['o25']:.0f}%)")
                if m["c95"] >= 62: tags.append(f"角大9.5({m['c95']:.0f}%)")
                if 100 - m["c95"] >= 62: tags.append(f"角細9.5({100-m['c95']:.0f}%)")
                if m["ht_o05"] >= 62: tags.append(f"半大0.5({m['ht_o05']:.0f}%)")
                if m["ht_u15"] >= 62: tags.append(f"半細1.5({m['ht_u15']:.0f}%)")
                if m["ht_c35"] >= 62: tags.append(f"半角大3.5({m['ht_c35']:.0f}%)")
                if m["ht_cu45"] >= 62: tags.append(f"半角細4.5({m['ht_cu45']:.0f}%)")
                if tags:
                    hits.append(f"• [{m['lg_short']}] {m['date'][5:]} {m['home']} vs {m['away']}\n  " + " / ".join(tags))
        return f"📈 *未來 {days} 日跨聯賽 ≥62% 指標（v5 模型）*\n" + ("\n".join(hits[:12]) if hits else "暫未有符合條件指標。")

    if low in LEAGUE_ALIAS:
        code = LEAGUE_ALIAS[low]
        out = [f"🏆 *{hub['leagues'][code]['name']} 未來賽事統計 (v5)*"]
        for f in fixtures.get(code, [])[:8]:
            m = analyze_match(hub, notes, code, f)
            out.append(f"• {m['date'][5:]} {m['time']} {m['home']} vs {m['away']}\n  λ {m['lam_g']:.2f}｜大2.5 {m['o25']:.0f}%｜半大0.5 {m['ht_o05']:.0f}%｜角 {m['lam_c']:.1f}")
        out.append("\n輸入隊名（例：阿仙奴）睇詳細全/半場分析。")
        return "\n".join(out)

    matches = [analyze_match(hub, notes, c, f) for c, fl in fixtures.items() for f in fl if text in f[5] or text in f[6] or low in f[3].lower() or low in f[4].lower()]
    if matches:
        return "\n\n".join(format_match_detail(m) for m in matches[:2])
    return "搵唔到相關聯賽或球隊，試下輸入 `指令` 查看可用查詢。"


@app.get("/")
def health():
    hub, fixtures, _ = load_data()
    missing = sum(
        1 for c, fl in fixtures.items() for f in fl
        if _safe_team(hub, c, f[3])[1] or _safe_team(hub, c, f[4])[1]
    )
    return JSONResponse({
        "status": "ok",
        "model": hub["meta"].get("model_version", "v5"),
        "matches_in_db": hub["meta"]["total_matches"],
        "upcoming_fixtures": sum(len(v) for v in fixtures.values()),
        "missing_fixture_teams": missing,
    })


@app.get("/query", response_class=PlainTextResponse)
def query_get(q: str = Query(default="help")):
    return handle_query(q)


@app.post("/webhook", response_class=PlainTextResponse)
def twilio_webhook(Body: Optional[str] = Form(default="")):
    reply = handle_query(Body or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return PlainTextResponse(content=f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{reply}</Message></Response>', media_type="application/xml")


def send_telegram_message(chat_id: int, text: str):
    if not TELEGRAM_BOT_TOKEN: return
    try:
        requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage", json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}, timeout=15)
    except Exception as e:
        print(f"[TG ERROR] {e}")


@app.on_event("startup")
def register_telegram_webhook():
    if not TELEGRAM_BOT_TOKEN: return
    wh_url = f"{PUBLIC_URL}/telegram"
    try:
        r = requests.post(f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/setWebhook", json={"url": wh_url}, timeout=15)
        print(f"[TG] setWebhook -> {wh_url} | status={r.status_code}")
    except Exception as e:
        print(f"[TG] setWebhook error: {e}")


@app.post("/telegram")
async def telegram_webhook(request: Request):
    data = await request.json()
    msg = data.get("message") or data.get("edited_message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if chat_id:
        send_telegram_message(chat_id, handle_query("指令" if text.startswith("/start") else text))
    return {"ok": True}
