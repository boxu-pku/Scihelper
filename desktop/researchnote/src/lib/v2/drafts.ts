import { del, get, set } from 'idb-keyval';

export interface WritingDraft {
  documentId: string;
  title: string;
  content: string;
  baseRevisionId: string;
  savedAt: string;
}

const memoryFallback = new Map<string, WritingDraft>();
const keyFor = (documentId: string) => `researchapp:v2:writing-draft:${documentId}`;

export async function readWritingDraft(documentId: string): Promise<WritingDraft | undefined> {
  const key = keyFor(documentId);
  try {
    return (await get<WritingDraft>(key)) ?? memoryFallback.get(key);
  } catch {
    return memoryFallback.get(key);
  }
}

export async function writeWritingDraft(draft: WritingDraft): Promise<void> {
  const key = keyFor(draft.documentId);
  memoryFallback.set(key, draft);
  try {
    await set(key, draft);
  } catch {
    // Browsers may deny IndexedDB in private/restricted contexts. The in-memory
    // copy preserves the current session while the UI reports draft status.
  }
}

export async function removeWritingDraft(documentId: string): Promise<void> {
  const key = keyFor(documentId);
  memoryFallback.delete(key);
  try {
    await del(key);
  } catch {
    // See writeWritingDraft: lack of IndexedDB must not block server saves.
  }
}

export async function sha256(value: string): Promise<string> {
  if (globalThis.crypto?.subtle) {
    const bytes = new TextEncoder().encode(value);
    const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes);
    return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
  }
  // Only used in non-browser test environments. This hash is deliberately
  // namespaced so it can never be mistaken for a server SHA-256 revision hash.
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return `test-fnv-${(hash >>> 0).toString(16)}`;
}

