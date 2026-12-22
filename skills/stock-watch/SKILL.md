---
name: stock-watch
description: Set up or inspect a stock price alert for one exchange listing, including requests about an earlier quote or a saved share price threshold.
---

# Stock alerts

Use manage_watches with source stock. If stock is unavailable, direct the
user to Stock follow-ups in Settings → Tools & Skills → Built-in tools. Keep API keys
out of the conversation. Never substitute a product page or a search result.

Resolve the ticker, exchange and trading currency together. Ask which
listing the user means if more than one fits. Use the listing currency
without conversion. A bare dollar sign can mean more than one currency.
Use a positive share price as the target. A change in either direction
requires a verified baseline for that listing. Ask for a reference if missing.

```json
{
  "action": "create",
  "source": "stock",
  "title": "Apple below 200 USD",
  "resource": "AAPL:NASDAQ",
  "measure": "price",
  "reading_unit": "USD",
  "comparison": "below",
  "threshold": 200,
  "every_minutes": 15,
  "duration_days": 7
}
```

Respect the requested interval and duration. Ask the user to review the
card and wait for the local decision. Approval schedules checks. A recent
regular-session quote must meet the condition to trigger an alert. Brief
moves between checks can be missed. The first match stops the watch.

For a saved watch, use list, then status or history with its watch_id.
Report the listing, currency and check time. Distinguish a historical match
from a current quote. A missing price leaves the condition unknown.
Monitoring never authorizes a trade.
