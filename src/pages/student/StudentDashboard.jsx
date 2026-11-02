import { useState, useRef, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import { useAuth } from "../../context/AuthContext";
import { supabase } from "../../lib/supabaseClient";
import { apiFetch, apiUpload, apiStream } from "../../lib/api";
import {
  Plus, Send, Paperclip, MessageSquare, LogOut,
  GraduationCap, X, BookOpen, AlertCircle,
  Trash2, Menu, ChevronLeft, Check, Square,
} from "lucide-react";

import { useTitle } from "../../hooks/useTitle";
import ThemeToggle from "../../components/ThemeToggle";

export default function StudentDashboard() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  // "draft" = chat that exists only locally; a conversations row is created
  // in Supabase on its first message, then the draft takes the real UUID.
  const DRAFT_ID = "draft";
  const [chats, setChats] = useState([
    { id: DRAFT_ID, title: "New Chat", messages: [] },
  ]);
  const [currentChatId, setCurrentChatId] = useState(DRAFT_ID);
  const [historyReady, setHistoryReady] = useState(false);
  const [historyError, setHistoryError] = useState(null);

  // Live view of chats for async callbacks (the HITL poll below needs the
  // current chat list without re-subscribing on every state change). Updated
  // in an effect — writing refs during render is unsafe when React discards
  // a concurrently-rendered tree.
  const chatsRef = useRef(chats);
  const currentChatIdRef = useRef(currentChatId);
  useEffect(() => {
    chatsRef.current = chats;
  }, [chats]);
  useEffect(() => {
    currentChatIdRef.current = currentChatId;
  }, [currentChatId]);

  // Load saved conversations (with messages) on mount.
  // Depends on user.id (not the user object): AuthContext emits a new user
  // object on every silent token refresh, and re-running this effect would
  // clobber chat state and prepend a spurious "New Chat" mid-conversation.
  useEffect(() => {
    if (!user?.id) return;
    setHistoryReady(false);
    let cancelled = false;
    (async () => {
      const fetchHistory = (messageFields) =>
        supabase
          .from("conversations")
          .select(`id, title, created_at, messages(${messageFields})`)
          .eq("user_id", user.id)
          .order("created_at", { ascending: false });

      // New deployments include hitl_request_id (migration 0005). Retry with
      // the legacy shape when that migration has not been applied yet; one
      // missing optional column must never make all saved chats look deleted.
      let { data: convos, error } = await fetchHistory(
        "id, role, content, sources, escalated, hitl_request_id, created_at"
      );
      if (error) {
        const legacy = await fetchHistory(
          "id, role, content, sources, escalated, created_at"
        );
        convos = legacy.data;
        error = legacy.error;
        if (!error) {
          console.warn(
            "Chat history loaded using the legacy schema. Apply Supabase migration 0005."
          );
        }
      }
      if (cancelled) return;
      if (error || !convos) {
        console.error("Failed to load saved chats:", error?.message);
        setHistoryError(
          "Your saved chats could not be loaded. Please check your connection and refresh."
        );
        setHistoryReady(true);
        return;
      }
      const loaded = convos.map((c) => ({
        id: c.id,
        title: c.title,
        messages: (c.messages || [])
          .sort((a, b) => new Date(a.created_at) - new Date(b.created_at))
          .map((m) => ({
            id: m.id,
            role: m.role,
            content: m.content,
            sources: m.sources || [],
            escalated: m.escalated,
            hitlRequestId: m.hitl_request_id,
          })),
      }));
      setChats([{ id: DRAFT_ID, title: "New Chat", messages: [] }, ...loaded]);
      setHistoryError(null);
      setHistoryReady(true);
    })();
    return () => {
      cancelled = true;
    };
  }, [user?.id]);

  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  // Stop button: aborts the in-flight streamed answer instead of a page refresh.
  const [canStop, setCanStop] = useState(false);
  const streamAbortRef = useRef(null);
  const [attachedFile, setAttachedFile] = useState(null);
  const [hitlToast, setHitlToast] = useState(null); // "admin answered your question" banner
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const fileInputRef = useRef(null);
  const messagesEndRef = useRef(null);
  const textareaRef = useRef(null);

  const currentChat = chats.find((c) => c.id === currentChatId);
  const messages = currentChat?.messages || [];

  useTitle(currentChat?.title ? currentChat.title : "Student Dashboard");

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  // Deliver admin answers to escalated (HITL) questions: poll the student's
  // own chat_requests (RLS already allows this) and, when one is answered,
  // surface it in the originating chat as a verified-answer message + a toast.
  // Already-shown answers are tracked locally and by a unique DB link so each
  // appears once even across tabs/devices. Runs on open and every 25s.
  useEffect(() => {
    if (!user?.id || !historyReady) return;
    const SEEN_KEY = "iskolar_seen_hitl_answers";
    const getSeen = () => {
      try {
        return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || "[]"));
      } catch {
        return new Set();
      }
    };
    let cancelled = false;
    const check = async () => {
      const fetchAnsweredRequests = (fields) =>
        supabase
          .from("chat_requests")
          .select(fields)
          .eq("student_id", user.id)
          .eq("status", "answered")
          .order("updated_at", { ascending: false });
      let { data, error } = await fetchAnsweredRequests(
        "id, conversation_id, question, admin_response, updated_at"
      );
      if (error) {
        const legacy = await fetchAnsweredRequests(
          "id, question, admin_response, updated_at"
        );
        data = legacy.data?.map((row) => ({ ...row, conversation_id: null }));
        error = legacy.error;
      }
      if (cancelled || error || !data) return;
      const seen = getSeen();
      // Seed the seen set from already-persisted answers in the DB. A fresh
      // login (new browser / cleared localStorage) would otherwise treat every
      // historically-answered request as "fresh" and re-surface old admin
      // answers. Each persisted assistant message carries the originating
      // chat_request id via hitl_request_id, so this is the durable,
      // cross-device source of truth for what has already been delivered.
      const persistedIds = new Set(
        chatsRef.current
          .flatMap((c) => c.messages)
          .map((m) => m.hitlRequestId)
          .filter(Boolean)
      );
      let seenChanged = false;
      persistedIds.forEach((id) => {
        if (!seen.has(id)) {
          seen.add(id);
          seenChanged = true;
        }
      });
      // Prune remembered ids the server no longer returns (deleted requests)
      // so the localStorage set can't grow without bound.
      const validIds = new Set(data.map((r) => r.id));
      [...seen].forEach((id) => {
        if (!validIds.has(id)) seen.delete(id);
      });
      const fresh = data.filter(
        (r) => r.admin_response && !seen.has(r.id) && !persistedIds.has(r.id)
      );
      if (!fresh.length) {
        if (seenChanged)
          localStorage.setItem(SEEN_KEY, JSON.stringify([...seen]));
        return;
      }
      const ordered = [...fresh].reverse(); // oldest first → reads in order
      // Persist each answer to the messages table BEFORE marking it seen —
      // otherwise a refresh loses the verified answer forever. Failed inserts
      // are not marked seen, so the next poll retries them. (A draft chat has
      // no conversations row yet, so persistence is only possible for real
      // conversations.)
      const delivered = [];
      for (const r of ordered) {
        // Only deliver to the request's originating conversation. If that chat
        // is missing (deleted, or a legacy row with conversation_id = null from
        // before migration 0005), the answer is stale/orphaned — mark it seen
        // and skip instead of injecting it into an unrelated chat. Routing
        // legacy answers into the "New Chat" draft or the currently-open chat
        // is what caused old verified answers to surface right after login.
        const targetId = chatsRef.current.some((c) => c.id === r.conversation_id)
          ? r.conversation_id
          : null;
        if (!targetId) {
          seen.add(r.id);
          seenChanged = true;
          continue;
        }

        const target = chatsRef.current.find((c) => c.id === targetId);
        if (target?.messages.some((m) => m.hitlRequestId === r.id)) {
          // Only mark seen when the displayed copy lives in a REAL
          // conversation — a draft chat exists only in local state, and
          // marking it seen would silently drop the answer on refresh.
          if (targetId !== DRAFT_ID) {
            seen.add(r.id);
            seenChanged = true;
          }
          continue;
        }

        let persisted = false;
        if (targetId && targetId !== DRAFT_ID) {
          let { error: insertError } = await supabase
            .from("messages")
            .insert({
              conversation_id: targetId,
              role: "assistant",
              content: r.admin_response,
              sources: [],
              escalated: false,
              hitl_request_id: r.id,
            });
          if (insertError?.code === "42703") {
            // Migration 0005 is not installed yet. Persist the answer without
            // the optional deduplication link instead of losing it entirely.
            const legacyInsert = await supabase.from("messages").insert({
              conversation_id: targetId,
              role: "assistant",
              content: r.admin_response,
              sources: [],
              escalated: false,
            });
            insertError = legacyInsert.error;
          }
          // 23505 means another tab/device already persisted this same answer.
          // It is still safe to surface locally, but all other failures retry.
          if (insertError && insertError.code !== "23505") {
            console.error("Failed to persist admin answer:", insertError.message);
            continue; // retry on the next poll
          }
          persisted = true;
        }
        delivered.push({ ...r, targetId });
        // Mark seen ONLY when durably persisted. A draft-only delivery stays
        // unmarked so the answer resurfaces (and can be persisted) later,
        // instead of being permanently lost on refresh.
        if (persisted) {
          seen.add(r.id);
          seenChanged = true;
        }
      }
      if (seenChanged) {
        localStorage.setItem(SEEN_KEY, JSON.stringify([...seen]));
      }
      if (cancelled || !delivered.length) return;
      setChats((prev) =>
        prev.map((c) => {
          const answers = delivered.filter((r) => r.targetId === c.id);
          return answers.length
            ? {
                ...c,
                messages: [
                  ...c.messages,
                  ...answers.map((r) => ({
                    id: `hitl-${r.id}`,
                    role: "assistant",
                    content: r.admin_response,
                    adminAnswer: true,
                    question: r.question,
                    hitlRequestId: r.id,
                  })),
                ],
              }
            : c;
        })
      );
      setHitlToast(
        delivered.length === 1
          ? "An admin answered your earlier question!"
          : `An admin answered ${delivered.length} of your questions!`
      );
      window.setTimeout(() => {
        if (!cancelled) setHitlToast(null);
      }, 9000);
    };
    check();
    const iv = window.setInterval(check, 25000);
    return () => {
      cancelled = true;
      window.clearInterval(iv);
    };
    // currentChatId is read through a ref — re-subscribing the whole poll on
    // every chat switch fired a redundant query and reset the 25s timer.
  }, [user?.id, historyReady]);

  const handleNewChat = () => {
    // reuse the existing empty draft instead of stacking empty chats
    if (!chats.some((c) => c.id === DRAFT_ID)) {
      setChats((prev) => [{ id: DRAFT_ID, title: "New Chat", messages: [] }, ...prev]);
    }
    setCurrentChatId(DRAFT_ID);
    setInput("");
    setAttachedFile(null);
  };

  const handleDeleteChat = async (chat, e) => {
    e.stopPropagation();
    if (!window.confirm(`Delete "${chat.title}"? This cannot be undone.`)) return;
    if (chat.id !== DRAFT_ID) {
      // messages are removed too (ON DELETE CASCADE on conversation_id)
      const { error } = await supabase.from("conversations").delete().eq("id", chat.id);
      if (error) {
        alert("Failed to delete chat: " + error.message);
        return;
      }
    }
    const remaining = chats.filter((c) => c.id !== chat.id);
    setChats(remaining.length ? remaining : [{ id: DRAFT_ID, title: "New Chat", messages: [] }]);
    if (currentChatId === chat.id) {
      setCurrentChatId(remaining[0]?.id ?? DRAFT_ID);
    }
  };

  const handleSend = async () => {
    // Re-entrancy guard: the disabled UI is the first line of defense, but
    // the Enter key or an accessibility tool can still fire mid-request —
    // a second send would create a duplicate conversation first-message.
    if (loading) return;
    if (!historyReady || (!input.trim() && !attachedFile)) return;

    const userInput = input.trim();
    const fileToSend = attachedFile;
    const fileName = fileToSend ? fileToSend.name : null;
    setInput("");
    setAttachedFile(null);
    setLoading(true);

    const chat = chats.find((c) => c.id === currentChatId);
    // recent turns sent to the backend so the agent understands follow-ups
    const history = (chat?.messages ?? [])
      .filter((m) => !m.error && m.content)
      .slice(-12)
      .map((m) => ({ role: m.role, content: m.content }));
    const isFirstMessage = (chat?.messages.length ?? 0) === 0;
    const title = isFirstMessage
      ? (userInput.slice(0, 42) || fileName || "New Chat")
      : chat.title;

    // Persist the conversation on first message (draft → real DB row)
    let chatId = currentChatId;
    if (chatId === DRAFT_ID) {
      const { data: convo, error: convoError } = await supabase
        .from("conversations")
        .insert({ user_id: user.id, title })
        .select()
        .single();
      if (convoError || !convo) {
        // stay a draft — this insert is retried on the next message send
        console.error(
          "Failed to save conversation:",
          convoError?.message || "no row returned"
        );
        setHistoryError(
          "This chat could not be saved yet. Please check your connection before logging out."
        );
      } else {
        chatId = convo.id;
        setChats((prev) =>
          prev.map((c) => (c.id === DRAFT_ID ? { ...c, id: convo.id } : c))
        );
        setCurrentChatId(convo.id);

        // If an earlier conversation insert failed, backfill the existing
        // local draft messages as soon as a real conversation row is created.
        const pendingMessages = (chat?.messages ?? [])
          .filter((message) => !message.error && message.content)
          .map((message) => ({
            conversation_id: convo.id,
            role: message.role,
            content: message.content,
            sources: message.sources || null,
            escalated: Boolean(message.escalated),
          }));
        if (pendingMessages.length) {
          const { error: backfillError } = await supabase
            .from("messages")
            .insert(pendingMessages);
          if (backfillError) {
            console.error("Failed to backfill draft messages:", backfillError.message);
            setHistoryError(
              "Some earlier messages could not be saved. Please keep this page open and try again."
            );
          }
        }
      }
    }

    const userMsg = { id: Date.now(), role: "user", content: userInput, file: fileName };
    setChats((prev) =>
      prev.map((c) =>
        c.id !== chatId ? c : { ...c, title, messages: [...c.messages, userMsg] }
      )
    );
    if (chatId !== DRAFT_ID) {
      const { error: msgError } = await supabase
        .from("messages")
        .insert({ conversation_id: chatId, role: "user", content: userInput });
      if (msgError) {
        console.error("Failed to save message:", msgError.message);
        setHistoryError(
          "Your latest message is visible but was not saved. Please retry before logging out."
        );
      }
    }

    const aiMsgId = Date.now() + 1;
    let aiMsg;
    try {
      if (fileToSend) {
        // attached file = one-off document Q&A (summarize/explain),
        // separate from the knowledge-base RAG flow — not streamed
        const fd = new FormData();
        fd.append("question", userInput);
        fd.append("file", fileToSend);
        const res = await apiUpload("/api/chat/file", fd);
        aiMsg = {
          id: aiMsgId,
          role: "assistant",
          content: res.answer,
          sources: res.sources || [],
          escalated: res.escalated,
        };
      } else {
        // ── Streaming path — tokens arrive incrementally via SSE ──
        // Insert a placeholder message that we'll update as deltas arrive.
        const placeholder = {
          id: aiMsgId,
          role: "assistant",
          content: "",
          sources: [],
          escalated: false,
          streaming: true,
        };
        setChats((prev) =>
          prev.map((c) =>
            c.id !== chatId ? c : { ...c, messages: [...c.messages, placeholder] }
          )
        );

        let streamedSources = [];
        let streamedEscalated = false;
        let streamedRequestId = null;
        let streamedPartial = false;
        let finalAnswer = "";
        let streamError = null;
        const stopController = new AbortController();
        streamAbortRef.current = stopController;
        setCanStop(true);

        try {
          await apiStream(
            "/api/chat/stream",
            {
              question: userInput,
              history,
              conversation_id: chatId !== DRAFT_ID ? chatId : null,
            },
            {
              signal: stopController.signal,
              onSources: ({ sources, escalated, request_id }) => {
                streamedSources = sources || [];
                streamedEscalated = escalated;
                streamedRequestId = request_id;
                // Update the placeholder with sources/escalated info
                setChats((prev) =>
                  prev.map((c) =>
                    c.id !== chatId
                      ? c
                      : {
                          ...c,
                          messages: c.messages.map((m) =>
                            m.id !== aiMsgId
                              ? m
                              : { ...m, sources: streamedSources, escalated: streamedEscalated }
                          ),
                        }
                  )
                );
              },
              onDelta: (text) => {
                finalAnswer += text;
                // Strip [PARTIAL] marker from display so it never flashes on screen
                const display = finalAnswer.replace(/\s*\[PARTIAL\]\s*$/, "");
                // Update the message content incrementally
                setChats((prev) =>
                  prev.map((c) =>
                    c.id !== chatId
                      ? c
                      : {
                          ...c,
                          messages: c.messages.map((m) =>
                            m.id !== aiMsgId ? m : { ...m, content: display }
                          ),
                        }
                  )
                );
              },
              onDone: ({ answer, partial }) => {
                finalAnswer = answer || finalAnswer;
                streamedPartial = partial || false;
              },
              onError: (detail) => {
                streamError = detail;
              },
            }
          );
        } finally {
          streamAbortRef.current = null;
          setCanStop(false);
        }

        const stopped = stopController.signal.aborted;
        if (streamError && !stopped) {
          throw new Error(streamError);
        }
        const shownAnswer = finalAnswer.replace(/\s*\[PARTIAL\]\s*$/, "");
        aiMsg = stopped && !shownAnswer.trim()
          ? {
              // Stopped before any text arrived: show a note, but keep it out
              // of the saved history and of the context sent with follow-ups.
              id: aiMsgId,
              role: "assistant",
              content: "",
              stopped: true,
              error: true,
            }
          : {
              id: aiMsgId,
              role: "assistant",
              content: stopped ? shownAnswer : finalAnswer,
              sources: streamedSources,
              escalated: streamedEscalated,
              partial: stopped ? false : streamedPartial,
              partialQuestion: !stopped && streamedPartial ? userInput : null,
              stopped,
              streaming: false,
            };
        // Final update — remove streaming flag, set definitive content
        setChats((prev) =>
          prev.map((c) =>
            c.id !== chatId
              ? c
              : {
                  ...c,
                  messages: c.messages.map((m) =>
                    m.id !== aiMsgId ? m : aiMsg
                  ),
                }
          )
        );
      }
      // Persist the completed AI message to Supabase
      if (chatId !== DRAFT_ID && !aiMsg.error) {
        const { error: msgError } = await supabase
          .from("messages")
          .insert({
            conversation_id: chatId,
            role: "assistant",
            content: aiMsg.content,
            sources: aiMsg.sources || [],
            escalated: Boolean(aiMsg.escalated),
          });
        if (msgError) {
          console.error("Failed to save message:", msgError.message);
          setHistoryError(
            "The AI reply is visible but was not saved. Please retry before logging out."
          );
        }
      }
    } catch (err) {
      // transient errors are shown but not saved into history;
      // backend sends useful messages (e.g. unsupported file type)
      aiMsg = {
        id: aiMsgId,
        role: "assistant",
        content: err.message && !err.message.startsWith("Request failed")
          ? err.message
          : "Sorry, I couldn't reach the AI service. Please try again in a moment.",
        error: true,
      };
      // Replace the streaming placeholder (if any) with the error message
      setChats((prev) => {
        const chat = prev.find((c) => c.id === chatId);
        const hasPlaceholder = chat?.messages.some((m) => m.id === aiMsgId);
        return prev.map((c) =>
          c.id !== chatId
            ? c
            : {
                ...c,
                messages: hasPlaceholder
                  ? c.messages.map((m) => (m.id !== aiMsgId ? m : aiMsg))
                  : [...c.messages, aiMsg],
              }
        );
      });
    }
    // For the file-upload path, append the message (streaming path already updated in-place)
    if (fileToSend && aiMsg && !aiMsg.error) {
      setChats((prev) =>
        prev.map((c) =>
          c.id !== chatId ? c : { ...c, messages: [...c.messages, aiMsg] }
        )
      );
    }
    setLoading(false);
  };

  const handleStop = () => {
    streamAbortRef.current?.abort();
  };

  // Leaving the page mid-answer stops the stream instead of leaving it running.
  useEffect(() => () => streamAbortRef.current?.abort(), []);

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  const handleLogout = async () => {
    if (loading) return;
    const { error } = await logout();
    if (error) {
      setHistoryError("Logout failed. Please try again.");
      return;
    }
    navigate("/");
  };

  const initial = user?.email?.charAt(0).toUpperCase() || "S";
  const displayName = user?.user_metadata?.full_name || user?.email?.split("@")[0] || "Student";

  // ─── Styles ───────────────────────────────────────────────
  const s = {
    root: {
      display: "flex",
      height: "100vh",
      background: "var(--background)",
      overflow: "hidden",
      fontFamily: "inherit",
    },

    // Sidebar
    sidebar: {
      width: "272px",
      minWidth: "272px",
      background: "rgba(22, 163, 74, 0.04)",
      borderRight: "1px solid rgba(22, 163, 74, 0.12)",
      display: "flex",
      flexDirection: "column",
      overflow: "hidden",
    },
    sidebarHeader: {
      padding: "18px 16px 12px",
      borderBottom: "1px solid rgba(22, 163, 74, 0.1)",
    },
    brandName: {
      fontSize: "15px",
      fontWeight: "800",
      color: "#16a34a",
      letterSpacing: "1px",
      marginBottom: "12px",
    },
    newChatBtn: {
      width: "100%",
      padding: "10px 14px",
      background: "#16a34a",
      color: "#fff",
      border: "none",
      borderRadius: "8px",
      fontSize: "14px",
      fontWeight: "700",
      cursor: "pointer",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      gap: "8px",
      transition: "background 0.2s",
      fontFamily: "inherit",
    },
    chatList: {
      flex: 1,
      overflowY: "auto",
      padding: "8px",
    },
    chatItem: {
      padding: "10px 12px",
      borderRadius: "8px",
      cursor: "pointer",
      marginBottom: "2px",
      transition: "background 0.15s",
    },
    chatItemActive: {
      background: "rgba(22, 163, 74, 0.15)",
      border: "1px solid rgba(22, 163, 74, 0.2)",
    },
    chatItemInactive: {
      background: "transparent",
      border: "1px solid transparent",
    },
    chatItemTitle: {
      fontSize: "13px",
      fontWeight: "600",
      color: "var(--foreground)",
      whiteSpace: "nowrap",
      overflow: "hidden",
      textOverflow: "ellipsis",
      marginBottom: "2px",
    },
    sidebarFooter: {
      padding: "12px",
      borderTop: "1px solid rgba(22, 163, 74, 0.1)",
    },
    userRow: {
      display: "flex",
      alignItems: "center",
      gap: "10px",
      padding: "8px",
      borderRadius: "8px",
      marginBottom: "8px",
    },
    avatar: {
      width: "34px",
      height: "34px",
      borderRadius: "50%",
      background: "rgba(22, 163, 74, 0.2)",
      border: "1px solid rgba(22, 163, 74, 0.4)",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      fontSize: "14px",
      fontWeight: "700",
      color: "#16a34a",
      flexShrink: 0,
    },
    userInfo: {
      overflow: "hidden",
    },
    userName: {
      fontSize: "13px",
      fontWeight: "600",
      color: "var(--foreground)",
      whiteSpace: "nowrap",
      overflow: "hidden",
      textOverflow: "ellipsis",
    },
    userEmail: {
      fontSize: "11px",
      color: "var(--muted-foreground)",
      whiteSpace: "nowrap",
      overflow: "hidden",
      textOverflow: "ellipsis",
    },
    logoutBtn: {
      width: "100%",
      padding: "9px 14px",
      background: "rgba(239, 68, 68, 0.08)",
      border: "1px solid rgba(239, 68, 68, 0.3)",
      borderRadius: "8px",
      color: "#f87171",
      fontSize: "13px",
      fontWeight: "600",
      cursor: "pointer",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      gap: "8px",
      transition: "background 0.2s",
      fontFamily: "inherit",
    },

    // Main
    main: {
      flex: 1,
      display: "flex",
      flexDirection: "column",
      overflow: "hidden",
      background: "var(--background)",
    },
    mainHeader: {
      padding: "16px 24px",
      borderBottom: "1px solid rgba(22, 163, 74, 0.08)",
      fontSize: "14px",
      fontWeight: "600",
      color: "var(--foreground)",
    },
    messagesArea: {
      flex: 1,
      overflowY: "auto",
      padding: "24px",
      display: "flex",
      flexDirection: "column",
    },

    // Welcome screen
    welcome: {
      flex: 1,
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      justifyContent: "center",
      textAlign: "center",
      padding: "40px",
    },
    welcomeIcon: {
      width: "72px",
      height: "72px",
      borderRadius: "50%",
      background: "rgba(22, 163, 74, 0.15)",
      border: "1px solid rgba(22, 163, 74, 0.35)",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      marginBottom: "24px",
    },
    welcomeTitle: {
      fontSize: "22px",
      fontWeight: "700",
      color: "var(--foreground)",
      marginBottom: "10px",
    },
    welcomeDesc: {
      fontSize: "14px",
      color: "var(--muted-foreground)",
      lineHeight: "1.7",
      maxWidth: "380px",
    },

    // Messages
    msgRow: {
      display: "flex",
      marginBottom: "16px",
    },
    msgUser: {
      justifyContent: "flex-end",
    },
    msgAi: {
      justifyContent: "flex-start",
    },
    bubble: {
      maxWidth: "72%",
      padding: "12px 16px",
      borderRadius: "12px",
      fontSize: "14px",
      lineHeight: "1.6",
    },
    bubbleUser: {
      background: "rgba(22, 163, 74, 0.18)",
      border: "1px solid rgba(22, 163, 74, 0.3)",
      color: "var(--foreground)",
      borderBottomRightRadius: "4px",
    },
    bubbleAi: {
      background: "var(--surface)",
      border: "1px solid var(--border-soft)",
      color: "var(--foreground)",
      borderBottomLeftRadius: "4px",
    },
    filePill: {
      display: "inline-flex",
      alignItems: "center",
      gap: "6px",
      background: "rgba(22,163,74,0.1)",
      border: "1px solid rgba(22,163,74,0.25)",
      borderRadius: "6px",
      padding: "4px 10px",
      fontSize: "12px",
      color: "#16a34a",
      marginBottom: "6px",
    },

    // Typing indicator
    typingDot: {
      width: "7px",
      height: "7px",
      borderRadius: "50%",
      background: "#16a34a",
      display: "inline-block",
      margin: "0 2px",
      animation: "bounce 1.2s infinite",
    },

    // Input bar
    inputBar: {
      padding: "16px 24px 20px",
      borderTop: "1px solid rgba(22, 163, 74, 0.08)",
    },
    attachedFilePill: {
      display: "inline-flex",
      alignItems: "center",
      gap: "6px",
      background: "rgba(22,163,74,0.1)",
      border: "1px solid rgba(22,163,74,0.25)",
      borderRadius: "6px",
      padding: "5px 10px",
      fontSize: "12px",
      color: "#16a34a",
      marginBottom: "10px",
    },
    inputWrap: {
      display: "flex",
      alignItems: "flex-end",
      background: "var(--surface)",
      border: "1px solid rgba(22, 163, 74, 0.2)",
      borderRadius: "12px",
      padding: "8px 8px 8px 14px",
      gap: "8px",
      transition: "border-color 0.2s",
    },
    attachBtn: {
      background: "none",
      border: "none",
      color: "var(--muted-foreground)",
      cursor: "pointer",
      padding: "6px",
      borderRadius: "6px",
      display: "flex",
      alignItems: "center",
      transition: "color 0.2s",
      flexShrink: 0,
    },
    textarea: {
      flex: 1,
      background: "none",
      border: "none",
      outline: "none",
      color: "var(--foreground)",
      fontSize: "14px",
      lineHeight: "1.5",
      resize: "none",
      maxHeight: "140px",
      minHeight: "22px",
      fontFamily: "inherit",
      padding: "4px 0",
    },
    sendBtn: {
      width: "36px",
      height: "36px",
      borderRadius: "8px",
      background: "#16a34a",
      border: "none",
      cursor: "pointer",
      display: "flex",
      alignItems: "center",
      justifyContent: "center",
      flexShrink: 0,
      transition: "opacity 0.2s",
    },
    inputHint: {
      textAlign: "center",
      fontSize: "11px",
      color: "var(--muted-2)",
      marginTop: "10px",
    },
  };

  return (
    <div style={s.root}>
      <style>{`
        @keyframes bounce {
          0%, 60%, 100% { transform: translateY(0); }
          30% { transform: translateY(-6px); }
        }
        ::-webkit-scrollbar { width: 4px; }
        ::-webkit-scrollbar-track { background: transparent; }
        ::-webkit-scrollbar-thumb { background: rgba(22,163,74,0.2); border-radius: 2px; }
        .md-body p { margin: 0 0 10px; }
        .md-body p:last-child { margin-bottom: 0; }
        .md-body ul, .md-body ol { margin: 6px 0 10px; padding-left: 22px; }
        .md-body li { margin-bottom: 5px; }
        .md-body strong { color: var(--primary-soft); font-weight: 700; }
        .md-body h1, .md-body h2, .md-body h3 { font-size: 15px; color: var(--primary-soft); margin: 12px 0 6px; }
        .md-body code { background: rgba(22,163,74,0.12); padding: 1px 5px; border-radius: 4px; font-size: 13px; }
      `}</style>

      {hitlToast && (
        <div
          onClick={() => setHitlToast(null)}
          title="Dismiss"
          style={{
            position: "fixed",
            top: 18,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 1000,
            background: "#16a34a",
            color: "#fff",
            padding: "12px 18px",
            borderRadius: 10,
            fontSize: 13.5,
            fontWeight: 600,
            boxShadow: "0 6px 24px rgba(0,0,0,0.25)",
            cursor: "pointer",
            display: "flex",
            alignItems: "center",
            gap: 8,
            maxWidth: "90vw",
          }}
        >
          <Check size={16} /> {hitlToast}
        </div>
      )}

      {historyError && (
        <div
          onClick={() => setHistoryError(null)}
          title="Dismiss"
          style={{
            position: "fixed",
            top: hitlToast ? 72 : 18,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 1001,
            background: "#7f1d1d",
            color: "#fff",
            border: "1px solid #ef4444",
            borderRadius: 10,
            padding: "11px 16px",
            boxShadow: "0 6px 24px rgba(0,0,0,0.25)",
            cursor: "pointer",
            display: "flex",
            alignItems: "center",
            gap: 8,
            maxWidth: "90vw",
          }}
        >
          <AlertCircle size={16} /> {historyError}
        </div>
      )}

      {/* ── Sidebar ── */}
      {sidebarOpen && (
      <aside style={s.sidebar}>
        <div style={s.sidebarHeader}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "12px" }}>
            <div style={{ ...s.brandName, marginBottom: 0 }}>ISKOLARCHAT</div>
            <div style={{ display: "flex", alignItems: "center", gap: "2px" }}>
            <ThemeToggle style={{ background: "none", border: "none", padding: "5px" }} />
            <button
              onClick={() => setSidebarOpen(false)}
              title="Hide chat history"
              style={{
                background: "none",
                border: "none",
                color: "var(--muted-foreground)",
                cursor: "pointer",
                padding: "4px",
                borderRadius: "6px",
                display: "flex",
              }}
              onMouseEnter={(e) => (e.currentTarget.style.color = "#16a34a")}
              onMouseLeave={(e) => (e.currentTarget.style.color = "var(--muted-foreground)")}
            >
              <ChevronLeft size={18} />
            </button>
            </div>
          </div>
          <button
            style={s.newChatBtn}
            onClick={handleNewChat}
            onMouseEnter={(e) => (e.currentTarget.style.background = "#15803d")}
            onMouseLeave={(e) => (e.currentTarget.style.background = "#16a34a")}
          >
            <Plus size={16} />
            New Chat
          </button>
        </div>

        <div style={s.chatList}>
          {chats.map((chat) => {
            const isActive = chat.id === currentChatId;
            return (
              <div
                key={chat.id}
                style={{
                  ...s.chatItem,
                  ...(isActive ? s.chatItemActive : s.chatItemInactive),
                }}
                onClick={() => setCurrentChatId(chat.id)}
                onMouseEnter={(e) => {
                  if (!isActive)
                    e.currentTarget.style.background = "rgba(22,163,74,0.07)";
                }}
                onMouseLeave={(e) => {
                  if (!isActive) e.currentTarget.style.background = "transparent";
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={s.chatItemTitle}>{chat.title}</div>
                  </div>
                  <button
                    onClick={(e) => handleDeleteChat(chat, e)}
                    title="Delete chat"
                    style={{
                      background: "none",
                      border: "none",
                      cursor: "pointer",
                      padding: "4px",
                      borderRadius: "5px",
                      display: "flex",
                      color: "var(--muted-2)",
                      flexShrink: 0,
                    }}
                    onMouseEnter={(e) => (e.currentTarget.style.color = "#f87171")}
                    onMouseLeave={(e) => (e.currentTarget.style.color = "var(--muted-2)")}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>
            );
          })}
        </div>

        <div style={s.sidebarFooter}>
          <div style={s.userRow}>
            <div style={s.avatar}>{initial}</div>
            <div style={s.userInfo}>
              <div style={s.userName}>{displayName}</div>
              <div style={s.userEmail}>{user?.email}</div>
            </div>
          </div>
          <button
            style={s.logoutBtn}
            onClick={handleLogout}
            disabled={loading}
            title={loading ? "Please wait for the current reply to finish saving" : "Logout"}
            onMouseEnter={(e) => (e.currentTarget.style.background = "rgba(239,68,68,0.16)")}
            onMouseLeave={(e) => (e.currentTarget.style.background = "rgba(239,68,68,0.08)")}
          >
            <LogOut size={14} />
            Logout
          </button>
        </div>
      </aside>
      )}

      {/* ── Main ── */}
      <main style={s.main}>
        <div style={{ ...s.mainHeader, display: "flex", alignItems: "center", gap: "10px" }}>
          {!sidebarOpen && (
            <button
              onClick={() => setSidebarOpen(true)}
              title="Show chat history"
              style={{
                background: "none",
                border: "none",
                color: "#16a34a",
                cursor: "pointer",
                padding: "4px",
                borderRadius: "6px",
                display: "flex",
              }}
            >
              <Menu size={18} />
            </button>
          )}
          <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {currentChat?.title}
          </span>
        </div>

        <div style={s.messagesArea}>
          {!historyReady ? (
            <div style={s.welcome}>
              <div style={s.welcomeIcon}>
                <MessageSquare size={32} color="#16a34a" />
              </div>
              <h2 style={s.welcomeTitle}>Loading your saved chats...</h2>
              <p style={s.welcomeDesc}>Please wait while your conversation history is restored.</p>
            </div>
          ) : messages.length === 0 && !loading ? (
            <div style={s.welcome}>
              <div style={s.welcomeIcon}>
                <MessageSquare size={32} color="#16a34a" />
              </div>
              <h2 style={s.welcomeTitle}>Welcome to ISKOLARCHAT!</h2>
              <p style={s.welcomeDesc}>
                Your intelligent academic assistant powered by AI. Ask questions,
                upload documents, and get instant help with your studies.
              </p>
            </div>
          ) : (
            <>
              {messages.filter((m) => !(m.streaming && !m.content)).map((msg) => (
                <div
                  key={msg.id}
                  style={{
                    ...s.msgRow,
                    ...(msg.role === "user" ? s.msgUser : s.msgAi),
                  }}
                >
                  <div
                    style={{
                      ...s.bubble,
                      ...(msg.role === "user" ? s.bubbleUser : s.bubbleAi),
                    }}
                  >
                    {msg.file && (
                      <div style={s.filePill}>
                        <Paperclip size={11} />
                        {msg.file}
                      </div>
                    )}
                    {msg.file && <br />}
                    {msg.adminAnswer && (
                      <div style={{ display: "flex", alignItems: "center", gap: "6px", marginBottom: "8px", fontSize: "12px", fontWeight: 700, color: "#16a34a" }}>
                        <Check size={13} />
                        <span>
                          Admin-verified answer
                          {msg.question ? ` to: "${msg.question.length > 64 ? msg.question.slice(0, 64) + "…" : msg.question}"` : ""}
                        </span>
                      </div>
                    )}
                    {msg.role === "assistant" ? (
                      <div className="md-body">
                        <ReactMarkdown>{msg.content}</ReactMarkdown>
                      </div>
                    ) : (
                      msg.content
                    )}
                    {msg.stopped && (
                      <div style={{ display: "flex", alignItems: "center", gap: "6px", marginTop: msg.content ? "10px" : 0, fontSize: "12px", color: "var(--muted-foreground)" }}>
                        <Square size={10} />
                        {msg.content ? "Stopped" : "You stopped this response."}
                      </div>
                    )}
                    {msg.escalated && (
                      <div style={{ display: "flex", alignItems: "center", gap: "6px", marginTop: "10px", fontSize: "12px", color: "#16a34a" }}>
                        <AlertCircle size={13} />
                        Forwarded to admin staff for a verified answer
                      </div>
                    )}
                    {msg.partial && !msg.escalated && (
                      <div style={{ marginTop: "12px", padding: "10px 12px", background: "rgba(22, 163, 74, 0.08)", border: "1px solid rgba(22, 163, 74, 0.25)", borderRadius: "8px" }}>
                        <div style={{ fontSize: "13px", color: "var(--foreground)", marginBottom: "10px" }}>
                          <AlertCircle size={13} />
                          {" "}I couldn't find all the details. Would you like me to ask an admin for more specific information?
                        </div>
                        <div style={{ display: "flex", gap: "8px" }}>
                          <button
                            onClick={async () => {
                              try {
                                const res = await apiFetch("/api/chat/escalate", {
                                  method: "POST",
                                  body: JSON.stringify({
                                    question: msg.partialQuestion || msg.content.slice(0, 200),
                                    conversation_id: currentChatId !== DRAFT_ID ? currentChatId : null,
                                  }),
                                });
                                setChats((prev) =>
                                  prev.map((c) =>
                                    c.id !== currentChatId
                                      ? c
                                      : {
                                          ...c,
                                          messages: c.messages.map((m) =>
                                            m.id !== msg.id ? m : { ...m, partial: false, escalated: true }
                                          ),
                                        }
                                  )
                                );
                              } catch (err) {
                                console.error("Escalation failed:", err.message);
                              }
                            }}
                            style={{
                              padding: "6px 14px",
                              fontSize: "12px",
                              fontWeight: "700",
                              background: "#16a34a",
                              color: "#fff",
                              border: "none",
                              borderRadius: "6px",
                              cursor: "pointer",
                              fontFamily: "inherit",
                            }}
                          >
                            Yes, ask an admin
                          </button>
                          <button
                            onClick={() => {
                              setChats((prev) =>
                                prev.map((c) =>
                                  c.id !== currentChatId
                                    ? c
                                    : {
                                        ...c,
                                        messages: c.messages.map((m) =>
                                          m.id !== msg.id ? m : { ...m, partial: false }
                                        ),
                                      }
                                )
                              );
                            }}
                            style={{
                              padding: "6px 14px",
                              fontSize: "12px",
                              fontWeight: "600",
                              background: "transparent",
                              color: "var(--muted-foreground)",
                              border: "1px solid var(--border-soft)",
                              borderRadius: "6px",
                              cursor: "pointer",
                              fontFamily: "inherit",
                            }}
                          >
                            No, thanks
                          </button>
                        </div>
                      </div>
                    )}
                    {msg.sources?.length > 0 && !msg.streaming && (
                      <div style={{ marginTop: "10px", paddingTop: "8px", borderTop: "1px solid rgba(22,163,74,0.15)" }}>
                        <div style={{ display: "flex", alignItems: "center", gap: "6px", fontSize: "11px", fontWeight: "700", color: "#16a34a", marginBottom: "4px" }}>
                          <BookOpen size={12} />
                          References
                        </div>
                        {msg.sources.map((src, i) => (
                          <div key={i} style={{ fontSize: "11px", color: "var(--muted-foreground)", marginBottom: "2px" }}>
                            [{i + 1}] {src.document_name}
                            {src.page ? ` — p. ${src.page}` : ""}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}

              {loading && !messages.some((m) => m.streaming && m.content) && (
                <div style={{ ...s.msgRow, ...s.msgAi }}>
                  <div style={{ ...s.bubble, ...s.bubbleAi, padding: "14px 18px" }}>
                    <span style={{ ...s.typingDot, animationDelay: "0s" }} />
                    <span style={{ ...s.typingDot, animationDelay: "0.2s" }} />
                    <span style={{ ...s.typingDot, animationDelay: "0.4s" }} />
                  </div>
                </div>
              )}
              <div ref={messagesEndRef} />
            </>
          )}
        </div>

        {/* Input bar */}
        <div style={s.inputBar}>
          {attachedFile && (
            <div style={s.attachedFilePill}>
              <Paperclip size={11} />
              {attachedFile.name}
              <button
                onClick={() => setAttachedFile(null)}
                style={{
                  background: "none",
                  border: "none",
                  cursor: "pointer",
                  color: "#16a34a",
                  padding: "0 0 0 4px",
                  display: "flex",
                }}
              >
                <X size={12} />
              </button>
            </div>
          )}

          <div style={{ ...s.inputWrap, flexDirection: "column", alignItems: "stretch", gap: "6px", padding: "12px 14px 10px" }}>
            <textarea
              ref={textareaRef}
              style={{ ...s.textarea, width: "100%" }}
              placeholder="Ask me anything about your studies..."
              value={input}
              onChange={(e) => {
                setInput(e.target.value);
                e.target.style.height = "auto";
                e.target.style.height = Math.min(e.target.scrollHeight, 140) + "px";
              }}
              onKeyDown={handleKeyDown}
              disabled={loading || !historyReady}
              rows={1}
            />

            {/* bottom controls row — Claude-style */}
            <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
              <button
                style={s.attachBtn}
                onClick={() => fileInputRef.current?.click()}
                title="Attach file (PDF, DOCX, TXT, or image)"
                onMouseEnter={(e) => (e.currentTarget.style.color = "#16a34a")}
                onMouseLeave={(e) => (e.currentTarget.style.color = "var(--muted-foreground)")}
              >
                <Paperclip size={17} />
              </button>
              <input
                ref={fileInputRef}
                type="file"
                style={{ display: "none" }}
                accept=".pdf,.docx,.txt,.jpg,.jpeg,.png,.webp"
                onChange={(e) => setAttachedFile(e.target.files?.[0] || null)}
              />

              <div style={{ flex: 1 }} />

              {canStop ? (
                <button
                  style={{ ...s.sendBtn, cursor: "pointer" }}
                  onClick={handleStop}
                  title="Stop generating"
                  aria-label="Stop generating"
                >
                  <Square size={13} color="#fff" fill="#fff" />
                </button>
              ) : (
                <button
                  style={{
                    ...s.sendBtn,
                    opacity: (!input.trim() && !attachedFile) || loading || !historyReady ? 0.4 : 1,
                    cursor: (!input.trim() && !attachedFile) || loading || !historyReady ? "not-allowed" : "pointer",
                  }}
                  onClick={handleSend}
                  disabled={(!input.trim() && !attachedFile) || loading || !historyReady}
                  aria-label="Send message"
                >
                  <Send size={16} color="#fff" />
                </button>
              )}
            </div>
          </div>

          <div style={s.inputHint}>
            Upload files to enhance your queries with document context
          </div>
        </div>
      </main>
    </div>
  );
}
