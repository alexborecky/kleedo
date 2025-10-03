"""
Main Whisper IVR Application - Modular Version

This is the new modular entry point for the Whisper IVR system.
It imports functionality from the modules/ directory for better organization.
"""

from flask import Flask, request, Response, redirect
from twilio.twiml.voice_response import VoiceResponse
from twilio.rest import Client
import os
import hashlib
from dotenv import load_dotenv
import yaml
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import time # Added for WhatsApp webhook session ID

# Import our modular components
from modules.utils import CLINIC_TZ, TURNOVER_MIN, LOOKAHEAD_DAYS, debug_log, clean_phone_number
from modules.language_detection import detect_language, detect_appt_type, parse_time_from_speech
from modules.appointment_types import get_appointment_type_name, get_calendar_event_title, get_appointment_duration
from modules.slot_formatting import format_whatsapp_slots, verbalize_slots, format_booking_confirmation, format_slots_for_day_preferences
from modules.business_management import business_management
from modules.script_manager import script_manager
from modules.flow_manager import FlowManager

# Load environment variables
load_dotenv()

# Business configuration
def get_active_business_id():
    """Get the active business ID from the active_business.txt file."""
    try:
        with open("config/active_business.txt", "r", encoding="utf-8") as f:
            business_id = f.read().strip()
            if business_id:
                return business_id
    except Exception as e:
        print(f"Warning: Could not read active business file: {e}")
    
    # Fallback to environment variable
    return os.getenv("BUSINESS_ID", "slot_types")

# Now import TTS manager after environment variables are loaded
from modules.tts_manager import tts_manager

# Configuration
BUSINESS_ID = get_active_business_id()
WHATSAPP_ENABLED = os.getenv("WHATSAPP_ENABLED", "false").lower() == "true"
WHATSAPP_FROM = os.getenv("WHATSAPP_FROM", "+14155238886")
WHATSAPP_WEBHOOK_SECRET = os.getenv("WHATSAPP_WEBHOOK_SECRET", "")

# Initialize Flask app
app = Flask(__name__)

# Initialize Twilio client
twilio_client = Client(
    os.getenv("TWILIO_ACCOUNT_SID"),
    os.getenv("TWILIO_AUTH_TOKEN")
)

# Initialize Google Calendar adapter
from adapters.calendar.google_adapter import GoogleAdapter
GOOGLE = GoogleAdapter()

# Initialize OpenAI client for Whisper transcription
from openai import OpenAI
openai_client = OpenAI(api_key=os.getenv("OPENAI_API_KEY")) if os.getenv("OPENAI_API_KEY") else None

# State management dictionaries
call_lang = {}
call_type = {}
call_transcript = {}
attempt_counts = {}
call_alternative_mode = {}
call_day_preferences = {}
call_alternative_attempts = {}

whatsapp_lang = {}
whatsapp_type = {}
whatsapp_transcript = {}
whatsapp_alternative_mode = {}
whatsapp_day_preferences = {}
whatsapp_alternative_attempts = {}
whatsapp_cancel_mode = {}
whatsapp_cancel_appointment = {}
whatsapp_cancel_phone = {}
whatsapp_cancel_attempts = {}
whatsapp_session_start = {}
whatsapp_waiting_for_type = {}  # Added for WhatsApp flow manager

# Load business configuration
def load_business_cfg(business_id: str) -> dict:
    """Load business configuration directly from YAML file (simple approach like playgroundApp.py)."""
    print(f"🔍 DEBUG: load_business_cfg called with business_id={business_id}")
    
    try:
        config_path = f"config/{business_id}.yml"
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
                
                # Extract the business config (our files have the business name as the root key)
                if business_id in config:
                    business_config = config[business_id]
                    
                    # Convert to the format the app expects
                    result = {
                        'business_type': 'dental',  # Default for slot_types
                        'business_info': {},
                        'working_hours': business_config.get('working_hours', {}),
                        'timezone': business_config.get('timezone', 'Europe/Prague'),
                        'turnover_time': business_config.get('turnover_time', 20),
                        'service_types': business_config.get('service_types', {}),
                        'staff': business_config.get('staff', {}),
                        'holidays': business_config.get('holidays', []),
                        'business_rules': business_config.get('business_rules', {})
                    }
                    
                    print(f"🔍 DEBUG: Business config loaded directly: {result}")
                    return result
                else:
                    print(f"⚠️ Business ID '{business_id}' not found in config file")
                    return {}
        else:
            print(f"⚠️ No config file found for business: {business_id}")
            return {}
    except Exception as e:
        print(f"❌ Error loading business config {business_id}: {e}")
        return {}

# Load messages
def load_messages() -> dict:
    """Load message templates from YAML file."""
    with open("messages.yml", 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)

def get_tts_play_url(text: str, lang: str) -> str:
    """Get TTS play URL using the same hash generation as TTS manager."""
    try:
        tts_file = tts_manager.get_tts_audio(text, lang)
        if tts_file:
            filename = os.path.basename(tts_file)
            return f"/static/tts_cache/{filename}"
        else:
            return None
    except Exception as e:
        print(f"Error getting TTS URL: {e}")
        return None

# OpenAI Whisper transcription
def transcribe(url: str, lang_hint: str = None) -> str:
    """Transcribe audio using OpenAI Whisper."""
    try:
        if not openai_client:
            debug_log("OpenAI client not available")
            return ""
        
        # Download audio from Twilio URL
        import requests
        response = requests.get(url)
        if response.status_code != 200:
            debug_log(f"Failed to download audio: {response.status_code}")
            return ""
        
        # Save to temporary file
        temp_file = "temp_audio.mp3"
        with open(temp_file, "wb") as f:
            f.write(response.content)
        
        # Transcribe with Whisper
        with open(temp_file, "rb") as f:
            transcript = openai_client.audio.transcriptions.create(
                model="whisper-1",
                file=f,
                language=lang_hint
            )
        
        # Clean up
        os.remove(temp_file)
        
        return transcript.text.strip()
        
    except Exception as e:
        debug_log(f"Transcription error: {e}")
        return ""

def detect_cancel_intent(text: str, lang: str) -> str | None:
    """Detect if user wants to cancel or reschedule an appointment."""
    if not text:
        return None
    
    # Normalize text (remove diacritics)
    def _norm(t: str) -> str:
        import unicodedata
        return unicodedata.normalize('NFKD', t.lower()).encode('ASCII', 'ignore').decode('ASCII')
    
    t = _norm(text)
    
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
    
    # Check for cancel intent
    for keyword in cancel_keywords[lang_prefix]:
        if keyword in t:
            return "cancel"
    
    # Check for reschedule intent
    for keyword in reschedule_keywords[lang_prefix]:
        if keyword in t:
            return "reschedule"
    
    return None

def handle_cancellation_request(sid: str, lang: str) -> Response:
    """Handle cancellation/reschedule request."""
    resp = VoiceResponse()
    
    if lang.startswith("cs"):
        resp.say("Rozumím, že chcete zrušit nebo změnit rezervaci. Prosím zavolejte na recepci pro pomoc.", voice="alice", language="cs-CZ")
    else:
        resp.say("I understand you want to cancel or change your reservation. Please call reception for assistance.", voice="alice", language="en-US")
    
    resp.hangup()
    return Response(str(resp), mimetype="application/xml")

def speak(resp: VoiceResponse, text: str, lang: str):
    """Add speech to voice response using Google TTS."""
    try:
        # Generate TTS audio using our TTS manager
        audio_url = tts_manager.speak(text, lang)
        
        # Add the audio to the response
        resp.play(audio_url)
        
    except Exception as e:
        debug_log(f"TTS error, falling back to Twilio voice: {e}")
        # Fallback to Twilio voice if TTS fails
        if lang.startswith("cs"):
            resp.say(text, voice="alice", language="cs-CZ")
        else:
            resp.say(text, voice="alice", language="en-US")

def offer_voice_slots(sid: str, lang: str) -> Response:
    """Offer available slots for voice calls."""
    try:
        debug_log(f"offering voice slots for sid={sid}")
        
        # Get available slots
        cfg = load_business_cfg(BUSINESS_ID)
        type_key = call_type.get(sid, "prevention_checkup")
        
        # Get appointment duration
        duration_min = get_appointment_duration(type_key, BUSINESS_ID) + TURNOVER_MIN
        
        start_utc = datetime.now(ZoneInfo(CLINIC_TZ))
        end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)
        
        slots = GOOGLE.list_free_slots(
            business_id=BUSINESS_ID,
            start=start_utc,
            end=end_utc,
            duration_min=duration_min,
            max_slots=15,
            working_hours=cfg.get("working_hours", {}),
            tz=cfg.get("timezone", CLINIC_TZ),
        )
        
        if not slots:
            resp = VoiceResponse()
            if lang.startswith("cs"):
                speak(resp, "Omlouvám se, ale momentálně nemám žádné volné termíny. Zkuste to prosím později nebo zavolejte na recepci.", lang)
            else:
                speak(resp, "I'm sorry, but I don't have any available slots right now. Please try later or call reception.", lang)
            resp.hangup()
            return Response(str(resp), mimetype="application/xml")
        
        # Limit to 3 slots for voice
        offer_list = slots[:3]
        app.config.setdefault("OFFERS", {})[sid] = offer_list
        
        # Format slots for voice
        spoken = verbalize_slots(offer_list, lang)
        resp = VoiceResponse()
        
        if lang.startswith("cs"):
            speak(resp, f"Vyhovuje vám některý z následujících termínů? {spoken}", lang)
        else:
            speak(resp, f"Would any of the following times work for you? {spoken}", lang)
        
        # Record time selection
        resp.record(action="/voice/pick", method="POST", maxLength=15, timeout=8, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
        
    except Exception as e:
        debug_log(f"Error offering voice slots: {e}")
        resp = VoiceResponse()
        speak(resp, "Omlouvám se za chybu. Prosím zavolejte na recepci.", lang)
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

@app.route("/voice/day_preferences", methods=["POST"])
def voice_day_preferences():
    """Handle day preference selection."""
    try:
        sid = request.form["CallSid"]
        debug_log(f"/voice/day_preferences sid={sid}")
        
        url = request.form.get("RecordingUrl")
        lang = call_lang.get(sid, "cs-CZ")
        
        resp = VoiceResponse()
        txt = transcribe(url, lang_hint=lang)
        debug_log(f"/voice/day_preferences text='{txt}'")
        call_transcript[sid] = (call_transcript.get(sid, "") + "\n" + txt).strip()
        
        # Parse preferred days
        preferred_days = parse_preferred_days(txt, lang)
        if preferred_days:
            # Find slots for preferred days
            slots = find_slots_for_preferred_days(sid, preferred_days, lang)
            if slots:
                # Offer the slots
                return offer_preferred_day_slots(sid, slots, lang)
            else:
                # No slots available for preferred days
                if lang.startswith("cs"):
                    speak(resp, "Omlouvám se, ale nemám volné termíny ve vašich preferovaných dnech. Zkuste to prosím později nebo zavolejte na recepci.", lang)
                else:
                    speak(resp, "I'm sorry, but I don't have available slots on your preferred days. Please try later or call reception.", lang)
                resp.hangup()
                return Response(str(resp), mimetype="application/xml")
        else:
            # Couldn't understand day preferences
            if lang.startswith("cs"):
                speak(resp, "Nerozuměl jsem vašim preferovaným dnům. Prosím zopakujte nebo zavolejte na recepci.", lang)
            else:
                speak(resp, "I couldn't understand your preferred days. Please repeat or call reception.", lang)
            resp.hangup()
            return Response(str(resp), mimetype="application/xml")
            
    except Exception as e:
        debug_log(f"Error in voice day preferences: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

@app.route("/voice/pick", methods=["POST"])
def voice_pick():
    """Handle slot selection."""
    try:
        sid = request.form["CallSid"]
        debug_log(f"/voice/pick sid={sid}")
        
        url = request.form.get("RecordingUrl")
        lang = call_lang.get(sid, "cs-CZ")
        
        resp = VoiceResponse()
        txt = transcribe(url, lang_hint=lang)
        debug_log(f"/voice/pick text='{txt}'")
        call_transcript[sid] = (call_transcript.get(sid, "") + "\n" + txt).strip()
        
        # Check for cancellation
        cancel_intent = detect_cancel_intent(txt, lang)
        if cancel_intent:
            return handle_cancellation_request(sid, lang)
        
        # Check for day preferences
        if any(word in txt.lower() for word in ["zítra", "zitra", "pozítří", "pozitri", "příští", "pristi"]):
            return ask_for_day_preferences(sid, lang)
        
        # Check for "more options"
        if any(word in txt.lower() for word in ["více", "vice", "další", "dalsi", "jiné", "jine"]):
            return offer_voice_slots(sid, lang)
        
        # Try to parse slot selection
        selected_slot = parse_slot_selection(txt, app.config.get("OFFERS", {}).get(sid, []))
        if selected_slot:
            # Book the appointment
            return book_appointment(sid, selected_slot, lang)
        
        # If we can't understand, offer slots again
        resp.say("Nerozuměl jsem vašemu výběru. Prosím zopakujte.", voice="alice", language=lang)
        resp.record(action="/voice/pick", method="POST", maxLength=30, timeout=2, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
        
    except Exception as e:
        debug_log(f"Error in voice pick: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

# Main route for voice calls (root)
@app.route("/", methods=["POST"])
def voice_webhook():
    """Handle incoming voice calls."""
    try:
        sid = request.form["CallSid"]
        debug_log(f"/voice start sid={sid}")
        
        # Initialize call state
        call_lang[sid] = None
        call_transcript[sid] = ""
        call_type[sid] = None
        attempt_counts[sid] = 0
        
        resp = VoiceResponse()
        
        # Start with Czech greeting
        welcome_text = script_manager.get_script("voice_calls", "welcome", "cs")
        try:
            tts_url = get_tts_play_url(welcome_text, "cs-CZ")
            if tts_url:
                resp.play(tts_url)
            else:
                resp.say(welcome_text, voice="alice", language="cs-CZ")
        except Exception as e:
            resp.say(welcome_text, voice="alice", language="cs-CZ")
        
        resp.record(action="/voice/response", method="POST", maxLength=30, timeout=2, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
        
    except Exception as e:
        debug_log(f"Error in voice webhook: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

# Voice route that Twilio is actually calling
@app.route("/voice", methods=["POST"])
def voice_webhook_voice():
    """Handle incoming voice calls at /voice endpoint."""
    try:
        sid = request.form["CallSid"]
        debug_log(f"/voice start sid={sid}")
        
        # Initialize call state
        call_lang[sid] = None
        call_transcript[sid] = ""
        call_type[sid] = None
        attempt_counts[sid] = 0
        
        resp = VoiceResponse()
        
        # Start with Czech greeting
        welcome_text = script_manager.get_script("voice_calls", "welcome", "cs")
        try:
            tts_url = get_tts_play_url(welcome_text, "cs-CZ")
            if tts_url:
                resp.play(tts_url)
            else:
                resp.say(welcome_text, voice="alice", language="cs-CZ")
        except Exception as e:
            resp.say(welcome_text, voice="alice", language="cs-CZ")
        
        resp.record(action="/voice/response", method="POST", maxLength=30, timeout=2, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
        
    except Exception as e:
        debug_log(f"Error in voice webhook: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

@app.route("/voice/response", methods=["POST"])
def voice_response():
    """Handle voice response and detect appointment type."""
    try:
        sid = request.form["CallSid"]
        debug_log(f"/voice/response sid={sid}")
        
        url = request.form.get("RecordingUrl")
        
        # Transcribe and detect language
        txt = transcribe(url, lang_hint=None)
        debug_log(f"/voice/response text='{txt}'")
        lang = detect_language(txt)
        call_lang[sid] = lang
        call_transcript[sid] = txt
        debug_log(f"/voice/response detected language -> {lang}")

        # Check for cancellation intent first
        cancel_intent = detect_cancel_intent(txt, lang)
        debug_log(f"/voice/response cancel intent check: '{txt}' -> {cancel_intent}")
        if cancel_intent:
            call_cancel_mode[sid] = cancel_intent
            call_cancel_phone[sid] = request.form.get("From", "")
            call_cancel_attempts[sid] = 0
            debug_log(f"/voice/response detected cancel intent: {cancel_intent}, phone: {call_cancel_phone[sid]}")
            return handle_cancellation_request(sid, lang)

        # If non-Czech detected, replay greeting in detected language
        if lang.startswith("en"):
            resp = VoiceResponse()
            welcome_text = script_manager.get_script("voice_calls", "welcome", "en")
            try:
                tts_url = get_tts_play_url(welcome_text, lang)
                if tts_url:
                    resp.play(tts_url)
                else:
                    resp.say(welcome_text, voice="alice", language=lang)
            except Exception as e:
                resp.say(welcome_text, voice="alice", language=lang)
            
            resp.record(action="/voice/type", method="POST", maxLength=30, timeout=2, playBeep=False)
            return Response(str(resp), mimetype="application/xml")

        # For Czech, detect appointment type
        appt_type = detect_appt_type(txt)
        if appt_type and appt_type != "generic":
            call_type[sid] = appt_type
            return offer_voice_slots(sid, lang)
        else:
            resp = VoiceResponse()
            instruction_text = script_manager.get_script("voice_calls", "appointment_instruction", lang)
            try:
                tts_url = get_tts_play_url(instruction_text, lang)
                if tts_url:
                    resp.play(tts_url)
                else:
                    resp.say(instruction_text, voice="alice", language=lang)
            except Exception as e:
                resp.say(instruction_text, voice="alice", language=lang)
            
            resp.record(action="/voice/type", method="POST", maxLength=30, timeout=2, playBeep=False)
            return Response(str(resp), mimetype="application/xml")
            
    except Exception as e:
        debug_log(f"Error in voice response: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

@app.route("/voice/type", methods=["POST"])
def voice_type():
    """Handle appointment type detection."""
    try:
        sid = request.form["CallSid"]
        debug_log(f"/voice/type sid={sid}")
        
        url = request.form.get("RecordingUrl")
        lang = call_lang.get(sid, "cs-CZ")
        
        resp = VoiceResponse()
        txt = transcribe(url, lang_hint=lang)
        debug_log(f"/voice/type text='{txt}'")
        call_transcript[sid] = (call_transcript.get(sid, "") + "\n" + txt).strip()
        
        appt_type = detect_appt_type(txt)
        if not appt_type or appt_type == "generic":
            # Ask once more
            try_again_text = script_manager.get_script("voice_calls", "try_again", lang)
            try:
                tts_url = get_tts_play_url(try_again_text, lang)
                if tts_url:
                    resp.play(tts_url)
                else:
                    resp.say(try_again_text, voice="alice", language=lang)
            except Exception as e:
                resp.say(try_again_text, voice="alice", language=lang)
            
            resp.record(action="/voice/type", method="POST", maxLength=30, timeout=2, playBeep=False)
            return Response(str(resp), mimetype="application/xml")
        
        debug_log(f"/voice/type detected type={appt_type}")
        call_type[sid] = appt_type
        return offer_voice_slots(sid, lang)
        
    except Exception as e:
        debug_log(f"Error in voice type: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

# WhatsApp webhook route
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

# Health check route
@app.route("/health", methods=["GET"])
def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "version": "1.4.0", "modules": "loaded"}

# Business Management Routes
@app.route("/business", methods=["GET"])
def business_management_page():
    """Business management interface."""
    return business_management.get_business_config_form()

@app.route("/business/switch", methods=["POST"])
def switch_business():
    """Switch to a different business configuration."""
    business_id = request.form.get("business_id")
    if business_id and business_management.switch_business(business_id):
        return redirect("/business?status=switched")
    return redirect("/business?status=error")

@app.route("/business/create", methods=["POST"])
def create_business():
    """Create a new business configuration."""
    business_info = {
        'business_id': request.form.get("business_id"),
        'name': request.form.get("business_name"),
        'business_type': request.form.get("business_type"),
        'phone': request.form.get("phone"),
        'email': request.form.get("email")
    }
    
    if business_management.create_new_business(business_info):
        return redirect("/business?status=created")
    return redirect("/business?status=error")

@app.route("/business/services", methods=["GET"])
def service_management_page():
    """Service management interface."""
    return business_management.get_service_management_form()

@app.route("/business/service/add", methods=["POST"])
def add_service():
    """Add a new service to the current business."""
    service_config = {
        'name_cs': request.form.get("service_name_cs"),
        'name_en': request.form.get("service_name_en"),
        'duration': int(request.form.get("service_duration", 60)),
        'calendar_title_cs': request.form.get("calendar_title_cs"),
        'calendar_title_en': request.form.get("calendar_title_en")
    }
    
    service_key = request.form.get("service_key")
    if service_key and business_management.add_custom_service(service_key, service_config):
        return redirect("/business/services?status=added")
    return redirect("/business/services?status=error")

@app.route("/business/tts/update", methods=["POST"])
def update_tts_settings():
    """Update TTS settings for the current business."""
    try:
        tts_provider = request.form.get("tts_provider")
        tts_voice = request.form.get("tts_voice")
        tts_speaking_rate = float(request.form.get("tts_speaking_rate", 0.9))
        tts_pitch = float(request.form.get("tts_pitch", 0.0))
        
        # Update TTS manager settings
        tts_manager.set_tts_provider(tts_provider)
        if tts_voice:
            tts_manager.set_voice(tts_voice)
        tts_manager.set_speaking_rate(tts_speaking_rate)
        tts_manager.set_pitch(tts_pitch)
        
        # Save to business config (you can implement this later)
        print(f"TTS Settings updated: Provider={tts_provider}, Voice={tts_voice}, Rate={tts_speaking_rate}, Pitch={tts_pitch}")
        
        return redirect("/business/services?status=tts_updated")
    except Exception as e:
        print(f"Error updating TTS settings: {e}")
        return redirect("/business/services?status=tts_error")

@app.route("/business/service/edit", methods=["POST"])
def edit_service():
    """Edit an existing service in the current business."""
    service_key = request.form.get("service_key")
    service_config = {
        'name_cs': request.form.get("service_name_cs"),
        'name_en': request.form.get("service_name_en"),
        'duration': int(request.form.get("service_duration", 60)),
        'calendar_title_cs': request.form.get("calendar_title_cs"),
        'calendar_title_en': request.form.get("calendar_title_en")
    }
    
    if service_key and business_management.edit_service(service_key, service_config):
        return redirect("/business/services?status=updated")
    return redirect("/business/services?status=error")

@app.route("/business/service/delete", methods=["POST"])
def delete_service():
    """Delete a service from the current business."""
    service_key = request.form.get("service_key")
    
    if service_key and business_management.delete_service(service_key):
        return redirect("/business/services?status=deleted")
    return redirect("/business/services?status=error")

@app.route("/business/slots/update", methods=["POST"])
def update_slot_settings():
    """Update time slot settings for the current business."""
    try:
        # Get slot management settings
        slot_settings = {
            'max_preferred_days': int(request.form.get("max_preferred_days", 3)),
            'slots_per_preferred_day': int(request.form.get("slots_per_preferred_day", 2)),
            'max_total_slots_displayed': int(request.form.get("max_total_slots_displayed", 6)),
            'turnover_time': int(request.form.get("turnover_time", 20)),
            'min_gap_between_slots': int(request.form.get("min_gap_between_slots", 20)),
            'max_slots_per_day': int(request.form.get("max_slots_per_day", 20)),
            'max_advance_booking_days': int(request.form.get("max_advance_booking_days", 60)),
            'cancellation_policy_hours': int(request.form.get("cancellation_policy_hours", 24)),
            'slot_consolidation': 'slot_consolidation' in request.form
        }
        
        # Update the business configuration
        success = business_management.update_slot_settings(slot_settings)
        if success:
            return redirect("/business/services?status=slots_updated")
        else:
            return redirect("/business/services?status=error")
            
    except Exception as e:
        debug_log(f"Error updating slot settings: {e}", "❌")
        return redirect("/business/services?status=error")

@app.route("/business/hours/update", methods=["POST"])
def update_working_hours():
    """Update working hours for the current business."""
    try:
        # Get timezone
        timezone = request.form.get("timezone", "Europe/Prague")
        
        # Get working hours for each day
        working_hours = {}
        days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        
        for day in days:
            if f"work_{day}" in request.form:
                start_time = request.form.get(f"start_{day}")
                end_time = request.form.get(f"end_{day}")
                if start_time and end_time:
                    working_hours[day] = [start_time, end_time]
        
        # Update the business configuration
        success = business_management.update_working_hours(working_hours, timezone)
        if success:
            return redirect("/business/services?status=hours_updated")
        else:
            return redirect("/business/services?status=error")
            
    except Exception as e:
        debug_log(f"Error updating working hours: {e}", "❌")
        return redirect("/business/services?status=error")

# Missing helper functions for voice calls
def ask_for_day_preferences(sid: str, lang: str) -> Response:
    """Ask user for day preferences."""
    try:
        resp = VoiceResponse()
        
        if lang.startswith("cs"):
            resp.say("Které dny vám vyhovují? Můžete říct například 'zítra', 'pozítří', nebo 'příští týden'.", voice="alice", language="cs-CZ")
        else:
            resp.say("Which days work for you? You can say 'tomorrow', 'day after tomorrow', or 'next week'.", voice="alice", language="en-US")
        
        resp.record(action="/voice/day_preferences", method="POST", maxLength=30, timeout=8, playBeep=False)
        return Response(str(resp), mimetype="application/xml")
        
    except Exception as e:
        debug_log(f"Error asking for day preferences: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

def parse_slot_selection(text: str, available_slots: list) -> dict | None:
    """Parse slot selection from text."""
    try:
        # Check for number selection (1, 2, 3, etc.)
        import re
        number_match = re.search(r'\b(\d+)\b', text)
        if number_match:
            slot_index = int(number_match.group(1)) - 1
            if 0 <= slot_index < len(available_slots):
                return available_slots[slot_index]
        
        # Check for exact date/time matches
        for slot in available_slots:
            slot_str = slot.get("start", "").strftime("%d.%m.%Y v %H:%M")
            if slot_str in text:
                return slot
        
        return None
        
    except Exception as e:
        debug_log(f"Error parsing slot selection: {e}")
        return None

def book_appointment(sid: str, selected_slot: dict, lang: str) -> Response:
    """Book the selected appointment."""
    try:
        resp = VoiceResponse()
        
        # Create the appointment
        cfg = load_business_cfg(BUSINESS_ID)
        type_key = call_type.get(sid, "prevention_checkup")
        
        # Get appointment duration
        duration_min = get_appointment_duration(type_key, BUSINESS_ID)
        
        start_time = selected_slot["start"]
        end_time = start_time + timedelta(minutes=duration_min)
        
        # Create calendar event
        event = GOOGLE.create_event(
            business_id=BUSINESS_ID,
            start=start_time,
            end=end_time,
            title=get_calendar_event_title(type_key, lang),
            attendee_phone=call_cancel_phone.get(sid, ""),
            attendee_email="",
            notes=f"Booked via voice call. Call SID: {sid}"
        )
        
        if event:
            # Success message
            if lang.startswith("cs"):
                success_text = f"Výborně! Vaše schůzka byla rezervována na {start_time.strftime('%d.%m.%Y v %H:%M')}. Děkujeme za volání."
            else:
                success_text = f"Great! Your appointment has been booked for {start_time.strftime('%d.%m.%Y at %H:%M')}. Thank you for calling."
            
            resp.say(success_text, voice="alice", language=lang)
            resp.hangup()
            
            # Clean up call state
            cleanup_call_state(sid)
            
            return Response(str(resp), mimetype="application/xml")
        else:
            # Error message
            if lang.startswith("cs"):
                error_text = "Omlouvám se, ale nepodařilo se rezervovat schůzku. Prosím zavolejte na recepci."
            else:
                error_text = "I'm sorry, but I couldn't book the appointment. Please call reception."
            
            resp.say(error_text, voice="alice", language=lang)
            resp.hangup()
            return Response(str(resp), mimetype="application/xml")
            
    except Exception as e:
        debug_log(f"Error booking appointment: {e}")
        resp = VoiceResponse()
        resp.say("Omlouvám se za chybu. Prosím zavolejte na recepci.", voice="alice", language="cs-CZ")
        resp.hangup()
        return Response(str(resp), mimetype="application/xml")

def cleanup_call_state(sid: str):
    """Clean up call state variables."""
    try:
        for key in [call_lang, call_transcript, call_type, call_slots, call_cancel_mode, call_cancel_phone, call_cancel_attempts, attempt_counts]:
            if sid in key:
                del key[sid]
    except Exception as e:
        debug_log(f"Error cleaning up call state: {e}")

def parse_preferred_days(text: str, lang: str) -> list:
    """Parse preferred days from text."""
    try:
        preferred_days = []
        text_lower = text.lower()
        
        # Czech day preferences
        if lang.startswith("cs"):
            if "zítra" in text_lower or "zitra" in text_lower:
                preferred_days.append("tomorrow")
            if "pozítří" in text_lower or "pozitri" in text_lower:
                preferred_days.append("day_after_tomorrow")
            if "příští" in text_lower or "pristi" in text_lower:
                preferred_days.append("next_week")
        else:
            # English day preferences
            if "tomorrow" in text_lower:
                preferred_days.append("tomorrow")
            if "day after tomorrow" in text_lower or "day after" in text_lower:
                preferred_days.append("day_after_tomorrow")
            if "next week" in text_lower:
                preferred_days.append("next_week")
        
        return preferred_days
        
    except Exception as e:
        debug_log(f"Error parsing preferred days: {e}")
        return []

def find_slots_for_preferred_days(whatsapp_sid: str, preferred_days: list, lang: str) -> list:
    """Find slots for preferred days."""
    try:
        cfg = load_business_cfg(BUSINESS_ID)
        type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
        duration_min = get_appointment_duration(type_key, BUSINESS_ID) + TURNOVER_MIN
        
        start_utc = datetime.now(ZoneInfo(CLINIC_TZ))
        end_utc = start_utc + timedelta(days=LOOKAHEAD_DAYS)
        
        slots = GOOGLE.list_free_slots(
            business_id=BUSINESS_ID,
            start=start_utc,
            end=end_utc,
            duration_min=duration_min,
            max_slots=15,
            working_hours=cfg.get("working_hours", {}),
            tz=cfg.get("timezone", CLINIC_TZ),
        )
        
        if not slots:
            return []
        
        # Filter slots based on preferred days
        filtered_slots = []
        for slot in slots:
            slot_date = slot["start"].date()
            today = datetime.now(ZoneInfo(CLINIC_TZ)).date()
            
            for day_pref in preferred_days:
                if day_pref == "tomorrow" and slot_date == today + timedelta(days=1):
                    filtered_slots.append(slot)
                elif day_pref == "day_after_tomorrow" and slot_date == today + timedelta(days=2):
                    filtered_slots.append(slot)
                elif day_pref == "next_week" and slot_date >= today + timedelta(days=7):
                    filtered_slots.append(slot)
        
        # Limit to 6 slots (max 3 days, 2 slots per day)
        return filtered_slots[:6]
        
    except Exception as e:
        debug_log(f"Error finding slots for preferred days: {e}")
        return []

# WhatsApp helper functions
def process_whatsapp_message(whatsapp_sid: str, from_number: str, body: str) -> str:
    """Process WhatsApp message and return appropriate response."""
    print(f"🔍 DEBUG: process_whatsapp_message called with sid={whatsapp_sid}, from={from_number}, body='{body}'")
    
    body_lower = body.lower().strip()
    
    # Initialize flow manager for language detection
    flow_manager = FlowManager(BUSINESS_ID)
    
    # Detect language if not set
    if not whatsapp_lang.get(whatsapp_sid):
        detected_lang = flow_manager.detect_language(body)
        whatsapp_lang[whatsapp_sid] = detected_lang
        print(f"🔍 DEBUG: Language detected: {detected_lang}")
    
    lang = whatsapp_lang[whatsapp_sid]
    print(f"🔍 DEBUG: Using language: {lang}")
    
    # Detect cancellation intent first
    cancel_intent = detect_cancel_intent(body, lang)
    if cancel_intent:
        whatsapp_cancel_mode[whatsapp_sid] = cancel_intent
        whatsapp_cancel_phone[whatsapp_sid] = from_number
        whatsapp_cancel_attempts[whatsapp_sid] = 0
        return handle_whatsapp_cancellation(whatsapp_sid, lang)
    
    # Flow manager already initialized above
    
    # Check if we're waiting for appointment type selection FIRST
    if whatsapp_sid in whatsapp_waiting_for_type:
        print(f"🔍 DEBUG: Processing appointment type selection")
        selected_type = flow_manager.process_appointment_type_selection(body, lang)
        if selected_type:
            whatsapp_type[whatsapp_sid] = selected_type
            del whatsapp_waiting_for_type[whatsapp_sid]
            print(f"🔍 DEBUG: Appointment type selected: {selected_type}")
            return offer_whatsapp_slots(whatsapp_sid, lang)
        else:
            # Invalid selection, ask again
            return flow_manager.get_text("error_invalid_selection", lang) + "\n\n" + flow_manager.format_appointment_type_list(lang)
    
    # Detect appointment type if not set
    if not whatsapp_type.get(whatsapp_sid):
        print(f"🔍 DEBUG: No appointment type set, detecting...")
        detected_type = flow_manager.detect_appointment_type(body, lang)
        print(f"🔍 DEBUG: Detected appointment type: {detected_type}")
        
        if detected_type:
            # Appointment type detected, proceed to slots
            whatsapp_type[whatsapp_sid] = detected_type
            print(f"🔍 DEBUG: Appointment type set to: {detected_type}, calling offer_whatsapp_slots")
            return offer_whatsapp_slots(whatsapp_sid, lang)
        else:
            # No appointment type detected, ask user to select
            print(f"🔍 DEBUG: No appointment type detected, asking user to select")
            whatsapp_waiting_for_type[whatsapp_sid] = True
            return flow_manager.get_text("appointment_type_question", lang) + "\n\n" + flow_manager.format_appointment_type_list(lang)
    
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
    print(f"🔍 DEBUG: Starting offer_whatsapp_slots for sid={whatsapp_sid}")
    
    type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
    print(f"🔍 DEBUG: Appointment type key = {type_key}")
    
    # Load business configuration
    print(f"🔍 DEBUG: About to load business config for BUSINESS_ID={BUSINESS_ID}")
    cfg = load_business_cfg(BUSINESS_ID)
    print(f"🔍 DEBUG: Business config loaded: {cfg}")
    
    if not cfg:
        print(f"❌ DEBUG: Business config is empty or None")
        if lang.startswith("cs"):
            return "Omlouvám se, ale došlo k chybě při načítání konfigurace. Prosím zavolejte na recepci."
        else:
            return "I'm sorry, but there was an error loading configuration. Please call reception."
    
    print(f"🔍 DEBUG: Business config keys: {list(cfg.keys()) if cfg else 'None'}")
    
    # Get appointment duration
    print(f"🔍 DEBUG: About to get appointment duration for type_key={type_key}")
    duration_min = get_appointment_duration(type_key, BUSINESS_ID) + TURNOVER_MIN
    print(f"🔍 DEBUG: Appointment duration = {duration_min} minutes")
    
    print(f"🔍 DEBUG: About to call GOOGLE.list_free_slots")
    slots = GOOGLE.list_free_slots(
        business_id=BUSINESS_ID,
        start=datetime.now(ZoneInfo(CLINIC_TZ)),
        end=datetime.now(ZoneInfo(CLINIC_TZ)) + timedelta(days=LOOKAHEAD_DAYS),
        duration_min=duration_min,
        max_slots=15,
        working_hours=cfg.get("working_hours", {}),
        tz=cfg.get("timezone", CLINIC_TZ),
    )
    print(f"🔍 DEBUG: Got {len(slots) if slots else 0} slots from Google")
    
    if not slots:
        print(f"🔍 DEBUG: No slots available")
        if lang.startswith("cs"):
            return "Omlouvám se, ale momentálně nemám žádné volné termíny. Zkuste to prosím později nebo zavolejte na recepci."
        else:
            return "I'm sorry, but I don't have any available slots right now. Please try later or call reception."
    
    # Format slots for WhatsApp
    print(f"🔍 DEBUG: About to format slots")
    slot_text = format_whatsapp_slots(slots, lang)
    print(f"🔍 DEBUG: Formatted slot text: {slot_text}")
    
    # Store the offers for this WhatsApp session so number selection works
    app.config.setdefault("WHATSAPP_OFFERS", {})[whatsapp_sid] = slots[:3]  # Store first 3 slots
    print(f"🔍 DEBUG: Stored {len(slots[:3])} slots in WHATSAPP_OFFERS")
    
    if lang.startswith("cs"):
        response = f"Vidím volné termíny pro {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nŘekněte mi prosím, který termín vám vyhovuje, nebo napište 'více možností' pro další termíny."
    else:
        response = f"I see available slots for {get_appointment_type_name(type_key, lang)}:\n\n{slot_text}\n\nPlease tell me which time works for you, or write 'more options' for additional times."
    
    print(f"🔍 DEBUG: Final response: {response}")
    return response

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

def handle_whatsapp_slot_selection(whatsapp_sid: str, body: str, lang: str) -> str:
    """Handle WhatsApp slot selection."""
    import re
    
    body_lower = body.lower().strip()
    
    # Check for "more options"
    if any(word in body_lower for word in ["více", "vice", "další", "dalsi", "jiné", "jine", "more", "options"]):
        return offer_whatsapp_slots(whatsapp_sid, lang)
    
    # Check for number selection (1, 2, 3, etc.)
    number_match = re.search(r'\b(\d+)\b', body)
    if number_match:
        slot_index = int(number_match.group(1)) - 1
        available_slots = app.config.get("WHATSAPP_OFFERS", {}).get(whatsapp_sid, [])
        
        if 0 <= slot_index < len(available_slots):
            selected_slot = available_slots[slot_index]
            return book_whatsapp_appointment(whatsapp_sid, selected_slot, lang)
        else:
            # Invalid slot number
            if lang.startswith("cs"):
                return f"Neplatné číslo termínu. Prosím vyberte číslo od 1 do {len(available_slots)}."
            else:
                return f"Invalid slot number. Please select a number from 1 to {len(available_slots)}."
    
    # Check for exact date/time matches
    available_slots = app.config.get("WHATSAPP_OFFERS", {}).get(whatsapp_sid, [])
    for slot in available_slots:
        slot_str = slot.get("start", "").strftime("%d.%m.%Y v %H:%M")
        if slot_str in body:
            return book_whatsapp_appointment(whatsapp_sid, slot, lang)
    
    # Check for partial date matches (e.g., "04.09" or "4.9")
    for slot in available_slots:
        slot_date = slot.get("start", "")
        # Check if user mentioned the date in various formats
        date_formats = [
            slot_date.strftime("%d.%m"),  # 04.09
            slot_date.strftime("%d.%m."),  # 04.09.
            slot_date.strftime("%d.%m.%Y"),  # 04.09.2025
            slot_date.strftime("%d.%m.%Y"),  # 4.9.2025
        ]
        
        for date_format in date_formats:
            if date_format in body:
                return book_whatsapp_appointment(whatsapp_sid, slot, lang)
    
    # If we can't understand, offer slots again
    if lang.startswith("cs"):
        return "Nerozuměl jsem vašemu výběru. Prosím zopakujte nebo vyberte číslo termínu."
    else:
        return "I couldn't understand your selection. Please repeat or select the appointment number."

# Day preferences functionality can be added later
# For now, we'll focus on basic slot selection

def book_whatsapp_appointment(whatsapp_sid: str, selected_slot: dict, lang: str) -> str:
    """Book WhatsApp appointment."""
    try:
        # Create the appointment
        cfg = load_business_cfg(BUSINESS_ID)
        type_key = whatsapp_type.get(whatsapp_sid, "prevention_checkup")
        
        # Get appointment duration
        duration_min = get_appointment_duration(type_key, BUSINESS_ID)
        
        start_time = selected_slot["start"]
        end_time = start_time + timedelta(minutes=duration_min)
        
        # Get phone number from the current session
        # The phone number should be stored in the session data
        phone_number = ""
        # Look for the phone number in the session ID or stored data
        if whatsapp_sid in whatsapp_lang:
            # Try to extract from session ID format: whatsapp_whatsapp:+420702031717_1234567890
            if "_" in whatsapp_sid:
                phone_part = whatsapp_sid.split("_")[0]
                if "whatsapp:" in phone_part:
                    phone_number = phone_part.replace("whatsapp_", "")
        
        # If we still don't have a phone number, try to get it from the original message
        if not phone_number:
            # This is a fallback - in a real system, we'd store the phone number properly
            phone_number = "unknown"
        
        # Create calendar event
        event = GOOGLE.create_event(
            business_id=BUSINESS_ID,
            start=start_time,
            end=end_time,
            title=get_calendar_event_title(type_key, lang),
            attendee_phone=phone_number,
            attendee_email="",
            notes=f"Booked via WhatsApp. Session ID: {whatsapp_sid}"
        )
        
        if event:
            # Success message
            if lang.startswith("cs"):
                success_text = f"Výborně! Vaše schůzka byla rezervována na {start_time.strftime('%d.%m.%Y v %H:%M')}. Děkujeme za objednávku!"
            else:
                success_text = f"Great! Your appointment has been booked for {start_time.strftime('%d.%m.%Y at %H:%M')}. Thank you for booking!"
            
            # Clean up WhatsApp state
            cleanup_whatsapp_state(whatsapp_sid)
            
            return success_text
        else:
            # Error message
            if lang.startswith("cs"):
                return "Omlouvám se, ale nepodařilo se rezervovat schůzku. Prosím zavolejte na recepci."
            else:
                return "I'm sorry, but I couldn't book the appointment. Please call reception."
            
    except Exception as e:
        debug_log(f"Error booking WhatsApp appointment: {e}")
        if lang.startswith("cs"):
            return "Omlouvám se za chybu. Prosím zavolejte na recepci."
        else:
            return "I'm sorry for the error. Please call reception."

def cleanup_whatsapp_state(whatsapp_sid: str):
    """Clean up WhatsApp state variables."""
    try:
        for key in [whatsapp_lang, whatsapp_transcript, whatsapp_type, whatsapp_cancel_mode, whatsapp_cancel_phone, whatsapp_cancel_attempts, whatsapp_session_start]:
            if whatsapp_sid in key:
                del key[whatsapp_sid]
    except Exception as e:
        debug_log(f"Error cleaning up WhatsApp state: {e}")

def find_appointments_by_phone(phone: str) -> list:
    """Find appointments by phone number."""
    # This is a placeholder - you can implement actual appointment lookup
    return []

def offer_whatsapp_cancel_or_reschedule(whatsapp_sid: str, lang: str, appointment: dict) -> str:
    """Offer cancel or reschedule options."""
    if lang.startswith("cs"):
        return "Našla jsem vaši rezervaci. Chcete ji zrušit nebo změnit termín?"
    else:
        return "I found your appointment. Do you want to cancel it or change the time?"

def list_whatsapp_appointments(whatsapp_sid: str, lang: str, appointments: list) -> str:
    """List multiple appointments."""
    if lang.startswith("cs"):
        return f"Našla jsem {len(appointments)} rezervací. Prosím zavolejte na recepci pro pomoc."
    else:
        return f"I found {len(appointments)} appointments. Please call reception for assistance."

def format_when_sms(dt: datetime, lang: str) -> str:
    """Format datetime for SMS/WhatsApp."""
    if lang.startswith("cs"):
        return f"{dt.strftime('%d.%m.%Y v %H:%M')}"
    else:
        return f"{dt.strftime('%d.%m.%Y at %H:%M')}"

if __name__ == "__main__":
    debug_log("Starting Whisper IVR Modular Application", "🚀")
    debug_log(f"WhatsApp enabled: {WHATSAPP_ENABLED}", "📱")
    debug_log(f"Business ID: {BUSINESS_ID}", "🏢")
    
    app.run(host="0.0.0.0", port=5002, debug=True)
