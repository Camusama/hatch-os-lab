/** 登录相关的公共配置：前端登录页和服务端 proxy.ts 共用。 */
export const SUPABASE_URL = process.env.NEXT_PUBLIC_SUPABASE_URL ?? "";
/** 公开 key（publishable / anon），设计上就可以出现在浏览器里 */
export const SUPABASE_KEY = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY ?? "";

export type Denial = "login_required" | "email_not_allowed" | "identity_not_linked";

/** 与后端 agent/api/auth.py 同一条规则：邮箱在白名单里，且就是主人那个 UID。只在服务端调用。 */
export function denialOf(claims: { sub?: string; email?: string } | undefined): Denial | null {
  if (!claims?.sub) return "login_required";
  const allowed = (process.env.AUTH_ALLOWED_EMAILS ?? "")
    .split(",")
    .map((e) => e.trim().toLowerCase())
    .filter(Boolean);
  if (!allowed.includes((claims.email ?? "").toLowerCase())) return "email_not_allowed";
  if (claims.sub !== process.env.AUTH_OWNER_UID) return "identity_not_linked";
  return null;
}
