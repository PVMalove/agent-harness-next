/* Hash routes: the static build needs no server-side fallback (ADR 0029). */
import { useState } from "react";
import type { ReactElement } from "react";
import { createHashRouter, Navigate, Outlet, RouterProvider, useLocation } from "react-router";
import { AppShell } from "./AppShell";
import { ConnectionBanner, ConnectionChip, ConnectionPage, showsConnectionPage } from "./ConnectionViews";
import { HIDDEN_ROUTES, NAV_ITEMS } from "./navigation";
import { AgentActivity } from "./routes/AgentActivity";
import { Configuration } from "./routes/Configuration";
import { ContainerRoute } from "./routes/ContainerRoute";
import { Diagnostics } from "./routes/Diagnostics";
import { Fmea } from "./routes/Fmea";
import { Harness } from "./routes/Harness";
import { Publish } from "./routes/Publish";
import { Help } from "./routes/Help";
import { Home } from "./routes/Home";
import { OpenProject } from "./routes/OpenProject";
import { Orchestration } from "./routes/Orchestration";
import { Placeholder } from "./routes/Placeholder";
import { RepoMap } from "./routes/RepoMap";
import { Recovery } from "./routes/Recovery";
import { Reports } from "./routes/Reports";
import { ReviewBenchmark } from "./routes/ReviewBenchmark";
import { TaskBoard } from "./routes/TaskBoard";
import { UpdateHarness } from "./routes/UpdateHarness";
import { ConsoleProvider, useConsole } from "./useConsole";
import type { ConsoleClient } from "./ws/client";

function Layout() {
  const { state } = useConsole();
  const route = useLocation().pathname.replace(/^\/+/, "").split("/")[0] ?? "";
  const connectionPage = showsConnectionPage(state.status, route);
  return (
    <AppShell chip={<ConnectionChip />} banner={<ConnectionBanner />} connectionPage={connectionPage}>
      {connectionPage ? <ConnectionPage /> : <Outlet />}
    </AppShell>
  );
}

/** The sections the web console shows; the others are placeholders. */
const ROUTES: Readonly<Record<string, ReactElement>> = {
  board: <TaskBoard />,
  "repo-map": <RepoMap />,
  diagnostics: <Diagnostics />,
  fmea: <Fmea />,
  "review-benchmark": <ReviewBenchmark />,
  harness: <Harness />,
  reports: <Reports />,
  recovery: <Recovery />,
  "container-route": <ContainerRoute />,
  "agent-activity": <AgentActivity />,
  orchestration: <Orchestration />,
  publish: <Publish />,
  "open-project": <OpenProject />,
  "update-harness": <UpdateHarness />,
  configuration: <Configuration />,
  help: <Help />,
};

export function createRouter() {
  return createHashRouter([
    {
      path: "/",
      element: <Layout />,
      children: [
        ...NAV_ITEMS.map((item) =>
          item.route
            ? { path: item.route, element: ROUTES[item.route] ?? <Placeholder section={item.section} /> }
            : { index: true, element: <Home /> },
        ),
        ...Object.keys(HIDDEN_ROUTES).map((route) => ({
          path: route,
          element: ROUTES[route] ?? <Placeholder section="Orchestration" />,
        })),
        { path: "*", element: <Navigate to="/" replace /> },
      ],
    },
  ]);
}

/** The app over the page's own console server, or over `client` in tests. */
export function App({ client }: { client?: ConsoleClient }) {
  const [router] = useState(createRouter);
  return (
    <ConsoleProvider client={client}>
      <RouterProvider router={router} />
    </ConsoleProvider>
  );
}
