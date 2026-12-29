"use client";

import { Button } from "@/components/ui/button";
import { PREFERENCE } from "@/lib/preferences";
import { LogOut } from "lucide-react";
import { toast } from "sonner";

export function SignoutSection({ close }: { close: () => void }) {
  const clearPreferences = () => {
    for (const key of Object.values(PREFERENCE)) localStorage.removeItem(key);
    toast.success("这个浏览器里的偏好已清除");
    close();
  };
  return (
    <div>
      <p className="text-muted-foreground mb-3 text-sm">
        这里的“退出”只清掉这个浏览器里存的偏好，不会退出登录。
      </p>
      <Button
        variant="outline"
        onClick={clearPreferences}
      >
        <LogOut className="mr-1 h-4 w-4" />
        清除这个浏览器里的偏好
      </Button>
    </div>
  );
}
