"""
Business Configuration Manager for Whisper IVR system.

This module handles multi-business configurations and provides flexible
business type support for different service businesses.
"""

import yaml
import os
from typing import Dict, Any, Optional, List
from datetime import datetime, date
from .utils import debug_log

class BusinessConfigManager:
    """Manages business configurations for different business types."""
    
    def __init__(self):
        self.business_types = {}
        self.business_configs = {}
        self._load_business_types()
    
    def _load_business_types(self):
        """Load business type definitions from business_types.yml."""
        try:
            config_path = "config/business_types.yml"
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    data = yaml.safe_load(f)
                    self.business_types = data.get('business_types', {})
                    debug_log(f"Loaded {len(self.business_types)} business types", "🏢")
            else:
                debug_log("No business_types.yml found, using defaults", "⚠️")
        except Exception as e:
            debug_log(f"Error loading business types: {e}", "❌")
            self.business_types = {}
    
    def load_business_config(self, business_id: str) -> Dict[str, Any]:
        """Load configuration for a specific business."""
        if business_id in self.business_configs:
            return self.business_configs[business_id]
        
        try:
            config_path = f"config/{business_id}.yml"
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    config = yaml.safe_load(f)
                    
                    # Merge with business type defaults
                    merged_config = self._merge_with_business_type(config)
                    self.business_configs[business_id] = merged_config
                    
                    debug_log(f"Loaded config for business: {business_id}", "✅")
                    return merged_config
            else:
                debug_log(f"No config found for business: {business_id}, using defaults", "⚠️")
                return self._get_default_config(business_id)
        except Exception as e:
            debug_log(f"Error loading business config {business_id}: {e}", "❌")
            return self._get_default_config(business_id)
    
    def _merge_with_business_type(self, config: Dict[str, Any]) -> Dict[str, Any]:
        """Merge business config with business type defaults."""
        business_type = config.get('business_info', {}).get('business_type', 'dental')
        
        if business_type not in self.business_types:
            debug_log(f"Unknown business type: {business_type}, using dental defaults", "⚠️")
            business_type = 'dental'
        
        # Get business type defaults
        type_defaults = self.business_types.get(business_type, {})
        
        # Merge configurations
        merged = {
            'business_type': business_type,
            'business_info': config.get('business_info', {}),
            'working_hours': config.get('custom_settings', {}).get('working_hours', 
                                    type_defaults.get('default_working_hours', {})),
            'timezone': config.get('custom_settings', {}).get('timezone',
                           type_defaults.get('default_timezone', 'Europe/Prague')),
            'turnover_time': config.get('custom_settings', {}).get('turnover_time',
                               type_defaults.get('turnover_time', 20)),
            'service_types': {},
            'staff': config.get('staff', {}),
            'holidays': config.get('holidays', []),
            'business_rules': config.get('business_rules', {})
        }
        
        # Merge service types (custom overrides defaults)
        default_services = type_defaults.get('service_types', {})
        custom_services = config.get('custom_settings', {}).get('service_types', {})
        
        for service_key, service_config in default_services.items():
            merged['service_types'][service_key] = service_config.copy()
        
        # Override with custom settings
        for service_key, service_config in custom_services.items():
            if service_key in merged['service_types']:
                merged['service_types'][service_key].update(service_config)
            else:
                merged['service_types'][service_key] = service_config
        
        return merged
    
    def _get_default_config(self, business_id: str) -> Dict[str, Any]:
        """Get default configuration when no custom config exists."""
        return {
            'business_type': 'dental',
            'business_info': {'name': business_id, 'business_type': 'dental'},
            'working_hours': self.business_types.get('dental', {}).get('default_working_hours', {}),
            'timezone': 'Europe/Prague',
            'turnover_time': 20,
            'service_types': self.business_types.get('dental', {}).get('service_types', {}),
            'staff': {},
            'holidays': [],
            'business_rules': {}
        }
    
    def get_service_types(self, business_id: str) -> Dict[str, Any]:
        """Get available service types for a business."""
        config = self.load_business_config(business_id)
        return config.get('service_types', {})
    
    def get_service_duration(self, business_id: str, service_type: str) -> int:
        """Get duration for a specific service type."""
        config = self.load_business_config(business_id)
        service_types = config.get('service_types', {})
        
        if service_type in service_types:
            return service_types[service_type].get('duration', 30)
        
        # Return default duration for business type
        business_type = config.get('business_type', 'dental')
        return self.business_types.get(business_type, {}).get('default_duration', 30)
    
    def get_turnover_time(self, business_id: str) -> int:
        """Get turnover time for a business."""
        config = self.load_business_config(business_id)
        return config.get('turnover_time', 20)
    
    def get_working_hours(self, business_id: str) -> Dict[str, List[str]]:
        """Get working hours for a business."""
        config = self.load_business_config(business_id)
        return config.get('working_hours', {})
    
    def get_timezone(self, business_id: str) -> str:
        """Get timezone for a business."""
        config = self.load_business_config(business_id)
        return config.get('timezone', 'Europe/Prague')
    
    def get_business_rules(self, business_id: str) -> Dict[str, Any]:
        """Get business rules for a business."""
        config = self.load_business_config(business_id)
        return config.get('business_rules', {})
    
    def is_holiday(self, business_id: str, check_date: date) -> bool:
        """Check if a date is a holiday for a business."""
        config = self.load_business_config(business_id)
        holidays = config.get('holidays', [])
        
        date_str = check_date.strftime('%Y-%m-%d')
        return any(holiday['date'] == date_str for holiday in holidays)
    
    def get_available_staff(self, business_id: str, service_type: str, 
                           check_date: date) -> List[str]:
        """Get available staff for a service type on a specific date."""
        config = self.load_business_config(business_id)
        staff = config.get('staff', {})
        
        available_staff = []
        weekday_name = check_date.strftime('%A').lower()
        
        for staff_member in staff.get('stylists', []):
            if (service_type in staff_member.get('specialties', []) and
                weekday_name in staff_member.get('working_days', [])):
                available_staff.append(staff_member['name'])
        
        return available_staff
    
    def get_service_name(self, business_id: str, service_type: str, lang: str) -> str:
        """Get localized service name."""
        config = self.load_business_config(business_id)
        service_types = config.get('service_types', {})
        
        if service_type in service_types:
            service_config = service_types[service_type]
            if lang.startswith('cs'):
                return service_config.get('name_cs', service_type)
            else:
                return service_config.get('name_en', service_type)
        
        return service_type
    
    def get_calendar_title(self, business_id: str, service_type: str, lang: str) -> str:
        """Get calendar event title for a service."""
        config = self.load_business_config(business_id)
        service_types = config.get('service_types', {})
        
        if service_type in service_types:
            service_config = service_types[service_type]
            if lang.startswith('cs'):
                return service_config.get('calendar_title_cs', service_type)
            else:
                return service_config.get('calendar_title_en', service_type)
        
        # Fallback to business type defaults
        business_type = config.get('business_type', 'dental')
        type_services = self.business_types.get(business_type, {}).get('service_types', {})
        
        if service_type in type_services:
            service_config = type_services[service_type]
            if lang.startswith('cs'):
                return service_config.get('calendar_title_cs', service_type)
            else:
                return service_config.get('calendar_title_en', service_type)
        
        return service_type

# Global instance
business_config_manager = BusinessConfigManager()

# Convenience functions
def load_business_cfg(business_id: str) -> Dict[str, Any]:
    """Load business configuration (backward compatibility)."""
    return business_config_manager.load_business_config(business_id)

def get_service_duration(business_id: str, service_type: str) -> int:
    """Get service duration (backward compatibility)."""
    return business_config_manager.get_service_duration(business_id, service_type)

def get_turnover_time(business_id: str) -> int:
    """Get turnover time (backward compatibility)."""
    return business_config_manager.get_turnover_time(business_id)
