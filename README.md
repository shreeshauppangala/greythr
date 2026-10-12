# 🕒 greytHR Attendance Swipe Automation

An automated tool to manage greytHR **Sign In** and **Sign Out** (Web Swipes) on macOS with human-like random jitter, session caching, native desktop notifications, and automatic weekday scheduling.

---

## ✨ Features

- **🏖️ Automatic Holiday & Leave Detection**: Automatically checks your greytHR portal before swiping. If today is an approved/pending leave day, a company declared holiday, or a weekend, the swipe is automatically skipped with a desktop notification!
- **🛡️ Intelligent Session Caching**: Saves authentication state to `session.json`, avoiding repetitive logins and keeping your account secure.
- **⏳ Human-like Random Jitter**: Applies a configurable delay (e.g. 1–5 minutes) to scheduled swipes so you don't check in at the exact same second every day.
- **🔔 Native macOS Notifications**: Alerts you instantly on your screen when a swipe succeeds, fails, or is skipped due to leave/holiday.
- **📸 Visual Screenshot Verification**: Automatically captures and overwrites `logs/last_swipe.png` after every run for instant visual confirmation.
- **📅 macOS LaunchAgent Scheduling**: Native macOS background scheduling (`schedule.py`) for Monday through Friday shifts.
- **⚡ Safety Checks & Force Override**: Prevents duplicate swipes (e.g. avoids swiping in if you are already signed in). Pass `--force` anytime you want to override holiday, leave, or duplicate checks.

---

## 🚀 Quickstart

### 1. Configure Credentials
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

# Native macOS notifications
NOTIFY_MACOS=true

# Shift timings (24-hour format HH:MM, Mon-Fri)
SWIPE_IN_TIME=09:30
SWIPE_OUT_TIME=18:30
```

---

## 💻 Usage

Use the `./run.sh` script (or run via `.venv/bin/python3 swipe.py`):

### 1. Test Login & Save Session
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

### Remove Scheduled Automation
```bash
./run.sh schedule uninstall
```

---

## 📁 Project Structure

```
├── .env.example       # Template environment configuration
├── .gitignore          # Ignores credentials, session, and logs
├── config.py           # Configuration loader & validator
├── notifier.py         # macOS AppleScript notifications & logger
├── greythr.py          # Playwright browser automation core
├── swipe.py            # CLI entry point (in, out, status, login)
├── schedule.py         # macOS LaunchAgent manager
├── run.sh              # Quick wrapper script
└── logs/               # Log output & last_swipe.png screenshots
```

---

## 🔍 Troubleshooting

- **Check logs:**
  ```bash
  tail -f logs/swipe.log
  ```
- **View last page screenshot:**
  Open `logs/last_swipe.png` in Finder or your editor to see what the portal looked like during the last execution.
- **Visible Debugging:**
  Run any command with `--visible` (e.g., `./run.sh in --no-delay --visible`) to open a visible browser window.
