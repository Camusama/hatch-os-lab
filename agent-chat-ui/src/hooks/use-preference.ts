import { useEffect, useState } from "react";

/** 读写一项浏览器偏好。首次渲染先给 initial，挂载后再换成存过的值（服务端没有 localStorage）。 */
export function usePreference(key: string, initial: string) {
  const [value, setValue] = useState(initial);
  useEffect(() => {
    const saved = localStorage.getItem(key);
    if (saved) setValue(saved);
  }, [key]);
  const save = (next: string) => {
    setValue(next);
    localStorage.setItem(key, next);
  };
  return [value, save] as const;
}
