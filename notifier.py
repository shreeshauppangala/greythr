import logging
import platform
import subprocess
import sys
from datetime import datetime
from config import LOG_FILE, should_notify

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("greythr")


def send_macos_notification(title: str, message: str, subtitle: str = ""):
    """Send native macOS desktop notification using osascript."""
    if not should_notify():
        return

    if platform.system() != "Darwin":
        return

    try:
        # Escape double quotes
        clean_title = title.replace('"', '\\"')
        clean_msg = message.replace('"', '\\"')
        clean_subtitle = subtitle.replace('"', '\\"')

        if clean_subtitle:
            script = f'display notification "{clean_msg}" with title "{clean_title}" subtitle "{clean_subtitle}" sound name "default"'
        else:
            script = f'display notification "{clean_msg}" with title "{clean_title}" sound name "default"'

        subprocess.run(["osascript", "-e", script], check=False)
    except Exception as e:
        logger.warning(f"Failed to send macOS notification: {e}")


def notify_success(action: str, details: str = ""):
    now_str = datetime.now().strftime("%I:%M %p, %d %b %Y")
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Successful ✅"
    msg = f"{details or 'Recorded successfully'} at {now_str}"
    logger.info(f"SUCCESS: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)


def notify_failure(action: str, error_msg: str):
    now_str = datetime.now().strftime("%I:%M %p")
    title = "greytHR Attendance Alert"
    subtitle = f"Swipe {action.upper()} FAILED ❌"
    msg = f"{error_msg} ({now_str})"
    logger.error(f"FAILURE: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)


def notify_info(title: str, msg: str):
    logger.info(f"{title}: {msg}")
    send_macos_notification("greytHR Attendance", msg, title)


def notify_skipped(action: str, reason: str):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped 🏖️"
    msg = f"{reason}"
    logger.info(f"SKIPPED: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)


def notify_office_skipped(action: str, reason: str):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped (In Office) 🏢"
    msg = f"{reason}"
    logger.info(f"OFFICE-SKIPPED: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)


def notify_session_extended(worked_str: str, needed_str: str, target_time_str: str):
    title = "greytHR Attendance"
    subtitle = "Extending Session for 8 Hours ⏳"
    msg = f"Worked: {worked_str}. Extending by {needed_str}. Signing out at {target_time_str}."
    logger.info(f"EXTENDED: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)


def notify_session_compensated(worked_str: str, needed_str: str, target_time_str: str):
    title = "greytHR Attendance"
    subtitle = "Re-Signing In to Complete 8h 🏢➡️💻"
    msg = f"Office time was {worked_str}. Signed in to complete {needed_str}. Target: {target_time_str}."
    logger.info(f"COMPENSATING: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)

