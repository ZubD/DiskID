"""Запускач для PyInstaller і для запуску з вихідних кодів: python diskid_app.py"""
import sys

from diskid.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
