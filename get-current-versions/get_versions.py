import urllib.request
import urllib.error
import json
import ssl
import re
import argparse
import sys
import os
import base64
import html as html_lib
from datetime import datetime

# Disable SSL verification issues if any
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

__version__ = "1.0.11"

API_HOST = "https://docs-cybersec-be.thalesgroup.com"
PORTAL_HOST = "https://docs-cybersec.thalesgroup.com"
# CTE Compatibility Matrix, pre-filtered to RHEL 10 (the most common CTE Linux platform)
CTE_COMPAT_MATRIX_URL = f"{PORTAL_HOST}/cte-con/?OsMajor=RHEL%2010&OsMinor=all&Kernel=all&selectedOsMajor=RHEL%2010"
# Which CTE agent versions each CipherTrust Manager release supports
# sideBarIndex=6 is the CipherTrust Manager view, radioOption=0 is LINUX/WINDOWS;
# firstOption/secondOption=All are needed or the table renders empty
CTE_CM_COMPAT_URL = f"{PORTAL_HOST}/cte-con/?sideBarIndex=6&radioOption=0&firstOption=All&secondOption=All"
# CipherTrust Manager release model page: LTS support dates and end-of-support versions (prose, not a table)
CM_RELEASE_MODEL_PAGE = ("latest-cdsp-cm", "admin/cm_admin/cm_release_model/index.html")

def get_json(url: str) -> dict:
    """Helper to fetch JSON data from a URL."""
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, context=ctx, timeout=15) as response:
        return json.loads(response.read().decode('utf-8', errors='ignore'))

def extract_bundle_names_from_categories() -> list[str]:
    """
    Part 1 & 2: Fetches the categories tree from the Zoomin backend API,
    locates the CDSP node, and extracts all unique bundle names.
    """
    categories_url = f"{API_HOST}/api/categories"
    try:
        categories = get_json(categories_url)
    except Exception as e:
        print(f"Error fetching categories from {categories_url}: {e}", file=sys.stderr)
        return []

    # Find the CDSP node in the category tree
    def find_node(node):
        if isinstance(node, dict):
            if node.get("id") == "CDSP":
                return node
            for child in node.get("children", []):
                found = find_node(child)
                if found:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = find_node(item)
                if found:
                    return found
        return None

    cdsp_node = find_node(categories)
    if not cdsp_node:
        print("CDSP Category node not found in the documentation tree.", file=sys.stderr)
        return []

    # Recursively traverse CDSP node to find all routes/links
    bundle_names: set[str] = set()
    
    def traverse_links(node):
        if isinstance(node, dict):
            for link in node.get("subLinks", []):
                route = link.get("route") or ""
                # Extract bundle name from route e.g., /bundle/latest-cdsp-cte/page/...
                match = re.search(r'/bundle/([^/]+)/page/', route)
                if match:
                    bundle_names.add(match.group(1))
            for child in node.get("children", []):
                traverse_links(child)
        elif isinstance(node, list):
            for item in node:
                traverse_links(item)

    traverse_links(cdsp_node)
    return sorted(list(bundle_names))

def fetch_product_details(bundle_name: str) -> dict[str, str]:
    """
    Part 3: Fetches details for a specific bundle, extracts its title,
    landing page path, and the current release version marked '(latest)'.
    """
    bundle_url = f"{API_HOST}/api/bundle/{bundle_name}"
    try:
        data = get_json(bundle_url)
        bundle = data.get("bundle") or {}
        title = bundle.get("title") or bundle_name
        landing_page = bundle.get("landing_page") or "index.html"
        
        # Build home page link
        homepage = f"{PORTAL_HOST}/bundle/{bundle_name}/page/{landing_page}"
        
        # Find latest version in labels metadata
        version = "N/A (SaaS/Cloud)" if bundle_name == "cdsp-cdspaas" else "Unknown"
        labels = bundle.get("labels", [])
        for label in labels:
            if label.get("subjectHeadId") == "productversionid":
                version = label.get("navtitle", "Unknown")
                break
                
        return {
            "title": title,
            "version": version,
            "homepage": homepage
        }
    except Exception as e:
        return {
            "title": bundle_name,
            "version": f"Error: {e}",
            "homepage": f"{PORTAL_HOST}/bundle/{bundle_name}"
        }

def fetch_cte_components() -> list[dict[str, str]]:
    """
    Fetches and parses the CipherTrust Transparent Encryption (CTE) component
    and agent versions from their respective OS and platform release notes pages.
    """
    cte_specs = [
        {
            "title": "CTE for Windows",
            "bundle": "latest-cdsp-cte",
            "page": "release-notes/windows-rn/index.html",
        },
        {
            "title": "CTE for Linux",
            "bundle": "latest-cdsp-cte",
            "page": "release-notes/linux-rn/index.html",
        },
        {
            "title": "CTE for AIX",
            "bundle": "latest-cdsp-cte",
            "page": "release-notes/aix-rn/index.html",
        },
        {
            "title": "CTE UserSpace",
            "bundle": "latest-cdsp-cteu",
            "page": "release-notes/index.html",
        },
        {
            "title": "CTE for Kubernetes",
            "bundle": "latest-cdsp-cte-k8s",
            "page": "release-notes/index.html",
        }
    ]

    components = []

    def extract_version_and_date(html: str) -> tuple[str, str]:
        # Strategy 1: Look for <h[1-6]> tags containing version numbers (e.g., 7.9.0.127, 10.6.0.53)
        heading_pattern = re.compile(r'<h([1-6])[^>]*>\s*(?:v\.?|CTE\s+)?(\d+(?:\.\d+){2,3})\s*</h\1>', re.IGNORECASE)
        match = heading_pattern.search(html)
        if match:
            version = match.group(2).strip()
            after_text = html[match.end():match.end() + 600]
            date_match = re.search(r'Release Date:\s*([A-Za-z0-9,\s-]+?)(?:<|\n|$)', after_text, re.IGNORECASE)
            date = date_match.group(1).strip() if date_match else ""
            return version, date

        # Strategy 2: Look for table rows with Product/Version (e.g., CTE for Kubernetes table)
        table_row_pattern = re.compile(r'<tr[^>]*>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>', re.DOTALL | re.IGNORECASE)
        for row_m in table_row_pattern.finditer(html):
            col2 = re.sub(r'<[^>]+>', '', row_m.group(2)).strip()
            if re.match(r'^\d+(?:\.\d+){2,3}$', col2):
                version = col2
                before_text = html[:row_m.start()]
                date_match = re.findall(r'Release Date:\s*([A-Za-z0-9,\s-]+?)(?:<|\n|$)', before_text, re.IGNORECASE)
                date = date_match[-1].strip() if date_match else ""
                return version, date

        # Strategy 3: Fallback regex search
        date_match = re.search(r'Release Date:\s*([A-Za-z0-9,\s-]+?)(?:<|\n|$)', html, re.IGNORECASE)
        date = date_match.group(1).strip() if date_match else ""
        ver_match = re.search(r'\b(\d+(?:\.\d+){2,3})\b', html)
        version = ver_match.group(1).strip() if ver_match else "Unknown"
        return version, date

    for spec in cte_specs:
        b = spec["bundle"]
        p = spec["page"]
        title = spec["title"]
        url = f"{API_HOST}/api/bundle/{b}/page/{p}"
        homepage = f"{PORTAL_HOST}/bundle/{b}/page/{p}"
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, context=ctx, timeout=15) as resp:
                data = json.loads(resp.read().decode('utf-8', errors='ignore'))
                html = data.get("topic_html", "")
                version, date = extract_version_and_date(html)
                components.append({
                    "title": title,
                    "version": version,
                    "date": date,
                    "homepage": homepage
                })
        except Exception as e:
            print(f"Error fetching {title}: {e}", file=sys.stderr)
            components.append({
                "title": title,
                "version": f"Error: {e}",
                "date": "",
                "homepage": homepage
            })

    return components

def fetch_luna_hsm_components() -> list[dict[str, str]]:
    """
    Fetches and parses the Luna Network HSM component versions table
    from the Luna 7 documentation page.
    """
    url = "https://www.thalesdocs.com/gphsm/luna/7/docs/network/Content/Home_Luna.htm"
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, context=ctx, timeout=15) as response:
            html = response.read().decode('utf-8', errors='ignore')
            
        pattern = re.compile(
            r'<td class="TableStyle-Page-Body[EB]-Column1-Body1">'
            r'<a href="([^"]+)"[^>]*>([^<]+)</a>'
            r'(?:\s*\(([^)]+)\))?\s*</td>\s*'
            r'<td class="TableStyle-Page-Body[DA]-Column1-Body1">([^<]+)</td>',
            re.DOTALL
        )
        # The upstream page sometimes repeats a row verbatim (e.g. Luna Backup HSM 7
        # Firmware appeared twice); keep only the first of each identical match.
        matches = list(dict.fromkeys(pattern.findall(html)))
        components = []
        for href, title, note, date in matches:
            title_text = title.strip()
            note_text = note.strip() if note else ""
            date_text = date.strip()
            
            # Extract version from anchor text
            v_match = re.search(r'(.*?)\s+v?(\d+(?:\.\d+)+)$', title_text)
            if v_match:
                prod_title = v_match.group(1).strip()
                version = v_match.group(2).strip()
            else:
                prod_title = title_text
                version = "Unknown"
                
            if note_text:
                prod_title += f" ({note_text})"
                
            link = f"https://www.thalesdocs.com/gphsm/luna/7/docs/network/Content/{href.strip()}"
            
            components.append({
                "title": prod_title,
                "version": version,
                "date": date_text,
                "homepage": link
            })
        return components
    except Exception as e:
        print(f"Error fetching Luna HSM components: {e}", file=sys.stderr)
        return []

LUNA_FIPS_URL = "https://www.thalesdocs.com/gphsm/luna/7/docs/network/Content/compliance/fips.htm"
NIST_CERT_URL = "https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/{}"

def _fw_key(version: str) -> tuple[int, ...]:
    """Sort key for firmware versions such as 7.7.1-20."""
    return tuple(int(n) for n in re.findall(r"\d+", version))

def parse_luna_fips(html: str) -> list[dict[str, str]]:
    """
    Parse the "Install Only FIPS-Validated Firmware" lists on the Luna FIPS compliance page:
    a heading per standard and product ("FIPS 140-3 Level 3 Certified Luna HSM Firmware Versions"),
    then per NIST certificate ("... certified per certificate #4684:") a list of
    "Luna HSM Firmware 7.8.5 (recommended)" entries. One row per certificate.
    """
    text = re.sub(r"(?i)<br\s*/?>|</(p|li|h\d|div|tr|td)>", "\n", html)
    lines = [_html_text(line) for line in re.sub(r"<[^>]+>", " ", text).split("\n")]
    certs, standard, product = [], "", ""
    for line in lines:
        if line.startswith("Configuring the HSM"):
            break
        heading = re.search(r"FIPS (140-\d) Level (\d) Certified (Luna .+?) Firmware Versions", line)
        if heading:
            standard = f"FIPS {heading.group(1)} Level {heading.group(2)}"
            product = f"{heading.group(3)} Firmware"
            continue
        cert = re.search(r"certified per (?:NIST )?certificate #(\d+)", line)
        if cert and product:
            certs.append({"product": product, "standard": standard, "certificate": cert.group(1), "versions": [], "recommended": ""})
            continue
        if certs and product:
            fw = re.match(rf"\W*{re.escape(product)} (\d+(?:\.\d+)+(?:-\d+)?)(\s*\(recommended\))?", line)
            if fw:
                certs[-1]["versions"].append(fw.group(1))
                if fw.group(2):
                    certs[-1]["recommended"] = fw.group(1)
    rows = []
    for c in certs:
        versions = sorted(c["versions"], key=_fw_key, reverse=True)
        if not versions:
            continue
        rows.append({
            "title": f"{c['product']} (cert #{c['certificate']})",
            "product": c["product"],
            "standard": c["standard"],
            "certificate": f"#{c['certificate']}",
            "version": ", ".join(versions),
            "latest_validated": versions[0],
            "recommended": c["recommended"],
            "homepage": NIST_CERT_URL.format(c["certificate"]),
        })
    return rows

def fetch_luna_fips() -> list[dict[str, str]]:
    """FIPS-validated Luna HSM and Luna Backup HSM firmware versions, one row per NIST certificate."""
    try:
        req = urllib.request.Request(LUNA_FIPS_URL, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, context=ctx, timeout=15) as response:
            html = response.read().decode('utf-8', errors='ignore')
        rows = parse_luna_fips(html)
        if not rows:
            raise LookupError("no FIPS-validated firmware lists found (the page wording may have changed)")
        return rows
    except Exception as e:
        print(f"Error fetching Luna FIPS certifications: {e}", file=sys.stderr)
        return []

def luna_fips_summary(fips_rows: list[dict[str, str]], luna_components: list[dict[str, str]]) -> list[str]:
    """
    One line per firmware product comparing its latest release with its newest FIPS-validated
    version, e.g. "Luna HSM Firmware: latest release 7.9.3 is not FIPS-validated; newest validated
    is 7.8.5 (FIPS 140-3 Level 3, cert #4684)".
    """
    lines = []
    for product in dict.fromkeys(r["product"] for r in fips_rows):
        rows = [r for r in fips_rows if r["product"] == product]
        newest = max(rows, key=lambda r: _fw_key(r["latest_validated"]))
        validated = f"{newest['latest_validated']} ({newest['standard']}, cert {newest['certificate']})"
        latest = next((c["version"] for c in luna_components if c["title"] == product), None)
        if not latest:
            lines.append(f"{product}: newest FIPS-validated version is {validated}")
        elif any(latest in r["version"].split(", ") for r in rows):
            lines.append(f"{product}: latest release {latest} is FIPS-validated ({newest['standard']}, cert {newest['certificate']})")
        else:
            lines.append(f"{product}: latest release {latest} is not FIPS-validated; newest validated is {validated}")
    return lines

def _html_text(fragment: str) -> str:
    """Strip tags and collapse whitespace from an HTML fragment."""
    return html_lib.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", fragment))).replace("\ufeff", "").strip()

def _bundle_meta(bundle: str) -> dict | None:
    """Bundle metadata, or None if the bundle is not published."""
    try:
        return get_json(f"{API_HOST}/api/bundle/{bundle}").get("bundle") or {}
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise

def find_latest_versioned_bundle(family: str, floor: tuple[int, int]) -> tuple[str, str, dict] | None:
    """
    DSF docs are published as one bundle per release, named "v<major>.<minor>-<family>"
    (e.g. v15.4-dam-release-notes). Starting from a release known to exist, probe the
    next minor versions and the next major version until none is published.
    Returns (bundle name, "major.minor", bundle metadata), or None if even the floor is missing.
    """
    major, minor = floor
    meta = _bundle_meta(f"v{major}.{minor}-{family}")
    if meta is None:
        return None
    while True:
        for cand in ((major, minor + 1), (major, minor + 2), (major + 1, 0)):
            cand_meta = _bundle_meta(f"v{cand[0]}.{cand[1]}-{family}")
            if cand_meta is not None:
                (major, minor), meta = cand, cand_meta
                break
        else:
            return f"v{major}.{minor}-{family}", f"{major}.{minor}", meta

def _toc_page(bundle: str, title_prefix: str) -> str | None:
    """Return the nav_path of the first TOC entry whose title starts with title_prefix."""
    def walk(entries):
        for entry in entries:
            if (entry.get("title") or "").lower().startswith(title_prefix.lower()):
                return entry.get("nav_path")
            found = walk(entry.get("childEntries") or [])
            if found:
                return found
        return None
    return walk(get_json(f"{API_HOST}/api/bundle/{bundle}/toc"))

def _page_text(bundle: str, page: str) -> str:
    return _html_text(get_json(f"{API_HOST}/api/bundle/{bundle}/page/{page}").get("topic_html") or "")

# Data Security Fabric components, as listed under https://docs-cybersec.thalesgroup.com/category/DSF.
# "floor" is a release known to be published; newer ones are found by probing upwards from it.
# Data Risk Intelligence (DRI) is not listed: it ships inside DSF Hub and has no version of its own.
DSF_SPECS = [
    {"title": "Database Activity Monitoring (DAM)", "family": "dam-release-notes", "floor": (15, 4), "parser": "dam"},
    {"title": "Data Risk Analytics (DRA)", "family": "dra-release-notes", "floor": (15, 4), "parser": "dra"},
    {"title": "DSF Hub (formerly Sonar)", "family": "sonar-release-notes", "floor": (15, 4), "parser": "hub"},
    {"title": "File Activity Monitoring (FAM)", "family": "fam-release-notes", "floor": (15, 4), "parser": None},
    {"title": "Imperva Data Protection Agent", "family": "agent-release-notes", "floor": (15, 1), "parser": "agent"},
]
DSF_OVERVIEW_URL = f"{PORTAL_HOST}/bundle/v1-data-security-overview-and-integration-guide/page/78571.htm"
# Release and end-of-life dates per component; needs a Thales/Imperva support login
DSF_SUPPORTED_VERSIONS_URL = "https://docs.imperva.com/howto/ef7a7b0a"

def _parse_dsf_release(parser: str | None, bundle: str, release: str, landing_page: str) -> dict[str, str]:
    """Pull the latest patch, its date, and any notes out of one release-notes bundle."""
    out = {"version": f"v{release}", "date": "", "notes": "", "page": landing_page}
    if parser == "dam":
        # "Features Released with v15.4 Patch 50", one heading per patch
        page = _toc_page(bundle, "Features Released")
        if page:
            out["page"] = page
            patches = [int(p) for p in re.findall(r"Features Released with v[\d.]+ Patch (\d+)", _page_text(bundle, page))]
            if patches:
                out["version"] = f"v{release} Patch {max(patches)}"
    elif parser == "dra":
        # "DRA v15.4.0.40 (patch 40) September 22, 2026: ..." / "DRA v15.4.0.10 (patch 10) - GA Released: Q3, 2026."
        text = _page_text(bundle, landing_page)
        builds = re.findall(
            r"DRA v(\d+(?:\.\d+){3}) \(patch (\d+)\)\s*(?:-\s*GA\s*Released:\s*)?([A-Z][a-z]+ \d{1,2}, \d{4}|Q[1-4],? \d{4})?",
            text,
        )
        if builds:
            build, patch, date = max(builds, key=lambda b: int(b[1]))
            out["version"] = f"v{build} (Patch {patch})"
            out["date"] = date
    elif parser == "agent":
        # "Patch 10 Release Date: September 23, 2026"
        page = _toc_page(bundle, "Features Released")
        if page:
            out["page"] = page
            patches = re.findall(r"Patch (\d+)\s*Release Date:\s*([A-Z][a-z]+ \d{1,2}, \d{4})", _page_text(bundle, page))
            if patches:
                patch, date = max(patches, key=lambda p: int(p[0]))
                out["version"] = f"v{release} Patch {patch}"
                out["date"] = date
    elif parser == "hub":
        # "DSF Hub v4.19 Designated as New Long-Term Support (LTS) Version"
        page = _toc_page(bundle, "General Announcements")
        if page:
            lts = re.search(r"DSF Hub (v[\d.]+) (?:is )?Designated as (?:the )?New Long-Term Support", _page_text(bundle, page), re.IGNORECASE)
            if lts:
                out["notes"] = f"LTS: {lts.group(1)}"
    return out

def fetch_dsf_components() -> list[dict[str, str]]:
    """
    Finds the newest release-notes bundle for each Data Security Fabric (DSF)
    component and reads its latest version, patch level and release date.
    DSF components are versioned and released independently.
    """
    components = []
    for spec in DSF_SPECS:
        title = spec["title"]
        try:
            found = find_latest_versioned_bundle(spec["family"], spec["floor"])
            if not found:
                raise LookupError(f"no v{spec['floor'][0]}.{spec['floor'][1]}-{spec['family']} bundle")
            bundle, release, meta = found
            info = _parse_dsf_release(spec["parser"], bundle, release, meta.get("landing_page") or "main-page.htm")
            components.append({
                "title": title,
                "version": info["version"],
                "date": info["date"],
                "notes": info["notes"],
                "homepage": f"{PORTAL_HOST}/bundle/{bundle}/page/{info['page']}",
            })
        except Exception as e:
            print(f"Error fetching DSF component {title}: {e}", file=sys.stderr)
            components.append({"title": title, "version": f"Error: {e}", "date": "", "notes": "", "homepage": DSF_OVERVIEW_URL})
    return components

# Products whose release notes name each release by date rather than version.
DSPM_TITLE = "Data Security Posture Management (DSPM)"
DSPM_BUNDLE = "ds-dspm-dspm-docs"
# release-notes/index.html is now a hub linking DSPM, Gateway and Classification Scanner release lists.
DSPM_RELEASE_NOTES_PAGE = "release-notes/dspm-releases/index.html"
AISF_TITLE = "AI Security Fabric (AISF)"
AISF_BUNDLE = "ds-ai-securityfabric-docs"
AISF_RELEASE_NOTES_PAGE = "release_notes/index.html"

def fetch_dated_release(title: str, bundle: str, index_page: str) -> dict[str, str]:
    """
    Report the newest release linked from a release-notes index whose releases are
    named by date ("September 23, 2026", "July 29, 2026 (MVP)",
    "September 29, 2026 (controlled availability)"). A parenthesised tag goes into
    the notes. If release titles start carrying a version number, that version is
    reported. Otherwise a release tagged "(GA)", or any release after one, is
    reported as "GA", and anything earlier as "Pre-release".
    """
    homepage = f"{PORTAL_HOST}/bundle/{bundle}/page/{index_page}"
    release_dir = f"/page/{index_page.rsplit('/', 1)[0]}/"
    try:
        html = get_json(f"{API_HOST}/api/bundle/{bundle}/page/{index_page}").get("topic_html") or ""
        releases = []
        for href, label in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.DOTALL):
            label = _html_text(label)
            m = re.search(r"[A-Z][a-z]+ \d{1,2}, \d{4}", label)
            if not m or release_dir not in href:
                continue
            try:
                when = datetime.strptime(m.group(0), "%B %d, %Y")
            except ValueError:
                continue
            releases.append((when, label, m.group(0), href))
        if not releases:
            raise LookupError("no dated releases on the release notes page")
        ga_dates = [when for when, lbl, _, _ in releases if re.search(r"\(GA\)", lbl)]
        when, label, date, href = max(releases)
        is_ga = bool(ga_dates) and when >= min(ga_dates)
        rest = label.replace(date, "")
        version = re.search(r"\bv?\d+(?:\.\d+)+\b", rest)
        notes = [n for n in re.findall(r"\(([^)]+)\)", rest) if n != "GA"]
        if not version:
            notes.append("releases are dated, not versioned")
        notes = "; ".join(notes)
        page = href.split(f"/bundle/{bundle}/page/", 1)[-1]
        return {
            "title": title,
            "version": version.group(0) if version else ("GA" if is_ga else "Pre-release"),
            "date": date,
            "notes": notes[:1].upper() + notes[1:],
            "homepage": f"{PORTAL_HOST}/bundle/{bundle}/page/{page}",
        }
    except Exception as e:
        print(f"Error fetching {title}: {e}", file=sys.stderr)
        return {"title": title, "version": f"Error: {e}", "date": "", "notes": "", "homepage": homepage}

def fetch_dspm_component() -> dict[str, str]:
    return fetch_dated_release(DSPM_TITLE, DSPM_BUNDLE, DSPM_RELEASE_NOTES_PAGE)

# Packages customers install alongside DSPM; each has its own release table.
DSPM_PACKAGE_PAGES = [
    ("DSPM Gateway", "release-notes/gateway-releases/index.html"),
    ("DSPM Classification Scanner", "release-notes/classification-scanner-releases/index.html"),
]

def fetch_dspm_package(title: str, page: str) -> dict[str, str]:
    """
    Report the newest version in a DSPM package release table, whose columns are
    Version | DSPM release | Support status | Download. A tag after the version,
    such as "(BETA)", goes into the notes with the support status and download KB.
    """
    homepage = f"{PORTAL_HOST}/bundle/{DSPM_BUNDLE}/page/{page}"
    try:
        html = get_json(f"{API_HOST}/api/bundle/{DSPM_BUNDLE}/page/{page}").get("topic_html") or ""
        rows = []
        for row in re.findall(r"<tr>(.*?)</tr>", html, re.DOTALL):
            cells = [_html_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.DOTALL)]
            if len(cells) < 4:
                continue
            m = re.match(r"v?(\d+(?:\.\d+)+)\s*(.*)", cells[0])
            if not m:
                continue
            rows.append((tuple(int(x) for x in m.group(1).split(".")), m.group(1), m.group(2), cells))
        if not rows:
            raise LookupError("no versions in the release table")
        _, version, tag, cells = max(rows)
        date = re.search(r"[A-Z][a-z]+ \d{1,2}, \d{4}", cells[1])
        notes = re.findall(r"\(([^)]+)\)", tag)
        if cells[2]:
            notes.append(f"Support: {cells[2]}")
        if cells[3]:
            notes.append("Download: " + re.sub(r"(KB\d+) (?=\S)", r"\1, ", cells[3]))
        return {
            "title": title,
            "version": version,
            "date": date.group(0) if date else "",
            "notes": "; ".join(notes),
            "homepage": homepage,
        }
    except Exception as e:
        print(f"Error fetching {title}: {e}", file=sys.stderr)
        return {"title": title, "version": f"Error: {e}", "date": "", "notes": "", "homepage": homepage}

def fetch_aisf_component() -> dict[str, str]:
    return fetch_dated_release(AISF_TITLE, AISF_BUNDLE, AISF_RELEASE_NOTES_PAGE)

def fetch_cm_release_support() -> dict:
    """
    Fetches the CipherTrust Manager release model page and parses its LTS
    releases (patch and support end dates) and the end-of-support version list.
    The page states these in sentences, so if the wording changes the parsed
    lists come back empty and a warning is printed.
    """
    bundle, page = CM_RELEASE_MODEL_PAGE
    homepage = f"{PORTAL_HOST}/bundle/{bundle}/page/{page}"
    result = {"lts_releases": [], "end_of_support": [], "homepage": homepage}
    try:
        data = get_json(f"{API_HOST}/api/bundle/{bundle}/page/{page}")
        html = data.get("topic_html") or ""
    except Exception as e:
        print(f"Error fetching CipherTrust Manager release model: {e}", file=sys.stderr)
        return result

    text_of = _html_text

    # e.g. <strong>2.23.x-LTS release</strong>. This is the most current and preferred LTS
    # version. It receives scheduled patches until Q2 2028 and support until Q2 2030.
    for m in re.finditer(r"<strong>\s*(\d+\.\d+\.x)-LTS release\s*</strong>(.*?)</li>", html, re.DOTALL | re.IGNORECASE):
        text = text_of(m.group(2))
        patches = re.search(r"patches until (Q[1-4] \d{4})", text, re.IGNORECASE)
        support = re.search(r"support until (Q[1-4] \d{4})", text, re.IGNORECASE)
        note = re.split(r"\s*It receives", text, maxsplit=1)[0].strip(" .")
        result["lts_releases"].append({
            "title": f"{m.group(1)}-LTS",
            "note": note + "." if note else "",
            "patches_until": patches.group(1) if patches else "Unknown",
            "support_until": support.group(1) if support else "Unknown",
            "homepage": homepage,
        })

    # e.g. "Versions 2.10.x and older, 2.12.x, 2.13.x, and 2.14.x have reached end of support."
    # Search paragraph by paragraph so the match cannot run on from an earlier "versions".
    for paragraph in re.findall(r"<p[^>]*>(.*?)</p>", html, re.DOTALL | re.IGNORECASE):
        eos = re.search(r"\bVersions (.+?) have reached end of support", text_of(paragraph))
        if eos:
            parts = re.split(r",\s*(?:and\s+)?|\s+and\s+(?=\d)", eos.group(1))
            result["end_of_support"] = [part.strip() for part in parts if part.strip()]
            break

    if not result["lts_releases"]:
        print("Warning: no LTS releases found on the CipherTrust Manager release model page.", file=sys.stderr)
    if not result["end_of_support"]:
        print("Warning: no end-of-support versions found on the CipherTrust Manager release model page.", file=sys.stderr)
    return result

def detect_cm_support_changes(last: dict, curr: dict) -> list[str]:
    """Compare CipherTrust Manager LTS dates and end-of-support versions between runs."""
    changes = []
    last_lts = {item["title"]: item for item in last.get("lts_releases", [])}
    curr_lts = {item["title"]: item for item in curr.get("lts_releases", [])}
    for title, item in curr_lts.items():
        old = last_lts.get(title)
        if old is None:
            changes.append(f"  [New CM LTS Release] '{title}' added (Patches until: {item['patches_until']}, Support until: {item['support_until']})")
            continue
        for key, label in (("patches_until", "Patches until"), ("support_until", "Support until")):
            if item[key] != old.get(key):
                changes.append(f"  [CM LTS Change] '{title}': {label} {old.get(key)} -> {item[key]}")
    for title in last_lts:
        if title not in curr_lts:
            changes.append(f"  [Removed CM LTS Release] '{title}' is no longer listed")

    last_eos = last.get("end_of_support", [])
    curr_eos = curr.get("end_of_support", [])
    for version in curr_eos:
        if version not in last_eos:
            changes.append(f"  [CM End of Support] '{version}' added to the end-of-support list")
    for version in last_eos:
        if version not in curr_eos:
            changes.append(f"  [CM End of Support] '{version}' removed from the end-of-support list")
    return changes

def detect_changes(
    last_items: list[dict[str, str]],
    curr_items: list[dict[str, str]],
    category_name: str,
    has_date: bool = False
) -> list[str]:
    """Compare current items against past ones to detect additions, removals, and changes."""
    changes = []
    last_map = {item["title"]: item for item in last_items}
    curr_map = {item["title"]: item for item in curr_items}
    
    for title, curr_val in curr_map.items():
        if title not in last_map:
            if has_date:
                changes.append(f"  [New {category_name}] '{title}' added (Version: {curr_val['version']}, Date: {curr_val['date']})")
            else:
                changes.append(f"  [New {category_name}] '{title}' added (Version: {curr_val['version']})")
        else:
            last_val = last_map[title]
            if has_date:
                version_changed = curr_val["version"] != last_val["version"]
                date_changed = curr_val.get("date", "") != last_val.get("date", "")
                if version_changed or date_changed:
                    v_change = f"{last_val['version']} -> {curr_val['version']}" if version_changed else curr_val["version"]
                    d_change = f"{last_val.get('date', '')} -> {curr_val['date']}" if date_changed else curr_val["date"]
                    changes.append(f"  [{category_name} Change] '{title}': Version [{v_change}], Date [{d_change}]")
            else:
                if curr_val["version"] != last_val["version"]:
                    changes.append(f"  [{category_name} Version Change] '{title}': {last_val['version']} -> {curr_val['version']}")
                    
    for title, last_val in last_map.items():
        if title not in curr_map:
            if category_name == "CDSP Product":
                changes.append(f"  [Removed CDSP Product] '{title}' (Last Version: {last_val['version']})")
            else:
                changes.append(f"  [Removed {category_name}] '{title}'")
                
    return changes

def print_table(
    section_title: str,
    items: list[dict[str, str]],
    keys: list[str],
    headers: list[str],
    show_urls: bool,
    empty_message: str,
    intro: str = ""
) -> None:
    """Prints a formatted console table for a list of items."""
    print(f"\n=== {section_title} ===")
    if intro:
        print(intro)
    if not items:
        print(empty_message)
        return

    active_keys = list(keys)
    active_headers = list(headers)
    if show_urls:
        active_keys.append("homepage")
        active_headers.append("URL")

    widths = []
    for i, key in enumerate(active_keys):
        max_len = max(len(item.get(key, "")) for item in items)
        max_len = max(max_len, len(active_headers[i]))
        widths.append(max_len + 2)

    # Use standard width format with trailing column unpadded for cleaner console output
    row_fmt = " ".join(f"{{:<{widths[i]}}}" for i in range(len(widths) - 1)) + " {}"

    print(row_fmt.format(*active_headers))
    total_width = sum(widths[:-1]) + (80 if show_urls else widths[-1])
    print("-" * total_width)

    for item in items:
        row_vals = [item.get(key, "") for key in active_keys]
        print(row_fmt.format(*row_vals))

HTML_STYLE = """
:root {
    --navy: #071b3a;
    --blue: #003da5;
    --azure: #0076ff;
    --steel: #4f6e9e;
    --cool-gray: #d8dee9;
    --light: #f5f7fa;
    --charcoal: #1a1f2b;
    --success: #00a870;
    --warning: #f5a623;
    --danger: #d62d20;
    --radius: 8px;
}
* { box-sizing: border-box; }
body {
    margin: 0;
    background: var(--light);
    color: var(--charcoal);
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
}
a { color: var(--blue); }
.topbar {
    background: var(--navy);
    color: white;
    padding: 0.7rem 1.5rem;
    display: flex;
    align-items: center;
    gap: 0.75rem;
}
.topbar .mark { height: 1.6rem; width: auto; flex-shrink: 0; }
.topbar .brand { font-weight: 700; font-size: 1.05rem; }
.topbar .tagline { color: var(--cool-gray); font-size: 0.85rem; }
.wrap { max-width: 960px; margin: 2rem auto 4rem; padding: 0 1.5rem; }
h1 { margin: 0 0 0.5rem; color: var(--navy); }
.meta {
    color: var(--steel);
    font-size: 0.88rem;
    margin: 0 0 1.5rem;
    padding-bottom: 1rem;
    border-bottom: 1px solid var(--cool-gray);
}
.section-title { color: var(--navy); margin: 1.75rem 0 0.6rem; }
.table-wrap { overflow-x: auto; margin: 0 0 1rem; }
table { width: 100%; border-collapse: collapse; font-size: 0.88rem; background: white; }
th {
    background: var(--navy);
    color: white;
    text-align: left;
    padding: 0.5rem 0.7rem;
    border: 1px solid var(--navy);
}
td {
    padding: 0.5rem 0.7rem;
    border: 1px solid var(--cool-gray);
    vertical-align: top;
}
tbody tr:nth-child(even) { background: var(--light); }
.empty { color: var(--steel); font-style: italic; }
.section-note { color: var(--steel); font-size: 0.88rem; margin: 0 0 1rem; }
.changes { list-style: none; padding: 0; margin: 0; }
.changes li {
    padding: 0.4rem 0.7rem;
    border-left: 3px solid var(--steel);
    background: white;
    margin-bottom: 0.35rem;
    font-size: 0.88rem;
}
.changes li.added { border-left-color: var(--success); }
.changes li.removed { border-left-color: var(--danger); }
.changes li.changed { border-left-color: var(--warning); }
.no-changes { color: var(--success); font-weight: 600; }
.latest-release {
    display: inline-flex;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 0.4rem 0.9rem;
    background: white;
    border: 1px solid var(--cool-gray);
    border-left: 5px solid var(--azure);
    border-radius: var(--radius);
    padding: 0.7rem 1.2rem;
    margin: 0 0 1rem;
}
.latest-release .label {
    color: var(--steel);
    font-size: 0.8rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
}
.latest-release .value { color: var(--navy); font-size: 1.9rem; font-weight: 700; line-height: 1.1; }
"""


def _esc(value: str) -> str:
    return html_lib.escape(str(value or ""))


def _logo_img() -> str:
    """Return an <img> tag with the Thales logo inlined as a data URI, or '' if missing."""
    svg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "Thales_A_white.svg")
    try:
        with open(svg_path, "rb") as f:
            encoded = base64.b64encode(f.read()).decode("ascii")
        return f'<img class="mark" alt="Thales" src="data:image/svg+xml;base64,{encoded}">'
    except OSError:
        return ""


def _html_table(
    items: list[dict[str, str]],
    columns: list[tuple[str, str]],
    empty_message: str,
) -> str:
    """Render one section table. `columns` is a list of (key, header) pairs."""
    if not items:
        return f'<p class="empty">{_esc(empty_message)}</p>'

    head = "".join(f"<th>{_esc(header)}</th>" for _, header in columns)
    rows = []
    for item in items:
        cells = []
        for key, header in columns:
            if key == "homepage":
                url = item.get("homepage", "")
                cells.append(
                    f'<td><a href="{_esc(url)}" target="_blank" rel="noopener">{_esc(header)}</a></td>'
                    if url else "<td></td>"
                )
            else:
                cells.append(f"<td>{_esc(item.get(key, ''))}</td>")
        rows.append(f"<tr>{''.join(cells)}</tr>")

    return (
        '<div class="table-wrap"><table>'
        f"<thead><tr>{head}</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        "</table></div>"
    )


def render_html(data: dict, changes: list[str], has_last: bool) -> str:
    """Build a full standalone HTML report for the scraped version data."""
    ts = data.get("timestamp", "")
    try:
        ts_display = datetime.fromisoformat(ts).strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    except ValueError:
        ts_display = ts

    cm_support = data.get("cm_release_support", {})
    cm_eos = ", ".join(cm_support.get("end_of_support", [])) or "Unknown (not found on the release model page)"
    cm_note = (
        f"<strong>End of support:</strong> {_esc(cm_eos)}<br>"
        f'Source: <a href="{_esc(cm_support.get("homepage", ""))}" target="_blank" rel="noopener">CipherTrust Manager Release Model</a>'
    )

    cm_latest = (
        '<div class="latest-release"><span class="label">Latest CipherTrust Manager release</span>'
        f'<span class="value">{_esc(cm_support.get("latest_release", "Unknown"))}</span></div>'
    )
    # Shown between a section's heading and its table
    fips_summary = data.get("luna_fips_summary", [])
    fips_lead = (
        '<ul class="changes">'
        + "".join(
            f'<li class="{"changed" if "not FIPS-validated" in line else "added"}">{_esc(line)}</li>'
            for line in fips_summary
        )
        + "</ul>"
    ) if fips_summary else ""
    section_leads = {
        "CipherTrust Manager Release Support": cm_latest,
        "Luna HSM FIPS Certification": fips_lead,
    }

    sections = [
        (
            "CipherTrust Manager Release Support",
            cm_support.get("lts_releases", []),
            [("title", "LTS Release"), ("note", "Notes"), ("patches_until", "Scheduled Patches Until"),
             ("support_until", "Support Until"), ("homepage", "Docs")],
            "No LTS releases found (the release model page wording may have changed).",
            cm_note,
        ),
        (
            "CipherTrust Data Security Platform (CDSP)",
            data.get("ciphertrust_products", []),
            [("title", "Name"), ("version", "Version"), ("homepage", "Docs")],
            "No CipherTrust products found.",
            "",
        ),
        (
            "CipherTrust Transparent Encryption (CTE)",
            data.get("cte_components", []),
            [("title", "Name"), ("version", "Version"), ("date", "Release Date"), ("homepage", "Docs")],
            "No CTE components found.",
            'Supported OS and kernel versions for each CTE agent: see the '
            f'<a href="{_esc(CTE_COMPAT_MATRIX_URL)}" target="_blank" rel="noopener">CTE Compatibility Matrix</a>.<br>'
            'CTE versions supported by each CipherTrust Manager release: see '
            f'<a href="{_esc(CTE_CM_COMPAT_URL)}" target="_blank" rel="noopener">CipherTrust Manager Compatible CTE Versions</a>.',
        ),
        (
            "Luna Network HSM Components",
            data.get("luna_hsm_components", []),
            [("title", "Name"), ("version", "Version"), ("date", "Release Date"), ("homepage", "Docs")],
            "No Luna HSM components found.",
            "",
        ),
        (
            "Luna HSM FIPS Certification",
            data.get("luna_fips_certifications", []),
            [("product", "Firmware"), ("standard", "FIPS Standard"), ("certificate", "Certificate"),
             ("version", "Validated Versions"), ("recommended", "Recommended"), ("homepage", "NIST")],
            "No FIPS-validated firmware found (the FIPS compliance page wording may have changed).",
            'Only the HSM firmware version affects FIPS compliance. Source: '
            f'<a href="{_esc(LUNA_FIPS_URL)}" target="_blank" rel="noopener">Luna FIPS Compliance</a>.',
        ),
        (
            "Data Security Fabric (DSF)",
            data.get("dsf_components", []),
            [("title", "Name"), ("version", "Version"), ("date", "Release Date"), ("notes", "Notes"), ("homepage", "Docs")],
            "No DSF components found.",
            'Each DSF component is versioned and released independently. Release and end-of-life dates: see '
            f'<a href="{_esc(DSF_SUPPORTED_VERSIONS_URL)}" target="_blank" rel="noopener">DSF supported versions</a> (support login required).',
        ),
        (
            "Data Security Posture Management (DSPM)",
            data.get("dspm_components", []),
            [("title", "Name"), ("version", "Version"), ("date", "Release Date"), ("notes", "Notes"), ("homepage", "Docs")],
            "No DSPM releases found.",
            "DSPM releases are named by date rather than version. The Gateway and Classification Scanner packages are versioned; their date is the DSPM release they shipped with.",
        ),
        (
            "AI Security Fabric (AISF)",
            data.get("aisf_components", []),
            [("title", "Name"), ("version", "Version"), ("date", "Release Date"), ("notes", "Notes"), ("homepage", "Docs")],
            "No AISF releases found.",
            "AISF is pre-release; releases are named by date rather than version.",
        ),
    ]

    body_parts = []
    for title, items, columns, empty_message, note_html in sections:
        body_parts.append(f'<h2 class="section-title">{_esc(title)}</h2>')
        if title in section_leads:
            body_parts.append(section_leads[title])
        body_parts.append(_html_table(items, columns, empty_message))
        if note_html:
            body_parts.append(f'<p class="section-note">{note_html}</p>')

    if has_last:
        body_parts.append('<h2 class="section-title">Detected Changes</h2>')
        if changes:
            change_items = []
            for change in changes:
                lowered = change.lower()
                if "added" in lowered or "[new" in lowered:
                    cls = "added"
                elif "removed" in lowered:
                    cls = "removed"
                else:
                    cls = "changed"
                change_items.append(f'<li class="{cls}">{_esc(change.strip())}</li>')
            body_parts.append(f'<ul class="changes">{"".join(change_items)}</ul>')
        else:
            body_parts.append('<p class="no-changes">No changes detected since the previous run.</p>')

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>Thales Product Versions</title>\n"
        f"<style>{HTML_STYLE}</style>\n"
        "</head>\n<body>\n"
        f'<header class="topbar">{_logo_img()}'
        '<span class="brand">Thales Product Versions</span>'
        '<span class="tagline">CDSP &middot; CTE &middot; Luna HSM &middot; DSF &middot; DSPM &middot; AISF</span></header>\n'
        '<main class="wrap">\n'
        "<h1>Current Product Versions</h1>\n"
        f'<p class="meta">Generated {_esc(ts_display)}</p>\n'
        + "\n".join(body_parts)
        + "\n</main>\n</body>\n</html>\n"
    )


def main():
    parser = argparse.ArgumentParser(description="Get current product version numbers for Thales CipherTrust (CDSP), CipherTrust Transparent Encryption (CTE), Luna HSM, DSF, DSPM, and AISF products.")
    parser.add_argument("-v", "--version", action="version", version=f"%(prog)s {__version__}",
                        help="Show program's version number and exit")
    parser.add_argument("-f", "--format", choices=["table", "markdown"], default="table",
                        help="CLI output format (default: table)")
    parser.add_argument("--show-urls", action="store_true",
                        help="Display product homepage URLs in CLI output (off by default)")
    parser.add_argument("--html", nargs="?", const="versions.html", metavar="FILE",
                        help="Also write an HTML report with formatted tables (default file: versions.html)")
    args = parser.parse_args()

    # 1. Scraping CipherTrust (CDSP) Versions
    print("Discovering CipherTrust products from Thales Documentation tree...", file=sys.stderr)
    bundle_names = extract_bundle_names_from_categories()
    cdsp_products = []
    if bundle_names:
        filtered_bundles = [b for b in bundle_names if b.startswith("latest-cdsp-") or b == "cdsp-cdspaas"]
        print(f"Fetching details for {len(filtered_bundles)} CipherTrust products...", file=sys.stderr)
        for name in filtered_bundles:
            details = fetch_product_details(name)
            cdsp_products.append(details)
        # Sort alphabetically by product title
        cdsp_products.sort(key=lambda x: x.get("title", "").lower())
    else:
        print("Warning: No CipherTrust products found.", file=sys.stderr)

    # 1b. CipherTrust Manager LTS support dates and end-of-support versions
    print("Fetching CipherTrust Manager release support...", file=sys.stderr)
    cm_support = fetch_cm_release_support()
    cm_product = next((p for p in cdsp_products if p.get("title") == "CipherTrust Manager"), None)
    cm_support["latest_release"] = (
        cm_product["version"].replace("(latest)", "").strip() if cm_product else "Unknown"
    )

    # 2. Scraping CipherTrust Transparent Encryption (CTE) Component Versions
    print("Fetching CipherTrust Transparent Encryption (CTE) component versions...", file=sys.stderr)
    cte_components = fetch_cte_components()
    # Sort alphabetically by component title
    cte_components.sort(key=lambda x: x.get("title", "").lower())

    # 3. Scraping Luna HSM Component Versions
    print("Fetching Luna HSM components table...", file=sys.stderr)
    luna_components = fetch_luna_hsm_components()
    # Sort alphabetically by component title
    luna_components.sort(key=lambda x: x.get("title", "").lower())

    # 3b. FIPS-validated Luna firmware, compared with the latest firmware releases
    print("Fetching Luna HSM FIPS certifications...", file=sys.stderr)
    luna_fips = fetch_luna_fips()
    fips_summary = luna_fips_summary(luna_fips, luna_components)

    # 4. Scraping Data Security Fabric (DSF) Component Versions
    print("Fetching Data Security Fabric (DSF) component release notes...", file=sys.stderr)
    dsf_components = fetch_dsf_components()
    # Sort alphabetically by component title
    dsf_components.sort(key=lambda x: x.get("title", "").lower())

    # 4b. Data Security Posture Management (DSPM), a separate product from DSF
    print("Fetching Data Security Posture Management (DSPM) release notes...", file=sys.stderr)
    dspm_components = [fetch_dspm_component()] + [fetch_dspm_package(t, p) for t, p in DSPM_PACKAGE_PAGES]

    # 4c. AI Security Fabric (AISF)
    print("Fetching AI Security Fabric (AISF) release notes...", file=sys.stderr)
    aisf_components = [fetch_aisf_component()]

    # 5. Save JSON and Manage History
    current_file = "current.json"
    last_file = "last.json"

    if os.path.exists(current_file):
        try:
            os.replace(current_file, last_file)
        except Exception as e:
            print(f"Warning: Could not archive current.json to last.json: {e}", file=sys.stderr)

    timestamp = datetime.now().astimezone().isoformat()
    new_data = {
        "timestamp": timestamp,
        "ciphertrust_products": cdsp_products,
        "cm_release_support": cm_support,
        "cte_components": cte_components,
        "luna_hsm_components": luna_components,
        "luna_fips_certifications": luna_fips,
        "luna_fips_summary": fips_summary,
        "dsf_components": dsf_components,
        "dspm_components": dspm_components,
        "aisf_components": aisf_components
    }

    try:
        with open(current_file, "w", encoding="utf-8") as f:
            json.dump(new_data, f, indent=2)
        print(f"Saved latest versions to {current_file}", file=sys.stderr)
    except Exception as e:
        print(f"Error saving to {current_file}: {e}", file=sys.stderr)

    # 6. Compare current.json and last.json for changes
    changes = []
    if os.path.exists(last_file):
        try:
            with open(last_file, "r", encoding="utf-8") as f:
                last_data = json.load(f)
            
            changes.extend(detect_changes(last_data.get("ciphertrust_products", []), cdsp_products, "CDSP Product"))
            # Skip when the previous run predates this section, so it isn't reported as all-new.
            if "cm_release_support" in last_data:
                changes.extend(detect_cm_support_changes(last_data["cm_release_support"], cm_support))
            changes.extend(detect_changes(last_data.get("cte_components", []), cte_components, "CTE Component", has_date=True))
            changes.extend(detect_changes(last_data.get("luna_hsm_components", []), luna_components, "Luna HSM Component", has_date=True))
            changes.extend(detect_changes(last_data.get("luna_fips_certifications", []), luna_fips, "Luna FIPS Certificate"))
            changes.extend(detect_changes(last_data.get("dsf_components", []), dsf_components, "DSF Component", has_date=True))
            changes.extend(detect_changes(last_data.get("dspm_components", []), dspm_components, "DSPM", has_date=True))
            changes.extend(detect_changes(last_data.get("aisf_components", []), aisf_components, "AISF", has_date=True))
        except Exception as e:
            print(f"Error comparing current and last versions: {e}", file=sys.stderr)

    # 7. Display Formatted CLI Output
    if args.format == "markdown":
        print("# Thales CipherTrust, CTE, Luna HSM, DSF, DSPM, & AISF Product Versions\n")
        
        print("## CipherTrust Manager Release Support")
        print(f"> ### Latest release: {cm_support['latest_release']}\n")
        if cm_support["lts_releases"]:
            print("| LTS Release | Notes | Scheduled Patches Until | Support Until |")
            print("|---|---|---|---|")
            for r in cm_support["lts_releases"]:
                print(f"| {r['title']} | {r['note']} | {r['patches_until']} | {r['support_until']} |")
        else:
            print("No LTS releases found (the release model page wording may have changed).")
        print(f"\n**End of support:** {', '.join(cm_support['end_of_support']) or 'Unknown'}")
        print(f"Source: [CipherTrust Manager Release Model]({cm_support['homepage']})")

        print("\n## CipherTrust Data Security Platform (CDSP)")
        if args.show_urls:
            print("| Name | Version | URL |")
            print("|---|---|---|")
            for p in cdsp_products:
                print(f"| {p['title']} | {p['version']} | [Documentation Home]({p['homepage']}) |")
        else:
            print("| Name | Version |")
            print("|---|---|")
            for p in cdsp_products:
                print(f"| {p['title']} | {p['version']} |")

        print("\n## CipherTrust Transparent Encryption (CTE)")
        if args.show_urls:
            print("| Name | Version | Release Date | URL |")
            print("|---|---|---|---|")
            for c in cte_components:
                print(f"| {c['title']} | {c['version']} | {c['date']} | [Release Notes]({c['homepage']}) |")
        else:
            print("| Name | Version | Release Date |")
            print("|---|---|---|")
            for c in cte_components:
                print(f"| {c['title']} | {c['version']} | {c['date']} |")
        print(f"\nSupported OS and kernel versions: [CTE Compatibility Matrix]({CTE_COMPAT_MATRIX_URL})")
        print(f"CTE versions supported by each CipherTrust Manager release: [CipherTrust Manager Compatible CTE Versions]({CTE_CM_COMPAT_URL})")
            
        print("\n## Luna Network HSM Components")
        if args.show_urls:
            print("| Name | Version | Release Date | URL |")
            print("|---|---|---|---|")
            for c in luna_components:
                print(f"| {c['title']} | {c['version']} | {c['date']} | [Release Notes]({c['homepage']}) |")
        else:
            print("| Name | Version | Release Date |")
            print("|---|---|---|")
            for c in luna_components:
                print(f"| {c['title']} | {c['version']} | {c['date']} |")

        print("\n## Luna HSM FIPS Certification")
        for line in fips_summary:
            print(f"- {line}")
        if luna_fips:
            print()
            print("| Firmware | FIPS Standard | Certificate | Validated Versions | Recommended |")
            print("|---|---|---|---|---|")
            for f in luna_fips:
                cert = f"[{f['certificate']}]({f['homepage']})" if args.show_urls else f["certificate"]
                print(f"| {f['product']} | {f['standard']} | {cert} | {f['version']} | {f['recommended']} |")
        else:
            print("No FIPS-validated firmware found (the FIPS compliance page wording may have changed).")
        print(f"\nOnly the HSM firmware version affects FIPS compliance. Source: [Luna FIPS Compliance]({LUNA_FIPS_URL})")

        print("\n## Data Security Fabric (DSF)")
        if args.show_urls:
            print("| Name | Version | Release Date | Notes | URL |")
            print("|---|---|---|---|---|")
            for d in dsf_components:
                print(f"| {d['title']} | {d['version']} | {d['date']} | {d['notes']} | [Release Notes]({d['homepage']}) |")
        else:
            print("| Name | Version | Release Date | Notes |")
            print("|---|---|---|---|")
            for d in dsf_components:
                print(f"| {d['title']} | {d['version']} | {d['date']} | {d['notes']} |")
        print(f"\nRelease and end-of-life dates: [DSF supported versions]({DSF_SUPPORTED_VERSIONS_URL}) (support login required)")

        print("\n## Data Security Posture Management (DSPM)")
        if args.show_urls:
            print("| Name | Version | Release Date | Notes | URL |")
            print("|---|---|---|---|---|")
            for d in dspm_components:
                print(f"| {d['title']} | {d['version']} | {d['date']} | {d['notes']} | [Release Notes]({d['homepage']}) |")
        else:
            print("| Name | Version | Release Date | Notes |")
            print("|---|---|---|---|")
            for d in dspm_components:
                print(f"| {d['title']} | {d['version']} | {d['date']} | {d['notes']} |")

        print("\n## AI Security Fabric (AISF)")
        if args.show_urls:
            print("| Name | Version | Release Date | Notes | URL |")
            print("|---|---|---|---|---|")
            for d in aisf_components:
                print(f"| {d['title']} | {d['version']} | {d['date']} | {d['notes']} | [Release Notes]({d['homepage']}) |")
        else:
            print("| Name | Version | Release Date | Notes |")
            print("|---|---|---|---|")
            for d in aisf_components:
                print(f"| {d['title']} | {d['version']} | {d['date']} | {d['notes']} |")
            
    else:
        # Table output
        print_table(
            "CIPHERTRUST MANAGER RELEASE SUPPORT",
            cm_support["lts_releases"],
            ["title", "patches_until", "support_until"],
            ["LTS Release", "Scheduled Patches Until", "Support Until"],
            args.show_urls,
            "No LTS releases found (the release model page wording may have changed).",
            intro=f">>> LATEST RELEASE: {cm_support['latest_release']} <<<\n",
        )
        print(f"End of support: {', '.join(cm_support['end_of_support']) or 'Unknown'}")

        print_table(
            "CIPHERTRUST DATA SECURITY PLATFORM (CDSP)",
            cdsp_products,
            ["title", "version"],
            ["Name", "Version"],
            args.show_urls,
            "No CipherTrust products found."
        )

        print_table(
            "CIPHERTRUST TRANSPARENT ENCRYPTION (CTE)",
            cte_components,
            ["title", "version", "date"],
            ["Name", "Version", "Release Date"],
            args.show_urls,
            "No CTE components found."
        )
        print(f"CTE Compatibility Matrix (supported OS/kernels): {CTE_COMPAT_MATRIX_URL}")
        print(f"CipherTrust Manager Compatible CTE Versions: {CTE_CM_COMPAT_URL}")

        print_table(
            "LUNA NETWORK HSM COMPONENTS",
            luna_components,
            ["title", "version", "date"],
            ["Name", "Version", "Release Date"],
            args.show_urls,
            "No Luna HSM components found."
        )

        print_table(
            "LUNA HSM FIPS CERTIFICATION",
            luna_fips,
            ["product", "standard", "certificate", "version", "recommended"],
            ["Firmware", "FIPS Standard", "Certificate", "Validated Versions", "Recommended"],
            args.show_urls,
            "No FIPS-validated firmware found (the FIPS compliance page wording may have changed).",
            intro="\n".join(fips_summary) + "\n" if fips_summary else "",
        )
        print(f"Luna FIPS Compliance (only HSM firmware affects FIPS): {LUNA_FIPS_URL}")

        print_table(
            "DATA SECURITY FABRIC (DSF)",
            dsf_components,
            ["title", "version", "date", "notes"],
            ["Name", "Version", "Release Date", "Notes"],
            args.show_urls,
            "No DSF components found."
        )
        print(f"DSF supported versions (release/end-of-life dates, login required): {DSF_SUPPORTED_VERSIONS_URL}")

        print_table(
            "DATA SECURITY POSTURE MANAGEMENT (DSPM)",
            dspm_components,
            ["title", "version", "date", "notes"],
            ["Name", "Version", "Release Date", "Notes"],
            args.show_urls,
            "No DSPM releases found."
        )

        print_table(
            "AI SECURITY FABRIC (AISF)",
            aisf_components,
            ["title", "version", "date", "notes"],
            ["Name", "Version", "Release Date", "Notes"],
            args.show_urls,
            "No AISF releases found."
        )

    # 8. Display Change Detection Results
    if os.path.exists(last_file):
        if changes:
            print("\n=== DETECTED CHANGES ===")
            for change in changes:
                print(change)
        else:
            print("\n=== NO CHANGES DETECTED ===")

    # 9. Optional HTML Report
    if args.html:
        try:
            html_out = render_html(new_data, changes, os.path.exists(last_file))
            with open(args.html, "w", encoding="utf-8") as f:
                f.write(html_out)
            print(f"Wrote HTML report to {args.html}", file=sys.stderr)
        except Exception as e:
            print(f"Error writing HTML report to {args.html}: {e}", file=sys.stderr)

if __name__ == "__main__":
    main()
