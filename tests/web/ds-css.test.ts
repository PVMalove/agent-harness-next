/* The design system (v3, restyled as v4) shares a page with the stylesheet of the screens that are not moved yet, so
   every class its sheets define starts with ds-: a name that exists in both would silently restyle
   the old screens. */
import { readdirSync, readFileSync, existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, test } from "vitest";

const REPO = resolve(__dirname, "../..");
const STYLES = join(REPO, "harness/console/frontend/src/styles");
/** The legacy screens render inside .ds-main--legacy. A rule of the design system that targets a bare
    element, `*` or a pseudo-class (so it has no ds- class of its own to scope it) must skip that
    region through this zero-specificity guard; otherwise it restyles the old screens (#1091 review). */
const LEGACY_GUARD = ":where(:not(.ds-main--legacy *))";
/** State classes the shell sets on <body> (`nav-open`, `nav-collapsed`): the sheets read them, the old
    stylesheet owns their names. */
const BODY_STATE = new Set(["nav-open", "nav-collapsed"]);
const SHEETS = readdirSync(STYLES).filter((name) => /^ds-.+\.css$/.test(name)).sort();

function selectors(css: string): string[] {
  const clean = css.replace(/\/\*[\s\S]*?\*\//g, "");
  return [...clean.matchAll(/([^{}]+)\{[^{}]*\}/g)]
    .map((m) => m[1]!.trim())
    .filter((selector) => !selector.startsWith("@") && !/^[\d.]+%|^(from|to)$/.test(selector));
}

describe("ds-*.css", () => {
  test("the token sheet exists", () => {
    expect(SHEETS).toContain("ds-tokens.css");
  });

  for (const name of SHEETS) {
    test(`${name}: every class selector starts with ds-`, () => {
      const css = readFileSync(join(STYLES, name), "utf-8");
      const foreign = selectors(css)
        .flatMap((selector) => [...selector.replace(/\[[^\]]*\]/g, "").matchAll(/\.([A-Za-z_][\w-]*)/g)].map((m) => m[1]!))
        .filter((cls) => !cls.startsWith("ds-") && !BODY_STATE.has(cls));
      expect(foreign).toEqual([]);
    });

    test(`${name}: no selector reaches bare elements of the legacy screens`, () => {
      const css = readFileSync(join(STYLES, name), "utf-8");
      const leaking = selectors(css)
        .flatMap((list) => list.split(/,(?![^(]*\))/).map((selector) => selector.trim()))
        .filter((selector) => !selector.includes(LEGACY_GUARD))
        // Scoped by a ds- class other than the root (.ds-md p, .ds-seg button), by an id of the shell
        // (#foot-status) or by the root itself.
        .filter((selector) => !/\.ds-(?!app\b)[\w-]+|#[\w-]+/.test(selector))
        .filter((selector) => !/^:root\b/.test(selector) && !/\.ds-app\s*$/.test(selector) && !/^\.ds-app\s*[:\[]/.test(selector));
      expect(leaking).toEqual([]);
    });

    test(`${name}: every custom property starts with --ds-`, () => {
      const css = readFileSync(join(STYLES, name), "utf-8");
      const foreign = [...css.matchAll(/(?:^|[;{\s])(--[\w-]+)\s*:/g)].map((m) => m[1]!).filter((p) => !p.startsWith("--ds-"));
      expect(foreign).toEqual([]);
    });
  }
});

/** The body of the rule whose selector is exactly `selector` in a ds sheet. */
function ruleBody(name: string, selector: string): string {
  const css = readFileSync(join(STYLES, name), "utf-8").replace(/\/\*[\s\S]*?\*\//g, "");
  return [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => m[1]!.trim() === selector).map((m) => m[2]!).join(";");
}

describe("the unified pill tabs (v4 §2, the Harness and Repo Map reference)", () => {
  test("stay in one row and scroll inside their own block instead of wrapping", () => {
    const pipe = ruleBody("ds-components.css", ".ds-pipe");
    expect(pipe).toMatch(/flex-wrap:\s*nowrap/);
    expect(pipe).toMatch(/overflow-x:\s*auto/);
    expect(pipe).toMatch(/overscroll-behavior-x:\s*contain/);
  });

  test("the selected tab keeps its size and is a filled pill that forced colours keep as an outline", () => {
    const on = ruleBody("ds-components.css", ".ds-pipe-tab.ds-on");
    expect(on).not.toMatch(/font-weight|padding|margin|font-size|border/);
    expect(on).toMatch(/background:\s*var\(--ds-accent\)/);
    expect(on).toMatch(/outline:\s*1px solid transparent/);
  });
});

describe("no left accent stripes (v4 §2)", () => {
  for (const name of SHEETS) {
    test(`${name}: no inset box-shadow stripe and no coloured border-left`, () => {
      const css = readFileSync(join(STYLES, name), "utf-8").replace(/\/\*[\s\S]*?\*\//g, "");
      expect(css).not.toMatch(/box-shadow:[^;]*inset/);
      expect([...css.matchAll(/border-left(?:-color)?:\s*([^;]+)/g)].map((m) => m[1]!).filter((v) => !/^(0|none)$|var\(--ds-line\)/.test(v.trim()))).toEqual([]);
    });
  }
});

test("docs/README.md links the web console RFCs and the files exist", () => {
  const readme = readFileSync(join(REPO, "docs/README.md"), "utf-8");
  for (const rfc of ["web-console-v3.md", "web-console-v4.md"]) {
    expect(readme).toContain(`(./rfc/${rfc})`);
    expect(existsSync(join(REPO, `docs/rfc/${rfc}`))).toBe(true);
  }
});
