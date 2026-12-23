/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_RAG8_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
