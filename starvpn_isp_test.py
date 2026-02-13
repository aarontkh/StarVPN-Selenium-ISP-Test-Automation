"""
StarVPN ISP Test
===================================================
Tests subdomain availability, domain status, and IP information
across multiple VPN locations (country + region + ISP timeinterval)
using StarVPN (api.starhome.io).

StarVPN runs as a system-wide VPN tunnel. When the client is
connected, all traffic automatically routes through the VPN.
This script uses the StarVPN API to switch the exit location
between test rounds.

Requirements:
    pip install -r requirements.txt

Usage:
    python starvpn_isp_test.py --all
    python starvpn_isp_test.py --all --show
    python starvpn_isp_test.py --country us
    python starvpn_isp_test.py --country us gb
    python starvpn_isp_test.py --run 3
    python starvpn_isp_test.py --run 3 7 12
    python starvpn_isp_test.py --list
"""

import argparse
import subprocess
import json
import os
import sys
import time
import csv
import re
import shutil
import tempfile
import logging
import requests
from datetime import datetime
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import WebDriverException, TimeoutException
from webdriver_manager.chrome import ChromeDriverManager

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

SUBDOMAIN_FILE = "tested_dl_subdomains.txt"
DOMAIN_FILE = "tested_domains.txt"
STARVPN_CONFIG_FILE = "starvpn_config.json"
STARVPN_CREDENTIALS_FILE = "starvpn_credentials.json"
RESULTS_CSV = "test_results.csv"
SCREENSHOT_DIR = "screenshots"
PAGE_LOAD_TIMEOUT = 90
SUBDOMAIN_LOAD_TIMEOUT = 60
VPN_SWITCH_WAIT = 10
MAX_RETRIES = 3

# Errors that get retried within the same browser session (page refresh).
# All other errors close the browser and retry with a fresh browser.
RETRYABLE_IN_SESSION = {"ERR_NETWORK_CHANGED", "ERR_SSL_PROTOCOL_ERROR"}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("starvpn_isp_test.log"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Global: resolved chromedriver path (cached after first lookup)
# ---------------------------------------------------------------------------

_chromedriver_path = None


def get_chromedriver_path():
    """Resolve and cache the chromedriver binary path."""
    global _chromedriver_path
    if _chromedriver_path is not None:
        return _chromedriver_path

    driver_path = ChromeDriverManager(driver_version=None).install()

    if not driver_path.endswith("chromedriver") and not driver_path.endswith("chromedriver.exe"):
        driver_dir = os.path.dirname(driver_path)
        for fname in os.listdir(driver_dir):
            if fname.startswith("chromedriver") and not fname.endswith(".zip"):
                driver_path = os.path.join(driver_dir, fname)
                break

    logger.info("ChromeDriver path: %s", driver_path)
    _chromedriver_path = driver_path
    return _chromedriver_path


# ---------------------------------------------------------------------------
# Chrome Error Detection
# ---------------------------------------------------------------------------

CHROME_ERROR_CODES = [
    "ERR_NAME_NOT_RESOLVED",
    "ERR_CONNECTION_REFUSED",
    "ERR_CONNECTION_TIMED_OUT",
    "ERR_CONNECTION_RESET",
    "ERR_CONNECTION_CLOSED",
    "ERR_INTERNET_DISCONNECTED",
    "ERR_SSL_PROTOCOL_ERROR",
    "ERR_SSL_VERSION_OR_CIPHER_MISMATCH",
    "ERR_CERT_AUTHORITY_INVALID",
    "ERR_CERT_COMMON_NAME_INVALID",
    "ERR_ADDRESS_UNREACHABLE",
    "ERR_NETWORK_CHANGED",
    "ERR_SOCKET_NOT_CONNECTED",
    "ERR_TIMED_OUT",
    "ERR_TOO_MANY_REDIRECTS",
    "ERR_EMPTY_RESPONSE",
    "ERR_ABORTED",
    "DNS_PROBE_FINISHED_NXDOMAIN",
    "DNS_PROBE_FINISHED_NO_INTERNET",
    "DNS_PROBE_FINISHED_BAD_CONFIG",
]


def detect_chrome_error(page_source):
    """Scan page source for Chrome error codes."""
    page_upper = page_source.upper()
    for code in CHROME_ERROR_CODES:
        if code in page_upper:
            return code

    page_lower = page_source.lower()
    if "this site can" in page_lower and "reached" in page_lower:
        match = re.search(r"(ERR_[A-Z_]+|DNS_[A-Z_]+)", page_source, re.IGNORECASE)
        if match:
            return match.group(1).upper()
        return "SITE_CANNOT_BE_REACHED"

    return None


def detect_chrome_error_from_exception(exc):
    """Extract Chrome error code from a WebDriverException message."""
    error_text = str(exc)
    match = re.search(r"(ERR_[A-Z_]+|DNS_[A-Z_]+)", error_text, re.IGNORECASE)
    if match:
        return match.group(1).upper()
    if "timeout" in error_text.lower():
        return "ERR_TIMED_OUT"
    return "UNKNOWN_ERROR"


def get_chrome_error_from_driver(driver):
    """Try to extract a Chrome error code from the current browser state."""
    try:
        page_source = driver.page_source
        error_code = detect_chrome_error(page_source)
        if error_code:
            return error_code
    except Exception:
        pass

    try:
        title = driver.title or ""
        title_upper = title.upper()
        for code in CHROME_ERROR_CODES:
            if code in title_upper:
                return code
        if "not found" in title.lower() or "can't be reached" in title.lower():
            return "SITE_CANNOT_BE_REACHED"
    except Exception:
        pass

    return None


# ---------------------------------------------------------------------------
# VPN Connectivity Check
# ---------------------------------------------------------------------------


def check_vpn_connectivity():
    """Verify the StarVPN client is connected."""
    print("\n" + "=" * 60)
    print("  StarVPN ISP Test - VPN Connectivity Check")
    print("=" * 60)
    print("\n  Checking if StarVPN is connected...")

    try:
        result = subprocess.run(
            ["curl", "-s", "--max-time", "15", "http://ip-api.com/json/?fields=66846719"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if result.returncode != 0 or not result.stdout.strip():
            print("\n  FAILED - Could not reach ip-api.com")
            print("  Check your internet connection.")
            print("=" * 60 + "\n")
            return None

        data = json.loads(result.stdout)
        if data.get("status") != "success":
            print("\n  FAILED - ip-api.com returned an error")
            print("=" * 60 + "\n")
            return None

        ip = data.get("query", "unknown")
        country = data.get("country", "unknown")
        isp = data.get("isp", "unknown")
        is_proxy = data.get("proxy", False)
        is_hosting = data.get("hosting", False)

        print(f"\n  Current IP:      {ip}")
        print(f"  Country:         {country}")
        print(f"  ISP:             {isp}")

        if is_proxy or is_hosting:
            print(f"  VPN detected:    Yes")
        else:
            print(f"  VPN detected:    Not confirmed (may still be connected)")

        print(f"\n  CONNECTED - Proceeding with tests")
        print("=" * 60 + "\n")
        logger.info("VPN check passed - IP: %s, Country: %s, ISP: %s", ip, country, isp)
        return data

    except subprocess.TimeoutExpired:
        print("\n  FAILED - Connection timed out")
        print("=" * 60 + "\n")
        return None
    except json.JSONDecodeError:
        print("\n  FAILED - Invalid response from ip-api.com")
        print("=" * 60 + "\n")
        return None
    except FileNotFoundError:
        print("\n  FAILED - curl is not installed")
        print("=" * 60 + "\n")
        return None
    except Exception as exc:
        print(f"\n  FAILED - {exc}")
        print("=" * 60 + "\n")
        return None


# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------


def get_local_datetime():
    """Return current local date and time formatted for the report."""
    now = datetime.now()
    date_str = now.strftime("%d-%m-%Y")
    hour = now.strftime("%I").lstrip("0")
    minute = now.strftime("%M")
    ampm = now.strftime("%p").lower()
    time_str = f"{hour}.{minute}{ampm}"
    return date_str, time_str


def fetch_ip_info():
    """Call ip-api.com via curl and return parsed JSON."""
    logger.info("Fetching IP information from ip-api.com")
    try:
        result = subprocess.run(
            ["curl", "-s", "http://ip-api.com/json/?fields=66846719"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        data = json.loads(result.stdout)
        if data.get("status") == "success":
            logger.info(
                "IP info retrieved - IP: %s  ISP: %s  Location: %s, %s",
                data.get("query"),
                data.get("isp"),
                data.get("regionName"),
                data.get("country"),
            )
            return data
        logger.error("ip-api returned non-success status: %s", data)
        return None
    except Exception as exc:
        logger.error("Failed to fetch IP info: %s", exc)
        return None


def create_chrome_driver(show_browser=False):
    """
    Create a fresh Chrome WebDriver with a clean temporary profile.
    Returns (driver, temp_profile_dir) tuple.
    """
    temp_profile = tempfile.mkdtemp(prefix="starvpn_isp_test_")

    chrome_options = Options()

    if not show_browser:
        chrome_options.add_argument("--headless=new")

    chrome_options.add_argument(f"--user-data-dir={temp_profile}")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--ignore-certificate-errors")
    chrome_options.add_argument("--disable-extensions")
    chrome_options.add_argument("--disable-popup-blocking")
    chrome_options.add_argument("--disable-application-cache")
    chrome_options.add_argument("--disable-cache")
    chrome_options.add_argument("--disk-cache-size=0")
    chrome_options.add_argument("--aggressive-cache-discard")
    chrome_options.add_argument("--dns-prefetch-disable")
    chrome_options.add_argument("--no-first-run")
    chrome_options.add_argument("--no-default-browser-check")

    driver_path = get_chromedriver_path()
    service = Service(executable_path=driver_path)
    driver = webdriver.Chrome(service=service, options=chrome_options)
    driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
    return driver, temp_profile


def close_browser(driver, temp_profile=None):
    """Safely close the browser and clean up the temp profile."""
    if driver:
        try:
            driver.quit()
        except Exception:
            pass
    if temp_profile and os.path.exists(temp_profile):
        try:
            shutil.rmtree(temp_profile, ignore_errors=True)
        except Exception:
            pass


def load_lines_from_file(filepath, label="items"):
    """Read non-empty lines from a text file."""
    if not os.path.exists(filepath):
        logger.error("File not found: %s", filepath)
        return []
    with open(filepath, "r") as fh:
        lines = [line.strip() for line in fh if line.strip()]
    logger.info("Loaded %d %s from %s", len(lines), label, filepath)
    return lines


def load_subdomains():
    """Load subdomain URLs from file."""
    return load_lines_from_file(SUBDOMAIN_FILE, "subdomains")


def load_domains():
    """Load domain URLs from file."""
    return load_lines_from_file(DOMAIN_FILE, "domains")


def domain_display_name(url):
    """Extract display name from URL: https://example.com -> example.com"""
    return url.replace("https://", "").replace("http://", "").rstrip("/")


def domain_csv_column(url):
    """Generate CSV column header from URL: https://example.com -> example.com Status"""
    return f"{domain_display_name(url)} Status"


def domain_screenshot_label(url):
    """Generate screenshot label from URL: https://pulsebrowser.net -> pulsebrowser_net"""
    name = domain_display_name(url)
    return name.replace(".", "_").replace("/", "_")


def extract_subdomain_label(url):
    """Extract the short label like 'get1' from a full URL."""
    match = re.search(r"https?://(get\d+)\.", url)
    if match:
        return match.group(1)
    return url


def build_csv_headers(domain_urls):
    """Build CSV headers dynamically based on the domain list."""
    headers = [
        "Date",
        "Time",
        "ISP",
        "Tested IP",
        "Location",
        "ASN",
        "Blocked DL Subdomains",
    ]
    for url in domain_urls:
        headers.append(domain_csv_column(url))
    return headers


# ---------------------------------------------------------------------------
# Test Functions (with retry logic)
# ---------------------------------------------------------------------------


def _try_load_page(driver, url, timeout, wait_after=3):
    """
    Attempt to load a URL in the given driver.
    Returns (success: bool, error_code: str or None).
    On success, error_code is None.
    On failure, error_code is the Chrome error string.
    """
    try:
        driver.set_page_load_timeout(timeout)
        driver.get(url)
        time.sleep(wait_after)

        error_code = detect_chrome_error(driver.page_source)
        if error_code:
            return False, error_code

        return True, None

    except TimeoutException:
        error_code = "ERR_TIMED_OUT"
        chrome_error = get_chrome_error_from_driver(driver)
        if chrome_error:
            error_code = chrome_error
        return False, error_code

    except WebDriverException as exc:
        error_code = detect_chrome_error_from_exception(exc)
        chrome_error = get_chrome_error_from_driver(driver)
        if chrome_error:
            error_code = chrome_error
        return False, error_code


def test_subdomain(url, show_browser=False):
    """
    Test a subdomain URL with up to MAX_RETRIES attempts.
    In-session retryable errors (ERR_NETWORK_CHANGED, ERR_SSL_PROTOCOL_ERROR)
    refresh within the same browser. All other errors close and open a fresh browser.
    Returns True if loaded/redirected successfully, False if blocked.
    """
    label = extract_subdomain_label(url)

    for attempt in range(1, MAX_RETRIES + 1):
        driver = None
        temp_profile = None
        try:
            driver, temp_profile = create_chrome_driver(show_browser)

            # In-session retry loop for transient errors
            in_session_attempts = 0
            while True:
                success, error_code = _try_load_page(driver, url, SUBDOMAIN_LOAD_TIMEOUT)

                if success:
                    current_url = driver.current_url.lower()
                    if "pulsebrowser.com" in current_url:
                        logger.info("  [OK] %s - Redirected to pulsebrowser.com", label)
                    else:
                        logger.info("  [OK] %s - Page loaded (current URL: %s)", label, current_url)
                    return True

                # Failed — check if in-session retryable
                in_session_attempts += 1
                if error_code in RETRYABLE_IN_SESSION and in_session_attempts < MAX_RETRIES:
                    logger.info("  [RETRY] %s - %s (in-session retry %d/%d)", label, error_code, in_session_attempts, MAX_RETRIES)
                    time.sleep(3)
                    continue
                break  # Exit in-session loop, go to fresh-browser retry

        except Exception as exc:
            error_code = "UNEXPECTED"
            if driver:
                chrome_error = get_chrome_error_from_driver(driver)
                if chrome_error:
                    error_code = chrome_error
        finally:
            close_browser(driver, temp_profile)

        # If this wasn't the last attempt, retry with a fresh browser
        if attempt < MAX_RETRIES:
            logger.info("  [RETRY] %s - %s (fresh browser attempt %d/%d)", label, error_code, attempt, MAX_RETRIES)
            time.sleep(3)
        else:
            logger.info("  [BLOCKED] %s - %s (failed after %d attempts)", label, error_code, MAX_RETRIES)

    return False


def test_domain(url, ip_info, date_str, show_browser=False):
    """
    Test a domain URL with up to MAX_RETRIES attempts.
    In-session retryable errors refresh within the same browser.
    All other errors close and open a fresh browser.
    Returns "PASS" or "FAIL".
    """
    display = domain_display_name(url)
    screenshot_label = domain_screenshot_label(url)
    logger.info("Testing domain: %s", display)

    for attempt in range(1, MAX_RETRIES + 1):
        driver = None
        temp_profile = None
        try:
            driver, temp_profile = create_chrome_driver(show_browser)

            # In-session retry loop for transient errors
            in_session_attempts = 0
            while True:
                success, error_code = _try_load_page(driver, url, PAGE_LOAD_TIMEOUT, wait_after=5)

                if success:
                    logger.info("  [PASS] %s", display)
                    return "PASS"

                in_session_attempts += 1
                if error_code in RETRYABLE_IN_SESSION and in_session_attempts < MAX_RETRIES:
                    logger.info("  [RETRY] %s - %s (in-session retry %d/%d)", display, error_code, in_session_attempts, MAX_RETRIES)
                    time.sleep(3)
                    continue
                break  # Exit in-session loop

        except Exception as exc:
            error_code = "UNEXPECTED"
            if driver:
                chrome_error = get_chrome_error_from_driver(driver)
                if chrome_error:
                    error_code = chrome_error
        finally:
            # Save screenshot on final failure attempt
            if attempt == MAX_RETRIES and driver:
                save_fail_screenshot(driver, screenshot_label, ip_info, date_str)
            close_browser(driver, temp_profile)

        # If this wasn't the last attempt, retry with a fresh browser
        if attempt < MAX_RETRIES:
            logger.info("  [RETRY] %s - %s (fresh browser attempt %d/%d)", display, error_code, attempt, MAX_RETRIES)
            time.sleep(3)
        else:
            logger.info("  [FAIL] %s - %s (failed after %d attempts)", display, error_code, MAX_RETRIES)

    return "FAIL"


def save_fail_screenshot(driver, label, ip_info, date_str):
    """Save a screenshot on domain test failure."""
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    region = ip_info.get("regionName", "Unknown").replace(" ", "")
    country = ip_info.get("country", "Unknown").replace(" ", "")
    tested_ip = ip_info.get("query", "Unknown")
    filename = f"{date_str}_{region}_{country}_{tested_ip}_{label}_FAIL.png"
    filepath = os.path.join(SCREENSHOT_DIR, filename)
    try:
        driver.save_screenshot(filepath)
        logger.info("  Screenshot saved: %s", filepath)
    except Exception as exc:
        logger.error("  Failed to save screenshot: %s", exc)


def write_csv_row(row_data, headers):
    """Append a row to the CSV results file, creating headers if needed."""
    file_exists = os.path.exists(RESULTS_CSV)
    with open(RESULTS_CSV, "a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=headers)
        if not file_exists:
            writer.writeheader()
        writer.writerow(row_data)
    logger.info("Result row written to %s", RESULTS_CSV)


# ---------------------------------------------------------------------------
# StarVPN Integration (api.starhome.io)
# ---------------------------------------------------------------------------


def load_starvpn_config():
    """Load StarVPN schedule from config file and credentials from credentials file."""
    if not os.path.exists(STARVPN_CONFIG_FILE):
        logger.error("StarVPN config file not found: %s", STARVPN_CONFIG_FILE)
        return None
    if not os.path.exists(STARVPN_CREDENTIALS_FILE):
        logger.error(
            "StarVPN credentials file not found: %s\n"
            "  Copy starvpn_credentials.example.json to starvpn_credentials.json\n"
            "  and fill in your credentials from https://www.starvpn.com/dashboard/index.php?m=dashboard&page=api",
            STARVPN_CREDENTIALS_FILE,
        )
        return None

    with open(STARVPN_CONFIG_FILE, "r") as fh:
        config = json.load(fh)
    with open(STARVPN_CREDENTIALS_FILE, "r") as fh:
        credentials = json.load(fh)

    config.update(credentials)
    return config


def refresh_ip(config):
    """Force a new IP by calling the ip_update_now command."""
    logger.info("Requesting IP refresh (ip_update_now)")

    payload = {
        "email": config["email"],
        "auth_token": config["auth_token"],
        "custom": config.get("custom", 1),
        "command": "ip_update_now",
        "port": config.get("port", "1"),
        "ip_type": config.get("ip_type", "Rotating IP"),
    }

    api_url = config.get("api_url", "https://api.starhome.io")

    try:
        response = requests.post(
            api_url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        logger.info(
            "IP refresh response [HTTP %s]: %s",
            response.status_code,
            response.text[:500],
        )

        if response.status_code == 200:
            resp_data = {}
            try:
                resp_data = response.json()
            except Exception:
                pass
            if resp_data.get("result") == "error":
                logger.error("IP refresh error: %s", resp_data.get("message", "Unknown"))
                return False
            logger.info("IP refresh requested successfully")
            return True
        else:
            logger.error("IP refresh returned HTTP %s", response.status_code)
            return False

    except Exception as exc:
        logger.error("IP refresh request failed: %s", exc)
        return False


_last_tested_ip = None


def switch_vpn(config, entry):
    """POST to api.starhome.io to update the VPN exit location."""
    country_name = entry["country_name"]
    country_code = entry["country"]
    region_code = entry["region"]
    region_label = entry["region_label"]
    timeinterval = entry["timeinterval"]

    logger.info(
        "Switching VPN exit to %s - %s (country=%s, region=%s, timeinterval=%s)",
        country_name, region_label, country_code, region_code, timeinterval,
    )

    payload = {
        "email": config["email"],
        "auth_token": config["auth_token"],
        "custom": config.get("custom", 1),
        "command": "update_ip_configuration",
        "port": config.get("port", "1"),
        "ip_type": config.get("ip_type", "Rotating IP"),
        "country": country_code,
        "region": region_code,
        "timeinterval": timeinterval,
    }

    api_url = config.get("api_url", "https://api.starhome.io")

    try:
        response = requests.post(
            api_url,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        logger.info(
            "StarVPN API response [HTTP %s]: %s",
            response.status_code,
            response.text[:500],
        )

        if response.status_code == 200:
            resp_data = {}
            try:
                resp_data = response.json()
            except Exception:
                pass

            if resp_data.get("result") == "error":
                logger.error(
                    "StarVPN API error for %s - %s: %s",
                    country_name, region_label,
                    resp_data.get("message", "Unknown error"),
                )
                return False

            logger.info(
                "VPN exit updated to %s - %s (%s)",
                country_name, region_label, timeinterval,
            )
        else:
            logger.error(
                "StarVPN API returned HTTP %s for %s - %s",
                response.status_code, country_name, region_label,
            )
            return False

    except Exception as exc:
        logger.error("StarVPN API request failed: %s", exc)
        return False

    logger.info("Waiting %d seconds for VPN to update", VPN_SWITCH_WAIT)
    time.sleep(VPN_SWITCH_WAIT)

    # Verify the exit IP and refresh if it matches the previous round
    global _last_tested_ip
    verify_ip_info = fetch_ip_info()
    if verify_ip_info:
        current_ip = verify_ip_info.get("query", "")
        actual_country = verify_ip_info.get("countryCode", "").lower()

        if _last_tested_ip and current_ip == _last_tested_ip:
            logger.info(
                "IP %s is same as previous round. Forcing IP refresh.",
                current_ip,
            )
            refresh_ip(config)
            logger.info("Waiting %d seconds for new IP to take effect", VPN_SWITCH_WAIT)
            time.sleep(VPN_SWITCH_WAIT)

            verify_ip_info = fetch_ip_info()
            if verify_ip_info:
                new_ip = verify_ip_info.get("query", "")
                actual_country = verify_ip_info.get("countryCode", "").lower()
                if new_ip == current_ip:
                    logger.warning("IP still %s after refresh. Proceeding anyway.", new_ip)
                else:
                    logger.info("IP refreshed: %s -> %s", current_ip, new_ip)

        if actual_country == country_code:
            logger.info(
                "VPN verified - exiting from %s (%s)",
                verify_ip_info.get("country"), verify_ip_info.get("query"),
            )
        else:
            logger.warning(
                "VPN exit mismatch - expected %s but got %s (%s). Proceeding anyway.",
                country_code.upper(), actual_country.upper(),
                verify_ip_info.get("country"),
            )

    return True


# ---------------------------------------------------------------------------
# Schedule Filtering
# ---------------------------------------------------------------------------


def filter_schedule(schedule, country_codes=None, run_indices=None):
    """Return a filtered subset of the schedule."""
    if run_indices:
        filtered = []
        for i in run_indices:
            if 1 <= i <= len(schedule):
                filtered.append(schedule[i - 1])
            else:
                logger.warning("Run index %d is out of range (1-%d), skipping", i, len(schedule))
        return filtered

    if country_codes:
        codes = [c.lower() for c in country_codes]
        return [e for e in schedule if e["country"].lower() in codes]

    return schedule


def print_schedule(schedule):
    """Print the full schedule as a numbered list."""
    current_country = None
    for idx, entry in enumerate(schedule, start=1):
        country_name = entry["country_name"]
        if country_name != current_country:
            current_country = country_name
            print(f"\n  {country_name} ({entry['country']})")
        print(
            f"    {idx:3d}.  {entry['region_label']:<30s}  "
            f"region={entry['region']:<12s}  timeinterval={entry['timeinterval']}"
        )
    print(f"\n  Total: {len(schedule)} test rounds\n")


# ---------------------------------------------------------------------------
# Core Test Runner
# ---------------------------------------------------------------------------


def run_single_test_round(config, entry, round_num, total_rounds, domain_urls, csv_headers, show_browser=False, skip_subdomains=False, skip_domains=False):
    """Execute one full test round."""
    logger.info("-" * 60)
    logger.info(
        "Round %d/%d: %s - %s (country=%s, region=%s, timeinterval=%s)",
        round_num, total_rounds,
        entry["country_name"],
        entry["region_label"],
        entry["country"],
        entry["region"],
        entry["timeinterval"],
    )
    logger.info("-" * 60)

    # Step 1 - Switch VPN exit location
    switched = switch_vpn(config, entry)
    if not switched:
        logger.error(
            "Failed to switch VPN to %s - %s. Skipping this round.",
            entry["country_name"], entry["region_label"],
        )
        return

    date_str, time_str = get_local_datetime()

    # Step 2 - IP information
    ip_info = fetch_ip_info()
    if ip_info is None:
        logger.error("Cannot proceed without IP information. Skipping this round.")
        return

    isp = ip_info.get("isp", "")
    tested_ip = ip_info.get("query", "")
    region_name = ip_info.get("regionName", "")
    country = ip_info.get("country", "")
    location = f"{region_name}, {country}" if region_name else country
    asn = ip_info.get("as", "")

    global _last_tested_ip
    _last_tested_ip = tested_ip

    logger.info("=" * 60)
    logger.info("TESTING  %s %s  IP: %s  Location: %s", date_str, time_str, tested_ip, location)
    logger.info("=" * 60)

    # Step 3 - Test DL subdomains (fresh browser per URL, retry up to MAX_RETRIES)
    blocked_str = "SKIPPED"
    if skip_subdomains:
        logger.info("Skipping DL subdomain tests (--skip-subdomains)")
    else:
        subdomains = load_subdomains()
        blocked_labels = []

        logger.info("Testing %d DL subdomains", len(subdomains))
        for url in subdomains:
            passed = test_subdomain(url, show_browser)
            if not passed:
                blocked_labels.append(extract_subdomain_label(url))

        blocked_str = ", ".join(blocked_labels) if blocked_labels else "None"
        logger.info("Blocked DL Subdomains: %s", blocked_str)

    # Step 4 - Test domains (fresh browser per URL, retry up to MAX_RETRIES)
    domain_results = {}
    if skip_domains:
        logger.info("Skipping domain tests (--skip-domains)")
        for url in domain_urls:
            domain_results[domain_csv_column(url)] = "SKIPPED"
    else:
        for url in domain_urls:
            result = test_domain(url, ip_info, date_str, show_browser)
            domain_results[domain_csv_column(url)] = result

    # Step 5 - Write results
    row = {
        "Date": date_str,
        "Time": time_str,
        "ISP": isp,
        "Tested IP": tested_ip,
        "Location": location,
        "ASN": asn,
        "Blocked DL Subdomains": blocked_str,
    }
    for url in domain_urls:
        col = domain_csv_column(url)
        row[col] = domain_results.get(col, "")

    write_csv_row(row, csv_headers)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser():
    parser = argparse.ArgumentParser(
        prog="starvpn_isp_test",
        description="StarVPN ISP Test - Domain Availability Test Automation",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python starvpn_isp_test.py --list                    Show all 51 test rounds
  python starvpn_isp_test.py --all                     Run all (headless)
  python starvpn_isp_test.py --all --show              Run all (visible browser)
  python starvpn_isp_test.py --country us --show       Run US rounds (visible)
  python starvpn_isp_test.py --country us gb           Run US + UK rounds
  python starvpn_isp_test.py --country gb --repeat 3   Run UK rounds 3 times
  python starvpn_isp_test.py --run 1 --show            Run round #1 (visible)
  python starvpn_isp_test.py --run 2 5 10              Run rounds #2, #5, #10
  python starvpn_isp_test.py --all --repeat 5          Run all 51 rounds 5 times
        """,
    )

    group = parser.add_mutually_exclusive_group(required=True)

    group.add_argument("--all", action="store_true", help="Run all 51 test rounds")
    group.add_argument("--country", nargs="+", metavar="CODE", help="Run all rounds for one or more country codes")
    group.add_argument("--run", nargs="+", type=int, metavar="N", help="Run specific round numbers (1-based)")
    group.add_argument("--list", action="store_true", help="Show the full numbered schedule and exit")

    parser.add_argument("--show", action="store_true", default=False, help="Show the browser window instead of running headless")
    parser.add_argument("--repeat", type=int, default=1, metavar="N", help="Repeat the selected rounds N times (default: 1)")
    parser.add_argument("--skip-subdomains", action="store_true", default=False, help="Skip all DL subdomain tests")
    parser.add_argument("--skip-domains", action="store_true", default=False, help="Skip all domain tests")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    # Load config
    vpn_config = load_starvpn_config()
    if vpn_config is None:
        print("ERROR: Could not load configuration. See log for details.")
        sys.exit(1)

    full_schedule = vpn_config.get("schedule", [])
    if not full_schedule:
        print("ERROR: Schedule is empty in starvpn_config.json")
        sys.exit(1)

    # --list
    if args.list:
        print("\nStarVPN ISP Test - Full Schedule")
        print("=" * 60)
        print_schedule(full_schedule)
        print("Country codes: be, ca, fr, de, it, nl, es, gb, us")
        return

    # Load domain list and build CSV headers
    domain_urls = load_domains()
    if not domain_urls:
        print("ERROR: No domains found in %s" % DOMAIN_FILE)
        sys.exit(1)
    csv_headers = build_csv_headers(domain_urls)

    # VPN connectivity check
    vpn_check = check_vpn_connectivity()
    if vpn_check is None:
        print("Aborting. Please check your internet connection and StarVPN client.")
        sys.exit(1)

    # Resolve chromedriver once at startup
    logger.info("Resolving ChromeDriver (latest matching version)...")
    get_chromedriver_path()

    show_browser = args.show
    skip_subdomains = args.skip_subdomains
    skip_domains = args.skip_domains

    if skip_subdomains and skip_domains:
        print("ERROR: Cannot skip both subdomains and domains. Nothing to test.")
        sys.exit(1)

    if show_browser:
        logger.info("Browser mode: VISIBLE (--show)")
    else:
        logger.info("Browser mode: HEADLESS")
    if skip_subdomains:
        logger.info("Skipping: DL subdomain tests (--skip-subdomains)")
    if skip_domains:
        logger.info("Skipping: Domain tests (--skip-domains)")

    # Filter schedule
    if args.all:
        selected = full_schedule
    elif args.country:
        selected = filter_schedule(full_schedule, country_codes=args.country)
    elif args.run:
        selected = filter_schedule(full_schedule, run_indices=args.run)
    else:
        selected = []

    if not selected:
        print("No matching test rounds found. Use --list to see available rounds.")
        sys.exit(1)

    # Run
    repeat_count = max(1, args.repeat)
    logger.info("StarVPN ISP Test - Starting")
    logger.info("Domains to test: %s", ", ".join(domain_display_name(u) for u in domain_urls))
    logger.info("Selected %d of %d total rounds, repeating %d time(s)", len(selected), len(full_schedule), repeat_count)
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)

    total_per_cycle = len(selected)
    total_all = total_per_cycle * repeat_count

    round_num = 0
    for cycle in range(1, repeat_count + 1):
        if repeat_count > 1:
            logger.info("=" * 60)
            logger.info("CYCLE %d/%d", cycle, repeat_count)
            logger.info("=" * 60)

        for idx, entry in enumerate(selected, start=1):
            round_num += 1
            run_single_test_round(vpn_config, entry, round_num, total_all, domain_urls, csv_headers, show_browser, skip_subdomains, skip_domains)

    logger.info("=" * 60)
    logger.info("All %d test rounds complete. Results saved to %s", total_all, RESULTS_CSV)
    logger.info("Screenshots (if any) saved to %s/", SCREENSHOT_DIR)
    logger.info("=" * 60)


if __name__ == "__main__":
    main()
