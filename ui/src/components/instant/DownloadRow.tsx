// Downloads: the interactive export, the notebook that reproduces it, and the
// Markdown when the run has one. Share is disabled until saved reports exist
// (PR-13: report-level links, private by default, 1.7-INSTANT-ANALYSIS.md §4.5).
export const SHARE_PENDING_TITLE = "Sharing arrives with saved reports";

import { useState, type MouseEvent } from "react";
import { backendApi } from "@/lib/api/backendApi";

// A plain link cannot carry the bearer token, so a backend path is fetched with
// it and saved from a Blob; an absolute URL (a signed link) is left to the browser.
async function save(url: string, filename: string) {
  const blob = await backendApi.getInstantFile(url);
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(href);
}

const LINK_CLASS =
  "rounded-lg border border-secondary bg-primary px-3 py-2 text-sm font-medium text-primary transition-colors hover:bg-primary_hover";

export function DownloadRow({
  exportUrl,
  notebookUrl,
  markdownUrl,
}: {
  exportUrl?: string;
  notebookUrl?: string;
  markdownUrl?: string;
}) {
  const [failed, setFailed] = useState(false);
  const onDownload = (url: string, filename: string) => (e: MouseEvent) => {
    if (/^https?:\/\//i.test(url)) return;
    e.preventDefault();
    setFailed(false);
    save(url, filename).catch(() => setFailed(true));
  };
  return (
    <nav aria-label="Downloads" className="flex flex-wrap gap-2" data-testid="instant-downloads">
      {exportUrl ? (
        <a
          href={exportUrl}
          download
          onClick={onDownload(exportUrl, "avaloka-report.html")}
          className={LINK_CLASS}
          data-testid="instant-download-html"
        >
          Interactive report (.html)
        </a>
      ) : null}
      {notebookUrl ? (
        <a
          href={notebookUrl}
          download
          onClick={onDownload(notebookUrl, "avaloka-report.ipynb")}
          className={LINK_CLASS}
          data-testid="instant-download-ipynb"
        >
          Notebook (.ipynb)
        </a>
      ) : null}
      {markdownUrl ? (
        <a
          href={markdownUrl}
          download
          onClick={onDownload(markdownUrl, "avaloka-report.md")}
          className={LINK_CLASS}
          data-testid="instant-download-md"
        >
          Markdown (.md)
        </a>
      ) : null}
      <button
        type="button"
        disabled
        title={SHARE_PENDING_TITLE}
        aria-label="Share"
        className="rounded-lg border border-secondary px-3 py-2 text-sm font-medium text-tertiary disabled:cursor-not-allowed disabled:opacity-60"
        data-testid="instant-share"
      >
        Share
      </button>
      {failed ? (
        <p role="alert" className="w-full text-sm text-error-primary">
          The download did not start. Try again.
        </p>
      ) : null}
    </nav>
  );
}
