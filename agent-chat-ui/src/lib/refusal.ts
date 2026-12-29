export type Refusal = { code: string; message: string };

/** SDK 的报错是「HTTP 409: {json}」。后台写明了原因的，取出代号和给人看的话；别的返回 null。 */
export function refusalOf(errorMessage: string): Refusal | null {
  const body = errorMessage.match(/^HTTP \d+: (\{[\s\S]*\})$/)?.[1];
  if (!body) return null;
  try {
    const { error, message } = JSON.parse(body);
    return typeof error === "string" && typeof message === "string"
      ? { code: error, message }
      : null;
  } catch {
    return null;
  }
}
