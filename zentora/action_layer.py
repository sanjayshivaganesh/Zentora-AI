"""
Stage 6: Action Layer

Supports commands such as:
- "Explain this screen"
- "What changed?"
- "Why is this disabled?"
- "Jump to main content"

Commands operate on the semantic graph, not pixels.
"""

from typing import Optional, List, Callable
from zentora.semantic_graph import SemanticScreenGraph
from zentora.output_generator import OutputGenerator
from zentora.change_detector import ChangeDetector, Change
from zentora.task_model import TaskModel


class ActionLayer:
    """
    Action layer that processes user commands.
    All commands operate on the semantic graph.
    """
    
    def __init__(self, graph: SemanticScreenGraph, output_generator: OutputGenerator,
                 change_detector: ChangeDetector, task_model: TaskModel):
        self.graph = graph
        self.output_generator = output_generator
        self.change_detector = change_detector
        self.task_model = task_model
        self._last_changes: List[Change] = []
    
    def execute_command(self, command: str) -> str:
        """
        Execute a user command and return the response.
        
        Supported commands:
        - "explain this screen" / "explain screen" / "what's on screen"
        - "what changed?" / "what's new?"
        - "why is this disabled?" / "why disabled?"
        - "jump to main content" / "main content"
        """
        command_lower = command.lower().strip()
        
        # Explain this screen
        if any(phrase in command_lower for phrase in 
               ["explain this screen", "explain screen", "what's on screen", 
                "what is on screen", "describe screen"]):
            return self._command_explain_screen()
        
        # What changed
        elif any(phrase in command_lower for phrase in 
                 ["what changed", "what's new", "what changed?", "changes"]):
            return self._command_what_changed()
        
        # Why disabled
        elif any(phrase in command_lower for phrase in 
                 ["why is this disabled", "why disabled", "why is disabled"]):
            return self._command_why_disabled()
        
        # Jump to main content
        elif any(phrase in command_lower for phrase in 
                 ["jump to main content", "main content", "go to main"]):
            return self._command_jump_to_main()
        
        # Unknown command
        else:
            return f"Unknown command: {command}. Available commands: explain screen, what changed, why disabled, jump to main content"
    
    def _command_explain_screen(self) -> str:
        """Execute 'Explain this screen' command"""
        # Update task model
        self.task_model.infer_task(self.graph)
        
        # Generate explanation
        explanation = self.output_generator.explain_screen(self.graph)
        return explanation
    
    def _command_what_changed(self) -> str:
        """Execute 'What changed?' command"""
        # Detect changes
        changes = self.change_detector.detect_changes(self.graph)
        self._last_changes = changes
        
        # Generate explanation
        explanation = self.output_generator.explain_changes(changes)
        return explanation
    
    def _command_why_disabled(self) -> str:
        """Execute 'Why is this disabled?' command"""
        # Find focused element
        focused = self.graph.get_focused_node()
        if not focused:
            return "No element is currently focused. Focus an element first."
        
        # Check if it's disabled
        if UIState.DISABLED not in focused.states:
            return f"{focused.label or focused.role} is not disabled."
        
        # Explain why
        explanation = self.output_generator.explain_why_disabled(focused.id, self.graph)
        if explanation:
            return explanation
        else:
            return f"{focused.label or focused.role} is disabled, but the reason is unclear."
    
    def _command_jump_to_main(self) -> str:
        """Execute 'Jump to main content' command"""
        # Find main content area
        # Look for common main content indicators
        main_candidates = []
        
        # Look for document, article, main regions
        for node in self.graph.get_visible_nodes():
            if node.role in ["document", "article", "main"]:
                main_candidates.append(node)
            elif node.group and "main" in node.group.lower():
                main_candidates.append(node)
            elif node.label and "main" in node.label.lower():
                main_candidates.append(node)
        
        if not main_candidates:
            # Fallback: find largest text/document node
            text_nodes = self.graph.get_nodes_by_role("document")
            if not text_nodes:
                text_nodes = self.graph.get_nodes_by_role("text")
            
            if text_nodes:
                # Get the one with most content (heuristic: most children or largest)
                main_candidates = text_nodes
        
        if main_candidates:
            # Focus the first main candidate
            main_node = main_candidates[0]
            self.graph.set_focus(main_node.id)
            return f"Jumped to main content: {main_node.label or main_node.role}"
        else:
            return "Could not find main content area."
    
    def get_last_changes(self) -> List[Change]:
        """Get the last detected changes"""
        return self._last_changes
