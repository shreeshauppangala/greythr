import html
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


def build_html_email(
    subject: str,
    message: str,
    is_failure: bool = False,
    status_dict: dict = None,
    error_details: str = "",
    recent_logs: str = "",
    has_image: bool = False,
) -> str:
    """Build an ultra-modern, beautiful, and fancy HTML email template."""
    now_str = datetime.now().strftime("%I:%M %p, %d %b %Y")
    clean_subj = html.escape(subject.replace("greytHR ", "").replace("greytHR: ", "").strip())

    if is_failure:
        # Theme: Vibrant Crimson / Coral Gradient
        header_gradient = "linear-gradient(135deg, #e11d48 0%, #dc2626 50%, #b91c1c 100%)"
        hero_icon = "⚠️"
        hero_badge_bg = "rgba(255, 255, 255, 0.22)"
        hero_title = "greytHR Attendance Alert"
        hero_subtitle = clean_subj

        err_text = html.escape(error_details or message or "An error occurred during attendance automation.")
        main_content = f"""
        <div style="background-color: #fff1f2; border: 1px solid #fecdd3; border-left: 5px solid #e11d48; border-radius: 12px; padding: 18px 20px; margin-bottom: 24px;">
            <div style="font-size: 11px; font-weight: 800; color: #be123c; text-transform: uppercase; letter-spacing: 0.8px; margin-bottom: 6px;">⚠️ Exception Detected</div>
            <div style="color: #9f1239; font-size: 14px; font-weight: 600; line-height: 1.5; font-family: ui-monospace, Menlo, Consolas, monospace;">{err_text}</div>
        </div>
        """

        if recent_logs:
            escaped_logs = html.escape(recent_logs)
            main_content += f"""
            <div style="background-color: #111827; border: 1px solid #374151; border-radius: 12px; overflow: hidden; margin-bottom: 24px; box-shadow: 0 4px 15px rgba(0,0,0,0.12);">
                <div style="background-color: #1f2937; padding: 10px 16px; border-bottom: 1px solid #374151;">
                    <span style="display: inline-block; width: 10px; height: 10px; border-radius: 50%; background-color: #ef4444; margin-right: 6px;"></span>
                    <span style="display: inline-block; width: 10px; height: 10px; border-radius: 50%; background-color: #f59e0b; margin-right: 6px;"></span>
                    <span style="display: inline-block; width: 10px; height: 10px; border-radius: 50%; background-color: #10b981; margin-right: 12px;"></span>
                    <span style="color: #9ca3af; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 11px; font-weight: 700; letter-spacing: 0.5px;">DIAGNOSTIC LOGS (DEBUG TRACE)</span>
                </div>
                <div style="padding: 14px; overflow-x: auto;">
                    <pre style="margin: 0; color: #67e8f9; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 11px; line-height: 1.6; white-space: pre-wrap; word-break: break-all;">{escaped_logs}</pre>
                </div>
            </div>
            """

        main_content += """
        <div style="background-color: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 12px; padding: 14px 18px; font-size: 13px; color: #475569; margin-bottom: 24px;">
            💡 <strong>Next Steps:</strong> Inspect the screenshot below or check portal status at <a href="https://pacewisdom.greythr.com" style="color: #2563eb; text-decoration: none; font-weight: 600;">greytHR Portal</a>.
        </div>
        """

    else:
        # Theme: Vibrant Emerald / Cyan / Indigo Modern Success
        header_gradient = "linear-gradient(135deg, #059669 0%, #0d9488 50%, #0284c7 100%)"
        hero_icon = "✅"
        hero_badge_bg = "rgba(255, 255, 255, 0.22)"
        hero_title = "greytHR Attendance Update"
        hero_subtitle = clean_subj

        # Clean headline message
        escaped_msg = html.escape(message.split("===")[0].strip()) if "===" in message else html.escape(message.strip())
        main_content = f"""
        <div style="background: linear-gradient(135deg, #ecfdf5 0%, #f0fdf4 100%); border: 1px solid #bbf7d0; border-radius: 12px; padding: 16px 20px; margin-bottom: 24px; color: #166534; font-size: 14px; font-weight: 600;">
            ✨ {escaped_msg}
        </div>
        """

        # Status Table / Metrics
        if status_dict:
            curr_status = html.escape(status_dict.get("status") or ("SIGNED IN ✅" if status_dict.get("is_signed_in") else "SIGNED OUT ⚪"))
            first_in = html.escape(str(status_dict.get("first_in", "--")))
            last_out = html.escape(str(status_dict.get("last_out", "--")))
            worked_str = html.escape(str(status_dict.get("hours_worked", "--")))
            deficit_str = html.escape(str(status_dict.get("hours_deficit") or status_dict.get("remaining") or ""))
            loc_str = html.escape(str(status_dict.get("location", "Work from Home")))
            cal_str = html.escape(str(status_dict.get("calendar") or status_dict.get("off_reason") or "Normal Working Day 💼"))
            bio_str = html.escape(str(status_dict.get("biometric") or status_dict.get("biometric_details") or ""))

            def make_row(icon, label, value, subval="", badge_color=""):
                badge_style = ""
                if badge_color == "green":
                    badge_style = "background-color: #dcfce7; color: #15803d; border: 1px solid #86efac; padding: 4px 12px; border-radius: 9999px; font-weight: 700; font-size: 13px;"
                elif badge_color == "blue":
                    badge_style = "background-color: #eff6ff; color: #1d4ed8; border: 1px solid #bfdbfe; padding: 4px 12px; border-radius: 8px; font-weight: 600; font-size: 13px;"
                elif badge_color == "slate":
                    badge_style = "background-color: #f8fafc; color: #475569; border: 1px solid #e2e8f0; padding: 4px 12px; border-radius: 8px; font-weight: 600; font-size: 13px;"
                elif badge_color == "amber":
                    badge_style = "background-color: #fef3c7; color: #b45309; border: 1px solid #fde68a; padding: 4px 12px; border-radius: 8px; font-weight: 600; font-size: 13px;"

                val_html = f'<span style="{badge_style}">{value}</span>' if badge_style else f'<span style="font-weight: 700; color: #0f172a; font-size: 14px;">{value}</span>'
                sub_html = f'<div style="font-size: 12px; color: #64748b; margin-top: 2px;">{subval}</div>' if subval else ""

                return f"""
                <tr>
                    <td style="padding: 12px 14px; border-bottom: 1px solid #f1f5f9; color: #64748b; font-size: 13px; font-weight: 600; width: 40%; vertical-align: middle;">
                        <span style="margin-right: 6px;">{icon}</span> {label}
                    </td>
                    <td style="padding: 12px 14px; border-bottom: 1px solid #f1f5f9; width: 60%; vertical-align: middle;">
                        {val_html}
                        {sub_html}
                    </td>
                </tr>
                """

            rows = [
                make_row("📌", "Attendance Status", curr_status, badge_color="green"),
                make_row("🕒", "First In Today", first_in),
                make_row("🏁", "Last Out Today", last_out),
                make_row("⏱️", "Hours Worked", worked_str, deficit_str),
                make_row("📍", "Work Location", loc_str, badge_color="blue"),
                make_row("📅", "Calendar / Leave", cal_str, badge_color="slate"),
            ]
            if bio_str and bio_str != "None (Remote)":
                rows.append(make_row("🏢", "Office Biometric", bio_str, badge_color="amber"))

            main_content += f"""
            <div style="background-color: #ffffff; border: 1px solid #e2e8f0; border-radius: 14px; overflow: hidden; margin-bottom: 24px; box-shadow: 0 4px 15px rgba(0,0,0,0.03);">
                <div style="background: linear-gradient(135deg, #f8fafc 0%, #f1f5f9 100%); padding: 12px 18px; border-bottom: 1px solid #e2e8f0; font-size: 12px; font-weight: 700; color: #475569; text-transform: uppercase; letter-spacing: 0.6px;">
                    📊 Attendance Metrics
                </div>
                <table style="width: 100%; border-collapse: collapse; text-align: left;">
                    {"".join(rows)}
                </table>
            </div>
            """

    # Embedded Screenshot Snapshot
    if has_image:
        main_content += """
        <div style="border: 1px solid #e2e8f0; border-radius: 14px; overflow: hidden; background-color: #ffffff; margin-bottom: 24px; box-shadow: 0 4px 15px rgba(0,0,0,0.04);">
            <div style="background-color: #f8fafc; padding: 11px 16px; font-size: 12px; font-weight: 700; color: #475569; letter-spacing: 0.5px; border-bottom: 1px solid #e2e8f0;">
                📸 PORTAL SNAPSHOT AT EXECUTION
            </div>
            <div style="padding: 16px; text-align: center; background-color: #f8fafc;">
                <img src="cid:screenshot_img" style="max-width: 100%; height: auto; border-radius: 10px; box-shadow: 0 6px 20px rgba(0,0,0,0.1); border: 1px solid #cbd5e1;" alt="Portal Snapshot" />
            </div>
        </div>
        """

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{clean_subj}</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f1f5f9; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased; color: #1e293b;">
    <div style="background-color: #f1f5f9; padding: 32px 12px;">
        <div style="max-width: 580px; margin: 0 auto; background-color: #ffffff; border-radius: 18px; overflow: hidden; box-shadow: 0 10px 35px rgba(0,0,0,0.07); border: 1px solid #e2e8f0;">
            
            <!-- Hero Header -->
            <div style="background: {header_gradient}; padding: 36px 24px; text-align: center; color: #ffffff;">
                <div style="display: inline-block; width: 64px; height: 64px; line-height: 64px; border-radius: 50%; background: {hero_badge_bg}; backdrop-filter: blur(10px); font-size: 30px; margin-bottom: 12px; box-shadow: 0 4px 15px rgba(0,0,0,0.15); border: 1px solid rgba(255,255,255,0.3);">
                    {hero_icon}
                </div>
                <h1 style="margin: 0; font-size: 22px; font-weight: 800; letter-spacing: -0.5px; color: #ffffff;">{hero_title}</h1>
                <p style="margin: 6px 0 0; font-size: 14px; color: rgba(255, 255, 255, 0.92); font-weight: 500;">{hero_subtitle}</p>
            </div>

            <!-- Content Area -->
            <div style="padding: 26px 22px;">
                {main_content}
            </div>

            <!-- Footer -->
            <div style="background-color: #f8fafc; padding: 18px 22px; text-align: center; border-top: 1px solid #e2e8f0; font-size: 12px; color: #94a3b8;">
                <div style="font-weight: 600; color: #64748b; margin-bottom: 4px;">greytHR Automated Attendance • macOS</div>
                <div>🕒 {now_str}</div>
            </div>

        </div>
    </div>
</body>
</html>
"""


def send_email_notification(
    subject: str,
    message: str,
    image_path: Path = None,
    is_failure: bool = False,
    blocking: bool = True,
    status_dict: dict = None,
    error_details: str = "",
):
    """
    Send an email notification via Gmail SMTP.
    Renders both a rich, fancy HTML email (with gradients, status badges, and embedded screenshot)
    and clean plain-text fallback.
    """
    sender = config.get_gmail_sender()
    app_pwd = config.get_gmail_app_password().replace(" ", "")
    recipient = config.get_notification_email()

    if not sender or not app_pwd:
        return

    def _do_send():
        try:
            msg = MIMEMultipart("related")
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

            recent_logs = ""
            if is_failure:
                msg["Subject"] = f"[greytHR ALERT] {clean_subj}"
                recent_logs = get_recent_logs(35)
                plain_body = (
                    f"⚠️ greytHR Attendance Alert\n"
                    f"{clean_subj}\n\n"
                    f"Error: {error_details or message}\n\n"
                    f"--- Diagnostic Logs ---\n{recent_logs}\n\n"
                    f"Time: {datetime.now().strftime('%I:%M %p, %d %b %Y')}\n"
                    f"--\ngreytHR Automated Attendance (macOS)"
                )
            else:
                msg["Subject"] = f"greytHR: {clean_subj}"
                plain_body = (
                    f"{message}\n\n"
                    f"Time: {datetime.now().strftime('%I:%M %p, %d %b %Y')}\n"
                    f"--\ngreytHR Automated Attendance (macOS)"
                )

            # Build multipart/alternative (Plain + Fancy HTML)
            alt_part = MIMEMultipart("alternative")
            msg.attach(alt_part)
            alt_part.attach(MIMEText(plain_body, "plain", "utf-8"))

            has_img = bool(image_path and Path(image_path).exists())
            html_content = build_html_email(
                subject=clean_subj,
                message=message,
                is_failure=is_failure,
                status_dict=status_dict,
                error_details=error_details,
                recent_logs=recent_logs,
                has_image=has_img,
            )
            alt_part.attach(MIMEText(html_content, "html", "utf-8"))

            # Inline embedded screenshot
            if has_img:
                try:
                    with open(image_path, "rb") as f:
                        img = MIMEImage(f.read(), name=Path(image_path).name)
                        img.add_header("Content-ID", "<screenshot_img>")
                        img.add_header("Content-Disposition", "inline", filename=Path(image_path).name)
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
    status_dict: dict = None,
    error_details: str = "",
):
    """Dispatch alerts to configured mobile notification service (Gmail)."""
    failure_flag = is_failure or (priority == "high")
    send_email_notification(
        title,
        message,
        image_path=image_path,
        is_failure=failure_flag,
        blocking=blocking,
        status_dict=status_dict,
        error_details=error_details,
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
        status_dict=status,
    )


def notify_failure(action: str, error_msg: str):
    now_str = datetime.now().strftime("%I:%M %p")
    title = "greytHR Attendance Alert"
    subtitle = f"Swipe {action.upper()} FAILED ❌"
    desktop_msg = f"{error_msg} ({now_str})"

    logger.error(f"FAILURE: {subtitle} - {error_msg}")
    send_macos_notification(title, desktop_msg, subtitle)
    send_mobile_alert(
        f"Swipe {action.upper()} FAILED ❌",
        error_msg,
        tags="x",
        priority="high",
        image_path=config.LAST_SCREENSHOT if config.LAST_SCREENSHOT.exists() else None,
        is_failure=True,
        error_details=error_msg,
    )


def notify_status(status_dict: dict):
    """Send current attendance status with fancy styling."""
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
        status_dict=status_dict,
    )


def notify_info(title: str, msg: str, status: dict = None):
    logger.info(f"{title}: {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification("greytHR Attendance", msg, title)
    send_mobile_alert(f"greytHR: {title}", email_msg, tags="information_source", status_dict=status)


def notify_skipped(action: str, reason: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped 🏖️"
    msg = f"{reason}"
    logger.info(f"SKIPPED: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(f"greytHR {action.upper()} Skipped 🏖️", email_msg, tags="beach_umbrella", status_dict=status)


def notify_office_skipped(action: str, reason: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = f"Swipe {action.upper()} Skipped (In Office) 🏢"
    msg = f"{reason}"
    logger.info(f"OFFICE-SKIPPED: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert(f"greytHR {action.upper()} Skipped (In Office) 🏢", email_msg, tags="office", status_dict=status)


def notify_session_extended(worked_str: str, needed_str: str, target_time_str: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = "Extending Session for 8 Hours ⏳"
    msg = f"Worked: {worked_str}. Extending by {needed_str}. Signing out at {target_time_str}."
    logger.info(f"EXTENDED: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert("greytHR 8-Hour Rule: Extending Session ⏳", email_msg, tags="hourglass", status_dict=status)


def notify_session_compensated(worked_str: str, needed_str: str, target_time_str: str, status: dict = None):
    title = "greytHR Attendance"
    subtitle = "Re-Signing In to Complete 8h 🏢➡️💻"
    msg = f"Office time was {worked_str}. Signed in to complete {needed_str}. Target: {target_time_str}."
    logger.info(f"COMPENSATING: {subtitle} - {msg}")
    status_text = format_status_block(status)
    email_msg = f"{msg}\n\n{status_text}" if status_text else msg
    send_macos_notification(title, msg, subtitle)
    send_mobile_alert("greytHR 8-Hour Rule: Compensating Session 🏢➡️💻", email_msg, tags="repeat", status_dict=status)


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

