"""
Stage 2: Semantic Screen Graph

Builds and maintains a persistent in-memory semantic screen graph.
This is the single source of truth for screen state.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple
from enum import Enum
from datetime import datetime
import hashlib


class UIState(Enum):
    """UI element states"""
    FOCUSED = "focused"
    ENABLED = "enabled"
    DISABLED = "disabled"
    LOADING = "loading"
    INVALID = "invalid"
    HIDDEN = "hidden"
    CHECKED = "checked"
    UNCHECKED = "unchecked"
    EXPANDED = "expanded"
    COLLAPSED = "collapsed"


class ChangeType(Enum):
    """Types of changes detected"""
    STRUCTURAL = "structural"  # Elements added/removed
    STATE = "state"  # Element state changed
    FOCUS = "focus"  # Focus shifted
    CONTENT = "content"  # Text/content changed
    POSITION = "position"  # Element moved


@dataclass
class Bounds:
    """Spatial bounds of a UI element"""
    x: int
    y: int
    width: int
    height: int
    
    def contains(self, other: 'Bounds') -> bool:
        """Check if this bounds contains another"""
        return (self.x <= other.x and 
                self.y <= other.y and
                self.x + self.width >= other.x + other.width and
                self.y + self.height >= other.y + other.height)
    
    def intersects(self, other: 'Bounds') -> bool:
        """Check if this bounds intersects with another"""
        return not (self.x + self.width < other.x or
                   other.x + other.width < self.x or
                   self.y + self.height < other.y or
                   other.y + other.height < self.y)


@dataclass
class UINode:
    """A node in the semantic screen graph representing a UI element"""
    id: str  # Unique identifier
    role: str  # Accessibility role (button, text, edit, etc.)
    label: str  # Accessible name/label
    value: Optional[str] = None  # Current value (for inputs, etc.)
    bounds: Optional[Bounds] = None  # Spatial bounds
    states: Set[UIState] = field(default_factory=set)  # Current states
    parent_id: Optional[str] = None  # Parent element ID
    children_ids: List[str] = field(default_factory=list)  # Child element IDs
    order: int = 0  # Visual/tab order
    group: Optional[str] = None  # Logical grouping
    metadata: Dict = field(default_factory=dict)  # Additional metadata
    timestamp: datetime = field(default_factory=datetime.now)
    
    def to_dict(self) -> Dict:
        """Convert node to dictionary for serialization"""
        return {
            "id": self.id,
            "role": self.role,
            "label": self.label,
            "value": self.value,
            "bounds": {
                "x": self.bounds.x,
                "y": self.bounds.y,
                "width": self.bounds.width,
                "height": self.bounds.height
            } if self.bounds else None,
            "states": [s.value for s in self.states],
            "parent_id": self.parent_id,
            "children_ids": self.children_ids,
            "order": self.order,
            "group": self.group,
            "metadata": self.metadata,
            "timestamp": self.timestamp.isoformat()
        }
    
    def compute_hash(self) -> str:
        """Compute a hash for change detection"""
        # Sort states using their string values so Enum instances
        # are never compared directly (avoids TypeError on some Python versions)
        try:
            state_part = ",".join(sorted(s.value for s in self.states))
        except Exception:
            # Extremely defensive: fall back to plain string conversion
            state_part = ",".join(sorted(str(s) for s in self.states))
        key = f"{self.role}|{self.label}|{self.value}|{state_part}"
        return hashlib.md5(key.encode()).hexdigest()


@dataclass
class GraphEdge:
    """An edge in the semantic screen graph"""
    source_id: str
    target_id: str
    edge_type: str  # "contains", "precedes", "groups", "controls"
    weight: float = 1.0  # Edge weight/importance


@dataclass
class Change:
    """Represents a detected change in the screen graph"""
    change_type: ChangeType
    node_id: str
    description: str
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    likely_cause: Optional[str] = None  # Why it likely changed
    blocks_progress: bool = False  # Whether this change blocks user progress
    timestamp: datetime = field(default_factory=datetime.now)


class SemanticScreenGraph:
    """
    Persistent in-memory semantic screen graph.
    This is the single source of truth for screen state.
    """
    
    def __init__(self):
        self.nodes: Dict[str, UINode] = {}
        self.edges: List[GraphEdge] = []
        self.focused_node_id: Optional[str] = None
        self.root_node_id: Optional[str] = None
        self._node_hashes: Dict[str, str] = {}  # For change detection
        
    def add_node(self, node: UINode) -> None:
        """Add or update a node in the graph"""
        self.nodes[node.id] = node
        self._node_hashes[node.id] = node.compute_hash()
        
        # Update root if this is the first node or has no parent
        if self.root_node_id is None or node.parent_id is None:
            if node.parent_id is None:
                self.root_node_id = node.id
    
    def remove_node(self, node_id: str) -> None:
        """Remove a node and its edges"""
        if node_id in self.nodes:
            del self.nodes[node_id]
            if node_id in self._node_hashes:
                del self._node_hashes[node_id]
        
        # Remove edges
        self.edges = [e for e in self.edges 
                     if e.source_id != node_id and e.target_id != node_id]
        
        # Update parent's children list
        for node in self.nodes.values():
            if node_id in node.children_ids:
                node.children_ids.remove(node_id)
        
        # Clear focus if focused node was removed
        if self.focused_node_id == node_id:
            self.focused_node_id = None
    
    def add_edge(self, edge: GraphEdge) -> None:
        """Add an edge to the graph"""
        # Remove duplicate edges
        self.edges = [e for e in self.edges 
                     if not (e.source_id == edge.source_id and 
                            e.target_id == edge.target_id and 
                            e.edge_type == edge.edge_type)]
        self.edges.append(edge)
    
    def get_node(self, node_id: str) -> Optional[UINode]:
        """Get a node by ID"""
        return self.nodes.get(node_id)
    
    def get_children(self, node_id: str) -> List[UINode]:
        """Get all children of a node"""
        node = self.get_node(node_id)
        if not node:
            return []
        return [self.nodes[cid] for cid in node.children_ids if cid in self.nodes]
    
    def get_parent(self, node_id: str) -> Optional[UINode]:
        """Get the parent of a node"""
        node = self.get_node(node_id)
        if not node or not node.parent_id:
            return None
        return self.get_node(node.parent_id)
    
    def get_focused_node(self) -> Optional[UINode]:
        """Get the currently focused node"""
        if self.focused_node_id:
            return self.get_node(self.focused_node_id)
        return None
    
    def set_focus(self, node_id: Optional[str]) -> None:
        """Set the focused node"""
        if node_id and node_id not in self.nodes:
            return
        self.focused_node_id = node_id
    
    def get_nodes_by_role(self, role: str) -> List[UINode]:
        """Get all nodes with a specific role"""
        return [node for node in self.nodes.values() if node.role == role]
    
    def get_nodes_by_state(self, state: UIState) -> List[UINode]:
        """Get all nodes with a specific state"""
        return [node for node in self.nodes.values() if state in node.states]
    
    def get_visible_nodes(self) -> List[UINode]:
        """Get all visible (non-hidden) nodes"""
        return [node for node in self.nodes.values() 
                if UIState.HIDDEN not in node.states]
    
    def get_ordered_nodes(self) -> List[UINode]:
        """Get nodes in their visual/tab order"""
        return sorted(self.nodes.values(), key=lambda n: n.order)
    
    def compute_diff(self, other: 'SemanticScreenGraph') -> List[Change]:
        """
        Compute differences between this graph and another.
        Returns a list of changes detected.
        """
        changes = []
        
        # Check for removed nodes
        for node_id in self.nodes:
            if node_id not in other.nodes:
                changes.append(Change(
                    change_type=ChangeType.STRUCTURAL,
                    node_id=node_id,
                    description=f"Element removed: {self.nodes[node_id].label or self.nodes[node_id].role}"
                ))
        
        # Check for added nodes
        for node_id, node in other.nodes.items():
            if node_id not in self.nodes:
                changes.append(Change(
                    change_type=ChangeType.STRUCTURAL,
                    node_id=node_id,
                    description=f"Element added: {node.label or node.role}"
                ))
        
        # Check for modified nodes
        for node_id in self.nodes:
            if node_id in other.nodes:
                old_node = self.nodes[node_id]
                new_node = other.nodes[node_id]
                
                # Check state changes
                old_states = old_node.states
                new_states = new_node.states
                if old_states != new_states:
                    added_states = new_states - old_states
                    removed_states = old_states - new_states
                    state_desc = []
                    if added_states:
                        state_desc.append(f"became {', '.join(s.value for s in added_states)}")
                    if removed_states:
                        state_desc.append(f"no longer {', '.join(s.value for s in removed_states)}")
                    changes.append(Change(
                        change_type=ChangeType.STATE,
                        node_id=node_id,
                        description=f"{old_node.label or old_node.role} {', '.join(state_desc)}"
                    ))
                
                # Check value changes
                if old_node.value != new_node.value:
                    changes.append(Change(
                        change_type=ChangeType.CONTENT,
                        node_id=node_id,
                        description=f"{old_node.label or old_node.role} value changed",
                        old_value=old_node.value,
                        new_value=new_node.value
                    ))
                
                # Check label changes
                if old_node.label != new_node.label:
                    changes.append(Change(
                        change_type=ChangeType.CONTENT,
                        node_id=node_id,
                        description=f"Label changed: {old_node.label} -> {new_node.label}"
                    ))
        
        # Check focus changes
        if self.focused_node_id != other.focused_node_id:
            old_focus = self.get_focused_node()
            new_focus = other.get_focused_node()
            changes.append(Change(
                change_type=ChangeType.FOCUS,
                node_id=other.focused_node_id or "",
                description=f"Focus moved from {old_focus.label if old_focus else 'none'} to {new_focus.label if new_focus else 'none'}"
            ))
        
        return changes
    
    def to_dict(self) -> Dict:
        """Convert graph to dictionary for serialization"""
        return {
            "nodes": {nid: node.to_dict() for nid, node in self.nodes.items()},
            "edges": [
                {
                    "source_id": e.source_id,
                    "target_id": e.target_id,
                    "edge_type": e.edge_type,
                    "weight": e.weight
                }
                for e in self.edges
            ],
            "focused_node_id": self.focused_node_id,
            "root_node_id": self.root_node_id
        }
    
    def clear(self) -> None:
        """Clear the entire graph"""
        self.nodes.clear()
        self.edges.clear()
        self.focused_node_id = None
        self.root_node_id = None
        self._node_hashes.clear()
