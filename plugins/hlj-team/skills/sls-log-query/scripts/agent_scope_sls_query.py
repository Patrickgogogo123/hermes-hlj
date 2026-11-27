#!/usr/bin/env python3
"""Query SLS logs through the shared AgentScope backend service."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import sls_query
import agent_scope_sls_key


DEFAULT_BASE_URL = "https://dev-api.hunliji.com/hms/agentScope"
API_KEY_ENV = agent_scope_sls_key.API_KEY_ENV
API_KEY_HEADER = "X-AgentScope-Sls-Key"
ALLOWED_URLS = {
    f"{DEFAULT_BASE_URL}/appApi/sls/logs/query",
    f"{DEFAULT_BASE_URL}/appApi/sls/logs/query-plan",
    f"{DEFAULT_BASE_URL}/appApi/sls/logs/logstore-cache/refresh",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Query SLS logs through AgentScope by environment/service and traceId/keyword.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help=f"AgentScope base URL，默认 {DEFAULT_BASE_URL}")
    parser.add_argument("--environment", required=True, choices=["test", "pre", "prod"])
    parser.add_argument("--service", required=True, help="服务名、中文名、公共库或网关")
    parser.add_argument("--trace-id")
    parser.add_argument("--keyword")
    parser.add_argument("--from", dest="from_time")
    parser.add_argument("--to", dest="to_time")
    parser.add_argument("--minutes", type=int)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--plan", action="store_true", help="只调用 query-plan，验证环境/服务路由和 SLS 查询表达式")
    parser.add_argument("--timeout", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true", help="只输出将要调用的 AgentScope 请求，不发 HTTP")
    return parser


def clean_base_url(value: str) -> str:
    text = value.strip()
    if not text:
        sls_query.fail("base-url 不能为空", 3)
    if text.rstrip("/") != DEFAULT_BASE_URL:
        sls_query.fail("base-url 只允许 AgentScope 内网地址", 3)
    return DEFAULT_BASE_URL


def validate_request_url(url: str) -> None:
    if url not in ALLOWED_URLS:
        sls_query.fail("AgentScope 请求地址不在允许范围内", 3)


def read_api_key() -> str:
    try:
        return agent_scope_sls_key.read_key()
    except ValueError as exc:
        sls_query.fail(str(exc), 3)
    raise AssertionError("unreachable")


def build_body(args: argparse.Namespace) -> dict[str, Any]:
    if not args.trace_id and not args.keyword:
        sls_query.fail("必须提供 traceId 或 keyword，避免 agent 无条件扫日志", 3)
    limit = int(args.limit)
    if limit <= 0 or limit > sls_query.MAX_LIMIT:
        sls_query.fail(f"SLS 日志查询 limit 必须在 1 到 {sls_query.MAX_LIMIT} 之间", 3)
    body: dict[str, Any] = {
        "environment": args.environment,
        "service": args.service,
    }
    if args.trace_id:
        body["traceId"] = args.trace_id
    if args.keyword:
        body["keyword"] = args.keyword
    if args.from_time or args.to_time:
        if not args.from_time or not args.to_time:
            sls_query.fail("指定 from/to 时必须成对出现", 3)
        from_time = sls_query.parse_time(args.from_time)
        to_time = sls_query.parse_time(args.to_time)
        if to_time <= from_time:
            sls_query.fail("结束时间必须大于开始时间", 3)
        if to_time - from_time > sls_query.MAX_WINDOW_SECONDS:
            sls_query.fail("SLS 日志查询最大只允许查询 7 天时间窗", 3)
        body["from"] = from_time
        body["to"] = to_time
    if args.minutes is not None:
        if args.minutes <= 0:
            sls_query.fail("minutes 必须大于 0", 3)
        if args.minutes * 60 > sls_query.MAX_WINDOW_SECONDS:
            sls_query.fail("SLS 日志查询最大只允许查询 7 天时间窗", 3)
        body["minutes"] = args.minutes
    body["limit"] = limit
    return body


def mask_json(value: Any) -> Any:
    if isinstance(value, str):
        return sls_query.mask_text(value)
    if isinstance(value, list):
        return [mask_json(item) for item in value]
    if isinstance(value, dict):
        return {str(key): mask_json(item) for key, item in value.items()}
    return value


def request_json(url: str, body: dict[str, Any], timeout: int) -> tuple[int, Any]:
    validate_request_url(url)
    key = read_api_key()
    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", API_KEY_HEADER: key},
        method="POST",
    )
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8").replace(key, "***")
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        sls_query.fail(f"AgentScope SLS 接口返回 HTTP {exc.code}", 6)
    except urllib.error.URLError:
        sls_query.fail("AgentScope SLS 接口无法访问", 6)
    except TimeoutError:
        sls_query.fail("AgentScope SLS 接口请求超时", 6)
    except json.JSONDecodeError:
        sls_query.fail("AgentScope SLS 接口返回非 JSON", 6)
    raise AssertionError("unreachable")


def main() -> int:
    args = build_parser().parse_args()
    base_url = clean_base_url(args.base_url)
    mode = "query-plan" if args.plan else "query"
    url = f"{base_url}/appApi/sls/logs/{mode}"
    body = build_body(args)
    summary = {
        "url": url,
        "body": body,
    }
    if args.dry_run:
        print(
            json.dumps(
                {
                    "ok": True,
                    "dryRun": True,
                    "mode": mode,
                    "request": summary,
                    "credentialCheck": f"{API_KEY_ENV} or {agent_scope_sls_key.KEY_FILE} required for live request; not checked in dry-run",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    status, data = request_json(url, body, int(args.timeout))
    result: dict[str, Any] = {
        "ok": True,
        "connected": True,
        "mode": mode,
        "httpStatus": status,
        "request": summary,
    }
    if isinstance(data, dict):
        result.update(mask_json(data))
    else:
        result["data"] = mask_json(data)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
