"use client";

import { useEffect, useState } from "react";
import { createBrowserClient } from "@supabase/ssr";
import type { User } from "@supabase/supabase-js";
import { Button } from "@/components/ui/button";
import { GitHubSVG } from "@/components/icons/github";
import { SUPABASE_KEY, SUPABASE_URL } from "@/lib/auth";

const PROVIDERS = [
  { id: "github", name: "GitHub" },
  { id: "google", name: "Google" },
] as const;
type ProviderId = (typeof PROVIDERS)[number]["id"];

const MESSAGES: Record<string, string> = {
  email_not_allowed: "这个邮箱不在允许名单里，不能进入。",
  identity_not_linked: "这个登录方式还没绑定到主人账号。请先用已绑定的方式登录，再回到本页绑定它。",
  signup_disabled:
    "这个账号不能进入：它不在允许名单里，或还没绑定。如果是你本人，请先用另一个方式登录，再回到本页绑定它。",
  identity_already_exists: "这个登录方式已经绑定在另一个账号上了。",
};

function GoogleMark() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path fill="#4285F4" d="M23.5 12.3c0-.8-.1-1.6-.2-2.3H12v4.4h6.5a5.5 5.5 0 0 1-2.4 3.6v3h3.9c2.2-2.1 3.5-5.1 3.5-8.7Z" />
      <path fill="#34A853" d="M12 24c3.2 0 6-1.1 8-2.9l-3.9-3c-1.1.7-2.5 1.2-4.1 1.2-3.1 0-5.8-2.1-6.7-5H1.3v3.1A12 12 0 0 0 12 24Z" />
      <path fill="#FBBC05" d="M5.3 14.3a7.2 7.2 0 0 1 0-4.6V6.6h-4a12 12 0 0 0 0 10.8l4-3.1Z" />
      <path fill="#EA4335" d="M12 4.7c1.8 0 3.3.6 4.6 1.8L20 3.1A12 12 0 0 0 1.3 6.6l4 3.1c.9-2.9 3.6-5 6.7-5Z" />
    </svg>
  );
}

/** 登录页要的全部状态：谁登录着、有哪些入口、出了什么错，以及登录 / 绑定 / 退出。 */
function useLogin() {
  const [supabase] = useState(() =>
    SUPABASE_URL && SUPABASE_KEY ? createBrowserClient(SUPABASE_URL, SUPABASE_KEY) : null,
  );
  const [user, setUser] = useState<User | null>(null);
  const [ready, setReady] = useState(false);
  const [denied, setDenied] = useState(false);
  const [error, setError] = useState("");
  // 只显示 Supabase 里真正开启的入口：以后开了 Google，这里自动出现，不用改代码
  const [enabledProviders, setEnabledProviders] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!SUPABASE_URL) return;
    fetch(`${SUPABASE_URL}/auth/v1/settings`, { headers: { apikey: SUPABASE_KEY } })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((d) => setEnabledProviders(d.external ?? {}))
      .catch(() => setError("暂时连不上登录服务，请刷新重试。"));
  }, []);

  useEffect(() => {
    if (!supabase) {
      setError("登录还没配置好。");
      setReady(true);
      return;
    }
    const query = new URLSearchParams(window.location.search);
    const hash = new URLSearchParams(window.location.hash.slice(1));
    const code = query.get("denied") ?? query.get("error_code") ?? hash.get("error_code");
    const failed = code ?? query.get("error") ?? hash.get("error");
    // 带 ?code= 回来时，客户端初始化会先把它换成会话，getUser 等它完成
    void supabase.auth.getUser().then(({ data }) => {
      if (data.user && query.has("code") && !query.has("linked")) {
        window.location.replace("/");
        return;
      }
      if (failed) setError(MESSAGES[failed] ?? `登录没有成功（${failed}），请重试。`);
      else if (query.has("code") && !data.user) setError("登录没有成功，请重试。");
      setDenied(query.has("denied"));
      setUser(data.user);
      setReady(true);
    });
  }, [supabase]);

  const signInOrLink = async (provider: ProviderId) => {
    if (!supabase) return;
    setError("");
    const back = `${window.location.origin}/login`;
    const { error: e } = user
      ? await supabase.auth.linkIdentity({ provider, options: { redirectTo: `${back}?linked=1` } })
      : await supabase.auth.signInWithOAuth({ provider, options: { redirectTo: back } });
    if (e) setError(MESSAGES[e.code ?? ""] ?? e.message);
  };

  const signOut = async () => {
    await supabase?.auth.signOut();
    window.location.replace("/login");
  };

  return { user, ready, denied, error, enabledProviders, signInOrLink, signOut };
}

export default function LoginPage() {
  const { user, ready, denied, error, enabledProviders, signInOrLink, signOut } = useLogin();
  const linked = new Set(user?.identities?.map((i) => i.provider));

  return (
    <main className="bg-background flex min-h-screen items-center justify-center p-6">
      <div className="flex w-full max-w-sm flex-col gap-6">
        <div className="flex flex-col gap-1.5">
          <h1 className="text-xl font-semibold tracking-tight">Muse · 复刻版</h1>
          <p className="text-muted-foreground text-sm">
            {user ? `已登录：${user.email}` : "登录后使用"}
          </p>
        </div>
        {error && (
          <p role="alert" className="text-destructive text-sm">
            {error}
          </p>
        )}
        {ready && !denied && (
          <div className="flex flex-col gap-2">
            {user && (
              <Button size="lg" onClick={() => window.location.replace("/")}>
                进入
              </Button>
            )}
            {PROVIDERS.filter(({ id }) => enabledProviders[id]).map(({ id, name }) => (
              <Button
                key={id}
                size="lg"
                variant="outline"
                disabled={linked.has(id)}
                onClick={() => void signInOrLink(id)}
              >
                {id === "github" ? <GitHubSVG /> : <GoogleMark />}
                {!user ? `使用 ${name} 登录` : linked.has(id) ? `${name} 已绑定` : `绑定 ${name}`}
              </Button>
            ))}
          </div>
        )}
        {user && (
          <Button variant="ghost" onClick={() => void signOut()}>
            {denied ? "退出，换个账号" : "退出登录"}
          </Button>
        )}
      </div>
    </main>
  );
}
