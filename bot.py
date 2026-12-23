import json
import os
import time
from io import BytesIO
from datetime import datetime, timezone, timedelta
import requests

# خواندن تنظیمات از GitHub Secrets و متغیرهای محیطی
BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()

MAP_MODE = os.environ.get("MAP_MODE", "photo").strip().lower()  # "photo" یا "location"
MIN_MAGNITUDE = float(os.environ.get("MIN_MAGNITUDE", "4.0"))
MAP_ZOOM = int(os.environ.get("MAP_ZOOM", "6"))
TEST_MODE = os.environ.get("TEST_MODE", "false").strip().lower() == "true"

# جلوگیری از ارسال زلزله‌های قدیمی (به‌خصوص هنگام پایین آوردن آستانه ریشتر)
MAX_AGE_MINUTES = 120

STATE_FILE = "sent_quakes.json"
USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
PARAMS = {
    "format": "geojson",
    "minmagnitude": MIN_MAGNITUDE,
    "limit": 40,
}

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))


def load_sent_ids() -> list:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_sent_ids(ids: list):
    # نگهداری ۱۰۰۰ رکورد آخر (مناسب حجم بالاتر زلزله‌های ۴ ریشتر به بالا)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(ids[-1000:], f, ensure_ascii=False, indent=2)


def get_severity_badge(mag: float) -> str:
    if mag >= 6.5:
        return "🔴 <b>زلزله شدید</b>"
    if mag >= 5.5:
        return "🟠 <b>زلزله قوی</b>"
    if mag >= 4.5:
        return "🟡 <b>زلزله متوسط</b>"
    return "🟢 <b>گزارش زلزله</b>"


def generate_epicenter_map(lat: float, lon: float, mag: float) -> BytesIO:
    from staticmap import StaticMap, CircleMarker

    # استفاده از نقشه رایگان Esri World Topo (بدون نیاز به API Key)
    m = StaticMap(
        800,
        450,
        url_template="https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        headers={"User-Agent": "GlobalQuakeTelegramBot/1.0"},
    )

    if mag >= 6.5:
        outer_diameter = 30
    elif mag >= 5.5:
        outer_diameter = 24
    elif mag >= 4.5:
        outer_diameter = 18
    else:
        outer_diameter = 14

    m.add_marker(CircleMarker((lon, lat), "#E53935", outer_diameter))
    m.add_marker(CircleMarker((lon, lat), "#FFFFFF", 9))
    m.add_marker(CircleMarker((lon, lat), "#B71C1C", 5))

    image = m.render(zoom=MAP_ZOOM)
    buf = BytesIO()
    image.save(buf, format="PNG")
    buf.seek(0)
    return buf

def send_text_message(text: str, reply_to_message_id: int | None = None):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_to_message_id:
        payload["reply_to_message_id"] = reply_to_message_id

    resp = requests.post(url, json=payload, timeout=15)
    resp.raise_for_status()


def send_location_with_details(lat: float, lon: float, text: str):
    loc_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendLocation"
    resp = requests.post(
        loc_url,
        json={"chat_id": CHAT_ID, "latitude": lat, "longitude": lon},
        timeout=15,
    )
    resp.raise_for_status()

    loc_message_id = resp.json().get("result", {}).get("message_id")
    send_text_message(text, reply_to_message_id=loc_message_id)


def send_photo_with_caption(lat: float, lon: float, mag: float, caption: str):
    try:
        img_buf = generate_epicenter_map(lat, lon, mag)
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        files = {"photo": ("epicenter.png", img_buf, "image/png")}
        data = {
            "chat_id": CHAT_ID,
            "caption": caption,
            "parse_mode": "HTML",
        }
        resp = requests.post(url, data=data, files=files, timeout=25)
        resp.raise_for_status()
    except Exception as e:
        print(f"خطا در ساخت تصویر نقشه ({e})؛ ارسال به صورت متنی...")
        send_text_message(caption)


def fetch_earthquakes() -> list:
    resp = requests.get(USGS_URL, params=PARAMS, timeout=15)
    resp.raise_for_status()
    return resp.json().get("features", [])


def format_message(feature: dict) -> tuple[str, float, float, float]:
    props = feature.get("properties", {})
    coords = feature.get("geometry", {}).get("coordinates", [0, 0, 0])
    lon, lat, depth = coords[0], coords[1], coords[2]

    mag = props.get("mag") or 0.0
    place = props.get("place") or "نامشخص"
    time_ms = props.get("time") or 0
    tsunami = props.get("tsunami") == 1
    usgs_page = props.get("url") or ""

    dt_tehran = datetime.fromtimestamp(time_ms / 1000, tz=TEHRAN_TZ)
    dt_utc = datetime.fromtimestamp(time_ms / 1000, tz=timezone.utc)

    time_tehran = dt_tehran.strftime("%Y-%m-%d | %H:%M:%S")
    time_utc = dt_utc.strftime("%H:%M:%S UTC")
    maps_url = f"https://www.google.com/maps?q={lat},{lon}"

    badge = get_severity_badge(mag)
    tsunami_line = "\n🌊 <b>هشدار سونامی:</b> فعال شده است!\n" if tsunami else ""
    details_link = f" | 📊 <a href='{usgs_page}'>جزئیات USGS</a>" if usgs_page else ""

    text = (
        f"{badge}\n\n"
        f"📉 <b>بزرگی:</b> {mag:.1f} ریشتر\n"
        f"📍 <b>موقعیت:</b> {place}\n"
        f"⬇️ <b>عمق:</b> {depth:.1f} کیلومتر\n"
        f"🕒 <b>زمان (تهران):</b> {time_tehran} ({time_utc})"
        f"{tsunami_line}\n\n"
        f"🗺 <a href='{maps_url}'>مشاهده در گوگل‌مپ</a>{details_link}"
    )
    return text, lat, lon, mag


def send_earthquake_alert(feature: dict):
    text, lat, lon, mag = format_message(feature)
    if MAP_MODE == "location":
        send_location_with_details(lat, lon, text)
    else:
        send_photo_with_caption(lat, lon, mag, text)


def main():
    earthquakes = fetch_earthquakes()
    if not earthquakes:
        print("هیچ رکوردی از USGS دریافت نشد.")
        return

    sent_ids = load_sent_ids()
    sent_set = set(sent_ids)

    # حالت تست دستی
    if TEST_MODE:
        latest = earthquakes[0]
        send_earthquake_alert(latest)
        print(f"پیام تست ارسال شد: {latest['id']}")
        if not sent_ids:
            for eq in reversed(earthquakes):
                sent_ids.append(eq["id"])
            save_sent_ids(sent_ids)
        return

    # اولین اجرای خودکار (اگر فایل وضعیت وجود نداشت)
    if not sent_ids:
        for eq in reversed(earthquakes):
            sent_ids.append(eq["id"])
        save_sent_ids(sent_ids)
        print(f"اجرای اولیه انجام شد. {len(sent_ids)} زلزله قبلی ثبت شد.")
        return

    now_ms = time.time() * 1000
    new_count = 0
    state_changed = False

    for eq in reversed(earthquakes):
        eq_id = eq["id"]
        if eq_id in sent_set:
            continue

        time_ms = eq.get("properties", {}).get("time") or 0
        age_minutes = (now_ms - time_ms) / 60000

        # اگر زلزله قدیمی‌تر از ۲ ساعت باشد، فقط ثبت می‌شود تا کانال اسپم نشود
        if age_minutes > MAX_AGE_MINUTES:
            sent_ids.append(eq_id)
            sent_set.add(eq_id)
            state_changed = True
            continue

        send_earthquake_alert(eq)
        sent_ids.append(eq_id)
        sent_set.add(eq_id)
        state_changed = True
        new_count += 1
        print(f"ارسال شد: {eq_id} ({eq['properties'].get('place')})")
        time.sleep(2)

    if state_changed:
        save_sent_ids(sent_ids)

    if new_count > 0:
        print(f"مجموعاً {new_count} زلزله جدید ارسال و ذخیره شد.")
    else:
        print("زلزله جدیدی ثبت نشده است.")


if __name__ == "__main__":
    main()
