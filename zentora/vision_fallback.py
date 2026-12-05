"""
Stage 7: Vision Fallback (Strictly Limited)

Screenshot + vision models may be used only when:
- accessibility metadata is missing
- canvas or custom-drawn UI is detected

Vision output must be converted into semantic nodes and merged into the graph.
Verbatim image narration is forbidden.
"""

from typing import Optional, List
from zentora.semantic_graph import SemanticScreenGraph, UINode, Bounds, UIState
import traceback

# Optional imports for vision fallback
try:
    from PIL import Image
    import pyautogui
    _have_vision = True
except ImportError:
    _have_vision = False

try:
    import pytesseract
    _have_ocr = True
except ImportError:
    _have_ocr = False
    pytesseract = None


class VisionFallback:
    """
    Strictly limited vision fallback.
    Only used when accessibility metadata is missing.
    Vision output is converted to semantic nodes, not narrated.
    """
    
    def __init__(self, graph: SemanticScreenGraph):
        self.graph = graph
        self._enabled = _have_vision and _have_ocr
    
    def should_use_vision(self, graph: SemanticScreenGraph) -> bool:
        """
        Determine if vision fallback should be used.
        Only when:
        1. Accessibility metadata is missing (few nodes)
        2. Canvas or custom-drawn UI is detected
        """
        if not self._enabled:
            return False
        
        # Check if we have very few nodes (likely missing metadata)
        visible_nodes = graph.get_visible_nodes()
        if len(visible_nodes) < 5:
            return True
        
        # Check for canvas elements (would need specific detection)
        # For now, we'll be conservative and only use when explicitly needed
        
        return False
    
    def process_with_vision(self, hwnd: Optional[int] = None) -> List[UINode]:
        """
        Process screen with vision and convert to semantic nodes.
        Returns list of nodes to merge into graph.
        """
        if not self._enabled:
            return []
        
        try:
            # Capture screenshot
            if hwnd:
                # Capture specific window
                img = self._capture_window(hwnd)
            else:
                # Capture active window
                img = self._capture_active_window()
            
            if not img:
                return []
            
            # Use OCR to extract text regions
            text_regions = self._extract_text_regions(img)
            
            # Convert to semantic nodes
            nodes = []
            for idx, (text, bounds) in enumerate(text_regions):
                if not text or len(text.strip()) < 2:
                    continue
                
                # Determine role based on text content
                role = self._infer_role_from_text(text)
                
                node = UINode(
                    id=f"vision_{idx}_{hash(text)}",
                    role=role,
                    label=text.strip(),
                    bounds=bounds,
                    metadata={"source": "vision_fallback", "method": "ocr"}
                )
                nodes.append(node)
            
            return nodes
            
        except Exception as e:
            print(f"[ERROR] Vision fallback failed: {e}")
            traceback.print_exc()
            return []
    
    def _capture_active_window(self) -> Optional[Image.Image]:
        """Capture the active window"""
        if not _have_vision:
            return None
        
        try:
            import pygetwindow as gw
            active = gw.getActiveWindow()
            if active:
                bbox = (active.left, active.top, active.width, active.height)
                img = pyautogui.screenshot(region=bbox)
                return img
        except Exception as e:
            print(f"[ERROR] Failed to capture active window: {e}")
        
        return None
    
    def _capture_window(self, hwnd: int) -> Optional[Image.Image]:
        """Capture a specific window by handle"""
        if not _have_vision:
            return None
        
        try:
            import win32gui
            rect = win32gui.GetWindowRect(hwnd)
            bbox = (rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
            img = pyautogui.screenshot(region=bbox)
            return img
        except Exception as e:
            print(f"[ERROR] Failed to capture window: {e}")
        
        return None
    
    def _extract_text_regions(self, img: Image.Image) -> List[tuple]:
        """
        Extract text regions from image using OCR.
        Returns list of (text, bounds) tuples.
        """
        if not _have_ocr or not pytesseract:
            return []
        
        try:
            # Use pytesseract to get text with bounding boxes
            data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
            
            text_regions = []
            current_text = []
            current_bounds = None
            
            for i in range(len(data['text'])):
                text = data['text'][i].strip()
                if not text:
                    continue
                
                x = data['left'][i]
                y = data['top'][i]
                w = data['width'][i]
                h = data['height'][i]
                conf = data['conf'][i]
                
                # Filter low confidence
                if conf < 30:
                    continue
                
                bounds = Bounds(x=x, y=y, width=w, height=h)
                
                # Group nearby text
                if current_bounds and self._bounds_nearby(bounds, current_bounds):
                    current_text.append(text)
                    # Expand bounds
                    current_bounds = Bounds(
                        x=min(current_bounds.x, bounds.x),
                        y=min(current_bounds.y, bounds.y),
                        width=max(current_bounds.x + current_bounds.width, 
                                 bounds.x + bounds.width) - min(current_bounds.x, bounds.x),
                        height=max(current_bounds.y + current_bounds.height,
                                  bounds.y + bounds.height) - min(current_bounds.y, bounds.y)
                    )
                else:
                    # Save previous group
                    if current_text:
                        text_regions.append((" ".join(current_text), current_bounds))
                    
                    # Start new group
                    current_text = [text]
                    current_bounds = bounds
            
            # Save last group
            if current_text and current_bounds:
                text_regions.append((" ".join(current_text), current_bounds))
            
            return text_regions
            
        except Exception as e:
            print(f"[ERROR] OCR text extraction failed: {e}")
            return []
    
    def _bounds_nearby(self, b1: Bounds, b2: Bounds, threshold: int = 20) -> bool:
        """Check if two bounds are nearby (for grouping)"""
        # Check horizontal proximity
        h_near = abs((b1.x + b1.width/2) - (b2.x + b2.width/2)) < threshold
        # Check vertical proximity (same line)
        v_near = abs(b1.y - b2.y) < threshold * 2
        return h_near and v_near
    
    def _infer_role_from_text(self, text: str) -> str:
        """Infer semantic role from text content"""
        text_lower = text.lower()
        
        # Button indicators
        if any(word in text_lower for word in ["button", "click", "submit", "ok", "cancel", "save"]):
            return "button"
        
        # Link indicators
        if text.startswith("http") or "www." in text_lower or ".com" in text_lower:
            return "link"
        
        # Input field indicators (would need context)
        # For now, default to text
        
        return "text"
    
    def merge_vision_nodes(self, nodes: List[UINode], parent_id: Optional[str] = None) -> None:
        """Merge vision-generated nodes into the graph"""
        for node in nodes:
            # Set parent if provided
            if parent_id:
                node.parent_id = parent_id
                # Add containment edge
                from zentora.semantic_graph import GraphEdge
                edge = GraphEdge(
                    source_id=parent_id,
                    target_id=node.id,
                    edge_type="contains"
                )
                self.graph.add_edge(edge)
            
            self.graph.add_node(node)
