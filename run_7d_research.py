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
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
MONGO_URI = os.getenv("MONGO_URI", "")

DURATION_MINUTES = int(os.getenv("DURATION_MINUTES", "60"))
TARGET_MARKET = os.getenv("TARGET_MARKET", "ALL")
SEND_WEEKLY_SUMMARY = os.getenv("SEND_WEEKLY_SUMMARY", "true").lower() == "true"

# টার্গেট ৪টি মার্কেট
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
    "mini blender", "car vacuum", "magnetic holder"
]

# সেশন কন্ট্রোল ও বাটন স্টেট
IS_PAUSED = False
SHOULD_STOP = False
LAST_UPDATE_ID = 0
SESSION_REPORTS_COUNT = 0

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
mongo_client = MongoClient(MONGO_URI) if ("mongodb+srv" in MONGO_URI or "mongodb://" in MONGO_URI) else None
db = mongo_client["sujon_dropship_7d"] if mongo_client is not None else None
collection = db["weekly_reports"] if db is not None else None


def get_control_buttons():
    """টেলিগ্রাম কন্ট্রোল প্যানেল বাটন (Pause / Resume / Summary / Stop)"""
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
    """টেলিগ্রামে মেসেজ ও ইনলাইন বাটন পাঠানোর ফাংশন"""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram credentials missing. Output:\n", text)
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
        requests.post(url, json=payload, timeout=15)
    except Exception as e:
        print(f"TG Error: {e}")


def poll_telegram_buttons():
    """টেলিগ্রামের সব ইনলাইন বাটন ক্লিক রিয়েল-টাইমে চেক ও প্রসেস করে"""
    global IS_PAUSED, SHOULD_STOP, LAST_UPDATE_ID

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
                callback_id = cq["id"]

                # বাটন লোডিং অ্যানিমেশন বন্ধ করতে কনফার্মেশন
                requests.post(
                    f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/answerCallbackQuery",
                    json={"callback_query_id": callback_id}
                )

                # কন্ট্রোল বাটন অ্যাকশন
                if data == "gate_pause":
                    IS_PAUSED = True
                    send_tg("⏸ **রিসার্চ Pause করা হয়েছে।** Resume বাটনে চাপ না দেওয়া পর্যন্ত অপেক্ষা করবে।", get_control_buttons())
                elif data == "gate_resume":
                    IS_PAUSED = False
                    send_tg("▶️ **রিসার্চ আবার শুরু হয়েছে!** নতুন ট্রেন্ড স্ক্যান চলছে...", get_control_buttons())
                elif data == "gate_stop":
                    SHOULD_STOP = True
                    send_tg("🛑 **Stop কমান্ড পাওয়া গেছে!** বর্তমান সেশন নিরাপদে বন্ধ হচ্ছে।")
                elif data == "gate_summary":
                    send_7day_summary()

                # প্রোডাক্ট অ্যাপ্রুভাল বাটন অ্যাকশন
                elif data.startswith("approve|"):
                    _, market_geo, prod_name = data.split("|", 2)
                    if collection is not None:
                        collection.update_one(
                            {"market_code": market_geo, "analysis.product_name": {"$regex": prod_name}},
                            {"$set": {"status": "APPROVED", "approved_at": datetime.utcnow()}}
                        )
                    send_tg(f"✅ **Approved ({market_geo}):** `{prod_name}` — লিস্টিং ও ফ্রি মার্কেটিংয়ের জন্য সেভ করা হয়েছে!", get_control_buttons())

                elif data.startswith("reject|"):
                    _, market_geo, prod_name = data.split("|", 2)
                    if collection is not None:
                        collection.update_one(
                            {"market_code": market_geo, "analysis.product_name": {"$regex": prod_name}},
                            {"$set": {"status": "REJECTED"}}
                        )
                    send_tg(f"❌ **Rejected ({market_geo}):** `{prod_name}` বাদ দেওয়া হয়েছে।")

    except Exception as e:
        print(f"Button polling error: {e}")


def send_7day_summary():
    """গত ৭ দিনের (এক সপ্তাহের) সংগৃহীত ডেটার রিপোর্ট পাঠায়"""
    if collection is None:
        send_tg(
            f"📌 **৭-দিনের সামারি:** এই সেশনে এখন পর্যন্ত **{SESSION_REPORTS_COUNT}টি** রিপোর্ট পাঠানো হয়েছে।\n"
            f"(গত ৭ দিনের পূর্ণাঙ্গ হিস্ট্রি দেখতে GitHub Secrets-এ `MONGO_URI` যুক্ত করুন।)",
            get_control_buttons()
        )
        return

    seven_days_ago = datetime.utcnow() - timedelta(days=7)
    recent_docs = list(collection.find({"timestamp": {"$gte": seven_days_ago}}).sort("timestamp", -1))

    if not recent_docs:
        send_tg("🗓️ **গত ৭ দিনের রিপোর্ট:** এখনো কোনো ডেটা জমা হয়নি। স্ক্যান চলছে...", get_control_buttons())
        return

    market_counts = {}
    approved_count = 0
    for d in recent_docs:
        m = d.get("market_name", "Unknown")
        market_counts[m] = market_counts.get(m, 0) + 1
        if d.get("status") == "APPROVED":
            approved_count += 1

    breakdown_str = ", ".join([f"{k}: {v}টি" for k, v in market_counts.items()])
    top_5 = recent_docs[:5]

    lines = [
        f"🗓️ **গত ৭ দিনের (১ সপ্তাহ) মার্কেট রিপোর্ট**",
        f"━━━━━━━━━━━━━━━━━━━━",
        f"📦 **মোট প্রোডাক্ট বিশ্লেষিত:** {len(recent_docs)}টি",
        f"✅ **আপনার Approved প্রোডাক্ট:** {approved_count}টি",
        f"🌍 **মার্কেট হিসাব:** {breakdown_str}\n",
        f"🔥 **সর্বশেষ ৫টি ট্রেন্ডিং প্রোডাক্ট:**"
    ]

    for i, doc in enumerate(top_5, 1):
        a = doc.get("analysis", {})
        status_icon = "✅" if doc.get("status") == "APPROVED" else "⏳"
        lines.append(
            f"{i}. {status_icon} *{a.get('product_name', 'N/A')}* ({doc.get('market_name', '')}) — "
            f"চান্স: *{a.get('success_chance_percent', 'N/A')}* | {doc.get('growth_7d', '')}"
        )

    send_tg("\n".join(lines), get_control_buttons())


def fetch_7day_trends(geo):
    """গত ৭ দিনের (now 7-d) রাইজিং সার্চ ট্রেন্ড সংগ্রহ করে"""
    pytrends = TrendReq(hl='en-US', tz=360)
    found = []
    for kw in random.sample(SEED_KEYWORDS, 3):
        poll_telegram_buttons()
        if SHOULD_STOP:
            break
        try:
            pytrends.build_payload([kw], cat=0, timeframe='now 7-d', geo=geo)
            related = pytrends.related_queries()
            rising_df = related.get(kw, {}).get('rising')
            if rising_df is not None and not rising_df.empty:
                for item in rising_df.head(2).to_dict('records'):
                    found.append({
                        "query": item['query'],
                        "growth_7d": f"+{item['value']}%" if item['value'] != 'Breakout' else "Breakout (5000%+)"
                    })
            time.sleep(2)
        except Exception as e:
            print(f"[{geo}] Trend warning ({kw}): {e}")
    return found


def analyze_with_gemini(market_info, trend_item):
    """Gemini AI দিয়ে প্রোডাক্টের সাকসেস চান্স ও মার্কেট অ্যানালাইসিস করে"""
    if not client:
        return None
    prompt = f"""
    Analyze this 7-day search trend for dropshipping in {market_info['name']} ({market_info['model']}):
    Trend: {json.dumps(trend_item)}

    Respond ONLY in valid JSON with these keys:
    {{
        "product_name": "Physical product name",
        "is_physical_product": true or false,
        "success_chance_percent": "1% to 95%",
        "why_it_sells": "1-2 short lines on demand and buyer fit",
        "sourcing_price": "Estimated cost in {market_info['currency']}",
        "selling_price": "Suggested price in {market_info['currency']}",
        "target_buyer": "Target audience",
        "free_marketing_angle": "Short organic video hook for Reels/Shorts/TikTok",
        "risk_note": "1-line risk"
    }}
    """
    try:
        res = client.models.generate_content(model='gemini-2.5-flash', contents=prompt)
        raw = res.text.strip()
        if raw.startswith("```json"):
            raw = raw[7:-3].strip()
        elif raw.startswith("```"):
            raw = raw[3:-3].strip()
        return json.loads(raw)
    except Exception as e:
        print(f"Gemini error: {e}")
        return None


def main():
    global SESSION_REPORTS_COUNT, IS_PAUSED, SHOULD_STOP

    start_time = time.time()
    end_time = start_time + (DURATION_MINUTES * 60)

    markets_to_scan = (
        ALL_MARKETS
        if TARGET_MARKET == "ALL"
        else {TARGET_MARKET: ALL_MARKETS[TARGET_MARKET]}
    )

    send_tg(
        f"⚡ **GitHub Actions রিসার্চ গেট চালু হয়েছে!**\n"
        f"⏱️ **সেশন সময়:** {DURATION_MINUTES} মিনিট\n"
        f"🌍 **মার্কেট:** {', '.join([m['name'] for m in markets_to_scan.values()])}\n"
        f"📅 **টাইমফ্রেম:** গত ৭ দিন (1 Week Trend)\n\n"
        f"নিচের বাটনগুলো থেকে আপনি সবকিছু নিয়ন্ত্রণ করতে পারবেন 👇",
        get_control_buttons()
    )

    if SEND_WEEKLY_SUMMARY:
        send_7day_summary()

    cycle = 0

    while time.time() < end_time and not SHOULD_STOP:
        poll_telegram_buttons()

        if IS_PAUSED:
            time.sleep(3)
            continue

        cycle += 1
        print(f"=== Cycle {cycle} ===")

        for _, m_info in markets_to_scan.items():
            poll_telegram_buttons()
            if time.time() >= end_time or SHOULD_STOP:
                break

            while IS_PAUSED and not SHOULD_STOP and time.time() < end_time:
                poll_telegram_buttons()
                time.sleep(2)

            trends = fetch_7day_trends(m_info["geo"])
            for t_item in trends:
                poll_telegram_buttons()
                if time.time() >= end_time or SHOULD_STOP:
                    break

                analysis = analyze_with_gemini(m_info, t_item)
                if analysis and analysis.get("is_physical_product"):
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
                        f"📦 **প্রোডাক্ট:** `{analysis['product_name']}`\n"
                        f"📈 **৭ দিনের গ্রোথ:** {t_item['growth_7d']} (`{t_item['query']}`)\n"
                        f"🎯 **সাকসেস চান্স:** **{analysis['success_chance_percent']}**\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"💡 **কেন চলবে:** {analysis['why_it_sells']}\n"
                        f"👤 **টার্গেট বায়ার:** {analysis['target_buyer']}\n"
                        f"💰 **কেনা দাম:** {analysis['sourcing_price']} | **বিক্রয় দাম:** {analysis['selling_price']}\n"
                        f"🎬 **ফ্রি মার্কেটিং আইডিয়া:** {analysis['free_marketing_angle']}\n"
                        f"⚠️ **রিস্ক:** {analysis['risk_note']}\n"
                        f"━━━━━━━━━━━━━━━━━━━━\n"
                        f"👇 **প্রোডাক্টটি নিয়ে সিদ্ধান্ত দিন:**"
                    )

                    # প্রতিটি প্রোডাক্টের সাথে আলাদা ইনলাইন বাটন
                    product_buttons = {
                        "inline_keyboard": [
                            [
                                {"text": "✅ Approve & Save", "callback_data": f"approve|{m_info['geo']}|{analysis['product_name'][:25]}"},
                                {"text": "❌ Reject", "callback_data": f"reject|{m_info['geo']}|{analysis['product_name'][:25]}"}
                            ],
                            [
                                {"text": "📊 ৭-দিনের রিপোর্ট", "callback_data": "gate_summary"},
                                {"text": "🛑 Stop", "callback_data": "gate_stop"}
                            ]
                        ]
                    }
                    send_tg(msg, product_buttons)
                time.sleep(2)

        if time.time() < end_time and not SHOULD_STOP:
            time.sleep(10)

    send_tg(
        f"🏁 **রিসার্চ সেশন সম্পন্ন হয়েছে!**\n"
        f"মোট লুপ: {cycle}টি | এই সেশনে পাঠানো রিপোর্ট: {SESSION_REPORTS_COUNT}টি।"
    )


if __name__ == "__main__":
    main()
