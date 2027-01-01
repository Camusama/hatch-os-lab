import React, {
  createContext,
  useContext,
  ReactNode,
  useState,
  useEffect,
  useMemo,
} from "react";
import { useStream } from "@langchain/langgraph-sdk/react";
import { type Message } from "@langchain/langgraph-sdk";
import {
  uiMessageReducer,
  isUIMessage,
  isRemoveUIMessage,
  type UIMessage,
  type RemoveUIMessage,
} from "@langchain/langgraph-sdk/react-ui";
import { useQueryState } from "nuqs";
import { getApiKey, setApiKey as storeApiKey } from "@/lib/api-key";
import { resolveApiUrl } from "@/lib/resolve-api-url";
import { ensureConversation } from "@/lib/api/hub";
import { hear, isCommandOutput, type CommandOutput } from "@/lib/live-output";
import { canRejoin, forgetRun, runningRun } from "@/lib/running-run";
import { ConnectForm } from "@/components/connect-form";
import { toast } from "sonner";
import { useShownMessages } from "./use-shown-messages";
import { useStopReply } from "./use-stop-reply";

type StateType = { messages: Message[]; ui?: UIMessage[] };

const useTypedStream = useStream<
  StateType,
  {
    UpdateType: {
      messages?: Message[] | Message | string;
      ui?: (UIMessage | RemoveUIMessage)[] | UIMessage | RemoveUIMessage;
      context?: Record<string, unknown>;
    };
    CustomEventType: UIMessage | RemoveUIMessage | CommandOutput;
  }
>;

type StreamContextType = Omit<ReturnType<typeof useTypedStream>, "stop"> & {
  /** 停下正在跑的这一轮：后台确认了才算，见 use-stop-reply.ts */
  stop: () => Promise<void>;
  /** 点了停止、后台还没确认 */
  stopping: boolean;
  /** 页面上的是不是这条对话的最新位置 */
  isUpToDate: () => Promise<boolean>;
  apiUrl: string;
  /** 当前已装载完成的对话 id（切换中/加载中为 null），能不能直接发消息看它 */
  loadedThreadId: string | null;
  /** 页面上摆着谁的内容。重读同一条对话时旧内容留着，所以它不跟着 loadedThreadId 变空 */
  shownThreadId: string | null;
  /** 重读当前对话 */
  reread: () => void;
};
const StreamContext = createContext<StreamContextType | undefined>(undefined);

async function checkGraphStatus(
  apiUrl: string,
  apiKey: string | null,
  authScheme?: string,
): Promise<boolean> {
  try {
    const headers = new Headers();
    if (apiKey) headers.set("X-Api-Key", apiKey);
    if (authScheme) headers.set("X-Auth-Scheme", authScheme);

    const res = await fetch(`${apiUrl}/info`, {
      headers,
    });

    return res.ok;
  } catch (e) {
    console.error(e);
    return false;
  }
}

/** 打开页面时探一次后台，连不上就提示 */
function useBackendCheck(
  apiUrl: string,
  apiKey: string | null,
  authScheme?: string,
) {
  useEffect(() => {
    checkGraphStatus(apiUrl, apiKey, authScheme).then((ok) => {
      if (!ok) {
        toast.error("连不上助手后台", {
          description: () => (
            <p>
              请确认后台服务在运行，地址是 <code>{apiUrl}</code>
              。如果连的是别处的服务，再检查一下密钥填得对不对。
            </p>
          ),
          duration: 10000,
          richColors: true,
          closeButton: true,
        });
      }
    });
  }, [apiKey, apiUrl, authScheme]);
}

/**
 * 打开对话前先让后端确保编排服务里有这条线程：线程登记会因副本重启、清库丢失，
 * 直接拉会得到 404。登记好之前返回 null；对话已被删时一直是 null，由 HubProvider 带回主对话。
 */
function useRegisteredThread(threadId: string | null) {
  const [registered, setRegistered] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    if (!threadId) {
      setRegistered(null);
      return;
    }
    let off = false;
    void ensureConversation(threadId).then(({ exists, activeRuns }) => {
      if (off) return;
      // 记着的那一轮已经结束了就别接：SDK 会从头重放一遍，把之后的新内容盖住
      const remembered = runningRun(threadId);
      if (remembered && activeRuns && !activeRuns.includes(remembered))
        forgetRun(threadId, remembered);
      setRegistered(exists ? threadId : null);
    });
    return () => {
      off = true;
    };
  }, [threadId, round]);
  /** 先离开再回来，SDK 才会重新拉这条线程 */
  const reread = () => {
    setRegistered(null);
    setRound((n) => n + 1);
  };
  return [registered, reread] as const;
}

/**
 * 真的在等人的那张卡。线程停在半路（别的页面正在跑、刚被停下）时，SDK 也会给一个
 * {when: "breakpoint"}；后端从不设断点，这种不是卡。
 */
const realCard = <T,>(interrupt: T): T | undefined =>
  (interrupt as { when?: string } | undefined)?.when === "breakpoint"
    ? undefined
    : interrupt;

const StreamSession = ({
  children,
  apiKey,
  apiUrl,
  assistantId,
  authScheme,
}: {
  children: ReactNode;
  apiKey: string | null;
  apiUrl: string;
  assistantId: string;
  authScheme?: string;
}) => {
  const [threadId, setThreadId] = useQueryState("threadId");
  const [registeredThreadId, reread] = useRegisteredThread(threadId);
  const streamValue = useTypedStream({
    apiUrl,
    apiKey: apiKey ?? undefined,
    assistantId,
    ...(authScheme && {
      defaultHeaders: {
        "X-Auth-Scheme": authScheme,
      },
    }),
    threadId: registeredThreadId,
    fetchStateHistory: true,
    // 刷新或切回来时接上还在跑的那一轮；编号存在本标签页，换浏览器接不上
    reconnectOnMount: true,
    onError: (error, run) => {
      if (run && !canRejoin(error)) forgetRun(run.thread_id, run.run_id);
    },
    onCustomEvent: (event, options) => {
      if (isCommandOutput(event)) hear(event);
      else if (isUIMessage(event) || isRemoveUIMessage(event)) {
        options.mutate((prev) => {
          const ui = uiMessageReducer(prev.ui ?? [], event);
          return { ...prev, ui };
        });
      }
    },
    onThreadId: (id) => {
      setThreadId(id);
    },
  });

  const { stop, stopping } = useStopReply(threadId, streamValue.stop);
  const isUpToDate = async () => {
    if (!registeredThreadId) return false;
    const [head] = await streamValue.client.threads.getHistory(
      registeredThreadId,
      { limit: 1 },
    );
    const id = head?.checkpoint.checkpoint_id;
    return streamValue.history.some((s) => s.checkpoint?.checkpoint_id === id);
  };

  useBackendCheck(apiUrl, apiKey, authScheme);

  const shown = useShownMessages(threadId, registeredThreadId, streamValue);

  return (
    <StreamContext.Provider
      value={{
        ...streamValue,
        ...shown,
        interrupt: realCard(streamValue.interrupt),
        stop,
        stopping,
        isUpToDate,
        apiUrl,
        reread,
      }}
    >
      {children}
    </StreamContext.Provider>
  );
};

const AGENT_BUILDER_AUTH_SCHEME = "langsmith-api-key";

export const StreamProvider: React.FC<{ children: ReactNode }> = ({
  children,
}) => {
  const envApiUrl: string | undefined = process.env.NEXT_PUBLIC_API_URL;
  const envAssistantId: string | undefined =
    process.env.NEXT_PUBLIC_ASSISTANT_ID;
  const envAuthScheme: string | undefined = process.env.NEXT_PUBLIC_AUTH_SCHEME;

  // 网址参数优先于环境变量；只有接口地址相反，见 resolveApiUrl
  const [apiUrl, setApiUrl] = useQueryState("apiUrl", {
    defaultValue: envApiUrl || "",
  });
  const [assistantId, setAssistantId] = useQueryState("assistantId", {
    defaultValue: envAssistantId || "",
  });
  const [authScheme, setAuthScheme] = useQueryState("authScheme", {
    defaultValue: envAuthScheme || "",
  });
  const finalApiUrl = resolveApiUrl(apiUrl, envApiUrl);
  const finalAssistantId = assistantId || envAssistantId;
  const finalAuthScheme = authScheme || envAuthScheme || "";

  const apiKey = useMemo(() => getApiKey(finalApiUrl) || "", [finalApiUrl]);

  // 两样缺一样就先让用户填
  if (!finalApiUrl || !finalAssistantId) {
    return (
      <ConnectForm
        apiUrl={apiUrl}
        assistantId={assistantId}
        apiKey={apiKey}
        agentBuilder={
          (finalAuthScheme || "").toLowerCase() === AGENT_BUILDER_AUTH_SCHEME
        }
        onSubmit={(v) => {
          setApiUrl(v.apiUrl);
          storeApiKey(v.apiUrl, v.apiKey);
          setAssistantId(v.assistantId);
          setAuthScheme(v.agentBuilder ? AGENT_BUILDER_AUTH_SCHEME : "");
        }}
      />
    );
  }

  return (
    <StreamSession
      apiKey={apiKey}
      apiUrl={finalApiUrl}
      assistantId={finalAssistantId}
      authScheme={finalAuthScheme || undefined}
    >
      {children}
    </StreamSession>
  );
};

export const useStreamContext = (): StreamContextType => {
  const context = useContext(StreamContext);
  if (context === undefined) {
    throw new Error("useStreamContext must be used within a StreamProvider");
  }
  return context;
};
