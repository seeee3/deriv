"""
Standalone validation script for the SDK Changelog Monitoring Pipeline.
Run: python validate.py
"""

import ast
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

VALID_CHANGE_TYPES = {"deprecation", "breaking", "enhancement", "bugfix", "security"}
VALID_RISK_LEVELS = {"critical", "high", "medium", "low", "none"}

REQUIRED_ENTRY_FIELDS = {
    "entry_id", "source_id", "source", "version_or_date",
    "published_at", "change_title", "change_body", "change_type_raw",
}

REQUIRED_CLASSIFIED_FIELDS = {
    "entry_id", "change_type", "breaking_risk",
    "affects_auth", "affects_billing", "affects_data_model", "rationale",
}

REQUIRED_REPORT_SECTIONS = [
    "Executive Summary",
    "Breaking Changes by Source",
    "Codebase Impact",
    "Migration Guides",
    "Unaffected Sources",
    "Security Alerts",
    "Version Pinning",
]

REQUIRED_LLM_STAGES = {"stage1_classification", "stage2_codebase_impact", "stage3_migration_guides"}


def check(condition: bool, msg: str, errors: list, warnings: list, warn: bool = False):
    if not condition:
        if warn:
            warnings.append(f"WARN  {msg}")
        else:
            errors.append(f"FAIL  {msg}")


def validate():
    errors = []
    warnings = []
    passed = []

    # -----------------------------------------------------------------------
    # 1. Required artifacts exist
    # -----------------------------------------------------------------------
    required_files = [
        "changelog_sources.json",
        "codebase_snippet.py",
        "classified_changes.json",
        "codebase_impact.json",
        "migration_guides.md",
        "migration_validation.json",
        "impact_report.md",
        "llm_calls.jsonl",
    ]
    required_dirs = ["parsed_changelogs"]

    for f in required_files:
        exists = Path(f).exists()
        check(exists, f"Required artifact missing: {f}", errors, warnings)
        if exists:
            passed.append(f"Artifact exists: {f}")

    for d in required_dirs:
        exists = Path(d).is_dir()
        check(exists, f"Required directory missing: {d}/", errors, warnings)
        if exists:
            passed.append(f"Directory exists: {d}/")

    # -----------------------------------------------------------------------
    # 2. JSON validity
    # -----------------------------------------------------------------------
    json_files = [f for f in required_files if f.endswith(".json")]
    json_files.append("security_alerts.json")

    for f in json_files:
        p = Path(f)
        if not p.exists():
            continue
        try:
            with open(p) as fp:
                json.load(fp)
            passed.append(f"Valid JSON: {f}")
        except json.JSONDecodeError as e:
            errors.append(f"FAIL  Invalid JSON in {f}: {e}")

    # -----------------------------------------------------------------------
    # 3. changelog_sources.json has required structure
    # -----------------------------------------------------------------------
    if Path("changelog_sources.json").exists():
        with open("changelog_sources.json") as f:
            sources_data = json.load(f)
        sources = sources_data.get("sources", [])
        configured_source_ids = {s["source_id"] for s in sources}
        check(len(sources) > 0, "changelog_sources.json has no sources", errors, warnings)
        passed.append(f"Sources configured: {configured_source_ids}")

    # -----------------------------------------------------------------------
    # 4. Parsed changelog entries have required fields and 90-day filter applied
    # -----------------------------------------------------------------------
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=90)
    source_ids_fetched = set()

    if Path("parsed_changelogs").is_dir():
        for parsed_file in Path("parsed_changelogs").glob("*.json"):
            with open(parsed_file) as f:
                data = json.load(f)

            sid = data.get("source_id", parsed_file.stem)
            source_ids_fetched.add(sid)

            # Check recent_entries (filtered) exist as field
            recent = data.get("recent_entries", data.get("entries", []))
            all_entries = data.get("entries", [])

            # Verify required fields on entries
            for entry in all_entries[:10]:  # check first 10
                missing = REQUIRED_ENTRY_FIELDS - set(entry.keys())
                check(
                    not missing,
                    f"{parsed_file.name}: entry {entry.get('entry_id')} missing fields: {missing}",
                    errors, warnings
                )

            # Verify 90-day filter: no recent entry should be older than cutoff
            for entry in recent:
                pa = entry.get("published_at")
                if pa:
                    try:
                        from dateutil import parser as dp
                        entry_date = dp.parse(pa).date()
                        check(
                            entry_date >= cutoff,
                            f"{parsed_file.name}: entry {entry.get('entry_id')} with date {pa} is older than 90-day cutoff {cutoff}",
                            errors, warnings,
                        )
                    except Exception:
                        pass

            passed.append(f"Parsed file validated: {parsed_file.name} ({len(all_entries)} entries, {len(recent)} recent)")

        # Check all configured sources were fetched
        if 'configured_source_ids' in locals():
            missing_sources = configured_source_ids - source_ids_fetched
            check(
                not missing_sources,
                f"Sources not fetched or parsed: {missing_sources}",
                errors, warnings, warn=True
            )

    # -----------------------------------------------------------------------
    # 5. classified_changes.json: taxonomy, required fields, per-source records
    # -----------------------------------------------------------------------
    if Path("classified_changes.json").exists():
        with open("classified_changes.json") as f:
            cc = json.load(f)

        for sid, data in cc.items():
            classified = data.get("classified", [])
            for c in classified:
                ct = c.get("change_type", "")
                br = c.get("breaking_risk", "")
                check(ct in VALID_CHANGE_TYPES, f"Invalid change_type '{ct}' in {sid}", errors, warnings)
                check(br in VALID_RISK_LEVELS, f"Invalid breaking_risk '{br}' in {sid}", errors, warnings)
                missing = REQUIRED_CLASSIFIED_FIELDS - set(c.keys())
                check(not missing, f"Missing classified fields in {sid}: {missing}", errors, warnings)

        passed.append(f"classified_changes.json taxonomy validated ({len(cc)} sources)")

    # -----------------------------------------------------------------------
    # 6. LLM call log: required stages, per-source stage1 calls, required fields
    # -----------------------------------------------------------------------
    llm_records = []
    if Path("llm_calls.jsonl").exists():
        with open("llm_calls.jsonl") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        llm_records.append(json.loads(line))
                    except json.JSONDecodeError:
                        errors.append(f"FAIL  Invalid JSON line in llm_calls.jsonl: {line[:80]}")

        required_llm_fields = {"stage", "source_id", "entry_ids", "timestamp", "provider",
                               "model", "prompt_hash", "input_artifacts", "output_artifact"}
        for i, rec in enumerate(llm_records):
            missing = required_llm_fields - set(rec.keys())
            check(not missing, f"llm_calls.jsonl record {i} missing fields: {missing}", errors, warnings)

        stages_logged = {r["stage"] for r in llm_records}

        # stage2 and stage3 required (if codebase impact was performed)
        has_affected = False
        if Path("codebase_impact.json").exists():
            with open("codebase_impact.json") as f:
                ci = json.load(f)
            has_affected = bool(ci.get("affected_functions"))

        check(
            "stage2_codebase_impact" in stages_logged,
            "No stage2_codebase_impact record in llm_calls.jsonl",
            errors, warnings, warn=not has_affected
        )

        # stage3 required if migration guides exist
        has_guides = False
        if Path("migration_guides.md").exists():
            content = Path("migration_guides.md").read_text()
            has_guides = "## `" in content

        check(
            "stage3_migration_guides" in stages_logged,
            "No stage3_migration_guides record in llm_calls.jsonl",
            errors, warnings, warn=not has_guides
        )

        # stage1 must have separate record per source with data
        stage1_source_ids = {r["source_id"] for r in llm_records if r["stage"] == "stage1_classification"}
        if Path("classified_changes.json").exists():
            with open("classified_changes.json") as f:
                cc_check = json.load(f)
            sources_with_data = {sid for sid, d in cc_check.items() if d.get("classified")}
            missing_stage1 = sources_with_data - stage1_source_ids
            check(
                not missing_stage1,
                f"Missing stage1 LLM call records for sources: {missing_stage1}",
                errors, warnings
            )
            passed.append(f"stage1 LLM calls verified for: {stage1_source_ids}")

        passed.append(f"llm_calls.jsonl: {len(llm_records)} records, stages: {stages_logged}")

    # -----------------------------------------------------------------------
    # 7. codebase_impact.json: uses codebase snippet, has required fields
    # -----------------------------------------------------------------------
    if Path("codebase_impact.json").exists():
        with open("codebase_impact.json") as f:
            ci = json.load(f)

        # Check that stage2 LLM call referenced codebase_snippet.py
        stage2_records = [r for r in llm_records if r["stage"] == "stage2_codebase_impact"]
        for rec in stage2_records:
            input_arts = rec.get("input_artifacts", [])
            check(
                any("codebase_snippet" in a for a in input_arts),
                "stage2 LLM call does not list codebase_snippet.py as input_artifact",
                errors, warnings
            )

        affected = ci.get("affected_functions", [])
        for fn in affected:
            for field in ("function_name", "affected", "breaking_detail", "suggested_fix_summary"):
                check(field in fn, f"codebase_impact: function entry missing field '{field}'", errors, warnings)

        passed.append(f"codebase_impact.json: {len(affected)} function entries")

    # -----------------------------------------------------------------------
    # 8. migration_guides.md: exists for each affected function
    # -----------------------------------------------------------------------
    if Path("migration_guides.md").exists() and Path("codebase_impact.json").exists():
        with open("codebase_impact.json") as f:
            ci = json.load(f)
        affected_functions = [fn["function_name"] for fn in ci.get("affected_functions", []) if fn.get("affected")]

        with open("migration_guides.md") as f:
            guide_text = f.read()

        for fn_name in affected_functions:
            check(
                fn_name in guide_text,
                f"migration_guides.md missing guide for affected function '{fn_name}'",
                errors, warnings
            )

        passed.append(f"migration_guides.md covers {len(affected_functions)} affected function(s)")

    # -----------------------------------------------------------------------
    # 9. migration_validation.json: after-code syntax validated
    # -----------------------------------------------------------------------
    if Path("migration_validation.json").exists():
        with open("migration_validation.json") as f:
            mv = json.load(f)

        results = mv.get("validation_results", [])
        for r in results:
            if not r.get("valid") and r.get("ready_to_apply"):
                errors.append(f"FAIL  migration_validation: invalid code marked as ready_to_apply for {r.get('function_name')}")

        # Cross-check: also parse after-code blocks from migration_guides.md directly
        if Path("migration_guides.md").exists():
            guide_text = Path("migration_guides.md").read_text()
            after_blocks = re.findall(r"### After\s*```python\n(.*?)```", guide_text, re.DOTALL)
            for i, block in enumerate(after_blocks):
                try:
                    ast.parse(block)
                    passed.append(f"After-code block {i+1}: valid Python syntax")
                except SyntaxError as e:
                    errors.append(f"FAIL  After-code block {i+1} in migration_guides.md has syntax error: {e}")

        passed.append(f"migration_validation.json: {len(results)} entries")

    # -----------------------------------------------------------------------
    # 10. impact_report.md: required sections present
    # -----------------------------------------------------------------------
    if Path("impact_report.md").exists():
        with open("impact_report.md") as f:
            report_text = f.read()

        for section in REQUIRED_REPORT_SECTIONS:
            check(
                section in report_text,
                f"impact_report.md missing section: '{section}'",
                errors, warnings
            )
        passed.append("impact_report.md sections verified")

    # -----------------------------------------------------------------------
    # Summary
    # -----------------------------------------------------------------------
    print("\n=== Validation Report ===\n")
    print(f"PASSED ({len(passed)}):")
    for p in passed:
        print(f"  ✓ {p}")

    if warnings:
        print(f"\nWARNINGS ({len(warnings)}):")
        for w in warnings:
            print(f"  ⚠ {w}")

    if errors:
        print(f"\nFAILED ({len(errors)}):")
        for e in errors:
            print(f"  ✗ {e}")
        print(f"\nValidation FAILED: {len(errors)} error(s), {len(warnings)} warning(s)")
        sys.exit(1)
    else:
        print(f"\nValidation PASSED: all checks OK ({len(warnings)} warning(s))")
        sys.exit(0)


if __name__ == "__main__":
    validate()
