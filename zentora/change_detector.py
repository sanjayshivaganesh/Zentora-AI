"""
Stage 3: Change Detection & Causality

Diffs graph states to detect:
- Structural changes (modals, panels)
- State changes (disabled buttons, errors)
- Focus shifts

Each change is classified with:
- what changed
- why it likely changed
- whether it blocks progress
"""

from typing import List, Optional
from datetime import datetime
from zentora.semantic_graph import (
    SemanticScreenGraph, Change, ChangeType, UINode, UIState
)


class ChangeDetector:
    """
    Detects and classifies changes in the semantic screen graph.
    """
    
    def __init__(self):
        self.previous_graph: Optional[SemanticScreenGraph] = None
    
    def detect_changes(self, current_graph: SemanticScreenGraph) -> List[Change]:
        """
        Detect changes between previous and current graph state.
        
        Returns a list of classified changes with causality analysis.
        """
        if self.previous_graph is None:
            # First run - no changes to detect
            self.previous_graph = self._clone_graph(current_graph)
            return []
        
        # Compute base diff
        changes = self.previous_graph.compute_diff(current_graph)
        
        # Classify and enrich changes
        enriched_changes = []
        for change in changes:
            enriched = self._classify_change(change, self.previous_graph, current_graph)
            enriched_changes.append(enriched)
        
        # Update previous graph
        self.previous_graph = self._clone_graph(current_graph)
        
        return enriched_changes
    
    def _classify_change(self, change: Change, old_graph: SemanticScreenGraph, 
                        new_graph: SemanticScreenGraph) -> Change:
        """Classify a change and determine causality and blocking status"""
        
        # Analyze structural changes
        if change.change_type == ChangeType.STRUCTURAL:
            change = self._analyze_structural_change(change, old_graph, new_graph)
        
        # Analyze state changes
        elif change.change_type == ChangeType.STATE:
            change = self._analyze_state_change(change, old_graph, new_graph)
        
        # Analyze focus changes
        elif change.change_type == ChangeType.FOCUS:
            change = self._analyze_focus_change(change, old_graph, new_graph)
        
        # Analyze content changes
        elif change.change_type == ChangeType.CONTENT:
            change = self._analyze_content_change(change, old_graph, new_graph)
        
        return change
    
    def _analyze_structural_change(self, change: Change, old_graph: SemanticScreenGraph,
                                   new_graph: SemanticScreenGraph) -> Change:
        """Analyze structural changes (modals, panels, etc.)"""
        node = new_graph.get_node(change.node_id) if change.node_id in new_graph.nodes else None
        
        if not node:
            # Node was removed
            old_node = old_graph.get_node(change.node_id)
            if old_node:
                # Check if it was a modal or important element
                if old_node.role in ["dialog", "alert", "modal"]:
                    change.likely_cause = "User closed modal or dialog"
                    change.blocks_progress = False
                elif old_node.role == "button" and UIState.FOCUSED in old_node.states:
                    change.likely_cause = "User activated button, triggering navigation"
                    change.blocks_progress = False
        else:
            # Node was added
            if node.role in ["dialog", "alert", "modal"]:
                change.likely_cause = "Application opened modal or dialog"
                change.blocks_progress = True  # Modals typically block
                change.description = f"Modal appeared: {node.label or node.role}"
            elif node.role == "alert":
                change.likely_cause = "Application displayed alert"
                change.blocks_progress = True
                change.description = f"Alert: {node.label or node.role}"
            elif node.role == "panel":
                change.likely_cause = "Panel or section expanded"
                change.blocks_progress = False
        
        return change
    
    def _analyze_state_change(self, change: Change, old_graph: SemanticScreenGraph,
                              new_graph: SemanticScreenGraph) -> Change:
        """Analyze state changes (disabled, errors, etc.)"""
        node = new_graph.get_node(change.node_id)
        if not node:
            return change
        
        # Check for error states
        if UIState.INVALID in node.states:
            change.likely_cause = "Validation error or invalid input"
            change.blocks_progress = True
            change.description = f"{node.label or node.role} has an error"
        
        # Check for disabled states
        elif UIState.DISABLED in node.states:
            change.likely_cause = "Element disabled, possibly due to missing required input"
            change.blocks_progress = True
            change.description = f"{node.label or node.role} is disabled"
        
        # Check for loading states
        elif UIState.LOADING in node.states:
            change.likely_cause = "Element is loading or processing"
            change.blocks_progress = True
            change.description = f"{node.label or node.role} is loading"
        
        # Check for focus
        elif UIState.FOCUSED in node.states:
            change.likely_cause = "User navigated to this element"
            change.blocks_progress = False
        
        return change
    
    def _analyze_focus_change(self, change: Change, old_graph: SemanticScreenGraph,
                             new_graph: SemanticScreenGraph) -> Change:
        """Analyze focus changes"""
        old_focus = old_graph.get_focused_node()
        new_focus = new_graph.get_focused_node()
        
        if new_focus:
            # Focus moved to a new element
            if new_focus.role == "textbox" or new_focus.role == "edit":
                change.likely_cause = "User is entering text"
            elif new_focus.role == "button":
                change.likely_cause = "User is about to activate a button"
            elif new_focus.role == "link":
                change.likely_cause = "User is navigating to a link"
        
        change.blocks_progress = False
        return change
    
    def _analyze_content_change(self, change: Change, old_graph: SemanticScreenGraph,
                                new_graph: SemanticScreenGraph) -> Change:
        """Analyze content changes"""
        node = new_graph.get_node(change.node_id)
        if not node:
            return change
        
        # If it's a textbox with value change
        if node.role in ["textbox", "edit"] and change.old_value != change.new_value:
            change.likely_cause = "User entered or modified text"
            change.blocks_progress = False
        
        # If it's a label or text content
        elif node.role == "text" and change.old_value != change.new_value:
            change.likely_cause = "Application updated displayed text"
            change.blocks_progress = False
        
        return change
    
    def _clone_graph(self, graph: SemanticScreenGraph) -> SemanticScreenGraph:
        """Create a deep copy of the graph for comparison"""
        clone = SemanticScreenGraph()
        for node_id, node in graph.nodes.items():
            # Create a new node with copied data
            new_node = UINode(
                id=node.id,
                role=node.role,
                label=node.label,
                value=node.value,
                bounds=node.bounds,
                states=node.states.copy(),
                parent_id=node.parent_id,
                children_ids=node.children_ids.copy(),
                order=node.order,
                group=node.group,
                metadata=node.metadata.copy(),
                timestamp=node.timestamp
            )
            clone.add_node(new_node)
        
        # Copy edges
        for edge in graph.edges:
            from zentora.semantic_graph import GraphEdge
            clone.add_edge(GraphEdge(
                source_id=edge.source_id,
                target_id=edge.target_id,
                edge_type=edge.edge_type,
                weight=edge.weight
            ))
        
        clone.focused_node_id = graph.focused_node_id
        clone.root_node_id = graph.root_node_id
        
        return clone
    
    def reset(self) -> None:
        """Reset the detector (clear previous state)"""
        self.previous_graph = None
