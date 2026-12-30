import { api } from "./client";

export type VaultEntry = {
  id: string;
  kind: string;
  label: string;
  username_hint: string;
  bound_origin: string;
};

const ERRORS: [string, string][] = [
  [
    "bound_origin must be",
    "绑定站点要写成 https://域名，不带路径，例如 https://www.bestbuy.com",
  ],
  ["required", "有必填项没填"],
  ["not_found", "这一条已经不在了"],
  ["builtin", "系统内置条目不能改动"],
  ["vault_admin_unreachable", "安全盒暂时连不上"],
];

async function call<T>(method: string, body?: unknown, path = "vault"): Promise<T> {
  try {
    return await api<T>(path, { method, body });
  } catch (e) {
    const code = (e as Error).message;
    throw new Error(
      ERRORS.find(([k]) => code.includes(k))?.[1] ?? `操作失败（${code}）`,
      { cause: e },
    );
  }
}

type NewEntry = {
  label: string;
  bound_origin: string;
  username: string;
  password: string;
};
/** look：只数一数，不为它叫醒 VM；睡着时会失败 */
export const listVaultEntries = async ({ look = false } = {}) =>
  (
    await call<{ entries?: VaultEntry[] }>(
      "GET",
      undefined,
      look ? "vault?look=1" : "vault",
    )
  ).entries ?? [];
export const addVaultEntry = (e: NewEntry) => call("POST", e);
/** 没给的字段保持不变 */
export const editVaultEntry = (id: string, e: Partial<NewEntry>) =>
  call("PATCH", { entry_id: id, ...e });
export const removeVaultEntry = (id: string) =>
  call("DELETE", { entry_id: id });
