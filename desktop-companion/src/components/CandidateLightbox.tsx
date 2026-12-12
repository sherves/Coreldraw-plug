import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { errorMessage, ipc } from '../ipc';
import type { Candidate } from '../ipc';
import { frameSize } from './FrameGenPanel';

function imageType(bytes: ArrayBuffer): string {
  const header = new Uint8Array(bytes, 0, Math.min(bytes.byteLength, 12));
  if (header[0] === 0xff && header[1] === 0xd8 && header[2] === 0xff) return 'image/jpeg';
  if (header[0] === 0x89 && header[1] === 0x50 && header[2] === 0x4e && header[3] === 0x47) return 'image/png';
  if (header.length === 12 && String.fromCharCode(...header.slice(0, 4)) === 'RIFF'
    && String.fromCharCode(...header.slice(8)) === 'WEBP') return 'image/webp';
  return '';
}

export function CandidateLightbox({ candidate, onClose }: { candidate: Candidate; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const image = useRef<HTMLImageElement>(null);
  const anchor = useRef<{ x: number; y: number; dx: number; dy: number } | null>(null);
  const [original, setOriginal] = useState<string | null>(null);
  const [message, setMessage] = useState('正在读取原图…');
  const [zoom, setZoom] = useState(1);
  const [bounds, setBounds] = useState({ width: 0, height: 0 });
  const [natural, setNatural] = useState({ width: 0, height: 0 });

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  useEffect(() => {
    let closed = false;
    let url: string | undefined;
    async function loadOriginal() {
      try {
        const bytes = await ipc.candidateImage(candidate.id);
        if (closed) return;
        if (!(bytes instanceof ArrayBuffer) || bytes.byteLength === 0) throw new Error('原图数据为空或格式无效。');
        url = URL.createObjectURL(new Blob([bytes], { type: imageType(bytes) }));
        setOriginal(url);
      } catch (failure) {
        if (!closed) setMessage(errorMessage(failure, '原图暂不可用，当前显示缩略预览。'));
      }
    }
    void loadOriginal();
    return () => {
      closed = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [candidate.id]);

  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    const observer = new ResizeObserver(() => {
      setBounds({ width: element.clientWidth, height: element.clientHeight });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const changeZoom = useCallback((factor: number, x?: number, y?: number) => {
    const area = viewport.current?.getBoundingClientRect();
    const picture = image.current?.getBoundingClientRect();
    if (area && picture && picture.width && picture.height) {
      const clientX = x ?? area.left + area.width / 2;
      const clientY = y ?? area.top + area.height / 2;
      anchor.current = {
        x: clientX,
        y: clientY,
        dx: (clientX - picture.left) / picture.width,
        dy: (clientY - picture.top) / picture.height,
      };
    }
    setZoom(current => Math.max(1, Math.min(current * factor, 8)));
  }, []);

  useEffect(() => {
    const element = viewport.current;
    if (!element) return;
    function wheel(event: WheelEvent) {
      if (event.deltaY === 0) return;
      event.preventDefault();
      changeZoom(event.deltaY < 0 ? 1.15 : 1 / 1.15, event.clientX, event.clientY);
    }
    element.addEventListener('wheel', wheel, { passive: false });
    return () => element.removeEventListener('wheel', wheel);
  }, [changeZoom]);

  useLayoutEffect(() => {
    const point = anchor.current;
    const picture = image.current?.getBoundingClientRect();
    if (point && picture) {
      viewport.current?.scrollBy(picture.left + point.dx * picture.width - point.x,
        picture.top + point.dy * picture.height - point.y);
    }
    anchor.current = null;
  }, [zoom]);

  const fit = natural.width && natural.height && Math.min(bounds.width / natural.width, bounds.height / natural.height, 1);
  return (
    <dialog ref={dialog} className="lightbox" aria-labelledby="lightbox-heading"
      onCancel={event => { event.preventDefault(); onClose(); }}>
      <div className="lightbox-layout">
        <header className="dialog-heading">
          <div>
            <h2 id="lightbox-heading">图片预览</h2>
            <p>{frameSize(candidate.frame)} · {candidate.frame.aspectRatio}</p>
          </div>
          <button type="button" className="icon-button close-button" aria-label="关闭图片预览"
            title="关闭图片预览（Esc）" onClick={onClose} autoFocus>×</button>
        </header>
        <div className="lightbox-viewport" ref={viewport} tabIndex={0} aria-label="图片区域，滚轮缩放">
          <img ref={image} src={original ?? candidate.previewUrl} alt="候选图片" draggable={false}
            style={fit ? { width: natural.width * fit * zoom, height: natural.height * fit * zoom } : undefined}
            onLoad={event => {
              const element = event.currentTarget;
              setNatural({ width: element.naturalWidth, height: element.naturalHeight });
              if (original && element.src === original) setMessage('');
            }}
            onError={() => {
              if (original) {
                URL.revokeObjectURL(original);
                setOriginal(null);
                setMessage('原图无法预览，当前显示缩略图。');
              } else {
                setMessage('图片无法预览。');
              }
            }} />
        </div>
        <footer className="lightbox-footer">
          <p role="status">{message || '原图 · 滚轮缩放'}</p>
          <div className="zoom-controls" role="group" aria-label="预览缩放">
            <button type="button" className="icon-button" aria-label="缩小" disabled={zoom <= 1}
              onClick={() => changeZoom(1 / 1.25)}>−</button>
            <button type="button" className="action zoom-reset" title="适应窗口" aria-label="恢复适应窗口"
              onClick={() => { anchor.current = null; setZoom(1); }}>
              {Math.round(zoom * 100)}%
            </button>
            <button type="button" className="icon-button" aria-label="放大" disabled={zoom >= 8}
              onClick={() => changeZoom(1.25)}>+</button>
          </div>
        </footer>
      </div>
    </dialog>
  );
}
