import type { Book, Chapter, Job, ProviderStatus, Segment, VoiceProfile } from "./types";

export const API_BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8765/api";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail ?? `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export const api = {
  books: () => request<Book[]>("/books"),
  importBook: (file: File) => {
    const body = new FormData();
    body.append("epub", file);
    return request<Book>("/books/import", { method: "POST", body });
  },
  chapters: (bookId: string) => request<Chapter[]>(`/books/${bookId}/chapters`),
  segments: (bookId: string, chapterId?: string) =>
    request<Segment[]>(
      `/books/${bookId}/segments${chapterId ? `?chapter_id=${encodeURIComponent(chapterId)}` : ""}`,
    ),
  updateSegment: (segment: Segment, changes: Partial<Segment>) =>
    request<Segment>(`/segments/${segment.segment_id}?book_id=${segment.book_id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(changes),
    }),
  voices: () => request<VoiceProfile[]>("/voice-profiles"),
  createMockNarrator: () =>
    request<VoiceProfile>("/voice-profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        character_name: "旁白",
        display_name: "MVP 测试旁白",
        language: "zh-CN",
        source_type: "synthetic_mock",
        tts_provider: "mock",
        model_version: "1.0",
      }),
    }),
  analyze: (bookId: string) =>
    request<Job>(`/books/${bookId}/analyze`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force: false }),
    }),
  generateSegment: (segment: Segment, voiceId: string) =>
    request<Job>(`/segments/${segment.segment_id}/generate?book_id=${segment.book_id}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice_profile_id: voiceId, force: false }),
    }),
  generateBook: (bookId: string, voiceId: string) =>
    request<Job>(`/books/${bookId}/generate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice_profile_id: voiceId, force: false }),
    }),
  exportBook: (bookId: string) =>
    request<Job>(`/books/${bookId}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ package_type: "nvaudio" }),
    }),
  job: (jobId: string) => request<Job>(`/jobs/${jobId}`),
  providers: () =>
    request<{ active_tts: string; providers: ProviderStatus[] }>("/providers/status"),
};

