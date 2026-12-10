import type { Connection, Snap } from '../ipc';

const connections: Record<Connection, { label: string; color: string }> = {
  signedOut: { label: '未登录', color: 'bg-slate-500' },
  connecting: { label: '正在连接', color: 'bg-amber-300' },
  domesticOnly: { label: '国内通道 · 海外重连中', color: 'bg-amber-300' },
  ready: { label: '隧道已连接', color: 'bg-emerald-400' },
};

const snapDescriptions: Record<Snap, string> = {
  disabled: '启用 CDR 窗口吸附',
  waiting: '吸附已启用，等待 CorelDRAW 窗口',
  attached: '已跟随 CorelDRAW，点击关闭吸附',
  unavailable: '当前平台不支持吸附',
};

interface DockHeaderProps {
  connection: Connection;
  snap: Snap;
  topmost: boolean;
  collapsed: boolean;
  modalOpen: boolean;
  onSnap: () => void;
  onTopmost: () => void;
  onCollapse: () => void;
  onClose: () => void;
}

export function DockHeader({
  connection, snap, topmost, collapsed, modalOpen, onSnap, onTopmost, onCollapse, onClose,
}: DockHeaderProps) {
  const state = connections[connection];
  const attached = snap === 'attached' || snap === 'waiting';

  return (
    <header className="flex h-14 shrink-0 items-center gap-2 border-b border-slate-800 bg-slate-900 px-3">
      <div className="min-w-0 flex-1" data-tauri-drag-region>
        <h1 className="text-xs font-semibold tracking-wide text-slate-100" data-tauri-drag-region>
          CDR 印前伴侣
        </h1>
        <div className="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-300" data-tauri-drag-region>
          <span aria-hidden="true" className={`size-1.5 shrink-0 rounded-full ${state.color}`} />
          <span className="truncate" data-tauri-drag-region>{state.label}</span>
        </div>
      </div>
      <div className="flex gap-1">
        <button
          className={`action px-2! py-1! text-xs! ${attached ? 'border-emerald-600 text-emerald-200' : ''}`}
          title={snapDescriptions[snap]}
          aria-pressed={attached}
          disabled={snap === 'unavailable'}
          onClick={onSnap}
        >吸附</button>
        <button
          className={`action px-2! py-1! text-xs! ${topmost ? 'border-emerald-600 text-emerald-200' : ''}`}
          title={topmost ? '取消置顶' : '窗口置顶'}
          aria-pressed={topmost}
          onClick={onTopmost}
        >置顶</button>
        <button
          className="action px-2! py-1! text-xs!"
          aria-expanded={!collapsed}
          aria-controls="workspace"
          onClick={onCollapse}
          disabled={modalOpen}
        >{collapsed ? '展开' : '折叠'}</button>
        <button className="action px-2! py-1! text-xs!" aria-label="关闭应用" onClick={onClose}>
          <span aria-hidden="true">×</span>
        </button>
      </div>
    </header>
  );
}
