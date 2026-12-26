---
name: "Mavio — AI-Native Marketing Workspace"
description: "Clean, high-clarity SaaS design system for Mavio (Marketing, Automation, Vision, Intelligence, Optimization) built on Geist typography, Electric Indigo accents, and a 4px spacing grid."
---

## Overview

Mavio ("Your AI marketing teammate") is an AI-native marketing automation workspace for startup founders, SaaS companies, small businesses, solo entrepreneurs, and small marketing teams. The interface makes complex marketing operations—product intelligence, strategy, weekly plans, task execution, content drafts, human approvals, and performance reporting—simple, transparent, and manageable.

The visual direction draws on the clarity and precision of Linear, Attio, and Notion without copying their interfaces:
- **Clean and minimal:** Generous breathing room, crisp 1px borders, and restrained elevation.
- **Strong visual hierarchy:** Clear typographic contrast using Geist and disciplined information density.
- **Functional rather than decorative:** No excessive gradients, glassmorphism, oversized cards, unnecessary illustrations, decorative AI sparkles, or generic dashboard templates.
- **Transparent AI agency:** Every agent state (Idle, Analyzing, Planning, Working, Waiting for approval, Scheduled, Completed, Paused, Failed) is explicit, inspectable, and controllable.
- **MVP scope:** Initial channel integration is Telegram. Future channels (Instagram, LinkedIn, email, SEO) must never be presented as currently functional.

## Colors

Electric Indigo (`#6366F1`) anchors Mavio's brand identity and is used intentionally for primary actions, selected navigation, and meaningful AI-related elements. Interactive primary fills use `#4F46E5` in light mode (with `#FFFFFF` text) and `#818CF8` in dark mode (with `#101014` text) to guarantee WCAG AA contrast, while `#6366F1` is preserved as the core `electric-indigo` brand token.

- **Brand & Accent:** `electric-indigo` (`#6366F1`), `primary-hover` (`#4F46E5`), `primary-soft` (`#E0E7FF`), `accent` (`#818CF8`).
- **Light Theme:** Cool-neutral canvas (`#F8F9FC`), crisp white surfaces (`#FFFFFF`), subtle zinc borders (`#E4E4E7`), and high-contrast zinc ink (`#18181B`, `#52525B`, `#71717A`).
- **Dark Theme:** Deep obsidian canvas (`#101014`), layered surface (`#18181F`) and elevated surface (`#22222B`), subtle dark borders (`#2B2B35`), and balanced light ink (`#F4F4F5`, `#A1A1AA`).
- **Semantic:** `success` (`#16A34A`), `warning` (`#D97706`), `error` (`#DC2626`), `info` (`#2563EB`) — strictly for state communication, never decorative.

```yaml
colors:
  electric-indigo: "#6366F1"
  primary-hover: "#4F46E5"
  primary-soft: "#E0E7FF"
  accent: "#818CF8"
  success: "#16A34A"
  warning: "#D97706"
  error: "#DC2626"
  info: "#2563EB"
  light:
    primary: "#4F46E5"
    on-primary: "#FFFFFF"
    primary-container: "#E0E7FF"
    on-primary-container: "#312E81"
    background: "#F8F9FC"
    on-background: "#18181B"
    surface: "#FFFFFF"
    on-surface: "#18181B"
    surface-elevated: "#FFFFFF"
    on-surface-elevated: "#18181B"
    border: "#E4E4E7"
    text-primary: "#18181B"
    text-secondary: "#52525B"
    text-muted: "#71717A"
    success-container: "#DCFCE7"
    on-success-container: "#14532D"
    warning-container: "#FEF3C7"
    on-warning-container: "#78350F"
    error-container: "#FEE2E2"
    on-error-container: "#7F1D1D"
    info-container: "#DBEAFE"
    on-info-container: "#1E3A8A"
  dark:
    primary: "#818CF8"
    on-primary: "#101014"
    primary-container: "#312E81"
    on-primary-container: "#E0E7FF"
    background: "#101014"
    on-background: "#F4F4F5"
    surface: "#18181F"
    on-surface: "#F4F4F5"
    surface-elevated: "#22222B"
    on-surface-elevated: "#F4F4F5"
    border: "#2B2B35"
    text-primary: "#F4F4F5"
    text-secondary: "#A1A1AA"
    text-muted: "#71717A"
    success-container: "#14532D"
    on-success-container: "#DCFCE7"
    warning-container: "#78350F"
    on-warning-container: "#FEF3C7"
    error-container: "#7F1D1D"
    on-error-container: "#FEE2E2"
    info-container: "#1E3A8A"
    on-info-container: "#DBEAFE"
```

## Typography

Mavio uses **Geist** across all UI copy and **Geist Mono** for tokens, code snippets, and tabular identifiers. Numeric metrics, dates, and table columns use `tabular-nums` for vertical alignment.

- **Page headings:** `28px` (`page-title`)
- **Section headings:** `18px–20px` (`section-lg` / `section-md`)
- **Card headings:** `14px–16px` (`card-lg` / `card-md`)
- **Body text:** `14px` (`body-md`)
- **Supporting text:** `12px–13px` (`label-md` / `caption-sm`)

Icons: Lucide

```yaml
typography:
  page-title:
    fontFamily: "Geist"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 36px
    letterSpacing: -0.5px
  section-lg:
    fontFamily: "Geist"
    fontSize: 20px
    fontWeight: 600
    lineHeight: 28px
    letterSpacing: -0.25px
  section-md:
    fontFamily: "Geist"
    fontSize: 18px
    fontWeight: 600
    lineHeight: 26px
    letterSpacing: -0.2px
  card-lg:
    fontFamily: "Geist"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 24px
    letterSpacing: -0.1px
  card-md:
    fontFamily: "Geist"
    fontSize: 14px
    fontWeight: 600
    lineHeight: 20px
    letterSpacing: 0px
  body-md:
    fontFamily: "Geist"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 22px
    letterSpacing: 0px
  label-md:
    fontFamily: "Geist"
    fontSize: 13px
    fontWeight: 500
    lineHeight: 18px
    letterSpacing: 0px
  caption-sm:
    fontFamily: "Geist"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 16px
    letterSpacing: 0px
  mono-sm:
    fontFamily: "Geist Mono"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 18px
    letterSpacing: 0px
```

## Layout & Spacing

Mavio is a desktop-first SaaS workspace built on a strict **4px spacing grid** with a persistent navigation sidebar (`240px` expanded, `64px` collapsed) and a clean fluid main content area (`max-width: 1280px`). Standard interactive controls (buttons, inputs, selects) maintain a `36px`–`40px` height.

```yaml
spacing:
  unit-1: 4px
  unit-2: 8px
  unit-3: 12px
  unit-4: 16px
  unit-5: 20px
  unit-6: 24px
  unit-8: 32px
  unit-10: 40px
  unit-12: 48px
  sidebar-expanded: 240px
  sidebar-collapsed: 64px
```

## Elevation & Depth

Hierarchy relies on crisp `1px` borders (`#E4E4E7` in light mode, `#2B2B35` in dark mode) and subtle surface stepping (`#F8F9FC` → `#FFFFFF` in light; `#101014` → `#18181F` → `#22222B` in dark). Shadows are minimal and reserved strictly for floating popovers, dropdowns, and dialogs (`0 4px 16px -2px rgba(24, 24, 27, 0.08)`). Glassmorphism and heavy drop shadows are forbidden.

## Shapes

Mavio uses restrained, consistent corner radii aligned with shadcn/ui conventions: `12px` for cards and dialogs, `8px` for inputs, buttons, and sidebar navigation items, and `9999px` for status pills and avatars.

```yaml
rounded:
  sm: 4px
  DEFAULT: 8px
  md: 8px
  lg: 12px
  full: 9999px
```

## Motion & Micro-interaction

Transitions are crisp, purposeful, and never decorative. Interactive controls respond within `120ms`; dialogs and drawers enter smoothly in `200ms`. Only `opacity`, `transform`, `background-color`, and `border-color` are animated. Respect `prefers-reduced-motion`.

```yaml
motion:
  control-hover:
    duration: 120ms
    delay: 0ms
    timingFunction: ease-out
  surface-enter:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-exit:
    duration: 150ms
    delay: 0ms
    timingFunction: cubic-bezier(0.3, 0, 1, 1)
```

## Voice & Content Strategy

- **Tone:** Intelligent, friendly, proactive, trustworthy, and plain-spoken. Approachable without being childish or cartoonish.
- **Capitalisation:** Sentence case for headings, buttons, labels, and navigation items.
- **Transparency:** Never imply an AI action succeeded unless execution status confirms it. Clearly distinguish AI recommendations, drafts, scheduled actions, and completed actions.
- **Action labels:** Use clear verb phrases (`Approve & Schedule`, `Generate Weekly Plan`, `Connect Telegram`) rather than generic `Submit` or `OK`.
- **Demonstration metrics:** Label any sample or placeholder analytics clearly as demonstration data.

## Components

Component implementations live as individual HTML sticker sheet files in
`components/`. Each file contains the canonical, styled HTML components with
`<!-- COMPONENT: name -->` comment markers. Read each file before use.

- **Badge** → `@components/badge.html` — `badge-numeric`, `badge-dot`
- **Button** → `@components/button.html` — `button-primary`, `button-icon`, `button-with-icon`
- **Card** → `@components/card.html` — `card-elevated`, `card-action`, `card-interactive`, `card-interactive-2`
- **Input Field** → `@components/input-field.html` — `input-field-text`, `input-field-icon`
- **Modal** → `@components/modal.html` — `modal-standard`, `modal-alert`, `modal-drawer`
- **Table** → `@components/table.html` — `table-standard`, `table-interactive`, `table-selectable`

## Do's and Don'ts

- **Do** preserve the attached Mavio logo (`uploads/mavio-orbit-logo-fc9bc0.png`) with its original identity and proportions.
- **Do** use Lucide icons consistently across navigation, actions, and status indicators.
- **Do** communicate all 9 agent states explicitly: `Idle`, `Analyzing`, `Planning`, `Working`, `Waiting for approval`, `Scheduled`, `Completed`, `Paused`, `Failed`.
- **Don't** use excessive gradients, glassmorphism, neon glows, oversized cards, decorative AI sparkles, or generic dashboard templates.
- **Don't** present future channels (Instagram, LinkedIn, email, SEO) as active or functional in the MVP.
