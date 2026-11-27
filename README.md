# Local News AI

[Po polsku](README_PL.md)

Local News AI collects RSS and Atom news in Home Assistant. It uses your existing Google Gemini conversation agent to write self-contained Polish headlines and score their importance. The default area covers Podleszany, Mielec, Mielec County, the Podkarpackie region and Poland. World stories with importance at least 3/5 can appear in the ticker.

## Install with HACS

You need Home Assistant **2026.10.4 or later** and a configured HACS instance. HACS installation becomes available once the public repository is published.

1. Go to **HACS → ⋮ → Custom repositories**.
2. Add the public URL of `ha-local-news-ai` with the type **Integration**.
3. Open **Local News AI**, download the release and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration → Local News AI**.

To try the integration before publishing, copy `custom_components/local_news_ai` into the `custom_components` directory in your Home Assistant configuration, restart Home Assistant and follow step 4.

## Configure Gemini and feeds

In the official **Google Gemini** integration, choose an existing conversation agent with **Home Assistant device control disabled**. You can add another conversation agent to your existing Gemini integration if your main assistant controls devices. Choose that agent in Local News AI. It uses the credential and model already configured in Home Assistant. RSS also works while the agent is unavailable, and you can select an agent after setup.

Open **Settings → Devices & services → Local News AI → Configure** to add, edit, enable, disable or remove a feed. Enter a public RSS or Atom URL and a unique source name. Priorities range from 1 to 5, with 5 the highest. These default channels were verified on 26–27 November 2026.

| Source | Feed | Priority |
| --- | --- | --- |
| Hej.Mielec | `https://hej.mielec.pl/pl/rss.xml` | 5 |
| City of Mielec | `https://www.mielec.pl/feed/` | 5 |
| RMF24 | `https://www.rmf24.pl/feed` | 2 |
| TVN24 | `https://tvn24.pl/najnowsze.xml` | 2 |
| RMF24 Świat | `https://www.rmf24.pl/fakty/swiat/feed` | 2 |

You can also add the verified [Rzeczpospolita feed](https://www.rp.pl/rss_main) in the options. Separate places in the area setting with commas and put the closest place first.

## Defaults and data

| Setting | Default |
| --- | --- |
| RSS refresh | At setup and every 60 minutes |
| Gemini batch | Every 180 minutes, on a separate schedule |
| Batch size | 5 candidates, processed sequentially |
| Maximum age for AI | 48 hours |
| Minimum importance | 3/5 |
| History | 30 days |
| Article excerpts | Disabled |

The first scheduled analysis runs after one AI interval. You can kick it off earlier with the manual action if the queue is non-empty and the cooldown has elapsed. Each article sends the original title and the supplied article text or feed description in a fresh conversation, up to 2,500 characters altogether. Optional excerpts read up to 96 KiB of HTML when a feed description is short. Feeds are limited to 512 KiB and 75 items per fetch. Articles need a usable publication date and enough evidence for AI.

The integration saves an attempt before calling Gemini. Invalid responses, timeouts and restarts after an attempt do not send that article again. Fresh queued items can roll over to a later batch. Deduplication fingerprints expire after at most 30 days, including fingerprints kept after clearing visible history. Removing the whole integration deletes its Store data.

## Entities

| Entity | Meaning |
| --- | --- |
| `sensor.local_news_important_count` | Published articles in retained history |
| `sensor.local_news_latest` | Latest published headline and up to 15 ranked items in `articles` |
| `sensor.local_news_critical_count` | Published articles scored 5 |
| `sensor.local_news_last_update` | Most recent successful RSS refresh, item count, up to five original headlines in `rss_items` and feed errors |
| `sensor.local_news_ai_last_analysis` | Last AI batch start, pending count and analysis error |
| `binary_sensor.local_news_critical` | At least one retained article scored 5 |

Copy [dashboard_example.yaml](dashboard_example.yaml) into the raw YAML editor of a new dashboard or add its two cards to an existing view. It uses built-in Entities and Markdown cards. Update any entity IDs that Home Assistant assigned differently.

In Kiosk Satellite with **Zdjęcia, pogoda i wiadomości 1.3.0**, enter `Local News AI` as the ticker source. It reads the `headlines` attribute of `sensor.local_news_important_count`. Set **Number of headlines in the ticker** under general options (1–15, default 10). The ticker fills the available slots with recent analyzed items below the configured threshold, including regional and national stories. It can then use older headlines from history with their dates displayed. The ticker may be shorter when too few usable results have been analyzed. Default geographical weights are 70 for local and regional stories, 20 for Poland, and 10 for the world. A weight of 0 excludes that group. Each feed can also have a maximum number of ticker slots (0 for no cap). Advertisements and duplicate headlines are filtered. Filling the ticker uses stored results. New analyses use the new headline format.

Add **RMF24 Świat** (`https://www.rmf24.pl/fakty/swiat/feed`) in feed options if it is missing. When the world weight is positive, batches with at least two candidates reserve a slot for an available article from a world feed.

## Actions and notifications

Press **Analyze now** (`button.local_news_analyze_now`) to run one batch immediately. It still respects the batch size and skips articles already sent to Gemini.

- `local_news_ai.refresh` fetches the enabled feeds immediately.
- `local_news_ai.analyze` starts a batch subject to the configured interval and size limit.
- `local_news_ai.list_articles` returns every retained RSS article, including pending and filtered items, in Developer Tools → Actions.
- `local_news_ai.mark_read` takes an `article_id` from the `id` field in the latest sensor’s articles.
- `local_news_ai.clear_history` is an administrator action that removes the visible history and retains short-lived deduplication fingerprints for processed items.

Copy [automation_example.yaml](automation_example.yaml) into an automation’s YAML editor and change `notify.mobile_app_replace_me` to your own notification action. Each newly published importance-5 article triggers the example once. To notify for importance 4, create a separate automation with `importance: 4`. Loading stored history after a restart does not replay publication events.

## Troubleshooting and limits

- **No published stories**. Check the RSS item count, publication age, importance threshold and `pending_count`. You can run `refresh` followed by `analyze` from Developer Tools.
- **Agent issues**. Check the AI timestamp sensor’s `analysis_error`. `agent_unavailable` means Home Assistant has no available selected entity. `disable_device_control_for_agent` means the agent has Home Assistant control enabled. `gemini_refused_or_rate_limited` stops the current batch and leaves untouched items queued.
- **Feed issues**. Check the RSS timestamp sensor’s `rss_errors`. Some publishers block automatic requests or return HTML from an RSS URL. Other feeds continue updating.
- **Storage issues**. If history cannot be loaded, restore it from a backup and reload the integration to resume AI. RSS can still fetch. A failed write reports `history_write_failed` and prevents dispatch until an attempt can be committed.
- **Deduplication**. It checks feed-scoped GUIDs, normalized URLs and close titles published within 36 hours. The same story can still appear twice if publishers use very different headlines.
- **Output quality**. Gemini’s summaries and classifications depend on the supplied evidence. Each published article retains its original title and link. One integration instance supports up to 20 feeds from public HTTP(S) addresses.
- **Data sent to Gemini**. The official agent receives the configured area, public headline and short source text.

## Publish v1.3.0

1. Create a public GitHub repository named `ha-local-news-ai`. Add a short description and the topics `home-assistant`, `hacs` and `rss`.
2. In [manifest.json](custom_components/local_news_ai/manifest.json), replace `OWNER` in the documentation and issue URLs with your GitHub account or organization. Add the maintainer’s real GitHub handle to `codeowners`. Fill in the copyright holder in [LICENSE](LICENSE).
3. Upload the **contents** of the `ha-local-news-ai` folder to the repository root, including `.github`. The manifest version is already `1.3.0`.
4. In **Releases → Draft a new release**, create and publish the tag `v1.3.0`. Use [CHANGELOG.md](CHANGELOG.md) for the release notes. HACS downloads the integration files from the release, so a separate release ZIP is unnecessary.
5. Add the public repository in HACS as an **Integration** and perform a test installation.

The GitHub Actions workflow runs tests on Linux. To run them yourself on Linux with Python 3.14, use `python -m pip install -r requirements_test.txt` and then `python -m pytest`. Gemini’s response is mocked in the test suite.

References for [Google Gemini](https://www.home-assistant.io/integrations/google_generative_ai_conversation/), [conversation.process](https://www.home-assistant.io/actions/conversation.process/), [HACS custom repositories](https://www.hacs.xyz/docs/faq/custom_repositories/) and [HACS publishing requirements](https://www.hacs.xyz/docs/publish/integration/).
