import { cn } from "@/lib/utils";
import { PlaceBox, RecentList, Row } from "./arch-row";
import { type Arch, type Cut, FS_STATE, fsHint, timeAgo, workFolder } from "./arch-words";
import { ProfileCards } from "./profile-cards";

const FILES_SHOWN = 3;

/** 机器断过一次：什么时候、保住了哪些文件、接没接上。没断过不显示。up：机器现在开着 */
export function CutNote({ cut, up = false }: { cut: Cut; up?: boolean }) {
  const names = (cut.files ?? []).map((f) => f.slice(f.lastIndexOf("/") + 1));
  const stuck = !!cut.error && !up;
  const kept = !cut.apart
    ? "文件在那台机器自己的盘上，助手会先看还在不在"
    : cut.saved
      ? `${cut.saved} 个已存好的文件都还在：${names.slice(0, FILES_SHOWN).join("、")}${cut.saved > FILES_SHOWN ? " 等" : ""}`
      : cut.saved === 0
        ? "断的时候还没有文件存进来"
        : "已存好的文件都还在";
  const next = stuck
    ? `机器还没起来（${cut.error}），下一条命令会再试`
    : cut.during && cut.apart && !cut.error
      ? `${cut.seconds} 秒后${cut.env === "microvm" ? "换了一台新机器" : "机器重新起来"}，接上同一份，接着做`
      : "接着做，不从头来";
  return (
    <div
      data-testid="arch-cut"
      className={cn("rounded-md border-l-2 px-2 py-1.5 text-[11px] leading-4", stuck ? "border-warning bg-warning/10" : "border-success bg-success/10")}
    >
      <div className="font-medium">机器断过一次 · {timeAgo(cut.at)}</div>
      <div className="text-ink-secondary break-words">{kept}</div>
      <div className="text-ink-secondary">{next}</div>
    </div>
  );
}

/** 文件在机器自己的盘上，和机器分不开 */
export const keepsOwnFiles = (end: string) => end === "cloud" || end === "hatch_cloud";

/** 这一端的文件：在哪 */
export function WorkRow({ arch, end }: { arch: Arch; end: string }) {
  const { name, state, dot, label, hint } = workFolder(arch, end);
  return <Row id="work" info={`work-${end}` as "work-sandbox"} name={name} state={state} dot={dot} label={label} hint={hint} />;
}

/** 固定存储：不管命令在哪一端跑，它都一直开着。机器断了，从这里接着做 */
export function StorageBox({ arch, end }: { arch: Arch; end: string }) {
  const { fs, cut } = arch;
  const up = end === "sandbox" ? arch.vm.state === "running" : arch.compute?.machine === "running";
  return (
    <PlaceBox id="storage" title="固定存储" note="一直开着，机器断了从这里接着做">
      {!keepsOwnFiles(end) && <WorkRow arch={arch} end={end} />}
      {cut?.apart && <CutNote cut={cut} up={up} />}
      <Row id="fs" info="fs" name="你的文件" state={fs.state} dot={FS_STATE[fs.state].dot} label={FS_STATE[fs.state].label} hint={fsHint(fs)} />
      <ProfileCards />
      <RecentList id="fs" title="最近读写" items={fs.recent} empty="还没有读写文件的记录" />
    </PlaceBox>
  );
}
