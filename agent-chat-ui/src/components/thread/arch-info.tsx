"use client";

import { loadArchInfo } from "@/lib/api/system";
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

const loadInfo = () => loadArchInfo<Record<"vm" | "fs", Info>>();

/** VM / 文件层行尾的 info 弹窗。内容全部来自后端 /hub/arch/info 现查的容器；查不到就说查不到。 */
export function ArchInfo({ id, name }: { id: "vm" | "fs"; name: string }) {
  return (
    <InfoDialog id={`arch-${id}`} title={`${name}${/\w$/.test(name) ? " " : ""}是什么`} hint="这是什么">
      <InfoBody id={id} />
    </InfoDialog>
  );
}

function InfoBody({ id }: { id: "vm" | "fs" }) {
  const { info: all, failed } = useLiveInfo(loadInfo);
  const info = all?.[id];
  if (failed) return <div className="text-danger">暂时查不到容器信息</div>;
  if (!info) return <div className="text-ink-tertiary">正在查容器…</div>;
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
      {info.after?.map(textPart)}
      {info.ends && (
        <InfoPart title="命令能在哪几端跑">
          {info.ends.map((e) => (
            <li key={e.label}>
              <span className="font-medium">{e.label}</span>：{e.value}
            </li>
          ))}
        </InfoPart>
      )}
      <InfoPart title="端口">{info.ports?.map(fact)}</InfoPart>
      <InfoPart title="路径">{info.paths?.map(fact)}</InfoPart>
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
