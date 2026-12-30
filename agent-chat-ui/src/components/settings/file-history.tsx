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
import { when } from "./file-row";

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
          {area === "home" ? "你的文件" : "沙箱的工作文件夹和脚本技能"}
          的历史版本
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

const SHOWN = 20;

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
  const groups: [string, string[]][] = [
    ["改回去", changes.changed],
    ["找回来", changes.back],
    ["会没有", changes.gone],
  ];
  if (groups.every(([, names]) => !names.length))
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
      {groups.map(
        ([label, names]) =>
          names.length > 0 && (
            <p
              key={label}
              className="mb-1 break-all"
            >
              {label}（{names.length}）：{names.slice(0, SHOWN).join("、")}
              {names.length > SHOWN && " 等"}
            </p>
          ),
      )}
      {area === "sandbox" && (
        <p className="mb-1">沙箱要是醒着，会先让它睡下，里面正在跑的会停。</p>
      )}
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
