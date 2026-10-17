---
name: BOM Obsolescence
description: A cool, exact parametric table for reading lifecycle findings, with one action blue and a glyph plus a word for every state.
colors:
  action-blue: "#0b6bcb"
  action-blue-dark: "#084f96"
  action-tint: "#e6f0fb"
  action-tint-faint: "#f2f7fd"
  ground: "#ffffff"
  panel: "#f5f7fa"
  hover-wash: "#f3f6f9"
  register-rule: "#e3e8ee"
  register-rule-strong: "#c9d2dc"
  ink: "#14202b"
  ink-muted: "#4a5b6c"
  ink-faint: "#66788a"
  state-ok: "#12664d"
  state-warn: "#8a4b00"
  state-risk: "#a8231b"
  state-neutral: "#44546a"
  warn-tint: "#fff6e5"
  warn-rule: "#f0dcb0"
typography:
  display:
    fontFamily: "Public Sans, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "2.75rem"
    fontWeight: 700
    lineHeight: 1.08
    letterSpacing: "-0.025em"
  headline:
    fontFamily: "Public Sans, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "1.75rem"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Public Sans, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "1.375rem"
    fontWeight: 700
    lineHeight: 1.25
    letterSpacing: "-0.015em"
  body:
    fontFamily: "Public Sans, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tabular-nums"
  table:
    fontFamily: "Public Sans, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.4
    fontFeature: "tabular-nums"
  label:
    fontFamily: "Public Sans, system-ui, -apple-system, Segoe UI, Roboto, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: "normal"
  identifier:
    fontFamily: "JetBrains Mono, ui-monospace, SF Mono, Menlo, Consolas, monospace"
    fontSize: "0.8125rem"
    fontWeight: 700
    lineHeight: 1.4
    letterSpacing: "-0.01em"
rounded:
  xs: "3px"
  sm: "4px"
  md: "6px"
  lg: "8px"
  xl: "10px"
  full: "50%"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
  2xl: "32px"
  3xl: "40px"
  4xl: "64px"
components:
  button-primary:
    backgroundColor: "{colors.action-blue}"
    textColor: "{colors.ground}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-primary-hover:
    backgroundColor: "{colors.action-blue-dark}"
  button-primary-large:
    backgroundColor: "{colors.action-blue}"
    textColor: "{colors.ground}"
    rounded: "{rounded.md}"
    padding: "0 22px"
    height: "48px"
  button-secondary:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  button-secondary-hover:
    backgroundColor: "{colors.hover-wash}"
  button-quiet:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink-muted}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "40px"
  filter:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    typography: "{typography.table}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "32px"
  filter-pressed:
    backgroundColor: "{colors.action-tint}"
    textColor: "{colors.action-blue-dark}"
  chip:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    typography: "{typography.table}"
    rounded: "15px"
    padding: "0 12px"
    height: "30px"
  input:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "40px"
  table-header-cell:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.ink-muted}"
    typography: "{typography.label}"
    padding: "10px 12px"
  table-cell:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    typography: "{typography.table}"
    padding: "11px 12px"
  table-row-selected:
    backgroundColor: "{colors.action-tint}"
  notice:
    backgroundColor: "{colors.warn-tint}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "10px 12px"
  evidence-drawer:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    width: "440px"
---

# Design System: BOM Obsolescence

## Overview

**Creative North Star: "The Parametric Table"**

A BOM is a table you interrogate, not a dashboard you admire. The system borrows the grammar of a distributor's parametric search: a white ground, hairline register rules, a sticky column header, a filter strip that carries counts, and a right-hand evidence drawer that opens beside the row so the reader keeps their place. It is cool and exact. Ink is a blue-black, the single action colour is a plain product blue, and nothing is warm, soft or decorative.

The density is compact and confident: 13px table text, 11px vertical cell padding, hairline row rules, mono part numbers. Findings are stated, not staged. Every status is a glyph plus a word (filled check, half circle, triangle, question mark, cross, dash); colour only reinforces what the text and shape already say. Unknown, conflicting and failed appear with the same visual weight as good news, because for this tool they are results, not errors.

The pages around the table (welcome, three-step upload, running stages) reuse the same rules and the same 6 to 8px corners, so the whole product reads as one instrument. Recognisable with the content removed: the header row, the filter counts, the drawer seam.

**Key Characteristics:**
- White ground, hairline rules (#e3e8ee), one action blue, and nothing else saturated outside the four state colours.
- Public Sans for interface text and JetBrains Mono for part numbers and line IDs; tabular figures set on `body`, so they apply everywhere.
- State cells always pair an icon with a word; colour is a secondary cue.
- Flat at rest. Depth comes from borders and tonal panels, not shadows.
- Motion is short, eased out, and disabled under `prefers-reduced-motion`.

## Colors

A cool, near-monochrome palette: white and blue-grey neutrals, one action blue, and four state colours that are all dark enough to carry text on white.

### Primary
- **Action Blue** (#0b6bcb): the only action colour. Primary buttons, links, focus ring, active stepper step, selected filter border, progress bar, drop-zone hover, upload glyphs.
- **Action Blue Dark** (#084f96): primary button hover, selected filter text.
- **Action Tint** (#e6f0fb): selected table row, selected filter background, completed stepper dot, the evidence flash.
- **Action Tint Faint** (#f2f7fd): drop-zone hover, checked radio row, evidence-reference chips.

### Neutral
- **Ground** (#ffffff): page, table body, drawer, inputs, cards.
- **Panel Grey** (#f5f7fa): table header cells and callouts.
- **Hover Wash** (#f3f6f9): row hover, ghost and secondary button hover, current nav item.
- **Register Rule** (#e3e8ee): every hairline between rows, sections and containers.
- **Register Rule Strong** (#c9d2dc): control borders (inputs, secondary buttons, filters, chips), stepper connectors.
- **Ink** (#14202b): text, and the skip link background.
- **Muted Ink** (#4a5b6c): secondary text, table header labels, sub-lines.
- **Faint Ink** (#66788a): placeholders, row numbers, the "or" divider; never for essential copy.

### State colours (reinforce a glyph and a word, never replace them)
- **Verified Green** (#12664d): resolved, active, compatible, available.
- **Caution Amber** (#8a4b00): ambiguous, conflicting, not recommended, evidence limits. Backed by Warn Tint (#fff6e5) with Warn Rule (#f0dcb0) for notices and unreadable-row highlights.
- **Risk Red** (#a8231b): obsolete, failed, incompatible, unavailable, field errors.
- **Slate Neutral** (#44546a): unknown, undetermined, unsupported, not checked, blocked.

### Named Rules
**The One Action Rule.** Action Blue means "you can act here" or "this is selected". It never encodes a finding. A finding's colour comes from the four state colours, and is always accompanied by its glyph and word.

**The Glyph Plus Word Rule.** A status is never a colour, a dot or a bare icon. Every state cell renders its icon and its label together; the sub-line under it explains the reason in plain words ("Sources disagree", "Search completed").

**The Unknown Is A Result Rule.** Unknown, conflicting, failed, unsupported and not-attempted get the same cell structure and weight (600) as compatible and active. They are never greyed out to look like empty cells.

## Typography

**Interface Font:** Public Sans (self-hosted, variable weight 100 to 900, latin subset; fallback system-ui, -apple-system, Segoe UI, Roboto, sans-serif)
**Identifier Font:** JetBrains Mono (self-hosted, variable weight 100 to 800, latin subset; fallback ui-monospace, SF Mono, Menlo, Consolas, monospace)

**Character:** A neutral, slightly engineered grotesque for reading, and a mono face reserved for things that must be copied or compared exactly: part numbers, line IDs, evidence IDs. Both load from `fonts/` with `font-display: swap`; there is no network dependency.

### Hierarchy
- **Display** (700, 2.75rem, 1.08, -0.025em): the welcome headline only; 2rem under 760px. Balanced wrapping, capped at 16ch.
- **Headline** (700, 1.75rem, 1.15, -0.02em): page titles ("New assessment", "Assessment results").
- **Title** (700, 1.375rem, 1.25, -0.015em): upload step headings. The evidence drawer heading is a smaller 1.125rem, 700, 1.3.
- **Body** (400, 0.875rem, 1.5): default text; lede paragraphs step up to 1.125rem at 1.55 and are capped at 46ch; help text caps at 60ch.
- **Table** (400, 0.8125rem, 1.4): results cells, filters, drawer content. The welcome demo table drops to 0.75rem.
- **Label** (600, 0.75rem, no tracking, sentence case): column headers, tags, sub-lines (sub-lines are 400).
- **Identifier** (JetBrains Mono, 0.8125rem, letter-spacing -0.01em): part numbers at 400; line IDs at 700; inline `.mono` runs at 0.92em; evidence IDs at 0.75rem.

### Named Rules
**The Exact Figures Rule.** Tabular figures are on for the whole body, so counts, dates and sizes align in columns. Anything a person might copy into a supplier search is set in the mono face.

**The Sentence Case Rule.** Labels, headers and buttons are sentence case at their natural weight and tracking. There is no uppercase or letter-spaced styling in the system.

## Layout

A single 1240px container with 24px side padding (16px under 760px). The sticky header is 56px tall and sits above everything; column headers stick beneath it at `top: 56px`, and anchor scrolling is offset by header height plus 16px.

- **Welcome:** two columns at roughly 43/57 (`0.86fr` / `1.14fr`) with a 64px gap, copy left, a live example table right, then a three-column rule strip of "what this will not claim" separated by hairlines. Collapses to one column under 1100px.
- **Upload:** a 640px form column and a 280px guidance column separated by a left hairline, 72px gap. The three-step stepper sits in the header row of the page. The guidance column stacks below under 1100px.
- **Results:** page header, run notices, then a toolbar (280px search, filter buttons with counts), a count line, and the table. The drawer is a second grid column: 0 closed, 440px open with a 16px seam gap, sticky beneath the header. Under 1100px the drawer becomes a right-anchored overlay (max 440px, full width on small phones) with a dark scrim, and the rest of the page is made inert.
- **Small screens (under 760px):** the table header is removed and each row becomes a two-column card with labelled values; a sort select replaces the header sorting; filters scroll horizontally; touch targets rise to 44px.
- **Rhythm:** a 4px base with 8, 12, 16, 24, 32, 40, 64 and 72px as the used steps. Rows are dense (11px cell padding, 13px text); page sections breathe with 24 to 40px.

## Elevation & Depth

Flat by default. Depth is carried by hairline borders (Register Rule), the Panel Grey header band and tonal selection (Action Tint), not by shadow. Only two shadows exist: a single-pixel ambient shadow under the welcome example table, and a soft left-cast shadow on the evidence drawer when it becomes an overlay below 1100px.

### Shadow Vocabulary
- **Example lift** (`box-shadow: 0 1px 2px rgba(20, 32, 43, 0.08)`): the welcome example table only.
- **Overlay drawer** (`box-shadow: -16px 0 40px rgba(20, 32, 43, 0.16)`): the drawer when it overlays the page; the scrim is `rgba(20, 32, 43, 0.32)`.
- **Focus glow** (`box-shadow: 0 0 0 3px rgba(11, 107, 203, 0.22)`): text inputs, textareas and selects on keyboard focus, together with an Action Blue border.

### Named Rules
**The Seam Not Shadow Rule.** The inline drawer is separated from the table by a 16px gap and a 1px border, not by a shadow. A shadow appears only when the drawer covers content.

## Shapes

Small, precise corners. Controls (buttons, inputs, filters, notices, evidence chips) use 6px (`--radius`); containers (table wrap, drawer, cards, radio groups, stage lists) use 8px; the file drop zone uses a 10px dashed border; tags use 4px; focus outlines use 3px. Circles (50%) are reserved for stepper dots and the spinner. Borders are always 1px hairlines, except the drop zone (1.5px dashed) and the stepper dot (1.5px). Icons are 16px, drawn as 1.6px round-cap outlines with a filled half for the ambiguous state.

## Components

### Buttons
- **Shape:** 6px corners, 40px tall (32px small, 48px large), 600 weight, 16px horizontal padding (22px large).
- **Primary:** Action Blue fill, white text, trailing arrow glyph. One per view; sits under the headline on the welcome page and at the end of each wizard step.
- **Secondary:** white fill, strong rule border, ink text.
- **Quiet:** transparent, muted text; used for Back, Remove and Cancel.
- **Hover / Focus:** primary darkens to Action Blue Dark and its arrow slides 3px right; secondary and quiet take Hover Wash; pressed shifts down 1px; disabled is 45% opacity with a not-allowed cursor. Focus shows a 2px Action Blue outline offset 2px. Transitions are 160ms with an ease-out-expo curve.
- **Link button:** underlined Action Blue text (offset 4px), used for "Try a sample BOM".

### Filters and Chips
- **Filter:** a 32px, 6px-corner button with a label and a muted count; pressed state (`aria-pressed`) uses Action Tint, an Action Blue border, dark blue text and 600 weight.
- **Chip:** the suggested-requirement button in the wizard, 30px tall with a full pill radius and a small blue plus glyph. This is the one pill in the system and it is neutral (white, strong rule border), not a status.

### Inputs / Fields
- **Style:** 40px, 1px strong-rule border, 6px corners, white fill; the search field carries a leading 16px search glyph.
- **Focus:** border becomes Action Blue and a 3px translucent blue glow appears; hover darkens the border to Faint Ink.
- **Error:** text in Risk Red, weight 500, announced with `role="alert"`; no red border treatment. Disabled controls fade to 45%.
- **Radio rows:** a single bordered group with hairline dividers; checked row takes Action Tint Faint.

### Navigation
A 56px sticky white header with a hairline bottom border: a 22px outlined table mark in Action Blue, the bold product name, a bordered "Prototype · mock data" tag, and right-aligned text links. Links are muted, 500 weight, 6px corners; hover and the current page (`aria-current`) use Hover Wash and ink, with the current page at 600. The tag hides under 760px, as does the results link. The three-step stepper (numbered 22px dots joined by 1px connectors) fills Action Blue for the current step, shows a blue check on a tint for completed steps, and lets completed steps be clicked to go back.

### Parametric Results Table (signature)
The defining component. A white table inside an 8px bordered wrap; header cells in Panel Grey, 12px 600 muted labels with sort buttons and a chevron glyph, `aria-sort` on the active column, sticky under the site header. Columns: Line (mono bold ID with a muted reference and location beneath), Part as read (mono, non-breaking tokens), Part number, Lifecycle, Replacements, Issues (right-aligned), and a trailing arrow. Rows are 11px padded with hairline dividers, whole-row clickable and keyboard focusable, hover Hover Wash, selected Action Tint with the arrow turning blue and nudging 2px. Rows enter with a 360ms staggered rise (30ms per row). An empty result shows a bold "No lines match." message with a Clear filters button.

### Status Cell (signature)
An inline icon plus label at 600 weight, coloured by state class (ok, warn, risk, neutral), with an optional 12px muted sub-line beneath explaining why. Glyph vocabulary: filled-outline check (good), half-filled circle (ambiguous), triangle with bar (caution / not recommended), triangle with equals (conflicting), question circle (unknown / undetermined / unresolved), cross circle (failed / incompatible / obsolete / unavailable), dash circle (unsupported / not checked / blocked / not attempted), dot (no problem to report: normally not drawn, because a state that reports nothing renders as its muted word alone, so the rows that do report something keep the weight). "Not recommended for new designs" is abbreviated to NRND with the full label as the sub-line.

### Evidence Drawer (signature)
A 440px bordered panel that opens beside the table, sticky beneath the header and full height. The header (title, sub-line, close and step tools) sticks inside it; the body is divided into sections by hairlines with 700 13px headings. Contents: key-value pairs (96px label column), check lists with per-state glyphs, candidate rows that open a centred comparison dialog with both sides beside each other, callouts on Panel Grey, and evidence items with a mono ID, a 500-weight claim, a muted source, and a labelled amber limit block. Evidence references in text are small mono links on Action Tint Faint that scroll to the item and flash it in Action Tint for 1.4 seconds. It opens with a 240 to 320ms fade and 16px slide and takes focus on its heading.

### Notices and Callouts
Amber-tinted rows (Warn Tint, Warn Rule border, 6px corners) with a leading triangle glyph and optional small action button, used for run-level warnings above the table. The first notice summarises; further notices reveal beneath it. Callouts inside the drawer use Panel Grey with no border.

### Upload Surfaces
The drop zone is a 1.5px dashed border with a 32px Action Blue upload glyph that lifts 3px on hover and turns the border blue. The loaded-file card shows a preview table in mono at 12px with unreadable rows highlighted in Warn Tint, and an amber caption. Running stages are a bordered ordered list with a spinner (2px border, blue top) that becomes a green check; a 4px progress bar fills in Action Blue. Where WebGL is available, the running step shows the factory scene instead: an isometric, toon-shaded parts factory (orthographic camera, 2 to 3 flat tones, dark outlines, neutral objects, Action Blue as the one accent, amber only on at-risk parts), with the stage name, one status line and the same progress bar in a bordered card over its top-left corner.

## Do's and Don'ts

### Do:
- **Do** pair every status with its glyph and its word, and add the state colour last (Verified Green, Caution Amber, Risk Red or Slate Neutral).
- **Do** keep Action Blue (#0b6bcb) for actions, links, focus and selection only.
- **Do** set part numbers, line IDs and evidence IDs in JetBrains Mono, and everything else in Public Sans.
- **Do** separate content with 1px Register Rule hairlines and Panel Grey bands rather than shadows or heavy fills.
- **Do** keep table text at 13px with 11px vertical cell padding, and keep column headers sticky under the 56px header.
- **Do** open evidence beside the row in the 440px drawer at 1100px and wider, and as an overlay with a scrim below that.
- **Do** give every animation an ease-out curve of 120 to 320ms, and honour `prefers-reduced-motion` by collapsing durations.
- **Do** raise touch targets to 44px under 760px.

### Don't:
- **Don't** use colour alone, or a bare dot or icon, to carry a state.
- **Don't** replace the table with KPI tiles, donut charts or coloured pills over a list; the findings live in the parametric table.
- **Don't** use Action Blue to signal a finding, or a state colour to signal an action.
- **Don't** style an unknown, failed or unsupported result quieter than a good one; they are results.
- **Don't** add shadows to surfaces at rest; depth on the page comes from borders and tone.
- **Don't** use uppercase, letter-spaced or eyebrow-style labels; the system is sentence case throughout.
- **Don't** word or style anything as engineering approval; findings assist judgment.
