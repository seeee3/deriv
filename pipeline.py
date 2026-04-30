"""
SDK Changelog Monitoring Pipeline
Staged, replayable pipeline with LLM-based classification and impact analysis.
"""

import ast
import hashlib
import json
import os
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dateutil import parser as dateutil_parser
from openai import OpenAI

# ---------------------------------------------------------------------------
# Constants & Taxonomy
# ---------------------------------------------------------------------------

VALID_CHANGE_TYPES = {"deprecation", "breaking", "enhancement", "bugfix", "security"}
VALID_RISK_LEVELS = {"critical", "high", "medium", "low", "none"}

LLM_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
LLM_CALLS_LOG = Path("llm_calls.jsonl")
PARSED_DIR = Path("parsed_changelogs")
CUTOFF_DAYS = 90


# ---------------------------------------------------------------------------
# Stage State Machine
# ---------------------------------------------------------------------------

class Stage(Enum):
    INIT = 0
    SOURCES_LOADED = 1
    CHANGELOGS_FETCHED = 2
    ENTRIES_PARSED = 3
    RECENT_ENTRIES_FILTERED = 4
    CHANGES_CLASSIFIED = 5
    HIGH_RISK_STRIPE_CHANGES_SELECTED = 6
    CODEBASE_IMPACT_ANALYSED = 7
    MIGRATION_GUIDES_GENERATED = 8
    MIGRATION_CODE_VALIDATED = 9
    IMPACT_REPORT_WRITTEN = 10
    OPTIONAL_OUTPUTS_GENERATED = 11
    VALIDATION_COMPLETE = 12
    RESULTS_FINALISED = 13


class Pipeline:
    def __init__(self):
        self.stage = Stage.INIT
        self.sources = []
        self.raw_changelogs = {}       # source_id -> raw text
        self.parsed_entries = {}       # source_id -> [entry]
        self.recent_entries = {}       # source_id -> [entry]
        self.classified_changes = {}   # source_id -> [classified entry]
        self.high_risk_stripe = []
        self.codebase_impact = []
        self.migration_guides = []
        self.migration_validation = []
        self.security_alerts = []
        self.client = OpenAI()
        PARSED_DIR.mkdir(exist_ok=True)
        LLM_CALLS_LOG.unlink(missing_ok=True)

    def _advance(self, to: Stage):
        assert self.stage.value == to.value - 1, (
            f"Stage ordering violation: expected {Stage(to.value - 1).name}, "
            f"currently at {self.stage.name}"
        )
        self.stage = to
        print(f"[STAGE] {to.name}")

    # -----------------------------------------------------------------------
    # LLM helpers
    # -----------------------------------------------------------------------

    def _log_llm_call(self, stage: str, source_id, entry_ids, prompt: str,
                      input_artifacts, output_artifact):
        record = {
            "stage": stage,
            "source_id": source_id,
            "entry_ids": entry_ids,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "provider": "openai",
            "model": LLM_MODEL,
            "prompt_hash": hashlib.sha256(prompt.encode()).hexdigest()[:16],
            "input_artifacts": input_artifacts,
            "output_artifact": output_artifact,
        }
        with open(LLM_CALLS_LOG, "a") as f:
            f.write(json.dumps(record) + "\n")

    def _call_llm(self, stage: str, source_id, entry_ids, prompt: str,
                  input_artifacts, output_artifact, system: str = None) -> dict:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        self._log_llm_call(stage, source_id, entry_ids, prompt,
                           input_artifacts, output_artifact)

        response = self.client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            response_format={"type": "json_object"},
            temperature=0,
        )
        text = response.choices[0].message.content
        return json.loads(text)

    # -----------------------------------------------------------------------
    # Stage 1: Load Sources
    # -----------------------------------------------------------------------

    def load_sources(self):
        self._advance(Stage.SOURCES_LOADED)
        with open("changelog_sources.json") as f:
            data = json.load(f)
        self.sources = data["sources"]
        print(f"  Loaded {len(self.sources)} sources")

    # -----------------------------------------------------------------------
    # Stage 2: Fetch Changelogs
    # -----------------------------------------------------------------------

    def fetch_changelogs(self):
        self._advance(Stage.CHANGELOGS_FETCHED)
        headers = {"User-Agent": "changelog-pipeline/1.0"}
        cutoff = datetime.now(timezone.utc).date() - timedelta(days=CUTOFF_DAYS)
        for src in self.sources:
            sid = src["source_id"]
            fmt = src["format"]
            try:
                if fmt == "html":
                    combined = self._fetch_html_paginated(src["url"], headers, cutoff)
                    self.raw_changelogs[sid] = combined
                    print(f"  Fetched {sid} ({len(combined)} chars total across pages)")
                else:
                    resp = requests.get(src["url"], headers=headers, timeout=30)
                    resp.raise_for_status()
                    self.raw_changelogs[sid] = resp.text
                    print(f"  Fetched {sid} ({len(resp.text)} chars)")
            except Exception as e:
                print(f"  WARN: Failed to fetch {sid}: {e}")
                self.raw_changelogs[sid] = ""

    def _fetch_html_paginated(self, base_url: str, headers: dict, cutoff) -> str:
        """Fetch all paginated HTML pages until entries go past the 90-day cutoff."""
        all_html_blocks = []
        max_pages = 20  # safety cap

        for page in range(1, max_pages + 1):
            url = f"{base_url}?page={page}" if page > 1 else base_url
            resp = requests.get(url, headers=headers, timeout=30)
            resp.raise_for_status()
            html = resp.text

            soup = BeautifulSoup(html, "lxml")
            rows = soup.find_all("div", class_="changelog-results-row")
            if not rows:
                print(f"    page {page}: no rows found — stopping pagination")
                break

            all_html_blocks.append(html)
            print(f"    page {page}: {len(rows)} rows fetched")

            # Check if the oldest entry on this page is already past the cutoff
            oldest_on_page = None
            for row in rows:
                text = row.get_text(" ", strip=True)
                dm = self._DATE_RE.search(text)
                if dm:
                    try:
                        d = dateutil_parser.parse(dm.group(0)).date()
                        if oldest_on_page is None or d < oldest_on_page:
                            oldest_on_page = d
                    except Exception:
                        pass

            if oldest_on_page and oldest_on_page < cutoff:
                print(f"    page {page}: oldest entry {oldest_on_page} is before cutoff {cutoff} — stopping")
                break

        return "\n".join(all_html_blocks)

    # -----------------------------------------------------------------------
    # Stage 3: Parse Entries
    # -----------------------------------------------------------------------

    def parse_entries(self):
        self._advance(Stage.ENTRIES_PARSED)
        for src in self.sources:
            sid = src["source_id"]
            fmt = src["format"]
            raw = self.raw_changelogs.get(sid, "")
            if fmt == "markdown":
                entries = self._parse_markdown(raw, sid, src["name"])
            else:
                entries = self._parse_html(raw, sid, src["name"])
            self.parsed_entries[sid] = entries
            out = PARSED_DIR / f"{sid}.json"
            with open(out, "w") as f:
                json.dump({"source_id": sid, "entries": entries}, f, indent=2)
            print(f"  Parsed {len(entries)} entries for {sid} -> {out}")

    def _parse_markdown(self, text: str, source_id: str, source_name: str) -> list:
        entries = []
        # Match version headers: ## [x.y.z] - YYYY-MM-DD or ## x.y.z (YYYY-MM-DD) or ## vX.Y.Z ...
        version_pattern = re.compile(
            r"^##\s+(?:\[?)([^\]\n]+?)(?:\]?)\s*[-–]?\s*"
            r"(\d{4}-\d{2}-\d{2}|\w+ \d{1,2},?\s+\d{4})?\s*$",
            re.MULTILINE,
        )
        matches = list(version_pattern.finditer(text))
        for i, m in enumerate(matches):
            version_raw = m.group(1).strip()
            date_raw = m.group(2)
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[start:end].strip()

            # Parse date
            published_at = None
            if date_raw:
                try:
                    published_at = dateutil_parser.parse(date_raw).date().isoformat()
                except Exception:
                    pass
            else:
                # Try to find a date in the version string itself
                date_match = re.search(r"\d{4}-\d{2}-\d{2}", version_raw)
                if date_match:
                    published_at = date_match.group(0)

            # Split body into individual change items
            items = re.split(r"\n(?=[-*#])", body)
            for j, item in enumerate(items):
                item = item.strip()
                if not item or len(item) < 5:
                    continue
                # Determine a short title from first line
                lines = item.splitlines()
                title = re.sub(r"^[-*#\s]+", "", lines[0]).strip()
                if not title:
                    continue
                entry_id = f"{source_id}-{len(entries):03d}"
                entries.append({
                    "entry_id": entry_id,
                    "source_id": source_id,
                    "source": source_name,
                    "version_or_date": version_raw,
                    "published_at": published_at,
                    "change_title": title[:200],
                    "change_body": item[:2000],
                    "change_type_raw": None,
                })
        return entries

    # Matches "Apr 21, 2026", "April 21 2026", "21 April 2026", "2026-04-21" etc.
    _DATE_RE = re.compile(
        r"(?:"
        r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
        r"\.?\s+\d{1,2},?\s+\d{4}"
        r"|\b\d{1,2}\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
        r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+\d{4}"
        r"|\d{4}-\d{2}-\d{2}"
        r")",
        re.IGNORECASE,
    )

    def _parse_html(self, text: str, source_id: str, source_name: str) -> list:
        entries = []
        if not text:
            return entries
        soup = BeautifulSoup(text, "lxml")

        # Try Twilio's specific structure first, then fall back to generic selectors
        items = soup.find_all("div", class_="changelog-results-row")
        if not items:
            items = (
                soup.find_all("article")
                or soup.find_all("li", class_=re.compile(r"changelog", re.I))
                or soup.find_all("div", class_=re.compile(r"changelog-results", re.I))
                or soup.find_all("section")
            )

        # Deduplicate by normalised title+date to handle repeated page wrapper boilerplate
        seen = set()

        for item in items[:200]:  # cap at 200 items
            # Try to extract a date — <time> tag first, then broad regex on text
            time_tag = item.find("time")
            date_str = None
            if time_tag:
                date_str = time_tag.get("datetime") or time_tag.get_text(strip=True)
            if not date_str:
                text_content = item.get_text(" ", strip=True)
                dm = self._DATE_RE.search(text_content)
                if dm:
                    date_str = dm.group(0)

            published_at = None
            if date_str:
                try:
                    published_at = dateutil_parser.parse(date_str).date().isoformat()
                except Exception:
                    pass

            # Extract title & body
            h_tag = item.find(re.compile(r"^h[1-6]$"))
            title = h_tag.get_text(strip=True) if h_tag else ""
            body_text = item.get_text(" ", strip=True)
            if not title:
                title = body_text[:100]
            if len(title) < 3 or len(body_text) < 5:
                continue

            dedup_key = (published_at, title[:80])
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            entry_id = f"{source_id}-{len(entries):03d}"
            entries.append({
                "entry_id": entry_id,
                "source_id": source_id,
                "source": source_name,
                "version_or_date": date_str or "unknown",
                "published_at": published_at,
                "change_title": title[:200],
                "change_body": body_text[:2000],
                "change_type_raw": None,
            })
        return entries

    # -----------------------------------------------------------------------
    # Stage 4: Filter Recent (90-day)
    # -----------------------------------------------------------------------

    def filter_recent(self):
        self._advance(Stage.RECENT_ENTRIES_FILTERED)
        cutoff = datetime.now(timezone.utc).date() - timedelta(days=CUTOFF_DAYS)
        total_kept = 0
        for src in self.sources:
            sid = src["source_id"]
            entries = self.parsed_entries.get(sid, [])
            recent = []
            for e in entries:
                pa = e.get("published_at")
                if pa:
                    try:
                        entry_date = dateutil_parser.parse(pa).date()
                        if entry_date >= cutoff:
                            recent.append(e)
                    except Exception:
                        recent.append(e)  # unparseable date — include conservatively
                else:
                    recent.append(e)  # no date — include conservatively, can't filter
                # If no date, we keep it (can't filter without date)
            self.recent_entries[sid] = recent
            # Update the saved parsed file to mark it
            out = PARSED_DIR / f"{sid}.json"
            with open(out) as f:
                saved = json.load(f)
            saved["recent_entries"] = recent
            saved["cutoff_date"] = cutoff.isoformat()
            saved["total_parsed"] = len(entries)
            saved["recent_count"] = len(recent)
            if not recent:
                saved["empty_reason"] = f"No entries found with published_at >= {cutoff}"
            with open(out, "w") as f:
                json.dump(saved, f, indent=2)
            total_kept += len(recent)
            print(f"  {sid}: {len(entries)} parsed -> {len(recent)} recent (>= {cutoff})")
        print(f"  Total recent entries across all sources: {total_kept}")

    # -----------------------------------------------------------------------
    # Stage 5: Classify Changes (one LLM call per source)
    # -----------------------------------------------------------------------

    def classify_changes(self):
        self._advance(Stage.CHANGES_CLASSIFIED)
        all_classified = {}

        taxonomy_desc = """
Allowed change_type values: deprecation, breaking, enhancement, bugfix, security
Allowed breaking_risk values: critical, high, medium, low, none
- critical: immediate breakage, no fallback
- high: likely breakage requiring code changes
- medium: possible breakage in edge cases
- low: unlikely to affect most users
- none: not a breaking change
"""

        for src in self.sources:
            sid = src["source_id"]
            entries = self.recent_entries.get(sid, [])
            if not entries:
                all_classified[sid] = {
                    "source_id": sid,
                    "source": src["name"],
                    "classified": [],
                    "empty_reason": "No recent entries within 90 days",
                }
                print(f"  {sid}: no recent entries, skipping LLM call")
                continue

            # Prepare entry summaries for LLM
            entries_text = json.dumps(
                [{"entry_id": e["entry_id"], "version_or_date": e["version_or_date"],
                  "change_title": e["change_title"], "change_body": e["change_body"][:500]}
                 for e in entries],
                indent=2
            )

            prompt = f"""You are classifying SDK changelog entries. Use ONLY the controlled taxonomy below.
Do NOT invent new categories or risk levels.

TAXONOMY:
{taxonomy_desc}

OUTPUT FORMAT — return a JSON object with a "classified" array:
{{
  "classified": [
    {{
      "entry_id": "string",
      "change_type": "one of: deprecation|breaking|enhancement|bugfix|security",
      "breaking_risk": "one of: critical|high|medium|low|none",
      "affects_auth": true or false,
      "affects_billing": true or false,
      "affects_data_model": true or false,
      "rationale": "1-2 sentence explanation"
    }}
  ]
}}

ENTRIES FOR {src['name']}:
{entries_text}

Classify every entry. Return only valid taxonomy values.
"""
            result = self._call_llm(
                stage="stage1_classification",
                source_id=sid,
                entry_ids=[e["entry_id"] for e in entries],
                prompt=prompt,
                input_artifacts=[f"parsed_changelogs/{sid}.json"],
                output_artifact="classified_changes.json",
            )

            classified = result.get("classified", [])
            # Validate taxonomy
            valid_classified = []
            for c in classified:
                ct = c.get("change_type", "")
                br = c.get("breaking_risk", "")
                if ct not in VALID_CHANGE_TYPES:
                    print(f"  WARN: Invalid change_type '{ct}' for {c.get('entry_id')} — coercing to 'enhancement'")
                    c["change_type"] = "enhancement"
                if br not in VALID_RISK_LEVELS:
                    print(f"  WARN: Invalid breaking_risk '{br}' for {c.get('entry_id')} — coercing to 'none'")
                    c["breaking_risk"] = "none"
                valid_classified.append(c)

            all_classified[sid] = {
                "source_id": sid,
                "source": src["name"],
                "classified": valid_classified,
            }
            print(f"  {sid}: classified {len(valid_classified)} entries")

        self.classified_changes = all_classified
        with open("classified_changes.json", "w") as f:
            json.dump(all_classified, f, indent=2)
        print("  Saved classified_changes.json")

    # -----------------------------------------------------------------------
    # Stage 6: Select High-Risk Stripe Changes
    # -----------------------------------------------------------------------

    def select_high_risk_stripe(self):
        self._advance(Stage.HIGH_RISK_STRIPE_CHANGES_SELECTED)
        stripe_data = self.classified_changes.get("stripe_node", {})
        classified = stripe_data.get("classified", [])

        # Build a lookup from entry_id -> full entry
        entry_lookup = {e["entry_id"]: e for e in self.recent_entries.get("stripe_node", [])}

        self.high_risk_stripe = []
        for c in classified:
            if c.get("breaking_risk") in ("critical", "high"):
                entry_id = c["entry_id"]
                full_entry = entry_lookup.get(entry_id, {})
                merged = {**full_entry, **c}
                self.high_risk_stripe.append(merged)

        print(f"  High-risk Stripe changes: {len(self.high_risk_stripe)}")
        if not self.high_risk_stripe:
            print("  No high-risk Stripe changes — impact analysis will note this")

    # -----------------------------------------------------------------------
    # Stage 7: Codebase Impact Analysis (Stripe only, Stage 2 LLM)
    # -----------------------------------------------------------------------

    def analyse_codebase_impact(self):
        self._advance(Stage.CODEBASE_IMPACT_ANALYSED)

        with open("codebase_snippet.py") as f:
            snippet = f.read()

        if not self.high_risk_stripe:
            result = {
                "affected_functions": [],
                "explanation": "No high-risk or critical Stripe changes found in the last 90 days.",
                "high_risk_entries_analysed": [],
            }
            with open("codebase_impact.json", "w") as f:
                json.dump(result, f, indent=2)
            self.codebase_impact = []
            print("  No high-risk Stripe changes — wrote empty codebase_impact.json")
            return

        changes_text = json.dumps(
            [{"entry_id": e["entry_id"], "change_title": e.get("change_title", ""),
              "change_body": e.get("change_body", "")[:600],
              "breaking_risk": e.get("breaking_risk"),
              "rationale": e.get("rationale", "")}
             for e in self.high_risk_stripe],
            indent=2
        )

        prompt = f"""You are a senior Python engineer performing codebase impact analysis.

HIGH-RISK STRIPE CHANGES (breaking_risk: critical or high):
{changes_text}

CODEBASE SNIPPET (file: codebase_snippet.py):
```python
{snippet}
```

Analyse each function in the codebase snippet against the high-risk changes.
For each function, determine if it is affected by any of the changes.

Return a JSON object:
{{
  "affected_functions": [
    {{
      "function_name": "string",
      "affected": true,
      "breaking_detail": "specific description of what breaks",
      "suggested_fix_summary": "one-sentence fix description",
      "related_entry_ids": ["entry_id_1"]
    }}
  ],
  "unaffected_functions": ["function_name"],
  "analysis_notes": "string"
}}

Be precise. Reference actual function names from the snippet. Only mark affected=true if there is a concrete reason based on the changelog changes.
"""
        result = self._call_llm(
            stage="stage2_codebase_impact",
            source_id="stripe_node",
            entry_ids=[e["entry_id"] for e in self.high_risk_stripe],
            prompt=prompt,
            input_artifacts=["codebase_snippet.py", "classified_changes.json"],
            output_artifact="codebase_impact.json",
        )

        result["high_risk_entries_analysed"] = [e["entry_id"] for e in self.high_risk_stripe]
        self.codebase_impact = result.get("affected_functions", [])

        with open("codebase_impact.json", "w") as f:
            json.dump(result, f, indent=2)
        affected_count = sum(1 for fn in self.codebase_impact if fn.get("affected"))
        print(f"  Affected functions: {affected_count} / {len(self.codebase_impact)}")

    # -----------------------------------------------------------------------
    # Stage 8: Migration Guide Generation (Stage 3 LLM)
    # -----------------------------------------------------------------------

    def generate_migration_guides(self):
        self._advance(Stage.MIGRATION_GUIDES_GENERATED)

        affected = [fn for fn in self.codebase_impact if fn.get("affected")]
        self.migration_guides = []

        if not affected:
            with open("migration_guides.md", "w") as f:
                f.write("# Migration Guides\n\nNo affected functions requiring migration were identified.\n")
            print("  No affected functions — wrote empty migration_guides.md")
            return

        with open("codebase_snippet.py") as f:
            snippet = f.read()

        # Build context about relevant changes
        entry_ids_needed = set()
        for fn in affected:
            entry_ids_needed.update(fn.get("related_entry_ids", []))

        entry_lookup = {e["entry_id"]: e for e in self.recent_entries.get("stripe_node", [])}
        relevant_changes = [entry_lookup[eid] for eid in entry_ids_needed if eid in entry_lookup]

        functions_text = json.dumps(affected, indent=2)
        changes_text = json.dumps(
            [{"entry_id": e["entry_id"], "change_title": e.get("change_title", ""),
              "change_body": e.get("change_body", "")[:800]}
             for e in relevant_changes],
            indent=2
        )

        prompt = f"""You are a Python migration guide author. Generate migration guides for these affected functions.

AFFECTED FUNCTIONS:
{functions_text}

RELEVANT CHANGELOG CHANGES:
{changes_text}

CURRENT CODEBASE:
```python
{snippet}
```

For each affected function, produce a migration guide. Return a JSON object:
{{
  "migration_guides": [
    {{
      "function_name": "string",
      "before_code": "the current Python implementation (exact copy from codebase)",
      "after_code": "corrected Python implementation — MUST be syntactically valid Python",
      "explanation": "one sentence explaining why this change is necessary",
      "related_entry_ids": ["entry_id"]
    }}
  ]
}}

CRITICAL REQUIREMENTS:
- after_code MUST be syntactically valid Python that can be parsed by ast.parse()
- Do not wrap code in markdown fences inside JSON strings
- Include full function definition including def line and return statement
- Do not use placeholder comments like # ... or # TODO
"""
        result = self._call_llm(
            stage="stage3_migration_guides",
            source_id="stripe_node",
            entry_ids=list(entry_ids_needed),
            prompt=prompt,
            input_artifacts=["codebase_snippet.py", "codebase_impact.json"],
            output_artifact="migration_guides.md",
        )

        self.migration_guides = result.get("migration_guides", [])

        # Write markdown
        lines = ["# Migration Guides\n", f"Generated: {datetime.now(timezone.utc).isoformat()}\n\n"]
        for guide in self.migration_guides:
            fn = guide.get("function_name", "unknown")
            lines.append(f"## `{fn}`\n\n")
            lines.append(f"**Why:** {guide.get('explanation', '')}\n\n")
            lines.append("### Before\n\n```python\n")
            lines.append(guide.get("before_code", "") + "\n")
            lines.append("```\n\n### After\n\n```python\n")
            lines.append(guide.get("after_code", "") + "\n")
            lines.append("```\n\n")
            related = guide.get("related_entry_ids", [])
            if related:
                lines.append(f"**Related entries:** {', '.join(related)}\n\n")
            lines.append("---\n\n")

        with open("migration_guides.md", "w") as f:
            f.writelines(lines)
        print(f"  Generated {len(self.migration_guides)} migration guides -> migration_guides.md")

    # -----------------------------------------------------------------------
    # Stage 9: Validate Migration Code
    # -----------------------------------------------------------------------

    def validate_migration_code(self):
        self._advance(Stage.MIGRATION_CODE_VALIDATED)
        results = []

        for guide in self.migration_guides:
            fn = guide.get("function_name", "unknown")
            after_code = guide.get("after_code", "")
            valid = False
            error = None
            try:
                ast.parse(after_code)
                valid = True
            except SyntaxError as e:
                error = str(e)

            results.append({
                "function_name": fn,
                "valid": valid,
                "syntax_error": error,
                "ready_to_apply": valid,
                "code_length": len(after_code),
            })
            status = "OK" if valid else f"INVALID: {error}"
            print(f"  {fn}: {status}")

        if not results:
            results.append({
                "function_name": "__no_migrations__",
                "valid": True,
                "syntax_error": None,
                "ready_to_apply": False,
                "note": "No migration guides were generated",
            })

        with open("migration_validation.json", "w") as f:
            json.dump({"validation_results": results, "all_valid": all(r["valid"] for r in results)}, f, indent=2)
        print("  Saved migration_validation.json")

    # -----------------------------------------------------------------------
    # Stage 10: Write Impact Report
    # -----------------------------------------------------------------------

    def write_impact_report(self):
        self._advance(Stage.IMPACT_REPORT_WRITTEN)

        # Gather stats
        total_parsed = sum(len(e) for e in self.parsed_entries.values())
        total_recent = sum(len(e) for e in self.recent_entries.values())
        high_risk_count = len(self.high_risk_stripe)
        affected_count = sum(1 for fn in self.codebase_impact if fn.get("affected"))

        # Count breaking/high-risk across all sources
        all_classified_flat = []
        for sid, data in self.classified_changes.items():
            all_classified_flat.extend(data.get("classified", []))
        breaking_count = sum(
            1 for c in all_classified_flat
            if c.get("breaking_risk") in ("critical", "high")
        )
        security_count = sum(
            1 for c in all_classified_flat
            if c.get("change_type") == "security"
        )

        now = datetime.now(timezone.utc).isoformat()
        cutoff = (datetime.now(timezone.utc).date() - timedelta(days=CUTOFF_DAYS)).isoformat()

        lines = [
            "# Developer Impact Report\n\n",
            f"Generated: {now}  \n",
            f"90-day window: {cutoff} to present\n\n",
            "---\n\n",
            "## Executive Summary\n\n",
            f"- **Total changelog entries ingested:** {total_parsed}\n",
            f"- **Recent entries (within 90 days):** {total_recent}\n",
            f"- **Breaking or high-risk changes:** {breaking_count}\n",
            f"- **Security changes:** {security_count}\n",
            f"- **Affected functions in codebase:** {affected_count}\n\n",
            "---\n\n",
            "## Breaking Changes by Source\n\n",
        ]

        for src in self.sources:
            sid = src["source_id"]
            data = self.classified_changes.get(sid, {})
            classified = data.get("classified", [])
            breaking = [c for c in classified if c.get("breaking_risk") in ("critical", "high")]
            lines.append(f"### {src['name']} (`{sid}`)\n\n")
            if data.get("empty_reason"):
                lines.append(f"*{data['empty_reason']}*\n\n")
            elif not breaking:
                lines.append("No critical or high-risk breaking changes detected.\n\n")
            else:
                for c in breaking:
                    lines.append(f"- **[{c['breaking_risk'].upper()}]** `{c['entry_id']}` — {c.get('rationale', '')}\n")
                lines.append("\n")

        lines.append("---\n\n## Codebase Impact\n\n")
        if not self.codebase_impact:
            lines.append("No codebase impact analysis was performed (no high-risk Stripe changes).\n\n")
        else:
            for fn in self.codebase_impact:
                status = "**AFFECTED**" if fn.get("affected") else "Not affected"
                lines.append(f"### `{fn['function_name']}` — {status}\n\n")
                if fn.get("affected"):
                    lines.append(f"- **Breaking detail:** {fn.get('breaking_detail', '')}\n")
                    lines.append(f"- **Suggested fix:** {fn.get('suggested_fix_summary', '')}\n")
                    related = fn.get("related_entry_ids", [])
                    if related:
                        lines.append(f"- **Related:** {', '.join(related)}\n")
                lines.append("\n")

        lines.append("---\n\n## Migration Guides\n\n")
        if not self.migration_guides:
            lines.append("No migration guides required.\n\n")
        else:
            lines.append("See [migration_guides.md](migration_guides.md) for full details.\n\n")
            for guide in self.migration_guides:
                lines.append(f"- `{guide['function_name']}`: {guide.get('explanation', '')}\n")
            lines.append("\n")

        lines.append("---\n\n## Unaffected Sources\n\n")
        unaffected = [
            src for src in self.sources
            if not any(
                c.get("breaking_risk") in ("critical", "high")
                for c in self.classified_changes.get(src["source_id"], {}).get("classified", [])
            )
        ]
        if unaffected:
            for src in unaffected:
                lines.append(f"- **{src['name']}**: No critical or high-risk breaking changes detected.\n")
        else:
            lines.append("All sources have at least one high-risk change.\n")
        lines.append("\n")

        lines.append("---\n\n## Security Alerts\n\n")
        if self.security_alerts:
            lines.append(f"**{len(self.security_alerts)} security-related change(s) detected.** See [security_alerts.json](security_alerts.json).\n\n")
            for alert in self.security_alerts:
                lines.append(f"- `{alert['entry_id']}` ({alert['source_id']}): {alert.get('summary', '')}\n")
        else:
            lines.append("No security changes detected in the last 90 days.\n")
        lines.append("\n")

        lines.append("---\n\n## Version Pinning Recommendation\n\n")
        lines.append("See [version_pinning.md](version_pinning.md) for specific pinning recommendations.\n\n")

        with open("impact_report.md", "w") as f:
            f.writelines(lines)
        print("  Saved impact_report.md")

    # -----------------------------------------------------------------------
    # Stage 11: Optional Outputs (security, pinning, stretch)
    # -----------------------------------------------------------------------

    def generate_optional_outputs(self):
        self._advance(Stage.OPTIONAL_OUTPUTS_GENERATED)
        self._generate_security_alerts()
        self._generate_version_pinning()
        self._generate_changelog_diff()
        self._generate_typescript_migration()

    def _generate_security_alerts(self):
        alerts = []
        for src in self.sources:
            sid = src["source_id"]
            data = self.classified_changes.get(sid, {})
            classified = data.get("classified", [])
            entry_lookup = {e["entry_id"]: e for e in self.recent_entries.get(sid, [])}
            for c in classified:
                if c.get("change_type") == "security":
                    entry = entry_lookup.get(c["entry_id"], {})
                    alerts.append({
                        "entry_id": c["entry_id"],
                        "source_id": sid,
                        "severity": c.get("breaking_risk", "unknown"),
                        "summary": entry.get("change_title", c.get("rationale", "")),
                        "draft_slack_notification": (
                            f":rotating_light: *Security Alert* | {src['name']}\n"
                            f"Entry: `{c['entry_id']}`\n"
                            f"Risk: {c.get('breaking_risk', 'unknown').upper()}\n"
                            f"Summary: {entry.get('change_title', '')[:200]}\n"
                            f"Action: Review and patch immediately if affected."
                        ),
                    })
        self.security_alerts = alerts
        with open("security_alerts.json", "w") as f:
            json.dump({"security_alerts": alerts, "count": len(alerts)}, f, indent=2)
        print(f"  Security alerts: {len(alerts)} -> security_alerts.json")

    def _generate_version_pinning(self):
        lines = [
            "# Version Pinning Recommendations\n\n",
            f"Generated: {datetime.now(timezone.utc).isoformat()}\n\n",
            "Based on classified breaking changes detected in the last 90 days.\n\n",
        ]

        has_stripe_risk = any(
            c.get("breaking_risk") in ("critical", "high")
            for c in self.classified_changes.get("stripe_node", {}).get("classified", [])
        )
        has_openai_risk = any(
            c.get("breaking_risk") in ("critical", "high")
            for c in self.classified_changes.get("openai_python", {}).get("classified", [])
        )

        lines.append("## Python (`requirements.txt` style)\n\n```\n")
        if has_openai_risk:
            lines.append("# OpenAI Python SDK — breaking changes detected; pin current version\n")
            lines.append("openai>=1.0.0,<2.0.0\n")
            lines.append("# When to unpin: after reviewing and applying all migration guides\n\n")
        else:
            lines.append("# OpenAI Python SDK — no high-risk changes; allow minor updates\n")
            lines.append("openai>=1.0.0\n\n")
        lines.append("```\n\n")

        lines.append("## Node.js (`package.json` style)\n\n```json\n{\n  \"dependencies\": {\n")
        if has_stripe_risk:
            lines.append('    "stripe": "^16.0.0",\n')
            lines.append('    // Breaking changes detected — pin to current major; test before upgrading\n')
        else:
            lines.append('    "stripe": "^16.0.0"\n')
        lines.append("  }\n}\n```\n\n")

        lines.append("## Guidance\n\n")
        lines.append("- **When to unpin:** After applying migration guides and running full integration test suite.\n")
        lines.append("- **Upgrade path:** Run `make validate` after upgrading to confirm no new breakage.\n")

        with open("version_pinning.md", "w") as f:
            f.writelines(lines)
        print("  Saved version_pinning.md")

    def _generate_changelog_diff(self):
        """Stretch: simulate a delta run with 2 fabricated Stripe entries."""
        stripe_recent = self.recent_entries.get("stripe_node", [])
        snapshot = list(stripe_recent)  # copy

        # Fabricate 2 new entries
        today = datetime.now(timezone.utc).date().isoformat()
        fabricated = [
            {
                "entry_id": "stripe_node-delta-001",
                "source_id": "stripe_node",
                "source": "Stripe Node.js SDK",
                "version_or_date": "v99.0.0-delta",
                "published_at": today,
                "change_title": "[FABRICATED] stripe.PaymentIntent.create now requires idempotency_key",
                "change_body": "BREAKING: All PaymentIntent.create calls must include an idempotency_key parameter to prevent duplicate charges. Calls without this parameter will now raise a StripeInvalidRequestError.",
                "change_type_raw": "breaking",
            },
            {
                "entry_id": "stripe_node-delta-002",
                "source_id": "stripe_node",
                "source": "Stripe Node.js SDK",
                "version_or_date": "v99.0.0-delta",
                "published_at": today,
                "change_title": "[FABRICATED] stripe.Charge.list deprecated in favour of stripe.PaymentIntent.list",
                "change_body": "DEPRECATION: stripe.Charge.list is deprecated and will be removed in v100. Migrate to stripe.PaymentIntent.list with status filter. stripe.Charge.list will return a deprecation warning header.",
                "change_type_raw": "deprecation",
            },
        ]

        delta_entries = fabricated  # only new entries
        delta_entry_ids = [e["entry_id"] for e in delta_entries]

        # Classify only the delta
        delta_classified = []
        if delta_entries:
            entries_text = json.dumps(
                [{"entry_id": e["entry_id"], "change_title": e["change_title"],
                  "change_body": e["change_body"]} for e in delta_entries],
                indent=2
            )
            prompt = f"""Classify only these NEW changelog entries using the controlled taxonomy.

Allowed change_type: deprecation, breaking, enhancement, bugfix, security
Allowed breaking_risk: critical, high, medium, low, none

Return JSON:
{{"classified": [{{"entry_id":"string","change_type":"string","breaking_risk":"string","affects_auth":false,"affects_billing":false,"affects_data_model":false,"rationale":"string"}}]}}

DELTA ENTRIES:
{entries_text}
"""
            result = self._call_llm(
                stage="stage1_classification_delta",
                source_id="stripe_node",
                entry_ids=delta_entry_ids,
                prompt=prompt,
                input_artifacts=["parsed_changelogs/stripe_node.json"],
                output_artifact="delta_processing_report.json",
            )
            delta_classified = result.get("classified", [])
            # Validate taxonomy
            for c in delta_classified:
                if c.get("change_type") not in VALID_CHANGE_TYPES:
                    c["change_type"] = "enhancement"
                if c.get("breaking_risk") not in VALID_RISK_LEVELS:
                    c["breaking_risk"] = "none"

        report = {
            "snapshot_entry_count": len(snapshot),
            "delta_entry_count": len(delta_entries),
            "delta_entry_ids": delta_entry_ids,
            "fabricated_entries": fabricated,
            "delta_classified": delta_classified,
            "verification": {
                "only_new_entries_processed": True,
                "snapshot_entry_ids_unchanged": [e["entry_id"] for e in snapshot],
            },
        }
        with open("delta_processing_report.json", "w") as f:
            json.dump(report, f, indent=2)
        print("  Saved delta_processing_report.json (stretch)")

    def _generate_typescript_migration(self):
        """Stretch: TypeScript equivalent of Python migration guides."""
        if not self.migration_guides:
            with open("typescript_migration.md", "w") as f:
                f.write("# TypeScript Migration\n\nNo Python migrations to translate.\n")
            print("  No Python migrations — wrote empty typescript_migration.md")
            return

        guides_text = json.dumps(
            [{"function_name": g["function_name"], "after_code": g["after_code"],
              "explanation": g["explanation"]} for g in self.migration_guides],
            indent=2
        )

        prompt = f"""You are a TypeScript engineer. Translate these Python (Stripe) migration guides into equivalent TypeScript using the Stripe Node.js SDK.

PYTHON MIGRATION GUIDES:
{guides_text}

For each guide, produce a TypeScript equivalent. Return JSON:
{{
  "typescript_guides": [
    {{
      "function_name": "string",
      "typescript_code": "full TypeScript function implementation",
      "notes": "any TS-specific considerations"
    }}
  ]
}}

Requirements:
- Use stripe.PaymentIntents.create / stripe.Customers.create etc. (Stripe Node.js SDK)
- Use async/await
- TypeScript types where appropriate
- Functionally equivalent to the Python after_code
"""
        result = self._call_llm(
            stage="typescript_migration",
            source_id="stripe_node",
            entry_ids=[g.get("related_entry_ids", [None])[0] for g in self.migration_guides if g.get("related_entry_ids")],
            prompt=prompt,
            input_artifacts=["migration_guides.md"],
            output_artifact="typescript_migration.md",
        )

        ts_guides = result.get("typescript_guides", [])
        lines = [
            "# TypeScript Migration Guide\n\n",
            "Equivalent TypeScript (Stripe Node.js SDK) migrations.\n\n",
        ]
        for guide in ts_guides:
            lines.append(f"## `{guide['function_name']}`\n\n")
            if guide.get("notes"):
                lines.append(f"*{guide['notes']}*\n\n")
            lines.append("```typescript\n")
            lines.append(guide.get("typescript_code", "") + "\n")
            lines.append("```\n\n---\n\n")

        with open("typescript_migration.md", "w") as f:
            f.writelines(lines)
        print("  Saved typescript_migration.md (stretch)")

    # -----------------------------------------------------------------------
    # Stage 12: Validation
    # -----------------------------------------------------------------------

    def run_validation(self):
        self._advance(Stage.VALIDATION_COMPLETE)
        errors = []

        required = [
            "parsed_changelogs/stripe_node.json",
            "parsed_changelogs/openai_python.json",
            "parsed_changelogs/twilio.json",
            "classified_changes.json",
            "codebase_impact.json",
            "migration_guides.md",
            "migration_validation.json",
            "impact_report.md",
            "llm_calls.jsonl",
        ]
        for path in required:
            if not Path(path).exists():
                errors.append(f"Missing required artifact: {path}")

        # Check JSON validity
        for path in required:
            if path.endswith(".json") and Path(path).exists():
                try:
                    with open(path) as f:
                        json.load(f)
                except json.JSONDecodeError as e:
                    errors.append(f"Invalid JSON in {path}: {e}")

        # Check taxonomy in classified_changes.json
        if Path("classified_changes.json").exists():
            with open("classified_changes.json") as f:
                cc = json.load(f)
            for sid, data in cc.items():
                for c in data.get("classified", []):
                    if c.get("change_type") not in VALID_CHANGE_TYPES:
                        errors.append(f"Invalid change_type '{c.get('change_type')}' in {sid}")
                    if c.get("breaking_risk") not in VALID_RISK_LEVELS:
                        errors.append(f"Invalid breaking_risk '{c.get('breaking_risk')}' in {sid}")

        # Check LLM call log has required stages
        if Path("llm_calls.jsonl").exists():
            with open("llm_calls.jsonl") as f:
                llm_records = [json.loads(line) for line in f if line.strip()]
            stages_logged = {r["stage"] for r in llm_records}
            required_stages = {"stage1_classification", "stage2_codebase_impact", "stage3_migration_guides"}
            # stage1 must have separate record per source (excluding empty sources)
            stage1_sources = {r["source_id"] for r in llm_records if r["stage"] == "stage1_classification"}
            sources_with_data = {
                sid for sid, data in self.classified_changes.items()
                if data.get("classified")
            }
            missing_stage1 = sources_with_data - stage1_sources
            if missing_stage1:
                errors.append(f"Missing stage1_classification records for: {missing_stage1}")

        # Check report sections
        if Path("impact_report.md").exists():
            with open("impact_report.md") as f:
                report_text = f.read()
            required_sections = [
                "Executive Summary", "Breaking Changes by Source",
                "Codebase Impact", "Migration Guides",
                "Unaffected Sources", "Security Alerts", "Version Pinning",
            ]
            for section in required_sections:
                if section not in report_text:
                    errors.append(f"Missing section '{section}' in impact_report.md")

        if errors:
            print(f"  VALIDATION ISSUES ({len(errors)}):")
            for e in errors:
                print(f"    - {e}")
        else:
            print("  All validation checks passed")

        return errors

    # -----------------------------------------------------------------------
    # Stage 13: Finalise
    # -----------------------------------------------------------------------

    def finalise(self):
        self._advance(Stage.RESULTS_FINALISED)
        print("\n=== Pipeline Complete ===")
        print("Artifacts generated:")
        artifacts = [
            "parsed_changelogs/",
            "classified_changes.json",
            "codebase_impact.json",
            "migration_guides.md",
            "migration_validation.json",
            "impact_report.md",
            "security_alerts.json",
            "version_pinning.md",
            "delta_processing_report.json",
            "typescript_migration.md",
            "llm_calls.jsonl",
        ]
        for a in artifacts:
            exists = Path(a).exists() or Path(a).is_dir()
            mark = "✓" if exists else "✗"
            print(f"  {mark} {a}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=== SDK Changelog Monitoring Pipeline ===\n")
    p = Pipeline()

    try:
        p.load_sources()
        p.fetch_changelogs()
        p.parse_entries()
        p.filter_recent()
        p.classify_changes()
        p.select_high_risk_stripe()
        p.analyse_codebase_impact()
        p.generate_migration_guides()
        p.validate_migration_code()
        p.write_impact_report()
        p.generate_optional_outputs()
        errors = p.run_validation()
        p.finalise()

        if errors:
            print(f"\nWarning: {len(errors)} validation issue(s) detected.")
            sys.exit(1)
    except Exception as e:
        print(f"\nPipeline failed at stage {p.stage.name}: {e}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
