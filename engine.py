#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
محرك ADB + مشغّل اللعبة التلقائي  (Lucky Unscrew Auto Engine v2.0)
==================================================================
المحرك ده هو «الإيد» بتاعة البوت: هو اللي بيكلم الموبايل عن طريق adb،
بياخد لقطات شاشة، بيضغط بالأحداث، بيكتب نص، وبيشغّل اللعبة بدالك.

مش محتاج تفتح الموبايل بنفسك — بس لازم:
  1) موبايل أندرويد عليه اللعبة + USB Debugging مفعّل (أو adb connect ip:5555)
  2) adb متثبّت على الجهاز اللي البوت شغّال عليه

كل الدوال blocking — البوت بيشغّلها في thread عشان ما يعلّقش.
"""

from __future__ import annotations

import os
import random
import re
import shlex
import shutil
import subprocess
import threading
import time
from datetime import datetime
from typing import Callable, Iterable, Optional

# ----------------------------- إعدادات افتراضية ----------------------------- #

DEFAULT_PKG = "com.miyi.luckyunscrew"

# أزرار المكافآت/الـ popups جوه اللعبة
TAP_WORDS = [
    "استلام", "استلم", "جمع", "احصل", "المطالبة", "متابعة", "التالي", "تخطي",
    "ابدأ", "العب", "لعب", "موافق", "حسنا", "حسنًا", "تم", "إغلاق", "اغلاق",
    "claim", "collect", "continue", "next", "play", "start", "ok", "got it",
    "close", "skip", "no thanks", "لاحقا", "لاحقًا", "×", "✕", "✖", "x",
]

# أزرار إغلاق الإعلانات (أولوية أعلى)
CLOSE_WORDS = [
    "إغلاق", "اغلاق", "تخطي", "تخطى", "إخفاء", "لا شكرا", "لا، شكرا",
    "close", "skip", "no thanks", "dismiss", "×", "✕", "✖", "x",
]

# أزرار شاشة تسجيل الدخول
LOGIN_WORDS = [
    "تسجيل الدخول", "دخول", "الدخول", "متابعة", "التالي", "إرسال", "ارسال",
    "تأكيد", "تحقق", "موافق", "حسنا", "حسنًا", "تم",
    "login", "log in", "sign in", "signin", "continue", "next", "send",
    "verify", "confirm", "submit", "ok", "done",
]

# باقات مش بتاعت اللعبة -> إعلانات أو نظام
SYSTEM_PKGS = {
    "com.android.vending", "com.google.android.gms", "com.google.android.gsf",
    "com.android.systemui", "com.android.settings", "com.google.android.packageinstaller",
}

# باقات شاشة الهوم
HOME_HINTS = ("launcher", "home", "miui.home", "oneui.home", "lawnchair", "nova")

# كل استدعاءات adb بتعدّي من القفل ده (خيط واحد بس بيكلم الموبايل)
_ADB_LOCK = threading.Lock()


# ------------------------------- أدوات مساعدة ------------------------------- #

def now_str() -> str:
    return datetime.now().strftime("%H:%M:%S")


def mask_phone(phone: Optional[str]) -> str:
    """إخفاء جزء من الرقم: 01012345678 -> 0101*****78"""
    p = re.sub(r"\D", "", phone or "")
    if len(p) < 6:
        return p or "—"
    return p[:4] + "*" * max(0, len(p) - 6) + p[-2:]


def fmt_dur(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, m, s = seconds // 3600, (seconds % 3600) // 60, seconds % 60
    if h:
        return f"{h}س {m}د"
    if m:
        return f"{m}د {s}ث"
    return f"{s}ث"


def looks_like(label: str, words: Iterable[str]) -> bool:
    low = (label or "").lower().strip()
    if not low:
        return False
    for w in words:
        wl = w.lower()
        if low == wl:
            return True
        if len(wl) > 2 and wl in low:
            return True
    return False


class AdbError(RuntimeError):
    """فشل في التواصل مع adb أو الموبايل."""


# --------------------------------- الموبايل --------------------------------- #

class Phone:
    """غلاف بسيط حوالين أوامر adb."""

    def __init__(self, serial: Optional[str] = None, adb_path: Optional[str] = None,
                 logger: Optional[Callable[[str], None]] = None):
        self.adb = adb_path or shutil.which("adb") or "adb"
        self.serial = serial or None
        self.log = logger or (lambda m: None)
        self.w, self.h = 1080, 2400

    # --- أساسيات ---
    def _cmd(self, *args: str) -> list[str]:
        base = [self.adb]
        if self.serial:
            base += ["-s", self.serial]
        return base + [str(a) for a in args]

    def run(self, *args: str, timeout: int = 30, binary: bool = False):
        """تنفيذ أمر adb. يرجع (rc, out, err) كنص، أو (rc, bytes, err) لو binary."""
        with _ADB_LOCK:
            try:
                p = subprocess.run(self._cmd(*args), capture_output=True, timeout=timeout)
            except FileNotFoundError:
                raise AdbError("adb مش متثبّت على الجهاز أو مش في الـ PATH")
            except subprocess.TimeoutExpired:
                return 124, (b"" if binary else ""), "timeout"
            if binary:
                return p.returncode, p.stdout, p.stderr.decode("utf-8", "ignore")
            return (p.returncode,
                    p.stdout.decode("utf-8", "ignore"),
                    p.stderr.decode("utf-8", "ignore"))

    def run_shell(self, command: str, timeout: int = 30, binary: bool = False):
        """تنفيذ أمر على shell الموبايل (بيدعم | و quotes)."""
        return self.run("shell", command, timeout=timeout, binary=binary)

    # --- الأجهزة ---
    def devices(self) -> list[tuple[str, str]]:
        """[(serial, state)] للأجهزة الموصولة."""
        rc, out, err = self.run("devices", timeout=20)
        if rc != 0:
            raise AdbError(err.strip() or "فشل تشغيل adb devices")
        items = []
        for line in out.splitlines()[1:]:
            line = line.strip()
            if not line or "\t" not in line:
                continue
            serial, state = line.split("\t", 1)
            items.append((serial.strip(), state.strip()))
        return items

    def connect(self, host: str) -> tuple[bool, str]:
        """توصيل موبايل بالواي فاي: adb connect ip:port"""
        rc, out, err = self.run("connect", host, timeout=25)
        text = (out + " " + err).strip()
        ok = rc == 0 and ("connected" in text or "already connected" in text)
        if ok and not self.serial:
            self.serial = host
        return ok, text

    def disconnect(self) -> None:
        if self.serial:
            self.run("disconnect", self.serial, timeout=15)
            self.serial = None

    def ensure(self) -> str:
        """يتأكد إن فيه جهاز جاهز، ويرجّع السيريال. يرمي AdbError لو مفيش."""
        devices = self.devices()
        ready = [s for s, st in devices if st == "device"]
        if self.serial and self.serial in ready:
            return self.serial
        if not self.serial and len(ready) == 1:
            self.serial = ready[0]
            return self.serial
        if not ready:
            unauth = [s for s, st in devices if st == "unauthorized"]
            if unauth:
                raise AdbError("الموبايل موصول بس لازم توافق على رسالة USB Debugging")
            raise AdbError("مفيش موبايل موصول — شغّل USB Debugging أو استخدم /connect ip:5555")
        raise AdbError("فيه أكتر من جهاز موصول — حدّد السيريال من /devices")

    # --- معلومات الشاشة ---
    def screen_size(self) -> tuple[int, int]:
        rc, out, _ = self.run("shell", "wm", "size", timeout=20)
        m = re.search(r"(\d+)x(\d+)", out or "")
        if m:
            self.w, self.h = int(m.group(1)), int(m.group(2))
        return self.w, self.h

    def foreground(self) -> Optional[str]:
        """اسم الباقة اللي في المقدمة."""
        cmd = "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'"
        rc, out, _ = self.run_shell(cmd, timeout=20)
        for key in ("mCurrentFocus", "mFocusedApp"):
            m = re.search(key + r"=Window\{[^}]*?\s([A-Za-z0-9_.]+)/", out or "")
            if m:
                return m.group(1)
        return None

    # --- تحكم ---
    def tap(self, x: int, y: int) -> None:
        self.run("shell", "input", "tap", str(int(x)), str(int(y)), timeout=25)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        self.run("shell", "input", "swipe", str(int(x1)), str(int(y1)),
                 str(int(x2)), str(int(y2)), str(int(ms)), timeout=25)

    def key(self, code: int) -> None:
        self.run("shell", "input", "keyevent", str(int(code)), timeout=20)

    def back(self) -> None:
        self.key(4)

    def home(self) -> None:
        self.key(3)

    def wake(self) -> None:
        """تصحيحة الشاشة لو مقفولة (KEYCODE_WAKEUP = 224)."""
        self.key(224)

    def launch(self, pkg: str) -> bool:
        rc, out, err = self.run("shell", "monkey", "-p", pkg,
                                "-c", "android.intent.category.LAUNCHER", "1", timeout=35)
        return rc == 0 and "No activities found" not in (out + err)

    def force_stop(self, pkg: str) -> None:
        self.run("shell", "am", "force-stop", pkg, timeout=20)

    # --- كتابة نص ---
    @staticmethod
    def _escape_input(text: str) -> str:
        """تهريب النص لأمر input text (المسافة = %s)."""
        out = []
        for ch in text:
            if ch == " ":
                out.append("%s")
            elif ch in "()<>|;&*\\~\"'`$#!?":
                out.append("\\" + ch)
            else:
                out.append(ch)
        return "".join(out)

    def type_text(self, text: str, enter: bool = False) -> bool:
        """كتابة نص في الخانة اللي عليها المؤشر. بيرجع True لو اتنفّذ."""
        text = (text or "").strip()
        if not text:
            return False
        ascii_only = all(ord(c) < 128 for c in text)
        ok = False
        if ascii_only:
            rc, _, _ = self.run("shell", "input", "text",
                                self._escape_input(text), timeout=25)
            ok = rc == 0
        if not ok:
            ok = self._paste_text(text)
        if ok and enter:
            time.sleep(0.4)
            self.key(66)
        return ok

    def _paste_text(self, text: str) -> bool:
        """لصق النص (بيحل مشكلة العربي)."""
        quoted = shlex.quote(text)
        rc, _, _ = self.run_shell(f"cmd clipboard set-text {quoted}", timeout=20)
        if rc == 0:
            time.sleep(0.3)
            self.key(279)          # KEYCODE_PASTE
            return True
        # بديل: لوحة مفاتيح ADBKeyboard متثبتة
        rc, _, _ = self.run_shell(
            f"am broadcast -a ADB_INPUT_TEXT --es msg {quoted}", timeout=20)
        return rc == 0

    # --- شاشة ---
    def screenshot(self, path: str) -> Optional[str]:
        """حفظ لقطة شاشة PNG، ويرجّع المسار."""
        rc, data, err = self.run("exec-out", "screencap", "-p", timeout=45, binary=True)
        if rc != 0 or not data:
            raise AdbError(f"فشل أخذ لقطة شاشة: {err or rc}")
        data = data.replace(b"\r\n", b"\n")
        if not data.startswith(b"\x89PNG"):
            raise AdbError("لقطة الشاشة تالفة (مش PNG)")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    # --- قراءة شجرة الواجهة ---
    def ui_nodes(self) -> list[tuple[str, int, int]]:
        """[(text, x, y)] من شجرة الـ UI."""
        self.run_shell("uiautomator dump /sdcard/_ui.xml >/dev/null 2>&1", timeout=35)
        rc, xml, _ = self.run_shell("cat /sdcard/_ui.xml", timeout=30)
        if not xml or "<" not in xml:
            return []
        nodes: list[tuple[str, int, int]] = []
        for tag in re.findall(r"<node[^>]*>", xml):
            txt = re.search(r'text="([^"]*)"', tag)
            desc = re.search(r'content-desc="([^"]*)"', tag)
            bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
            if not bounds:
                continue
            label = ((txt.group(1) if txt else "") + " " +
                     (desc.group(1) if desc else "")).strip()
            if not label:
                continue
            x1, y1, x2, y2 = map(int, bounds.groups())
            if x2 - x1 < 8 or y2 - y1 < 8:
                continue
            nodes.append((label, (x1 + x2) // 2, (y1 + y2) // 2))
        return nodes

    def click_text(self, words: Iterable[str], top_first: bool = False) -> Optional[str]:
        """يضغط أول عنصر نصه شبه كلمة من الكلمات. يرجّع النص اللي اتداس."""
        nodes = self.ui_nodes()
        hits = [n for n in nodes if looks_like(n[0], words)]
        if not hits:
            return None
        hits.sort(key=lambda n: (n[2], -n[1]) if top_first else (n[2], n[1]))
        label, x, y = hits[0]
        self.tap(x, y)
        return label

    def screen_text(self) -> str:
        return " ".join(n[0] for n in self.ui_nodes())


# ------------------------------ مشغّل اللعبة ------------------------------ #

class AutoPlayer:
    """بيشغّل اللعبة في thread منفصل، وبيوقف بأمر، وبيجمع إحصائيات."""

    def __init__(self, phone: Phone, cfg: dict,
                 on_log: Optional[Callable[[str], None]] = None,
                 on_finish: Optional[Callable[[dict], None]] = None):
        self.phone = phone
        self.cfg = cfg or {}
        self.on_log = on_log or (lambda m: None)
        self.on_finish = on_finish
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self.stats = {
            "running": False,
            "cycles": 0,
            "ads_closed": 0,
            "launches": 0,
            "started_at": None,
            "stopped_at": None,
            "error": None,
        }

    # --- واجهة ---
    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def log(self, msg: str) -> None:
        self.on_log(f"[{now_str()}] {msg}")

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return False
            self._stop.clear()
            self.stats.update({
                "running": True, "cycles": 0, "ads_closed": 0, "launches": 0,
                "started_at": time.time(), "stopped_at": None, "error": None,
            })
            self._thread = threading.Thread(target=self._run, daemon=True,
                                            name="auto-player")
            self._thread.start()
            return True

    def stop(self, wait: float = 8.0) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=wait)
        self.stats["running"] = False

    def snapshot(self) -> dict:
        s = dict(self.stats)
        s["running"] = self.running
        if s.get("started_at"):
            end = time.time() if s["running"] else (s.get("stopped_at") or time.time())
            s["elapsed"] = end - s["started_at"]
            s["left"] = max(0, self.cfg.get("minutes", 0) * 60 - s["elapsed"]) \
                if self.cfg.get("minutes", 0) else None
        else:
            s["elapsed"] = 0
            s["left"] = None
        return s

    # --- الحلقة ---
    def _run(self) -> None:
        cfg = self.cfg
        pkg = cfg.get("pkg") or DEFAULT_PKG
        delay = float(cfg.get("delay", 0.45))
        taps_min = max(1, int(cfg.get("taps_min", 3)))
        taps_max = max(taps_min, int(cfg.get("taps_max", 8)))
        popup_every = int(cfg.get("popup_every", 6))
        minutes = float(cfg.get("minutes", 0) or 0)
        dry = bool(cfg.get("dry_run", False))

        self.log("=" * 40)
        self.log(f"▶️ بدء التشغيل | {pkg} | {'بلا حد' if minutes <= 0 else f'{minutes:g} دقيقة'}"
                 + (" | معاينة" if dry else ""))

        try:
            serial = self.phone.ensure()
            w, h = self.phone.screen_size()
            self.log(f"الجهاز: {serial} | الشاشة {w}x{h}")
            self.phone.wake()
            self.phone.launch(pkg)
            self.stats["launches"] += 1
            time.sleep(4)

            end_at = time.time() + minutes * 60 if minutes > 0 else None
            cycle = 0
            misses = 0

            while not self._stop.is_set():
                if end_at and time.time() >= end_at:
                    self.log("خلص الوقت المحدد ✅")
                    break
                cycle += 1
                self.stats["cycles"] = cycle
                pkg_now = self.phone.foreground()

                if pkg_now is None:
                    self.log("مش قادر أقرأ الشاشة -> رجّع اللعبة")
                    self._relaunch(pkg)
                    continue

                if pkg_now != pkg:
                    misses += 1
                    self.log(f"برة اللعبة ({pkg_now}) -> محاولة إغلاق")
                    self._handle_foreign(pkg, dry)
                    self.stats["ads_closed"] += 1
                    time.sleep(1.0)
                    if misses >= 4:
                        self._relaunch(pkg)
                        misses = 0
                    continue
                misses = 0

                if popup_every and cycle % popup_every == 0:
                    if self._handle_popup(dry):
                        continue

                self._play(w, h, taps_min, taps_max, delay, dry)

                left = ""
                if end_at:
                    left = f" | فاضل {fmt_dur(end_at - time.time())}"
                self.log(f"دورة {cycle} شغالة | إعلانات {self.stats['ads_closed']}{left}")

        except AdbError as e:
            self.stats["error"] = str(e)
            self.log(f"❌ خطأ: {e}")
        except Exception as e:  # noqa: BLE001
            self.stats["error"] = f"{type(e).__name__}: {e}"
            self.log(f"❌ خطأ غير متوقع: {type(e).__name__}: {e}")
        finally:
            self.stats["running"] = False
            self.stats["stopped_at"] = time.time()
            self.log(f"⏹️ توقف | دورات {self.stats['cycles']} | "
                     f"إعلانات {self.stats['ads_closed']}")
            if self.on_finish:
                try:
                    self.on_finish(self.snapshot())
                except Exception:  # noqa: BLE001
                    pass

    # --- خطوات اللعب ---
    def _relaunch(self, pkg: str) -> None:
        self.phone.wake()
        self.phone.launch(pkg)
        self.stats["launches"] += 1
        time.sleep(4)

    def _handle_foreign(self, pkg: str, dry: bool) -> None:
        cur = self.phone.foreground() or ""
        if any(h in cur for h in HOME_HINTS):
            self.log("شاشة رئيسية -> رجّع اللعبة")
            self.phone.launch(pkg)
            time.sleep(4)
            return

        label = self.phone.click_text(CLOSE_WORDS, top_first=True)
        if label and not dry:
            self.log(f"  قفلت إعلان: '{label}'")
            time.sleep(1.5)
            return
        if label and dry:
            self.log(f"  [معاينة] هضغط '{label}'")
            return

        self.log("  مفيش زرار واضح -> رجوع")
        self.phone.back()
        time.sleep(1.2)
        w, h = self.phone.w, self.phone.h
        for x, y in random.sample([(w - 60, 100), (60, 100),
                                   (w - 60, h - 120), (w // 2, h - 90)], 2):
            if not dry:
                self.phone.tap(x, y)
            time.sleep(0.7)

    def _handle_popup(self, dry: bool) -> bool:
        label = self.phone.click_text(TAP_WORDS)
        if not label:
            return False
        self.log(f"  بوب-أب: '{label}' -> ضغط")
        time.sleep(1.2)
        return True

    def _play(self, w: int, h: int, taps_min: int, taps_max: int,
              delay: float, dry: bool) -> None:
        top = int(h * 0.12)
        bottom = int(h * 0.86)
        for _ in range(random.randint(taps_min, taps_max)):
            if self._stop.is_set():
                return
            x = random.randint(int(w * 0.06), int(w * 0.94))
            y = random.randint(top, bottom)
            if not dry:
                self.phone.tap(x, y)
            time.sleep(random.uniform(delay * 0.5, delay * 1.4))


# ---------------------------- مساعد تسجيل الدخول ---------------------------- #

class LoginHelper:
    """خطوات تسجيل الدخول على الحساب (فتح التطبيق → رقم → OTP)."""

    def __init__(self, phone: Phone, pkg: str = DEFAULT_PKG,
                 logger: Optional[Callable[[str], None]] = None):
        self.phone = phone
        self.pkg = pkg
        self.log = logger or (lambda m: None)

    def open_app(self) -> bool:
        self.phone.wake()
        ok = self.phone.launch(self.pkg)
        time.sleep(4.5)
        self.log("فتحت التطبيق" if ok else "التطبيق مش عايز يفتح")
        return ok

    def smart_tap(self) -> Optional[str]:
        """يدوّر على زرار متابعة/دخول/إرسال ويضغطه."""
        label = self.phone.click_text(LOGIN_WORDS)
        if label:
            self.log(f"ضغطت '{label}'")
            time.sleep(1.5)
        return label

    def type_phone(self, phone_number: str) -> bool:
        ok = self.phone.type_text(phone_number)
        self.log(f"كتبت الرقم ({mask_phone(phone_number)})" if ok else "فشلت كتابة الرقم")
        if ok:
            time.sleep(0.8)
            self.smart_tap()
        return ok

    def type_code(self, code: str) -> bool:
        ok = self.phone.type_text(code)
        self.log("كتبت الكود" if ok else "فشلت كتابة الكود")
        if ok:
            time.sleep(0.6)
            self.smart_tap()
        return ok

    def type_password(self, password: str) -> bool:
        ok = self.phone.type_text(password, enter=True)
        self.log("كتبت كلمة المرور" if ok else "فشلت كتابة كلمة المرور")
        return ok

    def logged_in(self) -> Optional[bool]:
        """تخمين حالة تسجيل الدخول من نص الشاشة (None = مش متأكد)."""
        try:
            text = self.phone.screen_text().lower()
        except AdbError:
            return None
        if not text.strip():
            return None
        out_words = ["تسجيل الخروج", "خروج", "حسابي", "الملف الشخصي",
                     "logout", "log out", "sign out", "profile", "my account"]
        in_words = ["تسجيل الدخول", "دخول", "login", "log in", "sign in",
                    "رقم الهاتف", "phone number", "كود التحقق", "otp"]
        if any(w in text for w in out_words):
            return True
        if any(w in text for w in in_words):
            return False
        return None

    def screenshot(self, path: str) -> Optional[str]:
        try:
            return self.phone.screenshot(path)
        except AdbError as e:
            self.log(f"لقطة الشاشة فشلت: {e}")
            return None
