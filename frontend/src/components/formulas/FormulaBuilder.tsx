import { useMemo, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import type { FormulaName } from "@/lib/api";

const OPERATORS: { label: string; insert: string; title: string }[] = [
  { label: "+", insert: " + ", title: "Add" },
  { label: "−", insert: " - ", title: "Subtract" },
  { label: "×", insert: " * ", title: "Multiply" },
  { label: "÷", insert: " / ", title: "Divide" },
  { label: "xʸ", insert: "^", title: "Power (x^2 squares, x^0.5 is a square root)" },
  { label: "x²", insert: "square(", title: "Square" },
  { label: "√", insert: "sqrt(", title: "Square root" },
  { label: "( )", insert: "(", title: "Brackets" },
  { label: "|x|", insert: "abs(", title: "Absolute value" },
  { label: "min", insert: "min(", title: "Smaller of two values: min(a, b)" },
  { label: "max", insert: "max(", title: "Larger of two values: max(a, b)" },
  { label: "clip", insert: "clip(", title: "Limit to 0–100" },
  { label: "ln", insert: "log(", title: "Natural logarithm" },
  { label: ",", insert: ", ", title: "Separator between function arguments" },
];
const FUNCTIONS = ["sqrt", "square", "abs", "min", "max", "clip", "log"];
const WORD = /[A-Za-z_][A-Za-z_0-9]*$/;

interface Props {
  value: string;
  defaultValue: string;
  names: FormulaName[];
  dirty: boolean;
  onChange: (value: string) => void;
}

export function FormulaBuilder({ value, defaultValue, names, dirty, onChange }: Props) {
  const input = useRef<HTMLTextAreaElement>(null);
  const [caret, setCaret] = useState(value.length);
  const [focused, setFocused] = useState(false);
  const [highlight, setHighlight] = useState(0);

  const word = WORD.exec(value.slice(0, caret))?.[0] ?? "";
  const suggestions = useMemo(() => {
    if (!word) return [];
    const w = word.toLowerCase();
    const q = w.replace(/_/g, " ");
    return names
      .map((n) => {
        const label = n.label.toLowerCase();
        const rank = n.name.startsWith(w) ? 0 : label.startsWith(q) ? 1 : n.name.includes(w) || label.includes(q) ? 2 : -1;
        return { n, rank };
      })
      .filter((r) => r.rank >= 0 && r.n.name !== w)
      .sort((a, b) => a.rank - b.rank || a.n.name.localeCompare(b.n.name))
      .slice(0, 8)
      .map((r) => r.n);
  }, [word, names]);
  const open = focused && suggestions.length > 0;

  const replace = (from: number, to: number, text: string, cursorOffset = text.length) => {
    onChange(value.slice(0, from) + text + value.slice(to));
    const position = from + cursorOffset;
    setCaret(position);
    setHighlight(0);
    requestAnimationFrame(() => {
      input.current?.focus();
      input.current?.setSelectionRange(position, position);
    });
  };
  const insert = (text: string) => {
    const start = input.current?.selectionStart ?? value.length;
    const end = input.current?.selectionEnd ?? value.length;
    replace(start, end, text.endsWith("(") ? `${text})` : text, text.length);
  };
  const choose = (name: string) => replace(caret - word.length, caret, name);

  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (open && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      setHighlight((h) => (h + (e.key === "ArrowDown" ? 1 : suggestions.length - 1)) % suggestions.length);
    } else if (open && (e.key === "Enter" || e.key === "Tab")) {
      e.preventDefault();
      choose(suggestions[highlight]!.name);
    } else if (e.key === "Enter") e.preventDefault();
    else if (e.key === "Escape") setFocused(false);
  };

  const known = new Set(names.map((n) => n.name));
  const unknown = [...new Set((value.match(/[A-Za-z_][A-Za-z_0-9]*/g) ?? []).filter((t) => !known.has(t) && !FUNCTIONS.includes(t)))];

  return (
    <div className="mt-3 space-y-2 text-xs">
      <div className="flex flex-wrap gap-1" role="toolbar" aria-label="Operations">
        {OPERATORS.map((op) => (
          <button key={op.label} type="button" title={op.title} onMouseDown={(e) => e.preventDefault()} onClick={() => insert(op.insert)}
            className="num h-8 min-w-9 rounded-md border border-border px-2 text-sm hover:bg-surface-muted">{op.label}</button>
        ))}
      </div>
      <div className="relative">
        <textarea
          ref={input}
          rows={2}
          value={value}
          spellCheck={false}
          aria-label="Formula"
          placeholder="Type a formula, e.g. 0.5 * standalone + 0.3 * network + 0.2 * sqrt(event)"
          onChange={(e) => { onChange(e.target.value); setCaret(e.target.selectionStart); setHighlight(0); }}
          onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
          onKeyDown={onKeyDown}
          onFocus={() => setFocused(true)}
          onBlur={() => setFocused(false)}
          className={cn("num w-full rounded-md border bg-transparent px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring", dirty ? "border-primary" : "border-input")}
        />
        {open && (
          <ul role="listbox" className="absolute z-20 mt-1 max-h-60 w-full max-w-md overflow-auto rounded-md border border-border bg-background shadow-md">
            {suggestions.map((s, i) => (
              <li key={s.id} role="option" aria-selected={i === highlight}
                onMouseDown={(e) => { e.preventDefault(); choose(s.name); }}
                className={cn("flex cursor-pointer items-center justify-between gap-3 px-3 py-1.5", i === highlight && "bg-surface-muted")}>
                <span><span className="num font-medium">{s.name}</span> <span className="text-muted-foreground">{s.label}</span></span>
                <span className="text-muted-foreground">{s.group}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      {unknown.length > 0 && <p role="alert" className="text-destructive">Unknown name: {unknown.join(", ")}</p>}
      <p className="text-muted-foreground">
        Start typing a name (for example “stan”) to pick a score or variable. The result is limited to 0–100.
        <button type="button" onClick={() => onChange(defaultValue)} className="ml-2 font-medium text-primary hover:underline">Use default formula</button>
      </p>
      <p className="num text-muted-foreground">Default: {defaultValue}</p>
    </div>
  );
}
