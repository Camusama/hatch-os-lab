"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  listVaultEntries,
  removeVaultEntry,
  type VaultEntry,
  type Which,
} from "@/lib/api/vault";
import { toast } from "sonner";
import { Card, Row } from "./parts";
import { VaultForm } from "./vault-form";
import { WhichHatchOS } from "./which-hatchos";

/** 安全盒里的条目，设置面板开着（active）时才取 */
function useVaultEntries(active: boolean, which: Which) {
  const [entries, setEntries] = useState<VaultEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    async (stale: () => boolean = () => false) => {
      try {
        const found = await listVaultEntries({ which });
        if (stale()) return;
        setEntries(found);
        setError(null);
      } catch (e) {
        if (!stale()) setError((e as Error).message);
      }
    },
    [which],
  );

  useEffect(() => {
    let left = false; // 换了一套，先发出去的那次就不算数了
    setEntries(null);
    setError(null);
    if (active) load(() => left);
    return () => {
      left = true;
    };
  }, [active, load]);

  const remove = async (id: string) => {
    try {
      await removeVaultEntry(which, id);
      toast.success("已删除");
    } catch (e) {
      toast.error((e as Error).message);
    }
    load();
  };

  return { entries, error, load, remove };
}

export function VaultSection({ active }: { active: boolean }) {
  const [which, setWhich] = useState<Which>("hatch_cloud");
  const { entries, error, load, remove } = useVaultEntries(active, which);
  // 正在编辑的条目 id；"new" = 新增
  const [editing, setEditing] = useState<string | null>(null);
  const done = () => {
    setEditing(null);
    load();
  };

  return (
    <div>
      <WhichHatchOS
        which={which}
        onPick={(to) => {
          setEditing(null);
          setWhich(to);
        }}
      />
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
            which={which}
            onDone={done}
            onCancel={() => setEditing(null)}
          />
        </Card>
      )}
      {error && <p className="text-danger mb-3 text-sm">{error}</p>}
      {!entries && !error && (
        <p className="text-muted-foreground text-sm">
          正在打开安全盒…机器睡着时要先叫醒它，
          {which === "sandbox" ? "可能要等半分钟左右。" : "几秒钟。"}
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
                which={which}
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
