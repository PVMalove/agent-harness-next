/* Owner decision 2026-11-11: error and warning text stay readable (WCAG 2.1 AA, 1.4.3) on every
 * surface of the mockup palette, and the active menu item is highlighted in the blue range. Every
 * token is light-dark(light, dark): each contrast holds in both themes (web UX review of #1296). */
import { readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, test } from "vitest";

const MOCKUP_CSS = readFileSync(
  join(resolve(__dirname, "../.."), "harness/console/frontend/legacy/execution-console.css"),
  "utf-8",
);

type Theme = "light" | "dark";
const THEMES: readonly Theme[] = ["light", "dark"];

/** The colour of a value in one theme: light-dark(light, dark) picks its side, a hex stays. */
function inTheme(value: string, theme: Theme): string {
  const pair = /^light-dark\(\s*([^,]+?)\s*,\s*([^)]+?)\s*\)$/.exec(value.trim());
  return pair ? pair[theme === "light" ? 1 : 2] : value.trim();
}

function rootTokens(css: string, theme: Theme = "dark"): Record<string, string> {
  const root = /:root\s*\{([^}]*)\}/.exec(css.replace(/\/\*[\s\S]*?\*\//g, ""))?.[1] ?? "";
  return Object.fromEntries(
    [...root.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((match) => [match[1], inTheme(match[2], theme)]),
  );
}

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16) / 255);
  const [r, g, b] = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const SURFACES = ["bg", "surface", "panel", "row", "sel"];
const DS_CSS = readFileSync(join(resolve(__dirname, "../.."), "harness/console/frontend/src/styles/ds-tokens.css"), "utf-8");

describe.each(THEMES)("the mockup palette, %s theme", (theme) => {
  const tokens = rootTokens(MOCKUP_CSS, theme);
  for (const tone of ["err", "warn", "ok", "primary", "muted"]) {
    for (const surface of SURFACES) {
      test(`--${tone} text reaches 4.5:1 on --${surface}`, () => {
        expect(contrast(tokens[tone]!, tokens[surface]!)).toBeGreaterThanOrEqual(4.5);
      });
    }
  }

  test("the active menu icon sits on a blue background, not the brown-red #4d352c", () => {
    const rule = /nav a\[aria-current="page"\] \.nav-icon \{([^}]*)\}/.exec(MOCKUP_CSS)?.[1] ?? "";
    const value = /background:\s*([^;]+)/i.exec(rule)?.[1] ?? "";
    const side = inTheme(value, theme);
    const background = side.startsWith("var(--") ? tokens[side.slice(6, -1)]! : side;
    expect(background).toMatch(/^#[0-9a-f]{6}$/i);
    expect(background.toLowerCase()).not.toBe("#4d352c");
    const [r, g, b] = [1, 3, 5].map((start) => parseInt(background.slice(start, start + 2), 16));
    expect(b).toBeGreaterThan(r);
    expect(b).toBeGreaterThanOrEqual(g);
    expect(contrast(tokens.selfg!, background)).toBeGreaterThanOrEqual(4.5);
  });
});

describe.each(THEMES)("the design system v4 palette, %s theme", (theme) => {
  const ds = rootTokens(DS_CSS, theme);
  for (const tone of ["ds-ok", "ds-warn", "ds-err", "ds-muted", "ds-faint", "ds-accent"]) {
    for (const surface of ["ds-bg", "ds-surface", "ds-raised", "ds-rail"]) {
      test(`--${tone} text reaches 4.5:1 on --${surface}`, () => {
        expect(contrast(ds[tone]!, ds[surface]!)).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
  for (const tone of ["ds-syn-key", "ds-syn-str", "ds-syn-num", "ds-syn-bool"]) {
    for (const surface of ["ds-surface", "ds-raised"]) {
      test(`JSON --${tone} reaches 4.5:1 on --${surface}`, () => {
        expect(contrast(ds[tone]!, ds[surface]!)).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
  for (const [tone, surface] of [["ds-ok", "ds-ok-bg"], ["ds-warn", "ds-warn-bg"], ["ds-err", "ds-err-bg"], ["ds-accent", "ds-accent-bg"]] as const) {
    test(`--${tone} on its own tint --${surface} reaches 4.5:1`, () => {
      expect(contrast(ds[tone]!, ds[surface]!)).toBeGreaterThanOrEqual(4.5);
    });
  }
  // A selected or hovered row keeps its secondary text readable (review of the v3 mockup, 2026-11-16).
  for (const tone of ["ds-muted", "ds-faint", "ds-accent"]) {
    for (const surface of ["ds-accent-bg", "ds-hover"]) {
      test(`--${tone} text reaches 4.5:1 on the row background --${surface}`, () => {
        expect(contrast(ds[tone]!, ds[surface]!)).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
  // The border of a field or a switch track is a non-text control edge: 3:1 (WCAG 1.4.11).
  for (const surface of ["ds-bg", "ds-surface", "ds-raised"]) {
    test(`the control border --ds-control reaches 3:1 on --${surface}`, () => {
      expect(contrast(ds["ds-control"]!, ds[surface]!)).toBeGreaterThanOrEqual(3);
    });
  }
});

/* Design v4 «B3 Soft Bento Float + 5% Точки» (docs/rfc/web-console-v4.md §2): the stone canvas,
 * white islands and raised nested blocks of the spec, the ink as the accent (a black pill on the
 * light theme, a bone pill on the dark one) and the pinpoint dot hues of the 5% colour budget. */
describe("the B3 palette of design v4", () => {
  const SPEC: Record<string, [string, string]> = {
    "ds-bg": ["#ecebe6", "#131413"],
    "ds-surface": ["#ffffff", "#1c1d1b"],
    "ds-raised": ["#f5f4ef", "#242523"],
    "ds-fg": ["#161717", "#f1f0ec"],
    "ds-dot-ok": ["#2e7353", "#68b891"],
    "ds-dot-warn": ["#ad7313", "#d9ac59"],
    "ds-dot-err": ["#bd442e", "#df725a"],
  };
  for (const [token, [light, dark]] of Object.entries(SPEC)) {
    test(`--${token} is ${light} light and ${dark} dark`, () => {
      expect(rootTokens(DS_CSS, "light")[token]!.toLowerCase()).toBe(light);
      expect(rootTokens(DS_CSS, "dark")[token]!.toLowerCase()).toBe(dark);
    });
  }

  test("the active step pulses in one orange, #e86c1f, in both themes", () => {
    expect(rootTokens(DS_CSS, "light")["ds-dot-live"]).toBe("#e86c1f");
    expect(rootTokens(DS_CSS, "dark")["ds-dot-live"]).toBe("#e86c1f");
  });

  for (const theme of THEMES) {
    test(`the accent is the ink of the ${theme} theme and its text reaches 4.5:1`, () => {
      const ds = rootTokens(DS_CSS, theme);
      expect(contrast(ds["ds-on-accent"]!, ds["ds-accent"]!)).toBeGreaterThanOrEqual(4.5);
      const [r, g, b] = [1, 3, 5].map((start) => parseInt(ds["ds-accent"]!.slice(start, start + 2), 16));
      expect(Math.max(r!, g!, b!) - Math.min(r!, g!, b!)).toBeLessThanOrEqual(12);
    });
  }
});
