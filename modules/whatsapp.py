"""
WhatsApp integration for Whisper IVR system.

This module contains all WhatsApp specific logic including:
- WhatsApp webhook handling
- Text message processing
- WhatsApp state management
- WhatsApp-specific slot offering
"""

from flask import Response
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import yaml
import os

from .utils import CLINIC_TZ, TURNOVER_MIN, LOOKAHEAD_DAYS, debug_log, clean_phone_number
from .language_detection import detect_language, detect_appt_type, parse_time_from_speech
from .appointment_types import get_appointment_type_name, get_calendar_event_title, get_appointment_duration
from .slot_formatting import format_whatsapp_slots, format_slots_for_day_preferences

# Global constants
MAX_WHATSAPP_ATTEMPTS = 2

# Import load_business_cfg from app_main instead of defining it here
# def load_business_cfg(business_id: str) -> dict:
#     """Load business configuration from YAML file."""
#     config_path = f"config/{business_id}.yml"
#     if os.path.exists(config_path):
#         with open(config_path, 'r', encoding='utf-8') as f:
#             return yaml.safe_load(f)
#     return {}

def load_messages() -> dict:
    """Load message templates from YAML file."""
    with open("messages.yml", 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)

def parse_preferred_days(text: str, lang: str) -> tuple[list[int], list[int]]:
    """Parse preferred days from text input."""
    text_lower = text.lower().strip()
    
    # Czech weekday patterns (with and without diacritics)
    weekday_patterns_cs = {
        "pondeli": 0, "pondělí": 0, "pondeli": 0,
        "utery": 1, "úterý": 1, "utery": 1,
        "streda": 2, "středa": 2, "streda": 2,
        "ctvrtek": 3, "čtvrtek": 3, "ctvrtek": 3,
        "patek": 4, "pátek": 4, "patek": 4,
        "sobota": 5, "sobota": 5,
        "nedele": 6, "neděle": 6, "nedele": 6,
    }
    
    # English weekday patterns
    weekday_patterns_en = {
        "monday": 0, "mon": 0,
        "tuesday": 1, "tue": 1, "tues": 1,
        "wednesday": 2, "wed": 2,
        "thursday": 3, "thu": 3, "thurs": 3,
        "friday": 4, "fri": 4,
        "saturday": 5, "sat": 5,
        "sunday": 6, "sun": 6,
    }
    
    # Combine patterns
    all_patterns = {**weekday_patterns_cs, **weekday_patterns_en}
    
    preferred_days = []
    weekend_days = []
    
    # Check for special keywords
    if any(word in text_lower for word in ["jakýkoliv den", "jaky den", "any day", "whatever"]):
        return list(range(7)), []
    
    if any(word in text_lower for word in ["pracovní dny", "pracovni dny", "weekdays", "workdays"]):
        return list(range(5)), []
    
    if any(word in text_lower for word in ["víkend", "vikend", "weekend"]):
        return [5, 6], [5, 6]
    
    # Parse individual days
    for word, weekday_num in all_patterns.items():
        if word in text_lower:
            preferred_days.append(weekday_num)
            if weekday_num >= 5:  # Weekend
                weekend_days.append(weekday_num)
    
    return preferred_days, weekend_days

def offer_whatsapp_slots(whatsapp_sid: str, lang: str, GOOGLE, BUSINESS_ID: str) -> str:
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
    duration_min = get_appointment_duration(type_key, cfg)
    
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
    from flask import current_app
    current_app.config.setdefault("WHATSAPP_OFFERS", {})[whatsapp_sid] = slots[:3]  # Store first 3 slots
    
    if lang.startswith("cs"):
        return f"Vidím volné termíny pro {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nŘekněte mi prosím, který termín vám vyhovuje, nebo napište 'více možností' pro další termíny."
    else:
        return f"I see available slots for {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nPlease tell me which time works for you, or write 'more options' for additional times."

def handle_whatsapp_slot_selection(whatsapp_sid: str, body: str, lang: str, GOOGLE, BUSINESS_ID: str, twilio_client, WHATSAPP_FROM: str) -> str:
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
        return handle_whatsapp_more_slots(whatsapp_sid, lang, GOOGLE, BUSINESS_ID)
    elif body_lower in ["2", "dva", "two", "druha", "druhá", "druhy", "druhý"]:
        # User chose day preferences
        whatsapp_alternative_mode[whatsapp_sid] = "day_preference"
        return handle_whatsapp_day_preferences(whatsapp_sid, lang)
    
    # Check if user is setting day preferences
    if whatsapp_alternative_mode.get(whatsapp_sid) == "day_preference":
        return handle_whatsapp_day_preference_response(whatsapp_sid, body, lang, GOOGLE, BUSINESS_ID)
    
    if any(pattern in body_lower for pattern in more_options_patterns):
        # Immediately offer choice between more slots and day preferences
        if lang.startswith("cs"):
            return "Rozumím, chcete více možností. Mohu nabídnout dvě volby:\n\n1️⃣ Chcete slyšet další tři dostupné termíny?\n2️⃣ Vybrat si dny, které vám vyhovují?\n\nNapište '1' pro další termíny nebo '2' pro vlastní preference."
        else:
            return "I understand, you want more options. I can offer two choices:\n\n1️⃣ Do you want to hear three more available slots?\n2️⃣ Do you want to set your own day preference?\n\nWrite '1' for more slots or '2' for own preferences."
    
    # Parse time selection from text
    type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
    
    # Get the stored offers for this WhatsApp session
    stored_offers = current_app.config.get("WHATSAPP_OFFERS", {}).get(whatsapp_sid, [])
    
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
            phone = whatsapp_cancel_phone.get(whatsapp_sid, "")
            print(f"🐛 WhatsApp booking: sid={whatsapp_sid}, phone={phone}, all_phones={list(whatsapp_cancel_phone.keys())}")
            
            if not phone:
                if lang.startswith("cs"):
                    return "Omlouvám se, ale nemohu najít vaše telefonní číslo. Prosím zavolejte na recepci."
                else:
                    return "I'm sorry, but I can't find your phone number. Please call reception."
            
            # Create the appointment
            duration_min = get_appointment_duration(type_key, load_business_cfg(BUSINESS_ID))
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
        print(f"🐛 Available slots: {[f'{slot['start'].strftime('%d.%m.%Y %H:%M')}' for slot in stored_offers]}")
        
        if lang.startswith("cs"):
            return "Nerozuměla jsem váš výběr. Prosím napište čas znovu, například '9:00' nebo 'zítra v 14:00'."
        else:
            return "I didn't understand your selection. Please write the time again, for example '9:00' or 'tomorrow at 2:00 PM'."

def handle_whatsapp_more_slots(whatsapp_sid: str, lang: str, GOOGLE, BUSINESS_ID: str) -> str:
    """Handle WhatsApp request for more slots."""
    type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
    cfg = load_business_cfg(BUSINESS_ID)
    if not cfg:
        if lang.startswith("cs"):
            return "Omlouvám se, ale došlo k chybě při načítání konfigurace. Prosím zavolejte na recepci."
        else:
            return "I'm sorry, but there was an error loading configuration. Please call reception."
    
    duration_min = get_appointment_duration(type_key, cfg)
    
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
        from flask import current_app
        current_app.config.setdefault("WHATSAPP_OFFERS", {})[whatsapp_sid] = more_slots[6:9]  # Store slots 7-9
        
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

def handle_whatsapp_day_preference_response(whatsapp_sid: str, body: str, lang: str, GOOGLE, BUSINESS_ID: str) -> str:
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
            weekend_text = ", ".join(weekend_names)
            
            if lang.startswith("cs"):
                return f"Víkendy ({weekend_text}) jsou zavřené, ale zkontroluji pracovní dny, které jste vybrali."
            else:
                return f"Weekends ({weekend_text}) are closed, but I'll check the weekdays you selected."
    
    # Store preferred days (excluding weekends)
    weekday_days = [day for day in preferred_days if day < 5]  # Only weekdays (0-4)
    whatsapp_day_preferences[whatsapp_sid] = weekday_days
    
    # Find available slots for preferred days
    return find_whatsapp_slots_for_preferred_days(whatsapp_sid, lang, GOOGLE, BUSINESS_ID)

def find_whatsapp_slots_for_preferred_days(whatsapp_sid: str, lang: str, GOOGLE, BUSINESS_ID: str) -> str:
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
    duration_min = get_appointment_duration(type_key, cfg)
    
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
    formatted_slots = format_slots_for_day_preferences(slots_by_day, type_key, lang)
    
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
    from flask import current_app
    current_app.config.setdefault("WHATSAPP_OFFERS", {})[whatsapp_sid] = booking_slots
    
    if lang.startswith("cs"):
        return f"Vidím volné termíny ve vašich preferovaných dnech pro {get_appointment_type_name(type_key, lang)}:\n\n{formatted_slots}\n\nŘekněte mi prosím, který termín vám vyhovuje, nebo napište 'více možností' pro další termíny z vašich preferovaných dnů."
    else:
        return f"I see available slots on your preferred days for {get_appointment_type_name(type_key, lang)}:\n\n{formatted_slots}\n\nPlease tell me which time works for you, or write 'more options' for additional slots from your preferred days."

def cleanup_whatsapp_state(whatsapp_sid: str):
    """Clean up all WhatsApp-related state variables."""
    # Note: Actual state cleanup will be handled by main app
    from flask import current_app
    current_app.config.get("WHATSAPP_OFFERS", {}).pop(whatsapp_sid, None)

def handle_whatsapp_message(request, whatsapp_lang, whatsapp_type, whatsapp_transcript, whatsapp_session_start, GOOGLE, BUSINESS_ID):
    """Main WhatsApp webhook handler."""
    try:
        from flask import current_app
        
        # Get message details from Twilio
        body = request.form.get('Body', '').strip()
        from_number = request.form.get('From', '')
        to_number = request.form.get('To', '')
        message_sid = request.form.get('MessageSid', '')
        
        debug_log(f"WhatsApp message from {from_number}: {body}", "📱")
        
        # Clean phone number
        clean_phone = clean_phone_number(from_number)
        
        # Initialize session if new
        if message_sid not in whatsapp_lang:
            whatsapp_lang[message_sid] = "cs-CZ"  # Default to Czech
            whatsapp_type[message_sid] = "prevention_checkup"
            whatsapp_transcript[message_sid] = []
            whatsapp_session_start[message_sid] = datetime.now()
        
        # Detect language if not set
        if not whatsapp_transcript[message_sid]:
            detected_lang = detect_language(body)
            if detected_lang:
                whatsapp_lang[message_sid] = detected_lang
        
        # Add to transcript
        whatsapp_transcript[message_sid].append(body)
        
        # Get current language and type
        lang = whatsapp_lang[message_sid]
        type_key = whatsapp_type[message_sid]
        
        # Generate response based on message content
        if "objednat" in body.lower() or "appointment" in body.lower() or "book" in body.lower():
            if lang.startswith("cs"):
                response = "Dobrý den! Rozumím, že se chcete objednat. Jaký typ vyšetření potřebujete? (např. dentální hygiena, preventivní prohlídka, ošetření zubů)"
            else:
                response = "Hello! I understand you want to make an appointment. What type of examination do you need? (e.g., dental hygiene, preventive checkup, dental treatment)"
        else:
            if lang.startswith("cs"):
                response = f"Dobrý den! Rozumím, že se chcete objednat. Vaše zpráva: '{body}'. Jaký typ vyšetření potřebujete?"
            else:
                response = f"Hello! I understand you want to make an appointment. Your message: '{body}'. What type of examination do you need?"
        
        debug_log(f"WhatsApp response: {response}", "📱")
        
        # Return the response text - Twilio will handle sending it
        return response, 200
        
    except Exception as e:
        debug_log(f"Error in WhatsApp webhook: {e}", "❌")
        return "Error", 500
