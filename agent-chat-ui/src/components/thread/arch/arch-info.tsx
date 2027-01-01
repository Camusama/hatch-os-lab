"use client";

import { loadArchInfo, loadStorageInfo } from "@/lib/api/system";
import { cn } from "@/lib/utils";
import { InfoDialog, InfoPart, useLiveInfo } from "./info-dialog";

type Fact = { label: string; value: string };
type Part = { title: string; ordered?: boolean; lines: string[] };
type Info = {
  error?: string;
  parts?: Part[];
  groups?: { title: string; lines: string[]; containers: { name: string; image: string; running: boolean; role: string }[] }[];
  after?: Part[];
  ports?: Fact[];
  paths?: Fact[];
  ends?: Fact[];
};

/** 固定说明，不查容器。逐项查过两家官方文档，出处在 docs/sprites-comparison.md 末节，改要一起改。 */
const THIRD_PARTY: Part = {
  title: "要是换成第三方沙箱（Sprites、E2B 这类）",
  lines: [
    "换掉的只是「计算」这一块。",
    "平台自带，不用我们做：单独的小虚拟机、睡和醒、留底和恢复、复制一台、存住沙箱里的文件、限制能连哪些网站、往里发命令的通道。",
    "还得我们自己做：后端、你的家目录和数据库、保管同伴密钥的 hatch-authd、和同伴的加密往来。",
    "hatch-sentinel 要拆开看。平台能替的一半：隔离，和管住沙箱往外连哪里。平台不带的一半是审批：弹卡问你、批过的内容改一个字就作废、每条对话各定各的规矩。",
  ],
};

type WorkId = "work-sandbox" | "work-microvm" | "work-cloud" | "work-hatch_cloud";
export type InfoId = "vm" | "fs" | WorkId;

const isWork = (id: InfoId): id is WorkId => id.startsWith("work-");
const loadInfo = () => loadArchInfo<Record<string, Info>>();
const loadStorage = async () => {
  const ends = await loadStorageInfo<Record<string, Info>>();
  return Object.fromEntries(Object.entries(ends).map(([end, info]) => [`work-${end}`, info]));
};

/** 机器 / 存储行尾的 info 弹窗。内容来自后端现查的 /hub/arch/info、/hub/arch/storage；查不到就说查不到。 */
export function ArchInfo({ id, name }: { id: InfoId; name: string }) {
  const title = isWork(id) ? `${name}存在哪、从哪挂载、有什么用` : `${name}${/\w$/.test(name) ? " " : ""}是什么`;
  return (
    <InfoDialog id={`arch-${id}`} title={title} hint={isWork(id) ? "存在哪、从哪挂载、有什么用" : "这是什么"}>
      <InfoBody id={id} />
    </InfoDialog>
  );
}

function InfoBody({ id }: { id: InfoId }) {
  const { info: all, failed } = useLiveInfo(isWork(id) ? loadStorage : loadInfo);
  const info = all?.[id];
  if (failed) return <div className="text-danger">暂时查不到</div>;
  if (!info) return <div className="text-ink-tertiary">正在查…</div>;
  if (info.error) return <div className="text-danger">{info.error}</div>;
  return (
    <div className="space-y-4">
      {info.parts?.map(textPart)}
      {info.groups?.map((g) => (
        <InfoPart key={g.title} title={g.title}>
          {g.lines.map((t) => <li key={t}>{t}</li>)}
          {g.containers.map((c) => (
            <li key={c.name}>
              <div className="flex flex-wrap items-center gap-x-1.5">
                <span className="font-mono font-medium">{c.name}</span>
                <span className={cn("size-1.5 shrink-0 rounded-full", c.running ? "bg-success" : "bg-ink-tertiary/50")} />
                <span className="text-ink-tertiary text-xs">{c.running ? "开着" : "停着"}</span>
                {c.role && <span className="text-ink-secondary text-xs">· {c.role}</span>}
              </div>
              <div className="text-ink-tertiary font-mono text-xs break-all">{c.image}</div>
            </li>
          ))}
        </InfoPart>
      ))}
      {info.ends && (
        <InfoPart title="命令能在哪几端跑">
          {info.ends.map((e) => (
            <li key={e.label}>
              <span className="font-medium">{e.label}</span>：{e.value}
            </li>
          ))}
        </InfoPart>
      )}
      {info.after?.map(textPart)}
      {id === "vm" && textPart(THIRD_PARTY)}
      {info.ports && <InfoPart title="端口">{info.ports.map(fact)}</InfoPart>}
      {info.paths && <InfoPart title={isWork(id) ? "具体地址" : "路径"}>{info.paths.map(fact)}</InfoPart>}
    </div>
  );
}

const textPart = (p: Part) => (
  <InfoPart key={p.title} title={p.title}>
    {p.lines.map((t, i) => (
      <li key={t} className="flex gap-2">
        {p.ordered && <span className="text-ink-tertiary w-4 shrink-0 text-right tabular-nums">{i + 1}</span>}
        <span className="min-w-0 break-words">{t}</span>
      </li>
    ))}
  </InfoPart>
);

const fact = (f: Fact) => (
  <li key={f.label + f.value} className="flex flex-col sm:flex-row sm:gap-3">
    <span className="text-ink-tertiary shrink-0 sm:w-36">{f.label}</span>
    <span className="min-w-0 font-mono text-xs leading-5 break-all">{f.value}</span>
  </li>
);
