import { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import "katex/dist/katex.min.css";
import { citationFromHref, linkCitations } from "../citations";
import { escapeCurrency } from "../text";

export function Markdown({
  children,
  citations = 0,
  activeCitation = null,
  onCitation,
}: {
  children: string;
  /** Number of sources the [n] markers may point to; 0 leaves markers as text. */
  citations?: number;
  activeCitation?: number | null;
  onCitation?: (index: number | null) => void;
}) {
  const source = useMemo(
    () => linkCitations(escapeCurrency(children), citations),
    [children, citations]
  );
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          a: ({ node: _node, href, ...props }) => {
            const index = citationFromHref(href);
            if (index === null) {
              return <a {...props} href={href} target="_blank" rel="noreferrer" />;
            }
            return (
              <button
                type="button"
                className={`cite ${activeCitation === index ? "is-active" : ""}`}
                aria-label={`Source ${index + 1}`}
                onMouseEnter={() => onCitation?.(index)}
                onMouseLeave={() => onCitation?.(null)}
                onFocus={() => onCitation?.(index)}
                onBlur={() => onCitation?.(null)}
                onClick={() => onCitation?.(index)}
              >
                {index + 1}
              </button>
            );
          },
        }}
      >
        {source}
      </ReactMarkdown>
    </div>
  );
}
