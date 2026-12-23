import json
import platform
import re
import subprocess
import time
from datetime import date, datetime, timedelta
from typing import Optional, Tuple
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, BrowserContext, Page, TimeoutError as PlaywrightTimeoutError

import config
from calendar_check import (
    is_weekend,
    get_custom_holidays,
    is_today_in_range,
    calculate_worked_seconds,
    calculate_worked_seconds_from_swipes,
    format_hours_minutes,
    parse_time_on_today,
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
    # Maximum wait ceilings (ms). Event-driven waits return immediately once ready.
    NAV_TIMEOUT_MS = 90000
    ELEMENT_TIMEOUT_MS = 30000
    OPTIONAL_WAIT_MS = 5000

    USERNAME_SELECTORS = [
        "input#username",
        "input[name='username']",
        "input[formcontrolname='username']",
        "input[placeholder*='Employee']",
        "input[placeholder*='User']",
        "input[type='text']",
    ]
    PASSWORD_SELECTORS = [
        "input#password",
        "input[name='password']",
        "input[formcontrolname='password']",
        "input[type='password']",
    ]
    SUBMIT_SELECTORS = [
        "button[type='submit']",
        "button:has-text('Log in')",
        "button:has-text('Sign in')",
        "button:has-text('Login')",
        "input[type='submit']",
    ]
    SIGN_IN_SELECTORS = [
        "button:has-text('Sign In')",
        "button:has-text('Swipe In')",
        "button:has-text('Check In')",
        "gt-button:has-text('Sign In') button",
        "gt-button:has-text('Swipe In') button",
        "[data-automation-id='sign-in-btn']",
    ]
    SIGN_OUT_SELECTORS = [
        "button:has-text('Sign Out')",
        "button:has-text('Swipe Out')",
        "button:has-text('Check Out')",
        "gt-button:has-text('Sign Out') button",
        "gt-button:has-text('Swipe Out') button",
        "[data-automation-id='sign-out-btn']",
    ]
    STATUS_SELECTORS = [
        "gt-swipe",
        ".swipe-details",
        ".attendance-swipe",
        "gt-attendance",
    ]
    AUTH_INDICATORS = [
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
    WORK_LOCATION_MODAL_INDICATORS = [
        "text=Tell us your work location",
        "text=Enter Sign-Out Location",
        "text=Enter Sign-In Location",
        "[placeholder*='Enter Reason']",
        "textarea[placeholder*='Enter Reason']",
    ]
    SPINNER_SELECTORS = [
        ".gt-loader",
        ".spinner",
        ".loading-spinner",
        ".loader",
        "gt-loader",
        "ngx-spinner",
        ".ngx-spinner-overlay",
        "[aria-busy='true']",
    ]

    def __init__(self, headless: Optional[bool] = None):
        self.base_url = config.get_base_url()
        self.user_id, self.password = config.get_credentials()
        self.headless = config.is_headless() if headless is None else headless
        self._console_errors: list = []
        self._page_errors: list = []
        self._failed_requests: list = []
        self._diagnostics_logged = False

    def _sanitize_url(self, url: str) -> str:
        """Strip query string and fragment so tokens/params are never written to logs."""
        try:
            parts = urlsplit(url)
            if parts.scheme and parts.netloc:
                return f"{parts.scheme}://{parts.netloc}{parts.path}"
            return parts.path or url
        except Exception:
            return url

    def _record_event(self, bucket: list, entry: str, max_items: int = 15):
        bucket.append(entry)
        if len(bucket) > max_items:
            del bucket[:-max_items]

    def _attach_page_listeners(self, page: Page):
        """Capture browser console errors, uncaught JS errors, and failed HTTP requests for debugging."""
        self._console_errors.clear()
        self._page_errors.clear()
        self._failed_requests.clear()
        self._diagnostics_logged = False

        def on_console(msg):
            if msg.type == "error":
                text = (msg.text or "").replace("\n", " ").strip()[:240]
                if text:
                    self._record_event(self._console_errors, text, max_items=10)

        def on_pageerror(err):
            text = str(err).replace("\n", " ").strip()[:240]
            if text:
                self._record_event(self._page_errors, text, max_items=10)

        def on_requestfailed(req):
            failure = req.failure
            reason = failure if isinstance(failure, str) else (str(failure) if failure else "failed")
            clean_url = self._sanitize_url(req.url)
            self._record_event(self._failed_requests, f"{req.method} FAILED({reason}) {clean_url}")

        def on_response(resp):
            if resp.status >= 400:
                clean_url = self._sanitize_url(resp.url)
                self._record_event(self._failed_requests, f"{resp.request.method} HTTP {resp.status} {clean_url}")

        page.on("console", on_console)
        page.on("pageerror", on_pageerror)
        page.on("requestfailed", on_requestfailed)
        page.on("response", on_response)

    def _log_page_diagnostics(
        self,
        page: Page,
        reason: str,
        expected_selectors: Optional[list] = None,
        level: str = "error",
    ) -> str:
        """Log detailed browser/page state for debugging and return a concise summary string."""
        log_fn = logger.warning if level == "warning" else logger.error
        url = "<unavailable>"
        title = "<unavailable>"
        ready_state = "<unavailable>"
        spinner_count = 0
        body_snippet = ""

        try:
            url = self._sanitize_url(page.url)
        except Exception:
            pass
        try:
            title = page.title() or "<empty>"
        except Exception:
            pass
        try:
            ready_state = page.evaluate("() => document.readyState")
        except Exception:
            pass
        try:
            spinner_count = self._combined_visible_locator(page, self.SPINNER_SELECTORS).count()
        except Exception:
            pass
        try:
            raw_text = page.locator("body").inner_text(timeout=3000)
            body_snippet = re.sub(r"\s+", " ", raw_text).strip()[:280]
        except Exception:
            body_snippet = "<unreadable>"

        details = [
            f"Reason: {reason}",
            f"URL: {url}",
            f"Title: {title}",
            f"readyState: {ready_state}",
            f"Visible spinners: {spinner_count}",
        ]
        if expected_selectors:
            details.append(f"Expected any of: {', '.join(expected_selectors[:8])}")
        if body_snippet:
            details.append(f"Page text: {body_snippet}")
        if self._failed_requests:
            details.append(f"Recent HTTP/network failures: {' | '.join(self._failed_requests[-5:])}")
        if self._console_errors:
            details.append(f"Recent console errors: {' | '.join(self._console_errors[-3:])}")
        if self._page_errors:
            details.append(f"Recent JS errors: {' | '.join(self._page_errors[-3:])}")

        log_fn("--- Diagnostic Snapshot ---\n  " + "\n  ".join(details))
        self._diagnostics_logged = (level == "error")

        # Concise single-line summary suitable for RuntimeError and email alerts
        summary_parts = [f"URL: {url}", f"title: {title}", f"readyState: {ready_state}"]
        if spinner_count:
            summary_parts.append(f"spinners: {spinner_count}")
        if self._failed_requests:
            summary_parts.append(f"last_http_err: {self._failed_requests[-1]}")
        if self._console_errors:
            summary_parts.append(f"last_console_err: {self._console_errors[-1]}")
        if self._page_errors:
            summary_parts.append(f"last_js_err: {self._page_errors[-1]}")
        if body_snippet and body_snippet != "<unreadable>":
            summary_parts.append(f"page_text: '{body_snippet[:140]}'")
        return " | ".join(summary_parts)

    def _combined_visible_locator(self, page: Page, selectors: list):
        """Combine multiple Playwright selectors (including text= and xpath=) filtered to visible elements."""
        loc = page.locator(selectors[0])
        for sel in selectors[1:]:
            loc = loc.or_(page.locator(sel))
        return loc.filter(visible=True)

    def _wait_for_any(self, page: Page, selectors: list, timeout: int = ELEMENT_TIMEOUT_MS) -> bool:
        """Wait until any of the given selectors becomes visible. Returns True if found, False on timeout."""
        if not selectors:
            return False
        if timeout <= 0:
            try:
                return self._combined_visible_locator(page, selectors).count() > 0
            except Exception:
                return False
        try:
            self._combined_visible_locator(page, selectors).first.wait_for(state="visible", timeout=timeout)
            return True
        except PlaywrightTimeoutError:
            return False

    def _find_first_visible(self, page: Page, selectors: list, timeout: int = 0):
        """
        Return the first visible locator matching selectors in priority order.
        If timeout > 0, waits dynamically until at least one selector becomes visible.
        """
        if timeout > 0 and not self._wait_for_any(page, selectors, timeout=timeout):
            return None

        for sel in selectors:
            loc = page.locator(sel).filter(visible=True).first
            try:
                if loc.count() > 0:
                    return loc
            except Exception:
                continue
        return None

    def _wait_until(self, page: Page, predicate, timeout: int = NAV_TIMEOUT_MS, poll_ms: int = 250) -> bool:
        """Wait until predicate() returns truthy or timeout (ms) elapses without blocking Playwright."""
        deadline = time.monotonic() + (timeout / 1000.0)
        while True:
            if predicate():
                return True
            remaining_ms = (deadline - time.monotonic()) * 1000.0
            if remaining_ms <= 0:
                return False
            page.wait_for_timeout(min(poll_ms, max(50, remaining_ms)))

    def _wait_for_spinners_gone(self, page: Page, timeout: int = ELEMENT_TIMEOUT_MS):
        """Wait until any visible loading spinners/overlays disappear."""
        try:
            spinners = self._combined_visible_locator(page, self.SPINNER_SELECTORS)
            if spinners.count() > 0:
                t0 = time.monotonic()
                spinners.first.wait_for(state="hidden", timeout=timeout)
                logger.info(f"Loading spinner cleared in {time.monotonic() - t0:.1f}s")
        except PlaywrightTimeoutError:
            logger.warning(
                f"Loading spinner still visible after {timeout // 1000}s on {self._sanitize_url(page.url)}; continuing..."
            )
        except Exception as e:
            logger.warning(f"Could not check loading spinners: {type(e).__name__}: {e}")

    def _wait_for_page_load(self, page: Page, ready_selectors: Optional[list] = None):
        """Wait dynamically for DOM/network idle, spinners to clear, and optional target elements."""
        t0 = time.monotonic()
        url = self._sanitize_url(page.url)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=self.NAV_TIMEOUT_MS)
        except PlaywrightTimeoutError:
            logger.warning(f"domcontentloaded timed out after {self.NAV_TIMEOUT_MS // 1000}s on {url}; continuing...")

        try:
            page.wait_for_load_state("networkidle", timeout=self.NAV_TIMEOUT_MS)
        except PlaywrightTimeoutError:
            logger.warning(f"networkidle timed out after {self.NAV_TIMEOUT_MS // 1000}s on {url}; continuing...")

        self._wait_for_spinners_gone(page, timeout=self.ELEMENT_TIMEOUT_MS)

        if ready_selectors:
            found = self._wait_for_any(page, ready_selectors, timeout=self.ELEMENT_TIMEOUT_MS)
            if not found:
                logger.warning(
                    f"Timed out after {self.ELEMENT_TIMEOUT_MS // 1000}s waiting for target elements on {url}: "
                    f"{', '.join(ready_selectors[:6])}"
                )

        elapsed = time.monotonic() - t0
        if elapsed >= 1.5:
            logger.info(f"Page settled in {elapsed:.1f}s ({url})")

    def _navigate(self, page: Page, url: str, ready_selectors: Optional[list] = None):
        """Navigate to a URL and wait until the page and optional target elements finish loading."""
        t0 = time.monotonic()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=self.NAV_TIMEOUT_MS)
        except PlaywrightTimeoutError:
            logger.warning(
                f"Initial navigation to {self._sanitize_url(url)} timed out after {self.NAV_TIMEOUT_MS // 1000}s; "
                "waiting for load state..."
            )
        self._wait_for_page_load(page, ready_selectors=ready_selectors)
        logger.info(f"Loaded {self._sanitize_url(page.url)} in {time.monotonic() - t0:.1f}s")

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
        page.set_default_timeout(self.ELEMENT_TIMEOUT_MS)
        page.set_default_navigation_timeout(self.NAV_TIMEOUT_MS)
        self._attach_page_listeners(page)
        return context, page

    def _is_logged_in(self, page: Page, wait_timeout: int = 0) -> bool:
        """Check if current page is an authenticated portal page."""
        current_url = page.url.lower()
        if "/uas/portal/auth/login" in current_url or "login" in current_url:
            return False

        try:
            if wait_timeout > 0:
                found = self._wait_for_any(page, self.AUTH_INDICATORS, timeout=wait_timeout)
                current_url = page.url.lower()
                if "/uas/portal/auth/login" in current_url or "login" in current_url:
                    return False
                return found

            return self._combined_visible_locator(page, self.AUTH_INDICATORS).count() > 0
        except Exception as e:
            logger.warning(f"Error while checking auth state: {type(e).__name__}: {e}")

        return False

    def login(self, page: Page, context: BrowserContext) -> bool:
        """Perform login to greytHR."""
        login_url = f"{self.base_url}/uas/portal/auth/login"
        logger.info(f"Navigating to login page: {login_url}")
        self._navigate(page, login_url, ready_selectors=self.USERNAME_SELECTORS + self.AUTH_INDICATORS)

        # Check if already logged in / redirected
        if self._is_logged_in(page):
            logger.info("Already authenticated!")
            context.storage_state(path=str(config.SESSION_FILE))
            return True

        logger.info(f"Filling credentials for user '{self.user_id}'...")

        # Find username field
        username_el = self._find_first_visible(page, self.USERNAME_SELECTORS, timeout=self.ELEMENT_TIMEOUT_MS)
        if not username_el:
            diag = self._log_page_diagnostics(page, "Username input not found on login page", self.USERNAME_SELECTORS)
            raise RuntimeError(f"Could not find username input on login page ({diag})")

        username_el.click()
        username_el.fill(self.user_id)

        # Find password field
        password_el = self._find_first_visible(page, self.PASSWORD_SELECTORS, timeout=self.ELEMENT_TIMEOUT_MS)
        if not password_el:
            diag = self._log_page_diagnostics(page, "Password input not found on login page", self.PASSWORD_SELECTORS)
            raise RuntimeError(f"Could not find password input on login page ({diag})")

        password_el.click()
        password_el.fill(self.password)

        # Click submit button
        submit_el = self._find_first_visible(page, self.SUBMIT_SELECTORS, timeout=self.ELEMENT_TIMEOUT_MS)
        if not submit_el:
            diag = self._log_page_diagnostics(page, "Submit button not found on login page", self.SUBMIT_SELECTORS)
            raise RuntimeError(f"Could not find submit button on login page ({diag})")

        logger.info("Submitting login form...")
        t_submit = time.monotonic()
        submit_el.click()

        # Check for invalid credentials error or wait until redirected away from login page
        error_indicators = [
            "text=Invalid User ID or Password",
            "text=Invalid credentials",
            ".alert-danger",
            ".error-msg",
        ]

        def login_resolved() -> bool:
            current_url = page.url.lower()
            if "/uas/portal/auth/login" not in current_url and "login" not in current_url:
                return True
            return self._find_first_visible(page, error_indicators, timeout=0) is not None

        resolved = self._wait_until(page, login_resolved, timeout=self.NAV_TIMEOUT_MS)
        if not resolved:
            logger.warning(
                f"Login submit waited {time.monotonic() - t_submit:.1f}s with neither redirect nor error message "
                f"(current URL: {self._sanitize_url(page.url)})"
            )
        else:
            logger.info(
                f"Login submit resolved in {time.monotonic() - t_submit:.1f}s -> {self._sanitize_url(page.url)}"
            )

        err_el = self._find_first_visible(page, error_indicators, timeout=0)
        if err_el:
            err_text = err_el.inner_text().strip()
            diag = self._log_page_diagnostics(page, f"Login rejected with error banner: {err_text}")
            raise RuntimeError(f"Login failed: {err_text} ({diag})")

        # Wait for redirected dashboard to finish loading
        self._wait_for_page_load(page, ready_selectors=self.AUTH_INDICATORS)

        # Verify we reached the dashboard
        if not self._is_logged_in(page):
            logger.warning(
                f"Authenticated dashboard elements not visible yet on {self._sanitize_url(page.url)}; "
                "retrying navigation to /v3/portal/ess/home..."
            )
            self._navigate(
                page,
                f"{self.base_url}/v3/portal/ess/home",
                ready_selectors=self.AUTH_INDICATORS,
            )

        if not self._is_logged_in(page):
            reason = (
                "Still on login page after submitting credentials"
                if "login" in page.url.lower()
                else "Redirected away from login page, but none of the expected dashboard elements became visible"
            )
            diag = self._log_page_diagnostics(page, reason, self.AUTH_INDICATORS)
            page.screenshot(path=str(config.LAST_SCREENSHOT))
            raise RuntimeError(
                f"Failed to confirm login ({reason}). {diag}. Screenshot saved to {config.LAST_SCREENSHOT}"
            )

        logger.info("Login successful! Saving session state...")
        context.storage_state(path=str(config.SESSION_FILE))
        return True

    def _ensure_authenticated(self, page: Page, context: BrowserContext):
        """Navigate to home and verify/perform login."""
        home_url = f"{self.base_url}/v3/portal/ess/home"
        logger.info(f"Opening dashboard: {home_url}")
        try:
            self._navigate(
                page,
                home_url,
                ready_selectors=self.USERNAME_SELECTORS + self.AUTH_INDICATORS,
            )
        except Exception as e:
            logger.warning(f"Initial dashboard load failed ({type(e).__name__}: {e}); checking login state...")

        if not self._is_logged_in(page):
            why = (
                f"redirected to {self._sanitize_url(page.url)}"
                if "login" in page.url.lower()
                else f"no dashboard elements visible on {self._sanitize_url(page.url)}"
            )
            logger.info(f"Session not active or expired ({why}). Logging in...")
            self.login(page, context)
            if "/v3/portal/ess/home" not in page.url.lower():
                self._navigate(page, home_url, ready_selectors=self.AUTH_INDICATORS)
            else:
                self._wait_for_page_load(page, ready_selectors=self.AUTH_INDICATORS)

    def _find_swipe_elements(self, page: Page, timeout: int = OPTIONAL_WAIT_MS) -> dict:
        """Scan page for swipe-related buttons and widgets, waiting dynamically if requested."""
        result = {
            "sign_in_btn": None,
            "sign_out_btn": None,
            "status_text": None,
        }

        if timeout > 0:
            self._wait_for_any(page, self.SIGN_IN_SELECTORS + self.SIGN_OUT_SELECTORS, timeout=timeout)

        # Look for Sign In button
        result["sign_in_btn"] = self._find_first_visible(page, self.SIGN_IN_SELECTORS, timeout=0)

        # Look for Sign Out button
        result["sign_out_btn"] = self._find_first_visible(page, self.SIGN_OUT_SELECTORS, timeout=0)

        # Check for status info text in widget (e.g., last swipe time, signed in / signed out)
        status_loc = self._find_first_visible(page, self.STATUS_SELECTORS, timeout=0)
        if status_loc:
            result["status_text"] = status_loc.inner_text().strip()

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
                loc = page.locator(sel).filter(visible=True).first
                if loc.count() > 0:
                    card_text = loc.inner_text().lower()
                    if "holiday" in card_text:
                        return True, "Holiday indicated on Attendance dashboard"
                    if "on leave" in card_text or "leave approved" in card_text:
                        return True, "On Leave indicated on Attendance dashboard"
                    if "weekly off" in card_text or "rest day" in card_text:
                        return True, "Weekly Off / Rest Day indicated on Attendance dashboard"
        except Exception as e:
            logger.warning(f"Error checking dashboard widget: {type(e).__name__}: {e}")

        # 4. Check Official Holiday Calendar Page
        # Exact URL: https://<domain>/v3/portal/ess/leave/holiday-calendar
        try:
            logger.info("Checking greytHR Holiday calendar (portal/ess/leave/holiday-calendar)...")
            self._navigate(page, f"{self.base_url}/v3/portal/ess/leave/holiday-calendar")
            self._wait_for_any(page, [".holiday-calendar-month"], timeout=self.OPTIONAL_WAIT_MS)

            target_month_str = today.strftime("%b %Y").lower()  # e.g. "oct 2026"
            target_day = today.day

            months = page.locator(".holiday-calendar-month").all()
            for m in months:
                m_title = m.locator(".month-title").first
                if m_title.is_visible():
                    title_text = m_title.inner_text().strip().lower()
                    if target_month_str in title_text:
                        items = m.locator(".month-holiday-list-item").all()
                        for item in items:
                            date_loc = item.locator(".holiday-date").first
                            if date_loc.is_visible():
                                try:
                                    d_num = int(date_loc.inner_text().strip())
                                    if d_num == target_day:
                                        name_loc = item.locator("text-ellipsis, span.text-secondary").first
                                        name = (
                                            name_loc.inner_text().strip()
                                            if name_loc.is_visible()
                                            else item.inner_text().split("\n")[0].strip()
                                        )
                                        return True, f"Declared Company Holiday today: {name}"
                                except ValueError:
                                    continue
        except Exception as e:
            logger.warning(f"Error checking holiday calendar: {type(e).__name__}: {e}")

        # 5. Check Pending Leaves Page
        # Exact URL: https://<domain>/v3/portal/ess/leave/leave-workflow/pending
        try:
            logger.info("Checking greytHR Pending Leaves (portal/ess/leave/leave-workflow/pending)...")
            self._navigate(page, f"{self.base_url}/v3/portal/ess/leave/leave-workflow/pending")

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
            logger.warning(f"Error checking pending leaves: {type(e).__name__}: {e}")

        # 6. Check History (Approved) Leaves Page
        # Exact URL: https://<domain>/v3/portal/ess/leave/leave-workflow/history
        try:
            logger.info("Checking greytHR Approved Leaves (portal/ess/leave/leave-workflow/history)...")
            self._navigate(page, f"{self.base_url}/v3/portal/ess/leave/leave-workflow/history")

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
            logger.warning(f"Error checking history leaves: {type(e).__name__}: {e}")

        # Restore navigation back to Home
        try:
            self._navigate(page, f"{self.base_url}/v3/portal/ess/home", ready_selectors=self.AUTH_INDICATORS)
        except Exception:
            pass

        return False, None

    def get_today_swipe_info(self, page: Page, is_signed_in: bool = False) -> dict:
        """
        Analyze today's attendance swipes to calculate:
        1. Exact worked hours by accumulating intervals from all swipes today (IN -> OUT).
        2. First In and Last Out times.
        3. Real physical biometric detection (ignoring web/remote swipes).
        """
        info = {
            "has_swipes": False,
            "first_in": None,
            "last_out": None,
            "worked_seconds": 0.0,
            "has_biometric": False,
            "biometric_details": None,
            "swipes": [],
            "raw_swipes": [],
        }

        modal_opened = False
        try:
            view_swipes_selectors = [
                "button:has-text('View Swipes')",
                "a:has-text('View Swipes')",
                "button:has-text('Swipes')",
                "a:has-text('Swipes')",
                ".view-swipes",
                "[data-automation-id='view-swipes']",
            ]
            view_swipes_btn = self._find_first_visible(page, view_swipes_selectors, timeout=self.OPTIONAL_WAIT_MS)
            if view_swipes_btn:
                view_swipes_btn.click()
                modal_opened = True

            if modal_opened:
                modal_selectors = ["attendance-swipes-modal", ".modal", "gt-modal"]
                self._wait_for_any(page, modal_selectors, timeout=self.ELEMENT_TIMEOUT_MS)
                try:
                    page.wait_for_load_state("networkidle", timeout=self.ELEMENT_TIMEOUT_MS)
                except PlaywrightTimeoutError:
                    pass
                self._wait_for_spinners_gone(page, timeout=self.ELEMENT_TIMEOUT_MS)

                row_selectors = [
                    "attendance-swipes-modal tbody tr",
                    ".modal tbody tr",
                    "gt-modal tbody tr",
                    ".modal tr",
                    ".swipe-table tr",
                ]
                self._wait_for_any(page, row_selectors, timeout=self.OPTIONAL_WAIT_MS)
                for r_sel in row_selectors:
                    rows = page.locator(r_sel).all()
                    if rows:
                        for r in rows:
                            try:
                                tds = [td.inner_text().strip() for td in r.locator("td").all()]
                                if len(tds) >= 2:
                                    t_str = tds[0]
                                    d_str = tds[1].upper()
                                    door_str = tds[2] if len(tds) >= 3 else "-"
                                else:
                                    text = r.inner_text().strip()
                                    if not text or "Swipe Time" in text or "In/Out" in text:
                                        continue
                                    m_time = re.search(r"\b(\d{1,2}:\d{2}(?::\d{2})?)\b", text)
                                    m_dir = re.search(r"\b(IN|OUT)\b", text, re.IGNORECASE)
                                    if not m_time or not m_dir:
                                        continue
                                    t_str = m_time.group(1)
                                    d_str = m_dir.group(1).upper()
                                    door_str = "-"

                                if re.search(r"\d{1,2}:\d{2}", t_str) and d_str in ("IN", "OUT"):
                                    info["has_swipes"] = True
                                    info["raw_swipes"].append({
                                        "time": t_str,
                                        "direction": d_str,
                                        "door": door_str,
                                    })
                                    info["swipes"].append(f"{t_str} {d_str} ({door_str})")

                                    # True physical biometric check (ignores web/remote/empty door)
                                    door_lower = door_str.lower().strip()
                                    if door_lower not in ["-", "web", "mobile", "ess", "wfh", "portal", "remote"]:
                                        bio_terms = [
                                            "bio", "turnstile", "reader", "gate", "door", "terminal",
                                            "machine", "access", "essl", "zkteco", "matrix", "floor"
                                        ]
                                        if any(kw in door_lower for kw in bio_terms):
                                            info["has_biometric"] = True
                                            info["biometric_details"] = f"{door_str} ({t_str} {d_str})"
                            except Exception:
                                continue
                        if info["raw_swipes"]:
                            break

                # Close the modal cleanly and wait until it disappears
                close_btn = self._find_first_visible(
                    page,
                    [
                        "attendance-swipes-modal button.close",
                        ".modal button.close",
                        "gt-modal button.close",
                        "[aria-label='Close']",
                        "button.close",
                    ],
                    timeout=0,
                )
                if close_btn:
                    close_btn.click()
                    try:
                        self._combined_visible_locator(page, modal_selectors).first.wait_for(
                            state="hidden", timeout=self.OPTIONAL_WAIT_MS
                        )
                    except PlaywrightTimeoutError:
                        pass

            # Fallback: If modal wasn't opened or yielded no swipes, check Attendance Info page
            if not info["raw_swipes"]:
                try:
                    self._navigate(page, f"{self.base_url}/v3/portal/ess/attendance/attendance-info")
                    page_text = page.locator("body").inner_text()
                    m_total = re.search(r"Swipes\s*\(Total:\s*(\d{1,2}):(\d{2})\s*hrs\)", page_text)
                    if m_total:
                        hrs = int(m_total.group(1))
                        mins = int(m_total.group(2))
                        info["has_swipes"] = True
                        info["worked_seconds"] = float(hrs * 3600 + mins * 60)
                except Exception:
                    pass
                finally:
                    if "/v3/portal/ess/home" not in page.url:
                        self._navigate(
                            page,
                            f"{self.base_url}/v3/portal/ess/home",
                            ready_selectors=self.AUTH_INDICATORS,
                        )

        except Exception as e:
            logger.warning(f"Error checking detailed swipe list: {type(e).__name__}: {e}")

        # Compute worked duration from raw swipes
        if info["raw_swipes"]:
            worked_sec, first_in, last_out = calculate_worked_seconds_from_swipes(
                info["raw_swipes"],
                is_currently_signed_in=is_signed_in,
            )
            info["worked_seconds"] = worked_sec
            info["first_in"] = first_in
            info["last_out"] = last_out

        return info

    def get_status(self) -> dict:
        """Check current attendance status without performing a swipe."""
        with sync_playwright() as p:
            context, page = self._create_browser_context(p)
            try:
                self._ensure_authenticated(page, context)
                elements = self._find_swipe_elements(page)

                is_off, off_reason = self.check_holiday_or_leave(page)

                is_signed_in = bool(elements["sign_out_btn"])
                swipe_info = self.get_today_swipe_info(page, is_signed_in=is_signed_in)

                if not elements["sign_out_btn"] and not elements["sign_in_btn"] and swipe_info["raw_swipes"]:
                    sorted_sw = sorted(
                        swipe_info["raw_swipes"],
                        key=lambda s: parse_time_on_today(s["time"]) or datetime.min
                    )
                    is_signed_in = (sorted_sw[-1]["direction"] == "IN")
                    worked_sec, first_in, last_out = calculate_worked_seconds_from_swipes(
                        swipe_info["raw_swipes"],
                        is_currently_signed_in=is_signed_in,
                    )
                    swipe_info["worked_seconds"] = worked_sec
                    swipe_info["first_in"] = first_in
                    swipe_info["last_out"] = last_out

                worked_sec = swipe_info.get("worked_seconds", 0.0)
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
                    "can_sign_in": bool(elements["sign_in_btn"]) or not is_signed_in,
                    "can_sign_out": bool(elements["sign_out_btn"]) or is_signed_in,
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
                    logger.info(f"Current Status: SIGNED OUT (First In: {status['first_in']} | Last Out: {status['last_out']} | Worked: {worked_str} | {deficit_str})")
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
        is_modal_open = self._combined_visible_locator(page, self.WORK_LOCATION_MODAL_INDICATORS).count() > 0
        if not is_modal_open:
            return False

        logger.info(f"📍 'Tell us your work location' modal detected! Selecting '{target_location}'...")

        # 1. Handle location dropdown
        try:
            already_selected = False
            # Check if dropdown text already matches target_location
            dd_btn = page.locator("button.dropdown-button, .dropdown-margin button, button:has(.selected-item-text)").filter(visible=True).first
            if dd_btn.count() > 0:
                txt = dd_btn.inner_text().strip()
                if target_location.lower() in txt.lower():
                    already_selected = True
                    logger.info(f"Location is already selected as '{txt}'.")

            if not already_selected:
                dropdown_triggers = [
                    "button.dropdown-button",
                    ".dropdown-margin button",
                    "button:has(.selected-item-text)",
                    ".dropdown-button",
                    "div.dropdown-margin",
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
                dd_loc = self._find_first_visible(page, dropdown_triggers, timeout=self.OPTIONAL_WAIT_MS)
                if dd_loc:
                    if dd_loc.evaluate("el => el.tagName.toLowerCase()") == "select":
                        dd_loc.select_option(label=target_location)
                        opened = True
                    else:
                        dd_loc.click()
                        opened = True

                if opened:
                    option_selectors = [
                        f".dropdown-menu li:has-text('{target_location}')",
                        f".dropdown-menu span:has-text('{target_location}')",
                        f"li:has-text('{target_location}')",
                        f".dropdown-item:has-text('{target_location}')",
                        f"div[role='option']:has-text('{target_location}')",
                        f".ng-option:has-text('{target_location}')",
                        f"text='{target_location}'",
                    ]
                    if self._wait_for_any(page, option_selectors, timeout=self.ELEMENT_TIMEOUT_MS):
                        for opt_sel in option_selectors:
                            opt_loc = page.locator(opt_sel).filter(visible=True).last
                            if opt_loc.count() > 0:
                                opt_loc.click()
                                logger.info(f"Selected location option: '{target_location}'.")
                                break
        except Exception as e:
            logger.warning(f"Note during location dropdown handling: {type(e).__name__}: {e}")

        # 2. Handle Remarks if needed
        if remarks:
            try:
                textarea = page.locator("textarea[placeholder*='Enter Reason'], textarea").filter(visible=True).first
                if textarea.count() > 0:
                    textarea.fill(remarks)
                    logger.info(f"Filled remarks: '{remarks}'.")
            except Exception as e:
                logger.warning(f"Note during remarks filling: {type(e).__name__}: {e}")

        # 3. Click Submit button in the modal (click auto-waits for enabled/actionable state)
        modal_submit_selectors = [
            f".modal button:has-text('{action_name}')",
            f"gt-modal button:has-text('{action_name}')",
            f"[role='dialog'] button:has-text('{action_name}')",
            f"button.btn-primary:has-text('{action_name}')",
            f"button:has-text('{action_name}')",
            "button.btn-primary",
            "button[name='primary']",
        ]
        clicked = False
        if self._wait_for_any(page, modal_submit_selectors, timeout=self.ELEMENT_TIMEOUT_MS):
            for btn_sel in modal_submit_selectors:
                locs = page.locator(btn_sel).filter(visible=True).all()
                if locs:
                    loc = locs[-1]  # Modal button is typically the last in the DOM
                    logger.info(f"Clicking modal '{action_name}' button ({btn_sel})...")
                    loc.click(timeout=self.ELEMENT_TIMEOUT_MS)
                    clicked = True
                    break
        else:
            self._log_page_diagnostics(
                page,
                f"Work location modal '{action_name}' submit button did not appear within {self.ELEMENT_TIMEOUT_MS // 1000}s",
                modal_submit_selectors,
                level="warning",
            )

        # Wait for modal to close and network/spinners to settle
        if clicked:
            try:
                self._combined_visible_locator(page, self.WORK_LOCATION_MODAL_INDICATORS).first.wait_for(
                    state="hidden", timeout=self.ELEMENT_TIMEOUT_MS
                )
            except PlaywrightTimeoutError:
                logger.warning(
                    f"Work location modal stayed open after {self.ELEMENT_TIMEOUT_MS // 1000}s following '{action_name}' click"
                )
            self._wait_for_page_load(page)
        return clicked

    def _perform_swipe_click(self, page: Page, action: str) -> bool:
        """Find the target swipe button, click it, confirm modal if any, and wait for result."""
        action_name = "Sign In" if action == "in" else "Sign Out"
        opposite_selectors = self.SIGN_OUT_SELECTORS if action == "in" else self.SIGN_IN_SELECTORS
        elements = self._find_swipe_elements(page, timeout=self.ELEMENT_TIMEOUT_MS)
        target_btn = elements["sign_in_btn"] if action == "in" else elements["sign_out_btn"]

        if not target_btn:
            logger.info(f"'{action_name}' button not found on Home. Checking /v3/portal/ess/attendance...")
            self._navigate(
                page,
                f"{self.base_url}/v3/portal/ess/attendance",
                ready_selectors=self.SIGN_IN_SELECTORS + self.SIGN_OUT_SELECTORS,
            )
            elements = self._find_swipe_elements(page, timeout=self.ELEMENT_TIMEOUT_MS)
            target_btn = elements["sign_in_btn"] if action == "in" else elements["sign_out_btn"]

        if not target_btn:
            expected = self.SIGN_IN_SELECTORS if action == "in" else self.SIGN_OUT_SELECTORS
            diag = self._log_page_diagnostics(page, f"'{action_name}' button not found on Home or Attendance page", expected)
            page.screenshot(path=str(config.LAST_SCREENSHOT))
            err = f"Could not find '{action_name}' button ({diag}). Saved screenshot to {config.LAST_SCREENSHOT}"
            raise RuntimeError(err)

        logger.info(f"Clicking '{action_name}' button...")
        target_btn.scroll_into_view_if_needed()
        target_btn.click(timeout=self.ELEMENT_TIMEOUT_MS)

        # Wait dynamically for work location modal, generic confirmation dialog, or updated swipe button
        confirm_selectors = [
            "button:has-text('Confirm')",
            "button:has-text('Yes')",
            ".modal-footer button.btn-primary",
            ".modal button:has-text('Sign In')",
            ".modal button:has-text('Sign Out')",
            "gt-modal button.btn-primary",
            "gt-modal button:has-text('Confirm')",
        ]
        saw_followup = self._wait_for_any(
            page,
            self.WORK_LOCATION_MODAL_INDICATORS + confirm_selectors + opposite_selectors,
            timeout=self.ELEMENT_TIMEOUT_MS,
        )
        if not saw_followup:
            logger.warning(
                f"No modal, confirm dialog, or button state change observed within {self.ELEMENT_TIMEOUT_MS // 1000}s "
                f"after clicking '{action_name}'"
            )

        # Handle "Tell us your work location." modal or other confirmation dialogs
        handled_loc_modal = self._handle_work_location_modal(page, action)

        if not handled_loc_modal:
            c_btn = self._find_first_visible(page, confirm_selectors, timeout=0)
            if c_btn:
                logger.info("Confirmation dialog detected. Clicking confirm...")
                c_btn.click(timeout=self.ELEMENT_TIMEOUT_MS)
                self._wait_for_page_load(page)

        # Wait for the swipe action to settle and the button state to flip
        self._wait_for_page_load(page, ready_selectors=opposite_selectors)
        if self._combined_visible_locator(page, opposite_selectors).count() == 0:
            logger.warning(
                f"Expected opposite swipe button did not appear after '{action_name}' on {self._sanitize_url(page.url)}"
            )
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
                is_off, off_reason = self.check_holiday_or_leave(page)
                if is_off and not force:
                    logger.warning(f"Swipe {action.upper()} skipped: {off_reason}")
                    page.screenshot(path=str(config.LAST_SCREENSHOT))
                    notify_skipped(action, off_reason)
                    return True

                elements = self._find_swipe_elements(page)
                is_signed_in = bool(elements["sign_out_btn"])
                swipe_info = self.get_today_swipe_info(page, is_signed_in=is_signed_in)

                if not elements["sign_out_btn"] and not elements["sign_in_btn"] and swipe_info["raw_swipes"]:
                    sorted_sw = sorted(
                        swipe_info["raw_swipes"],
                        key=lambda s: parse_time_on_today(s["time"]) or datetime.min
                    )
                    is_signed_in = (sorted_sw[-1]["direction"] == "IN")
                    worked_sec, first_in, last_out = calculate_worked_seconds_from_swipes(
                        swipe_info["raw_swipes"],
                        is_currently_signed_in=is_signed_in,
                    )
                    swipe_info["worked_seconds"] = worked_sec
                    swipe_info["first_in"] = first_in
                    swipe_info["last_out"] = last_out

                # 3. SWIPE IN LOGIC
                if action == "in":
                    if swipe_info["has_biometric"] and not force:
                        msg = f"Office biometric punch detected ({swipe_info['biometric_details']}). Office attendance is already marked."
                        logger.warning(msg)
                        notify_office_skipped("in", msg)
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        return True

                    if is_signed_in and not force:
                        msg = f"Already signed in! (First In was {swipe_info['first_in'] or 'earlier today'}). Pass --force to override."
                        logger.warning(msg)
                        notify_info("Sign In Skipped", msg)
                        page.screenshot(path=str(config.LAST_SCREENSHOT))
                        return True

                    self._perform_swipe_click(page, "in")
                    context.storage_state(path=str(config.SESSION_FILE))
                    updated_swipe_info = self.get_today_swipe_info(page, is_signed_in=True)
                    worked_sec = updated_swipe_info.get("worked_seconds", 0.0)
                    first_in = updated_swipe_info.get("first_in") or datetime.now().strftime("%I:%M %p")
                    last_out = updated_swipe_info.get("last_out") or "--"
                    deficit_sec = max(0.0, target_sec - worked_sec)
                    rem_str = f"Needs {format_hours_minutes(deficit_sec)} more" if deficit_sec > 0 else "Completed (>= 8.0h)"
                    status_dict = {
                        "status": "SIGNED IN ✅",
                        "first_in": first_in,
                        "last_out": last_out,
                        "hours_worked": format_hours_minutes(worked_sec),
                        "remaining": rem_str,
                        "location": config.get_work_location(),
                        "calendar": off_reason or "Normal Working Day 💼",
                    }
                    notify_success("in", "Sign In executed successfully", status=status_dict)
                    logger.info("--- Sign In Completed Successfully ---")
                    return True

                # 4. SWIPE OUT LOGIC (WITH 8-HOUR RULE & AUTO-COMPENSATION)
                else:  # action == "out"
                    worked_sec = swipe_info.get("worked_seconds", 0.0)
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
                            status_dict = {
                                "status": "SIGNED OUT 🏁",
                                "first_in": swipe_info.get("first_in") or "--",
                                "last_out": datetime.now().strftime("%I:%M %p"),
                                "hours_worked": worked_str,
                                "remaining": "Completed (>= 8.0h)" if worked_sec >= target_sec else f"Short by {format_hours_minutes(target_sec - worked_sec)}",
                                "location": config.get_work_location(),
                                "calendar": off_reason or "Normal Working Day 💼",
                            }
                            notify_success(
                                "out",
                                f"Sign Out executed successfully ({worked_str} total worked)",
                                status=status_dict,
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
                        status_dict = {
                            "status": "SIGNED OUT 🏁",
                            "first_in": swipe_info.get("first_in") or "--",
                            "last_out": datetime.now().strftime("%I:%M %p"),
                            "hours_worked": final_worked_str,
                            "remaining": "Completed (>= 8.0h)",
                            "location": config.get_work_location(),
                            "calendar": off_reason or "Normal Working Day 💼",
                        }
                        notify_success(
                            "out",
                            f"8-Hour requirement fulfilled ({final_worked_str} total). Signed Out successfully ✅",
                            status=status_dict,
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
                            status_dict = {
                                "status": "SIGNED OUT 🏁",
                                "first_in": swipe_info.get("first_in") or "--",
                                "last_out": datetime.now().strftime("%I:%M %p"),
                                "hours_worked": final_worked_str,
                                "remaining": "Completed (>= 8.0h)",
                                "location": config.get_work_location(),
                                "calendar": off_reason or "Normal Working Day 💼",
                            }
                            notify_success(
                                "out",
                                f"8-Hour requirement fulfilled via compensation ({final_worked_str} total). Signed Out ✅",
                                status=status_dict,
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
                if not self._diagnostics_logged:
                    self._log_page_diagnostics(page, f"Unhandled {type(e).__name__} during {action_name}: {e}")
                try:
                    page.screenshot(path=str(config.LAST_SCREENSHOT))
                except Exception as ss_err:
                    logger.warning(f"Could not save failure screenshot: {type(ss_err).__name__}: {ss_err}")
                notify_failure(action, str(e))
                logger.error(f"Error during {action_name} ({type(e).__name__}): {e}")
                raise
            finally:
                context.close()

