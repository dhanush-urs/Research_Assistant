import { ScrollArea } from "./ui/scroll-area";
import { ExternalLink, Database, SearchCode } from "lucide-react";
import { motion } from "framer-motion";

interface SourceExplorerProps {
  reportData: any;
  extractionStats: any;
}

export default function SourceExplorer({ reportData, extractionStats }: SourceExplorerProps) {
  const documents = reportData?.factCheck?.documents || [];
  
  if (!documents || documents.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/20">
        <Database className="w-12 h-12 mb-4 opacity-20" />
        <p>Extracted sources will appear here.</p>
      </div>
    );
  }

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: { staggerChildren: 0.05 }
    }
  };

  const item = {
    hidden: { opacity: 0, y: 20 },
    show: { opacity: 1, y: 0 }
  };

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      <div className="flex justify-between items-center p-4 border-b border-white/5 bg-[#111113]">
        <div className="flex items-center space-x-2">
          <Database className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Source Directory</h3>
        </div>
        <div className="px-2 py-0.5 rounded-md bg-white/5 border border-white/10 text-xs text-white/60">
          {documents.length} Valid Sources
        </div>
      </div>
      
      <ScrollArea className="flex-1 p-6 custom-scrollbar">
        <motion.div variants={container} initial="hidden" animate="show" className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4 max-w-7xl mx-auto pb-12">
          {documents.map((doc: any, idx: number) => (
            <motion.div variants={item} key={idx} className="flex flex-col bg-[#18181B] border border-white/5 rounded-xl p-4 shadow-lg hover:border-white/20 transition-all group relative overflow-hidden">
              <div className="absolute top-0 right-0 w-24 h-24 bg-white/5 rounded-full blur-2xl -mr-12 -mt-12 opacity-0 group-hover:opacity-100 transition-opacity" />
              
              <div className="flex justify-between items-start mb-4 z-10">
                <a 
                  href={doc.url} 
                  target="_blank" 
                  rel="noopener noreferrer"
                  className="font-medium text-[13px] leading-snug text-white/90 group-hover:text-red-600 transition-colors flex-1 pr-4 line-clamp-2"
                  title={doc.title || doc.url}
                >
                  {doc.title || new URL(doc.url).hostname}
                </a>
                <ExternalLink className="w-3.5 h-3.5 text-white/20 group-hover:text-white/60 shrink-0 mt-0.5 transition-colors" />
              </div>
              
              <div className="flex items-center space-x-3 text-xs text-white/40 mt-auto pt-4 border-t border-white/5 z-10">
                <div className="flex items-center space-x-1.5 px-2 py-1 rounded-md bg-[#111113] border border-white/5 shadow-inner">
                  <span className="text-[10px] uppercase font-semibold text-white/30 tracking-wider">Score</span>
                  <span className={`font-medium ${doc.quality_score > 80 ? 'text-white/60' : 'text-red-600/80'}`}>
                    {Math.round(doc.quality_score)}
                  </span>
                </div>
                <span className="ml-auto flex items-center">
                  <SearchCode className="w-3 h-3 mr-1.5 opacity-50" />
                  {doc.content?.length ? Math.round(doc.content.length / 5) : 0} words
                </span>
              </div>
            </motion.div>
          ))}
        </motion.div>
      </ScrollArea>
    </div>
  );
}
