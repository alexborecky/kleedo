"""
Voice call handling for Whisper IVR system.

This module contains all voice call specific logic including:
- Voice response handling
- Speech-to-text processing
- Voice call state management
- Voice-specific slot offering
"""

from flask import Response
from twilio.twiml.voice_response import VoiceResponse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import yaml
import os

from .utils import CLINIC_TZ, TURNOVER_MIN, LOOKAHEAD_DAYS, debug_log
from .language_detection import detect_language, detect_appt_type, parse_time_from_speech
from .appointment_types import get_appointment_type_name, get_appointment_duration
from .slot_formatting import verbalize_slots

# Global constants
CONSOLIDATE_SLOTS = True
MAX_ATTEMPTS = 3

# State management (will be imported from main app)
# call_lang, call_type, call_transcript, attempt_counts, etc.

def speak(resp: VoiceResponse, text: str, lang: str):
    """Add speech to voice response."""
    if lang.startswith("cs"):
        resp.say(text, voice="alice", language="cs-CZ")
    else:
        resp.say(text, voice="alice", language="en-US")

def load_business_cfg(business_id: str) -> dict:
    """Load business configuration from YAML file."""
    config_path = f"config/{business_id}.yml"
    if os.path.exists(config_path):
        with open(config_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)
    return {}

def load_messages() -> dict:
    """Load message templates from YAML file."""
    with open("messages.yml", 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)

def consolidate_slots(slots: list[dict], duration_min: int) -> list[dict]:
    """Consolidate slots to avoid large gaps in calendar."""
    if not slots or len(slots) <= 1:
        return slots
    
    consolidated = [slots[0]]
    min_gap = duration_min * 2  # Minimum gap between slots
    
    for i in range(1, len(slots)):
        current_slot = slots[i]
        last_slot = consolidated[-1]
        
        # Calculate gap between slots
        gap = (current_slot["start"] - last_slot["end"]).total_seconds() / 60
        
        if gap >= min_gap:
            consolidated.append(current_slot)
    
    return consolidated

def offer_initial_slots(sid: str, lang: str, resp: VoiceResponse, GOOGLE, BUSINESS_ID: str) -> Response:
    """Offer initial available slots for voice calls."""
    debug_log(f"offering initial slots for sid={sid}")
    
    # Get available slots
    cfg = load_business_cfg(BUSINESS_ID)
    type_key = call_type.get(sid, "prevention_checkup")
    dur = get_appointment_duration(type_key, cfg)
    
    start_utc = datetime.now(ZoneInfo(CLINIC_TZ))
    end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)
    
    slots = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=start_utc,
        end=end_utc,
        duration_min=dur,
        max_slots=15,
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    
    if not slots:
        if lang.startswith("cs"):
            speak(resp, "Omlouvám se, ale momentálně nemám žádné volné termíny. Zkuste to prosím později nebo zavolejte na recepci.", lang)
        else:
            speak(resp, "I'm sorry, but I don't have any available slots right now. Please try later or call reception.", lang)
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")
    
    # Apply slot consolidation if enabled
    offer_list = [{"start": o["start"].astimezone(ZoneInfo(CLINIC_TZ)), "end": o["end"].astimezone(ZoneInfo(CLINIC_TZ))} for o in slots[:3]]
    
    if CONSOLIDATE_SLOTS:
        debug_log(f"Applying slot consolidation (duration: {dur} minutes)")
        original_count = len(offer_list)
        offer_list = consolidate_slots(offer_list, dur)
        debug_log(f"Consolidated {original_count} slots to {len(offer_list)} slots")
    
    # Store offers for later use
    from flask import current_app
    current_app.config.setdefault("OFFERS", {})[sid] = offer_list
    
    spoken = verbalize_slots(offer_list, lang)
    
    if lang.startswith("cs"):
        speak(resp, f"Vyhovují vám některé z následujících termínů? {spoken}", lang)
    else:
        speak(resp, f"Would any of the following times work for you? {spoken}", lang)
    
    # Record time selection
    resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

def offer_more_slots(sid: str, lang: str, resp: VoiceResponse, GOOGLE, BUSINESS_ID: str) -> Response:
    """Offer more available slots beyond the initial 3."""
    debug_log(f"offering more slots for sid={sid}")
    
    # Get more slots (skip the first 3 that were already offered)
    cfg = load_business_cfg(BUSINESS_ID)
    type_key = call_type.get(sid, "prevention_checkup")
    dur = get_appointment_duration(type_key, cfg)
    
    start_utc = datetime.now(ZoneInfo(CLINIC_TZ))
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
        debug_log(f"Applying slot consolidation for more slots (duration: {dur} minutes)")
        original_count = len(offer_list)
        offer_list = consolidate_slots(offer_list, dur)
        debug_log(f"Consolidated {original_count} more slots to {len(offer_list)} slots")
    
    from flask import current_app
    current_app.config.setdefault("OFFERS", {})[sid] = offer_list
    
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

def find_slots_for_preferred_days(sid: str, lang: str, resp: VoiceResponse, GOOGLE, BUSINESS_ID: str) -> Response:
    """Find available slots for the user's preferred days."""
    preferred_days = call_day_preferences.get(sid, [])
    if not preferred_days:
        if lang.startswith("cs"):
            speak(resp, "Nenašel jsem preferované pracovní dny. Zkusím najít nejbližší termíny.", lang)
        else:
            speak(resp, "I couldn't find your preferred weekdays. I'll try to find the nearest available times.", lang)
        return offer_more_slots(sid, lang, resp, GOOGLE, BUSINESS_ID)
    
    # Get available slots for preferred days
    cfg = load_business_cfg(BUSINESS_ID)
    type_key = call_type.get(sid, "prevention_checkup")
    dur = get_appointment_duration(type_key, cfg)
    
    debug_log(f"find_slots_for_preferred_days: type_key='{type_key}', duration={dur}")
    
    start_utc = datetime.now(ZoneInfo(CLINIC_TZ))
    end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)
    
    # Get all slots
    debug_log(f"find_slots_for_preferred_days: requesting slots for {preferred_days} with working_hours={cfg.get('working_hours', {})}")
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
    debug_log(f"find_slots_for_preferred_days: filtering {len(all_options)} total slots for weekdays {preferred_days}")
    for slot in all_options:
        slot_local = slot["start"].astimezone(ZoneInfo(CLINIC_TZ))
        if slot_local.weekday() in preferred_days:
            preferred_slots.append(slot)
            debug_log(f"find_slots_for_preferred_days: found slot on {slot_local.strftime('%A %Y-%m-%d %H:%M')}")
    
    debug_log(f"find_slots_for_preferred_days: found {len(preferred_slots)} slots for preferred weekdays")
    
    if not preferred_slots:
        # No slots on preferred days, try to find nearest slots instead
        debug_log(f"find_slots_for_preferred_days: no slots found on preferred weekdays {preferred_days}, trying nearest slots")
        if lang.startswith("cs"):
            speak(resp, f"Nemám volné termíny ve vašich preferovaných dnech, ale nabídnu vám nejbližší dostupné termíny.", lang)
        else:
            speak(resp, f"I don't have available times on your preferred days, but I'll offer you the nearest available times.", lang)
        
        # Use all available slots instead of just preferred days
        offer_list = [{"start": o["start"].astimezone(ZoneInfo(CLINIC_TZ)), "end": o["end"].astimezone(ZoneInfo(CLINIC_TZ))} for o in all_options[:6]]
        
        # Apply slot consolidation if enabled
        if CONSOLIDATE_SLOTS:
            debug_log(f"Applying slot consolidation for fallback slots (duration: {dur} minutes)")
            original_count = len(offer_list)
            offer_list = consolidate_slots(offer_list, dur)
            debug_log(f"Consolidated {original_count} fallback slots to {len(offer_list)} slots")
        
        from flask import current_app
        current_app.config.setdefault("OFFERS", {})[sid] = offer_list
        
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
        debug_log(f"Applying slot consolidation for enhanced preferred days (duration: {dur} minutes)")
        original_count = len(enhanced_offer_list)
        enhanced_offer_list = consolidate_slots(enhanced_offer_list, dur)
        debug_log(f"Consolidated {original_count} enhanced preferred slots to {len(enhanced_offer_list)} slots")
    
    from flask import current_app
    current_app.config.setdefault("OFFERS", {})[sid] = enhanced_offer_list
    
    spoken = verbalize_slots(enhanced_offer_list, lang)
    
    # Use the same prompt format as initial offer
    if lang.startswith("cs"):
        speak(resp, f"Vyhovují vám některé z následujících termínů? {spoken}", lang)
    else:
        speak(resp, f"Would any of the following times work for you? {spoken}", lang)
    
    # Record time selection
    resp.record(action="/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
    return Response(str(resp), mimetype="application/xml")

def cleanup_call_state(sid: str):
    """Clean up all call-related state variables."""
    from flask import current_app
    current_app.config.get("OFFERS", {}).pop(sid, None)
    # Note: Actual state cleanup will be handled by main app

def handle_voice_call(request, call_lang, call_type, call_transcript, attempt_counts):
    """Main voice call webhook handler."""
    try:
        # Get call details from Twilio
        call_sid = request.form.get('CallSid', '')
        from_number = request.form.get('From', '')
        to_number = request.form.get('To', '')
        
        debug_log(f"Voice call from {from_number}", "📞")
        
        # Initialize call session
        if call_sid not in call_lang:
            call_lang[call_sid] = "cs-CZ"  # Default to Czech
            call_type[call_sid] = "prevention_checkup"
            call_transcript[call_sid] = []
            attempt_counts[call_sid] = 0
        
        # Create voice response
        resp = VoiceResponse()
        
        # Welcome message
        lang = call_lang[call_sid]
        if lang.startswith("cs"):
            speak(resp, "Dobrý den! Vítejte v naší ordinaci. Jak vám mohu pomoci?", lang)
            speak(resp, "Pro objednání řekněte 'objednat' nebo 'appointment'.", lang)
        else:
            speak(resp, "Hello! Welcome to our clinic. How can I help you?", lang)
            speak(resp, "To make an appointment, say 'appointment' or 'book'.", lang)
        
        # Add a gather to listen for user input
        gather = resp.gather(
            input='speech',
            language=lang,
            speech_timeout='auto',
            action='/voice/response',
            method='POST'
        )
        
        # If no input is received, repeat the message
        resp.say("Prosím zkuste to znovu.", voice="alice", language="cs-CZ")
        resp.redirect('/')
        
        return Response(str(resp), mimetype="application/xml")
        
    except Exception as e:
        debug_log(f"Error in voice webhook: {e}", "❌")
        # Return basic error response
        resp = VoiceResponse()
        resp.say("I'm sorry, but there was an error processing your call. Please try again later.", voice="alice", language="en-US")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")
