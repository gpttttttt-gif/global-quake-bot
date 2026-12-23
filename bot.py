import json
import os
import time
from io import BytesIO
from datetime import datetime, timezone, timedelta
import requests
from PIL import ImageDraw, ImageFont

# در مخزن تلگرام روی "telegram" بماند؛ در مخزن بله این مقدار را به "bale" تغییر دهید
PLATFORM = os.environ.get("PLATFORM", "telegram").strip().lower()

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()

CHANNEL_HANDLE = "@earthquake_news" if PLATFORM == "bale" else "@Earthquake_news1"
API_BASE = (
    f"https://tapi.bale.ai/bot{BOT_TOKEN}"
    if PLATFORM == "bale"
    else f"https://api.telegram.org/bot{BOT_TOKEN}"
)

MAP_MODE = os.environ.get("MAP_MODE", "photo").strip().lower()
MIN_MAGNITUDE = float(os.environ.get("MIN_MAGNITUDE", "4.0"))
MAP_ZOOM = int(os.environ.get("MAP_ZOOM", "6"))
TEST_MODE = os.environ.get("TEST_MODE", "false").strip().lower() == "true"

MAX_AGE_MINUTES = 120
STATE_FILE = "sent_quakes.json"
USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
PARAMS = {
    "format": "geojson",
    "minmagnitude": MIN_MAGNITUDE,
    "limit": 40,
}

TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))


def b(text: str) -> str:
    return f"*{text}*" if PLATFORM == "bale" else f"<b>{text}</b>"


def link(label: str, url: str) -> str:
    return f"[{label}]({url})" if PLATFORM == "bale" else f"<a href='{url}'>{label}</a>"


def load_sent_ids() -> list:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_sent_ids(ids: list):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(ids[-1000:], f, ensure_ascii=False, indent=2)


def get_severity_badge(mag: float) -> str:
    if mag >= 6.5:
        return f"🔴 {b('زلزله شدید')}"
    if mag >= 5.5:
        return f"🟠 {b('زلزله قوی')}"
    if mag >= 4.5:
        return f"🟡 {b('زلزله متوسط')}"
    return f"🟢 {b('گزارش زلزله')}"


def load_watermark_font(size: int = 15):
    font_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for path in font_paths:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def add_channel_watermark(image, handle: str):
    """افزودن واترمارک مینیمال آیدی کانال در پایین سمت چپ تصویر"""
    draw = ImageDraw.Draw(image, "RGBA")
    font = load_watermark_font(15)

    bbox = draw.textbbox((0, 0), handle, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    pad_x = 12
    pad_y = 7
    dot_size = 8
    dot_gap = 8

    pill_w = pad_x + dot_size + dot_gap + text_w + pad_x
    pill_h = text_h + pad_y * 2

    margin = 14
    x1 = margin
    y2 = image.height - margin
    y1 = y2 - pill_h
    x2 = x1 + pill_w

    draw.rounded_rectangle(
        (x1, y1, x2, y2),
        radius=pill_h // 2,
        fill=(15, 23, 42, 205),
        outline=(255, 255, 255, 55),
        width=1,
    )

    dot_x = x1 + pad_x
    dot_y = y1 + (pill_h - dot_size) // 2
    draw.ellipse(
        (dot_x, dot_y, dot_x + dot_size, dot_y + dot_size),
        fill=(239, 68, 68, 255),
    )

    text_x = dot_x + dot_size + dot_gap - bbox[0]
    text_y = y1 + (pill_h - text_h) // 2 - bbox[1]
    draw.text((text_x, text_y), handle, font=font, fill=(248, 250, 252, 245))


def generate_epicenter_map(lat: float, lon: float, mag: float) -> BytesIO:
    from staticmap import StaticMap, CircleMarker

    m = StaticMap(
        800,
        450,
        url_template="https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        headers={"User-Agent": "GlobalQuakeBot/1.0"},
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
    add_channel_watermark(image, CHANNEL_HANDLE)

    buf = BytesIO()
    image.save(buf, format="PNG")
    buf.seek(0)
    return buf


def send_text_message(text: str, reply_to_message_id: int | None = None):
    url = f"{API_BASE}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
    }
    if PLATFORM != "bale":
        payload["parse_mode"] = "HTML"
        payload["disable_web_page_preview"] = True
    if reply_to_message_id:
        payload["reply_to_message_id"] = reply_to_message_id

    resp = requests.post(url, json=payload, timeout=25)
    if not resp.ok:
        print("پیام خطا:", resp.text)
    resp.raise_for_status()


def send_location_with_details(lat: float, lon: float, text: str):
    loc_url = f"{API_BASE}/sendLocation"
    resp = requests.post(
        loc_url,
        json={"chat_id": CHAT_ID, "latitude": lat, "longitude": lon},
        timeout=25,
    )
    if not resp.ok:
        print("پیام خطای لوکیشن:", resp.text)
    resp.raise_for_status()

    loc_message_id = resp.json().get("result", {}).get("message_id")
    send_text_message(text, reply_to_message_id=loc_message_id)


def send_photo_with_caption(lat: float, lon: float, mag: float, caption: str):
    try:
        img_buf = generate_epicenter_map(lat, lon, mag)
        url = f"{API_BASE}/sendPhoto"
        files = {"photo": ("epicenter.png", img_buf, "image/png")}
        data = {
            "chat_id": CHAT_ID,
            "caption": caption,
        }
        if PLATFORM != "bale":
            data["parse_mode"] = "HTML"

        resp = requests.post(url, data=data, files=files, timeout=30)
        if not resp.ok:
            print("پیام خطای عکس:", resp.text)
        resp.raise_for_status()
    except Exception as e:
        print(f"خطا در ساخت یا ارسال تصویر نقشه ({e})؛ ارسال به صورت متنی...")
        send_text_message(caption)


def fetch_earthquakes() -> list:
    resp = requests.get(USGS_URL, params=PARAMS, timeout=20)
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
    tsunami_line = f"\n🌊 {b('هشدار سونامی:')} فعال شده است!\n" if tsunami else ""
    details_link = f" | 📊 {link('جزئیات USGS', usgs_page)}" if usgs_page else ""

    text = (
        f"{badge}\n\n"
        f"📉 {b('بزرگی:')} {mag:.1f} ریشتر\n"
        f"📍 {b('موقعیت:')} {place}\n"
        f"⬇️ {b('عمق:')} {depth:.1f} کیلومتر\n"
        f"🕒 {b('زمان (تهران):')} {time_tehran} ({time_utc})"
        f"{tsunami_line}\n\n"
        f"🗺 {link('مشاهده در گوگل‌مپ', maps_url)}{details_link}\n"
        f"──────────\n"
        f"🌐 {CHANNEL_HANDLE}"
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

    if TEST_MODE:
        latest = earthquakes[0]
        send_earthquake_alert(latest)
        print(f"پیام تست ارسال شد: {latest['id']}")
        if not sent_ids:
            for eq in reversed(earthquakes):
                sent_ids.append(eq["id"])
            save_sent_ids(sent_ids)
        return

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
