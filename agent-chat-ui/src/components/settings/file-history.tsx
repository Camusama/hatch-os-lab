"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  compareVersion,
  listVersions,
  restoreVersion,
  type Area,
  type FileChanges,
  type FileVersion,
} from "@/lib/api/files";
import { describeChanges } from "@/lib/file-changes";
import { when } from "@/lib/when";

const HISTORY_OF: Record<Area, string> = {
  home: "你的文件",
  sandbox: "HatchOS VM 的工作文件夹和脚本技能",
  cloud: "Sprites 的文件",
  microvm: "E2B 的文件",
};
/** 整处退回时，正用着这些文件的机器会怎样 */
const STOPS: Partial<Record<Area, string>> = {
  sandbox: "HatchOS VM 要是醒着，会先让它睡下，里面正在跑的会停。",
  cloud: "Sprites 的文件",
  microvm: "E2B 里正在用这些文件的程序会停。",
};

/** 历史版本：先看退回会改动哪些文件，确认了才退；退之前会把现在的记一版，退错了还能退回来。 */
export function FileHistory({
  area,
  onClose,
}: {
  area: Area;
  onClose: () => void;
}) {
  const [versions, setVersions] = useState<FileVersion[] | null>(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState("");
  const load = useCallback(async () => {
    try {
      setVersions(await listVersions(area));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [area]);
  useEffect(() => {
    void load();
  }, [load]);
  return (
    <div data-testid="file-history">
      <div className="mb-2 flex items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={onClose}
        >
          返回
        </Button>
        <span className="font-medium">
          {HISTORY_OF[area]}的历史版本
        </span>
      </div>
      <p className="text-muted-foreground mb-2 text-xs">
        在页面上改、删之前会自动记一版。退回是把整处文件都变回那时的样子，不只是一个文件。
      </p>
      {error && <p className="text-danger text-sm">读不到：{error}</p>}
      {versions?.length === 0 && (
        <p className="text-muted-foreground text-sm">还没有历史版本</p>
      )}
      {versions?.map((v) => (
        <div
          key={v.id}
          data-testid="file-version"
          className="border-border/50 border-b py-2 text-sm last:border-0"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="min-w-0 break-all">
              {v.label || "没有说明"}
              <span className="text-muted-foreground block text-xs">
                {when(v.created_at)} · {v.files} 个文件
              </span>
            </span>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setPicked(picked === v.id ? "" : v.id)}
            >
              {picked === v.id ? "收起" : "退回这一版…"}
            </Button>
          </div>
          {picked === v.id && (
            <Restore
              area={area}
              version={v}
              onDone={() => {
                setPicked("");
                void load();
              }}
            />
          )}
        </div>
      ))}
    </div>
  );
}

function Restore({
  area,
  version,
  onDone,
}: {
  area: Area;
  version: FileVersion;
  onDone: () => void;
}) {
  const [changes, setChanges] = useState<FileChanges | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    compareVersion(area, version.id)
      .then(setChanges)
      .catch((e: Error) => toast.error(e.message));
  }, [area, version.id]);
  if (!changes)
    return <p className="text-muted-foreground text-xs">正在比对…</p>;
  const lines = describeChanges(changes);
  if (!lines.length)
    return (
      <p className="text-muted-foreground text-xs">
        和现在一模一样，不用退回。
      </p>
    );
  const restore = async () => {
    setBusy(true);
    try {
      await restoreVersion(area, version.id);
      toast.success("已退回。退回之前的样子也记了一版");
      onDone();
    } catch (e) {
      toast.error(`没有退回：${(e as Error).message}`);
      setBusy(false);
    }
  };
  return (
    <div className="bg-muted/40 mt-1 rounded-lg p-2 text-xs">
      {lines.map((line) => (
        <p
          key={line}
          className="mb-1 break-all"
        >
          {line}
        </p>
      ))}
      {STOPS[area] && <p className="mb-1">{STOPS[area]}</p>}
      <Button
        size="sm"
        disabled={busy}
        onClick={() => void restore()}
      >
        {busy ? "正在退回…" : "确定退回"}
      </Button>
    </div>
  );
}
