# OpsPilot brand guide

## Concept: level flight

The mark is an **attitude indicator**, the instrument a pilot trusts when they can't see outside. It has three parts:

- **Bezel ring.** The instrument boundary. OpsPilot works inside fixed limits: read-only tools, isolated branches, human gates.
- **Aircraft reference.** Two level wings with a shallow V that rests just above the horizon. It means *wings level, on heading*. The V also reads as a check mark: every claim is verified before it is shown.
- **Horizon ground and bank index.** These are filled in the accent colour. The ground is the evidence the agent stands on. The small triangle at 12 o'clock is the zero-bank index: no drift and no surprises.

The mark should look calm, not urgent. Nothing in it glows, tilts or moves.

## Logo usage

| Asset | File | Use |
|---|---|---|
| Mark | `backend/app/static/brand/mark.svg` | Docs, slides and avatars. Shown at 20 px or larger. |
| Lockup | `backend/app/static/brand/logo.svg` | Mark plus wordmark, for docs and README headers |
| Favicon | `backend/app/static/brand/favicon.svg` | Browser tab only. A navy tile so it reads on both light and dark tab bars. |
| Mask layers | `mark-frame.svg`, `mark-ground.svg` | Alpha-only shapes. `brand.css` colours them with `--fg` and `--accent`, so the header mark follows the theme. |

- Minimum size is 16 px for the favicon and 20 px for the mark anywhere else. Leave clear space of at least half the mark's width on every side.
- The two-tone rule: ring and wings use ink (`--fg`); ground and index use `--accent`. On photos or colour fields, use the single-colour favicon tile instead.
- Don't rotate the mark. A banked horizon means loss of control, the opposite of what we promise. Don't add gradients, glows or drop shadows, and don't put the wordmark inside the ring.
- The wordmark is **OpsPilot**: one word, capital O and capital P, set in the system sans at weight 700 with slight negative tracking. Never write OPSPILOT, Ops Pilot or opspilot in UI copy. The lower-case form is fine in code identifiers.

## Palette

The neutrals are cool graphite, like a cockpit panel. Blue is the only brand colour, so green, amber and red always mean a state.

| Token | Light | Dark | Meaning |
|---|---|---|---|
| `--bg` | `#f3f4f6` | `#0b0f14` | Panel background |
| `--surface` | `#ffffff` | `#121820` | Cards, bubbles, bars |
| `--sunken` | `#eaecf0` | `#19212b` | Wells, code, inactive pills |
| `--raised` | `#f9fafb` | `#0f141b` | Sidebar and rail |
| `--fg` | `#13181f` | `#e4e8ee` | Ink. Body text, mark ring |
| `--muted` | `#545d6c` | `#97a2b2` | Secondary text, labels |
| `--faint` | `#7e8796` | `#6c7787` | Timestamps and decoration only, never essential text |
| `--line` | `#dadee5` | `#242d39` | Hairlines |
| `--accent` | `#1c5fa6` | `#7ab3ee` | **Horizon blue.** Interaction and the agent's own actions. Not a status. |
| `--accent-soft` | `#e4eef9` | `#142a44` | Selected or "your turn" backgrounds |
| `--accent-fg` | `#ffffff` | `#0b0f14` | Text on accent |
| `--ok` / `--ok-soft` | `#0a7148` / `#e0f2e8` | `#5ccf9c` / `#0e2a1e` | Verified, approved, passed |
| `--warn` / `--warn-soft` | `#8a4f00` / `#fcefd6` | `#efb45a` / `#2d2210` | Waiting on a human, policy gate, missing info |
| `--bad` / `--bad-soft` | `#b0213a` / `#fbe6e9` | `#ff8a97` / `#3a1820` | Blocked, escalated, conflict, failed |
| `--info-soft` | `#eef3f9` | `#131d2a` | Agent message background |

Contrast (WCAG 2.1). All text pairs meet AA.

| Pair | Light | Dark |
|---|---|---|
| fg on surface | 17.8 | 14.5 |
| muted on surface / sunken | 6.7 / 5.6 | 6.9 / 6.3 |
| accent on surface / accent-soft | 6.5 / 5.5 | 8.1 / 6.6 |
| accent-fg on accent | 6.5 | 8.7 |
| ok on ok-soft | 5.2 | 7.9 |
| warn on warn-soft | 5.8 | 8.4 |
| bad on bad-soft | 5.6 | 7.0 |
| faint on surface (non-essential) | 3.6 | 3.9 |

## Type

- **Sans:** the system UI stack (`system-ui`, `-apple-system`, `Segoe UI`, `Roboto`, `Noto Sans`, and so on). No web fonts, because the app must run fully offline.
- **Mono:** `ui-monospace`, `SF Mono`, `Menlo`, `Cascadia Mono`, `Consolas`. Use it for anything that came out of a system: IDs (`CASE-001`), times, tool names, statuses, branch names, money and counts with tabular figures.
- Small uppercase labels with tracking (`.06–.08em`) go on section headers only. Body text is never set in caps.

## Voice and tone

OpsPilot sounds like a good first officer: plain, specific and unhurried. It says what it checked, what it found, who acts next, and what it didn't do.

Rules:

1. Lead with the state, then the evidence. Avoid adjectives that do the work of evidence.
2. Name the person or role who acts next, and say what they're waiting on.
3. Say what didn't happen ("Nothing is merged") as plainly as what did.
4. Use numbers, IDs and timestamps instead of "some", "recently" or "a few".
5. No exclamation marks, emoji, hype or apology. One "sorry" is fine when a human's time was actually wasted.
6. Write in Indian business English and IST. Use ₹ with lakh/crore where the business does.

| Do | Don't |
|---|---|
| "Found and verified a fix. The new repro test failed before the patch and passes after it." | "Great news! I fixed the bug 🎉" |
| "Waiting on Eng lead to approve the PR. Nothing is merged until then." | "Your PR is ready to go!" |
| "Blocked: the policy doc and the dunning config disagree on the grace period (3 vs 5 days). Compliance decides." | "Oops, something went wrong with the config." |
| "Which report date are you looking at?" | "Could you please provide some more details about the issue?" |
| "This matches CASE-001 (similarity 0.95). I added your report to it." | "Looks like someone already reported this, so I'm closing yours." |
| "Requires admin or eng_lead. You are ops_rep." | "You don't have permission to do that." |
