import { useMemo, useState, type ReactNode } from "react";

/**
 * A small, safe Markdown renderer.
 *
 * Why not a library: model output is untrusted text. This builds React elements
 * directly — never `dangerouslySetInnerHTML` — so a stray `<script>` can only ever
 * be shown as characters. The subset covers what answers actually use: fenced code,
 * headings, lists, quotes, rules, bold/italic, inline code and links.
 */

type Block =
  | { kind: "code"; lang: string; body: string }
  | { kind: "heading"; level: number; text: string }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "quote"; text: string }
  | { kind: "rule" }
  | { kind: "paragraph"; text: string };

export function Markdown({ text, lang = "en" }: { text: string; lang?: "en" | "fa" }) {
  const blocks = useMemo(() => parseBlocks(text ?? ""), [text]);
  return <div className="md">{blocks.map((block, index) => renderBlock(block, index, lang))}</div>;
}

function parseBlocks(source: string): Block[] {
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let index = 0;

  while (index < lines.length) {
    const line = lines[index];

    if (line.trimStart().startsWith("```")) {
      const lang = line.trim().slice(3).trim();
      const body: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].trimStart().startsWith("```")) {
        body.push(lines[index]);
        index += 1;
      }
      index += 1; // closing fence
      blocks.push({ kind: "code", lang, body: body.join("\n") });
      continue;
    }

    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push({ kind: "heading", level: heading[1].length, text: heading[2] });
      index += 1;
      continue;
    }

    if (/^\s*([-*_])\s*\1\s*\1\s*$/.test(line)) {
      blocks.push({ kind: "rule" });
      index += 1;
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      const quoted: string[] = [];
      while (index < lines.length && /^\s*>\s?/.test(lines[index])) {
        quoted.push(lines[index].replace(/^\s*>\s?/, ""));
        index += 1;
      }
      blocks.push({ kind: "quote", text: quoted.join("\n") });
      continue;
    }

    const bullet = /^\s*[-*+]\s+/;
    const numbered = /^\s*\d+[.)]\s+/;
    if (bullet.test(line) || numbered.test(line)) {
      const ordered = numbered.test(line);
      const pattern = ordered ? numbered : bullet;
      const items: string[] = [];
      while (index < lines.length && pattern.test(lines[index])) {
        let item = lines[index].replace(pattern, "");
        index += 1;
        // Continuation lines belong to the item.
        while (
          index < lines.length &&
          lines[index].trim() !== "" &&
          !pattern.test(lines[index]) &&
          !lines[index].trimStart().startsWith("```")
        ) {
          item += " " + lines[index].trim();
          index += 1;
        }
        items.push(item);
      }
      blocks.push({ kind: "list", ordered, items });
      continue;
    }

    if (line.trim() === "") {
      index += 1;
      continue;
    }

    const paragraph: string[] = [];
    while (
      index < lines.length &&
      lines[index].trim() !== "" &&
      !/^\s*(#{1,4}\s|[-*+]\s|\d+[.)]\s|>|```)/.test(lines[index])
    ) {
      paragraph.push(lines[index].trim());
      index += 1;
    }
    if (paragraph.length) blocks.push({ kind: "paragraph", text: paragraph.join(" ") });
    else index += 1;
  }
  return blocks;
}

function renderBlock(block: Block, key: number, lang: "en" | "fa"): ReactNode {
  switch (block.kind) {
    case "code":
      return <CodeBlock key={key} lang={block.lang} body={block.body} uiLang={lang} />;
    case "heading": {
      const Tag = (`h${Math.min(4, block.level + 1)}` as unknown) as "h2";
      return <Tag key={key} className="md-h">{inline(block.text)}</Tag>;
    }
    case "list":
      return block.ordered ? (
        <ol key={key} className="md-list">
          {block.items.map((item, i) => (
            <li key={i}>{inline(item)}</li>
          ))}
        </ol>
      ) : (
        <ul key={key} className="md-list">
          {block.items.map((item, i) => (
            <li key={i}>{inline(item)}</li>
          ))}
        </ul>
      );
    case "quote":
      return (
        <blockquote key={key} className="md-quote">
          {inline(block.text)}
        </blockquote>
      );
    case "rule":
      return <hr key={key} className="md-rule" />;
    default:
      return (
        <p key={key} className="md-p">
          {inline(block.text)}
        </p>
      );
  }
}

/** Inline spans: code, bold, italic, links. */
function inline(text: string): ReactNode[] {
  const pattern = /(`[^`]+`)|(\*\*[^*]+\*\*)|(__[^_]+__)|(\*[^*\n]+\*)|(_[^_\n]+_)|(\[[^\]]+\]\([^)]+\))/g;
  const nodes: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  let key = 0;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    if (token.startsWith("`")) {
      nodes.push(<code key={key++} className="md-code">{token.slice(1, -1)}</code>);
    } else if (token.startsWith("**") || token.startsWith("__")) {
      nodes.push(<strong key={key++}>{token.slice(2, -2)}</strong>);
    } else if (token.startsWith("*") || token.startsWith("_")) {
      nodes.push(<em key={key++}>{token.slice(1, -1)}</em>);
    } else {
      const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(token);
      if (link) {
        const href = link[2];
        const safe = /^(https?:\/\/|mailto:)/i.test(href) ? href : "#";
        nodes.push(
          <a key={key++} href={safe} target="_blank" rel="noreferrer noopener">
            {link[1]}
          </a>,
        );
      } else {
        nodes.push(token);
      }
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function CodeBlock({ lang, body, uiLang }: { lang: string; body: string; uiLang: "en" | "fa" }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="md-pre">
      <div className="md-pre-head">
        <span>{lang || "code"}</span>
        <button
          onClick={() => {
            void navigator.clipboard?.writeText(body);
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1400);
          }}
        >
          {copied ? (uiLang === "fa" ? "کپی شد" : "Copied") : uiLang === "fa" ? "کپی" : "Copy"}
        </button>
      </div>
      <pre>
        <code>{body}</code>
      </pre>
    </div>
  );
}
