"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { createFile, createFolder, type Area } from "@/lib/api/files";

export type NewKind = "file" | "folder" | "guide" | "script";

const HINT: Record<NewKind, string> = {
  file: "文件名，比如 计划.md",
  folder: "文件夹名",
  guide: "技能名，比如 weekly-report",
  script: "脚本名，比如 greet.py",
};

/** 说明书技能的开头几行是给助手看的：名字和什么时候用 */
const guide = (name: string) =>
  `---\nname: ${name}\ndescription: 一句话说清什么时候用它\n---\n\n# ${name}\n\n1. 第一步做什么\n2. 第二步做什么\n`;

/** 起个名字就建好；建的是文件就直接打开它（onDone 带路径） */
export function NewEntry({
  kind,
  area,
  folder,
  onDone,
  onCancel,
}: {
  kind: NewKind;
  area: Area;
  folder: string;
  onDone: (path: string | null) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const create = async () => {
    const clean = name.trim();
    const path = folder ? `${folder}/${clean}` : clean;
    setBusy(true);
    try {
      if (kind === "folder") {
        await createFolder(area, path);
        return onDone(null);
      }
      const file = kind === "guide" ? `${path}/SKILL.md` : path;
      await createFile(area, file, kind === "guide" ? guide(clean) : "");
      onDone(file);
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <form
      className="mb-3 flex gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (name.trim() && !busy) void create();
      }}
    >
      <Input
        autoFocus
        aria-label="名字"
        placeholder={HINT[kind]}
        value={name}
        onChange={(e) => setName(e.target.value)}
      />
      <Button
        size="sm"
        type="submit"
        disabled={!name.trim() || busy}
      >
        建好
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
