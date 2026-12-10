import { invoke } from '@tauri-apps/api/core';

export type Connection = 'signedOut' | 'connecting' | 'domesticOnly' | 'ready';
export type Snap = 'disabled' | 'waiting' | 'attached' | 'unavailable';
export type JobStage = 'none' | 'download' | 'ready' | 'uncertain';
export type Mode = 'frame' | 'sign';
export type Engine = 'auto' | 'jimeng' | 'codex' | 'nanobanana';

export interface AppStatus {
  connection: Connection;
  snap: Snap;
  job: JobStage;
}

export interface Frame {
  centerXMm: number;
  centerYMm: number;
  widthMm: number;
  heightMm: number;
  objectType: 'rect_frame' | 'curve_container';
  aspectRatio: string;
}

export interface PowerclipResult {
  placed: boolean;
  powerClipId: string;
  undoGroupId: string;
}

export interface Overrides {
  bootstrapUrl: string;
  iccPath: string;
}

export interface AdminSettings {
  grant: string;
  defaultBootstrapUrl: string;
  overrides: Overrides;
}

export const ipc = {
  status: () => invoke<AppStatus>('get_status'),
  snap: (enabled: boolean) => invoke<Snap>('set_snap', { enabled }),
  topmost: (enabled: boolean) => invoke<void>('set_topmost', { enabled }),
  collapsed: (collapsed: boolean) => invoke<void>('set_collapsed', { collapsed }),
  connect: (token: string) => invoke<void>('connect_staff', { token }),
  disconnect: () => invoke<void>('disconnect_staff'),
  inspect: () => invoke<Frame>('inspect_frame'),
  generate: (mode: Mode, engine: Engine, prompt: string) =>
    invoke<Frame>('generate_frame', { mode, engine, prompt }),
  prepare: () => invoke<void>('prepare_image'),
  place: () => invoke<PowerclipResult>('place_image'),
  discard: () => invoke<void>('discard_image'),
  unlock: (password: string) => invoke<AdminSettings>('unlock_admin', { password }),
  saveSettings: (grant: string, overrides: Overrides) => invoke<void>('save_admin', { grant, overrides }),
  lock: (grant: string) => invoke<void>('lock_admin', { grant }),
};

export function errorMessage(error: unknown, fallback = '操作失败，请重试。'): string {
  if (typeof error === 'object' && error !== null && 'message' in error && typeof error.message === 'string') {
    return error.message;
  }
  return fallback;
}

export function errorCode(error: unknown): number | undefined {
  if (typeof error === 'object' && error !== null && 'code' in error && typeof error.code === 'number') {
    return error.code;
  }
  return undefined;
}
