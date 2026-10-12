import os
from pathlib import Path
from dotenv import load_dotenv

# Base directory for the project
BASE_DIR = Path(__file__).resolve().parent

# Load .env file
load_dotenv(dotenv_path=BASE_DIR / ".env")

# Directory paths
LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(exist_ok=True)
SESSION_FILE = BASE_DIR / "session.json"
LAST_SCREENSHOT = LOGS_DIR / "last_swipe.png"
LOG_FILE = LOGS_DIR / "swipe.log"


def get_base_url() -> str:
    domain = os.getenv("GREYTHR_DOMAIN", "").strip()
    if not domain:
        raise ValueError("GREYTHR_DOMAIN is not set in .env. Please configure it.")

    if not domain.startswith("http://") and not domain.startswith("https://"):
        if ".greythr.com" not in domain:
            domain = f"https://{domain}.greythr.com"
        else:
            domain = f"https://{domain}"

    # Strip trailing slash
    return domain.rstrip("/")


def get_credentials() -> tuple[str, str]:
    user_id = os.getenv("GREYTHR_USER_ID", "").strip()
    password = os.getenv("GREYTHR_PASSWORD", "").strip()
    if not user_id or not password:
        raise ValueError(
            "GREYTHR_USER_ID or GREYTHR_PASSWORD is not set in .env. Please configure them."
        )
    return user_id, password


def is_headless() -> bool:
    val = os.getenv("GREYTHR_HEADLESS", "true").strip().lower()
    return val in ("true", "1", "yes")


def get_random_delay_max() -> int:
    try:
        return int(os.getenv("RANDOM_DELAY_MAX_MINUTES", "5"))
    except ValueError:
        return 5


def should_notify() -> bool:
    val = os.getenv("NOTIFY_MACOS", "true").strip().lower()
    return val in ("true", "1", "yes")





def get_shift_timings() -> tuple[str, str]:
    in_time = os.getenv("SWIPE_IN_TIME", "09:30").strip()
    out_time = os.getenv("SWIPE_OUT_TIME", "18:30").strip()
    return in_time, out_time


def should_check_holidays_and_leaves() -> bool:
    val = os.getenv("CHECK_HOLIDAYS_AND_LEAVES", "true").strip().lower()
    return val in ("true", "1", "yes")


def get_custom_holidays_str() -> str:
    return os.getenv("CUSTOM_HOLIDAYS", "").strip()


def get_min_work_hours() -> float:
    try:
        return float(os.getenv("MIN_WORK_HOURS", "8.0").strip())
    except ValueError:
        return 8.0


def get_safety_buffer_minutes() -> int:
    try:
        return int(os.getenv("SAFETY_BUFFER_MINUTES", "3").strip())
    except ValueError:
        return 3


def should_auto_compensate() -> bool:
    val = os.getenv("AUTO_COMPENSATE_HOURS", "true").strip().lower()
    return val in ("true", "1", "yes")


def get_work_location() -> str:
    return os.getenv("WORK_LOCATION", "Work from Home").strip()


def get_work_location_remarks() -> str:
    return os.getenv("WORK_LOCATION_REMARKS", "").strip()


def get_gmail_sender() -> str:
    """Return Gmail sender address for mobile email alerts."""
    return os.getenv("GMAIL_SENDER", "").strip()


def get_gmail_app_password() -> str:
    """Return Gmail 16-character App Password."""
    return os.getenv("GMAIL_APP_PASSWORD", "").strip()


def get_notification_email() -> str:
    """Return recipient email address (defaults to sender email if not set)."""
    recipient = os.getenv("NOTIFICATION_EMAIL", "").strip()
    return recipient if recipient else get_gmail_sender()





