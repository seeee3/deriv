# Developer Impact Report

Generated: 2026-04-30T09:54:14.989236+00:00  
90-day window: 2026-01-30 to present

---

## Executive Summary

- **Total changelog entries ingested:** 2665
- **Recent entries (within 90 days):** 190
- **Breaking or high-risk changes:** 13
- **Security changes:** 0
- **Affected functions in codebase:** 3

---

## Breaking Changes by Source

### Stripe Node.js SDK (`stripe_node`)

- **[HIGH]** `stripe_node-012` — Changing the pinned API version may lead to breaking changes, requiring code adjustments.
- **[HIGH]** `stripe_node-014` — Removing `stripeMethod` and standardizing function arguments is a breaking change that requires code adjustments.
- **[HIGH]** `stripe_node-015` — Removing per-request host override is a breaking change that requires code adjustments.
- **[HIGH]** `stripe_node-020` — Changing the pinned API version may lead to breaking changes, requiring code adjustments.
- **[HIGH]** `stripe_node-021` — Adding decimal_string support with a new type is a breaking change that requires code adjustments.
- **[HIGH]** `stripe_node-022` — Throwing an error for wrong webhook parsing is a breaking change that requires code adjustments.
- **[HIGH]** `stripe_node-023` — Adding new OAuth Error classes is a breaking change that requires code adjustments.
- **[HIGH]** `stripe_node-024` — Dropping support for Node 16 is a breaking change that requires code adjustments.
- **[HIGH]** `stripe_node-027` — Breaking changes due to changes in the Stripe API indicate significant adjustments are needed.

### OpenAI Python SDK (`openai_python`)

- **[HIGH]** `openai_python-082` — This entry removes parameters from responses, which is a breaking change that requires code updates.

### Twilio Changelog (`twilio`)

- **[HIGH]** `twilio-005` — The major version release may require code changes due to the introduction of new features and compatibility updates.
- **[HIGH]** `twilio-006` — Dropping support for older Node.js versions is a breaking change that likely requires code updates.
- **[HIGH]** `twilio-007` — The sunset of the Transit CallerID feature requires users to migrate to a new solution, indicating a high risk of breakage.

---

## Codebase Impact

### `create_payment_intent` — **AFFECTED**

- **Breaking detail:** The removal of `stripeMethod` and standardization of function arguments may affect how the `PaymentIntent.create` method is called, especially if it previously relied on callback support or a different argument structure.
- **Suggested fix:** Ensure that the function arguments are passed correctly according to the new API method signatures.
- **Related:** stripe_node-014

### `list_recent_charges` — **AFFECTED**

- **Breaking detail:** The removal of per-request host override may affect how the `Charge.list` method is called if a custom host was previously specified in the request options.
- **Suggested fix:** Update the client configuration to set the host instead of passing it per request.
- **Related:** stripe_node-015

### `create_customer` — **AFFECTED**

- **Breaking detail:** The change in the API version and the removal of callback support may affect how the `Customer.create` method is invoked, particularly if it relies on any deprecated features.
- **Suggested fix:** Review the method call to ensure compliance with the new API version and argument handling.
- **Related:** stripe_node-020, stripe_node-014

---

## Migration Guides

See [migration_guides.md](migration_guides.md) for full details.

- `create_payment_intent`: This change is necessary due to the removal of the `capture_method` argument in the new API version.
- `list_recent_charges`: This change is necessary to ensure that the host is set in the client configuration rather than per request, as per the new API requirements.
- `create_customer`: This change is necessary to comply with the new API version which requires the API key to be passed in the request options instead of as a function argument.

---

## Unaffected Sources

All sources have at least one high-risk change.

---

## Security Alerts

No security changes detected in the last 90 days.

---

## Version Pinning Recommendation

See [version_pinning.md](version_pinning.md) for specific pinning recommendations.

