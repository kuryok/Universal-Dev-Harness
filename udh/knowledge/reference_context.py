"""Contexto local de referência para a revisão independente."""

import json
from pathlib import Path

from ..core.domain import CoreError
from .project_docs import DocBudget, DocReadQuery, read_project_docs_batch
from .skill_catalog import load_skill, select_skills


_PHASE = 'REVIEW'
_MAX_CONTEXT_BYTES = 65536
_DOC_BUDGET = DocBudget(max_files_per_query=4, max_excerpt_chars=4096, max_total_chars=8192)


class ReferenceContextError(CoreError):
    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code = reason_code


def build_review_reference_context(
    *, stack_profile: str | None, docs_root: Path | str | None, queries: tuple[DocReadQuery, ...]
) -> dict:
    entries = ()
    if stack_profile is not None:
        if type(stack_profile) is not str or not stack_profile.isascii() or len(stack_profile) > 64:
            raise ReferenceContextError('REFERENCE_STACK_NOT_SUPPORTED')
        try:
            entries = select_skills(phase=_PHASE, stack_profile=stack_profile)
        except CoreError:
            raise ReferenceContextError('REFERENCE_STACK_NOT_SUPPORTED') from None
        if not entries:
            raise ReferenceContextError('REFERENCE_STACK_NOT_SUPPORTED')

    if type(queries) is not tuple or len(queries) > _DOC_BUDGET.max_files_per_query or (
        not all(isinstance(query, DocReadQuery) for query in queries)
    ):
        raise ReferenceContextError('REFERENCE_DOC_SELECTION_INVALID')
    if queries:
        if not isinstance(docs_root, (Path, str)):
            raise ReferenceContextError('REFERENCE_DOC_SELECTION_INVALID')
        parsed_root = Path(docs_root)
        if not parsed_root.is_absolute() or parsed_root.name != 'docs':
            raise ReferenceContextError('REFERENCE_DOC_SELECTION_INVALID')
    elif docs_root is not None:
        raise ReferenceContextError('REFERENCE_DOC_SELECTION_INVALID')

    skills = []
    for entry in entries:
        loaded = load_skill(entry.skill_id, phase=_PHASE, stack_profile=stack_profile)
        skills.append({
            'skill_id': loaded.entry.skill_id,
            'relative_path': loaded.entry.relative_path,
            'sha256': loaded.entry.sha256,
            'size_bytes': loaded.size_bytes,
            'text': loaded.text,
            'trust_boundary': dict(loaded.trust_boundary),
            'references': [
                {
                    'relative_path': ref.relative_path,
                    'sha256': ref.sha256,
                    'size_bytes': ref.size_bytes,
                    'text': ref.text,
                    'trust_boundary': dict(ref.trust_boundary),
                }
                for ref in loaded.references
            ],
        })
    documents = []
    if queries:
        batch = read_project_docs_batch(docs_root, queries, budget=_DOC_BUDGET)
        documents = [item.to_dict() for item in batch.excerpts]

    context = {'phase': _PHASE, 'stack_profile': stack_profile, 'documents': documents, 'skills': skills}
    if len(json.dumps(context, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) > _MAX_CONTEXT_BYTES:
        raise ReferenceContextError('REFERENCE_CONTEXT_LIMIT_EXCEEDED')
    return context
