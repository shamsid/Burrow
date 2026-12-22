"""Search (M1-05 scope, M1-06 hybrid search, M1-07 reranking, M1-10 not found).

See ``service.py`` for the steps; ``api/search.py`` serves them as ``POST /v1/search``.
"""

from burrow_engine.search.service import Scope, SearchService, UnknownScope

__all__ = ["Scope", "SearchService", "UnknownScope"]
