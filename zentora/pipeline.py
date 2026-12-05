"""
Zentora AI Pipeline Orchestrator

Coordinates all 7 stages of the canonical pipeline.
"""

from typing import Optional, Callable
from zentora.semantic_graph import SemanticScreenGraph
from zentora.screen_state import ScreenStateAcquisition
from zentora.change_detector import ChangeDetector
from zentora.task_model import TaskModel
from zentora.output_generator import OutputGenerator
from zentora.action_layer import ActionLayer
from zentora.vision_fallback import VisionFallback


class ZentoraPipeline:
    """
    Main pipeline orchestrator for Zentora AI.
    Coordinates all 7 stages of the canonical pipeline.
    """
    
    def __init__(self):
        # Stage 2: Semantic Screen Graph (single source of truth)
        self.graph = SemanticScreenGraph()
        
        # Stage 4: Task Model
        self.task_model = TaskModel()
        
        # Stage 5: Output Generator
        self.output_generator = OutputGenerator(self.task_model)
        
        # Stage 3: Change Detector
        self.change_detector = ChangeDetector()
        
        # Stage 6: Action Layer
        self.action_layer = ActionLayer(
            self.graph,
            self.output_generator,
            self.change_detector,
            self.task_model
        )
        
        # Stage 7: Vision Fallback (strictly limited)
        self.vision_fallback = VisionFallback(self.graph)
        
        # Stage 1: Screen State Acquisition
        self.acquisition = ScreenStateAcquisition(
            self.graph,
            callback=self._on_state_change
        )
        
        self._running = False
    
    def start(self) -> None:
        """Start the continuous pipeline"""
        if self._running:
            return
        
        self._running = True
        self.acquisition.start()
        print("[INFO] Zentora AI pipeline started")
    
    def stop(self) -> None:
        """Stop the pipeline"""
        if not self._running:
            return
        
        self._running = False
        self.acquisition.stop()
        print("[INFO] Zentora AI pipeline stopped")
    
    def _on_state_change(self, event_type: str, data: dict) -> None:
        """Callback when screen state changes"""
        # Stage 3: Detect changes
        changes = self.change_detector.detect_changes(self.graph)
        
        # Stage 4: Update task model
        self.task_model.infer_task(self.graph)
        
        # Stage 7: Check if vision fallback is needed
        if self.vision_fallback.should_use_vision(self.graph):
            vision_nodes = self.vision_fallback.process_with_vision()
            if vision_nodes:
                self.vision_fallback.merge_vision_nodes(vision_nodes)
                # Re-detect changes after vision merge
                changes = self.change_detector.detect_changes(self.graph)
    
    def execute_command(self, command: str) -> str:
        """
        Execute a user command via the action layer.
        
        Commands:
        - "explain this screen"
        - "what changed?"
        - "why is this disabled?"
        - "jump to main content"
        """
        return self.action_layer.execute_command(command)
    
    def get_graph(self) -> SemanticScreenGraph:
        """Get the current semantic screen graph"""
        return self.graph
    
    def get_changes(self) -> list:
        """Get the last detected changes"""
        return self.action_layer.get_last_changes()
    
    def is_running(self) -> bool:
        """Check if pipeline is running"""
        return self._running
