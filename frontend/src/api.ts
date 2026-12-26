import {useEffect, useState} from "react";

export const url = (path: string) => new URL(path, document.baseURI).href;
export async function request<T>(path: string, csrf?: string, body?: object, signal?: AbortSignal): Promise<T> {
  const headers: Record<string,string> = {"X-CSRFToken": csrf || ""};
  if (!(body instanceof FormData)) headers["Content-Type"] = "application/json";
  const response = await fetch(url(path), {
    credentials: "same-origin", signal,
    ...(body === undefined ? {} : {method:"POST", headers,
      body:body instanceof FormData ? body : JSON.stringify(body)})
  });
  const data = await response.json().catch(() => null);
  if (response.status === 401) window.dispatchEvent(new Event("fita:expired"));
  if (!response.ok || !data) throw new Error(data?.error || "Could not load data. Try again.");
  return data as T;
}

// A refresh cancels previous reads. Never display a stale response for a different URL.
export function useResource<T>(path: string, interval = 0) {
  const [state, set] = useState<{path:string; data?:T; error?:string}>({path});
  const [tick, bump] = useState(0);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    const signal = controller.signal;
    let timer = 0;
    let loading = false;
    async function read() {
      if (loading || signal.aborted) return;
      clearTimeout(timer);
      loading = true;
      try {
        const data = await request<T>(path, undefined, undefined, signal);
        if (!signal.aborted) set({path,data});
      } catch (e) {
        if (!signal.aborted) set(old => ({path, data:old.path===path?old.data:undefined, error:(e as Error).message}));
      } finally {
        loading = false;
        if (interval && !signal.aborted && !document.hidden) timer = window.setTimeout(read, interval);
      }
    }
    function visibility() {
      if (document.hidden) clearTimeout(timer);
      else void read();
    }
    if (interval) document.addEventListener("visibilitychange", visibility);
    void read();
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      controller.abort();
      clearTimeout(timer);
    };
  }, [path, interval, tick]);
  return {...(state.path===path?state:{}), refresh:() => bump(i=>i+1)};
}
