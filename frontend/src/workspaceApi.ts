import { action, api, putUpload } from './api'
import type {
  User,
  Health,
  KnowledgeBase,
  DocumentRecord,
  Usage,
  ApiKeyRecord,
  AuditEvent,
  TextPreview,
  SearchResponse,
  SearchMode,
  Scope,
  Paged,
  ItemList,
  Excerpt,
  CreatedKey,
  UploadTicket,
} from './types'

type Credentials = { username: string; password: string }
type Page = { offset?: number; limit?: number }
type DocumentRef = { document_id: string }
type BaseInput = { name: string; description: string }
type DeleteInput = { id: string; expected_revision: number }

/**
 * 集中维护接口路径、请求及响应类型与幂等策略，界面只调用具名业务接口。
 * 此层不吞掉异常、不维护界面状态，便于同一接口被界面操作、初始化和后台轮询复用。
 * action 的第三个参数 true 表示附加幂等标识；不会自动重试失败的写请求。
 */
export const workspaceApi = {
  health: () => api<Health>('/api/health'),
  me: () => api<User>('/api/auth/me'),
  login: (body: Credentials) => api<User>('/api/auth/login', body),
  register: (body: Credentials) => api<User>('/api/auth/register', body),
  logout: () => api('/api/auth/logout', {}),
  listBases: (body: Page = {}) => action<Paged<KnowledgeBase>>('list_knowledge_bases', body),
  usage: () => action<Usage>('usage'),
  listKeys: () => action<ItemList<ApiKeyRecord>>('list_api_keys'),
  listAudit: () => action<ItemList<AuditEvent>>('list_audit_events'),
  createBase: (body: BaseInput) => action<KnowledgeBase>('create_knowledge_base', body, true),
  // expected_revision 交给后端检查并发修改，不能在请求封装中省略或自动覆盖。
  updateBase: (body: BaseInput & { knowledge_base_id: string; expected_revision: number }) =>
    action<KnowledgeBase>('update_knowledge_base', body, true),
  deleteBase: ({ id, expected_revision }: DeleteInput) =>
    action('delete_knowledge_base', { knowledge_base_id: id, expected_revision }, true),
  deleteDocument: ({ id, expected_revision }: DeleteInput) =>
    action('delete_document', { document_id: id, expected_revision }, true),
  listDocuments: (body: Page & { knowledge_base_id: string }) =>
    action<Paged<DocumentRecord>>('list_documents', body),
  getDocument: (body: DocumentRef) => action<DocumentRecord>('get_document', body),
  readDocument: (body: DocumentRef & Page) => action<TextPreview>('read_document', body),
  downloadDocument: (body: DocumentRef) => action<{ url: string }>('download_document', body),
  prepareUpload: (body: {
    knowledge_base_id: string
    document_id?: string
    filename: string
    size: number
  }) => action<UploadTicket>('prepare_document_upload', body, true),
  // 上传分为申请凭证、传输字节和提交文档；字节传输复用底层上传地址校验及错误解析。
  upload: putUpload,
  createDocument: (body: {
    knowledge_base_id: string
    name: string
    text?: string | null
    upload_id?: string
  }) => action<DocumentRecord>('create_document', body, true),
  updateDocument: (
    body: DocumentRef & {
      expected_revision: number
      name?: string
      text?: string | null
      upload_id?: string
    },
  ) => action<DocumentRecord>('update_document', body, true),
  retryDocument: (body: DocumentRef) => action('retry_document_processing', body, true),
  search: (body: { query: string; mode: SearchMode; knowledge_base_ids?: string[] }) =>
    action<SearchResponse>('search', body),
  getExcerpt: (body: DocumentRef & { chunk_id: string }) =>
    action<Excerpt>('get_document_excerpt', body),
  // 完整密钥只返回一次，不使用幂等回执缓存。
  createKey: (body: {
    name: string
    knowledge_base_ids: string[]
    scopes: Scope[]
    expires_in_days: number | null
  }) => action<CreatedKey>('create_api_key', body),
  revokeKey: (body: { key_id: string }) => action('revoke_api_key', body, true),
}
