const CODE = /(```[\s\S]*?```|`[^`\n]*`)/;
// $$...$$, or $...$ with no space inside the delimiters and no digit after them, so that
// "between $5 and $10" stays text.
// A dollar sign that is already escaped is left alone.
const MATH_OR_DOLLAR = /(?<!\\)(?:(\$\$[\s\S]+?\$\$|\$(?![\s$])(?:[^$\n]*[^\s$\\])?\$(?!\d))|\$)/g;

/** Escapes the dollar signs outside code that do not delimit math. */
export function escapeCurrency(markdown: string): string {
  return markdown
    .split(CODE)
    .map((segment, index) =>
      index % 2 === 1
        ? segment
        : segment.replace(MATH_OR_DOLLAR, (_match, math?: string) => math ?? "\\$")
    )
    .join("");
}

/** One-line plain text of a Markdown answer, for previews. */
export function plainText(markdown: string): string {
  return markdown
    .replace(/\\text\{([^{}]*)\}/g, "$1")
    .replace(/\\frac\{([^{}]*)\}\{([^{}]*)\}/g, "$1/$2")
    .replace(MATH_OR_DOLLAR, (match, math?: string) => (math ? math.replace(/\$/g, "") : match))
    .replace(/^\s*(?:#{1,6}|>)\s+/gm, "")
    .replace(/\*\*|`/g, "")
    .replace(/\s+/g, " ")
    .trim();
}
