import { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { citationFromHref, linkCitations } from "../citations";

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
  const source = useMemo(() => linkCitations(children, citations), [children, citations]);
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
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
