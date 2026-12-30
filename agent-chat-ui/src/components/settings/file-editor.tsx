"use client";

import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api/client";
import {
  createFile,
  downloadUrl,
  readFile,
  saveFile,
  type Area,
  type FileContent,
} from "@/lib/api/files";
import { when } from "./file-row";

/** 改了没保存的：关掉面板、切走再回来都还在。expected 是动手改的时候看到的那一版。 */
const drafts = new Map<string, { text: string; expected: string }>();

const copyName = (path: string) => {
  const stamp = new Date().toTimeString().slice(0, 8).replaceAll(":", "");
  const dot = path.lastIndexOf(".");
  const cut = dot > path.lastIndexOf("/") + 1 ? dot : path.length;
  return `${path.slice(0, cut)}（我改的 ${stamp}）${path.slice(cut)}`;
};

/** 冲突时把我改的存成旁边的新文件，返回它在哪；没存成是 null */
async function saveCopy(area: Area, path: string, text: string) {
  const to = copyName(path);
  try {
    await createFile(area, to, text);
    drafts.delete(`${area}:${path}`);
    toast.success("你改的已经另存一份");
    return to;
  } catch (e) {
    toast.error((e as Error).message);
    return null;
  }
}

/** 看和改一个文件。保存时带着打开时看到的那一版：之后被别人改过就不覆盖，两份都留着让人选。 */
export function FileEditor({
  area,
  path,
  onClose,
  onOpen,
}: {
  area: Area;
  path: string;
  onClose: () => void;
  onOpen: (path: string) => void;
}) {
  const { file, text, conflict, busy, dirty, error, ...act } = useFile(
    area,
    path,
  );
  const readOnly = !file || file.binary || file.truncated || !file.sha256;
  return (
    <div data-testid="file-editor">
      <div className="mb-2 flex items-center gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={onClose}
        >
          返回
        </Button>
        <span className="min-w-0 flex-1 font-mono text-xs break-all">
          {path}
        </span>
        {!readOnly && (
          <Button
            size="sm"
            disabled={!dirty || busy || conflict}
            onClick={() => void act.save()}
          >
            {busy ? "保存中…" : "保存"}
          </Button>
        )}
      </div>
      {error && <p className="text-danger text-sm">读不到：{error}</p>}
      {!file && !error && (
        <p className="text-muted-foreground text-sm">读取中…</p>
      )}
      {conflict && (
        <Conflict
          onCopy={() =>
            void saveCopy(area, path, text).then((to) => to && onOpen(to))
          }
          onDrop={() => void act.load(true)}
        />
      )}
      {file && readOnly && (
        <ReadOnlyNote
          binary={file.binary}
          href={downloadUrl(area, path)}
        />
      )}
      {file && !file.binary && (
        <>
          <Textarea
            aria-label="文件内容"
            className="min-h-[52vh] font-mono text-xs"
            spellCheck={false}
            readOnly={readOnly}
            value={text}
            onChange={(e) => act.edit(e.target.value)}
          />
          <p className="text-muted-foreground mt-1 text-xs">
            {dirty ? "有改动还没保存 · " : ""}
            上次改动 {when(file.modified_at)}
          </p>
        </>
      )}
    </div>
  );
}

function Conflict({
  onCopy,
  onDrop,
}: {
  onCopy: () => void;
  onDrop: () => void;
}) {
  return (
    <div
      role="alert"
      className="bg-muted/40 mb-2 rounded-lg p-3 text-sm"
    >
      没有保存：你打开之后，这个文件又被改过或删掉了（可能是助手或沙箱里的命令）。你改的内容还在下面，没有丢。
      <div className="mt-2 flex gap-2">
        <Button
          size="sm"
          onClick={onCopy}
        >
          把我改的另存一份
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={onDrop}
        >
          放弃我改的，看现在的
        </Button>
      </div>
    </div>
  );
}

function ReadOnlyNote({ binary, href }: { binary: boolean; href: string }) {
  return (
    <p className="text-muted-foreground mb-2 text-sm">
      {binary
        ? "这不是文本文件，不能在这里看。"
        : "文件太长，只显示开头一段，不能在这里改。"}
      <a
        className="text-primary ml-1 underline"
        href={href}
        download
      >
        下载整份
      </a>
    </p>
  );
}

function useFile(area: Area, path: string) {
  const key = `${area}:${path}`;
  const [file, setFile] = useState<FileContent | null>(null);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    async (dropMine = false) => {
      if (dropMine) drafts.delete(key);
      try {
        const got = await readFile(area, path);
        const mine = drafts.get(key);
        setFile(got);
        setText(mine?.text ?? got.content);
        setConflict(!!mine && mine.expected !== got.sha256);
        setError("");
      } catch (e) {
        setError((e as Error).message);
      }
    },
    [area, path, key],
  );
  useEffect(() => {
    void load();
  }, [load]);

  const edit = (next: string) => {
    setText(next);
    const expected = drafts.get(key)?.expected ?? file?.sha256;
    if (next === file?.content && expected === file?.sha256) drafts.delete(key);
    else if (expected) drafts.set(key, { text: next, expected });
  };
  const save = async () => {
    const mine = drafts.get(key);
    if (!mine) return;
    setBusy(true);
    try {
      const { pending } = await saveFile(area, path, mine.text, mine.expected);
      // 保存的途中又接着打字的，留着，下次接着存
      if (drafts.get(key) === mine) drafts.delete(key);
      toast.success(pending ? "收下了，存文件的盘挂上之后就写进去" : "已保存");
      if (!pending) await rebase(mine.text);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(true);
      else toast.error(`没有保存成：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  };
  /** 存好的那份成为新的起点 */
  const rebase = async (saved: string) => {
    const got = await readFile(area, path);
    const typed = drafts.get(key);
    if (typed && got.content === saved && got.sha256)
      drafts.set(key, { text: typed.text, expected: got.sha256 });
    setFile(got);
    if (!typed) setText(got.content);
  };
  return {
    file,
    text,
    edit,
    error,
    load,
    save,
    conflict,
    busy,
    dirty: !!file && text !== file.content,
  };
}
