import json
import math
import os
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import FastAPI, Form, Query
from fastapi.responses import PlainTextResponse, JSONResponse

app = FastAPI(title="五大聯賽數據分析 WhatsApp Bot")

DATA_PATH = os.path.join(os.path.dirname(__file__), "hub_data.json")
FIXTURES_PATH = os.path.join(os.path.dirname(__file__), "fixtures.json")

HK_TZ = timezone(timedelta(hours=8))

LEAGUE_ALIAS = {
    "英超": "EPL", "epl": "EPL", "premier": "EPL",
    "西甲": "LALIGA", "laliga": "LALIGA", "la liga": "LALIGA",
    "意甲": "SERIEA", "seriea": "SERIEA", "serie a": "SERIEA",
    "德甲": "BUNDES", "bundes": "BUNDES", "bundesliga": "BUNDES",
    "法甲": "LIGUE1", "ligue1": "LIGUE1", "ligue 1": "LIGUE1",
}

BACKTEST_OU25 = {
    "EPL": (58.7, 57.7),
    "LALIGA": (57.6, 59.4),
    "SERIEA": (54.7, 57.4),
    "BUNDES": (61.6, 61.5),
    "LIGUE1": (55.3, 57.2),
}


def load_data():
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        hub = json.load(f)
    with open(FIXTURES_PATH, "r", encoding="utf-8") as f:
        fx = json.load(f)
    return hub, fx.get("fixtures", {}), fx.get("notes", {})


def poisson_p(k: int, lam: float) -> float:
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def poisson_over(line: float, lam: float) -> float:
    cdf = sum(poisson_p(k, lam) for k in range(int(math.floor(line)) + 1))
    return max(0.0, min(1.0, 1.0 - cdf))


def analyze_match(hub: dict, notes: dict, code: str, fix: list, use_jan: bool = True) -> dict:
    rnd, date_str, time_str, home_key, away_key, home_zh, away_zh = fix
    lg = hub["leagues"][code]
    h = hub["teams"][code][home_key]
    a = hub["teams"][code][away_key]
    lg_mean_g = lg["avg_tg"] / 2.0
    lg_mean_c = lg["avg_tc"] / 2.0
    is_jan = date_str.startswith("2027-01")
    gf = lg["jan_factor"] if (use_jan and is_jan) else 1.0
    cf = lg["jan_c_factor"] if (use_jan and is_jan) else 1.0

    lam_h = max(0.25, min(4.2, lg["avg_hg"] * (h["gfg_b"] / lg_mean_g) * (a["gag_b"] / lg_mean_g) * gf))
    lam_a = max(0.20, min(3.8, lg["avg_ag"] * (a["gfg_b"] / lg_mean_g) * (h["gag_b"] / lg_mean_g) * gf))
    lam_g = lam_h + lam_a

    lam_ch = max(1.8, min(10.5, lg["avg_hc"] * (h["cf_b"] / lg_mean_c) * (a["ca_b"] / lg_mean_c) * cf))
    lam_ca = max(1.5, min(9.5, lg["avg_ac"] * (a["cf_b"] / lg_mean_c) * (h["ca_b"] / lg_mean_c) * cf))
    lam_c = lam_ch + lam_ca

    # 1st half (exact HT goal share; 46% estimated HT corner share)
    lam_g_ht = lam_g * lg["h1_share"]
    lam_c_ht = lam_c * 0.46

    p_h = p_d = p_a = p_btts = 0.0
    for i in range(9):
        pi = poisson_p(i, lam_h)
        for j in range(9):
            p = pi * poisson_p(j, lam_a)
            if i > j:
                p_h += p
            elif i == j:
                p_d += p
            else:
                p_a += p
            if i > 0 and j > 0:
                p_btts += p

    return {
        "code": code, "lg_short": lg["short"], "round": rnd,
        "date": date_str, "time": time_str,
        "home": home_zh, "away": away_zh,
        "home_key": home_key, "away_key": away_key,
        "h_rank": h["rank"], "a_rank": a["rank"],
        "lam_h": lam_h, "lam_a": lam_a, "lam_g": lam_g,
        "lam_c": lam_c, "lam_g_ht": lam_g_ht, "lam_c_ht": lam_c_ht,
        "o15": poisson_over(1.5, lam_g) * 100,
        "o25": poisson_over(2.5, lam_g) * 100,
        "u35": (1 - poisson_over(3.5, lam_g)) * 100,
        "btts": p_btts * 100,
        "c95": poisson_over(9.5, lam_c) * 100,
        "ht_o05": poisson_over(0.5, lam_g_ht) * 100,
        "ht_u15": (1 - poisson_over(1.5, lam_g_ht)) * 100,
        "ht_c35": poisson_over(3.5, lam_c_ht) * 100,
        "ht_cu45": (1 - poisson_over(4.5, lam_c_ht)) * 100,
        "p_h": p_h * 100, "p_d": p_d * 100, "p_a": p_a * 100,
        "note_h": notes.get(home_key, ""), "note_a": notes.get(away_key, ""),
    }


def format_match_detail(m: dict) -> str:
    bt_m, bt_b = BACKTEST_OU25.get(m["code"], (0, 0))
    lines = [
        f"⚽ *{m['lg_short']} {m['round']}｜{m['date'][5:]} {m['time']}*",
        f"*{m['home']} (#{m['h_rank']}) vs {m['away']} (#{m['a_rank']})*",
        f"• 預計入球 λ：{m['lam_g']:.2f}（主 {m['lam_h']:.2f} / 客 {m['lam_a']:.2f}）",
        f"• 全場入球：大1.5 *{m['o15']:.1f}%*｜大2.5 *{m['o25']:.1f}%*｜細3.5 *{m['u35']:.1f}%*",
        f"• 雙方入球 BTTS：{m['btts']:.1f}%",
        f"• 半場入球：大0.5 *{m['ht_o05']:.1f}%*｜細1.5 *{m['ht_u15']:.1f}%*（λ {m['lam_g_ht']:.2f}）",
        f"• 全場角球：預計 *{m['lam_c']:.1f}*｜大9.5 *{m['c95']:.1f}%*",
        f"• 半場角球(46%估)：大3.5 *{m['ht_c35']:.1f}%*｜細4.5 *{m['ht_cu45']:.1f}%*",
        f"• 回測參考：本聯賽 O/U2.5 模型 {bt_m}% vs B365 {bt_b}%",
    ]
    if m["note_h"]:
        lines.append(f"• {m['home']}備註：{m['note_h']}")
    if m["note_a"]:
        lines.append(f"• {m['away']}備註：{m['note_a']}")
    return "\n".join(lines)


def handle_query(raw_text: str) -> str:
    text = (raw_text or "").strip()
    low = text.lower()
    hub, fixtures, notes = load_data()

    if not text or low in ("help", "指令", "menu", "選單", "hi", "你好"):
        return (
            "📊 *五大聯賽統計分析 Bot*\n"
            "可用指令（僅供統計數據參考）：\n"
            "• `英超` / `西甲` / `意甲` / `德甲` / `法甲` → 查該聯賽未來賽程大細指標\n"
            "• `高概率` → 查 3 日內跨聯賽 ≥62% 單項統計指標\n"
            "• `高概率 7日` → 查 7 日內跨聯賽 ≥62% 單項統計指標\n"
            "• 直接打隊名（如 `阿仙奴`、`皇馬`、`拜仁`）→ 查該隊詳細全/半場入球與角球數據\n"
            f"\n數據快照更新至：{hub['meta'].get('generated', '2026-12-28')}"
        )

    # High probability screen (>= 62%)
    if "高概率" in text or "62" in low:
        days = 7 if ("7" in text or "七" in text) else 3
        now = datetime.now(HK_TZ)
        cutoff = (now + timedelta(days=days)).strftime("%Y-%m-%d")
        hits = []
        for code, flist in fixtures.items():
            for f in flist:
                if f[1] > cutoff:
                    continue
                m = analyze_match(hub, notes, code, f)
                tags = []
                if m["o25"] >= 62:
                    tags.append(f"大2.5({m['o25']:.0f}%)")
                if 100 - m["o25"] >= 62:
                    tags.append(f"細2.5({100-m['o25']:.0f}%)")
                if m["c95"] >= 62:
                    tags.append(f"角大9.5({m['c95']:.0f}%)")
                if 100 - m["c95"] >= 62:
                    tags.append(f"角細9.5({100-m['c95']:.0f}%)")
                if m["ht_o05"] >= 62:
                    tags.append(f"半大0.5({m['ht_o05']:.0f}%)")
                if m["ht_u15"] >= 62:
                    tags.append(f"半細1.5({m['ht_u15']:.0f}%)")
                if m["ht_c35"] >= 62:
                    tags.append(f"半角大3.5({m['ht_c35']:.0f}%)")
                if m["ht_cu45"] >= 62:
                    tags.append(f"半角細4.5({m['ht_cu45']:.0f}%)")
                if tags:
                    hits.append(f"• [{m['lg_short']}] {m['date'][5:]} {m['home']} vs {m['away']}\n  " + " / ".join(tags))
        if not hits:
            return f"未來 {days} 日暫未有符合 ≥62% 嘅篩選指標，可試打 `高概率 7日`。"
        header = f"📈 *未來 {days} 日跨聯賽 ≥62% 統計指標（僅供數據參考）*\n"
        return header + "\n".join(hits[:12])

    # League query
    if low in LEAGUE_ALIAS:
        code = LEAGUE_ALIAS[low]
        flist = fixtures.get(code, [])[:8]
        out = [f"🏆 *{hub['leagues'][code]['name']} 未來賽事統計摘要*"]
        for f in flist:
            m = analyze_match(hub, notes, code, f)
            out.append(
                f"• {m['date'][5:]} {m['time']} {m['home']} vs {m['away']}\n"
                f"  λ {m['lam_g']:.2f}｜大2.5 {m['o25']:.0f}%｜半大0.5 {m['ht_o05']:.0f}%｜角 {m['lam_c']:.1f}"
            )
        out.append("\n輸入隊名（例：阿仙奴）睇詳細全/半場分析。")
        return "\n".join(out)

    # Team search across all 5 leagues
    matches = []
    for code, flist in fixtures.items():
        for f in flist:
            if (text in f[5] or text in f[6] or low in f[3].lower() or low in f[4].lower()):
                matches.append(analyze_match(hub, notes, code, f))
    if matches:
        return "\n\n".join(format_match_detail(m) for m in matches[:2])

    return "搵唔到相關聯賽或球隊，試下輸入 `指令` 查看可用查詢（例：`英超`、`高概率 7日`、`阿仙奴`）。"


@app.get("/")
def health():
    hub, fixtures, _ = load_data()
    return JSONResponse({
        "status": "ok",
        "matches_in_db": hub["meta"]["total_matches"],
        "generated": hub["meta"]["generated"],
        "upcoming_fixtures": sum(len(v) for v in fixtures.values()),
    })


@app.get("/query", response_class=PlainTextResponse)
def query_get(q: str = Query(default="help")):
    return handle_query(q)


def _xml_escape(s: str) -> str:
    return (
        s.replace("&", "&amp;")
         .replace("<", "&lt;")
         .replace(">", "&gt;")
    )


@app.post("/webhook", response_class=PlainTextResponse)
def twilio_webhook(Body: Optional[str] = Form(default="")):
    reply = handle_query(Body or "")
    twiml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{_xml_escape(reply)}</Message></Response>'
    return PlainTextResponse(content=twiml, media_type="application/xml")

import requests
from fastapi import Request

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL", "https://keith-bot.onrender.com").rstrip("/")


def send_telegram_message(chat_id: int, text: str):
    if not TELEGRAM_BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        requests.post(
            url,
            json={"chat_id": chat_id, "text": text, "parse_mode": "Markdown"},
            timeout=15,
        )
    except Exception as e:
        print(f"[TG ERROR] {e}")


@app.on_event("startup")
def register_telegram_webhook():
    if not TELEGRAM_BOT_TOKEN:
        print("[TG] TELEGRAM_BOT_TOKEN not set; skipping webhook setup.")
        return
    wh_url = f"{PUBLIC_URL}/telegram"
    api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/setWebhook"
    try:
        r = requests.post(api_url, json={"url": wh_url}, timeout=15)
        print(f"[TG] setWebhook -> {wh_url} | status={r.status_code} | {r.text}")
    except Exception as e:
        print(f"[TG] setWebhook error: {e}")


@app.post("/telegram")
async def telegram_webhook(request: Request):
    data = await request.json()
    msg = data.get("message") or data.get("edited_message") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id:
        return {"ok": True}
    if text.startswith("/start"):
        text = "指令"
    reply = handle_query(text)
    send_telegram_message(chat_id, reply)
    return {"ok": True}
