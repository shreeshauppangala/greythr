import json
import platform
import re
import subprocess
import time
from datetime import date, datetime, timedelta
from typing import Optional, Tuple
from playwright.sync_api import sync_playwright, BrowserContext, Page, TimeoutError as PlaywrightTimeoutError

import config
from calendar_check import (
    is_weekend,
    get_custom_holidays,
    is_today_in_range,
    calculate_worked_seconds,
    format_hours_minutes,
)
from notifier import (
    logger,
    notify_success,
    notify_failure,
    notify_info,
    notify_skipped,
    notify_office_skipped,
    notify_session_extended,
    notify_session_compensated,
)


class GreyTHRAutomation:
    def __init__(self, headless: Optional[bool] = None):
        self.base_url = config.get_base_url()
        self.user_id, self.password = config.get_credentials()
        self.headless = config.is_headless() if headless is None else headless

    def _create_browser_context(self, p) -> Tuple[BrowserContext, Page]:
        """Launch browser and initialize context with persisted session if available."""
        browser = p.chromium.launch(
            headless=self.headless,
            args=[
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
            ],
        )

        context_kwargs = {
            "viewport": {"width": 1280, "height": 800},
            "user_agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        }

        # Restore session state if exists
        if config.SESSION_FILE.exists():
            try:
                context_kwargs["storage_state"] = str(config.SESSION_FILE)
                logger.info("Loaded existing session from session.json")
            except Exception as e:
                logger.warning(f"Could not load session.json: {e}")

        context = browser.new_context(**context_kwargs)
        page = context.new_page()
        page.set_default_timeout(25000)
        return context, page

    def _is_logged_in(self, page: Page) -> bool:
        """Check if current page is an authenticated portal page."""
        current_url = page.url.lower()
        if "/uas/portal/auth/login" in current_url or "login" in current_url:
            return False

        # Look for authenticated elements
        try:
            # Common elements on greytHR dashboard
            indicators = [
                "gt-swipe",
                "gt-button",
                "button:has-text('Sign In')",
                "button:has-text('Sign Out')",
                "button:has-text('Swipe In')",
                "button:has-text('Swipe Out')",
                ".user-profile",
                ".avatar",
                ".gt-profile",
            ]
            for sel in indicators:
                if page.locator(sel).first.is_visible(timeout=2000):
                    return True
        except Exception:
            pass

        return False

    def login(self, page: Page, context: BrowserContext) -> bool:
        """Perform login to greytHR."""
        login_url = f"{self.base_url}/uas/portal/auth/login"
        logger.info(f"Navigating to login page: {login_url}")
        page.goto(login_url, wait_until="networkidle")

        # Check if already logged in / redirected
        if self._is_logged_in(page):
            logger.info("Already authenticated!")
            context.storage_state(path=str(config.SESSION_FILE))
            return True

        logger.info(f"Filling credentials for user '{self.user_id}'...")

        # Find username field
        username_selectors = [
            "input#username",
            "input[name='username']",
            "input[formcontrolname='username']",
            "input[placeholder*='Employee']",
            "input[placeholder*='User']",
            "input[type='text']",
        ]
        username_el = None
        for sel in username_selectors:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=3000):
                username_el = loc
                break

        if not username_el:
            raise RuntimeError("Could not find username input on login page")

        username_el.click()
        username_el.fill(self.user_id)
        time.sleep(0.5)

        # Find password field
        password_selectors = [
            "input#password",
            "input[name='password']",
            "input[formcontrolname='password']",
            "input[type='password']",
        ]
        password_el = None
        for sel in password_selectors:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=3000):
                password_el = loc
                break

        if not password_el:
            raise RuntimeError("Could not find password input on login page")

        password_el.click()
        password_el.fill(self.password)
        time.sleep(0.5)

        # Click submit button
        submit_selectors = [
            "button[type='submit']",
            "button:has-text('Log in')",
            "button:has-text('Sign in')",
            "button:has-text('Login')",
            "input[type='submit']",
        ]
        submit_el = None
        for sel in submit_selectors:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=3000):
                submit_el = loc
                break

        if not submit_el:
            raise RuntimeError("Could not find submit button on login page")

        logger.info("Submitting login form...")
        submit_el.click()

        # Wait for navigation/redirection
        page.wait_for_load_state("networkidle")
        time.sleep(3)

        # Check for invalid credentials error
        error_indicators = [
            "text=Invalid User ID or Password",
            "text=Invalid credentials",
            ".alert-danger",
            ".error-msg",
        ]
        for err_sel in error_indicators:
            if page.locator(err_sel).first.is_visible(timeout=1500):
                err_text = page.locator(err_sel).first.inner_text()
                raise RuntimeError(f"Login failed: {err_text}")

        # Verify we reached the dashboard
        if not self._is_logged_in(page):
            # Try waiting a bit more or navigating to home
            page.goto(f"{self.base_url}/v3/portal/ess/home", wait_until="networkidle")
            time.sleep(2)

        if not self._is_logged_in(page):
            page.screenshot(path=str(config.LAST_SCREENSHOT))
            raise RuntimeError(
                f"Failed to confirm login. Current URL: {page.url}. Screenshot saved to {config.LAST_SCREENSHOT}"
            )

        logger.info("Login successful! Saving session state...")
        context.storage_state(path=str(config.SESSION_FILE))
        return True

    def _ensure_authenticated(self, page: Page, context: BrowserContext):
        """Navigate to home and verify/perform login."""
        home_url = f"{self.base_url}/v3/portal/ess/home"
        logger.info(f"Opening dashboard: {home_url}")
        try:
            page.goto(home_url, wait_until="networkidle")
            time.sleep(2)
        except Exception:
            pass

        if not self._is_logged_in(page):
            logger.info("Session not active or expired. Logging in...")
            self.login(page, context)
            page.goto(home_url, wait_until="networkidle")
            time.sleep(2)

    def _find_swipe_elements(self, page: Page) -> dict:
        """Scan page for swipe-related buttons and widgets."""
        result = {
            "sign_in_btn": None,
            "sign_out_btn": None,
            "status_text": None,
        }

        # Look for Sign In button
        sign_in_selectors = [
            "button:has-text('Sign In')",
            "button:has-text('Swipe In')",
            "button:has-text('Check In')",
            "gt-button:has-text('Sign In') button",
            "gt-button:has-text('Swipe In') button",
            "[data-automation-id='sign-in-btn']",
        ]
        for sel in sign_in_selectors:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=1000):
                result["sign_in_btn"] = loc
                break

        # Look for Sign Out button
        sign_out_selectors = [
            "button:has-text('Sign Out')",
            "button:has-text('Swipe Out')",
            "button:has-text('Check Out')",
            "gt-button:has-text('Sign Out') button",
            "gt-button:has-text('Swipe Out') button",
            "[data-automation-id='sign-out-btn']",
        ]
        for sel in sign_out_selectors:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=1000):
                result["sign_out_btn"] = loc
                break

        # Check for status info text in widget (e.g., last swipe time, signed in / signed out)
        status_selectors = [
            "gt-swipe",
            ".swipe-details",
            ".attendance-swipe",
            "gt-attendance",
        ]
        for sel in status_selectors:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=1000):
                result["status_text"] = loc.inner_text().strip()
                break

        return result

    def check_holiday_or_leave(self, page: Page) -> Tuple[bool, Optional[str]]:
        """
        Check if today is a holiday or if the employee is on leave.
        Returns (True, reason) if swipe should be prevented, or (False, None) if normal working day.
        """
        today = date.today()

        # 1. Weekend check
        if is_weekend(today):
            return True, f"Today is a Weekend ({today.strftime('%A')})"

        # 2. Configured custom holiday list
        for h in get_custom_holidays():
            if h == today:
                return True, f"Today is a declared holiday in configuration ({today.strftime('%d %b %Y')})"

        if not config.should_check_holidays_and_leaves():
            return False, None

        logger.info("Checking greytHR portal for leaves and company holidays...")

        # 3. Check Dashboard Attendance widget text
        try:
            swipe_card_selectors = [
                "gt-swipe",
                ".attendance-swipe",
                "gt-attendance",
                ".swipe-details",
                ".gt-swipe-container",
            ]
            for sel in swipe_card_selectors:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=1000):
                    card_text = loc.inner_text().lower()
                    if "holiday" in card_text:
                        return True, "Holiday indicated on Attendance dashboard"
                    if "on leave" in card_text or "leave approved" in card_text:
                        return True, "On Leave indicated on Attendance dashboard"
                    if "weekly off" in card_text or "rest day" in card_text:
                        return True, "Weekly Off / Rest Day indicated on Attendance dashboard"
        except Exception as e:
            logger.debug(f"Error checking dashboard widget: {e}")

        # 4. Check Official Holiday Calendar Page
        # Exact URL: https://<domain>/v3/portal/ess/leave/holiday-calendar
        try:
            logger.info("Checking greytHR Holiday calendar (portal/ess/leave/holiday-calendar)...")
            page.goto(f"{self.base_url}/v3/portal/ess/leave/holiday-calendar", wait_until="networkidle")
            time.sleep(1.5)

            target_month_str = today.strftime("%b %Y").lower()  # e.g. "oct 2026"
            target_day = today.day

            months = page.locator(".holiday-calendar-month").all()
            for m in months:
                m_title = m.locator(".month-title").first
                if m_title.is_visible(timeout=500):
                    title_text = m_title.inner_text().strip().lower()
                    if target_month_str in title_text:
                        items = m.locator(".month-holiday-list-item").all()
                        for item in items:
                            date_loc = item.locator(".holiday-date").first
                            if date_loc.is_visible(timeout=500):
                                try:
                                    d_num = int(date_loc.inner_text().strip())
                                    if d_num == target_day:
                                        name_loc = item.locator("text-ellipsis, span.text-secondary").first
                                        name = (
                                            name_loc.inner_text().strip()
                                            if name_loc.is_visible(timeout=500)
                                            else item.inner_text().split("\n")[0].strip()
                                        )
                                        return True, f"Declared Company Holiday today: {name}"
                                except ValueError:
                                    continue
        except Exception as e:
            logger.debug(f"Error checking holiday calendar: {e}")

        # 5. Check Pending Leaves Page
        # Exact URL: https://<domain>/v3/portal/ess/leave/leave-workflow/pending
        try:
            logger.info("Checking greytHR Pending Leaves (portal/ess/leave/leave-workflow/pending)...")
            page.goto(f"{self.base_url}/v3/portal/ess/leave/leave-workflow/pending", wait_until="networkidle")
            time.sleep(1.5)

            ranges = page.locator("gt-leave-range").all()
            for r in ranges:
                dates = r.locator(".date").all_inner_texts()
                if len(dates) >= 2:
                    if is_today_in_range(dates[0], dates[1], today):
                        return True, f"Pending Leave covering today ({dates[0]} to {dates[1]})"
                elif len(dates) == 1:
                    if is_today_in_range(dates[0], dates[0], today):
                        return True, f"Pending Leave covering today ({dates[0]})"
        except Exception as e:
            logger.debug(f"Error checking pending leaves: {e}")

        # 6. Check History (Approved) Leaves Page
        # Exact URL: https://<domain>/v3/portal/ess/leave/leave-workflow/history
        try:
            logger.info("Checking greytHR Approved Leaves (portal/ess/leave/leave-workflow/history)...")
            page.goto(f"{self.base_url}/v3/portal/ess/leave/leave-workflow/history", wait_until="networkidle")
            time.sleep(1.5)

            ranges = page.locator("gt-leave-range").all()
            for r in ranges:
                try:
                    parent_card = r.locator(
                        "xpath=ancestor::div[contains(@class, 'panel') or contains(@class, 'card') or contains(@class, 'accordion')][1]"
                    )
                    status_loc = parent_card.locator(".leave-workflow-card-header-item-status").first
                    status_text = (
                        status_loc.text_content().strip().upper()
                        if status_loc.count() > 0
                        else "APPROVED"
                    )
                except Exception:
                    status_text = "APPROVED"

                if "APPROVED" in status_text and not any(
                    neg in status_text for neg in ["REJECT", "CANCEL", "WITHDRAW", "LAPSE"]
                ):
                    dates = r.locator(".date").all_inner_texts()
                    if len(dates) >= 2:
                        if is_today_in_range(dates[0], dates[1], today):
                            return True, f"Approved Leave covering today ({dates[0]} to {dates[1]})"
                    elif len(dates) == 1:
                        if is_today_in_range(dates[0], dates[0], today):
                            return True, f"Approved Leave covering today ({dates[0]})"
        except Exception as e:
            logger.debug(f"Error checking history leaves: {e}")

        # Restore navigation back to Home
        try:
            page.goto(f"{self.base_url}/v3/portal/ess/home", wait_until="networkidle")
            time.sleep(1)
        except Exception:
            pass

        return False, None

    def get_today_swipe_info(self, page: Page) -> dict:
        """
        Analyze today's attendance swipes to detect:
        1. Whether any swipes have already occurred today (First In / Last Out).
        2. Whether any swipe originated from an office biometric machine (access reader, turnstile, etc.).
        """
        info = {
            "has_swipes": False,
            "first_in": None,
            "last_out": None,
            "has_biometric": False,
            "biometric_details": None,
            "swipes": [],
        }

        # 1. Inspect Home Dashboard Attendance widget text
        try:
            swipe_card_selectors = [
                "gt-swipe",
                ".attendance-swipe",
                "gt-attendance",
                ".swipe-details",
                ".gt-swipe-container",
            ]
            for sel in swipe_card_selectors:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=1000):
                    card_text = loc.inner_text()

                    # Extract First In time (e.g. "First In: 09:12 AM" or "In Time: 09:12")
                    m_in = re.search(
                        r"(?:first\s*in|in\s*time|swipe\s*in)[\s:]+([0-9]{1,2}:[0-9]{2}(?:\s*[AaPp][Mm])?)",
                        card_text,
                        re.IGNORECASE,
                    )
                    if m_in:
                        val = m_in.group(1).strip()
                        if val != "--:--":
                            info["first_in"] = val
                            info["has_swipes"] = True

                    # Extract Last Out time (e.g. "Last Out: 06:15 PM" or "Out Time: 18:15")
                    m_out = re.search(
                        r"(?:last\s*out|out\s*time|swipe\s*out)[\s:]+([0-9]{1,2}:[0-9]{2}(?:\s*[AaPp][Mm])?)",
                        card_text,
                        re.IGNORECASE,
                    )
                    if m_out:
                        val = m_out.group(1).strip()
                        if val != "--:--":
                            info["last_out"] = val
                            info["has_swipes"] = True

                    # Check for explicit biometric keywords on the card
                    bio_keywords = [
                        "biometric",
                        "turnstile",
                        "access control",
                        "reader",
                        "device",
                        "door",
                        "terminal",
                        "gate",
                    ]
                    for kw in bio_keywords:
                        if re.search(rf"\b{kw}\b", card_text, re.IGNORECASE):
                            info["has_biometric"] = True
                            info["biometric_details"] = f"Detected '{kw}' on attendance dashboard"
                            break
                    break
        except Exception as e:
            logger.debug(f"Error checking dashboard attendance card for swipes: {e}")

        # 2. Check Swipes modal or Attendance Page to get detailed swipe door/device sources
        try:
            view_swipes_selectors = [
                "a:has-text('View Swipes')",
                "button:has-text('View Swipes')",
                "button:has-text('Swipes')",
                "a:has-text('Swipes')",
                ".view-swipes",
                "[data-automation-id='view-swipes']",
            ]
            modal_opened = False
            for sel in view_swipes_selectors:
                loc = page.locator(sel).first
                if loc.is_visible(timeout=1000):
                    loc.click()
                    time.sleep(1.5)
                    modal_opened = True
                    break

            if not modal_opened and not info["has_biometric"]:
                try:
                    page.goto(f"{self.base_url}/v3/portal/ess/attendance", wait_until="networkidle")
                    time.sleep(2)
                except Exception:
                    pass

            swipe_row_selectors = [
                ".modal tr",
                "gt-modal tr",
                ".swipe-table tr",
                ".swipes-list li",
                "table tr",
                ".swipe-row",
            ]
            for row_sel in swipe_row_selectors:
                rows = page.locator(row_sel).all()
                for r in rows:
                    try:
                        text = r.inner_text().strip()
                        if not text or "Door" in text or "Swipe Time" in text:
                            continue  # header row

                        if re.search(r"\d{1,2}:\d{2}", text):
                            info["has_swipes"] = True
                            info["swipes"].append(text)

                            text_lower = text.lower()
                            is_physical_device = any(
                                kw in text_lower
                                for kw in [
                                    "bio",
                                    "device",
                                    "turnstile",
                                    "reader",
                                    "gate",
                                    "door",
                                    "terminal",
                                    "machine",
                                    "access",
                                    "essl",
                                    "zkteco",
                                    "matrix",
                                ]
                            )
                            is_pure_web = "web" in text_lower or "portal" in text_lower

                            if is_physical_device or (
                                not is_pure_web and any(term in text_lower for term in ["in", "out"])
                            ):
                                info["has_biometric"] = True
                                first_line = text.split("\n")[0] if "\n" in text else text[:60]
                                info["biometric_details"] = f"{first_line.strip()}"
                                break
                    except Exception:
                        continue
                if info["has_biometric"]:
                    break

            if modal_opened:
                close_btn = page.locator(
                    ".modal button.close, .modal button:has-text('Close'), gt-modal button.close, [aria-label='Close']"
                ).first
                if close_btn.is_visible(timeout=1000):
                    close_btn.click()
                    time.sleep(0.5)

            if "/v3/portal/ess/home" not in page.url:
                page.goto(f"{self.base_url}/v3/portal/ess/home", wait_until="networkidle")
                time.sleep(1)

        except Exception as e:
            logger.debug(f"Error checking detailed swipe list: {e}")

        return info

    def get_status(self) -> dict:
        """Check current attendance status without performing a swipe."""
        with sync_playwright() as p:
            context, page = self._create_browser_context(p)
            try:
                self._ensure_authenticated(page, context)
                elements = self._find_swipe_elements(page)

                is_off, off_reason = self.check_holiday_or_leave(page)
                swipe_info = self.get_today_swipe_info(page)

                is_signed_in = bool(elements["sign_out_btn"]) or bool(
                    swipe_info["first_in"] and not swipe_info["last_out"]
                )
                worked_sec = calculate_worked_seconds(
                    swipe_info["first_in"],
                    swipe_info["last_out"],
                    is_signed_in,
                )
                target_min_hours = config.get_min_work_hours()
                min_sec = target_min_hours * 3600
                worked_str = format_hours_minutes(worked_sec)
                meets_min = worked_sec >= min_sec
                deficit_sec = max(0.0, min_sec - worked_sec)
                deficit_str = (
                    f"Needs {format_hours_minutes(deficit_sec)} more"
                    if not meets_min
                    else f"Completed (>= {target_min_hours:.1f}h)"
                )

                page.screenshot(path=str(config.LAST_SCREENSHOT))

                status = {
                    "is_signed_in": is_signed_in,
                    "can_sign_in": bool(elements["sign_in_btn"]),
                    "can_sign_out": bool(elements["sign_out_btn"]),
                    "is_off": is_off,
                    "off_reason": off_reason or "Normal Working Day",
                    "has_biometric": swipe_info["has_biometric"],
                    "biometric_details": swipe_info["biometric_details"] or "None (Remote)",
                    "first_in": swipe_info["first_in"] or "--",
                    "last_out": swipe_info["last_out"] or "--",
                    "hours_worked": worked_str,
                    "meets_min_hours": meets_min,
                    "hours_deficit": deficit_str,
                    "min_hours_target": target_min_hours,
                    "details": elements["status_text"] or "No extra details found",
                    "screenshot": str(config.LAST_SCREENSHOT),
                }

                if status["has_biometric"]:
                    logger.info(f"Office Biometric Detected: {status['biometric_details']}")
                if status["is_signed_in"]:
                    logger.info(
                        f"Current Status: SIGNED IN (First In: {status['first_in']} | Worked: {worked_str} | {deficit_str})"
                    )
                elif status["can_sign_in"]:
                    logger.info(f"Current Status: SIGNED OUT (Worked: {worked_str} | {deficit_str})")
                else:
                    logger.warning("Could not definitively determine swipe status from buttons.")

                if is_off:
                    logger.info(f"Holiday / Leave Notice: {off_reason}")

                return status
            finally:
                context.close()

    def _prevent_sleep(self, duration_seconds: float):
        """Prevent macOS sleep during countdown using caffeinate."""
        if platform.system() == "Darwin":
            try:
                proc = subprocess.Popen(["caffeinate", "-d", "-t", str(int(duration_seconds) + 60)])
                return proc
            except Exception as e:
                logger.debug(f"Could not spawn caffeinate: {e}")
        return None

    def _wait_with_countdown(self, wait_seconds: float, label: str):
        """Wait for specified duration with heartbeat log updates and sleep prevention."""
        logger.info(f"⏳ {label}: Waiting {format_hours_minutes(wait_seconds)} ({int(wait_seconds)}s)...")
        caffeine_proc = self._prevent_sleep(wait_seconds)
        start_time = time.time()
        try:
            while True:
                elapsed = time.time() - start_time
                remaining = wait_seconds - elapsed
                if remaining <= 0:
                    break
                step = min(30.0, remaining)
                time.sleep(step)
                # Log progress every ~5 minutes
                if int(remaining) % 300 < 30 and remaining > 60:
                    logger.info(f"⏳ {label}: {format_hours_minutes(remaining)} remaining...")
        finally:
            if caffeine_proc:
                try:
                    caffeine_proc.terminate()
                except Exception:
                    pass

    def _handle_work_location_modal(self, page: Page, action: str) -> bool:
        """
        Handle greytHR 'Tell us your work location.' modal dialog (Sign-In/Sign-Out location popup).
        Selects work location (e.g. 'Work from Home' or 'Office'), enters remarks if configured,
        and submits the modal.
        """
        action_name = "Sign In" if action == "in" else "Sign Out"
        target_location = config.get_work_location()
        remarks = config.get_work_location_remarks()

        # Check if the modal is present
        modal_indicators = [
            "text=Tell us your work location",
            "text=Enter Sign-Out Location",
            "text=Enter Sign-In Location",
            "[placeholder*='Enter Reason']",
            "textarea[placeholder*='Enter Reason']",
        ]
        is_modal_open = False
        for ind in modal_indicators:
            if page.locator(ind).first.is_visible(timeout=1500):
                is_modal_open = True
                break

        if not is_modal_open:
            return False

        logger.info(f"📍 'Tell us your work location' modal detected! Selecting '{target_location}'...")

        # 1. Handle location dropdown
        try:
            # Check if target location is already visible in dropdown
            already_selected = False
            current_selected_locator = page.locator(f"text={target_location}").first
            if current_selected_locator.is_visible(timeout=500):
                already_selected = True
                logger.info(f"Location is already set to '{target_location}'.")

            if not already_selected:
                dropdown_triggers = [
                    "ng-select",
                    "gt-select",
                    ".ng-select-container",
                    ".select-control",
                    "div[role='combobox']",
                    "select",
                    "div:has-text('Enter Sign-Out Location') ~ div",
                    "div:has-text('Enter Sign-In Location') ~ div",
                    ".ng-arrow-wrapper",
                    ".dropdown-toggle",
                ]
                opened = False
                for dt in dropdown_triggers:
                    loc = page.locator(dt).first
                    if loc.is_visible(timeout=500):
                        if loc.evaluate("el => el.tagName.toLowerCase()") == "select":
                            loc.select_option(label=target_location)
                            opened = True
                            break
                        else:
                            loc.click()
                            time.sleep(0.5)
                            opened = True
                            break

                if opened:
                    option_selectors = [
                        f"div[role='option']:has-text('{target_location}')",
                        f".ng-option:has-text('{target_location}')",
                        f"li:has-text('{target_location}')",
                        f".dropdown-item:has-text('{target_location}')",
                        f"span:has-text('{target_location}')",
                    ]
                    for opt_sel in option_selectors:
                        opt_loc = page.locator(opt_sel).first
                        if opt_loc.is_visible(timeout=1000):
                            opt_loc.click()
                            time.sleep(0.5)
                            logger.info(f"Selected location option: '{target_location}'.")
                            break
        except Exception as e:
            logger.debug(f"Note during location dropdown handling: {e}")

        # 2. Handle Remarks if needed
        if remarks:
            try:
                textarea = page.locator("textarea[placeholder*='Enter Reason'], textarea").first
                if textarea.is_visible(timeout=500):
                    textarea.fill(remarks)
                    logger.info(f"Filled remarks: '{remarks}'.")
            except Exception as e:
                logger.debug(f"Note during remarks filling: {e}")

        # 3. Click Submit button in the modal
        time.sleep(0.5)
        modal_submit_selectors = [
            f".modal button:has-text('{action_name}')",
            f"gt-modal button:has-text('{action_name}')",
            f"[role='dialog'] button:has-text('{action_name}')",
            f"button.btn-primary:has-text('{action_name}')",
            f"button:has-text('{action_name}')",
            "button.btn-primary",
        ]
        clicked = False
        for btn_sel in modal_submit_selectors:
            locs = page.locator(btn_sel).all()
            for loc in reversed(locs):  # Modal button is typically the last in the DOM
                if loc.is_visible(timeout=500):
                    logger.info(f"Clicking modal '{action_name}' button ({btn_sel})...")
                    loc.click()
                    clicked = True
                    break
            if clicked:
                break

        time.sleep(2)
        return True

    def _perform_swipe_click(self, page: Page, action: str) -> bool:
        """Find the target swipe button, click it, confirm modal if any, and wait for result."""
        action_name = "Sign In" if action == "in" else "Sign Out"
        elements = self._find_swipe_elements(page)
        target_btn = elements["sign_in_btn"] if action == "in" else elements["sign_out_btn"]

        if not target_btn:
            logger.info(f"'{action_name}' button not found on Home. Checking /v3/portal/ess/attendance...")
            page.goto(f"{self.base_url}/v3/portal/ess/attendance", wait_until="networkidle")
            time.sleep(2)
            elements = self._find_swipe_elements(page)
            target_btn = elements["sign_in_btn"] if action == "in" else elements["sign_out_btn"]

        if not target_btn:
            page.screenshot(path=str(config.LAST_SCREENSHOT))
            err = f"Could not find '{action_name}' button on the page. Saved screenshot to {config.LAST_SCREENSHOT}"
            notify_failure(action, err)
            raise RuntimeError(err)

        logger.info(f"Clicking '{action_name}' button...")
        target_btn.scroll_into_view_if_needed()
        time.sleep(0.5)
        target_btn.click()

        # Handle "Tell us your work location." modal or other confirmation dialogs
        time.sleep(1.5)
        handled_loc_modal = self._handle_work_location_modal(page, action)

        if not handled_loc_modal:
            confirm_selectors = [
                "button:has-text('Confirm')",
                "button:has-text('Yes')",
                "button:has-text('Submit')",
                "button:has-text('Save')",
                ".modal-footer button.btn-primary",
                ".modal button:has-text('Sign In')",
                ".modal button:has-text('Sign Out')",
                "gt-modal button.btn-primary",
            ]
            for c_sel in confirm_selectors:
                c_btn = page.locator(c_sel).first
                if c_btn.is_visible(timeout=1500):
                    logger.info(f"Confirmation dialog detected. Clicking confirm ({c_sel})...")
                    c_btn.click()
                    time.sleep(1)
                    break

        time.sleep(3)
        page.screenshot(path=str(config.LAST_SCREENSHOT))
        return True

    def swipe(
        self,
        action: str,
        force: bool = False,
        no_wait: bool = False,
        min_hours: Optional[float] = None,
    ) -> bool:
        """
        Execute Swipe action ('in' or 'out').
        action: 'in' or 'out'
        force: If True, bypass 'already signed in/out' checks, holiday/leave, and biometric guards
        no_wait: If True, do not wait or extend session for minimum 8-hour requirement
        min_hours: Override required minimum hours for swipe out (default from .env, usually 8.0)
        """
        action = action.lower().strip()
        if action not in ("in", "out"):
            raise ValueError(f"Invalid swipe action: '{action}'. Must be 'in' or 'out'.")

        action_name = "Sign In" if action == "in" else "Sign Out"
        target_hours_val = min_hours if min_hours is not None else config.get_min_work_hours()
        target_sec = target_hours_val * 3600
        buffer_sec = config.get_safety_buffer_minutes() * 60

        logger.info(f"--- Starting {action_name} Automation ---")

        # 1. Quick local weekend / configured holiday pre-check before browser launch
        if not force:
            today = date.today()
            if is_weekend(today):
                reason = f"Today is a Weekend ({today.strftime('%A')})"
                logger.info(f"Swipe {action.upper()} skipped: {reason}")
                notify_skipped(action, reason)
                return True

            for h in get_custom_holidays():
                if h == today:
                    reason = f"Today is a declared holiday in configuration ({today.strftime('%d %b %Y')})"
                    logger.info(f"Swipe {action.upper()} skipped: {reason}")
                    notify_skipped(action, reason)
                    return True
        else:
            logger.info("Force flag enabled: Bypassing holiday, leave, and status guards.")

        with sync_playwright() as p:
            context, page = self._create_browser_context(p)
            try:
                self._ensure_authenticated(page, context)

                # 2. Portal Holiday & Leave verification
                if not force and config.should_check_holidays_and_leaves():
                    is_off, off_reason = self.check_holiday_or_leave(page)
                    if is_off:
                        logger.warning(f"Swipe {action.upper()} skipped: {off_reason}")
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        notify_skipped(action, off_reason)
                        return True

                elements = self._find_swipe_elements(page)
                swipe_info = self.get_today_swipe_info(page)
                is_signed_in = bool(elements["sign_out_btn"]) or bool(
                    swipe_info["first_in"] and not swipe_info["last_out"]
                )

                # 3. SWIPE IN LOGIC
                if action == "in":
                    if swipe_info["has_biometric"] and not force:
                        msg = f"Office biometric punch detected ({swipe_info['biometric_details']}). Office attendance is already marked."
                        logger.warning(msg)
                        notify_office_skipped("in", msg)
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        return True

                    if swipe_info["first_in"] and not force:
                        msg = f"Already swiped in today at {swipe_info['first_in']}. Attendance is already recorded."
                        logger.warning(msg)
                        notify_office_skipped("in", msg)
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        return True

                    if elements["sign_out_btn"] and not elements["sign_in_btn"] and not force:
                        msg = "Already signed in! (Sign Out button is currently active). Pass --force to override."
                        logger.warning(msg)
                        notify_info("Sign In Skipped", msg)
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        return True

                    self._perform_swipe_click(page, "in")
                    context.storage_state(path=str(config.SESSION_FILE))
                    notify_success("in", "Sign In executed successfully")
                    logger.info("--- Sign In Completed Successfully ---")
                    return True

                # 4. SWIPE OUT LOGIC (WITH 8-HOUR RULE & AUTO-COMPENSATION)
                else:  # action == "out"
                    worked_sec = calculate_worked_seconds(
                        swipe_info["first_in"],
                        swipe_info["last_out"],
                        is_signed_in,
                    )
                    worked_str = format_hours_minutes(worked_sec)

                    # Scenario A: User meets minimum 8 hours, OR force / no_wait is set
                    if worked_sec >= target_sec or force or no_wait:
                        if force or no_wait:
                            logger.info(f"Bypassing minimum hours check (Worked: {worked_str})")
                        else:
                            logger.info(
                                f"8-Hour Requirement Met: {worked_str} worked today (>= {target_hours_val:.1f}h target)."
                            )

                        if is_signed_in or elements["sign_out_btn"]:
                            self._perform_swipe_click(page, "out")
                            context.storage_state(path=str(config.SESSION_FILE))
                            notify_success(
                                "out",
                                f"Sign Out executed successfully ({worked_str} total worked)",
                            )
                            logger.info(f"--- Sign Out Completed ({worked_str}) ---")
                            return True
                        else:
                            msg = f"Already signed out today ({worked_str} total worked)."
                            logger.info(msg)
                            notify_info("Sign Out", msg)
                            return True

                    # Scenario B: Total worked time is LESS THAN 8 hours
                    deficit_sec = target_sec - worked_sec
                    total_wait_sec = deficit_sec + buffer_sec
                    target_completion_dt = datetime.now() + timedelta(seconds=total_wait_sec)
                    target_time_str = target_completion_dt.strftime("%I:%M %p")
                    needed_str = format_hours_minutes(total_wait_sec)

                    # Sub-case B1: User is currently Signed In -> Extend session and sign out at 8h
                    if is_signed_in or elements["sign_out_btn"]:
                        logger.info(
                            f"⏳ 8-Hour Rule: Total worked so far is {worked_str} (< {target_hours_val:.1f}h). "
                            f"Extending session by {needed_str}. Target sign-out: {target_time_str}."
                        )
                        notify_session_extended(worked_str, needed_str, target_time_str)

                        # Wait for the remaining duration
                        self._wait_with_countdown(total_wait_sec, f"8-Hour Extension (Target: {target_time_str})")

                        # Click Sign Out once 8 hours are completed
                        self._perform_swipe_click(page, "out")
                        context.storage_state(path=str(config.SESSION_FILE))
                        final_worked_str = format_hours_minutes(worked_sec + total_wait_sec)
                        notify_success(
                            "out",
                            f"8-Hour requirement fulfilled ({final_worked_str} total). Signed Out successfully ✅",
                        )
                        logger.info(f"--- Sign Out Completed ({final_worked_str}) ---")
                        return True

                    # Sub-case B2: User is currently Signed Out (e.g. left office biometric machine early)
                    else:
                        if config.should_auto_compensate():
                            logger.info(
                                f"🏢 In-office biometric time was {worked_str} (< {target_hours_val:.1f}h). "
                                f"Automatically signing in via Web at {datetime.now().strftime('%I:%M %p')} to compensate remaining {needed_str}. "
                                f"Target sign-out: {target_time_str}."
                            )
                            notify_session_compensated(worked_str, needed_str, target_time_str)

                            # 1. Sign In now
                            self._perform_swipe_click(page, "in")
                            context.storage_state(path=str(config.SESSION_FILE))
                            logger.info(f"Signed in via Web. Session will stay active for {needed_str}...")

                            # 2. Wait for deficit duration
                            self._wait_with_countdown(
                                total_wait_sec,
                                f"8-Hour Auto-Compensation (Target: {target_time_str})",
                            )

                            # 3. Sign Out at target time
                            self._perform_swipe_click(page, "out")
                            context.storage_state(path=str(config.SESSION_FILE))
                            final_worked_str = format_hours_minutes(worked_sec + total_wait_sec)
                            notify_success(
                                "out",
                                f"8-Hour requirement fulfilled via compensation ({final_worked_str} total). Signed Out ✅",
                            )
                            logger.info(f"--- Sign Out Completed via Compensation ({final_worked_str}) ---")
                            return True
                        else:
                            msg = (
                                f"Worked time today was {worked_str} (< {target_hours_val:.1f}h), "
                                f"but you are signed out and AUTO_COMPENSATE_HOURS is false."
                            )
                            logger.warning(msg)
                            notify_info("Sign Out Skipped", msg)
                            return True

            except Exception as e:
                page.screenshot(path=str(config.LAST_SCREENSHOT))
                notify_failure(action, str(e))
                logger.error(f"Error during {action_name}: {e}")
                raise
            finally:
                context.close()

