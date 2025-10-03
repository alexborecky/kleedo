"""
Slot formatting functions for Whisper IVR system.
"""

from .utils import format_when_sms, format_when_voice
from .appointment_types import get_appointment_type_name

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

def verbalize_slots(slots: list[dict], lang: str) -> str:
    """Format slots for voice response."""
    if not slots:
        return ""
    
    if lang.startswith("cs"):
        parts = []
        for i, slot in enumerate(slots, 1):
            time_str = format_when_voice(slot["start"], lang)
            parts.append(f"{i}. {time_str}")
        return ", ".join(parts)
    else:
        parts = []
        for i, slot in enumerate(slots, 1):
            time_str = format_when_voice(slot["start"], lang)
            parts.append(f"{i}. {time_str}")
        return ", ".join(parts)

def format_booking_confirmation(slot: dict, type_key: str, lang: str, business_id: str = "default") -> str:
    """Format SMS confirmation message."""
    if lang.startswith("cs"):
        return f"Potvrzení rezervace: {get_appointment_type_name(type_key, lang, business_id)} {format_when_sms(slot['start'], lang)}. Děkujeme!"
    else:
        return f"Appointment confirmed: {get_appointment_type_name(type_key, lang, business_id)} {format_when_sms(slot['start'], lang)}. Thank you!"

def format_slots_for_day_preferences(slots_by_day: dict, type_key: str, lang: str, business_id: str = "default") -> str:
    """Format slots for day preference display (max 6 slots, 2 per day)."""
    formatted_slots = []
    weekday_names_cs = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
    weekday_names_en = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    
    # Get business rules for slot limits
    from .business_config import business_config_manager
    business_rules = business_config_manager.get_business_rules(business_id)
    max_days = business_rules.get('max_preferred_days', 3)
    max_total_slots = business_rules.get('max_total_slots_displayed', 6)
    slots_per_day = business_rules.get('slots_per_preferred_day', 2)
    
    days_processed = 0
    
    for day_date, day_slots in sorted(slots_by_day.items()):
        if days_processed >= max_days or len(formatted_slots) >= max_total_slots:
            break
            
        weekday_name = weekday_names_cs[day_date.weekday()] if lang.startswith("cs") else weekday_names_en[day_date.weekday()]
        
        # Take up to slots_per_day slots from this day
        day_slots_sorted = sorted(day_slots, key=lambda x: x["start"])
        slots_to_show = day_slots_sorted[:slots_per_day]
        
        for i, slot in enumerate(slots_to_show, 1):
            time_str = format_when_sms(slot["start"], lang)
            if lang.startswith("cs"):
                formatted_slots.append(f"{len(formatted_slots) + 1}. {weekday_name} {time_str}")
            else:
                formatted_slots.append(f"{len(formatted_slots) + 1}. {weekday_name} {time_str}")
        
        days_processed += 1
    
    return "\n".join(formatted_slots)
