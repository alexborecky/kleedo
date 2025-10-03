"""
Flow Manager Module
Handles appointment booking flow for any business type using configuration files.
"""

import yaml
import os
from typing import Dict, List, Optional, Tuple
from datetime import datetime
import re

class FlowManager:
    """Manages appointment booking flow for different business types."""
    
    def __init__(self, business_id: str):
        self.business_id = business_id
        self.flows_config = self._load_flows_config()
        self.texts_config = self._load_texts_config()
        self.business_type = self._get_business_type()
        
    def _load_flows_config(self) -> Dict:
        """Load business flows configuration."""
        try:
            config_path = "config/business_flows.yml"
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    return yaml.safe_load(f)
            return {}
        except Exception as e:
            print(f"❌ Error loading flows config: {e}")
            return {}
    
    def _load_texts_config(self) -> Dict:
        """Load business texts configuration."""
        try:
            config_path = "config/business_texts.yml"
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    return yaml.safe_load(f)
            return {}
        except Exception as e:
            print(f"❌ Error loading texts config: {e}")
            return {}
    
    def _get_business_type(self) -> str:
        """Get business type from business ID."""
        # Map business ID to business type
        business_type_mapping = {
            "slot_types": "dental",
            "dentist": "dental",
            # Add more mappings as needed
        }
        return business_type_mapping.get(self.business_id, "dental")
    
    def detect_language(self, message: str) -> str:
        """Detect language based on message content."""
        message_lower = message.lower()
        
        # Get language detection keywords for this business
        business_config = self.texts_config.get("business_texts", {}).get(self.business_type, {})
        cs_keywords = business_config.get("language_detection", {}).get("cs_keywords", [])
        en_keywords = business_config.get("language_detection", {}).get("en_keywords", [])
        
        # Count matches for each language
        cs_matches = sum(1 for keyword in cs_keywords if keyword.lower() in message_lower)
        en_matches = sum(1 for keyword in en_keywords if keyword.lower() in message_lower)
        
        # Return detected language (default to Czech for dental)
        if cs_matches > en_matches:
            return "cs-CZ"
        elif en_matches > cs_matches:
            return "en-US"
        else:
            return "cs-CZ"  # Default for dental business
    
    def detect_appointment_type(self, message: str, lang: str) -> Optional[str]:
        """Detect appointment type from message using keyword matching."""
        message_lower = message.lower()
        
        # Normalize language code
        lang_normalized = "cs" if lang.startswith("cs") else "en"
        
        # Get appointment types for this business
        business_flows = self.flows_config.get("business_flows", {}).get(self.business_type, {})
        appointment_types = business_flows.get("appointment_types", [])
        
        for appt_type in appointment_types:
            # Check keywords in the detected language
            keywords = appt_type.get(f"keywords_{lang_normalized}", [])
            for keyword in keywords:
                if keyword.lower() in message_lower:
                    return appt_type["key"]
        
        return None
    
    def get_appointment_type_list(self, lang: str) -> Tuple[str, List[Dict]]:
        """Get formatted appointment type list for display."""
        business_flows = self.flows_config.get("business_flows", {}).get(self.business_type, {})
        appointment_types = business_flows.get("appointment_types", [])
        
        # Normalize language code
        lang_normalized = "cs" if lang.startswith("cs") else "en"
        
        # Get text templates
        business_texts = self.texts_config.get("business_texts", {}).get(self.business_type, {})
        responses = business_texts.get("responses", {}).get(lang_normalized, {})
        
        header = responses.get("appointment_type_list_header", "Available appointment types:")
        
        # Format appointment types
        formatted_types = []
        for i, appt_type in enumerate(appointment_types, 1):
            display_name = appt_type.get(f"display_name_{lang_normalized}", appt_type["key"])
            formatted_types.append({
                "number": i,
                "key": appt_type["key"],
                "display_name": display_name
            })
        
        return header, formatted_types
    
    def format_appointment_type_list(self, lang: str) -> str:
        """Format appointment type list as numbered text."""
        header, types = self.get_appointment_type_list(lang)
        
        # Normalize language code
        lang_normalized = "cs" if lang.startswith("cs") else "en"
        
        business_texts = self.texts_config.get("business_texts", {}).get(self.business_type, {})
        responses = business_texts.get("responses", {}).get(lang_normalized, {})
        item_template = responses.get("appointment_type_list_item", "{number}. {type_name}")
        
        lines = [header]
        for appt_type in types:
            line = item_template.format(
                number=appt_type["number"],
                type_name=appt_type["display_name"]
            )
            lines.append(line)
        
        return "\n".join(lines)
    
    def get_text(self, key: str, lang: str, **kwargs) -> str:
        """Get text response with optional formatting."""
        # Normalize language code
        lang_normalized = "cs" if lang.startswith("cs") else "en"
        
        business_texts = self.texts_config.get("business_texts", {}).get(self.business_type, {})
        responses = business_texts.get("responses", {}).get(lang_normalized, {})
        
        text = responses.get(key, f"[Missing text: {key}]")
        
        # Format with kwargs if provided
        if kwargs:
            try:
                text = text.format(**kwargs)
            except KeyError as e:
                print(f"⚠️ Missing format key {e} for text: {key}")
        
        return text
    
    def process_appointment_type_selection(self, selection: str, lang: str) -> Optional[str]:
        """Process user's appointment type selection."""
        # Try to parse as number
        try:
            number = int(selection.strip())
            _, types = self.get_appointment_type_list(lang)
            if 1 <= number <= len(types):
                return types[number - 1]["key"]
        except ValueError:
            pass
        
        # Try to match by display name
        _, types = self.get_appointment_type_list(lang)
        selection_lower = selection.lower()
        
        for appt_type in types:
            if selection_lower in appt_type["display_name"].lower():
                return appt_type["key"]
        
        return None
    
    def should_ask_appointment_type(self, message: str, lang: str) -> bool:
        """Determine if we should ask for appointment type."""
        # Check if appointment type is already detected
        detected_type = self.detect_appointment_type(message, lang)
        
        # If no type detected, we should ask
        if not detected_type:
            return True
        
        # If type is detected, we can proceed directly to slots
        return False
    
    def get_next_step(self, current_step: str, user_input: str = None, lang: str = "cs") -> str:
        """Get the next step in the flow based on current step and user input."""
        business_flows = self.flows_config.get("business_flows", {}).get(self.business_type, {})
        flow_steps = business_flows.get("flow_steps", [])
        
        # Find current step
        current_step_config = None
        for step in flow_steps:
            if step["step"] == current_step:
                current_step_config = step
                break
        
        if not current_step_config:
            return "end"
        
        # Determine next step based on step type and user input
        step_type = current_step_config.get("type")
        
        if step_type == "detect_or_ask":
            if user_input and self.detect_appointment_type(user_input, lang):
                return current_step_config.get("if_detected", "offer_slots")
            else:
                return current_step_config.get("if_not_detected", "ask_appointment_type")
        
        # Default to next step
        return current_step_config.get("next", "end")
