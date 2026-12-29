/* The menu icons of the v4 design (docs/rfc/web-console-v4.html, its 13-item menu, and the
   Review benchmark scales): one
   24px grid, stroke 1.8. The theme icons are the sun and the crescent of the sidebar footer. */
import type { ReactElement } from "react";

const NAV_PATHS: Readonly<Record<string, ReactElement>> = {
  "": <path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z" />,
  diagnostics: <path d="M3 12h4l2.5-6 4 12 2.5-6H21" />,
  "update-harness": <path d="M21 12a9 9 0 1 1-2.6-6.4M21 4v5h-5" />,
  "open-project": <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
  board: (
    <>
      <rect x="3" y="4" width="5" height="16" rx="1.5" />
      <rect x="10" y="4" width="5" height="11" rx="1.5" />
      <rect x="17" y="4" width="4" height="14" rx="1.5" />
    </>
  ),
  "agent-activity": <path d="M4 7h16M4 12h12M4 17h8" />,
  orchestration: (
    <>
      <circle cx="6" cy="6" r="2.5" />
      <circle cx="18" cy="6" r="2.5" />
      <circle cx="12" cy="18" r="2.5" />
      <path d="M8 7.5 11 15.5M16 7.5 13 15.5" />
    </>
  ),
  reports: (
    <>
      <path d="M6 3h9l4 4v14H6z" />
      <path d="M15 3v4h4M9 12h6M9 16h4" />
    </>
  ),
  harness: <path d="M12 3 4 7v10l8 4 8-4V7z" />,
  "repo-map": <path d="M3 6l6-2 6 2 6-2v14l-6 2-6-2-6 2z" />,
  fmea: (
    <>
      <path d="M12 3 4 6.5v5.5c0 4.6 3.4 8.2 8 9.5 4.6-1.3 8-4.9 8-9.5V6.5L12 3Z" />
      <path d="M12 8.5v4.5M12 16h.01" />
    </>
  ),
  "review-benchmark": (
    <>
      <path d="M12 4v16M8 20h8M5 7h14" />
      <path d="M5 7 2.5 13a2.7 2.7 0 0 0 5 0zM19 7l-2.5 6a2.7 2.7 0 0 0 5 0z" />
    </>
  ),
  configuration: (
    <>
      <path d="M4 7h16M4 17h16" />
      <circle cx="9" cy="7" r="2" />
      <circle cx="15" cy="17" r="2" />
    </>
  ),
  help: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M9.5 9.5a2.5 2.5 0 0 1 4.8.8c0 1.7-2.3 2-2.3 3.4M12 17h.01" />
    </>
  ),
};

/** The menu icon of a route, the mockup's own drawing. */
export function NavIcon({ route }: { route: string }) {
  return (
    <svg className="ds-nav-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
      {NAV_PATHS[route] ?? NAV_PATHS[""]}
    </svg>
  );
}

/** The sun of the light theme and the crescent of the dark one. */
export function ThemeIcon({ dark }: { dark: boolean }) {
  return (
    <svg
      className="ds-theme-svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.9"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      data-theme-icon={dark ? "moon" : "sun"}
    >
      {dark ? (
        <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
      ) : (
        <>
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
        </>
      )}
    </svg>
  );
}

export function SearchIcon() {
  return (
    <svg className="ds-ic-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <circle cx="11" cy="11" r="7" />
      <path d="M21 21l-4.3-4.3" />
    </svg>
  );
}

export function ChevronDown() {
  return (
    <svg className="ds-grp-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}
