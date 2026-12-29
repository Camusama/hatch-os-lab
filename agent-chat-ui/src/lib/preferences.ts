/** 只存在这个浏览器里的偏好。键名改了旧值就读不到，也要同步改 app/layout.tsx 里的首屏脚本。 */
export const PREFERENCE = {
  language: "replica-lang",
  appearance: "replica-appearance",
  assistantName: "replica-assistant-name",
} as const;

export const DEFAULT_ASSISTANT_NAME = "主助手";
/** 改名后广播，设置面板的标题跟着换 */
export const ASSISTANT_NAME_CHANGED = "replica-name-changed";

export const applyAppearance = (appearance: string | null) =>
  document.documentElement.classList.toggle("dark", appearance === "dark");

/** 浏览器语音识别、朗读用的语言代码 */
export const speechLanguage = () =>
  localStorage.getItem(PREFERENCE.language) === "English" ? "en-US" : "zh-CN";
