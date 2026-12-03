#!/usr/bin/env python3
"""Fayzik FF Shop: sahifani beradi, akkauntlarni Supabase'da saqlaydi (v2)."""
import os, re, json, hmac, hashlib, time, threading, base64, secrets
import urllib.request, urllib.error
from urllib.parse import parse_qsl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(os.environ.get("DATA_DIR", BASE), "products.json")
PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
SECRET = hashlib.sha256(("fz|" + PASSWORD).encode()).digest()
LOCK = threading.Lock()
GROUPS = {"cheap", "mid", "premium"}
TOKEN_TTL = 12 * 3600
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID", "").strip()
SITE_URL = os.environ.get("SITE_URL", "").strip().rstrip("/")   # xabardagi "Saytda ko'rish" tugmasi uchun
NOTIFY_NEW = os.environ.get("NOTIFY_NEW", "1") != "0"           # 0 qilsangiz yangi akkaunt xabari o'chadi
TG_API = os.environ.get("TG_API", "https://api.telegram.org").rstrip("/")
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
if SUPABASE_URL.endswith("/rest/v1"):
    SUPABASE_URL = SUPABASE_URL[:-8]
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
USE_DB = bool(SUPABASE_URL and SUPABASE_KEY)
# Supabase yo'q paytda faylga yozishga FAQAT shu yoqilsa ruxsat (Render'da fayl o'chib ketadi!)
ALLOW_FILE = os.environ.get("ALLOW_FILE_STORAGE", "") == "1"
LOGO_NAMES = ("logo.png", "logo.jpg", "logo.jpeg", "logo.webp", "logo.svg")
LOGO_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
              "webp": "image/webp", "svg": "image/svg+xml"}

_hits = {}
STORAGE_BUCKET = os.environ.get("STORAGE_BUCKET", "images")
IMG_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
MAX_IMGS = 20


def too_many(key, limit, window):
    """Oddiy tezlik cheklovi: window soniyada limit martadan ko'p bo'lmasin."""
    now = time.time()
    with LOCK:
        arr = [t for t in _hits.get(key, []) if now - t < window]
        if len(arr) >= limit:
            _hits[key] = arr
            return True
        arr.append(now)
        _hits[key] = arr
        if len(_hits) > 5000:
            _hits.clear()
    return False


def sb(method, path, body=None, prefer=None):
    headers = {"apikey": SUPABASE_KEY, "Authorization": "Bearer " + SUPABASE_KEY,
               "Content-Type": "application/json"}
    if prefer:
        headers["Prefer"] = prefer
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(SUPABASE_URL + "/rest/v1/" + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode("utf-8")
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")[:300]
        if exc.code in (401, 403):
            raise RuntimeError("Supabase kaliti noto'g'ri (service_role kerak): " + detail) from exc
        raise RuntimeError(f"Supabase xato {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("Supabase bilan aloqa yo'q (loyiha pauzada bo'lishi mumkin)") from exc


def to_row(p):
    r = dict(p)
    r["grp"] = r.pop("group", "cheap")
    return r


def from_row(r):
    p = {k: v for k, v in r.items() if k not in ("grp", "updated_at")}
    p["group"] = r.get("grp", "cheap")
    return p


def verify_telegram_init_data(init_data):
    if not init_data or not BOT_TOKEN:
        return None
    try:
        fields = dict(parse_qsl(init_data, keep_blank_values=True))
        received = fields.pop("hash", "")
        if not received:
            return None
        check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
        key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, received):
            return None
        auth_date = int(fields.get("auth_date", "0"))
        if auth_date <= 0 or time.time() - auth_date > 86400:
            return None
        user = json.loads(fields.get("user", "{}"))
        return user if isinstance(user, dict) else None
    except (ValueError, TypeError):
        return None


def telegram_send_message(text, reply_markup=None):
    """Buyurtmani ADMIN_CHAT_ID (sizning shaxsiy Telegram ID'ingiz) ga yuboradi."""
    if not BOT_TOKEN or not ADMIN_CHAT_ID:
        raise RuntimeError("BOT_TOKEN va ADMIN_CHAT_ID sozlanmagan.")
    params = {"chat_id": ADMIN_CHAT_ID, "text": text[:4000], "disable_web_page_preview": True}
    if reply_markup:
        params["reply_markup"] = reply_markup
    try:
        res = tg("sendMessage", params)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise RuntimeError("Telegram bilan aloqa yo'q.") from exc
    if not res.get("ok") and reply_markup:
        # tugma (masalan tg://user havolasi) rad etilsa, xabarni tugmasiz qayta yuboramiz
        params.pop("reply_markup", None)
        res = tg("sendMessage", params)
    if not res.get("ok"):
        print("Buyurtma xabari yuborilmadi:", res.get("error_code"), res.get("description"))
        raise RuntimeError("Telegram xabarni qabul qilmadi. ADMIN_CHAT_ID to'g'ri raqam ekanini va botda /start bosilganini tekshiring.")


DEFAULTS = [
    {"id": 1, "emoji": "🎮", "group": "cheap", "price": 150000, "level": 72, "skins": 12, "sold": False, "img": "",
     "name_uz": "12 ta skin, pochta almashadi", "name_ru": "12 скинов, почта меняется",
     "desc_uz": "Evolyutsion quroll bor. Akkaunt toza, ban bo‘lmagan.", "desc_ru": "Есть эво-оружие. Аккаунт чистый, без банов."},
    {"id": 2, "emoji": "👑", "group": "cheap", "price": 180000, "level": 65, "skins": 7, "sold": False, "img": "",
     "name_uz": "Elite Pass, eski bundle’lar", "name_ru": "Elite Pass, старые бандлы",
     "desc_uz": "Eski mavsum bundle’lari. Bog‘langan platforma va topshirish tartibini admin bilan aniqlashtiring.",
     "desc_ru": "Бандлы прошлых сезонов. Привязанную платформу и порядок передачи уточняйте у админа."},
    {"id": 3, "emoji": "🔫", "group": "mid", "price": 320000, "level": 80, "skins": 21, "sold": False, "img": "",
     "name_uz": "M1887 skin va 3 ta pet", "name_ru": "Скин M1887 и 3 питомца",
     "desc_uz": "M1887 skin va 3 ta pet mavjud.", "desc_ru": "Есть скин M1887 и 3 питомца."},
    {"id": 4, "emoji": "🏆", "group": "mid", "price": 560000, "level": 77, "skins": 30, "sold": False, "img": "",
     "name_uz": "Grandmaster reyting", "name_ru": "Рейтинг Грандмастер",
     "desc_uz": "Grandmaster reyting, 30 ta skin.", "desc_ru": "Рейтинг Грандмастер, 30 скинов."},
    {"id": 5, "emoji": "💎", "group": "premium", "price": 1250000, "level": 85, "skins": 44, "sold": False, "img": "",
     "name_uz": "Birinchi mavsum yutuqlari", "name_ru": "Достижения первого сезона",
     "desc_uz": "Birinchi mavsum yutuqlari va noyob kiyimlar.", "desc_ru": "Достижения первого сезона и редкая одежда."},
    {"id": 6, "emoji": "⚡", "group": "premium", "price": 3500000, "level": 88, "skins": 75, "sold": False, "img": "",
     "name_uz": "Mythic kiyim to‘plami", "name_ru": "Коллекция одежды Mythic",
     "desc_uz": "Mythic kiyim to‘plami.", "desc_ru": "Коллекция одежды Mythic."},
]


def num(v, lo=0, hi=10**10):
    try:
        return max(lo, min(hi, int(float(v))))
    except (TypeError, ValueError):
        return lo


def txt(v, n):
    return str(v or "").strip()[:n]


def clean(items):
    """Ma'lumotni tozalaydi. Mavjud ID lar o'zgarmaydi, yangilariga bo'sh ID beriladi."""
    items = [it for it in items[:200] if isinstance(it, dict)]
    used = set()
    for it in items:
        pid = num(it.get("id"), 0, 10**9)
        if pid and pid not in used:
            used.add(pid)
        else:
            it["id"] = 0
    nxt = max(used | {0}) + 1
    out = []
    for it in items:
        pid = it["id"] or nxt
        if not it["id"]:
            nxt += 1
        parts = []
        for u in re.split(r"\s+|,(?=https://)", txt(it.get("img"), 2_000_000)):
            ok_url = u.startswith("https://") and len(u) <= 600
            ok_data = len(u) <= 1_500_000 and re.match(r"data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$", u)
            if (ok_url or ok_data) and u not in parts:
                parts.append(u)
        img = " ".join(parts[:MAX_IMGS])
        name_uz, name_ru = txt(it.get("name_uz"), 120), txt(it.get("name_ru"), 120)
        if not (name_uz or name_ru):
            continue
        out.append({
            "id": pid, "emoji": txt(it.get("emoji"), 8) or "🎮",
            "group": it.get("group") if it.get("group") in GROUPS else "cheap",
            "price": num(it.get("price")), "level": num(it.get("level"), 0, 999),
            "skins": num(it.get("skins"), 0, 9999), "sold": bool(it.get("sold")), "img": img,
            "name_uz": name_uz or name_ru, "name_ru": name_ru or name_uz,
            "desc_uz": txt(it.get("desc_uz"), 1000), "desc_ru": txt(it.get("desc_ru"), 1000),
        })
    return out


def load():
    if USE_DB:
        rows = sb("GET", "products?select=*&order=id.asc")
        return [from_row(r) for r in rows or []]
    with LOCK:
        try:
            with open(DATA_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return DEFAULTS


def save(items):
    if USE_DB:
        with LOCK:
            if items:
                sb("POST", "products?on_conflict=id", [to_row(i) for i in items],
                   prefer="resolution=merge-duplicates,return=minimal")
                ids = ",".join(str(i["id"]) for i in items)
                sb("DELETE", f"products?id=not.in.({ids})", prefer="return=minimal")
            else:
                sb("DELETE", "products?id=gte.0", prefer="return=minimal")
        return
    if not ALLOW_FILE:
        raise RuntimeError("Baza ulanmagan! Render Environment'da SUPABASE_URL va SUPABASE_SERVICE_KEY ni tekshiring. O'zgarish SAQLANMADI.")
    with LOCK:
        os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
        tmp = DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, DATA_FILE)


def save_order(name, username, customer_id, lines, total):
    if not USE_DB:
        return
    try:
        sb("POST", "orders", {"customer_name": name, "username": username, "telegram_id": customer_id,
                              "items": lines, "total": total}, prefer="return=minimal")
    except RuntimeError as exc:
        print("Buyurtmani saqlab bo'lmadi:", exc)


def storage_upload(raw, ctype):
    """Rasmni Supabase Storage'ga yuklaydi va ochiq havolasini qaytaradi."""
    name = f"{int(time.time() * 1000)}-{secrets.token_hex(4)}.{IMG_EXT[ctype]}"
    req = urllib.request.Request(
        f"{SUPABASE_URL}/storage/v1/object/{STORAGE_BUCKET}/{name}", data=raw, method="POST",
        headers={"apikey": SUPABASE_KEY, "Authorization": "Bearer " + SUPABASE_KEY, "Content-Type": ctype})
    try:
        urllib.request.urlopen(req, timeout=30).read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Rasm saqlanmadi ({exc.code}). Supabase Storage'da '{STORAGE_BUCKET}' (Public) bucket borligini tekshiring.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError("Supabase Storage bilan aloqa yo'q") from exc
    return f"{SUPABASE_URL}/storage/v1/object/public/{STORAGE_BUCKET}/{name}"


def img_urls(items):
    """Akkauntlar ro'yxatidagi barcha rasm havolalari."""
    out = set()
    for it in items or []:
        if isinstance(it, dict):
            out.update(str(it.get("img") or "").split())
    return out


def cleanup_images(candidates):
    """Saytdan olib tashlangan rasmlarni Supabase Storage'dan ham o'chiradi.
    Faqat bizning bucket'dagi va endi hech qayerda (akkaunt yoki isbotda) ishlatilmaydigan rasmlar o'chadi.
    Xato bo'lsa ham asosiy saqlashga xalaqit bermaydi, alohida oqimda ishlaydi."""
    candidates = {u for u in (candidates or set()) if isinstance(u, str)}
    if not USE_DB or not candidates:
        return

    def run():
        try:
            prefix = f"{SUPABASE_URL}/storage/v1/object/public/{STORAGE_BUCKET}/"
            todo = [u for u in candidates if u.startswith(prefix)]
            if not todo:
                return
            used = img_urls(load())
            try:
                used |= {r.get("url") for r in (sb("GET", "proofs?select=url") or []) if r.get("url")}
            except RuntimeError:
                return  # isbot ro'yxatini bilib bo'lmasa, xavfsizlik uchun hech narsa o'chirmaymiz
            for url in todo:
                if url in used:
                    continue
                name = url[len(prefix):]
                if not re.fullmatch(r"[A-Za-z0-9._-]{1,120}", name):
                    continue
                req = urllib.request.Request(
                    f"{SUPABASE_URL}/storage/v1/object/{STORAGE_BUCKET}/{name}", method="DELETE",
                    headers={"apikey": SUPABASE_KEY, "Authorization": "Bearer " + SUPABASE_KEY})
                try:
                    urllib.request.urlopen(req, timeout=15).read()
                except Exception as exc:  # noqa: BLE001
                    print("Rasmni Storage'dan o'chirib bo'lmadi:", name, exc)
        except Exception as exc:  # noqa: BLE001
            print("Rasmlarni tozalashda xato:", exc)

    threading.Thread(target=run, daemon=True).start()


def sign(exp):
    return hmac.new(SECRET, str(exp).encode(), hashlib.sha256).hexdigest()


def make_token():
    exp = int(time.time()) + TOKEN_TTL
    return f"{exp}.{sign(exp)}"


def check_token(tok):
    if not PASSWORD:
        return False
    try:
        exp, sig = tok.split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(sig, sign(int(exp)))
    except ValueError:
        return False


def find_logo():
    for n in LOGO_NAMES:
        p = os.path.join(BASE, n)
        if os.path.isfile(p):
            return p
    return None


LOGO_OLD = '<div class="logo" id="logo">FF</div>'
LOGO_NEW = ('<div class="logo" id="logo" style="background:none;box-shadow:0 0 25px #ff722d55;overflow:hidden">'
            '<img src="/logo" alt="FAYZIK FF" style="width:100%;height:100%;object-fit:cover" '
            'onerror="this.remove()"></div>')


def render_index():
    with open(os.path.join(BASE, "index.html"), "rb") as f:
        html = f.read()
    if find_logo():
        html = html.replace(LOGO_OLD.encode(), LOGO_NEW.encode())
    return html


def tg(method, params, timeout=20):
    """Telegram Bot API (BOT_TOKEN). Xatoda ham dict qaytaradi: {"ok": False, "error_code": ..}."""
    req = urllib.request.Request(f"{TG_API}/bot{BOT_TOKEN}/{method}",
                                 data=json.dumps(params, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", "ignore"))
        except ValueError:
            body = {}
        return {"ok": False, "error_code": exc.code, "description": body.get("description", ""),
                "parameters": body.get("parameters", {})}


def sub_add(chat_id, name, username, lang):
    sb("POST", "subscribers?on_conflict=chat_id",
       [{"chat_id": int(chat_id), "first_name": txt(name, 80), "username": txt(username, 80),
         "lang": "ru" if str(lang or "").startswith("ru") else "uz"}],
       prefer="resolution=merge-duplicates,return=minimal")


def sub_del(chat_id):
    sb("DELETE", f"subscribers?chat_id=eq.{int(chat_id)}", prefer="return=minimal")


def sub_all():
    out, off = [], 0
    while True:
        rows = sb("GET", f"subscribers?select=chat_id,lang&order=chat_id.asc&limit=1000&offset={off}") or []
        out += rows
        if len(rows) < 1000:
            return out
        off += 1000


def news_text(p, lang):
    ru = lang == "ru"
    name = p.get("name_ru" if ru else "name_uz") or p.get("name_uz") or p.get("name_ru") or ""
    desc = str(p.get("desc_ru" if ru else "desc_uz") or "").strip()
    if len(desc) > 250:
        desc = desc[:247] + "…"
    price = f"{num(p.get('price')):,}".replace(",", " ")
    lines = ["🆕 Новый аккаунт!" if ru else "🆕 Yangi akkaunt qo‘shildi!", "", name,
             f"💰 {price} " + ("сум" if ru else "so‘m"),
             ("🏆 Уровень: " if ru else "🏆 Daraja: ") + f"{p.get('level', 0)} · " + ("Скины: " if ru else "Skin: ") + f"{p.get('skins', 0)}"]
    if desc:
        lines += ["", desc]
    lines += ["", "Отписаться: /stop" if ru else "To‘xtatish: /stop"]
    return "\n".join(lines)[:1000]


def send_news(chat_id, p, lang):
    """Bitta obunachiga yangi akkaunt haqida xabar yuboradi. 'dead' qaytarsa, obunachi botni to'xtatgan."""
    text = news_text(p, lang)
    markup = None
    if SITE_URL:
        markup = {"inline_keyboard": [[{"text": "🛒 Открыть на сайте" if lang == "ru" else "🛒 Saytda ko‘rish", "url": SITE_URL}]]}
    photo = next((u for u in str(p.get("img") or "").split() if u.startswith("https://")), None)
    for attempt in range(2):
        res = None
        if photo:
            params = {"chat_id": chat_id, "photo": photo, "caption": text}
            if markup:
                params["reply_markup"] = markup
            res = tg("sendPhoto", params)
        if not res or (not res.get("ok") and res.get("error_code") not in (403, 429)):
            params = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
            if markup:
                params["reply_markup"] = markup
            res = tg("sendMessage", params)
        if res.get("ok"):
            return "ok"
        code = res.get("error_code")
        if code == 429 and attempt == 0:
            time.sleep(min(int(res.get("parameters", {}).get("retry_after", 2)), 30) + 1)
            continue
        if code == 403 or (code == 400 and "chat not found" in str(res.get("description", "")).lower()):
            return "dead"
        print("Yangi akkaunt xabari yuborilmadi:", code, res.get("description"))
        return "fail"
    return "fail"


def notify_new(products):
    """Yangi qo'shilgan akkauntlar haqida barcha obunachilarga xabar yuboradi (alohida oqimda)."""
    products = [p for p in products if not p.get("sold")][:5]
    if not (NOTIFY_NEW and BOT_TOKEN and USE_DB and products):
        return

    def run():
        try:
            subs = sub_all()
        except RuntimeError as exc:
            print("Obunachilarni o'qib bo'lmadi ('subscribers' jadvali ochilganmi?):", exc)
            return
        ok = dead = 0
        for p in products:
            for s in list(subs):
                try:
                    r = send_news(s["chat_id"], p, s.get("lang") or "uz")
                except Exception as exc:  # noqa: BLE001
                    print("Xabar yuborishda xato:", exc)
                    continue
                if r == "ok":
                    ok += 1
                elif r == "dead":
                    dead += 1
                    subs.remove(s)
                    try:
                        sub_del(s["chat_id"])
                    except RuntimeError:
                        pass
                time.sleep(0.05)   # Telegram chegarasi: sekundiga ~30 ta
        print(f"Yangi akkaunt xabari: {ok} ta yuborildi, {dead} ta obunachi botni to'xtatgan edi.")

    threading.Thread(target=run, daemon=True).start()


def shop_menu_keyboard():
    """FAYZIK FF SHOP menyusi; mavjud sayt va admin manzillaridan foydalanadi."""
    site = SITE_URL or "https://fayzik-shop.onrender.com"
    admin_url = "https://t.me/Fayzik_ffstrem"
    catalog_button = {"text": "🛍 Katalog", "url": site}
    search_button = {"text": "🔎 Qidirish", "url": site}
    return {"inline_keyboard": [
        [catalog_button, search_button],
        [{"text": "📦 Buyurtmalarim", "callback_data": "shop:orders"}],
        [{"text": "💳 To‘lov qilish", "callback_data": "shop:payment"}],
        [{"text": "💎 Almaz va vaucher", "callback_data": "shop:diamonds"}],
        [{"text": "💬 Yordam", "url": admin_url}, {"text": "⭐ Fikr bildirish", "url": admin_url}],
    ]}


def send_shop_menu(chat_id, ru=False, prefix=None):
    title = ("🛍 FAYZIK FF SHOP\nKerakli bo‘limni tanlang:" if not ru
             else "🛍 FAYZIK FF SHOP\nВыберите нужный раздел:")
    if prefix:
        title = prefix + "\n\n" + title
    tg("sendMessage", {"chat_id": chat_id, "text": title,
                        "reply_markup": shop_menu_keyboard(), "disable_web_page_preview": True})


def bot_callback(q):
    """Shop menyusidagi inline tugmalarni qayta ishlaydi."""
    data = str(q.get("data") or "")
    msg = q.get("message") or {}
    chat = msg.get("chat") or {}
    user = q.get("from") or {}
    chat_id = chat.get("id")
    if not chat_id or chat.get("type") != "private" or not data.startswith("shop:"):
        return
    ru = str(user.get("language_code") or "").startswith("ru")
    tg("answerCallbackQuery", {"callback_query_id": q.get("id", "")})
    answers = {
        "catalog": ("Katalogni ko‘rish uchun quyidagi sayt tugmasidan foydalaning." if not ru else "Откройте каталог на сайте."),
        "search": ("Qidirish sayt katalogida mavjud. ‘Katalog’ tugmasini bosing." if not ru else "Поиск доступен в каталоге сайта."),
        "orders": ("Buyurtmangiz holatini bilish uchun @Fayzik_ffstrem ga yozing." if not ru else "Чтобы узнать статус заказа, напишите @Fayzik_ffstrem."),
        "payment": ("To‘lov bo‘yicha ma’lumotni buyurtmani kelishgandan so‘ng @Fayzik_ffstrem beradi." if not ru else "Реквизиты для оплаты уточняйте у @Fayzik_ffstrem после согласования заказа."),
        "diamonds": ("Almaz va vaucher xizmati bo‘yicha narx hamda buyurtma uchun @Fayzik_ffstrem ga yozing." if not ru else "По ценам и заказу алмазов/ваучеров напишите @Fayzik_ffstrem."),
    }
    key = data.split(":", 1)[1]
    if key in answers:
        tg("sendMessage", {"chat_id": chat_id, "text": answers[key],
                            "reply_markup": shop_menu_keyboard() if key in ("catalog", "search") else None,
                            "disable_web_page_preview": True})


def bot_message(m):
    """/start obuna qiladi va shop menyusini ko'rsatadi; /stop obunani o'chiradi."""
    chat = m.get("chat") or {}
    text = str(m.get("text") or "").strip()
    if chat.get("type") != "private" or not text.startswith("/"):
        return
    cmd = text.split()[0].split("@")[0].lower()
    user = m.get("from") or {}
    ru = str(user.get("language_code") or "").startswith("ru")
    if cmd == "/start":
        sub_add(chat["id"], user.get("first_name"), user.get("username"), user.get("language_code"))
        msg = ("✅ Вы подписались! Когда на сайте появится новый аккаунт, я сразу сообщу.\nОтписаться: /stop" if ru
               else "✅ Obuna bo‘ldingiz! Saytga yangi akkaunt qo‘shilganda darrov xabar beraman.\nTo‘xtatish: /stop")
        send_shop_menu(chat["id"], ru, msg)
    elif cmd == "/menu":
        send_shop_menu(chat["id"], ru)
    elif cmd == "/stop":
        sub_del(chat["id"])
        tg("sendMessage", {"chat_id": chat["id"], "text": "Вы отписались. Вернуться: /start" if ru
                           else "Obuna to‘xtatildi. Qayta yoqish: /start"})


def bot_poll():
    """Botga yozilgan xabarlar va menyu tugmalarini o'qib turadi."""
    offset = 0
    while True:
        try:
            res = tg("getUpdates", {"offset": offset, "timeout": 30, "allowed_updates": ["message", "callback_query"]}, timeout=45)
            if not res.get("ok"):
                print("Obuna boti: getUpdates xato:", res.get("error_code"), res.get("description"))
                time.sleep(20)
                continue
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                try:
                    if upd.get("message"):
                        bot_message(upd.get("message") or {})
                    elif upd.get("callback_query"):
                        bot_callback(upd.get("callback_query") or {})
                except RuntimeError as exc:
                    print("Obunani saqlab bo'lmadi ('subscribers' jadvali ochilganmi?):", exc)
                except Exception as exc:  # noqa: BLE001
                    print("Bot xabarida xato:", exc)
        except Exception as exc:  # noqa: BLE001
            print("Obuna boti aloqa xatosi:", exc)
            time.sleep(5)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def ip(self):
        fwd = self.headers.get("X-Forwarded-For", "")
        return (fwd.split(",")[0].strip() if fwd else self.client_address[0]) or "?"

    def send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def is_admin(self):
        auth = self.headers.get("Authorization", "")
        return check_token(auth[7:] if auth.startswith("Bearer ") else "")

    def upload(self):
        if not self.is_admin():
            return self.send(401, {"error": "Qayta kiring"})
        if not USE_DB:
            return self.send(503, {"error": "Supabase ulanmagan, rasm yuklab bo'lmaydi."})
        if too_many("upload:" + self.ip(), 80, 600):
            return self.send(429, {"error": "Juda ko'p yuklash. Birozdan keyin urinib ko'ring."})
        m = re.match(r"data:(image/(?:jpeg|png|webp));base64,(.+)$", str(self.body().get("data", "")), re.S)
        if not m:
            return self.send(400, {"error": "Rasm formati noto'g'ri (JPG, PNG yoki WebP)."})
        try:
            raw = base64.b64decode(m.group(2), validate=True)
        except ValueError:
            return self.send(400, {"error": "Rasm buzilgan."})
        if not raw or len(raw) > 4_000_000:
            return self.send(400, {"error": "Rasm 4 MB dan katta."})
        try:
            return self.send(200, {"url": storage_upload(raw, m.group(1))})
        except RuntimeError as exc:
            return self.send(502, {"error": str(exc)})

    def proof_add(self):
        if not self.is_admin():
            return self.send(401, {"error": "Qayta kiring"})
        url = txt(self.body().get("url"), 600)
        if not USE_DB or not url.startswith("https://"):
            return self.send(400, {"error": "Havola noto'g'ri yoki baza ulanmagan."})
        try:
            sb("POST", "proofs", {"url": url}, prefer="return=minimal")
        except RuntimeError as exc:
            return self.send(502, {"error": str(exc) + " (Supabase'da 'proofs' jadvali ochilganini tekshiring.)"})
        return self.send(200, {"ok": True})

    def do_DELETE(self):
        path, _, query = self.path.partition("?")
        if path != "/api/proofs":
            return self.send(404, {"error": "not found"})
        if not self.is_admin():
            return self.send(401, {"error": "Qayta kiring"})
        pid = num(dict(parse_qsl(query)).get("id"), 0, 10**12)
        if not USE_DB or not pid:
            return self.send(400, {"error": "noto'g'ri so'rov"})
        purl = None
        try:
            rows = sb("GET", f"proofs?select=url&id=eq.{pid}")
            purl = rows[0].get("url") if rows else None
        except (RuntimeError, IndexError, AttributeError):
            purl = None
        try:
            sb("DELETE", f"proofs?id=eq.{pid}", prefer="return=minimal")
        except RuntimeError as exc:
            return self.send(502, {"error": str(exc)})
        if purl:
            cleanup_images({purl})
        return self.send(200, {"ok": True})

    def body(self):
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 8_000_000)
            return json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, TypeError):
            return {}

    def do_GET(self):
        p = self.path.split("?")[0].split("#")[0]
        if p in ("/", "/index.html"):
            return self.send(200, render_index(), "text/html; charset=utf-8")
        if p in ("/admin", "/admin.html"):
            try:
                with open(os.path.join(BASE, "admin.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self.send(404, {"error": "Admin sahifasi topilmadi"})
        if p == "/logo":
            lp = find_logo()
            if not lp:
                return self.send(404, {"error": "logo yo'q"})
            with open(lp, "rb") as f:
                return self.send(200, f.read(), LOGO_TYPES.get(lp.rsplit(".", 1)[-1], "image/png"),
                                 cache="public, max-age=3600")
        if p == "/api/products":
            try:
                return self.send(200, {"products": load()})
            except RuntimeError as exc:
                return self.send(502, {"error": str(exc)})
        if p == "/api/proofs":
            try:
                rows = sb("GET", "proofs?select=id,url&order=id.desc") if USE_DB else []
            except RuntimeError:
                rows = []  # jadval hali ochilmagan bo'lsa ham sayt buzilmasin
            return self.send(200, {"proofs": rows or []})
        if p == "/healthz":
            # UptimeRobot shu manzilni chaqirsa, Render ham, Supabase ham uxlamaydi
            if USE_DB:
                try:
                    sb("GET", "products?select=id&limit=1")
                except RuntimeError as exc:
                    return self.send(503, str(exc).encode(), "text/plain; charset=utf-8")
            return self.send(200, b"ok", "text/plain")
        self.send(404, {"error": "not found"})

    do_HEAD = do_GET

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/api/order":
            return self.create_order()
        if path == "/api/upload":
            return self.upload()
        if path == "/api/proofs":
            return self.proof_add()
        if path != "/api/login":
            return self.send(404, {"error": "not found"})
        if not PASSWORD:
            return self.send(503, {"error": "ADMIN_PASSWORD o‘rnatilmagan (Render → Environment)"})
        if too_many("login:" + self.ip(), 8, 600):
            return self.send(429, {"error": "Juda ko‘p urinish. 10 daqiqadan keyin qayta urinib ko‘ring."})
        given = str(self.body().get("password", ""))
        if hmac.compare_digest(given.encode(), PASSWORD.encode()):
            return self.send(200, {"token": make_token()})
        self.send(401, {"error": "Parol noto‘g‘ri"})

    def create_order(self):
        if not BOT_TOKEN or not ADMIN_CHAT_ID:
            return self.send(503, {"error": "Buyurtma boti sozlanmagan."})
        if too_many("order:" + self.ip(), 5, 600):
            return self.send(429, {"error": "Juda ko‘p buyurtma. Birozdan keyin urinib ko‘ring."})
        data = self.body()
        raw_items = data.get("items")
        if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 30:
            return self.send(400, {"error": "Savat bo‘sh yoki buyurtma ma’lumoti noto‘g‘ri."})
        try:
            catalog = load()
        except RuntimeError as exc:
            return self.send(502, {"error": str(exc)})
        products = {int(p["id"]): p for p in catalog if isinstance(p, dict) and str(p.get("id", "")).isdigit()}
        lines, total, photos = [], 0, []
        for entry in raw_items:
            if not isinstance(entry, dict):
                continue
            product = products.get(num(entry.get("id"), 0, 10**9))
            qty = num(entry.get("qty"), 0, 20)
            if not product or product.get("sold") or qty < 1:
                return self.send(400, {"error": "Savatdagi mahsulot sotilgan yoki mavjud emas. Sahifani yangilang."})
            subtotal = num(product.get("price")) * qty
            total += subtotal
            title = txt(product.get("name_uz") or product.get("name_ru"), 120)
            photo = next((u for u in str(product.get("img") or "").split() if u.startswith("https://")), None)
            if photo:
                photos.append((photo, f"{title} × {qty} — {subtotal:,} so‘m".replace(",", " ")))
            lines.append(f"• {title} × {qty} — {subtotal:,} so‘m".replace(",", " "))
        if not lines:
            return self.send(400, {"error": "Buyurtmada mahsulot topilmadi."})
        name = txt(data.get("name"), 80) or "Ko‘rsatilmagan"
        username = txt(data.get("username"), 80)
        if username and not username.startswith("@"):
            username = "@" + username
        customer_id = ""
        tg_user = verify_telegram_init_data(txt(data.get("initData"), 5000))
        if tg_user:
            full = (txt(tg_user.get("first_name"), 80) + " " + txt(tg_user.get("last_name"), 80)).strip()
            name = full or name
            if tg_user.get("username"):
                username = "@" + txt(tg_user.get("username"), 80)
            customer_id = str(tg_user.get("id", ""))
        message = ("🛒 YANGI BUYURTMA — FAYZIK FF SHOP\n\n" + "\n".join(lines)
                   + f"\n\n💰 JAMI: {total:,} so‘m".replace(",", " ")
                   + f"\n👤 Xaridor: {name}\n📨 Username: {username or 'Ko‘rsatilmagan'}"
                   + (f"\n🆔 Telegram ID: {customer_id}" if customer_id else ""))
        save_order(name, username, customer_id, lines, total)
        markup = None
        if customer_id:
            markup = {"inline_keyboard": [[{"text": "💬 Xaridorga yozish", "url": f"tg://user?id={customer_id}"}]]}
        elif username:
            markup = {"inline_keyboard": [[{"text": "💬 Xaridorga yozish", "url": "https://t.me/" + username.lstrip("@")}]]}
        try:
            telegram_send_message(message, markup)
        except RuntimeError as exc:
            return self.send(502, {"error": str(exc)})
        for photo, caption in photos:
            try:
                res = tg("sendPhoto", {"chat_id": ADMIN_CHAT_ID, "photo": photo, "caption": caption[:1000]})
                if not res.get("ok"):
                    print("Buyurtma rasmi yuborilmadi:", res.get("description"))
            except Exception as exc:  # noqa: BLE001
                print("Buyurtma rasmi xatosi:", exc)
        return self.send(200, {"ok": True, "message": "Buyurtmangiz adminga yuborildi!"})

    def do_PUT(self):
        if self.path.split("?")[0] != "/api/products":
            return self.send(404, {"error": "not found"})
        auth = self.headers.get("Authorization", "")
        if not check_token(auth[7:] if auth.startswith("Bearer ") else ""):
            return self.send(401, {"error": "Qayta kiring"})
        items = self.body().get("products")
        if not isinstance(items, list):
            return self.send(400, {"error": "noto‘g‘ri ma’lumot"})
        items = clean(items)
        old_urls, old_ids, old_ok = set(), set(), False
        if USE_DB:
            try:
                old_items = load()
                old_urls, old_ok = img_urls(old_items), True
                old_ids = {int(x.get("id", 0)) for x in old_items if isinstance(x, dict)}
            except (RuntimeError, ValueError, TypeError):
                old_urls, old_ids, old_ok = set(), set(), False
        try:
            save(items)
            if USE_DB:  # haqiqatan yozilganini bazadan qayta o'qib tekshiramiz
                items = load()
        except RuntimeError as exc:
            return self.send(502, {"error": str(exc)})
        if USE_DB and old_urls:
            cleanup_images(old_urls - img_urls(items))
        if USE_DB and old_ok:   # eski ro'yxat o'qilgan bo'lsagina: yangi ID li akkauntlar haqida xabar
            notify_new([p for p in items if isinstance(p, dict) and int(p.get("id", 0)) not in old_ids])
        self.send(200, {"products": items})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    if USE_DB:
        try:
            if not sb("GET", "products?select=id&limit=1"):
                save(clean(DEFAULTS))
        except RuntimeError as exc:
            print("DIQQAT: Supabase'ga ulanib bo'lmadi:", exc)
    else:
        print("DIQQAT: SUPABASE_URL/SUPABASE_SERVICE_KEY yo'q. Admin o'zgarishlari SAQLANMAYDI.")
    if not PASSWORD:
        print("DIQQAT: ADMIN_PASSWORD o'rnatilmagan, admin panel ishlamaydi.")
    print("Logo:", find_logo() or "topilmadi (repoga logo.png qo'shing)")
    if BOT_TOKEN and USE_DB:
        threading.Thread(target=bot_poll, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()