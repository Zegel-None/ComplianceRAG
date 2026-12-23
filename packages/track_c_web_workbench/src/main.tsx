import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createApiClient } from "./api/client";
import { App } from "./App";
import { AppProviders } from "./app/providers";
import { RouterProvider } from "./app/router";
import "./index.css";

// VITE_COMPLIANCE_RAG_API_BASE: origin of the ComplianceRAG service; empty = same origin (served by integration_server).
const client = createApiClient({ baseUrl: import.meta.env.VITE_COMPLIANCE_RAG_API_BASE ?? "" });

const rootEl = document.getElementById("root");
if (!rootEl) throw new Error("#root not found");

createRoot(rootEl).render(
  <StrictMode>
    <RouterProvider>
      <AppProviders client={client}>
        <App />
      </AppProviders>
    </RouterProvider>
  </StrictMode>,
);
