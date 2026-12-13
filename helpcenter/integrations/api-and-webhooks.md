---
title: API and webhooks
category: Integrations
---
# API and webhooks

## API access
The Packwise REST API is available on the Growth and Scale plans. Create API keys in
Settings > Developers.

## Rate limits
The API allows 120 requests per minute on Growth and 600 requests per minute on Scale. Requests
over the limit receive HTTP 429 with a Retry-After header.

## Webhooks
Webhooks notify your server about order.created, shipment.created and shipment.delivered
events. Add webhook endpoints in Settings > Developers > Webhooks.

## Webhook retries
If your endpoint does not return a 2xx response, Packwise retries the webhook up to 8 times
with exponential backoff over 24 hours.
