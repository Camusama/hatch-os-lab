"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  listFiles,
  type Area,
  type FileItem,
  type VersionedArea,
} from "@/lib/api/files";
import { FileEditor } from "@/components/files/file-editor";
import { FileHistory } from "./file-history";
import { FileRow } from "./file-row";
import { NewEntry, type NewKind } from "./new-entry";

type Place = {
  id: string;
  label: string;
  area: Area;
  /** 从哪个文件夹开始看 */
  root: string;
  about: string;
  /** 哪个文件夹里能新建什么；没有就不给建 */
  create: (folder: string) => NewKind[];
  /** 有历史版本的那一处 */
  history?: VersionedArea;
};

const anything = (): NewKind[] => ["file", "folder"];
/** 一台机器给看的只有 workspace 和 skills 两个文件夹，这两个自己不能改 */
const inMachine = (folder: string): NewKind[] =>
  !folder ? [] : folder.startsWith("skills") ? ["script"] : anything();

const PLACES: Place[] = [
  {
    id: "home",
    label: "你的文件",
    area: "home",
    root: "",
    about: "助手的记忆、笔记和成品。沙箱里跑的命令看不到这里。",
    create: anything,
    history: "home",
  },
  {
    id: "guides",
    label: "说明书技能",
    area: "home",
    root: "skills",
    about: "写着怎么做的说明书，助手读了照着做。改完马上生效，沙箱睡着也能用。",
    create: () => ["guide"],
    history: "home",
  },
  {
    id: "microvm",
    label: "E2B 的文件",
    area: "microvm",
    root: "",
    about:
      "E2B 里 ~ 下面的工作文件夹 workspace 和脚本技能 skills。打开会先叫醒它，一两秒。换了机器文件都在；没有自动的历史版本，要退回就让助手先留个底。",
    create: inMachine,
  },
  {
    id: "cloud",
    label: "Sprites 的文件",
    area: "cloud",
    root: "",
    about:
      "Sprites 那台机器自己盘上的工作文件夹 workspace 和脚本技能 skills。打开会先叫醒它，一两秒。没有自动的历史版本，要退回就让助手先留个底。",
    create: inMachine,
  },
  {
    id: "hatch_cloud",
    label: "HatchOS（Sprites）的文件",
    area: "hatch_cloud",
    root: "",
    about:
      "装着整套 HatchOS 的那台 Sprites 机器里，沙箱的工作文件夹 workspace 和脚本技能 skills。打开会先叫醒它，几秒。没有自动的历史版本，要退回就让助手先留个底。",
    create: inMachine,
  },
  {
    id: "sandbox",
    label: "HatchOS VM 的文件",
    area: "sandbox",
    root: "",
    about:
      "探索用的那台虚拟机里 ~ 下面的工作文件夹 workspace 和脚本技能 skills。打开会先叫醒它，睡得久时要几十秒。没有自动的历史版本，要退回就让助手先留个底。",
    create: inMachine,
  },
];

const join = (folder: string, name: string) =>
  folder ? `${folder}/${name}` : name;

/** 文件和技能：增删改查、历史版本。 */
export function FilesSection() {
  const [place, setPlace] = useState(PLACES[0]);
  return (
    <div data-testid="files">
      <p className="text-muted-foreground mb-3 text-sm">
        你的文件和技能存在一直开着的地方，不用开机器。每台机器里的文件各归各的，互相看不见。
      </p>
      <div
        role="tablist"
        className="mb-3 flex flex-wrap gap-1"
      >
        {PLACES.map((p) => (
          <button
            key={p.id}
            role="tab"
            aria-selected={p === place}
            onClick={() => setPlace(p)}
            className={`rounded-lg px-3 py-1.5 text-sm ${p === place ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted/60"}`}
          >
            {p.label}
          </button>
        ))}
      </div>
      <p className="text-muted-foreground mb-3 text-xs">{place.about}</p>
      <PlaceBrowser
        key={place.id}
        place={place}
      />
    </div>
  );
}

type View =
  { kind: "folder" } | { kind: "file"; path: string } | { kind: "history" };

function PlaceBrowser({ place }: { place: Place }) {
  const [folder, setFolder] = useState(place.root);
  const [view, setView] = useState<View>({ kind: "folder" });
  const [creating, setCreating] = useState<NewKind | null>(null);
  const { items, error, reload } = useFolder(place.area, folder);
  const back = () => {
    setView({ kind: "folder" });
    void reload();
  };

  if (view.kind === "file")
    return (
      <FileEditor
        key={view.path}
        area={place.area}
        path={view.path}
        onClose={back}
        onOpen={(path) => setView({ kind: "file", path })}
      />
    );
  if (view.kind === "history" && place.history)
    return (
      <FileHistory
        area={place.history}
        onClose={back}
      />
    );
  return (
    <>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <Crumbs
          place={place}
          folder={folder}
          onPick={setFolder}
        />
        <Toolbar
          create={place.create(folder)}
          onCreate={setCreating}
          onHistory={place.history && (() => setView({ kind: "history" }))}
        />
      </div>
      {creating && (
        <NewEntry
          kind={creating}
          area={place.area}
          folder={folder}
          onCancel={() => setCreating(null)}
          onDone={(path) => {
            setCreating(null);
            if (path) setView({ kind: "file", path });
            else void reload();
          }}
        />
      )}
      {error && <p className="text-danger text-sm">读不到：{error}</p>}
      {!items && !error && (
        <p className="text-muted-foreground text-sm">读取中…</p>
      )}
      {items?.length === 0 && (
        <p className="text-muted-foreground text-sm">这里还没有东西</p>
      )}
      {items?.map((item) => (
        <FileRow
          key={item.name}
          area={place.area}
          item={item}
          path={join(folder, item.name)}
          fixed={place.create === inMachine && !folder}
          onChanged={() => void reload()}
          onOpen={() =>
            item.type === "dir"
              ? setFolder(join(folder, item.name))
              : setView({ kind: "file", path: join(folder, item.name) })
          }
        />
      ))}
    </>
  );
}

const NEW_LABEL: Record<NewKind, string> = {
  file: "新建文件",
  folder: "新建文件夹",
  guide: "新建技能",
  script: "新建技能",
};

function Toolbar({
  create,
  onCreate,
  onHistory,
}: {
  create: NewKind[];
  onCreate: (kind: NewKind) => void;
  onHistory?: () => void;
}) {
  return (
    <div className="ml-auto flex gap-2">
      {create.map((kind) => (
        <Button
          key={kind}
          size="sm"
          variant="outline"
          onClick={() => onCreate(kind)}
        >
          {NEW_LABEL[kind]}
        </Button>
      ))}
      {onHistory && (
        <Button
          size="sm"
          variant="outline"
          onClick={onHistory}
        >
          历史版本
        </Button>
      )}
    </div>
  );
}

function Crumbs({
  place,
  folder,
  onPick,
}: {
  place: Place;
  folder: string;
  onPick: (folder: string) => void;
}) {
  const inside = folder.slice(place.root.length).split("/").filter(Boolean);
  const to = (n: number) =>
    [place.root, ...inside.slice(0, n)].filter(Boolean).join("/");
  return (
    <nav
      aria-label="当前文件夹"
      className="flex min-w-0 flex-wrap items-center text-sm"
    >
      {[place.label, ...inside].map((name, n) => (
        <span key={n}>
          {n > 0 && <span className="text-muted-foreground mx-1">/</span>}
          {n === inside.length ? (
            <span className="font-medium break-all">{name}</span>
          ) : (
            <button
              className="text-primary break-all underline"
              onClick={() => onPick(to(n))}
            >
              {name}
            </button>
          )}
        </span>
      ))}
    </nav>
  );
}

/** 一个文件夹里有什么，文件夹排在前面。换了文件夹之后，前一个迟到的结果不算数。 */
function useFolder(area: Area, folder: string) {
  const [got, setGot] = useState<{
    folder: string;
    items?: FileItem[];
    error?: string;
  }>();
  const reload = useCallback(async () => {
    try {
      const items = await listFiles(area, folder);
      items.sort((a, b) => Number(b.type === "dir") - Number(a.type === "dir"));
      return { folder, items };
    } catch (e) {
      return { folder, error: (e as Error).message };
    }
  }, [area, folder]);
  useEffect(() => {
    let here = true;
    void reload().then((r) => here && setGot(r));
    return () => {
      here = false;
    };
  }, [reload]);
  const current = got?.folder === folder ? got : undefined;
  return {
    items: current?.items,
    error: current?.error,
    reload: async () => setGot(await reload()),
  };
}
