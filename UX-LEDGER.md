# Portal UX findings

[Impeccable references](https://github.com/pbakaus/impeccable/tree/main/.omp/skills/impeccable/reference). Nine parallel read-only reviews, four observations each. References below use each review’s original order: A Audit, C Critique, H Harden, L Clarify, D Distill, M Adapt, E Extract, O Optimize, P Polish. Rows consolidate overlapping findings. Priority reflects user impact after evaluation, not the number of reports.

| Ref | Priority | Evidence and decision |
| --- | --- | --- |
| A1 | High | `teams/register.html`: long invalid forms lack a way back to errors. Focus a linked summary; retain field-level errors. |
| A2 C2 H2 D2 M2 P1 | High | `documents/views.py`, `competitions/views.py`: redirects discard context. Keep errors, focus and non-file answers with the correct row; reselect the file. Reveal AI details only for Yes with JS. Keep successful POST redirects and identify the saved item. |
| A3 | High | `core`, `documents`, `competitions` admin links use a fixed dark red. Use theme-aware portal links. |
| A4 | Medium | Public anchors override native semantics. Style navigation as links with a button class, not a button role. |
| C1 | High | Registration loses the region at login. Offer login first and preserve the original registration path for all login links. |
| C3 L3 | Medium | Competition list links to denied details for viewers and to Team Info for staff. Respect existing permissions and return to the correct record. |
| C4 P4 H4 O3 | Medium | `core/views.py`, `events/`: past archive is unbounded and detail loses filters. Page past results deterministically, omit unused bodies, preserve filter and page context. |
| H1 | Medium | CSV confirmation URL-encoding can exceed the request cap. Use multipart confirmation to avoid percent expansion without persisting a second server-side copy of personal data. |
| H3 | Medium | Registration renders one coach even when more are required without JS. Supply enough server-rendered rows, preserving entered data. |
| L1 | High | Document notice omits viewers and private links and promises deletion timing. Describe actual access; refer retention to policy. |
| L2 | Medium | Public registration links check the season but not regional windows. Share actual availability across entry points. |
| L4 | Medium | Reinviting a declined coach restores the pending entry. Distinguish this from resending a pending invitation in both rosters. |
| D1 | Medium | Document link recipients include people without slots. Derive eligible students from applicable slots. |
| D3 | Medium | CSV preview is buried under setup. Lead with results, confirmation and invitation consequences; keep file replacement available. |
| D4 | Low | Team Info duplicates payment and document actions. Use checklist jumps and keep actions in the relevant section. |
| M1 | Medium | Admin review outcomes scroll away from team IDs. Keep each result with its identifier on narrow screens. |
| M3 P3 | Medium | Login autofocus buries staff access and unavailable methods are advertised. Match backend capabilities, separate emergency access, give mobile users an early jump. |
| M4 | Low | Admin directory links have 32px hit areas. Increase on coarse pointers. |
| E1 | Medium | Dashboard upload count drops on rejection. Count files present separately from review completion. |
| E2 | Low | Upload controls duplicate label, file, error and action semantics. Share the common markup, not the workflow. |
| E3 | Low | CSV warnings lack a text label. Share labeled warnings across admin reviews. |
| E4 | Low | Event category, live and region metadata are repeated. Share the metadata and neutral status marker. |
| O1 | Medium | Summary pages load all versions per competition. Bulk-resolve eligibility and count slots/current uploads without fetching history. |
| O2 | Medium | Region schedule rows reload defaults and event dates. Share defaults per request and prefetch dates for the listing. |
| O4 | Low | Shared assets lack immutable caching. Use WhiteNoise compressed manifest storage, collect in the container build, and keep tests runnable without a manifest. Configured logos must be included at collection time. |
| P2 | Medium | Editing or removing a duplicate registration email leaves stale errors on peers. Reconcile affected local errors without removing independent server feedback. |

## Disposition and evidence

Implemented all 26 entries. For M2, successful uploads keep the existing redirect and identify the saved item and file in feedback; failed uploads focus the affected row. No change to authorization or document retention.

- Scoped Django tests: 222 passed, one PostgreSQL-only concurrency case skipped under SQLite. Includes regional windows, role boundaries, competition counts with replacement history and overlapping memberships, invalid forms, upload retries and filtered archives.
- Collected static assets and compiled the HTML templates. WebKit checked 26 rendered states at 360 and 1280 CSS pixels: no page-width overflow or broken in-page links in public main content. Checked focus on the error summary, its first field link, and upload errors; duplicate correction by edit and removal; staff sign-in jump; CSV replacement by keyboard; and past-event page and region preservation.
- With scripts blocked, both required coach rows and their submitted values were present on retry, and disclosure text fields remained available. With scripts enabled, choosing No and then Yes preserved the disclosure during correction.
- Region admin Edit link measured 6.47:1 in light mode and 9.04:1 in dark mode. A two-season schedule list fetched calendar dates in one query. Competition summary counts used one query for an already-loaded team.
- A 2,040,402-byte multibyte event CSV previewed and imported all 17 records using multipart confirmation in a rolled-back transaction. Checked mixed and invalid team previews, invitation settings and event warnings.
- Limits: no live SSO, production data, physical devices or screen reader testing. Pyflakes flagged existing unused imports in `documents/tests.py`, `teams/forms.py` and `teams/views.py`.
