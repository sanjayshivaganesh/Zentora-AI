# Zentora AI Architecture

## Overview

Zentora AI has been rebuilt according to a canonical 7-stage pipeline that provides continuous semantic accessibility for blind users. The previous screenshot-based approach has been **deprecated and removed**.

## Architecture

### Module Structure

The implementation is organized into separate modules for each pipeline stage:

```
zentora/
├── __init__.py              # Package initialization
├── semantic_graph.py        # Stage 2: Semantic Screen Graph
├── screen_state.py          # Stage 1: Screen State Acquisition
├── change_detector.py       # Stage 3: Change Detection & Causality
├── task_model.py           # Stage 4: Intent & Task Modeling
├── output_generator.py      # Stage 5: Reasoned Output
├── action_layer.py         # Stage 6: Action Layer
├── vision_fallback.py      # Stage 7: Vision Fallback (strictly limited)
└── pipeline.py             # Pipeline orchestrator
```

## Pipeline Stages

### Stage 1: Screen State Acquisition (`screen_state.py`)

**Purpose**: Continuously collect signals from accessibility APIs.

**Implementation**:
- Windows UIA (UI Automation) via `pywinauto`
- Browser DOM extraction (when available)
- Focus and window event monitoring
- Continuous polling (100ms interval)

**Key Class**: `ScreenStateAcquisition`
- Runs in background thread
- Populates semantic graph with UI elements
- Detects window changes

### Stage 2: Semantic Screen Graph (`semantic_graph.py`)

**Purpose**: Persistent in-memory semantic screen graph - the single source of truth.

**Data Structures**:
- `UINode`: Represents a UI element (role, label, state, bounds, relationships)
- `GraphEdge`: Relationships between nodes (contains, precedes, groups)
- `Bounds`: Spatial information
- `UIState`: Element states (focused, enabled, disabled, loading, invalid, hidden)

**Key Class**: `SemanticScreenGraph`
- Maintains nodes and edges
- Tracks focus
- Supports queries (by role, state, etc.)
- Computes diffs for change detection

### Stage 3: Change Detection & Causality (`change_detector.py`)

**Purpose**: Detect and classify changes in screen state.

**Change Types**:
- Structural (elements added/removed)
- State (enabled/disabled, errors)
- Focus (focus shifts)
- Content (text/value changes)

**Key Class**: `ChangeDetector`
- Compares graph snapshots
- Classifies changes with causality analysis
- Identifies blocking changes

### Stage 4: Intent & Task Modeling (`task_model.py`)

**Purpose**: Understand user intent to prioritize relevance.

**Task Types**:
- Navigation
- Form Filling
- Coding
- Browsing
- Reading

**Key Class**: `TaskModel`
- Infers current task from screen graph
- Filters nodes by relevance
- Prioritizes important elements

### Stage 5: Reasoned Output (`output_generator.py`)

**Purpose**: Generate high-level explanations, not enumerations.

**Key Class**: `OutputGenerator`
- `explain_screen()`: Main "Explain this screen" output
- `explain_changes()`: What changed and why
- `explain_why_disabled()`: Context-aware explanations
- Focuses on what matters, reduces cognitive load

### Stage 6: Action Layer (`action_layer.py`)

**Purpose**: Process user commands that operate on the semantic graph.

**Supported Commands**:
- "explain this screen" / "explain screen"
- "what changed?" / "what's new?"
- "why is this disabled?"
- "jump to main content"

**Key Class**: `ActionLayer`
- Executes commands via pipeline
- Returns natural language responses
- All operations use semantic graph, not pixels

### Stage 7: Vision Fallback (`vision_fallback.py`)

**Purpose**: Strictly limited vision fallback when accessibility metadata is missing.

**Conditions for Use**:
- Very few nodes detected (< 5)
- Canvas or custom-drawn UI detected
- **Vision output is converted to semantic nodes, not narrated**

**Key Class**: `VisionFallback`
- OCR text extraction
- Converts to `UINode` objects
- Merges into semantic graph
- **Verbatim image narration is forbidden**

## Main Integration (`reader3.py`)

The main application integrates the pipeline:

1. **Initialization**: Creates `ZentoraPipeline` instance
2. **Startup**: Pipeline starts continuous acquisition
3. **Hotkeys**:
   - `R`: Explain this screen (uses pipeline)
   - `C`: What changed? (uses pipeline)
   - Other hotkeys remain for backward compatibility
4. **Shutdown**: Pipeline stops cleanly

## Key Design Principles

1. **Semantic Graph is Single Source of Truth**: All operations use the graph, not raw text or pixels
2. **Separate Modules**: Each stage is a separate module with clear responsibilities
3. **No Screenshot Narration**: Screenshot → LLM → narration is explicitly forbidden
4. **Graceful Degradation**: System degrades to NVDA alone if it fails
5. **Continuous Operation**: Pipeline runs continuously, not on-demand snapshots

## Data Flow

```
Screen State Acquisition (UIA/DOM/Events)
    ↓
Semantic Screen Graph (persistent, in-memory)
    ↓
Change Detection (diffs, causality)
    ↓
Task Modeling (intent, relevance)
    ↓
Output Generation (high-level explanations)
    ↓
Action Layer (user commands)
    ↓
TTS Output (via existing TTS infrastructure)
```

## Vision Fallback Flow

```
Accessibility APIs → Few nodes detected?
    ↓ Yes
Vision Fallback (OCR)
    ↓
Convert to Semantic Nodes
    ↓
Merge into Graph
    ↓
Continue normal pipeline
```

## Migration Notes

- Legacy screenshot-based functions remain but are **not used** by the main flow
- TTS infrastructure (`speak()`, `speech_queue`) is preserved
- Hotkey system is preserved
- Document reading features remain for backward compatibility

## Future Enhancements

1. Enhanced browser DOM integration
2. More sophisticated task inference
3. Additional commands (e.g., "find button", "navigate to")
4. Cross-platform support (macOS AX, Linux AT-SPI)
5. Performance optimizations for large graphs
