import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";

// 背景 Python（--background）與外殼送來的事件，格式見 jarvis/__main__.py、jarvis/ui/display.py、
// src-tauri/src/lib.rs 與決定紀錄 025、026
interface QuestionOption {
  label: string;
  description: string;
}

interface Question {
  header: string;
  question: string;
  multiSelect: boolean;
  options: QuestionOption[];
}

interface JarvisEvent {
  type: string;
  ts?: string;
  at?: number;
  title?: string;
  body?: string;
  text?: string;
  // 對話
  name?: string;
  detail?: string;
  is_error?: boolean;
  error?: string | null;
  timing?: string;
  reason?: string;
  // 權限詢問
  id?: string;
  form?: "permission" | "question";
  description?: string;
  questions?: Question[];
}

type Status = "starting" | "running" | "stopped" | "error";
type ChatState = "starting" | "ready" | "busy" | "down";

const STATUS_TEXT: Record<Status, string> = {
  starting: "啟動中…",
  running: "執行中：提醒、早安簡報、盯網頁、行程提醒",
  stopped: "已停止",
  error: "發生錯誤",
};

const PLACEHOLDER: Record<ChatState, string> = {
  starting: "Claude Code 啟動中…",
  ready: "跟 JARVIS 說話（Enter 送出，Shift+Enter 換行）",
  busy: "JARVIS 回答中…",
  down: "JARVIS 背景程式沒有在執行",
};

// 這些事件只改狀態、不列進通知清單
const STATUS_ONLY = new Set(["ready", "stopped"]);
// 這些事件屬於對話分頁
const CHAT_EVENTS = new Set([
  "chat_ready",
  "chat_error",
  "text",
  "tool",
  "turn_done",
  "reset",
  "permission_request",
]);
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

function labelOf(type: string): string {
  return (
    { warning: "注意", error: "錯誤", exited: "已結束", stderr: "程式訊息", output: "程式輸出" }[
      type
    ] ?? type
  );
}

// 一律用 textContent，通知與回答內容（網頁、郵件等）不會被當成 HTML
function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className = "",
  text = "",
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function renderNotice(event: JarvisEvent): HTMLLIElement {
  const item = el("li", `event ${event.type}`);
  const head = el("div", "head");
  head.append(el("strong", "", event.title ?? labelOf(event.type)), el("time", "", timeOf(event)));
  item.append(head, el("p", "", event.body ?? event.text ?? ""));
  return item;
}

async function send(message: Record<string, unknown>): Promise<void> {
  await invoke("send_to_backend", { message });
}

window.addEventListener("DOMContentLoaded", async () => {
  const $ = <T extends HTMLElement>(selector: string) => document.querySelector<T>(selector)!;
  const list = $<HTMLOListElement>("#events");
  const empty = $("#empty");
  const dot = $("#status-dot");
  const statusText = $("#status-text");
  const restart = $<HTMLButtonElement>("#restart");
  const unread = $("#unread");
  const messages = $<HTMLOListElement>("#messages");
  const composer = $<HTMLFormElement>("#composer");
  const input = $<HTMLTextAreaElement>("#input");
  const sendButton = $<HTMLButtonElement>("#send");
  const tabs = document.querySelectorAll<HTMLButtonElement>(".tabs button");

  let status: Status = "starting";
  let chat: ChatState = "starting";
  let unreadCount = 0;
  // 目前這輪回答的文字框，收到第一段文字時才建立
  let answer: HTMLElement | null = null;

  const showTab = (name: string) => {
    tabs.forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === name));
    $("#tab-chat").hidden = name !== "chat";
    $("#tab-notices").hidden = name !== "notices";
    if (name === "notices") {
      unreadCount = 0;
      unread.hidden = true;
    }
  };
  tabs.forEach((tab) => tab.addEventListener("click", () => showTab(tab.dataset.tab!)));

  const setStatus = (next: Status) => {
    status = next;
    dot.dataset.status = next;
    statusText.textContent = STATUS_TEXT[next];
    restart.hidden = next === "running" || next === "starting";
  };

  const setChat = (next: ChatState) => {
    chat = next;
    const open = next === "ready";
    input.disabled = !open;
    sendButton.disabled = !open;
    input.placeholder = PLACEHOLDER[next];
    if (open) input.focus();
  };

  const scrollDown = () => messages.lastElementChild?.scrollIntoView({ block: "end" });

  const addMessage = (node: HTMLLIElement) => {
    messages.append(node);
    scrollDown();
  };

  const system = (text: string, kind = "") => addMessage(el("li", `msg system ${kind}`, text));

  // 背景程式結束後，還沒回覆的卡片已經沒用了
  const expireCards = () => {
    messages.querySelectorAll<HTMLElement>(".card.waiting").forEach((card) => {
      card.classList.remove("waiting");
      card.querySelector(".actions")?.replaceWith(el("p", "result", "已失效（背景程式已結束）"));
    });
  };

  const reply = async (
    card: HTMLElement,
    id: string,
    allow: boolean,
    result: string,
    answers?: Record<string, string>,
  ) => {
    card.querySelectorAll<HTMLButtonElement | HTMLInputElement>("button, input").forEach((b) => {
      b.disabled = true;
    });
    try {
      await send({ type: "permission", id, allow, ...(answers ? { answers } : {}) });
      card.classList.remove("waiting");
      card.querySelector(".actions")?.replaceWith(el("p", "result", result));
    } catch (err) {
      card.querySelectorAll<HTMLButtonElement | HTMLInputElement>("button, input").forEach((b) => {
        b.disabled = false;
      });
      system(`回覆失敗：${err}`, "error");
    }
  };

  const permissionCard = (event: JarvisEvent): HTMLLIElement => {
    const card = el("li", "msg card waiting");
    card.append(el("strong", "", `需要確認：${event.title ?? ""}`));
    if (event.description) card.append(el("p", "", event.description));
    if (event.detail) card.append(el("pre", "", event.detail));
    const actions = el("div", "actions");
    const allow = el("button", "primary", "允許");
    const deny = el("button", "", "拒絕");
    allow.type = deny.type = "button";
    allow.addEventListener("click", () => reply(card, event.id!, true, "已允許"));
    deny.addEventListener("click", () => reply(card, event.id!, false, "已拒絕"));
    actions.append(allow, deny);
    card.append(actions);
    return card;
  };

  const questionCard = (event: JarvisEvent): HTMLLIElement => {
    const card = el("li", "msg card waiting");
    const readers: (() => [string, string])[] = [];
    for (const q of event.questions ?? []) {
      const block = el("div", "question");
      block.append(el("strong", "", q.header ? `${q.header}：${q.question}` : q.question));
      const chosen = new Set<string>();
      const options = el("div", "options");
      for (const option of q.options) {
        const button = el("button", "option", option.label);
        button.type = "button";
        if (option.description) button.title = option.description;
        button.addEventListener("click", () => {
          if (!q.multiSelect) {
            chosen.clear();
            options.querySelectorAll(".option").forEach((b) => b.classList.remove("chosen"));
          }
          if (chosen.has(option.label)) {
            chosen.delete(option.label);
            button.classList.remove("chosen");
          } else {
            chosen.add(option.label);
            button.classList.add("chosen");
          }
        });
        options.append(button);
      }
      const typed = el("input", "typed");
      typed.placeholder = "或直接打字回答";
      block.append(options, typed);
      card.append(block);
      // 有打字就用打的，否則用選的選項（複選用逗號分隔），和終端機版一致
      readers.push(() => [q.question, typed.value.trim() || [...chosen].join(", ")]);
    }
    const actions = el("div", "actions");
    const submit = el("button", "primary", "送出回答");
    const skip = el("button", "", "略過");
    submit.type = skip.type = "button";
    submit.addEventListener("click", () => {
      const answers = Object.fromEntries(readers.map((read) => read()));
      if (Object.values(answers).some((value) => !value)) {
        system("每一題都要選一個選項或打字回答", "error");
        return;
      }
      reply(card, event.id!, true, `已回答：${Object.values(answers).join("；")}`, answers);
    });
    skip.addEventListener("click", () => reply(card, event.id!, false, "已略過"));
    actions.append(submit, skip);
    card.append(actions);
    return card;
  };

  const onChat = (event: JarvisEvent) => {
    switch (event.type) {
      case "chat_ready":
        setChat("ready");
        break;
      case "chat_error":
        system(event.text ?? "Claude Code 發生錯誤", "error");
        answer = null;
        // 下一句會重新啟動 Claude Code，所以仍可輸入
        setChat(status === "running" ? "ready" : "down");
        break;
      case "text":
        if (!answer) {
          const item = el("li", "msg jarvis");
          answer = el("p");
          item.append(answer);
          addMessage(item);
        }
        answer.textContent += event.text ?? "";
        scrollDown();
        break;
      case "tool":
        // 工具之後的文字另起一段，讀起來比較清楚
        answer = null;
        system(`工具 ${event.name}　${event.detail ?? ""}`, "tool");
        break;
      case "reset":
        answer = null;
        system(event.reason === "idle" ? "閒置太久，已清空對話" : "已清空對話");
        break;
      case "permission_request":
        showTab("chat");
        addMessage(event.form === "question" ? questionCard(event) : permissionCard(event));
        break;
      case "turn_done":
        answer = null;
        if (event.is_error) system(`錯誤：${event.error ?? "（沒有錯誤訊息）"}`, "error");
        if (event.timing) system(event.timing, "timing");
        setChat("ready");
        break;
    }
  };

  const add = (event: JarvisEvent) => {
    setStatus(statusAfter(event, status));
    if (event.type === "ready") setChat("starting");
    if (event.type === "stopped" || event.type === "exited") {
      expireCards();
      answer = null;
      setChat("down");
    }
    if (CHAT_EVENTS.has(event.type)) {
      onChat(event);
      return;
    }
    if (STATUS_ONLY.has(event.type)) return;
    list.prepend(renderNotice(event));
    while (list.children.length > SHOWN_LIMIT) list.lastElementChild?.remove();
    empty.hidden = list.children.length > 0;
    if ($("#tab-notices").hidden) {
      unreadCount += 1;
      unread.textContent = String(unreadCount);
      unread.hidden = false;
    }
  };

  composer.addEventListener("submit", async (submit) => {
    submit.preventDefault();
    const text = input.value.trim();
    if (!text || chat !== "ready") return;
    setChat("busy");
    // 先顯示再送，回答的文字才不會排在使用者的話前面
    addMessage(el("li", "msg user", text));
    input.value = "";
    try {
      await send({ type: "say", text });
    } catch (err) {
      system(`送出失敗：${err}`, "error");
      setChat("ready");
    }
  });

  input.addEventListener("keydown", (key) => {
    // 中文輸入法選字時按 Enter 不能當成送出
    if (key.key === "Enter" && !key.shiftKey && !key.isComposing) {
      key.preventDefault();
      composer.requestSubmit();
    }
  });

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
