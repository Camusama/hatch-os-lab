import { loadDispatchInfo } from "@/lib/api/hub";
import { InfoDialog, InfoPart, useLiveInfo } from "@/components/thread/arch/info-dialog";

/** 「任务」标题旁的 info 弹窗。文案和数字都来自后端 agent/api/dispatch_info.py。 */
export function DispatchInfo() {
  return (
    <InfoDialog
      id="tasks"
      title="子任务和主对话怎么通信"
      hint="怎么通信"
    >
      <InfoBody />
    </InfoDialog>
  );
}

function InfoBody() {
  const { info, failed } = useLiveInfo(loadDispatchInfo);
  if (failed) return <div className="text-danger">暂时读不到说明</div>;
  if (!info) return <div className="text-ink-tertiary">正在读取…</div>;
  return (
    <div className="space-y-4">
      {info.sections.map((s) => (
        <InfoPart
          key={s.title}
          title={s.title}
        >
          {s.items.map((t) => (
            <li key={t}>{t}</li>
          ))}
        </InfoPart>
      ))}
    </div>
  );
}
