import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Copy, Download, BookOpen, FileText } from "lucide-react";
import { motion } from "framer-motion";
import { getExportUrl, safeUrl } from "@/lib/api";

interface ReportViewerProps {
  report: string;
  isGenerating: boolean;
  statusMessage?: string;
  hasError?: boolean;
  reportData?: any;
  sessionId?: string | null;
}

export default function ReportViewer({ report, isGenerating, statusMessage, hasError, reportData, sessionId }: ReportViewerProps) {
  const handleCopy = () => {
    navigator.clipboard.writeText(report);
  };

  const handleDownloadMD = () => {
    const blob = new Blob([report], { type: "text/markdown" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "research-report.md";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const handleDownloadJSON = () => {
    const data = JSON.stringify(reportData || { report }, null, 2);
    const blob = new Blob([data], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "research-package.json";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  const triggerServerExport = (format: "pdf" | "docx" | "csv" | "bibtex") => {
    if (!sessionId) return;
    const a = document.createElement("a");
    a.href = getExportUrl(sessionId, format);
    a.download = `research-report.${format === "bibtex" ? "bib" : format}`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };

  if (isGenerating && !report) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 space-y-6">
        <div className="relative flex items-center justify-center w-24 h-24">
          <motion.div
            animate={{ rotate: 360 }}
            transition={{ repeat: Infinity, duration: 8, ease: "linear" }}
            className="absolute inset-0 rounded-full border border-dashed border-white/20"
          />
          <motion.div
            animate={{ rotate: -360 }}
            transition={{ repeat: Infinity, duration: 4, ease: "linear" }}
            className="absolute inset-2 rounded-full border-t-2 border-r-2 border-red-600/50"
          />
          <BookOpen className="w-8 h-8 text-red-600" />
        </div>
        <div className="text-center space-y-2">
          <h3 className="text-xl font-medium text-white/90 tracking-tight">Synthesizing Intelligence</h3>
          <p className="text-sm text-white/40 animate-pulse">{statusMessage || "Planning research strategy..."}</p>
        </div>
      </div>
    );
  }

  if (hasError) {
    const sourcesFound = reportData?.metrics?.sources_found ?? reportData?.sources?.sources?.length ?? 0;
    const docsExtracted = reportData?.metrics?.documents_extracted ?? reportData?.extraction?.total_successful ?? 0;
    const claimsVerified = reportData?.metrics?.claims_verified ?? reportData?.claims?.verified_claims?.length ?? 0;
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-red-400">
        <div className="w-16 h-16 rounded-full bg-red-500/10 flex items-center justify-center mb-6">
          <BookOpen className="w-8 h-8 opacity-50" />
        </div>
        <h3 className="text-xl font-medium mb-2">Research Failed</h3>
        <div className="text-sm text-red-400/70 max-w-md text-center mb-6">
          <p className="font-semibold mb-1">Failure Reason:</p>
          <p>{report || statusMessage || "Insufficient evidence to generate report."}</p>
          <p className="mt-4 font-semibold mb-1">Recommended Actions:</p>
          <p>Broaden your search query or verify configured provider connectivity.</p>
        </div>

        {reportData && (
          <div className="flex gap-4 mt-2">
            <div className="bg-red-950/30 px-6 py-3 rounded-lg border border-red-900/50 text-center">
              <div className="text-[10px] uppercase opacity-70 tracking-wider mb-1">Sources Found</div>
              <div className="text-xl font-semibold text-white/90">{sourcesFound}</div>
            </div>
            <div className="bg-red-950/30 px-6 py-3 rounded-lg border border-red-900/50 text-center">
              <div className="text-[10px] uppercase opacity-70 tracking-wider mb-1">Extracted Docs</div>
              <div className="text-xl font-semibold text-white/90">{docsExtracted}</div>
            </div>
            <div className="bg-red-950/30 px-6 py-3 rounded-lg border border-red-900/50 text-center">
              <div className="text-[10px] uppercase opacity-70 tracking-wider mb-1">Verified Claims</div>
              <div className="text-xl font-semibold text-white/90">{claimsVerified}</div>
            </div>
          </div>
        )}
      </div>
    );
  }

  if (!report) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/20">
        <BookOpen className="w-12 h-12 mb-4 opacity-20" />
        <p>Awaiting report generation.</p>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full bg-[#09090B] relative">
      <div className="flex flex-wrap justify-between items-center gap-2 p-4 border-b border-white/5 bg-[#111113]/50 backdrop-blur-md z-10 flex-none">
        <div className="flex items-center space-x-2">
          <BookOpen className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Final Document</h3>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <button onClick={handleCopy} className="flex items-center px-2.5 py-1.5 rounded-md hover:bg-white/5 text-white/60 hover:text-white transition-colors text-xs font-medium border border-transparent hover:border-white/10">
            <Copy className="w-3.5 h-3.5 mr-1.5" />
            Copy
          </button>
          <button onClick={handleDownloadJSON} className="flex items-center px-2.5 py-1.5 rounded-md hover:bg-white/5 text-white/60 hover:text-white transition-colors text-xs font-medium border border-transparent hover:border-white/10">
            <Download className="w-3.5 h-3.5 mr-1.5" />
            JSON
          </button>
          <button onClick={handleDownloadMD} className="flex items-center px-2.5 py-1.5 rounded-md hover:bg-white/5 text-white/60 hover:text-white transition-colors text-xs font-medium border border-transparent hover:border-white/10">
            <Download className="w-3.5 h-3.5 mr-1.5" />
            MD
          </button>
          {sessionId && (
            <>
              <button onClick={() => triggerServerExport("pdf")} className="flex items-center px-2.5 py-1.5 rounded-md hover:bg-white/5 text-white/60 hover:text-white transition-colors text-xs font-medium border border-transparent hover:border-white/10">
                <FileText className="w-3.5 h-3.5 mr-1.5" />
                PDF
              </button>
              <button onClick={() => triggerServerExport("docx")} className="flex items-center px-2.5 py-1.5 rounded-md hover:bg-white/5 text-white/60 hover:text-white transition-colors text-xs font-medium border border-transparent hover:border-white/10">
                <FileText className="w-3.5 h-3.5 mr-1.5" />
                DOCX
              </button>
              <button onClick={() => triggerServerExport("csv")} className="flex items-center px-2.5 py-1.5 rounded-md hover:bg-white/5 text-white/60 hover:text-white transition-colors text-xs font-medium border border-transparent hover:border-white/10">
                <Download className="w-3.5 h-3.5 mr-1.5" />
                CSV
              </button>
              <button onClick={() => triggerServerExport("bibtex")} className="flex items-center px-2.5 py-1.5 rounded-md hover:bg-white/5 text-white/60 hover:text-white transition-colors text-xs font-medium border border-transparent hover:border-white/10">
                <Download className="w-3.5 h-3.5 mr-1.5" />
                BibTeX
              </button>
            </>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto custom-scrollbar">
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className="p-8 md:p-12 lg:px-24 pb-32 prose prose-invert prose-slate prose-headings:font-semibold prose-a:text-red-500 hover:prose-a:text-red-400 prose-a:break-words prose-th:bg-white/5 prose-th:px-4 prose-th:py-2 prose-td:px-4 prose-td:py-2 prose-td:border-b prose-td:border-white/5 max-w-4xl mx-auto"
        >
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            components={{
              a: ({ href, children, ...props }) => {
                const safe = safeUrl(href);
                if (!safe) return <span>{children}</span>;
                return (
                  <a href={safe} target="_blank" rel="noopener noreferrer" {...props}>
                    {children}
                  </a>
                );
              },
            }}
          >
            {report}
          </ReactMarkdown>
        </motion.div>
      </div>
    </div>
  );
}
