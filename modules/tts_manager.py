"""
TTS Manager for Whisper IVR System

This module manages Text-to-Speech functionality including Google TTS,
with future support for ElevenLabs and Amazon Polly.
"""

import os
import hashlib
import requests
from typing import Optional, Dict, Any
from google.cloud import texttospeech
import tempfile
import base64

class TTSManager:
    """Manages Text-to-Speech functionality."""
    
    def __init__(self):
        self.tts_provider = os.getenv("TTS_PROVIDER", "google").lower()
        self.google_credentials_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
        self.cache_dir = "static/tts_cache"
        self._ensure_cache_dir()
        
        # TTS configuration
        self.selected_voice = None
        self.speaking_rate = 0.9
        self.pitch = 0.0
        
        # Initialize Google TTS client if credentials are available
        self.google_client = None
        if self.google_credentials_path and os.path.exists(self.google_credentials_path):
            try:
                self.google_client = texttospeech.TextToSpeechClient()
                print("✅ Google TTS client initialized")
            except Exception as e:
                print(f"❌ Error initializing Google TTS: {e}")
        else:
            print("⚠️ Google TTS credentials not found, will use fallback")
    
    def _ensure_cache_dir(self):
        """Ensure TTS cache directory exists."""
        if not os.path.exists(self.cache_dir):
            os.makedirs(self.cache_dir)
    
    def get_tts_audio(self, text: str, lang: str = "cs-CZ", voice_name: str = None) -> Optional[str]:
        """Get TTS audio for the given text."""
        try:
            if self.tts_provider == "google":
                return self._get_google_tts(text, lang, voice_name)
            elif self.tts_provider == "elevenlabs":
                return self._get_elevenlabs_tts(text, lang, voice_name)
            elif self.tts_provider == "amazon":
                return self._get_amazon_tts(text, lang, voice_name)
            else:
                print(f"⚠️ Unknown TTS provider: {self.tts_provider}")
                return None
        except Exception as e:
            print(f"❌ Error getting TTS audio: {e}")
            return None
    
    def _get_google_tts(self, text: str, lang: str = "cs-CZ", voice_name: str = None) -> Optional[str]:
        """Get Google TTS audio."""
        if not self.google_client:
            print("❌ Google TTS client not available")
            return None
        
        try:
            # Generate cache key
            cache_key = hashlib.sha1(f"{text}_{lang}_{voice_name}".encode()).hexdigest()
            cache_file = os.path.join(self.cache_dir, f"{cache_key}.mp3")
            
            # Check if cached
            if os.path.exists(cache_file):
                print(f"✅ Using cached TTS: {cache_file}")
                return cache_file
            
            # Configure voice
            if lang.startswith("cs"):
                voice = texttospeech.VoiceSelectionParams(
                    language_code="cs-CZ",
                    name=voice_name or "cs-CZ-Wavenet-A",
                    ssml_gender=texttospeech.SsmlVoiceGender.FEMALE
                )
            else:
                voice = texttospeech.VoiceSelectionParams(
                    language_code="en-US",
                    name=voice_name or "en-US-Wavenet-F",
                    ssml_gender=texttospeech.SsmlVoiceGender.FEMALE
                )
            
            # Configure audio
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3,
                speaking_rate=0.9,
                pitch=0.0
            )
            
            # Create synthesis input
            synthesis_input = texttospeech.SynthesisInput(text=text)
            
            # Perform TTS
            response = self.google_client.synthesize_speech(
                input=synthesis_input,
                voice=voice,
                audio_config=audio_config
            )
            
            # Save to cache
            with open(cache_file, "wb") as out:
                out.write(response.audio_content)
            
            print(f"✅ Generated Google TTS: {cache_file}")
            return cache_file
            
        except Exception as e:
            print(f"❌ Error in Google TTS: {e}")
            return None
    
    def _get_elevenlabs_tts(self, text: str, lang: str = "cs-CZ", voice_name: str = None) -> Optional[str]:
        """Get ElevenLabs TTS audio (placeholder for future implementation)."""
        print("🚧 ElevenLabs TTS not implemented yet")
        return None
    
    def _get_amazon_tts(self, text: str, lang: str = "cs-CZ", voice_name: str = None) -> Optional[str]:
        """Get Amazon Polly TTS audio (placeholder for future implementation)."""
        print("🚧 Amazon Polly TTS not implemented yet")
        return None
    
    def get_available_voices(self, lang: str = "cs-CZ") -> list:
        """Get available voices for the specified language."""
        if not self.google_client:
            return []
        
        try:
            voices = self.google_client.list_voices()
            available_voices = []
            
            for voice in voices.voices:
                if lang.startswith("cs") and voice.language_codes[0].startswith("cs"):
                    available_voices.append({
                        "name": voice.name,
                        "language_code": voice.language_codes[0],
                        "ssml_gender": voice.ssml_gender.name
                    })
                elif lang.startswith("en") and voice.language_codes[0].startswith("en"):
                    available_voices.append({
                        "name": voice.name,
                        "language_code": voice.language_codes[0],
                        "ssml_gender": voice.ssml_gender.name
                    })
            
            return available_voices
        except Exception as e:
            print(f"❌ Error getting available voices: {e}")
            return []
    
    def set_tts_provider(self, provider: str):
        """Set the TTS provider."""
        valid_providers = ["google", "elevenlabs", "amazon"]
        if provider.lower() in valid_providers:
            self.tts_provider = provider.lower()
            print(f"✅ TTS provider set to: {self.tts_provider}")
        else:
            print(f"❌ Invalid TTS provider: {provider}. Valid options: {valid_providers}")
    
    def set_voice(self, voice_name: str):
        """Set the selected voice."""
        self.selected_voice = voice_name
        print(f"✅ Voice set to: {voice_name}")
    
    def set_speaking_rate(self, rate: float):
        """Set the speaking rate."""
        if 0.5 <= rate <= 2.0:
            self.speaking_rate = rate
            print(f"✅ Speaking rate set to: {rate}")
        else:
            print(f"❌ Invalid speaking rate: {rate}. Must be between 0.5 and 2.0")
    
    def set_pitch(self, pitch: float):
        """Set the pitch."""
        if -20.0 <= pitch <= 20.0:
            self.pitch = pitch
            print(f"✅ Pitch set to: {pitch}")
        else:
            print(f"❌ Invalid pitch: {pitch}. Must be between -20.0 and 20.0")

# Global instance
tts_manager = TTSManager()
