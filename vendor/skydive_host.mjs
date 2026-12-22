#!/usr/bin/env node
/**
 * skydive_host.mjs —— voicework 的 dsh-skydive 独立 sidecar 宿主。
 *
 * 不依赖 DeepSeek Harness：直接实例化 vendor/dsh-skydive 的 SkydiveEngine，
 * 以 mode='external'（OpenAI 兼容 /chat/completions + image_url）驱动视觉循环，
 * 通过 stdio NDJSON 驱动原生桥（采屏 / UIA / 键鼠注入）。
 *
 * 启动协议：
 *   1. 父进程从 stdin 写入一行 JSON 配置（含 LLM Key，不落盘）；
 *   2. 宿主绑定 127.0.0.1 随机端口，stdout 输出一行 {"ready":true,"port":...}；
 *   3. 父进程经 HTTP（x-skydive-token）控制 /health /events /run /stop /approve /observe /shutdown。
 *
 * 上游：https://github.com/anfreshman/dsh-skydive （MIT），commit bfc66461ddbd
 */
import http from 'node:http'
import { createInterface } from 'node:readline'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'

// 保护 stdout 握手行：所有库内日志改走 stderr
const _stderr = (...args) => {
  try {
    process.stderr.write(`[skydive-host ${new Date().toISOString().slice(11, 19)}] ${args.map((a) => (typeof a === 'string' ? a : JSON.stringify(a))).join(' ')}\n`)
  } catch { /* ignore */ }
}
const log = (...args) => _stderr(...args)
console.log = log
console.info = log
console.warn = log
console.error = log

process.on('unhandledRejection', (err) => log('unhandledRejection:', String(err?.stack || err)))
process.on('uncaughtException', (err) => log('uncaughtException:', String(err?.stack || err)))

async function readConfigLine() {
  const rl = createInterface({ input: process.stdin, crlfDelay: Infinity })
  const timeout = new Promise((_, reject) => setTimeout(() => reject(new Error('等待父进程配置超时 (15s)')), 15000).unref())
  const line = await Promise.race([
    new Promise((resolve) => { rl.once('line', (l) => resolve(l)); rl.once('close', () => resolve('')) }),
    timeout,
  ])
  rl.close()
  try { process.stdin.pause() } catch { /* ignore */ }
  if (!line || !line.trim()) throw new Error('未收到配置行')
  return JSON.parse(line)
}

function sendJson(res, code, obj) {
  const text = JSON.stringify(obj)
  res.writeHead(code, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'content-length': Buffer.byteLength(text),
  })
  res.end(text)
}

async function readBody(req, limit = 1024 * 1024) {
  let size = 0
  const chunks = []
  for await (const chunk of req) {
    size += chunk.length
    if (size > limit) throw new Error('请求体超过限制')
    chunks.push(chunk)
  }
  if (!chunks.length) return {}
  return JSON.parse(Buffer.concat(chunks).toString('utf8'))
}

async function listOpenWindowsSafe(engine) {
  try {
    const cap = await engine.observe()
    const list = Array.isArray(cap?.openWindows) ? cap.openWindows : []
    return { foreground: cap?.foreground || {}, openWindows: list, elements: cap?.elements || [] }
  } catch (err) {
    return { error: String(err?.message || err) }
  }
}

async function main() {
  const cfg = await readConfigLine()
  const token = String(cfg.token || '')
  if (!token) throw new Error('缺少 token')

  const dataDir = String(cfg.dataDir || '')
  if (dataDir) mkdirSync(dataDir, { recursive: true })
  const nativeDir = String(cfg.nativeDir || join(dataDir, 'native', 'bin'))
  mkdirSync(nativeDir, { recursive: true })

  const { SkydiveEngine, DEFAULT_CONFIG } = await import('./dsh-skydive/lib/engine.js')
  const { NativeBridge } = await import('./dsh-skydive/lib/native-bridge.js')

  const flags = cfg.flags || {}
  const llm = cfg.llm || {}
  if (!llm.baseUrl || !llm.apiKey || !llm.model) throw new Error('缺少视觉 LLM 配置（baseUrl / apiKey / model）')

  const nativeExe = join(nativeDir, 'SkydiveNative.exe')
  const native = new NativeBridge({ exePath: nativeExe, log })
  const config = {
    ...DEFAULT_CONFIG,
    mode: 'external',
    externalBaseUrl: String(llm.baseUrl),
    externalApiKey: String(llm.apiKey),
    externalModel: String(llm.model),
    disableThinking: true,
    safetyBrake: flags.safetyBrake !== false,
    verifyBeforeDone: flags.verifyBeforeDone !== false,
    showOverlayHud: flags.overlayHud !== false,
    maxWidth: Number(flags.maxWidth) || DEFAULT_CONFIG.maxWidth,
    jpegQuality: Number(flags.jpegQuality) || DEFAULT_CONFIG.jpegQuality,
    maxStuckSteps: Number(flags.maxStuckSteps) || DEFAULT_CONFIG.maxStuckSteps,
  }
  // DSH 宿主上下文留空：external 模式下引擎不会访问 ctx.llm / attachments / speechToText
  const engine = new SkydiveEngine({}, {
    config,
    native,
    memoryFilePath: dataDir ? join(dataDir, 'computer-memory.jsonl') : '',
    log,
  })
  log(`engine 就绪 mode=external model=${llm.model} baseUrl=${llm.baseUrl}`)

  const sseClients = new Set()
  const broadcast = (ev) => {
    const payload = `event: ${ev.type}\ndata: ${JSON.stringify(ev)}\n\n`
    for (const res of sseClients) {
      try { res.write(payload) } catch { sseClients.delete(res) }
    }
  }
  engine.on('event', broadcast)
  const heartbeat = setInterval(() => {
    for (const res of sseClients) {
      try { res.write(': ping\n\n') } catch { sseClients.delete(res) }
    }
  }, 15000)
  heartbeat.unref?.()

  let shuttingDown = false
  const shutdown = async (code = 0) => {
    if (shuttingDown) return
    shuttingDown = true
    try { clearInterval(heartbeat) } catch { /* ignore */ }
    for (const res of sseClients) { try { res.end() } catch { /* ignore */ } }
    sseClients.clear()
    try { await engine.dispose() } catch (err) { log('dispose 失败:', String(err?.message || err)) }
    try { server.close() } catch { /* ignore */ }
    setTimeout(() => process.exit(code), 60)
  }
  process.on('SIGTERM', () => { shutdown(0) })
  process.on('SIGINT', () => { shutdown(0) })

  const server = http.createServer(async (req, res) => {
    try {
      const u = new URL(req.url || '/', 'http://127.0.0.1')
      const path = u.pathname
      if (req.method === 'OPTIONS') {
        res.writeHead(204)
        return res.end()
      }
      if (req.headers['x-skydive-token'] !== token) {
        return sendJson(res, 401, { ok: false, error: 'unauthorized' })
      }

      if (req.method === 'GET' && path === '/health') {
        return sendJson(res, 200, { ok: true, pid: process.pid, status: engine.getSnapshot().status })
      }

      if (req.method === 'GET' && path === '/events') {
        res.writeHead(200, {
          'content-type': 'text/event-stream; charset=utf-8',
          'cache-control': 'no-cache, no-transform',
          connection: 'keep-alive',
        })
        res.write(`event: snapshot\ndata: ${JSON.stringify({ type: 'snapshot', ts: Date.now(), data: engine.getSnapshot() })}\n\n`)
        sseClients.add(res)
        req.on('close', () => sseClients.delete(res))
        return
      }

      if (req.method === 'GET' && path === '/status') {
        return sendJson(res, 200, { ok: true, snapshot: engine.getSnapshot() })
      }

      if (req.method === 'POST' && path === '/run') {
        const body = await readBody(req)
        const goal = String(body.goal || '').trim()
        if (!goal) return sendJson(res, 400, { ok: false, error: '缺少 goal' })
        const overrides = (body.overrides && typeof body.overrides === 'object') ? body.overrides : {}
        const started = await engine.start(goal, overrides)
        // 后台执行的结果 Promise 必须有兜底 catch，避免未处理拒绝让宿主退出
        Promise.resolve(started.promise).catch((err) => log('run promise 拒绝:', String(err?.message || err)))
        return sendJson(res, 200, { ok: true, runId: started.runId, snapshot: engine.getSnapshot() })
      }

      if (req.method === 'POST' && path === '/stop') {
        const body = await readBody(req)
        const out = await engine.stop(String(body.reason || 'voicework_stop'))
        return sendJson(res, 200, { ok: true, ...out, snapshot: engine.getSnapshot() })
      }

      if (req.method === 'POST' && path === '/resume') {
        const body = await readBody(req)
        const out = await engine.resume(String(body.steer || ''))
        return sendJson(res, 200, { ok: true, runId: out?.runId || '', snapshot: engine.getSnapshot() })
      }

      if (req.method === 'POST' && path === '/approve') {
        const body = await readBody(req)
        const out = engine.resolveApproval(String(body.decision || 'abort'))
        return sendJson(res, out.ok ? 200 : 409, { ...out, snapshot: engine.getSnapshot() })
      }

      if (req.method === 'POST' && path === '/observe') {
        const body = await readBody(req)
        const cap = await engine.observe()
        const out = {
          ok: true,
          width: cap.width,
          height: cap.height,
          bytes: cap.bytes,
          foreground: cap.foreground,
          cursor: cap.cursor,
          elements: cap.elements,
          timingMs: cap.timingMs,
        }
        if (body?.preview) out.previewDataUrl = `data:image/jpeg;base64,${cap.jpegBase64}`
        return sendJson(res, 200, out)
      }

      if (req.method === 'GET' && path === '/windows') {
        return sendJson(res, 200, { ok: true, ...(await listOpenWindowsSafe(engine)) })
      }

      if (req.method === 'POST' && path === '/config') {
        const body = await readBody(req)
        const next = engine.updateConfig(body || {})
        return sendJson(res, 200, { ok: true, config: next })
      }

      if (req.method === 'POST' && path === '/shutdown') {
        sendJson(res, 200, { ok: true })
        setTimeout(() => { shutdown(0) }, 20)
        return
      }

      return sendJson(res, 404, { ok: false, error: `未找到接口: ${req.method} ${path}` })
    } catch (err) {
      log('请求处理失败:', String(err?.stack || err))
      try { sendJson(res, 500, { ok: false, error: String(err?.message || err).slice(0, 500) }) } catch { /* ignore */ }
    }
  })

  server.on('error', (err) => {
    log('HTTP 服务错误:', String(err?.message || err))
  })

  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(Number(cfg.port) || 0, '127.0.0.1', resolve)
  })
  const port = server.address().port
  process.stdout.write(JSON.stringify({ ready: true, port, pid: process.pid }) + '\n')
}

main().catch((err) => {
  log('启动失败:', String(err?.stack || err))
  try { process.stdout.write(JSON.stringify({ ready: false, error: String(err?.message || err) }) + '\n') } catch { /* ignore */ }
  process.exit(1)
})
