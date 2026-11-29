import { computed, onMounted, onUnmounted, ref } from 'vue'
import { setCsrf, errorMessage } from '../api'
import { workspaceApi } from '../workspaceApi'
import { bindAsyncActions } from './asyncActions'
import { emptyEditorForm } from '../types'
import { indexPollingSeconds, newlyIndexed } from '../documentIndex'
import { titles, statusLabels, scopeLabels, actionLabels } from '../labels'
import type {
  User,
  Health,
  KnowledgeBase,
  DocumentRecord,
  Usage,
  ApiKeyRecord,
  AuditEvent,
  EditorForm,
  TextPreview,
  SearchHit,
  SearchMode,
  Scope,
  DialogKind,
} from '../types'

/** 统一管理工作空间生命周期，各页面通过带类型约束的依赖注入上下文使用该实例。 */
export function useWorkspace() {
  const user = ref<User | null>(null),
    health = ref<Partial<Health>>({}),
    booting = ref(true),
    busy = ref(false)
  const username = ref(''),
    password = ref(''),
    confirmPassword = ref(''),
    registering = ref(false)
  const userLabel = computed(() => user.value?.username || '用户')
  const userAvatar = computed(() => (user.value?.username || '').slice(-2))
  const page = ref('library'),
    bases = ref<KnowledgeBase[]>([]),
    selected = ref(''),
    docs = ref<DocumentRecord[]>([])
  const stats = ref<Partial<Usage>>({}),
    keys = ref<ApiKeyRecord[]>([]),
    audit = ref<AuditEvent[]>([])
  const toast = ref(''),
    error = ref(''),
    modal = ref<DialogKind>(''),
    form = ref<EditorForm>(emptyEditorForm()),
    preview = ref<TextPreview | null>(null),
    previewImageUrl = ref('')
  const query = ref(''),
    mode = ref<SearchMode>('hybrid'),
    searchBase = ref(''),
    results = ref<SearchHit[]>([]),
    warnings = ref<string[]>([]),
    searched = ref(false)
  const fileInput = ref<HTMLInputElement | null>(null),
    uploading = ref(false),
    uploadProgress = ref('')
  const docTotal = ref(0),
    docOffset = ref(0),
    expanded = ref<Record<string, string>>({})
  const keyMode = ref('read'),
    keyScopes = ref<Scope[]>(['read']),
    keyBases = ref<string[]>([]),
    rawKey = ref('')
  const config = computed(() =>
    JSON.stringify(
      {
        mcpServers: {
          'rag-center': {
            url: `${location.origin}/mcp`,
            headers: { Authorization: `Bearer ${rawKey.value || '<YOUR_API_KEY>'}` },
          },
        },
      },
      null,
      2,
    ),
  )
  const currentBase = computed(() => bases.value.find((b) => b.id === selected.value))
  let timer: ReturnType<typeof setInterval>,
    toastTimer: ReturnType<typeof setTimeout>,
    poll = 0
  let polling = false
  let documentRequest = 0

  function notify(message: string) {
    toast.value = message
    clearTimeout(toastTimer)
    toastTimer = setTimeout(() => (toast.value = ''), 4000)
  }
  async function refresh() {
    const accountId = user.value?.id
    const [b, s] = await Promise.all([workspaceApi.listBases({ limit: 100 }), workspaceApi.usage()])
    if (user.value?.id !== accountId) return
    bases.value = b.items
    stats.value = s
    if (!bases.value.some((b) => b.id === selected.value)) selected.value = bases.value[0]?.id || ''
    if (selected.value) await loadDocs()
    else {
      docs.value = []
      docTotal.value = 0
    }
  }
  async function loadDocs() {
    if (!selected.value) return
    const request = ++documentRequest
    const knowledgeBaseId = selected.value
    const offset = docOffset.value
    const accountId = user.value?.id
    const data = await workspaceApi.listDocuments({
      knowledge_base_id: knowledgeBaseId,
      offset,
    })
    // 较早选择对应的慢请求返回后，不能覆盖当前知识库或分页的数据。
    if (
      request !== documentRequest ||
      selected.value !== knowledgeBaseId ||
      docOffset.value !== offset ||
      user.value?.id !== accountId
    )
      return
    const completed = newlyIndexed(docs.value, data.items)
    docs.value = data.items
    docTotal.value = data.total
    if (completed.length === 1) notify(`${completed[0]!.name} 索引已完成，可开始搜索`)
    else if (completed.length > 1) notify(`${completed.length} 份文档索引已完成，可开始搜索`)
    if (modal.value === 'preview') {
      const current = data.items.find((document) => document.id === form.value.id)
      if (current) {
        // 仅同步只读预览，不覆盖用户正在编辑的表单；新版本发布后重新读取文本。
        form.value = { ...form.value, ...current }
        if (current.is_image && current.current_version !== preview.value?.version_id) {
          await loadPreviewImage(current)
        }
        if (current.current_version && preview.value?.version_id !== current.current_version) {
          const text = await workspaceApi.readDocument({ document_id: current.id })
          if (
            modal.value === 'preview' &&
            form.value.id === current.id &&
            user.value?.id === accountId &&
            form.value.current_version === text.version_id &&
            preview.value?.version_id !== text.version_id
          ) {
            preview.value = text
          }
        }
      }
    }
  }
  async function selectBase(id: string) {
    selected.value = id
    docOffset.value = 0
    await loadDocs()
  }
  async function loadKeys() {
    const { items } = await workspaceApi.listKeys()
    // 后端保留撤销记录供审计，前端密钥列表仅展示未撤销的记录。
    keys.value = items.filter((key) => !key.revoked)
  }
  async function navigate(value: string) {
    page.value = value
    error.value = ''
    if (value === 'keys') await loadKeys()
    if (value === 'activity') audit.value = (await workspaceApi.listAudit()).items
    if (value === 'library') await refresh()
  }
  function toggleRegistration() {
    registering.value = !registering.value
    password.value = ''
    confirmPassword.value = ''
    error.value = ''
  }
  async function login() {
    if (registering.value && password.value !== confirmPassword.value)
      throw new Error('两次输入的密码不一致')
    user.value = await (registering.value ? workspaceApi.register : workspaceApi.login)({
      username: username.value,
      password: password.value,
    })
    setCsrf(user.value.csrf)
    password.value = ''
    confirmPassword.value = ''
    registering.value = false
    await refresh()
  }
  async function logout() {
    await workspaceApi.logout()
    user.value = null
    setCsrf('')
    // 退出后清空当前账户的数据，避免下次使用其他账号登录时残留旧状态。
    closeModal()
    bases.value = []
    selected.value = ''
    keys.value = []
    keyBases.value = []
    audit.value = []
    stats.value = {}
    docs.value = []
    docTotal.value = 0
    docOffset.value = 0
    results.value = []
    warnings.value = []
    searched.value = false
    expanded.value = {}
  }
  function openModal(type: DialogKind, value: Partial<EditorForm> = {}) {
    error.value = ''
    form.value = { ...emptyEditorForm(), ...value }
    modal.value = type
  }
  function closeModal() {
    modal.value = ''
    rawKey.value = ''
    preview.value = null
    previewImageUrl.value = ''
    form.value = emptyEditorForm()
    error.value = ''
  }
  async function saveBase() {
    const editing = form.value.id
    const body = { name: form.value.name, description: form.value.description || '' }
    const result = editing
      ? await workspaceApi.updateBase({
          ...body,
          knowledge_base_id: form.value.id,
          expected_revision: form.value.revision,
        })
      : await workspaceApi.createBase(body)
    selected.value = result.id
    closeModal()
    await refresh()
    notify(editing ? '知识库已更新' : '知识库已创建')
  }
  async function removeResource() {
    const kb = modal.value === 'delete-base'
    await (kb ? workspaceApi.deleteBase : workspaceApi.deleteDocument)({
      id: form.value.id,
      expected_revision: form.value.revision,
    })
    closeModal()
    await refresh()
    notify('资料已删除')
  }
  async function uploadFiles(event: Event) {
    const files = Array.from((event.target as HTMLInputElement).files || [])
    if (!files.length || !selected.value) return
    // 将整批上传绑定到开始时选定的知识库，避免导航变化导致文件上传到其他位置。
    const knowledgeBaseId = selected.value
    const accountId = user.value?.id
    // 批量上传单独维护进度和清理逻辑，失败后仍尝试刷新已成功上传的部分。
    uploading.value = true
    error.value = ''
    try {
      for (let i = 0; i < files.length; i++) {
        if (user.value?.id !== accountId) throw new Error('登录状态已变化，上传已停止')
        const file = files[i]!
        uploadProgress.value = `${i + 1} / ${files.length} · ${file.name}`
        const ticket = await workspaceApi.prepareUpload({
          knowledge_base_id: knowledgeBaseId,
          filename: file.name,
          size: file.size,
        })
        await workspaceApi.upload(ticket, file)
        await workspaceApi.createDocument({
          knowledge_base_id: knowledgeBaseId,
          name: file.name,
          upload_id: ticket.upload_id,
        })
      }
      await refresh()
      notify('文件已上传，正在等待处理')
    } catch (e: unknown) {
      error.value = errorMessage(e)
      try {
        await refresh()
      } catch {
        /* 保留最初的上传失败提示，避免被刷新失败的错误覆盖。 */
      }
    } finally {
      uploading.value = false
      uploadProgress.value = ''
      if (fileInput.value) fileInput.value.value = ''
    }
  }
  async function showDocument(doc: DocumentRecord) {
    form.value = { ...emptyEditorForm(), ...doc }
    modal.value = 'preview'
    preview.value = null
    previewImageUrl.value = ''
    if (doc.is_image) await loadPreviewImage(doc)
    preview.value = doc.current_version
      ? await workspaceApi.readDocument({ document_id: doc.id })
      : null
  }
  async function loadPreviewImage(doc: Pick<DocumentRecord, 'id'>) {
    const ticket = await workspaceApi.downloadDocument({ document_id: doc.id })
    const path = new URL(ticket.url, location.origin).pathname
    if (!path.startsWith('/api/transfers/download/')) throw new Error('图片预览地址无效')
    // 临时链接只保留在当前弹窗，服务端仍会校验撤销、版本变化和删除状态。
    if (modal.value === 'preview' && form.value.id === doc.id)
      previewImageUrl.value = `${path}?inline=true`
  }
  async function refreshPreviewImage() {
    await loadPreviewImage(form.value)
  }
  async function createText() {
    await workspaceApi.createDocument({
      knowledge_base_id: form.value.knowledge_base_id,
      name: form.value.name,
      text: form.value.text,
    })
    closeModal()
    await refresh()
    notify('文本已保存，正在等待建立索引')
  }
  async function readMore() {
    const current = preview.value
    if (!current || current.next_offset === null) return
    const next = await workspaceApi.readDocument({
      document_id: form.value.id,
      offset: current.next_offset,
    })
    if (next.version_id !== current.version_id) throw new Error('文件版本已更新，请重新打开预览')
    preview.value = { ...next, text: current.text + next.text }
  }
  async function editDocument(doc: DocumentRecord) {
    const fresh = await workspaceApi.getDocument({ document_id: doc.id })
    openModal('edit-doc', { ...fresh, text: null, replace: false })
    if (/\.(md|txt)$/i.test(doc.name) && doc.current_version) {
      const data = await workspaceApi.readDocument({
        document_id: doc.id,
        limit: 20000,
      })
      if (data.next_offset === null) form.value.text = data.text
    }
  }
  async function saveDocument() {
    await workspaceApi.updateDocument({
      document_id: form.value.id,
      expected_revision: form.value.revision,
      name: form.value.name,
      ...(form.value.replace ? { text: form.value.text } : {}),
    })
    closeModal()
    await refresh()
    notify('修改已提交')
  }
  async function replaceFile(event: Event) {
    const file = (event.target as HTMLInputElement).files?.[0]
    if (!file) return
    const ticket = await workspaceApi.prepareUpload({
      knowledge_base_id: form.value.knowledge_base_id,
      document_id: form.value.id,
      filename: file.name,
      size: file.size,
    })
    await workspaceApi.upload(ticket, file)
    await workspaceApi.updateDocument({
      document_id: form.value.id,
      expected_revision: form.value.revision,
      upload_id: ticket.upload_id,
    })
    closeModal()
    await refresh()
    notify('新版本已提交，索引完成后自动切换')
  }
  async function download(doc: Pick<DocumentRecord, 'id'>) {
    const result = await workspaceApi.downloadDocument({ document_id: doc.id })
    location.assign(result.url)
  }
  async function retry(doc: Pick<DocumentRecord, 'id'>) {
    await workspaceApi.retryDocument({ document_id: doc.id })
    await refresh()
    notify('已重新加入处理队列')
  }
  async function search() {
    const result = await workspaceApi.search({
      query: query.value,
      mode: mode.value,
      ...(searchBase.value ? { knowledge_base_ids: [searchBase.value] } : {}),
    })
    results.value = result.results
    warnings.value = result.warnings
    searched.value = true
    expanded.value = {}
  }
  async function expand(hit: SearchHit) {
    const data = await workspaceApi.getExcerpt({
      document_id: hit.document_id,
      chunk_id: hit.chunk_id,
    })
    expanded.value[hit.chunk_id] = data.chunks.map((c) => c.text).join('\n\n')
  }
  function newKey() {
    keyMode.value = 'read'
    keyScopes.value = ['read']
    keyBases.value = selected.value ? [selected.value] : []
    openModal('new-key', { name: '', days: 30 })
  }
  function changeKeyMode() {
    keyScopes.value = keyMode.value === 'full' ? (Object.keys(scopeLabels) as Scope[]) : ['read']
  }
  async function createKey() {
    const result = await workspaceApi.createKey({
      name: form.value.name,
      knowledge_base_ids: keyBases.value,
      scopes: keyScopes.value,
      expires_in_days: Number(form.value.days) || null,
    })
    rawKey.value = result.key
    modal.value = 'config'
    await loadKeys()
  }
  async function revoke(key: Pick<ApiKeyRecord, 'id'>) {
    await workspaceApi.revokeKey({ key_id: key.id })
    keys.value = keys.value.filter((item) => item.id !== key.id)
    closeModal()
    notify('密钥已撤销')
  }
  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value)
      notify('已复制到剪贴板')
    } catch {
      error.value = '复制失败，请手动选中复制'
    }
  }
  function downloadConfig() {
    const url = URL.createObjectURL(new Blob([config.value], { type: 'application/json' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'rag-center.mcp.json'
    a.click()
    URL.revokeObjectURL(url)
  }
  // 初始化使用 booting；未登录时 /me 返回的错误不作为用户操作失败展示。
  onMounted(async () => {
    try {
      health.value = await workspaceApi.health()
      user.value = await workspaceApi.me()
      setCsrf(user.value.csrf)
      await refresh()
    } catch (e: unknown) {
      if (user.value) error.value = errorMessage(e)
    } finally {
      booting.value = false
    }
    // 轮询调用原始方法并独立处理失败，避免触发全局 busy 或反复弹出后台错误。
    timer = setInterval(async () => {
      if (
        ++poll % indexPollingSeconds(docs.value, stats.value.queued) === 0 &&
        user.value &&
        page.value === 'library' &&
        !busy.value &&
        !uploading.value &&
        !polling
      ) {
        polling = true
        const accountId = user.value.id
        try {
          await loadDocs()
          const usage = await workspaceApi.usage()
          if (user.value?.id === accountId) stats.value = usage
        } catch {
          /* 后台轮询失败时不反复打扰用户；手动刷新会展示具体错误。 */
        } finally {
          polling = false
        }
      }
    }, 1000)
  })
  onUnmounted(() => {
    clearInterval(timer)
    clearTimeout(toastTimer)
  })
  return {
    // 组件拿到的方法统一经过操作边界；上面的业务编排仍调用原函数，使异常正常向外传播。
    ...bindAsyncActions(busy, error, {
      refresh,
      loadDocs,
      selectBase,
      navigate,
      login,
      logout,
      saveBase,
      removeResource,
      showDocument,
      refreshPreviewImage,
      createText,
      readMore,
      editDocument,
      saveDocument,
      replaceFile,
      download,
      retry,
      search,
      expand,
      createKey,
      revoke,
    }),
    user,
    health,
    booting,
    busy,
    username,
    password,
    confirmPassword,
    registering,
    toggleRegistration,
    userLabel,
    userAvatar,
    page,
    bases,
    selected,
    docs,
    stats,
    keys,
    audit,
    toast,
    error,
    modal,
    form,
    preview,
    previewImageUrl,
    query,
    mode,
    searchBase,
    results,
    warnings,
    searched,
    fileInput,
    uploading,
    uploadProgress,
    docTotal,
    docOffset,
    expanded,
    keyMode,
    keyScopes,
    keyBases,
    rawKey,
    config,
    currentBase,
    titles,
    statusLabels,
    scopeLabels,
    actionLabels,
    notify,
    openModal,
    closeModal,
    uploadFiles,
    newKey,
    changeKeyMode,
    copy,
    downloadConfig,
  }
}
