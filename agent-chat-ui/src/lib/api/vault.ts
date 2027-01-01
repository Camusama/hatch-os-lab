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
  ["vault_outside_unreachable", "Sprites 那台机器暂时连不上"],
];

/** 哪一套 HatchOS 里的：这台 Mac 上的，还是装在 Sprites 里的。两边互不相通 */
export type Which = "sandbox" | "hatch_cloud";
const at = (which: Which) =>
  which === "sandbox" ? "vault" : `vault?at=${which}`;

async function call<T>(
  method: string,
  body: unknown,
  path: string,
): Promise<T> {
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
export const listVaultEntries = async ({
  look = false,
  which = "sandbox" as Which,
} = {}) =>
  (
    await call<{ entries?: VaultEntry[] }>(
      "GET",
      undefined,
      look ? "vault?look=1" : at(which),
    )
  ).entries ?? [];
export const addVaultEntry = (which: Which, e: NewEntry) =>
  call("POST", e, at(which));
/** 没给的字段保持不变 */
export const editVaultEntry = (
  which: Which,
  id: string,
  e: Partial<NewEntry>,
) => call("PATCH", { entry_id: id, ...e }, at(which));
export const removeVaultEntry = (which: Which, id: string) =>
  call("DELETE", { entry_id: id }, at(which));
