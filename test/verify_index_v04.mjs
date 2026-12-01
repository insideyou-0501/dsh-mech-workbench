/**
 * v0.4 读图链路 Node 层自测（离线）。
 *
 * 覆盖：
 *   * `second_reader` 的三态归一与 true/false 兼容；
 *   * `must_confirm` 汇总与排序（high → warn → info，去重）；
 *   * 证据图条目收集（flag 优先于文本、bbox 裁到 0–1、越界丢弃）；
 *   * `contentFrom` 的多图内联；
 *   * `mech_read_problem` 端到端（off 模式，不碰任何视觉引擎）。
 *
 * 运行：node test/verify_index_v04.mjs
 */

import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { existsSync, mkdirSync, readdirSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import {
  apply,
  buildMustConfirm,
  collectBBoxItems,
  normalizeSecondReader,
} from '../index.js'
import { contentFrom } from '../lib/images.js'

const passed = []
const failed = []

function check(name, condition, detail = '') {
  if (condition) {
    passed.push(name)
    console.log(`  PASS  ${name}`)
  } else {
    failed.push(`${name} ${detail}`)
    console.log(`  FAIL  ${name} ${detail}`)
  }
}

function testSecondReader() {
  console.log('[second_reader 归一]')
  check('缺省 → audit', normalizeSecondReader(undefined) === 'audit')
  check('null → audit', normalizeSecondReader(null) === 'audit')
  check('true → transcribe（兼容）', normalizeSecondReader(true) === 'transcribe')
  check('false → off（兼容）', normalizeSecondReader(false) === 'off')
  check('"transcribe" → transcribe', normalizeSecondReader('transcribe') === 'transcribe')
  check('"off" → off', normalizeSecondReader('off') === 'off')
  check('"AUDIT" 大小写 → audit', normalizeSecondReader('AUDIT') === 'audit')
  check('未知值回落 audit', normalizeSecondReader('whatever') === 'audit')
}

function testMustConfirm() {
  console.log('[must_confirm 汇总]')

  const rules = {
    must_confirm: [
      { field: 'value=50', question: '数值 50 出现两次，分别属于哪个量？', evidence: 'flags.duplicate_value', severity: 'high' },
      { field: 'angles[0].picked', question: '60° 夹在哪两条线之间？', evidence: 'flags.angle_ambiguity', severity: 'warn' },
    ],
  }
  const transcription = {
    low_confidence: [{ field: 'angles[0].picked', at: '左上角', why: '被边框遮挡' }],
    unreadable: [{ at: '右下角' }],
  }
  const items = buildMustConfirm({ transcription, audit: null, rules })
  check('条目数正确（2 规则 + 1 低置信 + 1 不可读）', items.length === 4, items.length)
  check('high 排第一', items[0].severity === 'high', items.map((item) => item.severity))
  check('info 排最后', items[items.length - 1].severity === 'info', items.map((item) => item.severity))
  check('低置信带位置与原因', items.some((item) => item.question.includes('左上角') && item.question.includes('被边框遮挡')))

  const dup = buildMustConfirm({
    transcription: null,
    audit: null,
    rules: {
      must_confirm: [
        { field: 'x', question: '同一个问题？', evidence: 'e', severity: 'warn' },
        { field: 'x', question: '同一个问题？', evidence: 'e', severity: 'warn' },
      ],
    },
  })
  check('同字段同问题去重', dup.length === 1, dup.length)

  const empty = buildMustConfirm({})
  check('空输入返回空数组', Array.isArray(empty) && empty.length === 0)
}

function testBBoxItems() {
  console.log('[证据图条目]')

  const items = collectBBoxItems({
    audit: {
      flags: [
        { type: 'duplicate_value', value: '50', at: [[0.2, 0.3, 0.3, 0.4], [0.5, 0.3, 0.6, 0.4]] },
        { type: 'missing_arrow', at: [0.3, 0.6, 0.7, 0.8] },
        { type: 'angle_ambiguity', at: [0.4, 0.2, 0.5, 0.3] },
      ],
    },
    transcription: {
      texts: [
        { id: 't1', text: '80 MPa', bbox: [0.2, 0.3, 0.3, 0.4] },
        { id: 't2', text: '越界', bbox: [1.4, 1.5, 2.0, 2.2] },
      ],
    },
  })

  check('重复值的两个框都进图', items.filter((item) => item.label.includes('duplicate_value')).length === 2, items.length)
  check('缺箭头用橙色', items.some((item) => item.label.includes('missing_arrow') && item.color === 'orange'))
  check('角度歧义用黄色', items.some((item) => item.label.includes('angle_ambiguity') && item.color === 'yellow'))
  check('同框只留 flag（不重复画绿框）', items.filter((item) => item.bbox.join(',') === '0.2,0.3,0.3,0.4').length === 1)
  check('完全越界的文本被丢弃', items.every((item) => item.label !== 't2：越界'))

  const single = collectBBoxItems({ transcription: { texts: [{ id: 't9', text: '10 kN', bbox: [0.1, 0.1, 0.2, 0.2] }] } })
  check('文本条目用绿色', single.length === 1 && single[0].color === 'green', single)
  check('单框 bbox 被规整为 4 个数字', single[0].bbox.every((value) => typeof value === 'number'))
}

function testContentFrom() {
  console.log('[内容块拼装]')
  const parts = contentFrom(
    {
      image: { attachmentId: 'a' },
      extraImages: [
        { image: { attachmentId: 'b' }, note: '证据图' },
        { image: { attachmentId: 'c' }, note: '方向对照' },
      ],
    },
    '说明文字',
  )
  const images = parts.filter((part) => part.type === 'image')
  check('主图 + 两张额外图 = 3 个图片块', images.length === 3, images.length)
  check('说明文字在首位', parts[0].text === '说明文字')

  const legacy = contentFrom({ image: { attachmentId: 'a' }, extraImage: { attachmentId: 'b' } }, '旧写法')
  check('旧 extraImage 写法仍可用', legacy.filter((part) => part.type === 'image').length === 2)
}

function findTool(registry, name) {
  return registry.find((entry) => entry?.definition?.name === name)?.definition
}

async function testEndToEnd() {
  console.log('[mech_read_problem 端到端（off 模式）]')

  const sample = findSample()
  if (!sample) {
    check('找到测试图片', false, '先跑 test/verify_v04.py 生成 .test-tmp/sample.png')
    return
  }

  const registry = []
  const ctx = {
    tools: { register: (definition) => registry.push({ definition }) },
    get: () => undefined,
    logger: { warn: () => {} },
  }
  apply(ctx)

  const tool = findTool(registry, 'mech_read_problem')
  check('工具已注册', Boolean(tool))
  check('参数含 second_reader / audit_provider / ocr / annotation / questions',
    ['second_reader', 'audit_provider', 'ocr', 'annotation', 'questions'].every((key) => key in (tool?.parameters ?? {})),
    Object.keys(tool?.parameters ?? {}))
  check('工具描述包含使用约定', String(tool?.description ?? '').includes('must_confirm'))

  const workspace = join(fileURLToPath(new URL('../.test-tmp/', import.meta.url)), 'e2e-run')
  mkdirSync(workspace, { recursive: true })
  const result = await tool.execute({
    image: sample,
    workspace,
    second_reader: 'off',
    ocr: 'off',
    annotation: true,
  }, {})

  check('ok 为 true', result.ok === true)
  check('schema_version = 2', result.schema_version === 2)
  check('返回 main 存在', typeof result.main === 'string' && existsSync(result.main))
  check('must_confirm 是数组', Array.isArray(result.must_confirm))
  check('audit 字段存在且标记 off', result.audit?.skipped === true, result.audit)
  check('ocr 字段标记未调用', result.ocr?.skipped === true, result.ocr)
  check('summary 首行是必须核对', String(result.summary).startsWith('必须核对'), String(result.summary).slice(0, 40))
  check('transform 带坐标说明', result.transform?.note?.includes('main'))

  const parsed = await tool.execute({
    image: sample,
    workspace,
    second_reader: false,
    ocr: 'off',
    annotation: false,
  }, {})
  check('second_reader=false 仍可用（兼容）', parsed.ok === true && parsed.audit?.skipped === true)
  check('annotation=false 时不生成证据图', parsed.annotation_path === null, parsed.annotation_path)
}

const SAMPLE_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAPAAAAC0CAIAAAAl/ja/AAAB30lEQVR42u3asZHqQBQF0RZFKGMoDhkEjUEcGMSBIYsUBJRkwDn+Oqr+s6/232ldn8GvOPkECBoEDYIGQSNoEDQIGgQN25y/+eFlufiC7OF2u3qhocmWAzc0CBoEDe36V44xZl+NIz0edy80Tg745/9YeesXARxz3HqhcXKALQdkywHHvdAf/zMCNzQIGkGDoEHQIGgQNIIGQUO2HJAtB9hy4IYGQYOgQdAgaAQNggZBg6ChbDnIlgNsOcANDYJG0CBoEDQIGgSNoEHQkC0HZMsBthy4oUHQIGgQNAgaQYOgQdAgaMiWg2w5wJYD3NAgaBA0ggZBg6BB0CBoBA3ZckC2HGDLgRsaBA2CBkGDoBE0CBoEDYKGbDnIlgNsOcANDYIGQSNoEDQIGgQNgkbQkC0HZMsBthzghUbQIGgQNAgaQfsECBoEDYKGbDnIlgNsOWw5cEODoEHQCBoEDYIGQYOgETRkywHZcoAtB3ihETQIGgQNggZBI2gQNAgasuUgWw4vNF5oWw7c0CBoEDSCBkGDoEHQIGgEDdly+IJkywG2HOCFRtAgaBA0CBra468cY8w+H15oEDRsM63r01fADV22HGTLAU4O8EIjaBA0CBoEDYJG0CBoEDQIGgTNf3gBmaVYP9pbCnUAAAAASUVORK5CYII='

/**
 * 自包含样例图：先找本地自测生成的图，没找到就把内嵌的 PNG 写出来。
 * 这样 `python test/run_all.py` 在任何干净克隆里都能直接跑这一项。
 */
function findSample() {
  const root = fileURLToPath(new URL('../.test-tmp/', import.meta.url))
  mkdirSync(root, { recursive: true })
  for (const entry of readdirSync(root, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue
    const candidate = join(root, entry.name, 'sample.png')
    if (existsSync(candidate)) return candidate
  }
  const path = join(root, 'selfcontained-sample.png')
  if (!existsSync(path)) writeFileSync(path, Buffer.from(SAMPLE_PNG_BASE64, 'base64'))
  return path
}

async function main() {
  console.log('dsh-mech-workbench v0.4 Node 层自测')
  testSecondReader()
  testMustConfirm()
  testBBoxItems()
  testContentFrom()
  await testEndToEnd()
  console.log()
  console.log(`通过 ${passed.length} 项，失败 ${failed.length} 项`)
  for (const item of failed) console.log(`  × ${item}`)
  process.exitCode = failed.length ? 1 : 0
}

await main()