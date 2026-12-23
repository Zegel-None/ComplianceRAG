/** Offline Blob-to-URL helpers with automatic cleanup and cross-realm jsdom fallback. */

export interface ManagedBlobUrl {
  url: string;
  revoke: () => void;
}

export function extractArtifactIdFromUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  const match = /\/api\/v1\/reader\/artifacts\/([^/?#]+)/.exec(url);
  if (!match?.[1]) return null;
  try {
    return decodeURIComponent(match[1]);
  } catch {
    return match[1];
  }
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

export async function blobToManagedUrl(blob: Blob): Promise<ManagedBlobUrl | null> {
  if (blob.size <= 0) return null;
  if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
    try {
      const url = URL.createObjectURL(blob);
      if (url) {
        return {
          url,
          revoke: () => {
            if (typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(url);
          },
        };
      }
    } catch {
      // Cross-realm Blob in jsdom/undici — fall through to data URL.
    }
  }
  try {
    const bytes = new Uint8Array(await blob.arrayBuffer());
    const mime = blob.type || "application/octet-stream";
    return { url: `data:${mime};base64,${bytesToBase64(bytes)}`, revoke: () => {} };
  } catch {
    return null;
  }
}
