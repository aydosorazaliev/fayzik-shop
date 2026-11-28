#!/usr/bin/env python3
"""Fayzik: Telegram Business avto-javob boti.

Mijoz SIZNING SHAXSIY Telegramingizga yozganda, bot sizning nomingizdan avtomatik javob beradi.
Faqat standart kutubxona kerak (pip install shart emas).

Kerakli o'zgaruvchilar (Environment):
  AUTO_BOT_TOKEN  - @BotFather dagi YANGI bot tokeni (sayt buyurtma botidan ALOHIDA bo'lsin!)
  SITE_URL        - saytingiz manzili, masalan https://fayzik-shop.onrender.com   (ixtiyoriy)
"""
import os
import re
import json
import time
import urllib.request
import urllib.error

TOKEN = os.environ.get("AUTO_BOT_TOKEN", "").strip()
API = os.environ.get("TG_API", "https://api.telegram.org").rstrip("/")
SITE_URL = os.environ.get("SITE_URL", "").strip().rstrip("/")

OWNER_SILENCE = 6 * 3600   # siz o'zingiz yozsangiz, bot shu chatda 6 soat jim turadi
GREET_EVERY = 12 * 3600    # salomlashish bir mijozga 12 soatda bir marta
MIN_GAP = 3                # bir chatga ketma-ket javoblar orasida kamida 3 soniya

# ---------------------------------------------------------------------------
# MATNLAR: shu yerni o'zingizga moslab o'zgartiring. {site} avtomatik saytga almashadi.
# ---------------------------------------------------------------------------
TEXT = {
    "uz": {
        "greet": ("Assalomu alaykum! 👋 Fayzik FF Shop.\n"
                  "Xabaringiz qabul qilindi, imkon bo'lishi bilan o'zim javob beraman.\n\n"
                  "Tezroq ma'lumot uchun yozing: narx, to'lov yoki akkaunt."),
        "price": ("💰 Narxlar saytda: {site}\n"
                  "Qaysi akkaunt qiziqtirganini yozing, admin aniq narxni tasdiqlaydi."),
        "pay": ("💳 To'lov va akkauntni topshirish tartibi buyurtmadan keyin admin bilan kelishiladi.\n"
                "Avval saytdan akkauntni tanlang: {site}"),
        "catalog": ("🎮 Barcha akkauntlar rasmlari bilan saytda: {site}\n"
                    "Yoqqan akkauntingiz nomini yozing, admin batafsil aytadi."),
    },
    "ru": {
        "greet": ("Здравствуйте! 👋 Fayzik FF Shop.\n"
                  "Ваше сообщение получено, отвечу, как только смогу.\n\n"
                  "Для быстрой информации напишите: цена, оплата или аккаунт."),
        "price": ("💰 Цены на сайте: {site}\n"
                  "Напишите, какой аккаунт интересует, админ подтвердит точную цену."),
        "pay": ("💳 Оплата и передача аккаунта согласуются с админом после заказа.\n"
                "Сначала выберите аккаунт на сайте: {site}"),
        "catalog": ("🎮 Все аккаунты с фото на сайте: {site}\n"
                    "Напишите название понравившегося аккаунта, админ расскажет подробнее."),
    },
}

# Kalit so'zlar (kichik harfda). Birinchi mos kelgani ishlaydi. Yangisini qo'shsangiz bo'ladi.
RULES = [
    (r"narx|qancha|necha pul|nech[ao]?\s*pul|price|цен|сколько|стоит|стоимост", "price"),
    (r"to.?lov|pul o.?tkaz|karta|payme|click|оплат|карт", "pay"),
    (r"akk(aunt|\b)|account|katalog|bor\s?mi|аккаунт|каталог|наличи", "catalog"),
    (r"salom|assalom|hello|\bhi\b|qalay|привет|здравств|добрый", "greet"),
]

# ---------------------------------------------------------------------------
_conns = {}     # business_connection_id -> sizning (egasi) Telegram ID
_silent = {}    # chat_id -> oxirgi marta siz yozgan vaqt
_greeted = {}   # chat_id -> oxirgi salomlashish vaqti
_last = {}      # chat_id -> oxirgi bot javobi vaqti


def api(method, params=None, timeout=65):
    req = urllib.request.Request(
        f"{API}/bot{TOKEN}/{method}", data=json.dumps(params or {}).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def lang_of(text):
    return "ru" if re.search(r"[а-яё]", text.lower()) else "uz"


def pick_reply(text, chat_id, now):
    """Qaysi javob yuborilishini aniqlaydi (yoki None)."""
    low = text.lower()
    lang = lang_of(low)
    key = None
    for pattern, k in RULES:
        if re.search(pattern, low):
            key = k
            break
    if key is None:
        key = "greet"   # tushunarsiz xabar bo'lsa, faqat salomlashish
    if key == "greet":
        if now - _greeted.get(chat_id, 0) < GREET_EVERY:
            return None
        _greeted[chat_id] = now
    return TEXT[lang][key].replace("{site}", SITE_URL or "(sayt manzili hali yozilmagan)")


def owner_id(conn_id):
    if conn_id not in _conns:
        try:
            res = api("getBusinessConnection", {"business_connection_id": conn_id}, timeout=15)
            _conns[conn_id] = res["result"]["user"]["id"]
        except Exception as exc:  # noqa: BLE001
            print("Ulanish ma'lumotini olib bo'lmadi:", exc)
            return None
    return _conns[conn_id]


def handle(update, now=None):
    now = now or time.time()
    bc = update.get("business_connection")
    if bc:
        if bc.get("is_enabled", True):
            _conns[bc["id"]] = bc["user"]["id"]
        else:
            _conns.pop(bc["id"], None)
        return
    msg = update.get("business_message")
    if not msg:
        return
    conn_id = msg.get("business_connection_id")
    chat_id = msg["chat"]["id"]
    sender = msg.get("from") or {}
    if not conn_id or sender.get("is_bot"):
        return
    me = owner_id(conn_id)
    if me is None:
        return
    if sender.get("id") == me:               # siz o'zingiz yozdingiz: bot jim turadi
        _silent[chat_id] = now
        return
    if now - _silent.get(chat_id, 0) < OWNER_SILENCE:
        return
    if now - _last.get(chat_id, 0) < MIN_GAP:
        return
    text = msg.get("text") or msg.get("caption") or ""
    reply = pick_reply(text, chat_id, now)
    if not reply:
        return
    _last[chat_id] = now
    try:
        api("sendMessage", {"chat_id": chat_id, "text": reply, "business_connection_id": conn_id,
                            "disable_web_page_preview": True}, timeout=20)
    except Exception as exc:  # noqa: BLE001
        print("Javob yuborilmadi:", exc)
    if len(_last) > 5000:
        _last.clear(); _silent.clear(); _greeted.clear()


def run():
    if not TOKEN:
        print("AUTO_BOT_TOKEN o'rnatilmagan. Bot ishga tushmadi.")
        return
    print("Avto-javob boti ishga tushdi.")
    offset = 0
    while True:
        try:
            res = api("getUpdates", {"offset": offset, "timeout": 50,
                                     "allowed_updates": ["business_connection", "business_message"]})
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    handle(upd)
                except Exception as exc:  # noqa: BLE001
                    print("Xabarni qayta ishlashda xato:", exc)
        except urllib.error.HTTPError as exc:
            print("Telegram xatosi:", exc.code)
            time.sleep(15 if exc.code in (401, 404) else 5)
        except Exception as exc:  # noqa: BLE001
            print("Aloqa xatosi:", exc)
            time.sleep(5)


if __name__ == "__main__":
    run()
