"""Перевіряє діагностичні звіти, створені в CI: python tools/check_diag.py diag-*.txt

Звіт вважається коректним, якщо він не порожній, містить розпізнані диски
і не містить збоїв самої програми (позначка «ПОМИЛКА»).
"""
import glob
import sys


def check(path: str) -> bool:
    with open(path, encoding="utf-8-sig") as f:
        text = f.read()
    problems = []
    if "===== 2. Розпізнані носії =====" not in text:
        problems.append("немає розділу «Розпізнані носії»")
    if "Серійний номер:" not in text:
        problems.append("не розпізнано жодного диска")
    if "ПОМИЛКА" in text:
        problems.append("є збої програми (ПОМИЛКА)")
    status = "OK" if not problems else "ПРОБЛЕМИ: " + "; ".join(problems)
    print("%s: %s (%d символів)" % (path, status, len(text)))
    if problems:
        print(text[:20000])
    return not problems


def _utf8_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def main(argv) -> int:
    _utf8_stdout()
    paths = [p for pattern in argv for p in glob.glob(pattern)]
    if not paths:
        print("Звіти не знайдено:", argv)
        return 1
    results = [check(p) for p in paths]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
