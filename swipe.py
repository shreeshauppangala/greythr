import argparse
import random
import sys
import time

import config
from greythr import GreyTHRAutomation
from notifier import logger


def apply_random_delay(max_minutes: int, skip_delay: bool):
    """Add human-like jitter before executing swipe."""
    if skip_delay or max_minutes <= 0:
        return

    delay_seconds = random.randint(15, max_minutes * 60)
    minutes = delay_seconds // 60
    seconds = delay_seconds % 60
    logger.info(
        f"⏳ Random jitter enabled: Waiting {minutes}m {seconds}s before executing swipe to mimic natural timing..."
    )
    time.sleep(delay_seconds)


def main():
    parser = argparse.ArgumentParser(
        description="greytHR Attendance Swipe Automation CLI",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "action",
        choices=["in", "out", "status", "login"],
        help="Action to perform:\n"
        "  in     : Record Sign In (Swipe In)\n"
        "  out    : Record Sign Out (Swipe Out)\n"
        "  status : Check current attendance/swipe status\n"
        "  login  : Test credentials and save browser session",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force swipe even if already signed in/out, or on holiday/leave",
    )
    parser.add_argument(
        "--no-delay",
        action="store_true",
        help="Skip the random jitter delay and run immediately",
    )
    parser.add_argument(
        "--delay-minutes",
        type=int,
        default=None,
        help="Override max random delay minutes (default from .env)",
    )
    parser.add_argument(
        "--min-hours",
        type=float,
        default=None,
        help="Override minimum required work hours before sign out (default: 8.0)",
    )
    parser.add_argument(
        "--no-wait",
        action="store_true",
        help="Do not extend session or wait for 8 hours; sign out immediately",
    )
    parser.add_argument(
        "--visible",
        "--headful",
        action="store_true",
        help="Run browser visibly in a window (disables headless mode)",
    )
    parser.add_argument(
        "--notify",
        action="store_true",
        help="Send attendance status email notification to Updates tab",
    )

    args = parser.parse_args()

    # Determine headless mode
    headless = False if args.visible else None

    try:
        # Handle actions
        if args.action in ("in", "out"):
            max_delay = (
                args.delay_minutes
                if args.delay_minutes is not None
                else config.get_random_delay_max()
            )
            apply_random_delay(max_delay, args.no_delay)

            app = GreyTHRAutomation(headless=headless)
            app.swipe(
                args.action,
                force=args.force,
                no_wait=args.no_wait,
                min_hours=args.min_hours,
            )

        elif args.action == "status":
            app = GreyTHRAutomation(headless=headless)
            res = app.get_status()
            print("\n=== greytHR Attendance Status ===")
            print(f"Signed In:        {'YES ✅' if res['is_signed_in'] else 'NO ⚪'}")
            print(f"Can Sign In:      {'YES' if res['can_sign_in'] else 'NO'}")
            print(f"Can Sign Out:     {'YES' if res['can_sign_out'] else 'NO'}")
            print(f"First In:         {res.get('first_in', '--')}")
            print(f"Last Out:         {res.get('last_out', '--')}")
            print(f"Hours Worked:     {res.get('hours_worked', '--')} ({res.get('hours_deficit', '')})")
            print(f"Office Biometric: {'DETECTED 🏢 (' + res['biometric_details'] + ')' if res.get('has_biometric') else 'None (Remote 💻)'}")
            print(f"Holiday/Leave:    {'YES 🏖️ (' + res['off_reason'] + ')' if res.get('is_off') else 'Normal Working Day 💼'}")
            print(f"Details:          {res['details']}")
            print(f"Screenshot:       {res['screenshot']}\n")

            if args.notify:
                from notifier import notify_status
                notify_status(res)

        elif args.action == "login":
            logger.info("Testing login credentials and caching session...")
            app = GreyTHRAutomation(headless=headless)
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                context, page = app._create_browser_context(p)
                try:
                    success = app.login(page, context)
                    if success:
                        print("\n✅ Login test successful! Session saved to session.json.\n")
                finally:
                    context.close()

    except ValueError as e:
        logger.error(f"Configuration error: {e}")
        print(f"\n⚠️  Please copy .env.example to .env and fill in your greytHR domain and credentials.\n")
        sys.exit(1)
    except Exception as e:
        logger.error(f"Execution failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
