"""
Stage 5: Reasoned Output

Generates high-level explanations and summaries, not enumerations.
Output must reduce cognitive load.

Examples:
- "A login error appeared because the password field is empty."
- "A modal is blocking the page."
"""

from typing import List, Optional
from zentora.semantic_graph import (
    SemanticScreenGraph, UINode, UIState, Change
)
from zentora.task_model import TaskModel, TaskType


class OutputGenerator:
    """
    Generates high-level, reasoned explanations from the semantic graph.
    Focuses on what matters, not enumerations.
    """
    
    def __init__(self, task_model: TaskModel):
        self.task_model = task_model
    
    def explain_screen(self, graph: SemanticScreenGraph) -> str:
        """
        Generate a high-level explanation of the current screen.
        This is the main "Explain this screen" output.
        """
        explanations = []
        
        # Get focused element
        focused = graph.get_focused_node()
        if focused:
            explanations.append(f"Focus is on {self._describe_element(focused)}")
        
        # Check for blocking elements (modals, errors)
        blocking = self._find_blocking_elements(graph)
        if blocking:
            for element in blocking:
                explanations.append(self._explain_blocking_element(element))
        
        # Get priority elements based on task
        priority_nodes = self.task_model.get_priority_nodes(graph)
        if priority_nodes and not blocking:
            # Describe key elements
            key_elements = priority_nodes[:5]  # Top 5
            if key_elements:
                element_descriptions = [self._describe_element(e) for e in key_elements]
                if element_descriptions:
                    explanations.append(f"Key elements: {', '.join(element_descriptions)}")
        
        # Describe current task context
        task = self.task_model.get_current_task()
        if task != TaskType.UNKNOWN:
            task_desc = task.value.replace("_", " ")
            explanations.append(f"Context: {task_desc}")
        
        if not explanations:
            return "Screen state acquired. No significant elements detected."
        
        return ". ".join(explanations) + "."
    
    def explain_changes(self, changes: List[Change]) -> str:
        """
        Generate explanations for detected changes.
        Focuses on what changed and why it matters.
        """
        if not changes:
            return "No changes detected."
        
        explanations = []
        
        # Group changes by type
        blocking_changes = [c for c in changes if c.blocks_progress]
        structural_changes = [c for c in changes if c.change_type.value == "structural"]
        state_changes = [c for c in changes if c.change_type.value == "state"]
        focus_changes = [c for c in changes if c.change_type.value == "focus"]
        
        # Prioritize blocking changes
        if blocking_changes:
            for change in blocking_changes[:3]:  # Limit to top 3
                explanations.append(self._explain_change(change))
        
        # Then structural changes
        elif structural_changes:
            for change in structural_changes[:2]:
                explanations.append(self._explain_change(change))
        
        # Then state changes
        elif state_changes:
            for change in state_changes[:2]:
                explanations.append(self._explain_change(change))
        
        # Finally focus changes (less critical)
        elif focus_changes:
            for change in focus_changes[:1]:
                explanations.append(self._explain_change(change))
        
        if not explanations:
            return "Minor changes detected."
        
        return ". ".join(explanations) + "."
    
    def _find_blocking_elements(self, graph: SemanticScreenGraph) -> List[UINode]:
        """Find elements that block user progress"""
        blocking = []
        
        # Modals and dialogs
        for node in graph.get_nodes_by_role("dialog"):
            if UIState.HIDDEN not in node.states:
                blocking.append(node)
        
        for node in graph.get_nodes_by_role("alert"):
            if UIState.HIDDEN not in node.states:
                blocking.append(node)
        
        # Error states
        for node in graph.get_nodes_by_state(UIState.INVALID):
            blocking.append(node)
        
        # Disabled critical elements
        for node in graph.get_nodes_by_state(UIState.DISABLED):
            if node.role in ["button", "link"] and node.label:
                # Only consider labeled buttons/links as potentially blocking
                blocking.append(node)
        
        return blocking
    
    def _explain_blocking_element(self, element: UINode) -> str:
        """Explain why an element is blocking"""
        if element.role == "dialog" or element.role == "alert":
            label = element.label or "dialog"
            return f"A {element.role} is blocking the page: {label}"
        
        elif UIState.INVALID in element.states:
            label = element.label or element.role
            return f"Error in {label}"
        
        elif UIState.DISABLED in element.states:
            label = element.label or element.role
            return f"{label} is disabled"
        
        return f"{element.label or element.role} requires attention"
    
    def _describe_element(self, element: UINode) -> str:
        """Describe an element concisely"""
        parts = []
        
        # Role
        role_desc = element.role
        if role_desc == "textbox":
            role_desc = "text field"
        elif role_desc == "button":
            role_desc = "button"
        elif role_desc == "link":
            role_desc = "link"
        
        # Label
        if element.label:
            parts.append(f"{element.label} ({role_desc})")
        else:
            parts.append(role_desc)
        
        # Value (for inputs)
        if element.value and element.role in ["textbox", "edit"]:
            value_preview = element.value[:20] + "..." if len(element.value) > 20 else element.value
            parts.append(f"with value: {value_preview}")
        
        # States
        state_descs = []
        if UIState.FOCUSED in element.states:
            state_descs.append("focused")
        if UIState.DISABLED in element.states:
            state_descs.append("disabled")
        if UIState.INVALID in element.states:
            state_descs.append("has error")
        if UIState.LOADING in element.states:
            state_descs.append("loading")
        
        if state_descs:
            parts.append("(" + ", ".join(state_descs) + ")")
        
        return " ".join(parts)
    
    def _explain_change(self, change: Change) -> str:
        """Explain a single change"""
        explanation = change.description
        
        # Add causality if available
        if change.likely_cause:
            explanation += f" ({change.likely_cause})"
        
        return explanation
    
    def explain_element(self, node_id: str, graph: SemanticScreenGraph) -> Optional[str]:
        """Explain a specific element"""
        node = graph.get_node(node_id)
        if not node:
            return None
        
        return self._describe_element(node)
    
    def explain_why_disabled(self, node_id: str, graph: SemanticScreenGraph) -> Optional[str]:
        """Explain why an element is disabled"""
        node = graph.get_node(node_id)
        if not node or UIState.DISABLED not in node.states:
            return None
        
        # Try to infer reason
        # Check for required fields that might be empty
        parent = graph.get_parent(node_id)
        if parent:
            siblings = graph.get_children(parent.id)
            for sibling in siblings:
                if sibling.role in ["textbox", "edit"] and not sibling.value:
                    return f"{node.label or node.role} is disabled because required fields are empty"
        
        return f"{node.label or node.role} is disabled"
