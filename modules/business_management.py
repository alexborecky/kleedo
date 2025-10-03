"""
Business Management Interface for Whisper IVR system.

This module provides a web-based interface for managing business configurations,
switching between business types, and configuring services.
"""

from flask import render_template_string, request, jsonify, redirect, url_for
from typing import Dict, Any, List
import yaml
import os
from .business_config import business_config_manager
from .business_setup import business_setup_wizard
from .utils import debug_log

class BusinessManagementInterface:
    """Web interface for managing business configurations."""
    
    def __init__(self):
        self.current_business_id = "default"
        self._load_current_business()
    
    def _load_current_business(self):
        """Load the currently active business ID."""
        try:
            # Try to load from environment or config file
            if os.path.exists("config/active_business.txt"):
                with open("config/active_business.txt", "r") as f:
                    self.current_business_id = f.read().strip()
                    debug_log(f"Loaded active business: {self.current_business_id}", "🏢")
        except Exception as e:
            debug_log(f"Error loading active business: {e}", "❌")
            self.current_business_id = "default"
    
    def _save_current_business(self):
        """Save the currently active business ID."""
        try:
            os.makedirs("config", exist_ok=True)
            with open("config/active_business.txt", "w") as f:
                f.write(self.current_business_id)
            debug_log(f"Saved active business: {self.current_business_id}", "💾")
        except Exception as e:
            debug_log(f"Error saving active business: {e}", "❌")
    
    def get_current_business_info(self) -> Dict[str, Any]:
        """Get information about the currently active business."""
        config = business_config_manager.load_business_config(self.current_business_id)
        
        return {
            'business_id': self.current_business_id,
            'business_type': config.get('business_type', 'dental'),
            'name': config.get('business_info', {}).get('name', self.current_business_id),
            'description': config.get('business_info', {}).get('description', ''),
            'phone': config.get('business_info', {}).get('phone', ''),
            'email': config.get('business_info', {}).get('email', ''),
            'service_count': len(config.get('service_types', {})),
            'staff_count': len(config.get('staff', {}).get('stylists', [])),
            'working_hours': config.get('working_hours', {}),
            'timezone': config.get('timezone', 'Europe/Prague')
        }
    
    def get_available_businesses(self) -> List[Dict[str, Any]]:
        """Get list of all available business configurations."""
        businesses = []
        config_dir = "config"
        
        if os.path.exists(config_dir):
            for filename in os.listdir(config_dir):
                if filename.endswith('.yml') and filename != 'business_types.yml':
                    business_id = filename.replace('.yml', '')
                    config = business_config_manager.load_business_config(business_id)
                    
                    businesses.append({
                        'id': business_id,
                        'name': config.get('business_info', {}).get('name', business_id),
                        'type': config.get('business_type', 'dental'),
                        'active': business_id == self.current_business_id,
                        'service_count': len(config.get('service_types', {})),
                        'staff_count': len(config.get('staff', {}).get('stylists', []))
                    })
        
        return businesses
    
    def switch_business(self, business_id: str) -> bool:
        """Switch to a different business configuration."""
        try:
            # Verify the business exists
            config = business_config_manager.load_business_config(business_id)
            if not config:
                return False
            
            # Switch to the new business
            self.current_business_id = business_id
            self._save_current_business()
            
            debug_log(f"Switched to business: {business_id}", "🔄")
            return True
            
        except Exception as e:
            debug_log(f"Error switching business: {e}", "❌")
            return False
    
    def create_new_business(self, business_info: Dict[str, Any]) -> bool:
        """Create a new business configuration."""
        try:
            business_id = business_info.get('business_id', '').lower().replace(' ', '_')
            if not business_id:
                return False
            
            # Prepare business info for the setup wizard
            wizard_business_info = {
                'name': business_info.get('business_name', business_id),
                'business_type': business_info.get('business_type', 'dental'),
                'phone': business_info.get('phone', ''),
                'email': business_info.get('email', ''),
                'website': '',
                'address': ''
            }
            
            success = business_setup_wizard.create_business_config(business_id, wizard_business_info)
            if success:
                debug_log(f"Created new business: {business_id}", "✅")
                return True
            
            return False
            
        except Exception as e:
            debug_log(f"Error creating business: {e}", "❌")
            return False
    
    def add_custom_service(self, service_key: str, service_config: Dict[str, Any]) -> bool:
        """Add a custom service to the current business."""
        try:
            return business_setup_wizard.add_custom_service(self.current_business_id, service_key, service_config)
        except Exception as e:
            debug_log(f"Error adding service: {e}", "❌")
            return False
    
    def edit_service(self, service_key: str, service_config: Dict[str, Any]) -> bool:
        """Edit an existing service in the current business."""
        try:
            config_path = f"config/{self.current_business_id}.yml"
            
            if not os.path.exists(config_path):
                debug_log(f"Business config {self.current_business_id} not found", "❌")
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
            
            # Update the service
            config['custom_settings']['service_types'][service_key] = service_config
            
            # Write updated config
            with open(config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
            
            debug_log(f"Updated service {service_key} in {self.current_business_id}", "✅")
            return True
            
        except Exception as e:
            debug_log(f"Error updating service: {e}", "❌")
            return False
    
    def delete_service(self, service_key: str) -> bool:
        """Delete a service from the current business."""
        try:
            config_path = f"config/{self.current_business_id}.yml"
            
            if not os.path.exists(config_path):
                debug_log(f"Business config {self.current_business_id} not found", "❌")
                return False
            
            # Load existing config
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
            
            # Check if service exists in custom_settings
            if ('custom_settings' in config and 
                'service_types' in config['custom_settings'] and 
                service_key in config['custom_settings']['service_types']):
                
                # Remove the service
                del config['custom_settings']['service_types'][service_key]
                
                # Write updated config
                with open(config_path, 'w', encoding='utf-8') as f:
                    yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
                
                debug_log(f"Deleted service {service_key} from {self.current_business_id}", "✅")
                return True
            else:
                debug_log(f"Service {service_key} not found in custom settings", "⚠️")
                return False
            
        except Exception as e:
            debug_log(f"Error deleting service: {e}", "❌")
            return False
    
    def _generate_working_hours_html(self, current_working_hours: Dict[str, List[str]] = None) -> str:
        """Generate HTML for working hours form."""
        if current_working_hours is None:
            current_working_hours = {}
            
        days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        html_parts = []
        
        for day in days:
            # Check if this day is currently configured as a working day
            is_workday = day in current_working_hours
            checked_attr = "checked" if is_workday else ""
            disabled_attr = "" if is_workday else "disabled"
            
            # Get current times or use defaults
            if is_workday and current_working_hours[day]:
                start_time = current_working_hours[day][0]
                end_time = current_working_hours[day][1]
            else:
                # Use defaults based on day
                if day in ["monday", "tuesday", "wednesday", "thursday", "friday"]:
                    start_time = "09:00"
                    end_time = "17:00"
                elif day == "saturday":
                    start_time = "09:00"
                    end_time = "16:00"
                else:  # sunday
                    start_time = "10:00"
                    end_time = "14:00"
            
            html_parts.append(f'''
            <div class="day-hours">
                <h4>{day.title()}</h4>
                <div class="form-group">
                    <label>
                        <input type="checkbox" name="work_{day}" id="work_{day}" {checked_attr}>
                        Open on {day.title()}
                    </label>
                </div>
                <div class="form-group">
                    <label>Start Time:</label>
                    <input type="time" name="start_{day}" id="start_{day}" value="{start_time}" {disabled_attr}>
                </div>
                <div class="form-group">
                    <label>End Time:</label>
                    <input type="time" name="end_{day}" id="end_{day}" value="{end_time}" {disabled_attr}>
                </div>
            </div>
            ''')
        
        return "".join(html_parts)
    
    def update_slot_settings(self, slot_settings: Dict[str, Any]) -> bool:
        """Update slot management settings for the current business."""
        try:
            config_path = f"config/{self.current_business_id}.yml"
            
            if not os.path.exists(config_path):
                debug_log(f"Business config {self.current_business_id} not found", "❌")
                return False
            
            # Load existing config
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
            
            # Initialize business_rules if not present
            if 'business_rules' not in config:
                config['business_rules'] = {}
            
            # Update slot settings
            config['business_rules'].update(slot_settings)
            
            # Update turnover time in custom_settings
            if 'custom_settings' not in config:
                config['custom_settings'] = {}
            config['custom_settings']['turnover_time'] = slot_settings.get('turnover_time', 20)
            
            # Write updated config
            with open(config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
            
            debug_log(f"Updated slot settings for {self.current_business_id}", "✅")
            return True
            
        except Exception as e:
            debug_log(f"Error updating slot settings: {e}", "❌")
            return False
    
    def update_working_hours(self, working_hours: Dict[str, List[str]], timezone: str) -> bool:
        """Update working hours for the current business."""
        try:
            config_path = f"config/{self.current_business_id}.yml"
            
            if not os.path.exists(config_path):
                debug_log(f"Business config {self.current_business_id} not found", "❌")
                return False
            
            # Load existing config
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
            
            # Initialize custom_settings if not present
            if 'custom_settings' not in config:
                config['custom_settings'] = {}
            
            # Update working hours and timezone
            config['custom_settings']['working_hours'] = working_hours
            config['custom_settings']['timezone'] = timezone
            
            # Write updated config
            with open(config_path, 'w', encoding='utf-8') as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True, indent=2)
            
            debug_log(f"Updated working hours for {self.current_business_id}", "✅")
            return True
            
        except Exception as e:
            debug_log(f"Error updating working hours: {e}", "❌")
            return False
    
    def get_business_config_form(self) -> str:
        """Get HTML form for business configuration."""
        current_business = self.get_current_business_info()
        available_businesses = self.get_available_businesses()
        business_types = business_setup_wizard.get_available_business_types()
        
        return f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Whisper IVR - Business Management</title>
            <meta charset="utf-8">
            <style>
                body {{ font-family: Arial, sans-serif; margin: 20px; background: #f5f5f5; }}
                .container {{ max-width: 1200px; margin: 0 auto; }}
                .card {{ background: white; padding: 20px; margin: 20px 0; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }}
                .header {{ background: #2c3e50; color: white; padding: 20px; border-radius: 8px; margin-bottom: 20px; }}
                .business-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 20px; }}
                .business-card {{ border: 2px solid #ddd; padding: 15px; border-radius: 8px; }}
                .business-card.active {{ border-color: #27ae60; background: #f8fff9; }}
                .form-group {{ margin: 15px 0; }}
                label {{ display: block; margin-bottom: 5px; font-weight: bold; }}
                input, select, textarea {{ width: 100%; padding: 8px; border: 1px solid #ddd; border-radius: 4px; }}
                button {{ background: #3498db; color: white; padding: 10px 20px; border: none; border-radius: 4px; cursor: pointer; }}
                button:hover {{ background: #2980b9; }}
                .btn-success {{ background: #27ae60; }}
                .btn-success:hover {{ background: #229954; }}
                .btn-warning {{ background: #f39c12; }}
                .btn-warning:hover {{ background: #e67e22; }}
                .status {{ padding: 10px; border-radius: 4px; margin: 10px 0; }}
                .status.success {{ background: #d4edda; color: #155724; border: 1px solid #c3e6cb; }}
                .status.error {{ background: #f8d7da; color: #721c24; border: 1px solid #f5c6cb; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h1>🏢 Whisper IVR Business Management</h1>
                    <p>Manage your business configurations and switch between different business types</p>
                </div>
                
                <!-- Current Business Status -->
                <div class="card">
                    <h2>📊 Current Business Status</h2>
                    <div class="business-grid">
                        <div class="business-card active">
                            <h3>✅ Active Business</h3>
                            <p><strong>ID:</strong> {current_business['business_id']}</p>
                            <p><strong>Name:</strong> {current_business['name']}</p>
                            <p><strong>Type:</strong> {current_business['business_type'].title()}</p>
                            <p><strong>Services:</strong> {current_business['service_count']}</p>
                            <p><strong>Staff:</strong> {current_business['staff_count']}</p>
                            <p><strong>Timezone:</strong> {current_business['timezone']}</p>
                            <div style="margin-top: 20px; text-align: center;">
                                <a href="/business/services" class="btn-success" style="display: inline-block; text-decoration: none; padding: 12px 24px; border-radius: 4px; color: white; background: #27ae60; font-size: 16px; font-weight: bold;">
                                    ⚙️ Manage Business Settings
                                </a>
                            </div>
                        </div>
                    </div>
                </div>
                
                <!-- Switch Business -->
                <div class="card">
                    <h2>🔄 Switch Business</h2>
                    <form method="POST" action="/business/switch">
                        <div class="form-group">
                            <label for="business_id">Select Business:</label>
                            <select name="business_id" id="business_id" required>
                                <option value="">Choose a business...</option>
                                {''.join([f'<option value="{b["id"]}" {"selected" if b["active"] else ""}>{b["name"]} ({b["type"]})</option>' for b in available_businesses])}
                            </select>
                        </div>
                        <button type="submit" class="btn-success">Switch to Selected Business</button>
                    </form>
                </div>
                
                <!-- Available Businesses -->
                <div class="card">
                    <h2>📋 Available Business Configurations</h2>
                    <div class="business-grid">
                        {''.join([f'''
                        <div class="business-card {"active" if b["active"] else ""}">
                            <h3>{b["name"]}</h3>
                            <p><strong>Type:</strong> {b["type"].title()}</p>
                            <p><strong>Services:</strong> {b["service_count"]}</p>
                            <p><strong>Staff:</strong> {b["staff_count"]}</p>
                            <p><strong>Status:</strong> {"🟢 Active" if b["active"] else "⚪ Inactive"}</p>
                            <div style="margin-top: 15px;">
                                <a href="/business/services" class="btn-success" style="display: inline-block; text-decoration: none; padding: 8px 16px; border-radius: 4px; color: white; background: #27ae60;">
                                    {"⚙️ Manage Settings" if b["active"] else "🔧 Configure"}
                                </a>
                            </div>
                        </div>
                        ''' for b in available_businesses])}
                    </div>
                </div>
                
                <!-- Create New Business -->
                <div class="card">
                    <h2>➕ Create New Business</h2>
                    <form method="POST" action="/business/create">
                        <div class="form-group">
                            <label for="new_business_id">Business ID (unique identifier):</label>
                            <input type="text" name="business_id" id="new_business_id" placeholder="e.g., my_hair_salon" required>
                        </div>
                        <div class="form-group">
                            <label for="business_name">Business Name:</label>
                            <input type="text" name="business_name" id="business_name" placeholder="e.g., My Hair Studio" required>
                        </div>
                        <div class="form-group">
                            <label for="business_type">Business Type:</label>
                            <select name="business_type" id="business_type" required>
                                <option value="">Choose business type...</option>
                                {''.join([f'<option value="{t["key"]}">{t["name"]} - {t["description"]}</option>' for t in business_types])}
                            </select>
                        </div>
                        <div class="form-group">
                            <label for="phone">Phone Number:</label>
                            <input type="tel" name="phone" id="phone" placeholder="+420123456789">
                        </div>
                        <div class="form-group">
                            <label for="email">Email:</label>
                            <input type="email" name="email" id="email" placeholder="info@mybusiness.cz">
                        </div>
                        <button type="submit" class="btn-success">Create New Business</button>
                    </form>
                </div>
                
                <!-- Business Type Templates -->
                <div class="card">
                    <h2>📚 Available Business Type Templates</h2>
                    <p>Click on a template to create a new business with that type:</p>
                    <div class="business-grid">
                        {''.join([f'''
                        <div class="business-card template-card" onclick="selectTemplate('{t["key"]}', '{t["name"]}')" style="cursor: pointer; transition: all 0.3s ease;">
                            <h3>{t["name"]}</h3>
                            <p>{t["description"]}</p>
                            <p><strong>Default Duration:</strong> {t["default_duration"]} minutes</p>
                            <p><strong>Services:</strong> {t["service_count"]} predefined</p>
                            <div style="text-align: center; margin-top: 15px;">
                                <button type="button" class="btn-success" onclick="event.stopPropagation(); selectTemplate('{t["key"]}', '{t["name"]}')">
                                    Use This Template
                                </button>
                            </div>
                        </div>
                        ''' for t in business_types])}
                    </div>
                </div>
                
                <!-- Template Selection Modal -->
                <div id="templateModal" class="modal" style="display: none; position: fixed; z-index: 1000; left: 0; top: 0; width: 100%; height: 100%; background-color: rgba(0,0,0,0.5);">
                    <div class="modal-content" style="background-color: white; margin: 5% auto; padding: 20px; border-radius: 8px; width: 80%; max-width: 600px;">
                        <h2>Create New Business from Template</h2>
                        <form method="POST" action="/business/create">
                            <div class="form-group">
                                <label for="template_business_id">Business ID (unique identifier):</label>
                                <input type="text" name="business_id" id="template_business_id" placeholder="e.g., my_hair_salon" required>
                            </div>
                            <div class="form-group">
                                <label for="template_business_name">Business Name:</label>
                                <input type="text" name="business_name" id="template_business_name" placeholder="e.g., My Hair Studio" required>
                            </div>
                            <input type="hidden" name="business_type" id="template_business_type">
                            <div class="form-group">
                                <label for="template_phone">Phone Number:</label>
                                <input type="tel" name="phone" id="template_phone" placeholder="+420123456789">
                            </div>
                            <div class="form-group">
                                <label for="template_email">Email:</label>
                                <input type="email" name="email" id="template_email" placeholder="info@mybusiness.cz">
                            </div>
                            <div style="text-align: right; margin-top: 20px;">
                                <button type="button" onclick="closeTemplateModal()" style="background: #95a5a6; margin-right: 10px;">Cancel</button>
                                <button type="submit" class="btn-success">Create Business</button>
                            </div>
                        </form>
                    </div>
                </div>
                
                <script>
                function selectTemplate(businessType, businessName) {{
                    document.getElementById('template_business_type').value = businessType;
                    document.getElementById('template_business_name').value = businessName;
                    document.getElementById('template_business_id').value = businessType + '_' + Math.floor(Math.random() * 1000);
                    document.getElementById('templateModal').style.display = 'block';
                }}
                
                function closeTemplateModal() {{
                    document.getElementById('templateModal').style.display = 'none';
                }}
                
                // Close modal when clicking outside
                window.onclick = function(event) {{
                    if (event.target == document.getElementById('templateModal')) {{
                        closeTemplateModal();
                    }}
                }}
                </script>
            </div>
        </body>
        </html>
        """
    
    def get_service_management_form(self) -> str:
        """Get HTML form for managing services."""
        current_business = self.get_current_business_info()
        config = business_config_manager.load_business_config(self.current_business_id)
        services = config.get('service_types', {})
        business_rules = config.get('business_rules', {})
        working_hours = config.get('working_hours', {})
        timezone = config.get('timezone', 'Europe/Prague')
        
        return """
        <!DOCTYPE html>
        <html>
        <head>
            <title>Whisper IVR - Service Management</title>
            <meta charset="utf-8">
            <style>
                body { font-family: Arial, sans-serif; margin: 20px; background: #f5f5f5; }
                .container { max-width: 1200px; margin: 0 auto; }
                .card { background: white; padding: 20px; margin: 20px 0; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }
                .header { background: #2c3e50; color: white; padding: 20px; border-radius: 8px; margin-bottom: 20px; }
                .service-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 20px; }
                .service-card { border: 1px solid #ddd; padding: 15px; border-radius: 8px; }
                .form-group { margin: 15px 0; }
                label { display: block; margin-bottom: 5px; font-weight: bold; }
                input, select, textarea { width: 100%; padding: 8px; border: 1px solid #ddd; border-radius: 4px; }
                button { background: #3498db; color: white; padding: 10px 20px; border: none; border-radius: 4px; cursor: pointer; }
                button:hover { background: #2980b9; }
                .btn-success { background: #27ae60; }
                .btn-success:hover { background: #229954; }
                .btn-danger { background: #e74c3c; }
                .btn-danger:hover { background: #c0392b; }
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h1>⚙️ Service Management - """ + current_business['name'] + """</h1>
                    <p>Configure services, durations, and calendar titles for your business</p>
                </div>
                
                <!-- Current Services -->
                <div class="card">
                    <h2>📋 Current Services</h2>
                    <div class="service-grid">
                        """ + ''.join(['''
                        <div class="service-card">
                            <h3>''' + service_key.replace('_', ' ').title() + '''</h3>
                            <p><strong>Duration:</strong> ''' + str(service_config.get('duration', 30)) + ''' minutes</p>
                            <p><strong>Czech Name:</strong> ''' + service_config.get('name_cs', 'N/A') + '''</p>
                            <p><strong>English Name:</strong> ''' + service_config.get('name_en', 'N/A') + '''</p>
                            <p><strong>Calendar Title:</strong> ''' + service_config.get('calendar_title_cs', 'N/A') + '''</p>
                            <div style="margin-top: 15px;">
                                <button type="button" class="btn-warning" onclick="editService(''' + "'" + service_key + "'" + ''')" style="background: #f39c12; color: white; padding: 6px 12px; border: none; border-radius: 4px; cursor: pointer; margin-right: 10px;">
                                    ✏️ Edit
                                </button>
                                <button type="button" class="btn-danger" onclick="deleteService(''' + "'" + service_key + "'" + ''')" style="background: #e74c3c; color: white; padding: 6px 12px; border: none; border-radius: 4px; cursor: pointer;">
                                    🗑️ Delete
                                </button>
                            </div>
                        </div>
                        ''' for service_key, service_config in services.items()]) + """
                    </div>
                </div>
                
                <!-- Edit Service Modal -->
                <div id="editServiceModal" class="modal" style="display: none; position: fixed; z-index: 1000; left: 0; top: 0; width: 100%; height: 100%; background-color: rgba(0,0,0,0.5);">
                    <div class="modal-content" style="background-color: white; margin: 5% auto; padding: 20px; border-radius: 8px; width: 80%; max-width: 600px;">
                        <h2>✏️ Edit Service</h2>
                        <form method="POST" action="/business/service/edit">
                            <input type="hidden" name="service_key" id="edit_service_key">
                            <div class="form-group">
                                <label for="edit_service_name_cs">Czech Name:</label>
                                <input type="text" name="service_name_cs" id="edit_service_name_cs" required>
                            </div>
                            <div class="form-group">
                                <label for="edit_service_name_en">English Name:</label>
                                <input type="text" name="service_name_en" id="edit_service_name_en" required>
                            </div>
                            <div class="form-group">
                                <label for="edit_service_duration">Duration (minutes):</label>
                                <input type="number" name="service_duration" id="edit_service_duration" min="15" max="480" required>
                            </div>
                            <div class="form-group">
                                <label for="edit_calendar_title_cs">Czech Calendar Title:</label>
                                <input type="text" name="calendar_title_cs" id="edit_calendar_title_cs">
                            </div>
                            <div class="form-group">
                                <label for="edit_calendar_title_en">English Calendar Title:</label>
                                <input type="text" name="calendar_title_en" id="edit_calendar_title_en">
                            </div>
                            <div style="text-align: right; margin-top: 20px;">
                                <button type="button" onclick="closeEditServiceModal()" style="background: #95a5a6; margin-right: 10px; color: white; padding: 10px 20px; border: none; border-radius: 4px; cursor: pointer;">Cancel</button>
                                <button type="submit" class="btn-success">Update Service</button>
                            </div>
                        </form>
                    </div>
                </div>
                
                <!-- Delete Service Confirmation Modal -->
                <div id="deleteServiceModal" class="modal" style="display: none; position: fixed; z-index: 1000; left: 0; top: 0; width: 100%; height: 100%; background-color: rgba(0,0,0,0.5);">
                    <div class="modal-content" style="background-color: white; margin: 5% auto; padding: 20px; border-radius: 8px; width: 60%; max-width: 400px;">
                        <h2>🗑️ Delete Service</h2>
                        <p>Are you sure you want to delete the service "<span id="delete_service_name"></span>"?</p>
                        <p><strong>This action cannot be undone.</strong></p>
                        <form method="POST" action="/business/service/delete">
                            <input type="hidden" name="service_key" id="delete_service_key">
                            <div style="text-align: right; margin-top: 20px;">
                                <button type="button" onclick="closeDeleteServiceModal()" style="background: #95a5a6; margin-right: 10px; color: white; padding: 10px 20px; border: none; border-radius: 4px; cursor: pointer;">Cancel</button>
                                <button type="submit" class="btn-danger">Delete Service</button>
                            </div>
                        </form>
                    </div>
                </div>
                
                <!-- Add New Service -->
                <div class="card">
                    <h2>➕ Add New Service</h2>
                    <form method="POST" action="/business/service/add">
                        <div class="form-group">
                            <label for="service_key">Service Key (internal identifier):</label>
                            <input type="text" name="service_key" id="service_key" placeholder="e.g., hair_extensions" required>
                        </div>
                        <div class="form-group">
                            <label for="service_name_cs">Czech Name:</label>
                            <input type="text" name="service_name_cs" id="service_name_cs" placeholder="e.g., Prodloužení vlasů" required>
                        </div>
                        <div class="form-group">
                            <label for="service_name_en">English Name:</label>
                            <input type="text" name="service_name_en" id="service_name_en" placeholder="e.g., Hair Extensions" required>
                        </div>
                        <div class="form-group">
                            <label for="service_duration">Duration (minutes):</label>
                            <input type="number" name="service_duration" id="service_duration" min="15" max="480" value="60" required>
                        </div>
                        <div class="form-group">
                            <label for="calendar_title_cs">Czech Calendar Title:</label>
                            <input type="text" name="calendar_title_cs" id="calendar_title_cs" placeholder="e.g., Kadeřnictví — Prodloužení vlasů">
                        </div>
                        <div class="form-group">
                            <label for="calendar_title_en">English Calendar Title:</label>
                            <input type="text" name="calendar_title_en" id="calendar_title_en" placeholder="e.g., Hair Salon — Hair Extensions">
                        </div>
                        <button type="submit" class="btn-success">Add New Service</button>
                    </form>
                </div>
                
                <!-- Time Slot Management -->
                <div class="card">
                    <h2>⏰ Time Slot Management</h2>
                    <p>Configure how your business handles appointment slots and scheduling:</p>
                    
                    <form method="POST" action="/business/slots/update">
                        <h3>📅 Day Preferences & Slot Limits</h3>
                        <div class="form-group">
                            <label for="max_preferred_days">Maximum Preferred Days to Show:</label>
                            <input type="number" name="max_preferred_days" id="max_preferred_days" min="1" max="7" value="{business_rules.get('max_preferred_days', 3)}" required>
                            <small>How many preferred days to offer when customer asks for day preferences</small>
                        </div>
                        <div class="form-group">
                            <label for="slots_per_preferred_day">Slots per Preferred Day:</label>
                            <input type="number" name="slots_per_preferred_day" id="slots_per_preferred_day" min="1" max="5" value="{business_rules.get('slots_per_preferred_day', 2)}" required>
                            <small>How many time slots to show from each preferred day</small>
                        </div>
                        <div class="form-group">
                            <label for="max_total_slots_displayed">Maximum Total Slots:</label>
                            <input type="number" name="max_total_slots_displayed" id="max_total_slots_displayed" min="3" max="20" value="{business_rules.get('max_total_slots_displayed', 6)}" required>
                            <small>Maximum total slots to show at once (prevents overwhelming customers)</small>
                        </div>
                        
                        <h3>⏱️ Slot Timing & Gaps</h3>
                        <div class="form-group">
                            <label for="turnover_time">Turnover Time (minutes):</label>
                            <input type="number" name="turnover_time" id="turnover_time" min="5" max="60" value="{business_rules.get('turnover_time', 20)}" required>
                            <small>Time between appointments for cleanup/preparation</small>
                        </div>
                        <div class="form-group">
                            <label for="min_gap_between_slots">Minimum Gap Between Slots (minutes):</label>
                            <input type="number" name="min_gap_between_slots" id="min_gap_between_slots" min="0" max="120" value="{business_rules.get('min_gap_between_slots', 20)}" required>
                            <small>Minimum time between available slots (prevents tiny gaps)</small>
                        </div>
                        <div class="form-group">
                            <label for="max_slots_per_day">Maximum Slots per Day:</label>
                            <input type="number" name="max_slots_per_day" id="max_slots_per_day" min="5" max="50" value="{business_rules.get('max_slots_per_day', 20)}" required>
                            <small>Maximum appointments that can be booked per day</small>
                        </div>
                        
                        <h3>📋 Advanced Settings</h3>
                        <div class="form-group">
                            <label for="max_advance_booking_days">Maximum Advance Booking (days):</label>
                            <input type="number" name="max_advance_booking_days" id="max_advance_booking_days" min="7" max="365" value="{business_rules.get('max_advance_booking_days', 60)}" required>
                            <small>How far in advance customers can book appointments</small>
                        </div>
                        <div class="form-group">
                            <label for="cancellation_policy_hours">Cancellation Policy (hours):</label>
                            <input type="number" name="cancellation_policy_hours" id="cancellation_policy_hours" min="1" max="168" value="{business_rules.get('cancellation_policy_hours', 24)}" required>
                            <small>How many hours notice required for cancellations</small>
                        </div>
                        
                        <div class="form-group">
                            <label>
                                <input type="checkbox" name="slot_consolidation" id="slot_consolidation" {"checked" if business_rules.get('slot_consolidation', True) else ""}>
                                Enable Slot Consolidation
                            </label>
                            <small>Automatically consolidate small gaps between available slots</small>
                        </div>
                        
                        <button type="submit" class="btn-success">Update Time Slot Settings</button>
                    </form>
                </div>
                
                <!-- Working Hours Management -->
                <div class="card">
                    <h2>🕐 Working Hours Management</h2>
                    <p>Configure your business working hours for each day of the week:</p>
                    
                    <form method="POST" action="/business/hours/update">
                        <div class="form-group">
                            <label for="timezone">Timezone:</label>
                            <select name="timezone" id="timezone" required>
                                <option value="Europe/Prague" {"selected" if timezone == "Europe/Prague" else ""}>Europe/Prague (Central European Time)</option>
                                <option value="Europe/London" {"selected" if timezone == "Europe/London" else ""}>Europe/London (Greenwich Mean Time)</option>
                                <option value="America/New_York" {"selected" if timezone == "America/New_York" else ""}>America/New_York (Eastern Time)</option>
                                <option value="America/Los_Angeles" {"selected" if timezone == "America/Los_Angeles" else ""}>America/Los_Angeles (Pacific Time)</option>
                                <option value="Asia/Tokyo" {"selected" if timezone == "Asia/Tokyo" else ""}>Asia/Tokyo (Japan Standard Time)</option>
                            </select>
                        </div>
                        
                        <div class="working-hours-grid" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 20px; margin: 20px 0;">
                            {self._generate_working_hours_html(working_hours)}
                        </div>
                        
                        <button type="submit" class="btn-success">Update Working Hours</button>
                    </form>
                    
                    <script>
                    // Enable/disable time inputs based on checkbox
                    document.querySelectorAll('input[type="checkbox"]').forEach(checkbox => {{
                        checkbox.addEventListener('change', function() {{
                            const day = this.name.replace('work_', '');
                            const startInput = document.getElementById('start_' + day);
                            const endInput = document.getElementById('end_' + day);
                            
                            startInput.disabled = !this.checked;
                            endInput.disabled = !this.checked;
                            
                            if (!this.checked) {{
                                startInput.value = '';
                                endInput.value = '';
                            }} else {{
                                if (day === 'saturday') {{
                                    startInput.value = '09:00';
                                    endInput.value = '16:00';
                                }} else if (day === 'sunday') {{
                                    startInput.value = '10:00';
                                    endInput.value = '14:00';
                                }} else {{
                                    startInput.value = '09:00';
                                    endInput.value = '17:00';
                                }}
                            }}
                        }});
                    }});
                    
                    // Service editing functions
                    function editService(serviceKey) {{
                        // Get service data from the current page
                        const serviceCard = document.querySelector(`[onclick="editService('${{serviceKey}}')"]`).closest('.service-card');
                        const serviceName = serviceCard.querySelector('h3').textContent;
                        const duration = serviceCard.querySelector('p').textContent.match(/Duration:\s*(\d+)/)[1];
                        
                        // Populate the edit form
                        document.getElementById('edit_service_key').value = serviceKey;
                        document.getElementById('edit_service_name_cs').value = serviceName;
                        document.getElementById('edit_service_name_en').value = serviceName;
                        document.getElementById('edit_service_duration').value = duration;
                        
                        // Show the modal
                        document.getElementById('editServiceModal').style.display = 'block';
                    }}
                    
                    function closeEditServiceModal() {{
                        document.getElementById('editServiceModal').style.display = 'none';
                    }}
                    
                    function deleteService(serviceKey) {{
                        // Get service name for confirmation
                        const serviceCard = document.querySelector('[onclick="deleteService(\'' + serviceKey + '\')"]').closest('.service-card');
                        const serviceName = serviceCard.querySelector('h3').textContent;
                        
                        // Populate the delete form
                        document.getElementById('delete_service_key').value = serviceKey;
                        document.getElementById('delete_service_name').textContent = serviceName;
                        
                        // Show the modal
                        document.getElementById('deleteServiceModal').style.display = 'block';
                    }}
                    
                    function closeDeleteServiceModal() {{
                        document.getElementById('deleteServiceModal').style.display = 'none';
                    }}
                    
                    // Close modals when clicking outside
                    window.onclick = function(event) {{
                        if (event.target.classList.contains('modal')) {{
                            event.target.style.display = 'none';
                        }}
                    }}
                    </script>
                </div>
                
                <!-- TTS Configuration -->
                <div class="card">
                    <h2>🎤 TTS Configuration</h2>
                    <form method="POST" action="/business/tts/update">
                        <div class="form-group">
                            <label for="tts_provider">TTS Provider:</label>
                            <select name="tts_provider" id="tts_provider" required>
                                <option value="google">Google TTS (High Quality)</option>
                                <option value="elevenlabs">ElevenLabs (Premium Quality)</option>
                                <option value="amazon">Amazon Polly (Enterprise)</option>
                            </select>
                        </div>
                        
                        <div class="form-group">
                            <label for="tts_voice">Voice Selection:</label>
                            <select name="tts_voice" id="tts_voice">
                                <option value="">Default (Auto-select)</option>
                                <option value="cs-CZ-Wavenet-A">Czech Female (cs-CZ-Wavenet-A)</option>
                                <option value="cs-CZ-Wavenet-B">Czech Male (cs-CZ-Wavenet-B)</option>
                                <option value="en-US-Wavenet-F">English Female (en-US-Wavenet-F)</option>
                                <option value="en-US-Wavenet-M">English Male (en-US-Wavenet-M)</option>
                            </select>
                        </div>
                        
                        <div class="form-group">
                            <label for="tts_speaking_rate">Speaking Rate:</label>
                            <input type="range" name="tts_speaking_rate" id="tts_speaking_rate" min="0.5" max="2.0" step="0.1" value="0.9">
                            <span id="speaking_rate_value">0.9</span>
                        </div>
                        
                        <div class="form-group">
                            <label for="tts_pitch">Pitch:</label>
                            <input type="range" name="tts_pitch" id="tts_pitch" min="-20.0" max="20.0" step="1.0" value="0.0">
                            <span id="pitch_value">0.0</span>
                        </div>
                        
                        <button type="submit" class="btn-success">Update TTS Settings</button>
                    </form>
                    
                    <script>
                    // Update range value displays
                    document.getElementById('tts_speaking_rate').addEventListener('input', function() {
                        document.getElementById('speaking_rate_value').textContent = this.value;
                    });
                    
                    document.getElementById('tts_pitch').addEventListener('input', function() {
                        document.getElementById('pitch_value').textContent = this.value;
                    });
                    </script>
                </div>
            </div>
        </body>
        </html>
        """

# Global instance
business_management = BusinessManagementInterface()
