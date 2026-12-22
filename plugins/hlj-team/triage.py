#!/usr/bin/env python3
"""Three cheap models localize the same evidence in parallel; a judge arbitrates.

The Worker keeps its own analysis. This module only adds an independent
localization signal: models from different vendors read the same masked
evidence and name the code they think is at fault. Where they agree the
signal is strong; where they disagree a judge model picks the most credible
candidate, and it may answer "not enough evidence" instead of guessing.

Nothing here publishes anything. Credentials stay in memory: they are never
written to a file, a log line or a returned record.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable
from urllib import error as urlerror
from urllib import request as urlrequest


# One model per vendor on purpose: three models that learned from the same
# data miss the same things, and a union of their answers gains nothing.
# "provider" is an opaque alias: the caller decides which endpoint and
# credential it stands for, so this module never holds an address or a key.
DEFAULT_WORKERS: tuple[dict[str, Any], ...] = (
    {"model": "deepseek-v4.1-flash-1017", "provider": "dashscope", "params": {"enable_thinking": True, "reasoning_effort": "low"}},
    {"model": "qwen3.8-flash", "provider": "dashscope", "params": {"enable_thinking": True}},
    {"model": "glm-5.3-flash", "provider": "zhipu", "params": {"enable_thinking": True, "reasoning_effort": "low"}},
)
DEFAULT_JUDGE = {"model": "glm-5.4", "provider": "zhipu", "params": {"enable_thinking": True, "reasoning_effort": "high"}}

MAX_CANDIDATES = 3
EVIDENCE_CHARS = 12000
# A thinking model spends this budget on reasoning before it writes a word of the
# answer. At 900 a thinking worker returned no text at all, which reads as
# "this model named nowhere" instead of "this model ran out of room".
ANSWER_TOKENS = 3000

_SECRET = re.compile(r"\b(?:sk|rk)-[A-Za-z0-9._-]{16,}\b")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class TriageError(Exception):
    """One model could not answer. The reason is a code, never a provider body."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def _mask(value: str) -> str:
    return _SECRET.sub("<api-key>", str(value or ""))


def _endpoint(base_url: str) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise TriageError("TRIAGE_NOT_CONFIGURED", "没有配置定位模型的接口地址。")
    if not re.match(r"^https?://", base):
        raise TriageError("TRIAGE_BAD_BASE_URL", "接口地址必须以 https:// 开头。")
    host = base.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0].lower()
    if base.startswith("http://") and host not in _LOCAL_HOSTS:
        raise TriageError("TRIAGE_INSECURE_BASE_URL", "接口地址必须使用 https，除非是本机地址。")
    return base + "/chat/completions"


# What a provider actually means when it refuses a call. Only the resulting code
# is ever kept: the provider's own words never reach a record.
_ACTIVATION_MARKERS = ("not activated", "未开通")
_QUOTA_MARKERS = (
    "insufficient balance", "insufficient_balance", "insufficient quota", "quota",
    "余额不足", "账户余额", "额度不足", "额度已用完", "欠费", "unpaid", "billing",
)
_AUTH_MARKERS = ("invalid api key", "身份验证失败", "authorized_error", "access denied", "unauthorized", "invalid token")
# A bare number would match any order number echoed back in an error body.
_RATE_MARKERS = ("rate limit", "too many requests", '"1302"', ":1302", ": 1302")
_MISSING_MARKERS = ("does not exist", "model_not_found", "not found")
_BODY_CHARS = 2000


def _body_text(body: str) -> str:
    """The part of an error body that may be read for meaning.

    A gateway's own HTML error page is not a diagnosis: its footer may carry the
    word "billing", and a proxy page says nothing about the model at all.
    """
    text = str(body or "")[:_BODY_CHARS].lower()
    if "<html" in text or text.lstrip().startswith("<!doctype"):
        return ""
    return text


def classify(status: int, body: str) -> str:
    """Why a call was refused, as one code that means the same across providers.

    "This model has no money left" is the case that matters most: it looks like a
    402 on one platform, a 429 on another and a 400 on a third. Only the code
    comes back; the provider's own words never leave this function.
    """
    text = _body_text(body)
    if any(marker in text for marker in _ACTIVATION_MARKERS):
        return "MODEL_NOT_ACTIVATED"
    if status == 402 or any(marker in text for marker in _QUOTA_MARKERS):
        return "MODEL_NO_QUOTA"
    if status in (401, 403) or any(marker in text for marker in _AUTH_MARKERS):
        return "MODEL_AUTH_FAILED"
    if status == 429 or any(marker in text for marker in _RATE_MARKERS):
        return "MODEL_RATE_LIMITED"
    if status == 404 or any(marker in text for marker in _MISSING_MARKERS):
        return "MODEL_NOT_FOUND"
    if status >= 500:
        return "MODEL_UPSTREAM_ERROR"
    return f"HTTP_{status}"


def _streamed(response: Any, on_delta: Callable[[str, str], None]) -> dict[str, Any]:
    """A streamed answer, put back together as the one message the gateway would have sent whole.

    Each piece is handed to `on_delta` as it arrives: "think" for the model's
    reasoning, "say" for its answer. The reasoning is passed on and then left
    out of the message: it is not part of the conversation.
    """
    content: list[str] = []
    calls: dict[int, dict[str, Any]] = {}
    for raw in response:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        line = line.strip()
        if not line.startswith("data:"):
            continue
        body = line[5:].strip()
        if body == "[DONE]":
            break
        try:
            event = json.loads(body)
        except json.JSONDecodeError:
            continue
        choices = event.get("choices") if isinstance(event, dict) else None
        delta = choices[0].get("delta") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        if not isinstance(delta, dict):
            continue
        for kind, field in (("think", "reasoning_content"), ("say", "content")):
            text = delta.get(field)
            if isinstance(text, str) and text:
                if kind == "say":
                    content.append(text)
                on_delta(kind, text)
        for call in delta.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            index = call.get("index")
            slot = calls.setdefault(index if isinstance(index, int) else len(calls),
                                    {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
            if call.get("id"):
                slot["id"] = str(call["id"])
            function = call.get("function")
            if isinstance(function, dict):
                for part in ("name", "arguments"):
                    if function.get(part):
                        slot["function"][part] += str(function[part])
    return {"choices": [{"message": {"role": "assistant", "content": "".join(content),
                                     "tool_calls": [calls[i] for i in sorted(calls)]}}]}


def _post(url: str, api_key: str, payload: dict[str, Any], timeout: int,
          on_delta: Callable[[str, str], None] | None = None) -> dict[str, Any]:
    request = urlrequest.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "hlj-team-triage/1",
        },
    )
    try:
        with urlrequest.urlopen(request, timeout=max(10, int(timeout))) as response:
            if on_delta is not None and "text/event-stream" in str(response.headers.get("content-type") or ""):
                return _streamed(response, on_delta)
            body = response.read().decode("utf-8", "replace")
    except urlerror.HTTPError as exc:
        try:
            detail = exc.read(_BODY_CHARS).decode("utf-8", "replace")
        except Exception:
            detail = ""
        raise TriageError(classify(exc.code, detail)) from None
    except urlerror.URLError as exc:
        reason = _mask(str(getattr(exc, "reason", "") or ""))[:80]
        raise TriageError("TRIAGE_NETWORK", reason) from None
    except TimeoutError:
        raise TriageError("TRIAGE_TIMEOUT") from None
    except OSError as exc:
        raise TriageError("TRIAGE_NETWORK", _mask(str(exc))[:80]) from None
    try:
        value = json.loads(body)
    except json.JSONDecodeError:
        raise TriageError("TRIAGE_BAD_RESPONSE", "接口返回的不是 JSON。") from None
    if not isinstance(value, dict):
        raise TriageError("TRIAGE_BAD_RESPONSE", "接口返回的不是 JSON 对象。")
    return value


def chat(base_url: str, api_key: str, model: str, messages: list[dict[str, str]],
         params: dict[str, Any] | None = None, timeout: int = 120) -> str:
    """One chat completion, returning the assistant text.

    Thinking parameters differ per gateway. A gateway that rejects them
    answers 400, so the call is retried once without them rather than losing
    the model for the whole task.
    """
    if not api_key:
        raise TriageError("TRIAGE_NO_CREDENTIAL", "没有找到定位模型的密钥。")
    url = _endpoint(base_url)
    payload: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": ANSWER_TOKENS}
    if params:
        payload.update(params)
    try:
        value = _post(url, api_key, payload, timeout)
    except TriageError as exc:
        if not params or exc.code != "HTTP_400":
            raise
        value = _post(url, api_key, {"model": model, "messages": messages, "max_tokens": ANSWER_TOKENS}, timeout)
    choices = value.get("choices")
    message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    text = str(content or "").strip()
    if not text:
        raise TriageError("TRIAGE_EMPTY_RESPONSE", "模型没有返回正文。")
    return text


def _json_object(text: str) -> dict[str, Any] | None:
    """The first JSON object in an answer, which may be wrapped in prose."""
    stripped = str(text or "").strip()
    start = stripped.find("{")
    if start < 0:
        return None
    try:
        value, _end = json.JSONDecoder().raw_decode(stripped, start)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def parse_candidates(text: str) -> list[dict[str, Any]]:
    """The locations a model named, in the agreed shape."""
    value = _json_object(text)
    raw = value.get("candidates") if isinstance(value, dict) else None
    if not isinstance(raw, list):
        return []
    candidates: list[dict[str, Any]] = []
    for item in raw[:MAX_CANDIDATES]:
        if not isinstance(item, dict):
            continue
        file = str(item.get("file") or "").strip()[:300]
        symbol = str(item.get("symbol") or "").strip()[:200]
        if not file and not symbol:
            continue
        confidence = item.get("confidence")
        candidates.append({
            "file": file,
            "symbol": symbol,
            "lines": str(item.get("lines") or "").strip()[:60],
            "confidence": round(float(confidence), 3) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None,
            "reason": str(item.get("reason") or "").strip()[:300],
        })
    return candidates


def parse_verdict(text: str, labels: list[str]) -> dict[str, Any] | None:
    value = _json_object(text)
    if not isinstance(value, dict):
        return None
    decision = str(value.get("decision") or "").strip().upper()
    confidence = value.get("confidence")
    return {
        "decision": decision if decision in {*labels, "NONE"} else None,
        "confidence": round(float(confidence), 3) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None,
        "insufficient": bool(value.get("insufficient")),
        "reason": str(value.get("reason") or "").strip()[:400],
    }


def _symbol_key(symbol: str) -> str:
    """The method a symbol names, however it was written.

    "PayCallback.onCallback", "onCallback" and "onCallback()" are one place.
    Treating them as three turns a real agreement into a fake disagreement, and
    a fake disagreement costs a judge call that may not be needed at all.
    """
    text = str(symbol or "").strip().lower()
    for separator in ("::", "#", "."):
        text = text.rsplit(separator, 1)[-1]
    return text.strip().rstrip("()").strip()


def _key(file: str, symbol: str) -> tuple[str, str]:
    return (file.strip().lstrip("./").lower(), _symbol_key(symbol))


def cluster(by_model: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """The same location named by several models becomes one candidate."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for model, candidates in by_model.items():
        for candidate in candidates:
            key = _key(candidate["file"], candidate["symbol"])
            group = groups.setdefault(key, {
                "file": candidate["file"], "symbol": candidate["symbol"], "lines": candidate["lines"],
                "models": [], "reasons": [],
            })
            if len(str(candidate["symbol"])) > len(str(group["symbol"])):
                # Same place, two spellings: show the most specific one.
                group["symbol"] = candidate["symbol"]
            if model not in group["models"]:
                group["models"].append(model)
            reason = candidate["reason"]
            if reason and reason not in group["reasons"]:
                group["reasons"].append(reason)
    clusters = list(groups.values())
    for group in clusters:
        group["count"] = len(group["models"])
    clusters.sort(key=lambda item: (-item["count"], item["file"], item["symbol"]))
    return clusters


def verify(clusters: list[dict[str, Any]], repository_root: Path | None,
           identifier_check: Callable[[str], list[str]] | None) -> list[dict[str, Any]]:
    """Check what can be checked without running anything.

    The Worker is read-only, so a candidate cannot be proven by executing a
    reproduction. What can be checked is whether the file it names exists in
    the code snapshot and whether the identifiers it cites appear in the
    evidence at all.
    """
    for group in clusters:
        notes: list[str] = []
        file = group["file"]
        if repository_root is not None and file:
            # A candidate may only name a path inside the snapshot: an absolute
            # path, or one that climbs out of it, is not a location at all.
            relative = Path(file)
            inside = not relative.is_absolute() and ".." not in relative.parts
            try:
                found = inside and (repository_root / relative).is_file()
            except OSError:
                found = False
            group["file_found"] = found
            if not found:
                notes.append("FILE_NOT_FOUND")
        if identifier_check is not None:
            missing = identifier_check(" ".join(group["reasons"]))
            group["unsupported_identifiers"] = missing[:3]
            if missing:
                notes.append("UNSUPPORTED_IDENTIFIER")
        group["verified"] = not notes
        group["notes"] = notes
    return clusters


def _worker_prompt(evidence: str, question: str) -> str:
    return (
        "你是排障定位员。只依据下面的材料，指出最可能出错的代码位置。不要写补丁，不要调用工具，不要反问。\n"
        "只输出一个 JSON 对象，不要输出其它文字：\n"
        '{"candidates": [{"file": "代码快照里的相对路径", "symbol": "函数或类名", "lines": "起-止", '
        '"confidence": 0 到 1 的数字, "reason": "一句话依据，引用材料里的原文"}]}\n'
        f"最多 {MAX_CANDIDATES} 条，按可能性从高到低；材料不足以定位时返回空数组。\n\n"
        f"## 问题\n{question}\n\n## 材料（已脱敏）\n{evidence}"
    )


def _judge_prompt(evidence: str, question: str, labelled: list[dict[str, Any]]) -> str:
    listing = "\n".join(
        f"- {item['label']}：{item['file'] or '（未给路径）'} {item['symbol']} {item['lines']}".rstrip()
        + f"；{len(item['models'])} 个模型指向这里；依据：{' / '.join(item['reasons'])[:300]}"
        + (f"；校验：{'通过' if item.get('verified') else '未通过（' + ','.join(item.get('notes') or []) + '）'}")
        for item in labelled
    )
    return (
        "你是排障定位的裁定员。下面几个候选位置来自不同的模型，你不知道哪个模型给了哪个候选。"
        "只依据材料判断哪一个最可信；材料不足以判断时必须承认，不要猜。\n"
        "只输出一个 JSON 对象：\n"
        '{"decision": "候选的字母，或 none", "confidence": 0 到 1 的数字, '
        '"insufficient": true 或 false, "reason": "一两句话，说明凭什么选它或为什么判不了"}\n\n'
        f"## 问题\n{question}\n\n## 候选\n{listing}\n\n## 材料（已脱敏）\n{evidence}"
    )


def _question(task: dict[str, Any]) -> str:
    request = task.get("request") or {}
    parts = [str(request.get("question") or "").strip(), f"服务：{request.get('service') or ''}", f"环境：{request.get('environment') or ''}"]
    return "；".join(part for part in parts if part)[:600]


def run(
    task: dict[str, Any],
    evidence: str,
    base_url: str,
    api_key: str,
    repository_root: Path | None = None,
    identifier_check: Callable[[str], list[str]] | None = None,
    workers: tuple[dict[str, Any], ...] | list[dict[str, Any]] = DEFAULT_WORKERS,
    judge: dict[str, Any] | None = None,
    timeout: int = 120,
    resolve: Callable[[dict[str, Any]], tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Localize with every worker, cluster, verify, and judge only when needed.

    Models do not have to share one gateway: resolve maps a spec to its own
    (base url, api key), and without it every model uses the shared pair.

    The record is safe to store: it holds model names, locations and reasons,
    never a credential or a raw provider body.
    """
    record: dict[str, Any] = {"status": "failed", "workers": [], "clusters": [], "top": None, "judge": {"status": "not_run"}}
    text = str(evidence or "")
    if len(text) > EVIDENCE_CHARS:
        text = text[:EVIDENCE_CHARS] + "\n…(材料过长已截断)"
    question = _question(task)
    prompt = _worker_prompt(text, question)

    def endpoint(spec: dict[str, Any]) -> tuple[str, str]:
        return resolve(spec) if resolve is not None else (base_url, api_key)

    def ask(spec: dict[str, Any]) -> dict[str, Any]:
        entry: dict[str, Any] = {"model": str(spec.get("model") or ""), "status": "error", "candidates": []}
        try:
            spec_url, spec_key = endpoint(spec)
            answer = chat(spec_url, spec_key, entry["model"], [{"role": "user", "content": prompt}], spec.get("params"), timeout)
        except TriageError as exc:
            entry["error_code"] = exc.code
            return entry
        entry["candidates"] = parse_candidates(answer)
        entry["status"] = "ok"
        return entry

    specs = [spec for spec in workers if str(spec.get("model") or "").strip()]
    if not specs:
        record["status"] = "disabled"
        return record
    with ThreadPoolExecutor(max_workers=len(specs)) as pool:
        entries = list(pool.map(ask, specs))
    record["workers"] = entries

    answered = {entry["model"]: entry["candidates"] for entry in entries if entry["status"] == "ok" and entry["candidates"]}
    record["answered"] = len(answered)
    if len(answered) < 2:
        # One model's opinion is not an independent signal, and a judge cannot
        # turn it into one.
        record["status"] = "insufficient"
        return record

    clusters = verify(cluster(answered), repository_root, identifier_check)
    record["clusters"] = clusters
    top = clusters[0]
    # Every model, or a clear majority of them, naming the same place is enough
    # once that place survives the deterministic checks. The judge is for a
    # genuine disagreement, or for a candidate the checks could not confirm.
    if top.get("verified") and top["count"] * 2 > len(answered):
        record["status"] = "agreed" if top["count"] == len(answered) else "majority"
        record["top"] = top
        return record

    judge_spec = judge or DEFAULT_JUDGE
    labelled = [dict(item, label=chr(ord("A") + index)) for index, item in enumerate(clusters[:6])]
    record["judge"] = {"status": "error", "model": str(judge_spec.get("model") or "")}
    try:
        judge_url, judge_key = endpoint(judge_spec)
        answer = chat(
            judge_url, judge_key, record["judge"]["model"],
            [{"role": "user", "content": _judge_prompt(text, question, labelled)}],
            judge_spec.get("params"), timeout,
        )
    except TriageError as exc:
        record["judge"]["error_code"] = exc.code
        record["status"] = "conflict"
        return record
    verdict = parse_verdict(answer, [item["label"] for item in labelled])
    if verdict is None or verdict["decision"] is None:
        record["judge"]["error_code"] = "TRIAGE_BAD_VERDICT"
        record["status"] = "conflict"
        return record
    record["judge"].update({"status": "ok", **verdict})
    chosen = next((item for item in labelled if item["label"] == verdict["decision"]), None)
    if verdict["insufficient"] or chosen is None:
        record["status"] = "insufficient"
        return record
    record["status"] = "judged"
    record["top"] = chosen
    return record
