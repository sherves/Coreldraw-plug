import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import type { Connection } from '../ipc';
import { AdminLockModal } from './AdminLockModal';
import { collapseShortcut } from './DockHeader';

const connectionLabels: Record<Connection, string> = {
  signedOut: '未登录',
  connecting: '正在连接',
  domesticOnly: '店员已登录，云端重连中',
  ready: '店员已登录，云端已连接',
};

export interface Notice {
  message: string;
  error: boolean;
}

interface SettingsDrawerProps {
  connection: Connection;
  topmost: boolean;
  busy: string;
  notice: Notice | null;
  onConnect: (token: string) => void;
  onDisconnect: () => void;
  onTopmost: () => void;
  onAdminSaved: () => void;
  onClose: () => void;
}

export function SettingsDrawer({
  connection, topmost, busy, notice, onConnect, onDisconnect, onTopmost, onAdminSaved, onClose,
}: SettingsDrawerProps) {
  const drawer = useRef<HTMLDialogElement>(null);
  const [adminOpen, setAdminOpen] = useState(false);
  const signedIn = connection === 'ready' || connection === 'domesticOnly';
  const connecting = connection === 'connecting';

  useEffect(() => {
    const element = drawer.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || connecting) return;
    const form = event.currentTarget;
    const token = String(new FormData(form).get('token') ?? '').trim();
    form.reset();
    onConnect(token);
  }

  return (
    <dialog ref={drawer} className="settings-drawer" aria-labelledby="settings-heading"
      onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
      <header className="dialog-heading">
        <h2 id="settings-heading">设置</h2>
        <button type="button" className="icon-button close-button" aria-label="关闭设置" title="关闭设置"
          disabled={!!busy} onClick={onClose}>×</button>
      </header>
      <div className="settings-content">
        <section className="settings-section" aria-labelledby="staff-heading">
          <h3 id="staff-heading">店员连接</h3>
          <p>{connectionLabels[connection]}</p>
          {signedIn ? (
            <button type="button" className="action" disabled={!!busy} onClick={onDisconnect}>退出账号</button>
          ) : (
            <form onSubmit={submit}>
              <label className="option-field" htmlFor="shop-token">
                <span>店员口令</span>
                <input id="shop-token" name="token" type="password" className="field"
                  autoComplete="off" spellCheck={false} maxLength={43} required disabled={!!busy || connecting} />
              </label>
              <button className="action" disabled={!!busy || connecting}>连接</button>
            </form>
          )}
        </section>
        <section className="settings-section" aria-labelledby="window-heading">
          <h3 id="window-heading">窗口</h3>
          <label className="checkbox-label">
            <input type="checkbox" checked={topmost} onChange={onTopmost} />始终置顶
          </label>
          <p>出图猫窗口聚焦时按 <kbd>{collapseShortcut}</kbd> 折叠或展开。</p>
        </section>
        <section className="settings-section" aria-labelledby="advanced-heading">
          <h3 id="advanced-heading">管理员</h3>
          <p>解锁后可查看或修改本次会话的订阅源与 CMYK ICC 文件。</p>
          <button type="button" className="action" disabled={!!busy || connecting}
            onClick={() => setAdminOpen(true)}>管理员解锁</button>
        </section>
        {busy && <p role="status" className="field-hint">{busy}</p>}
        {notice && <p role={notice.error ? 'alert' : 'status'} className="field-hint">{notice.message}</p>}
      </div>
      {adminOpen && <AdminLockModal onClose={() => setAdminOpen(false)} onSave={() => {
        setAdminOpen(false);
        onAdminSaved();
      }} />}
    </dialog>
  );
}
