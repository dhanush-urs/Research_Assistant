import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Button } from "./ui/button";
import { Skeleton } from "./ui/skeleton";
import { Copy, Download } from "lucide-react";

interface ReportViewerProps {
  report: string;
  isGenerating: boolean;
}

export default function ReportViewer({ report, isGenerating }: ReportViewerProps) {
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
      <div className="p-6 overflow-y-auto prose prose-sm sm:prose-base max-w-none">
        <ReactMarkdown remarkPlugins={[remarkGfm]}>
          {report}
        </ReactMarkdown>
      </div>
    </div>
  );
}
