import type { FileChanges } from "./api/files";

const SHOWN = 20;

/** 退回一版会怎样，一类一行；没有的不列。全空 = 和现在一样 */
export const describeChanges = (changes: FileChanges): string[] =>
  (
    [
      ["改回去", changes.changed],
      ["找回来", changes.back],
      ["会没有", changes.gone],
    ] as const
  )
    .filter(([, names]) => names.length > 0)
    .map(
      ([label, names]) =>
        `${label}（${names.length}）：${names.slice(0, SHOWN).join("、")}${names.length > SHOWN ? " 等" : ""}`,
    );
