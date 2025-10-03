"""
Script Manager for Whisper IVR System

This module manages all AI responses and voice prompts from a centralized location.
"""

import yaml
import os
from typing import Dict, Any, Optional

class ScriptManager:
    """Manages all system scripts and responses."""
    
    def __init__(self):
        self.scripts = {}
        self.load_scripts()
    
    def load_scripts(self):
        """Load scripts from the centralized YAML file."""
        try:
            script_path = "scripts.yml"
            if os.path.exists(script_path):
                with open(script_path, 'r', encoding='utf-8') as f:
                    data = yaml.safe_load(f)
                    # Extract scripts from the 'scripts' key
                    self.scripts = data.get('scripts', {})
                print(f"✅ Loaded scripts from {script_path}")
            else:
                print(f"⚠️ Script file {script_path} not found, using defaults")
                self.scripts = self._get_default_scripts()
        except Exception as e:
            print(f"❌ Error loading scripts: {e}")
            self.scripts = self._get_default_scripts()
    
    def get_script(self, category: str, key: str, lang: str = "cs") -> str:
        """Get a script by category, key, and language."""
        try:
            if category in self.scripts and key in self.scripts[category]:
                script_data = self.scripts[category][key]
                if lang in script_data:
                    return script_data[lang]
                elif "cs" in script_data:  # Fallback to Czech
                    return script_data["cs"]
                else:
                    return f"Script not found: {category}.{key}"
            else:
                return f"Script category/key not found: {category}.{key}"
        except Exception as e:
            print(f"❌ Error getting script {category}.{key}: {e}")
            return f"Error: {e}"
    
    def get_script_with_format(self, category: str, key: str, lang: str = "cs", **kwargs) -> str:
        """Get a script and format it with provided parameters."""
        script = self.get_script(category, key, lang)
        try:
            return script.format(**kwargs)
        except Exception as e:
            print(f"❌ Error formatting script {category}.{key}: {e}")
            return script
    
    def _get_default_scripts(self) -> Dict[str, Any]:
        """Get default scripts if YAML file is not available."""
        return {
            "voice_calls": {
                "welcome": {
                    "cs": "Dobrý den! Vítejte v naší ordinaci. Jak vám mohu pomoci?",
                    "en": "Hello! Welcome to our clinic. How can I help you?"
                },
                "appointment_instruction": {
                    "cs": "Pro objednání řekněte 'objednat' nebo 'appointment'.",
                    "en": "To make an appointment, say 'appointment' or 'book'."
                }
            },
            "whatsapp": {
                "appointment_request": {
                    "cs": "Dobrý den! Rozumím, že se chcete objednat. Jaký typ vyšetření potřebujete?",
                    "en": "Hello! I understand you want to make an appointment. What type of examination do you need?"
                }
            }
        }
    
    def reload_scripts(self):
        """Reload scripts from file (useful for development)."""
        self.load_scripts()
        print("🔄 Scripts reloaded")

# Global instance
script_manager = ScriptManager()
