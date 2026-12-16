export const meta = {
  name: 'staged-research',
  description: 'Staged research: a limit check before every stage, at most N items in parallel, each agent writes its own checkpoint file',
  phases: [
    { title: 'Limit check', detail: 'reads the usage-limit snapshot before each stage' },
    { title: 'Research', detail: 'items in stages of N, research then a light fact-check' },
  ],
}
// Template for a staged research run. Copy it into the Workflow tool's `script` (inline), fill CTX and the prompts.
// args: { run: '<abs path to pig-game-base/research/architecture/<run>>', repo: '<abs repo path>', items: [{ id: 'gap4', title: '...' }],
//         parallel: 2, verify: true, threshold: 20 }
// Each item's task text lives in <run>/plan.json (items[].task), so args stay small.

const RUN = args.run
const REPO = args.repo
const P = args.parallel || 2
const LIMITS = REPO + '/pig-game-development/.agents/skills/heavy-research/scripts/limits.py'

const CTX = [
  // Project context: what the project is, which docs hold settled conclusions (read selectively), source rules.
  'Today is <date>. Primary sources only; cite a URL for every fact and command.',
].join('\n')

const STR = { type: 'string' }
const RESEARCH_SCHEMA = {
  type: 'object',
  properties: {
    answer: STR,
    recommendations: { type: 'array', items: { type: 'object', properties: { item: STR, why: STR, priority: { type: 'string', enum: ['must', 'should', 'optional', 'avoid'] }, source_url: STR }, required: ['item', 'why', 'priority', 'source_url'] } },
    facts: { type: 'array', items: { type: 'object', properties: { fact: STR, source_url: STR, confidence: { type: 'string', enum: ['high', 'medium', 'low'] } }, required: ['fact', 'source_url', 'confidence'] } },
    doc_changes: { type: 'array', items: { type: 'object', properties: { file: STR, change: STR }, required: ['file', 'change'] } },
    open_questions: { type: 'array', items: STR },
  },
  required: ['answer', 'recommendations', 'facts', 'doc_changes', 'open_questions'],
}
const VERIFY_SCHEMA = {
  type: 'object',
  properties: {
    overall: STR,
    checks: { type: 'array', items: { type: 'object', properties: { item: STR, verdict: { type: 'string', enum: ['confirmed', 'corrected', 'wrong', 'unverified'] }, correction: STR, source_url: STR }, required: ['item', 'verdict', 'correction', 'source_url'] } },
    missing: { type: 'array', items: STR },
  },
  required: ['overall', 'checks', 'missing'],
}
const LIMIT_SCHEMA = {
  type: 'object',
  properties: { decision: { type: 'string', enum: ['continue', 'stop', 'unknown'] }, raw: STR },
  required: ['decision', 'raw'],
}

// The checkpoint is written by the agent itself, so a stopped run keeps every finished result.
function saveLine(it, step) {
  return 'LAST STEP: write exactly the JSON object you are about to return, wrapped as {"item": "' + it.id + '", "step": "' + step +
    '", "title": ' + JSON.stringify(it.title) + ', "result": <your JSON>}, to ' + RUN + '/checkpoints/' + it.id + '.' + step +
    '.json with the Write tool. Then return the same JSON.'
}

async function limitCheck(stage) {
  const r = await agent(
    'Run this command and report its output verbatim in raw, and its decision field in decision: python3 -I ' + LIMITS + ' --run ' + RUN +
    (args.threshold ? ' --threshold ' + args.threshold : '') + '. Do nothing else.',
    { label: 'limits:stage' + stage, phase: 'Limit check', schema: LIMIT_SCHEMA, model: 'haiku', effort: 'low' })
  return r ? r.decision : 'unknown'
}

async function doItem(it) {
  const research = await agent([
    CTX, '',
    'Your task is items[] entry with id "' + it.id + '" in ' + RUN + '/plan.json (read it with jq). Do that research.',
    'BUDGET: at most about 20 page fetches. Stop once answered or clearly undocumented and say so.',
    'In doc_changes list concrete edits the findings require (file + one or two sentences). Do not edit project files.',
    saveLine(it, 'research'),
  ].join('\n'), { label: it.id + ':research', phase: 'Research', schema: RESEARCH_SCHEMA, effort: 'medium' })
  if (!research || !args.verify) return { id: it.id, research, verification: null }
  const verification = await agent([
    CTX, '',
    'LIGHT FACT-CHECK of the research below. Try to refute the 8-12 claims that would change a doc or a command. At most about 12 fetches. Default to unverified without a primary source.',
    'Research JSON: ' + JSON.stringify(research),
    saveLine(it, 'verify'),
  ].join('\n'), { label: it.id + ':verify', phase: 'Research', schema: VERIFY_SCHEMA, effort: 'medium' })
  return { id: it.id, research, verification }
}

const done = []
let stoppedAt = null
for (let i = 0, stage = 1; i < args.items.length; i += P, stage++) {
  phase('Limit check')
  const d = await limitCheck(stage)
  if (d === 'stop') { stoppedAt = stage; log('Stage ' + stage + ': usage limit at or below the threshold, stopping. Finished items are in checkpoints.'); break }
  if (d === 'unknown') log('Stage ' + stage + ': no fresh limit data, continuing (the orchestrator must watch the limit).')
  phase('Research')
  const batch = args.items.slice(i, i + P)
  const res = await parallel(batch.map(it => () => doItem(it)))
  done.push(...res.filter(Boolean))
  log('Stage ' + stage + ' done: ' + done.length + '/' + args.items.length + ' items checkpointed')
}
return { done: done.map(x => x.id), stoppedAt, pending: args.items.map(x => x.id).filter(id => !done.some(d => d.id === id)) }
