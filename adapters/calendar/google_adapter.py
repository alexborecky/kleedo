from __future__ import annotations
import os, json
from datetime import datetime, timedelta, timezone
from typing import List, Dict
from zoneinfo import ZoneInfo
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

SCOPES = ["https://www.googleapis.com/auth/calendar"]
TOKENS_DIR = "tokens"  # local folder to store OAuth tokens per business

os.makedirs(TOKENS_DIR, exist_ok=True)

def _token_path(business_id: str) -> str:
    return os.path.join(TOKENS_DIR, f"google_{business_id}.json")

def have_google_token(business_id: str) -> bool:
    return os.path.exists(_token_path(business_id))

def save_creds(business_id: str, creds: Credentials):
    data = {
        "token": creds.token,
        "refresh_token": creds.refresh_token,
        "token_uri": creds.token_uri,
        "client_id": creds.client_id,
        "client_secret": creds.client_secret,
        "scopes": creds.scopes,
    }
    with open(_token_path(business_id), "w") as f:
        json.dump(data, f)
        print(f"🔐 Google token saved for {business_id} at {_token_path(business_id)}", flush=True)

def load_creds(business_id: str) -> Credentials | None:
    if not have_google_token(business_id):
        return None
    with open(_token_path(business_id), "r") as f:
        data = json.load(f)
    return Credentials.from_authorized_user_info(data, SCOPES)

def build_service(creds: Credentials):
    return build("calendar", "v3", credentials=creds, cache_discovery=False)

def start_oauth_flow(business_id: str) -> str:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI")
    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uris": [redirect_uri],
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=SCOPES,
    )
    flow.redirect_uri = redirect_uri
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    # stash state per business: simple file
    with open(os.path.join(TOKENS_DIR, f"state_{business_id}.txt"), "w") as f:
        f.write(state)
    return auth_url

def finish_oauth_flow(business_id: str, request_args: dict):
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI")
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    state_path = os.path.join(TOKENS_DIR, f"state_{business_id}.txt")
    state = open(state_path).read().strip() if os.path.exists(state_path) else None

    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uris": [redirect_uri],
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=SCOPES,
        state=state,
    )
    flow.redirect_uri = redirect_uri
    auth_resp = request_args["full_url"]
    if auth_resp.startswith("http://"):
        auth_resp = auth_resp.replace("http://", "https://", 1)
    flow.fetch_token(authorization_response=auth_resp)
    creds = flow.credentials
    save_creds(business_id, creds)

def _overlaps(a_start, a_end, b_start, b_end) -> bool:
    return not (a_end <= b_start or b_end <= a_start)

def _resolve_calendar_ids(service, tokens: list[str]) -> list[str]:
    """Resolve a list of calendar tokens (IDs, 'primary', or display names) to concrete calendar IDs.
    - Keeps tokens that already look like IDs (contains '@' or is 'primary').
    - Maps display names (calendar 'summary') to IDs using calendarList.list().
    """
    if not tokens:
        return []
    # Fetch the user's calendar list once
    cal_ids = []
    try:
        items = []
        page_token = None
        while True:
            resp = service.calendarList().list(pageToken=page_token).execute()
            items.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        by_summary = { (it.get("summary") or "").strip(): it.get("id") for it in items }
    except Exception as e:
        print(f"[GA] warn: calendarList.list failed: {e}", flush=True)
        by_summary = {}

    for tok in tokens:
        t = (tok or "").strip()
        if not t:
            continue
        if t == "primary" or "@" in t:
            cal_ids.append(t)
        else:
            resolved = by_summary.get(t)
            if resolved:
                cal_ids.append(resolved)
            else:
                # If unresolved, keep original token so at least API can try (supports some aliases)
                cal_ids.append(t)
    return cal_ids

def _to_local(dt: datetime, tz: str) -> datetime:
    # naive but fine if your server TZ == clinic TZ; for full correctness use pytz/zoneinfo
    return dt

class GoogleAdapter:
    def list_free_slots(self, business_id: str, start: datetime, end: datetime,
                        duration_min: int, max_slots: int,
                        working_hours: Dict[str, list[str]], tz: str) -> List[dict]:
        print(f"[GA] list_free_slots start={start} end={end} dur={duration_min} tz={tz}", flush=True)
        creds = load_creds(business_id)
        if not creds:
            return []

        service = build_service(creds)
        # Calendars to consider busy (comma-separated). Default: target calendar + primary
        ids_env = os.getenv("GOOGLE_FREEBUSY_CAL_IDS")
        if ids_env:
            cal_ids = [c.strip() for c in ids_env.split(",") if c.strip()]
        else:
            cal_ids = [os.getenv("GOOGLE_CALENDAR_ID", "primary"), "primary"]
        cal_ids = _resolve_calendar_ids(service, cal_ids)
        print(f"[GA] using calendars: {cal_ids}", flush=True)

        # Normalize window to UTC (aware)
        if start.tzinfo is None:
            start_utc = start.replace(tzinfo=timezone.utc)
        else:
            start_utc = start.astimezone(timezone.utc)
        if end.tzinfo is None:
            end_utc = end.replace(tzinfo=timezone.utc)
        else:
            end_utc = end.astimezone(timezone.utc)

        # Freebusy across all calendars
        body = {
            "timeMin": start_utc.isoformat(),
            "timeMax": end_utc.isoformat(),
            "items": [{"id": cid} for cid in cal_ids],
        }
        fb = service.freebusy().query(body=body).execute()

        # Busy intervals as UTC datetimes (union)
        busy_intervals = []
        for cid in cal_ids:
            cal_busy = fb["calendars"].get(cid, {}).get("busy", [])
            for b in cal_busy:
                s = datetime.fromisoformat(b["start"].replace("Z", "+00:00")).astimezone(timezone.utc)
                e = datetime.fromisoformat(b["end"].replace("Z", "+00:00")).astimezone(timezone.utc)
                busy_intervals.append((s, e))
        print(f"[GA] busy intervals loaded: {len(busy_intervals)} from {cal_ids}", flush=True)

        # Tile working hours day-by-day in local business tz, step by slot duration
        slots = []
        biz_tz = ZoneInfo(tz or "Europe/Prague")
        dur = timedelta(minutes=duration_min)
        step = timedelta(minutes=max(5, duration_min))  # align starts to duration

        day_local = start_utc.astimezone(biz_tz).replace(hour=0, minute=0, second=0, microsecond=0)
        end_local = end_utc.astimezone(biz_tz)
        
        # Handle both full day names (monday, tuesday) and short day names (mon, tue)
        weekday_keys = ["mon","tue","wed","thu","fri","sat","sun"]
        weekday_full = ["monday","tuesday","wednesday","thursday","friday","saturday","sunday"]
        
        # Normalize working hours to use short day names
        normalized_working_hours = {}
        for short_key, full_key in zip(weekday_keys, weekday_full):
            if full_key in working_hours:
                normalized_working_hours[short_key] = working_hours[full_key]
            elif short_key in working_hours:
                normalized_working_hours[short_key] = working_hours[short_key]
        
        print(f"[GA] normalized working hours: {normalized_working_hours}", flush=True)

        print(f"[GA] Starting slot generation loop...", flush=True)
        while day_local < end_local and len(slots) < max_slots:
            key = weekday_keys[day_local.weekday()]
            ranges = normalized_working_hours.get(key, [])
            print(f"[GA] Processing day {key} (weekday {day_local.weekday()}), ranges: {ranges}", flush=True)
            
            # Handle the case where ranges is a list like ['09:00', '17:00']
            if isinstance(ranges, list) and len(ranges) == 2:
                # Single range for the day
                st_s, en_s = ranges[0], ranges[1]
                print(f"[GA] Processing single range: {st_s} to {en_s}", flush=True)
                
                if isinstance(st_s, str) and isinstance(en_s, str) and ":" in st_s and ":" in en_s:
                    st_h, st_m = map(int, st_s.split(":"))
                    en_h, en_m = map(int, en_s.split(":"))
                    block_start_local = day_local.replace(hour=st_h, minute=st_m)
                    block_end_local   = day_local.replace(hour=en_h, minute=en_m)
                    
                    print(f"[GA] Block time: {block_start_local} to {block_end_local}", flush=True)

                    t_local = block_start_local
                    while t_local + dur <= block_end_local and len(slots) < max_slots:
                        c_start_local = t_local
                        c_end_local   = t_local + dur
                        # Skip past starts in local business timezone
                        now_local = datetime.now(biz_tz)
                        if c_start_local < now_local:
                            t_local += step
                            continue
                        # Compare in UTC
                        c_start_utc = c_start_local.astimezone(timezone.utc)
                        c_end_utc   = c_end_local.astimezone(timezone.utc)

                        conflict = False
                        for (bs, be) in busy_intervals:
                            if not (c_end_utc <= bs or be <= c_start_utc):
                                conflict = True
                                break
                        if not conflict:
                            print(f"[GA] candidate ok: {c_start_local.isoformat()} -> {c_end_local.isoformat()}", flush=True)
                            slots.append({"start": c_start_local, "end": c_end_local})
                        t_local += step
                else:
                    print(f"[GA] Invalid time format in range: {st_s} or {en_s}", flush=True)
            else:
                # Handle multiple ranges (old format)
                for r in ranges:
                    # Handle both formats: "09:00-17:00" and ['09:00', '17:00']
                    if isinstance(r, str) and "-" in r:
                        # Old format: "09:00-17:00"
                        st_s, en_s = r.split("-")
                    elif isinstance(r, list) and len(r) == 2:
                        # New format: ['09:00', '17:00']
                        st_s, en_s = r[0], r[1]
                    else:
                        print(f"[GA] Skipping invalid working hours format: {r}", flush=True)
                        continue
                    
                    print(f"[GA] Processing range: {st_s} to {en_s}", flush=True)
                    
                    st_h, st_m = map(int, st_s.split(":"))
                    en_h, en_m = map(int, en_s.split(":"))
                    block_start_local = day_local.replace(hour=st_h, minute=st_m)
                    block_end_local   = day_local.replace(hour=en_h, minute=en_m)
                    
                    print(f"[GA] Block time: {block_start_local} to {block_end_local}", flush=True)

                    t_local = block_start_local
                    while t_local + dur <= block_end_local and len(slots) < max_slots:
                        c_start_local = t_local
                        c_end_local   = t_local + dur
                        # Skip past starts in local business timezone
                        now_local = datetime.now(biz_tz)
                        if c_start_local < now_local:
                            t_local += step
                            continue
                        # Compare in UTC
                        c_start_utc = c_start_local.astimezone(timezone.utc)
                        c_end_utc   = c_end_local.astimezone(timezone.utc)

                        conflict = False
                        for (bs, be) in busy_intervals:
                            if not (c_end_utc <= bs or be <= c_start_utc):
                                conflict = True
                                break
                        if not conflict:
                            print(f"[GA] candidate ok: {c_start_local.isoformat()} -> {c_end_local.isoformat()}", flush=True)
                            slots.append({"start": c_start_local, "end": c_end_local})
                        t_local += step
            day_local += timedelta(days=1)

        print(f"[GA] returning {len(slots[:max_slots])} slots", flush=True)
        return slots[:max_slots]

    def get_busy_intervals(self, business_id: str, start: datetime, end: datetime, tz: str) -> list[tuple[datetime, datetime]]:
        """Get busy intervals (existing appointments) for the given time range."""
        creds = load_creds(business_id)
        if not creds:
            return []

        service = build_service(creds)
        # Calendars to consider busy (comma-separated). Default: target calendar + primary
        ids_env = os.getenv("GOOGLE_FREEBUSY_CAL_IDS")
        if ids_env:
            cal_ids = [c.strip() for c in ids_env.split(",") if c.strip()]
        else:
            cal_ids = [os.getenv("GOOGLE_CALENDAR_ID", "primary"), "primary"]
        cal_ids = _resolve_calendar_ids(service, cal_ids)

        # Normalize window to UTC (aware)
        if start.tzinfo is None:
            start_utc = start.replace(tzinfo=timezone.utc)
        else:
            start_utc = start.astimezone(timezone.utc)
        if end.tzinfo is None:
            end_utc = end.replace(tzinfo=timezone.utc)
        else:
            end_utc = end.astimezone(timezone.utc)

        # Freebusy across all calendars
        body = {
            "timeMin": start_utc.isoformat(),
            "timeMax": end_utc.isoformat(),
            "items": [{"id": cid} for cid in cal_ids],
        }
        fb = service.freebusy().query(body=body).execute()

        # Busy intervals as UTC datetimes (union)
        busy_intervals = []
        for cid in cal_ids:
            cal_busy = fb["calendars"].get(cid, {}).get("busy", [])
            for b in cal_busy:
                s = datetime.fromisoformat(b["start"].replace("Z", "+00:00")).astimezone(timezone.utc)
                e = datetime.fromisoformat(b["end"].replace("Z", "+00:00")).astimezone(timezone.utc)
                busy_intervals.append((s, e))
        
        return busy_intervals

    def create_event(self, business_id: str, start: datetime, end: datetime,
                     title: str, attendee_phone: str|None, attendee_email: str|None,
                     notes: str|None) -> dict:
        creds = load_creds(business_id)
        if not creds:
            raise RuntimeError("Google credentials missing for business")

        service = build_service(creds)
        cal_id = os.getenv("GOOGLE_CALENDAR_ID", "primary")
        tz_name = os.getenv("CLINIC_TZ", "Europe/Prague")
        # Ensure tz-aware datetimes
        if start.tzinfo is None:
            start = start.replace(tzinfo=ZoneInfo(tz_name))
        if end.tzinfo is None:
            end = end.replace(tzinfo=ZoneInfo(tz_name))

        event = {
            "summary": title,
            "description": (notes or "") + (f"\nPhone: {attendee_phone}" if attendee_phone else ""),
            "start": {"dateTime": start.isoformat(), "timeZone": tz_name},
            "end":   {"dateTime": end.isoformat(),   "timeZone": tz_name},
            "colorId": os.getenv("GOOGLE_EVENT_COLOR_ID", "7"),
            "extendedProperties": {"private": {"createdBy": "kleedo-ivr"}},
        }
        if attendee_email:
            event["attendees"] = [{"email": attendee_email}]
        created = service.events().insert(calendarId=cal_id, body=event).execute()
        return {"event_id": created["id"], "htmlLink": created.get("htmlLink")}

    def cancel_event(self, business_id: str, event_id: str) -> bool:
        creds = load_creds(business_id)
        if not creds:
            return False
        service = build_service(creds)
        service.events().delete(calendarId=os.getenv("GOOGLE_CALENDAR_ID", "primary"), eventId=event_id).execute()
        return True

    def delete_event(self, business_id: str, event_id: str) -> bool:
        """Delete an event from Google Calendar (alias for cancel_event)."""
        return self.cancel_event(business_id, event_id)

    def get_events(self, business_id: str, start: datetime, end: datetime) -> list[dict]:
        """Get all events from Google Calendar for the given time range."""
        creds = load_creds(business_id)
        if not creds:
            return []
        
        service = build_service(creds)
        cal_id = os.getenv("GOOGLE_CALENDAR_ID", "primary")
        
        # Normalize window to UTC
        if start.tzinfo is None:
            start_utc = start.replace(tzinfo=timezone.utc)
        else:
            start_utc = start.astimezone(timezone.utc)
        if end.tzinfo is None:
            end_utc = end.replace(tzinfo=timezone.utc)
        else:
            end_utc = end.astimezone(timezone.utc)

        # Get events from calendar
        events_result = service.events().list(
            calendarId=cal_id,
            timeMin=start_utc.isoformat(),
            timeMax=end_utc.isoformat(),
            singleEvents=True,
            orderBy='startTime'
        ).execute()
        
        return events_result.get('items', [])

    def is_free(self, business_id: str, start: datetime, end: datetime, tz: str) -> bool:
        """Return True if the interval [start, end) does NOT overlap any busy interval across
        all calendars specified by GOOGLE_FREEBUSY_CAL_IDS (names or IDs supported)."""
        creds = load_creds(business_id)
        if not creds:
            return False
        service = build_service(creds)

        ids_env = os.getenv("GOOGLE_FREEBUSY_CAL_IDS")
        if ids_env:
            cal_ids = [c.strip() for c in ids_env.split(",") if c.strip()]
        else:
            cal_ids = [os.getenv("GOOGLE_CALENDAR_ID", "primary"), "primary"]
        cal_ids = _resolve_calendar_ids(service, cal_ids)

        # Normalize window to UTC
        if start.tzinfo is None:
            start_utc = start.replace(tzinfo=timezone.utc)
        else:
            start_utc = start.astimezone(timezone.utc)
        if end.tzinfo is None:
            end_utc = end.replace(tzinfo=timezone.utc)
        else:
            end_utc = end.astimezone(timezone.utc)

        body = {
            "timeMin": start_utc.isoformat(),
            "timeMax": end_utc.isoformat(),
            "items": [{"id": cid} for cid in cal_ids],
        }
        fb = service.freebusy().query(body=body).execute()

        for cid in cal_ids:
            for b in fb["calendars"].get(cid, {}).get("busy", []):
                bs = datetime.fromisoformat(b["start"].replace("Z", "+00:00")).astimezone(timezone.utc)
                be = datetime.fromisoformat(b["end"].replace("Z", "+00:00")).astimezone(timezone.utc)
                if not (end_utc <= bs or be <= start_utc):
                    print(f"[GA] is_free: conflict on {cid} with {bs}–{be}", flush=True)
                    return False
        print("[GA] is_free: free", flush=True)
        return True
