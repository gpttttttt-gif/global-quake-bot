import os
from collections import Counter
from datetime import datetime, timezone, timedelta
from io import BytesIO
import requests
from PIL import ImageDraw, ImageFont

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()
PLATFORM = os.environ.get("PLATFORM", "telegram").strip().lower()
MIN_MAGNITUDE = float(os.environ.get("MIN_MAGNITUDE", "4.0"))

CHANNEL_HANDLE = "@earthquake_news" if PLATFORM == "bale" else "@Earthquake_news1"
API_BASE = (
    f"https://tapi.bale.ai/bot{BOT_TOKEN}"
    if PLATFORM == "bale"
    else f"https://api.telegram.org/bot{BOT_TOKEN}"
)

USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))


def b(text: str) -> str:
    return f"*{text}*" if PLATFORM == "bale" else f"<b>{text}</b>"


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
    """واترمارک آیدی کانال در پایین سمت چپ"""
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


def add_legend(image):
    """راهنمای رنگ‌ها در پایین سمت راست با سبک هماهنگ با واترمارک"""
    draw = ImageDraw.Draw(image, "RGBA")
    font_sm = load_watermark_font(13)

    legend_items = [
        ("#D32F2F", "M6.0+"),
        ("#F57C00", "M5.0-5.9"),
        ("#FBC02D", "M4.0-4.9"),
    ]
    metrics = []
    for _, label in legend_items:
        bb = draw.textbbox((0, 0), label, font=font_sm)
        metrics.append((bb[2] - bb[0], bb[3] - bb[1], bb[0], bb[1]))

    gap = 14
    dot_d = 10
    dot_text_gap = 6
    pad_x = 14
    pill_h = 30
    total_w = sum(dot_d + dot_text_gap + m[0] for m in metrics) + gap * (len(legend_items) - 1)
    leg_w = total_w + pad_x * 2

    margin = 14
    lx2 = image.width - margin
    lx1 = lx2 - leg_w
    ly2 = image.height - margin
    ly1 = ly2 - pill_h

    draw.rounded_rectangle(
        (lx1, ly1, lx2, ly2),
        radius=pill_h // 2,
        fill=(15, 23, 42, 205),
        outline=(255, 255, 255, 55),
        width=1,
    )

    cur_x = lx1 + pad_x
    for (color, label), (tw, th, bx0, by0) in zip(legend_items, metrics):
        dy = ly1 + (pill_h - dot_d) // 2
        draw.ellipse((cur_x, dy, cur_x + dot_d, dy + dot_d), fill=color)
        tx = cur_x + dot_d + dot_text_gap - bx0
        ty = ly1 + (pill_h - th) // 2 - by0
        draw.text((tx, ty), label, font=font_sm, fill=(248, 250, 252, 240))
        cur_x += dot_d + dot_text_gap + tw + gap


def fetch_weekly_earthquakes() -> tuple[list, datetime, datetime]:
    now_utc = datetime.now(timezone.utc)
    start_utc = now_utc - timedelta(days=7)

    params = {
        "format": "geojson",
        "starttime": start_utc.strftime("%Y-%m-%dT%H:%M:%S"),
        "endtime": now_utc.strftime("%Y-%m-%dT%H:%M:%S"),
        "minmagnitude": MIN_MAGNITUDE,
        "limit": 2000,
        "orderby": "time",
    }
    resp = requests.get(USGS_URL, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json().get("features", []), start_utc, now_utc


def extract_region(place: str) -> str:
    if not place:
        return "نامشخص"
    if "," in place:
        return place.split(",")[-1].strip()
    if " of " in place:
        return place.split(" of ")[-1].strip()
    return place.strip()


def generate_world_map(features: list) -> BytesIO:
    from staticmap import StaticMap, CircleMarker

    m = StaticMap(
        1024,
        560,
        url_template="https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        headers={"User-Agent": "GlobalQuakeWeeklyBot/1.0"},
    )

    sorted_features = sorted(
        features, key=lambda f: f.get("properties", {}).get("mag") or 0.0
    )

    for eq in sorted_features:
        coords = eq.get("geometry", {}).get("coordinates", [0, 0, 0])
        lon, lat = coords[0], coords[1]
        mag = eq.get("properties", {}).get("mag") or 0.0

        if mag >= 6.0:
            m.add_marker(CircleMarker((lon, lat), "#FFFFFF", 18))
            m.add_marker(CircleMarker((lon, lat), "#D32F2F", 14))
        elif mag >= 5.0:
            m.add_marker(CircleMarker((lon, lat), "#FFFFFF", 12))
            m.add_marker(CircleMarker((lon, lat), "#F57C00", 9))
        else:
            m.add_marker(CircleMarker((lon, lat), "#FBC02D", 6))

    image = m.render(zoom=2, center=(10, 15))
    add_channel_watermark(image, CHANNEL_HANDLE)
    add_legend(image)

    buf = BytesIO()
    image.save(buf, format="PNG")
    buf.seek(0)
    return buf


def build_report(features: list, start_utc: datetime, end_utc: datetime) -> str:
    total = len(features)
    m6_plus = sum(1 for f in features if (f["properties"].get("mag") or 0) >= 6.0)
    m5_to_6 = sum(1 for f in features if 5.0 <= (f["properties"].get("mag") or 0) < 6.0)
    m4_to_5 = total - m6_plus - m5_to_6
    tsunami_count = sum(1 for f in features if f["properties"].get("tsunami") == 1)

    strongest = max(features, key=lambda f: f["properties"].get("mag") or 0.0)
    s_props = strongest["properties"]
    s_depth = strongest["geometry"]["coordinates"][2]
    s_mag = s_props.get("mag") or 0.0
    s_place = s_props.get("place") or "نامشخص"
    s_time = datetime.fromtimestamp(
        (s_props.get("time") or 0) / 1000, tz=TEHRAN_TZ
    ).strftime("%Y-%m-%d | %H:%M")

    regions = [extract_region(f["properties"].get("place", "")) for f in features]
    top_regions = Counter(regions).most_common(3)
    top_regions_text = "\n".join(
        f"  • {name}: {count} مورد" for name, count in top_regions
    )

    start_str = start_utc.astimezone(TEHRAN_TZ).strftime("%Y/%m/%d")
    end_str = end_utc.astimezone(TEHRAN_TZ).strftime("%Y/%m/%d")
    tsunami_line = (
        f"\n🌊 {b('هشدارهای سونامی هفته:')} {tsunami_count} مورد"
        if tsunami_count > 0
        else ""
    )

    return (
        f"🌍 {b('گزارش جمع‌بندی هفتگی زلزله‌های جهان')}\n"
        f"📅 بازه زمانی: {start_str} تا {end_str}\n\n"
        f"📊 {b('آمار کل (ریشتر ' + f'{MIN_MAGNITUDE:.1f}' + '+):')} {total} زمین‌لرزه\n"
        f"  🔴 ۶ ریشتر به بالا: {m6_plus}\n"
        f"  🟠 ۵ تا ۵.۹ ریشتر: {m5_to_6}\n"
        f"  🟡 ۴ تا ۴.۹ ریشتر: {m4_to_5}"
        f"{tsunami_line}\n\n"
        f"💥 {b('قوی‌ترین زلزله هفته:')}\n"
        f"  • {b(f'{s_mag:.1f} ریشتر')} — {s_place}\n"
        f"  • عمق: {s_depth:.1f} کیلومتر | زمان: {s_time}\n\n"
        f"📍 {b('پرتکرارترین مناطق هفته:')}\n"
        f"{top_regions_text}\n\n"
        f"📡 منبع: USGS\n"
        f"──────────\n"
        f"🌐 {CHANNEL_HANDLE}"
    )


def send_report(img_buf: BytesIO, caption: str):
    url = f"{API_BASE}/sendPhoto"
    files = {"photo": ("weekly_map.png", img_buf, "image/png")}
    data = {"chat_id": CHAT_ID, "caption": caption}
    if PLATFORM != "bale":
        data["parse_mode"] = "HTML"

    resp = requests.post(url, data=data, files=files, timeout=35)
    if not resp.ok:
        print("خطا در ارسال عکس گزارش هفتگی:", resp.text)
    resp.raise_for_status()


def main():
    features, start_utc, end_utc = fetch_weekly_earthquakes()
    if not features:
        print("در ۷ روز گذشته زلزله‌ای با این آستانه ثبت نشده است.")
        return

    caption = build_report(features, start_utc, end_utc)
    img_buf = generate_world_map(features)
    send_report(img_buf, caption)
    print(f"گزارش هفتگی با موفقیت ارسال شد ({len(features)} زلزله).")


if __name__ == "__main__":
    main()
