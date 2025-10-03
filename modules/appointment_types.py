"""
Appointment type definitions and localized names for Whisper IVR system.
"""

def get_appointment_type_name(type_key: str, lang: str, business_id: str = "default") -> str:
    """Get localized appointment type name."""
    from .business_config import business_config_manager
    return business_config_manager.get_service_name(business_id, type_key, lang)

def get_calendar_event_title(type_key: str, lang: str, business_id: str = "default") -> str:
    """Get unified calendar event title based on language setting."""
    from .business_config import business_config_manager
    return business_config_manager.get_calendar_title(business_id, type_key, lang)

def get_appointment_duration(type_key: str, business_id: str = "default") -> int:
    """Get appointment duration in minutes for a given type."""
    from .business_config import business_config_manager
    base_duration = business_config_manager.get_service_duration(business_id, type_key)
    turnover_time = business_config_manager.get_turnover_time(business_id)
    return base_duration + turnover_time
