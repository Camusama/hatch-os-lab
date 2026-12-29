import { v4 as uuidv4 } from "uuid";
import { ReactNode, useEffect, useRef } from "react";
import { motion } from "framer-motion";
import { cn } from "@/lib/utils";
import { useStreamContext } from "@/providers/Stream";
import {
  SLASH_COMMANDS,
  parseSlash,
} from "./slash-skills";
import { VoiceMode } from "./voice-mode";
import { useState, FormEvent } from "react";
import { Button } from "../ui/button";
import { Checkpoint, Message } from "@langchain/langgraph-sdk";
import { AssistantMessage, AssistantMessageLoading } from "./messages/ai";
import { HumanMessage } from "./messages/human";
import {
  DO_NOT_RENDER_ID_PREFIX,
  ensureToolCallsHaveResponses,
} from "@/lib/ensure-tool-responses";
import { TooltipIconButton } from "./tooltip-icon-button";
import {
  ArrowDown,
  ArrowUp,
  Square,
  SquarePen,
  PanelLeft,
  PanelRight,
  XIcon,
  Plus,
  Mic,
} from "lucide-react";
import { useQueryState, parseAsBoolean } from "nuqs";
import { StickToBottom, useStickToBottomContext } from "use-stick-to-bottom";
import { ConversationRail } from "./conversation-rail";
import { TaskPanel } from "./task-panel";
import { HEADER_H, useSideDrawer } from "./side-drawer";
import { getContentString } from "./utils";
import { useHub } from "@/providers/Hub";
import { toast } from "sonner";
import { getScroll, saveScroll, restoreTop, isAtBottomEl } from "@/lib/scroll-memory";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { Label } from "../ui/label";
import { Switch } from "../ui/switch";
import { useFileUpload } from "@/hooks/use-file-upload";
import { ContentBlocksPreview } from "./ContentBlocksPreview";
import {
  useArtifactOpen,
  ArtifactContent,
  ArtifactTitle,
  useArtifactContext,
} from "./artifact";

function StickyToBottomContent(props: {
  content: ReactNode;
  footer?: ReactNode;
  className?: string;
  contentClassName?: string;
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
        className={props.contentClassName}
      >
        {props.content}
      </div>

      {props.footer}
    </div>
  );
}

/**
 * 每个对话各记一份滚动位置：
 *  - 滚动时记 {scrollTop, 是否在底部}（装载完成前不记，避免把「正在切换」的瞬态写进去）；
 *  - 切回来 / 刷新后，等该对话装载完成再恢复：离开时不在底部 → 回到原 scrollTop（即使期间来了新消息）；
 *    离开时在底部（或第一次进入）→ 直接贴底，一步到位，不先到顶再滚下来；
 *  - 恢复期间内容区先隐藏，避免闪一帧错误位置。
 */
function ScrollMemory(props: {
  threadId: string | null;
  settled: boolean;
  onRestoring: (v: boolean) => void;
}) {
  const { scrollRef, scrollToBottom, stopScroll } = useStickToBottomContext();
  const active = useRef<string | null>(null);
  const { threadId, settled, onRestoring } = props;

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const on = () => {
      if (active.current)
        saveScroll(`chat:${active.current}`, {
          top: el.scrollTop,
          atBottom: isAtBottomEl(el),
        });
    };
    el.addEventListener("scroll", on, { passive: true });
    return () => el.removeEventListener("scroll", on);
  }, [scrollRef]);

  useEffect(() => {
    active.current = null;
    if (!threadId) {
      onRestoring(false);
      return;
    }
    if (!settled) {
      onRestoring(true);
      return;
    }
    const el = scrollRef.current;
    let cancelled = false;
    const finish = () => {
      if (cancelled) return;
      active.current = threadId;
      onRestoring(false);
    };
    // 打开/切换对话：始终一步直接置底（instant），内容区在此期间保持隐藏，不出现从顶滚到底的过程
    const jump = () => {
      if (el) el.scrollTop = el.scrollHeight;
    };
    jump();
    void scrollToBottom({ animation: "instant", ignoreEscapes: true });
    let frames = 0;
    let raf = 0;
    const settle = () => {
      if (cancelled) return;
      jump();
      if (++frames < 6) raf = requestAnimationFrame(settle);
      else {
        void scrollToBottom({ animation: "instant", ignoreEscapes: true });
        finish();
      }
    };
    raf = requestAnimationFrame(settle);
    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [threadId, settled]);

  return null;
}

function ScrollToBottom(props: { className?: string }) {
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

export function Thread() {
  const hub = useHub();
  const [artifactContext, setArtifactContext] = useArtifactContext();
  const [artifactOpen, closeArtifact] = useArtifactOpen();
  const { drawer, open: openDrawer, close: closeDrawer } = useSideDrawer();

  const [threadId, _setThreadId] = useQueryState("threadId");
  const [chatHistoryOpen, setChatHistoryOpen] = useQueryState(
    "chatHistoryOpen",
    parseAsBoolean.withDefault(false),
  );
  const [hideToolCalls, setHideToolCalls] = useQueryState(
    "hideToolCalls",
    parseAsBoolean.withDefault(false),
  );
  const [input, setInput] = useState("");
  const {
    contentBlocks,
    setContentBlocks,
    handleFileUpload,
    dropRef,
    removeBlock,
    resetBlocks: _resetBlocks,
    dragOver,
    handlePaste,
  } = useFileUpload();
  const [firstTokenReceived, setFirstTokenReceived] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const isLargeScreen = useMediaQuery("(min-width: 1024px)");

  const stream = useStreamContext();
  const messages = stream.messages;
  const isLoading = stream.isLoading;

  // ---- 语音模式：同一个 agent、同一个线程，语音转文字进线程、回复朗读出来
  const [voiceOpen, setVoiceOpen] = useState(false);
  const sendTextMessage = (text: string) => {
    const newHumanMessage: Message = {
      id: uuidv4(),
      type: "human",
      content: [{ type: "text", text }] as Message["content"],
    };
    const toolMessages = ensureToolCallsHaveResponses(stream.messages);
    stream.submit(
      { messages: [...toolMessages, newHumanMessage] },
      {
        streamMode: ["values"],
        streamSubgraphs: true,
        streamResumable: true,
        optimisticValues: (prev) => ({
          ...prev,
          messages: [
            ...(prev.messages ?? []),
            ...toolMessages,
            newHumanMessage,
          ],
        }),
      },
    );
  };

  // ---- 斜杠技能：/名字 参数 作为普通消息交给 agent，由它用 run_skill 执行，
  // ---- 结果先回到 agent，agent 用对话的方式转述（原始输出在工具调用详情里可展开）。
  const [slashIdx, setSlashIdx] = useState(0);
  const displayMessages = messages;
  const slashTyping = input.match(/^\/(\S*)$/);
  const slashMatches = slashTyping
    ? SLASH_COMMANDS.filter((c) => c.name.startsWith(slashTyping[1]))
    : [];

  // ---- 后台写入：子对话的结果卡、以及全部结束后主对话的合成答复，都是后端写进本对话的，
  // ---- 前端没有在流式接收。版本号变了就重读线程；正在回复或有消息排队时先等它结束，不打断。
  const rev = threadId ? (hub.revs[threadId] ?? 0) : 0;
  // 正在回复时发的消息先放在这里，这一轮结束后按顺序发出（SDK 的 React 版没有实现排队）
  const [outbox, setOutbox] = useState<
    { tid: string; message: Message; context?: Record<string, unknown> }[]
  >([]);
  const queued = outbox.filter((q) => q.tid === threadId);
  const seenRev = useRef<{ tid: string | null; rev: number; live: boolean }>({
    tid: null,
    rev: 0,
    live: false,
  });
  useEffect(() => {
    const prev = seenRev.current;
    // 切换对话、或任务流刚连上：只记基线，不重读
    if (prev.tid !== threadId || !prev.live) {
      if (threadId) seenRev.current = { tid: threadId, rev, live: hub.live };
      return;
    }
    if (!threadId || prev.rev === rev || isLoading || queued.length > 0) return;
    const back = threadId;
    const t1 = setTimeout(() => {
      seenRev.current = { tid: back, rev, live: true };
      setThreadId(null);
      setTimeout(() => setThreadId(back), 80);
    }, 300);
    return () => clearTimeout(t1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rev, threadId, isLoading, queued.length, hub.live]);

  const lastError = useRef<string | undefined>(undefined);

  const setThreadId = (id: string | null) => {
    _setThreadId(id);

    // close artifact and reset artifact context
    closeArtifact();
    setArtifactContext({});
  };

  useEffect(() => {
    if (!stream.error) {
      lastError.current = undefined;
      return;
    }
    try {
      const message = (stream.error as any).message;
      if (!message || lastError.current === message) {
        // Message has already been logged. do not modify ref, return early.
        return;
      }

      // Message is defined, and it has not been logged yet. Save it, and send the error
      lastError.current = message;
      toast.error("An error occurred. Please try again.", {
        description: (
          <p>
            <strong>Error:</strong> <code>{message}</code>
          </p>
        ),
        richColors: true,
        closeButton: true,
      });
    } catch {
      // no-op
    }
  }, [stream.error]);

  // TODO: this should be part of the useStream hook
  const prevMessageLength = useRef(0);
  useEffect(() => {
    if (
      messages.length !== prevMessageLength.current &&
      messages?.length &&
      messages[messages.length - 1].type === "ai"
    ) {
      setFirstTokenReceived(true);
    }

    prevMessageLength.current = messages.length;
  }, [messages]);

  const submitHuman = (
    message: Message,
    context?: Record<string, unknown>,
  ) => {
    const toolMessages = ensureToolCallsHaveResponses(stream.messages);
    stream.submit(
      { messages: [...toolMessages, message], context },
      {
        streamMode: ["values"],
        streamSubgraphs: true,
        streamResumable: true,
        optimisticValues: (prev) => ({
          ...prev,
          context,
          messages: [...(prev.messages ?? []), ...toolMessages, message],
        }),
      },
    );
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (input.trim().length === 0 && contentBlocks.length === 0) return;
    if (hub.pendingSideId) return; // 新侧聊还在对齐真实 id，避免发出去落到幽灵线程
    if (input.trim().startsWith("/") && !parseSlash(input.trim())) {
      toast.error("未知技能命令", {
        description:
          "可用：" + SLASH_COMMANDS.map((c) => "/" + c.name).join("  "),
      });
      return;
    }
    if (!isLoading) setFirstTokenReceived(false);

    const newHumanMessage: Message = {
      id: uuidv4(),
      type: "human",
      content: [
        ...(input.trim().length > 0 ? [{ type: "text", text: input }] : []),
        ...contentBlocks,
      ] as Message["content"],
    };

    const context =
      Object.keys(artifactContext).length > 0 ? artifactContext : undefined;

    // 正在回复、或对话还没装载好时也能发：先排队，轮到了按先后自动发出；
    // 前面还有排着的也排在它后面，不插队
    if (threadId && (isLoading || queued.length > 0 || stream.loadedThreadId !== threadId))
      setOutbox((q) => [...q, { tid: threadId, message: newHumanMessage, context }]);
    else submitHuman(newHumanMessage, context);

    setInput("");
    setContentBlocks([]);
  };

  // 轮到排队的消息：本对话空闲、已装载、没有挂着的审批卡，就发最早的一条
  const nextQueued = queued[0];
  useEffect(() => {
    if (!nextQueued || isLoading || stream.interrupt) return;
    if (stream.loadedThreadId !== threadId) return;
    const t = setTimeout(() => {
      setOutbox((q) => q.filter((x) => x !== nextQueued));
      setFirstTokenReceived(false);
      submitHuman(nextQueued.message, nextQueued.context);
    }, 150);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nextQueued, isLoading, stream.interrupt, stream.loadedThreadId, threadId]);

  const handleRegenerate = (
    parentCheckpoint: Checkpoint | null | undefined,
  ) => {
    // Do this so the loading state is correct
    prevMessageLength.current = prevMessageLength.current - 1;
    setFirstTokenReceived(false);
    stream.submit(undefined, {
      checkpoint: parentCheckpoint,
      streamMode: ["values"],
      streamSubgraphs: true,
      streamResumable: true,
    });
  };

  const chatStarted = !!threadId || !!messages.length;
  // 定时任务写的对话只读：发消息、改旧消息、重新回答都会改动它的历史，影响下一次写入
  const routine = hub.routines.find((x) => x.thread_id === threadId);
  const readOnly = !!routine;
  const convTitle =
    !threadId || threadId === hub.main?.thread_id
      ? "主对话"
      : (routine?.title ?? hub.sides.find((x) => x.thread_id === threadId)?.title ?? "侧聊");
  const hasNoAIOrToolMessages = !messages.find(
    (m) => m.type === "ai" || m.type === "tool",
  );

  return (
    // 贴住可见区域四边，高度不靠 vh/dvh 换算，地址栏收起或展开都撑满
    <div style={{ position: "fixed", inset: 0, display: "flex", overflow: "hidden" }}>
      <ConversationRail open={drawer === "left"} onClose={closeDrawer} />
      {drawer && (
        <div
          data-testid="drawer-backdrop"
          aria-hidden
          onClick={closeDrawer}
          style={{ position: "fixed", inset: `${HEADER_H}px 0 0 0`, zIndex: 30 }}
          className="animate-in fade-in-0 bg-black/40 duration-200 xl:hidden"
        />
      )}

      <div
        className={cn(
          "grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_0fr] transition-all duration-500",
          artifactOpen && "grid-cols-[3fr_2fr]",
        )}
      >
        <motion.div
          className={cn(
            "relative flex min-w-0 flex-1 flex-col overflow-hidden",
            !chatStarted && "grid-rows-[1fr]",
          )}
          layout={isLargeScreen}
          animate={{
            marginLeft: chatHistoryOpen ? (isLargeScreen ? 300 : 0) : 0,
            width: chatHistoryOpen
              ? isLargeScreen
                ? "calc(100% - 300px)"
                : "100%"
              : "100%",
          }}
          transition={
            isLargeScreen
              ? { type: "spring", stiffness: 300, damping: 30 }
              : { duration: 0 }
          }
        >
          <header
            data-testid="chat-header"
            style={{ height: HEADER_H }}
            className="relative z-10 flex shrink-0 items-center justify-between gap-3 px-3 xl:px-4"
          >
            <div className="flex min-w-0 items-center gap-1">
              <span
                data-testid="header-avatar"
                role="img"
                aria-label="Muse 头像"
                className="bg-ink text-app mr-1 flex size-8 shrink-0 items-center justify-center rounded-full text-[15px] leading-none font-semibold select-none xl:hidden"
              >
                M
              </span>
              <button
                type="button"
                data-testid="open-left"
                aria-label="打开左侧栏"
                title="打开左侧栏"
                aria-expanded={drawer === "left"}
                onClick={() => openDrawer("left")}
                className="text-ink-secondary hover:text-ink hover:bg-menu-hover flex size-9 shrink-0 items-center justify-center rounded-lg xl:hidden"
              >
                <PanelLeft className="size-[18px]" />
              </button>
              <button
                className="flex min-w-0 cursor-pointer items-center gap-2 rounded-lg px-2 py-1 text-[15px] font-medium hover:bg-menu-hover"
                onClick={() => hub.main && setThreadId(hub.main.thread_id)}
                title="回到主对话"
              >
                <span className="truncate">{convTitle}</span>
              </button>
            </div>
            <div className="flex shrink-0 items-center gap-1">
              <TooltipIconButton
                tooltip="新建空白侧聊"
                variant="ghost"
                className="text-ink-secondary hover:text-ink size-8 rounded-lg"
                onClick={() => void hub.createSide()}
              >
                <SquarePen className="size-[18px]" />
              </TooltipIconButton>
              <button
                type="button"
                data-testid="open-right"
                aria-label="打开右侧栏"
                title="打开右侧栏"
                aria-expanded={drawer === "right"}
                onClick={() => openDrawer("right")}
                className="text-ink-secondary hover:text-ink hover:bg-menu-hover flex size-9 shrink-0 items-center justify-center rounded-lg xl:hidden"
              >
                <PanelRight className="size-[18px]" />
              </button>
            </div>
          </header>

          <StickToBottom inert={!!drawer} className="relative flex-1 overflow-hidden" initial="instant">
            <ScrollMemory
              threadId={threadId}
              settled={!!threadId && stream.loadedThreadId === threadId}
              onRestoring={setRestoring}
            />
            <StickyToBottomContent
              className={cn(
                restoring && "opacity-0",
                "absolute inset-0 overflow-y-auto overscroll-contain px-4",
                !chatStarted && "flex flex-col items-stretch justify-center",
                chatStarted && "grid grid-cols-[minmax(0,1fr)] grid-rows-[1fr_auto]",
              )}
              contentClassName="chat-column pt-4 pb-10 mx-auto flex flex-col gap-6 w-full min-w-0 max-w-[45rem]"
              content={
                <>
                  {chatStarted && displayMessages.length === 0 && !isLoading && (
                    <div
                      data-testid="empty-hint"
                      className="text-ink-tertiary pt-[22vh] text-center text-[15px]"
                    >
                      {readOnly
                        ? "还没有内容，定时任务跑过后会写在这里"
                        : threadId && threadId !== hub.main?.thread_id
                        ? "这是一条空白侧聊，随便问点什么"
                        : "有什么可以帮你？"}
                    </div>
                  )}
                  {displayMessages
                    .filter((m) => !m.id?.startsWith(DO_NOT_RENDER_ID_PREFIX))
                    .map((message, index) =>
                      message.type === "human" ? (
                        <HumanMessage
                          key={message.id || `${message.type}-${index}`}
                          message={message}
                          isLoading={isLoading}
                          readOnly={readOnly}
                        />
                      ) : (
                        <AssistantMessage
                          key={message.id || `${message.type}-${index}`}
                          message={message}
                          isLoading={isLoading}
                          handleRegenerate={readOnly ? undefined : handleRegenerate}
                        />
                      ),
                    )}
                  {/* Special rendering case where there are no AI/tool messages, but there is an interrupt.
                    We need to render it outside of the messages list, since there are no messages to render */}
                  {hasNoAIOrToolMessages && !!stream.interrupt && (
                    <AssistantMessage
                      key="interrupt-msg"
                      message={undefined}
                      isLoading={isLoading}
                      handleRegenerate={handleRegenerate}
                    />
                  )}
                  {isLoading && !firstTokenReceived && (
                    <AssistantMessageLoading />
                  )}
                </>
              }
              footer={
                <div className="bg-app sticky bottom-0 mx-auto flex w-full min-w-0 flex-col items-center gap-6 pb-5">
                  {!chatStarted && (
                    <h1 className="text-[26px] font-semibold tracking-tight">
                      有什么可以帮你？
                    </h1>
                  )}

                  <ScrollToBottom className="animate-in fade-in-0 zoom-in-95 bg-menu text-ink-secondary hover:text-ink shadow-float absolute bottom-full left-1/2 mb-4 h-8 -translate-x-1/2 gap-1.5 rounded-full border-0 px-3 text-[13px] ring-[0.5px] ring-ink/10" />

                  {readOnly && (
                    <div
                      data-testid="routine-readonly"
                      className="text-ink-tertiary mx-auto w-full max-w-[47rem] px-4 py-2 text-center text-[13px]"
                    >
                      这条对话由系统定时写入，只能查看。想追问，请到主对话里说。
                    </div>
                  )}
                  <div
                    ref={dropRef}
                    className={cn(
                      "composer-shell bg-composer shadow-composer relative z-10 mx-auto w-full max-w-[47rem] rounded-[22px] p-2 ring-[0.5px] transition-shadow",
                      readOnly && "hidden", // 只藏不卸载：拖放上传的监听挂在这个元素上
                      dragOver
                        ? "ring-brand ring-2"
                        : "ring-ink/10 focus-within:ring-ink/20 hover:ring-ink/20",
                    )}
                  >
                    {slashMatches.length > 0 && (
                      <div
                        data-testid="slash-menu"
                        className="bg-menu shadow-float absolute right-0 bottom-full left-0 mb-2 max-h-80 overflow-y-auto rounded-xl p-1.5 ring-[0.5px] ring-ink/10"
                      >
                        {slashMatches.map((c, i) => (
                          <button
                            key={c.name}
                            type="button"
                            className={cn(
                              "flex w-full items-baseline gap-3 rounded-md px-2.5 py-1.5 text-left text-[14px]",
                              i === Math.min(slashIdx, slashMatches.length - 1)
                                ? "bg-menu-active"
                                : "hover:bg-menu-hover",
                            )}
                            onMouseDown={(e) => {
                              e.preventDefault();
                              setInput(`/${c.name} `);
                            }}
                          >
                            <span className="font-mono text-[13px] font-medium">
                              /{c.name}
                            </span>
                            <span className="text-ink-tertiary min-w-0 truncate text-[13px]">
                              {c.desc}
                              {c.argHint ? ` · 参数：${c.argHint}` : ""}
                            </span>
                          </button>
                        ))}
                        <div className="text-ink-tertiary border-t-[0.5px] border-edge mt-1 px-2.5 pt-1.5 pb-0.5 text-xs">
                          选一个技能，助手会真的去跑，再把结果告诉你
                        </div>
                      </div>
                    )}
                    {queued.length > 0 && (
                      <div
                        data-testid="queued-messages"
                        className="text-ink-secondary space-y-1 px-3 pt-1.5 pb-1 text-[13px]"
                      >
                        {queued.map((q) => {
                          return (
                            <div key={q.message.id} className="flex items-center gap-2">
                              <span className="bg-ink/[0.07] shrink-0 rounded-full px-2 py-0.5 text-[11px]">
                                排队中
                              </span>
                              <span className="min-w-0 flex-1 truncate">
                                {getContentString(q.message.content)}
                              </span>
                              <button
                                type="button"
                                aria-label="取消这条排队消息"
                                title="取消这条排队消息"
                                className="hover:text-ink shrink-0"
                                onClick={() => setOutbox((all) => all.filter((x) => x !== q))}
                              >
                                <XIcon className="size-3.5" />
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}
                    <form
                      onSubmit={handleSubmit}
                      className="flex flex-col"
                    >
                      <ContentBlocksPreview
                        blocks={contentBlocks}
                        onRemove={removeBlock}
                      />
                      <textarea
                        value={input}
                        onChange={(e) => {
                          setInput(e.target.value);
                          setSlashIdx(0);
                        }}
                        onPaste={handlePaste}
                        onKeyDown={(e) => {
                          if (
                            slashMatches.length > 0 &&
                            (e.key === "ArrowDown" || e.key === "ArrowUp")
                          ) {
                            e.preventDefault();
                            setSlashIdx(
                              (i) =>
                                (i +
                                  (e.key === "ArrowDown" ? 1 : -1) +
                                  slashMatches.length) %
                                slashMatches.length,
                            );
                            return;
                          }
                          if (
                            slashMatches.length > 0 &&
                            e.key === "Enter" &&
                            !e.shiftKey
                          ) {
                            e.preventDefault();
                            const c =
                              slashMatches[
                                Math.min(slashIdx, slashMatches.length - 1)
                              ];
                            if (c) setInput(`/${c.name} `);
                            return;
                          }
                          if (
                            e.key === "Enter" &&
                            !e.shiftKey &&
                            !e.metaKey &&
                            !e.nativeEvent.isComposing
                          ) {
                            e.preventDefault();
                            const el = e.target as HTMLElement | undefined;
                            const form = el?.closest("form");
                            form?.requestSubmit();
                          }
                        }}
                        placeholder="输入消息，或按 / 唤出技能…"
                        rows={1}
                        className="placeholder:text-ink-tertiary field-sizing-content max-h-52 min-h-[44px] w-full resize-none overflow-y-auto border-none bg-transparent px-3 pt-2.5 pb-1 text-[15px] leading-[22px] shadow-none ring-0 outline-none focus:ring-0 focus:outline-none"
                      />

                      <div className="flex items-center gap-1.5 pt-1">
                        <Label
                          htmlFor="file-input"
                          title="上传 PDF 或图片"
                          aria-label="上传 PDF 或图片"
                          className="bg-ink/[0.06] text-ink-tertiary hover:bg-ink/[0.09] hover:text-ink inset-ring-[0.5px] inset-ring-ink/[0.08] flex size-8 cursor-pointer items-center justify-center rounded-full transition-colors"
                        >
                          <Plus className="size-[18px]" />
                        </Label>
                        <input
                          id="file-input"
                          type="file"
                          onChange={handleFileUpload}
                          multiple
                          accept="image/jpeg,image/png,image/gif,image/webp,application/pdf"
                          className="hidden"
                        />
                        <div className="text-ink-tertiary ml-1 flex items-center gap-2">
                          <Switch
                            id="render-tool-calls"
                            aria-label="隐藏操作记录"
                            checked={hideToolCalls ?? false}
                            onCheckedChange={setHideToolCalls}
                          />
                          <Label
                            htmlFor="render-tool-calls"
                            className="text-ink-tertiary text-[13px] font-normal"
                          >
                            隐藏操作记录
                          </Label>
                        </div>
                        <button
                          type="button"
                          aria-label="语音模式"
                          title="语音模式"
                          onClick={() => setVoiceOpen(true)}
                          className="bg-ink/[0.06] text-ink-tertiary hover:bg-ink/[0.09] hover:text-ink inset-ring-[0.5px] inset-ring-ink/[0.08] ml-auto flex size-8 items-center justify-center rounded-full transition-colors"
                        >
                          <Mic className="size-[17px]" />
                        </button>
                        {stream.isLoading && (
                          <button
                            key="stop"
                            type="button"
                            aria-label="停止"
                            title="停止"
                            onClick={() => stream.stop()}
                            className="bg-ink text-app flex size-8 items-center justify-center rounded-full"
                          >
                            <Square className="size-3 fill-current" />
                          </button>
                        )}
                        {(!stream.isLoading ||
                          !!input.trim() ||
                          contentBlocks.length > 0) && (
                          <button
                            type="submit"
                            aria-label="发送"
                            title={isLoading ? "发送（排队）" : "发送"}
                            className="bg-ink text-app flex size-8 items-center justify-center rounded-full transition-opacity disabled:opacity-25"
                            disabled={
                              !input.trim() && contentBlocks.length === 0
                            }
                          >
                            <ArrowUp className="size-[18px]" />
                          </button>
                        )}
                      </div>
                    </form>
                  </div>
                </div>
              }
            />
          </StickToBottom>
        </motion.div>
        {voiceOpen && (
          <VoiceMode
            messages={stream.messages}
            isLoading={stream.isLoading}
            onSendText={sendTextMessage}
            onClose={() => setVoiceOpen(false)}
          />
        )}
        <div
          className={cn(
            "relative flex min-w-0 flex-col overflow-hidden",
            artifactOpen ? "border-l" : "pointer-events-none",
          )}
          aria-hidden={!artifactOpen}
          inert={!artifactOpen || !!drawer}
        >
          <div className="absolute inset-0 flex min-w-[30vw] flex-col">
            <div className="grid grid-cols-[1fr_auto] border-b p-4">
              <ArtifactTitle className="truncate overflow-hidden" />
              <button
                onClick={closeArtifact}
                className="cursor-pointer"
              >
                <XIcon className="size-5" />
              </button>
            </div>
            <ArtifactContent className="relative flex-grow" />
          </div>
        </div>
      </div>
      <TaskPanel open={drawer === "right"} onClose={closeDrawer} />
    </div>
  );
}
