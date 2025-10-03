"""
Utility functions for Whisper IVR system.

This module contains common helper functions used across the system.
"""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import hashlib

# Global constants
CLINIC_TZ = "Europe/Prague"
TURNOVER_MIN = 20
LOOKAHEAD_DAYS = 30

# Regex patterns
_re = re.compile

# Diacritic stripping for Czech text
def _strip_diacritics(text: str) -> str:
    """Remove Czech diacritics for flexible text matching."""
    replacements = {
        'á': 'a', 'č': 'c', 'ď': 'd', 'é': 'e', 'ě': 'e', 'í': 'i', 'ň': 'n',
        'ó': 'o', 'ř': 'r', 'š': 's', 'ť': 't', 'ú': 'u', 'ů': 'u', 'ý': 'y', 'ž': 'z',
        'Á': 'A', 'Č': 'C', 'Ď': 'D', 'É': 'E', 'Ě': 'E', 'Í': 'I', 'Ň': 'N',
        'Ó': 'O', 'Ř': 'R', 'Š': 'S', 'Ť': 'T', 'Ú': 'U', 'Ů': 'U', 'Ý': 'Y', 'Ž': 'Z'
    }
    for accented, plain in replacements.items():
        text = text.replace(accented, plain)
    return text

# Number word mappings
_DEF_NUM_WORDS_CS = {
    "nula": 0, "jedna": 1, "jednu": 1, "jeden": 1, "dva": 2, "dvě": 2, "tři": 3,
    "čtyři": 4, "pět": 5, "šest": 6, "sedm": 7, "osm": 8, "devět": 9, "deset": 10,
    "jedenáct": 11, "dvanáct": 12, "třináct": 13, "čtrnáct": 14, "patnáct": 15,
    "šestnáct": 16, "sedmnáct": 17, "osmnáct": 18, "devatenáct": 19, "dvacet": 20,
    "dvacet jedna": 21, "dvacet dva": 22, "dvacet tři": 23, "dvacet čtyři": 24,
    "dvacet pět": 25, "dvacet šest": 26, "dvacet sedm": 27, "dvacet osm": 28,
    "dvacet devět": 29, "třicet": 30, "třicet jedna": 31, "třicet dva": 32,
    "třicet tři": 33, "třicet čtyři": 34, "třicet pět": 35, "třicet šest": 36,
    "třicet sedm": 37, "třicet osm": 38, "třicet devět": 39, "čtyřicet": 40,
    "čtyřicet jedna": 41, "čtyřicet dva": 42, "čtyřicet tři": 43, "čtyřicet čtyři": 44,
    "čtyřicet pět": 45, "čtyřicet šest": 46, "čtyřicet sedm": 47, "čtyřicet osm": 48,
    "čtyřicet devět": 49, "padesát": 50, "padesát jedna": 51, "padesát dva": 52,
    "padesát tři": 53, "padesát čtyři": 54, "padesát pět": 55, "padesát šest": 56,
    "padesát sedm": 57, "padesát osm": 58, "padesát devět": 59
}

_DEF_NUM_WORDS_EN = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "twenty one": 21, "twenty two": 22,
    "twenty three": 23, "twenty four": 24, "twenty five": 25, "twenty six": 26,
    "twenty seven": 27, "twenty eight": 28, "twenty nine": 29, "thirty": 30,
    "thirty one": 31, "thirty two": 32, "thirty three": 33, "thirty four": 34,
    "thirty five": 35, "thirty six": 36, "thirty seven": 37, "thirty eight": 38,
    "thirty nine": 39, "forty": 40, "forty one": 41, "forty two": 42, "forty three": 43,
    "forty four": 44, "forty five": 45, "forty six": 46, "forty seven": 47,
    "forty eight": 48, "forty nine": 49, "fifty": 50, "fifty one": 51, "fifty two": 52,
    "fifty three": 53, "fifty four": 54, "fifty five": 55, "fifty six": 56,
    "fifty seven": 57, "fifty eight": 58, "fifty nine": 59
}

# Ordinal number mappings
_DEF_ORD_CS = {
    "první": 1, "druhý": 2, "třetí": 3, "čtvrtý": 4, "pátý": 5, "šestý": 6,
    "sedmý": 7, "osmý": 8, "devátý": 9, "desátý": 10, "jedenáctý": 11, "dvanáctý": 12
}

_DEF_ORD_EN = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12
}

# Time conversion helpers
def _to_24h(hour: int, ampm: str) -> int:
    """Convert 12-hour format to 24-hour format."""
    if ampm.startswith('p') and hour != 12:
        return hour + 12
    elif ampm.startswith('a') and hour == 12:
        return 0
    return hour

# TTS cache key generation
def tts_cache_key(text: str, lang: str, cache_dir: Path) -> Path:
    """Generate cache key for TTS audio files."""
    h = hashlib.sha1((lang + "\n" + text).encode("utf-8")).hexdigest()
    return cache_dir / f"{h}.mp3"

# Debug logging
def debug_log(message: str, prefix: str = "🐛"):
    """Print debug messages with consistent formatting."""
    timestamp = datetime.now().strftime("[%d.%m.%Y, %H:%M:%S]")
    print(f"{timestamp} {prefix} {message}")

# Phone number cleaning
def clean_phone_number(phone: str) -> str:
    """Clean phone number by removing WhatsApp prefix and formatting."""
    if phone.startswith("whatsapp:"):
        phone = phone.replace("whatsapp:", "")
    return phone.strip()

# Date/time formatting helpers
def format_when_sms(dt: datetime, lang: str) -> str:
    """Format datetime for SMS/WhatsApp display."""
    if lang.startswith("cs"):
        return dt.strftime("%d.%m.%Y v %H:%M")
    else:
        return dt.strftime("%d.%m.%Y at %H:%M")

def format_when_voice(dt: datetime, lang: str) -> str:
    """Format datetime for voice response."""
    if lang.startswith("cs"):
        return dt.strftime("%d. %B %Y v %H:%M")
    else:
        return dt.strftime("%B %d, %Y at %H:%M")
