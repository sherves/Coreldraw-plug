import type { FormEvent } from 'react';
import type { CandidateCount, Connection, Engine, Frame, Mode } from '../ipc';

const number = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 });
const wideRatios = ['1:4', '4:1', '1:8', '8:1'];

const models = {
  nanobanana: { label: 'Nano Banana 3', counts: [1, 2, 4], defaultCount: 1 },
  jimeng: { label: '即梦', counts: [1, 4], defaultCount: 4, pending: '即梦生图服务尚未部署。' },
  codex: { label: 'Codex 订阅', counts: [1, 4], defaultCount: 4, pending: 'Codex 订阅桥接尚未部署。' },
} satisfies Record<Engine, { label: string; counts: CandidateCount[]; defaultCount: CandidateCount; pending?: string }>;

const styles = ['餐饮门头', '喜庆促销', '党建文化', '金属立体', '国潮底纹', '极简展板'];
const promptLimit = 2000;

export function modelDefaultCount(engine: Engine): CandidateCount {
  return models[engine].defaultCount;
}

export function generationHint(connection: Connection, frame: Frame | null, mode: Mode, engine: Engine): string {
  const model = models[engine];
  if ('pending' in model) return model.pending;
  if (connection === 'signedOut') return '请在设置中连接店员账号。';
  if (connection === 'connecting') return '正在连接店员账号。';
  if (connection === 'domesticOnly') return '等待云端连接恢复。';
  if (mode === 'sign' && frame && !wideRatios.includes(frame.aspectRatio)) {
    return '门头底纹需要 1:4、4:1、1:8 或 8:1 的图框。';
  }
  return '';
}

export function frameSize(frame: Frame): string {
  return `${number.format(frame.widthMm)} × ${number.format(frame.heightMm)} mm`;
}

function Selection({ frame }: { frame: Frame | null }) {
  if (!frame) {
    return <div className="selection-strip"><span className="selection-icon" aria-hidden="true" />
      <span>请在 CDR 中点选目标外框或图片</span>
    </div>;
  }

  const ratio = frame.widthMm / frame.heightMm;
  return (
    <div className="selection-strip">
      <span className="ratio-box" aria-hidden="true">
        <span style={{ width: Math.max(3, Math.min(36, 16 * ratio)), height: Math.max(3, Math.min(16, 36 / ratio)) }} />
      </span>
      <span>{frame.objectType === 'rect_frame' ? '矩形框' : '曲线框'}</span>
      <strong>{frameSize(frame)}</strong>
      <span className="frame-ratio">{frame.aspectRatio}</span>
    </div>
  );
}

interface FrameGenPanelProps {
  connection: Connection;
  frame: Frame | null;
  busy: boolean;
  retry: boolean;
  mode: Mode;
  engine: Engine;
  count: CandidateCount;
  prompt: string;
  onMode: (mode: Mode) => void;
  onEngine: (engine: Engine) => void;
  onCount: (count: CandidateCount) => void;
  onPrompt: (prompt: string) => void;
  onGenerate: () => void;
  onCutout: () => void;
}

export function FrameGenPanel({
  connection, frame, busy, retry, mode, engine, count, prompt, onMode, onEngine, onCount, onPrompt, onGenerate, onCutout,
}: FrameGenPanelProps) {
  const hint = generationHint(connection, frame, mode, engine);
  const canGenerate = !busy && !hint && !!frame && !!prompt.trim();

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (canGenerate) onGenerate();
  }

  return (
    <form className="generation-controls" onSubmit={submit} aria-label="生图设置">
      <Selection frame={frame} />

      <div className="mode-options" role="group" aria-label="生图模式">
        <button type="button" aria-pressed={mode === 'frame'} onClick={() => onMode('frame')} disabled={busy}>框内底图</button>
        <button type="button" aria-pressed={mode === 'sign'} onClick={() => onMode('sign')} disabled={busy}>门头底纹</button>
        <button type="button" disabled={busy} onClick={onCutout}>透明素材 / 刀线</button>
      </div>

      <div className="prompt-heading">
        <label htmlFor="frame-prompt">画面描述</label>
        <span>{prompt.length} / {promptLimit}</span>
      </div>
      <div className="prompt-tags" role="group" aria-label="追加风格到画面描述">
        {styles.map(style => {
          const next = prompt.trimEnd() ? `${prompt.trimEnd()}，${style}` : style;
          return <button className="prompt-tag" key={style} type="button" disabled={busy || next.length > promptLimit}
            onClick={() => onPrompt(next)}>{style}</button>;
        })}
      </div>
      <textarea id="frame-prompt" value={prompt} onChange={event => onPrompt(event.target.value)}
        maxLength={promptLimit} className="field prompt" disabled={busy}
        placeholder={mode === 'sign' ? '例如红金餐饮门头底纹，中间留出店名区域' : '例如暖白肌理底纹，右侧留白'} />

      <div className="generation-options">
        <label className="option-field">
          <span>模型</span>
          <select value={engine} onChange={event => onEngine(event.target.value as Engine)} className="field" disabled={busy}>
            {Object.entries(models).map(([value, model]) =>
              <option key={value} value={value} disabled={'pending' in model}>
                {model.label}{'pending' in model ? ' · 不可用（未部署）' : ''}
              </option>)}
          </select>
        </label>
        <div className="option-field">
          <span id="candidate-count-label">张数</span>
          <div className="count-options" role="group" aria-labelledby="candidate-count-label">
            {models[engine].counts.map(value => (
              <button type="button" key={value} aria-pressed={count === value} onClick={() => onCount(value)}
                disabled={busy} aria-label={`${value} 张`}>{value}</button>
            ))}
          </div>
        </div>
        <button className="action generate-button" disabled={!canGenerate}
          aria-describedby={retry ? 'frame-retry-cost' : undefined}>{retry ? '确认重试' : '生成候选'}</button>
      </div>
      {retry && <p id="frame-retry-cost" className="field-hint">上次任务可能已计费。重试可能发起新的付费生成。</p>}
      {hint && <p className="field-hint">{hint}</p>}
    </form>
  );
}
