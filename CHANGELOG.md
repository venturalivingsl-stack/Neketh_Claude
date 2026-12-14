# Changelog

## v10 – step-by-step book builder

### `app/main.py`
- **New background book builder.** `POST /api/book/build` starts the job and returns at once; `GET /api/book/jobs/{id}` reports progress; `POST /api/book/jobs/{id}/stop` stops it. The browser never waits on a long request, so there are no browser timeouts.
- **Eight steps, run one at a time on this PC:**
  1. Data pages (chart, dashas, client record).
  2–6. Chapters 1–5: one writing-service call at a time, 15 seconds apart (`NEKATH_PAUSE_S`). Chapters already written are kept and marked "skipped".
  7. Review: the job stops here for your approval unless "Auto-approve chapters that pass every check" is ticked. A chapter that failed its checks is never auto-approved.
  8. Merge the data pages and chapters 1–5, then run every PDF check.
- **Stopping and resuming.** A quota error (429), timeout or other error stops the job at that step; nothing is retried, and the later steps are left untouched. Pressing Build again continues from there.
- **One job at a time.** Only one book builds at a time (a second start returns 409).
- **Version** is now v10.

### `app/templates/dashboard.html`
- **New "Step-by-step book builder" panel** above the chapter cards, modelled on your screenshot:
  - "PDF පොත බාගත කරන්න" (download) and "පියවර 8 සකසා PDF සාදන්න" (build) buttons, plus Stop;
  - the Auto-approve checkbox;
  - a progress bar ("x / 8" and %);
  - eight step cards, each with its title (chapters show the client's own titles), a status and its time, e.g. "සම්පූර්ණයි ✓ (47ms)".
- **No clashes.** The chapter cards' Write, Write all remaining and Merge buttons are disabled while a build runs.

### Tests
- **`tests/test_builder.py` (new):**
  - a one-click build with auto-approve: 8/8 steps, one call per chapter, chapters in order in the PDF;
  - a stop for review, then a resume with no new calls;
  - a 429 on the third chapter: the job stops after one request, and a resume writes only the missing chapters;
  - only one build runs at a time, and Stop works.


## v9 – quota-safe chapters, per-chapter retry, merge button, backup key

### `app/gemini.py`
- **No automatic retries.** A 429 RESOURCE_EXHAUSTED now stops after the first request, even if retries are enabled; the old client tried up to 5 times. The client's default `max_retries` is now 0, so 5xx, timeout and network errors are not retried either.
- **Quota details on the error.** `GeminiRateLimited` now carries `retry_after` (from RetryInfo or the Retry-After header), `quota` ("daily" or "per-minute", from QuotaFailure) and `limit` (for example 20).

### `app/narrative.py`
- **Retry policy.** A chapter is retried automatically (at most twice) only when a draft arrived but failed the fact checks. Empty, blocked, quota, server and network replies are never retried.
- **Quota error during a fact-check retry.** The chapter stops at once, keeps the last draft, and reports the error.
- **New `quota_message()`.** It says in plain words which quota was used up, how long Gemini asks you to wait, and suggests the backup key.
- **Backup key.** Settings now hold a main key, a backup key and the active key. Keys are read on every request, so a change applies to the next chapter without a restart. The active-key choice made in the dashboard wins over a Windows environment variable. Only the last four characters of each key are ever returned.

### `app/main.py`
- **New `POST /api/book`.** This is the "Merge All Chapters & Generate PDF" action. It returns 409 (with the missing chapters) until all five chapters are approved, then prints the data pages followed by chapters 1–5 in order.
- **Quota responses.** A 429 now goes to the dashboard with `retry_after`, `quota` and a Sinhala message.
- **Keys and model in Settings.** `/api/ai-settings` now accepts `backup_key` and `active_key`.
- **Version label.** The dashboard is served with `Cache-Control: no-store`, so the browser never shows an old copy. It now shows the version (v9) in the header; `GET /api/version` returns it too.

### `app/templates/dashboard.html`
- **Five independent chapter cards.** Each card shows the client's own chapter title and a status: not written, writing, written – awaiting approval, written – failed checks, edited – press Approve, approved, or failed (with the message).
- **Per-card Write/Retry and Approve.** Retrying one card rewrites only that chapter and asks first if it would replace a draft.
- **Write all remaining.** It skips chapters already written and pauses 15 seconds between chapters. On a 429 it stops at once and reports which chapters were completed.
- **Merge All Chapters & Generate PDF button,** below the cards. It is enabled only when all five chapters are approved and none has been edited since its approval.
- **Settings.** A backup key field and a choice of main or backup key. Saving a new backup key switches to it.

### Tests
- **`tests/test_gemini.py`:** the old retry tests were replaced with tests for the new policy: one request on a 429, quota details, no retries by default, and the plain-language message.
- **`tests/test_quota_keys_merge.py` (new):** tests through the whole app, from the API endpoint down to the HTTP layer:
  - a 429 on a chapter makes exactly one request;
  - a backup key is used on the next call with no restart, and also wins over a Windows environment key;
  - the merge endpoint is refused until all five chapters are approved, then prints them in order;
  - Retry rewrites only that one chapter.
