import { getCurrentWindow } from '@tauri-apps/api/window';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ArtworkPanel } from './components/ArtworkPanel';
import { CandidateGallery, historyLimit } from './components/CandidateGallery';
import { CandidateLightbox } from './components/CandidateLightbox';
import { DockHeader } from './components/DockHeader';
import { FrameGenPanel, frameSize, generationHint, modelDefaultCount } from './components/FrameGenPanel';
import { SettingsDrawer } from './components/SettingsDrawer';
import type { Notice } from './components/SettingsDrawer';
import { PendingPanel, WorkflowTabs, workflowTabs } from './components/WorkflowTabs';
import type { WorkflowTab } from './components/WorkflowTabs';
import { errorCode, errorMessage, ipc } from './ipc';
import type { AppStatus, ArtworkResult, ArtworkTask, Candidate, CandidateCount, Engine, Frame, Mode } from './ipc';

const initialStatus: AppStatus = { connection: 'signedOut', snap: 'unavailable', job: 'none' };
const pollIntervalMs = 1200;

function sameFrame(a: Frame | null, b: Frame | null): boolean {
  return a === b || !!(a && b && a.widthMm === b.widthMm && a.heightMm === b.heightMm
    && a.centerXMm === b.centerXMm && a.centerYMm === b.centerYMm
    && a.objectType === b.objectType && a.aspectRatio === b.aspectRatio);
}

const resizeHandles = [
  ['north', 'North'], ['south', 'South'],
  ['east', 'East'], ['west', 'West'],
  ['north-east', 'NorthEast'], ['north-west', 'NorthWest'],
  ['south-east', 'SouthEast'], ['south-west', 'SouthWest'],
] as const;

export function App() {
  const [status, setStatus] = useState(initialStatus);
  const [frame, setFrame] = useState<Frame | null>(null);
  const [activeTab, setActiveTab] = useState<WorkflowTab>('generate');
  const [cutout, setCutout] = useState(false);
  const [artwork, setArtwork] = useState<{ operation: ArtworkTask['operation']; result: ArtworkResult } | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [topmost, setTopmost] = useState(true);
  const [collapsed, setCollapsed] = useState(false);
  const [mode, setMode] = useState<Mode>('frame');
  const [engine, setEngine] = useState<Engine>('nanobanana');
  const [count, setCount] = useState<CandidateCount>(modelDefaultCount('nanobanana'));
  const [prompt, setPrompt] = useState('');
  const [history, setHistory] = useState<Candidate[]>([]);
  const [latest, setLatest] = useState<string[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [pending, setPending] = useState<{ started: number; count: CandidateCount } | null>(null);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState<Notice | null>(null);
  const [settingsNotice, setSettingsNotice] = useState<Notice | null>(null);
  const [needsCanvasCheck, setNeedsCanvasCheck] = useState(false);

  const running = useRef(false);
  const windowControl = useRef(false);
  const inspecting = useRef(false);
  const statusRef = useRef(initialStatus);
  const statusRequest = useRef(0);
  const accountSession = useRef(0);

  const clearCandidates = useCallback(() => {
    setHistory([]);
    setLatest([]);
    setSelectedId(null);
    setPreviewId(null);
    setNeedsCanvasCheck(false);
    setArtwork(null);
  }, []);

  const applyStatus = useCallback((next: AppStatus) => {
    const previous = statusRef.current;
    if (previous.connection !== 'signedOut' && next.connection === 'signedOut') {
      ++accountSession.current;
      clearCandidates();
      setFrame(null);
      setNotice(null);
    }
    statusRef.current = next;
    if (previous.connection !== next.connection || previous.snap !== next.snap
      || previous.job !== next.job || previous.cdrVersion !== next.cdrVersion) setStatus(next);
  }, [clearCandidates]);

  const refreshStatus = useCallback(async () => {
    const request = ++statusRequest.current;
    try {
      const current = await ipc.status();
      if (statusRequest.current === request) applyStatus(current);
    } catch {
      // Transient polling failures do not replace status or raise a notification.
    }
  }, [applyStatus]);

  useEffect(() => {
    let stopped = false;
    let timer: number;
    async function poll() {
      await refreshStatus();
      if (!stopped) timer = window.setTimeout(poll, pollIntervalMs);
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [refreshStatus]);

  const watchFrame = activeTab === 'generate' && !cutout && !collapsed && !busy && !settingsOpen && !previewId;
  useEffect(() => {
    if (!watchFrame) return;
    let stopped = false;
    let timer: number;
    async function poll() {
      if (!inspecting.current && !running.current) {
        inspecting.current = true;
        try {
          const selection = await ipc.inspect();
          if (!stopped && !running.current) setFrame(previous => sameFrame(previous, selection) ? previous : selection);
        } catch {
          if (!stopped && !running.current) setFrame(null);
        } finally {
          inspecting.current = false;
        }
      }
      if (!stopped) timer = window.setTimeout(poll, pollIntervalMs);
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [watchFrame]);

  async function run(label: string, action: () => Promise<void>) {
    if (running.current) return;
    const report = settingsOpen ? setSettingsNotice : setNotice;
    running.current = true;
    setBusy(label);
    report(null);
    try {
      await action();
    } catch (failure) {
      report({ message: errorMessage(failure), error: true });
    } finally {
      await refreshStatus();
      running.current = false;
      setBusy('');
    }
  }

  const control = useCallback(async (action: () => Promise<void>, report = setNotice) => {
    if (windowControl.current) return;
    windowControl.current = true;
    try {
      await action();
    } catch (failure) {
      report({ message: errorMessage(failure, '无法更新窗口。'), error: true });
    } finally {
      windowControl.current = false;
    }
  }, []);

  async function setSnap(enabled: boolean, restorePosition = false) {
    const snap = await ipc.snap(enabled, restorePosition);
    ++statusRequest.current;
    applyStatus({ ...statusRef.current, snap });
  }

  function drag(stillPressed: () => boolean) {
    void control(async () => {
      if (statusRef.current === initialStatus) await refreshStatus();
      const snap = statusRef.current.snap;
      if (snap === 'attached' || snap === 'waiting') await setSnap(false);
      if (stillPressed()) await getCurrentWindow().startDragging();
    });
  }

  const toggleCollapse = useCallback(() => {
    if (settingsOpen || previewId) return;
    void control(async () => {
      await ipc.collapsed(!collapsed);
      setCollapsed(!collapsed);
    });
  }, [collapsed, control, previewId, settingsOpen]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.code !== 'KeyK' || !event.ctrlKey || !event.altKey || event.shiftKey || event.metaKey
        || event.repeat || event.isComposing || !document.hasFocus() || settingsOpen || previewId) return;
      event.preventDefault();
      toggleCollapse();
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [previewId, settingsOpen, toggleCollapse]);

  function generate() {
    const hint = generationHint(statusRef.current.connection, frame, mode, engine);
    if (!frame || !prompt.trim() || hint || settingsOpen || previewId) return;
    void run('正在生成候选图…', async () => {
      const session = accountSession.current;
      setPending({ started: Date.now(), count });
      try {
        const candidates = await ipc.generateCandidates(mode, engine, prompt.trim(), count);
        if (session !== accountSession.current) return;
        if (candidates.length === 0) throw new Error('本轮没有返回候选图，请重试。');
        const batch = candidates.slice(0, count);
        const ids = batch.map(candidate => candidate.id);
        const batchIds = new Set(ids);
        setHistory(previous => [...batch, ...previous.filter(candidate => !batchIds.has(candidate.id))].slice(0, historyLimit));
        setLatest(ids);
        setSelectedId(null);
      } finally {
        setPending(null);
      }
    });
  }

  const selected = history.find(candidate => candidate.id === selectedId);
  const preview = history.find(candidate => candidate.id === previewId);
  const historical = !!selected && !latest.includes(selected.id);
  const candidates = historical && selected ? [selected] :
    history.filter(candidate => latest.includes(candidate.id));
  const signedIn = status.connection === 'ready' || status.connection === 'domesticOnly';
  const confirmCanvas = needsCanvasCheck || status.job === 'uncertain';
  const fitsSelection = !!(selected && frame && selected.frame.objectType === frame.objectType
    && selected.frame.aspectRatio === frame.aspectRatio
    && (['widthMm', 'heightMm', 'centerXMm', 'centerYMm'] as const)
      .every(key => Math.abs(selected.frame[key] - frame[key]) <= 0.0001));

  function place() {
    if (!selected || !fitsSelection || !signedIn || confirmCanvas || settingsOpen || previewId) return;
    void run('正在转 CMYK 并置入 CDR…', async () => {
      const session = accountSession.current;
      try {
        const result = await ipc.placeCandidate(selected.id);
        if (session !== accountSession.current) return;
        if (!result.placed) {
          setNeedsCanvasCheck(true);
          return;
        }
        setNotice({ message: '已置入选框。在 CorelDRAW 按 Ctrl+Z 可撤销。', error: false });
      } catch (failure) {
        if (session !== accountSession.current) return;
        const code = errorCode(failure);
        if (code === -32005 || code === -32006) setNeedsCanvasCheck(true);
        throw failure;
      }
    });
  }

  function renderArtwork(operation: ArtworkTask['operation']) {
    const result = artwork?.operation === operation ? artwork.result : null;
    return (
      <div className="generation-scroll">
        <ArtworkPanel key={operation} operation={operation} ready={status.connection === 'ready' && !confirmCanvas}
          busy={!!busy} result={result} onGenerate={task => void run('正在生成预览…', async () => {
            setArtwork({ operation, result: await ipc.generateArtwork(task) });
            setNotice({ message: '预览已生成。确认后才会写入 CorelDRAW。', error: false });
          })}
          onApply={() => {
            if (!result) return;
            void run('正在写入 CorelDRAW…', async () => {
              await ipc.applyArtwork(result.id);
              setArtwork(null);
              setNotice({ message: '已写入 CorelDRAW，按 Ctrl+Z 可撤销。', error: false });
            });
          }} />
        {busy && <p role="status">{busy}</p>}
        {notice && <p role={notice.error ? 'alert' : 'status'}>{notice.message}</p>}
        {confirmCanvas && <button type="button" className="action" disabled={!!busy}
          onClick={() => void run('正在清空候选…', async () => {
            await ipc.discard();
            clearCandidates();
          })}>已检查画布，清空候选</button>}
        {status.connection !== 'ready' && <p>请在设置中连接店员账号。</p>}
      </div>
    );
  }

  return (
    <div className={`app-shell${collapsed ? ' is-collapsed' : ''}`}>
      <DockHeader connection={status.connection} cdrVersion={status.cdrVersion} snap={status.snap}
        collapsed={collapsed} settingsDisabled={!!busy} onDrag={drag} onCollapse={toggleCollapse}
        onSnap={() => void control(() => setSnap(statusRef.current.snap === 'disabled', true))}
        onSettings={() => { setSettingsNotice(null); setSettingsOpen(true); }}
        onClose={() => void control(() => getCurrentWindow().close())} />
      {!collapsed && (
        <main id="workspace" className="workspace">
          <WorkflowTabs active={activeTab} onChange={tab => { setActiveTab(tab); setNotice(null); }} />
          {workflowTabs.map(({ id }) => (
            <section className="workflow-panel" key={id} id={`panel-${id}`} role="tabpanel"
              aria-labelledby={`tab-${id}`} hidden={activeTab !== id} tabIndex={0}>
              {activeTab !== id ? null : id === 'generate' && cutout ? (
                <>
                  <button type="button" className="action artwork-back" disabled={!!busy}
                    onClick={() => { setCutout(false); setNotice(null); }}>返回框内底图</button>
                  {renderArtwork('cutout')}
                </>
              ) : id === 'generate' ? (
                <>
                  <div className="generation-scroll">
                    <FrameGenPanel connection={status.connection} frame={frame} busy={!!busy}
                      mode={mode} engine={engine} count={count} prompt={prompt} onMode={setMode}
                      onEngine={value => { setEngine(value); setCount(modelDefaultCount(value)); }}
                      onCount={setCount} onPrompt={setPrompt} onGenerate={generate}
                      onCutout={() => { setCutout(true); setNotice(null); }} />
                    <CandidateGallery candidates={candidates} history={history} selectedId={selectedId}
                      historical={historical} pending={pending} locked={!!busy}
                      onSelect={id => { setSelectedId(id); setNotice(null); }} onPreview={setPreviewId}
                      onShowLatest={() => { setSelectedId(null); setNotice(null); }} />
                  </div>
                  <footer className="placement-footer">
                    {busy && !pending && <p role="status">{busy}</p>}
                    {notice && <p role={notice.error ? 'alert' : 'status'}>
                      {notice.error && <span className="status-dot error" aria-hidden="true" />}
                      {notice.message}
                    </p>}
                    {confirmCanvas && (
                      <div className="canvas-check">
                        <p role="alert">置入结果待确认。请先在 CorelDRAW 检查画布。</p>
                        <button type="button" className="action" disabled={!!busy} onClick={() => {
                          if (status.job !== 'uncertain') {
                            setNeedsCanvasCheck(false);
                            setNotice(null);
                            return;
                          }
                          void run('正在清理任务状态…', async () => {
                            await ipc.discard();
                            clearCandidates();
                          });
                        }}>{status.job === 'uncertain' ? '已检查，清空候选' : '已检查画布'}</button>
                      </div>
                    )}
                    {!busy && !confirmCanvas && (!notice || (selected && !fitsSelection)) && (
                      <p className="placement-hint">{selected
                        ? fitsSelection ? `已选图片 · ${frameSize(selected.frame)}`
                          : `请重新选中生成时的图框（${frameSize(selected.frame)}）。`
                        : '挑选一张候选图后可置入。'}</p>
                    )}
                    <button type="button" className="action primary place-button" onClick={place}
                      disabled={!!busy || !fitsSelection || !signedIn || confirmCanvas}>
                      置入当前 CDR 选框 <span>（自动转 CMYK）</span>
                    </button>
                  </footer>
                </>
              ) : id === 'upscale' ? renderArtwork('upscale')
                : id === 'vector' ? renderArtwork('vector_cleanup') : <PendingPanel tab={id} />}
            </section>
          ))}
        </main>
      )}
      {preview && <CandidateLightbox key={preview.id} candidate={preview} onClose={() => setPreviewId(null)} />}
      {settingsOpen && (
        <SettingsDrawer connection={status.connection} topmost={topmost} busy={busy} notice={settingsNotice}
          onConnect={token => void run('正在验证口令并连接…', async () => {
            await ipc.connect(token);
            setFrame(null);
          })}
          onDisconnect={() => void run('正在退出账号…', async () => {
            await ipc.disconnect();
            ++statusRequest.current;
            applyStatus({ ...statusRef.current, connection: 'signedOut', job: 'none' });
          })}
          onTopmost={() => void control(async () => {
            await ipc.topmost(!topmost);
            setTopmost(!topmost);
          }, setSettingsNotice)}
          onAdminSaved={() => {
            setSettingsNotice({ message: '会话设置已应用，管理员设置已锁定。', error: false });
            void refreshStatus();
          }}
          onClose={() => setSettingsOpen(false)} />
      )}
      {!collapsed && !settingsOpen && !previewId && resizeHandles.map(([edge, direction]) => (
        <div key={edge} className={`resize-handle resize-${edge}`} aria-hidden="true"
          onPointerDown={event => {
            if (!event.isPrimary || event.button !== 0) return;
            event.preventDefault();
            void control(async () => {
              const snap = statusRef.current.snap;
              if (snap === 'attached' || snap === 'waiting') await setSnap(false);
              await getCurrentWindow().startResizeDragging(direction);
            });
          }} />
      ))}
    </div>
  );
}
