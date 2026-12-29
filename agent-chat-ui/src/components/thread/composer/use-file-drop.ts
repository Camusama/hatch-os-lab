import { useEffect, useRef, useState } from "react";

const swallow = (e: DragEvent) => {
  e.preventDefault();
  e.stopPropagation();
};
const carriesFiles = (e: DragEvent) =>
  !!e.dataTransfer?.types?.includes("Files");

/**
 * 把文件拖进窗口：放手可以在任何地方；拖到 dropRef 上面时 dragOver 为真，用来亮边框。
 * onFiles 换了会重新挂监听，调用方要用 useCallback 稳住它。
 */
export function useFileDrop(onFiles: (files: File[]) => void) {
  const [dragOver, setDragOver] = useState(false);
  const dropRef = useRef<HTMLDivElement>(null);
  // 拖着文件经过子元素时会成对冒出 enter/leave，数到 0 才算真的离开窗口
  const dragDepth = useRef(0);

  useEffect(() => {
    const dropZone = dropRef.current;
    if (!dropZone) return;

    const endDrag = () => {
      dragDepth.current = 0;
      setDragOver(false);
    };
    const onWindowEnter = (e: DragEvent) => {
      if (!carriesFiles(e)) return;
      dragDepth.current += 1;
      setDragOver(true);
    };
    const onWindowLeave = (e: DragEvent) => {
      if (!carriesFiles(e)) return;
      dragDepth.current -= 1;
      if (dragDepth.current <= 0) endDrag();
    };
    const onWindowDrop = (e: DragEvent) => {
      swallow(e);
      endDrag();
      if (e.dataTransfer) onFiles(Array.from(e.dataTransfer.files));
    };
    const onZoneOver = (e: DragEvent) => {
      swallow(e);
      setDragOver(true);
    };
    const onZoneLeave = (e: DragEvent) => {
      swallow(e);
      setDragOver(false);
    };

    // 组件卸载、或 onFiles 换了要重挂时，一次全部解除
    const listening = new AbortController();
    const { signal } = listening;
    window.addEventListener("dragenter", onWindowEnter, { signal });
    window.addEventListener("dragleave", onWindowLeave, { signal });
    window.addEventListener("drop", onWindowDrop, { signal });
    window.addEventListener("dragend", endDrag, { signal });
    window.addEventListener("dragover", swallow, { signal });
    dropZone.addEventListener("dragover", onZoneOver, { signal });
    dropZone.addEventListener("dragenter", onZoneOver, { signal });
    dropZone.addEventListener("dragleave", onZoneLeave, { signal });
    return () => {
      listening.abort();
      dragDepth.current = 0;
    };
  }, [onFiles]);

  return { dragOver, dropRef };
}
