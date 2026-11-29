"""检索与原文片段展开操作。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..errors import DomainError, require
from ..repositories.models import ApiKey, Chunk, Document, DocumentVersion, KnowledgeBase
from . import schemas
from .authentication import Principal
from .files.media import is_image
from .resources import Operations
from .retrieval import cosine, tokenize

# 混合检索共享线程池，只把独立的向量生成放到后台。
_QUERY_EMBEDDING_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="query-embedding")


def _range_label(start: int, end: int, unit: str) -> str:
    return f"第 {start} {unit}" if start == end else f"第 {start}–{end} {unit}"


def _citation(doc: Document, version: DocumentVersion, chunk: Chunk) -> str:
    location = chunk.source_location
    if location and location["kind"] == "excel":
        sheet = location["sheet"].replace("'", "''")
        return f"{doc.name} · '{sheet}'!{location['range']}"
    if location and location["kind"] == "slide":
        labels = [doc.name, f"第 {location['slide']} 张"]
        if location["title"]:
            labels.append(location["title"])
        return " · ".join(labels)
    if location and location["kind"] == "word":
        labels = [doc.name]
        if location["headings"]:
            labels.append(" › ".join(location["headings"]))
        if "table" in location:
            rows = _range_label(location["row_start"], location["row_end"], "行")
            labels.append(f"表 {location['table']}，{rows}")
        else:
            labels.append(_range_label(location["paragraph_start"], location["paragraph_end"], "段"))
        return " · ".join(labels)
    if chunk.page:
        return f"{doc.name}，第{chunk.page}{'帧' if is_image(version.filename) else '页'}"
    return f"{doc.name}，片段{chunk.ordinal + 1}"


class SearchOperations(Operations):
    """检索领域操作，业务事务由 Service.run 统一提交。"""

    def _search_bases(self, session, principal, key, ids):
        if ids is not None:
            for kb_id in ids:
                self.access.knowledge_base(session, principal, key, kb_id)
            return ids
        query = select(KnowledgeBase.id).where(
            KnowledgeBase.user_id == principal.user_id, KnowledgeBase.deleted.is_(False)
        )
        if key:
            query = query.where(KnowledgeBase.id.in_(key.kb_ids))
        return list(session.scalars(query))

    def _keyword_candidates(self, session, base, query):
        tokens = list(dict.fromkeys(tokenize(query)))
        if not tokens:
            return []
        if session.bind.dialect.name == "postgresql":
            full_query = func.plainto_tsquery("simple", " ".join(tokens))
            # 单词项沿用原查询。多词项允许部分命中，仍优先返回包含全部词项的片段。
            # tokenize 只保留中英文、数字及编号标点，不包含 tsquery 运算符。
            candidate_query = (
                full_query if len(tokens) == 1 else func.to_tsquery("simple", " | ".join(tokens))
            )
            return list(
                session.scalars(
                    base.where(Chunk.search_vector.bool_op("@@")(candidate_query))
                    .order_by(
                        func.ts_rank_cd(Chunk.search_vector, full_query).desc(),
                        func.ts_rank_cd(Chunk.search_vector, candidate_query).desc(),
                        Chunk.id,
                    )
                    .limit(80)
                )
            )
        candidates = list(session.scalars(base))
        wanted = set(tokens)
        scored = [(sum(chunk.tokens.split().count(t) for t in wanted), chunk) for chunk in candidates]
        return [
            chunk for score, chunk in sorted(scored, key=lambda item: (-item[0], item[1].id)) if score > 0
        ][:80]

    def _semantic_candidates(self, session, base, vector):
        semantic_base = base.where(DocumentVersion.embedding_profile == self.embedder.profile)
        if session.bind.dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector
            from sqlalchemy import bindparam

            distance = Chunk.embedding.op("<=>")(bindparam("query_vector", vector, type_=Vector()))
            return list(session.scalars(semantic_base.order_by(distance, Chunk.id).limit(80)))
        candidates = list(session.scalars(semantic_base))
        return sorted(candidates, key=lambda chunk: -cosine(chunk.embedding, vector))[:80]

    def search(
        self, session: Session, principal: Principal, key: ApiKey | None, args: schemas.Search
    ) -> dict:
        require(args.query.strip(), "invalid_input", "查询不能为空")
        kb_ids = self._search_bases(session, principal, key, args.knowledge_base_ids)
        if not kb_ids:
            return {"results": [], "degraded": False, "warnings": []}
        base = (
            select(Chunk)
            .join(Document, Chunk.document_id == Document.id)
            .join(DocumentVersion, Chunk.version_id == DocumentVersion.id)
            .where(
                Document.user_id == principal.user_id,
                Document.kb_id.in_(kb_ids),
                Document.deleted_at.is_(None),
                Chunk.version_id == Document.current_version,
                DocumentVersion.status == "ready",
            )
        )
        ranks, warnings = [], []
        if args.mode == "keyword":
            ranks.append(self._keyword_candidates(session, base, args.query))
        elif args.mode == "semantic":
            vector = self.embedder.embed([args.query])[0]
            ranks.append(self._semantic_candidates(session, base, vector))
        else:
            # 等待向量服务时继续用请求会话查关键词，数据库会话始终由请求线程使用。
            embedding = _QUERY_EMBEDDING_POOL.submit(self.embedder.embed, [args.query])
            try:
                ranks.append(self._keyword_candidates(session, base, args.query))
            except Exception:
                embedding.cancel()
                raise
            try:
                ranks.append(self._semantic_candidates(session, base, embedding.result()[0]))
            except DomainError:
                warnings.append("向量服务不可用，本次仅使用关键词检索")
        fused, chunks = {}, {}
        for rows in ranks:
            for position, chunk in enumerate(rows, 1):
                chunks[chunk.id] = chunk
                fused[chunk.id] = fused.get(chunk.id, 0) + 1 / (60 + position)
        results, budget, per_doc = [], 16000, {}
        for chunk_id in sorted(fused, key=lambda i: (-fused[i], i)):
            chunk = chunks[chunk_id]
            if per_doc.get(chunk.document_id, 0) >= 3 or budget <= 0:
                continue
            doc = session.get(Document, chunk.document_id)
            version = session.get(DocumentVersion, chunk.version_id)
            content = chunk.text[:budget]
            results.append(
                {
                    "chunk_id": chunk.id,
                    "document_id": doc.id,
                    "version_id": chunk.version_id,
                    "knowledge_base_id": doc.kb_id,
                    "title": doc.name,
                    "page": chunk.page,
                    "source_location": chunk.source_location,
                    "text": content,
                    "citation": _citation(doc, version, chunk),
                }
            )
            budget -= len(content)
            per_doc[doc.id] = per_doc.get(doc.id, 0) + 1
            if len(results) >= args.limit:
                break
        if self.settings.embedding_provider == "local-test" and args.mode != "keyword":
            warnings.append("当前使用开发测试向量，不具备真实语义理解能力")
        return {"results": results, "degraded": any("不可用" in w for w in warnings), "warnings": warnings}

    def get_document_excerpt(
        self, session: Session, principal: Principal, key: ApiKey | None, args: schemas.Excerpt
    ) -> dict:
        doc = self.access.document(session, principal, key, args.document_id)
        chunk = session.get(Chunk, args.chunk_id)
        require(chunk and chunk.document_id == doc.id, "not_found", "片段不存在或不可访问", 404)
        require(chunk.version_id == doc.current_version, "version_changed", "文件已更新，请重新检索", 409)
        rows = session.scalars(
            select(Chunk)
            .where(
                Chunk.version_id == doc.current_version,
                Chunk.ordinal.between(chunk.ordinal - args.context, chunk.ordinal + args.context),
            )
            .order_by(Chunk.ordinal)
        )
        return {
            "document_id": doc.id,
            "version_id": doc.current_version,
            "chunks": [
                {
                    "chunk_id": chunk.id,
                    "page": chunk.page,
                    "source_location": chunk.source_location,
                    "text": chunk.text,
                }
                for chunk in rows
            ],
        }
