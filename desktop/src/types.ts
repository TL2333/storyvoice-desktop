export type Book = {
  id: string;
  title: string;
  author: string | null;
  source_filename: string;
  source_epub_sha256: string;
  content_fingerprint: string;
  status: string;
  created_at: string;
};

export type Chapter = {
  id: string;
  chapter_id: string;
  sequence: number;
  title: string;
  href: string;
  segment_count: number;
};

export type Segment = {
  id: string;
  book_id: string;
  segment_id: string;
  sequence: number;
  text: string;
  segment_type: string;
  speaker_id: string | null;
  emotion: string;
  emotion_intensity: number;
  speed: number;
  pause_before_ms: number;
  pause_after_ms: number;
  confidence: number;
  review_required: boolean;
};

export type VoiceProfile = {
  id: string;
  display_name: string;
  character_name: string;
  tts_provider: string;
  source_type: string;
  authorization_confirmed: boolean;
  samples: VoiceSample[];
};

export type VoiceSample = {
  id: string;
  source_filename: string;
  source_sha256: string;
  processed_path: string;
  reference_transcript: string;
  language: string;
  emotion: string;
  duration_ms: number | null;
  sample_rate: number | null;
  authorization_confirmed: boolean;
  authorization_note: string | null;
  qc_status: string;
};

export type Job = {
  id: string;
  job_type: string;
  status: string;
  progress: number;
  result_json: Record<string, unknown>;
  error_message: string | null;
};

export type ProviderStatus = {
  name: string;
  available: boolean;
  loaded: boolean;
  version: string;
  device: string;
  detail: string;
  status?: string;
};

export type ExportPreflight = {
  book_id: string;
  book_title: string;
  chapter_count: number;
  segment_count: number;
  audio_count: number;
  duration_ms: number;
  estimated_size: number;
  missing_audio_count: number;
  qc_failed_count: number;
  review_required_count: number;
  allow_export: boolean;
  errors: string[];
  warnings: string[];
};
