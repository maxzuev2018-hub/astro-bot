import os
import re
import sqlite3
import asyncio
from datetime import datetime
import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from openai import OpenAI
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command
from aiogram.types import WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from geopy.geocoders import Nominatim
from timezonefinder import TimezoneFinder
from kerykeion import AstrologicalSubject

# ================= НАСТРОЙКИ БЕРУТСЯ ИЗ ПЕРЕМЕННЫХ БОТХОСТА =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
PROXYAPI_KEY = os.getenv("PROXYAPI_KEY", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
AI_MODEL = os.getenv("AI_MODEL", "openai/gpt-4o-mini")
PORT = int(os.getenv("PORT", "3000"))
# ==========================================================================

client = OpenAI(api_key=PROXYAPI_KEY, base_url="https://api.vsegpt" + ".ru/v1")
geolocator = Nominatim(user_agent="astro_bot_webapp_v1")
tf = TimezoneFinder()

SIGNS_RU = {
    "Ari": "Овен", "Tau": "Телец", "Gem": "Близнецы", "Can": "Рак",
    "Leo": "Лев", "Vir": "Дева", "Lib": "Весы", "Sco": "Скорпион",
    "Sag": "Стрелец", "Cap": "Козерог", "Aqu": "Водолей", "Pis": "Рыбы"
}
SIGNS_IN_RU = {
    "Ari": "в Овне", "Tau": "в Тельце", "Gem": "в Близнецах", "Can": "в Раке",
    "Leo": "во Льве", "Vir": "в Деве", "Lib": "в Весах", "Sco": "в Скорпионе",
    "Sag": "в Стрельце", "Cap": "в Козероге", "Aqu": "в Водолее", "Pis": "в Рыбах"
}

BOOK_CHUNKS = []
if os.path.exists("books"):
    for fname in os.listdir("books"):
        if fname.endswith(".txt"):
            with open(os.path.join("books", fname), "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
                if "### " in text:
                    sections = [s.strip() for s in text.split("### ") if s.strip()]
                    BOOK_CHUNKS.extend(sections)
                else:
                    for i in range(0, len(text), 900):
                        BOOK_CHUNKS.append(text[i:i + 1100])

def find_book_hints(queries: list[str], top_k: int = 8) -> str:
    if not BOOK_CHUNKS:
        return "Опирайся на классические западные астрологические трактовки (Птолемей, Лилли, Вронский)."
    scored = []
    for chunk in BOOK_CHUNKS:
        chunk_low = chunk.lower()
        score = 0
        for q in queries:
            if q.lower() in chunk_low:
                score += 6
            else:
                words = set(re.findall(r"[а-яА-ЯёЁ]{4,}", q.lower()))
                score += sum(1 for w in words if w in chunk_low)
        if score > 0:
            scored.append((score, chunk))
    scored.sort(key=lambda x: x[0], reverse=True)
    best = [c for _, c in scored[:top_k]]
    return "\n---\n".join(best) if best else BOOK_CHUNKS[0][:1200]

conn = sqlite3.connect("stats.db", check_same_thread=False)
conn.execute("""
    CREATE TABLE IF NOT EXISTS logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER, mode TEXT, details TEXT, created_at TEXT
    )
""")
conn.execute("""
    CREATE TABLE IF NOT EXISTS cache (
        cache_key TEXT PRIMARY KEY,
        badge TEXT,
        response_text TEXT,
        created_at TEXT
    )
""")
conn.commit()
app = FastAPI()

class AstroReq(BaseModel):
    user_id: int = 0
    mode: str
    name: str
    birthdate: str = ""
    birthtime: str = ""
    unknown_time: bool = False
    city: str = ""
    zodiac: str = ""
    local_date: str = ""

def detect_zodiac(bdate: str) -> str:
    dt = datetime.strptime(bdate, "%Y-%m-%d")
    m, d = dt.month, dt.day
    table = [
        ((1, 20), "Козерог"), ((2, 19), "Водолей"), ((3, 21), "Рыбы"),
        ((4, 20), "Овен"), ((5, 21), "Телец"), ((6, 21), "Близнецы"),
        ((7, 23), "Рак"), ((8, 23), "Лев"), ((9, 23), "Дева"),
        ((10, 23), "Весы"), ((11, 22), "Скорпион"), ((12, 22), "Стрелец"),
        ((12, 32), "Козерог")
    ]
    for (month, day), sign in table:
        if (m, d) < (month, day):
            return sign
    return "Козерог"
def calculate_natal_chart(name: str, bdate: str, btime: str, unknown_time: bool, city: str):
    location = geolocator.geocode(city)
    if not location:
        raise ValueError(f"Не удалось найти город «{city}». Попробуйте указать ближайший крупный город.")
    lat, lon = location.latitude, location.longitude
    tz_str = tf.timezone_at(lng=lon, lat=lat) or "Europe/Moscow"
    dt = datetime.strptime(bdate, "%Y-%m-%d")
    hour, minute = (12, 0) if (unknown_time or not btime) else map(int, btime.split(":"))

    subject = AstrologicalSubject(
        name=name, year=dt.year, month=dt.month, day=dt.day,
        hour=hour, minute=minute, lng=lon, lat=lat, tz_str=tz_str,
        houses_system_identifier="P"
    )
    planets_info = [
        ("Солнце", subject.sun), ("Луна", subject.moon), ("Меркурий", subject.mercury),
        ("Венера", subject.venus), ("Марс", subject.mars),
        ("Юпитер", subject.jupiter), ("Сатурн", subject.saturn),
    ]
    summary_lines = []
    search_queries = ["АЛГОРИТМ РАЗБОРА НАТАЛЬНОЙ КАРТЫ"]

    if not unknown_time:
        asc_sign = SIGNS_RU.get(subject.first_house.sign, subject.first_house.sign)
        summary_lines.append(f"• Асцендент (1 дом): {asc_sign} ({round(subject.first_house.position, 1)}°)")
        search_queries.append(f"АСЦЕНДЕНТ {SIGNS_IN_RU.get(subject.first_house.sign, '').upper()}")

    for p_name, p_obj in planets_info:
        s_ru = SIGNS_RU.get(p_obj.sign, p_obj.sign)
        s_in_ru = SIGNS_IN_RU.get(p_obj.sign, p_obj.sign)
        house_num = p_obj.house.replace("_House", "") if getattr(p_obj, "house", None) else ""
        retro = " (ретроградный)" if getattr(p_obj, "retrograde", False) else ""
        if unknown_time:
            summary_lines.append(f"• {p_name}: {s_ru} ({round(p_obj.position, 1)}°){retro}")
        else:
            summary_lines.append(f"• {p_name}: {s_ru} ({round(p_obj.position, 1)}°), {house_num} дом{retro}")
            search_queries.append(f"{p_name.upper()} В {house_num} ДОМЕ")
        search_queries.append(f"{p_name.upper()} {s_in_ru.upper()}")
        search_queries.append(f"ДОСТОИНСТВА И СЛАБОСТИ {p_name.upper()}")

    return "\n".join(summary_lines), search_queries, f"{location.address} ({tz_str})"

@app.post("/api/astro")
async def process_astro(req: AstroReq):
    try:
        today_str = req.local_date.strip() if req.local_date.strip() else datetime.now().strftime("%d.%m.%Y")
        clean_name = req.name.strip().lower()

        if req.mode == "forecast":
            zodiac = req.zodiac if req.zodiac else detect_zodiac(req.birthdate)
            cache_key = f"forecast:{req.user_id}:{clean_name}:{zodiac}:{today_str}"
            
            cached = conn.execute("SELECT badge, response_text FROM cache WHERE cache_key = ?", (cache_key,)).fetchone()
            if cached:
                return {"badge": cached[0], "text": cached[1]}

            conn.execute("INSERT INTO logs (user_id, mode, details, created_at) VALUES (?, ?, ?, ?)",
                         (req.user_id, "forecast", zodiac, datetime.now().isoformat()))
            conn.commit()
            book_notes = find_book_hints([f"{zodiac} прогноз", f"{zodiac} характеристика"])
            prompt = f"""Составь персональный прогноз на сегодня ({today_str}).
Имя: {req.name}, Знак: {zodiac}, Дата рождения: {req.birthdate or 'не указана'}.
Опирайся на отрывки книг:\n{book_notes}\n
Требования: обратись по имени, разбей на блоки с эмодзи (Общий фон дня, Дела и финансы, Отношения, Совет звёзд), пиши тепло, без фатализма и БЕЗ символов ** или # (800–1100 символов)."""
            badge_text = f"✨ {zodiac} • Прогноз на {today_str}"
        else:
            clean_city = req.city.strip().lower()
            time_part = "unknown" if req.unknown_time else req.birthtime
            cache_key = f"natal:{clean_name}:{req.birthdate}:{time_part}:{clean_city}"

            cached = conn.execute("SELECT badge, response_text FROM cache WHERE cache_key = ?", (cache_key,)).fetchone()
            if cached:
                return {"badge": cached[0], "text": cached[1]}

            chart_text, search_queries, resolved_city = calculate_natal_chart(
                req.name, req.birthdate, req.birthtime, req.unknown_time, req.city
            )
            conn.execute("INSERT INTO logs (user_id, mode, details, created_at) VALUES (?, ?, ?, ?)",
                         (req.user_id, "natal", f"{req.birthdate} {req.city}", datetime.now().isoformat()))
            conn.commit()
            book_notes = find_book_hints(search_queries, top_k=8)

            if req.unknown_time:
                time_note = "Время рождения НЕИЗВЕСТНО (строгий анализ только космограммы без Асцендента и без сетки домов!)."
                step2_rule = "2) Ядро личности: разбор Солнца и Луны в знаках с оценкой их эссенциальных достоинств (обитель, экзальтация, изгнание, падение). Не упоминай Асцендент, его управителя и дома, так как время неизвестно."
            else:
                time_note = f"Время рождения: {req.birthtime}, место: {resolved_city}."
                step2_rule = "2) Ядро личности: разбор Асцендента и его управителя, а также Солнца и Луны (их знаки, дома и эссенциальные достоинства)."

            prompt = f"""Сделай разбор натальной карты по правилам западной классической астрологии.
Имя: {req.name}, Дата: {req.birthdate}. {time_note}
РАСЧЕТЫ:\n{chart_text}\n
КЛАССИЧЕСКИЕ КНИГИ:\n{book_notes}\n
ПОРЯДОК РАЗБОРА: 1) Стихии и кресты; {step2_rule} 3) Меркурий, Венера, Марс; 4) Юпитер, Сатурн; 5) 3 практических совета.
Пиши понятным живым языком, используй эмодзи для заголовков, но НЕ используй символы ** и # для разметки (2000–2800 символов)."""
            badge_text = f"🌌 Натальная карта • {req.name}"

        res = client.chat.completions.create(
            model=AI_MODEL,
            messages=[
                {"role": "system", "content": "Ты опытный астролог западной классической школы. Опираешься на точные расчеты и классические труды."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.65
        )
        answer_text = res.choices[0].message.content.replace("**", "").replace("### ", "").replace("## ", "")

        conn.execute("INSERT OR REPLACE INTO cache (cache_key, badge, response_text, created_at) VALUES (?, ?, ?, ?)",
                     (cache_key, badge_text, answer_text, datetime.now().isoformat()))
        conn.commit()

        return {"badge": badge_text, "text": answer_text}
    except Exception as e:
        return {"error": f"Ошибка при расчёте: {str(e)}"}

app.mount("/", StaticFiles(directory="static", html=True), name="static")
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🔮 Открыть Астро-помощник", web_app=WebAppInfo(url=WEBAPP_URL))
    ]])
    await message.answer("Нажмите кнопку ниже, чтобы открыть прогноз или натальную карту:", reply_markup=kb)

@dp.message(Command("stats"))
async def cmd_stats(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    total = conn.execute("SELECT COUNT(*) FROM logs").fetchone()[0]
    users = conn.execute("SELECT COUNT(DISTINCT user_id) FROM logs").fetchone()[0]
    forecasts = conn.execute("SELECT COUNT(*) FROM logs WHERE mode='forecast'").fetchone()[0]
    natals = conn.execute("SELECT COUNT(*) FROM logs WHERE mode='natal'").fetchone()[0]
    await message.answer(f"📊 Уникальных: {users} | Всего: {total} | Прогнозов: {forecasts} | Карт: {natals}")

async def main():
    asyncio.create_task(dp.start_polling(bot))
    config = uvicorn.Config(app, host="0.0.0.0", port=PORT, log_level="info")
    await uvicorn.Server(config).serve()

if __name__ == "__main__":
    asyncio.run(main())
