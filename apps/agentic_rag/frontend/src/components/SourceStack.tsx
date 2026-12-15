import { useState } from "react";
import type { CollectionCount, SourceChunk } from "../types";
import { formatNumber } from "./ui";

function metadataString(metadata: Record<string, unknown> | undefined, key: string): string | null {
  if (!metadata) return null;
  const value = metadata[key];
  return typeof value === "string" && value.trim() ? value : null;
}

function sourceName(chunk: SourceChunk): string {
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

function SourceItem({ chunk, index }: { chunk: SourceChunk; index: number }) {
  const [expanded, setExpanded] = useState(false);
  const meta = sourceMeta(chunk);
  return (
    <li className="source-item">
      <div className="source-head">
        <span className="source-index mono">{String(index + 1).padStart(2, "0")}</span>
        <span className="source-name" title={sourceName(chunk)}>
          {sourceName(chunk)}
        </span>
      </div>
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
}: {
  sources: SourceChunk[];
  collections?: CollectionCount[];
}) {
  return (
    <section className="panel source-panel" aria-label="Sources">
      <header className="panel-header">
        <div>
          <h2 className="panel-title">Sources</h2>
          <p className="panel-subtitle">
            {sources.length > 0 ? `${sources.length} retrieved chunks` : "Indexed collections"}
          </p>
        </div>
        {sources.length > 0 && <span className="panel-meta mono">{sources.length}</span>}
      </header>

      {sources.length > 0 ? (
        <ol className="source-list">
          {sources.map((chunk, index) => (
            <SourceItem
              key={`${index}-${chunk.content.slice(0, 24)}`}
              chunk={chunk}
              index={index}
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
        <p className="empty-note">Retrieved chunks appear here after a run.</p>
      )}
    </section>
  );
}
