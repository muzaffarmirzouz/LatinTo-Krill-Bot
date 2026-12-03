"""Kanal postlaridagi imlo/tinish belgisi xatolarini AI (Claude API) orqali tuzatish.

Xavfsizlik qoidasi: AI javobi shubhali bo'lsa (HTML teglar, havolalar, @mention,
#hashtag o'zgargan, matn juda qisqarib/uzayib ketgan yoki javob kesilgan) —
asl matn o'zgarishsiz qoldiriladi. Post hech qachon "buzilib" ketmasligi kerak.
"""
import asyncio
import logging
import os
import re

import aiohttp  # aiogram bilan birga o'rnatiladi

API_KEY = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
MODEL = (os.getenv("SPELL_MODEL") or "claude-haiku-5-5").strip()
API_URL = "https://api.anthropic.com/v1/messages"
TIMEOUT = 60
ENABLED = bool(API_KEY)

_log = logging.getLogger(__name__)

SYSTEM_PROMPT = """Sen Telegram kanal postlari uchun korrektorsan (o'zbek, rus, ingliz va boshqa tillar). Senga HTML formatlangan matn beriladi.

Vazifang — FAQAT xatolarni tuzatish:
- imlo (orfografiya) xatolari va harf xatolari (typo);
- tinish belgilari: nuqta, vergul, so'roq/undov belgisi, tire, qo'shtirnoq;
- gap boshi va nuqta/so'roq/undov belgisidan keyin katta harf;
- ortiqcha yoki yetishmayotgan bo'sh joylar (vergul va nuqtadan oldin bo'sh joy bo'lmaydi, keyin bo'ladi);
- o'zbek tilida tutuq belgisi va o'/g' harflarining to'g'ri yozilishi.

O'ZBEK KIRILL YOZUVI (alohida e'tibor ber):
- Ko'pchilik rus klaviaturasida yozadi va o'zbekcha harflarni tushirib qoldiradi. Ularni so'z ma'nosiga qarab tikla:
  к → қ (кишлок → қишлоқ, якин → яқин), г → ғ (тог → тоғ, богча → боғча),
  х → ҳ (хаёт → ҳаёт, шахар → шаҳар), у → ў (узбек → ўзбек, кул → қўл/кўл — kontekstga qarab).
- Rus tilidan o'zlashgan so'zlar kirillda asl shaklida yoziladi: цирк, акция, концерт, станция, объект, съезд.
- Tutuq belgisi kirillda ъ bilan: таъмир, маълумот, мўъжиза.
- Matn rus tilida bo'lsa, unga o'zbek harflarini qo'shma.

O'ZBEK LOTIN YOZUVI:
- o' va g' to'g'ri yozilsin (o‘/g‘ shakllari ham to'g'ri), q va k, h va x farqlansin:
  qishloq, yaqin, tog', shahar, hayot, xabar, o'zbek.
- Tutuq belgisi: ta'mir, ma'lumot.

QAT'IY QOIDALAR:
- Matn qaysi tilda va qaysi yozuvda (lotin/kirill) bo'lsa, o'shanda qoldir. Tarjima qilma, yozuvni almashtirma.
- Ma'noni, so'zlar tartibini, uslubni o'zgartirma. Qayta yozma, qisqartirma, qo'shimcha gap qo'shma.
- Ismlar, joy nomlari, brendlar, raqamlar, sanalar, narxlar, telefon raqamlarini o'zgartirma.
- HTML teglarni (<b>, <i>, <a href="...">, <u>, <s>, <code>, <pre>, <blockquote>, <tg-spoiler>, <tg-emoji ...>) aynan shu tartibda va o'zgarishsiz saqla.
- Havolalar (URL), @mention va #hashtag'larni o'zgarishsiz qoldir.
- Emojilar va qator ko'chirishlar (bo'sh qatorlar) o'z joyida qolsin.
- Xato bo'lmasa, matnni aynan o'zini qaytar.

Javob sifatida FAQAT tuzatilgan matnni qaytar — hech qanday izoh, sarlavha yoki qo'shtirnoqsiz."""

_TAG_RE = re.compile(r"<[^>]+>")
_PROTECTED_RE = re.compile(r"https?://\S+|www\.\S+|@\w{3,}|#\w+", re.UNICODE)


def _plain(html: str) -> str:
    return _TAG_RE.sub("", html)


def _is_safe(original: str, fixed: str) -> bool:
    if not fixed.strip():
        return False
    # HTML teglar aynan bir xil tartibda qolishi shart
    if _TAG_RE.findall(original) != _TAG_RE.findall(fixed):
        _log.warning("Imlo: AI HTML teglarni o'zgartirdi — rad etildi.")
        return False
    # Havola, @mention, #hashtag'lar saqlanishi shart
    for token in _PROTECTED_RE.findall(_plain(original)):
        token = token.rstrip(".,;:!?)»\"'")
        if token and token not in fixed:
            _log.warning("Imlo: '%s' yo'qoldi — rad etildi.", token)
            return False
    # Matn uzunligi keskin o'zgarmasligi kerak (qayta yozish/qisqartirish belgisi)
    a, b = len(_plain(original)), len(_plain(fixed))
    if a >= 20 and not (0.85 * a <= b <= 1.15 * a + 10):
        _log.warning("Imlo: uzunlik %s → %s o'zgardi — rad etildi.", a, b)
        return False
    return True


async def fix(html: str) -> "str | None":
    """Tuzatilgan matnni qaytaradi. Xato/shubhali javobda None (asl matn qoladi)."""
    if not ENABLED or not html.strip():
        return None
    payload = {
        "model": MODEL,
        "max_tokens": 8000,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": html}],
    }
    headers = {
        "x-api-key": API_KEY,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as s:
                async with s.post(API_URL, json=payload, headers=headers) as r:
                    data = await r.json(content_type=None)
                    if r.status in (429, 500, 502, 503, 529) and attempt == 0:
                        await asyncio.sleep(3)
                        continue
                    if r.status != 200:
                        _log.error("Imlo API xatosi %s: %s", r.status, str(data)[:300])
                        return None
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            _log.error("Imlo API'ga ulanib bo'lmadi: %s", e)
            if attempt == 0:
                continue
            return None
        if data.get("stop_reason") == "max_tokens":
            _log.warning("Imlo: javob kesildi — rad etildi.")
            return None
        fixed = "".join(
            part.get("text", "") for part in data.get("content", []) if part.get("type") == "text"
        ).strip()
        if not _is_safe(html, fixed):
            return None
        return fixed
    return None
