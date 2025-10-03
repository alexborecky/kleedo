"""
Business Setup Wizard for Whisper IVR system.

This module helps users configure their business settings and create
custom business configuration files.
"""

import yaml
import os
from typing import Dict, Any, List
from .utils import debug_log

class BusinessSetupWizard:
    """Wizard for setting up new business configurations."""
    
    def __init__(self):
        self.business_types = {}
        self._load_business_types()
    
    def _load_business_types(self):
        """Load available business types."""
        try:
            config_path = "config/business_types.yml"
            if os.path.exists(config_path):
                with open(config_path, 'r', encoding='utf-8') as f:
                    data = yaml.safe_load(f)
                    self.business_types = data.get('business_types', {})
        except Exception as e:
            debug_log(f"Error loading business types: {e}", "❌")
    
    def get_available_business_types(self) -> List[Dict[str, Any]]:
        """Get list of available business types for selection."""
        types = []
        for key, config in self.business_types.items():
            types.append({
                'key': key,
                'name': config.get('name', key.title()),
                'description': config.get('description', ''),
                'default_duration': config.get('default_duration', 30),
                'service_count': len(config.get('service_types', {}))
            })
        return types
    
    def create_business_config(self, business_id: str, business_info: Dict[str, Any]) -> bool:
        """Create a new business configuration file."""
        try:
            config_path = f"config/{business_id}.yml"
            
            # Check if file already exists
            if os.path.exists(config_path):
                debug_log(f"Business config {business_id} already exists", "⚠️")
                return False
            
            # Create basic configuration structure
            config = {
                'business_info': business_info,
                'custom_settings': {
                    'working_hours': self._get_default_working_hours(business_info.get('business_type', 'dental')),
                    'timezone': business_info.get('timezone', 'Europe/Prague'),
                    'turnover_time': self._get_default_turnover_time(business_info.get('business_type', 'dental')),
                    'service_types': {}  # Will be populated with business type defaults
                },
                'staff': {},
                'holidays': [],
                'business_rules': self._get_default_business_rules()
            }
            
            # Write configuration file
            with open(config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
            
            debug_log(f"Created business config: {config_path}", "✅")
            return True
            
        except Exception as e:
            debug_log(f"Error creating business config: {e}", "❌")
            return False
    
    def _get_default_working_hours(self, business_type: str) -> Dict[str, List[str]]:
        """Get default working hours for business type."""
        if business_type in self.business_types:
            return self.business_types[business_type].get('default_working_hours', {})
        return {
            'monday': ['09:00', '17:00'],
            'tuesday': ['09:00', '17:00'],
            'wednesday': ['09:00', '17:00'],
            'thursday': ['09:00', '17:00'],
            'friday': ['09:00', '17:00'],
            'saturday': [],
            'sunday': []
        }
    
    def _get_default_turnover_time(self, business_type: str) -> int:
        """Get default turnover time for business type."""
        if business_type in self.business_types:
            return self.business_types[business_type].get('turnover_time', 20)
        return 20
    
    def _get_default_business_rules(self) -> Dict[str, Any]:
        """Get default business rules."""
        return {
            'max_advance_booking_days': 60,
            'cancellation_policy_hours': 24,
            'no_show_fee': 0,
            'deposit_required': False,
            'online_payment': False,
            'slot_consolidation': True,
            'min_gap_between_slots': 20,
            'max_slots_per_day': 20,
            'max_preferred_days': 3,
            'slots_per_preferred_day': 2,
            'max_total_slots_displayed': 6
        }
    
    def add_custom_service(self, business_id: str, service_key: str, service_config: Dict[str, Any]) -> bool:
        """Add a custom service to an existing business configuration."""
        try:
            config_path = f"config/{business_id}.yml"
            
            if not os.path.exists(config_path):
                debug_log(f"Business config {business_id} not found", "❌")
                return False
            
            # Load existing config
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
            
            # Initialize custom_settings if not present
            if 'custom_settings' not in config:
                config['custom_settings'] = {}
            
            # Initialize service_types if not present
            if 'service_types' not in config['custom_settings']:
                config['custom_settings']['service_types'] = {}
            
            # Add the new service
            config['custom_settings']['service_types'][service_key] = service_config
            
            # Write updated config
            with open(config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
            
            debug_log(f"Added service {service_key} to {business_id}", "✅")
            return True
            
        except Exception as e:
            debug_log(f"Error adding service: {e}", "❌")
            return False
    
    def update_working_hours(self, business_id: str, working_hours: Dict[str, List[str]]) -> bool:
        """Update working hours for a business."""
        try:
            config_path = f"config/{business_id}.yml"
            
            if not os.path.exists(config_path):
                debug_log(f"Business config {business_id} not found", "❌")
                return False
            
            # Load existing config
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
            
            # Initialize custom_settings if not present
            if 'custom_settings' not in config:
                config['custom_settings'] = {}
            
            # Update working hours
            config['custom_settings']['working_hours'] = working_hours
            
            # Write updated config
            with open(config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
            
            debug_log(f"Updated working hours for {business_id}", "✅")
            return True
            
        except Exception as e:
            debug_log(f"Error updating working hours: {e}", "❌")
            return False
    
    def add_staff_member(self, business_id: str, staff_member: Dict[str, Any]) -> bool:
        """Add a staff member to a business configuration."""
        try:
            config_path = f"config/{business_id}.yml"
            
            if not os.path.exists(config_path):
                debug_log(f"Business config {business_id} not found", "❌")
                return False
            
            # Load existing config
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
            
            # Initialize staff if not present
            if 'staff' not in config:
                config['staff'] = {}
            
            # Initialize stylists if not present
            if 'stylists' not in config['staff']:
                config['staff']['stylists'] = []
            
            # Add the new staff member
            config['staff']['stylists'].append(staff_member)
            
            # Write updated config
            with open(config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
            
            debug_log(f"Added staff member to {business_id}", "✅")
            return True
            
        except Exception as e:
            debug_log(f"Error adding staff member: {e}", "❌")
            return False
    
    def get_business_template(self, business_type: str) -> Dict[str, Any]:
        """Get a template configuration for a business type."""
        if business_type not in self.business_types:
            return {}
        
        type_config = self.business_types[business_type]
        
        template = {
            'business_info': {
                'name': f"Your {type_config.get('name', business_type.title())}",
                'business_type': business_type,
                'description': type_config.get('description', ''),
                'phone': '+420123456789',
                'email': 'info@yourbusiness.cz',
                'website': 'https://yourbusiness.cz',
                'address': 'Your Address, City'
            },
            'custom_settings': {
                'working_hours': type_config.get('default_working_hours', {}),
                'timezone': type_config.get('default_timezone', 'Europe/Prague'),
                'turnover_time': type_config.get('turnover_time', 20),
                'service_types': type_config.get('service_types', {})
            },
            'staff': {},
            'holidays': [],
            'business_rules': self._get_default_business_rules()
        }
        
        return template

# Global instance
business_setup_wizard = BusinessSetupWizard()
