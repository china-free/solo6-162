from dataclasses import dataclass, field
from typing import List, Dict, Set, Optional, Tuple
from collections import deque


@dataclass
class GraphEdge:
    from_node: str
    to_node: str
    edge_type: str = 'import'
    metadata: Dict = field(default_factory=dict)


class GraphTraversalEngine:

    def __init__(self):
        self._forward: Dict[str, Set[str]] = {}
        self._reverse: Dict[str, Set[str]] = {}
        self._symbol_to_nodes: Dict[str, Set[str]] = {}
        self._node_to_symbols: Dict[str, Set[str]] = {}
        self._edges: List[GraphEdge] = []

    def add_node(self, node_id: str):
        if node_id not in self._forward:
            self._forward[node_id] = set()
        if node_id not in self._reverse:
            self._reverse[node_id] = set()
        if node_id not in self._node_to_symbols:
            self._node_to_symbols[node_id] = set()

    def add_edge(self, from_node: str, to_node: str, edge_type: str = 'import', metadata: Optional[Dict] = None):
        self.add_node(from_node)
        self.add_node(to_node)
        self._forward[from_node].add(to_node)
        self._reverse[to_node].add(from_node)
        self._edges.append(GraphEdge(
            from_node=from_node,
            to_node=to_node,
            edge_type=edge_type,
            metadata=metadata or {},
        ))

    def register_symbol(self, node_id: str, symbol_name: str):
        self.add_node(node_id)
        self._node_to_symbols[node_id].add(symbol_name)
        if symbol_name not in self._symbol_to_nodes:
            self._symbol_to_nodes[symbol_name] = set()
        self._symbol_to_nodes[symbol_name].add(node_id)

    def get_forward_deps(self, node_id: str) -> Set[str]:
        return set(self._forward.get(node_id, set()))

    def get_reverse_deps(self, node_id: str) -> Set[str]:
        return set(self._reverse.get(node_id, set()))

    def get_nodes_for_symbol(self, symbol_name: str) -> Set[str]:
        return set(self._symbol_to_nodes.get(symbol_name, set()))

    def get_symbols_for_node(self, node_id: str) -> Set[str]:
        return set(self._node_to_symbols.get(node_id, set()))

    def get_all_nodes(self) -> Set[str]:
        return set(self._forward.keys())

    def get_edges(self) -> List[GraphEdge]:
        return list(self._edges)

    def bfs_reverse(self, start_node: str) -> Tuple[Set[str], Dict[str, List[str]]]:
        reachable: Set[str] = set()
        chains: Dict[str, List[str]] = {}
        queue = deque()
        queue.append((start_node, [start_node]))
        visited = {start_node}

        while queue:
            current, chain = queue.popleft()
            for dep in self._reverse.get(current, set()):
                if dep not in visited:
                    visited.add(dep)
                    reachable.add(dep)
                    new_chain = chain + [dep]
                    if dep not in chains or len(new_chain) < len(chains[dep]):
                        chains[dep] = new_chain
                    queue.append((dep, new_chain))

        return reachable, chains

    def get_shortest_path(self, from_node: str, to_node: str) -> Optional[List[str]]:
        if from_node not in self._reverse and from_node not in self._forward:
            return None

        queue = deque()
        queue.append((from_node, [from_node]))
        visited = {from_node}

        while queue:
            current, chain = queue.popleft()

            if current == to_node:
                return chain

            for dep in self._reverse.get(current, set()):
                if dep not in visited:
                    visited.add(dep)
                    queue.append((dep, chain + [dep]))

        return None
