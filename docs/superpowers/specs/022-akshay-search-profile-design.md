# Akshay Search Profile: Design

> Retargets the fork from a Germany-first search to Akshay's search: Platform, DevOps, SRE and MLOps-platform roles, searched by country priority Netherlands, Germany, then Ireland, with German-language roles dropped and the best few leads written to his existing Notion "Applications" database as Stage = Lead.
> Core rule: the app proposes, Akshay applies. Nothing is submitted, and Notion only ever gains Lead rows; existing rows are never edited.
> Builds on spec 018 (market packs), spec 019 (scheduler) and spec 021 (Notion application log). Replaces the cloud scheduled task "Daily job scan → Notion leads" once it has run in parallel for a week.

## Decisions

| Topic | Decision |
|---|---|
| The gap | Only `DE` is a ready market; NL and IE are "soon". The one searched source is the German federal board, whose ads are overwhelmingly in German. The Notion writer creates its own database with its own columns, not Akshay's. The bootstrap filters and the Notion watchlist id in `config.yaml` belong to the upstream author. |
| Where it runs | Locally on Akshay's Linux machine (pop-os), `career-copilot ui` left open and signed in. A slot missed while the machine is off runs at the next sign-in (spec 019 behaviour, unchanged). A headless host is a later step and needs no design change here: `career-copilot run` already works without the UI. |
| Models | Local only, Ollama, on an RTX 3060 laptop GPU with about 6 GB VRAM. `triage` and `assistant` on `qwen3:4b-instruct`; `match` on `qwen2.5:7b-instruct` (about 4.7 GB). 14B and 30B-A3B do not fit, and `qwen3:8b` thinks by default with no instruct tag, so its think block would eat the 1024-token budget. Profile `deploy/profiles/nvidia-6gb-ollama.yaml`, pinned by `models.profile`. Ollama runs with `OLLAMA_CONTEXT_LENGTH=8192` so the CV plus the ad is not truncated. Expect weaker match judgement than a hosted model; calibrate by hand in the first week. The spec 019 rule "a billed role never runs unattended" stays. |
| Markets | NL and IE become ready packs, alongside DE. Each gets country words and its main tech cities. Neither has a national searched source: no free, documented national board is verified for them, and spec 018 forbids naming one until it is. Their jobs come from ATS boards only. Sweden and Denmark were considered and dropped. |
| Germany's national board | `jobsuche.enabled: false`. Its results are mostly German-language ads that the language rule below would drop, so it costs requests for nothing. Germany is covered through ATS boards. |
| Country priority | A per-market penalty subtracted from the match score to give the lead's Fit: NL 0, DE 5, IE 8, remote-open-to-NL 3. Held in `config.yaml` (`market_priority:`), so the order can be tuned without code. These numbers are a starting guess, to be adjusted after the first week of real runs. |
| German | The profile states German A1. The existing CEFR rule then rejects any demand above A1 (a bare "German required" reads as B2). New: a posting written in German (at least 12% of its words are German-only function words, judged on 60+ words) is rejected for anyone below B1, in every market. At B1 or with no German level stated the new rule is off, so upstream behaviour is unchanged. |
| Dutch | Never rejected. A posting that asks for Dutch is kept, tagged `Dutch required`, and its Fit drops by 15. |
| Role gate | `title_terms`: platform engineer, devops engineer, site reliability engineer, sre, mlops, ml platform, machine learning platform, ai platform, ai infrastructure, cloud engineer, cloud infrastructure, infrastructure engineer, kubernetes engineer. Data, backend and data-science titles move to `excluded_role_terms`. |
| Seniority | `seniority_bands: [mid, senior]`. Staff, Lead, Principal and titles asking 6+ years are rejected; plain Senior is kept and left to the match model, which is told that experience-level rejections have happened twice for Senior-pitched SRE roles. |
| Targets | `companies.csv` (name, optional careers URL as a hint), synced with `career-copilot sources sync`: the employers already in the Notion tracker plus a list of NL, DE and IE companies. The existing deterministic probe resolves each to its ATS board, no LLM; a name it cannot place is fixed with `sources set-board`. Upstream's German `targets:` and Notion watchlist id are removed. The paid discovery agent (Tavily) stays off. |
| Lead sink | A new adapter writes to the existing data source `collection://2ade2b9c-3f3c-4d8d-bcf4-b1824cebe747` with exactly its columns: Company (title), Position (closest existing option), Stage = Lead, Fit, Posting URL, and a page body (exact title, location and remote policy, source, posting date, why it fits, gaps that will hurt, language note, seniority asked). It never creates a database or a column and never edits a row. |
| How many | After each run, at most 5 leads with Fit at least 60, best Fit first. Zero is a valid result; the run summary then names the closest near-miss and why it missed. |
| Dedupe | Before writing, read every row's Company, Position, Posting URL and Stage. Skip a lead when the URL matches (query string ignored), or the same company already has a row with the same Position, or a row with no Position, in any stage. Company names match on letters and digits with legal and .com suffixes dropped, and on the first word, because tracker rows carry notes ("Funda SRE (2nd Application)"). A match only ever skips a lead. Also skip a fixed list: Allseas (Platform Engineer), LINKIT (AI Platform Engineer), TomTom, Mistral AI, Booking.com. |
| Posting URL | Always the ATS posting URL the job was fetched from. ATS boards are the employer's own pages, so the aggregator problem of the cloud task does not arise. |
| Agency roles | Not a case here: ATS boards belong to employers. |
| Schedule | One weekday slot at 16:00 local, so leads are in Notion before 17:00. On demand: Run now in the UI or `career-copilot run`; `career-copilot leads [--dry-run]` writes the last run's leads without a new run. |
| Markets in force | Saved per account and never applied silently (spec 018): after first sign-in, confirm NL, DE and IE on `/preferences`. Until then the account searches as DE only. |
| Tests | The upstream golden filter corpus and the API tests were recorded against the Berlin config; they now read a frozen copy, `tests/fixtures/config.golden.yaml`, via `CAREER_COPILOT_CONFIG`, which `Config.load()` also honours when given no path. |
| Secrets | `NOTION_API_KEY` in `.env` as today. The internal integration needs read and insert capability and must be connected to the Applications database in Notion. |
| Cut-over | The cloud task keeps running alongside for five weekdays. If the local runs find at least the same genuine leads, the cloud task is paused (not deleted). LinkedIn-only roles will be lost at that point; that trade is accepted. |

## Shapes

```python
# domain/markets.py: NL and IE become ready. Pure, no I/O.
"NL": Market("NL", "Netherlands", "dutch", ("netherlands", "the netherlands", "nederland"),
             ("amsterdam", "rotterdam", "utrecht", "the hague", "den haag", "eindhoven",
              "delft", "leiden", "haarlem", "amstelveen", "hilversum", "de meern"),
             sources=(), radius_km=40, ready=True)
"IE": ...("dublin", "cork", "galway", "limerick")
```

```python
# domain/lead_fit.py: pure.
def lead_fit(match_score: int, market: str | None, remote: bool,
             dutch_required: bool, priority: Mapping[str, int]) -> int: ...
def is_written_in_german(text: str) -> bool: ...

# domain/lead_dedupe.py: pure.
def is_duplicate(lead: Lead, rows: Sequence[TrackerRow], skip: Sequence[SkipRule]) -> bool: ...
def closest_position(title: str, options: Sequence[str]) -> str: ...
```

```python
# ports.py
class LeadSink(Protocol):
    def existing(self) -> Sequence[TrackerRow]: ...
    def add(self, lead: Lead) -> str: ...          # returns the new page URL; raises with a user-facing message

# adapters/notion_leads.py implements LeadSink over the Notion API.
# usecases/leads.py: push_leads(run) -> LeadReport  (called after the digest, like notify_after_run)
```

```yaml
# config.yaml additions
market_priority: {NL: 0, DE: 5, IE: 8, REMOTE: 3}
leads:
  enabled: true
  data_source_id: 2ade2b9c-3f3c-4d8d-bcf4-b1824cebe747
  min_fit: 60
  max_per_run: 5
  dutch_required_penalty: 15
  skip:
    - {company: Allseas, position: Platform Engineer}
    - {company: LINKIT, position: AI Platform Engineer}
    - {company: TomTom}
    - {company: Mistral AI}
    - {company: Booking.com}
jobsuche:
  enabled: false
```

## Flow

1. A scheduled or manual run discovers from the ATS targets, then hard-filters: German dropped, role gate, seniority, location against the three markets plus remote.
2. Triage, then match, on local models, as today.
3. `push_leads` takes this run's new matches, computes Fit, drops those under `min_fit`, reads the tracker, drops duplicates, and writes the top `max_per_run`.
4. The run view and `doctor` show: postings reviewed, leads written (Company, title, city, Fit), or the closest near-miss.
5. A Notion failure never fails the run: the scores are kept, the failure shows in plain words, and the next run tries again (it re-reads the tracker, so nothing is written twice).

## Testing

- Pure: `lead_fit` for each market, remote, the Dutch penalty and clamping to 0..100; `is_written_in_german` on German, Dutch and English ad fixtures (Dutch must not trip it); `is_duplicate` on URL match, company plus similar position, the skip list, and a same-company different-role posting that must pass; `closest_position` against the eight current options.
- Filters: German demanded in an NL job is rejected; Dutch demanded is kept and tagged; existing DE-only filter tests keep passing when DE is the only market.
- Markets: NL and IE enable, `propose` finds NL from "Rotterdam".
- Adapter contract: recorded Notion responses; the adapter sends only the five known properties and never a schema change.
- E2E on `FakeLLM` with a fake `LeadSink`: a run writes at most 5 leads, a rerun writes zero.
- By hand on pop-os: `doctor` green, one manual run, leads compared with that day's cloud-task leads.

## Non-goals

- LinkedIn, Indeed or any email-alert source (decided against; LinkedIn-only roles are knowingly lost after cut-over).
- National boards for NL or IE until one is verified.
- Sweden and Denmark.
- A headless host, container or cron (later, separate change).
- Applying, or editing any existing Notion row.

## Delivery

Three branches, in order, each its own PR when asked:

1. `feat/markets-nl-ie`: the two packs, the German always-reject rule, Dutch tagging, tests.
2. `feat/notion-lead-sink`: `LeadSink` port, Notion adapter, Fit and dedupe, `push_leads`, tests.
3. `chore/akshay-config`: `config.yaml` (markets, priority, leads, filters, Ollama roles, jobsuche off, the upstream Notion watchlist id removed) and the seeded target list.
