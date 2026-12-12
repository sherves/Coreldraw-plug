import { useEffect, useState } from 'react';
import { ipc } from '../ipc';
import type { ArtworkResult, ArtworkSource, ArtworkTask } from '../ipc';

type Operation = ArtworkTask['operation'];
const labels: Record<Operation, { title: string; generate: string; apply: string }> = {
  cutout: { title: '透明素材与刀线', generate: '生成透明素材', apply: '将透明素材与刀线置入 CDR' },
  upscale: { title: '高清重绘', generate: '生成高清预览', apply: '转 CMYK 并原位替换旧图' },
  vector_cleanup: { title: '模糊转矢量', generate: '洗净图像并预览', apply: '转成 CDR 矢量曲线并置入' },
};

interface ArtworkPanelProps {
  operation: Operation;
  ready: boolean;
  busy: boolean;
  result: ArtworkResult | null;
  onGenerate: (task: ArtworkTask) => void;
  onApply: () => void;
}

export function ArtworkPanel({ operation, ready, busy, result, onGenerate, onApply }: ArtworkPanelProps) {
  const [prompt, setPrompt] = useState('');
  const [bleed, setBleed] = useState('2.0');
  const [resolution, setResolution] = useState<'4K' | '8K'>('4K');
  const [redraw, setRedraw] = useState(false);
  const [color, setColor] = useState(false);
  const [selected, setSelected] = useState<ArtworkSource | null>(null);
  const options = labels[operation];
  const offset = Number(bleed);
  const valid = operation !== 'cutout' || (!!prompt.trim() && !!bleed && offset >= -1 && offset <= 10);
  const metadata = result ?? selected;

  useEffect(() => {
    if (operation === 'cutout' || busy) return;
    let disposed = false;
    let timer: number;
    async function poll() {
      const value = await ipc.inspectArtworkSource().catch(() => null);
      if (!disposed) {
        setSelected(value);
        timer = window.setTimeout(poll, 1500);
      }
    }
    void poll();
    return () => { disposed = true; window.clearTimeout(timer); };
  }, [operation, busy]);

  function generate() {
    switch (operation) {
      case 'cutout':
        onGenerate({ operation, prompt, bleed: offset });
        break;
      case 'upscale':
        onGenerate({ operation, prompt: redraw ? prompt : '', resolution, style: redraw ? 'redraw' : 'preserve' });
        break;
      case 'vector_cleanup':
        onGenerate({ operation, style: color ? 'flat_color' : 'monochrome' });
        break;
    }
  }

  return (
    <div className="artwork-panel">
      <header>
        <h2>{options.title}</h2>
        <p>{operation === 'cutout' ? 'Nano Banana 3 生成素材，透明边缘与刀线在本机处理。'
          : '请在 CorelDRAW 中选中一张位图。确认写入前，画布保持原样。'}</p>
      </header>
      {operation === 'upscale' && (
        <div className="artwork-options">
          <label>处理方式
            <select className="field" disabled={busy} value={redraw ? 'redraw' : 'preserve'}
              onChange={event => setRedraw(event.target.value === 'redraw')}>
              <option value="preserve">保原貌超分</option><option value="redraw">AI 材质重绘</option>
            </select>
          </label>
          <label>分辨率
            <select className="field" disabled={busy} value={resolution}
              onChange={event => setResolution(event.target.value === '8K' ? '8K' : '4K')}>
              <option value="4K">4K</option><option value="8K">8K</option>
            </select>
          </label>
        </div>
      )}
      {operation === 'vector_cleanup' && (
        <label>净底样式
          <select className="field" disabled={busy} value={color ? 'color' : 'mono'}
            onChange={event => setColor(event.target.value === 'color')}>
            <option value="mono">单色刻字 / 激光镂空</option><option value="color">彩色扁平标志</option>
          </select>
        </label>
      )}
      {(operation === 'cutout' || (operation === 'upscale' && redraw)) && (
        <label>{operation === 'cutout' ? '主体描述' : '补充描述（可选）'}
          <textarea className="field prompt" maxLength={2000} value={prompt} disabled={busy}
            onChange={event => setPrompt(event.target.value)} />
        </label>
      )}
      {operation === 'cutout' && (
        <label>刀线偏移（mm）
          <input className="field" type="number" min="-1" max="10" step="0.1" value={bleed} disabled={busy}
            onChange={event => setBleed(event.target.value)} />
        </label>
      )}
      {metadata?.pixelWidth && metadata.pixelHeight && (
        <p>原图 {metadata.pixelWidth} × {metadata.pixelHeight} px
          {metadata.dpi && ` · 当前尺寸 ${Math.round(metadata.dpi)} DPI${metadata.dpi < 75 ? '（清晰度偏低）' : ''}`}</p>
      )}
      <button type="button" className="action" disabled={!ready || busy || !valid || (operation !== 'cutout' && !selected)}
        onClick={generate}>{options.generate}</button>
      {result && <>
        <ArtworkPreview key={result.id} result={result} />
        <button type="button" className="action primary" disabled={!ready || busy} onClick={onApply}>{options.apply}</button>
      </>}
      {operation === 'vector_cleanup' && (
        <p>适合标志、印章、雕花纹样、艺术字、扁平卡通。真人或菜品实拍请使用「高清重绘」。</p>
      )}
    </div>
  );
}

function ArtworkPreview({ result }: { result: ArtworkResult }) {
  const [pivot, setPivot] = useState(50);
  const [zoom, setZoom] = useState(false);
  const [detailed, setDetailed] = useState<{ reference?: string; output: string } | null>(null);
  const [detailFailed, setDetailFailed] = useState(false);
  useEffect(() => {
    if (!zoom) {
      setDetailed(null);
      setDetailFailed(false);
      return;
    }
    let disposed = false;
    const urls: string[] = [];
    async function load() {
      try {
        const output = await ipc.artworkImage(result.id, false);
        const reference = result.referenceUrl ? await ipc.artworkImage(result.id, true) : null;
        if (disposed) return;
        const original = URL.createObjectURL(new Blob([output]));
        urls.push(original);
        let before;
        if (reference) {
          before = URL.createObjectURL(new Blob([reference], { type: 'image/png' }));
          urls.push(before);
        }
        setDetailed({ output: original, reference: before });
      } catch {
        if (!disposed) setDetailFailed(true);
      }
    }
    void load();
    return () => { disposed = true; urls.forEach(url => URL.revokeObjectURL(url)); };
  }, [result.id, result.referenceUrl, zoom]);
  return (
    <div className="artwork-preview">
      <div className="artwork-compare" data-zoom={zoom}>
        <img src={detailed?.output ?? result.previewUrl} alt="生成后预览" />
        {result.referenceUrl && <img src={detailed?.reference ?? result.referenceUrl} alt="生成前原图"
          style={{ clipPath: `inset(0 ${100 - pivot}% 0 0)` }} />}
        {result.referenceUrl && <span className="artwork-separator" style={{ left: `${pivot}%` }} />}
      </div>
      <div className="artwork-options">
        {result.referenceUrl && <label>原图 / 生成图<input type="range" min="0" max="100" value={pivot}
          onChange={event => setPivot(Number(event.target.value))} /></label>}
        <button type="button" className="action" aria-pressed={zoom} onClick={() => setZoom(!zoom)}>
          {zoom ? '恢复适应窗口' : '放大预览'}
        </button>
      </div>
      {zoom && !detailed && <p role="status">{detailFailed ? '无法读取原图，当前显示缩略预览。' : '正在读取原图细节…'}</p>}
    </div>
  );
}
