import json
import re
import time
from datetime import date
from typing import Optional, Tuple
from playwright.sync_api import sync_playwright, BrowserContext, Page, TimeoutError as PlaywrightTimeoutError

import config
from calendar_check import is_weekend, get_custom_holidays, is_today_in_range
from notifier import logger, notify_success, notify_failure, notify_info, notify_skipped


class GreyTHRAutomation:
    def __init__(self, headless: Optional[bool] = None):
        self.base_url = config.get_base_url()
        self.user_id, self.password = config.get_credentials()
        self.headless = config.is_headless() if headless is None else headless
        self.geo = config.get_geolocation()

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

        # Inject Geolocation permissions if configured
        if self.geo:
            context_kwargs["geolocation"] = self.geo
            context_kwargs["permissions"] = ["geolocation"]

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

        # 4. Check Leave Applications Page
        try:
            logger.info("Checking greytHR Leave applications section...")
            page.goto(f"{self.base_url}/v3/portal/ess/leave", wait_until="networkidle")
            time.sleep(2)

            leave_rows = page.locator("tr, .leave-card, .table-row, gt-leave-card").all()
            for row in leave_rows:
                try:
                    text = row.inner_text()
                    text_lower = text.lower()
                    is_active_status = any(
                        s in text_lower
                        for s in ["approved", "pending", "applied", "submitted"]
                    ) and not any(
                        s in text_lower
                        for s in ["rejected", "cancelled", "withdrawn", "lapsed"]
                    )

                    if is_active_status:
                        date_matches = re.findall(
                            r"\b\d{1,2}(?:st|nd|rd|th)?[\s\/\-\.]+(?:[A-Za-z]+|\d{1,2})[\s\/\-\.]+\d{2,4}\b",
                            text,
                        )
                        if len(date_matches) >= 2:
                            if is_today_in_range(date_matches[0], date_matches[1], today):
                                leave_desc = text.split("\n")[0] if "\n" in text else text[:60]
                                return True, f"Approved/Pending Leave covering today: {leave_desc.strip()} ({date_matches[0]} to {date_matches[1]})"
                        elif len(date_matches) == 1:
                            if is_today_in_range(date_matches[0], date_matches[0], today):
                                leave_desc = text.split("\n")[0] if "\n" in text else text[:60]
                                return True, f"Approved/Pending Leave covering today: {leave_desc.strip()} ({date_matches[0]})"
                except Exception:
                    continue
        except Exception as e:
            logger.debug(f"Error checking leave page: {e}")

        # 5. Check Holiday List Page
        try:
            logger.info("Checking greytHR Holiday calendar section...")
            page.goto(f"{self.base_url}/v3/portal/ess/holidays", wait_until="networkidle")
            time.sleep(2)

            holiday_rows = page.locator("tr, .holiday-card, .table-row, gt-holiday-card").all()
            today_str_variants = [
                today.strftime("%d %b"),
                today.strftime("%d %B"),
                today.strftime("%d-%b-%Y"),
                today.strftime("%Y-%m-%d"),
                today.strftime("%d/%m/%Y"),
            ]
            for row in holiday_rows:
                try:
                    text = row.inner_text()
                    for tvar in today_str_variants:
                        if tvar.lower() in text.lower():
                            holiday_desc = text.split("\n")[0] if "\n" in text else text[:60]
                            return True, f"Declared Company Holiday today: {holiday_desc.strip()}"
                except Exception:
                    continue
        except Exception as e:
            logger.debug(f"Error checking holiday calendar: {e}")

        # Restore navigation back to Home
        try:
            page.goto(f"{self.base_url}/v3/portal/ess/home", wait_until="networkidle")
            time.sleep(1)
        except Exception:
            pass

        return False, None

    def get_status(self) -> dict:
        """Check current attendance status without performing a swipe."""
        with sync_playwright() as p:
            context, page = self._create_browser_context(p)
            try:
                self._ensure_authenticated(page, context)
                elements = self._find_swipe_elements(page)

                is_off, off_reason = self.check_holiday_or_leave(page)

                page.screenshot(path=str(config.LAST_SCREENSHOT))

                status = {
                    "is_signed_in": bool(elements["sign_out_btn"]),
                    "can_sign_in": bool(elements["sign_in_btn"]),
                    "can_sign_out": bool(elements["sign_out_btn"]),
                    "is_off": is_off,
                    "off_reason": off_reason or "Normal Working Day",
                    "details": elements["status_text"] or "No extra details found",
                    "screenshot": str(config.LAST_SCREENSHOT),
                }

                if status["is_signed_in"]:
                    logger.info("Current Status: SIGNED IN (Sign Out button is active)")
                elif status["can_sign_in"]:
                    logger.info("Current Status: SIGNED OUT (Sign In button is active)")
                else:
                    logger.warning("Could not definitively determine swipe status from buttons.")

                if is_off:
                    logger.info(f"Holiday / Leave Notice: {off_reason}")

                return status
            finally:
                context.close()

    def swipe(self, action: str, force: bool = False) -> bool:
        """
        Execute Swipe action ('in' or 'out').
        action: 'in' or 'out'
        force: If True, bypass 'already signed in/out' checks and holiday/leave checks
        """
        action = action.lower().strip()
        if action not in ("in", "out"):
            raise ValueError(f"Invalid swipe action: '{action}'. Must be 'in' or 'out'.")

        action_name = "Sign In" if action == "in" else "Sign Out"

        logger.info(f"--- Starting {action_name} Automation ---")

        # Quick local weekend / configured holiday pre-check before browser launch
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

                # Portal Holiday & Leave verification
                if not force and config.should_check_holidays_and_leaves():
                    is_off, off_reason = self.check_holiday_or_leave(page)
                    if is_off:
                        logger.warning(f"Swipe {action.upper()} skipped: {off_reason}")
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        notify_skipped(action, off_reason)
                        return True

                elements = self._find_swipe_elements(page)

                # Status validation
                if action == "in":
                    if elements["sign_out_btn"] and not elements["sign_in_btn"] and not force:
                        msg = "Already signed in! (Sign Out button is currently active). Pass --force to override."
                        logger.warning(msg)
                        notify_info("Sign In Skipped", msg)
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        return True
                    target_btn = elements["sign_in_btn"]
                else:  # action == "out"
                    if elements["sign_in_btn"] and not elements["sign_out_btn"] and not force:
                        msg = "Already signed out! (Sign In button is currently active). Pass --force to override."
                        logger.warning(msg)
                        notify_info("Sign Out Skipped", msg)
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        return True
                    target_btn = elements["sign_out_btn"]

                if not target_btn:
                    # If target button not found on home, try attendance page
                    logger.info("Swipe button not found on Home. Checking /v3/portal/ess/attendance...")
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

                # Handle potential confirmation modal/dialog
                time.sleep(1.5)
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

                # Wait for request completion and potential success toast
                time.sleep(3)
                page.screenshot(path=str(config.LAST_SCREENSHOT))

                # Save updated session
                context.storage_state(path=str(config.SESSION_FILE))

                notify_success(action, f"{action_name} executed successfully")
                logger.info(f"--- {action_name} Completed Successfully ---")
                return True

            except Exception as e:
                page.screenshot(path=str(config.LAST_SCREENSHOT))
                notify_failure(action, str(e))
                logger.error(f"Error during {action_name}: {e}")
                raise
            finally:
                context.close()
