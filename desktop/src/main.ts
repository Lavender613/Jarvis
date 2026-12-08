import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

// 背景 Python（--background）與外殼送來的事件，格式見 jarvis/ui/display.py 與 src-tauri/src/lib.rs
interface JarvisEvent {
  type: string;
  ts?: string;
  at?: number;
  title?: string;
  body?: string;
  text?: string;
}

type Status = "starting" | "running" | "stopped" | "error";

const STATUS_TEXT: Record<Status, string> = {
  starting: "啟動中…",
  running: "執行中：提醒、早安簡報、盯網頁、行程提醒",
  stopped: "已停止",
  error: "發生錯誤",
};

// 這些事件只改狀態、不列進通知清單
const STATUS_ONLY = new Set(["ready", "stopped"]);
const SHOWN_LIMIT = 30;

function statusAfter(event: JarvisEvent, current: Status): Status {
  switch (event.type) {
    case "ready":
      return "running";
    case "stopped":
    case "exited":
      return "stopped";
    case "error":
      return current === "running" ? current : "error";
    default:
      return current;
  }
}

function timeOf(event: JarvisEvent): string {
  const date = event.ts ? new Date(event.ts) : event.at ? new Date(event.at * 1000) : null;
  if (!date || Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("zh-TW", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function render(event: JarvisEvent): HTMLLIElement {
  const item = document.createElement("li");
  item.className = `event ${event.type}`;
  const head = document.createElement("div");
  head.className = "head";
  const title = document.createElement("strong");
  title.textContent = event.title ?? labelOf(event.type);
  const time = document.createElement("time");
  time.textContent = timeOf(event);
  head.append(title, time);
  const body = document.createElement("p");
  // 用 textContent，通知內容（網頁變化等）不會被當成 HTML
  body.textContent = event.body ?? event.text ?? "";
  item.append(head, body);
  return item;
}

function labelOf(type: string): string {
  return (
    { warning: "注意", error: "錯誤", exited: "已結束", stderr: "程式訊息", output: "程式輸出" }[
      type
    ] ?? type
  );
}

window.addEventListener("DOMContentLoaded", async () => {
  const list = document.querySelector<HTMLOListElement>("#events")!;
  const empty = document.querySelector<HTMLElement>("#empty")!;
  const dot = document.querySelector<HTMLElement>("#status-dot")!;
  const statusText = document.querySelector<HTMLElement>("#status-text")!;
  const restart = document.querySelector<HTMLButtonElement>("#restart")!;
  let status: Status = "starting";

  const setStatus = (next: Status) => {
    status = next;
    dot.dataset.status = next;
    statusText.textContent = STATUS_TEXT[next];
    restart.hidden = next === "running" || next === "starting";
  };

  const add = (event: JarvisEvent) => {
    setStatus(statusAfter(event, status));
    if (STATUS_ONLY.has(event.type)) return;
    list.prepend(render(event));
    while (list.children.length > SHOWN_LIMIT) list.lastElementChild?.remove();
    empty.hidden = list.children.length > 0;
  };

  restart.addEventListener("click", async () => {
    setStatus("starting");
    try {
      await invoke("restart_backend");
    } catch (err) {
      add({ type: "error", text: `重新啟動失敗：${err}` });
    }
  });

  // 先訂閱再補歷史，避免兩者之間的事件漏掉；重複的部分只會多顯示一次，不影響狀態
  await listen<JarvisEvent>("jarvis-event", (message) => add(message.payload));
  const history = await invoke<JarvisEvent[]>("recent_events");
  history.forEach(add);
  setStatus(status);
});
