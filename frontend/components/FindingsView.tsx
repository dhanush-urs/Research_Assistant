import { ScrollArea } from "./ui/scroll-area";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "./ui/accordion";
import { Lightbulb, ExternalLink, Activity } from "lucide-react";
import { motion } from "framer-motion";

interface FindingsViewProps {
  reportData: any;
}

export default function FindingsView({ reportData }: FindingsViewProps) {
  const findings = reportData?.analysis?.consensus_findings || [];
  
  if (!findings || findings.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center h-full p-8 text-white/20">
        <Lightbulb className="w-12 h-12 mb-4 opacity-20" />
        <p>Findings will appear here once the Analyst agent completes synthesis.</p>
      </div>
    );
  }

  const container = {
    hidden: { opacity: 0 },
    show: {
      opacity: 1,
      transition: { staggerChildren: 0.1 }
    }
  };

  const item = {
    hidden: { opacity: 0, scale: 0.98 },
    show: { opacity: 1, scale: 1 }
  };

  return (
    <div className="flex flex-col h-full bg-[#09090B]">
      <div className="flex items-center justify-between p-4 border-b border-white/5 bg-[#111113]">
        <div className="flex items-center space-x-2">
          <Lightbulb className="w-4 h-4 text-red-600" />
          <h3 className="font-semibold text-sm text-white/80">Consensus Findings</h3>
        </div>
        <div className="px-2 py-0.5 rounded-md bg-white/5 border border-white/10 text-xs text-white/60">
          {findings.length} Findings
        </div>
      </div>
      
      <ScrollArea className="flex-1 p-6 custom-scrollbar">
        <motion.div variants={container} initial="hidden" animate="show" className="space-y-6 max-w-4xl mx-auto pb-12">
          {findings.map((finding: any, idx: number) => {
            const conf = finding.confidence_score || 0;
            const confColor = conf > 80 ? "bg-white/80 shadow-[0_0_12px_rgba(255,255,255,0.4)]" : 
                              conf > 60 ? "bg-white/40 shadow-[0_0_12px_rgba(255,255,255,0.1)]" : 
                              "bg-red-600 shadow-[0_0_12px_rgba(220,38,38,0.4)]";
            
            return (
              <motion.div variants={item} key={idx} className="bg-[#18181B] border border-white/10 rounded-xl overflow-hidden shadow-2xl relative">
                <div className="p-6">
                  <h4 className="font-medium text-base leading-relaxed text-white/90 mb-6">
                    {finding.finding}
                  </h4>
                  
                  <div className="flex items-center space-x-4">
                    <div className="flex-1 flex flex-col space-y-2">
                      <div className="flex justify-between items-center text-xs text-white/40 uppercase tracking-widest font-semibold">
                        <span>Confidence</span>
                        <span>{conf}%</span>
                      </div>
                      <div className="w-full h-1.5 bg-white/5 rounded-full overflow-hidden">
                        <motion.div 
                          initial={{ width: 0 }}
                          animate={{ width: `${conf}%` }}
                          transition={{ duration: 1, ease: "easeOut", delay: 0.2 + (idx * 0.1) }}
                          className={`h-full rounded-full ${confColor}`} 
                        />
                      </div>
                    </div>
                    
                    <div className="w-px h-8 bg-white/10 mx-2" />
                    
                    <div className="flex flex-col space-y-1">
                      <span className="text-[10px] uppercase tracking-widest font-semibold text-white/40">Sources</span>
                      <span className="text-sm font-medium text-white/80">{finding.supporting_sources?.length || 0}</span>
                    </div>
                  </div>
                </div>
                
                <div className="px-6 border-t border-white/5 bg-white/[0.02]">
                  <Accordion type="single" collapsible className="w-full">
                    <AccordionItem value="evidence" className="border-none">
                      <AccordionTrigger className="py-4 text-xs font-medium hover:no-underline text-white/50 hover:text-white/80 transition-colors uppercase tracking-wider">
                        View Supporting Evidence
                      </AccordionTrigger>
                      <AccordionContent>
                        <ul className="space-y-3 pb-4">
                          {(finding.supporting_sources || []).map((source: string, sIdx: number) => (
                            <li key={sIdx} className="flex items-start space-x-3 text-[13px]">
                              <div className="mt-0.5 p-1 rounded-md bg-white/5 border border-white/10">
                                <ExternalLink className="w-3 h-3 text-white/40" />
                              </div>
                              <div className="flex flex-col">
                                <a href={source} target="_blank" rel="noopener noreferrer" className="text-red-600/80 hover:text-red-500 hover:underline break-all leading-tight pt-0.5">
                                  {source}
                                </a>
                              </div>
                            </li>
                          ))}
                        </ul>
                      </AccordionContent>
                    </AccordionItem>
                  </Accordion>
                </div>
              </motion.div>
            );
          })}
        </motion.div>
      </ScrollArea>
    </div>
  );
}
