import type { RunEvent } from "./types";

/** fetch流代替EventSource，以便使用HttpOnly Cookie之外的Last-Event-ID并统一处理401。 */
export async function consumeRunEvents(
  runId: string,
  onEvent: (event: RunEvent) => void,
  signal: AbortSignal,
  initialSeq = 0,
): Promise<void> {
  let lastSeq = initialSeq;
  let lastEventId = "";
  let retry = 500;
  let terminal = false;
  while (!signal.aborted) {
    try {
      const response = await fetch(
        `/api/v1/runs/${runId}/events?cursor=${lastSeq}`,
        {
          credentials: "include",
          signal,
          headers: lastEventId ? { "Last-Event-ID": lastEventId } : {},
        },
      );
      if (!response.ok || !response.body)
        throw new Error(
          response.status === 401 ? "AUTH_EXPIRED" : "SSE_FAILED",
        );
      const reader = response.body
        .pipeThrough(new TextDecoderStream())
        .getReader();
      let buffer = "";
      while (!signal.aborted) {
        const { value, done } = await reader.read();
        if (done) {
          // 非终态连接被代理或网络静默关闭时也必须重连，不能把半成品当作完成。
          throw new Error("SSE_DISCONNECTED");
        }
        buffer += value;
        const frames = buffer.split("\n\n");
        buffer = frames.pop() ?? "";
        for (const frame of frames) {
          const lines = frame.split("\n");
          const data = lines
            .find((line) => line.startsWith("data: "))
            ?.slice(6);
          if (!data) continue;
          const event = JSON.parse(data) as RunEvent;
          if (event.seq < lastSeq) continue;
          lastEventId =
            lines.find((line) => line.startsWith("id: "))?.slice(4) ?? event.id;
          lastSeq = Math.max(lastSeq, event.seq);
          onEvent(event); // 未知事件也交给Reducer安全忽略，为tool.*预留扩展。
          if (
            ["run.completed", "run.cancelled", "run.failed"].includes(
              event.type,
            )
          ) {
            terminal = true;
          }
        }
        if (terminal) return;
      }
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof Error && error.message === "AUTH_EXPIRED")
        throw error;
      await new Promise((resolve) => setTimeout(resolve, retry));
      retry = Math.min(30_000, retry * 2);
    }
  }
}
