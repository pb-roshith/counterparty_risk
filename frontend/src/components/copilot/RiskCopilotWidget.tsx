import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type PointerEvent } from "react";
import { Bot, Minus, Send, Trash2 } from "lucide-react";
import { askRiskCopilot, type RiskCopilotReply } from "@/lib/api";
import { cn } from "@/lib/utils";
import { useAppState } from "@/state/app-state";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

type Message = { question: string; counterparty: string; reply?: RiskCopilotReply; error?: string };

const BULLET = /^\s*[-*•]\s+/;

/** Renders the plain-text/markdown-lite answers: lines, "-"/"*" bullets, "#" headings and **bold**. */
function FormattedAnswer({ text }: { text: string }) {
  const inline = (line: string) => line.split(/(\*\*[^*]+\*\*)/g).map((part, index) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={index}>{part.slice(2, -2)}</strong> : part);
  // Group consecutive bullet lines into lists; every other non-empty line is its own paragraph.
  const blocks: (string | string[])[] = [];
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    const last = blocks[blocks.length - 1];
    if (!BULLET.test(line)) blocks.push(line.trim());
    else if (Array.isArray(last)) last.push(line.replace(BULLET, ""));
    else blocks.push([line.replace(BULLET, "")]);
  }
  return <div className="space-y-1.5">
    {blocks.map((block, index) => {
      if (Array.isArray(block)) return <ul key={index} className="list-disc space-y-0.5 pl-4">
        {block.map((item, key) => <li key={key}>{inline(item)}</li>)}
      </ul>;
      const heading = /^#+\s/.test(block) || (Array.isArray(blocks[index + 1]) && block.length < 60);
      return <p key={index} className={cn(heading && "pt-1 font-semibold")}>{inline(block.replace(/^#+\s*/, ""))}</p>;
    })}
  </div>;
}

const SIZE = 48;
const MARGIN = 8;
const POS_KEY = "risk-copilot-position";
type Position = { x: number; y: number };

function clampPosition(p: Position): Position {
  return {
    x: Math.min(Math.max(MARGIN, p.x), Math.max(MARGIN, window.innerWidth - SIZE - MARGIN)),
    y: Math.min(Math.max(MARGIN, p.y), Math.max(MARGIN, window.innerHeight - SIZE - MARGIN)),
  };
}

function initialPosition(): Position {
  try {
    const saved = JSON.parse(localStorage.getItem(POS_KEY) ?? "null") as Position | null;
    if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y)) return clampPosition(saved);
  } catch { /* fall through to default */ }
  return clampPosition({ x: window.innerWidth - SIZE - 16, y: window.innerHeight - SIZE - 16 });
}

export function RiskCopilotWidget() {
  const { counterpartyId, counterparties } = useAppState();
  const [open, setOpen] = useState(false);
  const [targetId, setTargetId] = useState(counterpartyId);
  const [question, setQuestion] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [position, setPosition] = useState<Position>(initialPosition);
  const drag = useRef<{ dx: number; dy: number; startX: number; startY: number; moved: boolean } | null>(null);

  useEffect(() => {
    const onResize = () => setPosition((current) => clampPosition(current));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  function onPointerDown(event: PointerEvent<HTMLButtonElement>) {
    drag.current = { dx: event.clientX - position.x, dy: event.clientY - position.y, startX: event.clientX, startY: event.clientY, moved: false };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function onPointerMove(event: PointerEvent<HTMLButtonElement>) {
    const d = drag.current;
    if (!d) return;
    if (!d.moved && Math.hypot(event.clientX - d.startX, event.clientY - d.startY) < 5) return;
    d.moved = true;
    setPosition(clampPosition({ x: event.clientX - d.dx, y: event.clientY - d.dy }));
  }

  function onPointerUp() {
    if (drag.current?.moved) {
      try { localStorage.setItem(POS_KEY, JSON.stringify(position)); } catch { /* storage unavailable */ }
    }
  }

  function onToggleClick() {
    // A drag ends with a click event; ignore it so moving the bubble doesn't toggle the panel.
    if (drag.current?.moved) { drag.current = null; return; }
    drag.current = null;
    setOpen((value) => !value);
  }

  // Follow the app-wide selection when it changes; the copilot can still target a different counterparty.
  useEffect(() => setTargetId(counterpartyId), [counterpartyId]);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [messages, open]);

  if (counterparties.length === 0) return null;

  const target = counterparties.find((c) => c.id === targetId) ?? counterparties.find((c) => c.id === counterpartyId) ?? counterparties[0]!;

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    const prompt = question.trim();
    if (!prompt || busy) return;
    setQuestion("");
    setBusy(true);
    setMessages((current) => [...current, { question: prompt, counterparty: target.name }]);
    try {
      const reply = await askRiskCopilot(prompt, target.id);
      setMessages((current) => current.map((item, index) => index === current.length - 1 ? { ...item, reply } : item));
    } catch (error) {
      setMessages((current) => current.map((item, index) => index === current.length - 1
        ? { ...item, error: error instanceof Error ? error.message : "Request failed." } : item));
    } finally {
      setBusy(false);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submit();
    } else if (event.key === "Escape") {
      setOpen(false);
    }
  }

  const onRight = position.x + SIZE / 2 > window.innerWidth / 2;
  const onBottom = position.y + SIZE / 2 > window.innerHeight / 2;

  return <div className="fixed z-50" style={{ left: position.x, top: position.y, width: SIZE, height: SIZE }}>
    {open && <section role="dialog" aria-label="Risk Copilot"
      className={cn("absolute flex h-[min(600px,calc(100vh-6rem))] w-[min(420px,calc(100vw-2rem))] flex-col overflow-hidden rounded-lg border bg-surface shadow-2xl",
        onBottom ? "bottom-full mb-3" : "top-full mt-3", onRight ? "right-0" : "left-0")}>
      <header className="flex items-center justify-between gap-2 border-b bg-nav px-4 py-3 text-nav-foreground">
        <p className="text-sm font-semibold">Risk Copilot</p>
        <div className="flex shrink-0 items-center gap-1">
          {messages.length > 0 && <button type="button" aria-label="Clear conversation" disabled={busy} onClick={() => setMessages([])}
            className="rounded p-1.5 text-nav-muted hover:bg-nav-elevated hover:text-nav-foreground disabled:opacity-50"><Trash2 className="size-4" /></button>}
          <button type="button" aria-label="Minimize Risk Copilot" onClick={() => setOpen(false)}
            className="rounded p-1.5 text-nav-muted hover:bg-nav-elevated hover:text-nav-foreground"><Minus className="size-4" /></button>
        </div>
      </header>
      <div className="flex items-center gap-2 border-b px-4 py-2">
        <span className="shrink-0 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Counterparty</span>
        <Select value={target.id} onValueChange={setTargetId} disabled={busy}>
          <SelectTrigger aria-label="Counterparty to ask about" className="h-8 min-w-0 flex-1 text-xs"><SelectValue /></SelectTrigger>
          <SelectContent>
            {counterparties.map((c) => <SelectItem key={c.id} value={c.id} className="text-xs">{c.name}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>
      <div ref={scrollRef} className="flex-1 space-y-4 overflow-y-auto p-4" aria-live="polite">
        {messages.length === 0 && <div className="space-y-2 text-sm text-muted-foreground">
          <p>Ask about {target.name}, or pick another counterparty above. Answers use synthetic PostgreSQL records and available graph connections.</p>
          <p>Try “What is the risk score and exposure?”</p>
          <p>Or “Which entities are connected to this counterparty?”</p>
        </div>}
        {messages.map((message, index) => <div key={index} className="space-y-2">
          <div className="ml-auto w-fit max-w-[85%] rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground">
            <p className="text-[10px] font-semibold uppercase tracking-wider opacity-75">{message.counterparty}</p>
            {message.question}
          </div>
          <div className="max-w-[92%] rounded-lg border bg-background px-3 py-2 text-sm">
            {message.reply ? <FormattedAnswer text={message.reply.answer} />
              : <p className={cn(message.error && "text-destructive")}>{message.error ?? "Retrieving records…"}</p>}
            {message.reply && <div className="mt-2 space-y-1 border-t pt-2 text-xs text-muted-foreground">
              {message.reply.limitations.map((item) => <p key={item}>{item}</p>)}
              <p className="font-semibold text-foreground">Citations</p>
              {message.reply.sources.length === 0 && <p>No source records retrieved.</p>}
              {message.reply.sources.map((source) => <p key={`${source.store}-${source.label}-${source.id}`}>{source.store} · {source.label} · {source.id}</p>)}
            </div>}
          </div>
        </div>)}
      </div>
      <form onSubmit={(event) => void submit(event)} className="flex items-end gap-2 border-t p-3">
        <Textarea ref={inputRef} aria-label="Ask Risk Copilot" placeholder={`Ask about ${target.name}…`} maxLength={1000}
          value={question} onChange={(event) => setQuestion(event.target.value)} onKeyDown={onKeyDown} className="max-h-32 min-h-10 flex-1 resize-none" rows={2} />
        <Button type="submit" size="icon" aria-label={busy ? "Searching" : "Send"} disabled={!question.trim() || busy}><Send className="size-4" /></Button>
      </form>
    </section>}
    <button type="button" onClick={onToggleClick} onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp}
      aria-expanded={open} aria-label={open ? "Close Risk Copilot" : "Open Risk Copilot"} title="Risk Copilot (drag to move)"
      className={cn("group absolute top-0 flex h-12 cursor-grab touch-none select-none items-center gap-2 overflow-hidden rounded-full bg-primary text-sm font-semibold text-primary-foreground shadow-lg transition-[width] duration-200 active:cursor-grabbing",
        "w-12 hover:w-40", onRight ? "right-0 flex-row-reverse" : "left-0",
        open && "bg-nav text-nav-foreground ring-1 ring-nav-border")}>
      <span className="relative grid size-12 shrink-0 place-items-center">
        <Bot className="size-6" />
        {busy && !open && <span className="absolute right-2.5 top-2.5 size-2 animate-pulse rounded-full bg-primary-foreground" />}
      </span>
      <span className="whitespace-nowrap opacity-0 transition-opacity group-hover:opacity-100">Risk Copilot</span>
    </button>
  </div>;
}
