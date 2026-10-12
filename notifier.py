import logging
from pathlib import Path
import platform
import smtplib
import subprocess
import sys
import threading
from datetime import datetime
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import config

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(config.LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("greythr")


def send_email_notification(
    subject: str,
    message: str,
    image_path: Path = None,
    is_failure: bool = False,
    blocking: bool = False,
):
    """
    Send an email notification via Gmail SMTP.
    - Routine success/updates: Tagged with automated headers and "[greytHR Update]" prefix for the Updates tab.
    - Failure alerts: Tagged with high urgency and "[greytHR ALERT]" prefix for the Primary tab.
    """
    sender = config.get_gmail_sender()
    app_pwd = config.get_gmail_app_password().replace(" ", "")
    recipient = config.get_notification_email()

    if not sender or not app_pwd:
        return

    def _do_send():
        try:
            msg = MIMEMultipart()
            msg["From"] = f"greytHR Bot <{sender}>"
            msg["To"] = recipient

            clean_subj = subject.replace("greytHR ", "").replace("greytHR: ", "").strip()
            if is_failure:
                # Urgent failure alert -> Lands in Primary tab
                msg["Subject"] = f"[greytHR ALERT] {clean_subj}"
                msg["X-Priority"] = "1"
                msg["Priority"] = "urgent"
                msg["Importance"] = "high"
            else:
                # Routine attendance update -> Lands in Updates tab
                msg["Subject"] = f"[greytHR Update] {clean_subj}"
                msg["Auto-Submitted"] = "auto-generated"
                msg["Precedence"] = "bulk"
                msg["X-Auto-Response-Suppress"] = "All"

            body = (
                f"{message}\n\n"
                f"Time: {datetime.now().strftime('%I:%M %p, %d %b %Y')}\n"
                f"--\n"
                f"greytHR Automated Attendance (macOS)"
            )
            msg.attach(MIMEText(body, "plain", "utf-8"))

            if image_path and Path(image_path).exists():
                try:
                    with open(image_path, "rb") as f:
                        img = MIMEImage(f.read(), name=Path(image_path).name)
                        msg.attach(img)
                except Exception as img_err:
                    logger.debug(f"Could not attach image to email: {img_err}")

            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
                server.login(sender, app_pwd)
                server.send_message(msg)

            dest_tab = "Primary (Critical Alert)" if is_failure else "Updates"
            logger.info(f"📧 Email notification sent to {recipient} [{dest_tab}]!")
        except Exception as e:
            logger.warning(f"Failed to send Gmail alert: {e}")

    if blocking:
        _do_send()
    else:
        t = threading.Thread(target=_do_send, daemon=True)
        t.start()


def send_mobile_alert(
    title: str,
    message: str,
    tags: str = "clock",
    priority: str = "default",
    image_path: Path = None,
    is_failure: bool = False,
    blocking: bool = False,
):
    """Dispatch alerts to configured mobile notification service (Gmail)."""
    failure_flag = is_failure or (priority == "high")
    send_email_notification(
        title,
        message,
        image_path=image_path,
        is_failure=failure_flag,
        blocking=blocking,
    )


def send_macos_notification(title: str, message: str, subtitle: str = ""):
    """Send native macOS desktop notification using osascript."""
    if not config.should_notify():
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
    send_mobile_alert(
        f"Swipe {action.upper()} Successful ✅",
        msg,
        tags="white_check_mark",
        image_path=config.LAST_SCREENSHOT if config.LAST_SCREENSHOT.exists() else None,
        is_failure=False,
    )


def notify_failure(action: str, error_msg: str):
    now_str = datetime.now().strftime("%I:%M %p")
    title = "greytHR Attendance Alert"
    subtitle = f"Swipe {action.upper()} FAILED ❌"
    msg = f"{error_msg} ({now_str})"
    logger.error(f"FAILURE: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(
        f"Swipe {action.upper()} FAILED ❌",
        msg,
        tags="x",
        priority="high",
        image_path=config.LAST_SCREENSHOT if config.LAST_SCREENSHOT.exists() else None,
        is_failure=True,
    )


def notify_info(title: str, msg: str):
    logger.info(f"{title}: {msg}")
    send_macos_notification("greytHR Attendance", msg, title)
    send_mobile_alert(f"greytHR: {title}", msg, tags="information_source")


def notify_skipped(action: str, reason: str):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped 🏖️"
    msg = f"{reason}"
    logger.info(f"SKIPPED: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(f"greytHR {action.upper()} Skipped 🏖️", reason, tags="beach_umbrella")


def notify_office_skipped(action: str, reason: str):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped (In Office) 🏢"
    msg = f"{reason}"
    logger.info(f"OFFICE-SKIPPED: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(f"greytHR {action.upper()} Skipped (In Office) 🏢", reason, tags="office")


def notify_session_extended(worked_str: str, needed_str: str, target_time_str: str):
    title = "greytHR Attendance"
    subtitle = "Extending Session for 8 Hours ⏳"
    msg = f"Worked: {worked_str}. Extending by {needed_str}. Signing out at {target_time_str}."
    logger.info(f"EXTENDED: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert("greytHR 8-Hour Rule: Extending Session ⏳", msg, tags="hourglass")


def notify_session_compensated(worked_str: str, needed_str: str, target_time_str: str):
    title = "greytHR Attendance"
    subtitle = "Re-Signing In to Complete 8h 🏢➡️💻"
    msg = f"Office time was {worked_str}. Signed in to complete {needed_str}. Target: {target_time_str}."
    logger.info(f"COMPENSATING: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert("greytHR 8-Hour Rule: Compensating Session 🏢➡️💻", msg, tags="repeat")


if __name__ == "__main__":
    gmail_sender = config.get_gmail_sender()
    gmail_pwd = config.get_gmail_app_password()
    recipient = config.get_notification_email()

    print("\n=== Testing Mobile Email Notifications ===")

    if gmail_sender and gmail_pwd:
        is_test_failure = len(sys.argv) > 1 and sys.argv[1].lower() in ("fail", "failure", "alert")
        if is_test_failure:
            print(f"📧 Sending test CRITICAL ALERT ([greytHR ALERT]) to {recipient}...")
            send_email_notification(
                "Swipe Test FAILED ❌",
                "⚠️ This is a test failure alert. It is tagged with High Priority for your Primary tab.",
                is_failure=True,
                blocking=True,
            )
        else:
            print(f"📧 Sending test ROUTINE UPDATE ([greytHR Update]) to {recipient}...")
            send_email_notification(
                "Swipe Test Successful ✅",
                "👋 This is a routine swipe update. Tagged with automated headers for your Updates tab.",
                image_path=config.LAST_SCREENSHOT if config.LAST_SCREENSHOT.exists() else None,
                is_failure=False,
                blocking=True,
            )
        print("Done! Check your mobile phone (Gmail app).\n")
    else:
        print("Gmail notification is not configured in .env yet.")
        print("To enable mobile email alerts:")
        print("  1. Generate an App Password at: https://myaccount.google.com/apppasswords")
        print("  2. Add GMAIL_SENDER and GMAIL_APP_PASSWORD to your .env file.\n")

