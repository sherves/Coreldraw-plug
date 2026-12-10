import { getCurrentWindow } from '@tauri-apps/api/window';
import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { AdminLockModal } from './components/AdminLockModal';
import { DockHeader } from './components/DockHeader';
import { FrameGenPanel } from './components/FrameGenPanel';
import { errorMessage, ipc } from './ipc';
import type { AppStatus, Engine, Frame, Mode } from './ipc';

interface Notice {
  message: string;
  error: boolean;
}

const initialStatus: AppStatus = { connection: 'signedOut', snap: 'unavailable', job: 'none' };

export function App() {
  const [status, setStatus] = useState(initialStatus);
  const [adminOpen, setAdminOpen] = useState(false);
  const [topmost, setTopmost] = useState(true);
  const [collapsed, setCollapsed] = useState(false);
  const [frame, setFrame] = useState<Frame | null>(null);
  const [mode, setMode] = useState<Mode>('frame');
  const [engine, setEngine] = useState<Engine>('auto');
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState<Notice | null>(null);
  const running = useRef(false);
  const windowControl = useRef(false);

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    async function poll() {
      try {
        const current = await ipc.status();
        if (!stopped) setStatus(current);
      } catch {
        // User-initiated commands show errors; a missed poll can be retried silently.
      } finally {
        if (!stopped) timer = window.setTimeout(poll, 1200);
      }
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, []);

  async function refreshStatus() {
    try {
      setStatus(await ipc.status());
    } catch {
      // Preserve the last state until the next poll.
    }
  }

  async function run(label: string, action: () => Promise<void>) {
    if (running.current || adminOpen) return;
    running.current = true;
    setBusy(label);
    setNotice(null);
    try {
      await action();
    } catch (failure) {
      setNotice({ message: errorMessage(failure), error: true });
    } finally {
      await refreshStatus();
      running.current = false;
      setBusy('');
    }
  }

  async function control(action: () => Promise<void>) {
    if (windowControl.current) return;
    windowControl.current = true;
    try {
      await action();
    } catch (failure) {
      setNotice({ message: errorMessage(failure, '无法更新窗口。'), error: true });
    } finally {
      windowControl.current = false;
    }
  }

  function submitStaff(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (running.current) return;
    const form = event.currentTarget;
    const token = String(new FormData(form).get('token') ?? '').trim();
    form.reset();
    void run('正在验证口令并启动隧道…', async () => {
      await ipc.connect(token);
      setFrame(null);
    });
  }

  function inspect() {
    void run('正在读取 CDR 选框…', async () => {
      setFrame(null);
      const selected = await ipc.inspect();
      if (['1:4', '4:1', '1:8', '8:1'].includes(selected.aspectRatio)) {
        setEngine(current => current === 'codex' || current === 'jimeng' ? 'auto' : current);
      }
      setFrame(selected);
    });
  }

  function changeMode(value: Mode) {
    setMode(value);
    if (value === 'sign') {
      setEngine(current => current === 'codex' || current === 'jimeng' ? 'auto' : current);
    }
  }

  function generate() {
    void run('网关正在生成图像…', async () => {
      setFrame(await ipc.generate(mode, engine, prompt));
      setBusy('正在下载并转换 CMYK…');
      await ipc.prepare();
      setNotice({ message: 'CMYK 图像已就绪，请保持原图框选中。', error: false });
    });
  }

  function prepare() {
    void run('正在继续下载并转换 CMYK…', async () => {
      await ipc.prepare();
      setNotice({ message: 'CMYK 图像已就绪，请保持原图框选中。', error: false });
    });
  }

  function place() {
    void run('正在置入 CDR 图框…', async () => {
      await ipc.place();
      setFrame(null);
      setNotice({ message: '已置入图框。按 Ctrl+Z 可撤销本次置入。', error: false });
    });
  }

  const signedIn = status.connection === 'ready' || status.connection === 'domesticOnly';
  return (
    <div className="flex h-full flex-col bg-slate-950 font-sans text-slate-100">
      <DockHeader connection={status.connection} snap={status.snap} topmost={topmost}
        collapsed={collapsed} modalOpen={adminOpen}
        onSnap={() => void control(async () => {
          const snap = await ipc.snap(status.snap === 'disabled');
          setStatus(current => ({ ...current, snap }));
        })}
        onTopmost={() => void control(async () => {
          await ipc.topmost(!topmost);
          setTopmost(!topmost);
        })}
        onCollapse={() => void control(async () => {
          await ipc.collapsed(!collapsed);
          setCollapsed(!collapsed);
        })}
        onClose={() => void control(() => getCurrentWindow().close())}
      />
      <main id="workspace" hidden={collapsed} className="min-h-0 flex-1 overflow-y-auto">
        <div className="space-y-3.5 p-3.5">
          <div className="flex items-end justify-between gap-2">
            {signedIn ? (
              <div className="flex min-h-9 items-center gap-2 text-xs text-slate-300">
                <span>店员已登录</span>
                <button type="button" className="action px-2! py-1! text-xs!"
                  disabled={!!busy || status.job !== 'none'}
                  onClick={() => void run('正在退出…', async () => {
                    await ipc.disconnect();
                    setFrame(null);
                  })}>退出</button>
              </div>
            ) : (
              <form className="min-w-0 flex-1" onSubmit={submitStaff}>
                <label className="mb-1 block text-xs font-medium text-slate-300" htmlFor="shop-token">店员口令</label>
                <div className="flex gap-2">
                  <input id="shop-token" name="token" type="password" className="field min-w-0"
                    autoComplete="off" spellCheck={false} maxLength={43}
                    placeholder="输入店员口令" required disabled={!!busy} />
                  <button className="action shrink-0" disabled={!!busy}>连接</button>
                </div>
              </form>
            )}
            <button type="button" className="action shrink-0" onClick={() => setAdminOpen(true)}
              disabled={!!busy}>设置</button>
          </div>

          <FrameGenPanel connection={status.connection} frame={frame} job={status.job} busy={!!busy}
            mode={mode} engine={engine} prompt={prompt} onMode={changeMode} onEngine={setEngine}
            onPrompt={setPrompt} onInspect={inspect} onGenerate={generate} onPrepare={prepare}
            onPlace={place} onDiscard={() => void run('正在清理图像…', () => ipc.discard())}
          />

          {busy && <p role="status" className="text-xs text-slate-300">{busy}</p>}
          {notice && (
            <p role={notice.error ? 'alert' : 'status'} className={`text-xs ${notice.error ? 'text-rose-300' : 'text-emerald-300'}`}>
              {notice.message}
            </p>
          )}
          {status.job === 'uncertain' && (
            <p className="text-xs text-amber-200">请确认 CDR 是否已置入，避免重复导入。</p>
          )}
        </div>
      </main>
      {adminOpen && <AdminLockModal onClose={() => setAdminOpen(false)} onSave={() => {
        setAdminOpen(false);
        setNotice({ message: '会话设置已应用。', error: false });
        void refreshStatus();
      }} />}
    </div>
  );
}
