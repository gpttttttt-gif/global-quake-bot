import os
from collections import Counter
from datetime import datetime, timezone, timedelta
from io import BytesIO
import requests
from PIL import ImageDraw

BOT_TOKEN = os.environ["BOT_TOKEN"].strip()
CHAT_ID = os.environ["CHAT_ID"].strip()
PLATFORM = os.environ.get("PLATFORM", "telegram").strip().lower()  # "telegram" یا "bale"
MIN_MAGNITUDE = float(os.environ.get("MIN_MAGNITUDE", "4.0"))

API_BASE = (
    f"https://tapi.bale.ai/bot{BOT_TOKEN}"
    if PLATFORM == "bale"
    else f"https://api.telegram.org/bot{BOT_TOKEN}"
)

USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
TEHRAN_TZ = timezone(timedelta(hours=3, minutes=30))


def b(text: str) -> str:
    """بولد کردن متن متناسب با فرمت تلگرام یا بله"""
    return f"*{text}*" if PLATFORM == "bale" else f"<b>{text}</b>"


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

    # مرتب‌سازی از کوچک به بزرگ تا زلزله‌های شدیدتر روی بقیه دیده شوند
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

    # افزودن راهنمای رنگ مینیمال در گوشه پایین-چپ نقشه
    draw = ImageDraw.Draw(image, "RGBA")
    draw.rounded_rectangle((16, 514, 290, 546), radius=8, fill=(20, 24, 30, 200))

    legend_items = [
        (30, "#D32F2F", "M6.0+"),
        (115, "#F57C00", "M5.0-5.9"),
        (212, "#FBC02D", "M4.0-4.9"),
    ]
    for x, color, label in legend_items:
        draw.ellipse((x, 524, x + 12, 536), fill=color)
        draw.text((x + 18, 524), label, fill=(255, 255, 255, 245))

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
        f"📡 منبع: USGS"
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