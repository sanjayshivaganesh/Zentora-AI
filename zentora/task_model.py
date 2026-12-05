"""
Stage 4: Intent & Task Modeling

Maintains a lightweight task model (navigation, form-filling, coding, browsing).
Uses intent to prioritize relevance and suppress noise.
"""

from typing import Optional, List, Set, Dict
from enum import Enum
from zentora.semantic_graph import SemanticScreenGraph, UINode, UIState


class TaskType(Enum):
    """Types of user tasks"""
    NAVIGATION = "navigation"  # Browsing, moving between screens
    FORM_FILLING = "form_filling"  # Filling out forms
    CODING = "coding"  # Writing code
    BROWSING = "browsing"  # Web browsing
    READING = "reading"  # Reading content
    UNKNOWN = "unknown"


class TaskModel:
    """
    Lightweight task model to understand user intent
    and prioritize relevant information.
    """
    
    def __init__(self):
        self.current_task: TaskType = TaskType.UNKNOWN
        self.task_history: List[TaskType] = []
        self._relevance_keywords: Dict[TaskType, Set[str]] = {
            TaskType.FORM_FILLING: {"form", "input", "submit", "field", "required"},
            TaskType.CODING: {"code", "editor", "function", "class", "variable", "syntax"},
            TaskType.BROWSING: {"link", "url", "page", "browser", "tab"},
            TaskType.NAVIGATION: {"menu", "button", "navigate", "back", "forward"},
            TaskType.READING: {"document", "text", "article", "content", "paragraph"}
        }
    
    def infer_task(self, graph: SemanticScreenGraph) -> TaskType:
        """
        Infer the current task from the screen graph.
        Returns the most likely task type.
        """
        # Analyze nodes to determine task
        task_scores = {task: 0 for task in TaskType}
        
        # Count nodes by role
        role_counts = {}
        for node in graph.get_visible_nodes():
            role = node.role
            role_counts[role] = role_counts.get(role, 0) + 1
        
        # Score based on roles
        if role_counts.get("textbox", 0) > 2 or role_counts.get("edit", 0) > 2:
            task_scores[TaskType.FORM_FILLING] += 3
        if role_counts.get("textbox", 0) > 0:
            task_scores[TaskType.FORM_FILLING] += 1
        
        if role_counts.get("link", 0) > 3:
            task_scores[TaskType.BROWSING] += 3
        if role_counts.get("link", 0) > 0:
            task_scores[TaskType.BROWSING] += 1
        
        if role_counts.get("document", 0) > 0 or role_counts.get("text", 0) > 5:
            task_scores[TaskType.READING] += 2
        
        # Check for coding-related roles (would need specific detection)
        # For now, check for text editors
        focused = graph.get_focused_node()
        if focused and focused.role in ["edit", "textbox"]:
            # Could be coding or form filling
            if role_counts.get("textbox", 0) > 5:
                task_scores[TaskType.CODING] += 2
        
        # Check labels for keywords
        for node in graph.get_visible_nodes():
            label_lower = (node.label or "").lower()
            for task, keywords in self._relevance_keywords.items():
                if any(kw in label_lower for kw in keywords):
                    task_scores[task] += 1
        
        # Determine most likely task
        if max(task_scores.values()) > 0:
            self.current_task = max(task_scores.items(), key=lambda x: x[1])[0]
        else:
            self.current_task = TaskType.UNKNOWN
        
        # Update history
        if not self.task_history or self.task_history[-1] != self.current_task:
            self.task_history.append(self.current_task)
            if len(self.task_history) > 10:
                self.task_history.pop(0)
        
        return self.current_task
    
    def is_relevant(self, node: UINode, graph: SemanticScreenGraph) -> bool:
        """
        Determine if a node is relevant to the current task.
        Used to suppress noise.
        """
        # Always relevant if focused
        if UIState.FOCUSED in node.states:
            return True
        
        # Always relevant if has error
        if UIState.INVALID in node.states:
            return True
        
        # Task-specific relevance
        if self.current_task == TaskType.FORM_FILLING:
            return node.role in ["textbox", "edit", "button", "checkbox", "radiobutton"]
        
        elif self.current_task == TaskType.BROWSING:
            return node.role in ["link", "button", "textbox"]
        
        elif self.current_task == TaskType.READING:
            return node.role in ["text", "document", "heading"]
        
        elif self.current_task == TaskType.NAVIGATION:
            return node.role in ["button", "link", "menuitem"]
        
        # Default: show important elements
        return node.role in ["button", "link", "textbox", "alert", "dialog"]
    
    def get_priority_nodes(self, graph: SemanticScreenGraph) -> List[UINode]:
        """
        Get nodes prioritized by relevance to current task.
        """
        visible_nodes = graph.get_visible_nodes()
        relevant_nodes = [n for n in visible_nodes if self.is_relevant(n, graph)]
        
        # Sort by: focused > errors > task-relevant > others
        def priority_key(node: UINode) -> tuple:
            score = 0
            if UIState.FOCUSED in node.states:
                score += 1000
            if UIState.INVALID in node.states:
                score += 500
            if UIState.DISABLED in node.states:
                score -= 100
            return (-score, node.order)  # Negative for descending
        
        return sorted(relevant_nodes, key=priority_key)
    
    def get_current_task(self) -> TaskType:
        """Get the current inferred task"""
        return self.current_task
