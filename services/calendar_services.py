# services/calendar_service.py
import os, yaml
from datetime import datetime, timedelta
from adapters.calendar.google_adapter import GoogleAdapter, have_google_token
from pathlib import Path

CONFIG_PATH = "config/slot_types.yml"

def load_business_config(business_id: str):
    data = yaml.safe_load(Path(CONFIG_PATH).read_text(encoding="utf-8"))
    return data[business_id]

class CalendarService:
    def __init__(self):
        self.google = GoogleAdapter()

    def need_google_auth(self, business_id: str) -> bool:
        return not have_google_token(business_id)

    def list_options(self, business_id: str, type_key: str, max_slots: int):
        cfg = load_business_config(business_id)
        tz = cfg["timezone"]
        dur = int(cfg["types"][type_key]) + int(os.getenv("TURNOVER_MIN", "5"))
        start = datetime.utcnow()
        end = start + timedelta(days=int(os.getenv("SLOT_LOOKAHEAD_DAYS","7")))
        return self.google.list_free_slots(
            business_id, start, end, dur, max_slots,
            working_hours=cfg["working_hours"], tz=tz
        )

    def book(self, business_id: str, type_key: str, start_dt, attendee_phone=None, notes=None):
        cfg = load_business_config(business_id)
        dur = int(cfg["types"][type_key]) + int(os.getenv("TURNOVER_MIN","5"))
        end_dt = start_dt + timedelta(minutes=dur)
        title = f"Dentist — {type_key.replace('_',' ').title()}"
        return self.google.create_event(business_id, start_dt, end_dt, title, attendee_phone, None, notes)

    def cancel(self, business_id: str, event_id: str):
        return self.google.cancel_event(business_id, event_id)
