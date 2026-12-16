# Daily search scenarios

The tests load [job-watch](../../skills/job-watch/SKILL.md) and
[rental-watch](../../skills/rental-watch/SKILL.md) through the Assistant
skill registry. They approve searches locally, run the scheduler against
fictional listings and check the Activity inbox. Settings and SQLite data stay isolated.
No real search, system notification or persistent task leaves the test.
For real setup see the [feature guide](../../docs/features.md#try-a-daily-job-or-rental-digest).

## Remote jobs

With both skills enabled, request new remote Data Engineer jobs open to
applicants in Portugal. Require Python, let the assistant choose the sites and
choose 08:00 in Tokyo for delivery. Confirm that the approved sites are visible.
An empty first scan sends no alert. A new opening triggers one alert even if the page
appears twice. An opening restricted to Japan must be excluded. The same
result stays available through the assistant's search history.

## Rental conversation to try

1. **User** — « Demande-moi la zone, le budget charges comprises et mes critères.
   Chaque matin, envoie-moi les liens et les prix des nouvelles annonces
   de location qui correspondent. Envoie-moi un message uniquement s’il y a
   un résultat. »
2. **Assistant** — Ask for the missing requirements. No proposal yet.
3. **User** — « levis, quebec, budget 2800 dollars, 5 et demi plus, animaux,
   non meublé »
4. **Assistant** — Clarify the local time, currency and charges. Keep Lévis as
   the search area. Treat the pet and furnishing requirements as mandatory.
5. **User** — « Tous les matins à 8 h, heure de Lévis. En dollars canadiens,
   chauffage, électricité, eau chaude et tous les frais obligatoires compris.
   Les animaux doivent être acceptés. Pour la taille, je veux au moins 5,5 pièces.
   Choisis les mots-clés. »
6. **Assistant** — Submit one pending proposal, daily including weekends.
   Only local approval can activate it.

The fifth line supplies test assumptions. The test treats "animaux" as
requiring an explicit pet-friendly policy, without assuming a species.
The host adds rent and extra charges using integer CAD amounts. CAD 2,800
qualifies, CAD 2,801 and unknown costs do not. The first check saves listing 100
in history without a desktop alert. The chat delivery test in
[test_search_reply.py](../test_search_reply.py) verifies that a single approval
returns the first job link without another user turn.
Each subsequent check uses an approved `run_now` so the test finishes in seconds.
The test restarts the scheduler after day one. The SQLite inventory
deduplicates links independently of the last 32 check reports.

| Morning | Fixture | Expected inbox |
| --- | --- | --- |
| 1 | Existing listing, repeats, two new matches and eight exclusions | One message with links to 101 at CAD 2,650 and 102 at CAD 2,800 |
| 2 | Price edit, repeat and exclusions | Silent |
| 3 | Empty result | Silent, successful check |
| 4 | Source unavailable | Silent, failed check in history |
| 5 | Old listing and a new listing shown twice | One message with a link to 103 at CAD 2,500 |

## Replay

Run from the Assistant checkout with its development environment and a sibling
`roomkit-tools` checkout containing `AutomationTool`. The default run uses
a scripted proposal and fictional listing data. It needs no model or API keys.

```sh
QT_QPA_PLATFORM=offscreen uv run --no-sync --with ../roomkit-tools \
  python -m pytest -q -s tests/scenarios
```

To also check the French exchange and the model's interpretation of the
criteria, use a local OpenAI-compatible server supporting tool calls and
nested object parameters. Set its loopback port and served model name before the same
command. The model proposes the schedules and reads two fictional job pages.
Set just one pair of model variables to exercise one scenario with the model.

```sh
ROOMKIT_JOB_PORT=8080 ROOMKIT_JOB_MODEL=trial \
  ROOMKIT_RENTAL_PORT=8080 ROOMKIT_RENTAL_MODEL=trial QT_QPA_PLATFORM=offscreen \
  uv run --no-sync --with ../roomkit-tools \
  python -m pytest -q -s tests/scenarios
```
