/** 等宽的代码 / 原文框。高度上限各处不同，由调用方给。 */
export const codeBox = (maxHeight: string) =>
  `bg-code-bg text-ink ${maxHeight} overflow-auto rounded-lg px-3 py-2 font-mono text-[12px] leading-[18px] whitespace-pre-wrap break-words`;
