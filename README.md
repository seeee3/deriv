# SDK Changelog Monitoring Pipeline

A replayable, staged AI pipeline that monitors public SDK and API changelogs, classifies breaking changes, analyses codebase impact, and generates migration guides with a full developer impact report.

## Requirements

- Python 3.9+
- OpenAI API key in `OPENAI_API_KEY` environment variable

## Setup

```bash
pip install -r requirements.txt
```

## Usage

```bash
# Run the full pipeline
make run

# Validate all generated artifacts
make validate

# Delete all generated artifacts (keeps input files)
make clean
```

## Pipeline Stages

The pipeline enforces strict stage ordering:

```
INIT
 → SOURCES_LOADED            # reads changelog_sources.json
 → CHANGELOGS_FETCHED        # HTTP fetch (markdown + paginated HTML)
 → ENTRIES_PARSED            # deterministic parsing, no LLM
 → RECENT_ENTRIES_FILTERED   # 90-day cutoff applied in code
 → CHANGES_CLASSIFIED        # Stage 1 LLM: one call per source
 → HIGH_RISK_STRIPE_CHANGES_SELECTED
 → CODEBASE_IMPACT_ANALYSED  # Stage 2 LLM: Stripe only, uses codebase_snippet.py
 → MIGRATION_GUIDES_GENERATED # Stage 3 LLM: per affected function
 → MIGRATION_CODE_VALIDATED  # ast.parse() — deterministic, no LLM
 → IMPACT_REPORT_WRITTEN
 → OPTIONAL_OUTPUTS_GENERATED # security alerts, version pinning, stretch goals
 → VALIDATION_COMPLETE
 → RESULTS_FINALISED
```

## Input Files

| File | Description |
|---|---|
| `changelog_sources.json` | List of SDK changelog URLs and formats |
| `codebase_snippet.py` | Python code to analyse for breaking-change impact |

Both files can be replaced with equivalent inputs — the pipeline re-runs fully from scratch.

## Generated Artifacts

| Artifact | Stage | Description |
|---|---|---|
| `parsed_changelogs/{source_id}.json` | 3 | Raw parsed entries per source |
| `classified_changes.json` | 5 | Taxonomy-validated classifications per source |
| `codebase_impact.json` | 7 | Function-level impact analysis |
| `migration_guides.md` | 8 | Before/after Python migration code |
| `migration_validation.json` | 9 | AST syntax validation results |
| `impact_report.md` | 10 | Full developer impact report |
| `security_alerts.json` | 11 | Security changes with draft Slack notifications |
| `version_pinning.md` | 11 | Dependency pinning recommendations |
| `delta_processing_report.json` | 11 | Stretch: changelog diff simulation |
| `typescript_migration.md` | 11 | Stretch: TypeScript equivalent migration |
| `llm_calls.jsonl` | all | Audit log of every LLM call |

## Classification Taxonomy

All LLM outputs are validated against a controlled taxonomy:

**Change types:** `deprecation` · `breaking` · `enhancement` · `bugfix` · `security`

**Breaking risk:** `critical` · `high` · `medium` · `low` · `none`

## LLM Call Structure

Each LLM call is logged to `llm_calls.jsonl` with:
- Stage identifier and source ID
- Entry IDs included in the call
- Timestamp, model, provider
- SHA-256 prompt hash
- Input and output artifact paths

Separate records are required for:
- Each source's Stage 1 classification (never batched across sources)
- Stage 2 Stripe codebase impact analysis
- Stage 3 migration guide generation
- TypeScript migration (stretch)

## Model Configuration

Override the default model via environment variable:

```bash
OPENAI_MODEL=gpt-4o make run
```

Default: `gpt-4o-mini`
