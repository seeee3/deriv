# Version Pinning Recommendations

Generated: 2026-04-30T09:54:14.990142+00:00

Based on classified breaking changes detected in the last 90 days.

## Python (`requirements.txt` style)

```
# OpenAI Python SDK — breaking changes detected; pin current version
openai>=1.0.0,<2.0.0
# When to unpin: after reviewing and applying all migration guides

```

## Node.js (`package.json` style)

```json
{
  "dependencies": {
    "stripe": "^16.0.0",
    // Breaking changes detected — pin to current major; test before upgrading
  }
}
```

## Guidance

- **When to unpin:** After applying migration guides and running full integration test suite.
- **Upgrade path:** Run `make validate` after upgrading to confirm no new breakage.
