/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_AIRA_API_URL?: string
  readonly VITE_AIRA_BRIDGE_TOKEN?: string
}

interface ImportMeta { readonly env: ImportMetaEnv }
