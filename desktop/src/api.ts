import type {
  Book,
  Chapter,
  ExportPreflight,
  Job,
  ProviderStatus,
  Segment,
  VoiceProfile,
  VoiceSample,
} from "./types";

const configuredApiBase = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:8765/api";
const apiUrl = new URL(configuredApiBase);
if (apiUrl.protocol !== "http:" || apiUrl.hostname !== "127.0.0.1") {
  throw new Error("StoryVoice desktop sidecar API must use http://127.0.0.1");
}
export const API_BASE = configuredApiBase.replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(payload.detail ?? `HTTP ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export const api = {
  health: () => request<{ status: string; service: string; tts_provider: string }>("/health"),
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
  createCosyVoice: (displayName: string, authorizationNote: string) =>
    request<VoiceProfile>("/voice-profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        character_name: displayName,
        display_name: displayName,
        language: "zh-CN",
        source_type: "authorized_audio",
        authorization_confirmed: true,
        authorization_note: authorizationNote,
        tts_provider: "cosyvoice2",
        model_version: "local",
      }),
    }),
  createCosyVoiceWithSample: (
    displayName: string,
    file: File,
    transcript: string,
    authorizationNote: string,
  ) => {
    const body = new FormData();
    body.append("audio", file);
    body.append("display_name", displayName);
    body.append("reference_transcript", transcript);
    body.append("language", "zh-CN");
    body.append("emotion", "neutral");
    body.append("authorization_confirmed", "true");
    body.append("authorization_note", authorizationNote);
    return request<VoiceProfile>("/voice-profiles/import", { method: "POST", body });
  },
  importVoiceSample: (
    voiceId: string,
    file: File,
    transcript: string,
    authorizationNote: string,
  ) => {
    const body = new FormData();
    body.append("audio", file);
    body.append("reference_transcript", transcript);
    body.append("language", "zh-CN");
    body.append("emotion", "neutral");
    body.append("authorization_confirmed", "true");
    body.append("authorization_note", authorizationNote);
    return request<VoiceSample>(`/voice-profiles/${voiceId}/samples`, { method: "POST", body });
  },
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
  exportPreflight: (bookId: string) =>
    request<ExportPreflight>(`/books/${bookId}/export/preflight`),
  exportBook: (bookId: string, outputPath?: string, overwrite = false) =>
    request<Job>(`/books/${bookId}/export`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ package_type: "aibook", output_path: outputPath, overwrite }),
    }),
  job: (jobId: string) => request<Job>(`/jobs/${jobId}`),
  providers: () =>
    request<{ active_tts: string; providers: ProviderStatus[] }>("/providers/status"),
};
