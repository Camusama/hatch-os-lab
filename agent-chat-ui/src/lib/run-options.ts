/**
 * 每次让编排服务开跑都带的选项：收整份状态和命令边跑边说的话、子图也算、断线、刷新后能接上。
 * 发消息、重新回答、改旧消息、批审批卡都用它，漏一个那条路就看不到流式输出。
 */
export const RUN_OPTIONS = {
  streamMode: ["values" as const, "custom" as const],
  streamSubgraphs: true,
  streamResumable: true,
};
