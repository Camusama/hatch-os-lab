"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PasswordInput } from "@/components/ui/password-input";
import {
  addVaultEntry,
  editVaultEntry,
  listVaultEntries,
  removeVaultEntry,
  type VaultEntry,
} from "@/lib/api/vault";
import { toast } from "sonner";
import { Card, Row } from "./parts";

function Field({
  id,
  label,
  children,
}: {
  id: string;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  );
}

/** 新增和编辑共用。编辑时账号、密码留空 = 不变；旧值读不出来，所以不预填。 */
function VaultForm({
  entry,
  onDone,
  onCancel,
}: {
  entry?: VaultEntry;
  onDone: () => void;
  onCancel: () => void;
}) {
  const [label, setLabel] = useState(entry?.label ?? "");
  const [origin, setOrigin] = useState(entry?.bound_origin ?? "");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const uid = React.useId();

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    setBusy(true);
    try {
      if (entry) {
        await editVaultEntry(entry.id, {
          label: label.trim(),
          ...(origin.trim() !== entry.bound_origin && {
            bound_origin: origin.trim(),
          }),
          ...(username.trim() && { username: username.trim() }),
          ...(password && { password }),
        });
      } else {
        await addVaultEntry({
          label: label.trim(),
          bound_origin: origin.trim(),
          username: username.trim(),
          password,
        });
      }
      toast.success(entry ? "已保存" : "已新增");
      onDone();
    } catch (e) {
      toast.error((e as Error).message);
      setBusy(false);
    }
  };

  const ready =
    label.trim() && origin.trim() && (entry || (username.trim() && password));

  return (
    <form
      onSubmit={submit}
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
          value={label}
          onChange={(e) => setLabel(e.target.value)}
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
          value={origin}
          onChange={(e) => setOrigin(e.target.value)}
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
          value={username}
          onChange={(e) => setUsername(e.target.value)}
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
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder={entry ? "重新输入以覆盖（留空不变）" : ""}
        />
      </Field>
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
    </form>
  );
}

export function VaultSection({ active }: { active: boolean }) {
  const [entries, setEntries] = useState<VaultEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // 正在编辑的条目 id；"new" = 新增
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setEntries(await listVaultEntries());
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    if (active) load();
  }, [active, load]);

  const done = () => {
    setEditing(null);
    load();
  };

  const remove = async (id: string) => {
    try {
      await removeVaultEntry(id);
      toast.success("已删除");
    } catch (e) {
      toast.error((e as Error).message);
    }
    load();
  };

  return (
    <div>
      <div className="mb-3 flex items-start justify-between gap-4">
        <p className="text-muted-foreground text-sm">
          密码由你在这里直接存入安全盒，不经过助手，存入后不再显示。
        </p>
        <Button
          size="sm"
          className="shrink-0"
          onClick={() => setEditing("new")}
          disabled={editing === "new"}
        >
          新增
        </Button>
      </div>
      {editing === "new" && (
        <Card title="新增条目">
          <VaultForm
            onDone={done}
            onCancel={() => setEditing(null)}
          />
        </Card>
      )}
      {error && <p className="text-danger mb-3 text-sm">{error}</p>}
      {entries?.length === 0 && (
        <p className="text-muted-foreground text-sm">还没有条目。</p>
      )}
      {entries?.map((e) => (
        <div
          key={e.id}
          data-testid={`vault-entry-${e.id}`}
        >
          <Card>
            {editing === e.id ? (
              <VaultForm
                entry={e}
                onDone={done}
                onCancel={() => setEditing(null)}
              />
            ) : (
              <EntryDetails
                entry={e}
                onEdit={() => setEditing(e.id)}
                onRemove={() => remove(e.id)}
              />
            )}
          </Card>
        </div>
      ))}
    </div>
  );
}

function EntryDetails({
  entry,
  onEdit,
  onRemove,
}: {
  entry: VaultEntry;
  onEdit: () => void;
  onRemove: () => void;
}) {
  if (entry.kind !== "password")
    return (
      <>
        <div className="font-medium">{entry.label}</div>
        <p className="text-muted-foreground mt-1 text-sm">
          系统自带的钥匙，用于助手之间通信，没有账号和绑定站点，不能编辑或删除。
        </p>
      </>
    );
  return (
    <>
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium break-all">{entry.label}</span>
        <span className="flex shrink-0 gap-1">
          <Button
            size="sm"
            variant="ghost"
            onClick={onEdit}
          >
            编辑
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="text-danger hover:text-danger"
            onClick={onRemove}
          >
            删除
          </Button>
        </span>
      </div>
      <Row
        label="账号"
        value={entry.username_hint}
      />
      <Row
        label="绑定站点"
        value={entry.bound_origin}
      />
    </>
  );
}
