import { useEffect, useState } from 'react';
import type { Candidate, CandidateCount } from '../ipc';
import { frameSize } from './FrameGenPanel';

export const historyLimit = 16;

function GenerationTimer({ started }: { started: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  return <span className="elapsed" aria-label="已用时间">{Math.max(0, Math.floor((now - started) / 1000))} 秒</span>;
}

interface CandidateGalleryProps {
  candidates: Candidate[];
  history: Candidate[];
  selectedId: string | null;
  historical: boolean;
  pending: { started: number; count: CandidateCount } | null;
  locked: boolean;
  onSelect: (id: string) => void;
  onPreview: (id: string) => void;
  onShowLatest: () => void;
}

export function CandidateGallery({
  candidates, history, selectedId, historical, pending, locked, onSelect, onPreview, onShowLatest,
}: CandidateGalleryProps) {
  const size = pending?.count ?? candidates.length;
  return (
    <>
      <section className="candidate-section" aria-labelledby="candidate-heading" aria-busy={!!pending}>
        <div className="section-heading">
          <h2 id="candidate-heading">候选预览</h2>
          {pending ? (
            <span className="candidate-progress">
              <span className="status-dot working" aria-hidden="true" />生成中 <GenerationTimer started={pending.started} />
            </span>
          ) : historical ? (
            <button type="button" className="action latest-button" onClick={onShowLatest} disabled={locked}>返回本批</button>
          ) : size > 0 && <span>{size} 张</span>}
        </div>
        <div className={`candidate-grid${size <= 1 ? ' single' : ''}`}>
          {pending ? Array.from({ length: pending.count }, (_, index) => (
            <div className="candidate-tile skeleton" key={index} aria-hidden="true" />
          )) : candidates.map((candidate, index) => (
            <div className="candidate-tile" key={candidate.id}>
              <button type="button" className="candidate-choose" aria-pressed={selectedId === candidate.id}
                aria-label={`选中候选图 ${index + 1}，${frameSize(candidate.frame)}`}
                disabled={locked} onClick={() => onSelect(candidate.id)}>
                <img src={candidate.previewUrl} alt="" draggable={false} />
              </button>
              <button type="button" className="icon-button zoom-button" aria-label={`放大候选图 ${index + 1}`}
                title="查看原图" disabled={locked} onClick={() => onPreview(candidate.id)}>
                <span className="zoom-icon" aria-hidden="true" />
              </button>
            </div>
          ))}
          {!pending && size === 0 && (
            <div className="candidate-empty">
              <span className="empty-image-icon" aria-hidden="true" />
              <p>生成后可在这里预览并挑选图片</p>
            </div>
          )}
        </div>
      </section>

      <section className="history-section" aria-labelledby="history-heading">
        <div className="section-heading">
          <h2 id="history-heading">会话历史</h2>
          <span>{history.length} / {historyLimit}</span>
        </div>
        {history.length > 0 && <div className="filmstrip">
          {history.map((candidate, index) => (
            <button type="button" key={candidate.id} aria-pressed={selectedId === candidate.id}
              title={frameSize(candidate.frame)} aria-label={`历史图片 ${index + 1}，${frameSize(candidate.frame)}`}
              disabled={locked} onClick={() => onSelect(candidate.id)}>
              <img src={candidate.previewUrl} alt="" draggable={false} />
            </button>
          ))}
        </div>}
      </section>
    </>
  );
}
