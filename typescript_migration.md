# TypeScript Migration Guide

Equivalent TypeScript (Stripe Node.js SDK) migrations.

## `create_payment_intent`

*Ensure to replace 'your_api_key' with your actual Stripe API key. The function returns an object containing the payment intent ID and client secret.*

```typescript
import Stripe from 'stripe';

const stripe = new Stripe('your_api_key', { apiVersion: '2020-08-27' });

async function createPaymentIntent(amountCents: number, currency: string, customerId: string): Promise<{ id: string; clientSecret: string }> {
    const intent = await stripe.paymentIntents.create({
        amount: amountCents,
        currency: currency,
        customer: customerId,
        payment_method_types: ['card']
    });
    return { id: intent.id, clientSecret: intent.client_secret };
}
```

---

## `list_recent_charges`

*This function retrieves a list of recent charges for a customer and maps the results to a simpler format. Remember to handle potential errors in production code.*

```typescript
import Stripe from 'stripe';

const stripe = new Stripe('your_api_key', { apiVersion: '2020-08-27' });

async function listRecentCharges(customerId: string, limit: number = 10): Promise<Array<{ id: string; amount: number; status: string }>> {
    const charges = await stripe.charges.list({
        customer: customerId,
        limit: limit
    });
    return charges.data.map(c => ({ id: c.id, amount: c.amount, status: c.status }));
}
```

---

## `create_customer`

*The function creates a new customer and accepts optional metadata. Ensure to handle errors appropriately in a real application.*

```typescript
import Stripe from 'stripe';

const stripe = new Stripe('your_api_key', { apiVersion: '2020-08-27' });

async function createCustomer(email: string, name: string, metadata?: Record<string, any>): Promise<Stripe.Customer> {
    return await stripe.customers.create({
        email: email,
        name: name,
        metadata: metadata || {}
    });
}
```

---

