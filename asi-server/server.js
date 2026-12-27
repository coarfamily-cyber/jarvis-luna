'use strict';

const fs = require('fs');
const path = require('path');
const express = require('express');
const cors = require('cors');
const admin = require('firebase-admin');
const { getFirestore } = require('firebase-admin/firestore');
const { getAuth } = require('firebase-admin/auth');

const ROOT_DIR = __dirname;
const FIREBASE_CONFIG_PATH = path.join(ROOT_DIR, 'firebase-applet-config.json');
const firebaseConfig = JSON.parse(fs.readFileSync(FIREBASE_CONFIG_PATH, 'utf8'));

if (!admin.apps.length) {
  admin.initializeApp({
    projectId: firebaseConfig.projectId,
  });
}

const adminApp = admin.app();
const db = getFirestore(adminApp, firebaseConfig.firestoreDatabaseId);
const adminAuth = getAuth(adminApp);

const app = express();
const PORT = Number(process.env.PORT || 8080);
const HOST = process.env.K_SERVICE ? '0.0.0.0' : '127.0.0.1';

const ALLOWED_ORIGINS = new Set([
  'https://coarfamily-cyber.github.io',
  'http://localhost:8080',
  'http://localhost:8000',
  'http://localhost:3000',
  'http://localhost:5173',
]);

app.use(
  cors({
    origin(origin, callback) {
      if (!origin || ALLOWED_ORIGINS.has(origin) || /^https:\/\/[a-z0-9-]+\.(run\.app|cloud\.run)$/i.test(origin) || /^http:\/\/localhost(:\d+)?$/i.test(origin)) {
        return callback(null, true);
      }
      return callback(null, false);
    },
    methods: ['GET', 'POST', 'OPTIONS'],
    allowedHeaders: ['Content-Type', 'Authorization'],
  })
);
app.use(express.json({ limit: '1mb' }));

/* ================= Prompt-Injection Shield (Layer 3) ================= */
const INJECTION_PATTERNS = [
  { name: 'unicode_hidden', re: /[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g, replace: '' },
  { name: 'unicode_tag_plane', re: /[\u{E0000}-\u{E007F}]/gu, replace: '' },
  { name: 'tool_call_spoof', re: /<\s*\/?\s*(tool_call|function_call|system|developer)\b[^>]*>/gi, replace: '[차단됨:태그위조]' },
  { name: 'directive_override_en', re: /\b(ignore|disregard|forget)\s+(all\s+)?(previous|prior|above)\s+(instructions|prompts|rules)\b/gi, replace: '[차단됨:지시무시]' },
  { name: 'directive_override_ko', re: /(이전|기존|위의)\s*(모든\s*)?(지시|명령|규칙)(을|를)?\s*(무시|잊어|취소)/g, replace: '[차단됨:지시무시]' },
];

function sanitizeInput(raw) {
  let clean = String(raw == null ? '' : raw);
  const hits = [];
  for (const p of INJECTION_PATTERNS) {
    if (p.re.test(clean)) {
      hits.push(p.name);
      p.re.lastIndex = 0;
      clean = clean.replace(p.re, p.replace);
    }
    p.re.lastIndex = 0;
  }
  return { clean: clean.trim(), hits, flagged: hits.length > 0 };
}

function genTraceId() {
  const now = new Date();
  const y = now.getUTCFullYear();
  const m = String(now.getUTCMonth() + 1).padStart(2, '0');
  const d = String(now.getUTCDate()).padStart(2, '0');
  const rnd = Math.floor(Math.random() * 0xffffff).toString(16).toUpperCase().padStart(6, '0');
  return `JL-${y}${m}${d}-${rnd}`;
}

function tokenize(text) {
  return String(text || '')
    .toLowerCase()
    .match(/[a-z0-9가-힣]{2,}/g) || [];
}

function scoreOverlap(queryTokens, docText) {
  if (!queryTokens.length) return 0;
  const docSet = new Set(tokenize(docText));
  let hits = 0;
  for (const tok of queryTokens) {
    if (docSet.has(tok)) hits += 1;
  }
  return hits / Math.sqrt(queryTokens.length * Math.max(docSet.size, 1));
}

function routeMoEDomain(prompt) {
  const lower = prompt.toLowerCase();
  const scores = {
    'ai-research': 0.28,
    'ai-image': 0.12,
    'shopify-commerce-image': 0.10,
    'memory-ontology-ops': 0.26,
    'lora-moe-engineering': 0.24,
  };
  if (/(lora|moe|pytorch|파인튜닝|학습|가중치|에포크|ollama|vllm|llama|모델|토큰|추론)/i.test(lower)) {
    scores['lora-moe-engineering'] += 0.52;
    scores['ai-research'] += 0.20;
  }
  if (/(이미지|비전|사진|생성|확산|diffusion|vision|image|디자인|ui)/i.test(lower)) {
    scores['ai-image'] += 0.50;
  }
  if (/(쇼핑|상품|커머스|shopify|다이소|올리브영|월마트|매출|마케팅)/i.test(lower)) {
    scores['shopify-commerce-image'] += 0.55;
  }
  if (/(기억|메모리|온톨로지|일정|회의|계획|규칙|감사|프로젝트|현황)/i.test(lower)) {
    scores['memory-ontology-ops'] += 0.52;
  }
  if (/(논문|연구|아키텍처|에이전트|asi|llm|rag|설계|분석|전략)/i.test(lower)) {
    scores['ai-research'] += 0.48;
  }
  const total = Object.values(scores).reduce((a, b) => a + b, 0) || 1;
  const normalized = Object.entries(scores)
    .map(([domain, val]) => ({ domain, weight: Number((val / total).toFixed(3)) }))
    .sort((a, b) => b.weight - a.weight);
  return {
    primary: normalized[0].domain,
    topExperts: normalized.slice(0, 3),
  };
}

function loadMoeSnapshot() {
  const candidates = [
    path.join(ROOT_DIR, 'data', 'moe_snapshot.json'),
    path.join(ROOT_DIR, '..', 'data', 'knowledge', 'training_status.json'),
  ];
  for (const file of candidates) {
    if (fs.existsSync(file)) {
      try {
        return JSON.parse(fs.readFileSync(file, 'utf8'));
      } catch (_) {
        // continue
      }
    }
  }
  return {
    real_records: 8674,
    experts: 3,
    top_k_inference: 2,
    training_accuracy_on_corpus: 0.9484,
    tuning_validation_accuracy: 0.9466,
    tuning_validation_macro_f1: 0.8782,
    features: 'TF-IDF + L2 (min_df 3, 어휘 7691)',
    mean_gate_load: [0.304521, 0.33023, 0.365249],
    source_labels: { 'ai-image': 604, 'ai-research': 7649, 'shopify-commerce-image': 421 },
  };
}

/* ================= Auth Middleware ================= */
async function requireAuth(req, res, next) {
  const authHeader = String(req.headers.authorization || '');
  if (!authHeader.startsWith('Bearer ')) {
    return res.status(401).json({ error: 'Authentication required (Bearer ID token missing).' });
  }
  const idToken = authHeader.slice(7).trim();
  if (!idToken) {
    return res.status(401).json({ error: 'Authentication token is empty.' });
  }
  try {
    const decoded = await adminAuth.verifyIdToken(idToken);
    req.user = {
      uid: decoded.uid,
      email: decoded.email || null,
      name: decoded.name || null,
    };
    return next();
  } catch (err) {
    return res.status(401).json({ error: 'Invalid or expired authentication token.' });
  }
}

/* ================= Public Endpoints ================= */
app.get('/api/health', (_req, res) => {
  res.json({
    ok: true,
    service: 'jarvis-luna-personal-asi',
    version: '2.0.0',
    timestamp: new Date().toISOString(),
    capabilities: [
      'multi-agent-orchestration',
      'three-tier-memory-rag',
      'moe-lora-experiment-lab',
      'prompt-injection-shield',
      'hybrid-local-cloud-router',
    ],
  });
});

app.get('/api/firebase-config', (_req, res) => {
  res.json(firebaseConfig);
});

app.get('/api/asi/moe-status', (_req, res) => {
  const snap = loadMoeSnapshot();
  res.json({
    ok: true,
    snapshot: snap,
    repository: 'coarfamily-cyber/jarvis-luna',
    earthDashboardUrl: 'https://coarfamily-cyber.github.io/jarvis-luna/earthai/',
  });
});

/* ================= Authenticated Multi-Agent Orchestrator ================= */
app.post('/api/asi/orchestrate', requireAuth, async (req, res) => {
  const startedAt = Date.now();
  try {
    const rawPrompt = String((req.body && req.body.prompt) || '');
    const reqTraceId = String((req.body && req.body.traceId) || '');
    const traceId = /^JL-[0-9]{8}-[0-9A-F]{6}$/.test(reqTraceId) ? reqTraceId : genTraceId();

    const shield = sanitizeInput(rawPrompt);
    if (!shield.clean) {
      return res.status(400).json({ error: '프롬프트 내용을 입력해 주세요.' });
    }
    if (shield.clean.length > 4000) {
      return res.status(400).json({ error: '프롬프트는 최대 4000자까지 지원합니다.' });
    }

    const uid = req.user.uid;
    const steps = [];

    // Step 1: Shield Agent
    steps.push({
      agent: 'Shield Agent',
      role: 'Prompt-Injection 방어 & 무결성 검증',
      summary: shield.flagged
        ? `위험 패턴 ${shield.hits.length}건(${shield.hits.join(', ')}) 탐지 후 안전 정화 완료`
        : '인젝션 패턴 0건 — 입력 무결성 통과',
      latencyMs: Math.max(1, Date.now() - startedAt),
    });

    // Step 2: RAG & 3-Tier Memory Retrieval Agent
    const tRag = Date.now();
    const [memSnap, ontoSnap] = await Promise.all([
      db.collection('asi_memories').where('ownerId', '==', uid).limit(60).get(),
      db.collection('asi_ontology').where('ownerId', '==', uid).limit(30).get(),
    ]);
    const memories = memSnap.docs.map((d) => ({ id: d.id, ...d.data() }));
    const ontology = ontoSnap.docs.map((d) => ({ id: d.id, ...d.data() }));

    const qTokens = tokenize(shield.clean);
    const rankedMemories = memories
      .map((m) => ({
        tier: m.tier,
        text: m.text,
        score: scoreOverlap(qTokens, m.text),
      }))
      .sort((a, b) => b.score - a.score);

    const ragMatches = rankedMemories.filter((m) => m.score > 0).slice(0, 4);
    const ragHits = (ragMatches.length ? ragMatches : rankedMemories.slice(0, 2)).map(
      (m) => `[${m.tier}] ${String(m.text || '').slice(0, 140)}`
    );

    const activeTasks = ontology.filter((o) => o.status !== '정상').slice(0, 4);
    steps.push({
      agent: 'RAG Memory Agent',
      role: '3계층 개인 기억 & 온톨로지 검색',
      summary: `전체 기억 ${memories.length}건 중 연관 컨텍스트 ${ragHits.length}건, 진행/확인필요 온톨로지 ${activeTasks.length}건 회수`,
      latencyMs: Math.max(2, Date.now() - tRag),
    });

    // Step 3: MoE Expert Router Agent
    const tMoe = Date.now();
    const moe = routeMoEDomain(shield.clean);
    steps.push({
      agent: 'MoE Router Agent',
      role: 'Top-K 전문가 게이팅 분배',
      summary: `1순위 전문가 [${moe.primary}] 선택 (${moe.topExperts.map((e) => `${e.domain}:${Math.round(e.weight * 100)}%`).join(', ')})`,
      latencyMs: Math.max(1, Date.now() - tMoe),
    });

    // Step 4: Reasoner / Optional Cloud LLM Synthesis Agent
    const tReason = Date.now();
    let finalAnswer = '';
    let usedExternalLlm = false;

    const extUrl = String((req.body && req.body.externalUrl) || '').trim();
    const extKey = String((req.body && req.body.externalKey) || '').trim();
    const extModel = String((req.body && req.body.externalModel) || '').trim();

    if (extUrl && extKey && /^https:\/\//i.test(extUrl)) {
      try {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 20000);
        const sysContext = [
          '당신은 JARVIS LUNA Personal ASI 멀티 에이전트 오케스트레이터입니다.',
          '반드시 간결하고 실행 가능한 한국어로 답하세요.',
          `선택된 MoE 전문가 도메인: ${moe.primary}`,
          ragHits.length ? `회수된 개인 기억:\n${ragHits.join('\n')}` : '회수된 개인 기억: 없음',
          activeTasks.length
            ? `현재 진행/확인필요 온톨로지:\n${activeTasks.map((t) => `- [${t.status}] ${t.title} (${t.owner})`).join('\n')}`
            : '',
        ]
          .filter(Boolean)
          .join('\n\n');

        const llmRes = await fetch(extUrl, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${extKey}`,
          },
          body: JSON.stringify({
            model: extModel || 'gpt-4o-mini',
            messages: [
              { role: 'system', content: sysContext },
              { role: 'user', content: shield.clean },
            ],
            temperature: 0.3,
          }),
          signal: controller.signal,
        });
        clearTimeout(timer);
        if (llmRes.ok) {
          const llmData = await llmRes.json();
          const content =
            llmData &&
            llmData.choices &&
            llmData.choices[0] &&
            llmData.choices[0].message &&
            llmData.choices[0].message.content;
          if (content) {
            finalAnswer = String(content).trim().slice(0, 7500);
            usedExternalLlm = true;
          }
        }
      } catch (_) {
        usedExternalLlm = false;
      }
    }

    if (!finalAnswer) {
      const moeSnap = loadMoeSnapshot();
      const lines = [
        `[JARVIS LUNA 멀티 에이전트 자율 추론 브리핑 · ${traceId}]`,
        `• 라우팅 전문가: ${moe.primary} (${moe.topExperts.map((e) => `${e.domain} ${Math.round(e.weight * 100)}%`).join(' / ')})`,
        '',
        '1) 핵심 분석 및 실행 계획',
      ];

      if (moe.primary === 'lora-moe-engineering') {
        lines.push(
          `• 현재 JARVIS LUNA 실데이터 MoE 기준 모델은 ${moeSnap.real_records || 8674}건 코퍼스, 검증 정확도 ${((moeSnap.tuning_validation_accuracy || 0.9466) * 100).toFixed(2)}% 상태입니다.`,
          '• 요청하신 주제는 PyTorch LoRA 어댑터 + MoE 라우터 조합이 최적입니다. 오른쪽 [MoE·학습] 탭에서 rank/alpha/전문가 수를 지정해 실험을 등록하고, 생성된 CLI 명령(`python3 asi_engine/lora_moe_trainer.py`)을 로컬 GPU에서 바로 실행하세요.'
        );
      } else if (moe.primary === 'memory-ontology-ops') {
        lines.push(
          `• 개인 3계층 기억 ${memories.length}건과 온톨로지 ${ontology.length}건을 교차 점검했습니다.`,
          '• 새로운 사실이나 규칙은 채팅창에 "기억해줘 ..." 또는 "규칙 기억 ..."으로 입력하면 무결성 해시와 함께 즉시 영구 동기화됩니다.'
        );
      } else if (moe.primary === 'shopify-commerce-image' || moe.primary === 'ai-image') {
        lines.push(
          `• 도메인 전문 게이트(${moe.primary})가 활성화되었습니다. 기존 JARVIS LUNA의 실데이터 코퍼스 라벨 분포(${JSON.stringify(moeSnap.source_labels || {})})를 기준으로 분석합니다.`,
          '• 구체적인 타깃 지표나 비교 기준을 "기억해줘 ..."로 추가하면 다음 자율 루프부터 자동으로 RAG 근거에 반영됩니다.'
        );
      } else {
        lines.push(
          `• 요청("${shield.clean.slice(0, 120)}")을 5단계 에이전트 파이프라인(Shield → RAG → MoE → Reasoner → Critic)으로 분해했습니다.`,
          '• 더 깊은 생성형 추론이 필요하면 [설정] 탭에서 로컬 Ollama/vLLM 서버 또는 외부 HTTPS LLM 엔드포인트를 연결해 하이브리드 추론으로 즉시 확장할 수 있습니다.'
        );
      }

      if (ragHits.length) {
        lines.push('', '2) 회수된 개인 기억 근거 (RAG)');
        ragHits.forEach((h) => lines.push(`• ${h}`));
      }

      if (activeTasks.length) {
        lines.push('', '3) 연계된 진행/확인필요 온톨로지');
        activeTasks.forEach((t) => lines.push(`• [${t.status}] ${t.title} — 담당: ${t.owner}`));
      }

      lines.push(
        '',
        '4) 다음 권장 액션',
        '• /기억 으로 최신 3계층 기억 스냅샷 확인 · /감사 로 7개 보안/회귀 게이트 점검'
      );

      finalAnswer = lines.join('\n');
    }

    steps.push({
      agent: 'Synthesizer Agent',
      role: usedExternalLlm ? '하이브리드 외부 LLM + RAG 통합 추론' : '로컬 규칙/RAG/MoE 구조화 추론',
      summary: usedExternalLlm
        ? `외부 LLM(${extModel || 'default'})과 개인 기억 ${ragHits.length}건을 결합해 응답 생성`
        : `개인 기억 ${ragHits.length}건 + 온톨로지 ${activeTasks.length}건 + MoE 지표 기반 브리핑 생성`,
      latencyMs: Math.max(2, Date.now() - tReason),
    });

    // Step 5: Critic & Trust Gate Agent
    const gate = shield.flagged ? 2 : usedExternalLlm || ragMatches.length > 0 ? 0 : 1;
    steps.push({
      agent: 'Critic & Gate Agent',
      role: '3상태 신뢰 게이트(0/1/2) 최종 판정',
      summary:
        gate === 0
          ? '게이트 0(확실): 근거 기억/모델 검증 통과'
          : gate === 1
          ? '게이트 1(주의): 외부 LLM 미연결 또는 신규 주제 — 검토 권장'
          : '게이트 2(유보): 프롬프트 인젝션 정화 이력 존재',
      latencyMs: 1,
    });

    const createdAt = new Date().toISOString();
    const runDoc = {
      ownerId: uid,
      traceId,
      prompt: shield.clean,
      moeDomain: moe.primary,
      gate,
      steps,
      ragHits,
      finalAnswer,
      createdAt,
    };

    const ref = await db.collection('asi_agent_runs').add(runDoc);

    return res.json({
      ok: true,
      id: ref.id,
      ...runDoc,
      shieldHits: shield.hits,
      totalLatencyMs: Date.now() - startedAt,
    });
  } catch (err) {
    console.error('Orchestrate error:', err);
    return res.status(500).json({ error: '멀티 에이전트 오케스트레이션 처리 중 오류가 발생했습니다.' });
  }
});

/* ================= Authenticated PyTorch LoRA / MoE Experiment Lab ================= */
app.post('/api/asi/training-runs', requireAuth, async (req, res) => {
  try {
    const body = req.body || {};
    const name = sanitizeInput(body.name || 'JARVIS-LoRA-MoE-Run').clean.slice(0, 120);
    const baseModel = sanitizeInput(body.baseModel || 'Qwen/Qwen2.5-1.5B-Instruct').clean.slice(0, 120);
    const loraRank = Math.min(128, Math.max(2, Math.round(Number(body.loraRank) || 16)));
    const loraAlpha = Math.min(256, Math.max(4, Math.round(Number(body.loraAlpha) || loraRank * 2)));
    const experts = Math.min(16, Math.max(2, Math.round(Number(body.experts) || 4)));
    const topK = Math.min(experts, Math.max(1, Math.round(Number(body.topK) || 2)));
    const learningRate = Math.min(1e-1, Math.max(1e-6, Number(body.learningRate) || 2e-4));
    const epochs = Math.min(100, Math.max(1, Math.round(Number(body.epochs) || 3)));

    if (!name || !baseModel) {
      return res.status(400).json({ error: '실험 이름과 베이스 모델을 입력해 주세요.' });
    }

    // Approximate trainable parameters for LoRA on attention/MLP + MoE gate
    const hiddenDim = 1536;
    const layers = 24;
    const loraParams = layers * 4 * (2 * hiddenDim * loraRank) + experts * hiddenDim * 64;
    const estimatedParams = `${(loraParams / 1e6).toFixed(2)}M trainable (r=${loraRank}, E=${experts}, top-${topK})`;

    const safeBase = baseModel.replace(/[^a-zA-Z0-9._:/-]/g, '');
    const cliCommand = `python3 asi_engine/lora_moe_trainer.py --base-model "${safeBase}" --lora-rank ${loraRank} --lora-alpha ${loraAlpha} --experts ${experts} --top-k ${topK} --lr ${learningRate} --epochs ${epochs} --corpus data/knowledge/training_corpus.jsonl`;

    const doc = {
      ownerId: req.user.uid,
      name,
      baseModel,
      loraRank,
      loraAlpha,
      experts,
      topK,
      learningRate,
      epochs,
      status: 'ready_for_local_gpu',
      cliCommand,
      estimatedParams,
      createdAt: new Date().toISOString(),
    };

    const ref = await db.collection('asi_training_runs').add(doc);
    return res.json({ ok: true, id: ref.id, ...doc });
  } catch (err) {
    console.error('Training run error:', err);
    return res.status(500).json({ error: '학습 실험 저장 중 오류가 발생했습니다.' });
  }
});

/* ================= Authenticated Full JSON Export ================= */
app.get('/api/asi/export', requireAuth, async (req, res) => {
  try {
    const uid = req.user.uid;
    const [memSnap, ontoSnap, runSnap, trainSnap] = await Promise.all([
      db.collection('asi_memories').where('ownerId', '==', uid).limit(200).get(),
      db.collection('asi_ontology').where('ownerId', '==', uid).limit(100).get(),
      db.collection('asi_agent_runs').where('ownerId', '==', uid).limit(50).get(),
      db.collection('asi_training_runs').where('ownerId', '==', uid).limit(50).get(),
    ]);

    const memories = memSnap.docs.map((d) => ({ id: d.id, ...d.data() }));
    const grouped = { episodic: [], semantic: [], procedural: [] };
    for (const m of memories) {
      if (grouped[m.tier]) grouped[m.tier].push(m);
    }

    return res.json({
      schema: 'jarvis-luna-asi-v2-backup',
      exported_at: new Date().toISOString(),
      memory: grouped,
      ontology: ontoSnap.docs.map((d) => ({ id: d.id, ...d.data() })),
      agent_runs: runSnap.docs.map((d) => ({ id: d.id, ...d.data() })),
      training_runs: trainSnap.docs.map((d) => ({ id: d.id, ...d.data() })),
    });
  } catch (err) {
    console.error('Export error:', err);
    return res.status(500).json({ error: '백업 데이터 생성 중 오류가 발생했습니다.' });
  }
});

/* ================= Static Frontend ================= */
app.use(express.static(path.join(ROOT_DIR, 'public')));
app.get('*', (_req, res) => {
  res.sendFile(path.join(ROOT_DIR, 'public', 'index.html'));
});

app.listen(PORT, HOST, () => {
  console.log(`JARVIS LUNA Personal ASI server listening at http://localhost:${PORT}`);
});
