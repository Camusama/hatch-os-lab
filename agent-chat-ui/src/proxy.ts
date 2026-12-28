import { createServerClient } from "@supabase/ssr";
import { NextRequest, NextResponse } from "next/server";
import { denialOf, SUPABASE_KEY, SUPABASE_URL } from "@/lib/auth";

/** 400 天是浏览器允许的 cookie 寿命上限 */
const KEEP_SIGNED_IN = { path: "/", sameSite: "lax", maxAge: 400 * 24 * 60 * 60 } as const;

/**
 * 全站唯一的登录门，也是唯一给请求带 token 的地方：
 *  - 除登录页和静态资源外，每个页面、每个 /api/* 都先过这里；
 *  - 浏览器只连本站，会话在 cookie 里自动带上（EventSource 也一样），到期由这里续；
 *  - 通过后把 token 写进 Authorization 交给路由，由路由转给编排服务。
 * 所以业务组件里的 fetch / EventSource 不用改。
 */
export async function proxy(req: NextRequest) {
  const isApi = req.nextUrl.pathname.startsWith("/api/");
  if (req.nextUrl.pathname === "/login") return NextResponse.next();

  let refreshed: { name: string; value: string; options: object }[] = [];
  let token: string | undefined;
  let denial = denialOf(undefined);
  if (SUPABASE_URL && SUPABASE_KEY) {
    const supabase = createServerClient(SUPABASE_URL, SUPABASE_KEY, {
      cookies: {
        getAll: () => req.cookies.getAll(),
        setAll: (all) => {
          refreshed = all;
          all.forEach(({ name, value }) => req.cookies.set(name, value));
        },
      },
    });
    try {
      const { data } = await supabase.auth.getClaims(); // 用项目公钥验签，不只是解码
      denial = denialOf(data?.claims);
      if (!denial) token = (await supabase.auth.getSession()).data.session?.access_token;
      if (!denial && !token) denial = "login_required";
    } catch {
      denial = "login_required";
    }
  }

  let res: NextResponse;
  if (denial && isApi) {
    res = NextResponse.json(
      { error: denial },
      { status: denial === "login_required" ? 401 : 403, headers: { "Cache-Control": "no-store" } },
    );
  } else if (denial) {
    const to = req.nextUrl.clone();
    to.pathname = "/login";
    to.search = denial === "login_required" ? "" : `?denied=${denial}`;
    res = NextResponse.redirect(to);
  } else {
    const headers = new Headers(req.headers);
    headers.set("authorization", `Bearer ${token}`);
    res = NextResponse.next({ request: { headers } });
    // 每次打开页面都由服务端把登录 cookie 重新续满：登录时是页面脚本写的，Safari 只留 7 天
    if (!isApi) {
      req.cookies
        .getAll()
        .filter(({ name }) => /^sb-.+-auth-token(\.\d+)?$/.test(name))
        .forEach(({ name, value }) => res.cookies.set(name, value, KEEP_SIGNED_IN));
    }
  }
  refreshed.forEach(({ name, value, options }) => res.cookies.set(name, value, options));
  return res;
}

export const config = { matcher: ["/((?!_next/|favicon\\.ico$).*)"] };
