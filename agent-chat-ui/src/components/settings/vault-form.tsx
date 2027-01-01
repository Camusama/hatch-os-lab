"use client";

import {
  type ChangeEvent,
  type FormEvent,
  type ReactNode,
  useId,
  useState,
} from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PasswordInput } from "@/components/ui/password-input";
import {
  addVaultEntry,
  editVaultEntry,
  type VaultEntry,
  type Which,
} from "@/lib/api/vault";
import { toast } from "sonner";

/** 表单里填了什么、能不能存、怎么存。给了 entry 就是编辑，没给是新增。 */
function useVaultForm(
  which: Which,
  entry: VaultEntry | undefined,
  onDone: () => void,
) {
  const [values, setValues] = useState({
    label: entry?.label ?? "",
    origin: entry?.bound_origin ?? "",
    username: "",
    password: "",
  });
  const [busy, setBusy] = useState(false);

  const edit =
    (field: keyof typeof values) => (e: ChangeEvent<HTMLInputElement>) => {
      const { value } = e.target;
      setValues((prev) => ({ ...prev, [field]: value }));
    };
  const { password } = values;
  const label = values.label.trim();
  const origin = values.origin.trim();
  const username = values.username.trim();
  const ready = label && origin && (entry || (username && password));

  const submit = async (ev: FormEvent) => {
    ev.preventDefault();
    setBusy(true);
    try {
      if (entry)
        await editVaultEntry(which, entry.id, {
          label,
          ...(origin !== entry.bound_origin && { bound_origin: origin }),
          ...(username && { username }),
          ...(password && { password }),
        });
      else
        await addVaultEntry(which, {
          label,
          bound_origin: origin,
          username,
          password,
        });
      toast.success(entry ? "已保存" : "已新增");
      onDone();
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  };

  return { values, edit, ready, busy, submit };
}

/** 新增和编辑共用。编辑时账号、密码留空 = 不变；旧值读不出来，所以不预填。 */
export function VaultForm({
  which,
  entry,
  onDone,
  onCancel,
}: {
  which: Which;
  entry?: VaultEntry;
  onDone: () => void;
  onCancel: () => void;
}) {
  const form = useVaultForm(which, entry, onDone);
  const uid = useId();
  return (
    <form
      onSubmit={form.submit}
      className="grid gap-3"
      autoComplete="off"
      data-testid="vault-form"
    >
      <Field
        id={`${uid}-label`}
        label="标签"
      >
        <Input
          id={`${uid}-label`}
          name="vault-label"
          value={form.values.label}
          onChange={form.edit("label")}
          placeholder="bestbuy.com"
        />
      </Field>
      <Field
        id={`${uid}-origin`}
        label="绑定站点"
      >
        <Input
          id={`${uid}-origin`}
          name="vault-origin"
          value={form.values.origin}
          onChange={form.edit("origin")}
          placeholder="https://www.bestbuy.com"
        />
      </Field>
      <Field
        id={`${uid}-username`}
        label="账号"
      >
        <Input
          id={`${uid}-username`}
          name="vault-username"
          autoComplete="off"
          value={form.values.username}
          onChange={form.edit("username")}
          placeholder={entry ? `${entry.username_hint}（留空不变）` : ""}
        />
      </Field>
      <Field
        id={`${uid}-password`}
        label="密码"
      >
        <PasswordInput
          id={`${uid}-password`}
          name="vault-password"
          autoComplete="new-password"
          value={form.values.password}
          onChange={form.edit("password")}
          placeholder={entry ? "重新输入以覆盖（留空不变）" : ""}
        />
      </Field>
      <FormButtons
        busy={form.busy}
        ready={!!form.ready}
        onCancel={onCancel}
      />
    </form>
  );
}

function Field({
  id,
  label,
  children,
}: {
  id: string;
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  );
}

function FormButtons({
  busy,
  ready,
  onCancel,
}: {
  busy: boolean;
  ready: boolean;
  onCancel: () => void;
}) {
  return (
    <div className="flex gap-2">
      <Button
        type="submit"
        size="sm"
        disabled={busy || !ready}
      >
        {busy ? "保存中…" : "保存"}
      </Button>
      <Button
        type="button"
        size="sm"
        variant="ghost"
        onClick={onCancel}
      >
        取消
      </Button>
    </div>
  );
}
