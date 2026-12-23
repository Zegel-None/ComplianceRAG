/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_COMPLIANCE_RAG_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
