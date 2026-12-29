/** 数组或对象：显示时要转成 JSON，不能直接当文字 */
export const isComplexValue = (value: unknown): boolean =>
  typeof value === "object" && value !== null;
