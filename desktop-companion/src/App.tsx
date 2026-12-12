import { getCurrentWindow } from '@tauri-apps/api/window';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ArtworkPanel, sameArtworkTask } from './components/ArtworkPanel';
import type { PreparedArtwork } from './components/ArtworkPanel';
import { CandidateGallery, historyLimit } from './components/CandidateGallery';
import { CandidateLightbox } from './components/CandidateLightbox';
import { DockHeader } from './components/DockHeader';
import { FrameGenPanel, frameSize, generationHint, modelDefaultCount } from './components/FrameGenPanel';
import { SettingsDrawer } from './components/SettingsDrawer';
import type { Notice } from './components/SettingsDrawer';
import { PendingPanel, WorkflowTabs, workflowTabs } from './components/WorkflowTabs';
import type { WorkflowTab } from './components/WorkflowTabs';
import { errorCode, errorMessage, ipc } from './ipc';
import type { AppStatus, ArtworkTask, Candidate, CandidateCount, Engine, Frame, Mode } from './ipc';

const initialStatus: AppStatus = { connection: 'signedOut', snap: 'unavailable', job: 'none' };
const pollIntervalMs = 1200;

type GenerationTarget = 'frame' | ArtworkTask['operation'];
type ActiveGeneration = { settled: boolean; cancellation: Promise<boolean> | null };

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
  const [artwork, setArtwork] = useState<PreparedArtwork | null>(null);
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
  const [generation, setGeneration] = useState<'running' | 'cancelling' | null>(null);
  const [cancelError, setCancelError] = useState('');
  const [retry, setRetry] = useState<Partial<Record<GenerationTarget, boolean>>>({});
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState<Notice | null>(null);
  const [settingsNotice, setSettingsNotice] = useState<Notice | null>(null);
  const [needsCanvasCheck, setNeedsCanvasCheck] = useState(false);

  const running = useRef(false);
  const activeGeneration = useRef<ActiveGeneration | null>(null);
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
      setRetry({});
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

  function runGeneration<T>(target: GenerationTarget, label: string, request: () => Promise<T>, accept: (value: T) => void) {
    void run(label, async () => {
      const session = accountSession.current;
      const job: ActiveGeneration = { settled: false, cancellation: null };
      activeGeneration.current = job;
      setGeneration('running');
      setCancelError('');
      try {
        const outcome = await request().then(
          value => ({ ok: true, value } as const),
          failure => ({ ok: false, failure } as const),
        );
        job.settled = true;
        // The cancel command has no task ID. Wait for it before unlocking the next operation.
        const cancelled = await job.cancellation;
        if (session !== accountSession.current) return;
        setRetry(previous => ({ ...previous, [target]: !!cancelled || !outcome.ok }));
        if (cancelled) {
          setNotice({ message: '已取消本机任务。已发出的生成请求仍可能计费。', error: false });
        } else if (outcome.ok) {
          accept(outcome.value);
        } else {
          throw outcome.failure;
        }
      } finally {
        activeGeneration.current = null;
        setGeneration(null);
        setCancelError('');
        if (target === 'frame') setPending(null);
      }
    });
  }

  function cancelGeneration() {
    const job = activeGeneration.current;
    if (!job || job.settled || job.cancellation) return;

    setGeneration('cancelling');
    setCancelError('');
    job.cancellation = ipc.cancelGeneration().then(() => true, failure => {
      job.cancellation = null;
      if (!job.settled) {
        setGeneration('running');
        setCancelError(errorMessage(failure, '无法取消任务。'));
      }
      return false;
    });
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
    if (!frame || !prompt.trim() || hint || confirmCanvas || settingsOpen || previewId) return;
    runGeneration('frame', '正在生成候选图…', async () => {
      setPending({ started: Date.now(), count });
      setLatest([]);
      setSelectedId(null);
      const candidates = await ipc.generateCandidates(mode, engine, prompt.trim(), count);
      if (candidates.length === 0) throw new Error('本轮没有返回候选图，请重试。');
      return candidates.slice(0, count);
    }, batch => {
      const ids = batch.map(candidate => candidate.id);
      const batchIds = new Set(ids);
      setHistory(previous => [...batch, ...previous.filter(candidate => !batchIds.has(candidate.id))].slice(0, historyLimit));
      setLatest(ids);
      if (batch.length < count) {
        setRetry(previous => ({ ...previous, frame: true }));
        setNotice({ message: `已收到 ${batch.length}/${count} 张，可先挑图。同一选框和参数重试只补下载，失效链接无法恢复。`, error: false });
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

  function renderArtwork(operation: ArtworkTask['operation'], active: boolean) {
    const prepared = artwork?.task.operation === operation ? artwork : null;
    const ready = status.connection === 'ready' && !confirmCanvas;
    return (
      <div className="generation-scroll">
        <ArtworkPanel key={operation} operation={operation} active={active && !collapsed && !settingsOpen && !previewId}
          ready={ready} busy={!!busy} retry={!!retry[operation]} artwork={prepared}
          onGenerate={task => {
            if (!ready) return;
            runGeneration(operation, '正在生成预览…', async () => {
              setArtwork(null);
              return ipc.generateArtwork(task);
            }, result => {
              setArtwork({ task, result });
              setNotice({ message: '预览已生成。确认后才会写入 CorelDRAW。', error: false });
            });
          }}
          onApply={task => {
            if (!ready || !prepared || !sameArtworkTask(prepared.task, task)) return;
            void run('正在写入 CorelDRAW…', async () => {
              const session = accountSession.current;
              try {
                await ipc.applyArtwork(prepared.result.id);
                if (session !== accountSession.current) return;
                setArtwork(null);
                setNotice({ message: '已写入 CorelDRAW，按 Ctrl+Z 可撤销。', error: false });
              } catch (failure) {
                if (session !== accountSession.current) return;
                const code = errorCode(failure);
                if (code === -32005 || code === -32006) {
                  setArtwork(null);
                  setNeedsCanvasCheck(true);
                }
                throw failure;
              }
            });
          }} />
        {busy && !generation && <p role="status">{busy}</p>}
        {notice && <p role={notice.error ? 'alert' : 'status'}>{notice.message}</p>}
        {confirmCanvas && <div className="canvas-check">
          <p role="alert">写入结果待确认。请先在 CorelDRAW 检查画布。</p>
          <button type="button" className="action" disabled={!!busy}
            onClick={() => void run('正在清空候选…', async () => {
              await ipc.discard();
              clearCandidates();
            })}>已检查画布，清空候选</button>
        </div>}
        {status.connection !== 'ready' && <p>{generationHint(status.connection, null, 'frame', 'nanobanana')}</p>}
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
      <main id="workspace" className="workspace" hidden={collapsed}>
        <WorkflowTabs active={activeTab} onChange={tab => { setActiveTab(tab); setNotice(null); }} />
        {generation && <div className="generation-progress-bar">
          <p role="status">{generation === 'cancelling' ? '正在取消任务…' : busy}</p>
          <button type="button" className="action" disabled={generation === 'cancelling'}
            onClick={cancelGeneration}>取消生成 / 下载</button>
          {cancelError && <p className="generation-cancel-error" role="alert">{cancelError}</p>}
        </div>}
        {workflowTabs.map(({ id }) => (
          <section className="workflow-panel" key={id} id={`panel-${id}`} role="tabpanel"
            aria-labelledby={`tab-${id}`} hidden={activeTab !== id} tabIndex={0}>
            {id === 'generate' ? (
              <>
                <div className="workflow-panel" hidden={!cutout}>
                  <button type="button" className="action artwork-back" disabled={!!busy}
                    onClick={() => { setCutout(false); setNotice(null); }}>返回框内底图</button>
                  {renderArtwork('cutout', activeTab === id && cutout)}
                </div>
                <div className="workflow-panel" hidden={cutout}>
                  <div className="generation-scroll">
                    <FrameGenPanel connection={status.connection} frame={frame} busy={!!busy || confirmCanvas} retry={!!retry.frame}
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
                    {busy && !generation && <p role="status">{busy}</p>}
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
                </div>
              </>
            ) : id === 'upscale' ? renderArtwork('upscale', activeTab === id)
              : id === 'vector' ? renderArtwork('vector_cleanup', activeTab === id) : <PendingPanel tab={id} />}
          </section>
        ))}
      </main>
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
