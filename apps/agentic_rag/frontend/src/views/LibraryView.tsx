import { useRef, useState } from "react";
import { FileText, Globe, FolderGit2, Upload } from "lucide-react";
import { ingestRepo, ingestUrl, uploadPdf } from "../api";
import { Notice, SegmentedControl, formatBytes, formatNumber } from "../components/ui";
import type { CollectionsResponse } from "../types";

type SourceType = "pdf" | "web" | "repo";
type IngestNotice = { tone: "success" | "error"; message: string } | null;

const SOURCE_OPTIONS: Array<{ value: SourceType; label: string }> = [
  { value: "pdf", label: "PDF" },
  { value: "web", label: "Web" },
  { value: "repo", label: "Repository" },
];

export function LibraryView({
  collections,
  onRefreshCollections,
}: {
  collections?: CollectionsResponse;
  onRefreshCollections: () => Promise<void> | void;
}) {
  const [sourceType, setSourceType] = useState<SourceType>("pdf");
  const [pdfFile, setPdfFile] = useState<File | null>(null);
  const [url, setUrl] = useState("");
  const [repoPath, setRepoPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<IngestNotice>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const canSubmit =
    !busy &&
    ((sourceType === "pdf" && pdfFile !== null) ||
      (sourceType === "web" && url.trim().length > 0) ||
      (sourceType === "repo" && repoPath.trim().length > 0));

  const resetInput = () => {
    if (sourceType === "pdf") {
      setPdfFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    } else if (sourceType === "web") {
      setUrl("");
    } else {
      setRepoPath("");
    }
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    setNotice(null);
    try {
      if (sourceType === "pdf" && pdfFile) {
        const result = await uploadPdf(pdfFile);
        const details = [
          result.message,
          result.chunks_processed !== undefined ? `${result.chunks_processed} chunks` : null,
          result.document_id ? `document ${result.document_id}` : null,
        ]
          .filter(Boolean)
          .join(" · ");
        setNotice({ tone: "success", message: details });
      } else if (sourceType === "web") {
        const result = await ingestUrl(url.trim());
        setNotice({ tone: "success", message: result.message });
      } else {
        const result = await ingestRepo(repoPath.trim());
        setNotice({
          tone: "success",
          message: result.document_id
            ? `${result.message} · document ${result.document_id}`
            : result.message,
        });
      }
      resetInput();
      await onRefreshCollections();
    } catch (error) {
      setNotice({
        tone: "error",
        message: error instanceof Error ? error.message : String(error),
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="view-stack">
      <header className="page-header">
        <div>
          <h1 className="page-title">Library</h1>
          <p className="page-subtitle">
            Add PDFs, web pages and repositories to the knowledge base
          </p>
        </div>
      </header>

      <div className="library-layout">
        <section className="panel ingest-panel">
          <header className="panel-header">
            <div>
              <h2 className="panel-title">Add source</h2>
              <p className="panel-subtitle">Content is chunked and embedded into its collection</p>
            </div>
          </header>

          <SegmentedControl
            label="Source type"
            value={sourceType}
            options={SOURCE_OPTIONS}
            onChange={(value) => {
              setSourceType(value);
              setNotice(null);
            }}
          />

          <form className="ingest-form" onSubmit={handleSubmit}>
            {sourceType === "pdf" && (
              <div className="form-field">
                <span className="field-label">PDF file</span>
                <label className="dropzone" htmlFor="pdf-file">
                  <Upload size={18} strokeWidth={1.5} aria-hidden="true" />
                  <span className="dropzone-title">
                    {pdfFile ? pdfFile.name : "Choose a PDF to process"}
                  </span>
                  <span className="dropzone-meta mono">
                    {pdfFile ? formatBytes(pdfFile.size) : "Docling extracts and chunks the text"}
                  </span>
                  <input
                    id="pdf-file"
                    ref={fileInputRef}
                    type="file"
                    accept=".pdf,application/pdf"
                    onChange={(event) => {
                      setPdfFile(event.target.files?.[0] ?? null);
                      setNotice(null);
                    }}
                  />
                </label>
              </div>
            )}

            {sourceType === "web" && (
              <div className="form-field">
                <label className="field-label" htmlFor="web-url">
                  Web page URL
                </label>
                <div className="input-wrap">
                  <Globe size={16} strokeWidth={1.5} aria-hidden="true" />
                  <input
                    id="web-url"
                    type="url"
                    value={url}
                    onChange={(event) => {
                      setUrl(event.target.value);
                      setNotice(null);
                    }}
                    placeholder="https://example.com/article"
                  />
                </div>
                <p className="field-hint">
                  Trafilatura extracts the page text, then adds it to the Web collection
                </p>
              </div>
            )}

            {sourceType === "repo" && (
              <div className="form-field">
                <label className="field-label" htmlFor="repo-path">
                  Repository path or URL
                </label>
                <div className="input-wrap">
                  <FolderGit2 size={16} strokeWidth={1.5} aria-hidden="true" />
                  <input
                    id="repo-path"
                    type="text"
                    value={repoPath}
                    onChange={(event) => {
                      setRepoPath(event.target.value);
                      setNotice(null);
                    }}
                    placeholder="https://github.com/owner/repo"
                  />
                </div>
                <p className="field-hint">
                  gitingest reads the repository, then adds it to the Repository collection
                </p>
              </div>
            )}

            {notice && <Notice tone={notice.tone}>{notice.message}</Notice>}

            <div className="form-actions">
              <button type="submit" className="button button-primary" disabled={!canSubmit}>
                {busy
                  ? "Processing"
                  : sourceType === "pdf"
                    ? "Process PDF"
                    : sourceType === "web"
                      ? "Process URL"
                      : "Process repository"}
                {!busy && <FileText size={16} strokeWidth={1.5} />}
              </button>
            </div>
          </form>
        </section>

        <aside className="panel collections-panel">
          <header className="panel-header">
            <div>
              <h2 className="panel-title">Collections</h2>
              <p className="panel-subtitle">
                {collections ? collections.vector_store : "Loading storage status"}
              </p>
            </div>
          </header>
          {collections ? (
            <>
              <ul className="collection-list">
                {collections.collections.map((item) => (
                  <li key={item.key}>
                    <span>{item.name}</span>
                    <span className="mono tabular">{formatNumber(item.chunks)}</span>
                  </li>
                ))}
              </ul>
              <div className="collection-total">
                <span className="field-label">Total chunks</span>
                <span className="mono tabular">{formatNumber(collections.total_chunks)}</span>
              </div>
            </>
          ) : (
            <p className="empty-note">Collection counts are unavailable.</p>
          )}
        </aside>
      </div>
    </div>
  );
}
