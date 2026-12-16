---
name: rental-watch
description: Set up a recurring search for new residential rentals with prices and links, or check or manage an existing rental search.
---

# Rental digest

Use manage_automations in a personal conversation. If unavailable, explain that
scheduled skills, web search, web fetch and Assistant cards must be enabled
with a compatible roomkit-tools build. Do not promise to monitor anything.

Ask briefly in the user's language for the missing location, total monthly
budget including charges, and required features. Clarify currency, which
utilities count and the local delivery time. Treat a city followed by its
province as one area. Keep local room notation. Do not invent a pet species
or require a move-in date. Explain any unsupported requirements before
offering a narrower search.

For create, supply title, skill rental-watch, schedule and criteria.
Use a daily cron with the area's IANA time zone, including weekends.
Use the city, region, ISO currency, maximum monthly total, minimum local
room count, required pet and furnishing policies and the named utilities.
The ceiling always includes mandatory fees. Use a short public search query
in the local language. Never put names, contact details or personal
circumstances into the query.

Submit once for local review. Wait for the decision. Approval starts a silent
initial inventory. While the app is open, new verified matches appear together
in Activity → Events with links and monthly totals. Empty checks stay silent.
Coverage depends on public pages. Never contact a landlord.

For a saved task, find its ID with list. Use history to read verified matches
and distinguish a failed check from an empty result. Use run_now, pause,
resume, update or remove for changes. Each requires a new local decision.
