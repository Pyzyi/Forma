// Safe, tiny Markdown subset for model output. Produces a token tree that is
// rendered by Svelte as text nodes – no HTML string is ever injected (XSS-safe).

export type Inline = { t: "text" | "strong" | "em" | "code"; v: string };
export type Block =
  | { t: "p"; c: Inline[] }
  | { t: "h"; c: Inline[] }
  | { t: "ul"; items: Inline[][] }
  | { t: "ol"; items: Inline[][] };

export function inline(src: string): Inline[] {
  const out: Inline[] = [];
  const re = /(\*\*[^*]+\*\*|__[^_]+__|`[^`]+`|\*[^*\s][^*]*\*|_[^_\s][^_]*_)/g;
  let last = 0;
  for (const m of src.matchAll(re)) {
    const idx = m.index ?? 0;
    if (idx > last) out.push({ t: "text", v: src.slice(last, idx) });
    const tok = m[0];
    if (tok.startsWith("**") || tok.startsWith("__")) out.push({ t: "strong", v: tok.slice(2, -2) });
    else if (tok.startsWith("`")) out.push({ t: "code", v: tok.slice(1, -1) });
    else out.push({ t: "em", v: tok.slice(1, -1) });
    last = idx + tok.length;
  }
  if (last < src.length) out.push({ t: "text", v: src.slice(last) });
  return out;
}

export function parse(src: string): Block[] {
  const blocks: Block[] = [];
  let para: string[] = [];
  const flush = () => {
    if (para.length) blocks.push({ t: "p", c: inline(para.join(" ")) });
    para = [];
  };
  for (const rawLine of src.replace(/\r/g, "").split("\n")) {
    const line = rawLine.trimEnd();
    const trimmed = line.trim();
    if (!trimmed) {
      flush();
      continue;
    }
    const heading = /^#{1,6}\s+(.*)$/.exec(trimmed);
    const bullet = /^[-*•]\s+(.*)$/.exec(trimmed);
    const numbered = /^\d+[.)]\s+(.*)$/.exec(trimmed);
    if (heading) {
      flush();
      blocks.push({ t: "h", c: inline(heading[1]) });
    } else if (bullet || numbered) {
      flush();
      const kind = bullet ? "ul" : "ol";
      const content = inline((bullet ?? numbered)![1]);
      const prev = blocks[blocks.length - 1];
      if (prev && prev.t === kind) prev.items.push(content);
      else blocks.push({ t: kind, items: [content] } as Block);
    } else {
      para.push(trimmed);
    }
  }
  flush();
  return blocks;
}
