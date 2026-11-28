/**
 * 方向键连续微调合并器的测试（`apps/web/src/lib/nudgeBatch.ts`）。
 *
 * 为什么用 node 测试：这是纯前端状态机，没有 DOM/React；项目没有前端测试运行器，
 * 用 Node 自带的 test runner + TS 类型剥离即可（Node 24 直接 import .ts）。
 *
 * 跑法：node --test tests/test_nudge_batch.mjs
 */
import assert from 'node:assert/strict'
import test from 'node:test'

import { createNudgeBatch } from '../apps/web/src/lib/nudgeBatch.ts'

const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms) })

test('同一窗口只在第一下开新批次（撤销栈只压一次）', () => {
  const batch = createNudgeBatch(20)
  assert.equal(batch.begin(), true)
  assert.equal(batch.begin(), false)
  assert.equal(batch.begin(), false)
  assert.equal(batch.pending(), true)
  batch.dispose()
})

test('连续按键合并成一个窗口：200ms 内多次 schedule 只提交一次', async () => {
  const batch = createNudgeBatch(30)
  let commits = 0
  let historyPushes = 0
  for (let index = 0; index < 6; index += 1) {
    if (batch.begin()) historyPushes += 1
    batch.schedule(() => { commits += 1 })
    await sleep(5)
  }
  assert.equal(historyPushes, 1)
  assert.equal(commits, 0)
  await sleep(60)
  assert.equal(commits, 1)
  assert.equal(batch.pending(), false)
})

test('flush 立刻提交并取消计时器（keyup/切页不丢最后一次）', async () => {
  const batch = createNudgeBatch(30)
  let commits = 0
  batch.begin()
  batch.schedule(() => { commits += 1 })
  batch.flush()
  assert.equal(commits, 1)
  await sleep(60)
  assert.equal(commits, 1)          // 计时器已取消，不会重复提交
  batch.flush()                     // 没有挂起任务：no-op
  assert.equal(commits, 1)
})

test('dispose 丢掉待提交动作（真卸载/已自行 flush 后兜底）', async () => {
  const batch = createNudgeBatch(20)
  let commits = 0
  batch.begin()
  batch.schedule(() => { commits += 1 })
  batch.dispose()
  await sleep(50)
  assert.equal(commits, 0)
})

test('一个窗口 = 一条撤销：undo 一步回到连续微调之前', async () => {
  const batch = createNudgeBatch(20)
  const undoStack = [{ positions: [0] }]     // 初始状态
  let state = { positions: [0] }
  let commits = 0
  const commit = () => { commits += 1 }
  // 模拟连按 3 下方向键：只在窗口第一下压撤销栈，窗口结束只提交一次
  for (const delta of [1, 2, 3]) {
    const next = { positions: [state.positions[0] + delta] }
    if (batch.begin()) undoStack.push(state)
    state = next
    batch.schedule(commit)
  }
  await sleep(40)
  assert.equal(undoStack.length, 2)           // 初始 + 微调前，只有一条
  assert.equal(commits, 1)
  assert.deepEqual(undoStack[1], { positions: [0] })
  assert.deepEqual(state, { positions: [6] })
  state = undoStack.pop()                     // undo 一步：回到连续微调之前
  assert.deepEqual(state, { positions: [0] })
})
