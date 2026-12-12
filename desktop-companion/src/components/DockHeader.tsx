import { useRef } from 'react';
import type { PointerEvent } from 'react';
import type { Connection, Snap } from '../ipc';

const connections: Record<Connection, { label: string; tone: string }> = {
  signedOut: { label: '未登录', tone: 'idle' },
  connecting: { label: '正在连接', tone: 'working' },
  domesticOnly: { label: '云端重连中', tone: 'working' },
  ready: { label: '云端就绪', tone: 'ready' },
};

const snapDescriptions: Record<Snap, string> = {
  disabled: '吸附到 CorelDRAW',
  waiting: '等待 CorelDRAW 窗口，点击取消吸附',
  attached: '正在跟随 CorelDRAW，点击取消吸附',
  unavailable: '当前环境无法启用吸附',
};

export const collapseShortcut = 'Ctrl+Alt+K';

interface DockHeaderProps {
  connection: Connection;
  cdrVersion?: string | null;
  snap: Snap;
  collapsed: boolean;
  settingsDisabled: boolean;
  onDrag: (stillPressed: () => boolean) => void;
  onSnap: () => void;
  onCollapse: () => void;
  onSettings: () => void;
  onClose: () => void;
}

export function DockHeader({
  connection, cdrVersion, snap, collapsed, settingsDisabled, onDrag, onSnap, onCollapse, onSettings, onClose,
}: DockHeaderProps) {
  const press = useRef<{ id: number; x: number; y: number; dragging: boolean } | null>(null);
  const state = connections[connection];
  const pinned = snap === 'attached' || snap === 'waiting';
  const version = cdrVersion?.trim();
  const versionLabel = version && (/^(cdr|coreldraw)\b/i.test(version) ? version : `CDR ${version}`);

  function pointerDown(event: PointerEvent<HTMLDivElement>) {
    if (!event.isPrimary || event.button !== 0) return;
    // Cancel compatibility mouse events so Tauri's own drag-region listener doesn't run as well.
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    press.current = { id: event.pointerId, x: event.screenX, y: event.screenY, dragging: false };
  }

  function pointerMove(event: PointerEvent<HTMLDivElement>) {
    const pointer = press.current;
    if (!pointer || pointer.id !== event.pointerId || pointer.dragging) return;
    if (!(event.buttons & 1)) {
      press.current = null;
      return;
    }
    if (Math.hypot(event.screenX - pointer.x, event.screenY - pointer.y) < 4) return;
    pointer.dragging = true;
    const grip = event.currentTarget;
    onDrag(() => {
      if (press.current !== pointer) return false;
      press.current = null;
      if (grip.hasPointerCapture(pointer.id)) grip.releasePointerCapture(pointer.id);
      return true;
    });
  }

  function endPress(event: PointerEvent<HTMLDivElement>) {
    if (press.current?.id === event.pointerId) press.current = null;
  }

  if (collapsed) {
    return (
      <button type="button" className="collapsed-capsule" onClick={onCollapse}
        aria-label="展开 CDR 印前伴侣" aria-expanded={false} aria-keyshortcuts="Control+Alt+K"
        title={`展开伴侣（${collapseShortcut}）`}>
        <span className={`status-dot ${state.tone}`} aria-hidden="true" />
        <span>展开</span>
        <span className="chevron" aria-hidden="true" />
      </button>
    );
  }

  return (
    <header className="dock-header">
      <div className="drag-grip" data-tauri-drag-region
        onPointerDown={pointerDown} onPointerMove={pointerMove}
        onPointerUp={endPress} onPointerCancel={endPress} onLostPointerCapture={endPress}
        onMouseDownCapture={event => event.stopPropagation()}>
        <h1>CDR 印前伴侣</h1>
        <div className="cloud-status">
          <span className={`status-dot ${state.tone}`} aria-hidden="true" />
          <span>{state.label}</span>
          {versionLabel && <span className="cdr-version" title={versionLabel}>{versionLabel}</span>}
        </div>
      </div>
      <div className="window-tools">
        <button type="button" className="action pin-button" title={snapDescriptions[snap]}
          aria-pressed={pinned} disabled={snap === 'unavailable'} onClick={onSnap}>
          <span className="pin-icon" aria-hidden="true" />吸附
        </button>
        <button type="button" className="icon-button" onClick={onCollapse} aria-label="折叠"
          aria-expanded={true} aria-controls="workspace" aria-keyshortcuts="Control+Alt+K"
          title={`折叠伴侣（${collapseShortcut}）`}>
          <span className="chevron" aria-hidden="true" />
        </button>
        <button type="button" className="icon-button settings-button" onClick={onSettings}
          aria-label="设置" aria-haspopup="dialog" title="设置" disabled={settingsDisabled}>
          <span aria-hidden="true">⚙︎</span>
        </button>
        <button type="button" className="icon-button close-button" onClick={onClose}
          aria-label="关闭伴侣" title="关闭伴侣">
          <span aria-hidden="true">×</span>
        </button>
      </div>
    </header>
  );
}
