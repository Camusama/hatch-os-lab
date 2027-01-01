"use client";

import type { Which } from "@/lib/api/vault";
import { cn } from "@/lib/utils";

const ENDS: [Which, string][] = [
  ["hatch_cloud", "HatchOS（Sprites）"],
  ["sandbox", "HatchOS VM"],
];

/** 看哪一套 HatchOS 里的 */
export function WhichHatchOS({
  which,
  onPick,
}: {
  which: Which;
  onPick: (which: Which) => void;
}) {
  return (
    <div className="mb-4">
      <div
        role="radiogroup"
        aria-label="看哪一套 HatchOS 里的"
        className="border-ink/20 inline-flex overflow-hidden rounded-md border"
      >
        {ENDS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={id === which}
            onClick={() => onPick(id)}
            className={cn(
              "min-h-8 px-3 py-1 text-sm -outline-offset-2",
              id === which ? "bg-ink text-app" : "hover:text-ink-secondary",
            )}
          >
            {label}
          </button>
        ))}
      </div>
      <p className="text-muted-foreground mt-1.5 text-xs">
        两套各有各的，互不相通。对话选了哪一套，用的就是哪一套里的；选 E2B 或
        Sprites 的对话用 HatchOS VM 里的。
      </p>
    </div>
  );
}
