"""Генерує значок програми (assets/icon.png, .ico, .icns) і diskid/icon.py.

Потрібен Pillow: pip install pillow. Запуск: python tools/make_icon.py
"""
import base64
import io
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")


def draw(size: int = 1024) -> Image.Image:
    s = size / 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([40 * s, 40 * s, 984 * s, 984 * s], radius=200 * s, fill=(31, 79, 140))
    # корпус флеш-накопичувача
    d.rounded_rectangle([300 * s, 330 * s, 724 * s, 900 * s], radius=70 * s, fill=(245, 247, 250))
    # роз'єм USB
    d.rectangle([370 * s, 130 * s, 654 * s, 340 * s], fill=(200, 208, 218))
    d.rectangle([425 * s, 190 * s, 485 * s, 250 * s], fill=(31, 79, 140))
    d.rectangle([539 * s, 190 * s, 599 * s, 250 * s], fill=(31, 79, 140))
    # «штрихкод» серійного номера
    x = 360
    for w in (22, 10, 30, 12, 18, 10, 26, 14, 10, 24, 12, 20):
        d.rectangle([x * s, 560 * s, (x + w) * s, 800 * s], fill=(31, 79, 140))
        x += w + 12
    d.rounded_rectangle([360 * s, 440 * s, 664 * s, 500 * s], radius=20 * s, fill=(46, 125, 50))
    return img


def main():
    os.makedirs(ASSETS, exist_ok=True)
    big = draw(1024)
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(ASSETS, "icon.png"))
    big.save(os.path.join(ASSETS, "icon.ico"),
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    try:
        big.save(os.path.join(ASSETS, "icon.icns"))
    except Exception as exc:  # запис ICNS підтримується не всіма збірками Pillow
        print("icon.icns не створено:", exc)
    buf = io.BytesIO()
    big.resize((64, 64), Image.LANCZOS).save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]
    with open(os.path.join(ROOT, "diskid", "icon.py"), "w", encoding="utf-8") as f:
        f.write('"""Значок вікна (PNG 64x64 у base64). Згенеровано tools/make_icon.py."""\n\n')
        f.write("ICON_PNG = (\n")
        for ln in lines:
            f.write('    "%s"\n' % ln)
        f.write(")\n")
    print("Готово:", os.listdir(ASSETS))


if __name__ == "__main__":
    main()
