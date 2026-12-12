import { invoke } from '@tauri-apps/api/core';

export type Connection = 'signedOut' | 'connecting' | 'domesticOnly' | 'ready';
export type Snap = 'disabled' | 'waiting' | 'attached' | 'unavailable';
export type JobStage = 'none' | 'download' | 'ready' | 'uncertain';
export type Mode = 'frame' | 'sign';
export type Engine = 'jimeng' | 'codex' | 'nanobanana';
export type CandidateCount = 1 | 2 | 4;

export interface AppStatus {
  connection: Connection;
  snap: Snap;
  job: JobStage;
  cdrVersion?: string | null;
}

export interface Frame {
  centerXMm: number;
  centerYMm: number;
  widthMm: number;
  heightMm: number;
  objectType: 'rect_frame' | 'curve_container';
  aspectRatio: string;
}

export interface Candidate {
  id: string;
  frame: Frame;
  previewUrl: string;
}

export type ArtworkTask =
  | { operation: 'cutout'; prompt: string; bleed: number }
  | { operation: 'upscale'; prompt: string; resolution: '4K' | '8K'; style: 'preserve' | 'redraw' }
  | { operation: 'vector_cleanup'; style: 'monochrome' | 'flat_color' };

export interface ArtworkResult {
  id: string;
  previewUrl: string;
  referenceUrl: string | null;
  pixelWidth: number | null;
  pixelHeight: number | null;
  dpi: number | null;
}

export interface ArtworkSource {
  pixelWidth: number;
  pixelHeight: number;
  dpi: number | null;
  previewUrl?: string | null;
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
  snap: (enabled: boolean, restorePosition = false) => invoke<Snap>('set_snap', { enabled, restorePosition }),
  topmost: (enabled: boolean) => invoke<void>('set_topmost', { enabled }),
  collapsed: (collapsed: boolean) => invoke<void>('set_collapsed', { collapsed }),
  connect: (token: string) => invoke<void>('connect_staff', { token }),
  disconnect: () => invoke<void>('disconnect_staff'),
  inspect: () => invoke<Frame>('inspect_frame'),
  generateCandidates: (mode: Mode, engine: Engine, prompt: string, count: CandidateCount) =>
    invoke<Candidate[]>('generate_candidates', { mode, engine, prompt, count }),
  cancelGeneration: () => invoke<void>('cancel_generation'),
  candidateImage: (id: string) => invoke<ArrayBuffer>('get_candidate_image', { id }),
  placeCandidate: (id: string) => invoke<PowerclipResult>('place_candidate', { id }),
  inspectArtworkSource: () => invoke<ArtworkSource>('inspect_artwork_source'),
  generateArtwork: (task: ArtworkTask) => invoke<ArtworkResult>('generate_artwork', { task }),
  artworkImage: (id: string, reference: boolean) => invoke<ArrayBuffer>('get_artwork_image', { id, reference }),
  applyArtwork: (id: string) => invoke<{ undoGroupId: string }>('apply_artwork', { id }),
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
