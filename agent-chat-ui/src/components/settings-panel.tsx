"use client";

import { type ReactNode, useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { loadSystem, type Sys } from "@/lib/api/system";
import {
  applyAppearance,
  ASSISTANT_NAME_CHANGED,
  DEFAULT_ASSISTANT_NAME,
  PREFERENCE,
} from "@/lib/preferences";
import { toast } from "sonner";
import {
  Settings,
  Globe,
  Plug,
  Monitor,
  Folder,
  FolderOpen,
  Mic,
  Wallet,
  Shield,
  Key,
  MessageSquare,
  Cpu,
  Database,
  Volume2,
  HelpCircle,
  LogOut,
  RefreshCw,
  type LucideIcon,
  Laptop,
} from "lucide-react";
import { BrowserSection } from "./settings/browser";
import { ChannelsSection } from "./settings/channels";
import { ComputerSection } from "./settings/computer";
import { ConnectorsSection } from "./settings/connectors";
import { ConversationDataSection } from "./settings/conversation-data";
import { DevicesSection } from "./settings/devices";
import { FilesSection } from "./settings/files";
import { FilesystemSection } from "./settings/filesystem";
import { GeneralSection } from "./settings/general";
import { HelpSection } from "./settings/help";
import { LocalComputerSection } from "./settings/local-computer";
import { PermissionsSection } from "./settings/permissions";
import { SignoutSection } from "./settings/signout";
import { VaultSection } from "./settings/vault";
import { VoiceAvatarSection } from "./settings/voice-avatar";
import { VoiceInputSection } from "./settings/voice-input";
import { WalletSection } from "./settings/wallet";

/**
 * 左下角「设置」：对照 Muse 本体的设置页（通用/浏览器/连接器/电脑使用/
 * 文件系统访问权限/语音输入/钱包/安全存储/权限/消息渠道/设备/数据控制/
 * 声音和虚拟形象/帮助与支持/退出）逐项复刻，能接真实数据的都接复刻栈
 * 的真实状态，不是摆样子的空壳。各分区在 components/settings/ 下，取数在 lib/api/。
 * 加一个分区：写好组件，在 SECTIONS 里加一行。
 */

type SectionContext = {
  sys: Sys;
  refresh: () => void;
  /** 面板开着没有 */
  open: boolean;
  close: () => void;
};

type Section = {
  id: string;
  label: string;
  icon: LucideIcon;
  render: (context: SectionContext) => ReactNode;
};

const SECTIONS: Section[] = [
  {
    id: "general",
    label: "通用",
    icon: Settings,
    render: ({ sys }) => <GeneralSection sys={sys} />,
  },
  {
    id: "browser",
    label: "浏览器",
    icon: Globe,
    render: ({ sys }) => <BrowserSection sys={sys} />,
  },
  {
    id: "connectors",
    label: "连接器",
    icon: Plug,
    render: (c) => (
      <ConnectorsSection
        sys={c.sys}
        refresh={c.refresh}
      />
    ),
  },
  {
    id: "computer",
    label: "电脑使用",
    icon: Monitor,
    render: ({ sys }) => <ComputerSection sys={sys} />,
  },
  {
    id: "files",
    label: "文件和技能",
    icon: FolderOpen,
    render: () => <FilesSection />,
  },
  {
    id: "filesystem",
    label: "文件系统访问权限",
    icon: Folder,
    render: ({ sys }) => <FilesystemSection sys={sys} />,
  },
  {
    id: "voice-input",
    label: "语音输入",
    icon: Mic,
    render: () => <VoiceInputSection />,
  },
  {
    id: "wallet",
    label: "钱包",
    icon: Wallet,
    render: () => <WalletSection />,
  },
  {
    id: "vault",
    label: "安全存储",
    icon: Shield,
    render: ({ open }) => <VaultSection active={open} />,
  },
  {
    id: "permissions",
    label: "权限",
    icon: Key,
    render: ({ sys }) => <PermissionsSection sys={sys} />,
  },
  {
    id: "channels",
    label: "消息渠道",
    icon: MessageSquare,
    render: ({ sys }) => <ChannelsSection sys={sys} />,
  },
  {
    id: "local-computer",
    label: "本地电脑",
    icon: Laptop,
    render: () => <LocalComputerSection />,
  },
  {
    id: "devices",
    label: "设备",
    icon: Cpu,
    render: ({ sys }) => <DevicesSection sys={sys} />,
  },
  {
    id: "data",
    label: "数据控制",
    icon: Database,
    render: (c) => (
      <ConversationDataSection
        sys={c.sys}
        refresh={c.refresh}
      />
    ),
  },
  {
    id: "voice-avatar",
    label: "声音和虚拟形象",
    icon: Volume2,
    render: () => <VoiceAvatarSection />,
  },
  {
    id: "help",
    label: "帮助与支持",
    icon: HelpCircle,
    render: () => <HelpSection />,
  },
  {
    id: "signout",
    label: "退出",
    icon: LogOut,
    render: ({ close }) => <SignoutSection close={close} />,
  },
];

export function SettingsPanel() {
  const [open, setOpen] = useState(false);
  // 首屏脚本已经按存过的偏好上过色；这里再对一次，换页回来也不会错
  useEffect(() => {
    applyAppearance(localStorage.getItem(PREFERENCE.appearance));
  }, []);
  const assistantName = useAssistantName();
  const [section, setSection] = useState(SECTIONS[0]);
  const { sys, loading, refresh } = useSystem(open);

  return (
    <Sheet
      open={open}
      onOpenChange={setOpen}
    >
      <SheetTrigger asChild>
        <button
          className="text-ink-secondary hover:text-ink hover:bg-menu-hover absolute bottom-3 left-2 flex h-9 w-[224px] items-center gap-2.5 rounded-lg px-2.5 text-[14px] transition-colors"
          aria-label="打开设置"
        >
          <Settings className="h-4 w-4" />
          设置
        </button>
      </SheetTrigger>
      <SheetContent
        side="left"
        className="flex w-[96vw] max-w-[920px] flex-row gap-0 p-0 sm:max-w-[920px]"
      >
        <div className="flex w-52 shrink-0 flex-col border-r">
          <div className="p-4 pb-2">
            <SheetTitle className="text-lg">设置</SheetTitle>
            <p className="text-muted-foreground mt-1 text-xs">
              Muse 复刻版 · 在你自己的电脑上运行
              <br />
              当前助手：{assistantName}
            </p>
          </div>
          <SectionNav
            current={section}
            onPick={setSection}
          />
        </div>
        <div className="min-w-0 flex-1 overflow-y-auto p-5">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-xl font-semibold">{section.label}</h2>
            <Button
              variant="ghost"
              size="sm"
              onClick={refresh}
              disabled={loading}
            >
              <RefreshCw
                className={`mr-1 h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
              />
              刷新状态
            </Button>
          </div>
          {/* 安全存储自己会叫醒整台，也自己说明；文件不在那台里 */}
          {!["vault", "files"].includes(section.id) && sys?.machine && sys.machine.state !== "awake" && (
            <p className="text-muted-foreground mb-3 text-sm">
              整台 VM 没醒着，里面的东西暂时读不到；打开设置不会叫醒它，用到时会自动醒。
            </p>
          )}
          {section.render({ sys, refresh, open, close: () => setOpen(false) })}
        </div>
      </SheetContent>
    </Sheet>
  );
}

function SectionNav({
  current,
  onPick,
}: {
  current: Section;
  onPick: (section: Section) => void;
}) {
  return (
    <nav className="flex-1 overflow-y-auto px-2 pb-4">
      {SECTIONS.map((s) => (
        <button
          key={s.id}
          onClick={() => onPick(s)}
          className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm transition ${current.id === s.id ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"}`}
        >
          <s.icon className="h-4 w-4 shrink-0" />
          {s.label}
        </button>
      ))}
    </nav>
  );
}

/** 整套系统的现状：每次打开面板取一次，「刷新状态」再取 */
function useSystem(open: boolean) {
  const [sys, setSys] = useState<Sys>(null);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setSys(await loadSystem());
    } catch {
      toast.error("系统状态拉取失败", { id: "system-status" }); // 自动更新时不叠一串
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) refresh();
  }, [open, refresh]);

  return { sys, loading, refresh };
}

function useAssistantName() {
  const [name, setName] = useState(DEFAULT_ASSISTANT_NAME);
  useEffect(() => {
    const read = () =>
      setName(
        localStorage.getItem(PREFERENCE.assistantName) ??
          DEFAULT_ASSISTANT_NAME,
      );
    read();
    window.addEventListener(ASSISTANT_NAME_CHANGED, read);
    return () => window.removeEventListener(ASSISTANT_NAME_CHANGED, read);
  }, []);
  return name;
}
