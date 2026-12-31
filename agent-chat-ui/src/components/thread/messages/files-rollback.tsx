"use client";

import { useEffect, useState } from "react";
import {
  filesBefore,
  restoreVersion,
  type Area,
  type FilePoint,
} from "@/lib/api/files";
import { describeChanges } from "@/lib/file-changes";

const AREA_LABEL: Record<Area, string> = {
  home: "你的文件",
  sandbox: "HatchOS VM 的文件",
  cloud: "Sprites 的文件",
  microvm: "E2B 的文件",
};

/** 改旧消息时：那句话之后助手动过文件的，可以选着一起退回。默认不选，选了的在重新发送之前退。 */
export function useFilesRollback(
  threadId: string | null,
  since: string | null | undefined,
  active: boolean,
) {
  const [points, setPoints] = useState<FilePoint[]>([]);
  const [failed, setFailed] = useState(false);
  const [picked, setPicked] = useState<Area[]>([]);
  useEffect(() => {
    if (!active || !threadId || !since) return;
    let here = true;
    filesBefore(threadId, since)
      .then((found) => here && setPoints(found))
      .catch(() => here && setFailed(true));
    return () => {
      here = false;
      setPoints([]);
      setFailed(false);
      setPicked([]);
    };
  }, [active, threadId, since]);
  return {
    points,
    failed,
    picked,
    toggle: (area: Area) =>
      setPicked((now) =>
        now.includes(area) ? now.filter((a) => a !== area) : [...now, area],
      ),
    /** 有一处没退成就抛，调用方不要接着发 */
    apply: async () => {
      for (const p of points)
        if (picked.includes(p.area)) await restoreVersion(p.area, p.version);
    },
  };
}

export function FilesRollback({
  points,
  failed,
  picked,
  toggle,
}: Pick<
  ReturnType<typeof useFilesRollback>,
  "points" | "failed" | "picked" | "toggle"
>) {
  if (failed)
    return (
      <p className="text-ink-tertiary text-xs">
        暂时查不到这句话之后动过哪些文件。重新发送不会动文件。
      </p>
    );
  if (!points.length) return null;
  return (
    <div
      data-testid="files-rollback"
      className="bg-inset/50 rounded-lg p-2 text-xs"
    >
      <p className="mb-1">
        这句话之后文件动过。重新发送默认不动文件，要一起退回就勾上：
      </p>
      {points.map((p) => (
        <label
          key={p.area}
          className="mt-1 flex items-start gap-2"
        >
          <input
            type="checkbox"
            className="mt-0.5"
            disabled={!!p.error}
            checked={picked.includes(p.area)}
            onChange={() => toggle(p.area)}
          />
          <span className="min-w-0 break-all">
            {AREA_LABEL[p.area]}退回到发这句话之前
            {p.error ? (
              <span className="text-ink-tertiary block">
                退不了：那一版已经找不到了
              </span>
            ) : (
              describeChanges(p).map((line) => (
                <span
                  key={line}
                  className="text-ink-tertiary block"
                >
                  {line}
                </span>
              ))
            )}
          </span>
        </label>
      ))}
      <p className="text-ink-tertiary mt-1">
        别的对话和你自己在这之后的改动也会一起退掉；退之前会先记一版，在设置的「文件和技能」里能再退回来。
        {picked.includes("sandbox") && "HatchOS VM 会先睡下，里面正在跑的会停。"}
        {picked.includes("microvm") && "E2B 里正在用这些文件的程序会停。"}
        {picked.includes("cloud") && "Sprites 里正在用这些文件的程序会停。"}
      </p>
    </div>
  );
}
