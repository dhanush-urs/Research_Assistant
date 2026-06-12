import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Button } from "./ui/button";
import { Skeleton } from "./ui/skeleton";
import { Copy, Download } from "lucide-react";

interface ReportViewerProps {
  report: string;
  isGenerating: boolean;
  extractionStats?: { sources: number; words: number; time: number } | null;
  reportData?: { factCheck?: any; analysis?: any; evidence?: any; claims?: any; duration?: number } | null;
}

export default function ReportViewer({ report, isGenerating, extractionStats, reportData }: ReportViewerProps) {
  const handleCopy = () => {
    navigator.clipboard.writeText(report);
  };

  const handleDownload = () => {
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

  if (isGenerating && !report) {
    return (
      <div className="space-y-4 p-6 border rounded-lg bg-white shadow-sm h-full">
        <Skeleton className="h-8 w-3/4" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-5/6" />
        <Skeleton className="h-4 w-full" />
        <div className="pt-4 space-y-2">
          <Skeleton className="h-6 w-1/2" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-4/5" />
        </div>
      </div>
    );
  }

  if (!report) {
    return (
      <div className="flex items-center justify-center h-full p-6 border rounded-lg bg-white shadow-sm text-gray-400">
        The research report will appear here.
      </div>
    );
  }

  return (
    <div className="flex flex-col h-full border rounded-lg bg-white shadow-sm">
      <div className="flex justify-between items-center p-4 border-b">
        <h3 className="font-semibold text-lg">Research Report</h3>
        {!reportData && extractionStats && (
          <div className="hidden lg:flex items-center space-x-4 text-sm font-medium text-gray-600 bg-gray-50 px-3 py-1 rounded-full border">
            <span>📄 {extractionStats.sources} sources read</span>
            <span>📝 {extractionStats.words.toLocaleString()} words analyzed</span>
            <span>⏱ {extractionStats.time}s extraction time</span>
          </div>
        )}
        <div className="space-x-2">
          <Button variant="outline" size="sm" onClick={handleCopy}>
            <Copy className="w-4 h-4 mr-2" />
            Copy
          </Button>
          <Button variant="outline" size="sm" onClick={handleDownload}>
            <Download className="w-4 h-4 mr-2" />
            Download
          </Button>
        </div>
      </div>
      {reportData && (
        <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-4 p-4 border-b bg-gray-50 text-sm">
          <div className="flex flex-col"><span className="text-gray-500">Sources Found</span><span className="font-semibold">{extractionStats?.sources || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Pages Extracted</span><span className="font-semibold">{extractionStats?.sources || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Words Compressed</span><span className="font-semibold">{reportData.evidence?.words_compressed?.toLocaleString() || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Duplicates Removed</span><span className="font-semibold">{reportData.factCheck?.duplicates_removed || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Claims Extracted</span><span className="font-semibold">{reportData.claims?.total_extracted || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Claims Verified</span><span className="font-semibold">{reportData.claims?.verified_claims?.length || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Claims Rejected</span><span className="font-semibold">{reportData.claims?.total_rejected || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Conflicts Found</span><span className="font-semibold">{reportData.claims?.conflicts?.length || 0}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Findings Gen.</span><span className="font-semibold">{(reportData.analysis?.consensus_findings?.length || 0) + (reportData.analysis?.conflicting_findings?.length || 0)}</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Avg Source Quality</span><span className="font-semibold">{reportData.factCheck?.average_quality_score ? Math.round(reportData.factCheck.average_quality_score) : 0}/100</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Avg Confidence</span><span className="font-semibold">{reportData.analysis?.average_confidence ? Math.round(reportData.analysis.average_confidence) : 0}%</span></div>
          <div className="flex flex-col"><span className="text-gray-500">Verification Cov.</span><span className="font-semibold">{reportData.claims?.total_extracted ? Math.round(((reportData.claims?.verified_claims?.length || 0) / reportData.claims.total_extracted) * 100) : 0}%</span></div>
        </div>
      )}
      <div className="p-6 overflow-y-auto prose prose-sm sm:prose-base max-w-none">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>
          {report}
        </ReactMarkdown>
      </div>
    </div>
  );
}
