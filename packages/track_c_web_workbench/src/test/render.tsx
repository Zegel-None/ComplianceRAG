import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { createApiClient } from "../api/client";
import { AppProviders } from "../app/providers";
import { RouterProvider } from "../app/router";
import { createFakeServer, type FakeServer } from "./fakeServer";

/** Render a UI subtree against a fresh fake server at the given workbench URL. */
export function renderWithServer(ui: ReactElement, opts: { url?: string; server?: FakeServer } = {}) {
  const server = opts.server ?? createFakeServer();
  window.history.replaceState(null, "", opts.url ?? "/workbench/");
  const client = createApiClient({ baseUrl: "", fetchImpl: server.fetch });
  const utils = render(
    <RouterProvider>
      <AppProviders client={client}>{ui}</AppProviders>
    </RouterProvider>,
  );
  return { ...utils, server, client };
}
