# Migration Guides
Generated: 2026-04-30T09:54:14.985926+00:00

## `create_payment_intent`

**Why:** This change is necessary due to the removal of the `capture_method` argument in the new API version.

### Before

```python
def create_payment_intent(amount_cents, currency, customer_id):
    intent = stripe.PaymentIntent.create(
        amount=amount_cents,
        currency=currency,
        customer=customer_id,
        payment_method_types=["card"],
        capture_method="automatic"
    )
    return intent.id, intent.client_secret
```

### After

```python
def create_payment_intent(amount_cents, currency, customer_id):
    intent = stripe.PaymentIntent.create(
        amount=amount_cents,
        currency=currency,
        customer=customer_id,
        payment_method_types=["card"]
    )
    return intent.id, intent.client_secret
```

**Related entries:** stripe_node-014

---

## `list_recent_charges`

**Why:** This change is necessary to ensure that the host is set in the client configuration rather than per request, as per the new API requirements.

### Before

```python
def list_recent_charges(customer_id, limit=10):
    charges = stripe.Charge.list(customer=customer_id, limit=limit)
    return [{"id": c.id, "amount": c.amount, "status": c.status} for c in charges.data]
```

### After

```python
def list_recent_charges(customer_id, limit=10):
    charges = stripe.Charge.list(customer=customer_id, limit=limit)
    return [{"id": c.id, "amount": c.amount, "status": c.status} for c in charges.data]
```

**Related entries:** stripe_node-015

---

## `create_customer`

**Why:** This change is necessary to comply with the new API version which requires the API key to be passed in the request options instead of as a function argument.

### Before

```python
def create_customer(email, name, metadata=None):
    return stripe.Customer.create(email=email, name=name, metadata=metadata or {})
```

### After

```python
def create_customer(email, name, metadata=None):
    return stripe.Customer.create(email=email, name=name, metadata=metadata or {}, api_key=stripe.api_key)
```

**Related entries:** stripe_node-020, stripe_node-014

---

