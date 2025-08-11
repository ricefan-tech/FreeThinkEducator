# app.py
# -------------------------
# Tutor backend: Judge + Suggestions (CPU-friendly)
# - Two models: JUDGE_MODEL + SUGG_MODEL
# - Weakness tracking per user using Beta prior
# - Tag -> task_type mapping inferred from tag name
# - Robust JSON parsing (balanced extractor + END marker)
# - Fast verdict when possible (uses sympy if available)
# - Built-in HTML UI at "/"
# -------------------------

import json
import math
import os
import re
import threading
from collections import defaultdict
from typing import List, Dict, Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import logging

logger = logging.getLogger(__name__)
try:
    from sympy import sympify, Eq  # type: ignore
    HAVE_SYMPY = True
except Exception:
    HAVE_SYMPY = False

from transformers import AutoTokenizer, AutoModelForCausalLM, pipeline

try:
    import torch
    torch.set_num_threads(min(4, os.cpu_count() or 4))
except Exception:
    pass

# =========================
# Config
# =========================
JUDGE_MODEL_NAME = "Qwen/Qwen2.5-0.5B-Instruct"         # strict, tiny, CPU-friendly
SUGG_MODEL_NAME  = "TinyLlama/TinyLlama-1.1B-Chat-v1.0"

ALLOW_ORIGINS = ["http://localhost:8000"]              
MAX_Q_TOK = 256
MAX_A_TOK = 128

# =========================
# App & CORS
# =========================
app = FastAPI(title="Tutor (Two-Model: Judge + Suggestions)")
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOW_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =========================
# Models
# =========================
judge_tok = judge_llm = judge_pipe = None
sugg_tok = sugg_llm = sugg_pipe = None
judge_lock = threading.Lock()
sugg_lock = threading.Lock()

@app.on_event("startup")
def load_models():
    global judge_tok, judge_llm, judge_pipe
    global sugg_tok, sugg_llm, sugg_pipe

    # ---- Judge model (deterministic) ----
    judge_tok = AutoTokenizer.from_pretrained(JUDGE_MODEL_NAME, use_fast=True)
    judge_llm = AutoModelForCausalLM.from_pretrained(
        JUDGE_MODEL_NAME, device_map=None, torch_dtype=None
    )
    judge_pipe = pipeline("text-generation", model=judge_llm, tokenizer=judge_tok)

    # ---- Suggestion model (some exploration) ----
    sugg_tok = AutoTokenizer.from_pretrained(SUGG_MODEL_NAME, use_fast=True)
    sugg_llm = AutoModelForCausalLM.from_pretrained(
        SUGG_MODEL_NAME, device_map=None, torch_dtype=None
    )
    sugg_pipe = pipeline("text-generation", model=sugg_llm, tokenizer=sugg_tok)

@app.get("/healthz")
def healthz():
    status = "ready" if judge_pipe and sugg_pipe else "loading"
    return {"status": status, "judge_model": JUDGE_MODEL_NAME, "sugg_model": SUGG_MODEL_NAME}

# =========================
# Weakness tracking (Bayesian per tag)
# USER_SKILLS[user][tag] -> {"a": correct+1, "b": wrong+1, "n": attempts}
# =========================
USER_SKILLS: Dict[str, Dict[str, Dict[str, int]]] = defaultdict(lambda: defaultdict(lambda: {"a": 1, "b": 1, "n": 0}))
LAST_QUESTION: Dict[str, str] = {}
LAST_QUESTION_TASK: Dict[str, str] = {}

def update_skill(user_id: str, tags: List[str], is_correct: bool):
    for tag in (tags or ["overall"]):
        s = USER_SKILLS[user_id][tag]
        if is_correct: s["a"] += 1
        else: s["b"] += 1
        s["n"] += 1

def weakest_tags(user_id: str, k: int = 6) -> List[str]:
    items = []
    for tag, s in USER_SKILLS[user_id].items():
        mean = s["a"] / (s["a"] + s["b"])
        items.append((tag, mean, s["n"]))
    items.sort(key=lambda x: (x[1], x[2]))  # lowest accuracy, then fewer obs
    return [t for t,_,_ in items[:k]]

# =========================
# Task/tag mapping helpers
# =========================
def tag_to_task_type(tag: str) -> str:
    t = (tag or "").lower()
    if t.startswith(("mul","add","sub","div","frac","eq","alg_")):
        return "algebra_equation"
    if t.startswith(("calc_","deriv_","integral_")) or any(x in t for x in ("chain_rule","product_rule","quotient_rule","derivative","integral")):
        return "calculus_derivative"
    if t.startswith(("code_","io_")) or any(x in t for x in ("off_by_one","null","complexity","coding")):
        return "coding"
    if t.startswith(("lang_","grammar","punctuation","vocabulary")) or t in {"grammar","punctuation","vocabulary","commas","articles"}:
        return "language_proofread"
    return "algebra_equation"

def plan_from_weakness(user_id: str, total: int) -> List[Dict[str, Any]]:
    weak = weakest_tags(user_id, k=6) or ["overall"]
    snap = USER_SKILLS[user_id]
    weights = []
    for tag in weak:
        s = snap[tag]
        p = s["a"]/(s["a"]+s["b"])
        w = (1 - p) + 0.05  # wrongness + tiny exploration
        weights.append((tag, w))
    S = sum(w for _, w in weights) or 1.0

    counts, rem = [], total
    for tag, w in sorted(weights, key=lambda x: -x[1]):
        c = max(1, round(total * (w/S)))
        counts.append({"tag": tag, "count": c, "task_type": tag_to_task_type(tag)})
        rem -= c
    counts[0]["count"] += rem  # fix rounding to hit total
    return counts

def expand_tags_from_plan(plan: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    lst = []
    for row in plan:
        lst += [{"tag": row["tag"], "task_type": row["task_type"]}] * row["count"]
    return lst

# =========================
# Robust JSON parsing
# =========================
def _strip_md_and_fences(s: str) -> str:
    s = s.strip()
    s = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()

def _extract_balanced_json(s: str) -> Optional[str]:
    # find first '{' or '['
    start = None
    for i, ch in enumerate(s):
        if ch in "{[":
            start = i
            break
    if start is None:
        return None
    stack, in_str, esc = [], False, False
    for j in range(start, len(s)):
        ch = s[j]
        if in_str:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_str = False
            continue
        else:
            if ch == '"': in_str = True
            elif ch in "{[": stack.append("}" if ch == "{" else "]")
            elif ch in "}]":
                if not stack or stack[-1] != ch:
                    break
                stack.pop()
                if not stack:
                    return s[start:j+1]
    return None  # unfinished

def _parse_json_lenient(text: str, expect: str = "object") -> Dict[str, Any]:
    # honor END marker and strip code fences
    s = text.split("END", 1)[0]
    s = _strip_md_and_fences(s)

    cand = _extract_balanced_json(s)
    if not cand:
        # last-ditch: truncate to last closing } or ]
        idx = max(s.rfind("}"), s.rfind("]"))
        if idx == -1:
            raise ValueError("no JSON found")
        cand = s[:idx+1]

    # small repair: trailing commas
    cand = re.sub(r",\s*([}\]])", r"\1", cand)

    data = json.loads(cand)

    # normalize arrays
    if isinstance(data, list):
        data = {"items": data}
    if expect == "array" and "items" not in data:
        for v in data.values():
            if isinstance(v, list):
                data = {"items": v}
                break
    return data

# =========================
# Generation wrappers
# =========================
def run_judge(prompt: str, max_new: int = 140) -> str:
    if not judge_pipe: raise HTTPException(503, "Judge model loading")
    with judge_lock:
        out = judge_pipe(
            prompt,
            max_new_tokens=max_new,
            do_sample=False,           # deterministic
            return_full_text=False
        )[0]["generated_text"]
    return out

def run_sugg(prompt: str, max_new: int = 240, sample: bool = False) -> str:
    if not sugg_pipe: raise HTTPException(503, "Suggestion model loading")
    with sugg_lock:
        out = sugg_pipe(
            prompt,
            max_new_tokens=max_new,
            do_sample=bool(sample),    # default False for obedience/speed
            temperature=0.7 if sample else None,
            top_p=0.9 if sample else None,
            repetition_penalty=1.05,
            return_full_text=False
        )[0]["generated_text"]
    return out

# =========================
# Prompts (escaped braces)
# =========================
JUDGE_PROMPT = """You are a strict grader. JSON ONLY.

<TaskType>{task}</TaskType>
<Reference>{reference}</Reference>
<StudentAnswer>{answer}</StudentAnswer>

**Reasoning Process:**
1.  **Extract Key Information from Reference:** [...]
2.  **Extract Key Information from Student Answer:** [...]
3.  **Compare and Contrast:** [...]
4.  **Final Verdict:** [...]

Now, based on the above, provide a final JSON output.
{{ "verdict":"correct|incorrect|partial", "score":0..1, "reasons":"...", "tags":["..."], "confidence":0..1, "detected_ops":["..."] }}

Output JSON:
"""

JUDGE_REASON_PROMPT = """JSON ONLY. Fill fields; no prose.
Input:
- task: {task}
- verdict: {verdict}      # already decided
- question: {question}
- user_answer: {answer}
- reference: {reference}

Return:
{{"reasons":"<=25 words, specific","tags":["short_labels"],"detected_ops":["ops"]}}
END
JSON:
"""

SUGG_TAGS_TO_FILL_PROMPT = """You are a friendly, encouraging tutor generating a list of practice problems. JSON Only.
Your goal is to provide one problem for each item in the <TagsToFill> list.

<LastQuestion>
{last_question}
</LastQuestion>

<LastQuestionTask>
{last_question_task}
</LastQuestionTask>
<TagsToFill>
{tags_to_fill}
</TagsToFill>

Rules:
- Generate one item per object above, in the SAME ORDER.
- Each item: "task_type","prompt","tag","tip".
- Copy "task_type" and "tag" exactly; only write "prompt" and "tip".
- "prompt": short single problem; avoid using double quotes (").
- "tip": one hint (<= 12 words); avoid using double quotes (").
- Output ONLY a single JSON object: {{"items":[{{"task_type":"...","prompt":"...","tag":"...","tip":"..."}}]}}
- Ensure JSON is complete and closed.
- After the JSON, write the exact text: END
- No other text before or after.

JSON:
"""

# Minimal rubrics (kept short to be fast)
RUBRICS = {
    "algebra_equation": "Check arithmetic, algebraic validity, final equivalence, notation.",
    "calculus_derivative": "Correct rule (chain/product/quotient), valid algebra, equivalent final form, notation.",
    "coding": "Meets spec, handles edges, reasonable complexity, no runtime errors, readable.",
    "language_proofread": "Grammar, punctuation, vocabulary, clarity/fluency.",
}

# =========================
# Fast verdict helpers
# =========================
def safe_eval_compute(expression: str) -> Optional[float]:
    try:
        result = sympify(expression, evaluate=True)
        return float(result)
    except Exception as e:
        return None

def fast_verdict(question: str, answer: str, task: str) -> Optional[bool]:
    """
    Returns True/False for a quick verdict, or None if the LLM is needed.
    """
    ans = (answer or "").strip()
    if not ans:
        return None

    # Check for 'Compute:' questions first, as this is the most reliable fast verdict.
    if task == "algebra_equation":
        # Safely extract the expression from the question
        expression = question.split(":", 1)[1].strip()
        logger.info(f"Fast verdict: Compute expression '{expression}'")
        # Calculate the numerical values for the reference (from the question) and the user's answer
        ref_val = safe_eval_compute(expression)
        ans_val = safe_eval_compute(ans)
        
        # If both values are valid numbers, compare them
        if ref_val is not None and ans_val is not None:
            return math.isclose(ref_val, ans_val, rel_tol=1e-9)
        # If either is invalid, it's not a fast verdict case
        return None

    # Fallback to other checks if the above doesn't apply
    return None

import math


# =========================
# Schemas
# =========================
class JudgeReq(BaseModel):
    user_id: str
    task: str                  # e.g. "algebra_equation", "calculus_derivative", "coding", "language_proofread"
    question: str
    answer: str

class JudgeResp(BaseModel):
    verdict: str
    score: float
    reasons: str
    tags: List[str]
    confidence: float
    detected_ops: List[str]

class NextReq(BaseModel):
    user_id: str
    n: int = 5
    variety: bool = False

class NextResp(BaseModel):
    items: List[Dict[str, Any]]

class StatsResp(BaseModel):
    user_id: str
    stats: List[Dict[str, Any]]

# =========================
# Endpoints
# =========================
@app.post("/judge", response_model=JudgeResp)
def judge(req: JudgeReq):
    if not judge_pipe:
        raise HTTPException(503, "Model loading")
    logger.info(f"Judge request: {req}")
    LAST_QUESTION[req.user_id] = req.question
    LAST_QUESTION_TASK[req.user_id] = req.task
    
    reference = ""
    if req.task == "algebra_equation":
        reference = safe_eval_compute(req.question)
    
    # Now, call fast_verdict with the calculated reference
    vfast = fast_verdict(req.question, req.answer, req.task)
    if vfast is None:
        # Let the model judge full verdict
        rubric = RUBRICS.get(req.task, "Correctness and clarity.")
        prompt = JUDGE_PROMPT.format(
            task=req.task,
            rubric=rubric,
            question=req.question[:200],
            answer=req.answer[:160],
            reference=reference[:160],
        )
        js_text = run_judge(prompt, max_new=140)
        js = _parse_json_lenient(js_text, expect="object")

        verdict = (js.get("verdict") or "partial").strip()
        score = float(min(1.0, max(0.0, js.get("score") or 0.0)))
        reasons = (js.get("reasons") or "").strip()
        if not reasons:
            reasons = "Model omitted reason."
        tags = [str(t) for t in js.get("tags", [])][:6] or ["overall"]
        confidence = float(min(1.0, max(0.0, js.get("confidence") or 0.5)))
        ops = [str(t) for t in js.get("detected_ops", [])][:8]
        is_correct = verdict == "correct"
    else:
        logger.info("Fast verdict successful.")
        verdict = "correct" if vfast else "incorrect"
        score = 1.0 if vfast else 0.0
        reasons = "Looks good." if vfast else "Answer differs from the reference."
        tags = ["overall"] if vfast else ["mistake"]
        confidence = 1.0
        ops = []
        is_correct = vfast

    # Update weaknesses
    update_skill(req.user_id, tags, is_correct)

    return JudgeResp(
        verdict=verdict,
        score=score,
        reasons=reasons,
        tags=tags,
        confidence=confidence,
        detected_ops=ops,
    )

@app.post("/next", response_model=NextResp)
def next_items(req: NextReq):
    user_id = req.user_id
    plan = plan_from_weakness(user_id, req.n)
    tags_to_fill = expand_tags_from_plan(plan)
    
    # Get the last question for context
    last_q = LAST_QUESTION.get(user_id, "N/A")
    last_q_task = LAST_QUESTION_TASK.get(user_id, "N/A")

    # Pass the last question and task to the LLM prompt
    prompt = SUGG_TAGS_TO_FILL_PROMPT.format(
        tags_to_fill=json.dumps(tags_to_fill, ensure_ascii=False),
        last_question=last_q,
        last_question_task=last_q_task
    )
    # Dynamic token budget; deterministic for obedience
    budget = min(512, max(140, 50 * req.n + 40))
    js_text = run_sugg(prompt, max_new=budget, sample=req.variety and False)  # keep False; turn True if you want variety

    try:
        js = _parse_json_lenient(js_text, expect="array")
        items = js.get("items", [])
        if not isinstance(items, list):
            raise ValueError("items not a list")

        # Enforce: tag + task_type must match the plan
        plan_map = {(row["tag"], row["task_type"]) for row in plan}
        filtered = []
        seen = set()
        for it in items:
            tag = (it.get("tag") or "").strip()
            tt  = (it.get("task_type") or "").strip()
            pr  = (it.get("prompt") or "").strip()
            tip = (it.get("tip") or "").strip()
            if not tag or not tt or not pr: 
                continue
            if (tag, tt) not in plan_map:
                continue
            key = (tt, pr.lower())
            if key in seen:
                continue
            seen.add(key)
            filtered.append({"task_type": tt, "prompt": pr, "tag": tag, "tip": tip[:80]})

        # Avoid echoing last question
        original_q = LAST_QUESTION.get(user_id, "")
        filtered = dedupe_and_avoid_original(filtered, original_q)

        # Top up with fallbacks to hit exactly n
        if len(filtered) < req.n:
            need = req.n - len(filtered)
            filtered += _fallback_items_from_tags([row["tag"] for row in plan], need)

        return NextResp(items=filtered[:req.n])
    except Exception as e:
        print("Suggestion parse failed:", e, "| got:", js_text[:160].replace("\n"," "))
        return NextResp(items=_fallback_items_from_tags([row["tag"] for row in plan], req.n))

@app.get("/stats", response_model=StatsResp)
def get_stats(user_id: str):
    snap = USER_SKILLS.get(user_id, {})
    rows = []
    for tag, s in snap.items():
        a, b, n = s["a"], s["b"], s["n"]
        acc = a / (a + b) if (a + b) else 0.0
        rows.append({
            "tag": tag,
            "correct": max(0, a - 1),   # show counts without Beta(1,1) prior
            "wrong": max(0, b - 1),
            "n": n,
            "accuracy": round(acc, 3)
        })
    rows.sort(key=lambda r: (r["accuracy"], r["n"]))
    return StatsResp(user_id=user_id, stats=rows)

# =========================
# UI helpers
# =========================
def dedupe_and_avoid_original(items: List[Dict[str, Any]], original_q: str) -> List[Dict[str, Any]]:
    oq = " ".join((original_q or "").split()).lower()
    seen = set()
    out = []
    for it in items:
        pr = (it.get("prompt") or "").strip()
        key = (it.get("task_type"), " ".join(pr.split()).lower())
        if not pr or key in seen or key[1] == oq:
            continue
        seen.add(key)
        out.append(it)
    return out

def _fallback_items_from_tags(tags: List[str], n: int) -> List[Dict[str, str]]:
    items = []
    for t in tags[:n]:
        if "mul" in t:
            items.append({"task_type":"algebra_equation","prompt":"23*14=","tag":t,"tip":"Multiply tens then ones."})
        elif "add" in t:
            items.append({"task_type":"algebra_equation","prompt":"47+38=","tag":t,"tip":"Align by place value."})
        elif "sub" in t:
            items.append({"task_type":"algebra_equation","prompt":"63-27=","tag":t,"tip":"Borrow carefully."})
        elif "div" in t:
            items.append({"task_type":"algebra_equation","prompt":"96÷8=","tag":t,"tip":"Use times tables."})
        elif "chain_rule" in t:
            items.append({"task_type":"calculus_derivative","prompt":"Differentiate: y=(3x+1)^5","tag":t,"tip":"Outer × inner'."})
        elif "product_rule" in t:
            items.append({"task_type":"calculus_derivative","prompt":"Differentiate: y=x^2·sin x","tag":t,"tip":"u'v + uv'."})
        elif "coding" in t or "off_by_one" in t:
            items.append({"task_type":"coding","prompt":"Write a fn that returns True if a string is a palindrome.","tag":t,"tip":"Compare ends; ignore case."})
        else:
            items.append({"task_type":"language_proofread","prompt":"Fix: She don’t have any time.","tag":t,"tip":"Subject–verb agreement."})
    return items

# =========================
# Built-in UI
# =========================
@app.get("/", response_class=HTMLResponse)
def home():
    return HTMLResponse(content="""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Tutor (Judge + Suggestions)</title>
  <style>
    body{font-family:system-ui,Arial,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem}
    textarea,input,select,button{font:inherit}
    textarea{width:100%}
    pre{white-space:pre-wrap;background:#f6f6f6;padding:0.75rem;border-radius:8px}
    table{border-collapse:collapse;width:100%}
    th,td{border:1px solid #ddd;padding:.5rem;text-align:left}
    th{background:#fafafa}
    .row{display:flex;gap:1rem;align-items:center;flex-wrap:wrap}
  </style>
</head>
<body>
  <h1>Custom Agentic Tutor</h1>

  <div class="row">
    <label>User ID: <input type="text" id="user_id" value="u1"></label>
    <button id="btnStats">Show Weakness Stats</button>
  </div>
  <br/>

  <form id="judgeForm">
    <label>Task:
      <select id="task">
        <option value="algebra_equation">Algebra Equation</option>
        <option value="calculus_derivative">Calculus: Derivative</option>
        <option value="coding">Coding</option>
        <option value="language_proofread">Language: Proofread</option>
      </select>
    </label><br/><br/>

    <label>Question (shown to the user):<br/>
      <textarea id="question" rows="3">Compute: 12*7</textarea>
    </label><br/><br/>

    <label>Your Answer:<br/>
      <textarea id="answer" rows="2">90</textarea>
    </label><br/><br/>

    <button type="submit">Submit to Judge</button>
  </form>

  <h2>Judgement</h2>
  <pre id="judge_out">—</pre>

  <h2>Next Targeted Problems</h2>
  <div class="row" style="margin:.5rem 0">
    <button id="getNext">Get Next Set</button>
    <label><input type="checkbox" id="variety"> add variety (slower/less reliable)</label>
  </div>
  <ol id="next_list"></ol>

  <h2>Weakness Statistics</h2>
  <div id="stats_wrap">
    <table id="stats_table" style="display:none">
      <thead>
        <tr><th>Tag</th><th>Correct</th><th>Wrong</th><th>Attempts</th><th>Accuracy</th></tr>
      </thead>
      <tbody></tbody>
    </table>
    <div id="stats_empty" style="color:#666">No stats yet. Submit an answer to generate data.</div>
  </div>

<script>
const judgeOut = document.getElementById('judge_out');
const nextList = document.getElementById('next_list');
const statsTable = document.getElementById('stats_table');
const statsBody  = statsTable.querySelector('tbody');
const statsEmpty = document.getElementById('stats_empty');

async function callJSON(path, payload, method='POST') {
  const res = await fetch(path, {
    method,
    headers: {'Content-Type':'application/json'},
    body: method==='POST' ? JSON.stringify(payload) : undefined
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function renderNext(items){
  nextList.innerHTML = '';
  for (const it of items){
    const li = document.createElement('li');
    li.innerHTML = `<b>${it.task_type}</b>: ${it.prompt}<br><i>tag:</i> ${it.tag} — <i>tip:</i> ${it.tip}`;
    li.style.cursor = 'pointer';
    li.title = 'Click to use this as the next question';
    li.onclick = () => {
      document.getElementById('task').value = it.task_type;
      document.getElementById('question').value = it.prompt;
      document.getElementById('answer').value = '';
      window.scrollTo({top:0, behavior:'smooth'});
    };
    nextList.appendChild(li);
  }
}

async function fetchStats() {
  const uid = document.getElementById('user_id').value;
  const res = await fetch(`/stats?user_id=${encodeURIComponent(uid)}`);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function renderStats(data){
  const rows = data.stats || [];
  statsBody.innerHTML = '';
  if (!rows.length){
    statsTable.style.display = 'none';
    statsEmpty.style.display = 'block';
    return;
  }
  statsEmpty.style.display = 'none';
  statsTable.style.display = 'table';
  for (const r of rows){
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${r.tag}</td><td>${r.correct}</td><td>${r.wrong}</td><td>${r.n}</td><td>${r.accuracy}</td>`;
    statsBody.appendChild(tr);
  }
}

document.getElementById('judgeForm').addEventListener('submit', async (e)=>{
  e.preventDefault();
  judgeOut.textContent = 'Grading…';
  nextList.innerHTML = '';

  const payload = {
    user_id: document.getElementById('user_id').value,
    task: document.getElementById('task').value,
    question: document.getElementById('question').value,
    answer: document.getElementById('answer').value
  };

  try{
    const j = await callJSON('/judge', payload, 'POST');
    judgeOut.textContent =
`Verdict: ${j.verdict}
Score: ${j.score}
Tags: ${j.tags.join(', ')}
Reasons: ${j.reasons}
Confidence: ${j.confidence}
Ops: ${j.detected_ops.join(', ')}`;

    // refresh stats
    try { renderStats(await fetchStats()); } catch {}

    const nxt = await callJSON('/next', {
      user_id: payload.user_id,
      n: 5,
      variety: false
    }, 'POST');
    renderNext(nxt.items);
  }catch(err){
    judgeOut.textContent = 'Error: ' + err;
  }
});

document.getElementById('getNext').addEventListener('click', async ()=>{
  nextList.innerHTML = '<li>Loading…</li>';
  try{
    const uid = document.getElementById('user_id').value;
    const variety = document.getElementById('variety').checked;
    const nxt = await callJSON('/next', { user_id: uid, n: 5, variety }, 'POST');
    renderNext(nxt.items);
  }catch(err){
    nextList.innerHTML = `<li>Error: ${err}</li>`;
  }
});

document.getElementById('btnStats').addEventListener('click', async ()=>{
  statsEmpty.textContent = 'Loading…';
  statsEmpty.style.display = 'block';
  statsTable.style.display = 'none';
  try {
    const data = await fetchStats();
    renderStats(data);
  } catch (err) {
    statsEmpty.textContent = 'Error loading stats: ' + err;
  }
});
</script>
</body>
</html>
    """)

# =========================
# Run (dev)
# =========================
# uvicorn app:app --reload --port 8000
