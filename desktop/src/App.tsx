import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, API_BASE } from "./api";
import { useStudio } from "./store";
import type { Segment } from "./types";

const navItems = ["项目", "章节与文本", "人物表", "声音库", "生成队列", "质量检查", "导出", "模型状态", "日志"];

function formatBytes(value: number) {
  if (!value) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const index = Math.min(Math.floor(Math.log(value) / Math.log(1024)), units.length - 1);
  return `${(value / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}

function formatDuration(value: number) {
  const seconds = Math.round(value / 1000);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return `${hours} 小时 ${minutes} 分`;
}

function App() {
  const queryClient = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const voiceFileRef = useRef<HTMLInputElement>(null);
  const [notice, setNotice] = useState("StoryVoice sidecar 启动中…");
  const [activeNav, setActiveNav] = useState("章节与文本");
  const [voiceName, setVoiceName] = useState("我的授权声音");
  const [voiceTranscript, setVoiceTranscript] = useState("");
  const [voiceAuthorizationNote, setVoiceAuthorizationNote] = useState("");
  const [voiceAuthorized, setVoiceAuthorized] = useState(false);
  const [voiceFile, setVoiceFile] = useState<File | null>(null);
  const [exportSubmitting, setExportSubmitting] = useState(false);
  const {
    selectedBookId,
    selectedChapterId,
    selectedVoiceId,
    activeJobId,
    setBook,
    setChapter,
    setVoice,
    setJob,
  } = useStudio();

  const health = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    retry: true,
    retryDelay: (attemptIndex) => Math.min(500 * 2 ** Math.min(attemptIndex, 4), 5_000),
    refetchInterval: ({ state }) => state.data ? 30_000 : false,
  });
  const sidecarReady = health.isSuccess && health.data.status === "ok";
  const books = useQuery({ queryKey: ["books"], queryFn: api.books, enabled: sidecarReady });
  const chapters = useQuery({
    queryKey: ["chapters", selectedBookId],
    queryFn: () => api.chapters(selectedBookId!),
    enabled: sidecarReady && !!selectedBookId,
  });
  const segments = useQuery({
    queryKey: ["segments", selectedBookId, selectedChapterId],
    queryFn: () => api.segments(selectedBookId!, selectedChapterId ?? undefined),
    enabled: sidecarReady && !!selectedBookId,
  });
  const voices = useQuery({ queryKey: ["voices"], queryFn: api.voices, enabled: sidecarReady });
  const providers = useQuery({
    queryKey: ["providers"],
    queryFn: api.providers,
    enabled: sidecarReady,
    refetchInterval: 10_000,
  });
  const exportSummary = useQuery({
    queryKey: ["export-preflight", selectedBookId],
    queryFn: () => api.exportPreflight(selectedBookId!),
    enabled: sidecarReady && !!selectedBookId && activeNav === "导出",
  });
  const job = useQuery({
    queryKey: ["job", activeJobId],
    queryFn: () => api.job(activeJobId!),
    enabled: sidecarReady && !!activeJobId,
    refetchInterval: ({ state }) => {
      const status = state.data?.status;
      return status && ["COMPLETED", "FAILED", "CANCELLED"].includes(status) ? false : 700;
    },
  });

  useEffect(() => {
    if (!sidecarReady) {
      setNotice("StoryVoice sidecar 启动中…");
      return;
    }
    setNotice((current) => current === "StoryVoice sidecar 启动中…" ? "准备就绪" : current);
  }, [sidecarReady]);
  useEffect(() => {
    if (!selectedBookId && books.data?.length) setBook(books.data[0].id);
  }, [books.data, selectedBookId, setBook]);
  useEffect(() => {
    if (!selectedChapterId && chapters.data?.length) setChapter(chapters.data[0].chapter_id);
  }, [chapters.data, selectedChapterId, setChapter]);
  useEffect(() => {
    if (!selectedVoiceId && voices.data?.length) setVoice(voices.data[0].id);
  }, [voices.data, selectedVoiceId, setVoice]);
  useEffect(() => {
    if (!job.data) return;
    if (job.data.status === "FAILED") setNotice(`任务失败：${job.data.error_message}`);
    if (job.data.status === "COMPLETED") {
      setNotice("任务完成");
      void queryClient.invalidateQueries();
    }
  }, [job.data, queryClient]);

  const importMutation = useMutation({
    mutationFn: api.importBook,
    onSuccess: (book) => {
      setBook(book.id);
      setNotice(`已导入《${book.title}》`);
      void queryClient.invalidateQueries({ queryKey: ["books"] });
    },
    onError: (error) => setNotice(error.message),
  });
  const voiceMutation = useMutation({
    mutationFn: api.createMockNarrator,
    onSuccess: (voice) => {
      setVoice(voice.id);
      setNotice("已创建显式 Mock 测试旁白");
      void queryClient.invalidateQueries({ queryKey: ["voices"] });
    },
    onError: (error) => setNotice(error.message),
  });
  const updateMutation = useMutation({
    mutationFn: ({ segment, changes }: { segment: Segment; changes: Partial<Segment> }) =>
      api.updateSegment(segment, changes),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["segments"] }),
    onError: (error) => setNotice(error.message),
  });
  const realVoiceMutation = useMutation({
    mutationFn: async () => {
      if (!voiceAuthorized) throw new Error("请先确认声音授权");
      if (!voiceFile) throw new Error("请选择本地声音样本");
      if (!voiceTranscript.trim()) throw new Error("请填写与样本完全一致的参考文本");
      return api.createCosyVoiceWithSample(
        voiceName.trim() || "我的授权声音",
        voiceFile,
        voiceTranscript.trim(),
        voiceAuthorizationNote,
      );
    },
    onSuccess: (voice) => {
      setVoice(voice.id);
      const sample = voice.samples[0];
      setNotice(sample?.qc_status === "PASSED"
        ? "声音样本已在本机转换并通过质量检查"
        : "声音样本已导入，但 QC 未通过，不会用于真实推理");
      setVoiceFile(null);
      if (voiceFileRef.current) voiceFileRef.current.value = "";
      setVoiceTranscript("");
      setVoiceAuthorizationNote("");
      setVoiceAuthorized(false);
      void queryClient.invalidateQueries({ queryKey: ["voices"] });
    },
    onError: (error) => setNotice(error.message),
  });

  const activeBook = books.data?.find((item) => item.id === selectedBookId);
  const reviewCount = useMemo(
    () => segments.data?.filter((segment) => segment.review_required).length ?? 0,
    [segments.data],
  );
  const jobIsActive = !!activeJobId && (
    !job.data
    || job.data.id !== activeJobId
    || ["QUEUED", "RUNNING", "PAUSED"].includes(job.data.status)
  );

  async function begin(action: () => Promise<{ id: string }>, message: string) {
    try {
      const next = await action();
      setJob(next.id);
      setNotice(message);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : String(error));
    }
  }

  async function beginExport() {
    if (
      !sidecarReady
      || !selectedBookId
      || !exportSummary.data?.allow_export
      || jobIsActive
      || exportSubmitting
    ) return;
    setExportSubmitting(true);
    try {
      let outputPath: string | undefined;
      let overwrite = false;
      if ("__TAURI_INTERNALS__" in window) {
        const { save } = await import("@tauri-apps/plugin-dialog");
        const safeTitle = (activeBook?.title ?? "book").replace(/[<>:"/\\|?*]/g, "_");
        const selected = await save({
          defaultPath: `${safeTitle}.aibook`,
          filters: [{ name: "StoryVoice AI Audiobook", extensions: ["aibook"] }],
        });
        if (!selected) return;
        outputPath = selected;
        overwrite = window.confirm("如果所选位置已有同名文件，是否明确允许覆盖？");
      }
      const next = await api.exportBook(selectedBookId, outputPath, overwrite);
      setJob(next.id);
      setNotice("正在构建并重新验证离线 .aibook");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : String(error));
    } finally {
      setExportSubmitting(false);
    }
  }

  const exportResult = job.data?.job_type === "export_book" && job.data.status === "COMPLETED"
    ? job.data.result_json as { path?: string; sha256?: string; size_bytes?: number }
    : undefined;

  return (
    <div className="studio-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">SV</div>
          <div><strong>StoryVoice</strong><span>离线 AI 有声书工坊</span></div>
        </div>
        <nav>
          {navItems.map((item, index) => (
            <button key={item} className={activeNav === item ? "active" : ""} onClick={() => setActiveNav(item)}>
              <span className="nav-index">{String(index + 1).padStart(2, "0")}</span>{item}
            </button>
          ))}
        </nav>
        <div className="safety-note"><span>授权模式</span>仅处理自有或已获许可的声音与文本</div>
      </aside>

      <main>
        <header className="topbar">
          <div>
            <p className="eyebrow">LOCAL PRODUCTION DESK</p>
            <h1>{activeBook?.title ?? "创建你的第一本有声小说"}</h1>
          </div>
          <div className="top-actions">
            <select disabled={!sidecarReady} value={selectedBookId ?? ""} onChange={(event) => setBook(event.target.value || null)}>
              <option value="">选择项目</option>
              {books.data?.map((book) => <option key={book.id} value={book.id}>{book.title}</option>)}
            </select>
            <input ref={fileRef} hidden type="file" accept=".epub,application/epub+zip" onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) importMutation.mutate(file);
            }} />
            <button className="primary" onClick={() => fileRef.current?.click()} disabled={!sidecarReady || importMutation.isPending}>
              {importMutation.isPending ? "解析中…" : "导入 EPUB"}
            </button>
          </div>
        </header>

        <section className="metrics">
          <article><span>章节</span><strong>{chapters.data?.length ?? 0}</strong><small>按 spine 顺序</small></article>
          <article><span>当前句数</span><strong>{segments.data?.length ?? 0}</strong><small>稳定 segment_id</small></article>
          <article className={reviewCount ? "warn" : ""}><span>待复核</span><strong>{reviewCount}</strong><small>低置信度会阻止批量生成</small></article>
          <article><span>生成引擎</span><strong className="engine">{providers.data?.active_tts ?? "—"}</strong><small>单 GPU Worker</small></article>
        </section>

        {activeNav === "模型状态" ? (
          <section className="panel provider-panel">
            <div className="panel-head"><div><p className="eyebrow">PROVIDER HEALTH</p><h2>模型与服务状态</h2></div></div>
            <div className="provider-grid">{providers.data?.providers.map((provider) => (
              <article key={provider.name}>
                <div><span className={provider.available ? "dot ok" : "dot"} /><strong>{provider.name}</strong></div>
                <p>{provider.status ? `${provider.status} · ` : ""}{provider.detail || provider.version}</p><small>{provider.device} · {provider.loaded ? "已加载" : "未加载"}</small>
              </article>
            ))}</div>
          </section>
        ) : activeNav === "导出" ? (
          <section className="panel export-panel">
            <div className="panel-head">
              <div><p className="eyebrow">OFFLINE DELIVERY</p><h2>导出 AI 有声小说</h2></div>
              <button
                className="export-action"
                disabled={
                  !sidecarReady
                  || !exportSummary.data?.allow_export
                  || jobIsActive
                  || exportSubmitting
                }
                onClick={() => void beginExport()}
              >选择目录并导出 .aibook</button>
            </div>
            {!selectedBookId ? <div className="empty">请先选择一本书。</div> : (
              <div className="export-body">
                <div className="export-summary">
                  <article><span>书名</span><strong>{exportSummary.data?.book_title ?? "检查中…"}</strong></article>
                  <article><span>章节 / 句子</span><strong>{exportSummary.data?.chapter_count ?? 0} / {exportSummary.data?.segment_count ?? 0}</strong></article>
                  <article><span>音频总时长</span><strong>{formatDuration(exportSummary.data?.duration_ms ?? 0)}</strong></article>
                  <article><span>预计大小</span><strong>{formatBytes(exportSummary.data?.estimated_size ?? 0)}</strong></article>
                  <article className={exportSummary.data?.missing_audio_count ? "bad" : ""}><span>缺失音频</span><strong>{exportSummary.data?.missing_audio_count ?? 0}</strong></article>
                  <article className={exportSummary.data?.qc_failed_count ? "bad" : ""}><span>QC 失败</span><strong>{exportSummary.data?.qc_failed_count ?? 0}</strong></article>
                  <article className={exportSummary.data?.review_required_count ? "bad" : ""}><span>待人工审核</span><strong>{exportSummary.data?.review_required_count ?? 0}</strong></article>
                  <article className={exportSummary.data?.allow_export ? "ready" : "bad"}><span>导出许可</span><strong>{exportSummary.data?.allow_export ? "可以导出" : "暂不可导出"}</strong></article>
                </div>
                <div className="export-notes">
                  <h3>完整性检查</h3>
                  {exportSummary.isLoading && <p>正在检查 EPUB、章节音频、时间轴、哈希和 segment_id…</p>}
                  {exportSummary.data?.errors.map((error) => <p className="error" key={error}>× {error}</p>)}
                  {exportSummary.data?.allow_export && <p className="success">✓ 所有资源可封装为独立离线文件</p>}
                  <p>包内只包含 EPUB、章节音频、时间轴和角色数据；不会连接或自动发送到手机。</p>
                </div>
                {exportResult?.path && (
                  <div className="export-result">
                    <p className="eyebrow">EXPORT COMPLETE</p>
                    <h3>{exportResult.path}</h3>
                    <dl><div><dt>文件大小</dt><dd>{formatBytes(exportResult.size_bytes ?? 0)}</dd></div><div><dt>SHA256</dt><dd>{exportResult.sha256}</dd></div></dl>
                  </div>
                )}
              </div>
            )}
          </section>
        ) : activeNav === "声音库" ? (
          <section className="panel voice-panel">
            <div className="panel-head"><div><p className="eyebrow">LOCAL VOICE LIBRARY</p><h2>离线声音样本</h2></div></div>
            <div className="voice-layout">
              <div className="voice-list">
                {voices.data?.map((voice) => (
                  <button key={voice.id} className={selectedVoiceId === voice.id ? "active" : ""} onClick={() => setVoice(voice.id)}>
                    <strong>{voice.display_name}</strong><span>{voice.tts_provider} · {voice.samples?.length ?? 0} 个样本</span>
                    {voice.samples?.map((sample) => <small key={sample.id}>{sample.source_filename} · {sample.qc_status}</small>)}
                  </button>
                ))}
                {!voices.data?.length && <p>尚未创建声音档案。</p>}
                <button disabled={!sidecarReady || voiceMutation.isPending} className="mock-button" onClick={() => voiceMutation.mutate()}>创建显式 Mock 测试旁白</button>
              </div>
              <div className="voice-form">
                <p className="eyebrow">AUTHORIZED SAMPLE</p><h3>导入本人或已获许可的声音</h3>
                <label>声音名称<input value={voiceName} onChange={(event) => setVoiceName(event.target.value)} /></label>
                <label>本地文件<input ref={voiceFileRef} type="file" accept=".wav,.mp3,.flac,.m4a,.mp4,.mkv" onChange={(event) => setVoiceFile(event.target.files?.[0] ?? null)} /></label>
                <label>准确参考文本<textarea rows={5} value={voiceTranscript} onChange={(event) => setVoiceTranscript(event.target.value)} placeholder="逐字填写样本中实际说出的内容" /></label>
                <label>授权说明<textarea rows={3} value={voiceAuthorizationNote} onChange={(event) => setVoiceAuthorizationNote(event.target.value)} placeholder="例如：本人声音，仅用于本地制作" /></label>
                <label className="authorize"><input type="checkbox" checked={voiceAuthorized} onChange={(event) => setVoiceAuthorized(event.target.checked)} />我确认拥有该声音的使用授权</label>
                <button className="export-action" disabled={!sidecarReady || realVoiceMutation.isPending || !voiceAuthorized} onClick={() => realVoiceMutation.mutate()}>{realVoiceMutation.isPending ? "本地转换与 QC 中…" : "导入并创建 CosyVoice2 档案"}</button>
                <p className="privacy">文件仅复制到本机 Voice Bank，经 FFmpeg 转为单声道 24 kHz WAV，不会上传。</p>
              </div>
            </div>
          </section>
        ) : (
          <section className="workspace-grid">
            <aside className="chapter-panel panel">
              <div className="panel-head"><div><p className="eyebrow">CONTENTS</p><h2>章节</h2></div></div>
              <div className="chapter-list">{chapters.data?.map((chapter) => (
                <button key={chapter.id} className={selectedChapterId === chapter.chapter_id ? "active" : ""} onClick={() => setChapter(chapter.chapter_id)}>
                  <span>{String(chapter.sequence).padStart(2, "0")}</span><div><strong>{chapter.title}</strong><small>{chapter.segment_count} 句</small></div>
                </button>
              ))}</div>
            </aside>

            <section className="editor panel">
              <div className="panel-head">
                <div><p className="eyebrow">SEGMENT EDITOR</p><h2>文本角色编辑器</h2></div>
                <div className="editor-actions">
                  <select value={selectedVoiceId ?? ""} onChange={(event) => setVoice(event.target.value || null)}>
                    <option value="">选择声音</option>
                    {voices.data?.map((voice) => <option key={voice.id} value={voice.id}>{voice.display_name} · {voice.tts_provider}</option>)}
                  </select>
                  {!voices.data?.length && <button disabled={!sidecarReady || voiceMutation.isPending} onClick={() => voiceMutation.mutate()}>创建 Mock 旁白</button>}
                  <button disabled={!sidecarReady || !selectedBookId || jobIsActive} onClick={() => selectedBookId && void begin(() => api.analyze(selectedBookId), "已加入文本分析队列")}>分析</button>
                  <button disabled={!sidecarReady || !selectedBookId || !selectedVoiceId || jobIsActive} onClick={() => selectedBookId && selectedVoiceId && void begin(() => api.generateBook(selectedBookId, selectedVoiceId), "已加入整书生成队列")}>整书生成</button>
                  <button className="accent" onClick={() => setActiveNav("导出")}>导出 .aibook</button>
                </div>
              </div>
              <div className="table-wrap">
                <table><thead><tr><th>顺序</th><th>文本</th><th>类型</th><th>角色</th><th>情绪</th><th>语速</th><th>置信度</th><th>状态</th><th /></tr></thead>
                <tbody>{segments.data?.map((segment) => (
                  <tr key={segment.id} className={segment.review_required ? "needs-review" : ""}>
                    <td className="mono">{segment.sequence}</td>
                    <td><strong className="segment-text">{segment.text}</strong><small className="segment-id">{segment.segment_id}</small></td>
                    <td><select value={segment.segment_type} onChange={(e) => updateMutation.mutate({ segment, changes: { segment_type: e.target.value } })}>
                      {['narration','dialogue','inner_monologue','system_message','scene_description','unknown'].map((type) => <option key={type}>{type}</option>)}
                    </select></td>
                    <td>{segment.speaker_id ?? "待判断"}</td>
                    <td><input className="compact" value={segment.emotion} onChange={(e) => updateMutation.mutate({ segment, changes: { emotion: e.target.value } })} /></td>
                    <td><input className="speed" type="number" min="0.5" max="2" step="0.05" defaultValue={segment.speed} onBlur={(e) => updateMutation.mutate({ segment, changes: { speed: Number(e.target.value) } })} /></td>
                    <td><span className={`confidence ${segment.confidence < .7 ? "low" : ""}`}>{Math.round(segment.confidence * 100)}%</span></td>
                    <td><button className="status-chip" onClick={() => updateMutation.mutate({ segment, changes: { review_required: !segment.review_required } })}>{segment.review_required ? "待复核" : "已确认"}</button></td>
                    <td><button className="play" title="生成单句" disabled={!sidecarReady || !selectedVoiceId || jobIsActive} onClick={() => selectedVoiceId && void begin(() => api.generateSegment(segment, selectedVoiceId), `正在生成 ${segment.segment_id}`)}>▶</button></td>
                  </tr>
                ))}</tbody></table>
                {!segments.data?.length && <div className="empty">导入 EPUB 后，这里会显示可编辑的句级时间线。</div>}
              </div>
            </section>
          </section>
        )}

        <footer className="statusbar">
          <span className="status-light" />{notice}
          {job.data && <div className="job-progress"><span>{job.data.job_type} · {job.data.status}</span><div><i style={{ width: `${Math.max(job.data.progress * 100, 3)}%` }} /></div></div>}
          <span className="api-state">API {API_BASE.replace("/api", "")} · {sidecarReady ? "已就绪" : "启动中"}</span>
        </footer>
      </main>
    </div>
  );
}

export default App;
