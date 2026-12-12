#!/usr/bin/env bash
# تشغيل بوت التحكم في اللعبة
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "📦 بنزّل المتطلبات أول مرة..."
  python3 -m venv .venv
fi

# shellcheck disable=SC1091
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt

if ! command -v adb >/dev/null 2>&1; then
  echo "⚠️ adb مش متثبّت. ثبّته بالأمر:"
  echo "   sudo apt update && sudo apt install -y android-tools-adb"
fi

echo "🚀 تشغيل البوت..."
exec python3 bot.py
