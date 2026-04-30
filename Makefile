.PHONY: run validate install clean

install:
	pip install -r requirements.txt

run:
	python pipeline.py

validate:
	python validate.py

clean:
	rm -rf parsed_changelogs/ classified_changes.json codebase_impact.json \
		migration_guides.md migration_validation.json impact_report.md \
		security_alerts.json version_pinning.md delta_processing_report.json \
		typescript_migration.md llm_calls.jsonl
