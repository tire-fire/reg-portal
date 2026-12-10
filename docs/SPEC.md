# CIRCUS Competition Portal — Product Spec (Draft v0.1)

**Site:** https://circus.wccomps.org
**Status:** Draft v0.2. Items marked **[DECIDE]** need an answer before build. Items marked **[ADDED]** were not in the original brief but are needed for the brief to work.

## Decisions log
| # | Topic | Decision (2026-11-04) |
|---|---|---|
| D1 | Staff SSO | Authentik today, but any standards-compliant OIDC provider must work. Group membership is read from the token and matched to the user record in the DB. |
| D2 | Mailboxes | Plain IMAP/SMTP, fully configurable per mailbox. |
| D3 | Participants | College students (adults). No parental consent flow. |
| D4 | Roster | Up to 6 members. Editable until the team is approved (Registered), then locked. |
| D5 | Coach | One coach per team, who is the single point of contact. |
| D6 | Pending → Registered | Always a manual staff approval, until automated payments exist. |
| D7 | Organizer scope | Configurable: a role mapping can be global or limited to regions. |
| D8 | Nationals | Top N per region qualify. N is configurable. |
| D9 | Submissions | Portal upload only. Report always; presentation (and other slots) configurable per event. |
| D10 | Grading categories | Configurable per competition. Default categories: **Technical Report** and **Business Report**. |
| D11 | Evidence size | A few hundred MB per package. Uploaded through the portal. |
| D12 | Stack | No existing stack. Proposal in §14. |
| D13 | Rubric | Editable in the web UI, or uploaded as CSV with columns `Type,Description,Points`. |
| D14 | Phase 2 focus (2026-12-09) | The portal is also used for CCDC. CIRCUS competitions, mailboxes and grading move later. |
| D15 | Deadlines | Per region and season: registration opens, registration closes, roster deadline. Region leaders (Organizers scoped to the region) and Administrators set them. |
| D16 | Roster reopen | Region leaders can reopen a team's roster until a date, or lock it early. This overrides deadlines and state locks. |
| D17 | Team rules | Configurable per region and season, with portal defaults. CCDC today: 8 competitors + 4 alternates, at most 2 graduate students, 1 team per school. |
| D18 | Documents | PDFs per person or per team (e.g. resume, media release), configured by admins. Students upload their own through an emailed upload link; captain and coach can upload for anyone. |
| D19 | Resumes | Collected for regional organizers and administrators (resume book ZIP). Not visible to Viewers by default. |
| D20 | File storage | Local disk, outside the web root, served only through permission checks. No S3. |
| D21 | Team ID prefix | "C" stays (read as "competition"). |

---

## 1. Goals and non-goals

**Goals**
- Teams self-register, verify, pay, get competition materials, submit work, and receive feedback in one place.
- Staff can manage teams through a configurable lifecycle, run regional and national competitions, and talk to teams over email with every message tied to a team.
- Volunteer graders score submissions blind against a configurable rubric. Results are computed, ranked, exported, and sent back to teams as PDF feedback.
- A full per-team history: every state change, email, download, submission, and score.

**Non-goals (v1)**
- Real payment processing. It is stubbed behind an interface; v1 shows a Markdown payment page.
- Hosting the competition environment itself (VMs, forensic images). The portal links to it.
- A chat or forum system. Email is the communication channel.

---

## 2. Core concepts [ADDED]

| Concept | What it is |
|---|---|
| **Season** | A competition year (e.g. 2026–2027). Teams, competitions, rubrics, and the email-uniqueness rule are scoped to a season. Without this, "Archived" has nothing to archive *from*. |
| **Region** | Configurable list: Western, Eastern, At-Large, Nationals, … Teams belong to exactly one home region per season. Competitions are tagged with one or more regions. |
| **Team** | A school's entry for a season. Has a public **Team ID**, a state, a region, a roster, a payment status. |
| **Person** | A human with a login. Can be coach, captain, team member, or staff. |
| **Competition** | A regional or national event with documents, a submission window, a rubric, and results. |
| **Submission** | What a team hands in for a competition: the report PDF plus compliance documents (MSA, SOW, invoice — see rubric). |
| **Rubric** | Versioned scoring template attached to a competition. |
| **Mailbox** | A configured send-as / receive-from email account (e.g. `registration@`, `judges@`). |

### Team ID format
`C26-7F3KQ` — season prefix + 5 characters from an unambiguous alphabet (no `0/O/1/I/L`). Short enough to type in an email subject, checksummed so typos don't match the wrong team. Generated on registration and never reused.

---

## 3. Roles and permissions

### 3.1 Staff roles (SSO)
Four tiers, in order. A higher tier has everything a lower tier has unless noted.

| Capability | Viewer | Grader | Organizer | Administrator |
|---|:-:|:-:|:-:|:-:|
| View teams, competitions, results (read-only) | ✓ | | ✓ | ✓ |
| Grading portal: score assigned submissions (blind) | | ✓ | ✓* | ✓* |
| Change team state / region / payment status | | | ✓ | ✓ |
| Create / edit / delete **draft** competitions, upload documents | | | ✓ | ✓ |
| Send email as configured mailboxes, triage inbound mail | | | ✓ | ✓ |
| Assign graders, reconcile scores, release results | | | ✓ | ✓ |
| Configure states, regions, role mapping, mailboxes, rubrics, payment page | | | | ✓ |
| View audit log, export all data, delete/anonymize people | | | | ✓ |

\* Only if they also hold the Grader role. **Grader is deliberately not a superset of Viewer**: a blind grader must not be able to open the admin team list and see school names. **[DECIDE]** Confirm this, or accept that graders who are also viewers aren't blind.

### 3.2 SSO group → role mapping
- Admin-configurable table: `IdP group name → portal role`, with an optional **region scope** (D7). Example: `circus-organizers` → Organizer (all regions); `circus-organizers-west` → Organizer (Western only). A user in several groups gets the union. A region-scoped organizer only sees and acts on teams, competitions, and mail for their regions.
- Mappings can be scoped the same way for Graders and Viewers.
- Roles are re-read from the IdP's group claim on every login. Removing someone from the group removes access at their next login; sessions are capped (e.g. 12h) so it can't linger.
- A user whose groups match nothing gets a "no access" page, not a Viewer role.
- One config-file-only **break-glass admin** account for when SSO is down or mis-mapped.

### 3.3 Team-side roles
| Role | Can |
|---|---|
| **Coach** | Exactly one per team. **Single point of contact** (D5): the default recipient of staff mail and the person staff hold responsible. Everything the captain can do. |
| **Captain** | Edit team profile and roster, see materials, submit, see results, message staff. Must sign the MSA/SOW (rubric line items). |
| **Member** [ADDED] | Up to 6 per team, including the captain (D4). See materials and results. |

**Roster rules (D4)**
- Up to **6 members** (configurable max). Each has name, email, and an optional **presentation role** (Project Manager, Technical Analyst, Forensic Analyst, …; the role list is configurable). The deposition rubric scores members by role.
- The roster can be edited freely while the team is **Pending**. When staff approve it (→ Registered), it **locks**. After that, changes go through an organizer, and every change is logged.
- **[DECIDE]** Do members get their own logins, or only the captain and coach? Recommendation: optional invite. Members who accept can see materials, but only the captain or coach can submit.

---

## 4. Authentication

### 4.1 Staff: SSO (OIDC)
- **Generic OpenID Connect** (D1): authorization code flow + PKCE, configured from the provider's discovery URL (`/.well-known/openid-configuration`). Authentik is the first target. Nothing Authentik-specific in code.
- **Groups**: read from a configurable claim (default `groups`, which Authentik includes through its default `profile` scope mapping). If the claim isn't in the ID token, fall back to the userinfo endpoint.
- **Matching to the DB user**: staff users are keyed on the provider's stable `(issuer, sub)` pair, not email, so changing an email in Authentik doesn't create a duplicate. On first login, a staff user record is created automatically. On every login, name, email, and groups are refreshed, and portal roles are recomputed from the group mapping (§3.2). The groups seen at last login are stored, so admins can see why someone has a role.
- Staff cannot also log in with a local password on the same email. That stops someone registering a local account with an organizer's address.

### 4.2 Teams: local accounts
- Username/email + password. Argon2id hashing, minimum 12 characters, checked against a breached-password list.
- Email verification required before the account counts toward the team.
- Password reset by email link (single-use, 1h expiry). Login rate limiting and lockout.
- Optional TOTP 2FA for team accounts.
- **Username vs email:** recommend login by email only. Usernames add a second identifier to recover and give nothing back here.

---

## 5. Team registration and lifecycle

### 5.1 Registration flow
1. **Captain** fills the form: school name, school address/city/state, home region (preferred; staff can override), captain name + email, coach name + email, password, and optionally the other members (up to 6 total).
   - School name is matched against previously used names to avoid "Lincoln HS" / "Lincoln High School" duplicates.
2. System creates the team in **Pending**, generates the Team ID, and sends:
   - the captain a verification link;
   - the coach an invitation: "You've been listed as coach for team C26-7F3KQ — verify and set a password" (or "this isn't me" to decline).
3. Captain and coach each verify. The team page shows a checklist:
   - ☐ Captain email verified ☐ Coach email verified ☐ Roster complete ☐ Payment received ☐ Rules/consent accepted
4. Once both are verified, organizers are notified that the team is ready for review. A staff member **always** moves it to **Registered** by hand (D6). The checklist is shown for guidance; an unmet item shows a warning but doesn't block approval. That approval also locks the roster. Auto-approval is reconsidered once real payment handling exists.
5. Unverified invitations expire after N days with reminders. The captain can resend or change the coach.

### 5.2 Email uniqueness rule
> An email address may belong to **at most one non-Archived team per season**, in any role.

- Enforced at registration, at invite time, and when someone is added to a roster.
- Archiving a team releases its people, which is what "Archived no longer blocks those emails" means.
- The rule applies to coaches too: one coach, one active team. **[DECIDE]** Confirm this. If a coach ever runs two teams from the same school, the alternative is to exempt coaches and keep the rule for students only.

### 5.3 Configurable state machine
States and transitions are admin-configured data, not code. Defaults:

```
            ┌──────────── (reject / withdraw) ───────────┐
            ▼                                             │
 Pending ──► Registered ──► Playing ──► Archived ◄────────┘
    ▲            │             │
    └── (revert) ┘             └─ (any state) ──► Archived
```

Each **state** has: name, color, description, `blocks_emails` (true for everything except Archived), `is_terminal`, `visible_to_team` label.

Each **transition** has:
- from → to, which roles may perform it;
- **guards** (optional checks): e.g. Pending→Registered requires both emails verified + payment Paid/Waived; can be overridden by an Administrator with a reason;
- **side effects** (optional): send a templated email, notify a mailbox, add to a competition.

The state dropdown on a team shows **only transitions valid from the current state**, which covers "the flow may change on that dropdown". Every transition is logged with who, when, and an optional reason.

State definitions from the brief:
- **Pending**: self-registered, not yet confirmed.
- **Registered**: confirmed for the season.
- **Playing**: ready to play / has played.
- **Archived**: done; people released for future teams.

**[ADDED]** Recommend adding **Withdrawn** (team quit mid-season) and **Rejected** (spam or ineligible), both email-releasing, so Archived keeps meaning "completed".

### 5.4 Regions
- Admin-managed list (name, short code, display order, active flag).
- A team has one home region. Competition eligibility comes from region tags (§7.3).
- Nationals is a region, but teams get there by **advancing**: the **top N per region** (D8), with N configurable per national competition. Teams get an `advanced_to` link instead of having their home region changed. Organizers can still add or remove a team by hand (e.g. a qualifier declines), with a reason that is logged.

---

## 6. Payment (stubbed)

- `PaymentProvider` interface with a single v1 implementation, `ManualMarkdownProvider`.
- Admin edits a **Markdown payment page** per season (optionally per region), with merge fields:
  `{{team_id}}`, `{{school_name}}`, `{{amount}}`, `{{region}}`. For example: "Pay at [this link](https://…) and put **{{team_id}}** in the memo."
- Team has `payment_status`: Unpaid · Invoiced · Paid · Waived · Refunded, plus amount and reference. Organizers set it by hand.
- A later Stripe (or similar) provider would set the same field from a webhook. Nothing else changes.

---

## 7. Competitions

### 7.1 Lifecycle
```
Draft ──► Published ──► Open ──► Closed ──► Grading ──► Results Released ──► Archived
```
- **Draft** is what the brief calls "Pending". Only visible to staff. **Only Drafts can be deleted.** Once teams can see a competition, it can only be archived, because deleting it would orphan submissions and history.
- Type: Regional / National / Practice (configurable).
- Fields: name, season, region tags, start/end, submission deadline, late policy, rubric, participating teams.

### 7.2 Documents
| Type | Handling |
|---|---|
| Markdown | Rendered in-portal, sanitized. Can reference other attachments and external links. |
| Images | Shown inline, thumbnails generated. |
| PDF | Viewed in-browser + download. |
| ZIP / other files | Download only. |
| Links | Inside Markdown, or as a first-class "link" document so they appear in the list. |

Per document: title, description, **visibility** (staff-only / eligible teams / public), **release time** (e.g. the scenario unlocks at the start time), display order, and an optional SHA-256 shown to teams. The forensics teams will want to verify their evidence downloads.

- Storage: S3-compatible object storage. Downloads use short-lived signed URLs, so files are never public.
- **Evidence packages** are a few hundred MB (D11). They're uploaded through the portal using resumable multipart uploads straight to object storage, so a dropped connection doesn't restart a 400 MB upload and the app server never buffers the file. Default per-file limit: 2 GB, configurable. External links are still supported for anything bigger.
- Uploads are malware-scanned (ClamAV) before they're visible to teams.
- **Every view/download is logged per team** (feeds §9).

### 7.3 Eligibility
A team sees a competition if: the team's state is one of the configured eligible states (default Registered/Playing) **and** (the team's region is in the competition's tags **or** the team was explicitly added, e.g. advanced to Nationals).

### 7.4 Submissions [ADDED]
The grading portal needs something to grade, and the brief doesn't say how reports arrive.
- **Portal upload only** (D9). Email attachments are never treated as submissions.
- Each competition defines **submission slots**: name, required/optional, allowed file types, size limit. Default slots: **Report** (PDF, required), **Presentation** (PDF/PPTX, on or off per event), **MSA**, **SOW**, **Final Invoice** (the rubric's compliance section).
- Any number of re-uploads before the deadline. The last one counts. Every version is kept.
- Late submissions: block / allow-and-flag / allow-with-penalty (configurable).
- Submitting confirms rules and an AI-usage disclosure checkbox (rubric references Rulebook Art. VII).

---

## 8. Email (SMTP/IMAP)

### 8.1 Two kinds of mail
1. **System mail** (verification, password reset, notifications) goes through one transactional sender (SMTP relay or provider such as SES/Postmark). Not tied to a staff mailbox.
2. **Correspondence**: staff ↔ team conversations through configured **Mailboxes**.

### 8.2 Mailboxes (admin-configured)
- Configured entirely in the admin UI (D2): address, display name, which roles (and regions) may send as it, signature, and:
  - **SMTP**: host, port, security (SSL/TLS, STARTTLS, none), username, password.
  - **IMAP**: host, port, security, username, password, folder to watch (default `INBOX`), folder to move processed mail to (optional), poll interval.
- A **"Test connection"** button checks SMTP login and IMAP login + folder access before saving.
- Credentials are encrypted at rest and never shown again after saving.
- Sent mail is appended to the mailbox's Sent folder over IMAP, so the mailbox looks normal in any mail client.
- OAuth2 (XOAUTH2) can be added later as another auth option for Google/Microsoft-hosted boxes. Not needed for v1.
- Domain needs SPF/DKIM/DMARC for `wccomps.org` so outbound mail isn't spam-foldered.

### 8.3 Linking inbound mail to a team
The IMAP worker watches each mailbox (IDLE, with polling fallback) and matches each message in this order:
1. **Reply token**: outbound mail sets `Reply-To: registration+C26-7F3KQ@wccomps.org` and a `Message-ID` we track. Replies match automatically, even if the team forgets the ID.
2. **Team ID in subject or body** (`C26-7F3KQ`, case-insensitive, checksum-validated). This is the "CC with their Team ID" behavior.
3. **Known sender**: the From address belongs to exactly one active team's member.
4. **No match / ambiguous** → **Triage inbox** for an organizer to assign by hand.

Matched messages become part of the team's **thread view**, alongside outbound mail. Attachments are scanned and stored, and HTML is sanitized before display.

### 8.4 Sending
- Organizers compose from a team page (to coach + captain by default), or **bulk send** to a filter (season, region, state, competition, payment status).
- Templates with merge fields. Bulk sends are queued and rate-limited, and each team gets its own copy, never a big CC list.
- Bounces and auto-replies are detected and flagged on the person ("coach email bouncing").

---

## 9. Per-team tracking

Each team has a **timeline** (append-only event log) and a **progress checklist**.

Events tracked: registration, each verification, invite sent/accepted/expired, roster changes, state transitions (with actor + reason), region changes, payment status changes, document views/downloads, submission uploads, emails in/out, grading completed, results released, feedback PDF sent/opened.

The admin team list is filterable and exportable: state, region, payment, verification complete, submitted (per competition), last activity, unanswered inbound mail.

---

## 10. Grading portal

A separate area. Graders only see what they need, and identities are hidden.

### 10.1 Rubric engine (configurable)
Built to represent the 2026–27 rubric exactly, and still allow changes:
- **Rubric** → **Sections** (Artifacts, Report, Deposition) → **Groups** (e.g. "Initial Access", "Executive Summary") → **Criteria**.
- Criterion: label, guidance text (the "Full marks / Partial / Min" text), min/max points, **step** (integers), and whether **blank ≠ 0**. The artifact sheet needs this: blank means "not mentioned", 0 means "attempted but wrong".
- **Free-entry rows** ("Additional Artifact" ×5): grader enters a description + points.
- **Per-member criteria** (Deposition): repeated for each roster member, labeled with their role.
- **Penalty/adjustment fields**: negative-only, capped (e.g. AI penalty ≤ 25% of Report total), **notes required**.
- Notes per criterion, with a toggle per note: *team-visible* or *internal*.
- Rubrics are **versioned**, and a competition is locked to a version once grading starts.

**Grading categories (D10).** Each competition has its own categories. Default: **Technical Report** and **Business Report**; others (Artifacts, Presentation/Deposition) can be added. Each category has its own grader pool, graders per submission, and subtotal. Graders are assigned to categories, so a business-side volunteer never sees the technical rubric.

**Editing (D13).**
- **Web UI**: add/reorder/remove criteria and edit points and guidance inline, with a live preview of the grader's form and the computed total.
- **CSV upload** with the required columns **`Type,Description,Points`**:

  | Column | Meaning |
  |---|---|
  | `Type` | The group the criterion belongs to (e.g. `Executive Summary`, `Initial Access`). Rows with the same Type are grouped, in file order. |
  | `Description` | The criterion as graders see it. |
  | `Points` | Maximum points. A negative value marks a penalty row (e.g. `-138` = deduction of up to 138). |

  Which category the CSV belongs to (e.g. Technical Report) is chosen in the upload form, so the file stays three columns.
  Optional extra columns, ignored if absent: `Guidance`, `BlankAllowed`, `PerMember`. That way the simple format works and the full 2026–27 rubric can still be expressed.
  Upload shows a preview with totals per Type and per category before anything is saved. It is rejected with row numbers on errors (non-numeric points, empty description).
- Export as CSV in the same format, so a rubric can be downloaded, edited in Excel, and re-uploaded.

### 10.2 Assignment
- Per competition and section: **N graders per submission** (e.g. 2 for Report, 1 for Artifacts).
- Assignment is random and load-balanced. A grader clicks **"Next submission"** and gets one they haven't seen, so nobody picks.
- **Conflict of interest**: graders declare affiliations (schools, regions). They are never assigned those teams.
- Organizers can reassign, add a third grader to resolve disagreements, or lock a section.

### 10.3 Blind view
What graders see: an **anonymous label** (e.g. "Submission #47"), the report PDF, compliance docs, and (if enabled) correspondence.
- Team ID **is** shown when the rubric needs it (the sheets have a TEAM ID field), but it's opaque and never shown next to a school.
- **Redaction**:
  - Portal metadata (school, names, emails): always hidden.
  - Correspondence: school name, people's names, email addresses, and signatures are automatically replaced with `[REDACTED]`.
  - **Report PDFs**: automatic redaction of known strings (school name, member names) by text search, with an organizer review step before release to graders. Scanned/image PDFs can't be text-redacted reliably. **Recommendation:** a rule that reports must not identify the school, with the auto-redaction as backup. **[DECIDE]**
- **Deposition is live and not blind.** It's scored in the room, per member. It needs a tablet-friendly scoring screen with the roster's roles, separate from the blind queue.

### 10.4 Grader workflow
Draft autosave → Submit → **attestation** ("I scored this independently and have no conflict", which replaces the judge signature line) → locked. Edits after submit need an organizer to unlock, and are logged.

### 10.5 Reconciliation
Organizers see per-submission spread between graders. Anything past a threshold (e.g. >15% on a category) is flagged. The method for combining several graders' scores is **configurable per category**: mean (default), median, or head grader decides. The organizer can always add another grader or override with a logged reason.

---

## 11. Results portal

- **Scoring**: per-section totals → grand total, plus **board adjustments** (bonus/penalty with required written justification, per the Summary sheet).
- **Ranking** per competition and per region, with the rubric's **tiebreakers** as a configured ordered list:
  1. Artifact score 2. Narrative sub-score 3. Deposition score 4. Flag for Board.
- **Advancement**: mark top N per region (or hand-picked) as advancing to Nationals. This adds them to the national competition.
- **Exports**: CSV/XLSX of rankings and full score breakdown, plus an XLSX per team in the current rubric layout for the archive.
- **Feedback PDFs**: per team, from a template: rank (or band, **[DECIDE]** whether teams see exact rank), section scores vs max, per-criterion scores, **team-visible** grader notes (judges anonymized), organizer summary comment.
- **Release workflow**: Draft → Organizer review (preview each PDF, edit comments) → **Release**. That publishes results in the team portal and emails the PDFs through a chosen mailbox, logging each send in the team timeline.

---

## 12. Admin configuration (one place)
Seasons · Regions · Team states & transitions · SSO group→role mapping · Mailboxes · Email templates · Payment page Markdown · Competition types · Rubric templates · Required submission slots · Grader count & disagreement threshold · Retention periods.

---

## 13. Non-functional requirements
- **Privacy**: participants are college students and adults (D3), so there's no parental consent flow. Collect only what's needed: name, email, school. No dates of birth or student IDs. Set a data-retention policy (e.g. anonymize people N years after archive). Admin "export / delete a person" tool.
- **Security**: role checks on the server for every request (never UI-only), CSRF, CSP, rate limits, signed download URLs, encrypted secrets, a full audit log of staff actions. This is a cybersecurity competition, so the portal itself will get poked at; budget for a pentest before launch.
- **Accessibility**: WCAG 2.1 AA.
- **Ops**: daily DB + object-storage backups, error monitoring, health checks for the IMAP workers (a silently dead mail poller is the classic failure).
- **Scale**: low. Hundreds of teams, dozens of graders. One server is fine. Background workers for email and PDFs.

---

## 14. Suggested stack
Empty repo, lots of CRUD/admin, background jobs, email, PDFs. Recommendation:

- **Django + PostgreSQL**: built-in auth/admin/permissions. Phase 1 uses `mozilla-django-oidc` for staff SSO, and Django's own auth plus signed links for team accounts, verification and password reset.
- **Celery or RQ + Redis**: IMAP watchers, outbound queues, PDF generation, malware scans.
- **HTMX + server templates** (or React only for the grading screen if it gets complex).
- **WeasyPrint** for feedback PDFs, **openpyxl** for rubric import/export.
- **S3-compatible storage** (AWS S3, Cloudflare R2, MinIO).
- Docker Compose deploy.

There's no existing stack to match (D12). **[DECIDE]** Confirm Django, and where it will be hosted (a VM/VPS you run, or a managed platform).

---

## 15. Phasing

| Phase | Scope | Rough goal |
|---|---|---|
| **1 — Registration** | Seasons, regions, local auth + SSO, team registration + verification, state machine, admin team list, payment Markdown page, system email | Teams can register for 2026–27 |
| **2 — CCDC registration** | Region deadlines and team rules, roster reopen/lock, documents (resumes, media releases), student upload links, resume book export. See §18. | CCDC teams can register |
| **2b — Competitions & comms** | Competitions, documents, eligibility, submissions, mailboxes, inbound matching, triage, team timeline | Run a regional |
| **3 — Grading** | Rubric engine + XLSX import, assignment, blind view + redaction, deposition scoring, reconciliation | Score the regional |
| **4 — Results** | Ranking, tiebreakers, adjustments, exports, feedback PDFs, release, advancement to Nationals | Close the loop |

**[DECIDE]** Key dates: when does registration open, and when is the first regional? That decides how much of each phase ships first.

---

## 16. Issues found in the 2026–27 rubric spreadsheet
Rubrics are now built in the portal (D13), which computes totals from the criteria, so these won't break the software. They are still worth fixing before the rubric is loaded, because the published maxes (250/500/1,000) won't match what the portal shows:

1. **Report total is 555, not 500.** Overview says Report = 500 and grand total = 1,000, but the Report sheet's sections add to 25+80+300+100+50 = **555** (and `C40` shows 555). Summary sheet also says 555 while still claiming a 1,000 grand total.
2. **Artifact maxes add to 169, not 250.** The 35 listed artifacts' Max column sums to 144, plus 5 additional × 5 = **169**. Either the maxes or the 250 headline is wrong (or there's an intended scaling).
3. **Broken % formulas**: Report sheet `D26:D30` (Recommendations rows) have empty formulas.
4. **Artifacts total formula** includes `D50` (the "Supporting Evidence" section header row). Harmless, but sloppy.
5. **Summary sheet has no formulas.** "Auto-populated" per Overview, but the cells are blank, and Grand Total isn't computed.
6. **AI penalty cap is ambiguous**: "25% of total Report score". Is that 25% of the max (≤125/138.75 pts) or of the team's earned score? The portal needs one rule.
7. Artifact scoring guide says "1–5 per artifact", but most rows max at 3 or 4. Clarify that row max overrides the 5.

---

## 17. Open questions (remaining)
1. **Blind grading vs Viewer** (§3.1): Should a grader be blocked from the admin team list, even if they also hold Viewer?
2. **Member logins** (§3.3): Should all members get logins, or only the captain and coach?
3. **Coach uniqueness** (§5.2): Is it one active team per coach, with no exceptions?
4. **Report anonymity** (§10.3): Must teams leave the school name out of their reports?
5. **Rank visibility** (§11): Do teams see their exact rank, or only a band?
6. **Hosting & dates** (§14–15): Confirm Django. Where will it be hosted? When does registration open, and when is the first regional?
7. **Rubric totals** (§16): What are the intended category maxes? Is the AI penalty cap 25% of the maximum or of the team's earned score?
8. **Authentik group names**: What are the actual names, to seed the default role mapping?

---

## 18. Phase 2 — CCDC registration

### 18.1 Region schedule and rules
One **region schedule** per region per season:
- registration opens and registration closes (new teams can only pick regions that are open)
- roster deadline (blank means the same as registration closes); after it, teams can't change their roster, answers or documents
- team rules, each blank meaning the portal default: competitors (min/max), alternates (max), graduate students (max, counted across competitors and alternates), one team per school

Region leaders edit their own regions' schedules in the admin portal; Administrators edit all.

### 18.2 Roster override
Per team: follow the rules (default), **reopened until <date>**, or **locked**. Set by a region leader with a reason; logged on the timeline and emailed to the coach. The override wins over the deadline and over a state's "roster locked" flag. Staff can always edit.

### 18.3 Documents
- **Document types** (admin-configured): name, instructions, per person (players, optionally the coach) or per team, required or optional, optional blank template to download, visible to Viewers or not.
- **Uploads:** PDF only (checked by content, not just the extension), size limit per type (default 10 MB), stored under random names on local disk outside the web root. A new upload replaces the current file; older ones are kept as history.
- **Who uploads:** the captain or coach for anyone on the team; each student for themselves through an **upload link**, a private link emailed to the student that opens a page with only their own documents, no account needed. Links stop working if the student's email changes.
- **Review:** staff mark documents Accepted or Rejected (with a note). Missing or rejected required documents show on the team checklist.
- **Access:** team captain and coach (their team), the student (their own), Organizers for the region, Administrators. Viewers only for types marked visible to Viewers. Every download goes through a permission check.
- **Exports:** ZIP of selected documents from the admin portal, e.g. a regional resume book.
