# Design System — EKBA

**Source:** `https://crm-dev.euronsystems.com/` (Euron CRM), extracted 2026-08-15
**Method:** fetched the production CSS and JS bundles and read the real tokens. Every value below is measured, not eyeballed. Contrast ratios were computed, and **four failures were found** — see §7.

---

## 1. What the reference actually is

Worth stating plainly, because it changes what "replicate the header and footer" means:

`crm-dev.euronsystems.com` is **not a marketing site**. It is an authenticated single-page application — a Vite + React + Tailwind + shadcn/ui build whose HTML is a 1.6 KB empty shell (`<div id="root">`). It has ~40 routes (`/dashboard`, `/leads`, `/pipeline`, `/inbox`, `/agents`, `/kb`, `/settings`…), a sidebar-nav app shell, and `/login` as the only public view.

**There is no marketing header or footer to copy** — no hero, no feature grid, no link columns, no legal strip. What exists instead is an **application chrome**: a fixed topbar, a collapsible sidebar, and a scrolling content region.

That is the right reference for EKBA, which is also an authenticated product rather than a landing page. So this document maps *topbar and sidebar*, not *header and footer*, and it treats the CRM's page-level patterns (list → detail, filter bar, empty state, right-hand context panel) as the layout vocabulary to reuse.

**Stack to mirror:** Vite · React · TypeScript · TailwindCSS · shadcn/ui (CVA variants) · class-based dark mode · self-hosted variable fonts. This matches the frontend stack already chosen in `CLAUDE.md` §3, so nothing needs to change to adopt it.

---

## 2. Token architecture

Two deliberate conventions, both worth preserving:

- **Surface tokens are HSL triplets** — `--background: 215 20% 97%`, consumed as `hsl(var(--background))`.
- **Brand and semantic tokens are RGB triplets** — `--brand: 10 102 194`, consumed as `rgb(var(--brand) / <alpha>)`.

The split exists so brand colour can be **overridden per tenant at runtime** from a plain hex value, while surfaces stay in HSL where lightness is easy to derive. A pre-paint inline script in `<head>` reads the stored tenant colour and sets `--brand` before first paint, so there is no flash of the default brand.

**EKBA inherits this directly.** It is multi-tenant too, and per-tenant branding is a natural extension — the mechanism is already proven in production here.

### 2.1 Light theme

| Token | Value | Hex |
|---|---|---|
| `--background` | `215 20% 97%` | `#F6F7F9` |
| `--foreground` | `220 14% 11%` | `#181B20` |
| `--card` / `--popover` | `0 0% 100%` | `#FFFFFF` |
| `--secondary` / `--muted` / `--accent` | `215 18% 93%` | `#EBEEF2` |
| `--muted-foreground` | `220 6% 42%` | `#656972` |
| `--border` | `215 16% 85%` | `#D3D8DF` |
| `--input` | `215 16% 80%` | `#C4CBD5` |
| `--destructive` | `0 72% 44%` | `#C11F1F` |
| `--brand` | `10 102 194` | `#0A66C2` |
| `--brand-foreground` | `255 255 255` | `#FFFFFF` |
| `--success` | `5 150 105` | `#059669` |
| `--warning` | `217 119 6` | `#D97706` |
| `--info` | `124 58 237` | `#7C3AED` |
| `--danger` | `220 38 38` | `#DC2626` |
| `--neutral` | `100 116 139` | `#64748B` |

### 2.2 Dark theme (`.dark` on `<html>`)

| Token | Value | Hex |
|---|---|---|
| `--background` | `200 28% 4%` | `#070B0D` |
| `--foreground` | `205 22% 92%` | `#E6EBEF` |
| `--card` / `--popover` | `206 26% 9%` | `#11181D` |
| `--secondary` | `206 22% 15%` | `#1D262C` |
| `--muted` | `206 20% 14%` | `#1C242A` |
| `--muted-foreground` | `208 16% 63%` | `#92A2B0` |
| `--accent` | `206 22% 16%` | `#1F2930` |
| `--border` | `205 18% 19%` | `#283239` |
| `--input` | `205 18% 23%` | `#303C45` |
| `--destructive` | `0 62% 50%` | `#CF3030` |
| `--brand` | `255 255 252` **`!important`** | `#FFFFFC` |
| `--brand-foreground` | `12 18 24` | `#0C1218` |
| `--success` | `52 211 153` | `#34D399` |
| `--warning` | `251 191 36` | `#FBBF24` |
| `--info` | `167 139 250` | `#A78BFA` |
| `--danger` | `248 113 113` | `#F87171` |
| `--neutral` | `148 163 184` | `#94A3B8` |

**The `!important` on dark `--brand` is a deliberate accessibility decision, and EKBA must keep it.** It overrides the per-tenant brand colour in dark mode, forcing near-white. A tenant can pick any hex they like; many of those hexes (mid-blues, deep reds, saturated purples) fall below 4.5:1 on a `#070B0D` background. Rather than validate arbitrary customer input at runtime, the system suppresses tenant branding in dark mode entirely. Slightly less branded, reliably readable — the correct trade.

### 2.3 Radius and elevation

`--radius: 0.5rem` (8px). Cards use `rounded-lg` (8px) or `rounded-xl` (12px); pills and chips use `rounded-full`.

Four-step, cool-tinted shadow scale — `rgb(20 20 30 / …)` in light, near-opaque black in dark:

| Token | Light | Dark |
|---|---|---|
| `--shadow-sm` | `0 1px 2px 0 rgb(20 20 30 / .04)` | `0 1px 2px 0 rgb(0 0 0 / .5)` |
| `--shadow` | `0 1px 3px 0 rgb(20 20 30 / .06), 0 1px 2px -1px rgb(20 20 30 / .05)` | `0 1px 3px 0 rgb(0 0 0 / .6), …` |
| `--shadow-md` | `0 4px 12px -2px rgb(20 20 30 / .08)` | `0 4px 16px -2px rgb(0 0 0 / .65)` |
| `--shadow-lg` | `0 16px 40px -12px rgb(20 20 30 / .14)` | `0 18px 44px -12px rgb(0 0 0 / .75)` |

Shadows are used **sparingly** — elevation is carried mostly by `border` plus `bg-card`, with `shadow-sm` reserved for genuinely floating surfaces (popovers, dropdowns, the odd panel). Follow that restraint; a UI where everything floats reads as noise.

---

## 3. Typography

```css
font-family: "Geist Variable", "Inter Variable", ui-sans-serif, system-ui, sans-serif;
font-size: 15px;                              /* base — not 16 */
text-rendering: optimizeLegibility;
font-feature-settings: "cv01", "cv03", "ss01";
```

Mono: `"Geist Mono Variable", ui-monospace, SFMono-Regular, monospace`.

Notes that matter:

- **15px base, not 16.** A deliberate density choice for an information-dense product. Keep it — dropping to 16 will subtly break every spacing rhythm copied from here.
- Fonts are **self-hosted variable fonts** (`@fontsource-variable/geist`), no Google Fonts request. Keep that: it removes a third-party origin, which matters given the strict CSP in `SECURITY.md` §3.3. A `fonts.googleapis.com` link would require loosening `default-src 'self'`.
- The `cv01`/`cv03`/`ss01` features are Geist stylistic alternates (single-storey `a`, straight-tailed `l`, and alternate digits) that measurably improve glyph disambiguation at small sizes.
- Use **Geist Mono for anything identifier-shaped**: `chunk_id`, `document_id`, `trace_id`, tool names, JSON in the agent trace. Proportional type makes hashes and IDs genuinely hard to compare by eye.

---

## 4. Layout and shell

Measured from the production bundle:

| Element | Value |
|---|---|
| Topbar height | `h-14` (3.5rem / 56px), `border-b`, `shrink-0` |
| Sidebar width | `lg:w-60` (15rem / 240px), `lg:border-r` |
| Sidebar below `lg` | Off-canvas drawer over `fixed inset-0 z-40 bg-black/30` scrim |
| Section padding | `px-4` mobile → `px-6` desktop; `py-3` on bars |
| Bar backgrounds | `bg-muted/40` or `bg-muted/50` for filter/toolbar strips |
| Transitions | `duration-120` — fast and snappy, not decorative |

Breakpoints are stock Tailwind: `sm 640` · `md 768` · `lg 1024` · `xl 1280` · `2xl 1536`. **`lg` (1024px) is the structural breakpoint** — the sidebar collapses to a drawer below it. Everything else is content reflow.

Content max-widths are applied to *components*, not pages — `max-w-sm` (32 uses), `max-w-md`, `max-w-2xl`. The content region itself fills available width, which is correct for data-dense views like document lists.

---

## 5. Component treatments

**Cards / panels** — the dominant pattern is `rounded-lg border bg-card p-4`, with `shadow-sm` only where floating. Interactive cards add `transition-colors duration-120 hover:border-brand/40 hover:bg-muted`: hover shifts the *border* toward brand rather than lifting the card. Subtle, fast, and it never causes layout shift.

**Buttons** (shadcn/CVA variants, verbatim):

```
default      bg-brand text-brand-foreground hover:bg-brand/90
secondary    bg-secondary text-secondary-foreground hover:bg-secondary/80
outline      border border-input bg-card text-foreground hover:bg-muted
ghost        hover:bg-muted hover:text-foreground
link         text-brand underline-offset-4 hover:underline
destructive  bg-destructive text-destructive-foreground hover:bg-destructive/90
```

**Badges** use the same palette with `border-transparent`, plus a tinted variant: `border-brand/30 bg-brand/10 text-brand`. That `/10` fill + `/30` border + solid text formula is the house style for status chips — reuse it with `success`, `warning`, `info`, `danger`.

**Empty states** — `rounded-xl border border-dashed py-12 text-center`. Dashed border is the empty-state signal.

**Focus** — `:focus-visible` with a brand-coloured ring and `ring-offset`, outline transparent. `:focus-visible`, not `:focus`, so keyboard users get rings and mouse users don't.

**Scrollbars** — 8px, transparent track, `hsl(var(--border))` thumb at `rounded-full`, hover to `muted-foreground/40`.

**Reduced motion** — `@media (prefers-reduced-motion: reduce)` disables the reveal, dialog, and result animations. Non-negotiable; carry it over.

---

## 6. Responsive rules

1. Mobile-first. Unprefixed styles are the small screen; `sm:`/`lg:` add up from there.
2. **`lg` is the structural break** — sidebar becomes an overlay drawer with a scrim below 1024px.
3. Padding steps `px-4` → `sm:px-3.5` → `lg:px-6`.
4. Tables must not force horizontal page scroll. Wrap in `overflow-x-auto`, or switch to a stacked card list below `md`. The page body never scrolls sideways.
5. Touch targets ≥ 44px on coarse pointers. The `size-9` (36px) icon buttons used on desktop need `size-11` (44px) on mobile.
6. The agent trace panel (§8) is a right-hand column at `xl`, a collapsible drawer below it.

---

## 7. Contrast audit — measured, with four failures

Computed WCAG 2.1 ratios for every foreground/background pair in the token set. Most pass comfortably, several at AAA. **Four fail and must be corrected before EKBA adopts them.**

### Passing (selected)

| Pair | Light | Dark |
|---|---|---|
| Body text on background | **16.10** AAA | **16.46** AAA |
| Body text on card | **17.26** AAA | **14.92** AAA |
| Muted text on card | 5.50 | 6.84 |
| Brand button label on brand | 5.69 | 18.79 AAA |
| Brand link on card | 5.69 | 17.88 AAA |
| `info` text on card | 5.70 | 6.58 |
| `danger` text on card | 4.83 | 6.48 |

The dark theme is the stronger of the two — nearly everything clears AAA.

### Failures and exact fixes

| # | Issue | Measured | Required | Fix |
|---|---|---|---|---|
| 1 | `--success` `#059669` as text on white | **3.77** | 4.5 | `#047857` → **5.48** |
| 2 | `--warning` `#D97706` as text on white | **3.19** | 4.5 | `#B45309` → **5.02** |
| 3 | Dark `--destructive` `#CF3030` on card | **3.51** | 4.5 | `hsl(0 62% 62%)` `#DA6262` → **5.04** |
| 4 | `--input` border, both themes | **1.64** / **1.58** | 3.0 | light `hsl(215 16% 56%)` → **3.42**; dark `hsl(205 18% 44%)` → **3.66** |

**On #1 and #2** — these are safe as *fills* (a `bg-success/10` chip with dark text) and as icon or border colours. They fail only as body-size text on white. Keep the bright values for fills; introduce `--success-text` and `--warning-text` for typography. Green and amber at those luminances are a very common source of quiet WCAG failures precisely because they *look* strong.

**On #4** — this is WCAG 1.4.11 (Non-text Contrast). A text input's border is often the only affordance identifying it as a field, so it needs 3:1. The decorative `--border` on cards is exempt where the card is already distinguished by its background, so `--border` may stay as-is; **`--input` must be darkened.**

Add the audit script to CI so tokens cannot regress. This audit took under a minute to run and found four real defects in a production system; running it once and never again would be the waste.

---

## 8. EKBA-specific extensions

Patterns the CRM does not have, defined here in the same vocabulary:

**Agent trace panel** — right-hand column at `xl`, drawer below. Each step: `rounded-lg border bg-card p-3` with the tool name in **Geist Mono**, an `info`-tinted badge (`bg-info/10 border-info/30 text-info`) for the node, and a muted latency figure. Steps stream in; respect `prefers-reduced-motion`.

**Citations** — inline superscript markers in `brand`, opening a citation panel. Each entry: document name, page or timestamp, relevance score, and a presigned deep link. IDs in mono.

**Refusal state** — this needs an explicit rule. When the agent returns *"I could not find enough evidence…"*, render it in **`muted`, never `danger`**. A refusal is a correct, successful outcome — the system working exactly as designed. Styling it as an error trains users to read the product's most important safety behaviour as a malfunction, and pushes them toward rephrasing until they get an ungrounded answer instead.

**Clarifying question** — `brand`-tinted panel (`bg-brand/5 border-brand/30`) with an inline reply field. It is a prompt, not an error.

**Confidence indicator** — three-band chip driven by the computed score: `success` ≥ 0.8, `warning` 0.5–0.8, `neutral` below. Use the corrected text colours from §7.

**Ingestion status** — `neutral` queued, `info` processing, `success` indexed, `danger` failed, `warning` quarantined. Quarantine is deliberately *not* an error colour: it means the injection scanner did its job.

---

## 9. Implementation

```js
// tailwind.config.ts
darkMode: "class",
theme: { extend: {
  colors: {
    background: "hsl(var(--background))", foreground: "hsl(var(--foreground))",
    card:  { DEFAULT: "hsl(var(--card))",  foreground: "hsl(var(--card-foreground))" },
    muted: { DEFAULT: "hsl(var(--muted))", foreground: "hsl(var(--muted-foreground))" },
    border: "hsl(var(--border))", input: "hsl(var(--input))",
    brand: { DEFAULT: "rgb(var(--brand) / <alpha-value>)",
             foreground: "rgb(var(--brand-foreground) / <alpha-value>)" },
    success: "rgb(var(--success) / <alpha-value>)",
    warning: "rgb(var(--warning) / <alpha-value>)",
    info:    "rgb(var(--info) / <alpha-value>)",
    danger:  "rgb(var(--danger) / <alpha-value>)",
    neutral: "rgb(var(--neutral) / <alpha-value>)",
  },
  borderRadius: { lg: "var(--radius)", md: "calc(var(--radius) - 2px)",
                  sm: "calc(var(--radius) - 4px)" },
  fontFamily: { sans: ['"Geist Variable"', '"Inter Variable"', "ui-sans-serif", "system-ui"],
                mono: ['"Geist Mono Variable"', "ui-monospace", "SFMono-Regular"] },
}}
```

Dependencies: `@fontsource-variable/geist`, `@fontsource-variable/geist-mono`, `tailwindcss`, `class-variance-authority`, `tailwind-merge`, `lucide-react`, shadcn/ui primitives.

Carry over the **pre-paint theme script** in `index.html` verbatim in structure: read stored theme and tenant brand from `localStorage`, apply `.dark` and `--brand` before first paint. Without it there is a visible flash of light theme on every load, which looks broken.

> Note the CRM reads a JWT-bearing object out of `localStorage`. **EKBA must not copy that part** — `FR-F7` requires tokens in memory with silent refresh. Persist only the theme preference and the tenant brand hex, which are non-sensitive.

## 10. Conformance checklist

- [ ] Tokens match §2, **with the four §7 corrections applied**
- [ ] Geist Variable + Geist Mono self-hosted; 15px base; `cv01`/`cv03`/`ss01` on
- [ ] No external font, style, or script origin (CSP stays `default-src 'self'`)
- [ ] Topbar `h-14`; sidebar `lg:w-60`; drawer + scrim below `lg`
- [ ] Cards `rounded-lg border bg-card`; shadows sparing; hover shifts border to `brand/40`
- [ ] Button and badge variants per §5
- [ ] `:focus-visible` rings on every interactive element
- [ ] `prefers-reduced-motion` respected
- [ ] Pre-paint theme script present; **no tokens in `localStorage`**
- [ ] Tenant `--brand` override works in light and is suppressed in dark
- [ ] Refusals styled `muted`, never `danger`
- [ ] Contrast audit script in CI
- [ ] No horizontal page scroll at 320px; touch targets ≥ 44px
- [ ] axe clean on every main view (WCAG 2.1 AA)
