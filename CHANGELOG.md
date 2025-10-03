# Changelog

All notable changes to the Medik IVR system will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.4.0] - 2025-08-26

### Added
- **WhatsApp Integration** - Complete omnichannel appointment booking system
  - **WhatsApp webhook** at `/webhook/whatsapp` for receiving messages from Twilio
  - **Same business logic** as voice calls - booking, cancellation, rescheduling
  - **Multi-language support** - Czech and English with auto-detection
  - **Persistent chat sessions** - maintains conversation state across messages
  - **Rich text responses** - formatted slot listings and appointment confirmations
  - **SMS integration** - sends confirmation SMS when appointments are booked
  - **Toggleable feature** - controlled via `ENABLE_WHATSAPP` environment variable
- **WhatsApp state management** - separate from voice call state
  - **Session tracking** - unique session IDs for each WhatsApp conversation
  - **Language detection** - automatic Czech/English detection from message content
  - **Appointment type detection** - recognizes service requests from text
  - **Cancellation flow** - handles cancel/reschedule requests via WhatsApp
  - **Slot selection** - processes time/date selections from text messages
- **Environment variables** for WhatsApp configuration
  - `ENABLE_WHATSAPP` - toggle WhatsApp functionality on/off
  - `WHATSAPP_FROM_NUMBER` - your Twilio WhatsApp number
  - `WHATSAPP_WEBHOOK_SECRET` - webhook security (optional)

### Changed
- **Enhanced test endpoint** - now shows WhatsApp configuration status
- **State management** - added comprehensive WhatsApp state cleanup functions
- **Logging** - added WhatsApp-specific debug logging throughout the system

### Technical
- Added `whatsapp_webhook()` route for Twilio WhatsApp message handling
- Added `process_whatsapp_message()` for message processing and routing
- Added `handle_whatsapp_cancellation()` for WhatsApp cancellation requests
- Added `offer_whatsapp_slots()` for slot offering via WhatsApp
- Added `handle_whatsapp_slot_selection()` for appointment booking via WhatsApp
- Added `cleanup_whatsapp_state()` for proper session cleanup
- Added comprehensive WhatsApp state variables for session management
- Integrated with existing business logic (slot consolidation, appointment types, etc.)

## [1.3.0] - 2025-08-26

### Added
- **Appointment cancellation and rescheduling system**
  - **Intent detection** for cancel/reschedule keywords in Czech and English
  - **Phone number matching** to find user's appointments automatically
  - **Smart appointment parsing** from speech (day, time, date recognition)
  - **Multiple appointment handling** - lists appointments when user has more than one
  - **Cancel vs reschedule choice** - always offers rescheduling option to keep business
  - **Reschedule flow integration** - reuses existing "More Time Slots" logic
  - **Appointment deletion** from Google Calendar with proper error handling
- **New cancellation routes**: `/cancel_choice`, `/select_appointment`
- **Enhanced state management** for cancellation flow
- **Phone number extraction** from Twilio call data

### Changed
- **Main flow enhancement** - `/handle` route now detects cancellation intent first
- **State cleanup** - added cancellation state variables to cleanup function
- **Google Calendar adapter** - added `delete_event()` method for appointment deletion
- **Google Calendar adapter** - added `get_events()` method for retrieving existing appointments

### Technical
- Added `detect_cancel_intent()` function with comprehensive keyword detection
- Added `parse_appointment_from_speech()` for smart appointment matching
- Added `find_appointments_by_phone()` for phone number-based appointment lookup
- Added `handle_cancellation_request()` for initial cancellation flow
- Added `offer_cancel_or_reschedule()` for user choice presentation
- Added `list_appointments_for_choice()` for multiple appointment scenarios
- Added `cancel_appointment()` for actual appointment deletion
- Added `start_reschedule_flow()` for rescheduling integration
- Added `extract_mentioned_time()` for time extraction from speech
- Added `/confirm_wrong_time` route for handling incorrect time mentions
- Fixed diacritics handling in cancellation keywords (normalized to ASCII)
- Fixed Czech language prompts (removed English "cancel" word)
- Fixed transcription issues with "přebookovat" → "přebukovat" by using "změnit" instead
- Fixed KeyError: 35 in Czech time formatting by adding missing numbers (25-59) to CZECH_NUMBERS
- Fixed weekend filtering logic - now offers nearest available slots when preferred weekdays have no slots
- Fixed reschedule confirmation message - now correctly says "změnit" instead of "zrušit" when user wants to reschedule
- Fixed "nejbližší termíny" detection - added missing patterns for alternative choice flow
- **CRITICAL FIX**: Fixed appointment matching logic - now correctly matches by both day AND time when user mentions specific day/time (e.g., "úterý v 9 ráno")
- **FIXED**: Day matching now works with both diacritics and normalized text (e.g., "úterý" and "utery" both work)
- **FIXED**: Cancel choice detection now works with both diacritics and normalized text (e.g., "zrušit" and "zrusit" both work)
- **SAFETY NET**: When user says "no" to appointment confirmation, system now lists all appointments for selection instead of ending call
- **IMPROVED**: When user says "ne" or "nechci" to cancel/change choice, system lists all appointments instead of proceeding with cancellation
- **PRIORITY FIX**: Appointment matching now prioritizes day-only matches (most common scenario) over perfect day+time matches
- **UX IMPROVEMENT**: Multiple appointment listing now uses clear Czech ordinal format ("první termín", "druhý termín") instead of confusing numbered format
- **ENHANCED**: Appointment selection now understands both numbers and Czech ordinal words ("první", "druhý", "třetí", etc.)
- **FIXED**: Czech time formatting now properly handles minutes (e.g., "13:05" says "v třináct pět" instead of confusing "13.5")
- **IMPROVED**: Day preference flow simplified - no longer limited to 3 days, supports "any day" option
- **FIXED**: Czech time formatting for 30 minutes now says "třicet" instead of confusing "půl"
- **ENHANCED**: Added comprehensive debug logging for time extraction and appointment matching
- **IMPROVED**: Cancellation prompts now ask for "první/druhý termín" instead of confusing "číslo rezervace"
- Enhanced time extraction to handle Czech AM/PM patterns ("ráno", "odpoledne")
- Added comprehensive debug logging for cancellation flow troubleshooting

## [1.2.0] - 2025-08-26

### Added
- **"More Time Slots" feature** - Alternative slot offering when initial slots don't work
- **Two-path alternative flow**: More slots OR day preferences
- **Explicit "no" detection** instead of automatic alternative detection
- **Weekend validation** in day preferences with appropriate warnings
- **3-attempt limit** with forced preference choice after max attempts
- **Intent-based navigation** allowing users to change their choice anytime
- **Nearest slot finding** when preferred days have no availability
- **Enhanced choice prompts** with numbered options (1/2) for clarity
- **New routes**: `/alternative_choice`, `/day_preferences`, `/no_preferred_slots`
- **State management** for alternative mode, day preferences, and attempt tracking

### Changed
- **Initial offer prompt** changed from "I can offer" to "Would any of the following times work for you?"
- **Alternative choice prompt** now uses numbered options: "1. More slots, 2. Own preferences"
- **Day preference parsing** now returns both weekdays and weekends separately
- **Weekend handling** warns about closed weekends but continues with weekdays
- **Slot offering consistency** - all slot offers now use the same prompt format
- **Attempt tracking** with graceful degradation after 3 attempts

### Fixed
- **State cleanup** for all new alternative flow variables
- **Weekend validation** prevents all-weekend selections
- **Choice detection** improved with number-based patterns (1/2, one/two)
- **Error handling** for edge cases in day preference parsing
- **Consistent user experience** across all slot offering scenarios
- **Plural day parsing** - now handles Czech plural forms like "úterky", "čtvrtky", "pátky"

## [1.1.0] - 2025-08-25

### Added
- **Smart slot consolidation** - LEGO-style appointment gluing to existing appointments
  - Analyzes existing appointments to avoid creating gaps
  - Scores slots based on how well they "glue" to existing appointments
  - Prefers cohesive time blocks over scattered slots
  - Configurable via `CONSOLIDATE_SLOTS=true` and `MAX_GAP_HOURS=1.0`
- **Enhanced time parsing** for both Czech and English
  - Support for standalone numbers (e.g., "15" instead of just "patnáct")
  - AM/PM parsing with periods (e.g., "4 p.m.", "4 p. m.")
  - "O'clock" pattern support (e.g., "4 o'clock")
  - Extended Czech number words (13-24)
- **Day-only selection logic**
  - Auto-selects single slot when user says just the day (e.g., "Thursday")
  - Asks for clarification when multiple slots exist on same day
  - Works for both Czech and English weekdays
- **Time-only selection** when all slots are on same day
  - Auto-selects time when user says just the time (e.g., "9" or "nine")
  - Handles various time formats and number words
- **Environment variable debugging**
  - Detailed logging of `.env` file loading
  - Shows which environment variables are being read
  - Helps diagnose configuration issues

### Fixed
- **YAML indentation** in `messages.yml` - fixed 6-space indentation that broke SMS templates
- **Czech number words** - added missing numbers 13-24 to `_DEF_NUM_WORDS_CS`
- **SMS template loading** - improved error handling and debugging
- **Messaging toggle** - fixed environment variable reading for `ENABLE_MESSAGING`
- **Slot consolidation** - temporarily disabled problematic logic, then implemented proper solution

### Changed
- **Slot offering** - increased from 3 to 5 slots, then reverted to 3 for better UX
- **Debug logging** - enhanced throughout the application for better troubleshooting
- **Consolidation logic** - completely rewritten to use existing appointments instead of just offered slots

### Technical
- Added `get_busy_intervals()` method to Google adapter
- Enhanced `consolidate_slots()` function with scoring system
- Improved `parse_time_from_speech()` with better number parsing
- Added comprehensive environment variable debugging

## [1.0.0] - 2025-08-XX

### Initial Release
- **Core appointment booking system**
  - Google Calendar integration
  - Real-time slot availability checking
  - Working hours and duration-based slot calculation
- **Multi-language support**
  - Czech (cs-CZ) and English (en-US) language detection
  - Automatic language switching based on first utterance
  - Natural language time formatting for both languages
- **Voice interface**
  - Twilio voice call handling
  - OpenAI Whisper speech-to-text transcription
  - Google Cloud Text-to-Speech for natural voice responses
- **SMS confirmation**
  - Toggleable SMS messaging via environment variables
  - Customizable SMS templates in YAML format
  - Compact date/time formatting for SMS
- **Appointment types**
  - Dental hygiene, prevention checkup, filling, root canal, extraction
  - Configurable durations and turnover times
  - Intent detection from spoken text
- **Configuration system**
  - Environment variable-based configuration
  - YAML-based slot types and SMS templates
  - OAuth flow for Google Calendar access
