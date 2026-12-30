"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  listVaultEntries,
  removeVaultEntry,
  type VaultEntry,
} from "@/lib/api/vault";
import { toast } from "sonner";
import { Card, Row } from "./parts";
import { VaultForm } from "./vault-form";

/** 安全盒里的条目，设置面板开着（active）时才取 */
function useVaultEntries(active: boolean) {
  const [entries, setEntries] = useState<VaultEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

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

  const remove = async (id: string) => {
    try {
      await removeVaultEntry(id);
      toast.success("已删除");
    } catch (e) {
      toast.error((e as Error).message);
    }
    load();
  };

  return { entries, error, load, remove };
}

export function VaultSection({ active }: { active: boolean }) {
  const { entries, error, load, remove } = useVaultEntries(active);
  // 正在编辑的条目 id；"new" = 新增
  const [editing, setEditing] = useState<string | null>(null);
  const done = () => {
    setEditing(null);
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
      {!entries && !error && (
        <p className="text-muted-foreground text-sm">
          正在打开安全盒…整台 VM 睡着时要先叫醒它，可能要等半分钟左右。
        </p>
      )}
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
