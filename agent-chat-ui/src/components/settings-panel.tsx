"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { loadSystem, type Sys } from "@/lib/api/system";
import { toast } from "sonner";
import {
  Settings,
  Globe,
  Plug,
  Monitor,
  Folder,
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
} from "lucide-react";
import { ChannelsSection } from "./settings/channels";
import { ComputerSection } from "./settings/computer";
import { BrowserSection, ConnectorsSection } from "./settings/connectors";
import { DevicesSection } from "./settings/devices";
import { GeneralSection } from "./settings/general";
import { HelpSection, SignoutSection, WalletSection } from "./settings/misc";
import { PermissionsSection } from "./settings/permissions";
import { DataSection, FilesystemSection } from "./settings/storage";
import { VaultSection } from "./settings/vault";
import { VoiceAvatarSection, VoiceInputSection } from "./settings/voice";

/**
 * 左下角「设置」：对照 Muse 本体的设置页（通用/浏览器/连接器/电脑使用/
 * 文件系统访问权限/语音输入/钱包/安全存储/权限/消息渠道/设备/数据控制/
 * 声音和虚拟形象/帮助与支持/退出）逐项复刻，能接真实数据的都接复刻栈
 * 的真实状态，不是摆样子的空壳。各分区在 components/settings/ 下，取数在 lib/api/。
 */

const SECTIONS = [
  { id: "general", label: "通用", icon: Settings },
  { id: "browser", label: "浏览器", icon: Globe },
  { id: "connectors", label: "连接器", icon: Plug },
  { id: "computer", label: "电脑使用", icon: Monitor },
  { id: "filesystem", label: "文件系统访问权限", icon: Folder },
  { id: "voice-input", label: "语音输入", icon: Mic },
  { id: "wallet", label: "钱包", icon: Wallet },
  { id: "vault", label: "安全存储", icon: Shield },
  { id: "permissions", label: "权限", icon: Key },
  { id: "channels", label: "消息渠道", icon: MessageSquare },
  { id: "devices", label: "设备", icon: Cpu },
  { id: "data", label: "数据控制", icon: Database },
  { id: "voice-avatar", label: "声音和虚拟形象", icon: Volume2 },
  { id: "help", label: "帮助与支持", icon: HelpCircle },
  { id: "signout", label: "退出", icon: LogOut },
] as const;

type SectionId = (typeof SECTIONS)[number]["id"];

export function SettingsPanel() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    // 全站默认深色（对照 Muse 本体的样子）；用户在设置里选过则以其为准
    // 默认浅色，不跟随系统；只有用户在设置里明确点了「深色」才是深色
    const dark = localStorage.getItem("replica-appearance") === "dark";
    document.documentElement.classList.toggle("dark", dark);
  }, []);
  const [assistantName, setAssistantName] = useState("主助手");
  useEffect(() => {
    const read = () =>
      setAssistantName(
        localStorage.getItem("replica-assistant-name") ?? "主助手",
      );
    read();
    window.addEventListener("replica-name-changed", read);
    return () => window.removeEventListener("replica-name-changed", read);
  }, []);
  const [section, setSection] = useState<SectionId>("general");
  const [sys, setSys] = useState<Sys>(null);
  const [loading, setLoading] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setSys(await loadSystem());
    } catch {
      toast.error("系统状态拉取失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) refresh();
  }, [open, refresh]);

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
          <nav className="flex-1 overflow-y-auto px-2 pb-4">
            {SECTIONS.map((s) => (
              <button
                key={s.id}
                onClick={() => setSection(s.id)}
                className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm transition ${section === s.id ? "bg-muted font-medium" : "text-muted-foreground hover:bg-muted/60 hover:text-foreground"}`}
              >
                <s.icon className="h-4 w-4 shrink-0" />
                {s.label}
              </button>
            ))}
          </nav>
        </div>
        <div className="min-w-0 flex-1 overflow-y-auto p-5">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-xl font-semibold">
              {SECTIONS.find((s) => s.id === section)?.label}
            </h2>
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
          {section === "general" && <GeneralSection sys={sys} />}
          {section === "browser" && <BrowserSection sys={sys} />}
          {section === "connectors" && (
            <ConnectorsSection
              sys={sys}
              refresh={refresh}
            />
          )}
          {section === "computer" && <ComputerSection sys={sys} />}
          {section === "filesystem" && <FilesystemSection sys={sys} />}
          {section === "voice-input" && <VoiceInputSection />}
          {section === "wallet" && <WalletSection />}
          {section === "vault" && <VaultSection active={open} />}
          {section === "permissions" && <PermissionsSection sys={sys} />}
          {section === "channels" && <ChannelsSection sys={sys} />}
          {section === "devices" && <DevicesSection sys={sys} />}
          {section === "data" && (
            <DataSection
              sys={sys}
              refresh={refresh}
            />
          )}
          {section === "voice-avatar" && <VoiceAvatarSection />}
          {section === "help" && <HelpSection />}
          {section === "signout" && (
            <SignoutSection close={() => setOpen(false)} />
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
