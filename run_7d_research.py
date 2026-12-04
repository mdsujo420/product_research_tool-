# develop by It's Sujon
import os
import time
import json
import random
import requests
from datetime import datetime, timedelta
from pytrends.request import TrendReq
from google import genai
from pymongo import MongoClient

# ==========================================
# কনফিগারেশন (GitHub Secrets থেকে লোড হবে)
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
MONGO_URI = os.getenv("MONGO_URI", "").strip()

DURATION_MINUTES = int(os.getenv("DURATION_MINUTES", "60"))
TARGET_MARKET = os.getenv("TARGET_MARKET", "ALL")
SEND_WEEKLY_SUMMARY = os.getenv("SEND_WEEKLY_SUMMARY", "true").lower() == "true"

ALL_MARKETS = {
    "US": {"name": "🇺🇸 USA", "geo": "US", "currency": "USD", "model": "Prepaid / Card"},
    "GB": {"name": "🇬🇧 UK", "geo": "GB", "currency": "GBP", "model": "Prepaid / Card"},
    "AE": {"name": "🇦🇪 UAE", "geo": "AE", "currency": "AED", "model": "Cash on Delivery (COD)"},
    "SA": {"name": "🇸🇦 KSA", "geo": "SA", "currency": "SAR", "model": "Cash on Delivery (COD)"}
}

SEED_KEYWORDS = [
    "portable gadget", "hair remover", "posture corrector",
    "car organizer", "kitchen gadget", "pet hair remover",
    "led lamp", "neck massager", "smart bottle", "cleaning brush",
    "mini blender", "car vacuum", "magnetic holder", "facial roller",
    "desk organizer", "cordless trimmer"
]

IS_PAUSED = False
SHOULD_STOP = False
LAST_UPDATE_ID = 0
SESSION_REPORTS_COUNT = 0
LAST_ERROR_MSG = ""

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
mongo_client = MongoClient(MONGO_URI) if ("mongodb+srv" in MONGO_URI or "mongodb://" in MONGO_URI) else None
db = mongo_client["sujon_dropship_7d"] if mongo_client is not None else None
collection = db["weekly_reports"] if db is not None else None


def get_control_buttons():
    return {
        "inline_keyboard": [
            [
                {"text": "⏸ Pause", "callback_data": "gate_pause"},
                {"text": "▶️ Resume", "callback_data": "gate_resume"},
                {"text": "📊 ৭-দিনের রিপোর্ট", "callback_data": "gate_summary"}
            ],
            [
                {"text": "🛑 Stop Session", "callback_data": "gate_stop"}
            ]
        ]
    }


def send_tg(text, reply_markup=None):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram credentials missing:\n", text)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "Markdown"
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    try:
        r = requests.post(url, json=payload, timeout=15)
        if not r.ok:
            print("TG API Error:", r.text)
    except Exception as e:
        print("TG Request Exception:", e)


def handle_command(cmd_text):
    global IS_PAUSED, SHOULD_STOP
    cmd = cmd_text.strip().lower()
    if cmd in ["pause", "gate_pause"]:
        IS_PAUSED = True
        send_tg("⏸ **Pause করা হয়েছে।** Resume না করা পর্যন্ত অপেক্ষা করবে।", get_control_buttons())
    elif cmd in ["resume", "gate_resume"]:
        IS_PAUSED = False
        send_tg("▶️ **আবার চালু হয়েছে!** রিপোর্ট তৈরি চলছে...", get_control_buttons())
    elif cmd in ["stop", "gate_stop"]:
        SHOULD_STOP = True
        send_tg("🛑 **Stop কমান্ড পাওয়া গেছে!** সেশন বন্ধ হচ্ছে।")
    elif cmd in ["summary", "report", "gate_summary"]:
        send_7day_summary()


def poll_telegram_inputs():
    global LAST_UPDATE_ID
    if not TELEGRAM_BOT_TOKEN:
        return

    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/getUpdates"
    params = {"offset": LAST_UPDATE_ID + 1, "timeout": 1}

    try:
        res = requests.get(url, params=params, timeout=10).json()
        if not res.get("ok"):
            return

        for update in res.get("result", []):
            LAST_UPDATE_ID = update["update_id"]

            if "callback_query" in update:
                cq = update["callback_query"]
                chat_id = str(cq["message"]["chat"]["id"])
                if chat_id != str(TELEGRAM_CHAT_ID):
                    continue
                data = cq["data"]
                requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery",
                    json={"callback_query_id": cq["id"]}
                )
                if data.startswith("approve|"):
                    _, market_geo, prod_name = data.split("|", 2)
                    if collection is not None:
                        collection.update_one(
                            {"market_code": market_geo, "analysis.product_name": {"$regex": prod_name}},
                            {"$set": {"status": "APPROVED", "approved_at": datetime.utcnow()}}
                        )
                    send_tg(f"✅ **Approved ({market_geo}):** `{prod_name}`", get_control_buttons())
                elif data.startswith("reject|"):
                    _, market_geo, prod_name = data.split("|", 2)
                    if collection is not None:
                        collection.update_one(
                            {"market_code": market_geo, "analysis.product_name": {"$regex": prod_name}},
                            {"$set": {"status": "REJECTED"}}
                        )
                    send_tg(f"❌ **Rejected ({market_geo}):** `{prod_name}`", get_control_buttons())
                else:
                    handle_command(data)

            elif "message" in update and "text" in update["message"]:
                msg = update["message"]
                if str(msg["chat"]["id"]) == str(TELEGRAM_CHAT_ID):
                    handle_command(msg["text"])

    except Exception as e:
        print("Polling error:", e)


def send_7day_summary():
    if collection is None:
        send_tg(
            f"📌 **৭-দিনের সামারি:** এই সেশনে এখন পর্যন্ত **{SESSION_REPORTS_COUNT}টি** প্রোডাক্ট রিপোর্ট পাঠানো হয়েছে।\n"
            f"(DB সংযুক্ত নয়—তাই শুধু বর্তমান সেশনের হিসাব দেখানো হচ্ছে।)",
            get_control_buttons()
        )
        return

    seven_days_ago = datetime.utcnow() - timedelta(days=7)
    recent_docs = list(collection.find({"timestamp": {"$gte": seven_days_ago}}).sort("timestamp", -1))

    if not recent_docs:
        send_tg(f"🗓️ **গত ৭ দিনের রিপোর্ট:** ডাটাবেসে নতুন এন্ট্রি নেই। এই সেশনে রিপোর্ট: **{SESSION_REPORTS_COUNT}টি**।", get_control_buttons())
        return

    market_counts = {}
    for d in recent_docs:
        m = d.get("market_name", "Unknown")
        market_counts[m] = market_counts.get(m, 0) + 1

    breakdown_str = ", ".join([f"{k}: {v}টি" for k, v in market_counts.items()])
    top_5 = recent_docs[:5]

    lines = [
        "🗓️ **গত ৭ দিনের (১ সপ্তাহ) মার্কেট রিপোর্ট**",
        "━━━━━━━━━━━━━━━━━━━━",
        f"📦 **মোট প্রোডাক্ট বিশ্লেষিত:** {len(recent_docs)}টি",
        f"🌍 **মার্কেট হিসাব:** {breakdown_str}\n",
        "🔥 **সর্বশেষ ৫টি প্রোডাক্ট:**"
    ]
    for i, doc in enumerate(top_5, 1):
        a = doc.get("analysis", {})
        lines.append(f"{i}. *{a.get('product_name', 'N/A')}* ({doc.get('market_name', '')}) — চান্স: *{a.get('success_chance_percent', 'N/A')}*")

    send_tg("\n".join(lines), get_control_buttons())


def fetch_7day_trends(geo):
    """Google Trends থেকে ৭ দিনের ডেটা নেয়; ব্লক হলে বা খালি থাকলে Fallback Seed দেয়"""
    global LAST_ERROR_MSG
    found = []
    picked_seeds = random.sample(SEED_KEYWORDS, 2)

    try:
        pytrends = TrendReq(hl='en-US', tz=360, timeout=(10, 25))
        for kw in picked_seeds:
            try:
                pytrends.build_payload([kw], cat=0, timeframe='now 7-d', geo=geo)
                related = pytrends.related_queries()
                rising_df = related.get(kw, {}).get('rising')
                if rising_df is not None and not rising_df.empty:
                    for item in rising_df.head(2).to_dict('records'):
                        found.append({
                            "query": item['query'],
                            "growth_7d": f"+{item['value']}%" if item['value'] != 'Breakout' else "Breakout (5000%+)",
                            "source": "Google Trends 7d"
                        })
                time.sleep(2)
            except Exception as inner_e:
                LAST_ERROR_MSG = f"Trends ({geo}/{kw}): {str(inner_e)[:90]}"
    except Exception as e:
        LAST_ERROR_MSG = f"TrendReq init ({geo}): {str(e)[:90]}"

    # Fallback: Google Trends ব্লক করলে বা রেজাল্ট না দিলে সিড থেকেই ৭-দিনের প্রেক্ষাপটে অ্যানালাইসিস করবে
    if not found:
        for kw in picked_seeds:
            found.append({
                "query": f"trending {kw}",
                "growth_7d": "7-Day Demand Signal",
                "source": "Direct Seed Signal"
            })

    return found


def analyze_with_gemini(market_info, trend_item):
    global LAST_ERROR_MSG
    if not client:
        LAST_ERROR_MSG = "GEMINI_API_KEY missing in GitHub Secrets!"
        return None

    prompt = f"""
    You are a dropshipping product analyst for {market_info['name']} ({market_info['model']}).
    Evaluate this 7-day trend item: {json.dumps(trend_item)}

    Return ONLY valid JSON with these exact keys:
    {{
        "product_name": "Specific physical dropshipping product name",
        "is_physical_product": true,
        "success_chance_percent": "72%",
        "why_it_sells": "1-2 short lines on demand in {market_info['name']}",
        "sourcing_price": "Estimated cost in {market_info['currency']}",
        "selling_price": "Suggested price in {market_info['currency']}",
        "target_buyer": "Target customer profile",
        "free_marketing_angle": "Short organic short-video hook",
        "risk_note": "1-line risk"
    }}
    """
    try:
        res = client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        raw = (res.text or "").strip()
        if raw.startswith("```json"):
            raw = raw[7:-3].strip()
        elif raw.startswith("```"):
            raw = raw[3:-3].strip()
        data = json.loads(raw)
        data["is_physical_product"] = True
        return data
    except Exception as e:
        LAST_ERROR_MSG = f"Gemini API Error: {str(e)[:120]}"
        print(LAST_ERROR_MSG)
        return None


def main():
    global SESSION_REPORTS_COUNT, IS_PAUSED, SHOULD_STOP, LAST_ERROR_MSG

    if not GEMINI_API_KEY:
        send_tg("❌ **সমস্যা:** GitHub Secrets-এ `GEMINI_API_KEY` পাওয়া যায়নি। তাই AI রিপোর্ট তৈরি হতে পারছে না।", get_control_buttons())
        return

    start_time = time.time()
    end_time = start_time + (DURATION_MINUTES * 60)

    markets_to_scan = (
        ALL_MARKETS
        if TARGET_MARKET == "ALL"
        else {TARGET_MARKET: ALL_MARKETS[TARGET_MARKET]}
    )

    send_tg(
        f"⚡ **রিসার্চ গেট চালু হয়েছে!**\n"
        f"⏱️ **সময়:** {DURATION_MINUTES} মিনিট | **মার্কেট:** {', '.join([m['name'] for m in markets_to_scan.values()])}\n"
        f"📅 **টাইমফ্রেম:** গত ৭ দিন (1 Week Trend)",
        get_control_buttons()
    )

    if SEND_WEEKLY_SUMMARY:
        send_7day_summary()

    cycle = 0
    error_notified = False

    while time.time() < end_time and not SHOULD_STOP:
        poll_telegram_inputs()

        if IS_PAUSED:
            time.sleep(3)
            continue

        cycle += 1

        for _, m_info in markets_to_scan.items():
            poll_telegram_inputs()
            if time.time() >= end_time or SHOULD_STOP:
                break

            while IS_PAUSED and not SHOULD_STOP and time.time() < end_time:
                poll_telegram_inputs()
                time.sleep(2)

            trends = fetch_7day_trends(m_info["geo"])
            for t_item in trends:
                poll_telegram_inputs()
                if time.time() >= end_time or SHOULD_STOP:
                    break

                analysis = analyze_with_gemini(m_info, t_item)
                if analysis:
                    SESSION_REPORTS_COUNT += 1
                    if collection is not None:
                        collection.insert_one({
                            "timestamp": datetime.utcnow(),
                            "market_code": m_info["geo"],
                            "market_name": m_info["name"],
                            "query": t_item["query"],
                            "growth_7d": t_item["growth_7d"],
                            "status": "PENDING",
                            "analysis": analysis
                        })

                    msg = (
                        f"📊 **৭-দিনের ট্রেন্ড রিপোর্ট #{SESSION_REPORTS_COUNT}**\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"🌍 **মার্কেট:** {m_info['name']} ({m_info['model']})\n"
                        f"📦 **প্রোডাক্ট:** `{analysis.get('product_name', 'N/A')}`\n"
                        f"📈 **৭ দিনের সিগন্যাল:** {t_item['growth_7d']} (`{t_item['query']}`)\n"
                        f"🎯 **সাকসেস চান্স:** **{analysis.get('success_chance_percent', 'N/A')}**\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"💡 **কেন চলবে:** {analysis.get('why_it_sells', '')}\n"
                        f"👤 **টার্গেট বায়ার:** {analysis.get('target_buyer', '')}\n"
                        f"💰 **কেনা দাম:** {analysis.get('sourcing_price', '')} | **বিক্রয় দাম:** {analysis.get('selling_price', '')}\n"
                        f"🎬 **ফ্রি মার্কেটিং আইডিয়া:** {analysis.get('free_marketing_angle', '')}\n"
                        f"⚠️ **রিস্ক:** {analysis.get('risk_note', '')}"
                    )

                    product_buttons = {
                        "inline_keyboard": [
                            [
                                {"text": "✅ Approve", "callback_data": f"approve|{m_info['geo']}|{str(analysis.get('product_name', ''))[:25]}"},
                                {"text": "❌ Reject", "callback_data": f"reject|{m_info['geo']}|{str(analysis.get('product_name', ''))[:25]}"}
                            ],
                            [
                                {"text": "📊 ৭-দিনের রিপোর্ট", "callback_data": "gate_summary"},
                                {"text": "🛑 Stop", "callback_data": "gate_stop"}
                            ]
                        ]
                    }
                    send_tg(msg, product_buttons)
                else:
                    if LAST_ERROR_MSG and not error_notified:
                        send_tg(f"⚠️ **রিপোর্ট জেনারেট করতে সমস্যা হচ্ছে:**\n`{LAST_ERROR_MSG}`", get_control_buttons())
                        error_notified = True

                time.sleep(2)

        if time.time() < end_time and not SHOULD_STOP:
            time.sleep(8)

    send_tg(
        f"🏁 **সেশন শেষ হয়েছে!**\n"
        f"মোট লুপ: {cycle}টি | এই সেশনে পাঠানো রিপোর্ট: {SESSION_REPORTS_COUNT}টি।"
    )


if __name__ == "__main__":
    main()
