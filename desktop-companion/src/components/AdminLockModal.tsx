import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { errorCode, errorMessage, ipc } from '../ipc';
import type { AdminSettings } from '../ipc';

interface AdminLockModalProps {
  onClose: () => void;
  onSave: () => void;
}

export function AdminLockModal({ onClose, onSave }: AdminLockModalProps) {
  const element = useRef<HTMLDialogElement>(null);
  const [settings, setSettings] = useState<AdminSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const dialog = element.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  const grant = settings?.grant;
  useEffect(() => {
    if (!grant) return;
    const expires = window.setTimeout(() => {
      setSettings(null);
      setError('设置已锁定，请重新输入管理员密码。');
    }, 300_000);
    return () => {
      window.clearTimeout(expires);
      void ipc.lock(grant).catch(() => undefined);
    };
  }, [grant]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setError('');
    setBusy(true);
    const form = event.currentTarget;
    const values = new FormData(form);
    try {
      if (settings) {
        await ipc.saveSettings(settings.grant, {
          bootstrapUrl: String(values.get('bootstrapUrl') ?? ''),
          iccPath: String(values.get('iccPath') ?? ''),
        });
        onSave();
      } else {
        const password = String(values.get('password') ?? '');
        form.reset();
        setSettings(await ipc.unlock(password));
      }
    } catch (failure) {
      if (errorCode(failure) === 403) setSettings(null);
      setError(errorMessage(failure, '无法更新管理员设置。'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog ref={element} aria-labelledby="admin-heading"
      onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}
      className="m-auto w-[calc(100%-2rem)] max-w-sm rounded-xl border border-slate-700 bg-slate-900 p-4 text-slate-100 shadow-xl backdrop:bg-black/60">
      <h2 id="admin-heading" className="text-base font-semibold">
        {settings ? '订阅与印刷设置' : '管理员解锁'}
      </h2>
      <form key={settings ? 'settings' : 'locked'} onSubmit={submit} className="mt-3 space-y-3">
        {settings ? (
          <>
            <label className="block space-y-1">
              <span className="text-xs text-slate-300">国内订阅网关 · 本次会话覆盖</span>
              <input name="bootstrapUrl" className="field" type="url" spellCheck={false}
                defaultValue={settings.overrides.bootstrapUrl} maxLength={2048}
                placeholder={settings.defaultBootstrapUrl || 'https://网关域名'} disabled={busy} />
              <span className="block break-all text-xs text-slate-400">
                {settings.defaultBootstrapUrl ? `安装默认地址 ${settings.defaultBootstrapUrl}` : '安装时未配置默认地址'}
              </span>
              <span className="block text-xs text-slate-400">
                订阅路径 /api/v1/bootstrap。切换网关后须重新输入店员口令。
              </span>
            </label>
            <label className="block space-y-1">
              <span className="text-xs text-slate-300">CMYK ICC 文件 · 本次会话覆盖</span>
              <input name="iccPath" className="field" spellCheck={false} maxLength={1024}
                defaultValue={settings.overrides.iccPath} placeholder="JapanColor2011Coated.icc"
                disabled={busy} />
            </label>
          </>
        ) : (
          <label className="block space-y-1">
            <span className="text-xs text-slate-300">管理员密码</span>
            <input name="password" className="field" type="password" autoComplete="off"
              maxLength={512} autoFocus required disabled={busy} />
          </label>
        )}
        {error && <p role="alert" className="text-xs text-rose-300">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="action" onClick={onClose} disabled={busy}>关闭</button>
          <button className="action primary" disabled={busy}>
            {busy ? '处理中…' : settings ? '应用并锁定' : '解锁'}
          </button>
        </div>
      </form>
    </dialog>
  );
}
