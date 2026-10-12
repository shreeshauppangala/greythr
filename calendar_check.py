from datetime import datetime, date
from typing import List, Optional, Tuple, Dict, Any
import re
import config
from notifier import logger


def is_weekend(d: Optional[date] = None) -> bool:
    """Check if given date (or today) is Saturday (5) or Sunday (6)."""
    check_date = d or date.today()
    return check_date.weekday() in (5, 6)


def get_custom_holidays() -> List[date]:
    """Parse CUSTOM_HOLIDAYS from environment/config."""
    raw = config.get_custom_holidays_str()
    if not raw:
        return []

    holidays = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            # Expected YYYY-MM-DD
            dt = datetime.strptime(item, "%Y-%m-%d").date()
            holidays.append(dt)
        except ValueError:
            logger.warning(f"Could not parse custom holiday '{item}'. Expected format YYYY-MM-DD.")
    return holidays


def parse_date_str(date_str: str) -> Optional[date]:
    """Attempt parsing multiple common date formats found in greytHR."""
    date_str = date_str.strip()
    # Normalize multiple whitespaces
    date_str = re.sub(r"\s+", " ", date_str)

    formats = [
        "%d %b %Y",       # 12 Oct 2026
        "%d %B %Y",       # 12 October 2026
        "%Y-%m-%d",       # 2026-10-12
        "%d-%m-%Y",       # 12-10-2026
        "%d/%m/%Y",       # 12/10/2026
        "%b %d, %Y",      # Oct 12, 2026
        "%B %d, %Y",      # October 12, 2026
        "%d-%b-%Y",       # 12-Oct-2026
    ]

    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt).date()
        except ValueError:
            continue

    # Attempt parsing without year (assuming current year)
    formats_no_year = [
        "%d %b",          # 12 Oct
        "%d %B",          # 12 October
        "%b %d",          # Oct 12
    ]
    curr_year = date.today().year
    for fmt in formats_no_year:
        try:
            parsed = datetime.strptime(date_str, fmt).date()
            return parsed.replace(year=curr_year)
        except ValueError:
            continue

    return None


def is_today_in_range(start_str: str, end_str: Optional[str] = None, target_date: Optional[date] = None) -> bool:
    """Check if target_date falls within start_date and end_date."""
    today = target_date or date.today()
    start = parse_date_str(start_str)
    if not start:
        return False

    end = parse_date_str(end_str) if end_str else start
    if not end:
        end = start

    return start <= today <= end


def parse_time_on_today(time_str: str) -> Optional[datetime]:
    """Parse time string like '09:30 AM', '9:15 AM', '18:30', '9:30' into datetime for today."""
    if not time_str:
        return None
    time_str = time_str.strip()
    time_str = re.sub(r"\s+", " ", time_str)
    today = date.today()

    formats = [
        "%I:%M %p",
        "%I:%M%p",
        "%H:%M",
        "%I:%M:%S %p",
        "%H:%M:%S",
    ]
    for fmt in formats:
        try:
            t = datetime.strptime(time_str, fmt).time()
            return datetime.combine(today, t)
        except ValueError:
            continue
    return None


def format_hours_minutes(seconds: float) -> str:
    """Format seconds into 'Xh Ym' string."""
    if seconds < 0:
        seconds = 0
    total_minutes = int(seconds // 60)
    hours = total_minutes // 60
    mins = total_minutes % 60
    return f"{hours}h {mins:02d}m"


def calculate_worked_seconds_from_swipes(
    swipes: List[dict],
    is_currently_signed_in: bool,
    now_dt: Optional[datetime] = None,
) -> Tuple[float, Optional[str], Optional[str]]:
    """
    Calculate total working seconds by accumulating paired (IN -> OUT) swipe intervals for today.
    If the employee is currently signed in, also includes elapsed time from the latest active IN to now.

    swipes is a list of dicts:
        [{"time": "17:01:33", "direction": "IN", "door": "-"}]

    Returns:
        (total_worked_seconds, first_in_display_str, last_out_display_str)
    """
    now = now_dt or datetime.now()
    if not swipes:
        return 0.0, None, None

    parsed = []
    for s in swipes:
        t_str = str(s.get("time", "")).strip()
        direction = str(s.get("direction", "")).upper().strip()
        dt = parse_time_on_today(t_str)
        if dt:
            parsed.append({
                "dt": dt,
                "direction": direction,
                "door": s.get("door", "-"),
                "time_str": t_str,
            })

    if not parsed:
        return 0.0, None, None

    # Sort chronologically (earliest to latest)
    parsed.sort(key=lambda x: x["dt"])

    first_in_dt = None
    last_out_dt = None
    total_seconds = 0.0
    current_in_dt = None

    for s in parsed:
        direction = s["direction"]
        dt = s["dt"]

        if "IN" in direction and "OUT" not in direction:
            if first_in_dt is None:
                first_in_dt = dt
            if current_in_dt is None:
                current_in_dt = dt
            # If already in, keep earlier IN
        elif "OUT" in direction:
            last_out_dt = dt
            if current_in_dt is not None:
                duration = (dt - current_in_dt).total_seconds()
                if duration > 0:
                    total_seconds += duration
                current_in_dt = None

    # If employee is currently signed in, add time from the active IN session up to now
    if is_currently_signed_in:
        if current_in_dt is not None:
            active_duration = (now - current_in_dt).total_seconds()
            if active_duration > 0:
                total_seconds += active_duration
        elif parsed:
            # If UI says signed in, but latest swipe wasn't marked IN, use latest swipe time
            latest_dt = parsed[-1]["dt"]
            if now > latest_dt:
                total_seconds += (now - latest_dt).total_seconds()

    first_in_str = first_in_dt.strftime("%I:%M %p") if first_in_dt else None
    last_out_str = last_out_dt.strftime("%I:%M %p") if last_out_dt else None

    return max(0.0, total_seconds), first_in_str, last_out_str


def calculate_worked_seconds(
    first_in_str: Optional[str],
    last_out_str: Optional[str],
    is_currently_signed_in: bool,
    now_dt: Optional[datetime] = None,
) -> float:
    """
    Fallback calculation of total seconds worked so far today from first_in / last_out strings.
    """
    now = now_dt or datetime.now()
    if not first_in_str:
        return 0.0

    in_dt = parse_time_on_today(first_in_str)
    if not in_dt:
        return 0.0

    # If currently signed in, elapsed time is from First In until Now
    if is_currently_signed_in:
        elapsed = (now - in_dt).total_seconds()
        return max(0.0, elapsed)

    # If currently signed out:
    if last_out_str:
        out_dt = parse_time_on_today(last_out_str)
        if out_dt and out_dt >= in_dt:
            return max(0.0, (out_dt - in_dt).total_seconds())

    return 0.0

