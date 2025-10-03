"""
Language detection and appointment type recognition for Whisper IVR system.
"""

from .utils import _strip_diacritics, _DEF_NUM_WORDS_CS, _DEF_NUM_WORDS_EN, _DEF_ORD_CS, _DEF_ORD_EN, _re, _to_24h

# Appointment type detection patterns
_TYPE_STEMS = {
    "dental_hygiene": ["hygien", "hygienu", "hygieny", "hygiena", "hygieně", "hygienou"],
    "prevention_checkup": ["preventiv", "prohlidk", "kontrol", "vysetren", "vyšetřen"],
    "filling": ["plomb", "plombu", "plomby", "plombě", "plombou", "kari", "kaz"],
    "root_canal": ["kanal", "kanál", "kanaly", "kanály", "korenov", "kořenov"],
    "extraction": ["extrakc", "vytrhn", "vytržení", "vytrhnut", "vytrhnuti"],
    "generic": ["vysetren", "objednat", "termin", "rezervaci", "ordinac"]
}

def detect_language(text: str) -> str:
    """Detect language from text input."""
    if not text:
        return "cs-CZ"
    
    text_lower = text.lower().strip()
    
    # Czech-specific characters
    czech_chars = ['á', 'č', 'ď', 'é', 'ě', 'í', 'ň', 'ó', 'ř', 'š', 'ť', 'ú', 'ů', 'ý', 'ž']
    czech_count = sum(1 for char in text_lower if char in czech_chars)
    
    # Czech-specific words
    czech_words = ['dobrý', 'den', 'rád', 'bych', 'se', 'objednat', 'na', 'termín', 'vyhovuje']
    czech_word_count = sum(1 for word in czech_words if word in text_lower)
    
    # English-specific words
    english_words = ['hello', 'hi', 'good', 'morning', 'afternoon', 'evening', 'would', 'like', 'to', 'book', 'appointment']
    english_word_count = sum(1 for word in english_words if word in text_lower)
    
    # Decision logic
    if czech_count > 0 or czech_word_count > english_word_count:
        return "cs-CZ"
    elif english_word_count > 0:
        return "en-US"
    else:
        return "cs-CZ"  # Default to Czech

def detect_appt_type(text: str) -> str:
    """Detect appointment type from text input."""
    if not text:
        return "prevention_checkup"
    
    text_lower = _strip_diacritics(text.lower().strip())
    
    # Priority order for detection
    priority = ["dental_hygiene", "prevention_checkup", "filling", "root_canal", "extraction", "generic"]
    
    for appt_type in priority:
        stems = _TYPE_STEMS[appt_type]
        for stem in stems:
            if stem in text_lower:
                return appt_type
    
    return "prevention_checkup"  # Default

def parse_time_from_speech(speech: str, offers: list[dict], lang: str) -> dict|None:
    """Parse time selection from speech/text input."""
    if not speech or not offers:
        return None
    
    s = speech.lower().strip()
    s_ascii = _strip_diacritics(s)
    
    print(f"🐛 parse_time_from_speech: input='{speech}', normalized='{s_ascii}', offers_count={len(offers)}")
    if offers:
        print(f"🐛 Available offers: {[f'{offer['start'].strftime('%d.%m.%Y %H:%M')}' for offer in offers]}")
    
    # Simple number selection (1, 2, 3) - most common
    if s.isdigit() and 1 <= int(s) <= len(offers):
        return offers[int(s) - 1]
    
    # Ordinal selection (first/second/third)
    ord_map = _DEF_ORD_EN | {k: v for k, v in _DEF_ORD_CS.items()}
    for word, idx in ord_map.items():
        if word in s_ascii.split():
            return offers[idx-1] if 0 < idx <= len(offers) else None
    
    # Direct HH:MM or HH.MM or HH MM
    m = _re.search(r"\b(\d{1,2})[\.:\s]?(\d{2})\b", s_ascii)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2))
        norm = f"{hh:02d}:{mm:02d}"
        for o in offers:
            if o["start"].strftime("%H:%M") == norm:
                return o
    
    # AM/PM format
    m_ampm = _re.search(r"\b(\d{1,2})(?::?(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b", s_ascii, _re.IGNORECASE)
    if m_ampm:
        hh = int(m_ampm.group(1))
        mm = int(m_ampm.group(2) or 0)
        ampm = m_ampm.group(3).lower().replace(".", "")
        hh = _to_24h(hh, ampm)
        norm = f"{hh:02d}:{mm:02d}"
        for o in offers:
            if o["start"].strftime("%H:%M") == norm:
                return o
    
    # Enhanced day + time matching for Czech
    if lang.startswith("cs"):
        weekday_patterns = {
            "pondeli": 0, "pondělí": 0, "utery": 1, "úterý": 1,
            "streda": 2, "středa": 2, "ctvrtek": 3, "čtvrtek": 3,
            "patek": 4, "pátek": 4, "sobota": 5, "nedele": 6, "neděle": 6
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
            print(f"🐛 Filtered to weekday {mentioned_weekday}, {len(filtered_offers)} offers")
        
        # Parse time from the filtered offers
        tokens = s_ascii.replace(":", " ").replace(".", " ").split()
        nums_cs = {**{_strip_diacritics(k): v for k, v in _DEF_NUM_WORDS_CS.items()}, **_DEF_NUM_WORDS_EN}
        h, m = None, None
        
        for i, tok in enumerate(tokens):
            if tok in nums_cs and h is None:
                h = nums_cs[tok]
                if i+1 < len(tokens) and tokens[i+1] in nums_cs:
                    m = nums_cs[tokens[i+1]]
                break
        
        if h is not None:
            norm = f"{h:02d}:{m:02d}" if m is not None else f"{h:02d}:00"
            for o in filtered_offers:
                if o["start"].strftime("%H:%M") == norm:
                    return o
    
    return None
