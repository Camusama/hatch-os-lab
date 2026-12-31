"use client";

import { useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { BrainIcon, UserRoundIcon } from "lucide-react";
import { toast } from "sonner";
import { FileEditor } from "@/components/files/file-editor";
import { createFile, type FileItem, listFiles } from "@/lib/api/files";
import { cn } from "@/lib/utils";
import { shortDate } from "@/lib/when";
import { PanelDialog, useLiveInfo } from "./info-dialog";

/** 助手每次说话前都会读的两份 md，在固定存储的家目录里；后台那一头是 agent/nodes/profile.py */
const CARDS = [
  { path: "PERSONA.md", name: "人设", about: "助手是谁、怎么说话", icon: UserRoundIcon, tone: "bg-[#c8372d] hover:bg-[#b52f26]" },
  { path: "MEMORY.md", name: "记忆", about: "关于你、长期记着的", icon: BrainIcon, tone: "bg-[#2563c9] hover:bg-[#1f56b0]" },
];

const loadRoot = () => listFiles("home", "");

export function ProfileCards() {
  const { info: files, failed } = useLiveInfo(loadRoot);
  return (
    <div className="grid grid-cols-2 gap-2">
      {CARDS.map((card) => (
        <ProfileCard key={card.path} card={card} file={files?.find((f) => f.name === card.path)} known={!!files} failed={failed} />
      ))}
    </div>
  );
}

function ProfileCard({ card, file, known, failed }: {
  card: (typeof CARDS)[number];
  file?: FileItem;
  known: boolean;
  failed: boolean;
}) {
  const [open, setOpen] = useState(false);
  const Icon = card.icon;
  const show = async (next: boolean) => {
    if (next && known && !file) {
      try {
        await createFile("home", card.path, `# ${card.name}\n\n`);
      } catch (e) {
        toast.error(`没有建成：${(e as Error).message}`);
        return;
      }
    }
    setOpen(next);
  };
  const trigger = (
    <Dialog.Trigger
      data-testid={`profile-${card.path}`}
      title={`打开 ${card.path}，不会唤醒机器`}
      className={cn("flex min-h-[84px] flex-col rounded-lg p-2.5 text-left text-white transition-colors", card.tone)}
    >
      <span className="text-[13px] leading-5 font-medium">{card.name}</span>
      <span className="text-[11px] leading-4 text-white/90">{card.about}</span>
      <span className="mt-auto flex items-center justify-between pt-2 text-[11px] leading-4 text-white/90">
        {failed ? "读不到" : file ? shortDate(file.modified_at) : known ? "点开写一份" : "…"}
        <Icon className="size-3.5" aria-hidden />
      </span>
    </Dialog.Trigger>
  );
  return (
    <PanelDialog id={`profile-${card.path}`} title={card.name} trigger={trigger} open={open} onOpenChange={(next) => void show(next)}>
      <p className="text-ink-secondary mb-3">
        存在固定存储里的 {card.path}。助手每次回答前都会先读它，保存后下一句话就生效；看和改都不会唤醒机器，机器断了、换了一台也还在。
      </p>
      <FileEditor area="home" path={card.path} onClose={() => setOpen(false)} onOpen={() => setOpen(false)} />
    </PanelDialog>
  );
}
