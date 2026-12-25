import { useCallback, useEffect, useRef, useState } from "react";
import i18n, { toSupportedLanguage } from "@/i18n";
import { HttpError, RateLimitError, ServerError, StreamIncompleteError } from "@/lib/errors";
import { logger } from "@/lib/logger";
import type { AnswerChecks, ChatTurn, SourceRef, TurnTiming } from "@/types/api";
import { streamAssistantMessage } from "./assistant-api";
import { currentHistoryEpoch, generationOf, storageKeyFor } from "./history-storage";
import { isRecord } from "./message-shape";
import { readAssistantSseStream, type AssistantSseEvent } from "./sse";

const MESSAGE_STATUSES = ["pending", "done", "error", "cut", "cancelled"] as const;

export type AssistantMessageStatus = (typeof MESSAGE_STATUSES)[number];

export interface AssistantMessageError {
  readonly code: number;
  readonly detail: string;
  readonly retryAfter?: number;
  readonly reason?: string;
}

/** The assistant refused the turn for load, not because a model server is down. */
export function isBusy(error: AssistantMessageError | undefined): boolean {
  return error?.code === 503 && error.reason === "assistant_busy";
}

export interface AssistantMessage {
  readonly id: string;
  readonly role: "user" | "assistant";
  readonly content: string;
  readonly status: AssistantMessageStatus;
  readonly sources?: SourceRef[];
  readonly toolsUsed?: string[];
  readonly checks?: AnswerChecks;
  readonly timing?: TurnTiming;
  readonly error?: AssistantMessageError;
  readonly createdAt: number;
}

// AssistantChatRequest.history takes at most 20 entries (api/schemas/assistant.py).
const MAX_HISTORY_ENTRIES = 20;
// The list kept in memory, and the same number is what is stored.
const MAX_MESSAGES = 40;

interface Thread {
  readonly key: string;
  readonly messages: AssistantMessage[];
  readonly epoch: number;
  // Which removal of this key's project (removeAssistantProjectHistory) the thread was loaded after.
  readonly generation: number;
  // How many times an action (append, settle, clear) asked for the thread to be
  // stored. It travels inside the state with the change it belongs to, so no render
  // can take the request for a save without also holding that change.
  readonly writes: number;
}

function isStoredMessage(value: unknown): value is AssistantMessage {
  if (!isRecord(value)) return false;
  const { error, sources, toolsUsed, checks, timing } = value;
  return (
    typeof value.id === "string" &&
    (value.role === "user" || value.role === "assistant") &&
    typeof value.content === "string" &&
    typeof value.status === "string" &&
    (MESSAGE_STATUSES as readonly string[]).includes(value.status) &&
    typeof value.createdAt === "number" &&
    (error === undefined ||
      (isRecord(error) &&
        typeof error.code === "number" &&
        typeof error.detail === "string" &&
        (error.retryAfter === undefined || typeof error.retryAfter === "number") &&
        (error.reason === undefined || typeof error.reason === "string"))) &&
    (sources === undefined || Array.isArray(sources)) &&
    (toolsUsed === undefined || Array.isArray(toolsUsed)) &&
    (checks === undefined || isRecord(checks)) &&
    (timing === undefined || isRecord(timing))
  );
}

// A request cannot outlive the page that made it, so a message stored as pending
// is a partial answer that was cut off, empty or not.
// Anything that is not a JSON array of messages (an object, null, a number) throws on
// `.filter` and ends up in the catch, the same as unparsable text.
function loadMessages(key: string): AssistantMessage[] {
  try {
    const parsed: unknown[] = JSON.parse(window.sessionStorage.getItem(key) ?? "[]");
    return parsed
      .filter(isStoredMessage)
      .slice(-MAX_MESSAGES)
      .map((m) => (m.status === "pending" ? { ...m, status: "cut" } : m));
  } catch {
    return [];
  }
}

// Storage that is blocked, full or absent must never throw out of the hook.
function saveMessages({ key, messages, epoch, generation }: Thread): void {
  if (epoch !== currentHistoryEpoch() || generation !== generationOf(key)) return;
  try {
    if (messages.length === 0) {
      window.sessionStorage.removeItem(key);
    } else {
      window.sessionStorage.setItem(key, JSON.stringify(messages));
    }
  } catch {
    // The conversation simply is not kept across a reload.
  }
}

// Only a message that was sent and answered in full goes back to the server: a
// partial, failed, cut or cancelled answer would teach the model words it never said.
// A question goes with its answer or not at all, so a question left without a complete
// answer never makes two user turns in a row.
function historyWindow(messages: AssistantMessage[]): number[] {
  const indexes: number[] = [];
  messages.forEach((m, index) => {
    if (m.status !== "done") return;
    const next = messages[index + 1];
    if (m.role === "assistant" || (next?.role === "assistant" && next.status === "done")) {
      indexes.push(index);
    }
  });
  const sent = indexes.slice(-MAX_HISTORY_ENTRIES);
  // A list that begins with an answer whose question is gone (the stored list is cut to
  // its last messages) would send that answer alone; the window starts at the next
  // question instead.
  while (sent.length > 0 && messages[sent[0]].role === "assistant") sent.shift();
  return sent;
}

function toError(error: unknown): AssistantMessageError {
  if (error instanceof RateLimitError || error instanceof ServerError) {
    return { code: error.status, detail: error.message, reason: error.code, retryAfter: error.retryAfter };
  }
  if (error instanceof HttpError) {
    return { code: error.status, detail: error.message, reason: error.code };
  }
  return { code: 0, detail: error instanceof Error ? error.message : String(error) };
}

// The refusals the endpoint gives by design: not found, invalid, rate limited, disabled.
const EXPECTED_REFUSALS: ReadonlySet<number> = new Set([404, 422, 429, 503]);

// The class only: a message can carry a host or a piece of the user's text. An expected
// refusal is a warning; any other failure, a 500 included, stays an error.
function logTurnFailure(error: unknown): void {
  const context = { error: error instanceof Error ? error.name : typeof error };
  if (error instanceof HttpError && EXPECTED_REFUSALS.has(error.status)) {
    logger.warn("Assistant turn failed", context);
  } else {
    logger.error("Assistant turn failed", context);
  }
}

function applyEvent(m: AssistantMessage, event: AssistantSseEvent): AssistantMessage {
  switch (event.type) {
    case "token":
      return { ...m, content: m.content + event.text };
    case "done":
      return {
        ...m,
        content: event.response.answer,
        status: "done",
        sources: event.response.sources,
        toolsUsed: event.response.tools_used,
        checks: event.response.checks,
        timing: event.response.timing ?? undefined,
      };
    case "error":
      return { ...m, status: "error", error: { code: event.code, detail: event.detail } };
  }
}

function applyFailure(
  m: AssistantMessage,
  error: unknown,
  aborted: boolean,
  hasContent: boolean
): AssistantMessage {
  if (aborted) return { ...m, status: "cancelled" };
  // Once an answer has begun, whatever breaks the stream leaves a cut answer:
  // a refusal from the server can only come before the first token.
  if (hasContent) return { ...m, status: "cut" };
  return { ...m, status: "error", error: toError(error) };
}

// What the stream has produced so far; the caller reads it after a failure to tell
// a refusal (nothing was said) from a cut answer.
interface StreamProgress {
  finished: boolean;
  hasContent: boolean;
}

async function consumeStream(
  body: ReadableStream<Uint8Array>,
  signal: AbortSignal,
  progress: StreamProgress,
  onEvent: (event: AssistantSseEvent) => void
): Promise<void> {
  for await (const event of readAssistantSseStream(body, signal)) {
    // The reader stops on an abort by itself; this keeps a cancel final even
    // for an event it had already handed over.
    if (signal.aborted) break;
    if (event.type !== "token") progress.finished = true;
    else if (event.text) progress.hasContent = true;
    onEvent(event);
  }
  if (!progress.finished) throw new StreamIncompleteError();
}

// A thread that no longer holds the message (cleared, or another conversation) is
// left as it is.
function patchThread(
  thread: Thread,
  id: string,
  patch: (m: AssistantMessage) => AssistantMessage,
  settles: boolean
): Thread {
  if (!thread.messages.some((m) => m.id === id)) return thread;
  return {
    ...thread,
    messages: thread.messages.map((m) => (m.id === id ? patch(m) : m)),
    writes: thread.writes + (settles ? 1 : 0),
  };
}

export function useAssistantChat({
  projectId,
  userId,
}: {
  readonly projectId: string | null;
  readonly userId: string;
}) {
  const storageKey = storageKeyFor(userId, projectId);
  const [thread, setThread] = useState<Thread>(() => ({
    key: storageKey,
    messages: loadMessages(storageKey),
    epoch: currentHistoryEpoch(),
    generation: generationOf(storageKey),
    writes: 0,
  }));
  // What is typed and not sent yet, by conversation. A question typed about a project never shows up in
  // another conversation, where it would be sent as one of its own.
  const [drafts, setDrafts] = useState<Readonly<Record<string, string>>>({});
  const draft = drafts[storageKey] ?? "";
  const hasUnsentText = Object.values(drafts).some((text) => text.trim() !== "");
  const updateDraft = useCallback(
    (update: (draft: string) => string) =>
      setDrafts((prev) => ({ ...prev, [storageKey]: update(prev[storageKey] ?? "") })),
    [storageKey]
  );
  const setDraft = useCallback((text: string) => updateDraft(() => text), [updateDraft]);
  const [now, setNow] = useState(0);
  const abortRef = useRef<AbortController | null>(null);
  const savedRef = useRef({ key: storageKey, writes: 0 });

  // A different user or project is a different conversation; the render that
  // sees the new key swaps the thread before anything is committed.
  let current = thread;
  if (thread.key !== storageKey) {
    current = {
      key: storageKey,
      messages: loadMessages(storageKey),
      epoch: currentHistoryEpoch(),
      generation: generationOf(storageKey),
      writes: 0,
    };
    setThread(current);
  }
  const { messages } = current;

  const pendingMessage = messages.find((m) => m.status === "pending");
  const isPending = pendingMessage !== undefined;
  const pendingSeconds = pendingMessage
    ? Math.max(0, Math.floor((now - pendingMessage.createdAt) / 1000))
    : 0;

  // Stored after a turn is appended (the answer still empty), settles or is cleared,
  // never on mount and never while tokens are arriving: a stream of any length
  // writes storage twice.
  useEffect(() => {
    const saved = savedRef.current;
    savedRef.current = { key: current.key, writes: current.writes };
    if (saved.key !== current.key || saved.writes === current.writes) return;
    saveMessages(current);
  }, [current]);

  useEffect(() => {
    if (!isPending) return;
    const interval = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(interval);
  }, [isPending]);

  // The Sheet keeps the panel mounted while it is open, so closing it does not
  // cancel; the root going away, or the conversation changing under a request,
  // does. The partial answer is dropped with it and is not written to storage.
  useEffect(
    () => () => {
      abortRef.current?.abort();
    },
    [storageKey]
  );

  // Sends `text` as a new turn: the draft's text for a send, or the question of a
  // failed turn for a retry.
  const send = useCallback(async (text: string) => {
    if (!text || abortRef.current) return;
    const earlier = current.messages;

    const startedAtMs = Date.now();
    const pendingId = crypto.randomUUID();
    const history: ChatTurn[] = historyWindow(earlier).map((index) => ({
      role: earlier[index].role,
      content: earlier[index].content,
    }));
    const userMessage: AssistantMessage = {
      id: crypto.randomUUID(),
      role: "user",
      content: text,
      status: "done",
      createdAt: startedAtMs,
    };
    const answer: AssistantMessage = {
      id: pendingId,
      role: "assistant",
      content: "",
      status: "pending",
      createdAt: startedAtMs,
    };

    const patchAnswer = (patch: (m: AssistantMessage) => AssistantMessage, settles = false) =>
      setThread((prev) => patchThread(prev, pendingId, patch, settles));
    // The turn ends here, so what it leaves behind is worth storing.
    const settleAnswer = (patch: (m: AssistantMessage) => AssistantMessage) =>
      patchAnswer(patch, true);

    // Nothing was answered, so the question goes back into the box, unless the
    // user has already started typing another one.
    const restoreDraft = () => updateDraft((d) => (d.trim() ? d : text));
    const progress: StreamProgress = { finished: false, hasContent: false };

    const controller = new AbortController();
    abortRef.current = controller;
    setThread({
      ...current,
      messages: [...earlier, userMessage, answer].slice(-MAX_MESSAGES),
      writes: current.writes + 1,
    });
    // A retried question was put back into the box by the failure; one the user has
    // replaced with something else stays.
    updateDraft((d) => (d.trim() === text ? "" : d));
    setNow(startedAtMs);

    try {
      const response = await streamAssistantMessage(
        { message: text, history, project_id: projectId, locale: toSupportedLanguage(i18n.language) },
        controller.signal
      );
      if (!response.body) throw new StreamIncompleteError();

      await consumeStream(response.body, controller.signal, progress, (event) => {
        patchAnswer((m) => applyEvent(m, event), event.type !== "token");
        if (event.type === "error" && !progress.hasContent) restoreDraft();
      });
    } catch (error) {
      const aborted = controller.signal.aborted;
      if (!aborted) logTurnFailure(error);
      settleAnswer((m) => applyFailure(m, error, aborted, progress.hasContent));
      if (!aborted && !progress.hasContent) restoreDraft();
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
    }
  }, [current, projectId, updateDraft]);

  const sendMessage = useCallback(() => send(draft.trim()), [send, draft]);
  const cancel = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  const clear = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setThread((prev) => ({ ...prev, messages: [], writes: prev.writes + 1 }));
  }, []);

  // For a person who chooses to ask the same question without the project.
  const takeDraftToGeneral = useCallback(() => {
    const generalKey = storageKeyFor(userId, null);
    setDrafts((prev) => {
      const text = prev[storageKey]?.trim();
      return text ? { ...prev, [storageKey]: "", [generalKey]: text } : prev;
    });
  }, [userId, storageKey]);

  const sentIndexes = historyWindow(messages);
  const historyWindowStart = sentIndexes.length > 0 ? sentIndexes[0] : -1;

  return {
    messages,
    draft,
    hasUnsentText,
    setDraft,
    takeDraftToGeneral,
    sendMessage,
    retry: send,
    cancel,
    clear,
    isPending,
    pendingSeconds,
    historyWindowStart,
  };
}
