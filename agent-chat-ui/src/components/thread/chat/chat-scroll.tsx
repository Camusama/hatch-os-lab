import { type ReactNode, useEffect } from "react";
import { ArrowDown } from "lucide-react";
import { useStickToBottomContext } from "use-stick-to-bottom";
import { Button } from "@/components/ui/button";

/** 消息区：上面是可滚动的内容，下面是贴底的输入区。 */
export function StickyToBottomContent(props: {
  content: ReactNode;
  footer?: ReactNode;
  className?: string;
  contentClassName?: string;
  /** 摆着的是旧内容，正在重读：上面的按钮先点不到 */
  contentInert?: boolean;
}) {
  const context = useStickToBottomContext();
  return (
    <div
      ref={context.scrollRef}
      style={{ width: "100%", height: "100%" }}
      className={props.className}
    >
      <div
        ref={context.contentRef}
        inert={props.contentInert}
        className={props.contentClassName}
      >
        {props.content}
      </div>

      {props.footer}
    </div>
  );
}

/** 装载完后连着贴底几帧：代码块、图片这类会晚一点撑开高度 */
const SETTLE_FRAMES = 6;

/**
 * 打开、切换、刷新对话时一步直接贴底，不出现从顶滚到底的过程；
 * 贴好之前通过 onRestoring(true) 让内容区先隐藏，避免闪一帧错误位置。
 */
export function JumpToLatestOnOpen(props: {
  threadId: string | null;
  /** 该对话的内容已经装载完 */
  settled: boolean;
  onRestoring: (restoring: boolean) => void;
}) {
  const { scrollRef, scrollToBottom } = useStickToBottomContext();
  const { threadId, settled, onRestoring } = props;

  useEffect(() => {
    if (!threadId) {
      onRestoring(false);
      return;
    }
    if (!settled) {
      onRestoring(true);
      return;
    }
    const el = scrollRef.current;
    const jump = () => {
      if (el) el.scrollTop = el.scrollHeight;
    };
    const stick = () =>
      void scrollToBottom({ animation: "instant", ignoreEscapes: true });
    jump();
    stick();
    let frames = 0;
    let raf = requestAnimationFrame(function settle() {
      jump();
      if (++frames < SETTLE_FRAMES) {
        raf = requestAnimationFrame(settle);
        return;
      }
      stick();
      onRestoring(false);
    });
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadId, settled]);

  return null;
}

export function ScrollToBottom(props: { className?: string }) {
  const { isAtBottom, scrollToBottom } = useStickToBottomContext();

  if (isAtBottom) return null;
  return (
    <Button
      variant="outline"
      className={props.className}
      onClick={() => scrollToBottom()}
    >
      <ArrowDown className="h-4 w-4" />
      <span>回到底部</span>
    </Button>
  );
}
