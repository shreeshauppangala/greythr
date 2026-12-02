import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import config

LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"
SWIPE_IN_LABEL = "com.greythr.swipein"
SWIPE_OUT_LABEL = "com.greythr.swipeout"
SWIPE_IN_PLIST = LAUNCH_AGENTS_DIR / f"{SWIPE_IN_LABEL}.plist"
SWIPE_OUT_PLIST = LAUNCH_AGENTS_DIR / f"{SWIPE_OUT_LABEL}.plist"


def parse_time(time_str: str) -> tuple[int, int]:
    """Parse HH:MM string into (hour, minute)."""
    try:
        parts = time_str.strip().split(":")
        h = int(parts[0])
        m = int(parts[1])
        if not (0 <= h <= 23 and 0 <= m <= 59):
            raise ValueError
        return h, m
    except Exception:
        raise ValueError(f"Invalid time format '{time_str}'. Expected HH:MM in 24-hr format (e.g., 09:30).")


def build_plist_content(label: str, action: str, hour: int, minute: int) -> str:
    python_bin = config.BASE_DIR / ".venv" / "bin" / "python3"
    if not python_bin.exists():
        python_bin = Path(sys.executable)

    script_path = config.BASE_DIR / "swipe.py"
    log_out = config.LOGS_DIR / f"{label}.log"
    log_err = config.LOGS_DIR / f"{label}.err"

    # Weekdays Monday (1) to Friday (5)
    calendar_intervals = ""
    for weekday in range(1, 6):
        calendar_intervals += f"""        <dict>
            <key>Weekday</key>
            <integer>{weekday}</integer>
            <key>Hour</key>
            <integer>{hour}</integer>
            <key>Minute</key>
            <integer>{minute}</integer>
        </dict>\n"""

    # Note: Wrapped with /usr/bin/caffeinate -dimsu so macOS stays awake with lid closed
    # until swipe execution and modal handling finish completely.
    # Redirect via /bin/sh with '>' and '2>' so each scheduled run overwrites log files
    # instead of launchd's default append behavior.
    shell_cmd = (
        f"exec /usr/bin/caffeinate -dimsu "
        f"{shlex.quote(str(python_bin))} {shlex.quote(str(script_path))} {shlex.quote(action)} "
        f"> {shlex.quote(str(log_out))} 2> {shlex.quote(str(log_err))}"
    )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{label}</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/sh</string>
        <string>-c</string>
        <string>{xml_escape(shell_cmd)}</string>
    </array>
    <key>WorkingDirectory</key>
    <string>{config.BASE_DIR}</string>
    <key>StartCalendarInterval</key>
    <array>
{calendar_intervals.rstrip()}
    </array>
    <key>StandardOutPath</key>
    <string>{log_out}</string>
    <key>StandardErrorPath</key>
    <string>{log_err}</string>
    <key>RunAtLoad</key>
    <false/>
</dict>
</plist>
"""


def compute_wake_time(time_str: str, offset_mins: int = 0) -> str:
    """Subtract offset_mins from HH:MM string and return HH:MM:SS."""
    h, m = parse_time(time_str)
    total_mins = h * 60 + m - offset_mins
    if total_mins < 0:
        total_mins += 24 * 60
    wh = total_mins // 60
    wm = total_mins % 60
    return f"{wh:02d}:{wm:02d}:00"


def setup_rtc_wake(in_time_str: str, out_time_str: str):
    """
    Configure hardware Real-Time Clock (RTC) wake timers in macOS using pmset.
    Enables your Mac to wake up automatically from sleep even when the lid is closed.
    """
    # Align hardware wake with the LaunchAgent minute (offset_mins=0); lid-closed
    # DarkWakes last only ~5-10s before sleeping again, so waking minutes earlier
    # lets macOS return to sleep before launchd's StartCalendarInterval fires.
    wake_in = compute_wake_time(in_time_str, offset_mins=0)
    wake_out = compute_wake_time(out_time_str, offset_mins=0)

    is_root = os.geteuid() == 0

    print("\n⏰ Configuring macOS Hardware RTC Wake Timers (Lid-Closed Waking)...")
    print(f"   • Morning Shift: {in_time_str}  -> Hardware Wake set to: {wake_in} (Mon-Fri)")
    print(f"   • Evening Shift: {out_time_str} -> Hardware Wake set to: {wake_out} (Mon-Fri)")

    # Morning recurring wake command
    cmd_repeat = ["pmset", "repeat", "wakeorpoweron", "MTWRF", wake_in]

    if is_root:
        res = subprocess.run(cmd_repeat, capture_output=True, text=True)
        if res.returncode == 0:
            print(f"✅ Recurring morning wake scheduled successfully: {wake_in} (MTWRF)")
        else:
            print(f"⚠️  pmset repeat returned: {res.stderr.strip()}")

        # Schedule upcoming evening wakes for next 14 weekdays
        from datetime import datetime, timedelta
        now = datetime.now()
        scheduled_count = 0
        for day_offset in range(14):
            dt = now + timedelta(days=day_offset)
            if dt.weekday() < 5:  # Monday to Friday
                date_str = dt.strftime("%m/%d/%y")
                out_wake_dt = f"{date_str} {wake_out}"
                sched_cmd = ["pmset", "schedule", "wake", out_wake_dt]
                s_res = subprocess.run(sched_cmd, capture_output=True, text=True)
                if s_res.returncode == 0:
                    scheduled_count += 1
        print(f"✅ Scheduled evening hardware wakes for next {scheduled_count} weekdays at {wake_out}.\n")
    else:
        print("\n🔒 Hardware power scheduling requires administrator (sudo) privileges.")
        print("To activate automated morning & evening RTC wakes for closed-lid operation, run:")
        print("\n   sudo ./run.sh schedule wake\n")
        print("💡 Note: For closed-lid operation, make sure your Mac is connected to its power adapter.")


def install_launchd(in_time_str: str, out_time_str: str):
    LAUNCH_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    in_h, in_m = parse_time(in_time_str)
    out_h, out_m = parse_time(out_time_str)

    # 1. Write plist files with caffeinate wrapper
    in_content = build_plist_content(SWIPE_IN_LABEL, "in", in_h, in_m)
    out_content = build_plist_content(SWIPE_OUT_LABEL, "out", out_h, out_m)

    SWIPE_IN_PLIST.write_text(in_content, encoding="utf-8")
    SWIPE_OUT_PLIST.write_text(out_content, encoding="utf-8")

    print(f"Created LaunchAgent plist files at: {LAUNCH_AGENTS_DIR}")

    # 2. Unload existing if loaded, then load new
    for plist_path in (SWIPE_IN_PLIST, SWIPE_OUT_PLIST):
        subprocess.run(["launchctl", "unload", str(plist_path)], check=False, stderr=subprocess.DEVNULL)
        res = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, text=True)
        if res.returncode != 0:
            print(f"⚠️  launchctl load returned {res.returncode}: {res.stderr.strip()}")

    print("\n✅ Automated schedule successfully installed into macOS LaunchAgents!")
    print(f"📅 Schedule (Monday - Friday):")
    print(f"   • Sign In:  {in_time_str} (+ up to {config.get_random_delay_max()} mins random jitter)")
    print(f"   • Sign Out: {out_time_str} (+ up to {config.get_random_delay_max()} mins random jitter)")
    print(f"   • Power Guard: Wrapped with /usr/bin/caffeinate -dimsu to prevent sleep while executing.")
    print(f"Logs: {config.LOGS_DIR}\n")

    setup_rtc_wake(in_time_str, out_time_str)


def uninstall_launchd():
    for plist_path in (SWIPE_IN_PLIST, SWIPE_OUT_PLIST):
        if plist_path.exists():
            subprocess.run(["launchctl", "unload", str(plist_path)], check=False, stderr=subprocess.DEVNULL)
            plist_path.unlink(missing_ok=True)
            print(f"Unloaded and removed {plist_path.name}")

    print("\n🗑️  Automated schedule uninstalled from macOS LaunchAgents.\n")


def check_status():
    in_installed = SWIPE_IN_PLIST.exists()
    out_installed = SWIPE_OUT_PLIST.exists()

    print("\n=== macOS Scheduled Automation Status ===")
    print(f"Swipe-In Agent  ({SWIPE_IN_LABEL}) : {'ACTIVE ✅' if in_installed else 'NOT INSTALLED ❌'}")
    print(f"Swipe-Out Agent ({SWIPE_OUT_LABEL}): {'ACTIVE ✅' if out_installed else 'NOT INSTALLED ❌'}")

    if in_installed or out_installed:
        # Check launchctl list
        res = subprocess.run(["launchctl", "list"], capture_output=True, text=True)
        in_running = SWIPE_IN_LABEL in res.stdout
        out_running = SWIPE_OUT_LABEL in res.stdout
        print(f"Loaded in launchctl:")
        print(f"   • {SWIPE_IN_LABEL}:  {'YES' if in_running else 'NO'}")
        print(f"   • {SWIPE_OUT_LABEL}: {'YES' if out_running else 'NO'}")

    # Check pmset hardware wake schedule
    print("\nHardware RTC Scheduled Wake Events (pmset):")
    try:
        p_res = subprocess.run(["pmset", "-g", "sched"], capture_output=True, text=True)
        print(p_res.stdout.strip() or "None scheduled")
    except Exception as e:
        print(f"Error querying pmset: {e}")
    print("")


def main():
    parser = argparse.ArgumentParser(
        description="Manage automated scheduling for greytHR on macOS",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "command",
        choices=["install", "uninstall", "status", "wake"],
        help="Command to run:\n"
        "  install   : Register LaunchAgents for automated weekday swipes\n"
        "  uninstall : Remove scheduled LaunchAgents\n"
        "  status    : Check current scheduler status & hardware wake events\n"
        "  wake      : Configure hardware RTC wake schedule (requires sudo)",
    )
    default_in, default_out = config.get_shift_timings()
    parser.add_argument(
        "--in-time",
        default=default_in,
        help=f"Swipe In time (HH:MM 24h format, default: {default_in})",
    )
    parser.add_argument(
        "--out-time",
        default=default_out,
        help=f"Swipe Out time (HH:MM 24h format, default: {default_out})",
    )

    args = parser.parse_args()

    if args.command == "install":
        install_launchd(args.in_time, args.out_time)
    elif args.command == "uninstall":
        uninstall_launchd()
    elif args.command == "status":
        check_status()
    elif args.command == "wake":
        setup_rtc_wake(args.in_time, args.out_time)


if __name__ == "__main__":
    main()
