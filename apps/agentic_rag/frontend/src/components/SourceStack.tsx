import { useEffect, useRef, useState } from "react";
import type { CollectionCount, SourceChunk } from "../types";
import { formatNumber } from "./ui";

function metadataString(metadata: Record<string, unknown> | undefined, key: string): string | null {
  if (!metadata) return null;
  const value = metadata[key];
  return typeof value === "string" && value.trim() ? value : null;
}

export function sourceName(chunk: SourceChunk): string {
  const metadata = chunk.metadata;
  return (
    metadataString(metadata, "source") ??
    metadataString(metadata, "title") ??
    metadataString(metadata, "repo_name") ??
    metadataString(metadata, "file_path") ??
    "Unknown source"
  );
}

function sourceMeta(chunk: SourceChunk): string {
  const metadata = chunk.metadata;
  const parts: string[] = [];
  if (Array.isArray(metadata?.page_numbers) && metadata.page_numbers.length > 0) {
    parts.push(`pages ${metadata.page_numbers.join(", ")}`);
  }
  if (typeof metadata?.chunk_index === "number") {
    parts.push(`chunk ${metadata.chunk_index}`);
  }
  if (chunk.collection) parts.push(chunk.collection);
  return parts.join(" · ");
}

function SourceItem({
  chunk,
  index,
  cited,
  showCited,
  active,
  onActive,
}: {
  chunk: SourceChunk;
  index: number;
  cited: boolean;
  showCited: boolean;
  active: boolean;
  onActive: (index: number | null) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const ref = useRef<HTMLLIElement>(null);
  const hovered = useRef(false);
  const meta = sourceMeta(chunk);

  // When a citation in the answer points here, scroll the inspector column (never the window,
  // which would move the citation out from under the pointer) until the source is visible.
  useEffect(() => {
    const item = ref.current;
    const column = item?.closest<HTMLElement>(".trace-column");
    if (!active || hovered.current || !item || !column) return;
    if (column.scrollHeight <= column.clientHeight) return;
    const top =
      item.getBoundingClientRect().top - column.getBoundingClientRect().top + column.scrollTop;
    const bottom = top + item.offsetHeight;
    if (top >= column.scrollTop && bottom <= column.scrollTop + column.clientHeight) return;
    column.scrollTo({
      top: Math.max(0, top - 16),
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    });
  }, [active]);

  return (
    <li
      ref={ref}
      className={`source-item ${active ? "is-active" : ""} ${showCited && !cited ? "is-uncited" : ""}`}
      onMouseEnter={() => {
        hovered.current = true;
        onActive(index);
      }}
      onMouseLeave={() => {
        hovered.current = false;
        onActive(null);
      }}
    >
      <div className="source-head">
        <span className="cite cite-static">{index + 1}</span>
        <span className="source-name" title={sourceName(chunk)}>
          {sourceName(chunk)}
        </span>
        {showCited && !cited && <span className="source-flag">Not cited</span>}
      </div>
      {chunk.score !== undefined && (
        <div className="source-score">
          <span className="score-track" aria-hidden="true">
            <span
              className="score-fill"
              style={{ width: `${Math.round(Math.min(1, Math.max(0, chunk.score)) * 100)}%` }}
            />
          </span>
          <span className="mono tabular">similarity {chunk.score.toFixed(2)}</span>
          {chunk.distance !== undefined && (
            <span className="mono tabular source-distance">
              distance {chunk.distance.toFixed(2)}
            </span>
          )}
        </div>
      )}
      {meta && <p className="source-meta mono">{meta}</p>}
      <p className={`source-snippet ${expanded ? "" : "clamp-4"}`}>{chunk.content}</p>
      {chunk.content.length > 220 && (
        <button
          type="button"
          className="text-button"
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? "Show less" : "Show more"}
        </button>
      )}
    </li>
  );
}

export function SourceStack({
  sources,
  collections,
  cited,
  activeSource = null,
  onActiveSource,
}: {
  sources: SourceChunk[];
  collections?: CollectionCount[];
  cited?: Set<number>;
  activeSource?: number | null;
  onActiveSource?: (index: number | null) => void;
}) {
  const citedCount = cited?.size ?? 0;
  return (
    <section className="panel source-panel" aria-label="Sources">
      <header className="panel-header">
        <div>
          <h2 className="panel-title">Sources</h2>
          <p className="panel-subtitle">
            {sources.length > 0
              ? citedCount > 0
                ? `${sources.length} retrieved · ${citedCount} cited in the answer`
                : `${sources.length} retrieved chunks`
              : "Indexed collections"}
          </p>
        </div>
      </header>

      {sources.length > 0 ? (
        <ol className="source-list">
          {sources.map((chunk, index) => (
            <SourceItem
              key={`${index}-${chunk.content.slice(0, 24)}`}
              chunk={chunk}
              index={index}
              cited={cited?.has(index) ?? false}
              showCited={citedCount > 0}
              active={activeSource === index}
              onActive={(value) => onActiveSource?.(value)}
            />
          ))}
        </ol>
      ) : collections && collections.length > 0 ? (
        <ul className="collection-list">
          {collections.map((collection) => (
            <li key={collection.key}>
              <span>{collection.name}</span>
              <span className="mono tabular">{formatNumber(collection.chunks)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="empty-note">Retrieved chunks appear here after a run</p>
      )}
    </section>
  );
}
