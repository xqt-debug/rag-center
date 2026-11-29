import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ref } from 'vue'
import ts from 'typescript'

function moduleUrl(path, imports = {}) {
  const { outputText } = ts.transpileModule(readFileSync(new URL(path, import.meta.url), 'utf8'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  })
  let source = outputText
  for (const [specifier, url] of Object.entries(imports)) {
    source = source.replace(`from '${specifier}'`, `from '${url}'`)
  }
  return `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`
}
const apiUrl = moduleUrl('../src/api.ts')
const { bindAsyncActions } = await import(
  moduleUrl('../src/composables/asyncActions.ts', { '../api': apiUrl })
)
const { workspaceApi } = await import(moduleUrl('../src/workspaceApi.ts', { './api': apiUrl }))

test('a failed request stops the operation and releases busy state for the next action', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json(
      { error: { code: 'invalid_credentials', message: '账号或密码错误' } },
      { status: 401 },
    ),
  )
  const busy = ref(false)
  const error = ref('旧错误')
  let refreshed = false
  const actions = bindAsyncActions(busy, error, {
    async login(username, password) {
      await workspaceApi.login({ username, password })
      refreshed = true
    },
    async recover() {},
  })
  await actions.login('tester', 'wrong')
  assert.equal(refreshed, false)
  assert.equal(error.value, '账号或密码错误')
  assert.equal(busy.value, false)
  await actions.recover()
  assert.equal(error.value, '')
})

test('the whole multi-step operation stays busy and duplicate UI actions are ignored', async () => {
  const busy = ref(false)
  const error = ref('旧错误')
  let release
  const pending = new Promise((resolve) => (release = resolve))
  const calls = []
  async function refresh() {
    assert.equal(busy.value, true)
    calls.push('refresh')
  }
  const actions = bindAsyncActions(busy, error, {
    async save(id) {
      calls.push(id)
      await pending
      await refresh()
    },
    refresh,
  })
  const first = actions.save('doc-1')
  assert.equal(error.value, '')
  assert.equal(busy.value, true)
  await actions.save('doc-2')
  await actions.refresh()
  assert.deepEqual(calls, ['doc-1'])
  release()
  await first
  assert.deepEqual(calls, ['doc-1', 'refresh'])
  assert.equal(busy.value, false)
})

test('named resource APIs preserve revision fields and key creation avoids receipt caching', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({}))
  await workspaceApi.deleteBase({ id: 'kb-1', expected_revision: 3 })
  await workspaceApi.deleteDocument({ id: 'doc-1', expected_revision: 7 })
  await workspaceApi.createKey({
    name: 'agent',
    knowledge_base_ids: [],
    scopes: ['read'],
    expires_in_days: 30,
  })
  const requests = fetch.mock.calls.map((call) => call.arguments)
  assert.equal(requests[0][0], '/api/actions/delete_knowledge_base')
  assert.deepEqual(JSON.parse(requests[0][1].body), {
    knowledge_base_id: 'kb-1',
    expected_revision: 3,
  })
  assert.equal(requests[1][0], '/api/actions/delete_document')
  assert.deepEqual(JSON.parse(requests[1][1].body), { document_id: 'doc-1', expected_revision: 7 })
  assert.ok(requests[0][1].headers['Idempotency-Key'])
  assert.ok(requests[1][1].headers['Idempotency-Key'])
  assert.equal(requests[2][1].headers['Idempotency-Key'], undefined)
})
