# 7-Day Multi-Market Dropshipping Research Gate
**Develop by It’s Sujon**

## ফোল্ডার স্ট্রাকচার (ZIP আনজিপ করার পর যেমন থাকবে):
- `.github/workflows/research_gate.yml` (GitHub Actions ওয়ার্কফ্লো ফাইল)
- `run_7d_research.py` (মেইন পাইথন রিসার্চ ও টেলিগ্রাম বাটন কন্ট্রোল ইঞ্জিন)
- `README.md` (সেটআপ গাইড)

## GitHub-এ সেটআপ করার নিয়ম:
1. এই ZIP ফাইলটি আনজিপ করে সব ফাইল (`.github` ফোল্ডারসহ) আপনার GitHub রিপোজিটরিতে আপলোড করুন।
2. রিপোজিটরির **Settings → Secrets and variables → Actions**-এ গিয়ে নিচের ৪টি Secret যোগ করুন:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `GEMINI_API_KEY`
   - `MONGO_URI`
3. এরপর **Actions** ট্যাবে গিয়ে **7-Day Market Research Gate** সিলেক্ট করে **Run workflow** চাপুন।
4. চালু হওয়ার সাথে সাথে আপনার টেলিগ্রামে কন্ট্রোল বাটন (`⏸ Pause`, `▶️ Resume`, `📊 ৭-দিনের রিপোর্ট`, `🛑 Stop`) এবং প্রতিটি প্রোডাক্টের নিচে (`✅ Approve & Save`, `❌ Reject`) বাটন চলে আসবে।
