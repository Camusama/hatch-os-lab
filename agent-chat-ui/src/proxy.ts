import { createServerClient } from "@supabase/ssr";
import { NextRequest, NextResponse } from "next/server";
import { denialOf, SUPABASE_KEY, SUPABASE_URL } from "@/lib/auth";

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
  }
  refreshed.forEach(({ name, value, options }) => res.cookies.set(name, value, options));
  return res;
}

export const config = { matcher: ["/((?!_next/|favicon\\.ico$).*)"] };
