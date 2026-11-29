import time
import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def uid():
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    """所有 ORM 模型的声明式基类，统一管理表结构元数据。"""

    pass


class User(Base):
    """用户账号，保存登录标识及密码哈希。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "users"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 手机号，可为空；非空时必须唯一。
    phone: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    # 登录用户名，可为空；非空时必须唯一。
    username: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    # 密码的哈希值，可为空，不保存明文密码。
    password_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class LoginSession(Base):
    """浏览器登录会话，保存令牌摘要、CSRF 令牌及有效期。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "sessions"
    # 会话令牌的摘要，作为主键，不保存原始会话令牌。
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    # 所属用户的标识，关联 users.id。
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    # 用于校验浏览器写请求的 CSRF 令牌。
    csrf: Mapped[str] = mapped_column(String(64))
    # 失效时间，使用 Unix 时间戳，单位为秒。
    expires_at: Mapped[float] = mapped_column(Float, index=True)


class RateBucket(Base):
    """持久化限流计数桶，按业务标识记录时间窗口内的请求次数。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "rate_buckets"
    # 限流桶唯一键，用于区分操作、调用来源等限流维度。
    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    # 当前时间窗口内累计的请求次数。
    count: Mapped[int] = mapped_column(Integer, default=0)
    # 失效时间，使用 Unix 时间戳，单位为秒。
    expires_at: Mapped[float] = mapped_column(Float, index=True)


class KnowledgeBase(Base):
    """用户所属的知识库，作为文档组织和访问授权的边界。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "knowledge_bases"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 所属用户的标识，关联 users.id。
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    # 知识库显示名称。
    name: Mapped[str] = mapped_column(String(120))
    # 知识库说明，默认为空字符串。
    description: Mapped[str] = mapped_column(Text, default="")
    # 知识库修订号，用于检测并发修改冲突。
    revision: Mapped[int] = mapped_column(Integer, default=1)
    # 软删除标记，标识知识库是否已删除。
    deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class Document(Base):
    """文件拥有稳定标识；最新版本可以仍在处理中，而当前发布版本保持可读。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "documents"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 所属用户的标识，关联 users.id。
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    # 所属知识库的标识，关联 knowledge_bases.id。
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id"), index=True)
    # 文档显示名称。
    name: Mapped[str] = mapped_column(String(240))
    # 文档修订号，用于检测并发修改冲突。
    revision: Mapped[int] = mapped_column(Integer, default=1)
    # 当前已发布且可读取的版本标识；尚未发布时为空。
    current_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 最新提交的版本标识，可能仍在处理中；尚无版本时为空。
    latest_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 软删除时间，使用秒级 Unix 时间戳；未删除时为空。
    deleted_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class DocumentVersion(Base):
    """文档的单个版本，保存源文件、提取正文及索引处理结果。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "document_versions"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 所属文档的标识，关联 documents.id。
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    # 该版本源文件的文件名。
    filename: Mapped[str] = mapped_column(String(240))
    # 源文件在存储中的路径。
    path: Mapped[str] = mapped_column(Text)
    # 源文件大小，单位为字节。
    size: Mapped[int] = mapped_column(Integer)
    # 源文件内容摘要，用于识别内容变化。
    content_hash: Mapped[str] = mapped_column(String(64))
    # None 表示自动提取/OCR；非空文本是调用方提供的图片正文，重试时不能丢失。
    provided_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 供分块和检索使用的完整正文，处理前默认为空。
    text: Mapped[str] = mapped_column(Text, default="")
    # 解析得到的页数，默认值为 0。
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    # 索引生成的文本分块数量。
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    # 生成向量时的嵌入配置标识，用于判断索引与当前配置是否兼容。
    embedding_profile: Mapped[str] = mapped_column(String(240), default="")
    # 索引完成时间，使用秒级 Unix 时间戳；尚未完成时为空。
    indexed_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 版本处理状态，初始为 queued（等待处理）。
    status: Mapped[str] = mapped_column(String(30), default="queued")
    # 版本处理失败的错误说明，无错误时为空字符串。
    error: Mapped[str] = mapped_column(Text, default="")
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class Chunk(Base):
    """文档版本的文本分块，保存语义检索和全文检索所需的数据。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "chunks"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 所属文档的标识，关联 documents.id。
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    # 关联的文档版本标识，指向 document_versions.id。
    version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id"), index=True)
    # 分块在该版本中的顺序编号，从 0 开始。
    ordinal: Mapped[int] = mapped_column(Integer)
    # 分块对应的源文档页码；无页码信息时为空。
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Office 片段的结构化来源位置，历史索引保留空值。
    source_location: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # 分块的原始正文。
    text: Mapped[str] = mapped_column(Text)
    # 分词结果，以空格连接，供关键词检索使用。
    tokens: Mapped[str] = mapped_column(Text)
    # 语义嵌入向量；PostgreSQL 使用 pgvector，其他数据库使用 JSON。
    embedding: Mapped[list] = mapped_column(JSON().with_variant(Vector(), "postgresql"))
    # 全文检索向量；PostgreSQL 使用 TSVECTOR，未生成时可为空。
    search_vector: Mapped[str | None] = mapped_column(
        Text().with_variant(TSVECTOR(), "postgresql"), nullable=True
    )
    # 为全文检索向量建立 PostgreSQL GIN 索引。
    __table_args__ = (Index("ix_chunks_fts", "search_vector", postgresql_using="gin"),)


class Job(Base):
    """持久化任务；claim 防止旧进程覆盖结果，lease_until 允许崩溃后重新接管。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "ingestion_jobs"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 所属文档的标识，关联 documents.id。
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), index=True)
    # 关联的文档版本标识，指向 document_versions.id。
    version_id: Mapped[str] = mapped_column(ForeignKey("document_versions.id"))
    # 入库任务状态，初始为 queued（等待执行）。
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    # 任务累计尝试执行的次数。
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    # 任务租约到期时间，使用秒级 Unix 时间戳，超时后可重新接管。
    lease_until: Mapped[float] = mapped_column(Float, default=0)
    # 本次领取任务的唯一令牌，用于阻止旧执行者覆盖处理结果。
    claim: Mapped[str] = mapped_column(String(32), default="")
    # 任务执行失败的错误说明，无错误时为空字符串。
    error: Mapped[str] = mapped_column(Text, default="")
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class ApiKey(Base):
    """API 访问密钥，保存凭证摘要、授权范围及使用状态。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "api_keys"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 所属用户的标识，关联 users.id。
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    # 密钥显示名称，方便用户识别和管理。
    name: Mapped[str] = mapped_column(String(120))
    # 用于展示和辨认密钥的前缀。
    prefix: Mapped[str] = mapped_column(String(20))
    # 原始 API 密钥的唯一摘要，用于认证，不保存密钥明文。
    digest: Mapped[str] = mapped_column(String(64), unique=True)
    # 允许执行的权限范围列表。
    scopes: Mapped[list] = mapped_column(JSON)
    # 允许访问的知识库标识列表。
    kb_ids: Mapped[list] = mapped_column(JSON)
    # 撤销标记，已撤销的密钥不能继续认证。
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    # 密钥失效时间，使用秒级 Unix 时间戳；为空表示未设置到期时间。
    expires_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 最近一次使用时间，使用秒级 Unix 时间戳；未使用时为空。
    last_used_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class Upload(Base):
    """临时上传会话，将文件字节接收与文档创建或更新分开处理。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "upload_sessions"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 所属用户的标识，关联 users.id。
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    # 调用身份标识，用于区分浏览器用户或 API 密钥。
    actor_id: Mapped[str] = mapped_column(String(80))
    # 所属知识库的标识，关联 knowledge_bases.id。
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id"))
    # 待更新的文档标识；为空时用于创建新文档。
    document_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 调用方声明的上传文件名。
    filename: Mapped[str] = mapped_column(String(240))
    # 调用方声明的文件大小，单位为字节。
    size: Mapped[int] = mapped_column(Integer)
    # 接收上传字节的临时文件路径。
    path: Mapped[str] = mapped_column(Text)
    # 是否已成功接收文件字节。
    received: Mapped[bool] = mapped_column(Boolean, default=False)
    # 是否已被文档操作消费，防止重复使用上传会话。
    consumed: Mapped[bool] = mapped_column(Boolean, default=False)
    # 失效时间，使用 Unix 时间戳，单位为秒。
    expires_at: Mapped[float] = mapped_column(Float)


class Operation(Base):
    """幂等操作回执，校验重复请求参数并复用已完成的结果。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "operation_requests"
    # 调用身份与请求标识组合后的 SHA-256 摘要，作为幂等回执主键。
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # 操作名及参数的摘要，用于拒绝同一请求标识对应不同操作内容。
    fingerprint: Mapped[str] = mapped_column(String(64))
    # 已完成操作的 JSON 结果，用于响应重复请求。
    result: Mapped[dict] = mapped_column(JSON)
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


class Audit(Base):
    """操作审计事件，记录用户、调用身份、动作及目标资源。"""

    # ORM 模型对应的数据库表名。
    __tablename__ = "audit_events"
    # 记录唯一标识，默认使用 UUID 的 32 位十六进制字符串。
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=uid)
    # 操作所属用户标识，独立保存，不设置用户表外键。
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    # 调用身份标识，用于区分浏览器用户或 API 密钥。
    actor_id: Mapped[str] = mapped_column(String(80))
    # 执行的业务操作名称。
    action: Mapped[str] = mapped_column(String(80))
    # 操作目标资源的标识。
    target_id: Mapped[str] = mapped_column(String(32))
    # 创建时间，使用 Unix 时间戳，单位为秒。
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
