# /app/healthcheck.py
import os
import sys
import requests

def main():
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        return 1
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        r = requests.get(url, timeout=10)
        return 0 if r.ok else 1
    except Exception:
        return 1

if __name__ == "__main__":
    sys.exit(main())