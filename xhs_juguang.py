#!/usr/bin/env python3
"""小红书聚光 Marketing API 接入示例。

仅使用 Python 标准库，包含：
1. 生成 OAuth 授权地址；
2. 使用回调中的 auth_code 换取 access_token；
3. 使用 refresh_token 刷新令牌；
4. 查询“聚光-数据报表-实时报表-标准投创意层级实时数据”。
5. 查询“聚光-工具-定向推词-以词推词”。

安全说明：APP Secret、Access Token 均从环境变量或命令行读取，不要写入源码。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen


APP_ID = 11784
DEFAULT_REDIRECT_URI = "http://service/api/apiManage"
DEFAULT_STATE = "abcd"
DEFAULT_SCOPES = ("report_service", "ad_query", "ad_manage", "account_manage")

AUTH_URL = "https://ad-market.xiaohongshu.com/auth"
API_BASE_URL = "https://adapi.xiaohongshu.com/api/open"
ACCESS_TOKEN_PATH = "/oauth2/access_token"
REFRESH_TOKEN_PATH = "/oauth2/refresh_token"
CREATIVITY_REALTIME_PATH = "/jg/data/report/realtime/creativity"
KEYWORD_COMMON_RECOMMEND_PATH = "/jg/keyword/common/recommend"


class JuguangAPIError(RuntimeError):
    """聚光 API 返回 HTTP 错误或业务错误。"""


def _pretty(data: Any) -> str:
    """以便于人工检查的 UTF-8 JSON 格式输出结果。"""
    return json.dumps(data, ensure_ascii=False, indent=2)


def _required(value: str | None, name: str) -> str:
    """读取必填配置；缺少时给出明确的环境变量提示。"""
    if not value:
        raise ValueError(f"缺少 {name}，请通过参数或环境变量提供")
    return value


def _post_json(path: str, payload: dict[str, Any], access_token: str | None = None) -> dict[str, Any]:
    """向聚光 API 发送 JSON POST 请求，并统一处理网络与业务错误。"""
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "xhs-juguang-python/1.0",
    }
    # 聚光业务接口通过 Access-Token 请求头鉴权；OAuth 换令牌接口不需要此请求头。
    if access_token:
        headers["Access-Token"] = access_token

    request = Request(
        API_BASE_URL + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise JuguangAPIError(f"HTTP {exc.code}: {body}") from exc
    except URLError as exc:
        raise JuguangAPIError(f"请求聚光 API 失败: {exc.reason}") from exc

    try:
        result = json.loads(body)
    except json.JSONDecodeError as exc:
        raise JuguangAPIError(f"聚光 API 返回了非 JSON 内容: {body[:500]}") from exc

    # 官方响应通常以 error_code=0 表示成功。兼容 errorCode/code 等常见字段，
    # 但只在明确出现非零值时判定为业务失败，避免误伤正常数据中的其他 code 字段。
    error_code = result.get("error_code", result.get("errorCode"))
    if error_code not in (None, 0, "0"):
        error_message = result.get("error_msg") or result.get("errorMsg") or result.get("message")
        raise JuguangAPIError(f"聚光 API 业务错误 {error_code}: {error_message or result}")
    return result


def build_authorization_url(
    redirect_uri: str = DEFAULT_REDIRECT_URI,
    state: str = DEFAULT_STATE,
    scopes: tuple[str, ...] = DEFAULT_SCOPES,
) -> str:
    """生成已正确 URL 编码的聚光 OAuth 授权地址。"""
    query = urlencode(
        {
            "appId": str(APP_ID),
            # scope 按聚光授权页要求传 JSON 数组字符串。
            "scope": json.dumps(scopes, ensure_ascii=False, separators=(",", ":")),
            "redirectUri": redirect_uri,
            "state": state,
        }
    )
    return f"{AUTH_URL}?{query}"


def parse_callback_url(callback_url: str, expected_state: str) -> str:
    """从完整回调 URL 中读取 auth_code，并校验 state 防止 OAuth CSRF。"""
    params = parse_qs(urlparse(callback_url).query)
    actual_state = params.get("state", [None])[0]
    if actual_state != expected_state:
        raise ValueError(f"state 校验失败：期望 {expected_state!r}，实际 {actual_state!r}")

    # 聚光回调使用 auth_code；兼容少数控制台版本可能返回的 code 字段。
    auth_code = params.get("auth_code", params.get("code", [None]))[0]
    return _required(auth_code, "回调参数 auth_code")


def exchange_access_token(auth_code: str, secret: str) -> dict[str, Any]:
    """使用一次性的 auth_code 换取 access_token 和 refresh_token。"""
    return _post_json(
        ACCESS_TOKEN_PATH,
        {"app_id": APP_ID, "secret": secret, "auth_code": auth_code},
    )


def refresh_access_token(refresh_token: str, secret: str) -> dict[str, Any]:
    """刷新令牌；成功后必须保存本次返回的新 refresh_token。"""
    return _post_json(
        REFRESH_TOKEN_PATH,
        {"app_id": APP_ID, "secret": secret, "refresh_token": refresh_token},
    )


def creativity_realtime_report(
    *,
    advertiser_id: int,
    access_token: str,
    start_date: str,
    end_date: str,
    page_num: int = 1,
    page_size: int = 100,
    sort_column: str | None = None,
    sort: str | None = None,
    placement_list: list[int] | None = None,
    creativity_filter_state: int | None = None,
) -> dict[str, Any]:
    """查询标准投创意层级实时数据。

    advertiser_id 可从换取 Token 响应的 data.approval_advertisers 中取得。
    page_size 官方默认 20、最大 1000；这里默认 100，便于脚本批量读取。
    """
    start = date.fromisoformat(start_date)
    end = date.fromisoformat(end_date)
    if start > end:
        raise ValueError("start_date 不能晚于 end_date")
    if not 1 <= page_size <= 1000:
        raise ValueError("page_size 必须在 1 到 1000 之间")
    if page_num < 1:
        raise ValueError("page_num 必须大于等于 1")
    if sort and sort not in {"asc", "desc"}:
        raise ValueError("sort 只能是 asc 或 desc")

    payload: dict[str, Any] = {
        "advertiser_id": advertiser_id,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "page_num": page_num,
        "page_size": page_size,
    }
    # 不发送值为 None 的筛选项，避免空值改变官方接口默认行为。
    optional = {
        "sort_column": sort_column,
        "sort": sort,
        "placement_list": placement_list,
        "creativity_filter_state": creativity_filter_state,
    }
    payload.update({key: value for key, value in optional.items() if value is not None})
    return _post_json(CREATIVITY_REALTIME_PATH, payload, access_token)


def keyword_common_recommend(
    *,
    keyword: str,
    advertiser_id: int,
    access_token: str,
    rank: int | None = None,
    recommend_reason_filter: list[str] | None = None,
) -> dict[str, Any]:
    """查询“定向推词-以词推词”的推荐关键词。

    rank：1 月 PV 降序、2 月 PV 升序、3 竞争指数降序、4 竞争指数升序。
    """
    keyword = keyword.strip()
    if not keyword:
        raise ValueError("keyword 不能为空")
    if rank is not None and rank not in {1, 2, 3, 4}:
        raise ValueError("rank 只能是 1、2、3 或 4")

    payload: dict[str, Any] = {
        "request_type": "search",
        "keyword": keyword,
        "advertiser_id": advertiser_id,
    }
    if rank is not None:
        payload["rank"] = rank
    if recommend_reason_filter:
        payload["recommend_reason_filter"] = recommend_reason_filter
    return _post_json(KEYWORD_COMMON_RECOMMEND_PATH, payload, access_token)


def _flatten_dict(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """将多层 JSON 对象展平为适合 CSV 的一行数据。"""
    flattened: dict[str, Any] = {}
    for key, value in data.items():
        column = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            flattened.update(_flatten_dict(value, column))
        elif isinstance(value, list):
            # 列表无法直接放入单个 CSV 单元格，保留为 JSON 字符串以免丢失信息。
            flattened[column] = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        elif value is None:
            flattened[column] = ""
        else:
            flattened[column] = value
    return flattened


def _extract_creativity_rows(response: dict[str, Any]) -> list[dict[str, Any]]:
    """兼容 creativity_dtos 位于响应顶层或 data 对象中的两种结构。"""
    container = response.get("data")
    if not isinstance(container, dict):
        container = response
    rows = container.get("creativity_dtos", [])
    if not isinstance(rows, list):
        raise JuguangAPIError("响应中的 creativity_dtos 不是数组，无法生成 CSV")
    if not all(isinstance(row, dict) for row in rows):
        raise JuguangAPIError("响应中的创意明细格式异常，无法生成 CSV")
    return rows


def save_report_files(
    response: dict[str, Any],
    advertiser_id: int,
    start_date: str,
    end_date: str,
    output_dir: str | Path = "output",
) -> tuple[Path, Path]:
    """按广告主和查询时间窗口保存原始 JSON、CSV，并返回文件路径。"""
    directory = Path(output_dir) / str(advertiser_id)
    directory.mkdir(parents=True, exist_ok=True)
    base_name = f"creativity_realtime_{start_date}_{end_date}"
    json_path = directory / f"{base_name}.json"
    csv_path = directory / f"{base_name}.csv"

    # JSON 保存完整原始响应，包括分页、汇总信息及创意明细。
    with json_path.open("w", encoding="utf-8") as file:
        json.dump(response, file, ensure_ascii=False, indent=2)
        file.write("\n")

    rows = [_flatten_dict(row) for row in _extract_creativity_rows(response)]
    # 汇总所有行出现过的字段，避免后续行的稀疏字段被遗漏。
    fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    # utf-8-sig 带 BOM，Windows Excel 可直接正确识别中文。
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        if fieldnames:
            writer = csv.DictWriter(file, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    return json_path.resolve(), csv_path.resolve()


def _extract_keyword_rows(response: dict[str, Any]) -> list[dict[str, Any]]:
    """从以词推词响应的 data.word_list 中提取推荐词明细。"""
    container = response.get("data")
    if not isinstance(container, dict):
        raise JuguangAPIError("以词推词响应缺少 data 对象，无法生成 CSV")
    rows = container.get("word_list", [])
    if not isinstance(rows, list):
        raise JuguangAPIError("响应中的 word_list 不是数组，无法生成 CSV")
    if not all(isinstance(row, dict) for row in rows):
        raise JuguangAPIError("响应中的推荐词明细格式异常，无法生成 CSV")
    return rows


def _safe_filename_part(value: str) -> str:
    """清理 Windows 文件名中的非法字符，并限制关键词片段长度。"""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value.strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip(" ._")
    return (cleaned or "keyword")[:50]


def save_keyword_recommend_files(
    response: dict[str, Any],
    advertiser_id: int,
    keyword: str,
    output_dir: str | Path = "keyword_output",
    queried_at: datetime | None = None,
) -> tuple[Path, Path]:
    """按广告主和实际查询时间保存以词推词的完整 JSON、推荐词 CSV。"""
    directory = Path(output_dir) / str(advertiser_id)
    directory.mkdir(parents=True, exist_ok=True)
    query_time = queried_at or datetime.now().astimezone()
    timestamp = query_time.strftime("%Y-%m-%d_%H-%M-%S")
    base_name = f"keyword_recommend_{_safe_filename_part(keyword)}_{timestamp}"
    json_path = directory / f"{base_name}.json"
    csv_path = directory / f"{base_name}.csv"

    # JSON 保留聚光接口的完整响应，包括 word_num 和 bag_month_pv 汇总信息。
    with json_path.open("w", encoding="utf-8") as file:
        json.dump(response, file, ensure_ascii=False, indent=2)
        file.write("\n")

    rows = [_flatten_dict(row) for row in _extract_keyword_rows(response)]
    fieldnames = list(dict.fromkeys(key for row in rows for key in row))
    # 使用 utf-8-sig，确保 Windows Excel 直接打开时中文不乱码。
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        if fieldnames:
            writer = csv.DictWriter(file, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    return json_path.resolve(), csv_path.resolve()


def _create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    auth = subparsers.add_parser("auth-url", help="生成聚光 OAuth 授权地址")
    auth.add_argument("--redirect-uri", default=DEFAULT_REDIRECT_URI)
    auth.add_argument("--state", default=DEFAULT_STATE)

    callback = subparsers.add_parser("parse-callback", help="校验并解析完整回调 URL")
    callback.add_argument("callback_url", help="浏览器授权后跳转到的完整 URL")
    callback.add_argument("--state", default=DEFAULT_STATE, help="发起授权时保存的 state")

    exchange = subparsers.add_parser("exchange-token", help="用 auth_code 换取 Token")
    exchange.add_argument("auth_code")
    exchange.add_argument("--secret", default=os.getenv("XHS_APP_SECRET"))

    refresh = subparsers.add_parser("refresh-token", help="刷新 Access Token")
    refresh.add_argument("--refresh-token", default=os.getenv("XHS_REFRESH_TOKEN"))
    refresh.add_argument("--secret", default=os.getenv("XHS_APP_SECRET"))

    report = subparsers.add_parser("report", help="查询标准投创意层级实时数据")
    report.add_argument("--advertiser-id", type=int, default=os.getenv("XHS_ADVERTISER_ID"))
    report.add_argument("--access-token", default=os.getenv("XHS_ACCESS_TOKEN"))
    report.add_argument("--start-date", default=date.today().isoformat())
    report.add_argument("--end-date", default=date.today().isoformat())
    report.add_argument("--page-num", type=int, default=1)
    report.add_argument("--page-size", type=int, default=100)
    report.add_argument("--output-dir", default="output", help="JSON 和 CSV 输出目录")
    report.add_argument("--sort-column")
    report.add_argument("--sort", choices=("asc", "desc"))
    report.add_argument(
        "--placement",
        type=int,
        action="append",
        choices=(1, 2, 4, 7),
        help="广告类型，可重复：1信息流、2搜索、4全站智投、7视频流",
    )
    report.add_argument(
        "--creativity-filter-state",
        type=int,
        help="创意状态，例如 8有效、3暂停、2全部未删除",
    )

    keyword_recommend = subparsers.add_parser("keyword-recommend", help="定向推词：以词推词")
    keyword_recommend.add_argument("keyword", help="用于扩展推荐词的种子关键词")
    keyword_recommend.add_argument(
        "--advertiser-id", type=int, default=os.getenv("XHS_ADVERTISER_ID")
    )
    keyword_recommend.add_argument("--access-token", default=os.getenv("XHS_ACCESS_TOKEN"))
    keyword_recommend.add_argument(
        "--rank",
        type=int,
        choices=(1, 2, 3, 4),
        help="1月PV降序、2月PV升序、3竞争指数降序、4竞争指数升序",
    )
    keyword_recommend.add_argument(
        "--reason",
        action="append",
        dest="recommend_reason_filter",
        help="推荐理由筛选，可重复传入，例如：--reason 高点击",
    )
    keyword_recommend.add_argument(
        "--output-dir",
        default="keyword_output",
        help="以词推词 JSON 和 CSV 的独立输出目录",
    )
    return parser


def main() -> int:
    args = _create_parser().parse_args()
    try:
        if args.command == "auth-url":
            print(build_authorization_url(args.redirect_uri, args.state))
        elif args.command == "parse-callback":
            print(parse_callback_url(args.callback_url, args.state))
        elif args.command == "exchange-token":
            print(_pretty(exchange_access_token(args.auth_code, _required(args.secret, "XHS_APP_SECRET"))))
        elif args.command == "refresh-token":
            print(
                _pretty(
                    refresh_access_token(
                        _required(args.refresh_token, "XHS_REFRESH_TOKEN"),
                        _required(args.secret, "XHS_APP_SECRET"),
                    )
                )
            )
        elif args.command == "report":
            advertiser_id = int(_required(args.advertiser_id, "XHS_ADVERTISER_ID"))
            response = creativity_realtime_report(
                advertiser_id=advertiser_id,
                access_token=_required(args.access_token, "XHS_ACCESS_TOKEN"),
                start_date=args.start_date,
                end_date=args.end_date,
                page_num=args.page_num,
                page_size=args.page_size,
                sort_column=args.sort_column,
                sort=args.sort,
                placement_list=args.placement,
                creativity_filter_state=args.creativity_filter_state,
            )
            json_path, csv_path = save_report_files(
                response,
                advertiser_id,
                args.start_date,
                args.end_date,
                args.output_dir,
            )
            print(
                _pretty(
                    {
                        "message": "查询成功，已保存 JSON 和 CSV",
                        "json_file": str(json_path),
                        "csv_file": str(csv_path),
                        "creativity_count": len(_extract_creativity_rows(response)),
                    }
                )
            )
        elif args.command == "keyword-recommend":
            advertiser_id = int(_required(args.advertiser_id, "XHS_ADVERTISER_ID"))
            response = keyword_common_recommend(
                keyword=args.keyword,
                advertiser_id=advertiser_id,
                access_token=_required(args.access_token, "XHS_ACCESS_TOKEN"),
                rank=args.rank,
                recommend_reason_filter=args.recommend_reason_filter,
            )
            json_path, csv_path = save_keyword_recommend_files(
                response,
                advertiser_id,
                args.keyword,
                args.output_dir,
            )
            print(
                _pretty(
                    {
                        "message": "以词推词查询成功，已保存 JSON 和 CSV",
                        "json_file": str(json_path),
                        "csv_file": str(csv_path),
                        "keyword_count": len(_extract_keyword_rows(response)),
                    }
                )
            )
        return 0
    except (ValueError, JuguangAPIError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
