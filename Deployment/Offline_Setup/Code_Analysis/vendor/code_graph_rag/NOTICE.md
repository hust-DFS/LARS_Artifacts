# CodeGraph-RAG

This directory contains the C++ graph extraction and Memgraph ingestion
subset of CodeGraph-RAG 0.0.48, distributed under the [MIT license](LICENSE).

LARS uses the Tree-sitter C++ grammar to index definitions, then parses the
indexed files again for calls. This avoids losing calls when an AST cache fills.
LARS attributes explicit calls to their enclosing definitions and omits
ambiguous suffix matches at equal path distance.
Static edges are candidates, especially for overloads and dynamic dispatch.
