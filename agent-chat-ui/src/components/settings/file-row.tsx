"use client";

import { useState } from "react";
import { Download, File, Folder, Link2, Pencil, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  deleteFile,
  downloadUrl,
  moveFile,
  type Area,
  type FileItem,
} from "@/lib/api/files";
import { when } from "@/lib/when";

const size = (n: number) =>
  n < 1024
    ? `${n} 字节`
    : n < 1024 * 1024
      ? `${(n / 1024).toFixed(1)} KB`
      : `${(n / 1024 / 1024).toFixed(1)} MB`;

const ICON = { dir: Folder, file: File, link: Link2, other: File };

/** 文件夹里的一行：点名字打开，右边是下载、改名、删除 */
export function FileRow({
  area,
  item,
  path,
  fixed,
  onOpen,
  onChanged,
}: {
  area: Area;
  item: FileItem;
  path: string;
  /** 固定的文件夹，不给改名和删除 */
  fixed?: boolean;
  onOpen: () => void;
  onChanged: () => void;
}) {
  const [doing, setDoing] = useState<"rename" | "delete" | null>(null);
  const Icon = ICON[item.type];
  const isDir = item.type === "dir";
  const act = async (what: Promise<unknown>, done: string) => {
    try {
      await what;
      toast.success(done);
      setDoing(null);
    } catch (e) {
      toast.error((e as Error).message);
    }
    onChanged();
  };
  return (
    <div
      data-testid={`file-${item.name}`}
      className="border-border/50 border-b py-1.5 text-sm last:border-0"
    >
      <div className="flex items-center gap-2">
        <Icon className="text-muted-foreground h-4 w-4 shrink-0" />
        <button
          className="min-w-0 flex-1 text-left break-all hover:underline"
          onClick={onOpen}
        >
          {item.name}
        </button>
        <span className="text-muted-foreground shrink-0 text-xs">
          {/* R2 上的文件夹没有时间 */}
          {[!isDir && size(item.size), item.modified_at && when(item.modified_at)].filter(Boolean).join(" · ")}
        </span>
        {!fixed && (
          <Actions
            name={item.name}
            download={isDir ? null : downloadUrl(area, path)}
            onPick={(what) => setDoing(doing === what ? null : what)}
          />
        )}
      </div>
      {doing === "rename" && (
        <Rename
          name={item.name}
          onCancel={() => setDoing(null)}
          onSave={(name) =>
            act(
              moveFile(area, path, path.slice(0, -item.name.length) + name),
              `已改名为 ${name}`,
            )
          }
        />
      )}
      {doing === "delete" && (
        <ConfirmDelete
          kept={area === "home"}
          name={item.name}
          isDir={isDir}
          onCancel={() => setDoing(null)}
          onConfirm={() =>
            void act(deleteFile(area, path, isDir), `已删除 ${item.name}`)
          }
        />
      )}
    </div>
  );
}

const ACTION =
  "text-muted-foreground hover:text-foreground shrink-0 rounded p-1";

function Actions({
  name,
  download,
  onPick,
}: {
  name: string;
  download: string | null;
  onPick: (what: "rename" | "delete") => void;
}) {
  return (
    <>
      {download && (
        <a
          aria-label={`下载 ${name}`}
          className={ACTION}
          href={download}
          download={name}
        >
          <Download className="h-4 w-4" />
        </a>
      )}
      <button
        aria-label={`改名 ${name}`}
        className={ACTION}
        onClick={() => onPick("rename")}
      >
        <Pencil className="h-4 w-4" />
      </button>
      <button
        aria-label={`删除 ${name}`}
        className={ACTION}
        onClick={() => onPick("delete")}
      >
        <Trash2 className="h-4 w-4" />
      </button>
    </>
  );
}

function ConfirmDelete({
  name,
  isDir,
  kept,
  onConfirm,
  onCancel,
}: {
  name: string;
  isDir: boolean;
  /** 删之前会自动记一版 */
  kept: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <div className="bg-muted/40 mt-1 flex items-center justify-between gap-2 rounded-lg p-2">
      <span>
        删除{isDir ? "整个文件夹" : ""}「{name}」？
        {kept
          ? "删之前会先记一版，在「历史版本」里找得回来（特别大的和缓存除外）。"
          : "这台机器里的文件删了就找不回来，除非之前留过底。"}
      </span>
      <span className="flex shrink-0 gap-2">
        <Button
          size="sm"
          variant="destructive"
          onClick={onConfirm}
        >
          删除
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={onCancel}
        >
          不删
        </Button>
      </span>
    </div>
  );
}

function Rename({
  name,
  onSave,
  onCancel,
}: {
  name: string;
  onSave: (name: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [to, setTo] = useState(name);
  const ok = !!to.trim() && to !== name;
  return (
    <form
      className="mt-1 flex gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (ok) void onSave(to.trim());
      }}
    >
      <Input
        autoFocus
        aria-label="新名字"
        value={to}
        onChange={(e) => setTo(e.target.value)}
      />
      <Button
        size="sm"
        type="submit"
        disabled={!ok}
      >
        改名
      </Button>
      <Button
        size="sm"
        type="button"
        variant="outline"
        onClick={onCancel}
      >
        取消
      </Button>
    </form>
  );
}
