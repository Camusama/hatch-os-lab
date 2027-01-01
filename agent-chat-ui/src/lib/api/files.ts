import { api, seg } from "./client";

/** 你的文件：直接存在 R2，机器睡着也能用，有历史版本 */
export type VersionedArea = "home";
/** 另外几处在机器上，看和改都会先叫醒它：microvm = E2B；cloud = Sprites；sandbox = HatchOS VM */
export type Area = VersionedArea | "microvm" | "cloud" | "hatch_cloud" | "sandbox";
export type FileItem = {
  name: string;
  type: "file" | "dir" | "link" | "other";
  size: number;
  /** 秒 */
  modified_at: number;
};
export type FileContent = {
  path: string;
  content: string;
  size: number;
  modified_at: number;
  /** 看到的是哪一版；太大的文件没有 */
  sha256: string | null;
  truncated: boolean;
  binary: boolean;
};
export type FileVersion = {
  id: string;
  /** 秒 */
  created_at: number;
  label: string;
  files: number;
  skipped: string[];
};
/** 退回那一版：改回去的、找回来的、会没有的 */
export type FileChanges = { changed: string[]; back: string[]; gone: string[] };

/** 对话退回时：那一刻的文件是哪一版，退回去会改动什么 */
export type FilePoint = FileChanges & {
  area: VersionedArea;
  version: string;
  error?: string;
};

const at = (area: Area, what: string) => `hub/files/${area}/${what}`;
const post = <T>(area: Area, what: string, body: unknown, timeoutMs = 60000) =>
  api<T>(at(area, what), { method: "POST", body, timeoutMs });

export const listFiles = async (area: Area, path: string) =>
  (await api<{ items: FileItem[] }>(at(area, `list?path=${seg(path)}`))).items;
export const readFile = (area: Area, path: string) =>
  api<FileContent>(at(area, `file?path=${seg(path)}`));
export const downloadUrl = (area: Area, path: string) =>
  `/api/${at(area, `raw?path=${seg(path)}`)}`;

/** 那里已经有同名的就不写，报 409 */
export const createFile = (area: Area, path: string, content: string) =>
  post(area, "write", { path, content, new: true });
/** expected 是打开时看到的那一版；之后被别人改过就不写，报 409 */
export const saveFile = (
  area: Area,
  path: string,
  content: string,
  expected: string,
) => post(area, "write", { path, content, expected });
export const createFolder = (area: Area, path: string) =>
  post(area, "mkdir", { path });
export const moveFile = (area: Area, path: string, to: string) =>
  post(area, "move", { path, to });
export const deleteFile = (area: Area, path: string, recursive: boolean) =>
  post(area, "delete", { path, recursive });

export const listVersions = async (area: VersionedArea) =>
  (await api<{ versions: FileVersion[] }>(at(area, "versions"))).versions;
export const compareVersion = (area: VersionedArea, id: string) =>
  api<FileChanges>(at(area, `versions/${seg(id)}`), { timeoutMs: 60000 });
export const restoreVersion = (area: VersionedArea, id: string) =>
  post<FileChanges>(area, `versions/${seg(id)}/restore`, {}, 180000);

/** 从 since 那一刻起，这条对话第一次动文件之前的样子；和现在一样的不列 */
export const filesBefore = async (threadId: string, since: string) =>
  (
    await api<{ points: FilePoint[] }>(
      `hub/files/points?thread=${seg(threadId)}&since=${seg(since)}`,
      { timeoutMs: 60000 },
    )
  ).points;
