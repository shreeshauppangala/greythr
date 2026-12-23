# 🕒 greytHR Attendance Swipe Automation

An automated tool to manage greytHR **Sign In** and **Sign Out** (Web Swipes) on macOS with dynamic page-load waiting, human-like random jitter, diagnostic logging, notifications, and automatic weekday scheduling.

---

## ✨ Features

- **📍 Work Location Modal Automation ("Tell us your work location.")**: Automatically detects the greytHR work location popup, selects your work location from the dropdown (default: `"Work from Home"`), fills remarks if configured, and submits the modal seamlessly.
- **⏱️ 8-Hour Minimum Work Duration & Auto-Compensation**: Ensures your total daily hours reach at least 8 hours (or your configured `MIN_WORK_HOURS`) before signing out:
  - **Session Extension**: If you are signed in and less than 8 hours have elapsed, it automatically holds and extends your session, signing out once 8 hours are completed.
  - **Early Office Exit Auto-Adjustment**: If you visited the office for e.g. 5 hours and punched out at the office biometric machine, the automation automatically signs you back in via Web in the evening to compensate the remaining 3 hours, and signs out once the full 8 hours are completed.
  - **Mac Sleep Prevention (`caffeinate`)**: Automatically keeps your Mac from sleeping during countdowns so the final sign-out triggers reliably on time.
- **🏢 Automatic In-Office Biometric Detection**: If you visit the office and swipe at the physical biometric machine (turnstiles/access readers), greytHR immediately logs the punch. The automation automatically detects that you swiped at the office and skips both automated web swipe-in and web swipe-out. **Zero setup or input required.**
- **🏖️ Automatic Holiday & Leave Detection**: Automatically checks your greytHR portal before swiping. If today is an approved/pending leave day, a company declared holiday, or a weekend, the swipe is automatically skipped with a desktop notification!
- **⏳ Dynamic Page-Load Waiting**: Uses event-driven Playwright waits (network idle, spinner clearing, and target-element visibility up to generous timeout ceilings) so runs proceed as soon as the portal is ready and keep waiting when greytHR is slow.
- **🩺 Diagnostic Failure Logging**: Captures step timings and logs a structured diagnostic snapshot on failures (sanitized URL, page title, `readyState`, visible spinners, page text snippet, HTTP 4xx/5xx or network failures, and console/JS errors) in `logs/swipe.log` and email alerts.
- **⏱️ Human-like Random Jitter**: Applies a configurable delay (e.g. 1–5 minutes) to scheduled swipes so you don't check in at the exact same second every day.
- **🔔 Native macOS Notifications**: Alerts you instantly on your screen when a swipe succeeds, fails, or is extended/compensated to complete 8 hours.
- **📱 Instant Mobile Alerts (Gmail)**: Receive instant email notifications with swipe screenshots directly on your mobile phone whenever a swipe is executed, skipped, or extended while away from your Mac.
- **📸 Visual Screenshot Verification**: Automatically captures and overwrites `logs/last_swipe.png` after every run for instant visual confirmation.
- **📅 macOS LaunchAgent Scheduling**: Native macOS background scheduling (`schedule.py`) for Monday through Friday shifts.
- **⚡ Safety Checks & Force Override**: Prevents duplicate swipes. Pass `--no-wait` or `--force` anytime you want to sign out immediately regardless of hours worked.

---

## 🚀 Quickstart

### 1. Setup Environment & Dependencies

```bash
# Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install dependencies and Playwright browser
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure Credentials

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Open `.env` and fill in your details:

```ini
# Company subdomain (e.g. "acme" or "acme.greythr.com")
GREYTHR_DOMAIN=yourcompany.greythr.com

# Your login credentials
GREYTHR_USER_ID=your_employee_id
GREYTHR_PASSWORD=your_password

# Keep true for headless execution (set to false to watch browser action)
GREYTHR_HEADLESS=true

# Random delay range in minutes (0 to disable)
RANDOM_DELAY_MAX_MINUTES=5

# Instant mobile push alerts (Gmail App Password)
GMAIL_SENDER=sender_email@gmail.com
GMAIL_APP_PASSWORD=abcd efgh ijkl mnop
NOTIFICATION_EMAIL=your_mobile_alert_email@gmail.com

# Shift timings (24-hour format HH:MM, Mon-Fri)
SWIPE_IN_TIME=09:30
SWIPE_OUT_TIME=18:30

# Work location popup ("Work from Home", "Office", "Client Location", "On-Duty")
WORK_LOCATION=Work from Home
```

---

## 💻 Usage

Use the `./run.sh` script (or run via `.venv/bin/python3 swipe.py`):

### 1. Test Login

```bash
./run.sh login
```

*(Tip: Add `--visible` if you want to watch the browser log in)*

### 2. Check Current Status

```bash
./run.sh status
```

Outputs whether you are currently signed in or out, plus saves `logs/last_swipe.png`.

### 3. Manual Swipes (Sign In / Sign Out)

```bash
# Sign In (with random jitter)
./run.sh in

# Sign In immediately (skip random delay)
./run.sh in --no-delay

# Sign Out
./run.sh out

# Sign Out immediately
./run.sh out --no-delay

# Force swipe (bypass already signed-in/out protection)
./run.sh in --force --no-delay
```

---

## ⏰ Automated Scheduling on macOS

The tool includes a scheduler using macOS native `launchd` (LaunchAgents):

### Install Weekday Schedule (Mon–Fri)

```bash
# Uses timings defined in .env (e.g. 09:30 and 18:30)
./run.sh schedule install

# Or specify custom timings
./run.sh schedule install --in-time 09:15 --out-time 18:45
```

### Check Scheduler Status

```bash
./run.sh schedule status
```

### Lid-Closed Operation (Running when Mac is Closed/Sleeping)

To make your Mac automatically wake up from sleep and run swipes even when the lid is closed:

1. **Keep Connected to Power Adapter**: Ensure your MacBook is connected to its charger (MagSafe/USB-C) on your desk.
2. **Enable Hardware RTC Wake (One-time command)**:

   ```bash
   sudo ./run.sh schedule wake
   ```

   *(Or set recurring morning wake directly: `sudo pmset repeat wakeorpoweron MTWRF 09:25:00`)*

The LaunchAgents are automatically wrapped with macOS `/usr/bin/caffeinate -dimsu`, which prevents your Mac from falling back asleep until the swipe and modal completion finish.

### Remove Scheduled Automation

```bash
./run.sh schedule uninstall
```

---

## 📁 Project Structure

```sh
greythr/
├── .env.example          # Environment variables template
├── .gitignore            # Git ignore rules (credentials, logs)
├── requirements.txt      # Python dependencies (Playwright, python-dotenv)
├── run.sh                # Main executable CLI wrapper script
├── swipe.py              # CLI entry point (in, out, status, login)
├── schedule.py           # macOS LaunchAgent & RTC wake scheduler
├── greythr.py            # Playwright automation core & modal handling
├── calendar_check.py     # Holiday/leave validation & worked hours math
├── config.py             # Environment configuration & credential loader
├── notifier.py           # Rich HTML email & macOS desktop alerts
└── logs/                 # Execution logs & verification screenshots
    ├── last_swipe.png    # Live screenshot of last browser action
    └── swipe.log         # Detailed automation execution log
```

---

## 🔍 Troubleshooting

- **Check logs:**

  ```bash
  tail -f logs/swipe.log
  ```

  On failures, `logs/swipe.log` (and failure email alerts) include a `--- Diagnostic Snapshot ---` section with the sanitized URL, page title, `readyState`, visible spinners, page text snippet, recent HTTP 4xx/5xx or network errors, and browser console/JS errors.

- **View last page screenshot:**
  Open `logs/last_swipe.png` in Finder or your editor to see what the portal looked like during the last execution.
- **Visible Debugging:**
  Run any command with `--visible` (e.g., `./run.sh in --no-delay --visible`) to open a visible browser window.
