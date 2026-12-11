import type { FormulaCatalog, FormulaEntry, FormulaParameter } from "@/lib/api";

/** A number written in a formula expression. */
export const NUMBER = /(?<![A-Za-z_\d.])(?:\d+(?:\.\d*)?|\.\d+)/g;

export const customOf = (catalog: FormulaCatalog, formula: FormulaEntry) =>
  catalog.custom.find((c) => c.id.startsWith("rule.") ? formula.id === `rule:${c.name.toLowerCase()}` : formula.id.endsWith(`:${c.name.toLowerCase().replace(/ /g, "-")}`));

/** Which parameter each number of the saved expression stands for; equal values are matched in order of appearance, and a number
 *  written the same way again ("Strong below 80, Critical from 80") stands for the same parameter. */
export function ownersOf(formula: FormulaEntry, expression = formula.expression): (FormulaParameter | undefined)[] {
  const used = new Map<number, number>();
  const written = new Map<string, FormulaParameter>();
  return (expression.match(NUMBER) ?? []).map((n) => {
    const value = Number(n);
    const free = formula.parameters.filter((p) => !p.readOnly && p.value === value);
    const nth = used.get(value) ?? 0;
    if (nth >= free.length) return written.get(n);
    used.set(value, nth + 1);
    written.set(n, free[nth]!);
    return free[nth];
  });
}

const ARITY: Record<string, [number, number]> = { sqrt: [1, 1], square: [1, 1], abs: [1, 1], min: [1, 99], max: [1, 99], clip: [1, 3], ratio: [2, 2], log: [1, 2], exp: [1, 1], pow: [2, 2] };

/** Mirrors the backend's check of a custom expression so a mistake is shown while typing; returns the problem, or "" when it is fine.
 *  The backend still has the last word on save. */
export function checkExpression(text: string, known: Iterable<string>): string {
  const names = new Set(known);
  const tokens = text.match(/\s*(\d+(?:\.\d*)?|\.\d+|[A-Za-z_][A-Za-z0-9_]*|[-+*/^%(),]|\S)/g)?.map((t) => t.trim()) ?? [];
  if (tokens.length === 0) return "The expression is empty";
  let i = 0;
  let error = "";
  const fail = (m: string) => { error ||= m; };
  const peek = () => tokens[i];
  const sum = (): void => { term(); while (peek() === "+" || peek() === "-") { i++; term(); } };
  const term = (): void => { unary(); while (peek() === "*" || peek() === "/" || peek() === "%") { i++; unary(); } };
  const unary = (): void => { if (peek() === "+" || peek() === "-") { i++; unary(); } else power(); };
  const power = (): void => { atom(); if (peek() === "^") { i++; unary(); } };
  const atom = (): void => {
    const t = peek();
    if (t === undefined) return fail("The expression ends too early; something is missing after the last symbol");
    i++;
    if (/^(\d|\.\d)/.test(t)) return;
    if (t === "(") { sum(); if (peek() === ")") i++; else fail("A bracket is not closed"); return; }
    if (/^[A-Za-z_]/.test(t)) {
      if (peek() === "(") {
        const arity = ARITY[t];
        if (!arity) return fail(`'${t}' is not a function. Allowed: ${Object.keys(ARITY).join(", ")}`);
        i++;
        let count = 0;
        if (peek() !== ")") { do { if (count++ > 0) i++; sum(); } while (peek() === ","); }
        if (peek() === ")") i++; else fail("A bracket is not closed");
        if (count < arity[0] || count > arity[1]) fail(`Wrong number of values for ${t}`);
      } else if (!names.has(t)) fail(`Unknown name '${t}'`);
      return;
    }
    fail(t === ")" || t === "," ? `Unexpected '${t}'` : /^[-+*/^%]$/.test(t) ? `'${t}' needs a value before it` : `'${t}' is not allowed; use numbers, names, + - * / ^ % and brackets`);
  };
  sum();
  if (!error && i < tokens.length) fail(peek() === ")" ? "A closing bracket has no opening bracket" : `Unexpected '${peek()}'; an operator is missing`);
  return error;
}
