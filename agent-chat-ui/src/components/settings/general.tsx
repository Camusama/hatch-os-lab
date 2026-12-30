"use client";

import { Button } from "@/components/ui/button";
import { type Sys } from "@/lib/api/system";
import { usePreference } from "@/hooks/use-preference";
import { applyAppearance, PREFERENCE } from "@/lib/preferences";
import { Card, Row } from "./parts";
import { RoutinesCard } from "./routines-card";
import { RunModeCard } from "./run-mode-card";

export function GeneralSection({ sys }: { sys: Sys }) {
  return (
    <div>
      <Card title="本地账户">
        <Row
          label="账户"
          value="Tianbo Yang"
        />
        <Row
          label="方案"
          value="在自己的电脑上运行，不按订阅计费"
        />
      </Card>
      <RoutinesCard />
      <RunModeCard />
      <UsageCard sys={sys} />
      <LanguageCard />
      <AppearanceCard />
    </div>
  );
}

function UsageCard({ sys }: { sys: Sys }) {
  return (
    <Card title="使用情况（真实计数）">
      <Row
        label="对话"
        value={
          sys?.threads ? `${sys.threads.length} 条` : sys ? "暂时读不到" : "…"
        }
      />
      <Row
        label="自动保存的对话进度"
        value={
          sys?.checkpointCount != null
            ? `${sys.checkpointCount} 份，重启不丢`
            : "暂时读不到"
        }
      />
      <Row
        label="安全盒条目"
        value={
          sys?.vaultEntries != null ? `${sys.vaultEntries} 条` : "暂时读不到"
        }
      />
      <Row
        label="收件箱消息"
        value={sys ? `${sys.inbox.total} 条` : "…"}
      />
      <Row
        label="连接"
        value={sys?.connections ? `${sys.connections.length} 条` : "…"}
      />
    </Card>
  );
}

function LanguageCard() {
  const [language, setLanguage] = usePreference(
    PREFERENCE.language,
    "简体中文",
  );
  return (
    <Card title="语言">
      <div className="flex gap-2">
        {["简体中文", "English"].map((l) => (
          <Button
            key={l}
            size="sm"
            variant={language === l ? "default" : "outline"}
            onClick={() => setLanguage(l)}
          >
            {l}
          </Button>
        ))}
      </div>
      <p className="text-muted-foreground mt-2 text-xs">
        这个偏好真实生效于：语音输入的识别语言、声音页的朗读语言。
        界面文字目前只有中文，不会跟着切换。 助手说什么语言，跟着你的消息走。
      </p>
    </Card>
  );
}

function AppearanceCard() {
  const [appearance, saveAppearance] = usePreference(
    PREFERENCE.appearance,
    "light",
  );
  // 只在点击时切换：挂载时 appearance 还是初始值，那时就应用会先闪一下别的颜色
  const setAppearance = (next: string) => {
    saveAppearance(next);
    applyAppearance(next);
  };
  return (
    <Card title="外观">
      <div className="flex gap-2">
        {[
          ["light", "浅色"],
          ["dark", "深色"],
        ].map(([v, l]) => (
          <Button
            key={v}
            size="sm"
            variant={appearance === v ? "default" : "outline"}
            onClick={() => setAppearance(v)}
          >
            {l}
          </Button>
        ))}
      </div>
    </Card>
  );
}
