import { XIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import { ArtifactContent, ArtifactTitle, useArtifactOpen } from "./artifact";

/** 聊天区右边的成品栏：没有成品打开时宽度为 0，也点不到。 */
export function ArtifactPane({ inert }: { inert: boolean }) {
  const [open, close] = useArtifactOpen();
  return (
    <div
      className={cn(
        "relative flex min-w-0 flex-col overflow-hidden",
        open ? "border-l" : "pointer-events-none",
      )}
      aria-hidden={!open}
      inert={!open || inert}
    >
      <div className="absolute inset-0 flex min-w-[30vw] flex-col">
        <div className="grid grid-cols-[1fr_auto] border-b p-4">
          <ArtifactTitle className="truncate overflow-hidden" />
          <button
            onClick={close}
            className="cursor-pointer"
          >
            <XIcon className="size-5" />
          </button>
        </div>
        <ArtifactContent className="relative flex-grow" />
      </div>
    </div>
  );
}
