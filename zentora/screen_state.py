"""
Stage 1: Screen State Acquisition

Continuously collects signals from:
- OS accessibility APIs (UIA / AX / AT-SPI)
- Browser DOM (when available)
- Focus, keyboard, and window events

Treats this as a live stream, not snapshots.
"""

import threading
import queue
import time
from typing import Optional, Callable, Dict, List
from datetime import datetime
import traceback

try:
    import win32gui
    import win32con
    _have_win32 = True
except ImportError:
    _have_win32 = False
    win32gui = None

try:
    from pywinauto import Application
    _have_pywinauto = True
except ImportError:
    _have_pywinauto = False

from zentora.semantic_graph import UINode, Bounds, UIState, SemanticScreenGraph


class ScreenStateAcquisition:
    """
    Continuously acquires screen state from accessibility APIs.
    This is a live stream, not snapshots.
    """
    
    def __init__(self, graph: SemanticScreenGraph, callback: Optional[Callable] = None):
        """
        Initialize screen state acquisition.
        
        Args:
            graph: The semantic screen graph to populate
            callback: Optional callback when state changes are detected
        """
        self.graph = graph
        self.callback = callback
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.event_queue = queue.Queue()
        self._last_hwnd: Optional[int] = None
        self._poll_interval = 0.1  # Poll every 100ms
        
    def start(self) -> None:
        """Start continuous acquisition"""
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._acquisition_loop, daemon=True)
        self.thread.start()
        print("[INFO] Screen state acquisition started")
    
    def stop(self) -> None:
        """Stop continuous acquisition"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=2.0)
        print("[INFO] Screen state acquisition stopped")
    
    def _acquisition_loop(self) -> None:
        """Main acquisition loop"""
        while self.running:
            try:
                hwnd = self._get_foreground_window()
                if hwnd and hwnd != self._last_hwnd:
                    self._last_hwnd = hwnd
                    self._acquire_window_state(hwnd)
                elif hwnd:
                    # Same window, check for updates
                    self._update_window_state(hwnd)
                
                time.sleep(self._poll_interval)
            except Exception as e:
                print(f"[ERROR] Acquisition loop error: {e}")
                traceback.print_exc()
                time.sleep(1.0)  # Back off on error
    
    def _get_foreground_window(self) -> Optional[int]:
        """Get the foreground window handle"""
        if not _have_win32:
            return None
        try:
            return win32gui.GetForegroundWindow()
        except Exception:
            return None
    
    def _acquire_window_state(self, hwnd: int) -> None:
        """Acquire complete state for a window"""
        try:
            # Clear previous state for this window
            # (In a full implementation, we'd track window-specific graphs)
            
            # Try UIA first (Windows)
            if _have_pywinauto:
                self._acquire_via_uia(hwnd)
            
            # Try DOM if browser
            if self._is_browser_window(hwnd):
                self._acquire_via_dom(hwnd)
            
            # Notify callback
            if self.callback:
                self.callback("window_changed", {"hwnd": hwnd})
                
        except Exception as e:
            print(f"[ERROR] Failed to acquire window state: {e}")
            traceback.print_exc()
    
    def _update_window_state(self, hwnd: int) -> None:
        """Update state for the current window (incremental)"""
        try:
            if _have_pywinauto:
                self._update_via_uia(hwnd)
        except Exception as e:
            print(f"[DEBUG] Window state update error: {e}")
    
    def _acquire_via_uia(self, hwnd: int) -> None:
        """Acquire UI elements via Windows UIA"""
        if not _have_pywinauto:
            return
        
        try:
            app = Application(backend="uia").connect(handle=hwnd, found_index=0)
            dlg = app.window(handle=hwnd)
            
            # Get window title
            try:
                window_title = dlg.window_text()
                if window_title:
                    window_node = UINode(
                        id=f"window_{hwnd}",
                        role="window",
                        label=window_title,
                        bounds=self._get_window_bounds(hwnd)
                    )
                    self.graph.add_node(window_node)
                    self.graph.root_node_id = window_node.id
            except Exception:
                pass
            
            # Traverse descendants
            try:
                descendants = dlg.descendants()
                self._process_uia_elements(descendants, f"window_{hwnd}")
            except Exception as e:
                print(f"[DEBUG] UIA descendants failed: {e}")
                
        except Exception as e:
            print(f"[ERROR] UIA acquisition failed: {e}")
    
    def _update_via_uia(self, hwnd: int) -> None:
        """Update existing nodes via UIA (incremental)"""
        if not _have_pywinauto:
            return
        
        try:
            app = Application(backend="uia").connect(handle=hwnd, found_index=0)
            dlg = app.window(handle=hwnd)
            
            # Check for focus changes
            try:
                focused = dlg.get_focus()
                if focused:
                    focused_id = f"uia_{focused.element_info.handle}"
                    if focused_id in self.graph.nodes:
                        self.graph.set_focus(focused_id)
            except Exception:
                pass
            
            # Update states of existing nodes
            # (In a full implementation, we'd do incremental updates)
            
        except Exception as e:
            print(f"[DEBUG] UIA update failed: {e}")
    
    def _process_uia_elements(self, elements, parent_id: str) -> None:
        """Process UIA elements and add them to the graph"""
        for idx, elem in enumerate(elements):
            try:
                elem_info = elem.element_info
                handle = elem_info.handle
                node_id = f"uia_{handle}"
                
                # Get role
                control_type = elem_info.control_type
                role = self._map_uia_role(control_type)
                
                # Get label
                label = elem_info.name or ""
                
                # Get value (for inputs)
                value = None
                try:
                    if hasattr(elem, 'window_text'):
                        value = elem.window_text()
                except Exception:
                    pass
                
                # Get bounds
                bounds = None
                try:
                    rect = elem_info.rectangle
                    bounds = Bounds(
                        x=rect.left,
                        y=rect.top,
                        width=rect.width(),
                        height=rect.height()
                    )
                except Exception:
                    pass
                
                # Get states
                states = set()
                try:
                    if hasattr(elem, 'is_enabled'):
                        if elem.is_enabled():
                            states.add(UIState.ENABLED)
                        else:
                            states.add(UIState.DISABLED)
                    
                    if hasattr(elem, 'has_keyboard_focus'):
                        if elem.has_keyboard_focus():
                            states.add(UIState.FOCUSED)
                            self.graph.set_focus(node_id)
                except Exception:
                    pass
                
                # Create node
                node = UINode(
                    id=node_id,
                    role=role,
                    label=label,
                    value=value,
                    bounds=bounds,
                    states=states,
                    parent_id=parent_id,
                    order=idx,
                    metadata={"control_type": control_type, "handle": handle}
                )
                
                self.graph.add_node(node)
                
                # Add containment edge
                from zentora.semantic_graph import GraphEdge
                edge = GraphEdge(
                    source_id=parent_id,
                    target_id=node_id,
                    edge_type="contains"
                )
                self.graph.add_edge(edge)
                
            except Exception as e:
                print(f"[DEBUG] Error processing UIA element: {e}")
                continue
    
    def _map_uia_role(self, control_type: str) -> str:
        """Map UIA control type to semantic role"""
        if not control_type:
            # Some providers return None or empty control types; treat as generic region
            return "region"
        role_map = {
            "Button": "button",
            "Edit": "textbox",
            "Text": "text",
            "Document": "document",
            "ListItem": "listitem",
            "List": "list",
            "MenuItem": "menuitem",
            "Menu": "menu",
            "CheckBox": "checkbox",
            "RadioButton": "radiobutton",
            "ComboBox": "combobox",
            "Tab": "tab",
            "TabItem": "tabpanel",
            "Tree": "tree",
            "TreeItem": "treeitem",
            "Link": "link",
            "Image": "image",
            "Window": "window",
            "Pane": "region",
            "Group": "group",
            "ToolBar": "toolbar",
            "StatusBar": "statusbar",
        }
        try:
            return role_map.get(control_type, control_type.lower())
        except Exception:
            # Extremely defensive; never allow mapping errors to break acquisition
            return "region"
    
    def _get_window_bounds(self, hwnd: int) -> Optional[Bounds]:
        """Get window bounds"""
        if not _have_win32:
            return None
        try:
            rect = win32gui.GetWindowRect(hwnd)
            return Bounds(
                x=rect[0],
                y=rect[1],
                width=rect[2] - rect[0],
                height=rect[3] - rect[1]
            )
        except Exception:
            return None
    
    def _is_browser_window(self, hwnd: int) -> bool:
        """Check if window is a browser"""
        if not _have_win32:
            return False
        try:
            class_name = win32gui.GetClassName(hwnd)
            browser_classes = ["Chrome_WidgetWin_1", "MozillaWindowClass", 
                             "ApplicationFrameWindow", "IEFrame"]
            return any(bc.lower() in class_name.lower() for bc in browser_classes)
        except Exception:
            return False
    
    def _acquire_via_dom(self, hwnd: int) -> None:
        """Acquire UI elements via browser DOM (when available)"""
        # This would integrate with browser automation APIs
        # For now, we rely on UIA which can access browser content
        pass
    
    def get_current_state(self) -> SemanticScreenGraph:
        """Get a snapshot of the current state"""
        return self.graph
