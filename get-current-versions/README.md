# Thales Product Version Scraper

**Version**: `1.0.10`

A lightweight Python scraping utility that automatically fetches, tracks, and logs the current latest release versions for:
1.  **Thales CipherTrust Data Security Platform (CDSP)** products.
2.  **CipherTrust Transparent Encryption (CTE)** components and OS agents.
3.  **Luna Network HSM 7** components.
4.  **Data Security Fabric (DSF)** components.
5.  **Data Security Posture Management (DSPM)**.
6.  **AI Security Fabric (AISF)** (pre-release).

---

## Features

-   **Dynamic CDSP Discovery**: Queries the Zoomin categories tree API to dynamically locate all current CDSP products on `docs-cybersec.thalesgroup.com`.
-   **CipherTrust Manager Release Support**: Parses the CipherTrust Manager release model page for the current LTS releases (scheduled-patch and support end dates) and the list of versions that have reached end of support, and reports changes to either. Shown first in every output format, with the current latest CipherTrust Manager release (taken from the CDSP product list).
-   **Granular CTE Version Scraping**: Fetches OS-specific patch release versions and release dates directly from dedicated release notes pages for:
    -   CTE for Windows
    -   CTE for Linux
    -   CTE for AIX
    -   CTE UserSpace (CTE-U)
    -   CTE for Kubernetes (CTE-K8s)
-   **Luna HSM Table Scraping**: Scrapes the component version grid directly from the MadCap Flare static homepage on `thalesdocs.com`.
-   **Luna HSM FIPS Certification**: Reads the FIPS-validated firmware lists from the Luna [FIPS Compliance](https://www.thalesdocs.com/gphsm/luna/7/docs/network/Content/compliance/fips.htm) page, one row per NIST certificate (standard and level, validated firmware versions, recommended version), and reports whether the latest Luna HSM and Luna Backup HSM 7 firmware releases are FIPS-validated. New certificates and newly validated versions show up as changes.
-   **DSF Component Scraping**: Each DSF component (DAM, DRA, DSF Hub, FAM, Imperva Data Protection Agent) publishes one release-notes bundle per release (`v15.4-dam-release-notes`, …). The scraper probes for the newest bundle and reads its latest patch, release date, and notes (e.g. the DSF Hub LTS version).
-   **DSPM and AISF Release Tracking**: Data Security Posture Management (DSPM) and AI Security Fabric (AISF) are separate products, each with its own section. Their release notes name releases by date, so each is reported with its newest release date, plus any tag on that release such as "controlled availability" in the notes. The version is `GA` for a release tagged "(GA)" or any later release, and `Pre-release` before that; if release titles start carrying a version number, that version is used instead. DSPM releases are listed at `release-notes/dspm-releases/`, one level below the release notes landing page. The DSPM section also lists the newest Gateway and Classification Scanner package versions from their release tables, with the DSPM release date they shipped with, their support status and download KB article.
-   **CTE Compatibility Links**: The CTE section links to the CTE Compatibility Matrix (pre-filtered to RHEL 10) and to the CipherTrust Manager ↔ CTE compatible-versions view.
-   **Change Detection**: Compares the scraped versions from the current run against the previous execution's state, detailing additions, removals, and version number/release date changes.
-   **State History**: Automatically archives the previous run to `last.json` and saves the current state to `current.json` with an ISO 8601 creation timestamp.
-   **HTML Report**: Optionally emits a standalone, nicely formatted HTML page (`--html`) with one table per product group and a highlighted change list.
-   **Zero Dependencies**: Written purely in Python using built-in standard libraries (`urllib`, `re`, `json`, `argparse`, `os`, `html`, `datetime`).

---

## Prerequisites

-   Python 3.6 or higher.
-   An active internet connection to query the Thales documentation portals.

---

## Installation

No external packages or installation steps are required. Simply download or clone this repository to your system:

```bash
git clone https://github.com/soconnor73/projects.git
cd projects/get-current-versions
```

---

## Running the Script

Execute the script from your terminal using Python:

### 1. Default Run (Recommended)
Displays a clean, sorted text table of all CipherTrust, CTE, Luna, DSF, DSPM, and AISF products. Automatically saves the full JSON data to `current.json` (archiving any existing state to `last.json`) and prints detected version changes.
```bash
python get_versions.py
```

### 2. Include Documentation Homepage URLs
Add the `--show-urls` flag to append the homepage URL column to the terminal output:
```bash
python get_versions.py --show-urls
```

### 3. Markdown Formatting
Outputs the results formatted as a Markdown table (handy for generating reports or documentation):
```bash
python get_versions.py -f markdown
```

### 4. HTML Report
Add the `--html` flag to also write a standalone, styled HTML page with formatted tables for every product group (plus a detected-changes list). The console/Markdown output is still printed as usual.
```bash
# Write to the default file (versions.html in the working directory)
python get_versions.py --html

# Write to a specific path
python get_versions.py --html ./dist/versions.html
```
The generated file is self-contained (inline CSS, no external assets) and safe to open directly in a browser or share.

### 5. Display Script Version
```bash
python get_versions.py --version
```

---

## Docker

The repo ships a container that runs the scan once on start-up, re-runs it **every day at local midnight**, and serves the generated `versions.html` over HTTP on container port 80. It uses only the Python standard library (no web framework).

Three compose files are provided; all read the image tag from `VERSION` in `.env`:

| File | Use | Exposure |
|------|-----|----------|
| `docker-compose-local.yml` | local runs / QA | publishes host port **3210** → container 80 |
| `docker-compose-staging.yml` | staging (`cargo.apoapsis.xyz`), behind Traefik | no published port; `Host(\`ver.apoapsis.xyz\`)` on the external `proxy_network` |
| `docker-compose-prod.yml` | production, behind Traefik | no published port; `Host(\`ver.thalescryptolabs.com\`)` on the external `proxy_network` |

### Build & run (local)
```bash
cd get-current-versions

# with docker compose (recommended)
docker compose -f docker-compose-local.yml up -d --build

# or plain docker
docker build -t thales-version-scraper .
docker run -d --name thales-version-scraper \
    -p 3210:80 \
    -e TZ=America/New_York \
    thales-version-scraper
```

Then open `http://localhost:3210/` — `/` and `/index.html` both serve `versions.html`. While the first scan is running a lightweight placeholder page is served and auto-refreshes.

Everything runs inside the container: nothing is mounted from the host. State
files (`current.json` / `last.json`) and the report are ephemeral and rebuilt
from scratch each time the container starts — the boot scan means the page is
current within a minute of every restart.

### Configuration

| Variable   | Default  | Purpose                                                        |
|------------|----------|---------------------------------------------------------------|
| `TZ`       | `UTC`    | Time zone that defines when "midnight" is (needs a valid tz name, e.g. `Europe/Dublin`). |
| `PORT`     | `80`     | Port the HTTP server listens on inside the container.          |
| `DATA_DIR` | `/data`  | In-container directory for `current.json`, `last.json`, and `versions.html`. |

A `HEALTHCHECK` polls the HTTP server every 30s.

### How the schedule works

`serve.py` supervises everything in one process:
- on start it writes a placeholder, kicks off a background scan, and starts the HTTP server immediately;
- a scheduler thread sleeps until the next local midnight, runs `get_versions.py --html /data/versions.html`, and repeats.

---

## File Lifecycle

When the script runs, it manages database state in the current working directory:

-   `current.json`: Holds the output of the most recent scrape.
-   `last.json`: Holds the output of the previous scrape (created by moving `current.json` before writing the new one).

### JSON State Format Example
```json
{
  "timestamp": "2026-08-31T11:56:38.123456-05:00",
  "ciphertrust_products": [
    {
      "title": "CipherTrust Manager",
      "version": "v2.24 (latest)",
      "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cm/page/get_started/index.html"
    }
  ],
  "cm_release_support": {
    "lts_releases": [
      {
        "title": "2.23.x-LTS",
        "note": "This is the most current and preferred LTS version.",
        "patches_until": "Q2 2028",
        "support_until": "Q2 2030",
        "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cm/page/admin/cm_admin/cm_release_model/index.html"
      }
    ],
    "end_of_support": ["2.10.x and older", "2.12.x", "2.13.x", "2.14.x"],
    "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cm/page/admin/cm_admin/cm_release_model/index.html",
    "latest_release": "v2.24"
  },
  "cte_components": [
    {
      "title": "CTE for Windows",
      "version": "7.9.0.127",
      "date": "2026-08-21",
      "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cte/page/release-notes/windows-rn/index.html"
    },
    {
      "title": "CTE for Linux",
      "version": "7.9.0.127",
      "date": "2026-08-21",
      "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cte/page/release-notes/linux-rn/index.html"
    },
    {
      "title": "CTE for AIX",
      "version": "7.9.0.22",
      "date": "2026-02-10",
      "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cte/page/release-notes/aix-rn/index.html"
    },
    {
      "title": "CTE UserSpace",
      "version": "10.6.0.53",
      "date": "2026-08-11",
      "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cteu/page/release-notes/index.html"
    },
    {
      "title": "CTE for Kubernetes",
      "version": "1.7.0.34",
      "date": "2026-01-07",
      "homepage": "https://docs-cybersec.thalesgroup.com/bundle/latest-cdsp-cte-k8s/page/release-notes/index.html"
    }
  ],
  "luna_hsm_components": [
    {
      "title": "Luna Appliance Software",
      "version": "7.9.1",
      "date": "February 2026",
      "homepage": "https://www.thalesdocs.com/gphsm/luna/7/docs/network/Content/CRN/Luna/appliance/7-9-1.htm"
    }
  ],
  "dsf_components": [
    {
      "title": "Data Risk Analytics (DRA)",
      "version": "v15.4.0.40 (Patch 40)",
      "date": "September 22, 2026",
      "notes": "",
      "homepage": "https://docs-cybersec.thalesgroup.com/bundle/v15.4-dra-release-notes/page/main-page.htm"
    }
  ]
}
```

---

## Site Notes (for maintainers)

How the scraped Thales sites are built, so you know where to look when a scraper breaks. Last checked 2026-09-25.

### docs-cybersec.thalesgroup.com (Zoomin portal)

The portal is a JavaScript single-page app, so fetching a portal URL returns an empty shell. Content comes from the backend API (no auth; send a browser `User-Agent`):

| Endpoint | Returns |
|---|---|
| `https://docs-cybersec-be.thalesgroup.com/api/categories` | Category tree. The CDSP node (`id == "CDSP"`) has `subLinks[].route` values like `/bundle/<bundle>/page/...` |
| `.../api/bundle/<bundle>` | Bundle metadata. The latest version is the label with `subjectHeadId == "productversionid"` (its `navtitle`) |
| `.../api/bundle/<bundle>/page/<path>` | The rendered HTML of one page (e.g. CTE release notes) |

The human-facing link for the same page is `https://docs-cybersec.thalesgroup.com/bundle/<bundle>/page/<path>`.

The CipherTrust Manager release-model page (`latest-cdsp-cm`, `admin/cm_admin/cm_release_model/index.html`) states LTS and end-of-support dates in plain sentences, not a table. Any scraper for it has to match text (e.g. `2.23.x-LTS release. ... patches until Q2 2028 and support until Q2 2030`) and should fall back to "Unknown" when the wording changes.

### CTE Compatibility Matrix (`/cte-con/`)

`https://docs-cybersec.thalesgroup.com/cte-con/` is a portal route that loads a separate Angular app from `https://thalesdocs.com/ctp/cte/cte-cm/` (`runtime.js`, `polyfills.js`, `main.js`). The same app also runs on its own at that `thalesdocs.com` address and accepts the same query parameters. It needs JavaScript, so `curl` only sees the shell.

`sideBarIndex` selects the view:

| Index | View | Index | View |
|---|---|---|---|
| 0 | Linux Platform (default) | 5 | DSM |
| 1 | Windows Platform | 6 | CipherTrust Manager |
| 2 | AIX Platform | 7 | CTE for Kubernetes |
| 3 | CTE Release Support Status | 8 | CTE-Userspace |
| 4 | Application | 9 | CDSPaaS |

- **Linux view filter:** `?OsMajor=RHEL%2010&OsMinor=all&Kernel=all&selectedOsMajor=RHEL%2010`
- **CipherTrust Manager view:** `?sideBarIndex=6&radioOption=0&firstOption=All&secondOption=All`. `radioOption` is 0 for LINUX/WINDOWS and 1 for AIX. `firstOption`/`secondOption=All` are required; without them the table renders empty.
- **Data sources:** the platform matrices come from `https://thalesdocs.com/ctp/cte/cte-cm/assets/{linux,aix,windows}.json`. The CipherTrust Manager ↔ CTE mapping is built into `main.js`, not a separate file.

To check what a deep link actually renders, use headless Chrome with a fresh profile:

```bash
chrome --headless=new --disable-gpu --user-data-dir=./tmp-profile \
  --virtual-time-budget=20000 --dump-dom "<url>" > dom.html
```

Then search the text after `<app-root` (the portal shell puts a lot of config JSON first).

### thalesdocs.com Luna HSM 7

`https://www.thalesdocs.com/gphsm/luna/7/docs/network/Content/Home_Luna.htm` is static MadCap Flare HTML, so no API is needed. Each component row is a `TableStyle-Page-Body[EB]-Column1-Body1` cell holding a link like `CRN/...` with text "Name X.Y.Z", followed by a date cell.

The page sometimes lists the same row twice (as of 2026-09-25: "Luna Backup HSM 7 Firmware 7.9.3"). Duplicate rows in the output come from the page itself, not the parser, so remove repeated rows before change detection.
