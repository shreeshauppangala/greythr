from datetime import datetime, date
from typing import List, Optional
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
