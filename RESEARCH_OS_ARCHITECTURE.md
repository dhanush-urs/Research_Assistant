# Research Operating System - Architecture Design

## Vision

Transform the Multi-Agent Research System into a comprehensive Research Operating System - a persistent, extensible platform for conducting long-term research projects. Think: Notion + Cursor + Perplexity + NotebookLM + Semantic Scholar + GitHub + Obsidian combined into one platform.

## Core Principles

- **Modular**: Every component is replaceable and independent
- **Extensible**: Plugin-based architecture for adding capabilities
- **Production Ready**: Enterprise-grade reliability and observability
- **Plugin Based**: Agents, providers, and engines are plugins
- **Event Driven**: All components communicate via events
- **Long Running**: Support projects spanning days, weeks, months
- **Persistent**: All state persists across sessions
- **Multi Agent**: Parallel agent execution with coordination
- **Evidence Based**: Every claim backed by citations
- **Fully Typed**: Complete type safety across the stack
- **Testable**: Comprehensive testing at all levels
- **Scalable**: Horizontal scaling support

---

## System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        Research OS                              │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐         │
│  │ Authentication│ │   Dashboard  │ │   Settings   │         │
│  └──────────────┘  └──────────────┘  └──────────────┘         │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                    Project Manager                        │  │
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐    │  │
│  │  │ Projects │ │ Sessions │ │ Timeline │ │ Memory   │    │  │
│  │  └──────────┘ └──────────┘ └──────────┘ └──────────┘    │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                    Research Workspace                     │  │
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐    │  │
│  │  │ Overview │ │ Chat     │ │ Graph    │ │ Timeline │    │  │
│  │  ├──────────┼──────────┼──────────┼──────────┤    │  │
│  │  │ Sources  │ │ Claims   │ │ Evidence │ │ Experiments│   │  │
│  │  ├──────────┼──────────┼──────────┼──────────┤    │  │
│  │  │ Reports  │ │Slides    │ │ Podcasts │ │ Citations│    │  │
│  │  ├──────────┼──────────┼──────────┼──────────┤    │  │
│  │  │ Notes    │ │Bookmarks │ │ Activity │ │ Queue    │    │  │
│  │  └──────────┘ └──────────┘ └──────────┘ └──────────┘    │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                     Agent Registry                        │  │
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐    │  │
│  │  │ Planner  │ │Retrieval │ │Analysis  │ │Experiment│    │  │
│  │  ├──────────┼──────────┼──────────┼──────────┤    │  │
│  │  │ Writer   │ │Citation  │ │Present   │ │Podcast   │    │  │
│  │  └──────────┘ └──────────┘ └──────────┘ └──────────┘    │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                    Core Engines                           │  │
│  │  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐     │  │
│  │  │ Retrieval    │ │ Analysis      │ │ Experiment    │     │  │
│  │  │   Engine     │ │   Engine      │ │   Engine      │     │  │
│  │  ├──────────────┼──────────────┼──────────────┤     │  │
│  │  │ Report       │ │ Citation      │ │ Presentation  │     │  │
│  │  │   Engine     │ │   Engine      │ │   Engine      │     │  │
│  │  ├──────────────┼──────────────┼──────────────┤     │  │
│  │  │ Podcast      │ │ Vector        │ │ Search        │     │  │
│  │  │   Engine     │ │   Database    │ │   Engine      │     │  │
│  │  └──────────────┘ └──────────────┘ └──────────────┘     │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                   Data Layer                              │  │
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐    │  │
│  │  │ SQLite   │ │ Vector DB│ │ File     │ │ Cache    │    │  │
│  │  │ (Graph)  │ │ (Embed)  │ │ Storage  │ │ (Redis)  │    │  │
│  │  └──────────┘ └──────────┘ └──────────┘ └──────────┘    │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                   Event Bus                                │  │
│  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐    │  │
│  │  │ Events   │ │ Queues   │ │ Streams  │ │ Pub/Sub  │    │  │
│  │  └──────────┘ └──────────┘ └──────────┘ └──────────┘    │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## Plugin System Architecture

### Plugin Interface

All plugins implement a common interface:

```python
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional
from enum import Enum

class PluginStatus(Enum):
    IDLE = "idle"
    INITIALIZING = "initializing"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

class PluginConfig(BaseModel):
    plugin_id: str
    plugin_type: str  # agent, provider, engine
    enabled: bool = True
    config: Dict[str, Any] = {}
    dependencies: List[str] = []

class Plugin(ABC):
    """Base interface for all Research OS plugins"""
    
    @abstractmethod
    async def initialize(self, config: PluginConfig) -> None:
        """Initialize plugin with configuration"""
        pass
    
    @abstractmethod
    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """Execute plugin logic"""
        pass
    
    @abstractmethod
    async def resume(self, checkpoint: Dict[str, Any]) -> Dict[str, Any]:
        """Resume from checkpoint"""
        pass
    
    @abstractmethod
    async def cancel(self) -> None:
        """Cancel execution"""
        pass
    
    @abstractmethod
    async def status(self) -> PluginStatus:
        """Get current status"""
        pass
    
    @abstractmethod
    async def validate(self) -> bool:
        """Validate plugin state"""
        pass
    
    @abstractmethod
    async def cleanup(self) -> None:
        """Cleanup resources"""
        pass
    
    @property
    @abstractmethod
    def plugin_id(self) -> str:
        """Unique plugin identifier"""
        pass
    
    @property
    @abstractmethod
    def plugin_type(self) -> str:
        """Plugin type: agent, provider, engine"""
        pass
```

### Agent Plugin

```python
class AgentPlugin(Plugin):
    """Base interface for agent plugins"""
    
    @abstractmethod
    async def plan(self, query: str, context: Dict[str, Any]) -> Dict[str, Any]:
        """Plan execution strategy"""
        pass
    
    @abstractmethod
    async def checkpoint(self) -> Dict[str, Any]:
        """Create execution checkpoint"""
        pass
    
    @property
    def plugin_type(self) -> str:
        return "agent"
```

### Provider Plugin

```python
class ProviderPlugin(Plugin):
    """Base interface for provider plugins (academic search, etc.)"""
    
    @abstractmethod
    async def search(self, query: str, options: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Search for resources"""
        pass
    
    @abstractmethod
    async def fetch(self, resource_id: str) -> Dict[str, Any]:
        """Fetch specific resource"""
        pass
    
    @property
    def plugin_type(self) -> str:
        return "provider"
```

### Engine Plugin

```python
class EnginePlugin(Plugin):
    """Base interface for engine plugins (analysis, experiment, etc.)"""
    
    @abstractmethod
    async def process(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Process data through engine"""
        pass
    
    @abstractmethod
    async def stream(self, data: Dict[str, Any]) -> AsyncIterator[Dict[str, Any]]:
        """Stream processing results"""
        pass
    
    @property
    def plugin_type(self) -> str:
        return "engine"
```

---

## Agent Registry

### Registry Architecture

```python
class AgentRegistry:
    """Central registry for all agent plugins"""
    
    def __init__(self, event_bus: EventBus):
        self.event_bus = event_bus
        self.agents: Dict[str, AgentPlugin] = {}
        self.agent_configs: Dict[str, PluginConfig] = {}
        self.agent_status: Dict[str, PluginStatus] = {}
    
    async def register(self, agent: AgentPlugin, config: PluginConfig) -> None:
        """Register an agent plugin"""
        await agent.initialize(config)
        self.agents[agent.plugin_id] = agent
        self.agent_configs[agent.plugin_id] = config
        self.agent_status[agent.plugin_id] = PluginStatus.IDLE
        await self.event_bus.emit("agent_registered", {
            "agent_id": agent.plugin_id,
            "agent_type": agent.plugin_type
        })
    
    async def unregister(self, agent_id: str) -> None:
        """Unregister an agent plugin"""
        agent = self.agents.get(agent_id)
        if agent:
            await agent.cleanup()
            del self.agents[agent_id]
            del self.agent_configs[agent_id]
            del self.agent_status[agent_id]
            await self.event_bus.emit("agent_unregistered", {"agent_id": agent_id})
    
    async def get_agent(self, agent_id: str) -> Optional[AgentPlugin]:
        """Get agent by ID"""
        return self.agents.get(agent_id)
    
    async def list_agents(self, agent_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """List all agents, optionally filtered by type"""
        agents = []
        for agent_id, agent in self.agents.items():
            if agent_type is None or agent.plugin_type == agent_type:
                agents.append({
                    "agent_id": agent_id,
                    "agent_type": agent.plugin_type,
                    "status": self.agent_status[agent_id].value,
                    "config": self.agent_configs[agent_id].model_dump()
                })
        return agents
    
    async def execute_agent(
        self, 
        agent_id: str, 
        input_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Execute an agent"""
        agent = await self.get_agent(agent_id)
        if not agent:
            raise ValueError(f"Agent {agent_id} not found")
        
        self.agent_status[agent_id] = PluginStatus.RUNNING
        await self.event_bus.emit("agent_started", {"agent_id": agent_id})
        
        try:
            result = await agent.execute(input_data)
            self.agent_status[agent_id] = PluginStatus.COMPLETED
            await self.event_bus.emit("agent_completed", {
                "agent_id": agent_id,
                "result": result
            })
            return result
        except Exception as e:
            self.agent_status[agent_id] = PluginStatus.FAILED
            await self.event_bus.emit("agent_failed", {
                "agent_id": agent_id,
                "error": str(e)
            })
            raise
```

---

## Project Manager

### Data Model

```python
class Project(BaseModel):
    id: str
    name: str
    description: str
    created_at: datetime
    updated_at: datetime
    owner_id: str
    settings: Dict[str, Any]
    status: ProjectStatus

class ResearchSession(BaseModel):
    id: str
    project_id: str
    query: str
    created_at: datetime
    updated_at: datetime
    status: SessionStatus
    progress: float
    checkpoint: Optional[Dict[str, Any]]
    results: Dict[str, Any]

class Paper(BaseModel):
    id: str
    project_id: str
    title: str
    authors: List[str]
    year: int
    venue: str
    doi: Optional[str]
    pdf_path: Optional[str]
    abstract: str
    metadata: Dict[str, Any]
    tags: List[str]
    notes: str
    reading_status: ReadingStatus

class Claim(BaseModel):
    id: str
    project_id: str
    paper_id: str
    text: str
    confidence: float
    evidence: List[str]
    contradictions: List[str]
    consensus: float
    verified: bool

class Experiment(BaseModel):
    id: str
    project_id: str
    hypothesis: str
    methodology: str
    datasets: List[str]
    benchmarks: List[str]
    metrics: List[str]
    status: ExperimentStatus
    results: Optional[Dict[str, Any]]

class Report(BaseModel):
    id: str
    project_id: str
    session_id: str
    title: str
    content: str
    format: str
    created_at: datetime
    sections: List[str]

class Presentation(BaseModel):
    id: str
    project_id: str
    report_id: str
    title: str
    slides: List[Dict[str, Any]]
    format: str
    created_at: datetime

class PodcastScript(BaseModel):
    id: str
    project_id: str
    report_id: str
    title: str
    script: str
    duration_minutes: int
    created_at: datetime

class ResearchNote(BaseModel):
    id: str
    project_id: str
    paper_id: Optional[str]
    content: str
    created_at: datetime
    tags: List[str]

class Bookmark(BaseModel):
    id: str
    project_id: str
    resource_type: str  # paper, claim, experiment, etc.
    resource_id: str
    notes: str
    created_at: datetime

class TimelineEvent(BaseModel):
    id: str
    project_id: str
    event_type: str
    description: str
    timestamp: datetime
    metadata: Dict[str, Any]
```

### Project Manager Interface

```python
class ProjectManager:
    """Manages research projects and their lifecycle"""
    
    def __init__(self, db: Database, event_bus: EventBus):
        self.db = db
        self.event_bus = event_bus
    
    async def create_project(
        self, 
        name: str, 
        description: str,
        owner_id: str,
        settings: Dict[str, Any] = {}
    ) -> Project:
        """Create a new research project"""
        project = Project(
            id=generate_id(),
            name=name,
            description=description,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            owner_id=owner_id,
            settings=settings,
            status=ProjectStatus.ACTIVE
        )
        await self.db.save_project(project)
        await self.event_bus.emit("project_created", project.model_dump())
        return project
    
    async def get_project(self, project_id: str) -> Optional[Project]:
        """Get project by ID"""
        return await self.db.get_project(project_id)
    
    async def list_projects(self, owner_id: str) -> List[Project]:
        """List all projects for a user"""
        return await self.db.list_projects(owner_id)
    
    async def update_project(
        self, 
        project_id: str, 
        updates: Dict[str, Any]
    ) -> Project:
        """Update project"""
        project = await self.get_project(project_id)
        if not project:
            raise ValueError(f"Project {project_id} not found")
        
        for key, value in updates.items():
            setattr(project, key, value)
        project.updated_at = datetime.utcnow()
        
        await self.db.save_project(project)
        await self.event_bus.emit("project_updated", project.model_dump())
        return project
    
    async def delete_project(self, project_id: str) -> None:
        """Delete project and all associated data"""
        await self.db.delete_project(project_id)
        await self.event_bus.emit("project_deleted", {"project_id": project_id})
    
    async def create_session(
        self, 
        project_id: str, 
        query: str
    ) -> ResearchSession:
        """Create a new research session"""
        session = ResearchSession(
            id=generate_id(),
            project_id=project_id,
            query=query,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
            status=SessionStatus.INITIALIZING,
            progress=0.0,
            checkpoint=None,
            results={}
        )
        await self.db.save_session(session)
        await self.event_bus.emit("session_created", session.model_dump())
        return session
    
    async def get_session(self, session_id: str) -> Optional[ResearchSession]:
        """Get session by ID"""
        return await self.db.get_session(session_id)
    
    async def list_sessions(self, project_id: str) -> List[ResearchSession]:
        """List all sessions for a project"""
        return await self.db.list_sessions(project_id)
    
    async def update_session_progress(
        self, 
        session_id: str, 
        progress: float,
        checkpoint: Optional[Dict[str, Any]] = None
    ) -> ResearchSession:
        """Update session progress"""
        session = await self.get_session(session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")
        
        session.progress = progress
        session.updated_at = datetime.utcnow()
        if checkpoint:
            session.checkpoint = checkpoint
        
        await self.db.save_session(session)
        await self.event_bus.emit("session_progress", {
            "session_id": session_id,
            "progress": progress
        })
        return session
    
    async def complete_session(
        self, 
        session_id: str, 
        results: Dict[str, Any]
    ) -> ResearchSession:
        """Mark session as completed"""
        session = await self.get_session(session_id)
        if not session:
            raise ValueError(f"Session {session_id} not found")
        
        session.status = SessionStatus.COMPLETED
        session.progress = 1.0
        session.results = results
        session.updated_at = datetime.utcnow()
        
        await self.db.save_session(session)
        await self.event_bus.emit("session_completed", session.model_dump())
        return session
```

---

## Event Bus Architecture

### Event System

```python
from typing import Callable, Dict, Any
from collections import defaultdict

class EventBus:
    """Central event bus for system-wide communication"""
    
    def __init__(self):
        self.subscribers: Dict[str, List[Callable]] = defaultdict(list)
        self.event_history: List[Dict[str, Any]] = []
        self.max_history = 10000
    
    async def emit(self, event_type: str, data: Dict[str, Any]) -> None:
        """Emit an event to all subscribers"""
        event = {
            "event_type": event_type,
            "data": data,
            "timestamp": datetime.utcnow().isoformat()
        }
        
        # Store in history
        self.event_history.append(event)
        if len(self.event_history) > self.max_history:
            self.event_history.pop(0)
        
        # Notify subscribers
        for callback in self.subscribers[event_type]:
            try:
                if asyncio.iscoroutinefunction(callback):
                    await callback(event)
                else:
                    callback(event)
            except Exception as e:
                logger.error(f"Event callback error: {e}")
    
    def subscribe(self, event_type: str, callback: Callable) -> None:
        """Subscribe to an event type"""
        self.subscribers[event_type].append(callback)
    
    def unsubscribe(self, event_type: str, callback: Callable) -> None:
        """Unsubscribe from an event type"""
        if callback in self.subscribers[event_type]:
            self.subscribers[event_type].remove(callback)
    
    def get_history(
        self, 
        event_type: Optional[str] = None,
        since: Optional[datetime] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """Get event history"""
        events = self.event_history
        
        if event_type:
            events = [e for e in events if e["event_type"] == event_type]
        
        if since:
            events = [e for e in events if datetime.fromisoformat(e["timestamp"]) >= since]
        
        return events[-limit:]
```

---

## Vector Database Integration

### Vector Store Interface

```python
class VectorStore(ABC):
    """Abstract interface for vector database operations"""
    
    @abstractmethod
    async def add_documents(
        self, 
        documents: List[Dict[str, Any]],
        embeddings: List[List[float]]
    ) -> List[str]:
        """Add documents with embeddings"""
        pass
    
    @abstractmethod
    async def search(
        self, 
        query_embedding: List[float],
        top_k: int = 10,
        filters: Dict[str, Any] = {}
    ) -> List[Dict[str, Any]]:
        """Search for similar documents"""
        pass
    
    @abstractmethod
    async def delete(self, document_id: str) -> None:
        """Delete a document"""
        pass
    
    @abstractmethod
    async def update(
        self, 
        document_id: str, 
        document: Dict[str, Any],
        embedding: Optional[List[float]] = None
    ) -> None:
        """Update a document"""
        pass
    
    @abstractmethod
    async def get(self, document_id: str) -> Optional[Dict[str, Any]]:
        """Get a document by ID"""
        pass

class ChromaVectorStore(VectorStore):
    """ChromaDB implementation"""
    
    def __init__(self, persist_directory: str):
        import chromadb
        self.client = chromadb.PersistentClient(path=persist_directory)
        self.collections: Dict[str, Collection] = {}
    
    async def _get_collection(self, name: str) -> Collection:
        """Get or create collection"""
        if name not in self.collections:
            self.collections[name] = self.client.get_or_create_collection(name)
        return self.collections[name]
    
    async def add_documents(
        self, 
        documents: List[Dict[str, Any]],
        embeddings: List[List[float]],
        collection_name: str = "default"
    ) -> List[str]:
        collection = await self._get_collection(collection_name)
        
        ids = [doc.get("id", generate_id()) for doc in documents]
        metadatas = [{k: v for k, v in doc.items() if k != "id"} for doc in documents]
        
        collection.add(
            ids=ids,
            embeddings=embeddings,
            metadatas=metadatas
        )
        
        return ids
    
    async def search(
        self, 
        query_embedding: List[float],
        top_k: int = 10,
        filters: Dict[str, Any] = {},
        collection_name: str = "default"
    ) -> List[Dict[str, Any]]:
        collection = await self._get_collection(collection_name)
        
        results = collection.query(
            query_embeddings=[query_embedding],
            n_results=top_k,
            where=filters if filters else None
        )
        
        return [
            {
                "id": results["ids"][0][i],
                "metadata": results["metadatas"][0][i],
                "distance": results["distances"][0][i]
            }
            for i in range(len(results["ids"][0]))
        ]
```

---

## Research Workspace UI Architecture

### Workspace Components

```typescript
// Workspace structure
interface Workspace {
  project: Project;
  activeSession?: ResearchSession;
  view: WorkspaceView;
}

type WorkspaceView = 
  | "overview"
  | "chat"
  | "graph"
  | "timeline"
  | "sources"
  | "claims"
  | "evidence"
  | "experiments"
  | "reports"
  | "presentations"
  | "podcasts"
  | "citations"
  | "notes"
  | "bookmarks"
  | "activity"
  | "queue";

// Workspace state management
interface WorkspaceState {
  project: Project | null;
  sessions: ResearchSession[];
  papers: Paper[];
  claims: Claim[];
  experiments: Experiment[];
  reports: Report[];
  presentations: Presentation[];
  podcasts: PodcastScript[];
  notes: ResearchNote[];
  bookmarks: Bookmark[];
  timeline: TimelineEvent[];
  activeView: WorkspaceView;
  loading: boolean;
  error: string | null;
}
```

### Workspace Layout

```
┌─────────────────────────────────────────────────────────────────┐
│  Research OS - [Project Name]                    [User] [Settings]│
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │ Navigation Sidebar                                        │  │
│  │                                                           │  │
│  │ 📊 Overview                                               │  │
│  │ 💬 Research Chat                                          │  │
│  │ 🕸️ Knowledge Graph                                        │  │
│  │ 📅 Timeline                                               │  │
│  │                                                           │  │
│  │ 📚 Sources                                                │  │
│  │ ✅ Claims                                                 │  │
│  │ 🔍 Evidence                                               │  │
│  │ 🧪 Experiments                                            │  │
│  │                                                           │  │
│  │ 📄 Reports                                                │  │
│  │ 🎨 Presentations                                          │  │
│  │ 🎙️ Podcasts                                               │  │
│  │ 📝 Citations                                              │  │
│  │                                                           │  │
│  │ 📝 Notes                                                  │  │
│  │ 🔖 Bookmarks                                              │  │
│  │ 📈 Activity                                               │  │
│  │ 📖 Reading Queue                                          │  │
│  │                                                           │  │
│  └───────────────────────────────────────────────────────────┘  │
│                                                                 │
│  ┌───────────────────────────────────────────────────────────┐  │
│  │ Main Content Area                                          │  │
│  │                                                           │  │
│  │  [Dynamic content based on active view]                   │  │
│  │                                                           │  │
│  └───────────────────────────────────────────────────────────┘  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## API Architecture

### REST API Endpoints

```python
# Project Management
POST   /api/projects                    # Create project
GET    /api/projects                    # List projects
GET    /api/projects/{id}               # Get project
PUT    /api/projects/{id}               # Update project
DELETE /api/projects/{id}               # Delete project

# Session Management
POST   /api/projects/{id}/sessions      # Create session
GET    /api/projects/{id}/sessions      # List sessions
GET    /api/sessions/{id}               # Get session
PUT    /api/sessions/{id}               # Update session
DELETE /api/sessions/{id}               # Delete session
POST   /api/sessions/{id}/resume       # Resume session

# Research Operations
POST   /api/sessions/{id}/research      # Start research
GET    /api/sessions/{id}/stream        # SSE stream
POST   /api/sessions/{id}/cancel       # Cancel session

# Knowledge Graph
GET    /api/projects/{id}/graph        # Get knowledge graph
POST   /api/projects/{id}/graph/query  # Query graph
GET    /api/projects/{id}/graph/nodes  # Get nodes
GET    /api/projects/{id}/graph/edges  # Get edges

# Papers
GET    /api/projects/{id}/papers       # List papers
POST   /api/projects/{id}/papers       # Add paper
GET    /api/papers/{id}                # Get paper
PUT    /api/papers/{id}                # Update paper
DELETE /api/papers/{id}                # Delete paper

# Claims
GET    /api/projects/{id}/claims      # List claims
POST   /api/projects/{id}/claims      # Add claim
GET    /api/claims/{id}                # Get claim
PUT    /api/claims/{id}                # Update claim

# Experiments
GET    /api/projects/{id}/experiments  # List experiments
POST   /api/projects/{id}/experiments  # Create experiment
GET    /api/experiments/{id}           # Get experiment
PUT    /api/experiments/{id}           # Update experiment

# Reports
GET    /api/projects/{id}/reports      # List reports
POST   /api/reports                    # Generate report
GET    /api/reports/{id}               # Get report
DELETE /api/reports/{id}               # Delete report

# Presentations
GET    /api/projects/{id}/presentations # List presentations
POST   /api/presentations              # Generate presentation
GET    /api/presentations/{id}         # Get presentation
DELETE /api/presentations/{id}         # Delete presentation

# Podcasts
GET    /api/projects/{id}/podcasts     # List podcasts
POST   /api/podcasts                   # Generate podcast
GET    /api/podcasts/{id}              # Get podcast
DELETE /api/podcasts/{id}              # Delete podcast

# Vector Search
POST   /api/search                     # Semantic search
POST   /api/search/papers              # Search papers
POST   /api/search/claims              # Search claims
POST   /api/search/notes               # Search notes

# Agent Registry
GET    /api/agents                     # List agents
POST   /api/agents                     # Register agent
GET    /api/agents/{id}                # Get agent
DELETE /api/agents/{id}                # Unregister agent
POST   /api/agents/{id}/execute        # Execute agent

# Event Stream
GET    /api/events/stream              # SSE event stream
GET    /api/events                     # Get event history
```

---

## Authentication & Authorization

### Auth Architecture

```python
class AuthService:
    """Authentication and authorization service"""
    
    def __init__(self, db: Database, jwt_secret: str):
        self.db = db
        self.jwt_secret = jwt_secret
    
    async def register(
        self, 
        email: str, 
        password: str,
        name: str
    ) -> User:
        """Register a new user"""
        hashed_password = hash_password(password)
        user = User(
            id=generate_id(),
            email=email,
            password_hash=hashed_password,
            name=name,
            created_at=datetime.utcnow()
        )
        await self.db.save_user(user)
        return user
    
    async def login(
        self, 
        email: str, 
        password: str
    ) -> Tuple[User, str]:
        """Login and return user with JWT token"""
        user = await self.db.get_user_by_email(email)
        if not user or not verify_password(password, user.password_hash):
            raise AuthenticationError("Invalid credentials")
        
        token = generate_jwt_token(user.id, self.jwt_secret)
        return user, token
    
    async def verify_token(self, token: str) -> Optional[User]:
        """Verify JWT token and return user"""
        try:
            payload = decode_jwt_token(token, self.jwt_secret)
            user_id = payload["user_id"]
            return await self.db.get_user(user_id)
        except:
            return None
    
    async def authorize(
        self, 
        user_id: str, 
        resource_type: str,
        resource_id: str,
        action: str
    ) -> bool:
        """Check if user has permission for action"""
        # Implement RBAC or ABAC
        return True
```

---

## Deployment Architecture

### Production Deployment

```
┌─────────────────────────────────────────────────────────────────┐
│                        Load Balancer                            │
└─────────────────────────────────────────────────────────────────┘
                              │
              ┌───────────────┼───────────────┐
              │               │               │
┌─────────────────────┐ ┌─────────────────────┐ ┌─────────────────────┐
│   API Server 1      │ │   API Server 2      │ │   API Server N      │
│   (FastAPI)         │ │   (FastAPI)         │ │   (FastAPI)         │
└─────────────────────┘ └─────────────────────┘ └─────────────────────┘
              │               │               │
              └───────────────┼───────────────┘
                              │
        ┌─────────────────────┼─────────────────────┐
        │                     │                     │
┌──────────────────┐ ┌──────────────────┐ ┌──────────────────┐
│   PostgreSQL     │ │   Redis Cache    │ │   Vector DB      │
│   (Primary Data) │ │   (Cache/Queue)  │ │   (ChromaDB)     │
└──────────────────┘ └──────────────────┘ └──────────────────┘
        │                     │                     │
        └─────────────────────┼─────────────────────┘
                              │
                    ┌──────────────────┐
                    │   File Storage   │
                    │   (S3/MinIO)     │
                    └──────────────────┘
```

---

## Monitoring & Observability

### Metrics Collection

```python
class MetricsCollector:
    """Collect and expose system metrics"""
    
    def __init__(self):
        self.metrics: Dict[str, Any] = {
            "requests_total": 0,
            "requests_active": 0,
            "request_duration": [],
            "agent_executions": {},
            "plugin_status": {},
            "database_queries": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "vector_searches": 0,
            "errors": []
        }
    
    async def increment_counter(self, name: str, tags: Dict[str, str] = {}) -> None:
        """Increment a counter metric"""
        key = f"{name}.{','.join(f'{k}={v}' for k, v in tags.items())}"
        self.metrics[key] = self.metrics.get(key, 0) + 1
    
    async def record_timing(self, name: str, duration: float) -> None:
        """Record a timing metric"""
        if name not in self.metrics:
            self.metrics[name] = []
        self.metrics[name].append(duration)
    
    async def record_error(self, error: Exception, context: Dict[str, Any]) -> None:
        """Record an error"""
        self.metrics["errors"].append({
            "error": str(error),
            "type": type(error).__name__,
            "context": context,
            "timestamp": datetime.utcnow().isoformat()
        })
    
    def get_metrics(self) -> Dict[str, Any]:
        """Get all metrics"""
        return self.metrics
```

---

## Testing Strategy

### Test Layers

```
┌─────────────────────────────────────────────────────────────────┐
│                        E2E Tests                                │
│  Full workflow tests with real components                        │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│                      Integration Tests                           │
│  Test component interactions with test doubles                    │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│                       Unit Tests                                 │
│  Test individual functions and classes in isolation              │
└─────────────────────────────────────────────────────────────────┘
```

### Test Structure

```python
# Unit tests
tests/
  units/
    agents/
      test_planner.py
      test_retrieval.py
    engines/
      test_analysis.py
      test_experiment.py
    plugins/
      test_registry.py

# Integration tests
tests/
  integration/
    test_workflow.py
    test_graph_operations.py
    test_vector_search.py

# E2E tests
tests/
  e2e/
    test_full_research.py
    test_project_lifecycle.py
    test_multi_user.py
```

---

## Migration Strategy

### Phase 1: Foundation (Weeks 1-2)
- Implement plugin interface
- Create agent registry
- Set up event bus
- Migrate existing agents to plugins

### Phase 2: Project Management (Weeks 3-4)
- Implement project manager
- Create database schema
- Build project CRUD APIs
- Migrate session data

### Phase 3: Workspace UI (Weeks 5-6)
- Design workspace components
- Build navigation
- Implement overview view
- Add project switching

### Phase 4: Core Engines (Weeks 7-10)
- Implement retrieval engine
- Implement analysis engine
- Implement experiment engine
- Integrate with agent registry

### Phase 5: Output Engines (Weeks 11-13)
- Implement report engine
- Implement presentation engine
- Implement podcast engine
- Implement citation engine

### Phase 6: Advanced Features (Weeks 14-16)
- Implement vector database
- Add semantic search
- Build research chat
- Create reading queue

### Phase 7: Production Readiness (Weeks 17-18)
- Add authentication
- Implement authorization
- Set up monitoring
- Performance optimization

### Phase 8: Testing & Validation (Weeks 19-20)
- Comprehensive testing
- Performance benchmarking
- Security audit
- Documentation completion
