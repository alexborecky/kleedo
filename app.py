## VERSION 1.2.3 - FLUSH + TIMESTAMPS ADDED

from flask import Flask, request, Response
from twilio.twiml.voice_response import VoiceResponse
from dotenv import load_dotenv
from openai import OpenAI
import os, requests, threading, time
from tempfile import NamedTemporaryFile
from requests.auth import HTTPBasicAuth
from googleapiclient.discovery import build
from google.oauth2 import service_account
import datetime

# 🧠 Shared result state
processing_result = {
    "intent": None,
    "done": False
}

MAX_ATTEMPTS = 3
attempt_counts = {}  # call_sid → number of attempts

# 🔐 Load environment
load_dotenv()
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH = os.getenv("TWILIO_AUTH_TOKEN")

app = Flask(__name__)

# 📋 Google Sheets config
SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
SERVICE_ACCOUNT_FILE = 'credentials.json'
SPREADSHEET_ID = '1muaBtTvOFoZYLWAo5KRB7ulyRz90WLdECw-I1uIjB1U'
RANGE_NAME = 'Sheet1!A:D'

def log_to_sheet(phone_number, transcript, intent):
    creds = service_account.Credentials.from_service_account_file(
        SERVICE_ACCOUNT_FILE, scopes=SCOPES)
    service = build('sheets', 'v4', credentials=creds)

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    values = [[now, phone_number, transcript, intent]]
    body = {'values': values}

    service.spreadsheets().values().append(
        spreadsheetId=SPREADSHEET_ID,
        range=RANGE_NAME,
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body=body
    ).execute()

def extract_intent(transcript):
    transcript = transcript.lower()
    if any(word in transcript for word in ["objednat", "objednal", "objednání", "termín", "návštěva", "kontrola"]):
        return "appointment"
    elif any(word in transcript for word in ["recept", "lék", "předepsat"]):
        return "prescription"
    elif any(word in transcript for word in ["specialista", "odborník", "neurolog", "kardiolog"]):
        return "specialist"
    elif any(word in transcript for word in ["žádanka", "žádanku", "rtg", "rentgen", "ultrazvuk"]):
        return "procedure"
    else:
        return "unknown"

def transcribe_audio(audio_url):
    print("📡 Transcribing from:", audio_url, flush=True)
    for attempt in range(3):
        try:
            time.sleep(1.5)
            r = requests.get(audio_url + ".wav", auth=HTTPBasicAuth(TWILIO_SID, TWILIO_AUTH), stream=True)
            if r.status_code == 200 and len(r.content) > 1000:
                with NamedTemporaryFile(delete=False, suffix=".wav") as temp_file:
                    temp_file.write(r.content)
                    wav_path = temp_file.name
                with open(wav_path, "rb") as audio_file:
                    print("🎙 Calling Whisper...", flush=True)
                    start = time.time()
                    transcript = client.audio.transcriptions.create(
                        model="whisper-1",
                        file=audio_file,
                        language="cs"
                    )
                    print(f"⏱ Whisper took {round(time.time() - start, 2)} seconds", flush=True)
                return transcript.text
        except Exception as e:
            print(f"⚠️ Transcription attempt {attempt + 1} failed:", e, flush=True)
    return None

@app.route("/voice", methods=["POST"])
def voice():
    call_sid = request.form.get("CallSid")
    print(f"📞 Incoming call: {call_sid}", flush=True)

    attempt = attempt_counts.get(call_sid, 0)
    response = VoiceResponse()

    if attempt == 0:
        response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/poc-intro.wav")
    else:
        response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/repeat.wav")

    response.record(
        action="/after-recording",
        method="POST",
        maxLength=30,
        timeout=2.5,
        playBeep=True
    )
    return Response(str(response), mimetype="application/xml")

@app.route("/after-recording", methods=["POST"])
def after_recording():
    recording_url = request.form["RecordingUrl"]
    phone_number = request.form.get("From", "unknown")
    call_sid = request.form.get("CallSid", "unknown")

    print(f"🎙️ Received recording from {phone_number}, Call SID: {call_sid}", flush=True)

    processing_result["intent"] = None
    processing_result["done"] = False

    response = VoiceResponse()

    if attempt_counts.get(call_sid, 0) == 0:
        response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/time-killer.wav")

    threading.Thread(target=process_recording_and_respond, args=(recording_url, phone_number)).start()
    response.redirect("/final", method="POST")
    return Response(str(response), mimetype="application/xml")

def process_recording_and_respond(recording_url, phone_number):
    try:
        print("🎧 Processing in background:", recording_url, flush=True)
        transcript = transcribe_audio(recording_url)
        print("📝 TRANSCRIPTION:", transcript or "[No transcript]", flush=True)

        if not transcript:
            print("❌ No transcript returned", flush=True)
            processing_result["intent"] = "unknown"
            processing_result["done"] = True
            return

        intent = extract_intent(transcript)
        print("🔍 INTENT DETECTED:", intent, flush=True)

        processing_result["intent"] = intent
        processing_result["done"] = True

        log_to_sheet(phone_number, transcript, intent)

    except Exception as e:
        print("❌ Error in background processing:", e, flush=True)
        processing_result["intent"] = "unknown"
        processing_result["done"] = True

@app.route("/final", methods=["POST"])
def final():
    call_sid = request.form.get("CallSid")
    response = VoiceResponse()

    for _ in range(12):
        if processing_result["done"]:
            break
        time.sleep(0.5)

    intent = processing_result["intent"] or "unknown"
    print(f"✅ FINAL INTENT USED: {intent}", flush=True)

    processing_result["intent"] = None
    processing_result["done"] = False

    if intent == "unknown":
        attempt_counts[call_sid] = attempt_counts.get(call_sid, 0) + 1
        if attempt_counts[call_sid] < MAX_ATTEMPTS:
            print(f"🔁 Asking to repeat (Attempt {attempt_counts[call_sid]})", flush=True)
            response.redirect("/voice", method="POST")
            return Response(str(response), mimetype="application/xml")
        else:
            print("❌ Max attempts reached. Ending interaction.", flush=True)
            response.say("I still don't understand. I will connect you with the doctor.", language="en-US")
            attempt_counts.pop(call_sid, None)
            return Response(str(response), mimetype="application/xml")

    attempt_counts.pop(call_sid, None)
    if intent == "appointment":
        response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/appointment.wav")
    elif intent == "prescription":
        response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/prescription.wav")
    elif intent == "specialist":
        response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/specialist.wav")
    elif intent == "procedure":
        response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/procedure.wav")

    return Response(str(response), mimetype="application/xml")

@app.route("/")
def index():
    return "🧠 Whisper Voice Assistant Running"

if __name__ == "__main__":
    app.run(debug=False, host="0.0.0.0", port=5001)


# ## VERSION 1.2.2 - LOOP ADDED FOR UNRECOGNIZED INTEND

# from flask import Flask, request, Response
# from twilio.twiml.voice_response import VoiceResponse
# from dotenv import load_dotenv
# from openai import OpenAI
# import os, requests, threading, time
# from tempfile import NamedTemporaryFile
# from requests.auth import HTTPBasicAuth
# from googleapiclient.discovery import build
# from google.oauth2 import service_account
# import datetime

# # 🧠 Shared result state
# processing_result = {
#     "intent": None,
#     "done": False
# }

# # Unrecognized Intend 

# MAX_ATTEMPTS = 3
# attempt_counts = {}  # call_sid → number of attempts

# # 🔐 Load environment
# load_dotenv()
# client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
# TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
# TWILIO_AUTH = os.getenv("TWILIO_AUTH_TOKEN")

# app = Flask(__name__)

# # 📋 Google Sheets config
# SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
# SERVICE_ACCOUNT_FILE = 'credentials.json'
# SPREADSHEET_ID = '1muaBtTvOFoZYLWAo5KRB7ulyRz90WLdECw-I1uIjB1U'
# RANGE_NAME = 'Sheet1!A:D'

# def log_to_sheet(phone_number, transcript, intent):
#     creds = service_account.Credentials.from_service_account_file(
#         SERVICE_ACCOUNT_FILE, scopes=SCOPES)
#     service = build('sheets', 'v4', credentials=creds)

#     now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
#     values = [[now, phone_number, transcript, intent]]
#     body = {'values': values}

#     service.spreadsheets().values().append(
#         spreadsheetId=SPREADSHEET_ID,
#         range=RANGE_NAME,
#         valueInputOption="RAW",
#         insertDataOption="INSERT_ROWS",
#         body=body
#     ).execute()

# def extract_intent(transcript):
#     transcript = transcript.lower()
#     if any(word in transcript for word in ["objednat", "objednal", "objednání", "termín", "návštěva", "kontrola"]):
#         return "appointment"
#     elif any(word in transcript for word in ["recept", "lék", "předepsat"]):
#         return "prescription"
#     elif any(word in transcript for word in ["specialista", "odborník", "neurolog", "kardiolog"]):
#         return "specialist"
#     elif any(word in transcript for word in ["žádanka", "žádanku", "rtg", "rentgen", "ultrazvuk"]):
#         return "procedure"
#     else:
#         return "unknown"

# def transcribe_audio(audio_url):
#     print("📡 Transcribing from:", audio_url)
#     for attempt in range(5):
#         try:
#             time.sleep(1)
#             r = requests.get(audio_url + ".mp3", auth=HTTPBasicAuth(TWILIO_SID, TWILIO_AUTH))
#             if r.status_code == 200 and len(r.content) > 1000:
#                 with NamedTemporaryFile(delete=False, suffix=".mp3") as temp_file:
#                     temp_file.write(r.content)
#                     mp3_path = temp_file.name
#                 with open(mp3_path, "rb") as audio_file:
#                     transcript = client.audio.transcriptions.create(
#                         model="whisper-1",
#                         file=audio_file,
#                         language="cs"
#                     )
#                 return transcript.text
#         except Exception as e:
#             print(f"⚠️ Transcription attempt {attempt + 1} failed:", e)
#     return None


# ### LOOPED FUNCTION
# @app.route("/voice", methods=["POST"])
# def voice():
#     call_sid = request.form.get("CallSid")
#     print("📞 Incoming call:", call_sid)

#     attempt = attempt_counts.get(call_sid, 0)

#     response = VoiceResponse()
#     if attempt == 0:
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/poc-intro.wav")
#     else:
#         response.say("I didn't quite get that. Can you repeat slower, please?", language="en-US")

#     response.record(
#         action="/after-recording",
#         method="POST",
#         maxLength=30,
#         timeout=2,
#         playBeep=True
#     )
#     return Response(str(response), mimetype="application/xml")


# @app.route("/after-recording", methods=["POST"])
# def after_recording():
#     recording_url = request.form["RecordingUrl"]
#     phone_number = request.form.get("From", "unknown")
#     call_sid = request.form.get("CallSid", "unknown")

#     # Reset state before processing
#     processing_result["intent"] = None
#     processing_result["done"] = False

#     response = VoiceResponse()

#     # Only play time killer if it's the first attempt
#     if attempt_counts.get(call_sid, 0) == 0:
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/time-killer.wav")

#     # Start background transcription + analysis
#     threading.Thread(target=process_recording_and_respond, args=(recording_url, phone_number)).start()

#     response.pause(length=2.5)
#     response.redirect("/final", method="POST")
#     return Response(str(response), mimetype="application/xml")

# def process_recording_and_respond(recording_url, phone_number):
#     try:
#         print("🎧 Processing in background:", recording_url)
#         transcript = transcribe_audio(recording_url)
#         print("📝 TRANSCRIPTION:", transcript or "[No transcript]")

#         if not transcript:
#             print("❌ No transcript returned")
#             processing_result["intent"] = "unknown"
#             processing_result["done"] = True
#             return

#         intent = extract_intent(transcript)
#         print("🔍 INTENT DETECTED:", intent)

#         processing_result["intent"] = intent
#         processing_result["done"] = True

#         log_to_sheet(phone_number, transcript, intent)

#     except Exception as e:
#         print("❌ Error in background processing:", e)
#         processing_result["intent"] = "unknown"
#         processing_result["done"] = True


# @app.route("/final", methods=["POST"])
# def final():
#     call_sid = request.form.get("CallSid")
#     response = VoiceResponse()

#     # Wait for background processing
#     for _ in range(6):
#         if processing_result["done"]:
#             break
#         time.sleep(0.5)

#     intent = processing_result["intent"] or "unknown"
#     print(f"✅ FINAL INTENT USED: {intent}")

#     # Reset processing state
#     processing_result["intent"] = None
#     processing_result["done"] = False

#     # Handle unknown intent with loop
#     if intent == "unknown":
#         attempt_counts[call_sid] = attempt_counts.get(call_sid, 0) + 1
#         if attempt_counts[call_sid] < MAX_ATTEMPTS:
#             print(f"🔁 Asking to repeat (Attempt {attempt_counts[call_sid]})")
#             response.redirect("/voice", method="POST")
#             return Response(str(response), mimetype="application/xml")
#         else:
#             print("❌ Max attempts reached.")
#             response.say("I still don't understand. I will connect to you with the doctor.", language="en-US")
#             attempt_counts.pop(call_sid, None)  # cleanup
#             return Response(str(response), mimetype="application/xml")

#     # Valid intent responses
#     attempt_counts.pop(call_sid, None)  # reset attempt count
#     if intent == "appointment":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/appointment.wav")
#     elif intent == "prescription":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/prescription.wav")
#     elif intent == "specialist":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/specialist.wav")
#     elif intent == "procedure":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/procedure.wav")

#     return Response(str(response), mimetype="application/xml")

# @app.route("/")
# def index():
#     return "🧠 Whisper Voice Assistant Running"

# if __name__ == "__main__":
#     app.run(debug=False, host="0.0.0.0", port=5001)


#### Version 1.0 VERSION RECOGNIZING INTENT, BUT NOT RESPONDING TO IT

# last_intent = None

# from flask import Flask, request, Response, jsonify
# from twilio.twiml.voice_response import VoiceResponse
# from dotenv import load_dotenv
# from openai import OpenAI
# import os, requests, threading, time
# from tempfile import NamedTemporaryFile
# from requests.auth import HTTPBasicAuth


# # 🔐 Load env
# load_dotenv()
# client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
# TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
# TWILIO_AUTH = os.getenv("TWILIO_AUTH_TOKEN")


# app = Flask(__name__)

# def extract_intent(transcript):
#     transcript = transcript.lower()
#     if any(word in transcript for word in ["objednat", "objednal", "objednání", "termín", "návštěva", "kontrola"]):
#         return "appointment"
#     elif any(word in transcript for word in ["recept", "lék", "předepsat"]):
#         return "prescription"
#     elif any(word in transcript for word in ["specialista", "odborník", "neurolog", "kardiolog"]):
#         return "specialist"
#     elif any(word in transcript for word in ["žádanka", "žádanku", "rtg", "rentgen", "ultrazvuk"]):
#         return "procedure"
#     else:
#         return "unknown"

# # 🎧 Entry point when someone calls
# @app.route("/voice", methods=["POST"])
# def voice():
#     print("📞 Incoming call")
#     response = VoiceResponse()
#     response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/poc-intro.wav")
#     response.record(
#         action="/after-recording",
#         method="POST",
#         maxLength=30,
#         timeout=2,
#         playBeep=True
#     )
#     return Response(str(response), mimetype="application/xml")

# # 🛠 Transcription logic
# def transcribe_audio(audio_url):
#     print("📡 Transcribing from:", audio_url)
#     for attempt in range(5):
#         try:
#             time.sleep(1)
#             r = requests.get(audio_url + ".mp3", auth=HTTPBasicAuth(TWILIO_SID, TWILIO_AUTH))
#             if r.status_code == 200 and len(r.content) > 1000:
#                 with NamedTemporaryFile(delete=False, suffix=".mp3") as temp_file:
#                     temp_file.write(r.content)
#                     mp3_path = temp_file.name
#                 with open(mp3_path, "rb") as audio_file:
#                     transcript = client.audio.transcriptions.create(
#                         model="whisper-1",
#                         file=audio_file,
#                         language="cs"
#                     )
#                 return transcript.text
#         except Exception as e:
#             print(f"⚠️ Transcription attempt {attempt+1} failed:", e)
#     return None

# @app.route("/after-recording", methods=["POST"])
# def after_recording():
#     recording_url = request.form["RecordingUrl"]

#     # ✅ Play time killer message immediately
#     response = VoiceResponse()
#     response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/time-killer.wav")

#     # ✅ Launch transcription + intent analysis in background
#     threading.Thread(target=process_recording_and_respond, args=(recording_url,)).start()

#     # ✅ After 3 seconds, redirect to outro
#     response.pause(length=6)
#     response.redirect("/final", method="POST")

#     return Response(str(response), mimetype="application/xml")


# def process_recording_and_respond(recording_url):
#     global last_intent
#     try:
#         print("🎧 Processing in background:", recording_url)

#         transcript = transcribe_audio(recording_url)
#         print("📝 TRANSCRIPTION:", transcript or "[No transcript]")

#         if not transcript:
#             print("❌ No transcript returned")
#             return

#         # ✅ Reuse intent logic from the top
#         intent = extract_intent(transcript)
#         print("🔍 INTENT DETECTED:", intent)


#     except Exception as e:
#         print("❌ Error in background processing:", e)

# # 🎬 Final outro message after filler
# @app.route("/final", methods=["POST"])
# def final():
#     global last_intent
#     response = VoiceResponse()

#     for _ in range(6):
#         if last_intent and last_intent != "unknown":
#             break
#         time.sleep(1)

#     intent = last_intent or "unknown"
#     print(f"✅ FINAL INTENT USED: {intent}")
#     last_intent = None  # reset it

#     if intent == "appointment":
#         response.say("You're trying to make an appointment.", language="en-US")
#     elif intent == "prescription":
#         response.say("You're asking for a prescription.", language="en-US")
#     elif intent == "specialist":
#         response.say("You're trying to reach a specialist.", language="en-US")
#     elif intent == "procedure":
#         response.say("You're asking for a procedure request.", language="en-US")
#     else:
#         response.say("Sorry, I didn’t quite get that. Someone will follow up with you.", language="en-US")

#     return Response(str(response), mimetype="application/xml")

# # 🔍 Dev check
# @app.route("/")
# def index():
#     return "🧠 Whisper Voice Assistant Running"

# # 🚀 Run the Flask server
# if __name__ == "__main__":
#     app.run(debug=False, host="0.0.0.0", port=5001)



### VERSION 1.1 - Intent recognized and message served

# from flask import Flask, request, Response, jsonify
# from twilio.twiml.voice_response import VoiceResponse
# from dotenv import load_dotenv
# from openai import OpenAI
# import os, requests, threading, time
# from tempfile import NamedTemporaryFile
# from requests.auth import HTTPBasicAuth
# from googleapiclient.discovery import build
# from google.oauth2 import service_account
# import datetime

# # 🔐 Load env
# load_dotenv()
# client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
# TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
# TWILIO_AUTH = os.getenv("TWILIO_AUTH_TOKEN")

# app = Flask(__name__)

# # 🧠 Shared state for intent processing
# processing_result = {
#     "intent": None,
#     "done": False
# }

# def extract_intent(transcript):
#     transcript = transcript.lower()
#     if any(word in transcript for word in ["objednat", "objednal", "objednání", "termín", "návštěva", "kontrola"]):
#         return "appointment"
#     elif any(word in transcript for word in ["recept", "lék", "předepsat"]):
#         return "prescription"
#     elif any(word in transcript for word in ["specialista", "odborník", "neurolog", "kardiolog"]):
#         return "specialist"
#     elif any(word in transcript for word in ["žádanka", "žádanku", "rtg", "rentgen", "ultrazvuk"]):
#         return "procedure"
#     else:
#         return "unknown"

# @app.route("/voice", methods=["POST"])
# def voice():
#     print("📞 Incoming call")
#     response = VoiceResponse()
#     response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/poc-intro.wav")
#     response.record(
#         action="/after-recording",
#         method="POST",
#         maxLength=30,
#         timeout=2,
#         playBeep=True
#     )
#     return Response(str(response), mimetype="application/xml")

# def transcribe_audio(audio_url):
#     print("📡 Transcribing from:", audio_url)
#     for attempt in range(5):
#         try:
#             time.sleep(1)
#             r = requests.get(audio_url + ".mp3", auth=HTTPBasicAuth(TWILIO_SID, TWILIO_AUTH))
#             if r.status_code == 200 and len(r.content) > 1000:
#                 with NamedTemporaryFile(delete=False, suffix=".mp3") as temp_file:
#                     temp_file.write(r.content)
#                     mp3_path = temp_file.name
#                 with open(mp3_path, "rb") as audio_file:
#                     transcript = client.audio.transcriptions.create(
#                         model="whisper-1",
#                         file=audio_file,
#                         language="cs"
#                     )
#                 return transcript.text
#         except Exception as e:
#             print(f"⚠️ Transcription attempt {attempt+1} failed:", e)
#     return None

# @app.route("/after-recording", methods=["POST"])
# def after_recording():
#     recording_url = request.form["RecordingUrl"]

#     # Reset the result state before every new call
#     processing_result["intent"] = None
#     processing_result["done"] = False

#     response = VoiceResponse()
#     response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/time-killer.wav")

#     # Fire background thread
#     threading.Thread(target=process_recording_and_respond, args=(recording_url,)).start()

#     response.pause(length=6)
#     response.redirect("/final", method="POST")
#     return Response(str(response), mimetype="application/xml")

# def process_recording_and_respond(recording_url):
#     try:
#         print("🎧 Processing in background:", recording_url)
#         transcript = transcribe_audio(recording_url)
#         print("📝 TRANSCRIPTION:", transcript or "[No transcript]")

#         if not transcript:
#             print("❌ No transcript returned")
#             return

#         intent = extract_intent(transcript)
#         print("🔍 INTENT DETECTED:", intent)

#         processing_result["intent"] = intent
#         processing_result["done"] = True

#     except Exception as e:
#         print("❌ Error in background processing:", e)
#         processing_result["intent"] = "unknown"
#         processing_result["done"] = True

# @app.route("/final", methods=["POST"])
# def final():
#     response = VoiceResponse()

#     # Wait for the background thread to finish
#     # for _ in range(2):
#     #     if processing_result["done"]:
#     #         break
#     #     time.sleep(0.5)

#     intent = processing_result["intent"] or "unknown"
#     print(f"✅ FINAL INTENT USED: {intent}")

#     # Reset the state for the next call
#     processing_result["intent"] = None
#     processing_result["done"] = False

#     # Respond based on the intent
#     if intent == "appointment":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/appointment.wav")
#     elif intent == "prescription":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/prescription.wav")
#     elif intent == "specialist":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/specialist.wav")
#     elif intent == "procedure":
#         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/procedure.wav")
#     else:
#         response.say("Sorry, I didn’t quite get that. Someone will follow up with you.", language="en-US")

#     return Response(str(response), mimetype="application/xml")

# @app.route("/")
# def index():
#     return "🧠 Whisper Voice Assistant Running"

# if __name__ == "__main__":
#     app.run(debug=False, host="0.0.0.0", port=5001)


## VERSION 1.2 - GOOGLE SHEET INTEGRATION FOR TRANSCRIPTION

# from flask import Flask, request, Response
# from twilio.twiml.voice_response import VoiceResponse
# from dotenv import load_dotenv
# from openai import OpenAI
# import os, requests, threading, time
# from tempfile import NamedTemporaryFile
# from requests.auth import HTTPBasicAuth
# from googleapiclient.discovery import build
# from google.oauth2 import service_account
# import datetime

# # 🧠 Shared result state
# processing_result = {
#     "intent": None,
#     "done": False
# }

# # 🔐 Load environment
# load_dotenv()
# client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
# TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
# TWILIO_AUTH = os.getenv("TWILIO_AUTH_TOKEN")

# app = Flask(__name__)

# # 📋 Google Sheets config
# SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
# SERVICE_ACCOUNT_FILE = 'credentials.json'
# SPREADSHEET_ID = '1muaBtTvOFoZYLWAo5KRB7ulyRz90WLdECw-I1uIjB1U'
# RANGE_NAME = 'Sheet1!A:D'

# def log_to_sheet(phone_number, transcript, intent):
#     creds = service_account.Credentials.from_service_account_file(
#         SERVICE_ACCOUNT_FILE, scopes=SCOPES)
#     service = build('sheets', 'v4', credentials=creds)

#     now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
#     values = [[now, phone_number, transcript, intent]]
#     body = {'values': values}

#     service.spreadsheets().values().append(
#         spreadsheetId=SPREADSHEET_ID,
#         range=RANGE_NAME,
#         valueInputOption="RAW",
#         insertDataOption="INSERT_ROWS",
#         body=body
#     ).execute()

# def extract_intent(transcript):
#     transcript = transcript.lower()
#     if any(word in transcript for word in ["objednat", "objednal", "objednání", "termín", "návštěva", "kontrola"]):
#         return "appointment"
#     elif any(word in transcript for word in ["recept", "lék", "předepsat"]):
#         return "prescription"
#     elif any(word in transcript for word in ["specialista", "odborník", "neurolog", "kardiolog"]):
#         return "specialist"
#     elif any(word in transcript for word in ["žádanka", "žádanku", "rtg", "rentgen", "ultrazvuk"]):
#         return "procedure"
#     else:
#         return "unknown"

# def transcribe_audio(audio_url):
#     print("📡 Transcribing from:", audio_url)
#     for attempt in range(5):
#         try:
#             time.sleep(1)
#             r = requests.get(audio_url + ".mp3", auth=HTTPBasicAuth(TWILIO_SID, TWILIO_AUTH))
#             if r.status_code == 200 and len(r.content) > 1000:
#                 with NamedTemporaryFile(delete=False, suffix=".mp3") as temp_file:
#                     temp_file.write(r.content)
#                     mp3_path = temp_file.name
#                 with open(mp3_path, "rb") as audio_file:
#                     transcript = client.audio.transcriptions.create(
#                         model="whisper-1",
#                         file=audio_file,
#                         language="cs"
#                     )
#                 return transcript.text
#         except Exception as e:
#             print(f"⚠️ Transcription attempt {attempt + 1} failed:", e)
#     return None


# ### UNLOOPED FUNCTION
# # @app.route("/voice", methods=["POST"])
# # def voice():
# #     print("📞 Incoming call")
# #     response = VoiceResponse()
# #     response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/poc-intro.wav")
# #     response.record(
# #         action="/after-recording",
# #         method="POST",
# #         maxLength=30,
# #         timeout=2,
# #         playBeep=True
# #     )
# #     return Response(str(response), mimetype="application/xml")


# # @app.route("/after-recording", methods=["POST"])
# # def after_recording():
# #     recording_url = request.form["RecordingUrl"]
# #     phone_number = request.form.get("From", "unknown")

# #     # Reset state before processing
# #     processing_result["intent"] = None
# #     processing_result["done"] = False

# #     # Immediate filler playback
# #     response = VoiceResponse()
# #     response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/time-killer.wav")
# #     if attempt_counts.get(call_sid, 0) == 0:
# #         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/time-killer.wav")

# #     # Background thread
# #     threading.Thread(target=process_recording_and_respond, args=(recording_url, phone_number)).start()

# #     response.pause(length=6)
# #     response.redirect("/final", method="POST")
# #     return Response(str(response), mimetype="application/xml")


# ### UNLOOPED VERSION

# # @app.route("/final", methods=["POST"])
# # def final():
# #     response = VoiceResponse()

# #     # Wait for intent to finish
# #     for _ in range(6):  # max 3 seconds
# #         if processing_result["done"]:
# #             break
# #         time.sleep(0.5)

# #     intent = processing_result["intent"] or "unknown"
# #     print(f"✅ FINAL INTENT USED: {intent}")

# #     # Reset state
# #     processing_result["intent"] = None
# #     processing_result["done"] = False

# #     # Intent-based playback
# #     if intent == "appointment":
# #         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/appointment.wav")
# #     elif intent == "prescription":
# #         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/prescription.wav")
# #     elif intent == "specialist":
# #         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/specialist.wav")
# #     elif intent == "procedure":
# #         response.play("https://terminally-workable-stag.ngrok-free.app/static/audio/procedure.wav")
# #     else:
# #         response.say("Sorry, I didn’t quite get that. Someone will follow up with you.", language="en-US")

# #     return Response(str(response), mimetype="application/xml")

# @app.route("/")
# def index():
#     return "🧠 Whisper Voice Assistant Running"

# if __name__ == "__main__":
#     app.run(debug=False, host="0.0.0.0", port=5001)
