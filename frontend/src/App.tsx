import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Shield, Database, Search, Terminal, Cpu, MapPin, Network, Table, RadioTower, PhoneCall, Radar, Users } from 'lucide-react';
import { FileUploadModal } from './components/FileUploadModal';
import { TowerImportModal } from './components/TowerImportModal';
import { LocationPanel } from './components/LocationPanel';
import { DataGrid } from './components/DataGrid';
import { IpdrAnalysisPanel } from './components/IpdrAnalysisPanel';
import { AreaSearchPanel } from './components/AreaSearchPanel';
import { IdentityPanel } from './components/IdentityPanel';
import { CaseSelector } from './components/CaseSelector';
import { getCases, queryLocalAgent } from './services/api';
import { AgentQueryResult, CaseInfo } from './types/forensic';
import { messageOf } from './utils/format';

type Tab = 'GRID' | 'AREA' | 'IDENTITY' | 'IPDR' | 'MAP' | 'GRAPH';

const TABS: { id: Tab; label: string; Icon: React.ElementType }[] = [
  { id: 'GRID', label: 'Data Grid', Icon: Table },
  { id: 'AREA', label: 'Area Search', Icon: Radar },
  { id: 'IDENTITY', label: 'Numbers & IMEI', Icon: Users },
  { id: 'IPDR', label: 'IPDR Apps', Icon: PhoneCall },
  { id: 'MAP', label: 'Cell Tower Map', Icon: MapPin },
  { id: 'GRAPH', label: 'Link Network Graph', Icon: Network },
];

/** The case last worked on, on this computer. */
const LAST_CASE = 'active-case';

export const App: React.FC = () => {
  const [caseId, setCaseId] = useState<string>(() => localStorage.getItem(LAST_CASE) ?? '');
  const [cases, setCases] = useState<CaseInfo[]>([]);
  const [casesError, setCasesError] = useState<string | null>(null);
  const caseRef = useRef(caseId);
  caseRef.current = caseId;
  const [activeTab, setActiveTab] = useState<Tab>('GRID');
  const [showUploadModal, setShowUploadModal] = useState<boolean>(false);
  const [showTowerModal, setShowTowerModal] = useState<boolean>(false);
  const [prompt, setPrompt] = useState<string>('');
  const [agentLoading, setAgentLoading] = useState<boolean>(false);
  const [queryResults, setQueryResults] = useState<AgentQueryResult | null>(null);
  // Bumped after each upload, so the IPDR analysis notices new records
  const [uploadCount, setUploadCount] = useState<number>(0);

  // Bumped after each app analysis, so the area search offers the apps found
  const [analysisCount, setAnalysisCount] = useState<number>(0);
  const handleImported = useCallback(() => setUploadCount((c) => c + 1), []);

  // A number clicked in a search result opens everything known about it
  const [openNumber, setOpenNumber] = useState<{ value: string; nonce: number } | null>(null);
  const showNumber = (value: string) => {
    setOpenNumber((prev) => ({ value, nonce: (prev?.nonce ?? 0) + 1 }));
    setActiveTab('IDENTITY');
  };

  // Another case: an answer about the previous one must not stay on screen
  const switchCase = useCallback((id: string) => {
    if (id === caseRef.current) return;
    localStorage.setItem(LAST_CASE, id);
    setCaseId(id);
    setQueryResults(null);
    setOpenNumber(null);
  }, []);

  const loadCases = useCallback(async () => {
    try {
      const list = await getCases();
      setCases(list);
      setCasesError(null);
      // First visit, or the remembered case is not on this system
      if (list.length && !list.some((c) => c.case_id === caseRef.current)) switchCase(list[0].case_id);
    } catch (err) {
      setCasesError(messageOf(err));
    }
  }, [switchCase]);

  useEffect(() => {
    loadCases();
  }, [loadCases, uploadCount]);

  const handleAgentSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim() || !caseId) return;

    setAgentLoading(true);
    try {
      const res = await queryLocalAgent(caseId, prompt);
      if (caseRef.current !== caseId) return;
      setQueryResults(res);
      // "Where was 98xxxxxxxx ...", "night stay of ..." etc. are answered on the map
      if (res.kind === 'LOCATION') setActiveTab('MAP');
    } catch (err: any) {
      alert(`Agent Query Error: ${err.message}`);
    } finally {
      setAgentLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 flex flex-col font-sans">
      {/* Navbar */}
      <header className="bg-slate-900 border-b border-slate-800 px-6 py-4 flex items-center justify-between">
        <div className="flex items-center space-x-3">
          <div className="p-2 bg-blue-600/20 border border-blue-500/30 rounded-lg">
            <Shield className="w-6 h-6 text-blue-500" />
          </div>
          <div>
            <h1 className="font-bold text-lg leading-tight tracking-wide">i9 Forensic Intelligence Platform</h1>
            <p className="text-xs text-slate-400">Air-Gapped CDR, IPDR & IPDump Analyzer (Offline Mode)</p>
          </div>
        </div>

        {/* Active Case Selector & Ingestion Trigger */}
        <div className="flex items-center space-x-4">
          <CaseSelector caseId={caseId} cases={cases} error={casesError} onSelect={switchCase} onRefresh={loadCases} />

          {/* Cell-tower master is shared by all cases, so it sits apart from the case selector */}
          <button
            onClick={() => setShowTowerModal(true)}
            className="px-4 py-2 bg-slate-800 hover:bg-slate-700 border border-slate-700 font-semibold text-sm rounded-lg flex items-center space-x-2 transition-all"
          >
            <RadioTower className="w-4 h-4 text-amber-400" />
            <span>Cell Tower Master</span>
          </button>

          <button
            onClick={() => setShowUploadModal(!showUploadModal)}
            className="px-4 py-2 bg-blue-600 hover:bg-blue-500 font-semibold text-sm rounded-lg shadow-lg shadow-blue-500/20 flex items-center space-x-2 transition-all"
          >
            <Database className="w-4 h-4" />
            <span>Upload Telecom Logs</span>
          </button>
        </div>
      </header>

      {/* Main Layout Content */}
      <main className="flex-1 p-6 space-y-6 max-w-7xl w-full mx-auto">
        {/* Upload window. Kept mounted when closed: files go on being sent and imports are followed */}
        <div
          className={`fixed inset-0 bg-black/80 backdrop-blur-sm items-center justify-center p-4 z-[1100] ${
            showUploadModal ? 'flex' : 'hidden'
          }`}
        >
          <div className="relative">
            <button
              onClick={() => setShowUploadModal(false)}
              aria-label="Close upload window"
              className="absolute -top-3 -right-3 z-10 bg-slate-800 hover:bg-slate-700 text-slate-400 p-1.5 rounded-full border border-slate-700"
            >
              ✕
            </button>
            <FileUploadModal currentCaseId={caseId} open={showUploadModal} onImported={handleImported} />
          </div>
        </div>

        {/* Cell Tower Master Overlay (not linked to the active case) */}
        {showTowerModal && (
          <div className="fixed inset-0 bg-black/80 backdrop-blur-sm flex items-center justify-center p-4 z-[1100]">
            <div className="relative">
              <button
                onClick={() => setShowTowerModal(false)}
                className="absolute -top-3 -right-3 z-10 bg-slate-800 hover:bg-slate-700 text-slate-400 p-1.5 rounded-full border border-slate-700"
                aria-label="Close cell tower master"
              >
                ✕
              </button>
              <TowerImportModal />
            </div>
          </div>
        )}

        {/* Air-Gapped Local AI Agent Query Bar */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 shadow-xl">
          <form onSubmit={handleAgentSearch} className="flex items-center space-x-3">
            <div className="p-2 bg-emerald-500/10 border border-emerald-500/30 rounded-lg">
              <Cpu className="w-5 h-5 text-emerald-400" />
            </div>
            <input
              type="text"
              placeholder="Ask local AI Agent in English (e.g., 'Find all numbers hitting Signal IP 141.101.90.1 across Airtel, Jio & VI')..."
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              className="flex-1 bg-slate-950 border border-slate-800 rounded-lg px-4 py-2.5 text-sm text-slate-100 placeholder-slate-500 focus:outline-none focus:border-blue-500"
            />
            <button
              type="submit"
              disabled={agentLoading || !caseId}
              className="px-5 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 text-white font-semibold text-sm rounded-lg flex items-center space-x-2 transition-all"
            >
              <Search className="w-4 h-4" />
              <span>{agentLoading ? 'Analyzing...' : 'Run Query'}</span>
            </button>
          </form>

          {/* Location questions are answered by fixed queries, not LLM SQL */}
          {queryResults?.kind === 'LOCATION' && queryResults.location && (
            <div className="mt-3 pt-3 border-t border-slate-800 flex items-start space-x-2 text-xs text-slate-400">
              <MapPin className="w-4 h-4 text-blue-400 flex-shrink-0 mt-0.5" />
              <span>
                <span className="text-blue-400 font-bold">Location lookup </span>
                for {queryResults.location.number}
                {queryResults.location.time_from &&
                  ` from ${queryResults.location.time_from} to ${queryResults.location.time_to}`}
                {' '}(exact query, no AI-generated SQL). Shown on the Cell Tower Map tab.
              </span>
            </div>
          )}

          {/* Generated SQL Display */}
          {queryResults && queryResults.kind !== 'LOCATION' && (
            <div className="mt-3 pt-3 border-t border-slate-800 flex items-start space-x-2 text-xs font-mono text-slate-400">
              <Terminal className="w-4 h-4 text-blue-400 flex-shrink-0 mt-0.5" />
              <div className="overflow-x-auto">
                <span className="text-blue-400 font-bold">Sanitized ClickHouse SQL: </span>
                <code>{queryResults.generated_sql}</code>
              </div>
            </div>
          )}
        </div>

        {/* View Mode Tabs */}
        <div className="flex items-center justify-between border-b border-slate-800 pb-3">
          <div className="flex flex-wrap gap-2">
            {TABS.map(({ id, label, Icon }) => (
              <button
                key={id}
                onClick={() => setActiveTab(id)}
                className={`px-4 py-2 rounded-lg text-sm font-semibold flex items-center space-x-2 transition-all ${
                  activeTab === id ? 'bg-blue-600 text-white' : 'bg-slate-900 text-slate-400 hover:bg-slate-800'
                }`}
              >
                <Icon className="w-4 h-4" />
                <span>{label}</span>
              </button>
            ))}
          </div>
          <span className="text-xs text-slate-500 font-semibold">
            {queryResults
              ? `${(queryResults.total_rows ?? queryResults.rows.length).toLocaleString()} records returned`
              : 'Ready for case analysis'}
          </span>
        </div>

        {/* View Component Display */}
        <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 min-h-[450px]">
          {activeTab === 'GRID' && <DataGrid result={queryResults} />}

          {activeTab === 'GRAPH' && (
            <div className="flex flex-col items-center justify-center h-80 text-slate-500">
              <Network className="w-12 h-12 mb-3 stroke-1" />
              <p className="text-sm font-medium">Link Analysis Network Graph Component</p>
              <p className="text-xs text-slate-600 mt-1">Cytoscape.js visualizes call chains and target node relationships.</p>
            </div>
          )}

          {activeTab === 'IPDR' && (
            <IpdrAnalysisPanel
              key={caseId}
              caseId={caseId}
              refreshKey={uploadCount}
              onOpenNumber={showNumber}
              onAnalysed={() => setAnalysisCount((c) => c + 1)}
            />
          )}

          {/* Kept mounted so a search survives looking at another tab */}
          <div className={activeTab === 'AREA' ? '' : 'hidden'}>
            <AreaSearchPanel caseId={caseId} refreshKey={uploadCount + analysisCount} onOpenNumber={showNumber} />
          </div>
          <div className={activeTab === 'IDENTITY' ? '' : 'hidden'}>
            <IdentityPanel caseId={caseId} refreshKey={uploadCount} target={openNumber} />
          </div>

          {/* Kept mounted so the map and its state survive tab switches */}
          <div className={activeTab === 'MAP' ? '' : 'hidden'}>
            <LocationPanel
              key={caseId}
              caseId={caseId}
              answer={queryResults?.kind === 'LOCATION' ? queryResults.location ?? null : null}
              queryResult={queryResults}
            />
          </div>
        </div>
      </main>
    </div>
  );
};

export default App;