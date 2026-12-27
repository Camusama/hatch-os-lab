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
import { LangGraphLogoSVG } from "../icons/langgraph";
import { TooltipIconButton } from "./tooltip-icon-button";
import {
  ArrowDown,
  LoaderCircle,
  PanelRightOpen,
  PanelRightClose,
  SquarePen,
  XIcon,
  Plus,
  Mic,
} from "lucide-react";
import { useQueryState, parseAsBoolean } from "nuqs";
import { StickToBottom, useStickToBottomContext } from "use-stick-to-bottom";
import { ConversationRail } from "./conversation-rail";
import { TaskPanel } from "./task-panel";
import { useHub } from "@/providers/Hub";
import { toast } from "sonner";
import { getScroll, saveScroll, restoreTop, isAtBottomEl } from "@/lib/scroll-memory";
import { useMediaQuery } from "@/hooks/useMediaQuery";
import { Label } from "../ui/label";
import { Switch } from "../ui/switch";
import { GitHubSVG } from "../icons/github";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "../ui/tooltip";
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
    const t = setTimeout(() => {
      if (cancelled || !el) return finish();
      const saved = getScroll(`chat:${threadId}`);
      if (saved && !saved.atBottom) {
        stopScroll();
        restoreTop(el, saved.top, finish);
      } else {
        void scrollToBottom({ animation: "instant", ignoreEscapes: true });
        setTimeout(finish, 30);
      }
    }, 120);
    return () => {
      cancelled = true;
      clearTimeout(t);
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
      <span>Scroll to bottom</span>
    </Button>
  );
}

function OpenGitHubRepo() {
  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <a
            href="https://github.com/langchain-ai/agent-chat-ui"
            target="_blank"
            className="flex items-center justify-center"
          >
            <GitHubSVG
              width="24"
              height="24"
            />
          </a>
        </TooltipTrigger>
        <TooltipContent side="left">
          <p>Open GitHub repo</p>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

function ConnectedHost({ apiUrl }: { apiUrl: string }) {
  let host: string;
  try {
    host = new URL(apiUrl).host;
  } catch {
    host = apiUrl;
  }

  return (
    <TooltipProvider>
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="text-muted-foreground hidden max-w-40 truncate text-xs sm:inline">
            {host}
          </span>
        </TooltipTrigger>
        <TooltipContent side="bottom">
          <p>Connected to {apiUrl}</p>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
}

export function Thread() {
  const hub = useHub();
  const [artifactContext, setArtifactContext] = useArtifactContext();
  const [artifactOpen, closeArtifact] = useArtifactOpen();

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

  // ---- 子对话回报：后端在子对话结束时把结果写进本对话的状态，
  // ---- 这里看到本对话派出的任务进入终态，就重载线程让回报卡出现在时间线里。
  const finishedKey = hub.tasks
    .filter(
      (t) =>
        t.kind === "subconversation" &&
        t.conversation_id === threadId &&
        (t.status === "done" || t.status === "failed"),
    )
    .map((t) => t.id)
    .sort()
    .join(",");
  const seenFinished = useRef<{ tid: string | null; key: string | null }>({
    tid: null,
    key: null,
  });
  useEffect(() => {
    const prev = seenFinished.current;
    seenFinished.current = { tid: threadId, key: finishedKey };
    // 切换对话时只记录基线，不重载
    if (prev.key === null || prev.tid !== threadId || prev.key === finishedKey)
      return;
    const back = threadId;
    if (!back) return;
    const reload = () => {
      setThreadId(null);
      setTimeout(() => setThreadId(back), 80);
    };
    const t1 = setTimeout(reload, 1500);
    return () => clearTimeout(t1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [finishedKey, threadId]);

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

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if ((input.trim().length === 0 && contentBlocks.length === 0) || isLoading)
      return;
    if (hub.pendingSideId) return; // 新侧聊还在对齐真实 id，避免发出去落到幽灵线程
    if (input.trim().startsWith("/") && !parseSlash(input.trim())) {
      toast.error("未知技能命令", {
        description:
          "可用：" + SLASH_COMMANDS.map((c) => "/" + c.name).join("  "),
      });
      return;
    }
    setFirstTokenReceived(false);

    const newHumanMessage: Message = {
      id: uuidv4(),
      type: "human",
      content: [
        ...(input.trim().length > 0 ? [{ type: "text", text: input }] : []),
        ...contentBlocks,
      ] as Message["content"],
    };

    const toolMessages = ensureToolCallsHaveResponses(stream.messages);

    const context =
      Object.keys(artifactContext).length > 0 ? artifactContext : undefined;

    stream.submit(
      { messages: [...toolMessages, newHumanMessage], context },
      {
        streamMode: ["values"],
        streamSubgraphs: true,
        streamResumable: true,
        optimisticValues: (prev) => ({
          ...prev,
          context,
          messages: [
            ...(prev.messages ?? []),
            ...toolMessages,
            newHumanMessage,
          ],
        }),
      },
    );

    setInput("");
    setContentBlocks([]);
  };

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
  const hasNoAIOrToolMessages = !messages.find(
    (m) => m.type === "ai" || m.type === "tool",
  );

  return (
    <div className="flex h-screen w-full overflow-hidden">
      <ConversationRail />

      <div
        className={cn(
          "grid min-w-0 flex-1 grid-cols-[1fr_0fr] transition-all duration-500",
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
          {!chatStarted && (
            <div className="absolute top-0 left-0 z-10 flex w-full items-center justify-between gap-3 p-2 pl-4">
              <div>
                {false && (
                  <Button
                    className="hover:bg-accent"
                    variant="ghost"
                    onClick={() => setChatHistoryOpen((p) => !p)}
                  >
                    {chatHistoryOpen ? (
                      <PanelRightOpen className="size-5" />
                    ) : (
                      <PanelRightClose className="size-5" />
                    )}
                  </Button>
                )}
              </div>
              <div className="absolute top-2 right-4 flex items-center">
                <OpenGitHubRepo />
              </div>
            </div>
          )}
          {chatStarted && (
            <div className="relative z-10 flex items-center justify-between gap-3 p-2">
              <div className="relative flex items-center justify-start gap-2">
                <div className="absolute left-0 z-10">
                  {false && (
                    <Button
                      className="hover:bg-accent"
                      variant="ghost"
                      onClick={() => setChatHistoryOpen((p) => !p)}
                    >
                      {chatHistoryOpen ? (
                        <PanelRightOpen className="size-5" />
                      ) : (
                        <PanelRightClose className="size-5" />
                      )}
                    </Button>
                  )}
                </div>
                <motion.button
                  className="flex cursor-pointer items-center gap-2"
                  onClick={() => hub.main && setThreadId(hub.main.thread_id)}
                  animate={{
                    marginLeft: !chatHistoryOpen ? 48 : 0,
                  }}
                  transition={{
                    type: "spring",
                    stiffness: 300,
                    damping: 30,
                  }}
                >
                  <LangGraphLogoSVG
                    className="dark:invert"
                    width={32}
                    height={32}
                  />
                  <span className="text-xl font-semibold tracking-tight">
                    Muse · 复刻版
                  </span>
                </motion.button>
                <ConnectedHost apiUrl={stream.apiUrl} />
              </div>

              <div className="flex items-center gap-4">
                <div className="flex items-center">
                  <OpenGitHubRepo />
                </div>
                <TooltipIconButton
                  size="lg"
                  className="p-4"
                  tooltip="新建空白侧聊"
                  variant="ghost"
                  onClick={() => void hub.createSide()}
                >
                  <SquarePen className="size-5" />
                </TooltipIconButton>
              </div>

              <div className="from-background to-background/0 absolute inset-x-0 top-full h-5 bg-gradient-to-b" />
            </div>
          )}

          <StickToBottom className="relative flex-1 overflow-hidden" initial="instant">
            <ScrollMemory
              threadId={threadId}
              settled={!!threadId && stream.loadedThreadId === threadId}
              onRestoring={setRestoring}
            />
            <StickyToBottomContent
              className={cn(
                restoring && "opacity-0",
                "absolute inset-0 overflow-y-scroll overscroll-contain px-4 [&::-webkit-scrollbar]:w-1.5 [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-muted [&::-webkit-scrollbar-track]:bg-transparent",
                !chatStarted && "mt-[25vh] flex flex-col items-stretch",
                chatStarted && "grid grid-rows-[1fr_auto]",
              )}
              contentClassName="pt-8 pb-16 max-w-3xl mx-auto flex flex-col gap-4 w-full"
              content={
                <>
                  {displayMessages
                    .filter((m) => !m.id?.startsWith(DO_NOT_RENDER_ID_PREFIX))
                    .map((message, index) =>
                      message.type === "human" ? (
                        <HumanMessage
                          key={message.id || `${message.type}-${index}`}
                          message={message}
                          isLoading={isLoading}
                        />
                      ) : (
                        <AssistantMessage
                          key={message.id || `${message.type}-${index}`}
                          message={message}
                          isLoading={isLoading}
                          handleRegenerate={handleRegenerate}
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
                <div className="sticky bottom-0 flex flex-col items-center gap-8 bg-background">
                  {!chatStarted && (
                    <div className="flex items-center gap-3">
                      <LangGraphLogoSVG className="h-8 flex-shrink-0 dark:invert" />
                      <h1 className="text-2xl font-semibold tracking-tight">
                        Muse · 复刻版
                      </h1>
                    </div>
                  )}

                  <ScrollToBottom className="animate-in fade-in-0 zoom-in-95 absolute bottom-full left-1/2 mb-4 -translate-x-1/2" />

                  <div
                    ref={dropRef}
                    className={cn(
                      "bg-muted relative z-10 mx-auto mb-8 w-full max-w-3xl rounded-2xl shadow-xs transition-all",
                      dragOver
                        ? "border-primary border-2 border-dotted"
                        : "border border-solid",
                    )}
                  >
                    {slashMatches.length > 0 && (
                      <div className="bg-popover mb-2 max-h-96 overflow-y-auto rounded-2xl border shadow-lg">
                        {slashMatches.map((c, i) => (
                          <button
                            key={c.name}
                            type="button"
                            className={`block w-full px-4 py-2.5 text-left ${
                              i === Math.min(slashIdx, slashMatches.length - 1)
                                ? "bg-muted"
                                : ""
                            }`}
                            onMouseDown={(e) => {
                              e.preventDefault();
                              setInput(`/${c.name} `);
                            }}
                          >
                            <span className="font-mono font-medium">
                              /{c.name}
                            </span>
                            <span className="text-muted-foreground ml-3 text-sm">
                              {c.desc}
                              {c.argHint ? ` · 参数：${c.argHint}` : ""}
                            </span>
                          </button>
                        ))}
                        <div className="text-muted-foreground border-t px-4 py-1.5 text-xs">
                          斜杠技能在沙箱里真执行，结果写回本线程（不经大模型）
                        </div>
                      </div>
                    )}
                    <form
                      onSubmit={handleSubmit}
                      className="mx-auto grid max-w-3xl grid-rows-[1fr_auto] gap-2"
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
                        placeholder="输入消息，或按 / 唤出沙箱技能…"
                        className="field-sizing-content resize-none border-none bg-transparent p-3.5 pb-0 shadow-none ring-0 outline-none focus:ring-0 focus:outline-none"
                      />

                      <div className="flex items-center gap-6 p-2 pt-4">
                        <div>
                          <div className="flex items-center space-x-2">
                            <Switch
                              id="render-tool-calls"
                              checked={hideToolCalls ?? false}
                              onCheckedChange={setHideToolCalls}
                            />
                            <Label
                              htmlFor="render-tool-calls"
                              className="text-sm text-muted-foreground"
                            >
                              Hide Tool Calls
                            </Label>
                          </div>
                        </div>
                        <Label
                          htmlFor="file-input"
                          className="flex cursor-pointer items-center gap-2"
                        >
                          <Plus className="size-5 text-muted-foreground" />
                          <span className="text-sm text-muted-foreground">
                            Upload PDF or Image
                          </span>
                        </Label>
                        <input
                          id="file-input"
                          type="file"
                          onChange={handleFileUpload}
                          multiple
                          accept="image/jpeg,image/png,image/gif,image/webp,application/pdf"
                          className="hidden"
                        />
                        <Button
                          type="button"
                          variant="ghost"
                          className="ml-auto"
                          onClick={() => setVoiceOpen(true)}
                        >
                          <Mic className="h-4 w-4" />
                          语音模式
                        </Button>
                        {stream.isLoading ? (
                          <Button
                            key="stop"
                            onClick={() => stream.stop()}
                          >
                            <LoaderCircle className="h-4 w-4 animate-spin" />
                            Cancel
                          </Button>
                        ) : (
                          <Button
                            type="submit"
                            className="shadow-md transition-all"
                            disabled={
                              isLoading ||
                              (!input.trim() && contentBlocks.length === 0)
                            }
                          >
                            Send
                          </Button>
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
        <div className="relative flex flex-col border-l">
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
      <TaskPanel />
    </div>
  );
}
