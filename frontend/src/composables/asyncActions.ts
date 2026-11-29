import type { Ref } from 'vue'
import { errorMessage } from '../api'

/**
 * 为组件调用的异步方法绑定统一的状态与错误处理，覆盖从校验到刷新结束的整次操作。
 * 仅用于没有返回数据的界面操作；请求层和内部编排仍抛出异常，避免失败后继续执行。
 */
export function bindAsyncActions<T extends { [K in keyof T]: (...args: never[]) => Promise<void> }>(
  busy: Ref<boolean>,
  error: Ref<string>,
  actions: T,
): T {
  function wrap<A extends unknown[]>(operation: (...args: A) => Promise<void>) {
    return async (...args: A): Promise<void> => {
      // 所有绑定方法共用 busy，操作期间忽略新的界面触发，避免重复提交或交叉修改状态。
      if (busy.value) return
      busy.value = true
      error.value = ''
      try {
        await operation(...args)
      } catch (cause: unknown) {
        // 只在最外层消费异常并展示；组件事件处理器无需再添加 try/catch。
        error.value = errorMessage(cause)
      } finally {
        busy.value = false
      }
    }
  }
  // 返回副本，不替换原函数，确保内部方法互相调用时不会被同一个 busy 拦截。
  // 包装前后参数和 Promise<void> 保持一致，下面的类型断言保留各方法的具体参数类型。
  const bound = { ...actions }
  for (const name of Object.keys(actions) as (keyof T)[]) {
    bound[name] = wrap(actions[name]) as T[typeof name]
  }
  return bound
}
