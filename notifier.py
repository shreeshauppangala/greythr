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
from email.utils import formatdate, make_msgid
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


def get_recent_logs(max_lines: int = 35) -> str:
    """Read recent lines from the log file for failure debugging."""
    try:
        log_path = Path(config.LOG_FILE)
        if not log_path.exists():
            return ""
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        non_empty = [ln for ln in lines if ln.strip()]
        tail = non_empty[-max_lines:]
        return "\n".join(tail)
    except Exception as e:
        return f"(Could not read log file: {e})"


def format_status_block(status: dict) -> str:
    """Format attendance status dictionary into a clean plain-text block."""
    if not status:
        return ""

    lines = ["=== Today's Attendance Status ==="]
    curr_status = status.get("status")
    if not curr_status and "is_signed_in" in status:
        curr_status = "SIGNED IN ✅" if status["is_signed_in"] else "SIGNED OUT ⚪"
    if curr_status:
        lines.append(f"• Status:           {curr_status}")
    if "first_in" in status:
        lines.append(f"• First In:         {status.get('first_in', '--')}")
    if "last_out" in status:
        lines.append(f"• Last Out:         {status.get('last_out', '--')}")
    if "hours_worked" in status:
        deficit = status.get("hours_deficit") or status.get("remaining") or ""
        def_str = f" ({deficit})" if deficit else ""
        lines.append(f"• Hours Worked:     {status.get('hours_worked', '--')}{def_str}")
    if "location" in status:
        lines.append(f"• Work Location:    {status.get('location')}")
    if "calendar" in status or "off_reason" in status:
        cal = status.get("calendar") or status.get("off_reason")
        lines.append(f"• Calendar / Leave: {cal}")
    if "biometric" in status or "biometric_details" in status:
        bio = status.get("biometric") or status.get("biometric_details")
        if bio and bio != "None (Remote)":
            lines.append(f"• Office Biometric: {bio}")
    lines.append("=================================")
    return "\n".join(lines)


def send_email_notification(
    subject: str,
    message: str,
    image_path: Path = None,
    is_failure: bool = False,
    blocking: bool = True,
):
    """
    Send an email notification via Gmail SMTP.
    - Routine success/updates: Tagged with automated headers and "[greytHR Update]" prefix for the Updates tab.
    - Failure alerts: Tagged with high urgency and "[greytHR ALERT]" prefix for the Primary tab. Includes diagnostic logs.
    """
    sender = config.get_gmail_sender()
    app_pwd = config.get_gmail_app_password().replace(" ", "")
    recipient = config.get_notification_email()

    if not sender or not app_pwd:
        return

    def _do_send():
        try:
            msg = MIMEMultipart()
            msg["Date"] = formatdate(localtime=True)
            msg["Message-ID"] = make_msgid(domain="gmail.com")
            msg["From"] = f"greytHR Attendance <{sender}>"
            msg["To"] = recipient
            msg["Reply-To"] = sender

            clean_subj = subject.replace("greytHR ", "").replace("greytHR: ", "").strip()

            # High Priority / Important headers (RFC 2076 & RFC 4021)
            msg["Importance"] = "High"
            msg["X-Priority"] = "1 (Highest)"
            msg["Priority"] = "urgent"
            msg["X-MSMail-Priority"] = "High"
            msg["X-Message-Flag"] = "Important Alert"

            if is_failure:
                # Urgent failure alert
                msg["Subject"] = f"[greytHR ALERT] {clean_subj}"

                log_content = ""
                if "Diagnostic Logs" not in message:
                    logs_tail = get_recent_logs(35)
                    if logs_tail:
                        log_content = (
                            f"\n\n========================================\n"
                            f"Diagnostic Logs (Recent Activity):\n"
                            f"========================================\n"
                            f"{logs_tail}\n"
                            f"========================================"
                        )
                body = (
                    f"{message}{log_content}\n\n"
                    f"Time: {datetime.now().strftime('%I:%M %p, %d %b %Y')}\n"
                    f"--\n"
                    f"greytHR Automated Attendance (macOS)"
                )
            else:
                # Routine attendance update -> Lands in Primary tab
                msg["Subject"] = f"greytHR: {clean_subj}"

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

            dest_label = "ALERT" if is_failure else "Update"
            logger.info(f"📧 Email notification sent to {recipient} [{dest_label} - Primary / High Priority]!")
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
    blocking: bool = True,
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


def notify_success(action: str, details: str = "", status: dict = None):
    now_str = datetime.now().strftime("%I:%M %p, %d %b %Y")
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Successful ✅"
    msg = f"{details or 'Recorded successfully'} at {now_str}"

    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg

    logger.info(f"SUCCESS: {subtitle} - {msg}")
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(
        f"Swipe {action.upper()} Successful ✅",
        email_msg,
        tags="white_check_mark",
        image_path=config.LAST_SCREENSHOT if config.LAST_SCREENSHOT.exists() else None,
        is_failure=False,
    )


def notify_failure(action: str, error_msg: str):
    now_str = datetime.now().strftime("%I:%M %p")
    title = "greytHR Attendance Alert"
    subtitle = f"Swipe {action.upper()} FAILED ❌"
    desktop_msg = f"{error_msg} ({now_str})"

    recent_logs = get_recent_logs(35)
    log_section = ""
    if recent_logs:
        log_section = (
            f"\n\n========================================\n"
            f"Diagnostic Logs (Recent Activity):\n"
            f"========================================\n"
            f"{recent_logs}\n"
            f"========================================"
        )

    email_msg = (
        f"⚠️ Swipe {action.upper()} failed during automation.\n\n"
        f"Error Details:\n{error_msg}"
        f"{log_section}"
    )

    logger.error(f"FAILURE: {subtitle} - {error_msg}")
    send_macos_notification(title, desktop_msg, subtitle)
    send_mobile_alert(
        f"Swipe {action.upper()} FAILED ❌",
        email_msg,
        tags="x",
        priority="high",
        image_path=config.LAST_SCREENSHOT if config.LAST_SCREENSHOT.exists() else None,
        is_failure=True,
    )


def notify_status(status_dict: dict):
    """Send current attendance status to the Updates tab."""
    status_text = format_status_block(status_dict)
    curr_status = status_dict.get("status")
    if not curr_status and "is_signed_in" in status_dict:
        curr_status = "SIGNED IN ✅" if status_dict["is_signed_in"] else "SIGNED OUT ⚪"
    curr_status = curr_status or "Status Update"

    send_macos_notification("greytHR Attendance", curr_status, "Status Update")
    send_mobile_alert(
        f"Attendance Status: {curr_status}",
        status_text,
        tags="clipboard",
        image_path=config.LAST_SCREENSHOT if config.LAST_SCREENSHOT.exists() else None,
        is_failure=False,
    )


def notify_info(title: str, msg: str, status: dict = None):
    logger.info(f"{title}: {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification("greytHR Attendance", msg, title)
    send_mobile_alert(f"greytHR: {title}", email_msg, tags="information_source")


def notify_skipped(action: str, reason: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped 🏖️"
    msg = f"{reason}"
    logger.info(f"SKIPPED: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(f"greytHR {action.upper()} Skipped 🏖️", email_msg, tags="beach_umbrella")


def notify_office_skipped(action: str, reason: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped (In Office) 🏢"
    msg = f"{reason}"
    logger.info(f"OFFICE-SKIPPED: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(f"greytHR {action.upper()} Skipped (In Office) 🏢", email_msg, tags="office")


def notify_session_extended(worked_str: str, needed_str: str, target_time_str: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = "Extending Session for 8 Hours ⏳"
    msg = f"Worked: {worked_str}. Extending by {needed_str}. Signing out at {target_time_str}."
    logger.info(f"EXTENDED: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert("greytHR 8-Hour Rule: Extending Session ⏳", email_msg, tags="hourglass")


def notify_session_compensated(worked_str: str, needed_str: str, target_time_str: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = "Re-Signing In to Complete 8h 🏢➡️💻"
    msg = f"Office time was {worked_str}. Signed in to complete {needed_str}. Target: {target_time_str}."
    logger.info(f"COMPENSATING: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert("greytHR 8-Hour Rule: Compensating Session 🏢➡️💻", email_msg, tags="repeat")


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
            print(f"📧 Sending test ROUTINE UPDATE (Primary tab) to {recipient}...")
            send_email_notification(
                "Swipe Test Successful ✅",
                "👋 This is a routine swipe update sent to your Primary tab with High Priority headers so your mobile phone notifies you.",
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

