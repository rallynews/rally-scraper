# Bright Spots — weekly draft, edit, send

Bright Spots goes out once a week, on **Monday at 11:00 Berlin time**. (Until
December 2026 it went out on Saturdays. Issues not yet sent then moved to the
following Monday by themselves.)

| When (Berlin time) | What | Started by |
| --- | --- | --- |
| Friday 08:00 | `newsletter.py` (`mode=draft`) builds the AI version from the past 7 days of stories and stores it on rally.news. It appears in **Studio ▸ Promotion ▸ Bright Spots**. | cron-job.org — **new job** (step 4) |
| Friday, until Monday 00:00 | Editors change the copy and **Submit**. Each submit starts `mode=check`: a spelling and grammar check (Mistral first, then the scraper's other models). | Studio |
| Monday 11:00 | `mode=send`. If an edited version was submitted in time, the checked version goes out **without** the AI notice. Otherwise the AI version goes out **with** it. | cron-job.org — **your existing send job, moved** (step 5) |

Some safety nets:

- A send can never go out twice for the same day.
- If the Friday job didn't run, the Monday job builds the AI version itself.
- If the check never ran, it runs during the send.
- If every AI model fails, the edits go out exactly as written.

Edits are refused after 00:00 Monday. The rally.news API enforces this, not the browser.

### Drafting further ahead (the calendar)

Studio ▸ Promotion ▸ Bright Spots shows a month of Mondays, each marked
*Nothing yet*, *AI draft*, *Edited draft*, *Edited · submitted*, *Drafting…* or
*Sent*. Pick a future Monday to draft it now:

- **Evergreen stories**: the past 30 days, only stories that won't have dated.
- **A theme**: the past 30 days, only stories that fit the theme the editor types.
- **This week's stories**: the coming Monday only.

Stories used in issues within five weeks either side are left out. Send times
never change: every issue still goes out on its own Monday at 11:00.

Studio starts the draft itself (`mode=draft`, `requests_only=true`) with the
same `RALLY_GITHUB_DISPATCH_TOKEN` as the spelling check. If that dispatch
fails, the request waits and the Friday job drafts it. A Monday drafted from
Studio is never replaced by Friday's automatic draft.

**No new cron-job.org jobs are needed for this.** The two jobs below (Friday
draft, Monday send) are still the only ones.

### Signs of Progress

Each draft also picks three small line charts that sit above the featured
story. `progress.py` fetches them from public sources (World Bank, Our World in
Data, Eurostat, and city open-data portals for Chicago and New York) and keeps
only charts that pass every check:

- a fixed window per metric (since 2000, the last 10 years, or the last 36 months);
- a real improvement and a trend line pointing the same way;
- recent data;
- no newer figure that undoes it;
- agreement with a second source where one exists.

At least one chart is worldwide, the three are different kinds, and no chart
(a metric in a place) is repeated within four weeks. The line under each chart
is a template filled from the data. Before the send, the charts are checked
again against the sources; one that no longer passes is swapped for an
alternate.

The charts are PNG images stored on rally.news (`api/brightspots.php?action=chart`),
because most email clients drop SVG. Each has alt text describing the trend.

All three modes run the one workflow, `.github/workflows/newsletter.yml`, with a
`mode` input. A dispatch with **no** inputs is a send, as before.

---

## 1. A shared key between the workflow and rally.news

Generate one random value, e.g. `openssl rand -hex 32`, and put it in two places:

- **rally-scraper** ▸ Settings ▸ Secrets and variables ▸ Actions ▸ New repository
  secret: `BRIGHTSPOTS_API_KEY`
- **rally.news** `api/config.php` on the server:
  `define('BRIGHTSPOTS_API_KEY', '…same value…');`

This key can read and write Bright Spots issues and nothing else.

## 2. Let Studio start the spelling check

When an editor submits, Studio starts the `check` run with the
`RALLY_GITHUB_DISPATCH_TOKEN` that is already in `rally_admin_credentials.php`.
That fine-grained token must also cover this repository:

- github.com ▸ Settings ▸ Developer settings ▸ Fine-grained tokens ▸ (that token)
  ▸ **Repository access** ▸ add `rallynews/rally-scraper`
- **Repository permissions:** `Actions` → **Read and write**

If you skip this, nothing breaks. Studio says the check "will run just before the
send", and the Monday job runs it then. The only loss is that you don't see the
checked version in Studio's preview beforehand.

## 3. Who can edit

Studio ▸ Admin ▸ Access: tick **Edit and approve Bright Spots**
(`manage_brightspots`) for each person who should edit and submit. Anyone with
Studio access can read the draft. That permission also lets them add a newsletter to
Friends of The Bright Spots from the page. Changing or removing one still needs
"Manage newsletter swaps".

---

## 4. New cron-job.org job: Friday draft

cron-job.org ▸ **Create cronjob**:

**Title**

```
Rally — Bright Spots draft (Friday)
```

**URL**

```
https://api.github.com/repos/rallynews/rally-scraper/actions/workflows/newsletter.yml/dispatches
```

**Schedule** — custom. cron-job.org handles CET/CEST itself when the timezone is set:

| Field | Value |
| --- | --- |
| Timezone | `Europe/Berlin` |
| Days of week | Friday |
| Days of month | every |
| Months | every |
| Hours | 8 |
| Minutes | 0 |

**Request** (under *Advanced*)

| Setting | Value |
| --- | --- |
| Request method | `POST` |
| Treat redirects as success | off |
| Request timeout | 30s |

**Headers**

```
Accept: application/vnd.github+json
Authorization: Bearer <a token with Actions: read and write on rallynews/rally-scraper>
X-GitHub-Api-Version: 2022-11-28
Content-Type: application/json
```

Use the same token as your existing Bright Spots send job. It already has to start
this workflow.

**Body**

```json
{"ref":"main","inputs":{"mode":"draft"}}
```

**Expected response:** `204 No Content`. Leave the success condition on the
default 2xx range: a 200-only check would report every successful run as a failure.

## 5. Change the existing send job to Monday 11:00

Open your existing cron-job.org job that starts `newsletter.yml` and change:

| Field | Value |
| --- | --- |
| Timezone | `Europe/Berlin` |
| Days of week | Monday |
| Hours | 11 |
| Minutes | 0 |

Set its **Body** to send the mode explicitly:

```json
{"ref":"main","inputs":{"mode":"send"}}
```

(`{"ref":"main"}` with no inputs also sends, so an old body still works.)

Make sure it now runs **only on Monday**, with the timezone set to
`Europe/Berlin` (11:00 UTC is 12:00 in Berlin in winter). Started on any other
day, the send refuses: it sends nothing and the run fails in GitHub Actions.

---

## 6. First week

1. Deploy rally-frontend: `api/brightspots.php`, the Studio page and the new
   permission. Then add the key from step 1 to `config.php`.
2. Merge this repository's change, and add the `BRIGHTSPOTS_API_KEY` secret.
3. **Preview:** Actions ▸ *Send Bright Spots Newsletter* ▸ Run workflow ▸ mode
   `preview`. Download the `newsletter-preview` artifact and open it. Nothing
   is sent or stored. (The preview's charts are embedded in the file.)
4. **Draft by hand once:** same, mode `draft`. The issue appears in Studio ▸
   Promotion ▸ Bright Spots. Running it again before anyone edits replaces the draft.
   Once someone has saved or submitted edits, it's left alone.
5. Then create the Friday job (step 4) and move the send job (step 5).

To see today's passing charts without drafting anything: `python progress.py`.

To re-send after a failed send (Studio shows "The send … failed"), run the
workflow with mode `send` on the same Monday. A send that already went out is
never repeated.
