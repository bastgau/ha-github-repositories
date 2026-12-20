# Brand assets

Sources and tooling for the integration's brand images. The images Home Assistant
serves live in `custom_components/github_repositories/brand/` (PNG only); the SVG sources
of the chosen design live in `docs/brand/source/`.

- `render.cjs` — SVG → PNG set (`NODE_PATH=$(npm root -g) node render.cjs <dir>`, needs Playwright).
- `preview.py` — light/dark comparison sheet of several proposals (needs Pillow).

Produced by the `ha-webdesigner` agent (`.claude/agents/ha-webdesigner.md`), which creates
`docs/brand/source/` for the design the user picks.

## Chosen design: "Pulse"

A stack of repository cards with a pulse line on the front card: monitoring the activity and
the GitHub Actions status of every repository. Chosen by the user among three proposals
(branches, dashboard grid, pulse) in December 2026.

- Background tile: linear gradient orange `#FB923C` → raspberry `#E11D48`.
- Cards: white; the two back cards are translucent (55 % and 80 % opacity).
- Pulse line: raspberry `#E11D48`.
- Wordmark: Inter, "GitHub" weight 500 and "Repositories" weight 700, `#1F2937` on light
  backgrounds (`logo.svg`), white on dark backgrounds (`logo-dark.svg`).
- Colours chosen by the designer, not taken from GitHub or Home Assistant; the mark is original
  (no GitHub logo or Octocat).

Shipped in `custom_components/github_repositories/brand/`: `icon`, `logo` and `dark_logo`, each
with its `@2x`. No `dark_icon`: the icon sits on its own coloured tile and reads on both
backgrounds (Home Assistant falls back to `icon`).

To change it: edit the SVGs in `source/`, render them with `render.cjs`, and copy the PNGs.
