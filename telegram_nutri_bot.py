"""
Telegram-бот «AI-диетолог»: принимает список блюд (натуральным языком),
парсит их при помощи YandexGPT (через IAM/Bearer), суммирует нутриенты из локальной
таблицы и возвращает рекомендации (только из разрешённых продуктов).

Как запустить:
1) Создай .venv и установи зависимости:
   pip install -r requirements.txt
   (нужны: aiogram, requests, pandas, pydantic, PyJWT[crypto], cryptography, python-dotenv)
2) Подготовь .env рядом со скриптом (пример ниже) и файл nutrients_per100g.csv.
3) Запусти:  python telegram_nutri_bot.py

Пример .env:
TELEGRAM_BOT_TOKEN=1234567890:AA...   # токен из @BotFather
YANDEX_FOLDER_ID=b1gmmu49u3adb4jq67k8 # ID каталога в Yandex Cloud
service_account_id=aje4kjf490l88caearoa
key_id=ajegju5mrnqmerul12l2
private_key=-----BEGIN PRIVATE KEY-----\n....\n-----END PRIVATE KEY-----\n

Формат CSV (минимум колонок; остальные можно добавить позже — см. NUTRIENT_FIELDS ниже):
name,proteins_g,fats_g,carbs_g,kcal,fiber_g,omega3_g,iron_mg,magnesium_mg,calcium_mg,potassium_mg,phosphorus_mg,zinc_mg,selenium_mcg,vitA_mcg,vitB1_mg,vitB2_mg,vitB3_mg,vitB5_mg,vitB6_mg,vitB7_mcg,vitB9_mcg,vitB12_mcg,vitC_mg,vitD_mcg,vitE_mg,vitK_mcg,trp_mg,lys_mg,met_mg,phe_mg,thr_mg,val_mg,leu_mg,ile_mg,his_mg
"""
from __future__ import annotations

import json
import os
import re
import time
import math
import logging
from typing import Dict, List

import jwt
import pandas as pd
import requests
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message
from aiogram.client.session.aiohttp import AiohttpSession
from dotenv import load_dotenv
from pydantic import BaseModel, Field

# ---------------------------------
# Логи
# ---------------------------------
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("nutri_bot")

# ---------------------------------
# Env
# ---------------------------------
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip().strip('"').strip("'")
YANDEX_FOLDER_ID = os.getenv("YANDEX_FOLDER_ID", "").strip()
SERVICE_ACCOUNT_ID = os.getenv("service_account_id", "").strip()
KEY_ID = os.getenv("key_id", "").strip()
PRIVATE_KEY = (os.getenv("private_key", "") or "").replace("\\n", "\n")

if not TELEGRAM_BOT_TOKEN:
    raise SystemExit("TELEGRAM_BOT_TOKEN не задан в окружении/.env")
if not YANDEX_FOLDER_ID:
    raise SystemExit("YANDEX_FOLDER_ID не задан в окружении/.env")
if not (SERVICE_ACCOUNT_ID and KEY_ID and PRIVATE_KEY):
    log.warning("service_account_id/key_id/private_key не заданы — вызовы к YandexGPT не сработают")

# ---------------------------------
# Константы
# ---------------------------------
NUTRIENTS_CSV_PATH = os.getenv("NUTRIENTS_CSV_PATH", "nutrients_per100g.csv")
YANDEX_COMPLETIONS_URL = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"
YANDEX_MODEL_URI = os.getenv("YANDEX_MODEL_URI", "gpt://{folder_id}/yandexgpt/latest")

# Разрешённые продукты (сокращённый список — расширяйте под себя)
ALLOWED_PRODUCTS: List[str] = [
    # Молочка
    "Молоко 3.2%", "Молоко 2.5%", "Молоко коровье 2% жирности", "Молоко цельное коровье 3.7% жирности",
    "Кефир", "Ряженка", "Сливки 10%", "Сливки 20%", "Сливки 25%", "Сливки 35%",
    "Творог обезжиренный", "Творог 2%", "Творог 4%", "Творог 5%", "Творог 9%", "Творог 11%", "Творог 18%",
    "Сметана обезжиренная", "Сметана 10%", "Сметана 15%", "Сметана 25%", "Сметана 30%",
    "Сыр плавленый", "Сыр плавленый Российский", "Сыр Российский 50%", "Сыр Голландский 45%",
    "Сыр Гауда", "Сыр Пармезан", "Сыр Моцарелла", "Сыр Чеддер 50%", "Сыр Швейцарский 50%",
    "Сыр Рокфор 50%", "Сыр Фета", "Сыр Сулугуни", "Сыр Адыгейский", "Сыр Эдам", "Сыр Бри", "Сыр Тильзитер",
    "Сыр Рикотта", "Сыр Нёшатель", "Сыр Филадельфия",
    "Молоко сухое", "Сливочное масло",
    "Йогурт 1.5%", "Йогурт 3.2%",

    # Овощи
    "Огурцы", "Помидоры", "Морковь", "Картофель", "Капуста брокколи", "Шпинат (зелень)",
    "Капуста белокочанная", "Капуста цветная", "Кабачки", "Свекла", "Перец сладкий", "Укроп (зелень)",

    # Фрукты/ягоды
    "Бананы", "Яблоки", "Апельсин", "Груша", "Черника", "Киви", "Грейпфрут",

    # Орехи/семена
    "Миндаль", "Грецкий орех", "Фундук", "Фисташки", "Кешью", "Кедровый орех", "Арахис",
    "Семена льна", "Семена чиа", "Семена подсолнечника (семечки)", "Кунжут",

    # Бобовые (готовые)
    "Чечевица (готовая)", "Нут (готовый)", "Фасоль (готовая)", "Горох (готовый)",

    # Крупы/зерновые
    "Гречка (готовая)", "Гречка (сырая)", "Рис белый (готовый)", "Рис белый (сырой)", "Овсяная крупа",
    "Хлопья овсяные Геркулес",

    # Масла
    "Оливковое масло", "Льняное масло", "Тыквенное масло", "Рапсовое масло", "Кедровое масло",
]

# Какие поля суммируем
NUTRIENT_FIELDS = [
    "proteins_g","fats_g","carbs_g","kcal","fiber_g","omega3_g","iron_mg","magnesium_mg","calcium_mg",
    "potassium_mg","phosphorus_mg","zinc_mg","selenium_mcg","vitA_mcg","vitB1_mg","vitB2_mg","vitB3_mg",
    "vitB5_mg","vitB6_mg","vitB7_mcg","vitB9_mcg","vitB12_mcg","vitC_mg","vitD_mcg","vitE_mg","vitK_mcg",
    "trp_mg","lys_mg","met_mg","phe_mg","thr_mg","val_mg","leu_mg","ile_mg","his_mg",
]

# -----------------------------
# Pydantic-модели
# -----------------------------
class ParsedItem(BaseModel):
    name: str
    mass_g: float = Field(ge=0)

class ParsedPayload(BaseModel):
    items: List[ParsedItem]
    notes: List[str] = []

# -----------------------------
# Промпты (ужесточены)
# -----------------------------
SYSTEM_PARSE = (
    "Ты — диетолог, нутрициолог и повар.\n"
    "1) Разбери входной список блюд на позиции с массой в граммах.\n"
    "2) Для каждой позиции верни каноническое имя ТОЛЬКО из списка ALLOWED_PRODUCTS.\n"
    "3) Если порция указана не в граммах — рассчитай граммы:\n"
    "   • 1 шт: банан 120, яблоко 180, апельсин 160, киви 75, яйцо 50, йогурт порция 200 г.\n"
    "   • Объем: 1 стакан=240 мл; 1 ст.л.=14 г (масло) / 15 г (сыпучее); 1 ч.л.=5 г.\n"
    "   • Жидкая молочка (молоко/кефир/йогурт): мл≈г (плотность ≈1).\n"
    "4) Ответь ТОЛЬКО JSON по схеме: "
    "{\"items\":[{\"name\":str,\"mass_g\":float},...],\"notes\":[str,...]}.\n"
    "   НЕ используй null/None/пустые строки; не добавляй текст вне JSON, без ```.\n"
)

SYSTEM_ADVICE = (
    "Ты — диетолог. Используй ТОЛЬКО разрешённые продукты.\n"
    "На вход ты получаешь JSON с итогами по нутриентам (totals) и список ALLOWED_PRODUCTS.\n"
    "Найди дефициты/избытки и верни 3–6 кратких рекомендаций (пищевые правки и/или простые блюда)\n"
    "строго из разрешённых продуктов. Избегай БАДов. Формат ответа — маркированный список."
)

# ---------------------------------
# IAM → Bearer для YandexGPT
# ---------------------------------
def get_iam_token() -> str:
    if not (SERVICE_ACCOUNT_ID and KEY_ID and PRIVATE_KEY):
        raise RuntimeError("service_account_id/key_id/private_key не заданы")
    now = int(time.time())
    payload = {
        "aud": "https://iam.api.cloud.yandex.net/iam/v1/tokens",
        "iss": SERVICE_ACCOUNT_ID,
        "iat": now,
        "exp": now + 360,
    }
    encoded = jwt.encode(payload, PRIVATE_KEY, algorithm="PS256", headers={"kid": KEY_ID})
    r = requests.post(
        "https://iam.api.cloud.yandex.net/iam/v1/tokens",
        headers={"Content-Type": "application/json"},
        json={"jwt": encoded},
        timeout=30,
    )
    r.raise_for_status()
    data = r.json()
    if "iamToken" not in data:
        raise RuntimeError(f"IAM error: {data}")
    return data["iamToken"]

def yandex_gpt(messages: List[Dict[str, str]], temperature: float = 0.2, max_tokens: int = 1200) -> str:
    """Вызов YandexGPT через Bearer (IAM-токен). Возвращает текст первого варианта."""
    iam_token = get_iam_token()
    model_uri = YANDEX_MODEL_URI.format(folder_id=YANDEX_FOLDER_ID)
    payload = {
        "modelUri": model_uri,
        "completionOptions": {
            "stream": False,
            "temperature": float(temperature),
            "maxTokens": int(max_tokens),
        },
        "messages": messages,
    }
    headers = {
        "Authorization": f"Bearer {iam_token}",
        "Content-Type": "application/json",
        "x-folder-id": YANDEX_FOLDER_ID,
    }
    resp = requests.post(YANDEX_COMPLETIONS_URL, headers=headers, json=payload, timeout=60)
    try:
        resp.raise_for_status()
    except requests.HTTPError:
        log.error("YandexGPT %s: %s", resp.status_code, resp.text)
        raise
    data = resp.json()
    try:
        return data["result"]["alternatives"][0]["message"]["text"].strip()
    except Exception:
        raise RuntimeError(f"Непредвиденный ответ YandexGPT: {data}")

# ---------------------------------
# Хелперы: JSON-извлечение и санитизация
# ---------------------------------
def extract_json_from_text(text: str) -> dict:
    """
    Делает ответ модели пригодным для json.loads():
    - срезает код-блоки ``` / ```json
    - пытается распарсить весь текст
    - если не получилось, берёт первый блок {...}
    """
    if not text or not text.strip():
        raise ValueError("Пустой ответ от модели")

    t = text.strip()

    # срежем код-блоки
    if t.startswith("```"):
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.IGNORECASE | re.DOTALL).strip()

    # попытка 1: целиком
    try:
        return json.loads(t)
    except Exception:
        pass

    # попытка 2: первый блок { ... }
    start = t.find("{")
    end = t.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = t[start:end + 1]
        try:
            return json.loads(candidate)
        except Exception:
            pass

    # попытка 3: regex на самый длинный блок
    m = re.search(r"\{[\s\S]*\}", t)
    if m:
        return json.loads(m.group(0))

    snippet = t[:400].replace("\n", "\\n")
    raise ValueError(f"LLM вернул невалидный JSON (фрагмент): {snippet}")

# «массы по умолчанию» для 1 шт, если модель дала null/пусто
PIECE_WEIGHTS = {
    "Бананы": 120.0,
    "Яблоки": 180.0,
    "Апельсин": 160.0,
    "Киви": 75.0,
    "Йогурт 1.5%": 200.0,
    "Йогурт 3.2%": 200.0,
    # "Яйцо куриное": 50.0,  # добавьте, если продукт есть в ALLOWED_PRODUCTS
}

def _to_float(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        try:
            v = float(x)
            if math.isnan(v):
                return None
            return v
        except Exception:
            return None
    try:
        s = str(x).replace(",", ".").strip().lower()
        num = "".join(ch for ch in s if (ch.isdigit() or ch == ".")) or ""
        return float(num) if num else None
    except Exception:
        return None

def sanitize_items(parsed_json: dict) -> dict:
    items = parsed_json.get("items", [])
    notes = parsed_json.get("notes", [])
    if not isinstance(notes, list):
        notes = [str(notes)]

    sanitized = []
    dropped = []
    for it in items:
        name = (it.get("name") or "").strip()
        mass = _to_float(it.get("mass_g"))
        if mass is None or mass <= 0:
            default_mass = PIECE_WEIGHTS.get(name)
            if default_mass:
                mass = float(default_mass)
                notes.append(f"Масса для '{name}' не была числом — подставлено по умолчанию {mass} г.")
        if name and mass and mass > 0:
            sanitized.append({"name": name, "mass_g": mass})
        else:
            dropped.append(name or "<без имени>")
    if dropped:
        notes.append("Пропущены позиции без валидной массы: " + ", ".join(dropped))
    return {"items": sanitized, "notes": notes}

# ---------------------------------
# Утилиты подсчёта
# ---------------------------------
def load_table(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    if "name" not in df.columns:
        raise ValueError("В CSV нет колонки 'name'")
    for col in NUTRIENT_FIELDS:
        if col not in df.columns:
            df[col] = 0.0
    return df.set_index("name")

def sum_totals(parsed: ParsedPayload, table: pd.DataFrame) -> Dict[str, float]:
    totals = {k: 0.0 for k in NUTRIENT_FIELDS}
    for it in parsed.items:
        if it.name not in table.index:
            continue
        k = float(it.mass_g) / 100.0
        row = table.loc[it.name]
        for col in NUTRIENT_FIELDS:
            totals[col] += float(row[col]) * k
    return {k: round(v, 2) for k, v in totals.items()}

# ---------------------------------
# Aiogram
# ---------------------------------
dp = Dispatcher()

@dp.message(CommandStart())
async def start(m: Message):
    await m.answer(
        "Привет! Я AI-диетолог. Пришли список блюд за день (с порциями), а я дам рекомендации.\n\n"
        "Пример:\n"
        "Завтрак: творог 5% 200 г, банан 1 шт\n"
        "Обед: гречка 250 г, кефир 250 мл, салат из огурцов 150 г и помидоров 150 г с оливковым маслом 1 ст.л.\n"
        "Перекус: йогурт 3,2% 200 г, миндаль 20 г\n"
        "Ужин: яблоко 1 шт"
    )

@dp.message(Command("help"))
async def help_cmd(m: Message):
    await m.answer("Пришлите одним сообщением ваш дневной рацион с примерными граммовками. Я верну рекомендации.")

def build_parse_messages(user_text: str) -> List[Dict[str, str]]:
    allowed_str = ", ".join(ALLOWED_PRODUCTS)
    return [
        {"role": "system", "text": SYSTEM_PARSE},
        {"role": "user", "text": f"ALLOWED_PRODUCTS: {allowed_str}"},
        {"role": "user", "text": f"[Список блюд]:\n{user_text}"},
    ]

def build_advice_messages(totals: Dict[str, float]) -> List[Dict[str, str]]:
    allowed_str = ", ".join(ALLOWED_PRODUCTS)
    return [
        {"role": "system", "text": SYSTEM_ADVICE},
        {"role": "user", "text": f"ALLOWED_PRODUCTS: {allowed_str}"},
        {"role": "user", "text": "totals:" + json.dumps(totals, ensure_ascii=False)},
    ]

@dp.message(F.text)
async def handle_menu(m: Message):
    user_text = (m.text or "").strip()
    if not user_text:
        await m.answer("Пришлите текст с меню.")
        return

    # 1) Парсинг меню через YandexGPT → JSON
    try:
        parse_text = yandex_gpt(build_parse_messages(user_text), temperature=0.1, max_tokens=1200)
        parsed_json = extract_json_from_text(parse_text)
        parsed_json = sanitize_items(parsed_json)           # <= санитизация mass_g
        parsed = ParsedPayload(**parsed_json)               # pydantic-валидация
    except Exception as e:
        await m.answer(f"Не удалось разобрать меню: {e}")
        return

    # 2) Подсчёт нутриентов
    try:
        table = load_table(NUTRIENTS_CSV_PATH)
        totals = sum_totals(parsed, table)
    except Exception as e:
        await m.answer(f"Ошибка при расчёте нутриентов: {e}")
        return

    # 3) Рекомендации через YandexGPT
    try:
        advice_text = yandex_gpt(build_advice_messages(totals), temperature=0.2, max_tokens=500)
    except Exception as e:
        await m.answer(f"Не удалось сгенерировать рекомендации: {e}")
        return

    notes_str = ("\n\nПримечания:\n" + "\n".join(f"• {n}" for n in parsed.notes)) if parsed.notes else ""
    await m.answer("Ваши рекомендации:\n" + advice_text + notes_str)

# ---------------------------------
# main
# ---------------------------------
import asyncio

async def main():
    # создаём HTTP-сессию для бота с числовым таймаутом (важно для aiogram 3.x)
    session = AiohttpSession(timeout=60)  # секунд
    bot = Bot(TELEGRAM_BOT_TOKEN, session=session)

    # self-test
    me = await bot.get_me()
    log.info("Bot OK: id=%s username=@%s", me.id, me.username)

    # запуск long-polling
    await dp.start_polling(bot, polling_timeout=60)

if __name__ == "__main__":
    asyncio.run(main())
