import type { FormEvent } from 'react';
import type { Connection, Engine, Frame, JobStage, Mode } from '../ipc';

const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 });

interface FrameGenPanelProps {
  connection: Connection;
  frame: Frame | null;
  job: JobStage;
  busy: boolean;
  mode: Mode;
  engine: Engine;
  prompt: string;
  onMode: (mode: Mode) => void;
  onEngine: (engine: Engine) => void;
  onPrompt: (prompt: string) => void;
  onInspect: () => void;
  onGenerate: () => void;
  onPrepare: () => void;
  onPlace: () => void;
  onDiscard: () => void;
}

export function FrameGenPanel({
  connection, frame, job, busy, mode, engine, prompt, onMode, onEngine, onPrompt, onInspect,
  onGenerate, onPrepare, onPlace, onDiscard,
}: FrameGenPanelProps) {
  const widthRatio = frame?.aspectRatio;
  const wide = widthRatio !== undefined && ['1:4', '4:1', '1:8', '8:1'].includes(widthRatio);
  const overseas = engine === 'codex' || engine === 'nanobanana' || (engine === 'auto' && wide);
  const needsWideFrame = mode === 'sign' && frame !== null && !wide;
  const codexMismatch = engine === 'codex' && widthRatio !== undefined
    && !['1:1', '3:2', '2:3'].includes(widthRatio);
  const canGenerate = !busy && job === 'none' && frame !== null && prompt.trim().length > 0
    && !needsWideFrame && !codexMismatch && (overseas ? connection === 'ready'
      : connection === 'ready' || connection === 'domesticOnly');

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (canGenerate) onGenerate();
  }

  const modes = [
    { value: 'frame', label: '选框生图' },
    { value: 'sign', label: '门头底纹' },
  ] as const;

  return (
    <form onSubmit={submit} className="space-y-3.5">
      <div className="grid grid-cols-2 gap-1 rounded-lg border border-slate-800 bg-slate-950 p-1" role="group" aria-label="生成模式">
        {modes.map(({ value, label }) => (
          <button
            key={value}
            type="button"
            aria-pressed={mode === value}
            onClick={() => onMode(value)}
            disabled={busy || job !== 'none'}
            className={`rounded-md px-2 py-1.5 text-sm disabled:opacity-60 ${mode === value
              ? 'bg-slate-800 font-semibold text-emerald-300' : 'text-slate-300 hover:bg-slate-900'}`}
          >{label}</button>
        ))}
      </div>

      <div className="flex items-center gap-2 rounded-md border border-slate-800 bg-slate-900 px-3 py-2">
        <div className="min-w-0 flex-1">
          <div className="text-xs text-slate-400">CDR 选框</div>
          <div className="mt-0.5 text-xs font-medium tabular-nums text-slate-100">
            {frame ? `${number.format(frame.widthMm)} × ${number.format(frame.heightMm)} mm · ${frame.aspectRatio}` : '等待读取'}
          </div>
        </div>
        <button type="button" className="action shrink-0 px-2! py-1! text-xs!" onClick={onInspect}
          disabled={busy || job !== 'none'}>读取选框</button>
      </div>

      <label className="block space-y-1">
        <span className="text-xs font-medium text-slate-300">生图引擎</span>
        <select value={engine} onChange={event => onEngine(event.target.value as Engine)}
          className="field" disabled={busy || job !== 'none'}>
          <option value="auto">{mode === 'sign' ? '自动 · Nano Banana 3' : '自动选择'}</option>
          <option value="jimeng" disabled={mode === 'sign' || wide}>即梦</option>
          <option value="codex" disabled={mode === 'sign' || wide}>ChatGPT / Codex</option>
          <option value="nanobanana">Nano Banana 3</option>
        </select>
      </label>

      <label className="block space-y-1">
        <span className="text-xs font-medium text-slate-300">画面描述</span>
        <textarea value={prompt} onChange={event => onPrompt(event.target.value)} maxLength={2000}
          className="field min-h-20 resize-y" disabled={busy || job !== 'none'}
          placeholder={mode === 'sign' ? '如红金餐饮门头底纹，留出店名区域' : '如暖白纹理背景，右侧留白'} />
      </label>

      {needsWideFrame && <p className="text-xs text-amber-200">请选择 1:4、4:1、1:8 或 8:1 的图框。</p>}
      {codexMismatch && <p className="text-xs text-amber-200">Codex 支持 1:1、3:2、2:3。</p>}
      {overseas && connection === 'domesticOnly' && <p className="text-xs text-amber-200">等待海外隧道恢复。</p>}

      {job === 'none' && <button className="action primary w-full" disabled={!canGenerate}>生成并下载</button>}
      {job !== 'none' && (
        <div className="flex gap-2">
          {job === 'download' && (
            <button type="button" className="action primary flex-1" onClick={onPrepare} disabled={busy}>
              继续下载和转换
            </button>
          )}
          {job === 'ready' && (
            <button type="button" className="action primary flex-1" onClick={onPlace} disabled={busy}>
              确认置入选框
            </button>
          )}
          <button type="button" className="action" onClick={onDiscard} disabled={busy}>
            {job === 'uncertain' ? '已检查画布，关闭任务' : '放弃图像'}
          </button>
        </div>
      )}
    </form>
  );
}
