# Changelog

## 1.3.0

- Add configurable regional, national and international ticker weights and per-feed limits.
- Filter advertisements and near-duplicate headlines.
- Add a manual Analyze now button that can start one batch immediately.

## 1.2.0

- Fill the Kiosk Satellite ticker to a configurable target of 1–15 headlines using stored analyses, with dates on older items.

## 1.1.0

- Generate self-contained news headlines and expose them for Kiosk Satellite.
- Prefer article content supplied by RSS or Atom when available.

## 1.0.2

- Added an action to return all retained RSS articles without calling Gemini.

## 1.0.1

- Allow Gemini agents with no prior conversation activity to run their first analysis.

## 1.0.0

- Added configurable RSS and Atom feeds with local prioritization and article deduplication.
- Added rate-limited Polish summaries through the configured Google Gemini conversation agent.
- Added restart-safe history, six entities, four actions and a publication event.
- Added built-in dashboard and notification examples, Polish and English documentation, and tests.
