# -*- coding: utf-8 -*-
"""
Medik IVR — Calendar‑first Appointment Booking (Clean v4)

Core: Google Calendar booking + Google TTS audio + SMS confirmation
- Languages: Czech (cs‑CZ) and English (en‑US) — auto detect on first utterance
- Slot engine: pulls real free slots from Google Calendar (working hours, duration+turnover)
- Booking: creates event into a chosen calendar with colorId + extendedProperties
- SMS: toggleable via ENABLE_MESSAGING environment variable
- Slot consolidation: toggleable via CONSOLIDATE_SLOTS environment variable
  - When enabled, prefers earlier slots when adjacent slots are available
  - Helps create cohesive working days by avoiding gaps
- WhatsApp: toggleable via ENABLE_WHATSAPP environment variable
  - Same flows as voice calls but via WhatsApp messaging
  - Persistent chat sessions with state management
"""

from __future__ import annotations
import os, time, threading, hashlib, unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

from flask import Flask, request, Response, redirect
from werkzeug.middleware.proxy_fix import ProxyFix
from twilio.twiml.voice_response import VoiceResponse
from twilio.rest import Client as TwilioClient
from dotenv import load_dotenv
import yaml

# OpenAI Whisper
from openai import OpenAI

# Google TTS
from google.cloud import texttospeech

# Google Calendar adapter
from adapters.calendar.google_adapter import (
    start_oauth_flow,
    finish_oauth_flow,
    have_google_token,
    GoogleAdapter,
)

# ─────────────────────────────────────────────────────────────────────────────
# Bootstrap
load_dotenv(override=True)
app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

OPENAI_KEY = os.getenv("OPENAI_API_KEY")
openai_client = OpenAI(api_key=OPENAI_KEY) if OPENAI_KEY else None

TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_FROM = os.getenv("TWILIO_PHONE_NUMBER")
twilio_client = TwilioClient(TWILIO_SID, TWILIO_AUTH) if TWILIO_SID and TWILIO_AUTH else None

# WhatsApp Configuration
WHATSAPP_ENABLED = os.getenv("ENABLE_WHATSAPP", "false").lower() in ("1", "true", "yes")
WHATSAPP_FROM = os.getenv("WHATSAPP_FROM_NUMBER")  # Your Twilio WhatsApp number
WHATSAPP_WEBHOOK_SECRET = os.getenv("WHATSAPP_WEBHOOK_SECRET", "default_secret")

BUSINESS_ID = os.getenv("BUSINESS_ID", "dentist")
CLINIC_TZ = os.getenv("TZ", "Europe/Prague")
LOOKAHEAD_DAYS = int(os.getenv("SLOT_LOOKAHEAD_DAYS", "7"))
TURNOVER_MIN = int(os.getenv("TURNOVER_MIN", "5"))
CONSOLIDATE_SLOTS = os.getenv("CONSOLIDATE_SLOTS", "false").lower() in ("1", "true", "yes")
MAX_GAP_HOURS = float(os.getenv("MAX_GAP_HOURS", "1.0"))  # Maximum gap size in hours

# Messaging cost control — read from environment to respect .env
def messaging_enabled() -> bool:
    # Supports both keys for convenience
    env_value = os.getenv("ENABLE_MESSAGING") or os.getenv("ENABLED_MESSAGES")
    result = (env_value or "false").lower() in ("1","true","yes")
    print(f"🔍 Messaging check: ENABLE_MESSAGING='{os.getenv('ENABLE_MESSAGING')}', ENABLED_MESSAGES='{os.getenv('ENABLED_MESSAGES')}', result={result}")
    return result

# TTS cache
TTS_CACHE_DIR = Path(os.getenv("TTS_CACHE_DIR", "static/tts_cache"))
TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Allow dev insecure transport to avoid OAuth http/https confusion behind ngrok
if os.getenv("ALLOW_INSECURE_OAUTH", "1") in ("1","true","True"):
    os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

print(f"🏁 Boot — BUSINESS_ID={BUSINESS_ID}, TZ={CLINIC_TZ}")
print(f"✉️ Messaging enabled: {messaging_enabled()}")
print(f"📱 WhatsApp enabled: {WHATSAPP_ENABLED}")
print(f"🔗 Slot consolidation: {CONSOLIDATE_SLOTS} (max gap: {MAX_GAP_HOURS}h)")

# Debug environment variables
print(f"🔍 Environment check:")
print(f"   CONSOLIDATE_SLOTS env: '{os.getenv('CONSOLIDATE_SLOTS')}'")
print(f"   MAX_GAP_HOURS env: '{os.getenv('MAX_GAP_HOURS')}'")
print(f"   ENABLE_MESSAGING env: '{os.getenv('ENABLE_MESSAGING')}'")
print(f"   ENABLE_WHATSAPP env: '{os.getenv('ENABLE_WHATSAPP')}'")
print(f"   WHATSAPP_FROM_NUMBER env: '{os.getenv('WHATSAPP_FROM_NUMBER')}'")
print(f"   .env file location: {Path('.env').absolute()}")
print(f"   .env file exists: {Path('.env').exists()}")

# Check if .env file is being loaded
if Path('.env').exists():
    print(f"   .env file content preview:")
    with open('.env', 'r') as f:
        lines = f.readlines()
        for line in lines[:10]:  # Show first 10 lines
            if line.strip() and not line.strip().startswith('#'):
                print(f"     {line.strip()}")
        if len(lines) > 10:
            print(f"     ... and {len(lines) - 10} more lines")
DEBUG = os.getenv("DEBUG", "1").lower() in ("1","true","yes")
def dbg(msg: str):
    if DEBUG:
        print(f"🐛 {msg}", flush=True)

# ─────────────────────────────────────────────────────────────────────────────
# Config & templates
CONFIG_SLOT_TYPES = Path("config/slot_types.yml")

def load_business_cfg(business_id: str) -> dict:
    try:
        data = yaml.safe_load(CONFIG_SLOT_TYPES.read_text(encoding="utf-8"))
        return data[business_id]
    except Exception as e:
        print(f"❌ slot_types load error: {e}")
        return None

try:
    messages_file = Path("messages.yml")
    print(f"📁 Loading messages from: {messages_file.absolute()}")
    print(f"📁 File exists: {messages_file.exists()}")
    
    if messages_file.exists():
        content = messages_file.read_text(encoding="utf-8")
        print(f"📄 File content length: {len(content)} characters")
        print(f"📄 First 200 chars: {content[:200]}")
        
        parsed = yaml.safe_load(content)
        print(f"📋 Parsed YAML keys: {list(parsed.keys()) if parsed else 'None'}")
        
        sms_templates = parsed.get("sms", {}) if parsed else {}
        print(f"📋 SMS templates: {list(sms_templates.keys())}")
        print(f"📋 Booking templates: {list(sms_templates.get('booking', {}).keys())}")
    else:
        print("❌ messages.yml file not found!")
        sms_templates = {}
except Exception as e:
    print(f"❌ messages.yml load error: {e}")
    import traceback
    traceback.print_exc()
    sms_templates = {}

VOICE_CS = os.getenv("TTS_VOICE_CS", "cs-CZ-Standard-A")
VOICE_EN = os.getenv("TTS_VOICE_EN", "en-US-Standard-C")
TTS_RATE = float(os.getenv("TTS_SPEAKING_RATE", "0.95"))
TTS_PITCH = float(os.getenv("TTS_PITCH", "-2.0"))
try:
    from google.cloud import texttospeech
    tts_client = texttospeech.TextToSpeechClient()
except Exception as _e:
    tts_client = None
    print(f"⚠️ Google TTS unavailable: {_e}", flush=True)

def _tts_cache_key(text: str, lang: str) -> Path:
    h = hashlib.sha1((lang + "\n" +
     text).encode("utf-8")).hexdigest()
    return TTS_CACHE_DIR / f"{h}.mp3"

def synth_tts(text: str, lang: str) -> str | None:
    """Return a URL path to an MP3 we can <Play> from Twilio, or None on fallback."""
    if not tts_client:
        return None
    out_path = _tts_cache_key(text, lang)
    if out_path.exists():
        return f"/static/tts_cache/{out_path.name}"
    voice_name = VOICE_CS if lang.startswith("cs") else VOICE_EN
    # Use SSML when caller passes <speak> ... allow plain text otherwise
    is_ssml = text.strip().startswith("<speak>")
    input_cfg = texttospeech.SynthesisInput(ssml=text) if is_ssml else texttospeech.SynthesisInput(text=text)
    voice_cfg = texttospeech.VoiceSelectionParams(
        language_code="cs-CZ" if lang.startswith("cs") else "en-US",
        name=voice_name,
    )
    audio_cfg = texttospeech.AudioConfig(
        audio_encoding=texttospeech.AudioEncoding.MP3,
        speaking_rate=TTS_RATE,
        pitch=TTS_PITCH,
    )
    audio = tts_client.synthesize_speech(input=input_cfg, voice=voice_cfg, audio_config=audio_cfg)
    out_path.write_bytes(audio.audio_content)
    return f"/static/tts_cache/{out_path.name}"

def speak(resp: VoiceResponse, text: str, lang: str):
    url = synth_tts(text, lang)
    if url:
        resp.play(url)
    else:
        # Fallback to Twilio if TTS isn't available
        resp.say(text, language=("cs-CZ" if lang.startswith("cs") else "en-US"))

# ─────────────────────────────────────────────────────────────────────────────
# Enhanced time formatting for Czech and English
_WEEKDAYS_CS = ["pondělí","úterý","středa","čtvrtek","pátek","sobota","neděle"]
_WEEKDAYS_EN = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]

MONTHS_CS = ["", "ledna", "února", "března", "dubna", "května", "června", "července", "srpna", "září", "října", "listopadu", "prosince"]

# Czech number words for time formatting
CZECH_NUMBERS = {
    0: "nula", 1: "jedna", 2: "dva", 3: "tři", 4: "čtyři", 5: "pět", 6: "šest", 7: "sedm", 8: "osm", 9: "devět", 10: "deset",
    11: "jedenáct", 12: "dvanáct", 13: "třináct", 14: "čtrnáct", 15: "patnáct", 16: "šestnáct", 17: "sedmnáct", 18: "osmnáct", 19: "devatenáct", 20: "dvacet",
    21: "dvacet jedna", 22: "dvacet dva", 23: "dvacet tři", 24: "dvacet čtyři", 25: "dvacet pět", 26: "dvacet šest", 27: "dvacet sedm", 28: "dvacet osm", 29: "dvacet devět",
    30: "třicet", 31: "třicet jedna", 32: "třicet dva", 33: "třicet tři", 34: "třicet čtyři", 35: "třicet pět", 36: "třicet šest", 37: "třicet sedm", 38: "třicet osm", 39: "třicet devět",
    40: "čtyřicet", 41: "čtyřicet jedna", 42: "čtyřicet dva", 43: "čtyřicet tři", 44: "čtyřicet čtyři", 45: "čtyřicet pět", 46: "čtyřicet šest", 47: "čtyřicet sedm", 48: "čtyřicet osm", 49: "čtyřicet devět",
    50: "padesát", 51: "padesát jedna", 52: "padesát dva", 53: "padesát tři", 54: "padesát čtyři", 55: "padesát pět", 56: "padesát šest", 57: "padesát sedm", 58: "padesát osm", 59: "padesát devět"
}

def _czech_ordinal(num: int) -> str:
    """Convert number to Czech ordinal (1st, 2nd, 3rd, etc.)."""
    if num == 1:
        return "první"
    elif num == 2:
        return "druhý"
    elif num == 3:
        return "třetí"
    elif num == 4:
        return "čtvrtý"
    elif num == 5:
        return "pátý"
    else:
        return f"{num}."

def _czech_time_format(hour: int, minute: int) -> str:
    """Format time in Czech natural language (e.g., "ve čtrnáct třicet")"""
    if minute == 0:
        if hour == 0:
            return "o půlnoci"
        elif hour == 12:
            return "ve dvanáct hodin"  # Changed from "v poledne" to "ve dvanáct hodin"
        else:
            return f"v {CZECH_NUMBERS[hour]} hodin"
    else:
        hour_str = CZECH_NUMBERS[hour]
        # For minutes, use proper Czech time format
        if minute == 5:
            minute_str = "pět"
        elif minute == 10:
            minute_str = "deset"
        elif minute == 15:
            minute_str = "čtvrt"
        elif minute == 20:
            minute_str = "dvacet"
        elif minute == 25:
            minute_str = "pětadvacet"
        elif minute == 30:
            minute_str = "třicet"
        elif minute == 35:
            minute_str = "pětadvacet"
        elif minute == 40:
            minute_str = "dvacet"
        elif minute == 45:
            minute_str = "čtvrt"
        elif minute == 50:
            minute_str = "deset"
        elif minute == 55:
            minute_str = "pět"
        else:
            minute_str = CZECH_NUMBERS[minute]
        
        return f"v {hour_str} {minute_str}"

def _czech_date_format(dt: datetime) -> str:
    """Format date in Czech natural language (e.g., "dvacátého pátého srpna")"""
    day = dt.day
    month = dt.month
    
    # Czech ordinal numbers for days
    if day == 1:
        day_str = "prvního"
    elif day == 2:
        day_str = "druhého"
    elif day == 3:
        day_str = "třetího"
    elif day == 4:
        day_str = "čtvrtého"
    elif day == 5:
        day_str = "pátého"
    elif day == 6:
        day_str = "šestého"
    elif day == 7:
        day_str = "sedmého"
    elif day == 8:
        day_str = "osmého"
    elif day == 9:
        day_str = "devátého"
    elif day == 10:
        day_str = "desátého"
    elif day == 11:
        day_str = "jedenáctého"
    elif day == 12:
        day_str = "dvanáctého"
    elif day == 13:
        day_str = "třináctého"
    elif day == 14:
        day_str = "čtrnáctého"
    elif day == 15:
        day_str = "patnáctého"
    elif day == 16:
        day_str = "šestnáctého"
    elif day == 17:
        day_str = "sedmnáctého"
    elif day == 18:
        day_str = "osmnáctého"
    elif day == 19:
        day_str = "devatenáctého"
    elif day == 20:
        day_str = "dvacátého"
    elif day == 21:
        day_str = "dvacátého prvního"
    elif day == 22:
        day_str = "dvacátého druhého"
    elif day == 23:
        day_str = "dvacátého třetího"
    elif day == 24:
        day_str = "dvacátého čtvrtého"
    elif day == 25:
        day_str = "dvacátého pátého"
    elif day == 26:
        day_str = "dvacátého šestého"
    elif day == 27:
        day_str = "dvacátého sedmého"
    elif day == 28:
        day_str = "dvacátého osmého"
    elif day == 29:
        day_str = "dvacátého devátého"
    elif day == 30:
        day_str = "třicátého"
    elif day == 31:
        day_str = "třicátého prvního"
    else:
        day_str = str(day)
    
    month_str = MONTHS_CS[month]
    return f"{day_str} {month_str}"  # Removed year

def format_when(dt: datetime, lang: str) -> str:
    """Format datetime in natural language for the specified language."""
    local = dt.astimezone(ZoneInfo(CLINIC_TZ))
    wd = local.weekday()
    hour = local.hour
    minute = local.minute
    
    if lang.startswith("cs"):
        # Czech formatting: "pondělí dvacátého pátého srpna ve čtrnáct třicet"
        weekday = _WEEKDAYS_CS[wd]
        date_str = _czech_date_format(local)
        time_str = _czech_time_format(hour, minute)
        return f"{weekday} {date_str} {time_str}"
    else:
        # English formatting: "Monday, August 25th at 2:30 PM"
        weekday = _WEEKDAYS_EN[wd]
        date_str = local.strftime("%B %d")
        # Add ordinal suffix
        if local.day in (1, 21, 31):
            date_str += "st"
        elif local.day in (2, 22):
            date_str += "nd"
        elif local.day in (3, 23):
            date_str += "rd"
        else:
            date_str += "th"
        time_str = local.strftime("%I:%M %p").lstrip("0")  # Remove leading zero, e.g., "2:30 PM"
        return f"{weekday}, {date_str} at {time_str}"

def format_when_sms(dt: datetime, lang: str) -> str:
    """Format datetime for SMS messages in compact format."""
    local = dt.astimezone(ZoneInfo(CLINIC_TZ))
    wd = local.weekday()
    hour = local.hour
    minute = local.minute
    
    if lang.startswith("cs"):
        # Czech SMS format: "pondělí 25.8.2025 ve 12:00"
        weekday = _WEEKDAYS_CS[wd]
        date_str = local.strftime("%d.%m.%Y")
        time_str = local.strftime("%H:%M")
        return f"{weekday} {date_str} v {time_str}"
    else:
        # English SMS format: "Monday 25.8.2025 at 12:00"
        weekday = _WEEKDAYS_EN[wd]
        date_str = local.strftime("%d.%m.%Y")
        time_str = local.strftime("%H:%M")
        return f"{weekday} {date_str} at {time_str}"

def _day_label(d: datetime, now: datetime, lang: str) -> str:
    """Get relative day label (today, tomorrow, or specific date)."""
    d_local = d.astimezone(ZoneInfo(CLINIC_TZ)).date()
    n_local = now.astimezone(ZoneInfo(CLINIC_TZ)).date()
    if d_local == n_local:
        return "dnes" if lang.startswith("cs") else "today"
    if d_local == n_local + timedelta(days=1):
        return "zítra" if lang.startswith("cs") else "tomorrow"
    # For other days, return just the date without time to avoid duplication
    if lang.startswith("cs"):
        weekday = _WEEKDAYS_CS[d.weekday()]
        date_str = _czech_date_format(d)
        return f"{weekday} {date_str}"
    else:
        weekday = _WEEKDAYS_EN[d.weekday()]
        date_str = d.strftime("%B %d")
        # Add ordinal suffix
        if d.day in (1, 21, 31):
            date_str += "st"
        elif d.day in (2, 22):
            date_str += "nd"
        elif d.day in (3, 23):
            date_str += "rd"
        else:
            date_str += "th"
        return f"{weekday}, {date_str}"

def consolidate_slots(slots: list[dict], duration_min: int) -> list[dict]:
    """
    Smart consolidation that avoids gaps > 1 hour and prefers gluing to existing appointments.
    - Avoids creating gaps larger than 1 hour
    - Prefers slots that "glue" to existing appointments
    - Removes slots that would create large gaps
    """
    if not CONSOLIDATE_SLOTS or len(slots) <= 1:
        return slots
    
    # Get existing appointments for the time range
    if not slots:
        return slots
    
    start_time = min(slot["start"] for slot in slots)
    end_time = max(slot["end"] for slot in slots)
    
    try:
        busy_intervals = GOOGLE.get_busy_intervals(BUSINESS_ID, start_time, end_time, CLINIC_TZ)
        dbg(f"Found {len(busy_intervals)} existing appointments for consolidation")
    except Exception as e:
        dbg(f"Could not fetch existing appointments: {e}")
        return slots[:5]  # Return all slots if we can't get existing appointments
    
    # Group slots by day
    slots_by_day = {}
    for slot in slots:
        day = slot["start"].date()
        if day not in slots_by_day:
            slots_by_day[day] = []
        slots_by_day[day].append(slot)
    
    consolidated = []
    
    for day, day_slots in slots_by_day.items():
        # Sort slots by start time
        day_slots.sort(key=lambda x: x["start"])
        
        # Get existing appointments for this day
        day_start = datetime.combine(day, datetime.min.time(), tzinfo=ZoneInfo(CLINIC_TZ))
        day_end = day_start + timedelta(days=1)
        
        # Filter busy intervals to this day
        day_busy = []
        for busy_start, busy_end in busy_intervals:
            busy_start_local = busy_start.astimezone(ZoneInfo(CLINIC_TZ))
            busy_end_local = busy_end.astimezone(ZoneInfo(CLINIC_TZ))
            if busy_start_local.date() == day:
                day_busy.append((busy_start_local, busy_end_local))
        
        # Sort existing appointments by start time
        day_busy.sort(key=lambda x: x[0])
        
        # Score each slot based on how well it "glues" to existing appointments
        scored_slots = []
        for slot in day_slots:
            slot_start = slot["start"]
            slot_end = slot_start + timedelta(minutes=duration_min)
            
            # Calculate score: higher score = better slot
            score = 0
            
            # Check if this slot glues to existing appointments
            for busy_start, busy_end in day_busy:
                # Check if slot starts when an appointment ends (glues to end)
                if abs((slot_start - busy_end).total_seconds()) <= 300:  # 5 min tolerance
                    score += 100  # High score for gluing to end
                    dbg(f"Slot {slot_start.strftime('%H:%M')} glues to appointment ending at {busy_end.strftime('%H:%M')}")
                
                # Check if slot ends when an appointment starts (glues to start)
                if abs((busy_start - slot_end).total_seconds()) <= 300:  # 5 min tolerance
                    score += 100  # High score for gluing to start
                    dbg(f"Slot {slot_start.strftime('%H:%M')} glues to appointment starting at {busy_start.strftime('%H:%M')}")
            
            # Penalty for creating large gaps
            for busy_start, busy_end in day_busy:
                # Check gap before slot
                if busy_end < slot_start:
                    gap = (slot_start - busy_end).total_seconds() / 3600
                    if gap > MAX_GAP_HOURS:
                        score -= gap * 50  # Penalty proportional to gap size
                        dbg(f"Slot {slot_start.strftime('%H:%M')} creates {gap:.1f}h gap after appointment")
                
                # Check gap after slot
                if slot_end < busy_start:
                    gap = (busy_start - slot_end).total_seconds() / 3600
                    if gap > MAX_GAP_HOURS:
                        score -= gap * 50  # Penalty proportional to gap size
                        dbg(f"Slot {slot_start.strftime('%H:%M')} creates {gap:.1f}h gap before appointment")
            
            scored_slots.append((slot, score))
            dbg(f"Slot {slot_start.strftime('%H:%M')} score: {score}")
        
        # Sort by score (highest first) and take the best slots
        scored_slots.sort(key=lambda x: x[1], reverse=True)
        best_slots = [slot for slot, score in scored_slots[:3]]  # Take top 3 slots per day
        
        consolidated.extend(best_slots)
        dbg(f"Selected {len(best_slots)} best slots for {day}")
    
    # Limit to 3 slots total
    return consolidated[:3]

def verbalize_slots(slots: list[dict], lang: str) -> str:
    """Group times by day and produce short, natural phrasing."""
    now = datetime.now(ZoneInfo(CLINIC_TZ))
    groups: dict = {}
    for s in slots:
        k = s["start"].astimezone(ZoneInfo(CLINIC_TZ)).date()
        groups.setdefault(k, []).append(s)
    parts = []
    for day, items in sorted(groups.items()):
        items = sorted(items, key=lambda x: x["start"])  # ensure order
        label = _day_label(items[0]["start"], now, lang)
        if lang.startswith("cs"):
            # Czech: use natural time formatting
            times = [_czech_time_format(i["start"].hour, i["start"].minute) for i in items]
            if len(times) == 1:
                parts.append(f"{label} {times[0]}")
            elif len(times) == 2:
                parts.append(f"{label} {times[0]} nebo {times[1]}")
            else:
                parts.append(f"{label} {', '.join(times[:-1])} nebo {times[-1]}")
        else:
            # English: use 12-hour format
            times = [i["start"].strftime("%I:%M %p").lstrip("0") for i in items]
            if len(times) == 1:
                parts.append(f"{label} at {times[0]}")
            elif len(times) == 2:
                parts.append(f"{label} at {times[0]} or {times[1]}")
            else:
                parts.append(f"{label} at {', '.join(times[:-1])} or {times[-1]}")
    return ("Mohu nabídnout " if lang.startswith("cs") else "I can offer ") \
           + "; ".join(parts) \
           + (". Vyhovuje vám některý?" if lang.startswith("cs") else ". Do any of these work for you?")

# ─────────────────────────────────────────────────────────────────────────────
# Language detection and intent parsing
import unicodedata
import re as _re

_DEF_NUM_WORDS_CS = {
    "nula": 0, "jedna": 1, "jednu": 1, "jeden": 1, "dva": 2, "tri": 3, "tři": 3, "ctyri": 4, "čtyři": 4,
    "pet": 5, "pět": 5, "sest": 6, "šest": 6, "sedm": 7, "osm": 8, "devet": 9, "devět": 9,
    "deset": 10, "jedenact": 11, "jedenáct": 11, "dvanact": 12, "dvanáct": 12,
    "trinact": 13, "třináct": 13, "ctrnact": 14, "čtrnáct": 14, "patnact": 15, "patnáct": 15,
    "sestnact": 16, "šestnáct": 16, "sedmnact": 17, "sedmnáct": 17, "osmnact": 18, "osmnáct": 18,
    "devatenact": 19, "devatenáct": 19, "dvacet": 20, "dvacet jedna": 21, "dvacet dva": 22,
    "dvacet tri": 23, "dvacet tři": 23, "dvacet ctyri": 24, "dvacet čtyři": 24,
}
_DEF_ORD_CS = {"prvni": 1, "první": 1, "druhy": 2, "druhý": 2, "treti": 3, "třetí": 3}
_DEF_ORD_EN = {"first": 1, "second": 2, "third": 3}

_DEF_NUM_WORDS_EN = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12
}

_DEF_DAY_WORDS_CS = {"dnes": 0, "zítra": 1, "zitra": 1}
_DEF_AMPM = {"am": "AM", "pm": "PM"}

def _strip_diacritics(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")

def detect_lang_from_text(text: str) -> str:
    """Heuristic language detector for Czech vs English from first utterance."""
    t = (text or "").lower()
    if not t.strip():
        return "cs-CZ"

    # If user explicitly says a language
    if "english" in t or "speak english" in t:
        return "en-US"
    if "cesky" in t or "czech" in t or "česky" in t or "mluvim cesky" in t:
        return "cs-CZ"

    # Presence of Czech diacritics is a very strong signal
    if any(ch in t for ch in "áčďéěíňóřšťúůýž"):
        return "cs-CZ"

    # Keyword scoring on diacritics‑stripped text
    tn = _strip_diacritics(t)
    cs_hits = 0
    en_hits = 0

    cs_stems = [
        "ahoj", "dobry den", "prosim", "objedn", "termin", "navstev", "kontrol", "vysetren", "zub", "zubu", "hygien", "plomb", "kanal", "vytrz",
    ]
    en_stems = [
        "hello", "hi ", "please", "book", "booking", "appointment", "schedule", "visit", "checkup", "tooth", "teeth", "hygiene", "cleaning", "filling", "root canal", "extraction",
    ]

    for s in cs_stems:
        if s in tn:
            cs_hits += 1
    for s in en_stems:
        if s in tn:
            en_hits += 1

    if en_hits > cs_hits:
        return "en-US"
    return "cs-CZ"

def _to_24h(h: int, ampm: str|None) -> int:
    if ampm is None:
        return h
    a = ampm.lower()
    if a == "am":
        return 0 if h == 12 else h
    if a == "pm":
        return 12 if h == 12 else h + 12
    return h

def parse_time_from_speech(speech: str, offers: list[dict], lang: str) -> dict|None:
    """Best-effort parse of a spoken time selection."""
    if not speech:
        return None
    s = speech.lower().strip()
    s_ascii = _strip_diacritics(s)
    
    print(f"🐛 parse_time_from_speech: input='{speech}', normalized='{s_ascii}', offers_count={len(offers)}")
    if offers:
        print(f"🐛 Available offers: {[f'{offer['start'].strftime('%d.%m.%Y %H:%M')}' for offer in offers]}")
    
    # WhatsApp-specific: Handle exact format "středa 03.09.2025 v 13:00"
    if lang.startswith("cs"):
        # Pattern: "středa 03.09.2025 v 13:00" or "streda 03.09.2025 v 13:00"
        exact_date_match = _re.search(r"(středa|streda|pondělí|pondeli|úterý|utery|čtvrtek|ctvrtek|pátek|patek|sobota|neděle|nedele)\s+(\d{1,2})\.(\d{1,2})\.(\d{4})\s+v\s+(\d{1,2}):(\d{2})", s)
        if exact_date_match:
            weekday = exact_date_match.group(1)
            day = int(exact_date_match.group(2))
            month = int(exact_date_match.group(3))
            year = int(exact_date_match.group(4))
            hour = int(exact_date_match.group(5))
            minute = int(exact_date_match.group(6))
            
            # Find matching slot
            for offer in offers:
                offer_start = offer["start"]
                if (offer_start.day == day and 
                    offer_start.month == month and 
                    offer_start.year == year and
                    offer_start.hour == hour and
                    offer_start.minute == minute):
                    return offer

    # 0) Simple number selection (1, 2, 3) - most common for WhatsApp
    if s.isdigit() and 1 <= int(s) <= len(offers):
        return offers[int(s) - 1]
    
    # 1) Ordinal selection (first/second/third)
    ord_map = _DEF_ORD_EN | {k: v for k, v in _DEF_ORD_CS.items()}
    for word, idx in ord_map.items():
        if word in s_ascii.split():
            return offers[idx-1] if 0 < idx <= len(offers) else None

    # 1) Direct HH:MM or HH.MM or HH MM
    m = _re.search(r"\b(\d{1,2})[\.:\s]?(\d{2})\b", s_ascii)
    ampm = None
    # Handle various AM/PM formats including with periods: "4pm", "4 p.m.", "4 p. m.", "4 PM", etc.
    m_ampm = _re.search(r"\b(\d{1,2})(?::?(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b", s_ascii, _re.IGNORECASE)
    if m_ampm:
        hh = int(m_ampm.group(1))
        mm = int(m_ampm.group(2) or 0)
        ampm = m_ampm.group(3).lower().replace(".", "")  # Remove periods and normalize
        hh = _to_24h(hh, ampm)
        norm = f"{hh:02d}:{mm:02d}"
        for o in offers:
            if o["start"].strftime("%H:%M") == norm:
                return o
    if m:
        hh = int(m.group(1)); mm = int(m.group(2))
        norm = f"{hh:02d}:{mm:02d}"
        for o in offers:
            if o["start"].strftime("%H:%M") == norm:
                return o

    # 2) Enhanced day + time matching for Czech
    if lang.startswith("cs"):
        # Czech weekday patterns (with and without diacritics)
        weekday_patterns = {
            "pondeli": 0, "pondělí": 0, "pondeli": 0,
            "utery": 1, "úterý": 1, "utery": 1,
            "streda": 2, "středa": 2, "streda": 2,
            "ctvrtek": 3, "čtvrtek": 3, "ctvrtek": 3,
            "patek": 4, "pátek": 4, "patek": 4,
            "sobota": 5, "sobota": 5,
            "nedele": 6, "neděle": 6, "nedele": 6,
        }
        
        # Check if user mentioned a specific weekday
        mentioned_weekday = None
        for word, weekday_num in weekday_patterns.items():
            if word in s_ascii:
                mentioned_weekday = weekday_num
                break
        
        # If weekday mentioned, filter offers to that day
        filtered_offers = offers
        if mentioned_weekday is not None:
            filtered_offers = [o for o in offers if o["start"].weekday() == mentioned_weekday]
            dbg(f"Filtered to weekday {mentioned_weekday}, {len(filtered_offers)} offers")
        
        # Now parse time from the filtered offers
        tokens = s_ascii.replace(":", " ").replace(".", " ").split()
        nums_cs = {**{_strip_diacritics(k): v for k, v in _DEF_NUM_WORDS_CS.items()}, **_DEF_NUM_WORDS_EN}
        h, m = None, None
        for i, tok in enumerate(tokens):
            if tok in nums_cs and h is None:
                h = nums_cs[tok]
                # try to read next tokens for minutes
                if i+1 < len(tokens) and tokens[i+1] in nums_cs:
                    m = nums_cs[tokens[i+1]] * 10
                    if i+2 < len(tokens) and tokens[i+2] in nums_cs:
                        m += nums_cs[tokens[i+2]]
                elif i+1 < len(tokens) and tokens[i+1] in ("tricit", "tricet", "třicet", "thirty"):
                    m = 30
                elif i+1 < len(tokens) and tokens[i+1] in ("patnact", "patnáct", "fifteen"):
                    m = 15
                elif i+1 < len(tokens) and tokens[i+1] in ("corty", "ctyricet", "čtyřicet", "forty"):
                    m = 40
                elif i+1 < len(tokens) and tokens[i+1] in ("nula", "zero"):
                    m = 0
                break
        if h is not None:
            if m is None:
                m = 0
            # handle explicit am/pm tokens if any
            has_pm = any("pm" in tok or "p.m" in tok or "p. m" in tok for tok in tokens)
            has_am = any("am" in tok or "a.m" in tok or "a. m" in tok for tok in tokens)
            
            if has_pm or "odpoledne" in tokens:
                h = _to_24h(h, "pm")
            elif has_am or "dopoledne" in tokens:
                h = _to_24h(h, "am")
            norm = f"{h:02d}:{m:02d}"
            for o in filtered_offers:
                if o["start"].strftime("%H:%M") == norm:
                    return o
    else:
        # English time parsing - fixed and enhanced
        tokens = s_ascii.replace(":", " ").replace(".", " ").split()
        
        # Use English number words for English parsing
        nums_en = _DEF_NUM_WORDS_EN.copy()
        h, m = None, None
        
        # Check for "o'clock" pattern first
        oclock_match = _re.search(r"\b(\d{1,2})\s*o['\s]*clock\b", s_ascii)
        if oclock_match:
            h = int(oclock_match.group(1))
            m = 0
        else:
            # Parse number words
            for i, tok in enumerate(tokens):
                if tok in nums_en and h is None:
                    h = nums_en[tok]
                    # try to read next tokens for minutes
                    if i+1 < len(tokens) and tokens[i+1] in nums_en:
                        m = nums_en[tokens[i+1]] * 10
                        if i+2 < len(tokens) and tokens[i+2] in nums_en:
                            m += nums_en[tokens[i+2]]
                    elif i+1 < len(tokens) and tokens[i+1] in ("thirty", "thirty"):
                        m = 30
                    elif i+1 < len(tokens) and tokens[i+1] in ("fifteen", "fifteen"):
                        m = 15
                    elif i+1 < len(tokens) and tokens[i+1] in ("forty", "forty"):
                        m = 40
                    elif i+1 < len(tokens) and tokens[i+1] in ("zero", "zero"):
                        m = 0
                    break
        
        if h is not None:
            if m is None:
                m = 0
            # handle explicit am/pm tokens if any - FIXED THE BUG HERE
            # Check for various AM/PM formats including with periods
            has_pm = any("pm" in tok or "p.m" in tok or "p. m" in tok for tok in tokens)
            has_am = any("am" in tok or "a.m" in tok or "a. m" in tok for tok in tokens)
            
            if has_pm:
                h = _to_24h(h, "pm")
            elif has_am:
                h = _to_24h(h, "am")
            norm = f"{h:02d}:{m:02d}"
            dbg(f"English time parsing: '{speech}' -> {norm}")
            for o in offers:
                if o["start"].strftime("%H:%M") == norm:
                    return o

    # 3) Enhanced day-only and time-only selection logic
    # Check if user mentioned only a weekday without time
    weekday_patterns = {
        # Czech patterns
        "pondeli": 0, "pondělí": 0, "pondeli": 0,
        "utery": 1, "úterý": 1, "utery": 1,
        "streda": 2, "středa": 2, "streda": 2,
        "ctvrtek": 3, "čtvrtek": 3, "ctvrtek": 3,
        "patek": 4, "pátek": 4, "patek": 4,
        "sobota": 5, "sobota": 5,
        "nedele": 6, "neděle": 6, "nedele": 6,
        # English patterns
        "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    }
    
    mentioned_weekday = None
    for word, weekday_num in weekday_patterns.items():
        if word in s_ascii:
            mentioned_weekday = weekday_num
            break
    
    if mentioned_weekday is not None:
        # User mentioned only a weekday, check if there's only one slot on that day
        day_offers = [o for o in offers if o["start"].weekday() == mentioned_weekday]
        if len(day_offers) == 1:
            # Only one slot on that day, auto-select it
            dbg(f"Auto-selecting single slot on weekday {mentioned_weekday}")
            return day_offers[0]
        elif len(day_offers) > 1:
            # Multiple slots on that day, need to ask for clarification
            dbg(f"Multiple slots on weekday {mentioned_weekday}, need clarification")
            return None  # This will trigger the retry logic
    
    # 4) Time-only selection when all slots are on the same day
    # Check if all offers are on the same day
    if len(offers) > 0:
        first_day = offers[0]["start"].date()
        all_same_day = all(o["start"].date() == first_day for o in offers)
        
        if all_same_day:
            # All slots are on the same day, try to match just the time
            # Extract time from speech (reuse existing time parsing logic)
            h, m = None, None
            
            # Try to find time in the speech
            tokens = s_ascii.replace(":", " ").replace(".", " ").split()
            
            # Check for direct time format (HH:MM, HH.MM, etc.)
            time_match = _re.search(r"\b(\d{1,2})[\.:\s]?(\d{2})\b", s_ascii)
            if time_match:
                h = int(time_match.group(1))
                m = int(time_match.group(2))
            else:
                # Check for AM/PM format
                ampm_match = _re.search(r"\b(\d{1,2})(?::?(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b", s_ascii, _re.IGNORECASE)
                if ampm_match:
                    h = int(ampm_match.group(1))
                    m = int(ampm_match.group(2) or 0)
                    ampm = ampm_match.group(3).lower().replace(".", "")
                    h = _to_24h(h, ampm)
                else:
                    # Check for "o'clock" pattern
                    oclock_match = _re.search(r"\b(\d{1,2})\s*o['\s]*clock\b", s_ascii)
                    if oclock_match:
                        h = int(oclock_match.group(1))
                        m = 0
                    else:
                        # Try number words and standalone numbers
                        nums = _DEF_NUM_WORDS_CS if lang.startswith("cs") else _DEF_NUM_WORDS_EN
                        for i, tok in enumerate(tokens):
                            # Check if token is a number word
                            if tok in nums and h is None:
                                h = nums[tok]
                                # try to read next tokens for minutes
                                if i+1 < len(tokens) and tokens[i+1] in nums:
                                    m = nums[tokens[i+1]] * 10
                                    if i+2 < len(tokens) and tokens[i+2] in nums:
                                        m += nums[tokens[i+2]]
                                elif i+1 < len(tokens) and tokens[i+1] in ("tricit", "tricet", "třicet", "thirty"):
                                    m = 30
                                elif i+1 < len(tokens) and tokens[i+1] in ("patnact", "patnáct", "fifteen"):
                                    m = 15
                                elif i+1 < len(tokens) and tokens[i+1] in ("corty", "ctyricet", "čtyřicet", "forty"):
                                    m = 40
                                elif i+1 < len(tokens) and tokens[i+1] in ("nula", "zero"):
                                    m = 0
                                break
                            # Check if token is a standalone number (1-24)
                            elif tok.isdigit() and h is None:
                                num_val = int(tok)
                                if 0 <= num_val <= 24:
                                    h = num_val
                                    # try to read next tokens for minutes
                                    if i+1 < len(tokens) and tokens[i+1].isdigit():
                                        m = int(tokens[i+1])
                                    elif i+1 < len(tokens) and tokens[i+1] in nums:
                                        m = nums[tokens[i+1]]
                                    break
            
            if h is not None:
                if m is None:
                    m = 0
                # Handle AM/PM tokens if any
                has_pm = any("pm" in tok or "p.m" in tok or "p. m" in tok for tok in tokens)
                has_am = any("am" in tok or "a.m" in tok or "a. m" in tok for tok in tokens)
                
                if has_pm:
                    h = _to_24h(h, "pm")
                elif has_am:
                    h = _to_24h(h, "am")
                
                norm = f"{h:02d}:{m:02d}"
                dbg(f"Time-only selection: '{speech}' -> {norm} (all slots on same day)")
                
                # Find matching slot
                for o in offers:
                    slot_time = o["start"].strftime("%H:%M")
                    dbg(f"Comparing {norm} with slot {slot_time}")
                    if slot_time == norm:
                        dbg(f"Found matching slot: {slot_time}")
                        return o

    # 5) Fallback: try to match full formatted string
    for o in offers:
        if format_when(o["start"], lang).lower() in s:
            return o

    print(f"🐛 parse_time_from_speech: No match found for '{speech}'")
    return None

# Fuzzy, diacritics‑insensitive detector for appointment type
def _norm(s: str) -> str:
    return _strip_diacritics((s or "").lower())

# Detect if user explicitly says "no" to offered slots
def is_explicit_no(speech: str, lang: str) -> bool:
    """Detect if user explicitly says no to the offered slots."""
    s = _norm(speech)
    
    # Czech explicit no patterns
    if lang.startswith("cs"):
        no_patterns = [
            "ne", "ne diky", "ne dekuji", "nevyhovuji", "nevyhovuje mi",
            "nemuzu", "nemohu", "nebudu moci", "nebudu moct",
            "ani jeden", "zadny", "zadne", "zadna", "zadny z tech", "zadne z tech",
            "nefunguje", "nefunguji", "nevyhovuje cas", "nevyhovuje termin"
        ]
    else:
        # English explicit no patterns
        no_patterns = [
            "no", "no thanks", "no thank you", "don't work", "don't work for me",
            "can't make", "cannot make", "not available", "not good", "not suitable",
            "none", "none work", "none of these", "none of them"
        ]
    
    return any(pattern in s for pattern in no_patterns)

_TYPE_STEMS = {
    # 1) Dental hygiene / cleaning (55m base in your cfg)
    "basic_hygiene": [
        "hygien",            # hygiena / hygienu / hygieny (cz)
        "dentalni hyg",      # dentalni hygiena (common misspelling/spacing)
        "dentlni hyg",       # typo variants
        "hygiena zubu",
        "cisteni zubu",      # čištění zubů
        "cleaning", "prophy", "prophylaxis", "scaling", "polish",
    ],
    # 2) Prevention / checkup / examination (25m base)
    "prevention_checkup": [
        "kontrol", "prevent", "prohlid", "preventivni",  # cz stems - more specific
        "checkup", "check up", "exam", "examination", "preventive",
    ],
    # 3) Filling (85m base)
    "filling": [
        "vypln", "vypln", "plomb", "plomba", "plombu", "kaz", "boli", "bolest"  # cz
        "filling", "cavity",
    ],
    # 4) Root canal (115m base)
    "root_canal": [
        "kanalek", "kanal", "kanalku", "endodon",  # cz stems
        "root canal", "rootcanal",
    ],
    # 5) Extraction (15m base)
    "extraction": [
        "vytrzen", "vytrhn", "trhani", "extrakc",  # cz stems
        "extraction", "pull tooth", "remove tooth",
    ],
    # 6) Generic requests (need clarification)
    "generic": [
        "vysetren", "objednat", "termin", "rezervaci",  # too generic
        "examination", "appointment", "booking", "visit",
    ],
}

def detect_appt_type(text: str) -> str | None:
    t = _norm(text)
    if not t:
        return None
    # Priority order matters (specific types first, generic last)
    priority = ["basic_hygiene", "root_canal", "filling", "extraction", "prevention_checkup", "generic"]
    for key in priority:
        stems = _TYPE_STEMS.get(key, [])
        dbg(f"type_detect: checking {key} with stems {stems} against '{t[:60]}'")
        if any(stem in t for stem in stems):
            dbg(f"type_detect → {key} for text='{t[:60]}'")
            return key
    dbg(f"type_detect → no match for text='{t[:60]}'")
    return None

def detect_cancel_intent(text: str, lang: str) -> str | None:
    """Detect if user wants to cancel or reschedule an appointment."""
    t = _norm(text)
    if not t:
        return None
    
    # Cancel keywords (normalized without diacritics)
    cancel_keywords = {
        "cs": ["zrusit", "zrusit", "odlozit", "nemuzu", "musim zrusit", "zruste", "zruste mi", "zrusit rezervaci", "zrusit termin", "potreboval bych zrusit", "chci zrusit", "zrusit to"],
        "en": ["cancel", "cancellation", "cancel appointment", "cancel booking", "can't make it", "need to cancel"]
    }
    
    # Reschedule keywords (normalized without diacritics)
    reschedule_keywords = {
        "cs": ["zmenit", "presunout", "zmenit rezervaci", "zmenit termin", "jiny termin", "pozdeji", "prebukovat", "přebookovat"],
        "en": ["reschedule", "change", "move", "different time", "later", "postpone"]
    }
    
    lang_prefix = "cs" if lang.startswith("cs") else "en"
    
    dbg(f"cancel_detect: normalized='{t[:60]}', lang_prefix='{lang_prefix}'")
    
    # Check for cancel intent
    for keyword in cancel_keywords[lang_prefix]:
        if keyword in t:
            dbg(f"cancel_detect → cancel for text='{t[:60]}' (matched: {keyword})")
            return "cancel"
    
    # Check for reschedule intent
    for keyword in reschedule_keywords[lang_prefix]:
        if keyword in t:
            dbg(f"cancel_detect → reschedule for text='{t[:60]}' (matched: {keyword})")
            return "reschedule"
    
    dbg(f"cancel_detect → no match for text='{t[:60]}'")
    return None

def extract_mentioned_time(speech: str, lang: str) -> str | None:
    """Extract mentioned time from speech (e.g., '10 hodin' -> '10:00')."""
    if not speech:
        return None
    
    s = _norm(speech)
    dbg(f"extract_mentioned_time: speech='{speech}', normalized='{s}'")
    
    # Look for time patterns
    import re
    
    # Pattern for "10 hodin", "10h", "10:00", etc.
    time_patterns = [
        r'(\d{1,2})\s*hodin',  # "10 hodin"
        r'(\d{1,2})\s*h',      # "10h"
        r'(\d{1,2}):(\d{2})',  # "10:00"
        r'(\d{1,2})\s*(\d{2})', # "10 00"
        r'(\d{1,2})\s*rano',   # "9 ráno" (9 AM)
        r'(\d{1,2})\s*odpoledne', # "2 odpoledne" (2 PM)
    ]
    
    for pattern in time_patterns:
        match = re.search(pattern, s)
        if match:
            dbg(f"extract_mentioned_time: matched pattern '{pattern}' with '{match.group(0)}'")
            if len(match.groups()) == 1:
                # Single number (hours)
                hour = int(match.group(1))
                
                # Handle AM/PM conversion for Czech
                if "rano" in s and hour < 12:
                    # "ráno" means AM, keep as is
                    result = f"{hour:02d}:00"
                elif "odpoledne" in s and hour < 12:
                    # "odpoledne" means PM, convert to 24h
                    result = f"{hour + 12:02d}:00"
                else:
                    result = f"{hour:02d}:00"
                dbg(f"extract_mentioned_time: returning '{result}' for hour {hour}")
                return result
            elif len(match.groups()) == 2:
                # Hour and minute
                hour = int(match.group(1))
                minute = int(match.group(2))
                result = f"{hour:02d}:{minute:02d}"
                dbg(f"extract_mentioned_time: returning '{result}' for hour {hour}, minute {minute}")
                return result
    
    dbg(f"extract_mentioned_time: no time pattern matched")
    return None

def parse_appointment_from_speech(speech: str, appointments: list[dict], lang: str) -> dict | None:
    """Parse which appointment user wants to cancel from speech."""
    if not speech or not appointments:
        return None
    
    s = _norm(speech)
    dbg(f"parse_appointment_from_speech: speech='{speech}', normalized='{s}', appointments={len(appointments)}")
    
    # If only one appointment total, return it regardless of speech
    if len(appointments) == 1:
        dbg(f"parse_appointment_from_speech: only one appointment, returning it")
        return appointments[0]
    
    # Extract mentioned time from speech
    mentioned_time = extract_mentioned_time(speech, lang)
    dbg(f"parse_appointment_from_speech: mentioned_time='{mentioned_time}'")
    
    # PRIORITY 1: Perfect match (day + time)
    for appointment in appointments:
        start = appointment["start"]
        appointment_time = start.strftime("%H:%M")
        appointment_day = start.strftime("%A").lower()
        
        # Check for day matches
        day_name = appointment_day
        if lang.startswith("cs"):
            cs_days = {
                "monday": "pondělí", "pondeli": "pondělí",
                "tuesday": "úterý", "utery": "úterý", 
                "wednesday": "středa", "streda": "středa",
                "thursday": "čtvrtek", "ctvrtek": "čtvrtek",
                "friday": "pátek", "patek": "pátek",
                "saturday": "sobota", "sobota": "sobota",
                "sunday": "neděle", "nedele": "neděle"
            }
            day_name = cs_days.get(day_name, day_name)
        
        # Check both with and without diacritics
        day_match = day_name in s or _norm(day_name) in s
        time_match = mentioned_time and mentioned_time == appointment_time
        
        dbg(f"parse_appointment_from_speech: checking {appointment_day} {appointment_time} - day_match={day_match}, time_match={time_match}")
        
        # Perfect match: both day and time
        if day_match and time_match:
            dbg(f"parse_appointment_from_speech: perfect match found - {appointment_day} {appointment_time}")
            return appointment
    
    # PRIORITY 2: Day-only match (most common scenario)
    for appointment in appointments:
        start = appointment["start"]
        appointment_day = start.strftime("%A").lower()
        
        # Check for day matches
        day_name = appointment_day
        if lang.startswith("cs"):
            cs_days = {
                "monday": "pondělí", "pondeli": "pondělí",
                "tuesday": "úterý", "utery": "úterý", 
                "wednesday": "středa", "streda": "středa",
                "thursday": "čtvrtek", "ctvrtek": "čtvrtek",
                "friday": "pátek", "patek": "pátek",
                "saturday": "sobota", "sobota": "sobota",
                "sunday": "neděle", "nedele": "neděle"
            }
            day_name = cs_days.get(day_name, day_name)
        
        # Check both with and without diacritics
        day_match = day_name in s or _norm(day_name) in s
        
        if day_match:
            # If only one appointment on this day, return it
            day_appointments = [a for a in appointments if a["start"].strftime("%A").lower() == appointment_day]
            if len(day_appointments) == 1:
                dbg(f"parse_appointment_from_speech: single appointment on {appointment_day}, returning it")
                return appointment
            else:
                # Multiple appointments on this day - return the first one (most likely the one they want)
                dbg(f"parse_appointment_from_speech: multiple appointments on {appointment_day}, returning first one")
                return appointment
    
    # PRIORITY 3: Fallback to first appointment
    dbg(f"parse_appointment_from_speech: no day match found, returning first appointment")
    return appointments[0] if appointments else None

def find_appointments_by_phone(phone: str) -> list[dict]:
    """Find appointments by phone number from Google Calendar."""
    try:
        dbg(f"find_appointments_by_phone: searching for phone='{phone}'")
        if not have_google_token(BUSINESS_ID):
            dbg("find_appointments_by_phone: no Google token")
            return []
        
        # Get appointments from Google Calendar
        start_utc = datetime.now(timezone.utc)
        end_utc = start_utc + timedelta(days=30)  # Look ahead 30 days
        
        events = GOOGLE.get_events(BUSINESS_ID, start_utc, end_utc)
        dbg(f"find_appointments_by_phone: found {len(events) if events else 0} total events")
        if not events:
            return []
        
        # Filter events that match the phone number
        matching_appointments = []
        for event in events:
            # Check description for phone number (stored as "Phone: +1234567890")
            event_phone = None
            description = event.get("description", "")
            if "Phone:" in description:
                # Extract phone number from description
                phone_line = [line for line in description.split('\n') if line.strip().startswith('Phone:')]
                if phone_line:
                    event_phone = phone_line[0].replace('Phone:', '').strip()
            
            dbg(f"find_appointments_by_phone: checking event '{event.get('summary', 'Unknown')}' with phone '{event_phone}' against '{phone}'")
            if event_phone and phone in event_phone:
                dbg(f"find_appointments_by_phone: MATCH! event '{event.get('summary', 'Unknown')}'")
                matching_appointments.append({
                    "id": event["id"],
                    "start": datetime.fromisoformat(event["start"]["dateTime"]),
                    "summary": event.get("summary", "Appointment"),
                    "phone": event_phone
                })
        
        return matching_appointments
    except Exception as e:
        print(f"❌ Error finding appointments by phone: {e}")
        return []

# ─────────────────────────────────────────────────────────────────────────────
# State management
call_lang: dict[str,str] = {}
call_transcript: dict[str,str] = {}
call_type: dict[str,str] = {}
attempt_counts: dict[str,int] = {}
MAX_PICK_ATTEMPTS = 2

# New state for alternative slots flow
call_alternative_mode: dict[str,str] = {}  # "more_slots" | "day_preference" | None
call_day_preferences: dict[str,list] = {}  # List of preferred dates
call_alternative_attempts: dict[str,int] = {}  # Count of alternative attempts
MAX_ALTERNATIVE_ATTEMPTS = 2

# New state for cancellation flow
call_cancel_mode: dict[str,str] = {}  # "cancel" | "reschedule" | None
call_cancel_appointment: dict[str,dict] = {}  # Selected appointment to cancel
call_cancel_phone: dict[str,str] = {}  # Phone number for matching
call_cancel_attempts: dict[str,int] = {}  # Count of cancellation attempts
MAX_CANCEL_ATTEMPTS = 2

# WhatsApp state management (separate from voice calls)
whatsapp_lang: dict[str,str] = {}  # whatsapp_sid → language
whatsapp_transcript: dict[str,str] = {}  # whatsapp_sid → conversation history
whatsapp_type: dict[str,str] = {}  # whatsapp_sid → appointment type
whatsapp_alternative_mode: dict[str,str] = {}  # "more_slots" | "day_preference" | None
whatsapp_day_preferences: dict[str,list] = {}  # List of preferred dates
whatsapp_alternative_attempts: dict[str,int] = {}  # Count of alternative attempts
whatsapp_cancel_mode: dict[str,str] = {}  # "cancel" | "reschedule" | None
whatsapp_cancel_appointment: dict[str,dict] = {}  # Selected appointment to cancel
whatsapp_cancel_phone: dict[str,str] = {}  # Phone number for matching
whatsapp_cancel_attempts: dict[str,int] = {}  # Count of cancellation attempts
whatsapp_session_start: dict[str,datetime] = {}  # Track session start time
MAX_WHATSAPP_ATTEMPTS = 2

# SMS functionality with toggle
def send_sms(to_number: str, body: str):
    try:
        if not messaging_enabled():
            dbg(f"SMS disabled in code, skipping send to {to_number}")
            return
        if not twilio_client:
            print("⚠️ Twilio not configured; skipping SMS")
            return
        dbg(f"SMS -> {to_number}: {body}")
        twilio_client.messages.create(body=body, from_=TWILIO_FROM, to=to_number)
        print(f"📩 SMS → {to_number}: {body}")
    except Exception as e:
        print(f"❌ SMS failed: {e}")

# Transcription (Whisper)
def transcribe(url: str, lang_hint: str|None=None) -> str:
    try:
        dbg(f"Transcribe url={url} lang_hint={lang_hint}")
        import requests
        from requests.auth import HTTPBasicAuth
        r = requests.get(url + ".wav", auth=HTTPBasicAuth(TWILIO_SID, TWILIO_AUTH), timeout=30)
        if r.status_code != 200 or len(r.content) < 1000:
            r = requests.get(url, auth=HTTPBasicAuth(TWILIO_SID, TWILIO_AUTH), timeout=30)
        tmp = Path("/tmp/rec.wav"); tmp.write_bytes(r.content)
        with tmp.open("rb") as fh:
            tr = openai_client.audio.transcriptions.create(
                model="whisper-1",
                file=fh,
                language=(lang_hint[:2] if lang_hint else None),
                response_format="text",
            )
        text = getattr(tr, "text", str(tr)).strip()
        dbg(f"Transcribed: '{text}'")
        return text
    except Exception as e:
        print(f"❌ Transcription failed: {e}")
        return ""

# Calendar service
GOOGLE = GoogleAdapter()

# ─────────────────────────────────────────────────────────────────────────────
# OAuth routes (Google Calendar)
@app.route("/oauth/google/start", methods=["GET"])
def oauth_google_start():
    return redirect(start_oauth_flow(BUSINESS_ID))

@app.route("/oauth/google/callback", methods=["GET"])
def oauth_google_callback():
    finish_oauth_flow(BUSINESS_ID, {"full_url": request.url})
    return "✅ Google Calendar connected. You can close this tab."

@app.route("/oauth/google/status", methods=["GET"])
def oauth_google_status():
    return {"business_id": BUSINESS_ID, "token_present": have_google_token(BUSINESS_ID)}

# ─────────────────────────────────────────────────────────────────────────────
# Main voice flow
@app.route("/voice", methods=["POST"])
def voice():
    sid = request.form["CallSid"]
    dbg(f"/voice start sid={sid}")
    # Initialize call state
    call_lang[sid] = None
    call_transcript[sid] = ""
    call_type[sid] = None
    attempt_counts[sid] = 0
    
    resp = VoiceResponse()
    # Start with Czech greeting
    speak(resp, "Dobrý den! Jak vám mohu pomoci?", "cs-CZ")
    resp.record(action="/handle", method="POST", maxLength=30, timeout=2, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

@app.route("/handle", methods=["POST"])
def handle():
    sid = request.form["CallSid"]
    dbg(f"/handle sid={sid}")
    url = request.form.get("RecordingUrl")
    
    # Transcribe and detect language
    txt = transcribe(url, lang_hint=None)
    dbg(f"/handle text='{txt}'")
    lang = detect_lang_from_text(txt)
    call_lang[sid] = lang
    call_transcript[sid] = txt
    dbg(f"/handle detected language -> {lang}")

    # Check for cancellation intent first
    cancel_intent = detect_cancel_intent(txt, lang)
    dbg(f"/handle cancel intent check: '{txt}' -> {cancel_intent}")
    if cancel_intent:
        call_cancel_mode[sid] = cancel_intent
        call_cancel_phone[sid] = request.form.get("From", "")
        call_cancel_attempts[sid] = 0
        dbg(f"/handle detected cancel intent: {cancel_intent}, phone: {call_cancel_phone[sid]}")
        return handle_cancellation_request(sid, lang)

    # If non-Czech detected, replay greeting in detected language
    if lang.startswith("en"):
        resp = VoiceResponse()
        speak(resp, "Hi! How can I help you?", lang)
        resp.record(action="/handle_type", method="POST", maxLength=30, timeout=2, playBeep=False)
        return Response(str(resp), mimetype="application/xml")

    # For Czech, detect appointment type
    appt_type = detect_appt_type(txt)
    if appt_type:
        call_type[sid] = appt_type
        return offer()
    else:
        resp = VoiceResponse()
        speak(resp, "Co vás trápí? Jaký typ návštěvy potřebujete?", lang)
        resp.record(action="/handle_type", method="POST", maxLength=30, timeout=2, playBeep=False)
        return Response(str(resp), mimetype="application/xml")

@app.route("/handle_type", methods=["POST"])
def handle_type():
    sid = request.form["CallSid"]
    dbg(f"/handle_type sid={sid}")
    url = request.form.get("RecordingUrl")
    lang = call_lang.get(sid, "cs-CZ")
    
    resp = VoiceResponse()
    txt = transcribe(url, lang_hint=lang)
    dbg(f"/handle_type text='{txt}'")
    call_transcript[sid] = (call_transcript.get(sid, "") + "\n" + txt).strip()
    
    appt_type = detect_appt_type(txt)
    if not appt_type:
        # Ask once more
        if lang.startswith("cs"):
            speak(resp, "Bohužel jsem nerozuměla. Řekněte prosím například: dentální hygiena, kontrola, výplň.", lang)
        else:
            speak(resp, "I'm sorry, I didn't catch that. Please say something like: cleaning, checkup, filling.", lang)
        resp.record(action="/handle_type", method="POST", maxLength=30, timeout=2, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
    
    dbg(f"/handle_type detected type={appt_type}")
    call_type[sid] = appt_type
    return offer()

@app.route("/offer", methods=["POST"])
def offer():
    sid = request.form.get("CallSid") or request.form.get("sid")
    lang = call_lang.get(sid, "cs-CZ")
    dbg(f"/offer sid={sid} type={call_type.get(sid)}")
    attempt_counts[sid] = 0

    if not have_google_token(BUSINESS_ID):
        resp = VoiceResponse()
        msg = "Kalendář není připojen. Autorizujte prosím přístup." if lang.startswith("cs") else "Calendar isn't connected. Please authorize access first."
        speak(resp, msg, lang)
        return Response(str(resp), mimetype="application/xml")

    cfg = load_business_cfg(BUSINESS_ID)
    if not cfg:
        resp = VoiceResponse()
        speak(resp, "Konfigurace není dostupná.", lang)
        return Response(str(resp), mimetype="application/xml")

    type_key = call_type.get(sid, "prevention_checkup")
    base_duration = int(cfg["types"].get(type_key, 30))
    dur = base_duration + TURNOVER_MIN
    dbg(f"/offer: type_key='{type_key}', base_duration={base_duration}, turnover={TURNOVER_MIN}, total_duration={dur}")

    start_utc = datetime.now(timezone.utc)
    end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)

    # Get all free slots
    dbg(f"/offer: requesting slots with duration_min={dur} minutes")
    all_options = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=start_utc,
        end=end_utc,
        duration_min=dur,
        max_slots=15,  # Get more slots to filter from
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    dbg(f"/offer: received {len(all_options)} slots from Google")
    
    # Debug: check actual slot durations
    for i, slot in enumerate(all_options[:3]):  # Check first 3 slots
        slot_duration = (slot["end"] - slot["start"]).total_seconds() / 60
        dbg(f"/offer: slot {i+1} duration = {slot_duration:.1f} minutes ({slot['start']} to {slot['end']})")
    
    # Filter out slots that fall on days with all-day events (holidays, vacation, etc.)
    # This is a workaround for Google Calendar's "Free" all-day events
    holiday_keywords = ["out", "holiday", "vacation", "closed", "dovolená", "svátek", "zavřeno"]
    
    def is_holiday_day(slot_start: datetime) -> bool:
        """Check if the slot falls on a day marked as holiday/vacation."""
        try:
            # Get all-day events for this day
            day_start = slot_start.replace(hour=0, minute=0, second=0, microsecond=0)
            day_end = day_start + timedelta(days=1)
            
            # This would require access to the calendar events
            # For now, we'll implement a simple date-based check
            # You can extend this by adding specific holiday dates or integrating with a holiday API
            
            # Example: Check for weekends if you want to exclude them
            # if slot_start.weekday() >= 5:  # Saturday = 5, Sunday = 6
            #     return True
            
            return False  # Default: no holidays detected
        except Exception as e:
            dbg(f"Holiday check failed: {e}")
            return False
    
    # Filter out holiday days
    options = []
    for slot in all_options:
        if not is_holiday_day(slot["start"]):
            options.append(slot)
        else:
            dbg(f"Filtered out slot on holiday day: {slot['start']}")
    
    # Limit to requested number of slots
    options = options[:3]  # Offer up to 3 slots
    dbg(f"/offer found {len(options)} options")

    if not options:
        resp = VoiceResponse()
        msg = "Omlouvám se, nenašel jsem volné termíny." if lang.startswith("cs") else "Sorry, I couldn't find open times."
        speak(resp, msg, lang)
        return Response(str(resp), mimetype="application/xml")

    # Convert to local timezone and apply consolidation
    offer_list = [{"start": o["start"].astimezone(ZoneInfo(CLINIC_TZ)), "end": o["end"].astimezone(ZoneInfo(CLINIC_TZ))} for o in options]
    
    # Apply slot consolidation if enabled
    if CONSOLIDATE_SLOTS:
        dbg(f"Applying slot consolidation (duration: {dur} minutes)")
        original_count = len(offer_list)
        offer_list = consolidate_slots(offer_list, dur)
        dbg(f"Consolidated {original_count} slots to {len(offer_list)} slots")
    
    app.config.setdefault("OFFERS", {})[sid] = offer_list

    spoken = verbalize_slots(offer_list, lang)
    resp = VoiceResponse()
    
    # New prompt: ask if any of the days work
    if lang.startswith("cs"):
        speak(resp, f"Vyhovuje vám některý z následujících termínů? {spoken}", lang)
    else:
        speak(resp, f"Would any of the following times work for you? {spoken}", lang)
    
    # Record time selection directly
    resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

@app.route("/pick", methods=["POST"])
def pick():
    sid = request.form["CallSid"]
    lang = call_lang.get(sid, "cs-CZ")
    rec_url = request.form.get("RecordingUrl")
    speech = (request.form.get("SpeechResult") or "").lower().strip()
    
    if rec_url:
        dbg(f"/pick recording url={rec_url}")
        speech = transcribe(rec_url, lang_hint=lang).lower().strip()
        dbg(f"/pick transcribed selection='{speech}'")
    else:
        dbg(f"/pick sid={sid} speech='{speech}'")
    
    offers = app.config.get("OFFERS", {}).get(sid, [])
    picked = parse_time_from_speech(speech, offers, lang)

    resp = VoiceResponse()
    
    # Check if user explicitly says "no" to the offered slots
    if not picked and is_explicit_no(speech, lang):
        dbg(f"/pick detected explicit no: '{speech}'")
        return handle_alternative_request(sid, lang, resp)
    
    if not picked:
        # Check if user mentioned a weekday but there are multiple slots on that day
        weekday_patterns = {
            "pondeli": 0, "pondělí": 0, "pondeli": 0,
            "utery": 1, "úterý": 1, "utery": 1,
            "streda": 2, "středa": 2, "streda": 2,
            "ctvrtek": 3, "čtvrtek": 3, "ctvrtek": 3,
            "patek": 4, "pátek": 4, "patek": 4,
            "sobota": 5, "sobota": 5,
            "nedele": 6, "neděle": 6, "nedele": 6,
            "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
        }
        
        s_ascii = _strip_diacritics(speech.lower().strip())
        mentioned_weekday = None
        for word, weekday_num in weekday_patterns.items():
            if word in s_ascii:
                mentioned_weekday = weekday_num
                break
        
        if mentioned_weekday is not None:
            # User mentioned a weekday, check if there are multiple slots on that day
            day_offers = [o for o in offers if o["start"].weekday() == mentioned_weekday]
            if len(day_offers) > 1:
                # Multiple slots on that day, ask for clarification
                weekday_name = _WEEKDAYS_CS[mentioned_weekday] if lang.startswith("cs") else _WEEKDAYS_EN[mentioned_weekday]
                if lang.startswith("cs"):
                    speak(resp, f"Na {weekday_name} máme více termínů. Prosím, řekněte konkrétní čas.", lang)
                else:
                    speak(resp, f"On {weekday_name} we have multiple times. Please say the specific time.", lang)
                resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
                return Response(str(resp), mimetype="application/xml")
        
        # increment attempt counter and re-record
        tries = attempt_counts.get(sid, 0) + 1
        attempt_counts[sid] = tries
        if tries < MAX_PICK_ATTEMPTS:
            if lang.startswith("cs"):
                speak(resp, "Nerozuměla jsem. Můžete to prosím zopakovat?", lang)
            else:
                speak(resp, "I didn't catch that. Please say an exact time like 'nine o'clock' or 'eleven thirty'.", lang)
            resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
            return Response(str(resp), mimetype="application/xml")
        else:
            # too many failed attempts → graceful exit
            if lang.startswith("cs"):
                speak(resp, "Omlouvám se, stále jsem nerozuměl. Předám váš požadavek recepci, ozveme se vám.", lang)
            else:
                speak(resp, "Sorry, I still didn't understand. I'll pass this to the office and we'll call you back.", lang)
            # clean up per-call state
            app.config.get("OFFERS", {}).pop(sid, None)
            call_lang.pop(sid, None)
            call_type.pop(sid, None)
            call_transcript.pop(sid, None)
            attempt_counts.pop(sid, None)
            return Response(str(resp), mimetype="application/xml")

    # Book the appointment
    cfg = load_business_cfg(BUSINESS_ID)
    type_key = call_type.get(sid, "prevention_checkup")
    dur = int(cfg["types"].get(type_key, 30)) + TURNOVER_MIN

    start_local = picked["start"].replace(tzinfo=ZoneInfo(CLINIC_TZ))
    end_local = start_local + timedelta(minutes=dur)

    caller = request.form.get("From")
    when_text = format_when(start_local, lang)
    when_sms = format_when_sms(start_local, lang)

    dbg(f"/pick booking {start_local.isoformat()} -> {end_local.isoformat()} type={type_key}")
    
    try:
        GOOGLE.create_event(
            business_id=BUSINESS_ID,
            start=start_local,
            end=end_local,
            title=get_calendar_event_title(type_key, lang),
            attendee_phone=caller,
            attendee_email=None,
            notes=call_transcript.get(sid, ""),
        )
        
        # Confirm booking
        if messaging_enabled():
            if lang.startswith("cs"):
                speak(resp, f"Dobře! Potvrzuji termín {when_text}. Pošlu vám SMS. Budeme se na vás těšit! Nashledanou!", lang)
            else:
                speak(resp, f"Great! Booking confirmed for {when_text}. I'll text you the details. We'll be looking forward to seeing you! Goodbye!", lang)
        else:
            if lang.startswith("cs"):
                speak(resp, f"Dobře! Potvrzuji termín {when_text}. Budeme se na vás těšit! Nashledanou!", lang)
            else:
                speak(resp, f"Perfect! Booking confirmed for {when_text}. We'll be looking forward to seeing you! Goodbye!", lang)

        # Send SMS confirmation
        dbg(f"Available SMS templates: {list(sms_templates.keys())}")
        dbg(f"Booking templates: {list(sms_templates.get('booking', {}).keys())}")
        dbg(f"Language: {lang}")
        sms_tpl = sms_templates.get("booking", {}).get("cs-CZ" if lang.startswith("cs") else "en-US")
        dbg(f"SMS template: {sms_tpl}")
        dbg(f"Caller: {caller}")
        dbg(f"Messaging enabled: {messaging_enabled()}")
        if sms_tpl and caller and messaging_enabled():
            dbg(f"Attempting to send SMS to {caller}")
            send_sms(caller, sms_tpl.replace("{when}", when_sms))
        else:
            dbg(f"SMS not sent: template={bool(sms_tpl)}, caller={bool(caller)}, messaging_enabled={messaging_enabled()}")
            
    except Exception as e:
        print(f"❌ Booking failed: {e}")
        if lang.startswith("cs"):
            speak(resp, "Omlouvám se, tento čas byl právě obsazen. Nabídnu jiné.", lang)
        else:
            speak(resp, "Sorry, that slot was just taken. I'll offer new times.", lang)
        resp.redirect("/offer", method="POST")
        return Response(str(resp), mimetype="application/xml")

    # Clean up state
    app.config.get("OFFERS", {}).pop(sid, None)
    call_lang.pop(sid, None)
    call_type.pop(sid, None)
    call_transcript.pop(sid, None)
    attempt_counts.pop(sid, None)

    return Response(str(resp), mimetype="application/xml")

def handle_alternative_request(sid: str, lang: str, resp: VoiceResponse) -> Response:
    """Handle when user wants alternative slots instead of picking offered ones."""
    attempts = call_alternative_attempts.get(sid, 0) + 1
    call_alternative_attempts[sid] = attempts
    
    if attempts > MAX_ALTERNATIVE_ATTEMPTS:
        # After 3 attempts, force them to choose preference
        if lang.startswith("cs"):
            speak(resp, "Rozumím. Mohu nabídnout dvě možnosti: 1. Chcete slyšet další tři dostupné termíny? 2. Vybrat si dny, které vám vyhovují?", lang)
        else:
            speak(resp, "I understand. I have two options: 1. Do you want to hear three more available slots? 2. Do you want to set your own day preference?", lang)
        
        resp.record(action="/alternative_choice", method="POST", maxLength=20, timeout=10, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
    
    # Ask user what they prefer
    if lang.startswith("cs"):
        speak(resp, "Rozumím. Mohu nabídnout dvě možnosti: 1. Chcete slyšet další tři dostupné termíny? 2. Vybrat si dny, které vám vyhovují?", lang)
    else:
        speak(resp, "I understand. I have two options: 1. Do you want to hear three more available slots? 2. Do you want to set your own day preference?", lang)
    
    resp.record(action="/alternative_choice", method="POST", maxLength=20, timeout=10, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

@app.route("/alternative_choice", methods=["POST"])
def alternative_choice():
    """Handle user's choice between more slots or day preferences."""
    sid = request.form["CallSid"]
    lang = call_lang.get(sid, "cs-CZ")
    rec_url = request.form.get("RecordingUrl")
    speech = (request.form.get("SpeechResult") or "").lower().strip()
    
    if rec_url:
        dbg(f"/alternative_choice recording url={rec_url}")
        speech = transcribe(rec_url, lang_hint=lang).lower().strip()
        dbg(f"/alternative_choice transcribed='{speech}'")
    else:
        dbg(f"/alternative_choice sid={sid} speech='{speech}'")
    
    resp = VoiceResponse()
    s = _norm(speech)
    
    # Detect user's choice
    if lang.startswith("cs"):
        # Czech: detect preference for more slots vs day preference
        more_slots_patterns = ["1", "jedna", "prvni", "první", "dalsi", "další", "dalsi terminy", "další termíny", "dalsi casy", "další časy", "nejblizsi", "nejblizsi terminy", "klidne nabidnete", "nabidnete nejblizsi", "nabidnete", "klidne"]
        day_pref_patterns = ["2", "dva", "druha", "druhá", "druhy", "druhý", "preference", "preferenc", "vlastni", "vlastní", "dny", "dny vyhovuji", "vyhovuji", "vyhovují", "vyhovuje"]
    else:
        # English: detect preference for more slots vs day preference
        more_slots_patterns = ["1", "one", "first", "more", "more times", "more slots", "additional", "next"]
        day_pref_patterns = ["2", "two", "second", "preference", "prefer", "own", "days", "days work", "specific days"]
    
    if any(pattern in s for pattern in more_slots_patterns):
        # User wants more slots
        call_alternative_mode[sid] = "more_slots"
        dbg(f"/alternative_choice: user chose more slots")
        return offer_more_slots(sid, lang, resp)
    elif any(pattern in s for pattern in day_pref_patterns):
        # User wants to specify day preferences
        call_alternative_mode[sid] = "day_preference"
        dbg(f"/alternative_choice: user chose day preferences")
        return ask_for_day_preferences(sid, lang, resp)
    else:
        # Unclear choice, ask again
        if lang.startswith("cs"):
            speak(resp, "Nerozuměla jsem. Prosím řekněte buď 'jedna' pro další termíny nebo 'dva' pro vlastní preference.", lang)
        else:
            speak(resp, "I didn't understand. Please say either 'one' for more slots or 'two' for own preferences.", lang)
        resp.record(action="/alternative_choice", method="POST", maxLength=20, timeout=10, playBeep=False)
        return Response(str(resp), mimetype="application/xml")

def offer_more_slots(sid: str, lang: str, resp: VoiceResponse) -> Response:
    """Offer more available slots beyond the initial 3."""
    dbg(f"offering more slots for sid={sid}")
    
    # Get more slots (skip the first 3 that were already offered)
    cfg = load_business_cfg(BUSINESS_ID)
    type_key = call_type.get(sid, "prevention_checkup")
    dur = int(cfg["types"].get(type_key, 30)) + TURNOVER_MIN
    
    start_utc = datetime.now(timezone.utc)
    end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)
    
    # Get more slots (increase max_slots to get more options)
    all_options = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=start_utc,
        end=end_utc,
        duration_min=dur,
        max_slots=20,  # Get more slots to filter from
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    
    # Skip the first 3 slots that were already offered
    more_options = all_options[3:6]  # Offer slots 4-6
    
    if not more_options:
        if lang.startswith("cs"):
            speak(resp, "Omlouvám se, nemám další volné termíny. Můžete říct, které dny vám vyhovují?", lang)
        else:
            speak(resp, "I'm sorry, I don't have more available times. Can you tell me which days work for you?", lang)
        call_alternative_mode[sid] = "day_preference"
        return ask_for_day_preferences(sid, lang, resp)
    
    # Convert to local timezone and apply consolidation
    offer_list = [{"start": o["start"].astimezone(ZoneInfo(CLINIC_TZ)), "end": o["end"].astimezone(ZoneInfo(CLINIC_TZ))} for o in more_options]
    
    # Apply slot consolidation if enabled
    if CONSOLIDATE_SLOTS:
        dbg(f"Applying slot consolidation for more slots (duration: {dur} minutes)")
        original_count = len(offer_list)
        offer_list = consolidate_slots(offer_list, dur)
        dbg(f"Consolidated {original_count} more slots to {len(offer_list)} slots")
    
    app.config.setdefault("OFFERS", {})[sid] = offer_list
    
    spoken = verbalize_slots(offer_list, lang)
    
    # Use the same prompt format as initial offer
    if lang.startswith("cs"):
        speak(resp, f"Mohu vám některé z následujících termínů? {spoken}", lang)
    else:
        speak(resp, f"Would any of the following times work for you? {spoken}", lang)
    
    # Record time selection
    resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

def ask_for_day_preferences(sid: str, lang: str, resp: VoiceResponse) -> Response:
    """Ask user to specify which days they prefer."""
    if lang.startswith("cs"):
        speak(resp, "Dobře. Které dny v týdnu vám vyhovují? Například: pondělí a čtvrtek, nebo řekněte 'jakýkoliv den'.", lang)
    else:
        speak(resp, "Good. Which days of the week work for you? For example: Monday and Thursday, or say 'any day'.", lang)
    
    resp.record(action="/day_preferences", method="POST", maxLength=30, timeout=15, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

def cleanup_call_state(sid: str):
    """Clean up all call-related state variables."""
    app.config.get("OFFERS", {}).pop(sid, None)
    call_lang.pop(sid, None)
    call_type.pop(sid, None)
    call_transcript.pop(sid, None)
    attempt_counts.pop(sid, None)
    call_alternative_mode.pop(sid, None)
    call_day_preferences.pop(sid, None)
    call_alternative_attempts.pop(sid, None)

def cleanup_whatsapp_state(whatsapp_sid: str):
    """Clean up all WhatsApp-related state variables."""
    whatsapp_lang.pop(whatsapp_sid, None)
    whatsapp_type.pop(whatsapp_sid, None)
    whatsapp_transcript.pop(whatsapp_sid, None)
    whatsapp_alternative_mode.pop(whatsapp_sid, None)
    whatsapp_day_preferences.pop(whatsapp_sid, None)
    whatsapp_alternative_attempts.pop(whatsapp_sid, None)
    whatsapp_cancel_mode.pop(whatsapp_sid, None)
    whatsapp_cancel_appointment.pop(whatsapp_sid, None)
    whatsapp_cancel_phone.pop(whatsapp_sid, None)
    whatsapp_cancel_attempts.pop(whatsapp_sid, None)
    whatsapp_session_start.pop(whatsapp_sid, None)
    
    # Clean up WhatsApp offers
    app.config.get("WHATSAPP_OFFERS", {}).pop(whatsapp_sid, None)

@app.route("/day_preferences", methods=["POST"])
def day_preferences():
    """Handle user's day preferences and find available slots."""
    sid = request.form["CallSid"]
    lang = call_lang.get(sid, "cs-CZ")
    rec_url = request.form.get("RecordingUrl")
    speech = (request.form.get("SpeechResult") or "").lower().strip()
    
    if rec_url:
        dbg(f"/day_preferences recording url={rec_url}")
        speech = transcribe(rec_url, lang_hint=lang).lower().strip()
        dbg(f"/day_preferences transcribed='{speech}'")
    else:
        dbg(f"/day_preferences sid={sid} speech='{speech}'")
    
    resp = VoiceResponse()
    
    # Parse preferred days from speech
    preferred_days, weekend_days = parse_preferred_days(speech, lang)
    
    if not preferred_days:
        # Couldn't understand the days, ask again
        if lang.startswith("cs"):
            speak(resp, "Nerozuměla jsem dny. Prosím řekněte například: pondělí a čtvrtek, nebo 'jakýkoliv den'.", lang)
        else:
            speak(resp, "I didn't understand the days. Please say for example: Monday and Thursday, or 'any day'.", lang)
        resp.record(action="/day_preferences", method="POST", maxLength=30, timeout=15, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
    
    # Handle weekend days
    if weekend_days:
        if len(weekend_days) == len(preferred_days):
            # All selected days are weekends
            if lang.startswith("cs"):
                speak(resp, "Omlouvám se, ale víkendy jsou zavřené. Prosím vyberte pracovní dny, například: pondělí a čtvrtek.", lang)
            else:
                speak(resp, "I'm sorry, but weekends are closed. Please select weekdays, for example: Monday and Thursday.", lang)
            resp.record(action="/day_preferences", method="POST", maxLength=30, timeout=15, playBeep=False)
            return Response(str(resp), mimetype="application/xml")
        else:
            # Some days are weekends, warn but continue
            weekday_names = []
            if lang.startswith("cs"):
                weekday_names = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
            else:
                weekday_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            
            weekend_names = [weekday_names[day] for day in weekend_days]
            weekend_text = ", ".join(weekend_names)
            
            if lang.startswith("cs"):
                speak(resp, f"Víkendy ({weekend_text}) jsou zavřené, ale zkontroluji pracovní dny, které jste vybrali.", lang)
            else:
                speak(resp, f"Weekends ({weekend_text}) are closed, but I'll check the weekdays you selected.", lang)
    
    # Store preferred days (excluding weekends)
    weekday_days = [day for day in preferred_days if day < 5]  # Only weekdays (0-4)
    call_day_preferences[sid] = weekday_days
    dbg(f"/day_preferences: user prefers weekdays {weekday_days}")
    
    # Find available slots for preferred days
    return find_slots_for_preferred_days(sid, lang, resp)

def parse_preferred_days(speech: str, lang: str) -> tuple[list[int], list[int]]:
    """Parse weekday numbers from speech (0=Monday, 6=Sunday). Returns (weekdays, weekends)."""
    s = _norm(speech)
    preferred_days = []
    weekend_days = []
    
    # Czech weekday patterns (singular and plural forms)
    if lang.startswith("cs"):
        weekday_patterns = {
            # Singular forms
            "pondeli": 0, "pondělí": 0,
            "utery": 1, "úterý": 1,
            "streda": 2, "středa": 2,
            "ctvrtek": 3, "čtvrtek": 3,
            "patek": 4, "pátek": 4,
            "sobota": 5,
            "nedele": 6, "neděle": 6,
            # Plural forms
            "pondelky": 0, "pondělky": 0,
            "úterky": 1,  # Tuesday plural (unique key)
            "stredy": 2, "středy": 2,
            "ctvrtky": 3, "čtvrtky": 3,
            "patky": 4, "pátky": 4,
            "soboty": 5,
            "neděle": 6,  # Sunday plural (unique key)
        }
    else:
        # English weekday patterns (singular and plural forms)
        weekday_patterns = {
            # Singular forms
            "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, 
            "friday": 4, "saturday": 5, "sunday": 6,
            # Plural forms (English weekdays are the same in plural)
            "mondays": 0, "tuesdays": 1, "wednesdays": 2, "thursdays": 3,
            "fridays": 4, "saturdays": 5, "sundays": 6,
        }
    
    # Check for "any day" or similar expressions
    any_day_patterns = ["jakykoliv den", "jakýkoliv den", "kdykoliv", "kdykoli", "jaky den", "jaký den", "any day", "anytime", "whenever"]
    if any(pattern in s for pattern in any_day_patterns):
        # User wants any day - return all weekdays
        return list(range(5)), []  # Monday to Friday (0-4)
    
    # Find mentioned weekdays
    for word, weekday_num in weekday_patterns.items():
        normalized_word = _norm(word)
        if normalized_word in s and weekday_num not in preferred_days:
            preferred_days.append(weekday_num)
            # Check if it's a weekend day
            if weekday_num >= 5:  # Saturday = 5, Sunday = 6
                weekend_days.append(weekday_num)
    
    # No limit on number of days
    return preferred_days, weekend_days

def find_slots_for_preferred_days(sid: str, lang: str, resp: VoiceResponse) -> Response:
    """Find available slots for the user's preferred days."""
    preferred_days = call_day_preferences.get(sid, [])
    if not preferred_days:
        if lang.startswith("cs"):
            speak(resp, "Nenašel jsem preferované pracovní dny. Zkusím najít nejbližší termíny.", lang)
        else:
            speak(resp, "I couldn't find your preferred weekdays. I'll try to find the nearest available times.", lang)
        return offer_more_slots(sid, lang, resp)
    
    # Get available slots for preferred days
    cfg = load_business_cfg(BUSINESS_ID)
    type_key = call_type.get(sid, "prevention_checkup")
    base_duration = int(cfg["types"].get(type_key, 30))
    dur = base_duration + TURNOVER_MIN
    dbg(f"find_slots_for_preferred_days: type_key='{type_key}', base_duration={base_duration}, turnover={TURNOVER_MIN}, total_duration={dur}")
    
    start_utc = datetime.now(timezone.utc)
    end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)
    
    # Get all slots
    dbg(f"find_slots_for_preferred_days: requesting slots for {preferred_days} with working_hours={cfg.get('working_hours', {})}")
    all_options = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=start_utc,
        end=end_utc,
        duration_min=dur,
        max_slots=30,  # Get more slots to filter from
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    
    # Filter slots for preferred days
    preferred_slots = []
    dbg(f"find_slots_for_preferred_days: filtering {len(all_options)} total slots for weekdays {preferred_days}")
    for slot in all_options:
        slot_local = slot["start"].astimezone(ZoneInfo(CLINIC_TZ))
        if slot_local.weekday() in preferred_days:
            preferred_slots.append(slot)
            dbg(f"find_slots_for_preferred_days: found slot on {slot_local.strftime('%A %Y-%m-%d %H:%M')}")
    
    dbg(f"find_slots_for_preferred_days: found {len(preferred_slots)} slots for preferred weekdays")
    
    if not preferred_slots:
        # No slots on preferred days, try to find nearest slots instead
        dbg(f"find_slots_for_preferred_days: no slots found on preferred weekdays {preferred_days}, trying nearest slots")
        if lang.startswith("cs"):
            speak(resp, f"Nemám volné termíny ve vašich preferovaných dnech, ale nabídnu vám nejbližší dostupné termíny.", lang)
        else:
            speak(resp, f"I don't have available times on your preferred days, but I'll offer you the nearest available times.", lang)
        
        # Use all available slots instead of just preferred days
        offer_list = [{"start": o["start"].astimezone(ZoneInfo(CLINIC_TZ)), "end": o["end"].astimezone(ZoneInfo(CLINIC_TZ))} for o in all_options[:6]]
        
        # Apply slot consolidation if enabled
        if CONSOLIDATE_SLOTS:
            dbg(f"Applying slot consolidation for fallback slots (duration: {dur} minutes)")
            original_count = len(offer_list)
            offer_list = consolidate_slots(offer_list, dur)
            dbg(f"Consolidated {original_count} fallback slots to {len(offer_list)} slots")
        
        app.config.setdefault("OFFERS", {})[sid] = offer_list
        
        spoken = verbalize_slots(offer_list, lang)
        
        # Use the same prompt format as initial offer
        if lang.startswith("cs"):
            speak(resp, f"Vyhovují vám některé z následujících termínů? {spoken}", lang)
        else:
            speak(resp, f"Would any of the following times work for you? {spoken}", lang)
        
        # Record time selection
        resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
    
    # Group slots by day and take 2 slots from each preferred day (matching WhatsApp logic)
    slots_by_day = {}
    for slot in preferred_slots:
        slot_local = slot["start"].astimezone(ZoneInfo(CLINIC_TZ))
        day_key = slot_local.date()
        if day_key not in slots_by_day:
            slots_by_day[day_key] = []
        slots_by_day[day_key].append(slot)
    
    # Take up to 2 slots from each preferred day, but limit to 6 total slots max
    enhanced_offer_list = []
    days_processed = 0
    max_days = 3  # Limit to 3 days to keep total slots manageable
    
    for day_date, day_slots in sorted(slots_by_day.items()):
        if days_processed >= max_days or len(enhanced_offer_list) >= 6:
            break
            
        # Sort slots by time and take first 2
        day_slots_sorted = sorted(day_slots, key=lambda x: x["start"])
        slots_to_add = day_slots_sorted[:2]
        
        for slot in slots_to_add:
            enhanced_offer_list.append({
                "start": slot["start"].astimezone(ZoneInfo(CLINIC_TZ)),
                "end": slot["end"].astimezone(ZoneInfo(CLINIC_TZ))
            })
        
        days_processed += 1
    
    # Apply slot consolidation if enabled
    if CONSOLIDATE_SLOTS:
        dbg(f"Applying slot consolidation for enhanced preferred days (duration: {dur} minutes)")
        original_count = len(enhanced_offer_list)
        enhanced_offer_list = consolidate_slots(enhanced_offer_list, dur)
        dbg(f"Consolidated {original_count} enhanced preferred slots to {len(enhanced_offer_list)} slots")
    
    app.config.setdefault("OFFERS", {})[sid] = enhanced_offer_list
    
    spoken = verbalize_slots(enhanced_offer_list, lang)
    
    # Use the same prompt format as initial offer
    if lang.startswith("cs"):
        speak(resp, f"Vyhovují vám některé z následujících termínů? {spoken}", lang)
    else:
        speak(resp, f"Would any of the following times work for you? {spoken}", lang)
    
    # Record time selection
    resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

@app.route("/no_preferred_slots", methods=["POST"])
def no_preferred_slots():
    """Handle when no slots are available on user's preferred days."""
    sid = request.form["CallSid"]
    lang = call_lang.get(sid, "cs-CZ")
    rec_url = request.form.get("RecordingUrl")
    speech = (request.form.get("SpeechResult") or "").lower().strip()
    
    if rec_url:
        dbg(f"/no_preferred_slots recording url={rec_url}")
        speech = transcribe(rec_url, lang_hint=lang).lower().strip()
        dbg(f"/no_preferred_slots transcribed='{speech}'")
    else:
        dbg(f"/no_preferred_slots sid={sid} speech='{speech}'")
    
    resp = VoiceResponse()
    s = _norm(speech)
    
    # Detect user's choice
    if lang.startswith("cs"):
        # Czech: detect preference for nearest slots vs other days
        nearest_patterns = ["nejblizsi", "nejblizsi terminy", "nejblizsi casy", "k temto dnum", "k dnům", "nejblizsi termin", "nejblizsi terminy", "klidne nabidnete", "nabidnete nejblizsi"]
        other_days_patterns = ["jine dny", "jiné dny", "jine terminy", "jiné termíny", "jine casy", "jiné časy"]
    else:
        # English: detect preference for nearest slots vs other days
        nearest_patterns = ["nearest", "nearest times", "nearest slots", "to these days", "closest"]
        other_days_patterns = ["other days", "different days", "other times", "different times"]
    
    if any(pattern in s for pattern in nearest_patterns):
        # User wants nearest slots to their preferred days
        dbg(f"/no_preferred_slots: user chose nearest slots")
        return find_nearest_slots_to_preferred_days(sid, lang, resp)
    elif any(pattern in s for pattern in other_days_patterns):
        # User wants other days
        dbg(f"/no_preferred_slots: user chose other days")
        return ask_for_day_preferences(sid, lang, resp)
    else:
        # Unclear choice, ask again
        if lang.startswith("cs"):
            speak(resp, "Nerozuměla jsem. Prosím řekněte buď 'nejbližší termíny' nebo 'jiné dny'.", lang)
        else:
            speak(resp, "I didn't understand. Please say either 'nearest times' or 'other days'.", lang)
        resp.record(action="/no_preferred_slots", method="POST", maxLength=20, timeout=10, playBeep=False)
        return Response(str(resp), mimetype="application/xml")

def find_nearest_slots_to_preferred_days(sid: str, lang: str, resp: VoiceResponse) -> Response:
    """Find slots closest to the user's preferred days."""
    preferred_days = call_day_preferences.get(sid, [])
    if not preferred_days:
        return offer_more_slots(sid, lang, resp)
    
    # Get available slots
    cfg = load_business_cfg(BUSINESS_ID)
    type_key = call_type.get(sid, "prevention_checkup")
    dur = int(cfg["types"].get(type_key, 30)) + TURNOVER_MIN
    
    start_utc = datetime.now(timezone.utc)
    end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)
    
    all_options = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=start_utc,
        end=end_utc,
        duration_min=dur,
        max_slots=30,
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    
    # Score slots by distance to preferred days
    scored_slots = []
    for slot in all_options:
        slot_local = slot["start"].astimezone(ZoneInfo(CLINIC_TZ))
        slot_weekday = slot_local.weekday()
        
        # Calculate minimum distance to any preferred day
        min_distance = min(abs(slot_weekday - pref_day) for pref_day in preferred_days)
        # Wrap around for weekend (e.g., Sunday to Monday = 1, not 6)
        min_distance = min(min_distance, 7 - min_distance)
        
        scored_slots.append((slot, min_distance))
    
    # Sort by distance (closest first) and take top 6
    scored_slots.sort(key=lambda x: x[1])
    nearest_slots = [slot for slot, distance in scored_slots[:6]]
    
    if not nearest_slots:
        if lang.startswith("cs"):
            speak(resp, "Omlouvám se, nemám žádné volné termíny. Ozvěte se prosím později.", lang)
        else:
            speak(resp, "I'm sorry, I don't have any available times. Please call back later.", lang)
        cleanup_call_state(sid)
        return Response(str(resp), mimetype="application/xml")
    
    # Convert to local timezone and apply consolidation
    offer_list = [{"start": o["start"].astimezone(ZoneInfo(CLINIC_TZ)), "end": o["end"].astimezone(ZoneInfo(CLINIC_TZ))} for o in nearest_slots]
    
    # Apply slot consolidation if enabled
    if CONSOLIDATE_SLOTS:
        dbg(f"Applying slot consolidation for nearest slots (duration: {dur} minutes)")
        original_count = len(offer_list)
        offer_list = consolidate_slots(offer_list, dur)
        dbg(f"Consolidated {original_count} nearest slots to {len(offer_list)} slots")
    
    app.config.setdefault("OFFERS", {})[sid] = offer_list
    
    spoken = verbalize_slots(offer_list, lang)
    speak(resp, spoken, lang)
    
    # Record time selection
    resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

def cleanup_call_state(sid: str):
    """Clean up state for a call."""
    app.config.get("OFFERS", {}).pop(sid, None)
    call_lang.pop(sid, None)
    call_type.pop(sid, None)
    call_transcript.pop(sid, None)
    attempt_counts.pop(sid, None)
    call_day_preferences.pop(sid, None)
    # Clean up cancellation state
    call_cancel_mode.pop(sid, None)
    call_cancel_appointment.pop(sid, None)
    call_cancel_phone.pop(sid, None)
    call_cancel_attempts.pop(sid, None)

def handle_cancellation_request(sid: str, lang: str):
    """Handle initial cancellation request - find appointments and offer choices."""
    phone = call_cancel_phone.get(sid, "")
    cancel_mode = call_cancel_mode.get(sid, "cancel")
    
    dbg(f"handle_cancellation_request: phone='{phone}', mode='{cancel_mode}'")
    
    # Find appointments by phone number
    appointments = find_appointments_by_phone(phone)
    dbg(f"handle_cancellation_request: found {len(appointments)} appointments")
    
    resp = VoiceResponse()
    
    if not appointments:
        # No appointments found
        if lang.startswith("cs"):
            speak(resp, "Nevidím žádné rezervace pro toto telefonní číslo. Prosím zkontrolujte číslo nebo zavolejte později.", lang)
        else:
            speak(resp, "I don't see any appointments for this phone number. Please check the number or call back later.", lang)
        cleanup_call_state(sid)
        return Response(str(resp), mimetype="application/xml")
    
    # Try to parse appointment from speech
    speech = call_transcript.get(sid, "")
    selected_appointment = parse_appointment_from_speech(speech, appointments, lang)
    
    # Check if user mentioned a specific time that doesn't match
    mentioned_time = extract_mentioned_time(speech, lang)
    if mentioned_time and selected_appointment:
        appointment_time = selected_appointment["start"].strftime("%H:%M")
        if mentioned_time != appointment_time:
            # User mentioned wrong time, inform them of the correct time
            if lang.startswith("cs"):
                speak(resp, f"Nevidím rezervaci na {mentioned_time}, ale mám rezervaci na {appointment_time}. Je to ta rezervace, kterou chcete zrušit?", lang)
            else:
                speak(resp, f"I don't see an appointment at {mentioned_time}, but I have one at {appointment_time}. Is this the appointment you want to cancel?", lang)
            call_cancel_appointment[sid] = selected_appointment
            resp.record(action="/confirm_wrong_time", method="POST", maxLength=10, timeout=5, playBeep=False)
            return Response(str(resp), mimetype="application/xml")
    
    if selected_appointment:
        # Found specific appointment, offer cancel vs reschedule
        call_cancel_appointment[sid] = selected_appointment
        return offer_cancel_or_reschedule(sid, lang, selected_appointment)
    
    # Multiple appointments or unclear which one
    if len(appointments) == 1:
        # Only one appointment, use it
        call_cancel_appointment[sid] = appointments[0]
        return offer_cancel_or_reschedule(sid, lang, appointments[0])
    
    # Multiple appointments - list them for user to choose
    return list_appointments_for_choice(sid, lang, appointments)

def offer_cancel_or_reschedule(sid: str, lang: str, appointment: dict):
    """Offer user to cancel completely or reschedule the appointment."""
    start = appointment["start"]
    formatted_time = format_when(start, lang)
    
    resp = VoiceResponse()
    
    mode = call_cancel_mode.get(sid, "unknown")
    dbg(f"offer_cancel_or_reschedule: mode='{mode}', sid='{sid}'")
    
    if lang.startswith("cs"):
        action = "zrušit" if mode == "cancel" else "změnit"
        dbg(f"offer_cancel_or_reschedule: Czech action='{action}' for mode='{mode}'")
        speak(resp, f"Rozumím, chcete {action} termín na {formatted_time}. Chcete termín úplně zrušit nebo změnit?", lang)
    else:
        action = "cancel" if mode == "cancel" else "reschedule"
        dbg(f"offer_cancel_or_reschedule: English action='{action}' for mode='{mode}'")
        speak(resp, f"I understand you want to {action} your appointment on {formatted_time}. Would you like to cancel the appointment completely or reschedule it?", lang)
    
    resp.record(action="/cancel_choice", method="POST", maxLength=10, timeout=5, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

def list_appointments_for_choice(sid: str, lang: str, appointments: list[dict]):
    """List multiple appointments for user to choose from."""
    resp = VoiceResponse()
    
    if lang.startswith("cs"):
        speak(resp, "Máte více rezervací. Kterou chcete zrušit nebo změnit?", lang)
    else:
        speak(resp, "You have multiple appointments. Which one would you like to cancel or change?", lang)
    
    # List appointments
    for i, appointment in enumerate(appointments[:5], 1):  # Limit to 5
        start = appointment["start"]
        formatted_time = format_when(start, lang)
        
        if lang.startswith("cs"):
            ordinal = _czech_ordinal(i)
            speak(resp, f"{ordinal} termín: {formatted_time}", lang)
        else:
            speak(resp, f"{i}. {formatted_time}", lang)
    
    if lang.startswith("cs"):
        speak(resp, "Řekněte prosím 'první' nebo 'druhý' termín.", lang)
    else:
        speak(resp, "Please say 'first' or 'second' appointment.", lang)
    
    resp.record(action="/select_appointment", method="POST", maxLength=5, timeout=5, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

@app.route("/cancel_choice", methods=["POST"])
def cancel_choice():
    """Handle user's choice to cancel or reschedule."""
    sid = request.form["CallSid"]
    lang = call_lang.get(sid, "cs-CZ")
    rec_url = request.form.get("RecordingUrl")
    speech = (request.form.get("SpeechResult") or "").lower().strip()
    
    if rec_url:
        speech = transcribe(rec_url, lang_hint=lang).lower().strip()
    
    resp = VoiceResponse()
    s = _norm(speech)
    dbg(f"cancel_choice: speech='{speech}', normalized='{s}'")
    
    # Detect user's choice
    if lang.startswith("cs"):
        cancel_patterns = ["zrusit", "zrušit", "uplne zrusit", "úplně zrušit", "zrusit uplne", "zrušit úplně", "ne", "nechci"]
        reschedule_patterns = ["zmenit", "presunout", "jiny termin", "jiný termín", "ano", "chci", "prebukovat", "přebookovat"]
    else:
        cancel_patterns = ["cancel", "cancel completely", "no", "don't want"]
        reschedule_patterns = ["reschedule", "change", "move", "different time", "yes", "want"]
    
    cancel_match = any(pattern in s for pattern in cancel_patterns)
    reschedule_match = any(pattern in s for pattern in reschedule_patterns)
    dbg(f"cancel_choice: cancel_match={cancel_match}, reschedule_match={reschedule_match}")
    dbg(f"cancel_choice: checking cancel patterns {cancel_patterns} against '{s}'")
    dbg(f"cancel_choice: checking reschedule patterns {reschedule_patterns} against '{s}'")
    
    if cancel_match and "ne" not in s and "nechci" not in s:
        # User wants to cancel completely (but not "ne" or "nechci")
        return cancel_appointment(sid, lang)
    elif reschedule_match and "ne" not in s and "nechci" not in s:
        # User wants to reschedule (but not "ne" or "nechci")
        return start_reschedule_flow(sid, lang)
    elif "ne" in s or "nechci" in s:
        # User says "no" - they don't want this appointment, list all appointments
        phone = call_cancel_phone.get(sid, "")
        appointments = find_appointments_by_phone(phone)
        if len(appointments) > 1:
            return list_appointments_for_choice(sid, lang, appointments)
        else:
            # Only one appointment but user says no - something is wrong
            if lang.startswith("cs"):
                speak(resp, "Omlouvám se za zmatení. Prosím zavolejte znovu a uveďte správný čas rezervace.", lang)
            else:
                speak(resp, "I'm sorry for the confusion. Please call back and provide the correct appointment time.", lang)
            cleanup_call_state(sid)
            return Response(str(resp), mimetype="application/xml")
    else:
        # Unclear choice, ask again
        if lang.startswith("cs"):
            speak(resp, "Nerozuměla jsem. Prosím řekněte 'zrušit' nebo 'změnit'.", lang)
        else:
            speak(resp, "I didn't understand. Please say 'cancel' or 'reschedule'.", lang)
        resp.record(action="/cancel_choice", method="POST", maxLength=10, timeout=5, playBeep=False)
        return Response(str(resp), mimetype="application/xml")

def cancel_appointment(sid: str, lang: str):
    """Cancel the appointment completely."""
    appointment = call_cancel_appointment.get(sid)
    if not appointment:
        resp = VoiceResponse()
        if lang.startswith("cs"):
            speak(resp, "Omlouvám se, došlo k chybě. Zkuste to prosím znovu.", lang)
        else:
            speak(resp, "I'm sorry, there was an error. Please try again.", lang)
        cleanup_call_state(sid)
        return Response(str(resp), mimetype="application/xml")
    
    try:
        # Delete appointment from Google Calendar
        GOOGLE.delete_event(BUSINESS_ID, appointment["id"])
        
        resp = VoiceResponse()
        if lang.startswith("cs"):
            speak(resp, "Termín byl zrušen. Děkujeme za zavolání a přejeme hezký zbytek dne. Nashledanou.", lang)
        else:
            speak(resp, "The appointment has been cancelled. Thank you for calling. Have a nice rest of the day. Goodbye.", lang)
        
        cleanup_call_state(sid)
        return Response(str(resp), mimetype="application/xml")
        
    except Exception as e:
        print(f"❌ Error cancelling appointment: {e}")
        resp = VoiceResponse()
        if lang.startswith("cs"):
            speak(resp, "Omlouvám se, došlo k chybě při rušení termínu. Zkuste to prosím znovu.", lang)
        else:
            speak(resp, "I'm sorry, there was an error cancelling the appointment. Please try again.", lang)
        cleanup_call_state(sid)
        return Response(str(resp), mimetype="application/xml")

def start_reschedule_flow(sid: str, lang: str):
    """Start the reschedule flow using existing preference logic."""
    appointment = call_cancel_appointment.get(sid)
    if not appointment:
        resp = VoiceResponse()
        if lang.startswith("cs"):
            speak(resp, "Omlouvám se, došlo k chybě. Zkuste to prosím znovu.", lang)
        else:
            speak(resp, "I'm sorry, there was an error. Please try again.", lang)
        cleanup_call_state(sid)
        return Response(str(resp), mimetype="application/xml")
    
    # Set up for rescheduling - use existing alternative flow logic
    call_alternative_mode[sid] = "reschedule"
    call_alternative_attempts[sid] = 0
    
    resp = VoiceResponse()
    if lang.startswith("cs"):
        speak(resp, "Mám nabídnout nejbližší dostupné termíny nebo máte preferované dny?", lang)
    else:
        speak(resp, "Should I offer the nearest available times or do you have preferred days?", lang)
    
    resp.record(action="/alternative_choice", method="POST", maxLength=15, timeout=8, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

@app.route("/confirm_wrong_time", methods=["POST"])
def confirm_wrong_time():
    """Handle user's confirmation when they mentioned wrong time."""
    sid = request.form["CallSid"]
    lang = call_lang.get(sid, "cs-CZ")
    rec_url = request.form.get("RecordingUrl")
    speech = (request.form.get("SpeechResult") or "").lower().strip()
    
    if rec_url:
        speech = transcribe(rec_url, lang_hint=lang).lower().strip()
    
    resp = VoiceResponse()
    s = _norm(speech)
    
    # Detect user's confirmation
    if lang.startswith("cs"):
        yes_patterns = ["ano", "jo", "ano je", "jo je", "ano to je", "jo to je", "správně", "správne"]
        no_patterns = ["ne", "ne není", "ne neni", "ne to není", "ne to neni"]
    else:
        yes_patterns = ["yes", "yeah", "yep", "correct", "right", "that's right"]
        no_patterns = ["no", "nope", "not", "wrong", "that's not"]
    
    if any(pattern in s for pattern in yes_patterns):
        # User confirms this is the right appointment
        return offer_cancel_or_reschedule(sid, lang, call_cancel_appointment.get(sid))
    elif any(pattern in s for pattern in no_patterns):
        # User says this is not the right appointment - list all appointments for selection
        phone = call_cancel_phone.get(sid, "")
        appointments = find_appointments_by_phone(phone)
        
        if len(appointments) > 1:
            # List all appointments for user to choose from
            return list_appointments_for_choice(sid, lang, appointments)
        else:
            # Only one appointment, but user says it's wrong - something is wrong
            if lang.startswith("cs"):
                speak(resp, "Omlouvám se za zmatení. Prosím zavolejte znovu a uveďte správný čas rezervace.", lang)
            else:
                speak(resp, "I'm sorry for the confusion. Please call back and provide the correct appointment time.", lang)
            cleanup_call_state(sid)
            return Response(str(resp), mimetype="application/xml")
    else:
        # Unclear response, ask again
        if lang.startswith("cs"):
            speak(resp, "Nerozuměla jsem. Prosím řekněte 'ano' nebo 'ne'.", lang)
        else:
            speak(resp, "I didn't understand. Please say 'yes' or 'no'.", lang)
        resp.record(action="/confirm_wrong_time", method="POST", maxLength=10, timeout=5, playBeep=False)
        return Response(str(resp), mimetype="application/xml")

@app.route("/select_appointment", methods=["POST"])
def select_appointment():
    """Handle user's selection of which appointment to cancel/reschedule."""
    sid = request.form["CallSid"]
    lang = call_lang.get(sid, "cs-CZ")
    rec_url = request.form.get("RecordingUrl")
    speech = (request.form.get("SpeechResult") or "").lower().strip()
    
    if rec_url:
        speech = transcribe(rec_url, lang_hint=lang).lower().strip()
    
    resp = VoiceResponse()
    s = _norm(speech)
    
    # Find appointments for this call
    phone = call_cancel_phone.get(sid, "")
    appointments = find_appointments_by_phone(phone)
    
    # Try to parse number from speech
    selected_index = None
    for i in range(1, min(len(appointments) + 1, 6)):
        # Check for numeric patterns
        if str(i) in s or _norm(str(i)) in s:
            selected_index = i - 1
            break
        
        # Check for Czech ordinal words
        if lang.startswith("cs"):
            ordinal_word = _czech_ordinal(i)
            if ordinal_word in s or _norm(ordinal_word) in s:
                selected_index = i - 1
                break
    
    if selected_index is not None and selected_index < len(appointments):
        # User selected an appointment
        selected_appointment = appointments[selected_index]
        call_cancel_appointment[sid] = selected_appointment
        return offer_cancel_or_reschedule(sid, lang, selected_appointment)
    else:
        # Unclear selection, ask again
        if lang.startswith("cs"):
            speak(resp, "Řekněte prosím 'první' nebo 'druhý' termín.", lang)
        else:
            speak(resp, "Please say 'first' or 'second' appointment.", lang)
        resp.record(action="/select_appointment", method="POST", maxLength=5, timeout=5, playBeep=False)
        return Response(str(resp), mimetype="application/xml")

# ─────────────────────────────────────────────────────────────────────────────
# Test/health endpoints
@app.route("/test", methods=["GET"])
def test():
    return {
        "business_id": BUSINESS_ID,
        "tz": CLINIC_TZ,
        "google_token": have_google_token(BUSINESS_ID),
        "messaging_enabled": messaging_enabled(),
        "whatsapp_enabled": WHATSAPP_ENABLED,
        "whatsapp_from": WHATSAPP_FROM,
    }

@app.route("/", methods=["GET"])
def index():
    return "Medik IVR — Calendar‑first Appointment Booking System"

# ─────────────────────────────────────────────────────────────────────────────
# WhatsApp Integration
@app.route("/webhook/whatsapp", methods=["POST"])
def whatsapp_webhook():
    """Handle incoming WhatsApp messages from Twilio."""
    if not WHATSAPP_ENABLED:
        print("⚠️ WhatsApp disabled, ignoring webhook")
        return Response("WhatsApp disabled", status=200)
    
    # Extract WhatsApp message data
    message_sid = request.form.get("MessageSid")
    from_number = request.form.get("From")  # WhatsApp number
    to_number = request.form.get("To")      # Your Twilio WhatsApp number
    body = request.form.get("Body", "").strip()
    num_media = int(request.form.get("NumMedia", "0"))
    
    print(f"📱 WhatsApp message from {from_number}: {body}")
    
    # Create unique session ID for this WhatsApp conversation
    whatsapp_sid = f"whatsapp_{from_number}_{int(time.time())}"
    
    # Initialize WhatsApp session if new
    if from_number not in [sid.split('_')[1] for sid in whatsapp_lang.keys() if sid.startswith('whatsapp_')]:
        whatsapp_lang[whatsapp_sid] = None
        whatsapp_transcript[whatsapp_sid] = ""
        whatsapp_type[whatsapp_sid] = None
        whatsapp_session_start[whatsapp_sid] = datetime.now()
        # Store phone number for all sessions (not just cancellations)
        whatsapp_cancel_phone[whatsapp_sid] = from_number
        print(f"🆕 New WhatsApp session: {whatsapp_sid}")
    
    # Find existing session for this number
    existing_sid = None
    for sid in whatsapp_lang.keys():
        if sid.startswith('whatsapp_') and sid.split('_')[1] == from_number:
            existing_sid = sid
            break
    
    if existing_sid:
        whatsapp_sid = existing_sid
        # Update transcript
        whatsapp_transcript[whatsapp_sid] = (whatsapp_transcript.get(whatsapp_sid, "") + f"\nUser: {body}").strip()
        # Ensure phone number is stored for existing sessions too
        if whatsapp_sid not in whatsapp_cancel_phone:
            whatsapp_cancel_phone[whatsapp_sid] = from_number
    
    # Process the message
    print(f"🐛 WhatsApp processing: sid={whatsapp_sid}, phone={from_number}, stored_phone={whatsapp_cancel_phone.get(whatsapp_sid, 'NOT_FOUND')}")
    response = process_whatsapp_message(whatsapp_sid, from_number, body)
    
    # Send response back via Twilio
    if twilio_client and response:
        try:
            # Clean up phone number format - remove any existing whatsapp: prefix
            clean_phone = from_number.replace("whatsapp:", "")
            
            twilio_client.messages.create(
                body=response,
                from_=f"whatsapp:{WHATSAPP_FROM}",
                to=f"whatsapp:{clean_phone}"
            )
            print(f"📤 WhatsApp response sent: {response}")
        except Exception as e:
            print(f"❌ Failed to send WhatsApp response: {e}")
    
    return Response("OK", status=200)

def process_whatsapp_message(whatsapp_sid: str, from_number: str, body: str) -> str:
    """Process WhatsApp message and return appropriate response."""
    body_lower = body.lower().strip()
    
    # Detect language if not set
    if not whatsapp_lang.get(whatsapp_sid):
        if any(word in body_lower for word in ["dobrý", "dobry", "potřebuji", "potrebuji", "objednat", "termín", "termin"]):
            whatsapp_lang[whatsapp_sid] = "cs-CZ"
        else:
            whatsapp_lang[whatsapp_sid] = "cs-CZ"
    
    lang = whatsapp_lang[whatsapp_sid]
    
    # Detect cancellation intent first
    cancel_intent = detect_cancel_intent(body, lang)
    if cancel_intent:
        whatsapp_cancel_mode[whatsapp_sid] = cancel_intent
        whatsapp_cancel_phone[whatsapp_sid] = from_number
        whatsapp_cancel_attempts[whatsapp_sid] = 0
        return handle_whatsapp_cancellation(whatsapp_sid, lang)
    
    # Detect appointment type if not set
    if not whatsapp_type.get(whatsapp_sid):
        appt_type = detect_appt_type(body)
        if appt_type and appt_type != "generic":
            whatsapp_type[whatsapp_sid] = appt_type
            return offer_whatsapp_slots(whatsapp_sid, lang)
    
    # Handle slot selection
    if whatsapp_type.get(whatsapp_sid):
        return handle_whatsapp_slot_selection(whatsapp_sid, body, lang)
    
    # Default greeting
    if lang.startswith("cs"):
        return "Dobrý den! Jak vám mohu pomoci? Můžete se objednat na:\n• Dentální hygienu\n• Preventivní prohlídku\n• Plombu\n• Ošetření kořenových kanálků\n• Extrakci zubu\n\nNebo chcete zrušit/změnit existující termín?"
    else:
        return "Hello! How can I help you? You can book:\n• Dental hygiene\n• Prevention checkup\n• Filling\n• Root canal treatment\n• Tooth extraction\n\nOr do you want to cancel/reschedule an existing appointment?"

def handle_whatsapp_cancellation(whatsapp_sid: str, lang: str) -> str:
    """Handle WhatsApp cancellation request."""
    phone = whatsapp_cancel_phone.get(whatsapp_sid, "")
    appointments = find_appointments_by_phone(phone)
    
    if not appointments:
        if lang.startswith("cs"):
            return "Nenašla jsem žádné rezervace pro vaše telefonní číslo. Prosím zkontrolujte číslo nebo zavolejte na recepci."
        else:
            return "I couldn't find any appointments for your phone number. Please check the number or call reception."
    
    if len(appointments) == 1:
        # Single appointment - offer cancel/reschedule
        whatsapp_cancel_appointment[whatsapp_sid] = appointments[0]
        return offer_whatsapp_cancel_or_reschedule(whatsapp_sid, lang, appointments[0])
    else:
        # Multiple appointments - list them
        return list_whatsapp_appointments(whatsapp_sid, lang, appointments)

def offer_whatsapp_slots(whatsapp_sid: str, lang: str) -> str:
    """Offer available slots via WhatsApp."""
    type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
    
    # Load business configuration
    cfg = load_business_cfg(BUSINESS_ID)
    if not cfg:
        if lang.startswith("cs"):
            return "Omlouvám se, ale došlo k chybě při načítání konfigurace. Prosím zavolejte na recepci."
        else:
            return "I'm sorry, but there was an error loading configuration. Please call reception."
    
    # Get appointment duration
    duration_min = int(cfg["types"].get(type_key, 30)) + TURNOVER_MIN
    
    slots = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=datetime.now(ZoneInfo(CLINIC_TZ)),
        end=datetime.now(ZoneInfo(CLINIC_TZ)) + timedelta(days=LOOKAHEAD_DAYS),
        duration_min=duration_min,
        max_slots=15,
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    
    if not slots:
        if lang.startswith("cs"):
            return "Omlouvám se, ale momentálně nemám žádné volné termíny. Zkuste to prosím později nebo zavolejte na recepci."
        else:
            return "I'm sorry, but I don't have any available slots right now. Please try later or call reception."
    
    # Format slots for WhatsApp
    slot_text = format_whatsapp_slots(slots, lang)
    
    # Store the offers for this WhatsApp session so number selection works
    app.config.setdefault("WHATSAPP_OFFERS", {})[whatsapp_sid] = slots[:3]  # Store first 3 slots
    
    if lang.startswith("cs"):
        return f"Vidím volné termíny pro {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nŘekněte mi prosím, který termín vám vyhovuje, nebo napište 'více možností' pro další termíny."
    else:
        return f"I see available slots for {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nPlease tell me which time works for you, or write 'more options' for additional times."

def format_whatsapp_slots(slots: list[dict], lang: str) -> str:
    """Format slots for WhatsApp display."""
    formatted = []
    for i, slot in enumerate(slots[:3], 1):  # Show first 3 slots
        dt = slot["start"]
        if lang.startswith("cs"):
            formatted.append(f"{i}. {format_when_sms(dt, lang)}")
        else:
            formatted.append(f"{i}. {format_when_sms(dt, lang)}")
    return "\n".join(formatted)

def get_appointment_type_name(type_key: str, lang: str) -> str:
    """Get localized appointment type name."""
    if lang.startswith("cs"):
        names = {
            "dental_hygiene": "dentální hygienu",
            "prevention_checkup": "preventivní prohlídku",
            "filling": "plombu",
            "root_canal": "ošetření kořenových kanálků",
            "extraction": "extrakci zubu"
        }
    else:
        names = {
            "dental_hygiene": "dental hygiene",
            "prevention_checkup": "prevention checkup",
            "filling": "filling",
            "root_canal": "root canal treatment",
            "extraction": "tooth extraction"
        }
    return names.get(type_key, type_key)

def get_calendar_event_title(type_key: str, lang: str) -> str:
    """Get unified calendar event title based on language setting."""
    if lang.startswith("cs"):
        # Czech titles for calendar
        titles = {
            "dental_hygiene": "Zubní ordinace — Dentální hygiena",
            "prevention_checkup": "Zubní ordinace — Preventivní prohlídka",
            "filling": "Zubní ordinace — Plomba",
            "root_canal": "Zubní ordinace — Ošetření kořenových kanálků",
            "extraction": "Zubní ordinace — Extrakce zubu"
        }
    else:
        # English titles for calendar
        titles = {
            "dental_hygiene": "Dentist — Dental Hygiene",
            "prevention_checkup": "Dentist — Prevention Checkup",
            "filling": "Dentist — Filling",
            "root_canal": "Dentist — Root Canal Treatment",
            "extraction": "Dentist — Tooth Extraction"
        }
    return titles.get(type_key, f"Dentist — {type_key.replace('_',' ').title()}")

def handle_whatsapp_slot_selection(whatsapp_sid: str, body: str, lang: str) -> str:
    """Handle user's slot selection via WhatsApp."""
    body_lower = body.lower().strip()
    
    # Check for "more options" request first (with and without diacritics)
    more_options_patterns = [
        "vice moznosti", "více možností", "vice moznost", "více možnost",
        "dalsi moznosti", "další možnosti", "dalsi moznost", "další možnost",
        "jine casy", "jiné časy", "jine terminy", "jiné termíny",
        "more options", "other times", "different times"
    ]
    
    # Check for choice between more slots (1) or day preferences (2)
    if body_lower in ["1", "jedna", "one", "prvni", "první"]:
        # User chose more slots
        return handle_whatsapp_more_slots(whatsapp_sid, lang)
    elif body_lower in ["2", "dva", "two", "druha", "druhá", "druhy", "druhý"]:
        # User chose day preferences
        whatsapp_alternative_mode[whatsapp_sid] = "day_preference"
        return handle_whatsapp_day_preferences(whatsapp_sid, lang)
    
    # Check if user is setting day preferences
    if whatsapp_alternative_mode.get(whatsapp_sid) == "day_preference":
        return handle_whatsapp_day_preference_response(whatsapp_sid, body, lang)
    
    if any(pattern in body_lower for pattern in more_options_patterns):
        # Immediately offer choice between more slots and day preferences
        if lang.startswith("cs"):
            return "Rozumím, chcete více možností. Mohu nabídnout dvě volby:\n\n1️⃣ Chcete slyšet další tři dostupné termíny?\n2️⃣ Vybrat si dny, které vám vyhovují?\n\nNapište '1' pro další termíny nebo '2' pro vlastní preference."
        else:
            return "I understand, you want more options. I can offer two choices:\n\n1️⃣ Do you want to hear three more available slots?\n2️⃣ Do you want to set your own day preference?\n\nWrite '1' for more slots or '2' for own preferences."
    
    # Parse time selection from text
    type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
    
    # Get the stored offers for this WhatsApp session
    stored_offers = app.config.get("WHATSAPP_OFFERS", {}).get(whatsapp_sid, [])
    
    if not stored_offers:
        if lang.startswith("cs"):
            return "Omlouvám se, ale nemohu najít nabídku termínů. Prosím začněte znovu s objednávkou."
        else:
            return "I'm sorry, but I can't find the slot offers. Please start over with your booking."
    
    # Try to match selection against stored offers
    selected_slot = parse_time_from_speech(body, stored_offers, lang)
    
    print(f"🐛 WhatsApp slot selection: body='{body}', selected_slot={selected_slot}")
    if selected_slot:
        print(f"🐛 Selected slot structure: {selected_slot}")
    
    if selected_slot:
        # Book the appointment
        try:
            phone = whatsapp_cancel_phone.get(whatsapp_sid, "")  # This should be the user's number
            print(f"🐛 WhatsApp booking: sid={whatsapp_sid}, phone={phone}, all_phones={list(whatsapp_cancel_phone.keys())}")
            
            if not phone:
                # Extract from WhatsApp session
                for sid in whatsapp_cancel_phone.keys():
                    if sid.startswith('whatsapp_') and sid.split('_')[1] == phone:
                        phone = sid.split('_')[1]
                        break
            
            if not phone:
                if lang.startswith("cs"):
                    return "Omlouvám se, ale nemohu najít vaše telefonní číslo. Prosím zavolejte na recepci."
                else:
                    return "I'm sorry, but I can't find your phone number. Please call reception."
            
            # Create the appointment
            # Calculate end time based on duration
            end_time = selected_slot["start"] + timedelta(minutes=duration_min)
            
            print(f"🐛 Creating event: business_id={BUSINESS_ID}, start={selected_slot['start']}, end={end_time}, title={get_appointment_type_name(type_key, lang)}, phone={phone}")
            
            event = GOOGLE.create_event(
                business_id=BUSINESS_ID,
                start=selected_slot["start"],
                end=end_time,
                title=get_calendar_event_title(type_key, lang),
                attendee_phone=phone,
                attendee_email=None,
                notes=f"Booked via WhatsApp: {whatsapp_transcript.get(whatsapp_sid, '')}"
            )
            
            # No SMS confirmation for WhatsApp - WhatsApp is the confirmation
            print(f"🐛 WhatsApp appointment booked successfully! Event ID: {event.get('event_id', 'unknown')}")
            
            # Clean up session
            cleanup_whatsapp_state(whatsapp_sid)
            
            if lang.startswith("cs"):
                return f"✅ Výborně! Vaše rezervace na {format_when_sms(selected_slot['start'], lang)} byla potvrzena v Google kalendáři. Uvidíte ji tam za chvíli."
            else:
                return f"✅ Great! Your appointment for {format_when_sms(selected_slot['start'], lang)} has been confirmed in Google Calendar. You'll see it there shortly."
                
        except Exception as e:
            print(f"❌ Failed to book WhatsApp appointment: {e}")
            if lang.startswith("cs"):
                return "Omlouvám se, ale došlo k chybě při rezervaci. Prosím zavolejte na recepci."
            else:
                return "I'm sorry, but there was an error with the booking. Please call reception."
    else:
        # Couldn't understand selection
        print(f"🐛 WhatsApp slot selection failed for text: '{body}'")
        print(f"🐛 Available slots: {[f'{slot['start'].strftime('%d.%m.%Y %H:%M')}' for slot in slots]}")
        
        if lang.startswith("cs"):
            return f"Nerozuměla jsem váš výběr '{body}'. Prosím napište:\n• Číslo termínu (1, 2, 3)\n• Čas (např. '9:00', '13:00')\n• Den a čas (např. 'zítra v 14:00')\n• Nebo 'více možností' pro další termíny"
        else:
            return f"I didn't understand your selection '{body}'. Please write:\n• Slot number (1, 2, 3)\n• Time (e.g., '9:00', '1:00 PM')\n• Day and time (e.g., 'tomorrow at 2:00 PM')\n• Or 'more options' for additional slots"

def handle_whatsapp_more_slots(whatsapp_sid: str, lang: str) -> str:
    """Handle WhatsApp request for more slots."""
    type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
    cfg = load_business_cfg(BUSINESS_ID)
    if not cfg:
        if lang.startswith("cs"):
            return "Omlouvám se, ale došlo k chybě při načítání konfigurace. Prosím zavolejte na recepci."
        else:
            return "I'm sorry, but there was an error loading configuration. Please call reception."
    
    duration_min = int(cfg["types"].get(type_key, 30)) + TURNOVER_MIN
    
    # Get more slots (skip the first 6 that were already offered)
    more_slots = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=datetime.now(ZoneInfo(CLINIC_TZ)),
        end=datetime.now(ZoneInfo(CLINIC_TZ)) + timedelta(days=LOOKAHEAD_DAYS * 2),
        duration_min=duration_min,
        max_slots=30,
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    
    if len(more_slots) > 6:
        # Show next set of slots (7-9)
        slot_text = format_whatsapp_slots(more_slots[6:9], lang)
        
        # Store the offers for this WhatsApp session so number selection works
        app.config.setdefault("WHATSAPP_OFFERS", {})[whatsapp_sid] = more_slots[6:9]  # Store slots 7-9
        
        if lang.startswith("cs"):
            return f"Zde jsou další volné termíny:\n\n{slot_text}\n\nŘekněte mi prosím, který termín vám vyhovuje."
        else:
            return f"Here are more available slots:\n\n{slot_text}\n\nPlease tell me which time works for you."
    else:
        if lang.startswith("cs"):
            return "Omlouvám se, ale nemám více volných termínů. Prosím vyberte si z předchozích možností nebo zavolejte na recepci."
        else:
            return "I'm sorry, but I don't have more available slots. Please choose from the previous options or call reception."

def handle_whatsapp_day_preferences(whatsapp_sid: str, lang: str) -> str:
    """Handle WhatsApp request for day preferences."""
    if lang.startswith("cs"):
        return "Výborně! Které dny v týdnu vám vyhovují?\n\nNapište například:\n• 'pondělí a čtvrtek'\n• 'úterý a pátek'\n• 'jakýkoliv den'\n• 'pracovní dny'"
    else:
        return "Great! Which days of the week work for you?\n\nWrite for example:\n• 'Monday and Thursday'\n• 'Tuesday and Friday'\n• 'any day'\n• 'weekdays'"

def handle_whatsapp_day_preference_response(whatsapp_sid: str, body: str, lang: str) -> str:
    """Handle user's day preference response via WhatsApp."""
    # Parse preferred days from text
    preferred_days, weekend_days = parse_preferred_days(body, lang)
    
    if not preferred_days:
        # Couldn't understand the days, ask again
        if lang.startswith("cs"):
            return "Nerozuměla jsem dny. Prosím napište například: 'pondělí a čtvrtek', nebo 'jakýkoliv den'."
        else:
            return "I didn't understand the days. Please write for example: 'Monday and Thursday', or 'any day'."
    
    # Handle weekend days
    if weekend_days:
        if len(weekend_days) == len(preferred_days):
            # All selected days are weekends
            if lang.startswith("cs"):
                return "Omlouvám se, ale víkendy jsou zavřené. Prosím vyberte pracovní dny, například: 'pondělí a čtvrtek'."
            else:
                return "I'm sorry, but weekends are closed. Please select weekdays, for example: 'Monday and Thursday'."
        else:
            # Some days are weekends, warn but continue
            weekday_names = []
            if lang.startswith("cs"):
                weekday_names = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
            else:
                weekday_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
            
            weekend_names = [weekday_names[day] for day in weekend_days]
            weekend_text = ", ".join(weekday_names)
            
            if lang.startswith("cs"):
                return f"Víkendy ({weekend_text}) jsou zavřené, ale zkontroluji pracovní dny, které jste vybrali."
            else:
                return f"Weekends ({weekend_text}) are closed, but I'll check the weekdays you selected."
    
    # Store preferred days (excluding weekends)
    weekday_days = [day for day in preferred_days if day < 5]  # Only weekdays (0-4)
    whatsapp_day_preferences[whatsapp_sid] = weekday_days
    
    # Find available slots for preferred days
    return find_whatsapp_slots_for_preferred_days(whatsapp_sid, lang)

def find_whatsapp_slots_for_preferred_days(whatsapp_sid: str, lang: str) -> str:
    """Find available slots for user's preferred days via WhatsApp."""
    type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
    preferred_days = whatsapp_day_preferences.get(whatsapp_sid, [])
    
    if not preferred_days:
        if lang.startswith("cs"):
            return "Omlouvám se, ale nemám vaše preference dnů. Prosím zkuste to znovu."
        else:
            return "I'm sorry, but I don't have your day preferences. Please try again."
    
    # Load business configuration
    cfg = load_business_cfg(BUSINESS_ID)
    if not cfg:
        if lang.startswith("cs"):
            return "Omlouvám se, ale došlo k chybě při načítání konfigurace. Prosím zavolejte na recepci."
        else:
            return "I'm sorry, but there was an error loading configuration. Please call reception."
    
    # Get appointment duration
    duration_min = int(cfg["types"].get(type_key, 30)) + TURNOVER_MIN
    
    # Get slots for preferred days
    start_date = datetime.now(ZoneInfo(CLINIC_TZ))
    end_date = start_date + timedelta(days=LOOKAHEAD_DAYS * 2)  # Extended search
    
    all_slots = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=start_date,
        end=end_date,
        duration_min=duration_min,
        max_slots=100,  # Get many slots to filter from
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    
    # Filter slots to preferred weekdays and group by day
    slots_by_day = {}
    for slot in all_slots:
        if slot["start"].weekday() in preferred_days:
            day_key = slot["start"].date()
            if day_key not in slots_by_day:
                slots_by_day[day_key] = []
            slots_by_day[day_key].append(slot)
    
    if not slots_by_day:
        if lang.startswith("cs"):
            return f"Omlouvám se, ale nenašla jsem žádné volné termíny ve vašich preferovaných dnech. Prosím zkuste jiné dny nebo zavolejte na recepci."
        else:
            return f"I'm sorry, but I couldn't find any available slots on your preferred days. Please try different days or call reception."
    
    # Format slots: 2 slots from each preferred day, but limit to 6 total slots max
    formatted_slots = []
    weekday_names_cs = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
    weekday_names_en = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    
    days_processed = 0
    max_days = 3  # Limit to 3 days to keep total slots manageable
    
    for day_date, day_slots in sorted(slots_by_day.items()):
        if days_processed >= max_days or len(formatted_slots) >= 6:
            break
            
        weekday_name = weekday_names_cs[day_date.weekday()] if lang.startswith("cs") else weekday_names_en[day_date.weekday()]
        
        # Take up to 2 slots from this day
        day_slots_sorted = sorted(day_slots, key=lambda x: x["start"])
        slots_to_show = day_slots_sorted[:2]
        
        for i, slot in enumerate(slots_to_show, 1):
            time_str = format_when_sms(slot["start"], lang)
            if lang.startswith("cs"):
                formatted_slots.append(f"{len(formatted_slots) + 1}. {weekday_name} {time_str}")
            else:
                formatted_slots.append(f"{len(formatted_slots) + 1}. {weekday_name} {time_str}")
        
        days_processed += 1
    
    slot_text = "\n".join(formatted_slots)
    
    # Create the actual slot objects for booking (matching the formatted display)
    booking_slots = []
    days_processed = 0
    max_days = 3
    
    for day_date, day_slots in sorted(slots_by_day.items()):
        if days_processed >= max_days or len(booking_slots) >= 6:
            break
            
        # Take up to 2 slots from this day
        day_slots_sorted = sorted(day_slots, key=lambda x: x["start"])
        slots_to_add = day_slots_sorted[:2]
        
        for slot in slots_to_add:
            booking_slots.append(slot)
        
        days_processed += 1
    
    # Store the offers for this WhatsApp session so number selection works
    app.config.setdefault("WHATSAPP_OFFERS", {})[whatsapp_sid] = booking_slots
    
    if lang.startswith("cs"):
        return f"Vidím volné termíny ve vašich preferovaných dnech pro {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nŘekněte mi prosím, který termín vám vyhovuje, nebo napište 'více možností' pro další termíny z vašich preferovaných dnů."
    else:
        return f"I see available slots on your preferred days for {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nPlease tell me which time works for you, or write 'more options' for additional slots from your preferred days."

def offer_whatsapp_cancel_or_reschedule(whatsapp_sid: str, lang: str, appointment: dict) -> str:
    """Offer cancel or reschedule options via WhatsApp."""
    if lang.startswith("cs"):
        return f"Vidím vaši rezervaci na {format_when_sms(appointment['start'], lang)}. Chcete ji úplně zrušit, nebo změnit termín?\n\n1. Zrušit\n2. Změnit termín"
    else:
        return f"I see your appointment for {format_when_sms(appointment['start'], lang)}. Do you want to cancel it completely, or reschedule?\n\n1. Cancel\n2. Reschedule"

def list_whatsapp_appointments(whatsapp_sid: str, lang: str, appointments: list[dict]) -> str:
    """List appointments for WhatsApp user to choose from."""
    if lang.startswith("cs"):
        result = "Máte více rezervací. Kterou chcete zrušit/změnit?\n\n"
    else:
        result = "You have multiple appointments. Which one do you want to cancel/reschedule?\n\n"
    
    for i, appointment in enumerate(appointments, 1):
        result += f"{i}. {format_when_sms(appointment['start'], lang)}\n"
    
    if lang.startswith("cs"):
        result += "\nNapište číslo rezervace (1, 2, 3...)"
    else:
        result += "\nWrite the appointment number (1, 2, 3...)"
    
    return result

def format_booking_confirmation(slot: dict, type_key: str, lang: str) -> str:
    """Format SMS confirmation message."""
    if lang.startswith("cs"):
        return f"Potvrzení rezervace: {get_appointment_type_name(type_key, lang)} {format_when_sms(slot['start'], lang)}. Děkujeme!"
    else:
        return f"Appointment confirmed: {get_appointment_type_name(type_key, lang)} {format_when_sms(slot['start'], lang)}. Thank you!"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)