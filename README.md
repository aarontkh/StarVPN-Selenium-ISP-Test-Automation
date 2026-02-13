# StarVPN ISP Test

Automated testing tool that verifies domain and subdomain availability across multiple geographic locations and ISPs using StarVPN for IP rotation.

---

## How It Works

```
┌─────────────────┐                                 ┌──────────────────────┐
│  Test Machine    │    1. StarVPN client connected  │  StarVPN Client      │
│                  │ ◀─────── all traffic routed ──▶│  (system-wide VPN)   │
│                  │                                 └──────────────────────┘
│                  │    2. API switches exit location
│  starvpn_isp_test  │ ──────────────────────────────▶ api.starhome.io
│                  │
│  Chrome + curl   │    3. Tests run normally — traffic goes through VPN
│                  │ ──────────────────────────────▶ target websites
└─────────────────┘
```

StarVPN runs as a **system-wide VPN tunnel**. When the client is connected, all traffic on the machine automatically routes through the VPN. This script uses the StarVPN API to change *where* the VPN exits (country, region, ISP) between test rounds.

Each test round:
1. Calls the StarVPN API to set the exit location (country + region + ISP)
2. Waits for the VPN to update, then verifies the exit IP
3. If the IP is the same as the previous round, forces an IP refresh via `ip_update_now`
4. For each URL: opens a **fresh Chrome browser** (clean temp profile), tests the URL, closes and deletes the profile
5. Writes results to CSV

**Every URL gets a completely clean browser** — fresh temp user profile with no cached DNS, cookies, history, or session data.

**Every test retries up to 3 times** before concluding a failure — transient errors like `ERR_NETWORK_CHANGED` and `ERR_SSL_PROTOCOL_ERROR` retry within the same browser session, while all other errors close the browser and retry with a fresh one.

---

## Prerequisites

- **Python 3.8+**
- **Google Chrome** installed
- **StarVPN client** installed, running, and connected
- **StarVPN API credentials** (see setup below)

---

## Setup

### 1. Install Python dependencies

```bash
pip install -r requirements.txt
```

### 2. Install Chrome

```bash
# Ubuntu/Debian:
sudo apt install -y chromium-browser
# macOS:
brew install --cask google-chrome
# Windows: Download from https://www.google.com/chrome/
```

### 3. Configure StarVPN credentials

Copy the example credentials file and fill in your details:

```bash
cp starvpn_credentials.example.json starvpn_credentials.json
```

Edit `starvpn_credentials.json` with your credentials:

```json
{
    "api_url": "https://api.starhome.io",
    "email": "your_email@example.com",
    "auth_token": "your_auth_token_here",
    "custom": 1,
    "port": "1",
    "ip_type": "Rotating IP"
}
```

**Where to find your credentials:**

Go to the StarVPN API dashboard: https://www.starvpn.com/dashboard/index.php?m=dashboard&page=api

You will see the control options example JSON payload on the page. Match each field to your `starvpn_credentials.json`:

| Field | Where to find it | Notes |
|-------|-----------------|-------|
| **email** | Shown in the example JSON payload on the API page | Your StarVPN account email |
| **auth_token** | Shown in the example JSON payload. Click "Create Auth Token" if you don't have one | Your API authentication token |
| **custom** | Shown as "username" on the dashboard UI. Appears as `"custom": 1` in the example payload | Typically `1` by default |
| **port** | Shown in the example payload. Refers to the **slot number** your account is currently using | Check which slot is active on your dashboard. Usually `"1"` for single-slot accounts |
| **ip_type** | Shown in the example payload | Usually `"Rotating IP"` |
| **api_url** | The URL the curl example sends to | Always `https://api.starhome.io` |

Verify your values match the example payload shown on your API dashboard page. If any value differs from the example file, update `starvpn_credentials.json` accordingly.

> **⚠️ Never commit `starvpn_credentials.json` to git.** It is already in `.gitignore`. The example file `starvpn_credentials.example.json` is safe to commit.

### 4. Connect StarVPN and verify

```bash
# Connect StarVPN client first, then:
curl http://ip-api.com/json/

# Verify schedule loads:
python starvpn_isp_test.py --list
```

---

## Usage

**Always connect StarVPN client first, then run:**

### Show all available test rounds

```bash
python starvpn_isp_test.py --list
```

### Run all 51 test rounds

```bash
python starvpn_isp_test.py --all                        # headless
python starvpn_isp_test.py --all --show                  # visible browser
```

### Run by country

```bash
python starvpn_isp_test.py --country us                  # 30 US rounds
python starvpn_isp_test.py --country gb --show            # 4 UK rounds, visible
python starvpn_isp_test.py --country us gb               # US + UK (34 rounds)
python starvpn_isp_test.py --country it es               # Italy + Spain (7 rounds)
```

### Run specific rounds by number

```bash
python starvpn_isp_test.py --run 1                       # Belgium only
python starvpn_isp_test.py --run 6 --show                # France, visible
python starvpn_isp_test.py --run 2 5 10                  # specific rounds
python starvpn_isp_test.py --run 18 19 20 21             # all UK rounds
```

Use `--list` to see round numbers.

### Repeat rounds

```bash
python starvpn_isp_test.py --country gb --repeat 3       # 4 UK rounds × 3 = 12 total
python starvpn_isp_test.py --country us --repeat 2        # 30 US rounds × 2 = 60 total
python starvpn_isp_test.py --all --repeat 5               # 51 rounds × 5 = 255 total
python starvpn_isp_test.py --run 41 --repeat 5 --show     # US New York × 5, visible
```

When repeating, the script automatically detects if the IP is the same as the previous round and forces an IP refresh via the StarVPN `ip_update_now` API.

### CLI flags summary

| Flag | Description |
|------|-------------|
| `--all` | Run all 51 test rounds |
| `--country CODE [CODE...]` | Run all rounds for one or more country codes |
| `--run N [N...]` | Run specific round numbers (1-based) |
| `--list` | Show the full numbered schedule and exit |
| `--show` | Show the browser window instead of running headless |
| `--repeat N` | Repeat the selected rounds N times (default: 1) |

---

## Adding / Removing Domains to Test

Edit `tested_domains.txt` — one URL per line:

```
https://pulsebrowser.net
https://getpulsebrowser.com
https://browsergo.com
https://pulseupdate.com
https://newdomain.com
```

The CSV result columns are generated dynamically from this file. Each domain gets a `<domain> Status` column (e.g. `newdomain.com Status`). Add a line, and the next test run will automatically include it in both testing and results.

Similarly, edit `tested_dl_subdomains.txt` to add or remove DL subdomains.

---

## Country Codes

| Code | Country        | Rounds | Detail |
|------|----------------|--------|--------|
| `be` | Belgium        | 1      | Random region |
| `ca` | Canada         | 4      | Alberta, British Columbia, Ontario, Quebec |
| `fr` | France         | 1      | Ile-de-France (Bouygues) |
| `de` | Germany        | 3      | Baden, Bayern, Nordrhein |
| `it` | Italy          | 3      | Telecom Italia, Vodafone, Wind |
| `nl` | Netherlands    | 1      | Random region |
| `es` | Spain          | 4      | Digi, Orange, Telefonica, Vodafone |
| `gb` | United Kingdom | 4      | Scotland BT/Virgin, England Sky/TalkTalk |
| `us` | United States  | 30     | AL, AZ, CA, CO, DC, FL, GA, IL, IN, IA, KS, LA, MD, MA, MI, MN, MO, NV, NJ, NY, NC, OH, OR, PA, SC, TN, TX, VA, WA, WY |
|      | **Total**      | **51** | |

---

## Full Schedule Reference

```
  Belgium (be)
     1.  Random                          region=random       timeinterval=sticky

  Canada (ca)
     2.  Alberta                         region=ab           timeinterval=sticky
     3.  British Columbia                region=bc           timeinterval=sticky
     4.  Ontario                         region=on           timeinterval=sticky
     5.  Quebec                          region=qc           timeinterval=sticky

  France (fr)
     6.  Ile-de-France                   region=ile          timeinterval=stickybouygues

  Germany (de)
     7.  Baden                           region=baden        timeinterval=sticky
     8.  Bayern                          region=bayern       timeinterval=sticky
     9.  Nordrhein                       region=nordrhein    timeinterval=sticky

  Italy (it)
    10.  Random (Telecom Italia)         region=random       timeinterval=stickytelecomitalia
    11.  Random (Vodafone)               region=random       timeinterval=stickyvodafone
    12.  Random (Wind)                   region=random       timeinterval=stickywind

  Netherlands (nl)
    13.  Random                          region=random       timeinterval=sticky

  Spain (es)
    14.  Random (Digi)                   region=random       timeinterval=stickydigi
    15.  Random (Orange)                 region=random       timeinterval=stickyorange
    16.  Random (Telefonica)             region=random       timeinterval=stickytelefonica
    17.  Random (Vodafone)               region=random       timeinterval=stickyvodafone

  United Kingdom (gb)
    18.  Scotland (BT)                   region=sct          timeinterval=stickybt
    19.  Scotland (Virgin)               region=sct          timeinterval=stickyvirgin
    20.  England (Sky)                   region=eng          timeinterval=stickysky
    21.  England (TalkTalk)              region=eng          timeinterval=stickytalktalk

  United States (us)
    22.  Alabama                         region=al           timeinterval=sticky
    23.  Arizona                         region=az           timeinterval=sticky
    24.  California                      region=ca           timeinterval=sticky
    25.  Colorado                        region=co           timeinterval=sticky
    26.  District of Columbia            region=dc           timeinterval=sticky
    27.  Florida                         region=fl           timeinterval=sticky
    28.  Georgia                         region=ga           timeinterval=sticky
    29.  Illinois                        region=il           timeinterval=sticky
    30.  Indiana                         region=in           timeinterval=sticky
    31.  Iowa                            region=ia           timeinterval=sticky
    32.  Kansas                          region=ks           timeinterval=sticky
    33.  Louisiana                       region=la           timeinterval=sticky
    34.  Maryland                        region=md           timeinterval=sticky
    35.  Massachusetts                   region=ma           timeinterval=sticky
    36.  Michigan                        region=mi           timeinterval=sticky
    37.  Minnesota                       region=mn           timeinterval=sticky
    38.  Missouri                        region=mo           timeinterval=sticky
    39.  Nevada                          region=nv           timeinterval=sticky
    40.  New Jersey                      region=nj           timeinterval=sticky
    41.  New York                        region=ny           timeinterval=sticky
    42.  North Carolina                  region=nc           timeinterval=sticky
    43.  Ohio                            region=oh           timeinterval=sticky
    44.  Oregon                          region=or           timeinterval=sticky
    45.  Pennsylvania                    region=pa           timeinterval=sticky
    46.  South Carolina                  region=sc           timeinterval=sticky
    47.  Tennessee                       region=tn           timeinterval=sticky
    48.  Texas                           region=tx           timeinterval=sticky
    49.  Virginia                        region=va           timeinterval=sticky
    50.  Washington                      region=wa           timeinterval=sticky
    51.  Wyoming                         region=wy           timeinterval=sticky
```

---

## What Gets Tested

Each round performs these checks (each in a fresh browser with a clean temp profile):

| Test | Source | Pass Condition | Fail Action |
|------|--------|----------------|-------------|
| **DL Subdomains** | `tested_dl_subdomains.txt` | Redirects to pulsebrowser.com | Blocked labels listed |
| **Domains** | `tested_domains.txt` | Page loads without error | Screenshot saved |

Default domains in `tested_domains.txt`:
- `pulsebrowser.net` → "pulsebrowser.net Status" column
- `getpulsebrowser.com` → "getpulsebrowser.com Status" column
- `browsergo.com` → "browsergo.com Status" column
- `pulseupdate.com` → "pulseupdate.com Status" column

Add any new domain to `tested_domains.txt` and it will automatically appear as a new column in the CSV results.

---

## Error Handling

### Retry Logic

**All tests retry up to 3 times before concluding failure.** There are two levels of retry:

1. **In-session retry** — for `ERR_NETWORK_CHANGED` and `ERR_SSL_PROTOCOL_ERROR`, the page is refreshed within the same browser instance
2. **Fresh-browser retry** — for all other errors, the browser is closed and a new clean browser is opened

```
  [RETRY] get1 - ERR_NETWORK_CHANGED (in-session retry 1/3)
  [OK] get1 - Redirected to pulsebrowser.com

  [RETRY] browsergo.com - ERR_NAME_NOT_RESOLVED (fresh browser attempt 1/3)
  [RETRY] browsergo.com - ERR_NAME_NOT_RESOLVED (fresh browser attempt 2/3)
  [FAIL] browsergo.com - ERR_NAME_NOT_RESOLVED (failed after 3 attempts)
```

### Chrome Error Codes

All failures log the actual Chrome error code:

```
[FAIL] pulsebrowser.net - ERR_NAME_NOT_RESOLVED (failed after 3 attempts)
[BLOCKED] get14 - ERR_CONNECTION_REFUSED (failed after 3 attempts)
```

### IP Refresh on Repeat

When using `--repeat`, if the new round gets the same IP as the previous one, the script automatically calls the StarVPN `ip_update_now` API to force a fresh IP.

---

## Output Files

| File | Description |
|------|-------------|
| `test_results.csv` | One row per round — columns generated dynamically from domain list |
| `screenshots/` | Failure screenshots: `DD-MM-YYYY_Region_Country_IP_domain_FAIL.png` |
| `starvpn_isp_test.log` | Full execution log with timestamps and Chrome error codes |

CSV columns: Date, Time, ISP, Tested IP, Location, ASN, Blocked DL Subdomains, then one `<domain> Status` column per domain in `tested_domains.txt`.

---

## Project Files

| File | Git | Purpose |
|------|-----|---------|
| `starvpn_isp_test.py` | ✅ tracked | Main test script |
| `tested_dl_subdomains.txt` | ✅ tracked | DL subdomain URLs to test (one per line) |
| `tested_domains.txt` | ✅ tracked | Domain URLs to test (one per line) |
| `starvpn_config.json` | ✅ tracked | Test schedule (countries, regions, ISPs) |
| `starvpn_credentials.example.json` | ✅ tracked | Template for credentials (safe to commit) |
| `starvpn_credentials.json` | ❌ gitignored | Your actual API credentials (never commit) |
| `requirements.txt` | ✅ tracked | Python dependencies |
| `.gitignore` | ✅ tracked | Git ignore rules |
| `README.md` | ✅ tracked | This file |
| `test_results.csv` | ❌ gitignored | Test output |
| `screenshots/` | ❌ gitignored | Failure screenshots |
| `starvpn_isp_test.log` | ❌ gitignored | Execution log |

---

## Git Setup

### Initial setup (first time)

```bash
# 1. Navigate to your project folder
cd C:\Users\smart\StarVPN_ISP_Test

# 2. Copy all project files into this folder

# 3. Initialise the git repo
git init

# 4. Verify credentials are ignored (should show nothing)
git status | findstr credentials.json
# If starvpn_credentials.json appears, check .gitignore

# 5. Stage all files
git add .

# 6. First commit
git commit -m "Initial commit - StarVPN ISP Test automation"

# 7. Create the repo on GitHub/GitLab/Bitbucket, then:
git remote add origin https://github.com/YOUR_USERNAME/StarVPN_ISP_Test.git
git branch -M main
git push -u origin main
```

### After making changes

```bash
git status
git diff
git add .
git commit -m "Description of what you changed"
git push
```

### New team member setup

```bash
# 1. Clone the repo
git clone https://github.com/YOUR_USERNAME/StarVPN_ISP_Test.git
cd StarVPN_ISP_Test

# 2. Install dependencies
pip install -r requirements.txt

# 3. Create your credentials file from the template
cp starvpn_credentials.example.json starvpn_credentials.json

# 4. Edit starvpn_credentials.json with your own StarVPN API credentials
#    Find them at: https://www.starvpn.com/dashboard/index.php?m=dashboard&page=api
#    Match the values in the example JSON payload shown on your dashboard

# 5. Connect StarVPN client

# 6. Run tests
python starvpn_isp_test.py --list
python starvpn_isp_test.py --all
```

---

## Customisation

| Setting | Location | Default |
|---------|----------|---------|
| **Domains to test** | `tested_domains.txt` | pulsebrowser.net, getpulsebrowser.com, browsergo.com, pulseupdate.com |
| **DL Subdomains** | `tested_dl_subdomains.txt` | get1–get36.pulsebrowser.net |
| **Test rounds** | `schedule` array in `starvpn_config.json` | 51 rounds across 9 countries |
| **Page load timeout** | `PAGE_LOAD_TIMEOUT` in script | 90 seconds |
| **Subdomain load timeout** | `SUBDOMAIN_LOAD_TIMEOUT` in script | 60 seconds |
| **VPN switch wait** | `VPN_SWITCH_WAIT` in script | 10 seconds |
| **Max retries per test** | `MAX_RETRIES` in script | 3 |
| **In-session retryable errors** | `RETRYABLE_IN_SESSION` in script | ERR_NETWORK_CHANGED, ERR_SSL_PROTOCOL_ERROR |
