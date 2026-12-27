'use strict';

const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');

const PORT = Number(process.env.PORT || 8080);
const LLM_BASE_URL = String(process.env.LLM_BASE_URL || '').trim().replace(/\/+$/, '');
const LLM_MODEL = String(process.env.LLM_MODEL || 'qwen2.5:7b').trim();
const LLM_API_KEY = String(process.env.LLM_API_KEY || '').trim();
const UPSTREAM_TIMEOUT_MS = Number(process.env.LLM_TIMEOUT_MS || 25000);
const MAX_BODY_BYTES = 1024 * 1024; // 1MB

const HTML_FILE = path.join(__dirname, 'jarvis-asi-chat.html');

function resolveChatEndpoint(baseUrl) {
  if (!baseUrl) return '';
  if (/\/chat\/completions$/i.test(baseUrl)) return baseUrl;
  if (/\/v1$/i.test(baseUrl)) return baseUrl + '/chat/completions';
  return baseUrl + '/v1/chat/completions';
}

function sendJson(res, statusCode, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(statusCode, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  res.end(body);
}

function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (chunk) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        reject(new Error('PAYLOAD_TOO_LARGE'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      try {
        const raw = Buffer.concat(chunks).toString('utf8');
        resolve(raw ? JSON.parse(raw) : {});
      } catch {
        reject(new Error('INVALID_JSON'));
      }
    });
    req.on('error', reject);
  });
}

function serveHtml(res) {
  fs.readFile(HTML_FILE, (err, data) => {
    if (err) {
      sendJson(res, 404, { error: 'jarvis-asi-chat.html not found' });
      return;
    }
    res.writeHead(200, {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-cache',
      'X-Content-Type-Options': 'nosniff',
    });
    res.end(data);
  });
}

const server = http.createServer(async (req, res) => {
  const urlPath = (req.url || '/').split('?')[0];

  if (req.method === 'GET' && urlPath === '/healthz') {
    sendJson(res, 200, {
      ok: true,
      llm_configured: Boolean(LLM_BASE_URL),
      model: LLM_MODEL,
      uptime_s: Math.round(process.uptime()),
    });
    return;
  }

  if (req.method === 'GET' && (urlPath === '/' || urlPath === '/jarvis-asi-chat.html')) {
    serveHtml(res);
    return;
  }

  if (req.method === 'POST' && urlPath === '/api/chat') {
    if (!LLM_BASE_URL) {
      sendJson(res, 503, { error: 'LLM_BASE_URL is not configured' });
      return;
    }

    let payload;
    try {
      payload = await readJsonBody(req);
    } catch (err) {
      const code = err.message === 'PAYLOAD_TOO_LARGE' ? 413 : 400;
      sendJson(res, code, { error: err.message });
      return;
    }

    const messages = Array.isArray(payload.messages) ? payload.messages : null;
    if (!messages || !messages.length) {
      sendJson(res, 400, { error: 'messages array is required' });
      return;
    }

    const upstreamUrl = resolveChatEndpoint(LLM_BASE_URL);
    const headers = { 'Content-Type': 'application/json' };
    if (LLM_API_KEY) headers.Authorization = 'Bearer ' + LLM_API_KEY;

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), UPSTREAM_TIMEOUT_MS);

    try {
      const upstreamResp = await fetch(upstreamUrl, {
        method: 'POST',
        headers,
        signal: controller.signal,
        body: JSON.stringify({
          model: String(payload.model || LLM_MODEL),
          messages,
          stream: false,
          temperature: typeof payload.temperature === 'number' ? payload.temperature : 0.3,
        }),
      });
      clearTimeout(timer);

      const text = await upstreamResp.text();
      if (!upstreamResp.ok) {
        sendJson(res, upstreamResp.status, {
          error: 'upstream_error',
          status: upstreamResp.status,
          detail: text.slice(0, 300),
        });
        return;
      }

      let data;
      try {
        data = JSON.parse(text);
      } catch {
        sendJson(res, 502, { error: 'invalid_upstream_json' });
        return;
      }
      sendJson(res, 200, data);
    } catch (err) {
      clearTimeout(timer);
      const isTimeout = err && err.name === 'AbortError';
      sendJson(res, isTimeout ? 504 : 502, {
        error: isTimeout ? 'upstream_timeout' : 'upstream_unreachable',
        detail: String(err && err.message ? err.message : err),
      });
    }
    return;
  }

  sendJson(res, 404, { error: 'not_found' });
});

if (require.main === module) {
  server.listen(PORT, '0.0.0.0', () => {
    console.log(`JARVIS LUNA proxy listening on :${PORT} (model=${LLM_MODEL}, configured=${Boolean(LLM_BASE_URL)})`);
  });
}

module.exports = { server, resolveChatEndpoint };
