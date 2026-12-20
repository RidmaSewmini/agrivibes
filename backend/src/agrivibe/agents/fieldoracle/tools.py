import re

from langchain.tools import BaseTool, tool
from langchain_core.documents import Document
from langchain_core.vectorstores import VectorStore

from agrivibe.core.reranker import Reranker
from agrivibe.db.vectorstore import Category, search_chunks

_SYNTHETIC_MARKER_RE = re.compile(
    r"SYNTHETIC\s+(?:TEACHING|SECURITY\s+TEST)\s+DOCUMENT",
    re.IGNORECASE,
)
SYNTHETIC_DISCLAIMER = (
    "Note: This answer uses synthetic teaching/demo material, not verified official "
    "government policy or agronomic advice."
)


def is_synthetic_document(doc: Document) -> bool:
    """Returns True when a retrieved document is synthetic teaching/demo material."""
    if doc.metadata.get("synthetic") is True:
        return True
    return bool(_SYNTHETIC_MARKER_RE.search(doc.page_content or ""))


def format_passages(docs: list[Document]) -> str:
    """Formats retrieved chunks as text for the model to read.

    Args:
        docs: The retrieved chunks.

    Returns:
        One block per chunk, headed by `[id] source, page N` (tagged SYNTHETIC TEACHING
        when applicable) so the model preserves the exact id and disclaimer.
    """
    if not docs:
        return "No passages found."
    blocks = []
    for doc in docs:
        meta = doc.metadata
        tag = " [SYNTHETIC TEACHING DOCUMENT - NOT OFFICIAL POLICY/ADVICE]" if is_synthetic_document(doc) else ""
        header = f"[{doc.id}] {meta['source']}, page {meta['page']}{tag}"
        blocks.append(header + "\n" + doc.page_content)
    return "\n\n".join(blocks)


def make_search_tool(vector_store: VectorStore, k: int, reranker: Reranker | None = None) -> BaseTool:
    """Wraps the vector store search as a tool the agent can call.

    Args:
        vector_store: The store to search.
        k: The number of passages each search returns.
        reranker: Re-scores the vector hits before the best k are kept. None turns reranking off.

    Returns:
        The `search_knowledge` tool.
    """
    @tool(response_format="content_and_artifact", parse_docstring=True)
    def search_knowledge(query: str, category: Category | None = None) -> tuple[str, list[Document]]:
        """Search the FieldOracle knowledge base for passages about a question.

        Args:
            query: What to search for, written as a short search query, not the farmer's full message.
            category: Limit the search to one document class. cultivation_guide covers how to grow a
                crop. policy covers government circulars, subsidies and mandates. farm_record covers
                what happened on a specific registered field. Leave empty to search everything.

        Returns:
            The passages as text for the model, and the documents themselves as the artifact.
        """
        docs = [doc for doc, _score in search_chunks(vector_store, query, k, category, reranker)]
        # The model reads the text. The documents ride along as the artifact, in reranked
        # order, so the service can return the cited passages without searching again.
        return format_passages(docs), docs

    return search_knowledge
