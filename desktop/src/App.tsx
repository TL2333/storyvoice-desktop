import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, API_BASE } from "./api";
import { useStudio } from "./store";
import type { Segment } from "./types";

const navItems = ["项目", "章节与文本", "人物表", "声音库", "生成队列", "质量检查", "导出", "模型状态", "日志"];

function App() {
  const queryClient = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const [notice, setNotice] = useState("准备就绪");
  const [activeNav, setActiveNav] = useState("章节与文本");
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

  const books = useQuery({ queryKey: ["books"], queryFn: api.books });
  const chapters = useQuery({
    queryKey: ["chapters", selectedBookId],
    queryFn: () => api.chapters(selectedBookId!),
    enabled: !!selectedBookId,
  });
  const segments = useQuery({
    queryKey: ["segments", selectedBookId, selectedChapterId],
    queryFn: () => api.segments(selectedBookId!, selectedChapterId ?? undefined),
    enabled: !!selectedBookId,
  });
  const voices = useQuery({ queryKey: ["voices"], queryFn: api.voices });
  const providers = useQuery({ queryKey: ["providers"], queryFn: api.providers, refetchInterval: 10_000 });
  const job = useQuery({
    queryKey: ["job", activeJobId],
    queryFn: () => api.job(activeJobId!),
    enabled: !!activeJobId,
    refetchInterval: ({ state }) => {
      const status = state.data?.status;
      return status && ["COMPLETED", "FAILED", "CANCELLED"].includes(status) ? false : 700;
    },
  });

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

  const activeBook = books.data?.find((item) => item.id === selectedBookId);
  const reviewCount = useMemo(
    () => segments.data?.filter((segment) => segment.review_required).length ?? 0,
    [segments.data],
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

  return (
    <div className="studio-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">NV</div>
          <div><strong>Novel Voice</strong><span>AI 小说配音工作室</span></div>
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
            <select value={selectedBookId ?? ""} onChange={(event) => setBook(event.target.value || null)}>
              <option value="">选择项目</option>
              {books.data?.map((book) => <option key={book.id} value={book.id}>{book.title}</option>)}
            </select>
            <input ref={fileRef} hidden type="file" accept=".epub,application/epub+zip" onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) importMutation.mutate(file);
            }} />
            <button className="primary" onClick={() => fileRef.current?.click()} disabled={importMutation.isPending}>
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
                <p>{provider.detail || provider.version}</p><small>{provider.device} · {provider.loaded ? "已加载" : "未加载"}</small>
              </article>
            ))}</div>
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
                  {!voices.data?.length && <button onClick={() => voiceMutation.mutate()}>创建 Mock 旁白</button>}
                  <button onClick={() => selectedBookId && void begin(() => api.analyze(selectedBookId), "已加入文本分析队列")}>分析</button>
                  <button onClick={() => selectedBookId && selectedVoiceId && void begin(() => api.generateBook(selectedBookId, selectedVoiceId), "已加入整书生成队列")}>整书生成</button>
                  <button className="accent" onClick={() => selectedBookId && void begin(() => api.exportBook(selectedBookId), "正在打包 .nvaudio")}>导出</button>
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
                    <td><button className="play" title="生成单句" disabled={!selectedVoiceId} onClick={() => selectedVoiceId && void begin(() => api.generateSegment(segment, selectedVoiceId), `正在生成 ${segment.segment_id}`)}>▶</button></td>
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
          <span className="api-state">API {API_BASE.replace("/api", "")}</span>
        </footer>
      </main>
    </div>
  );
}

export default App;

