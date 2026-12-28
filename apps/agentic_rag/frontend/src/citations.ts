// The synthesizer cites the n-th chunk it was sent as [n] (or [1, 3]); chunks are sent in the
// order of RunState.sources, so [n] maps to sources[n - 1].

const CITATION = /\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\](?![(:])/g;
const CODE = /(```[\s\S]*?```|`[^`\n]*`)/;

function numbersIn(group: string, count: number): number[] {
  return group
    .split(",")
    .map((part) => Number(part.trim()))
    .filter((n) => Number.isInteger(n) && n >= 1 && n <= count);
}

/** Rewrites [n] markers outside code into `#cite-n` links the Markdown renderer turns into chips. */
export function linkCitations(answer: string, count: number): string {
  if (count === 0) return answer;
  return answer
    .split(CODE)
    .map((segment, index) =>
      index % 2 === 1
        ? segment
        : segment.replace(CITATION, (match, group: string) => {
            const numbers = numbersIn(group, count);
            return numbers.length ? numbers.map((n) => `[${n}](#cite-${n})`).join("") : match;
          })
    )
    .join("");
}

/** Zero-based indexes of the sources the answer cites. */
export function citedSources(answer: string, count: number): Set<number> {
  const cited = new Set<number>();
  if (count === 0) return cited;
  answer.split(CODE).forEach((segment, index) => {
    if (index % 2 === 1) return;
    for (const match of segment.matchAll(CITATION)) {
      for (const n of numbersIn(match[1], count)) cited.add(n - 1);
    }
  });
  return cited;
}

export function citationFromHref(href?: string): number | null {
  const match = href ? /^#cite-(\d+)$/.exec(href) : null;
  return match ? Number(match[1]) - 1 : null;
}
